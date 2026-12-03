"""What differs between Windows, macOS and Linux, in one place.

Standard library only (used before HANA-RA's packages exist, and by HANA's
window).

* :func:`background_popen_kwargs` - start a helper process (PyMOL, pip, the
  analyzer itself) so that it outlives a closed parent window and does not
  receive its Ctrl+C: a new session on POSIX, a new process group on Windows,
  where a console program also gets no console window of its own.
* :func:`hana_home`, :func:`load_settings`, :func:`save_settings` - the
  ~/.hana folder and the settings file HANA's window also uses
  (gui_settings.json), so a PyMOL chosen in either is known to both.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'


def background_popen_kwargs(hide_console=True):
    """Popen arguments for a process that must live on its own."""
    if IS_WINDOWS:
        flags = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200)
        if hide_console:
            flags |= getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        return {'creationflags': flags}
    return {'start_new_session': True}


def hana_home():
    """~/.hana (HANA's per-user folder; HANA-RA shares it)."""
    return Path.home() / '.hana'


def settings_path():
    return hana_home() / 'gui_settings.json'


def load_settings():
    try:
        with open(settings_path(), encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    """Merge *changes* into gui_settings.json (written atomically)."""
    data = load_settings()
    data.update(changes)
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.json.tmp')
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def python_in_venv(python):
    """The interpreter inside a venv/conda folder: bin/python or Scripts\\python.exe."""
    root = Path(python)
    for sub in (('bin', 'python'), ('bin', 'python3'), ('Scripts', 'python.exe'),
                ('python.exe',)):
        candidate = root.joinpath(*sub)
        if candidate.is_file():
            return str(candidate)
    return None
