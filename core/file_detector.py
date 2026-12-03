"""Find the final HANA structure and the restraint tables in a directory.

HANA's layout (HANA_Report.AssembleBestResults, HANA_Implementation.py)::

    <job>/                              the working directory set in HANA
        hana_config.json                {"ProteinName": ...}
        Initial_Files/                  inputs: noe.tbl, aco.tbl, dist_ca.tbl,
                                        hbond.tbl, noe_symm.tbl, *_H.pdb ...
        all_alt_0.tbl, hbond_interface_0.tbl   cycle-0 interface tables
        Cycles/<n>/                     per-cycle tables (noe_dimer.tbl,
                                        all_alt_<n>.tbl, hbond_dimer.tbl ...)
                                        and HANA_Dimer_<k>.pdb models
        HANA_Best_Results/              rebuilt from scratch by every run
            HANA_Final_Model.pdb        copy of rank 1, written by HANA
            Models/HANA_Dimer_<rank>.pdb
            HANA_Final_Ensemble.pdb     superimposed ensemble (multi-model)
            HanaAvgStructure.pdb        average structure (not a physical model)
            MODEL_RANKING.txt           "source cycle: <path>"
            Initial_Files/              the inputs as used by that run

Structure priority follows HANA's own naming - ``HANA_Final_Model.pdb`` is
the model HANA designates as final.  Energies are never used to choose.

Restraint tables are classified from their *contents* (record shapes, atom
names, distance ranges, HANA's ``!ENDURANCE``/``!USER`` markers); the file
name is used only as supporting evidence, and anything that cannot be decided
reliably is marked uncertain so the user can correct it.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field

from . import restraint_parser as rp
from . import xplor_selection as xs
from .structure_loader import chain_summary, count_models

# --- restraint categories ---------------------------------------------------
NOE = 'NOE distance'
INTERFACE = 'Interface distance (ambiguous)'
HBOND = 'Hydrogen bond (distance)'
CA_DIST = 'Cα distance'
DIST_OTHER = 'Other distance'
DIHEDRAL = 'Dihedral angle'
RDC = 'RDC'
PCS = 'PCS'
COUPLING = 'J-coupling'
MIXED = 'Mixed record types'
UNKNOWN = 'Unknown / unsupported'
EMPTY = 'Empty (no restraints)'

DISTANCE_CATEGORIES = (NOE, INTERFACE, HBOND, CA_DIST, DIST_OTHER)
ALL_CATEGORIES = DISTANCE_CATEGORIES + (DIHEDRAL, RDC, PCS, COUPLING, MIXED, UNKNOWN, EMPTY)

EXPERIMENTAL = 'experimental'
COMPUTATIONAL = 'computational'
DERIVED = 'HANA run-time copy'
USER = 'user-supplied'
UNKNOWN_ORIGIN = 'unknown'
PROVENANCES = (EXPERIMENTAL, COMPUTATIONAL, DERIVED, USER, UNKNOWN_ORIGIN)

SKIP_DIRS = {'web_results', 'Scripts', '__pycache__', '.git', 'h2orefine_tmp'}
MAX_FILES = 4000


@dataclass
class StructureCandidate:
    path: str
    role: str
    priority: int          # lower is better
    note: str = ''
    chains: dict = field(default_factory=dict)
    n_models: int = 1

    @property
    def name(self):
        return os.path.basename(self.path)


@dataclass
class TableInfo:
    path: str
    label: str              # unique display name (relative path)
    category: str
    confidence: str         # high | medium | low
    provenance: str
    reasons: list
    n_records: int
    kinds: dict
    sha256: str
    parse_issues: list
    duplicate_of: str = ''  # label of a byte-identical table already listed
    location: str = ''      # Initial_Files | HANA_Best_Results | Cycles/<n> | ...
    default_selected: bool = False
    table: object = None    # ParsedTable

    @property
    def is_distance(self):
        return self.category in DISTANCE_CATEGORIES

    @property
    def uncertain(self):
        return self.confidence != 'high'


@dataclass
class ScanResult:
    root: str
    job_dir: str
    results_dir: str
    protein: str
    structures: list
    tables: list
    messages: list
    production_cycle: str = ''

    @property
    def designated(self):
        """The structure HANA itself names as final, if there is exactly one."""
        best = [c for c in self.structures if c.priority == 0]
        return best[0] if len(best) == 1 else None


# ---------------------------------------------------------------------------
# layout
# ---------------------------------------------------------------------------

def locate(root):
    """(job_dir, results_dir) for a directory the user picked."""
    root = os.path.abspath(os.path.expanduser(root))
    if os.path.isdir(os.path.join(root, 'HANA_Best_Results')):
        return root, os.path.join(root, 'HANA_Best_Results')
    marks = ('HANA_Final_Model.pdb', 'MODEL_RANKING.txt', 'HANA_Final_Ensemble.pdb')
    if os.path.basename(root) == 'HANA_Best_Results' or any(
            os.path.exists(os.path.join(root, m)) for m in marks):
        return os.path.dirname(root), root
    if os.path.basename(root) in ('Initial_Files', 'Initial Files', 'Models'):
        parent = os.path.dirname(root)
        return locate(parent) if parent != root else (root, '')
    return root, ''


def protein_name(job_dir, results_dir):
    for path in (os.path.join(job_dir, 'hana_config.json'),
                 os.path.join(job_dir, 'hana_run.json')):
        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
            name = data.get('ProteinName') or data.get('protein')
            if name:
                return str(name)
        except (OSError, ValueError, AttributeError):
            pass
    ranking = os.path.join(results_dir, 'MODEL_RANKING.txt') if results_dir else ''
    try:
        with open(ranking, encoding='utf-8', errors='replace') as fh:
            m = re.match(r'HANA ensemble ranking - (.+)', fh.readline().strip())
            if m:
                return m.group(1)
    except OSError:
        pass
    return os.path.basename(job_dir.rstrip(os.sep)) or ''


def production_cycle_dir(job_dir, results_dir):
    """The cycle folder the final ensemble came from (MODEL_RANKING.txt), else
    the highest-numbered cycle."""
    if results_dir:
        try:
            with open(os.path.join(results_dir, 'MODEL_RANKING.txt'), encoding='utf-8',
                      errors='replace') as fh:
                for line in fh:
                    m = re.match(r'source cycle:\s*(.+)', line.strip())
                    if m:
                        path = m.group(1).strip()
                        if os.path.isdir(path):
                            return path
                        # job folder moved: keep the trailing Cycles/<n>
                        tail = re.search(r'Cycles[/\\](\d+)\s*$', path)
                        if tail:
                            cand = os.path.join(job_dir, 'Cycles', tail.group(1))
                            if os.path.isdir(cand):
                                return cand
        except OSError:
            pass
    cycles = glob.glob(os.path.join(job_dir, 'Cycles', '*'))
    numbered = [c for c in cycles if os.path.basename(c).isdigit() and os.path.isdir(c)]
    if numbered:
        return max(numbered, key=lambda c: int(os.path.basename(c)))
    return ''


# ---------------------------------------------------------------------------
# structures
# ---------------------------------------------------------------------------

def _sha(path, limit=None):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            h.update(fh.read() if limit is None else fh.read(limit))
    except OSError:
        return ''
    return h.hexdigest()


def find_structures(root, job_dir, results_dir, cycle_dir):
    out, seen = [], set()

    def add(path, role, priority, note=''):
        path = os.path.abspath(path)
        if path in seen or not os.path.isfile(path):
            return
        seen.add(path)
        out.append(StructureCandidate(path=path, role=role, priority=priority,
                                      note=note, chains=chain_summary(path),
                                      n_models=count_models(path)))

    if results_dir and os.path.isdir(results_dir):
        add(os.path.join(results_dir, 'HANA_Final_Model.pdb'),
            'HANA final model (designated by HANA: rank 1 of the final ensemble)', 0)
        models = glob.glob(os.path.join(results_dir, 'Models', '*.pdb'))

        def rank(p):
            m = re.search(r'(\d+)\.pdb$', p)
            return int(m.group(1)) if m else 10 ** 6
        for p in sorted(models, key=rank):
            add(p, f'Final ensemble member (rank {rank(p)} in MODEL_RANKING.txt)', 1)
        add(os.path.join(results_dir, 'HANA_Final_Ensemble.pdb'),
            'Superimposed final ensemble (multi-model; first model analysed)', 2)
        add(os.path.join(results_dir, 'HanaAvgStructure.pdb'),
            'Average structure (not a physical model)', 5)
    if cycle_dir:
        for p in sorted(glob.glob(os.path.join(cycle_dir, 'HANA_Dimer_*.pdb'))):
            add(p, f'Production-cycle model ({os.path.basename(cycle_dir)}), not ranked', 3)
        for p in sorted(glob.glob(os.path.join(cycle_dir, 'Final_Ensemble', '*.pdb'))):
            add(p, 'Final ensemble copy in the cycle folder', 3)
    for init in (os.path.join(job_dir, 'Initial_Files'),
                 os.path.join(job_dir, 'Initial Files')):
        for p in sorted(glob.glob(os.path.join(init, '*.pdb'))):
            add(p, 'Input file (predicted model or reference), not a HANA result', 6)
    # anything else under the chosen folder
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and d != 'Cycles']
        depth = dirpath[len(root):].count(os.sep)
        if depth > 3:
            dirnames[:] = []
        for f in filenames:
            if f.lower().endswith(('.pdb', '.ent')):
                count += 1
                if count > 200:
                    break
                add(os.path.join(dirpath, f), 'Other PDB file', 8)
    # a lone designated model is identical to rank 1: say so
    final = [c for c in out if c.priority == 0]
    rank1 = [c for c in out if c.priority == 1 and 'rank 1 ' in c.role]
    if final and rank1 and _sha(final[0].path) == _sha(rank1[0].path):
        final[0].note = f'identical to {os.path.relpath(rank1[0].path, results_dir)}'
    for c in out:
        if len(c.chains) < 2:
            c.note = (c.note + '; ' if c.note else '') + \
                f'{len(c.chains)} chain(s) - not a dimer model'
    out.sort(key=lambda c: (c.priority, c.path))
    return out


# ---------------------------------------------------------------------------
# restraint tables
# ---------------------------------------------------------------------------

_ACCEPTOR = re.compile(r'^O([DEGH]?\d*|T\d|XT)?\*?$')
_DONOR = re.compile(r'^(HN|H|N|NE\d?|ND\d|NH\d|NZ|OG\d?|OH|HE\d*|HD\d+|HH\d+|HG\d?)\*?$')


def _names(sel):
    return [n.upper() for n in xs.collect(sel.ast, 'name')] if sel.ok else []


def classify(table: rp.ParsedTable, path=''):
    """(category, confidence, provenance, reasons) from a table's contents."""
    recs = table.records
    reasons = []
    base = os.path.basename(path or table.path).lower()
    if not recs:
        return EMPTY, 'high', UNKNOWN_ORIGIN, ['no assign statements']
    kinds = Counter(r.kind for r in recs)
    main, n_main = kinds.most_common(1)[0]
    if n_main < 0.9 * len(recs):
        reasons.append('record types: ' + ', '.join(f'{k} {v}' for k, v in kinds.items()))
        return MIXED, 'low', UNKNOWN_ORIGIN, reasons
    if main == 'dihedral':
        reasons.append(f'{n_main} records with 4 selections and 4 numbers '
                       '(force constant, angle, range, exponent)')
        prov = EXPERIMENTAL if 'aco' in base or 'talos' in base else UNKNOWN_ORIGIN
        if prov == EXPERIMENTAL:
            reasons.append('aco/TALOS naming: backbone angles predicted from '
                           'measured chemical shifts')
        return DIHEDRAL, 'high', prov, reasons
    if main == 'rdc':
        reasons.append(f'{n_main} records with 6 selections (tensor OO/X/Y/Z + nuclei)')
        return RDC, 'high', EXPERIMENTAL if 'simulated' not in base else COMPUTATIONAL, reasons
    if main == 'pcs':
        return PCS, 'medium', UNKNOWN_ORIGIN, [f'{n_main} records with 5 selections']
    if main == 'coupling':
        return COUPLING, 'low', UNKNOWN_ORIGIN, [f'{n_main} records with 4 selections '
                                                 'and 2-3 numbers']
    if main != 'distance':
        return UNKNOWN, 'low', UNKNOWN_ORIGIN, ['record shape not recognised: '
                                                + ', '.join(kinds)]

    dist = [r for r in recs if r.kind == 'distance']
    text = table.text
    endurance = text.count('!ENDURANCE')
    user = text.count('!USER')
    ambiguous = sum(1 for r in dist if r.or_pairs)
    names = []
    hb_like = 0
    ca_only = 0
    for r in dist:
        n1, n2 = _names(r.selections[0]), _names(r.selections[1])
        names.extend(n1 + n2)
        if n1 and n2 and all(n == 'CA' for n in n1 + n2):
            ca_only += 1
        if n1 and n2:
            a = any(_ACCEPTOR.match(n) for n in n1) and any(_DONOR.match(n) for n in n2)
            b = any(_ACCEPTOR.match(n) for n in n2) and any(_DONOR.match(n) for n in n1)
            targets_ok = r.numbers and 1.4 <= r.numbers[0].value <= 3.6
            if (a or b) and targets_ok:
                hb_like += 1
    protons = sum(1 for n in names if n.startswith(('H', 'Q', 'M')))
    segs = set()
    for r in dist:
        for s in r.selections:
            if s.ok:
                segs.update(v.upper() for v in xs.collect(s.ast, 'segid'))
    inter = sum(1 for r in dist if _crosses(r))
    n = len(dist)

    if 'dimer' in base or re.match(r'.*_symm(_\d+)?\.tbl$', base):
        prov_runtime = True
    else:
        prov_runtime = False

    if ca_only >= 0.95 * n:
        reasons.append(f'{ca_only}/{n} restraints join Cα atoms only')
        reasons.append('Cα-Cα tables are normally derived from a structural '
                       'model (HANA writes dist_ca.tbl from the predicted model)')
        return CA_DIST, 'high', COMPUTATIONAL if not prov_runtime else DERIVED, reasons
    if endurance and (ambiguous or inter):
        reasons.append(f'{endurance} "!ENDURANCE" markers written by HANA for its '
                       'adaptive interface restraints')
        if ambiguous:
            reasons.append(f'{ambiguous} ambiguous "or" assignments')
        prov = USER if user and user == n else COMPUTATIONAL
        if hb_like >= 0.8 * n:
            return HBOND, 'medium', prov, reasons + [
                f'{hb_like}/{n} pair a donor with an acceptor at 1.4-3.6 Å']
        return INTERFACE, 'high', prov, reasons
    if hb_like >= 0.8 * n:
        reasons.append(f'{hb_like}/{n} restraints pair a donor with an acceptor '
                       'at 1.4-3.6 Å')
        reasons.append('hydrogen-bond tables use the same assign syntax as other '
                       'distance tables, so this is a probable classification')
        prov = UNKNOWN_ORIGIN
        if 'interface' in base or 'int' in base:
            prov = COMPUTATIONAL
            reasons.append('HANA writes hbond_interface*.tbl from the predicted model')
        return HBOND, 'medium', DERIVED if prov_runtime else prov, reasons
    if protons >= 0.8 * len(names):
        reasons.append(f'{protons}/{len(names)} selected atoms are protons or '
                       'proton pseudo-atoms (NOE-type)')
        if ambiguous:
            reasons.append(f'{ambiguous} ambiguous "or" assignments')
        if inter:
            reasons.append(f'{inter} restraints join different segids')
        conf = 'high' if not ambiguous else 'medium'
        if prov_runtime:
            prov = DERIVED
            reasons.append('file name marks a HANA run-time dimer copy of a '
                           'monomer table; it duplicates the original table')
        elif 'noe' in base or 'upl' in base:
            prov = EXPERIMENTAL
            reasons.append('NOE table naming (POKY/PONDEROSA/CYANA output)')
        else:
            prov = UNKNOWN_ORIGIN
            conf = 'medium'
        if user and user == n:
            prov = USER
        if inter and ambiguous and not ('noe' in base):
            return INTERFACE, 'medium', prov, reasons
        return NOE, conf, prov, reasons
    reasons.append('distance restraints between heavy atoms or mixed atom types')
    return DIST_OTHER, 'low', DERIVED if prov_runtime else UNKNOWN_ORIGIN, reasons


def _crosses(rec):
    segs = []
    for s in rec.selections[:2]:
        if not s.ok:
            return False
        v = {x.upper() for x in xs.collect(s.ast, 'segid')}
        segs.append(v)
    return bool(segs[0] and segs[1] and segs[0] != segs[1])


def find_tables(root, job_dir, results_dir, cycle_dir):
    places = []
    if results_dir:
        places.append((os.path.join(results_dir, 'Initial_Files'), 'HANA_Best_Results/Initial_Files'))
    places.append((os.path.join(job_dir, 'Initial_Files'), 'Initial_Files'))
    places.append((os.path.join(job_dir, 'Initial Files'), 'Initial Files'))
    if cycle_dir:
        places.append((cycle_dir, f'Cycles/{os.path.basename(cycle_dir)}'))
    places.append((job_dir, 'job folder'))
    exports = os.path.join(job_dir, 'Restraint_Studio_Exports')
    places.append((exports, 'Restraint_Studio_Exports'))
    if os.path.abspath(root) not in {os.path.abspath(p) for p, _ in places}:
        places.append((root, os.path.basename(root) or root))
    found, seen = [], set()
    for folder, where in places:
        for p in sorted(glob.glob(os.path.join(folder, '*.tbl'))):
            ap = os.path.abspath(p)
            if ap not in seen:
                seen.add(ap)
                found.append((ap, where))
    # generic folders: walk a little deeper
    if not results_dir and not os.path.isdir(os.path.join(job_dir, 'Initial_Files')):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            if dirpath[len(root):].count(os.sep) > 3:
                dirnames[:] = []
            for f in filenames:
                if f.lower().endswith('.tbl'):
                    ap = os.path.abspath(os.path.join(dirpath, f))
                    if ap not in seen:
                        seen.add(ap)
                        found.append((ap, os.path.relpath(dirpath, root)))
                        if len(found) > MAX_FILES:
                            break
    return found


def inspect_table(path, where, label):
    try:
        table = rp.parse_file(path)
    except OSError as exc:
        return TableInfo(path=path, label=label, category=UNKNOWN, confidence='low',
                         provenance=UNKNOWN_ORIGIN, reasons=[f'cannot read: {exc}'],
                         n_records=0, kinds={}, sha256='', parse_issues=[str(exc)],
                         location=where)
    except Exception as exc:   # a malformed file must never stop the scan
        return TableInfo(path=path, label=label, category=UNKNOWN, confidence='low',
                         provenance=UNKNOWN_ORIGIN, reasons=[f'parser error: {exc}'],
                         n_records=0, kinds={}, sha256=_sha(path),
                         parse_issues=[f'parser error: {exc}'], location=where)
    cat, conf, prov, reasons = classify(table, path)
    issues = list(table.issues)
    n_err = sum(1 for r in table.records if r.parse_status != 'ok')
    if n_err:
        issues.insert(0, f'{n_err} record(s) could not be read; they are kept '
                         'verbatim and listed as unparsed')
    n_dis = sum(1 for r in table.records if r.disabled_in_file)
    if n_dis:
        reasons.append(f'{n_dis} restraint(s) disabled by HANA Restraint Studio '
                       '(commented out) in this file')
    if table.encoding_note:
        issues.append(table.encoding_note)
    return TableInfo(path=path, label=label, category=cat, confidence=conf,
                     provenance=prov, reasons=reasons, n_records=len(table.records),
                     kinds=dict(Counter(r.kind for r in table.records)),
                     sha256=table.sha256, parse_issues=issues, location=where,
                     table=table)


def scan(root):
    """Inspect *root* (a HANA job folder, its HANA_Best_Results, or any folder)."""
    root = os.path.abspath(os.path.expanduser(root))
    messages = []
    if not os.path.isdir(root):
        return ScanResult(root, root, '', '', [], [], [f'Not a folder: {root}'])
    job_dir, results_dir = locate(root)
    if results_dir and not os.path.isdir(results_dir):
        results_dir = ''
    cycle_dir = production_cycle_dir(job_dir, results_dir)
    protein = protein_name(job_dir, results_dir)
    structures = find_structures(root, job_dir, results_dir, cycle_dir)
    if not results_dir:
        messages.append('No HANA_Best_Results folder here: this is not a '
                        'finished HANA job folder, so no structure is '
                        'designated as final.')
    if not structures:
        messages.append('No PDB structure was found in this folder.')
    elif not any(c.priority == 0 for c in structures):
        messages.append(f'{len(structures)} candidate structures and none named '
                        'HANA_Final_Model.pdb: please choose the model to analyse.')

    found = find_tables(root, job_dir, results_dir, cycle_dir)
    tables = []
    labels = Counter(os.path.basename(p) for p, _ in found)
    by_hash = {}
    for path, where in found:
        name = os.path.basename(path)
        label = name if labels[name] == 1 else f'{where}/{name}'
        info = inspect_table(path, where, label)
        if info.sha256 and info.sha256 in by_hash:
            info.duplicate_of = by_hash[info.sha256].label
            info.reasons.append(f'byte-identical to {info.duplicate_of}; not '
                                'loaded twice')
        elif info.sha256:
            by_hash[info.sha256] = info
        tables.append(info)
        if info.parse_issues:
            messages.append(f'{label}: ' + '; '.join(info.parse_issues[:3]))

    # what is ticked to begin with: experimental NOE + interface tables of the
    # inputs the final structure was calculated with
    # (the first location listed wins for a given file name: the results
    # snapshot, then Initial_Files; interface tables from the production cycle)
    picked = set()
    has_cycle_iface = any(t.category == INTERFACE and t.location.startswith('Cycles/')
                          for t in tables)
    for t in tables:
        ok = (not t.duplicate_of and t.provenance != DERIVED and
              t.category in (NOE, INTERFACE) and t.n_records > 0)
        if ok and t.category == INTERFACE and has_cycle_iface:
            ok = t.location.startswith('Cycles/')
        name = os.path.basename(t.path)
        if ok and t.category == NOE and name in picked:
            ok = False
        if ok:
            picked.add(name)
        t.default_selected = ok
    # A folder with no NOE or interface table (a plain folder opened on its
    # own): start with its other distance tables rather than with nothing.
    if not any(t.default_selected for t in tables):
        for t in tables:
            t.default_selected = (t.is_distance and t.n_records > 0 and
                                  not t.duplicate_of and t.provenance != DERIVED)
    if not any(t.is_distance for t in tables):
        messages.append('No distance restraint table was detected.')
    return ScanResult(root=root, job_dir=job_dir, results_dir=results_dir,
                      protein=protein, structures=structures, tables=tables,
                      messages=messages, production_cycle=cycle_dir)
