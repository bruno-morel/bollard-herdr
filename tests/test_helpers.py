"""Helper ownership and launch contracts; no models or Herdr processes run."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "helper_flow", Path(__file__).with_name("repo-flow.py")
)
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)


class Helpers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.lead = {
            "address": "t1",
            "state": "live",
            "labels": {"repo-tools.role": "work", "herdr.space": "demo"},
        }
        self.rows = [self.lead]
        self.args = SimpleNamespace(
            stream="demo",
            scope="Inspect failures",
            agent="codex",
            role="work",
            kind="research",
            preview=False,
        )
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(
            patch.object(
                F, "context", return_value=(self.root, "demo", self.runtime, "key")
            )
        )
        self.stack.enter_context(patch.object(F.A, "checkout", return_value=self.root))
        self.stack.enter_context(
            patch.object(F, "details", side_effect=lambda *a: (self.root, self.rows))
        )
        self.stack.enter_context(patch.object(F.A, "git", return_value="base"))
        self.stack.enter_context(
            patch.object(F.A, "executable", return_value="/fake/agent")
        )
        self.packet = self.stack.enter_context(
            patch.object(F.C, "prepare", return_value=None)
        )
        self.command = self.stack.enter_context(patch.object(F, "command"))

    def test_research_helper_keeps_parent_and_read_only_instructions(self):
        F.helper(self.args)
        argv = self.command.call_args.args[0]
        self.assertEqual(argv[argv.index("--parent") + 1], "t1")
        self.assertIn("--keep", argv)
        self.assertIn("--outlive-parent", argv)
        job = json.loads(next(self.runtime.glob("helper-*.json")).read_text())
        self.assertEqual(job["root"], str(self.root))
        self.assertEqual(job["parent"], "t1")
        self.assertIn("Do not modify any files", job["prompt"])
        self.assertEqual(self.command.call_count, 1)  # no worktree or Docker commands

    def test_unknown_provider_is_rejected(self):
        self.args.agent = "unknown"
        with self.assertRaisesRegex(RuntimeError, "Choose"):
            F.helper(self.args)
        self.command.assert_not_called()

    def test_missing_or_ambiguous_lead_prevents_launch(self):
        cases = [
            [],
            [self.lead, dict(self.lead, address="t2")],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                self.rows = rows
                with self.assertRaises(RuntimeError):
                    F.helper(self.args)
                self.command.assert_not_called()
                self.assertFalse(list(self.runtime.glob("helper-*.json")))

    def automatic(self):
        self.args.from_lead, self.args.agent = True, None
        self.stack.enter_context(patch.dict(F.os.environ, {"HC_TERMINAL_ID": "t1"}))
        self.stack.enter_context(patch.object(F.R, "resolve", return_value=(self.root, "demo", self.root / "review")))
        self.auth = self.stack.enter_context(patch.object(F.R, "reviewer_readiness", return_value={"ready": True}))

    def test_two_distinct_children_one_parent_and_a_retry_reuses_scope(self):
        self.automatic()
        self.lead["labels"]["repo-tools.agent"] = "cursor"
        F.helper(self.args)
        def labels():
            argv = self.command.call_args.args[0]
            self.assertNotIn("--outlive-parent", argv)
            self.assertNotIn("--keep", argv)
            self.assertEqual(argv[argv.index("--parent") + 1], "t1")
            return dict(argv[i+1].split("=", 1) for i,x in enumerate(argv) if x == "--label")
        first = labels()
        self.rows.append(dict(state="live", parent="t1", address="t2", labels=first))
        self.args.scope = " inspect   FAILURES "
        with self.assertRaisesRegex(RuntimeError, "already open"):
            F.helper(self.args)
        self.args.scope = "Check acceptance criteria"
        F.helper(self.args)
        self.assertNotEqual(first["repo-tools.helper-scope"], labels()["repo-tools.helper-scope"])
        self.assertEqual(first["repo-tools.agent"], "cursor")
        self.assertEqual(self.command.call_count, 2)

    def test_only_lead_can_delegate_with_verified_account(self):
        self.automatic()
        self.args.kind = "code"
        with patch.dict(F.os.environ, {"HC_TERMINAL_ID": "t77"}), self.assertRaisesRegex(RuntimeError, "assigned lead"):
            F.helper(self.args)
        self.auth.return_value = {"ready": False, "message": "Subscription unavailable"}
        with self.assertRaisesRegex(RuntimeError, "No child was started"):
            F.helper(self.args)
        self.command.assert_not_called()
        self.assertFalse(list(self.runtime.glob("helper-*.json")))

    def test_parallel_code_children_use_disjoint_worktrees_at_the_lead_checkpoint(self):
        self.automatic()
        self.args.kind = "code"
        self.stack.enter_context(patch.object(F.H, "trees", return_value=[{"worktree": str(self.root)}]))
        self.stack.enter_context(patch.object(F.A, "git", side_effect=lambda _, *a: "" if a[0] == "status" else "recorded-tip"))
        for scope in ("Implement parser", "Implement independent exporter"):
            self.args.scope = scope
            F.helper(self.args)
        children = [F.read(p) for p in self.runtime.glob("helper-*.json")]
        self.assertEqual(len(children), 2)
        self.assertEqual(len({j["root"] for j in children}), 2)
        self.assertEqual(len({j["branch"] for j in children}), 2)
        for j in children:
            self.assertNotEqual(j["root"], str(self.root))
            self.assertEqual((j["base"], j["parent"]), ("recorded-tip", "t1"))
            self.assertIn("Do not change the parent checkout", j["prompt"])

    def test_automatic_child_is_leaf_and_does_not_leave_an_idle_shell(self):
        self.automatic()
        self.lead["labels"]["repo-tools.agent"] = "claude"
        F.helper(self.args)
        self.auth.assert_called_once_with("codex")
        path = next(self.runtime.glob("helper-*.json"))
        self.assertIn("Do not spawn agents", F.read(path)["prompt"])
        with patch.object(F.R, "review_env", return_value={}), patch.object(F.os, "chdir") as cd, patch.object(F.os, "execvpe") as agent, patch.object(F.os, "execv") as shell:
            F.helper_pane(path)
            cd.assert_called_once_with(self.root)
            binary, argv, env = agent.call_args.args
            self.assertEqual((binary, env), ("/fake/agent", {}))
            self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
            shell.assert_not_called()

    def test_guided_delegation_respects_phase_pause_and_ready_receipt(self):
        self.automatic()
        def state(action, phase, kind="research"):
            self.args.kind = kind
            F.write(self.runtime / "state.json", dict(action=action, state=phase, token="test", step=1, lead="t1"))
        for action, phase in [("prepare", "preparing"), ("implement", "implementing"), ("implement", "fixing")]:
            state(action, phase)
            F.helper(self.args)
        for action, phase, kind in [("prepare", "preparing", "code"), ("implement", "reviewing", "research")]:
            state(action, phase, kind)
            with self.assertRaisesRegex(RuntimeError, "current implementation/review"):
                F.helper(self.args)
        state("implement", "implementing")
        pause = self.runtime / "pause-test"
        pause.touch()
        with self.assertRaisesRegex(RuntimeError, "Paused"):
            F.helper(self.args)
        pause.unlink()
        F.write(self.runtime / "ready-test.json", {"step": 1})
        with self.assertRaisesRegex(RuntimeError, "already been submitted"):
            F.helper(self.args)
        self.assertEqual(self.command.call_count, 3)

    def test_ready_waits_for_children_including_ones_still_starting(self):
        self.automatic()
        F.write(self.runtime / "state.json", dict(token="test", step=1, lead="t1", state="implementing"))
        self.args.token, self.args.step = "test", 1
        row = dict(state="live", labels={"repo-tools.role": "helper"}, turn=0)
        self.rows.append(row)
        for status in ("blocked", "working", "idle", "error", "unrecognized"):
            row["status"] = {"state": status}
            with self.assertRaisesRegex(RuntimeError, "before review"):
                F.ready(self.args)
            self.assertFalse((self.runtime / "ready-test.json").exists())
        row.update(turn=1)
        for state in ("idle", "done"):
            row["status"] = {"state": state}
            self.assertFalse(F.unfinished_helper(row))

    def test_changed_pane_parent_refuses_launch(self):
        self.packet.return_value = {"scope": "Inspect", "evidence": {"parent": "t9"}}
        with self.assertRaisesRegex(RuntimeError, "pane lead changed"):
            F.helper(self.args)
        self.command.assert_not_called()

    def test_active_workflow_refuses_helper(self):
        F.write(self.runtime / "state.json", {"state": next(iter(F.ACTIVE))})
        with self.assertRaisesRegex(RuntimeError, "current implementation/review"):
            F.helper(self.args)
        self.command.assert_not_called()

    def test_coding_helper_refuses_dirty_parent_without_stashing(self):
        self.args.kind = "code"
        with self.assertRaisesRegex(RuntimeError, "Commit the lead checkout"):
            F.helper(self.args)
        self.command.assert_not_called()

    def test_research_agent_launch_uses_restricted_mode_and_keeps_shell(self):
        for agent in ("codex", "claude", "cursor"):
            with self.subTest(agent=agent):
                path = self.runtime / "job.json"
                F.write(
                    path,
                    {
                        "agent": agent,
                        "kind": "research",
                        "root": str(self.root),
                        "prompt": "Inspect only",
                    },
                )
                with patch.object(F.sp, "run") as run, patch.object(
                    F.os, "chdir"
                ), patch.object(F.os, "execv") as shell:
                    F.helper_pane(path)
                argv = run.call_args.args[0]
                if agent == "codex":
                    self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
                    self.assertEqual(
                        argv[argv.index("--ask-for-approval") + 1], "never"
                    )
                elif agent == "claude":
                    self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep")
                    self.assertIn("--strict-mcp-config", argv)
                else:
                    self.assertEqual(argv[argv.index("--mode") + 1], "ask")
                self.assertEqual(argv[-1], "Inspect only")
                shell.assert_called_once_with("/bin/zsh", ["zsh", "-l"])
