"""Parser tests on realistic Xplor-NIH tables, and the real HANA noe.tbl."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from HANA_RA.core import restraint_parser as rp      # noqa: E402
from HANA_RA.core import xplor_selection as xs       # noqa: E402
from fixtures import REAL_NOE, EXAMPLE                              # noqa: E402


class RealNoeRegression(unittest.TestCase):
    """HANA_GUI/example/.../Initial_Files/noe.tbl: the table the Streamlit
    prototype could not read (it required segid on every selection)."""

    @classmethod
    def setUpClass(cls):
        cls.table = rp.parse_file(REAL_NOE)
        with open(REAL_NOE) as fh:
            cls.text = fh.read()

    def test_every_assign_is_a_record(self):
        n_assign = len(re.findall(r'(?im)^\s*assign\b', self.text))
        self.assertEqual(n_assign, 2362)
        self.assertEqual(len(self.table.records), n_assign)

    def test_all_records_are_distance_restraints(self):
        bad = [r for r in self.table.records
               if r.parse_status != 'ok' or r.kind != 'distance' or r.warnings]
        self.assertEqual(bad, [])
        self.assertEqual(self.table.issues, [])

    def test_round_trip_is_byte_exact(self):
        self.assertEqual(self.table.reassemble(), self.text)

    def test_first_record_values(self):
        r = self.table.records[0]
        self.assertEqual([n.value for n in r.numbers], [2.70, 0.90, 0.00])
        a, b = r.selections
        self.assertEqual(xs.simple_atom(a.ast), (None, '2', 'HA*'))
        self.assertEqual(xs.simple_atom(b.ast), (None, '2', 'HB2*'))
        self.assertFalse(xs.has_segid(a.ast))

    def test_dihedral_and_ca_tables(self):
        aco = rp.parse_file(os.path.join(EXAMPLE, 'aco.tbl'))
        self.assertTrue(aco.records)
        self.assertTrue(all(r.kind == 'dihedral' for r in aco.records))
        ca = rp.parse_file(os.path.join(EXAMPLE, 'dist_ca.tbl'))
        self.assertTrue(all(r.kind == 'distance' for r in ca.records))


MULTI = """! a hand-written Xplor-NIH NOE table
set echo off message off end
noe
  nres = 3000
  class inter
  averaging inter sum

ASSIGN ( SEGId A and RESId 15 and NAME HA )
       ( SEGId B and RESId 42 and NAME HB# )   ! a methylene pair
       3.0  1.2  0.8

assi (segid "   A" and resi 23 and name HN)(segid "   B" and resi 18 and name HD1#) 4.5 2.7 1.0
  assign	(segid A and resid 5 and (name HB2 or name HB3))
	(segid B and resid 7:9 and name HA)
	5.0 3.2 0.5
{ assign (segid A and resid 1 and name HA) (segid B and resid 1 and name HA) 9 9 9 }
end
"""

AMBIG_XPLOR = """assign (segid A and resid 10 and name HD1#) (segid B and resid 75 and name HA)
       4.0 2.2 2.0
    or (segid A and resid 10 and name HD2#) (segid B and resid 75 and name HA)
    or (segid A and resid 13 and name HG2#) (segid B and resid 73 and name HB#)
assign (segid A and resid 3 and name HN) (segid B and resid 4 and name HN) 4.0 2.2 2.0 or (segid A and resid 3 and name HA) (segid B and resid 4 and name HN) !ENDURANCE 100.0
"""


class SyntaxCoverage(unittest.TestCase):
    def test_multiline_case_whitespace_comments(self):
        t = rp.parse_text(MULTI)
        self.assertEqual(t.reassemble(), MULTI)
        self.assertEqual(len(t.records), 3)       # the braced one is a comment
        r1, r2, r3 = t.records
        self.assertEqual([n.value for n in r1.numbers], [3.0, 1.2, 0.8])
        self.assertEqual(r1.class_name, 'inter')
        self.assertEqual(t.averaging, {'inter': 'sum'})
        self.assertEqual(xs.simple_atom(r2.selections[0].ast), ('A', '23', 'HN'))
        sel = r3.selections[0].ast
        self.assertIsNone(xs.simple_atom(sel))          # grouped names
        self.assertEqual(xs.collect(sel, 'name'), ['HB2', 'HB3'])
        self.assertEqual(xs.collect(r3.selections[1].ast, 'resid'), ['7:9'])
        self.assertIn('! a methylene pair', r1.raw)

    def test_ambiguous_assignments_preserved(self):
        t = rp.parse_text(AMBIG_XPLOR)
        a, b = t.records
        self.assertEqual(len(a.pairs), 3)
        self.assertEqual(len(b.pairs), 2)
        self.assertEqual([n.value for n in a.numbers], [4.0, 2.2, 2.0])
        self.assertTrue(b.raw.endswith('!ENDURANCE 100.0'))
        self.assertEqual(t.reassemble(), AMBIG_XPLOR)

    def test_or_before_numbers(self):
        t = rp.parse_text('assign (resid 1 and name HA) (resid 2 and name HN) '
                          'or (resid 1 and name HB*) (resid 2 and name HN) 3.0 1.0 1.0\n')
        r = t.records[0]
        self.assertEqual(len(r.pairs), 2)
        self.assertEqual([n.value for n in r.numbers], [3.0, 1.0, 1.0])

    def test_unsupported_selection_kept(self):
        txt = ('assign (segid A and resid 5 and name HA) '
               '((segid B and name HN) around 5.0) 4.0 1.0 1.0\n'
               'assign (byres (segid A and resid 3 and name CA)) '
               '(segid B and resid 9 and name HA) 6.0 2.0 2.0\n')
        t = rp.parse_text(txt)
        self.assertEqual(len(t.records), 2)
        for r in t.records:
            self.assertEqual(r.parse_status, 'ok')
            kws = [k for s in r.selections for k in xs.unsupported_keywords(s.ast)]
            self.assertTrue(kws)
        self.assertEqual(t.reassemble(), txt)

    def test_malformed_record_is_kept_not_dropped(self):
        txt = ('assign (resid 1 and name HA (resid 2 and name HN) 3.0 1.0 1.0\n'
               'assign (resid 3 and name HA) (resid 4 and name HN) 3.0 1.0 1.0\n'
               'assign (resid 5 and name HA) (resid 6 and name HN)\n'
               'garbage line here\n'
               'assign (resid 7 and name HA) (resid 8 and name HN) 2.5 0.5 0.5\n')
        t = rp.parse_text(txt)
        self.assertEqual(t.reassemble(), txt)
        status = [r.parse_status for r in t.records]
        self.assertEqual(status[0], 'error')
        self.assertIn('ok', status[1:])
        self.assertEqual(t.records[-1].numbers[0].value, 2.5)
        self.assertEqual(t.records[2].kind, 'other')      # no numbers
        self.assertTrue(any('garbage' in i for i in t.issues))

    def test_record_shapes(self):
        dih = ('assign ( resid 2 and name C ) ( resid 3 and name N )\n'
               '       ( resid 3 and name CA ) ( resid 3 and name C ) 1 -106.90 27.27 2\n')
        self.assertEqual(rp.parse_text(dih).records[0].kind, 'dihedral')
        rdc = ('assign (resid 500 and name OO) (resid 500 and name Z) (resid 500 and name X) '
               '(resid 500 and name Y) (resid 2 and name N) (resid 2 and name HN) -7.9 1.0\n')
        self.assertEqual(rp.parse_text(rdc).records[0].kind, 'rdc')

    def test_trailing_fields(self):
        t = rp.parse_text('assign (resid 1 and name HA) (resid 2 and name HN) '
                          '2.962 1.096 1.096 weight 1.000 ! from CYANA\n')
        r = t.records[0]
        self.assertEqual(r.parse_status, 'ok')
        self.assertIn('weight', r.extras)
        self.assertEqual(r.warnings, [])

    def test_disabled_blocks_round_trip(self):
        body = 'assign (resid 1 and name HA)\n   (resid 2 and name HN) 3.0 1.0 1.0'
        txt = ('assign (resid 3 and name HA) (resid 4 and name HN) 2.0 0.5 0.5\n\n'
               + rp.comment_out(body) + '\n')
        t = rp.parse_text(txt)
        self.assertEqual(len(t.records), 2)
        self.assertFalse(t.records[0].disabled_in_file)
        self.assertTrue(t.records[1].disabled_in_file)
        self.assertEqual(t.records[1].active_text, body)
        self.assertEqual(t.reassemble(), txt)

    def test_parse_assignment_validation(self):
        with self.assertRaises(ValueError):
            rp.parse_assignment('assign (resid 1 and name HA) (resid 2 and name HN)) 3 1 1')
        with self.assertRaises(ValueError):
            rp.parse_assignment('assign (resid 1 and name HA) (resid 2 and nam HN) 3 1 1')
        rec = rp.parse_assignment('ASSIGN (segid A and resid 1 and name HA) '
                                  '(segid B and resid 2 and name HN) 3 1 1')
        self.assertEqual(rec.kind, 'distance')


class SelectionLanguage(unittest.TestCase):
    def test_wildcards(self):
        rx = xs.wildcard_regex('HD#')
        self.assertTrue(rx.match('HD11') and rx.match('HD') and not rx.match('HDX'))
        self.assertTrue(xs.wildcard_regex('HB%').match('HB2'))
        self.assertTrue(xs.wildcard_regex('HG1+').match('HG12'))
        self.assertFalse(xs.wildcard_regex('HG1+').match('HG1'))

    def test_precedence_and_atom(self):
        ast = xs.parse_selection('(segid A and resid 3 or resid 5 and not name H*)')
        self.assertIsInstance(ast, xs.Or)
        self.assertEqual(xs.simple_atom(xs.parse_selection('(atom A 12 HA)')), ('A', '12', 'HA'))

    def test_aliases(self):
        alts = dict((a, n) for a, n in xs.name_aliases('HB1*', 'iupac'))
        self.assertIn('HB3*', alts)
        alts = [a for a, _ in xs.name_aliases('HB2*', 'hana')]
        self.assertEqual(alts, ['HB3*'])
        self.assertEqual(xs.name_aliases('HB2', 'strict'), [])
        self.assertIn('HB*', [a for a, _ in xs.name_aliases('QB')])
        self.assertIn('H', [a for a, _ in xs.name_aliases('HN')])


if __name__ == '__main__':
    unittest.main()
