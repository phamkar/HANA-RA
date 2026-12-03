"""Get HANA-RA's Python packages in place before the GUI is imported.

Standard library only - this runs when PySide6 may not exist yet, so it talks
on the console (the launch scripts run in a terminal for this reason), not in
a window.

    1. Check requirements.txt in this Python (versions, not just imports).
    2. All satisfied -> carry on; nothing is installed or downloaded.
    3. Otherwise pick the environment HANA-RA should run in - the same rules
       as HANA's "Analyze Structure & Restraints" button
       (integration/hana_launcher.resolve_environment), with one addition for
       standalone use: if this Python is an active virtual or conda
       environment, that is the environment you chose, and missing packages
       are installed there.  A system/global Python is never changed;
       ~/.hana/studio-venv is used (or created) instead.
    4. Install only what is missing or too old (pip install -r
       requirements.txt), check again, and start HANA-RA with that Python.

Unsafe environments (externally managed, read-only, no pip, Python too old)
are explained with a manual procedure instead of being forced.
"""
import importlib
import os
import subprocess
import sys
import threading
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent
REQUIREMENTS = PACKAGE_DIR / 'requirements.txt'
SKIP_ENV = 'HRS_DEPENDENCIES_CHECKED'     # set by HANA / a previous bootstrap
NO_INSTALL_ENV = 'HRS_NO_INSTALL'         # 1: report what is missing, install nothing


def _sibling(name):
    pkg = __package__.rsplit('.', 1)[0] if __package__ else None
    if pkg:
        return importlib.import_module(f'{pkg}.{name}')
    raise ImportError('bootstrap must be imported as part of the HANA-RA package')


def manual_steps(python=None):
    req = str(REQUIREMENTS)
    if os.name == 'nt':
        return ('  py -m venv %USERPROFILE%\\.hana\\studio-venv\n'
                '  %USERPROFILE%\\.hana\\studio-venv\\Scripts\\python -m pip install -r '
                f'"{req}"\n  %USERPROFILE%\\.hana\\studio-venv\\Scripts\\python '
                f'"{PACKAGE_DIR / "main.py"}"')
    return ('  python3 -m venv ~/.hana/studio-venv\n'
            f'  ~/.hana/studio-venv/bin/python -m pip install -r "{req}"\n'
            f'  ~/.hana/studio-venv/bin/python "{PACKAGE_DIR / "main.py"}"')


def ensure_environment(argv, main_path, out=None, launcher=None, run=None):
    """None to carry on in this Python, or an exit code to return.

    *launcher*, *run* and *out* are replaceable for tests.
    """
    out = out or (lambda text: print(text, flush=True))
    if os.environ.get(SKIP_ENV) == sys.executable:
        return None
    checker = _sibling('startup.dependency_checker')
    report = checker.check(str(REQUIREMENTS))
    if report.get('ok'):
        return None
    problems = [r['detail'] for r in report.get('results', []) if not r['ok']]
    if report.get('detail'):
        problems.insert(0, report['detail'])
    out('HANA-RA: some required Python packages are missing or too old in\n'
        f'  {sys.executable}\n' + '\n'.join(f'  - {p}' for p in problems))
    if os.environ.get(NO_INSTALL_ENV):
        out('Not installing anything (HRS_NO_INSTALL is set). To install by hand:\n'
            + manual_steps())
        return 2

    launcher = launcher or _sibling('integration.hana_launcher')
    out('Checking which Python environment HANA-RA should use ...')
    plan = launcher.resolve_environment(hana_python=sys.executable, prefer_current=True)
    if plan['status'] == 'blocked':
        out(f'\nHANA-RA cannot install its packages automatically:\n  {plan["reason"]}\n\n'
            'Install them by hand into a Python environment of your own, e.g.:\n'
            + manual_steps())
        return 2
    python = plan['python']
    if plan['status'] in ('install', 'create'):
        where = python if plan['status'] == 'install' else \
            f'{launcher.STUDIO_VENV} (created now)'
        out(f'Installing the missing packages into {where} ...\n'
            '(only what requirements.txt needs; press Ctrl+C to cancel)')
        done = threading.Event()
        box = {}

        def status(text, package):
            if text.startswith(('Collecting', 'Successfully', 'ERROR', 'Creating',
                                'Installing', 'Checking')):
                out('  ' + text)

        def finished(result):
            box['result'] = result
            done.set()

        prep = launcher.Preparation(plan, on_status=status, on_done=finished).start()
        try:
            while not done.wait(0.2):
                pass
        except KeyboardInterrupt:
            out('Cancelling ...')
            prep.cancel()
            done.wait(30)
        result = box.get('result') or {'ok': False, 'cancelled': True}
        if result.get('cancelled'):
            out('Installation cancelled; HANA-RA was not started.')
            return 1
        if not result.get('ok'):
            out(f'\nThe installation failed: {result.get("summary", "")}\n'
                f'Full log: {result.get("log_path", "")}\n\n'
                'Fix the cause and start HANA-RA again, or install by hand:\n'
                + manual_steps())
            return 1
        python = result['plan']['python']
        out('Packages installed.')
    out(f'Starting HANA-RA with {python} ...')
    env = dict(os.environ)
    env[SKIP_ENV] = python
    run = run or (lambda cmd, env: subprocess.call(cmd, env=env))
    return run([python, str(main_path), *argv], env)
