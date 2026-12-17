"""Retire a lead's own finished read-only research helper."""
import json
import re
from pathlib import Path
import time

from repo_stream_hc import ADDRESS, HC, owned_helper


def launch_record(stream, row):
    # The launcher stores the assignment outside the checkout. Resolve from the
    # installed helper's recorded argv, and pin it to this host's workflow store.
    token = row["name"].split("-")[-1]
    default = Path(HC).parents[2] / ".local/state"
    directory = default / "repo-tools/agents" / stream.repo_key / stream.name / "workflow"
    path = directory / f"helper-{token}.json"
    launcher = str(Path(HC).with_name("repo-flow.py"))
    argv = row.get("argv") or []
    if (len(argv) != 4 or argv[1:] != [launcher, "_helper", str(path)]
            or path.resolve(strict=True) != path or path.stat().st_size > 256000):
        raise ValueError("Cannot verify the helper launch record")
    return json.loads(path.read_text())


def preview(stream, name, caller, bounded):
    if not stream.enabled() or not caller or not re.fullmatch(ADDRESS, caller):
        raise ValueError("Retirement requires an opted-in stream lead")
    row = owned_helper(stream, name, bounded)
    labels = row["labels"]
    if (row.get("name") != name or row["parent"] != caller or labels.get("repo-tools.repo") != stream.repo_key
            or not stream.root.samefile(row.get("cwd") or "/")
            or not stream.root.samefile(labels.get("repo-tools.checkout") or "/")):
        raise ValueError("Only the lead that owns this research helper can retire it")
    job = launch_record(stream, row)
    if (job.get("kind") != "research" or job.get("from_lead") is not True
            or job.get("parent") != caller or job.get("branch") != "codex/" + stream.name
            or not stream.root.samefile(job.get("root") or "/")):
        raise ValueError("Only a lead-delegated research helper can be retired")
    # Verify there is nothing else running under the child that would be lost.
    children = json.loads(bounded([HC, "ls", "--json"], stream.root, seconds=2))["terminals"]
    if any(child.get("parent") == row["address"] for child in children):
        raise ValueError("Helper still owns child terminals")
    status = row.get("status") or {}
    if (type(row.get("turn")) is not int or row["turn"] < 1 or row.get("reported") is not True
            or row.get("rm") is not False or row.get("state") not in ("live", "finished")):
        raise ValueError("No completed helper turn to retire")
    if row["state"] == "live":
        fg = row.get("foreground") or {}
        argv = fg.get("argv") or []
        if (status.get("state") != "idle" or status.get("kind") or status.get("app") != "codex"
                or len(argv) < 8 or argv[1:3] != ["--no-daemon", "--cd"]
                or argv[4:8] != ["--sandbox", "read-only", "--ask-for-approval", "never"]
                or not stream.root.samefile(argv[3]) or job.get("agent") != "codex"
                or fg.get("name") != job.get("agent") or not row.get("pid") or fg.get("pid") != row["pid"]):
            raise ValueError("Helper is busy, waiting for input, or no longer running its assigned agent")
    elif row.get("reason") not in ("killed", "exited"):
        raise ValueError("Inspect the interrupted helper before removing it")
    return dict(address=row["address"], created=row["created_ms"], parent=caller, turn=row["turn"],
                state=row["state"], pid=row.get("pid"), status_ms=row.get("status_ms"))


def retire(stream, name, ticket, bounded):
    current = preview(stream, name, ticket["parent"], bounded)
    if current != ticket:
        raise ValueError("Helper changed since the retirement request")
    addr = ticket["address"]
    if ticket["state"] == "live":
        # Herdr checks idle at delivery. A user or another agent can start a
        # new turn after preview; an unconditional kill would stop that work.
        bounded([HC, "send", "--if", "idle", addr, "/exit"], stream.root, seconds=8)
    deadline = time.monotonic() + 4
    while True:
        row = owned_helper(stream, addr, bounded)
        if (row["created_ms"] != ticket["created"] or row["parent"] != ticket["parent"]
                or row.get("name") != name or not stream.enabled()):
            raise ValueError("Retirement target changed; its terminal was kept")
        if row.get("state") == "finished":
            bounded([HC, "rm", addr], stream.root, seconds=4)
            return f"Retired research helper {name}.\n"
        if time.monotonic() >= deadline:
            raise ValueError("Helper has not finished exiting; its terminal was kept")
        time.sleep(0.1)
