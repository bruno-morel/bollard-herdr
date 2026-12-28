"""Real Git, project commands and local logs. No live agents, Docker or reviewers."""
import contextlib
import io
import json
import os
import subprocess as sp
import sys
import unittest
from unittest.mock import patch

import test_review_reuse as fixtures

T = fixtures.T
R = T.R


def command(ident, kind, **extra):
    return dict(id=ident, kind=kind, argv=[sys.executable, "-c", f"print('{ident} passed')"], **extra)


class Editing(unittest.TestCase):
    def setUp(self):
        project = fixtures.Release()
        project.setUp()
        self.addCleanup(project.doCleanups)
        self.project = project
        self.ctx = project.ctx
        self.root, _, self.runtime, self.review, self.docs, _ = self.ctx
        self.state = self.runtime / "state.json"
        self.suite = dict(version=1, checks=[command("components", "unit"), command("grid", "e2e"),
                          command("profile", "e2e"), command("provider", "integration", reuse=False)])
        self.plan = dict(version=1, risk="low", change_type="visual", behavior_changes=[],
                         validation_scope="focused", scope="Adjust grid spacing",
                         rationale="Only the visual gap changes", coverage="Component and browser smoke",
                         checks=[x["id"] for x in self.suite["checks"]], limitations=["Physical keyboard still open"])
        for name in ("grid", "profile", "common"):
            folder = self.root / "src" / name
            folder.mkdir(parents=True)
            (folder / "view.js").write_text("first")
        self.save()
        project.commit()

    def save(self):
        R.write(self.docs / "tests-input.json", self.suite)
        R.write(self.docs / "validation-plan.json", self.plan)

    def mapped(self):
        self.plan.update(risk="medium", change_type="behavioral", behavior_changes=["Keyboard navigation changed"],
                         development=dict(quick=["grid"], feature=["components", "grid", "profile"],
                                          inputs=dict(grid=["src/grid"], profile=["src/profile"])))
        self.save()

    def execute(self, level="auto"):
        real_run = sp.run
        def environment(argv, **kwargs):
            if str(argv[0]).endswith("/work"):
                self.assertEqual(argv[1:], ["_herdr-env", "demo"])
                return sp.CompletedProcess(argv, 0, "{}", "")
            return real_run(argv, **kwargs)
        with patch.object(T, "hc", return_value={}), patch.object(T, "context", return_value=self.ctx), \
             patch.object(sp, "run", side_effect=environment), patch.dict(os.environ), \
             contextlib.redirect_stdout(io.StringIO()):
            job = T.launch(self.ctx, level=level)
            T.worker("demo", job["token"])
        return R.read(self.state)

    def test_preview_uses_assessment_without_writes_or_launch(self):
        with patch.object(T, "hc", side_effect=AssertionError), patch.object(R, "auth", side_effect=AssertionError):
            info = T.preview(self.ctx)
            self.assertEqual(info["level"], "quick")
            self.assertEqual(info["run"], ["components", "grid"])
            self.assertEqual(info["deferred"], ["profile", "provider"])
            self.assertIn("Physical keyboard", info["message"])
            self.assertFalse(self.runtime.exists())
            self.mapped()
            self.assertEqual(T.preview(self.ctx)["level"], "feature")
            self.assertEqual(T.preview(self.ctx)["run"], ["components", "grid", "profile"])
            with patch.object(T, "context", return_value=self.ctx), contextlib.redirect_stdout(io.StringIO()) as buf:
                T.main(["plan", "demo", "--level", "quick", "--json"])
            self.assertEqual(json.loads(buf.getvalue())["run"], ["grid"])

    def test_fresh_merge_high_risk_and_broad_requests_keep_full_suite(self):
        for arg in ({"priority":"release"}, {"priority":"post-merge"}, {"fresh":True}, {"level":"release"}):
            self.assertEqual(T.preview(self.ctx, **arg)["run"], self.plan["checks"])
        self.plan.update(validation_scope="broad", broad_reason="Cross-cutting changes require a full pass.")
        self.save()
        self.assertEqual(T.preview(self.ctx)["level"], "release")
        self.assertEqual(T.preview(self.ctx, "quick")["level"], "quick")
        self.mapped()
        self.plan.update(risk="high", risk_controls="Run all checks and preserve the rollback path.")
        self.save()
        with self.assertRaisesRegex(RuntimeError, "low or medium"):
            T.preview(self.ctx, "quick")
        self.assertEqual(T.preview(self.ctx)["level"], "release")
        self.plan.update(risk="low")  # contradictory assessment
        self.save()
        self.assertIn("assessment_error", T.preview(self.ctx))
        self.assertEqual(T.preview(self.ctx)["level"], "release")
        self.plan.pop("change_type")
        self.plan.pop("validation_scope")
        self.project.git("branch", "-f", "main", "HEAD")
        self.save()
        self.assertEqual(T.preview(self.ctx)["level"], "release")

    def test_explicit_deployment_split_requires_fresh_commands_at_release(self):
        self.plan.update(validation_scope="broad", broad_reason="Shared code needs all three feature checks.",
                         deployment_checks=["provider"])
        self.save()
        preview = T.preview(self.ctx)
        self.assertEqual(preview["deferred"], ["provider"])
        self.assertEqual(preview["level"], "feature")
        self.assertEqual(R.preflight(self.root, "demo", self.review)["refresh"], ["components", "grid", "profile"])
        self.assertEqual(self.execute()["state"], "passed")
        feature = R.preflight(self.root, "demo", self.review)
        self.assertTrue(feature["ready"], feature)
        self.assertEqual(feature["refresh"], [])
        self.assertEqual(feature["run"], ["browser"])
        self.assertEqual(feature["plan"]["deferred_deployment"], ["provider"])
        self.assertEqual(len(feature["plan"]["logs"]), 3)
        self.assertEqual(R.preflight(self.root, "demo", self.review, "production")["refresh"], ["provider"])
        for args in (dict(priority="release"), dict(priority="post-merge"), dict(fresh=True)):
            self.assertIn("provider", T.preview(self.ctx, **args)["run"])
        R.write(self.review / "state.json", dict(state="verified", review_plan=feature["plan"]))
        with self.assertRaisesRegex(RuntimeError, "cannot approve"):
            fixtures.F.G.evaluate(self.ctx, target="production")
        self.project.src.write_text("new version")
        self.assertEqual(R.preflight(self.root, "demo", self.review, "feature")["refresh"], ["components", "grid", "profile"])

    def test_cannot_defer_independent_or_reusable_checks(self):
        self.plan["checks"].append("browser")
        for name in ("browser", "components", "unknown"):
            self.plan.update(deployment_checks=[name])
            self.save()
            self.assertFalse(R.preflight(self.root, "demo", self.review, "feature")["ready"])

    def test_review_command_is_explicit_and_validated(self):
        self.mapped()
        self.plan["checks"].append("browser")
        self.plan["development"].update(quick=["browser"], feature=["browser", "grid"])
        self.save()
        self.assertEqual(T.preview(self.ctx)["run"], ["browser", "grid"])
        for ids in (["missing"], ["provider"], [], ["browser", "browser"]):
            with self.subTest(ids=ids), self.assertRaises(RuntimeError):
                self.plan["development"]["quick"] = ids
                self.save()
                T.preview(self.ctx)
        self.mapped()
        self.plan["development"]["inputs"]["profile"] = ["../escape"]
        self.save()
        with self.assertRaisesRegex(RuntimeError, "input paths"):
            T.preview(self.ctx)

    def test_saved_feedback_never_replaces_full_suite_or_unblocks_failure(self):
        out = self.execute()
        self.assertEqual(out["state"], "passed", out["message"])
        self.assertEqual(T.snapshot(self.ctx)["level"], "quick")
        self.assertEqual(T.recorded_run(self.ctx)["state"], "not-run")
        with self.assertRaisesRegex(RuntimeError, "Evidence is not-run"):
            fixtures.F.G.evaluate(self.ctx)
        full = self.execute("release")
        self.assertEqual(full["state"], "passed", full["message"])
        self.assertEqual(self.execute()["state"], "passed")
        self.assertEqual(T.standalone_record(self.runtime), full)
        full.update(state="failed")
        R.write(self.state, full)
        self.assertEqual(self.execute()["state"], "passed")
        self.assertEqual(T.recorded_run(self.ctx)["state"], "failed")
        R.write(self.runtime/"standalone.json", dict(full, state="passed"))
        with self.assertRaisesRegex(RuntimeError, "record changed"):
            T.standalone_record(self.runtime)

    def test_scoped_reuse_never_promotes_an_old_pass_or_extends_age(self):
        self.mapped()
        out = self.execute()
        self.assertEqual(out["state"], "passed", out["message"])
        original = R.read(self.runtime/"check-receipts.json")["profile"]
        (self.root/"src/grid/view.js").write_text("edit")
        self.assertEqual(T.preview(self.ctx)["reuse"], ["profile"])
        self.assertFalse(T.preview(self.ctx, "release")["reuse"])
        out = self.execute()
        self.assertEqual([r["id"] for r in out["results"] if r.get("reused_from")], ["profile"])
        self.assertEqual(R.read(self.runtime/"check-receipts.json")["profile"], original)
        self.assertEqual(T.preview(self.ctx, "release")["run"], ["profile", "provider"])
        with patch.object(R.E.time, "time", return_value=original["at"]+72*3600+1):
            self.assertNotIn("profile", T.preview(self.ctx)["reuse"])
        for name in ("src/common/view.js", "src/grid/package.json", ".env"):
            with self.subTest(name=name):
                f = self.root/name
                f.write_text("changed")
                self.assertEqual(T.preview(self.ctx)["reuse"], [])
                if name == "src/common/view.js":
                    f.write_text("first")
                else:
                    f.unlink()
        (self.root/original["result"]["log"]).write_text("modified")
        self.assertNotIn("profile", T.preview(self.ctx)["reuse"])

    def test_changed_plan_cannot_broaden_queued_job(self):
        with patch.object(T, "hc", return_value={}):
            job = T.launch(self.ctx)
        self.mapped()
        with patch.object(T, "context", return_value=self.ctx), patch.object(R, "check", side_effect=AssertionError):
            T.worker("demo", job["token"])
        self.assertEqual(R.read(self.state)["state"], "incomplete")
        with self.assertRaisesRegex(RuntimeError, "have not passed"):
            T.standalone_record(self.runtime)

    def test_failing_feature_is_not_erased_by_quick(self):
        self.mapped()
        self.suite["checks"][2]["argv"][-1] = "raise SystemExit(2)"
        self.save()
        self.assertEqual(self.execute()["state"], "failed")
        quick = self.execute("quick")
        self.assertEqual(quick["state"], "passed")
        self.assertIn("profile", quick["unresolved"])
        with self.assertRaisesRegex(RuntimeError, "have not passed"):
            T.standalone_record(self.runtime)

    def test_map_file_and_operation_rules(self):
        for name, action, risk in [
            ("docs/page.md","M","low"), ("theme.CSS","M","low"), ("ui/hello.html","A","low"),
            ("photo.jpg","D","low"), ("views/card.php","M","low"), ("src/components/Grid.svelte","M","low"),
            ("src/Grid.ts","M","low"), ("src/routes/+page.server.ts","M","medium"),
            ("src/routes/+server.ts","M","medium"), ("src/routes/+page.ts","M","medium"),
            ("php/services/mail.php","M","medium"), ("src/stores/timer.ts","M","medium"),
            ("src/auth/session.js","A","high"), ("database/user.csv","A","medium"),
            ("data/users.csv","M","high"), ("data/users.csv","D","high"),
            ("storage/picture.png","A","low"), ("storage/profile.json","M","low"),
            ("storage/banner.jpg","D","high"), ("migrations/drop.sql","A","high"),
            ("config/colors.css","A","high"), (".github/README.md","M","high"),
            (".githooks/pre-commit","M","high"), ("app/Dockerfile.prod","A","high"),
            ("docker-compose.dev.yml","M","high"), ("packages/lib/package.json","M","high"),
            (".prettierrc","M","high"), ("eslint.config.js","M","high"), ("content.unknown","A","medium"),
        ]:
            with self.subTest(name=name,action=action):
                self.assertEqual(T.levels.complexity.classify(name,action)[0],risk)

    def make_asset_branch(self):
        if (self.docs/"validation-plan.json").exists():
            self.plan["checks"] = ["grid"]
            self.save()
        self.project.git("branch", "-f", "main", "HEAD")
        (self.root / "home.html").write_text("<h1>Hello</h1>\n")

    def test_combined_diff_staged_untracked_renamed_and_committed(self):
        self.make_asset_branch()
        self.assertEqual(T.preview(self.ctx)["run"], ["bollard-assets", "grid"])
        self.project.commit()
        self.assertEqual(T.preview(self.ctx)["run"], ["bollard-assets", "grid"])
        (self.root/"src/server").mkdir()
        server = self.root/"src/server/query.ts"
        server.write_text("export const x = 1\n")
        self.assertEqual(T.preview(self.ctx)["level"], "feature")
        self.project.git("add", str(server))
        self.assertEqual(T.preview(self.ctx, "quick")["level"], "feature")
        (self.root/".github").mkdir()
        (self.root/".github/config.md").write_text("sensitive")
        self.assertEqual(T.preview(self.ctx)["level"], "release")
        self.project.commit()
        self.project.git("branch","-f","main","HEAD")
        self.project.git("mv", ".github/config.md", "readme.md")
        self.assertEqual(T.preview(self.ctx)["level"], "release")
        with self.assertRaisesRegex(RuntimeError, "low or medium"):
            T.preview(self.ctx, "quick")

    def test_active_html_and_symlinks_do_not_take_the_asset_shortcut(self):
        self.make_asset_branch()
        (self.root/"home.html").write_text("<script>start()</script>")
        self.assertEqual(T.preview(self.ctx)["level"], "feature")
        (self.root/"home.html").write_text("<p>Plain</p>")
        (self.root/"link.md").symlink_to(self.root/"home.html")
        self.assertEqual(T.selection(self.ctx)[2]["level"], "release")

    def test_new_stream_at_an_inherited_merge_only_checks_its_own_assets(self):
        # Simulate a branch cut immediately after main accepted another feature.
        project = self.project
        project.git("branch", "side")
        (self.root/"unrelated").write_text("main")
        project.commit()
        project.git("checkout", "-q", "side")
        (self.root/"other").write_text("other")
        project.commit()
        project.git("checkout", "-q", "codex/demo")
        project.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "merge", "-q", "--no-edit", "side")
        self.assertEqual(T.preview(self.ctx)["priority"], "post-merge")
        self.make_asset_branch()
        self.assertEqual(T.preview(self.ctx)["level"], "quick")
        self.assertEqual(T.preview(self.ctx, priority="post-merge")["level"], "release")

    def test_blank_review_skeleton_needs_no_agent_for_plain_assets(self):
        for name in ("tests-input.json", "validation-plan.json"):
            (self.docs/name).unlink()
        skeleton = dict(version=1, base="main", criteria=[], checks=[])
        R.write(self.docs/"review-input.json", skeleton)
        self.project.commit()
        self.make_asset_branch()
        with patch.object(T, "parent_agent", side_effect=AssertionError("unexpected setup")), \
             patch.object(T, "hc", return_value={}):
            self.assertEqual(T.first(self.ctx)["level"], "quick")
        self.assertEqual(R.read(self.docs/"review-input.json"), skeleton)
        R.write(self.docs/"review-input.json", dict(skeleton, criteria=[{"id": "required"}]))
        with self.assertRaises(RuntimeError):
            T.preview(self.ctx)

    def test_fast_asset_completion_needs_no_model_or_configuration_and_is_never_production(self):
        for name in ("tests-input.json", "review-input.json", "validation-plan.json"):
            (self.docs/name).unlink()
        self.project.commit()
        self.make_asset_branch()
        (self.root/"notes with spaces.md").write_text("Launch notes\n")
        (self.root/"colors.css").write_text("body { color: blue; }\n")
        info = T.preview(self.ctx)
        self.assertEqual(info["run"], ["bollard-assets"])
        with patch.object(T, "parent_agent", side_effect=AssertionError("no setup agent")):
            out = self.execute()
        self.assertEqual(out["state"], "passed", out["message"])
        self.assertIn("3 changed", out["results"][0]["tail"])
        self.assertEqual(T.preview(self.ctx)["reuse"], ["bollard-assets"])
        status = fixtures.F.G.snapshot(self.ctx)
        self.assertEqual(status["state"], "completed", status)
        self.assertFalse(status["independent_review"])
        self.assertEqual(status["missing"], [])
        self.assertEqual(fixtures.F.G.snapshot(self.ctx,target="production")["state"], "blocked")
        with self.assertRaises(RuntimeError):
            fixtures.F.G.evaluate(self.ctx, require_review=True)
        (self.root/"home.html").write_text("changed")
        self.assertEqual(fixtures.F.G.snapshot(self.ctx)["state"],"blocked")

    def test_invalid_image_and_later_ci_edit_fail_closed(self):
        self.make_asset_branch()
        image = self.root/"invalid.PNG"
        image.write_bytes(b"not an image")
        self.assertEqual(self.execute()["state"], "failed")
        image.unlink()
        with patch.object(T, "hc", return_value={}):
            queued = T.launch(self.ctx)
        (self.root/"Dockerfile").write_text("FROM scratch\n")
        with patch.object(T, "context", return_value=self.ctx), patch.object(R,"check",side_effect=AssertionError):
            T.worker("demo", queued["token"])
        self.assertEqual(R.read(self.state)["state"],"incomplete")
        self.assertEqual(T.preview(self.ctx)["level"],"release")

    def test_low_label_cannot_clear_backend_or_infrastructure(self):
        self.make_asset_branch()
        (self.root/"Dockerfile").write_text("FROM scratch\n")
        self.assertEqual(self.execute()["level"], "release")
        with self.assertRaisesRegex(RuntimeError,"high risk"):
            fixtures.F.G.evaluate(self.ctx)

    def test_asset_completion_preserves_an_explicit_plan_and_gaps(self):
        self.make_asset_branch()
        self.assertEqual(self.execute()["state"],"passed")
        self.assertEqual(fixtures.F.G.snapshot(self.ctx)["state"],"blocked")
        self.plan["limitations"] = []
        self.save()
        self.assertEqual(self.execute()["state"], "passed")
        out = fixtures.F.G.snapshot(self.ctx)
        self.assertEqual(out["state"], "completed", out)
        self.assertEqual([x["id"] for x in out["checks"]], ["bollard-assets", "grid"])
        self.assertEqual(fixtures.F.G.snapshot(self.ctx,target="production")["state"], "blocked")

    def test_only_bollard_scratch_suffix_is_housekeeping(self):
        self.make_asset_branch()
        ignore = self.root/".gitignore"
        ignore.write_text(ignore.read_text()+"\n# Temporary and large generated assets\n/scratch/\n")
        self.assertTrue(T.preview(self.ctx)["impact"]["assets"])
        ignore.write_text(ignore.read_text()+"secret-folder/\n")
        self.assertEqual(T.preview(self.ctx)["level"],"release")

    def test_php_scaffold_exception_needs_non_executable_contents(self):
        self.make_asset_branch()
        (self.root/"migrations").mkdir()
        migration = self.root/"migrations/flag.php"
        migration.write_text("<?php return false;\n")
        self.assertEqual(T.preview(self.ctx)["impact"]["risk"], "low")
        migration.write_text("<?php migrate();\n")
        self.assertEqual(T.preview(self.ctx)["impact"]["risk"], "high")
        self.project.git("add", "migrations/flag.php")
        migration.write_text("<?php return false;\n")
        self.assertEqual(T.preview(self.ctx)["impact"]["risk"], "high")

    def test_staged_script_does_not_hide_behind_plain_worktree_markup(self):
        self.make_asset_branch()
        (self.root/"home.html").write_text("<script>start()</script>")
        self.project.git("add","home.html")
        (self.root/"home.html").write_text("<p>Plain</p>")
        self.assertEqual(T.preview(self.ctx)["level"], "feature")

    def test_staged_image_is_checked_even_with_passing_worktree_bytes(self):
        self.make_asset_branch()
        image = self.root/"card.jpg"
        image.write_bytes(b"\xff\xd8\xff" + b"header fixture")
        self.assertEqual(self.execute()["state"], "passed")
        valid = image.read_bytes()
        image.write_bytes(b"corrupt")
        self.project.git("add", "card.jpg")
        image.write_bytes(valid)
        self.assertIn("bollard-assets", T.preview(self.ctx)["run"])
        result = self.execute()
        self.assertEqual(result["state"], "failed")
        self.assertIn("Invalid asset header", result["results"][0]["tail"])
