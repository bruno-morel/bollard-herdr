#!/usr/bin/env python3
"""Local completion receipts. Never runs tests, agents, Docker or network commands."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import repo_demo_scope as demo
import repo_complexity as complexity

BIN = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), BIN / (name + ".py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


T = module("repo-tests")
R = T.R


def fail(text):
    raise RuntimeError(text)


# Older assessments appended this specific runner outcome to a declared note.
# Only a complete past-tense sentence with a matching controller log qualifies.
SAFARI_TIMEOUT = re.compile(
    r"(?:The )?(?:initial )?pre-fix smoke in run ([0-9a-f]{12}) "
    r"timed out without a Safari response\.(?=\s|$)", re.I)


def historical_timeout(root, linked, text):
    match = SAFARI_TIMEOUT.match(text)
    if match:
        prefix = f"scratch/tests/{match[1]}/{R.ios.CHECK}-"
        for path, expected in linked.items():
            if path.startswith(prefix):
                log = R.packet_builder.checked_bytes(R.safe(root, path), expected)
                if log.rstrip().endswith(b"iOS simulator check incomplete: Simulator Safari "
                                         b"produced no result. No verification recorded."):
                    return match[0]
    return None


def separate_history(root, stream, plan):
    """Older plans can explicitly move run notes without editing a staged plan.

    Consume complete declared notes only. Keep all unclassified text blocking.
    A historical observation never satisfies a current check.
    """
    history = plan.get("history", [])
    if not isinstance(history, list) or any(
        not isinstance(note, str) or len(note.strip()) < 8 for note in history
    ):
        fail("history must be a list of past validation observations")
    path = R.safe(root, f"docs/handoffs/{stream}/reviews/validation-history.json")
    if not path.exists():
        return plan
    if not path.is_file() or path.stat().st_size > 32000:
        fail("Invalid validation-history.json")
    data = R.read(path)
    if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("notes"), list)
            or not all(isinstance(note, str) for note in data["notes"])):
        fail("Expected validation-history.json version 1 and a list of exact notes")
    declared = sorted(set(data["notes"]), key=len, reverse=True)
    linked = None
    past, open_gaps = [], []
    for text in plan.get("limitations", []):
        while text:
            note = next((n for n in declared if text == n or (
                n.endswith((".", "!", "?")) and text.startswith(n) and text[len(n)].isspace()
            )), None)
            if note is None:
                open_gaps.append(text)
                break
            if linked is None:
                linked = R.packet_builder.linked_evidence(root, stream, R.git, R.safe)
            run = re.match(r"Run ([0-9a-f]{12})\b", note)
            if not run or not any(p.startswith(f"scratch/tests/{run[1]}/") for p in linked):
                fail("Historical notes require an exact Run ID with linked, verified logs")
            past.append(note)
            text = text[len(note):].lstrip()
            timeout = historical_timeout(root, linked, text)
            if timeout:
                past.append(timeout)
                text = text[len(timeout):].lstrip()
    return dict(plan, history=history + past, limitations=open_gaps) if past else plan


def assessment(root, stream):
    path = R.safe(root, "docs/handoffs/" + stream + "/validation-plan.json")
    if not path.is_file():
        fail(
            "Record risk and focused coverage first: work complete "
            + stream
            + " --init"
        )
    if path.stat().st_size > 32000:
        fail("validation-plan.json is too large")
    p = R.read(path)
    if not isinstance(p, dict) or p.get("version") != 1:
        fail("validation-plan.json needs version 1")
    if p.get("risk") not in ("low", "medium", "high"):
        fail("Choose low, medium or high risk")
    for field in ("scope", "rationale", "coverage"):
        value = p.get(field)
        if (
            not isinstance(value, str)
            or len(value.strip()) < 8
            or value.strip().lower().startswith(("todo", "tbd", "replace"))
        ):
            fail("Fill validation-plan.json " + field + " with an actual assessment")
    # Optional for existing streams: never force an in-flight assessment migration.
    # New templates opt in; these checks catch contradictory declarations, not
    # arbitrary program semantics. Evidence/review checks below remain mandatory.
    if "change_type" in p:
        change = p["change_type"]
        if change not in ("visual", "behavioral", "mixed", "documentation"):
            fail("Choose change_type visual, behavioral, mixed or documentation")
        behaviors = p.get("behavior_changes")
        if not isinstance(behaviors, list) or any(
            not isinstance(x, str) or len(x.strip()) < 8 for x in behaviors
        ):
            fail("behavior_changes must list concrete changed interactions/contracts (or be empty)")
        if change in ("visual", "documentation") and (behaviors or p["risk"] != "low"):
            fail("Visual/documentation-only assessment requires low risk and no behavior_changes; reassess as behavioral or mixed")
        if change in ("behavioral", "mixed") and (not behaviors or p["risk"] == "low"):
            fail("Behavioral/mixed changes need behavior_changes and at least medium risk, with affected behavioral tests")
        if p.get("validation_scope") not in ("focused", "broad"):
            fail("Choose validation_scope focused or broad")
        reason = p.get("broad_reason", "")
        if p["validation_scope"] == "broad" and (
            not isinstance(reason, str) or len(reason.strip()) < 20
            or reason.strip().lower().startswith(("todo", "tbd", "replace"))
        ):
            fail("Broad validation needs broad_reason explaining impact, mandatory checks or release scope")
    ids = p.get("checks")
    if (
        not isinstance(ids, list)
        or not ids
        or any(not isinstance(x, str) or not x for x in ids)
        or len(set(ids)) != len(ids)
    ):
        fail("List the selected check IDs in validation-plan.json checks")
    limitations = p.get("limitations", [])
    if not isinstance(limitations, list) or any(
        not isinstance(x, str) or len(x.strip()) < 8 for x in limitations
    ):
        fail("limitations must be a list of concrete gaps/reasons")
    deferred = p.get("review_deferred_reason", "")
    if not isinstance(deferred, str) or (deferred and len(deferred.strip()) < 20):
        fail("Explain deferred review in at least 20 characters")
    controls = p.get("risk_controls", "")
    if p["risk"] == "high" and (
        not isinstance(controls, str) or len(controls.strip()) < 20
    ):
        fail(
            "High risk requires risk_controls: affected regression scope and recovery/rollback considerations"
        )
    return separate_history(root, stream, p)


def validate_selection(plan, declared):
    if plan.get("change_type") in ("visual", "behavioral", "mixed") and not any(
        declared.get(ident, {}).get("kind") in ("unit", "integration", "e2e")
        for ident in plan["checks"]
    ):
        fail("Selected checks need a component/behavioral test; static checks alone do not validate this change")


def validate_evidence(
    root, plan, state, config, rows, expected_state, *, complete_run=True
):
    if state.get("state") != expected_state:
        fail(
            "Evidence is "
            + str(state.get("state"))
            + "; passing, current results are required"
        )
    declared = {x["id"]: x for x in config["checks"]}
    validate_selection(plan, declared)
    if not isinstance(rows, list) or any(
        not isinstance(x, dict) or not isinstance(x.get("id"), str) for x in rows
    ):
        fail("Invalid recorded check results; rerun the configured checks")
    result_ids = {x["id"] for x in rows}
    # A review may rerun a check up to three times. Each attempt must retain
    # its own passing log; never silently overwrite the earlier evidence.
    if expected_state not in ("verified", demo.VERIFIED) and len(result_ids) != len(rows):
        fail("Duplicate evidence IDs")
    logs = [x.get("log") for x in rows]
    if any(not isinstance(log, str) for log in logs) or len(set(logs)) != len(logs):
        fail("Each check attempt needs a distinct evidence log")
    if complete_run and result_ids != set(declared):
        fail("Recorded run is missing configured checks or contains unknown checks")
    for ident in plan["checks"]:
        if ident not in result_ids or ident not in declared:
            fail("No recorded result for selected check " + ident)
    for row in rows:
        command = declared.get(row["id"])
        if (
            not command or row.get("runner_error")
            or ("kind" in row and row["kind"] != command.get("kind"))
            or type(row.get("exit_code")) is not int
            or row["exit_code"] != 0
            or row.get("argv") != command["argv"]
        ):
            fail("Check did not pass as configured: " + row["id"])
        log = R.safe(root, row["log"])
        if not log.is_file() or hashlib.sha256(log.read_bytes()).hexdigest() != row.get(
            "sha256"
        ):
            fail("Missing or changed evidence log: " + row["id"])


def coverage(root, stream, plan, review_config):
    """Route each selected ID by its definition, never by its label alone."""
    reviewed = {x["id"]: x for x in review_config["checks"]}
    standalone, _ = T.config(root, stream)
    local = {x["id"]: x for x in standalone["checks"]}
    selected = {}
    supplemental = []
    for ident in plan["checks"]:
        check = local.get(ident, reviewed.get(ident))
        if not check:
            fail("No test or review command declared for selected check " + ident)
        selected[ident] = check
        if ident not in reviewed or R.E.command(check) != R.E.command(reviewed[ident]):
            supplemental.append(ident)
    validate_selection(plan, selected)
    return standalone, supplemental


def refresh_request(ctx, plan, standalone, state, extra, target):
    """Describe one finite collection. Never repair or rewrite an old log."""
    root, stream, runtime, _, _, _ = ctx
    if state["state"] not in ("not-run", "stale", "passed"):
        return None
    rows = state.get("results", [])
    checks = standalone["checks"]
    fp = T.fingerprint(root, stream, standalone)
    cache = R.review_receipts(runtime, root, stream, fp, False, None, target=target)
    # Retain only the digest, not a second copy of every log in the suite.
    reusable = {}
    for check in checks:
        candidate = cache.candidate(check)
        if candidate:
            reusable[check["id"]] = candidate[0]["sha256"]
    if state["state"] == "passed" and all(R.safe(root, row.get("log")).exists() for row in rows):
        # A green suite alone cannot vouch for fresh-only or expired checks.
        validate_evidence(root, {"checks": extra}, state, standalone, rows, "passed")
        if all(reusable.get(row["id"]) == row["sha256"] for row in rows if row["id"] in extra):
            return None
    previous = T.standalone_record(runtime)
    if previous and previous.get("state") != "passed":
        fail(f"Previous standalone run was {previous.get('state')}. Inspect work tests status {stream} before retrying.")
    for row in previous.get("results", []):
        if (not R.E.reusable(row) or not str(row.get("log")).startswith("scratch/tests/")
                or not row["log"].endswith(".log")):
            fail("Invalid previous standalone evidence. Inspect work tests status " + stream)
        log = R.safe(root, row["log"])
        if log.exists():
            try:
                R.packet_builder.checked_bytes(log, row.get("sha256"))
            except RuntimeError:
                fail("Changed evidence log: " + str(row.get("id")) + ". Inspect work tests status " + stream)
    unselected = [x["id"] for x in checks if x["id"] not in plan["checks"] and x["id"] != R.ios.CHECK]
    if unselected:
        fail("Standalone suite includes unselected checks: " + ", ".join(unselected)
             + f". Inspect work tests status {stream} before running the suite explicitly.")
    return dict(inputs=fp, previous=R.E.digest(previous),
                run=[x["id"] for x in checks if x["id"] not in reusable],
                budget=sum(x.get("timeout", 120) for x in checks))


def review_plan(ctx, config, plan=None, target=None, *, allow_refresh=False):
    """Check release-only requirements before spending a review call."""
    root, stream, _, _, _, _ = ctx
    if plan is None:
        if not R.safe(root, f"docs/handoffs/{stream}/validation-plan.json").exists():
            if target == demo.DEMO:
                fail("A protected demo review requires a validation plan")
            return {}
        plan = assessment(root, stream)
    standalone, extra = coverage(root, stream, plan, config)
    result = dict(risk=plan["risk"], scope=plan["scope"], limitations=plan.get("limitations", []),
                  review_checks=[x["id"] for x in config["checks"]], standalone_checks=extra)
    if plan.get("history"):
        result["history"] = plan["history"]
    result.update(demo.scope(R, ctx, config, plan, target))
    if extra:
        state = T.recorded_run(ctx)
        rows = state.get("results", [])
        # Only an explicit review or its preview can schedule this. A status
        # check, completion or verdict recheck must require the actual logs.
        if allow_refresh:
            request = refresh_request(ctx, plan, standalone, state, extra, result.get("target"))
            if request:
                return dict(result, refresh=request)
        try:
            if not (state.get("fingerprint") or {}).get("digest"):
                fail("Missing test fingerprint")
            validate_evidence(root, {"checks": extra}, state, standalone, rows, "passed")
            if any(not row["log"].startswith("scratch/tests/") or not row["log"].endswith(".log")
                   for row in rows if row["id"] in extra):
                fail("Release evidence must be a test runner log in scratch/tests/")
        except RuntimeError as e:
            fail(f"Release checks {', '.join(extra)} need current standalone evidence. "
                 f"{e}. Inspect work tests status {stream} before review.")
        # Bind the actual logs as well as the inputs. Never treat a different
        # invocation under the same ID as an independent pass.
        result.update(tests=state["fingerprint"]["digest"],
                      commands=[x for x in standalone["checks"] if x["id"] in extra],
                      logs={row["log"]: row["sha256"] for row in rows if row["id"] in extra})
    return result


def local_assets(ctx):
    """Narrow local completion for assets with all required local checks.

    Never satisfy a release target, previous failure or independent review here.
    """
    root, stream, runtime, review, _, _ = ctx
    current = R.read(runtime / "state.json", {})
    if not current.get("editing") or not current.get("impact", {}).get("assets") or current.get("level") != "quick":
        return None
    if R.read(review / "state.json", {}):
        return None
    prior = T.standalone_record(runtime)
    if prior and prior.get("state") != "passed":
        fail("Previous standalone tests still need attention. Inspect Tests before completion.")
    plan = {}
    if R.safe(root, f"docs/handoffs/{stream}/validation-plan.json").exists():
        plan = assessment(root, stream)
        if (plan.get("validation_scope") != "focused" or plan["risk"] != "low"
                or plan.get("limitations") or plan.get("review_deferred_reason")):
            return None
    run = T.recorded_run(ctx, latest=True)
    config, _ = T.config_for_state(ctx, run)
    ids = ["bollard-assets", *plan.get("checks", [])]
    if not plan and run.get("config_path") != "built-in":
        return None
    if run["fingerprint"].get("development_inputs"):
        return None
    validate_evidence(root, dict(plan, checks=ids), run, config, run["results"], "passed")
    return dict(state="completed", risk="low", scope="Asset-only local validation",
                coverage="Git diff and changed asset checks", checks=ids, limitations=[],
                independent_review=False, evidence_source="assets", standalone_checks=ids,
                fingerprint=dict(R.fingerprint(root, stream, config), tests=run["fingerprint"]["digest"]),
                at=R.now(), message="Asset checks passed locally. No production approval, push or merge.")


def evaluate(ctx, require_review=False, target=None):
    root, stream, runtime, review, packet, key = ctx
    require_review = require_review or target is not None
    if not require_review:
        assets = local_assets(ctx)
        if assets:
            return assets
    plan = assessment(root, stream)
    reviewed = R.snapshot_status(root, stream, review)
    restricted = reviewed["state"] == demo.VERIFIED
    if restricted and target != demo.DEMO:
        fail("This review covers only the protected TenGays demo. Production still needs full verification.")
    if target == demo.DEMO and not restricted:
        fail("Independent protected demo verification is required")
    if reviewed["state"] == "verified" or restricted:
        c = R.load_config(root, stream)
        details = review_plan(ctx, c, plan, target=reviewed.get("review_plan", {}).get("target"))
        if restricted != (details.get("target") == demo.DEMO):
            fail("Review target mismatch")
        if "review_plan" in reviewed and details != reviewed["review_plan"]:
            fail("Release evidence has changed since independent review")
        validate_evidence(root, {"checks": details["review_checks"]}, reviewed,
                          c, reviewed.get("checks", []), reviewed["state"])
        evidence = reviewed
        source = "review"
        if details["standalone_checks"]:
            if set(details["logs"]).intersection(row["log"] for row in reviewed["checks"]):
                fail("Distinct release and review commands require distinct logs")
            if "review_plan" not in reviewed:
                fail("This verdict predates the combined release evidence. Review the complete plan.")
            evidence = dict(reviewed, fingerprint=dict(reviewed["fingerprint"], release=R.E.digest(details)))
    else:
        if require_review:
            fail(
                "Independent review must verify this version before the workflow accepts completion"
            )
        if reviewed.get("previous_state", reviewed["state"]) in (
            "changes-required", "incomplete", "preflight", "reviewing", demo.VERIFIED,
        ):
            fail("Resolve the outstanding/active review before accepting completion: "
                 + reviewed["state"] + ". " + (reviewed.get("reason") or
                    (reviewed.get("result") or {}).get("summary", ""))[:500])
        evidence = T.recorded_run(ctx)
        impact = complexity.inspect(R, root, stream)
        floor = impact.get("risk")
        if floor and complexity.RANK[floor] > complexity.RANK[plan["risk"]]:
            fail(f"Git change map requires {floor} risk for {impact['reason']}. Update the plan and obtain independent review.")
        c, _ = T.config(root, stream)
        validate_evidence(
            root, plan, evidence, c, evidence.get("results", []), "passed"
        )
        source = "tests"
        if plan["risk"] != "low" and not plan.get("review_deferred_reason"):
            fail(
                "Medium/high risk needs current independent review, or an explicit review_deferred_reason for completion with limitations; no Claude call was made"
            )
    if restricted:
        if details["limitations"] or plan.get("review_deferred_reason"):
            fail("Unaccepted limitations remain in the protected demo plan")
        return dict(state="completed-demo", target=demo.DEMO, risk=plan["risk"],
                    scope=details["scope"], coverage=plan["coverage"], checks=plan["checks"],
                    limitations=details["accepted_device_limits"], evidence_source="review",
                    independent_review=True, standalone_checks=details["standalone_checks"],
                    fingerprint=dict(evidence["fingerprint"], release=R.E.digest(details)),
                    at=R.now(), message="Protected TenGays demo only. Physical checks remain open. No production approval.")
    limitations = list(plan.get("limitations", []))
    if source != "review" and plan.get("review_deferred_reason"):
        limitations.append(plan["review_deferred_reason"])
    if require_review and limitations:
        fail("Workflow verification requires resolving the declared limitations")
    return dict(
        state="completed-with-limitations" if limitations else "completed",
        risk=plan["risk"],
        scope=plan["scope"],
        coverage=plan["coverage"],
        checks=plan["checks"],
        limitations=limitations,
        evidence_source=source,
        independent_review=source == "review",
        standalone_checks=details["standalone_checks"] if source == "review" else plan["checks"],
        # A local test pass may survive a handoff edit. The completion receipt
        # must still cover the exact scope, plan and Git version accepted here.
        fingerprint=(evidence["fingerprint"] if source == "review" else
                     dict(R.fingerprint(root, stream, c), tests=evidence["fingerprint"]["digest"],
                          **({"history": R.E.digest(plan["history"])} if plan.get("history") else {}))),
        at=R.now(),
        message="Local completion only; no merge, push, release approval or claim of full feature correctness.",
    )


def snapshot(ctx, record=False, target=None):
    root, stream, runtime, review, packet, key = ctx
    out = dict(
        state="blocked",
        risk="unassessed",
        scope="",
        coverage="",
        checks=[],
        missing=[],
        limitations=[],
        independent_review=False,
    )
    try:
        plan = assessment(root, stream)
        out.update({k: plan.get(k, "") for k in ("risk", "scope", "coverage")})
        out["limitations"] = plan.get("limitations", [])
        out["history"] = plan.get("history", [])
        if target == demo.DEMO:
            out.update(demo.scope(R, ctx, R.load_config(root, stream), plan, target))
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        plan = None
        out["missing"].append(str(e))
    try:
        reviewed = R.snapshot_status(root, stream, review)
        out["review_state"] = reviewed["state"]
        if reviewed["state"] in ("verified", demo.VERIFIED, "incomplete", "changes-required") and reviewed.get("result"):
            out["review_coverage"] = R.criterion_coverage(reviewed.get("config", {}), reviewed["result"])
        extra = []
        if reviewed["state"] in ("verified", demo.VERIFIED):
            evidence = reviewed
            c = R.load_config(root, stream)
            rows = evidence.get("checks", [])
            passed_state = reviewed["state"]
            if plan:
                standalone, extra = coverage(root, stream, plan, c)
                if extra:
                    local = T.recorded_run(ctx)
        else:
            evidence = T.recorded_run(ctx)
            c, _ = T.config(root, stream)
            rows = evidence.get("results", [])
            passed_state = "passed"
        selected = list(plan["checks"]) if plan else [x["id"] for x in c["checks"]]
        if any(x["id"] == R.ios.CHECK for x in c["checks"]) and R.ios.CHECK not in selected:
            selected.append(R.ios.CHECK)
        # A partial suite is never approval. For the display only, establish
        # per-command freshness independently of a sibling's status.
        local_state = local if extra else evidence
        current_inputs = {}
        if ((extra or passed_state == "passed") and local_state.get("state") in
                ("incomplete", "failed", "stale", "running", "queued")):
            current_inputs = T.fingerprint(root, stream, standalone if extra else c)["inputs"]
        for ident in selected:
            item = dict(
                id=ident,
                status="passed",
                detail="Recorded command passed; current source and log verified",
            )
            try:
                use_local = ident in extra
                display_state = dict(local if use_local else evidence)
                display_rows = local.get("results", []) if use_local else rows
                expected = "passed" if use_local else passed_state
                item["source"] = "tests" if expected == "passed" else "review"
                if (expected == "passed" and ident in current_inputs
                        and (display_state.get("fingerprint") or {}).get("inputs", {}).get(ident)
                        == current_inputs[ident]):
                    display_state["state"] = expected
                validate_evidence(
                    root,
                    {"checks": [ident]},
                    display_state,
                    standalone if use_local else c,
                    [x for x in display_rows if x.get("id") == ident],
                    expected,
                    complete_run=False,
                )
            except (RuntimeError, OSError, ValueError, KeyError) as e:
                item.update(status="missing", detail=str(e))
            out["checks"].append(item)
        out["evidence_state"] = evidence.get("state", "not-run")
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        out["missing"].append(str(e))
    try:
        result = evaluate(ctx, target=target)
        if result.get("evidence_source") == "assets":
            out.update(missing=[], evidence_state="passed",
                       checks=[dict(id=i, status="passed", source="tests",
                                    detail="Local asset checks passed") for i in result["checks"]])
        out.update({k: v for k, v in result.items() if k != "checks"})
        if record:
            if evaluate(ctx, target=target)["fingerprint"] != result["fingerprint"]:
                fail("Files changed while checking completion")
            R.write(runtime / receipt_name(target), result)
        receipt = R.read(runtime / receipt_name(target), {})
        out["recorded_at"] = (
            receipt.get("at")
            if receipt.get("fingerprint") == result["fingerprint"]
            else None
        )
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        out["state"] = "blocked"
        out["missing"].append(str(e))
    out["missing"] = list(dict.fromkeys(out["missing"]))
    out["checked_at"] = R.now()
    out["message"] = (
        "Existing evidence only. No tests, agents or Claude calls were started."
    )
    return out


def receipt_name(target):
    return "completion-demo.json" if target == demo.DEMO else "completion.json"


def main():
    p = argparse.ArgumentParser(prog="work complete", description=__doc__)
    p.add_argument("stream", nargs="?")
    p.add_argument("--init", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--target", choices=("production", demo.DEMO), help="Only the explicit demo target accepts a demo-only verdict")
    p.add_argument(
        "--status",
        action="store_true",
        help="Read-only structured status including missing evidence",
    )
    p.add_argument(
        "--record",
        action="store_true",
        help="With --status, record completion only if the gate passes",
    )
    a = p.parse_args()
    ctx = T.context(a.stream)
    root, stream, runtime, review, packet, key = ctx
    if a.init:
        path = R.safe(root, "docs/handoffs/" + stream + "/validation-plan.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        template = dict(
            version=1,
            risk="low",
            change_type="unassessed",
            behavior_changes=[],
            validation_scope="focused",
            broad_reason="",
            scope="TODO describe this change only",
            rationale="TODO explain behavior, blast radius and reversibility",
            coverage="TODO explain why these focused checks cover the change; identify deliberate omissions",
            checks=[],
            limitations=[],
            history=[],
            review_deferred_reason="",
        )
        try:
            with path.open("x") as f:
                json.dump(template, f, indent=2)
                f.write("\n")
        except FileExistsError:
            pass
        print(
            "Assessment preserved/created: "
            + str(path)
            + "\nFill it BEFORE running checks. Use project test commands through work tests; completion never starts tests or Claude."
        )
        return
    if a.status:
        print(json.dumps(snapshot(ctx, record=a.record, target=a.target)))
        return
    if a.record:
        p.error("--record requires --status")
    result = evaluate(ctx, target=a.target)
    # Recheck immediately before writing a runtime-only receipt.
    if result["fingerprint"] != evaluate(ctx, target=a.target)["fingerprint"]:
        fail("Files changed while checking completion")
    R.write(runtime / receipt_name(a.target), result)
    print(
        json.dumps(result)
        if a.json
        else result["state"]
        + " ("
        + result["risk"]
        + "): "
        + result["scope"]
        + "\n"
        + result["message"]
        + (
            "\nLimitations: " + "; ".join(result["limitations"])
            if result["limitations"]
            else ""
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError) as e:
        sys.exit("work complete: " + str(e))
