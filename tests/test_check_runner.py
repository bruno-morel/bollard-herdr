"""Exercise scheduling and admission without Docker, agents or real reviews."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import repo_check_runner as runner
import repo_test_progress


def step(name, group):
    return dict(id=name, kind="unit", argv=["test", name], parallel_group=group)


class Scheduling(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "stream"
        self.root.mkdir()
        env = patch.dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name, BOLLARD_CHECK_JOBS="2")
        env.start()
        self.addCleanup(env.stop)

    def test_batches_respect_barriers_and_recheck_capacity(self):
        checks = [step(str(i), g) for i, g in enumerate(("a", "a", "a", "b", None, "a", "a", "a"))]
        receipts = Mock()
        receipts.lookup.side_effect = lambda c, *_: dict(id="4", exit_code=0) if c["id"] == "4" else None
        coordinator = threading.get_ident()
        events, results = [], []

        def progress(active, waiting):
            self.assertEqual(threading.get_ident(), coordinator)
            if active:
                events.append(active)

        def execute(c, number, tick):
            self.assertEqual(number, int(c["id"]) + 1)
            return dict(id=c["id"], exit_code=0)

        with patch.object(runner, "has_room", side_effect=[True, False, True]):
            runner.run(self.root, checks, receipts, self.root, results, execute, progress, Mock(), review=True)
        self.assertEqual([e for e in events if len(e)==2], [["0", "1"], ["6", "7"]])
        self.assertIn(["5"], events)
        self.assertEqual([r["id"] for r in results], list("01234567"))
        self.assertEqual([c.args[0] for c in receipts.invalidate.call_args_list], list("0123567"))

    def test_stop_drains_the_current_pair_and_preserves_passes(self):
        checks = [step(name, "unit") for name in ("a", "b", "c")]
        for stop, expected in ((True, ["a", "b"]), (False, ["a", "b", "c"])):
            receipts = Mock()
            receipts.lookup.return_value = None
            results, saved = [], []
            def execute(c, serial, tick):
                return dict(id=c["id"], exit_code=int(c["id"] == "a"))
            with patch.object(runner, "has_room", return_value=True):
                runner.run(self.root, checks, receipts, self.root, results, execute, Mock(), Mock(),
                           review=False, stop_on_failure=stop,
                           checkpoint=lambda c, row: saved.append(c["id"]))
            self.assertEqual([row["id"] for row in results], expected)
            self.assertEqual(sorted(saved), expected[1:])
            self.assertEqual([c.args[0] for c in receipts.invalidate.call_args_list], expected)

    def test_no_capacity_or_bad_result_cannot_turn_into_success(self):
        checks = [step("a", "lint"), step("b", "lint")]
        receipts = Mock()
        receipts.lookup.return_value = None
        launch = Mock(return_value={})
        with patch.object(runner, "host_slot", side_effect=RuntimeError("busy")), self.assertRaisesRegex(RuntimeError, "busy"):
            runner.run(self.root, checks, receipts, self.root, [], launch, Mock(), Mock(), review=True)
        launch.assert_not_called()
        receipts.invalidate.assert_not_called()
        with patch.object(runner, "has_room", return_value=True), self.assertRaisesRegex(RuntimeError, "Invalid check result"):
            runner.run(self.root, checks, receipts, self.root, [], launch, Mock(), Mock(), review=True)

    def test_unmarked_serial_and_pinned_runner_requires_exact_match(self):
        check = dict(id="one", kind="e2e", argv=["python3", "browser.py", "--spec", "one"])
        script = self.root/"browser.py"
        script.write_text("pass")
        config = self.root.parent/"bollard/parallel-runner.json"
        config.parent.mkdir()
        self.assertIsNone(runner.group_for(self.root, check))
        config.write_text(json.dumps(dict(version=1, worktrees=str(self.root.parent), script="browser.py",
                                          sha256=hashlib.sha256(script.read_bytes()).hexdigest())))
        self.assertEqual(runner.groups(self.root, [check, check]), [[0, 1]])
        for change in (dict(kind="static"), dict(cwd="tests"), dict(parallel_group=None),
                       dict(argv=["python3", "-c", "pass"]), dict(argv=["python3", "../browser.py"])):
            self.assertIsNone(runner.group_for(self.root, dict(check, **change)))
        script.write_text("changed")
        self.assertIsNone(runner.group_for(self.root, check))
        config.write_text("{")
        self.assertIsNone(runner.group_for(self.root, check))

    def test_capacity_guard_rejects_pressure_throttle_load_and_unknowns(self):
        pair = [step("a","lint"), step("b","lint")]
        normal = "6\n68719476736\n1"
        full = "CPU_Scheduler_Limit = 100\nCPU_Speed_Limit = 100"
        with patch.object(sys, "platform", "darwin"), patch.object(os, "getloadavg", return_value=(1,1,1)) as load:
            with patch.object(runner, "_read", side_effect=[normal, full]):
                self.assertTrue(runner.has_room(pair))
            for readings in ([normal[:-1]+"2"], [normal, full.replace("100","80")],
                             ["unavailable"], [OSError("no stats")], [normal,""]):
                with patch.object(runner, "_read", side_effect=readings):
                    self.assertFalse(runner.has_room(pair))
            load.return_value = (5,1,1)
            with patch.object(runner, "_read", side_effect=[normal, full]):
                self.assertFalse(runner.has_room(pair))
            with patch.dict(os.environ, BOLLARD_CHECK_JOBS="1"), patch.object(runner, "_read") as read:
                self.assertFalse(runner.has_room(pair))
                read.assert_not_called()

    def test_serial_browser_defers_under_load_without_holding_the_slot(self):
        check = dict(id="grid", kind="e2e", argv=["python3", "tests/tooling/check-navigation-map.py"])
        cache, perform, validate, notify = Mock(), Mock(), Mock(), Mock()
        cache.lookup.return_value = None
        perform.return_value = dict(id="grid", exit_code=0)
        def pause(seconds):
            self.assertGreater(seconds, 0)
            cache.invalidate.assert_not_called()
            perform.assert_not_called()
            with runner.host_slot(timeout=.2):
                pass
        with patch.object(runner, "pressure", side_effect=["host busy", None], create=True), \
                patch("time.sleep", side_effect=pause) as sleep:
            runner.run(self.root, [check], cache, self.root, [], perform, Mock(), Mock(),
                       review=False, stream="demo", validate=validate, on_queue=notify)
        sleep.assert_called_once()
        validate.assert_called_once()
        perform.assert_called_once()
        self.assertEqual(notify.call_args.args[0]["blocker"], "host busy")

    def test_busy_browser_never_consumes_a_check_or_infinite_retries(self):
        check = dict(id="grid", kind="e2e", argv=["python3", "tests/tooling/check-navigation-map.py"])
        cache, perform = Mock(), Mock()
        cache.lookup.return_value = None
        with patch.object(runner, "pressure", return_value="host busy", create=True), \
                patch("time.sleep"), self.assertRaisesRegex(RuntimeError, "host busy"):
            runner.run(self.root,[check],cache,self.root,[],perform,Mock(),Mock(),review=True)
        cache.invalidate.assert_not_called()
        perform.assert_not_called()

    def test_retry_only_the_simulator_admission_race_once(self):
        check = dict(id="bollard-ios-safari", kind="e2e", argv=["python3", "repo_ios_simulator.py"])
        busy = dict(id=check["id"], exit_code=75, runner_error=runner.SAFARI_BUSY, log="first.log")
        passed = dict(id=check["id"], exit_code=0, log="second.log")
        for first, second, attempts in [(busy, passed, 2), (busy, busy, 2),
                                       (dict(busy, runner_error="Timed out"), passed, 1),
                                       (dict(busy, exit_code=1), passed, 1)]:
            cache, perform, validate, checkpoint = Mock(), Mock(), Mock(), Mock()
            cache.lookup.return_value = None
            perform.side_effect = [first.copy(), second.copy()]
            results = []
            with patch.object(runner, "pressure", return_value=None), patch("time.sleep") as sleep:
                runner.run(self.root, [check], cache, self.root, results, perform, Mock(), Mock(),
                           review=False, stream="demo", validate=validate, checkpoint=checkpoint)
            self.assertEqual(perform.call_count, attempts)
            self.assertEqual(sleep.call_count, attempts - 1)
            self.assertEqual(validate.call_count, attempts - 1)
            self.assertEqual(checkpoint.call_count, int(attempts == 2 and second == passed))
            self.assertEqual(len(results), 1)
            if attempts == 2:
                self.assertEqual(perform.call_args.args[1], "retry-1")
                self.assertEqual(results[0]["deferred_attempt"]["log"], "first.log")
                self.assertEqual(results[0]["exit_code"], second["exit_code"])

    def test_changed_inputs_after_pressure_wait_do_not_launch(self):
        cache, perform = Mock(), Mock()
        cache.lookup.return_value = None
        with patch.object(runner, "pressure", side_effect=["busy", None]), patch("time.sleep"), \
                self.assertRaisesRegex(RuntimeError, "changed inputs"):
            runner.run(self.root, [step("grid", None)], cache, self.root, [], perform, Mock(), Mock(),
                       review=True, validate=Mock(side_effect=RuntimeError("changed inputs")))
        cache.invalidate.assert_not_called()
        perform.assert_not_called()

    def test_single_browser_admission(self):
        check = dict(id="grid", argv=["python3", "tests/tooling/check-navigation-map.py"])
        with patch.object(sys, "platform", "darwin"), patch.object(os, "getloadavg", return_value=(1,1,1)) as load:
            for readings, expected in [(["12 1", "CPU_Speed_Limit = 100"], None),
                                       (["12 2"], "macOS memory pressure"),
                                       (["12 1", "CPU_Scheduler_Limit = 60"], "CPU throttling"),
                                       ([OSError()], "host capacity data unavailable")]:
                with patch.object(runner, "_read", side_effect=readings):
                    self.assertEqual(runner.pressure([check]), expected)
            load.return_value = (12, 1, 1)
            with patch.object(runner, "_read", return_value="12 1"):
                self.assertEqual(runner.pressure([check]), "high host load")
                self.assertIsNone(runner.pressure([step("lint", None)]))

    def test_docker_headroom_is_required_for_heavy_pairs(self):
        for stats, allowed in (("0.1% 500MiB / 40GiB\n1% 1.2GiB / 40GiB", True),
                               ("150% 3GiB\n190% 4GiB", False), ("5% 38GiB", False),
                               ("unreadable", False), (subprocess.TimeoutExpired("docker",4), False)):
            with patch.object(sys, "platform", "darwin"), patch.object(os, "getloadavg", return_value=(1,1,1)), \
                 patch.object(runner, "_read", side_effect=["6 68719476736 1",
                     "CPU_Scheduler_Limit = 100\nCPU_Speed_Limit = 100", "9 50512871424", stats]):
                self.assertEqual(runner.has_room([dict(kind="e2e",argv=["test"])]*2), allowed)

    def test_lock_excludes_other_process_and_releases_after_error(self):
        script = """from repo_check_runner import host_slot
try:
    with host_slot(lambda: print("waiting"), timeout=.1): print("acquired")
except RuntimeError: print("busy")
"""
        def compete():
            return subprocess.check_output([sys.executable, "-c", script], text=True).splitlines()
        with self.assertRaisesRegex(RuntimeError, "worker failed"):
            with runner.host_slot():
                self.assertEqual(compete(), ["waiting", "busy"])
                raise RuntimeError("worker failed")
        self.assertEqual(compete(), ["acquired"])

    def test_progress_counts_dual_and_legacy_execution(self):
        state = dict(state="running", checks=[{}, {}, {}], current="a", current_ids=["a","b"])
        summary = repo_test_progress.view(state)
        self.assertEqual((summary["running"],summary["unrun"],summary["detail"]), (2,1,"a, b"))
        state.pop("current_ids")
        self.assertEqual(repo_test_progress.view(state)["running"], 1)
