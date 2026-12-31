"""Plans whose date has moved in the calendar (part W7-2): "nimm 14 mit".

`calendar` notes what a reading has shown, `keep.moved` decides who may know of it. Here a parent reads it, once for
each new day, and takes the plan along.

- What stands in a calendar is only text: nothing moves without the command of a parent, and the command moves a plan
  only to a day this parent has read or typed. If the calendar says something else by then, moss says that first.
- With a typed day it moves every running plan this parent sees (part W8-2): the calendar may show the new day later,
  or never.
- An appointment that a parent has called moved (`chat_dates`) stands in the briefings of its new day too.
- All of it happens in one transaction, and with it goes what the calendars said: nobody moves the same plan twice.
- A number that is unknown, private to the other parent or not moved gets the same answer.
"""

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Final, NamedTuple

from moss import agenda, briefing, chat_forms, chat_known, chat_plans, keep, memory
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.chat_plans import NOTHING_CHANGED, day_words
from moss.cli_text import NOT_BACK_TEXT, quote
from moss.memory import Entry, Plan, Step
from moss.scheduler import TZ
from moss.structure import numbered

MOST_PLANS: Final = 3  # in a weekly briefing
MOST_CHARS: Final = 199  # `more.MOST_CHARS`: a longer line would lose its end, and that is the command
_TITLE: Final = 60  # characters of a title in a line, fewer if the line gets too long
_STEP: Final = 40
_DEADLINES: Final = 2  # named in a line, then "und 2 weitere"

HOW_TEXT: Final = "Das habe ich nicht verstanden, geändert ist nichts. Schreib jeden Plan einzeln, so: "
HOW_TEXT += "nimm {n} mit. Mit einem anderen Tag: nimm {n} mit auf …"
NOT_MOVED_TEXT: Final = "Unter {n} finde ich keinen verlegten Termin."


class _Taken(NamedTuple):
    """A plan that goes along, with its open steps."""

    entry: Entry
    plan: Plan
    steps: tuple[Step, ...]


def _short(text: str, most: int) -> str:
    return quote(text if len(text) <= most else f"{text[: most - 1].rstrip()}…")


def _group(conn: sqlite3.Connection, member_id: int, number: int) -> list[_Taken]:
    """The plan, and what extends it as far as this parent sees it and it is about the same day."""
    found = list[_Taken]()
    for entry in (memory.entry(conn, member_id, number), *memory.entries(conn, member_id, "plan", "active")):
        if entry is None or not isinstance(entry.content, Plan):
            continue
        plan = entry.content
        if not found or (
            memory.marker(conn, f"extends-{entry.id}") == str(number) and plan.target_on == found[0].plan.target_on
        ):
            found.append(_Taken(entry, plan, tuple(step for step in plan.steps if step.status == "open")))
    return found


def _deadlines(group: Sequence[_Taken]) -> list[Step]:
    return sorted((step for one in group for step in one.steps if step.due_fixed), key=lambda step: step.due_on)


# ---- what moss says ----------------------------------------------------------------------------------------------


def _lines(conn: sqlite3.Connection, member_id: int, number: int, text: str, today: date) -> list[str]:
    """Each of them is short enough for a weekly briefing, with its command. `text`: from `chat_plans.moved_texts`."""
    group = _group(conn, member_id, number)
    room = MOST_CHARS - len(f"„“ ({number}): {text}")
    lines = [f"{numbered(_short(group[0].plan.title, min(_TITLE, room)), number)}: {text}"]
    if text.endswith(" mit") and (fixed := _deadlines(group)):  # the new day is known
        named = [numbered(f"{_short(step.text, _STEP)}, {day_words(step.due_on, today)}", step.id) for step in fixed]
        more = f" und {len(named) - _DEADLINES} weitere" if len(named) > _DEADLINES else ""
        lines.append(f"Fristen bleiben stehen: {', '.join(named[:_DEADLINES])}{more}")
    return lines


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    first, last = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
    return _with(_news(conn, member_id, today, None), _on_new_days(conn, member_id, first, last, today))


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """Only what cannot wait: the old or the new day comes before the next weekly briefing. That one leaves it out."""
    news = _news(conn, member_id, today, today + timedelta(days=6 - today.weekday()))
    return _with(news, _on_new_days(conn, member_id, today, today, today))


def _with(news: Part | None, lines: Sequence[Line]) -> Part | None:
    if not lines:
        return news
    return Part(None, tuple(lines), sends=True) if news is None else replace(news, lines=(*lines, *news.lines))


def on_new_days(conn: sqlite3.Connection, member_id: int, first: date, last: date) -> list[keep.SaidDate]:
    """What a parent has said to be on one of these days now, as long as no calendar of this reader shows it there."""
    there = {(one.title, one.day) for one in briefing.appointments(conn, member_id, first, last)}
    found = {
        (one.title, one.old_on, one.new_on): one
        for one in keep.said_dates(conn, member_id)
        if one.new_on is not None and one.new_on != one.old_on and first <= one.new_on <= last
        if (one.title, one.new_on) not in there
    }
    return list(found.values())


def _on_new_days(conn: sqlite3.Connection, member_id: int, first: date, last: date, today: date) -> list[Line]:
    """Not if the old day is one of these as well: there it says where the appointment is now."""
    return [
        Line(
            f"Verlegt auf {day_words(one.new_on, today)}{'' if one.new_at is None else f', {one.new_at:%H:%M} Uhr'}: "
            f"{_short(one.title, _TITLE)}, vorher {day_words(one.old_on, today)}, "
            f"{chat_known.who_said(conn, member_id, one)}{_goes(conn, member_id, one, today)}"
        )
        for one in on_new_days(conn, member_id, first, last)
        if one.new_on is not None and not first <= one.old_on <= last
    ]


def _goes(conn: sqlite3.Connection, member_id: int, one: keep.SaidDate, today: date) -> str:
    says = chat_known.who_goes(conn, member_id, one.title, one.old_on, today, moved_to=one.new_on)
    return f"; {says}" if says else ""


def _news(conn: sqlite3.Connection, member_id: int, today: date, until: date | None) -> Part | None:
    """What this parent has not read yet. `until`: only if one of the two days is not after this one."""
    read, texts = memory.marks(conn, member_id, "moved"), chat_plans.moved_texts(conn, member_id, today)
    moved = keep.moved(conn, member_id, today)
    news = [number for number, (mark, _) in texts.items() if read.get(number) != mark]
    if until is not None:
        news = [n for n in news if min(moved[n].new_on or moved[n].old_on, moved[n].old_on) <= until]
    lines = list[Line]()
    for number in sorted(news, key=lambda n: (moved[n].new_on or moved[n].old_on, n))[:MOST_PLANS]:
        *most, last = _lines(conn, member_id, number, texts[number][1], today)
        lines += [*map(Line, most), Line(last, number)]  # noted as read only if all of it had room

    def sent(shown: tuple[int, ...]) -> None:
        for number in shown:
            memory.set_marker(conn, f"moved-{member_id}-{number}", texts[number][0])

    return Part(None, tuple(lines), sends=True, sent=sent) if lines else None


# ---- the command -------------------------------------------------------------------------------------------------


def _take(conn: sqlite3.Connection, member_id: int, number: int, day: date, now: int) -> str:
    """Deadlines, and every day a parent has named, stay. What would be over gets today."""
    today, group = datetime.fromtimestamp(now, TZ).date(), _group(conn, member_id, number)
    plan, taken = group[0].plan, list[Step]()
    by = day - plan.target_on
    for one in group:
        if not memory.move_plan(conn, member_id, one.entry.id, by.days, now):
            raise RuntimeError("a plan that was there cannot move")
        for step in one.steps:
            if by and not step.due_fixed and step.id is not None:
                due = max(step.due_on + by, today)
                memory.change_step(conn, member_id, step.id, "move", now, due_on=due, put_off=True)
                taken.append(replace(step, due_on=due))
        keep.drop_moved(conn, one.entry.id)
    when = f"am {day_words(day, today)}"
    if not by:
        return f"{quote(plan.title)} bleibt {when.removesuffix('.')}."
    if plan.end_on is not None and plan.end_on != plan.target_on:
        when = f"vom {day_words(day, today)} bis {day_words(plan.end_on + by, today)}"
    said = [f"{quote(plan.title)} ist jetzt {when.removesuffix('.')}."]
    if taken:
        named = (f"{step.id} ({day_words(step.due_on, today)})" for step in sorted(taken, key=lambda s: s.due_on))
        said.append(f"Mitgenommen: {', '.join(named)}.")
    if fixed := _deadlines(group):
        named = (numbered(f"{quote(step.text)}, {day_words(step.due_on, today)}", step.id) for step in fixed)
        said.append(f"Fristen stehen noch: {', '.join(named)}. Ändern: verschiebe {fixed[0].id} auf …")
    return " ".join(said)


def _runs_on(conn: sqlite3.Connection, member_id: int, number: int, today: date) -> date | None:
    """The day of a running plan that this parent sees. None: there is none, it is over, or it is a check-up."""
    entry = memory.entry(conn, member_id, number)
    if entry is None or entry.status != "active" or not isinstance(entry.content, Plan):
        return None
    plan = entry.content
    return None if plan.kind == "checkup" or plan.target_on < today else plan.target_on


def _answer(conn: sqlite3.Connection, member_id: int, number: int, typed: str | None, now: int) -> str:
    today = datetime.fromtimestamp(now, TZ).date()
    moved = keep.moved(conn, member_id, today).get(number)
    old_on = None if typed is None else _runs_on(conn, member_id, number, today)
    if moved is None and old_on is None:
        return f"{NOT_MOVED_TEXT.format(n=number)} {NOTHING_CHANGED}"
    if typed is not None:
        read = chat_plans.read_day(typed, now)
        if isinstance(read, chat_plans.Day):
            said = [_take(conn, member_id, number, read.day, now), *chat_plans._no_clock(read, now)]
            if old_on is not None and old_on != read.day:
                back = f"nimm {number} mit auf {chat_plans._typed_day(old_on, now)}"
                said.append(f"{NOT_BACK_TEXT} Doch der alte Tag? Schreib: {back}")
            return " ".join(said)
        if read.options:
            first, second = (f"nimm {number} mit auf {chat_plans._typed_day(day, now)}" for day in read.options)
            return f"Meinst du heute oder in einer Woche? Schreib: {first} oder {second}"
        why = "Der Tag ist vorbei, oder ich lese ihn nicht."
        return f"{why} Schreib ihn dahinter: nimm {number} mit auf …"
    if moved is None:
        raise RuntimeError("only a typed day moves this plan")
    mark, text = chat_plans.moved_texts(conn, member_id, today)[number]
    if (
        moved.new_on is not None
        and moved.new_on >= today
        and memory.marks(conn, member_id, "moved").get(number) == mark
    ):
        return _take(conn, member_id, number, moved.new_on, now)
    # this parent has not read that day yet, or there is none: the same command works once they have
    memory.set_marker(conn, f"moved-{member_id}-{number}", mark)
    return "\n".join(["Geändert ist noch nichts.", *_lines(conn, member_id, number, text, today)])


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    form = chat_forms.read(text, member_id, now)
    if form is None or form.kind != "take" or form.number is None:
        return None
    if form.is_nearly:
        return HOW_TEXT.format(n=form.number)
    with memory._transaction(conn):  # the calendars are read by another process
        return _answer(conn, member_id, form.number, form.day, now)
