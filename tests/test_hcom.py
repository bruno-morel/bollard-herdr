"""Launch and policy regressions. No providers, network or HCOM installation needed."""
from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

import repo_hcom as H


def load(name):
    spec = importlib.util.spec_from_file_location(name, H.HERE.with_name(name+".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StreamMessaging(unittest.TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.directory = self.base/"agents"/("a"*16)/"same"
        self.directory.mkdir(parents=True)
        self.stub = self.base/"hcom"
        self.stub.write_text("#!/bin/sh\nexit 1\n")
        self.stub.chmod(0o700)
        stack.enter_context(patch.object(H, "binary", return_value=self.stub))

    def test_environment_is_private_and_ignores_inherited_settings(self):
        with patch.dict(os.environ, HCOM_DIR="/wrong", HCOM_AUTO_APPROVE="true",
                        HCOM_RELAY_ENABLED="true", HCOM_RELAY_TOKEN="secret", HC_TERMINAL_ID="other"):
            box = H.Mailbox(self.directory, "work")
        self.assertEqual(box.env["HCOM_DIR"], str(self.directory/"hcom"))
        self.assertNotIn("HCOM_RELAY_TOKEN", box.env)
        self.assertNotIn("HC_TERMINAL_ID", box.env)
        self.assertEqual(box.env["HCOM_AUTO_APPROVE"], "false")
        self.assertEqual(box.env["HCOM_AUTO_TRUST_WORKSPACE"], "false")
        self.assertEqual(box.env["HCOM_RELAY_ENABLED"], "false")
        self.assertEqual(box.folder.stat().st_mode & 0o777, 0o700)
        text = (box.folder/"config.toml").read_text()
        for setting in ("auto_approve = false", "enabled = false", "auto_trust_workspace = false"):
            self.assertIn(setting, text)
        (box.folder/"config.env").write_text("HCOM_AUTO_APPROVE=true")
        with self.assertRaises(ValueError):
            box.run("list")
        with self.assertRaises(ValueError):
            H.Mailbox(self.directory, "studio")

    def test_unsafe_effective_settings_never_register_or_start_hooks(self):
        box = H.Mailbox(self.directory, "studio")
        effective = json.dumps(dict(H.SETTINGS, HCOM_AUTO_APPROVE="true"))
        with patch.object(box, "run", return_value=effective) as calls:
            with self.assertRaisesRegex(ValueError, "Unsafe HCOM"), box.connected():
                self.fail("unsafe participant registered")
            calls.assert_called_once_with("config", "--json")

    def test_only_the_owner_can_disconnect_or_send_to_its_helpers(self):
        work = H.Mailbox(self.directory, "work")
        studio = H.Mailbox(self.directory, "studio")
        helper = H.Mailbox(self.directory, "work", "helper-bbbbbb1234")
        for box in (work, studio, helper):
            def command(*args, name=box.name):
                if args[0] == "config":
                    return json.dumps(H.SETTINGS)
                if args[0] == "start":
                    return "[hcom:"+name+"]\n"
                if args[0] == "send":
                    return json.dumps({"delivered_to":[args[1][1:]]})
                return ""
            self.stack.enter_context(patch.object(box, "run", side_effect=command))
        with work.connected(), studio.connected(), helper.connected():
            with self.assertRaises(BlockingIOError), H.Mailbox(self.directory, "work").connected():
                self.fail("duplicate identity")
            self.assertTrue(work.online(helper.name))
            self.assertFalse(studio.online(helper.name))
            self.assertTrue(helper.online("work"))
            self.assertFalse(helper.online("studio"))
            for peer in ("all", "@work", "work", "tag:x", "other:BOX", "helper-bad", "../studio"):
                with self.assertRaises(ValueError):
                    work.call("send_note", {"peer": peer, "text": "note"})
            for action in ("kill", "run", "start", "transcript", "config", "term", "hooks"):
                with self.assertRaises(ValueError):
                    helper.call(action, {})
            text = "--file example && echo @studio"
            helper.call("send_note", {"peer":"work", "text":text})
            helper.run.assert_called_with("send", "@work", "--name", helper.name,
                                          "--intent", "inform", "--json", "--", text)
        self.assertFalse(work.online(helper.name))
        for box in (work, studio, helper):
            box.run.assert_called_with("stop", box.name)

    def test_optional_without_global_or_review_configuration(self):
        for provider in ("codex", "claude"):
            flags = H.flags(provider, self.directory, "work")
            self.assertIn("bollard_hcom", str(flags))
            self.assertNotIn("approval_mode", str(flags))
            self.assertNotIn("hooks", str(flags))
            self.assertEqual(H.flags(provider, self.directory, "review"), [])
        self.assertEqual(H.flags("cursor", self.directory, "work"), [])
        marker = self.directory/"hcom.disabled"
        marker.touch()
        self.assertEqual(H.flags("codex", self.directory, "work"), [])
        with self.assertRaises(ValueError):
            H.Mailbox(self.directory, "work")
        marker.unlink()
        self.stub.unlink()
        self.assertEqual(H.flags("codex", self.directory, "work"), [])

    def test_native_resume_keeps_conversation_and_bollard_approval(self):
        agent = load("repo-agent")
        for provider in ("codex", "claude"):
            for role in ("work", "studio"):
                with self.subTest(provider=provider, role=role), ExitStack() as stack:
                    for name, result in [("preferences", self.directory/(role+".agent")),
                                         ("context", None), ("packet", self.base), ("executable", provider)]:
                        stack.enter_context(patch.object(agent, name, return_value=result))
                    stack.enter_context(patch.dict(os.environ, {"HC_TERMINAL_ID":"example"}, clear=True))
                    stack.enter_context(patch.object(agent.shutil, "which", return_value=None))
                    launch = stack.enter_context(patch.object(agent, "run_foreground",
                                                             return_value=sp.CompletedProcess([], 0)))
                    prompt = stack.enter_context(patch.object(agent, "prompt", return_value="START"))
                    agent.run_agent(self.base, "same", role, provider, resume="saved-chat", once=True)
                    prompt.assert_not_called()
                    args = launch.call_args.args[0]
                    self.assertEqual(args[0], provider)
                    self.assertEqual(args[-1], "saved-chat")
                    self.assertIn("bollard_hcom", str(args))
                    self.assertIn(str(self.directory), str(args))
                    self.assertNotIn("HCOM_DIR", launch.call_args.kwargs["env"])
                    if provider == "codex":
                        self.assertIn("--no-daemon", args)
                        self.assertIn("hooks.PreToolUse", str(args))
                        self.assertEqual([x for x in args if "approval_mode" in x],
                                         ['mcp_servers.bollard_stream.tools.stream_command.approval_mode="approve"'])
                    else:
                        self.assertIn("--resume", args)
                        self.assertNotIn("--allowedTools", args)
                        agent.run_agent(self.base, "same", role, provider, once=True)
                        new = launch.call_args.args[0]
                        self.assertEqual(new[-2], "--")
                        self.assertTrue(new[-1].startswith("START"))

    def test_helper_uses_parent_stream_without_changing_herdr_identity(self):
        flow = load("repo-flow")
        path = self.directory/"workflow/helper-0123456789.json"
        path.parent.mkdir()
        for provider in ("codex", "claude", "cursor"):
            job = dict(root=str(self.base/"other-checkout"), agent=provider, lead_role="studio",
                       prompt="Research only", from_lead=True, kind="research")
            path.write_text(json.dumps(job))
            with patch.object(flow.A, "executable", return_value=provider), \
                 patch.object(flow.R, "review_env", return_value={}), \
                 patch.object(flow.os, "chdir"), patch.object(flow.os, "execvpe") as launch:
                flow.helper_pane(path)
                args = launch.call_args.args[1]
                if provider == "codex":
                    self.assertEqual(args[:8], [provider, "--no-daemon", "--cd", job["root"], "--sandbox",
                                                "read-only", "--ask-for-approval", "never"])
                    self.assertIn(str(self.directory), str(args[8:-1]))
                    self.assertIn(path.stem, str(args[8:-1]))
                    self.assertNotIn("approval_mode", str(args))
                else:
                    self.assertNotIn("bollard_hcom", str(args))
