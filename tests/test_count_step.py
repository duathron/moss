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
        "not xml",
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


@pytest.mark.parametrize(
    "value",
    [
        "1",
    ],
)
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
        echo '<testsuite tests="1" skipped="0" failures="0" errors="0"><testcase name="t"/></testsuite>' > "$p"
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
    uv.write_text(SHIM, encoding="utf-8")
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


def test_check_sh_runs_pytest_with_the_one_config_and_then_the_count_step(tmp_path: Path) -> None:
    proc, _, log = run_check_with_shim(tmp_path)
    assert proc.returncode == 0, proc.stderr
    args = Path(f"{log}.args").read_text(encoding="utf-8").split()
    assert args[:4] == ["run", "pytest", "-c", "pyproject.toml"]
    assert args[5:] == ["-n", "auto", "--dist", "worksteal", "--max-worker-restart=0"]
    assert proc.stdout.index("check.sh: step pytest\n") < proc.stdout.index("check.sh: step count\n")


@pytest.mark.parametrize(("cores", "workers"), [(4, 3), (64, 6)])
def test_check_sh_leaves_cores_free_and_never_starts_more_than_six_workers(
    tmp_path: Path, cores: int, workers: int
) -> None:
    proc, _, log = run_check_with_shim(tmp_path, cores=cores)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == f"{workers}\n"


@pytest.mark.parametrize(
    "workers",
    [
        "0",
    ],
)
def test_the_variable_of_xdist_overrides_the_number_of_workers(tmp_path: Path, workers: str) -> None:
    proc, _, log = run_check_with_shim(tmp_path, cores=4, workers=workers)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == f"{workers}\n"


@pytest.mark.parametrize(
    "workers",
    [
        "rubbish",
    ],
)
def test_a_value_that_is_no_number_falls_back_to_the_capped_default(tmp_path: Path, workers: str) -> None:
    # xdist itself would ignore it and start one worker per core
    proc, _, log = run_check_with_shim(tmp_path, cores=64, workers=workers)
    assert proc.returncode == 0, proc.stderr
    assert Path(f"{log}.workers").read_text(encoding="utf-8") == "6\n"


WORKERS_LINE = "      PYTEST_XDIST_AUTO_NUM_WORKERS: ${{ github.event_name == 'pull_request' && '3' || '0' }}\n"


def has_the_workers_line(text: str) -> bool:
    """Exactly one line sets the variable, and it stands in the `env` of the job `check`, above its steps."""
    check_job = text[text.index("\n  check:\n") : text.index("\n  pi:\n")]
    env = check_job[check_job.index("    env:\n") : check_job.index("    steps:\n")]
    return WORKERS_LINE in env and text.count("PYTEST_XDIST_AUTO_NUM_WORKERS") == 1


def test_ci_runs_the_tests_in_one_process_but_for_a_pull_request() -> None:
    # a failure that depends on the order of the tests can hide between workers; main and every night must show it
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert has_the_workers_line(text)
    for wrong in (
        text.replace("'0' }}", "'3' }}"),
        text.replace("== 'pull_request' && '3'", "!= 'pull_request' && '3'"),
        text.replace(WORKERS_LINE, ""),
        text.replace(WORKERS_LINE, "").replace("    steps:\n", f"    steps:\n{WORKERS_LINE}", 1),
        text.replace("\n  pi:\n", f"\n  pi:\n    env:\n{WORKERS_LINE}"),
    ):
        assert wrong != text and not has_the_workers_line(wrong)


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
    ],
    ids=["all-skipped-is-red"],
)
def test_sweep_testsuites_root_with_nested_suites(tmp_path: Path, xml: str, code: int) -> None:
    # counts may double for nested testsuites; only the red/green outcome is pinned
    assert run_count(tmp_path, xml).returncode == code
