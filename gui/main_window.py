"""HANA-RA (HANA Restraint Analyzer) main window - the same window in both
modes (opened by HANA's button, or on its own)."""
from __future__ import annotations

import json
import os
import sys

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QFontDatabase, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from ..core import file_detector as fd
from ..core import restraint_analysis as ra
from ..core import restraint_exporter as ex
from ..core import sensitivity_analysis as sa
from ..core.session import Session
from ..visualization import pymol_controller as pc
from . import theme
from .analysis_panel import AnalysisPanel
from .directory_panel import DirectoryPanel, FilesPanel, StructureChoice
from .export_dialog import ExportDialog
from .layout import Collapsible, LayoutStore, fit_window, scrollable
from .restraint_editor import RestraintDialog
from .restraint_table import COLUMNS, RestraintFilter, RestraintModel, RestraintView
from .viewer_panel import ViewerPanel
from .workers import PymolWorker, Task, submit


def pick_family(wishlist):
    have = {f.lower() for f in QFontDatabase.families()}
    for f in wishlist:
        if f.lower() in have:
            return f
    return QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()


class MainWindow(QMainWindow):
    def __init__(self, directory='', linked=False, autostart_pymol=True, structure='',
                 tables=None):
        super().__init__()
        self.palette_, self.theme_name, logo = theme.load_palette()
        self.family = pick_family(theme.FONTS)
        self.mono = pick_family(theme.MONO)
        self.setStyleSheet(theme.stylesheet(self.palette_, self.family))
        self.colours = theme.status_colours(self.palette_)
        self.setWindowTitle('HANA-RA \u2014 HANA Restraint Analyzer')
        if logo and os.path.isfile(logo):
            self.setWindowIcon(QIcon(logo))
        self.session = Session()
        self.linked = linked
        self.autostart_pymol = autostart_pymol
        # What to open first: given by HANA (or on the command line)
        self.preferred_structure = os.path.abspath(structure) if structure else ''
        self.preferred_tables = [os.path.abspath(t) for t in tables] if tables else None
        # A PyMOL checked by HANA arrives in HRS_PYMOL_COMMAND; on its own,
        # HANA-RA checks before it starts one (see check_pymol).
        self.pymol_verified = bool(os.environ.get('HRS_PYMOL_COMMAND'))
        self.pymol_dialog = None
        self.busy = False
        self._tasks = set()
        self._preview_pdb = ''
        self._selected_uid = ''

        # ---- widgets -----------------------------------------------------
        self.dir_panel = DirectoryPanel(logo, linked)
        self.dir_panel.scan_requested.connect(self.scan)
        self.dir_panel.structure_chosen.connect(self.choose_structure)
        self.files = FilesPanel()
        self.files.apply_requested.connect(self.load_selected_files)

        self.model = RestraintModel(self.session, self.colours)
        self.proxy = RestraintFilter()
        self.proxy.setSourceModel(self.model)
        self.view = RestraintView()
        self.view.setModel(self.proxy)
        self.view.selectionModel().selectionChanged.connect(self._selection_changed)
        self.view.doubleClicked.connect(lambda _: self.edit_restraint())

        # ---- Restraint Explorer tab -------------------------------------------
        explorer = QWidget()
        el = QVBoxLayout(explorer)
        el.setContentsMargins(6, 6, 6, 6)
        el.setSpacing(6)
        frow = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search: ID, residue, atom, text …')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(120)
        self.search.textChanged.connect(lambda t: self.proxy.set(text=t))
        frow.addWidget(self.search, 2)
        self.file_filter = QComboBox()
        self.file_filter.addItem('All files', '')
        self.file_filter.setToolTip('Show restraints of one table')
        # must not grow to the longest table name
        self.file_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.file_filter.setMinimumContentsLength(10)
        self.file_filter.currentIndexChanged.connect(
            lambda _: self.proxy.set(source_file=self.file_filter.currentData() or ''))
        frow.addWidget(self.file_filter, 1)
        self.status_filter = QComboBox()
        for label, key in (('Any status', ''), ('Satisfied', ra.STATUS_SATISFIED),
                           ('Violated', ra.STATUS_VIOLATED), ('Disabled', ra.STATUS_DISABLED),
                           ('Unresolved', ra.STATUS_UNRESOLVED),
                           ('Unsupported', ra.STATUS_UNSUPPORTED),
                           ('Unparsed', ra.STATUS_UNPARSED), ('Duplicate', ra.STATUS_DUPLICATE)):
            self.status_filter.addItem(label, key)
        self.status_filter.currentIndexChanged.connect(
            lambda _: self.proxy.set(status=self.status_filter.currentData()))
        frow.addWidget(self.status_filter, 1)
        self.iface_only = QCheckBox('Interfacial only')
        self.iface_only.setToolTip('Only restraints joining the two chains')
        self.iface_only.toggled.connect(lambda v: self.proxy.set(interfacial=v))
        frow.addWidget(self.iface_only)
        self.mod_only = QCheckBox('Modified only')
        self.mod_only.toggled.connect(lambda v: self.proxy.set(modified_only=v))
        frow.addWidget(self.mod_only)
        el.addLayout(frow)

        self.viewer = ViewerPanel(self)
        self.viewer.open_pymol.connect(self.open_pymol)
        self.viewer.refresh_pymol.connect(self.refresh_pymol)
        self.viewer.display_changed.connect(self.push_restraints)
        self.viewer.reset_view.connect(self.reset_view)
        self.viewer.preview_toggled.connect(self._preview_toggled)
        self.viewer.inspector_box.setMinimumWidth(220)

        self.explorer_split = QSplitter(Qt.Horizontal)
        self.explorer_split.addWidget(self.view)
        self.explorer_split.addWidget(self.viewer.inspector_box)
        self.explorer_split.setChildrenCollapsible(False)
        self.explorer_split.setStretchFactor(0, 3)
        self.explorer_split.setStretchFactor(1, 1)
        self.explorer_split.setSizes([700, 300])
        el.addWidget(self.explorer_split, 1)

        brow = QHBoxLayout()
        self.buttons = {}
        for key, label, slot, tip in (
                ('add', 'Add', self.add_restraint, 'Add a distance restraint'),
                ('edit', 'Edit', self.edit_restraint,
                 'Edit the selected restraint (or double-click it)'),
                ('disable', 'Disable', self.disable_restraints,
                 'Disable the selected restraints (an added one is removed)'),
                ('restore', 'Restore', self.restore_restraints,
                 'Return the selected restraints to their state as loaded'),
                ('undo', 'Undo', self.undo, ''), ('redo', 'Redo', self.redo, ''),
                ('reset', 'Reset All', self.reset_all,
                 'Return every restraint to its state as loaded')):
            b = QPushButton(label)
            b.clicked.connect(slot)
            if tip:
                b.setToolTip(tip)
            brow.addWidget(b)
            self.buttons[key] = b
        brow.addStretch(1)
        self.shown_label = QLabel('')
        self.shown_label.setObjectName('hint')
        brow.addWidget(self.shown_label)
        el.addLayout(brow)

        # ---- Interface Analysis tab --------------------------------------------
        self.analysis = AnalysisPanel()
        self.analysis.view_violations.connect(self.view_violations)
        self.analysis.view_interface.connect(self.view_interface)
        self.analysis.preview_requested.connect(self.run_preview)
        self.analysis.reset_requested.connect(self.reset_all)
        self.analysis.export_requested.connect(self.export)
        self.analysis.settings_changed.connect(self.change_settings)
        self.analysis.sensitivity_requested.connect(self.run_sensitivity)
        self.analysis.compare_requested.connect(self.run_compare)
        self.analysis.sensitivity_row.connect(self.select_uid)
        self.analysis.mapping_requested.connect(self.chain_mapping)
        self.analysis.set_settings(self.session.settings)
        self.analysis_area = scrollable(self.analysis)
        self.analysis.reveal.connect(lambda w: self.analysis_area.ensureWidgetVisible(w))

        # ---- Structure Overview tab ----------------------------------------------
        overview_left = QWidget()
        ol = QVBoxLayout(overview_left)
        ol.setContentsMargins(4, 4, 4, 4)
        sbox = QGroupBox('LOADED STRUCTURE')
        sl = QVBoxLayout(sbox)
        self.summary = QLabel('No structure loaded yet. Choose a HANA directory above.')
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        sl.addWidget(self.summary)
        ol.addWidget(sbox)
        ol.addWidget(self.viewer.controls_box)
        ol.addStretch(1)
        mbox = QGroupBox('MESSAGES')
        ml = QVBoxLayout(mbox)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.addWidget(self.analysis.log)
        self.overview_split = QSplitter(Qt.Horizontal)
        self.overview_split.addWidget(scrollable(overview_left))
        self.overview_split.addWidget(mbox)
        self.overview_split.setChildrenCollapsible(False)
        self.overview_split.setStretchFactor(0, 1)
        self.overview_split.setStretchFactor(1, 1)
        self.overview_split.setSizes([520, 480])
        overview_left.setMinimumWidth(330)
        mbox.setMinimumWidth(220)

        # ---- Export & Results tab --------------------------------------------------
        export_page = QWidget()
        xl = QVBoxLayout(export_page)
        xl.setContentsMargins(6, 6, 6, 6)
        xrow = QHBoxLayout()
        self.export_tab_button = QPushButton('Export Modified Restraints…')
        self.export_tab_button.setObjectName('primary')
        self.export_tab_button.setToolTip('Validate, then write new .tbl files beside the '
                                          'originals (which are never overwritten)')
        self.export_tab_button.clicked.connect(self.export)
        xrow.addWidget(self.export_tab_button)
        self.changes_label = QLabel('No changes yet.')
        self.changes_label.setObjectName('hint')
        self.changes_label.setWordWrap(True)
        xrow.addWidget(self.changes_label, 1)
        xl.addLayout(xrow)
        self.changes_proxy = RestraintFilter()
        self.changes_proxy.setSourceModel(self.model)
        self.changes_proxy.set(modified_only=True)
        self.changes_view = RestraintView()
        self.changes_view.setModel(self.changes_proxy)
        self.changes_view.apply_columns([c for c in COLUMNS if c not in
                                         ('ID', 'Residues', 'Target', 'Lower', 'Upper',
                                          'Status', 'Notes')])
        self.changes_view.setToolTip('Every restraint you added, edited, disabled or '
                                     're-enabled. Double-click one to open it in the '
                                     'Restraint Explorer.')
        self.changes_view.doubleClicked.connect(self._open_change)
        xl.addWidget(self.changes_view, 1)
        info = QWidget()
        il = QVBoxLayout(info)
        il.setContentsMargins(8, 2, 8, 6)
        self.export_info = QLabel(
            'Exported tables go to <i>&lt;job&gt;/Restraint_Studio_Exports/</i> as '
            '<i>noe_modified.tbl</i>, <i>noe_modified_v2.tbl</i>, … — one per '
            'source table. Disabled restraints are written as <i>!HRS-DISABLED</i> '
            'comments (inactive) or omitted; the export dialog validates first and can '
            'also write the change history (JSON + CSV) and prepare a new HANA job folder.')
        self.export_info.setWordWrap(True)
        il.addWidget(self.export_info)
        self.last_export = QLabel('Nothing exported in this session.')
        self.last_export.setObjectName('hint')
        self.last_export.setWordWrap(True)
        self.last_export.setTextInteractionFlags(Qt.TextSelectableByMouse)
        il.addWidget(self.last_export)
        self.export_section = Collapsible('Export settings & last export', info,
                                          expanded=False)
        xl.addWidget(self.export_section)

        # ---- tabs, header, footer ------------------------------------------------------
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tab_overview = self.tabs.addTab(self.overview_split, 'Structure Overview')
        self.tab_explorer = self.tabs.addTab(explorer, 'Restraint Explorer')
        self.tab_analysis = self.tabs.addTab(self.analysis_area, 'Interface Analysis')
        self.tab_export = self.tabs.addTab(export_page, 'Export && Results')

        files_box = QWidget()
        fb = QVBoxLayout(files_box)
        fb.setContentsMargins(0, 0, 0, 0)
        fb.addWidget(self.dir_panel.info)
        fb.addWidget(self.files)
        self.dir_section = Collapsible('Directory & restraint files', files_box, expanded=True)

        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(8, 4, 8, 2)
        cl.setSpacing(4)
        cl.addWidget(self.dir_panel)
        cl.addWidget(self.dir_section)
        cl.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        bar = self.statusBar()
        self.count_label = QLabel('')
        self.count_label.setObjectName('hint')
        bar.addPermanentWidget(self.count_label)
        refresh = QPushButton('Refresh PyMOL')
        refresh.setToolTip('Send the structure and the restraint lines to PyMOL again')
        refresh.clicked.connect(self.refresh_pymol)
        bar.addPermanentWidget(refresh)
        export = QPushButton('Export Modified Restraints…')
        export.setObjectName('primary')
        export.clicked.connect(self.export)
        bar.addPermanentWidget(export)
        self.buttons['export'] = export

        # ---- size, and the layout the user left last time ------------------------------
        self.layout_store = LayoutStore()
        hidden = self.layout_store.value('explorer/hidden', None)
        if isinstance(hidden, str):            # one value comes back as a plain string
            hidden = [hidden]
        if hidden is not None:
            hidden = [h for h in hidden if h in COLUMNS]
        self.view.apply_columns(hidden)
        self.view.columns_changed = lambda hidden: self.layout_store.set_value(
            'explorer/hidden', hidden or [''])
        for name, split in (('overview', self.overview_split),
                            ('explorer', self.explorer_split)):
            self.layout_store.restore_splitter(name, split)
        try:
            self.tabs.setCurrentIndex(int(self.layout_store.value('tab', 0)))
        except (TypeError, ValueError):
            pass
        remembered = self.layout_store.value('window/size', None)
        try:
            remembered = tuple(int(v) for v in remembered) if remembered else None
        except (TypeError, ValueError):
            remembered = None
        fit_window(self, remembered=remembered)

        for name, seq, slot in (('Undo', QKeySequence.Undo, self.undo),
                                ('Redo', QKeySequence.Redo, self.redo)):
            act = QAction(name, self)
            act.setShortcut(seq)
            act.triggered.connect(slot)
            self.addAction(act)

        # ---- PyMOL -------------------------------------------------------
        self.pymol = PymolWorker(self)
        self.pymol.status.connect(self._pymol_status)
        self.pymol.failed.connect(lambda m: self.log(m))
        self.pymol.start()
        self._push_timer = QTimer(self)
        self._push_timer.setSingleShot(True)
        self._push_timer.setInterval(150)
        self._push_timer.timeout.connect(self._push_restraints_now)

        self.session.restraints.listeners.append(self._restraints_changed)
        self._update_buttons()
        if self.autostart_pymol and not self.pymol_verified:
            QTimer.singleShot(0, self.check_pymol)
        if directory:
            self.dir_panel.path.setText(directory)
            QTimer.singleShot(50, lambda: self.scan(directory))
        else:
            self.statusBar().showMessage('Select a HANA directory to begin.')

    # ------------------------------------------------------------------ utils
    def log(self, text):
        self.analysis.message(text)

    def run_task(self, fn, *args, done=None, failed=None, progress=None, **kw):
        task = Task(fn, *args, with_progress=progress is not None, **kw)
        self._tasks.add(task)

        def finish(result, t=task):
            self._tasks.discard(t)
            self._set_busy(False)
            if done:
                done(result)

        def fail(msg, t=task):
            self._tasks.discard(t)
            self._set_busy(False)
            (failed or self._task_failed)(msg)

        task.signals.done.connect(finish)
        task.signals.failed.connect(fail)
        if progress:
            task.signals.progress.connect(progress)
        self._set_busy(True)
        submit(task)
        return task

    def _task_failed(self, msg):
        self.log('Error: ' + msg)
        QMessageBox.warning(self, 'HANA-RA', msg.split('\n\n')[0])

    def _set_busy(self, busy):
        self.busy = busy
        self.view.setEnabled(not busy)
        for b in self.buttons.values():
            if busy:
                b.setEnabled(False)
        if not busy:
            self._update_buttons()
        self.dir_panel.scan_button.setEnabled(not busy)
        self.files.apply.setEnabled(not busy)
        if busy:
            self.statusBar().showMessage('Working …')
        elif self.statusBar().currentMessage() == 'Working …':
            self.statusBar().clearMessage()

    # ------------------------------------------------------------------ scan
    def scan(self, path):
        path = os.path.expanduser(path.strip())
        if not path or not os.path.isdir(path):
            QMessageBox.warning(self, 'HANA-RA',
                                f'Not a folder: {path or "(empty)"}')
            return
        if not self._confirm_discard():
            return
        self.statusBar().showMessage(f'Scanning {path} …')
        self.run_task(fd.scan, path, done=self._scanned)

    def _scanned(self, scan):
        self.session.scan = scan
        self.dir_panel.set_scan(scan)
        if self.preferred_tables is not None:
            wanted = {os.path.normcase(t) for t in self.preferred_tables}
            for t in scan.tables:
                t.default_selected = os.path.normcase(os.path.abspath(t.path)) in wanted
            missing = wanted - {os.path.normcase(os.path.abspath(t.path)) for t in scan.tables}
            for m in sorted(missing):
                self.log(f'  --tables: {m} was not found in this folder')
            self.preferred_tables = None
        self.files.set_tables(scan.tables)
        self.log(f'Scanned {scan.root}: job folder {scan.job_dir}; '
                 f'{len(scan.structures)} structure(s), {len(scan.tables)} table(s).')
        for m in scan.messages:
            self.log('  ' + m)
        if not scan.structures:
            QMessageBox.warning(self, 'No structure', 'No PDB structure was found in '
                                f'{scan.root}.\nChoose another directory, or a PDB file with '
                                '"Other PDB…".')
            self.statusBar().showMessage('No structure found.')
            return
        path = scan.designated.path if scan.designated else ''
        if self.preferred_structure:
            if os.path.isfile(self.preferred_structure):
                path = self.preferred_structure
            else:
                self.log(f'  {self.preferred_structure} does not exist; choosing from the folder')
            self.preferred_structure = ''
        if not path:
            if len(scan.structures) == 1:
                path = scan.structures[0].path
            else:
                dlg = StructureChoice(self, scan.structures)
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    self.statusBar().showMessage('No structure chosen.')
                    return
                path = dlg.path()
        if not any(t.is_distance for t in scan.tables):
            QMessageBox.information(self, 'No distance restraints',
                                    'No distance restraint table was detected here. The '
                                    'structure is loaded; add restraints with "Add", or '
                                    'choose another directory.')
        self._load(path, self.files.selected())

    def _load(self, structure_path, infos):
        def work():
            s = self.session
            s.load_structure(structure_path)
            s.load_tables(infos)
            return s
        self.statusBar().showMessage('Loading structure and restraints …')
        self._selected_uid = ''
        self.model.clear()
        self.run_task(work, done=self._loaded)

    def _loaded(self, _):
        s = self.session
        self._preview_pdb = ''
        self.analysis.clear_preview()
        note = ''
        if s.scan:
            for c in s.scan.structures:
                if c.path == s.structure_path:
                    note = c.note
        self.dir_panel.show_structure(s.structure_path, note)
        self.file_filter.blockSignals(True)
        self.file_filter.clear()
        self.file_filter.addItem('All files', '')
        for info in s.tables.values():
            self.file_filter.addItem(info.label, info.label)
        self.file_filter.blockSignals(False)
        self.proxy.set(source_file='')
        self.model.reload()
        for m in s.messages:
            self.log('  ' + m)
        self._check_chains()
        self._update_summary()
        # one ID per table is enough to size the column (IDs of a table are alike)
        firsts = {}
        for r in s.restraints.items:
            firsts.setdefault(r.source_name, r.uid)
        for v in (self.view, self.changes_view):
            v.fit_id_column(list(firsts.values()))
        # the files have done their job: fold them away, the summary says what is loaded
        self.dir_section.set_expanded(False)
        self.update_stats()
        self._update_buttons()
        n = len(s.restraints.items)
        # one line for the launch log (~/.hana/restraint_studio.log)
        print(f'[HANA-RA] loaded {s.structure_path} with {n} restraint(s) '
              f'from {", ".join(i.label for i in s.tables.values())}', flush=True)
        self.statusBar().showMessage(
            f'Loaded {os.path.basename(s.structure_path)} (chains '
            f'{", ".join(s.structure.chains)}) and {len(s.tables)} table(s).', 8000)
        self.push_structure()

    def _check_chains(self):
        s = self.session
        segs = set()
        for r in s.restraints.items:
            if r.rec is None:
                continue
            for sel in r.rec.selections:
                if sel.ok:
                    from ..core import xplor_selection as xs
                    segs.update(v.upper() for v in xs.collect(sel.ast, 'segid'))
        st = s.structure
        known = set(st.segids) | set(st.chains) | set(s.settings.segid_map)
        missing = sorted(v for v in segs if v not in known and not any(ch in v for ch in '*%#+'))
        if missing:
            msg = (f'Restraints use segid {", ".join(missing)}, but the structure has '
                   f'chains {", ".join(st.chains)} (segids {", ".join(st.segids)}). '
                   'Those restraints are unresolved. Use "Chain Mapping…" in the '
                   'Analysis panel if they mean the same chains.')
            self.log('WARNING: ' + msg)
            self._offer_mapping(missing)
        unresolved = sum(1 for r in s.restraints.items
                         if s.status_of(r) == ra.STATUS_UNRESOLVED and r.enabled)
        if unresolved:
            self.log(f'{unresolved} restraint(s) could not be mapped to atoms of the '
                     'structure (see the Notes column; filter Status = Unresolved).')

    def _offer_mapping(self, missing):
        st = self.session.structure
        if len(missing) == len(st.chains) <= 4:
            pairs = dict(zip(missing, st.chains))
            text = ', '.join(f'{a} → {b}' for a, b in pairs.items())
            if QMessageBox.question(
                    self, 'Chain identifiers differ',
                    f'The restraints name segid {", ".join(missing)}; the structure has '
                    f'chains {", ".join(st.chains)}.\n\nMap {text} for this analysis? '
                    '(The files are not changed.)') == QMessageBox.Yes:
                self.change_settings({'segid_map': pairs})

    def _restraint_segids(self):
        from ..core import xplor_selection as xs
        segs = set()
        for r in self.session.restraints.items:
            if r.rec is None:
                continue
            for sel in r.rec.selections + [x for p in r.rec.or_pairs for x in p]:
                if sel.ok:
                    segs.update(v.upper() for v in xs.collect(sel.ast, 'segid'))
        return sorted(segs)

    def chain_mapping(self):
        s = self.session
        if s.structure is None:
            return
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout
        dlg = QDialog(self)
        dlg.setWindowTitle('Chain mapping')
        form = QFormLayout(dlg)
        form.addRow(QLabel('Restraint segid → structure chain, for this analysis '
                           'only (the restraint files are not changed).'))
        boxes = {}
        for seg in self._restraint_segids():
            box = QComboBox()
            box.addItem('(as written)', '')
            for ch in s.structure.chains:
                box.addItem(f'chain {ch}', ch)
            box.setCurrentIndex(max(0, box.findData(s.settings.segid_map.get(seg, ''))))
            boxes[seg] = box
            form.addRow(f'segid {seg}', box)
        if not boxes:
            form.addRow(QLabel('The loaded restraints carry no segids.'))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            mapping = {k: b.currentData() for k, b in boxes.items() if b.currentData()}
            self.session.settings.segid_map = {}
            self.change_settings({'segid_map': mapping})
            self.log('Chain mapping: ' + (', '.join(f'{a}→{b}' for a, b in mapping.items())
                                          or 'none'))

    # ------------------------------------------------------------------ choices
    def choose_structure(self, path):
        if not path or self.busy:
            return
        if self.session.structure is None:
            self._load(path, self.files.selected())
            return
        self.statusBar().showMessage(f'Loading {os.path.basename(path)} …')
        self.model.clear()
        self.run_task(self.session.change_structure, path, done=self._loaded)

    def load_selected_files(self):
        if self.session.structure is None:
            QMessageBox.information(self, 'HANA-RA', 'Scan a directory first.')
            return
        if not self._confirm_discard():
            return
        self._load(self.session.structure_path, self.files.selected())

    def _confirm_discard(self):
        if not self.session.restraints.modified():
            return True
        return QMessageBox.question(
            self, 'Unsaved changes',
            f'{len(self.session.restraints.modified())} restraint change(s) have not been '
            'exported. Discard them?') == QMessageBox.Yes

    def change_settings(self, kw):
        if self.session.structure is None:
            for k, v in kw.items():
                setattr(self.session.settings, k, v)
            return
        if 'segid_map' in kw:
            merged = dict(self.session.settings.segid_map)
            merged.update(kw['segid_map'])
            kw['segid_map'] = merged
        self.run_task(lambda: self.session.set_settings(**kw), done=self._settings_done)

    def _settings_done(self, _):
        self.model.refresh_all()
        self.proxy.refilter()
        self.update_stats()
        self.push_restraints()
        self._show_selected()

    # ------------------------------------------------------------------ table
    def selected_restraints(self):
        rows = sorted({self.proxy.mapToSource(i).row()
                       for i in self.view.selectionModel().selectedRows()})
        return [self.model.restraint(r) for r in rows]

    def _selection_changed(self, *_):
        rs = self.selected_restraints()
        self._selected_uid = rs[0].uid if len(rs) == 1 else ''
        self._show_selected()
        self._update_buttons()

    def _show_selected(self):
        r = self.session.restraints.by_uid.get(self._selected_uid)
        self.viewer.show_restraint(self.session, r, self.mono)
        self.push_selection()

    def select_uid(self, uid):
        k = self.model.row_of.get(uid)
        if k is None:
            return
        idx = self.proxy.mapFromSource(self.model.index(k, 0))
        if not idx.isValid():
            self.search.clear()
            self.status_filter.setCurrentIndex(0)
            self.iface_only.setChecked(False)
            self.mod_only.setChecked(False)
            idx = self.proxy.mapFromSource(self.model.index(k, 0))
        self.view.selectRow(idx.row())
        self.view.scrollTo(idx)

    def _update_buttons(self):
        rs = self.selected_restraints() if self.session.structure else []
        st = self.session.restraints
        loaded = self.session.structure is not None
        self.buttons['add'].setEnabled(loaded)
        self.buttons['edit'].setEnabled(len(rs) == 1)
        self.buttons['disable'].setEnabled(any(r.enabled for r in rs))
        self.buttons['restore'].setEnabled(any(r.modified and not r.added for r in rs))
        self.buttons['undo'].setEnabled(st.can_undo)
        self.buttons['undo'].setToolTip(st.undo_label())
        self.buttons['redo'].setEnabled(st.can_redo)
        self.buttons['redo'].setToolTip(st.redo_label())
        n_mod = len(st.modified())
        self.buttons['reset'].setEnabled(n_mod > 0)
        self.buttons['export'].setEnabled(n_mod > 0)
        self.export_tab_button.setEnabled(n_mod > 0)
        shown = self.proxy.rowCount()
        self.shown_label.setText(f'{shown} of {len(st.items)} shown')
        self.count_label.setText(f'{len(st.items)} restraints \u00b7 {n_mod} modified')
        self._update_changes(n_mod)

    def _update_changes(self, n_mod=None):
        st = self.session.restraints
        mods = st.modified()
        if not mods:
            self.changes_label.setText('No changes yet. Restraints you add, edit, disable '
                                       'or restore appear here.')
            return
        kinds = {'added': sum(1 for r in mods if r.added),
                 'edited': sum(1 for r in mods if not r.added and r.text != r.original_text),
                 'disabled': sum(1 for r in mods if not r.added and not r.enabled),
                 're-enabled': sum(1 for r in mods if not r.added and r.enabled
                                   and not r.original_enabled)}
        files = sorted({r.source_name for r in mods})
        self.changes_label.setText(
            f'{len(mods)} changed restraint(s): '
            + ', '.join(f'{v} {k}' for k, v in kinds.items() if v)
            + f' \u00b7 in {", ".join(files)}')

    def _open_change(self, index):
        r = self.model.restraint(self.changes_proxy.mapToSource(index).row())
        self.tabs.setCurrentIndex(self.tab_explorer)
        self.select_uid(r.uid)

    def _update_summary(self):
        s = self.session
        st = s.structure
        if st is None:
            return
        import html as _html
        chains = ', '.join(f'{c} ({len(st.chain_residues(c))} residues)' for c in st.chains)
        has_h = bool(st.is_hydrogen().any())
        tables = ''.join(f'<li>{_html.escape(i.label)} \u2014 {_html.escape(i.category)}, '
                         f'{i.n_records} record(s)</li>' for i in s.tables.values())
        protein = s.scan.protein if s.scan else ''
        lines = [f'<b>{_html.escape(os.path.basename(s.structure_path))}</b>'
                 + (f' &middot; {_html.escape(protein)}' if protein else ''),
                 f'<span style="color:{self.palette_["muted"]}">'
                 f'{_html.escape(s.structure_path)}</span>',
                 f'Chains: {chains}<br>{len(st)} atoms'
                 + ('' if has_h else ' \u2014 <b>no hydrogens</b>: proton restraints '
                    'cannot be measured')
                 + (f'<br>{st.n_models} models in the file; model 1 is analysed'
                    if st.n_models > 1 else ''),
                 f'Restraint tables:<ul style="margin:0">{tables or "<li>none</li>"}</ul>']
        self.summary.setText('<br>'.join(lines))
        self.dir_section.set_summary(
            f'{os.path.basename(s.structure_path)} \u00b7 '
            f'{len(s.tables)} table(s): ' + ', '.join(i.label for i in s.tables.values()))

    def _restraints_changed(self, changed):
        for r in changed:
            self.session.evaluate(r)
        if any(r.added for r in changed):
            self.model.reload()
        else:
            self.model.refresh(changed)
        self.update_stats()
        self._update_buttons()
        self.push_restraints()
        if self._selected_uid in {r.uid for r in changed}:
            self._show_selected()

    # ------------------------------------------------------------------ edits
    def add_restraint(self):
        s = self.session
        if s.structure is None:
            return
        files = [i.label for i in s.tables.values()] + ['(new table: added_restraints.tbl)']
        default = next((i.label for i in s.tables.values()
                        if i.category == fd.INTERFACE), files[0])
        r = self.selected_restraints()
        dlg = RestraintDialog(self, s.structure.chains, None, files, default,
                              title='Add a distance restraint')
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        label = dlg.result_file
        info = next((i for i in s.tables.values() if i.label == label), None)
        try:
            s.restraints.add(dlg.result_text, file_key=info.path if info else '',
                             source_name=info.label if info else 'added_restraints.tbl',
                             restraint_type=info.category if info else 'added',
                             provenance='user-added')
        except ValueError as exc:
            QMessageBox.warning(self, 'Not added', str(exc))
            return
        new = s.restraints.items[-1]
        self.select_uid(new.uid)

    def edit_restraint(self):
        rs = self.selected_restraints()
        if len(rs) != 1:
            return
        r = rs[0]
        e = self.session.results.get(r.uid)
        dlg = RestraintDialog(self, self.session.structure.chains, r,
                              measured=e.distance if e is not None else None,
                              title=f'Edit restraint {r.uid}')
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            if dlg.result_text and dlg.result_text != r.text:
                self.session.restraints.set_text(r, dlg.result_text)
            elif dlg.result_bounds is not None:
                self.session.restraints.set_bounds(r, *dlg.result_bounds)
        except ValueError as exc:
            QMessageBox.warning(self, 'Not changed', str(exc))

    def disable_restraints(self):
        rs = self.selected_restraints()
        added = [r for r in rs if r.added]
        others = [r for r in rs if not r.added and r.enabled]
        if others:
            self.session.restraints.set_enabled(others, False)
        if added:
            self.session.restraints.remove_added(added)

    def restore_restraints(self):
        rs = [r for r in self.selected_restraints() if not r.added]
        if rs:
            self.session.restraints.reset(rs)

    def undo(self):
        self.session.restraints.undo()

    def redo(self):
        self.session.restraints.redo()

    def reset_all(self):
        if not self.session.restraints.modified():
            return
        if QMessageBox.question(self, 'Reset all changes',
                                'Return every restraint to its state as loaded and '
                                'remove the restraints you added? (Undo can bring them '
                                'back.)') == QMessageBox.Yes:
            self.session.restraints.reset()

    def view_violations(self):
        self.status_filter.setCurrentIndex(self.status_filter.findData(ra.STATUS_VIOLATED))
        self.view.sortByColumn(COLUMNS.index('Violation'), Qt.DescendingOrder)
        self.tabs.setCurrentIndex(self.tab_explorer)

    def view_interface(self):
        self.iface_only.setChecked(True)
        self.tabs.setCurrentIndex(self.tab_explorer)

    def refresh_pymol(self):
        """Send the structure, the lines and the selection to PyMOL again."""
        if self.session.structure is None:
            self.statusBar().showMessage('Load a structure first.', 4000)
            return
        if not self.pymol_verified:
            self.check_pymol(force=True)
            return
        self.pymol.connect_pymol()
        self.push_structure(start=False)

    def export(self):
        keys = ex.modified_files(self.session)
        if not keys:
            QMessageBox.information(self, 'Export', 'Nothing has been modified yet.')
            return
        dlg = ExportDialog(self, self.session, keys, self.mono)
        dlg.exec()
        if dlg.done_results:
            for res in dlg.done_results:
                self.log(f'Exported {res["path"]} ({res["check"]["active"]} active records)')
            import html as _html
            self.last_export.setText(
                f'<b>Last export</b> ({_html.escape(dlg.done_results[0]["time"])}):<br>'
                + '<br>'.join(f'{_html.escape(r["path"])} \u2014 {r["check"]["active"]} active, '
                              f'{r["check"]["disabled_commented"]} disabled (commented)'
                              for r in dlg.done_results))
            self.export_section.set_expanded(True)

    # ------------------------------------------------------------------ stats
    def update_stats(self):
        s = self.session
        if s.structure is None:
            return
        self.analysis.show_stats(s.original_stats, s.stats())

    def run_preview(self):
        s = self.session
        if s.structure is None:
            return
        if len(s.structure.chains) < 2:
            QMessageBox.information(self, 'Preview', 'The structure has one chain; a '
                                    'rigid-body preview needs a dimer.')
            return

        def work():
            pdb, pose, xyz = sa.preview(s)
            return pdb, pose, s.stats(xyz=xyz)

        self.run_task(work, done=self._preview_done)

    def _preview_done(self, result):
        pdb, pose, stats = result
        self._preview_pdb = pdb
        s = self.session
        self.analysis.show_stats(s.original_stats, s.stats(), stats)
        self.log(f'Rigid-body preview (APPROXIMATE, not Xplor-NIH): {pose["used"]} '
                 f'interchain restraint(s); chain moved {pose["rotation_deg"]:.1f}° / '
                 f'{pose["translation_A"]:.2f} Å; Cα shift '
                 f'{pose["mobile_ca_shift"]:.2f} Å. Shown in PyMOL as '
                 f'{pc.PREVIEW}; the original model is unchanged.')
        self.pymol.request('preview', pc.scene_preview(pdb, s.structure.chains,
                                                       self.viewer.preview.isChecked()))

    def _preview_toggled(self, on):
        self.pymol.request('preview_toggle', [pc.c('enable' if on else 'disable', pc.PREVIEW)])

    def run_sensitivity(self, n):
        s = self.session
        if s.structure is None:
            return
        self.analysis.progress.setVisible(True)
        self.analysis.progress.setValue(0)

        def prog(k, total, uid):
            self.analysis.progress.setMaximum(max(1, total))
            self.analysis.progress.setValue(k)

        self.run_task(sa.leave_one_out, s, max_terms=n, done=self._loo_done, progress=prog)

    def _loo_done(self, result):
        rows, info = result
        self.analysis.progress.setVisible(False)
        self.analysis.show_loo(rows)
        if not rows:
            self.analysis.compare_label.setText('No active, resolvable interchain '
                                                'restraints to screen.')
        else:
            self.analysis.compare_label.setText(
                f'Screened {info["screened"]} of {info["used"]} interchain restraints. '
                f'The fit with all of them moves chain B {info["base_rotation_deg"]:.1f}° / '
                f'{info["base_translation_A"]:.2f} Å from the HANA model.')
        self.log(f'Leave-one-out screen: {len(rows)} restraint(s).')

    def run_compare(self):
        if self.session.structure is None:
            return
        self.run_task(sa.compare_sets, self.session, done=self._compare_done)

    def _compare_done(self, r):
        self.analysis.compare_label.setText(
            f'Geometric fit with the restraints as loaded ({r["original_used"]} interchain) '
            f'moves chain B by {r["original_shift"]:.2f} Å Cα RMSD; with the modified '
            f'set ({r["modified_used"]}) by {r["modified_shift"]:.2f} Å. The two fits '
            f'differ by {r["between_fits"]:.2f} Å. (Approximate rigid-body geometry, '
            'not a recalculation.)')

    # ------------------------------------------------------------------ PyMOL
    def open_pymol(self):
        if not self.pymol_verified:
            self.check_pymol(force=True)
            return
        self.pymol.connect_pymol()
        if self.session.structure is not None:
            self.push_structure(start=False)

    # -- the standalone PyMOL check -----------------------------------------
    def check_pymol(self, force=False, saved=None):
        """Find a usable PyMOL (startup/pymol_detector, via the same launcher
        HANA uses), without blocking the window; the themed dialog if none."""
        from ..integration import hana_launcher
        from ..startup import platform_support
        if saved is None:
            saved = platform_support.load_settings().get('studio_pymol', '')
        self.viewer.set_status('Checking for PyMOL \u2026', False)
        # not run_task: the table stays usable while PyMOL is being probed
        task = Task(hana_launcher.detect_pymol, saved=saved, hana_python=sys.executable,
                    force=force)
        self._tasks.add(task)

        def done(result, t=task):
            self._tasks.discard(t)
            self._pymol_checked(result)

        def failed(msg, t=task):
            self._tasks.discard(t)
            self.log('PyMOL check failed: ' + msg.split('\n')[0])
            self._pymol_checked({'status': 'launch_failed', 'command': None, 'where': '',
                                 'detail': msg.split('\n')[0], 'tried': [], 'evidence': []})

        task.signals.done.connect(done)
        task.signals.failed.connect(failed)
        submit(task)

    def _pymol_checked(self, result):
        from ..startup import pymol_detector as pd
        if result['status'] == pd.OK:
            os.environ['HRS_PYMOL_COMMAND'] = json.dumps(result['command'])
            self.pymol_verified = True
            self.log(f'PyMOL {result.get("version", "")} found: {result["where"]}')
            if self.pymol_dialog is not None:
                self.pymol_dialog.accept()
                self.pymol_dialog = None
            self.viewer.set_status(f'PyMOL found ({result["where"]})', False)
            if self.session.structure is not None:
                self.autostart_pymol = True
                self.push_structure()
            return
        self.log('PyMOL: ' + pd.explain(result)[0])
        self.viewer.set_status('PyMOL is not available \u2014 the analysis works without '
                               'the 3D view. "Reconnect PyMOL" checks again.', False)
        if self.pymol_dialog is not None:
            self.pymol_dialog.show_result(result)
            return
        from .pymol_dialog import PymolDialog
        dlg = PymolDialog(self, result)
        dlg.check_again.connect(lambda: self.check_pymol(force=True))
        dlg.chosen.connect(self._pymol_chosen)
        dlg.rejected.connect(self._pymol_dialog_closed)
        self.pymol_dialog = dlg
        dlg.show()

    def _pymol_chosen(self, path):
        from ..startup import platform_support
        platform_support.save_settings(studio_pymol=path)
        self.check_pymol(force=True, saved=path)

    def _pymol_dialog_closed(self):
        self.pymol_dialog = None
        self.autostart_pymol = False

    def _pymol_status(self, text, connected):
        self.viewer.set_status(text, connected)
        self.log(text)

    def push_structure(self, start=True):
        s = self.session
        if s.structure is None:
            return
        if start and self.autostart_pymol and self.pymol_verified:
            self.pymol.connect_pymol()
        chains = s.structure.chains
        calls = pc.scene_structure(os.path.abspath(s.structure_path), chains)
        # 'Chain A' / 'Chain B' labels just outside each monomer, away from the
        # interface, so they do not sit on the cartoon or the restraints
        xyz, centre = s.structure.xyz, s.structure.xyz.mean(axis=0)
        centres = {}
        for ch in chains[:2]:
            pts = xyz[s.structure.chain == ch]
            c = pts.mean(axis=0)
            out = c - centre
            norm = float(np.linalg.norm(out)) or 1.0
            reach = float(np.percentile(np.linalg.norm(pts - c, axis=1), 90))
            centres[ch] = c + out / norm * (reach + 4.0)
        calls += pc.chain_labels(centres)
        self.pymol.request('structure', calls)
        if self._preview_pdb:
            self.pymol.request('preview', pc.scene_preview(self._preview_pdb, chains,
                                                           self.viewer.preview.isChecked()))
        self._push_restraints_now()
        self.push_selection()

    def push_restraints(self):
        self._push_timer.start()

    def _push_restraints_now(self):
        s = self.session
        if s.structure is None:
            return
        mode = self.viewer.mode
        cap = self.viewer.max_lines.value()
        groups = {k: [] for k in ('violated', 'satisfied', 'disabled', 'added')}
        if mode not in ('selected', 'none'):
            for r in s.restraints.items:
                if r.removed or r.duplicate_of:
                    continue
                e = s.results.get(r.uid)
                if e is None or not e.copies or e.rep_atoms is None:
                    continue
                if mode == 'interfacial' and e.topology not in (ra.INTER, ra.MIXED):
                    continue
                if mode == 'violated' and e.status != ra.STATUS_VIOLATED:
                    continue
                if not r.enabled:
                    cat = 'disabled'
                elif r.added:
                    cat = 'added'
                elif e.status == ra.STATUS_VIOLATED:
                    cat = 'violated'
                else:
                    cat = 'satisfied'
                groups[cat].append((e.violation or 0.0, r.uid, e.rep_atoms))
        lines = []
        st = s.structure
        dropped = 0
        for cat, items in groups.items():
            items.sort(key=lambda t: (-t[0], t[1]))
            dropped += max(0, len(items) - cap)
            for _, _, (i, j) in items[:cap]:
                lines.append((cat, st.pymol_selector(i), st.pymol_selector(j)))
        if dropped:
            self.statusBar().showMessage(f'PyMOL: {dropped} restraint line(s) not drawn '
                                         '(raise "Max lines per colour" to see them).', 6000)
        self.pymol.request('restraints', pc.scene_restraints(lines))

    def push_selection(self):
        s = self.session
        r = s.restraints.by_uid.get(self._selected_uid)
        if s.structure is None:
            return
        if r is None or r.removed:
            self.pymol.request('selection', pc.scene_selection('', '', ''))
            return
        e = s.results.get(r.uid)
        if e is None or e.rep_atoms is None:
            self.pymol.request('selection', pc.scene_selection('', '', ''))
            return
        i, j = e.rep_atoms
        st = s.structure
        status = s.status_of(r)
        label = (f'{r.uid}: {e.distance:.2f} A  [{r.lower:.2f}-{r.upper:.2f}]  '
                 f'{status.upper()}' + (f' by {e.violation:.2f} A' if e.violation else ''))
        self.pymol.request('selection', pc.scene_selection(
            st.pymol_selector(i), st.pymol_selector(j), label, self.viewer.zoom.isChecked()))

    def reset_view(self):
        self.pymol.request('view', [pc.c('orient', pc.MODEL)])

    # ------------------------------------------------------------------ close
    def save_layout(self):
        """Remember splitters, tab, columns and size (not position or maximised)."""
        store = self.layout_store
        for name, split in (('overview', self.overview_split),
                            ('explorer', self.explorer_split)):
            store.save_splitter(name, split)
        store.set_value('tab', self.tabs.currentIndex())
        store.set_value('explorer/hidden', self.view.hidden_columns() or [''])
        if not (self.isMaximized() or self.isFullScreen()):
            store.set_value('window/size', [self.width(), self.height()])
        store.sync()

    def closeEvent(self, event):
        if self.session.restraints.modified():
            ans = QMessageBox.question(
                self, 'Close HANA-RA',
                f'{len(self.session.restraints.modified())} change(s) have not been '
                'exported. Close anyway?')
            if ans != QMessageBox.Yes:
                event.ignore()
                return
        for t in list(self._tasks):
            t.cancelled = True
        self.save_layout()
        self.pymol.shutdown()
        self.pymol.wait(6000)
        event.accept()
