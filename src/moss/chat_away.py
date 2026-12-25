"""A parent is away for some days (part W6-2).

"Ich bin Dienstag bis Donnerstag weg" shows the own steps of these days: what moss has proposed waits until the day
after the journey, the rest is offered to the other parent. A step stays with the traveller until the other one takes
it.

- A private step is never offered and stands in no text for the other parent, also not as a number.
- Before the yes the traveller reads that the other parent will read of the journey. moss never asks why.
- The other parent reads of it in the morning briefing, never in a message of its own.
"""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Final

from moss import auth, chat_plans, confirm, keep, memory, parse, scheduler, thinking
from moss.agenda import Item
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.chat_load import called, named, numbers, offers_end, open_steps
from moss.chat_plans import Command, Day, DayAsk
from moss.cli_text import ENTRY_FAILED_TEXT, YES_NO_TEXT, quote
from moss.keep import Absence, Done
from moss.memory import Gathered, Give, Journey, PutOff
from moss.scheduler import TZ

MOST_DAYS: Final = 60
MAX_NOTE: Final = 500
GAP: Final = chat_plans.GAP

NOT_POSSIBLE_TEXT: Final = (
    f"Diese Tage kann ich nicht nehmen: Sie dürfen nicht vorbei sein, und es gehen höchstens {MOST_DAYS} am Stück."
)
NOT_THE_WRITER_TEXT: Final = "Die Notiz schreibt, wer verreist."
TOO_LATE_TEXT: Final = "Das nächste Morgenbriefing kommt dafür zu spät, sag es {him} bitte selbst."
NOTE_CHARACTER_TEXT: Final = (
    "Darin ist ein Zeichen, das ich nicht speichern kann. Ich habe die Notiz nicht gespeichert."
)

# The whole message and nothing else: "Ich bin am Freitag nicht da, erinnere mich ..." is a reminder.
_AWAY: Final = re.compile(r"ich bin\s+(.+?)\s+(?:weg|verreist|unterwegs|nicht da)\s*[.!]*", re.IGNORECASE)
_UNTIL: Final = re.compile(r"\s+bis\s+(?:zum\s+|einschließlich\s+)*", re.IGNORECASE)
_DASH: Final = re.compile(r"\s*[-–—]\s*")
_OPEN_END: Final = re.compile(r"ab\s+(.+)", re.IGNORECASE)
_ONLY_END: Final = re.compile(r"(?:noch\s+)?bis\s+(?:zum\s+|einschließlich\s+)*(.+)", re.IGNORECASE)
_FROM: Final = re.compile(r"(?:vom|von|ab)\s+", re.IGNORECASE)
_SHORT_DAY: Final = re.compile(rf"\b({'|'.join(chat_plans._WEEKDAYS)})\b\.?", re.IGNORECASE)
_A_DATE: Final = re.compile(rf"(?:(?:am|vom|von|den|dem|der)\s+)*{thinking._SPAN_DAY}", re.IGNORECASE)
_A_YEAR: Final = re.compile(r"(?<!\d)20\d\d(?!\d)")
_NOTE: Final = re.compile(r"notiz\s+#?(\d{1,9})\b", re.IGNORECASE)


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    if (said := _about_a_journey(conn, member_id, text, now)) is not None:
        return said
    away = _AWAY.fullmatch(" ".join(text.split()))
    if away is None:
        return None
    found = _days(away[1], now)
    return _ask(conn, member_id, *found, now) if isinstance(found, tuple) else found


# ---- the days ----------------------------------------------------------------------------------------------------


def _days(when: str, now: int) -> tuple[date, date] | str | None:
    """First and last day, a question or the reason why not, or None: these words name no days."""
    today = _today(now)
    if (open_end := _OPEN_END.fullmatch(when)) is not None and _UNTIL.search(when) is None:
        day = _day(open_end[1], now)
        return f"Bis wann? Schreib: Ich bin {open_end[1]} bis {GAP} weg" if day else None
    span = next((one for one in thinking.spans_in(when, today) if one.at == (0, len(when))), None)
    if span is not None:
        return _checked(span.first, span.last, when, now)
    only_end = _ONLY_END.fullmatch(when)
    parts = ["heute", only_end[1]] if only_end is not None else _UNTIL.split(when)
    if len(parts) == 1:
        parts = _DASH.split(when)
    if len(parts) == 1:
        return _one_day(when, now)
    if len(parts) != 2:
        return None
    begin, end = (_SHORT_DAY.sub(_in_full, part) for part in (_FROM.sub("", parts[0], count=1), parts[1]))
    first, last = _day(begin, now), _day(end, now)
    if first is None or last is None:
        name_days = all(one or _A_DATE.fullmatch(words) for one, words in ((first, begin), (last, end)))
        return NOT_POSSIBLE_TEXT if name_days else None  # days, but one of them is over
    ends = [_end(last, one, end) for one in _options(first)]
    if isinstance(first, DayAsk):
        return _which(*(_as_message(one, until, now) for one, until in zip(first.options, ends, strict=True)))
    return _checked(first.day, ends[0], when, now)


def _one_day(when: str, now: int) -> tuple[date, date] | str | None:
    day = _day(when, now)
    if day is None:
        return NOT_POSSIBLE_TEXT if _A_DATE.fullmatch(when) else None
    if isinstance(day, DayAsk):
        return _which(*(_as_message(one, one, now) for one in day.options))
    return _checked(day.day, day.day, when, now)


def _day(words: str, now: int) -> Day | DayAsk | None:
    """None: no day, or a time of day beside it. Who is away for an hour is not on a journey."""
    read = chat_plans.read_day(words, now)
    if isinstance(read, DayAsk):
        return read if read.options else None
    return None if read.clock else read


def _in_full(short: re.Match[str]) -> str:
    return parse._WEEKDAYS[chat_plans._SHORT_DAYS.index(short[1].lower())]


def _options(read: Day | DayAsk) -> tuple[date, ...]:
    return read.options if isinstance(read, DayAsk) else (read.day,)


def _end(read: Day | DayAsk, first: date, words: str) -> date:
    """A weekday is the next one after the first day: on a Friday, "Dienstag bis Montag" ends in the week after."""
    day = _options(read)[0]
    if words.split()[-1].lower().strip(".") in parse._WEEKDAYS and not any(c.isdigit() for c in words):
        while day <= first:
            day += timedelta(days=7)
    return day


def _checked(first: date, last: date, when: str, now: int) -> tuple[date, date] | str:
    today = _today(now)
    if not today <= first <= last or (last - first).days >= MOST_DAYS:
        return NOT_POSSIBLE_TEXT
    if _A_YEAR.search(when) is None and _A_YEAR.search(chat_plans._typed_day(first, now)) is not None:
        # "vom 12.1. bis 14.1." in the middle of January: rather a slip than a journey in a year
        days = _span_words(first, last, today)
        return f"Meinst du {days}? Dann schreib das Jahr dazu: {_as_message(first, last, now)}"
    return first, last


def _which(this: str, next_: str) -> str:
    return f"Meinst du heute oder in einer Woche? Schreib: {this} oder {next_}"


def _as_message(first: date, last: date, now: int) -> str:
    """The message as it can be sent."""
    begin, end = (chat_plans._typed_day(day, now) for day in (first, last))
    return f"Ich bin am {begin} weg" if first == last else f"Ich bin vom {begin} bis {end} weg"


def _end_of(text: str) -> str:
    """A day of this year ends with a dot already."""
    return text if text.endswith(".") else f"{text}."


def _span_words(first: date, last: date, today: date) -> str:
    begin, end = chat_plans.day_words(first, today), chat_plans.day_words(last, today)
    return f"am {begin}" if first == last else f"von {begin} bis {end}"


# ---- the question ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Sorted:
    """The lines of the question, and what a yes does."""

    waits: list[str]
    deadlines: list[str]
    too_late: list[str]  # proposals that cannot wait until after the journey
    private: list[str]
    both_away: list[str]
    alone: list[str]
    moves: list[PutOff]
    offers: list[Give]


def _ask(conn: sqlite3.Connection, member_id: int, first: date, last: date, now: int) -> str:
    today = _today(now)
    for one in keep.absences(conn, member_id, first, last):
        if one.member_id == member_id:
            days = _span_words(one.first_on, one.last_on, today)
            known = f"Du bist bei mir schon weg {_end_of(days)}"
            return f"{known} Wenn sich das geändert hat, schreib zuerst: Vergiss {one.number}."
    other = _other(conn, member_id)
    sorted_ = _sort(conn, member_id, other, first, last, today)
    has_steps = bool(sorted_.moves or sorted_.offers or sorted_.private or sorted_.both_away or sorted_.alone)
    there = "An dem Tag" if first == last else "In den Tagen"
    lines = [
        f"Du bist weg {_end_of(_span_words(first, last, today))} "
        f"{there} liegt bei dir{':' if has_steps else ' kein Schritt.'}"
    ]
    after = chat_plans.day_words(last + timedelta(days=1), today)
    named_parts = [(f"Kann warten, ich setze es auf {after}", sorted_.waits), ("Bleibt bei dir", sorted_.alone)]
    if other is not None:
        him, he = called(conn, member_id, other, "dem"), called(conn, member_id, other)
        named_parts += [
            (f"Biete ich {him} an, es hat eine Frist", sorted_.deadlines),
            (f"Biete ich {him} an, nach deiner Reise ist es zu spät", sorted_.too_late),
            ("Bleibt bei dir, nur du siehst es", sorted_.private),
            (f"Bleibt bei dir, {he} ist dann auch weg", sorted_.both_away),
        ]
    lines += [f"{heading}: {'; '.join(found)}" for heading, found in named_parts if found]
    if other is not None:
        if sorted_.offers:
            lines.append(f"Bis {he} annimmt, bleibt es deins.")
        lines.append(_who_reads(conn, member_id, other, first, last, now))
    journey = Journey(first, last, tuple(sorted_.moves), tuple(sorted_.offers))
    if not confirm.gather(conn, member_id, Gathered("away", journey), now):
        raise RuntimeError("nothing to ask about")
    lines.append(f"Soll ich es so machen? {YES_NO_TEXT}")
    return "\n".join(lines)


def _sort(conn: sqlite3.Connection, member_id: int, other: int | None, first: date, last: date, today: date) -> _Sorted:
    found = _Sorted([], [], [], [], [], [], [], [])
    after = last + timedelta(days=1)
    away = [one for one in keep.absences(conn, member_id, first, last) if one.member_id == other]
    for item, _, put_off in open_steps(conn, member_id, today, last):
        is_private = _is_private(conn, member_id, item.number)  # then nobody else can do it, also if nobody has it
        if put_off.due_on < first or not (item.owner == "member" or is_private):
            continue
        name = named(conn, member_id, item)
        dated = _dated(name, item, today)
        if not item.fixed and after <= put_off.target_on:
            found.waits.append(name)
            found.moves.append(replace(put_off, new_on=after))
        elif other is None:
            found.alone.append(dated)
        elif is_private:
            found.private.append(dated)
        elif any(one.first_on <= put_off.due_on <= one.last_on for one in away):
            found.both_away.append(dated)
        else:
            (found.deadlines if item.fixed else found.too_late).append(dated)
            found.offers.append(Give(item.number, put_off.due_on, bool(item.fixed), put_off.target_on, other))
    return found


def _dated(name: str, item: Item, today: date) -> str:
    return f"{name}, {chat_plans.day_words(item.on or today, today)}"


def _is_private(conn: sqlite3.Connection, member_id: int, step: int) -> bool:
    found = memory.find_step(conn, member_id, step)
    return found is None or found[0].private


def _other(conn: sqlite3.Connection, member_id: int) -> int | None:
    return next((one for one, is_active in auth.parents(conn).items() if is_active and one != member_id), None)


def _reads_on(conn: sqlite3.Connection, other: int, first: date, last: date, now: int) -> date | None:
    """The first morning briefing of the other parent that can speak of the journey. None: it is over before."""
    at = datetime.fromtimestamp(now, TZ)
    told = memory.marker(conn, f"daily-{other}")
    is_ahead = at.time() < scheduler.MORNING or scheduler.briefing_due(
        "daily", at, None if told is None else date.fromisoformat(told)
    )
    day = max(first, at.date() if is_ahead else at.date() + timedelta(days=1))
    return day if day <= last else None


def _who_reads(conn: sqlite3.Connection, member_id: int, other: int, first: date, last: date, now: int) -> str:
    day, he = _reads_on(conn, other, first, last, now), _start(called(conn, member_id, other))
    if day is None:
        him = called(conn, member_id, other, "dem")
        return f"{he} kann bei mir lesen, dass du weg bist. {TOO_LATE_TEXT.format(him=him)}"
    return f"{he} liest ab {chat_plans.day_words(day, _today(now))} im Morgenbriefing, dass du weg bist."


def _start(text: str) -> str:
    return text[:1].upper() + text[1:]


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


# ---- after the yes -----------------------------------------------------------------------------------------------


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    [number] = done.numbers
    said = ["Notiert."]
    if done.offered:
        him = called(conn, member_id, done.offered[0][1], "dem")
        steps = numbers((step for step, _ in done.offered[:-1]))
        steps += f"{' und ' if steps else ''}{done.offered[-1][0]}"
        said.append(f"{steps} {'ist' if len(done.offered) == 1 else 'sind'} {him} angeboten.")
    said += offers_end(conn, member_id, done)
    other, journey = _other(conn, member_id), _journey(conn, member_id, number)
    day = None if other is None or journey is None else _reads_on(conn, other, journey.first_on, journey.last_on, now)
    if other is None or day is None:
        return " ".join([*said, f"Ändert sich etwas, schreib: Vergiss {number}."])
    he, on = called(conn, member_id, other), chat_plans.day_words(day, _today(now))
    said.append(
        f"Gibt es etwas, das nur du weißt? Schreib: Notiz {number}: {GAP}, {he} liest es am {on} im Morgenbriefing."
    )
    return " ".join(said)


# ---- the note, and all about one journey -------------------------------------------------------------------------


def _journey(conn: sqlite3.Connection, member_id: int, number: int) -> Absence | None:
    return next((one for one in keep.absences(conn, member_id, date.min, date.max) if one.number == number), None)


def _about_a_journey(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """`Notiz 90: ...` and `zeig 90`, only if 90 is a journey."""
    got = chat_plans.command(text, ())
    if isinstance(got, Command) and got.word in ("notiz", "zeig") and len(got.numbers) == 1:
        [number], word, note = got.numbers, got.word, " ".join(got.text.split())
    elif (bare := _NOTE.match(text)) is not None:
        number, word, note = int(bare[1]), "notiz", ""
    else:
        return None
    journey = _journey(conn, member_id, number)
    if journey is None:
        return None
    if word == "zeig":
        return _shown(conn, member_id, journey, now)
    if journey.member_id != member_id:
        return NOT_THE_WRITER_TEXT
    if not note:
        return f"Schreib die Notiz hinter den Doppelpunkt: Notiz {number}: {GAP}"
    if len(note) > MAX_NOTE:
        return (
            f"Die Notiz ist zu lang: {len(note)} Zeichen, höchstens {MAX_NOTE} gehen. Ich habe sie nicht gespeichert."
        )
    try:
        is_kept = keep.set_absence_note(conn, member_id, number, note)
    except memory.EntryError:
        return NOTE_CHARACTER_TEXT
    kept = _journey(conn, member_id, number)
    if not is_kept or kept is None or kept.note is None:
        return ENTRY_FAILED_TEXT
    said, other = f"Gemerkt: {quote(kept.note)}.", _other(conn, member_id)
    if other is None:
        return said
    day = _reads_on(conn, other, kept.first_on, kept.last_on, now)
    if day is None:
        him = called(conn, member_id, other, "dem")
        return f"{said} {TOO_LATE_TEXT.format(him=him)}"
    he = _start(called(conn, member_id, other))
    return f"{said} {he} liest es am {chat_plans.day_words(day, _today(now))} im Morgenbriefing."


def _shown(conn: sqlite3.Connection, member_id: int, journey: Absence, now: int) -> str:
    today = _today(now)
    who = "Du bist" if journey.member_id == member_id else f"{_start(called(conn, member_id, journey.member_id))} ist"
    said = [f"{journey.number}: {who} weg {_end_of(_span_words(journey.first_on, journey.last_on, today))}"]
    if journey.note is not None:
        said.append(f"Notiz: {quote(journey.note)}.")
    return " ".join([*said, *_offered(conn, member_id, journey, today)])


def _offered(conn: sqlite3.Connection, member_id: int, journey: Absence, today: date) -> list[str]:
    steps = [
        (found[2].due_on, one.step_id, found[2].text)
        for one in keep.offers(conn, member_id, today).values()
        if one.absence == journey.number and (found := memory.find_step(conn, member_id, one.step_id)) is not None
    ]
    if not steps:
        return []
    steps.sort()
    said = "; ".join(f"{number} {quote(text)}, {chat_plans.day_words(on, today)}" for on, number, text in steps)
    is_mine = journey.member_id == member_id
    take = [] if is_mine else [f"Übernehmen: ich {numbers((number for _, number, _ in steps), ' ')}."]
    return [f"Angeboten: {_end_of(said)}", *take]


# ---- the morning of the other parent -----------------------------------------------------------------------------


def daily(conn: sqlite3.Connection, member_id: int, today: date, last: date | None, now: int) -> Part | None:
    """The block of the morning. `last`: the day of the last one. None: nothing to say.

    All of it once, and again after a new note; that alone is worth a briefing. On the other days one short line.
    """
    lines, is_new = [], False
    for one in keep.absences(conn, member_id, today, today):
        if one.member_id == member_id:
            continue
        until = "heute" if one.first_on == one.last_on else f"bis {chat_plans.day_words(one.last_on, today)}"
        said = [f"{_start(called(conn, member_id, one.member_id))} ist {until} weg."]
        if one.is_told:
            said += [] if one.note is None else [f"Notiz: zeig {one.number}."]
            lines.append(Line(" ".join(said)))
            continue
        said += [] if one.note is None else [f"Dazu die Notiz: {quote(one.note)}."]
        lines.append(Line(" ".join([*said, *_offered(conn, member_id, one, today)]), one.number))
        is_new = True
    if not lines:
        return None
    return Part(None, tuple(lines), sends=is_new, sent=lambda shown: keep.absence_told(conn, member_id, shown, today))
