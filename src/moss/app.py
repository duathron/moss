"""Core loop: gate every sender, audit, answer, never log message content."""

import logging
import unicodedata
from collections.abc import Callable
from typing import Final

from moss.audit import Event
from moss.auth import Member
from moss.channel import ChannelAdapter, Inbound, Outbound, Sender
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

log = logging.getLogger(__name__)

MAX_AUDIT_FAILURES: Final = 3
_MEMBER_EVENTS: Final = ("accepted", "handler_failed")


def handle(msg: Inbound) -> list[Outbound]:
    if unicodedata.normalize("NFKC", msg.text).strip().casefold() == "hilfe":
        return [Outbound(msg.sender, HELP_TEXT)]
    return [Outbound(msg.sender, UNKNOWN_TEXT)]


def run(
    channel: ChannelAdapter,
    *,
    member_for: Callable[[Sender], Member | None],
    audit: Callable[[Event, int | None], None],
) -> int:
    """0 at end of input, 1 on a closed output pipe, 5 when the member audit has failed too often in a row."""
    failures = 0  # consecutive failed member-path audit writes; stranger/gate writes never touch it

    def _audit(event: Event, member_id: int | None) -> bool:
        nonlocal failures
        try:
            audit(event, member_id)
        except Exception as exc:
            log.warning("audit failed: %s", type(exc).__name__)
            if event in _MEMBER_EVENTS:
                failures += 1
            return False
        if event in _MEMBER_EVENTS:
            failures = 0
        return True

    for msg in channel.receive():
        try:
            member = member_for(msg.sender)
        except Exception as exc:
            log.warning("gate failed: %s", type(exc).__name__)
            _audit("gate_failed", None)
            continue
        if member is None:
            log.info("dropped message from unlisted sender")
            _audit("dropped_unlisted", None)
            continue
        if not _audit("accepted", member.id):
            # Only here can the count reach the limit: "accepted" just succeeded (reset to 0) before any
            # "handler_failed" write, so that one can leave the count at 1 at most.
            if failures >= MAX_AUDIT_FAILURES:
                log.error("audit unavailable, stopping")
                return 5
            continue
        try:
            for reply in handle(msg):
                channel.send(reply)
        except BrokenPipeError:
            return 1
        except Exception as exc:
            log.warning("handler failed: %s", type(exc).__name__)
            _audit("handler_failed", member.id)
    return 0
