"""Cross-process batch scheduling for one host. Only the head can claim capacity."""
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import time
import uuid

from repo_state import write_json
import repo_check_docker

PRIORITIES = ("normal", "release", "post-merge")


class Stale(RuntimeError):
    """A queued request no longer represents this checkout."""


def order(rows, last_priority):
    """FIFO within classes. A priority batch owes the next turn to ordinary work."""
    normal, urgent = [], []
    for row in rows:
        if "started" not in row:
            (normal if row["priority"] == "normal" else urgent).append(row)
    while urgent or normal:
        last_priority = bool(urgent and (not normal or not last_priority))
        yield (urgent if last_priority else normal).pop(0)


def _try_lock(handle, mode=fcntl.LOCK_EX):
    try:
        fcntl.flock(handle, mode | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextmanager
def registry(folder):
    """Never hold this mutex while probing Docker, checking inputs or running a job."""
    path = folder/"queue.json"
    with (folder/"queue.lock").open("a") as mutex:
        fcntl.flock(mutex, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {"rows": [], "times": {}}
        before = json.dumps(state)
        for row in state["rows"][:]:
            # Kernel-owned leases disappear on exit, even after SIGKILL or PID reuse.
            lease = folder/(uuid.UUID(row["id"]).hex + ".lease")
            with lease.open("a") as probe:
                if _try_lock(probe):
                    state["rows"].remove(row)
                    lease.unlink(missing_ok=True)
        yield state
        if json.dumps(state) != before:
            write_json(path, state)


def describe(root, stream, checks, priority):
    first = checks[0] if checks else {}
    program = Path(first.get("argv", [""])[0]).name
    kind = first.get("kind")
    heavy = kind == "e2e" or program in ("docker", "docker-compose")
    # A second stream requires explicit isolation on both sides and a light job.
    share = bool(checks and root and first.get("parallel_group")
                 and kind in ("static", "unit", "e2e") and first["id"] != "bollard-ios-safari"
                 and os.environ.get("BOLLARD_CHECK_JOBS", "2") == "2")
    return dict(id=uuid.uuid4().hex, stream=stream or "validation", root=str(root or ""),
                priority=priority, entered=time.time(), heavy=heavy, share=share,
                check=first.get("id", "focused check"), limit=first.get("timeout", 300))


def _estimate(row, times):
    return min(row["limit"], times.get(row["check"], row["limit"]))


def status(me, ahead, active, times, legacy):
    now = time.time()
    eta = max([max(0, _estimate(r, times)-(now-r["started"])) for r in active] or [0])
    eta += sum(_estimate(r, times) for r in ahead)
    blocker = ", ".join(r["stream"]+" / "+r["check"] for r in active or ahead[:1])
    if not blocker:
        blocker = "previous runner" if legacy else "next available slot"
    return dict(position=len(ahead)+1, blocker=blocker, waiting_for=me["check"],
                waited_seconds=max(0, int(now-me["entered"])), priority=me["priority"],
                eta_seconds=math.ceil(eta) if eta and not legacy else None)


def summary(info, done, total):
    if info.get("capacity_wait"):
        return (f"Waiting for capacity · {done}/{total} complete · {info['waiting_for']} · "
                f"{info['blocker']} · {info['waited_seconds']}s spent waiting for capacity")
    eta = info["eta_seconds"]
    estimate = f"~{math.ceil(eta/60)} min to start" if eta else "start time unknown"
    return (f"Queued #{info['position']} · {done}/{total} complete · waiting for {info['blocker']}"
            f" · {info['waited_seconds']}s elapsed · {estimate}")


def _overlap(active, me):
    if len(active) != 1:
        return False
    other = active[0]
    return (other["share"] and me["share"] and other["root"] != me["root"]
            and not (other["heavy"] and me["heavy"]))


@contextmanager
def slot(on_wait=None, timeout=None, *, stream=None, root=None, checks=(), priority="normal",
         on_queue=None, room=None, pair_ok=None):
    """Return 1 or 2 slots. Waiting consumes no check runtime or retry budget."""
    base = Path.home()/".local/state/repo-tools"
    folder = base/"validation"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    me = describe(root, stream, checks, priority)
    lease = folder/(me["id"]+".lease")
    start = time.monotonic()
    notified = started = None
    probe_at = 0
    approved = None
    count = 0
    # Keep old exclusive-lock workers mutually exclusive across a rolling upgrade.
    with (base/"validation.lock").open("a") as legacy, lease.open("x") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX)
        try:
            with registry(folder) as state:
                state["rows"].append(me)
            while not count:
                now = time.monotonic()
                if timeout is not None and now-start >= timeout:
                    raise RuntimeError("Host validation capacity is busy")
                probe = None
                with registry(folder) as state:
                    rows = state["rows"]
                    waiting = list(order(rows, state.get("last_priority", False)))
                    index = next(i for i,r in enumerate(waiting) if r["id"] == me["id"])
                    active = [r for r in rows if "started" in r]
                    blocked = False
                    if index == 0:
                        signature = tuple(r["id"] for r in active)
                        if not active:
                            if len(checks) == 2 and len(waiting) == 1 and approved is None and now >= probe_at:
                                probe = signature
                            else:
                                count = 2 if len(waiting) == 1 and approved == ((), True) else 1
                        elif _overlap(active, me):
                            if approved == (signature, True):
                                count = 1
                            elif now >= probe_at:
                                probe = signature
                        if count and not _try_lock(legacy, fcntl.LOCK_SH):
                            blocked = True
                            count = 0
                        if count:
                            row = waiting[0]
                            row.update(started=time.time(), share=me["share"] and count == 1)
                            if count == 2:
                                row.update(check=me["check"]+" + "+checks[1]["id"],
                                           limit=max(me["limit"],checks[1].get("timeout",300)))
                            state["last_priority"] = me["priority"] != "normal"
                            started = time.monotonic()
                    info = status(me, waiting[:index], active, state["times"], blocked)
                if count:
                    break
                if probe is not None:
                    if probe:
                        other = dict(kind="e2e" if active[0]["heavy"] else "static", argv=["check"])
                        ok = bool(room and room([other, checks[0]]))
                    else:
                        ok = bool(pair_ok and pair_ok() and room and room(checks))
                    approved = (probe, ok)
                    probe_at = time.monotonic()+10
                    continue
                approved = None
                if notified is None or now-notified >= 5:
                    if on_wait:
                        on_wait()
                    if on_queue:
                        on_queue(info)
                    notified = now
                time.sleep(.5 if timeout is None else min(.5, timeout))
            # No Docker I/O while holding the queue registry mutex.
            repo_check_docker.recover()
            yield count
        finally:
            with registry(folder) as state:
                state["rows"] = [r for r in state["rows"] if r["id"] != me["id"]]
                if started is not None:
                    times = state["times"]
                    elapsed = max(1, round(time.monotonic()-started))
                    key = row["check"]
                    times[key] = round((times.get(key, elapsed)+elapsed)/2)
                    state["times"] = dict(list(times.items())[-128:])
            lease.unlink(missing_ok=True)
