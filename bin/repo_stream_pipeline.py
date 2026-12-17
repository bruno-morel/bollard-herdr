"""Compile bounded shell sequences into literal stream commands and stdin filters."""
from contextlib import contextmanager
from dataclasses import dataclass
import fnmatch
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

from repo_auto_confirm import Manual, host_env, run
from repo_stream_download import download_args, scratch_destination
from repo_stream_hc import HELPER, text_filter

TOKEN = re.compile(r"""[ \t]+|\n|&&|\|\||[;|]|'([^'\r\n]*)'|"\$(\w+)"|"([^"\\$`!\r\n]*)"|([A-Za-z0-9_./:=,+%@?*~^-]+)""")
SOURCES = {"ls", "pwd", "ps", "wc", "head", "tail", "grep", "rg", "sed", "sort", "cut", "curl", "docker", "hc", "git"}
MAX_DATA = 32 * 1024 * 1024


@dataclass(frozen=True)
class Glob:
    value: str


@dataclass(frozen=True)
class Variable:
    name: str


@dataclass
class Pipeline:
    connector: str
    stages: list


@dataclass
class Loop:
    connector: str
    variable: str
    words: list
    body: list


@dataclass
class Retirement:
    connector: str
    helper: str
    key: str


def parse(command):
    if not isinstance(command, str) or not 0 < len(command) <= 8192:
        raise Manual("Unsupported shell request")
    groups = [Pipeline(";", [[]])]
    pos, separated = 0, True
    while pos < len(command):
        m = TOKEN.match(command, pos)
        if not m:
            raise Manual("Unsupported shell syntax")
        pos = m.end()
        token = m[0]
        if token == "\n":
            if groups[-1].stages[-1]:
                groups.append(Pipeline(";", [[]]))
            separated = True
        elif token.isspace():
            separated = True
        elif token in (";", "&&", "||", "|"):
            if not groups[-1].stages[-1]:
                raise Manual("Missing command")
            if token == "|":
                groups[-1].stages.append([])
            else:
                groups.append(Pipeline(token, [[]]))
            separated = True
        else:
            if not separated:
                raise Manual("Unsupported shell word")
            single, variable, double, bare = m.groups()
            if variable is not None:
                word = Variable(variable)
            elif bare and ("?" in bare or "*" in bare):
                word = Glob(bare)
            else:
                word = next(w for w in (single, double, bare) if w is not None)
            groups[-1].stages[-1].append(word)
            separated = False
    if len(groups) > 1 and groups[-1].stages == [[]] and groups[-1].connector == ";":
        groups.pop()
    if not groups[-1].stages[-1] or sum(len(g.stages) for g in groups) > 32:
        raise Manual("Empty command or too many stages")

    result, loop = [], None
    for group in groups:
        first = group.stages[0]
        if first[0] == "for":
            if (loop or len(group.stages) != 1 or len(first) < 4 or first[2] != "in"
                    or not isinstance(first[1], str) or not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", first[1])):
                raise Manual("Unsupported for loop")
            loop = Loop(group.connector, first[1], first[3:], [])
            result.append(loop)
            continue
        if loop and not loop.body:
            if first[0] != "do" or group.connector != ";":
                raise Manual("Expected loop body")
            del first[0]
        elif first == ["done"] and loop and group.connector == ";" and len(group.stages) == 1:
            loop = None
            continue
        if not first or first[0] not in SOURCES:
            raise Manual("Unsupported command")
        for stage in group.stages[1:]:
            filter_argv(stage)
        (loop.body if loop else result).append(group)
    if loop:
        raise Manual("Unclosed loop")
    return combine_retirements(result)


def combine_retirements(groups):
    result = []
    i = 0
    while i < len(groups):
        group = groups[i]
        if isinstance(group, Pipeline) and len(group.stages) == 1:
            first = group.stages[0]
            if (len(first) == 3 and first[:2] == ["hc", "kill"] and isinstance(first[2], str)
                    and re.fullmatch(HELPER, first[2]) and i + 1 < len(groups)):
                following = groups[i + 1]
                if (isinstance(following, Pipeline) and following.connector in (";", "&&")
                        and following.stages == [["hc", "rm", first[2]]]):
                    result.append(Retirement(group.connector, first[2], str(i)))
                    i += 2
                    continue
        result.append(group)
        i += 1
    return result


def filter_argv(words):
    if not words or not all(isinstance(w, str) for w in words):
        raise Manual("Invalid stdin filter")
    name, args = words[0], words[1:]
    if name == "rg" and args and all(re.fullmatch("-[ioFvn]+", x) for x in args[:-1]):
        if 0 < len(args[-1]) <= 256 and all(c.isprintable() for c in args[-1]):
            for path in ("/usr/bin/rg", "/usr/local/bin/rg", "/opt/homebrew/bin/rg",
                         "/Applications/ChatGPT.app/Contents/Resources/codex-cli/codex-path/rg"):
                if os.access(path, os.X_OK):
                    return [path, "--no-config", *args[:-1], "-e", args[-1]]
    if name == "sort" and all(re.fullmatch("-[unr]+", x) for x in args):
        return ["/usr/bin/sort", *args]
    if name == "wc" and args in (["-c"], ["-l"]):
        return ["/usr/bin/wc", *args]
    if name == "sed" and len(args) == 2 and args[0] == "-n" and re.fullmatch(r"(?:[1-9][0-9]*|\$)(?:,(?:[1-9][0-9]*|\$))?p", args[1]):
        return ["/usr/bin/sed", *args]
    if name == "grep" and args and "o" in "".join(args[:-1]):
        if (all(re.fullmatch("-[ioFEn]+", x) for x in args[:-1])
                and 0 < len(args[-1]) <= 256 and all(c.isprintable() for c in args[-1])):
            return ["/usr/bin/grep", *args[:-1], "-e", args[-1]]
    return text_filter(words)


def expand(words, stream, cwd, pending, variables):
    values = []
    for word in words:
        if isinstance(word, Variable):
            if word.name not in variables:
                raise Manual("Unknown loop variable")
            values.append(variables[word.name])
        elif isinstance(word, Glob):
            pat = Path(word.value)
            if pat.is_absolute() or any(x.startswith(".") for x in pat.parts) or any(c in str(pat.parent) for c in "*?"):
                raise Manual("Use a filename pattern in one stream directory")
            directory = Path(stream.file(cwd, str(pat.parent), directory=True))
            matches = {p.name for p in pending if p.parent == directory and fnmatch.fnmatchcase(p.name, pat.name)}
            with os.scandir(directory) as entries:
                for index, entry in enumerate(entries):
                    if index >= 4096:
                        raise Manual("Directory too large for automatic expansion")
                    if not entry.name.startswith(".") and fnmatch.fnmatchcase(entry.name, pat.name):
                        matches.add(entry.name)
            if not 0 < len(matches) <= 32:
                raise Manual("Expected between one and 32 matching files")
            values.extend(str(pat.parent / name) for name in sorted(matches))
        else:
            values.append(word)
    return values


def apply_filter(argv, data, cwd):
    with tempfile.TemporaryFile() as output:
        proc = subprocess.run(argv, input=data, stdout=output, stderr=subprocess.PIPE,
                              env=host_env(), cwd=cwd, timeout=5)
        if proc.returncode and not (Path(argv[0]).name in ("rg", "grep") and proc.returncode == 1):
            raise Manual(proc.stderr.decode(errors="replace")[:500] or "Text filter failed")
        if output.tell() > MAX_DATA:
            raise Manual("Text filter exceeded its output limit")
        output.seek(0)
        return output.read(), proc.returncode


@contextmanager
def local_input(stream, path):
    # Open relative to pinned directories, including the final file. A concurrent
    # rename must never turn an approved local read into a read outside the tree.
    rel = path.relative_to(stream.root)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(stream.root, flags)
    try:
        for component in rel.parts[:-1]:
            child = os.open(component, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(rel.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_DATA:
                raise Manual("Expected a bounded worktree file")
            yield handle
    finally:
        os.close(parent)


def evaluate(plan, stream, cwd, *, check_only, retirement=None):
    if not stream.enabled():
        raise Manual("Auto-confirm is off for this stream")
    # macOS preserves the spelling passed to realpath even on a case-insensitive
    # volume. Anchor the Git-relative cwd in Git's own spelling of the root.
    directory = stream.directory(cwd)
    cwd = stream.root / directory
    pending, output = {}, bytearray()
    count = 0
    deadline = time.monotonic() + 90

    def source(args, piped):
        if args[0] == "curl" and any(x.startswith("https://") for x in args[1:]):
            _, dest, _, _ = download_args(args[1:])
            path = stream.root / scratch_destination(stream, cwd, dest)
            data = bytearray()
            run(stream.root, stream.name, args, directory, check_only=check_only, capture=data)
            pending[path] = data
            if sum(map(len, pending.values())) > MAX_DATA:
                raise Manual("Combined downloads exceed the input limit")
            return b"", 0
        # A single input file may be produced by an earlier download. Filter its
        # captured bytes, even if another process has since replaced the file.
        if args[0] in ("rg", "grep", "sort", "cut", "wc", "head", "tail", "sed") and len(args) >= 2 and not args[-1].startswith("-"):
            try:
                argv = filter_argv(args[:-1])
            except ValueError:
                # Ordinary file readers also support multiple file operands.
                result = run(stream.root, stream.name, args, directory, check_only=check_only)
                return (result or "").encode(), 0
            path = cwd / args[-1]
            if path not in pending:
                path = Path(stream.file(cwd, args[-1]))
                if path.stat().st_size > MAX_DATA:
                    raise Manual("Input file exceeds the filter limit")
            if check_only:
                return b"", 0
            if path in pending:
                data = pending[path]
            else:
                with local_input(stream, path) as file:
                    data = file.read(MAX_DATA + 1)
                if len(data) > MAX_DATA:
                    raise Manual("Input file exceeds the filter limit")
            data, status = apply_filter(argv, data, cwd)
            if args[0] == "wc":
                data = f"{int(data):8d} {args[-1]}\n".encode()
            return data, status
        result = run(stream.root, stream.name, args, directory, check_only=check_only,
                     git_pipe_limit=MAX_DATA if piped and args[0] == "git" else None)
        return (result or "").encode(), 0

    def sequence(groups, variables):
        nonlocal count
        status = 0
        for group in groups:
            if not check_only and ((group.connector == "&&" and status) or (group.connector == "||" and not status)):
                continue
            if isinstance(group, Retirement):
                if retirement is None:
                    raise Manual("Helper retirement requires a checked stream ticket")
                message = retirement(group, check_only)
                if not check_only:
                    output.extend(message.encode()[:max(0, 65536 - len(output))])
                status = 0
                continue
            if isinstance(group, Loop):
                for value in expand(group.words, stream, cwd, pending, variables):
                    status = sequence(group.body, {group.variable: value})
                continue
            count += len(group.stages)
            if count > 128 or time.monotonic() > deadline:
                raise Manual("Compound command exceeds its execution budget")
            args = expand(group.stages[0], stream, cwd, pending, variables)
            if not stream.enabled():
                raise Manual("Auto-confirm was turned off")
            data, status = source(args, len(group.stages) > 1)
            for stage in group.stages[1:]:
                argv = filter_argv(stage)
                if not check_only:
                    data, status = apply_filter(argv, data, cwd)
            if not check_only:
                output.extend(data[:max(0, 65536 - len(output))])
        return status

    status = sequence(plan, {})
    text = output.decode(errors="replace")
    if status:
        raise Manual(text or "No matching lines")
    return text
