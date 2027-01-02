"""Suite-wide fixtures. The network guard (tests/netguard.py) is on for every test. A broken worker is a red run."""

import logging
import signal
import sys
import threading
import time
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

import netguard
import pytest

# A run in the background, and the one of the push hook, starts with SIGINT ignored or blocked. Every child of a test
# inherits both, and then no Ctrl-C ever reaches it. Here and not where a child starts, so that no test can forget it.
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.pthread_sigmask(signal.SIG_SETMASK, ())

netguard.install()  # already now: code at module level of a test file runs before the first fixture


@pytest.fixture(autouse=True)
def _network_guard() -> Iterator[None]:
    netguard.install()
    yield
    # A broken guard state is an ERROR of this test; check_state repairs it first, so the next test starts clean.
    netguard.check_state()


@pytest.fixture(autouse=True)
def _close_door() -> Iterator[None]:
    """Put back what `llm_world.door_for` changed. Nothing of moss is imported here: the world is there or not."""
    yield
    if (world := sys.modules.get("llm_world")) is not None:
        world.PATCH.undo()


@pytest.fixture(autouse=True)
def _nothing_said() -> Iterator[None]:
    """What moss has written lately is only in memory, by the number of the parent. The tests share these numbers."""
    yield
    if (receipt := sys.modules.get("moss.receipt")) is not None:
        receipt.begin(0)


@pytest.fixture(autouse=True)
def _no_small_model() -> Iterator[None]:
    """A start of moss sets the model of the device for the whole process."""
    yield
    if (local := sys.modules.get("moss.local")) is not None:
        local.use(local.Model())


@pytest.fixture(autouse=True)
def _loggers_on() -> Iterator[None]:
    """A disabled logger of moss hides its lines from every later test of the process: an ERROR of the test that leaves
    it so. It is switched on again first, so the next test starts clean."""
    yield
    loggers = [one for name, one in logging.root.manager.loggerDict.items() if name.partition(".")[0] == "moss"]
    off = [one for one in loggers if isinstance(one, logging.Logger) and one.disabled]
    for one in off:
        one.disabled = False
    assert not off, f"left disabled: {', '.join(one.name for one in off)}"


@pytest.fixture(autouse=True, scope="session")
def _folded_once() -> None:
    """A text always folds the same, and the suite folds the same few words millions of times: keep the results. The
    functions are the shipped ones. A long text is folded anew each time, so the tests of the run time measure it."""
    if (leakcheck := sys.modules.get("moss.leakcheck")) is None:
        return
    real = leakcheck.fold
    kept = lru_cache(maxsize=1 << 16)(real)
    leakcheck.__dict__["_fold_char"] = lru_cache(maxsize=4096)(leakcheck._fold_char)
    leakcheck.__dict__["fold"] = lambda text: kept(text) if len(text) <= 100 else real(text)


# ---- pytest-xdist: a worker that breaks makes the run red, also when all its tests were reported as passed ----------

_BROKEN: list[str] = []
_GATEWAYS: list[Any] = []
THREAD_GRACE = 5.0  # seconds for threads that are just ending


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_newgateway(gateway: Any) -> None:
    _GATEWAYS.append(gateway)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    """`error` is set when a worker is gone before it reported its end."""
    if error:
        _BROKEN.append(f"{node.gateway.id}: {str(error).strip().splitlines()[-1]}")


def pytest_internalerror() -> None:
    _BROKEN.append("internal error")


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(session: pytest.Session) -> Iterator[None]:
    if hasattr(session.config, "workerinput"):
        # Without workers a thread that never ends hangs the run. A worker would be killed for it, unseen.
        deadline = time.monotonic() + THREAD_GRACE
        threads = [t for t in threading.enumerate() if not t.daemon and t is not threading.main_thread()]
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        if left := [t.name for t in threads if t.is_alive()]:
            raise RuntimeError(f"threads still run at the end of the worker: {', '.join(left)}")
    yield  # in the main process this waits until every worker process has ended (or kills it after 10 s)
    for gateway in _GATEWAYS:
        status = gateway._io.wait()  # execnet has no public way to the exit status of the process
        if status != 0:
            _BROKEN.append(f"{gateway.id}: a worker process ended with exit status {status}")
    if _BROKEN and session.exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    for text in _BROKEN:
        terminalreporter.write_line(f"broken worker: {text}")
