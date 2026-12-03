"""The themed "PyMOL Installation Required" dialog, for standalone HANA-RA.

Same wording, checks and remembered PyMOL as the dialog HANA's window shows
(startup/pymol_detector.explain, ~/.hana/gui_settings.json "studio_pymol"),
drawn with HANA-RA's own style sheet so it needs nothing from HANA's window.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QStyle,
    QVBoxLayout)

from ..startup import pymol_detector as pd

TITLE = 'PyMOL Installation Required'


class PymolDialog(QDialog):
    check_again = Signal()          # the user asks for a new check
    chosen = Signal(str)            # a PyMOL picked with Browse

    def __init__(self, parent, result, open_url=None):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setModal(False)
        self.setMinimumWidth(min(560, int(self.screen().availableGeometry().width() * 0.94)))
        self.open_url = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        head = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(self.style().standardIcon(QStyle.SP_MessageBoxWarning).pixmap(36, 36))
        head.addWidget(icon, 0, Qt.AlignTop)
        texts = QVBoxLayout()
        self.heading = QLabel()
        self.heading.setObjectName('title')
        self.message = QLabel()
        self.link = QLabel()
        self.link.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.link.setOpenExternalLinks(False)
        self.link.linkActivated.connect(lambda _u: self.open_url(pd.DOWNLOAD_URL))
        self.link.setText(f'<a href="{pd.DOWNLOAD_URL}">Download PyMOL — '
                          f'{pd.DOWNLOAD_URL}</a>')
        self.status = QLabel()
        self.status.setObjectName('hint')
        for w in (self.heading, self.message, self.link, self.status):
            w.setWordWrap(True)
            w.setFixedWidth(480)
            texts.addWidget(w)
        head.addLayout(texts, 1)
        outer.addLayout(head)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setVisible(False)
        self.details.setMinimumHeight(150)
        outer.addWidget(self.details)
        row = QHBoxLayout()
        row.addStretch(1)
        self.buttons = {}
        for key, label, primary in (('download', 'Download PyMOL', True),
                                    ('browse', 'Browse for PyMOL…', False),
                                    ('check', 'Check Again', False),
                                    ('details', 'Details', False),
                                    ('cancel', 'Cancel', False)):
            b = QPushButton(label)
            if primary:
                b.setObjectName('primary')
                b.setDefault(True)
            b.clicked.connect(lambda _=False, k=key: self._button(k))
            row.addWidget(b)
            self.buttons[key] = b
        outer.addLayout(row)
        self.show_result(result, first=True)

    def show_result(self, result, first=False):
        heading, message = pd.explain(result)
        if message.startswith(heading):
            message = message[len(heading):].lstrip()
        self.heading.setText(heading)
        self.message.setText(message)
        self.details.setPlainText(pd.report_lines(result))
        self.set_checking(False)
        self.status.setText('' if first else
                            'Still not available — checked again just now.')
        self.adjustSize()

    def set_checking(self, on):
        for b in self.buttons.values():
            b.setEnabled(not on)
        if on:
            self.status.setText('Checking for PyMOL …')

    def _button(self, key):
        if key == 'download':
            self.open_url(pd.DOWNLOAD_URL)
        elif key == 'check':
            self.set_checking(True)
            self.check_again.emit()
        elif key == 'details':
            self.details.setVisible(not self.details.isVisible())
            self.adjustSize()
        elif key == 'browse':
            self._browse()
        else:
            self.reject()

    def _browse(self):
        if sys.platform == 'darwin':
            filt = 'PyMOL application (*.app);;All files (*)'
        elif sys.platform.startswith('win'):
            filt = 'PyMOL program (*.exe);;All files (*)'
        else:
            filt = 'All files (*)'
        path, _ = QFileDialog.getOpenFileName(self, 'Locate PyMOL', '', filt)
        if not path:
            return
        if pd.normalize(path) is None:
            self.status.setText(f'{path} is not a PyMOL program HANA-RA can start.')
            return
        self.set_checking(True)
        self.chosen.emit(path)
