import unittest
from repo_tui_present import activity

class ActivityTests(unittest.TestCase):
    def test_permission_and_timestamp(self):
        row = dict(state='live', created_ms=1, status_ms=60000, status=dict(state='blocked',kind='permission'))
        self.assertEqual(activity(row,120)['kind'], 'Permission needed')
        self.assertEqual(activity(row,120)['timing'], 'Last status 1m ago')
        row['status_ms'] = None
        self.assertEqual(activity(row,120)['timing'], 'Status time unavailable')
        row['status_ms'] = 999999
        self.assertEqual(activity(row,120)['timing'], 'Status time unavailable')

    def test_health_not_loop_detection(self):
        row = dict(state='live', status_ms=1, status='working')
        self.assertEqual(activity(row,999999)['health'], 'Status available')
        self.assertEqual(activity(row,999999,'offline')['health'], 'Status unavailable')
        self.assertEqual(activity(None,100)['health'], 'No conversation')

    def test_finished_and_requested_input_are_distinct(self):
        from repo_tui_present import stream_status
        lead = dict(state="live", status=dict(state="done", kind="permission"))
        saved = dict(current="Running browser", last="Check unit passed")
        result = stream_status(lead, [dict(state="finished", status="blocked")], {}, 120)
        self.assertEqual((result["label"], result["action"]), ("Turn finished", "No input requested"))
        child = dict(state="live", status=dict(state="blocked", kind="question", msg="Use A?"))
        result = stream_status(lead, [child], saved, 120)
        self.assertEqual((result["label"], result["current"], result["last"]), ("Question", "Running browser", "Check unit passed"))
        self.assertIn("Use A?", result["action"])

    def test_saved_activity_uses_evidence_and_separates_history(self):
        import repo_operations as ops
        tests = dict(state="running", heartbeat=95, current="browser", config=dict(checks=[{}, {}]),
                     results=[dict(id="unit", exit_code=0)])
        def describe():
            return ops.stream_activity({}, {}, tests, {}, now=100)
        self.assertEqual(describe(), dict(current="Running browser", last="Check unit passed · 1/2 checks finished", action=""))
        tests.update(heartbeat=1)
        self.assertIn("Inspect", describe()["action"])
        tests.update(state="failed", results=[dict(id="unit", exit_code=-1)])
        self.assertEqual(describe(), dict(current="", last="Last test run · failed", action=""))
        checkpoint = ops.describe("checkpoint", dict(token="abc", state="saving", stage="pushing", heartbeat=99, updated=99), now=100)
        result = ops.stream_activity(checkpoint, {"head":"abc12345","token":"other"}, {}, {}, now=100)
        self.assertEqual(result["last"], "")
        self.assertIn("Pushing", result["current"])
        result = ops.stream_activity(checkpoint, {"head":"abc12345","token":"abc"}, {}, {}, now=100)
        self.assertIn("verified · abc12345", result["last"])

    def test_phone_header_reserves_a_tappable_status_and_u_opens_details(self):
        from unittest.mock import Mock
        from repo_tui_panel import Panel
        panel = Panel.__new__(Panel)
        panel.s, panel.ui, panel.dialog = Mock(), Mock(), lambda fn: fn()
        panel.s.getmaxyx.return_value = (4, 32)
        panel.s.get_wch.side_effect = ["j", "\x1b", "\x1b"]
        panel.ui.color.return_value = 0
        panel.row = dict(project_name="very-long-project", address="t1", labels={"repo-tools.stream":"long-stream"})
        panel.address = "t1"
        panel.view, panel.tab, panel.message = "panel", "home", ""
        panel.cache = {"lead": dict(state="live", status="done")}
        panel.errors, panel.buttons = {}, []
        panel.header()
        y, left, right, _ = next(x for x in panel.buttons if x[3] == "stream-status")
        self.assertTrue(y == 0 and 0 < left < right <= 32)
        panel.key("u")
        displayed = [call.args[2] for call in panel.ui.put.call_args_list]
        self.assertIn("No input requested", displayed)
        self.assertTrue(any("Last confirmed" in line for line in displayed))
        panel.key_action("stream-status")
        self.assertEqual(panel.s.get_wch.call_count, 3)
