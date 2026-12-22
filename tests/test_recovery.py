"""Run the recovery CLI against real local Git remotes; no network or agents."""
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

import repo_auto_confirm as policy

RECOVER = Path(__file__).with_name('work-recover.py')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'repo'
        self.root.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        (self.root / 'README.md').write_text('base\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.git('branch', '-M', 'main')
        self.origin = self.base / 'origin.git'
        sp.run(['git', 'clone', '--bare', str(self.root), str(self.origin)], check=True, capture_output=True)
        self.git('remote', 'add', 'origin', str(self.origin))
        self.runtime = self.base / 'state/repo-tools'
        self.state = self.runtime / 'work/key'
        self.trees = self.base / 'repo-worktrees'
        self.target = self.trees / 'demo'
        self.record = self.state / 'demo/state.env'

    def git(self, *args):
        return sp.check_output(['git', '-C', str(self.root), *args], stderr=sp.PIPE).decode().strip()

    def recover(self, existing=False):
        result = sp.run([os.sys.executable, str(RECOVER), str(self.root), str(self.state), str(self.trees), str(self.runtime), 'demo', *(['--existing-only'] if existing else [])], capture_output=True, text=True)
        return result

    def existing_tree(self):
        self.git('worktree', 'add', '-b', 'codex/demo', str(self.target), 'main')

    def prepare_with_default_on(self):
        argv = [str(RECOVER), str(self.root), str(self.state), str(self.trees), str(self.runtime), 'demo']
        self.addCleanup(os.umask, os.umask(0o077))
        with patch.object(os.sys, 'argv', argv), patch.object(policy, 'new_stream_default', return_value=True):
            runpy.run_path(str(RECOVER), run_name='__main__')

    def test_direct_creation_uses_host_default(self):
        self.prepare_with_default_on()
        self.assertTrue(policy.Stream(self.target, 'demo').enabled())

    def test_pushed_branch_recovery_does_not_inherit_host_default(self):
        self.git('push', 'origin', 'main:refs/heads/codex/demo')
        self.git('update-ref', '-d', 'refs/remotes/origin/codex/demo')
        self.prepare_with_default_on()
        self.assertFalse(policy.Stream(self.target, 'demo').enabled())

    def test_new_stream_uses_origin_main_and_writes_private_state(self):
        result = self.recover()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git('-C', str(self.target), 'branch', '--show-current'), 'codex/demo')
        self.assertEqual(self.git('-C', str(self.target), 'rev-parse', 'HEAD'), self.git('rev-parse', 'main'))
        self.assertEqual(self.git('-C', str(self.target), 'check-ignore', 'scratch/probe'), 'scratch/probe')
        self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)
        self.assertIn('SLOT=1\n', self.record.read_text())
        before = self.record.read_bytes()
        self.assertEqual(self.recover(existing=True).returncode, 0)
        self.assertEqual(self.record.read_bytes(), before)

    def test_work_launch_prepares_missing_compose_but_explicit_start_requires_it(self):
        env = dict(os.environ, XDG_STATE_HOME=str(self.base / 'state'))
        env.pop('COMPOSE_FILE', None)
        def work(*args):
            return sp.run(['zsh', str(RECOVER.with_name('work')), *args],
                          cwd=self.root, env=env, capture_output=True, text=True)
        prepared = work('prepare', 'demo')
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        opened = work('_herdr-start', 'demo', '--if-configured')
        self.assertEqual(opened.returncode, 0, opened.stderr)
        self.assertTrue((self.target / 'docs/handoffs/demo/context.md').is_file())
        self.assertEqual(list(self.runtime.rglob('compose.env')), [])
        prompt = work('agent-prompt', 'demo')
        self.assertEqual(prompt.returncode, 0, prompt.stderr)
        self.assertIn('create a minimal root compose.yaml', prompt.stdout)
        required = work('_herdr-start', 'demo')
        self.assertNotEqual(required.returncode, 0)
        self.assertIn('no Compose file', required.stderr)
        (self.target / 'compose.yaml').touch()
        self.assertNotIn('create a minimal root compose.yaml', work('agent-prompt', 'demo').stdout)

    def stack(self):
        # Exercise the zsh launcher and real worktree discovery without a daemon.
        docker = self.base / 'docker'
        docker.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if '--format' not in args:
    assert args in (['compose', 'config'], ['compose', 'up', '-d', '--build'])
    sys.exit(0)
assert not any(k.startswith('COMPOSE_') for k in os.environ)
assert Path(args[args.index('--project-directory') + 1]).samefile(Path.cwd())
assert Path(args[args.index('-f') + 1]).samefile('compose.yaml')
values = {}
for i, arg in enumerate(args):
    if arg == '--env-file':
        for line in Path(args[i + 1]).read_text().splitlines():
            if not line or line.startswith('#'):
                continue
            if 'COMPOSE_' in line or '=' not in line:
                sys.exit('invalid: ' + line)
            key, value = line.split('=', 1)
            values[key] = value
env = {k: values.get(k) for k in ('KEY', 'MAP', 'BLANK')}
env['API'] = os.environ['VITE_API_BASE_URL']
print(json.dumps({'services': {'app': {'container_name': 'app', 'environment': env,
                                      'ports': [{'published': '5174'}]}}}))
""")
        docker.chmod(0o755)
        env = dict(os.environ, XDG_STATE_HOME=str(self.base / 'state'),
                   PATH=str(self.base) + os.pathsep + os.environ['PATH'])
        self.existing_tree()
        (self.target / 'compose.yaml').touch()

        def work(*args):
            return sp.run(['zsh', str(RECOVER.with_name('work')), *args],
                          cwd=self.target, env=env, capture_output=True, text=True)
        result = work('prepare', 'demo')
        self.assertEqual(result.returncode, 0, result.stderr)
        return work, next(self.runtime.rglob('state.env')).parent

    def test_start_from_linked_checkout_refreshes_shared_and_local_settings(self):
        work, state = self.stack()
        record = state / 'state.env'
        self.assertIn('ENV_SOURCE_ROOT=' + str(self.root) + '\n', record.read_text())
        # Simulate an old Studio record and a cached empty example.
        record.write_text(record.read_text().replace('ENV_SOURCE_ROOT=' + str(self.root),
                                                     'ENV_SOURCE_ROOT=' + str(self.target)))
        (state / 'compose.env').write_text('KEY=\n')
        model = state / 'compose.work.json'
        model.write_text('{}')
        shared = self.root / '.env'
        shared.write_text('KEY=shared\nMAP=base\nBLANK=base\nUNUSED=private\nCOMPOSE_FILE=other\n')
        local = self.target / '.env'
        (self.target / '.env.example').write_text('KEY=example\n')

        def start():
            result = work('_herdr-start', 'demo', '--if-configured')
            self.assertEqual(result.returncode, 0, result.stderr)
            config = json.loads(model.read_text())
            app = config['services']['app']
            self.assertEqual(app['ports'][0]['published'], '5274')
            self.assertEqual(app['container_name'], config['name'] + '-app')
            self.assertEqual(app['environment']['API'], 'http://localhost:5273/api')
            self.assertNotIn('private', model.read_text())
            for path in (state / 'compose.env', model):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual((state / 'compose.env').read_text(),
                             'VITE_API_BASE_URL=http://localhost:5273/api\n')
            return app['environment']

        self.assertEqual(start()['KEY'], 'shared')
        self.assertFalse(os.path.lexists(local))
        shared.write_text('KEY=rotated\nMAP=base\nBLANK=base\n')
        local.write_text('MAP=local\nBLANK=\nexport COMPOSE_PROFILES=foreign\nVITE_API_BASE_URL=wrong\n')
        values = start()
        self.assertEqual((values['KEY'], values['MAP'], values['BLANK']), ('rotated', 'local', ''))
        local.unlink()
        self.assertEqual(start()['MAP'], 'base')

    def test_compose_example_fallback_and_invalid_env_keeps_last_good_model(self):
        work, state = self.stack()
        (self.target / '.env.example').write_text('KEY=example\n')
        result = work('_herdr-start', 'demo')
        self.assertEqual(result.returncode, 0, result.stderr)
        files = [state / 'compose.env', state / 'compose.work.json']
        before = [p.read_bytes() for p in files]
        self.assertIn(b'example', before[1])
        (self.root / '.env').write_text('private-invalid-line\n')
        failed = work('_herdr-start', 'demo')
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn('private-invalid-line', failed.stdout + failed.stderr)
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_existing_only_does_not_invent_branch(self):
        result = self.recover(existing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no replacement created', result.stderr)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.record.exists())

    def test_cached_remote_branch_recovers_offline(self):
        self.git('update-ref', 'refs/remotes/origin/codex/demo', 'main')
        self.git('remote', 'set-url', 'origin', str(self.base / 'absent.git'))
        result = self.recover(existing=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('no network required', result.stderr)

    def test_unreachable_origin_does_not_create_replacement(self):
        self.git('remote', 'set-url', 'origin', str(self.base / 'absent.git'))
        result = self.recover()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no branch was created', result.stderr)
        self.assertEqual(self.git('branch', '--list', 'codex/demo'), '')
        self.assertFalse(self.target.exists())

    def test_existing_dirty_checkout_is_reused_unchanged(self):
        self.existing_tree()
        (self.target / 'README.md').write_text('uncommitted work\n')
        result = self.recover(existing=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.target / 'README.md').read_text(), 'uncommitted work\n')
        self.assertIn('Recovering existing checkout', result.stderr)

    def test_registered_missing_checkout_is_not_recreated(self):
        self.existing_tree()
        self.target.rename(self.base / 'moved')
        before = self.git('worktree', 'list', '--porcelain')
        result = self.recover(existing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('metadata was preserved', result.stderr)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.git('worktree', 'list', '--porcelain'), before)

    def test_saved_checkout_on_wrong_branch_is_refused(self):
        self.assertEqual(self.recover().returncode, 0)
        before = self.record.read_bytes()
        self.git('-C', str(self.target), 'checkout', '-qb', 'other')
        result = self.recover(existing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nothing changed', result.stderr)
        self.assertEqual(self.record.read_bytes(), before)

    def test_scratch_symlink_is_not_accepted_as_ready(self):
        self.existing_tree()
        outside = self.base / 'outside'
        outside.mkdir()
        (self.target / 'scratch').symlink_to(outside)
        result = self.recover(existing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('real directory', result.stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_tracked_scratch_is_refused_even_with_saved_state(self):
        self.assertEqual(self.recover().returncode, 0)
        before = self.record.read_bytes()
        (self.target / 'scratch/keep.txt').write_text('tracked\n')
        self.git('-C', str(self.target), 'add', '-f', 'scratch/keep.txt')
        result = self.recover(existing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tracked files', result.stderr)
        self.assertEqual(self.record.read_bytes(), before)
