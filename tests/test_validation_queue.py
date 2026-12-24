"""Real cross-process arbitration and isolated reboot recovery. No providers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import fcntl
import io
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import repo_check_runner as runner
import repo_test_progress as progress
import repo_validation as Q
import repo_validation_recovery as recovery
import test_review_reuse as fixtures


def check(name, kind="unit"):
    return dict(id=name, kind=kind, argv=["test"], parallel_group="isolated", timeout=90)


class Queue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.home), BOLLARD_CHECK_JOBS="2")
        env.start()
        self.addCleanup(env.stop)
        self.base = self.home/".local/state/repo-tools"

    def test_fairness_under_continuous_urgent_load(self):
        rows = [dict(priority=p, i=i) for i,p in enumerate(
            ("normal", "normal", "release", "post-merge", "release"))]
        self.assertEqual([r["i"] for r in Q.order(rows, False)], [2,0,3,1,4])
        self.assertEqual([r["i"] for r in Q.order(rows, True)], [0,2,1,3,4])

    def test_reacquiring_stream_cannot_cut_in_front_of_waiter(self):
        enqueued = threading.Event()
        events = []
        def other():
            with Q.slot(on_wait=enqueued.set, timeout=5, stream="other", on_queue=events.append):
                events.append("other")
        with ThreadPoolExecutor(max_workers=1) as pool:
            with Q.slot(stream="first", checks=[check("browser")]):
                done = pool.submit(other)
                self.assertTrue(enqueued.wait(3))
            with Q.slot(stream="first", timeout=5):
                events.append("first")
            done.result()
        self.assertEqual(events[1:], ["other", "first"])
        self.assertEqual(events[0]["position"], 1)
        self.assertEqual(events[0]["blocker"], "first / browser")
        self.assertGreater(events[0]["eta_seconds"], 0)
        info = events[0]
        state = dict(state="running", queue=info, message=Q.summary(info,1,3),checks=[{}, {}, {}],
                     results=[dict(id="done",exit_code=0)])
        rendered = progress.view(state)
        self.assertEqual((rendered["phase"],rendered["running"],rendered["passed"]), ("queued",0,1))
        self.assertIn("1/3 complete", rendered["summary"])
        self.assertIn("first / browser", rendered["summary"])

    def test_capacity_wait_does_not_claim_a_queue_position_or_failed_assertion(self):
        info = dict(position=None, capacity_wait=True, blocker="CPU throttling",
                    waiting_for="grid", waited_seconds=10)
        rendered = progress.view(dict(state="running", queue=info, message=Q.summary(info,1,2),
                                      checks=[{}, {}], results=[dict(id="done",exit_code=0)]))
        self.assertEqual(rendered["label"], "Waiting for capacity")
        self.assertIn("grid · CPU throttling", rendered["summary"])
        self.assertNotIn("#", rendered["summary"])
        ended = progress.view(dict(state="incomplete", results=[
            dict(id="bollard-ios-safari",exit_code=75), dict(id="other",exit_code=75)]))
        self.assertEqual((ended["failed"],ended["incomplete"]),(1,1))

    def test_abrupt_exit_and_legacy_lock(self):
        script = "from repo_validation import slot\nimport os\nwith slot(): os._exit(0)"
        sp.run([sys.executable, "-c", script], check=True, timeout=5)
        with (self.base/"validation.lock").open("a") as legacy:
            fcntl.flock(legacy, fcntl.LOCK_EX)
            with self.assertRaisesRegex(RuntimeError,"busy"), Q.slot(timeout=.08):
                self.fail("overlapped legacy worker")
        with Q.slot(timeout=1) as slots:
            self.assertEqual(slots,1)
        self.assertFalse(list((self.base/"validation").glob("*.lease")))

    def test_headroom_for_cross_stream_light_and_heavy_only(self):
        browser, light = check("browser","e2e"), check("unit")
        with Q.slot(root="a",checks=[browser]):
            for item, root, allowed in ((browser,"b",True), (light,"a",True), (light,"b",False),
                                         (dict(light,parallel_group=None),"b",True)):
                with self.assertRaisesRegex(RuntimeError,"busy"), Q.slot(
                        root=root,checks=[item],room=lambda pair: allowed,timeout=.08):
                    self.fail("unsafe overlap")
            room = Mock(return_value=True)
            with Q.slot(root="b",checks=[light],room=room,timeout=1):
                self.assertEqual(room.call_args.args[0][0]["kind"],"e2e")
                with self.assertRaisesRegex(RuntimeError,"busy"), Q.slot(
                        root="c",checks=[light],room=room,timeout=.08):
                    self.fail("third slot")
        for isolated in (dict(browser,id="bollard-ios-safari"),dict(browser,parallel_group=None)):
            with Q.slot(root="a",checks=[isolated]), self.assertRaises(RuntimeError), Q.slot(
                    root="b",checks=[light],room=lambda pair:True,timeout=.08):
                self.fail("overlapped exclusive job")

    def test_stale_while_queued_never_executes_or_invalidates(self):
        ready = threading.Event()
        execute, cache = Mock(), Mock()
        cache.lookup.return_value = None
        with ThreadPoolExecutor(max_workers=1) as pool:
            with Q.slot():
                pending = pool.submit(runner.run,self.home,[check("a")],cache,self.home,[],execute,
                                      lambda ids,waiting:ready.set(),Mock(),review=False,
                                      validate=Mock(side_effect=Q.Stale("inputs changed")))
                self.assertTrue(ready.wait(3))
            with self.assertRaises(Q.Stale):
                pending.result(timeout=5)
        execute.assert_not_called()
        cache.invalidate.assert_not_called()

    def test_second_parallel_pass_saved_before_first_check_fails(self):
        saved, cache = [], Mock()
        cache.lookup.return_value = None
        checkpointed = threading.Event()
        def checkpoint(step, row):
            saved.append((step["id"],row["id"]))
            checkpointed.set()
        def execute(step, serial, tick):
            if step["id"]=="a":
                self.assertTrue(checkpointed.wait(3))
                raise RuntimeError("execution interrupted")
            return dict(id="b",exit_code=0)
        with patch.object(runner,"has_room",return_value=True), self.assertRaisesRegex(RuntimeError,"interrupted"):
            runner.run(self.home,[check("a"),check("b")],cache,self.home,[],execute,Mock(),Mock(),
                       review=True,checkpoint=checkpoint)
        self.assertEqual(saved,[("b","b")])


class Recovery(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Release()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.project = fixture
        self.root = fixture.root
        self.key = "a"*16
        self.base = fixture.tests.parents[2]
        self.tests = self.base/"tests"/self.key/"demo"
        self.review = self.base/"review"/self.key/"demo"
        self.ctx = self.root, "demo", self.tests, self.review, fixture.docs, self.key
        self.T, self.R = fixtures.T, fixtures.R
        self.R.write(self.base/"reboot.json",dict(boot="old"))
        self.boot = dict(boot="new", previous_boot="old", pending={}, docker={})
        fixture.check["argv"] = [sys.executable, "-c", "print('one assertion')"]
        self.R.write(fixture.docs/"review-input.json",fixture.config)
        self.fp = fixture.fp()
        self.state = dict(state="running", token="123456abcdef", stream="demo", root=str(self.root),
                          head=self.R.git(self.root,"rev-parse","HEAD"), fingerprint=self.fp, results=[],
                          config=self.T.config(self.root,"demo")[0],priority="post-merge")
        for guard in (patch.object(self.T,"context",return_value=self.ctx),
                      patch.dict(os.environ,{"HC_TERMINAL_ID":""})):
            guard.start()
            self.addCleanup(guard.stop)

    def register(self, runtime=None):
        runtime = runtime or self.tests
        self.R.write(runtime/"state.json",self.state)
        with patch("repo_reboot.boot_id",return_value="old"):
            self.marker = recovery.arm(runtime,self.state,self.fp)

    def dispatch(self):
        with patch.object(sp,"run") as start:
            recovery.dispatch(self.base,dict(self.boot,boot="old"),True)
            recovery.dispatch(self.base,dict(self.boot,pending={"agent":dict(repo=self.key,stream="demo")}),True)
            start.assert_not_called()
            recovery.dispatch(self.base,self.boot,True)
            recovery.dispatch(self.base,self.boot,True)
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0][-3:],["_recover","demo",self.marker.stem])

    def resume(self):
        real = sp.run
        def launch(argv,**kwargs):
            if str(argv[0]).endswith("/work"):
                return sp.CompletedProcess(argv,0,"{}","")
            return real(argv,**kwargs)
        with patch("repo_reboot.boot_id",return_value="new"), patch.object(sp,"run",side_effect=launch), \
             patch.object(self.T.R,"auth",side_effect=AssertionError("unexpected model")),redirect_stdout(io.StringIO()):
            recovery.recover(self.T.repair_api(),"demo",self.marker.stem)

    def test_matching_resume_reuses_verified_pass_once(self):
        cache = self.R.E.Receipts(self.tests,self.root,self.fp,False,self.R.safe)
        cache.publish([self.project.check],[self.project.result(self.project.check)],self.fp)
        self.register()
        self.dispatch()
        with patch.object(self.T.R,"check",side_effect=AssertionError("reran pass")):
            self.resume()
        s=self.R.read(self.tests/"state.json")
        self.assertEqual(s["state"],"passed",s.get("message"))
        self.assertIn("reused_from",s["results"][0])
        self.assertEqual(s["priority"],"post-merge")
        with self.assertRaises(RuntimeError):
            self.resume()

    def test_environment_change_blocks_recovery_and_preserves_receipts(self):
        self.register()
        self.dispatch()
        (self.root/".env").write_text("CHANGED=1")
        with patch.object(self.T.R,"check",side_effect=AssertionError("ran stale inputs")):
            self.resume()
        self.assertIn("Inputs changed",self.R.read(self.tests/"state.json")["message"])

    def test_abandoned_worker_does_not_revive_on_a_later_boot(self):
        self.state.update(heartbeat=time.time()-600)
        self.register()
        with patch.object(sp,"run") as start:
            recovery.dispatch(self.base,dict(self.boot,boot="old"),True)
            recovery.dispatch(self.base,self.boot,True)
            start.assert_not_called()
            self.assertFalse(self.marker.exists())

    def test_release_only_preflight_preserves_review_ownership(self):
        self.state.update(review_token="request")
        self.R.write(self.review/"state.json",dict(state="preflight",token="request",root=str(self.root),
            fingerprint=self.R.fingerprint(self.root,"demo",self.project.config),calls=1,
            review_plan=dict(refresh=dict(inputs=self.fp))))
        self.register()
        self.dispatch()
        self.resume()
        s=self.R.read(self.review/"state.json")
        self.assertEqual((s["state"],s["calls"]), ("incomplete",1))
        self.assertEqual(self.R.read(self.tests/"state.json")["state"], "passed")
        self.assertIn("Request independent review",s["reason"])

    def test_superseded_job_and_previous_failure_cannot_be_replayed(self):
        self.register()
        self.dispatch()
        self.R.write(self.tests/"state.json",dict(self.state,token="new"))
        with self.assertRaises(RuntimeError):
            self.resume()
        self.state["results"]=[dict(exit_code=1)]
        self.register()
        self.dispatch()
        self.resume()
        self.assertIn("failed before reboot",self.R.read(self.tests/"state.json")["message"])

    def test_model_free_review_recovery_never_grants_verdict(self):
        self.state.update(config=self.project.config, state="preflight", cycle="a"*12, calls=2,
                          fingerprint=self.R.fingerprint(self.root,"demo",self.project.config),attempt=3)
        self.register(self.review)
        self.dispatch()
        self.resume()
        s=self.R.read(self.review/"state.json")
        self.assertEqual((s["state"],s["calls"]), ("incomplete",2))
        self.assertIn("No reviewer started",s["reason"])
        self.assertEqual(s["checks"][0]["exit_code"],0)
