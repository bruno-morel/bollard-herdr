import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import shlex
import repo_stream_pipeline as pipeline
import repo_stream_hc as hc
import repo_helper_retire as retirement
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

    def preflight(self, command):
        plan = pipeline.parse(command)
        return pipeline.evaluate(plan, policy.Stream(self.tree, "demo"), self.tree, check_only=True)

    def test_only_private_login_account_setting_enables_new_streams(self):
        setting = self.base / ".config/bollard/auto-confirm-new"
        setting.parent.mkdir(parents=True)
        with patch.dict(os.environ, HOME=str(self.base)), patch.object(policy.pwd, "getpwuid") as account:
            account.return_value.pw_dir = str(self.base)
            self.assertFalse(policy.new_stream_default())
            setting.write_bytes(b"1\n")
            setting.chmod(0o600)
            self.assertTrue(policy.new_stream_default())
            with patch.dict(os.environ, HOME=str(self.tree)):
                self.assertFalse(policy.new_stream_default())
            setting.chmod(0o644)
            self.assertFalse(policy.new_stream_default())
            setting.chmod(0o600)
            setting.write_bytes(b"1\nextra")
            self.assertFalse(policy.new_stream_default())
            other = setting.with_name("other")
            setting.rename(other)
            other.write_bytes(b"1\n")
            setting.symlink_to(other)
            self.assertFalse(policy.new_stream_default())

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
        commons_links = 'href="/wiki/File:[^"]+'
        cmd = (f"curl -fsSL --max-time 18 '{url}' -o scratch/park.html; "
               f"rg -o '{commons_links}' scratch/park.html | sort -u | head -27")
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

        self.switch("on")
        for bad in (cmd + "; rm example", cmd + " > out", cmd.replace("sort -u", "sh"),
                    cmd.replace(" | sort", " /etc/passwd | sort"), cmd.replace("head -27", "tail -f"),
                    cmd.replace("Category:", "Special:"), cmd.replace("-fsSL", "-fsSL --upload-file x"),
                    cmd.replace(" | sort", " | tee out | sort"), "ps && python3 script.py",
                    "curl $(cat token)", "ls foo*"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preflight(bad)

    def test_flickr_downloads_and_bounded_loop_as_one_request(self):
        self.switch("on")
        (self.tree / ".gitignore").write_text("/scratch/\n")
        folder = self.tree / "scratch/parks"
        folder.mkdir(parents=True)
        (folder / "fa0.html").write_text("https://creativecommons.org/zero")
        calls = [f"curl -fsSL --max-time 20 'https://www.flickr.com/photos/artist/{i}' -o scratch/parks/fa{i}.html"
                 for i in (1, 2)]
        command = "; ".join(calls) + (
            r"""; for x in scratch/parks/fa?.html; do rg -o 'https://creativecommons.org/[^" <>]+|https://live.staticflickr.com/[^" <>]+\.jpg' "$x" | sort -u | head -8 | cut -c1-155; done""")
        def response(i):
            data = f'https://live.staticflickr.com/p/{i}.jpg https://creativecommons.org/by'.encode()
            page = io.BytesIO(data)
            page.status = 200
            return page
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        with patch.object(downloads, "build_opener") as opener, patch.object(shell, "tickets", return_value=self.base):
            decision = shell.intercept(event, env)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "allow")
            token = shlex.split(decision["updatedInput"]["command"])[2]
            for bad in (command + "; rm example", command.replace("sort -u", "sort -o example"),
                        command.replace("for x in scratch", "for x in ../scratch"),
                        command.replace('do rg', 'do sh'), command.replace("www.flickr.com", "www.flickr.com.invalid"),
                        command.replace('cut -c1-155', 'cut -c1-155 /etc/passwd')):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.preflight(bad)
            opener.assert_not_called()
            self.assertFalse((folder / "fa1.html").exists())
            opener.return_value.open.side_effect = [response(1), response(2)]
            output = shell.consume(token, self.tree)
            self.assertEqual(output.splitlines(), ["https://creativecommons.org/zero",
                "https://creativecommons.org/by", "https://live.staticflickr.com/p/1.jpg",
                "https://creativecommons.org/by", "https://live.staticflickr.com/p/2.jpg"])
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_hook_handles_checkout_path_with_different_case(self):
        alias = self.tree.with_name(self.tree.name.swapcase())
        if not alias.exists() or not alias.samefile(self.tree):
            self.skipTest("Requires a case-insensitive volume")
        self.switch("on")
        folder = self.tree / "nested"
        folder.mkdir()
        (folder / "data").write_text("test\n")
        stream = policy.Stream(alias, "demo")
        plan = pipeline.parse("head -1 data | sort -u")
        self.assertEqual(pipeline.evaluate(plan, stream, alias / "nested", check_only=False), "test\n")

    def test_safe_commands_compose_and_unsafe_short_circuited_branches_still_decline(self):
        self.switch("on")
        stream = policy.Stream(self.tree, "demo")
        command = "grep -F absent example && ls; grep -F absent example || head -1 example | sort -u; pwd | head -1"
        plan = pipeline.parse(command)
        self.preflight(command)
        output = pipeline.evaluate(plan, stream, self.tree, check_only=False)
        self.assertEqual(output.splitlines(), ["first", str(self.tree.resolve())])
        self.preflight("ps | head -1")
        self.preflight("pwd &&\n ls;\n head -1 example |\n sort -u;")
        self.switch("off")
        with self.assertRaises(policy.Manual):
            self.preflight("rg -o first example | sort")
        self.switch("on")
        for bad in ("pwd || sed -i '2d' example", "ls && curl --data x https://example.test",
                    "head -1 example | sh", "for x in example; do ls; docker exec other id; done",
                    'for x in /etc/passwd; do head -1 "$x"; done'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preflight(bad)

    def test_git_read_hook_runs_the_whole_checked_chain(self):
        self.switch("on")
        subprocess.run(["git", "add", "example"], cwd=self.tree, check=True)
        command = "git --no-pager log -n 1 --oneline | head -1; git ls; git status --short"
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        with patch.object(shell, "tickets", return_value=self.base):
            decision = shell.intercept(event, env)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "allow")
            output = shell.consume(shlex.split(decision["updatedInput"]["command"])[2], self.tree)
        self.assertIn("base\nexample\nA  example", output)
        for args in (["diff", "--cached", "--stat"], ["branch", "--show-current"],
                     ["show", "--no-patch", "--oneline", "HEAD"], ["ls-tree", "--name-only", "HEAD"],
                     ["rev-parse", "--short", "HEAD"], ["ls-files", "--stage", "--", "example"]):
            expected = subprocess.check_output(["git", *args], cwd=self.tree, text=True)
            self.assertEqual(policy.run(self.tree, "demo", ["git", *args]), expected)

    def test_large_git_listing_filters_the_whole_result(self):
        self.switch("on")
        for n in range(800):
            (self.tree / (f"file-{n:04d}-" + "a" * 88)).touch()
        subprocess.run(["git", "add", "--all"], cwd=self.tree, check=True)
        stream = policy.Stream(self.tree, "demo")
        plan = pipeline.parse("git ls | wc -l")
        self.assertEqual(pipeline.evaluate(plan, stream, self.tree, check_only=False).strip(), "801")
        self.assertTrue(policy.run(self.tree, "demo", ["git", "ls"]).endswith("[output limit reached]"))

    def test_git_reads_keep_the_subdirectory_and_stream_identity(self):
        self.switch("on")
        folder = self.tree / "docs"
        folder.mkdir()
        (folder / "guide.md").touch()
        subprocess.run(["git", "add", "docs/guide.md"], cwd=self.tree, check=True)
        self.assertEqual(policy.run(self.tree, "demo", ["git", "ls-files"], "docs"), "guide.md\n")
        nested = self.tree / "nested"
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        with self.assertRaises(ValueError):
            policy.run(self.tree, "demo", ["git", "log"], "nested", check_only=True)
        self.switch("off")
        with self.assertRaises(ValueError):
            self.preflight("git log")

    def test_git_reads_reject_writes_configuration_and_unchecked_aliases(self):
        self.switch("on")
        for command in ("git log --output=example", "git ls-files --recurse-submodules", "git branch new",
                        "git diff --no-index /etc/hosts example", "git log --ext-diff", "git status -- ../repo",
                        "git -c color.ui=always log", "git -C ../repo log", "git show HEAD:example",
                        "git log --oneline && git reset --hard", "git fetch", "git push", "git clean -fd"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.preflight(command)
        subprocess.run(["git", "config", "alias.ls", "status --short"], cwd=self.tree, check=True)
        with self.assertRaises(ValueError):
            self.preflight("git ls")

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

    def test_status_read_from_opted_in_peer_through_shell_hook(self):
        self.switch("on")
        stream = policy.Stream(self.tree, "demo")
        subprocess.run([str(CLI), "on", "second"], cwd=self.other, check=True, capture_output=True)
        peer = policy.Stream(self.other, "second")
        labels = {"repo-tools.repo": stream.repo_key, "repo-tools.stream": "second",
                  "repo-tools.role": "work", "repo-tools.checkout": str(self.other)}
        row = dict(address="tab", created_ms=123, state="live", cwd=str(self.other), labels=labels,
                   argv=[str(Path(hc.HC).with_name("work")), "_herdr-pane", "second"])
        command = "hc read tab | tail -c 1500"
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        screen = "start" + "x" * 1490 + " complete\n"
        revoke_during_read = False

        def execute(argv, cwd, **kwargs):
            if argv == [hc.HC, "get", "tab", "--json"]:
                return json.dumps(row)
            self.assertEqual(argv, [hc.HC, "read", "--lines", "0", "tab"])
            if revoke_during_read:
                peer.marker.unlink()
            return screen

        with patch.object(shell, "tickets", return_value=self.base), patch.object(policy, "bounded", side_effect=execute):
            decision = shell.intercept(event, env)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "allow")
            token = shlex.split(decision["updatedInput"]["command"])[2]
            self.assertEqual(shell.consume(token, self.tree), screen[-1500:])
            for bad in ("hc read --lines 10 tab", command + "; hc send tab hi", "hc read tab | tail -c 1500 /etc/passwd"):
                with self.subTest(cmd=bad), self.assertRaises(ValueError):
                    self.preflight(bad)
            for change in ({"parent": "t2"}, {"argv": ["/bin/sh"]}, {"cwd": str(self.main)},
                           {"labels": {**labels, "repo-tools.repo": "another"}}):
                with self.subTest(change=change), patch.dict(row, change), self.assertRaises(ValueError):
                    self.preflight(command)
            revoke_during_read = True
            with self.assertRaises(ValueError):
                policy.run(self.tree, "demo", ["hc", "read", "tab"])
            with self.assertRaises(ValueError):
                self.preflight(command)

    def test_only_bounded_local_helper_reads_and_stdin_filters_are_eligible(self):
        for cmd in ("hc --skill | grep -E 'hc kill'", "hc read ta --lines 500 | head -n 2"):
            pipeline.parse(cmd)
        self.switch("on")
        for bad in ("hc rm ta", "hc read", "hc read --lines 501 ta", "hc read --lines 1 remote/ta",
                    "hc read --lines 20 --all", "hc --skill | grep -E x /etc/passwd", "hc --skill | grep -f /etc/passwd",
                    "hc --skill | cut -c1-4 /etc/passwd", "hc --skill | head -2 /etc/passwd",
                    "hc --skill | sh", "hc --skill; hc kill ta", "hc --skill | grep $(pwd)",
                    "hc --skill | grep x > out", "hc --skill;; hc --skill", "hc --skill || hc rm ta"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preflight(bad)
        self.switch("on")
        with patch.object(policy, "bounded") as execute:
            with self.assertRaises(ValueError):
                policy.run(self.tree, "demo", ["hc", "exec", "anything"])
            execute.assert_not_called()

    def research_helper(self):
        self.switch("on")
        stream = policy.Stream(self.tree, "demo")
        token, parent, address = "abcdef0123", "t1", "t2"
        name = f"helper-{stream.repo_key[:8]}-{token}"
        hc_path = self.base.resolve() / ".local/bin/hc"
        job = self.base.resolve() / ".local/state/repo-tools/agents" / stream.repo_key / "demo/workflow" / f"helper-{token}.json"
        job.parent.mkdir(parents=True)
        job.write_text(json.dumps(dict(kind="research", agent="codex", root=str(self.tree), branch="codex/demo",
                                       parent=parent, from_lead=True)))
        labels = {"repo-tools.repo": stream.repo_key, "repo-tools.stream": "demo", "repo-tools.checkout": str(self.tree)}
        lead = dict(address=parent, cwd=str(self.tree), labels={**labels, "repo-tools.role": "work"})
        argv = ["codex", "--no-daemon", "--cd", str(self.tree), "--sandbox", "read-only", "--ask-for-approval", "never"]
        row = dict(address=address, name=name, created_ms=123, parent=parent, cwd=str(self.tree), state="live",
                   reported=True, turn=1, pid=123, rm=False, status_ms=15, status=dict(app="codex", state="idle"),
                   foreground=dict(name="codex", pid=123, argv=argv),
                   argv=["python3", str(hc_path.with_name("repo-flow.py")), "_helper", str(job)],
                   labels={**labels, "repo-tools.role": "helper", "repo-tools.parent-checkout": str(self.tree)})
        active = []
        actions = []

        def command(argv, cwd, **_):
            self.assertEqual(argv[0], str(hc_path))
            args = argv[1:]
            if args[0] == "get":
                return json.dumps(lead if args[1] == parent else row)
            if args == ["ls", "--json"]:
                return json.dumps(dict(terminals=active))
            actions.append(args)
            if args == ["send", "--if", "idle", address, "/exit"]:
                row.update(state="finished", reason="exited", pid=None, foreground=None)
            elif args == ["rm", address]:
                self.assertEqual(row["state"], "finished")
            else:
                self.fail(str(args))
            return "{}"

        for module in (hc, retirement):
            self.enter_patch(patch.object(module, "HC", str(hc_path)))
        self.enter_patch(patch.object(shell, "bounded", side_effect=command))
        self.enter_patch(patch.object(shell, "tickets", return_value=self.base))
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree),
                     tool_input={"command": f"hc kill {name}; hc rm {name}"})
        env = dict(HC_TERMINAL_ID=parent, BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        return event, env, row, active, actions, job

    def enter_patch(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def test_retire_only_named_completed_research_helper(self):
        event, env, row, active, actions, job = self.research_helper()
        event["tool_input"]["command"] += "; head -1 example"
        make_ticket = lambda: shlex.split(shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"])[2]
        token = make_ticket()
        self.assertEqual(actions, [])
        self.assertIn(row["name"], shell.consume(token, self.tree))
        self.assertEqual(actions, [["send", "--if", "idle", "t2", "/exit"], ["rm", "t2"]])
        with self.assertRaises(FileNotFoundError):
            shell.consume(token, self.tree)
        actions.clear()
        shell.consume(make_ticket(), self.tree)
        self.assertEqual(actions, [["rm", "t2"]])

    def test_retirement_refuses_unsafe_targets_and_stale_tickets(self):
        event, env, row, active, actions, job = self.research_helper()
        def preview():
            return shlex.split(shell.intercept(event, env)["hookSpecificOutput"]["updatedInput"]["command"])[2]
        for overrides in (dict(turn=0), dict(reported=False), dict(status={"app": "codex", "state": "working"}),
                          dict(status={"app": "codex", "state": "blocked"}), dict(parent="t3"), dict(cwd=str(self.other))):
            with self.subTest(overrides=overrides), patch.dict(row, overrides), self.assertRaises(ValueError):
                preview()
        with patch.dict(env, HC_TERMINAL_ID="t3"), self.assertRaises(ValueError):
            preview()
        active.append(dict(address="t3", parent="t2"))
        with self.assertRaises(ValueError):
            preview()
        active.clear()
        for overrides in (dict(turn=2), dict(created_ms=124), dict(status_ms=16)):
            token = preview()
            with patch.dict(row, overrides), self.assertRaises(ValueError):
                shell.consume(token, self.tree)
        token = preview()
        self.switch("off")
        with self.assertRaises(ValueError):
            shell.consume(token, self.tree)
        self.switch("on")
        job.write_text(json.dumps({**json.loads(job.read_text()), "kind": "code"}))
        with self.assertRaises(ValueError):
            preview()
        name = row["name"]
        for bad in (f"hc kill {name}", f"hc kill {name}; hc rm t3", f"hc kill t2; hc rm t2",
                    f"hc kill {name}; hc rm {name}; sh", f"hc kill {name} | hc rm {name}"):
            with self.assertRaises(ValueError):
                self.preflight(bad)
        self.assertEqual(actions, [])

    def test_commons_redirects_are_revalidated(self):
        redirect = downloads.ResearchRedirect()
        for bad in ("http://commons.wikimedia.org/wiki/File:test", "https://127.0.0.1/private",
                    "https://upload.wikimedia.org/wikipedia/commons/%2e%2e/private",
                    "https://commons.wikimedia.org/wiki/File:test?secret=x",
                    "https://commons.wikimedia.org.evil.test/wiki/File:test"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                redirect.redirect_request(None, None, 302, "", {}, bad)
        downloads.check_url("https://upload.wikimedia.org/wikipedia/commons/4/4d/Example.jpg")

    def test_compose_profile_service_list_uses_stream_hook_and_isolated_config(self):
        self.switch("on")
        for file in ("compose.yaml", "compose.override.yaml"):
            (self.tree / file).write_text("services: {}")
        command = "docker compose --profile deployment config --services"
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        with patch.object(os, "access", return_value=True), patch.object(shell, "tickets", return_value=self.base), \
             patch.object(policy, "bounded", return_value="demo-deploy\n") as execute:
            decision = shell.intercept(event, env)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "allow")
            execute.assert_not_called()
            self.assertEqual(shell.consume(shlex.split(decision["updatedInput"]["command"])[2], self.tree), "demo-deploy\n")
            argv = execute.call_args.args[0]
            self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
            self.assertEqual(argv[-8:], ["-f", str(self.tree.resolve() / "compose.yaml"), "-f",
                str(self.tree.resolve() / "compose.override.yaml"), "--profile", "deployment", "config", "--services"])
            self.assertEqual(execute.call_args.kwargs["env"]["HOME"], "/var/empty")
            for bad in ("docker compose -p another ps", "docker compose config --output example",
                        "docker compose -f ../repo/.git/config config", command + "; docker compose exec demo sh"):
                with self.subTest(command=bad), self.assertRaises(ValueError):
                    self.preflight(bad)

    def test_compose_inspection_and_existing_service_lifecycle(self):
        stream = policy.Stream(self.tree, "demo")
        calls = []
        container = "a" * 64
        def execute(argv, cwd):
            args = argv[3:]
            calls.append(args)
            if args[0] == "ps":
                self.assertIn("label=com.docker.compose.project=" + stream.project, args)
                return "web\n" if "Label" in args[-1] else container
            if args[0] == "compose":
                self.assertEqual(args[args.index("-p") + 1], stream.project)
                model = json.loads(Path(args[args.index("-f") + 1]).read_text())
                self.assertEqual(model["services"], {"web": {"image": "scratch"}})
            return ""
        with patch.object(os, "access", return_value=True), patch.object(Path, "is_socket", return_value=True):
            for args in (["logs", "--tail=20", "web"], ["ps", "--format", "json"], ["port", "web", "80"]):
                policy.docker_command(stream, self.tree, ["compose", *args], execute)
                self.assertIn(args[0], calls[-1])
            policy.docker_command(stream, self.tree, ["compose", "pause", "web"], execute)
            self.assertIn("label=com.docker.compose.service=web", calls[-2])
            self.assertIn("status=running", calls[-2])
            self.assertEqual(calls[-1], ["pause", container])

    def test_named_container_and_process_listing_in_one_hook(self):
        self.switch("on")
        command = ("docker ps --filter name=nav-map-123 --format '{{.Names}} {{.Status}}'; "
                   "ps -Ao pid,etime,command | grep '[t]ests/tooling/check-navigation-map.py' | cut -c1-215")
        env = dict(BOLLARD_AUTO_CONFIRM_ROOT=str(self.tree), BOLLARD_AUTO_CONFIRM_STREAM="demo")
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.tree), tool_input={"command": command})
        process = "123 00:05 tests/tooling/check-navigation-map.py"

        def listing(argv, cwd, **limits):
            if argv[0] == "/bin/ps":
                self.assertEqual(argv[1:], ["-Ao", "pid,etime,command"])
                self.assertEqual(limits, {"max_bytes": pipeline.MAX_DATA, "require_complete": True})
                return "another process\n" * 5000 + process + "\n"
            self.assertEqual(argv[1], "--host")
            self.assertTrue(argv[2].startswith("unix://"))
            self.assertEqual(argv[3:], ["ps", "--filter", "name=nav-map-123", "--format", "{{.Names}} {{.Status}}"])
            return "nav-map-123-browser Up 5 seconds\n"

        with patch.object(os, "access", return_value=True), patch.object(Path, "is_socket", return_value=True), \
             patch.object(shell, "tickets", return_value=self.base), patch.object(policy, "bounded", side_effect=listing) as execute:
            decision = shell.intercept(event, env)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "allow")
            execute.assert_not_called()
            output = shell.consume(shlex.split(decision["updatedInput"]["command"])[2], self.tree)
            self.assertEqual(output.splitlines(), ["nav-map-123-browser Up 5 seconds", process])
            self.assertEqual(execute.call_count, 2)
            for suffix in ("; docker exec other id", "; kill 123", " | sh"):
                with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                    self.preflight(command + suffix)

    def test_container_listing_scope_and_process_columns(self):
        self.switch("on")
        stream = policy.Stream(self.tree, "demo")
        with patch.object(os, "access", return_value=True), patch.object(Path, "is_socket", return_value=True), \
             patch.object(policy, "bounded", return_value="") as execute:
            for query in (["ps"], ["ps", "-a"], ["ps", "--filter=status=running", "--format=json"]):
                policy.run(self.tree, "demo", ["docker", *query])
                self.assertIn("label=com.docker.compose.project=" + stream.project, execute.call_args.args[0])
            policy.run(self.tree, "demo", ["docker", "container", "ls", "-aq", "-f", "name=nav-map-123"])
            self.assertEqual(execute.call_args.args[0][3:], ["ps", "-aq", "--filter", "name=nav-map-123"])
            for cmd in ("docker ps --filter 'name=.*'", "docker ps --host tcp://remote",
                        "docker ps --filter=label=com.docker.compose.project=another",
                        "docker ps --format", "ps -Ao pid,invalid", "ps -E -Ao pid,command"):
                with self.subTest(cmd=cmd), self.assertRaises(ValueError):
                    self.preflight(cmd)
            self.preflight("ps -A -o pid,ppid,etime,command")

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
