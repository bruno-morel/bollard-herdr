"""Local, per-stream check receipts. Never cache independent verdicts."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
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
    if check.get("id") == "bollard-assets":
        return True  # The built-in smoke checks the staging area as well as disk.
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


def hash_index(h, entries):
    for entry in sorted(entries.values()):
        h.update(b"INDEX" + entry + b"\0")
    return h.hexdigest()


def worktree_entry(path, name, st, fmt, *, capture=None):
    """Form an in-memory blob entry without running Git filters or writing objects."""
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError("Unsupported file or symlink in test inputs: " + os.fsdecode(name))
    if fmt not in ("sha1", "sha256"):
        raise RuntimeError("Unsupported Git object format")
    blob = hashlib.new(fmt, usedforsecurity=False)
    blob.update(b"blob %d\0" % st.st_size)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            blob.update(chunk)
            if capture is not None:
                capture.extend(chunk)
        after = os.fstat(f.fileno())
    if (st.st_size, st.st_mtime_ns, st.st_ino, st.st_mode) != (
            after.st_size, after.st_mtime_ns, after.st_ino, after.st_mode):
        raise RuntimeError("Source changed while checking freshness")
    mode = b"100755" if st.st_mode & stat.S_IXUSR else b"100644"
    return mode + b" " + blob.hexdigest().encode() + b" 0\t" + name


def before_staging(root, stream, git, safe, current):
    """Rebuild old mixed index/working-tree inputs for a just-committed edit.

    File times only order a bounded set of possible staging boundaries. A hit
    requires the entire old index, working bytes, modes, environment and command
    to reproduce the saved key. Any uncertainty leaves a cache miss.
    """
    try:
        common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        seed = source_hash(root, stream, common)
        head = git(root, "rev-parse", "HEAD")
        entries = {}
        for entry in git(root, "ls-tree", "-rz", head, raw=True).split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            rel = os.fsdecode(name)
            if rel.startswith(("scratch/", f"docs/handoffs/{stream}/reviews/")) or metadata(rel, stream):
                continue
            if kind != b"blob":
                return ()
            entries[name] = mode + b" " + oid + b" 0\t" + name
        if hash_index(seed.copy(), entries) != current:
            return ()
        diff = git(root, "diff", "--raw", "-z", "--no-abbrev", "--no-renames",
                   "--no-ext-diff", head+"^", head, "--", raw=True).split(b"\0")
        changes = []
        for meta, name in zip(diff[::2], diff[1::2]):
            if name not in entries:
                continue
            old, new, oid, _, status = meta[1:].split()
            if status not in (b"M", b"A") or new not in (b"100644", b"100755"):
                continue
            path = safe(root, os.fsdecode(name))
            st = path.lstat()
            changes.append((st.st_mtime_ns, name, old, oid, path, st))
        sources = []
        overlay = {}
        remaining = 8_000_000
        for _, name, mode, oid, path, st in sorted(changes, reverse=True)[:32]:
            remaining -= st.st_size
            contents = bytearray(str(stat.S_IMODE(st.st_mode)).encode())
            fmt = "sha1" if len(head) == 40 else "sha256"
            if remaining < 0 or worktree_entry(path, name, st, fmt, capture=contents) != entries[name]:
                break
            if mode == b"000000":
                del entries[name]
            else:
                entries[name] = mode + b" " + oid + b" 0\t" + name
            overlay[name] = contents
            h = seed.copy()
            hash_index(h, entries)
            for key in sorted(overlay):
                h.update(b"WORKTREE" + key + b"\0")
                h.update(overlay[key])
            sources.append(h.hexdigest())
        return sources
    except (RuntimeError, OSError, ValueError, KeyError):
        return ()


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

    def __init__(self, runtime, root, fp, fresh, safe, *, compatible=None, max_age=AGE_LIMIT,
                 prior_sources=None):
        self.file = runtime / "check-receipts.json"
        self.root, self.fp, self.fresh, self.safe = root, fp, fresh, safe
        self.compatible = compatible
        self.prior_sources = prior_sources
        self.previous = None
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
            scoped = self.fp.get("development_inputs", {}).get(ident)
            if record["key"] != self.key(check) and not (scoped and scoped == record.get("development_key")):
                if sensitive(check):
                    return None
                if self.previous is None:
                    self.previous = list(self.prior_sources() if self.prior_sources else ())
                    if self.compatible:
                        self.previous.append(self.compatible)
                if not any(record["key"] == digest([test_inputs(source, [check], None)["inputs"][ident],
                                                     command(check)]) for source in self.previous):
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
            scoped = self.fp.get("development_inputs", {}).get(check["id"])
            if scoped:
                self.rows[check["id"]]["development_key"] = scoped
        if self.rows:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.file, dict(list(self.rows.items())[-32:]))
