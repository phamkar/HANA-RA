#!/usr/bin/env bash
# macOS: double-click this file in Finder to start HANA-RA in a Terminal window.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/launch_hana_ra.sh" "$@"
