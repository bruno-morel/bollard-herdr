"""Run harmless local checks; replace only model/auth/network-facing boundaries."""

import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "review_worker", Path(__file__).with_name("repo-review.py")
)
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


class WorkerFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.root = base / "repo"
        self.root.mkdir()
        self.runtime = base / "state/reviews/repo-key/demo"
        self.runtime.mkdir(parents=True)
        self.artifacts = self.root / "scratch/review"
        self.artifacts.mkdir(parents=True)
        self.config = {
            "version": 1,
            "base": "HEAD",
            "checks": [
                {
                    "id": "browser",
                    "kind": "e2e",
                    "argv": [sys.executable, "-c", 'print("one test passed")'],
                    "timeout": 3,
                }
            ],
            "criteria": [
                {
                    "id": "AC1",
                    "requirement": "User can see the updated title.",
                    "checks": ["browser"],
                }
            ],
        }
        self.fp = {"head": "abc", "digest": "digest", "merge_base": "abc"}
        self.state = dict(
            root=str(self.root),
            stream="demo",
            config=self.config,
            artifacts=str(self.artifacts),
            token="request",
            state="preflight",
            fingerprint=self.fp,
            cycle="cycle",
            attempt=1,
            calls=0,
        )
        self.result = dict(
            verdict="verified",
            summary="The focused browser assertion covers the title.",
            requirements_covered=True,
            tests_meaningful=True,
            criteria=[
                dict(
                    id="AC1",
                    status="pass",
                    evidence="browser: assertion passed on the current title",
                )
            ],
            findings=[],
            limitations=[],
        )
        self.model_argv = []
        self.real_process = R.process
        self.patches = [
            patch.object(R, "fingerprint", return_value=self.fp),
            patch.object(R, "load_config", return_value=self.config),
            patch.object(
                R, "git", side_effect=lambda *a, **k: b"" if k.get("raw") else ""
            ),
            patch.object(R, "auth", return_value=dict(os.environ)),
            patch.dict(os.environ, {"HC_TERMINAL_ID": ""}),
        ]
        for guard in self.patches:
            guard.start()
            self.addCleanup(guard.stop)

    def run_worker(self, code=0, mutate=False, rerun=False):
        R.write(self.runtime / "state.json", self.state)
        R.write(self.runtime / "job.json", {})

        def process(argv, root, log, seconds, **kwargs):
            if argv[0] not in ("claude", "codex", "cursor"):
                return self.real_process(argv, root, log, seconds, **kwargs)
            self.model_argv.append(argv)
            self.model_input = kwargs.get("input_text")
            # Budget is reserved before any model execution, including failures.
            self.assertEqual(R.read(self.runtime / "state.json")["calls"], 1)
            self.assertEqual(seconds, R.CLAUDE_SECONDS)
            if rerun:
                row = R.check(root, self.config, "browser", self.artifacts, "claude-1")
                R.write(self.artifacts / "rerun-1.json", row)
            if argv[0] == "codex":
                (self.artifacts / "result.json").write_text(json.dumps(self.result))
            else:
                log.write_text(
                    json.dumps(
                        {
                            "subtype": "success",
                            "structured_output": self.result,
                            "result": json.dumps(self.result),
                        }
                    )
                )
            if mutate:
                R.fingerprint.return_value = dict(self.fp, digest="changed")
            return code

        with patch.object(
            R, "process", side_effect=process
        ), contextlib.redirect_stdout(io.StringIO()):
            R.worker(self.runtime, "request")
        return R.read(self.runtime / "state.json")


class ReviewWorker(WorkerFixture):
    def test_missing_device_proof_does_not_trigger_automatic_application_edits(self):
        self.result["limitations"] = ["Only the physical keyboard is untested."]
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertIn("physical keyboard", state["reason"])
        self.assertEqual(state["calls"], 1)

    def test_partial_coverage_and_specific_follow_up_survive_incomplete_review(self):
        self.config["criteria"].append(dict(id="AC2", requirement="Test the device keyboard", checks=["browser"]))
        self.result.update(verdict="incomplete", requirements_covered=False,
                           limitations=["Hardware is unavailable."])
        self.result["criteria"].append(dict(id="AC2", status="unverified", evidence="Needs a hardware test."))
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertEqual(state["coverage"], dict(passed=["AC1"], failed=[], unverified=["AC2"]))
        self.assertIn("1/2", state["reason"])
        self.assertIn("Needs a hardware test", (self.root / state["report"]).read_text())
        self.assertEqual(len(self.model_argv), 1)

    def test_unavailable_simulator_blocks_without_model_or_automatic_app_repair(self):
        self.config["checks"].append(dict(id=R.ios.CHECK, kind="e2e", timeout=3,
            argv=[sys.executable, "-c", "print('Host busy'); raise SystemExit(75)"]))
        self.fp.update(R.E.test_inputs("source", self.config["checks"], None))
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertIn("Host busy", state["reason"])
        self.assertEqual(self.model_argv, [])
        self.assertEqual(state["calls"], 0)
        cache = self.runtime.parents[2] / "tests/repo-key/demo/check-receipts.json"
        self.assertEqual(set(R.read(cache, {})), {"browser"})

    def test_evidence_gap_alone_never_requests_code_repair(self):
        self.result.update(verdict="changes-required", requirements_covered=False,
                           limitations=["The hardware observation is missing."])
        self.result["criteria"][0]["status"] = "unverified"
        self.assertEqual(self.run_worker()["state"], "incomplete")
        self.result["criteria"][0]["status"] = "fail"
        self.assertEqual(self.run_worker()["state"], "changes-required")

    def test_coverage_never_credits_duplicate_or_unsupported_rows(self):
        row = self.result["criteria"][0]
        for rows in ([row, row], [dict(row, evidence="")], [], [dict(row, id="old")]):
            self.assertEqual(R.criterion_coverage(self.config, {"criteria": rows}),
                             dict(passed=[], failed=[], unverified=["AC1"]))

    def test_protected_demo_changes_scope_only_and_never_rewrites_an_incomplete_verdict(self):
        plan = dict(target=R.demo.DEMO, accepted_device_limits=R.demo.ACCEPTED,
                    acceptance_record="decision.md", limitations=[])
        self.state["review_plan"] = plan
        with patch.object(R, "release_plan", return_value=plan):
            state = self.run_worker()
            self.assertEqual(state["state"], R.demo.VERIFIED)
            self.assertIn("Review only the protected TenGays demo", self.model_argv[0][-1])
            self.assertIn(R.demo.ACCEPTED[0], (self.root / state["report"]).read_text())
            self.result["verdict"] = "incomplete"
            self.assertEqual(self.run_worker()["state"], "incomplete")
            self.result["verdict"] = "verified"
            plan["limitations"] = ["An unrelated keyboard problem"]
            self.assertEqual(self.run_worker()["state"], "incomplete")

    def test_feature_verdict_never_grants_release_or_converts_incomplete(self):
        plan = dict(target="feature", deferred_deployment=["dry-run"], limitations=["Physical installation"])
        self.state["review_plan"] = plan
        with patch.object(R, "release_plan", return_value=plan):
            state = self.run_worker()
            self.assertEqual(state["state"], "feature-reviewed")
            self.assertIn("dry-run", (self.root / state["report"]).read_text())
            self.assertIn("No demo exemptions apply", self.model_argv[0][-1])
            self.result["verdict"] = "incomplete"
            self.assertEqual(self.run_worker()["state"], "incomplete")

    def test_production_cannot_verify_over_unresolved_device_evidence(self):
        plan = dict(target="production", limitations=R.demo.ACCEPTED)
        self.state["review_plan"] = plan
        self.state["previous_result"] = dict(summary="Demo accepted missing physical evidence.")
        with patch.object(R, "release_plan", return_value=plan):
            state = self.run_worker()
            self.assertEqual(state["state"], "incomplete")
            self.assertNotIn("Review only the protected TenGays demo", self.model_argv[0][-1])
            self.assertIn("No demo exemptions apply", self.model_argv[0][-1])
            self.assertIn("Demo accepted missing physical evidence.", self.model_argv[0][-1])
            self.assertIn("Production review", (self.root/state["report"]).read_text())

    def test_parallel_failure_cannot_start_review_or_scramble_logs(self):
        first = self.config["checks"][0]
        first.update(parallel_group="isolated", argv=[sys.executable, "-c",
            "import time; time.sleep(.7); print('first')"])
        self.config["checks"].append(dict(first, id="second",
            argv=[sys.executable, "-c", "print('second'); raise SystemExit(2)"]))
        with patch.object(R.runner, "has_room", return_value=True):
            state = self.run_worker()
        self.assertEqual(state["state"], "changes-required")
        self.assertEqual([x["exit_code"] for x in state["checks"]], [0, 2])
        self.assertEqual([Path(x["log"]).name for x in state["checks"]], ["browser-1.log", "second-2.log"])
        self.assertEqual(self.model_argv, [])
        self.assertEqual(state["calls"], 0)

    def test_parallel_timeout_isolated_from_partner_and_blocks_review(self):
        first = self.config["checks"][0]
        first.update(parallel_group="isolated")
        self.config["checks"].append(dict(first, id="slow", timeout=1,
            argv=[sys.executable, "-c", "import time; time.sleep(30)"]))
        with patch.object(R.runner, "has_room", return_value=True):
            state = self.run_worker()
        self.assertEqual(state["state"], "changes-required")
        self.assertEqual([x["exit_code"] for x in state["checks"]], [0, -1])
        self.assertFalse(list(self.artifacts.glob(".active-*")))
        self.assertEqual(self.model_argv, [])

    def test_parallel_launch_error_preserves_partner_and_stops_at_barrier(self):
        first = self.config["checks"][0]
        first.update(parallel_group="isolated")
        self.config["checks"].extend([dict(first, id="bad", argv=["/no/such/runner"]),
                                      dict(first, id="later", parallel_group=None)])
        with patch.object(R.runner, "has_room", return_value=True):
            state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertEqual([x["id"] for x in state["checks"]], ["browser", "bad"])
        self.assertIn("bad", state["reason"])
        self.assertEqual(self.model_argv, [])

    def test_other_reviewers_use_same_budget_and_verdict_checks(self):
        for reviewer in ("codex", "cursor"):
            with self.subTest(reviewer=reviewer), patch.object(
                R.agents, "executable", return_value=reviewer
            ), patch.object(R, "review_env", return_value=dict(os.environ)):
                self.state.update(reviewer=reviewer, implemented_by="claude")
                state = self.run_worker()
                self.assertEqual(state["state"], "verified")
                self.assertEqual(state["calls"], 1)
                self.assertEqual(self.model_argv[-1][0], reviewer)
                state = self.run_worker(code=1)
                self.assertEqual(state["state"], "incomplete")
                self.assertEqual(state["calls"], 1)

    def test_same_or_unknown_implementer_refuses_review(self):
        for provider in R.agents.AGENTS:
            with self.assertRaisesRegex(RuntimeError, "different"):
                R.independent(provider, provider)
        with self.assertRaisesRegex(RuntimeError, "unknown"):
            R.independent("claude", None)

    def test_saved_work_provider_cannot_be_overridden(self):
        saved = (
            self.runtime.parents[2]
            / "agents"
            / self.runtime.parent.name
            / self.runtime.name
            / "work.agent"
        )
        saved.parent.mkdir(parents=True)
        saved.write_text("codex\n")
        self.assertEqual(R.implementation_agent(self.runtime), "codex")
        with self.assertRaisesRegex(RuntimeError, "disagrees"):
            R.implementation_agent(self.runtime, "cursor")

    def test_review_reuses_standalone_log_and_still_calls_the_reviewer(self):
        tests = self.runtime.parents[2] / "tests/repo-key/demo"
        self.fp.update(R.E.test_inputs("source", self.config["checks"], None))
        logs = self.root / "scratch/tests/previous"
        logs.mkdir(parents=True)
        row = R.check(self.root, self.config, "browser", logs, 1)
        R.E.Receipts(tests, self.root, self.fp, False, R.safe).publish(self.config["checks"], [row])
        with patch.object(R, "check", side_effect=AssertionError("duplicate command")):
            state = self.run_worker()
        self.assertEqual(state["state"], "verified", state["reason"])
        self.assertEqual(state["calls"], 1)
        self.assertEqual(state["checks"][0]["reused_from"], row["log"])
        self.assertEqual(state["checks"][0]["sha256"], row["sha256"])
        self.assertIn("reused from", (self.root / state["report"]).read_text())

    def test_review_history_does_not_block_further_calls(self):
        for name in R.agents.AGENTS:
            state = dict(cycle="same", calls=2, reviewer=name, state="incomplete")
            self.assertEqual(R.reserve(state, True, False), state)
            self.assertEqual(R.reserve(state, False, False), state)

    def test_unlimited_calls_still_reject_concurrent_review(self):
        for state in ('preflight', 'reviewing'):
            with self.assertRaisesRegex(RuntimeError, 'already active'):
                R.reserve(dict(cycle='same', calls=10, state=state), True, False)

    def test_subscription_review_rejects_paid_api_environment(self):
        with patch.dict(R.os.environ, {'ANTHROPIC_API_KEY':'test-key'}):
            with self.assertRaisesRegex(RuntimeError, 'subscription login'):
                R.clean_env()

    def test_passing_checks_use_bounded_sonnet_and_keep_rerun_evidence(self):
        state = self.run_worker(rerun=True)
        self.assertEqual(state["state"], "verified")
        self.assertEqual(len(state["checks"]), 2)
        self.assertNotEqual(state["checks"][0]["log"], state["checks"][1]["log"])
        argv = self.model_argv[0]
        for flag, value in (
            ("--model", "sonnet"),
            ("--effort", "medium"),
            ("--max-turns", str(R.MAX_TURNS)),
        ):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertIn("--no-session-persistence", argv)
        self.assertTrue((self.root / state["report"]).is_file())

    def test_failing_check_uses_no_claude_allowance(self):
        self.config["checks"][0]["argv"] = [sys.executable, "-c", "raise SystemExit(2)"]
        state = self.run_worker()
        self.assertEqual(state["state"], "changes-required")
        self.assertEqual(state["calls"], 0)
        self.assertEqual(self.model_argv, [])
        R.auth.assert_not_called()

    def test_source_changed_before_start_runs_nothing(self):
        R.fingerprint.return_value = dict(self.fp, digest="changed")
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertEqual(state["checks"], [])
        self.assertEqual(state["calls"], 0)

    def test_model_failure_consumes_one_call_and_never_passes(self):
        state = self.run_worker(code=1)
        self.assertEqual(state["state"], "incomplete")
        self.assertEqual(state["calls"], 1)

    def test_source_changed_during_review_is_stale(self):
        self.assertEqual(self.run_worker(mutate=True)["state"], "stale")

    def test_verdict_with_unresolved_findings_is_not_verified(self):
        self.result["findings"] = ["Missing failure-path assertion"]
        self.assertEqual(self.run_worker()["state"], "changes-required")


class BoundedProcess(unittest.TestCase):
    def test_large_text_input_does_not_need_a_command_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            text = "évidence\n" * 20000
            rc = R.process([sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                           root, root / "copy", 10, input_text=text)
            self.assertEqual(rc, 0)
            self.assertEqual((root / "copy").read_bytes(), text.encode())

    def test_timeout_cleans_marker_and_reaps_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "out.log"
            code = R.process(
                [sys.executable, "-c", "import time; time.sleep(30)"], root, log, 0.05
            )
            self.assertEqual(code, -1)
            self.assertEqual(list(root.glob(".active-*")), [])

    def test_completed_command_cannot_bypass_output_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "out.log"
            code = R.process(
                [sys.executable, "-c", 'import sys; sys.stdout.write("x" * 8100000)'],
                root,
                log,
                3,
            )
            self.assertEqual(code, -1)


class TestWorker(WorkerFixture):
    def test_real_sibling_checks_overlap_and_both_are_required(self):
        code = """import sys, time, pathlib
mine, peer = map(pathlib.Path, sys.argv[1:])
mine.touch()
for _ in range(80):
    if peer.exists(): break
    time.sleep(.025)
else: sys.exit(3)
print('passed')
"""
        self.config["checks"] = [
            dict(id=a, kind="unit", argv=[sys.executable, "-c", code, a, b],
                 timeout=4, parallel_group="independent")
            for a, b in (("one", "two"), ("two", "one"))
        ]
        with patch.object(R.runner, "has_room", return_value=True):
            state = self.run_tests()
        self.assertEqual(state["state"], "passed", state)
        self.assertEqual([x["id"] for x in state["results"]], ["one", "two"])
        self.assertEqual(state["current_ids"], [])

    def run_tests(self, fail_check=False, changed=False):
        spec = importlib.util.spec_from_file_location(
            "test_worker", Path(__file__).with_name("repo-tests.py")
        )
        T = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(T)
        runtime = self.runtime.parents[2] / "tests/repo-key/demo"
        packet = self.root / "docs/handoffs/demo"
        packet.mkdir(parents=True)
        config = copy.deepcopy(self.config)
        if fail_check:
            config["checks"][0]["argv"] = [sys.executable, "-c", "raise SystemExit(2)"]
        R.write(packet / "tests-input.json", config)
        R.write(
            runtime / "state.json",
            dict(state="queued", token="tests", fingerprint=self.fp, results=[]),
        )
        ctx = (self.root, "demo", runtime, self.runtime, packet, "repo-key")
        real_run = sp.run

        def environment(argv, **kwargs):
            if str(argv[0]).endswith("/work"):
                self.assertEqual(argv[1:], ["_herdr-env", "demo"])
                return sp.CompletedProcess(argv, 0, "{}", "")
            return real_run(argv, **kwargs)

        fingerprints = [
            self.fp,
            self.fp,
            dict(self.fp, digest="changed") if changed else self.fp,
        ]
        with patch.object(T, "context", return_value=ctx), patch.object(
            T, "fingerprint", side_effect=fingerprints
        ), patch.object(T.R, "scratch"), patch.object(
            T.R, "auth", side_effect=AssertionError("No Claude for tests")
        ), patch.object(
            sp, "run", side_effect=environment
        ), patch.dict(
            os.environ, {}, clear=False
        ), contextlib.redirect_stdout(
            io.StringIO()
        ):
            T.worker("demo", "tests")
        return R.read(runtime / "state.json")

    def test_runs_project_command_and_preserves_evidence(self):
        state = self.run_tests()
        self.assertEqual(state["state"], "passed")
        self.assertEqual(state["results"][0]["exit_code"], 0)
        self.assertTrue((self.root / state["results"][0]["log"]).is_file())

    def test_failing_project_command_is_failed(self):
        state = self.run_tests(fail_check=True)
        self.assertEqual(state["state"], "failed")
        self.assertEqual(state["results"][0]["exit_code"], 2)

    def test_changed_source_after_checks_is_stale(self):
        self.assertEqual(self.run_tests(changed=True)["state"], "stale")

class ReviewFailureDetails(WorkerFixture):
    def test_check_preserves_log_when_process_cleanup_is_denied(self):
        def denied(argv, root, log, seconds, **kwargs):
            log.write_text('37 browser tests passed; suite still running')
            raise PermissionError(1, 'Operation not permitted')
        with patch.object(R, 'process', side_effect=denied):
            result=R.check(self.root,self.config,'browser',self.artifacts,1)
        self.assertEqual(result['exit_code'],-1)
        self.assertIn('browser:',result['runner_error'])
        self.assertIn('37 browser tests',result['tail'])
        self.assertTrue((self.root/result['log']).is_file())

    def test_stale_status_keeps_original_failure(self):
        R.write(self.runtime/'state.json',dict(self.state,state='incomplete',reason='Browser timed out; cleanup denied'))
        with patch.object(R,'fingerprint',return_value={'changed':True}):
            status=R.snapshot_status(self.root,'demo',self.runtime)
        self.assertEqual(status['state'],'stale')
        self.assertIn('Browser timed out; cleanup denied',status['reason'])

    def test_early_exit_identifies_missing_rows_in_report_and_stale_status(self):
        self.result.update(verdict="incomplete", summary="Device proof missing. Patch unread.", criteria=[])
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertEqual(state["calls"], 1)
        self.assertIn("Unverified criteria: AC1", state["reason"])
        self.assertIn("Patch unread", (self.root / state["report"]).read_text())
        # Older workers only stored the summary in the structured result.
        R.write(self.runtime / "state.json", dict(state, reason=""))
        R.fingerprint.return_value = dict(self.fp, head="changed")
        status = R.snapshot_status(self.root, "demo", self.runtime)
        self.assertEqual(status["state"], "stale")
        for fragment in ("abc", "changed", "AC1", "Patch unread"):
            self.assertIn(fragment, status["reason"])

    def test_missing_rows_cannot_be_signed_off(self):
        self.result["criteria"] = []
        state = self.run_worker()
        self.assertEqual(state["state"], "incomplete")
        self.assertIn("AC1", state["reason"])

    def test_report_names_current_test_run_and_preserves_long_summary_once(self):
        path = "scratch/tests/123456789abc/browser-1.log"
        self.state["review_plan"] = {"standalone_checks": ["browser"], "logs": {path: "digest"}}
        self.result.update(verdict="incomplete", summary="Outstanding coverage " + "detail " * 100)
        with patch.object(R, "release_plan", return_value=self.state["review_plan"]):
            state = self.run_worker()
        report = (self.root / state["report"]).read_text()
        self.assertEqual(report.count("Outstanding coverage"), 1)
        self.assertIn("inputs of abc: 123456789abc.", report)
        self.assertIn(path, report)

    def test_inline_continuations_are_charged_and_sent_without_large_argv(self):
        diff = ("diff --git a/app.ts b/app.ts\n" + "+source\n" * 9000 + "+last source\n"
                + "diff --git a/tests/app.ts b/tests/app.ts\n" + "+assert\n" * 9000 + "+last test\n")
        with patch.object(R, "git", side_effect=lambda *a, **k: diff.encode() if k.get("raw") else ""):
            state = self.run_worker()
        self.assertEqual(state["state"], "verified", state["reason"])
        job = R.read(self.runtime / "job.json")
        self.assertGreater(job["included_chars"], 0)
        self.assertLessEqual(job["included_chars"], R.packet_builder.READ_CHARS // 2)
        self.assertIn("+last source", self.model_input)
        self.assertIn("+last test", self.model_input)
        self.assertEqual(self.model_argv[0][-1], "--no-session-persistence")
        with patch.object(R.packet_builder, "READ_CHARS", 32):
            self.assertEqual(R.packet_builder.include_continuations("base", self.artifacts, job["pages"]), ("base", 0))
        (self.artifacts / "tests-000001.txt").write_text("tampered")
        with self.assertRaisesRegex(RuntimeError, "changed"):
            R.packet_builder.include_continuations("base", self.artifacts, job["pages"])

    def test_large_diff_is_indexed_losslessly_in_one_bounded_review(self):
        diff = "diff --git a/one b/one\n+" + "é"*600000 + "\ndiff --git a/end b/end\n+end\n"
        with patch.object(R, "git", side_effect=lambda *a,**k: diff.encode() if k.get("raw") else "?? new.txt"):
            state = self.run_worker()
        self.assertEqual(state["state"], "verified", state["reason"])
        self.assertEqual(state["calls"], 1)
        prompt = self.model_argv[0][-1]
        self.assertLess(len(prompt.encode()), 90000)
        for name in ("a/one", "b/end", "?? new.txt", "abc", "AC1"):
            self.assertIn(name, prompt)
        self.assertEqual(diff, "".join(p.read_text() for p in sorted(self.artifacts.glob("patch-*.txt"))))
        self.assertEqual(len(R.read(self.runtime / "job.json")["pages"]), len(list(self.artifacts.glob("patch-*.txt"))))
