"""What moss keeps beside the entries of `memory` (parts W6-0 and W7-0): what became of a step, what it waits for, the
answers of the parents, moved dates, thoughts, journeys, closing times and offered rules, and what a yes to several
things at once does.

- Everything takes the person who asks. A number that is private to the other parent is like one that does not exist.
- Only `confirm.answer` calls `carry_out`, inside its transaction. It looks at every target again: what is not as it was
  when moss asked stays as it is and is named by its number.
- Whatever deletes a text marks the file for `memory.scrub` in the same transaction.
- `memory` never imports this file. No value here shows its content in `repr`, and nothing here logs.
"""

import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any, Final, Literal

from moss import family, local, memory, privacy, receipt, scheduler, store
from moss.memory import (
    Care,
    Covering,
    Entering,
    Entry,
    EntryError,
    Fact,
    Gathered,
    GatheredKind,
    Give,
    Goes,
    Gone,
    Journey,
    Option,
    Plan,
    PutOff,
    Step,
    Undo,
    Viewer,
)
from moss.scheduler import TZ
from moss.store import _mark_scrub

FREE_FROM: Final = 6  # `isoweekday` of the first day of the weekend: a closed Saturday is no gap


@dataclass(frozen=True, repr=False)
class Thought:
    """`is_own`: this reader wrote it. `month`: its first day, moss is silent until then. `told`: in how many weekly
    briefings this reader has had it. `word`: it is told when the next date with this word comes, and each time if
    `is_always`. `is_report`: something done that its writer has told for both ("Geschenk für Emil hab ich bestellt").
    It waits for nothing: the other parent reads it once in the morning, and it answers questions."""

    number: int
    text: str
    is_own: bool
    is_shared: bool
    day: date
    month: date | None
    origin: Literal["parent", "far"]
    state: Literal["offered", "kept"]
    told: int
    word: str | None = None
    is_always: bool = False
    is_report: bool = False


@dataclass(frozen=True, repr=False)
class Absence:
    """`is_told`: the other parent has had all of it in a briefing, with the note as it is now. `from_member`: the
    parent who entered it for the one who is away; then it is that one who reads it."""

    number: int
    member_id: int
    first_on: date
    last_on: date
    note: str | None
    is_told: bool
    from_member: int | None = None


@dataclass(frozen=True, repr=False)
class Offered:
    """`by` still owns the step, `to` may take it."""

    step_id: int
    by: int
    to: int
    absence: int


@dataclass(frozen=True, repr=False)
class Cover:
    """`number` is never shown: it says that nobody has changed the day since."""

    number: int
    day: date
    who: str


@dataclass(frozen=True, repr=False)
class Closure:
    number: int
    name: str
    first_on: date
    last_on: date
    covers: tuple[Cover, ...]


@dataclass(frozen=True, repr=False)
class StepEvent:
    """`old_on` is the day the step had, `new_on` the one it got; `day` is when it happened. Nobody is named."""

    step_id: int
    kind: Literal["done", "dropped", "moved", "put_off"]
    old_on: date
    new_on: date | None
    day: date


@dataclass(frozen=True, repr=False)
class Wait:
    """`until`: moss is silent before this day and asks once on it. `asked_on`: when it has asked."""

    until: date
    reason: str | None
    asked_on: date | None


@dataclass(frozen=True, repr=False)
class Answer:
    """`question` is None if nobody knows which one it belongs to. `is_own`: only its writer reads it, although both
    read the plan."""

    question: str | None
    text: str
    day: date
    is_own: bool = False


@dataclass(frozen=True, repr=False)
class Moved:
    """What the calendar says about the date of a plan. `new_on` only if `state` is "moved"."""

    old_on: date
    state: Literal["moved", "unclear", "gone"]
    new_on: date | None = None


@dataclass(frozen=True, repr=False)
class RuleOffer:
    """`entry` is None once the offer is gone. `is_open`: it can still get a yes. `is_accepted`: it got one, also if
    the rule was forgotten later."""

    steps: tuple[int, ...]
    day: date
    entry: int | None
    is_open: bool
    is_accepted: bool


@dataclass(frozen=True, repr=False)
class Done:
    """What a yes to several things did. `moved`: step and new day. `offered` and `ended`: step and for whom.
    `left`: what has changed since moss asked and was not touched, numbers or days, a day with its institution if the
    question had several. `label`: what was forgotten."""

    kind: GatheredKind
    numbers: tuple[int, ...] = ()
    texts: tuple[str, ...] = ()
    moved: tuple[tuple[int, date], ...] = ()
    offered: tuple[tuple[int, int], ...] = ()
    ended: tuple[tuple[int, int], ...] = ()
    days: tuple[date, ...] = ()
    left: tuple[int | date | tuple[date, str], ...] = ()
    label: str | None = None


@dataclass(frozen=True, repr=False)
class TakenBack:
    """One thing of the message that was taken back. `back`: it is as it was. `changed`: somebody has changed it since,
    so it stays. `gone`: there is nothing left to take back, a copy has been sent already. `maybe`: a reminder for the
    other parent, and nobody says whether it was out.

    `text`: of the step, the reminder, the stock, the rhythm or the appointment. `had_wait`: the step waited for
    somebody before it was done, and that does not come back. `lost_reason`: it waits again,
    and nobody knows for what."""

    was: Undo
    outcome: Literal["back", "changed", "gone", "maybe"]
    text: str | None = None
    had_wait: bool = False
    lost_reason: bool = False


@dataclass(frozen=True, repr=False)
class Chosen:
    """What became of one thing of a choice. `already`: it was done before. `changed`: it is not any more what it was,
    or the day is over. `title`: the plan of a step. `due_at`: of a reminder that was moved or handed over.
    `is_dropped`: with `already`, the step was struck and not done."""

    option: Option
    outcome: Literal["done", "already", "changed"]
    text: str | None = None
    title: str | None = None
    due_at: int | None = None
    is_dropped: bool = False


@dataclass(frozen=True, repr=False)
class SaidDate:
    """What a parent has said of an appointment. moss does not change the calendar."""

    number: int
    calendar_id: int
    title: str
    old_on: date
    state: Literal["off", "moved"]
    new_on: date | None
    new_at: time | None
    member_id: int


type Reported = Literal["done", "assigned", "moved", "reopened"]


@dataclass(frozen=True, repr=False)
class Report:
    """What the other parent, `by`, has told moss about a step."""

    step_id: int
    by: int
    what: Literal["done", "assigned", "reopened"]


type StockState = Literal[1, 2, 3]  # ordered, there again, used up


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _scrub(conn: sqlite3.Connection) -> None:
    """Outside a transaction at once. Inside one the mark is set, and the caller or the next start does it."""
    if not conn.in_transaction:
        memory.scrub(conn)


# ---- thoughts ----------------------------------------------------------------------------------------------------


def thoughts(conn: sqlite3.Connection, viewer: Viewer) -> tuple[Thought, ...]:
    """In the order of their numbers. Chosen in the database: a damaged private one never reaches the other parent."""
    rows = conn.execute(
        "SELECT id, text, member_id IS :viewer, shared, day, month, origin, state, "
        "(SELECT count(*) FROM thought_told WHERE thought_id = thought.id AND member_id = :viewer), word, always, "
        "EXISTS (SELECT 1 FROM app_meta WHERE key = 'reported-' || thought.id) "
        "FROM thought WHERE shared = 1 OR member_id = :viewer ORDER BY id",
        {"viewer": viewer},
    )
    return tuple(
        Thought(
            n,
            text,
            bool(own),
            bool(shared),
            date.fromisoformat(day),
            _day(month),
            origin,
            state,
            told,
            word,
            always > 0,
            bool(is_report),
        )
        for n, text, own, shared, day, month, origin, state, told, word, always, is_report in rows
    )


def _sees_thought(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    row = conn.execute("SELECT 1 FROM thought WHERE id = ? AND (shared = 1 OR member_id = ?)", (number, actor))
    return row.fetchone() is not None


def share_thought(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    """From now on both parents read it. False for one that is not a private thought of this person."""
    done = conn.execute("UPDATE thought SET shared = 1 WHERE id = ? AND member_id = ? AND shared = 0", (number, actor))
    if done.rowcount:
        memory.end_undo(conn, actor)
    return done.rowcount == 1


def keep_thought(conn: sqlite3.Connection, actor: int, number: int, month: date | None = None) -> bool:
    """It is told again as if it were new, from this month on, for everybody who reads it. None: from now on."""
    with memory._transaction(conn):
        if not _sees_thought(conn, actor, number):
            return False
        conn.execute("UPDATE thought SET state = 'kept', month = ? WHERE id = ?", (_iso(month), number))
        conn.execute("DELETE FROM thought_told WHERE thought_id = ?", (number,))
        memory.end_undo(conn, actor)
    return True


def thought_became_plan(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    """Its text stands in a proposal now, so the thought goes."""
    with memory._transaction(conn):
        if not _sees_thought(conn, actor, number):
            return False
        conn.execute("DELETE FROM thought WHERE id = ?", (number,))
        memory.clear_marker(conn, f"reported-{number}")
        memory.end_undo(conn, actor)
        _mark_scrub(conn)
    _scrub(conn)
    return True


def offer_points(conn: sqlite3.Connection, points: Sequence[tuple[str, date | None]], now: int) -> tuple[int, ...]:
    """The questions of the far view, each with its month or none, for both parents."""
    with memory._transaction(conn):
        return tuple(_add_thought(conn, text, None, now, month) for text, month in points)


def note_thought(conn: sqlite3.Connection, member_id: int, text: str, word: str, now: int, *, is_always: bool) -> int:
    """A thought of this parent alone, for the next date with this word, or for each one. Its number."""
    with memory._transaction(conn):
        return _add_thought(conn, text, member_id, now, word=word, is_always=is_always)


def _add_thought(
    conn: sqlite3.Connection,
    text: str,
    member_id: int | None,
    now: int,
    month: date | None = None,
    *,
    word: str | None = None,
    is_always: bool = False,
    is_report: bool = False,
) -> int:
    number = memory._next_number(conn)
    is_far = member_id is None
    conn.execute(
        "INSERT INTO thought (id, text, member_id, shared, day, month, origin, state, word, always) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            number,
            memory._text(text, 200),
            member_id,
            is_far or is_report,
            _iso(_today(now)),
            _iso(month),
            "far" if is_far else "parent",
            "offered" if is_far else "kept",
            None if word is None else memory._text(word, 60),
            is_always,
        ),
    )
    if is_report:
        memory.set_marker(conn, f"reported-{number}", "1")
    memory.end_undo(conn, member_id)
    return number


def drop_offered(conn: sqlite3.Connection, before: date) -> None:
    """The questions of the far view that are older than this day and that nobody has kept."""
    with memory._transaction(conn):
        gone = conn.execute("DELETE FROM thought WHERE state = 'offered' AND day < ?", (_iso(before),)).rowcount
        if gone:
            _mark_scrub(conn)
    if gone:
        _scrub(conn)


def told(conn: sqlite3.Connection, member_id: int, numbers: Iterable[int], day: date) -> None:
    """These thoughts stood in a briefing of this parent. The same day counts once."""
    with memory._transaction(conn):
        for number in numbers:
            if _sees_thought(conn, member_id, number):
                conn.execute("INSERT OR IGNORE INTO thought_told VALUES (?, ?, ?)", (number, member_id, _iso(day)))


# ---- an order that waits for the names of the parents ------------------------------------------------------------

Way = Literal["plane", "letter", "sentence", "again"]


@dataclass(frozen=True, repr=False)
class Order:
    """`text`: as it was typed; for `again` the number of the plan. `is_reminded`: moss has said that it waits."""

    way: Way
    text: str
    private: bool
    at: int
    is_reminded: bool = False


def let_order_wait(conn: sqlite3.Connection, member_id: int, order: Order) -> None:
    """The last one counts."""
    with memory._transaction(conn):
        drop_order(conn, member_id)
        conn.execute(
            "INSERT INTO waiting_order VALUES (?, ?, ?, ?, ?, ?)",
            (member_id, order.way, order.text, order.private, order.at, order.is_reminded),
        )


def waiting_order(conn: sqlite3.Connection, member_id: int) -> Order | None:
    row = conn.execute(
        "SELECT way, text, private, at, is_reminded FROM waiting_order WHERE member_id = ?", (member_id,)
    ).fetchone()
    return None if row is None else Order(row[0], row[1], bool(row[2]), row[3], bool(row[4]))


def drop_order(conn: sqlite3.Connection, member_id: int) -> None:
    if conn.execute("DELETE FROM waiting_order WHERE member_id = ?", (member_id,)).rowcount:
        _mark_scrub(conn)


# ---- what a week has left for the morning after it ---------------------------------------------------------------


def set_later(conn: sqlite3.Connection, member_id: int, sunday: date, text: str) -> None:
    """The finished line for this parent, with nothing in it that only the other one may read. Neither a restart nor a
    change in the calendar takes it away. Empty: there is none."""
    with memory._transaction(conn):
        clear_later(conn, member_id)
        if text:
            conn.execute("INSERT INTO week_later VALUES (?, ?, ?)", (member_id, _iso(sunday), text))


def later(conn: sqlite3.Connection, member_id: int, sunday: date) -> str:
    row = conn.execute(
        "SELECT text FROM week_later WHERE member_id = ? AND sunday = ?", (member_id, _iso(sunday))
    ).fetchone()
    return "" if row is None else row[0]


def clear_later(conn: sqlite3.Connection, member_id: int) -> None:
    """It has been read."""
    if conn.execute("DELETE FROM week_later WHERE member_id = ?", (member_id,)).rowcount:
        _mark_scrub(conn)


def end_later(conn: sqlite3.Connection, sunday: date) -> None:
    """The lines of the weeks before this Sunday are over."""
    with memory._transaction(conn):
        if conn.execute("DELETE FROM week_later WHERE sunday < ?", (_iso(sunday),)).rowcount:
            _mark_scrub(conn)


# ---- journeys ----------------------------------------------------------------------------------------------------


def absences(conn: sqlite3.Connection, viewer: Viewer, first: date, last: date) -> tuple[Absence, ...]:
    """Everybody who is away on one of these days, the earliest first. Both parents read all of them."""
    rows = conn.execute(
        "SELECT id, member_id, first_on, last_on, note, told_on IS NOT NULL, from_member FROM absence "
        "WHERE first_on <= ? AND last_on >= ? ORDER BY first_on, id",
        (_iso(last), _iso(first)),
    )
    return tuple(
        Absence(n, who, date.fromisoformat(begins), date.fromisoformat(ends), note, bool(is_told), by)
        for n, who, begins, ends, note, is_told, by in rows
    )


def set_absence_note(conn: sqlite3.Connection, actor: int, number: int, note: str) -> bool:
    """Only for the one who travels. It takes the place of an earlier one, and the other parent gets all of it anew. Who
    writes a note to what the other parent has entered knows of it, and need not be told."""
    with memory._transaction(conn):
        row = conn.execute("SELECT note FROM absence WHERE id = ? AND member_id = ?", (number, actor)).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE absence SET note = ?, told_on = iif(from_member IS NULL, NULL, ifnull(told_on, first_on)) "
            "WHERE id = ?",
            (memory._text(note, 500), number),
        )
        memory.end_undo(conn, actor)
        if row[0] is not None:
            _mark_scrub(conn)
    if row[0] is not None:
        _scrub(conn)
    return True


def absence_told(conn: sqlite3.Connection, member_id: int, numbers: Iterable[int], day: date) -> None:
    """All of it stood in the briefing of this parent, who is not the one who has entered it."""
    with memory._transaction(conn):
        for number in numbers:
            conn.execute(
                "UPDATE absence SET told_on = ? WHERE id = ? AND ifnull(from_member, member_id) <> ?",
                (_iso(day), number, member_id),
            )


def offers(conn: sqlite3.Connection, viewer: Viewer, today: date) -> dict[int, Offered]:
    """Step -> its offer, until the journey is over. A private step is never offered, so both parents read all."""
    rows = conn.execute(
        "SELECT o.step_id, a.member_id, o.member_id, a.id FROM step_offer o JOIN absence a ON a.id = o.absence_id "
        "JOIN step s ON s.id = o.step_id JOIN entry e ON e.id = s.entry_id "
        "WHERE a.last_on >= ? AND s.status = 'open' AND e.status = 'active' AND e.private = 0",
        (_iso(today),),
    )
    return {step: Offered(step, by, to, absence) for step, by, to, absence in rows}


# ---- closing times -----------------------------------------------------------------------------------------------


def closures(conn: sqlite3.Connection, viewer: Viewer, first: date) -> tuple[Closure, ...]:
    """Those that are not over on this day, the earliest first. Both parents read all of them."""
    covers: dict[int, list[Cover]] = {}
    for number, closure, day, who in conn.execute("SELECT id, closure_id, day, who FROM cover ORDER BY day"):
        covers.setdefault(closure, []).append(Cover(number, date.fromisoformat(day), who))
    rows = conn.execute(
        "SELECT id, name, first_on, last_on FROM closure WHERE last_on >= ? ORDER BY first_on, id",
        (_iso(first),),
    )
    return tuple(
        Closure(n, name, date.fromisoformat(begins), date.fromisoformat(ends), tuple(covers.get(n, ())))
        for n, name, begins, ends in rows
    )


# ---- steps that wait for others ----------------------------------------------------------------------------------


def waits(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, Wait]:
    """Step -> what it waits for, also when that day is over. Only open steps of running plans this person may see."""
    rows = conn.execute(
        "SELECT w.step_id, w.until, w.reason, w.asked_on FROM step_wait w JOIN step s ON s.id = w.step_id "
        "JOIN entry e ON e.id = s.entry_id "
        "WHERE s.status = 'open' AND e.status = 'active' AND (e.private = 0 OR e.created_by = ?)",
        (viewer,),
    )
    return {step: Wait(date.fromisoformat(until), reason, _day(asked)) for step, until, reason, asked in rows}


def set_wait(conn: sqlite3.Connection, actor: int, step_id: int, until: date, reason: str | None, now: int) -> bool:
    """The step rests until this day, and an offer of it is over. Without a reason the old one stays.

    False if this person has no such open step of a running plan, or if the day is not after today.
    """
    with memory._transaction(conn):
        found = memory.find_step(conn, actor, step_id)
        if found is None or (found[0].status, found[2].status) != ("active", "open") or until <= _today(now):
            return False
        conn.execute("DELETE FROM step_offer WHERE step_id = ?", (step_id,))
        old = conn.execute("SELECT reason, until FROM step_wait WHERE step_id = ?", (step_id,)).fetchone()
        kept = None if old is None else old[0]
        new = kept if reason is None else memory._text(reason, 60)
        conn.execute("INSERT OR REPLACE INTO step_wait VALUES (?, ?, ?, NULL)", (step_id, _iso(until), new))
        if kept is not None and kept != new:
            _mark_scrub(conn)
        # "1": the reason of the wait before is gone
        was = Undo("wait", step_id, old_until=None if old is None else _day(old[1]))
        memory.note_undo(conn, actor, replace(was, old_value=None if kept == new else "1"), now)
        memory._note_changed(conn, actor, step_id)
    return True


def end_wait(conn: sqlite3.Connection, actor: int, step_id: int, now: int) -> bool:
    """The step waits no longer and its reason is gone. It is as if the question about it had been asked yesterday: so
    it comes back into the mornings from today on, however long it is overdue. False if it does not wait."""
    with memory._transaction(conn):
        wait = waits(conn, actor).get(step_id)
        if wait is None:
            return False
        before = _iso(_today(now) - timedelta(days=1))
        conn.execute(
            "UPDATE step_wait SET until = ?, reason = NULL, asked_on = ? WHERE step_id = ?", (before, before, step_id)
        )
        if wait.reason is not None:
            _mark_scrub(conn)
        memory._note_changed(conn, actor, step_id)
        memory.end_undo(conn, actor)
    return True


def wait_asked(conn: sqlite3.Connection, member_id: int, steps: Iterable[int], day: date) -> None:
    """The question about these steps stood in the briefing of this parent."""
    with memory._transaction(conn):
        for step in waits(conn, member_id).keys() & set(steps):
            conn.execute("UPDATE step_wait SET asked_on = ? WHERE step_id = ?", (_iso(day), step))


# ---- what the parents have answered ------------------------------------------------------------------------------


def answers(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, tuple[Answer, ...]]:
    """Plan -> its answers, the oldest first. Only plans this person may see, and no answer that is only for the other
    parent."""
    rows = conn.execute(
        "SELECT a.entry_id, a.question, a.answer, a.day, a.only_member IS NOT NULL FROM plan_answer a "
        "JOIN entry e ON e.id = a.entry_id WHERE (e.private = 0 OR e.created_by = :viewer) "
        "AND (a.only_member IS NULL OR a.only_member = :viewer) ORDER BY a.id",
        {"viewer": viewer},
    )
    found: dict[int, tuple[Answer, ...]] = {}
    for plan, question, text, day, is_own in rows:
        found[plan] = (*found.get(plan, ()), Answer(question, text, date.fromisoformat(day), bool(is_own)))
    return found


# ---- the questions of a plan -------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Hint:
    """What Claude has said beside a question: the step that needs the answer, and what moss assumes without one. The
    assumption is a guess, so it is no answer of a parent and never goes back to Claude."""

    step: str | None = None
    assumption: str | None = None


@dataclass(frozen=True, repr=False)
class PlanQuestion(Hint):
    """`asked_of` and `asked_on`: moss has put it to this parent by itself. `told_on`: it has named the assumption."""

    asked_of: int | None = None
    asked_on: date | None = None
    told_on: date | None = None


def plan_questions(conn: sqlite3.Connection, viewer: Viewer) -> dict[tuple[int, str], PlanQuestion]:
    """What is known of the questions of the plans this person may see, by plan and text."""
    rows = conn.execute(
        "SELECT q.entry_id, q.question, q.step, q.assumption, q.asked_of, q.asked_on, q.told_on FROM plan_question q "
        "JOIN entry e ON e.id = q.entry_id WHERE e.private = 0 OR e.created_by = ?",
        (viewer,),
    )
    return {
        (entry, question): PlanQuestion(step, assumption, of, _day(asked), _day(told))
        for entry, question, step, assumption, of, asked, told in rows
    }


def note_hints(conn: sqlite3.Connection, created_by: int, entry_id: int, hints: Mapping[str, Hint]) -> None:
    """The last word of Claude counts. What moss has asked or said already stays noted. Nothing for a plan that this
    person may not see."""
    for question, hint in hints.items():
        conn.execute(
            "INSERT INTO plan_question (entry_id, question, step, assumption) SELECT id, ?, ?, ? FROM entry "
            "WHERE id = ? AND (private = 0 OR created_by = ?) "
            "ON CONFLICT (entry_id, question) DO UPDATE SET step = excluded.step, assumption = excluded.assumption",
            (question, hint.step, hint.assumption, entry_id, created_by),
        )


def rename_steps(conn: sqlite3.Connection, created_by: int, entry_id: int, names: Mapping[str, str]) -> None:
    """These steps have other words now, and their questions stay with them."""
    for old, new in names.items():
        conn.execute(
            "UPDATE plan_question SET step = ? WHERE entry_id = ? AND step = ? "
            "AND entry_id IN (SELECT id FROM entry WHERE private = 0 OR created_by = ?)",
            (new, entry_id, old, created_by),
        )


def note_asked(conn: sqlite3.Connection, member_id: int, entry_id: int, question: str, day: date) -> None:
    """moss has put this question to this parent by itself, and does not do so again."""
    conn.execute(
        "INSERT INTO plan_question (entry_id, question, asked_of, asked_on) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (entry_id, question) DO UPDATE SET asked_of = excluded.asked_of, asked_on = excluded.asked_on",
        (entry_id, question, member_id, day.isoformat()),
    )


def note_told(conn: sqlite3.Connection, member_id: int, entry_id: int, question: str, day: date) -> None:
    """This parent has read what moss assumes. Once is enough."""
    conn.execute(
        "UPDATE plan_question SET told_on = ? WHERE entry_id = ? AND question = ? "
        "AND entry_id IN (SELECT id FROM entry WHERE private = 0 OR created_by = ?)",
        (day.isoformat(), entry_id, question, member_id),
    )


# ---- dates that have moved ---------------------------------------------------------------------------------------


def moved(
    conn: sqlite3.Connection, viewer: Viewer, today: date, *, by_own: bool = True, with_done: bool = False
) -> dict[int, Moved]:
    """Plan -> what happened to its date, as this person may know it: from calendars and plans that they see. For
    `memory.SHARED` from a calendar for both, or if the own calendars of two active parents say the same (not without
    `by_own`: one parent must not learn what is in the calendar of the other).

    Nothing if the plan has another day by now, if the old day and the new one are over, if a calendar this person sees
    still has the date on the old day, or while the same is said of the plan that this one extends. A finished plan is
    left out unless `with_done`.
    """
    rows = conn.execute(
        "SELECT v.entry_id, v.old_on, v.state, v.new_on, c.member_id, m.active FROM plan_moved v "
        "JOIN calendar c ON c.id = v.calendar_id LEFT JOIN member m ON m.id = c.member_id"
    ).fetchall()
    said: dict[int, dict[Moved, set[int | None]]] = {}
    for number, old_on, state, new_on, reader, active in rows:
        if reader in (None, viewer) or (viewer == memory.SHARED and active):
            row = Moved(date.fromisoformat(old_on), state, _day(new_on))
            said.setdefault(number, {}).setdefault(row, set()).add(reader)
    found: dict[int, Moved] = {}
    for number, by in said.items():
        entry = memory.entry(conn, viewer, number)
        statuses = ("active", "done") if with_done else ("active",)
        if entry is None or entry.status not in statuses or not isinstance(entry.content, memory.Plan):
            continue
        plan = entry.content
        valid = [
            row
            for row, readers in by.items()
            if (viewer != memory.SHARED or None in readers or (by_own and len(readers) > 1))
            and row.old_on == plan.target_on
            and max(row.new_on or row.old_on, row.old_on) >= today
        ]
        if valid and not _still_there(conn, viewer, plan):
            days = {row.new_on for row in valid if row.new_on is not None}
            is_clear = len(days) < 2 and all(row.state != "unclear" for row in valid)
            certain = next((row for row in valid if row.state == "moved"), valid[0])  # one that is gone elsewhere, too
            found[number] = certain if is_clear else Moved(plan.target_on, "unclear")
    return {n: one for n, one in found.items() if memory.marker(conn, f"extends-{n}") not in map(str, found)}


def _still_there(conn: sqlite3.Connection, viewer: Viewer, plan: memory.Plan) -> bool:
    day, names = plan.target_on.isoformat(), {plan.title.casefold(), plan.occasion.casefold()}
    if isinstance(viewer, int):
        there = store.appointments(conn, viewer, day, day)
    else:
        there = store.shared_appointments(conn, day, day)
    # one that began before and still lasts may be the very one that has moved
    return any(first == day and title.casefold() in names for first, _, _, title in there)


def moved_in(conn: sqlite3.Connection, calendar_id: int) -> dict[int, Moved]:
    """Plan -> what is stored from this calendar, also what counts no more. Only for the run over the calendars."""
    rows = conn.execute("SELECT entry_id, old_on, state, new_on FROM plan_moved WHERE calendar_id = ?", (calendar_id,))
    return {n: Moved(date.fromisoformat(old), state, _day(new)) for n, old, state, new in rows}


def set_moved(conn: sqlite3.Connection, entry_id: int, calendar_id: int, what: Moved) -> None:
    """This calendar says so about the plan now. A mark from an earlier move, that is over, does not count for it."""
    with memory._transaction(conn):
        _drop_moved_marks(conn, entry_id)
        conn.execute(
            "INSERT OR REPLACE INTO plan_moved VALUES (?, ?, ?, ?, ?)",
            (entry_id, calendar_id, _iso(what.old_on), what.state, _iso(what.new_on)),
        )


def drop_moved(conn: sqlite3.Connection, entry_id: int, calendar_id: int | None = None) -> None:
    """What this calendar, or every calendar (None), says about the date of the plan. With the last one that a
    parent sees, their mark goes."""
    with memory._transaction(conn):
        conn.execute(
            "DELETE FROM plan_moved WHERE entry_id = :n AND (:calendar IS NULL OR calendar_id = :calendar)",
            {"n": entry_id, "calendar": calendar_id},
        )
        _drop_moved_marks(conn, entry_id)


@dataclass(frozen=True, repr=False)
class Extended:
    """A plan, with its open steps."""

    entry: Entry
    plan: Plan
    steps: tuple[Step, ...]


def extended(conn: sqlite3.Connection, member_id: int, number: int) -> list[Extended]:
    """The plan, and what extends it as far as this parent sees it and it is about the same day."""
    found = list[Extended]()
    for entry in (memory.entry(conn, member_id, number), *memory.entries(conn, member_id, "plan", "active")):
        if entry is None or not isinstance(entry.content, Plan):
            continue
        plan = entry.content
        if not found or (
            memory.marker(conn, f"extends-{entry.id}") == str(number) and plan.target_on == found[0].plan.target_on
        ):
            found.append(Extended(entry, plan, tuple(step for step in plan.steps if step.status == "open")))
    return found


def take_plan(conn: sqlite3.Connection, actor: int, number: int, days: int, now: int) -> tuple[Step, ...] | None:
    """The plan, and what extends it, is so many days later, and the steps that went along. None if it cannot move.
    Deadlines, and every day a parent has named, stay. What would be over gets today. With it goes what the calendars
    said about its day."""
    today, by, taken = datetime.fromtimestamp(now, scheduler.TZ).date(), timedelta(days=days), list[Step]()
    with memory._transaction(conn):
        group = extended(conn, actor, number)
        if not group or any(
            one.entry.status != "active" or memory._is_past(memory.last_day(one.plan) + by, now) for one in group
        ):
            return None
        for one in group:
            if not memory.move_plan(conn, actor, one.entry.id, days, now):
                raise RuntimeError("a plan that was there cannot move")
            for step in one.steps:
                if by and not step.due_fixed and step.id is not None:
                    due = max(step.due_on + by, today)
                    memory.change_step(conn, actor, step.id, "move", now, due_on=due, put_off=True)
                    taken.append(replace(step, due_on=due))
            drop_moved(conn, one.entry.id)
    return tuple(taken)


def _drop_moved_marks(conn: sqlite3.Connection, entry_id: int) -> None:
    """Of every parent for whom no calendar says anything about it. What one in the calendar of the other says does not
    count: it would show in what this parent reads."""
    conn.execute(
        "DELETE FROM app_meta WHERE key IN (SELECT 'moved-' || m.id || '-' || :n FROM member m WHERE NOT EXISTS "
        "(SELECT 1 FROM plan_moved v JOIN calendar c ON c.id = v.calendar_id "
        "WHERE v.entry_id = :n AND (c.member_id IS NULL OR c.member_id = m.id)))",
        {"n": entry_id},
    )


# ---- what became of the steps ------------------------------------------------------------------------------------


def history(conn: sqlite3.Connection, viewer: Viewer, entry_id: int) -> tuple[StepEvent, ...]:
    """What happened to the steps of this plan, the oldest first. Nothing for one that this person may not see."""
    if memory.entry(conn, viewer, entry_id) is None:
        return ()
    rows = conn.execute(
        "SELECT v.step_id, v.kind, v.old_on, v.new_on, v.day FROM step_event v JOIN step s ON s.id = v.step_id "
        "WHERE s.entry_id = ? ORDER BY v.id",
        (entry_id,),
    )
    return tuple(
        StepEvent(step, kind, date.fromisoformat(old), _day(new), date.fromisoformat(day))
        for step, kind, old, new, day in rows
    )


def has_history(conn: sqlite3.Connection, viewer: Viewer) -> bool:
    """Is there anything of the kind that this person may see? The same with and without a private plan of the other."""
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM step_event v JOIN step s ON s.id = v.step_id JOIN entry e ON e.id = s.entry_id "
        "WHERE e.private = 0 OR e.created_by = :viewer) "
        "OR EXISTS (SELECT 1 FROM past_value p JOIN entry e ON e.id = p.entry_id "
        "WHERE e.private = 0 OR e.created_by = :viewer)",
        {"viewer": viewer},
    ).fetchone()
    return bool(row[0])


# ---- offered rules -----------------------------------------------------------------------------------------------


def rule_offers(conn: sqlite3.Connection, now: int) -> tuple[RuleOffer, ...]:
    """Every offer there was, the oldest first, with those of its steps that are still there. Only shared plans."""
    rows = conn.execute(
        "SELECT o.day, o.step_id, o.entry_id, o.accepted FROM rule_offer o JOIN step s ON s.id = o.step_id "
        "JOIN entry e ON e.id = s.entry_id WHERE e.private = 0 ORDER BY o.day, o.step_id"
    )
    found: dict[str, list[tuple[int, int | None, int]]] = {}
    for day, step, number, accepted in rows:
        found.setdefault(day, []).append((step, number, accepted))
    result = []
    for day, parts in found.items():
        number = parts[0][1]
        entry = None if number is None else memory.entry(conn, memory.SHARED, number)
        is_open = entry is not None and memory.is_open(entry, now)
        steps = tuple(step for step, _, _ in parts)
        result.append(RuleOffer(steps, date.fromisoformat(day), number, is_open, any(yes for _, _, yes in parts)))
    return tuple(result)


def offer_rule(conn: sqlite3.Connection, step_ids: Sequence[int], text: str, now: int) -> int:
    """Propose a rule to both parents and note which steps it comes from. An open offer for them is given back as it is.

    `EntryError` if one of the steps is private or about health, or if there was another offer today: the day is what
    tells two offers apart.
    """
    steps = tuple(sorted(set(step_ids)))
    with memory._transaction(conn):
        for one in rule_offers(conn, now):
            if one.is_open and one.entry is not None and one.steps == steps:
                return one.entry
        today = _iso(_today(now))
        is_second = conn.execute("SELECT 1 FROM rule_offer WHERE day = ?", (today,)).fetchone() is not None
        found = [_shared_step(conn, step) for step in steps]
        if is_second or not found or not all(found):
            raise EntryError from None
        practices = [family.translated(name) for name in memory.names(conn) if name.kind == "practice"]
        health = privacy.is_health(text, practices) or local.here().is_yes(text)
        number = memory.propose(
            conn, Fact("circumstance", text), created_by=None, private=False, health=health, now=now
        )
        if number is None:  # only a word needs no question
            raise EntryError from None
        memory.set_marker(conn, f"rule-{number}", "1")
        for step in steps:
            conn.execute("INSERT INTO rule_offer VALUES (?, ?, ?, 0)", (step, today, number))
        return number


def _shared_step(conn: sqlite3.Connection, step_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM step s JOIN entry e ON e.id = s.entry_id WHERE s.id = ? AND e.private = 0 AND e.health = 0",
        (step_id,),
    )
    return row.fetchone() is not None


# ---- the yes to several things -----------------------------------------------------------------------------------


def carry_out(conn: sqlite3.Connection, member_id: int, gathered: Gathered, now: int) -> Done:
    """All of it or nothing. Only `confirm.answer` calls this, inside its transaction (a scan holds that)."""
    content: Any = gathered.content
    with memory._transaction(conn):
        memory.end_undo(conn, member_id)
        if gathered.kind == "thoughts":
            numbers = tuple(_add_thought(conn, text, member_id, now, is_report=gathered.for_both) for text in content)
            return Done("thoughts", numbers, content)
        if gathered.kind == "later":
            moved, ended, left = _put_off(conn, member_id, content, now)
            return Done("later", moved=moved, ended=ended, left=left)
        if gathered.kind == "away":
            return _go_away(conn, member_id, content, now)
        if gathered.kind == "care":
            return _take_care(conn, content)
        if gathered.kind == "goes":
            is_same = goes_there(conn, member_id, content.title, content.day) == content.over
            if not is_same or not set_goes(conn, member_id, content, now):
                return Done("goes", left=((content.day, content.title),))
            return Done("goes", texts=(content.title,), days=(content.day,))
        if gathered.kind == "enter":
            return _enter(conn, member_id, content, now)
        return _let_go(conn, member_id, content, now)


def _enter(conn: sqlite3.Connection, member_id: int, new: Entering, now: int) -> Done:
    """Without a day in what it did: the same appointment is there meanwhile."""
    day = new.day.isoformat()
    row = (day, None, new.at, new.title)
    if row in store.shared_appointments(conn, day, day):
        return Done("enter", texts=(new.title,))
    if not store.enter_appointment(conn, member_id, row, new.minutes, now, health=new.stays_here):
        return Done("enter", left=((new.day, new.title),))
    return Done("enter", texts=(new.title,), days=(new.day,))


type _Moved = tuple[tuple[tuple[int, date], ...], tuple[tuple[int, int], ...], tuple[int, ...]]


def _put_off(conn: sqlite3.Connection, member_id: int, moves: Sequence[PutOff], now: int) -> _Moved:
    """Only steps that are what they were, and never a deadline."""
    moved, ended, left = [], [], []
    offered, waiting = offers(conn, member_id, _today(now)), waits(conn, member_id)
    for one in moves:
        found = memory.find_step(conn, member_id, one.step_id)
        wait = waiting.get(one.step_id)
        until = None if wait is None else wait.until
        is_same = found is not None and (one.due_on, False, one.owner, one.member_id, one.target_on, one.until) == (
            found[2].due_on,
            found[2].due_fixed,
            found[2].owner,
            found[2].member_id,
            memory.last_day(found[1]),
            until,
        )
        if not is_same or one.new_on > one.target_on:
            left.append(one.step_id)
            continue
        result = memory.change_step(conn, member_id, one.step_id, "move", now, due_on=one.new_on, put_off=True)
        if result.outcome != "changed":  # done meanwhile, or the new day is over
            left.append(one.step_id)
            continue
        conn.execute(  # a step that rests and has not been asked about: moss does not ask before its new day
            "UPDATE step_wait SET until = :new WHERE step_id = :step AND asked_on IS NULL AND until < :new",
            {"new": _iso(one.new_on), "step": one.step_id},
        )
        moved.append((one.step_id, one.new_on))
        ended += [(one.step_id, offered[one.step_id].to)] if one.step_id in offered else []
    return tuple(moved), tuple(ended), tuple(left)


def _go_away(conn: sqlite3.Connection, member_id: int, journey: Journey, now: int) -> Done:
    numbers = []
    for who in journey.who or (member_id,):
        number = memory._next_number(conn)
        numbers.append(number)
        conn.execute(
            "INSERT INTO absence (id, member_id, first_on, last_on, from_member) VALUES (?, ?, ?, ?, ?)",
            (number, who, _iso(journey.first_on), _iso(journey.last_on), None if who == member_id else member_id),
        )
        _take_over(conn, number, who, journey.instead)
    moved, ended, left = _put_off(conn, member_id, journey.moves, now)
    offered, not_offered = [], []
    for one in journey.offers:
        if journey.who or not _can_give(conn, member_id, one):
            not_offered.append(one.step_id)
            continue
        conn.execute("INSERT OR REPLACE INTO step_offer VALUES (?, ?, ?)", (one.step_id, one.to, numbers[0]))
        offered.append((one.step_id, one.to))
    return Done("away", tuple(numbers), moved=moved, offered=tuple(offered), ended=ended, left=(*left, *not_offered))


def _take_over(conn: sqlite3.Connection, number: int, who: int, olds: Sequence[int]) -> None:
    """The new absence of this person gets the notes of the old ones and the steps that are offered for them."""
    notes = []
    for old in olds:
        row = conn.execute("SELECT note FROM absence WHERE id = ? AND member_id = ?", (old, who)).fetchone()
        if row is None:
            continue
        notes += [row[0]] if row[0] is not None else []
        conn.execute("UPDATE step_offer SET absence_id = ? WHERE absence_id = ?", (number, old))
    if notes:  # an `EntryError` if they are too long together: then the old ones stay
        conn.execute("UPDATE absence SET note = ? WHERE id = ?", (memory._text("; ".join(notes), 500), number))


def _can_give(conn: sqlite3.Connection, member_id: int, one: Give) -> bool:
    """A private step is never offered, whatever the list says, nor one to somebody who is away on its day."""
    found = memory.find_step(conn, member_id, one.step_id)
    if found is None or one.to == member_id or not memory.is_active_member(conn, one.to):
        return False
    head, plan, step = found
    if head.private or (head.status, step.status, step.owner, step.member_id) != (
        "active",
        "open",
        "member",
        member_id,
    ):
        return False
    if any(away.member_id == one.to for away in absences(conn, member_id, step.due_on, step.due_on)):
        return False
    return (step.due_on, step.due_fixed, memory.last_day(plan)) == (one.due_on, one.due_fixed, one.target_on)


def _changed_care(conn: sqlite3.Connection, care: Care) -> set[tuple[str | None, date]]:
    """The institutions and days that are not any more what they were when moss asked. The map shows one answer for all
    closures of an institution, so one changed closure counts for all. None: one is gone, and so nobody knows whose."""
    names = dict(conn.execute("SELECT id, name FROM closure").fetchall())
    covers = {
        (closure, date.fromisoformat(day)): (number, who)
        for number, closure, day, who in conn.execute("SELECT id, closure_id, day, who FROM cover")
    }
    asked = {(one.closure_id, one.day): one.cover_id for one in care.days}
    wanted = {(names.get(one.closure_id), one.day): one.who for one in care.days}
    for closing in care.closings:
        for section in closing.sections:
            for n in range((section.last_on - section.first_on).days + 1) if section.who is not None else ():
                wanted[closing.name, section.first_on + timedelta(days=n)] = section.who
    changed = {
        (names.get(closure), day)
        for (closure, day), number in asked.items()
        if closure not in names or covers.get((closure, day), (None, None))[0] != number
    }
    for (closure, day), (_, who) in covers.items():  # somebody in a closure that the question did not know
        key = (names[closure], day)
        if (closure, day) not in asked and key in wanted and who != wanted[key]:
            changed.add(key)
    return changed


def _take_care(conn: sqlite3.Connection, care: Care) -> Done:
    """A day that was changed meanwhile stays as it is, and a new closure names nobody on it."""
    numbers, days = [], []
    changed = _changed_care(conn, care)  # before anything is written
    left = {(day, name) for name, day in changed}
    names = dict(conn.execute("SELECT id, name FROM closure").fetchall())
    for one in care.days:
        is_left = not changed.isdisjoint(((names.get(one.closure_id), one.day), (None, one.day)))
        if not is_left and _cover(conn, one):
            days.append(one.day)
        else:
            left.add((one.day, names.get(one.closure_id)))
    for closing in care.closings:
        for section in closing.sections:
            number = memory._next_number(conn)
            conn.execute(
                "INSERT INTO closure VALUES (?, ?, ?, ?)",
                (number, closing.name, _iso(section.first_on), _iso(section.last_on)),
            )
            numbers.append(number)
            for n in range((section.last_on - section.first_on).days + 1):
                day = section.first_on + timedelta(days=n)
                if day.isoweekday() < FREE_FROM:
                    days.append(day)
                    if section.who is not None and all(day != one for one, _ in left):
                        _add_cover(conn, number, day, section.who)
    has_several = len({names.get(one.closure_id) for one in care.days}) > 1
    named = {(day, name if has_several else None) for day, name in left}
    in_order = sorted(named, key=lambda one: (one[0], one[1] or ""))
    untouched = tuple(day if name is None else (day, name) for day, name in in_order)
    return Done("care", tuple(numbers), days=tuple(sorted(set(days))), left=untouched)


def _add_cover(conn: sqlite3.Connection, closure: int, day: date, who: str) -> None:
    conn.execute("INSERT INTO cover (closure_id, day, who) VALUES (?, ?, ?)", (closure, _iso(day), who))


def _cover(conn: sqlite3.Connection, one: Covering) -> bool:
    """Who is there on this day of a closure, unless somebody has changed it or the closure is gone."""
    day = _iso(one.day)
    closed = conn.execute(
        "SELECT 1 FROM closure WHERE id = ? AND ? BETWEEN first_on AND last_on", (one.closure_id, day)
    )
    if closed.fetchone() is None:
        return False
    row = conn.execute("SELECT id FROM cover WHERE closure_id = ? AND day = ?", (one.closure_id, day)).fetchone()
    if (None if row is None else row[0]) != one.cover_id:
        return False
    if row is not None:
        conn.execute("DELETE FROM cover WHERE id = ?", row)
        _mark_scrub(conn)
    if one.who is not None:
        _add_cover(conn, one.closure_id, one.day, one.who)
    return True


def _let_go(conn: sqlite3.Connection, member_id: int, gone: Gone, now: int) -> Done:
    """A thought, an absence with its note and its offers, or a closure with everybody who was there."""
    ended: tuple[tuple[int, int], ...] = ()
    if gone.what == "thought":
        row = conn.execute(
            "DELETE FROM thought WHERE id = :n AND (shared = 1 OR member_id = :member) "
            "AND (:state IS NULL OR (state = :state AND month IS :month)) RETURNING text",
            {"n": gone.number, "member": member_id, "state": gone.state, "month": _iso(gone.month)},
        ).fetchall()
        if row:
            memory.clear_marker(conn, f"reported-{gone.number}")
    elif gone.what == "closure":
        row = conn.execute("DELETE FROM closure WHERE id = ? RETURNING name", (gone.number,)).fetchall()
    else:
        running = offers(conn, member_id, _today(now)).values()
        ended = tuple((one.step_id, one.to) for one in running if one.absence == gone.number)
        row = conn.execute("DELETE FROM absence WHERE id = ? RETURNING NULL", (gone.number,)).fetchall()
    if not row:
        return Done("forget", left=(gone.number,))
    _mark_scrub(conn)
    return Done("forget", (gone.number,), ended=ended, label=row[0][0])


# ---- several things to choose from -------------------------------------------------------------------------------


def carry_out_options(conn: sqlite3.Connection, member_id: int, options: Sequence[Option], now: int) -> list[Chosen]:
    """Each one is looked at again: what was done or changed meanwhile stays and is named. Only `confirm.choose` calls
    this, inside its transaction. The caller calls `memory.scrub` afterwards."""
    with memory._transaction(conn):
        return [_carry_out_option(conn, member_id, one, now) for one in options]


def _carry_out_option(conn: sqlite3.Connection, member_id: int, one: Option, now: int) -> Chosen:
    if one.reminder_id is not None:
        return _reminder_option(conn, member_id, one, one.reminder_id, now)
    if one.step_id is not None:
        return _step_option(conn, member_id, one, one.step_id, now)
    assert one.entry_id is not None  # noqa: S101 - `memory.put_question` stores only one of the three
    entry = memory.entry(conn, member_id, one.entry_id)
    if entry is None or entry.status != "active":
        return Chosen(one, "changed")
    text = memory.label(entry.content)
    if one.action == "forget":
        is_done = memory.forget(conn, member_id, entry_id=one.entry_id)
    elif one.action == "stock":
        assert one.state is not None  # noqa: S101 - as above
        is_done = set_stock(conn, member_id, one.entry_id, one.state, now)
    else:
        assert one.due_on is not None  # noqa: S101 - as above
        if (done_on(conn, member_id).get(one.entry_id) or date.min) >= one.due_on:
            return Chosen(one, "already", text)
        is_done = set_done_on(conn, member_id, one.entry_id, one.due_on, now)
    return Chosen(one, "done" if is_done else "changed", text)


def _step_option(conn: sqlite3.Connection, member_id: int, one: Option, step_id: int, now: int) -> Chosen:
    found = memory.find_step(conn, member_id, step_id)
    if found is None:
        return Chosen(one, "changed")
    _, plan, step = found
    if step.status != "open":
        return Chosen(one, "already", step.text, plan.title, is_dropped=step.status == "dropped")
    if one.action == "wait":
        assert one.due_on is not None  # noqa: S101 - `memory.put_question` has looked
        is_done = set_wait(conn, member_id, step_id, one.due_on, None, now)
    elif one.action in ("take", "give"):
        who = member_id if one.action == "take" else other_parent(conn, member_id)
        if (step.owner, step.member_id) == ("member", who):
            return Chosen(one, "already", step.text, plan.title)
        given = (
            None
            if who is None
            else memory.change_step(conn, member_id, step_id, "assign", now, owner="member", assignee=who)
        )
        is_done = given is not None and given.outcome == "changed"
    else:
        action: Literal["done", "drop", "move"] = "done"
        if one.action != "done":
            action = "drop" if one.action == "drop" else "move"
        result = memory.change_step(conn, member_id, step_id, action, now, due_on=one.due_on)
        is_done = result.outcome in ("changed", "finished")
    return Chosen(one, "done" if is_done else "changed", step.text, plan.title)


def _reminder_option(conn: sqlite3.Connection, member_id: int, one: Option, number: int, now: int) -> Chosen:
    mine = next((r for r in memory.own_reminders(conn, member_id) if r.id == number), None)
    if mine is None:
        return Chosen(one, "changed")
    if one.action == "forget":
        return Chosen(one, "done" if memory.forget(conn, member_id, reminder_id=number) else "changed", mine.text)
    if conn.execute("SELECT 1 FROM receipt WHERE reminder_id = ?", (number,)).fetchone() is not None:
        return Chosen(one, "already", mine.text)
    until = mine.due_at
    if one.due_on is not None:
        at = one.at or datetime.fromtimestamp(mine.due_at, TZ).time()
        until = int(datetime.combine(one.due_on, at, TZ).timestamp())
    if one.action == "move":
        moved = receipt.settle(conn, member_id, "later", now, until, only=number)
        return Chosen(one, "done" if moved.outcome == "later" else "changed", mine.text, due_at=until)
    if one.action == "give" and not remind_other(conn, member_id, mine.text, until, now, private=mine.private):
        return Chosen(one, "changed", mine.text)
    settled = receipt.settle(conn, member_id, "done", now, only=number)
    return Chosen(one, "done" if settled.outcome == "done" else "changed", mine.text, due_at=until)


def lead(conn: sqlite3.Connection) -> int:
    """How moss shall lay new steps: 1 earlier, -1 later, 0 as Claude says. A step has one day for both, so it counts
    only if both parents say the same, or only one has said anything."""
    said = {
        row[0]
        for row in conn.execute(
            "SELECT lead FROM settling JOIN member ON member.id = member_id WHERE active = 1 AND lead IS NOT NULL"
        )
    }
    return said.pop() if len(said) == 1 else 0


def most_new(conn: sqlite3.Connection, member_id: int) -> int | None:
    """How many new proposals this parent wants to read in full. None: they have not said it."""
    row = conn.execute("SELECT most_new FROM settling WHERE member_id = ?", (member_id,)).fetchone()
    return None if row is None else row[0]


def other_parent(conn: sqlite3.Connection, member_id: int) -> int | None:
    """The one other active parent, None if there is none or more than one."""
    rows = conn.execute("SELECT id FROM member WHERE active = 1 AND id <> ?", (member_id,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def remind_other(
    conn: sqlite3.Connection, member_id: int, text: str, due_at: int, now: int, *, private: bool = False
) -> bool:
    """A reminder of this parent for the other one, who reads whom it is from. False if there is nobody, or the time is
    over. `ReminderError` for a text that cannot be stored."""
    who = other_parent(conn, member_id)
    if who is None or due_at <= now:
        return False
    with memory._transaction(conn):
        at = datetime.fromtimestamp(due_at, TZ)
        copy = scheduler.add_reminder(conn, who, text, at, member_id, private=private)
        memory.note_undo(conn, member_id, Undo("remind", copy_id=copy), now)
    return True


# ---- stocks and rhythms ------------------------------------------------------------------------------------------


def stock_states(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, tuple[StockState, date]]:
    """Stock -> what a parent said of it last, and when: 1 ordered, 2 there again, 3 used up. Only what is visible."""
    states: tuple[StockState, ...] = (1, 2, 3)
    found = {n: value.split("-", 1) for n, value in _entry_marks(conn, viewer, "stock").items()}
    return {n: (states[int(state) - 1], date.fromisoformat(day)) for n, (state, day) in found.items()}


def done_on(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, date]:
    """Rhythm -> its last day that is done. Only what is visible."""
    return {n: date.fromisoformat(day) for n, day in _entry_marks(conn, viewer, "did").items()}


def _entry_marks(conn: sqlite3.Connection, viewer: Viewer, kind: Literal["stock", "did"]) -> dict[int, str]:
    """A mark that cannot be read is as none: it must not keep moss from every other answer."""
    rows = conn.execute(
        "SELECT e.id, m.value FROM app_meta m JOIN entry e ON m.key = ? || '-' || e.id "
        "WHERE e.status = 'active' AND (e.private = 0 OR e.created_by = ?)",
        (kind, viewer),
    )
    form = re.compile(r"[123]-\d{4}-\d\d-\d\d" if kind == "stock" else r"\d{4}-\d\d-\d\d")
    return {n: value for n, value in rows if form.fullmatch(str(value)) and _is_day(str(value)[-10:])}


def _is_day(text: str) -> bool:
    try:
        return bool(date.fromisoformat(text))
    except ValueError:
        return False


def set_stock(conn: sqlite3.Connection, actor: int, entry_id: int, state: int, now: int) -> bool:
    """False if this person has no such stock."""
    return state in (1, 2, 3) and _set_entry_mark(conn, actor, entry_id, "stock", f"{state}-{_iso(_today(now))}", now)


def set_done_on(conn: sqlite3.Connection, actor: int, entry_id: int, day: date, now: int) -> bool:
    """This day of the rhythm is done, and what was before it. False if this person has no such rhythm."""
    return _set_entry_mark(conn, actor, entry_id, "did", day.isoformat(), now)


def _set_entry_mark(
    conn: sqlite3.Connection, actor: int, entry_id: int, kind: Literal["stock", "did"], value: str, now: int
) -> bool:
    with memory._transaction(conn):
        found = memory.entry(conn, actor, entry_id)
        if found is None or (found.status, found.kind) != ("active", "stock" if kind == "stock" else "rhythm"):
            return False
        old = _entry_marks(conn, actor, kind).get(entry_id)
        memory.set_marker(conn, f"{kind}-{entry_id}", value)
        conn.execute("UPDATE undo SET is_changed = 1 WHERE entry_id = ? AND member_id <> ?", (entry_id, actor))
        memory.note_undo(conn, actor, Undo(kind, entry_id=entry_id, old_value=old), now)
    return True


# ---- what a parent said of an appointment ------------------------------------------------------------------------


def said_dates(conn: sqlite3.Connection, viewer: Viewer) -> tuple[SaidDate, ...]:
    """Only of calendars that this person sees."""
    rows = conn.execute(
        "SELECT d.id, d.calendar_id, d.title, d.old_on, d.state, d.new_on, d.new_at, d.member_id FROM said_date d "
        "JOIN calendar c ON c.id = d.calendar_id WHERE c.member_id IS NULL OR c.member_id = ? ORDER BY d.old_on, d.id",
        (viewer,),
    )
    return tuple(
        SaidDate(n, calendar, title, date.fromisoformat(old), state, _day(new), _time(at), who)
        for n, calendar, title, old, state, new, at, who in rows
    )


def _time(value: str | None) -> time | None:
    return None if value is None else time.fromisoformat(value)


def say_date(
    conn: sqlite3.Connection,
    actor: int,
    title: str,
    old_on: date,
    now: int,
    *,
    new_on: date | None = None,
    new_at: time | None = None,
) -> bool:
    """The appointment is off, or moved to `new_on`: in every calendar with it that this person sees. What was said
    before is replaced. False if there is no such appointment."""
    with memory._transaction(conn):
        calendars = conn.execute(
            "SELECT DISTINCT c.id FROM appointment a JOIN calendar c ON c.id = a.calendar_id "
            "WHERE a.day = ? AND a.title = ? AND (c.member_id IS NULL OR c.member_id = ?) ORDER BY c.id",
            (_iso(old_on), title, actor),
        ).fetchall()
        before = {(one.calendar_id, one.title, one.old_on): one for one in said_dates(conn, actor)}
        for (calendar,) in calendars:
            new = ("off" if new_on is None else "moved", _iso(new_on), memory._clock(new_at), actor)
            [(number,)] = conn.execute(
                "INSERT INTO said_date (calendar_id, title, old_on, state, new_on, new_at, member_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (calendar_id, title, old_on) DO UPDATE SET "
                "state = excluded.state, new_on = excluded.new_on, new_at = excluded.new_at, "
                "member_id = excluded.member_id RETURNING id",
                (calendar, title, _iso(old_on), *new),
            ).fetchall()
            old = before.get((calendar, title, old_on))
            conn.execute("UPDATE undo SET is_changed = 1 WHERE said_id = ? AND member_id <> ?", (number, actor))
            memory.note_undo(conn, actor, _said_before(number, old), now)
    return bool(calendars)


def _said_before(number: int, old: SaidDate | None) -> Undo:
    """`old_value`: "0" for off, "1" for moved, "1-16-30" with a time."""
    if old is None:
        return Undo("said", said_id=number)
    clock = "" if old.new_at is None else old.new_at.strftime("-%H-%M")
    value = "0" if old.new_on is None else "1" + clock
    return Undo("said", said_id=number, old_on=old.new_on, old_value=value, old_member=old.member_id)


def forget_said(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    """What was said of this appointment goes. False if this person does not see it."""
    with memory._transaction(conn):
        if number not in {one.number for one in said_dates(conn, actor)}:
            return False
        conn.execute("DELETE FROM said_date WHERE id = ?", (number,))
        memory.end_undo(conn, actor)
        _mark_scrub(conn)
    _scrub(conn)
    return True


# ---- who goes to an appointment ----------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class SaidGoes(Goes):
    """`by`: who has said it. `for_member`: has still to read it."""

    number: int = 0
    by: int = 0
    for_member: int | None = None


def goes(conn: sqlite3.Connection, member_id: int) -> tuple[SaidGoes, ...]:
    """Only beside appointments that both parents read, and only for one of them: never for a request to Claude."""
    if not memory.is_active_member(conn, member_id):
        return ()
    rows = conn.execute(
        "SELECT title, day, agreed_on, how, who, member_id, stays, id, by_member, for_member FROM who_goes "
        "ORDER BY day, id"
    ).fetchall()
    there = store.goes_dates(conn) if rows else set()
    return tuple(
        SaidGoes(title, date.fromisoformat(day), date.fromisoformat(on), *rest)
        for title, day, on, *rest in rows
        if (day, title) in there
    )


def goes_there(conn: sqlite3.Connection, member_id: int, title: str, day: date) -> Goes | None:
    """Only what was said, not by whom. None: nobody is entered."""
    one = next((one for one in goes(conn, member_id) if (one.title, one.day) == (title, day)), None)
    if one is None or one.who == "nobody":
        return None
    return Goes(one.title, one.day, one.agreed_on, one.how, one.who, one.member_id, one.stays)


def set_goes(conn: sqlite3.Connection, actor: int, what: Goes, now: int) -> bool:
    """In place of what was said before. The other parent has to read it once if it says something about them, or if
    they have read something that holds no more. False if both do not read such an appointment."""
    day, other = _iso(what.day) or "", other_parent(conn, actor)
    with memory._transaction(conn):
        if (day, what.title) not in store.goes_dates(conn):
            return False
        old = next((one for one in goes(conn, actor) if (one.title, one.day) == (what.title, what.day)), None)
        # what they have never read needs no correction
        has_read = old is not None and old.for_member != other and (what.who == "nobody" or _speaks_of(old, other))
        reader = other if has_read or _speaks_of(what, other) else None
        new = (_iso(what.agreed_on), what.how, what.who, what.member_id, what.stays, actor, reader)
        [(number,)] = conn.execute(
            "INSERT INTO who_goes (title, day, agreed_on, how, who, member_id, stays, by_member, for_member) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (title, day) DO UPDATE SET "
            "agreed_on = excluded.agreed_on, how = excluded.how, who = excluded.who, member_id = excluded.member_id, "
            "stays = excluded.stays, by_member = excluded.by_member, for_member = excluded.for_member RETURNING id",
            (what.title, day, *new),
        ).fetchall()
        conn.execute("UPDATE undo SET is_changed = 1 WHERE goes_id = ? AND member_id <> ?", (number, actor))
        memory.note_undo(conn, actor, _goes_before(number, old, reader), now)
    return True


def _speaks_of(what: Goes, member_id: int | None) -> bool:
    return what.who == "both" or what.member_id == member_id or bool(what.stays)


_HOW: Final = ("go", "bring", "do")
_WHO: Final = ("one", "both", "nobody")


def _goes_before(number: int, old: SaidGoes | None, reader: int | None) -> Undo:
    """`old_value`: how, who, the one who goes, stays, by whom, and who had to read it; 0 for nobody."""
    if old is None:
        return Undo("goes", goes_id=number, reported_to=reader)
    row = (_HOW.index(old.how), _WHO.index(old.who), old.member_id or 0, old.stays, old.by, old.for_member or 0)
    return Undo("goes", goes_id=number, old_on=old.agreed_on, old_value="-".join(map(str, row)), reported_to=reader)


def goes_told(conn: sqlite3.Connection, member_id: int, numbers: Iterable[int]) -> None:
    """These stood in the briefing of this parent. What says only that nothing holds any more goes then."""
    with memory._transaction(conn):
        for number in numbers:
            conn.execute("UPDATE who_goes SET for_member = NULL WHERE id = ? AND for_member = ?", (number, member_id))
        if conn.execute("DELETE FROM who_goes WHERE who = 'nobody' AND for_member IS NULL").rowcount:
            _mark_scrub(conn)
    _scrub(conn)


def _goes_back(conn: sqlite3.Connection, was: Undo, number: int) -> TakenBack:
    [(title, reader, by)] = conn.execute(
        "SELECT title, for_member, by_member FROM who_goes WHERE id = ?", (number,)
    ).fetchall()
    if was.is_changed:
        return TakenBack(was, "changed", title)
    has_read = was.reported_to is not None and reader is None  # so they have to read this too
    if was.old_value is None and not has_read:
        conn.execute("DELETE FROM who_goes WHERE id = ?", (number,))
        _mark_scrub(conn)
    elif was.old_value is None:
        conn.execute(
            "UPDATE who_goes SET who = 'nobody', member_id = NULL, stays = 0, for_member = ? WHERE id = ?",
            (was.reported_to, number),
        )
    else:
        how, who, member, stays, old_by, to_read = map(int, was.old_value.split("-"))
        by_other = has_read and old_by == was.reported_to
        reader = was.reported_to if has_read else to_read or None
        conn.execute(
            "UPDATE who_goes SET agreed_on = ?, how = ?, who = ?, member_id = ?, stays = ?, by_member = ?, "
            "for_member = ? WHERE id = ?",
            (_iso(was.old_on), _HOW[how], _WHO[who], member or None, stays, by if by_other else old_by, reader, number),
        )
    return TakenBack(was, "back", title)


# ---- what one parent has told moss for the other -----------------------------------------------------------------


def report(conn: sqlite3.Connection, actor: int, step_id: int, what: Reported, now: int) -> bool:
    """The other parent reads it in the next briefing, and then it is deleted. A newer report of the step takes the
    place of the one before, but "moved" none that says whose it is. False for a private step, or if there is no other
    parent. Call it after the change, in the same message: taking that back takes this back too."""
    who = other_parent(conn, actor)
    with memory._transaction(conn):
        found = memory.find_step(conn, actor, step_id)
        if who is None or found is None or found[0].private:
            return False
        waiting = {one.step_id for one in reports(conn, who) if one.what == "assigned"}
        if what == "moved" and step_id in waiting:
            return True
        conn.execute("INSERT OR REPLACE INTO report VALUES (?, ?, ?, ?, ?)", (who, step_id, actor, what, now))
        conn.execute("UPDATE undo SET reported_to = ? WHERE member_id = ? AND step_id = ?", (who, actor, step_id))
    return True


def reports(conn: sqlite3.Connection, member_id: int) -> tuple[Report, ...]:
    """What this parent has not read yet, the oldest first."""
    rows = conn.execute(
        "SELECT r.step_id, r.by_member, r.what FROM report r JOIN step s ON s.id = r.step_id "
        "JOIN entry e ON e.id = s.entry_id WHERE r.for_member = ? AND e.private = 0 ORDER BY r.at, r.step_id",
        (member_id,),
    )
    return tuple(Report(*row) for row in rows)


def reports_told(conn: sqlite3.Connection, member_id: int, steps: Iterable[int]) -> None:
    """These stood in the briefing of this parent."""
    with memory._transaction(conn):
        for step in steps:
            conn.execute("DELETE FROM report WHERE for_member = ? AND step_id = ?", (member_id, step))


# ---- taking back -------------------------------------------------------------------------------------------------


def changed_at(conn: sqlite3.Connection, member_id: int, now: int) -> int | None:
    """When this parent has changed what `take_back` would take back. None: nothing."""
    return max((one.at for one in memory.undos(conn, member_id, now)), default=None)


def take_back(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[TakenBack, ...]:
    """Everything that the last message of this parent has changed, in the order in which it was changed. Only once, and
    nothing that somebody has changed since. Not inside a transaction of the caller."""
    with memory._transaction(conn):
        was = memory.undos(conn, member_id, now)
        first = {one.step_id: one for one in was}  # a step moved and handed over has one report: it goes back once
        was = [
            one if one.step_id is None or first[one.step_id] is one else replace(one, reported_to=None) for one in was
        ]
        found = [_take_back(conn, member_id, one, now) for one in was]
        conn.execute("DELETE FROM undo WHERE member_id = ?", (member_id,))
    _scrub(conn)
    return tuple(reversed(found))


def _take_back(conn: sqlite3.Connection, member_id: int, was: Undo, now: int) -> TakenBack:
    if was.step_id is not None:
        return _step_back(conn, member_id, was, was.step_id, now)
    if was.reminder_id is not None:
        return _receipt_back(conn, was, was.reminder_id)
    if was.said_id is not None:
        return _said_back(conn, was, was.said_id)
    if was.goes_id is not None:
        return _goes_back(conn, was, was.goes_id)
    if was.entry_id is not None:
        entry = memory.entry(conn, member_id, was.entry_id)
        text = None if entry is None else memory.label(entry.content)
        if text is None or was.is_changed:
            return TakenBack(was, "changed", text)
        key = f"{'stock' if was.action == 'stock' else 'did'}-{was.entry_id}"
        if was.old_value is None:
            memory.clear_marker(conn, key)
        else:
            memory.set_marker(conn, key, was.old_value)
        return TakenBack(was, "back", text)
    if was.copy_id is not None and _is_unsent(conn, was.copy_id):
        memory._delete_reminder(conn, was.copy_id)
    return TakenBack(was, "maybe")


def _is_unsent(conn: sqlite3.Connection, number: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM reminder WHERE id = ? AND claimed_at IS NULL AND done_at IS NULL", (number,)
    ).fetchone()
    return row is not None


def _step_back(conn: sqlite3.Connection, member_id: int, was: Undo, step_id: int, now: int) -> TakenBack:
    found = memory.find_step(conn, member_id, step_id)
    if found is None:
        return TakenBack(was, "changed")
    head, _, step = found
    is_closing = was.action in ("done", "drop")
    fits = {"done": "done", "drop": "dropped"}.get(was.action, "open")
    if was.is_changed or step.status != fits or head.status not in (("active", "done") if is_closing else ("active",)):
        return TakenBack(was, "changed", step.text)
    if is_closing:
        memory._open_again(conn, head, step_id, was.event_id)
    elif was.action == "wait":
        _wait_back(conn, was, step_id)
    else:
        conn.execute("DELETE FROM step_offer WHERE step_id = ?", (step_id,))
        conn.execute(
            "UPDATE step SET due_on = ?, due_fixed = ?, owner = ?, member_id = ? WHERE id = ?",
            (_iso(was.old_on), was.old_fixed, was.old_owner, was.old_member, step_id),
        )
        if was.action == "move":
            conn.execute("DELETE FROM step_event WHERE id = ?", (was.event_id,))
            if was.old_until is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO step_wait VALUES (?, ?, NULL, NULL)", (step_id, _iso(was.old_until))
                )
    memory._note_changed(conn, member_id, step_id)
    if was.reported_to is not None:
        unread = conn.execute(
            "DELETE FROM report WHERE for_member = ? AND step_id = ? AND by_member = ?",
            (was.reported_to, step_id, member_id),
        ).rowcount
        if not unread:  # the other parent has read it, so they must read this too
            conn.execute(
                "INSERT OR REPLACE INTO report VALUES (?, ?, ?, ?, ?)",
                (was.reported_to, step_id, member_id, "moved" if was.action == "move" else "reopened", now),
            )
    waits_again = not is_closing and was.old_until is not None
    return TakenBack(
        was,
        "back",
        step.text,
        had_wait=is_closing and was.old_until is not None,
        lost_reason=waits_again and was.old_value is not None,
    )


def _wait_back(conn: sqlite3.Connection, was: Undo, step_id: int) -> None:
    if was.old_until is None:
        conn.execute("DELETE FROM step_wait WHERE step_id = ?", (step_id,))
        _mark_scrub(conn)
        return
    conn.execute("UPDATE step_wait SET until = ?, asked_on = NULL WHERE step_id = ?", (_iso(was.old_until), step_id))
    if was.old_value is not None:  # the reason is that of the wait that is taken back
        conn.execute("UPDATE step_wait SET reason = NULL WHERE step_id = ?", (step_id,))
        _mark_scrub(conn)


def _receipt_back(conn: sqlite3.Connection, was: Undo, number: int) -> TakenBack:
    [(text, outcome, sent)] = conn.execute(
        "SELECT text, outcome, done_at FROM reminder WHERE id = ?", (number,)
    ).fetchall()
    if was.action == "later" and was.copy_id is not None:
        if not _is_unsent(conn, was.copy_id):
            return TakenBack(was, "gone", text)
        memory._delete_reminder(conn, was.copy_id)
    conn.execute("DELETE FROM receipt WHERE reminder_id = ?", (number,))
    if outcome == "sent":  # as if moss had asked about it already, or it would do so at once
        conn.execute("INSERT OR IGNORE INTO nudge (reminder_id, at) VALUES (?, ?)", (number, sent))
    return TakenBack(was, "back", text)


def _said_back(conn: sqlite3.Connection, was: Undo, number: int) -> TakenBack:
    [(title,)] = conn.execute("SELECT title FROM said_date WHERE id = ?", (number,)).fetchall()
    if was.is_changed:
        return TakenBack(was, "changed", title)
    if was.old_value is None:
        conn.execute("DELETE FROM said_date WHERE id = ?", (number,))
        _mark_scrub(conn)
    else:
        state, _, clock = was.old_value.partition("-")
        conn.execute(
            "UPDATE said_date SET state = ?, new_on = ?, new_at = ?, member_id = ? WHERE id = ?",
            ("moved" if state == "1" else "off", _iso(was.old_on), clock.replace("-", ":") or None)
            + (was.old_member, number),
        )
    return TakenBack(was, "back", title)


def reopen(conn: sqlite3.Connection, actor: int, step_id: int, now: int) -> memory.StepResult:
    """A step that was done or dropped is open after all, whoever has done it. "refused" if it is open, or if the day of
    the plan is over."""
    with memory._transaction(conn):
        found = memory.find_step(conn, actor, step_id)
        if found is None:
            return memory.StepResult("unknown")
        head, plan, step = found
        is_over = memory.last_day(plan) < _today(now)
        if step.status == "open" or head.status not in ("active", "done") or is_over:
            return memory.StepResult("refused", step.text, plan.title)
        memory._open_again(conn, head, step_id, None)
        memory._note_changed(conn, actor, step_id)
        memory.end_undo(conn, actor)
        return memory.StepResult("changed", step.text, plan.title)


def what_was_missing(conn: sqlite3.Connection, member_id: int) -> list[str]:
    """As long as it is kept, the newest answer first. Only for its writer."""
    rows = conn.execute(
        "SELECT answer FROM settling_question WHERE member_id = ? AND topic = 'missing' AND answer IS NOT NULL "
        "ORDER BY sunday",
        (member_id,),
    )
    return [answer for (answer,) in rows]
