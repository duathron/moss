"""Suite-wide fixtures. The network guard (tests/netguard.py) is on for every test. A crashed worker is a red run."""

from collections.abc import Iterator

import netguard
import pytest


@pytest.fixture(autouse=True)
def _network_guard() -> Iterator[None]:
    netguard.install()
    yield
    # A broken guard state is an ERROR of this test; check_state repairs it first, so the next test starts clean.
    netguard.check_state()


_CRASHED: list[object] = []


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: object, error: object) -> None:
    """pytest-xdist: a worker is gone; `error` is set when it did not finish properly."""
    if error:
        _CRASHED.append(node)


def pytest_sessionfinish(session: pytest.Session) -> None:
    # xdist fails the test a worker died in, but a worker that dies between or after its tests leaves the run green
    if _CRASHED and session.exitstatus == 0:
        session.exitstatus = 1
