"""Look of HANA-RA: the palette of the theme chosen in HANA's window.

HANA-RA never imports HANA's window to get it:

1. Opened from HANA, the palette arrives in ``HRS_PALETTE`` (JSON).
2. Opened on its own, it is read from ``theme_palette`` in
   ~/.hana/gui_settings.json, which HANA's window writes whenever it starts
   or its theme changes.
3. Otherwise - HANA never run on this computer - HANA's pastel-blue
   "Modern Blue" palette below is used.

The logo is HANA-RA's own copy in assets/ (``HRS_LOGO`` overrides).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..startup import platform_support

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
LOGO = ASSETS / 'hana_logo.png'

FALLBACK = {   # HANA_GUI.THEMES['Modern Blue']
    'bg': '#F5F9FD', 'card': '#FFFFFF', 'ink': '#2F3E4D', 'muted': '#8A9AAB',
    'border': '#DBE7F2', 'accent': '#E6F0FA', 'accent_on': '#CEE1F4',
    'action': '#9BC8EF', 'action_on': '#7DB4E4', 'title': '#3A6EA5',
    'ok': '#2F9E7B', 'need': '#D4687A', 'tip': '#FFFFFF',
}
FONTS = ['Inter', 'Segoe UI', 'Helvetica Neue', 'Lucida Grande', 'Roboto',
         'Lato', 'DejaVu Sans', 'Liberation Sans', 'Arial']
MONO = ['SF Mono', 'Menlo', 'DejaVu Sans Mono', 'Liberation Mono', 'Consolas',
        'Courier New']

STATUS_COLOURS = {   # table text colours (light themes); dark themes adjust
    'satisfied': '#2E7D32', 'violated': '#C62828', 'disabled': '#8A8A8A',
    'unresolved': '#B26A00', 'unsupported': '#6A4C93', 'unparsed': '#6A4C93',
    'duplicate': '#8A8A8A', 'added': '#00838F', 'selected': '#B8A000',
}


def _merge(colours):
    pal = dict(FALLBACK)
    pal.update({k: v for k, v in (colours or {}).items()
                if isinstance(v, str) and v.startswith('#')})
    return pal


def load_palette():
    """(palette dict, theme name, logo path)."""
    logo = os.environ.get('HRS_LOGO') or (str(LOGO) if LOGO.is_file() else '')
    raw = os.environ.get('HRS_PALETTE')
    if raw:
        try:
            data = json.loads(raw)
            return _merge(data.get('palette')), data.get('name', 'HANA'), logo
        except (ValueError, AttributeError):
            pass
    settings = platform_support.load_settings()
    saved = settings.get('theme_palette')
    if isinstance(saved, dict) and saved:
        return _merge(saved), settings.get('theme', 'HANA'), logo
    return dict(FALLBACK), 'Modern Blue', logo


def _rgb(c):
    c = c.lstrip('#')
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, share):
    ra, rb = _rgb(a), _rgb(b)
    return '#' + ''.join(f'{int(round(x + (y - x) * share)):02X}' for x, y in zip(ra, rb))


def is_dark(pal):
    r, g, b = _rgb(pal['bg'])
    return (0.299 * r + 0.587 * g + 0.114 * b) < 110


def status_colours(pal):
    if not is_dark(pal):
        return dict(STATUS_COLOURS)
    return {k: mix(v, '#FFFFFF', 0.45) for k, v in STATUS_COLOURS.items()}


def stylesheet(pal, family):
    alt = mix(pal['card'], pal['bg'], 0.6)
    sel = mix(pal['action'], pal['card'], 0.45)
    return f"""
    QWidget {{ background: {pal['bg']}; color: {pal['ink']}; font-family: "{family}"; font-size: 13px; }}
    QMainWindow::separator, QSplitter::handle {{ background: {pal['border']}; }}
    QSplitter::handle:horizontal {{ width: 4px; }}
    QSplitter::handle:vertical {{ height: 4px; }}
    QGroupBox {{ border: 1px solid {pal['border']}; border-radius: 8px; margin-top: 14px;
                 padding: 8px 6px 6px 6px; background: {pal['bg']}; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px;
                        color: {pal['title']}; font-weight: 600; letter-spacing: 0.5px; }}
    QLabel#title {{ color: {pal['title']}; font-size: 18px; font-weight: 600; }}
    QLabel#subtitle, QLabel#hint {{ color: {pal['muted']}; }}
    QLabel#value {{ color: {pal['ink']}; font-weight: 600; }}
    QLabel#warning {{ color: {pal['need']}; }}
    QFrame#card {{ background: {pal['card']}; border: 1px solid {pal['border']}; border-radius: 8px; }}
    QFrame#card QLabel {{ background: transparent; }}
    QLabel#cardvalue {{ font-size: 20px; font-weight: 600; color: {pal['title']}; }}
    QLabel#cardlabel {{ color: {pal['muted']}; font-size: 11px; }}
    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
        background: {pal['card']}; border: 1px solid {pal['border']}; border-radius: 5px;
        padding: 3px 6px; selection-background-color: {sel}; selection-color: {pal['ink']}; }}
    QComboBox QAbstractItemView {{ background: {pal['card']}; selection-background-color: {sel}; }}
    QPushButton {{ background: {pal['accent']}; border: 1px solid {pal['border']}; border-radius: 6px;
                   padding: 5px 12px; }}
    QPushButton:hover {{ background: {pal['accent_on']}; }}
    QPushButton:disabled {{ color: {pal['muted']}; background: {mix(pal['accent'], pal['bg'], 0.5)}; }}
    QPushButton#primary {{ background: {pal['action']}; font-weight: 600; }}
    QPushButton#primary:hover {{ background: {pal['action_on']}; }}
    QToolButton {{ background: transparent; border: none; padding: 2px; }}
    QTableView, QTreeWidget, QListWidget {{ background: {pal['card']}; alternate-background-color: {alt};
        border: 1px solid {pal['border']}; border-radius: 6px; gridline-color: {pal['border']};
        selection-background-color: {sel}; selection-color: {pal['ink']}; }}
    QHeaderView::section {{ background: {pal['accent']}; color: {pal['ink']}; border: none;
        border-right: 1px solid {pal['border']}; border-bottom: 1px solid {pal['border']};
        padding: 4px 6px; font-weight: 600; }}
    QTabWidget::pane {{ border: 1px solid {pal['border']}; border-radius: 6px; top: -1px; }}
    QTabBar::tab {{ background: {pal['accent']}; padding: 5px 14px; border: 1px solid {pal['border']};
        border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
    QTabBar::tab:selected {{ background: {pal['card']}; color: {pal['title']}; font-weight: 600; }}
    QStatusBar {{ color: {pal['muted']}; }}
    QToolTip {{ background: {pal['tip']}; color: {pal['ink']}; border: 1px solid {pal['border']}; }}
    QProgressBar {{ border: 1px solid {pal['border']}; border-radius: 5px; text-align: center;
        background: {pal['card']}; }}
    QProgressBar::chunk {{ background: {pal['action']}; border-radius: 4px; }}
    """
