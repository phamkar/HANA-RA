"""Read a PDB model into flat arrays the restraint evaluator can index.

Only coordinates are read; nothing here ever writes back to the source file,
so analysing or editing restraints can never alter the calculated structure.

Chain identity
--------------
Xplor-NIH selects atoms by *segid*.  HANA's Xplor output carries the chain in
both the chain-ID column (22) and the segid columns (73-76); other programs
fill only one of them.  Each atom therefore gets

    chain  - column 22, falling back to the segid when blank
    segid  - columns 73-76, falling back to the chain ID when blank

and a restraint's ``segid X`` is matched against ``segid`` first and, only if
no atom carries that segid at all, against ``chain`` (reported as a mapping).

Multi-model files (an NMR ensemble) are accepted, but only the first MODEL is
read; :attr:`Structure.n_models` says how many there were so the GUI can warn.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Structure:
    path: str
    name: np.ndarray        # atom names, upper case, stripped (str objects)
    resname: np.ndarray
    resid: np.ndarray       # int residue numbers
    icode: np.ndarray
    chain: np.ndarray
    segid: np.ndarray
    element: np.ndarray
    serial: np.ndarray
    xyz: np.ndarray         # (n, 3) float
    n_models: int = 1
    sha256: str = ''
    warnings: list = field(default_factory=list)

    def __len__(self):
        return len(self.name)

    @property
    def chains(self):
        return sorted(set(self.chain.tolist()))

    @property
    def segids(self):
        return sorted(set(self.segid.tolist()))

    def chain_residues(self, chain):
        mask = self.chain == chain
        return sorted(set(self.resid[mask].tolist()))

    def is_hydrogen(self):
        el = np.char.upper(self.element.astype(str))
        nm = self.name.astype(str)
        by_name = np.char.startswith(nm, 'H') | (
            np.char.startswith(nm, 'D') & (el == ''))
        return np.where(el != '', np.isin(el, ['H', 'D']), by_name)

    def heavy_mask(self):
        return ~self.is_hydrogen()

    def atom_label(self, index):
        i = int(index)
        return f'{self.chain[i]}:{self.resname[i]}{self.resid[i]}{self.icode[i]}:{self.name[i]}'

    def pymol_selector(self, index, obj='hana_model'):
        """An unambiguous PyMOL macro selector for atom *index*."""
        i = int(index)
        chain = self.chain_column[i]
        seg = self.segid_column[i]
        return f'/{obj}/{seg}/{chain}/{self.resid[i]}{self.icode[i]}/{self.name[i]}'

    # raw columns (possibly blank), kept for building PyMOL selectors
    chain_column: np.ndarray = None
    segid_column: np.ndarray = None


def _float(text):
    return float(text)


def read_pdb(path, model=1):
    """Parse ATOM/HETATM records of MODEL *model* (1-based) of a PDB file."""
    with open(path, 'rb') as fh:
        raw = fh.read()
    sha = hashlib.sha256(raw).hexdigest()
    text = raw.decode('utf-8', errors='replace')
    return parse_pdb_text(text, path=path, model=model, sha256=sha)


def parse_pdb_text(text, path='<memory>', model=1, sha256=''):
    names, resnames, resids, icodes = [], [], [], []
    chains, segids, elements, serials, coords = [], [], [], [], []
    chain_col, segid_col = [], []
    warnings = []
    n_models = 0
    current_model = 0
    in_wanted = True
    seen_keys = {}
    skipped_alt = 0
    bad_lines = 0
    for line in text.splitlines():
        rec = line[:6]
        if rec.startswith('MODEL'):
            n_models += 1
            current_model = n_models
            in_wanted = current_model == model
            continue
        if rec.startswith('ENDMDL'):
            in_wanted = False if n_models else in_wanted
            continue
        if not (rec == 'ATOM  ' or rec == 'HETATM'):
            continue
        if n_models and not in_wanted:
            continue
        if len(line) < 54:
            bad_lines += 1
            continue
        try:
            alt = line[16:17].strip()
            name = line[12:16].strip().upper()
            resname = line[17:20].strip().upper()
            ch_raw = line[21:22].strip()
            resid = int(line[22:26])
            icode = line[26:27].strip()
            x, y, z = _float(line[30:38]), _float(line[38:46]), _float(line[46:54])
            seg_raw = line[72:76].strip() if len(line) >= 73 else ''
            element = line[76:78].strip().upper() if len(line) >= 78 else ''
            serial_text = line[6:11].strip()
            serial = int(serial_text) if serial_text.isdigit() else len(names) + 1
        except ValueError:
            bad_lines += 1
            continue
        if not np.all(np.isfinite([x, y, z])):
            bad_lines += 1
            continue
        chain = ch_raw or seg_raw or '_'
        segid = seg_raw or ch_raw or '_'
        key = (chain, resid, icode, name)
        if alt not in ('', 'A', '1'):
            skipped_alt += 1
            continue
        if key in seen_keys:
            # keep the first (blank or 'A') alternate location
            continue
        seen_keys[key] = len(names)
        names.append(name)
        resnames.append(resname)
        resids.append(resid)
        icodes.append(icode)
        chains.append(chain)
        segids.append(segid)
        chain_col.append(ch_raw)
        segid_col.append(seg_raw)
        elements.append(element)
        serials.append(serial)
        coords.append((x, y, z))
    if n_models > 1:
        warnings.append(f'{os.path.basename(path)} holds {n_models} models; '
                        f'model {model} is analysed.')
    if skipped_alt:
        warnings.append(f'{skipped_alt} alternate-location atoms ignored '
                        '(only blank/A kept).')
    if bad_lines:
        warnings.append(f'{bad_lines} malformed coordinate lines skipped.')
    obj = lambda seq: np.array(seq, dtype=object)
    st = Structure(
        path=path, name=obj(names), resname=obj(resnames),
        resid=np.array(resids, dtype=int), icode=obj(icodes),
        chain=obj(chains), segid=obj(segids), element=obj(elements),
        serial=np.array(serials, dtype=int),
        xyz=np.array(coords, dtype=float).reshape(-1, 3),
        n_models=max(1, n_models), sha256=sha256, warnings=warnings)
    st.chain_column = obj(chain_col)
    st.segid_column = obj(segid_col)
    return st


def count_models(path):
    n = 0
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if line.startswith('MODEL'):
                    n += 1
    except OSError:
        return 0
    return max(n, 1)


def chain_summary(path, max_lines=400000):
    """Chains (and residue counts) without loading coordinates; for previews."""
    chains = {}
    n_models = 0
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            for i, line in enumerate(fh):
                if i > max_lines:
                    break
                if line.startswith('MODEL'):
                    n_models += 1
                    if n_models > 1:
                        break
                if line.startswith(('ATOM  ', 'HETATM')) and len(line) >= 26:
                    ch = line[21:22].strip() or line[72:76].strip() or '_'
                    try:
                        chains.setdefault(ch, set()).add(int(line[22:26]))
                    except ValueError:
                        pass
    except OSError:
        return {}
    return {c: len(r) for c, r in sorted(chains.items())}


def transform_pdb_text(text, mobile_chain, rotation_matrix, center, shift,
                       remark_lines=()):
    """Return PDB text with *mobile_chain* rigidly moved; others untouched.

    The coordinates are the only thing rewritten; used solely to build an
    explicitly labelled approximate preview, never to replace a model.
    """
    out = [f'REMARK 250 {r}' for r in remark_lines]
    R = np.asarray(rotation_matrix, dtype=float)
    c = np.asarray(center, dtype=float)
    t = np.asarray(shift, dtype=float)
    for ln in text.splitlines():
        if ln.startswith(('ATOM  ', 'HETATM')) and len(ln) >= 54:
            chain = ln[21:22].strip() or ln[72:76].strip() or '_'
            if chain == mobile_chain:
                try:
                    p = np.array([float(ln[k:k + 8]) for k in (30, 38, 46)])
                    q = R @ (p - c) + c + t
                    if np.all(np.abs(q) < 9999):
                        ln = ln[:30] + ''.join(f'{v:8.3f}' for v in q) + ln[54:]
                except ValueError:
                    pass
        out.append(ln)
    return '\n'.join(out) + '\n'


def first_model_text(text):
    """The first MODEL of a PDB text (headers kept); text unchanged otherwise."""
    lines = text.splitlines()
    if not any(l.startswith('MODEL') for l in lines):
        return text
    out, inside, used = [], False, False
    for ln in lines:
        if ln.startswith('MODEL'):
            if used:
                break
            inside = used = True
            continue
        if ln.startswith('ENDMDL'):
            break
        if inside or not used:
            if not ln.startswith('END'):
                out.append(ln)
    return '\n'.join(out) + '\nEND\n'
