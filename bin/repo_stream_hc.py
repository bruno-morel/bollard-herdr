"""Read owned helper reports and opted-in peer screens without invoking a shell."""
from dataclasses import dataclass
import json
from pathlib import Path
import pwd
import os
import re
import subprocess

HC = str(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/bin/hc")
ADDRESS = r"t[a-z0-9]+"
HELPER = r"helper-[0-9a-f]{8}-[0-9a-f]{10}"


def read_args(args):
    if args == ["--skill"]:
        return None, None
    if not args or args[0] != "read":
        raise ValueError("Expected hc read or hc --skill")
    rest = args[1:]
    lines = 0
    if len(rest) == 3:
        if rest[1] == "--lines":
            rest = [rest[1], rest[2], rest[0]]
        if rest[0] != "--lines" or not re.fullmatch(r"[0-9]{1,3}", rest[1]) or int(rest[1]) > 500:
            raise ValueError("Use up to 500 lines of helper history")
        lines, rest = int(rest[1]), rest[2:]
    if len(rest) != 1 or not re.fullmatch(f"(?:{ADDRESS}|{HELPER})", rest[0]):
        raise ValueError("Expected a local helper name or terminal address")
    return rest[0], lines


def metadata(target, cwd, bounded):
    row = json.loads(bounded([HC, "get", target, "--json"], cwd, seconds=2))
    if not isinstance(row, dict) or not re.fullmatch(ADDRESS, str(row.get("address", ""))):
        raise ValueError("Unrecognised Herdr terminal")
    if target not in (row["address"], row.get("name")):
        raise ValueError("Herdr terminal identity changed")
    return row


def owned_helper(stream, target, bounded):
    row = metadata(target, stream.root, bounded)
    return verify_helper(stream, row, bounded)


def verify_helper(stream, row, bounded):
    labels = row.get("labels") or {}
    parent = row.get("parent")
    if (labels.get("repo-tools.role") != "helper" or labels.get("repo-tools.stream") != stream.name
            or not re.fullmatch(ADDRESS, str(parent)) or not isinstance(row.get("created_ms"), int)
            or not stream.root.samefile(labels.get("repo-tools.parent-checkout") or "/")):
        raise ValueError("Only helpers belonging to this stream can be read")
    lead = metadata(parent, stream.root, bounded)
    labels = lead.get("labels") or {}
    if (labels.get("repo-tools.role") not in ("work", "studio")
            or labels.get("repo-tools.stream") != stream.name
            or not stream.root.samefile(labels.get("repo-tools.checkout") or "/")
            or not stream.root.samefile(lead.get("cwd") or "/")):
        raise ValueError("Helper parent does not belong to this worktree")
    return row


def read_identity(stream, target, lines, bounded):
    row = metadata(target, stream.root, bounded)
    labels = row.get("labels") or {}
    role = labels.get("repo-tools.role")
    if role == "helper":
        verify_helper(stream, row, bounded)
        return row["address"], row["created_ms"], role, row["parent"]

    name = labels.get("repo-tools.stream")
    checkout = labels.get("repo-tools.checkout")
    if (lines or role not in ("work", "studio") or row.get("parent") or row.get("state") != "live"
            or type(row.get("created_ms")) is not int or labels.get("repo-tools.repo") != stream.repo_key
            or not isinstance(name, str) or not checkout or not Path(checkout).samefile(row.get("cwd") or "/")):
        raise ValueError("Expected the current screen of a managed stream in this repository")
    argv = row.get("argv") or []
    launcher = Path(HC).parent
    work = role == "work" and argv[:3] == [str(launcher / "work"), "_herdr-pane", name]
    pane = (argv[1:5] == [str(launcher / "repo_herdr.py"), "_pane", role, name]
            and Path(argv[0]).name in ("python", "python3", "Python"))
    if not (work or pane):
        raise ValueError("Expected a managed Work or Studio terminal")
    peer = stream.enabled_peer(checkout, name)
    return row["address"], row["created_ms"], role, name, peer.admin


def read(stream, args, bounded, *, check_only):
    target, lines = read_args(args)
    if target is None:
        if not check_only:
            return bounded([HC, "--skill"], stream.root)
        return
    identity = read_identity(stream, target, lines, bounded)
    if check_only:
        return
    # Names can be retired or reassigned. Read the resolved address and verify
    # identity again before releasing any transcript text to the caller.
    text = bounded([HC, "read", "--lines", str(lines), identity[0]], stream.root,
                   seconds=4, max_bytes=1024 * 1024, require_complete=True)
    if read_identity(stream, target, lines, bounded) != identity:
        raise ValueError("Terminal changed during the read")
    return text


@dataclass
class ReadPipeline:
    source: list
    filters: list


def text_filter(words):
    if not words:
        raise ValueError("Missing filter")
    name, args = words[0], words[1:]
    if name == "grep" and args:
        flags, pattern = args[:-1], args[-1]
        if (all(re.fullmatch(r"-[iEFvn]+", flag) for flag in flags)
                and 0 < len(pattern) <= 256 and not pattern.startswith("-")
                and all(c.isprintable() for c in pattern)):
            return ["/usr/bin/grep", *flags, "-e", pattern]
    if name == "cut":
        if len(args) == 1 and args[0].startswith("-c"):
            args = ["-c", args[0][2:]]
        if len(args) == 2 and args[0] == "-c" and re.fullmatch(r"[1-9][0-9]{0,3}(?:-[1-9][0-9]{0,3})?", args[1]):
            return ["/usr/bin/cut", *args]
    if name in ("head", "tail"):
        if args and re.fullmatch(r"-c[0-9]+", args[0]):
            args = ["-c", args[0][2:], *args[1:]]
        if len(args) == 2 and args[0] == "-c" and re.fullmatch(r"[1-9][0-9]{0,4}", args[1]) and int(args[1]) <= 65536:
            return ["/usr/bin/" + name, *args]
        if len(args) == 1 and re.fullmatch(r"-[1-9][0-9]{0,2}", args[0]):
            return ["/usr/bin/" + name, "-n", args[0][1:]]
        if len(args) == 2 and args[0] == "-n" and re.fullmatch(r"[1-9][0-9]{0,2}", args[1]):
            return ["/usr/bin/" + name, *args]
    raise ValueError("Use a supported stdin-only text filter")


def pipelines(stages, joins):
    if len(stages) > 12:
        raise ValueError("Too many pipeline stages")
    result = []
    for index, words in enumerate(stages):
        if index == 0 or joins[index - 1] == ";":
            if words[:1] != ["hc"]:
                raise ValueError("Each pipeline must start with a Herdr read")
            read_args(words[1:])
            result.append(ReadPipeline(words, []))
        elif joins[index - 1] == "|":
            result[-1].filters.append(text_filter(words))
        else:
            raise ValueError("Unsupported pipeline connector")
    return result


def filter_text(text, filters, cwd, env):
    data = text.encode()
    status = 0
    for argv in filters:
        proc = subprocess.run(argv, input=data, capture_output=True, timeout=3, cwd=cwd, env=env)
        if proc.returncode and not (argv[0] == "/usr/bin/grep" and proc.returncode == 1):
            raise ValueError(proc.stderr.decode(errors="replace")[:1000] or "Text filter failed")
        data, status = proc.stdout, proc.returncode
    return data.decode(errors="replace"), status
