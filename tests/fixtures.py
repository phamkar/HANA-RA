"""Build a synthetic HANA job folder for tests.

The geometry is real but the dimer is NOT: chain A is model 1 of the example
monomer that ships with HANA (HANA_GUI/example/.../final.pdb), chain B is a
C2 copy placed beside it.  The layout and the table formats are HANA's own
(HANA_Report.AssembleBestResults, HANA_Functions.AmbiguousRestraintLines,
HANA_Functions.write_hbond_tbl).  The real example noe.tbl is used as is.
"""
from __future__ import annotations

import json
import os
import shutil

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
# The window remembers its layout; tests keep that out of the user's ~/.hana.
if 'HRS_LAYOUT_FILE' not in os.environ:
    import tempfile as _tempfile
    os.environ['HRS_LAYOUT_FILE'] = os.path.join(_tempfile.mkdtemp(prefix='hrs_layout_'),
                                                 'layout.ini')
REPO = os.path.dirname(os.path.dirname(HERE))
EXAMPLE = os.path.join(REPO, 'HANA_GUI', 'example', 'path', 'protein', 'Initial_Files')
REAL_NOE = os.path.join(EXAMPLE, 'noe.tbl')


def _model1_lines(path):
    out = []
    with open(path) as fh:
        for ln in fh:
            if ln.startswith('ENDMDL'):
                break
            if ln.startswith('ATOM'):
                out.append(ln.rstrip('\n'))
    return out


def _fmt(ln, chain, xyz, serial):
    ln = ln.ljust(80)
    return (f'ATOM  {serial:5d} {ln[12:16]}{ln[16]}{ln[17:20]} {chain}{ln[22:26]}{ln[26]}   '
            f'{xyz[0]:8.3f}{xyz[1]:8.3f}{xyz[2]:8.3f}{ln[54:60]}{ln[60:66]}      '
            f'{chain:<4s}{ln[76:78]}')


def build_dimer(gap=3.6, perturb=0.0):
    """(pdb_text, coordinate dict) of a C2 dimer from the example monomer."""
    lines = _model1_lines(os.path.join(EXAMPLE, 'final.pdb'))
    X = np.array([[float(l[30:38]), float(l[38:46]), float(l[46:54])] for l in lines])
    heavy = np.array([not l[12:16].strip().startswith('H') for l in lines])
    c = X.mean(axis=0)

    def mate(D):
        p = c + np.array([D / 2.0, 0.0, 0.0])
        Y = X.copy()
        Y[:, 0] = 2 * p[0] - X[:, 0]
        Y[:, 1] = 2 * p[1] - X[:, 1]
        return Y

    lo, hi = 0.0, 80.0
    for _ in range(50):
        mid = (lo + hi) / 2
        Y = mate(mid)
        dmin = np.min(np.linalg.norm(X[heavy][:, None] - Y[heavy][None], axis=2))
        if dmin < gap:
            lo = mid
        else:
            hi = mid
    Y = mate(hi)
    if perturb:
        Y = Y + np.array([perturb, 0, 0])
    out, serial = [], 1
    for chain, coords in (('A', X), ('B', Y)):
        for ln, xyz in zip(lines, coords):
            out.append(_fmt(ln, chain, xyz, serial))
            serial += 1
        out.append('TER')
    out.append('END')
    return '\n'.join(out) + '\n', lines, X, Y


def interface_tables(lines, X, Y, n=12):
    """HANA-style ambiguous interface restraints from close interchain H pairs."""
    names = [l[12:16].strip() for l in lines]
    resid = [int(l[22:26]) for l in lines]
    isH = np.array([n_.startswith('H') for n_ in names])
    iH = np.flatnonzero(isH)
    D = np.linalg.norm(X[iH][:, None] - Y[iH][None], axis=2)
    close = np.argwhere(D < 5.0)
    by_res = {}
    for a, b in close:
        i, j = iH[a], iH[b]
        by_res.setdefault((resid[i], resid[j]), []).append((D[a, b], names[i], names[j]))
    lines_out = []
    for (ri, rj), pairs in sorted(by_res.items(), key=lambda kv: min(p[0] for p in kv[1]))[:n]:
        pairs.sort()
        cands = [(ri, a, rj, b) for _, a, b in pairs[:3]]
        for root, partner in (('A', 'B'), ('B', 'A')):
            clauses = [f'(segid {root} and resid {n1} and name {a1}) '
                       f'(segid {partner} and resid {n2} and name {a2})'
                       for n1, a1, n2, a2 in cands]
            text = f'assign {clauses[0]} 4.0 2.2 2.0'
            for cl in clauses[1:]:
                text += f' or {cl}'
            lines_out.append(text + ' !ENDURANCE 100.0')
    # one restraint the structure cannot satisfy (far-apart residues)
    far = np.argmax(np.linalg.norm(X[iH][:, None] - Y[iH][None], axis=2).min(axis=1))
    i = iH[far]
    lines_out.append(f'assign (segid A and resid {resid[i]} and name {names[i]}) '
                     f'(segid B and resid {resid[i]} and name {names[i]}) 4.0 2.2 2.0 '
                     '!ENDURANCE 40.0')
    return '\n'.join(lines_out) + '\n'


def make_job(root, protein='SYNTH'):
    """A HANA job folder in *root*; returns its path."""
    job = os.path.join(root, protein)
    init = os.path.join(job, 'Initial_Files')
    cyc = os.path.join(job, 'Cycles', '3')
    best = os.path.join(job, 'HANA_Best_Results')
    for d in (init, cyc, os.path.join(best, 'Models')):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(job, 'hana_config.json'), 'w') as fh:
        json.dump({'ProteinName': protein, 'BENCHMARKING': False}, fh)
    for name in ('noe.tbl', 'aco.tbl', 'dist_ca.tbl'):
        shutil.copy(os.path.join(EXAMPLE, name), os.path.join(init, name))
    pdb, lines, X, Y = build_dimer()
    # hbond.tbl in HANA's write_hbond_tbl format (backbone H...O, intra-chain)
    names = [l[12:16].strip() for l in lines]
    resid = [int(l[22:26]) for l in lines]
    iH = [k for k, n in enumerate(names) if n == 'H']
    iO = [k for k, n in enumerate(names) if n == 'O']
    hb = []
    for a in iH:
        for b in iO:
            d = np.linalg.norm(X[a] - X[b])
            if d < 2.3 and abs(resid[a] - resid[b]) > 2:
                for seg in 'AB':
                    hb.append(f'assign (segid {seg} and resid {resid[a]} and name HN) '
                              f'(segid {seg} and resid {resid[b]} and name O) {d:.2f} 0.50 0.50')
    with open(os.path.join(init, 'hbond.tbl'), 'w') as fh:
        fh.write('\n'.join(hb) + '\n')
    iface = interface_tables(lines, X, Y)
    with open(os.path.join(cyc, 'all_alt_3.tbl'), 'w') as fh:
        fh.write(iface)
    with open(os.path.join(job, 'all_alt_0.tbl'), 'w') as fh:
        # cycle 0 holds more candidates than survive to the production cycle
        fh.write(interface_tables(lines, X, Y, n=20))
    for k in (1, 2, 3):
        p2, *_ = build_dimer(perturb=0.2 * (k - 1))
        with open(os.path.join(cyc, f'HANA_Dimer_{k + 10}.pdb'), 'w') as fh:
            fh.write(p2)
        with open(os.path.join(best, 'Models', f'HANA_Dimer_{k}.pdb'), 'w') as fh:
            fh.write(p2)
    with open(os.path.join(best, 'HANA_Final_Model.pdb'), 'w') as fh:
        fh.write(pdb)
    with open(os.path.join(best, 'HANA_Final_Ensemble.pdb'), 'w') as fh:
        fh.write('MODEL        1\n' + pdb.replace('END\n', '') + 'ENDMDL\nEND\n')
    with open(os.path.join(best, 'MODEL_RANKING.txt'), 'w') as fh:
        fh.write(f'HANA ensemble ranking - {protein}\nsource cycle: {cyc}\n\n'
                 'rank  name in Models/        original file\n'
                 '   1  HANA_Dimer_1.pdb       HANA_Dimer_11.pdb\n')
    shutil.copytree(init, os.path.join(best, 'Initial_Files'))
    return job
