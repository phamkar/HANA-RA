#!/usr/bin/env bash
# HANA-RA (HANA Restraint Analyzer) - launcher for macOS and Linux.
#
#   ./launch_hana_ra.sh                     choose a HANA folder in the window
#   ./launch_hana_ra.sh --dir ~/HANA/2GJH   open a HANA job directly
#
# Python used, first that applies: $HANA_RA_PYTHON, $HANA_STUDIO_PYTHON, the
# active virtual environment ($VIRTUAL_ENV), the active conda environment
# ($CONDA_PREFIX), then python3 on PATH.  main.py then checks requirements.txt
# and installs what is missing where that is safe (see README.md).

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PY="${HANA_RA_PYTHON:-${HANA_STUDIO_PYTHON:-}}"
if [ -z "$PY" ] && [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/python" ]; then
    PY="$VIRTUAL_ENV/bin/python"
fi
if [ -z "$PY" ] && [ -n "${CONDA_PREFIX:-}" ] && [ -x "$CONDA_PREFIX/bin/python" ]; then
    PY="$CONDA_PREFIX/bin/python"
fi
if [ -z "$PY" ]; then
    PY="$(command -v python3 || command -v python || true)"
fi
if [ -z "$PY" ]; then
    echo "HANA-RA needs Python 3.9 or later, and none was found on this computer." >&2
    echo "Install it from https://www.python.org/downloads/ and start HANA-RA again." >&2
    exit 1
fi

"$PY" "$HERE/main.py" "$@"
status=$?
if [ "$status" -ne 0 ]; then
    echo
    echo "HANA-RA stopped (exit code $status) - the messages above say why."
    if [ -t 0 ] && [ -z "${HRS_NO_PAUSE:-}" ]; then
        read -r -p "Press Return to close. " _
    fi
fi
exit "$status"
