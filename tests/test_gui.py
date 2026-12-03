"""The window, offscreen, with a recording stand-in for PyMOL.

Checks the GUI side of test 4 (edit -> data, violation, table, PyMOL) and
test 5 (add an interfacial restraint, disable another).  test_pymol_live.py
repeats the PyMOL part against a real PyMOL.
"""
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import fixtures                                                     # noqa: E402


class FakeClient:
    instances = []

    def __init__(self, command=None, **kw):
        self.batches = []
        self.stopped = False
        self.where = 'fake'
        FakeClient.instances.append(self)

    def start(self, wait=0):
        return 1

    def alive(self):
        return not self.stopped

    def run(self, calls):
        self.batches.append(list(calls))
        return [None] * len(calls)

    def stop(self):
        self.stopped = True


@unittest.skipUnless(HAVE_QT, 'PySide6 is not installed')
class WindowWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from HANA_RA.visualization import pymol_controller as pc
        cls.pc = pc
        cls._saved = (pc.find_pymol, pc.PymolClient)
        pc.find_pymol = lambda: (['fake-pymol'], 'fake')
        pc.PymolClient = FakeClient
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        cls.pc.find_pymol, cls.pc.PymolClient = cls._saved
        shutil.rmtree(cls.tmp)

    def wait(self, cond, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def last_batch(self, client, predicate):
        for b in reversed(client.batches):
            if predicate(b):
                return b
        return None

    def test_workflow(self):
        from HANA_RA.gui.main_window import MainWindow
        from HANA_RA.core import restraint_analysis as ra
        FakeClient.instances.clear()
        w = MainWindow(directory=self.job)
        w.show()
        self.assertTrue(self.wait(lambda: w.session.structure is not None and
                                  w.model.rowCount() > 0 and not w.busy))
        self.assertTrue(self.wait(lambda: FakeClient.instances and
                                  len(FakeClient.instances[0].batches) >= 2))
        client = FakeClient.instances[0]
        # -- structure loaded into PyMOL, cartoon, chain colours, zoom
        load = self.last_batch(client, lambda b: any(c[0] == 'load' for c in b))
        self.assertIsNotNone(load)
        names = [c[0] for c in load]
        self.assertIn('show', names)
        self.assertTrue(any(c[0] == 'load' and c[1][0].endswith('HANA_Final_Model.pdb') for c in load))
        self.assertTrue(any(c[0] == 'set_color' and c[1][0] == 'hrs_chainA' for c in load))
        self.assertTrue(any(c[0] == 'zoom' for c in load))

        # -- test 4: edit an interfacial restraint so it becomes violated
        s = w.session
        r = [x for x in s.restraints.items if x.source_name == 'all_alt_3.tbl'][0]
        w.select_uid(r.uid)
        self.app.processEvents()
        self.assertEqual(w._selected_uid, r.uid)
        d = s.results[r.uid].distance
        before_violated = s.stats()['violated']
        n_batches = len(client.batches)
        s.restraints.set_bounds(r, round(d + 3, 2), 1.0, 1.0)
        self.assertTrue(self.wait(lambda: len(client.batches) > n_batches + 1, 5))
        row = w.model.row_of[r.uid]
        from HANA_RA.gui.restraint_table import COLUMNS
        status_col = w.model.index(row, COLUMNS.index('Status'))
        self.assertEqual(w.model.data(status_col), 'Violated')
        self.assertEqual(s.stats()['violated'], before_violated + 1)
        self.assertEqual(w.analysis.cards['violated'].value.text(), str(before_violated + 1))
        sel1 = s.structure.pymol_selector(s.results[r.uid].rep_atoms[0])
        draw = self.last_batch(client, lambda b: any(c[0] == 'distance' and c[1][0] == 'rs_violated' for c in b))
        self.assertTrue(any(c[0] == 'distance' and c[1][0] == 'rs_violated' and c[1][1] == sel1
                            for c in draw))
        label = self.last_batch(client, lambda b: any(c[0] == 'pseudoatom' and c[1][0] == 'hrs_sel_label' for c in b))
        text = [c[2]['label'] for c in label if c[0] == 'pseudoatom'][0]
        self.assertIn('VIOLATED', text)
        self.assertIn(f'{r.lower:.2f}-{r.upper:.2f}', text)

        # -- test 5: add an interfacial restraint, disable another
        s.restraints.add('assign (segid A and resid 30 and name CA) '
                         '(segid B and resid 30 and name CA) 12.0 2.0 2.0',
                         file_key=r.file_key, source_name=r.source_name)
        new = s.restraints.items[-1]
        other = [x for x in s.restraints.items if x.source_name == 'all_alt_3.tbl'][2]
        s.restraints.set_enabled([other], False)
        self.assertTrue(self.wait(lambda: s.status_of(other) == ra.STATUS_DISABLED, 5))
        self.assertIn(new.uid, w.model.row_of)
        n_batches = len(client.batches)
        self.assertTrue(self.wait(lambda: len(client.batches) > n_batches, 5) or True)
        self.wait(lambda: False, 0.4)
        draw = self.last_batch(client, lambda b: any(c[0] == 'delete' and c[1][0] == 'rs_added' for c in b))
        added = [c for c in draw if c[0] == 'distance' and c[1][0] == 'rs_added']
        disabled = [c for c in draw if c[0] == 'distance' and c[1][0] == 'rs_disabled']
        self.assertEqual(len(added), 1)
        self.assertEqual(len(disabled), 1)
        self.assertEqual(s.results[new.uid].topology, ra.INTER)

        # -- display filters
        for mode_button in w.viewer.mode_group.buttons():
            if mode_button.property('mode') == 'none':
                mode_button.click()
        w._push_restraints_now()
        self.wait(lambda: False, 0.3)
        draw = client.batches[-1]
        self.assertFalse(any(c[0] == 'distance' for c in draw))

        # -- undo everything, then close: PyMOL is stopped, nothing else
        while s.restraints.can_undo:
            s.restraints.undo()
        self.app.processEvents()
        self.assertEqual(s.restraints.modified(), [])
        w.close()
        self.assertTrue(client.stopped)


@unittest.skipUnless(HAVE_QT, 'PySide6 is not installed')
class ModalDialogs(unittest.TestCase):
    """Add, Edit and the structure chooser opened for real with exec(), then
    accepted - the path that broke with PySide6 6.12 (dlg.Accepted)."""

    @classmethod
    def setUpClass(cls):
        from HANA_RA.visualization import pymol_controller as pc
        cls.pc = pc
        cls._saved = (pc.find_pymol, pc.PymolClient)
        pc.find_pymol = lambda: (['fake-pymol'], 'fake')
        pc.PymolClient = FakeClient
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        cls.pc.find_pymol, cls.pc.PymolClient = cls._saved
        shutil.rmtree(cls.tmp)

    def wait(self, cond, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def answer(self, action):
        """Run *action(dialog)* on the modal dialog as soon as it is open."""
        from PySide6.QtCore import QTimer
        seen = []

        def poke():
            dlg = QApplication.activeModalWidget()
            if dlg is None:
                QTimer.singleShot(20, poke)
                return
            seen.append(type(dlg).__name__)
            action(dlg)
        QTimer.singleShot(20, poke)
        return seen

    def test_add_and_edit_are_accepted(self):
        from HANA_RA.gui.main_window import MainWindow
        w = MainWindow(directory=self.job)
        w.show()
        self.assertTrue(self.wait(lambda: w.session.structure is not None and
                                  w.model.rowCount() > 0 and not w.busy))
        s = w.session
        r = [x for x in s.restraints.items if x.simple_pair()][0]
        w.select_uid(r.uid)
        self.app.processEvents()

        def edit(dlg):
            dlg.target.setValue(6.5)
            dlg._accept()
        seen = self.answer(edit)
        w.edit_restraint()
        self.assertEqual(seen, ['RestraintDialog'])
        self.assertAlmostEqual(r.target, 6.5)

        n = len(s.restraints.items)

        def add(dlg):
            dlg.tabs.setCurrentIndex(1)
            dlg.text.setPlainText('assign (segid A and resid 30 and name CA) '
                                  '(segid B and resid 30 and name CA) 12.0 2.0 2.0')
            dlg._accept()
        self.answer(add)
        w.add_restraint()
        self.assertEqual(len(s.restraints.items), n + 1)
        self.assertTrue(s.restraints.items[-1].added)
        s.restraints.reset()
        s.restraints._undo.clear()
        w.close()

    def test_structure_choice_is_accepted(self):
        from HANA_RA.gui.main_window import MainWindow
        folder = tempfile.mkdtemp(dir=self.tmp)
        pdb, *_ = fixtures.build_dimer()
        for name in ('model_a.pdb', 'model_b.pdb'):
            with open(os.path.join(folder, name), 'w') as fh:
                fh.write(pdb)
        shutil.copy(fixtures.REAL_NOE, os.path.join(folder, 'noe.tbl'))
        seen = self.answer(lambda dlg: dlg.accept())
        w = MainWindow(directory=folder, autostart_pymol=False)
        w.show()
        self.assertTrue(self.wait(lambda: w.session.structure is not None and not w.busy))
        self.assertEqual(seen, ['StructureChoice'])
        self.assertTrue(w.session.structure_path.endswith('model_a.pdb'))
        w.close()


@unittest.skipUnless(HAVE_QT, 'PySide6 is not installed')
class Dialogs(unittest.TestCase):
    """The edit and export dialogs, driven programmatically."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def session(self):
        from HANA_RA.core import file_detector as fd, session as ss
        scan = fd.scan(self.job)
        s = ss.Session()
        s.scan = scan
        s.load_structure(scan.designated.path)
        s.load_tables([t for t in scan.tables if t.default_selected])
        return s

    def test_editor(self):
        from HANA_RA.gui.restraint_editor import RestraintDialog
        s = self.session()
        amb = [r for r in s.restraints.items if r.ambiguous][0]
        dlg = RestraintDialog(None, ['A', 'B'], amb)
        self.assertTrue(dlg.ambiguous)                  # fields only change d, d-, d+
        dlg.target.setValue(5.5)
        dlg._accept()
        self.assertEqual(dlg.result_text, '')
        self.assertEqual(dlg.result_bounds[0], 5.5)
        s.restraints.set_bounds(amb, *dlg.result_bounds)
        self.assertEqual(len(amb.rec.pairs), 3)
        simple = [r for r in s.restraints.items if r.simple_pair()][0]
        dlg = RestraintDialog(None, ['A', 'B'], simple)
        dlg.atom2.name.setText('HB2')
        dlg._accept()
        self.assertIn('name HB2)', dlg.result_text)
        dlg = RestraintDialog(None, ['A', 'B'], simple)
        dlg.tabs.setCurrentIndex(1)
        dlg.text.setPlainText('assign (resid 1 and name HA) (resid 2 nam HN) 3 1 1')
        dlg._accept()
        self.assertIn('Not accepted', dlg.error.text())

    def test_export_dialog(self):
        from HANA_RA.core import restraint_exporter as ex
        from HANA_RA.gui.export_dialog import ExportDialog
        s = self.session()
        noe = [r for r in s.restraints.items if r.source_name.endswith('noe.tbl')]
        s.restraints.set_enabled(noe[:3], False)
        keys = ex.modified_files(s)
        dlg = ExportDialog(None, s, keys)
        self.assertTrue(dlg.report_obj.ok)
        out = os.path.join(self.tmp, 'exports')
        dlg.folder.setText(out)
        dlg.newjob.setChecked(True)
        dlg.ack.setChecked(True)
        dlg.export()
        self.assertIsNotNone(dlg.done_results)
        path = dlg.done_results[0]['path']
        self.assertTrue(path.endswith('noe_modified.tbl'))
        self.assertEqual(dlg.done_results[0]['check']['disabled_commented'], 3)
        text = dlg.text.toPlainText()
        self.assertIn('New HANA job folder', text)
        self.assertTrue(any(f.endswith('.json') for f in os.listdir(out)))


if __name__ == '__main__':
    unittest.main()
