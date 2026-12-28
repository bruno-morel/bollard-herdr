"""Bounded check execution. Only the coordinator writes state or receipts."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from repo_validation import slot as host_slot
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time


def pressure(checks):
    """Single-job admission for the disposable browsers and simulator on macOS."""
    if sys.platform != "darwin" or not any(
            any("check-navigation-map.py" in arg or "repo_ios_simulator.py" in arg
                for arg in check["argv"]) for check in checks):
        return None
    try:
        cores, level = map(int, _read("/usr/sbin/sysctl", "-n", "hw.logicalcpu",
                                     "kern.memorystatus_vm_pressure_level").split())
        if level != 1:
            return "macOS memory pressure"
        if os.getloadavg()[0] >= cores:
            return "high host load"
        thermal = _read("/usr/bin/pmset", "-g", "therm")
        if re.search(r"CPU_(?:Scheduler|Speed)_Limit\s*=\s*(?!100\b)\d+", thermal):
            return "CPU throttling"
    except (ValueError, OSError, sp.SubprocessError):
        return "host capacity data unavailable"
    return None


# A shared budget for the whole suite. No command, slot or reviewer is
# running during backoff. Five-second heartbeats keep the worker visible.
CAPACITY_WAITS = 360
WAIT_SECONDS = 5
SAFARI_BUSY = "iOS simulator check incomplete: Host busy. Defer iOS validation until the host is idle."


def group_for(root, check):
    """Unmarked plans stay serial unless the operator verified this exact runner."""
    if "parallel_group" in check:
        return check["parallel_group"]
    args = check["argv"]
    if (check["kind"] != "e2e" or check.get("cwd", ".") != "." or len(args) < 2
            or args[0] != "python3" or not args[1].endswith(".py") or args[1].startswith("-")):
        return None
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config"))
    try:
        pin = json.loads((config/"bollard/parallel-runner.json").read_text())
        path = root / args[1]
        if (type(pin["version"]) is int and pin["version"] == 1 and pin["worktrees"] == str(root.resolve().parent)
                and args[1] == pin["script"] and path.resolve().relative_to(root.resolve()).as_posix() == args[1]
                and path.is_file() and path.stat().st_size <= 1_000_000
                and hashlib.sha256(path.read_bytes()).hexdigest() == pin["sha256"]):
            return "pinned:" + pin["sha256"]
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        pass
    return None


def groups(root, checks):
    """Contiguous groups only. A serial or differently labelled step is a barrier."""
    batches = []
    last = None
    for i, check in enumerate(checks):
        group = group_for(root, check)
        if group and group == last:
            batches[-1].append(i)
        else:
            batches.append([i])
        last = group
    return batches


def _read(*args):
    return sp.run(args, capture_output=True, check=True, timeout=4, text=True).stdout.strip()


def _docker_room():
    cores, memory = map(int, _read("docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}").split())
    if cores < 8 or memory < 16 * 2**30:
        return False
    usage = _read("docker", "stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}")
    cpu = used = 0
    for line in usage.splitlines():
        percent, size = line.split()[:2]
        match = re.fullmatch(r"([\d.]+)([KMGT]iB|B)", size)
        if not match or not re.fullmatch(r"[\d.]+%", percent):
            return False
        cpu += float(percent[:-1])
        used += float(match[1]) * 1024 ** ("B", "KiB", "MiB", "GiB", "TiB").index(match[2])
    return cpu < cores * 35 and memory - used >= 12 * 2**30


def has_room(pair):
    """Admission only. Never stop a running check when load changes."""
    if os.environ.get("BOLLARD_CHECK_JOBS", "2") != "2":
        return False
    try:
        if sys.platform == "darwin":
            cores, memory, pressure = map(int, _read("/usr/sbin/sysctl", "-n", "hw.physicalcpu",
                "hw.memsize", "kern.memorystatus_vm_pressure_level").split())
            if memory < 16 * 2**30 or pressure != 1:
                return False
            thermal = _read("/usr/bin/pmset", "-g", "therm")
            for key in ("CPU_Scheduler_Limit", "CPU_Speed_Limit"):
                if not re.search(rf"\b{key}\s*=\s*100\b", thermal):
                    return False
        elif sys.platform == "linux":
            cores = len(os.sched_getaffinity(0))
            available = re.search(r"MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text())
            if not available or int(available[1]) < 8 * 2**20:
                return False
        else:
            return False
        if cores < 4 or not 0 <= os.getloadavg()[0] < cores * .75:
            return False
        heavy = any(c["kind"] == "e2e" or Path(c["argv"][0]).name in ("docker", "docker-compose") for c in pair)
        return not heavy or (cores >= 6 and _docker_room())
    except (OSError, ValueError, IndexError, AttributeError, sp.SubprocessError):
        return False


def run(root, checks, receipts, artifacts, results, execute, progress, tick, *, review,
        stream=None, priority="normal", on_queue=None, validate=None, checkpoint=None,
        stop_on_failure=False):
    """Schedule at most two misses. Drain both before passing a barrier."""
    rows = {}
    waits = 0
    deferred = {}

    def record(index, row):
        if (not isinstance(row, dict) or row.get("id") != checks[index]["id"]
                or type(row.get("exit_code")) is not int):
            raise RuntimeError("Invalid check result")
        if index in deferred:
            row["deferred_attempt"] = deferred[index]
        rows[index] = row
        results[:] = [rows[i] for i in sorted(rows)]
        if checkpoint and not row.get("reused_from") and row["exit_code"] == 0:
            checkpoint(checks[index], row)
        if not review:
            print(("Reused " if row.get("reused_from") else f"Exit {row['exit_code']}: ") + row["id"], flush=True)

    def serial(i):
        if i in deferred:
            return "retry-1"
        return i + 1 if review else 1

    def queued():
        nonlocal waiting
        if not waiting:
            progress([], True)
            waiting = True
        if not on_queue:
            tick()

    def backoff(check, reason):
        nonlocal waits
        if waits >= CAPACITY_WAITS:
            raise RuntimeError("Capacity wait expired for " + check["id"] + ": " + reason)
        queued()
        if on_queue:
            on_queue(dict(position=None, blocker=reason, waiting_for=check["id"], priority=priority,
                          waited_seconds=waits * WAIT_SECONDS, eta_seconds=None, capacity_wait=True))
        waits += 1
        time.sleep(WAIT_SECONDS)

    for batch in groups(root, checks):
        pending = []
        for i in batch:
            cached = receipts.lookup(checks[i], artifacts, serial(i))
            if cached is None:
                pending.append(i)
            else:
                record(i, cached)
        waiting = False
        recheck = None
        while pending:
            pair = [checks[i] for i in pending[:2]]
            reason = recheck or pressure(pair[:1])
            recheck = None
            if reason:
                backoff(pair[0], reason)
                continue
            if len(pair) == 2 and pressure(pair[1:]):
                pair = pair[:1]
            waited_before_slot = waiting
            waiting = False
            with host_slot(queued, root=root, stream=stream, checks=pair, priority=priority,
                           on_queue=on_queue, room=has_room,
                           pair_ok=lambda: len(groups(root, pair)) == 1) as count:
                if (waiting or waited_before_slot) and validate:
                    validate()
                if waiting:
                    recheck = pressure(pair[:count])
                if recheck:
                    # Host load changed while waiting. Release the lease
                    # before sleeping, so unrelated work can still proceed.
                    continue
                waiting = False
                # A local runner pin can change during admission or a Docker probe.
                if count == 2 and len(groups(root, pair)) != 1:
                    count = 1
                batch_ids = pending[:count]
                del pending[:count]
                for i in batch_ids:
                    receipts.invalidate(checks[i]["id"])
                progress([checks[i]["id"] for i in batch_ids], False)
                if count == 1:
                    i = batch_ids[0]
                    row = execute(checks[i], serial(i), tick)
                    # The simulator rechecks load immediately before building.
                    # Retry just that race once, with a separate log. Never
                    # replay assertion failures, timeouts or arbitrary exit 75.
                    if (checks[i]["id"] == "bollard-ios-safari" and i not in deferred
                            and isinstance(row, dict) and row.get("id") == checks[i]["id"]
                            and row.get("exit_code") == 75 and row.get("runner_error") == SAFARI_BUSY):
                        deferred[i] = {k: v for k, v in row.items() if k != "tail"}
                        pending.insert(0, i)
                        recheck = "high host load before Safari startup"
                        continue
                    record(i, row)
                else:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        active = {pool.submit(execute, checks[i], serial(i), None): i for i in batch_ids}
                        while active:
                            done, _ = wait(active, timeout=1, return_when=FIRST_COMPLETED)
                            for future in done:
                                record(active.pop(future), future.result())
                            if done and active:
                                progress([checks[i]["id"] for i in active.values()], False)
                            tick()
                if review:
                    for i in batch_ids:
                        if rows[i].get("runner_error"):
                            raise RuntimeError(rows[i]["runner_error"])
            progress([], False)
            # Review-owned prerequisites cannot reach the reviewer after a
            # failure. Finish the admitted pair and leave later receipts alone.
            if stop_on_failure and any(rows[i]["exit_code"] for i in batch_ids):
                return
    if len(rows) != len(checks):
        raise RuntimeError("Missing check results")
