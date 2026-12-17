"""Route recognised shell requests through the stream's bounded command implementation."""
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shlex
import stat
import subprocess
import time

import repo_stream_hc
import repo_helper_retire
from repo_auto_confirm import Manual, Stream, bounded, host_env, run
from repo_stream_download import download_args

ERRORS = (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError)
EXECUTOR = Path(__file__).resolve().with_name("repo-auto-shell")
TTL = 60

# Recognise a small shell grammar in full. In particular, quoted punctuation
# stays literal and an unsupported trailing stage disqualifies the entire call.
TOKEN = re.compile(r"""[ \t]+|&&|[;|]|'([^'\r\n]*)'|"([^"\\$`!\r\n]*)"|([A-Za-z0-9_./:=,+%@-]+)""")
LINK_PATTERN = 'href="/wiki/File:[^"]+'


def parse(command):
    if not isinstance(command, str) or len(command) > 8192:
        raise Manual("Unsupported shell request")
    stages, joins, pos = [[]], [], 0
    separated = True
    while pos < len(command):
        match = TOKEN.match(command, pos)
        if not match:
            raise Manual("Unsupported shell syntax")
        token = match[0]
        pos = match.end()
        if token.isspace():
            separated = True
        elif token in (";", "&&", "|"):
            if not stages[-1]:
                raise Manual("Missing command")
            joins.append(token)
            stages.append([])
            separated = True
        else:
            if not separated:
                raise Manual("Unsupported shell word")
            stages[-1].append(next(part for part in match.groups() if part is not None))
            separated = False

    first = stages[0]
    if (len(first) == 3 and first[:2] == ["hc", "kill"] and re.fullmatch(repo_stream_hc.HELPER, first[2])
            and joins in ([";"], ["&&"]) and stages[1] == ["hc", "rm", first[2]]):
        return first, None
    if first[:1] == ["hc"]:
        return first, repo_stream_hc.pipelines(stages, joins)
    if not first or first[0] not in ("ls", "pwd", "ps", "wc", "head", "tail", "grep", "sed", "curl", "docker"):
        raise Manual("Unsupported command")
    if not joins:
        return first, None
    if first[0] != "curl" or joins[0] not in (";", "&&"):
        raise Manual("Unsupported compound command")
    _, output, _, _ = download_args(first[1:])
    if len(stages) == 2 and stages[1] == ["wc", "-c", output]:
        return first, ("bytes", 0)
    if (joins[1:] == ["|", "|"] and stages[1] == ["rg", "-o", LINK_PATTERN, output]
            and stages[2] == ["sort", "-u"]):
        head = stages[3]
        count = head[1][1:] if len(head) == 2 and head[1].startswith("-") else ""
        if head[:2] == ["head", "-n"] and len(head) == 3:
            count = head[2]
        if head[:1] == ["head"] and re.fullmatch(r"[1-9][0-9]{0,2}", count):
            return first, ("links", int(count))
    raise Manual("Unsupported download filter")


def tickets():
    # Never locate an approval capability via an untrusted worktree or caller HOME.
    base = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/repo-tools/command-tickets"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = base.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Manual("Invalid command ticket directory")
    return base


def issue(record):
    folder = tickets()
    now = time.time()
    for entry in folder.iterdir():
        if re.fullmatch(r"[a-f0-9]{64}", entry.name):
            try:
                if now - entry.lstat().st_mtime > TTL:
                    entry.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
    token = secrets.token_hex(32)
    with os.fdopen(os.open(folder / token, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump(dict(record, expires=now + TTL), f)
    return token


def intercept(event, env):
    if event.get("hook_event_name") != "PreToolUse" or event.get("tool_name") != "Bash":
        return {}
    command = event["tool_input"]["command"]
    args, plan = parse(command)
    name = env["BOLLARD_AUTO_CONFIRM_STREAM"]
    root = Path(env["BOLLARD_AUTO_CONFIRM_ROOT"]).resolve(strict=True)
    cwd = Path(event["cwd"]).resolve(strict=True)
    stream = Stream(cwd, name)
    if not stream.root.samefile(root):
        return {}
    directory = os.path.relpath(cwd, root)
    record = dict(root=str(root), stream=name, cwd=str(cwd), command=command)
    if args[:2] == ["hc", "kill"]:
        record["retirement"] = repo_helper_retire.preview(stream, args[2], env.get("HC_TERMINAL_ID"), bounded)
    else:
        sources = [pipe.source for pipe in plan] if args[0] == "hc" else [args]
        for source in sources:
            run(root, name, source, directory, check_only=True)
    token = issue(record)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
            "updatedInput": {"command": shlex.join([str(EXECUTOR), "exec", token])}}}


def consume(token, cwd):
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise Manual("Invalid command ticket")
    folder = tickets()
    claim = folder / ("claim-" + secrets.token_hex(32))
    os.rename(folder / token, claim)  # Only one caller can consume this ticket.
    try:
        record = json.loads(claim.read_text())
    finally:
        claim.unlink(missing_ok=True)
    if time.time() >= record["expires"] or not cwd.samefile(record["cwd"]):
        raise Manual("Expired command ticket or wrong working directory")
    root = Path(record["root"])
    args, filter_spec = parse(record["command"])
    directory = os.path.relpath(cwd, root)
    if args[:2] == ["hc", "kill"]:
        return repo_helper_retire.retire(Stream(cwd, record["stream"]), args[2], record["retirement"], bounded)
    if args[0] == "hc":
        output = []
        for pipe in filter_spec:
            text = run(root, record["stream"], pipe.source, directory)
            text, status = repo_stream_hc.filter_text(text, pipe.filters, cwd, host_env())
            output.append(text)
        if status:
            raise Manual("".join(output) or "No matching lines")
        return "".join(output)[:65536]
    data = bytearray() if filter_spec else None
    output = run(root, record["stream"], args, directory, capture=data)
    if filter_spec:
        if filter_spec[0] == "bytes":
            return f"{len(data):8d} {download_args(args[1:])[1]}\n"
        # Use only bytes received from this request. Never run scraped content
        # through a shell or reopen a path the workspace might have replaced.
        pattern = rb'href="/wiki/File:[^"\n]+'
        matches = sorted(set(re.findall(pattern, bytes(data))))
        return b"".join(link + b"\n" for link in matches[:filter_spec[1]])[:65536].decode(errors="replace")
    return "" if args[0] == "curl" and any(arg.startswith("https://") for arg in args) else output
