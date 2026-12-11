"""B36: no log line of the 1b tests carries a text, an address, a member id or a reminder id."""

import logging

import pytest

SECRETS = ("Zahnarzt", "local", "other", "7351", "7352", "424243")


def leaks(caplog: pytest.LogCaptureFixture) -> list[str]:
    found = []
    for r in caplog.records:
        blob = r.getMessage() + repr(r.args) + str(r.exc_text) + str(r.exc_info)
        if any(s in blob for s in SECRETS):
            found.append(blob)
    return found


def watch(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
