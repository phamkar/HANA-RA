"""Add / edit dialogs.

A plain single-pair restraint is edited in fields (chain, residue, atom for
each side; d, d-, d+).  Any restraint - ambiguous, wildcarded, complex - can
be edited as Xplor-NIH text, which is parsed and validated before it is
accepted, so nothing is silently simplified.  For an ambiguous restraint the
field editor only changes d, d-, d+, leaving every alternative as written.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget)

from ..core import restraint_parser as rp
from ..core.restraint_model import build_assign, check_numbers


def _spin(value, lo=0.0, hi=100.0):
    s = QDoubleSpinBox()
    s.setDecimals(2)
    s.setRange(lo, hi)
    s.setSingleStep(0.1)
    s.setValue(value)
    s.setSuffix(' Å')
    return s


class AtomRow(QWidget):
    def __init__(self, chains, seg='', res='', name='', parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.seg = QComboBox()
        self.seg.setEditable(True)
        self.seg.addItems([''] + list(chains))
        self.seg.setCurrentText(seg or '')
        self.seg.setToolTip('segid / chain; leave empty for HANA\'s segid-less '
                            'convention (applied to each chain)')
        self.res = QLineEdit(str(res or ''))
        self.res.setPlaceholderText('residue')
        self.name = QLineEdit(name or '')
        self.name.setPlaceholderText('atom (HN, HA, HB#, CA ...)')
        for w, lab in ((self.seg, 'Chain'), (self.res, 'Residue'), (self.name, 'Atom')):
            lay.addWidget(QLabel(lab))
            lay.addWidget(w, 1)

    def value(self):
        return (self.seg.currentText().strip(), self.res.text().strip(),
                self.name.text().strip())


class RestraintDialog(QDialog):
    """mode: 'edit' or 'add'.  result_text holds the accepted assignment."""

    def __init__(self, parent, chains, restraint=None, files=(), default_file='',
                 measured=None, title='Edit restraint'):
        super().__init__(parent)
        self.setWindowTitle(title)
        from .layout import fit_dialog
        fit_dialog(self, (640, 440), (480, 320))
        self.restraint = restraint
        self.result_text = ''
        self.result_file = ''
        self.result_bounds = None
        lay = QVBoxLayout(self)

        if restraint is not None:
            head = QLabel(f'<b>{restraint.uid}</b> &nbsp; from {restraint.source_name}'
                          + (f', line {restraint.line}' if restraint.line else ''))
            lay.addWidget(head)
        if measured is not None:
            lay.addWidget(QLabel(f'Measured in the loaded structure: '
                                 f'<b>{measured:.2f} Å</b> (the structure is not '
                                 'changed by editing restraints)'))
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)

        # --- fields -----------------------------------------------------
        fields = QWidget()
        form = QFormLayout(fields)
        pair = restraint.simple_pair() if restraint is not None else (('A', '', ''), ('B', '', ''))
        self.ambiguous = restraint is not None and pair is None
        if not self.ambiguous:
            (s1, r1, n1), (s2, r2, n2) = pair
            self.atom1 = AtomRow(chains, s1 or '', r1, n1)
            self.atom2 = AtomRow(chains, s2 or '', r2, n2)
            form.addRow('Atom 1', self.atom1)
            form.addRow('Atom 2', self.atom2)
        else:
            note = QLabel('This restraint has an ambiguous or complex atom '
                          'selection. Its distances can be edited here; every '
                          'alternative assignment is kept exactly as written. '
                          'To change the atoms, use the "Xplor-NIH text" tab.')
            note.setWordWrap(True)
            note.setObjectName('hint')
            form.addRow(note)
        t, m, p = ((restraint.target, restraint.dminus, restraint.dplus)
                   if restraint is not None and restraint.target is not None
                   else (4.0, 2.2, 2.0))
        self.target, self.dminus, self.dplus = _spin(t, 0.01), _spin(m), _spin(p)
        row = QGridLayout()
        for k, (lab, w) in enumerate((('d (target)', self.target), ('d−', self.dminus),
                                      ('d+', self.dplus))):
            row.addWidget(QLabel(lab), 0, 2 * k)
            row.addWidget(w, 0, 2 * k + 1)
        form.addRow('Distance', row)
        self.interval = QLabel()
        self.interval.setObjectName('hint')
        form.addRow('', self.interval)
        for w in (self.target, self.dminus, self.dplus):
            w.valueChanged.connect(self._update_interval)
        self._update_interval()
        if files:
            self.file_box = QComboBox()
            self.file_box.addItems(list(files))
            if default_file in files:
                self.file_box.setCurrentText(default_file)
            self.file_box.setToolTip('The table this restraint is exported with. '
                                     'Restraint categories are never merged without '
                                     'your choice.')
            form.addRow('Add to table', self.file_box)
        else:
            self.file_box = None
        self.tabs.addTab(fields, 'Fields')

        # --- text -------------------------------------------------------
        textw = QWidget()
        tl = QVBoxLayout(textw)
        self.text = QPlainTextEdit(restraint.text if restraint is not None else
                                   'assign (segid A and resid 1 and name HA) '
                                   '(segid B and resid 1 and name HA) 4.0 2.2 2.0')
        self.text.setMinimumHeight(90)
        tl.addWidget(QLabel('Any Xplor-NIH assign statement (ambiguous "or" clauses, '
                            'wildcards and comments allowed). It is parsed and '
                            'checked before it is accepted.'))
        tl.addWidget(self.text)
        self.tabs.addTab(textw, 'Xplor-NIH text')
        if restraint is not None and restraint.target is None:
            self.tabs.setCurrentIndex(1)
            fields.setEnabled(False)

        self.error = QLabel()
        self.error.setObjectName('warning')
        self.error.setWordWrap(True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _update_interval(self):
        lo = max(0.0, self.target.value() - self.dminus.value())
        hi = self.target.value() + self.dplus.value()
        self.interval.setText(f'allowed interval: {lo:.2f} – {hi:.2f} Å')

    def _accept(self):
        self.result_file = self.file_box.currentText() if self.file_box else ''
        if self.tabs.currentIndex() == 1:
            text = self.text.toPlainText().strip()
            try:
                rec = rp.parse_assignment(text)
            except ValueError as exc:
                self.error.setText(f'Not accepted: {exc}')
                return
            if self.restraint is None and rec.kind != 'distance':
                self.error.setText('A new restraint must be a distance restraint '
                                   '(two selections, then d, d-, d+).')
                return
            self.result_text = text
            self.accept()
            return
        err = check_numbers(self.target.value(), self.dminus.value(), self.dplus.value())
        if err:
            self.error.setText(err)
            return
        self.result_bounds = (self.target.value(), self.dminus.value(), self.dplus.value())
        if self.ambiguous:
            self.result_text = ''
            self.accept()
            return
        a, b = self.atom1.value(), self.atom2.value()
        if not (a[1] and a[2] and b[1] and b[2]):
            self.error.setText('Each atom needs a residue number and an atom name.')
            return
        comment = ''
        if self.restraint is not None:
            from ..core.restraint_model import trailing_comment
            comment = trailing_comment(self.restraint.text)
        self.result_text = build_assign(a, b, *self.result_bounds, comment)
        try:
            rp.parse_assignment(self.result_text)
        except ValueError as exc:
            self.error.setText(f'Not accepted: {exc}')
            return
        self.accept()
