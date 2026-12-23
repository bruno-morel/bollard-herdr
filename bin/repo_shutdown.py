"""Release only the resources owned by a verified, saved stream checkout."""
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time

from repo_compose import environment, prepared_environment
from repo_herdr import same_path
from repo_process import agent_running
import repo_sessions

BIN = Path(__file__).resolve().parent


def run(root, *args, env=None, timeout=60):
    p = sp.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip() or f"{args[0]} failed")
    return p.stdout


def managed(argv, role, stream):
    words = [Path(word).name for word in argv]
    return any(words[i:i+4] == ["repo_herdr.py", "_pane", role, stream]
               for i in range(len(words))) or (
        role == "work" and words[:3] == ["work", "_herdr-pane", stream]
    )


def menu_ready(text):
    return "Choice:" in text and ("n: new chat" in text or "n / new: START NEW" in text)


def _login_shell(row):
    return (row.get("argv") == ["/bin/zsh", "-l"] and not row.get("parent")
            and row.get("state") == "live" and type(row.get("pid")) is int and row["pid"] > 1)


def _process_tree():
    raw = sp.check_output(["ps", "-axww", "-o", "pid=,ppid=,pgid=,tpgid=,tty=,command="],
                          text=True, timeout=5)
    result = {}
    for line in raw.splitlines():
        fields = line.split(None, 5)
        if len(fields) == 6:
            pid, parent, group, foreground = map(int, fields[:4])
            result[pid] = (parent, group, foreground, *fields[4:])
    return result


def _recovery_owner(row, root, role, stream, *, menu=False):
    """A kept login shell is only a launcher if its *direct child* owns this pane."""
    if not (_login_shell(row) and row.get("keep") and same_path(row.get("cwd") or "/", root)):
        return False
    tree = _process_tree()
    pid = row["pid"]
    shell = tree.get(pid)
    children = [(p, v) for p, v in tree.items() if v[0] == pid]
    if not shell or shell[3] in ("?", "??") or shell[4] != "/bin/zsh -l" or len(children) != 1:
        return False
    child, proc = children[0]
    # Only accept the installed interpreter/script invocation from restore_shell.
    # Never search arbitrary argv for a matching substring.
    interpreter, sep, args = proc[4].partition(" ")
    prefix = f"{BIN}/repo_herdr.py _pane {role} {stream} "
    if (not sep or Path(interpreter).name not in ("Python", "python3", "python")
            or not args.startswith(prefix) or proc[3] != shell[3]):
        return False
    tail = args[len(prefix):].split()
    flags = dict(zip(tail[::2], tail[1::2]))
    provider = (row.get("labels") or {}).get("repo-tools.agent")
    if (len(tail) != 6 or set(flags) != {"--agent", "--mode", "--resume-id"}
            or provider not in ("codex", "claude", "cursor") or flags["--agent"] != provider
            or flags["--mode"] != "resume"
            or not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", flags["--resume-id"])):
        return False
    fg = (row.get("foreground") or {}).get("pid")
    if fg not in tree or tree[fg][1] != shell[2] or tree[fg][3] != shell[3]:
        return False
    if menu:
        # Core may report the group leader's interpreter at the menu.
        return fg == child and not any(v[0] == child for v in tree.values())
    seen = set()
    while fg in tree and fg not in seen:
        if fg == child:
            return True
        seen.add(fg)
        fg = tree[fg][0]
    return False


def managed_lead(row, root, role, stream, *, menu=False):
    return managed(row.get("argv", []), role, stream) or _recovery_owner(row, root, role, stream, menu=menu)


def at_close_menu(row, root, stream, key):
    labels = row.get("labels") or {}
    role = labels.get("repo-tools.role")
    if (row.get("state") != "live" or role not in ("studio", "work")
            or not managed_lead(row, root, role, stream, menu=True)
            or (labels.get("repo-tools.repo"), labels.get("repo-tools.stream")) != (key, stream)
            or not same_path(labels.get("repo-tools.checkout") or "/", root)
            or agent_running(row)):
        return False
    screen = run(root, "hc", "read", row["address"])
    return menu_ready(screen[-2000:]) and screen.rstrip().endswith("Choice:")


def parked_menu(row, root, stream, key, target):
    fg = row.get("foreground") or {}
    role = (row.get("labels") or {}).get("repo-tools.role")
    if (row.get("address") != target and not row.get("parent") and row.get("pid")
            and isinstance(row.get("turn"), int) and same_path(row.get("cwd") or "/", root)
            and (fg.get("pid") == row["pid"] and managed(fg.get("argv") or [], role, stream)
                 or _login_shell(row) and fg.get("pid") != row["pid"])
            and at_close_menu(row, root, stream, key)):
        return f"menu:{row['address']}:{row['pid']}:{row['turn']}"


def idle_lead_ticket(row, root, stream, key):
    labels, status, fg = row.get("labels") or {}, row.get("status") or {}, row.get("foreground") or {}
    role = labels.get("repo-tools.role")
    agent = labels.get("repo-tools.agent")
    if (row.get("state") != "live" or row.get("keep") is not True or row.get("parent")
            or role not in ("studio", "work") or agent not in ("codex", "claude")
            or status.get("state") != "idle" or status.get("kind") or status.get("app") != agent
            or fg.get("name") != agent or (labels.get("repo-tools.repo"), labels.get("repo-tools.stream")) != (key, stream)
            or not all(p and same_path(p, root) for p in (row.get("cwd"), labels.get("repo-tools.checkout")))
            or not re.fullmatch(r"t[0-9a-z]+", row.get("address") or "")):
        return None
    identity = (row.get("pid"), row.get("created_ms"), row.get("turn"), fg.get("pid"), row.get("status_ms"))
    if all(type(n) is int and n >= 0 for n in identity) and managed_lead(row, root, role, stream):
        return ":".join(["lead", row["address"], *map(str, identity)])


def exit_idle_lead(root, stream, key, ticket, hc):
    address = ticket.split(":")[1]
    lead = hc("get", address)
    if idle_lead_ticket(lead, root, stream, key) != ticket:
        raise RuntimeError("The other conversation changed after preview. Check again.")
    # Herdr rechecks idle at delivery and protects an unfinished input draft.
    hc("send", "--if", "idle", address, "/exit")
    for _ in range(24):
        current = hc("get", address)
        if any(current.get(k) != lead.get(k) for k in ("pid", "created_ms", "address", "argv", "labels")):
            raise RuntimeError("The other terminal identity changed. Check again.")
        if at_close_menu(current, root, stream, key):
            exit_menu(address, hc)
            return
        time.sleep(0.5)
    raise RuntimeError("The other conversation did not return to its launcher. Check again.")


def exit_menu(target, hc):
    row = hc("get", target)
    recovered = _login_shell(row)
    if recovered:
        labels = row.get("labels") or {}
        if not at_close_menu(row, labels.get("repo-tools.checkout") or "/", labels.get("repo-tools.stream"), labels.get("repo-tools.repo")):
            raise RuntimeError("Recovered launcher changed before exit. Check again.")
    hc("keep", target, "--off")
    hc("keys", target, "ctrl+d")
    shell_exit_sent = False
    for _ in range(20):
        current = hc("get", target)
        if current.get("state") == "finished":
            hc("rm", target)
            break
        if recovered and not shell_exit_sent and _login_shell(current) and (
                current.get("created_ms"), current["pid"], current.get("labels")
        ) == (row.get("created_ms"), row["pid"], row.get("labels")):
            tree = _process_tree()
            shell = tree.get(row["pid"])
            if (shell and shell[4] == "/bin/zsh -l" and shell[1] == shell[2] == row["pid"]
                    and not any(v[0] == row["pid"] for v in tree.values())
                    and (current.get("foreground") or {}).get("pid") == row["pid"]):
                # The recovered supervisor returned to the original empty login shell.
                hc("keys", target, "ctrl+d")
                shell_exit_sent = True
        time.sleep(0.25)
    else:
        raise RuntimeError("The terminal did not confirm exit. Inspect it before retrying cleanup.")


def empty_shell_ticket(row, root, stream, key, *, kept=True):
    """Identify a stream's unattended recovery shell, never a parked agent or a user job."""
    labels, fg = row.get("labels") or {}, row.get("foreground") or {}
    if (not _login_shell(row) or row.get("keep") is not kept or row.get("status")
            or not re.fullmatch(r"t[0-9a-z]+", row.get("address") or "")
            or labels.get("repo-tools.role") not in ("studio", "work")
            or labels.get("repo-tools.agent") not in ("codex", "claude", "cursor")
            or (labels.get("repo-tools.repo"), labels.get("repo-tools.stream")) != (key, stream)
            or not all(path and same_path(path, root) for path in
                       (row.get("cwd"), fg.get("cwd"), labels.get("repo-tools.checkout")))
            or fg.get("pid") != row["pid"] or fg.get("argv") != row["argv"]
            or type(row.get("created_ms")) is not int or type(row.get("turn")) is not int):
        return None
    tree = _process_tree()
    pid = row["pid"]
    shell = tree.get(pid)
    if (not shell or shell[4] != "/bin/zsh -l" or shell[1:3] != (pid, pid) or shell[3] in ("?", "??")
            or any(p != pid and (proc[0] == pid or proc[3] == shell[3]) for p, proc in tree.items())):
        return None
    return f"shell:{row['address']}:{pid}:{row['created_ms']}:{row['turn']}"


def exit_empty_shell(root, stream, key, ticket, hc):
    _, address, _, created, _ = ticket.split(":")
    def matches(kept):
        return empty_shell_ticket(hc("get", address), root, stream, key, kept=kept) == ticket
    if not matches(True):
        raise RuntimeError("A recovery terminal changed. Check again.")
    hc("keep", address, "--off")
    try:
        if not matches(False):
            raise RuntimeError("The shell is no longer empty. Check again.")
        hc("keys", address, "ctrl+d")
        for _ in range(20):
            rows = hc("ls", "--all")["terminals"]
            current = next((r for r in rows if r["address"] == address), None)
            if current is None:
                break
            if current.get("state") == "finished":
                ended = hc("get", address)
                if ended.get("created_ms") != int(created) or ended.get("state") != "finished":
                    raise RuntimeError("The terminal identity changed. Check again.")
                hc("rm", address)
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("The shell did not confirm exit. Inspect it before retrying.")
    except Exception:
        # Undo our keep change if this same shell is still open, including when a job started.
        row = hc("get", address)
        if row.get("state") == "live" and row.get("created_ms") == int(created) and not row.get("keep"):
            hc("keep", address)
        raise


def terminal_owners(root, stream, key, target, hc, *, finished=None):
    """Offer finished helpers and parked role menus for confirmed closure."""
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
            if finished is not None:
                helper = hc("get", address)
                ticket = (finished_helper(helper, root, target) or idle_lead_ticket(helper, root, stream, key)
                          or parked_menu(helper, root, stream, key, target)
                          or empty_shell_ticket(helper, root, stream, key))
                if ticket:
                    title = name or address
                    if ticket.startswith("shell:"):
                        title = helper["labels"]["repo-tools.role"].title() + " · empty recovery shell"
                    elif ticket.startswith("lead:"):
                        title = helper["labels"]["repo-tools.role"].title() + " · idle conversation"
                    finished.append(dict(ticket=ticket, name=title))
                    continue
            owners.append(f"{name} ({address})" if name else address)
    return owners


def finished_helper(row, root, target):
    """Only direct standalone agents whose latest turn finished in this checkout."""
    status = row.get("status") or {}
    fg = row.get("foreground") or {}
    argv = row.get("argv") or []
    if (target and row.get("parent") == target and row.get("state") == "live"
            and isinstance(status, dict) and status.get("state") == "done"
            and status.get("app") in ("codex", "claude") and argv
            and Path(argv[0]).name == fg.get("name") == status["app"]
            and fg.get("pid") == row.get("pid") and row.get("pid")
            and isinstance(row.get("turn"), int) and not row.get("keep")
            and same_path(row.get("cwd") or "/", root)):
        return f"{row['address']}:{row['pid']}:{row['turn']}"


def exit_terminals(root, stream, key, target, tickets, hc):
    for ticket in tickets:
        if ticket.startswith("lead:"):
            exit_idle_lead(root, stream, key, ticket, hc)
            continue
        if ticket.startswith("shell:"):
            exit_empty_shell(root, stream, key, ticket, hc)
            continue
        if ticket.startswith("menu:"):
            address = ticket.split(":")[1]
            if parked_menu(hc("get", address), root, stream, key, target) != ticket:
                raise RuntimeError("A role terminal changed after the preview. Check again.")
            exit_menu(address, hc)
            continue
        address = ticket.split(":")[0]
        row = hc("get", address)
        if finished_helper(row, root, target) != ticket:
            raise RuntimeError("A helper changed after the preview. Check again.")
        # Normal CLI exit preserves its chat. Never force input into an approval dialog.
        hc("send", address, "/exit")
        for _ in range(24):
            if address not in {r["address"] for r in hc("ls")["terminals"]}:
                if not row.get("rm"):
                    hc("rm", address)  # Core only accepts finished terminal records.
                break
            time.sleep(0.25)
        else:
            raise RuntimeError(f"{address} is still open. Inspect the helper and check again.")


def check_owners(root, stream, key, target, hc, approved=()):
    finished = [] if approved else None
    owners = terminal_owners(root, stream, key, target, hc, finished=finished)
    owners.extend(item["name"] for item in finished or [] if item["ticket"] not in approved)
    if owners:
        raise RuntimeError("Other terminals still use this checkout: " + ", ".join(owners)
                           + ". Finish them or choose Only close the view.")
    if shutil.which("zellij"):
        names = {repo_sessions.name(role, root) for role in ("studio", "work")}
        names.update(("studio-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:16],
                      f"work-{key}-{stream}"))
        if any(name in names and "EXITED" not in line for name, line in repo_sessions.listing().items()):
            raise RuntimeError("Close this stream’s Zellij session first, or choose Only close the view.")


RUNNER_LOG = re.compile(
    r"scratch/(?:tests/[0-9a-f]{12}/[a-z0-9-]{1,48}|"
    r"reviews/[0-9a-f]{12}/attempt-[0-9]+-[0-9a-f]{6}/[a-z0-9-]{1,40}-(?:claude-)?[0-9]+)\.log"
)


def scratch_logs(root):
    """Validate the cleanup boundary and identify local evidence without following links."""
    path = root / "scratch"
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_dir() or run(root, "git", "ls-files", "-z", "--", "scratch"):
        raise RuntimeError("Scratch contains tracked files or is not a regular directory. Inspect it before shutdown.")
    if sp.run(["git", "check-ignore", "-q", "--", "scratch/"], cwd=root).returncode:
        raise RuntimeError("The scratch directory must be Git-ignored before it can be cleaned.")
    if run(root, "git", "ls-files", "--others", "--exclude-standard", "-z", "--", "scratch/"):
        raise RuntimeError("Scratch contains files that are not ignored. Inspect it before shutdown.")
    def read_failed(error):
        raise error
    logs = set()
    for parent, dirs, files in os.walk(path, onerror=read_failed):
        if os.path.ismount(parent) or ".git" in dirs or ".git" in files:
            raise RuntimeError("Scratch contains a mounted directory or repository. Move it before shutdown.")
        for name in files:
            if name.endswith(".log"):
                file = Path(parent) / name
                rel = file.relative_to(root).as_posix()
                if RUNNER_LOG.fullmatch(rel) and not file.is_symlink() and file.is_file():
                    logs.add(rel)
    return logs


def clean_scratch(root):
    logs = scratch_logs(root)
    if logs is None:
        return
    # The entire directory is ignored. Git's -X can prune it as one entry,
    # even with negative pathspecs. Use anchored exclusions for runner files
    # only. Git removes these too if the verified worktree retirement succeeds.
    if logs:
        exclusions = [arg for rel in sorted(logs) for arg in ("-e", "/" + rel)]
        run(root, "git", "clean", "-fdx", *exclusions, "--", "scratch/")
    else:
        run(root, "git", "clean", "-fdX", "--", "scratch/")
    remaining = (root / "scratch").rglob("*")
    if (any(not (root / rel).is_file() or (root / rel).is_symlink() for rel in logs)
            or any(p.is_symlink() or (not p.is_dir() and p.relative_to(root).as_posix() not in logs)
                   for p in remaining)):
        raise RuntimeError("Scratch changed during cleanup. Inspect it before retrying.")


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
                and name in (project + "-" + logical, project + "_" + logical) and name not in external):
            result.append(name)
    return sorted(result)


def volume_plan(root, stream, key, remote, head):
    env = compose_env(root, stream, key)
    base = merged_base(root, head, remote, stream)
    return dict(head=head, base=base, volumes=owned_volumes(root, env) if base and env else [], docker=env is not None)


def down_project(root, env):
    """Compose can leave test containers whose names differ from its service names."""
    project = env["COMPOSE_PROJECT_NAME"]
    def remaining():
        return run(root, "docker", "ps", "-aq", "--no-trunc", "--filter",
                   "label=com.docker.compose.project=" + project, env=env).split()

    def down():
        run(root, "docker", "compose", "down", "--remove-orphans", env=env, timeout=180)

    try:
        down()
    except RuntimeError:
        ids = remaining()
        if not ids:
            raise
    else:
        ids = remaining()
    if ids:
        records = json.loads(run(root, "docker", "inspect", *ids, env=env))
        def inside(path):
            return bool(path) and any(same_path(root, p) for p in (Path(path), *Path(path).parents))
        if {r.get("Id") for r in records} != set(ids):
            raise RuntimeError("The remaining Docker containers changed. Check again.")
        for r in records:
            labels = r.get("Config", {}).get("Labels") or {}
            mounts = [m.get("Source") for m in r.get("Mounts", []) if m.get("Type") == "bind"]
            if (not re.fullmatch(r"[a-f0-9]{64}", r["Id"])
                    or labels.get("com.docker.compose.project") != project
                    or not labels.get("com.docker.compose.service")
                    or not (inside(labels.get("com.docker.compose.project.working_dir"))
                            or (mounts and all(inside(m) for m in mounts)))):
                raise RuntimeError("A remaining Docker container could not be tied to this checkout. Inspect it before retrying.")
        pending = set()
        for record in records:
            cid = record["Id"]
            try:
                run(root, "docker", "stop", cid, env=env, timeout=60)
                # Docker owns removal of --rm containers, including anonymous volumes.
                if (record.get("HostConfig") or {}).get("AutoRemove") is True:
                    pending.add(cid)
                else:
                    run(root, "docker", "rm", "--volumes", cid, env=env)
            except RuntimeError as exc:
                if cid not in remaining():
                    continue
                if "removal of container" not in str(exc) or "already in progress" not in str(exc):
                    raise
                pending.add(cid)
        deadline = time.monotonic() + 15
        while pending:
            pending.intersection_update(remaining())
            if pending:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Docker is still removing stream containers. Check again.")
                time.sleep(0.25)
        down()  # Release the project network after its last endpoint has left.
        if remaining():
            raise RuntimeError("The stream still has Docker containers. Check again.")


def cleanup(root, stream, key, approved_volumes=(), verify_volumes=None, *, keep_scratch=False, keep_docker=False):
    removed = []
    env = compose_env(root, stream, key)
    if env is not None and not keep_docker:
        if not keep_scratch:
            scratch_logs(root)  # Refuse unsafe cleanup before stopping containers.
        down_project(root, env)
        if approved_volumes:
            verify_volumes()
            owned = owned_volumes(root, env)
            for name in owned:
                if name in approved_volumes:
                    run(root, "docker", "volume", "rm", name, env=env)
                    removed.append(name)
    if not keep_scratch:
        clean_scratch(root)
    return removed


def primary_checkout(root):
    first = run(root, "git", "worktree", "list", "--porcelain", "-z").split("\0", 1)[0]
    if not first.startswith("worktree "):
        raise RuntimeError("Could not identify the primary checkout.")
    return Path(first[len("worktree "):]).resolve()


def cached_stream_ref(root, remote, url, stream, head):
    """Only the direct, exact tip in the normal fetch mapping of this push repository."""
    tracking = f"refs/remotes/{remote}/codex/{stream}"
    mapping = sp.run(["git", "config", "--get-all", f"remote.{remote}.fetch"], cwd=root,
                     capture_output=True, text=True)
    if (mapping.stdout.splitlines() == [f"+refs/heads/*:refs/remotes/{remote}/*"]
            and run(root, "git", "remote", "get-url", remote).strip() == url
            and sp.run(["git", "symbolic-ref", "--quiet", tracking], cwd=root, stdout=sp.DEVNULL).returncode == 1
            and sp.run(["git", "rev-parse", "--verify", "--quiet", tracking], cwd=root,
                       capture_output=True, text=True).stdout.strip() == head):
        return tracking


def retire_checkout(root, stream, job, verify):
    """Delete only the confirmed merged tip, preserving a retry path on refusal."""
    primary = primary_checkout(root)
    if same_path(root, primary) or not (root / ".git").is_file():
        raise RuntimeError("Only a linked worktree can be retired.")
    dest = job["destination"]
    head = job["cleanup_head"]
    ref = "refs/heads/codex/" + stream
    verify()
    if job.get("remove_remote"):
        url = run(root, "git", "remote", "get-url", "--push", dest["remote"]).strip()
        tip = run(root, "git", "ls-remote", "--", url, ref).split()
        if tip:
            if tip != [head, ref]:
                raise RuntimeError("Remote branch changed. Refresh the cleanup preview.")
            run(root, "git", "push", "--force-with-lease=" + ref + ":" + head, "--", url, ":" + ref)
    if job.get("remove_remote") or job.get("prune_tracking"):
        remote = dest["remote"]
        url = run(root, "git", "remote", "get-url", "--push", remote).strip()
        tracking = cached_stream_ref(root, remote, url, stream, head)
        if tracking and not run(root, "git", "ls-remote", "--", url, ref).strip():
            run(root, "git", "update-ref", "--no-deref", "-d", tracking, head)
    if job.get("remove_checkout"):
        verify()
        run(primary, "git", "worktree", "remove", str(root))
        if job.get("remove_branch"):
            registrations = run(primary, "git", "worktree", "list", "--porcelain", "-z").split("\0")
            if "branch " + ref in registrations:
                raise RuntimeError("Another worktree now uses the local branch. It was kept.")
            run(primary, "git", "update-ref", "-d", ref, head)


if __name__ == "__main__":
    if len(sys.argv) in (2, 3) and sys.argv[1] == "--refresh-main":
        from repo_main import refresh_primary
        expected = hashlib.sha256(sys.argv[2].encode()).hexdigest() if len(sys.argv) == 3 else None
        print(refresh_primary(Path.cwd(), url_hash=expected))
        sys.exit(0)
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
