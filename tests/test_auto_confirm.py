import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import shlex
import repo_stream_hc as hc
import repo_stream_shell as shell
import repo_auto_confirm as policy
import repo_stream_download as downloads

CLI = Path(policy.__file__).with_name("repo-auto-confirm")


class AutoConfirm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.main = self.base / "repo"
        self.tree = self.base / "stream"

        def git(*args):
            subprocess.run(["git", *args], cwd=self.base, check=True, capture_output=True)

        git("init", str(self.main))
        git("-C", str(self.main), "-c", "user.name=Test", "-c", "user.email=t@example.test",
            "commit", "--allow-empty", "-m", "base")
        git("-C", str(self.main), "worktree", "add", "-b", "codex/demo", str(self.tree))
        self.other = self.base / "second"
        git("-C", str(self.main), "worktree", "add", "-b", "codex/second", str(self.other))
        (self.tree / "example").write_text("first\nsecond\n")

    def switch(self, action):
        return json.loads(subprocess.check_output([str(CLI), action, "demo"], cwd=self.tree))["enabled"]

    def test_setting_is_shared_live_and_expires_with_worktree(self):
        self.assertFalse(self.switch("status"))
        with self.assertRaises(policy.Manual):
            policy.run(self.tree, "demo", ["ls"])
        self.assertTrue(self.switch("on"))
        self.assertFalse(policy.Stream(self.other, "second").enabled())
        with self.assertRaises(policy.Manual):
            policy.Stream(self.other, "demo")
        for args in (["tail", "-n", "1", "example"], ["sed", "-n", "2p", "example"],
                     ["grep", "-F", "second", "example"]):
            self.assertEqual(policy.run(self.tree, "demo", args), "second\n")
        self.assertFalse(self.switch("off"))
        self.switch("on")
        for cmd in (["worktree", "remove", "--force", str(self.tree)],
                    ["worktree", "add", str(self.tree), "codex/demo"]):
            subprocess.run(["git", "-C", str(self.main), *cmd], check=True, capture_output=True)
        self.assertFalse(self.switch("status"))

    def test_server_honors_revoke_without_restarting(self):
        proc = subprocess.Popen([str(CLI), "serve", str(self.tree), "demo"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        def rpc(method, params):
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())["result"]
        try:
            rpc("initialize", {"protocolVersion": "2025-11-25"})
            self.assertEqual([x["name"] for x in rpc("tools/list", {})["tools"]], ["stream_command"])
            params = {"name": "stream_command", "arguments": {"argv": ["head", "-1", "example"]}}
            self.assertTrue(rpc("tools/call", params)["isError"])
            self.switch("on")
            self.assertEqual(rpc("tools/call", params)["content"][0]["text"], "first\n")
            self.switch("off")
            self.assertTrue(rpc("tools/call", params)["isError"])
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)
            proc.stdout.close()

    def test_escapes_and_writes_require_manual_approval(self):
        self.switch("on")
        (self.tree / "outside").symlink_to(self.base)
        for args in (["ls", "outside"], ["ls", ".git"], ["tail", "../repo/.git/config"],
                     ["sed", "-i", "2d", "example"], ["sed", "-n", "w out", "example"],
                     ["grep", "--pre=sh", "example"], ["sh", "-c", "ps"], ["curl", "https://example.test"],
                     ["docker", "exec", "anything", "ls"], ["docker", "_health", "80", "https://host.test"]):
            with self.subTest(args=args), self.assertRaises((policy.Manual, OSError)):
                policy.run(self.tree, "demo", args)
        with self.assertRaises(policy.Manual):
            policy.run(self.tree, "demo", ["pwd"], "..")

    def test_commons_download_uses_ignored_scratch_and_reports_size(self):
        self.switch("on")
        (self.tree / ".gitignore").write_text("/scratch/\n")
        scratch = self.tree / "scratch" / "parks"
        scratch.mkdir(parents=True)
        dest = scratch / "start.html"
        url = "https://commons.wikimedia.org/wiki/File:Parc_La_Fontaine_59.jpg"
        argv = ["curl", "-fsSL", "--max-time", "18", url, "-o", "scratch/parks/start.html"]
        def response(data):
            result = io.BytesIO(data)
            result.status = 200
            return result
        with patch.object(downloads, "build_opener") as opener:
            opener.return_value.open.return_value = response(b"park")
            self.assertEqual(policy.run(self.tree, "demo", argv), "4 bytes saved to scratch/parks/start.html")
            self.assertEqual(dest.read_bytes(), b"park")
            self.assertEqual(policy.run(self.tree, "demo", ["wc", "-c", "scratch/parks/start.html"]).split()[0], "4")
            opener.return_value.open.return_value = response(b"too big")
            with patch.object(downloads, "LIMIT", 3), self.assertRaises(ValueError):
                policy.run(self.tree, "demo", argv)
            self.assertEqual(dest.read_bytes(), b"park")
            self.assertEqual(list(scratch.iterdir()), [dest])
            opener.reset_mock()
            for extra in (["--data", "x"], ["-H", "Authorization: x"], ["-k"], ["--config", "file"]):
                with self.assertRaises(ValueError):
                    policy.run(self.tree, "demo", argv + extra)
            (self.tree / "scratch" / "escape").symlink_to(self.main, target_is_directory=True)
            for bad in ("out.html", "scratch/parks/../start.html", "scratch/escape/out.png",
                        "scratch/parks/post-commit", "scratch/parks/.gitconfig"):
                with self.assertRaises((ValueError, OSError, subprocess.SubprocessError)):
                    policy.run(self.tree, "demo", argv[:-1] + [bad])
            subprocess.run(["git", "add", "-f", "scratch/parks/start.html"], cwd=self.tree, check=True)
            with self.assertRaises(subprocess.CalledProcessError):
                policy.run(self.tree, "demo", argv)
            opener.return_value.open.assert_not_called()

    def test_native_hook_matches_full_category_download_and_link_pipeline(self):
        self.switch("on")
        (self.tree / ".gitignore").write_text("/scratch/\n")
        (self.tree / "scratch").mkdir()
        url = "https://commons.wikimedia.org/wiki/Category:Parc_des_Faubourgs"
        cmd = (f"curl -fsSL --max-time 18 '{url}' -o scratch/park.html; "
               f"rg -o '{shell.LINK_PATTERN}' scratch/park.html | sort -u | head -27")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree),
                     tool_input={"command": cmd})
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        self.assertEqual(shell.intercept(dict(event, tool_name="other"), env), {})
        with patch.object(shell, "tickets", return_value=self.base), patch.object(downloads, "build_opener") as opener:
            def ticket():
                rewritten = shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"]
                executable, verb, token = shlex.split(rewritten)
                self.assertEqual((executable, verb), (str(shell.EXECUTOR), "exec"))
                return token
            token = ticket()
            opener.assert_not_called()
            data = b'href="/wiki/File:B" href="/wiki/File:A" href="/wiki/File:B"'
            response = io.BytesIO(data)
            response.status = 200
            opener.return_value.open.return_value = response
            self.assertEqual(shell.consume(token, self.tree), 'href="/wiki/File:A\nhref="/wiki/File:B\n')
            self.assertEqual((self.tree / "scratch/park.html").read_bytes(), data)
            with self.assertRaises(FileNotFoundError):
                shell.consume(token, self.tree)
            wrong = ticket()
            with self.assertRaises(policy.Manual):
                shell.consume(wrong, self.other)
            expired = ticket()
            with patch.object(shell.time, "time", return_value=10**12), self.assertRaises(policy.Manual):
                shell.consume(expired, self.tree)
            revoked = ticket()
            self.switch("off")
            with self.assertRaises(policy.Manual):
                shell.consume(revoked, self.tree)
            with self.assertRaises(policy.Manual):
                ticket()

        for bad in (cmd + "; ps", cmd + " > out", cmd.replace("sort -u", "sh"),
                    cmd.replace(" | sort", " other-file | sort"), cmd.replace("head -27", "tail -27"),
                    cmd.replace("Category:", "Special:"), cmd.replace("-fsSL", "-fsSL --upload-file x"),
                    cmd.replace(" | sort", " | tee out | sort"), "ps && python3 script.py",
                    "curl $(cat token)", "ls foo*"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                shell.parse(bad)

    def test_ordinary_safe_read_uses_stream_executor(self):
        self.switch("on")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree),
                     tool_input={"command": "sed -n '2p' example"})
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        with patch.object(shell, "tickets", return_value=self.base):
            rewritten = shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"]
            self.assertEqual(shell.consume(shlex.split(rewritten)[2], self.tree), "second\n")
            with self.assertRaises(policy.Manual):
                shell.intercept(dict(event, tool_input={"command": "sed -i '2d' example"}), env)

    def test_helper_read_and_skill_pipeline_runs_without_executing_quoted_commands(self):
        self.switch("on")
        helper = "helper-01234567-0123456789"
        command = (f"hc read --lines 110 {helper} | grep -iE 'milot|parc de kent|commons|[.][Jj][Pp][Gg]|license' "
                   "| cut -c1-200 | tail -14; hc --skill | grep -E '(retire|hc kill|hc stop|hc rm)' | head -12")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        helper_row = dict(address="ta", name=helper, parent="tb", created_ms=1, labels={
            "repo-tools.role": "helper", "repo-tools.stream": "demo", "repo-tools.parent-checkout": str(self.tree)})
        parent_row = dict(address="tb", cwd=str(self.tree), labels={
            "repo-tools.role": "work", "repo-tools.stream": "demo", "repo-tools.checkout": str(self.tree)})
        def execute(argv, cwd, **kwargs):
            self.assertEqual(argv[0], hc.HC)
            if argv[1] == "get":
                return json.dumps(parent_row if argv[2] == "tb" else helper_row)
            if argv[1:] == ["read", "--lines", "110", "ta"]:
                return "skip\nMILOT\nparc de kent\n"
            if argv[1:] == ["--skill"]:
                return "skip\nuse hc kill or hc rm to retire a helper\n"
            self.fail("Unexpected Herdr operation " + str(argv))
        with patch.object(shell, "tickets", return_value=self.base), patch.object(policy, "bounded", side_effect=execute) as calls:
            updated = shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"]
            self.assertTrue(all(call.args[0][1] == "get" for call in calls.call_args_list))
            self.assertEqual(shell.consume(shlex.split(updated)[2], self.tree),
                             "MILOT\nparc de kent\nuse hc kill or hc rm to retire a helper\n")
            parent_row["labels"]["repo-tools.checkout"] = str(self.other)
            with self.assertRaises(ValueError):
                shell.intercept(event, env)
            parent_row["labels"]["repo-tools.checkout"] = str(self.tree)
            token = shlex.split(shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"])[2]
            helper_row["labels"]["repo-tools.parent-checkout"] = str(self.other)
            calls.reset_mock()
            with self.assertRaises(ValueError):
                shell.consume(token, self.tree)
            self.assertFalse(any(call.args[0][1] == "read" for call in calls.call_args_list))

    def test_only_bounded_local_helper_reads_and_stdin_filters_are_eligible(self):
        for cmd in ("hc --skill | grep -E 'hc kill'", "hc read ta --lines 500 | head -n 2"):
            shell.parse(cmd)
        for bad in ("hc rm ta", "hc read", "hc read --lines 501 ta", "hc read --lines 1 remote/ta",
                    "hc read --lines 20 --all", "hc --skill | grep -E x /etc/passwd", "hc --skill | grep -f /etc/passwd",
                    "hc --skill | cut -c1-4 /etc/passwd", "hc --skill | head -2 /etc/passwd",
                    "hc --skill | sh", "hc --skill; hc kill ta", "hc --skill | grep $(pwd)",
                    "hc --skill | grep x > out", "hc --skill; hc --skill;", "hc --skill || hc rm ta"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                shell.parse(bad)
        self.switch("on")
        with patch.object(policy, "bounded") as execute:
            with self.assertRaises(ValueError):
                policy.run(self.tree, "demo", ["hc", "exec", "anything"])
            execute.assert_not_called()

    def test_commons_redirects_are_revalidated(self):
        redirect = downloads.CommonsRedirect()
        for bad in ("http://commons.wikimedia.org/wiki/File:test", "https://127.0.0.1/private",
                    "https://upload.wikimedia.org/wikipedia/commons/%2e%2e/private",
                    "https://commons.wikimedia.org/wiki/File:test?secret=x",
                    "https://commons.wikimedia.org.evil.test/wiki/File:test"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                redirect.redirect_request(None, None, 302, "", {}, bad)
        downloads.check_url("https://upload.wikimedia.org/wikipedia/commons/4/4d/Example.jpg")

    def test_docker_uses_local_socket_and_project_only(self):
        stream = policy.Stream(self.tree, "demo")
        calls = []
        own, other = "a" * 64, "b" * 64
        def execute(argv, cwd):
            self.assertEqual(argv[1], "--host")
            self.assertTrue(argv[2].startswith("unix://"))
            args = argv[3:]
            calls.append(args)
            if args[0] == "ps": return own + "\n"
            if args[:2] == ["container", "inspect"]: return own if args[-1] == "ours" else other
            return ""
        with patch.object(os, "access", return_value=True), patch.object(Path, "is_socket", return_value=True):
            def docker(args):
                return policy.docker_command(stream, self.tree, args, execute)
            for args in (["run", "-v", "/:/host", "image"], ["run", "--privileged", "image"],
                         ["compose", "exec", "svc", "ls"], ["compose", "down", "-v"],
                         ["system", "prune"], ["volume", "prune"], ["rm", "other"]):
                with self.subTest(args=args), self.assertRaises(policy.Manual):
                    docker(args)
            self.assertFalse(any(x[0] == "rm" for x in calls))
            docker(["rm", "-f", "ours"])
            self.assertEqual(calls[-1], ["rm", "-f", own])
            docker(["compose", "down"])
            self.assertIn(["stop", "--time", "5", own], calls)
            docker(["image", "prune"])
            for args in (a for a in calls if "prune" in a or a[0] == "ps"):
                self.assertIn("label=com.docker.compose.project=" + stream.project, args)
            docker(["run", "--rm", "alpine", "echo", "ok"])
            self.assertIn("--network=none", calls[-1])
            self.assertIn("--pull=never", calls[-1])
