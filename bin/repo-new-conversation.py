#!/usr/bin/env python3
"""Explicit fresh chat in the exact managed stream; never create or switch a checkout."""
import argparse, errno, hashlib, importlib.util, json, os, re, shlex, subprocess as sp, sys, time, uuid
from pathlib import Path

BIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
from repo_process import agent_running
from contextlib import ExitStack
import repo_shutdown as shutdown
from repo_main import refresh_primary
from repo_shutdown import managed, menu_ready
import repo_operations as O
import repo_role_handoff as handoffs
import repo_roles as profiles

spec = importlib.util.spec_from_file_location("review", BIN / "repo-review.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def hc(*args):
    p = sp.run(["hc", "--json", *args], capture_output=True, text=True, timeout=20)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip())
    return json.loads(p.stdout)


def validate(row, root, stream, key):
    labels = row.get("labels") or {}
    status = row.get("status") or {}
    if (
        row.get("state") != "live"
        or labels.get("repo-tools.repo") != key
        or labels.get("repo-tools.stream") != stream
        or labels.get("repo-tools.role") not in ("studio", "work")
    ):
        raise RuntimeError(
            "Selected terminal is not this stream’s live lead conversation"
        )
    if not os.path.samefile(labels.get("repo-tools.checkout", ""), root):
        raise RuntimeError("Checkout mismatch; refresh the selected stream")
    if (
        not isinstance(status, dict)
        or status.get("state") not in ("idle", "done")
        or not agent_running(row)
    ):
        raise RuntimeError(
            "Finish/stop the current agent task first. A new conversation can only replace an idle managed agent."
        )
    # Only the managed supervisor provides the verified New chat menu.
    if not shutdown.managed_lead(row, root, labels["repo-tools.role"], stream):
        raise RuntimeError(
            "Bollard could not verify the launcher for this terminal. Leave the conversation open and check again."
        )
    return labels


ACTIVE = O.CHECKPOINT_ACTIVE


def paths(stream):
    ctx = R.resolve(stream)
    root, stream, review, packet, key = ctx
    return ctx, review.parents[2] / "agents" / key / stream / "workflow"


def guard(flow, review):
    if R.read(flow / "state.json", {}).get("state") in O.WORKFLOW_ACTIVE:
        raise RuntimeError(
            "Pause/finish the implementation workflow before starting a fresh conversation"
        )
    if R.read(review / "state.json", {}).get("state") in ("preflight", "reviewing"):
        raise RuntimeError("Wait for the current review to finish")


def config(root, name):
    p = sp.run(
        ["git", "-C", str(root), "config", "--get", name],
        capture_output=True,
        text=True,
    )
    return p.stdout.strip() if p.returncode == 0 else ""


def push_destination(root, stream, *, close=False):
    branch = "codex/" + stream
    remote = config(root, "branch." + branch + ".remote") or "origin"
    ref = config(root, "branch." + branch + ".merge") or "refs/heads/" + branch
    if (
        remote == "."
        or remote.startswith("-")
        or remote not in R.git(root, "remote").splitlines()
    ):
        raise RuntimeError(
            "Configure a remote for this stream before saving and restarting"
        )
    if ref != "refs/heads/" + branch and close:
        # Some older worktrees track the base branch for pulling. For an already
        # saved checkout the controller explicitly addresses its own feature ref.
        clean_head(root, stream)
        ref = "refs/heads/" + branch
    if ref != "refs/heads/" + branch:
        raise RuntimeError(
            "Checkpoint push must target this stream branch, never main or another branch"
        )
    url = R.git(root, "remote", "get-url", "--push", remote)
    return dict(
        remote=remote, ref=ref, url_hash=hashlib.sha256(url.encode()).hexdigest()
    )


def clean_head(root, stream):
    if R.git(root, "symbolic-ref", "--quiet", "--short", "HEAD") != "codex/" + stream:
        raise RuntimeError("Branch changed; restart refused")
    if R.git(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
        raise RuntimeError(
            "Uncommitted or untracked files remain; save intentional changes or explain the blocker"
        )
    return R.git(root, "rev-parse", "HEAD")


def verify_saved(root, stream, job):
    head = clean_head(root, stream)
    if job.get("merged_backup") == head:
        dest = push_destination(root, stream, close=job.get("close_stream") and not job.get("agent_checkpoint"))
        if dest != job["destination"] or not shutdown.merged_base(root, head, dest["remote"], stream):
            raise RuntimeError("The saved commit can no longer be verified on the remote default branch.")
        url = R.git(root, "remote", "get-url", "--push", dest["remote"])
        remote_ref = shutdown.run(root, "git", "ls-remote", "--", url, dest["ref"],
                                  env=dict(os.environ, GIT_TERMINAL_PROMPT="0")).strip()
        if remote_ref and remote_ref.split()[0] != head:
            raise RuntimeError("The remote stream branch has a different tip. Reconcile it before shutdown.")
        proof = dict(head=head)
    else:
        proof = verify_remote(root, stream, job, head)
    if clean_head(root, stream) != head:
        raise RuntimeError("Commit changed during verification; restart refused")
    if job.get("close_stream") and not job.get("agent_checkpoint"):
        return proof
    rel = "docs/handoffs/" + stream + "/context.md"
    path = R.safe(root, rel)
    if not path.is_file() or job["token"] not in path.read_text():
        raise RuntimeError("The current checkpoint is missing from context.md")
    R.git(root, "ls-files", "--error-unmatch", "--", rel)
    if job.get("handoff"):
        note = handoffs.notes(stream, job["handoff"])
        saved = R.safe(root, note)
        if not saved.is_file() or job["token"] not in saved.read_text():
            raise RuntimeError(
                "Save the outgoing role progress note with this checkpoint token first"
            )
        R.git(root, "ls-files", "--error-unmatch", "--", note)
    proof["context_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return proof


def verify_remote(root, stream, job, head):
    destination = push_destination(root, stream, close=job.get("close_stream") and not job.get("agent_checkpoint"))
    if destination != job["destination"]:
        raise RuntimeError("Push destination changed; restart refused")
    # Query the push destination directly; a stale tracking ref is not proof of backup.
    url = R.git(root, "remote", "get-url", "--push", destination["remote"])
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    reply = sp.run(
        ["git", "ls-remote", "--exit-code", "--", url, destination["ref"]],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=25,
        env=env,
    )
    if reply.returncode or not any(
        line.split() == [head, destination["ref"]] for line in reply.stdout.splitlines()
    ):
        raise RuntimeError(
            "Remote checkpoint could not be verified. Resolve push/network/authentication first; conversation stays open"
        )
    return dict(head=head)


def checkpoint_prompt(stream, job):
    command = shlex.join(
        [
            str(BIN / "repo-new-conversation.py"),
            stream,
            "--target",
            job["target"],
            "--checkpoint-ready",
            job["token"],
        ]
    )
    report = shlex.join(
        [
            str(BIN / "repo-new-conversation.py"),
            stream,
            "--target",
            job["target"],
            "--progress-token",
            job["token"],
            "--stage",
        ]
    )
    dest = job["destination"]
    resume = job.get("resume_from", "saving")
    extra = ""
    if job.get("handoff"):
        extra = f"Before committing, save your role progress in {handoffs.notes(stream, job['handoff'])}, including Checkpoint: {job['token']}. Keep shared context current and preserve all other role notes. The destination role is {job['handoff']['id']}; record next steps for it. The controller will open that role after verification, not continue this role."
    purpose = "save a checkpoint and start a new conversation"
    after = "start a fresh one with the selected role and shared handoff"
    if job.get("close_stream"):
        purpose = "close down this workstream"
        after = "shut down the stream"
        if job.get("remove_checkout"):
            after += " and remove the worktree including all scratch files. Report a blocker if any are still needed"
        elif not job.get("keep_scratch"):
            after += " and clean ignored scratch files except local test and review logs. Report a blocker if other scratch files are still needed"
    return f"""{extra}
The user selected {purpose} in this SAME stream.
Resume from {resume}. This is attempt {job.get('attempt',1)} of the SAME checkpoint token. Inspect actual files first. Preserve the saved context if it still accurately captures progress. Do NOT repeat a successful commit or push: if the checkout/context is already committed, skip committing; if the exact current commit is already on the designated remote, skip pushing. If new changes invalidate that saved work, save only what is missing. Report only the stages you actually enter.
Do this bounded handoff now; do not continue implementation or start tests/review/helpers.
Before step 1 run: {report} saving
Before step 2 run: {report} committing
Before step 3 run: {report} pushing
If any step fails, run: {report} failed --detail "brief blocker (no secrets)" and explain it in chat. These are progress reports, not evidence of success.
1. Update docs/handoffs/{stream}/context.md with the actual current request, completed progress, decisions, unfinished work, next concrete steps, known failures, exact existing validation results/limitations, useful paths and how to resume. Preserve prior important context. Include the line Checkpoint: {job['token']}. Update implementation-plan.md if needed; do not overwrite handoff source documents or invent history.
2. Inspect Git status, staged changes and diffs. Commit all intentional source/docs/test changes for this stream, including unfinished work as an honest WIP checkpoint. Preserve existing staged work. Do not discard, stash, amend, reset, force-add ignored assets, add secrets, or commit unrelated/uncertain files. If ownership or sensitive content is unclear, explain the blocker and stop with the conversation open. Durable artifacts belong in tracked docs/assets; scratch and local runtime are NOT backed up by this checkpoint. Record any needed ignored artifacts as a limitation and ask if they must be preserved elsewhere.
3. Push ONLY the stream branch to remote {dest['remote']}, ref {dest['ref']}. You are explicitly authorized to commit and push this checkpoint. Never push to main, force-push, bypass hooks, merge/rebase, change remotes, deploy, reset Claude budgets or claim completion/review approval. If the push or hooks fail, report the error and stop; do not broaden the task to fix everything.
4. Run {command} as your LAST operation. It independently verifies clean tracked/untracked state, the saved context and the actual remote commit. If it fails, explain why and stop; no automatic test reruns. On success, end your turn and wait. The controller will exit this chat normally and {after}. Do not exit or start the new conversation yourself.
"""


STAGES = O.CHECKPOINT_STAGES
LABELS = O.CHECKPOINT_LABELS


def state(flow, job, phase, message):
    O.transition(job, phase, message)
    R.write(flow / "new-chat.json", job)


def report_progress(a, ctx, flow):
    job = R.read(flow / "new-chat.json", {})
    if (
        job.get("state") != "saving"
        or job.get("token") != a.progress_token
        or job.get("target") != a.target
        or os.environ.get("HC_TERMINAL_ID") != a.target
    ):
        raise RuntimeError(
            "Progress belongs to another agent or an inactive checkpoint"
        )
    with R.lock(flow / "progress.lock"):
        path = flow / ("progress-" + job["token"] + ".json")
        old = R.read(path, {})
        if old.get("stage") == "failed":
            raise RuntimeError("Checkpoint failure already reported")
        if a.stage != "failed" and STAGES.index(a.stage) < STAGES.index(
            old.get("stage", "saving")
        ):
            raise RuntimeError("Checkpoint progress cannot move backwards")
        R.write(
            path,
            dict(
                token=job["token"],
                stage=a.stage,
                failed_stage=old.get("stage", job.get("stage", "saving")),
                detail=(a.detail or "")[:500],
                at=R.now(),
            ),
        )
    print(json.dumps(dict(message="Checkpoint progress reported", stage=a.stage)))


def send_to_ready_agent(target, text):
    row = hc("get", target)
    status = row.get("status")
    state = status.get("state") if isinstance(status, dict) else None
    if row.get("state") != "live" or state not in ("idle", "done") or not agent_running(row):
        raise RuntimeError("The selected agent is busy or unavailable. Check its conversation before retrying.")
    # Core's exact send guard accepts idle and working only. A finished turn
    # accepts normal input and core still protects approval dialogs.
    guard = ("--if", "idle") if state == "idle" else ()
    return hc("send", target, text, *guard)


def restart(target, start=True):
    sent = send_to_ready_agent(target, "/exit")
    # /exit can succeed without starting a model turn. Verify the foreground
    # program and its current prompt before acting on the terminal again.
    for _ in range(24):
        time.sleep(0.5)
        current = hc("get", target)
        if current.get("state") != "live":
            raise RuntimeError(
                "Terminal exited. Reopen with --new-chat; checkpoint is saved"
            )
        if not agent_running(current):
            r = sp.run(
                ["hc", "read", target], capture_output=True, text=True, timeout=10
            )
            if r.returncode == 0 and menu_ready(r.stdout[-2000:]) and r.stdout.rstrip().endswith("Choice:"):
                if start:
                    hc("send", target, "n")
                return
        elif sent.get("started") is False and (current.get("status") or {}).get("state") in ("working", "blocked"):
            raise RuntimeError("Agent is busy or waiting for input. The exit request will not be repeated.")
    if not start:
        raise RuntimeError("Could not verify the agent’s exit to its resume menu. Check the terminal before continuing.")
    raise RuntimeError(
        "Checkpoint saved, but New chat menu was not confirmed. Exit normally and choose n; no automatic retry"
    )


def launch_handoff(root, stream, flow, job):
    """Wait for this one launch, keeping its logs on the checkpoint terminal."""
    handoff = job["handoff"]
    command = [
        sys.executable, str(BIN / "repo_herdr.py"), handoff["base"], stream,
        "--profile", handoff["id"], "--agent", handoff["agent"], "--new-chat",
    ]
    # Work may spend minutes in compose up --build before it creates a pane.
    # Only the controller writes the heartbeat. A dead controller still expires.
    with sp.Popen(command, cwd=root) as launcher:
        while True:
            try:
                code = launcher.wait(timeout=15)
                break
            except sp.TimeoutExpired:
                job["heartbeat"] = time.time()
                R.write(flow / "new-chat.json", job)
    if code:
        raise RuntimeError(
            f"Checkpoint saved. The {handoff['id']} launcher exited with status {code}. "
            "Inspect the checkpoint terminal before opening the destination."
        )


def handoff_terminal(root, stream, target, handoff):
    """Confirm the launcher's recorded terminal, even if its current directory changed."""
    import repo_herdr as H

    pref = H.agent_api().preferences(root, stream, handoff["base"])
    address = H.read_record(pref).get("address")
    if address != target and re.fullmatch(r"t[0-9a-z]+", address or ""):
        row = hc("get", address)
        labels = row.get("labels") or {}
        if (row.get("address") == address and row.get("state") == "live"
                and labels.get("repo-tools.repo") == pref.parents[1].name
                and labels.get("repo-tools.stream") == stream
                and labels.get("repo-tools.role") == handoff["base"]
                and labels.get("repo-tools.profile") == handoff["id"]
                and labels.get("repo-tools.agent") == handoff["agent"]
                and H.same_path(labels.get("repo-tools.checkout") or "/", root)
                and shutdown.managed_lead(row, root, handoff["base"], stream)):
            return address
    raise RuntimeError(
        "Checkpoint saved, but the destination terminal could not be verified. "
        "Inspect the stream before opening another conversation."
    )


def finish_checkpoint(root, stream, flow, job, at_menu=False):
    handoff = job.get("handoff")
    if not handoff:
        if at_menu:
            hc("send", job["target"], "n")
        else:
            restart(job["target"])
        return
    if job.get("handoff_dispatched"):
        raise RuntimeError(
            "Handoff launch was already requested. Inspect the destination conversation; it will not be launched twice."
        )
    handoffs.validate(root, handoff)
    import repo_herdr as H

    api = H.agent_api()
    # Check destination ownership again after the checkpoint, before exiting anything.
    source = hc("get", job["target"])
    handoffs.prepare(api, root, stream, source, handoff["id"], H.local_terminals(root))
    if not at_menu:
        restart(job["target"], start=False)
    # Persist dispatch before the side effect: uncertain acknowledgements must not replay.
    job["handoff_dispatched"] = True
    message = f"Checkpoint verified. Opening {handoff['id']} in this stream."
    if handoff["base"] == "work" and handoff["source_base"] != "work":
        message += " Preparing Docker services if configured."
    state(flow, job, "restarting", message)
    if handoff["base"] == handoff["source_base"]:
        pref = api.preferences(root, stream, handoff["base"])
        profiles.select(root, pref, handoff["base"], handoff["id"])
        hc("send", job["target"], "n")
        job["destination_terminal"] = job["target"]
    else:
        launch_handoff(root, stream, flow, job)
        job["destination_terminal"] = handoff_terminal(root, stream, job["target"], handoff)


def receipt(a, ctx, flow):
    root, stream, review, packet, key = ctx
    job = R.read(flow / "new-chat.json", {})
    if (
        job.get("state") != "saving"
        or job.get("token") != a.checkpoint_ready
        or job.get("target") != a.target
        or os.environ.get("HC_TERMINAL_ID") != a.target
    ):
        raise RuntimeError(
            "Only the assigned current agent can acknowledge this pending checkpoint"
        )
    proof = verify_saved(root, stream, job)
    R.write(
        flow / ("checkpoint-" + job["token"] + ".json"),
        dict(proof, token=job["token"], at=R.now()),
    )
    print(
        json.dumps(
            dict(
                message="Context, clean checkout and remote commit verified. End your turn so the controller can finish the requested operation."
            )
        )
    )


def retry_stage(root, stream, job):
    if R.git(root, "symbolic-ref", "--quiet", "--short", "HEAD") != "codex/" + stream:
        raise RuntimeError("Branch changed; retry refused")
    if push_destination(root, stream, close=job.get("close_stream") and not job.get("agent_checkpoint")) != job["destination"]:
        raise RuntimeError("Push destination changed; inspect it before retrying")
    path = R.safe(root, "docs/handoffs/" + stream + "/context.md")
    if not path.is_file() or job["token"] not in path.read_text():
        return "saving"
    if R.git(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
        return "committing"
    try:
        verify_saved(root, stream, job)
    except (RuntimeError, sp.SubprocessError):
        return "pushing"
    return "verifying"


def retry_job(a, ctx, flow):
    root, stream, review, packet, key = ctx
    with R.lock(flow / "new-chat.lock"), R.lock(flow / "new-chat-worker.lock"), R.lock(
        flow / "launch.lock"
    ), R.lock(review / "launch.lock"):
        job = R.read(flow / "new-chat.json", {})
        if job.get("close_stream"):
            raise RuntimeError("Use Close down workstream to recheck the current checkout and retry cleanup.")
        O.require_retry("checkpoint", job, a.retry, target=a.target)
        guard(flow, review)
        row = hc("get", a.target)
        if job.get("failed_stage") == "restarting":
            # An accepted New chat command might already have started a new agent.
            if agent_running(row):
                raise RuntimeError(
                    "An agent is already running after restart. Inspect its conversation; it will not be exited again."
                )
            labels = row.get("labels") or {}
            if (
                row.get("state") != "live"
                or "repo_herdr.py" not in str(row.get("argv", []))
                or labels.get("repo-tools.role") not in ("studio", "work")
                or labels.get("repo-tools.repo") != key
                or labels.get("repo-tools.stream") != stream
                or not os.path.samefile(labels.get("repo-tools.checkout", ""), root)
            ):
                raise RuntimeError("Restart terminal identity changed")
            verify_saved(root, stream, job)
            r = sp.run(
                ["hc", "read", a.target], capture_output=True, text=True, timeout=10
            )
            if r.returncode or not menu_ready(r.stdout[-2000:]):
                raise RuntimeError(
                    "New chat menu is not available; inspect the terminal before retrying"
                )
            try:
                finish_checkpoint(root, stream, flow, job, at_menu=True)
            except Exception as exc:
                state(flow, job, "needs-you", str(exc))
                raise
            state(
                flow,
                job,
                "started",
                "Saved checkpoint verified. Fresh conversation requested from the existing menu.",
            )
            print(json.dumps(job))
            return
        validate(row, root, stream, key)
        job["resume_from"] = retry_stage(root, stream, job)
        job["attempt"] = job.get("attempt", 1) + 1
        job.pop("failed_stage", None)
        for name in ("progress-", "checkpoint-"):
            (flow / (name + job["token"] + ".json")).unlink(missing_ok=True)
        state(
            flow,
            job,
            "queued",
            "Retrying from "
            + job["resume_from"]
            + "; completed checkpoint work is preserved.",
        )
    launch_worker(root, stream, job)
    print(json.dumps(job))


def launch_worker(root, stream, job):
    args = [
        "run",
        "--bg",
        *(["--rm"] if job.get("close_stream") else []),
        "--no-parent",
        "--no-notify",
        "--name",
        "cp-" + job["token"] + "-" + str(job.get("attempt", 1)),
        "--cwd",
        str(root),
        "--label",
        "repo-tools.kind=checkpoint",
    ]
    try:
        hc(
            *args,
            "--",
            sys.executable,
            str(BIN / "repo-new-conversation.py"),
            stream,
            "--worker",
            job["token"],
        )
    except Exception:
        raise RuntimeError(
            "Checkpoint launch was not confirmed. Inspect status before retrying; no automatic replay."
        )


def close_workstream(ctx, flow, job):
    root, stream, review, _, key = ctx
    target = job.get("target")
    shutdown.check_owners(root, stream, key, target, hc)
    R.ensure_tests_idle(review)
    if not job.get("keep_scratch"):
        shutdown.scratch_logs(root)
    shutdown.compose_env(root, stream, key)
    verify_saved(root, stream, job)
    stat = root.stat()
    common = R.git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    state(flow, job, "closing", "Closing the saved conversation and cleaning up Docker and scratch…")
    # Launchers for both roles share this lock. Keep their agent locks through cleanup.
    with ExitStack() as locks:
        locks.enter_context(R.lock(flow.parent / "herdr-launch.lock"))
        if target:
            row = hc("get", target)
            if agent_running(row):
                validate(row, root, stream, key)
                restart(target, start=False)
            require_close_menu(hc("get", target), root, stream, key)
        for role in ("studio", "work"):
            locks.enter_context(R.lock(flow.parent / (role + ".lock")))
        shutdown.check_owners(root, stream, key, target, hc)
        verify_saved(root, stream, job)
        if target:
            require_close_menu(hc("get", target), root, stream, key)
            shutdown.exit_menu(target, hc)
        def verify_volumes():
            proof = verify_saved(root, stream, job)
            if (proof["head"] != job["volume_head"]
                    or not shutdown.merged_base(root, proof["head"], job["destination"]["remote"], stream)
                    or clean_head(root, stream) != proof["head"]):
                raise RuntimeError("Merge or checkout changed since confirmation. Volumes kept. Check again.")

        volumes = job.get("volumes", [])
        if volumes:
            verify_volumes()
        def verify_cleanup():
            shutdown.check_owners(root, stream, key, None, hc)
            R.ensure_tests_idle(review)
            if (verify_saved(root, stream, job)["head"] != job["cleanup_head"]
                    or not shutdown.merged_base(root, job["cleanup_head"], job["destination"]["remote"], stream)
                    or clean_head(root, stream) != job["cleanup_head"]):
                raise RuntimeError("Checkout changed since the cleanup preview. Check again.")
        retire = job.get("remove_checkout") or job.get("remove_remote") or job.get("prune_tracking")
        if retire:
            verify_cleanup()
        removed = shutdown.cleanup(root, stream, key, volumes, verify_volumes,
                                   keep_scratch=job.get("keep_scratch"), keep_docker=job.get("keep_docker"))
        verify_saved(root, stream, job)
        if retire:
            locks.enter_context(R.lock(review.parents[2] / "recovery.lock"))
            folder = review.parents[2].resolve() / "work" / key / stream
            if job.get("remove_checkout") and folder.resolve() != folder:
                raise RuntimeError("Workspace configuration points outside its expected directory.")
            shutdown.retire_checkout(root, stream, job, verify_cleanup)
            if job.get("remove_checkout"):
                for name in ("state.env", "compose.work.json", "compose.env"):
                    (folder / name).unlink(missing_ok=True)
                try:
                    folder.rmdir()
                except OSError as exc:
                    if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY):
                        raise

        from repo_reboot import forget_closed_stream
        forget_closed_stream((stat.st_dev, stat.st_ino), key, stream)

    message = "Workstream shut down. Clean checkout and remote commit verified."
    if job.get("remove_checkout"):
        message += " Linked worktree removed."
    if removed:
        message += " Deleted volumes: " + ", ".join(removed) + "."
    if set(volumes) - set(removed):
        message += " Some selected volumes were absent or no longer stream-owned."
    # The linked checkout may now be gone. Refresh outside the global recovery
    # lock and never make a completed teardown retryable on a network failure.
    dest = job["destination"]
    job["main_refresh"] = refresh_primary(common, dest["remote"], dest["url_hash"])
    state(flow, job, "closed", message + " " + job["main_refresh"])


def require_close_menu(row, root, stream, key):
    if not shutdown.at_close_menu(row, root, stream, key):
        raise RuntimeError("Return the selected terminal to its managed resume menu before shutdown.")


def prepare_close(ctx, flow, job):
    root, stream, review, _, key = ctx
    tickets = job.get("helpers", [])
    shutdown.check_owners(root, stream, key, job.get("target"), hc, tickets)
    R.ensure_tests_idle(review)
    if job.get("target"):
        row = hc("get", job["target"])
        if agent_running(row):
            validate(row, root, stream, key)
            if R.git(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
                push_destination(root, stream)  # The agent needs its usual safe upstream before saving changes.
                shutdown.exit_terminals(root, stream, key, job["target"], tickets, hc)
                job["agent_checkpoint"] = True
                return False
        else:
            require_close_menu(row, root, stream, key)
    head = clean_head(root, stream)
    dest = push_destination(root, stream, close=True)
    if dest != job["destination"]:
        raise RuntimeError("Push destination changed. Inspect the stream before retrying.")
    state(flow, job, "verifying", "Saving the committed stream branch to its remote…")
    if shutdown.merged_base(root, head, dest["remote"], stream):
        job["merged_backup"] = head  # Merged PRs often already had their remote branch deleted.
    else:
        shutdown.run(root, "git", "-c", "push.followTags=false", "push", "--no-force", "--", dest["remote"],
                     head + ":" + dest["ref"], env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    verify_saved(root, stream, job)
    shutdown.exit_terminals(root, stream, key, job.get("target"), tickets, hc)
    close_workstream(ctx, flow, job)
    return True


def worker(a, ctx, flow):
    root, stream, review, packet, key = ctx
    with R.lock(flow / "new-chat-worker.lock"), R.lock(flow / "launch.lock"), R.lock(
        review / "launch.lock"
    ):
        job = R.read(flow / "new-chat.json", {})
        if job.get("token") != a.worker or job.get("state") != "queued":
            raise RuntimeError("Checkpoint request changed; nothing sent")
        try:
            guard(flow, review)
            if job.get("close_stream") and prepare_close(ctx, flow, job):
                return
            initial = hc("get", job["target"])
            validate(initial, root, stream, key)
            state(
                flow,
                job,
                "saving",
                "Saving context, committing intended changes and pushing the stream branch…",
            )
            if job.get("resume_from") == "verifying":
                state(
                    flow,
                    job,
                    "verifying",
                    "Rechecking the saved checkpoint; no context rewrite, commit or push needed…",
                )
                verify_saved(root, stream, job)
                state(
                    flow,
                    job,
                    "restarting",
                    "Checkpoint verified. Opening fresh conversation…",
                )
                finish_checkpoint(root, stream, flow, job)
                state(
                    flow,
                    job,
                    "started",
                    "Checkpoint verified. Fresh conversation requested.",
                )
                return
            job["stage"] = job.get("resume_from", "saving")
            sent = send_to_ready_agent(job["target"], checkpoint_prompt(stream, job))
            if sent.get("started") is False:
                raise RuntimeError(
                    "Agent is no longer idle; no checkpoint task was started"
                )
            deadline = time.monotonic() + 1200
            while time.monotonic() < deadline:
                time.sleep(2)
                progress = R.read(flow / ("progress-" + job["token"] + ".json"), {})
                stage = progress.get("stage")
                if stage == "failed":
                    job["stage"] = progress.get(
                        "failed_stage", job.get("stage", "saving")
                    )
                    raise RuntimeError(
                        progress.get("detail")
                        or "Agent reported a checkpoint failure; inspect the conversation"
                    )
                if stage in ("saving", "committing", "pushing") and stage != job.get(
                    "stage"
                ):
                    job["stage"] = stage
                    job.setdefault("history", []).append(
                        dict(stage=stage, at=progress.get("at"))
                    )
                proof = R.read(flow / ("checkpoint-" + job["token"] + ".json"), {})
                row = hc("get", job["target"])
                st = (row.get("status") or {}).get("state")
                if row.get("state") != "live":
                    raise RuntimeError(
                        "Agent exited before checkpoint verification; reopen its saved conversation"
                    )
                if proof and st in ("idle", "done"):
                    validate(row, root, stream, key)
                    state(
                        flow,
                        job,
                        "verifying",
                        "Checking saved context and the remote commit before restart…",
                    )
                    current = verify_saved(root, stream, job)
                    if any(current[k] != proof.get(k) for k in current):
                        raise RuntimeError(
                            "Checkpoint changed after acknowledgement; restart refused"
                        )
                    if job.get("close_stream"):
                        close_workstream(ctx, flow, job)
                        return
                    state(
                        flow,
                        job,
                        "restarting",
                        "Checkpoint verified. Opening fresh conversation in the same stream…",
                    )
                    finish_checkpoint(root, stream, flow, job)
                    state(
                        flow,
                        job,
                        "started",
                        "Checkpoint committed and pushed. Fresh conversation requested in the same stream.",
                    )
                    return
                if (
                    not proof
                    and st in ("idle", "done")
                    and row.get("turn", 0) > initial.get("turn", 0)
                ):
                    raise RuntimeError(
                        "Agent ended without a verified checkpoint. Read its explanation; the conversation was not restarted"
                    )
                job["message"] = (
                    "Waiting for your approval/input in the current conversation…"
                    if st == "blocked"
                    else LABELS.get(job.get("stage"), "Saving checkpoint") + "…"
                )
                job["heartbeat"] = time.time()
                R.write(flow / "new-chat.json", job)
            raise RuntimeError(
                "Checkpoint was not confirmed within 20 minutes. Current agent was left running; inspect its progress before retrying"
            )
        except Exception as e:
            state(flow, job, "needs-you", str(e))
            raise


def main():
    p = argparse.ArgumentParser(
        description="Save context, commit and push the current stream before opening fresh chat context."
    )
    p.add_argument("stream")
    p.add_argument("--target")
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--close-preview", action="store_true")
    p.add_argument("--shutdown-status", metavar="TOKEN")
    p.add_argument("--helper", action="append", default=[])
    p.add_argument("--cleanup-head")
    for flag in ("keep-scratch", "keep-docker", "remove-checkout", "remove-branch", "remove-remote", "prune-tracking"):
        p.add_argument("--" + flag, action="store_true")
    p.add_argument("--volume-head")
    p.add_argument("--volume", action="append", default=[])
    p.add_argument("--close-stream", action="store_true")
    p.add_argument("--status", action="store_true")
    p.add_argument("--activity", action="store_true", help="Include saved stream activity in status")
    p.add_argument(
        "--handoff-profile", help="Checkpoint then hand off to a configured role"
    )
    p.add_argument("--checkpoint-ready")
    p.add_argument("--worker")
    p.add_argument("--progress-token")
    p.add_argument("--stage", choices=["saving", "committing", "pushing", "failed"])
    p.add_argument("--detail")
    p.add_argument("--retry", metavar="CHECKPOINT_TOKEN")
    a = p.parse_args()
    if a.shutdown_status:
        if not re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", a.stream) or not re.fullmatch("[0-9a-f]{16}", a.shutdown_status):
            p.error("Invalid shutdown receipt")
        common = Path(R.git(".", "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        key = hashlib.sha256(os.fsencode(common)).hexdigest()[:16]
        base = Path(os.getenv("XDG_STATE_HOME", Path.home()/".local/state"))
        job = R.read(base / "repo-tools/agents" / key / a.stream / "workflow/new-chat.json", {})
        if not job.get("close_stream") or job.get("token") != a.shutdown_status:
            p.error("Shutdown receipt no longer matches this request")
        print(json.dumps(O.describe("checkpoint", job)))
        return
    if (a.remove_checkout and (a.keep_scratch or a.keep_docker) or a.remove_branch and not a.remove_checkout
            or a.keep_docker and a.volume):
        p.error("Keeping a dependent resource requires keeping its checkout or Docker project.")
    if (a.remove_checkout or a.remove_remote or a.prune_tracking) and not (a.close_stream and a.confirm
            and re.fullmatch("[0-9a-f]{40,64}", a.cleanup_head or "")):
        p.error("Retiring a stream requires the confirmed preview commit.")
    if a.helper and not (a.close_stream and a.confirm
            and all((re.fullmatch(r"(?:menu:)?t[0-9a-z]+:[0-9]+:[0-9]+", t) and (a.target or t.startswith("menu:")))
                    or re.fullmatch(r"shell:t[0-9a-z]+:[0-9]+:[0-9]+:[0-9]+", t)
                    or re.fullmatch(r"lead:t[0-9a-z]+(?::[0-9]+){5}", t) for t in a.helper)):
        p.error("Closing other terminals requires their confirmed identities.")
    ctx, flow = paths(a.stream)
    root, stream, review, packet, key = ctx
    if (a.close_preview or a.close_stream) and not root.samefile(Path.cwd()):
        p.error("Open shutdown from the selected checkout")
    if a.close_preview:
        dest = push_destination(root, stream, close=True)
        head = R.git(root, "rev-parse", "HEAD")
        if R.git(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
            plan = dict(head=head, base=None, volumes=[], docker=shutdown.compose_env(root, stream, key) is not None)
        else:
            plan = shutdown.volume_plan(root, stream, key, dest["remote"], head)
        primary = shutdown.primary_checkout(root)
        plan.update(primary=str(primary), linked=not root.samefile(primary) and (root/".git").is_file(),
                    scratch=os.path.lexists(root/"scratch"), helpers=[])
        # The desktop can have the former lead selected even when its login shell is all that remains.
        # Include that shell among the explicitly confirmed terminals and save without an agent.
        selected_shell = a.target and shutdown.empty_shell_ticket(hc("get", a.target), root, stream, key)
        target = None if selected_shell else a.target
        plan["other_terminals"] = shutdown.terminal_owners(root, stream, key, target, hc, finished=plan["helpers"])
        if selected_shell:
            if not any(h["ticket"] == selected_shell for h in plan["helpers"]):
                raise RuntimeError("The selected recovery shell changed. Check again.")
            plan["shell_target"] = a.target
        if plan["base"] and plan["linked"]:
            url = R.git(root, "remote", "get-url", "--push", dest["remote"])
            tip = shutdown.run(root, "git", "ls-remote", "--", url, dest["ref"]).split()
            plan["remote_branch"] = tip == [head, dest["ref"]]
            plan["stale_tracking"] = not tip and bool(shutdown.cached_stream_ref(root, dest["remote"], url, stream, head))
        print(json.dumps(plan))
        return
    if a.volume and (not a.close_stream or not re.fullmatch("[0-9a-f]{40,64}", a.volume_head or "")):
        p.error("Volume deletion requires a confirmed shutdown and the previewed commit")
    if a.status:
        job = R.read(flow / "new-chat.json", {})
        report = O.describe("checkpoint", job)
        if a.activity:
            tests = review.parents[2] / "tests" / key / stream / "state.json"
            try:
                token = job.get("token", "")
                saved_proof = R.read(flow / ("checkpoint-" + token + ".json"), {}) if re.fullmatch(r"[a-zA-Z0-9-]+", token) else {}
                checks = R.read(tests, {})
                workflow = R.read(flow / "state.json", {})
                now = time.time()
                report["activity"] = O.stream_activity(report, saved_proof, checks, workflow, now)
                if workflow:
                    report["activity_by_role"] = {
                        role: report["activity"] if role == workflow.get("role") else
                        O.stream_activity(report, saved_proof, checks, {}, now)
                        for role in ("studio", "work")
                    }
            except (OSError, ValueError) as exc:
                report["activity"] = {"error": "Could not read saved stream activity: " + str(exc)}
        print(json.dumps(report))
        return
    if a.close_stream and (a.handoff_profile or not a.confirm or a.retry):
        p.error("--close-stream requires --confirm and a separate shutdown request")
    if a.worker:
        return worker(a, ctx, flow)
    if not (a.close_stream and a.target is None) and not re.fullmatch("t[0-9a-z]+", a.target or ""):
        p.error("Select an exact local terminal ID")
    if a.retry:
        return retry_job(a, ctx, flow)
    if a.progress_token:
        if not a.stage:
            p.error("--progress-token requires --stage")
        return report_progress(a, ctx, flow)
    if a.checkpoint_ready:
        return receipt(a, ctx, flow)
    with R.lock(flow / "new-chat.lock"):
        with R.lock(flow / "launch.lock"), R.lock(review / "launch.lock"):
            guard(flow, review)
            if a.target and not a.close_stream:
                validate(hc("get", a.target), root, stream, key)
            if a.close_stream:
                shutdown.check_owners(root, stream, key, a.target, hc, a.helper)
                R.ensure_tests_idle(review)
            handoff = None
            if a.handoff_profile:
                import repo_herdr as H

                handoff = handoffs.prepare(
                    H.agent_api(),
                    root,
                    stream,
                    hc("get", a.target),
                    a.handoff_profile,
                    H.local_terminals(root),
                )
            destination = push_destination(root, stream, close=a.close_stream)
            if not a.confirm:
                print(
                    json.dumps(
                        dict(
                            ready=True,
                            message="Ask the current agent to save context, commit intended changes and push this stream branch; restart only after verification.",
                        )
                    )
                )
                return
            old = R.read(flow / "new-chat.json", {})
            if old.get("state") in ACTIVE:
                raise RuntimeError(
                    "A checkpoint request is already pending; inspect its progress before retrying"
                )
            job = dict(
                token=uuid.uuid4().hex[:16],
                target=a.target,
                destination=destination,
                handoff=handoff,
                close_stream=a.close_stream,
                helpers=a.helper, keep_scratch=a.keep_scratch, keep_docker=a.keep_docker,
                remove_checkout=a.remove_checkout, remove_branch=a.remove_branch,
                remove_remote=a.remove_remote, prune_tracking=a.prune_tracking, cleanup_head=a.cleanup_head,
                volume_head=a.volume_head,
                volumes=a.volume,
                stream=stream,
            )
            state(
                flow,
                job,
                "queued",
                "Workstream shutdown queued." if a.close_stream else "Checkpoint requested; current conversation will save context and push before restart.",
            )
        launch_worker(root, stream, job)
        print(
            json.dumps(
                dict(
                    ready=True,
                    state="queued",
                    token=job["token"],
                    terminal=a.target,
                    message=job["message"],
                )
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, sp.SubprocessError) as e:
        sys.exit("New conversation: " + str(e))
