"""Refresh a remote base without merging into a stream or resetting a checkout."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess as sp


def git(root, *args, check=True):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if "GIT_SSH" not in env and "GIT_SSH_COMMAND" not in env:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes -o ConnectTimeout=10 -o ConnectionAttempts=1"
    return sp.run(["git", "--no-optional-locks", *args], cwd=root,
                  capture_output=True, text=True, env=env, check=check, timeout=30)


def fetch_tip(root, remote, branch):
    """Fetch just this branch, pin its commit, and leave other fetches' FETCH_HEAD alone."""
    tracking = f"refs/remotes/{remote}/{branch}"
    try:
        if (remote not in git(root, "remote").stdout.splitlines()
                or git(root, "symbolic-ref", "--quiet", tracking, check=False).returncode != 1):
            raise RuntimeError("Choose a configured remote and a direct branch reference.")
        git(root, "fetch", "--no-prune", "--no-tags", "--no-recurse-submodules",
            "--no-write-fetch-head", "--refmap=", "--", remote, f"refs/heads/{branch}:{tracking}")
        return git(root, "rev-parse", "--verify", tracking + "^{commit}").stdout.strip()
    except (OSError, ValueError, sp.SubprocessError) as exc:
        raise RuntimeError(f"Could not refresh {remote}/{branch}. Retry when connected or choose a local base.") from exc


def refresh_primary(common, remote="origin", url_hash=None):
    """Post-cleanup maintenance. A skipped fast-forward must never cause a cleanup replay."""
    try:
        common = Path(common).resolve()
        record = git(common, "worktree", "list", "--porcelain", "-z").stdout.split("\0", 1)[0]
        primary = Path(record.removeprefix("worktree ")).resolve()
        if (not record.startswith("worktree ")
                or Path(git(primary, "rev-parse", "--absolute-git-dir").stdout.strip()).resolve() != common):
            return "Skipped main refresh: primary checkout unavailable."
        url = git(primary, "remote", "get-url", "--all", remote).stdout.strip()
        push_url = git(primary, "remote", "get-url", "--push", "--all", remote).stdout.strip()
        if (not url or "\n" in url or url != push_url
                or (url_hash and hashlib.sha256(url.encode()).hexdigest() != url_hash)):
            return "Skipped main refresh: fetch and shutdown destinations differ."
        tracking = f"refs/remotes/{remote}/main"
        if git(primary, "for-each-ref", "--format=%(upstream)", "refs/heads/main").stdout.strip() != tracking:
            return f"Skipped main refresh: local main does not track {remote}/main."

        def on_main():
            return git(primary, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip() == "refs/heads/main"

        with (common / "bollard-main.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                tip = fetch_tip(primary, remote, "main")
            except RuntimeError:
                return f"Could not refresh {remote}/main. Local main was left unchanged."
            if not on_main():
                return "Skipped fast-forward: primary checkout is not on main."
            head = git(primary, "rev-parse", "HEAD").stdout.strip()
            if head == tip:
                return f"Local main is current at {tip[:7]}."
            if git(primary, "merge-base", "--is-ancestor", head, tip, check=False).returncode:
                return "Skipped fast-forward: main has local commits or unrelated history."
            busy = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                    "rebase-apply", "sequencer", "BISECT_LOG", "index.lock")
            if any((common / name).exists() for name in busy):
                return "Skipped fast-forward: a Git operation is in progress."
            if git(primary, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none").stdout:
                return "Skipped fast-forward: primary checkout has local changes."
            if (git(primary, "rev-parse", tracking).stdout.strip() != tip
                    or git(primary, "rev-parse", "HEAD").stdout.strip() != head or not on_main()):
                return "Skipped fast-forward: checkout or remote tip changed."
            git(primary, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--no-edit", "--no-squash", tip)
            if on_main() and git(primary, "rev-parse", "HEAD").stdout.strip() == tip:
                return f"Fast-forwarded local main from {head[:7]} to {tip[:7]}."
    except BlockingIOError:
        return "Another main refresh is in progress."
    except (OSError, ValueError, RuntimeError, sp.SubprocessError):
        pass
    return "Could not verify the main refresh. Check the primary checkout and remote before syncing."
