"""Pin recovery uses only existing terminal identities and survives picker races."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import repo_tui_common as tui
from test_dashboard import module


def terminal(address, **labels):
    tags = dict(repo='repository', checkout='/worktree', role='studio', agent='codex', stream='example')
    tags.update(labels)
    return dict(address=address, state='live', labels={'repo-tools.' + k: v for k,v in tags.items()})


class PinRecovery(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        path = Path(self.folder.name)
        self.manager = module('manager', 'repo-tui')
        self.backend = Mock()
        for target, name, value in [(tui, 'runtime', lambda: path),
                                    (self.manager, 'runtime', lambda: path),
                                    (self.manager, 'Backend', lambda: self.backend)]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.old = terminal('box/old')
        self.new = terminal('box/new', profile='studio')
        self.rows = [self.new]
        self.missing = RuntimeError(json.dumps({'error': {'kind':'not_found'}}))
        self.current = self.missing
        tui.update('top', lambda _: self.old)

        def hc(command, *args):
            if command == 'ls':
                return {'terminals': [dict(address=r['address'], state=r['state']) for r in self.rows]}
            self.assertEqual(command, 'get')
            if args[0] == self.old['address']:
                if isinstance(self.current, Exception):
                    raise self.current
                return self.current
            return next(r for r in self.rows if r['address'] == args[0])

        self.backend.hc.side_effect = hc
        self.backend.verify.side_effect = lambda row: row

    def test_launch_recovers_missing_or_finished(self):
        for current in (self.missing, dict(self.old, state='finished')):
            self.current = current
            tui.update('top', lambda _: self.old)
            self.manager.seed()
            self.assertEqual(tui.lane_state('top'), self.new)
            self.assertEqual(tui.lane_state('bottom'), {})

    def test_ambiguous_and_unrelated_terminals_are_left_alone(self):
        for rows in ([self.new, terminal('box/second')], [], [terminal('other/new')],
                     [terminal('box/new', repo='other')], [terminal('box/new', checkout='/other')],
                     [terminal('box/new', role='work')], [terminal('box/new', profile='editor')],
                     [terminal('box/new', agent='cursor')], [dict(self.new, parent='parent')]):
            self.rows = rows
            self.manager.seed()
            self.assertEqual(tui.lane_state('top'), self.old)
        self.backend.verify.assert_not_called()

    def test_network_failure_and_healthy_pin_do_not_trigger_discovery(self):
        for current in (RuntimeError('host offline'), self.old):
            self.current = current
            self.backend.reset_mock()
            self.manager.seed()
            self.backend.hc.assert_called_once_with('get', self.old['address'])

    def test_picker_wins_during_lookup(self):
        picked = terminal('box/user-choice', stream='another')
        def verify(row):
            tui.update('top', lambda _: picked)
            return row
        self.backend.verify.side_effect = verify
        self.manager.seed()
        self.assertEqual(tui.lane_state('top'), picked)

    def test_running_controls_schedule_recovery_on_missing_lead(self):
        from concurrent.futures import Future
        from repo_tui_panel import Panel
        panel = Panel.__new__(Panel)
        panel.lane, panel.view, panel.row, panel.address = 'top', 'panel', self.old, self.old['address']
        panel.cache, panel.errors, panel.b = {'lead':self.old}, {}, self.backend
        missing = Future()
        missing.set_exception(self.missing)
        panel.pending = {'lead':(panel.address, missing)}
        panel.fetch = Mock(side_effect=lambda key, fn, period: fn())
        panel.collect()
        self.assertEqual(tui.lane_state('top'), self.new)
        self.assertNotIn('lead', panel.cache)
