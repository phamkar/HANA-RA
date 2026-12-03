"""Restraint objects, edits, undo/redo and the modification history.

A :class:`Restraint` wraps one record of a loaded table (or one the user
added).  Its *text* is the assignment exactly as it will be exported; edits
never go through a lossy intermediate form:

* changing d / d- / d+ replaces just those three numbers in the text, so the
  selections - ambiguous ``or`` clauses, wildcards, comments - are untouched;
* changing the atoms of a plain single-pair restraint writes a new assign
  statement in HANA's own format, keeping any trailing ``!`` comment;
* any restraint may be edited as text, which is re-parsed and validated.

Every change is recorded twice: on the undo stack of the
:class:`RestraintSet`, and in the restraint's own ``history`` list, which the
exporter turns into the reproducibility report.
"""
from __future__ import annotations

import datetime as _dt
import math
import re
from dataclasses import dataclass, field

from . import restraint_parser as rp
from . import xplor_selection as xs


def now_iso():
    return _dt.datetime.now().replace(microsecond=0).isoformat()


@dataclass
class Restraint:
    uid: str
    file_key: str               # path of the source table ('' for new file)
    source_name: str
    record_index: int | None    # position in the source table, None if added
    original_text: str          # '' for an added restraint
    original_enabled: bool
    text: str
    rec: object                 # current RawRecord (offsets refer to .text)
    enabled: bool = True
    added: bool = False
    removed: bool = False       # an added restraint taken out again
    restraint_type: str = ''    # file classification (NOE distance, ...)
    provenance: str = ''        # experimental / computational / unknown
    duplicate_of: str = ''
    history: list = field(default_factory=list)

    # -- numbers -----------------------------------------------------------
    @property
    def kind(self):
        return self.rec.kind if self.rec is not None else 'unparsed'

    def _num(self, k):
        if self.rec is None or len(self.rec.numbers) <= k:
            return None
        return self.rec.numbers[k].value

    @property
    def target(self):
        return self._num(0) if self.kind == 'distance' else None

    @property
    def dminus(self):
        return self._num(1) if self.kind == 'distance' else None

    @property
    def dplus(self):
        return self._num(2) if self.kind == 'distance' else None

    @property
    def lower(self):
        if self.target is None:
            return None
        return max(0.0, self.target - self.dminus)

    @property
    def upper(self):
        if self.target is None:
            return None
        return self.target + self.dplus

    @property
    def modified(self):
        return self.added or self.text != self.original_text or \
            self.enabled != self.original_enabled

    @property
    def ambiguous(self):
        return self.rec is not None and bool(self.rec.or_pairs)

    @property
    def line(self):
        return self.rec.line if (self.rec is not None and not self.added) else None

    def snapshot(self):
        return (self.text, self.enabled, self.removed)

    def restore(self, snap):
        text, enabled, removed = snap
        if text != self.text:
            self.text = text
            self.rec = reparse(text) if text else None
        self.enabled = enabled
        self.removed = removed

    def simple_pair(self):
        """((seg,res,name), (seg,res,name)) for a plain one-pair restraint."""
        if self.kind != 'distance' or self.ambiguous:
            return None
        s1, s2 = self.rec.selections
        if not (s1.ok and s2.ok):
            return None
        a, b = xs.simple_atom(s1.ast), xs.simple_atom(s2.ast)
        if a is None or b is None:
            return None
        return a, b

    def display_pair(self):
        """What the table shows for each side: first pair, wildcards kept."""
        if self.rec is None or len(self.rec.selections) < 2:
            return ('', '', ''), ('', '', '')
        out = []
        for s in self.rec.selections[:2]:
            if not s.ok:
                out.append(('?', '?', '?'))
                continue
            seg = '/'.join(dict.fromkeys(xs.collect(s.ast, 'segid') + xs.collect(s.ast, 'chain'))) or '*'
            res = '/'.join(dict.fromkeys(xs.collect(s.ast, 'resid'))) or '?'
            nm = '|'.join(dict.fromkeys(xs.collect(s.ast, 'name'))) or '?'
            out.append((seg, res, nm))
        return tuple(out)


def reparse(text):
    try:
        return rp.parse_assignment(text)
    except ValueError:
        recs = rp.parse_text_records_only(text)
        return recs[0] if recs else None


def _decimals(token):
    if 'e' in token.lower():
        return 3
    return len(token.split('.', 1)[1]) if '.' in token else 0


def format_number(value, like=''):
    d = max(_decimals(like), 2) if like else 2
    for k in range(d, 4):
        s = f'{value:.{k}f}'
        if abs(float(s) - value) < 1e-9:
            return s
    return f'{value:.3f}'


def replace_numbers(text, rec, values):
    """*text* with the first len(values) numbers of *rec* replaced in place."""
    pieces = []
    pos = 0
    for ref, v in zip(rec.numbers, values):
        pieces.append(text[pos:ref.start])
        new = format_number(v, ref.text)
        # keep column alignment where the original was padded
        if len(new) < len(ref.text):
            new = new.rjust(len(ref.text))
        pieces.append(new)
        pos = ref.end
    pieces.append(text[pos:])
    return ''.join(pieces)


def trailing_comment(text):
    m = re.search(r'(![^\n]*)\s*$', text)
    return m.group(1) if m else ''


def build_assign(sel1, sel2, target, dminus, dplus, comment=''):
    s1 = xs.format_selection(*sel1)
    s2 = xs.format_selection(*sel2)
    text = (f'assign {s1} {s2} {format_number(target)} '
            f'{format_number(dminus)} {format_number(dplus)}')
    if comment:
        text += ' ' + comment
    return text


def check_numbers(target, dminus, dplus):
    """An error message, or '' when the distance parameters are usable."""
    try:
        vals = [float(target), float(dminus), float(dplus)]
    except (TypeError, ValueError):
        return 'distances must be numbers'
    if not all(math.isfinite(v) for v in vals):
        return 'distances must be finite'
    if vals[0] <= 0:
        return 'the target distance must be positive'
    if vals[1] < 0 or vals[2] < 0:
        return 'd- and d+ are tolerances and must not be negative'
    if vals[0] + vals[2] > 100:
        return 'the upper bound exceeds 100 Å'
    return ''


class RestraintSet:
    """All loaded restraints, with undo/redo of every edit."""

    def __init__(self):
        self.items: list[Restraint] = []
        self.by_uid: dict[str, Restraint] = {}
        self._undo: list = []
        self._redo: list = []
        self._added_counter = 0
        self.listeners = []

    # -- population ------------------------------------------------------
    def add_loaded(self, r: Restraint):
        self.items.append(r)
        self.by_uid[r.uid] = r

    def clear(self):
        self.items.clear()
        self.by_uid.clear()
        self._undo.clear()
        self._redo.clear()

    def active(self):
        return [r for r in self.items if not r.removed]

    # -- change plumbing -------------------------------------------------
    def _commit(self, label, changes):
        """*changes*: list of (restraint, before_snapshot, action)."""
        real = [(r, b, a) for r, b, a in changes if r.snapshot() != b]
        if not real:
            return []
        when = now_iso()
        entry = []
        for r, before, action in real:
            after = r.snapshot()
            r.history.append({'time': when, 'action': action,
                              'before_text': before[0], 'after_text': after[0],
                              'before_enabled': before[1], 'after_enabled': after[1]})
            entry.append((r.uid, before, after, action))
        self._undo.append((label, entry))
        self._redo.clear()
        self._notify([r for r, _, _ in real])
        return [r for r, _, _ in real]

    def _notify(self, changed):
        for cb in list(self.listeners):
            cb(changed)

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def undo_label(self):
        return self._undo[-1][0] if self._undo else ''

    def redo_label(self):
        return self._redo[-1][0] if self._redo else ''

    def undo(self):
        if not self._undo:
            return []
        label, entry = self._undo.pop()
        changed = []
        when = now_iso()
        for uid, before, after, action in reversed(entry):
            r = self.by_uid[uid]
            r.restore(before)
            r.history.append({'time': when, 'action': f'undo {action}',
                              'before_text': after[0], 'after_text': before[0],
                              'before_enabled': after[1], 'after_enabled': before[1]})
            changed.append(r)
        self._redo.append((label, entry))
        self._notify(changed)
        return changed

    def redo(self):
        if not self._redo:
            return []
        label, entry = self._redo.pop()
        changed = []
        when = now_iso()
        for uid, before, after, action in entry:
            r = self.by_uid[uid]
            r.restore(after)
            r.history.append({'time': when, 'action': f'redo {action}',
                              'before_text': before[0], 'after_text': after[0],
                              'before_enabled': before[1], 'after_enabled': after[1]})
            changed.append(r)
        self._undo.append((label, entry))
        self._notify(changed)
        return changed

    # -- edits -----------------------------------------------------------
    def set_enabled(self, restraints, enabled):
        changes = []
        for r in restraints:
            if r.removed:
                continue
            before = r.snapshot()
            r.enabled = bool(enabled)
            changes.append((r, before, 'restored' if enabled else 'disabled'))
        return self._commit('Enable' if enabled else 'Disable', changes)

    def set_bounds(self, r, target, dminus, dplus):
        err = check_numbers(target, dminus, dplus)
        if err:
            raise ValueError(err)
        if r.kind != 'distance':
            raise ValueError('only distance restraints have d, d-, d+')
        before = r.snapshot()
        new_text = replace_numbers(r.text, r.rec, [float(target), float(dminus), float(dplus)])
        rec = reparse(new_text)
        if rec is None or rec.kind != 'distance':
            raise ValueError('the edited restraint could not be read back')
        r.text, r.rec = new_text, rec
        return self._commit('Edit distances', [(r, before, 'edited')])

    def set_atoms(self, r, sel1, sel2, target, dminus, dplus):
        """Rewrite a plain single-pair restraint with new atoms."""
        err = check_numbers(target, dminus, dplus)
        if err:
            raise ValueError(err)
        if r.ambiguous:
            raise ValueError('ambiguous restraints are edited as text, so no '
                             'alternative assignment is lost')
        for s in (sel1, sel2):
            if not s[1] or not s[2]:
                raise ValueError('each atom needs a residue and an atom name')
        new_text = build_assign(sel1, sel2, float(target), float(dminus),
                                float(dplus), trailing_comment(r.text))
        return self.set_text(r, new_text, label='Edit atoms')

    def set_text(self, r, text, label='Edit assignment'):
        rec = rp.parse_assignment(text)   # raises ValueError with a reason
        if rec.kind == 'distance':
            err = check_numbers(*[n.value for n in rec.numbers[:3]])
            if err:
                raise ValueError(err)
        before = r.snapshot()
        r.text, r.rec = text.strip('\n'), reparse(text.strip('\n'))
        return self._commit(label, [(r, before, 'edited')])

    def add(self, text, file_key, source_name, restraint_type='', provenance=''):
        rec = rp.parse_assignment(text)
        if rec.kind != 'distance':
            raise ValueError('a new restraint must be a two-selection distance '
                             'restraint with d, d-, d+')
        err = check_numbers(*[n.value for n in rec.numbers[:3]])
        if err:
            raise ValueError(err)
        self._added_counter += 1
        uid = f'new:{self._added_counter:03d}'
        while uid in self.by_uid:
            self._added_counter += 1
            uid = f'new:{self._added_counter:03d}'
        r = Restraint(uid=uid, file_key=file_key, source_name=source_name,
                      record_index=None, original_text='', original_enabled=True,
                      text=text.strip('\n'), rec=rec, enabled=True, added=True,
                      removed=True, restraint_type=restraint_type,
                      provenance=provenance or 'user-added')
        self.add_loaded(r)
        before = r.snapshot()            # (text, True, removed=True)
        r.removed = False
        return self._commit('Add restraint', [(r, before, 'added')])

    def remove_added(self, restraints):
        changes = []
        for r in restraints:
            if r.added and not r.removed:
                before = r.snapshot()
                r.removed = True
                changes.append((r, before, 'removed'))
        return self._commit('Remove', changes)

    def reset(self, restraints=None):
        """Back to the state as loaded (added restraints are removed)."""
        changes = []
        for r in (restraints if restraints is not None else self.items):
            before = r.snapshot()
            if r.added:
                r.removed = True
            else:
                if r.text != r.original_text:
                    r.text = r.original_text
                    r.rec = reparse(r.original_text)
                r.enabled = r.original_enabled
            changes.append((r, before, 'reset'))
        return self._commit('Reset', changes)

    def modified(self):
        return [r for r in self.items if r.modified and not (r.added and r.removed)]
