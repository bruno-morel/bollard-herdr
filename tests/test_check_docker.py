"""Exercise the real PATH adapter and bounded runner without a Docker daemon."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

import repo_check_docker as docker
import repo_validation as validation

spec = importlib.util.spec_from_file_location("review", Path(docker.__file__).with_name("repo-review.py"))
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)

NET = "nav-map-20261223t123456123456z"
FAKE = """
from pathlib import Path
import json, sys, os
args = sys.argv[1:]
root = Path(os.environ['HOME'])
with (root/'calls').open('a') as f:
    print(json.dumps(args), file=f)
if '--label' in args:
    (root/('app' if args[0]=='run' else 'net')).write_text(args[args.index('--label')+1])
elif '--filter' in args:
    if (root/'offline').exists():
        sys.exit(1)
    kind, ident = ('app','a') if args[0]=='ps' else ('net','b')
    resource = root/kind
    if resource.exists() and args[-1] == 'label='+resource.read_text():
        print(ident*64)
elif args == ['rm', '-f', '-v', 'a'*64]:
    (root/'app').unlink()
elif args == ['network', 'rm', 'b'*64] and not (root/'app').exists():
    (root/'net').unlink()
"""


class DockerCleanup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        binary = self.root/"docker"
        binary.write_text("#!"+sys.executable+"\n"+FAKE)
        binary.chmod(0o700)
        env = patch.dict(os.environ, HOME=str(self.root), PATH=str(self.root)+":"+os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)

    def test_timeout_removes_owned_resources_before_slot_release(self):
        script = self.root/"check-navigation-map.py"
        script.write_text(f"""
import subprocess as sp, time
sp.check_call(['docker','network','create','{NET}'])
sp.check_call(['docker','run','--rm','-d','--name','{NET}-tenhumans','-e','MAPBOX_PUBLIC_TOKEN',
               '--network','{NET}','image'])
sp.check_call(['docker','compose','up'])
time.sleep(30)
""")
        check = dict(id="browser", kind="e2e", argv=[sys.executable, str(script)], timeout=2)
        with validation.slot(stream="example", root=self.root, checks=[check]):
            data = review.check(self.root, {"checks":[check]}, "browser", self.root, 1)
            self.assertEqual(data["exit_code"], -1)
            self.assertIn("2s time limit", data["tail"])
            self.assertIsNone(data["runner_error"])
            self.assertFalse((self.root/"app").exists() or (self.root/"net").exists())
            self.assertEqual(list(docker._folder().glob("*.lease")), [])
        calls = [json.loads(line) for line in (self.root/"calls").read_text().splitlines()]
        self.assertRegex(calls[0][3], r"^io\.bollard\.validation=[0-9a-f]{32}$")
        self.assertEqual(calls[1][2], calls[0][3])
        self.assertEqual(calls[2], ["compose","up"])
        self.assertLess(calls.index(["rm","-f","-v","a"*64]), calls.index(["network","rm","b"*64]))
        self.assertEqual(calls[-1][-1], "label="+calls[0][3])

    def test_skip_live_recover_abandoned_and_retry_daemon_failure(self):
        with self.assertRaisesRegex(RuntimeError, "cleanup pending"):
            with docker.scoped(dict(os.environ), ["check-navigation-map.py"]) as env:
                sp.check_call(["docker", "network", "create", NET], env=env)
                docker.recover()
                self.assertTrue((self.root/"net").exists())
                (self.root/"offline").touch()
        with self.assertRaisesRegex(RuntimeError, "cleanup pending"):
            with validation.slot():
                self.fail("admitted before verification")
        (self.root/"offline").unlink()
        with validation.slot():
            self.assertFalse((self.root/"net").exists())
        self.assertEqual(list(docker._folder().glob("*.lease")), [])
        self.assertFalse(json.loads((docker._folder().parent/"queue.json").read_text())["rows"])

    def test_only_disposable_harness_creates_are_tagged(self):
        for args in [["network","create",NET], ["run","--name",NET+"-browser","--network",NET],
                     ["run","--name","bollard-ios-"+"a"*32,"--pull=never","--rm","--network=none"]]:
            self.assertTrue(docker.disposable(args))
        for args in [["network","create","live"], ["run","--name","live","--rm"],
                     ["run","--rm","-d","--name",NET+"-tenlez","--network","other"],
                     ["exec",NET+"-browser","true"], ["compose","run","web"]]:
            self.assertIsNone(docker.disposable(args))
        with docker.scoped({}, ["ordinary-test"]) as env:
            self.assertEqual(env, {})
        with docker.scoped(dict(os.environ), ["repo_ios_simulator.py"]):
            pass
        self.assertFalse((self.root/"calls").exists())
        with patch.object(docker.sp, "check_output", return_value="untrusted-name"), \
             patch.object(docker.sp, "run") as remove, self.assertRaises(RuntimeError):
            docker._sweep("docker","0"*32)
        remove.assert_not_called()

    def test_darwin_denial_for_gone_group_reaps_once(self):
        with patch.object(os, "killpg", side_effect=PermissionError) as signal_group, \
             patch.object(review.sp, "check_output", return_value="1 S\n"):
            self.assertEqual(review.process([sys.executable, "-c", "pass"], self.root,
                                            self.root/"out", 5), 0)
        signal_group.assert_called_once()
        self.assertFalse(list(self.root.glob(".active-*")))
