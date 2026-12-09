from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import repo_reboot as R


class BootRecovery(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.home/'state'
        stack.enter_context(patch.object(R, 'STATE', self.state))
        stack.enter_context(patch.object(R, 'SNAPSHOT', self.state/'reboot.json'))
        self.boot = stack.enter_context(patch.object(R, 'boot_id', return_value='first'))
        self.root = self.home/'demo'
        self.root.mkdir()
        stack.enter_context(patch.dict(os.environ, {'CODEX_HOME': str(self.home/'codex')}))
        self.chat = '00000000-0000-4444-8000-000000000001'
        self.history = self.home/'codex'/'sessions'/('rollout-'+self.chat+'.jsonl')
        self.history.parent.mkdir(parents=True)
        self.history.write_text(json.dumps({'payload':{'id':self.chat, 'cwd':str(self.root)}})+'\n')
        self.row = dict(address='t1', keep=True, pid=20, created_ms=100, cwd=str(self.root), state='live',
                        labels={'repo-tools.'+key:value for key,value in
                                dict(provider='codex', agent='codex', repo='a'*16, role='work',
                                     stream='demo', checkout=str(self.root)).items()})
        self.rows = [dict(address='t1', agent='codex', cwd=str(self.root))]
        stack.enter_context(patch.object(R, 'inventory', side_effect=lambda:self.rows))
        self.get = stack.enter_context(patch.object(R, 'terminal', return_value=self.row))
        stack.enter_context(patch.object(R.os, 'getcwd', return_value=str(self.root)))
        self.web = R.Container('running', self.root, 'demo', 'web', '', '')
        self.containers = {'a'*64:self.web, 'b'*64:self.web._replace(status='exited'),
                           'c'*64:self.web._replace(folder=self.home)}
        self.docker = stack.enter_context(patch.object(R, 'docker_rows', side_effect=lambda:dict(self.containers)))
        self.started = []
        self.output = stack.enter_context(patch.object(R, 'output', side_effect=self.command))

    def command(self, *args, **opts):
        if args[0] == 'ps':
            return '20 1 /bin/zsh\n21 20 /bin/launcher\n22 21 /bin/codex'
        if args[:4] == ('lsof', '-a', '-p', '22'):
            return 'n'+str(self.history)
        if args[0] == 'sysctl':
            return '{ sec = 1796231395, usec = 7 }'
        if args[:2] == ('docker', 'inspect'):
            return 'exited 2025-01-01T18:00:01.123456789Z'
        if args[0] == 'git':
            return 'codex/demo'
        if args[:2] == ('docker','start'):
            self.started.append(args[2])
            return args[2]
        self.fail(f'unexpected subprocess {args}')

    def snapshot(self):
        return json.loads(R.SNAPSHOT.read_text())

    def reboot(self):
        R.tick()
        self.boot.return_value = 'second'
        self.rows[0]['agent'] = 'zsh'
        self.containers['a'*64] = self.web._replace(status='exited')
        R.tick()

    def test_reboot_same_shell_only_once_then_docker_when_chat_returns(self):
        R.tick()
        self.assertIsNone(R.claim('t1',20))  # Same boot.
        self.reboot()
        self.assertIsNone(R.claim('t1',999))  # Nested or different shell.
        self.assertEqual(R.claim('t1',20)['chat'],self.chat)
        self.assertIsNone(R.claim('t1',20))
        R.tick()
        self.assertEqual(self.started,[])
        self.rows[0]['agent'] = 'codex'
        self.docker.side_effect = subprocess.TimeoutExpired('docker',8)
        R.tick()
        self.docker.side_effect = lambda:dict(self.containers)
        R.tick()
        R.tick()
        self.assertEqual(self.started,['a'*64])

    def test_closed_stream_removed_from_pending_live_and_docker_only_for_same_checkout(self):
        R.tick()
        entry=self.snapshot()['live']['t1']
        with R.state() as data:
            for name in ('pending','live','docker'):
                data[name]={'t1':entry,'t2':dict(entry,repo='b'*16),'t3':dict(entry, directory=[1,2])}
        R.forget_closed_stream(entry['directory'],entry['repo'],entry['stream'])
        for name in ('pending','live','docker'):
            self.assertEqual(set(self.snapshot()[name]),{'t2','t3'})

    def test_normal_exit_cancels_even_between_snapshots(self):
        R.tick()
        R.forget_closed_chat('t1')
        self.boot.return_value = 'second'
        self.assertIsNone(R.claim('t1',20))

    def test_shells_and_closed_chats_drop_from_next_snapshot(self):
        R.tick()
        self.rows[0]['agent'] = 'zsh'
        R.tick()
        self.assertEqual(self.snapshot()['live'],{})

    def test_reused_address_or_archived_chat_is_not_resumed(self):
        self.reboot()
        self.row['created_ms'] += 1
        self.assertIsNone(R.claim('t1',20))
        self.row['created_ms'] -= 1
        self.rows[0]['agent'] = 'codex'
        R.tick()
        self.boot.return_value = 'third'
        self.history.unlink()
        self.assertIsNone(R.claim('t1',20))

    def test_duplicate_role_or_handoff_skips_restore(self):
        self.reboot()
        self.rows.append(dict(self.rows[0],address='t2'))
        self.assertIsNone(R.claim('t1',20))
        self.rows.pop()
        self.rows[0]['agent']='codex'
        R.tick()
        self.boot.return_value='third'
        marker = self.state/'agents'/('a'*16)/'demo'/'work.take'
        marker.parent.mkdir(parents=True)
        marker.touch()
        self.assertIsNone(R.claim('t1',20))

    def test_containers_removed_replaced_paused_or_moved_are_not_started(self):
        self.reboot()
        R.claim('t1',20)
        self.rows[0]['agent']='codex'
        self.containers={'a'*64:self.web._replace(status='exited', folder=self.home),
                         'd'*64:self.web._replace(status='exited')}
        R.tick()
        self.assertEqual(self.started,[])
        self.assertEqual(self.snapshot()['docker'],{})

    def test_waits_for_only_the_recorded_database_to_be_healthy(self):
        db = self.web._replace(service='db', health='Up (health: starting)')
        web = self.web._replace(dependencies='db:service_healthy:false,migrate:service_completed_successfully:false')
        rows = {'db':db, 'web':web}
        self.assertFalse(R.ready(web,rows,list(rows)))
        rows['db'] = db._replace(health='Up (healthy)')
        self.assertTrue(R.ready(web,rows,list(rows)))

    def test_manually_started_then_stopped_after_reboot_is_left_stopped(self):
        with patch.object(R,'output', return_value='exited 2026-12-02T17:21:56.761255016Z') as run:
            R.start_if_still_stopped('a'*64, 1796231395)
            self.assertEqual(run.call_count,1)

    def test_login_shell_can_recover_before_sampler_starts_on_new_boot(self):
        R.tick()
        self.boot.return_value = 'second'
        self.rows[0]['agent'] = 'zsh'
        with patch.dict(os.environ, HC_TERMINAL_ID='t1'), patch.object(os, 'execvp') as launch:
            R.restore_shell(20)
            R.restore_shell(20)
            launch.assert_called_once()
            argv = launch.call_args.args[1]
            self.assertEqual(argv,[str(R.BIN/'work'), '_herdr-pane', 'demo', '--agent', 'codex',
                                   '--mode', 'resume', '--resume-id', self.chat])

    def test_reboot_sets_colors_in_original_terminal_before_exec(self):
        folder = self.state/'agents'/('a'*16)/'demo'
        folder.mkdir(parents=True)
        colors = {'fg':'#123456', 'bg':'#abcdef'}
        R.colors.remember_display(folder, colors)
        self.reboot()
        with patch.dict(os.environ, HC_TERMINAL_ID='t1'), patch.object(R.colors.sys, 'stdout') as tty:
            tty.isatty.return_value = True
            def verify(program, args):
                tty.write.assert_called_once_with('\x1b]10;#123456\x07\x1b]11;#abcdef\x07')
                tty.flush.assert_called_once()
                self.assertEqual(json.loads(os.environ[R.colors.ENV]), colors)
                self.assertEqual(args[-1], self.chat)
            with patch.object(os, 'execvp', side_effect=verify) as launch:
                R.restore_shell(20)
                launch.assert_called_once()
