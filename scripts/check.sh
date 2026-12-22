#!/bin/sh
# The check list. CI and humans run only this script.
# Pytest runs under a per-test timeout (pyproject.toml: timeout = 30). Never raise it to 0.
# After pytest the junit file must show tests that really ran: a test module that ends the
# process with exit code 0 (os._exit(0)) makes pytest return 0 with zero tests, and writes no junit.
# (With workers that ends the workers and pytest is red itself; it still holds for a conftest and for zero workers.)
# With CI=true no test may be skipped (the shell pins skip on macOS, so a local run allows skips).
set -eu

step() {
    name=$1
    shift
    echo "check.sh: step $name"
    "$@" || {
        echo "check.sh: FAILED at $name" >&2
        exit 1
    }
}

junit=$(mktemp "${TMPDIR:-/tmp}/check-junit.XXXXXX")
trap 'rm -f "$junit"' EXIT

COUNT_PY='
import os
import sys
import xml.etree.ElementTree as ET

try:
    root = ET.parse(sys.argv[1]).getroot()
except (ET.ParseError, OSError) as exc:
    sys.exit(f"junit unreadable (pytest did not finish?): {exc}")
suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
total, skipped, bad = (sum(int(s.get(k, 0)) for s in suites) for k in ("tests", "skipped", "failures"))
bad += sum(int(s.get("errors", 0)) for s in suites)
print(f"junit: tests={total} skipped={skipped} failures+errors={bad}")
if total - skipped <= 0 or bad > 0:
    sys.exit("no test ran, or a test failed")
if skipped > 0 and os.environ.get("CI") == "true":
    sys.exit("a test was skipped in CI (skips are allowed only on a local run)")
'

# The two container pin files must show at least this many tests (skipped ones count, they are still in the junit
# file). A PR-added conftest.py (collect_ignore, deselect) or a CLI option cannot drop them without a red run.
# Raise the numbers when tests are added to these files; lowering them needs a reviewed change here.
PINS_PY='
import sys
import xml.etree.ElementTree as ET

MINIMUM = {"tests.test_container_check_shell_pins": 106, "tests.test_container_policy_pins": 88}
try:
    root = ET.parse(sys.argv[1]).getroot()
except (ET.ParseError, OSError) as exc:
    sys.exit(f"junit unreadable (pytest did not finish?): {exc}")
seen = {}
for case in root.iter("testcase"):
    seen[case.get("classname", "")] = seen.get(case.get("classname", ""), 0) + 1
short = [f"{name}: {seen.get(name, 0)} < {least}" for name, least in MINIMUM.items() if seen.get(name, 0) < least]
if short:
    sys.exit("pin tests missing from the run: " + "; ".join(short))
print("pins: " + ", ".join(f"{name}={seen[name]}" for name in MINIMUM))
'

# Pytest runs on several cores (pytest-xdist): three quarters of the cores, at most 6, so the machine stays usable and
# the memory small. PYTEST_XDIST_AUTO_NUM_WORKERS, the variable of xdist itself, overrides it (0 = one process). Anything
# but digits is replaced by the default: xdist would ignore it and start one worker per core.
# `--max-worker-restart=0`: a crashed worker ends the run, it is never replaced. xdist calls a run green when a worker
# breaks after its last report; tests/conftest.py makes it red for a lost worker, an exit status other than 0 and a
# thread that never ends.
cores=$(getconf _NPROCESSORS_ONLN)
workers=$((cores - cores / 4))
if [ "$workers" -gt 6 ]; then workers=6; fi
case "${PYTEST_XDIST_AUTO_NUM_WORKERS:-}" in
'' | *[!0-9]*) PYTEST_XDIST_AUTO_NUM_WORKERS=$workers ;;
esac
export PYTEST_XDIST_AUTO_NUM_WORKERS

# `-c pyproject.toml`: the one pytest config. A PR-added pytest.ini, tox.ini or setup.cfg (they win over
# pyproject.toml) cannot change the options, the timeout or the test paths.
step sync uv sync --locked
step format uv run ruff format --check .
step lint uv run ruff check .
# zizmor `--collect=all`: a .gitignore in the workflows directory must not hide a tracked workflow, GitHub runs it.
step zizmor uv run zizmor --offline --no-progress --persona=regular --strict-collection --collect=all --config .github/zizmor.yml .github/workflows/
step pytest uv run pytest -c pyproject.toml --junitxml="$junit" -n auto --dist worksteal --max-worker-restart=0
step count python3 -I -c "$COUNT_PY" "$junit"
step pins python3 -I -c "$PINS_PY" "$junit"

echo "check.sh: OK"
