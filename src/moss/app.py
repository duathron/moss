"""Core loop: gate every sender, audit, answer, never log message content."""

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterable
from typing import Final

from moss.audit import Event
from moss.auth import Member
from moss.channel import ChannelAdapter, Inbound, Outbound, Sender
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT
from moss.visible import is_help

log = logging.getLogger(__name__)

MAX_AUDIT_FAILURES: Final = 3
MAX_TICK_FAILURES: Final = 3
_END: Final = object()  # reply of the reader thread at end of input
_MEMBER_EVENTS: Final = ("accepted", "handler_failed")


def handle(msg: Inbound) -> list[Outbound]:
    if is_help(msg.text):
        return [Outbound(msg.sender, HELP_TEXT)]
    return [Outbound(msg.sender, UNKNOWN_TEXT)]


def run(
    channel: ChannelAdapter,
    *,
    member_for: Callable[[Sender], Member | None],
    audit: Callable[[Event, int | None], None],
    tick: Callable[[], object],
    interval: float,
    respond: Callable[[Member, Inbound], Iterable[Outbound]],
    idle: Callable[[Callable[[], bool]], object] = lambda is_waited_for: None,
) -> int:
    """0 at end of input, 1 on a closed output pipe, 5 when the member audit has failed too often in a row,
    6 when the scheduler tick has failed too often in a row.

    Only the channel's blocking `receive()` runs in a daemon thread, one item per request: the main thread asks
    for the next item only right before it waits for it, so the channel is never read ahead. The main thread
    runs every tick, every audit write and every send: one thread touches the database.

    `idle` is work that nobody waits for, after a tick without a message. It gets a function that says whether one has
    come: then it has to end.
    """
    failures = 0  # consecutive failed member-path audit writes; stranger/gate writes never touch it
    tick_failures = 0  # consecutive failed ticks; separate from the audit counter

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

    def _tick() -> int | None:
        """The exit code when moss must stop, else None."""
        nonlocal tick_failures
        try:
            tick()
        except BrokenPipeError:
            return 1
        except Exception as exc:
            log.warning("tick failed: %s", type(exc).__name__)
            tick_failures += 1
            if tick_failures >= MAX_TICK_FAILURES:
                log.error("scheduler unavailable, stopping")
                return 6
            return None
        tick_failures = 0
        return None

    def _message(msg: Inbound) -> int | None:
        try:
            member = member_for(msg.sender)
        except Exception as exc:
            log.warning("gate failed: %s", type(exc).__name__)
            _audit("gate_failed", None)
            return None
        if member is None:
            log.info("dropped message from unlisted sender")
            _audit("dropped_unlisted", None)
            return None
        if not _audit("accepted", member.id):
            # Only here can the count reach the limit: "accepted" just succeeded (reset to 0) before any
            # "handler_failed" write, so that one can leave the count at 1 at most.
            if failures >= MAX_AUDIT_FAILURES:
                log.error("audit unavailable, stopping")
                return 5
            return None
        try:
            for reply in respond(member, msg):
                channel.send(reply)
        except BrokenPipeError:
            return 1
        except Exception as exc:
            log.warning("handler failed: %s", type(exc).__name__)
            _audit("handler_failed", member.id)
        return None

    requests: queue.Queue[None] = queue.Queue(maxsize=1)
    replies: queue.Queue[object] = queue.Queue(maxsize=1)

    def _read() -> None:
        try:
            items = iter(channel.receive())
            while True:
                requests.get()
                try:
                    item = next(items)
                except StopIteration:
                    replies.put(_END)
                    return
                replies.put(item)
        except BaseException as exc:
            replies.put(exc)

    threading.Thread(target=_read, daemon=True).start()

    rc = _tick()  # catch-up before any message is read
    if rc is not None:
        return rc
    deadline = time.monotonic() + interval
    requests.put(None)
    while True:
        try:
            item = replies.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            rc = _tick()
            if rc is not None:
                return rc
            deadline = time.monotonic() + interval
            try:
                idle(lambda: not replies.empty())
            except Exception as exc:
                log.warning("work in the background failed: %s", type(exc).__name__)
            continue
        if item is _END:
            return 0
        if isinstance(item, BaseException):
            raise item
        assert isinstance(item, Inbound)  # noqa: S101 - the reader thread only ever puts these three kinds
        rc = _message(item)
        if rc is not None:
            return rc
        if time.monotonic() >= deadline:
            rc = _tick()
            if rc is not None:
                return rc
            deadline = time.monotonic() + interval
        requests.put(None)
