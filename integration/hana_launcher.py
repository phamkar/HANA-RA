"""Start HANA Restraint Studio from the HANA window - checks included.

Standard library only: HANA's window itself needs nothing from PyPI, and
importing this module must not change that.

One click on "Analyze Structure & Restraints" runs, in HANA's window:

    detect_pymol()           a PyMOL the studio can drive (startup/pymol_detector)
    resolve_environment()    which Python runs the studio, and are the packages
                             in requirements.txt installed there at the right
                             versions (startup/dependency_checker)
    Preparation              only if something is missing: pip install -r
                             requirements.txt into THAT environment, then check
                             again (startup/dependency_installer)
    launch()                 the studio, as a separate process

Which Python is "the studio's environment" (first that applies):

1. ``HANA_STUDIO_PYTHON`` - set explicitly; checked and, if needed and safe,
   installed into.  Never replaced by another one.
2. The Python that ran the studio successfully last time (~/.hana/studio_state.json).
3. HANA's own dedicated studio environment, ~/.hana/studio-venv, if it exists -
   checked and, if needed, installed into.
4. An existing Python that already satisfies requirements.txt - HANA's own
   interpreter first.  Used as is: nothing is ever installed into it.
5. Otherwise ~/.hana/studio-venv is created and the packages go there.  The
   Python running HANA (a system Python, NMRBox's, a conda env) is never
   modified, so HANA's own calculations cannot be disturbed.

Results are cached for the HANA session; the cache is keyed on the contents
of requirements.txt and the modification times of the environment's
site-packages folders, so installing or removing anything there invalidates it.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.dirname(HERE)
MAIN = os.path.join(STUDIO_DIR, 'main.py')
REQUIREMENTS = os.path.join(STUDIO_DIR, 'requirements.txt')

HANA_HOME = os.path.join(os.path.expanduser('~'), '.hana')
STUDIO_VENV = os.path.join(HANA_HOME, 'studio-venv')
PYMOL_VENV = os.path.join(HANA_HOME, 'pymol-venv')
LOG_PATH = os.path.join(HANA_HOME, 'restraint_studio.log')
STATE_PATH = os.path.join(HANA_HOME, 'studio_state.json')
ENV_PYTHON = 'HANA_STUDIO_PYTHON'
MIN_PYTHON = (3, 9)


def _load(name):
    """A startup/ module, whether this file was imported as part of the
    package or loaded by path (as HANA's window does)."""
    if __package__:
        try:
            return importlib.import_module(f'{__package__.rsplit(".", 1)[0]}.startup.{name}')
        except ImportError:
            pass
    key = f'hana_studio_startup_{name}'
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(
        key, os.path.join(STUDIO_DIR, 'startup', f'{name}.py'))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


plat = _load('platform_support')
deps = _load('dependency_installer')
checker = _load('dependency_checker')
pymol = _load('pymol_detector')


# ---------------------------------------------------------------------------
# remembered state
# ---------------------------------------------------------------------------

def _read_state():
    try:
        with open(STATE_PATH, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _write_state(**changes):
    state = _read_state()
    state.update(changes)
    try:
        os.makedirs(HANA_HOME, exist_ok=True)
        tmp = STATE_PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(state, fh, indent=2)
        os.replace(tmp, STATE_PATH)
    except OSError:
        pass


def requirements_sha(path=REQUIREMENTS):
    try:
        with open(path, 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return ''


def fingerprint(report, path=REQUIREMENTS):
    """Changes whenever requirements.txt or the environment's packages change."""
    stamps = []
    for d in report.get('site_dirs', []):
        try:
            stamps.append((d, os.stat(d).st_mtime_ns))
        except OSError:
            stamps.append((d, None))
    return (requirements_sha(path), report.get('python'), tuple(stamps))


_SESSION = {}     # 'env' -> (python, fingerprint); 'pymol' -> detection result


def forget(what=None):
    """Drop cached checks (after a failed launch, or to force a re-check)."""
    if what is None:
        _SESSION.clear()
    else:
        _SESSION.pop(what, None)
    if what in (None, 'pymol'):
        pymol.clear_cache()


# ---------------------------------------------------------------------------
# which Python
# ---------------------------------------------------------------------------

def _version_of(python):
    try:
        r = subprocess.run([python, '-c', 'import sys; print("%d %d" % sys.version_info[:2])'],
                           capture_output=True, text=True, timeout=30)
        return tuple(int(x) for x in r.stdout.split()[:2])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def candidate_pythons(hana_python=None):
    """Existing interpreters that may already satisfy the requirements."""
    seen, out = set(), []
    for p in (hana_python or sys.executable, deps.venv_python(PYMOL_VENV),
              shutil.which('python3'), shutil.which('python')):
        if p and os.path.isfile(p):
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                out.append(p)
    return out


def base_python_for_venv(hana_python=None):
    """A Python >= 3.9 to create ~/.hana/studio-venv with, or None."""
    names = ['python3.13', 'python3.12', 'python3.11', 'python3.10', 'python3.9']
    for p in [hana_python or sys.executable] + [shutil.which(n) for n in names] + \
            [shutil.which('python3')]:
        if p and os.path.isfile(p):
            v = _version_of(p)
            if v and v >= MIN_PYTHON:
                return p
    return None


def _chosen_environment(report, environ=None):
    """Whether *report*'s Python is an environment the user activated: a
    venv, or the conda env in $CONDA_PREFIX.  Never an application's bundled
    Python (PyMOL.app's is a conda env too) - those are not ours to change."""
    environ = os.environ if environ is None else environ
    prefix = report.get('prefix') or ''
    if '.app' + os.sep in prefix + os.sep or 'pymol' in prefix.lower():
        return False
    if report.get('in_venv'):
        return True
    active = environ.get('CONDA_PREFIX')
    return bool(report.get('conda') and active and
                os.path.realpath(active) == os.path.realpath(prefix))


def _plan(status, python, kind, report=None, reason='', base=None):
    return {'status': status, 'python': python, 'kind': kind, 'report': report or {},
            'missing': deps.describe(report) if report else [], 'reason': reason,
            'base': base}


def _assess(python, kind, report):
    """ready / install / blocked for an environment we may install into."""
    if report.get('ok'):
        return _plan('ready', python, kind, report)
    why = deps.blocking_reason(report)
    if why:
        return _plan('blocked', python, kind, report, why)
    return _plan('install', python, kind, report)


def resolve_environment(hana_python=None, force=False, check=None, requirements=REQUIREMENTS,
                        prefer_current=False):
    """Decide where the studio runs and whether anything must be installed.

    Returns a plan: status ('ready' | 'install' | 'create' | 'blocked'),
    python, kind ('explicit' | 'remembered' | 'studio-venv' | 'existing'),
    report (the dependency report), missing (lines), reason (when blocked),
    base (the Python a new studio-venv is created from).
    """
    check = check or (lambda py: deps.check(py, requirements))
    cached = None if force else _SESSION.get('env')
    if cached is not None:
        python, fp, report = cached
        if os.path.exists(python) and fingerprint(report, requirements) == fp:
            return _plan('ready', python, 'cached', report)
    try:
        checker.parse_requirements(requirements)
    except checker.RequirementError as exc:
        return _plan('blocked', None, '', None, f'requirements.txt cannot be used: {exc}')

    def remember(plan):
        if plan['status'] == 'ready':
            _SESSION['env'] = (plan['python'], fingerprint(plan['report'], requirements),
                               plan['report'])
            _write_state(python=plan['python'])
        return plan

    def ask(py):
        try:
            return check(py)
        except deps.EnvironmentProblem as exc:
            return {'ok': False, 'error': 'python', 'python_ok': False, 'detail': str(exc),
                    'python': py, 'results': []}

    explicit = os.environ.get(ENV_PYTHON)
    if explicit:
        if not os.path.exists(explicit):
            return _plan('blocked', explicit, 'explicit', None,
                         f'{ENV_PYTHON} is set to {explicit}, which does not exist.')
        return remember(_assess(explicit, 'explicit', ask(explicit)))
    if prefer_current and hana_python:
        # Standalone start from an active virtual/conda environment: that is
        # the environment the user chose for HANA-RA, so it is completed.  A
        # system Python is never changed - the rules below apply instead.
        report = ask(hana_python)
        if report.get('ok') or _chosen_environment(report):
            return remember(_assess(hana_python, 'current', report))
    remembered = _read_state().get('python')
    venv_py = deps.venv_python(STUDIO_VENV)
    if remembered and os.path.exists(remembered) and remembered != venv_py:
        report = ask(remembered)
        if report.get('ok'):
            return remember(_plan('ready', remembered, 'remembered', report))
    if venv_py:
        return remember(_assess(venv_py, 'studio-venv', ask(venv_py)))
    for py in candidate_pythons(hana_python):
        report = ask(py)
        if report.get('ok'):
            return remember(_plan('ready', py, 'existing', report))
    base = base_python_for_venv(hana_python)
    if not base:
        return _plan('blocked', None, 'studio-venv', None,
                     'No Python 3.9 or later was found to create Restraint Studio\'s '
                     f'environment ({STUDIO_VENV}) with. Install Python 3.9+ and try again.')
    return _plan('create', deps.venv_python(STUDIO_VENV) or os.path.join(
        STUDIO_VENV, 'Scripts' if os.name == 'nt' else 'bin',
        'python.exe' if os.name == 'nt' else 'python'), 'studio-venv', None, base=base)


class Preparation:
    """Create the studio environment if needed, pip install -r
    requirements.txt into it, and check again - in a background thread.

    *on_status(text, package)* and *on_done(result)* are called from that
    thread.  result: ok, cancelled, python, category, summary, log_path,
    output, plan (the re-checked plan on success).
    """

    def __init__(self, plan, on_status=None, on_done=None, requirements=REQUIREMENTS,
                 installer_factory=None, check=None):
        self.plan = plan
        self.on_status = on_status or (lambda text, pkg: None)
        self.on_done = on_done or (lambda result: None)
        self.requirements = requirements
        self.installer_factory = installer_factory or deps.Installation
        self.check = check
        self.installation = None
        self.cancelled = False
        self.thread = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if not self.running:
            self.thread = threading.Thread(target=self._run, name='hrs-prepare', daemon=True)
            self.thread.start()
        return self

    def cancel(self):
        self.cancelled = True
        if self.installation is not None:
            self.installation.cancel()

    def _finish(self, **result):
        result.setdefault('python', self.plan.get('python'))
        result.setdefault('cancelled', self.cancelled)
        self.on_done(result)

    def _run(self):
        python = self.plan['python']
        if self.plan['status'] == 'create':
            self.on_status(f'Creating Restraint Studio\'s Python environment ({STUDIO_VENV}) …', '')
            python, why = deps.create_venv(self.plan['base'], STUDIO_VENV)
            if not python:
                return self._finish(ok=False, category='environment', summary=why,
                                    log_path='', output=why)
            _write_state(python=python)
        if self.cancelled:
            return self._finish(ok=False, category='cancelled',
                                summary='The installation was cancelled.', log_path='', output='')
        done = threading.Event()
        box = {}

        def line(text, pkg):
            self.on_status(text, pkg)

        def finished(result):
            box['result'] = result
            done.set()

        self.on_status('Installing the packages listed in requirements.txt …', '')
        self.installation = self.installer_factory(python, self.requirements,
                                                   on_line=line, on_done=finished)
        if self.cancelled:
            self.installation.cancel()
        self.installation.start()
        done.wait()
        res = box['result']
        if not res['ok']:
            return self._finish(**res)
        self.on_status('Checking the installed packages …', '')
        forget('env')
        plan = resolve_environment(force=True, check=self.check, requirements=self.requirements) \
            if self.plan['kind'] != 'explicit' else _assess(
                python, 'explicit', (self.check or (lambda p: deps.check(p, self.requirements)))(python))
        if plan['status'] != 'ready' or plan['python'] != python:
            still = '; '.join(plan['missing']) or plan.get('reason') or 'unknown problem'
            return self._finish(ok=False, category='verify',
                                summary=f'pip finished, but the check still fails: {still}',
                                log_path=res['log_path'], output=res['output'])
        self._finish(ok=True, category='ok', summary='The packages were installed.',
                     log_path=res['log_path'], output=res['output'], plan=plan)


# ---------------------------------------------------------------------------
# PyMOL
# ---------------------------------------------------------------------------

def _fingerprint_json(command):
    """A program's fingerprint in the form it has after a JSON round trip."""
    return json.loads(json.dumps(pymol._fingerprint(command)))


def detect_pymol(saved='', hana_python=None, force=False, probe_fn=None):
    """A usable PyMOL (see startup/pymol_detector.detect).

    A PyMOL that passed the probe is remembered across sessions together with
    its program's size and time stamp; any change to the program re-probes it.
    """
    if not force:
        hit = _SESSION.get('pymol')
        if hit is not None and hit['status'] == pymol.OK and \
                pymol._fingerprint(hit['command']) is not None and \
                hit.get('saved', '') == saved:
            return hit
        state = _read_state().get('pymol') or {}
        cmd = state.get('command')
        if cmd and state.get('saved', '') == saved and \
                pymol._fingerprint(cmd) is not None and \
                _fingerprint_json(cmd) == state.get('fingerprint') and \
                os.environ.get(pymol.ENV_VAR, '') == state.get('env', ''):
            result = {'status': pymol.OK, 'command': cmd, 'where': state.get('where', ''),
                      'version': state.get('version', ''), 'detail': 'checked before',
                      'tried': [], 'evidence': [], 'saved': saved}
            _SESSION['pymol'] = result
            return result
    pythons = [p for p in (hana_python or sys.executable, _read_state().get('python')) if p]
    result = pymol.detect(saved=saved, pythons=pythons, force=force, probe_fn=probe_fn)
    result['saved'] = saved
    if result['status'] == pymol.OK:
        _SESSION['pymol'] = result
        _write_state(pymol={'command': result['command'], 'where': result['where'],
                            'version': result['version'], 'saved': saved,
                            'env': os.environ.get(pymol.ENV_VAR, ''),
                            'fingerprint': _fingerprint_json(result['command'])})
    else:
        _SESSION.pop('pymol', None)
        _write_state(pymol=None)
    return result


# ---------------------------------------------------------------------------
# launching
# ---------------------------------------------------------------------------

def palette_payload(palette, name=''):
    """The colours of HANA's current theme, as the studio reads them."""
    clean = {k: v for k, v in (palette or {}).items()
             if isinstance(v, str) and v.startswith('#')}
    return json.dumps({'name': name, 'palette': clean})


def launch(directory, python, palette=None, theme_name='', logo='', extra_args=(),
           pymol_command=None, structure=None):
    """Start the studio on *directory*; returns the Popen (never waited on)."""
    if not os.path.isfile(MAIN):
        raise FileNotFoundError(f'HANA Restraint Studio not found at {STUDIO_DIR}')
    env = dict(os.environ)
    env['HRS_PALETTE'] = palette_payload(palette, theme_name)
    if logo:
        env['HRS_LOGO'] = logo
    if pymol_command:
        env['HRS_PYMOL_COMMAND'] = json.dumps(list(pymol_command))
    hana_gui = os.environ.get('HANA_GUI_DIR') or os.path.join(os.path.dirname(STUDIO_DIR), 'HANA_GUI')
    if os.path.isdir(hana_gui):
        env['HANA_GUI_DIR'] = hana_gui
    # HANA's own PYTHONPATH (its Scripts folder) is not the studio's business
    env.pop('PYTHONPATH', None)
    os.makedirs(HANA_HOME, exist_ok=True)
    log = open(LOG_PATH, 'a', encoding='utf-8')
    try:
        log.write(f'\n=== {python} {MAIN} --dir {directory}\n')
        log.flush()
        args = [python, MAIN, '--dir', directory, '--linked']
        if structure:
            args += ['--structure', structure]
        # HANA has just checked the packages in this Python: skip the bootstrap
        env['HRS_DEPENDENCIES_CHECKED'] = python
        proc = subprocess.Popen(args + list(extra_args),
                                cwd=STUDIO_DIR, env=env, stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                **plat.background_popen_kwargs())
    finally:
        log.close()
    return proc


def log_tail(n=15):
    try:
        with open(LOG_PATH, encoding='utf-8', errors='replace') as fh:
            return ''.join(fh.readlines()[-n:])
    except OSError:
        return ''


def find_python():
    """The interpreter that would run the studio now, if it is ready (or None)."""
    plan = resolve_environment()
    return plan['python'] if plan['status'] == 'ready' else None
