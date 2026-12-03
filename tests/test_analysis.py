"""Restraint evaluation, statistics, editing and the rigid-body preview."""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from HANA_RA.core import (                       # noqa: E402
    file_detector as fd, restraint_analysis as ra, sensitivity_analysis as sa,
    session as ss)
from HANA_RA.core.structure_loader import parse_pdb_text  # noqa: E402
import fixtures                                                  # noqa: E402

TOY = """ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C
ATOM      2  HA  ALA A   1       1.000   0.000   0.000  1.00  0.00           H
ATOM      3  HB1 ALA A   1       0.000   1.000   0.000  1.00  0.00           H
ATOM      4  HB2 ALA A   1       0.000   1.500   0.000  1.00  0.00           H
ATOM      5  CA  ALA B   1       0.000   0.000   5.000  1.00  0.00           C
ATOM      6  HA  ALA B   1       1.000   0.000   5.000  1.00  0.00           H
ATOM      7  HB1 ALA B   1       0.000   1.000   5.000  1.00  0.00           H
ATOM      8  HB2 ALA B   1       0.000   1.500   5.000  1.00  0.00           H
END
"""


def toy_session(tbl, **settings):
    d = tempfile.mkdtemp()
    pdb = os.path.join(d, 'toy.pdb')
    with open(pdb, 'w') as fh:
        fh.write(TOY)
    with open(os.path.join(d, 'x.tbl'), 'w') as fh:
        fh.write(tbl)
    s = ss.Session()
    for k, v in settings.items():
        setattr(s.settings, k, v)
    s.scan = fd.scan(d)
    s.load_structure(pdb)
    s.load_tables([t for t in s.scan.tables if t.label == 'x.tbl'])
    shutil.rmtree(d)
    return s


class Geometry(unittest.TestCase):
    def test_single_pair_distance_and_violation(self):
        s = toy_session('assign (segid A and resid 1 and name CA) '
                        '(segid B and resid 1 and name CA) 4.0 1.0 0.5\n')
        r = s.restraints.items[0]
        e = s.results[r.uid]
        self.assertAlmostEqual(e.distance, 5.0)
        self.assertAlmostEqual(e.violation, 0.5)           # upper bound 4.5
        self.assertEqual(e.topology, ra.INTER)
        self.assertEqual(e.status, ra.STATUS_SATISFIED)    # 0.5 is not > 0.5
        s.set_settings(violation_threshold=0.1)
        self.assertEqual(s.status_of(r), ra.STATUS_VIOLATED)

    def test_r6_sum_for_wildcards(self):
        s = toy_session('assign (segid A and resid 1 and name HA) '
                        '(segid A and resid 1 and name HB*) 2.0 1.0 1.0\n')
        e = s.results[s.restraints.items[0].uid]
        d1 = np.linalg.norm([1.0, -1.0])
        d2 = np.linalg.norm([1.0, -1.5])
        self.assertAlmostEqual(e.distance, (d1 ** -6 + d2 ** -6) ** (-1 / 6))
        self.assertLess(e.distance, d1)                    # sum is shorter than either

    def test_ambiguous_or_uses_all_alternatives(self):
        s = toy_session('assign (segid A and resid 1 and name CA) (segid B and resid 1 and name CA) '
                        '4.0 1.0 1.0 or (segid A and resid 1 and name HA) '
                        '(segid A and resid 1 and name HB1)\n')
        e = s.results[s.restraints.items[0].uid]
        expect = (5.0 ** -6 + np.sqrt(2) ** -6) ** (-1 / 6)
        self.assertAlmostEqual(e.distance, expect)
        self.assertEqual(e.topology, ra.MIXED)

    def test_segidless_hana_copies_and_literal(self):
        tbl = 'assign (resid 1 and name HA) (resid 1 and name HB1) 1.0 0.5 0.2\n'
        s = toy_session(tbl)
        e = s.results[s.restraints.items[0].uid]
        self.assertEqual([c.label for c in e.copies], ['A', 'B'])
        self.assertEqual(e.topology, ra.INTRA)
        s2 = toy_session(tbl, segidless_mode='literal')
        e2 = s2.results[s2.restraints.items[0].uid]
        self.assertEqual(len(e2.copies), 1)
        self.assertEqual(e2.topology, ra.MIXED)            # spans both chains
        self.assertLess(e2.distance, e.distance + 1e-9)

    def test_unresolved_and_unsupported(self):
        s = toy_session('assign (segid C and resid 1 and name CA) (segid A and resid 1 and name CA) 4 1 1\n'
                        'assign (segid A and resid 1 and name CA) ((segid B and name CA) around 6) 4 1 1\n'
                        'assign (segid A and resid 9 and name CA) (segid B and resid 1 and name CA) 4 1 1\n')
        a, b, c = s.restraints.items
        self.assertEqual(s.status_of(a), ra.STATUS_UNRESOLVED)
        self.assertIn('segid C not in the structure', s.results[a.uid].reason)
        self.assertEqual(s.status_of(b), ra.STATUS_UNSUPPORTED)
        self.assertEqual(s.status_of(c), ra.STATUS_UNRESOLVED)

    def test_chain_mapping(self):
        s = toy_session('assign (segid X and resid 1 and name CA) (segid Y and resid 1 and name CA) 5 1 1\n')
        r = s.restraints.items[0]
        self.assertEqual(s.status_of(r), ra.STATUS_UNRESOLVED)
        s.set_settings(segid_map={'X': 'A', 'Y': 'B'})
        self.assertEqual(s.status_of(r), ra.STATUS_SATISFIED)

    def test_alias_is_reported(self):
        s = toy_session('assign (segid A and resid 1 and name HA) (segid A and resid 1 and name HB3) 2 1 1\n',
                        methylene_mode='iupac')
        e = s.results[s.restraints.items[0].uid]
        self.assertTrue(any('HB3->HB1' in n for n in e.notes))


class EditingDoesNotMoveAtoms(unittest.TestCase):
    """Test 4 and Test 8: an edit changes the evaluation, never coordinates."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_interval_edit(self):
        scan = fd.scan(self.job)
        s = ss.Session()
        s.scan = scan
        path = scan.designated.path
        with open(path, 'rb') as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
        s.load_structure(path)
        xyz0 = s.structure.xyz.copy()
        s.load_tables([t for t in scan.tables if t.default_selected])
        r = [x for x in s.restraints.items if x.source_name == 'all_alt_3.tbl'][0]
        d = s.results[r.uid].distance
        before = s.stats()
        # make the restraint violated by moving its interval above the distance
        lo = round(d + 2.0, 2)
        s.restraints.set_bounds(r, lo + 1.0, 1.0, 1.0)
        s.evaluate(r)
        self.assertAlmostEqual(r.lower, lo)
        self.assertAlmostEqual(r.upper, lo + 2.0)
        self.assertEqual(s.status_of(r), ra.STATUS_VIOLATED)
        self.assertAlmostEqual(s.results[r.uid].violation, lo - d)
        self.assertAlmostEqual(s.results[r.uid].distance, d)        # same atoms, same distance
        self.assertEqual(s.stats()['violated'], before['violated'] + 1)
        self.assertEqual(s.original_stats['violated'], before['violated'])
        # selections (ambiguous 'or' clauses) untouched by the edit
        from HANA_RA.core.restraint_model import reparse
        orig = reparse(r.original_text)
        self.assertGreater(len(orig.pairs), 1)
        self.assertEqual([(a.text, b.text) for a, b in r.rec.pairs],
                         [(a.text, b.text) for a, b in orig.pairs])
        self.assertTrue(r.text.endswith('!ENDURANCE 100.0'))
        np.testing.assert_array_equal(s.structure.xyz, xyz0)
        with open(path, 'rb') as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), sha)
        # undo / redo
        s.restraints.undo()
        s.evaluate(r)
        self.assertEqual(r.text, r.original_text)
        s.restraints.redo()
        self.assertNotEqual(r.text, r.original_text)
        self.assertEqual(len(r.history), 3)

    def test_add_disable_and_preview(self):
        scan = fd.scan(self.job)
        s = ss.Session()
        s.scan = scan
        s.load_structure(scan.designated.path)
        xyz0 = s.structure.xyz.copy()
        s.load_tables([t for t in scan.tables if t.default_selected])
        n_inter = s.stats()['interchain']
        s.restraints.add('assign (segid A and resid 30 and name CA) '
                         '(segid B and resid 30 and name CA) 10.0 2.0 2.0',
                         file_key=s.restraints.items[-1].file_key,
                         source_name='all_alt_3.tbl')
        new = s.restraints.items[-1]
        s.evaluate(new)
        self.assertTrue(new.added)
        self.assertEqual(s.results[new.uid].topology, ra.INTER)
        self.assertEqual(s.stats()['interchain'], n_inter + 1)
        far = [r for r in s.restraints.items if s.results[r.uid].violation
               and s.results[r.uid].violation > 50][0]
        s.restraints.set_enabled([far], False)
        s.evaluate(far)
        self.assertEqual(s.status_of(far), ra.STATUS_DISABLED)
        pdb, pose, xyz = sa.preview(s)
        self.assertIn('APPROXIMATE RIGID-BODY GEOMETRIC PREVIEW', pdb)
        self.assertIn('NOT AN XPLOR-NIH', pdb)
        np.testing.assert_array_equal(s.structure.xyz, xyz0)         # model untouched
        moved = parse_pdb_text(pdb)
        a = moved.chain == 'A'
        np.testing.assert_allclose(moved.xyz[a], xyz0[s.structure.chain == 'A'], atol=1e-3)
        rows, info = sa.leave_one_out(s, max_terms=4)
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(r['pose_change_A'] >= 0 for r in rows))


class PrototypeBehaviour(unittest.TestCase):
    """The original prototype's checks, on its synthetic demo data."""

    def setUp(self):
        demo = os.path.join(os.path.dirname(HERE), 'examples', 'synthetic_demo')
        self.s = ss.Session()
        self.s.scan = fd.scan(demo)
        self.s.load_structure(os.path.join(demo, 'sample_structure.pdb'))
        self.s.load_tables([t for t in self.s.scan.tables])

    def test_preview_improves_mean_violation(self):
        before = self.s.stats()
        pdb, pose, xyz = sa.preview(self.s)
        after = self.s.stats(xyz=xyz)
        self.assertLess(after['mean_violation'], before['mean_violation'])
        self.assertGreater(pose['used'], 0)
        self.assertGreater(pose['translation_A'], 0.001)

    def test_zero_active_keeps_pose(self):
        self.s.restraints.set_enabled(self.s.restraints.items, False)
        self.s.evaluate_all()
        pdb, pose, xyz = sa.preview(self.s)
        self.assertEqual(pose['used'], 0)
        np.testing.assert_array_equal(xyz, self.s.structure.xyz)


if __name__ == '__main__':
    unittest.main()
