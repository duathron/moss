#!/bin/sh
# The check list. CI and humans run only this script.
# Pytest runs under a per-test timeout (pyproject.toml: timeout = 30). Never raise it to 0.
# After pytest the junit file must show tests that really ran: a test module that ends the
# process with exit code 0 (os._exit(0)) makes pytest return 0 with zero tests, and writes no junit.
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

# `-c pyproject.toml`: the one pytest config. A PR-added pytest.ini, tox.ini or setup.cfg (they win over
# pyproject.toml) cannot change the options, the timeout or the test paths.
step sync uv sync --locked
step format uv run ruff format --check .
step lint uv run ruff check .
# zizmor `--collect=all`: a .gitignore in the workflows directory must not hide a tracked workflow, GitHub runs it.
step zizmor uv run zizmor --offline --no-progress --persona=regular --strict-collection --collect=all --config .github/zizmor.yml .github/workflows/
step pytest uv run pytest -c pyproject.toml --junitxml="$junit"
step count python3 -I -c "$COUNT_PY" "$junit"
step pins python3 -I -c "$PINS_PY" "$junit"

echo "check.sh: OK"
