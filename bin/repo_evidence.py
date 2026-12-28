"""Local, per-stream check receipts. Never cache independent verdicts."""

import hashlib
import json
import os
from pathlib import Path
import re
import time

from repo_state import write_json
from repo_test_report import summary

# Deliberately not a blanket docs/ or *.md exception. Fixtures and product
# documentation outside this small controller-owned set remain test inputs.
ORIGINAL_HANDOFF = frozenset((
    "context.md", "acceptance.md", "implementation.md", "implementation-plan.md",
    "roles/work.md", "roles/studio.md", "review-guide.md", "validation-plan.json",
    "review-input.json", "tests-input.json",
))
HANDOFF = ORIGINAL_HANDOFF | {"brief.md", "decisions.md", "references.md"}
AGE_LIMIT = 72 * 3600
PRODUCTION_AGE_LIMIT = 6 * 3600


def metadata(rel, stream, *, legacy=False):
    prefix = "docs/handoffs/" + stream + "/"
    return rel.startswith(prefix) and rel[len(prefix):] in (ORIGINAL_HANDOFF if legacy else HANDOFF)


def command(check):
    definition = dict(check, cwd=check.get("cwd", "."), timeout=check.get("timeout", 120))
    definition.pop("parallel_group", None)  # Scheduling alone changes no test input.
    return definition


def sensitive(check, *, legacy=False):
    """Inventory and direct handoff checks also depend on the exact Git snapshot."""
    args = " ".join(check["argv"] + [check.get("cwd", ".")])
    if re.search(r"\bgit\b|handoffs/|review-input\.json|tests-input\.json|validation-plan\.json", args):
        return True
    return not legacy and any(name in args for name in HANDOFF)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def settings(root, stream, common):
    # Include ignored inputs without copying their contents into status or logs.
    key = hashlib.sha256(os.fsencode(common.resolve())).hexdigest()[:16]
    state = Path(os.environ.get("XDG_STATE_HOME", str(Path.home()/".local/state")))
    work = state / "repo-tools/work" / key / stream
    files = [root / ".env", root / ".env.local", root / ".env.test",
             work / "compose.env", work / "compose.work.json", work / "state.env"]
    return [hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None for p in files]


def source_hash(root, stream, common):
    seed = ["git-tests-v1", str(root.resolve()), "codex/" + stream, settings(root, stream, common)]
    return hashlib.sha256(json.dumps(seed, sort_keys=True).encode())


def compatible_source(root, stream, git, head, current):
    """Reconstruct a clean v1 index, never infer its contents from a list of edited paths."""
    if not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        return None
    try:
        common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        old = source_hash(root, stream, common)
        projected = old.copy()
        entries = []
        for entry in git(root, "ls-tree", "-rz", head, raw=True).split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            rel = os.fsdecode(name)
            if rel.startswith(("scratch/", f"docs/handoffs/{stream}/reviews/")) or metadata(rel, stream, legacy=True):
                continue
            if kind != b"blob":
                return None
            entries.append((mode + b" " + oid + b" 0\t" + name, rel))
        for entry, rel in sorted(entries):
            old.update(b"INDEX" + entry + b"\0")
            if not metadata(rel, stream):
                projected.update(b"INDEX" + entry + b"\0")
        if projected.hexdigest() == current:
            return old.hexdigest()
    except (OSError, RuntimeError, ValueError):
        pass  # Pruned commit, unavailable worktree, etc. Run the check normally.
    return None


def test_inputs(source, checks, exact, *, legacy=False):
    inputs = {x["id"]: digest([source, exact if sensitive(x, legacy=legacy) else None, command(x)])
              for x in checks}
    return dict(algorithm="git-tests-v1" if legacy else "git-tests-v2", source=source, inputs=inputs,
                digest=digest([source, inputs, list(inputs)]))


def reusable(row):
    counts = row.get("native_summary") or {}
    return (type(row.get("exit_code")) is int and row["exit_code"] == 0
            and not row.get("runner_error") and isinstance(counts, dict)
            and not any(counts.get(k) for k in ("failed", "flaky", "skipped"))
            and counts.get("total", 1) != 0)


class Receipts:
    """Only the latest attempt per ID can be reused. Workers are mutually exclusive."""

    def __init__(self, runtime, root, fp, fresh, safe, *, compatible=None, max_age=AGE_LIMIT):
        self.file = runtime / "check-receipts.json"
        self.root, self.fp, self.fresh, self.safe = root, fp, fresh, safe
        self.compatible = compatible
        self.max_age = max_age
        try:
            rows = json.loads(self.file.read_text())
            self.rows = rows if isinstance(rows, dict) else {}
        except (OSError, ValueError):
            self.rows = {}

    def invalidate(self, ident):
        if ident in self.rows:
            del self.rows[ident]
            write_json(self.file, self.rows)

    def key(self, check):
        return digest([self.fp["inputs"][check["id"]], command(check)])

    def candidate(self, check):
        """Read and validate an existing receipt without copying or updating it."""
        ident = check["id"]
        if self.fresh or not check.get("reuse", True) or ident not in self.rows:
            return None
        try:
            record = self.rows[ident]
            if not 0 <= time.time()-record["at"] <= self.max_age:
                return None
            if record["key"] != self.key(check):
                if not self.compatible or sensitive(check):
                    return None
                previous = test_inputs(self.compatible, [check], None, legacy=True)
                if record["key"] != digest([previous["inputs"][ident], command(check)]):
                    return None
            row = record["result"]
            if (row["id"] != ident or row["argv"] != check["argv"] or row["kind"] != check["kind"]
                    or not reusable(row) or not row["log"].startswith(("scratch/tests/", "scratch/reviews/"))):
                return None
            path = self.safe(self.root, row["log"])
            if not path.is_file() or path.stat().st_size > 8_000_000:
                return None
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                return None
            text = data.decode(errors="replace")
            row = dict(row, native_summary=summary(text))
            if not reusable(row):
                return None
        except (RuntimeError, OSError, KeyError, TypeError, ValueError, AttributeError):
            return None
        return row, data, text

    def lookup(self, check, artifacts, serial):
        candidate = self.candidate(check)
        if candidate is None:
            return None
        row, data, text = candidate
        ident = check["id"]
        log = artifacts / f"{ident}-{serial}.log"
        with log.open("xb") as out:
            out.write(data)
        return dict(row, reused_from=row["log"], log=str(log.relative_to(self.root)),
                    tail=text[-12000:], truncated=len(text)>12000)

    def run(self, check, artifacts, serial, execute):
        row = self.lookup(check, artifacts, serial)
        if row is not None:
            return row
        # A crash, a timeout or a failed rerun must supersede any older pass.
        self.invalidate(check["id"])
        return execute()

    def publish(self, checks, results, current=None):
        if not self.fp.get("inputs"):
            return  # Pre-upgrade request
        for check, row in zip(checks, results):
            if current and current.get("inputs", {}).get(check["id"]) != self.fp["inputs"][check["id"]]:
                continue
            if row.get("reused_from") or not check.get("reuse", True) or not reusable(row):
                continue
            if (check["id"], check["argv"], check["kind"]) != (row.get("id"), row.get("argv"), row.get("kind")):
                continue
            key = self.key(check)
            result = {k:v for k,v in row.items() if k != "tail"}
            # Final publication must not renew an earlier checkpoint.
            old = self.rows.get(check["id"])
            if isinstance(old, dict) and old.get("key") == key and old.get("result") == result:
                continue
            self.rows[check["id"]] = dict(key=key, at=time.time(), result=result)
        if self.rows:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.file, dict(list(self.rows.items())[-32:]))
