"""Narrow host authorization for an independent protected-demo review."""
import hashlib
import json
import os
from pathlib import Path
import stat

DEMO = "protected-tengays-demo"
VERIFIED = "verified-demo"
ACCEPTED = ["Physical iPhone installation", "Installed iPhone storage separation"]
# Older plans put distinct checks into one sentence. Match the exact legacy
# item only. Never discard an arbitrary limitation because it mentions iOS.
LEGACY = ("Physical installation, installed Apple data separation, OS browser controls "
          "and real device keyboards remain open. Earlier browser failures and diagnostics remain recorded.")
REMAINDER = "OS browser controls and real device keyboards remain open. Earlier browser failures and diagnostics remain recorded."


def authorization_path(key, stream):
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config"))
    return config / "bollard/demo-acceptance" / key / (stream + ".json")


def binding(api, root, stream, key, config, plan, reference):
    """Bind operator consent to the app tree, handoff, checks and linked decision.
    Other open limitations can be resolved without changing the agreed scope.
    """
    target = api.fingerprint(root, stream, config)
    note = f"docs/handoffs/{stream}/reviews/{reference}"
    if Path(reference).name != reference or note not in target.get("linked_evidence", {}):
        raise RuntimeError("Demo acceptance must reference a linked release note")
    if not any(x["id"] == api.ios.CHECK and x["argv"][-1] == "tengays" for x in config["checks"]):
        raise RuntimeError("A protected demo review requires the TenGays iOS simulator check")
    packet = f"docs/handoffs/{stream}/"
    files = {name: hashlib.sha256(api.safe(root, packet + name).read_bytes()).hexdigest()
             for name in ("acceptance.md", "implementation.md", "review-input.json", "tests-input.json")
             if api.safe(root, packet + name).is_file()}
    return dict(version=1, repository=key, stream=stream, root=str(root.resolve()), target=DEMO,
                head=target["head"], base=target["base"], reference=reference,
                source=api.fingerprint(root, stream, config, tests=True)["source"],
                handoff=files, evidence=target["linked_evidence"], accepted=ACCEPTED,
                plan=api.E.digest({k:v for k,v in plan.items() if k != "limitations"}))


def scope(api, ctx, config, plan, target=None):
    root, stream, _, _, _, key = ctx
    if target == "production":
        return {"target": "production"}
    if target not in (None, DEMO):
        raise RuntimeError("Unknown review target")
    path = authorization_path(key, stream)
    if path.exists() and not path.is_symlink() and root not in path.resolve().parents:
        info = path.stat()
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077 and info.st_size < 64000):
            pin = json.loads(path.read_text())
            if (isinstance(pin, dict) and isinstance(pin.get("reference"), str)
                    and pin.get("target") == DEMO and pin.get("stream") == stream
                    and pin.get("root") == str(root.resolve()) and pin.get("repository") == key
                    and pin.get("head") == api.git(root, "rev-parse", "HEAD")
                    and pin == binding(api, root, stream, key, config, plan, pin["reference"])):
                gaps = [REMAINDER if item == LEGACY else item for item in plan.get("limitations", [])
                        if item not in ACCEPTED]
                return dict(target=DEMO, scope="Protected TenGays demo only", original_scope=plan["scope"],
                            accepted_device_limits=ACCEPTED, limitations=gaps,
                            acceptance_record=pin["reference"], authorization=api.E.digest(pin))
    if target == DEMO:
        raise RuntimeError("No current host authorization for this protected demo review")
    return {}


def rules(plan):
    if plan.get("target") == "feature":
        return """
Independent feature review only. Assess every acceptance criterion against the
current source and tests. No demo exemptions apply. Read the linked validation
reports and relevant test assertions before deciding whether proof is missing.
Require physical evidence for any criterion requiring device installation or
installed storage separation. Record missing proof as unverified. Identify
release-only gaps separately. Deferred deployment checks have not passed in
this review and no feature verdict may authorize a release.
"""
    if plan.get("target") == "production":
        return """
Full production review. No demo exemptions apply. Earlier decisions, reports and
previous_review are historical context only. Retain outstanding findings and
reassess every requirement against current evidence. For iPhone installation and
installed storage separation, require actual device evidence whenever in scope.
Simulator or browser results cannot establish either. Report any missing proof
as unverified, even if a previous demo explicitly accepted that limitation.
"""
    if plan.get("target") != DEMO:
        return ""
    return """
Review only the protected TenGays demo. The host has verified the user's acceptance of
unverified physical iPhone installation and installed iPhone storage separation for this
candidate alone. Exclude only those two physical observations from the missing-evidence
rule. They remain untested and the controller records them separately. Never mark them
tested. Verify every criterion's remaining behavior, including install guidance, safe
areas, persistence logic, access protection, browser controls and keyboard behavior.
Keep all other limitations, defects, missing tests and uncertainties blocking. Require
passing automation and independent source review. No production sign-off is possible.
"""
