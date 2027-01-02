"""What moss remembers (part V3): plans, rhythms, stocks, family facts and words, each under one head, `Entry`.

- Nothing here becomes active by itself: `propose` and `propose_change` only ever add a proposal.
- A proposal is never edited. A change is a new proposal with a new number, so a number means exactly one content.
- `visible_to` alone decides who sees an entry. Everything that reads or writes by number takes the person, without a
  default, and treats a number the person may not see exactly like one that does not exist.
- No value of these types shows its content in `repr`, no error names it, and nothing here logs.
"""

import json
import re
import sqlite3
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, astuple, dataclass, field, fields, is_dataclass, replace
from datetime import date, datetime, time, timedelta
from types import UnionType
from typing import Any, Final, Literal, Union, get_args, get_origin, get_type_hints

from moss import leakcheck, privacy, scheduler
from moss.store import LAST_REMINDER, _mark_scrub, last_reminder
from moss.store import scrub as scrub
from moss.visible import has_base, is_visible, plain

SHARED: Final = "shared"  # the viewer of everything both parents read together: never sees a private entry
OPEN_AFTER_ASKING: Final = timedelta(days=7)  # how long a proposal can still be answered after the second question
MAX_STEPS: Final = 20
MAX_QUESTIONS: Final = 15
MAX_SECOND_NAMES: Final = 500  # characters, all second names of one fact together with their line ends
# Every marker there is. `{}` is the number of an entry, `*` any other number (a member, a check-up). True: the marker
# goes on to the new number when the entry is replaced. False: it is about the content the old number had.
_ENTRY_MARKERS: Final = {
    "checkup-{}-*": True,
    "asked-*-{}": True,
    "shown-*-{}": False,
    "announced-*-{}": False,
    # "1": moss itself has made this proposal private, its writer may share it. "0": not any more. `WAITS` and
    # `WAITS_ALONE`: at a word of an order that moss has asked about, and at the plan of the order. `BY_YES` and
    # `STAYS`: a proposal made from a need, see there
    "guessed-{}": True,
    "extends-{}": False,  # its value is an entry too: `_supersede` and `_pass_on` move both themselves
    "rule-{}": True,  # this circumstance is a rule of the family
    "learned-{}": True,  # this proposal was made with the steps of an old plan: its value is the number of that one
    "quiet-*-{}": True,  # this parent wants no questions about the plan
    "present-*-{}": True,  # "1": what this parent answers to it is for them alone, it can be a present. "0": no more
    "moved-*-{}": False,  # this parent has read that the date moved: the new day, "0" if gone, "1" if unclear
    "thought-{}": True,  # the thought this proposal was made from; the value is its number
    # what became of a stock, "<state>-<day>": 1 ordered, 2 there again, 3 used up. A new count of it begins anew
    "stock-{}": False,
    "did-{}": False,  # the last day of this rhythm that is done
    "foreign-{}": True,  # its text came from a letter or a calendar, although a parent has changed it since
    "over-*-{}": True,  # this parent was asked what is still open after the day of the plan
}
WAITS: Final = "2"  # private only until Claude has judged the order
WAITS_ALONE: Final = "3"  # the parent has said "privat"
BY_YES: Final = "4"  # both parents see it after the yes of its writer
STAYS: Final = "5"  # only its writer, after the yes too
_OTHER_MARKERS: Final = (
    *("intro", "outlook", "sending", "daily-*", "weekly-*", "failed-*"),
    "stale-*-*",  # when this parent was last told of a trouble with the backups, by its number in `copies`
    *("visits-*", "told-*-*", "last-*", "owed-*", LAST_REMINDER),
    # of the first two weeks: since when a question is not the last one of moss, when it was put off, the last thought
    *("settling-passed-*", "settling-later-*", "settling-head-*", "settling-missing-*", "settling-sunday-*"),
    *("far-tried", "far"),  # the last try of the far view, and the last one that worked
    "counted-*",  # how many steps that nobody has taken this parent was last told of, see `briefing.counted_text`
    "question-*",  # when moss has last put a question to this parent by itself, whatever it was about
    "reported-*",  # this thought is something done that a parent has told moss for both, see `keep.Thought.is_report`
)
_NUMBER: Final = "[1-9][0-9]*"
_MARKER_KEY: Final = re.compile(
    "|".join(form.replace("*", _NUMBER).replace("{}", _NUMBER) for form in (*_ENTRY_MARKERS, *_OTHER_MARKERS))
    + "|success-[0-9]{4}-[0-9]{2}"
)
# The number of each check-up of a child in its marker. Stored, so it never changes.
CHECKUP_NUMBERS: Final = {
    "U1": 1,
    "U2": 2,
    "U3": 3,
    "U4": 4,
    "U5": 5,
    "U6": 6,
    "U7": 7,
    "U8": 8,
    "U9": 9,
    "U10": 10,
    "U7a": 11,
    "J1": 12,
}
_MARKER_VALUE: Final = re.compile(r"[0-9-]{1,32}")

Viewer = int | Literal["shared"]
Kind = Literal["plan", "rhythm", "stock", "fact", "word"]
Status = Literal["proposed", "active", "done", "rejected"]
Owner = Literal["open", "both", "member"]
StepAction = Literal["done", "move", "drop", "assign"]
GatheredKind = Literal["thoughts", "later", "away", "care", "forget", "goes", "enter", "talk"]
Action = Literal["activate", "forget", "choice"] | StepAction | GatheredKind
OptionAction = Literal["done", "drop", "move", "wait", "take", "give", "forget", "stock", "did"]
UndoAction = Literal[
    "done", "drop", "move", "assign", "wait", "receipt", "later", "remind", "stock", "did", "said", "goes"
]
NoticeKind = Literal["daily", "weekly", "followup", "deadline", "rhythm"]
Mark = Literal["shown", "asked", "announced", "told", "quiet", "moved", "over", "stale"]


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
    was_foreign: bool = field(default=False, compare=False)  # an earlier version of it was, see `is_foreign`

    @property
    def is_foreign(self) -> bool:
        """Does its text come from a letter or a calendar? Then it never stands without quotation marks, whoever has
        changed a day of it since: `origin` is about the days, this is about the words."""
        return self.was_foreign or self.origin in ("text", "outlook")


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
    # It stays on this device: no word of it ever goes to Claude. The word lists for health have said so, or the small
    # model, and its yes is no word about health (`thinking.is_ill`).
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
    """`done`: it has gone out, or it has its receipt already. `from_member`: the other parent has made it. `private`:
    whoever made it wants to keep it."""

    id: int
    text: str
    due_at: int
    done: bool
    from_member: int | None = None
    private: bool = False


# ---- one yes for several things (part W6-0) ----
# What such a question is about: numbers, days and fixed words. Text only where this parent has just typed it. Each part
# also holds what the list was based on, so that `keep.carry_out` can leave alone what has changed before the yes.


@dataclass(frozen=True, repr=False)
class PutOff:
    """A step that gets another day and stays a suggestion. `target_on`: `last_day` of its plan. `until`: the day it
    waited for somebody when the question was asked."""

    step_id: int
    due_on: date
    new_on: date
    owner: Owner
    member_id: int | None
    target_on: date
    until: date | None = None


@dataclass(frozen=True, repr=False)
class Give:
    """A step of the one who travels, to be offered to the other parent `to`."""

    step_id: int
    due_on: date
    due_fixed: bool
    target_on: date
    to: int


@dataclass(frozen=True, repr=False)
class Journey:
    """`who`: everybody who is away, empty for the one who says yes. Only that one can have `offers`. `instead`: the
    absences whose place it takes. It gets their notes and the steps offered for them."""

    first_on: date
    last_on: date
    moves: tuple[PutOff, ...] = ()
    offers: tuple[Give, ...] = ()
    who: tuple[int, ...] = ()
    instead: tuple[int, ...] = ()


@dataclass(frozen=True, repr=False)
class Section:
    """Closed from the first to the last day; `who` is there then, None: nobody yet."""

    first_on: date
    last_on: date
    who: str | None = None


@dataclass(frozen=True, repr=False)
class Closing:
    """An institution as it was typed. Each section becomes a closure with a number of its own."""

    name: str
    sections: tuple[Section, ...]


@dataclass(frozen=True, repr=False)
class Covering:
    """Who is there on a day of a closure that is stored already (None: open again), instead of the row `cover_id`."""

    closure_id: int
    day: date
    who: str | None
    cover_id: int | None


@dataclass(frozen=True, repr=False)
class Care:
    closings: tuple[Closing, ...] = ()
    days: tuple[Covering, ...] = ()


@dataclass(frozen=True, repr=False)
class Gone:
    """`state` and `month` of a thought as they were when moss asked: the other parent may keep it meanwhile."""

    what: Literal["thought", "absence", "closure"]
    number: int
    state: Literal["offered", "kept"] | None = None
    month: date | None = None


@dataclass(frozen=True, repr=False)
class Goes:
    """Who goes to the appointment with this title on this day. `agreed_on`: the day the parent has said it for. `who`:
    "one" is `member_id`; "nobody": what was said does not hold any more. `stays`: the other one is with the children
    (1) or at home (2)."""

    title: str
    day: date
    agreed_on: date
    how: Literal["go", "bring", "do"]
    who: Literal["one", "both", "nobody"]
    member_id: int | None = None
    stays: int = 0


@dataclass(frozen=True, repr=False)
class AskedGoes(Goes):
    """`over`: what stood there when moss asked: the other parent may say something else before the yes."""

    over: Goes | None = None


@dataclass(frozen=True, repr=False)
class Entering:
    """An appointment for the calendar of both parents. `at`: "HH:MM", None for a whole day, and then without
    `minutes`. `stays_here`: no word of it ever goes to Claude."""

    title: str
    day: date
    at: str | None
    minutes: int | None
    stays_here: bool


@dataclass(frozen=True, repr=False)
class Proposed:
    """What Claude has proposed, for one yes to all of it. `acts` as `operations.pack` writes them, `lines` as the
    parent has read them. `is_final`: something in it cannot be taken back."""

    acts: str
    lines: tuple[str, ...]
    is_final: bool


@dataclass(frozen=True, repr=False)
class Gathered:
    """`content` is None once the ten minutes are over (`clear_gathered`): the kind says which one it was. `for_both`:
    these `thoughts` are something done, and after the yes the other parent reads them too."""

    kind: GatheredKind
    content: tuple[str, ...] | tuple[PutOff, ...] | Journey | Care | Gone | AskedGoes | Entering | Proposed | None
    for_both: bool = False


_GATHERED: Final[dict[str, Any]] = {
    "thoughts": tuple[str, ...],
    "later": tuple[PutOff, ...],
    "away": Journey,
    "care": Care,
    "forget": Gone,
    "goes": AskedGoes,
    "enter": Entering,
    "talk": Proposed,
}


@dataclass(frozen=True, repr=False)
class Option:
    """One thing of a choice, and what happens to it if it is chosen. Exactly one of the three numbers is set.

    `done`, `drop`: a step or an own reminder. `move`: to `due_on`, a reminder at `at` too. `wait`: a step, until
    `due_on`. `take`, `give`: a step goes to the one who answers, or to the other parent; a reminder that is given may
    have a new `due_on` and `at`, and needs them if its time is over. `forget`: an entry or a
    reminder. `stock`: `state` as in the marker. `did`: the day `due_on` of a rhythm. `place`: the number that was
    shown, given by `put_question`.
    """

    action: OptionAction
    step_id: int | None = None
    reminder_id: int | None = None
    entry_id: int | None = None
    due_on: date | None = None
    at: time | None = None
    state: int | None = None
    place: int = 0


@dataclass(frozen=True, repr=False)
class Undo:
    """How one thing was before the last message that changed it. The fields are those of the table `undo`."""

    action: UndoAction
    step_id: int | None = None
    reminder_id: int | None = None
    entry_id: int | None = None
    said_id: int | None = None
    old_on: date | None = None
    old_fixed: bool | None = None
    old_owner: Owner | None = None
    old_member: int | None = None
    old_value: str | None = None
    old_until: date | None = None
    copy_id: int | None = None
    event_id: int | None = None
    reported_to: int | None = None
    is_changed: bool = False
    at: int = 0
    goes_id: int | None = None


@dataclass(frozen=True, repr=False)
class Question:
    """The one short question a member can answer with a bare `ja` or `nein`. With `gathered` it has no other target,
    and `action` is its kind. With `options` it is a choice, `action` is "choice" and `size` how many were offered."""

    action: Action
    asked_at: int
    entry_id: int | None = None
    step_id: int | None = None
    reminder_id: int | None = None
    due_on: date | None = None
    owner: Owner | None = None
    assignee: int | None = None
    gathered: Gathered | None = None
    options: tuple[Option, ...] = ()
    size: int = 0


@dataclass(frozen=True, repr=False)
class Decision:
    """What `activate` or `reject` did; `kind` and `label` only when it did something. `stays`: the no was to a change
    of an active entry, and `label` is the one of that entry; `refused` is the one of the change."""

    outcome: Literal["activated", "rejected", "not_open", "past", "failed"]
    kind: Kind | None = None
    label: str | None = None
    stays: bool = False
    refused: str | None = field(default=None, compare=False)


@dataclass(frozen=True, repr=False)
class StepResult:
    """`unknown`: no such step for this person. `refused`: visible, but this change is not possible. `past`: the new
    day is over."""

    outcome: Literal["changed", "finished", "past", "refused", "unknown"]
    text: str | None = None
    title: str | None = None


# ---- rules -------------------------------------------------------------------------------------------------------


def visible_to(entry: Entry, viewer: Viewer) -> bool:
    """The one rule: a private entry is seen by its creator only."""
    return not entry.private or entry.created_by == viewer


def is_open(entry: Entry, now: int) -> bool:
    """Can the proposal still be answered? `expired` is computed, never stored."""
    if entry.status != "proposed":
        return False
    if entry.asked_again_at is None:
        return True
    # seven days on the clock on the wall: that is the next weekly briefing, also when the clocks change
    end = datetime.fromtimestamp(entry.asked_again_at, scheduler.TZ) + OPEN_AFTER_ASKING
    return now < end.timestamp()


# ---- writing -----------------------------------------------------------------------------------------------------


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """All of it or nothing: a transaction of its own, or a savepoint in the one the caller already holds.

    A refused value is an `EntryError`; a caller may catch it and commit the rest of what it did.
    """
    own = not conn.in_transaction
    conn.execute("BEGIN IMMEDIATE" if own else "SAVEPOINT memory")  # outside the try: nothing to undo yet
    try:
        yield
        conn.execute("COMMIT" if own else "RELEASE memory")
    except BaseException as exc:
        if conn.in_transaction:  # after some errors (a full disk) SQLite has already undone everything itself
            conn.execute("ROLLBACK" if own else "ROLLBACK TO memory")
            if not own:
                conn.execute("RELEASE memory")
        if isinstance(exc, sqlite3.IntegrityError | OverflowError):
            raise EntryError from None
        raise


UNDO_SECONDS: Final = 24 * 3600
REPORT_SECONDS: Final = 7 * 24 * 3600
_operation: ContextVar[tuple[int, int] | None] = ContextVar("operation", default=None)  # who, and its number


@contextmanager
def one_operation(conn: sqlite3.Connection, member_id: int) -> Iterator[None]:
    """Everything this parent changes in the block belongs to one message, and `zurück` takes all of it back. The number
    is above every one that is stored, so two messages in one second are two, and after a restart too."""
    [(highest,)] = conn.execute("SELECT ifnull(max(operation), 0) FROM undo").fetchall()
    token = _operation.set((member_id, highest + 1))
    try:
        yield
    finally:
        _operation.reset(token)


def note_undo(conn: sqlite3.Connection, actor: int, was: Undo, now: int) -> None:
    """How it was, in the transaction of the change. What an older message has changed cannot be taken back any more.
    Outside `one_operation` each call is a message of its own."""
    here = _operation.get()
    if here is not None and here[0] == actor:
        number = here[1]
    else:
        [(number,)] = conn.execute("SELECT ifnull(max(operation), 0) + 1 FROM undo").fetchall()
    with _transaction(conn):
        conn.execute("DELETE FROM undo WHERE member_id = ? AND operation <> ?", (actor, number))
        conn.execute(
            "INSERT INTO undo SELECT :who, ifnull(max(place), 0) + 1, :operation, :now, :action, :step_id, "
            ":reminder_id, :entry_id, :said_id, :old_on, :old_fixed, :old_owner, :old_member, :old_value, "
            ":old_until, :copy_id, "
            ":event_id, :reported_to, 0, :goes_id FROM undo WHERE member_id = :who",
            asdict(was)
            | {"who": actor, "operation": number, "now": now}
            | {"old_on": _day(was.old_on), "old_until": _day(was.old_until)},
        )


def end_undo(conn: sqlite3.Connection, actor: Viewer | None) -> None:
    """This parent has changed something else, so `zurück` must not reach behind it. Only for their own message: what
    moss does by itself ends nothing."""
    here = _operation.get()
    if here is not None and here[0] == actor:
        conn.execute("DELETE FROM undo WHERE member_id = ? AND operation <> ?", here)


def undos(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[Undo, ...]:
    """What the last message of this parent that changed something has changed, the last thing first."""
    rows = conn.execute(
        "SELECT action, step_id, reminder_id, entry_id, said_id, old_on, old_fixed, old_owner, old_member, old_value, "
        "old_until, copy_id, event_id, reported_to, is_changed, at, goes_id FROM undo WHERE member_id = ? AND at >= ? "
        "ORDER BY place DESC",
        (member_id, now - UNDO_SECONDS),
    )
    return tuple(
        replace(
            Undo(*row),
            old_on=_to_day(row[5]),
            old_fixed=None if row[6] is None else bool(row[6]),
            old_until=_to_day(row[10]),
            is_changed=bool(row[14]),
        )
        for row in rows
    )


def clear_passing(conn: sqlite3.Connection, now: int) -> None:
    """Who did something is never kept longer: a day for `zurück`, a week for what the other parent has not read. What
    was noted for a plan goes when that is over, but not as long as `zurück` can open it again."""
    with _transaction(conn):
        for (number,) in conn.execute("SELECT DISTINCT entry_id FROM plan_note").fetchall():
            with suppress(sqlite3.OperationalError):  # one that cannot be read keeps nothing else from going
                if (found := _load(conn, number)) is not None and _is_over(found, now):
                    _drop_notes_of(conn, number)
        gone = conn.execute("DELETE FROM undo WHERE at < ?", (now - UNDO_SECONDS,)).rowcount
        gone += conn.execute("DELETE FROM report WHERE at < ?", (now - REPORT_SECONDS,)).rowcount
        if gone:
            _mark_scrub(conn)


def _is_over(found: Entry, now: int) -> bool:
    if found.status == "done":
        return found.finished_at is None or found.finished_at < now - UNDO_SECONDS
    is_running = found.status == "active" or is_open(found, now)
    return not is_running or (isinstance(found.content, Plan) and _is_past(last_day(found.content), now))


def _fits(value: object, hint: Any) -> bool:
    """Is the value exactly of the type its field declares? A `bool` is no number here and a `str` is no list."""
    origin = get_origin(hint)
    if origin in (Union, UnionType):
        return any(_fits(value, part) for part in get_args(hint))
    if origin is Literal:
        return type(value) is str and value in get_args(hint)
    if origin is tuple:
        return type(value) is tuple and all(_fits(item, get_args(hint)[0]) for item in value)
    if is_dataclass(hint):
        hints = get_type_hints(hint)
        return type(value) is hint and all(_fits(getattr(value, f.name), hints[f.name]) for f in fields(hint))
    return type(value) is hint


def _check_types(content: Content, created_by: int | None, private: bool, health: bool, now: int) -> None:
    flags = _fits(private, bool) and _fits(health, bool) and _fits(now, int) and _fits(created_by, int | None)
    if not (flags and _fits(content, Content)):
        raise EntryError from None


def _text(value: str, limit: int) -> str:
    """The text as it is stored, and so as it is shown."""
    if type(value) is not str or not scheduler.text_ok(value):
        raise EntryError from None
    kept = plain(value)
    if kept is None or len(kept) > limit or not scheduler.text_ok(kept):
        raise EntryError from None
    return kept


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


def is_active_member(conn: sqlite3.Connection, member_id: int | None) -> bool:
    return conn.execute("SELECT 1 FROM member WHERE id = ? AND active = 1", (member_id,)).fetchone() is not None


def _may_own(conn: sqlite3.Connection, owner: Owner, member_id: int | None, private: bool, creator: int | None) -> bool:
    """May the step go to this owner? Never to the other parent (or both) while the plan is private."""
    if owner != "member":
        return member_id is None and not (private and owner == "both")
    if private and member_id != creator:
        return False
    return is_active_member(conn, member_id)


def _next_number(conn: sqlite3.Connection) -> int:
    """Everything with a printed number shares one row of them: all stand in one message, and `ja 3` must not decide
    about something else than the 3 that is printed. One above the highest ever given, also if that one is deleted. Call
    it inside the transaction of the INSERT."""
    row = conn.execute(
        "SELECT coalesce(max(seq), 0) + 1 FROM sqlite_sequence "
        "WHERE name IN ('entry', 'step', 'thought', 'absence', 'closure')"
    )
    return int(row.fetchone()[0])


def free_numbers(conn: sqlite3.Connection, now: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Of the numbers with three digits those that lead to nothing, and those of what is over, both in order. What is
    open has neither, whoever may see it: numbers are never given twice, so the first kind runs out with the time."""
    tables = ("entry", "step", "thought", "absence", "closure", "reminder")
    given = {n for table in tables for (n,) in conn.execute(f"SELECT id FROM {table}")}  # noqa: S608 - fixed
    rows = conn.execute(
        "WITH running AS (SELECT id FROM entry WHERE status = 'active' OR (status = 'proposed' "
        "AND (asked_again_at IS NULL OR asked_again_at > :asked))) "
        "SELECT id FROM running UNION SELECT id FROM step WHERE entry_id IN running "
        "UNION SELECT id FROM thought UNION SELECT id FROM absence WHERE last_on >= :today "
        "UNION SELECT id FROM closure WHERE last_on >= :today UNION SELECT id FROM reminder WHERE done_at IS NULL",
        {
            "asked": now - int((OPEN_AFTER_ASKING + timedelta(days=1)).total_seconds()),
            "today": datetime.fromtimestamp(now, scheduler.TZ).date().isoformat(),
        },
    )
    is_open = {n for (n,) in rows}
    short = range(100, 1000)
    return tuple(n for n in short if n not in given), tuple(n for n in short if n in given - is_open)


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
        "INSERT INTO entry (id, kind, status, created_by, private, health, created_at, replaces) "
        "VALUES (?, ?, 'proposed', ?, ?, ?, ?, ?)",
        (_next_number(conn), kind, created_by, private, health, now, replaces),
    )
    number = cur.lastrowid
    if number is None:  # an INSERT that succeeded always has a rowid
        raise EntryError from None
    viewer = created_by if private and created_by is not None else SHARED
    if isinstance(content, Plan):
        _insert_plan(conn, number, content, viewer, private, health, created_by)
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
                _lines(content.nicknames, MAX_SECOND_NAMES),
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
                leakcheck.fold(_text(content.word, 100)),
                content.source_entry,
                content.source_reminder,
            ),
        )
    return number


def _insert_plan(
    conn: sqlite3.Connection,
    number: int,
    plan: Plan,
    viewer: Viewer,
    private: bool,
    health: bool,
    created_by: int | None,
) -> None:
    if plan.kind == "checkup" and not health:  # without the flag it could leave the device
        raise EntryError from None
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
    if plan.is_foreign:  # a parent who changes it makes it `person`, and the words stay those of somebody else
        set_marker(conn, f"foreign-{number}", "1")
    for step in plan.steps:
        if step.status != "open" or not _may_own(conn, step.owner, step.member_id, private, created_by):
            raise EntryError from None
        _insert_step(conn, number, step)


def _insert_step(conn: sqlite3.Connection, entry_id: int, step: Step) -> int:
    number = _next_number(conn)
    conn.execute(
        "INSERT INTO step (id, entry_id, text, due_on, due_fixed, owner, member_id, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'open')",
        (
            number,
            entry_id,
            _text(step.text, 200),
            _day(step.due_on),
            step.due_fixed,
            step.owner,
            step.member_id,
        ),
    )
    return number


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
    _check_types(content, created_by, private, health, now)
    with _transaction(conn):
        if isinstance(content, Word):
            asker = created_by if private and created_by is not None else SHARED
            if _known_word(conn, content, asker):
                return None
        else:  # moss asks about a word by itself
            end_undo(conn, created_by)
        return _insert(conn, content, created_by, private, health, now, None)


def _same_kind(old: Content, new: Content) -> bool:
    """A person stays a person: plans point to it, and the filter takes its name from there."""
    if isinstance(old, Fact) and isinstance(new, Fact):
        return old.kind == new.kind
    return type(old) is type(new)


def _replaceable(old: Entry | None, content: Content) -> bool:
    """What a yes may delete: an active entry of the same kind, but never a running plan and never a word."""
    if old is None or old.status != "active" or old.kind in ("plan", "word"):
        return False
    return _same_kind(old.content, content)


def propose_change(
    conn: sqlite3.Connection, actor: Viewer, target: int, content: Content, *, health: bool, now: int
) -> int:
    """A new proposal instead of `target`, with a new number.

    An open proposal is replaced at once. An active entry stays until the yes. Creator and private come from the old
    one and cannot be passed; health can only be added. When a person changes a U or J check-up, it stays this
    check-up of this child with its latest day, and is theirs from then on; not so for `SHARED` (moss itself).
    """
    _check_types(content, None, False, health, now)
    with _transaction(conn):
        old = entry(conn, actor, target)
        if old is None:
            raise EntryError from None
        editing = is_open(old, now) and old.kind != "word" and _same_kind(old.content, content)
        if not editing and not _replaceable(old, content):
            raise EntryError from None
        was = old.content
        if actor != SHARED and isinstance(was, Plan) and isinstance(content, Plan):
            if was.kind == "checkup" and was.occasion in CHECKUP_NUMBERS:
                same = {"kind": was.kind, "occasion": was.occasion, "about": was.about, "end_on": was.end_on}
                content = replace(content, **same, origin="person")
        replaces = old.replaces if editing else old.id
        number = _insert(conn, content, old.created_by, old.private, old.health or health, now, replaces)
        if editing:
            _keep_marks(conn, old.id, number, content)
            _supersede(conn, old.id, number)
        end_undo(conn, actor)
        return number


def share(conn: sqlite3.Connection, actor: int, entry_id: int, now: int) -> int:
    """The same proposal once more, for both parents, instead of a private one; its new number.

    Only while it is open, only by its writer, only if moss itself has made it private ("guessed-<number>"), for good or
    until Claude has judged it. What stays on this device stays here as the new one too.
    """
    with _transaction(conn):
        old = entry(conn, actor, entry_id)  # a private one is there only for its writer
        if old is None or not old.private or not is_open(old, now):
            raise EntryError from None
        if not isinstance(old.content, Plan) or marker(conn, f"guessed-{old.id}") not in ("1", WAITS):
            raise EntryError from None
        number = _insert(conn, old.content, old.created_by, False, old.health, now, old.replaces)
        _drop_notes_of(conn, old.id)  # noted for a plan nobody else reads
        _keep_marks(conn, old.id, number, old.content)
        _supersede(conn, old.id, number)
        conn.execute("DELETE FROM app_meta WHERE key = ?", (f"guessed-{number}",))
        end_undo(conn, actor)
        return number


_FROM_PLAN: Final = "UPDATE word SET source_entry = ? WHERE entry_id = ? AND source_reminder IS NULL"


def let_wait(conn: sqlite3.Connection, member_id: int, plan: int | None, words: Iterable[int], *, alone: bool) -> None:
    """An order of this parent waits for the answers about these words. They and its plan, if it has one, are private.

    `alone`: the parent wants it so for good. A word that both parents see already stays as it is.
    """
    with _transaction(conn):
        own = [n for n in words if (word := entry(conn, member_id, n)) is not None and word.private]
        for number in own if plan is None else (plan, *own):
            set_marker(conn, f"guessed-{number}", WAITS_ALONE if alone else WAITS)
        if plan is not None:
            for number in own:
                conn.execute(_FROM_PLAN, (plan, number))


def is_waiting(conn: sqlite3.Connection, number: int) -> bool:
    return marker(conn, f"guessed-{number}") in (WAITS, WAITS_ALONE)


def waiting_words(conn: sqlite3.Connection, member_id: int) -> tuple[Entry, ...]:
    """The words moss has asked this parent about for an order that Claude has not judged yet, answered or not."""
    states: tuple[Status, ...] = ("proposed", "active", "rejected")
    found = (word for status in states for word in entries(conn, member_id, "word", status))
    return tuple(word for word in found if word.private and is_waiting(conn, word.id))


def judged(
    conn: sqlite3.Connection, member_id: int, old: int | None, new: int, words: Iterable[int], *, shared: bool
) -> None:
    """Claude has judged an order: `new` takes the place of its plan `old`, and these answered words wait no more.

    `shared`: it is no present, so both parents get the answers too.
    """
    with _transaction(conn):
        if old is not None and old != new:
            _supersede(conn, old, new)
        done = [new, *words]
        for number in done:
            conn.execute(
                "DELETE FROM app_meta WHERE key = ? AND value IN (?, ?)", (f"guessed-{number}", WAITS, WAITS_ALONE)
            )
        for number in done[1:]:
            conn.execute(_FROM_PLAN, (new, number))
            if shared:
                _share_word(conn, member_id, number)


def _share_word(conn: sqlite3.Connection, member_id: int, number: int) -> None:
    """The same answer once more for both, with a new number, instead of the private one."""
    old = entry(conn, member_id, number)
    if old is None or not isinstance(old.content, Word) or _known_word(conn, old.content, SHARED):
        return
    new = _insert(conn, old.content, old.created_by, False, False, old.created_at, None)
    conn.execute(
        "UPDATE entry SET (status, decided_by, decided_at) = "
        "(SELECT status, decided_by, decided_at FROM entry WHERE id = ?) WHERE id = ?",
        (number, new),
    )
    # not `_delete`: a "no" that goes takes every yes along, and this one only gets another number
    for form in _ENTRY_MARKERS:
        conn.execute("DELETE FROM app_meta WHERE key GLOB ?", (form.format(number),))
    conn.execute("DELETE FROM entry WHERE id = ?", (number,))


def _supersede(conn: sqlite3.Connection, old: int, new: int) -> None:
    """Delete `old`; whatever points to it points to `new` from now on."""
    _keep_values(conn, old, new)
    # never from a private plan into one for both: what was answered there, only its writer may read
    conn.execute(
        "UPDATE plan_answer SET entry_id = :new WHERE entry_id = :old AND NOT EXISTS (SELECT 1 FROM entry o "
        "JOIN entry n ON n.id = :new WHERE o.id = :old AND o.private = 1 AND n.private = 0)",
        {"old": old, "new": new},
    )
    # what waits for `fertig` goes along everywhere: only its writer sees it, and it says who will read it then
    conn.execute("UPDATE plan_note SET entry_id = ? WHERE entry_id = ?", (new, old))
    _keep_questions(conn, old, new)
    _drop_answers(conn, old)
    conn.execute("UPDATE rule_offer SET entry_id = ? WHERE entry_id = ?", (new, old))
    conn.execute("UPDATE plan SET about = ? WHERE about = ?", (new, old))
    conn.execute("UPDATE word SET source_entry = ? WHERE source_entry = ?", (new, old))
    for form in (form for form, moves in _ENTRY_MARKERS.items() if moves):
        place = form.split("-").index("{}")
        for (key,) in conn.execute("SELECT key FROM app_meta WHERE key GLOB ?", (form.format(old),)).fetchall():
            parts = key.split("-")
            parts[place] = str(new)
            # the new number may have a marker of its own: that one stays, and `_delete` takes the old one
            conn.execute("UPDATE OR IGNORE app_meta SET key = ? WHERE key = ?", ("-".join(parts), key))
    # "extends-<number>" holds the number of the plan that this one extends
    conn.execute("UPDATE app_meta SET value = ? WHERE key GLOB 'extends-*' AND value = ?", (str(new), str(old)))
    conn.execute("UPDATE OR REPLACE app_meta SET key = ? WHERE key = ?", (f"extends-{new}", f"extends-{old}"))
    conn.execute("DELETE FROM app_meta WHERE key = 'extends-' || value")  # an extension that goes into its own plan
    _delete(conn, [old], new)


def _keep_questions(conn: sqlite3.Connection, old: int, new: int) -> None:
    """What moss knows of a question goes along if the new plan still asks it."""
    conn.execute("UPDATE OR IGNORE plan_question SET entry_id = ? WHERE entry_id = ?", (new, old))
    row = conn.execute("SELECT questions FROM plan WHERE entry_id = ?", (new,)).fetchone()
    left = _to_lines(None if row is None else row[0])
    for (question,) in conn.execute("SELECT question FROM plan_question WHERE entry_id = ?", (new,)).fetchall():
        if question not in left:
            conn.execute("DELETE FROM plan_question WHERE entry_id = ? AND question = ?", (new, question))


def _drop_answers(conn: sqlite3.Connection, entry_id: int) -> None:
    if conn.execute("DELETE FROM plan_answer WHERE entry_id = ?", (entry_id,)).rowcount:
        _mark_scrub(conn)
    _drop_notes_of(conn, entry_id)


def _drop_notes_of(conn: sqlite3.Connection, entry_id: int) -> None:
    if conn.execute("DELETE FROM plan_note WHERE entry_id = ?", (entry_id,)).rowcount:
        _mark_scrub(conn)


# The count of a stock and the sizes of a person that a new entry changes.
_PAST_VALUES: Final = (
    "INSERT OR IGNORE INTO past_value SELECT n.entry_id, 'stock', o.amount, o.counted_on "
    "FROM stock o JOIN stock n ON n.entry_id = :new JOIN entry e ON e.id = o.entry_id "
    "WHERE o.entry_id = :old AND e.status = 'active' AND o.amount IS NOT NULL "
    "AND (o.amount IS NOT n.amount OR o.counted_on IS NOT n.counted_on)",
    "INSERT OR IGNORE INTO past_value SELECT n.entry_id, 'foot_length', o.foot_length_mm, o.measured_on "
    "FROM fact o JOIN fact n ON n.entry_id = :new JOIN entry e ON e.id = o.entry_id "
    "WHERE o.entry_id = :old AND e.status = 'active' AND o.foot_length_mm IS NOT NULL "
    "AND (o.foot_length_mm IS NOT n.foot_length_mm OR o.measured_on IS NOT n.measured_on)",
    "INSERT OR IGNORE INTO past_value SELECT n.entry_id, 'foot_width', o.foot_width_mm, o.measured_on "
    "FROM fact o JOIN fact n ON n.entry_id = :new JOIN entry e ON e.id = o.entry_id "
    "WHERE o.entry_id = :old AND e.status = 'active' AND o.foot_width_mm IS NOT NULL "
    "AND (o.foot_width_mm IS NOT n.foot_width_mm OR o.measured_on IS NOT n.measured_on)",
    "INSERT OR IGNORE INTO past_value SELECT n.entry_id, 'shoe', o.shoe_size, o.measured_on "
    "FROM fact o JOIN fact n ON n.entry_id = :new JOIN entry e ON e.id = o.entry_id "
    "WHERE o.entry_id = :old AND e.status = 'active' AND o.shoe_size IS NOT NULL "
    "AND (o.shoe_size IS NOT n.shoe_size OR o.measured_on IS NOT n.measured_on)",
)


def _keep_values(conn: sqlite3.Connection, old: int, new: int) -> None:
    """What was measured before stays, with its day. Only what was valid: not the typing error in a proposal."""
    conn.execute("UPDATE OR IGNORE past_value SET entry_id = ? WHERE entry_id = ?", (new, old))
    for statement in _PAST_VALUES:
        conn.execute(statement, {"old": old, "new": new})


def _goes_with(
    conn: sqlite3.Connection, tops: Iterable[int], viewer: int | None = None, new: int | None = None
) -> list[int]:
    """These entries and all that must not stay without them. `new` is the entry that takes the place of a replaced one.

    When a name goes, every "yes" (ordinary word) of both parents goes, whatever the words are: a name hides more than
    itself, in more ways than anybody can list, and an old "yes" would open what it hid. moss asks again.
    """
    going = _chain(conn, tops)
    if _loses_a_name(conn, going, viewer, new):
        yes = conn.execute("SELECT id FROM entry WHERE kind = 'word' AND status = 'active' ORDER BY id").fetchall()
        going += [n for (n,) in yes if n not in going]
    return going


def _loses_a_name(
    conn: sqlite3.Connection, going: list[int], viewer: int | None, new: int | None, *, birthday: bool = True
) -> bool:
    """Is a name for the filter among them: a fact that is no circumstance, or a word called a name?

    A fact loses nothing if the entry that replaces it, or the one it was to replace, is the same in all the filter
    hides by (kind, name, second names, birth date): a new shoe size, or the "nein" to one. The role only chooses the
    placeholder. (If that other entry goes too, it is looked at itself.) With a viewer only what this person may see
    counts. Without `birthday` a new birth date is no loss. The database compares, so bytes that are no text stop
    nothing.
    """
    lost = (
        "SELECT 1 FROM entry e LEFT JOIN fact f ON f.entry_id = e.id WHERE e.id = :id "
        "AND (:viewer IS NULL OR e.private = 0 OR e.created_by = :viewer) "
        "AND (e.kind = 'word' AND e.status = 'rejected' OR f.kind <> 'circumstance' AND NOT EXISTS ("
        "SELECT 1 FROM fact s WHERE s.entry_id IN (:new, e.replaces) "
        "AND s.kind = f.kind AND s.name = f.name AND s.nicknames IS f.nicknames "
        "AND (s.born_on IS f.born_on OR NOT :birthday)))"
    )
    given = {"viewer": viewer, "new": new, "birthday": birthday}
    return any(conn.execute(lost, {"id": n} | given).fetchone() for n in going)


def _chain(conn: sqlite3.Connection, tops: Iterable[int]) -> list[int]:
    """These entries, their open replacements, and the words that came from any of them.

    A word that came from another word stays: a "no" goes only for a reason of its own.
    """
    found = list(dict.fromkeys(tops))
    for number in found:  # grows on the way
        rows = conn.execute(
            "SELECT id FROM entry WHERE replaces = ?1 UNION SELECT w.entry_id FROM word w "
            "JOIN entry e ON e.id = w.source_entry WHERE w.source_entry = ?1 AND e.kind <> 'word'",
            (number,),
        )
        found += [n for (n,) in rows.fetchall() if n not in found]
    return found


def _delete(conn: sqlite3.Connection, tops: Iterable[int], new: int | None = None) -> None:
    """The entries with their steps and questions, and all that goes with them, each with the markers of its number."""
    going = _goes_with(conn, tops, new=new)
    # like a "yes", such a mark would open what the name hid; a birth date hides no word
    if _loses_a_name(conn, going, None, new, birthday=False):
        conn.execute("DELETE FROM own_text")
    for number in going:  # no order of deleting fits every chain, and a word that came from a word stays
        conn.execute("UPDATE word SET source_entry = NULL WHERE source_entry = ?", (number,))
    for number in going:
        _pass_on(conn, number)
        if conn.execute("UPDATE rule_offer SET entry_id = NULL WHERE entry_id = ?", (number,)).rowcount:
            _mark_scrub(conn)  # the text of an offered rule goes for good, whoever deletes it
        for form in _ENTRY_MARKERS:
            conn.execute("DELETE FROM app_meta WHERE key GLOB ?", (form.format(number),))
        conn.execute("DELETE FROM app_meta WHERE key GLOB 'learned-*' AND value = ?", (str(number),))
        conn.execute("DELETE FROM entry WHERE id = ?", (number,))


def _pass_on(conn: sqlite3.Connection, number: int) -> None:
    """If other plans extend this one, which is about to go, the one that was confirmed first takes its place."""
    heir = conn.execute(
        "SELECT e.id FROM app_meta m JOIN entry e ON m.key = 'extends-' || e.id "
        "WHERE m.value = ? AND e.status IN ('active', 'done') ORDER BY e.decided_at, e.id LIMIT 1",
        (str(number),),
    ).fetchone()
    if heir is None:
        conn.execute("DELETE FROM app_meta WHERE key GLOB 'extends-*' AND value = ?", (str(number),))
    else:
        conn.execute("DELETE FROM app_meta WHERE key = ?", (f"extends-{heir[0]}",))
        conn.execute(
            "UPDATE app_meta SET value = ? WHERE key GLOB 'extends-*' AND value = ?", (str(heir[0]), str(number))
        )


def label(content: Content) -> str:
    if isinstance(content, Plan):
        return content.title
    if isinstance(content, Rhythm):
        return content.text
    if isinstance(content, Stock):
        return content.label
    if isinstance(content, Fact):
        return content.name
    return content.word


def activate(conn: sqlite3.Connection, member_id: int, entry_id: int, now: int) -> Decision:
    """The yes. Only `confirm.answer` calls this, inside its transaction (a scan holds that)."""
    with _transaction(conn):
        found = entry(conn, member_id, entry_id)
        if found is None or not is_open(found, now):
            return Decision("not_open")
        content = found.content
        if isinstance(content, Plan):
            if _is_past(content.target_on if content.end_on is None else content.end_on, now):
                return Decision("past")
        if found.replaces is not None and not _replaceable(entry(conn, member_id, found.replaces), content):
            return Decision("failed")  # the target changed since the proposal, and the yes would delete it
        conn.execute(
            "UPDATE entry SET status = 'active', decided_by = ?, decided_at = ?, replaces = NULL WHERE id = ?",
            (member_id, now, entry_id),
        )
        if found.replaces is not None:
            _supersede(conn, found.replaces, entry_id)
        conn.execute("UPDATE rule_offer SET accepted = 1 WHERE entry_id = ?", (entry_id,))
        end_undo(conn, member_id)
        return Decision("activated", found.kind, label(content))


def reject(conn: sqlite3.Connection, member_id: int, entry_id: int, now: int) -> Decision:
    """The no, for both parents. Only plans and words are kept, so that moss does not bring them up again."""
    with _transaction(conn):
        found = entry(conn, member_id, entry_id)
        if found is None or not is_open(found, now):
            return Decision("not_open")
        end_undo(conn, member_id)
        old = None if found.replaces is None else entry(conn, member_id, found.replaces)
        if found.kind in ("plan", "word"):
            conn.execute(
                "UPDATE entry SET status = 'rejected', decided_by = ?, decided_at = ? WHERE id = ?",
                (member_id, now, entry_id),
            )
            is_said = "SELECT 1 FROM plan_answer WHERE entry_id = :n UNION SELECT 1 FROM plan_note WHERE entry_id = :n"
            if marker(conn, f"guessed-{entry_id}") == BY_YES and conn.execute(is_said, {"n": entry_id}).fetchone():
                set_marker(conn, f"guessed-{entry_id}", STAYS)  # an answer was only for the writer
            _drop_answers(conn, entry_id)  # nobody can read them any more
        else:
            _delete(conn, [entry_id])
        if old is not None and old.status == "active":
            return Decision("rejected", found.kind, label(old.content), stays=True, refused=label(found.content))
        return Decision("rejected", found.kind, label(found.content))


def checkup_key(child: int, occasion: str) -> str | None:
    """The marker of a forgotten check-up of this child; None for an occasion that is no U or J check-up."""
    number = CHECKUP_NUMBERS.get(occasion)
    return None if number is None else f"checkup-{child}-{number}"


def forget_key(e: Entry) -> str | None:
    """The marker that ends this check-up when it is forgotten; None for anything but a U or J check-up of a child.

    None too for a private one: the marker would end the check-up for the other parent, who knows nothing of it.
    """
    plan = e.content
    if e.private or not isinstance(plan, Plan) or plan.kind != "checkup" or plan.about is None:
        return None
    return checkup_key(plan.about, plan.occasion)


def _shared_checkups(conn: sqlite3.Connection, child: int) -> list[tuple[int, str]]:
    """Number and occasion of every shared check-up of the child, whatever became of it."""
    rows = conn.execute(
        "SELECT p.entry_id, CAST(p.occasion AS BLOB) FROM plan p JOIN entry e ON e.id = p.entry_id "
        "WHERE p.about = ? AND p.kind = 'checkup' AND e.private = 0",
        (child,),
    )
    return [(number, _legible(occasion)) for number, occasion in rows]


def _phrase(text: str) -> str:
    """The words of a text, folded, with a space around each: a name contains only whole parts of itself."""
    return f" {' '.join(re.findall(r'\w+', leakcheck.fold(text)))} "


def _same_words(conn: sqlite3.Connection, member_id: int, people: list[int]) -> list[int]:
    """The "no" answers and open questions linked with the name of these facts. A circumstance is a sentence, no name.

    They would still name what is forgotten. A "no" goes also if it is a private one of the other parent, and also if
    somebody else has the same name. An open question goes only if this person can see it. Each "yes" goes by the rule
    of `_goes_with`.

    Read as bytes, so that one that is no text does not stop the forgetting: what is legible of it counts.
    """
    names = [
        # to find a name the filter only asks whether it is a person's; every other kind is the same to it
        privacy.Name(
            "person" if person else "ort",
            _legible(name),
            _to_lines(nicknames and _legible(nicknames)),
            "",
            None,
        )
        for number, person, name, nicknames in conn.execute(
            "SELECT entry_id, kind = 'person', CAST(name AS BLOB), CAST(nicknames AS BLOB) FROM fact "
            "WHERE kind <> 'circumstance'"
        )
        if number in people
    ]
    if not names:
        return []

    rows = conn.execute(
        "SELECT w.entry_id, CAST(w.word AS BLOB) FROM word w JOIN entry e ON e.id = w.entry_id "
        "WHERE e.status = 'rejected' OR e.status = 'proposed' AND (e.private = 0 OR e.created_by = ?)",
        (member_id,),
    )
    words = {number: _legible(word) for number, word in rows.fetchall()}
    # linked: the word is a part of one of the names, or the filter finds one in it
    spellings = "\n".join(_phrase(spelling) for name in names for spelling in (name.name, *name.spitznamen))
    found = privacy.mentions(words.values(), names)
    return [n for (n, word), named in zip(words.items(), found, strict=True) if named or _phrase(word) in spellings]


def _legible(stored: bytes) -> str:
    return stored.decode(errors="replace")


def _going(conn: sqlite3.Connection, member_id: int, found: Entry) -> list[int]:
    """The entry and what goes for its own sake when it is forgotten: what would bring it back or still name it.
    `_goes_with` adds the rest. All else stays, above all what is private.

    - A shared U or J check-up of a child: all shared copies of the same check-up.
    - A child: all its shared check-ups and the words of its name. Any other name: only the words.
    - A plan: a rule that moss has offered because of it and that has no yes. One with a yes stays.
    """
    content, tops = found.content, [found.id]
    if forget_key(found) is not None and isinstance(content, Plan) and content.about is not None:
        tops += [n for n, occasion in _shared_checkups(conn, content.about) if occasion == content.occasion]
    people = _chain(conn, [found.id])
    if isinstance(content, Fact) and content.role == "child":
        tops += [n for person in people for n, _ in _shared_checkups(conn, person)]
    for number in tuple(tops):
        offered = conn.execute(
            "SELECT DISTINCT o.entry_id FROM rule_offer o JOIN step s ON s.id = o.step_id "
            "JOIN entry e ON e.id = o.entry_id WHERE s.entry_id = ? AND e.status = 'proposed'",
            (number,),
        )
        tops += [n for (n,) in offered.fetchall()]
    return tops + _same_words(conn, member_id, people)


def goes_along(conn: sqlite3.Connection, member_id: int, entry_id: int) -> tuple[Entry, ...]:
    """What `forget` would delete together with this entry, for the question before it. Changes nothing.

    Only what this person may see. The answer is the same with and without private entries of the other parent, so it
    does not say that some of them go too; it is empty for an entry that this person may not see. An answer that cannot
    be read cannot be named.
    """
    found = entry(conn, member_id, entry_id)
    if found is None:
        return ()
    numbers = sorted(set(_goes_with(conn, _going(conn, member_id, found), member_id)) - {entry_id})
    along = []
    for number in numbers:
        with suppress(sqlite3.OperationalError):
            along.append(entry(conn, member_id, number))
    return tuple(e for e in along if e is not None)


def forget(
    conn: sqlite3.Connection, member_id: int, *, entry_id: int | None = None, reminder_id: int | None = None
) -> bool:
    """Delete an entry with what belongs to it (`_going`; a check-up leaves its marker), or a reminder with
    every copy `später` made of it (same member, same text).

    The rows go here, the bytes in the file only with `scrub`, which cannot run inside a transaction: the mark that it
    is due is part of this one.
    """
    with _transaction(conn):
        if entry_id is not None:
            found = entry(conn, member_id, entry_id)
            if found is None:
                return False
            if (key := forget_key(found)) is not None:
                set_marker(conn, key, "1")
            _delete(conn, _going(conn, member_id, found))
        else:
            row = conn.execute(
                "SELECT text FROM reminder WHERE id = ? AND member_id = ?", (reminder_id, member_id)
            ).fetchone()
            if row is None:
                return False
            same = conn.execute("SELECT id FROM reminder WHERE member_id = ? AND text = ?", (member_id, row[0]))
            for (number,) in same.fetchall():
                _delete_reminder(conn, number)
        end_undo(conn, member_id)
        _mark_scrub(conn)
        return True


def _delete_reminder(conn: sqlite3.Connection, number: int) -> None:
    """With the words that came from it. Its number is never given again."""
    words = conn.execute("SELECT entry_id FROM word WHERE source_reminder = ?", (number,)).fetchall()
    _delete(conn, [word for (word,) in words])
    conn.execute("DELETE FROM receipt WHERE reminder_id = ?", (number,))
    conn.execute("DELETE FROM nudge WHERE reminder_id = ?", (number,))
    [(highest,)] = conn.execute("SELECT max(id) FROM reminder").fetchall()
    set_marker(conn, LAST_REMINDER, str(max(highest, last_reminder(conn))))
    conn.execute("DELETE FROM reminder WHERE id = ?", (number,))
    _mark_scrub(conn)


def find_step(conn: sqlite3.Connection, actor: int, step_id: int) -> tuple[Entry, Plan, Step] | None:
    """The step with its plan, read through the head: None when the person may not see the plan."""
    row = conn.execute("SELECT entry_id FROM step WHERE id = ?", (step_id,)).fetchone()
    head = None if row is None else entry(conn, actor, row[0])
    if head is None or not isinstance(head.content, Plan):
        return None
    return next((head, head.content, step) for step in head.content.steps if step.id == step_id)


def _step_can(
    conn: sqlite3.Connection,
    head: Entry,
    step: Step,
    action: str,
    due_on: date | None,
    owner: Owner | None,
    assignee: int | None,
) -> bool:
    """Is the step open, and do the values belong to the action?"""
    if head.status != "active" or step.status != "open":
        return False
    if action == "assign":
        fits = due_on is None and owner is not None
        return fits and _may_own(conn, owner, assignee, head.private, head.created_by)
    if owner is not None or assignee is not None:
        return False
    return due_on is not None if action == "move" else action in ("done", "drop") and due_on is None


def _is_past(day: date | None, now: int) -> bool:
    return day is not None and day < datetime.fromtimestamp(now, scheduler.TZ).date()


def last_day(plan: Plan) -> date:
    """The day of the plan, for one that takes several days the last of them: nothing is put off beyond it."""
    return plan.target_on if plan.end_on is None else plan.end_on


def change_step(
    conn: sqlite3.Connection,
    actor: int,
    step_id: int,
    action: StepAction,
    now: int,
    *,
    due_on: date | None = None,
    owner: Owner | None = None,
    assignee: int | None = None,
    put_off: bool = False,
) -> StepResult:
    """Change an open step of an active plan. The plan is finished once no step is open. Who did it is not kept, but for
    a day in `undo` (never for `put_off`).

    `put_off`, only with "move": nobody has named the new day, so a suggestion stays one and a deadline stays one.
    """
    new_day = _day(due_on)
    with _transaction(conn):
        found = find_step(conn, actor, step_id)
        if found is None:
            return StepResult("unknown")
        head, plan, step = found
        if not _step_can(conn, head, step, action, due_on, owner, assignee) or (put_off and action != "move"):
            return StepResult("refused")
        if _is_past(due_on, now):
            return StepResult("past")
        conn.execute(
            "DELETE FROM step_offer WHERE step_id = ?", (step_id,)
        )  # whatever happens to it, the offer is over
        until, event, had_reason = None, None, False
        if action in ("done", "drop") or (action == "move" and not put_off):  # it waits for nobody any more
            waited = conn.execute(
                "DELETE FROM step_wait WHERE step_id = ? RETURNING until, reason", (step_id,)
            ).fetchall()
            until = _to_day(waited[0][0]) if waited else None
            had_reason = any(reason is not None for _, reason in waited)
            if had_reason:
                _mark_scrub(conn)
        if action in ("move", "assign"):  # a question of the other parent about this step named what it was before
            conn.execute("DELETE FROM question WHERE step_id = ?", (step_id,))
        if action == "move":
            fixed = step.due_fixed if put_off else True  # a person named the day
            conn.execute("UPDATE step SET due_on = ?, due_fixed = ? WHERE id = ?", (new_day, fixed, step_id))
            if due_on != step.due_on:
                event = _note_event(conn, step, "put_off" if put_off else "moved", new_day, now)
        elif action == "assign":
            conn.execute("UPDATE step SET owner = ?, member_id = ? WHERE id = ?", (owner, assignee, step_id))
        else:
            status = "done" if action == "done" else "dropped"
            conn.execute("UPDATE step SET status = ? WHERE id = ?", (status, step_id))
            event = _note_event(conn, step, status, None, now)
        if not put_off:
            was = Undo(action, step_id, None, None, None, step.due_on, step.due_fixed, step.owner, step.member_id)
            reason_is_gone = "1" if had_reason else None
            note_undo(conn, actor, replace(was, old_until=until, event_id=event, old_value=reason_is_gone), now)
        _note_changed(conn, actor, step_id)
        if action in ("done", "drop") and not any(s.status == "open" for s in plan.steps if s.id != step_id):
            conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (now, head.id))
            return StepResult("finished", step.text, plan.title)
        return StepResult("changed", step.text, plan.title)


def _note_changed(conn: sqlite3.Connection, actor: int, step_id: int) -> None:
    """The other parent must not take back over this what they have done with the step before."""
    conn.execute("UPDATE undo SET is_changed = 1 WHERE step_id = ? AND member_id <> ?", (step_id, actor))


def _note_event(conn: sqlite3.Connection, step: Step, kind: str, new_day: str | None, now: int) -> int:
    today = datetime.fromtimestamp(now, scheduler.TZ).date()
    [(number,)] = conn.execute(
        "INSERT INTO step_event (step_id, kind, old_on, new_on, day) VALUES (?, ?, ?, ?, ?) RETURNING id",
        (step.id, kind, _day(step.due_on), new_day, _day(today)),
    ).fetchall()
    return int(number)


def _open_again(conn: sqlite3.Connection, head: Entry, step_id: int, event_id: int | None) -> None:
    """A step that was done or dropped, and its plan with it. `event_id`: None for the last thing that happened to
    it."""
    conn.execute("UPDATE step SET status = 'open' WHERE id = ?", (step_id,))
    conn.execute(
        "DELETE FROM step_event WHERE id = ifnull(:event, (SELECT max(id) FROM step_event WHERE step_id = :step)) "
        "AND kind IN ('done', 'dropped')",
        {"event": event_id, "step": step_id},
    )
    if head.status == "done":
        conn.execute("UPDATE entry SET status = 'active', finished_at = NULL WHERE id = ?", (head.id,))


def settle_questions(conn: sqlite3.Connection, actor: int, entry_ids: Iterable[int], texts: Collection[str]) -> None:
    """These questions of running plans are answered. They keep their place, so no letter moves."""
    with _transaction(conn):
        for number in entry_ids:
            found = entry(conn, actor, number)
            if found is None or found.status != "active" or not isinstance(found.content, Plan):
                continue
            for place, text in enumerate(found.content.questions):
                if text in texts:
                    conn.execute("INSERT OR IGNORE INTO settled_question VALUES (?, ?)", (number, place))
                    end_undo(conn, actor)


def add_questions(conn: sqlite3.Connection, actor: int, entry_id: int, texts: Iterable[str]) -> bool:
    """These questions too, behind those that a running plan has. False: there is no room, or no such plan."""
    with _transaction(conn):
        found = entry(conn, actor, entry_id)
        if found is None or found.status != "active" or found.health or not isinstance(found.content, Plan):
            return False
        questions = (*found.content.questions, *(_text(text, 3000) for text in texts))
        if len(questions) > MAX_QUESTIONS or len("\n".join(questions)) > 3000:
            return False
        conn.execute("UPDATE plan SET questions = ? WHERE entry_id = ?", (_lines(questions, 3000), entry_id))
        return True


def settled(conn: sqlite3.Connection, viewer: Viewer, entry_id: int) -> frozenset[int]:
    """The places of the answered questions of this plan, 0 for a)."""
    if entry(conn, viewer, entry_id) is None:
        return frozenset()
    return frozenset(n for (n,) in conn.execute("SELECT place FROM settled_question WHERE entry_id = ?", (entry_id,)))


def keep_answers(
    conn: sqlite3.Connection,
    actor: int,
    entry_id: int,
    answers: Iterable[tuple[str | None, str]],
    now: int,
    *,
    alone: bool = False,
) -> bool:
    """What this parent has answered, as (question, answer), beside a plan that is open, runs or is done. A new answer
    to the same question takes the place of the old one, and the same text is not there twice. False if there is no
    such plan for them.

    `alone`: only this parent reads it, also beside a plan of both. It never takes the place of one that both read."""
    with _transaction(conn):
        found = entry(conn, actor, entry_id)
        if found is None or found.kind != "plan" or not (found.status in ("active", "done") or is_open(found, now)):
            return False
        for question, answer in answers:
            asked = None if question is None else _text(question, 3000)
            text = _text(answer, 500)
            what = {"entry": entry_id, "question": asked, "answer": text, "actor": actor, "alone": alone}
            old = (
                "DELETE FROM plan_answer WHERE entry_id = :entry "
                "AND (question = :question OR question IS :question AND answer = :answer) "
                "AND (only_member = :actor OR only_member IS NULL AND NOT :alone)"
            )
            if conn.execute(old, what).rowcount:
                _mark_scrub(conn)
            day = _day(datetime.fromtimestamp(now, scheduler.TZ).date())
            conn.execute(
                "INSERT INTO plan_answer (entry_id, question, answer, day, only_member) VALUES (?, ?, ?, ?, ?)",
                (entry_id, asked, text, day, actor if alone else None),
            )
        end_undo(conn, actor)
        return True


MAX_NOTE: Final = 5000


def _note_text(value: str) -> str:
    """As `_text`, only that a note may be longer than any other stored text."""
    kept = plain(value)
    if not kept or len(kept) > MAX_NOTE or kept != kept.strip() or not all(map(is_visible, kept)) or not has_base(kept):
        raise EntryError from None
    return kept


@dataclass(frozen=True, repr=False)
class Note:
    """What a parent has noted for a plan and what waits for `fertig`, with the question it answers."""

    id: int
    question: str | None
    text: str
    at: int
    is_asked: bool  # moss has asked in the evening whether it shall use it


def notes(conn: sqlite3.Connection, member_id: int) -> dict[int, tuple[Note, ...]]:
    """Plan -> what this parent has noted for it, the oldest first. The plan that was answered last is at the end. No
    other parent may learn that there is anything."""
    rows = conn.execute(
        "SELECT entry_id, id, question, answer, at, is_asked FROM plan_note WHERE member_id = ? "
        "ORDER BY max(id) OVER (PARTITION BY entry_id), id",
        (member_id,),
    )
    found: dict[int, tuple[Note, ...]] = {}
    for plan, number, question, text, at, is_asked in rows:
        found[plan] = (*found.get(plan, ()), Note(number, question, text, at, bool(is_asked)))
    return found


def add_notes(
    conn: sqlite3.Connection, member_id: int, entry_id: int, new: Iterable[tuple[str | None, str]], now: int
) -> None:
    """As (question, text), behind all the others."""
    with _transaction(conn):
        if entry(conn, member_id, entry_id) is None:
            raise EntryError from None
        for question, text in new:
            conn.execute(
                "INSERT INTO plan_note (entry_id, member_id, question, answer, at) VALUES (?, ?, ?, ?, ?)",
                (entry_id, member_id, None if question is None else _text(question, 3000), _note_text(text), now),
            )


def drop_notes(conn: sqlite3.Connection, member_id: int, gone: Iterable[int]) -> None:
    """By their own numbers: they are used, or lead nowhere any more."""
    with _transaction(conn):
        for number in gone:
            if conn.execute("DELETE FROM plan_note WHERE id = ? AND member_id = ?", (number, member_id)).rowcount:
                _mark_scrub(conn)


def strike_note(conn: sqlite3.Connection, member_id: int) -> None:
    """The last one goes. The one before it for the same plan takes its number, so that this plan stays the last."""
    with _transaction(conn):
        if not (found := notes(conn, member_id)):
            return
        *left, last = [*found.values()][-1]
        drop_notes(conn, member_id, [last.id])
        if left:
            conn.execute("UPDATE plan_note SET id = ? WHERE id = ?", (last.id, left[-1].id))


def notes_asked(conn: sqlite3.Connection, member_id: int, entry_id: int) -> None:
    """The question about these notes has reached the parent."""
    with _transaction(conn):
        conn.execute("UPDATE plan_note SET is_asked = 1 WHERE entry_id = ? AND member_id = ?", (entry_id, member_id))


def move_plan(conn: sqlite3.Connection, actor: int, entry_id: int, days: int, now: int) -> bool:
    """A running plan and its last day are so many days later, or earlier. Its steps stay where they are.
    False if this person has no such plan, or if it would be over then."""
    with _transaction(conn):
        found = entry(conn, actor, entry_id)
        if found is None or found.status != "active" or not isinstance(found.content, Plan):
            return False
        by, plan = timedelta(days=days), found.content
        if _is_past(last_day(plan) + by, now):
            return False
        ends = None if plan.end_on is None else plan.end_on + by
        conn.execute(
            "UPDATE plan SET target_on = ?, end_on = ? WHERE entry_id = ?",
            (_day(plan.target_on + by), _day(ends), entry_id),
        )
        for step in plan.steps:  # its caller takes them along
            _note_changed(conn, actor, step.id)
        end_undo(conn, actor)
        return True


def add_step(
    conn: sqlite3.Connection,
    actor: int,
    entry_id: int,
    text: str,
    now: int,
    *,
    due_on: date | None = None,
    owner: Owner = "open",
    assignee: int | None = None,
) -> int | None:
    """One more step in a running plan, for whoever may see that plan. Its number, or None if there is no such plan, no
    room, or the day is over or behind the plan.

    Every step has a day. If nobody has named one it is that of the plan, and only a suggestion (`due_fixed`). `zurück`
    does not take the step back (the table `undo` has no kind for it) and reaches nothing before it: it can fall away
    like any other.
    """
    with _transaction(conn):
        found = entry(conn, actor, entry_id)
        if found is None or found.status != "active" or not isinstance(found.content, Plan):
            return None
        plan = found.content
        day = due_on or (last_day(plan) if _is_past(plan.target_on, now) else plan.target_on)
        if len(plan.steps) >= MAX_STEPS or _is_past(day, now) or day > last_day(plan):
            return None
        if not _may_own(conn, owner, assignee, found.private, found.created_by):
            return None
        number = _insert_step(conn, entry_id, Step(text, day, due_on is not None, owner, assignee))
        end_undo(conn, actor)
        return number


def rules(conn: sqlite3.Connection, viewer: Viewer) -> frozenset[int]:
    """The circumstances that are rules of the family, also those that still wait for a yes."""
    numbers = [
        int(key.removeprefix("rule-")) for (key,) in conn.execute("SELECT key FROM app_meta WHERE key GLOB 'rule-*'")
    ]
    found = [entry(conn, viewer, number) for number in numbers]
    return frozenset(e.id for e in found if e is not None and e.status in ("proposed", "active"))


def set_note(conn: sqlite3.Connection, actor: int, entry_id: int, note: str, *, health: bool) -> bool:
    """The note for next year on an active or finished plan. A note about health marks the whole plan (never back)."""
    with _transaction(conn):
        found = entry(conn, actor, entry_id)
        if found is None or found.kind != "plan" or found.status not in ("active", "done"):
            return False
        conn.execute("UPDATE plan SET note = ? WHERE entry_id = ?", (_text(note, 500), entry_id))
        conn.execute("UPDATE entry SET health = ? WHERE id = ?", (found.health or health, entry_id))
        end_undo(conn, actor)
        return True


def mark_stays(conn: sqlite3.Connection, viewer: Viewer, entry_id: int) -> None:
    """The small model on the device has said that a text of this entry has to stay here: from now on no word of it goes
    to Claude, for good."""
    with _transaction(conn):
        if entry(conn, viewer, entry_id) is not None:
            conn.execute("UPDATE entry SET health = 1 WHERE id = ?", (entry_id,))


def mark_asked_again(conn: sqlite3.Connection, viewer: Viewer, entry_id: int, now: int) -> bool:
    """The weekly briefing has asked a second time. Only once per proposal: the seven days never start again."""
    with _transaction(conn):
        found = entry(conn, viewer, entry_id)
        if found is None or found.status != "proposed" or found.asked_again_at is not None:
            return False
        conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (now, entry_id))
        return True


# ---- the short question ------------------------------------------------------------------------------------------


def put_question(conn: sqlite3.Connection, member_id: int, question: Question) -> bool:
    """Store the member's one short question, instead of an older one.

    False for a target this person does not have, and for an action that does not fit the target, the values or the day.
    What is gathered is checked for its form only: `keep.carry_out` looks at each target when the yes comes.
    """
    q = question
    targets = [q.entry_id, q.step_id, q.reminder_id, q.gathered, q.options or None]
    if not _fits(q, Question) or targets.count(None) != 4:
        return False
    if q.options:
        return _put_options(conn, member_id, q)
    if q.gathered is not None:
        return _put_gathered(conn, member_id, q, q.gathered)
    with _transaction(conn):
        if q.step_id is not None:
            at = find_step(conn, member_id, q.step_id)
            if at is None or not _step_can(conn, at[0], at[2], q.action, q.due_on, q.owner, q.assignee):
                return False
            if _is_past(q.due_on, q.asked_at):
                return False
        elif (q.due_on, q.owner, q.assignee) != (None, None, None):
            return False
        elif q.entry_id is not None:
            found = entry(conn, member_id, q.entry_id)
            if found is None or not (q.action == "forget" or (q.action == "activate" and is_open(found, q.asked_at))):
                return False
        elif q.action != "forget" or q.reminder_id not in {r.id for r in own_reminders(conn, member_id)}:
            return False
        _drop_questions(conn, member_id)
        conn.execute(
            "INSERT INTO question (member_id, action, entry_id, step_id, reminder_id, new_due, new_owner, new_member, "
            "asked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                member_id,
                question.action,
                question.entry_id,
                question.step_id,
                question.reminder_id,
                _day(question.due_on),
                question.owner,
                question.assignee,
                question.asked_at,
            ),
        )
        return True


def _drop_questions(conn: sqlite3.Connection, member_id: int) -> None:
    conn.execute("DELETE FROM question WHERE member_id = ?", (member_id,))
    conn.execute("DELETE FROM gathered WHERE member_id = ?", (member_id,))
    conn.execute("DELETE FROM choice WHERE member_id = ?", (member_id,))


def _put_options(conn: sqlite3.Connection, member_id: int, question: Question) -> bool:
    """A choice of up to five things. False if one of them is not there for this parent, or does not fit its action.
    One that was stored before keeps its places."""
    options, size = question.options, question.size or len(question.options)
    if question.action != "choice" or (question.due_on, question.owner, question.assignee) != (None, None, None):
        return False
    if not all(_option_fits(conn, member_id, one) for one in options):
        return False
    try:
        with _transaction(conn):
            _drop_questions(conn, member_id)
            for n, one in enumerate(options, 1):
                conn.execute(
                    "INSERT INTO choice (member_id, place, size, asked_at, action, step_id, reminder_id, entry_id, "
                    "new_on, new_at, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (member_id, one.place or n, size, question.asked_at, one.action)
                    + (one.step_id, one.reminder_id, one.entry_id, _day(one.due_on), _clock(one.at), one.state),
                )
    except EntryError:  # more than five
        return False
    return True


def _option_fits(conn: sqlite3.Connection, member_id: int, one: Option) -> bool:
    """Only the form, and whether this parent may see it: `keep.carry_out_options` looks at each again."""
    if [one.step_id, one.reminder_id, one.entry_id].count(None) != 2:
        return False
    if one.step_id is not None:
        allowed, is_there = ("done", "drop", "move", "wait", "take", "give"), find_step(conn, member_id, one.step_id)
    elif one.reminder_id is not None:
        allowed = ("done", "drop", "move", "give", "forget")
        is_there = next((r for r in own_reminders(conn, member_id) if r.id == one.reminder_id), None)
    else:
        assert one.entry_id is not None  # noqa: S101 - exactly one is set
        allowed, is_there = ("forget", "stock", "did"), entry(conn, member_id, one.entry_id)
    has_day = one.due_on is not None
    needs_day = one.action in ("move", "wait", "did")
    may_have_day = needs_day or (one.action == "give" and one.reminder_id is not None)
    is_right = (may_have_day if has_day else not needs_day) and (one.state is not None) == (one.action == "stock")
    time_fits = one.at is None or (has_day and one.reminder_id is not None)
    return one.action in allowed and is_there is not None and is_right and time_fits


_OPTIONS: Final = (
    "SELECT action, step_id, reminder_id, entry_id, new_on, new_at, state, place, size, asked_at FROM choice "
    "WHERE member_id = ? ORDER BY place"
)


def _to_choice(rows: list[tuple[Any, ...]]) -> Question:
    options = tuple(
        Option(
            action, step, reminder, number, _to_day(on), None if at is None else time.fromisoformat(at), state, place
        )
        for action, step, reminder, number, on, at, state, place, _, _ in rows
    )
    return Question("choice", rows[0][9], options=options, size=rows[0][8])


_FOR_BOTH: Final = "both"  # around the stored content of `Gathered.for_both`


def _put_gathered(conn: sqlite3.Connection, member_id: int, question: Question, gathered: Gathered) -> bool:
    content = gathered.content
    if question.action != gathered.kind or (question.due_on, question.owner, question.assignee) != (None, None, None):
        return False
    if gathered.for_both and gathered.kind != "thoughts":
        return False
    if content is not None:
        if not _fits(content, _GATHERED[gathered.kind]) or not content:
            return False
        try:
            content = _in_form(content)
        except EntryError:
            return False
    # `astuple` goes all the way down: lists of lists of numbers, days and words
    plain = astuple(replace(gathered, content=content))[1]
    whole = {_FOR_BOTH: plain} if gathered.for_both else plain
    stored = None if content is None else json.dumps(whole, default=_iso_text, ensure_ascii=False)
    with _transaction(conn):
        _drop_questions(conn, member_id)
        conn.execute(
            "INSERT INTO gathered (member_id, kind, asked_at, content) VALUES (?, ?, ?, ?)",
            (member_id, gathered.kind, question.asked_at, stored),
        )
    return True


def _iso_text(value: date | time) -> str:
    return value.isoformat()


def _in_form(content: Any) -> Any:
    """The same with its texts as they are stored later, and so as they are shown. `EntryError`: one does not fit."""
    if isinstance(content, tuple) and isinstance(content[0], str):
        return tuple(_text(text, 200) for text in content)
    spans = [content] if isinstance(content, Journey) else []
    if isinstance(content, Care):
        spans = [section for one in content.closings for section in one.sections]
    if isinstance(content, Entering):
        return replace(content, title=_text(content.title, 100))
    if any(span.last_on < span.first_on for span in spans):  # the yes could only fail
        raise EntryError from None
    if not isinstance(content, Care):
        return content

    def who(text: str | None) -> str | None:
        return None if text is None else _text(text, 60)

    closings = tuple(
        Closing(_text(one.name, 100), tuple(replace(s, who=who(s.who)) for s in one.sections))
        for one in content.closings
    )
    return Care(closings, tuple(replace(day, who=who(day.who)) for day in content.days))


def _unpacked(value: Any, hint: Any) -> Any:
    """What `astuple` and `json` have made of a value of this type, as it was."""
    parts = get_args(hint)
    if get_origin(hint) in (Union, UnionType):
        return None if value is None else _unpacked(value, parts[0])
    if get_origin(hint) is tuple:
        return tuple(_unpacked(one, parts[0]) for one in value)
    if is_dataclass(hint) and isinstance(hint, type):
        hints = get_type_hints(hint)
        return hint(*(_unpacked(one, hints[f.name]) for one, f in zip(value, fields(hint), strict=True)))
    return hint.fromisoformat(value) if hint in (date, time) else value


def _to_gathered(row: tuple[Any, ...]) -> Question:
    """A damaged content reads like one whose time is over: no yes reaches it, and no message fails because of it."""
    kind, asked_at, stored = row
    content, for_both = None, False
    if stored is not None:
        with suppress(ValueError, TypeError, RecursionError):
            plain = json.loads(stored)
            for_both = kind == "thoughts" and isinstance(plain, dict)
            read = _unpacked(plain.get(_FOR_BOTH) if for_both else plain, _GATHERED[kind])
            content = read if _fits(read, _GATHERED[kind]) else None
    return Question(kind, asked_at, gathered=Gathered(kind, content, for_both))


def clear_gathered(conn: sqlite3.Connection, before: int) -> None:
    """Nobody can say yes to these any more, so what they are about goes. That there was one stays, for a late yes."""
    conn.execute("UPDATE gathered SET content = NULL WHERE content IS NOT NULL AND asked_at < ?", (before,))


def drop_talks(conn: sqlite3.Connection) -> None:
    """What Claude has proposed to any parent. Its words leave the file with the next `scrub`."""
    with _transaction(conn):
        if conn.execute("DELETE FROM gathered WHERE kind = 'talk'").rowcount:
            _mark_scrub(conn)


def take_question(conn: sqlite3.Connection, member_id: int) -> Question | None:
    """Read and consume the member's question."""
    if options := conn.execute(_OPTIONS, (member_id,)).fetchall():
        conn.execute("DELETE FROM choice WHERE member_id = ?", (member_id,))
        return _to_choice(options)
    several = conn.execute(
        "DELETE FROM gathered WHERE member_id = ? RETURNING kind, asked_at, content", (member_id,)
    ).fetchall()
    if several:
        return _to_gathered(several[0])
    rows = conn.execute(
        "DELETE FROM question WHERE member_id = ? RETURNING action, asked_at, entry_id, step_id, reminder_id, "
        "new_due, new_owner, new_member",
        (member_id,),
    ).fetchall()
    return _to_question(rows[0]) if rows else None


def waiting_question(conn: sqlite3.Connection, member_id: int) -> Question | None:
    """Read the member's question and leave it where it is."""
    if options := conn.execute(_OPTIONS, (member_id,)).fetchall():
        return _to_choice(options)
    several = conn.execute("SELECT kind, asked_at, content FROM gathered WHERE member_id = ?", (member_id,)).fetchone()
    if several is not None:
        return _to_gathered(several)
    row = conn.execute(
        "SELECT action, asked_at, entry_id, step_id, reminder_id, new_due, new_owner, new_member "
        "FROM question WHERE member_id = ?",
        (member_id,),
    ).fetchone()
    return None if row is None else _to_question(row)


def _to_question(row: tuple[Any, ...]) -> Question:
    action, asked_at, entry_id, step_id, reminder_id, due_on, owner, assignee = row
    return Question(action, asked_at, entry_id, step_id, reminder_id, _to_day(due_on), owner, assignee)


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
            was_foreign=marker(conn, f"foreign-{entry_id}") is not None,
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
    return tuple(_names(conn).values())


def _names(conn: sqlite3.Connection) -> dict[int, Name]:
    """The same list with the number of each entry."""
    rows = conn.execute(
        "SELECT e.id, f.kind, f.name, f.nicknames, f.role, f.born_on FROM fact f JOIN entry e ON e.id = f.entry_id "
        "WHERE e.status IN ('proposed', 'active') AND f.kind <> 'circumstance' ORDER BY e.id"
    )
    return {n: Name(kind, name, _to_lines(nicks), role, _to_day(born)) for n, kind, name, nicks, role, born in rows}


def plain_words(conn: sqlite3.Connection, viewer: Viewer) -> tuple[str, ...]:
    """The words confirmed as ordinary, for a text of this viewer: a private yes counts for its creator only.

    One a parent has called a name is not among them, whoever else confirmed it, and in private too.
    """
    called = {leakcheck.fold(word) for word in called_names(conn)}
    words = (label(found.content) for found in entries(conn, viewer, "word", "active"))
    return tuple(word for word in words if leakcheck.fold(word) not in called)


def called_names(conn: sqlite3.Connection) -> tuple[str, ...]:
    """The words a parent has called a name ("nein" to the question whether it is an ordinary word)."""
    rows = conn.execute(
        "SELECT w.word FROM word w JOIN entry e ON e.id = w.entry_id WHERE e.status = 'rejected' ORDER BY e.id"
    )
    return tuple(row[0] for row in rows)


def lists_intact(conn: sqlite3.Connection) -> bool:
    """False if a damaged row would drop out of the lists for the filter without an error.

    That is an entry without its fact or word (or the other way round), an unknown status, a fact or word that is
    "done" (only a plan can be), and a circumstance with the details of a name.
    """
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM entry e LEFT JOIN fact f ON f.entry_id = e.id LEFT JOIN word w "
        "ON w.entry_id = e.id WHERE e.status NOT IN ('proposed', 'active', 'done', 'rejected') "
        "OR e.status = 'done' AND e.kind IN ('fact', 'word') "
        "OR (e.kind = 'fact') <> (f.entry_id IS NOT NULL) OR (e.kind = 'word') <> (w.entry_id IS NOT NULL)) "
        "OR EXISTS (SELECT 1 FROM fact WHERE entry_id NOT IN (SELECT id FROM entry) "
        "OR kind = 'circumstance' AND (role IS NOT NULL OR nicknames IS NOT NULL OR born_on IS NOT NULL)) "
        "OR EXISTS (SELECT 1 FROM word WHERE entry_id NOT IN (SELECT id FROM entry))"
    ).fetchone()
    return not row[0]


def own_texts(conn: sqlite3.Connection, viewer: Viewer) -> dict[tuple[int, str], tuple[str, ...]]:
    """(plan, text) -> the words in it that Claude wrote itself, as the filter folds them. Only plans of this viewer.

    A text that does not stand here letter for letter was typed or changed by a parent, or moss cannot tell.
    """
    rows = conn.execute(
        "SELECT o.entry_id, CAST(o.text AS BLOB), CAST(o.words AS BLOB) FROM own_text o "
        "JOIN entry e ON e.id = o.entry_id WHERE e.private = 0 OR e.created_by = ?",
        (viewer,),
    )
    # read as bytes, so that a damaged row is a ValueError like any other
    return {(number, text.decode()): tuple(words.decode().split()) for number, text, words in rows}


def hidden_values(conn: sqlite3.Connection, viewer: Viewer) -> dict[int, tuple[privacy.Hidden, ...]]:
    """Plan -> what the filter hid when it was made. In all its texts, also changed ones, this stays hidden.

    Only plans of this viewer. A plan nobody made with Claude, or that has nothing of the kind in it, is not here.
    """
    rows = conn.execute(
        "SELECT h.entry_id, CAST(h.kind AS BLOB), CAST(h.value AS BLOB) FROM hidden_value h "
        "JOIN entry e ON e.id = h.entry_id WHERE e.private = 0 OR e.created_by = ? ORDER BY 1, 2, 3",
        (viewer,),
    )
    found: dict[int, tuple[privacy.Hidden, ...]] = {}
    for number, kind, value in rows:  # read as bytes, as in `own_texts`
        found[number] = (*found.get(number, ()), (kind.decode(), value.decode()))
    return found


def mark_plan(
    conn: sqlite3.Connection,
    viewer: Viewer,
    number: int,
    words: Mapping[str, Collection[str]],
    sent: privacy.Filtered | None = None,
    order: str = "",
) -> None:
    """The one place that keeps both notes about a plan of Claude: which words of it may go back, and which never.

    `words`: text -> the words in it that Claude wrote itself. It takes the place of all such marks of this plan. Only
    its title, steps and questions can have one: the note is always typed by a parent. `sent`: the request the plan was
    made from. What was hidden there and stands in the plan, or in the `order` of the parents, is added to what was
    hidden in it before.
    """
    with _transaction(conn):
        found = entry(conn, viewer, number)
        plan = None if found is None else found.content
        if not isinstance(plan, Plan):
            raise EntryError from None
        conn.execute("DELETE FROM own_text WHERE entry_id = ?", (number,))
        if sent is not None:
            _hide(conn, number, privacy.hidden_in(sent, _texts(plan), _days(plan), order))
        for text in _markable(plan):
            if own := words.get(text):
                conn.execute("INSERT INTO own_text VALUES (?, ?, ?)", (number, text, " ".join(sorted(own))))


def _markable(content: Content) -> list[str]:
    if not isinstance(content, Plan):
        return []
    return sorted({content.title, *(step.text for step in content.steps), *content.questions})


def _texts(plan: Plan) -> list[str]:
    return [*_markable(plan), plan.occasion, plan.note or ""]


def _days(plan: Plan) -> list[date]:
    return [day for day in (plan.target_on, plan.end_on, *(step.due_on for step in plan.steps)) if day is not None]


def _hide(conn: sqlite3.Connection, number: int, values: Iterable[privacy.Hidden]) -> None:
    for kind, value in values:
        conn.execute("INSERT OR IGNORE INTO hidden_value VALUES (?, ?, ?)", (number, kind, value))


def _keep_marks(conn: sqlite3.Connection, old: int, new: int, content: Content) -> None:
    """A new version of a proposal keeps the marks of the texts that are the same in it, and hides what was hidden in
    the old one if it is still there, whoever has changed the text."""
    if isinstance(content, Plan):
        before = conn.execute("SELECT kind, value FROM hidden_value WHERE entry_id = ?", (old,)).fetchall()
        _hide(conn, new, privacy.still_hidden(before, _texts(content), _days(content)))
    for text in _markable(content):
        conn.execute(
            "INSERT INTO own_text SELECT ?, text, words FROM own_text WHERE entry_id = ? AND text = ?", (new, old, text)
        )


def own_reminders(conn: sqlite3.Connection, member_id: int) -> tuple[OwnReminder, ...]:
    rows = conn.execute(
        "SELECT id, text, due_at, done_at IS NOT NULL OR EXISTS (SELECT 1 FROM receipt x WHERE x.reminder_id = r.id), "
        "from_member, private FROM reminder r WHERE member_id = ? ORDER BY id",
        (member_id,),
    )
    return tuple(OwnReminder(n, text, due_at, bool(done), by, bool(own)) for n, text, due_at, done, by, own in rows)


def private_reminders(conn: sqlite3.Connection, member_id: int) -> set[str]:
    """The texts of those that this parent reads or has made, for the other one too, and that somebody wants to keep."""
    made = conn.execute("SELECT text FROM reminder WHERE from_member = ? AND private = 1", (member_id,))
    return {text for (text,) in made} | {one.text for one in own_reminders(conn, member_id) if one.private}


# ---- what moss sent on its own, and its markers ------------------------------------------------------------------


def claim_notice(
    conn: sqlite3.Connection, member_id: int, kind: NoticeKind, item: int, day: date, *, counts: bool, now: int
) -> bool:
    """Note a message of moss before it goes out. False: it is noted already and must not go out again.

    `item` is the number of the step or rhythm, 0 for a briefing. `counts`: it is one of the three a day.
    """
    with _transaction(conn):
        cur = conn.execute(
            "INSERT INTO notice (member_id, kind, item, day, counts, at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (member_id, kind, item, day) DO NOTHING",
            (member_id, kind, item, _day(day), counts, now),
        )
        return cur.rowcount == 1


def noted(conn: sqlite3.Connection, member_id: int, kind: NoticeKind, item: int, day: date) -> bool:
    """Has `claim_notice` noted this message already?"""
    row = conn.execute(
        "SELECT 1 FROM notice WHERE member_id = ? AND kind = ? AND item = ? AND day = ?",
        (member_id, kind, item, _day(day)),
    ).fetchone()
    return row is not None


def counted(conn: sqlite3.Connection, member_id: int, day: date) -> int:
    row = conn.execute(
        "SELECT count(*) FROM notice WHERE member_id = ? AND day = ? AND counts = 1", (member_id, _day(day))
    ).fetchone()
    return int(row[0])


def marker(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (_marker_key(key),)).fetchone()
    return None if row is None else row[0]


def set_marker(conn: sqlite3.Connection, key: str, value: str) -> None:
    """A fact about moss itself (a day, a count). Digits and hyphens only: no content can end up here."""
    if not isinstance(value, str) or _MARKER_VALUE.fullmatch(value) is None:
        raise EntryError from None
    conn.execute(
        "INSERT INTO app_meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (_marker_key(key), value),
    )


def clear_marker(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM app_meta WHERE key = ?", (_marker_key(key),))


def marks(conn: sqlite3.Connection, member_id: int, kind: Mark) -> dict[int, str]:
    """The values (days) of all markers `<kind>-<member>-<number>` of this member, by the number of the entry."""
    if not _fits(kind, Mark):
        raise EntryError from None
    rows = conn.execute("SELECT key, value FROM app_meta WHERE key GLOB ?", (f"{kind}-{member_id}-*",))
    return {int(key.rpartition("-")[2]): value for key, value in rows}


def set_told(conn: sqlite3.Connection, member_id: int, numbers: Iterable[int], day: date) -> None:
    """The appointments of several days this member knows of and that still run. Every other one is forgotten here."""
    with _transaction(conn):
        conn.execute("DELETE FROM app_meta WHERE key GLOB ?", (f"told-{member_id}-*",))
        for number in numbers:
            set_marker(conn, f"told-{member_id}-{number}", day.isoformat())


def checkup_marks(conn: sqlite3.Connection) -> frozenset[str]:
    """The markers of all forgotten check-ups: what `checkups.propose_due` takes as `forgotten`."""
    return frozenset(row[0] for row in conn.execute("SELECT key FROM app_meta WHERE key GLOB 'checkup-*'"))


def _marker_key(key: str) -> str:
    if not isinstance(key, str) or _MARKER_KEY.fullmatch(key) is None:
        raise EntryError from None
    return key
