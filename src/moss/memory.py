"""What moss remembers (part V3): plans, rhythms, stocks, family facts and words, each under one head, `Entry`.

- Nothing here becomes active by itself: `propose` and `propose_change` only ever add a proposal.
- A proposal is never edited. A change is a new proposal with a new number, so a number means exactly one content.
- `visible_to` alone decides who sees an entry. Everything that reads or writes by number takes the person, without a
  default, and treats a number the person may not see exactly like one that does not exist.
- No value of these types shows its content in `repr`, no error names it, and nothing here logs.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, time
from typing import Final, Literal

from moss import leakcheck, scheduler

SHARED: Final = "shared"  # the viewer of everything both parents read together: never sees a private entry
OPEN_AFTER_ASKING_SECONDS: Final = 7 * 86400  # how long a proposal can still be answered after the second question
MAX_STEPS: Final = 20
MAX_QUESTIONS: Final = 15

Viewer = int | Literal["shared"]
Kind = Literal["plan", "rhythm", "stock", "fact", "word"]
Status = Literal["proposed", "active", "done", "rejected"]
Owner = Literal["open", "both", "member"]


class EntryError(Exception):
    """Always raised `from None`; str(exc) is always `entry invalid`, never a content or a number."""

    def __init__(self) -> None:
        super().__init__("entry invalid")


@dataclass(frozen=True, repr=False)
class Step:
    """`id` and `status` are set by the store; a proposal carries only open steps."""

    text: str
    due_on: date
    due_fixed: bool
    owner: Owner
    member_id: int | None = None
    id: int | None = None
    status: Literal["open", "done", "dropped"] = "open"


@dataclass(frozen=True, repr=False)
class Plan:
    title: str
    kind: Literal["occasion", "mail", "season", "checkup"]
    occasion: str
    target_on: date
    end_on: date | None
    target_fixed: bool
    origin: Literal["person", "text", "outlook", "code"]
    steps: tuple[Step, ...]
    about: int | None = None
    questions: tuple[str, ...] = ()
    note: str | None = None


@dataclass(frozen=True, repr=False)
class Rhythm:
    text: str
    first_on: date
    every: int
    unit: Literal["week", "month"]
    lead_days: int
    at: time | None


@dataclass(frozen=True, repr=False)
class Stock:
    """`amount` and `per_day` are whole hundredths."""

    label: str
    amount: int
    counted_on: date
    per_day: int
    lead_days: int
    buffer_days: int


@dataclass(frozen=True, repr=False)
class Fact:
    """`name` of a circumstance is the whole sentence."""

    kind: Literal["person", "animal", "place", "institution", "practice", "circumstance"]
    name: str
    nicknames: tuple[str, ...] = ()
    role: Literal["child", "parent", "relative", "other"] | None = None
    born_on: date | None = None
    foot_length_mm: int | None = None
    foot_width_mm: int | None = None
    shoe_size: int | None = None
    measured_on: date | None = None


@dataclass(frozen=True, repr=False)
class Word:
    """Active means "an ordinary word", rejected means "a name, do not ask again"."""

    word: str
    source_entry: int | None = None
    source_reminder: int | None = None


Content = Plan | Rhythm | Stock | Fact | Word
_KINDS: Final[dict[type, Kind]] = {Plan: "plan", Rhythm: "rhythm", Stock: "stock", Fact: "fact", Word: "word"}


@dataclass(frozen=True, repr=False)
class Entry:
    id: int
    kind: Kind
    status: Status
    created_by: int | None
    private: bool
    health: bool
    created_at: int
    asked_again_at: int | None
    decided_by: int | None
    decided_at: int | None
    finished_at: int | None
    replaces: int | None
    content: Content


@dataclass(frozen=True, repr=False)
class Name:
    kind: str
    name: str
    nicknames: tuple[str, ...]
    role: str | None
    born_on: date | None


@dataclass(frozen=True, repr=False)
class OwnReminder:
    id: int
    text: str
    due_at: int
    done: bool


# ---- rules -------------------------------------------------------------------------------------------------------


def visible_to(entry: Entry, viewer: Viewer) -> bool:
    """The one rule: a private entry is seen by its creator only."""
    return not entry.private or entry.created_by == viewer


def is_open(entry: Entry, now: int) -> bool:
    """Can the proposal still be answered? `expired` is computed, never stored."""
    if entry.status != "proposed":
        return False
    return entry.asked_again_at is None or now < entry.asked_again_at + OPEN_AFTER_ASKING_SECONDS


# ---- writing -----------------------------------------------------------------------------------------------------


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """One immediate transaction, or a part of the one the caller already holds. A refused value is an `EntryError`."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        yield
        if own:
            conn.execute("COMMIT")
    except BaseException as exc:
        if own:
            conn.execute("ROLLBACK")
        if isinstance(exc, sqlite3.IntegrityError | OverflowError):
            raise EntryError from None
        raise


def _text(value: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or not scheduler.text_ok(value):
        raise EntryError from None
    return value


def _lines(values: tuple[str, ...], limit: int) -> str | None:
    """One value per line; the limit counts the line ends."""
    joined = "\n".join(_text(v, limit) for v in values)
    if len(joined) > limit:
        raise EntryError from None
    return joined or None


def _day(value: date | None) -> str | None:
    if value is None:
        return None
    if type(value) is not date:  # a datetime is a date too, and would lose its time zone here
        raise EntryError from None
    return value.isoformat()


def _clock(value: time | None) -> str | None:
    if value is None:
        return None
    if type(value) is not time or value != time(value.hour, value.minute):
        raise EntryError from None
    return f"{value:%H:%M}"


def _may_own(conn: sqlite3.Connection, owner: Owner, member_id: int | None, private: bool, creator: int | None) -> bool:
    """May the step go to this owner? Never to the other parent (or both) while the plan is private."""
    if owner != "member":
        return member_id is None and not (private and owner == "both")
    if private and member_id != creator:
        return False
    return conn.execute("SELECT 1 FROM member WHERE id = ? AND active = 1", (member_id,)).fetchone() is not None


def _insert(
    conn: sqlite3.Connection,
    content: Content,
    created_by: int | None,
    private: bool,
    health: bool,
    now: int,
    replaces: int | None,
) -> int:
    kind = _KINDS.get(type(content))
    cur = conn.execute(
        "INSERT INTO entry (kind, status, created_by, private, health, created_at, replaces) "
        "VALUES (?, 'proposed', ?, ?, ?, ?, ?)",
        (kind, created_by, private, health, now, replaces),
    )
    number = cur.lastrowid
    if number is None:  # an INSERT that succeeded always has a rowid
        raise EntryError from None
    viewer = created_by if private and created_by is not None else SHARED
    if isinstance(content, Plan):
        _insert_plan(conn, number, content, viewer, private, created_by)
    elif isinstance(content, Rhythm):
        conn.execute(
            "INSERT INTO rhythm (entry_id, text, first_on, every, unit, lead_days, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                number,
                _text(content.text, 100),
                _day(content.first_on),
                content.every,
                content.unit,
                content.lead_days,
                _clock(content.at),
            ),
        )
    elif isinstance(content, Stock):
        conn.execute(
            "INSERT INTO stock (entry_id, label, amount, counted_on, per_day, lead_days, buffer_days) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                number,
                _text(content.label, 100),
                content.amount,
                _day(content.counted_on),
                content.per_day,
                content.lead_days,
                content.buffer_days,
            ),
        )
    elif isinstance(content, Fact):
        conn.execute(
            "INSERT INTO fact (entry_id, kind, name, nicknames, role, born_on, foot_length_mm, foot_width_mm, "
            "shoe_size, measured_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                number,
                content.kind,
                _text(content.name, 200 if content.kind == "circumstance" else 100),
                _lines(content.nicknames, 500),
                content.role,
                _day(content.born_on),
                content.foot_length_mm,
                content.foot_width_mm,
                content.shoe_size,
                _day(content.measured_on),
            ),
        )
    else:
        _check_source(conn, content, created_by, private)
        conn.execute(
            "INSERT INTO word (entry_id, word, folded, source_entry, source_reminder) VALUES (?, ?, ?, ?, ?)",
            (
                number,
                _text(content.word, 100),
                leakcheck.fold(content.word),
                content.source_entry,
                content.source_reminder,
            ),
        )
    return number


def _insert_plan(
    conn: sqlite3.Connection, number: int, plan: Plan, viewer: Viewer, private: bool, created_by: int | None
) -> None:
    if not 1 <= len(plan.steps) <= MAX_STEPS or len(plan.questions) > MAX_QUESTIONS:
        raise EntryError from None
    if plan.about is not None:
        about = entry(conn, viewer, plan.about)
        if about is None or not isinstance(about.content, Fact) or about.content.kind not in ("person", "animal"):
            raise EntryError from None
    conn.execute(
        "INSERT INTO plan (entry_id, title, kind, occasion, target_on, end_on, target_fixed, origin, about, questions, "
        "note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            number,
            _text(plan.title, 100),
            plan.kind,
            _text(plan.occasion, 100),
            _day(plan.target_on),
            _day(plan.end_on),
            plan.target_fixed,
            plan.origin,
            plan.about,
            _lines(plan.questions, 3000),
            None if plan.note is None else _text(plan.note, 500),
        ),
    )
    for step in plan.steps:
        if step.status != "open" or not _may_own(conn, step.owner, step.member_id, private, created_by):
            raise EntryError from None
        conn.execute(
            "INSERT INTO step (entry_id, text, due_on, due_fixed, owner, member_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'open')",
            (number, _text(step.text, 200), _day(step.due_on), step.due_fixed, step.owner, step.member_id),
        )


def _check_source(conn: sqlite3.Connection, word: Word, created_by: int | None, private: bool) -> None:
    """A word from a private plan or a reminder stays with the parent who wrote it: anything else would tell on them."""
    source_owner = None
    if word.source_entry is not None:
        source = _load(conn, word.source_entry)
        if source is not None and source.private:
            source_owner = source.created_by
    elif word.source_reminder is not None:
        row = conn.execute("SELECT member_id FROM reminder WHERE id = ?", (word.source_reminder,)).fetchone()
        source_owner = None if row is None else row[0]
    if source_owner is not None and not (private and created_by == source_owner):
        raise EntryError from None


def _known_word(conn: sqlite3.Connection, word: Word, asker: Viewer) -> bool:
    """Is the word stored, in any status, in an entry that whoever would be asked can see?"""
    rows = conn.execute("SELECT entry_id FROM word WHERE folded = ?", (leakcheck.fold(_text(word.word, 100)),))
    return any(entry(conn, asker, row[0]) is not None for row in rows.fetchall())


def propose(
    conn: sqlite3.Connection, content: Content, *, created_by: int | None, private: bool, health: bool, now: int
) -> int | None:
    """Store a proposal and return its number; None for a word that needs no question any more.

    `created_by` is None for a shared proposal of moss itself. A proposal of moss for one parent only (a present for
    the other) names this parent and is private; where a plan comes from (`origin`) says nothing about its creator.
    """
    with _transaction(conn):
        if isinstance(content, Word):
            asker = created_by if private and created_by is not None else SHARED
            if _known_word(conn, content, asker):
                return None
        return _insert(conn, content, created_by, private, health, now, None)


def _replaceable(old: Entry | None, content_kind: str | None) -> bool:
    """What a yes may delete: an active entry of the same kind, but never a running plan and never a word."""
    return old is not None and old.status == "active" and old.kind == content_kind and old.kind not in ("plan", "word")


def propose_change(
    conn: sqlite3.Connection, actor: Viewer, target: int, content: Content, *, health: bool, now: int
) -> int:
    """A new proposal instead of `target`, with a new number.

    An open proposal is replaced at once. An active entry stays until the yes. Creator and private come from the old
    one and cannot be passed; health can only be added.
    """
    kind = _KINDS.get(type(content))
    with _transaction(conn):
        old = entry(conn, actor, target)
        if old is None:
            raise EntryError from None
        editing = is_open(old, now) and old.kind == kind != "word"
        if not editing and not _replaceable(old, kind):
            raise EntryError from None
        replaces = old.replaces if editing else old.id
        number = _insert(conn, content, old.created_by, old.private, old.health or health, now, replaces)
        if editing:
            _supersede(conn, old.id, number)
        return number


def _supersede(conn: sqlite3.Connection, old: int, new: int) -> None:
    """Delete `old`; whatever points to it points to `new` from now on."""
    conn.execute("UPDATE plan SET about = ? WHERE about = ?", (new, old))
    conn.execute("UPDATE word SET source_entry = ? WHERE source_entry = ?", (new, old))
    _delete(conn, old)


def _delete(conn: sqlite3.Connection, entry_id: int) -> None:
    """The entry with its steps, questions and open replacements, and the words that came from any of them."""
    conn.execute(
        "DELETE FROM entry WHERE id IN (SELECT entry_id FROM word WHERE source_entry = :id "
        "OR source_entry IN (SELECT id FROM entry WHERE replaces = :id))",
        {"id": entry_id},
    )
    conn.execute("DELETE FROM entry WHERE id = ?", (entry_id,))


# ---- reading -----------------------------------------------------------------------------------------------------


def _to_day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _to_lines(value: str | None) -> tuple[str, ...]:
    return () if value is None else tuple(value.split("\n"))


def _content(conn: sqlite3.Connection, entry_id: int, kind: Kind) -> Content:
    if kind == "plan":
        row = conn.execute(
            "SELECT title, kind, occasion, target_on, end_on, target_fixed, origin, about, questions, note "
            "FROM plan WHERE entry_id = ?",
            (entry_id,),
        ).fetchone()
        steps = tuple(
            Step(text, date.fromisoformat(due_on), bool(due_fixed), owner, member_id, number, status)
            for number, text, due_on, due_fixed, owner, member_id, status in conn.execute(
                "SELECT id, text, due_on, due_fixed, owner, member_id, status FROM step WHERE entry_id = ? ORDER BY id",
                (entry_id,),
            )
        )
        title, plan_kind, occasion, target_on, end_on, target_fixed, origin, about, questions, note = row
        return Plan(
            title,
            plan_kind,
            occasion,
            date.fromisoformat(target_on),
            _to_day(end_on),
            bool(target_fixed),
            origin,
            steps,
            about,
            _to_lines(questions),
            note,
        )
    if kind == "rhythm":
        text, first_on, every, unit, lead_days, at = conn.execute(
            "SELECT text, first_on, every, unit, lead_days, at FROM rhythm WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        clock = None if at is None else time.fromisoformat(at)
        return Rhythm(text, date.fromisoformat(first_on), every, unit, lead_days, clock)
    if kind == "stock":
        label, amount, counted_on, per_day, lead_days, buffer_days = conn.execute(
            "SELECT label, amount, counted_on, per_day, lead_days, buffer_days FROM stock WHERE entry_id = ?",
            (entry_id,),
        ).fetchone()
        return Stock(label, amount, date.fromisoformat(counted_on), per_day, lead_days, buffer_days)
    if kind == "fact":
        fact_kind, name, nicknames, role, born_on, length, width, size, measured_on = conn.execute(
            "SELECT kind, name, nicknames, role, born_on, foot_length_mm, foot_width_mm, shoe_size, measured_on "
            "FROM fact WHERE entry_id = ?",
            (entry_id,),
        ).fetchone()
        return Fact(
            fact_kind, name, _to_lines(nicknames), role, _to_day(born_on), length, width, size, _to_day(measured_on)
        )
    word, source_entry, source_reminder = conn.execute(
        "SELECT word, source_entry, source_reminder FROM word WHERE entry_id = ?", (entry_id,)
    ).fetchone()
    return Word(word, source_entry, source_reminder)


def _load(conn: sqlite3.Connection, entry_id: int) -> Entry | None:
    """The entry whoever may see it: every caller decides about the viewer."""
    row = conn.execute(
        "SELECT id, kind, status, created_by, private, health, created_at, asked_again_at, decided_by, decided_at, "
        "finished_at, replaces FROM entry WHERE id = ?",
        (entry_id,),
    ).fetchone()
    if row is None:
        return None
    number, kind, status, created_by, private, health, *rest = row
    return Entry(
        number, kind, status, created_by, bool(private), bool(health), *rest, content=_content(conn, number, kind)
    )


def entry(conn: sqlite3.Connection, viewer: Viewer, entry_id: int) -> Entry | None:
    """None for a number that does not exist and for one the viewer may not see: the caller cannot tell which."""
    found = _load(conn, entry_id)
    return found if found is not None and visible_to(found, viewer) else None


def entries(conn: sqlite3.Connection, viewer: Viewer, kind: Kind, status: Status) -> tuple[Entry, ...]:
    """In the order of their numbers. A proposal is listed even when it can no longer be answered: see `is_open`."""
    rows = conn.execute("SELECT id FROM entry WHERE kind = ? AND status = ? ORDER BY id", (kind, status)).fetchall()
    found = (entry(conn, viewer, row[0]) for row in rows)
    return tuple(e for e in found if e is not None)


def names(conn: sqlite3.Connection) -> tuple[Name, ...]:
    """The list of names for the filter, proposed ones included: replacing too much only costs meaning."""
    rows = conn.execute(
        "SELECT f.kind, f.name, f.nicknames, f.role, f.born_on FROM fact f JOIN entry e ON e.id = f.entry_id "
        "WHERE e.status IN ('proposed', 'active') AND f.kind <> 'circumstance' ORDER BY e.id"
    )
    return tuple(Name(kind, name, _to_lines(nicks), role, _to_day(born)) for kind, name, nicks, role, born in rows)


def plain_words(conn: sqlite3.Connection) -> tuple[str, ...]:
    """The words confirmed as ordinary. One a parent has called a name is not among them, whoever else confirmed it."""
    rows = conn.execute(
        "SELECT w.word FROM word w JOIN entry e ON e.id = w.entry_id WHERE e.status = 'active' AND NOT EXISTS "
        "(SELECT 1 FROM word x JOIN entry r ON r.id = x.entry_id WHERE x.folded = w.folded AND r.status = 'rejected') "
        "ORDER BY e.id"
    )
    return tuple(row[0] for row in rows)


def own_reminders(conn: sqlite3.Connection, member_id: int) -> tuple[OwnReminder, ...]:
    rows = conn.execute(
        "SELECT id, text, due_at, done_at IS NOT NULL FROM reminder WHERE member_id = ? ORDER BY id", (member_id,)
    )
    return tuple(OwnReminder(number, text, due_at, bool(done)) for number, text, due_at, done in rows)
