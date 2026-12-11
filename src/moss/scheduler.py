"""Reminder scheduler (decision E4): when is a reminder due, how is it worded, and the tick that sends it.

Delivery is at-least-once: claim (commit) -> send -> mark done (commit). A crash between send and mark
gives one duplicate after the lease; a lost reminder is worse than a duplicate. Nothing about a reminder
(text, member, address, id) ever reaches a log.
"""

import logging
import math
import sqlite3
import unicodedata
from collections.abc import Callable
from datetime import datetime
from typing import Final, Literal, NamedTuple
from zoneinfo import ZoneInfo

from moss import state
from moss.channel import Outbound, Sender

log = logging.getLogger(__name__)

TICK_SECONDS: Final = 30
LEASE_SECONDS: Final = 120
LATE_AFTER_SECONDS: Final = 300
MAX_DUE_AT: Final = 253402300799  # 9999-12-31T23:59:59Z
MAX_TEXT: Final = 500
MAX_MEMBER_ID: Final = 2**63 - 1
TZ: Final = ZoneInfo("Europe/Berlin")
AWAITING_SECONDS: Final = (
    43200  # how long a sent reminder waits for an answer; one constant for every user of the window
)
SNOOZE_DEFAULT_SECONDS: Final = 1800
SNOOZE_MIN_SECONDS: Final = 300
SNOOZE_MAX_SECONDS: Final = 86400

Due = Literal["wait", "now", "late"]

# A row is open when it is not done and has no live claim: never claimed, claim older than the lease,
# or a claim in the future (the clock stepped back). A claim up to one lease ahead is a live claim of a
# process whose clock is slightly ahead: not stolen.
_OPEN: Final = (
    "r.done_at IS NULL AND (r.claimed_at IS NULL OR r.claimed_at <= :now - :lease OR r.claimed_at > :now + :lease)"
)

# A member in a live pause (started at `paused_at`, `state.PAUSE_SECONDS` long) gets nothing: the row is neither
# claimed nor marked, so it stays open and goes out, in `due_at` order, once the pause is over. The same condition
# sits in the due query and in the claim, so a pause committed in between still holds the row.
_NOT_PAUSED: Final = (
    "NOT EXISTS (SELECT 1 FROM member_state s WHERE s.member_id = r.member_id "
    "AND s.paused_at <= :now AND :now < s.paused_at + :pause)"
)

# The one definition of "no receipt exists for this reminder `r`": used by `receipt.settle` (and by the nudge).
UNRECEIPTED: Final = "NOT EXISTS (SELECT 1 FROM receipt x WHERE x.reminder_id = r.id)"

_DUE_ROWS: Final = (
    "SELECT r.id FROM reminder r JOIN member m ON m.id = r.member_id "  # noqa: S608 - only constants
    f"WHERE r.due_at <= :now AND {_OPEN} AND {_NOT_PAUSED} AND m.channel = :channel "
    "AND (:only IS NULL OR m.address = :only) "
    "ORDER BY r.due_at, r.id"
)
_CLAIM: Final = f"UPDATE reminder AS r SET claimed_at = :now WHERE r.id = :id AND {_OPEN} AND {_NOT_PAUSED}"  # noqa: S608
_FRESH: Final = (
    "SELECT r.text, r.due_at, m.channel, m.address, m.active FROM reminder r "
    "JOIN member m ON m.id = r.member_id WHERE r.id = ?"
)


class ReminderError(Exception):
    """Always raised `from None`; str(exc) is always `reminder invalid`, never a text or an id."""

    def __init__(self) -> None:
        super().__init__("reminder invalid")


class Tick(NamedTuple):
    done: int
    failed: int


def due(due_at: int, now: int) -> Due:
    if due_at > now:
        return "wait"
    if now - due_at > LATE_AFTER_SECONDS:
        return "late"
    return "now"


def render(text: str, due_at: int, kind: Due) -> str:
    if kind == "now":
        return f"Erinnerung: {text}"
    if kind == "late":
        when = datetime.fromtimestamp(due_at, TZ).strftime("%d.%m. %H:%M")
        return f"Erinnerung (verspätet, fällig {when}): {text}"
    raise ValueError("a waiting reminder is never rendered")


def text_ok(text: str) -> bool:
    if not text or len(text) > MAX_TEXT or text != text.strip():
        return False
    for c in text:
        cat = unicodedata.category(c)
        if cat.startswith("C") or cat in ("Zl", "Zp") or (cat == "Zs" and c != " "):
            return False
    return True


def add_reminder(conn: sqlite3.Connection, member_id: int, text: str, at: datetime) -> int:
    """The only write path for reminders (admin now, chat in 1c). Returns the new id."""
    if not 1 <= member_id <= MAX_MEMBER_ID:
        raise ReminderError from None
    if at.utcoffset() is None:
        raise ReminderError from None
    try:
        due_at = math.floor(at.timestamp())
    except OverflowError, ValueError, OSError:
        raise ReminderError from None
    if not 0 <= due_at <= MAX_DUE_AT or not text_ok(text):
        raise ReminderError from None
    try:
        if conn.execute("SELECT 1 FROM member WHERE id = ? AND active = 1", (member_id,)).fetchone() is None:
            raise ReminderError from None
        cur = conn.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (?, ?, ?)", (member_id, text, due_at))
    except sqlite3.IntegrityError:
        raise ReminderError from None
    assert cur.lastrowid is not None  # noqa: S101 - an INSERT that succeeded always has a rowid
    return cur.lastrowid


def _due_rows(conn: sqlite3.Connection, now: int, channel: str, only_address: str | None) -> list[int]:
    params = {
        "now": now,
        "lease": LEASE_SECONDS,
        "pause": state.PAUSE_SECONDS,
        "channel": channel,
        "only": only_address,
    }
    return [row[0] for row in conn.execute(_DUE_ROWS, params)]


def _claim(conn: sqlite3.Connection, reminder_id: int, now: int) -> bool:
    cur = conn.execute(_CLAIM, {"now": now, "lease": LEASE_SECONDS, "pause": state.PAUSE_SECONDS, "id": reminder_id})
    return cur.rowcount == 1


def tick(
    conn: sqlite3.Connection,
    now: int,
    channel: str,
    only_address: str | None,
    send: Callable[[Outbound], None],
) -> Tick:
    """Send every due reminder of this channel (and address). A failing send never stops the other rows."""
    done = 0
    failed = 0
    for reminder_id in _due_rows(conn, now, channel, only_address):
        if not _claim(conn, reminder_id, now):
            continue
        text, due_at, member_channel, address, active = conn.execute(_FRESH, (reminder_id,)).fetchone()
        if not active:
            conn.execute(
                "UPDATE reminder SET done_at = ?, outcome = 'member_inactive' WHERE id = ?", (now, reminder_id)
            )
            done += 1
            continue
        try:
            send(Outbound(Sender(member_channel, address), render(text, due_at, due(due_at, now))))
        except BrokenPipeError:
            raise
        except Exception as exc:
            log.warning("reminder send failed: %s", type(exc).__name__)
            failed += 1
            continue
        conn.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = ?", (now, reminder_id))
        done += 1
    if done:
        log.info("reminders done: %d", done)
    return Tick(done, failed)
