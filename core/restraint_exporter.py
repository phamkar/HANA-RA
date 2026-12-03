"""Write edited restraint tables, validate them, and record what changed.

Export never touches the source file.  It rebuilds the table from the
parser's segments:

* unmodified records and all text between them are written byte for byte;
* an edited record is written as its new text, preceded (optionally) by the
  original as ``!HRS-WAS`` comment lines;
* a disabled record is written as ``!HRS-DISABLED`` comment lines - every
  line starts with ``!``, so neither Xplor-NIH nor any of HANA's own table
  readers (HANA_Functions.ReadRestraintBlocks, HANA_OpenMM.read_blocks,
  HANA_StereoSwap.read_noe_restraints, HANA_Xplor.expand_dimer_tbl_content)
  can take it for an active restraint - or omitted, if the user prefers;
* restraints added to this file are appended in a marked section.

Every comment block is preceded by a blank line: HANA_StereoSwap joins the
lines that follow an assign until the next blank line, and a comment directly
under an active restraint would otherwise be read as part of it.
"""
from __future__ import annotations

import csv
import datetime as _dt
import io
import json
import os
import re
import shutil
from dataclasses import dataclass, field

from . import restraint_parser as rp
from . import restraint_analysis as ra
from .restraint_model import check_numbers

CANONICAL_INPUTS = ('noe.tbl', 'aco.tbl', 'dist_ca.tbl', 'hbond.tbl')


@dataclass
class Issue:
    level: str       # 'error' | 'warning' | 'info'
    uid: str
    message: str


@dataclass
class ValidationReport:
    issues: list = field(default_factory=list)

    def add(self, level, uid, message):
        self.issues.append(Issue(level, uid, message))

    @property
    def errors(self):
        return [i for i in self.issues if i.level == 'error']

    @property
    def warnings(self):
        return [i for i in self.issues if i.level == 'warning']

    @property
    def ok(self):
        return not self.errors

    def as_text(self):
        out = []
        for level in ('error', 'warning', 'info'):
            items = [i for i in self.issues if i.level == level]
            if items:
                out.append(f'{level.upper()}S ({len(items)})')
                out.extend(f'  {i.uid + ": " if i.uid else ""}{i.message}' for i in items)
        return '\n'.join(out) or 'No problems found.'


def now_stamp():
    return _dt.datetime.now().replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# naming
# ---------------------------------------------------------------------------

def versioned_path(directory, source_name, suffix='_modified', ext='.tbl'):
    """noe.tbl -> noe_modified.tbl, then noe_modified_v2.tbl, _v3 ..."""
    stem = os.path.splitext(os.path.basename(source_name))[0]
    stem = re.sub(r'_modified(_v\d+)?$', '', stem)
    first = os.path.join(directory, f'{stem}{suffix}{ext}')
    if not os.path.exists(first):
        return first
    k = 2
    while os.path.exists(os.path.join(directory, f'{stem}{suffix}_v{k}{ext}')):
        k += 1
    return os.path.join(directory, f'{stem}{suffix}_v{k}{ext}')


def default_export_dir(job_dir):
    # Not inside HANA_Best_Results: HANA deletes and rebuilds that folder at
    # the end of every run.
    return os.path.join(job_dir, 'Restraint_Studio_Exports')


# ---------------------------------------------------------------------------
# selection of what to export
# ---------------------------------------------------------------------------

def restraints_by_file(session):
    out = {}
    for r in session.restraints.items:
        out.setdefault(r.file_key, []).append(r)
    return out


def modified_files(session):
    return [k for k, rs in restraints_by_file(session).items()
            if any(r.modified and not (r.added and r.removed) for r in rs)]


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------

def validate(session, file_keys):
    rep = ValidationReport()
    groups = restraints_by_file(session)
    seen_keys = {}
    from .session import canonical_key
    for r in session.restraints.items:
        if not r.removed and r.enabled:
            ck = canonical_key(r.rec)
            if ck and not r.added:
                seen_keys.setdefault(ck, r.uid)
    n_dis = 0
    for key in file_keys:
        for r in groups.get(key, []):
            if r.added and r.removed:
                continue
            if not r.enabled:
                n_dis += 1
            if not r.modified:
                continue
            if r.rec is None or r.rec.parse_status != 'ok':
                rep.add('error', r.uid, 'malformed assignment: ' +
                        (r.rec.parse_error if r.rec else 'cannot be read'))
                continue
            for s in r.rec.selections + [x for p in r.rec.or_pairs for x in p]:
                if not s.ok:
                    rep.add('error', r.uid, f'selection {s.text}: {s.error}')
            if r.kind == 'distance':
                err = check_numbers(r.target, r.dminus, r.dplus)
                if err:
                    rep.add('error', r.uid, err)
                elif r.target - r.dminus < 0:
                    rep.add('warning', r.uid, f'd - d- = {r.target - r.dminus:.2f} '
                            'Å < 0; Xplor treats the lower bound as 0')
            elif r.added:
                rep.add('error', r.uid, 'an added restraint must be a distance restraint')
            res = session.results.get(r.uid) or session.evaluate(r)
            if r.enabled and res.status == ra.STATUS_UNRESOLVED:
                rep.add('warning', r.uid, f'atoms not found in the loaded '
                        f'structure: {res.reason}')
            if res.status == ra.STATUS_UNSUPPORTED:
                rep.add('info', r.uid, f'not evaluated geometrically ({res.reason}); '
                        'exported as written')
            if r.added and r.enabled:
                ck = canonical_key(r.rec)
                if ck in seen_keys:
                    rep.add('warning', r.uid, f'identical to {seen_keys[ck]}')
        unsupported = [r for r in groups.get(key, []) if not r.modified and
                       session.status_of(r) in (ra.STATUS_UNSUPPORTED, ra.STATUS_UNPARSED)]
        if unsupported:
            rep.add('info', '', f'{os.path.basename(key) or "new file"}: '
                    f'{len(unsupported)} unsupported/unparsed record(s) are '
                    'written back unchanged')
    counted = [(r, session.results.get(r.uid)) for r in session.restraints.items
               if r.file_key in file_keys and not r.removed]
    for a, b in ra.conflicts([x for x, _ in counted], [y for _, y in counted]):
        rep.add('warning', b.uid, f'same atoms as {a.uid} but the intervals '
                f'[{a.lower:.2f}, {a.upper:.2f}] and [{b.lower:.2f}, {b.upper:.2f}] '
                'do not overlap')
    if n_dis:
        rep.add('info', '', f'{n_dis} disabled restraint(s) will NOT be active in '
                'the exported file(s)')
    return rep


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------

def _block(text):
    return '\n' + text + '\n'


def render(session, file_key, disabled_mode='comment', annotate=True,
           when=None, source_label=''):
    """The exported text of one table (or of the added-only new file '')."""
    when = when or now_stamp()
    rs = restraints_by_file(session).get(file_key, [])
    by_index = {r.record_index: r for r in rs if r.record_index is not None}
    added = [r for r in rs if r.added and not r.removed]
    n_edit = sum(1 for r in rs if not r.added and r.text != r.original_text)
    n_dis = sum(1 for r in rs if not r.removed and not r.enabled)
    n_res = sum(1 for r in rs if not r.added and r.enabled and not r.original_enabled)
    head = [f'! Exported by HANA Restraint Studio {when}',
            f'! Source: {source_label or file_key or "(new table)"} (left unchanged)',
            f'! {n_edit} edited, {n_dis} disabled, {n_res} re-enabled, '
            f'{len(added)} added.']
    if n_dis:
        head.append('! Disabled restraints are ' + (
            'commented out with "!HRS-DISABLED" and are NOT active.'
            if disabled_mode == 'comment' else 'omitted from this file.'))
    out = ['\n'.join(head) + '\n\n']
    info = session.tables.get(file_key)
    if info is not None and info.table is not None:
        table = info.table
        for kind, val in table.segments:
            if kind == 'text':
                out.append(val)
                continue
            rec = table.records[val]
            r = by_index.get(val)
            if r is None:
                out.append(rec.raw)
                continue
            same_text = r.text == r.original_text
            if same_text and r.enabled == r.original_enabled:
                out.append(rec.raw)          # byte for byte
                continue
            if r.enabled:
                if annotate and not same_text:
                    out.append(_block(rp.comment_out(r.original_text, rp.WAS_PREFIX)))
                out.append(r.text)
            else:
                if disabled_mode == 'comment':
                    out.append(_block(rp.comment_out(r.text, rp.DISABLED_PREFIX)))
                # omitted otherwise
    if added:
        out.append(f'\n\n! ---- {len(added)} restraint(s) added with HANA '
                   f'Restraint Studio ({when}) ----\n')
        for r in added:
            if r.enabled:
                out.append(r.text + '\n')
            elif disabled_mode == 'comment':
                out.append(_block(rp.comment_out(r.text, rp.DISABLED_PREFIX)))
    text = ''.join(out)
    if not text.endswith('\n'):
        text += '\n'
    return text


def self_check(session, file_key, text):
    """Re-parse exported *text*; confirm what is active is what should be."""
    table = rp.parse_text(text)
    active = [r for r in table.records if not r.disabled_in_file]
    disabled = [r for r in table.records if r.disabled_in_file]
    rs = [r for r in restraints_by_file(session).get(file_key, []) if not r.removed]
    want_active = [r for r in rs if r.enabled]
    want_disabled = [r for r in rs if not r.enabled]
    problems = []
    if len(active) != len(want_active):
        problems.append(f'{len(active)} active records read back, '
                        f'{len(want_active)} expected')
    else:
        for got, want in zip(active, want_active):
            if ' '.join(got.raw.split()) != ' '.join(want.text.split()):
                problems.append(f'{want.uid} reads back differently')
                break
    return {'active': len(active), 'disabled_commented': len(disabled),
            'expected_active': len(want_active),
            'expected_disabled': len(want_disabled), 'problems': problems}


def export(session, plan, disabled_mode='comment', annotate=True):
    """Write every (file_key, out_path) of *plan*; returns per-file results.

    Refuses to write over a source table.
    """
    when = now_stamp()
    sources = {os.path.abspath(k) for k in session.tables if k}
    results = []
    for file_key, out_path in plan:
        out_path = os.path.abspath(out_path)
        if out_path in sources:
            raise ValueError(f'{out_path} is a loaded source table; choose a '
                             'new file name (originals are never overwritten)')
        label = session.tables[file_key].label if file_key in session.tables else ''
        text = render(session, file_key, disabled_mode, annotate, when,
                      source_label=session.tables[file_key].path if file_key in session.tables else '')
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        tmp = out_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.replace(tmp, out_path)
        check = self_check(session, file_key, text)
        results.append({'file_key': file_key, 'label': label, 'path': out_path,
                        'time': when, 'check': check})
        for r in restraints_by_file(session).get(file_key, []):
            if r.modified:
                r.history.append({'time': when, 'action': 'exported',
                                  'exported_file': out_path,
                                  'before_text': r.text, 'after_text': r.text,
                                  'before_enabled': r.enabled,
                                  'after_enabled': r.enabled})
    return results


# ---------------------------------------------------------------------------
# reproducibility report
# ---------------------------------------------------------------------------

def change_type(r):
    if r.added:
        return 'added' if not r.removed else 'added then removed'
    parts = []
    if r.text != r.original_text:
        parts.append('edited')
    if r.enabled != r.original_enabled:
        parts.append('removed (disabled)' if not r.enabled else 're-enabled')
    return ' + '.join(parts) or 'unchanged'


def history_rows(session, exported):
    """One row per changed restraint."""
    out_for = {e['file_key']: e['path'] for e in exported}
    when = exported[0]['time'] if exported else now_stamp()
    rows = []
    for r in session.restraints.items:
        if not r.modified and not any(h['action'] != 'exported' for h in r.history):
            continue
        if r.file_key not in out_for:
            continue
        edits = [h for h in r.history if h['action'] != 'exported']
        info = session.tables.get(r.file_key)
        rows.append({
            'restraint_id': r.uid,
            'change': change_type(r),
            'source_file': info.label if info else '(new table)',
            'source_path': r.file_key,
            'source_line': r.line or '',
            'restraint_type': r.restraint_type,
            'provenance': r.provenance,
            'original_restraint': ' '.join(r.original_text.split()),
            'modified_restraint': ' '.join(r.text.split()) if not r.removed else '',
            'original_enabled': r.original_enabled,
            'exported_enabled': r.enabled and not r.removed,
            'original_target': _num(r.original_text, 0),
            'modified_target': r.target,
            'modified_lower': r.lower,
            'modified_upper': r.upper,
            'exported_file': out_for.get(r.file_key, ''),
            'first_modified': edits[0]['time'] if edits else '',
            'last_modified': edits[-1]['time'] if edits else '',
            'export_time': when,
            'history': edits,
        })
    return rows


def _num(text, k):
    from .restraint_model import reparse
    rec = reparse(text) if text else None
    if rec is None or rec.kind != 'distance' or len(rec.numbers) <= k:
        return None
    return rec.numbers[k].value


def write_history(session, exported, directory, stem='restraint_modifications'):
    rows = history_rows(session, exported)
    when = exported[0]['time'] if exported else now_stamp()
    tag = when.replace(':', '').replace('-', '')
    jpath = os.path.join(directory, f'{stem}_{tag}.json')
    cpath = os.path.join(directory, f'{stem}_{tag}.csv')
    meta = {
        'tool': 'HANA Restraint Studio',
        'export_time': when,
        'structure': session.structure_path,
        'structure_sha256': session.structure.sha256 if session.structure else '',
        'job_folder': session.scan.job_dir if session.scan else '',
        'settings': {
            'segidless_mode': session.settings.segidless_mode,
            'methylene_mode': session.settings.methylene_mode,
            'averaging': session.settings.averaging,
            'violation_threshold': session.settings.violation_threshold,
            'segid_map': session.settings.segid_map,
        },
        'exported_files': [{'source': e['file_key'], 'exported': e['path'],
                            'self_check': e['check']} for e in exported],
        'statistics_before': session.original_stats,
        'statistics_after': session.stats(),
        'changes': rows,
    }
    os.makedirs(directory, exist_ok=True)
    with open(jpath, 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, indent=2, default=str)
    fields = [k for k in (rows[0].keys() if rows else
                          ['restraint_id', 'change']) if k != 'history']
    with open(cpath, 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for row in rows:
            w.writerow(row)
    return jpath, cpath


# ---------------------------------------------------------------------------
# a new HANA job folder that uses the exported tables
# ---------------------------------------------------------------------------

def next_job_folder(job_dir, suffix='restraints'):
    base = job_dir.rstrip(os.sep)
    k = 1
    while os.path.exists(f'{base}_{suffix}_v{k}'):
        k += 1
    return f'{base}_{suffix}_v{k}'


def prepare_job_folder(session, exported, dest=None):
    """Copy the job's Initial_Files to a new job folder and put the exported
    tables in under the names HANA reads.  The original job is not touched.

    Returns (dest, placed, skipped) where *skipped* explains every exported
    table HANA has no input slot for.
    """
    job = session.scan.job_dir if session.scan else ''
    src_init = ''
    for cand in (os.path.join(job, 'Initial_Files'), os.path.join(job, 'Initial Files'),
                 os.path.join(session.scan.results_dir, 'Initial_Files')
                 if session.scan and session.scan.results_dir else ''):
        if cand and os.path.isdir(cand):
            src_init = cand
            break
    if not src_init:
        raise ValueError('the job folder has no Initial_Files to start from')
    dest = dest or next_job_folder(job)
    if os.path.exists(dest):
        raise ValueError(f'{dest} already exists')
    init = os.path.join(dest, 'Initial_Files')
    shutil.copytree(src_init, init)
    cfg = os.path.join(job, 'hana_config.json')
    if os.path.isfile(cfg):
        shutil.copy2(cfg, os.path.join(dest, 'hana_config.json'))
    placed, skipped = [], []
    for e in exported:
        src = e['file_key']
        name = os.path.basename(src)
        parent = os.path.basename(os.path.dirname(src))
        if name in CANONICAL_INPUTS and parent in ('Initial_Files', 'Initial Files'):
            target = os.path.join(init, name)
            if os.path.exists(target):
                shutil.copy2(target, target + '.orig')
            shutil.copy2(e['path'], target)
            placed.append((e['path'], target))
        else:
            skipped.append((e['path'], f'{name} is not one of the tables HANA '
                            f'reads from Initial_Files ({", ".join(CANONICAL_INPUTS)}); '
                            'HANA regenerates run-time tables itself'))
    with open(os.path.join(dest, 'RESTRAINT_STUDIO_PROVENANCE.txt'), 'w', encoding='utf-8') as fh:
        fh.write(f'Prepared by HANA Restraint Studio {now_stamp()}\n')
        fh.write(f'Copied from: {src_init}\n')
        fh.write(f'Structure analysed: {session.structure_path}\n\n')
        for a, b in placed:
            fh.write(f'{b}  <-  {a}\n')
        for a, why in skipped:
            fh.write(f'not placed: {a}  ({why})\n')
        fh.write('\nThe originals of replaced tables are kept beside them as '
                 '*.orig (HANA ignores that suffix).\nOpen this folder in HANA '
                 '(Working Directory) and press Run HANA.\n')
    return dest, placed, skipped
