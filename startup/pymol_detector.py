"""Find a PyMOL that HANA Restraint Studio can actually drive.

What the studio needs (visualization/pymol_controller.py): a PyMOL **desktop
program** it can start as a separate process with a Python script
(pymol_server.py), whose Python is 3.x with ``xmlrpc.server``, and which has
a graphical interface.  Being able to ``import pymol`` somewhere is neither
necessary (PyMOL.app's Python is its own) nor sufficient (a pip-installed
pymol without a Qt binding has no window).

So detection does what the studio does: for each candidate command it starts
PyMOL **headless** (``-cq``, no window, exits by itself) with a small probe
script that records PyMOL's version, its Python, whether ``xmlrpc.server``
imports and whether PyMOL's Qt GUI layer imports.  The probe writes to a file,
so it also works for Windows' GUI-only PyMOLWin.exe.

Result statuses:
    ok              usable; ``command`` is what the studio should start
    not_installed   no trace of PyMOL anywhere
    not_located     signs of PyMOL (a configured path, an app bundle, a
                    .pymolrc) but no program HANA can start
    incompatible    found, but Python 2 / no xmlrpc / no GUI
    launch_failed   found, but it crashed or hung when started

Standard library only; used by HANA's window (before the studio's packages
are installed) and by the studio itself.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    from . import platform_support as plat
except ImportError:          # loaded by file path (HANA's window does this)
    import importlib.util as _iu
    _spec = _iu.spec_from_file_location(
        'hana_studio_startup_platform_support',
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'platform_support.py'))
    plat = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(plat)

OK, NOT_INSTALLED, NOT_LOCATED, INCOMPATIBLE, LAUNCH_FAILED = (
    'ok', 'not_installed', 'not_located', 'incompatible', 'launch_failed')
DOWNLOAD_URL = 'https://www.pymol.org/'
ENV_VAR = 'HANA_PYMOL'

PROBE = r'''
import json, os, sys
info = {"python": "%d.%d.%d" % tuple(sys.version_info[:3])}
try:
    from pymol import cmd
    info["pymol"] = str(cmd.get_version()[0])
except Exception as exc:
    info["pymol_error"] = repr(exc)
try:
    import xmlrpc.server
    info["xmlrpc"] = True
except Exception:
    info["xmlrpc"] = False
try:
    import pymol.Qt
    info["gui"] = True
except Exception as exc:
    info["gui"] = False
    info["gui_error"] = repr(exc)
with open(os.environ["HRS_PROBE_OUT"], "w") as fh:
    fh.write(json.dumps(info))
'''


class Candidate(object):
    def __init__(self, command, where, source):
        self.command = list(command)
        self.where = where
        self.source = source

    def __repr__(self):
        return 'Candidate(%r, %r)' % (self.command, self.where)


def _runnable(path):
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def _home(*parts):
    return os.path.join(os.path.expanduser('~'), *parts)


def app_executable(app):
    """The program inside a macOS PyMOL .app bundle, or ''."""
    for name in ('PyMOL', 'MacPyMOL', 'pymol'):
        exe = os.path.join(app, 'Contents', 'MacOS', name)
        if _runnable(exe):
            return exe
    return ''


def normalize(path):
    """A command list for a user-chosen PyMOL path (.app, folder, program,
    or a Python interpreter that has the pymol module), or None."""
    if not path:
        return None
    path = os.path.abspath(os.path.expanduser(path))
    if path.endswith('.app') and os.path.isdir(path):
        exe = app_executable(path)
        return [exe] if exe else None
    if os.path.isdir(path):
        for name in ('PyMOLWin.exe', 'pymol.exe', 'PyMOL.exe', 'pymol',
                     os.path.join('bin', 'pymol'), os.path.join('Scripts', 'pymol.exe')):
            exe = os.path.join(path, name)
            if _runnable(exe):
                return [exe]
        return None
    if not _runnable(path):
        return None
    base = os.path.basename(path).lower()
    if base.startswith('python') and 'pymol' not in base:
        return [path, '-m', 'pymol']
    return [path]


def _mac_apps():
    apps = []
    for pattern in ('/Applications/PyMOL*.app', '/Applications/*/PyMOL*.app',
                    _home('Applications', 'PyMOL*.app')):
        apps.extend(sorted(glob.glob(pattern)))
    try:   # Spotlight finds a PyMOL.app moved anywhere else
        r = subprocess.run(['mdfind', 'kMDItemCFBundleIdentifier == "com.schrodinger.pymol"'],
                           capture_output=True, text=True, timeout=5)
        apps.extend(l.strip() for l in r.stdout.splitlines() if l.strip().endswith('.app'))
    except (OSError, subprocess.TimeoutExpired):
        pass
    return list(dict.fromkeys(apps))


def _conda_roots():
    roots = [os.environ.get('CONDA_PREFIX', '')]
    for base in ('anaconda3', 'miniconda3', 'miniforge3', 'mambaforge', 'micromamba',
                 'opt/anaconda3', 'opt/miniconda3'):
        root = _home(*base.split('/'))
        roots.append(root)
        roots.extend(sorted(glob.glob(os.path.join(root, 'envs', '*'))))
    return [r for r in dict.fromkeys(roots) if r and os.path.isdir(r)]


POKY_GLOBS = (
    '/Applications/poky.app/Contents/Resources/bin/pymol',
    '/Applications/POKY*.app/Contents/Resources/bin/pymol',
    '~/Applications/poky.app/Contents/Resources/bin/pymol',
    '~/POKY*/bin/pymol', '~/poky*/bin/pymol', '/opt/POKY*/bin/pymol',
    '/usr/local/POKY*/bin/pymol', '/usr/software/POKY*/bin/pymol',
)


def candidates(saved='', pythons=(), environ=None, platform=None):
    """Commands that may start PyMOL, best first (no PyMOL is started)."""
    environ = os.environ if environ is None else environ
    platform = platform or sys.platform
    out, seen = [], set()

    def add(command, where, source):
        if not command:
            return
        key = tuple(os.path.realpath(c) if k == 0 else c for k, c in enumerate(command))
        if key in seen:
            return
        seen.add(key)
        out.append(Candidate(command, where, source))

    add(normalize(environ.get(ENV_VAR, '')), f'${ENV_VAR} ({environ.get(ENV_VAR)})', 'configured')
    add(normalize(saved), f'chosen in HANA ({saved})', 'saved')
    for name in ('pymol', 'PyMOL', 'pymol.exe', 'PyMOLWin.exe'):
        exe = shutil.which(name, path=environ.get('PATH'))
        if exe:
            add([exe], exe, 'PATH')
    if platform == 'darwin':
        for app in _mac_apps():
            exe = app_executable(app)
            if exe:
                add([exe], app, 'application')
    if platform.startswith('win'):
        roots = [environ.get('ProgramFiles', r'C:\Program Files'),
                 environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'),
                 environ.get('LOCALAPPDATA', ''), environ.get('USERPROFILE', '')]
        for root in filter(None, roots):
            for pattern in ('PyMOL', os.path.join('Schrodinger', 'PyMOL*'), 'PyMOL*'):
                for d in sorted(glob.glob(os.path.join(root, pattern))):
                    add(normalize(d), d, 'application')
    else:
        for pattern in ('/opt/pymol*/pymol', '/opt/pymol*/bin/pymol', '/usr/local/pymol*/pymol',
                        '/usr/local/pymol*/bin/pymol', '/usr/software/pymol*/bin/pymol',
                        '/snap/bin/pymol', _home('pymol', 'pymol'), _home('pymol', 'bin', 'pymol')):
            for hit in sorted(glob.glob(pattern)):
                if _runnable(hit):
                    add([hit], hit, 'standard location')
    add(normalize(_home('.hana', 'pymol-venv', 'bin', 'pymol')), "HANA's pymol-venv", 'hana')
    for root in _conda_roots():
        for sub in (('bin', 'pymol'), ('Scripts', 'pymol.exe'), ('PyMOLWin.exe',)):
            exe = os.path.join(root, *sub)
            if _runnable(exe):
                add([exe], f'conda ({root})', 'conda')
    for pattern in POKY_GLOBS:
        for hit in sorted(glob.glob(os.path.expanduser(pattern))):
            if _runnable(hit):
                add([hit], f'POKY ({hit})', 'poky')
    import importlib.util
    for py in pythons:
        if not py or not os.path.exists(py):
            continue
        if os.path.realpath(py) == os.path.realpath(sys.executable):
            if importlib.util.find_spec('pymol') is None:
                continue
        add([py, '-m', 'pymol'], f'pymol module of {py}', 'python')
    return out


def evidence(saved='', environ=None, platform=None):
    """Signs that PyMOL is installed even though nothing runnable was found."""
    environ = os.environ if environ is None else environ
    platform = platform or sys.platform
    out = []
    env = environ.get(ENV_VAR, '')
    if env and not normalize(env):
        out.append(f'${ENV_VAR} is set to {env}, which is not a PyMOL program')
    if saved and not normalize(saved):
        out.append(f'the PyMOL chosen earlier ({saved}) is no longer there')
    if platform == 'darwin':
        for app in _mac_apps():
            if not app_executable(app):
                out.append(f'{app} exists but contains no PyMOL program')
    for rc in (_home('.pymolrc'), _home('.pymolrc.py'), _home('pymolrc.pml'), _home('.pymol')):
        if os.path.exists(rc):
            out.append(f'PyMOL settings were found ({rc})')
            break
    return out


# ---------------------------------------------------------------------------
# probing
# ---------------------------------------------------------------------------

def probe(command, timeout=90):
    """Start PyMOL headless with the probe script.  Returns (status, info, detail)."""
    tmp = tempfile.mkdtemp(prefix='hrs_pymol_probe_')
    script = os.path.join(tmp, 'hrs_probe.py')
    out = os.path.join(tmp, 'result.json')
    with open(script, 'w', encoding='utf-8') as fh:
        fh.write(PROBE)
    env = dict(os.environ, HRS_PROBE_OUT=out)
    for k in ('PYTHONPATH', 'PYTHONHOME'):
        env.pop(k, None)
    try:
        r = subprocess.run(list(command) + ['-cq', script], capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL, **plat.background_popen_kwargs())
        text = (r.stdout + r.stderr).strip()
        code = r.returncode
    except subprocess.TimeoutExpired:
        shutil.rmtree(tmp, ignore_errors=True)
        return LAUNCH_FAILED, {}, f'it did not finish starting within {timeout} s'
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        return LAUNCH_FAILED, {}, f'it could not be started ({exc})'
    info = {}
    try:
        with open(out, encoding='utf-8') as fh:
            info = json.load(fh)
    except (OSError, ValueError):
        pass
    shutil.rmtree(tmp, ignore_errors=True)
    tail = ' | '.join(text.splitlines()[-4:])
    if not info:
        if 'No module named pymol' in text or "No module named 'pymol'" in text:
            return INCOMPATIBLE, {}, 'this Python has no pymol module'
        return LAUNCH_FAILED, {}, (f'it exited with code {code} before running the check'
                                   + (f': {tail}' if tail else ''))
    if 'pymol' not in info:
        return INCOMPATIBLE, info, f'PyMOL\'s command module could not be loaded ({info.get("pymol_error", "")})'
    if int(info.get('python', '0').split('.')[0]) < 3 or not info.get('xmlrpc'):
        return INCOMPATIBLE, info, (f'PyMOL {info["pymol"]} runs on Python {info.get("python")}; '
                                    'Restraint Studio needs a PyMOL built on Python 3 '
                                    '(PyMOL 2.0 or later)')
    if not info.get('gui'):
        return INCOMPATIBLE, info, (f'PyMOL {info["pymol"]} here has no graphical interface '
                                    '(no Qt binding) - a pymol Python package rather than the '
                                    'PyMOL desktop program')
    return OK, info, f'PyMOL {info["pymol"]} (Python {info["python"]})'


def _fingerprint(command):
    """Size and time stamp of every file in *command* (the program, and a
    script given to it); None when the program itself is gone."""
    stamps = []
    for k, part in enumerate(command):
        try:
            st = os.stat(part)
        except (OSError, ValueError, TypeError):
            if k == 0:
                return None
            continue
        if os.path.isfile(part):
            stamps.append((st.st_mtime_ns, st.st_size))
    return tuple(stamps)


_CACHE = {}   # tuple(command) -> (fingerprint, (status, info, detail))


def clear_cache():
    _CACHE.clear()


def detect(saved='', pythons=(), environ=None, platform=None, force=False,
           probe_fn=None, candidate_fn=None, evidence_fn=None):
    """Find a usable PyMOL.  Returns a dict: status, command, where, version,
    detail, tried (one entry per candidate probed), evidence."""
    probe_fn = probe_fn or probe
    if force:
        clear_cache()
    cands = (candidate_fn or candidates)(saved=saved, pythons=pythons, environ=environ,
                                         platform=platform)
    tried = []
    for cand in cands:
        key = tuple(cand.command)
        fp = _fingerprint(cand.command)
        hit = _CACHE.get(key)
        if hit is not None and hit[0] == fp and fp is not None:
            status, info, detail = hit[1]
        else:
            status, info, detail = probe_fn(cand.command)
            _CACHE[key] = (fp, (status, info, detail))
        tried.append({'where': cand.where, 'command': cand.command, 'status': status,
                      'detail': detail, 'source': cand.source})
        if status == OK:
            return {'status': OK, 'command': cand.command, 'where': cand.where,
                    'version': info.get('pymol', ''), 'detail': detail,
                    'tried': tried, 'evidence': []}
    if tried:
        first = tried[0]
        return {'status': first['status'], 'command': first['command'],
                'where': first['where'], 'version': '', 'detail': first['detail'],
                'tried': tried, 'evidence': []}
    ev = (evidence_fn or evidence)(saved=saved, environ=environ, platform=platform)
    return {'status': NOT_LOCATED if ev else NOT_INSTALLED, 'command': None, 'where': '',
            'version': '', 'detail': '; '.join(ev), 'tried': [], 'evidence': ev}


# ---------------------------------------------------------------------------
# what to tell the user
# ---------------------------------------------------------------------------

def explain(result):
    """(heading, message) for a failed detection, worded per status."""
    status = result['status']
    where = result.get('where') or ''
    detail = result.get('detail') or ''
    if status == NOT_INSTALLED:
        return ('PyMOL could not be detected on your system.',
                'PyMOL could not be detected on your system.\n\n'
                'HANA Restraint Studio uses PyMOL to visualize protein structures '
                'and distance restraints.\n\n'
                'Please install PyMOL before launching the analyzer.\n\n'
                'You can download PyMOL using the link below.')
    if status == NOT_LOCATED:
        return ('PyMOL seems to be installed, but HANA cannot find it.',
                'There are signs of a PyMOL installation, but HANA could not find a '
                'PyMOL program it can start:\n\n'
                + '\n'.join('\u2022 ' + e for e in result.get('evidence', [])) +
                '\n\nUse "Browse for PyMOL\u2026" to show HANA where it is (PyMOL.app on '
                'macOS, PyMOLWin.exe on Windows, the pymol program on Linux), or '
                'install PyMOL from the link below.')
    if status == INCOMPATIBLE:
        return ('PyMOL was found, but HANA Restraint Studio cannot use it.',
                f'PyMOL was found ({where}), but this installation cannot be used: '
                f'{detail}.\n\n'
                'Restraint Studio needs the PyMOL desktop program, version 2.0 or later '
                '(Python 3). Install a current PyMOL from the link below, or use '
                '"Browse for PyMOL\u2026" to choose another installation.')
    if status == LAUNCH_FAILED:
        return ('PyMOL was found, but it failed to start.',
                f'PyMOL was found ({where}), but it failed to start: {detail}.\n\n'
                'Try opening PyMOL on its own to see its error. Reinstalling PyMOL '
                'from the link below usually fixes a broken installation; '
                '"Browse for PyMOL\u2026" chooses another one.')
    return ('PyMOL is available.', '')


def report_lines(result):
    """Every candidate tried, for the dialog's details."""
    lines = []
    for t in result.get('tried', []):
        lines.append(f'{t["status"]:>13}  {t["where"]}\n               {" ".join(t["command"])}'
                     f'\n               {t["detail"]}')
    for e in result.get('evidence', []):
        lines.append(f'     evidence  {e}')
    return '\n'.join(lines) or 'No PyMOL program was found in any standard location.'
