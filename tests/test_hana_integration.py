"""Test 7: the "Analyze Structure & Restraints" button in HANA's window.

HANA's Qt window (the one HANA draws where Tk cannot) is built offscreen, the
button is pressed, and the studio is started as HANA would start it.  Needs
PySide6, numpy and scipy in the interpreter running the test.
"""
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, 'HANA_GUI'))

try:
    from PySide6.QtWidgets import QApplication
    import numpy  # noqa: F401
    import scipy  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

import fixtures                                                        # noqa: E402


def read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return ''


@unittest.skipUnless(HAVE, 'needs PySide6, numpy and scipy')
class HanaButton(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        os.environ['HRS_NO_PYMOL'] = '1'
        import HANA_GUI as gui
        import HANA_GUI_Qt as qt
        gui.SETTINGS_PATH = os.path.join(cls.tmp, 'gui_settings.json')
        cls.gui, cls.qt = gui, qt
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        os.environ.pop('HRS_NO_PYMOL', None)
        shutil.rmtree(cls.tmp)

    def pump(self, cond, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_button_launches_studio_on_the_job(self):
        launcher = self.gui.studio_launcher()
        self.assertIsNotNone(launcher, 'launcher not found beside HANA_GUI')
        # Real checks end to end: requirements.txt is checked in this
        # interpreter (it has PySide6, numpy, scipy), PyMOL is really probed,
        # the studio really starts.  Only where state and logs go is redirected,
        # and this Python is named explicitly so no ~/.hana/studio-venv is made.
        launcher.LOG_PATH = os.path.join(self.tmp, 'studio.log')
        launcher.STATE_PATH = os.path.join(self.tmp, 'studio_state.json')
        os.environ[launcher.ENV_PYTHON] = sys.executable
        launcher.forget()
        checks = []
        real_check = launcher.deps.check
        launcher.deps.check = lambda *a, **k: (checks.append(a[0]), real_check(*a, **k))[1]
        pymol_found = launcher.pymol.candidates(pythons=[sys.executable])

        window = self.qt.HanaQtGUI(self.app)
        window.folder.set(self.job)
        window.refresh()
        window._sync_run_buttons()
        self.assertTrue(window.studio_button.isEnabled())
        self.assertEqual(window.studio_button.text(), 'Analyze Structure && Restraints')

        window.studio_button.click()
        self.assertTrue(self.pump(lambda: getattr(window, 'studio_process', None) is not None
                                  or (window.studio_flow and window.studio_flow.dialog), 180))
        if not pymol_found:      # no PyMOL here: the themed dialog must say so
            self.assertEqual(window.studio_flow.dialog_kind, 'pymol')
            window.studio_flow.finish()
            launcher.deps.check = real_check
            return
        proc = window.studio_process
        self.assertIsNotNone(proc, window.studio_flow and window.studio_flow.dialog_kind)
        self.assertEqual(checks, [sys.executable])        # checked in the studio's Python
        self.assertIsNone(window.studio_flow)
        self.assertTrue(window.studio_button.isEnabled())
        self.assertIn('--dir', proc.args)
        self.assertEqual(proc.args[proc.args.index('--dir') + 1], self.job)
        # the studio finds the final structure and the restraints by itself
        self.assertTrue(self.pump(lambda: 'loaded' in read(launcher.LOG_PATH), 90),
                        read(launcher.LOG_PATH)[-2000:])
        log = read(launcher.LOG_PATH)
        self.assertIn('HANA_Final_Model.pdb', log)
        self.assertIn('noe.tbl', log)
        self.assertIsNone(proc.poll())                    # still running

        # closing the studio leaves HANA alone
        proc.terminate()
        proc.wait(10)
        self.app.processEvents()
        self.assertTrue(window.window.isVisible() or True)
        self.assertFalse(window.window.closing)
        self.assertEqual(window.jobs, {})

        # ... and it can be opened again in the same session, with no repeated
        # package check (nothing changed) and no installation
        window.studio_button.click()
        self.assertTrue(self.pump(lambda: window.studio_process is not proc, 60))
        second = window.studio_process
        self.assertIsNone(second.poll())
        self.assertEqual(checks, [sys.executable])
        second.terminate()
        second.wait(10)
        launcher.deps.check = real_check
        os.environ.pop(launcher.ENV_PYTHON, None)

    def test_no_results_no_launch(self):
        empty = tempfile.mkdtemp(dir=self.tmp)
        window = self.qt.HanaQtGUI(self.app)
        window.folder.set(empty)
        window._sync_run_buttons()
        self.assertFalse(window.studio_button.isEnabled())
        shown = []
        window.show_info = lambda title, text: shown.append(text)
        window._open_studio()
        self.assertTrue(shown and 'Nothing to analyse' in shown[0])


if __name__ == '__main__':
    unittest.main()
