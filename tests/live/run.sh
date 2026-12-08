#!/bin/sh
# Live container tests (part 0h, rows L1-L11). Needs a Docker daemon; refuses if a moss project already exists.
# Stdlib only: the CI job `container` has no uv and no pytest. Fixed count, 0 skipped (checked in the test file).
set -eu

here=$(cd "$(dirname "$0")" && pwd)
PY=""
for candidate in /usr/bin/python3 /opt/homebrew/bin/python3; do
    if [ -x "$candidate" ] && "$candidate" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        PY=$candidate
        break
    fi
done
if [ -z "$PY" ]; then
    echo "run.sh: no python3 >= 3.12 in /usr/bin or /opt/homebrew/bin" >&2
    exit 3
fi
exec "$PY" -I "$here/test_container_live.py"
