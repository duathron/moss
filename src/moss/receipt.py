"""Receipt of a sent reminder (part 1b): `erledigt` and `später`, in ONE transaction and ONE function.

`settle` finds the reminder the member is answering (the one asked last), writes its receipt and, for `später`,
adds the copy that falls due later. All or nothing. Nothing here logs.
"""

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Final, Literal

from moss import scheduler
from moss.scheduler import AWAITING_SECONDS, TZ, UNRECEIPTED, ReminderError

if TYPE_CHECKING:
    from moss.late import Knew

Kind = Literal["done", "later"]
Outcome = Literal["done", "later", "none", "failed"]

# Every sent reminder of the member that still waits for an answer, the one asked last first: the reminder itself
# or, once it was nudged, its nudge.
_WAITING: Final = (
    "SELECT r.id, r.text FROM reminder r "  # noqa: S608 - only constants are formatted in
    f"WHERE r.member_id = :member AND r.outcome = 'sent' AND r.done_at >= :now - :awaiting AND {UNRECEIPTED} "
    "ORDER BY COALESCE((SELECT n.at FROM nudge n WHERE n.reminder_id = r.id), r.done_at) DESC, r.id DESC"
)
_HEAD: Final = re.compile(r"Erinnerung(?: \(verspätet, fällig [0-9. :]+\))?: ")  # as in `scheduler.render`
# Every sent reminder of that time with all that moss and the member have said about it since, answered or not.
_ASKED: Final = (
    "SELECT r.id, r.text, r.done_at, (SELECT n.at FROM nudge n WHERE n.reminder_id = r.id), "
    "(SELECT x.at FROM receipt x WHERE x.reminder_id = r.id) FROM reminder r "
    "WHERE r.member_id = :member AND r.outcome = 'sent' AND r.done_at >= :now - :awaiting"
)


@dataclass(frozen=True)
class Meant:
    """`reminder_id`: the one an answer means, None if that is not clear. `is_newest`: `settle` takes it by itself.
    `newest`: the text of the one `settle` takes. `was_out`: its writer could know that one."""

    reminder_id: int | None
    is_newest: bool
    newest: str = field(repr=False)
    was_out: bool


def meant(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew) -> Meant | None:
    """The reminder that was asked last when this answer was written. None: no reminder waits.

    It is clear only if the last one that was surely out is also the last one that can have been out. One that got its
    receipt in a text the writer did not know still counts: the answer means that one, and not the next older one.
    """
    rows, surely, possibly = _asked_last(conn, member_id, now, knew)
    waiting = {number: (nudged or sent, number, text) for number, text, sent, nudged, settled in rows if not settled}
    if not waiting:
        return None
    at, newest, text = max(waiting.values())
    clear = surely if surely == possibly and surely in waiting else None
    return Meant(clear, clear == newest, text, knew.came(at))


def _asked_last(
    conn: sqlite3.Connection, member_id: int, now: int, knew: Knew
) -> tuple[list[tuple[int, str, int, int | None, int | None]], int | None, int | None]:
    """All sent reminders, the last one whose text was surely out for this writer, and the last that can have been."""
    rows = conn.execute(_ASKED, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS}).fetchall()
    asked = [
        (at, number)
        for number, _, sent, nudged, settled in rows
        if settled is None or not knew.text(settled)
        for at in (sent, nudged)
        if at is not None
    ]
    surely = max((one for one in asked if knew.came(one[0])), default=(0, None))[1]
    possibly = max((one for one in asked if one[0] <= knew.sent_at), default=(0, None))[1]
    return rows, surely, possibly


def repeated(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew) -> tuple[Kind, str] | None:
    """The answer means a reminder that has its receipt, but the text that said so did not get out: moss had asked for
    the same answer again. That receipt as it is; from now on it counts as told. Nothing else is settled."""
    rows, surely, possibly = _asked_last(conn, member_id, now, knew)
    for number, text, _, _, settled in rows:
        if number == surely == possibly and settled is not None and knew.lost(settled):
            [(kind,)] = conn.execute(
                "UPDATE receipt SET at = ? WHERE reminder_id = ? RETURNING kind", (now, number)
            ).fetchall()
            return kind, text
    return None


def quoted(conn: sqlite3.Connection, member_id: int, now: int, quote: str) -> int | Literal["gone"] | None:
    """The waiting reminder a parent has replied to, by the text of it that Signal shows above the reply. "gone": it
    waits no more. None: this is no reminder."""
    said = quote.strip()
    if (head := _HEAD.match(said)) is None and not said.startswith(scheduler.render_nudge("").split("\n")[0]):
        return None
    rows = conn.execute(_WAITING, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS})
    for number, text in rows:
        if said == scheduler.render_nudge(text) or (head is not None and said[head.end() :] == text.strip()):
            return number
    return "gone"


@dataclass(frozen=True)
class Settled:
    outcome: Outcome
    text: str | None
    open_left: int
    due_at: int | None


def settle(
    conn: sqlite3.Connection, member_id: int, kind: Kind, now: int, until: int | None = None, only: int | None = None
) -> Settled:
    """`only`: this reminder, and not the one asked last."""
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        waiting = conn.execute(_WAITING, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS}).fetchall()
        mine = [row for row in waiting if only is None or row[0] == only]
        if not mine:
            result = Settled("none", None, 0, None)
        elif kind == "later" and (until is None or until <= now):
            result = Settled("failed", None, 0, None)
        else:
            reminder_id, text = mine[0]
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
