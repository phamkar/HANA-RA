"""The window's layout at the screen sizes HANA-RA has to fit.

Each screen size is simulated by replacing the screen query
(gui.layout.available_geometry); the window then sizes itself as it would on
that screen.  Offscreen, so this checks geometry, visibility and state - what
the result looks like is checked with the screenshots (make_screenshots.py).
"""
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
if REPO not in sys.path:
    sys.path.append(REPO)

import fixtures                                                    # noqa: E402

try:
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

# screen size -> what a desktop typically leaves free (menu bar / taskbar)
SCREENS = [(1920, 1080), (1440, 900), (1366, 768), (1280, 720), (1024, 768)]
TASKBAR = 48


def available(w, h):
    return QRect(0, 0, w, h - TASKBAR)


@unittest.skipUnless(HAVE_QT, 'needs PySide6')
class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.layout_file = os.path.join(tempfile.mkdtemp(dir=self.tmp), 'layout.ini')
        self.env = mock.patch.dict(os.environ, {'HRS_LAYOUT_FILE': self.layout_file})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def pump(self, cond=lambda: False, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def open_window(self, screen):
        from HANA_RA.gui import layout
        from HANA_RA.gui.main_window import MainWindow
        with mock.patch.object(layout, 'available_geometry', lambda widget=None: screen):
            w = MainWindow(directory=self.job, autostart_pymol=False)
        w.show()
        self.assertTrue(self.pump(lambda: w.session.structure is not None and not w.busy))
        self.pump(timeout=0.2)
        return w

    def close(self, w):
        w.session.restraints._undo.clear()
        w.session.restraints.reset()
        w.session.restraints._undo.clear()
        w.close()

    def assert_inside(self, w, widget, what):
        self.assertTrue(widget.isVisible(), f'{what} is not visible')
        top_left = widget.mapTo(w, widget.rect().topLeft())
        bottom_right = widget.mapTo(w, widget.rect().bottomRight())
        self.assertTrue(w.rect().contains(top_left) and w.rect().contains(bottom_right),
                        f'{what} lies outside the window ({top_left.toTuple()} - '
                        f'{bottom_right.toTuple()} in {w.size().toTuple()})')

    def test_fits_every_screen_with_every_action_reachable(self):
        for sw, sh in SCREENS:
            with self.subTest(screen=f'{sw}x{sh}'):
                # a first start on this screen: no size remembered from another
                os.environ['HRS_LAYOUT_FILE'] = os.path.join(
                    tempfile.mkdtemp(dir=self.tmp), 'layout.ini')
                screen = available(sw, sh)
                w = self.open_window(screen)
                width, height = w.width(), w.height()
                self.assertLessEqual(width, screen.width() - 16)
                self.assertLessEqual(height, screen.height() - 48)
                self.assertEqual((width, height), (min(1100, screen.width() - 16),
                                                   min(750, screen.height() - 48)))
                self.assertLessEqual(w.minimumSizeHint().width(), width)
                self.assertLessEqual(w.minimumSizeHint().height(), height)
                always = {'Browse': w.dir_panel.browse, 'Scan': w.dir_panel.scan_button,
                          'Structure': w.dir_panel.structure, 'Other PDB': w.dir_panel.choose,
                          'Export (footer)': w.buttons['export'], 'tabs': w.tabs.tabBar()}
                per_tab = {
                    w.tab_overview: {'Open PyMOL': w.viewer.open_button},
                    w.tab_explorer: {k: w.buttons[k] for k in
                                     ('add', 'edit', 'disable', 'restore', 'undo', 'redo')},
                    w.tab_analysis: {'cards': w.analysis.cards['violated']},
                    w.tab_export: {'Export (tab)': w.export_tab_button},
                }
                for tab, widgets in per_tab.items():
                    w.tabs.setCurrentIndex(tab)
                    self.pump(timeout=0.05)
                    for name, widget in {**always, **widgets}.items():
                        self.assert_inside(w, widget, f'{name} on tab {tab}')
                self.close(w)

    def test_smallest_window_still_usable(self):
        w = self.open_window(available(1920, 1080))
        hint = w.minimumSizeHint()
        self.assertLessEqual(hint.width(), 760)
        self.assertLessEqual(hint.height(), 520)
        w.resize(760, 520)
        self.pump(timeout=0.1)
        self.assertEqual(w.size().toTuple(), (760, 520))
        w.tabs.setCurrentIndex(w.tab_explorer)
        self.pump(timeout=0.05)
        for k in ('add', 'edit', 'disable', 'undo'):
            self.assert_inside(w, w.buttons[k], k)
        self.assertGreater(w.view.viewport().height(), 80)    # the table keeps real room
        self.close(w)

    def test_tabs_keep_state_and_edits_reach_every_tab(self):
        w = self.open_window(available(1440, 900))
        s = w.session
        structure = s.structure
        r = [x for x in s.restraints.items if x.source_name == 'all_alt_3.tbl'][0]
        w.tabs.setCurrentIndex(w.tab_explorer)
        w.select_uid(r.uid)
        self.pump(timeout=0.05)
        rows = w.model.rowCount()
        for tab in (w.tab_analysis, w.tab_export, w.tab_overview, w.tab_explorer):
            w.tabs.setCurrentIndex(tab)
            self.pump(timeout=0.05)
        self.assertIs(s.structure, structure)                  # nothing reloaded
        self.assertEqual(w.model.rowCount(), rows)
        self.assertEqual(w._selected_uid, r.uid)               # selection kept
        self.assertEqual([w.model.restraint(w.proxy.mapToSource(i).row()).uid
                          for i in w.view.selectionModel().selectedRows()], [r.uid])
        before = int(w.analysis.cards['violated'].value.text())
        s.restraints.set_bounds(r, round(s.results[r.uid].distance + 3, 2), 1.0, 1.0)
        self.pump(timeout=0.3)
        self.assertEqual(int(w.analysis.cards['violated'].value.text()), before + 1)
        self.assertEqual(w.changes_proxy.rowCount(), 1)        # Export & Results lists it
        self.assertIn('1 edited', w.changes_label.text())
        self.assertTrue(w.export_tab_button.isEnabled())
        self.assertTrue(w.buttons['export'].isEnabled())
        self.close(w)

    def test_compact_table_and_column_choice_is_remembered(self):
        from HANA_RA.gui.restraint_table import COLUMNS, DEFAULT_VISIBLE
        w = self.open_window(available(1366, 768))
        shown = [c for k, c in enumerate(COLUMNS) if not w.view.isColumnHidden(k)]
        self.assertEqual(shown, DEFAULT_VISIBLE)
        r = w.model.restraint(0)
        idx = w.model.index(0, COLUMNS.index('Residues'))
        self.assertIn('–', w.model.data(idx))
        self.assertEqual(w.model.data(w.model.index(0, 0)), r.uid.rsplit('/', 1)[-1])
        self.assertIn(r.uid, w.model.data(w.model.index(0, 0), role=3))   # tooltip: full ID
        notes = COLUMNS.index('Notes')
        w.view._toggle(notes, True)                           # user shows Notes
        w.tabs.setCurrentIndex(w.tab_analysis)
        w.explorer_split.setSizes([500, 400])
        self.close(w)
        w2 = self.open_window(available(1366, 768))
        self.assertFalse(w2.view.isColumnHidden(notes))
        self.assertEqual(w2.tabs.currentIndex(), w2.tab_analysis)
        self.close(w2)

    def test_collapsible_sections(self):
        w = self.open_window(available(1280, 720))
        self.assertFalse(w.dir_section.expanded)              # folded once loaded
        self.assertFalse(w.files.isVisible())
        self.assertIn('HANA_Final_Model.pdb', w.dir_section.header.toolTip())
        w.dir_section.header.click()
        self.pump(timeout=0.05)
        self.assertTrue(w.files.isVisible())
        self.assertTrue(w.dir_panel.structure_path.text())
        for section in (w.analysis.settings_section, w.analysis.sensitivity,
                        w.export_section):
            self.assertFalse(section.expanded)
        w.tabs.setCurrentIndex(w.tab_analysis)
        w.analysis.show_sensitivity()
        self.pump(timeout=0.05)
        self.assertTrue(w.analysis.loo.isVisible())
        self.close(w)

    def test_dialogs_fit_a_small_screen(self):
        from HANA_RA.gui import layout
        from HANA_RA.gui.export_dialog import ExportDialog
        from HANA_RA.gui.restraint_editor import RestraintDialog
        from HANA_RA.core import restraint_exporter as ex
        w = self.open_window(available(1024, 768))
        s = w.session
        s.restraints.set_enabled(s.restraints.items[:2], False)
        small = available(1024, 600)
        with mock.patch.object(layout, 'available_geometry', lambda widget=None: small):
            d1 = ExportDialog(w, s, ex.modified_files(s))
            d2 = RestraintDialog(w, ['A', 'B'], s.restraints.items[0])
        for d in (d1, d2):
            self.assertLessEqual(d.width(), small.width())
            self.assertLessEqual(d.height(), small.height())
            self.assertLessEqual(d.minimumWidth(), small.width())
        self.close(w)


if __name__ == '__main__':
    unittest.main()
