"""Test 3 / 4 / 5 / 8 against a real PyMOL (skipped when none is installed).

PyMOL is started headless (-cqK) through exactly the same server script and
client the GUI uses, and queried back over the same link.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from HANA_RA.core import (                              # noqa: E402
    file_detector as fd, restraint_analysis as ra, sensitivity_analysis as sa,
    session as ss)
from HANA_RA.visualization import pymol_controller as pc  # noqa: E402
import fixtures                                                       # noqa: E402

FOUND = pc.find_pymol()


def lines_for(s, mode='all'):
    out = []
    for r in s.restraints.items:
        if r.removed or r.duplicate_of:
            continue
        e = s.results[r.uid]
        if not e.copies or e.rep_atoms is None:
            continue
        if mode == 'interfacial' and e.topology not in (ra.INTER, ra.MIXED):
            continue
        cat = ('disabled' if not r.enabled else 'added' if r.added else
               'violated' if e.status == ra.STATUS_VIOLATED else 'satisfied')
        i, j = e.rep_atoms
        out.append((cat, s.structure.pymol_selector(i), s.structure.pymol_selector(j)))
    return out


@unittest.skipUnless(FOUND, 'PyMOL is not installed')
class LivePymol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        cls.client = pc.PymolClient(FOUND[0], headless=True)
        cls.client.start()

    @classmethod
    def tearDownClass(cls):
        cls.client.stop()
        shutil.rmtree(cls.tmp)

    def run_ok(self, calls):
        res = self.client.run(calls)
        errs = [r for r in res if isinstance(r, dict) and 'error' in r]
        self.assertEqual(errs, [])
        return res

    def n_lines(self, obj):
        n = self.client.measurement_count(obj)
        self.assertGreaterEqual(n, 0, 'could not read the distance object back')
        return n

    def test_scene(self):
        scan = fd.scan(self.job)
        s = ss.Session()
        s.scan = scan
        s.load_structure(scan.designated.path)
        s.load_tables([t for t in scan.tables if t.default_selected])
        st = s.structure
        # Test 3: both chains, cartoon, chain colours, zoom
        self.run_ok(pc.scene_structure(scan.designated.path, st.chains))
        names = self.client.run([pc.c('get_names', 'all')])[0]
        self.assertIn(pc.MODEL, names)
        self.assertIn('monomer_A', names)
        self.assertIn('monomer_B', names)
        q = self.client.run([pc.c('count_atoms', f'{pc.MODEL} and chain A'),
                             pc.c('count_atoms', f'{pc.MODEL} and chain A and color hrs_chainA'),
                             pc.c('count_atoms', f'{pc.MODEL} and chain B and color hrs_chainB'),
                             pc.c('count_atoms', f'{pc.MODEL} and rep cartoon')])
        self.assertEqual(q[0], q[1])
        self.assertEqual(q[2], q[0])
        self.assertGreater(q[3], 0)

        # restraint graphics, by status
        self.run_ok(pc.scene_restraints(lines_for(s, 'interfacial')))
        n_sat, n_vio = self.n_lines('rs_satisfied'), self.n_lines('rs_violated')
        inter = [r for r in s.restraints.items if not r.duplicate_of and
                 s.results[r.uid].topology == ra.INTER]
        self.assertEqual(n_sat + n_vio, len(inter))
        self.assertEqual(self.client.run([pc.c('get_setting_text', 'dash_color', 'rs_violated')])[0],
                         'hrs_violated')

        # PyMOL measures what the evaluator measures (single-atom restraint)
        single = [r for r in inter if not r.ambiguous][0]
        i, j = s.results[single.uid].rep_atoms
        d_pymol = self.client.run([pc.c('get_distance', st.pymol_selector(i), st.pymol_selector(j))])[0]
        self.assertAlmostEqual(d_pymol, s.results[single.uid].distance, places=2)

        # Test 4: edit an interval -> the line moves from green to red
        r = [x for x in inter if s.results[x.uid].status == ra.STATUS_SATISFIED][0]
        d = s.results[r.uid].distance
        s.restraints.set_bounds(r, round(d + 3, 2), 1.0, 1.0)
        s.evaluate(r)
        self.run_ok(pc.scene_restraints(lines_for(s, 'interfacial')))
        self.assertEqual(self.n_lines('rs_violated'), n_vio + 1)
        self.assertEqual(self.n_lines('rs_satisfied'), n_sat - 1)
        i, j = s.results[r.uid].rep_atoms
        self.run_ok(pc.scene_selection(st.pymol_selector(i), st.pymol_selector(j), 'x'))
        self.assertEqual(self.n_lines('rs_selected'), 1)

        # Test 5: add an interfacial restraint and disable another
        s.restraints.add('assign (segid A and resid 30 and name CA) '
                         '(segid B and resid 30 and name CA) 12.0 2.0 2.0',
                         file_key=r.file_key, source_name=r.source_name)
        s.evaluate(s.restraints.items[-1])
        other = [x for x in inter if x is not r][0]
        s.restraints.set_enabled([other], False)
        s.evaluate(other)
        self.run_ok(pc.scene_restraints(lines_for(s, 'interfacial')))
        self.assertEqual(self.n_lines('rs_added'), 1)
        self.assertEqual(self.n_lines('rs_disabled'), 1)

        # Test 8: the preview is a separate object; the model is untouched
        before = self.client.run([pc.c('get_distance', st.pymol_selector(i), st.pymol_selector(j))])[0]
        pdb, pose, xyz = sa.preview(s)
        self.run_ok(pc.scene_preview(pdb, st.chains))
        names = self.client.run([pc.c('get_names', 'all')])[0]
        self.assertIn(pc.PREVIEW, names)
        after = self.client.run([pc.c('get_distance', st.pymol_selector(i), st.pymol_selector(j))])[0]
        self.assertAlmostEqual(before, after, places=4)
        moved = self.client.run([pc.c('get_distance',
                                      st.pymol_selector(i).replace(pc.MODEL, pc.PREVIEW),
                                      st.pymol_selector(j).replace(pc.MODEL, pc.PREVIEW))])[0]
        if pose['used']:
            self.assertNotAlmostEqual(moved, before, places=2)


if __name__ == '__main__':
    unittest.main()
