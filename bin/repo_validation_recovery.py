"""Resume only interrupted, model-free validation after a confirmed host reboot."""
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import uuid

from repo_state import write_json

BIN = Path(__file__).resolve().parent


def identity(root):
    info = root.stat()
    return [info.st_dev, info.st_ino]


def arm(runtime, state, fingerprint):
    """Registered by a live worker after input validation. No commands in the marker."""
    base = runtime.parents[2]
    snapshot = base/"reboot.json"
    if not snapshot.is_file() or not fingerprint.get("inputs"):
        return None
    from repo_reboot import boot_id
    try:
        boot = boot_id()
    except (OSError, sp.SubprocessError):
        # A missing optional recovery service must not disable local validation.
        return None
    if not boot:
        return None
    root = Path(state["root"])
    folder = base/"validation-pending"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder/(uuid.uuid4().hex+".json")
    write_json(path, dict(boot=boot, root=str(root), directory=identity(root), repo=runtime.parent.name,
                          stream=runtime.name, kind=runtime.parents[1].name, token=state["token"],
                          head=state.get("head") or state["fingerprint"]["head"],
                          digest=fingerprint["digest"], created=time.time()))
    return path


def disarm(path):
    if path:
        path.unlink(missing_ok=True)


def dispatch(base, data, docker_ready):
    """Reserve a job on disk before hc, including an ambiguous reply."""
    for path in (base/"validation-pending").glob("*.json"):
        try:
            if path.is_symlink() or not re.fullmatch("[0-9a-f]{32}", path.stem):
                continue
            job = json.loads(path.read_text())
            if job.get("claimed"):
                continue
            root = Path(job["root"])
            stream, key, kind = job["stream"], job["repo"], job["kind"]
            if (kind not in ("tests", "review") or not re.fullmatch("[0-9a-f]{16}", key)
                    or not re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", stream)
                    or not root.is_absolute() or not root.is_dir() or identity(root) != job["directory"]):
                disarm(path)
                continue
            runtime = base/kind/key/stream
            if not (runtime/"state.json").is_file():
                disarm(path)
                continue
            state = json.loads((runtime/"state.json").read_text())
            if (state.get("token") != job["token"] or state.get("root") != str(root)
                    or state.get("stream") != stream or state.get("state") !=
                    ("running" if kind == "tests" else "preflight")):
                disarm(path)
                continue
            if job["boot"] == data["boot"]:
                # Retire abandoned workers while this boot is still running.
                if time.time()-state.get("heartbeat", job["created"]) > 90:
                    disarm(path)
                continue
            if job["boot"] != data.get("previous_boot"):
                disarm(path)
                continue
            if any(e.get("repo") == key and e.get("stream") == stream
                   for group in ("pending", "docker") for e in data[group].values()):
                continue
            if not docker_ready and (base/"work"/key/stream/"state.env").exists():
                continue
            write_json(path, dict(job, claimed=data["boot"]))
            sp.run(["hc", "run", "--bg", "--no-parent", "--no-notify", "--cwd", str(root),
                    "--name", "validation-"+path.stem[:12],
                    "--label", "repo-tools.repo="+key, "--label", "repo-tools.stream="+stream,
                    "--label", "repo-tools.checkout="+str(root), "--label", "repo-tools.role="+kind,
                    "--", sys.executable, str(BIN/"repo-tests.py"), "_recover", stream, path.stem],
                   check=True, capture_output=True, timeout=15)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, sp.SubprocessError) as exc:
            print("Validation recovery needs inspection:", path.name, str(exc)[:240], file=sys.stderr)


def recover(T, stream, ident):
    """Keep the original locks and authority. Never replay a reviewer or an agent."""
    from repo_reboot import boot_id
    R = T.R
    ctx = T.context(stream)
    root, stream, tests, review, _, key = ctx
    if not re.fullmatch("[0-9a-f]{32}", ident):
        raise RuntimeError("Invalid validation recovery ID")
    path = tests.parents[2]/"validation-pending"/(ident+".json")
    job = R.read(path, {})
    boot = boot_id()
    if (not boot or job.get("claimed") != boot or job.get("boot") == boot
            or job.get("kind") not in ("tests", "review") or path.is_symlink()
            or (job.get("root"), job.get("stream"), job.get("repo"), job.get("directory"))
            != (str(root), stream, key, identity(root))):
        raise RuntimeError("Recovery request does not match this boot and checkout")
    is_review = job["kind"] == "review"
    runtime = review if is_review else tests
    flow = tests.parents[2]/"agents"/key/stream/"workflow"
    with R.lock(flow/"launch.lock"), R.lock(review/"launch.lock"), R.lock(tests/"launch.lock"):
        with R.lock(review/"worker.lock"), R.lock(tests/"worker.lock"):
            s = R.read(runtime/"state.json", {})
            if (s.get("token") != job["token"] or s.get("root") != str(root)
                    or s.get("stream") != stream or s.get("state") != ("preflight" if is_review else "running")
                    or R.read(path, {}) != job):
                raise RuntimeError("Validation was replaced or already recovered")
            parent = R.read(review/"state.json", {}) if s.get("review_token") else None
            if parent is not None and (parent.get("state") != "preflight"
                                       or parent.get("token") != s["review_token"]):
                raise RuntimeError("The original review no longer owns these checks")
            disarm(path)
            try:
                if not is_review and parent is None:
                    T.active_guard(root, stream, review, key)
                config = (R.load_config(root, stream) if is_review else
                          T.config_for_state(ctx, s)[0] if s.get("editing") else T.config(root, stream)[0])
                fp = T.fingerprint(root, stream, config)
                if (config != s["config"] or R.git(root, "rev-parse", "HEAD") != job["head"]
                        or fp["digest"] != job["digest"]
                        or (parent is not None and (parent.get("root") != str(root)
                            or R.fingerprint(root, stream, R.load_config(root, stream)) != parent["fingerprint"]
                            or parent.get("review_plan", {}).get("refresh", {}).get("inputs") != fp))
                        or (is_review and R.fingerprint(root, stream, config) != s["fingerprint"])
                        or (not is_review and fp != s["fingerprint"])):
                    raise RuntimeError("Inputs changed since the interrupted run. Request current checks.")
                if any(not R.E.reusable(row) for row in s.get("checks" if is_review else "results", [])):
                    raise RuntimeError("A check failed before reboot. Inspect the evidence before retrying.")
                token = uuid.uuid4().hex
                if is_review:
                    if not re.fullmatch("[0-9a-f]{12}", s["cycle"]) or type(s["attempt"]) is not int:
                        raise RuntimeError("Invalid review attempt")
                    artifacts = R.safe(root, f"scratch/reviews/{s['cycle']}/attempt-{s['attempt']}-{token[:6]}")
                    artifacts.mkdir(parents=True, exist_ok=False)
                    s.update(token=token, artifacts=str(artifacts), checks=[], recovery_checks_only=True)
                else:
                    s.update(token=token[:12], results=[], current=None, current_ids=[])
                s.pop("queue", None)
                s.update(resumed_from=job["token"], heartbeat=time.time())
                R.write(runtime/"state.json", s)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, sp.SubprocessError) as exc:
                s.pop("queue", None)
                message = "Recovery stopped. "+str(exc)
                s.update(state="incomplete", message=message, reason=message, phase="Recovery stopped")
                R.write(runtime/"state.json", s)
                if parent is not None:
                    R.state_set(review, parent, state="incomplete", phase="Recovery stopped", queue=None, reason=message)
                return
        # The launch locks protect the handoff to the regular worker locks.
        if is_review:
            R.worker(runtime, token)
        else:
            with R.lock(tests/"worker.lock"):
                if parent is None:
                    T.run_checks(ctx, s)
                else:
                    with R.lock(review/"worker.lock"):
                        def notify(run):
                            R.state_set(review, parent, phase=run["message"], heartbeat=time.time(), queue=run.get("queue"))
                        T.run_checks(ctx, s, owner=notify, load_env=True)
                        R.state_set(review, parent, state="incomplete", phase="Standalone checks "+s["state"],
                                    queue=None, reason="Recovered standalone checks only. Request independent review explicitly.")
