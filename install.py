#!/usr/bin/env python3
"""Install maintained sources; reject unreviewed drift and verify every window copy.

Usage: python3 install.py laptop|jumpbox [--apply | --verify]
Without either flag, validate and print the installation plan only.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
import tempfile

from desktop_build import check as check_desktop
from install_dependencies import check as check_dependencies

SOURCE = Path(__file__).resolve().parent


def select_layout(home):
    """Use Herdr's API so it persists the selection without replacing user state."""
    binary = shutil.which("herdr-app")
    command = "herdr-app do layout.switch '{\"name\":\"studio-work-portrait\"}'"
    if not binary:
        print("Layout installed. Open Herdr, then run: " + command)
        return
    env = dict(os.environ, HERDR_APP_HOME=str(home / ".config/herdr-app"))
    try:
        result = subprocess.run(
            [binary, "do", "layout.switch", '{"name":"studio-work-portrait"}'],
            env=env, capture_output=True, text=True, timeout=10,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print("Layout installed, but automatic selection needs attention: " + str(exc))
        print("Open Herdr, then run: " + command)
        return
    print("Selected studio-work-portrait. Herdr remembers this layout; conversations were not restarted.")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".repo-tools-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def targets(profile, home):
    # Host-local skills: Heeler discovers these through the selected agent.
    # One maintained source, installed into each provider's native skill root.
    for source in sorted((SOURCE / "skills").glob("*/SKILL.md")):
        for provider in (".codex", ".claude", ".cursor"):
            yield source, home / provider / "skills" / source.parent.name / source.name
    for source in sorted((SOURCE / "bin").rglob("*")):
        if source.is_file() and "__pycache__" not in source.parts and source.suffix != ".pyc":
            yield source, home / ".local/bin" / source.relative_to(SOURCE / "bin")
    for source in sorted((SOURCE / "codex").glob("*.rules")):
        yield source, home / ".codex/rules" / source.name
    for source in sorted((SOURCE / "zellij/layouts").glob("*.kdl")):
        yield source, home / ".config/zellij/layouts" / source.name
    if profile != "desktop":
        yield SOURCE / "tui/studio-work-v2.toml", home / ".config/herdr/studio-work-v2.toml"
    if profile not in ("laptop", "desktop", "all"):
        return
    app = home / ".config/herdr-app"
    for base in [app, *sorted(p for p in (app / "screens").glob("*") if p.is_dir() and not p.is_symlink())]:
        for folder in ("mods", "helpers"):
            for source in sorted((SOURCE / "herdr" / folder).rglob("*")):
                if source.is_file() and source.suffix in (".js", ".json", ".svg", ".py") and source.name != "jsconfig.json":
                    yield source, base / folder / source.relative_to(SOURCE / "herdr" / folder)
    # Layouts contain personal pins and terminal IDs after use. Seed once only.
    for source in sorted((SOURCE / "herdr/layouts").glob("*.json")):
        destination = app / "layouts" / source.name
        if not destination.exists():
            yield source, destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["desktop", "tui", "all", "laptop", "jumpbox"])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--check-deps", action="store_true", help="Check prerequisites and show installation steps without changing files")
    parser.add_argument("--select-layout", action="store_true", help="Select Bollard in the primary desktop window (requires --apply)")
    args = parser.parse_args()
    if args.select_layout and (not args.apply or args.profile not in ("desktop", "all", "laptop")):
        parser.error("--select-layout requires --apply and a desktop/all/laptop profile")
    ready = check_dependencies(args.profile)
    if args.check_deps:
        if not ready:
            raise SystemExit(1)
        return
    if args.apply and not ready:
        raise SystemExit("Installation stopped before changing files: required prerequisites are missing.")
    try:
        check_desktop(SOURCE)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    home = Path.home()
    manifest = Path(os.environ.get("XDG_STATE_HOME", str(home / ".local/state"))) / "repo-tools/source-install.json"
    baseline = json.loads((SOURCE / "baseline.json").read_text())
    previous = json.loads(manifest.read_text()) if manifest.exists() else {}
    first_desktop = args.profile in ("desktop", "all", "laptop") and not any(
        key.startswith(str(home / ".config/herdr-app/mods") + os.sep) for key in previous
    )
    plan = []
    for source, destination in targets(args.profile, home):
        if destination.is_symlink():
            raise SystemExit("Refusing to replace symlink: " + str(destination))
        data = source.read_bytes()
        if source.suffix == ".rules":
            executor = json.dumps(str(home / ".local/bin/repo-auto-shell")).encode()
            data = data.replace(b'"@STREAM_EXECUTOR@"', executor)
        if source.suffix == ".toml":
            data = data.replace(b"@HOME@", str(home).encode())
        if source.suffix == ".py" or source.name == "repo-workflow":
            compile(data, str(source), "exec")
        old = destination.read_bytes() if destination.exists() else None
        changed = old != data
        if args.verify and changed:
            raise SystemExit("Installed copy differs: " + str(destination))
        expected = {
            baseline.get(str(source.relative_to(SOURCE))),
            previous.get(str(destination)),
        }
        # A newly created managed window inherits the verified primary interface.
        # It has no installer record yet; trust only that recorded primary digest.
        app = home / ".config/herdr-app"
        if str(destination) not in previous and destination.is_relative_to(app / "screens"):
            rel = destination.relative_to(app / "screens")
            record = app / "screens" / rel.parts[0] / "repo-window.json"
            if record.is_file() and json.loads(record.read_text()).get("origin") == str(app):
                expected.add(previous.get(str(app.joinpath(*rel.parts[1:]))))
        if changed and old is not None and digest(old) not in expected:
            raise SystemExit(
                "Edited outside maintained sources; reconcile first: "
                + str(destination)
            )
        mode = (
            destination.stat().st_mode & 0o777
            if destination.exists()
            else 0o755 if data.startswith(b"#!") else 0o644
        )
        plan.append((destination, data, old, mode))
    if args.verify:
        print(
            "Verified", len(plan), "installed files; all managed window copies match."
        )
        return
    changes = [entry for entry in plan if entry[1] != entry[2]]
    print(("Installing" if args.apply else "Would update"), len(changes), "files.")
    if not args.apply:
        if first_desktop:
            print("First desktop installation will select studio-work-portrait in the open primary Herdr window.")
        for destination, *_ in changes:
            print(destination)
        return
    applied = []
    try:
        # Install shared Python/JS dependencies before their callers.
        changes.sort(
            key=lambda entry: -2 if entry[0].name in ("repo_check_docker.py", "docker", "repo_hcom.py", "repo_complexity.py")
            else -1 if entry[0].name in ("repo_validation.py", "repo_validation_recovery.py", "repo_validation_levels.py")
            else entry[0].name
            not in ("repo_operations.py", "repo_delegation.py", "repo_main.py", "operations.js",
                    "repo_evidence.py", "repo_review_packet.py", "repo_checks.py",
                    "repo_check_runner.py", "repo_risk_policy.py", "repo_demo_scope.py",
                    "repo_ios_simulator.py", "repo_ios_safari.js")
        )
        for destination, data, old, mode in changes:
            atomic_write(destination, data, mode)
            applied.append((destination, old, mode))
        record = {**previous, **{str(destination): digest(data) for destination, data, _, _ in plan}}
        atomic_write(manifest, (json.dumps(record, indent=2) + "\n").encode(), 0o600)
    except Exception:
        for destination, old, mode in reversed(applied):
            if old is None:
                destination.unlink(missing_ok=True)
            else:
                atomic_write(destination, old, mode)
        raise
    for destination, data, _, _ in plan:
        if destination.read_bytes() != data:
            raise SystemExit("Post-install verification failed: " + str(destination))
    print(
        "Installed and verified", len(plan), "files. Running agents were not restarted."
    )
    if first_desktop or args.select_layout:
        select_layout(home)


if __name__ == "__main__":
    main()
