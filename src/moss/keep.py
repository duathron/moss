"""What moss keeps beside the entries of `memory` (parts W6-0 and W7-0): what became of a step, what it waits for, the
answers of the parents, moved dates, thoughts, journeys, closing times and offered rules, and what a yes to several
things at once does.

- Everything takes the person who asks. A number that is private to the other parent is like one that does not exist.
- Only `confirm.answer` calls `carry_out`, inside its transaction. It looks at every target again: what is not as it was
  when moss asked stays as it is and is named by its number.
- Whatever deletes a text marks the file for `memory.scrub` in the same transaction.
- `memory` never imports this file. No value here shows its content in `repr`, and nothing here logs.
"""

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Final, Literal

from moss import family, memory, privacy, store
from moss.memory import (
    Care,
    Covering,
    EntryError,
    Fact,
    Gathered,
    GatheredKind,
    Give,
    Gone,
    Journey,
    PutOff,
    Viewer,
)
from moss.scheduler import TZ
from moss.store import _mark_scrub

FREE_FROM: Final = 6  # `isoweekday` of the first day of the weekend: a closed Saturday is no gap


@dataclass(frozen=True, repr=False)
class Thought:
    """`is_own`: this reader wrote it. `month`: its first day, moss is silent until then. `told`: in how many weekly
    briefings this reader has had it. `word`: it is told when the next date with this word comes, and each time if
    `is_always`."""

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


@dataclass(frozen=True, repr=False)
class Absence:
    """`is_told`: the other parent has had all of it in a briefing, with the note as it is now."""

    number: int
    member_id: int
    first_on: date
    last_on: date
    note: str | None
    is_told: bool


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
    """`question` is None if nobody knows which one it belongs to."""

    question: str | None
    text: str
    day: date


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
        "(SELECT count(*) FROM thought_told WHERE thought_id = thought.id AND member_id = :viewer), word, always "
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
        )
        for n, text, own, shared, day, month, origin, state, told, word, always in rows
    )


def _sees_thought(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    row = conn.execute("SELECT 1 FROM thought WHERE id = ? AND (shared = 1 OR member_id = ?)", (number, actor))
    return row.fetchone() is not None


def share_thought(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    """From now on both parents read it. False for one that is not a private thought of this person."""
    done = conn.execute("UPDATE thought SET shared = 1 WHERE id = ? AND member_id = ? AND shared = 0", (number, actor))
    return done.rowcount == 1


def keep_thought(conn: sqlite3.Connection, actor: int, number: int, month: date | None = None) -> bool:
    """It is told again as if it were new, from this month on, for everybody who reads it. None: from now on."""
    with memory._transaction(conn):
        if not _sees_thought(conn, actor, number):
            return False
        conn.execute("UPDATE thought SET state = 'kept', month = ? WHERE id = ?", (_iso(month), number))
        conn.execute("DELETE FROM thought_told WHERE thought_id = ?", (number,))
    return True


def thought_became_plan(conn: sqlite3.Connection, actor: int, number: int) -> bool:
    """Its text stands in a proposal now, so the thought goes."""
    with memory._transaction(conn):
        if not _sees_thought(conn, actor, number):
            return False
        conn.execute("DELETE FROM thought WHERE id = ?", (number,))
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
            is_far,
            _iso(_today(now)),
            _iso(month),
            "far" if is_far else "parent",
            "offered" if is_far else "kept",
            None if word is None else memory._text(word, 60),
            is_always,
        ),
    )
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


# ---- journeys ----------------------------------------------------------------------------------------------------


def absences(conn: sqlite3.Connection, viewer: Viewer, first: date, last: date) -> tuple[Absence, ...]:
    """Everybody who is away on one of these days, the earliest first. Both parents read all of them."""
    rows = conn.execute(
        "SELECT id, member_id, first_on, last_on, note, told_on IS NOT NULL FROM absence "
        "WHERE first_on <= ? AND last_on >= ? ORDER BY first_on, id",
        (_iso(last), _iso(first)),
    )
    return tuple(
        Absence(n, who, date.fromisoformat(begins), date.fromisoformat(ends), note, bool(is_told))
        for n, who, begins, ends, note, is_told in rows
    )


def set_absence_note(conn: sqlite3.Connection, actor: int, number: int, note: str) -> bool:
    """Only for the one who travels. It takes the place of an earlier one, and the other parent gets all of it anew."""
    with memory._transaction(conn):
        row = conn.execute("SELECT note FROM absence WHERE id = ? AND member_id = ?", (number, actor)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE absence SET note = ?, told_on = NULL WHERE id = ?", (memory._text(note, 500), number))
        if row[0] is not None:
            _mark_scrub(conn)
    if row[0] is not None:
        _scrub(conn)
    return True


def absence_told(conn: sqlite3.Connection, member_id: int, numbers: Iterable[int], day: date) -> None:
    """All of it stood in the briefing of this parent, who is not the one who travels."""
    with memory._transaction(conn):
        for number in numbers:
            conn.execute(
                "UPDATE absence SET told_on = ? WHERE id = ? AND member_id <> ?", (_iso(day), number, member_id)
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
        old = conn.execute("SELECT reason FROM step_wait WHERE step_id = ?", (step_id,)).fetchone()
        kept = None if old is None else old[0]
        new = kept if reason is None else memory._text(reason, 60)
        conn.execute("INSERT OR REPLACE INTO step_wait VALUES (?, ?, ?, NULL)", (step_id, _iso(until), new))
        if kept is not None and kept != new:
            _mark_scrub(conn)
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
    return True


def wait_asked(conn: sqlite3.Connection, member_id: int, steps: Iterable[int], day: date) -> None:
    """The question about these steps stood in the briefing of this parent."""
    with memory._transaction(conn):
        for step in waits(conn, member_id).keys() & set(steps):
            conn.execute("UPDATE step_wait SET asked_on = ? WHERE step_id = ?", (_iso(day), step))


# ---- what the parents have answered ------------------------------------------------------------------------------


def answers(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, tuple[Answer, ...]]:
    """Plan -> its answers, the oldest first. Only plans this person may see."""
    rows = conn.execute(
        "SELECT a.entry_id, a.question, a.answer, a.day FROM plan_answer a JOIN entry e ON e.id = a.entry_id "
        "WHERE e.private = 0 OR e.created_by = ? ORDER BY a.id",
        (viewer,),
    )
    found: dict[int, tuple[Answer, ...]] = {}
    for plan, question, text, day in rows:
        found[plan] = (*found.get(plan, ()), Answer(question, text, date.fromisoformat(day)))
    return found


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
        health = privacy.is_health(text, practices)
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
        if gathered.kind == "thoughts":
            numbers = tuple(_add_thought(conn, text, member_id, now) for text in content)
            return Done("thoughts", numbers, content)
        if gathered.kind == "later":
            moved, ended, left = _put_off(conn, member_id, content, now)
            return Done("later", moved=moved, ended=ended, left=left)
        if gathered.kind == "away":
            return _go_away(conn, member_id, content, now)
        if gathered.kind == "care":
            return _take_care(conn, content)
        return _let_go(conn, member_id, content, now)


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
    number = memory._next_number(conn)
    conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (?, ?, ?, ?)",
        (number, member_id, _iso(journey.first_on), _iso(journey.last_on)),
    )
    moved, ended, left = _put_off(conn, member_id, journey.moves, now)
    offered, not_offered = [], []
    for one in journey.offers:
        if not _can_give(conn, member_id, one):
            not_offered.append(one.step_id)
            continue
        conn.execute("INSERT OR REPLACE INTO step_offer VALUES (?, ?, ?)", (one.step_id, one.to, number))
        offered.append((one.step_id, one.to))
    return Done("away", (number,), moved=moved, offered=tuple(offered), ended=ended, left=(*left, *not_offered))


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
