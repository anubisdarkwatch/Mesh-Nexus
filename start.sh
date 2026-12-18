#!/bin/sh
set -eu
cd "$(dirname "$0")"
for py in python3.12 python3.13 python3.11 python3; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(not (3,11) <= sys.version_info[:2] <= (3,13))' 2>/dev/null; then
        exec "$py" -B start.py "$@"
    fi
done
echo "Install Python 3.11, 3.12 or 3.13 with venv support. See START-HERE.html." >&2
exit 1
