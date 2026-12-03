"""Drive a PyMOL window from HANA Restraint Studio.

Approach
--------
PyMOL runs as its **own process** (the PyMOL the user already has: PyMOL.app,
``pymol`` on PATH, HANA's ``~/.hana/pymol-venv``, or POKY's copy), started
with :mod:`pymol_server` - an XML-RPC server on 127.0.0.1 protected by a
random token.  The studio sends batches of ordinary PyMOL commands.

Why not embed PyMOL in the Qt window?  PyMOL's Qt widget is internal API, is
tied to the Qt binding PyMOL itself was built with (PyMOL.app ships PyQt5;
the studio uses PySide6), and two Qt bindings in one process is not a
supported configuration.  A separate, synchronised PyMOL window is the robust
choice and keeps PyMOL's own GUI, menus and command line fully usable.

Nothing here imports Qt; :class:`PymolClient` calls block, so the GUI runs
them on a worker thread (gui/pymol_worker.py).
"""
from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import time
import xmlrpc.client

from ..startup.platform_support import background_popen_kwargs

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_SCRIPT = os.path.join(HERE, 'pymol_server.py')

MODEL = 'hana_model'
PREVIEW = 'PREVIEW_rigid_body_APPROX'
CATEGORIES = ('satisfied', 'violated', 'disabled', 'added', 'selected')
OBJ = {c: f'rs_{c}' for c in CATEGORIES}
COLOURS = {
    'hrs_chainA': [0.62, 0.79, 0.95],     # pastel blue
    'hrs_chainB': [0.98, 0.72, 0.56],     # pastel coral: contrasts with A
    'hrs_other': [0.80, 0.80, 0.80],
    'hrs_satisfied': [0.15, 0.68, 0.30],  # green
    'hrs_violated': [0.86, 0.15, 0.15],   # red
    'hrs_disabled': [0.55, 0.55, 0.55],   # gray
    'hrs_added': [0.00, 0.80, 0.85],      # cyan
    'hrs_selected': [1.00, 0.90, 0.00],   # yellow
    'hrs_previewA': [0.82, 0.88, 0.95],
    'hrs_previewB': [0.70, 0.55, 0.85],   # violet: the preview is visibly different
}
DISPLAY_MODES = ('all', 'interfacial', 'violated', 'selected', 'none')

class PymolUnavailable(RuntimeError):
    pass


def find_pymol():
    """(command list, description) for a PyMOL that can be started, or None.

    When HANA opened the studio it has already verified a PyMOL and passes its
    command in ``HRS_PYMOL_COMMAND``; that one is used, so the studio never
    starts a different PyMOL from the one HANA checked.  Otherwise the same
    candidate list HANA uses (startup/pymol_detector.candidates) is searched,
    without probing.
    """
    import json
    raw = os.environ.get('HRS_PYMOL_COMMAND')
    if raw:
        try:
            cmd = [str(c) for c in json.loads(raw)]
            if cmd and os.path.exists(cmd[0]):
                return cmd, 'checked by HANA (' + ' '.join(cmd) + ')'
        except ValueError:
            pass
    from ..startup import pymol_detector
    found = pymol_detector.candidates(pythons=[sys.executable])
    if found:
        return found[0].command, found[0].where
    return None


class _Transport(xmlrpc.client.Transport):
    def __init__(self, timeout):
        super().__init__()
        self.timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self.timeout
        return conn


class PymolClient:
    """Start, talk to and stop one PyMOL process."""

    def __init__(self, command=None, headless=False, timeout=30.0):
        found = None if command else find_pymol()
        self.command = command or (found[0] if found else None)
        self.where = (found[1] if found else ' '.join(command or []))
        self.headless = headless
        self.timeout = timeout
        self.process = None
        self.proxy = None
        self.token = secrets.token_hex(16)
        self._tmp = tempfile.mkdtemp(prefix='hrs_pymol_')
        self.log_path = os.path.join(self._tmp, 'pymol.log')

    @property
    def available(self):
        return bool(self.command)

    def start(self, wait=120.0):
        if not self.command:
            raise PymolUnavailable(
                'PyMOL was not found (not on $PATH, not as PyMOL.app, not in '
                '~/.hana/pymol-venv, no POKY copy). HANA can install '
                'pymol-open-source from its PyMOL button; or set HANA_PYMOL.')
        port_file = os.path.join(self._tmp, 'port')
        if os.path.exists(port_file):
            os.remove(port_file)
        env = dict(os.environ, HRS_TOKEN=self.token, HRS_PORT_FILE=port_file)
        args = list(self.command) + (['-cqK'] if self.headless else ['-q']) + [SERVER_SCRIPT]
        log = open(self.log_path, 'w', encoding='utf-8')
        try:
            self.process = subprocess.Popen(args, env=env, stdout=log,
                                            stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL,
                                            **background_popen_kwargs(hide_console=False))
        except OSError as exc:
            raise PymolUnavailable(f'could not start PyMOL ({self.where}): {exc}')
        finally:
            log.close()
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise PymolUnavailable('PyMOL exited during start-up:\n' + self.log_tail())
            if os.path.exists(port_file):
                with open(port_file, encoding='utf-8') as fh:
                    port = int(fh.read().strip() or 0)
                if port:
                    self.proxy = xmlrpc.client.ServerProxy(
                        f'http://127.0.0.1:{port}', allow_none=True,
                        transport=_Transport(self.timeout))
                    self.ping()
                    return port
            time.sleep(0.2)
        self.stop()
        raise PymolUnavailable('PyMOL did not start its link within '
                               f'{wait:.0f} s:\n' + self.log_tail())

    def log_tail(self, n=12):
        try:
            with open(self.log_path, encoding='utf-8', errors='replace') as fh:
                return ''.join(fh.readlines()[-n:])
        except OSError:
            return ''

    def alive(self):
        if self.process is None or self.process.poll() is not None or self.proxy is None:
            return False
        try:
            return self.ping() == 'pong'
        except PymolUnavailable:
            return False

    def ping(self):
        try:
            return self.proxy.ping(self.token)
        except (OSError, xmlrpc.client.Error) as exc:
            raise PymolUnavailable(f'PyMOL is not responding ({exc})')

    def run(self, calls):
        """Execute [(name, args, kwargs), ...] in PyMOL; returns the results."""
        if self.proxy is None:
            raise PymolUnavailable('PyMOL is not running')
        payload = [[n, list(a), dict(k)] for n, a, k in calls]
        try:
            return self.proxy.batch(self.token, payload)
        except (OSError, xmlrpc.client.Error) as exc:
            raise PymolUnavailable(f'PyMOL is not responding ({exc})')

    def measurement_count(self, name):
        try:
            return self.proxy.measurement_count(self.token, name)
        except (OSError, xmlrpc.client.Error) as exc:
            raise PymolUnavailable(f'PyMOL is not responding ({exc})')

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
        self.proxy = None


# ---------------------------------------------------------------------------
# scene builders: pure functions returning PyMOL command batches
# ---------------------------------------------------------------------------

def c(name, *args, **kw):
    return (name, args, kw)


def scene_structure(pdb_path, chains):
    """Load the model: cartoon, chain A pastel blue, chain B contrasting."""
    calls = [c('delete', MODEL), c('delete', 'rs_*'), c('delete', 'hrs_*'),
             c('delete', PREVIEW), c('delete', 'monomer_*')]
    for name, rgb in COLOURS.items():
        calls.append(c('set_color', name, rgb))
    calls += [
        c('bg_color', 'white'),
        c('load', pdb_path, MODEL),
        c('hide', 'everything', MODEL),
        c('show', 'cartoon', MODEL),
        c('color', 'hrs_other', MODEL),
        c('set', 'dash_gap', 0.2),
        c('set', 'dash_radius', 0.09),
        c('set', 'label_size', 14),
        c('set', 'label_color', 'black'),
        c('set', 'float_labels', 1),
    ]
    palette = ['hrs_chainA', 'hrs_chainB']
    for k, ch in enumerate(chains):
        col = palette[k] if k < 2 else 'hrs_other'
        sel = f'{MODEL} and chain {ch}' if ch != '_' else f'{MODEL} and chain ""'
        calls.append(c('color', col, sel))
        calls.append(c('select', f'monomer_{ch}', sel, enable=0))
    calls += [c('zoom', MODEL, 3), c('orient', MODEL)]
    return calls


def chain_labels(centres):
    """Pseudo-atom labels 'Chain A' / 'Chain B' at the monomer centres."""
    calls = [c('delete', 'hrs_chain_labels')]
    for ch, pos in centres.items():
        calls.append(c('pseudoatom', 'hrs_chain_labels', pos=list(map(float, pos)),
                       label=f'Chain {ch}'))
    calls.append(c('hide', 'nonbonded', 'hrs_chain_labels'))
    calls.append(c('set', 'label_size', 20, 'hrs_chain_labels'))
    calls.append(c('set', 'label_color', 'grey40', 'hrs_chain_labels'))
    return calls


def scene_restraints(lines):
    """Distance objects, one per category.  *lines*: [(category, sel1, sel2)]."""
    calls = [c('delete', OBJ[k]) for k in CATEGORIES if k != 'selected']
    groups = {}
    for cat, s1, s2 in lines:
        groups.setdefault(cat, []).append((s1, s2))
    for cat, pairs in groups.items():
        name = OBJ[cat]
        for s1, s2 in pairs:
            calls.append(c('distance', name, s1, s2, mode=0, label=0, zoom=0))
        calls += [c('set', 'dash_color', f'hrs_{cat}', name),
                  c('color', f'hrs_{cat}', name),
                  c('hide', 'labels', name)]
        if cat == 'disabled':
            calls.append(c('set', 'dash_gap', 0.6, name))
    return calls


def scene_selection(sel1, sel2, label, zoom=True):
    """Yellow restraint line, highlighted atoms/residues and a text label."""
    obj = OBJ['selected']
    calls = [c('delete', obj), c('delete', 'hrs_sel_label'),
             c('hide', 'sticks', MODEL), c('hide', 'spheres', MODEL),
             c('delete', 'hrs_highlight'), c('delete', 'hrs_atoms')]
    if not sel1:
        return calls
    both = f'({sel1}) or ({sel2})'
    calls += [
        c('select', 'hrs_atoms', both, enable=0),
        c('select', 'hrs_highlight', f'byres ({both})', enable=0),
        c('show', 'sticks', f'hrs_highlight and not hydro or hrs_atoms'),
        c('show', 'spheres', 'hrs_atoms'),
        c('set', 'sphere_scale', 0.3, 'hrs_atoms'),
        c('color', 'hrs_selected', 'hrs_atoms'),
        c('distance', obj, sel1, sel2, mode=0, label=1, zoom=0),
        c('set', 'dash_color', 'hrs_selected', obj),
        c('set', 'dash_radius', 0.12, obj),
        c('set', 'label_color', 'black', obj),
        c('pseudoatom', 'hrs_sel_label', selection=both, label=label),
        c('hide', 'nonbonded', 'hrs_sel_label'),
        c('set', 'label_size', 16, 'hrs_sel_label'),
    ]
    if zoom:
        calls.append(c('center', 'hrs_highlight'))
    return calls


def scene_preview(pdb_text, chains, show=True):
    calls = [c('delete', PREVIEW)]
    if not pdb_text:
        return calls
    calls += [c('read_pdbstr', pdb_text, PREVIEW),
              c('hide', 'everything', PREVIEW),
              c('show', 'cartoon', PREVIEW),
              c('color', 'hrs_previewA', PREVIEW),
              c('set', 'cartoon_transparency', 0.35, PREVIEW)]
    if len(chains) >= 2:
        calls.append(c('color', 'hrs_previewB', f'{PREVIEW} and chain {chains[1]}'))
    if not show:
        calls.append(c('disable', PREVIEW))
    return calls


def recolour_chains(chains):
    calls = []
    palette = ['hrs_chainA', 'hrs_chainB']
    for k, ch in enumerate(chains):
        calls.append(c('color', palette[k] if k < 2 else 'hrs_other',
                       f'{MODEL} and chain {ch} and not hrs_atoms'))
    return calls
