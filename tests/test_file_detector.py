"""Directory detection and content-based classification (requirement 3)."""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from HANA_RA.core import file_detector as fd     # noqa: E402
import fixtures                                                 # noqa: E402


class HanaJobFolder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        cls.scan = fd.scan(cls.job)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def table(self, label):
        return [t for t in self.scan.tables if t.label == label][0]

    def test_layout(self):
        self.assertEqual(self.scan.job_dir, self.job)
        self.assertTrue(self.scan.results_dir.endswith('HANA_Best_Results'))
        self.assertEqual(self.scan.protein, 'SYNTH')
        self.assertTrue(self.scan.production_cycle.endswith(os.path.join('Cycles', '3')))

    def test_designated_final_structure(self):
        d = self.scan.designated
        self.assertIsNotNone(d)
        self.assertEqual(d.name, 'HANA_Final_Model.pdb')
        self.assertIn('identical to', d.note)
        names = [c.name for c in self.scan.structures]
        self.assertIn('HANA_Dimer_2.pdb', names)          # candidates still listed
        self.assertIn('HANA_Final_Ensemble.pdb', names)

    def test_picking_results_dir_directly(self):
        scan = fd.scan(os.path.join(self.job, 'HANA_Best_Results'))
        self.assertEqual(scan.job_dir, self.job)
        self.assertEqual(scan.designated.name, 'HANA_Final_Model.pdb')

    def test_classification_by_content(self):
        noe = self.table('HANA_Best_Results/Initial_Files/noe.tbl')
        self.assertEqual(noe.category, fd.NOE)
        self.assertEqual(noe.provenance, fd.EXPERIMENTAL)
        self.assertEqual(self.table('HANA_Best_Results/Initial_Files/dist_ca.tbl').category, fd.CA_DIST)
        self.assertEqual(self.table('HANA_Best_Results/Initial_Files/aco.tbl').category, fd.DIHEDRAL)
        hb = self.table('HANA_Best_Results/Initial_Files/hbond.tbl')
        self.assertEqual(hb.category, fd.HBOND)
        self.assertTrue(hb.uncertain)                      # syntax alone cannot prove it
        iface = self.table('all_alt_3.tbl')
        self.assertEqual(iface.category, fd.INTERFACE)
        self.assertEqual(iface.provenance, fd.COMPUTATIONAL)

    def test_content_not_filename(self):
        # an NOE table under a misleading name is still an NOE table
        d = tempfile.mkdtemp()
        try:
            shutil.copy(fixtures.REAL_NOE, os.path.join(d, 'dihedral.tbl'))
            shutil.copy(os.path.join(fixtures.EXAMPLE, 'aco.tbl'), os.path.join(d, 'distance.tbl'))
            scan = fd.scan(d)
            cats = {t.label: t.category for t in scan.tables}
            self.assertEqual(cats['dihedral.tbl'], fd.NOE)
            self.assertEqual(cats['distance.tbl'], fd.DIHEDRAL)
        finally:
            shutil.rmtree(d)

    def test_identical_copies_not_loaded_twice(self):
        dup = self.table('Initial_Files/noe.tbl')
        self.assertEqual(dup.duplicate_of, 'HANA_Best_Results/Initial_Files/noe.tbl')
        self.assertFalse(dup.default_selected)

    def test_default_selection(self):
        chosen = sorted(t.label for t in self.scan.tables if t.default_selected)
        self.assertEqual(chosen, ['HANA_Best_Results/Initial_Files/noe.tbl', 'all_alt_3.tbl'])


class Messages(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_empty_folder(self):
        scan = fd.scan(self.d)
        text = ' '.join(scan.messages)
        self.assertIn('No PDB structure', text)
        self.assertIn('No distance restraint table', text)

    def test_several_candidates_need_a_choice(self):
        pdb, *_ = fixtures.build_dimer()
        for n in ('model_a.pdb', 'model_b.pdb'):
            with open(os.path.join(self.d, n), 'w') as fh:
                fh.write(pdb)
        scan = fd.scan(self.d)
        self.assertIsNone(scan.designated)
        self.assertTrue(any('choose' in m for m in scan.messages))

    def test_malformed_table_does_not_stop_scan(self):
        with open(os.path.join(self.d, 'broken.tbl'), 'wb') as fh:
            fh.write(b'assign ((((( \xff\xfe garbage\n')
        shutil.copy(fixtures.REAL_NOE, os.path.join(self.d, 'noe.tbl'))
        scan = fd.scan(self.d)
        labels = {t.label: t for t in scan.tables}
        self.assertIn('broken.tbl', labels)
        self.assertEqual(labels['noe.tbl'].n_records, 2362)
        self.assertTrue(labels['broken.tbl'].parse_issues)


if __name__ == '__main__':
    unittest.main()
