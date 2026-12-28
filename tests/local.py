#!/usr/bin/env python3
"""Run the same four repository checks as Source checks, on this Mac."""
from pathlib import Path
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]


def main():
    missing = [tool for tool in ("git", "zsh", "glow", "rg", "node") if not shutil.which(tool)]
    if missing:
        sys.exit("Missing local prerequisites: " + ", ".join(missing))
    node = subprocess.check_output(["node", "--version"], text=True).strip()
    if int(node.lstrip("v").split(".")[0]) < 22:
        sys.exit("Install Node 22 or newer for the desktop tests.")
    files = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests/js").glob("*.test.mjs"))
    if not files:
        sys.exit("No desktop tests found")
    steps = [
        ("Source checks", [sys.executable, "tests/check_sources.py"]),
        ("Controller tests", [sys.executable, "tests/run.py"]),
        ("Clean installation", [sys.executable, "tests/clean_install.py"]),
        ("Desktop tests", ["node", "--test", *files]),
    ]
    print(f"Local checks on Python {sys.version.split()[0]} and Node {node}", flush=True)
    start = time.monotonic()
    for label, argv in steps:
        print(f"Running {label}…", flush=True)
        before = time.monotonic()
        result = subprocess.run(argv, cwd=ROOT)
        if result.returncode:
            sys.exit(f"{label} failed (exit {result.returncode})")
        print(f"Passed {label} in {time.monotonic() - before:.1f}s", flush=True)
    print(f"All four local checks passed in {time.monotonic() - start:.1f}s")


if __name__ == "__main__":
    main()
