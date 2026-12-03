"""The restraint table: a Qt model over the session's restraints."""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableView

from ..core import restraint_analysis as ra

COLUMNS = ['ID', 'Residues', 'Target', 'Measured', 'Violation', 'Status',
           'Lower', 'Upper', 'Chains', 'Source file', 'Chain 1', 'Residue 1', 'Atom 1',
           'Chain 2', 'Residue 2', 'Atom 2', 'Notes']
# Shown unless the user chooses otherwise (right-click the header): the rest
# stays one click away, in tooltips and in the details panel.
DEFAULT_VISIBLE = ['ID', 'Residues', 'Target', 'Measured', 'Violation', 'Status']
WIDTHS = {'ID': 104, 'Residues': 190, 'Target': 58, 'Measured': 72, 'Violation': 70,
          'Status': 86, 'Lower': 56, 'Upper': 56, 'Chains': 92, 'Source file': 120,
          'Chain 1': 54, 'Residue 1': 64, 'Atom 1': 56, 'Chain 2': 54, 'Residue 2': 64,
          'Atom 2': 56, 'Notes': 300}
NUMERIC = {'Target', 'Lower', 'Upper', 'Measured', 'Violation'}
TIPS = {
    'ID': 'Unique restraint identifier: source file and record number',
    'Residues': 'Chain, residue and atom of each side ("*" = no segid: HANA applies '
                'the restraint to each chain); (+n) = n more ambiguous alternatives',
    'Chain 1': '"*" = no segid: HANA applies the restraint to each chain',
    'Target': 'd: the distance given in the restraint',
    'Lower': 'd - d− (Xplor-NIH lower bound, floored at 0)',
    'Upper': 'd + d+ (Xplor-NIH upper bound)',
    'Measured': 'Distance in the loaded structure (r⁻⁶ sum over every atom '
              'pair and every "or" alternative; worst copy for segid-less restraints)',
    'Violation': 'max(0, lower − r, r − upper), Å',
    'Status': 'satisfied / violated / disabled / unresolved / unsupported / duplicate',
    'Chains': 'interchain = joins the two monomers',
}

STATUS_LABEL = {
    ra.STATUS_SATISFIED: 'Satisfied', ra.STATUS_VIOLATED: 'Violated',
    ra.STATUS_DISABLED: 'Disabled', ra.STATUS_UNRESOLVED: 'Unresolved',
    ra.STATUS_UNSUPPORTED: 'Unsupported', ra.STATUS_UNPARSED: 'Unparsed',
    ra.STATUS_DUPLICATE: 'Duplicate',
}

SORT_ROLE = Qt.UserRole + 1
UID_ROLE = Qt.UserRole + 2


def short_id(uid):
    """'HANA_Best_Results/Initial_Files/noe.tbl:0001' -> 'noe.tbl:0001'."""
    head, sep, num = uid.rpartition(':')
    return f'{head.replace(chr(92), "/").rsplit("/", 1)[-1]}{sep}{num}' if sep else uid


def residues_text(side1, side2, more=0):
    """'A15 HN – B42 HA' (no segid: '15 HN'), '(+n)' for alternatives."""
    def one(seg, res, atom):
        seg = '' if seg in ('*', '') else seg
        return f'{seg}{res} {atom}'.strip()
    text = f'{one(*side1)} – {one(*side2)}'
    return text + (f'  (+{more})' if more else '')


def _f(v, nd=2):
    return '' if v is None else f'{v:.{nd}f}'


class RestraintModel(QAbstractTableModel):
    def __init__(self, session, colours, parent=None):
        super().__init__(parent)
        self.session = session
        self.colours = colours
        self.rows = []
        self.row_of = {}
        self._cache = {}
        self._bold = QFont()
        self._bold.setBold(True)
        self._italic = QFont()
        self._italic.setItalic(True)

    def reload(self):
        self.beginResetModel()
        self._cache = {}
        self.rows = [r for r in self.session.restraints.items if not r.removed]
        self.row_of = {r.uid: k for k, r in enumerate(self.rows)}
        self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self._cache = {}
        self.rows = []
        self.row_of = {}
        self.endResetModel()

    def refresh(self, restraints):
        for r in restraints:
            self._cache.pop(r.uid, None)
        for r in restraints:
            k = self.row_of.get(r.uid)
            if k is None or r.removed:
                self.reload()
                return
            self.dataChanged.emit(self.index(k, 0), self.index(k, len(COLUMNS) - 1))

    def refresh_all(self):
        self._cache = {}
        if self.rows:
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(self.rows) - 1, len(COLUMNS) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation != Qt.Horizontal:
            return None
        if role == Qt.DisplayRole:
            return COLUMNS[section]
        if role == Qt.ToolTipRole:
            return TIPS.get(COLUMNS[section])
        return None

    def restraint(self, row):
        return self.rows[row]

    def _values(self, r):
        hit = self._cache.get(r.uid)
        if hit is not None:
            return hit
        hit = self._compute(r)
        self._cache[r.uid] = hit
        return hit

    def _compute(self, r):
        s = self.session
        e = s.results.get(r.uid) or s.evaluate(r)
        status = s.status_of(r)
        (c1, r1, a1), (c2, r2, a2) = r.display_pair()
        notes = []
        if r.added:
            notes.append('added')
        elif r.text != r.original_text:
            notes.append('edited')
        if r.enabled != r.original_enabled and not r.added:
            notes.append('disabled by you' if not r.enabled else 're-enabled')
        if r.ambiguous:
            notes.append(f'ambiguous: {len(r.rec.pairs)} alternatives')
        if r.duplicate_of:
            notes.append(f'duplicate of {r.duplicate_of}')
        if e.reason:
            notes.append(e.reason)
        notes.extend(n for n in e.notes if not n.startswith('duplicate of'))
        return {
            'ID': r.uid, 'Source file': r.source_name,
            'Chain 1': c1, 'Residue 1': r1, 'Atom 1': a1,
            'Chain 2': c2, 'Residue 2': r2, 'Atom 2': a2,
            'Residues': residues_text((c1, r1, a1), (c2, r2, a2),
                                      len(r.rec.pairs) - 1 if r.ambiguous else 0),
            'Target': r.target, 'Lower': r.lower, 'Upper': r.upper,
            'Measured': e.distance, 'Violation': e.violation,
            'Status': STATUS_LABEL.get(status, status),
            'Chains': e.topology, 'Notes': '; '.join(notes),
            '_status': status, '_r': r, '_e': e,
        }

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        col = COLUMNS[index.column()]
        if role == UID_ROLE:
            return r.uid
        if role not in (Qt.DisplayRole, SORT_ROLE, Qt.ForegroundRole, Qt.FontRole,
                        Qt.ToolTipRole, Qt.TextAlignmentRole):
            return None
        v = self._values(r)
        val = v[col]
        if role == SORT_ROLE:
            if col in NUMERIC:
                return -1e9 if val is None else float(val)
            if col == 'Residues':
                return str(val)
            if col in ('Residue 1', 'Residue 2'):
                try:
                    return float(str(val).split('/')[0].split(':')[0])
                except ValueError:
                    return 1e9
            if col == 'ID':
                return (r.source_name, r.record_index if r.record_index is not None else 1e9)
            return str(val)
        if role == Qt.DisplayRole:
            if col in NUMERIC:
                return _f(val)
            if col == 'ID':
                return short_id(r.uid)
            return str(val)
        if role == Qt.TextAlignmentRole:
            if col in NUMERIC:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            return None
        if role == Qt.ForegroundRole:
            st = v['_status']
            if col == 'Status':
                key = 'added' if r.added and st == ra.STATUS_SATISFIED else st
                return QColor(self.colours.get(key, '#000000'))
            if col == 'Violation' and st == ra.STATUS_VIOLATED:
                return QColor(self.colours['violated'])
            if st in (ra.STATUS_DISABLED, ra.STATUS_DUPLICATE):
                return QColor(self.colours['disabled'])
            return None
        if role == Qt.FontRole:
            if r.modified:
                return self._italic if col != 'Status' else self._bold
            if col == 'Status':
                return self._bold
            return None
        if role == Qt.ToolTipRole:
            return '\n'.join([r.uid, r.text] + ([v['Notes']] if v['Notes'] else []))
        return None


class RestraintFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = ''
        self.source_file = ''
        self.status = ''           # '' or a status key
        self.interfacial = False
        self.modified_only = False
        self.setSortRole(SORT_ROLE)

    def set(self, **kw):
        self.refilter(lambda: [setattr(self, k, v) for k, v in kw.items()])

    def refilter(self, change=None):
        # invalidateFilter() is deprecated from Qt 6.9 on; older PySide6 lacks
        # the replacement
        if hasattr(self, 'beginFilterChange'):
            self.beginFilterChange()
            if change:
                change()
            self.endFilterChange()
        else:
            if change:
                change()
            self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        m = self.sourceModel()
        r = m.rows[row]
        s = m.session
        if self.source_file and r.source_name != self.source_file:
            return False
        if self.modified_only and not r.modified:
            return False
        if self.status or self.interfacial:
            e = s.results.get(r.uid) or s.evaluate(r)
            if self.status and s.status_of(r) != self.status:
                return False
            if self.interfacial and e.topology not in (ra.INTER, ra.MIXED):
                return False
        if self.text:
            t = self.text.lower()
            if t not in r.uid.lower() and t not in ' '.join(r.text.lower().split()):
                return False
        return True

    def lessThan(self, a, b):
        va, vb = a.data(SORT_ROLE), b.data(SORT_ROLE)
        try:
            return va < vb
        except TypeError:
            return str(va) < str(vb)


class RestraintView(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSortingEnabled(True)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(22)
        h = self.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(True)
        h.setHighlightSections(False)
        h.setStretchLastSection(True)          # the last *visible* column fills the rest
        h.setMinimumSectionSize(40)
        h.setContextMenuPolicy(Qt.CustomContextMenu)
        h.customContextMenuRequested.connect(self._column_menu)
        h.setToolTip('Right-click to show or hide columns')
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.columns_changed = None          # callback(list of hidden names)

    def apply_columns(self, hidden=None):
        """Widths, and which columns show (*hidden*: names; None = default)."""
        hidden = set(hidden) if hidden is not None else \
            {c for c in COLUMNS if c not in DEFAULT_VISIBLE}
        for k, name in enumerate(COLUMNS):
            self.setColumnWidth(k, WIDTHS.get(name, 80))
            self.setColumnHidden(k, name in hidden and name not in ('ID', 'Status'))

    def fit_id_column(self, uids):
        """Wide enough for the longest short ID of the loaded tables."""
        if not uids:
            return
        fm = self.fontMetrics()
        widest = max(fm.horizontalAdvance(short_id(u)) for u in uids)
        self.setColumnWidth(COLUMNS.index('ID'), min(240, max(80, widest + 22)))

    def hidden_columns(self):
        return [name for k, name in enumerate(COLUMNS) if self.isColumnHidden(k)]

    def _column_menu(self, pos):
        menu = QMenu(self)
        for k, name in enumerate(COLUMNS):
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(not self.isColumnHidden(k))
            act.setEnabled(name not in ('ID', 'Status'))
            act.toggled.connect(lambda on, col=k: self._toggle(col, on))
        menu.addSeparator()
        menu.addAction('Default columns', lambda: self._reset_columns())
        menu.exec(self.horizontalHeader().mapToGlobal(pos))

    def _toggle(self, col, on):
        self.setColumnHidden(col, not on)
        if on and self.columnWidth(col) < 30:
            self.setColumnWidth(col, WIDTHS.get(COLUMNS[col], 80))
        if self.columns_changed:
            self.columns_changed(self.hidden_columns())

    def _reset_columns(self):
        self.apply_columns(None)
        if self.columns_changed:
            self.columns_changed(self.hidden_columns())
