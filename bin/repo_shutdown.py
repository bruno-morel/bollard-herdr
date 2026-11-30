"""Release only the resources owned by a verified, saved stream checkout."""
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess as sp
import sys

from repo_compose import environment, prepared_environment
from repo_herdr import same_path
import repo_sessions

BIN = Path(__file__).resolve().parent


def run(root, *args, env=None, timeout=60):
    p = sp.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip() or f"{args[0]} failed")
    return p.stdout


def terminal_owners(root, stream, key, target, hc):
    """Exclude our worker only. Other roles, helpers and shells may still use scratch."""
    owners = []
    for row in hc("ls")["terminals"]:
        address = row["address"]
        if "/" in address or address == target:
            continue
        labels = row.get("labels") or {}
        if address == os.environ.get("HC_TERMINAL_ID"):
            # The compact terminal list can omit labels.
            if (hc("get", address).get("labels") or {}).get("repo-tools.kind") == "checkpoint":
                continue
        cwd = Path(row.get("cwd") or "/").resolve()
        if (any(same_path(root, parent) for parent in (cwd, *cwd.parents)) or same_path(labels.get("repo-tools.checkout") or "/", root)
                or (labels.get("repo-tools.repo"), labels.get("repo-tools.stream")) == (key, stream)):
            name = row.get("name")
            owners.append(f"{name} ({address})" if name else address)
    return owners


def check_owners(root, stream, key, target, hc):
    owners = terminal_owners(root, stream, key, target, hc)
    if owners:
        raise RuntimeError("Other terminals still use this checkout: " + ", ".join(owners)
                           + ". Finish them or choose Only close the view.")
    if shutil.which("zellij"):
        names = {repo_sessions.name(role, root) for role in ("studio", "work")}
        names.update(("studio-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:16],
                      f"work-{key}-{stream}"))
        if any(name in names and "EXITED" not in line for name, line in repo_sessions.listing().items()):
            raise RuntimeError("Close this stream’s Zellij session first, or choose Only close the view.")


def scratch_ready(root):
    path = root / "scratch"
    if not os.path.lexists(path):
        return False
    if path.is_symlink() or not path.is_dir() or run(root, "git", "ls-files", "-z", "--", "scratch"):
        raise RuntimeError("Scratch contains tracked files or is not a regular directory. Inspect it before shutdown.")
    if sp.run(["git", "check-ignore", "-q", "--", "scratch/"], cwd=root).returncode:
        raise RuntimeError("The scratch directory must be Git-ignored before it can be cleaned.")
    def read_failed(error):
        raise error
    for parent, dirs, files in os.walk(path, onerror=read_failed):
        if os.path.ismount(parent) or ".git" in dirs or ".git" in files:
            raise RuntimeError("Scratch contains a mounted directory or repository. Move it before shutdown.")
    return True


def compose_env(root, stream, key):
    values = json.loads(run(root, BIN / "work", "_herdr-env", stream))
    if not prepared_environment(values, root):
        return None
    if values["COMPOSE_PROJECT_NAME"] != f"work-{key}-{stream}":
        raise RuntimeError("The Docker project has a legacy or shared name. Verify ownership before cleaning it up.")
    return environment(values)


def remote_branch_tip(root, url, ref):
    """Resolve one advertised branch and make that specific commit available locally."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    advertisement = run(root, "git", "ls-remote", "--symref", "--", url, ref, env=env)
    oid = re.search(r"^([a-f0-9]{40,64})\t" + re.escape(ref) + "$", advertisement, re.M)
    if not oid:
        return None, None
    tip = oid[1]
    if ref == "HEAD":
        symbolic = re.search(r"^ref: (refs/heads/[^\s]+)\tHEAD$", advertisement, re.M)
        if not symbolic:
            return None, None
        ref = symbolic[1]
    if sp.run(["git", "cat-file", "-e", tip + "^{commit}"], cwd=root, stderr=sp.DEVNULL).returncode:
        run(root, "git", "fetch", "--no-tags", "--no-write-fetch-head", "--", url, ref, env=env)
    return ref.removeprefix("refs/heads/"), tip


def merged_base(root, head, remote, stream):
    """Prove the exact tip reached the push repository's current default branch."""
    url = run(root, "git", "remote", "get-url", "--push", remote).strip()
    base, tip = remote_branch_tip(root, url, "HEAD")
    if not base or base == "codex/" + stream:
        return None
    if contains_commit(root, tip, head):
        # A freshly cut branch already points into main. Its database may still be in use.
        log = run(root, "git", "reflog", "show", "--format=%H%x09%gs", "refs/heads/codex/" + stream).splitlines()
        if log:
            initial, _, reason = log[-1].partition("\t")
            if initial != head and reason.startswith("branch: Created from ") and contains_commit(root, head, initial):
                return base
    if merged_pull_request(root, url, "codex/" + stream, base, head, tip):
        return base
    return None


def contains_commit(root, tip, commit):
    return sp.run(["git", "merge-base", "--is-ancestor", commit, tip], cwd=root).returncode == 0


def merged_pull_request(root, url, branch, base, head, tip):
    github = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
    if github and shutil.which("gh"):
        try:
            rows = json.loads(run(root, "gh", "pr", "list", "--repo", github[1], "--state", "merged",
                                  "--head", branch, "--base", base,
                                  "--json", "headRefOid,mergeCommit,isCrossRepository", timeout=15))
            for row in rows:
                commit = (row.get("mergeCommit") or {}).get("oid", "")
                if (row.get("isCrossRepository") is False and row["headRefOid"] == head
                        and re.fullmatch(r"[a-f0-9]{40,64}", commit) and contains_commit(root, tip, commit)):
                    return True
        except (RuntimeError, OSError, ValueError, sp.SubprocessError):
            pass  # Without a receipt, preserve the workspace.
    return False


def owned_volumes(root, env):
    project = env["COMPOSE_PROJECT_NAME"]
    config = json.loads(run(root, "docker", "compose", "config", "--format", "json", env=env))
    external = {v["name"] for v in config.get("volumes", {}).values() if v.get("external")}
    names = run(root, "docker", "volume", "ls", "--quiet", "--filter",
                "label=com.docker.compose.project=" + project, env=env).splitlines()
    if not names:
        return []
    records = json.loads(run(root, "docker", "volume", "inspect", *names, env=env))
    result = []
    for volume in records:
        labels = volume.get("Labels") or {}
        name = volume["Name"]
        logical = labels.get("com.docker.compose.volume")
        if (logical and labels.get("com.docker.compose.project") == project
                and name == project + "-" + logical and name not in external):
            result.append(name)
    return sorted(result)


def volume_plan(root, stream, key, remote, head):
    env = compose_env(root, stream, key)
    if env is None:
        return dict(head=head, base=None, volumes=[])
    base = merged_base(root, head, remote, stream)
    return dict(head=head, base=base, volumes=owned_volumes(root, env) if base else [])


def cleanup(root, stream, key, approved_volumes=(), verify_volumes=None):
    removed = []
    clean_scratch = scratch_ready(root)
    env = compose_env(root, stream, key)
    if env is not None:
        run(root, "docker", "compose", "down", "--remove-orphans", env=env, timeout=180)
        if approved_volumes:
            verify_volumes()
            owned = owned_volumes(root, env)
            for name in owned:
                if name in approved_volumes:
                    run(root, "docker", "volume", "rm", name, env=env)
                    removed.append(name)
    if clean_scratch:
        run(root, "git", "clean", "-fdX", "--", "scratch/")
        if (root / "scratch").is_dir() and any((root / "scratch").iterdir()):
            raise RuntimeError("Git preserved content in scratch. Inspect it before retrying.")
    return removed


if __name__ == "__main__":
    url, branch, head = sys.argv[1:]
    root = Path.cwd()
    try:
        base, tip = remote_branch_tip(root, url, "refs/heads/main")
    except (RuntimeError, OSError, sp.SubprocessError) as exc:
        sys.exit(f"Could not verify origin/main: {exc}")
    if tip and contains_commit(root, tip, head):
        print("feature commit is contained in origin/main")
    elif tip and merged_pull_request(root, url, branch, base, head, tip):
        print("merged pull request is included in origin/main")
    else:
        sys.exit(1)
