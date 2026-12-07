"""Rows for the junit count step of scripts/check.sh (the part that makes a zero-test run red).

The Python snippet is taken out of check.sh itself, so these rows test the shipped code.
The whole-script runs with a planted `os._exit(0)` test module and a planted skip-everything conftest are
rows T5/T6 in tests/test_check_script.py (they need a nested copy of the repo).
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
MATCH = re.search(r"COUNT_PY='\n(.*?)\n'\n", SCRIPT, re.DOTALL)
assert MATCH, "COUNT_PY block not found in scripts/check.sh"
COUNT_PY = MATCH.group(1)


def run_count(tmp_path: Path, xml: str, code: str = COUNT_PY) -> subprocess.CompletedProcess[str]:
    junit = tmp_path / "junit.xml"
    junit.write_text(xml, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", "-c", code, str(junit)], capture_output=True, text=True, timeout=30, check=False
    )


def suite(tests: int, skipped: int = 0, failures: int = 0, errors: int = 0) -> str:
    return (
        f'<?xml version="1.0"?><testsuites><testsuite name="pytest" errors="{errors}" failures="{failures}" '
        f'skipped="{skipped}" tests="{tests}"></testsuite></testsuites>'
    )


def test_ok(tmp_path: Path) -> None:
    p = run_count(tmp_path, suite(5, skipped=1))
    assert p.returncode == 0
    assert "tests=5 skipped=1 failures+errors=0" in p.stdout


@pytest.mark.parametrize(
    "xml",
    [
        suite(0),
        suite(3, skipped=3),
        suite(3, failures=1),
        suite(3, errors=1),
        "",
        "not xml",
        "<testsuites></testsuites>",
    ],
)
def test_red(tmp_path: Path, xml: str) -> None:
    assert run_count(tmp_path, xml).returncode != 0


def test_missing_file_is_red(tmp_path: Path) -> None:
    p = subprocess.run(
        [sys.executable, "-I", "-c", COUNT_PY, str(tmp_path / "absent.xml")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p.returncode != 0


def test_bare_testsuite_root_is_read(tmp_path: Path) -> None:
    xml = '<testsuite name="pytest" errors="0" failures="0" skipped="0" tests="2"></testsuite>'
    assert run_count(tmp_path, xml).returncode == 0


def test_check_script_runs_the_count_step_after_pytest() -> None:
    assert SCRIPT.index('step pytest uv run pytest --junitxml="$junit"') < SCRIPT.index(
        'step count python3 -I -c "$COUNT_PY" "$junit"'
    )


@pytest.mark.parametrize("xml", ["", "not xml"])
def test_unreadable_junit_says_so(tmp_path: Path, xml: str) -> None:
    p = run_count(tmp_path, xml)
    assert p.returncode != 0
    assert "junit unreadable" in p.stderr


def test_null_control_without_the_zero_test_condition_an_all_skipped_run_is_green(tmp_path: Path) -> None:
    weakened = COUNT_PY.replace("total - skipped <= 0 or ", "")
    assert weakened != COUNT_PY
    assert run_count(tmp_path, suite(3, skipped=3), weakened).returncode == 0
    assert run_count(tmp_path, suite(0), weakened).returncode == 0
    assert run_count(tmp_path, suite(3, skipped=3)).returncode != 0
