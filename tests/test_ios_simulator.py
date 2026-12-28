"""Simulator admission, scope and cleanup without real Docker or Apple devices."""
import json
import queue
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import repo_ios_simulator as ios
import repo_evidence as evidence
from repo_ios_observations import observations


class IOSChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "app"
        self.docs = self.root / "docs/handoffs/demo"
        self.docs.mkdir(parents=True)
        self.profile = dict(worktrees=str(self.root.parent), template="known", runtime="ios", tenant="tengays")
        self.config = {"version": 1, "checks": [dict(id=str(i), argv=["true"], kind="unit") for i in range(8)]}
        self.plan = self.docs / "validation-plan.json"

    def effective(self):
        with patch.object(ios, "settings", return_value=self.profile):
            return ios.configure(self.root, "demo", self.config, lambda root, path: root / path)

    def test_relevance_respects_project_boundary_and_never_mutates_authored_checks(self):
        self.assertEqual(self.effective(), self.config)
        (self.docs / "acceptance.md").write_text("Check iPhone guidance")
        checks = self.effective()["checks"]
        self.assertEqual(len(checks), 9)
        self.assertEqual(checks[-1]["id"], ios.CHECK)
        self.assertEqual(checks[-1]["argv"][-2:], ["demo", "tengays"])
        self.assertEqual(checks[:-1], self.config["checks"])
        self.plan.write_text('{"change_type":"documentation"}')
        self.assertEqual(self.effective(), self.config)
        self.plan.write_text('{"ios_simulator":"tenlez"}')
        self.assertEqual(self.effective()["checks"][-1]["argv"][-1], "tenlez")
        self.profile["worktrees"] = "/different/project"
        self.assertEqual(self.effective(), self.config)

    def test_alias_of_worktree_parent_is_accepted_but_not_another_directory(self):
        base = self.root.parent
        alias = base / "alternate-spelling"
        alias.symlink_to(base, target_is_directory=True)
        self.profile["worktrees"] = str(alias)
        self.plan.write_text('{"scope":"PWA installation"}')
        self.assertTrue(ios.configured_checkout(self.root, self.profile))
        self.assertEqual(self.effective()["checks"][-1]["id"], ios.CHECK)
        other = base / "different"
        other.mkdir()
        self.assertFalse(ios.configured_checkout(other / "app", self.profile))

    def test_invalid_target_and_reserved_id_fail_closed(self):
        self.plan.write_text('{"ios_simulator":"https://example.invalid"}')
        with self.assertRaisesRegex(RuntimeError, "supported web tenant"):
            self.effective()
        self.config["checks"][0]["id"] = ios.CHECK
        with self.assertRaisesRegex(RuntimeError, "Reserved"):
            self.effective()

    def test_template_change_invalidates_only_simulator_receipt(self):
        self.plan.write_text('{"scope":"PWA installation"}')
        def keys():
            return evidence.test_inputs("same", self.effective()["checks"], None)["inputs"]
        before = keys()
        self.profile["template"] = "new"
        after = keys()
        self.assertEqual([k for k in before if before[k] != after[k]], [ios.CHECK])

    def test_launcher_python_does_not_change_safari_command(self):
        self.plan.write_text('{"scope":"iPhone checks"}')
        before = self.effective()["checks"][-1]
        with patch.object(ios.sys, "executable", "/another/homebrew/python3"):
            self.assertEqual(before, self.effective()["checks"][-1])
        self.assertEqual(before["argv"][:2], ["/usr/bin/python3", "-I"])

    def test_no_green_result_for_an_empty_or_failed_response(self):
        for value in (None, {}, {"ok": 1}, {"ok": True, "width": 300},
                      {"ok": False, "message": "wrong tenant"}, {"ok": True, "width": 0, "height": 700, "inset": 0}):
            with self.assertRaises(RuntimeError):
                ios.verify(value)

    def test_busy_template_never_touched_and_failed_boot_discards_only_clone(self):
        device = dict(name="Bollard iOS clean template 123", udid="known",
                      state="Booted", deviceTypeIdentifier="iPhone")
        clone = "00000000-0000-4000-8000-000000000001"
        def simulate(action, *args, **kw):
            if action == "list":
                return json.dumps({"devices": {"ios": [device]}})
            if action == "clone":
                return clone
            if action == "bootstatus":
                raise RuntimeError("boot failure")
        server = MagicMock()
        with patch.object(ios, "sim", side_effect=simulate) as call, \
                patch.object(ios, "server_for", return_value=server), patch.object(ios.signal, "alarm"):
            with self.assertRaisesRegex(RuntimeError, "in use"):
                ios.exercise(self.root, "tengays", self.profile)
            self.assertEqual(call.call_count, 1)
            device["state"] = "Shutdown"
            with self.assertRaisesRegex(RuntimeError, "boot failure"):
                ios.exercise(self.root, "tengays", self.profile)
            self.assertEqual([c.args for c in call.call_args_list[-2:]], [("shutdown", clone), ("delete", clone)])


class SupplementalProbe(unittest.TestCase):
    def test_only_changes_count_and_repeat_reports_cannot_extend_wait(self):
        reports = queue.Queue()
        for index, width in enumerate([402, 402, 874, 874, 402]):
            reports.put(dict(event="grid", time=index, width=width, error=index == 3))
        reports.put(dict(event="done"))
        self.assertEqual([s.get("time") for s in observations(reports)], [0, 2, 3, 4, None])
        for t in range(20):
            reports.put(dict(event="grid", time=t, width=402))
        clock = iter(range(100))
        self.assertEqual(len(list(observations(reports, timeout=10, idle=4, clock=lambda: next(clock)))), 1)
        self.assertGreater(reports.qsize(), 10)
