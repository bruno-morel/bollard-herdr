"""Resolve web protocols on the Docker host for both Bollard clients."""
import json
import socket
import ssl
import subprocess
import time


# Common web servers plus the Astro and Vite development servers. Any
# other port can opt in with a per-mapping Compose app_protocol.
WEB_TARGETS = {80, 443, 3000, 4321, 5173, 5174, 5175, 8000, 8080, 8443}


def compose_services(root, env, run):
    """Read only the saved project's model. Never return the model to clients."""
    path = root / env["COMPOSE_FILE"]
    try:
        if path.name == "compose.work.json":
            model = json.loads(path.read_bytes())
        else:  # Legacy checkouts can use multiple YAML files and overrides.
            model = json.loads(run(["docker", "compose", "config", "--format", "json"],
                                   root, env, timeout=2))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {}
    if not isinstance(model, dict) or model.get("name", env["COMPOSE_PROJECT_NAME"]) != env["COMPOSE_PROJECT_NAME"]:
        return {}
    services = model.get("services")
    return services if isinstance(services, dict) else {}


def declared_protocol(service, publisher):
    """Match a Compose long-form mapping, including its post-offset host port."""
    if not isinstance(service, dict) or not isinstance(service.get("ports"), list):
        return None
    matches = {}
    for port in service["ports"]:
        if not isinstance(port, dict) or port.get("protocol", "tcp") != "tcp":
            continue
        if str(port.get("target")) != str(publisher.get("TargetPort")):
            continue
        published = str(port.get("published") or 0)
        if published not in ("0", str(publisher["PublishedPort"])):
            continue
        if port.get("host_ip") and port["host_ip"] != publisher.get("URL"):
            continue
        app = port.get("app_protocol")
        if isinstance(app, str) and app.strip():
            rank = (published != "0", bool(port.get("host_ip")))
            matches.setdefault(rank, set()).add(app.strip().lower())
    if matches:
        protocols = matches[max(matches)]
        if len(protocols) == 1:
            return protocols.pop()
    return None


def local_engine(root, env, run):
    # A published port on a remote daemon need not belong to this Mac.
    if env.get("DOCKER_HOST") and not env.get("DOCKER_CONTEXT"):
        return env["DOCKER_HOST"].startswith("unix://")
    try:
        host = run(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
                   root, env, timeout=1)
        return host.strip().startswith("unix://")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False


def web_protocol(address, port, timeout):
    """Identify TLS without fetching a page, trusting a certificate or sending credentials."""
    try:
        with socket.create_connection((address, port), timeout=timeout) as sock:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            with context.wrap_socket(sock, server_hostname="localhost"):
                return "https"
    except ssl.SSLCertVerificationError:
        # A development certificate also proves a TLS listener. The browser
        # still verifies the actual host and certificate when the user opens it.
        return "https"
    except ssl.SSLError as exc:
        if getattr(exc, "reason", None) == "WRONG_VERSION_NUMBER":
            return "http"
    except OSError:
        pass
    return None


def resolve_ports(services, root, env, run):
    """Only enrich existing published TCP bindings, never invent a new port."""
    if not any(s.get("Publishers") for s in services):
        return
    definitions = compose_services(root, env, run)
    pending = {}
    for service in services:
        if service.get("Project", env["COMPOSE_PROJECT_NAME"]) != env["COMPOSE_PROJECT_NAME"]:
            continue
        spec = definitions.get(service.get("Service"))
        for p in service.get("Publishers") or []:
            number = p.get("PublishedPort")
            if (type(number) is not int or not 1 <= number <= 65535
                    or (p.get("Protocol") or "tcp").lower() != "tcp"
                    or p.get("AppProtocol") or p.get("app_protocol")):
                continue
            declared = declared_protocol(spec, p)
            if declared:
                p["AppProtocol"] = declared
                continue
            if service.get("State") != "running" or p.get("TargetPort") not in WEB_TARGETS:
                continue
            bind = (p.get("URL") or "0.0.0.0").strip("[]")
            if bind in ("0.0.0.0", "::"):
                key = (service.get("Service"), p["TargetPort"], number)
                pending.setdefault(key, []).append(p)
    if not pending or not local_engine(root, env, run):
        return
    # IPv4/IPv6 wildcard rows usually describe the same port. Check it once,
    # with one shared time budget even for a stack full of unresponsive apps.
    deadline = time.monotonic() + 0.8
    for (_, _, number), bindings in pending.items():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        host = "127.0.0.1" if any(not p.get("URL") or p["URL"] == "0.0.0.0" for p in bindings) else "::1"
        scheme = web_protocol(host, number, min(0.2, remaining))
        if scheme:
            for p in bindings:
                p["AppProtocol"] = scheme
