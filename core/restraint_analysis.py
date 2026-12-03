"""Evaluate distance restraints on a loaded structure.

Scientific conventions (all stated in the GUI and README)
--------------------------------------------------------
* Bounds: Xplor-NIH ``assign sel1 sel2 d d- d+`` admits ``[d - d-, d + d+]``
  (the lower bound is floored at 0).
* Violation: ``max(0, lower - r, r - upper)`` in Angstrom.
* Multi-atom selections and ambiguous ``or`` assignments are evaluated as
  Xplor-NIH's NOEPot does with its default *sum* averaging:
  ``r_eff = (sum over every atom pair of every alternative of r_ij^-6)^(-1/6)``.
  *center* averaging (distance between selection centroids) is available.
  The full assignment always contributes; no single pair is singled out.
  (One pair, the largest contributor, is chosen *only* to draw a line.)
* Segid-less selections - HANA's monomer tables (``noe.tbl``, ``dist_ca.tbl``)
  carry none - are interpreted, by default, the way HANA_Xplor.py's
  ``expand_dimer_tbl_content`` uses them: one copy of the restraint on each
  chain.  The restraint's reported distance/violation is that of its worst
  copy, and every copy is listed.  Residue numbers past the end of chain A
  (CYANA-style dimer numbering) map to the other chain at ``resid - offset``,
  as in HANA's ``detect_dimer_offset``.  The alternative, ``literal``, applies
  Xplor's own rule: a selection without segid spans every chain, which makes
  the restraint ambiguous between intra- and intermolecular pairs.
* A restraint is *unsupported* for geometry when it is not a two-selection
  distance record, or a selection uses a construct this tool cannot evaluate
  (``around``, ``byres``, ``attribute`` ...).  It is still listed and exported.
* A restraint is *unresolved* when a selection matches no atom.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import xplor_selection as xs

STATUS_SATISFIED = 'satisfied'
STATUS_VIOLATED = 'violated'
STATUS_DISABLED = 'disabled'
STATUS_UNRESOLVED = 'unresolved'
STATUS_UNSUPPORTED = 'unsupported'
STATUS_UNPARSED = 'unparsed'
STATUS_DUPLICATE = 'duplicate'

INTER, INTRA, MIXED = 'interchain', 'intrachain', 'intra/inter ambiguous'


@dataclass
class AnalysisSettings:
    segidless_mode: str = 'hana_copies'      # or 'literal'
    methylene_mode: str = 'ambiguous'
    averaging: str = 'sum'                    # or 'center'
    violation_threshold: float = 0.5          # Angstrom; HANA_Report counts > 0.5
    segid_map: dict = field(default_factory=dict)
    copy_chains: tuple = ()                   # chains for segid-less copies

    def key(self):
        return (self.segidless_mode, self.methylene_mode, self.averaging,
                tuple(sorted(self.segid_map.items())), tuple(self.copy_chains))


@dataclass
class Copy:
    label: str                 # 'A', 'B', or '' for a restraint with segids
    pairs: list                # list of (idx1 array, idx2 array)
    distance: float = None
    violation: float = None
    rep: tuple = None          # (i, j) drawn in PyMOL


@dataclass
class EvalResult:
    status: str
    distance: float | None = None
    violation: float | None = None
    copies: list = field(default_factory=list)
    worst: int = 0
    topology: str = ''         # INTER / INTRA / MIXED
    reason: str = ''
    notes: tuple = ()

    @property
    def resolvable(self):
        return self.distance is not None

    @property
    def rep_atoms(self):
        if not self.copies:
            return None
        return self.copies[self.worst].rep


def effective_distance(xyz, pairs, averaging='sum'):
    """r_eff for a list of (idx1, idx2) arrays; returns (r, (i, j)) of the
    largest contributor."""
    total = 0.0
    best = (np.inf, None)
    if averaging == 'center':
        inv6 = 0.0
        for a, b in pairs:
            ca, cb = xyz[a].mean(axis=0), xyz[b].mean(axis=0)
            r = float(np.linalg.norm(ca - cb))
            r = max(r, 1e-3)
            inv6 += r ** -6
            # representative: closest atoms of the two groups
            d = np.linalg.norm(xyz[a][:, None, :] - xyz[b][None, :, :], axis=2)
            k = np.unravel_index(np.argmin(d), d.shape)
            if d[k] < best[0]:
                best = (d[k], (int(a[k[0]]), int(b[k[1]])))
        return inv6 ** (-1.0 / 6.0), best[1]
    for a, b in pairs:
        d = np.linalg.norm(xyz[a][:, None, :] - xyz[b][None, :, :], axis=2)
        same = a[:, None] == b[None, :]
        d = np.where(same, np.inf, d)
        d = np.maximum(d, 1e-3)
        total += float(np.sum(d ** -6.0))
        k = np.unravel_index(np.argmin(d), d.shape)
        if d[k] < best[0]:
            best = (d[k], (int(a[k[0]]), int(b[k[1]])))
    if total <= 0:
        return None, None
    return total ** (-1.0 / 6.0), best[1]


def violation_of(r, lower, upper):
    return max(0.0, lower - r, r - upper)


def _shift_resids(node, offset):
    """Copy of *node* with every numeric resid reduced by *offset*."""
    if isinstance(node, xs.Prop) and node.key == 'resid':
        try:
            v = str(int(node.value) - offset)
            v2 = str(int(node.value2) - offset) if node.value2 is not None else None
            return xs.Prop('resid', v, v2)
        except ValueError:
            return node
    if isinstance(node, xs.And):
        return xs.And(tuple(_shift_resids(x, offset) for x in node.items))
    if isinstance(node, xs.Or):
        return xs.Or(tuple(_shift_resids(x, offset) for x in node.items))
    if isinstance(node, xs.Not):
        return xs.Not(_shift_resids(node.item, offset))
    return node


def _max_numeric_resid(node):
    vals = []
    for v in xs.collect(node, 'resid'):
        for part in v.split(':'):
            try:
                vals.append(int(part))
            except ValueError:
                pass
    return max(vals) if vals else None


def detect_dimer_offset(tables_resids, max_resid_a):
    """HANA_Xplor.detect_dimer_offset, on the residue numbers of a table."""
    b = [r for r in tables_resids if max_resid_a < r < 500]
    if not b:
        return max_resid_a
    min_b = min(b)
    hundreds = 100 * (min_b // 100)
    d_max = min_b - max_resid_a
    d_h = min_b - hundreds
    if d_max > 0 and (hundreds == 0 or d_max < d_h):
        return max_resid_a
    if hundreds > 0:
        return hundreds
    return max_resid_a


class Evaluator:
    def __init__(self, structure, settings: AnalysisSettings | None = None):
        self.st = structure
        self.settings = settings or AnalysisSettings()
        self.index = xs.AtomIndex(structure)
        self.chains = structure.chains
        self.file_offsets = {}     # file_key -> CYANA-style dimer offset
        self.has_h = bool(structure.is_hydrogen().any()) if len(structure) else False
        self.rebuild()

    def rebuild(self):
        s = self.settings
        self.sel = xs.SelectionEvaluator(self.index, s.methylene_mode, s.segid_map)
        if not s.copy_chains:
            protein = [c for c in self.chains
                       if np.any((self.st.chain == c) & (self.st.name == 'CA'))]
            s.copy_chains = tuple(protein or self.chains)
        self._cache = {}

    def chain_of(self, i):
        return self.st.chain[i]

    def max_resid(self, chain):
        m = self.st.chain == chain
        return int(self.st.resid[m].max()) if m.any() else 0

    def set_file_offset(self, file_key, resids):
        if not self.settings.copy_chains:
            return
        a = self.settings.copy_chains[0]
        self.file_offsets[file_key] = detect_dimer_offset(resids, self.max_resid(a))

    # ------------------------------------------------------------------
    def _resolve(self, ast, chain_ctx, file_key, copy_index):
        idx, notes = self.sel.atoms(ast, chain_ctx)
        if len(idx) or chain_ctx is None:
            return idx, notes
        # CYANA-style dimer numbering: resid beyond chain A -> other chain
        top = _max_numeric_resid(ast)
        if top is not None and top > self.max_resid(chain_ctx):
            off = self.file_offsets.get(file_key)
            chains = list(self.settings.copy_chains)
            if off and len(chains) >= 2:
                other = chains[(copy_index + 1) % len(chains)]
                idx2, notes2 = self.sel.atoms(_shift_resids(ast, off), other)
                if len(idx2):
                    return idx2, tuple(notes2) + (
                        f'resid >{self.max_resid(chain_ctx)} read as chain {other} '
                        f'(dimer numbering offset {off})',)
        return idx, notes

    def evaluate(self, r):
        """EvalResult for a :class:`~.restraint_model.Restraint`."""
        key = (r.text, r.file_key)
        hit = self._cache.get(key)
        if hit is None:
            hit = self._geometry(r)
            self._cache[key] = hit
        res = hit
        if res.status == 'ok':
            lo, hi = r.lower, r.upper
            out = EvalResult(status='', copies=res.copies, topology=res.topology,
                             notes=res.notes)
            worst, wv, wd = 0, -1.0, None
            for k, c in enumerate(res.copies):
                c.violation = violation_of(c.distance, lo, hi)
                if c.violation > wv:
                    worst, wv, wd = k, c.violation, c.distance
            out.worst, out.violation, out.distance = worst, wv, wd
            if not r.enabled:
                out.status = STATUS_DISABLED
            elif wv > self.settings.violation_threshold:
                out.status = STATUS_VIOLATED
            else:
                out.status = STATUS_SATISFIED
            return out
        if not r.enabled and res.status in (STATUS_UNRESOLVED, STATUS_UNSUPPORTED):
            return EvalResult(status=STATUS_DISABLED, reason=res.reason,
                              notes=res.notes, topology=res.topology)
        return res

    def _geometry(self, r):
        rec = r.rec
        if rec is None or rec.parse_status != 'ok':
            return EvalResult(status=STATUS_UNPARSED,
                              reason=(rec.parse_error if rec else 'could not be read'))
        if rec.kind != 'distance':
            return EvalResult(status=STATUS_UNSUPPORTED,
                              reason=f'{rec.kind} record - not a distance restraint')
        pairs = rec.pairs
        for a, b in pairs:
            for s in (a, b):
                if not s.ok:
                    return EvalResult(status=STATUS_UNSUPPORTED,
                                      reason=f'selection not understood: {s.error}')
                bad = xs.unsupported_keywords(s.ast)
                if bad:
                    return EvalResult(status=STATUS_UNSUPPORTED,
                                      reason='uses ' + ', '.join(sorted(set(bad))) +
                                      ', which this tool does not evaluate')
        segidless = any(not xs.has_segid(s.ast) for p in pairs for s in p)
        if segidless and self.settings.segidless_mode == 'hana_copies':
            contexts = list(self.settings.copy_chains)
        else:
            contexts = [None]
        copies, notes = [], set()
        try:
            for ci, ctx in enumerate(contexts):
                cpairs = []
                for a, b in pairs:
                    ia, na = self._resolve(a.ast, ctx if not xs.has_segid(a.ast) else None, r.file_key, ci)
                    ib, nb = self._resolve(b.ast, ctx if not xs.has_segid(b.ast) else None, r.file_key, ci)
                    notes.update(na)
                    notes.update(nb)
                    if len(ia) and len(ib):
                        cpairs.append((ia, ib))
                    elif len(pairs) == 1:
                        which = a.text if not len(ia) else b.text
                        segs = set(xs.collect(a.ast, 'segid') + xs.collect(b.ast, 'segid'))
                        missing = [s for s in segs if s.upper() not in self.index.known_segids
                                   and s.upper() not in self.index.known_chains
                                   and s.upper() not in self.settings.segid_map]
                        names = [n.upper() for n in xs.collect(a.ast, 'name') + xs.collect(b.ast, 'name')]
                        if not self.has_h and any(n.startswith(('H', 'Q', 'M')) for n in names):
                            return EvalResult(status=STATUS_UNRESOLVED,
                                              reason='the structure has no hydrogen atoms; '
                                                     'proton restraints need a protonated model',
                                              notes=tuple(sorted(notes)))
                        why = (f'segid {", ".join(missing)} not in the structure '
                               f'(chains {", ".join(self.chains)})' if missing else
                               f'no atom matches {" ".join(which.split())}' +
                               (f' on chain {ctx}' if ctx else ''))
                        return EvalResult(status=STATUS_UNRESOLVED, reason=why,
                                          notes=tuple(sorted(notes)))
                if not cpairs:
                    return EvalResult(status=STATUS_UNRESOLVED,
                                      reason='no alternative of the ambiguous '
                                             'assignment matches any atom'
                                             + (f' on chain {ctx}' if ctx else ''),
                                      notes=tuple(sorted(notes)))
                if len(cpairs) < len(pairs):
                    notes.add(f'{len(pairs) - len(cpairs)} of {len(pairs)} '
                              'alternatives match no atom'
                              + (f' (copy {ctx})' if ctx else ''))
                d, rep = effective_distance(self.st.xyz, cpairs, self.settings.averaging)
                if d is None:
                    return EvalResult(status=STATUS_UNRESOLVED,
                                      reason='both selections are the same atom')
                copies.append(Copy(label=ctx or '', pairs=cpairs, distance=d, rep=rep))
        except xs.UnsupportedSelection as exc:
            return EvalResult(status=STATUS_UNSUPPORTED,
                              reason=f'uses {exc}, which this tool does not evaluate')
        if len(contexts) > 1:
            notes.add('no segid: evaluated as HANA does, one copy per chain '
                      f'({", ".join(contexts)}); the worst copy is reported')
        return EvalResult(status='ok', copies=copies,
                          topology=self._topology(copies), notes=tuple(sorted(notes)))

    def _topology(self, copies):
        cross = same = False
        ch = self.st.chain
        for c in copies:
            for a, b in c.pairs:
                ca = ch[a]
                cb = ch[b]
                diff = ca[:, None] != cb[None, :]
                cross |= bool(diff.any())
                same |= bool((~diff).any())
        if cross and same:
            return MIXED
        return INTER if cross else INTRA

    def distance_on(self, result, xyz):
        """Worst-copy distance of an evaluated restraint on other coordinates."""
        if not result.copies:
            return None
        return max(effective_distance(xyz, c.pairs, self.settings.averaging)[0]
                   for c in result.copies)


# ---------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------

def statistics(restraints, results, threshold, structure=None):
    """Summary numbers for the restraints counted in the analysis.

    *restraints* and *results* are parallel; duplicates (``duplicate_of``) and
    removed added restraints are not counted.
    """
    active = resolvable = violated = 0
    viols = []
    inter = intra = mixed = 0
    unresolved = unsupported = disabled = 0
    covered = set()
    for r, e in zip(restraints, results):
        if r.removed or r.duplicate_of:
            continue
        if not r.enabled:
            disabled += 1
            continue
        if r.kind != 'distance' or e.status in (STATUS_UNPARSED, STATUS_UNSUPPORTED):
            unsupported += 1
            continue
        active += 1
        if not e.resolvable:
            unresolved += 1
            continue
        resolvable += 1
        viols.append(e.violation)
        if e.status == STATUS_VIOLATED:
            violated += 1
        if e.topology == INTER:
            inter += 1
        elif e.topology == MIXED:
            mixed += 1
        else:
            intra += 1
        if e.topology in (INTER, MIXED) and e.copies:
            covered.update(_interface_residues(e, structure))
    v = np.asarray(viols, dtype=float)
    over = v[v > threshold] if len(v) else v
    return {
        'active': active, 'resolvable': resolvable, 'violated': violated,
        'satisfied': resolvable - violated,
        'violation_pct': (100.0 * violated / resolvable) if resolvable else 0.0,
        'mean_violation': float(v.mean()) if len(v) else 0.0,
        'mean_violation_violated': float(over.mean()) if len(over) else 0.0,
        'max_violation': float(v.max()) if len(v) else 0.0,
        'sum_violation': float(v.sum()) if len(v) else 0.0,
        'interchain': inter, 'intrachain': intra, 'mixed': mixed,
        'interface_residues': len(covered),
        'unresolved': unresolved, 'unsupported': unsupported, 'disabled': disabled,
    }


def _interface_residues(e, st):
    out = set()
    if st is None:
        return out
    for c in e.copies:
        for a, b in c.pairs:
            for i in a:
                for j in b:
                    if st.chain[i] != st.chain[j]:
                        out.add((st.chain[i], int(st.resid[i])))
                        out.add((st.chain[j], int(st.resid[j])))
    return out


def conflicts(restraints, results):
    """Pairs of active restraints on the same atoms with disjoint intervals."""
    seen = {}
    out = []
    for r, e in zip(restraints, results):
        if r.removed or not r.enabled or not e.resolvable or r.duplicate_of:
            continue
        key = tuple(sorted(
            tuple(sorted((tuple(sorted(map(int, a))), tuple(sorted(map(int, b))))))
            for c in e.copies for a, b in c.pairs))
        if key in seen:
            other = seen[key]
            lo1, hi1 = r.lower, r.upper
            lo2, hi2 = other.lower, other.upper
            if hi1 < lo2 or hi2 < lo1:
                out.append((other, r))
        else:
            seen[key] = r
    return out
