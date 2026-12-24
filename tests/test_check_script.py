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
SELF = "tests/test_check_script.py"
ENV_KEYS = ("PATH", "HOME", "UV_PYTHON", "UV_CACHE_DIR", "TMPDIR")


def pin_modules(root: Path) -> set[str]:
    """The test modules check.sh's pins step names (derived from the script, not listed here)."""
    script = root / "scripts/check.sh"
    text = script.read_text() if script.is_file() else ""
    return {f"tests/{m}.py" for m in re.findall(r'"tests\.(test_\w+)":\s*\d+', text)}


def make_copy(dst: Path, root: Path = REPO_ROOT) -> Path:
    # Rule: the copy keeps every file except this one and the product test modules (tests/test_*.py that the
    # pins step does not name); the nested runs prove check.sh, the outer run executes the real suite once.
    pins = pin_modules(root)
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    for rel in sorted({e for e in listing.split("\0") if e}):
        if rel == SELF:
            continue
        if re.fullmatch(r"tests/test_[^/]*\.py", rel) and rel not in pins:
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


EMPTY_PINS = """import pytest


@pytest.mark.parametrize("i", range({count}))
def test_i(i: int) -> None:
    pass
"""


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """A copy whose two pin modules have as many tests as check.sh asks for, but empty ones. The outer run does the
    real pins, and so does the clean copy; here they would only run again beside every plant."""
    copy = make_copy(tmp_path / "copy")
    pins = re.findall(r'"tests\.(test_\w+)":\s*(\d+)', (copy / "scripts/check.sh").read_text())
    assert len(pins) == 2 and all(int(count) > 80 for _, count in pins)
    for module, count in pins:
        (copy / f"tests/{module}.py").write_text(EMPTY_PINS.format(count=count))
    return copy


def test_check_green_on_clean_copy(tmp_path: Path) -> None:
    rc, out = run_check(copy := make_copy(tmp_path / "copy"))
    pins = pin_modules(copy)
    assert len(pins) == 2 and all((copy / pin).read_bytes() == (REPO_ROOT / pin).read_bytes() for pin in pins)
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


def test_check_red_on_empty_suite(copy: Path) -> None:
    for f in (copy / "tests").glob("test_*.py"):
        f.unlink()
    assert_failed_at(copy, "pytest")


def test_check_red_on_lock_drift(copy: Path) -> None:
    pyproject = copy / "pyproject.toml"
    text = pyproject.read_text()
    assert "dependencies = []" in text
    pyproject.write_text(text.replace("dependencies = []", 'dependencies = ["tomli"]', 1))
    assert_failed_at(copy, "sync")


def test_copy_excludes_ignored_and_self(tmp_path: Path) -> None:
    # the real copy never contains this file
    real = make_copy(tmp_path / "real")
    assert not (real / SELF).exists()
    assert (real / "scripts/check.sh").is_file()
    # ignored files stay out; a plain copytree would take them
    repo = tmp_path / "fixture"
    repo.mkdir()
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_text("SECRET=synthetic\n")
    (repo / "keep.txt").write_text("ok\n")
    out = make_copy(tmp_path / "out", root=repo)
    assert (out / "keep.txt").is_file()
    assert not (out / ".env").exists()
    naive = shutil.copytree(repo, tmp_path / "naive", ignore=shutil.ignore_patterns(".git"))
    assert (naive / ".env").exists()


GUARD_FILES = ("tests/conftest.py", "tests/netguard.py")


def test_n10_the_copy_carries_the_network_guard(tmp_path: Path) -> None:
    # the nested check.sh run must have the guard, so both files must be in the copy
    real = make_copy(tmp_path / "real")
    for rel in GUARD_FILES:
        assert (real / rel).is_file(), rel
    # null control: a .gitignore entry keeps a file out of the copy (so the assertion above can fail)
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    for ignored in GUARD_FILES:
        repo = tmp_path / ("fixture-" + Path(ignored).stem)
        (repo / "tests").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
        (repo / ".gitignore").write_text(ignored + "\n")
        for rel in GUARD_FILES:
            (repo / rel).write_text("# synthetic\n")
        out = make_copy(tmp_path / ("out-" + Path(ignored).stem), root=repo)
        assert not (out / ignored).exists()
        assert [rel for rel in GUARD_FILES if (out / rel).exists()] == [r for r in GUARD_FILES if r != ignored]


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


# The check.sh of main before part 0m (no junit count step), kept literally as the null control of T5/T6.
PRE_0M_CHECK_SH = """#!/bin/sh
# The check list. CI and humans run only this script.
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

step sync uv sync --locked
step format uv run ruff format --check .
step lint uv run ruff check .
step pytest uv run pytest

echo "check.sh: OK"
"""


def install_pre_0m_check_script(copy: Path) -> None:
    """The old script, and without the module that tests the new script's count step (it needs COUNT_PY)."""
    (copy / "scripts/check.sh").write_text(PRE_0M_CHECK_SH)
    (copy / "tests/test_count_step.py").write_text("")


# T5: a test module that ends the process with exit code 0 (pytest returns 0 with zero tests).
PLANT_EXIT = "import os\n\nos._exit(0)\n"
# T6: a conftest that skips every test (pytest returns 0, junit shows tests == skipped).
# (no import: it is appended to the real conftest, and an import below code would fail lint before the count step)
PLANT_SKIP = 'def pytest_collection_modifyitems(items):\n    for item in items:\n        item.add_marker("skip")\n'


def test_check_red_at_count_on_planted_process_exit(copy: Path) -> None:
    # in one process (no workers) pytest returns 0 and only the count step sees it
    (copy / "tests/test_planted.py").write_text(PLANT_EXIT)
    assert_failed_at(copy, "count", workers=0)


def test_check_red_at_pytest_on_planted_process_exit_in_every_worker(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text(PLANT_EXIT)
    assert_failed_at(copy, "pytest")


def test_check_red_at_count_on_a_conftest_that_ends_the_process(copy: Path) -> None:
    # a conftest is loaded by the process that starts the workers as well, so pytest returns 0 without a junit file
    plant_conftest(copy, "import os  # noqa: E402\n\nos._exit(0)\n")
    assert_failed_at(copy, "count")


# one worker ends with exit code 0 while the test modules are read, the other one goes on
PLANT_ONE_WORKER_EXIT = 'import os\n\nif os.environ.get("PYTEST_XDIST_WORKER") == "gw1":\n    os._exit(0)\n'
# every worker ends with exit code 0 after its last test: no test is lost, and xdist alone calls that green
PLANT_EXIT_AT_THE_END = """@pytest.hookimpl(specname="pytest_sessionfinish", tryfirst=True)
def pytest_planted_end() -> None:
    import os

    if os.environ.get("PYTEST_XDIST_WORKER"):
        os._exit(0)
"""


def test_check_red_when_one_worker_ends_during_the_collection(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text(PLANT_ONE_WORKER_EXIT)
    assert_failed_at(copy, "pytest")


def test_check_red_when_a_worker_ends_in_a_test(copy: Path) -> None:
    (copy / "tests/test_planted.py").write_text("import os\n\n\ndef test_planted() -> None:\n    os._exit(0)\n")
    assert_failed_at(copy, "pytest")


def test_check_red_when_a_worker_ends_after_its_last_test(copy: Path) -> None:
    plant_conftest(copy, PLANT_EXIT_AT_THE_END)
    assert_failed_at(copy, "pytest")


def test_null_control_without_the_conftest_hook_that_worker_end_is_green(copy: Path) -> None:
    plant_conftest(copy, PLANT_EXIT_AT_THE_END)
    conftest = copy / "tests/conftest.py"
    text = conftest.read_text()
    assert text.count("session.exitstatus = 1") == 1
    conftest.write_text(text.replace("session.exitstatus = 1", "pass"))
    rc, out = run_check(copy)
    assert rc == 0, out


# A worker has already reported that it finished when these happen, so xdist calls the run green.
PLANTS_AFTER_THE_LAST_REPORT = {
    "exit code 1": "import atexit\nimport os\n\natexit.register(os._exit, 1)\n",
    "segfault at exit": "import atexit\nimport ctypes\n\natexit.register(ctypes.string_at, 0)\n",
    "segfault in a finaliser": """import ctypes


class Keep:
    def __del__(self, read=ctypes.string_at) -> None:
        read(0)


KEEP = Keep()
""",
}
PLANT_THREAD = """import threading


def test_planted() -> None:
    threading.Thread(target=threading.Event().wait, name="planted-thread").start()
"""


@pytest.mark.parametrize("plant", PLANTS_AFTER_THE_LAST_REPORT)
def test_check_red_when_a_worker_fails_after_its_last_report(copy: Path, plant: str) -> None:
    (copy / "tests/test_planted.py").write_text(PLANTS_AFTER_THE_LAST_REPORT[plant])
    rc, out = run_check(copy)
    assert rc != 0, out
    assert last_line(out) == "check.sh: FAILED at pytest", out
    assert "a worker process ended with exit status " in out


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
    trivial = 'import pytest\n\n\n@pytest.mark.parametrize("i", range(40))\ndef test_i(i: int) -> None:\n    pass\n'
    (copy / "tests/test_container_check_shell_pins.py").write_text(trivial)
    (copy / "tests/test_container_policy_pins.py").write_text("")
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


@pytest.mark.parametrize("workers", [2, 0])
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


def test_null_control_pre_0m_check_script_passes_the_planted_process_exit(copy: Path) -> None:
    install_pre_0m_check_script(copy)
    (copy / "tests/test_planted.py").write_text(PLANT_EXIT)
    rc, out = run_check(copy)
    assert rc == 0, out
    assert last_line(out) == "check.sh: OK", out


def plant_conftest(copy: Path, text: str) -> None:
    """Adds the plant to the real tests/conftest.py (replacing it would switch the network guard off in the copy)."""
    conftest = copy / "tests/conftest.py"
    conftest.write_text(conftest.read_text() + "\n\n" + text)


def test_check_red_at_count_on_planted_skip_everything_conftest(copy: Path) -> None:
    plant_conftest(copy, PLANT_SKIP)
    assert_failed_at(copy, "count")


# F2: a PR-added pytest config or conftest that drops the shell pins without a skip.
# pytest.ini wins over pyproject.toml; tox.ini and setup.cfg rank below it, so only pytest.ini can override the options.
# The planted file keeps `--ignore=tests/live` and `timeout = 30`, otherwise test_c3_addopts_ignores_live and
# test_every_test_has_timeout (which run under the plain config) are red: a careful PR drops only the shell pins.
DROP_PINS_INI = (
    "[pytest]\ntimeout = 30\naddopts = --ignore=tests/live --ignore=tests/test_container_check_shell_pins.py\n"
)
DROP_PINS_CONFTEST = 'collect_ignore = ["test_container_check_shell_pins.py"]\n'


def test_check_ignores_a_planted_pytest_ini(copy: Path) -> None:
    (copy / "pytest.ini").write_text(DROP_PINS_INI)
    rc, out = run_check(copy)
    assert rc == 0, out
    assert last_line(out) == "check.sh: OK", out
    assert "pins: tests.test_container_check_shell_pins=" in out


def test_null_control_without_dash_c_a_planted_pytest_ini_drops_the_pins_and_the_pins_step_is_red(copy: Path) -> None:
    script = copy / "scripts/check.sh"
    text = script.read_text()
    assert "uv run pytest -c pyproject.toml --junitxml" in text
    script.write_text(text.replace("uv run pytest -c pyproject.toml --junitxml", "uv run pytest --junitxml"))
    (copy / "tests/test_count_step.py").write_text("")  # it pins the text of check.sh itself
    (copy / "pytest.ini").write_text(DROP_PINS_INI)
    assert_failed_at(copy, "pins")


def test_check_red_at_pins_on_a_planted_conftest_that_ignores_the_shell_pins(copy: Path) -> None:
    plant_conftest(copy, DROP_PINS_CONFTEST)
    assert_failed_at(copy, "pins")


def test_null_control_pre_0m_check_script_passes_the_planted_skip_conftest(copy: Path) -> None:
    install_pre_0m_check_script(copy)
    plant_conftest(copy, PLANT_SKIP)
    rc, out = run_check(copy)
    assert rc == 0, out
    assert last_line(out) == "check.sh: OK", out


def declared_pins(root: Path) -> list[str]:
    """The test modules check.sh's pins step names, read from the script text (the test does not use the helper)."""
    text = (root / "scripts/check.sh").read_text()
    return sorted(f"tests/{m}.py" for m in re.findall(r'"tests\.(test_\w+)":\s*\d+', text))


def test_the_copy_carries_no_product_test_module(tmp_path: Path) -> None:
    real = make_copy(tmp_path / "real")
    pins = declared_pins(REPO_ROOT)
    assert len(pins) == 2, pins
    kept = sorted(p.relative_to(real).as_posix() for p in (real / "tests").glob("test_*.py"))
    assert kept == pins
    # not vacuous: the repository itself does hold product test modules the copy leaves out
    product = [p for p in (REPO_ROOT / "tests").glob("test_*.py") if p.relative_to(REPO_ROOT).as_posix() not in pins]
    assert len(product) > 10
    assert not [p for p in product if (real / "tests" / p.name).exists()]
    # null control on a synthetic repository: the pinned module stays, the product module stays out,
    # and a non-test helper stays (a plain copy would take the product module)
    repo = tmp_path / "fixture"
    (repo / "scripts").mkdir(parents=True)
    (repo / "tests").mkdir()
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "scripts/check.sh").write_text('MINIMUM = {"tests.test_pinned": 3}\n')
    for rel in ("tests/test_pinned.py", "tests/test_product.py", "tests/helper_world.py"):
        (repo / rel).write_text("# synthetic\n")
    out = make_copy(tmp_path / "out", root=repo)
    assert sorted(p.name for p in (out / "tests").iterdir()) == ["helper_world.py", "test_pinned.py"]
    plain = shutil.copytree(repo, tmp_path / "plain", ignore=shutil.ignore_patterns(".git"))
    assert (plain / "tests/test_product.py").exists()
