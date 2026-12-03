"""Validate, then export the modified tables and the change report."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout)

from ..core import restraint_exporter as ex


class ExportDialog(QDialog):
    def __init__(self, parent, session, file_keys, mono='Menlo'):
        super().__init__(parent)
        self.setWindowTitle('Export Modified Restraints')
        from .layout import fit_dialog
        fit_dialog(self, (820, 620), (560, 420))
        self.session = session
        self.done_results = None
        lay = QVBoxLayout(self)
        job = session.scan.job_dir if session.scan else os.path.dirname(session.structure_path)
        top = QHBoxLayout()
        top.addWidget(QLabel('Output folder'))
        self.folder = QLineEdit(ex.default_export_dir(job))
        self.folder.setToolTip('Not inside HANA_Best_Results: HANA deletes and rebuilds '
                               'that folder at the end of every run.')
        top.addWidget(self.folder, 1)
        b = QPushButton('Choose…')
        b.clicked.connect(self._choose_folder)
        top.addWidget(b)
        lay.addLayout(top)

        box = QGroupBox('TABLES TO EXPORT (each source file is written separately)')
        self.grid = QGridLayout(box)
        self.rows = []
        groups = ex.restraints_by_file(session)
        for k, key in enumerate(file_keys):
            info = session.tables.get(key)
            label = info.label if info else '(new table of added restraints)'
            rs = groups.get(key, [])
            n_mod = sum(1 for r in rs if r.modified and not (r.added and r.removed))
            chk = QCheckBox(f'{label}   ({n_mod} change(s); {info.category if info else "added"})')
            chk.setChecked(True)
            out = QLineEdit(os.path.basename(ex.versioned_path(self.folder.text(),
                                                               label if info else 'added_restraints.tbl')))
            self.grid.addWidget(chk, k, 0)
            self.grid.addWidget(out, k, 1)
            self.rows.append((key, chk, out))
        lay.addWidget(box)

        opts = QGroupBox('OPTIONS')
        ol = QGridLayout(opts)
        self.comment = QRadioButton('Disabled restraints: keep as "!HRS-DISABLED" comments '
                                    '(inactive; restored as disabled when re-opened here)')
        self.comment.setChecked(True)
        self.omit = QRadioButton('Disabled restraints: omit from the file')
        ol.addWidget(self.comment, 0, 0, 1, 2)
        ol.addWidget(self.omit, 1, 0, 1, 2)
        self.annotate = QCheckBox('Write the original of each edited restraint above it '
                                  'as a "!HRS-WAS" comment')
        self.annotate.setChecked(True)
        ol.addWidget(self.annotate, 2, 0, 1, 2)
        self.report = QCheckBox('Write the modification history (JSON + CSV)')
        self.report.setChecked(True)
        ol.addWidget(self.report, 3, 0, 1, 2)
        self.newjob = QCheckBox('Also prepare a new HANA job folder that uses these tables '
                                '(copy of Initial_Files; the original job is not touched)')
        ol.addWidget(self.newjob, 4, 0, 1, 2)
        lay.addWidget(opts)

        lay.addWidget(QLabel('<b>Validation report</b>'))
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet(f'font-family: "{mono}"; font-size: 12px;')
        lay.addWidget(self.text, 1)
        self.ack = QCheckBox('I have reviewed the warnings above')
        self.ack.setVisible(False)
        lay.addWidget(self.ack)
        row = QHBoxLayout()
        row.addStretch(1)
        self.validate_button = QPushButton('Validate')
        self.validate_button.clicked.connect(self.validate)
        row.addWidget(self.validate_button)
        self.export_button = QPushButton('Export')
        self.export_button.setObjectName('primary')
        self.export_button.clicked.connect(self.export)
        row.addWidget(self.export_button)
        close = QPushButton('Close')
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)
        self.report_obj = None
        self.validate()

    def _choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, 'Output folder', self.folder.text())
        if d:
            self.folder.setText(d)
            for key, chk, out in self.rows:
                info = self.session.tables.get(key)
                out.setText(os.path.basename(ex.versioned_path(
                    d, info.label if info else 'added_restraints.tbl')))

    def chosen(self):
        return [(key, os.path.join(self.folder.text(), out.text().strip()))
                for key, chk, out in self.rows if chk.isChecked() and out.text().strip()]

    def validate(self):
        plan = self.chosen()
        rep = ex.validate(self.session, [k for k, _ in plan])
        problems = []
        sources = {os.path.abspath(k) for k in self.session.tables}
        for key, path in plan:
            if not path.endswith('.tbl'):
                rep.add('warning', '', f'{os.path.basename(path)} does not end in .tbl')
            if os.path.abspath(path) in sources:
                rep.add('error', '', f'{path} is an original table; originals are never '
                        'overwritten - choose another name')
            elif os.path.exists(path):
                rep.add('warning', '', f'{os.path.basename(path)} exists and will be replaced')
        self.report_obj = rep
        self.text.setPlainText(rep.as_text() + '\n' + '\n'.join(problems))
        self.ack.setVisible(bool(rep.warnings))
        self.export_button.setEnabled(rep.ok)
        return rep

    def export(self):
        rep = self.validate()
        if not rep.ok:
            return
        if rep.warnings and not self.ack.isChecked():
            QMessageBox.information(self, 'Export', 'Please review the warnings and tick '
                                    '"I have reviewed the warnings" first.')
            return
        plan = self.chosen()
        if not plan:
            return
        try:
            results = ex.export(self.session, plan,
                                disabled_mode='comment' if self.comment.isChecked() else 'omit',
                                annotate=self.annotate.isChecked())
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, 'Export failed', str(exc))
            return
        lines = ['Exported:']
        for res in results:
            ck = res['check']
            lines.append(f'  {res["path"]}')
            lines.append(f'     read back: {ck["active"]} active, '
                         f'{ck["disabled_commented"]} disabled (commented); '
                         + ('OK' if not ck['problems'] else 'PROBLEM: ' + '; '.join(ck['problems'])))
        if self.report.isChecked():
            j, c = ex.write_history(self.session, results, self.folder.text())
            lines += ['', 'Modification history:', f'  {j}', f'  {c}']
        if self.newjob.isChecked():
            try:
                dest, placed, skipped = ex.prepare_job_folder(self.session, results)
                lines += ['', f'New HANA job folder: {dest}']
                lines += [f'  {b}  <-  {os.path.basename(a)}' for a, b in placed]
                lines += [f'  not placed: {os.path.basename(a)} ({why})' for a, why in skipped]
                lines += ['  In HANA: set the working directory to this folder and press Run HANA.']
            except (OSError, ValueError) as exc:
                lines += ['', f'New job folder not prepared: {exc}']
        lines += ['', 'The original restraint files were not changed.',
                  'To use an exported table in HANA: Import Files Manually → '
                  '"NOE Restraints" → Choose (HANA copies it in as noe.tbl and '
                  'keeps the previous one as noe.tbl.orig).']
        self.text.setPlainText('\n'.join(lines))
        self.done_results = results
        self.export_button.setEnabled(False)
