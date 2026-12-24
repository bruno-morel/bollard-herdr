"""Controller-owned iPhone Safari smoke check for the TenHumans web apps."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import subprocess as sp
import sys
import tempfile
import threading
from urllib.parse import urlsplit
import uuid

HERE = Path(__file__).resolve()
SCRIPT = HERE.with_name("repo_ios_safari.js")
CHECK = "bollard-ios-safari"
UNAVAILABLE = 75
TOPIC = re.compile(r"\b(?:iOS|iPhone|iPad(?:OS)?|mobile Safari|PWA|Apple installation|Add to Home Screen)\b", re.I)
TENANTS = ("tengays", "tenhumans", "tenlez")


def settings():
    folder = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config"))
    path = folder / "bollard/ios-simulator.json"
    if not path.exists():
        return {}
    value = json.loads(path.read_text())
    if (not isinstance(value, dict) or value.get("version") != 1
            or value.get("tenant") not in TENANTS or not all(isinstance(value.get(k), str) and value[k]
            for k in ("template", "worktrees", "runtime"))):
        raise RuntimeError("Invalid Bollard iOS simulator configuration")
    return value


def configured_checkout(root, profile):
    # Git stores the path used when adding the worktree. On case-insensitive
    # APFS, getcwd() can return a different spelling of that same directory.
    parent = profile.get("worktrees")
    try:
        return bool(parent and Path(parent).is_absolute() and root.resolve().parent.samefile(parent))
    except (FileNotFoundError, NotADirectoryError):
        return False


def configure(root, stream, config, safe):
    """Never persist the generated check into authored handoff files."""
    if any(x["id"] == CHECK for x in config["checks"]):
        raise RuntimeError("Reserved controller check ID: " + CHECK)
    profile = settings()
    if not configured_checkout(root, profile):
        return config
    packet = "docs/handoffs/" + stream + "/"
    plan_file = safe(root, packet + "validation-plan.json")
    plan = json.loads(plan_file.read_text()) if plan_file.is_file() else {}
    if not isinstance(plan, dict):
        raise RuntimeError("Invalid validation plan")
    acceptance = safe(root, packet + "acceptance.md")
    scope = json.dumps([plan.get(k) for k in ("scope", "coverage", "behavior_changes")])
    if acceptance.is_file():
        scope += "\n" + acceptance.read_text()
    review = safe(root, packet + "review-input.json")
    if review.is_file() and review.stat().st_size <= 256000:
        scope += "\n" + review.read_text()
    tenant = plan.get("ios_simulator")
    if tenant is None:
        if plan.get("change_type") == "documentation" or not TOPIC.search(scope):
            return config
        tenant = profile["tenant"]
    if tenant not in TENANTS:
        raise RuntimeError("ios_simulator must name a supported web tenant")
    revision = hashlib.sha256(HERE.read_bytes() + SCRIPT.read_bytes() +
                              json.dumps(profile, sort_keys=True).encode()).hexdigest()
    # Xcode is already required. Use Apple's Python for the stdlib-only
    # probe regardless of which interpreter launched Work or Studio.
    check = dict(id=CHECK, kind="e2e", timeout=300, revision=revision,
                 argv=["/usr/bin/python3", "-I", str(HERE), stream, tenant])
    return dict(config, checks=[*config["checks"], check])


def run(*args, timeout=20):
    return sp.run(args, capture_output=True, check=True, text=True, timeout=timeout).stdout.strip()


def sim(*args, **kwargs):
    return run("/usr/bin/xcrun", "simctl", *args, **kwargs)


def build(root, stream, tenant, output):
    """Read-only source mounts. No inherited Compose secrets, host network or live volumes."""
    common = Path(run("git", "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    key = hashlib.sha256(os.fsencode(common)).hexdigest()[:16]
    project = "work-" + key + "-" + stream
    if run("git", "branch", "--show-current") != "codex/" + stream or os.environ.get("COMPOSE_PROJECT_NAME") != project:
        raise RuntimeError("No matching Work Compose project for this checkout")
    image = run("docker", "image", "inspect", project + "-" + tenant, "--format", "{{.Id}}")
    app = "apps/" + tenant
    binds = []
    for rel in ["packages", "toolchain", *(app + "/" + item for item in
                ("src", "static", "package.json", "vite.config.ts", "postcss.config.js",
                 "tailwind.config.js", "svelte.config.js", "tsconfig.json"))]:
        source = root / rel
        if source.resolve() != source or not source.exists() or ":" in str(source):
            raise RuntimeError("Missing or unsafe simulator build input: " + rel)
        binds.extend(["-v", f"{source}:/app/{rel}:ro"])
    name = "bollard-ios-" + uuid.uuid4().hex
    try:
        run("docker", "run", "--name", name, "--pull=never", "--rm", "--network=none",
            "--cpus=2", "--memory=4g", *binds, "-v", str(output) + ":/output",
            "-e", "APP_VARIANT=demo", "-e", "BUILD_DIR=/output/site", "-w", "/app/" + app,
            image, "npm", "run", "build", timeout=90)
    except sp.CalledProcessError as error:
        raise RuntimeError("Isolated simulator build failed: " + (error.stderr or "")[-1200:]) from error
    finally:
        sp.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
    if any(p.is_symlink() or not (p.is_dir() or p.is_file()) for p in output.rglob("*")):
        raise RuntimeError("Refusing symlinks in simulator output")
    identity = json.loads((output / "site/deployment.json").read_text())
    if identity.get("tenant") != tenant or identity.get("variant") != "demo":
        raise RuntimeError("Unexpected simulator build identity")
    print("Isolated demo build", tenant, image, flush=True)


def server_for(output, tenant, reports):
    token = secrets.token_hex(24)
    page = (output / "index.html").read_bytes()
    probe = SCRIPT.read_text().replace("REPORT_TOKEN", token).replace("EXPECTED_TENANT", tenant)
    page = page.replace(b"</body>", b"<script>" + probe.encode() + b"</script></body>", 1)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(output), **kwargs)

        def log_message(self, *args):
            pass

        def list_directory(self, path):
            self.send_error(404)

        def reply(self, data, content):
            self.send_response(200)
            self.send_header("Content-Type", content)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", "default-src 'self' data: blob: 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlsplit(self.path).path
            if self.headers.get("Host") != self.server.host:
                return self.send_error(403)
            if path == "/en/onboarding/love":
                return self.reply(page, "text/html; charset=utf-8")
            if path == "/api/demo/access":
                # Synthetic local fixture. Never forward a request to the Worker.
                return self.reply(b'{"authorized":true,"signupId":"00000000-0000-4000-8000-000000000001"}',
                                  "application/json")
            return super().do_GET()

        def do_POST(self):
            if (self.path != "/__bollard__/" + token or self.headers.get("Origin") != "http://" + self.server.host
                    or self.headers.get("Host") != self.server.host):
                return self.send_error(403)
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 1024:
                return self.send_error(400)
            result = json.loads(self.rfile.read(size))
            self.reply(b"{}", "application/json")
            reports.put(result)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.host = "127.0.0.1:" + str(server.server_port)
    return server


def verify(result):
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Safari assertion failed: " + str(result)[:190])
    width, height, inset = (result.get(k) for k in ("width", "height", "inset"))
    if any(type(x) not in (int, float) for x in (width, height, inset)) or not (
            0 < width < 3000 and 0 < height < 3000 and 0 <= inset < height):
        raise RuntimeError("Missing Safari viewport evidence")
    print(f"iPhone Safari {width}x{height}, safe-area top {inset}px and synthetic 47px CSS inset. "
          "Onboarding, manifest, banner geometry, install dialog, arrow switch and focus return passed. "
          "Local access fixture. No access-control, hardware, OS installation, keyboard or installed-storage verdict.")


def exercise(output, tenant, profile):
    devices = json.loads(sim("list", "devices", "available", "-j"))["devices"]
    template = profile["template"]
    matches = [(rt, d) for rt, ds in devices.items() for d in ds if d["udid"] == template]
    if len(matches) != 1 or not matches[0][1]["name"].startswith("Bollard iOS clean template ") or (
            matches[0][1]["state"] != "Shutdown" or matches[0][0] != profile["runtime"]):
        raise RuntimeError("Bollard iPhone template missing, changed or in use. No personal simulator was touched.")
    print("Testing", profile["runtime"], matches[0][1]["deviceTypeIdentifier"], flush=True)
    reports = queue.Queue()
    with server_for(output, tenant, reports) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        device = sim("clone", template, "Bollard test " + uuid.uuid4().hex[:10], timeout=30)
        if not re.fullmatch(r"[A-Fa-f0-9-]{36}", device) or device in {
                d["udid"] for ds in devices.values() for d in ds}:
            raise RuntimeError("Simulator clone failed")
        try:
            sim("bootstatus", device, "-b", timeout=75)
            url = "http://" + server.host + "/en/onboarding/love"
            try:
                sim("openurl", device, url, timeout=18)
            except sp.CalledProcessError as error:
                if error.returncode != 60:
                    raise
                # SpringBoard can finish booting before Safari accepts URLs.
                if reports.empty():
                    sim("openurl", device, url, timeout=18)
            try:
                verify(reports.get(timeout=35))
            except queue.Empty:
                raise RuntimeError("Simulator Safari produced no result. No verification recorded.")
        finally:
            signal.alarm(0)
            server.shutdown()
            try:
                sim("shutdown", device, timeout=22)
            finally:
                sim("delete", device, timeout=15)


def main(stream, tenant):
    profile = settings()
    root = Path.cwd().resolve()
    if tenant not in TENANTS or not configured_checkout(root, profile) or root.name != stream:
        raise RuntimeError("iOS check requires the configured Work checkout")
    os.environ["DEVELOPER_DIR"] = "/Applications/Xcode.app/Contents/Developer"
    if (os.getloadavg()[0] >= int(run("/usr/sbin/sysctl", "-n", "hw.logicalcpu"))
            or run("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level") != "1"
            or re.search(r"CPU_(?:Scheduler|Speed)_Limit\s*=\s*(?!100\b)\d+", run("/usr/bin/pmset", "-g", "therm"))):
        raise RuntimeError("Host busy. Defer iOS validation until the host is idle.")
    with tempfile.TemporaryDirectory(prefix="bollard-ios-") as path:
        output = Path(path).resolve()
        build(root, stream, tenant, output)
        exercise(output / "site", tenant, profile)


if __name__ == "__main__":
    # Leave time to shut down and delete only our clone before the runner's hard limit.
    def deadline(*_):
        raise RuntimeError("Simulator budget exhausted")

    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(245)
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, RuntimeError, KeyError, sp.SubprocessError) as exc:
        print("iOS simulator check incomplete: " + str(exc), file=sys.stderr)
        # Infrastructure errors must not send an agent to edit passing app code.
        sys.exit(1 if str(exc).startswith(("Safari assertion failed:", "Isolated simulator build failed:")) else UNAVAILABLE)
