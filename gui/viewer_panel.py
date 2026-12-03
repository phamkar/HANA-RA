"""PyMOL controls and the selected-restraint inspector (panel C)."""
from __future__ import annotations

import html

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QRadioButton, QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from ..core import restraint_analysis as ra

LEGEND = [('Satisfied', '#26AD4D'), ('Violated', '#DB2626'), ('Disabled', '#8C8C8C'),
          ('Selected', '#FFE600'), ('Newly added', '#00CCD9'),
          ('Chain A', '#9EC9F2'), ('Chain B', '#FAB88F')]
MODES = [('all', 'All compatible restraints'), ('interfacial', 'Interfacial only'),
         ('violated', 'Violated only'), ('selected', 'Selected only'),
         ('none', 'Hide all restraint graphics')]


class ViewerPanel(QWidget):
    """PyMOL controls and the selected-restraint inspector.

    The two parts are separate widgets, ``controls_box`` and
    ``inspector_box``, placed by the main window on different tabs; this
    object only owns them and their signals.
    """
    open_pymol = Signal()
    refresh_pymol = Signal()
    display_changed = Signal()
    reset_view = Signal()
    preview_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        box = self.controls_box = QGroupBox('PYMOL VIEWER')
        bl = QVBoxLayout(box)
        bl.setSpacing(6)
        self.status = QLabel('PyMOL not started')
        self.status.setWordWrap(True)
        self.status.setObjectName('hint')
        bl.addWidget(self.status)
        row = QHBoxLayout()
        self.open_button = QPushButton('Open PyMOL')
        self.open_button.setObjectName('primary')
        self.open_button.setToolTip('Start PyMOL (or reconnect after its window was closed)')
        self.open_button.clicked.connect(self.open_pymol.emit)
        row.addWidget(self.open_button)
        refresh = QPushButton('Refresh PyMOL')
        refresh.setToolTip('Send the structure and the restraint lines to PyMOL again')
        refresh.clicked.connect(self.refresh_pymol.emit)
        row.addWidget(refresh)
        rv = QPushButton('Reset View')
        rv.setToolTip('Orient PyMOL on the whole dimer')
        rv.clicked.connect(self.reset_view.emit)
        row.addWidget(rv)
        row.addStretch(1)
        bl.addLayout(row)
        explain = QLabel('PyMOL runs in its own window, kept in step with this one.')
        explain.setToolTip('Embedding PyMOL here would mix two Qt bindings in one '
                           'process, which neither PyMOL nor Qt supports.')
        explain.setWordWrap(True)
        explain.setObjectName('hint')
        bl.addWidget(explain)
        bl.addWidget(QLabel('Restraint lines'))
        modes = QGridLayout()
        modes.setHorizontalSpacing(14)
        modes.setVerticalSpacing(2)
        self.mode_group = QButtonGroup(self)
        for k, (key, label) in enumerate(MODES):
            rb = QRadioButton(label)
            rb.setProperty('mode', key)
            if key == 'interfacial':
                rb.setChecked(True)
            self.mode_group.addButton(rb, k)
            modes.addWidget(rb, k // 2, k % 2)
        self.mode_group.buttonClicked.connect(lambda *_: self.display_changed.emit())
        bl.addLayout(modes)
        g = QGridLayout()
        g.setVerticalSpacing(2)
        g.addWidget(QLabel('Max lines per colour'), 0, 0)
        self.max_lines = QSpinBox()
        self.max_lines.setRange(10, 5000)
        self.max_lines.setValue(250)
        self.max_lines.setToolTip('Caps the drawing so hundreds of restraints do not '
                                  'clutter the view; the most violated are drawn first.')
        self.max_lines.editingFinished.connect(self.display_changed.emit)
        g.addWidget(self.max_lines, 0, 1)
        g.setColumnStretch(2, 1)
        self.zoom = QCheckBox('Centre on the selected restraint')
        self.zoom.setChecked(True)
        g.addWidget(self.zoom, 1, 0, 1, 3)
        self.preview = QCheckBox('Show rigid-body preview object')
        self.preview.setChecked(True)
        self.preview.toggled.connect(self.preview_toggled.emit)
        g.addWidget(self.preview, 2, 0, 1, 3)
        bl.addLayout(g)
        leg = QGridLayout()
        leg.setHorizontalSpacing(12)
        leg.setVerticalSpacing(0)
        for k, (name, col) in enumerate(LEGEND):
            leg.addWidget(QLabel(f'<span style="color:{col}; font-size:15px">■</span> '
                                 f'{name}'), k // 4, k % 4)
        bl.addLayout(leg)

        ibox = self.inspector_box = QGroupBox('SELECTED RESTRAINT')
        il = QVBoxLayout(ibox)
        il.setContentsMargins(6, 6, 6, 6)
        self.inspector = QTextBrowser()
        self.inspector.setOpenExternalLinks(False)
        self.inspector.setHtml('<i>Select a restraint in the table.</i>')
        il.addWidget(self.inspector)

    @property
    def mode(self):
        b = self.mode_group.checkedButton()
        return b.property('mode') if b else 'all'

    def set_status(self, text, connected):
        self.status.setText(text)
        self.open_button.setText('Reconnect PyMOL' if not connected else 'PyMOL Connected')
        self.open_button.setEnabled(not connected)

    def show_restraint(self, session, r, mono):
        if r is None:
            self.inspector.setHtml('<i>Select a restraint in the table.</i>')
            return
        e = session.results.get(r.uid) or session.evaluate(r)
        status = session.status_of(r)
        colour = {'satisfied': '#2E7D32', 'violated': '#C62828'}.get(status, '#777777')
        h = [f'<h3 style="margin:0">{html.escape(r.uid)} '
             f'<span style="color:{colour}">— {status.upper()}</span></h3>',
             f'<p>{html.escape(r.source_name)}'
             + (f', line {r.line}' if r.line else '')
             + f' &middot; {html.escape(r.restraint_type or "")} &middot; '
               f'{html.escape(r.provenance or "")}</p>']
        if r.target is not None:
            h.append(f'<p>Allowed interval <b>{r.lower:.2f} – {r.upper:.2f} Å</b> '
                     f'(d = {r.target:.2f}, d− = {r.dminus:.2f}, d+ = {r.dplus:.2f})<br>')
            if e.resolvable:
                h.append(f'Measured <b>{e.distance:.2f} Å</b>, violation '
                         f'<b>{e.violation:.2f} Å</b> &middot; {e.topology}</p>')
            else:
                h.append(f'Not measured: {html.escape(e.reason)}</p>')
        if len(e.copies) > 1:
            h.append('<p>Per chain copy: ' + ', '.join(
                f'{c.label}: {c.distance:.2f} Å (viol. {c.violation:.2f})'
                for c in e.copies if c.distance is not None) + '</p>')
        if r.ambiguous:
            h.append(f'<p>Ambiguous assignment with {len(r.rec.pairs)} alternatives; '
                     'all contribute (r⁻⁶ sum). PyMOL draws the largest '
                     'contributor.</p>')
        rep = e.rep_atoms
        if rep is not None:
            st = session.structure
            h.append(f'<p>Drawn between {st.atom_label(rep[0])} and {st.atom_label(rep[1])}</p>')
        notes = list(e.notes) + ([f'Duplicate of {r.duplicate_of}: not counted twice']
                                 if r.duplicate_of else [])
        if notes:
            h.append('<p><b>Notes</b><br>' + '<br>'.join(html.escape(n) for n in notes) + '</p>')
        h.append(f'<pre style="font-family:{mono}; white-space:pre-wrap">'
                 f'{html.escape(r.text)}</pre>')
        if r.modified and not r.added:
            h.append(f'<p><b>Original</b></p><pre style="font-family:{mono}; '
                     f'white-space:pre-wrap">{html.escape(r.original_text)}'
                     f'{"" if r.original_enabled else "  (disabled)"}</pre>')
        self.inspector.setHtml(''.join(h))
