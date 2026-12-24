"""Receipt of a sent reminder (part 1b): `erledigt` and `später`, in ONE transaction and ONE function.

`settle` finds the reminder the member is answering (the one asked last), writes its receipt and, for `später`,
adds the copy that falls due later. All or nothing. Nothing here logs.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from moss import scheduler
from moss.scheduler import AWAITING_SECONDS, TZ, UNRECEIPTED, ReminderError

Kind = Literal["done", "later"]
Outcome = Literal["done", "later", "none", "failed"]

# Every sent reminder of the member that still waits for an answer, the one asked last first: the reminder itself
# or, once it was nudged, its nudge.
_WAITING: Final = (
    "SELECT r.id, r.text FROM reminder r "  # noqa: S608 - only constants are formatted in
    f"WHERE r.member_id = :member AND r.outcome = 'sent' AND r.done_at >= :now - :awaiting AND {UNRECEIPTED} "
    "ORDER BY COALESCE((SELECT n.at FROM nudge n WHERE n.reminder_id = r.id), r.done_at) DESC, r.id DESC"
)
_ASKED: Final = _WAITING.replace(
    "SELECT r.id, r.text",
    "SELECT r.id, r.text, r.done_at, (SELECT n.at FROM nudge n WHERE n.reminder_id = r.id)",
)


def asked_since(conn: sqlite3.Connection, member_id: int, sent_at: int, now: int) -> str | None:
    """The text of the reminder `settle` would take now, if it would have been another one, or none, at `sent_at`.

    Not for the nudge of the same reminder: who answers a reminder means it, also if its nudge has crossed the answer.
    """
    rows = conn.execute(_ASKED, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS}).fetchall()
    known = [
        (nudged if nudged is not None and nudged < sent_at else sent, number)
        for number, _, sent, nudged in rows
        if sent < sent_at
    ]
    return rows[0][1] if rows and (not known or max(known)[1] != rows[0][0]) else None


@dataclass(frozen=True)
class Settled:
    outcome: Outcome
    text: str | None
    open_left: int
    due_at: int | None


def settle(conn: sqlite3.Connection, member_id: int, kind: Kind, now: int, until: int | None = None) -> Settled:
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        waiting = conn.execute(_WAITING, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS}).fetchall()
        if not waiting:
            result = Settled("none", None, 0, None)
        elif kind == "later" and (until is None or until <= now):
            result = Settled("failed", None, 0, None)
        else:
            reminder_id, text = waiting[0]
            conn.execute("INSERT INTO receipt (reminder_id, kind, at) VALUES (?, ?, ?)", (reminder_id, kind, now))
            result = Settled(kind, text, len(waiting) - 1, until if kind == "later" else None)
            if kind == "later":
                assert until is not None  # noqa: S101 - checked above
                try:
                    scheduler.add_reminder(conn, member_id, text, datetime.fromtimestamp(until, TZ))
                except ReminderError, ValueError, OverflowError, OSError:  # OSError: `fromtimestamp` of a huge value
                    result = Settled("failed", None, 0, None)
        if result.outcome == "failed":
            conn.execute("ROLLBACK")
        else:
            conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return result
