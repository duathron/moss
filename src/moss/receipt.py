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
