"""Select finite local feedback without changing independent review or release inputs."""
import os
from pathlib import Path

from repo_checks import validate_commands
import repo_evidence as evidence
import repo_complexity as complexity

LEVELS = ("auto", "quick", "feature", "release")


def _selection(plan, level, local, review, simulator):
    """An explicit tier may name an existing review command. Never invent argv."""
    dev = plan.get("development", {})
    if not isinstance(dev, dict) or set(dev) - {"quick", "feature", "inputs"}:
        raise RuntimeError("development accepts quick, feature and inputs")
    selected = set(plan["checks"])
    available = {x["id"]: x for x in local}
    for check in review:
        ident = check["id"]
        if ident in available and evidence.command(available[ident]) != evidence.command(check):
            raise RuntimeError("Conflicting development check definitions for " + ident)
        available.setdefault(ident, check)
    for name in ("quick", "feature"):
        ids = dev.get(name, [])
        if (not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids) or (name in dev and not ids)):
            raise RuntimeError("Declare a nonempty list of distinct check IDs for " + name)
        for ident in ids:
            if ident not in selected or ident not in available or ident == simulator:
                raise RuntimeError("Unknown or unselected development check: " + ident)
            if not available[ident].get("reuse", True):
                raise RuntimeError("Fresh-only check belongs in Release: " + ident)
    if "quick" in dev and "feature" in dev and not set(dev["quick"]) <= set(dev["feature"]):
        raise RuntimeError("Feature must include the Quick checks")
    if level in dev:
        chosen = [available[i] for i in dev[level]]
    else:
        chosen = [x for x in local if x["id"] in selected and x["id"] != simulator
                  and x.get("reuse", True)]
        if level == "quick":
            # Use the first declared component and browser smoke. Never guess
            # dependencies from words in a command, file extension or stream name.
            smoke = [next((x for x in chosen if x["kind"] == k), None) for k in ("unit", "e2e")]
            keep = [x for x in smoke if x] or chosen[:1]
            chosen = [x for x in chosen if x in keep]
        elif "quick" in dev:
            chosen += [available[i] for i in dev["quick"] if available[i] not in chosen]
    if not chosen:
        raise RuntimeError("No repeatable local checks selected for " + level)
    validate_commands(chosen)
    if plan.get("change_type") != "documentation" and all(x["kind"] == "static" for x in chosen):
        raise RuntimeError("Development needs at least one component or behavior check")
    inputs = dev.get("inputs", {})
    if not isinstance(inputs, dict):
        raise RuntimeError("development.inputs must map check IDs to repository paths")
    for ident, paths in inputs.items():
        if (ident not in selected or ident not in available or not isinstance(paths, list) or not paths
                or any(not isinstance(p, str) or not p or "\0" in p or p.startswith("/")
                       or any(s in ("", ".", "..", ".git") for s in p.split("/"))
                       or any(x in p for x in "*?\\") for p in paths)):
            raise RuntimeError("Invalid development input paths for " + ident)
    return chosen, inputs


def _development(api, root, stream, config, plan, level):
    dev = plan.get("development", {})
    other = []
    if isinstance(dev, dict):
        ids = {x["id"] for x in config["checks"]}
        required = [dev.get(k, []) for k in ("quick", "feature", "inputs")]
        if any(i not in ids for group in required if isinstance(group, (list, dict))
               for i in group if isinstance(i, str)) and api.config_path(root, stream).is_file():
            other = api.load_config(root, stream)["checks"]
    return _selection(plan, level, config["checks"], other, api.ios.CHECK)


def select(api, ctx, config, requested="auto", priority=None, fresh=False):
    """Choose the scope before queue admission. Legacy and ambiguous plans stay full."""
    root, stream, _, review, _, _ = ctx
    impact = complexity.inspect(api, root, stream)
    parents = api.git(root, "rev-list", "--parents", "-1", "HEAD").split()
    # A new stream often forks directly from a merge on main. Uncommitted
    # edits on top of that base are not a merge performed in this stream.
    inherited = impact.get("risk") and impact.get("base") == parents[0]
    merge = len(parents) > 2 and not inherited
    priority = priority or ("post-merge" if merge else "normal")
    info = dict(priority=priority, level="release", reason="Full standalone suite", limitations=[], impact=impact)
    plan = {}
    try:
        gate, _ = api.completion_gate(stream, review, root)
        plan = gate.assessment(root, stream, ctx[2])
        info["limitations"] = plan.get("limitations", [])
    except (OSError, RuntimeError, ValueError) as exc:
        info["assessment_error"] = str(exc)
    risk = max(plan.get("risk", "low"), impact.get("risk") or "low", key=complexity.RANK.get)
    info["risk"] = risk if plan or impact.get("risk") else None
    info["review"] = complexity.REVIEW.get(info["risk"], "Assess the diff before completion")
    forced = fresh or merge or priority != "normal" or requested == "release"
    if forced:
        if requested in ("quick", "feature"):
            raise RuntimeError("Fresh, release-priority and post-merge runs require the full suite. Use --level release.")
        info["reason"] = "Full suite for a fresh, release or post-merge request"
        return config, info
    if impact.get("unknown") or risk == "high":
        if requested in ("quick", "feature"):
            raise RuntimeError("Editing subsets need a known low or medium risk diff. Use --level release for all checks.")
        info["reason"] = "Full suite for high risk or unknown base. " + impact["reason"]
        return config, info
    level = requested
    staged = bool(plan.get("deployment_checks"))
    if staged and level in ("auto", "feature"):
        # Defer only explicitly identified, fresh-only standalone commands.
        # Keep even the simulator and other fresh checks in this broad pass.
        gate.coverage(root, stream, plan, api.load_config(root, stream))
        chosen = [dict(c, parallel_group=None) for c in config["checks"]
                  if c["id"] not in plan["deployment_checks"]]
        if not chosen:
            raise RuntimeError("No standalone feature checks. Use work review --preflight.")
        info.update(level="feature", reason="Deployment checks deferred to explicit release validation")
        return dict(config, checks=chosen, _editing_scope=dict(
            level="feature", inputs={}, policy=evidence.digest(api.read(
                api.safe(root, f"docs/handoffs/{stream}/validation-plan.json"))),
            base=impact.get("base"), production_age=True)), info
    if level == "auto":
        if plan.get("validation_scope") == "broad":
            info["reason"] = plan["broad_reason"]
            return config, info
        level = complexity.LEVEL[risk]
    missing = not api.safe(root, f"docs/handoffs/{stream}/validation-plan.json").exists()
    if level == "quick" and impact.get("assets") and risk == "low" and (plan or missing):
        basic = complexity.asset_check(impact["base"])
        info.update(level="quick", reason="Asset-only diff. Run local file and Git checks.")
        if missing:
            info.pop("assessment_error", None)
        checks = [basic]
        dev = plan.get("development", {})
        if not isinstance(dev, dict):
            raise RuntimeError("Invalid development check selection")
        if "quick" in dev:
            checks.extend(_development(api, root, stream, config, plan, "quick")[0])
        elif plan and plan.get("validation_scope") == "focused":
            # Preserve mandatory selected checks for scoped local completion.
            checks.extend(c for c in config["checks"] if c["id"] in plan["checks"]
                          and c.get("reuse", True) and c["id"] != api.ios.CHECK)
        if len(checks) > 1:
            checks = [dict(c, parallel_group=None) for c in checks]
            try:
                validate_commands(checks)
            except RuntimeError:
                if requested != "auto":
                    raise
                info.update(level="release", reason="Asset and project checks exceed the finite editing budget")
                return config, info
        scoped = dict(level="quick", inputs={}, policy=evidence.digest(plan), base=impact["base"])
        return dict(config, checks=checks, _editing_scope=scoped), info
    if missing and impact["risk"] and config["checks"]:
        plan = dict(risk=risk, checks=[x["id"] for x in config["checks"]])
    if not plan:
        if requested != "auto":
            raise RuntimeError("Fill in the validation assessment before selecting a code subset.")
        info["reason"] = "Full suite for missing or invalid assessment"
        return config, info
    if level == "quick" and impact.get("risk") == "medium":
        level = "feature"
    if not impact.get("risk") and requested == "auto" and not plan.get("change_type"):
        info["reason"] = "No classified change or focused assessment"
        return config, info
    try:
        chosen, inputs = _development(api, root, stream, config, plan, level)
        if level == "quick" and any(g["rule"] in ("front end", "PHP template") for g in impact["groups"]):
            if not any(c["kind"] == "e2e" for c in chosen):
                raise RuntimeError("Front-end Quick needs an affected e2e check")
    except (OSError, RuntimeError, ValueError) as exc:
        if requested != "auto" or "development" in plan:
            raise
        info["reason"] = str(exc) + ". Using the full standalone suite."
        return config, info
    info.update(level=level, reason=(impact["reason"] if impact.get("risk") else
                "Focused " + plan.get("change_type", "editing") + " change"))
    if chosen == config["checks"] and not inputs:
        return config, info
    # Filtering must not remove a serial barrier and accidentally overlap two
    # commands that previously ran apart. Keep edited subsets serial.
    chosen = [dict(check, parallel_group=None) for check in chosen]
    # Bind the choice and its inputs even though assessment files are normally
    # excluded from test hashes. Never queue additional commands after launch.
    return dict(config, checks=chosen, _editing_scope=dict(level=level, inputs=inputs,
                policy=evidence.digest(plan), base=impact.get("base"))), info


def scoped_inputs(seed, index, checks, development):
    """Only exclude files owned exclusively by other declared checks.

    Unassigned and shared files, environment, manifests, tool configuration
    and direct Git checks stay conservative. Paths are literal, not globs.
    """
    mapping = development["inputs"]
    if not mapping:
        return {}
    owners = {}
    for ident, paths in mapping.items():
        for path in paths:
            owners.setdefault(path, set()).add(ident)
    assigned = {}
    for raw in index:
        path = Path(os.fsdecode(raw))
        name = path.name.lower()
        if (len(path.parts) == 1 or name.startswith(".") or ".config." in name
                or name.endswith((".lock", ".toml", ".yaml", ".yml"))
                or name in ("package.json", "package-lock.json", "tsconfig.json")
                or any(part.startswith(".") for part in path.parts)):
            continue
        own = set()
        for prefix in (path, *path.parents):
            own.update(owners.get(str(prefix), ()))
        if own:
            assigned[raw] = own
    keys = {}
    for check in checks:
        ident = check["id"]
        if ident not in mapping or evidence.sensitive(check):
            continue
        files = {k: v for k, v in index.items() if k not in assigned or ident in assigned[k]}
        value = evidence.hash_index(seed.copy(), files)
        keys[ident] = evidence.digest(["development-v1", mapping, value, evidence.command(check)])
    return keys
