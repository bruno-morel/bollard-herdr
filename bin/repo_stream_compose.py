"""Read a worktree's Compose model and inspect its existing Docker project."""
import json
import os
from pathlib import Path
import re
import tempfile

from repo_compose import compose_file


NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
CONFIG_FLAGS = {"--services", "--profiles", "--images", "--networks", "--volumes", "--models",
                "-q", "--quiet", "--no-interpolate", "--no-env-resolution", "--no-normalize",
                "--no-path-resolution", "--no-consistency"}
READ_FLAGS = {
    "ps": {"-a", "--all", "-q", "--quiet", "--services", "--no-trunc"},
    "images": {"-q", "--quiet"},
    "volumes": {"-q", "--quiet"},
    "top": set(),
    "port": set(),
    "logs": {"--no-color", "--no-log-prefix", "-t", "--timestamps"},
    "stats": {"--no-stream", "-a", "--all", "--no-trunc"},
}
# Compose can follow includes, env files and symlinks while parsing a project.
# Config gets read access to this checkout and no network, writes or Docker socket.
CONFIG_SANDBOX = """(version 1)(deny default)(import "system.sb")
(allow process-exec file-read* file-map-executable (literal (param "BIN")))
(allow file-read* (subpath (param "ROOT")) (literal "/dev/null")
    (literal "/dev/urandom") (literal "/dev/random"))
(deny file-read* (subpath (string-append (param "ROOT") "/.git")))
(allow file-read-metadata)(allow sysctl-read)"""


def options(args, verb):
    """Only forward literal, bounded options understood by the selected command."""
    flags = CONFIG_FLAGS if verb == "config" else READ_FLAGS[verb]
    values = {}
    if verb in {"config", "ps", "images", "stats", "volumes"}:
        values["--format"] = "json|yaml" if verb == "config" else "json|table"
    if verb == "logs":
        values["--tail"] = r"[0-9]{1,4}"
    if verb == "ps":
        values["--status"] = "paused|restarting|removing|running|dead|created|exited"
    if verb == "port":
        values.update({"--protocol": "tcp|udp", "--index": "[1-9][0-9]?"})
    opts, operands = [], []
    it = iter(args)
    for word in it:
        flag, equals, value = word.partition("=")
        if word in flags:
            opts.append(word)
        elif flag in values:
            value = value if equals else next(it, "")
            if not re.fullmatch(values[flag], value):
                raise ValueError("Unsupported Compose option value")
            opts.extend([flag, value])
        elif re.fullmatch(NAME, word):
            operands.append(word)
        else:
            raise ValueError("Unsupported Compose option")
    if verb == "port":
        if len(operands) != 2 or not re.fullmatch("[0-9]{1,5}", operands[1]) or not 1 <= int(operands[1]) <= 65535:
            raise ValueError("Expected a service and container port")
    if verb == "stats" and "--no-stream" not in opts:
        opts.append("--no-stream")
    return opts + operands


def config(stream, cwd, args, execute, check_only):
    files, profiles = [], []
    rest = iter(args)
    for word in rest:
        flag, eq, value = word.partition("=")
        if flag not in {"-f", "--file", "--profile"}:
            break
        value = value if eq else next(rest, "")
        if flag == "--profile":
            if value != "*" and not re.fullmatch(NAME, value):
                raise ValueError("Invalid Compose profile")
            profiles.extend(["--profile", value])
        else:
            files.append(stream.file(cwd, value))
    else:
        return NotImplemented
    if word not in ("config", "convert"):
        return NotImplemented
    selected = options(list(rest), "config")
    if not files:
        base = compose_file(stream.root)
        if base is None:
            raise ValueError("No Compose file in this stream")
        files.append(stream.file(stream.root, base.name))
        for name in ("compose.override.yaml", "compose.override.yml", "docker-compose.override.yaml", "docker-compose.override.yml"):
            if (stream.root / name).is_file():
                files.append(stream.file(stream.root, name))
                break
    plugin = next((Path(path).resolve() for path in (
        "/Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose",
        "/opt/homebrew/bin/docker-compose", "/usr/local/bin/docker-compose") if os.access(path, os.X_OK)), None)
    if plugin is None or not os.access("/usr/bin/sandbox-exec", os.X_OK):
        raise ValueError("Isolated Compose config is unavailable on this host")
    if not check_only:
        env_file = stream.file(stream.root, ".env") if (stream.root / ".env").is_file() else os.devnull
        # Isolate CLI preferences and suppress automatic host plugin/context discovery.
        argv = ["/usr/bin/sandbox-exec", "-D", "ROOT=" + str(stream.root), "-D", "BIN=" + str(plugin),
                "-p", CONFIG_SANDBOX, str(plugin), "--env-file", env_file, "-p", stream.project]
        for file in files:
            argv.extend(["-f", file])
        return execute([*argv, *profiles, "config", *selected], cwd, env={
            "HOME": "/var/empty", "DOCKER_CONFIG": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C"})


def inspect_project(verb, args, project, invoke, check_only):
    selected = options(args, verb)
    if check_only:
        return
    # Provide Compose only the names of services in this project. That gives it
    # its native output/formatting without loading hooks, providers or .env.
    names = invoke("ps", "-a", "--filter", "label=com.docker.compose.project=" + project,
                   "--format", '{{.Label "com.docker.compose.service"}}').split()
    if not all(re.fullmatch(NAME, name) for name in names):
        raise ValueError("Invalid Compose service label")
    with tempfile.TemporaryDirectory(prefix="bollard-compose-") as tmp:
        model = Path(tmp) / "compose.json"
        model.write_text(json.dumps({"services": {name: {"image": "scratch"} for name in names}}))
        return invoke("compose", "--project-directory", tmp, "--env-file", os.devnull,
                      "-f", str(model), "-p", project, verb, *selected)
