"""Reminder scheduler (decision E4): when is a reminder due, how is it worded, and the tick that sends it.

Delivery is at-least-once: claim (commit) -> send -> mark done (commit). A crash between send and mark
gives one duplicate after the lease; a lost reminder is worse than a duplicate. Nothing about a reminder
(text, member, address, id) ever reaches a log.
"""

import logging
import math
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Final, Literal, NamedTuple

from moss import state, store
from moss.channel import Outbound, Sender
from moss.parse import SNOOZE_DEFAULT_SECONDS as SNOOZE_DEFAULT_SECONDS
from moss.parse import SNOOZE_MAX_SECONDS as SNOOZE_MAX_SECONDS
from moss.parse import SNOOZE_MIN_SECONDS as SNOOZE_MIN_SECONDS
from moss.parse import TZ
from moss.visible import MAX_TEXT as MAX_TEXT
from moss.visible import text_ok

log = logging.getLogger(__name__)

TICK_SECONDS: Final = 30
LEASE_SECONDS: Final = 120
LATE_AFTER_SECONDS: Final = 300
MAX_DUE_AT: Final = 253402300799  # 9999-12-31T23:59:59Z
MAX_MEMBER_ID: Final = 2**63 - 1
AWAITING_SECONDS: Final = (
    43200  # how long a sent reminder waits for an answer; one constant for every user of the window
)
QUIET_START: Final = time(23, 0)  # decision E5: nothing is sent unasked from QUIET_START (included) to QUIET_END
QUIET_END: Final = time(6, 0)
MORNING: Final = time(6, 45)  # the daily briefing of a parent who has chosen no other time, see `morning_on`
EARLIEST_MORNING: Final = time(6, 0)
LATEST_MORNING: Final = time(11, 0)
EVENING: Final = time(18, 0)  # the follow-up, and on Sundays the weekly briefing
BEFORE_WEEK: Final = time(17, 0)  # on the day of a weekly briefing: new check-ups, and the outlook begins
LAST_CALL: Final = time(17, 55)  # no call to Claude begins later, so the briefing is never late
NUDGE_AFTER_SECONDS: Final = 1800
NUDGE_GAP_SECONDS: Final = 1800
NUDGE_MAX_PER_DAY: Final = 3

Due = Literal["wait", "now", "late"]
MayGo = Callable[[Literal["reminder", "nudge"], int], bool]  # asked before each claim: may this one go out now?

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

# The one definition of "no receipt exists for this reminder `r`": used by `receipt.settle`, by the nudge, and by the
# reminder itself, which does not go out once a parent has said that it is done.
UNRECEIPTED: Final = "NOT EXISTS (SELECT 1 FROM receipt x WHERE x.reminder_id = r.id)"

_DUE_ROWS: Final = (
    "SELECT r.id FROM reminder r JOIN member m ON m.id = r.member_id "  # noqa: S608 - only constants
    f"WHERE r.due_at <= :now AND {_OPEN} AND {UNRECEIPTED} AND {_NOT_PAUSED} AND m.channel = :channel "
    "AND (:only IS NULL OR m.address = :only) "
    "ORDER BY r.due_at, r.id"
)
_CLAIM: Final = (
    f"UPDATE reminder AS r SET claimed_at = :now WHERE r.id = :id AND {_OPEN} "  # noqa: S608 - only constants
    f"AND {UNRECEIPTED} AND {_NOT_PAUSED}"
)

# A sent reminder that gets its one nudge: old enough, not too old, no receipt, no nudge yet, no pause, and the member
# was not nudged within the gap nor `NUDGE_MAX_PER_DAY` times in 24 hours. The same text sits in the selection and in
# the claim, so a receipt, a pause or another nudge committed in between still stops it.
_NUDGE_ELIGIBLE: Final = (
    "r.outcome = 'sent' AND r.done_at <= :now - :after AND r.done_at >= :now - :awaiting "  # noqa: S608 - constants
    f"AND {UNRECEIPTED} "
    "AND NOT EXISTS (SELECT 1 FROM nudge n WHERE n.reminder_id = r.id) "
    f"AND {_NOT_PAUSED} "
    "AND NOT EXISTS (SELECT 1 FROM nudge g JOIN reminder gr ON gr.id = g.reminder_id "
    "WHERE gr.member_id = r.member_id AND g.at > :now - :gap) "
    "AND (SELECT count(*) FROM nudge d JOIN reminder dr ON dr.id = d.reminder_id "
    "WHERE dr.member_id = r.member_id AND d.at > :now - 86400) < :max"
)
_NUDGE_ROWS: Final = (
    "SELECT r.id FROM reminder r JOIN member m ON m.id = r.member_id "  # noqa: S608 - only constants
    f"WHERE {_NUDGE_ELIGIBLE} AND m.active = 1 AND m.channel = :channel "
    "AND (:only IS NULL OR m.address = :only) "
    "ORDER BY r.done_at DESC, r.id DESC"
)
_NUDGE_CLAIM: Final = (
    "INSERT INTO nudge (reminder_id, at) SELECT r.id, :now FROM reminder r "  # noqa: S608 - only constants
    f"WHERE r.id = :id AND {_NUDGE_ELIGIBLE}"
)
_FRESH: Final = (
    "SELECT r.text, r.due_at, m.channel, m.address, m.active, r.from_member FROM reminder r "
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


def render(text: str, due_at: int, kind: Due, by: str = "") -> str:
    """`by`: who has made it, if that was the other parent: "von Anna"."""
    head = f"Erinnerung {by}".rstrip()
    if kind == "now":
        return f"{head}: {text}"
    if kind == "late":
        when = datetime.fromtimestamp(due_at, TZ).strftime("%d.%m. %H:%M")
        return f"{head} (verspätet, fällig {when}): {text}"
    raise ValueError("a waiting reminder is never rendered")


def render_nudge(text: str) -> str:
    return f"Noch offen: {text}\nAntworte erledigt oder später."


def in_quiet_hours(at: int) -> bool:
    """Decision E5: is the Berlin wall clock at `at` (Unix seconds) inside the quiet window?"""
    wall = datetime.fromtimestamp(at, TZ).time()
    return wall >= QUIET_START or wall < QUIET_END


def morning_on(conn: sqlite3.Connection, member_id: int, day: date) -> time:
    """When the daily briefing of this parent comes on this day. The one answer for everybody who asks: whoever says yes
    before it finds the entry in it."""
    row = conn.execute(
        "SELECT at FROM briefing_time WHERE member_id = ? AND from_on <= ? ORDER BY from_on DESC LIMIT 1",
        (member_id, day.isoformat()),
    ).fetchone()
    return MORNING if row is None else time.fromisoformat(row[0])


def set_morning(conn: sqlite3.Connection, member_id: int, at: time, now: datetime, last: date | None) -> date:
    """From now on the daily briefing comes at `at`. The first day of that: today, if the briefing of today is still
    ahead at both times, else tomorrow. So none comes twice, and no yes of today is judged by a time that was not its
    own. `last` as in `briefing_due`."""
    if not EARLIEST_MORNING <= at <= LATEST_MORNING:
        raise ValueError("no time for a morning briefing")
    today = now.date()
    is_ahead = last != today and now.time() < min(at, morning_on(conn, member_id, today))
    first = today if is_ahead else today + timedelta(days=1)
    conn.execute("DELETE FROM briefing_time WHERE member_id = ? AND from_on > ?", (member_id, first.isoformat()))
    conn.execute(
        "INSERT INTO briefing_time (member_id, from_on, at) VALUES (?, ?, ?) "
        "ON CONFLICT (member_id, from_on) DO UPDATE SET at = excluded.at",
        (member_id, first.isoformat(), f"{at:%H:%M}"),
    )
    return first


def briefing_due(kind: Literal["daily", "weekly"], at: datetime, last: date | None, morning: time = MORNING) -> bool:
    """Is a briefing due at this Berlin time? `last` is the day of the last one, from its marker. `morning`: when the
    daily one of this parent comes (`morning_on`).

    A missed day is not caught up. A missed Sunday is, on Monday to Wednesday evening. A day after today comes from a
    clock that ran ahead and must not hold anything back.
    """
    today, evening = at.date(), at.time() >= EVENING
    if kind == "daily":
        return morning <= at.time() and not evening and last != today
    if not evening:
        return False
    if today.isoweekday() == 7:
        return last != today
    return today.isoweekday() <= 3 and last is not None and last < today - timedelta(days=today.isoweekday())


def is_of_this_week(day: date | None, today: date) -> bool:
    """Is it the last Sunday or later? Today counts, a day after it (a clock that ran ahead) does not."""
    return day is not None and today - timedelta(days=today.isoweekday() % 7) <= day <= today


def outlook_due(at: datetime, last: date | None) -> bool:
    """May the outlook begin, on a day with a weekly briefing? `last` is the day the last one began."""
    return BEFORE_WEEK <= at.time() <= LAST_CALL and not is_of_this_week(last, at.date())


def far_due(at: datetime, tried: date | None, last: date | None) -> bool:
    """May the far view be tried now? On a Sunday in January or July, until one has worked in this half of the year.

    `tried`: the day of the last try, there is one a Sunday. `last`: the day of the last one that worked. A day after
    today comes from a clock that ran ahead.
    """
    today = at.date()
    if today.isoweekday() != 7 or today.month not in (1, 7) or not BEFORE_WEEK <= at.time() <= LAST_CALL:
        return False
    has_worked = last is not None and last <= today and (last.year, last.month > 6) == (today.year, today.month > 6)
    return tried != today and not has_worked


def sender_words(conn: sqlite3.Connection, member_id: int, from_member: int | None) -> str:
    """ "von Anna" for a reminder that the other parent has made, else nothing."""
    from moss import memory  # here, not above: `memory` itself imports this module

    if from_member is None:
        return ""
    number = store.person_of(conn, from_member)
    found = None if number is None else memory.entry(conn, member_id, number)
    # one word without a sign of its own, so that `receipt` finds the end of the head
    name = "" if found is None else re.sub(r"[\s:()].*", "", memory.label(found.content), flags=re.DOTALL)
    return f"von {name}" if name else "vom anderen Elternteil"


def add_reminder(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    at: datetime,
    from_member: int | None = None,
    *,
    private: bool = False,
) -> int:
    """The only write path for reminders (admin now, chat in 1c). Returns the new id. `from_member`: the other parent,
    if they have made it. `private`: a parent wants to keep it, so Claude never reads it in a list."""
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
        cur = conn.execute(  # a number is never given twice: what moss counts in memory (`notify`, `late`) goes by it
            "INSERT INTO reminder (id, member_id, text, due_at, from_member, private) "
            "SELECT 1 + max(ifnull(max(id), 0), ?), ?, ?, ?, ?, ? FROM reminder",
            (store.last_reminder(conn), member_id, text, due_at, from_member, private),
        )
    except sqlite3.IntegrityError:
        raise ReminderError from None
    assert cur.lastrowid is not None  # noqa: S101 - an INSERT that succeeded always has a rowid
    return cur.lastrowid


def keep_private(conn: sqlite3.Connection, member_id: int, reminder_id: int) -> str | None:
    """A parent says afterwards that an own reminder is private. Its text, or None if it is not there."""
    row = conn.execute(
        "UPDATE reminder SET private = 1 WHERE id = ? AND member_id = ? AND from_member IS NULL RETURNING text",
        (reminder_id, member_id),
    ).fetchall()
    return row[0][0] if row else None


def _sender(conn: sqlite3.Connection, reminder_id: int, by: int | None) -> str:
    [(member_id,)] = conn.execute("SELECT member_id FROM reminder WHERE id = ?", (reminder_id,)).fetchall()
    return sender_words(conn, member_id, by)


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


def _nudge_params(now: int) -> dict[str, int]:
    return {
        "now": now,
        "after": NUDGE_AFTER_SECONDS,
        "awaiting": AWAITING_SECONDS,
        "pause": state.PAUSE_SECONDS,
        "gap": NUDGE_GAP_SECONDS,
        "max": NUDGE_MAX_PER_DAY,
    }


def _nudge_rows(conn: sqlite3.Connection, now: int, channel: str, only_address: str | None) -> list[int]:
    params = {**_nudge_params(now), "channel": channel, "only": only_address}
    return [row[0] for row in conn.execute(_NUDGE_ROWS, params)]


def _claim_nudge(conn: sqlite3.Connection, reminder_id: int, now: int) -> bool:
    try:
        return conn.execute(_NUDGE_CLAIM, {**_nudge_params(now), "id": reminder_id}).rowcount == 1
    except sqlite3.IntegrityError:
        return False


def _drop_question(conn: sqlite3.Connection, reminder_id: int) -> None:
    """Before anything goes out unasked: the next `ja` may mean this message, never the question asked before it.

    Runs before the claim: if this write fails, nothing is claimed yet and the next tick sends the message.
    """
    from moss import confirm  # here, not above: `confirm` itself imports this module

    row = conn.execute("SELECT member_id FROM reminder WHERE id = ?", (reminder_id,)).fetchone()
    if row is not None:
        confirm.drop_question(conn, row[0])


def _nudge(
    conn: sqlite3.Connection,
    now: int,
    channel: str,
    only_address: str | None,
    send: Callable[[Outbound], None],
    may_go: MayGo,
) -> None:
    """The one nudge of a reminder that waits too long: claim (commit), send. A failed send keeps the claim:
    at most once, like after a crash (R-1b-3), never a retry loop against a sender that is down."""
    nudged = 0
    for reminder_id in _nudge_rows(conn, now, channel, only_address):
        if not may_go("nudge", reminder_id):
            continue
        _drop_question(conn, reminder_id)
        if not _claim_nudge(conn, reminder_id, now):
            continue
        row = conn.execute(_FRESH, (reminder_id,)).fetchone()
        if row is None:  # forgotten since the claim
            continue
        text, _due_at, member_channel, address, active, _by = row
        if not active:
            continue
        try:
            send(Outbound(Sender(member_channel, address), render_nudge(text)))
        except BrokenPipeError:
            raise
        except Exception as exc:
            log.warning("nudge send failed: %s", type(exc).__name__)
            continue
        nudged += 1
    if nudged:
        log.info("nudges sent: %d", nudged)


def tick(
    conn: sqlite3.Connection,
    now: int,
    channel: str,
    only_address: str | None,
    send: Callable[[Outbound], None],
    may_go: MayGo = lambda kind, reminder_id: True,
) -> Tick:
    """Send every due reminder of this channel (and address). A failing send never stops the other rows."""
    done = 0
    failed = 0
    for reminder_id in _due_rows(conn, now, channel, only_address):
        if not may_go("reminder", reminder_id):
            continue
        _drop_question(conn, reminder_id)
        if not _claim(conn, reminder_id, now):
            continue
        row = conn.execute(_FRESH, (reminder_id,)).fetchone()
        if row is None:  # forgotten since the claim
            continue
        text, due_at, member_channel, address, active, by = row
        if not active:
            conn.execute(
                "UPDATE reminder SET done_at = ?, outcome = 'member_inactive' WHERE id = ?", (now, reminder_id)
            )
            done += 1
            continue
        try:
            said = render(text, due_at, due(due_at, now), _sender(conn, reminder_id, by))
            send(Outbound(Sender(member_channel, address), said))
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
    if not in_quiet_hours(now):  # E5 holds only what moss sends unasked: the nudge waits, it is not dropped
        _nudge(conn, now, channel, only_address, send, may_go)
    return Tick(done, failed)
