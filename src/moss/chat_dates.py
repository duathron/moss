"""What a parent says of an appointment (part W8-2): "Turnen fällt morgen aus", "der Elternabend ist jetzt am 12.".

- The calendar stays the truth and is never written. moss keeps what was said beside the appointment (`keep.say_date`)
  until the calendar shows it, and every answer says that the calendar has to be changed by hand.
- Only appointments in calendars this parent sees are looked at, and only a sentence of which every word is understood
  counts. A question, a "nicht", "vielleicht", "wenn" or a second matter is left over then, and the message goes on.
- A plan for the appointment is never moved here: the answer names the command (`chat_moved`), and which steps fall
  away is a choice.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import brain, briefing, chat_facts, chat_known, chat_moved, chat_plans, confirm, keep, matching, memory
from moss.briefing import Appointment
from moss.chat_plans import NOTHING_CHANGED, Day, day_words, key
from moss.cli_text import BACK_HINT, YES_NO_TEXT, quote
from moss.keep import SaidDate
from moss.memory import Fact, Option, Plan, Step
from moss.scheduler import TZ

MOST_CHARS: Final = 120
CALENDAR_TEXT: Final = "Im Kalender bitte selbst ändern."

_HELLO: Final = re.compile(r"(?:(?:hallo|hey|hi|moss|ach|oh|so|also|info)\b[\s,.:!]*)+", re.IGNORECASE)
_IS: Final = r"(?:ist|sind|wird|werden|wurde|wurden)"
_PUT: Final = r"(?:verschoben|verlegt|vorverlegt)"


def _form(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# `a`, `b`, `c`: the appointment, perhaps with its day. `new`: the new day.
_OFF: Final = (
    _form(r"(?P<a>.+?) f(?:ä|ae)llt(?P<b>| .+?) aus(?P<c>| .+)"),
    _form(r"(?P<a>.+?) fallen(?P<b>| .+?) aus(?P<c>| .+)"),
    _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) (?:ausgefallen|abgesagt)(?: worden)?"),
    _form(r"(?P<a>.+?) entf(?:ä|ae)llt(?P<b>| .+)"),
    _form(r"(?P<a>.+?) findet(?P<b>| .+?) nicht statt"),
)
# What was said is not true any more: "Turnen fällt doch nicht aus".
_ON: Final = (
    _form(r"(?P<a>.+?) f(?:ä|ae)llt(?P<b>| .+?) doch nicht aus(?P<c>| .+)"),
    _form(r"(?P<a>.+?) fallen(?P<b>| .+?) doch nicht aus(?P<c>| .+)"),
    _form(r"(?P<a>.+?) findet(?P<b>| .+?) doch statt"),
    _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) doch nicht (?:ausgefallen|abgesagt)(?: worden)?"),
)
_COMES_AFTER_ALL: Final = _form(r"(?P<a>.+?) kommt(?P<b>| .+?) doch")
_NOT_MOVED: Final = _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) doch nicht {_PUT}(?: worden)?")
_NOT_ON: Final = _form(rf"(?P<a>.+?) {_IS}(?P<b> .+?) nicht")  # "Turnen ist morgen nicht": only with a day
_STAYS_AWAY: Final = _form(r"(?P<a>.+?) kommt(?P<b>| .+?)(?: doch)? nicht(?P<c>| .+)")
_MOVED: Final = (
    _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) auf (?P<new>.+?) {_PUT}(?: worden)?"),
    _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) {_PUT}(?: worden)? auf (?P<new>.+)"),
    _form(rf"(?P<a>.+?) {_IS}(?P<b>| .+?) {_PUT}(?: worden)?"),
    _form(r"(?P<a>.+?) verschiebt sich(?P<b>| .+?) auf (?P<new>.+)"),
    _form(r"(?:wir |ich )?(?:verschieben|verschiebe?|verlegen|verlege?) (?P<a>.+?) auf (?P<new>.+)"),
    _form(rf"(?:wir haben|ich habe?) (?P<a>.+?) auf (?P<new>.+?) {_PUT}"),
    _form(rf"(?P<a>.+?) {_PUT} auf (?P<new>.+)"),  # "Zahnarzt verschoben auf Donnerstag"
    _form(rf"(?P<a>.+?) auf (?P<new>.+?) {_PUT}"),
)
# These need a word that says that it was another day before.
_ELSEWHERE: Final = (
    _form(r"(?P<a>.+?) findet (?P<new>.+?) statt"),
    _form(r"wir (?:feiern|machen) (?P<a>.+?) (?P<new>(?:jetzt|nun|doch|erst) .+)"),
    _form(r"(?P<a>.+?) (?:ist|beginnt|startet|feiern wir|machen wir) (?P<new>.+)"),
)
_COMES: Final = _form(r"(?P<a>.+?) kommt (?P<new>.+)")
_NOW: Final = _form(r"\b(?:jetzt|nun|doch|erst|schon|stattdessen)\b")
_INSTEAD: Final = _form(r"\s+(?:statt|anstatt)\s+")
_FORMS: Final = (
    *(*_ON, _NOT_MOVED, _COMES_AFTER_ALL, *_OFF, _NOT_ON, _STAYS_AWAY),
    *(*_MOVED, *_ELSEWHERE, _COMES),
)
_VISIT: Final = _form(r"\b(?:kommt|kommen|besuch|zu besuch)\b")

_FILL: Final = chat_plans._set(
    """der die das den dem unser unsere unseren unserem mein meine meinen leider ja auch jetzt nun doch erst mal wieder
    diesmal uebrigens termin"""
)
_WHOSE: Final = chat_plans._set("von vom fuer")  # "Zahnarzt von Mia"
_BEFORE_DAY: Final = _form(r"(?:(?:am|an|vom|von|auf|zum|f(?:ü|ue)r|de[nmr])\s+)+")
_DAY_OF_MONTH: Final = _form(r"(?:am|vom|zum|auf|de[nm])(?: de[nm])? (\d{1,2})\.")
_WEEK: Final = _form(r"(?:in der )?(?:(diese)|n(?:ä|ae)chste|kommende)[nr]? woche")


_TIME: Final = _form(r"(?:(?:um|ab) )?(?P<h>\d{1,2})(?:[:.](?P<m>\d\d))?(?: ?uhr)?")
_HOURS: Final = "eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split()
_HALF: Final = _form(rf"(?:(?:um|ab) )?halb (?P<h>1[0-2]|[1-9]|{'|'.join(_HOURS)})(?: uhr)?")
NEAR: Final = timedelta(hours=4)  # "halb acht" is the one near the old time

type Days = tuple[date, ...]


@dataclass(frozen=True, repr=False)
class _Thing:
    """An appointment by its title with all its dates from today on, or a plan that stands in no calendar."""

    title: str
    dates: tuple[Appointment, ...] = ()


# ---- days --------------------------------------------------------------------------------------------------------


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _named(words: str, now: int) -> Days:
    """The days these words can mean: one, two for the weekday of today, seven for a week. () if they name none."""
    today = _today(now)
    if (week := _WEEK.fullmatch(words)) is not None:
        monday = today - timedelta(days=today.weekday()) + timedelta(days=0 if week[1] else 7)
        return tuple(day for n in range(7) if (day := monday + timedelta(days=n)) >= today)
    if (alone := _DAY_OF_MONTH.fullmatch(words)) is not None:
        days = (today + timedelta(days=n) for n in range(62))
        return next(((day,) for day in days if day.day == int(alone[1])), ())
    read = chat_plans.read_day(_BEFORE_DAY.sub("", words, count=1), now)
    return (read.day,) if isinstance(read, Day) else read.options


def _cut_day(text: str, now: int) -> tuple[list[str], Days]:
    """The words without the day in them, and that day. The longest one counts."""
    words = text.split()
    for length in range(len(words), 0, -1):
        for begin in range(len(words) - length + 1):
            if days := _named(" ".join(words[begin : begin + length]), now):
                return words[:begin] + words[begin + length :], days
    return words, ()


def _clock(words: str) -> time | None:
    """In digits, or "halb acht" as the one in the morning: `_half` finds out which one is meant."""
    if (half := _HALF.fullmatch(words)) is not None:
        hour = int(half["h"]) if half["h"].isdecimal() else _HOURS.index(half["h"].lower()) + 1
        return time((hour - 1) % 12, 30)
    m = _TIME.fullmatch(words)
    if m is None or int(m["h"]) > 23 or int(m["m"] or 0) > 59:
        return None
    return time(int(m["h"]), int(m["m"] or 0))


def _new_day(text: str, now: int) -> tuple[Days, time | None] | None:
    """The new day and time. No day, only a time: the same day. None: something else stands there too."""
    words = text.split()
    for cut in range(len(words), -1, -1):
        for named, clock in ((words[:cut], words[cut:]), (words[cut:], words[:cut])):
            day, at_words = " ".join(named), " ".join(clock)
            if _has_clock(day) or _has_clock(at_words) != bool(clock):
                continue
            days, at = _named(day, now), _clock(at_words) if clock else None
            if bool(days) == bool(day) and (at is not None) == bool(clock) and (days or at):
                return days, at
    return None


def _half(at: time, old: time | None) -> time | None:
    """Half past in the morning or in the evening: the one that is near the old time. None: moss has to ask."""
    if old is None:
        return None
    day = date(2000, 1, 1)
    both = (at, at.replace(hour=at.hour + 12))
    near = [one for one in both if abs(datetime.combine(day, one) - datetime.combine(day, old)) <= NEAR]
    return near[0] if len(near) == 1 else None


def _has_clock(text: str) -> bool:
    return re.search(r"\d ?uhr\b|\bum \d|\bhalb \w", text, re.IGNORECASE) is not None


# ---- which one ---------------------------------------------------------------------------------------------------


def _people(conn: sqlite3.Connection, member_id: int) -> list[tuple[str, ...]]:
    facts = (entry.content for entry in memory.entries(conn, member_id, "fact", "active"))
    return [(one.name, *one.nicknames) for one in facts if isinstance(one, Fact) and one.kind == "person"]


def _keys(text: str) -> list[str]:
    return [word for word in chat_plans._words(text) if word not in _FILL]


def _meant(words: Sequence[str], titles: Sequence[str], people: list[tuple[str, ...]], *, visit: bool) -> list[str]:
    """The titles that explain every one of these words."""
    typed = " ".join(words)
    keys = _keys(typed)
    if not keys:
        return []
    if same := [title for title in titles if _keys(title) == keys]:
        return same
    said = matching.read(typed, people)
    if said.done:
        return []
    names = {key(name) for one in people for whole in one for name in whole.split()} | _WHOSE
    read = {*map(key, (*said.things, *(one.typed for one in said.people)))} | names
    if said.things:
        hits = matching.pick(matching.look(said, [matching.Candidate(title) for title in titles]))
        found = [titles[hit.place] for hit in hits if hit.is_clean]
    elif visit:  # "Oma kommt nicht" is about "Oma Hilde kommt", never about "Geschenk für Oma"
        found = [title for title in titles if _VISIT.search(title) and _is_visit_of(said, matching.read(title, people))]
    else:
        found = []
    return [title for title in found if all(word in read or word in _keys(title) for word in keys)]


def _is_visit_of(said: matching.Said, title: matching.Said) -> bool:
    """The first person of the title is the one who comes. "Oma" is every grandmother."""
    if not said.people or not title.people:
        return False
    first = title.people[0]
    return all(one.name == first.name or key(one.typed) == key(first.typed) for one in said.people)


def _find(conn: sqlite3.Connection, member_id: int, words: Sequence[str], now: int, *, visit: bool) -> list[_Thing]:
    people, today = _people(conn, member_id), _today(now)
    dates = briefing.appointments(conn, member_id, today, date.max)
    titles = _meant(words, list(dict.fromkeys(one.title for one in dates)), people, visit=visit)
    if titles:
        return [_Thing(title, tuple(one for one in dates if one.title == title)) for title in titles]
    plans = {plan.title for _, plan in _plans(conn, member_id, today)}
    return [_Thing(title) for title in _meant(words, sorted(plans), people, visit=visit)]


def _plans(conn: sqlite3.Connection, member_id: int, today: date) -> list[tuple[int, Plan]]:
    """The running plans with a date that is not over. What extends another one goes along with that."""
    found = [(entry.id, entry.content) for entry in memory.entries(conn, member_id, "plan", "active")]
    return [
        (number, plan)
        for number, plan in found
        if isinstance(plan, Plan) and plan.kind != "checkup" and chat_plans.last_day(plan) >= today
        if memory.marker(conn, f"extends-{number}") is None
    ]


def _plan_for(
    conn: sqlite3.Connection, member_id: int, title: str, day: date | None, today: date
) -> tuple[int, Plan] | None:
    names = [
        (number, plan)
        for number, plan in _plans(conn, member_id, today)
        if title.casefold() in (plan.title.casefold(), plan.occasion.casefold())
        and (day is None or plan.target_on == day)
    ]
    return names[0] if len(names) == 1 else None


# ---- the answers -------------------------------------------------------------------------------------------------


def _ended(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


def _span(one: Appointment, today: date) -> str:
    if one.last_day is None:
        return f"am {day_words(one.day, today)}"
    return f"vom {day_words(one.day, today)} bis {day_words(one.last_day, today)}"


def _on_these(thing: _Thing, days: Days) -> list[Appointment]:
    """Its dates on these days, one for each day."""
    found = [one for one in thing.dates if not days or any(one.day <= day <= one.end for day in days)]
    return list({one.day: one for one in found}.values())


def _not_there(things: Sequence[_Thing], days: Days, now: int) -> str:
    today, next_ = _today(now), min((one for thing in things for one in thing.dates), key=lambda one: one.day)
    if len(days) == 1:
        there = f"Am {day_words(days[0], today)} steht {quote(next_.title)} nicht im Kalender."
    else:
        there = f"In den Tagen steht {quote(next_.title)} nicht im Kalender."
    return f"{there} Der nächste Termin ist {_ended(_span(next_, today))} {NOTHING_CHANGED}"


def _which(things: Sequence[_Thing], name: str, now: int, end: str) -> str:
    """More than one date: which one? The example can be sent as it stands. `end`: the words behind the day."""
    if len(things) > 1:
        titles = ", ".join(quote(one.title) for one in things[: briefing.MAX_TITLES])
        name = things[0].title
        ask = f"Welcher Termin: {titles}?"
    else:
        ask = "Welcher Tag?"
    first = min(one.day for one in things[0].dates)
    return f"{ask} {NOTHING_CHANGED} Schreib zum Beispiel: {name} am {chat_plans._typed_day(first, now)} {end}"


def _one_of(things: Sequence[_Thing], days: Days, name: str, now: int, end: str) -> Appointment | str:
    there = [replace(thing, dates=tuple(found)) for thing in things if (found := _on_these(thing, days))]
    if not there:
        return _not_there(things, days, now)
    if len(there) > 1 or len(there[0].dates) > 1:
        return _which(there, name, now, end)
    return there[0].dates[0]


def _off(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, *, visit: bool = False, needs_day: bool = False
) -> str | None:
    words, days = _cut_day(text, now)
    if needs_day and not days:
        return None
    things, today = _find(conn, member_id, words, now, visit=visit), _today(now)
    if not things:
        return None
    if not things[0].dates:
        return _plan_off(conn, member_id, things, days, now)
    found = _one_of(things, days, things[0].title if visit else _name(words), now, "fällt aus")
    if isinstance(found, str):
        return found
    if not keep.say_date(conn, member_id, found.title, found.day, now):
        raise RuntimeError("an appointment that was there is gone")
    said = f"{quote(found.title)} {_span(found, today)} fällt aus. {CALENDAR_TEXT} {BACK_HINT}"
    plan = _plan_for(conn, member_id, found.title, found.day, today)
    steps = None if plan is None else _steps_too(conn, member_id, plan[0], now)
    return said if steps is None else f"{said}\n{steps}"


def _name(words: Iterable[str]) -> str:
    """What the parent has called it, for an example."""
    return " ".join(word for word in words if key(word) not in _FILL)


def _plan_off(conn: sqlite3.Connection, member_id: int, things: Sequence[_Thing], days: Days, now: int) -> str | None:
    """A plan that stands in no calendar: only its steps can fall away."""
    plan = _plan_for(conn, member_id, things[0].title, None, _today(now)) if len(things) == 1 else None
    if plan is None or (days and plan[1].target_on not in days):
        return None
    number, content = plan
    steps = _steps_too(conn, member_id, number, now)
    return f"{quote(content.title)} steht nicht im Kalender, ich habe es als Vorhaben {number}. " + (
        steps or f"Ganz löschen: Vergiss {number}"
    )


def _steps_too(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """Ask which open steps of this plan fall away. None: it has none."""
    steps = [step for one in chat_moved._group(conn, member_id, number) for step in one.steps]
    if not steps:
        return None
    if len(steps) > confirm.MOST_OPTIONS:
        return (
            f"Dazu sind noch {len(steps)} Schritte offen. Fällt alles weg, schreib: Vergiss {number}. "
            f"Nur einer: streiche {steps[0].id}"
        )
    if not confirm.ask_choice(conn, member_id, [Option("drop", step_id=step.id) for step in steps], now):
        raise RuntimeError("nothing to ask about")
    chat_plans.end_talk(member_id)  # the last question of moss is the one that counts
    if len(steps) == 1:
        return f"Fällt der Schritt {quote(steps[0].text)} auch weg? {YES_NO_TEXT}"
    return "\n".join(
        [
            "Welche Schritte fallen weg?",
            *(f"{n} {quote(step.text)}{whose(conn, member_id, step)}" for n, step in enumerate(steps, 1)),
            "Schreib die Nummern, alle oder keins.",
        ]
    )


def whose(conn: sqlite3.Connection, member_id: int, step: Step) -> str:
    """Only of the other parent: nobody strikes that without having read whose it is."""
    if step.owner != "member" or step.member_id in (None, member_id):
        return ""
    return f" ({chat_known._parent(conn, member_id, step.member_id)})"


def _moved(
    conn: sqlite3.Connection, member_id: int, text: str, new: str | None, now: int, *, sure: bool, visit: bool = False
) -> str | None:
    """`sure`: the form alone says that it moves, so a day that cannot be read is asked for. Else a word must say so."""
    old_text, is_elsewhere = "", sure
    if new is not None:
        new, *instead = _INSTEAD.split(new)
        old_text = " ".join(instead)
        is_elsewhere = sure or bool(instead) or _NOW.search(new) is not None
        new = " ".join(_NOW.sub(" ", new).split())
    if not is_elsewhere:
        return None
    words, old = _cut_day(text, now)
    if old_text:
        rest, instead_of = _cut_day(old_text, now)
        if rest or old:
            return None
        old = instead_of
    things, today = _find(conn, member_id, words, now, visit=visit), _today(now)
    if not things:
        return None
    read = None if new is None else _new_day(new, now)
    name = things[0].title if visit else _name(words)
    if read is None:
        if not sure:
            return None
        return f"Auf welchen Tag? {NOTHING_CHANGED} Schreib den Tag dazu: {name} ist jetzt am …"
    days, at = read
    half = None if new is None else _HALF.search(new)
    if len(days) > 1:
        typed = " oder ".join(f"{name} ist jetzt am {chat_plans._typed_day(day, now)}" for day in days[:2])
        return f"Welcher Tag genau? {NOTHING_CHANGED} Schreib zum Beispiel: {typed}"
    if not things[0].dates:
        plan = _plan_for(conn, member_id, things[0].title, None, today) if len(things) == 1 and days else None
        if plan is None or (old and plan[1].target_on not in old):
            return None
        said = f"{quote(plan[1].title)} steht nicht im Kalender, ich habe es als Vorhaben {plan[0]}. {NOTHING_CHANGED}"
        return f"{said} {_take_along(plan[0], days[0], now)}"
    on_new_day = [one for thing in things for one in _on_these(thing, days)] if days and not old else []
    if len(on_new_day) == 1 and (at is not None or len({one.day for one in things[0].dates}) == 1):
        found: Appointment | str = on_new_day[0]
    else:
        when = "…" if not days else chat_plans._typed_day(days[0], now)
        clock = "" if at is None else f"um {at:%H:%M} Uhr" if half is None else half[0]
        end = f"ist jetzt am {when}" if days or at is None else f"ist jetzt {clock}"
        found = _one_of(things, old, name, now, end)
    if isinstance(found, str):
        return found
    day = days[0] if days else found.day
    if at is not None and half is not None:
        early, at = at, _half(at, found.at)
        if at is None:
            late = early.replace(hour=early.hour + 12)
            begins = f"{name} am {chat_plans._typed_day(found.day, now)} ist jetzt"
            begins += "" if day == found.day else f" am {chat_plans._typed_day(day, now)}"
            return (
                f"Um {early:%H:%M} oder um {late:%H:%M} Uhr? {NOTHING_CHANGED} "
                f"Schreib zum Beispiel: {begins} um {late:%H:%M} Uhr"
            )
    if day == found.day and at in (None, found.at):
        said_before = [one for one in keep.said_dates(conn, member_id) if _is_about(one, found)]
        if said_before:
            return _as_before(conn, member_id, found, said_before, now)
        return f"{quote(found.title)} steht {_span(found, today)} schon so im Kalender. {NOTHING_CHANGED}"
    if not keep.say_date(conn, member_id, found.title, found.day, now, new_on=day, new_at=at):
        raise RuntimeError("an appointment that was there is gone")
    clock = "" if at is None else f" um {at:%H:%M} Uhr"
    if day == found.day:
        before = "" if found.at is None else f" statt {found.at:%H:%M} Uhr"
        lines = [f"{quote(found.title)} am {day_words(day, today)} jetzt{clock}{before}."]
    else:
        moves = f"{day_words(day, today)}{clock} statt {day_words(found.day, today)}"
        lines = [_ended(f"{quote(found.title)} jetzt {moves}")]
    lines += [CALENDAR_TEXT, BACK_HINT]
    said = " ".join(lines)
    extra = _who_is_away(conn, member_id, day, today) if day != found.day else []
    plan = _plan_for(conn, member_id, found.title, found.day, today) if day != found.day else None
    if plan is not None:
        extra.append(_take_along(plan[0], day, now))
    return "\n".join([said, *extra])


def _as_before(
    conn: sqlite3.Connection, member_id: int, found: Appointment, said_before: Sequence[SaidDate], now: int
) -> str:
    """What was said of it is forgotten. Its plan may have gone along, and steps may have fallen away."""
    for one in said_before:
        keep.forget_said(conn, member_id, one.number)
    today, new_on = _today(now), said_before[0].new_on
    lines = [f"Gut, {quote(found.title)} {_span(found, today)} gilt wieder wie im Kalender."]
    went = _plan_for(conn, member_id, found.title, new_on, today) if new_on else None
    if went is not None and went[1].target_on != found.day:
        lines.append(_take_along(went[0], found.day, now))
    plans = [  # if all of its steps fell away, the plan is done
        one.content
        for one in (
            *memory.entries(conn, member_id, "plan", "active"),
            *memory.entries(conn, member_id, "plan", "done"),
        )
        if isinstance(one.content, Plan) and one.content.target_on == found.day
        if found.title.casefold() in (one.content.title.casefold(), one.content.occasion.casefold())
    ]
    if new_on is None and any(step.status == "dropped" for plan in plans for step in plan.steps):
        lines.append("Schritte, die weggefallen sind, bleiben gestrichen.")
    return "\n".join(lines)


def _on(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, end: str, *, moved: bool = False, visit: bool = False
) -> str | None:
    """It takes place as the calendar says. `moved`: not what was said to be off, but what was said to be moved."""
    words, days = _cut_day(text, now)
    things, today = _find(conn, member_id, words, now, visit=visit), _today(now)
    if not things or not things[0].dates:
        return None
    there = [replace(thing, dates=tuple(found)) for thing in things if (found := _on_these(thing, days))]
    if not there:
        return _not_there(things, days, now)
    said = [one for one in keep.said_dates(conn, member_id) if (one.new_on is not None) == moved]
    called = [
        replace(thing, dates=found)
        for thing in there
        if (found := tuple(one for one in thing.dates if any(_is_about(s, one) for s in said)))
    ]
    if not called:
        first = min((one for thing in there for one in thing.dates), key=lambda one: one.day)
        return f"{quote(first.title)} steht {_span(first, today)} schon so im Kalender. {NOTHING_CHANGED}"
    if len(called) > 1 or len(called[0].dates) > 1:
        return _which(called, called[0].title if visit else _name(words), now, end)
    [found_one] = called[0].dates
    return _as_before(conn, member_id, found_one, [one for one in said if _is_about(one, found_one)], now)


def _take_along(number: int, day: date, now: int) -> str:
    return f"Das Vorhaben mit den offenen Schritten mitnehmen: nimm {number} mit auf {chat_plans._typed_day(day, now)}"


def _who_is_away(conn: sqlite3.Connection, member_id: int, day: date, today: date) -> list[str]:
    said = []
    for one in keep.absences(conn, member_id, day, day):
        who = "Du bist" if one.member_id == member_id else f"{chat_known._parent(conn, member_id, one.member_id)} ist"
        until = f"am {day_words(day, today)}" if one.first_on == one.last_on else f"bis {day_words(one.last_on, today)}"
        said.append(f"{who[0].upper()}{who[1:]} {until} weg.")
    return [" ".join([*said, "Wer geht hin?"])] if said else []


# ---- the message -------------------------------------------------------------------------------------------------


def _is_about(said: SaidDate, found: Appointment) -> bool:
    return (said.title, said.old_on) == (found.title, found.day)


def _appointment_text(m: re.Match[str]) -> str:
    return " ".join(m[name].strip() for name in ("a", "b", "c") if name in m.re.groupindex and m[name])


def _is_somebody_elses(text: str, now: int) -> bool:
    """A reminder, a command with a number, or something to remember."""
    if isinstance(chat_plans.command(text, ()), chat_plans.Command) or chat_facts.is_command(text):
        return True
    return brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder()


def _answers(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Iterator[str | None]:
    for form in _ON:
        if (m := form.fullmatch(text)) is not None:
            yield _on(conn, member_id, _appointment_text(m), now, "fällt doch nicht aus")
    if (m := _NOT_MOVED.fullmatch(text)) is not None:
        yield _on(conn, member_id, _appointment_text(m), now, "ist doch nicht verlegt", moved=True)
    if (m := _COMES_AFTER_ALL.fullmatch(text)) is not None:
        yield _on(conn, member_id, _appointment_text(m), now, "fällt doch nicht aus", visit=True)
    for form in _OFF:
        if (m := form.fullmatch(text)) is not None:
            yield _off(conn, member_id, _appointment_text(m), now)
    if (m := _NOT_ON.fullmatch(text)) is not None:
        yield _off(conn, member_id, _appointment_text(m), now, needs_day=True)
    if (m := _STAYS_AWAY.fullmatch(text)) is not None:
        yield _off(conn, member_id, _appointment_text(m), now, visit=True)
    for form in (*_MOVED, *_ELSEWHERE, _COMES):
        if (m := form.fullmatch(text)) is not None:
            new, is_visit = m.groupdict().get("new"), form is _COMES
            yield _moved(conn, member_id, _appointment_text(m), new, now, sure=form in _MOVED, visit=is_visit)


def said(text: str) -> str | None:
    """The sentence without a greeting, if it has one of the forms above. None: it is about no appointment."""
    typed = chat_plans._one_form(text)
    if len(typed) > MOST_CHARS or len(typed.splitlines()) != 1 or chat_plans._is_question(typed):
        return None
    bare = _HELLO.sub("", " ".join(typed.split()), count=1).rstrip(" !,")
    bare = re.sub(r"(?<=[^\W\d])\.\Z", "", bare)  # not the one of "am 12."
    return bare if any(form.fullmatch(bare) for form in _FORMS) else None


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """In `more.first`, right before `chat_match.claim`."""
    bare = said(text)
    if bare is None or _is_somebody_elses(chat_plans._one_form(text), now) or not memory.lists_intact(conn):
        return None
    return next((answer for answer in _answers(conn, member_id, bare, now) if answer is not None), None)


_FALLS_AWAY: Final = _form(
    r"\b(?:f(?:ä|ae)llt|fallen)\b.*\b(?:aus|weg|flach)\b"
    r"|\b(?:ausgefallen|abgesagt|entf(?:ä|ae)llt|entfallen)\b|\bnicht statt\b"
)
_STAYS_ON: Final = _form(
    r"\bnicht (?:aus|weg|flach|ausgefallen|abgesagt)\b|\b(?:vielleicht|evtl|eventuell|wenn|falls|ob|sonst)\b"
)


def still_there(conn: sqlite3.Connection, member_id: int, text: str, now: int, reply: str) -> str | None:
    """One sentence for a message that says that something falls away, whoever has answered it: the appointment of
    that name stays in the calendar. None: there is none or not only one, or the `reply` is about it already."""
    typed = chat_plans._one_form(text)
    if len(typed) > MOST_CHARS or chat_plans._is_question(typed) or reply.startswith("Welche"):
        return None
    if _FALLS_AWAY.search(typed) is None or _STAYS_ON.search(typed) is not None:
        return None
    today, day = _today(now), chat_plans.day_in(typed, now)
    dates = briefing.appointments(conn, member_id, today, date.max)
    titles = list(dict.fromkeys(one.title for one in dates))
    said = matching.read(typed, _people(conn, member_id))
    hits = matching.pick(matching.look(said, [matching.Candidate(title) for title in titles])) if said.things else ()
    if len(hits) != 1 or hits[0].left_people or quote(title := titles[hits[0].place]) in reply:
        return None
    these = [one for one in dates if one.title == title and (day is None or one.day <= day <= one.end)]
    if not these:
        return None
    when = f" {_span(these[0], today)}" if len(these) == 1 else ""
    return f"{quote(title)}{when} steht weiter im Kalender. Nimm es dort bitte selbst heraus."


# ---- beside the appointment --------------------------------------------------------------------------------------


def beside(conn: sqlite3.Connection, member_id: int, found: Appointment) -> str:
    """Stands behind this appointment in every briefing of this parent, with its own blank before it, or ""."""
    said = chat_known.said_of(conn, member_id, found)
    return f" ({said})" if said else ""
