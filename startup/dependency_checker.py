"""Check HANA Restraint Studio's requirements in a Python environment.

``requirements.txt`` (beside the studio) is the only list of packages.  This
module reads it, and - run *by the interpreter that will execute the studio* -
reports whether each requirement is installed at a satisfying version and
actually imports.  Version checks, not just imports: an old scipy that
imports fine is still reported as incompatible.

Standard library only, Python 3.6+, so it works before any of the studio's
packages exist::

    /path/to/python dependency_checker.py --requirements requirements.txt

prints one JSON report.  HANA runs it that way (dependency_installer.check)
so the answer is always about the right environment.

requirements.txt syntax understood here: ordinary pip lines
``name[extras] <op> version, <op> version  # comment``, plus three
comment directives that pip ignores:

    # hana: python >= 3.9                      (whole file)
    pkg>=1.0   # import: module.to.try         (import used to verify)
    pkg>=1.0   # also: OtherDistName           (another distribution that
                                                 provides the same package)
"""
import json
import os
import re
import sys

OPS = ('===', '~=', '==', '!=', '<=', '>=', '<', '>')
_LINE = re.compile(r'^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*?)\s*$')


class RequirementError(ValueError):
    pass


def _directives(comment):
    out = {}
    for m in re.finditer(r'\b(import|also)\s*:\s*([A-Za-z0-9_.\-]+(?:\s*,\s*[A-Za-z0-9_.\-]+)*)',
                         comment):
        out[m.group(1)] = [v.strip() for v in m.group(2).split(',') if v.strip()]
    return out


def parse_specifier(text):
    """'>=1.2, <2' -> [('>=', '1.2'), ('<', '2')]"""
    out = []
    text = text.strip()
    if not text:
        return out
    for part in text.split(','):
        part = part.strip()
        for op in OPS:
            if part.startswith(op):
                ver = part[len(op):].strip()
                if not ver or not re.match(r'^[0-9A-Za-z.*+!_-]+$', ver):
                    raise RequirementError('bad version in "%s"' % part)
                out.append((op, ver))
                break
        else:
            raise RequirementError('cannot read "%s"' % part)
    return out


def parse_requirements(path):
    """(requirements, python_specifier) from requirements.txt.

    Each requirement is a dict: name, spec [(op, version)], imports, also, line.
    Raises RequirementError for a missing or unreadable file.
    """
    try:
        with open(path, encoding='utf-8') as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        raise RequirementError('cannot read %s: %s' % (path, exc))
    reqs, python_spec = [], []
    for n, raw in enumerate(lines, start=1):
        code, _, comment = raw.partition('#')
        m = re.match(r'\s*hana\s*:\s*python\s*([<>=!~].*?)\s*$', comment)
        if not code.strip():
            if m:
                python_spec = parse_specifier(m.group(1))
            continue
        if code.strip().startswith('-'):
            raise RequirementError('line %d: pip options (%s) are not supported here'
                                   % (n, code.strip()))
        if ';' in code:
            raise RequirementError('line %d: environment markers are not supported' % n)
        lm = _LINE.match(code)
        if not lm:
            raise RequirementError('line %d: cannot read "%s"' % (n, code.strip()))
        name, _extras, rest = lm.groups()
        try:
            spec = parse_specifier(rest)
        except RequirementError as exc:
            raise RequirementError('line %d: %s' % (n, exc))
        d = _directives(comment)
        reqs.append({'name': name, 'spec': spec,
                     'imports': d.get('import') or [name.replace('-', '_')],
                     'also': d.get('also', []), 'line': raw.strip()})
    if not reqs:
        raise RequirementError('%s lists no packages' % path)
    return reqs, python_spec


# ---------------------------------------------------------------------------
# versions (PEP 440, the parts that occur in practice)
# ---------------------------------------------------------------------------

_VER = re.compile(r'^\s*v?(?:(\d+)!)?(\d+(?:\.\d+)*)'
                  r'(?:[-_.]?(a|b|c|rc|alpha|beta|pre|preview)[-_.]?(\d*))?'
                  r'(?:(?:-(\d+))|(?:[-_.]?(post|rev|r)[-_.]?(\d*)))?'
                  r'(?:[-_.]?(dev)[-_.]?(\d*))?(?:\+.*)?\s*$', re.I)


def parse_version(text):
    """A sortable key; unknown formats sort as the numbers they start with."""
    m = _VER.match(text or '')
    if not m:
        nums = [int(x) for x in re.findall(r'\d+', text or '')[:4]] or [0]
        return (0, tuple(nums), (2, 0), (0, 0), (1, 0))
    epoch, rel, pre_l, pre_n, post_n1, post_l, post_n2, dev_l, dev_n = m.groups()
    release = tuple(int(x) for x in rel.split('.'))
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    if pre_l:
        order = {'a': 0, 'alpha': 0, 'b': 1, 'beta': 1}.get(pre_l.lower(), 2)
        pre = (0, order, int(pre_n or 0))
    elif dev_l and not (post_n1 or post_l):
        pre = (-1, 0, 0)          # 1.0.dev1 sorts before 1.0a1
    else:
        pre = (1, 0, 0)
    post = (1, int(post_n1 or post_n2 or 0)) if (post_n1 or post_l) else (0, 0)
    dev = (0, int(dev_n or 0)) if dev_l else (1, 0)
    return (int(epoch or 0), release, pre, post, dev)


def _release(text):
    m = re.match(r'^\s*v?(?:\d+!)?(\d+(?:\.\d+)*)', text or '')
    return [int(x) for x in m.group(1).split('.')] if m else []


def satisfies(version, spec):
    """True when *version* meets every (op, wanted) in *spec*."""
    if version is None:
        return False
    have = parse_version(version)
    for op, want in spec:
        if op == '===':
            ok = version.strip() == want
        elif '*' in want and op in ('==', '!='):
            prefix = _release(want.replace('.*', ''))
            ok = _release(version)[:len(prefix)] == prefix
            ok = ok if op == '==' else not ok
        elif op == '~=':
            parts = _release(want)
            if len(parts) < 2:
                return False
            ok = have >= parse_version(want) and _release(version)[:len(parts) - 1] == parts[:-1]
        else:
            w = parse_version(want)
            ok = {'==': have == w, '!=': have != w, '>=': have >= w,
                  '<=': have <= w, '>': have > w, '<': have < w}[op]
        if not ok:
            return False
    return True


def spec_text(spec):
    return ', '.join(op + v for op, v in spec)


# ---------------------------------------------------------------------------
# the check, in the running interpreter
# ---------------------------------------------------------------------------

def _dist_version(name):
    try:
        from importlib import metadata
    except ImportError:              # Python < 3.8
        try:
            import importlib_metadata as metadata
        except ImportError:
            metadata = None
    if metadata is not None:
        try:
            return metadata.version(name)
        except Exception:
            return None
    try:
        import pkg_resources
        return pkg_resources.get_distribution(name).version
    except Exception:
        return None


def _try_import(module):
    import importlib
    try:
        importlib.import_module(module)
        return ''
    except Exception as exc:         # a broken install raises all sorts
        return '%s: %s' % (type(exc).__name__, exc)


def check_requirement(req, version_of=_dist_version, importer=_try_import):
    installed, dist = None, req['name']
    for name in [req['name']] + req['also']:
        v = version_of(name)
        if v is not None:
            installed, dist = v, name
            break
    out = {'name': req['name'], 'spec': spec_text(req['spec']), 'installed': installed,
           'distribution': dist, 'ok': False, 'problem': '', 'detail': ''}
    if installed is None:
        out['problem'] = 'missing'
        out['detail'] = '%s is not installed' % req['name']
        return out
    if not satisfies(installed, req['spec']):
        out['problem'] = 'version'
        out['detail'] = '%s %s is installed; %s is required' % (
            dist, installed, spec_text(req['spec']))
        return out
    for module in req['imports']:
        err = importer(module)
        if err:
            out['problem'] = 'import'
            out['detail'] = '%s %s is installed but "import %s" fails (%s)' % (
                dist, installed, module, err[:200])
            return out
    out['ok'] = True
    return out


def environment_facts():
    """Where this interpreter installs, and whether pip may write there."""
    import sysconfig
    paths = sysconfig.get_paths()
    site_dirs = []
    for key in ('purelib', 'platlib'):
        p = paths.get(key)
        if p and p not in site_dirs:
            site_dirs.append(p)
    in_venv = sys.prefix != getattr(sys, 'base_prefix', sys.prefix) or hasattr(sys, 'real_prefix')
    marker = os.path.join(paths.get('stdlib', ''), 'EXTERNALLY-MANAGED')
    externally_managed = (not in_venv) and os.path.isfile(marker)
    writable = all(os.access(d if os.path.isdir(d) else os.path.dirname(d), os.W_OK)
                   for d in site_dirs) if site_dirs else False
    try:
        import pip
        pip_version = pip.__version__
    except Exception:
        pip_version = None
    return {
        'python': sys.executable,
        'python_version': '%d.%d.%d' % sys.version_info[:3],
        'prefix': sys.prefix,
        'in_venv': bool(in_venv),
        'conda': os.path.isdir(os.path.join(sys.prefix, 'conda-meta')),
        'site_dirs': site_dirs,
        'writable': bool(writable),
        'externally_managed': bool(externally_managed),
        'pip': pip_version,
    }


def check(requirements_path, version_of=_dist_version, importer=_try_import):
    """The full report for this interpreter (a JSON-serialisable dict)."""
    report = environment_facts()
    report['requirements'] = requirements_path
    try:
        reqs, python_spec = parse_requirements(requirements_path)
    except RequirementError as exc:
        report.update(ok=False, error='requirements', detail=str(exc), results=[],
                      python_ok=True, python_required='')
        return report
    py = report['python_version']
    report['python_required'] = spec_text(python_spec)
    report['python_ok'] = satisfies(py, python_spec) if python_spec else True
    report['results'] = [check_requirement(r, version_of, importer) for r in reqs]
    report['ok'] = report['python_ok'] and all(r['ok'] for r in report['results'])
    report['error'] = '' if report['python_ok'] else 'python'
    report['detail'] = '' if report['python_ok'] else (
        'Python %s is too old; Restraint Studio needs Python %s'
        % (py, report['python_required']))
    return report


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--requirements', required=True)
    args = ap.parse_args(argv)
    print('HRS_DEPENDENCY_REPORT ' + json.dumps(check(args.requirements)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
