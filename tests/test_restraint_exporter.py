"""Export (requirement 5 / test 6), checked with HANA's own table readers."""
import csv
import io
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from HANA_RA.core import (                         # noqa: E402
    file_detector as fd, restraint_exporter as ex, restraint_parser as rp,
    session as ss)
import fixtures                                                   # noqa: E402

SCRIPTS = os.path.join(REPO, 'HANA_GUI', 'Scripts')


def hana_readers():
    """HANA's three table readers, or None where an import fails."""
    sys.path.insert(0, SCRIPTS)
    out = {}
    for mod, fn in (('HANA_Functions', 'ReadRestraintBlocks'),
                    ('HANA_OpenMM', 'read_blocks'),
                    ('HANA_StereoSwap', 'read_noe_restraints')):
        try:
            m = __import__(mod)
            out[mod] = getattr(m, fn)
        except Exception:
            out[mod] = None
    return out


def read(path):
    with open(path) as fh:
        return fh.read()


def sha(path):
    with open(path, 'rb') as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class ExportRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.job = fixtures.make_job(cls.tmp)
        cls.readers = hana_readers()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        scan = fd.scan(self.job)
        self.s = ss.Session()
        self.s.scan = scan
        self.s.load_structure(scan.designated.path)
        self.s.load_tables([t for t in scan.tables if t.default_selected])
        self.noe_key = [k for k in self.s.tables if k.endswith('noe.tbl')][0]
        self.alt_key = [k for k in self.s.tables if k.endswith('all_alt_3.tbl')][0]
        self.out = tempfile.mkdtemp(dir=self.tmp)

    def edit(self):
        rs = self.s.restraints
        noe = [r for r in rs.items if r.file_key == self.noe_key]
        alt = [r for r in rs.items if r.file_key == self.alt_key]
        rs.set_bounds(noe[0], 4.0, 1.0, 2.0)      # 2.70 0.90 0.00 -> 4.0 1.0 2.0
        rs.set_enabled([noe[1], noe[5]], False)
        rs.set_bounds(alt[0], 5.0, 1.0, 1.0)      # ambiguous: numbers only
        rs.add('assign (segid A and resid 30 and name HA) (segid B and resid 32 and name HN) 5.0 3.2 0.5',
               file_key=self.alt_key, source_name='all_alt_3.tbl')
        return noe, alt

    def test_reparse_preserves_everything(self):
        src_sha = sha(self.noe_key)
        noe, alt = self.edit()
        plan = [(self.noe_key, ex.versioned_path(self.out, 'noe.tbl')),
                (self.alt_key, ex.versioned_path(self.out, 'all_alt_3.tbl'))]
        rep = ex.validate(self.s, [k for k, _ in plan])
        self.assertTrue(rep.ok, rep.as_text())
        results = ex.export(self.s, plan)
        self.assertEqual(sha(self.noe_key), src_sha)           # original untouched
        self.assertEqual(os.path.basename(results[0]['path']), 'noe_modified.tbl')
        for res in results:
            self.assertEqual(res['check']['problems'], [], res)

        t = rp.parse_file(results[0]['path'])
        active = [r for r in t.records if not r.disabled_in_file]
        disabled = [r for r in t.records if r.disabled_in_file]
        self.assertEqual(len(active), 2362 - 2)
        self.assertEqual(len(disabled), 2)
        self.assertEqual([n.value for n in active[0].numbers[:3]], [4.0, 1.0, 2.0])
        self.assertEqual(active[0].selections[0].text, noe[0].rec.selections[0].text)
        # unmodified records are byte-identical
        orig = rp.parse_file(self.noe_key)
        self.assertEqual(active[1].raw, orig.records[2].raw)
        self.assertEqual(active[-1].raw, orig.records[-1].raw)

        t2 = rp.parse_file(results[1]['path'])
        a0 = t2.records[0]
        self.assertEqual(len(a0.pairs), len(alt[0].rec.pairs))   # ambiguity kept
        self.assertEqual([n.value for n in a0.numbers[:3]], [5.0, 1.0, 1.0])
        self.assertIn('!ENDURANCE', a0.raw)
        self.assertIn('resid 30 and name HA', t2.records[-1].raw)

        # re-importing restores disabled restraints as disabled
        s2 = ss.Session()
        s2.load_structure(self.s.structure_path)
        info = fd.inspect_table(results[0]['path'], 'x', 'noe_modified.tbl')
        s2.load_tables([info])
        self.assertEqual(sum(1 for r in s2.restraints.items if not r.enabled), 2)

    def test_hana_readers_ignore_disabled(self):
        self.edit()
        out = os.path.join(self.out, 'noe.tbl')
        ex.export(self.s, [(self.noe_key, out)])
        with open(out) as fh:
            text = fh.read()
        r = self.readers
        if r['HANA_Functions']:
            self.assertEqual(len(r['HANA_Functions'](text)), 2362 - 2)
        if r['HANA_OpenMM']:
            blocks, _ = r['HANA_OpenMM'](out)
            self.assertEqual(len(blocks), 2362 - 2)
            self.assertEqual(blocks[0][1][:3], [4.0, 1.0, 2.0])
        if r['HANA_StereoSwap']:
            rs = r['HANA_StereoSwap'](text)
            self.assertEqual(len(rs), 2362 - 2)
            self.assertEqual((rs[0]['target'], rs[1]['target']), (4.0, 2.7))
        self.assertTrue(any(r.values()), 'no HANA reader could be imported')

    def test_omit_mode_and_versions(self):
        self.edit()
        p1 = ex.versioned_path(self.out, 'noe.tbl')
        ex.export(self.s, [(self.noe_key, p1)], disabled_mode='omit')
        p2 = ex.versioned_path(self.out, 'noe.tbl')
        self.assertTrue(p2.endswith('noe_modified_v2.tbl'))
        ex.export(self.s, [(self.noe_key, p2)])
        p3 = ex.versioned_path(self.out, 'noe_modified.tbl')
        self.assertTrue(p3.endswith('noe_modified_v3.tbl'))
        t = rp.parse_file(p1)
        self.assertEqual(len(t.records), 2362 - 2)
        self.assertNotIn('HRS-DISABLED assign', read(p1))

    def test_refuses_to_overwrite_source(self):
        self.edit()
        with self.assertRaises(ValueError):
            ex.export(self.s, [(self.noe_key, self.noe_key)])

    def test_validation_catches_problems(self):
        rs = self.s.restraints
        r = [x for x in rs.items if x.file_key == self.noe_key][0]
        with self.assertRaises(ValueError):
            rs.set_bounds(r, -1, 0.5, 0.5)
        with self.assertRaises(ValueError):
            rs.set_text(r, 'assign (resid 2 and name HA*) (resid 2 nam HB2*) 2.7 0.9 0.0')
        rs.add('assign (segid A and resid 999 and name HA) (segid B and resid 2 and name HA) 5 1 1',
               file_key=self.alt_key, source_name='all_alt_3.tbl')
        twin = [x for x in rs.items if x.file_key == self.alt_key and not x.ambiguous][0]
        rs.add(twin.text.split('4.0')[0] + '19.0 0.5 0.5', file_key=self.alt_key,
               source_name='all_alt_3.tbl')
        self.s.evaluate_all()
        rep = ex.validate(self.s, [self.alt_key])
        text = rep.as_text()
        self.assertIn('atoms not found', text)
        self.assertIn('do not overlap', text)

    def test_history_report(self):
        self.edit()
        results = ex.export(self.s, [(self.noe_key, os.path.join(self.out, 'a.tbl')),
                                     (self.alt_key, os.path.join(self.out, 'b.tbl'))])
        jpath, cpath = ex.write_history(self.s, results, self.out)
        data = json.loads(read(jpath))
        changes = {c['restraint_id']: c for c in data['changes']}
        self.assertEqual(len(changes), 5)
        kinds = sorted(c['change'] for c in changes.values())
        self.assertEqual(kinds, ['added', 'edited', 'edited', 'removed (disabled)',
                                 'removed (disabled)'])
        for c in changes.values():
            self.assertTrue(c['exported_file'])
            self.assertTrue(c['last_modified'])
        rows = list(csv.DictReader(io.StringIO(read(cpath))))
        self.assertEqual(len(rows), 5)
        self.assertIn('original_restraint', rows[0])

    def test_prepare_job_folder(self):
        self.edit()
        res = ex.export(self.s, [(self.noe_key, os.path.join(self.out, 'noe_modified.tbl')),
                                 (self.alt_key, os.path.join(self.out, 'all_alt_mod.tbl'))])
        orig = sha(os.path.join(self.job, 'Initial_Files', 'noe.tbl'))
        dest, placed, skipped = ex.prepare_job_folder(self.s, res)
        self.assertTrue(dest.endswith('_restraints_v1'))
        self.assertEqual(sha(os.path.join(self.job, 'Initial_Files', 'noe.tbl')), orig)
        new = os.path.join(dest, 'Initial_Files', 'noe.tbl')
        self.assertEqual(sha(new), sha(res[0]['path']))
        self.assertTrue(os.path.exists(new + '.orig'))
        self.assertEqual(len(skipped), 1)                # all_alt is generated by HANA
        self.assertTrue(os.path.exists(os.path.join(dest, 'hana_config.json')))


if __name__ == '__main__':
    unittest.main()
