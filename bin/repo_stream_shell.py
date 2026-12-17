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

import repo_stream_pipeline as pipeline
import repo_helper_retire
from repo_auto_confirm import Manual, Stream, bounded

ERRORS = (ValueError, OSError, subprocess.SubprocessError, KeyError, TypeError)
EXECUTOR = Path(__file__).resolve().with_name("repo-auto-shell")
TTL = 60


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
    plan = pipeline.parse(command)
    name = env["BOLLARD_AUTO_CONFIRM_STREAM"]
    root = Path(env["BOLLARD_AUTO_CONFIRM_ROOT"]).resolve(strict=True)
    cwd = Path(event["cwd"]).resolve(strict=True)
    stream = Stream(cwd, name)
    if not stream.root.samefile(root):
        return {}
    record = dict(root=str(root), stream=name, cwd=str(cwd), command=command)
    def preview(group, check_only):
        state = repo_helper_retire.preview(stream, group.helper, env.get("HC_TERMINAL_ID"), bounded)
        record.setdefault("retirements", {})[group.key] = state

    pipeline.evaluate(plan, stream, cwd, check_only=True, retirement=preview)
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
    stream = Stream(cwd, record["stream"])
    if not stream.root.samefile(root) or not stream.enabled():
        raise Manual("Stream identity or auto-confirm setting changed")
    plan = pipeline.parse(record["command"])
    def retirement(group, check_only):
        saved = record["retirements"][group.key]
        if check_only:
            current = repo_helper_retire.preview(stream, group.helper, saved["parent"], bounded)
            if current != saved:
                raise Manual("Helper changed since this command was approved")
            return
        return repo_helper_retire.retire(stream, group.helper, saved, bounded)

    pipeline.evaluate(plan, stream, cwd, check_only=True, retirement=retirement)
    return pipeline.evaluate(plan, stream, cwd, check_only=False, retirement=retirement)
