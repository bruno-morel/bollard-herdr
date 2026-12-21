"""Bounded check execution. Only the coordinator writes state or receipts."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time

WAIT_SECONDS = 310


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


@contextmanager
def host_slot(on_wait=None, timeout=WAIT_SECONDS):
    """A single batch owns this user's host budget, including across worktrees."""
    folder = Path.home()/".local/state/repo-tools"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder/"validation.lock").open("a") as lock:
        start = time.monotonic()
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() - start >= timeout:
                    raise RuntimeError("Host validation capacity is busy. Retry when the active checks finish.")
                if on_wait:
                    on_wait()
                time.sleep(.5)
        yield time.monotonic() - start


def run(root, checks, receipts, artifacts, results, execute, progress, tick, *, review):
    """Schedule at most two misses. Drain both before passing a barrier."""
    rows = {}
    budget = WAIT_SECONDS

    def record(index, row):
        if (not isinstance(row, dict) or row.get("id") != checks[index]["id"]
                or type(row.get("exit_code")) is not int):
            raise RuntimeError("Invalid check result")
        rows[index] = row
        results[:] = [rows[i] for i in sorted(rows)]
        if not review:
            print(("Reused " if row.get("reused_from") else f"Exit {row['exit_code']}: ") + row["id"], flush=True)

    def serial(i):
        return i + 1 if review else 1

    def queued():
        nonlocal waiting
        if not waiting:
            progress([], True)
            waiting = True
        tick()

    for batch in groups(root, checks):
        pending = []
        for i in batch:
            cached = receipts.lookup(checks[i], artifacts, serial(i))
            if cached is None:
                pending.append(i)
            else:
                record(i, cached)
        while pending:
            waiting = False
            with host_slot(queued, budget) as waited:
                budget -= waited
                pair = [checks[i] for i in pending[:2]]
                # Revalidate any local pin after waiting or an earlier command.
                count = 2 if len(pair) == 2 and len(groups(root, pair)) == 1 and has_room(pair) else 1
                batch_ids = pending[:count]
                del pending[:count]
                for i in batch_ids:
                    receipts.invalidate(checks[i]["id"])
                progress([checks[i]["id"] for i in batch_ids], False)
                if count == 1:
                    i = batch_ids[0]
                    record(i, execute(checks[i], serial(i), tick))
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
    if len(rows) != len(checks):
        raise RuntimeError("Missing check results")
