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
    `newest`: the text of the one `settle` takes. `was_out`: its writer could know that one.
    `unclear_id`: `newest` is this one, and moss does not know whether it has arrived."""

    reminder_id: int | None
    is_newest: bool
    newest: str = field(repr=False)
    was_out: bool
    unclear_id: int | None = None


@dataclass(frozen=True)
class _Said:
    """One reminder and when moss has asked for it. `maybe`: it may have arrived then, but the send has failed.
    `settled`: when it got its receipt; None too if nobody was told of that. `is_sent`: it is in the store as sent."""

    number: int
    text: str = field(repr=False)
    surely: tuple[int, ...]
    maybe: tuple[int, ...]
    settled: int | None
    is_untold: bool
    is_sent: bool

    def can_be_known(self, sent_at: int) -> bool:
        return any(at <= sent_at for at in (*self.surely, *self.maybe))


def _said(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew) -> list[_Said]:
    found = []
    for number, text, sent, nudged, settled in conn.execute(
        _ASKED, {"member": member_id, "now": now, "awaiting": AWAITING_SECONDS}
    ):
        maybe = tuple(knew.unclear.get(number, ()))
        surely = tuple(at for at in (sent, nudged) if at is not None and at not in maybe)
        found.append(_Said(number, text, surely, maybe, settled, number in knew.lost, True))
    for number, times in knew.unclear.items():
        row = conn.execute(  # none if it was forgotten
            "SELECT text FROM reminder WHERE id = ? AND done_at IS NULL AND due_at <= ?", (number, min(times))
        ).fetchone()
        if row is not None:
            found.append(_Said(number, row[0], (), tuple(times), None, False, False))
    return found


def _asked_last(found: list[_Said], knew: Knew) -> tuple[int | None, int | None]:
    """The last one whose text was surely out for this writer, and the last that can have been."""
    asked = [one for one in found if one.settled is None or one.is_untold or not knew.text(one.settled)]
    surely = max(((at, one.number) for one in asked for at in one.surely if knew.text(at)), default=(0, None))[1]
    times = ((at, one.number) for one in asked for at in (*one.surely, *one.maybe) if at <= knew.sent_at)
    return surely, max(times, default=(0, None))[1]


def meant(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew) -> Meant | None:
    """The reminder that was asked last when this answer was written. None: no reminder waits.

    It is clear only if the last one that was surely out is also the last one that can have been out. One that got its
    receipt in a text the writer did not know still counts: the answer means that one, and not the next older one.
    """
    found = _said(conn, member_id, now, knew)
    surely, possibly = _asked_last(found, knew)
    for one in found:
        if one.number == possibly != surely and one.maybe and one.settled is None:
            return Meant(None, False, one.text, False, one.number)
    waiting = {
        one.number: (max((*one.surely, *one.maybe)), one.number, one.text)
        for one in found
        if one.is_sent and one.settled is None
    }
    if not waiting:
        return None
    at, newest, text = max(waiting.values())
    clear = surely if surely == possibly and surely in waiting else None
    return Meant(clear, clear == newest, text, knew.text(at))


@dataclass(frozen=True)
class Known:
    """A receipt from before, told again. `until`: when a postponed reminder comes, None if that is not certain."""

    kind: Kind
    text: str = field(repr=False)
    until: int | None


def repeated(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew) -> Known | None:
    """The answer means a reminder that has its receipt, but the text that said so did not get out. That receipt as it
    is; from now on it counts as told. Nothing else is settled."""
    found = _said(conn, member_id, now, knew)
    surely, possibly = _asked_last(found, knew)
    for one in found:
        if one.number == surely == possibly and one.is_untold:
            return _tell_again(conn, one, now)
    return None


def _tell_again(conn: sqlite3.Connection, one: _Said, now: int) -> Known:
    copies = conn.execute(
        "SELECT c.due_at FROM reminder c JOIN reminder r ON r.id = ? "
        "WHERE c.member_id = r.member_id AND c.text = r.text AND c.id > r.id",
        (one.number,),
    ).fetchall()
    [(kind,)] = conn.execute(
        "UPDATE receipt SET at = ? WHERE reminder_id = ? RETURNING kind", (now, one.number)
    ).fetchall()
    return Known(kind, one.text, copies[0][0] if len(copies) == 1 else None)


def quoted(
    conn: sqlite3.Connection, member_id: int, now: int, quote: str, knew: Knew
) -> int | Known | Literal["gone", "several"] | None:
    """The reminder a parent has replied to, by the text of it that Signal shows above the reply. "gone": it waits no
    more. "several": more than one that its writer can have seen has this text. None: this is no reminder.

    One that moss could not send for certain has arrived, if there is a reply to it."""
    said = quote.strip()
    if (head := _HEAD.match(said)) is None and not said.startswith(scheduler.render_nudge("").split("\n")[0]):
        return None
    fits = [
        one
        for one in _said(conn, member_id, now, knew)
        if said == scheduler.render_nudge(one.text) or (head is not None and said[head.end() :] == one.text.strip())
        if (one.settled is None or one.is_untold) and one.can_be_known(knew.sent_at)
    ]
    if len(fits) != 1:
        return "several" if fits else "gone"
    [one] = fits
    if one.is_untold:
        return _tell_again(conn, one, now)
    if not one.is_sent:
        arrived(conn, one.number, max(at for at in one.maybe if at <= knew.sent_at))
    return one.number


def arrived(conn: sqlite3.Connection, reminder_id: int, at: int) -> None:
    """The parent has read this one although its send had failed: it waits for its answer and does not come again."""
    conn.execute(
        "UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = ? AND done_at IS NULL", (at, reminder_id)
    )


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
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise
    return result
