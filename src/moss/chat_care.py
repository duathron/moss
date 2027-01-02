"""The days on which nobody is there for the children (part W6-5).

- "Kita zu: 7.5., 2.8. bis 20.8. (Anna)", "Betreuung 7.5.: Oma" and "Betreuung" alone. Everything else is not ours.
- In doubt a day is open. Letters give reasons in brackets, so a bracket is somebody only if moss knows who that is.
  After "Betreuung 7.5.:" any name will do, but nothing that is a doubt or only a part of the time. A parent who is
  away on that day is not there.
- Only Monday to Friday counts, and a weekend does not end a gap. A day is open if one institution that is closed then
  has nobody. A day that is closed twice for the same institution counts once.
- One day that cannot be read, and nothing of the message is taken over. The question names every day and everybody who
  would be stored; only the yes stores them (`keep.carry_out`).
- Both parents read the same map, but each only appointments from calendars this parent sees. Nothing goes to Claude.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Final

from moss import briefing, chat_dates, chat_facts, chat_plans, confirm, keep, memory, parse, structure
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import UNDONE_TEXTS, quote
from moss.keep import FREE_FROM, Absence, Closure, Done
from moss.memory import Care, Closing, Covering, Fact, Gathered, Section
from moss.scheduler import TZ
from moss.store import CALENDAR_AHEAD, person_of
from moss.visible import plain

LONGEST: Final = 183  # days of one range. "20.8. bis 2.8." would be almost a year: the end is before the beginning
MOST: Final = 400  # ranges, or days with somebody, in one question
MOST_WHO: Final = 60
IN_ONE_LINE: Final = 3  # so many ranges stand in one line, more get a line each
MOST_DATES: Final = 5  # lines with appointments
MOST_NAMED: Final = 5  # brackets, or closures that are stored already, in one line
SHOWN: Final = 60  # characters of something that cannot be read
FIRST_NOTICE: Final = range(36, 43)  # days from the Sunday of a weekly briefing to the first day of a gap

EXAMPLE: Final = "Kita zu: 7.5., 2.8. bis 20.8."
COVER_EXAMPLE: Final = "Betreuung 7.5.: Oma"
UNREAD_TEXT: Final = "{text} kann ich nicht als Tag lesen. Schreib zum Beispiel: {example}"
WHEN_TEXT: Final = f"Welche Tage? Schreib zum Beispiel: {EXAMPLE}"
WHERE_TEXT: Final = "Welche Kita oder Schule? Schreib zum Beispiel: Kita zu{year}: 7.5., 2.8. bis 20.8."
PAST_TEXT: Final = "Schon vorbei: {days}. Übernommen habe ich nichts."
SKIPPED_TEXT: Final = "Schon vorbei, zählt nicht: {days}"
TWICE_TEXT: Final = "Für {day} hast du zweimal etwas anderes geschrieben. Übernommen habe ich nichts."
NOBODY_TEXT: Final = (
    "Nicht als Person genommen: {names}. Ist doch jemand da, schreib nach dem Ja zum Beispiel: {command}"
)
KNOWN_TEXT: Final = "Steht schon bei mir: {closures}"
FAR_TEXT: Final = "{text} ist mir zu weit weg, ich plane höchstens 18 Monate voraus. Übernommen habe ich nichts."
MANY_TEXT: Final = "Das ist zu viel auf einmal. Schick es mir bitte in mehreren Nachrichten."
WEEKEND_TEXT: Final = "Wochenende, zählt nicht: {days}"
COLON_TEXT: Final = f"Da fehlt ein Doppelpunkt. Schreib zum Beispiel: {COVER_EXAMPLE}"
WHO_TEXT: Final = f"Wer ist dann da? Schreib zum Beispiel: {COVER_EXAMPLE}"
WHO_FAILED_TEXT: Final = (
    f"Wer da ist, kann ich so nicht festhalten. Schreib es bitte kurz, zum Beispiel: {COVER_EXAMPLE}"
)
UNSURE_TEXT: Final = (
    "Bei {text} bin ich mir nicht sicher, wer wann da ist. Schreib nur den Namen und jeden Zeitraum für sich, "
    f"zum Beispiel: {COVER_EXAMPLE}"
)
NOT_CLOSED_TEXT: Final = "An dem Tag steht bei mir keine Schließzeit."
NONE_CLOSED_TEXT: Final = "An diesen Tagen steht bei mir keine Schließzeit."
REST_TEXT: Final = "An den anderen Tagen steht bei mir keine Schließzeit."
NOTHING_TEXT: Final = f"Bei mir steht noch keine Schließzeit. Schreib zum Beispiel: {EXAMPLE}"
SAME_TEXT: Final = "Das steht schon so bei mir."
ASK_TEXT: Final = "Soll ich das so festhalten?"
ALL_CLEAR_TEXT: Final = "Für alle Tage steht jemand da."
KEPT_TEXT: Final = "Notiert."
DATES_TEXT: Final = "In deinen und den gemeinsamen Kalendern steht dann"
NUMBERS_TEXT: Final = "Alle Nummern: Was weißt du über Betreuung?"

_NAMES: Final = {
    "kita": "Kita",
    "kindergarten": "Kita",
    "krippe": "Krippe",
    "schule": "Schule",
    "hort": "Hort",
    "betreuung": "Betreuung",
}
_CLOSING_DAYS: Final = r"schlie(?:ß|ss)(?:ungs)?(?:tage|zeiten|zeit|ungen)"
_CLOSED: Final = re.compile(
    rf"\s*(?P<name>{'|'.join(_NAMES)})(?:\s+(?:zu|geschlossen)|[\s-]\s*{_CLOSING_DAYS})\b"
    r"(?:\s+(?P<year>20\d\d)\b)?\s*(?P<colon>:)?(?P<days>.*)",
    re.IGNORECASE | re.DOTALL,
)
# In a sentence: "Kita ist am Freitag zu", "am Freitag hat die Kita geschlossen".
_IN_A_SENTENCE: Final = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"(?:(?:die|der|unsere?)\s+)?(?P<name>{'|'.join(_NAMES)})\s+(?:ist|hat|bleibt|macht)\s+(?P<days>.+?)"
        r"\s+(?:zu|geschlossen)[.!\s]*",
        rf"(?P<days>.+?)\s+(?:ist|hat|bleibt|macht)\s+(?:(?:die|der|unsere?)\s+)?(?P<name>{'|'.join(_NAMES)})"
        r"\s+(?:zu|geschlossen)[.!\s]*",
    )
)
# The beginning of a letter: "Unsere Schließtage 2027: 7.5." says when, and not where.
_LETTER: Final = re.compile(
    rf"(?:[^:]*\b{_CLOSING_DAYS}\b[^:]*:(?!\d\d)|\s*{_CLOSING_DAYS}(?:\s+20\d\d)?\s)(?P<days>.*)",
    re.IGNORECASE | re.DOTALL,
)
# Neither has two neighbours that take the same characters: a message of spaces only would stop moss for a minute.
_COVERED: Final = re.compile(r"\s*betreuung\s([^:]+):(?!\d\d)(.*)", re.IGNORECASE | re.DOTALL)
_NO_COLON: Final = re.compile(r"\s*betreuung\s([^:]*\d\.?)\s([^\d:?]+)", re.IGNORECASE)
_TITLED: Final = re.compile(r"(?:Frau|Herr) [A-ZÄÖÜ][\w-]+")
_SHOW: Final = re.compile(r"\s*(?:betreuung|lückenkarte)\s*[.!?]?\s*", re.IGNORECASE)

# ---- who is somebody ----
_OPEN: Final = frozenset(("offen", "noch offen", "wieder offen", "niemand", "noch niemand", "keiner"))
_NOBODY: Final = re.compile(  # after "Betreuung 7.5.:"
    r"(?:noch )?(?:nicht|kein|keine|keinen|keiner|unklar|ungeklaert|ungeklärt|unbekannt)\b.*"
    r"|(?:ich )?wei(?:ß|ss)(?: ich)?(?: es)?(?: noch)? nicht\b.*",
    re.IGNORECASE,
)
_CARERS: Final = chat_facts._CALLED | chat_facts._set(
    """mama papa uroma uropa grosseltern grossmutter grossvater babysitter babysitterin tagesmutter tagesvater
    kinderfrau aupair notgruppe ferienbetreuung"""
)
_TOGETHER: Final = re.compile(r"[,;&+/]|\bund\b", re.IGNORECASE)
# Not one of them belongs to a name. With "von" and "Jan" it is different.
_DOUBTS: Final = frozenset(
    (
        *parse._WEEKDAYS,
        *(f"{day}s" for day in parse._WEEKDAYS),
        *(day[:2] for day in parse._WEEKDAYS),
        *parse._DAY_OFFSET,
        *parse._PARTS,
        *"bis ab nur erst uhr stundenweise halbtags wochenende außer ausser oder falls wenn vielleicht evtl".split(),
        *"eventuell wahrscheinlich vermutlich hoffentlich".split(),
    )
)

_SHORT: Final = tuple(name[:2] for name in parse._WEEKDAYS)
_WEEKDAY: Final = f"(?:{'|'.join((*parse._WEEKDAYS, *_SHORT))})"
_AFTER_WEEKDAY: Final = re.compile(rf"\b({_WEEKDAY})\.?,\s*(?=\d)", re.IGNORECASE)  # "Fr, 7.5." is one day
_NEXT: Final = re.compile(r"(?:[,;\n]|\bund\b)(?![^()]*\))", re.IGNORECASE)  # not the one in "(Oma, Opa)"
_WITH_WHO: Final = re.compile(r"([^()]*)\(([^()]*)\)\W*")
_RANGE: Final = re.compile(r"(.+?)\s*(?:\bbis(?: zum| einschließlich)?\b|[-–—])\s*(.+)", re.IGNORECASE)
_BEFORE: Final = re.compile(r"(?:am|vom|von|ab|den|dem)\s+", re.IGNORECASE)
_NO_END: Final = re.compile(r"(?:vom|von|ab)\s+(?:dem\s+|den\s+)?", re.IGNORECASE)  # with one day behind it
_BEFORE_DATE: Final = rf"(?:(?P<weekday>{_WEEKDAY})\.? (?:den |dem )?)?(?P<d>\d{{1,2}})"
_DATE: Final = re.compile(
    rf"{_BEFORE_DATE}\. ?(?:(?P<m>\d{{1,2}})(?:\.(?: ?(?P<y>\d{{4}}))?)?"
    rf"|(?P<month>{chat_plans._MONTH_WORD})\.?(?: (?P<yn>\d{{4}}))?)",
    re.IGNORECASE,
)
_WEEKDAY_ALONE: Final = re.compile(rf"({_WEEKDAY})\.?", re.IGNORECASE)
_DAY_FIRST: Final = re.compile(  # "Kita zu 7.5." needs no colon, "Kita zu teuer" is not ours
    rf"\s*(?:(?:am|vom|von|ab)\s+)?(?:de[nm]\s+)?(?:{_WEEKDAY}\.?,?\s+)?\d{{1,2}}\s?\.\s?(?:\d|{chat_plans._MONTH_WORD})",
    re.IGNORECASE,
)
_ANY_DATE: Final = r"\d\s?\.\s?\d"
_DAY_ALONE: Final = re.compile(rf"{_BEFORE_DATE}\.?", re.IGNORECASE)  # "2. bis 20.8."

type Table = Mapping[str, Mapping[date, str | None]]  # institution -> its closed working days -> who is there
type Span = tuple[date, date, int]  # the first and the last day, and how many working days


class _No(Exception):
    """The reply to a message of which nothing is taken over."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


@dataclass(frozen=True, repr=False)
class _Stretch:
    """Days as they were typed. `is_said`: it was said who is there, or that nobody is. `unknown`: another bracket."""

    first_on: date
    last_on: date
    who: str | None = None
    is_said: bool = False
    unknown: str | None = None

    def days(self, today: date) -> list[date]:
        return _working(max(self.first_on, today), self.last_on)


# ---- reading days ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _WrittenDay:
    """A date as it was typed. `year` None: the next such day is meant."""

    day: int
    month: int
    year: int | None = None
    weekday: int | None = None

    def _on(self, years: Iterable[int]) -> list[date]:
        """This day in each of these years, or only in its own. 30.2. is in none."""
        found = []
        for year in years if self.year is None else (self.year,):
            try:
                found.append(date(year, self.month, self.day))
            except ValueError:
                continue
        return found

    def after(self, first: date) -> date | None:
        """The next such day, `first` included. With a year that very day."""
        found = self._on(range(first.year, first.year + 9))  # 29.2. can be eight years away
        return next((day for day in found if self.year is not None or day >= first), None)

    def before(self, last: date) -> date | None:
        """The last such day, `last` included. With a year that very day."""
        found = self._on((last.year, last.year - 1))
        return next((day for day in found if self.year is not None or day <= last), None)


def _weekday(name: str | None) -> int | None:
    """-1, which is no day at all, for one with a letter that only looks like ours to `re.IGNORECASE` ("Dİ")."""
    short = None if name is None else name[:2].casefold()
    return None if short is None else _SHORT.index(short) if short in _SHORT else -1


def _written_day(text: str) -> _WrittenDay | None:
    m = _DATE.fullmatch(text)
    if m is None:
        return None
    month = int(m["m"]) if m["m"] else parse._MONTH_NUMBER.get(m["month"].casefold())
    if month is None:
        return None
    year = m["y"] or m["yn"]
    return _WrittenDay(int(m["d"]), month, None if year is None else int(year), _weekday(m["weekday"]))


def _named(text: str, now: int) -> date | None:
    """A day without its date: "heute", "Montag", "in 2 Wochen"."""
    found = chat_plans.read_day(text, now)
    return found.day if isinstance(found, chat_plans.Day) and not found.clock else None


def _fits(day: date, weekday: int | None) -> bool:
    """Not if another day of the week was typed beside it."""
    return weekday is None or day.weekday() == weekday


def _range(first: str, last: str, now: int, year: int | None) -> tuple[date, date] | None:
    """Without a year: the next such range that is not over. One that has begun already counts too."""
    begin, end, alone = _written_day(first), _written_day(last), _DAY_ALONE.fullmatch(first)
    if begin is None:
        end = _in_year(end, year)
    elif end is None or end.year is None:
        begin = _in_year(begin, year)
    begins = _named(first, now) if begin is None and alone is None else None
    if begin is not None and begin.year is not None:
        begins = begin.after(date.min)
    ends = _named(last, now) if end is None else end.after(begins or _today(now))
    if ends is None:
        return None
    if begin is not None and begins is None:
        begins = begin.before(ends)
    elif begin is None and alone is not None and 1 <= int(alone["d"]) <= ends.day:
        begins = ends.replace(day=int(alone["d"]))
    if begins is None or not 0 <= (ends - begins).days <= LONGEST:
        return None
    weekday = begin.weekday if begin is not None else None if alone is None else _weekday(alone["weekday"])
    return (begins, ends) if _fits(begins, weekday) and _fits(ends, None if end is None else end.weekday) else None


def _in_year(day: _WrittenDay | None, year: int | None) -> _WrittenDay | None:
    return day if day is None or year is None or day.year is not None else replace(day, year=year)


def _days_in(text: str, now: int, year: int | None = None) -> tuple[date, date] | None:
    """The first and the last day that this names, both the same for a single one. "ab 24.12." has no last one.

    `year`: the one of the whole letter, for every day without its own. A range begins in it."""
    today = _today(now)
    spelled = " ".join(chat_plans._spelled(text, today).split())
    text = _BEFORE.sub("", spelled, count=1)
    both = _RANGE.fullmatch(text)
    if both is not None:
        return _range(both[1], _BEFORE.sub("", both[2], count=1), now, year)
    if _NO_END.match(spelled):
        return None
    typed = _in_year(_written_day(text), year)
    day = _named(text, now) if typed is None else typed.after(today)
    return None if day is None or (typed is not None and not _fits(day, typed.weekday)) else (day, day)


def _pieces(text: str) -> list[str]:
    parts = _NEXT.split(_AFTER_WEEKDAY.sub(r"\1 ", text))
    return [piece for part in parts if (piece := part.strip(" \t\r-–•*"))]


def _shown(text: str) -> str:
    return quote(text if len(text) <= SHOWN else f"{text[:SHOWN]}…")


def _stretches(text: str, now: int, example: str, year: int | None = None) -> tuple[list[_Stretch], list[str]]:
    """All days of a message, or `_No`: never only those that could be read. Apart from them those that are over."""
    today, found, over = _today(now), [], []
    for piece in _pieces(text):
        bracket = _WITH_WHO.fullmatch(piece)
        days = _days_in(piece if bracket is None else bracket[1], now, year)
        beside = "" if bracket is None else " ".join(bracket[2].split())
        weekday = _WEEKDAY_ALONE.fullmatch(beside)  # "7.5. (Fr)" is one more way to write a day
        if days is None or (weekday is not None and not _fits(days[0], _weekday(weekday[1]))):
            raise _No(UNREAD_TEXT.format(text=_shown(piece), example=example))
        if days[1] < today:
            over.append(_shown(piece))
        elif days[1] > today + CALENDAR_AHEAD:
            raise _No(FAR_TEXT.format(text=_shown(piece)))
        else:
            found.append(_Stretch(*days, unknown=beside if beside and weekday is None else None))
    if len(found) > MOST:
        raise _No(MANY_TEXT)
    if over and not found:
        raise _No(PAST_TEXT.format(days=_some(over)))
    return found, over


def _some(texts: Iterable[str]) -> str:
    """The first ones of a list in a sentence."""
    found = list(dict.fromkeys(texts))
    more = len(found) - MOST_NAMED
    return ", ".join(found if more <= 0 else [*found[:MOST_NAMED], f"und {more} weitere"])


def _names_a_day(text: str, now: int) -> bool:
    """Is a day in it, or something that wants to be one? Else the message is not ours."""
    pieces = (_NO_END.sub("", piece, count=1) for piece in _pieces(text))
    return re.search(_ANY_DATE, text) is not None or any(_days_in(piece, now) for piece in pieces)


# ---- who is there ------------------------------------------------------------------------------------------------


def _form(name: str) -> str:
    return " ".join(map(chat_facts._key, name.split()))


def _forms(person: Fact) -> set[str]:
    """What this person is called: the whole name, the first name and every other one."""
    return {_form(name) for name in (person.name, person.name.split()[0], *person.nicknames)}


def _names_of(conn: sqlite3.Connection, member_id: int, parent: int) -> set[str]:
    """Everything this parent is called, as far as the reader knows it."""
    number = person_of(conn, parent)
    person = None if number is None else memory.entry(conn, member_id, number)
    return _forms(person.content) if person is not None and isinstance(person.content, Fact) else set()


def _each(who: str) -> list[str]:
    return [form for part in _TOGETHER.split(who) if (form := _form(part))]


def _grown_ups(conn: sqlite3.Connection, member_id: int) -> set[str]:
    """All names of the people this parent knows from moss, without the children: "(Mia)" says whose Kita it is."""
    people = (entry.content for entry in memory.entries(conn, member_id, "fact", "active"))
    return {
        form
        for one in people
        if isinstance(one, Fact) and one.kind == "person" and one.role != "child"
        for form in _forms(one)
    }


def _is_somebody(text: str, names: set[str]) -> bool:
    """Is everybody in it known, or somebody like "Oma" or "Oma Erna"? "Oma Geburtstag" is a reason."""
    parts = _each(text)
    return bool(parts) and all(
        part in names or part in _CARERS or (part.split()[0] in _CARERS and part.partition(" ")[2] in names)
        for part in parts
    )


def _is_name(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    """Only a name, and nothing to do: "Betreuung 7.5. Oma fragen" is not ours."""
    name = " ".join(text.split()).strip(" .!")
    return _TITLED.fullmatch(name) is not None or _is_somebody(name, _grown_ups(conn, member_id))


def _with_who(conn: sqlite3.Connection, member_id: int, found: list[_Stretch]) -> list[_Stretch]:
    """The same with the brackets in which somebody is named, or in which it says that nobody is there."""
    names = _grown_ups(conn, member_id) if any(one.unknown for one in found) else set()
    read = []
    for one in found:
        beside = (one.unknown or "").strip(" .!")
        if beside.casefold() in _OPEN:
            one = replace(one, is_said=True, unknown=None)
        elif _is_somebody(beside, names):
            one = replace(one, who=_kept(beside), is_said=True, unknown=None)
        read.append(one)
    return read


def _kept(name: str) -> str:
    kept = plain(name)
    if kept is None or not 1 <= len(kept) <= MOST_WHO:
        raise _No(WHO_FAILED_TEXT)
    return kept


def _whom(conn: sqlite3.Connection, member_id: int, text: str) -> str | None:
    """Who is there as it was said on purpose, None for nobody. A doubt or a part of the time is refused."""
    name = " ".join(text.split()).strip(" .!")
    if name.casefold() in _OPEN or _NOBODY.fullmatch(name):
        return None
    if not any(c.isalpha() for c in name) or _WEEKDAY_ALONE.fullmatch(name):  # or the "…" of the briefing
        raise _No(WHO_TEXT)
    words = {word.lower() for word in re.findall(r"\w+", name)}
    if words & _DOUBTS or any(c.isdigit() or c in ":?" for c in name):
        raise _No(UNSURE_TEXT.format(text=_shown(name)))
    if name.lower() == "ich":  # the other parent reads it too
        own = chat_plans._first_name(conn, member_id, member_id)
        if own is None:
            raise _No(WHO_TEXT)
        name = own
    return _kept(name)


def _away(conn: sqlite3.Connection, member_id: int, journeys: Iterable[Absence]) -> list[tuple[str, set[str], Absence]]:
    """Who is on these journeys: the first name, everything the parent is called, and the journey."""
    found = []
    for journey in journeys:
        name = chat_plans._first_name(conn, member_id, journey.member_id)
        if name is not None:
            found.append((name, _names_of(conn, member_id, journey.member_id), journey))
    return found


def _without_absent(
    conn: sqlite3.Connection, member_id: int, table: Table, journeys: Iterable[Absence] | None = None
) -> tuple[Table, dict[str, set[date]]]:
    """The map with only those who are really there, and the parents who are entered but away then, with these days.

    `journeys`: None is all that are stored."""
    days = [day for closed in table.values() for day, who in closed.items() if who is not None]
    if journeys is None:
        journeys = keep.absences(conn, member_id, min(days), max(days)) if days else ()
    away = _away(conn, member_id, journeys)
    absent: dict[str, set[date]] = {}

    def there(day: date, who: str | None) -> str | None:
        parts, gone = _each(who or ""), set()
        for name, forms, journey in away:
            if journey.first_on <= day <= journey.last_on and not forms.isdisjoint(parts):
                gone |= forms
                absent.setdefault(name, set()).add(day)
        return None if gone and gone.issuperset(parts) else who

    return {name: {day: there(day, who) for day, who in closed.items()} for name, closed in table.items()}, absent


def _opened_by(conn: sqlite3.Connection, member_id: int, journey: Absence) -> dict[str, list[date]]:
    """Institution -> the closing days that are open only because of this journey, stored or not."""
    first, last = journey.first_on, journey.last_on
    table = _table(keep.closures(conn, member_id, first), first)
    others = [one for one in keep.absences(conn, member_id, first, last) if one.number != journey.number]
    before, _ = _without_absent(conn, member_id, table, others)
    after, _ = _without_absent(conn, member_id, table, [*others, journey])
    opened = {
        name: [day for day, who in closed.items() if who is None and before[name][day] is not None]
        for name, closed in after.items()
    }
    return {name: days for name, days in opened.items() if days}


def leaves_open(conn: sqlite3.Connection, member_id: int, journey: Absence, today: date) -> str | None:
    """For the question about a journey: the closing days for which the traveller is entered, and nobody else."""
    said = [
        f"{', '.join(_span(span, today) for span in _spans(days))} {'' if number else 'bist du '}für {quote(name)}"
        for number, (name, days) in enumerate(_opened_by(conn, member_id, journey).items())
    ]
    return f"{', '.join(said)} eingetragen, das zählt dann als offen." if said else None


def how_to_fill(conn: sqlite3.Connection, member_id: int, journey: Absence, today: date) -> str | None:
    """After the yes to it: how somebody else is entered for the first of these days."""
    days = [day for found in _opened_by(conn, member_id, journey).values() for day in found]
    return f"Eintragen: {_command((min(days), min(days), 1), 'Oma', today)}" if days else None


def _absent_lines(absent: Mapping[str, set[date]], open_days: Iterable[date], today: date) -> list[str]:
    lines = []
    for name, days in absent.items():
        for found, counts in (
            (days.intersection(open_days), ", das zählt als offen"),
            (days.difference(open_days), ""),
        ):
            if found:
                spans = ", ".join(_span(span, today) for span in _spans(found))
                lines.append(f"{name} ist dann unterwegs{counts}: {spans}")
    return lines


# ---- the map -----------------------------------------------------------------------------------------------------


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _working(first: date, last: date) -> list[date]:
    days = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return [day for day in days if day.isoweekday() < FREE_FROM]


def _table(closures: Iterable[Closure], today: date) -> dict[str, dict[date, str | None]]:
    """What is stored, from today on. If two closures of an institution name somebody, the later answer counts."""
    table: dict[str, dict[date, str | None]] = {}
    covers = []
    for one in closures:
        days = table.setdefault(one.name, {})
        for day in _working(max(one.first_on, today), one.last_on):
            days.setdefault(day, None)
        covers += [(cover.number, one.name, cover) for cover in one.covers if cover.day in days]
    for _, name, cover in sorted(covers, key=lambda found: found[0]):
        table[name][cover.day] = cover.who
    return {name: days for name, days in table.items() if days}


def _open_days(table: Table) -> list[date]:
    return sorted({day for days in table.values() for day, who in days.items() if who is None})


def _where(table: Table, days: Iterable[date]) -> str:
    """ " (Schule)": what is open then, if more than one institution has closing days. Else nothing."""
    wanted = set(days)
    names = [name for name, closed in table.items() if any(closed.get(day, "") is None for day in wanted)]
    return f" ({' und '.join(names)})" if len(table) > 1 else ""


def _spans(days: Iterable[date]) -> list[Span]:
    """Working days in a row. A weekend between two of them does not part them."""
    found: list[Span] = []
    for day in sorted(set(days)):
        if found and (day - found[-1][1]).days == (3 if day.weekday() == 0 else 1):
            first, _, count = found[-1]
            found[-1] = (first, day, count + 1)
        else:
            found.append((day, day, 1))
    return found


def _by_who(days: Mapping[date, str | None]) -> list[tuple[Span, str | None]]:
    """The same, also parted where somebody else is there."""
    found = [(span, who) for who in set(days.values()) for span in _spans(d for d in days if days[d] == who)]
    return sorted(found, key=lambda one: one[0])


def _span(span: Span, today: date) -> str:
    first, last, _ = span
    if first == last:
        return chat_plans.day_words(first, today)
    begin, end = chat_plans.day_words(first, today), chat_plans.day_words(last, today)
    return f"{begin.removesuffix(f'{last:%Y}')} bis {end}"  # the same year only once


def _there(days: Mapping[date, str | None], today: date) -> list[str]:
    return [f"{_span(span, today)} {quote(who)}" for span, who in _by_who(days) if who is not None]


def _count(number: int) -> str:
    return "1 Tag" if number == 1 else f"{number} Tage"


def _ended(text: str) -> str:
    """A day without its year has its full stop already."""
    return text if text.endswith(".") else f"{text}."


def _typed_as(day: date, today: date) -> str:
    """As a parent types it, with the year only if another day would be meant without it."""
    is_next = _WrittenDay(day.day, day.month).after(today) == day
    return f"{day.day}.{day.month}.{'' if is_next else day.year}"


def _command(span: Span, who: str, today: date) -> str:
    first, last, _ = span
    until = "" if first == last else f" bis {_typed_as(last, today)}"
    return f"Betreuung {_typed_as(first, today)}{until}: {who}"


type Groups = list[structure.Part | list[str]]  # see `structure.laid_out`


def _closed(table: Table, today: date, *, is_long: bool = False) -> Groups:
    """When what is closed, and who is there. `is_long`: the message has parts, so this one has its heading too."""
    if is_long or len(table) > 1 or sum(len(_spans(days)) for days in table.values()) > IN_ONE_LINE:
        return [
            structure.Part(
                f"{name} zu, {_count(len(days))}",
                [f"{_span(span, today)}: {'offen' if who is None else quote(who)}" for span, who in _by_who(days)],
            )
            for name, days in table.items()
        ]
    lines = [
        f"{name} zu, {_count(len(days))}: {', '.join(_span(span, today) for span in _spans(days))}"
        for name, days in table.items()
    ]
    there = dict.fromkeys(text for days in table.values() for text in _there(days, today))
    return [[*lines, *([f"Da ist: {', '.join(there)}"] if there else [])]]


def _laid_out(conn: sqlite3.Connection, member_id: int, table: Table, today: date, rest: Groups, hint: str = "") -> str:
    """The map with `rest` below it."""
    short, long = (
        structure.laid_out([*_map(conn, member_id, table, today, is_long=is_long), *rest], hint)
        for is_long in (False, True)
    )
    return long if "\n\n" in short else short


def _map(conn: sqlite3.Connection, member_id: int, table: Table, today: date, *, is_long: bool) -> Groups:
    there, absent = _without_absent(conn, member_id, table)
    open_days, closed = _open_days(there), _closed(table, today, is_long=is_long)
    lines = _absent_lines(absent, open_days, today)
    if not open_days:
        return [*closed, [*lines, ALL_CLEAR_TEXT]]
    clear = len({day for days in table.values() for day in days}) - len(open_days)
    gaps = _spans(open_days)
    if len(table) == len(gaps) == 1 and not any(who for days in table.values() for who in days.values()):
        return [*closed, [*lines, "Da ist noch niemand eingetragen."], _dates(conn, member_id, open_days, today)]
    lines.append(f"Geklärt {'ist' if clear == 1 else 'sind'} {clear or 'noch keine'}, offen {len(open_days)}.")
    first = f"{chat_plans.day_words(open_days[0], today)}{_where(there, open_days[:1])}"
    lines.append(_ended(f"Der erste offene Tag ist {first}"))
    longest = max(gaps, key=lambda gap: gap[2])  # of several the first
    if longest[2] > 1:
        lines.append(f"Die längste Lücke: {_span(longest, today)}, {_count(longest[2])}.")
    elif len(gaps) > 1:
        lines.append("Keine Lücke ist länger als 1 Tag.")
    return [*closed, lines, _dates(conn, member_id, open_days, today)]


def _dates(conn: sqlite3.Connection, member_id: int, days: Sequence[date], today: date) -> structure.Part | list[str]:
    """What this parent has on the open days. Of the other one's own calendar nothing, and no word that there is one."""
    dates = [
        one
        for one in briefing.appointments(conn, member_id, days[0], days[-1])
        if any(one.day <= day <= one.end for day in days)
    ]
    named = quote if len(dates) == 1 else briefing._plain
    beside = partial(chat_dates.beside, conn, member_id)
    found = [
        f"{chat_plans.day_words(one.day, today)} {briefing._clock(one, today, beside, title=named)}" for one in dates
    ]
    if len(found) < 2:
        return [f"{DATES_TEXT}: {found[0]}"] if found else []
    if len(found) > MOST_DATES:
        found = [*found[: MOST_DATES - 1], f"und {len(found) - MOST_DATES + 1} weitere"]
    return structure.Part(DATES_TEXT, found)


# ---- the messages ------------------------------------------------------------------------------------------------


def is_about_care(text: str, now: int) -> bool:
    """A closing day or who looks after the children, also without the colon: it never leaves this device."""
    if _SHOW.fullmatch(text) or re.match(r"\s*betreuung\s*:", text, re.IGNORECASE):
        return True
    closed, covered, bare = (form.fullmatch(text) for form in (_CLOSED, _COVERED, _NO_COLON))
    if closed is not None and (closed["colon"] or _DAY_FIRST.match(closed["days"])):
        return True
    if any(m is not None and _names_a_day(m[1], now) for m in (covered, bare)):
        return True
    said = next((m for form in _IN_A_SENTENCE if (m := form.fullmatch(text)) is not None), None)
    if said is not None and re.search(r"\w", said["days"]) is not None:
        return True
    letter = _LETTER.fullmatch(text)
    return letter is not None and re.search(_ANY_DATE, letter["days"]) is not None


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    if _SHOW.fullmatch(text):
        return _show(conn, member_id, now)
    try:
        closed = _CLOSED.fullmatch(text)
        if closed is not None and (closed["colon"] or _DAY_FIRST.match(closed["days"])):
            year = None if closed["year"] is None else int(closed["year"])
            name = _NAMES.get(closed["name"].casefold())
            return WHEN_TEXT if name is None else _close(conn, member_id, name, closed["days"], now, year)
        if closed is not None and re.search(rf":(?!\d\d).*{_ANY_DATE}", closed["days"], re.DOTALL):  # "2027/28: 7.5."
            return WHEN_TEXT
        if (said := _in_a_sentence(conn, member_id, text, now)) is not None:
            return said
        covered = _COVERED.fullmatch(text)
        if covered is not None and _names_a_day(covered[1], now):
            return _cover(conn, member_id, covered[1], covered[2], now)
        bare = _NO_COLON.fullmatch(text)
        if bare is not None and _names_a_day(bare[1], now) and _is_name(conn, member_id, bare[2]):
            return COLON_TEXT
        letter = _LETTER.fullmatch(text)
        if letter is not None and re.search(_ANY_DATE, letter["days"]):
            named = re.search(r"\b20\d\d\b", text)
            return WHERE_TEXT.format(year="" if named is None else f" {named[0]}")
    except _No as no:
        return no.text
    return None


def _in_a_sentence(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """The same as "Kita zu 5.2.", but only if all the words beside are days: not with "nicht" or "vielleicht"."""
    m = next((m for form in _IN_A_SENTENCE if (m := form.fullmatch(text)) is not None), None)
    name = None if m is None else _NAMES.get(m["name"].casefold())
    if m is None or name is None or name == "Betreuung":
        return None
    pieces = _pieces(m["days"])
    if pieces and all(_days_in(piece, now) is not None for piece in pieces):
        return _close(conn, member_id, name, m["days"], now, None)
    read = chat_plans.read_day(_BEFORE.sub("", m["days"], count=1), now)
    if not isinstance(read, chat_plans.DayAsk) or not read.options:
        return None
    first, second = (f"{name} zu {chat_plans._typed_day(day, now)}" for day in read.options)
    return f"Meinst du heute oder in einer Woche? Schreib: {first} oder {second}"


def _show(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    today = _today(now)
    closures = keep.closures(conn, member_id, today)
    table = _table(closures, today)
    if not table:
        return NOTHING_TEXT
    open_days = _open_days(_without_absent(conn, member_id, table)[0])
    first = open_days[0] if open_days else min(day for days in table.values() for day in days)
    how = f"{'Eintragen' if open_days else 'Ändern'}: {_command((first, first, 1), 'Oma', today)}."
    how += f" Löschen: Vergiss {closures[0].number}."
    numbers = [NUMBERS_TEXT] if len(closures) > 1 else []
    return _laid_out(conn, member_id, table, today, [numbers], how)


def _close(conn: sqlite3.Connection, member_id: int, name: str, text: str, now: int, year: int | None) -> str:
    today = _today(now)
    found, over = _stretches(text, now, EXAMPLE, year)
    if not found:
        return WHEN_TEXT
    typed, weekend = [], []
    for one in _with_who(conn, member_id, found):
        (typed if one.days(today) else weekend).append(one)
    free = ", ".join(_span((one.first_on, one.last_on, 0), today) for one in weekend)
    left_out = [WEEKEND_TEXT.format(days=free)] if free else []
    left_out += [SKIPPED_TEXT.format(days=_some(over))] if over else []
    if not typed:
        return "\n".join([*left_out, UNDONE_TEXTS["care"]])
    said: dict[date, str | None] = {}
    for one in typed:
        for day in one.days(today) if one.is_said else ():
            if said.setdefault(day, one.who) != one.who:
                raise _No(TWICE_TEXT.format(day=chat_plans.day_words(day, today)))
    stored = [one for one in keep.closures(conn, member_id, today) if one.name == name]
    known = _table(stored, today).get(name, {})
    wanted = sorted({day for one in typed for day in one.days(today)})
    days = {day: said[day] if day in said else known.get(day) for day in wanted}  # who is there already stays
    before = {day: known[day] for day in days if known.get(day) not in (None, days[day])}
    # Also the same person once more: if the other parent changes it before the yes, `keep` sees it by its number.
    changes = [
        Covering(one.number, day, who, next((cover.number for cover in one.covers if cover.day == day), None))
        for one in stored
        for day, who in said.items()
        if one.first_on <= day <= one.last_on
    ]
    if len(changes) > MOST:
        return MANY_TEXT
    sections = tuple(Section(one.first_on, one.last_on, one.who) for one in typed)
    _gather(conn, member_id, Care((Closing(name, sections),), tuple(changes)), now)
    notes = [*_before(before, today), *_unknown(typed, today), *_stored(stored, wanted, today), *left_out]
    return _laid_out(conn, member_id, {name: days}, today, [notes, [ASK_TEXT]])


def _unknown(typed: Iterable[_Stretch], today: date) -> list[str]:
    """The brackets that are nobody moss knows."""
    found = [one for one in typed if one.unknown]
    if not found:
        return []
    days = found[0].days(today)
    names = _some(_shown(one.unknown or "") for one in found)
    return [NOBODY_TEXT.format(names=names, command=_command((days[0], days[-1], 0), "Oma", today))]


def _stored(closures: Iterable[Closure], days: Sequence[date], today: date) -> list[str]:
    """Closures with the same days. They stay, so a day that is wrong there stays closed until it is forgotten."""
    same = [one for one in closures if any(one.first_on <= day <= one.last_on for day in days)]
    texts = [f"{_span((one.first_on, one.last_on, 0), today)} (löschen: Vergiss {one.number})" for one in same]
    return [KNOWN_TEXT.format(closures=_some(texts))] if texts else []


def _cover(conn: sqlite3.Connection, member_id: int, when: str, whom: str, now: int) -> str:
    today = _today(now)
    typed, over = _stretches(when, now, COVER_EXAMPLE)
    who = _whom(conn, member_id, whom)
    wanted = {day for one in typed for day in one.days(today)}
    closed: set[date] = set()
    names: dict[str, None] = {}
    every: list[tuple[str, Covering]] = []
    new: set[tuple[str, date]] = set()
    before: dict[date, str | None] = {}
    for one in keep.closures(conn, member_id, today):
        covers = {cover.day: cover for cover in one.covers}
        for day in sorted(wanted.intersection(_working(one.first_on, one.last_on))):
            closed.add(day)
            old = covers.get(day)
            every.append((one.name, Covering(one.number, day, who, None if old is None else old.number)))
            if (None if old is None else old.who) == who:
                continue
            names[one.name] = None
            new.add((one.name, day))
            if old is not None:
                before[day] = old.who
    if not closed:
        is_one = len(typed) == 1 and typed[0].first_on == typed[0].last_on
        return NOT_CLOSED_TEXT if is_one else NONE_CLOSED_TEXT
    # with every closure of the institution, so that `keep` sees each one that the other parent changes before the yes
    changes = [one for name, one in every if (name, one.day) in new]
    if not changes:
        return SAME_TEXT
    if len(changes) > MOST:
        return MANY_TEXT
    _gather(conn, member_id, Care(days=tuple(changes)), now)
    spans = ", ".join(_span(span, today) for span in _spans(one.day for one in changes))
    lines = [f"{' und '.join(names)} zu, {spans}: {'offen' if who is None else f'{quote(who)} ist da'}."]
    changed = {" und ".join(names): dict.fromkeys(sorted(one.day for one in changes), who)}
    there, absent = _without_absent(conn, member_id, changed)
    lines += _absent_lines(absent, _open_days(there), today)
    rest = [REST_TEXT] if wanted - closed else []
    rest += [SKIPPED_TEXT.format(days=_some(over))] if over else []
    return "\n".join([*lines, *_before(before, today), *rest, ASK_TEXT])


def _before(days: Mapping[date, str | None], today: date) -> list[str]:
    """Whom the yes would replace."""
    return [f"Bisher steht da: {', '.join(_there(days, today))}"] if days else []


def _gather(conn: sqlite3.Connection, member_id: int, care: Care, now: int) -> None:
    if not confirm.gather(conn, member_id, Gathered("care", care), now):
        raise _No(WHO_FAILED_TEXT)


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    if not done.numbers and not done.days:
        return "" if done.left else UNDONE_TEXTS["care"]
    today = _today(now)
    table, _ = _without_absent(conn, member_id, _table(keep.closures(conn, member_id, today), today))
    open_days = _open_days(table)
    if not open_days:
        return f"{KEPT_TEXT} {ALL_CLEAR_TEXT}"
    first = f"{chat_plans.day_words(open_days[0], today)}{_where(table, open_days[:1])}"
    rest = f"ist noch 1 Tag: {first}" if len(open_days) == 1 else f"sind noch {len(open_days)} Tage, zuerst {first}"
    return f"{KEPT_TEXT} Offen {_ended(rest)}\nDie ganze Karte zeigt: Betreuung"


# ---- the briefings -------------------------------------------------------------------------------------------------


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """A gap six weeks ahead. It needs no marker: only one Sunday has this distance to its first day, and a briefing
    that comes late counts from its Sunday."""
    sunday = today - timedelta(days=today.isoweekday() % 7)
    table, absent = _without_absent(conn, member_id, _table(keep.closures(conn, member_id, today), today))
    gaps = _spans(_open_days(table))
    gaps = [gap for gap in gaps if (gap[0] - sunday).days in FIRST_NOTICE]
    if not gaps:
        return None
    first, more = gaps[0], len(gaps) - 1
    others = "" if not more else " (und eine weitere Lücke)" if more == 1 else f" (und {more} weitere Lücken)"
    days = [day for day in _open_days(table) if first[0] <= day <= first[1]]
    gone = [name for name, when in absent.items() if not when.isdisjoint(days)]
    why = f"ist niemand da, {' und '.join(gone)} ist dann unterwegs" if gone else "ist noch niemand eingetragen"
    text = f"{'Am' if first[2] == 1 else 'Von'} {_span(first, today)} {why}{others}."
    return Part(None, (Line(f"Betreuung{_where(table, days)}: {text} Eintragen: {_command(first, '…', today)}"),))


def daily(conn: sqlite3.Connection, member_id: int, today: date) -> Part | None:
    """One line on the morning of a closing day without anybody. Alone it is no reason for a briefing."""
    table, _ = _without_absent(conn, member_id, _table(keep.closures(conn, member_id, today), today))
    names = [quote(name) for name, closed in table.items() if closed.get(today, "") is None]
    return (
        Part(None, (Line(f"{' und '.join(names)} zu, bei mir steht niemand, der da ist."),), sends=False)
        if names
        else None
    )
