"""Real Git snapshots and local artifacts, without a reviewer or a live stream."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import sys
from types import SimpleNamespace
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import repo_evidence as E
import repo_review_packet as packet
import repo_shutdown


def module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


R = module("repo-review")
T = module("repo-tests")
F = module("repo-flow")


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.docs = self.root / "docs/handoffs/demo"
        self.docs.mkdir(parents=True)
        self.tests = self.root.parent / "state/tests/key/demo"
        self.review = self.root.parent / "state/review/key/demo"
        self.ctx = self.root, "demo", self.tests, self.review, self.docs, "key"
        self.src = self.root / "app"
        self.src.write_text("original\n")
        (self.root / ".gitignore").write_text("scratch/\n.env\n")
        self.check = dict(id="browser", kind="e2e", argv=["npm", "test"])
        self.config = dict(version=1, base="main", checks=[self.check],
                           criteria=[dict(id="c", requirement="Show the correct title", checks=["browser"])])
        R.write(self.docs / "review-input.json", self.config)
        (self.docs / "acceptance.md").write_text("Show the correct title\n")
        (self.docs / "implementation.md").write_text("Browser test\n")
        self.git("init", "-q", "-b", "main")
        self.commit()
        self.git("checkout", "-qb", "codex/demo")
        self.logs = self.root / "scratch/tests/first"
        self.dest = self.root / "scratch/reviews/next"
        for folder in (self.logs, self.dest):
            folder.mkdir(parents=True)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qm", "update")

    def fp(self):
        return T.fingerprint(self.root, "demo", T.config(self.root,"demo")[0])

    def receipts(self, fresh=False):
        return E.Receipts(self.tests, self.root, self.fp(), fresh, R.safe)

    def result(self, check, code=0):
        path = self.logs / (check["id"] + ".log")
        path.write_bytes(b"one assertion\n")
        return dict(id=check["id"], argv=check["argv"], kind=check["kind"], exit_code=code,
                    log=str(path.relative_to(self.root)), sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def setup_guided(self, *, limitation=False, fail=False):
        self.check["argv"] = [sys.executable, "-c", "print('independent assertions')"]
        guard = dict(id="guard", kind="static", argv=[sys.executable, "-c",
            "print('release guard'); raise SystemExit(" + str(int(fail)) + ")"])
        R.write(self.docs / "review-input.json", self.config)
        R.write(self.docs / "tests-input.json", dict(version=1, checks=[guard, self.check]))
        self.plan = dict(version=1, risk="medium", scope="Browser behavior", rationale="Shared layout change",
                         coverage="Browser plus guard", checks=["browser", "guard"],
                         limitations=["Keyboard on an actual device"] if limitation else [])
        R.write(self.docs / "validation-plan.json", self.plan)
        self.flow = self.tests.parents[2] / "agents/key/demo/workflow"
        self.step = SimpleNamespace(token="handoff", step=1)
        self.job = dict(token="handoff", step=1, state="implementing", lead="lead", action="implement")
        R.write(self.flow / "state.json", self.job)

    def submit(self):
        with patch.dict(os.environ, {"HC_TERMINAL_ID":"lead"}), \
                patch.object(F, "details", return_value=(self.root, [])), \
                patch.object(F.A, "checkout", return_value=self.root), \
                patch.object(F.G.T, "context", return_value=self.ctx), contextlib.redirect_stdout(io.StringIO()):
            F.record_ready(self.step, self.root, "demo", self.flow, "key")
        self.assertTrue(F.receipt_valid(self.root, "demo", self.flow, self.job))
        with self.assertRaisesRegex(RuntimeError, "workflow is active"):
            T.active_guard(self.root, "demo", self.review, "key")

    def guided_worker(self, before=None, target="production"):
        self.submit()
        config = R.load_config(self.root,"demo")
        plan = R.release_plan(self.root,"demo",self.review,config,target,allow_refresh=True)
        state = dict(root=str(self.root), stream="demo", config=config, review_plan=plan,
                     state="preflight", token="req", cycle="cycle", attempt=1, calls=0,
                     fingerprint=R.fingerprint(self.root,"demo",config), artifacts=str(self.dest))
        R.write(self.review/"state.json",state)
        R.write(self.review/"job.json",state)
        if before:
            before()
        real = R.process
        self.prompts = []
        def process(argv, cwd, log, seconds, **kw):
            if argv[0] != "claude":
                return real(argv,cwd,log,seconds,**kw)
            self.prompts.append(argv[-1])
            log.write_text(json.dumps(dict(subtype="success", structured_output=dict(
                verdict="verified", summary="Checked the code and tests.",
                requirements_covered=True, tests_meaningful=True, findings=[], limitations=[],
                criteria=[dict(id="c", status="pass", evidence="Browser tested the full title.")]))))
            return 0
        with patch.object(R,"process",side_effect=process), patch.object(R,"auth",return_value={}), \
                patch.dict(os.environ, {"HC_TERMINAL_ID":""}), contextlib.redirect_stdout(io.StringIO()):
            R.worker(self.review, "req")
        return R.read(self.review/"state.json")

    def test_unchanged_receipts_expire_from_original_run_and_production_stays_strict(self):
        cache = self.receipts()
        row = self.result(self.check)
        cache.publish([self.check], [row])
        start = cache.rows["browser"]["at"]
        def eligible(target):
            return R.review_receipts(self.tests, self.root, "demo", cache.fp, False, None,
                                     target=target).candidate(self.check) is not None
        with patch.object(E.time, "time", return_value=start + 6*3600):
            self.assertTrue(eligible("production"))
            cache.publish([self.check], [row])
        with patch.object(E.time, "time", return_value=start + 6*3600 + 1):
            self.assertFalse(eligible("production"))
            self.assertFalse(eligible(None))
        with patch.object(E.time, "time", return_value=start + 72*3600):
            self.assertTrue(eligible(R.demo.DEMO))
            self.assertIsNotNone(cache.candidate(self.check))
            self.assertIsNone(cache.candidate(dict(self.check, reuse=False)))
        for when in (start - 1, start + 72*3600 + 1):
            with patch.object(E.time, "time", return_value=when):
                self.assertFalse(eligible(R.demo.DEMO))
                self.assertIsNone(cache.candidate(self.check))

    def seed_passed_release(self, *, fail=False):
        self.setup_guided(fail=fail)
        local, _ = T.config(self.root, "demo")
        local["checks"][0]["reuse"] = False
        R.write(self.docs/"tests-input.json", local)
        rows = [self.result(x) for x in local["checks"]]
        self.receipts().publish(local["checks"], rows)
        R.write(self.tests/"state.json", dict(state="passed", fingerprint=self.fp(), results=rows))

    def test_guided_feature_collects_only_missing_local_checks_without_release_credit(self):
        self.setup_guided()
        local = R.read(self.docs / "tests-input.json")
        local["checks"].append(dict(id="deployment", kind="integration", reuse=False,
                                    argv=[sys.executable, "-c", "raise SystemExit(1)"]))
        R.write(self.docs / "tests-input.json", local)
        self.plan["checks"].append("deployment")
        self.plan.update(deployment_checks=["deployment"])
        R.write(self.docs / "validation-plan.json", self.plan)
        self.receipts().publish([self.check], [self.result(self.check)])
        self.assertEqual(R.preflight(self.root, "demo", self.review)["refresh"], ["guard"])
        state = self.guided_worker(target="feature")
        self.assertEqual(state["state"], "feature-reviewed", state.get("reason"))
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(T.standalone_record(self.tests), {})
        self.assertEqual(R.preflight(self.root, "demo", self.review, "production")["refresh"], ["deployment"])
        for verdict in ("feature-reviewed", "incomplete"):
            R.write(self.review / "state.json", dict(state, state=verdict))
            status = F.G.snapshot(self.ctx, target="production")
            self.assertEqual(status["state"], "blocked")
            self.assertFalse(status["independent_review"])
            self.assertEqual({r["id"]: r["status"] for r in status["checks"]},
                             {"browser": "passed", "guard": "passed", "deployment": "deferred"}, status)
        (self.root / state["checks"][0]["log"]).write_text("replaced")
        status = F.G.snapshot(self.ctx, target="production")
        self.assertEqual(next(r["status"] for r in status["checks"] if r["id"] == "browser"), "missing")

    def test_guided_passed_suite_refreshes_external_before_review(self):
        self.seed_passed_release()
        preview = R.preflight(self.root, "demo", self.review, "production")
        self.assertEqual(preview["refresh"], ["guard"], preview)
        state = self.guided_worker()
        self.assertEqual(state["state"], "verified", state["reason"])
        rows = R.read(self.tests/"state.json")["results"]
        self.assertEqual([bool(x.get("reused_from")) for x in rows], [False, True])
        self.assertIn("release guard", (self.root/rows[0]["log"]).read_text())
        self.assertIn("reused_from", state["checks"][0])

    def test_guided_external_failure_cannot_use_old_green_suite(self):
        self.seed_passed_release(fail=True)
        state = self.guided_worker()
        self.assertEqual(self.prompts, [])
        self.assertEqual(state["calls"], 0)
        self.assertEqual(R.read(self.tests/"state.json")["state"], "failed")

    def test_guided_refreshes_standalone_and_distinguishes_source_from_release(self):
        self.setup_guided(limitation=True)
        state = self.guided_worker()
        self.assertEqual(len(self.prompts), 1, state["reason"])
        self.assertEqual(state["state"], "incomplete")
        self.assertIn("actual device", state["reason"])
        self.assertIn("reused_from", state["checks"][0])
        self.assertEqual(state["coverage"]["passed"], ["c"])
        self.assertNotIn("refresh", state["review_plan"])
        log, = state["review_plan"]["logs"]
        self.assertIn(log, self.prompts[0])
        self.assertEqual(R.read(self.review/"job.json")["review_plan"], state["review_plan"])
        status = F.G.snapshot(self.ctx,target="production")
        self.assertEqual(status["state"],"blocked")
        self.assertEqual(status["review_coverage"]["passed"], ["c"])
        preview = R.preflight(self.root,"demo",self.review,"production")
        self.assertEqual(preview["prior_coverage"], state["coverage"])
        self.assertEqual(preview["release_blockers"], self.plan["limitations"])
        self.assertFalse((self.tests/"completion.json").exists())

    def test_guided_stale_pass_refreshes_affected_checks_only_and_validates_result(self):
        self.setup_guided()
        local, _ = T.config(self.root,"demo")
        old = T.fingerprint(self.root,"demo",local)
        self.receipts().publish([self.check],[self.result(self.check)])
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=old,
                results=[self.result(x) for x in local["checks"]]))
        local["checks"][0]["argv"][-1] = "print('revised guard')"
        R.write(self.docs/"tests-input.json", local)
        state = self.guided_worker()
        self.assertEqual(state["state"],"verified",state["reason"])
        self.assertEqual(len(self.prompts),1)
        run = R.read(self.tests/"state.json")
        self.assertEqual([bool(x.get("reused_from")) for x in run["results"]],[False,True])
        self.assertEqual(F.G.evaluate(self.ctx,target="production")["state"],"completed")

    def test_missing_uncited_log_collects_new_proof_under_a_new_run(self):
        self.setup_guided()
        checks = T.config(self.root,"demo")[0]["checks"]
        rows = [self.result(x) for x in checks]
        self.receipts().publish(checks, rows)
        R.write(self.tests/"state.json", dict(state="passed", fingerprint=self.fp(), results=rows))
        lost = self.logs / "guard.log"
        lost.unlink()
        with self.assertRaisesRegex(RuntimeError, "evidence log"):
            F.G.review_plan(self.ctx, self.config)
        preview = R.preflight(self.root,"demo",self.review)
        self.assertTrue(preview["ready"], preview.get("message"))
        self.assertEqual(preview["refresh"], ["guard"])
        state = self.guided_worker()
        self.assertEqual(state["state"], "verified", state["reason"])
        self.assertFalse(lost.exists())
        path, = state["review_plan"]["logs"]
        self.assertIn("release guard", (self.root / path).read_text())
        self.assertEqual(len(self.prompts), 1)

    def test_stale_pass_cannot_mask_a_modified_log(self):
        self.setup_guided()
        local, _ = T.config(self.root,"demo")
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=self.fp(),
                results=[self.result(x) for x in local["checks"]]))
        (self.logs / "guard.log").write_text("edited")
        self.src.write_text("revised source\n")
        preview = R.preflight(self.root, "demo", self.review)
        self.assertFalse(preview["ready"])
        self.assertIn("guard",preview["message"])

    def test_guided_failure_spends_no_review_call_or_retry(self):
        self.setup_guided(fail=True)
        state = self.guided_worker()
        self.assertEqual(state["state"],"incomplete")
        self.assertIn("guard",state["reason"])
        self.assertEqual(state["calls"],0)
        self.assertEqual(self.prompts,[])
        self.assertEqual(R.read(self.tests/"state.json")["state"],"failed")
        run = R.read(self.tests/"state.json")
        self.assertEqual([x["id"] for x in run["results"]], ["guard"])
        self.assertIn("1 unrun", run["message"])
        self.assertFalse(R.preflight(self.root,"demo",self.review)["ready"])

    def test_changed_queue_does_not_overwrite_another_worker(self):
        self.setup_guided()
        state = self.guided_worker(lambda: R.write(self.tests/"state.json",dict(state="queued",token="other")))
        self.assertEqual(state["state"],"incomplete")
        self.assertEqual(self.prompts,[])
        self.assertEqual(R.read(self.tests/"state.json")["token"],"other")

    def test_explicit_deferral_still_stops_guided_review(self):
        self.setup_guided()
        self.plan["review_deferred_reason"]="User requested independent review at a later date."
        R.write(self.docs/"validation-plan.json",self.plan)
        with self.assertRaisesRegex(RuntimeError, "deferred"):
            self.submit()
        self.assertFalse((self.flow/"ready-handoff.json").exists())

    def test_preflight_groups_only_uncached_checks_and_preserves_serial_barriers(self):
        self.config["checks"] = [dict(self.check,id=ident) for ident in ("browser","two","three","four","five")]
        path = self.docs/"review-input.json"
        R.write(path,self.config)
        previous = self.fp()
        self.receipts().publish([self.check],[self.result(self.check)])
        for check in self.config["checks"]:
            check["parallel_group"] = "isolated" if check["id"] != "four" else None
        R.write(path,self.config)
        self.assertEqual(self.fp(),previous)
        with patch.object(R.runner,"has_room",side_effect=AssertionError("preview must not probe capacity")):
            preview = R.preflight(self.root,"demo",self.review)
        self.assertEqual(preview["reuse"],["browser"])
        self.assertEqual(preview["parallel_candidates"],[["two","three"]])

    def test_docs_only_preserve_pass_but_invalidate_scope(self):
        old = self.fp()
        strict = R.fingerprint(self.root, "demo", self.config)
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=old,
                                              results=[self.result(self.check)]))
        R.write(self.review / "state.json", dict(state="verified", fingerprint=strict))
        for name in E.HANDOFF - {"tests-input.json", "review-input.json", "validation-plan.json"}:
            path = self.docs / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("New review documentation\n")
        self.config["criteria"][0]["requirement"] = "New acceptance requirement"
        R.write(self.docs / "review-input.json", self.config)
        R.write(self.docs / "validation-plan.json", dict(scope="new"))
        self.assertEqual(old, self.fp())
        self.commit()
        self.assertEqual(old, self.fp())
        self.assertEqual(T.snapshot(self.ctx)["state"], "passed")
        self.assertEqual(R.snapshot_status(self.root, "demo", self.review)["state"], "stale")
        self.assertNotEqual(strict, R.fingerprint(self.root, "demo", self.config))

    def test_source_fixture_sibling_product_docs_and_env_stay_in_scope(self):
        before = self.fp()
        for name in ("docs/handoffs/demo/fixtures/test.md", "docs/handoffs/other/context.md",
                     "docs/guide.md", ".env", "pnpm-lock.yaml", "tests/check.py"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("changed")
            self.assertNotEqual(self.fp()["source"], before["source"], name)
            path.unlink()
        self.src.write_text("new version")
        self.assertNotEqual(self.fp(), before)
        self.git("add", "app")
        self.assertNotEqual(self.fp(), before)

    def test_stage_and_commit_keep_only_content_based_passes(self):
        inventory = dict(id="git", kind="static", argv=["git", "diff", "--check"])
        checks = [self.check, inventory]
        R.write(self.docs/"tests-input.json", dict(version=1, checks=checks))
        self.src.write_bytes(b"before staging\n")
        added = self.root/"a file\nwith space"
        added.write_bytes(b"\x00binary")
        added.chmod(0o755)
        cache = self.receipts()
        cache.publish(checks, [self.result(x) for x in checks])
        strict = R.fingerprint(self.root, "demo", self.config)
        for action in (lambda: self.git("add", "app"), self.commit):
            action()
            current = self.receipts()
            self.assertEqual(current.fp["source"], cache.fp["source"])
            self.assertIsNotNone(current.candidate(self.check))
            self.assertIsNone(current.candidate(inventory))
            self.assertNotEqual(strict, R.fingerprint(self.root, "demo", self.config))
        added.chmod(0o644)
        self.assertIsNone(self.receipts().candidate(self.check))
        added.unlink()
        deletion = self.fp()["source"]
        self.assertNotEqual(deletion, cache.fp["source"])
        self.git("add", "-u")
        self.assertEqual(deletion, self.fp()["source"])
        self.src.write_text("another change")
        self.assertNotEqual(deletion, self.fp()["source"])

    def test_identical_worktree_with_partially_staged_edits(self):
        self.src.write_text("intermediate")
        self.git("add", "app")
        self.src.write_text("final")
        before = self.fp()
        self.git("add", "app")
        self.assertEqual(before, self.fp())
        self.src.write_text("changed")
        self.assertNotEqual(before, self.fp())
        self.src.unlink()
        self.src.symlink_to("../outside")
        with self.assertRaisesRegex(RuntimeError, "symlink"):
            self.fp()

    def test_upgrade_reconstructs_mixed_index_only_for_matching_passes(self):
        (self.root/"prior").write_text("already staged")
        os.utime(self.root/"prior", (1, 1))
        self.git("add", "prior")
        self.src.write_text("new")
        inventory = dict(id="git", kind="static", argv=["git", "diff", "--check"])
        checks = [self.check, inventory]
        config = dict(self.config, checks=checks)
        old = R.fingerprint(self.root, "demo", config, tests=True, index_bound=True)
        cache = E.Receipts(self.tests, self.root, old, False, R.safe)
        cache.publish(checks, [self.result(x) for x in checks])
        before = cache.file.read_bytes()
        self.commit()
        def eligible():
            fp = R.fingerprint(self.root, "demo", config, tests=True)
            return R.review_receipts(self.tests, self.root, "demo", fp, False, None, target="production")
        fresh = eligible()
        self.assertIsNotNone(fresh.candidate(self.check))
        self.assertIsNone(fresh.candidate(inventory))
        self.assertIsNone(fresh.candidate(dict(self.check, timeout=88)))
        self.assertIsNone(fresh.candidate(dict(self.check, reuse=False)))
        with patch.object(E.time, "time", return_value=cache.rows["browser"]["at"] + 21601):
            self.assertIsNone(eligible().candidate(self.check))
        for q in (self.root/".env", self.root/"prior", self.src):
            data = q.read_bytes() if q.exists() else None
            q.write_text("different")
            self.assertIsNone(eligible().candidate(self.check))
            if data is None:
                q.unlink()
            else:
                q.write_bytes(data)
        self.assertEqual(cache.file.read_bytes(), before)
        (self.logs/"browser.log").write_text("altered")
        self.assertIsNone(eligible().candidate(self.check))

    def test_changing_a_single_command_only_refreshes_that_command(self):
        self.config["checks"].append(dict(id="unit", kind="unit", argv=["npm", "run", "unit"]))
        R.write(self.docs / "tests-input.json", self.config)
        before = self.fp()
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=before))
        self.config["checks"][1]["argv"].append("--coverage")
        R.write(self.docs / "tests-input.json", self.config)
        updated = T.snapshot(self.ctx)
        self.assertEqual(updated["state"], "stale")
        self.assertEqual(updated["changed_checks"], ["unit"])
        self.assertEqual(before["inputs"]["browser"], self.fp()["inputs"]["browser"])

    def test_legacy_runs_keep_their_strict_boundary(self):
        old = R.fingerprint(self.root, "demo", T.config(self.root, "demo")[0])
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=old))
        self.assertEqual(T.snapshot(self.ctx)["state"], "passed")
        (self.docs / "context.md").write_text("Update")
        self.assertEqual(T.snapshot(self.ctx)["state"], "stale")

    def test_generated_handoff_drift_stops_before_checks_and_rebuild_restores_preflight(self):
        agent = module("repo-agent")
        for name in ("brief", "decisions", "references"):
            (self.docs / (name + ".md")).write_text(name + "\n")
        acceptance = self.docs / "acceptance.md"
        acceptance.write_text("# Acceptance criteria\n\n- AC1. Existing requirement\n")
        with contextlib.redirect_stdout(io.StringIO()):
            agent.build(self.root, "demo")
        self.assertTrue(R.preflight(self.root, "demo", self.review)["ready"])
        acceptance.write_text(acceptance.read_text() + "\n---\n\n- AC2. Confirm persistence\n")
        with patch.object(R, "fingerprint", side_effect=AssertionError("must stop before checks")):
            preview = R.preflight(self.root, "demo", self.review)
        self.assertFalse(preview["ready"])
        self.assertIn("studio handoff build demo", preview["message"])
        self.assertFalse(self.review.exists())
        with contextlib.redirect_stdout(io.StringIO()):
            agent.build(self.root, "demo")
        self.assertTrue(R.preflight(self.root, "demo", self.review)["ready"])

    def test_existing_pass_and_verdict_keep_original_inputs_across_upgrade(self):
        (self.docs / "brief.md").write_text("Original")
        self.commit()
        original = R.fingerprint(self.root, "demo", self.config, tests=True, legacy=True)
        self.assertEqual(original["algorithm"], "git-tests-v1")
        self.assertNotEqual(original["source"], self.fp()["source"])
        R.write(self.tests / "state.json", dict(state="passed", fingerprint=original))
        R.write(self.review / "state.json", dict(state="verified", test_fingerprint=original,
                fingerprint=R.fingerprint(self.root, "demo", self.config)))
        self.assertEqual(T.recorded_run(self.ctx)["state"], "passed")
        self.assertEqual(R.snapshot_status(self.root, "demo", self.review)["state"], "verified")
        (self.docs / "brief.md").write_text("Updated")
        self.assertEqual(T.recorded_run(self.ctx)["state"], "stale")
        self.assertEqual(R.snapshot_status(self.root, "demo", self.review)["state"], "stale")

    def test_handoff_edit_reuses_application_check_only(self):
        checks = [self.check, dict(id="notes", kind="static", argv=["cat", "brief.md"]),
                  dict(id="inventory", kind="static", argv=["git", "ls-files"])]
        self.config["checks"] = checks
        R.write(self.docs / "review-input.json", self.config)
        self.receipts().publish(checks, [self.result(x) for x in checks])
        for name in ("brief.md", "decisions.md", "references.md"):
            (self.docs / name).write_text("Updated planning notes")
        self.commit()
        preview = R.preflight(self.root, "demo", self.review)
        self.assertEqual(preview["reuse"], ["browser"])
        self.assertEqual(preview["run"], ["notes", "inventory"])

    def test_first_follow_up_after_upgrade_proves_old_inputs_before_reuse(self):
        inventory = dict(id="files", kind="static", argv=["git", "diff", "--stat", "main"])
        notes = dict(id="notes", kind="static", argv=["cat", "brief.md"])
        checks = [self.check, inventory, notes]
        self.config["checks"] = checks
        R.write(self.docs / "review-input.json", self.config)
        (self.docs / "brief.md").write_text("Original")
        self.commit()
        old = R.fingerprint(self.root, "demo", self.config, tests=True, legacy=True)
        head = R.git(self.root, "rev-parse", "HEAD")
        R.write(self.review / "state.json", dict(state="incomplete", fingerprint={"head": head},
                test_fingerprint=old, result={"summary": "Early exit", "criteria": []}))
        cache = E.Receipts(self.tests, self.root, old, False, R.safe)
        cache.publish(checks, [self.result(x) for x in checks])
        before = cache.file.read_bytes()
        (self.docs / "brief.md").write_text("Revised")
        self.commit()
        def preview():
            return R.preflight(self.root, "demo", self.review)
        plan = preview()
        self.assertEqual(plan["reuse"], ["browser"])
        self.assertEqual(plan["run"], ["files", "notes"])
        self.assertEqual(plan["prior_unresolved"], ["c"])
        for fresh, expected in ((True, False), (False, True)):
            receipts = R.review_receipts(self.tests, self.root, "demo", self.fp(), fresh, head)
            self.assertEqual(bool(receipts.candidate(self.check)), expected)
            self.assertIsNone(receipts.candidate(dict(self.check, timeout=8)))
        self.assertEqual(before, cache.file.read_bytes())
        with patch.object(E.time, "time", return_value=E.time.time()+E.AGE_LIMIT+1):
            self.assertEqual(preview()["reuse"], [])
        for path in (self.root/".env", self.root/"untracked", self.src):
            path.write_text("changed")
            self.assertEqual(preview()["reuse"], [], path)
            path.unlink()
        self.src.write_text("original\n")
        self.assertEqual(preview()["reuse"], ["browser"])
        (self.logs / "browser.log").write_text("changed")
        self.assertEqual(preview()["reuse"], [])

    def test_retry_keeps_only_unchanged_successes_and_copies_logs(self):
        inventory = dict(id="files", kind="static", argv=["git", "diff", "--stat", "main"])
        failing = dict(id="unit", kind="unit", argv=["npm", "run", "unit"])
        checks = [self.check, inventory, failing]
        self.config["checks"] = checks
        R.write(self.docs/"review-input.json", self.config)
        results = [self.result(c, int(c == failing)) for c in checks]
        self.receipts().publish(checks, results)
        (self.docs/"context.md").write_text("Update")
        self.commit()
        receipts = self.receipts()
        calls = []
        for n, check in enumerate(checks, 1):
            def execute():
                calls.append(check["id"])
            row = receipts.run(check, self.dest, n, execute)
            if check == self.check:
                self.assertEqual(row["reused_from"], results[0]["log"])
                self.assertEqual(row["tail"], "one assertion\n")
                self.assertEqual((self.root / row["log"]).read_text(), row["tail"])
        self.assertEqual(calls, ["files", "unit"])

    def test_never_reuse_changed_checks_logs_failed_attempts_or_opt_out(self):
        row = self.result(self.check)
        receipts = self.receipts()
        receipts.publish([self.check], [row])
        for change in (dict(cwd="src"), dict(timeout=10), dict(kind="unit"),
                       dict(argv=["npm", "run", "other"]), dict(reuse=False)):
            self.assertIsNone(receipts.lookup(dict(self.check, **change), self.dest, 1))
        with patch.object(E.time, "time", return_value=E.time.time()+E.AGE_LIMIT+1):
            self.assertIsNone(receipts.lookup(self.check, self.dest, 1))
        path = self.root / row["log"]
        path.write_text("forged")
        self.assertIsNone(receipts.lookup(self.check, self.dest, 1))
        path.unlink()
        self.assertIsNone(receipts.lookup(self.check, self.dest, 1))
        path.symlink_to(self.src)
        self.assertIsNone(receipts.lookup(self.check, self.dest, 1))
        path.unlink()
        self.result(self.check)
        self.assertEqual(self.receipts(True).run(self.check, self.dest, 1, lambda: "failed"), "failed")
        self.assertIsNone(self.receipts().lookup(self.check, self.dest, 1))

    def test_midrun_changes_publish_only_unaffected_evidence(self):
        for row in (dict(exit_code=False), dict(runner_error="timeout"),
                    dict(native_summary=dict(skipped=1)), dict(native_summary=dict(flaky=1)),
                    dict(native_summary=dict(total=0))):
            self.assertFalse(E.reusable(dict(self.result(self.check), **row)))
        receipts = self.receipts()
        self.src.write_text("changed during preflight")
        receipts.publish([self.check], [self.result(self.check)], self.fp())
        self.assertFalse(receipts.file.exists())

    def test_no_progress_after_notes_but_real_fix_changes_key(self):
        initial = F.review_progress(self.root, "demo")
        self.check["parallel_group"] = "isolated"
        R.write(self.docs/"review-input.json",self.config)
        self.assertEqual(initial, F.review_progress(self.root, "demo"))
        (self.docs / "context.md").write_text("Still working")
        self.commit()
        self.assertEqual(initial, F.review_progress(self.root, "demo"))
        self.src.write_text("fixed")
        self.assertNotEqual(initial, F.review_progress(self.root, "demo"))

    def test_busy_reviewer_rerun_is_never_counted_as_a_pass(self):
        job = dict(root=str(self.root), artifacts=str(self.dest),
                   fingerprint=R.fingerprint(self.root,"demo",self.config), config=self.config, stream="demo")
        req = dict(id=1, method="tools/call", params=dict(name="rerun_check", arguments=dict(id="browser")))
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(req)+"\n")), contextlib.redirect_stdout(out), \
             patch.object(R.runner,"host_slot",side_effect=RuntimeError("capacity")), patch.object(R,"check") as check:
            R.mcp(job)
        check.assert_not_called()
        response = json.loads(out.getvalue())["result"]
        self.assertTrue(response["isError"])
        self.assertIn("capacity",response["content"][0]["text"])
        self.assertEqual(R.read(self.dest/"rerun-1.json")["exit_code"],-1)

    def test_paged_patch_is_readable_but_forged_or_unlisted_pages_are_refused(self):
        self.src.write_text("abc\n" * 30000)
        fp = R.fingerprint(self.root, "demo", self.config)
        prompt, pages = packet.build(self.root, "demo", fp, self.config["criteria"], [],
                                     None, self.dest, R.RULES, R.git)
        self.assertIn("a/app", prompt)
        self.assertIn("patch-000001.txt", pages)
        path = self.dest / "patch-000001.txt"
        job = dict(root=str(self.root), artifacts=str(self.dest), fingerprint=fp,
                   config=self.config, stream="demo", pages=pages)

        def read(p):
            req = dict(id=1, method="tools/call", params=dict(name="read_file",
                       arguments=dict(path=str(p.relative_to(self.root)))))
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(req)+"\n")), contextlib.redirect_stdout(out):
                R.mcp(job)
            return json.loads(out.getvalue())["result"]

        self.assertEqual(json.loads(read(path)["content"][0]["text"]), path.read_text())
        path.write_text("changed")
        self.assertTrue(read(path)["isError"])
        fake = self.dest / "patch-999999.txt"
        fake.write_text("private")
        self.assertTrue(read(fake)["isError"])

    def add_index(self):
        docs = self.docs / "reviews"
        docs.mkdir(exist_ok=True)
        proof = docs / "browser.md"
        (self.docs / "acceptance.md").write_text("[See browser evidence](reviews/browser.md#fails)\n")
        (self.docs / "implementation.md").write_text("[Same](./reviews/browser.md)\n")
        path = self.root / "scratch/tests/0123456789ab/map-1.log"
        path.parent.mkdir()
        path.write_text("test failed\n")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        proof.write_text("## Fails\n| `0123456789ab/map-1` | 0/1 | `" + digest + "` |\n")
        return proof, path

    def test_review_packets_pin_linked_proof_and_discover_only_indexed_logs(self):
        proof, log = self.add_index()
        private = log.parent / "other.log"
        private.write_text("ignored")
        self.src.write_text("noise\n"*550 + "function saveProfile()\n" + "noise\n"*90)
        fp = R.fingerprint(self.root, "demo", self.config)
        self.assertEqual(len(fp["linked_evidence"]), 2)
        job = dict(root=str(self.root), stream="demo", config=self.config, fingerprint=fp,
                   artifacts=str(self.dest))
        def call(name, **kw):
            request = dict(id=1, method="tools/call", params=dict(name=name, arguments=kw))
            out = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(request)+"\n")), contextlib.redirect_stdout(out):
                R.mcp(job)
            return json.loads(out.getvalue())["result"]

        paths = json.loads(call("list_files", contains="")["content"][0]["text"])["paths"]
        for path in (proof, log):
            rel = str(path.relative_to(self.root))
            self.assertIn(rel, paths)
            self.assertIn(path.read_text().splitlines()[0], call("read_file", path=rel)["content"][0]["text"])
        self.assertNotIn(str(private.relative_to(self.root)), paths)
        self.assertTrue(call("read_file", path=str(private.relative_to(self.root)))["isError"])
        self.assertTrue(call("read_file", path="scratch/tests/0123456789ab/../other.log")["isError"])
        result = call("read_file", path="app", contains="saveProfile")["content"][0]["text"]
        self.assertIn("551: function saveProfile()", result)
        self.assertLess(len(result), 200)
        test_fp = self.fp()
        (proof.parent / "round-5.md").write_text("Generated result")
        self.assertEqual(fp, R.fingerprint(self.root, "demo", self.config))
        progress = F.review_progress(self.root, "demo")
        proof.write_text(proof.read_text() + "Revised coverage\n")
        self.assertNotEqual(progress, F.review_progress(self.root, "demo"))
        self.assertEqual(test_fp, self.fp())
        self.assertTrue(call("read_file", path="app")["isError"])

    def test_preview_rejects_missing_symlinked_or_mismatched_evidence_before_launch(self):
        proof, log = self.add_index()
        self.receipts().publish([self.check], [self.result(self.check)])
        before = {p:p.read_bytes() for p in self.tests.rglob("*") if p.is_file()}
        with patch.object(R, "reviewer_readiness", side_effect=AssertionError("auth")), \
                patch.object(R, "check", side_effect=AssertionError("test")):
            preview = R.preflight(self.root, "demo", self.review)
        self.assertTrue(preview["ready"], preview)
        self.assertEqual(preview["reuse"], ["browser"])
        self.assertFalse(self.review.exists())
        self.assertEqual(before, {p:p.read_bytes() for p in self.tests.rglob("*") if p.is_file()})
        log.write_text("replacement\n")
        self.assertIn("SHA-256", R.preflight(self.root, "demo", self.review)["message"])
        log.unlink()
        self.assertFalse(R.preflight(self.root, "demo", self.review)["ready"])
        log.symlink_to(self.src)
        self.assertIn("symlink", R.preflight(self.root, "demo", self.review)["message"])
        proof.unlink()
        self.assertFalse(R.preflight(self.root, "demo", self.review)["ready"])

    def test_timeout_needs_the_same_cases_and_a_live_full_input_receipt(self):
        self.setup_guided()
        note = "WebKit timed out during measurement. Keep this open."
        gap = "Device coverage still missing."
        self.plan["limitations"] = [note + " " + gap]
        R.write(self.docs / "validation-plan.json", self.plan)
        proof, _ = self.add_index()
        old = self.root / "scratch/tests/0123456789ab/browser-1.log"
        before = ("Running 2 tests using 1 worker\n  ✓  1 [webkit] › a.spec.ts:3:4 › login (1.2s)\n"
                  "  ✘  2 [webkit] › b.spec.ts:7:2 › resize (30.1s)\n"
                  "Test timeout of 30000ms exceeded.\n  1 failed\n  1 passed (30s)\n")
        old.write_text(before)
        os.utime(old, (100, 100))
        digest = hashlib.sha256(old.read_bytes()).hexdigest()
        with proof.open("a") as log:
            print(f"|  \x600123456789ab/browser-1\x60 | timeout | \x60{digest}\x60 |", file=log)
        record = dict(note=note, check="browser", failed_log=str(old.relative_to(self.root)))
        R.write(proof.parent / "validation-history.json", dict(version=1, notes=[], playwright_timeouts=[record]))
        def preview():
            return F.G.assessment(self.root, "demo", self.tests)
        self.assertEqual(preview()["limitations"], self.plan["limitations"])
        good = before.split("Test timeout")[0].replace("✘", "✓") + "  2 passed (30s)\n"
        for text in (good.replace("resize", "another"), good + "  1 skipped\n",
                     good.replace("[webkit]", "[chromium]"), good.replace("2 passed", "1 passed"), good):
            row = self.result(self.check)
            (self.root / row["log"]).write_text(text)
            row["sha256"] = hashlib.sha256(text.encode()).hexdigest()
            self.receipts().publish([self.check], [row])
            status = preview()
            self.assertEqual(status["limitations"], [gap] if text == good else self.plan["limitations"])
        self.assertEqual(status["history"], [note])
        self.src.write_text("changed")
        self.assertEqual(preview()["limitations"], self.plan["limitations"])
        self.src.write_text("original\n")
        self.receipts().invalidate("browser")
        self.assertEqual(preview()["limitations"], self.plan["limitations"])

    def test_legacy_history_requires_exact_note_and_verified_linked_run(self):
        self.setup_guided(limitation=True)
        proof, log = self.add_index()
        note = "Run 0123456789ab exposed a failure before the correction."
        self.plan["limitations"].append(note)
        R.write(self.docs / "validation-plan.json", self.plan)
        before = self.fp()
        def preview():
            return R.preflight(self.root, "demo", self.review)
        self.assertIn(note, preview()["release_blockers"])
        history = proof.parent / "validation-history.json"
        review_before = R.fingerprint(self.root, "demo", self.config)
        R.write(history, dict(version=1, notes=[note]))
        self.assertEqual(self.fp(), before)
        self.assertNotEqual(R.fingerprint(self.root, "demo", self.config), review_before)
        self.assertEqual(preview()["release_blockers"], ["Keyboard on an actual device"])
        self.assertEqual(preview()["plan"]["history"], [note])
        self.plan["limitations"][-1] += " New issue."
        R.write(self.docs / "validation-plan.json", self.plan)
        self.assertEqual(preview()["plan"]["history"], [note])
        self.assertEqual(preview()["release_blockers"], ["Keyboard on an actual device", "New issue."])
        R.write(history, dict(version=1, notes=["Keyboard on an actual device"]))
        self.assertFalse(preview()["ready"])
        R.write(history, dict(version=1, notes=[note]))
        log.write_text("modified log")
        self.assertFalse(preview()["ready"])

    def test_linked_history_extension_does_not_mask_new_blockers(self):
        self.setup_guided()
        proof, log = self.add_index()
        note = "Run 0123456789ab recorded the original failure."
        extra = "The initial pre-fix smoke in run abcdef012345 timed out without a Safari response."
        R.write(proof.parent/"validation-history.json", dict(version=1, notes=[note]))
        def preview(suffix):
            R.write(self.docs/"validation-plan.json", dict(self.plan, limitations=[note+" "+suffix]))
            return R.preflight(self.root, "demo", self.review)
        self.assertTrue(preview(extra).get("release_blockers"))
        other = log.parent.parent/"abcdef012345/bollard-ios-safari-1.log"
        other.parent.mkdir()
        other.write_text("iOS simulator check incomplete: Simulator Safari produced no result. No verification recorded.\n")
        digest = hashlib.sha256(other.read_bytes()).hexdigest()
        proof.write_text(proof.read_text()+"| `abcdef012345/bollard-ios-safari-1` | timeout | `"+digest+"` |\n")
        p = preview(extra)
        self.assertEqual(p["release_blockers"], [])
        self.assertIn(extra, " ".join(p["plan"]["history"]))
        current = "The hardware check is still missing."
        p = preview(extra+" "+current)
        self.assertEqual(p["release_blockers"], [current])
        self.assertTrue(preview("Run abcdef012345 is still failing.")["release_blockers"])
        self.assertTrue(preview(extra.replace("pre-fix", "latest"))["release_blockers"])
        self.assertTrue(preview(extra[:-1]+" and is still broken.")["release_blockers"])
        self.assertTrue(preview(extra.replace("abcdef012345", "0123456789ab"))["release_blockers"])
        self.assertTrue(preview(extra.replace("abcdef012345", "9876543210fe"))["release_blockers"])
        other.write_text("changed")
        self.assertFalse(preview(extra)["ready"])

    def test_history_is_visible_to_reviewer_and_does_not_block_verified_work(self):
        self.setup_guided()
        note = "The old run was interrupted. The current checks cover the fix."
        R.write(self.docs / "validation-plan.json", dict(self.plan, history=[note]))
        state = self.guided_worker()
        self.assertEqual(state["state"], "verified", state.get("reason"))
        self.assertEqual(state["review_plan"]["history"], [note])
        self.assertIn(note, self.prompts[0])
        self.assertIn(note, (self.root / state["report"]).read_text())

    def test_default_cleanup_preserves_indexed_evidence_and_reusable_receipt(self):
        _, log = self.add_index()
        self.logs = self.root / "scratch/tests/123456789abc"
        self.logs.mkdir()
        self.receipts().publish([self.check], [self.result(self.check)])
        before = R.preflight(self.root, "demo", self.review)
        self.assertTrue(before["ready"], before)
        self.assertEqual(before["reuse"], ["browser"])
        repo_shutdown.clean_scratch(self.root)
        self.assertEqual(R.preflight(self.root, "demo", self.review), before)
        log.write_text("modified\n")
        self.assertIn("SHA-256", R.preflight(self.root, "demo", self.review)["message"])

    def test_preflight_reports_all_missing_historical_logs_together(self):
        proof, log = self.add_index()
        log.unlink()
        proof.write_text(proof.read_text() + proof.read_text().replace("map-1", "map-2"))
        preview = R.preflight(self.root, "demo", self.review)
        self.assertFalse(preview["ready"])
        self.assertIn("2 missing historical logs", preview["message"])
        for name in ("map-1.log", "map-2.log"):
            self.assertIn(name, preview["message"])
        self.assertFalse(self.review.exists())

    def test_generated_review_references_never_become_required_inputs(self):
        (self.docs / "acceptance.md").write_text("[History](reviews/0123456789ab/round-2.md)")
        prior = R.fingerprint(self.root, "demo", self.config)
        folder = self.docs / "reviews/0123456789ab"
        folder.mkdir(parents=True)
        (folder / "round-2.md").write_text("Old verdict")
        self.assertEqual(prior, R.fingerprint(self.root, "demo", self.config))

    def test_metadata_heavy_release_keeps_code_and_test_hunks_in_the_prompt(self):
        proof, log = self.add_index()
        (self.docs / "acceptance.md").write_text((self.docs / "acceptance.md").read_text() + "scope\n"*17000)
        self.src.write_text("source change\n")
        fp = R.fingerprint(self.root, "demo", self.config)
        prompt, pages = packet.build(self.root, "demo", fp, self.config["criteria"], [],
                                      None, self.dest, R.RULES, R.git)
        self.assertIn("+source change", prompt)
        self.assertIn(proof.read_text(), prompt)
        self.assertIn(str(log.relative_to(self.root)), prompt)
        self.assertIn("patch-000001.txt", pages)
        self.assertLessEqual(len(prompt.encode()), packet.INLINE_BYTES)

    def test_large_release_balances_inline_code_and_tests_and_preserves_all_changes(self):
        self.src.write_text("new behavior é\n" * 5500 + "last code change\n")
        spec = self.root / "tests/app.spec.ts"
        spec.parent.mkdir()
        spec.write_text("expect(value).toBe(true)\n" * 4100 + "final assertion\n")
        self.git("add", ".")
        fp = R.fingerprint(self.root, "demo", self.config)
        prompt, manifest = packet.build(self.root, "demo", fp, self.config["criteria"], [],
            None, self.dest, R.RULES, R.git, {"standalone_checks": ["https-browser"]})
        self.assertIn("hash-validated logs: https-browser", prompt)
        self.assertIn("+new behavior é\n", prompt)
        self.assertIn("+expect(value).toBe(true)\n", prompt)
        self.assertIn("source-000002.txt", prompt)
        self.assertIn("tests-000002.txt", prompt)
        self.assertIn("tests-000001.txt: tests/app.spec.ts", prompt)
        self.assertIn("tests-000002.txt: tests/app.spec.ts", prompt)
        self.assertLessEqual(len(prompt.encode()), packet.INLINE_BYTES)
        def joined(kind):
            return "".join(packet.read_page(self.dest / name, manifest[name])
                           for name in sorted(manifest) if name.startswith(kind + "-"))
        self.assertIn("+last code change", joined("source"))
        self.assertIn("+final assertion", joined("tests"))
        self.assertLess(len(joined("source") + joined("tests")), packet.READ_CHARS)
        self.assertEqual(joined("patch"), R.git(self.root, "diff", "--no-color", "main", raw=True).decode())
        name = "tests-000001.txt"
        (self.dest / name).write_text("forged")
        with self.assertRaisesRegex(RuntimeError, "changed"):
            packet.read_page(self.dest / name, manifest[name])

    def test_continuation_index_names_files_spanning_inline_cut_and_page_break(self):
        paths = ["tests/suite-" + str(i) + ".spec.ts" for i in range(6)]
        sections = [f"diff --git a/{p} b/{p}\n+first {p}\n" + "+héllo\n"*1850
                    + f"+last {p}\n" for p in paths]
        manifest = {}
        guide = packet.focused_changes(sections, 15000, self.dest, manifest)
        self.assertLessEqual(len(guide.encode()), 15000)
        self.assertIn("tests-000001.txt", guide)
        for name, expected in manifest.items():
            page = packet.read_page(self.dest/name, expected)
            row = next(line for line in guide.splitlines() if line.startswith(name+": "))
            for path in paths:
                if path in page:
                    self.assertIn(path, row)
        self.assertIn("tests-000001.txt: tests/suite-0.spec.ts, tests/suite-1.spec.ts", guide)

    def test_only_validated_runs_are_current_even_when_both_sets_are_linked(self):
        self.add_index()
        fp = R.fingerprint(self.root, "demo", self.config)
        current = "scratch/tests/000000000000/browser-1.log"
        fp["linked_evidence"][current] = "fixture"
        plan = {"standalone_checks": ["browser"], "logs": {current: "fixture"}}
        prompt, _ = packet.build(self.root, "demo", fp, self.config["criteria"], [], None,
                                 self.dest, R.RULES, R.git, plan)
        self.assertIn("inputs of " + fp["head"][:12] + ": 000000000000.", prompt)
        self.assertIn("Historical runs for comparison only: 0123456789ab.", prompt)
        self.assertNotIn("comparison only: 000000000000", prompt)
