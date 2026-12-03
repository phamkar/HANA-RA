"""HANA Restraint Studio - restraint analysis for HANA homodimer structures.

Importable as ``HANA_RA`` from the repository root, or as
``hana_ra`` once installed with ``pip install ".[studio]"``.
All imports inside the package are relative, so both names work.

    core/           parsing, detection, evaluation, export (no GUI)
    gui/            the PySide6 window
    visualization/  the PyMOL link
    integration/    how the HANA window starts the studio (stdlib only)
"""

__version__ = '2.0.0'
