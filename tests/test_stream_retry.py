import importlib.util, os, subprocess as sp, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import repo_auto_confirm as policy

spec = importlib.util.spec_from_file_location(
    "streams", Path(__file__).with_name("repo-streams.py")
)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


class Retry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.work = self.bin / "work"
        self.work.write_text("#!/bin/sh\nexit 1\n")
        self.work.chmod(0o755)
        for a in [
            ("init", "-q", "-b", "main"),
            ("config", "user.email", "test@example.com"),
            ("config", "user.name", "Test"),
            ("commit", "--allow-empty", "-qm", "base"),
        ]:
            sp.run(["git", "-C", str(self.root), *a], check=True)
        self.env = patch.dict(os.environ, XDG_STATE_HOME=str(self.base / "state"))
        self.env.start()
        self.bind = patch.object(S, "BIN", self.bin)
        self.bind.start()

    def tearDown(self):
        self.bind.stop()
        self.env.stop()
        self.tmp.cleanup()

    @patch("repo_auto_confirm.new_stream_default", return_value=True)
    def test_new_only_and_off_survives_retry_and_reopen(self, default):
        tree = Path(str(self.root) + "-worktrees") / "custom"
        with self.assertRaises(RuntimeError):
            S.prepare(self.root, "new", "sample", folder="custom", ref="refs/heads/main")
        stream = policy.Stream(tree, "sample")
        self.assertTrue(stream.enabled())
        self.assertEqual(stream.marker.stat().st_mode & 0o777, 0o600)
        cli = Path(__file__).with_name("repo-auto-confirm")
        sp.run([str(cli), "off", "sample"], cwd=tree, check=True, capture_output=True)
        self.work.write_text("#!/bin/sh\nexit 0\n")
        S.prepare(self.root, "new", "sample", folder="custom", ref="refs/heads/main", retry=True)
        S.prepare(self.root, "tree", "sample", checkout=str(tree))
        self.assertFalse(stream.enabled())
        default.assert_called_once_with()

    @patch("repo_auto_confirm.new_stream_default", return_value=True)
    def test_recover_remote_branch_skips_new_stream_default(self, default):
        S.git(self.root, "remote", "add", "origin", str(self.root))
        S.git(self.root, "update-ref", "refs/remotes/origin/codex/sample", "HEAD")
        self.work.write_text("#!/bin/sh\nexit 0\n")
        out = S.prepare(self.root, "recover", "sample", ref="refs/remotes/origin/codex/sample")
        self.assertFalse(policy.Stream(out["checkout"], "sample").enabled())
        default.assert_not_called()

    def test_retry_preserves_checkout_and_changes(self):
        with self.assertRaises(RuntimeError):
            S.prepare(self.root, "new", "sample", ref="refs/heads/main")
        tree = Path(str(self.root) + "-worktrees") / "sample"
        (tree / "keep.txt").write_text("unfinished")
        self.work.write_text("#!/bin/sh\nexit 0\n")
        out = S.prepare(self.root, "new", "sample", ref="refs/heads/main", retry=True)
        self.assertTrue(os.path.samefile(out["checkout"], tree))
        self.assertEqual((tree / "keep.txt").read_text(), "unfinished")
        self.assertEqual(len(S.catalog(self.root)["trees"]), 2)

    def test_retry_refuses_other_destination(self):
        with self.assertRaises(RuntimeError):
            S.prepare(self.root, "new", "sample", ref="refs/heads/main")
        with self.assertRaisesRegex(RuntimeError, "differs"):
            S.prepare(
                self.root,
                "new",
                "sample",
                folder="different",
                ref="refs/heads/main",
                retry=True,
            )

    def test_normal_creation_still_refuses_duplicate(self):
        with self.assertRaises(RuntimeError):
            S.prepare(self.root, "new", "sample", ref="refs/heads/main")
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            S.prepare(self.root, "new", "sample", ref="refs/heads/main")


if __name__ == "__main__":
    unittest.main()
