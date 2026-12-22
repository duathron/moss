"""Suite-wide fixtures. The network guard (tests/netguard.py) is on for every test."""

from collections.abc import Iterator

import netguard
import pytest

netguard.install()  # already now: code at module level of a test file runs before the first fixture


@pytest.fixture(autouse=True)
def _network_guard() -> Iterator[None]:
    netguard.install()
    yield
    # A broken guard state is an ERROR of this test; check_state repairs it first, so the next test starts clean.
    netguard.check_state()
