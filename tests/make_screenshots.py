"""Render every tab of HANA-RA at the screen sizes it has to fit, offscreen.

    python3 HANA_RA/tests/make_screenshots.py OUTPUT_FOLDER [WIDTHxHEIGHT ...]

Uses the synthetic test job (fixtures.py) and does not start PyMOL.  Set
QT_SCALE_FACTOR (e.g. 1.5) to render as a scaled display would.  Not a test:
the images are for looking at; test_layout.py checks the geometry.
"""
import os
import sys
import tempfile
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.append(os.path.dirname(os.path.dirname(HERE)))

import fixtures                                                     # noqa: E402
from unittest import mock                                           # noqa: E402

from PySide6.QtCore import QRect                                    # noqa: E402
from PySide6.QtWidgets import QApplication                          # noqa: E402

SIZES = ['1920x1080', '1440x900', '1366x768', '1280x720', '1024x768']
TASKBAR = 48


def main(argv):
    out = argv[0] if argv else tempfile.mkdtemp(prefix='hana_ra_shots_')
    sizes = argv[1:] or SIZES
    os.makedirs(out, exist_ok=True)
    os.environ['HRS_LAYOUT_FILE'] = os.path.join(tempfile.mkdtemp(), 'layout.ini')
    app = QApplication.instance() or QApplication([])
    job = fixtures.make_job(tempfile.mkdtemp())
    from HANA_RA.gui import layout
    from HANA_RA.gui.main_window import MainWindow
    for size in sizes:
        sw, sh = (int(v) for v in size.split('x'))
        os.environ['HRS_LAYOUT_FILE'] = os.path.join(tempfile.mkdtemp(), 'layout.ini')
        with mock.patch.object(layout, 'available_geometry',
                               lambda widget=None: QRect(0, 0, sw, sh - TASKBAR)):
            w = MainWindow(directory=job, autostart_pymol=False)
        w.show()
        end = time.time() + 30
        while time.time() < end and not (w.session.structure is not None and not w.busy):
            app.processEvents()
            time.sleep(0.02)
        first = [r for r in w.session.restraints.items if r.source_name == 'all_alt_3.tbl'][0]
        w.tabs.setCurrentIndex(w.tab_explorer)
        w.select_uid(first.uid)
        for tab in range(w.tabs.count()):
            w.tabs.setCurrentIndex(tab)
            for _ in range(10):
                app.processEvents()
            name = w.tabs.tabText(tab).replace('&&', 'and').replace(' ', '_')
            path = os.path.join(out, f'{size}_{tab + 1}_{name}.png')
            w.grab().save(path)
            print(path, w.size().toTuple())
        w.session.restraints._undo.clear()
        w.close()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
