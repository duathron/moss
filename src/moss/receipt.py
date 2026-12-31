"""Receipt of a sent reminder (part 1b): `erledigt` and `später`, in ONE transaction and ONE function.

`settle` finds the reminder the member is answering (the one asked last), writes its receipt and, for `später`,
adds the copy that falls due later. All or nothing. Nothing here logs.
"""

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Final, Literal, get_args

from moss import memory, scheduler
from moss.scheduler import TZ, UNRECEIPTED, ReminderError

if TYPE_CHECKING:
    from moss.late import Knew

Kind = Literal["done", "later"]
Outcome = Literal["done", "later", "none", "failed"]

NAMED_SECONDS: Final = 7 * 24 * 3600  # so long a sent reminder waits for an answer that names or quotes it
ANSWER_UNTIL: Final = time(18, 0)  # and until then on the day after it, for one that does not

# Every sent reminder of the member that still waits for an answer, the one asked last first: the reminder itself
# or, once it was nudged, its nudge.
_WAITING: Final = (
    "SELECT r.id, r.text, COALESCE((SELECT n.at FROM nudge n WHERE n.reminder_id = r.id), r.done_at) AS asked_at "  # noqa: S608
    "FROM reminder r "
    f"WHERE r.member_id = :member AND r.outcome = 'sent' AND r.done_at >= :since AND {UNRECEIPTED} "
    "ORDER BY asked_at DESC, r.id DESC"
)
# The one that the answer names, also if it has not gone out yet.
_NAMED: Final = (
    "SELECT r.id, r.text FROM reminder r WHERE r.id = :only AND r.member_id = :member "  # noqa: S608 - only constants
    f"AND (r.done_at IS NULL OR r.outcome = 'sent' AND r.done_at >= :now - {NAMED_SECONDS}) AND {UNRECEIPTED}"
)
_HEAD: Final = re.compile(  # as in `scheduler.render`
    r"Erinnerung(?: von [^\s:()]+| vom anderen Elternteil)?(?: \(verspätet, fällig [0-9. :]+\))?: "
)
# Every sent reminder of that time with all that moss and the member have said about it since, answered or not.
_ASKED: Final = (
    "SELECT r.id, r.text, r.done_at, (SELECT n.at FROM nudge n WHERE n.reminder_id = r.id), "
    "(SELECT x.at FROM receipt x WHERE x.reminder_id = r.id) FROM reminder r "
    "WHERE r.member_id = :member AND r.outcome = 'sent' AND r.done_at >= :since"
)


def _oldest(now: int) -> int:
    """Sent before this, a reminder does not wait any more for an answer that names nothing."""
    here = datetime.fromtimestamp(now, TZ)
    first = here.date() - timedelta(days=here.time() <= ANSWER_UNTIL)
    return int(datetime.combine(first, time(), TZ).timestamp())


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


def _said(conn: sqlite3.Connection, member_id: int, since: int, knew: Knew) -> list[_Said]:
    found = []
    for number, text, sent, nudged, settled in conn.execute(_ASKED, {"member": member_id, "since": since}):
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
    found = _said(conn, member_id, _oldest(now), knew)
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
    found = _said(conn, member_id, _oldest(now), knew)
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
        for one in _said(conn, member_id, now - NAMED_SECONDS, knew)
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
    text: str | None = field(repr=False)
    open_left: int
    due_at: int | None


def waiting(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[tuple[int, str], ...]:
    """Number and text of the sent reminders without a receipt, the one asked last first."""
    rows = conn.execute(_WAITING, {"member": member_id, "since": _oldest(now)}).fetchall()
    return tuple((number, text) for number, text, _ in rows)


def came_with(conn: sqlite3.Connection, member_id: int, number: int | None, now: int) -> frozenset[int]:
    """This waiting reminder and those that arrived together with it: `scheduler.tick` notes one and the same time for
    all that it sends in a round. Empty if this one does not wait any more."""
    rows = conn.execute(_WAITING, {"member": member_id, "since": _oldest(now)}).fetchall()
    asked_at = {one: at for one, _, at in rows}
    return frozenset(one for one, at in asked_at.items() if at == asked_at.get(number))


class _NotPossible(Exception):
    pass


def settle(
    conn: sqlite3.Connection, member_id: int, kind: Kind, now: int, until: int | None = None, only: int | None = None
) -> Settled:
    """`only`: this reminder, and not the one asked last. It may still be on its way: then it is not sent any more. Also
    inside a transaction of the caller. How it was is noted for `zurück`."""
    try:
        with memory._transaction(conn):
            open_now = waiting(conn, member_id, now)
            mine = list(open_now[:1])
            if only is not None:
                mine = conn.execute(_NAMED, {"member": member_id, "now": now, "only": only}).fetchall()
            if not mine:
                return Settled("none", None, 0, None)
            if kind == "later" and (until is None or until <= now):
                raise _NotPossible
            reminder_id, text = mine[0]
            conn.execute("INSERT INTO receipt (reminder_id, kind, at) VALUES (?, ?, ?)", (reminder_id, kind, now))
            copy = None
            if kind == "later":
                assert until is not None  # noqa: S101 - checked above
                # the same reminder once more, so it still says who it is from, and stays private
                of = conn.execute("SELECT from_member, private FROM reminder WHERE id = ?", (reminder_id,))
                [(by, private)] = of.fetchall()
                try:
                    at = datetime.fromtimestamp(until, TZ)
                    copy = scheduler.add_reminder(conn, member_id, text, at, by, private=bool(private))
                except ReminderError, ValueError, OverflowError, OSError:  # OSError: `fromtimestamp` of a huge value
                    raise _NotPossible from None
            was = memory.Undo("receipt" if kind == "done" else "later", reminder_id=reminder_id, copy_id=copy)
            memory.note_undo(conn, member_id, was, now)
            left = sum(number != reminder_id for number, _ in open_now)
            return Settled(kind, text, left, until if kind == "later" else None)
    except _NotPossible:
        return Settled("failed", None, 0, None)


# ---- the last text of moss ---------------------------------------------------------------------------------------

Unasked = Literal["reminder", "nudge", "daily", "weekly", "followup", "rhythm", "other"]
Reply = Literal["question", "choice", "time", "plan", "facts", "changed", "back", "info"]
_UNASKED: Final = frozenset(get_args(Unasked))
_KEPT: Final = 6  # texts of one parent


@dataclass(frozen=True)
class LastText:
    """What moss wrote to a parent. `number`: the reminder, or for `followup` and `rhythm` the first thing in it.

    Unasked are all of `Unasked`. A reply is a yes-or-no question or an offer (`question`; with `about` only the offer
    to keep as a thought what nobody has understood), a `choice`, "Wann soll ich dich erinnern?"
    (`time`; `about` is the message it is about and `thing` what it wants to be reminded of, if known),
    a question or a command about a plan (`plan`), one of the family round (`facts`), a change that `zurück` takes back
    (`changed`), the answer to `zurück` (`back`), or anything else (`info`; `thing` is the command that removes what
    was stored, if there is one, or with `setting` in `about` the one that changes a setting again; `enter` in `about`:
    an appointment that goes to Google; `number` is the own reminder that was saved).
    `is_kept`: it asks for a missing piece of a message that is private, and so is what comes of the answer.
    `text`: the whole message, for `chat_plans.who_answer`.
    """

    kind: Unasked | Reply
    at: int
    number: int | None = None
    about: str = field(default="", repr=False)
    thing: str | None = field(default=None, repr=False)
    is_kept: bool = False
    text: str = field(default="", repr=False)

    @property
    def is_unasked(self) -> bool:
        return self.kind in _UNASKED

    @property
    def is_alarm(self) -> bool:
        return self.kind in ("reminder", "nudge")


_texts: dict[int, list[LastText]] = {}  # only in memory, the latest last
_private: dict[int, tuple[str, int]] = {}  # only in memory: the private offer that went last, and when
_began: list[int] = [0]  # nothing is known of what was written before
_JUST_NOW: Final = 600  # seconds, as long as an offer waits


def begin(now: int) -> None:
    """moss has just started: a text from before may have had others behind it."""
    _texts.clear()
    _private.clear()
    _began[0] = now


def note_text(member_id: int, text: LastText) -> None:
    """This has reached the parent (`notify.deliver`), or is the answer to them (`chat.respond`)."""
    _texts[member_id] = [*_texts.get(member_id, []), text][-_KEPT:]


def has_asked_for_a_time(member_id: int) -> bool:
    """Was that the last thing noted here? `last_text` knows whether something was sent since."""
    texts = _texts.get(member_id)
    return bool(texts) and texts[-1].kind == "time"


def last_reply(member_id: int) -> LastText | None:
    """The answer noted last here. `last_text` knows whether something was sent since."""
    return next((one for one in reversed(_texts.get(member_id, [])) if not one.is_unasked), None)


def has_written_about(member_id: int, about: str) -> bool:
    """Is one of the texts noted here about this? Without it `last_text` need not look into the store."""
    return any(one.about == about for one in _texts.get(member_id, []))


def has_written_like(member_id: int, words: re.Pattern[str]) -> bool:
    """Does one of the texts noted here have these words? Without it `last_text` need not look into the store."""
    return any(words.search(one.text) is not None for one in _texts.get(member_id, []))


def has_asked_about_private(member_id: int) -> bool:
    """Is one of the texts noted here `is_kept`? Without it `last_text` need not look into the store."""
    return any(one.is_kept for one in _texts.get(member_id, []))


def saved_last(member_id: int, now: int) -> int | None:
    """The own reminder that was saved last, if nothing was asked or changed since and it is not ten minutes ago."""
    replies = [one for one in _texts.get(member_id, []) if not one.is_unasked and 0 <= now - one.at <= _JUST_NOW]
    for one in reversed(replies):
        if one.kind != "info" or one.number is not None:
            return one.number if one.kind == "info" else None
    return None


def note_private(member_id: int, text: str, now: int) -> None:
    """A private offer about this has gone, saved or not."""
    _private[member_id] = text, now


def private_before(member_id: int, now: int) -> str | None:
    """What the private offer of just now was about: the next one may correct it."""
    text, went_at = _private.get(member_id, ("", 0))
    return text if text and 0 <= now - went_at <= _JUST_NOW else None


def has_offered_to_keep(member_id: int) -> bool:
    """Was the last answer a message nobody understood, with the offer to keep it as a thought?"""
    replies = [one for one in _texts.get(member_id, []) if not one.is_unasked]
    return bool(replies) and replies[-1].kind == "question" and bool(replies[-1].about)


def unsaid(member_id: int, begun: int) -> None:
    """The answer moss has made from `begun` on did not get out."""
    _texts[member_id] = [one for one in _texts.get(member_id, []) if one.is_unasked or one.at < begun]


def last_text(
    conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None = None, *, unasked: bool = False
) -> LastText | None:
    """What moss wrote last to this parent; with `knew` the last text that the writer of this message could know. An
    answer counts before a reminder of the same second. None: unknown, moss has written nothing or has just started.
    `unasked`: only of what moss has sent by itself."""
    rows = conn.execute(
        "SELECT 'reminder', done_at, id FROM reminder WHERE member_id = :member AND outcome = 'sent' "
        "AND done_at BETWEEN :since AND :now UNION ALL SELECT 'nudge', n.at, n.reminder_id FROM nudge n "
        "JOIN reminder r ON r.id = n.reminder_id WHERE r.member_id = :member AND n.at > r.done_at "
        "AND n.at BETWEEN :since AND :now",
        {"member": member_id, "since": max(_began[0], now - NAMED_SECONDS), "now": now},
    )
    found = [LastText(*row) for row in rows.fetchall()]
    found += [one for one in _texts.get(member_id, []) if one.is_unasked or not unasked]
    known = [one for one in found if knew is None or knew.text(one.at)]
    # of equal ones `max` takes the first it sees
    return max(reversed(known), key=lambda one: (one.at, not one.is_unasked), default=None)


def is_last(conn: sqlite3.Connection, member_id: int, asked_at: int, now: int, knew: Knew | None = None) -> bool:
    """Is what moss has said at this time still the last thing that the writer of a yes could read? The one rule for a
    bare yes to a question of the talk: not after a reminder, a briefing, another answer or a start."""
    last = last_text(conn, member_id, now, knew)
    return last is not None and last.at == asked_at


def came_between(conn: sqlite3.Connection, member_id: int, asked_at: int, now: int) -> bool:
    """Has moss written something by itself since it asked? Also if nobody knows, after a start."""
    last = last_text(conn, member_id, now, unasked=True)
    return asked_at < _began[0] or (last is not None and last.at > asked_at)
