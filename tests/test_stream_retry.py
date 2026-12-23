import importlib.util, os, subprocess as sp, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import repo_auto_confirm as policy
import repo_main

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

    def stale_main(self):
        def git(*args):
            return S.git(self.root, *args).stdout.strip()
        origin = self.base / "origin.git"
        git("clone", "--bare", str(self.root), str(origin))
        git("remote", "add", "origin", str(origin))
        git("fetch", "origin")
        git("branch", "--set-upstream-to=origin/main", "main")
        # Advance only the bare remote. Pushing from the checkout can also
        # update its origin/main, defeating the stale-cache scenario.
        tip = git("-C", str(origin), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                  "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "merged elsewhere")
        git("-C", str(origin), "update-ref", "refs/heads/main", tip, "HEAD")
        self.assertEqual(git("rev-parse", "origin/main"), git("rev-parse", "HEAD"))
        self.assertEqual(git("-C", str(origin), "rev-parse", "main"), tip)
        self.work.write_text("#!/bin/sh\nexit 0\n")
        return git, tip

    def test_primary_refresh_preserves_local_work_and_partial_operations(self):
        git, tip = self.stale_main()
        old = git("rev-parse", "HEAD")
        common = self.root / ".git"
        draft = self.root / "local"
        draft.write_text("keep")
        self.assertIn("local changes", repo_main.refresh_primary(common))
        self.assertEqual(git("rev-parse", "origin/main"), tip)
        git("add", "local")
        self.assertIn("local changes", repo_main.refresh_primary(common))
        self.assertEqual(git("show", ":local"), "keep")
        git("restore", "--staged", "local")
        draft.unlink()
        marker = common / "rebase-merge"
        marker.mkdir()
        self.assertIn("in progress", repo_main.refresh_primary(common))
        marker.rmdir()
        git("switch", "--detach")
        self.assertIn("not on main", repo_main.refresh_primary(common))
        git("switch", "-c", "other")
        self.assertIn("not on main", repo_main.refresh_primary(common))
        self.assertEqual(git("rev-parse", "HEAD"), old)
        git("switch", "main")
        self.assertEqual(git("rev-parse", "HEAD"), old)
        git("commit", "--allow-empty", "-qm", "unpublished")
        local = git("rev-parse", "HEAD")
        self.assertIn("local commits", repo_main.refresh_primary(common))
        self.assertEqual(git("rev-parse", "main"), local)
        self.assertEqual(git("status", "--porcelain"), "")

    def test_primary_refresh_does_not_overwrite_ignored_settings(self):
        git, _ = self.stale_main()
        common = self.root / ".git"
        old = git("rev-parse", "main")
        (common / "info/exclude").write_text(".env\n")
        (self.root / ".env").write_text("keep local")
        other = self.base / "publisher"
        git("clone", str(self.base / "origin.git"), str(other))
        (other / ".env").write_text("different")
        git("-C", str(other), "add", ".env")
        git("-C", str(other), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-qm", "track settings elsewhere")
        git("-C", str(other), "push", "origin", "main")
        repo_main.refresh_primary(common)
        self.assertEqual((self.root / ".env").read_text(), "keep local")
        self.assertEqual(git("rev-parse", "HEAD"), old)
        self.assertEqual(git("status", "--porcelain"), "")

    def test_refresh_checks_destinations_and_preserves_other_fetches(self):
        git, tip = self.stale_main()
        common = self.root / ".git"
        old = git("rev-parse", "HEAD")
        fetch_head = (common / "FETCH_HEAD").read_bytes()
        git("config", "remote.origin.pushurl", str(self.base / "fork.git"))
        self.assertIn("destinations differ", repo_main.refresh_primary(common))
        git("config", "--unset", "remote.origin.pushurl")
        self.assertIn("destinations differ", repo_main.refresh_primary(common, url_hash="old"))
        git("branch", "--unset-upstream")
        self.assertIn("does not track", repo_main.refresh_primary(common))
        self.assertEqual(git("rev-parse", "HEAD"), old)
        git("branch", "--set-upstream-to=origin/main")
        git("update-ref", "refs/remotes/origin/codex/keep", old)
        git("config", "fetch.prune", "true")
        self.assertIn("Fast-forwarded", repo_main.refresh_primary(common))
        self.assertEqual(git("rev-parse", "HEAD"), tip)
        self.assertEqual(git("rev-parse", "origin/codex/keep"), old)
        self.assertEqual((common / "FETCH_HEAD").read_bytes(), fetch_head)
        self.assertIn("is current", repo_main.refresh_primary(common))

    def test_new_refreshes_selected_remote_base_even_with_dirty_primary(self):
        git, tip = self.stale_main()
        old = git("rev-parse", "HEAD")
        (self.root / "draft").write_text("keep")
        ref = S.catalog(self.root)["default"]
        self.assertEqual(git("rev-parse", ref), old)
        S.prepare(self.root, "new", "fresh", ref=ref)
        self.assertEqual(git("rev-parse", "codex/fresh"), tip)
        self.assertEqual(git("rev-parse", ref), tip)
        self.assertEqual(git("rev-parse", "main"), old)
        self.assertEqual((self.root / "draft").read_text(), "keep")
        git("remote", "set-url", "origin", str(self.base / "offline"))
        S.prepare(self.root, "new", "fresh", ref=ref, retry=True)
        S.prepare(self.root, "new", "local", ref="refs/heads/main")
        self.assertEqual(git("rev-parse", "codex/local"), old)

    def test_unreachable_remote_does_not_silently_create_stale_branch(self):
        git, _ = self.stale_main()
        git("remote", "set-url", "origin", str(self.base / "offline"))
        with self.assertRaisesRegex(RuntimeError, "origin/main"):
            S.prepare(self.root, "new", "sample")
        self.assertEqual(git("branch", "--list", "codex/sample"), "")
        self.assertEqual(len(S.catalog(self.root)["trees"]), 1)

    def test_missing_cached_main_still_uses_configured_upstream(self):
        git, tip = self.stale_main()
        git("update-ref", "-d", "refs/remotes/origin/main")
        data = S.catalog(self.root)
        self.assertEqual(data["default"], "refs/remotes/origin/main")
        self.assertEqual(git("branch", "-r", "--list", "origin/main"), "")
        S.prepare(self.root, "new", "fresh", ref=data["default"])
        self.assertEqual(git("rev-parse", "codex/fresh"), tip)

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
