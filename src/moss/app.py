"""Core loop: gate every sender, answer, never log message content."""

import logging
import unicodedata
from collections.abc import Callable

from moss.channel import ChannelAdapter, Inbound, Outbound, Sender
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

log = logging.getLogger(__name__)


def handle(msg: Inbound) -> list[Outbound]:
    if unicodedata.normalize("NFKC", msg.text).strip().casefold() == "hilfe":
        return [Outbound(msg.sender, HELP_TEXT)]
    return [Outbound(msg.sender, UNKNOWN_TEXT)]


def run(channel: ChannelAdapter, *, is_allowed: Callable[[Sender], bool]) -> int:
    for msg in channel.receive():
        try:
            allowed = is_allowed(msg.sender)
        except Exception as exc:
            log.warning("gate failed: %s", type(exc).__name__)
            allowed = False
        if not allowed:
            log.info("dropped message from unlisted sender")
            continue
        try:
            for reply in handle(msg):
                channel.send(reply)
        except BrokenPipeError:
            return 1
        except Exception as exc:
            log.warning("handler failed: %s", type(exc).__name__)
    return 0
