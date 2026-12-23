"""Shared operation state for the CLI, desktop and TUI.

No process launches or Git mutations belong here. Existing controllers own those
operations and their locks. Status is a read-only projection of existing records;
old records remain valid and need no migration.
"""

from datetime import datetime
import time

CHECKPOINT_STAGES = (
    "queued",
    "saving",
    "committing",
    "pushing",
    "verifying",
    "restarting",
    "started",
)
CHECKPOINT_LABELS = dict(
    zip(
        CHECKPOINT_STAGES,
        (
            "Queued",
            "Saving context",
            "Committing changes",
            "Pushing branch",
            "Verifying checkpoint",
            "Restarting conversation",
            "Fresh conversation requested",
        ),
    )
)
WORKFLOW_ACTIVE = ("queued", "preparing", "implementing", "fixing", "reviewing")
CHECKPOINT_ACTIVE = ("queued", "saving", "verifying", "restarting", "closing")
SUCCESS = ("ready", "verified", "started", "closed")
CHECKPOINT_LABELS.update(closing="Cleaning up", closed="Workstream closed")


def timestamp(value, default=0):
    """Accept timestamps written by both existing controllers."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return default


def transition(job, state, message, *, now=None):
    """Update one in-memory record. Its controller persists it under its lock."""
    now = time.time() if now is None else now
    previous = job.get("stage", job.get("state", "queued"))
    if state == "needs-you":
        job["failed_stage"] = previous
    else:
        job["stage"] = state
        job.pop("failed_stage", None)
    if job.get("state") != state:
        job.setdefault("history", []).append(
            {"stage": state, "at": now, "message": message}
        )
    job.setdefault("started_at", timestamp(job.get("updated"), now))
    job.update(state=state, message=message, updated=now, heartbeat=now)
    return job


def retry_allowed(kind, job):
    """Display eligibility only. Controllers still revalidate locks and evidence."""
    return bool(
        not job.get("close_stream")
        and not job.get("handoff_dispatched")
        and job.get("token")
        and job.get("state") == "needs-you"
        and (kind == "checkpoint" or job.get("action") == "open")
    )


def require_retry(kind, job, token, *, target=None):
    if job.get("token") != token or (
        target is not None and job.get("target") != target
    ):
        raise RuntimeError("Operation changed; refresh before retrying")
    if not retry_allowed(kind, job):
        raise RuntimeError(
            "Only a failed operation can be retried; inspect the current operation"
        )


def describe(kind, job, *, now=None):
    """Return status plus a common display contract. Never writes runtime state."""
    if not job:
        return {}
    now = time.time() if now is None else now
    out = dict(job)
    active_states = CHECKPOINT_ACTIVE if kind == "checkpoint" else WORKFLOW_ACTIVE
    active = job.get("state") in active_states
    stalled = (
        kind == "checkpoint" and active and now - timestamp(job.get("heartbeat")) > (600 if job.get("state") == "closing" else 90)
    )
    if stalled:
        out.update(
            state="needs-you",
            message="Checkpoint controller stopped responding. Inspect the conversation before retrying; no restart confirmed.",
        )
    failed = out.get("state") == "needs-you"
    stage = out.get("failed_stage") if failed else out.get("stage")
    stage = stage or job.get("stage") or job.get("state", "queued")
    end = now if active else timestamp(job.get("heartbeat", job.get("updated")), now)
    elapsed = max(
        0, int(end - timestamp(job.get("started_at", job.get("updated")), end))
    )
    stages = (
        CHECKPOINT_STAGES
        if kind == "checkpoint"
        else ("queued", "preparing", "ready") if job.get("action") == "open" else ()
    )
    if job.get("close_stream"):
        stages = (*CHECKPOINT_STAGES[:-2], "closing", "closed")
    labels = CHECKPOINT_LABELS
    handoff = job.get("handoff")
    if kind == "checkpoint" and handoff and handoff.get("id"):
        destination = handoff["id"]
        if destination in ("work", "studio"):
            destination = destination.title()
        opening = "Opening " + destination
        if handoff.get("base") == "work" and handoff.get("source_base") == "studio":
            opening += " · Docker setup"
        confirmed = (job.get("destination_terminal") and job.get("destination_terminal") != job.get("target"))
        finish = destination + (" opened" if confirmed else " requested")
        labels = dict(labels, restarting=opening, started=finish)
        if out.get("state") == "started" and confirmed:
            out["message"] = f"Checkpoint verified. {destination} opened in the same stream."
        elif out.get("state") == "restarting" and job.get("handoff_dispatched"):
            seconds = max(0, int(now - timestamp(job.get("updated"), now)))
            out["message"] = f"{opening} · {seconds // 60}m {seconds % 60}s. The view will switch when the terminal is ready."
        elif stalled and job.get("handoff_dispatched"):
            out["message"] = f"Lost contact with the handoff controller. Check {destination} before opening another conversation."
    index = stages.index(stage) if stage in stages else -1
    steps = []
    for i, name in enumerate(stages):
        # These describe reported progress, not independent test/backup evidence.
        status = (
            "failed"
            if failed and i == index
            else (
                "done"
                if i < index or (i == index and out.get("state") in SUCCESS)
                else "active" if i == index else "pending"
            )
        )
        steps.append(
            {
                "stage": name,
                "label": labels.get(name, name.title()),
                "status": status,
            }
        )
    out["elapsed_seconds"] = elapsed
    out["operation"] = {
        "version": 1,
        "kind": kind,
        "stage": stage,
        "label": labels.get(stage, stage.replace("-", " ").title()),
        "active": active and not stalled,
        "stalled": stalled,
        "failed": failed,
        "success": out.get("state") in SUCCESS,
        "can_retry": not stalled and retry_allowed(kind, job),
        "event_id": ":".join(
            str(x)
            for x in (
                kind,
                job.get("token", ""),
                job.get("attempt", 1),
                out.get("state"),
            )
        ),
        "notification": (
            "warning" if failed else "success" if out.get("state") in SUCCESS else None
        ),
        "steps": steps,
    }
    return out


def tests_activity(run, now):
    state = run.get("state")
    if not state or state == "not-run":
        return {}
    results = run.get("results") or []
    checks = (run.get("config") or {}).get("checks") or []
    finished = [r for r in results if r.get("exit_code") not in (None, -1)]
    failed = sum(r["exit_code"] != 0 for r in finished)
    last = ""
    if finished:
        result = finished[-1]
        outcome = "passed" if result["exit_code"] == 0 else "failed"
        last = f"Check {result['id']} {outcome}"
        if checks:
            last += f" · {len(finished)}/{len(checks)} checks finished"
        if failed:
            last += f" · {failed} failed"
    active = state in ("queued", "preparing", "running")
    stamp = timestamp(run.get("heartbeat") or run.get("finished"))
    current = {"preparing": "Choosing checks", "queued": "Tests queued", "running": "Running checks"}.get(state, "")
    if state == "running" and run.get("current"):
        current = "Running " + run["current"]
    elif state == "running" and run.get("queue"):
        current = run.get("message") or "Tests queued"
    action = ""
    if active and now - stamp > 90:
        current, action = "Test status unavailable", "Inspect the test runner in Tests."
    if not active:
        # A saved result is historical. Only the Tests pane checks source freshness.
        last = "Last test run · " + state + (" · " + last if last else "")
    return dict(current=current, last=last, action=action, stamp=stamp)


def stream_activity(checkpoint, receipt, tests, workflow, now):
    candidates = []
    if tests:
        candidates.append(tests_activity(tests, now))
    op = checkpoint.get("operation") or {}
    if op:
        title = "Shutdown" if checkpoint.get("close_stream") else "Checkpoint"
        current = title + " · " + op["label"] if op["active"] or op["failed"] else ""
        if checkpoint.get("handoff") and op["active"] and op["stage"] == "restarting":
            current = op["label"]
        last = ""
        if receipt.get("head") and receipt.get("token") == checkpoint.get("token"):
            last = "Checkpoint verified · " + receipt["head"][:8]
        if op["success"]:
            last = checkpoint.get("message") or op["label"]
        action = ""
        if op["failed"]:
            action = checkpoint.get("message") or "Inspect the checkpoint."
            if op.get("can_retry"):
                action += " Retry the unfinished step in Checkpoint."
        candidates.append(dict(current=current, last=last, action=action,
                               stamp=timestamp(checkpoint.get("updated"))))
    state = workflow.get("state")
    if state in ("queued", "preparing", "implementing", "fixing", "reviewing", "needs-you"):
        candidates.append(dict(current="Workflow · " + state, last="",
                               action=(workflow.get("message") or "Open workflow details.") if state == "needs-you" else "",
                               stamp=timestamp(workflow.get("updated"))))
    candidates = sorted(filter(None, candidates), key=lambda item: item["stamp"], reverse=True)
    # Report the current job and any outstanding action independently. A new test
    # can be running while a checkpoint still needs a decision.
    return {key: next((item[key] for item in candidates if item[key]), "")
            for key in ("current", "last", "action")}
