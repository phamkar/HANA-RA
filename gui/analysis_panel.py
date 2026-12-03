"""The Interface Analysis tab: statistics, before/after comparison, settings and
the approximate sensitivity screen."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import xplor_selection as xs

CARDS = [('active', 'Active'), ('resolvable', 'Resolvable'), ('satisfied', 'Satisfied'),
         ('violated', 'Violated'), ('violation_pct', 'Violated %'),
         ('mean_violation', 'Mean viol. Å'), ('max_violation', 'Max viol. Å'),
         ('interchain', 'Interchain'), ('interface_residues', 'Interface res.'),
         ('unresolved', 'Unresolved'), ('unsupported', 'Unsupported'),
         ('disabled', 'Disabled')]

COMPARE = [('active', 'Active restraints'), ('resolvable', 'Resolvable'),
           ('satisfied', 'Satisfied'), ('violated', 'Violated'),
           ('violation_pct', 'Violated (%)'), ('mean_violation', 'Mean violation (Å)'),
           ('mean_violation_violated', 'Mean violation of violated (Å)'),
           ('max_violation', 'Max violation (Å)'), ('sum_violation', 'Summed violation (Å)'),
           ('interchain', 'Interchain restraints'), ('mixed', 'Intra/inter ambiguous'),
           ('interface_residues', 'Interface residues covered'),
           ('unresolved', 'Unresolved'), ('disabled', 'Disabled')]

FLOATS = {'violation_pct', 'mean_violation', 'mean_violation_violated',
          'max_violation', 'sum_violation'}


def _fmt(k, v):
    if v is None:
        return '—'
    return f'{v:.2f}' if k in FLOATS else str(int(v))


class StatCard(QFrame):
    def __init__(self, label, parent=None):
        super().__init__(parent)
        self.setObjectName('card')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(0)
        self.value = QLabel('—')
        self.value.setObjectName('cardvalue')
        self.value.setAlignment(Qt.AlignCenter)
        cap = QLabel(label)
        cap.setObjectName('cardlabel')
        cap.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.value)
        lay.addWidget(cap)


class AnalysisPanel(QWidget):
    """The Interface Analysis page: statistics, the before/after comparison,
    the analysis settings and the (approximate) sensitivity screen.

    Meant to sit in a scroll area; nothing in it needs more than ~560 px of
    width.  The message log (``log``) is created here but placed by the main
    window, on the Structure Overview tab.
    """
    view_violations = Signal()
    view_interface = Signal()
    preview_requested = Signal()
    reset_requested = Signal()
    export_requested = Signal()
    settings_changed = Signal(dict)
    sensitivity_requested = Signal(int)
    compare_requested = Signal()
    sensitivity_row = Signal(str)
    mapping_requested = Signal()
    reveal = Signal(QWidget)          # ask the surrounding scroll area to show a widget

    COLUMNS = 4                       # statistic cards per row

    def __init__(self, parent=None):
        super().__init__(parent)
        from .layout import Collapsible
        self._building = True
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(8)

        # ---- statistics ---------------------------------------------------
        grid = QGridLayout()
        grid.setSpacing(6)
        self.cards = {}
        for k, (key, label) in enumerate(CARDS):
            card = StatCard(label)
            self.cards[key] = card
            grid.addWidget(card, k // self.COLUMNS, k % self.COLUMNS)
        outer.addLayout(grid)

        # ---- actions ---------------------------------------------------------
        row = QHBoxLayout()
        b1 = QPushButton('View Violations')
        b1.setToolTip('Show violated restraints, largest first, in the Restraint Explorer')
        b1.clicked.connect(self.view_violations.emit)
        b2 = QPushButton('Interfacial Only')
        b2.setToolTip('Show only restraints joining the two chains, in the Restraint Explorer')
        b2.clicked.connect(self.view_interface.emit)
        b4 = QPushButton('Rigid-body Preview (approx.)')
        b4.setToolTip('Approximate geometric preview: chain B moved as a rigid body to '
                      'fit the active interchain restraints. NOT an Xplor-NIH calculation.')
        b4.clicked.connect(self.preview_requested.emit)
        for b in (b1, b2, b4):
            row.addWidget(b)
        row.addStretch(1)
        outer.addLayout(row)

        # ---- before / after ---------------------------------------------------
        self.compare = QTableWidget(len(COMPARE), 5)
        self.compare.setHorizontalHeaderLabels(['Metric', 'As loaded', 'Modified',
                                                '\u0394', 'Preview (approx.)'])
        self.compare.verticalHeader().setVisible(False)
        self.compare.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.compare.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.compare.verticalHeader().setDefaultSectionSize(20)
        self.compare.setAlternatingRowColors(True)
        self.compare.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.compare.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # all rows visible: the page scrolls, not this table
        self.compare.setFixedHeight(20 * len(COMPARE) + 30)
        for k, (_, label) in enumerate(COMPARE):
            self.compare.setItem(k, 0, QTableWidgetItem(label))
        outer.addWidget(self.compare)
        self.note = QLabel('Editing restraints re-evaluates them on the loaded '
                           'structure; atomic coordinates never change. Only a new '
                           'HANA/Xplor-NIH calculation with the exported tables '
                           'produces a new structure.')
        self.note.setObjectName('hint')
        self.note.setWordWrap(True)
        outer.addWidget(self.note)

        # ---- settings (collapsible) ---------------------------------------
        sw = QWidget()
        sg = QGridLayout(sw)
        sg.setContentsMargins(8, 2, 8, 6)
        sg.addWidget(QLabel('Violated if >'), 0, 0)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.0, 10.0)
        self.threshold.setSingleStep(0.1)
        self.threshold.setValue(0.5)
        self.threshold.setSuffix(' \u00c5')
        self.threshold.setToolTip('HANA\'s final report counts distance violations > 0.5 \u00c5')
        sg.addWidget(self.threshold, 0, 1)
        sg.addWidget(QLabel('No segid'), 1, 0)
        self.segidless = QComboBox()
        self.segidless.addItem('HANA: one copy per chain', 'hana_copies')
        self.segidless.addItem('Xplor literal: spans both chains', 'literal')
        self.segidless.setToolTip('How a selection without segid (HANA\'s monomer tables) '
                                  'is applied to the dimer.\nHANA duplicates it onto chain A '
                                  'and chain B (HANA_Xplor.expand_dimer_tbl_content).')
        sg.addWidget(self.segidless, 1, 1)
        sg.addWidget(QLabel('Name mismatch'), 2, 0)
        self.methylene = QComboBox()
        for mode in xs.METHYLENE_MODES:
            self.methylene.addItem(mode, mode)
            self.methylene.setItemData(self.methylene.count() - 1,
                                       xs.METHYLENE_LABELS[mode], Qt.ToolTipRole)
        self.methylene.setToolTip('Used only when an atom name in a restraint does not '
                                  'exist in the structure (e.g. Xplor HB1/HB2 vs IUPAC '
                                  'HB2/HB3). Every restraint resolved this way is flagged.')
        sg.addWidget(self.methylene, 2, 1)
        sg.addWidget(QLabel('Averaging'), 3, 0)
        self.averaging = QComboBox()
        self.averaging.addItem('sum (r\u207b\u2076, Xplor default)', 'sum')
        self.averaging.addItem('center', 'center')
        sg.addWidget(self.averaging, 3, 1)
        self.mapping = QPushButton('Chain Mapping\u2026')
        self.mapping.setToolTip("Map restraint segids onto the structure's chain IDs "
                                'when they differ (the files are not changed)')
        self.mapping.clicked.connect(self.mapping_requested.emit)
        sg.addWidget(self.mapping, 4, 0, 1, 2)
        sg.setColumnStretch(2, 1)
        for w in (self.threshold,):
            w.valueChanged.connect(self._settings)
        for w in (self.segidless, self.methylene, self.averaging):
            w.currentIndexChanged.connect(self._settings)
        self.settings_section = Collapsible('Analysis settings', sw, expanded=False)
        self.settings_section.set_summary('violation threshold, segid-less tables, '
                                          'atom names, averaging, chain mapping')
        outer.addWidget(self.settings_section)

        # ---- sensitivity (collapsible) -------------------------------------
        sp = QWidget()
        sl = QVBoxLayout(sp)
        sl.setContentsMargins(8, 2, 8, 6)
        expl = QLabel(
            '<b>Geometric sensitivity screen \u2014 not a structure recalculation.</b> '
            'Both monomers are held rigid; chain B\'s pose is re-fitted to the active '
            'interchain restraints with each one left out in turn (least squares on '
            'interval violations + interchain clash repulsion + a prior on the starting '
            'pose). <i>Pose change</i> is the C\u03b1 RMSD of chain B between the fit with '
            'all restraints and the fit without this one; the <i>held-out</i> columns '
            'show whether the remaining restraints alone satisfy it. A large pose change '
            'means the placement depends on that restraint; it does not show that the '
            'restraint is right or wrong.')
        expl.setWordWrap(True)
        sl.addWidget(expl)
        row = QHBoxLayout()
        row.addWidget(QLabel('Screen'))
        self.max_terms = QSpinBox()
        self.max_terms.setRange(1, 2000)
        self.max_terms.setValue(30)
        self.max_terms.setToolTip('How many interchain restraints to screen, most violated first')
        row.addWidget(self.max_terms)
        self.run_loo = QPushButton('Run Leave-one-out')
        self.run_loo.setObjectName('primary')
        self.run_loo.clicked.connect(lambda: self.sensitivity_requested.emit(self.max_terms.value()))
        row.addWidget(self.run_loo)
        self.run_cmp = QPushButton('Compare Fits')
        self.run_cmp.setToolTip('Fit with the restraints as loaded and with the modified '
                                'set, and report how far apart the two poses are')
        self.run_cmp.clicked.connect(self.compare_requested.emit)
        row.addWidget(self.run_cmp)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        row.addWidget(self.progress, 1)
        sl.addLayout(row)
        self.compare_label = QLabel('')
        self.compare_label.setWordWrap(True)
        sl.addWidget(self.compare_label)
        self.loo = QTableWidget(0, 9)
        self.loo.setHorizontalHeaderLabels(['Restraint', 'Source', 'Interval \u00c5',
                                            'Model d \u00c5', 'Model viol. \u00c5',
                                            'Pose change \u00c5', 'Held-out d \u00c5',
                                            'Held-out viol. \u00c5', '\u0394 others viol. \u00c5'])
        self.loo.verticalHeader().setVisible(False)
        self.loo.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.loo.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.loo.setSortingEnabled(True)
        self.loo.setAlternatingRowColors(True)
        self.loo.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.loo.horizontalHeader().setDefaultSectionSize(96)
        self.loo.setFixedHeight(240)          # its own scrollbar, bounded height
        self.loo.itemSelectionChanged.connect(self._loo_selected)
        sl.addWidget(self.loo)
        self.sensitivity = Collapsible('Sensitivity analysis (approximate)', sp, expanded=False)
        self.sensitivity.set_summary('rigid-body leave-one-out screen of interchain restraints')
        outer.addWidget(self.sensitivity)
        outer.addStretch(1)

        # ---- messages (placed by the main window) ---------------------------
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self._building = False
        self._preview = None

    def show_sensitivity(self):
        self.sensitivity.set_expanded(True)
        self.reveal.emit(self.sensitivity)

    # ------------------------------------------------------------------
    def _settings(self, *_):
        if self._building:
            return
        self.settings_changed.emit({
            'violation_threshold': self.threshold.value(),
            'segidless_mode': self.segidless.currentData(),
            'methylene_mode': self.methylene.currentData(),
            'averaging': self.averaging.currentData(),
        })

    def set_settings(self, s):
        self._building = True
        self.threshold.setValue(s.violation_threshold)
        self.segidless.setCurrentIndex(self.segidless.findData(s.segidless_mode))
        self.methylene.setCurrentIndex(self.methylene.findData(s.methylene_mode))
        self.averaging.setCurrentIndex(self.averaging.findData(s.averaging))
        self._building = False

    def show_stats(self, before, after, preview=None):
        for key, card in self.cards.items():
            card.value.setText(_fmt(key, after.get(key)) if after else '—')
        if preview is not None:
            self._preview = preview
        pv = self._preview
        for k, (key, _) in enumerate(COMPARE):
            b = before.get(key) if before else None
            a = after.get(key) if after else None
            d = (a - b) if (a is not None and b is not None) else None
            vals = [_fmt(key, b), _fmt(key, a),
                    ('' if d is None else (('+' if d > 0 else '') + _fmt(key, d)) if d else '0'),
                    _fmt(key, pv.get(key)) if pv else '—']
            for col, v in enumerate(vals, start=1):
                it = QTableWidgetItem(v)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.compare.setItem(k, col, it)

    def clear_preview(self):
        self._preview = None

    def message(self, text):
        self.log.appendPlainText(text)

    def show_loo(self, rows):
        self.loo.setSortingEnabled(False)
        self.loo.setRowCount(len(rows))
        keys = ['uid', 'source', 'interval', 'distance_model', 'violation_model',
                'pose_change_A', 'held_out_distance', 'held_out_violation', 'others_sum_change']
        for i, row in enumerate(rows):
            for j, k in enumerate(keys):
                v = row.get(k)
                it = QTableWidgetItem()
                if isinstance(v, float):
                    it.setData(Qt.DisplayRole, round(v, 3))
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    it.setText('' if v is None else str(v))
                self.loo.setItem(i, j, it)
        self.loo.setSortingEnabled(True)
        self.loo.sortItems(5, Qt.DescendingOrder)

    def _loo_selected(self):
        items = self.loo.selectedItems()
        if items:
            uid = self.loo.item(items[0].row(), 0).text()
            self.sensitivity_row.emit(uid)
