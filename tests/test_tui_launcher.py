import importlib.machinery
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import repo_tui_common as C


class TuiLauncher(unittest.TestCase):
    def test_restored_panes_reuse_saved_roles_without_splitting_or_launching(self):
        module = types.ModuleType('tui_launcher')
        importlib.machinery.SourceFileLoader('tui_launcher', 'repo-tui').exec_module(module)
        layout = {'top': {'panel': 'p1', 'conversation': 'p3'},
                  'bottom': {'panel': 'p2', 'conversation': 'p4', 'info': 'p5'}}
        with TemporaryDirectory() as tmp, patch.object(module, 'runtime', return_value=Path(tmp)), \
                patch.object(module, 'layout', return_value=layout), patch.object(module, 'native') as native:
            for pane, expected in [('p1', ('top', 'panel')), ('p3', ('top', 'conversation')),
                                   ('p4', ('bottom', 'conversation')), ('p5', ('bottom', 'info')), ('other', None)]:
                with self.subTest(pane=pane), patch.dict(module.os.environ, HERDR_PANE_ID=pane):
                    self.assertEqual(module.bootstrap(), expected)
            self.assertTrue(all(call.args[:2] == ('pane', 'get') for call in native.call_args_list))

    def test_missing_terminal_explains_install_without_seeding(self):
        module = types.ModuleType('tui_launcher')
        importlib.machinery.SourceFileLoader('tui_launcher', 'repo-tui').exec_module(module)
        with patch.object(C.shutil, 'which', return_value=None), patch.object(module, 'seed') as seed:
            with self.assertRaisesRegex(RuntimeError, 'brew install herdr'):
                module.launch()
            seed.assert_not_called()

    def test_terminal_search_includes_package_manager_paths(self):
        with patch.object(C.shutil, 'which', return_value='/opt/homebrew/bin/herdr') as which:
            self.assertEqual(C.tui_binary('/usr/bin:/bin'), '/opt/homebrew/bin/herdr')
            paths = which.call_args.kwargs['path'].split(':')
            self.assertIn('/opt/homebrew/bin', paths)
            self.assertIn('/usr/local/bin', paths)
            self.assertIn(str(C.Path.home()/'.local/bin'), paths)
