"""Rows for the junit count step of scripts/check.sh (the part that makes a zero-test run red).

The Python snippet is taken out of check.sh itself, so these rows test the shipped code.
The whole-script runs with a planted `os._exit(0)` test module and a planted skip-everything conftest are
rows T5/T6 in tests/test_check_script.py (they need a nested copy of the repo).
"""

import os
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


def run_count(
    tmp_path: Path, xml: str, code: str = COUNT_PY, ci: str | None = None
) -> subprocess.CompletedProcess[str]:
    """`ci` is the value of CI the snippet sees; None = unset (the outer CI value never leaks in)."""
    junit = tmp_path / "junit.xml"
    junit.write_text(xml, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "CI"}
    if ci is not None:
        env["CI"] = ci
    return subprocess.run(
        [sys.executable, "-I", "-c", code, str(junit)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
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
    assert SCRIPT.index('step pytest uv run pytest -c pyproject.toml --junitxml="$junit"') < SCRIPT.index(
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


def test_ci_run_with_a_skipped_test_is_red_local_run_is_green(tmp_path: Path) -> None:
    xml = suite(5, skipped=1)
    local = run_count(tmp_path, xml)
    assert local.returncode == 0
    ci = run_count(tmp_path, xml, ci="true")
    assert ci.returncode == 1
    assert "a test was skipped in CI" in ci.stderr
    assert "junit: tests=5 skipped=1 failures+errors=0" in ci.stdout


@pytest.mark.parametrize("value", ["false", "1", "True", ""])
def test_only_ci_true_exactly_forbids_skips(tmp_path: Path, value: str) -> None:
    assert run_count(tmp_path, suite(5, skipped=1), ci=value).returncode == 0


def test_ci_run_without_skips_is_green(tmp_path: Path) -> None:
    assert run_count(tmp_path, suite(5), ci="true").returncode == 0


def test_null_control_without_the_ci_skip_condition_a_ci_run_with_a_skip_is_green(tmp_path: Path) -> None:
    weakened = COUNT_PY.replace('if skipped > 0 and os.environ.get("CI") == "true":', "if False:")
    assert weakened != COUNT_PY
    assert run_count(tmp_path, suite(5, skipped=1), weakened, ci="true").returncode == 0
    assert run_count(tmp_path, suite(5, skipped=1), ci="true").returncode != 0


# ---- 0m sweep pins (mutants that survived the first sweep) ----------------------------------------------------


def test_sweep_missing_counters_count_as_zero(tmp_path: Path) -> None:
    """A suite element without skipped/failures/errors attributes reads as 0, not as a failure."""
    p = run_count(tmp_path, '<testsuite name="pytest" tests="2"></testsuite>')
    assert p.returncode == 0
    assert "junit: tests=2 skipped=0 failures+errors=0" in p.stdout
    p = run_count(tmp_path, '<testsuites><testsuite name="a" tests="2"></testsuite></testsuites>')
    assert p.returncode == 0


def test_sweep_unreadable_junit_message_names_the_cause(tmp_path: Path) -> None:
    p = run_count(tmp_path, "not xml")
    assert "junit unreadable (pytest did not finish?): " in p.stderr
    p = subprocess.run(
        [sys.executable, "-I", "-c", COUNT_PY, str(tmp_path / "absent.xml")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p.returncode == 1  # a clean exit with the message, not a traceback
    assert (
        p.stderr
        == f"junit unreadable (pytest did not finish?): [Errno 2] No such file or directory: '{tmp_path}/absent.xml'\n"
    )
    assert "Traceback" not in p.stderr


SHIM = """#!/bin/sh
# stands in for uv: every step succeeds; `run pytest --junitxml=P` records P and writes a valid junit file
for a in "$@"; do
    case "$a" in
    --junitxml=*)
        p=${a#--junitxml=}
        echo "$p" > "$SHIM_LOG"
        echo "$*" > "$SHIM_LOG.args"
        echo "${PYTEST_XDIST_AUTO_NUM_WORKERS-unset}" > "$SHIM_LOG.workers"
        if [ "${SHIM_MODE:-}" = drop ]; then
            python3 -c "import os,sys; os.remove(sys.argv[1])" "$p"
            exit 1
        fi
        {
            printf '<testsuite tests="1" skipped="0" failures="0" errors="0">'
            i=0
            while [ "$i" -lt @@SHELL_MIN@@ ]; do
                printf '<testcase classname="tests.test_container_check_shell_pins" name="t%s"/>' "$i"
                i=$((i + 1))
            done
            i=0
            while [ "$i" -lt @@POLICY_MIN@@ ]; do
                printf '<testcase classname="tests.test_container_policy_pins" name="t%s"/>' "$i"
                i=$((i + 1))
            done
            printf '</testsuite>'
        } > "$p"
        ;;
    esac
done
exit 0
"""


def run_check_with_shim(
    tmp_path: Path, mode: str = "", cores: int | None = None, workers: str | None = None
) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    """`cores` is what getconf reports (None: the real one), `workers` the variable of the caller (None: unset)."""
    shim_dir = tmp_path / "shim"
    shim_dir.mkdir()
    uv = shim_dir / "uv"
    uv.write_text(
        SHIM.replace("@@SHELL_MIN@@", str(MIN_SHELL)).replace("@@POLICY_MIN@@", str(MIN_POLICY)), encoding="utf-8"
    )
    uv.chmod(0o755)
    if cores is not None:
        getconf = shim_dir / "getconf"
        getconf.write_text(f'#!/bin/sh\n[ "$*" = _NPROCESSORS_ONLN ] && echo {cores}\n', encoding="utf-8")
        getconf.chmod(0o755)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    log = tmp_path / "shim.log"
    env = {
        "PATH": f"{shim_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(tmpdir),
        "SHIM_LOG": str(log),
        "SHIM_MODE": mode,
        "HOME": str(tmp_path),
    }
    if workers is not None:
        env["PYTEST_XDIST_AUTO_NUM_WORKERS"] = workers
    proc = subprocess.run(
        ["/bin/sh", str(ROOT / "scripts" / "check.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc, tmpdir, log


def test_sweep_check_sh_junit_file_lives_in_tmpdir_and_is_removed_on_exit(tmp_path: Path) -> None:
    proc, tmpdir, log = run_check_with_shim(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[-1] == "check.sh: OK"
    junit = log.read_text(encoding="utf-8").strip()
    assert junit.startswith(f"{tmpdir}/check-junit."), junit
    assert not Path(junit).exists()
    assert list(tmpdir.iterdir()) == []


def test_check_sh_runs_pytest_with_the_one_config_and_then_the_pins_step(tmp_path: Path) -> None:
    proc, _, log = run_check_with_shim(tmp_path)
    assert proc.returncode == 0, proc.stderr
    args = Path(f"{log}.args").read_text(encoding="utf-8").split()
    assert args[:4] == ["run", "pytest", "-c", "pyproject.toml"]
    assert args[5:] == ["-n", "auto", "--dist", "worksteal", "--max-worker-restart=0"]
    assert "check.sh: step pins" in proc.stdout.splitlines()
    assert proc.stdout.index("check.sh: step count") < proc.stdout.index("check.sh: step pins")


@pytest.mark.parametrize(("cores", "workers"), [(1, 1), (2, 2), (4, 3), (8, 6), (10, 6), (64, 6)])
def test_check_sh_leaves_cores_free_and_never_starts_more_than_six_workers(
    tmp_path: Path, cores: int, workers: int
) -> None:
    proc, _, log = run_check_with_shim(tmp_path, cores=cores)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == f"{workers}\n"


@pytest.mark.parametrize("workers", ["0", "9"])
def test_the_variable_of_xdist_overrides_the_number_of_workers(tmp_path: Path, workers: str) -> None:
    proc, _, log = run_check_with_shim(tmp_path, cores=4, workers=workers)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == f"{workers}\n"


@pytest.mark.parametrize("workers", ["", "rubbish", "1.5", "-1", "4 ", "0x4"])
def test_a_value_that_is_no_number_falls_back_to_the_capped_default(tmp_path: Path, workers: str) -> None:
    # xdist itself would ignore it and start one worker per core
    proc, _, log = run_check_with_shim(tmp_path, cores=64, workers=workers)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == "6\n"


def test_ci_runs_main_in_one_process_and_pull_requests_in_parallel() -> None:
    # a failure that depends on the order of the tests can hide between workers; the run after a merge shows it.
    # An empty value is the default of check.sh.
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    line = "      PYTEST_XDIST_AUTO_NUM_WORKERS: ${{ github.event_name == 'push' && '0' || '' }}\n"
    check_job = text[text.index("\n  check:\n") : text.index("\n  container:\n")]
    assert line in check_job[check_job.index("    env:\n") : check_job.index("    steps:\n")]
    assert "  push:\n    branches: [main]\n" in text
    assert text.count("PYTEST_XDIST_AUTO_NUM_WORKERS") == 1


MATCH_PINS = re.search(r"PINS_PY='\n(.*?)\n'\n", SCRIPT, re.DOTALL)
assert MATCH_PINS, "PINS_PY block not found in scripts/check.sh"
PINS_PY = MATCH_PINS.group(1)
SHELL_MOD = "tests.test_container_check_shell_pins"
POLICY_MOD = "tests.test_container_policy_pins"


def pin_minimums(code: str) -> tuple[int, int]:
    found = re.search(rf'"{SHELL_MOD}": (\d+), "{POLICY_MOD}": (\d+)', code)
    assert found, "MINIMUM dict not found in the pins step of scripts/check.sh"
    return int(found.group(1)), int(found.group(2))


# the minimums come from check.sh itself, so a raised minimum moves the boundary rows with it
MIN_SHELL, MIN_POLICY = pin_minimums(PINS_PY)
# this literal does not move: a changed minimum in check.sh is red until it is changed here as well
REVIEWED_MINIMUMS = (106, 88)


def test_the_pin_minimums_are_the_reviewed_numbers() -> None:
    assert (MIN_SHELL, MIN_POLICY) == REVIEWED_MINIMUMS


@pytest.mark.parametrize(("module", "least"), [(SHELL_MOD, 106), (POLICY_MOD, 88)])
def test_null_control_a_lowered_pin_minimum_is_not_the_reviewed_number(module: str, least: int) -> None:
    old = f'"{module}": {least}'
    assert PINS_PY.count(old) == 1
    assert pin_minimums(PINS_PY.replace(old, f'"{module}": {least - 1}', 1)) != REVIEWED_MINIMUMS


def cases(module: str, n: int, skipped: bool = False) -> str:
    body = "<skipped/>" if skipped else ""
    return "".join(f'<testcase classname="{module}" name="t{i}">{body}</testcase>' for i in range(n))


def pins_xml(shell: int, policy: int, skipped: bool = False) -> str:
    return (
        f'<testsuites><testsuite name="pytest" tests="1">{cases(SHELL_MOD, shell, skipped)}'
        f'{cases(POLICY_MOD, policy, skipped)}<testcase classname="tests.test_other" name="x"/>'
        "</testsuite></testsuites>"
    )


def run_pins(tmp_path: Path, xml: str, code: str = PINS_PY) -> subprocess.CompletedProcess[str]:
    return run_count(tmp_path, xml, code)


def test_pins_exact_minimum_is_green_and_skipped_cases_still_count(tmp_path: Path) -> None:
    p = run_pins(tmp_path, pins_xml(MIN_SHELL, MIN_POLICY))
    assert p.returncode == 0, p.stderr
    assert p.stdout == f"pins: {SHELL_MOD}={MIN_SHELL}, {POLICY_MOD}={MIN_POLICY}\n"
    assert run_pins(tmp_path, pins_xml(MIN_SHELL, MIN_POLICY, skipped=True)).returncode == 0


@pytest.mark.parametrize(
    ("shell", "policy", "named"),
    [
        (MIN_SHELL - 1, MIN_POLICY, SHELL_MOD),
        (MIN_SHELL, MIN_POLICY - 1, POLICY_MOD),
        (0, MIN_POLICY, SHELL_MOD),
        (MIN_SHELL, 0, POLICY_MOD),
        (MIN_SHELL - 1, MIN_POLICY - 1, SHELL_MOD),
    ],
)
def test_pins_a_module_below_its_minimum_is_red_and_named(tmp_path: Path, shell: int, policy: int, named: str) -> None:
    p = run_pins(tmp_path, pins_xml(shell, policy))
    assert p.returncode == 1
    assert p.stderr.startswith("pin tests missing from the run: ")
    assert named in p.stderr
    assert (f"{SHELL_MOD}:" in p.stderr) is (shell < MIN_SHELL)
    assert (f"{POLICY_MOD}:" in p.stderr) is (policy < MIN_POLICY)


def test_pins_module_names_are_matched_exactly(tmp_path: Path) -> None:
    xml = f"<testsuite>{cases(SHELL_MOD + '_x', MIN_SHELL)}{cases(POLICY_MOD, MIN_POLICY)}</testsuite>"
    p = run_pins(tmp_path, xml)
    assert p.returncode == 1
    assert f"{SHELL_MOD}: 0 < {MIN_SHELL}" in p.stderr


def test_pins_missing_junit_file_is_red_with_a_message_not_a_traceback(tmp_path: Path) -> None:
    p = subprocess.run(
        [sys.executable, "-I", "-c", PINS_PY, str(tmp_path / "absent.xml")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p.returncode == 1
    assert p.stderr.startswith("junit unreadable (pytest did not finish?): ")
    assert "Traceback" not in p.stderr


def test_check_sh_runs_the_pins_step_isolated_and_last() -> None:
    assert SCRIPT.rstrip().endswith('step pins python3 -I -c "$PINS_PY" "$junit"\n\necho "check.sh: OK"'.rstrip())


@pytest.mark.parametrize("xml", ["", "not xml"])
def test_pins_unreadable_junit_is_red_and_says_so(tmp_path: Path, xml: str) -> None:
    p = run_pins(tmp_path, xml)
    assert p.returncode == 1
    assert p.stderr.startswith("junit unreadable (pytest did not finish?): ")


def test_sweep_check_sh_exit_trap_stays_quiet_when_the_junit_file_is_already_gone(tmp_path: Path) -> None:
    proc, tmpdir, log = run_check_with_shim(tmp_path, mode="drop")
    assert proc.returncode == 1
    assert proc.stderr.splitlines() == ["check.sh: FAILED at pytest"]
    assert list(tmpdir.iterdir()) == []


def test_sweep_nested_testsuite_is_not_counted_twice(tmp_path: Path) -> None:
    """A testsuite root is read as it is; its nested suites are already part of its own counters."""
    xml = (
        '<testsuite name="outer" tests="2" skipped="0" failures="0" errors="0">'
        '<testsuite name="inner" tests="1" skipped="0" failures="0" errors="0"></testsuite></testsuite>'
    )
    p = run_count(tmp_path, xml)
    assert p.returncode == 0
    assert "junit: tests=2 skipped=0 failures+errors=0" in p.stdout


def nested(outer: int, outer_skipped: int, inner: int, inner_skipped: int) -> str:
    return (
        f'<testsuites><testsuite name="outer" tests="{outer}" skipped="{outer_skipped}" failures="0" errors="0">'
        f'<testsuite name="inner" tests="{inner}" skipped="{inner_skipped}" failures="0" errors="0"></testsuite>'
        "</testsuite></testsuites>"
    )


@pytest.mark.parametrize(
    ("xml", "code"),
    [
        (nested(3, 3, 1, 1), 1),  # all skipped, nested: still "no test ran"
        (nested(2, 0, 1, 0), 0),  # a real test: green
    ],
    ids=["all-skipped-is-red", "one-real-test-is-green"],
)
def test_sweep_testsuites_root_with_nested_suites(tmp_path: Path, xml: str, code: int) -> None:
    # counts may double for nested testsuites; only the red/green outcome is pinned
    assert run_count(tmp_path, xml).returncode == code
