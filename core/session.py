"""One analysis session: a structure, the chosen tables, their restraints.

GUI-free, so the whole workflow can be tested headless and both launch modes
(from HANA, standalone) share it.
"""
from __future__ import annotations

import os
import re

from . import file_detector as fd
from . import restraint_analysis as ra
from . import restraint_parser as rp
from . import xplor_selection as xs
from .restraint_model import Restraint, RestraintSet
from .structure_loader import read_pdb


def canonical_key(rec):
    """Text-level identity of an assignment: selections and bounds, with
    case, whitespace and comments normalised; the order of the two sides of
    each pair and of the ``or`` alternatives does not matter."""
    def norm(sel):
        t = re.sub(r'!.*', '', sel.text)
        t = re.sub(r'\s+', ' ', t.lower()).strip()
        t = re.sub(r'\(\s*', '(', t)
        t = re.sub(r'\s*\)', ')', t)
        t = re.sub(r'"\s*([a-z0-9]+)\s*"', r'\1', t)
        return t
    if rec is None or rec.kind != 'distance':
        return None
    pairs = tuple(sorted(tuple(sorted((norm(a), norm(b)))) for a, b in rec.pairs))
    nums = tuple(round(n.value, 3) for n in rec.numbers[:3])
    return pairs, nums


class Session:
    def __init__(self):
        self.scan = None
        self.structure = None
        self.structure_path = ''
        self.evaluator = None
        self.settings = ra.AnalysisSettings()
        self.tables = {}          # file_key -> TableInfo (loaded ones)
        self.restraints = RestraintSet()
        self.results = {}         # uid -> EvalResult
        self.original_stats = None
        self.messages = []

    # ------------------------------------------------------------------
    def scan_directory(self, path):
        self.scan = fd.scan(path)
        return self.scan

    def load_structure(self, path):
        st = read_pdb(path)
        if len(st) == 0:
            raise ValueError(f'{os.path.basename(path)} contains no ATOM records')
        self.structure = st
        self.structure_path = path
        self.settings.copy_chains = ()
        self.evaluator = ra.Evaluator(st, self.settings)
        self.messages = list(st.warnings)
        if len(st.chains) < 2:
            self.messages.append(f'{os.path.basename(path)} has {len(st.chains)} '
                                 'chain(s); interchain analysis needs a dimer.')
        return st

    def change_structure(self, path):
        """Analyse the same restraints (and edits) on another structure."""
        self.load_structure(path)
        for key, info in self.tables.items():
            self.evaluator.set_file_offset(key, _segidless_resids(info.table))
        self.evaluate_all()
        self.original_stats = self.stats(original=True)

    def load_tables(self, infos):
        """Build the restraint list from the chosen distance tables."""
        self.restraints.clear()
        self.tables = {}
        seen = {}
        for info in infos:
            table = info.table or rp.parse_file(info.path)
            info.table = table
            key = info.path
            self.tables[key] = info
            if self.evaluator is not None:
                self.evaluator.set_file_offset(key, _segidless_resids(table))
            stem = info.label
            for i, rec in enumerate(table.records):
                text = rec.active_text
                r = Restraint(uid=f'{stem}:{i + 1:04d}', file_key=key,
                              source_name=info.label, record_index=i,
                              original_text=text,
                              original_enabled=not rec.disabled_in_file,
                              text=text, rec=rec,
                              enabled=not rec.disabled_in_file,
                              restraint_type=info.category,
                              provenance=info.provenance)
                ck = canonical_key(r.rec)
                if ck is not None:
                    if ck in seen:
                        r.duplicate_of = seen[ck]
                    else:
                        seen[ck] = r.uid
                self.restraints.add_loaded(r)
        self.evaluate_all()
        self.original_stats = self.stats(original=True)
        return self.restraints

    # ------------------------------------------------------------------
    def evaluate(self, r):
        if self.evaluator is None:
            res = ra.EvalResult(status=ra.STATUS_UNRESOLVED, reason='no structure loaded')
        else:
            res = self.evaluator.evaluate(r)
        if r.duplicate_of and res.status not in (ra.STATUS_DISABLED,):
            res.notes = tuple(res.notes) + (f'duplicate of {r.duplicate_of}; '
                                            'not counted twice',)
        self.results[r.uid] = res
        return res

    def evaluate_all(self):
        # built aside and swapped in, so a reader never sees a half-filled dict
        fresh = {}
        old, self.results = self.results, fresh
        try:
            for r in self.restraints.items:
                self.evaluate(r)
        except Exception:
            self.results = old
            raise

    def status_of(self, r):
        res = self.results.get(r.uid)
        if res is None:
            res = self.evaluate(r)
        if r.duplicate_of and r.enabled:
            return ra.STATUS_DUPLICATE
        return res.status

    def set_settings(self, **kw):
        for k, v in kw.items():
            setattr(self.settings, k, v)
        if self.evaluator is not None:
            if 'copy_chains' not in kw:
                self.settings.copy_chains = ()
            self.evaluator.settings = self.settings
            self.evaluator.rebuild()
            for info in self.tables.values():
                self.evaluator.set_file_offset(info.path, _segidless_resids(info.table))
        self.evaluate_all()
        self.original_stats = self.stats(original=True)

    # ------------------------------------------------------------------
    def stats(self, original=False, xyz=None):
        """Statistics of the current (or the as-loaded) restraint set,
        optionally on other coordinates (a preview)."""
        rs, res = [], []
        thr = self.settings.violation_threshold
        for r in self.restraints.items:
            if original:
                if r.added:
                    continue
                proxy = _OriginalView(r)
                if proxy.text == r.text:
                    e = self.results.get(r.uid) or self.evaluate(r)
                    e = self._restatus(e, proxy.enabled, proxy, thr)
                else:
                    e = self.evaluator.evaluate(proxy) if self.evaluator else ra.EvalResult(ra.STATUS_UNRESOLVED)
                rs.append(proxy)
                res.append(e)
            else:
                if r.removed:
                    continue
                e = self.results.get(r.uid) or self.evaluate(r)
                rs.append(r)
                res.append(e)
        if xyz is not None:
            res = [self._on_coords(r, e, xyz, thr) for r, e in zip(rs, res)]
        return ra.statistics(rs, res, thr, self.structure)

    def _restatus(self, e, enabled, r, thr):
        if not e.resolvable:
            return e
        out = ra.EvalResult(status=e.status, distance=e.distance, violation=e.violation,
                            copies=e.copies, worst=e.worst, topology=e.topology,
                            notes=e.notes)
        if not enabled:
            out.status = ra.STATUS_DISABLED
        else:
            out.status = ra.STATUS_VIOLATED if (e.violation or 0) > thr else ra.STATUS_SATISFIED
        return out

    def _on_coords(self, r, e, xyz, thr):
        if not e.resolvable:
            return e
        worst_v, worst_d = -1, None
        for c in e.copies:
            d, _ = ra.effective_distance(xyz, c.pairs, self.settings.averaging)
            v = ra.violation_of(d, r.lower, r.upper)
            if v > worst_v:
                worst_v, worst_d = v, d
        out = ra.EvalResult(status=e.status, distance=worst_d, violation=worst_v,
                            copies=e.copies, topology=e.topology)
        if e.status != ra.STATUS_DISABLED:
            out.status = ra.STATUS_VIOLATED if worst_v > thr else ra.STATUS_SATISFIED
        return out

    def counted(self):
        """(restraint, result) pairs that enter the statistics/fits."""
        out = []
        for r in self.restraints.items:
            if r.removed or r.duplicate_of:
                continue
            out.append((r, self.results.get(r.uid) or self.evaluate(r)))
        return out

    def chain_pair(self):
        chains = list(self.settings.copy_chains) or (self.structure.chains if self.structure else [])
        return (chains[0], chains[1]) if len(chains) >= 2 else (None, None)


def _segidless_resids(table):
    out = []
    for rec in table.records:
        for s in rec.selections:
            if s.ok and not xs.has_segid(s.ast):
                for v in xs.collect(s.ast, 'resid'):
                    try:
                        out.append(int(v.split(':')[0]))
                    except ValueError:
                        pass
    return out


class _OriginalView:
    """A restraint as it was loaded, for the before/after comparison."""

    def __init__(self, r):
        self.uid = r.uid
        self.file_key = r.file_key
        self.text = r.original_text
        self.enabled = r.original_enabled
        self.removed = False
        self.added = False
        self.duplicate_of = r.duplicate_of
        if r.text == r.original_text:
            self.rec = r.rec
        else:
            from .restraint_model import reparse
            self.rec = reparse(r.original_text)

    @property
    def kind(self):
        return self.rec.kind if self.rec is not None else 'unparsed'

    @property
    def target(self):
        return self.rec.numbers[0].value if self.kind == 'distance' else None

    @property
    def dminus(self):
        return self.rec.numbers[1].value if self.kind == 'distance' else None

    @property
    def dplus(self):
        return self.rec.numbers[2].value if self.kind == 'distance' else None

    @property
    def lower(self):
        if self.kind != 'distance':
            return None
        return max(0.0, self.rec.numbers[0].value - self.rec.numbers[1].value)

    @property
    def upper(self):
        if self.kind != 'distance':
            return None
        return self.rec.numbers[0].value + self.rec.numbers[2].value
