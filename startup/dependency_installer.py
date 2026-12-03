"""Check and, when needed, install Restraint Studio's packages - in the right
Python, and only there.

* :func:`check` runs dependency_checker.py **with the target interpreter**,
  so versions are those of the environment that will run the studio.
* :func:`blocking_reason` refuses environments pip must not touch: an
  externally managed system Python (PEP 668), one whose site-packages is not
  writable, one without pip, or one too old.  No sudo, no --break-system-
  packages, no silent switch to another environment.
* :class:`Installation` runs ``python -m pip install -r requirements.txt`` in
  a background thread, reports the package being processed, can be cancelled
  (the pip process is terminated, then killed), and writes a new log file
  under ~/.hana/logs for every attempt - earlier logs are never overwritten.
  pip leaves already-satisfied requirements alone (``--upgrade-strategy
  only-if-needed``), so compatible installed packages are kept.

Standard library only: this runs inside HANA's window, before any of the
studio's own packages may exist.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import threading

try:
    from . import platform_support as plat
except ImportError:          # loaded by file path (HANA's window does this)
    import importlib.util as _iu
    _spec = _iu.spec_from_file_location(
        'hana_studio_startup_platform_support',
        os.path.join(os.path.dirname(os.path.abspath(__file__)), 'platform_support.py'))
    plat = _iu.module_from_spec(_spec)
    _spec.loader.exec_module(plat)

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.dirname(HERE)
REQUIREMENTS = os.path.join(STUDIO_DIR, 'requirements.txt')
CHECKER = os.path.join(HERE, 'dependency_checker.py')
HANA_HOME = os.path.join(os.path.expanduser('~'), '.hana')
LOG_DIR = os.path.join(HANA_HOME, 'logs')
MARK = 'HRS_DEPENDENCY_REPORT '


class EnvironmentProblem(Exception):
    """The target interpreter could not even be asked."""


def _clean_env():
    env = dict(os.environ)
    # HANA's PYTHONPATH (its Scripts folder) must not leak into the target
    for k in ('PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP'):
        env.pop(k, None)
    env.setdefault('QT_QPA_PLATFORM', 'offscreen')   # importing Qt needs no screen
    return env


def check(python, requirements=REQUIREMENTS, timeout=120):
    """The dependency report of *python* (a dict, see dependency_checker)."""
    if not python or not os.path.exists(python):
        raise EnvironmentProblem(f'the Python interpreter {python!r} does not exist')
    try:
        # not -I: that would hide packages installed with pip --user
        r = subprocess.run([python, CHECKER, '--requirements', requirements],
                           capture_output=True, text=True, timeout=timeout,
                           encoding='utf-8', errors='replace', env=_clean_env(),
                           **plat.background_popen_kwargs())
    except subprocess.TimeoutExpired:
        raise EnvironmentProblem(f'{python} did not answer within {timeout} s')
    except OSError as exc:
        raise EnvironmentProblem(f'{python} cannot be run: {exc}')
    for line in r.stdout.splitlines():
        if line.startswith(MARK):
            return json.loads(line[len(MARK):])
    tail = (r.stderr or r.stdout).strip().splitlines()[-3:]
    if any('SyntaxError' in t for t in tail):
        raise EnvironmentProblem(f'{python} is too old to run the dependency check '
                                 '(Python 3.9 or later is needed)')
    raise EnvironmentProblem(f'{python} could not run the dependency check: '
                             + ' | '.join(tail))


def missing(report):
    return [r for r in report.get('results', []) if not r['ok']]


def blocking_reason(report):
    """Why pip must not install into this environment, or ''."""
    if report.get('error') == 'requirements':
        return ('requirements.txt cannot be used: ' + report.get('detail', ''))
    if not report.get('python_ok', True):
        return report.get('detail') or 'this Python is too old'
    if report.get('externally_managed'):
        return (f"{report['python']} is an externally managed Python (PEP 668): its "
                'packages belong to the operating system or distribution, and pip is '
                'not allowed to change them.')
    if not report.get('writable'):
        return (f"{report['python']} cannot be changed without administrator rights "
                f"({', '.join(report.get('site_dirs', []))} is not writable). HANA does "
                'not use sudo.')
    if not report.get('pip'):
        return f"{report['python']} has no pip to install packages with."
    return ''


def describe(report):
    """One line per unmet requirement."""
    out = [r['detail'] for r in missing(report)]
    if not report.get('python_ok', True):
        out.insert(0, report.get('detail', ''))
    return out


# ---------------------------------------------------------------------------
# failures
# ---------------------------------------------------------------------------

FAILURES = (
    ('network', ('Failed to establish a new connection', 'Temporary failure in name resolution',
                 'nodename nor servname', 'Network is unreachable', 'ConnectionError',
                 'Read timed out', 'ProxyError', 'SSLError', 'Max retries exceeded',
                 'getaddrinfo failed', 'No route to host'),
     'No internet connection (pip could not reach the package index). Connect to the '
     'internet, or install the packages by hand, then retry.'),
    ('externally-managed', ('externally-managed-environment',),
     'This Python is managed by the operating system; pip refused to change it.'),
    ('permission', ('Permission denied', 'EnvironmentError: [Errno 13]',
                    'Could not install packages due to an OSError: [Errno 13]',
                    'Consider using the `--user` option'),
     'Permission denied: this Python\'s package folder is not writable.'),
    ('python-version', ('Requires-Python', 'requires a different Python'),
     'No version of a required package supports this Python version.'),
    ('not-found', ('No matching distribution found', 'Could not find a version that satisfies'),
     'pip could not find a suitable version of a required package for this '
     'computer (platform or Python version), or could not download it.'),
    ('conflict', ('ResolutionImpossible', 'conflicting dependencies',
                  'dependency conflicts', 'incompatible'),
     'The required versions conflict with packages already in this environment.'),
    ('disk', ('No space left on device',),
     'The disk is full.'),
    ('build', ('Failed building wheel', 'error: subprocess-exited-with-error',
               'Microsoft Visual C++'),
     'A package had to be compiled and the build failed.'),
)


def classify(output, returncode=1):
    """(category, one-sentence explanation) for pip's *output*."""
    for cat, needles, text in FAILURES:
        if any(n.lower() in output.lower() for n in needles):
            return cat, text
    if returncode in (-15, -9):
        return 'cancelled', 'The installation was cancelled.'
    lines = [l.strip() for l in output.splitlines() if l.strip().startswith('ERROR')]
    return 'other', (lines[-1][:240] if lines else
                     f'pip stopped with exit code {returncode}.')


def new_log_path(prefix='restraint_studio_install'):
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    path = os.path.join(LOG_DIR, f'{prefix}_{stamp}.log')
    k = 2
    while os.path.exists(path):
        path = os.path.join(LOG_DIR, f'{prefix}_{stamp}_{k}.log')
        k += 1
    return path


_PKG = re.compile(r'^(?:Collecting|Downloading|Using cached|Building wheel for|'
                  r'Requirement already satisfied:)\s+([A-Za-z0-9_.\-]+)')


def current_package(line):
    """The package a pip output line is about, or ''."""
    m = _PKG.match(line.strip())
    if m:
        # "Downloading scipy-1.18.1-cp314-...whl.metadata": the file name
        # carries the version after the first "-<digit>"
        name = re.split(r'-\d', m.group(1))[0]
        return re.split(r'[<>=!~\[]', name)[0]
    m = re.match(r'^Installing collected packages:\s*(.+)$', line.strip())
    if m:
        return m.group(1)
    return ''


class Installation:
    """``python -m pip install -r requirements.txt`` in the background.

    *on_line(text, package)* is called for every output line, *on_done(result)*
    once, both from the worker thread - the caller hands them to its GUI
    thread.  result: ok, cancelled, returncode, category, summary, log_path,
    output (the tail of pip's output).
    """

    def __init__(self, python, requirements=REQUIREMENTS, on_line=None, on_done=None,
                 command=None, log_path=None):
        self.python = python
        self.requirements = requirements
        self.on_line = on_line or (lambda text, pkg: None)
        self.on_done = on_done or (lambda result: None)
        self.command = command or [
            python, '-m', 'pip', 'install', '--disable-pip-version-check',
            '--progress-bar', 'off', '--upgrade-strategy', 'only-if-needed',
            '-r', requirements]
        self.log_path = log_path or new_log_path()
        self.process = None
        self.cancelled = False
        self.thread = None
        self.result = None
        self._lock = threading.Lock()

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running:
            return self
        self.thread = threading.Thread(target=self._run, name='hrs-pip', daemon=True)
        self.thread.start()
        return self

    def _run(self):
        lines = []
        with open(self.log_path, 'w', encoding='utf-8') as log:
            log.write(f'# HANA Restraint Studio dependency installation\n'
                      f'# {datetime.datetime.now().isoformat(timespec="seconds")}\n'
                      f'# interpreter: {self.python}\n# requirements: {self.requirements}\n'
                      f'# command: {" ".join(self.command)}\n\n')
            log.flush()
            try:
                with self._lock:
                    if self.cancelled:
                        raise _Cancelled()
                    self.process = subprocess.Popen(
                        self.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL, text=True, encoding='utf-8',
                        errors='replace', env=_clean_env(), **plat.background_popen_kwargs())
                for line in self.process.stdout:
                    log.write(line)
                    log.flush()
                    lines.append(line.rstrip())
                    del lines[:-400]
                    self.on_line(line.rstrip(), current_package(line))
                code = self.process.wait()
                self.process.stdout.close()
            except _Cancelled:
                code = -15
            except OSError as exc:
                log.write(f'\ncould not start pip: {exc}\n')
                lines.append(f'ERROR: could not start pip: {exc}')
                code = 1
            log.write(f'\n# exit code {code}\n')
        output = '\n'.join(lines)
        if self.cancelled:
            cat, summary = 'cancelled', 'The installation was cancelled.'
        elif code == 0:
            cat, summary = 'ok', 'The packages were installed.'
        else:
            cat, summary = classify(output, code)
        self.result = {'ok': code == 0 and not self.cancelled, 'cancelled': self.cancelled,
                       'returncode': code, 'category': cat, 'summary': summary,
                       'log_path': self.log_path, 'output': '\n'.join(lines[-60:])}
        self.on_done(self.result)

    def cancel(self):
        """Stop pip: terminate, then kill if it does not exit within 5 s."""
        with self._lock:
            self.cancelled = True
            proc = self.process
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()

    def wait(self, timeout=None):
        if self.thread is not None:
            self.thread.join(timeout)
        return self.result


class _Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------
# the studio's own environment, when no existing one will do
# ---------------------------------------------------------------------------

def venv_python(venv):
    return plat.python_in_venv(venv)


def create_venv(base_python, venv, log_path=None):
    """Create *venv* with pip.  Returns (python, '') or (None, reason)."""
    log_path = log_path or new_log_path('restraint_studio_venv')
    try:
        r = subprocess.run([base_python, '-m', 'venv', venv], capture_output=True,
                           text=True, timeout=600, env=_clean_env(),
                           **plat.background_popen_kwargs())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f'could not create {venv}: {exc}'
    with open(log_path, 'w', encoding='utf-8') as fh:
        fh.write(f'# {base_python} -m venv {venv}\n{r.stdout}\n{r.stderr}\n')
    py = venv_python(venv)
    if r.returncode != 0 or not py:
        hint = ''
        if 'ensurepip' in (r.stderr + r.stdout):
            hint = (' (this Python has no venv/ensurepip support; on Debian/Ubuntu: '
                    'sudo apt install python3-venv)')
        return None, f'could not create {venv}{hint}: ' + (r.stderr or r.stdout).strip()[-300:]
    return py, ''
