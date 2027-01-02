"""What moss can change for a parent, as one table (part W13-1).

Claude answers a message with a text and with operations. Each row of `TABLE` is one of them for one kind of thing: the
values it needs, what has to be true of the thing, the functions of the store that carry it out, and the line the parent
reads before the yes. The schema of the run `gespraech`, the part of its instruction that lists the operations, and the
check of an answer are all made from this table (`schema`, `instruction`, `act_of`). The prompt file holds them printed,
because it may hold only constants; a test compares.

Nothing is changed here, and nothing here refers to a function that changes something: a row names it, and `calls`
returns the names with their arguments. Whoever has the yes carries them out, all of them in one transaction or none.
"""

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import astuple, dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any, Final, Literal
from zlib import crc32

from moss import (
    brain,
    chat_back,
    chat_match,
    chat_plans,
    keep,
    matching,
    memory,
    privacy,
    protocol,
    receipt,
    store,
    thinking,
)
from moss.cli_text import quote
from moss.memory import Entering, Gathered, Gone, Journey, Option, Plan
from moss.scheduler import TZ
from moss.visible import text_ok

DAYS_AHEAD: Final = 30  # so far the list has the appointments of the calendar
FIRST_APPOINTMENT: Final = 901  # parents see no number of an appointment; the filter takes letters for a name
AN_HOUR: Final = 60  # minutes of a new appointment if nobody has said how long
MAX_NEW: Final = 200  # characters of a reminder or a thought that Claude has written

Kind = brain.ListedKind
Who = Literal["me", "other", "both"]
WHO: Final[dict[str, Who]] = {"wer schreibt": "me", "anderer Elternteil": "other", "beide": "both"}
FIELDS: Final = ("tag", "bis", "zeit", "ende", "person", "text")
CHANGED: Final = "changed"  # the thing is not any more what it was when moss asked


# ---- the state ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Thing:
    """One thing this parent may change. `limit`: a step is never put off beyond this day. `at`: when a reminder comes.
    `owner`: who has a step, `plan`: the number of its plan. `gone`: how a thought is, for the one that forgets it.
    `listed` is what Claude may read of it; it does not count when two states are compared. `was_on`: the day an
    appointment has in the calendar."""

    kind: Kind
    number: int
    text: str
    day: date | None = None
    last: date | None = None
    limit: date | None = None
    at: time | None = None
    owner: Who | None = None
    plan: int | None = None
    is_waiting: bool = False
    gone: Gone | None = None
    was_on: date | None = None
    listed: brain.Listed | None = field(default=None, compare=False)


@dataclass(frozen=True, repr=False)
class Desk:
    """All that an operation of this parent needs to know. `other`: None if there is not exactly one other parent.
    `has_calendar`: moss can enter an appointment. `is_for_one`: the one question whether a text is a present, only for
    one parent (`protocol.only_for_one`) or to be kept quiet, for the list, a new text and the talk. `is_by_rule`: the
    same without what only the small model has kept here today: a parent may release that. `free`: numbers with
    three digits that lead to nothing open, also not to what this parent may not see."""

    me: int
    other: int | None
    my_name: str | None
    other_name: str
    now: int
    things: Mapping[tuple[Kind, int], Thing]
    family: tuple[Sequence[privacy.Name], Sequence[str]]
    hidden: tuple[privacy.Hidden, ...]
    has_calendar: bool
    is_for_one: Callable[[str], bool] = field(compare=False)
    is_by_rule: Callable[[str], bool] = field(compare=False)
    free: tuple[int, ...] = field(default=(), compare=False)

    @property
    def today(self) -> date:
        return datetime.fromtimestamp(self.now, TZ).date()

    @property
    def people(self) -> tuple[tuple[str, ...], ...]:
        """Of a relative the whole name ("Oma Hilde"), of the others the first one: they share the last."""
        return tuple(
            (one.name if one.rolle.casefold() not in ("kind", "elternteil") else one.name.split()[0], *one.spitznamen)
            for one in self.family[0]
            if one.art.casefold() == "person"
        )


def desk(conn: sqlite3.Connection, member_id: int, now: int, *, offered: tuple[str, ...] = ()) -> Desk:
    """Everything open that this parent may see and that may go out. What is private, about health or a present is not
    in it, so no number leads there. `offered`: see `protocol.only_for_one`. Raises `brain.Damaged` or a `ValueError`
    for a damaged row."""
    found, family, listed, hidden = chat_match.for_claude(conn, member_id, now, is_talk=True)
    other = keep.other_parent(conn, member_id)
    names = {parent.id: parent.name for parent in chat_plans._parents(conn, member_id)}
    today, is_private = (
        datetime.fromtimestamp(now, TZ).date(),
        protocol.only_for_one(conn, member_id, now, offered=offered),
    )
    is_private_by_rule = protocol.only_for_one(conn, member_id, now, offered=offered, by_rule=True)

    def is_for_one(text: str) -> bool:
        return is_private(text) or chat_plans.is_to_keep(text)

    def is_by_rule(text: str) -> bool:
        return is_private_by_rule(text) or chat_plans.is_to_keep(text)

    things = [*_of_the_list(conn, member_id, now, other, found, listed), *_entries(conn, member_id, now)]
    things += [*_others(conn, member_id, today, names), *_appointments(conn, today, family[0])]
    kept = {}
    unused, over = memory.free_numbers(conn, now)
    numbers = iter((*sorted(unused, key=lambda n: (n < FIRST_APPOINTMENT, n)), *over))
    given = set[int]()
    for one in things:
        told = one.listed and (replace(one.listed, text=one.text) if one.kind == "absence" else one.listed)
        if one.listed and told and _may_be_told(told, family[0], is_for_one):  # an absence without its days
            number = next(numbers, one.number) if one.kind == "appointment" else one.number
            given |= {number} if one.kind == "appointment" else set()
            kept[one.kind, one.number] = replace(one, listed=replace(one.listed, number=str(number)))
    return Desk(
        member_id,
        other,
        names.get(member_id),
        chat_back.name_of(conn, member_id, other),
        now,
        kept,
        family,
        hidden,
        store.target_calendar(conn) is not None,
        is_for_one,
        is_by_rule,
        tuple(n for n in (*reversed(unused), *reversed(over)) if n not in given),
    )


def _may_be_told(one: brain.Listed, names: Sequence[privacy.Name], is_for_one: Callable[[str], bool]) -> bool:
    if one.private or one.health or chat_match._tells_an_age(one.text):
        return False
    if is_for_one(one.text) or is_for_one(one.title):
        return False
    return not thinking.is_a_present([one.text, one.title], names)


def _of_the_list(
    conn: sqlite3.Connection,
    member_id: int,
    now: int,
    other: int | None,
    found: Sequence[chat_match._Thing],
    listed: Sequence[brain.Listed],
) -> Iterable[Thing]:
    """Steps, reminders, stocks and rhythms, as the second look at a message reads them."""
    last = receipt.last_text(conn, member_id, now, unasked=True)
    in_a_briefing = last is not None and last.kind in ("daily", "weekly")  # that is not answered with "erledigt"
    for one, told in zip(found, listed, strict=True):
        told = replace(told, named="") if in_a_briefing else told
        limit, at, owner = None, None, None
        if one.kind == "step":
            step = memory.find_step(conn, member_id, one.number)
            limit = None if step is None else memory.last_day(step[1])
            owner = _who(one.owner, member_id, other)
        elif one.kind == "alarm":
            at = datetime.fromtimestamp(one.due_at, TZ).time()
            told = replace(told, state=f"um {at:%H:%M} Uhr")
        yield Thing(
            one.kind,
            one.number,
            one.text,
            None if one.kind == "stock" else one.day,
            limit=limit,
            at=at,
            owner=owner,
            plan=one.plan,
            is_waiting=one.is_waiting,
            listed=told,
        )


def _who(member: int | None, me: int, other: int | None) -> Who | None:
    return "me" if member == me else "other" if member is not None and member == other else None


def _entries(conn: sqlite3.Connection, member_id: int, now: int) -> Iterable[Thing]:
    """Running plans, and the proposals this parent has read and can still answer."""
    for entry in memory.entries(conn, member_id, "plan", "active"):
        if isinstance(plan := entry.content, Plan):
            listed = brain.Listed("plan", plan.title, plan.target_on, private=entry.private, health=entry.health)
            yield Thing("plan", entry.id, plan.title, plan.target_on, memory.last_day(plan), listed=listed)
    for entry in chat_plans.waiting(conn, member_id, now):
        if entry.kind != "fact":  # a fact about somebody stays here
            text, day = memory.label(entry.content), None
            if isinstance(entry.content, Plan):
                day = entry.content.target_on
            listed = brain.Listed("proposal", text, day, private=entry.private, health=entry.health)
            yield Thing("proposal", entry.id, text, day, listed=listed)


def _others(conn: sqlite3.Connection, member_id: int, today: date, names: Mapping[int, str | None]) -> Iterable[Thing]:
    """Thoughts that both read, and who is away. A thought of one parent alone never goes out, a report waits for
    nothing."""
    for one in keep.thoughts(conn, member_id):
        if one.is_shared and not one.is_report:
            gone = Gone("thought", one.number, one.state, one.month)
            yield Thing("thought", one.number, one.text, gone=gone, listed=brain.Listed("thought", one.text))
    for away in keep.absences(conn, member_id, today, date.max):
        if (name := names.get(away.member_id)) is None:
            continue
        days = " bis ".join(brain._day_text(day) for day in dict.fromkeys((away.first_on, away.last_on)))
        yield Thing(
            "absence",
            away.number,
            f"{name} ist weg",
            away.first_on,
            away.last_on,
            owner="me" if away.member_id == member_id else "other",
            gone=Gone("absence", away.number),
            listed=brain.Listed("absence", f"{name} ist weg, {days}"),
        )


def _appointments(conn: sqlite3.Connection, today: date, names: Sequence[privacy.Name]) -> Iterable[Thing]:
    """What both parents read in a calendar and the runs that think may be told of (`thinking.shared_calendar`), as a
    parent has corrected it. What one of them has alone never goes out."""
    said = keep.said_dates(conn, memory.SHARED)
    for one in thinking.shared_calendar(conn, today):
        end = one.last_day or one.day
        if end < today or one.day > today + timedelta(days=DAYS_AHEAD):
            continue
        if privacy.is_health(one.title, names):
            continue
        was_on = next((it.old_on for it in said if (it.title, it.new_on) == (one.title, one.day)), one.day)
        until = "" if end == one.day else f"bis {brain._day_text(end)}"
        state = until if one.at is None else f"um {one.at:%H:%M} Uhr" + (f" {until}" if until else "")
        yield Thing(
            "appointment",
            crc32(repr((one.title, one.day, end, one.at)).encode()),
            one.title,
            one.day,
            end,
            at=one.at,
            was_on=was_on,
            listed=brain.Listed("appointment", " ".join(one.title.split()), one.day, state=state),
        )


# ---- one operation -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Act:
    """One operation with its values, checked. `thing` is as it was then: `calls` compares it at the yes."""

    name: str
    thing: Thing | None = None
    day: date | None = None
    last: date | None = None
    at: time | None = None
    until: time | None = None
    who: Who | None = None
    text: str = ""


@dataclass(frozen=True, repr=False)
class Call:
    """A function of the store, as `module.function`, and what it gets behind the connection. `is_needed`: if it does
    not work (`worked`), nothing of the whole proposal is done. `of`: the place of its operation in the proposal."""

    store: str
    values: tuple[Any, ...]
    named: Mapping[str, Any] = field(default_factory=dict)
    is_needed: bool = True
    of: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Row:
    """`needs` and `may`: the fields of an answer it must and may have. `fault`: why it cannot be done with this thing,
    None if it can. `fill`: what is not said and has a usual value. `ends`: nothing else can be proposed for the same
    thing. `store`: every function `calls` may name."""

    name: str
    kind: Kind | None
    store: tuple[str, ...]
    calls: Callable[[Act, Desk], tuple[Call, ...]]
    line: Callable[[Act, Desk], str]
    needs: tuple[str, ...] = ()
    may: tuple[str, ...] = ()
    fault: Callable[[Act, Desk], str | None] = lambda act, desk: None
    fill: Callable[[Act, Desk], Act] = lambda act, desk: act
    ends: bool = False


def _number(act: Act) -> int:
    assert act.thing is not None  # noqa: S101 - `act_of` has looked: the row has a kind
    return act.thing.number


def _name(act: Act, desk: Desk) -> str:
    """With its plan, day and time if something else of this parent has the same words: the line is all they read."""
    if act.thing is None:
        return quote(act.text)
    if not (twins := namesakes(act.thing, desk)):
        return quote(act.thing.text)
    which = _which(act.thing, desk)
    if act.thing.kind not in ("proposal", "appointment") and which in [_which(one, desk) for one in twins]:
        which = f"{which}, Nummer {act.thing.number}".removeprefix(", ")
    return f"{quote(act.thing.text)} ({which})" if which else quote(act.thing.text)


def namesakes(thing: Thing, desk: Desk) -> list[Thing]:
    """What else is open for this parent and has the same words."""
    mine, said = (thing.kind, thing.number), thing.text.casefold()
    return [one for key, one in desk.things.items() if key != mine and one.text.casefold() == said]


# What takes a thing away. Of two with the same words the wrong one would be gone
ENDING: Final = ({"erledigt"}, {"streichen", "ablehnen"})


def taken_for(act: Act, desk: Desk) -> list[Thing]:
    """What this operation could mean instead, if it takes a thing away. A reminder of a step is no second one: it is
    about the same."""
    ends = next((names for names in ENDING if act.name in names), None)
    if act.thing is None or ends is None:
        return []
    is_alarm = act.thing.kind == "alarm"
    return [
        one
        for one in namesakes(act.thing, desk)
        if (one.kind == "alarm") is is_alarm and any((name, one.kind) in ROWS for name in ends)
    ]


def names_apart(things: Iterable[Thing], desk: Desk) -> list[str]:
    """Each with its plan, its day and its time."""
    return list(dict.fromkeys(_name(Act("", one), desk) for one in things))


def _which(thing: Thing, desk: Desk) -> str:
    title = "" if thing.kind != "step" or thing.listed is None else thing.listed.title
    return ", ".join(
        filter(
            None,
            (
                "Erinnerung" if thing.kind == "alarm" else title,
                "" if thing.day is None else _day(thing.day, desk),
                "" if thing.at is None else f"{thing.at:%H:%M} Uhr",
            ),
        )
    )


def _option(act: Act, desk: Desk, action: memory.OptionAction, **values: Any) -> Call:
    kind = None if act.thing is None else act.thing.kind
    key = {"step": "step_id", "alarm": "reminder_id"}.get(kind or "", "entry_id")
    return Call("keep.carry_out_options", (desk.me, (Option(action, **{key: _number(act)}, **values),), desk.now))


def _gathered(act: Act, desk: Desk, kind: memory.GatheredKind, content: Any) -> tuple[Call, ...]:
    return (Call("keep.carry_out", (desk.me, Gathered(kind, content), desk.now)),)


def _told(act: Act, desk: Desk, what: Literal["done", "assigned", "moved"]) -> tuple[Call, ...]:
    """The other parent reads what became of a step that was theirs, or is now."""
    is_theirs = act.who in ("other", "both") or (act.thing is not None and act.thing.owner == "other")
    return (Call("keep.report", (desk.me, _number(act), what, desk.now), is_needed=False),) if is_theirs else ()


def _with_option(
    action: memory.OptionAction, *, with_day: bool = False, **fixed: Any
) -> Callable[[Act, Desk], tuple[Call, ...]]:
    return lambda act, desk: (_option(act, desk, action, **({"due_on": act.day} if with_day else {}), **fixed),)


def _step_done(act: Act, desk: Desk) -> tuple[Call, ...]:
    return (_option(act, desk, "done"), *_told(act, desk, "done"))


def _hand_step(act: Act, desk: Desk) -> tuple[Call, ...]:
    if act.who == "both":
        both = Call("memory.change_step", (desk.me, _number(act), "assign", desk.now), {"owner": "both"})
        return (both, *_told(act, desk, "assigned"))
    return (_option(act, desk, "take" if act.who == "me" else "give"), *_told(act, desk, "assigned"))


def _move_step(act: Act, desk: Desk) -> tuple[Call, ...]:
    return (_option(act, desk, "move", due_on=act.day), *_told(act, desk, "moved"))


def _same_alarms(act: Act, desk: Desk) -> list[Thing]:
    """The reminders about what is done or ordered now: they have nothing left to say."""
    if act.thing is None or (act.name, act.thing.kind) not in _ENDS_AN_ALARM:
        return []
    return [
        one
        for one in desk.things.values()
        if one.kind == "alarm" and matching.is_same_thing(act.thing.text, one.text, desk.people)
    ]


_ENDS_AN_ALARM: Final = {("erledigt", "step"), ("bestellt", "stock"), ("wieder da", "stock")}


def _with_alarms(act: Act, desk: Desk) -> str:
    return ", die Erinnerung daran auch" if _same_alarms(act, desk) else ""


def _moved_alarm(act: Act) -> tuple[date, time]:
    """What is not said stays as it was."""
    assert act.thing is not None and act.thing.day is not None and act.thing.at is not None  # noqa: S101 - a reminder
    return act.day or act.thing.day, act.at or act.thing.at


def _is_over(day: date, at: time, desk: Desk) -> bool:
    return datetime.combine(day, at, TZ).timestamp() <= desk.now


def _move_plan(act: Act, desk: Desk) -> tuple[Call, ...]:
    assert act.thing is not None and act.thing.day is not None and act.day is not None  # noqa: S101 - `needs`
    return (Call("keep.take_plan", (desk.me, _number(act), (act.day - act.thing.day).days, desk.now)),)


def _remind(act: Act, desk: Desk) -> tuple[Call, ...]:
    assert act.day is not None and act.at is not None  # noqa: S101 - `needs`
    at = datetime.combine(act.day, act.at, TZ)
    mine = Call("scheduler.add_reminder", (desk.me, act.text, at))
    theirs = Call("keep.remind_other", (desk.me, act.text, int(at.timestamp()), desk.now))
    return {"me": (mine,), "other": (theirs,), "both": (mine, theirs)}[act.who or "me"]


def _go_away(act: Act, desk: Desk) -> tuple[Call, ...]:
    assert act.day is not None  # noqa: S101 - `needs`
    other = () if desk.other is None else (desk.other,)
    who = {"me": (), "other": other, "both": (desk.me, *other)}[act.who or "me"]
    olds = tuple(replaced([act], desk))
    return _gathered(act, desk, "away", Journey(act.day, act.last or act.day, who=who, instead=olds))


def _let_go(act: Act, desk: Desk) -> tuple[Call, ...]:
    assert act.thing is not None  # noqa: S101 - the row has a kind
    return _gathered(act, desk, "forget", act.thing.gone)


def _say_date(act: Act, desk: Desk) -> tuple[Call, ...]:
    """moss notes what a parent says of it. The calendar itself only the parents change."""
    assert act.thing is not None  # noqa: S101 - the row has a kind
    said = {"new_on": act.day, "new_at": act.at if act.day is None else act.at or act.thing.at}
    return (Call("keep.say_date", (desk.me, act.thing.text, act.thing.was_on, desk.now), said),)


def _minutes(act: Act) -> int:
    if act.at is None or act.until is None:
        return AN_HOUR
    return (act.until.hour - act.at.hour) * 60 + act.until.minute - act.at.minute


def _enter(act: Act, desk: Desk) -> tuple[Call, ...]:
    assert act.day is not None  # noqa: S101 - `needs`
    at = None if act.at is None else f"{act.at:%H:%M}"
    new = Entering(act.text, act.day, at, None if at is None else _minutes(act), stays_here=False)
    return _gathered(act, desk, "enter", new)


def _enter_line(act: Act, desk: Desk) -> str:
    until = "" if act.until is None else f" bis {act.until:%H:%M}"
    when = "ganztägig" if act.at is None else f"{act.at:%H:%M}{until} Uhr"
    where = "den Kalender" if desk.other is None else "euren Kalender, ihr seht es beide"
    return f"{quote(act.text)} kommt in {where}: {_day(act.day, desk)}, {when}"


def _enter_fault(act: Act, desk: Desk) -> str | None:
    if not desk.has_calendar:
        return "no calendar"
    if act.until is not None and (act.at is None or _minutes(act) <= 0):
        return "ends before it begins"
    if act.day is not None and act.at is not None and _is_over(act.day, act.at, desk):
        return "over"
    if desk.is_for_one(act.text):
        return "both read the calendar"
    there = [one for one in desk.things.values() if one.kind == "appointment" and one.day == act.day]
    is_there = any(
        one.text.casefold() == act.text.casefold() and (None in (one.at, act.at) or one.at == act.at) for one in there
    )
    return "there already" if is_there else None


def _day(day: date | None, desk: Desk) -> str:
    assert day is not None  # noqa: S101 - `needs`
    return chat_plans.day_words(day, desk.today)


def _on(day: date | None, desk: Desk) -> str:
    return f"am {_day(day, desk)}"


def _whom(act: Act, desk: Desk) -> str:
    return {"me": "du", "other": desk.other_name, "both": "ihr beide"}[act.who or "me"]


def _moved_line(act: Act, desk: Desk) -> str:
    """With the old day, always: a course has the same words every week."""
    at = "" if act.at is None else f" um {act.at:%H:%M} Uhr"
    old = act.thing.day if act.thing else None
    was = _day(old, desk)
    if act.day == old:
        return f"{_name(act, desk)} am {was} ist jetzt{at}{_IN_THE_CALENDAR}"
    return f"{_name(act, desk)} vom {was} ist jetzt {_on(act.day, desk)}{at}{_IN_THE_CALENDAR}"


def _alarm_line(act: Act, desk: Desk) -> str:
    day, at = _moved_alarm(act)
    return f"{_name(act, desk)} kommt {_on(day, desk)} um {at:%H:%M} Uhr"


def _remind_line(act: Act, desk: Desk) -> str:
    whom = {"me": "dich", "other": desk.other_name, "both": "euch beide"}[act.who or "me"]
    return f"Ich erinnere {whom} {_on(act.day, desk)} um {act.at:%H:%M} Uhr: {quote(act.text)}"


def _away_line(act: Act, desk: Desk) -> str:
    until = "" if act.last in (None, act.day) else f" bis {_day(act.last, desk)}"
    is_away = {"me": "Du bist", "other": f"{desk.other_name} ist", "both": "Ihr beide seid"}[act.who or "me"]
    return f"{is_away} weg: {_day(act.day, desk)}{until}"


def _beyond_the_plan(act: Act, desk: Desk) -> str | None:
    limit = None if act.thing is None else act.thing.limit
    return "behind the plan" if limit is None or act.day is None or act.day > limit else None


def _add_step(act: Act, desk: Desk) -> tuple[Call, ...]:
    """Without a day it gets that of the plan, as a suggestion: the store holds no step without one."""
    assert act.thing is not None  # noqa: S101 - the row has a kind
    who = {"me": ("member", desk.me), "other": ("member", desk.other), "both": ("both", None), None: ("open", None)}
    owner, assignee = who[act.who]
    named = {"due_on": act.day, "owner": owner, "assignee": assignee}
    return (Call("memory.add_step", (desk.me, _number(act), act.text, desk.now), named),)


def _add_line(act: Act, desk: Desk) -> str:
    plan = act.thing
    day = act.day or (None if plan is None else plan.last if plan.day and plan.day < desk.today else plan.day)
    whose = "" if act.who is None else f", das {'machst' if act.who == 'me' else 'macht'} {_whom(act, desk)}"
    return f"Neu bei {_name(act, desk)}: {quote(act.text)}, bis {_day(day, desk)}{whose}"


def _add_fault(act: Act, desk: Desk) -> str | None:
    if act.thing is None or (act.day is not None and (act.thing.last is None or act.day > act.thing.last)):
        return "behind the plan"
    if desk.is_for_one(act.text) or desk.is_for_one(f"{act.thing.text} {act.text}"):
        return "both read the plan"
    return _needs_the_other(act, desk)


def _needs_the_other(act: Act, desk: Desk) -> str | None:
    return "nobody else" if act.who in ("other", "both") and desk.other is None else None


def _alarm_fault(act: Act, desk: Desk) -> str | None:
    if act.day is None and act.at is None:
        return "without zeit"
    return "over" if _is_over(*_moved_alarm(act), desk) else None


REMINDED_AT: Final = time(8)


def _usual_time(act: Act, desk: Desk) -> Act:
    """A reminder for a day comes in the morning. If that is over today, only the parent knows when."""
    if act.at is not None or act.day is None or _is_over(act.day, REMINDED_AT, desk):
        return act
    return replace(act, at=REMINDED_AT)


def _remind_fault(act: Act, desk: Desk) -> str | None:
    if act.at is None:
        return "without zeit"
    if act.day is not None and _is_over(act.day, act.at, desk):
        return "over"
    return _needs_the_other(act, desk)


def _on_its_day(act: Act, desk: Desk) -> Act:
    """The day of the thing itself. A rhythm is marked for the one that has come, or the next one."""
    return act if act.day is not None or act.thing is None else replace(act, day=act.thing.day)


def says_nothing_new(act: Act) -> bool:
    """It would be moved to where it is already."""
    was = act.thing
    return was is not None and (act.day or was.day, act.at or was.at) == (was.day, was.at)


def _wait_until(act: Act, desk: Desk) -> Act:
    """As `chat_match` asks: in a week, but not later than a day after it is due."""
    due = desk.today if act.thing is None or act.thing.day is None else act.thing.day
    usual = max(desk.today + timedelta(days=1), min(desk.today + timedelta(days=7), due + timedelta(days=1)))
    return act if act.day is not None else replace(act, day=usual)


def _wait_fault(act: Act, desk: Desk) -> str | None:
    return "over" if act.day is None or act.day <= desk.today else None


def _does_not_wait(act: Act, desk: Desk) -> str | None:
    return None if act.thing is not None and act.thing.is_waiting else "does not wait"


def _hand_fault(act: Act, desk: Desk) -> str | None:
    is_theirs = act.thing is not None and act.thing.owner == act.who
    return "theirs already" if is_theirs else _needs_the_other(act, desk)


def _away_fault(act: Act, desk: Desk) -> str | None:
    if act.last is not None and act.day is not None and act.last < act.day:
        return "ends before it begins"
    return _needs_the_other(act, desk)


_OPTIONS: Final = ("keep.carry_out_options",)
_GONE: Final = ", zurück geht das nicht"
_STAYS: Final = ", zurücknehmen kann ich das nicht"  # nothing is deleted, but no command makes it as it was
_IN_THE_CALENDAR: Final = ", im Kalender bitte selbst ändern"
# What Claude reads of each operation. The kinds and the fields behind it come from the rows.
MEANS: Final[dict[str, str]] = {
    "erledigt": "Es ist getan.",
    "streichen": "Es ist nicht mehr nötig oder soll weg.",
    "verschieben": "Es kommt an einen anderen Tag oder zu einer anderen Uhrzeit. Offene Schritte rücken mit.",
    "übergeben": "Jemand übernimmt es.",
    "warten": "Es hängt an jemandem außerhalb der Familie. Am Tag in tag fragt das Programm nach.",
    "weiter": "Das Warten ist vorbei.",
    "bestellt": "Es ist bestellt, aber noch nicht da.",
    "wieder da": "Es ist wieder genug da.",
    "leer": "Es ist aufgebraucht.",
    "annehmen": "Der Vorschlag gilt.",
    "ablehnen": "Der Vorschlag fällt weg.",
    "behalten": "Der Gedanke bleibt stehen.",
    "erinnern": "Eine neue Erinnerung. person bekommt sie, ohne Angabe wer schreibt. Ohne zeit kommt sie um 08:00.",
    "merken": "Ein Gedanke ohne Tag, der nicht verloren gehen soll.",
    "abwesend": "Jemand ist weg, vom tag an und bis zum Tag in bis.",
    "ergänzen": "Ein neuer Schritt in einem Plan, der schon läuft. tag nur, wenn einer genannt ist.",
    "eintragen": "Ein neuer Termin an genau einem Tag, im Kalender, den beide lesen. Ohne zeit gilt er den ganzen Tag.",
    "mitdenken": "Etwas Neues, das mehrere Schritte braucht. Steht allein. Fehlt der Tag, fragt das Programm danach.",
}
THINK_ALONG: Final = "mitdenken"  # has no store of its own: it goes the way of "Soll ich da mitdenken?"

TABLE: Final[tuple[Row, ...]] = (
    Row(
        "erledigt",
        "step",
        (*_OPTIONS, "keep.report"),
        _step_done,
        lambda a, d: f"{_name(a, d)} ist erledigt{_with_alarms(a, d)}",
        ends=True,
    ),
    Row("erledigt", "alarm", _OPTIONS, _with_option("done"), lambda a, d: f"{_name(a, d)} ist erledigt", ends=True),
    Row(
        "erledigt",
        "rhythm",
        _OPTIONS,
        _with_option("did", with_day=True),
        lambda a, d: f"{_name(a, d)} ist erledigt, {_day(a.day, d)}",
        fault=lambda a, d: "without tag" if a.day is None else None,
        fill=_on_its_day,
        ends=True,
    ),
    Row("streichen", "step", _OPTIONS, _with_option("drop"), lambda a, d: f"{_name(a, d)} fällt weg", ends=True),
    Row(
        "streichen",
        "alarm",
        _OPTIONS,
        _with_option("done"),
        lambda a, d: f"Die Erinnerung {_name(a, d)} fällt weg",
        ends=True,
    ),
    *(
        Row(
            "streichen",
            kind,
            _OPTIONS,
            _with_option("forget"),
            lambda a, d, what=what: f"{what} {_name(a, d)} lösche ich{_GONE}",
            ends=True,
        )
        for kind, what in (("plan", "Den ganzen Plan"), ("stock", "Den Vorrat"), ("rhythm", "Das Regelmäßige"))
    ),
    *(
        Row(
            "streichen",
            kind,
            ("keep.carry_out",),
            _let_go,
            lambda a, d, what=what: f"{what} {_name(a, d)} lösche ich{_GONE}",
            ends=True,
        )
        for kind, what in (("thought", "Den Gedanken"), ("absence", "Den Eintrag"))
    ),
    Row(
        "streichen",
        "appointment",
        ("keep.say_date",),
        _say_date,
        lambda a, d: f"{_name(a, d)} {_on(a.thing.day if a.thing else None, d)} fällt aus{_IN_THE_CALENDAR}",
        ends=True,
    ),
    Row(
        "verschieben",
        "appointment",
        ("keep.say_date",),
        _say_date,
        _moved_line,
        may=("tag", "zeit"),
        fault=lambda a, d: "there already" if says_nothing_new(a) else None,
        fill=_on_its_day,
        ends=True,
    ),
    Row(
        "verschieben",
        "step",
        (*_OPTIONS, "keep.report"),
        _move_step,
        lambda a, d: f"{_name(a, d)} ist dann {_on(a.day, d)} dran",
        ("tag",),
        fault=_beyond_the_plan,
    ),
    Row(
        "verschieben",
        "alarm",
        _OPTIONS,
        lambda a, d: (_option(a, d, "move", due_on=_moved_alarm(a)[0], at=_moved_alarm(a)[1]),),
        _alarm_line,
        may=("tag", "zeit"),
        fault=_alarm_fault,
        ends=True,
    ),
    Row(
        "verschieben",
        "plan",
        ("keep.take_plan",),
        _move_plan,
        lambda a, d: (
            f"Der Plan {_name(a, d)} ist dann {_on(a.day, d)}, offene Schritte rücken mit, Fristen bleiben{_STAYS}"
        ),
        ("tag",),
    ),
    Row(
        "übergeben",
        "step",
        (*_OPTIONS, "memory.change_step", "keep.report"),
        _hand_step,
        lambda a, d: f"{_name(a, d)}: Das {'macht' if a.who != 'me' else 'machst'} {_whom(a, d)}",
        ("person",),
        fault=_hand_fault,
    ),
    Row(
        "übergeben",
        "alarm",
        _OPTIONS,
        lambda a, d: (_option(a, d, "give"),),
        lambda a, d: f"Die Erinnerung {_name(a, d)} geht an {d.other_name}",
        ("person",),
        fault=lambda a, d: (
            _needs_the_other(a, d)
            or ("only to the other" if a.who != "other" else None)
            or ("over" if _is_over(*_moved_alarm(a), d) else None)
        ),
        ends=True,
    ),
    Row(
        "warten",
        "step",
        _OPTIONS,
        _with_option("wait", with_day=True),
        lambda a, d: f"{_name(a, d)} wartet, ich frage {_on(a.day, d)} nach",
        may=("tag",),
        fault=_wait_fault,
        fill=_wait_until,
        ends=True,
    ),
    Row(
        "weiter",
        "step",
        ("keep.end_wait",),
        lambda a, d: (Call("keep.end_wait", (d.me, _number(a), d.now)),),
        lambda a, d: f"{_name(a, d)} wartet nicht mehr",
        fault=_does_not_wait,
    ),
    *(
        Row(
            name,
            "stock",
            _OPTIONS,
            _with_option("stock", state=state),
            lambda a, d, name=name: f"{_name(a, d)} ist {name}{_with_alarms(a, d)}",
            ends=True,
        )
        for name, state in (("bestellt", 1), ("wieder da", 2), ("leer", 3))
    ),
    Row(
        "annehmen",
        "proposal",
        ("memory.activate",),
        lambda a, d: (Call("memory.activate", (d.me, _number(a), d.now)),),
        lambda a, d: f"{_name(a, d)} ({_number(a)}) plane ich ein",
        ends=True,
    ),
    Row(
        "ablehnen",
        "proposal",
        ("memory.reject",),
        lambda a, d: (Call("memory.reject", (d.me, _number(a), d.now)),),
        lambda a, d: f"{_name(a, d)} ({_number(a)}) fällt weg{_STAYS}",
        ends=True,
    ),
    Row(
        "behalten",
        "thought",
        ("keep.keep_thought",),
        lambda a, d: (Call("keep.keep_thought", (d.me, _number(a))),),
        lambda a, d: f"Den Gedanken {_name(a, d)} behalte ich",
        ends=True,
    ),
    Row(
        "erinnern",
        None,
        ("scheduler.add_reminder", "keep.remind_other"),
        _remind,
        _remind_line,
        ("tag", "text"),
        ("zeit", "person"),
        _remind_fault,
        _usual_time,
    ),
    Row(
        "merken",
        None,
        ("keep.carry_out",),
        lambda a, d: _gathered(a, d, "thoughts", (a.text,)),
        lambda a, d: f"Ich merke mir {quote(a.text)}",
        ("text",),
    ),
    Row(
        "abwesend",
        None,
        ("keep.carry_out",),
        _go_away,
        _away_line,
        ("tag",),
        ("bis", "person"),
        _away_fault,
    ),
    Row(
        "eintragen",
        None,
        ("keep.carry_out",),
        _enter,
        _enter_line,
        ("tag", "text"),
        ("zeit", "ende"),
        _enter_fault,
    ),
    Row(
        "ergänzen",
        "plan",
        ("memory.add_step",),
        _add_step,
        _add_line,
        ("text",),
        ("tag", "person"),
        _add_fault,
    ),
    Row(THINK_ALONG, None, (), lambda a, d: (), lambda a, d: quote(a.text), ("text",), ("tag",)),
)
ROWS: Final = {(row.name, row.kind): row for row in TABLE}
NAMES: Final = tuple(dict.fromkeys(row.name for row in TABLE))


# ---- what comes out of the table ---------------------------------------------------------------------------------


def schema() -> dict[str, Any]:
    """The form of one answer. Strict: every field is there, and null if it is not needed."""
    text = {"type": "string"}
    maybe = {"type": ["string", "null"]}
    fields: dict[str, Any] = {"art": {"type": "string", "enum": list(NAMES)}, "sache": maybe}
    fields |= dict.fromkeys(FIELDS, maybe)
    # the API refuses an enum beside a list of types
    fields["person"] = {"anyOf": [{"type": "string", "enum": list(WHO)}, {"type": "null"}]}
    return _closed(
        {
            "antwort": text,
            "vorschlag": {"type": "array", "items": _closed(fields)},
            "offen": {"type": "array", "items": text},
        }
    )


def _closed(fields: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def instruction() -> str:
    """One line for each operation: what it means, for which things of the list, and with which fields."""
    lines = []
    for name in NAMES:
        rows = [row for row in TABLE if row.name == name]
        about = [(f"Für {brain._LABELS[row.kind]}" if row.kind else "Ohne sache") + _with_fields(row) for row in rows]
        lines.append(f"- {name}: {MEANS[name]} {', '.join(about).replace(', Für', ',')}.")
    return "\n".join(lines)


def _with_fields(row: Row) -> str:
    said = [f"braucht {' und '.join(row.needs)}"] if row.needs else []
    said += [f"kann {' und '.join(row.may)} haben"] if row.may else []
    return f" ({', '.join(said)})" if said else ""


def act_of(
    name: str,
    thing: Thing | None,
    values: Mapping[str, Any],
    desk: Desk,
) -> Act | str:
    """The operation with these values, or why it is none: `values` are the fields of an answer, already read as days,
    a time, a person and a text. What a row has no use for is left out."""
    row = ROWS.get((name, None if thing is None else thing.kind))
    if row is None:
        return "not for this thing"
    if missing := [one for one in row.needs if not values.get(one)]:
        return f"without {missing[0]}"
    used = {one: values.get(one) for one in (*row.needs, *row.may)}
    act = Act(
        name,
        thing,
        used.get("tag"),
        used.get("bis"),
        used.get("zeit"),
        used.get("ende"),
        used.get("person"),
        used.get("text") or "",
    )
    act = row.fill(act, desk)
    if any(day is not None and day < desk.today for day in (act.day, act.last)):
        return "over"
    if "text" in row.needs and (len(act.text) > MAX_NEW or not text_ok(act.text)):
        return "text"
    return row.fault(act, desk) or act


def misfit(act: Act, others: Iterable[Act]) -> str | None:
    """Why it cannot stand beside these: "twice" if it is one of them, else they exclude each other. One thing gets no
    two operations if one of them ends it, and no step has one beside the end of its plan."""
    for one in others:
        if act == one:
            return "twice"
        if act.thing is None or one.thing is None:
            continue
        is_same = (act.thing.kind, act.thing.number) == (one.thing.kind, one.thing.number)
        if is_same and (row_of(act).ends or row_of(one).ends or (act.name == one.name and not act.text)):
            return "beside another"
        for step, plan in ((act, one), (one, act)):
            if step.thing and plan.thing and plan.name == "streichen" and plan.thing.kind == "plan":
                if step.thing.plan == plan.thing.number:
                    return "beside another"
    return None


def _rank(act: Act) -> int:
    """What is new and what moves comes first, and last what ends something: a plan without an open step is over, and
    takes no new one."""
    if act.thing is None or act.name == "ergänzen":
        return 0
    return 3 if row_of(act).ends else 2 if act.thing.kind == "plan" else 1  # a step first: its named day stays


def row_of(act: Act) -> Row:
    return ROWS[act.name, None if act.thing is None else act.thing.kind]


def line(act: Act, desk: Desk) -> str:
    """What the parent reads before the yes."""
    return row_of(act).line(act, desk)


def replaced(acts: Iterable[Act], desk: Desk) -> dict[int, Act]:
    """Somebody is away, and a new absence of the same person has one of those days: it takes the place of the old one.
    By the number of the old one what is new."""
    return {
        one.number: act
        for act in acts
        if act.name == "abwesend" and act.day is not None
        for one in desk.things.values()
        if one.kind == "absence" and (act.who or "me") in (one.owner, "both") and one.day is not None
        if one.day <= (act.last or act.day) and act.day <= (one.last or one.day)
    }


def _stands_alone(act: Act, olds: Mapping[int, Act]) -> bool:
    return act.thing is None or act.thing.kind != "absence" or act.thing.number not in olds


def lines(acts: Sequence[Act], desk: Desk) -> tuple[str, ...]:
    """What the parent reads of all of them. An absence that is changed is one line and not two."""
    olds = replaced(acts, desk)
    found = []
    for act in acts:
        if not _stands_alone(act, olds):
            continue
        gone = [one.thing for one in acts if one.thing and not _stands_alone(one, olds)]
        was = [one for one in gone if olds[one.number] == act]
        days = [" bis ".join(_day(day, desk) for day in dict.fromkeys((one.day, one.last)) if day) for one in was]
        if act.who == "both":  # whose days go
            whose = ["du" if one.owner == "me" else desk.other_name for one in was]
            days = [f"{one} ({who})" for one, who in zip(days, whose, strict=True)]
        found.append(line(act, desk) + (f", statt bisher {' und '.join(days)}{_STAYS}" if days else ""))
    return tuple(found)


def has_final(acts: Sequence[Act], desk: Desk) -> bool:
    """Is one of them final? Not the old absence: the parent changes it and does not lose it."""
    olds = replaced(acts, desk)
    return any(is_final(act, desk) for act in acts if _stands_alone(act, olds))


def is_final(act: Act, desk: Desk) -> bool:
    """`zurück` does not help any more after it, and the line says so."""
    return line(act, desk).endswith(_GONE)


def calls(acts: Sequence[Act], desk: Desk) -> tuple[Call, ...] | str:
    """What has to be done for a yes to all of these, in the order that works, or `CHANGED`. `desk` is read
    anew at the yes, and before the first call: an operation may change what the next one is about."""
    for act in acts:
        if act.thing is not None and desk.things.get((act.thing.kind, act.thing.number)) != act.thing:
            return CHANGED
        if row_of(act).fault(act, desk) is not None:
            return CHANGED
    ordered = sorted(enumerate(acts), key=lambda one: _rank(one[1]))
    told = {act.thing.number for act in acts if act.thing is not None and act.thing.kind == "alarm"}
    # only an old absence that goes hands its note over, not one that has come meanwhile
    gone = {act.thing.number for act in acts if act.thing is not None and act.thing.kind == "absence"}
    seen = replace(
        desk, things={key: one for key, one in desk.things.items() if one.kind != "absence" or one.number in gone}
    )
    over = {one.number: one for act in acts for one in _same_alarms(act, desk) if one.number not in told}
    ends = [
        Call("keep.carry_out_options", (desk.me, (Option("done", reminder_id=n),), desk.now), is_needed=False)
        for n in over
    ]
    return (*(replace(call, of=n) for n, act in ordered for call in row_of(act).calls(act, seen)), *ends)


def pack(acts: Sequence[Act]) -> str:
    """For the store, until the yes. What Claude has read of a thing does not belong to it."""
    bare = [act if act.thing is None else replace(act, thing=replace(act.thing, listed=None)) for act in acts]
    return json.dumps([astuple(act) for act in bare], default=lambda value: value.isoformat(), ensure_ascii=False)


def unpack(stored: str) -> tuple[Act, ...]:
    """A `ValueError` or a `TypeError` for what no version of moss has written."""
    acts: tuple[Act, ...] = memory._unpacked(json.loads(stored), tuple[Act, ...])
    if not all((act.name, None if act.thing is None else act.thing.kind) in ROWS for act in acts):
        raise ValueError("an operation that is not in the table")
    return acts


# When did a function of the store do what it was asked for?
_WORKED: Final[dict[str, Callable[[Any], bool]]] = {
    "keep.carry_out_options": lambda done: all(one.outcome == "done" for one in done),
    "keep.carry_out": lambda done: not done.left,
    "keep.take_plan": lambda taken: taken is not None,
    "memory.activate": lambda done: done.outcome == "activated",
    "memory.reject": lambda done: done.outcome == "rejected",
    "memory.change_step": lambda done: done.outcome == "changed",
    "scheduler.add_reminder": lambda number: number > 0,  # else it raises
}


def worked(call: Call, result: Any) -> bool:
    """If this is false for a call that is needed, everything is taken back."""
    return not call.is_needed or bool(_WORKED.get(call.store, bool)(result))
