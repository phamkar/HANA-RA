"""Layout helpers: collapsible sections, scroll areas, fitting windows and
dialogs to the screen, and remembering the user's layout.

All standard Qt; nothing here knows about restraints.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..startup import platform_support

# Preferred size of the main window; an upper bound, never more than fits.
PREFERRED = (1100, 750)
# The smallest the window may be made (and still be usable): a 1024 x 768
# screen with a taskbar has about 1024 x 700 to offer.
MINIMUM = (760, 520)
LAYOUT_ENV = 'HRS_LAYOUT_FILE'


class Collapsible(QWidget):
    """A titled section whose body can be folded away.

    The header is a flat toggle button ("▸ Title" / "▾ Title"), so the
    section costs one line when closed.  ``summary`` text is shown after
    the title, e.g. what is inside while it is folded.
    """
    toggled = Signal(bool)

    def __init__(self, title, body=None, expanded=True, parent=None):
        super().__init__(parent)
        self._title = title
        self._summary = ''
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.header = QToolButton()
        self.header.setObjectName('section')
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        # the summary may be long: it is shortened to the width available ("…")
        # rather than making the window wider
        self.header.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.header.setMinimumWidth(140)
        self.header.toggled.connect(self.set_expanded)
        lay.addWidget(self.header)
        self.body = body or QWidget()
        lay.addWidget(self.body)
        self.body.setVisible(expanded)
        self._refresh()

    def _refresh(self):
        text = self._title.upper()
        if self._summary:
            text += f'   ·   {self._summary}'
        self.header.setToolTip(text if self._summary else '')
        width = max(80, self.width() - 40)
        text = self.header.fontMetrics().elidedText(text, Qt.ElideRight, width)
        self.header.setText(text.replace('&', '&&'))     # '&' marks a shortcut on buttons

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()

    def set_summary(self, text):
        self._summary = text
        self._refresh()

    @property
    def expanded(self):
        return self.header.isChecked()

    def set_expanded(self, on):
        if self.header.isChecked() != on:
            self.header.setChecked(on)          # re-enters through toggled
            return
        self.header.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)
        self.toggled.emit(on)


def scrollable(widget, horizontal=False):
    """*widget* in a frameless scroll area: vertical scrolling as needed,
    horizontal only when asked for (otherwise the content follows the width)."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded if horizontal
                                      else Qt.ScrollBarAlwaysOff)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    area.setWidget(widget)
    if not horizontal:
        widget.setMinimumWidth(0)
    return area


def available_geometry(widget=None):
    screen = None
    if widget is not None:
        screen = widget.screen()
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else None


def fit_window(window, preferred=PREFERRED, minimum=MINIMUM, remembered=None):
    """Size *window* to *preferred* (or a remembered size), never larger than
    the screen's available area less room for the title bar and borders, and
    centre it there.  The minimum never exceeds what the screen offers."""
    avail = available_geometry(window)
    if avail is None:
        window.resize(*preferred)
        return
    # leave room for the window frame and title bar, which availableGeometry
    # does not include
    room_w, room_h = avail.width() - 16, avail.height() - 48
    want_w, want_h = remembered or preferred
    w = max(min(want_w, room_w), min(minimum[0], room_w))
    h = max(min(want_h, room_h), min(minimum[1], room_h))
    window.setMinimumSize(min(minimum[0], room_w), min(minimum[1], room_h))
    window.resize(w, h)
    window.move(avail.x() + max(0, (avail.width() - w) // 2),
                avail.y() + max(0, (avail.height() - h - 32) // 2))


def fit_dialog(dialog, preferred, minimum=(420, 260)):
    """A dialog at *preferred* size, shrunk to the screen if need be."""
    avail = available_geometry(dialog.parentWidget() or dialog)
    if avail is None:
        dialog.resize(*preferred)
        return
    room_w, room_h = int(avail.width() * 0.94), int(avail.height() * 0.9)
    dialog.setMinimumSize(min(minimum[0], room_w), min(minimum[1], room_h))
    dialog.resize(min(preferred[0], room_w), min(preferred[1], room_h))


class LayoutStore:
    """Splitter positions, the open tab and hidden columns, between sessions.

    Kept in ~/.hana/hana_ra_layout.ini (``HRS_LAYOUT_FILE`` overrides; the
    tests point it at a temporary file).
    """

    def __init__(self, path=None):
        path = path or os.environ.get(LAYOUT_ENV) or str(
            platform_support.hana_home() / 'hana_ra_layout.ini')
        self.settings = QSettings(path, QSettings.IniFormat)

    def save_splitter(self, name, splitter):
        self.settings.setValue(f'splitters/{name}', splitter.saveState())

    def restore_splitter(self, name, splitter):
        state = self.settings.value(f'splitters/{name}')
        if isinstance(state, QByteArray) and not state.isEmpty():
            splitter.restoreState(state)

    def value(self, key, default=None):
        v = self.settings.value(key, default)
        return default if v is None else v

    def set_value(self, key, value):
        self.settings.setValue(key, value)

    def sync(self):
        self.settings.sync()
