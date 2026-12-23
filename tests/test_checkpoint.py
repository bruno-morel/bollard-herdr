import contextlib, hashlib, importlib.util, io, json, os, subprocess as sp, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "checkpoint", Path(__file__).with_name("repo-new-conversation.py")
)
N = importlib.util.module_from_spec(spec)
spec.loader.exec_module(N)


class Checkpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.remote = self.base / "remote.git"
        self.run_git("init", "-q")
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.com")
        self.run_git("checkout", "-qb", "codex/sample")
        sp.run(["git", "init", "--bare", "-q", str(self.remote)], check=True)
        self.run_git("remote", "add", "origin", str(self.remote))
        self.packet = self.root / "docs/handoffs/sample"
        self.packet.mkdir(parents=True)
        (self.packet / "context.md").write_text(
            "Current task and next steps\nCheckpoint: abc123\n"
        )
        (self.root / "code.txt").write_text("work in progress")
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "checkpoint")
        self.run_git("push", "-qu", "origin", "codex/sample")
        self.job = dict(
            token="abc123",
            target="t1",
            state="saving",
            destination=N.push_destination(self.root, "sample"),
        )
        self.review = self.base / "state/repo-tools/review/key/sample"
        self.flow = self.base / "flow"
        self.ctx = (self.root, "sample", self.review, self.packet, "key")

    def tearDown(self):
        self.tmp.cleanup()

    def run_git(self, *a):
        return (
            sp.check_output(["git", "-C", str(self.root), *a], stderr=sp.STDOUT)
            .decode()
            .strip()
        )

    def test_shutdown_recognizes_checkout_by_directory_identity(self):
        alias = self.base / "other-spelling"
        alias.symlink_to(self.root, target_is_directory=True)
        ctx = (alias, *self.ctx[1:])
        with patch.object(N, "paths", return_value=(ctx, self.flow)), patch.object(
            N.Path, "cwd", return_value=self.root
        ), patch.object(sys, "argv", ["checkpoint", "sample", "--close-preview", "--target", "t1"]), patch.object(
            N.shutdown, "compose_env", return_value=None
        ), patch.object(N, "hc", return_value={"terminals": [
            {"address": "t1", "cwd": str(self.root)},
            {"address": "t2", "name": "studio", "cwd": str(self.packet)},
            {"address": "t3", "name": "helper", "cwd": str(self.root)},
            {"address": "t4", "cwd": str(self.base)},
        ]}), contextlib.redirect_stdout(io.StringIO()) as out:
            N.main()
            self.assertEqual(json.loads(out.getvalue())["other_terminals"], ["studio (t2)", "helper (t3)"])
        for args in (["--close-preview"], ["--close-stream", "--confirm"]):
            with patch.object(N, "paths", return_value=(ctx, self.flow)), patch.object(
                N.Path, "cwd", return_value=self.base
            ), patch.object(sys, "argv", ["checkpoint", "sample", *args]), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    N.main()

    def test_recovered_supervisor_is_bound_to_stream_foreground_and_shell(self):
        S = N.shutdown
        labels = {"repo-tools.repo":"key", "repo-tools.role":"work", "repo-tools.stream":"sample",
                  "repo-tools.agent":"codex", "repo-tools.checkout":str(self.root)}
        row = dict(address="t1", pid=10, turn=1, created_ms=12, keep=True, state="live", cwd=str(self.root),
                   foreground={"pid":30}, argv=["/bin/zsh","-l"], labels=labels)
        cmd = f"/usr/bin/python3 {S.BIN}/repo_herdr.py _pane work sample --mode resume --resume-id 12345678-1234-1234-1234-123456789abc --agent codex"
        def tree(fg=30):
            return {10:(1,10,fg,"ttys1","/bin/zsh -l"), 20:(10,20,fg,"ttys1",cmd),
                    30:(20,30,fg,"ttys1","codex")}
        good = tree()
        with patch.object(S,"_process_tree",return_value=good):
            self.assertTrue(S.managed_lead(row,self.root,"work","sample"))
            self.assertFalse(S.managed_lead(row,self.root,"work","other"))
            self.assertFalse(S.managed_lead(row,self.root,"studio","sample"))
            self.assertFalse(S.managed_lead(dict(row,keep=False),self.root,"work","sample"))
        for danger in [good | {20:(10,20,30,"ttys1","/bin/echo "+cmd)},
                       good | {30:(1,30,30,"ttys1","codex")},
                       good | {40:(10,40,30,"ttys1","editor")}]:
            with patch.object(S,"_process_tree",return_value=danger):
                self.assertFalse(S.managed_lead(row,self.root,"work","sample"))

        row["foreground"] = {"pid":20}
        menu = tree(20)
        del menu[30]
        calls = []
        def backend(command, *args):
            calls.append((command,*args))
            if command == "get": return dict(row)
            if command == "keep": row["keep"] = False
            if command == "keys":
                if 20 in menu:
                    del menu[20]
                    menu[10] = (1,10,10,"ttys1","/bin/zsh -l")
                    row["foreground"] = {"pid":10}
                else: row["state"] = "finished"
        with patch.object(S,"_process_tree",return_value=menu), patch.object(S,"agent_running",return_value=False), patch.object(
            S,"run",return_value="n / new: START NEW conversation\nChoice:"
        ), patch.object(S.time,"sleep"):
            self.assertTrue(S.at_close_menu(row,self.root,"sample","key"))
            self.assertEqual(S.parked_menu(row,self.root,"sample","key",None),"menu:t1:10:1")
            S.exit_menu("t1",backend)
            self.assertEqual(calls.count(("keys","t1","ctrl+d")),2)
            self.assertIn(("rm","t1"),calls)

    def test_worker_identifies_itself_when_list_omits_labels(self):
        row = {"address": "t9", "cwd": str(self.root)}
        with patch.dict(os.environ, HC_TERMINAL_ID="t9"):
            for kind, expected in (("checkpoint", []), ("helper", ["t9"])):
                def hc(*args):
                    return {"terminals": [row]} if args == ("ls",) else {"labels": {"repo-tools.kind": kind}}
                self.assertEqual(N.shutdown.terminal_owners(self.root, "sample", "key", None, hc), expected)

    def test_finished_helpers_are_previewed_and_rechecked_before_exit(self):
        row = dict(address="t2", pid=12, turn=4, cwd=str(self.root), parent="t1", name="docs",
                   state="live", status={"app":"codex", "state":"done"}, argv=["codex"],
                   foreground={"pid":12, "name":"codex"})
        active = dict(row, address="t3", name="active", status={"app":"codex", "state":"working"})
        rows = {"t2":row, "t3":active}
        calls = []
        def backend(command, *args):
            calls.append((command, *args))
            if command == "ls": return {"terminals": list(rows.values())}
            if command == "get": return rows[args[0]]
            if command == "send": del rows[args[0]]
        candidates = []
        self.assertEqual(N.shutdown.terminal_owners(self.root, "sample", "key", "t1", backend, finished=candidates), ["active (t3)"])
        self.assertEqual(candidates, [dict(name="docs", ticket="t2:12:4")])
        for changes in [dict(parent="t9"), dict(turn=5), dict(status={"state":"working"}), dict(cwd="/"), dict(keep=True)]:
            rows["t2"] = dict(row, **changes)
            with self.assertRaisesRegex(RuntimeError, "changed"):
                N.shutdown.exit_terminals(self.root, "sample", "key", "t1", ["t2:12:4"], backend)
        self.assertFalse(any(op[0] == "send" for op in calls))
        rows["t2"] = row
        N.shutdown.exit_terminals(self.root, "sample", "key", "t1", ["t2:12:4"], backend)
        self.assertIn(("send", "t2", "/exit"), calls)
        self.assertIn(("rm", "t2"), calls)
        self.assertIn("t3", rows)

    def test_parked_role_menu_is_offered_then_rechecked_at_close(self):
        row = dict(address="t2", pid=12, turn=4, state="live", cwd=str(self.root),
                   foreground={"pid":12,"argv":["python3","repo_herdr.py","_pane","studio","sample"]},
                   argv=["python3","repo_herdr.py","_pane","studio","sample"],
                   labels={"repo-tools.repo":"key","repo-tools.stream":"sample",
                           "repo-tools.role":"studio","repo-tools.checkout":str(self.root)})
        calls = []
        def backend(command, *args):
            calls.append((command, *args))
            if command == "ls": return {"terminals":[row]}
            if command == "get": return row
            if command == "keys": row["state"] = "finished"
        candidates = []
        with patch.object(N.shutdown, "agent_running", return_value=False) as running, patch.object(
            N.shutdown, "run", return_value="n / new: START NEW conversation\nChoice:"
        ) as screen:
            self.assertEqual(N.shutdown.terminal_owners(self.root,"sample","key","t1",backend,finished=candidates), [])
            tickets = [item["ticket"] for item in candidates]
            self.assertEqual(tickets, ["menu:t2:12:4"])
            for field, changed in (("turn",5), ("cwd",str(self.base)), ("foreground",{"pid":99})):
                with patch.dict(row,{field:changed}), self.assertRaisesRegex(RuntimeError,"changed"):
                    N.shutdown.exit_terminals(self.root,"sample","key","t1",tickets,backend)
            running.return_value = True
            with self.assertRaisesRegex(RuntimeError,"changed"):
                N.shutdown.exit_terminals(self.root,"sample","key","t1",tickets,backend)
            running.return_value = False
            screen.return_value += " s\n$"
            with self.assertRaisesRegex(RuntimeError,"changed"):
                N.shutdown.exit_terminals(self.root,"sample","key","t1",tickets,backend)
            self.assertFalse(any(call[0] in ("keep","keys","rm") for call in calls))
            screen.return_value = "n / new: START NEW conversation\nChoice:"
            N.shutdown.exit_terminals(self.root,"sample","key","t1",tickets,backend)
            self.assertIn(("keep","t2","--off"),calls)
            self.assertIn(("keys","t2","ctrl+d"),calls)
            self.assertIn(("rm","t2"),calls)

    def test_close_button_preview_and_confirm_with_two_kept_shells(self):
        rows, procs, calls = {}, {}, []
        stream = "sample"
        for pid, role in ((11, "work"), (12, "studio")):
            a = "t" + str(pid)
            rows[a] = dict(address=a, keep=True, state="live", argv=["/bin/zsh","-l"], turn=3,
                           pid=pid, created_ms=42, cwd=str(self.root), foreground={
                               "pid":pid, "argv":["/bin/zsh","-l"], "cwd":str(self.root)},
                           labels={"repo-tools.repo":"key","repo-tools.role":role,"repo-tools.stream":stream,
                                   "repo-tools.checkout":str(self.root),"repo-tools.agent":"codex"})
            procs[pid] = (1,pid,pid,"ttys"+str(pid),"/bin/zsh -l")
        def backend(cmd,*args):
            calls.append((cmd,*args))
            if cmd == "ls": return {"terminals":[r.copy() for r in rows.values()
                                                 if "--all" in args or r["state"]=="live"]}
            row = rows[args[0]]
            if cmd == "get": return row.copy()
            if cmd == "keys": row["state"]="finished"
            if cmd == "rm": del rows[args[0]]
            if cmd == "keep": row["keep"]="--off" not in args
        def cli(*args):
            with patch.object(sys,"argv",["close",stream,*args]), contextlib.redirect_stdout(io.StringIO()) as output:
                N.main()
                return json.loads(output.getvalue())
        def start(root, stream, job):
            self.assertIsNone(job["target"])
            N.worker(argparse.Namespace(worker=job["token"]),self.ctx,self.flow)
        import argparse
        with patch.object(N,"paths",return_value=(self.ctx,self.flow)), patch.object(N.Path,"cwd",return_value=self.root), patch.object(
            N,"hc",side_effect=backend), patch.object(N.shutdown,"_process_tree",return_value=procs), patch.object(
            N.shutdown,"compose_env",return_value=None), patch.object(N.shutdown.repo_sessions,"listing",return_value={}), patch.object(
            N,"launch_worker",side_effect=start):
            plan = cli("--close-preview","--target","t11")
            self.assertEqual(plan["shell_target"], "t11")
            self.assertEqual(plan["other_terminals"], [])
            tickets = [h["ticket"] for h in plan["helpers"]]
            self.assertEqual(tickets, ["shell:t11:11:42:3","shell:t12:12:42:3"])
            self.assertFalse(any(op[0] in ("keep","keys","rm") for op in calls))
            # A background job and a different checkout must block; no inputs are sent.
            shell = rows["t11"]
            for field, value in (("parent","t1"), ("status",{"state":"blocked"}), ("cwd",str(self.base))):
                with patch.dict(shell,{field:value}):
                    self.assertIsNone(N.shutdown.empty_shell_ticket(shell,self.root,stream,"key"))
            with patch.dict(procs,{99:(11,99,11,"ttys11","worker")}):
                with self.assertRaisesRegex(RuntimeError,"changed"):
                    N.shutdown.exit_terminals(self.root,stream,"key",None,tickets,backend)
            self.assertFalse(any(op[0] in ("keep","keys","rm") for op in calls))
            def starts_job(cmd,*args):
                result = backend(cmd,*args)
                if cmd == "keep" and "--off" in args:
                    procs[99] = (11,99,99,"ttys11","new agent")
                return result
            with self.assertRaisesRegex(RuntimeError,"no longer empty"):
                N.shutdown.exit_terminals(self.root,stream,"key",None,tickets,starts_job)
            self.assertTrue(rows["t11"]["keep"])
            self.assertFalse(any(op[0] in ("keys","rm") for op in calls))
            del procs[99]
            cli("--close-stream","--confirm",*[arg for t in tickets for arg in ("--helper",t)])
            self.assertEqual(N.R.read(self.flow/"new-chat.json")["state"],"closed")
            self.assertFalse(rows)
            self.assertEqual([cmd for cmd in calls if cmd[0]=="keys"],[("keys","t11","ctrl+d"),("keys","t12","ctrl+d")])

    def test_container_left_after_compose_down_requires_project_and_checkout(self):
        cid = "a"*64
        env = {"COMPOSE_PROJECT_NAME":"project"}
        mounts = [{"Type":"bind", "Source":str(self.root/"packages")}]
        labels = {"com.docker.compose.project":"project", "com.docker.compose.service":"web"}
        calls, remaining = [], [cid]
        def docker(root,*args,**kwargs):
            calls.append(args)
            if args[1]=="ps": return "\n".join(remaining)
            if args[1]=="inspect": return json.dumps([{"Id":cid,"Config":{"Labels":labels},"Mounts":mounts}])
            if args[1]=="rm": remaining.remove(args[-1])
            return ""
        with patch.object(N.shutdown,"run",side_effect=docker):
            for unsafe in (patch.dict(labels,{"com.docker.compose.project":"other"}),
                           patch.dict(mounts[0],{"Source":str(self.base/"another")})):
                with unsafe,self.assertRaisesRegex(RuntimeError,"could not be tied"):
                    N.shutdown.down_project(self.root,env)
            self.assertFalse(any(call[1] in ("stop","rm") for call in calls))
            N.shutdown.down_project(self.root,env)
            self.assertIn(("docker","stop",cid),calls)
            self.assertIn(("docker","rm","--volumes",cid),calls)
            self.assertFalse(remaining)

    def test_shutdown_waits_for_docker_to_remove_disposable_containers(self):
        env = {"COMPOSE_PROJECT_NAME": "project"}
        cid = "a" * 64
        labels = {"com.docker.compose.project": "project", "com.docker.compose.service": "web",
                  "com.docker.compose.project.working_dir": str(self.root)}
        record = {"Id": cid, "Config": {"Labels": labels}, "HostConfig": {"AutoRemove": True}}
        calls = []

        def docker(root, *args, **kwargs):
            calls.append(args[1])
            if args[1] == "ps":
                return cid if calls.count("ps") < 3 else ""
            if args[1] == "inspect":
                return json.dumps([record])
            if args[1] == "rm":
                raise RuntimeError(f"removal of container {cid} is already in progress")
            return ""

        with patch.object(N.shutdown, "run", side_effect=docker), patch.object(N.shutdown.time, "sleep"):
            N.shutdown.down_project(self.root, env)
            self.assertEqual(calls, ["compose", "ps", "inspect", "stop", "ps", "ps", "compose", "ps"])
            calls.clear()
            with patch.object(N.shutdown.time, "monotonic", side_effect=[0, 16]):
                with self.assertRaisesRegex(RuntimeError, "still removing"):
                    N.shutdown.down_project(self.root, env)
            self.assertEqual(calls.count("compose"), 1)
            calls.clear()
            record["HostConfig"]["AutoRemove"] = False
            N.shutdown.down_project(self.root, env)
            self.assertEqual(calls.count("rm"), 1)
            self.assertEqual(calls.count("compose"), 2)

    def test_confirmed_linked_worktree_cleanup_and_kept_resources(self):
        self.run_git("branch", "main")
        self.run_git("checkout", "-q", "main")
        self.run_git("push", "-u", "origin", "main")
        sp.run(["git","--git-dir",str(self.remote),"symbolic-ref","HEAD","refs/heads/main"],check=True)
        sibling = self.base / "active"
        self.run_git("worktree", "add", "-qb", "codex/active", str(sibling))
        original = self.run_git("rev-parse", "HEAD")
        (sibling / "code.txt").write_text("unfinished")
        for stream in ("keep", "remove", "stale"):
            keep = stream == "keep"
            tree = self.base / stream
            self.run_git("worktree", "add", "-qb", "codex/"+stream, str(tree))
            N.R.git(tree, "commit", "--allow-empty", "-qm", "finished stream")
            head = N.R.git(tree, "rev-parse", "HEAD")
            N.R.git(tree, "push", "origin", "HEAD:main", "HEAD:refs/heads/codex/"+stream)
            old = self.run_git("rev-parse", "main")
            self.run_git("update-ref", "refs/remotes/origin/main", old)
            self.assertEqual(N.shutdown.merged_base(tree, head, "origin", stream), "main")
            for ref in ("main", "origin/main"):
                self.assertEqual(self.run_git("rev-parse", ref), old)
            if stream == "stale":
                self.run_git("config","branch.codex/"+stream+".merge","refs/heads/main")
                # Simulate deletion elsewhere. Pushing from this checkout can also
                # update its remote-tracking ref, defeating the stale-ref fixture.
                sp.run(["git", "--git-dir", str(self.remote), "update-ref", "-d",
                        "refs/heads/codex/" + stream, head], check=True)
                self.assertFalse(self.run_git("ls-remote", "origin", "refs/heads/codex/" + stream))
                self.assertEqual(N.shutdown.cached_stream_ref(tree,"origin",str(self.remote),stream,head),
                                 "refs/remotes/origin/codex/"+stream)
            (tree / "scratch").mkdir()
            (tree / "scratch/file").write_text("evidence")
            log = tree / "scratch/tests/0123456789ab/browser-1.log"
            log.parent.mkdir(parents=True)
            log.write_text("passed")
            (self.root / ".git/info/exclude").write_text("scratch/\n")
            key = hashlib.sha256(os.fsencode((self.root/".git").resolve())).hexdigest()[:16]
            review = self.base / "state/repo-tools/review" / key / stream
            flow = self.base / "state/repo-tools/agents" / key / stream / "workflow"
            job = dict(token="a"*16, close_stream=True, target=None, keep_scratch=keep, keep_docker=keep,
                       remove_checkout=not keep, remove_branch=not keep, remove_remote=stream == "remove",
                       prune_tracking=stream == "stale",
                       cleanup_head=head, destination=N.push_destination(tree,stream,close=True))
            with patch.object(N.shutdown, "compose_env", return_value=None), patch.object(N,"hc",return_value={"terminals":[]}), patch.object(N.shutdown.repo_sessions,"listing",return_value={}):
                # The deployed controller runs inside the very checkout it removes.
                previous = Path.cwd()
                try:
                    os.chdir(tree)
                    self.assertTrue(N.prepare_close((tree,stream,review,tree/"docs", key),flow,job))
                finally:
                    os.chdir(previous)
            self.assertEqual(tree.exists(),keep)
            self.assertEqual((tree/"scratch/file").exists(),keep)
            self.assertEqual(log.exists(), keep)
            self.assertEqual(bool(self.run_git("branch","--list","codex/"+stream)),keep)
            self.assertEqual(bool(self.run_git("ls-remote","origin","refs/heads/codex/"+stream)), keep)
            self.assertEqual(bool(self.run_git("branch","-r","--list","origin/codex/"+stream)),keep)
            self.assertEqual(self.run_git("ls-remote","origin","refs/heads/main").split()[0],head)
            self.assertEqual(N.R.read(flow/"new-chat.json")["state"], "closed")
            self.assertIn("Fast-forwarded", job["main_refresh"])
            previous = Path.cwd()
            try:
                os.chdir(self.root)
                with patch.dict(os.environ, XDG_STATE_HOME=str(self.base/"state")), patch.object(
                    sys, "argv", ["checkpoint",stream,"--shutdown-status",job["token"]]
                ), contextlib.redirect_stdout(io.StringIO()) as out:
                    N.main()
                    self.assertEqual(json.loads(out.getvalue())["state"], "closed")
            finally:
                os.chdir(previous)
            for ref in ("HEAD", "origin/main"):
                self.assertEqual(self.run_git("rev-parse", ref), head)
            self.assertEqual(N.R.git(sibling, "rev-parse", "HEAD"), original)
            self.assertEqual((sibling / "code.txt").read_text(), "unfinished")

    def test_volume_merge_requires_integrated_stream_work(self):
        self.run_git("branch", "main")
        self.run_git("push", "origin", "main")
        sp.run(["git", "--git-dir", str(self.remote), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
        self.run_git("checkout", "-qb", "codex/closing", "main")
        def merge():
            return N.shutdown.merged_base(self.root, self.run_git("rev-parse", "HEAD"), "origin", "closing")
        self.assertIsNone(merge())  # Brand-new worktree at main, possibly already holding a database.
        self.run_git("commit", "--allow-empty", "-qm", "feature")
        self.assertIsNone(merge())
        self.run_git("push", "origin", "HEAD:main")
        self.assertEqual(merge(), "main")

    def test_close_retained_checkout_keeps_runner_logs_and_cleans_other_scratch(self):
        (self.root / ".git/info/exclude").write_text("/scratch/\n")
        scratch = self.root / "scratch"
        logs = [scratch / "tests/0123456789ab/browser-1.log",
                scratch / "tests/abcdefabcdef/failed-2.log",
                scratch / "reviews/abcdefabcdef/attempt-1-abc123/browser-1.log",
                scratch / "reviews/abcdefabcdef/attempt-1-abc123/browser-claude-1.log"]
        for log in logs:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_bytes(b"original\n")
        (logs[0].parent / "screenshot.png").write_text("temporary")
        (logs[-1].parent / "request.json").write_text("temporary")
        (scratch / "preview.log").write_text("temporary")
        (scratch / "tests/other").mkdir()
        (scratch / "tests/other/manual.log").write_text("temporary")
        outside = self.base / "outside"
        outside.write_text("private")
        (logs[0].parent / "link-1.log").symlink_to(outside)
        self.job.update(target=None, close_stream=True, keep_scratch=False, remove_checkout=False)
        with patch.object(N.shutdown, "compose_env", return_value=None), \
                patch.object(N, "hc", return_value={"terminals":[]}), \
                patch.object(N.shutdown.repo_sessions, "listing", return_value={}):
            self.assertTrue(N.prepare_close(self.ctx, self.flow, self.job))
            for _ in range(2):
                self.assertEqual({p for p in scratch.rglob("*") if not p.is_dir()}, set(logs))
                self.assertTrue(all(p.read_bytes() == b"original\n" for p in logs))
                self.assertEqual(outside.read_text(), "private")
                N.shutdown.cleanup(self.root, "sample", "key")
        self.assertEqual(self.run_git("status", "--porcelain"), "")

    def test_refuse_unsafe_scratch_even_with_runner_logs(self):
        scratch = self.root / "scratch"
        log = scratch / "tests/0123456789ab/test-1.log"
        log.parent.mkdir(parents=True)
        log.write_text("original")
        with self.assertRaisesRegex(RuntimeError, "Git-ignored"):
            N.shutdown.clean_scratch(self.root)
        (self.root / ".git/info/exclude").write_text("/scratch/\n")
        self.run_git("add", "-f", "scratch")
        with self.assertRaisesRegex(RuntimeError, "tracked"):
            N.shutdown.clean_scratch(self.root)
        self.assertEqual(log.read_text(), "original")

    def test_confirmed_cleanup_only_removes_matching_resources(self):
        docker = []
        def command(root, *args, **kwargs):
            if args[0] != "docker":
                return original(root, *args, **kwargs)
            docker.append(args)
            if args[1:3] == ("compose", "config"):
                return json.dumps({"volumes": {"external": {"name":"project-external", "external":True}}})
            if args[1:3] == ("volume", "ls"):
                return "project-db\nproject_cache\nproject-external\nforeign-db"
            if args[1:3] == ("volume", "inspect"):
                return json.dumps([{"Name":name, "Labels":{"com.docker.compose.project":owner,
                    "com.docker.compose.volume":logical}} for name, owner, logical in (
                    ("project-db", "project", "db"), ("project_cache", "project", "cache"),
                    ("project-external", "project", "external"), ("foreign-db", "foreign", "db"))])
            return ""
        (self.root / ".git/info/exclude").write_text("scratch/\n")
        scratch = self.root / "scratch"
        scratch.mkdir()
        (scratch / "temp").write_text("temporary")
        original = N.shutdown.run
        with patch.object(N.shutdown, "run", side_effect=command), patch.object(
                N.shutdown, "compose_env", return_value={"COMPOSE_PROJECT_NAME":"project"}):
            N.shutdown.cleanup(self.root, "sample", "key")
            self.assertFalse(scratch.exists())
            self.assertEqual(docker, [("docker", "compose", "down", "--remove-orphans"),
                                     ("docker", "ps", "-aq", "--no-trunc", "--filter", "label=com.docker.compose.project=project")])
            approved = ["project-db", "project_cache", "foreign-db", "project-external"]
            with self.assertRaisesRegex(RuntimeError, "changed"):
                N.shutdown.cleanup(self.root, "sample", "key", approved, lambda: N.R.fail("changed"))
            self.assertFalse(any(c[1:3] == ("volume","rm") for c in docker))
            removed = N.shutdown.cleanup(self.root, "sample", "key", approved, lambda: None)
            self.assertEqual(removed, ["project-db", "project_cache"])
            self.assertEqual([c for c in docker if c[1:3] == ("volume", "rm")],
                             [("docker", "volume", "rm", "project-db"), ("docker", "volume", "rm", "project_cache")])
        self.assertTrue((self.root / "code.txt").is_file())

    def test_close_clean_agentless_stream_and_refuse_dirty_retry(self):
        self.job.update(target=None, close_stream=True)
        with patch.object(N.shutdown,"compose_env",return_value=None), patch.object(N,"hc",return_value={"terminals":[]}), patch.object(N.shutdown.repo_sessions,"listing",return_value={}):
            self.assertTrue(N.prepare_close(self.ctx,self.flow,self.job))
            self.assertEqual(self.job["state"], "closed")
            (self.root / "unsaved").write_text("keep")
            with self.assertRaisesRegex(RuntimeError, "Uncommitted"):
                N.prepare_close(self.ctx,self.flow,self.job)
            self.assertTrue((self.root / "unsaved").exists())

    def test_status_includes_only_requested_read_only_activity(self):
        tests = self.review.parents[2] / "tests" / "key" / "sample" / "state.json"
        N.R.write(tests, dict(state="running", current="browser", heartbeat=N.time.time(),
                              config={"checks": [{}, {}]}, results=[dict(id="unit", exit_code=0)]))
        def query(*args):
            with patch.object(N, "paths", return_value=(self.ctx, self.flow)), patch.object(
                sys, "argv", ["checkpoint", "sample", "--status", *args]
            ), patch.object(N, "hc", side_effect=AssertionError("Unexpected agent call")), contextlib.redirect_stdout(io.StringIO()) as out:
                N.main()
                return json.loads(out.getvalue())
        self.assertEqual(query(), {})
        summary = query("--activity")["activity"]
        self.assertEqual(summary["current"], "Running browser")
        self.assertIn("Check unit passed", summary["last"])
        N.R.write(self.flow / "state.json", dict(role="work", state="needs-you", message="Prepare handoff"))
        scoped = query("--activity")["activity_by_role"]
        self.assertEqual(scoped["work"]["action"], "Prepare handoff")
        self.assertEqual(scoped["studio"], summary)

    def test_remote_proof(self):
        self.assertEqual(
            N.verify_saved(self.root, "sample", self.job)["head"],
            self.run_git("rev-parse", "HEAD"),
        )

    def test_branch_switch_during_remote_verification_blocks_restart(self):
        lookup = N.verify_remote
        def switch_after_lookup(*args):
            proof = lookup(*args)
            self.run_git("checkout", "-qb", "other")
            return proof

        with patch.object(N, "verify_remote", side_effect=switch_after_lookup):
            with self.assertRaisesRegex(RuntimeError, "Branch changed"):
                N.verify_saved(self.root, "sample", self.job)

    def test_edit_during_merged_backup_check_blocks_agentless_shutdown(self):
        self.job.update(merged_backup=self.run_git("rev-parse", "HEAD"), close_stream=True)
        def edit_during_lookup(*args):
            (self.root / "draft.txt").write_text("still working")
            return "main"

        with patch.object(N.shutdown, "merged_base", side_effect=edit_during_lookup):
            with self.assertRaisesRegex(RuntimeError, "Uncommitted"):
                N.verify_saved(self.root, "sample", self.job)

    def test_untracked_blocks(self):
        (self.root / "unsaved.txt").write_text("preserve")
        self.assertRaisesRegex(
            RuntimeError, "Uncommitted", N.verify_saved, self.root, "sample", self.job
        )

    def test_unpushed_blocks(self):
        (self.root / "code.txt").write_text("next")
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "not pushed")
        self.assertRaisesRegex(
            RuntimeError,
            "Remote checkpoint",
            N.verify_saved,
            self.root,
            "sample",
            self.job,
        )

    def test_missing_context_blocks(self):
        self.job["token"] = "different"
        self.assertRaisesRegex(
            RuntimeError,
            "checkpoint is missing",
            N.verify_saved,
            self.root,
            "sample",
            self.job,
        )

    def test_main_destination_refused(self):
        self.run_git("config", "branch.codex/sample.merge", "refs/heads/main")
        self.assertRaisesRegex(
            RuntimeError, "never main", N.push_destination, self.root, "sample"
        )

    def test_close_clean_base_tracking_branch_pushes_only_named_stream(self):
        self.run_git("branch","main")
        self.run_git("push","origin","main")
        self.run_git("config","branch.codex/sample.merge","refs/heads/main")
        base = self.run_git("rev-parse","main")
        self.run_git("commit","--allow-empty","-qm","stream tip")
        dest = N.push_destination(self.root,"sample",close=True)
        self.assertEqual(dest["ref"],"refs/heads/codex/sample")
        with patch.object(N.shutdown,"compose_env",return_value=None), patch.object(N,"hc",return_value={"terminals":[]}), patch.object(N.shutdown.repo_sessions,"listing",return_value={}):
            N.prepare_close(self.ctx,self.flow,dict(self.job,target=None,close_stream=True,destination=dest))
        self.assertEqual(self.run_git("ls-remote","origin","refs/heads/codex/sample").split()[0],self.run_git("rev-parse","HEAD"))
        self.assertEqual(self.run_git("ls-remote","origin","refs/heads/main").split()[0],base)
        self.assertEqual(self.run_git("config","branch.codex/sample.merge"),"refs/heads/main")
        (self.root/"code.txt").write_text("unsaved change")
        with self.assertRaisesRegex(RuntimeError,"Uncommitted"):
            N.push_destination(self.root,"sample",close=True)

    def test_ignore_scratch_does_not_count_as_backup(self):
        (self.root / ".gitignore").write_text("/scratch/\n")
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "ignore")
        self.run_git("push", "-q")
        (self.root / "scratch").mkdir()
        (self.root / "scratch/blob").write_text("temporary")
        N.verify_saved(self.root, "sample", self.job)
        self.assertIn("NOT backed up", N.checkpoint_prompt("sample", self.job))

    def test_receipt_owner_and_remote_required(self):
        N.R.write(self.flow / "new-chat.json", self.job)
        argv = ["checkpoint", "sample", "--target", "t1", "--checkpoint-ready", "abc123"]
        with patch.object(sys, "argv", argv), patch.object(N, "paths", return_value=(self.ctx, self.flow)):
            with patch.dict(os.environ, HC_TERMINAL_ID="t2"):
                self.assertRaisesRegex(RuntimeError, "assigned", N.main)
            with patch.dict(os.environ, HC_TERMINAL_ID="t1"), contextlib.redirect_stdout(io.StringIO()):
                N.main()
        self.assertTrue((self.flow / "checkpoint-abc123.json").exists())

    def test_active_workflow_refused(self):
        N.R.write(self.flow / "state.json", dict(state="implementing"))
        self.assertRaisesRegex(
            RuntimeError, "workflow", N.guard, self.flow, self.review
        )

    def test_worker_restarts_only_after_proof(self):
        self.job["state"] = "queued"
        N.R.write(self.flow / "new-chat.json", self.job)
        proof = N.verify_saved(self.root, "sample", self.job)
        N.R.write(self.flow / "checkpoint-abc123.json", proof)
        row = dict(state="live", status={"state": "idle"}, foreground={"name": "codex"}, turn=1)
        sent = []

        def hc(*a):
            if a[0] == "get":
                return row
            sent.append(a)
            return {"started": True}

        with patch.object(N, "hc", side_effect=hc), patch.object(
            N, "validate"
        ), patch.object(N.time, "sleep"), patch.object(N, "restart") as restart:
            N.worker(type("A", (), {"worker": "abc123"})(), self.ctx, self.flow)
            restart.assert_called_once_with("t1")
        self.assertEqual(len(sent), 1)
        self.assertIn("checkpoint-ready", sent[0][2])
        self.assertEqual(N.R.read(self.flow / "new-chat.json")["state"], "started")

    def test_missing_receipt_never_restarts(self):
        self.job["state"] = "queued"
        N.R.write(self.flow / "new-chat.json", self.job)
        counter = [0]

        def hc(*a):
            if a[0] == "get":
                counter[0] += 1
                return dict(state="live", status={"state": "idle"}, foreground={"name": "codex"}, turn=counter[0])
            return {"started": True}

        with patch.object(N, "hc", side_effect=hc), patch.object(
            N, "validate"
        ), patch.object(N.time, "sleep"), patch.object(N, "restart") as restart:
            self.assertRaisesRegex(
                RuntimeError,
                "without a verified",
                N.worker,
                type("A", (), {"worker": "abc123"})(),
                self.ctx,
                self.flow,
            )
            restart.assert_not_called()
        self.assertEqual(N.R.read(self.flow / "new-chat.json")["state"], "needs-you")

    def test_progress_owned_and_monotonic(self):
        N.R.write(self.flow / "new-chat.json", self.job)
        a = type(
            "Args",
            (),
            dict(target="t1", progress_token="abc123", stage="committing", detail=None),
        )()
        with patch.dict(os.environ, HC_TERMINAL_ID="t2"):
            self.assertRaisesRegex(
                RuntimeError, "another agent", N.report_progress, a, self.ctx, self.flow
            )
        with patch.dict(os.environ, HC_TERMINAL_ID="t1"), contextlib.redirect_stdout(
            io.StringIO()
        ):
            N.report_progress(a, self.ctx, self.flow)
            a.stage = "saving"
            self.assertRaisesRegex(
                RuntimeError, "backwards", N.report_progress, a, self.ctx, self.flow
            )
        self.assertEqual(
            N.R.read(self.flow / "progress-abc123.json")["stage"], "committing"
        )
        self.assertFalse((self.flow / "checkpoint-abc123.json").exists())

    def test_failure_retains_stage(self):
        job = dict(self.job, stage="pushing")
        N.state(self.flow, job, "needs-you", "Push rejected")
        out = N.R.read(self.flow / "new-chat.json")
        self.assertEqual(out["failed_stage"], "pushing")
        self.assertEqual(out["message"], "Push rejected")

    def test_prompt_requests_all_stages(self):
        text = N.checkpoint_prompt("sample", self.job)
        for stage in ("saving", "committing", "pushing", "failed"):
            self.assertIn("--stage " + stage, text)

    def test_retry_skips_saved_context_commit_and_push(self):
        self.assertEqual(N.retry_stage(self.root, "sample", self.job), "verifying")

    def test_retry_only_push_after_committed_change(self):
        (self.root / "code.txt").write_text("new")
        self.run_git("add", ".")
        self.run_git("commit", "-qm", "new")
        self.assertEqual(N.retry_stage(self.root, "sample", self.job), "pushing")

    def test_retry_only_commit_for_dirty_saved_context(self):
        (self.root / "code.txt").write_text("new")
        self.assertEqual(N.retry_stage(self.root, "sample", self.job), "committing")

    def test_retry_starts_context_if_missing(self):
        (self.packet / "context.md").write_text("no marker")
        self.assertEqual(N.retry_stage(self.root, "sample", self.job), "saving")

    def test_retry_refuses_wrong_branch(self):
        self.run_git("checkout", "-qb", "other")
        self.assertRaisesRegex(
            RuntimeError, "Branch changed", N.retry_stage, self.root, "sample", self.job
        )

    def test_retry_wrong_token_never_launches(self):
        N.R.write(self.flow / "new-chat.json", dict(self.job, state="needs-you"))
        a = type("A", (), dict(target="t1", retry="wrong"))()
        with patch.object(N, "launch_worker") as launch:
            self.assertRaisesRegex(
                RuntimeError, "changed", N.retry_job, a, self.ctx, self.flow
            )
            launch.assert_not_called()

    def test_retry_verifies_without_agent_save_turn(self):
        self.job.update(state="queued", resume_from="verifying")
        N.R.write(self.flow / "new-chat.json", self.job)
        row = dict(state="live", status={"state": "idle"}, turn=1)
        with patch.object(N, "hc", return_value=row) as hc, patch.object(
            N, "validate"
        ), patch.object(N, "restart") as restart:
            N.worker(type("A", (), {"worker": "abc123"})(), self.ctx, self.flow)
            restart.assert_called_once_with("t1")
            self.assertTrue(all(c.args[0] == "get" for c in hc.call_args_list))


if __name__ == "__main__":
    unittest.main()


class RoleCheckpointTests(unittest.TestCase):
    def test_slow_work_launch_keeps_checkpoint_alive_and_switches_once(self):
        import repo_herdr as H

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flow = root / "agents/key/sample/workflow"
            pref = flow.parent / "work.agent"
            job = dict(token="abc", target="t1", state="restarting", stage="restarting",
                       handoff=dict(id="work", base="work", source_base="studio", agent="codex"))
            labels = H.terminal_labels("work", "key", "sample", root, "codex", "space", "tab")
            labels["repo-tools.profile"] = "work"
            row = dict(address="t2", state="live", labels=labels,
                       argv=["work", "_herdr-pane", "sample"], cwd=str(root / "subdir"))
            now = 1000

            def wait(timeout):
                nonlocal now
                saved = N.R.read(flow / "new-chat.json")
                self.assertTrue(saved["handoff_dispatched"])
                self.assertNotIn("destination_terminal", saved)
                self.assertEqual(saved["heartbeat"], now)
                report = N.O.describe("checkpoint", saved, now=now + timeout)
                self.assertTrue(report["operation"]["active"])
                self.assertIsNone(report["operation"]["notification"])
                self.assertIn("Opening Work", report["operation"]["label"])
                self.assertIn("Docker", report["message"])
                self.assertIn("Opening Work", N.O.stream_activity(report, {}, {}, {}, now)["current"])
                if now < 1180:
                    now += timeout
                    raise sp.TimeoutExpired("launcher", timeout)
                H.write_record(pref, {"address": "t2"})
                return 0

            with patch.object(N.time, "time", side_effect=lambda: now), patch.object(
                N, "hc", side_effect=[{"address": "t1"}, row]
            ) as hc, patch.object(H, "agent_api") as api, patch.object(
                H, "local_terminals", return_value=[]
            ), patch.object(N.handoffs, "validate"), patch.object(N.handoffs, "prepare"), patch.object(
                N, "restart"
            ) as restart, patch.object(N.sp, "Popen") as launch:
                api.return_value.preferences.return_value = pref
                launch.return_value.__enter__.return_value.wait.side_effect = wait
                N.finish_checkpoint(root, "sample", flow, job)
                restart.assert_called_once_with("t1", start=False)
                launch.assert_called_once()
                hc.assert_called_with("get", "t2")
                self.assertEqual(job["destination_terminal"], "t2")
                self.assertEqual(now, 1180)
                N.state(flow, job, "started", "Done")
                report = N.O.describe("checkpoint", job, now=now)
                self.assertTrue(report["operation"]["success"])
                self.assertIn("Work opened", report["message"])

    def test_handoff_refuses_unverified_or_wrong_stream_terminal(self):
        import repo_herdr as H

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pref = root / "agents/key/sample/work.agent"
            pref.parent.mkdir(parents=True)
            handoff = dict(id="work", base="work", agent="codex")
            with patch.object(H, "agent_api") as api, patch.object(N, "hc") as hc:
                api.return_value.preferences.return_value = pref
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    N.handoff_terminal(root, "sample", "t1", handoff)
                hc.assert_not_called()
                H.write_record(pref, {"address": "t2"})
                labels = H.terminal_labels("work", "key", "other", root, "codex", "space", "tab")
                labels["repo-tools.profile"] = "work"
                hc.return_value = dict(address="t2", state="live", labels=labels,
                                       argv=["work", "_herdr-pane", "sample"])
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    N.handoff_terminal(root, "sample", "t1", handoff)

    def test_failed_destination_launch_is_not_success_or_replayable(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(N.sp, "Popen") as launch:
            root = Path(tmp)
            job = dict(state="restarting", token="abc", target="t1", handoff_dispatched=True,
                       handoff=dict(id="work", base="work", source_base="studio", agent="codex"))
            launch.return_value.__enter__.return_value.wait.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "launcher exited"):
                N.launch_handoff(root, "sample", root, job)
            N.state(root, job, "needs-you", "Launch failed")
            self.assertFalse(N.O.describe("checkpoint", job)["operation"]["can_retry"])
            with self.assertRaises(RuntimeError):
                N.O.require_retry("checkpoint", job, "abc")
            launch.assert_called_once()

    def test_shutdown_accepts_exit_that_did_not_start_a_model_turn(self):
        with patch.object(N, "hc", side_effect=[{"state": "live", "status": {"state": "done"}}, {"started": False}, {"state": "live"}]) as hc, patch.object(
            N, "agent_running", side_effect=[True, False]
        ), patch.object(N.time, "sleep"), patch.object(N.sp, "run", return_value=sp.CompletedProcess(
            [], 0, "n / new: START NEW conversation\nChoice: "
        )):
            N.restart("t1", start=False)
            self.assertEqual([c.args for c in hc.call_args_list], [("get", "t1"), ("send", "t1", "/exit"), ("get", "t1")])

    def test_busy_agent_receives_no_checkpoint_input(self):
        with patch.object(N, "hc", return_value={"state": "live", "status": {"state": "working"}}) as hc:
            with self.assertRaisesRegex(RuntimeError, "busy"):
                N.send_to_ready_agent("t1", "/exit")
            hc.assert_called_once_with("get", "t1")

    def test_shutdown_leaves_newly_busy_agent_alone(self):
        with patch.object(N, "hc", side_effect=[{"state": "live", "status": {"state": "idle"}}, {"started": False}, {"state": "live", "status": {"state": "working"}}]) as hc, patch.object(
            N, "agent_running", return_value=True
        ), patch.object(N.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "busy"):
                N.restart("t1", start=False)
            self.assertEqual(hc.call_args_list[1].args, ("send", "t1", "/exit", "--if", "idle"))
            self.assertEqual(hc.call_count, 3)

    def test_restart_menu_accepts_explicit_and_legacy_wording(self):
        self.assertTrue(N.menu_ready("n / new: START NEW conversation\nChoice: "))
        self.assertTrue(N.menu_ready("n: new chat\nChoice: "))
        self.assertFalse(N.menu_ready("Waiting for input"))

    def test_uncertain_handoff_is_never_dispatched_twice(self):
        with patch.object(N, "hc") as hc:
            with self.assertRaisesRegex(RuntimeError, "already requested"):
                N.finish_checkpoint(
                    Path("/unused"),
                    "sample",
                    Path("/unused"),
                    {"handoff": {"id": "research"}, "handoff_dispatched": True},
                )
            hc.assert_not_called()

    def test_same_slot_switch_is_saved_before_starting_new_chat(self):
        import repo_herdr as H
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = {
                "target": "t1",
                "handoff": {
                    "id": "research",
                    "base": "studio",
                    "source_base": "studio",
                },
            }
            api = SimpleNamespace(preferences=lambda *_: root / "studio.agent")
            with patch.object(H, "agent_api", return_value=api), patch.object(
                H, "local_terminals", return_value=[]
            ), patch.object(N.handoffs, "validate"), patch.object(
                N.handoffs, "prepare"
            ), patch.object(
                N.profiles, "select"
            ) as select, patch.object(
                N, "hc"
            ) as hc:
                N.finish_checkpoint(root, "sample", root, job, at_menu=True)
                select.assert_called_once_with(
                    root, root / "studio.agent", "studio", "research"
                )
                hc.assert_any_call("send", "t1", "n")
                self.assertTrue(
                    json.loads((root / "new-chat.json").read_text())[
                        "handoff_dispatched"
                    ]
                )
                self.assertEqual(job["destination_terminal"], "t1")
