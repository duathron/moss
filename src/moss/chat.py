"""Chat path of a member's message (part 1c-2): answer a pending proposal, or propose a new reminder.

Nothing here writes a reminder: only `confirm.answer` does, and only for an exact `ja` as the very next message.
No log line carries a text, an address or an id.
"""

import sqlite3
from datetime import datetime
from typing import Final

from moss import app, confirm
from moss.channel import Inbound, Outbound
from moss.cli_text import (
    ASK_TEXT,
    DISCARDED_TEXT,
    DROPPED_PREFIX,
    EXPIRED_TEXT,
    FAILED_TEXT,
    NO_TEXT_TEXT,
    NO_TIME_TEXT,
    PAST_TEXT,
    SAVED_TEXT,
)
from moss.parse import Proposal, Unclear, parse
from moss.scheduler import TZ

_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def when_text(at: datetime) -> str:
    at = at.astimezone(TZ)
    return f"{_WEEKDAYS[at.weekday()]}, {at:%d.%m.%Y} um {at:%H:%M} Uhr"


def respond(conn: sqlite3.Connection, member_id: int, msg: Inbound, now: datetime) -> list[Outbound]:
    now_ts = int(now.timestamp())
    answered = confirm.answer(conn, member_id, msg.text, now_ts)
    if answered.outcome == "saved":
        assert answered.due_at is not None  # noqa: S101 - `saved` always carries its due time
        return [Outbound(msg.sender, SAVED_TEXT.format(when=when_text(datetime.fromtimestamp(answered.due_at, TZ))))]
    if answered.outcome == "discarded":
        return [Outbound(msg.sender, DISCARDED_TEXT)]
    if answered.outcome == "expired":
        return [Outbound(msg.sender, EXPIRED_TEXT)]
    if answered.outcome == "past":
        return [Outbound(msg.sender, PAST_TEXT)]
    if answered.outcome == "failed":
        return [Outbound(msg.sender, FAILED_TEXT)]
    parsed = parse(msg.text, now)
    if isinstance(parsed, Proposal):
        confirm.offer(conn, member_id, parsed, now_ts)
        reply = ASK_TEXT.format(when=when_text(parsed.at), text=parsed.text)
    elif isinstance(parsed, Unclear):
        reply = NO_TIME_TEXT if parsed.missing == "time" else NO_TEXT_TEXT
    else:
        reply = app.handle(msg)[0].text
    if answered.outcome == "dropped":
        reply = DROPPED_PREFIX + reply
    return [Outbound(msg.sender, reply)]
