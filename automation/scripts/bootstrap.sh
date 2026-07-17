#!/bin/sh

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1

if command -v python3 >/dev/null 2>&1; then
    exec python3 -B "$SCRIPT_DIR/bootstrap.py" "$@"
fi
if command -v python >/dev/null 2>&1; then
    exec python -B "$SCRIPT_DIR/bootstrap.py" "$@"
fi

echo "ERROR: Python 3 is required." >&2
exit 127
