"""Commands that a managed Work or Studio session may run with stream consent."""
import hashlib
import os
from pathlib import Path
import pwd
import re
import selectors
import signal
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit
import time

from repo_stream_download import download
import repo_stream_git
import repo_stream_hc
import repo_stream_compose as compose


class Manual(ValueError):
    """Leave this operation to the usual command approval path."""


def host_env():
    # Neither repository configuration nor the caller selects executable plugins,
    # Docker endpoints, Git directories, curl proxies or a shell.
    return {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "HOME": str(Path.home()), "LC_ALL": "C"}


def git(cwd, *args):
    return subprocess.check_output(
        ["/usr/bin/git", *args], cwd=cwd, env=host_env(), text=True,
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4).strip()


class Stream:
    def __init__(self, cwd, name):
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise Manual("Invalid stream name")
        self.name = name
        self.root = Path(git(cwd, "rev-parse", "--show-toplevel")).resolve()
        common = (self.root / git(self.root, "rev-parse", "--git-common-dir")).resolve()
        self.common = common
        admin = Path(git(self.root, "rev-parse", "--absolute-git-dir")).resolve()
        if (git(self.root, "symbolic-ref", "--short", "HEAD") != "codex/" + name
                or not admin.parent.samefile(common / "worktrees")
                or not Path((admin / "gitdir").read_text().strip()).samefile(self.root / ".git")):
            raise Manual("This checkout is not the selected linked stream")
        # Git removes the grant with this worktree, even if its name is reused.
        self.admin = admin
        self.marker = admin / "bollard-auto-confirm"
        key = hashlib.sha256(os.fsencode(common)).hexdigest()[:16]
        self.repo_key = key
        self.project = f"work-{key}-{name}"

    def enabled(self):
        return not self.marker.is_symlink() and self.marker.is_file() and self.marker.read_bytes() == b"1\n"

    def enabled_peer(self, checkout, name):
        peer = Stream(checkout, name)
        if not (peer.root.samefile(checkout) and self.common.samefile(peer.common) and self.enabled() and peer.enabled()):
            raise Manual("Both streams must be opted in and belong to the same repository")
        return peer

    def directory(self, cwd):
        current = Path(cwd).resolve(strict=True)
        for parent in (current, *current.parents):
            if parent.samefile(self.root):
                return str(current.relative_to(parent))
        raise Manual("Working directory outside this stream")

    def file(self, cwd, text, directory=False):
        path = (cwd / text).resolve(strict=True)
        if path != self.root and self.root not in path.parents:
            raise Manual("Path outside this stream")
        if any(part.casefold() == ".git" for part in path.relative_to(self.root).parts) or not (path.is_file() or directory and path.is_dir()):
            raise Manual("Use a regular file or directory in this worktree")
        return str(path)


def new_stream_default():
    # A checkout or alternate HOME must never supply the host's consent.
    uid = os.getuid()
    home = Path(pwd.getpwuid(uid).pw_dir)
    if Path.home() != home:
        return False
    config = home / ".config" / "bollard"
    try:
        for parent in (config.parent, config):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
                return False
        path = config / "auto-confirm-new"
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            return (stat.S_ISREG(info.st_mode) and info.st_uid == uid
                    and not info.st_mode & 0o077 and f.read(3) == b"1\n")
    except OSError:
        return False


def initialize_new_stream(cwd, name):
    # Only called at branch creation. A missing marker later means Off, even
    # on a host that starts new streams with auto-confirm enabled.
    if new_stream_default():
        stream = Stream(cwd, name)
        try:
            fd = os.open(stream.marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return
        with os.fdopen(fd, "wb") as f:
            f.write(b"1\n")


def bounded(argv, cwd, seconds=30, *, max_bytes=65536, require_complete=False, env=None):
    with subprocess.Popen(argv, cwd=cwd, env=host_env() if env is None else env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True) as proc:
        end = time.monotonic() + seconds
        chunks = bytearray()
        try:
            with proc.stdout, selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    if not selector.select(max(0, end - time.monotonic())) or time.monotonic() >= end:
                        raise Manual("Stream command timed out")
                    data = os.read(proc.stdout.fileno(), 8192)
                    if not data:
                        break
                    chunks.extend(data)
                    if len(chunks) > max_bytes:
                        if require_complete:
                            raise Manual("Command exceeds the read limit; request fewer lines")
                        return bytes(chunks[:max_bytes]).decode(errors="replace") + "\n[output limit reached]"
            if proc.wait(timeout=max(0.01, end - time.monotonic())):
                raise Manual(chunks.decode(errors="replace")[:4000] or "Command failed")
            return chunks.decode(errors="replace")
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    # macOS can refuse a group signal after sandbox-exec starts.
                    proc.kill()


def parts(args, valid):
    return all(re.fullmatch(valid, value) for value in args)


def process_listing(args):
    if args in ([], ["aux"], ["-ax"], ["-ef"], ["-A"]):
        return True
    if args[:-1] not in (["-o"], ["-Ao"], ["-axo"], ["-eo"], ["-A", "-o"], ["-ax", "-o"], ["-e", "-o"]):
        return False
    fields = {"pid", "ppid", "pgid", "user", "uid", "gid", "tty", "state", "stat", "etime", "time",
              "pcpu", "pmem", "%cpu", "%mem", "rss", "vsz", "comm", "args", "command"}
    return all(field in fields for field in args[-1].split(","))


def read_command(stream, cwd, name, args):
    def files(values, directory=False):
        return [stream.file(cwd, value, directory) for value in values]
    if name == "wc" and args[:1] == ["-c"] and len(args) == 2:
        return ["/usr/bin/wc", "-c", *files(args[1:])]
    if name == "ps" and process_listing(args):
        return ["/bin/ps", *args]
    if name == "pwd" and not args:
        return ["/bin/pwd"]
    flags = []
    args = list(args)
    while args and args[0].startswith("-"):
        flag = args.pop(0)
        if flag == "--":
            break
        flags.append(flag)
    if name == "ls" and parts(flags, r"-[alhtrd1S]+"):
        return ["/bin/ls", *flags, *files(args or ["."], True)]
    if name in ("tail", "head"):
        if flags == ["-n"] and args and re.fullmatch(r"[1-9][0-9]{0,3}", args[0]):
            flags.append(args.pop(0))
        elif not parts(flags, r"-[1-9][0-9]{0,3}"):
            raise Manual("Unsupported line count")
        if args:
            return ["/usr/bin/" + name, *flags, *files(args)]
    if name == "grep" and parts(flags, r"-[inFExvchHlo]+") and len(args) >= 2:
        return ["/usr/bin/grep", *flags, "-e", args[0], *files(args[1:])]
    if name == "sed" and flags == ["-n"] and len(args) >= 2 and re.fullmatch(
            r"(?:[1-9][0-9]*|\$)(?:,(?:[1-9][0-9]*|\$))?p", args[0]):
        return ["/usr/bin/sed", "-n", args[0], *files(args[1:])]
    raise Manual("Use the normal approval flow for this command")


def container_listing(args, project_label):
    """Build a read-only listing on the local socket, including named standalone test containers."""
    options = []
    named = False
    words = iter(args)
    for word in words:
        if word in ("--all", "--quiet", "--no-trunc", "--latest", "--size") or re.fullmatch(r"-[aqls]+", word):
            options.append(word)
            continue
        flag, equals, value = word.partition("=")
        if flag not in ("--filter", "-f", "--format", "--last", "-n"):
            raise Manual("Unsupported container listing option")
        value = value if equals else next(words, "")
        if flag in ("--filter", "-f"):
            key, _, pattern = value.partition("=")
            if key == "name" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,254}", pattern):
                named = True
            elif not (key in ("status", "health", "id") and re.fullmatch(r"[a-zA-Z0-9_-]+", pattern)):
                raise Manual("Unsupported container listing filter")
            flag = "--filter"
        elif flag == "--format":
            # Only field substitutions and literal separators. No template functions.
            if value not in ("json", "table") and not (0 < len(value) <= 512 and re.fullmatch(
                    r"(?:table )?(?:\{\{\.[A-Za-z]+\}\}|[ \t,:/|._-]|\\t)+", value)):
                raise Manual("Unsupported container listing format")
        elif not re.fullmatch(r"[1-9][0-9]{0,3}", value):
            raise Manual("Expected a positive container count")
        options.extend([flag, value])
    if not named:
        options.extend(["--filter", project_label])
    return options


def docker_command(stream, cwd, args, execute, *, check_only=False, pipe_limit=None):
    if args[:1] == ["compose"]:
        try:
            result = compose.config(stream, cwd, args[1:], execute, check_only)
        except ValueError as exc:
            raise Manual(str(exc)) from exc
        if result is not NotImplemented:
            return result
    docker_paths = ("/usr/local/bin/docker", "/opt/homebrew/bin/docker", "/usr/bin/docker",
                    "/Applications/Docker.app/Contents/Resources/bin/docker")
    docker = next((p for p in docker_paths if os.access(p, os.X_OK)), None)
    if not docker:
        raise Manual("Docker CLI is unavailable")
    socket = next((p for p in (Path.home() / ".docker/run/docker.sock", Path("/var/run/docker.sock"))
                   if p.is_socket()), None)
    if socket is None:
        raise Manual("A local Docker socket is required")
    def invoke(*items, **limits):
        if check_only and (items[0] in ("run", "stop", "rm") or "prune" in items[:2]):
            return ""
        return execute([docker, "--host", "unix://" + str(socket), *items], cwd, **limits)
    project = stream.project
    label = "label=com.docker.compose.project=" + project
    def containers(all_states, service=None, lifecycle=None):
        filters = ["--filter", "label=com.docker.compose.service=" + service] if service else []
        if lifecycle:
            filters.extend(["--filter", "label=com.docker.compose.oneoff=False"])
            states = {"start": ("created", "exited"), "stop": ("running", "paused", "restarting"),
                      "pause": ("running",), "unpause": ("paused",), "kill": ("running", "paused")}
            for state in states.get(lifecycle, ()):
                filters.extend(["--filter", "status=" + state])
        listed = invoke("ps", *(["-a"] if all_states else []), "--no-trunc", "--filter", label, *filters, "--format", "{{.ID}}")
        ids = listed.split()
        if not parts(ids, r"[0-9a-f]{64}"):
            raise Manual("Unexpected container ID")
        return ids
    def prune(kind):
        return invoke(kind, "prune", "--force", "--filter", label)
    if args[:1] == ["_health"]:
        port = args[1]
        if not any(re.search(r"(?:0\.0\.0\.0|127\.0\.0\.1):" + port + r"->", line)
                   for line in invoke("ps", "--filter", label, "--format", "{{.Ports}}").splitlines()):
            raise Manual("Port is not published by this stream")
        if check_only:
            return
        return execute(["/usr/bin/curl", "-q", "--noproxy", "*", "--max-time", "5",
                        *args[2:]], cwd)
    if args[:1] == ["ps"] or args[:2] in (["container", "ls"], ["container", "list"], ["container", "ps"]):
        options = container_listing(args[1:] if args[0] == "ps" else args[2:], label)
        if check_only:
            return
        limits = {"max_bytes": pipe_limit, "require_complete": True} if pipe_limit is not None else {}
        return invoke("ps", *options, **limits)
    if args[:1] == ["compose"] and len(args) >= 2:
        verb, tail = args[1], args[2:]
        if verb in compose.READ_FLAGS:
            try:
                return compose.inspect_project(verb, tail, project, invoke, check_only)
            except ValueError as exc:
                raise Manual(str(exc)) from exc
        if verb == "version" and tail in ([], ["--short"], ["--format", "json"]):
            return None if check_only else invoke("compose", "version", *tail)
        if verb in ("start", "stop", "restart", "pause", "unpause", "kill") and parts(tail, compose.NAME):
            if check_only:
                return
            # Operate only on existing stream containers. Compose files cannot
            # change the selected IDs, run host hooks or create new containers.
            targets = []
            for service in dict.fromkeys(tail or [None]):
                targets.extend(containers(True, service, verb))
            return invoke(verb, *targets) if targets else ""
    if args in (["compose", "down"], ["compose", "down", "--remove-orphans"],
                ["compose", "rm"], ["compose", "rm", "-f"], ["compose", "rm", "--force"]):
        # Use project-labelled immutable IDs. Repo-defined Compose lifecycle
        # hooks, external providers and volumes must never run during auto-confirm.
        if check_only:
            return
        if args[1] == "rm":
            return prune("container")
        ids = containers(True)
        if ids:
            invoke("stop", "--time", "5", *ids)
            invoke("rm", *ids)
        return prune("network")
    if len(args) >= 2 and args[0] in ("container", "network", "image") and args[1:] in (["prune"], ["prune", "-f"], ["prune", "--force"]):
        return prune(args[0])
    if args and args[0] == "rm":
        targets = args[1:]
        force = targets[:1] in (["-f"], ["--force"])
        if force:
            targets = targets[1:]
        if not targets or not parts(targets, r"[a-zA-Z0-9][a-zA-Z0-9_.-]*"):
            raise Manual("Expected stream container IDs or names")
        owned = set(containers(True))
        ids = [invoke("container", "inspect", "--format", "{{.Id}}", item).strip() for item in targets]
        if not all(item in owned for item in ids):
            raise Manual("Container belongs to another project")
        return invoke("rm", *(["-f"] if force else []), *ids)
    if args[:1] == ["run"]:
        tail = args[1:]
        if tail[:1] == ["--rm"]:
            tail = tail[1:]
        if not tail or not re.fullmatch(r"[a-z0-9][a-z0-9./_:-]*(?:@sha256:[a-f0-9]{64})?", tail[0]):
            raise Manual("Run a local image without host flags or mounts")
        if check_only:
            return
        with tempfile.TemporaryDirectory(prefix="bollard-run-") as tmp:
            cid = Path(tmp) / "cid"
            try:
                return invoke("run", "--cidfile", str(cid), "--rm", "--pull=never", "--network=none", "--read-only",
                      "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
                      "--memory=256m", "--cpus=1", "--label", label.removeprefix("label="), *tail)
            finally:
                if cid.is_file():
                    target = cid.read_text().strip()
                    if re.fullmatch(r"[0-9a-f]{64}", target) and target in containers(True):
                        invoke("rm", "-f", target)
    raise Manual("Use the normal approval flow for this Docker command")


def run(cwd, name, arguments, directory=".", *, check_only=False, capture=None, pipe_limit=None):
    stream = Stream(cwd, name)
    if not stream.enabled():
        raise Manual("Auto-confirm is off for this stream")
    if not isinstance(directory, str) or not isinstance(arguments, list) or not 1 <= len(arguments) <= 64 or not all(
            isinstance(arg, str) and len(arg) <= 4096 and "\x00" not in arg for arg in arguments):
        raise Manual("Expected an argument list")
    work = Path(stream.file(stream.root, directory, directory=True))
    if not work.is_dir():
        raise Manual("Working directory must be a stream directory")
    if arguments[0] == "git":
        return repo_stream_git.read(stream, work, arguments[1:], git, bounded, check_only, pipe_limit)
    if arguments[0] == "hc":
        return repo_stream_hc.read(stream, arguments[1:], bounded, check_only=check_only)
    if arguments[0] == "curl" and len(arguments) >= 2:
        if any(arg.startswith("https://") for arg in arguments[1:]):
            try:
                return download(stream, work, arguments[1:], git, check_only=check_only, capture=capture)
            except ValueError as exc:
                raise Manual(str(exc)) from exc
        url = urlsplit(arguments[-1])
        if (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1")
                or url.username or url.password or not url.port or url.query or url.fragment
                or url.path not in ("/health", "/healthz", "/ready", "/readyz", "/livez")
                or not parts(arguments[1:-1], r"-[IfsS]+")):
            raise Manual("Use a local stream health endpoint")
        return docker_command(stream, work, ["_health", str(url.port), *arguments[1:-1],
                              f"http://127.0.0.1:{url.port}{url.path}"], bounded, check_only=check_only)
    if arguments[0] == "docker" and arguments[1:2] != ["_health"]:
        return docker_command(stream, work, arguments[1:], bounded, check_only=check_only, pipe_limit=pipe_limit)
    argv = read_command(stream, work, arguments[0], arguments[1:])
    if not check_only:
        if arguments[0] == "ps" and pipe_limit is not None:
            return bounded(argv, work, max_bytes=pipe_limit, require_complete=True)
        return bounded(argv, work)
