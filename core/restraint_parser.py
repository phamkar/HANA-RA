"""Parser for Xplor-NIH restraint tables (.tbl).

Design rules
------------
* **Nothing is discarded.**  The file is cut into an ordered list of
  segments - verbatim text and restraint records - whose concatenation is the
  original file byte for byte.  Text that is not a restraint (comments,
  ``set ... end``, ``class``, ``noe ... end`` wrappers, or anything
  unrecognised) is kept as a text segment.  A record that cannot be read
  becomes a record with ``parse_status='error'`` and its exact text.
* **Nothing is simplified.**  Each record keeps its original text.  Atom
  selections are parsed into ASTs for analysis, but export of an unmodified
  record writes the original text back, and a distance edit only replaces the
  three numbers in place, so ambiguous ``or`` assignments, wildcards and
  comments survive untouched.
* **Ambiguity is preserved.**  A distance record holds every ``(sel1, sel2)``
  pair: the first one and each ``or`` alternative.

Supported syntax
----------------
``ASSIgn`` with Xplor's four-letter abbreviations, any case, any whitespace
and line breaks; ``!`` and ``{ ... }`` comments anywhere; ``or`` clauses after
the numbers (Xplor's form, also HANA's one-line form) or before them;
trailing ``weight/peak/volume/ppm`` fields; 4-selection dihedral, 6-selection
RDC (SANI), 5-selection PCS records, which are classified but not evaluated.

Records commented out by HANA Restraint Studio itself (lines starting with
``!HRS-DISABLED``) are recognised and restored as *disabled* records, so a
re-imported export keeps its disabled restraints visible.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field

from . import xplor_selection as xs

DISABLED_PREFIX = '!HRS-DISABLED '
WAS_PREFIX = '!HRS-WAS '

STATEMENT_WORDS = {
    'assi', 'clas', 'set', 'end', 'noe', 'nres', 'aver', 'pote', 'scal',
    'ceil', 'sqco', 'sqex', 'sqof', 'soex', 'rswi', 'asym', 'mono', 'temp',
    'rest', 'coup', 'sani', 'dani', 'dihe', 'vean', 'harm', 'flag', 'eval',
    'pred', 'dist', 'rmsd', 'cv', 'part', 'outd', 'remark', 'rema', 'coun',
}
TRAILING_FIELDS = {'weight', 'weig', 'peak', 'volume', 'volu', 'ppm1', 'ppm2',
                   'hpp1', 'hpp2', 'spectrum', 'spec', 'intensity', 'inte'}

NUM_RE = re.compile(r'^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?$')


@dataclass
class Token:
    kind: str       # 'word' | 'lp' | 'rp' | 'str'
    value: str
    start: int
    end: int
    line_start: bool = False


@dataclass
class SelectionRef:
    text: str               # selection text including outer parentheses
    start: int              # offsets relative to the record's raw text
    end: int
    ast: object = None
    error: str = ''

    @property
    def ok(self):
        return self.ast is not None


@dataclass
class NumberRef:
    value: float
    text: str
    start: int
    end: int


@dataclass
class RawRecord:
    """One assign statement as read from the file."""
    raw: str
    start: int              # offset in the file
    end: int
    line: int
    selections: list        # list[SelectionRef], in file order
    numbers: list           # list[NumberRef]
    or_pairs: list          # list[tuple[SelectionRef, SelectionRef]]
    extras: str = ''
    class_name: str = ''
    parse_status: str = 'ok'      # 'ok' | 'error'
    parse_error: str = ''
    warnings: list = field(default_factory=list)
    disabled_in_file: bool = False
    # For a record read back from "!HRS-DISABLED" lines: the uncommented
    # text, which the selection/number offsets refer to.
    enabled_text: str = ''

    @property
    def active_text(self):
        return self.enabled_text or self.raw

    @property
    def kind(self):
        """distance | dihedral | rdc | pcs | other, from the record's shape."""
        n_sel = len(self.selections)
        n_num = len(self.numbers)
        if self.parse_status != 'ok':
            return 'unparsed'
        if n_sel == 2 and n_num >= 3:
            return 'distance'
        if n_sel == 4 and n_num == 4:
            return 'dihedral'
        if n_sel == 4 and n_num in (2, 3):
            return 'coupling'
        if n_sel == 6:
            return 'rdc'
        if n_sel == 5:
            return 'pcs'
        return 'other'

    @property
    def pairs(self):
        if len(self.selections) != 2:
            return []
        return [(self.selections[0], self.selections[1])] + list(self.or_pairs)


@dataclass
class ParsedTable:
    path: str
    text: str
    sha256: str
    segments: list          # list of ('text', str) | ('record', int)
    records: list           # list[RawRecord]
    issues: list            # list[str]: what could not be read, and where
    averaging: dict = field(default_factory=dict)   # class -> averaging type
    encoding_note: str = ''

    @property
    def name(self):
        return os.path.basename(self.path)

    def reassemble(self):
        out = []
        for kind, val in self.segments:
            out.append(val if kind == 'text' else self.records[val].raw)
        return ''.join(out)


# ---------------------------------------------------------------------------
# tokenizer
# ---------------------------------------------------------------------------

def tokenize(text):
    """Tokens of *text*, skipping whitespace and ``!``/``{}`` comments."""
    tokens = []
    i, n = 0, len(text)
    line_start = True
    while i < n:
        c = text[i]
        if c == '\n':
            line_start = True
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if c == '!':
            j = text.find('\n', i)
            i = n if j < 0 else j
            continue
        if c == '{':
            depth, j = 1, i + 1
            while j < n and depth:
                if text[j] == '{':
                    depth += 1
                elif text[j] == '}':
                    depth -= 1
                j += 1
            i = j
            continue
        if c == '(':
            tokens.append(Token('lp', c, i, i + 1, line_start))
            i += 1
        elif c == ')':
            tokens.append(Token('rp', c, i, i + 1, line_start))
            i += 1
        elif c in '"\'':
            j = text.find(c, i + 1)
            j = n - 1 if j < 0 else j
            tokens.append(Token('str', text[i + 1:j], i, j + 1, line_start))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '()!{"\'':
                j += 1
            tokens.append(Token('word', text[i:j], i, j, line_start))
            i = j
        line_start = False
    return tokens


def _kw(tok):
    return tok.value.lower()[:4] if tok.kind == 'word' else ''


def _is_number(tok):
    return tok.kind == 'word' and bool(NUM_RE.match(tok.value))


def _to_float(text):
    return float(text.replace('d', 'e').replace('D', 'e'))


def _line_of(text, offset):
    return text.count('\n', 0, offset) + 1


# ---------------------------------------------------------------------------
# record parsing
# ---------------------------------------------------------------------------

class _RecordError(Exception):
    pass


def _group(tokens, k, text):
    """Index past the balanced ``( ... )`` starting at tokens[k]."""
    depth = 0
    j = k
    while j < len(tokens):
        t = tokens[j]
        if t.kind == 'lp':
            depth += 1
        elif t.kind == 'rp':
            depth -= 1
            if depth == 0:
                return j + 1
        elif depth > 0 and t.line_start and _kw(t) == 'assi':
            raise _RecordError(f'unbalanced parentheses (line {_line_of(text, tokens[k].start)})')
        j += 1
    raise _RecordError(f'unbalanced parentheses (line {_line_of(text, tokens[k].start)})')


def _parse_record(tokens, k, text):
    """Parse the assign statement at tokens[k]; returns (fields, next index)."""
    start_tok = tokens[k]
    j = k + 1
    sels, nums, or_pairs, extras_tokens = [], [], [], []
    while j < len(tokens) and tokens[j].kind == 'lp':
        e = _group(tokens, j, text)
        sels.append((tokens[j].start, tokens[e - 1].end))
        j = e
    if not sels:
        raise _RecordError('assign without atom selections')

    def read_numbers(j):
        while j < len(tokens) and _is_number(tokens[j]) and not (
                tokens[j].line_start and nums and False):
            nums.append(tokens[j])
            j += 1
        return j

    j = read_numbers(j)
    while j < len(tokens) and _kw(tokens[j]) == 'or':
        j += 1
        pair = []
        for _ in range(2):
            if j >= len(tokens) or tokens[j].kind != 'lp':
                raise _RecordError('"or" must be followed by two selections')
            e = _group(tokens, j, text)
            pair.append((tokens[j].start, tokens[e - 1].end))
            j = e
        or_pairs.append(tuple(pair))
        if not nums:
            j = read_numbers(j)
    # trailing fields on the same line, or known field keywords after it
    last_end = tokens[j - 1].end      # the last token consumed so far
    while j < len(tokens):
        t = tokens[j]
        if t.kind == 'word' and (_kw(t) in STATEMENT_WORDS) and t.value.lower() not in TRAILING_FIELDS:
            break
        same_line = '\n' not in text[last_end:t.start]
        if not same_line and not (t.kind == 'word' and t.value.lower() in TRAILING_FIELDS):
            break
        if t.kind == 'lp':
            break
        if t.kind == 'rp':
            raise _RecordError(f'unbalanced parentheses (line {_line_of(text, t.start)})')
        extras_tokens.append(t)
        last_end = t.end
        j += 1
        # a field keyword takes its value with it
        if t.value.lower() in TRAILING_FIELDS and j < len(tokens) and tokens[j].kind == 'word':
            extras_tokens.append(tokens[j])
            last_end = tokens[j].end
            j += 1
    end = last_end
    # include a comment that ends the last line (e.g. "!ENDURANCE 100")
    m = re.compile(r'[ \t]*(?:![^\n]*)?').match(text, end)
    if m:
        end = m.end()
    return dict(start=start_tok.start, end=end, sels=sels, nums=nums,
                or_pairs=or_pairs, extras=extras_tokens), j


def _selection_ref(raw, rs, a, b):
    text = raw[a - rs:b - rs]
    ref = SelectionRef(text=text, start=a - rs, end=b - rs)
    try:
        ref.ast = xs.parse_selection(text)
    except xs.SelectionSyntaxError as exc:
        ref.error = str(exc)
    return ref


def _build_record(text, f, class_name):
    rs = f['start']
    raw = text[rs:f['end']]
    sels = [_selection_ref(raw, rs, a, b) for a, b in f['sels']]
    nums = []
    for t in f['nums']:
        nums.append(NumberRef(_to_float(t.value), t.value, t.start - rs, t.end - rs))
    or_pairs = [(_selection_ref(raw, rs, *p[0]), _selection_ref(raw, rs, *p[1]))
                for p in f['or_pairs']]
    rec = RawRecord(raw=raw, start=rs, end=f['end'], line=_line_of(text, rs),
                    selections=sels, numbers=nums, or_pairs=or_pairs,
                    extras=' '.join(t.value for t in f['extras']),
                    class_name=class_name)
    bad = [s for s in sels + [x for p in or_pairs for x in p] if not s.ok]
    if bad:
        rec.warnings.append('selection not understood: ' + bad[0].error)
    if or_pairs and len(sels) != 2:
        rec.parse_status = 'error'
        rec.parse_error = '"or" clauses on a record that is not a two-selection distance restraint'
    if rec.kind == 'distance' and len(nums) > 3:
        rec.warnings.append(f'{len(nums) - 3} extra number(s) after d, d-, d+ '
                            'kept as written')
    if f['extras']:
        words = [t.value.lower() for t in f['extras'] if not _is_number(t)]
        unknown = [w for w in words if w not in TRAILING_FIELDS]
        if unknown:
            rec.warnings.append('unrecognised trailing text kept as written: '
                                + ' '.join(unknown[:4]))
    return rec


def _error_record(text, start, end, message, class_name):
    raw = text[start:end]
    return RawRecord(raw=raw, start=start, end=end, line=_line_of(text, start),
                     selections=[], numbers=[], or_pairs=[],
                     class_name=class_name, parse_status='error',
                     parse_error=message)


def _disabled_blocks(text):
    """Spans of consecutive ``!HRS-DISABLED`` lines (written by our exporter)."""
    spans = []
    for m in re.finditer(r'(?m)^(?:[ \t]*!HRS-DISABLED [^\n]*(?:\n|$))+', text):
        spans.append((m.start(), m.end()))
    return spans


def parse_text(text, path='<memory>'):
    sha = hashlib.sha256(text.encode('utf-8', errors='replace')).hexdigest()
    tokens = tokenize(text)
    records, issues, segments = [], [], []
    averaging = {}
    pos = 0          # file offset up to which segments are emitted
    class_name = ''
    k = 0
    spans = []       # (start, end, record) in file order

    while k < len(tokens):
        t = tokens[k]
        kw = _kw(t)
        if kw == 'assi':
            try:
                f, nk = _parse_record(tokens, k, text)
                rec = _build_record(text, f, class_name)
            except _RecordError as exc:
                # the bad record runs to the next line that starts a statement
                nk = k + 1
                while nk < len(tokens) and not (tokens[nk].line_start and _kw(tokens[nk]) in STATEMENT_WORDS):
                    nk += 1
                end = tokens[nk].start if nk < len(tokens) else len(text)
                end = len(text[:end].rstrip())
                rec = _error_record(text, t.start, end, str(exc), class_name)
                issues.append(f'line {rec.line}: {exc}')
            spans.append((rec.start, rec.end, rec))
            k = nk
            continue
        if kw == 'clas' and k + 1 < len(tokens):
            class_name = tokens[k + 1].value
            k += 2
            continue
        if kw == 'aver' and k + 2 < len(tokens):
            averaging[tokens[k + 1].value] = tokens[k + 2].value.lower()
            k += 3
            continue
        if kw in STATEMENT_WORDS:
            k += 1
            continue
        # anything else at the top level is kept as text, but reported
        if t.kind == 'word' and (_is_number(t) or t.value in ('=',)):
            k += 1
            continue
        issues.append(f'line {_line_of(text, t.start)}: text outside any '
                      f'restraint kept as written: "{t.value[:30]}"')
        # skip to the end of this line
        k += 1
        while k < len(tokens) and not tokens[k].line_start:
            k += 1

    # restraints commented out by our own exporter come back disabled
    for a, b in _disabled_blocks(text):
        body = re.sub(r'(?m)^[ \t]*!HRS-DISABLED ', '', text[a:b])
        sub = parse_text_records_only(body)
        if len(sub) != 1:
            issues.append(f'line {_line_of(text, a)}: a disabled block could '
                          'not be read back as one restraint; kept as a comment')
            continue
        rec = sub[0]
        rec.raw = text[a:b].rstrip('\n')
        rec.start, rec.end = a, a + len(rec.raw)
        rec.line = _line_of(text, a)
        rec.disabled_in_file = True
        rec.enabled_text = body.rstrip('\n')
        spans.append((rec.start, rec.end, rec))

    spans.sort(key=lambda s: s[0])
    for start, end, rec in spans:
        if start < pos:          # overlapping (should not happen)
            continue
        if start > pos:
            segments.append(('text', text[pos:start]))
        records.append(rec)
        segments.append(('record', len(records) - 1))
        pos = end
    if pos < len(text):
        segments.append(('text', text[pos:]))
    table = ParsedTable(path=path, text=text, sha256=sha, segments=segments,
                        records=records, issues=issues, averaging=averaging)
    assert table.reassemble() == text, 'parser lost text'
    return table


def parse_text_records_only(text):
    """Records of *text* without the disabled-block pass (used internally)."""
    tokens = tokenize(text)
    out = []
    k = 0
    while k < len(tokens):
        if _kw(tokens[k]) == 'assi':
            try:
                f, k = _parse_record(tokens, k, text)
                out.append(_build_record(text, f, ''))
            except _RecordError as exc:
                out.append(_error_record(text, tokens[k].start, len(text), str(exc), ''))
                k += 1
        else:
            k += 1
    return out


def parse_file(path):
    with open(path, 'rb') as fh:
        raw = fh.read()
    note = ''
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = raw.decode('latin-1')
        note = 'not UTF-8; read as Latin-1'
    table = parse_text(text, path=path)
    table.sha256 = hashlib.sha256(raw).hexdigest()
    table.encoding_note = note
    return table


def parse_assignment(text):
    """Parse one assignment typed by the user; returns a RawRecord or raises."""
    recs = parse_text_records_only(text)
    if len(recs) != 1:
        raise ValueError('enter exactly one assign statement'
                         if recs else 'no "assign" statement found')
    rec = recs[0]
    rest = text[:rec.start] + text[rec.end:]
    if tokenize(rest):
        raise ValueError('text outside the assign statement: '
                         + ' '.join(t.value for t in tokenize(rest))[:40])
    if rec.parse_status != 'ok':
        raise ValueError(rec.parse_error)
    for s in rec.selections + [x for p in rec.or_pairs for x in p]:
        if not s.ok:
            raise ValueError(f'selection {s.text}: {s.error}')
    return rec


def comment_out(text, prefix=DISABLED_PREFIX):
    """Every line of *text* as a ``!`` comment - inert for Xplor and HANA."""
    return '\n'.join(prefix + ln for ln in text.splitlines())
