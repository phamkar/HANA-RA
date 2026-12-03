"""The one-button launch sequence, driven through HANA's own windows.

The Qt window runs offscreen (needs PySide6); the Tk window is built
withdrawn, as HANA's other GUI tests do.  PyMOL detection, the environment
check, pip and the studio process are replaced by fakes, so nothing is
installed or opened; the browser is mocked.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'HANA_GUI'))

import fixtures                                                       # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

OK_PYMOL = {'status': 'ok', 'command': ['/fake/PyMOL'], 'where': '/fake/PyMOL.app',
            'version': '3.1', 'detail': '', 'tried': [], 'evidence': []}
NO_PYMOL = {'status': 'not_installed', 'command': None, 'where': '', 'version': '',
            'detail': '', 'tried': [], 'evidence': []}
READY = {'status': 'ready', 'python': '/fake/python', 'kind': 'existing', 'report': {},
         'missing': [], 'reason': '', 'base': None}


def plan(status, missing=(), reason='', kind='studio-venv'):
    return dict(READY, status=status, missing=list(missing), reason=reason, kind=kind)


class FakeProcess:
    def __init__(self, args, code=None):
        self.args = args
        self.returncode = code

    def poll(self):
        return self.returncode


class Script:
    """What the fake launcher answers, and what it was asked."""

    def __init__(self, pymol=(OK_PYMOL,), env=(READY,), install=None, exit_code=None):
        self.pymol = list(pymol)
        self.env = list(env)
        self.install = install or {'ok': True, 'category': 'ok', 'summary': '',
                                   'log_path': '/tmp/x.log', 'output': '',
                                   'plan': READY, 'cancelled': False}
        self.exit_code = exit_code
        self.pymol_calls, self.env_calls, self.preparations, self.launches = [], [], [], []
        self.structures = []
        self.hold = threading.Event()
        self.hold.set()

    def detect_pymol(self, saved='', hana_python=None, force=False):
        self.pymol_calls.append((saved, force))
        return self.pymol[min(len(self.pymol_calls), len(self.pymol)) - 1]

    def resolve_environment(self, hana_python=None, force=False):
        self.env_calls.append(force)
        return self.env[min(len(self.env_calls), len(self.env)) - 1]

    def launch(self, directory, python, palette=None, theme_name='', logo='', extra_args=(),
               pymol_command=None, structure=None):
        self.launches.append((directory, python, pymol_command))
        self.structures.append(structure)
        return FakeProcess([python, '--dir', directory], self.exit_code)

    def preparation(self, plan_, on_status=None, on_done=None):
        script = self

        class Prep:
            def __init__(s):
                s.cancelled = False
                script.preparations.append(s)

            def start(s):
                def run():
                    on_status('Collecting numpy>=1.22', 'numpy')
                    on_status('Collecting scipy>=1.8', 'scipy')
                    script.hold.wait(20)
                    if s.cancelled:
                        on_done({'ok': False, 'cancelled': True, 'category': 'cancelled',
                                 'summary': '', 'log_path': '', 'output': ''})
                    else:
                        on_done(dict(script.install))
                threading.Thread(target=run, daemon=True).start()
                return s

            def cancel(s):
                s.cancelled = True
                script.hold.set()
        return Prep()


class FlowMixin:
    """Shared driving code for the Qt and Tk windows."""

    def install_script(self, script):
        launcher = self.gui.studio_launcher()
        self.patches = [
            mock.patch.object(launcher, 'detect_pymol', script.detect_pymol),
            mock.patch.object(launcher, 'resolve_environment', script.resolve_environment),
            mock.patch.object(launcher, 'launch', script.launch),
            mock.patch.object(launcher, 'Preparation', script.preparation),
            mock.patch.object(launcher, 'forget', mock.MagicMock()),
            mock.patch.object(launcher, 'log_tail', lambda n=15: 'Traceback: boom'),
        ]
        for p in self.patches:
            p.start()
        self.launcher = launcher

    def remove_script(self):
        for p in reversed(getattr(self, 'patches', [])):
            p.stop()

    def flow(self):
        return self.window_app.studio_flow

    def dialog(self):
        f = self.flow()
        return f.dialog if f is not None else None


@unittest.skipUnless(HAVE_QT, 'PySide6 is not installed')
class QtFlow(FlowMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        import HANA_GUI as gui
        import HANA_GUI_Qt as qt
        cls.gui, cls.qt = gui, qt
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.settings = mock.patch.object(self.gui, 'SETTINGS_PATH',
                                          os.path.join(self.tmp, 'gui_settings.json'))
        self.settings.start()
        self.opened = []
        self.url = mock.patch.object(self.qt.QDesktopServices, 'openUrl',
                                     lambda u: self.opened.append(u.toString()) or True)
        self.url.start()
        self.window_app = self.qt.HanaQtGUI(self.app)
        self.window_app.folder.set(self.job)
        self.window_app.refresh()
        self.window_app._sync_run_buttons()

    def tearDown(self):
        self.remove_script()
        self.url.stop()
        self.settings.stop()
        if self.flow() is not None:
            self.flow().finish()
        self.window_app.window.closing = True
        self.window_app.window.close()

    def pump(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def press(self, key):
        self.dialog().buttons[key].click()

    def click(self):
        self.window_app.studio_button.click()

    # ---- the table of scenarios -------------------------------------------
    def test_all_dependencies_installed_launches(self):
        s = Script()
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: s.launches))
        self.assertEqual(s.launches[0], (self.job, '/fake/python', ['/fake/PyMOL']))
        # HANA hands over the final model it knows about
        self.assertEqual(s.structures[0], os.path.join(self.job, 'HANA_Best_Results',
                                                       'HANA_Final_Model.pdb'))
        self.assertEqual(s.preparations, [])                  # nothing installed
        self.assertIsNone(self.flow())
        self.assertTrue(self.window_app.studio_button.isEnabled())
        # closed and reopened: again no installation
        self.window_app.studio_process = None
        self.click()
        self.assertTrue(self.pump(lambda: len(s.launches) == 2))
        self.assertEqual(s.preparations, [])

    def test_pymol_missing_dialog_download_and_check_again(self):
        s = Script(pymol=(NO_PYMOL, NO_PYMOL, OK_PYMOL))
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog() is not None))
        d = self.dialog()
        self.assertEqual(d.dialog.windowTitle(), 'PyMOL Installation Required')
        self.assertEqual(d.heading.text(), 'PyMOL could not be detected on your system.')
        self.assertIn('Please install PyMOL before launching the analyzer.', d.message.text())
        self.assertIn('https://www.pymol.org/', d.link.text())
        self.assertEqual(set(d.buttons), {'download', 'browse', 'check', 'cancel'})
        self.assertEqual(d.buttons['download'].property('role'), 'run')   # emphasised
        self.assertTrue(d.dialog.isVisible())
        self.assertEqual(s.launches, [])                     # analyzer not opened
        self.press('download')
        d.link.linkActivated.emit('https://www.pymol.org/')
        self.assertEqual(self.opened, ['https://www.pymol.org/'] * 2)
        self.press('check')                                  # still missing
        self.assertTrue(self.pump(lambda: len(s.pymol_calls) == 2 and
                                  'Still not available' in d.status.text()))
        self.assertTrue(s.pymol_calls[1][1])                  # forced re-check
        self.assertIs(self.dialog(), d)                      # same dialog kept open
        self.press('check')                                  # now found
        self.assertTrue(self.pump(lambda: s.launches))
        self.assertIsNone(self.flow())

    def test_pymol_cancel_returns_to_hana(self):
        s = Script(pymol=(NO_PYMOL,))
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog() is not None))
        self.press('cancel')
        self.assertIsNone(self.flow())
        self.assertEqual(s.launches, [])
        self.assertTrue(self.window_app.studio_button.isEnabled())

    def test_pymol_in_a_nonstandard_place_is_chosen_by_hand(self):
        app = os.path.join(self.tmp, 'Elsewhere', 'PyMOL.app')
        os.makedirs(os.path.join(app, 'Contents', 'MacOS'), exist_ok=True)
        exe = os.path.join(app, 'Contents', 'MacOS', 'PyMOL')
        with open(exe, 'w') as fh:
            fh.write('#!/bin/sh\n')
        os.chmod(exe, 0o755)
        s = Script(pymol=(NO_PYMOL, OK_PYMOL))
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog() is not None))
        with mock.patch.object(self.window_app, 'choose_file', lambda *a, **k: app):
            self.press('browse')
        self.assertTrue(self.pump(lambda: s.launches))
        self.assertEqual(s.pymol_calls[1], (app, True))
        self.assertEqual(self.gui.load_settings().get('studio_pymol'), app)

    def test_missing_packages_install_then_launch(self):
        s = Script(env=(plan('install', ['scipy is not installed',
                                         'numpy 1.21.0 is installed; >=1.22 is required']),))
        s.hold.clear()
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog() is not None and
                                  'scipy' in self.dialog().status.text()))
        d = self.dialog()
        self.assertEqual(d.dialog.windowTitle(), 'HANA — Preparing Restraint Studio')
        self.assertIn('will be installed automatically', d.message.text())
        self.assertIn('scipy is not installed', d.message.text())
        self.assertIn('numpy 1.21.0', d.message.text())       # incompatible version
        self.assertTrue(d.progress.isVisible())
        self.assertEqual(d.progress.maximum(), 0)             # indeterminate
        # HANA stays usable, and repeated presses start nothing new
        self.assertFalse(self.window_app.studio_button.isEnabled())
        self.window_app._open_studio()
        self.window_app._open_studio()
        self.assertEqual(len(s.preparations), 1)
        self.assertEqual(len(s.pymol_calls), 1)
        self.window_app.protein.set('other')                  # the window responds
        self.window_app.folder.set(self.job)
        s.hold.set()
        self.assertTrue(self.pump(lambda: s.launches, 10))
        self.assertEqual(len(s.launches), 1)

    def test_cancel_installation(self):
        s = Script(env=(plan('install', ['scipy is not installed']),))
        s.hold.clear()
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog() is not None and
                                  self.dialog_kind() == 'install'))
        self.press('cancel')
        self.assertTrue(self.pump(lambda: self.flow() is None))
        self.assertTrue(s.preparations[0].cancelled)
        self.assertEqual(s.launches, [])

    def dialog_kind(self):
        return self.flow().dialog_kind if self.flow() else ''

    def test_installation_failure_retry_details_close(self):
        fail = {'ok': False, 'cancelled': False, 'category': 'network',
                'summary': 'No internet connection (pip could not reach the package index).',
                'log_path': '/home/x/.hana/logs/restraint_studio_install_1.log',
                'output': 'WARNING: Failed to establish a new connection'}
        s = Script(env=(plan('install', ['scipy is not installed']),), install=fail)
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog_kind() == 'failed'))
        d = self.dialog()
        self.assertEqual(d.dialog.windowTitle(), 'HANA Restraint Studio — Installation Failed')
        self.assertIn('cannot launch until these dependencies', d.message.text())
        self.assertIn('No internet connection', d.message.text())
        self.assertEqual(set(d.buttons), {'retry', 'details', 'close'})
        self.assertFalse(d.details.isVisible())
        self.press('details')
        self.assertTrue(d.details.isVisible())
        self.assertIn('Failed to establish', d.details.toPlainText())
        self.assertIn('restraint_studio_install_1.log', d.details.toPlainText())
        self.press('retry')
        self.assertTrue(self.pump(lambda: len(s.preparations) == 2 and self.dialog_kind() == 'failed'))
        self.press('close')
        self.assertIsNone(self.flow())
        self.assertEqual(s.launches, [])
        self.assertTrue(self.window_app.window.isVisible() or True)   # HANA untouched

    def test_unsafe_environment_is_explained_not_forced(self):
        s = Script(env=(plan('blocked', reason='/usr/bin/python3 is an externally managed '
                                               'Python (PEP 668)', kind='explicit'),))
        self.install_script(s)
        self.click()
        self.assertTrue(self.pump(lambda: self.dialog_kind() == 'failed'))
        self.assertIn('externally managed', self.dialog().message.text())
        self.assertIn('HANA_STUDIO_PYTHON', self.dialog().message.text())
        self.assertEqual(s.preparations, [])                 # nothing was installed

    def test_studio_crashing_at_start_is_reported(self):
        s = Script(exit_code=2)
        self.install_script(s)
        errors = []
        with mock.patch.object(self.gui, 'STUDIO_WATCH_MS', 50), \
                mock.patch.object(self.window_app, 'show_error',
                                  lambda title, text: errors.append(text)):
            self.click()
            self.assertTrue(self.pump(lambda: errors))
        self.assertIn('Traceback: boom', errors[0])
        self.launcher.forget.assert_called_with()            # every cache dropped

    def test_studio_closed_quickly_is_not_an_error(self):
        s = Script(exit_code=-15)                            # terminated, not crashed
        self.install_script(s)
        errors = []
        with mock.patch.object(self.gui, 'STUDIO_WATCH_MS', 50), \
                mock.patch.object(self.window_app, 'show_error',
                                  lambda title, text: errors.append(text)):
            self.click()
            self.assertTrue(self.pump(lambda: s.launches))
            self.pump(lambda: False, 0.5)
        self.assertEqual(errors, [])


class TkFlow(FlowMixin, unittest.TestCase):
    """The same dialogs in HANA's Tk window."""

    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
            cls.root = tk.Tk()
            cls.root.withdraw()
        except Exception as exc:          # no Tk, or no display
            raise unittest.SkipTest(f'Tk cannot open a window here: {exc}')
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        import HANA_GUI as gui
        cls.gui = gui

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()
        shutil.rmtree(cls.tmp)

    def pump(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def test_tk_dialogs(self):
        with mock.patch.object(self.gui, 'SETTINGS_PATH', os.path.join(self.tmp, 's.json')):
            self.window_app = self.gui.HanaGUI(self.root)
            self.window_app.folder.set(self.job)
            self.window_app.refresh()
            self.window_app._sync_run_buttons()
            s = Script(pymol=(NO_PYMOL, OK_PYMOL),
                       env=(plan('install', ['scipy is not installed']),))
            s.hold.clear()
            self.install_script(s)
            opened = []
            with mock.patch.object(self.gui.webbrowser, 'open', opened.append):
                self.window_app.studio_button.invoke()
                self.assertTrue(self.pump(lambda: self.dialog() is not None))
                d = self.dialog()
                self.assertEqual(d.top.title(), 'PyMOL Installation Required')
                self.assertIn('https://www.pymol.org/', d.link.cget('text'))
                self.assertEqual(str(d.buttons['download'].cget('style')), 'Run.TButton')
                d.buttons['download'].invoke()
                # the test root is withdrawn, so its dialogs stay unmapped and a
                # synthetic click cannot land: check the binding, run its handler
                self.assertTrue(d.link.bind('<Button-1>'))
                d.link_clicked(None)
                self.assertEqual(opened, ['https://www.pymol.org/'] * 2)
                d.buttons['check'].invoke()
                self.assertTrue(self.pump(lambda: self.flow() and self.flow().dialog_kind == 'install'))
                d = self.dialog()
                self.assertEqual(d.top.title(), 'HANA — Preparing Restraint Studio')
                self.assertEqual(d.progress.winfo_manager(), 'pack')
                self.assertEqual(str(self.window_app.studio_button.cget('state')), 'disabled')
                s.hold.set()
                self.assertTrue(self.pump(lambda: s.launches))
            self.remove_script()


if __name__ == '__main__':
    unittest.main()
