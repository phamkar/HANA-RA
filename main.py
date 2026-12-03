#!/usr/bin/env python3
"""HANA-RA (HANA Restraint Analyzer) - the one entry point for both modes.

    python3 HANA_RA/main.py                       standalone; choose a folder in the window
    python3 HANA_RA/main.py --dir JOB_FOLDER      standalone, on a HANA job
    python3 -m HANA_RA --dir JOB_FOLDER           the same, from the repository root
    hana-ra --dir JOB_FOLDER                      the same, after pip install ".[studio]"
    launch_hana_ra.sh / launch_hana_ra.bat        the same, double-clickable

HANA's "Analyze Structure & Restraints" button starts this same file
(integration/hana_launcher.py) with --dir, --structure and --linked.

Only the standard library is imported until startup/bootstrap.py has made
sure HANA-RA's packages (requirements.txt) are installed - importing this
module never opens a window.
"""
import argparse
import importlib
import os
import sys


def _package():
    """This package, whether run as a module, a console script or a plain file."""
    if __package__:
        return importlib.import_module(__package__)
    here = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(here)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    return importlib.import_module(os.path.basename(here))


def parse_args(argv, version='?'):
    parser = argparse.ArgumentParser(
        prog='hana-ra',
        description='HANA-RA (HANA Restraint Analyzer): analyse and edit the NMR '
                    'distance restraints of a HANA homodimer structure.')
    parser.add_argument('--dir', default='', help='HANA job folder (or its '
                        'HANA_Best_Results, or any folder with a PDB and .tbl files)')
    parser.add_argument('--structure', default='', help='the PDB to analyse (default: '
                        'the one HANA designates as final, or a choice)')
    parser.add_argument('--tables', nargs='+', default=None, metavar='TBL',
                        help='the restraint tables to load (default: detected)')
    parser.add_argument('--no-pymol', action='store_true',
                        help='do not open PyMOL automatically')
    parser.add_argument('--linked', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--version', action='version',
                        version=f'HANA-RA (HANA Restraint Analyzer) {version}')
    return parser.parse_args(argv)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pkg = _package()
    args = parse_args(argv, pkg.__version__)
    bootstrap = importlib.import_module(pkg.__name__ + '.startup.bootstrap')
    code = bootstrap.ensure_environment(argv, main_path=os.path.abspath(__file__))
    if code is not None:
        return code
    app = importlib.import_module(pkg.__name__ + '.gui.app')
    return app.run(args)


if __name__ == '__main__':
    sys.exit(main())
