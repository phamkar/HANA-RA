"""HANA-RA's two launch modes, its bootstrap and its platform handling.

Real launches (subprocesses of main.py and of HANA's launcher) run offscreen
with a test hook that closes the window once the job is loaded; they need
PySide6.  Package installation is never real here: the launcher is faked.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
RA = HERE.parent
REPO = RA.parent
if str(REPO) not in sys.path:      # never in front of HANA_GUI/: that would shadow
    sys.path.append(str(REPO))     # HANA_GUI.py with the HANA_GUI package folder

import fixtures                                                     # noqa: E402
from HANA_RA.startup import bootstrap, platform_support            # noqa: E402
from HANA_RA.integration import hana_launcher as hl                 # noqa: E402

try:
    import PySide6  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def run_main(args, env=None, timeout=120, python=None, script=None):
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', HRS_QUIT_AFTER_LOAD='1',
               HRS_NO_PYMOL='1', HRS_NO_PAUSE='1', **(env or {}))
    cmd = ([str(script)] if script else [python or sys.executable, str(RA / 'main.py')])
    r = subprocess.run(cmd + list(args), capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=timeout, env=env)
    line = next((l for l in r.stdout.splitlines() if l.startswith('[HRS-TEST]')), '')
    return r, line


@unittest.skipUnless(HAVE_QT, 'needs PySide6')
class LaunchModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.job = Path(fixtures.make_job(str(cls.tmp)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_standalone_opens_without_hana(self):
        r, line = run_main(['--dir', str(self.job)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('mode=standalone', line)
        self.assertIn('HANA_Final_Model.pdb', line)
        self.assertIn('hana_gui_imported=False', line)       # HANA's window never loaded
        self.assertIn('tabs=Structure Overview|Restraint Explorer|Interface Analysis|Export & Results', line)

    def test_paths_with_spaces_and_unicode(self):
        odd = self.tmp / 'My HANA jobs éüß α' / 'job 2'
        shutil.copytree(self.job, odd)
        r, line = run_main(['--dir', str(odd)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(str(odd / 'HANA_Best_Results' / 'HANA_Final_Model.pdb'), line)

    def test_structure_and_tables_on_the_command_line(self):
        model2 = self.job / 'HANA_Best_Results' / 'Models' / 'HANA_Dimer_2.pdb'
        table = self.job / 'Cycles' / '3' / 'all_alt_3.tbl'
        r, line = run_main(['--dir', str(self.job), '--structure', str(model2),
                            '--tables', str(table)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('HANA_Dimer_2.pdb', line)
        loaded = next(l for l in r.stdout.splitlines() if l.startswith('[HANA-RA] loaded'))
        self.assertIn('from all_alt_3.tbl', loaded)
        self.assertNotIn('noe.tbl', loaded)

    def test_integrated_launch_through_hana_launcher(self):
        model2 = str(self.job / 'HANA_Best_Results' / 'Models' / 'HANA_Dimer_2.pdb')
        log = self.tmp / 'studio.log'
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', HRS_QUIT_AFTER_LOAD='1',
                   HRS_NO_PYMOL='1')
        with mock.patch.object(hl, 'LOG_PATH', str(log)), mock.patch.dict(os.environ, env):
            proc = hl.launch(str(self.job), sys.executable, {'bg': '#FFFFFF'}, 'Test',
                             structure=model2)
            self.assertEqual(proc.wait(120), 0, log.read_text(encoding='utf-8'))
        text = log.read_text(encoding='utf-8')
        self.assertIn('mode=integrated', text)
        self.assertIn('tabs=Structure Overview|Restraint Explorer|Interface Analysis|Export & Results', text)                          # the same window as standalone
        self.assertIn('HANA_Dimer_2.pdb', text)          # the structure HANA passed
        self.assertNotIn('missing or too old', text)       # bootstrap skipped: HANA checked

    def test_launch_script(self):
        if os.name == 'nt':
            self.skipTest('the .sh launcher is for macOS and Linux')
        r, line = run_main(['--dir', str(self.job)], script=RA / 'launch_hana_ra.sh')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('mode=standalone', line)


class Importing(unittest.TestCase):
    def test_importing_main_opens_nothing(self):
        code = ('import sys; sys.path.insert(0, %r); import HANA_RA.main as m; '
                'print("PySide6" in sys.modules, "HANA_GUI" in sys.modules)' % str(REPO))
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(r.stdout.split(), ['False', 'False'], r.stderr)

    def test_version_needs_no_packages(self):
        r = subprocess.run([sys.executable, str(RA / 'main.py'), '--version'],
                           capture_output=True, text=True,
                           env=dict(os.environ, HRS_NO_INSTALL='1'))
        self.assertEqual(r.returncode, 0)
        self.assertIn('HANA-RA', r.stdout)

    def test_launch_scripts_exist_with_their_line_endings(self):
        sh = (RA / 'launch_hana_ra.sh').read_bytes()
        bat = (RA / 'launch_hana_ra.bat').read_bytes()
        self.assertNotIn(b'\r\n', sh)
        self.assertIn(b'\r\n', bat)
        self.assertIn(b'main.py', bat)
        if os.name != 'nt':
            self.assertTrue(os.access(RA / 'launch_hana_ra.sh', os.X_OK))
            self.assertTrue(os.access(RA / 'HANA-RA.command', os.X_OK))


# ---------------------------------------------------------------------------
class FakeLauncher:
    STUDIO_VENV = '/home/u/.hana/studio-venv'

    def __init__(self, plan, result=None):
        self.plan = plan
        self.result = result
        self.calls = []

    def resolve_environment(self, **kw):
        self.calls.append(kw)
        return self.plan

    def Preparation(self, plan, on_status, on_done):
        result = self.result

        class P:
            def start(s):
                on_status('Collecting scipy>=1.8', 'scipy')
                on_done(result)
                return s

            def cancel(s):
                pass
        return P()


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.out = []
        self.runs = []
        os.environ.pop(bootstrap.SKIP_ENV, None)
        os.environ.pop(bootstrap.NO_INSTALL_ENV, None)

    def boot(self, report, launcher=None):
        with mock.patch('HANA_RA.startup.dependency_checker.check', lambda path: report):
            return bootstrap.ensure_environment(
                ['--dir', 'x'], '/ra/main.py', out=self.out.append, launcher=launcher,
                run=lambda cmd, env: self.runs.append((cmd, env)) or 0)

    MISSING = {'ok': False, 'detail': '', 'results': [
        {'ok': False, 'detail': 'scipy is not installed'}]}

    def test_satisfied_does_nothing(self):
        self.assertIsNone(self.boot({'ok': True, 'results': []}))
        self.assertEqual(self.out, [])

    def test_checked_by_hana_is_not_checked_again(self):
        with mock.patch.dict(os.environ, {bootstrap.SKIP_ENV: sys.executable}), \
                mock.patch('HANA_RA.startup.dependency_checker.check',
                           side_effect=AssertionError('checked twice')):
            self.assertIsNone(bootstrap.ensure_environment([], '/ra/main.py'))

    def test_installs_where_safe_then_starts_with_that_python(self):
        plan = {'status': 'install', 'python': '/venv/bin/python', 'kind': 'current'}
        fake = FakeLauncher(plan, {'ok': True, 'cancelled': False,
                                   'plan': {'python': '/venv/bin/python'}})
        self.assertEqual(self.boot(self.MISSING, fake), 0)
        self.assertTrue(fake.calls[0]['prefer_current'])
        cmd, env = self.runs[0]
        self.assertEqual(cmd, ['/venv/bin/python', '/ra/main.py', '--dir', 'x'])
        self.assertEqual(env[bootstrap.SKIP_ENV], '/venv/bin/python')
        self.assertTrue(any('scipy is not installed' in o for o in self.out))

    def test_unsafe_environment_is_explained_not_forced(self):
        plan = {'status': 'blocked', 'python': '/usr/bin/python3', 'kind': 'explicit',
                'reason': 'it is externally managed (PEP 668)'}
        self.assertEqual(self.boot(self.MISSING, FakeLauncher(plan)), 2)
        text = '\n'.join(self.out)
        self.assertIn('externally managed', text)
        self.assertIn('-m pip install -r', text)              # a manual procedure
        self.assertEqual(self.runs, [])

    def test_failed_installation(self):
        plan = {'status': 'create', 'python': '/h/.hana/studio-venv/bin/python', 'kind': 'x'}
        fake = FakeLauncher(plan, {'ok': False, 'cancelled': False, 'summary': 'No internet',
                                   'log_path': '/h/.hana/logs/x.log'})
        self.assertEqual(self.boot(self.MISSING, fake), 1)
        self.assertIn('No internet', '\n'.join(self.out))
        self.assertEqual(self.runs, [])

    def test_no_install_mode(self):
        with mock.patch.dict(os.environ, {bootstrap.NO_INSTALL_ENV: '1'}):
            self.assertEqual(self.boot(self.MISSING, FakeLauncher(None)), 2)
        self.assertIn('Not installing', '\n'.join(self.out))


class EnvironmentChoice(unittest.TestCase):
    def test_which_environments_are_the_users(self):
        c = hl._chosen_environment
        self.assertTrue(c({'in_venv': True, 'prefix': '/home/u/proj/.venv'}, {}))
        self.assertTrue(c({'conda': True, 'prefix': '/home/u/miniforge3/envs/nmr'},
                          {'CONDA_PREFIX': '/home/u/miniforge3/envs/nmr'}))
        self.assertFalse(c({'conda': True, 'prefix': '/home/u/miniforge3/envs/nmr'}, {}))
        self.assertFalse(c({'conda': True, 'prefix': '/Applications/PyMOL.app/Contents'},
                           {'CONDA_PREFIX': '/Applications/PyMOL.app/Contents'}))
        self.assertFalse(c({'in_venv': False, 'prefix': '/usr'}, {}))

    def test_prefer_current_completes_an_active_venv_but_not_a_system_python(self):
        tmp = tempfile.mkdtemp()
        try:
            with mock.patch.object(hl, 'STATE_PATH', os.path.join(tmp, 's.json')), \
                    mock.patch.object(hl, 'STUDIO_VENV', os.path.join(tmp, 'studio-venv')):
                os.environ.pop(hl.ENV_PYTHON, None)
                base = {'ok': False, 'python_ok': True, 'writable': True, 'pip': '24',
                        'externally_managed': False, 'site_dirs': [tmp], 'error': '',
                        'results': [{'ok': False, 'detail': 'scipy is not installed'}]}
                venv = dict(base, in_venv=True, prefix=os.path.join(tmp, 'venv'))
                hl.forget()
                plan = hl.resolve_environment(hana_python=sys.executable, prefer_current=True,
                                              check=lambda py: dict(venv, python=py))
                self.assertEqual((plan['status'], plan['kind']), ('install', 'current'))
                system = dict(base, in_venv=False, prefix='/usr')
                hl.forget()
                plan = hl.resolve_environment(hana_python=sys.executable, prefer_current=True,
                                              check=lambda py: dict(system, python=py))
                self.assertNotEqual(plan['kind'], 'current')     # never the system Python
                self.assertEqual(plan['status'], 'create')        # ~/.hana/studio-venv
        finally:
            hl.forget()
            shutil.rmtree(tmp)


class Platform(unittest.TestCase):
    def test_background_process_flags(self):
        with mock.patch.object(platform_support, 'IS_WINDOWS', False):
            self.assertEqual(platform_support.background_popen_kwargs(), {'start_new_session': True})
        with mock.patch.object(platform_support, 'IS_WINDOWS', True):
            kw = platform_support.background_popen_kwargs()
            self.assertEqual(set(kw), {'creationflags'})
            self.assertTrue(kw['creationflags'] & 0x00000200)       # new process group
            self.assertTrue(kw['creationflags'] & 0x08000000)       # no console window
            self.assertFalse(platform_support.background_popen_kwargs(hide_console=False)
                             ['creationflags'] & 0x08000000)

    def test_venv_layouts(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            win = tmp / 'win' / 'Scripts' / 'python.exe'
            nix = tmp / 'nix' / 'bin' / 'python'
            for p in (win, nix):
                p.parent.mkdir(parents=True)
                p.write_text('')
            self.assertEqual(platform_support.python_in_venv(tmp / 'win'), str(win))
            self.assertEqual(platform_support.python_in_venv(tmp / 'nix'), str(nix))
            self.assertIsNone(platform_support.python_in_venv(tmp / 'none'))
        finally:
            shutil.rmtree(tmp)

    def test_settings_shared_with_hana(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            with mock.patch.object(platform_support, 'hana_home', lambda: tmp):
                platform_support.save_settings(theme='Modern Blue', studio_pymol='/x/PyMOL.app')
                platform_support.save_settings(theme_palette={'bg': '#123456'})
                data = json.loads((tmp / 'gui_settings.json').read_text(encoding='utf-8'))
                self.assertEqual(data['studio_pymol'], '/x/PyMOL.app')
                self.assertEqual(data['theme_palette'], {'bg': '#123456'})
        finally:
            shutil.rmtree(tmp)


@unittest.skipUnless(HAVE_QT, 'needs PySide6')
class StandaloneGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def pump(self, cond, timeout=20):
        import time
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_theme_without_importing_hana(self):
        from HANA_RA.gui import theme
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('HRS_PALETTE', None)
            with mock.patch.object(platform_support, 'load_settings',
                                   lambda: {'theme': 'Cute Pink',
                                            'theme_palette': {'bg': '#FDF8FB'}}):
                pal, name, logo = theme.load_palette()
            self.assertEqual((pal['bg'], name), ('#FDF8FB', 'Cute Pink'))
            self.assertEqual(pal['action'], theme.FALLBACK['action'])
            self.assertTrue(logo.endswith(os.path.join('assets', 'hana_logo.png')))
            with mock.patch.object(platform_support, 'load_settings', lambda: {}):
                self.assertEqual(theme.load_palette()[0], theme.FALLBACK)
        # in a fresh process: other test modules here import HANA_GUI themselves
        code = ('import sys; sys.path.insert(0, %r); from HANA_RA.gui import theme; '
                'theme.load_palette(); print("HANA_GUI" in sys.modules)' % str(REPO))
        r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), 'False', r.stderr)

    def test_pymol_missing_dialog_then_found(self):
        from HANA_RA.gui.main_window import MainWindow
        from HANA_RA.gui import pymol_dialog
        missing = {'status': 'not_installed', 'command': None, 'where': '', 'version': '',
                   'detail': '', 'tried': [], 'evidence': []}
        found = {'status': 'ok', 'command': ['/fake/PyMOL'], 'where': '/fake/PyMOL.app',
                 'version': '3.1', 'detail': '', 'tried': [], 'evidence': []}
        answers = [missing, missing, found]
        calls, opened = [], []

        def detect(**kw):
            calls.append(kw)
            return answers[min(len(calls), len(answers)) - 1]
        os.environ.pop('HRS_PYMOL_COMMAND', None)
        with mock.patch.object(hl, 'detect_pymol', detect), \
                mock.patch.object(pymol_dialog.QDesktopServices, 'openUrl',
                                  lambda url: opened.append(url.toString()) or True), \
                mock.patch('HANA_RA.gui.main_window.PymolWorker.connect_pymol', lambda self: None):
            w = MainWindow(directory='', autostart_pymol=True)
            w.show()
            self.assertTrue(self.pump(lambda: w.pymol_dialog is not None))
            d = w.pymol_dialog
            self.assertEqual(d.windowTitle(), 'PyMOL Installation Required')
            self.assertEqual(d.heading.text(), 'PyMOL could not be detected on your system.')
            self.assertIn('https://www.pymol.org/', d.link.text())
            self.assertEqual(d.buttons['download'].objectName(), 'primary')
            d.buttons['download'].click()
            d.link.linkActivated.emit('https://www.pymol.org/')
            self.assertEqual(opened, ['https://www.pymol.org/'] * 2)
            d.buttons['check'].click()                         # still missing
            self.assertTrue(self.pump(lambda: len(calls) == 2 and
                                      'Still not available' in d.status.text()))
            self.assertTrue(calls[1]['force'])
            d.buttons['check'].click()                         # found now
            self.assertTrue(self.pump(lambda: w.pymol_verified))
            self.assertIsNone(w.pymol_dialog)
            self.assertEqual(json.loads(os.environ['HRS_PYMOL_COMMAND']), ['/fake/PyMOL'])
            w.close()
        os.environ.pop('HRS_PYMOL_COMMAND', None)

    def test_cancel_keeps_the_analyzer_usable(self):
        from HANA_RA.gui.main_window import MainWindow
        missing = {'status': 'not_installed', 'command': None, 'where': '', 'version': '',
                   'detail': '', 'tried': [], 'evidence': []}
        os.environ.pop('HRS_PYMOL_COMMAND', None)
        with mock.patch.object(hl, 'detect_pymol', lambda **kw: missing):
            w = MainWindow(directory=self.job, autostart_pymol=True)
            w.show()
            self.assertTrue(self.pump(lambda: w.pymol_dialog is not None))
            w.pymol_dialog.buttons['cancel'].click()
            self.assertTrue(self.pump(lambda: w.session.structure is not None and not w.busy))
            self.assertIsNone(w.pymol_dialog)
            self.assertFalse(w.autostart_pymol)
            self.assertGreater(w.model.rowCount(), 0)           # analysis without 3D view
            w.session.restraints._undo.clear()
            w.close()


if __name__ == '__main__':
    unittest.main()
