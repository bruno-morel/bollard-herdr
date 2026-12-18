import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import repo_shutdown as shutdown


class IdleLeadShutdown(unittest.TestCase):
    def test_preview_and_close_only_the_same_idle_conversation(self):
        root = Path.cwd()
        row = dict(address="t2", name="studio-sample", state="live", parent=None, keep=True,
                   cwd=str(root), pid=22, turn=3, created_ms=40, status_ms=50,
                   argv=["python3", str(shutdown.BIN / "repo_herdr.py"), "_pane", "studio", "sample"],
                   foreground={"name": "codex", "pid": 33}, status={"state": "idle", "app": "codex"},
                   labels={"repo-tools.role": "studio", "repo-tools.agent": "codex", "repo-tools.repo": "key",
                           "repo-tools.stream": "sample", "repo-tools.checkout": str(root)})
        backend = Mock(side_effect=lambda op, *args: {"terminals": [row]} if op == "ls" else row)
        candidates = []
        self.assertEqual(shutdown.terminal_owners(root, "sample", "key", "t1", backend, finished=candidates), [])
        self.assertEqual([x["name"] for x in candidates], ["Studio · idle conversation"])
        tickets = [x["ticket"] for x in candidates]
        for change in ({"turn": 4}, {"created_ms": 41}, {"status_ms": 51}, {"argv": ["/bin/sh"]},
                       {"status": {"state": "working", "app": "codex"}},
                       {"status": {"state": "idle", "app": "codex", "kind": "approval"}},
                       {"labels": {**row["labels"], "repo-tools.stream": "another"}}):
            with self.subTest(change=change), patch.dict(row, change), self.assertRaises(RuntimeError):
                shutdown.exit_terminals(root, "sample", "key", "t1", tickets, backend)
        self.assertTrue(all(call.args[0] in ("get", "ls") for call in backend.call_args_list))
        with patch.object(shutdown, "at_close_menu", return_value=True), patch.object(shutdown, "exit_menu") as close:
            shutdown.exit_terminals(root, "sample", "key", "t1", tickets, backend)
            backend.assert_any_call("send", "--if", "idle", "t2", "/exit")
            close.assert_called_once_with("t2", backend)
