"""Null controls for scripts/check.sh.

Each control plants one defect in a throw-away copy of the repository and asserts that
check.sh fails at exactly the expected step (return code AND last output line).
This file is never copied into the nested copy, so the nested run cannot recurse.
"""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(600)

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_KEYS = ("PATH", "HOME", "UV_PYTHON", "UV_CACHE_DIR", "TMPDIR")


def make_copy(dst: Path, root: Path = REPO_ROOT) -> Path:
    # Rule: the copy keeps every file except the test modules (tests/test_*.py, this one too); the nested runs prove
    # check.sh, the outer run executes the real suite once.
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    for rel in sorted({e for e in listing.split("\0") if e}):
        if re.fullmatch(r"tests/test_[^/]*\.py", rel):
            continue
        src = root / rel
        if src.is_symlink() or not src.is_file():
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target, follow_symlinks=False)
    return dst


def run_check(
    copy: Path,
    timeout: float = 240,
    on_start: Callable[[int], None] | None = None,
    workers: int = 2,
) -> tuple[int, str]:
    # two workers: the smallest parallel run, because this file itself runs next to the other workers of the outer run
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ} | {"PYTEST_XDIST_AUTO_NUM_WORKERS": str(workers)}
    proc = subprocess.Popen(
        ["sh", "scripts/check.sh"],
        cwd=copy,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        if on_start is not None:
            on_start(os.getpgid(proc.pid))
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out.decode("utf-8", errors="replace")
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def last_line(output: str) -> str:
    lines = [ln for ln in output.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def assert_failed_at(copy: Path, step: str, workers: int = 2) -> None:
    rc, out = run_check(copy, workers=workers)
    assert rc != 0, out
    assert last_line(out) == f"check.sh: FAILED at {step}", out


STAND_IN = """import pytest


@pytest.mark.parametrize("i", range(40))
def test_i(i: int) -> None:
    pass
"""


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """A copy with one module of trivial tests in place of the suite: the outer run does the real tests."""
    copy = make_copy(tmp_path / "copy")
    (copy / "tests/test_stand_in.py").write_text(STAND_IN)
    return copy


def test_check_green_on_clean_copy(copy: Path) -> None:
    rc, out = run_check(copy)
    assert rc == 0, out
    assert last_line(out) == "check.sh: OK", out


def test_check_red_on_format_error(copy: Path) -> None:
    with (copy / "src/moss/__init__.py").open("a") as f:
        f.write("x  =  1\n")
    assert_failed_at(copy, "format")


def test_check_red_on_lint_error(copy: Path) -> None:
    with (copy / "src/moss/__init__.py").open("a") as f:
        f.write("import os\n")
    assert_failed_at(copy, "lint")


def test_check_red_on_failing_test(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text('def test_planted() -> None:\n    raise AssertionError("planted")\n')
    assert_failed_at(copy, "pytest")


def test_check_red_on_lock_drift(copy: Path) -> None:
    pyproject = copy / "pyproject.toml"
    text = pyproject.read_text()
    assert "dependencies = []" in text
    pyproject.write_text(text.replace("dependencies = []", 'dependencies = ["tomli"]', 1))
    assert_failed_at(copy, "sync")


def test_run_check_kills_group_on_timeout(copy: Path) -> None:
    (copy / "scripts/check.sh").write_text("sleep 60 & sleep 60\n")
    pgids: list[int] = []
    with pytest.raises(subprocess.TimeoutExpired):
        run_check(copy, timeout=2, on_start=pgids.append)
    assert len(pgids) == 1
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.killpg(pgids[0], 0)
        except ProcessLookupError, PermissionError:  # macOS: EPERM once the group is only zombies
            return
        time.sleep(0.1)
    pytest.fail("process group survived")


# T5: a test module that ends the process with exit code 0 (pytest returns 0 with zero tests).
PLANT_EXIT = "import os\n\nos._exit(0)\n"
# T6: a conftest that skips every test (pytest returns 0, junit shows tests == skipped).
# (no import: it is appended to the real conftest, and an import below code would fail lint before the count step)
PLANT_SKIP = 'def pytest_collection_modifyitems(items):\n    for item in items:\n        item.add_marker("skip")\n'


def test_check_red_at_pytest_on_planted_process_exit_in_every_worker(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text(PLANT_EXIT)
    assert_failed_at(copy, "pytest")


# every worker ends with exit code 0 after its last test: no test is lost, and xdist alone calls that green
PLANT_EXIT_AT_THE_END = """@pytest.hookimpl(specname="pytest_sessionfinish", tryfirst=True)
def pytest_planted_end() -> None:
    import os

    if os.environ.get("PYTEST_XDIST_WORKER"):
        os._exit(0)
"""


def test_check_red_when_a_worker_ends_in_a_test(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text("import os\n\n\ndef test_planted() -> None:\n    os._exit(0)\n")
    assert_failed_at(copy, "pytest")


def test_null_control_without_the_conftest_hook_that_worker_end_is_green(copy: Path) -> None:
    plant_conftest(copy, PLANT_EXIT_AT_THE_END)
    conftest = copy / "tests/conftest.py"
    text = conftest.read_text()
    assert text.count("session.exitstatus = 1") == 1
    conftest.write_text(text.replace("session.exitstatus = 1", "pass"))
    rc, out = run_check(copy)
    assert rc == 0, out


PLANT_THREAD = """import threading


def test_planted() -> None:
    threading.Thread(target=threading.Event().wait, name="planted-thread").start()
"""


def test_check_red_on_a_thread_that_never_ends(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text(PLANT_THREAD)
    # the shipped waits are 5 s for the thread and 10 s for the worker; half a second and one second here
    conftest = copy / "tests/conftest.py"
    text = conftest.read_text()
    assert text.count("\nTHREAD_GRACE = 5.0") == 1
    conftest.write_text(text.replace("\nTHREAD_GRACE = 5.0", "\nTHREAD_GRACE = 0.5"))
    plant_conftest(copy, "from xdist.workermanage import NodeManager  # noqa: E402\n\nNodeManager.EXIT_TIMEOUT = 1\n")
    rc, out = run_check(copy)
    assert rc != 0, out
    assert last_line(out) == "check.sh: FAILED at pytest", out
    assert "threads still run at the end of the worker: planted-thread" in out


def test_check_red_on_an_internal_error_in_a_worker(copy: Path) -> None:
    # xdist calls the run green when the error comes at the last test and the other worker is done: few trivial tests
    # and the wait make that the case. On a full machine it can be red by itself, then without the line of conftest.py.
    (copy / "tests/test_planted.py").write_text("def test_planted() -> None:\n    pass\n")
    plant_conftest(
        copy,
        """@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item):
    yield
    if item.name == "test_planted":
        time.sleep(1)
        raise RuntimeError("planted")
""",
    )
    rc, out = run_check(copy)
    assert rc != 0, out
    assert last_line(out) == "check.sh: FAILED at pytest", out
    assert "INTERNALERROR> " in out


PLANT_LOCK_STATE = """import os
from pathlib import Path

import netguard

ON = all(getattr(o, a) is netguard._WRAPPERS.get(n) for n, (o, a) in netguard.GUARDED.items())
Path("lock-" + os.environ["PYTEST_XDIST_WORKER"]).write_text(str(ON))
"""


@pytest.mark.parametrize("installed", [True, False])
def test_the_network_lock_is_on_in_every_worker_before_the_first_test_file(copy: Path, installed: bool) -> None:
    # False is the null control: without the line in conftest.py every worker reads its test files with the lock off
    (copy / "tests/test_a_first.py").write_text(PLANT_LOCK_STATE)
    conftest = copy / "tests/conftest.py"
    text = conftest.read_text()
    assert text.count("\nnetguard.install()") == 1
    if not installed:
        conftest.write_text(text.replace("\nnetguard.install()", "\nlen(netguard.GUARDED)"))
    _, out = run_check(copy, workers=3)
    states = {p.name: p.read_text() for p in copy.glob("lock-*")}
    assert states == dict.fromkeys(("lock-gw0", "lock-gw1", "lock-gw2"), str(installed)), out


@pytest.mark.parametrize(
    "workers",
    [
        2,
    ],
)
def test_check_red_on_a_hanging_test_and_no_process_stays(copy: Path, workers: int) -> None:
    # the shipped limit is 30 s; two seconds here, so the test stays short
    pyproject = copy / "pyproject.toml"
    text = pyproject.read_text()
    assert text.count("timeout = 30\n") == 1
    pyproject.write_text(text.replace("timeout = 30\n", "timeout = 2\n"))
    (copy / "tests/test_planted.py").write_text("import time\n\n\ndef test_planted() -> None:\n    time.sleep(10**6)\n")
    # run_check reads until every process that holds the output is gone: a worker left behind is a TimeoutExpired here
    rc, out = run_check(copy, timeout=120, workers=workers)
    assert rc != 0, out
    assert last_line(out) == "check.sh: FAILED at pytest", out
    assert "Timeout" in out


def plant_conftest(copy: Path, text: str) -> None:
    """Adds the plant to the real tests/conftest.py (replacing it would switch the network guard off in the copy)."""
    conftest = copy / "tests/conftest.py"
    conftest.write_text(conftest.read_text() + "\n\n" + text)


def test_check_red_at_count_on_planted_skip_everything_conftest(copy: Path) -> None:
    plant_conftest(copy, PLANT_SKIP)
    assert_failed_at(copy, "count")


# F2: a PR-added pytest config that drops a failing test without a skip.
# pytest.ini wins over pyproject.toml; tox.ini and setup.cfg rank below it, so only pytest.ini can override the options.
DROP_TEST_INI = "[pytest]\ntimeout = 30\naddopts = --ignore=tests/test_planted.py\n"


def plant_ini_that_drops_a_failing_test(copy: Path) -> None:
    (copy / "pytest.ini").write_text(DROP_TEST_INI)
    (copy / "tests/test_planted.py").write_text('def test_planted() -> None:\n    raise AssertionError("planted")\n')


def test_check_ignores_a_planted_pytest_ini(copy: Path) -> None:
    plant_ini_that_drops_a_failing_test(copy)
    assert_failed_at(copy, "pytest")


def test_null_control_without_dash_c_a_planted_pytest_ini_drops_the_failing_test(copy: Path) -> None:
    script = copy / "scripts/check.sh"
    text = script.read_text()
    assert "uv run pytest -c pyproject.toml --junitxml" in text
    script.write_text(text.replace("uv run pytest -c pyproject.toml --junitxml", "uv run pytest --junitxml"))
    plant_ini_that_drops_a_failing_test(copy)
    rc, out = run_check(copy)
    assert rc == 0, out
    assert last_line(out) == "check.sh: OK", out
