"""A parent is away for some days (part W6-2).

"Ich bin Dienstag bis Donnerstag weg" shows the own steps of these days: what moss has proposed waits until the day
after the journey, the rest is offered to the other parent. A step stays with the traveller until the other one takes
it.

- A private step is never offered and stands in no text for the other parent, also not as a number.
- Before the yes the traveller reads that the other parent will read of the journey. moss never asks why.
- The other parent reads of it in the morning briefing, never in a message of its own.
- "Wir sind ... im Urlaub" and "Jonas ist ... auf Dienstreise" (part W8-2) are entered for both or for the other one.
  Nothing is put off or offered then, and the other one reads who has entered it. Why somebody is away is not kept.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss import (
    agenda,
    auth,
    briefing,
    chat_care,
    chat_dates,
    chat_plans,
    confirm,
    keep,
    memory,
    parse,
    scheduler,
    thinking,
)
from moss.agenda import Item
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.chat_load import called, day_at_home, latest_day, numbers, open_steps, overdue
from moss.chat_plans import Command, Day, DayAsk
from moss.cli_text import ENTRY_FAILED_TEXT, quote
from moss.keep import Absence, Done
from moss.memory import Gathered, Give, Journey, PutOff
from moss.scheduler import TZ
from moss.structure import below

MOST_DAYS: Final = 60
MAX_NOTE: Final = 500
GAP: Final = chat_plans.GAP

NOT_POSSIBLE_TEXT: Final = (
    f"Diese Tage gehen nicht: Sie dürfen nicht vorbei sein, und mehr als {MOST_DAYS} am Stück kann ich nicht."
)
WHICH_DAYS_TEXT: Final = "Schreib die Tage dazu: Ich bin Samstag bis Sonntag weg"
NOT_THE_WRITER_TEXT: Final = "Die Notiz schreibt, wer verreist."
TOO_LATE_TEXT: Final = "Das nächste Morgenbriefing kommt dafür zu spät, sag es {him} bitte selbst."
NOTE_CHARACTER_TEXT: Final = "Ein Zeichen darin kann ich nicht speichern, die Notiz ist nicht gespeichert."

# The whole message and nothing else: "Ich bin am Freitag nicht da, erinnere mich ..." is a reminder.
_AWAY: Final = re.compile(r"(?:ich\s+)?bin\s+(.+?)\s+(?:weg|verreist|unterwegs|nicht da)\s*[.!]*", re.IGNORECASE)
_UNTIL: Final = re.compile(r"\s+bis\s+(?:zum\s+|einschließlich\s+)*", re.IGNORECASE)
_DASH: Final = re.compile(r"\s*[-–—]\s*")
_OPEN_END: Final = re.compile(r"ab\s+(.+)", re.IGNORECASE)
_ONLY_END: Final = re.compile(r"(?:noch\s+)?bis\s+(?:zum\s+|einschließlich\s+)*(.+)", re.IGNORECASE)
_FROM: Final = re.compile(r"(?:vom|von|ab)\s+", re.IGNORECASE)
_SHORT_DAY: Final = re.compile(rf"\b({'|'.join(chat_plans._WEEKDAYS)})\b\.?", re.IGNORECASE)
_A_DATE: Final = re.compile(rf"(?:(?:am|vom|von|den|dem|der)\s+)*{thinking._SPAN_DAY}", re.IGNORECASE)
_A_YEAR: Final = re.compile(r"(?<!\d)20\d\d(?!\d)")
# Words for days that nobody here reads. Only such words: "am Dienstag nicht weg", "um 15 Uhr weg" are something else.
_DAY_WORD: Final = rf"(?:über)?morgen|heute|wochenende|woche|{'|'.join(parse._WEEKDAYS)}|\d{{1,2}}\.(?:\d{{1,2}}\.?)?"
_BESIDE: Final = (
    r"am|an|im|in|ab|vom|von|bis|zum|das|der|den|dem|die|und|ganze|übers?"
    r"|(?:über)?nächste[nrs]?|kommende[nrs]?|diese[nrs]?"
)
_VAGUE: Final = re.compile(
    rf"(?:(?:{_BESIDE})[\s,]+)*(?:{_DAY_WORD})(?:[\s,]+(?:{_BESIDE}|{_DAY_WORD}))*", re.IGNORECASE
)
# Also in a sentence about both or about the other parent. "Klinik" or "Kur" is not in it: that is health.
_AWAY_WORDS: Final = (
    r"(?:weg|verreist|unterwegs|nicht da|nicht zu ?hause|(?:im|in den) urlaub|auf reisen|auf montage|auf fortbildung"
    r"|auf (?:einer |der )?(?:dienst|gesch(?:ä|ae)fts)?reise)"
)
# "an der Ostsee", "in den Bergen", "auf Sylt", "in Berlin". A place alone says too little, so only with a first and a
# last day. Never a house for the ill, a school or the work: these are no journey, or nobody's business.
_PLACE: Final = (
    r"(?:(?:an der|am|an die|ans) (?:\w*see|\w*k(?:ü|ue)ste|meer|strand)|(?:in den|in die) (?:bergen?|alpen|\w*bergen)"
    r"|(?:auf|in|nach) (?!der |den |dem |die |das |einer |reha\b|behandlung|quarant|elternzeit|schule|arbeit"
    r"|hause|therapie|haft|ordnung|montage)[^\W\d]{4,})"
)
_TO: Final = r"(?: bis | ?[-–—])"
_VERB: Final = r"(?:ist|sind|bin|f(?:ä|ae)hrt|fahren|fahre|fliegt|fliegen|fliege)"
_WHO: Final = r"(?P<who>[^\W\d]+(?: und [^\W\d]+)?)"
_SENTENCES: Final = tuple(
    re.compile(rf"{form}\s*[.!]*", re.IGNORECASE)
    for form in (
        rf"{_WHO} {_VERB} (?P<when>.+?) {_AWAY_WORDS}",
        rf"{_WHO} {_VERB} {_AWAY_WORDS},? (?P<when>.+?)",
        rf"(?P<when>.+?) {_VERB} {_WHO} {_AWAY_WORDS}",
        rf"{_WHO} {_VERB} (?P<when>.+?{_TO} ?.+?) {_PLACE}",
        rf"{_WHO} {_VERB} {_PLACE} (?P<when>.+?{_TO} ?.+?)",
    )
)
_NO_SUBJECT: Final = re.compile(r"(?:bin|fahre|fliege)\s(?!ich\b)", re.IGNORECASE)  # "bin bis Mittwoch auf Dienstreise"
_BESIDE_WHEN: Final = re.compile(r"\A(?:beide|alle|zusammen|dann)\s+|\s+(?:beide|alle|zusammen)\Z", re.IGNORECASE)
_WEEK: Final = re.compile(
    r"(?:in der |die )?(?:(?P<this>diese)|(?P<after>(?:ü|ue)bern(?:ä|ae)chste)|n(?:ä|ae)chste|kommende)[nr]? woche",
    re.IGNORECASE,
)
_WEEKEND: Final = re.compile(r"(?:am |dieses |das )*wochenende", re.IGNORECASE)
_OF_A_WEEK: Final = re.compile(  # what stands beside "nächste Woche"; the short names are written out before
    rf"(?:(?:von|vom|am) )?(?P<first>{'|'.join(parse._WEEKDAYS)})"
    rf"(?:(?:{_TO}(?:zum )?| ?(?P<both>und|,) ?) ?(?P<last>{'|'.join(parse._WEEKDAYS)}))?",
    re.IGNORECASE,
)
_MOST_INSIDE: Final = 6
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
        return _somebody_away(conn, member_id, " ".join(text.split()), now)
    found = _days(away[1], now) or (WHICH_DAYS_TEXT if _VAGUE.fullmatch(away[1]) else None)
    return _ask(conn, member_id, *found, now) if isinstance(found, tuple) else found


def is_order(text: str, now: int) -> bool:
    """ "Ich bin 12. bis 14.3. weg", with days that are clear."""
    away = _AWAY.fullmatch(" ".join(text.split()))
    return away is not None and isinstance(_days(away[1], now), tuple)


# ---- both, or the other one --------------------------------------------------------------------------------------


def _somebody_away(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """Only a sentence about parents, with days that can be read. Everything else is not ours."""
    if _NO_SUBJECT.match(text) is not None:
        text = f"ich {text}"
    for form in _SENTENCES:
        m = form.fullmatch(text)
        who = None if m is None else _who_is_meant(conn, member_id, m["who"])
        if m is None or not who:
            continue
        when = _BESIDE_WHEN.sub("", m["when"])
        found = _week(when, now)
        is_week = found is not None
        found = found or _days(when, now)
        if found is None:
            continue
        if who == (member_id,):
            return (
                _ask(conn, member_id, *found, now)
                if isinstance(found, tuple) and not is_week
                else (WHICH_DAYS_TEXT if isinstance(found, tuple) else found)
            )
        subject = _subject(conn, member_id, who)
        if isinstance(found, str):
            return found.replace("Ich bin", subject)  # the examples in it
        return _ask_for(conn, member_id, who, subject, *found, now, is_week=is_week)
    return None


def _who_is_meant(conn: sqlite3.Connection, member_id: int, typed: str) -> tuple[int, ...]:
    """The parents these words name, () if one of them is somebody else."""
    other, who = _other(conn, member_id), set[int]()
    for word in typed.casefold().split(" und "):
        if word == "wir":
            who |= {member_id, *([] if other is None else [other])}
        elif word == "ich":
            who.add(member_id)
        elif other is not None and word in chat_care._names_of(conn, member_id, other):
            who.add(other)
        else:
            return ()
    return tuple(sorted(who, key=lambda one: one != member_id))


def _subject(conn: sqlite3.Connection, member_id: int, who: Sequence[int]) -> str:
    if len(who) > 1:
        return "Wir sind"
    return f"{_start(_he(conn, member_id, who[0]))} ist"


def _he(conn: sqlite3.Connection, member_id: int, other: int) -> str:
    return chat_plans._first_name(conn, member_id, other) or "der andere Elternteil"


def _week(when: str, now: int) -> tuple[date, date] | None:
    """A whole week or weekend, of the one that runs only what is ahead."""
    today = _today(now)
    monday = today - timedelta(days=today.weekday())
    if _WEEKEND.fullmatch(when) is not None:
        return max(monday + timedelta(days=5), today), monday + timedelta(days=6)
    m = _WEEK.fullmatch(when)
    if m is None:
        return None
    monday += timedelta(weeks=0 if m["this"] else 2 if m["after"] else 1)
    return max(monday, today), monday + timedelta(days=6)


def _ask_for(
    conn: sqlite3.Connection,
    member_id: int,
    who: tuple[int, ...],
    subject: str,
    first: date,
    last: date,
    now: int,
    *,
    is_week: bool,
) -> str:
    today = _today(now)
    said = "Ihr seid" if len(who) > 1 else subject
    for one in keep.absences(conn, member_id, first, last):
        if one.member_id in who:
            them = "Du bist" if one.member_id == member_id else _subject(conn, member_id, (one.member_id,))
            known = f"{them} bei mir schon weg {_end_of(_span_words(one.first_on, one.last_on, today))}"
            return f"{known} Hat sich das geändert, schreib zuerst: Vergiss {one.number}."
    if not confirm.gather(conn, member_id, Gathered("away", Journey(first, last, who=who)), now):
        raise RuntimeError("nothing to ask about")
    lines = [f"{said} weg {_end_of(_span_words(first, last, today))}"]
    if inside := _inside(conn, member_id, who, first, last, today):
        more = len(inside) - _MOST_INSIDE
        named = "; ".join(inside[:_MOST_INSIDE]) + (f" und {more} weitere" if more > 0 else "")
        lines.append(_end_of(f"In die Zeit fällt: {named}"))
    other = next(one for one in who if one != member_id)
    lines.append(f"{_start(_he(conn, member_id, other))} liest im Morgenbriefing, dass du das eingetragen hast.")
    lines.append("Passt das so?")
    if is_week:
        lines.append(f"Genauer: {_exact(conn, member_id, who, subject, first, last, now)}")
    return below(*lines)


def _exact(
    conn: sqlite3.Connection, member_id: int, who: tuple[int, ...], subject: str, first: date, last: date, now: int
) -> str:
    """The sentence with days: those of a journey in the calendar that names this parent, else gaps."""
    names = chat_care._names_of(conn, member_id, who[0]) if len(who) == 1 else set()
    for one in briefing.appointments(conn, member_id, first, last):
        if _is_journey_of(one, names) and one.last_day is not None and one.day >= _today(now):
            days = (chat_plans._typed_day(day, now) for day in (one.day, one.last_day))
            return f"{subject} vom {' bis '.join(days)} weg"
    return f"{subject} vom {GAP} bis {GAP} weg"


def _is_journey_of(one: briefing.Appointment, names: set[str]) -> bool:
    return one.last_day is not None and bool(names & {*chat_care._form(one.title).split()})


def _inside(
    conn: sqlite3.Connection, member_id: int, who: tuple[int, ...], first: date, last: date, today: date
) -> list[str]:
    """What this parent knows of these days: appointments, the steps of who is away, and of both also the rhythms. The
    journey itself, as it stands in the calendar, is not in the way of anything."""
    names = {name for one in who for name in chat_care._names_of(conn, member_id, one)}
    found = [
        (one.day, f"{quote(one.title)}{chat_dates.beside(conn, member_id, one)}", one.end)
        for one in briefing.appointments(conn, member_id, first, last)
        if not _is_journey_of(one, names)
    ]
    for _, item in agenda._steps(conn, member_id, today, None):
        if item.on is not None and first <= item.on <= last and (len(who) > 1 or item.member_id in who):
            found.append((item.on, briefing._step(conn, member_id, item), item.on))
    if len(who) > 1:
        found += [(day, quote(rhythm.text), day) for rhythm, day in agenda.terms(conn, member_id, first, last)]
    days = dict[str, list[str]]()
    for day, name, end in sorted(found):
        until = "" if end == day else f" bis {chat_plans.day_words(end, today)}"
        days.setdefault(name, []).append(f"{chat_plans.day_words(day, today)}{until}")
    return [f"{name}, {', '.join(when)}" for name, when in days.items()]


# ---- the days ----------------------------------------------------------------------------------------------------


def _days(when: str, now: int) -> tuple[date, date] | str | None:
    """First and last day, a question or the reason why not, or None: these words name no days."""
    today = _today(now)
    if (of_a_week := _days_of_a_week(when, today)) is not None:
        return _checked(*of_a_week, when, now)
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
    if isinstance(last, DayAsk) and first.day == today:  # "bis Freitag" on a Friday
        return _which(*(_as_message(today, until, now) for until in last.options))
    return _checked(first.day, ends[0], when, now)


def _days_of_a_week(when: str, today: date) -> tuple[date, date] | None:
    """ "nächste Woche Di bis Do", or the week behind the days. The weeks begin on Monday.

    Of a time that runs already only what is ahead. "Diese Woche Di bis Do", written on a Sunday, is the week that
    begins tomorrow: nobody tells of a journey that is over.
    """
    week = _WEEK.search(when)
    if week is None or (week.start() and week.end() < len(when)):
        return None
    beside = _SHORT_DAY.sub(_in_full, (when[: week.start()] or when[week.end() :]).strip(" ,"))
    m = _OF_A_WEEK.fullmatch(beside)
    if m is None:
        return None
    begin, end = (parse._WEEKDAYS.index((day or m["first"]).lower()) for day in (m["first"], m["last"]))
    if m["both"] and end != begin + 1:
        return None
    monday = today + timedelta(weeks=0 if week["this"] else 2 if week["after"] else 1, days=-today.weekday())
    first = monday + timedelta(days=begin)
    last = first + timedelta(days=(end - begin) % 7 or (7 if m["last"] else 0))  # "Mo bis Mo" is eight days
    if last < today and today.weekday() == 6:
        first, last = first + timedelta(weeks=1), last + timedelta(weeks=1)
    return (max(first, today) if last >= today else first), last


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

    waits: dict[date, list[str]]  # by the new day
    deadlines: list[str]
    too_late: list[str]  # proposals that cannot wait until after the journey
    private: list[str]
    both_away: list[str]
    not_read: list[str]  # the other parent reads of the journey only after their day
    alone: list[str]
    shared: list[str]  # of both or of nobody
    moves: list[PutOff]
    offers: list[Give]
    late: list[Item]  # from before, when the journey begins today


def _ask(conn: sqlite3.Connection, member_id: int, first: date, last: date, now: int) -> str:
    today = _today(now)
    for one in keep.absences(conn, member_id, first, last):
        if one.member_id == member_id:
            days = _span_words(one.first_on, one.last_on, today)
            known = f"Du bist bei mir schon weg {_end_of(days)}"
            return f"{known} Hat sich das geändert, schreib zuerst: Vergiss {one.number}."
    other = _other(conn, member_id)
    sorted_ = _sort(conn, member_id, other, first, last, now)
    named_parts = [
        (f"Kann warten, ich lege es auf {chat_plans.day_words(day, today)}", found)
        for day, found in sorted(sorted_.waits.items())
    ]
    named_parts.append(("Bleibt bei dir", sorted_.alone))
    if other is not None:
        him, he = called(conn, member_id, other, "dem"), called(conn, member_id, other)
        named_parts += [
            (f"Biete ich {him} an, es hat eine Frist", sorted_.deadlines),
            (f"Biete ich {him} an, nach deiner Reise ist es zu spät", sorted_.too_late),
            ("Bleibt bei dir, nur du siehst es", sorted_.private),
            (f"Bleibt bei dir, {he} ist dann auch weg", sorted_.both_away),
            (f"Bleibt bei dir, {he} liest es zu spät, sag es bitte selbst", sorted_.not_read),
        ]
    named_parts.append(("Gehört euch beiden oder noch niemandem", sorted_.shared))
    named_parts += _offered_to(conn, member_id, first, last, today)
    there = "An dem Tag" if first == last else "In den Tagen"
    has_steps = any(found for _, found in named_parts)
    lines = [
        f"Du bist weg {_end_of(_span_words(first, last, today))} "
        f"{there} liegt bei dir{':' if has_steps else ' kein Schritt.'}"
    ]
    lines += [f"{heading}: {'; '.join(found)}" for heading, found in named_parts if found]
    lines += overdue(sorted_.late)
    if other is not None:
        if sorted_.offers:
            lines.append(f"Bis {he} annimmt, bleibt es deins.")
        lines.append(_who_reads(conn, member_id, other, first, last, now))
    care = chat_care.leaves_open(conn, member_id, Absence(0, member_id, first, last, None, False), today)
    lines += [] if care is None else [care]
    journey = Journey(first, last, tuple(sorted_.moves), tuple(sorted_.offers))
    if not confirm.gather(conn, member_id, Gathered("away", journey), now):
        raise RuntimeError("nothing to ask about")
    lines.append("Soll ich es so machen?")
    return below(*lines)


def _sort(conn: sqlite3.Connection, member_id: int, other: int | None, first: date, last: date, now: int) -> _Sorted:
    today = _today(now)
    found = _Sorted({}, [], [], [], [], [], [], [], [], [], [])
    away = [one for one in keep.absences(conn, member_id, first, last) if one.member_id == other]
    reads = None if other is None else _reads_on(first, last, now)
    for item, plan, put_off in open_steps(conn, member_id, today, last):
        due, name = item.on or put_off.due_on, briefing._step(conn, member_id, item)
        dated = _dated(conn, member_id, item, today)
        is_private = _is_private(conn, member_id, item.number)  # then nobody else can do it, also if nobody has it
        is_own = other is None or item.owner == "member" or is_private
        if due < first:
            if is_own and first == today:
                found.late.append(item)
            continue
        if not is_own:
            found.shared.append(dated)
            continue
        after = day_at_home(conn, member_id, last + timedelta(days=1), due, latest_day(plan, put_off.due_on))
        if not item.fixed and after is not None:
            found.waits.setdefault(after, []).append(name)
            found.moves.append(replace(put_off, new_on=after))
        elif other is None:
            found.alone.append(dated)
        elif is_private:
            found.private.append(dated)
        elif any(one.first_on <= due <= one.last_on for one in away):
            found.both_away.append(dated)
        elif reads is None or due < reads:
            found.not_read.append(dated)
        else:
            (found.deadlines if item.fixed else found.too_late).append(dated)
            found.offers.append(Give(item.number, put_off.due_on, bool(item.fixed), put_off.target_on, other))
    return found


def _offered_to(
    conn: sqlite3.Connection, member_id: int, first: date, last: date, today: date
) -> list[tuple[str, list[str]]]:
    """What the other parent has offered to this one for days on which now both are away."""
    offers = keep.offers(conn, member_id, today)
    found = [
        (offers[item.number].by, _dated(conn, member_id, item, today))
        for _, item in agenda._steps(conn, member_id, today, None)
        if item.number in offers and offers[item.number].to == member_id
        if item.on is not None and first <= item.on <= last
    ]
    if not found:
        return []
    return [(f"Dir angeboten, {called(conn, member_id, found[0][0])} ist auch weg", [text for _, text in found])]


def _dated(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    return briefing._step(conn, member_id, item, f", {chat_plans.day_words(item.on or today, today)}")


def _is_private(conn: sqlite3.Connection, member_id: int, step: int) -> bool:
    found = memory.find_step(conn, member_id, step)
    return found is None or found[0].private


def _other(conn: sqlite3.Connection, member_id: int) -> int | None:
    return next((one for one, is_active in auth.parents(conn).items() if is_active and one != member_id), None)


def _reads_on(first: date, last: date, now: int) -> date | None:
    """The first morning briefing of the other parent that can surely speak of the journey. None: it is over before.

    Their own time is theirs: nothing here may depend on it, or this parent could read it from the answer."""
    at = datetime.fromtimestamp(now, TZ)
    is_ahead = at.time() < scheduler.EARLIEST_MORNING
    day = max(first, at.date() if is_ahead else at.date() + timedelta(days=1))
    return day if day <= last else None


def _in_briefing(word: Literal["ab", "am"], day: date, first: date, now: int) -> str:
    """ "ab Di 19.01. im Morgenbriefing". Of a journey that has begun the next one tells, and nobody knows its day."""
    if first <= _today(now):
        return "im nächsten Morgenbriefing"
    return f"{word} {chat_plans.day_words(day, _today(now))} im Morgenbriefing"


def _who_reads(conn: sqlite3.Connection, member_id: int, other: int, first: date, last: date, now: int) -> str:
    day, he = _reads_on(first, last, now), _start(called(conn, member_id, other))
    if day is None:
        him = called(conn, member_id, other, "dem")
        return f"{he} kann bei mir lesen, dass du weg bist. {TOO_LATE_TEXT.format(him=him)}"
    return f"{he} liest {_in_briefing('ab', day, first, now)}, dass du weg bist."


def _start(text: str) -> str:
    return text[:1].upper() + text[1:]


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


# ---- after the yes -----------------------------------------------------------------------------------------------


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    entered = [one for number in done.numbers if (one := _journey(conn, member_id, number)) is not None]
    if any(one.from_member is not None for one in entered):
        return _entered(conn, member_id, entered, _today(now))
    [number] = done.numbers
    journey = _journey(conn, member_id, number)
    care = None if journey is None else chat_care.how_to_fill(conn, member_id, journey, _today(now))
    said = _noted(conn, member_id, done, number, journey, now)
    return below(said, care)


def _entered(conn: sqlite3.Connection, member_id: int, entered: Sequence[Absence], today: date) -> str:
    """After the yes for both or for the other one."""
    who = tuple(one.member_id for one in entered)
    said = "Ihr seid" if len(who) > 1 else _subject(conn, member_id, who)
    lines = [f"Notiert: {said} weg {_end_of(_span_words(entered[0].first_on, entered[0].last_on, today))}"]
    if len(entered) == 1:
        return f"{lines[0]} Ändert sich was, schreib: Vergiss {entered[0].number}"
    names = [
        f"Vergiss {one.number} ({'du' if one.member_id == member_id else _he(conn, member_id, one.member_id)})"
        for one in entered
    ]
    return f"{lines[0]} Ändert sich was, schreib: {' und '.join(names)}"


def _noted(conn: sqlite3.Connection, member_id: int, done: Done, number: int, journey: Absence | None, now: int) -> str:
    said = ["Notiert."]
    if done.offered:
        him = called(conn, member_id, done.offered[0][1], "dem")
        steps = numbers((step for step, _ in done.offered[:-1]))
        steps += f"{' und ' if steps else ''}{done.offered[-1][0]}"
        said.append(f"{steps} {'ist' if len(done.offered) == 1 else 'sind'} {him} angeboten.")
    other = _other(conn, member_id)
    day = None if other is None or journey is None else _reads_on(journey.first_on, journey.last_on, now)
    if other is None or journey is None or day is None:
        return " ".join([*said, f"Ändert sich was, schreib: Vergiss {number}."])
    he, when = called(conn, member_id, other), _in_briefing("am", day, journey.first_on, now)
    said.append(f"Gibt es etwas, das nur du weißt? Schreib: Notiz {number}: {GAP}, {he} liest es {when}.")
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
        return f"Die Notiz ist zu lang, {len(note)} Zeichen, höchstens {MAX_NOTE} gehen. Gespeichert ist sie nicht."
    try:
        is_kept = keep.set_absence_note(conn, member_id, number, note)
    except memory.EntryError:
        return NOTE_CHARACTER_TEXT
    kept = _journey(conn, member_id, number)
    if not is_kept or kept is None or kept.note is None:
        return ENTRY_FAILED_TEXT
    said, other = f"Notiert: {quote(kept.note)}.", _other(conn, member_id)
    if other is None:
        return said
    day = _reads_on(kept.first_on, kept.last_on, now)
    if day is None:
        him = called(conn, member_id, other, "dem")
        return f"{said} {TOO_LATE_TEXT.format(him=him)}"
    he = _start(called(conn, member_id, other))
    return f"{said} {he} liest es {_in_briefing('am', day, kept.first_on, now)}."


def _shown(conn: sqlite3.Connection, member_id: int, journey: Absence, now: int) -> str:
    today = _today(now)
    who = "Du bist" if journey.member_id == member_id else f"{_start(called(conn, member_id, journey.member_id))} ist"
    said = [f"{journey.number}: {who} weg {_end_of(_span_words(journey.first_on, journey.last_on, today))}"]
    if (by := entered_by(conn, member_id, journey)) is not None:
        said.append(f"Von {by} eingetragen.")
    if journey.note is not None:
        said.append(f"Notiz: {quote(journey.note)}.")
    return " ".join([*said, *_offered(conn, member_id, journey, today)])


def entered_by(conn: sqlite3.Connection, member_id: int, journey: Absence) -> str | None:
    """The parent who has entered it for somebody else, as this one may read it."""
    if journey.from_member is None:
        return None
    return "dir" if journey.from_member == member_id else called(conn, member_id, journey.from_member, "dem")


def _offered(conn: sqlite3.Connection, member_id: int, journey: Absence, today: date) -> list[str]:
    offered = {one.step_id for one in keep.offers(conn, member_id, today).values() if one.absence == journey.number}
    steps = [item for _, item in agenda._steps(conn, member_id, today, None) if item.number in offered]
    if not steps:
        return []
    steps.sort(key=agenda._by_day)
    said = "; ".join(_dated(conn, member_id, item, today) for item in steps)
    is_mine = journey.member_id == member_id
    take = [] if is_mine else [f"Übernehmen: ich {numbers((item.number for item in steps), ' ')}."]
    return [f"Angeboten: {_end_of(said)}", *take]


# ---- the morning of the other parent -----------------------------------------------------------------------------


def daily(conn: sqlite3.Connection, member_id: int, today: date, last: date | None, now: int) -> Part | None:
    """The block of the morning. `last`: the day of the last one. None: nothing to say.

    All of it once, and again after a new note; that alone is worth a briefing. On the other days one short line. What
    the other parent has entered for this one stands in the next briefing, once, and not only when the journey begins.
    """
    lines, is_new = [], False
    for one in keep.absences(conn, member_id, today, date.max):
        by = entered_by(conn, member_id, one)
        if one.member_id == member_id and by is not None and not one.is_told:
            days = _end_of(_span_words(one.first_on, one.last_on, today))
            text = f"Du bist weg {days} Von {by} eingetragen. Stimmt das nicht, schreib: Vergiss {one.number}"
            lines.append(Line(text, one.number))
            is_new = True
    for one in keep.absences(conn, member_id, today, today):
        if one.member_id == member_id:
            continue
        until = "heute" if one.first_on == one.last_on else f"bis {chat_plans.day_words(one.last_on, today)}"
        said = [f"{_start(called(conn, member_id, one.member_id))} ist {until} weg."]
        if one.is_told or one.from_member == member_id:  # who has entered it knows it
            said += [] if one.note is None else [f"Notiz: zeig {one.number}."]
            if not one.is_told and one.note is None and _offered(conn, member_id, one, today):
                said.append(f"Angeboten: zeig {one.number}.")  # nobody else has told of these
            lines.append(Line(" ".join(said)))
            continue
        said += [] if one.note is None else [f"Dazu die Notiz: {quote(one.note)}."]
        lines.append(Line(" ".join([*said, *_offered(conn, member_id, one, today)]), one.number))
        is_new = True
    if not lines:
        return None
    return Part(None, tuple(lines), sends=is_new, sent=lambda shown: keep.absence_told(conn, member_id, shown, today))
