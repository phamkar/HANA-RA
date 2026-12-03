"""Start the HANA-RA window (both modes); main.py calls run() after the
bootstrap has the packages in place."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

# Test hook: quit once the job is loaded, printing one line about the run.
QUIT_AFTER_LOAD = 'HRS_QUIT_AFTER_LOAD'


def run(args):
    from .main_window import MainWindow
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName('HANA-RA')
    app.setApplicationDisplayName('HANA-RA')
    app.setOrganizationName('HANA')
    directory = args.dir or os.environ.get('HRS_DIRECTORY', '')
    window = MainWindow(directory=directory, linked=args.linked,
                        autostart_pymol=not (args.no_pymol or os.environ.get('HRS_NO_PYMOL')),
                        structure=args.structure, tables=args.tables)
    window.show()
    window.raise_()
    if os.environ.get(QUIT_AFTER_LOAD):
        def check():
            if window.session.structure is not None and not window.busy:
                print(f'[HRS-TEST] mode={"integrated" if args.linked else "standalone"} '
                      f'structure={window.session.structure_path} '
                      f'hana_gui_imported={"HANA_GUI" in sys.modules} '
                      f'size={window.width()}x{window.height()} '
                      f'tabs={"|".join(window.tabs.tabText(i).replace("&&", "&") for i in range(window.tabs.count()))}',
                      flush=True)
                window.close()
                app.quit()
            else:
                QTimer.singleShot(100, check)
        QTimer.singleShot(100, check)
    return app.exec()
