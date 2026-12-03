"""Start-up checks: requirements, installation, PyMOL detection, launcher.

No real pip installation happens here: pip is replaced by small fake
programs, and so is PyMOL (except test_real_pymol, skipped without PyMOL).
"""
import json
import os
import shutil
import stat
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(STUDIO))

from HANA_RA.startup import dependency_checker as dc      # noqa: E402
from HANA_RA.startup import dependency_installer as di    # noqa: E402
from HANA_RA.startup import pymol_detector as pd          # noqa: E402
from HANA_RA.integration import hana_launcher as hl       # noqa: E402

REQ = os.path.join(STUDIO, 'requirements.txt')


def write_exe(path, body):
    with open(path, 'w') as fh:
        fh.write(f'#!{sys.executable}\n' + textwrap.dedent(body))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def fake_pymol(path, info=None, exit_code=0, sleep=0, stderr=''):
    """A program that behaves like `pymol -cq probe.py` would."""
    return write_exe(path, f'''
        import json, os, sys, time
        time.sleep({sleep})
        info = {info!r}
        if info is not None and '-cq' in sys.argv:
            with open(os.environ['HRS_PROBE_OUT'], 'w') as fh:
                fh.write(json.dumps(info))
        sys.stderr.write({stderr!r})
        sys.exit({exit_code})
        ''')


def run_cmd(script):
    """A fake program as a command that runs on every OS (Windows cannot
    execute a #! script directly)."""
    return [sys.executable, script]


GOOD = {'python': '3.10.18', 'pymol': '3.1.6', 'xmlrpc': True, 'gui': True}


# ---------------------------------------------------------------------------
class Requirements(unittest.TestCase):
    def test_real_file(self):
        reqs, py = dc.parse_requirements(REQ)
        names = [r['name'] for r in reqs]
        self.assertEqual(names, ['PySide6-Essentials', 'numpy', 'scipy'])
        self.assertEqual(py, [('>=', '3.9')])
        pyside = reqs[0]
        self.assertEqual(pyside['imports'], ['PySide6.QtWidgets'])
        self.assertEqual(pyside['also'], ['PySide6'])
        self.assertEqual(reqs[2]['imports'], ['scipy.optimize', 'scipy.spatial'])

    def test_versions(self):
        ok = [('1.26.4', '>=1.22'), ('2.0', '>=1.22, <3'), ('6.5.0', '>=6.5'),
              ('1.10.1', '~=1.10'), ('1.10.1', '==1.10.*'), ('2.0.0rc1', '>1.9'),
              ('1.8', '>=1.8.0'), ('1.2.post1', '>1.2')]
        bad = [('1.21.6', '>=1.22'), ('3.0', '<3'), ('2.0.0rc1', '>=2.0'),
               ('2.0', '~=1.10'), ('1.9.0', '==1.10.*'), ('1.0.dev1', '>=1.0a1')]
        for v, spec in ok:
            self.assertTrue(dc.satisfies(v, dc.parse_specifier(spec)), (v, spec))
        for v, spec in bad:
            self.assertFalse(dc.satisfies(v, dc.parse_specifier(spec)), (v, spec))
        self.assertFalse(dc.satisfies(None, []))
        self.assertTrue(dc.satisfies('3.9.6', [('>=', '3.9')]))
        self.assertFalse(dc.satisfies('3.8.10', [('>=', '3.9')]))

    def test_requirement_states(self):
        reqs, _ = dc.parse_requirements(REQ)
        pyside, numpy, scipy = reqs
        ver = {'PySide6-Essentials': '6.7.0', 'numpy': '1.21.0'}.get
        ok_import = lambda m: ''
        self.assertTrue(dc.check_requirement(pyside, ver, ok_import)['ok'])
        old = dc.check_requirement(numpy, ver, ok_import)
        self.assertEqual(old['problem'], 'version')          # imports, but too old
        self.assertIn('1.21.0 is installed', old['detail'])
        self.assertEqual(dc.check_requirement(scipy, ver, ok_import)['problem'], 'missing')
        broken = dc.check_requirement(pyside, ver, lambda m: 'ImportError: libGL.so.1')
        self.assertEqual(broken['problem'], 'import')
        # the full PySide6 distribution satisfies PySide6-Essentials
        alt = dc.check_requirement(pyside, {'PySide6': '6.6.1'}.get, ok_import)
        self.assertTrue(alt['ok'])
        self.assertEqual(alt['distribution'], 'PySide6')

    def test_invalid_files(self):
        d = tempfile.mkdtemp()
        try:
            for body in ('-e git+https://x/y\n', 'numpy >>> 1\n', '# only comments\n',
                         'numpy; python_version<"3"\n'):
                p = os.path.join(d, 'r.txt')
                with open(p, 'w') as fh:
                    fh.write(body)
                with self.assertRaises(dc.RequirementError):
                    dc.parse_requirements(p)
                rep = dc.check(p)
                self.assertFalse(rep['ok'])
                self.assertEqual(rep['error'], 'requirements')
            with self.assertRaises(dc.RequirementError):
                dc.parse_requirements(os.path.join(d, 'missing.txt'))
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------------------
class Environment(unittest.TestCase):
    def test_check_runs_in_the_target_interpreter(self):
        rep = di.check(sys.executable, REQ)
        self.assertEqual(os.path.realpath(rep['python']), os.path.realpath(sys.executable))
        self.assertEqual([r['name'] for r in rep['results']],
                         ['PySide6-Essentials', 'numpy', 'scipy'])
        for key in ('writable', 'externally_managed', 'pip', 'site_dirs', 'in_venv'):
            self.assertIn(key, rep)

    def test_unusable_interpreter(self):
        with self.assertRaises(di.EnvironmentProblem):
            di.check('/no/such/python', REQ)

    def test_blocking_reasons(self):
        base = {'ok': False, 'python': '/x/python', 'python_ok': True, 'writable': True,
                'externally_managed': False, 'pip': '24.0', 'site_dirs': ['/x/site'],
                'results': [{'ok': False, 'detail': 'scipy is not installed'}]}
        self.assertEqual(di.blocking_reason(base), '')
        self.assertIn('externally managed', di.blocking_reason(dict(base, externally_managed=True)))
        self.assertIn('not writable', di.blocking_reason(dict(base, writable=False)))
        self.assertIn('no pip', di.blocking_reason(dict(base, pip=None)))
        self.assertIn('too old', di.blocking_reason(dict(base, python_ok=False,
                                                         detail='Python 3.8 is too old')))
        self.assertIn('requirements.txt', di.blocking_reason(dict(base, error='requirements')))

    def test_failure_classification(self):
        cases = {
            'network': 'WARNING: Retrying ... Failed to establish a new connection: [Errno 8] '
                       'nodename nor servname provided\nERROR: Could not find a version',
            'not-found': 'ERROR: Could not find a version that satisfies the requirement '
                         'PySide6-Essentials>=6.5\nERROR: No matching distribution found',
            'permission': 'ERROR: Could not install packages due to an OSError: [Errno 13] '
                          'Permission denied: /usr/lib/python3/site-packages',
            'externally-managed': 'error: externally-managed-environment',
            'conflict': 'ERROR: ResolutionImpossible: for help visit ...',
            'python-version': 'ERROR: Package requires a different Python: 3.8.10 not in >=3.9',
        }
        for cat, text in cases.items():
            self.assertEqual(di.classify(text)[0], cat, text)
        self.assertEqual(di.classify('', -15)[0], 'cancelled')
        self.assertEqual(di.classify('ERROR: something odd')[1], 'ERROR: something odd')

    def test_package_progress(self):
        self.assertEqual(di.current_package('Collecting scipy>=1.8'), 'scipy')
        self.assertEqual(di.current_package('  Downloading scipy-1.14.1-cp312-macosx.whl (35 MB)'),
                         'scipy')
        self.assertEqual(di.current_package('Installing collected packages: numpy, scipy'),
                         'numpy, scipy')
        self.assertEqual(di.current_package('Successfully installed scipy-1.14.1'), '')
        self.assertEqual(di.current_package(
            '  Downloading scipy-1.18.1-cp314-cp314-macosx_14_0_arm64.whl.metadata (62 kB)'), 'scipy')
        self.assertEqual(di.current_package('Collecting PySide6-Essentials>=6.5'),
                         'PySide6-Essentials')


class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.logdir = os.path.join(self.tmp, 'logs')
        self.patch = mock.patch.object(di, 'LOG_DIR', self.logdir)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp)

    def run_fake(self, body, **kw):
        pip = write_exe(os.path.join(self.tmp, 'fakepip'), body)
        seen = []
        inst = di.Installation(sys.executable, REQ, on_line=lambda t, p: seen.append(p),
                               command=run_cmd(pip), **kw)
        inst.start()
        return inst, inst.wait(30), seen

    def test_success_and_logs_are_kept(self):
        body = '''
            print("Collecting numpy>=1.22"); print("Collecting scipy>=1.8")
            print("Installing collected packages: scipy"); print("Successfully installed scipy-1.14")
            '''
        _, res, seen = self.run_fake(body)
        self.assertTrue(res['ok'])
        self.assertIn('scipy', seen)
        self.assertTrue(os.path.isfile(res['log_path']))
        _, res2, _ = self.run_fake(body)
        self.assertNotEqual(res['log_path'], res2['log_path'])     # never overwritten
        self.assertEqual(len(os.listdir(self.logdir)), 2)
        with open(res['log_path']) as fh:
            self.assertIn('Successfully installed', fh.read())

    def test_no_internet(self):
        _, res, _ = self.run_fake('''
            import sys
            print("Collecting scipy>=1.8")
            print("WARNING: Retrying (Retry(total=4)) after connection broken by "
                  "'NewConnectionError: Failed to establish a new connection: [Errno 8]'")
            print("ERROR: Could not find a version that satisfies the requirement scipy>=1.8")
            sys.exit(1)
            ''')
        self.assertFalse(res['ok'])
        self.assertEqual(res['category'], 'network')
        self.assertIn('internet', res['summary'])
        self.assertIn('Failed to establish', res['output'])

    def test_cancel_stops_pip(self):
        inst = di.Installation(sys.executable, REQ, command=run_cmd(write_exe(
            os.path.join(self.tmp, 'slowpip'),
            'import time\nprint("Collecting scipy", flush=True)\ntime.sleep(60)\n')))
        inst.start()
        t0 = time.time()
        while inst.process is None and time.time() - t0 < 10:
            time.sleep(0.05)
        time.sleep(0.3)
        inst.cancel()
        res = inst.wait(15)
        self.assertLess(time.time() - t0, 15)
        self.assertTrue(res['cancelled'])
        self.assertFalse(res['ok'])
        self.assertIsNotNone(inst.process.poll())


# ---------------------------------------------------------------------------
class LauncherEnvironment(unittest.TestCase):
    """Which Python runs the studio, and when anything is installed."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.site = os.path.join(self.tmp, 'site')
        os.makedirs(self.site)
        self.patches = [
            mock.patch.object(hl, 'STATE_PATH', os.path.join(self.tmp, 'state.json')),
            mock.patch.object(hl, 'STUDIO_VENV', os.path.join(self.tmp, 'studio-venv')),
            mock.patch.dict(os.environ, {}, clear=False),
        ]
        for p in self.patches:
            p.start()
        os.environ.pop(hl.ENV_PYTHON, None)
        hl.forget()
        self.calls = []

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        hl.forget()
        shutil.rmtree(self.tmp)

    def report(self, python, ok=True, **kw):
        rep = {'ok': ok, 'python': python, 'python_ok': True, 'writable': True,
               'externally_managed': False, 'pip': '24.0', 'site_dirs': [self.site],
               'error': '', 'detail': '',
               'results': [{'name': 'scipy', 'ok': ok,
                            'detail': '' if ok else 'scipy is not installed'}]}
        rep.update(kw)
        return rep

    def checker(self, table):
        def check(py):
            self.calls.append(py)
            return table[py] if py in table else self.report(py, ok=False)
        return check

    def test_existing_environment_is_used_without_installing(self):
        check = self.checker({sys.executable: self.report(sys.executable)})
        plan = hl.resolve_environment(hana_python=sys.executable, check=check)
        self.assertEqual(plan['status'], 'ready')
        self.assertEqual(plan['python'], sys.executable)
        # second press in the same session: no new check at all
        n = len(self.calls)
        again = hl.resolve_environment(hana_python=sys.executable, check=check)
        self.assertEqual(again['status'], 'ready')
        self.assertEqual(len(self.calls), n)
        # something installed/removed in that environment: checked again
        os.utime(self.site, (time.time() + 5, time.time() + 5))
        hl.resolve_environment(hana_python=sys.executable, check=check)
        self.assertEqual(len(self.calls), n + 1)

    def test_nothing_suitable_creates_the_studio_environment(self):
        plan = hl.resolve_environment(hana_python=sys.executable, check=self.checker({}))
        self.assertEqual(plan['status'], 'create')
        self.assertTrue(plan['python'].startswith(hl.STUDIO_VENV))
        self.assertTrue(plan['base'])

    def test_studio_environment_missing_a_package_is_completed(self):
        venv_py = os.path.join(hl.STUDIO_VENV, 'bin', 'python')
        os.makedirs(os.path.dirname(venv_py))
        write_exe(venv_py, 'pass\n')
        plan = hl.resolve_environment(hana_python=sys.executable, check=self.checker({}))
        self.assertEqual(plan['status'], 'install')
        self.assertEqual(plan['python'], venv_py)
        self.assertEqual(plan['missing'], ['scipy is not installed'])

    def test_explicit_environment_is_never_replaced(self):
        os.environ[hl.ENV_PYTHON] = sys.executable
        managed = self.report(sys.executable, ok=False, externally_managed=True)
        plan = hl.resolve_environment(check=self.checker({sys.executable: managed}))
        self.assertEqual(plan['status'], 'blocked')
        self.assertIn('externally managed', plan['reason'])
        self.assertEqual(self.calls, [sys.executable])       # no other Python tried
        hl.forget()
        missing = self.report(sys.executable, ok=False)
        plan = hl.resolve_environment(check=self.checker({sys.executable: missing}))
        self.assertEqual((plan['status'], plan['kind']), ('install', 'explicit'))
        os.environ[hl.ENV_PYTHON] = '/no/such/python'
        self.assertEqual(hl.resolve_environment(check=self.checker({}))['status'], 'blocked')

    def test_preparation_installs_then_verifies(self):
        venv_py = os.path.join(hl.STUDIO_VENV, 'bin', 'python')
        os.makedirs(os.path.dirname(venv_py))
        write_exe(venv_py, 'pass\n')
        state = {'ok': False}
        check = lambda py: self.report(py, ok=state['ok'])
        plan = hl.resolve_environment(hana_python=sys.executable, check=check)
        self.assertEqual(plan['status'], 'install')

        class FakeInstall:
            def __init__(s, python, req, on_line, on_done):
                s.python, s.on_line, s.on_done = python, on_line, on_done

            def start(s):
                s.on_line('Collecting scipy>=1.8', 'scipy')
                state['ok'] = True
                s.on_done({'ok': True, 'cancelled': False, 'returncode': 0, 'category': 'ok',
                           'summary': '', 'log_path': 'x.log', 'output': ''})

            def cancel(s):
                pass

        statuses, results = [], []
        prep = hl.Preparation(plan, on_status=lambda t, p: statuses.append(p),
                              on_done=results.append, installer_factory=FakeInstall,
                              check=check)
        prep.start().thread.join(10)
        self.assertTrue(results[0]['ok'], results)
        self.assertEqual(results[0]['plan']['python'], venv_py)
        self.assertIn('scipy', statuses)

    def test_preparation_reports_failure(self):
        plan = {'status': 'install', 'python': sys.executable, 'kind': 'studio-venv',
                'missing': [], 'report': {}, 'reason': '', 'base': None}

        class Broken:
            def __init__(s, *a, on_line, on_done):
                s.on_done = on_done

            def start(s):
                s.on_done({'ok': False, 'cancelled': False, 'returncode': 1,
                           'category': 'network', 'summary': 'No internet connection',
                           'log_path': 'x.log', 'output': 'Failed to establish'})

            def cancel(s):
                pass

        results = []
        hl.Preparation(plan, on_done=results.append, installer_factory=Broken).start().thread.join(10)
        self.assertFalse(results[0]['ok'])
        self.assertEqual(results[0]['category'], 'network')


# ---------------------------------------------------------------------------
class PymolDetection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        pd.clear_cache()
        self.env = {'PATH': self.tmp}

    def tearDown(self):
        pd.clear_cache()
        shutil.rmtree(self.tmp)

    def detect(self, *paths, saved='', probe_fn=None, evidence_fn=None):
        cands = [pd.Candidate(run_cmd(p), p, 'test') for p in paths]
        return pd.detect(saved=saved, candidate_fn=lambda **kw: cands, probe_fn=probe_fn,
                         evidence_fn=evidence_fn or (lambda **kw: []))

    def test_usable(self):
        r = self.detect(fake_pymol(os.path.join(self.tmp, 'pymol'), GOOD))
        self.assertEqual(r['status'], pd.OK)
        self.assertEqual(r['version'], '3.1.6')

    def test_four_failure_kinds(self):
        self.assertEqual(self.detect()['status'], pd.NOT_INSTALLED)
        located = self.detect(evidence_fn=lambda **kw: ['PyMOL settings were found'])
        self.assertEqual(located['status'], pd.NOT_LOCATED)
        py2 = fake_pymol(os.path.join(self.tmp, 'py2'),
                         {'python': '2.7.18', 'pymol': '1.8.6', 'xmlrpc': False, 'gui': True})
        r = self.detect(py2)
        self.assertEqual(r['status'], pd.INCOMPATIBLE)
        self.assertIn('Python 2.7.18', r['detail'])
        nogui = fake_pymol(os.path.join(self.tmp, 'nogui'), dict(GOOD, gui=False))
        self.assertIn('no graphical interface', self.detect(nogui)['detail'])
        crash = fake_pymol(os.path.join(self.tmp, 'crash'), None, exit_code=3,
                           stderr='Fatal Python error: libGL not found')
        r = self.detect(crash)
        self.assertEqual(r['status'], pd.LAUNCH_FAILED)
        self.assertIn('libGL', r['detail'])
        hang = fake_pymol(os.path.join(self.tmp, 'hang'), GOOD, sleep=30)
        r = self.detect(hang, probe_fn=lambda c: pd.probe(c, timeout=2))
        self.assertEqual(r['status'], pd.LAUNCH_FAILED)
        self.assertIn('did not finish', r['detail'])
        for status in (pd.NOT_INSTALLED, pd.NOT_LOCATED, pd.INCOMPATIBLE, pd.LAUNCH_FAILED):
            heading, message = pd.explain({'status': status, 'where': 'X', 'detail': 'y',
                                           'evidence': ['z']})
            self.assertTrue(heading and message)
        self.assertIn('PyMOL could not be detected on your system.',
                      pd.explain({'status': pd.NOT_INSTALLED})[1])

    def test_first_usable_wins_and_the_rest_is_reported(self):
        bad = fake_pymol(os.path.join(self.tmp, 'crash'), None, exit_code=1)
        good = fake_pymol(os.path.join(self.tmp, 'pymol'), GOOD)
        r = self.detect(bad, good)
        self.assertEqual(r['status'], pd.OK)
        self.assertEqual(r['command'], run_cmd(good))
        self.assertEqual([t['status'] for t in r['tried']], [pd.LAUNCH_FAILED, pd.OK])

    def test_nonstandard_locations(self):
        app = os.path.join(self.tmp, 'Somewhere Else', 'My PyMOL.app')
        os.makedirs(os.path.join(app, 'Contents', 'MacOS'))
        exe = fake_pymol(os.path.join(app, 'Contents', 'MacOS', 'PyMOL'), GOOD)
        self.assertEqual(pd.normalize(app), [exe])          # picking the .app
        self.assertEqual(pd.normalize(exe), [exe])
        self.assertEqual(pd.normalize(sys.executable), [sys.executable, '-m', 'pymol'])
        self.assertIsNone(pd.normalize(os.path.join(self.tmp, 'nothing')))
        found = pd.candidates(saved=app, environ=self.env, platform='linux')
        self.assertEqual(found[0].command, [exe])
        env = dict(self.env, HANA_PYMOL=exe)
        self.assertEqual(pd.candidates(environ=env, platform='linux')[0].source, 'configured')
        ev = pd.evidence(environ=dict(self.env, HANA_PYMOL='/gone/pymol'), platform='linux')
        self.assertTrue(any('HANA_PYMOL' in e for e in ev))

    def test_probe_is_cached_until_the_program_changes(self):
        exe = fake_pymol(os.path.join(self.tmp, 'pymol'), GOOD)
        n = []
        counting = lambda c: (n.append(1), pd.probe(c))[1]
        self.detect(exe, probe_fn=counting)
        self.detect(exe, probe_fn=counting)
        self.assertEqual(len(n), 1)
        st = os.stat(exe)
        os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
        self.detect(exe, probe_fn=counting)
        self.assertEqual(len(n), 2)

    @unittest.skipIf(os.name == 'nt', 'HANA_PYMOL must name a program; the fake is a #! script')
    def test_launcher_remembers_a_good_pymol(self):
        exe = fake_pymol(os.path.join(self.tmp, 'pymol'), GOOD)
        n = []
        counting = lambda c: (n.append(1), pd.probe(c))[1]
        with mock.patch.object(hl, 'STATE_PATH', os.path.join(self.tmp, 'state.json')), \
                mock.patch.dict(os.environ, {'HANA_PYMOL': exe}):
            hl.forget()
            self.assertEqual(hl.detect_pymol(probe_fn=counting)['command'], [exe])
            hl.forget()                       # a new HANA session
            self.assertEqual(hl.detect_pymol(probe_fn=counting)['status'], pd.OK)
            self.assertEqual(len(n), 1)       # remembered, not probed again
            os.remove(exe)                    # PyMOL uninstalled
            hl.forget()
            r = hl.detect_pymol(probe_fn=counting)
            self.assertNotEqual(r['command'], [exe])   # found afresh, not remembered
            self.assertEqual(len(n), 2)
            hl.forget()

    @unittest.skipUnless(os.path.exists('/Applications/PyMOL.app') or shutil.which('pymol'),
                         'PyMOL is not installed')
    def test_real_pymol(self):
        r = pd.detect(force=True)
        self.assertEqual(r['status'], pd.OK, pd.report_lines(r))
        self.assertTrue(r['version'])


if __name__ == '__main__':
    unittest.main()
