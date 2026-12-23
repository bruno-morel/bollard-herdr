"""Give disposable Docker checks an identity that survives their host CLI.

Only this check gets the PATH adapter. The lease is locked before spawning
it, dirtied before Docker can create anything, and removed after verification.
"""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import time
import uuid

LABEL = "io.bollard.validation"
TOOLS = Path(__file__).resolve().with_name("repo-check-tools")
NETWORK = re.compile(r"nav-map-[0-9]{8}t[0-9]{12}z")


def disposable(args):
    """Match the browser harness and isolated iOS build, never Compose or exec."""
    if args[:2] == ["network", "create"] and len(args) == 3 and NETWORK.fullmatch(args[2]):
        return 2
    if args[:1] != ["run"]:
        return None
    rest = args[1:]
    if rest[:1] == ["--rm"]:
        rest = rest[1:]
    if rest[:1] == ["-d"]:
        rest = rest[1:]
    if len(rest) < 3 or rest[0] != "--name":
        return None
    name = rest[1]
    if re.fullmatch(r"bollard-ios-[0-9a-f]{32}", name) and rest[2:5] == ["--pull=never", "--rm", "--network=none"]:
        return 1
    network, _, service = name.rpartition("-")
    if (NETWORK.fullmatch(network) and service in ("browser", "tenhumans", "tengays", "tenlez")
            and (service == "browser" or args[1] == "--rm")
            and any(rest[i:i+2] == ["--network", network] for i in range(2, min(6, len(rest))))):
        return 1
    return None


def forward(args):
    docker = os.environ["BOLLARD_CHECK_DOCKER"]
    pos = disposable(args)
    if pos:
        path = Path(os.environ["BOLLARD_CHECK_LEASE"])
        with path.open("r+b") as f:
            # A late subprocess must not create resources after its owner exited.
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                f.write(b"1")
            else:
                sys.exit("Validation worker is no longer active")
        args[pos:pos] = ["--label", LABEL + "=" + path.stem]
    os.execv(docker, [docker, *args])


def _folder():
    return Path.home()/".local/state/repo-tools/validation/docker"


def _sweep(binary, token):
    """Never clean by name or project. A missing --rm container is a normal race."""
    label = LABEL + "=" + token

    def ids(*prefix):
        found = sp.check_output([binary, *prefix, "--no-trunc", "--filter", "label="+label],
                                text=True, stderr=sp.DEVNULL, timeout=5).split()
        if not all(re.fullmatch("[a-f0-9]{64}", value) for value in found):
            raise RuntimeError("Unexpected Docker resource ID")
        return found

    for attempt in range(3):
        containers = ids("ps", "-aq")
        networks = ids("network", "ls", "-q")
        if not containers and not networks:
            return
        if attempt == 2:
            break
        # Removing by immutable ID cannot affect a replacement with the same name.
        if containers:
            # -v also releases anonymous test caches. Named volumes and binds stay intact.
            sp.run([binary, "rm", "-f", "-v", *containers], capture_output=True, timeout=10)
        if networks:
            sp.run([binary, "network", "rm", *networks], capture_output=True, timeout=8)
        time.sleep(.25)
    raise RuntimeError("Disposable Docker resources still present")


def _finish(lease, binary, path):
    if os.fstat(lease.fileno()).st_size:
        try:
            _sweep(binary, path.stem)
        except (OSError, RuntimeError, sp.SubprocessError) as exc:
            raise RuntimeError(f"Validation cleanup pending for {LABEL}={path.stem}. "
                               "Check Docker availability before retrying.") from exc
    path.unlink(missing_ok=True)


def recover():
    """Before admission, reconcile abandoned leases. Skip concurrent checks."""
    for path in _folder().glob("*.lease"):
        if path.is_symlink() or not re.fullmatch("[0-9a-f]{32}", path.stem):
            continue
        try:
            f = path.open("r+b")
        except FileNotFoundError:
            continue
        with f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            if path.exists():
                _finish(f, "docker", path)


@contextmanager
def scoped(env, argv):
    # No Docker calls on ordinary jobs. Shell wrappers may launch the browser too.
    if not any("check-navigation-map.py" in word or "repo_ios_simulator.py" in word
               for word in argv):
        yield env
        return
    binary = shutil.which("docker", path=env.get("PATH"))
    if not binary:
        yield env
        return
    folder = _folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder/(uuid.uuid4().hex+".lease")
    pending = path.with_suffix(".new")
    with pending.open("xb") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        pending.rename(path)
        try:
            yield dict(env, PATH=str(TOOLS)+os.pathsep+env.get("PATH", os.defpath),
                       BOLLARD_CHECK_DOCKER=os.path.abspath(binary), BOLLARD_CHECK_LEASE=str(path),
                       BOLLARD_CHECK_PYTHON=sys.executable)
        finally:
            _finish(f, binary, path)


if __name__ == "__main__":
    forward(sys.argv[1:])
