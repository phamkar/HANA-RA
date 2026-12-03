"""Directory, structure and restraint-file selection (panel A)."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget)

from ..core import file_detector as fd


class DirectoryPanel(QWidget):
    scan_requested = Signal(str)
    structure_chosen = Signal(str)

    def __init__(self, logo='', linked=False, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 0)
        lay.setSpacing(4)
        # line 1: name, then the directory to analyse
        top = QHBoxLayout()
        top.setSpacing(6)
        if logo and os.path.isfile(logo):
            pm = QPixmap(logo)
            if not pm.isNull():
                img = QLabel()
                img.setPixmap(pm.scaledToHeight(26, Qt.SmoothTransformation))
                top.addWidget(img)
        title = QLabel('HANA-RA')
        title.setObjectName('title')
        title.setToolTip('HANA Restraint Analyzer')
        top.addWidget(title)
        self.mode = QLabel('opened from HANA' if linked else 'standalone')
        self.mode.setObjectName('subtitle')
        top.addWidget(self.mode)
        top.addSpacing(10)
        top.addWidget(QLabel('Directory'))
        self.path = QLineEdit()
        self.path.setPlaceholderText('a HANA job folder, its HANA_Best_Results, or any folder '
                                     'with a PDB and .tbl files')
        self.path.setMinimumWidth(160)
        self.path.returnPressed.connect(lambda: self.scan_requested.emit(self.path.text()))
        top.addWidget(self.path, 1)
        self.browse = QPushButton('Browse…')
        self.browse.setToolTip('Select a HANA directory')
        self.browse.clicked.connect(self._browse)
        top.addWidget(self.browse)
        self.scan_button = QPushButton('Scan')
        self.scan_button.setToolTip('Look for structures and restraint tables in this folder again')
        self.scan_button.clicked.connect(lambda: self.scan_requested.emit(self.path.text()))
        top.addWidget(self.scan_button)
        lay.addLayout(top)
        # line 2: the structure being analysed
        second = QHBoxLayout()
        second.setSpacing(6)
        second.addWidget(QLabel('Structure'))
        self.structure = QComboBox()
        self.structure.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.structure.setMinimumContentsLength(24)
        self.structure.activated.connect(self._structure_activated)
        second.addWidget(self.structure, 1)
        self.choose = QPushButton('Other PDB…')
        self.choose.setToolTip('Load any other PDB file')
        self.choose.clicked.connect(self._other_pdb)
        second.addWidget(self.choose)
        lay.addLayout(second)

        # Shown in the collapsible "Directory & restraint files" section.
        self.info = QWidget()
        il = QGridLayout(self.info)
        il.setContentsMargins(0, 0, 0, 0)
        il.addWidget(QLabel('Protein'), 0, 0)
        self.protein = QLabel('\u2014')
        self.protein.setObjectName('value')
        il.addWidget(self.protein, 0, 1)
        il.addWidget(QLabel('Model'), 1, 0)
        self.structure_path = QLabel('')
        self.structure_path.setObjectName('hint')
        self.structure_path.setWordWrap(True)
        self.structure_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        il.addWidget(self.structure_path, 1, 1)
        il.setColumnStretch(1, 1)
        self._candidates = []

    def _browse(self):
        start = self.path.text() or os.path.expanduser('~/HANA')
        d = QFileDialog.getExistingDirectory(self, 'Select HANA directory', start)
        if d:
            self.path.setText(d)
            self.scan_requested.emit(d)

    def _other_pdb(self):
        start = self.path.text() or os.path.expanduser('~')
        p, _ = QFileDialog.getOpenFileName(self, 'Choose a PDB structure', start,
                                           'PDB files (*.pdb *.ent);;All files (*)')
        if p:
            self.structure_chosen.emit(p)

    def _structure_activated(self, k):
        if 0 <= k < len(self._candidates):
            self.structure_chosen.emit(self._candidates[k].path)

    def set_scan(self, scan):
        self.path.setText(scan.root)
        self.protein.setText(scan.protein or '—')
        self.set_candidates(scan.structures)

    def set_candidates(self, cands, current=''):
        self._candidates = list(cands)
        self.structure.blockSignals(True)
        self.structure.clear()
        for c in cands:
            chains = '+'.join(c.chains) or '?'
            self.structure.addItem(f'{c.name}  —  {c.role}  [chains {chains}]')
            self.structure.setItemData(self.structure.count() - 1,
                                       f'{c.path}\n{c.note}', Qt.ToolTipRole)
        if current:
            for k, c in enumerate(cands):
                if c.path == current:
                    self.structure.setCurrentIndex(k)
        self.structure.blockSignals(False)

    def show_structure(self, path, note=''):
        for k, c in enumerate(self._candidates):
            if os.path.abspath(c.path) == os.path.abspath(path):
                self.structure.setCurrentIndex(k)
                note = note or c.note
                break
        else:
            from ..core.file_detector import StructureCandidate
            from ..core.structure_loader import chain_summary
            self._candidates.append(StructureCandidate(path, 'Chosen by you', 9,
                                                       chains=chain_summary(path)))
            self.set_candidates(self._candidates, path)
        self.structure_path.setText(path + (f'   ({note})' if note else ''))


class FilesPanel(QGroupBox):
    """Detected tables, their type and origin, and which ones to analyse."""
    apply_requested = Signal()

    COLS = ['Load', 'File', 'Type', 'Certainty', 'Origin', 'Records', 'Location']

    def __init__(self, parent=None):
        super().__init__('', parent)
        self.setFlat(True)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(True)
        for k, w in enumerate((40, 200, 180, 70, 130, 60, 150)):
            self.table.setColumnWidth(k, w)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setMinimumHeight(90)
        self.table.setMaximumHeight(190)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.summary = QLabel('')
        self.summary.setObjectName('hint')
        self.summary.setWordWrap(True)
        row.addWidget(self.summary, 1)
        self.apply = QPushButton('Load Selected Files')
        self.apply.setObjectName('primary')
        self.apply.clicked.connect(self.apply_requested.emit)
        row.addWidget(self.apply)
        lay.addLayout(row)
        self.infos = []

    def set_tables(self, infos, loaded_paths=None):
        # chosen ones first, then other distance tables, then the rest
        self.infos = sorted(infos, key=lambda t: (not t.default_selected, not t.is_distance,
                                                  bool(t.duplicate_of), t.label))
        infos = self.infos
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setRowCount(len(infos))
        for k, t in enumerate(infos):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on = (t.path in loaded_paths) if loaded_paths is not None else t.default_selected
            chk.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.table.setItem(k, 0, chk)
            name = QTableWidgetItem(t.label)
            tip = [t.path, ''] + [f'• {r}' for r in t.reasons]
            if t.parse_issues:
                tip += ['', 'Problems:'] + [f'• {p}' for p in t.parse_issues[:8]]
            name.setToolTip('\n'.join(tip))
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if t.duplicate_of:
                name.setText(f'{t.label}  (= {t.duplicate_of})')
            self.table.setItem(k, 1, name)
            cat = QComboBox()
            cat.addItems(list(fd.ALL_CATEGORIES))
            cat.setCurrentText(t.category)
            cat.setToolTip('Detected from the file contents. Correct it if it is wrong.')
            cat.currentTextChanged.connect(lambda v, i=k: self._category(i, v))
            self.table.setCellWidget(k, 2, cat)
            conf = QTableWidgetItem({'high': 'certain', 'medium': 'probable',
                                     'low': 'uncertain'}.get(t.confidence, t.confidence))
            conf.setFlags(Qt.ItemIsEnabled)
            conf.setToolTip('\n'.join(t.reasons))
            self.table.setItem(k, 3, conf)
            prov = QComboBox()
            prov.addItems(list(fd.PROVENANCES))
            prov.setCurrentText(t.provenance)
            prov.setToolTip('Experimental or computationally generated, where the '
                            'contents or HANA\'s naming tell; you can correct it.')
            prov.currentTextChanged.connect(lambda v, i=k: setattr(self.infos[i], 'provenance', v))
            self.table.setCellWidget(k, 4, prov)
            n = QTableWidgetItem(str(t.n_records))
            n.setFlags(Qt.ItemIsEnabled)
            n.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(k, 5, n)
            loc = QTableWidgetItem(t.location)
            loc.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(k, 6, loc)
            self._sync_row(k)
        nd = sum(1 for t in infos if t.is_distance)
        self.summary.setText(f'{len(infos)} table(s), {nd} with distance restraints. '
                             'Only distance tables can be analysed; hover a file for '
                             'why it was classified as it was.')

    def _category(self, k, value):
        self.infos[k].category = value
        self.infos[k].confidence = 'set by you'
        self.table.item(k, 3).setText('set by you')
        self._sync_row(k)

    def _sync_row(self, k):
        t = self.infos[k]
        item = self.table.item(k, 0)
        if not t.is_distance or t.n_records == 0:
            item.setCheckState(Qt.Unchecked)
            item.setFlags(Qt.ItemIsUserCheckable)          # disabled
            item.setToolTip('Not a distance restraint table: shown for '
                            'completeness, not analysed geometrically.')
        else:
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            item.setToolTip('')

    def selected(self):
        out = []
        for k, t in enumerate(self.infos):
            if self.table.item(k, 0).checkState() == Qt.Checked and t.is_distance:
                out.append(t)
        return out


class StructureChoice(QDialog):
    """Asked when several structures qualify and none is designated final."""

    def __init__(self, parent, candidates):
        super().__init__(parent)
        self.setWindowTitle('Choose the structure to analyse')
        from .layout import fit_dialog
        fit_dialog(self, (720, 420))
        lay = QVBoxLayout(self)
        msg = QLabel('Several structures were found and none is named '
                     'HANA_Final_Model.pdb (the model HANA designates as final). '
                     'Choose the one to analyse. The list is in HANA\'s order of '
                     'preference; energies are not used to choose.')
        msg.setWordWrap(True)
        lay.addWidget(msg)
        self.list = QListWidget()
        for c in candidates:
            it = QListWidgetItem(f'{c.name}   — {c.role}   [chains '
                                 f'{"+".join(c.chains) or "?"}]  {c.note}\n    {c.path}')
            it.setData(Qt.UserRole, c.path)
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _: self.accept())
        lay.addWidget(self.list)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def path(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else ''
