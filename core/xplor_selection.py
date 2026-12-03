"""The Xplor-NIH atom-selection language: parse it, and evaluate it on a PDB.

Parsing is total: every selection text yields an AST.  Constructs that can be
*read* but not *evaluated* here (``around``, ``byresidue``, ``attribute``,
``point``, ``id``, ``store``/``recall`` ...) become :class:`Unsupported`
nodes, so a restraint that uses them is kept verbatim and reported as
"unsupported for geometric analysis" instead of being dropped or simplified.

Grammar (precedence NOT > AND > OR, as in Xplor)::

    expr    := term ('or' term)*
    term    := factor ('and' factor)*
    factor  := 'not' factor | '(' expr ')' postfix* | primary postfix*
    primary := segid V | resid V | resname V | name V | atom S R N
             | all | known | none | hydrogen | chemical V | ...

Xplor keywords may be abbreviated to their first four letters (``segi``,
``resi``, ``resn``); matching here follows that rule.  Values may be quoted
(``segid "   A"``); ranges use ``:`` (``resid 5:10``, ``name HA:HB``).

Wildcards follow Xplor: ``*`` any string, ``%`` one character, ``#`` any
digits, ``+`` one digit.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

# ---------------------------------------------------------------------------
# AST
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    pass


@dataclass(frozen=True)
class And(Node):
    items: tuple


@dataclass(frozen=True)
class Or(Node):
    items: tuple


@dataclass(frozen=True)
class Not(Node):
    item: Node


@dataclass(frozen=True)
class Prop(Node):
    """``segid|resid|resname|name|chemical <value>[:<value2>]``."""
    key: str
    value: str
    value2: str | None = None


@dataclass(frozen=True)
class AtomTriple(Node):
    """``atom <segid> <resid> <name>``."""
    segid: str
    resid: str
    name: str


@dataclass(frozen=True)
class All(Node):
    pass


@dataclass(frozen=True)
class NoneSel(Node):
    pass


@dataclass(frozen=True)
class Hydrogen(Node):
    pass


@dataclass(frozen=True)
class Unsupported(Node):
    keyword: str
    text: str


class SelectionSyntaxError(ValueError):
    pass


# Keywords, keyed by their first four letters (Xplor's abbreviation rule).
_PROP = {'segi': 'segid', 'resi': 'resid', 'resn': 'resname', 'name': 'name',
         'chem': 'chemical', 'chai': 'chain'}
_UNSUPPORTED_PRIMARY = {'id', 'bynu', 'attr', 'poin', 'stor', 'reca', 'prev',
                        'tag', 'segm', 'fbet', 'grou', 'bygr', 'byre', 'bond',
                        'byhy', 'init', 'char', 'mass', 'nucl', 'clas',
                        'store1', 'pseu'}
_UNSUPPORTED_POSTFIX = {'arou', 'saro', 'subs'}
_PREFIX_UNSUPPORTED = {'byre', 'bygr', 'bond', 'byhy', 'bynu'}


def _kw(word):
    return word.lower()[:4]


_TOKEN = re.compile(r'''\s*(?:
      (?P<lp>\()
    | (?P<rp>\))
    | (?P<str>"[^"]*"|'[^']*')
    | (?P<colon>:)
    | (?P<word>[^\s()":']+)
    )''', re.X)


def _strip_comments(text):
    text = re.sub(r'\{[^{}]*\}', ' ', text)
    return re.sub(r'!.*', ' ', text)


def tokenize(text):
    text = _strip_comments(text)
    pos, out = 0, []
    while pos < len(text):
        if text[pos:].strip() == '':
            break
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise SelectionSyntaxError(f'cannot read selection near "{text[pos:pos+15]}"')
        pos = m.end()
        kind = m.lastgroup
        val = m.group(kind)
        if kind == 'str':
            val = val[1:-1]
        out.append((kind, val))
    return out


class _Parser:
    def __init__(self, tokens, text):
        self.t = tokens
        self.i = 0
        self.text = text

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def at_word(self, *kws):
        kind, val = self.peek()
        return kind == 'word' and _kw(val) in kws

    def value(self):
        kind, val = self.take()
        if kind not in ('word', 'str'):
            raise SelectionSyntaxError('expected a value')
        return val

    def parse(self):
        node = self.expr()
        if self.i != len(self.t):
            raise SelectionSyntaxError(
                f'unexpected "{self.peek()[1]}" in selection')
        return node

    def expr(self):
        items = [self.term()]
        while self.at_word('or'):
            self.take()
            items.append(self.term())
        return items[0] if len(items) == 1 else Or(tuple(items))

    def term(self):
        items = [self.factor()]
        while self.at_word('and'):
            self.take()
            items.append(self.factor())
        return items[0] if len(items) == 1 else And(tuple(items))

    def factor(self):
        kind, val = self.peek()
        if kind is None:
            raise SelectionSyntaxError('selection ends too early')
        if kind == 'word' and _kw(val) == 'not':
            self.take()
            return Not(self.factor())
        if kind == 'lp':
            self.take()
            node = self.expr()
            if self.peek()[0] != 'rp':
                raise SelectionSyntaxError('unbalanced parentheses in selection')
            self.take()
            return self.postfix(node)
        return self.postfix(self.primary())

    def postfix(self, node):
        while self.at_word(*_UNSUPPORTED_POSTFIX):
            kw = self.take()[1]
            # around <cutoff>
            if self.peek()[0] == 'word':
                self.take()
            node = Unsupported(kw.lower(), self.text)
        return node

    def primary(self):
        kind, val = self.take()
        if kind != 'word':
            raise SelectionSyntaxError(f'unexpected "{val}" in selection')
        k = _kw(val)
        if k in _PROP:
            v1 = self.value()
            v2 = None
            if self.peek()[0] == 'colon':
                self.take()
                v2 = self.value()
            elif ':' in v1 and k != 'name':
                v1, v2 = v1.split(':', 1)
            return Prop(_PROP[k], v1.strip(), v2.strip() if v2 is not None else None)
        if k == 'atom':
            return AtomTriple(self.value().strip(), self.value().strip(),
                              self.value().strip())
        if k in ('all', 'know'):
            return All()
        if k == 'none':
            return NoneSel()
        if k == 'hydr':
            return Hydrogen()
        if k in _PREFIX_UNSUPPORTED:
            # byresidue <factor> etc.
            self.factor()
            return Unsupported(val.lower(), self.text)
        if k in _UNSUPPORTED_PRIMARY or val.lower() in _UNSUPPORTED_PRIMARY:
            # consume a plausible argument list without interpreting it
            while self.peek()[0] in ('word', 'str', 'colon') and not self.at_word('and', 'or'):
                self.take()
            return Unsupported(val.lower(), self.text)
        raise SelectionSyntaxError(f'unknown selection keyword "{val}"')


def parse_selection(text):
    """Parse an Xplor selection (without or with its outer parentheses)."""
    return _Parser(tokenize(text), text).parse()


def unsupported_keywords(node):
    found = []

    def walk(n):
        if isinstance(n, Unsupported):
            found.append(n.keyword)
        elif isinstance(n, (And, Or)):
            for x in n.items:
                walk(x)
        elif isinstance(n, Not):
            walk(n.item)
    walk(node)
    return found


def has_segid(node):
    if isinstance(node, Prop):
        return node.key in ('segid', 'chain')
    if isinstance(node, AtomTriple):
        return True
    if isinstance(node, (And, Or)):
        return any(has_segid(x) for x in node.items)
    if isinstance(node, Not):
        return has_segid(node.item)
    return False


def collect(node, key):
    """Every value given for property *key* anywhere in the selection."""
    out = []
    if isinstance(node, Prop) and node.key == key:
        out.append(node.value if node.value2 is None else f'{node.value}:{node.value2}')
    elif isinstance(node, AtomTriple):
        out.append({'segid': node.segid, 'resid': node.resid,
                    'name': node.name}.get(key))
    elif isinstance(node, (And, Or)):
        for x in node.items:
            out.extend(collect(x, key))
    elif isinstance(node, Not):
        pass
    return [v for v in out if v is not None]


def simple_atom(node):
    """(segid|None, resid, name) when the selection is a plain conjunction."""
    if isinstance(node, AtomTriple):
        return node.segid, node.resid, node.name
    items = node.items if isinstance(node, And) else (node,)
    seg = res = nm = None
    for it in items:
        if not isinstance(it, Prop) or it.value2 is not None:
            return None
        if it.key in ('segid', 'chain'):
            if seg is not None:
                return None
            seg = it.value
        elif it.key == 'resid':
            if res is not None:
                return None
            res = it.value
        elif it.key == 'name':
            if nm is not None:
                return None
            nm = it.value
        elif it.key == 'resname':
            continue
        else:
            return None
    if res is None or nm is None:
        return None
    return seg, res, nm


def format_selection(segid, resid, name):
    """The canonical text HANA itself writes for a single-atom selection."""
    parts = []
    if segid:
        parts.append(f'segid {segid}')
    parts.append(f'resid {resid}')
    parts.append(f'name {name}')
    return '(' + ' and '.join(parts) + ')'


# ---------------------------------------------------------------------------
# wildcards
# ---------------------------------------------------------------------------

_WILD = re.compile(r'[*%#+]')


def is_wild(value):
    return bool(_WILD.search(value))


def wildcard_regex(pattern):
    out = []
    for ch in pattern.upper():
        if ch == '*':
            out.append('.*')
        elif ch == '%':
            out.append('.')
        elif ch == '#':
            out.append(r'\d*')
        elif ch == '+':
            out.append(r'\d')
        else:
            out.append(re.escape(ch))
    return re.compile('^' + ''.join(out) + '$')


# ---------------------------------------------------------------------------
# naming aliases
# ---------------------------------------------------------------------------
# When a name selects nothing, these alternatives are tried, and the restraint
# is flagged with the alias used, so a naming guess is never silent.

PSEUDO = {  # CYANA / DYANA pseudo-atoms -> Xplor wildcards
    'QA': 'HA*', 'QB': 'HB*', 'QG': 'HG*', 'QD': 'HD*', 'QE': 'HE*',
    'QZ': 'HZ*', 'QG1': 'HG1*', 'QG2': 'HG2*', 'QD1': 'HD1*', 'QD2': 'HD2*',
    'QE2': 'HE2*', 'QH1': 'HH1*', 'QH2': 'HH2*', 'QQG': 'HG*', 'QQD': 'HD*',
    'QR': 'H[DEZ]*', 'MB': 'HB*', 'MG': 'HG*', 'MG1': 'HG1*', 'MG2': 'HG2*',
    'MD1': 'HD1*', 'MD2': 'HD2*', 'ME': 'HE*', 'QQH': 'HH*',
}

METHYLENE_MODES = ('ambiguous', 'iupac', 'hana', 'strict')
METHYLENE_LABELS = {
    'ambiguous': 'Treat the two methylene protons as one ambiguous group '
                 '(conservative)',
    'iupac': 'BMRB correspondence: Xplor H?1 = IUPAC H?3, H?2 = H?2',
    'hana': 'HANA_Xplor.fix_xplor_line convention: shift by one '
            '(IUPAC 2/3 = Xplor 1/2)',
    'strict': 'No aliasing - unmatched names stay unresolved',
}

_METHYLENE = re.compile(r'^(H[A-Z]\d?)([123])(\*?)$')


def name_aliases(pattern, methylene_mode='ambiguous', first_residue=False):
    """Alternative name patterns for *pattern*, with a note for each."""
    p = pattern.upper()
    alts = []
    if p == 'HN':
        alts.append(('H', 'HN->H'))
        if first_residue:
            alts.append(('HT*', 'N-terminal HN->HT*'))
            alts.append(('H#', 'N-terminal HN->H1/H2/H3'))
    elif p == 'H':
        alts.append(('HN', 'H->HN'))
    base = p.rstrip('*#')
    if base in PSEUDO:
        alts.append((PSEUDO[base], f'pseudo-atom {p}->{PSEUDO[base]}'))
    m = _METHYLENE.match(p)
    if m and methylene_mode != 'strict':
        stem, num, star = m.groups()
        num = int(num)
        if methylene_mode == 'ambiguous':
            alts.append((f'{stem}#', f'{p}->{stem}# (methylene pair, '
                                     'stereo-ambiguous)'))
        elif methylene_mode == 'iupac':
            mapped = {1: 3, 3: 1, 2: 2}[num]
            alts.append((f'{stem}{mapped}{star}', f'{p}->{stem}{mapped} (BMRB)'))
        elif methylene_mode == 'hana':
            # Xplor n -> IUPAC n+1, the inverse of fix_xplor_line's n -> n-1
            if num < 3:
                alts.append((f'{stem}{num + 1}{star}', f'{p}->{stem}{num + 1} (HANA shift)'))
    return alts


# ---------------------------------------------------------------------------
# evaluation
# ---------------------------------------------------------------------------

class AtomIndex:
    """Fast lookups over a :class:`~.structure_loader.Structure`."""

    def __init__(self, structure):
        self.st = structure
        n = len(structure)
        self.n = n
        self.names = structure.name.astype(str)
        self.uniq_names, self.name_code = np.unique(self.names, return_inverse=True)
        self.resnames = structure.resname.astype(str)
        self.uniq_resn, self.resn_code = np.unique(self.resnames, return_inverse=True)
        self.segids = structure.segid.astype(str)
        self.chains = structure.chain.astype(str)
        self.resid = structure.resid
        self.resid_str = np.array([f'{r}{c}' for r, c in zip(structure.resid, structure.icode)],
                                  dtype=object).astype(str) if n else np.array([], dtype=str)
        self.known_segids = set(self.segids.tolist())
        self.known_chains = set(self.chains.tolist())
        self.first_resid = {}
        for ch in self.known_chains:
            m = self.chains == ch
            self.first_resid[ch] = int(self.resid[m].min()) if m.any() else None
        self._name_cache = {}

    def name_mask(self, pattern):
        key = pattern.upper()
        hit = self._name_cache.get(key)
        if hit is None:
            if is_wild(key) or '[' in key:
                rx = wildcard_regex(key) if '[' not in key else re.compile('^' + key.replace('*', '.*') + '$')
                codes = [i for i, nm in enumerate(self.uniq_names) if rx.match(nm)]
            else:
                codes = [i for i, nm in enumerate(self.uniq_names) if nm == key]
            hit = np.isin(self.name_code, codes)
            self._name_cache[key] = hit
        return hit

    def segid_mask(self, value, value2=None, notes=None, segid_map=None):
        v = value.strip().upper()
        if segid_map and v in segid_map:
            mapped = segid_map[v]
            if notes is not None:
                notes.add(f'segid {v} mapped to chain {mapped}')
            return self.chains == mapped
        if value2 is not None:
            lo, hi = v, value2.strip().upper()
            return (self.segids >= lo) & (self.segids <= hi)
        if is_wild(v):
            rx = wildcard_regex(v)
            return np.array([bool(rx.match(s)) for s in self.segids], dtype=bool)
        if v in self.known_segids:
            return self.segids == v
        if v in self.known_chains:
            if notes is not None:
                notes.add(f'segid {v} matched by PDB chain ID')
            return self.chains == v
        return np.zeros(self.n, dtype=bool)

    def resid_mask(self, value, value2=None):
        v = value.strip().upper()
        if value2 is not None:
            try:
                lo, hi = int(v), int(value2)
            except ValueError:
                return np.zeros(self.n, dtype=bool)
            return (self.resid >= lo) & (self.resid <= hi)
        if is_wild(v):
            rx = wildcard_regex(v)
            return np.array([bool(rx.match(s)) for s in self.resid_str], dtype=bool)
        try:
            iv = int(v)
            return self.resid == iv
        except ValueError:
            return self.resid_str == v

    def resname_mask(self, value, value2=None):
        v = value.strip().upper()
        if is_wild(v):
            rx = wildcard_regex(v)
            codes = [i for i, nm in enumerate(self.uniq_resn) if rx.match(nm)]
        else:
            codes = [i for i, nm in enumerate(self.uniq_resn) if nm == v]
        return np.isin(self.resn_code, codes)


class SelectionEvaluator:
    """Evaluate selection ASTs to atom-index arrays, with naming fallbacks."""

    def __init__(self, index: AtomIndex, methylene_mode='ambiguous',
                 segid_map=None):
        self.ix = index
        self.methylene_mode = methylene_mode
        self.segid_map = dict(segid_map or {})
        self._cache = {}

    def atoms(self, node, chain_context=None):
        """(indices, notes) for *node*; *chain_context* restricts a segid-less
        selection to one chain (HANA's per-chain copy of a monomer table)."""
        key = (node, chain_context)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        notes = set()
        mask = self._eval(node, notes, allow_alias=False)
        if chain_context is not None:
            mask = mask & (self.ix.chains == chain_context)
        if not mask.any():
            # try naming aliases, one Prop(name) at a time
            alt_mask = self._eval(node, notes, allow_alias=True,
                                  chain_context=chain_context)
            if chain_context is not None:
                alt_mask = alt_mask & (self.ix.chains == chain_context)
            if alt_mask.any():
                mask = alt_mask
            else:
                notes = {n for n in notes if not n.startswith('alias:')}
        idx = np.flatnonzero(mask)
        result = (idx, tuple(sorted(notes)))
        self._cache[key] = result
        return result

    def _eval(self, node, notes, allow_alias, chain_context=None):
        ix = self.ix
        if isinstance(node, And):
            m = np.ones(ix.n, dtype=bool)
            # evaluate non-name props first so alias decisions can see the residue
            names = [x for x in node.items if isinstance(x, Prop) and x.key == 'name']
            others = [x for x in node.items if x not in names]
            for x in others:
                m &= self._eval(x, notes, allow_alias, chain_context)
            for x in names:
                m &= self._name(x, notes, allow_alias, m, chain_context)
            return m
        if isinstance(node, Or):
            m = np.zeros(ix.n, dtype=bool)
            for x in node.items:
                m |= self._eval(x, notes, allow_alias, chain_context)
            return m
        if isinstance(node, Not):
            return ~self._eval(node.item, notes, False, chain_context)
        if isinstance(node, Prop):
            if node.key in ('segid', 'chain'):
                return ix.segid_mask(node.value, node.value2, notes, self.segid_map)
            if node.key == 'resid':
                return ix.resid_mask(node.value, node.value2)
            if node.key == 'resname':
                return ix.resname_mask(node.value, node.value2)
            if node.key == 'name':
                return self._name(node, notes, allow_alias, None, chain_context)
            if node.key == 'chemical':
                return np.zeros(ix.n, dtype=bool)
        if isinstance(node, AtomTriple):
            m = ix.segid_mask(node.segid, None, notes, self.segid_map) & ix.resid_mask(node.resid)
            return m & self._name(Prop('name', node.name), notes, allow_alias, m, chain_context)
        if isinstance(node, All):
            return np.ones(ix.n, dtype=bool)
        if isinstance(node, NoneSel):
            return np.zeros(ix.n, dtype=bool)
        if isinstance(node, Hydrogen):
            return ix.name_mask('H*')
        if isinstance(node, Unsupported):
            raise UnsupportedSelection(node.keyword)
        raise UnsupportedSelection(type(node).__name__)

    def _name(self, prop, notes, allow_alias, context_mask, chain_context):
        ix = self.ix
        if prop.value2 is not None:
            lo, hi = prop.value.upper(), prop.value2.upper()
            return (ix.names >= lo) & (ix.names <= hi)
        base = ix.name_mask(prop.value)
        if not allow_alias:
            return base
        ctx = context_mask if context_mask is not None else np.ones(ix.n, dtype=bool)
        if chain_context is not None:
            ctx = ctx & (ix.chains == chain_context)
        if (base & ctx).any():
            return base
        # first residue of the chain gets the N-terminal amide alternatives
        first = False
        sel = np.flatnonzero(ctx)
        if len(sel):
            ch = ix.chains[sel[0]]
            first = ix.first_resid.get(ch) == int(ix.resid[sel[0]])
        for alt, note in name_aliases(prop.value, self.methylene_mode, first):
            m = ix.name_mask(alt)
            if (m & ctx).any():
                notes.add('alias: ' + note)
                return m
        return base


class UnsupportedSelection(Exception):
    pass
