"""The thinking runs (part V5): `think`, `refine` and the rules for what moss accepts of what Claude proposes.

A run puts its texts together from the memory (`_Sheet`), sends them through the filter and the door, once, and stores
what is left as a proposal; nothing here becomes active. Every run takes the door as an argument and the time as `now`.
It returns a value with a fixed cause or a number, never an exception for something that Claude or the net did.

Claude answers in the schema of its run, the code decides. An answer goes through `bring_back` (shape, cleaning, names
back in place) and then through `read_plan` or `read_ideas`. One foreign placeholder or link makes the whole answer
invalid; after that a bad step, question or idea costs only itself and is counted, never dropped silently.

- Whether a day is a deadline (`given_days`), whether a plan may be stored (`valid`), whether something was there
  before (`is_repeat`) and whether something is a present between the parents (`gift_for`,
  `claimed_gift`) is decided only here.
- A time of day is never read: a step has none, "17 Uhr" stays text (a scan holds that).
- No value of these types shows its content in `repr`, and nothing here logs.
"""

import functools
import re
import sqlite3
import unicodedata
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from string import ascii_lowercase
from types import MappingProxyType
from typing import Any, Final, Literal

from moss import agenda, auth, claude, family, keep, last_time, leakcheck, local, memory, privacy, scheduler, store
from moss.memory import Entry, Fact, Plan, Rhythm, Step, Viewer, Word
from moss.parse import _MONTH_NUMBER, _NUMBER_OF
from moss.privacy import Filtered, Name, NotSent, Piece
from moss.prompts import durchdenken, vorbereiten, weitblick, wochenausblick
from moss.store import CALENDAR_AHEAD, NO_TITLE, person_of
from moss.visible import is_visible, plain
from moss.words import is_known

Kind = Literal["occasion", "mail", "season"]
Standing = Literal["planned", "proposed", "done", "rejected", "expired"]
Receivers = tuple[Name, ...] | None  # the parents who get a present; None = no present between them; or `UNCLEAR`
Reply = str | tuple[str, str]  # what a parent answered; with a pair the question comes first
Announce = Callable[[], object] | None  # called right before the call leaves, and only if one does
Why = Literal["claude", "title", "secret", "order", "letter"]  # what made a whole plan private, for the one who wrote

UNCLEAR: Final = ()  # a present, and moss cannot say for which parent: never shown to both

AHEAD: Final = timedelta(weeks=8)  # so far moss looks into the calendar
SOON_AHEAD: Final = timedelta(weeks=4)  # up to here "earlier" is three days, behind it a week
MAX_IDEAS: Final = 3
LITTLE_ORDER: Final = 15  # an order or an answer with fewer words says little
HALF_YEAR: Final = timedelta(days=183)

# ---- the labels of the texts that leave ------------------------------------------------------------------------------
# Ordinary words, so that the filter lets them pass; the instructions in `prompts/` name them. A title stands in one
# text with its day ("Termin: Hochzeit, Samstag, 24.10.2026"), so that the filter sees both. Free text is a text of its
# own behind its label.

SUBJECT: Final = "Das Vorhaben"
ORDER: Final = "Auftrag der Eltern"
LETTER: Final = "Text der Kita"
LAST_YEAR: Final = "Notiz vom letzten Jahr"
ANSWER: Final = "Antwort der Eltern"
QUESTION: Final = "Bisherige Frage"  # before the answers
OLD_STEP: Final = "Bisheriger Schritt"
CONFIRMED: Final = "Schon bestätigt"
ALREADY: Final = "Schon vorgeschlagen"  # a step of the open extension of a plan that runs
EVENT: Final = "Termin"
OTHER_EVENT: Final = "Anderer Termin"
CIRCUMSTANCE: Final = "Umstand"
RULE: Final = "Regel"  # a circumstance that the parents have decided
LAST_TIME: Final = "Beim letzten Mal"  # before each step of the last plan for the same occasion
PLANNED: Final = "Geplant"
PROPOSED: Final = "Vorgeschlagen"
DONE: Final = "Erledigt"
REJECTED: Final = "Abgelehnt"
STEP: Final = "Schritt"  # of the plan in the text before
ROUTINE: Final = "Regelmäßig"
AWAY: Final = "Abwesend"
CLOSED: Final = "Geschlossen"
NO_DAY: Final = "Tag nicht genannt"
LITTLE_KNOWN: Final = "Dazu ist nur der Titel und der Tag bekannt."
MORE_KNOWN: Final = "Dazu ist schon mehr bekannt."

# ---- what a run is told beside what every run knows ------------------------------------------------------------------
# One line for each kind, so taking one away from a run means to strike one line. Whatever is not listed here for a run
# stays in the house: the far view gets nothing of it. Why each kind goes along stands in the plan of wave 8, part 8.

Extra = Literal[
    "times",  # when an appointment begins
    "distances",  # roughly when a birthday is of somebody who is not on the list of the family
    "days",  # until when an open step is due
    "owners",  # who does an open step, never who has done one
    "waits",  # that an open step waits, never for what
    "over",  # that the day of a plan has passed
    "routines",  # what comes again and again; of use only beside the absences: strike both or none
    "absences",  # which parent is away on which days, never why. The owner has said yes on 26 December 2026
    "closures",  # when the Kita is closed and whether every day has care, never whose. The same yes
]
_EXTRAS: Final[Mapping[str, tuple[Extra, ...]]] = {
    "durchdenken": (  # the last three only for the days of the plan
        "times",
        "distances",
        "days",
        "owners",
        "waits",
        "routines",
        "absences",
        "closures",
    ),
    "wochenausblick": (
        "times",
        "distances",
        "days",
        "owners",
        "waits",
        "over",
        "routines",
        "absences",
        "closures",
    ),
    "vorbereiten": ("times",),  # only of the plan itself
    "weitblick": (),
}

# ---- the values ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class CalendarEntry:
    day: date
    last_day: date | None
    title: str
    at: time | None = None  # when it begins


@dataclass(frozen=True, repr=False)
class Event:
    """What `merged` makes of calendar entries: one day, one period, or a series with its next day.

    `count` are the dates of a series that are still to come; a course with one date left is still a series.
    """

    day: date
    last_day: date | None
    title: str
    count: int = 1
    every: int | None = None  # days from one to the next; None also for a series on several weekdays
    series: bool = False
    at: time | None = None  # only if every date of it begins at this time


@dataclass(frozen=True, repr=False)
class Subject:
    """What one run is about: only what belongs to it, in the original words.

    `day` and `occasion` come from the calendar or from a person, never from Claude. Circumstances, days of measuring
    and other plans have no place here, so they can neither become a deadline nor count as known.
    """

    origin: Literal["person", "text", "outlook"]
    day: date | None = None
    last_day: date | None = None
    occasion: str | None = None
    title: str = ""  # of the plan so far, if it is thought through again
    order: str = ""
    letter: str = ""
    note: str = ""  # of last year
    answers: tuple[str, ...] = ()
    fixed_days: tuple[date, ...] = ()  # of the steps that were fixed before (`fixed_days`)
    confirmed: bool = False  # the plan runs already, and only what is new is asked for
    open_days: tuple[date, ...] = ()  # an earlier run found them in the text, and no step has them yet


@dataclass(frozen=True, repr=False)
class Known:
    """A plan that is there already, in any state."""

    title: str
    occasion: str
    day: date
    last_day: date | None
    standing: Standing


@dataclass(frozen=True, repr=False)
class Idea:
    title: str
    occasion: str
    kind: Kind
    day: date
    why_now: str
    same_as: int | None  # the number Claude names; `is_repeat` checks it
    gift: Receivers
    hidden: tuple[privacy.Hidden, ...] = ()  # what the filter hid in the request and stands in it, see `hidden_values`


@dataclass(frozen=True, repr=False)
class Thought:
    """A checked plan, not stored yet. The marks stand beside the steps and questions of `plan`, in the same order."""

    plan: Plan
    gift: Receivers  # is the whole plan a present?
    step_gifts: tuple[Receivers, ...]
    question_gifts: tuple[Receivers, ...]
    replaces: tuple[int | None, ...]  # per step: the number of the text it replaces, as Claude names it
    why_now: str
    dropped_steps: int
    dropped_questions: int
    why_private: Why | None  # only with `gift`, and only for the one who wrote
    missing: tuple[date, ...]  # named in the texts and in no step; after `read_plan` each is a question of `plan` too
    is_secret: bool = False  # something in the answer is about a present between the parents, also if it was left out
    secret_for: tuple[Receivers, ...] = ()  # who gets these presents, also of those left out
    hints: Mapping[str, keep.Hint] = field(default_factory=dict)  # question -> what Claude has said beside it


# ---- cleaning --------------------------------------------------------------------------------------------------------

_LINE_ENDS: Final = re.compile("\r\n|[\r\x0b\x0c\x85\u2028\u2029]")
_REFUSED_SIGNS: Final = re.compile("[\u203c\u2049\u2139]\ufe0f?")  # emoji of Claude that the store refuses


def clean(text: str) -> str:
    """Odd spaces become spaces, invisible characters and joiners go. Line ends stay."""
    text = _REFUSED_SIGNS.sub("", _LINE_ENDS.sub("\n", unicodedata.normalize("NFC", text)))
    spaced = (" " if c.isspace() and c != "\n" else c for c in text)
    return "".join(c for c in spaced if c == "\n" or is_visible(c)).strip()


def _one_line(text: str) -> str:
    return " ".join(clean(text).split())


def entry_title(text: str) -> str:
    """A title from the calendar as the store takes it: what it refuses becomes a space, the rest is cut at 100.

    Empty if nothing is left. Doing it twice changes nothing, so both sides of a comparison may go through it.
    """
    return _storable(text, 100)


def _storable(text: str, limit: int) -> str:
    # behind a digit, because there the store refuses a prime too
    kept = plain("".join(" " if plain("5" + c) is None else c for c in _one_line(text))) or ""
    return " ".join(kept.split())[:limit].strip()


def _key(text: str) -> str:
    return entry_title(text).casefold()


# ---- an answer comes back --------------------------------------------------------------------------------------------

_SCHEMAS: Final[Mapping[str, Mapping[str, Any]]] = {
    "durchdenken": durchdenken.SCHEMA,
    "wochenausblick": wochenausblick.SCHEMA,
    "vorbereiten": vorbereiten.SCHEMA,
    "weitblick": weitblick.SCHEMA,
}
_TYPES: Final = {"object": dict, "array": list, "string": str, "integer": int, "null": type(None)}
_DAY_FIELDS: Final = ("tag", "zieltag")
_GIFT_FIELD: Final = "geschenk_fuer"
_ISO: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_HIDDEN_DAY: Final = re.compile(r"DATUM_[0-9]+")
_FROM_TARGET: Final = re.compile(
    r"(?i)\s*zieltag\s+(minus|plus)\s+([0-9]{1,3})(?:\s+tage?)?\s*"
)  # the day of a step if the target is told roughly
_LONGEST: Final = 10_000  # only against nonsense: the limits of the store are checked per plan
_MAY_BE_MISSING: Final = frozenset({"schritt", "annahme"})  # they only help to choose the time of a question


def _fits(value: object, schema: Mapping[str, Any]) -> bool:
    allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if type(value) not in [_TYPES[name] for name in allowed]:  # `type`, because True is an int too
        return False
    if isinstance(value, dict):
        fields = schema["properties"]
        is_whole = fields.keys() - _MAY_BE_MISSING <= value.keys() <= fields.keys()
        return is_whole and all(_fits(v, fields[k]) for k, v in value.items())
    if isinstance(value, list):
        return all(_fits(v, schema["items"]) for v in value)
    return "enum" not in schema or value in schema["enum"]


class Back(dict[str, Any]):
    """An answer that came back, or one object in it. It has the words of the family, so it never shows them.

    `own` and `knows_target` only of the whole answer. `own`: each text as it is stored -> the words in it that Claude
    wrote itself.
    """

    own: Mapping[str, frozenset[str]]
    knows_target = False  # the day of the plan came back as its placeholder, or not at all: Claude has not guessed it

    def __repr__(self) -> str:
        return "<answer>"


def _each_text(value: Any, change: Callable[[str, str], Any], field: str = "") -> Any:
    """The same value, with every text replaced by `change(name of its field, text)`, always in the same order."""
    if isinstance(value, dict):
        return Back((k, _each_text(v, change, k)) for k, v in value.items())
    if isinstance(value, list):
        return [_each_text(v, change, field) for v in value]
    return change(field, value) if isinstance(value, str) else value


def _iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if _ISO.fullmatch(text) else None
    except ValueError:
        return None


# "Bitte sagt bis ______ Bescheid": the filter takes a "_" for a piece of a placeholder. One that touches a letter, a
# digit or a placeholder stays, and is refused there. "Name:…" would look like a link.
_DRAWN_GAP: Final = re.compile(r"(?:(?<=\w)(:))?(?<!\w)_{2,}(?!\w)")


def _with_good_hints(filtered: Filtered, answer: dict[str, Any]) -> dict[str, Any]:
    """The step and the guess of a question only help. One of a wrong kind, or a guess with a link or a foreign
    placeholder, falls away and costs nothing else."""

    def good(question: object) -> object:
        if not isinstance(question, dict):
            return question
        step, guess = question.get("schritt"), question.get("annahme")
        is_text = isinstance(guess, str) and privacy.restore(filtered, [(_one_line(guess), _LONGEST)]) is not None
        better = {"schritt": step if type(step) is int else None, "annahme": guess if is_text else None}
        return {**question, **{key: value for key, value in better.items() if key in question}}

    asked = answer.get("fragen")
    return answer if not isinstance(asked, list) else {**answer, "fragen": [good(one) for one in asked]}


def bring_back(filtered: Filtered, answer: object, today: date) -> Back | None:
    """An answer in the schema of its run, cleaned and with the names back, each day as a date (None: not a day).

    None if the shape is wrong or one text has a foreign placeholder or a link: then nothing of the answer counts.
    """
    if not isinstance(answer, dict):
        return None
    if filtered.run == "durchdenken":
        answer = _with_good_hints(filtered, answer)
    if not _fits(answer, _SCHEMAS[filtered.run]):
        return None
    tidy = clean if filtered.run == "vorbereiten" else _one_line  # only there a text has lines
    sent: list[str] = []

    def collect(field: str, text: str) -> None:
        if field == _GIFT_FIELD:
            return
        if field not in _DAY_FIELDS:
            sent.append(
                _DRAWN_GAP.sub(lambda m: ": …" if m[1] else "…", tidy(text))
                if filtered.run == "vorbereiten"
                else tidy(text)
            )
        elif _HIDDEN_DAY.fullmatch(text):
            sent.append(text)

    _each_text(answer, collect)
    back = privacy.restore(filtered, [(text, _LONGEST) for text in sent])
    if back is None:
        return None
    own: dict[str, frozenset[str]] = {}
    for raw, full in zip(sent, back, strict=True):  # from the raw text: in the full one the names are back
        text, words = _stored(tidy(full), _LONGEST), privacy.own_words(filtered, raw)
        if text is not None:
            own[text] = words
    texts = iter(back)

    def put(field: str, text: str) -> str | date | timedelta | None:
        if field == _GIFT_FIELD:  # a placeholder that is not in this request spoils only this one mark
            return (privacy.restore(filtered, [(text, _LONGEST)]) or (_NOT_CLEAR,))[0]
        if field not in _DAY_FIELDS:
            return tidy(next(texts))  # an address comes back with the line end it was typed with
        if field == "tag" and (counted := _FROM_TARGET.fullmatch(text)):  # `read_plan` knows the target
            return timedelta(days=int(counted[2]) * (1 if counted[1].casefold() == "minus" else -1))
        if not _HIDDEN_DAY.fullmatch(text):
            return _iso_day(text)
        days = days_in("am " + next(texts), today)
        return min(days) if len(days) == 1 else None

    result: Back = _each_text(answer, put)
    result.own = own
    target = answer.get("zieltag")
    result.knows_target = not isinstance(target, str) or _HIDDEN_DAY.fullmatch(target) is not None
    return result


# ---- how a plan reads ------------------------------------------------------------------------------------------------

_WEEKDAYS: Final = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def day_text(day: date, last: date | None = None) -> str:
    text = f"{_WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}"
    return text if last is None or last == day else f"{text} bis {day_text(last)}"


def titled(label: str, title: str, day: date, last: date | None = None) -> str:
    """Title and day in one text. The day of a birthday is not told: only `Filtered.birthday` may carry it."""
    return f"{label}: {title}, {NO_DAY if is_birthday(title) else day_text(day, last)}"


def plan_texts(label: str, plan: Plan) -> tuple[str, ...]:
    """A plan as the filter gets it. The same texts decide whether it is about health (`read_plan`)."""
    return (
        titled(label, plan.title, plan.target_on, plan.end_on),
        plan.occasion,
        *(f"{OLD_STEP}: {step.text}, {day_text(step.due_on)}" for step in plan.steps),
        *plan.questions,
    )


def is_ill(conn: sqlite3.Connection, viewer: Viewer, entry: Entry) -> bool:
    """Is a plan that stays on this device about health? Only the word lists can say so: the small model may have meant
    who looks after a child. Nothing else of moss says "health" of a stored plan, asks for the next visit because of
    it or keeps it from the other parent."""
    plan = entry.content
    if not entry.health or not isinstance(plan, Plan) or plan.kind == "checkup":
        return entry.health
    try:
        names = family.for_filter(conn, viewer)[0]
    except ValueError:  # nobody can say which practices the family has: in doubt it is
        return True
    return _is_health(names, *plan_texts(PROPOSED, plan), plan.note or "")


def _why_marked(conn: sqlite3.Connection, viewer: Viewer, *marked: Entry) -> Literal["health", "stays"]:
    return "health" if any(is_ill(conn, viewer, one) for one in marked) else "stays"


# ---- days and deadlines ----------------------------------------------------------------------------------------------

_MONTH: Final = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_DATE: Final = re.compile(
    r"(?<![0-9])(?<![0-9][.,:])"
    # up to five days that share the month behind them: "10. bis", "10./", "10-"
    r"(?P<before>(?:[0-9]{1,2}(?:\.\s*(?:[-–—/,]|und\b|oder\b|bis\b(?:\s+zum\b)?)|\s*[-–—/])\s*){0,5})"
    r"(?P<day>[0-9]{1,2})(?:"
    r"\.\s?(?P<month>[0-9]{1,2})\.(?:\s?(?P<year>[0-9]{4})|(?P<short>[0-9]{2})(?!\s*(?:uhr|:)))?(?![0-9])"
    rf"|\.?\s*(?P<name>{_MONTH})(?![^\W\d_])\.?(?:\s+(?P<year2>[0-9]{{4}})(?![0-9]))?)",
    re.IGNORECASE,
)
# "bis 20.10" without the last dot: only behind such a word, because "8.10" is also a time, a price or an amount. So
# neither in "3 bis 4.5" nor in front of a unit: "ab 1.5 Stunden", "bis 4.5 kg".
_UNITS: Final = (
    r"uhr|h|kg|g|[ck]?m|m?l|std|min|(?:stunde|minute|sekunde|woche)n?|(?:tag|monat|jahr)en?"
    r"|kilo|gramm|liter|(?:zenti|kilo)?meter|euro|cent|prozent|grad|kinder|personen"
)
_BARE: Final = re.compile(
    r"(?<![0-9]\s)\b(?:bis|am|zum|vom|ab|den|spätestens)\s+(?:(?:mon|diens|donners|frei|sams|sonn)tag,?\s+|mittwoch,?\s+)?"
    r"(?P<day>[0-9]{1,2})\.(?P<month>[0-9]{1,2})"
    rf"(?![0-9.]|[,:][0-9]|\s*(?:(?:{_UNITS})\b|[€%$°]))",
    re.IGNORECASE,
)
_ISO_IN_TEXT: Final = re.compile(rf"(?<![0-9]){_ISO.pattern}(?![0-9])")


def _next_day(day: int, month: int, year: int | None, today: date) -> date | None:
    """This day; without a year the next one from today on. None if there is no such day."""
    for y in range(today.year, today.year + 9) if year is None else (year,):  # nine years hold a 29 February
        try:
            found = date(y, month, day)
        except ValueError:
            continue
        if year is not None or found >= today:
            return found
    return None


def days_in(text: str, today: date) -> frozenset[date]:
    """The days a text names with day and month. "Nächsten Freitag" and spoken numbers are not read."""
    text = clean(text)
    found = {_iso_day(m[0]) for m in _ISO_IN_TEXT.finditer(text)}
    for m in _BARE.finditer(text):
        found.add(_next_day(int(m["day"]), int(m["month"]), None, today))
    for m in _DATE.finditer(text):
        month = int(m["month"]) if m["month"] else _MONTH_NUMBER[m["name"].casefold()]
        typed = m["year"] or m["year2"] or (m["short"] and "20" + m["short"])
        year = int(typed) if typed else None
        last = int(m["day"])
        found.add(_next_day(last, month, year, today))
        # in "28. bis 3. November" the 28th is not in November
        found.update(_next_day(int(d), month, year, today) for d in re.findall("[0-9]+", m["before"]) if int(d) < last)
    return frozenset(day for day in found if day is not None)


_SPAN_DAY: Final = (
    rf"[0-9]{{1,2}}\.\s?(?:[0-9]{{1,2}}(?![0-9])(?:\.(?:\s?20[0-9]{{2}})?)?|(?:{_MONTH})\b(?:\s+20[0-9]{{2}})?)"
)
_SPAN: Final = re.compile(
    rf"(?:\b(?:vom|von|am|ab)\s+)?(?<![0-9.,:])(?:(?P<first>{_SPAN_DAY})|(?P<day>[0-9]{{1,2}})\.)"
    rf"\s*(?:bis(?:\s+zum)?\b|[-–—])\s*(?P<last>{_SPAN_DAY})(?![0-9])",
    re.IGNORECASE,
)


@dataclass(frozen=True, repr=False)
class Span:
    """ "vom 7.8. bis 21.8." and where it stands in the text."""

    first: date
    last: date
    at: tuple[int, int]


def spans_in(text: str, today: date) -> tuple[Span, ...]:
    """The times from one day to a later one that a text names with day and month."""
    found = []
    for m in _SPAN.finditer(text):
        last = m["last"]
        first = m["first"] or m["day"] + last[last.index(".") :]  # "vom 7. bis 21.8."
        days = [days_in(f"am {one}", today) for one in (first, last)]
        if all(len(one) == 1 for one in days):
            (begin,), (end,) = days
            if begin < end:
                found.append(Span(begin, end, m.span()))
    return tuple(found)


def given_days(subject: Subject, today: date) -> frozenset[date]:
    """The days that are deadlines, because the calendar or a person names them. All others are a proposal of moss.

    Today is never read from a text: a letter begins with its own date. The note of last year is never a source.
    """
    texts = (subject.order, subject.letter, *subject.answers)
    named = {day for text in texts for day in days_in(text, today)} - {today}
    return frozenset(named | {day for day in (subject.day, subject.last_day, *subject.fixed_days) if day is not None})


def fixed_days(plan: Plan) -> tuple[date, ...]:
    """The days that stay deadlines when the plan is thought through again."""
    return tuple(step.due_on for step in plan.steps if step.due_fixed)


def _word_count(text: str) -> int:
    return sum(any(c.isalnum() for c in w) for w in text.split())


def known_sentence(subject: Subject) -> str:
    """How much is known, as Claude reads it: the less there is, the more it asks. "Ja." makes nothing known."""
    more = max(map(_word_count, (subject.order, *subject.answers))) >= LITTLE_ORDER
    more = more or any(t.strip() for t in (subject.letter, subject.note))
    return MORE_KNOWN if more else LITTLE_KNOWN


# ---- a present between the parents -----------------------------------------------------------------------------------
# Two signals, either is enough, in doubt yes (plan D9). Claude names for every part who gets the present. The code only
# looks for a word for a present beside a word for a parent; it never works out from the grammar who the receiver is.

_BOTH_PARENTS: Final = "beide"
_SOMEBODY_ELSE: Final = "jemand anderes"
_NOT_CLEAR: Final = "unklar"
_NO_PRESENT: Final = "kein Geschenk"

_TOKEN: Final = re.compile(r"[^\W\d_]+|[^\w\s]|[\d_]+|\n")
_PRESENT: Final = (  # neither a thigh nor what is poured out
    r"(?!(?:ober|unter)?schenkel[sn]?(?!\S)|(?:aus|ein)(?:ge)?schenk)"
    r"\S*?(?:schenk|ueberrasch|gutschein|praesent(?!ation|ier))\S*"
)
_SECRET: Final = re.compile(
    r"ueberrasch|geheim|heimlich|verrat|verraet|\bpsst|\bkein wort"
    r"|\bnichts? (?:\S+ ){0,4}(?:wiss|weiss|erfahr|erfaehr|be?merk|merk|mitbek|mitkrieg|mitgekriegt|(?:ge|weiter)?sag"
    r"|erzaehl|sehen|seht|sieht|ahn)"
    r"|\b(?:weiss|ahn\w*) (?:\w+ ){0,3}nichts\b|\bsag\w* (?:\S+ ){0,3}nichts?\b"
    r"|\b(?:bekomm|krieg)\w* (?:\S+ ){0,3}nichts? (?:\S+ )?mit\b"
    r"|\b(?:bekomm|krieg)\w* (?:\S+ ){0,3}von mir\b"
)
_WHOSE: Final = r"(?:mein|dein|eue?r|unser|sein|ihr)(?:e[rnm]?)?"
_PARTNER: Final = r"(?:ehefrau|ehemann|partner(?:in)?)s?"
MY_PARTNER: Final = re.compile(rf"\bmein(?:e[rnm]?)? (?:frau|mann|{_PARTNER})\b")  # in a folded text
_PARENT_WORDS: Final = (  # a parent, whoever is listed
    rf"{_WHOSE} (?:\w+e[nr]? )?(?:frau|mann)|{_PARTNER}"
    r"|(?:mam[ai]|pap[ai]|mutt(?:i|ern?)|vat(?:i|er))s?|schatz(?:e?s|is?)?|(?<!am )liebste[mnrs]?"
    r"|(?:ihr|uns) beiden?|elternteil\w*|fuereinander|gegenseitig"
)
_ALL_PARENTS: Final = r"euch|muettern?|vaetern?|(?<!liebe )(?<!andere )(?<!anderen )eltern"  # a letter speaks to them
_NEVER_ALONE: Final = re.compile(rf"frau|herr|familie|{_WHOSE}")  # as the first word of a name
_NO_FIRST_NAME: Final = frozenset("frau herr dr prof med von van de der den zu zum zur".split())
_RECEIVERS: Final = re.compile(r"Fw{0,3}[PNU](?:A[Fw]{0,3}[PNU])*")  # "für Mika und noch für seinen Papa"
_ONE_RECEIVER: Final = re.compile(r"[^FPU]*FN[^FPUNG]*")
_FOR_A_CHILD: Final = re.compile(r"\bfuer (?:(?:das|die|unser|unsere|euer|eure|alle|beide) ){0,2}kind(?:er)?\b")
_NUMBER: Final = (  # up to 100 in words, as `_fold` writes them
    r"(?:(?:(?:ein|zwei|drei|vier|fuenf|sechs|sieben|acht|neun)und)?(?:zwanz|dreiss|vierz|fuenfz|sechz|siebz|achtz"
    r"|neunz)ig|(?:drei|vier|fuenf|sech|sieb|acht|neun)zehn|eins|zwei|drei|vier|fuenf|sechs|sieben|acht|neun|zehn|elf"
    r"|zwoelf|hundert)"
)
# "wird am 6.2. sieben", "wird bald 7", "7 Jahre". Not "wird um 7 ...", "wird 15 Uhr" and "ab 3 Jahre"
_AGE: Final = (
    r"(?<!\bum )(?<!\bgegen )(?<!\bab )(?<!\bbis )(?<!\bmit )(?<!\balle )(?<!\braum )(?<!\bgruppe )(?<![0-9] : )"
    rf"\b(?:[1-9][0-9]{{0,2}}|{_NUMBER})(?!\S)"
)
_TURNS: Final = (
    r"\b(?:wird|wirst|werden?|werdet) (?:[^\W\d_]\S* |[0-9]{1,2} \. |20[0-9]{2} ){0,5}"
    rf"{_AGE}(?! (?:[.:/]|, [0-9]|(?:{_UNITS}|mal|leute|gaeste|stueck)\b))|{_AGE} jahre?\b"
)
_TURNING: Final = re.compile(_TURNS)
_TURNED: Final = re.compile(rf"{_AGE} geworden\b|(?:\b[0-9]{{1,3}} \.|\b\w+te[rnsm]?) (?:kinder)?geburtstag")
_DAY_OF_ONE: Final = re.compile(  # with a parent in the same text
    r"(?<!kinder)geburtstag|namenstag|ehrentag|party|feier(?!tag)|fest(?:e[sn]?|s)?\b|jubilaeum|\bgeb \."
    r"|\b(?:wird|werde\w*|wurde\w*) [0-9]|(?<!\bbi)s [1-9][0-9] \.(?! [0-9])"  # "wird 40", "Erikas 40."
    rf"|{_TURNS}"  # "wird Erika 39"
)
_COMMON_FEAST: Final = re.compile(  # belongs to nobody, unless somebody is named right beside it
    r"\b(?P<feast>(?:laternen|herbst|sommer|(?:kita|schul)(?: - | )?|weihnachts|advents|strassen|dorf)"
    r"(?:fest(?:e[sn]?|s)?|feiern?)|(?:fest(?:e[sn]?|s)?|feiern?) (?:in |an |von )?der (?:kita|schule))\b"
    r"(?P<to> (?:fuer|vo[nm]|zu ehren)\b)?"
)
_APOSTROPHES: Final = ("'", "’", "‘", "`", "´")
_FIXED: Final = re.compile(  # "steht noch nicht fest"
    r"\b(?:steht|stehen|stand|standen) (?:(?:noch|nicht|schon|bereits|aber|jetzt|nun|bisher|leider|endgueltig) )*fest\b"
)
_DAY_OF_BOTH: Final = re.compile(r"hochzeitstag|jahrestag|kennenlerntag|valentinst")
_WEDDING: Final = re.compile(r"\whochzeit|\b(?:silbern|golden)\w* hochzeit|hochzeitsjub")  # unless it is that of others
_DAY_OF_MOTHERS: Final = re.compile(r"muttertag|vatertag|geburtstag (?:von )?(?:der|des|dem|vom) (?:frau|mann)")
# The marks around a word for a feast: "," any other sign, ";" the end of a sentence, "v" for "von", "d" a number. The
# feast is that of somebody else only if such a name stands right there. Who is listed with it or follows it counts too
_THEIRS_BEHIND: Final = re.compile(r"[vF]?N(?:,?A?,?[Fvwd]{0,2}[PNU])*")
_THEIRS_BEFORE: Final = re.compile(r"(?:[PNU][Fvw]?[A,]+)*N(?:[wvd]|d;)?$")  # "Mikas 5. Geburtstag"
_PARENTS_DAY: Final = re.compile(rf"{_DAY_OF_MOTHERS.pattern}|{_DAY_OF_BOTH.pattern}")  # without a name too
_ADJECTIVE: Final = re.compile(r"\b(?!(?:eine[rnms]?|diese[rnms]?|alle[rnms]?|keine[rnms]?|jede[rnms]?) )\w+e[rnms]? $")
_OWN: Final = re.compile(rf"\b(?:{_WHOSE}|(?:mein|dein|eue?r|unser|sein|ihr)es)(?: \w+e[rnms]?)? $")
_ANYBODY: Final = re.compile(rf"[dm]ich|[dm]ir|frau|herrn?|mann|beiden?|{_WHOSE}")  # "für dich": may be a parent


_NIX: Final = re.compile(r"\bnix\b")


def _fold(text: str) -> str:
    """One spelling: no case, ä as ae, ß as ss, no accents, and "nix" is "nichts"."""
    text = _NIX.sub("nichts", text.casefold()).replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall("".join(c for c in unicodedata.normalize("NFC", text) if not unicodedata.combining(c)))


_ERRAND: Final = re.compile(  # "Kuchen zu Idas Geburtstag backen" is due on another day than the birthday
    r" (?:(?:ein)?kaufen|besorgen|bestellen|backen|basteln|(?:ein|ver)packen|planen|vorbereiten|schreiben|aussuchen"
    r"|einladen|ueberlegen|organisieren|reservieren|anfragen|buchen|naehen|malen)\Z"
)


_PURCHASE: Final = re.compile(r" (?:(?:ein)?kaufen|besorgen|bestellen|backen|basteln|(?:ein|ver)packen|aussuchen)\Z")


def is_birthday(text: str) -> bool:
    """The one rule for what moss takes for a birthday, whose day is never told exactly: one of the words the filter
    knows for it, or somebody gets an age."""
    return privacy._BIRTH_WORD.search(_fold(text)) is not None or tells_an_age(text)


def tells_an_age(text: str) -> bool:
    """ "wird sieben", "7 Jahre", "ist sechs geworden", "6. Geburtstag". "Es werden 5 Kuchen gebraucht" is none: what is
    counted stands right behind the number."""
    tokens = _tokens(text)
    folded = " ".join(map(_fold, tokens))
    if _TURNED.search(folded) is not None:
        return True
    for found in _TURNING.finditer(folded):
        behind = tokens[folded.count(" ", 0, found.end()) + 1 :][:1]
        if found[0].endswith(("jahr", "jahre")) or not behind or not behind[0][0].isupper():
            return True
    return False


def _family_name(name: str) -> str:
    """ "Muster" in "Erika Muster" and in "Muster, Erika"."""
    words = _tokens(name.partition(",")[0])
    return _fold(words[-1]) if words else ""


def _near_mark(kind: str, word: str) -> str:
    if kind in "Aw" and not any(map(str.isalnum, word)):
        return ","
    if word.isdigit():
        return "d"
    return ";" if kind == "S" else "v" if word in ("von", "vom") else kind


class _Text:
    """One text as marks: P a parent, N somebody else on the list, G a word for a present, F "für", A "und" or a comma,
    S a full stop and the like, w any other word, U an unknown one while a parent is missing on the list.

    `who` has the parents a P may be, empty if the word does not say. A U may be a parent as well.
    """

    def __init__(self, marks: Sequence[tuple[str, frozenset[Name]]], folded: str, starts: Sequence[int]) -> None:
        self.kinds = "".join(kind for kind, _ in marks)
        self.who = [who for _, who in marks]
        self.folded = folded
        self.starts = starts  # where each mark begins in `folded`

    def is_feast_of_somebody_else(self) -> bool:
        """Does every word for a feast belong to a listed non-parent, with no parent within two words of it?"""
        words = map(self._word, self.starts, [*self.starts[1:], len(self.folded) + 1], strict=True)
        around = "".join(map(_near_mark, self.kinds, words, strict=True))
        for feast in _DAY_OF_ONE.finditer(self.folded):
            first, last = (bisect_right(self.starts, at) - 1 for at in (feast.start(), feast.end() - 1))
            before, inside, behind = (
                around[max(0, first - 40) : first],
                around[first : last + 1],
                around[last + 1 :][:40],
            )
            theirs = [m[0] for m in (_THEIRS_BEFORE.search(before), _THEIRS_BEHIND.match(behind)) if m]
            near = re.sub("[A,;]", "", before)[-2:] + inside + re.sub("[A,;]", "", behind)[:2] + "".join(theirs)
            if set(near) & {"P", "U"} or not (theirs or "N" in inside):
                return False
        return True

    def without_common_feasts(self) -> _Text:
        """The same marks, but a feast that belongs to nobody ("Laternenfest") and "steht noch nicht fest" are no word
        for a feast any more. It stays one if a parent or "euer" stands before it or "für" behind it, and every one
        does if something is "für" a parent or somebody gets an age: then it may be the day of that parent."""

        def blank(found: re.Match[str]) -> str:
            return "x" * len(found[0])

        text = _FIXED.sub(blank, self.folded)
        if not self.receivers() and not _TURNING.search(self.folded):
            for feast in reversed([*_COMMON_FEAST.finditer(text)]):
                first = bisect_right(self.starts, feast.start()) - 1
                before = text[: feast.start()]
                if first > 1 and _ADJECTIVE.search(before):  # "Erikas großes Sommerfest"
                    first -= 1
                if first > 1 and self._word(self.starts[first - 1], self.starts[first]) in _APOSTROPHES:
                    first -= 1  # "Jonas’ Sommerfest"
                is_owned = self.kinds[max(0, first - 1) : first] in ("P", "U") or _OWN.search(before)
                if not is_owned and not feast["to"]:
                    text = text[: feast.start()] + "x" * len(feast["feast"]) + text[feast.end("feast") :]
        return _Text(list(zip(self.kinds, self.who, strict=True)), text, self.starts)

    def _word(self, start: int, end: int) -> str:
        return self.folded[start:end].strip()

    def parents(self) -> list[frozenset[Name]]:
        return [who for kind, who in zip(self.kinds, self.who, strict=True) if kind in "PU"]

    def receivers(self) -> list[frozenset[Name]]:
        """The parents in a list behind "für"."""
        lists = _RECEIVERS.finditer(self.kinds)
        return [self.who[i] for m in lists for i in range(*m.span()) if self.kinds[i] in "PU"]

    def is_for_one_parent(self) -> bool:
        """A parent behind "für", and not only "die Eltern", who can be the guests."""
        words = list(map(self._word, self.starts, [*self.starts[1:], len(self.folded) + 1], strict=True))
        behind = {i for m in _RECEIVERS.finditer(self.kinds) for i in range(*m.span())}
        return any(self.kinds[i] in "PU" and re.fullmatch(_ALL_PARENTS, words[i]) is None for i in behind)

    def is_getting(self) -> bool:
        """ "Jonas braucht", "bekommt Papa", but not "Jonas backt und wir brauchen"."""
        words = list(map(self._word, self.starts, [*self.starts[1:], len(self.folded) + 1], strict=True))
        beside = (words[max(0, i - 1) : i + 2] for i, kind in enumerate(self.kinds) if kind in "PU")
        return any(_GETS.match(word) for near in beside for word in near)

    def is_for_somebody_else(self) -> bool:
        """One present, and behind its receiver no parent and no unknown word: "Jonas holt das Geschenk für Mika"."""
        return re.fullmatch(r"[^GU]*Gw{0,2}FN[^GPU]*", self.kinds) is not None and not self.receivers()

    def is_clearly_for_somebody_else(self) -> bool:
        """ "Geschenk für Mika", "Überraschung für die Kinder": one "für", behind it somebody else and nobody more, and
        no parent anywhere."""
        kinds, marks = self.kinds, list(self.kinds)
        for child in _FOR_A_CHILD.finditer(self.folded):
            first, last = (bisect_right(self.starts, at) - 1 for at in (child.start(), child.end() - 1))
            marks[first : last + 1] = ["F", "N", *" " * (last - first - 1)]
            kinds = "".join(marks).replace(" ", "")
        return "G" in kinds and _ONE_RECEIVER.fullmatch(kinds) is not None

    def is_for_a_parent(self) -> bool:
        """A word for a present, a "für" and a parent, anywhere: the code does not work out who belongs to what."""
        return {"G", "F"} <= set(self.kinds) and bool(self.parents())


class Reader:
    """Knows the names of the family. With a parent missing on the list any unknown word may be that parent. Not if
    there is only one, see `family.OneParent`."""

    def __init__(self, names: Sequence[Name]) -> None:
        self.parents = tuple(n for n in names if n.rolle.casefold() == "elternteil")
        self.is_whole = len(self.parents) >= (1 if isinstance(names, family.OneParent) else 2)
        self.theirs: dict[str, set[Name]] = {}  # how a parent is called
        self.others: set[str] = set()  # and how everybody else is
        surnames = Counter(_family_name(n.name) for n in names)
        for n in self.parents:
            surname = _family_name(n.name)
            spoken = {" ".join(map(_fold, _tokens(form))) for form in (n.name, *n.spitznamen)}
            for title in ("frau", "herr", "herrn"):  # a parent, but the list does not say who is a woman
                self.theirs.setdefault(f"{title} {surname}", set())
            first = {_fold(w) for w in _tokens(n.name) if w.isalpha()} - _NO_FIRST_NAME
            is_shared = surnames[surname] > 1 or isinstance(names, family.OneParent)  # then "Mika Muster" is a child
            for one in spoken | (first - {surname} if is_shared else first):
                self.theirs.setdefault(one, set()).add(n)
        for n in names:
            for form in filter(None, map(_tokens, (n.name, *n.spitznamen)) if n not in self.parents else ()):
                words = [_fold(w) for w in form]
                self.others.add(" ".join(words))
                if not _NEVER_ALONE.fullmatch(words[0]) and words[0].removesuffix("s") not in self.theirs:
                    self.others.add(words[0])  # but "Erikas Mutter" does not make "Erikas" somebody else
        self.theirs.pop("", None)
        forms = sorted({*self.theirs, *self.others}, key=len, reverse=True)
        listed = "|".join(map(re.escape, forms)) or r"(?!)"
        parent = "|".join(map(re.escape, self.theirs)) or r"(?!)"
        self._mark = re.compile(
            rf"(?<!\S)(?:(?P<w>(?:familie|eltern) von (?:{parent})s?)|(?P<listed>{listed})s?|(?P<P>{_PARENT_WORDS})"
            rf"|(?P<E>{_ALL_PARENTS})|(?P<G>{_PRESENT})|(?P<F>fuer)|(?P<A>und|oder|sowie|[,&+/])"
            r"|(?P<S>[.!?\n])|\S+)(?!\S)"
        )

    def read(self, *texts: str, letter: bool = False, strict: bool = False) -> _Text:
        """In a letter "Eltern" and "euch" are those it is written to, and count only behind "für". `strict`: every
        unknown word may be a parent, however many are listed."""
        tokens = [t for text in texts for t in (*_tokens(text), "!")]  # each text ends a sentence
        folded = [_fold(t) for t in tokens]
        starts = {}
        at = 0
        for i, word in enumerate(folded):
            starts[at] = i
            at += len(word) + 1
        joined = " ".join(folded)
        marks: list[tuple[str, frozenset[Name]]] = []
        places: list[int] = []
        for m in self._mark.finditer(joined):
            kind, form, who = m.lastgroup, m["listed"], frozenset[Name]()
            if kind == "listed":
                kind = "P" if form in self.theirs or re.fullmatch(_PARENT_WORDS, form) else "N"
                if form not in self.others:  # shared with somebody else: moss cannot say who is meant
                    who = frozenset(self.theirs[form])
            elif kind is None:
                kind = "U" if self._may_be_a_parent(tokens, starts[m.start()], strict) else "w"
            marks.append((kind, who))
            places.append(m.start())
            if kind == "G" and re.match(r"mam[ai]|pap[ai]|partner", m[0]):  # "Papageschenk"
                marks.append(("P", who))
                places.append(m.start())
        kinds = "".join(kind for kind, _ in marks).replace("E", "P")
        behind = {i for m in _RECEIVERS.finditer(kinds) for i in range(*m.span())}
        for i, (kind, who) in enumerate(marks):
            if kind == "E":
                marks[i] = ("w" if letter and i not in behind else "P", who)
        return _Text(marks, joined, places)

    def _may_be_a_parent(self, tokens: Sequence[str], i: int, strict: bool) -> bool:
        before = tokens[i - 1]  # in front of the first word that is the last "!"
        named = _fold(before) in ("frau", "herr", "herrn") or not is_known(tokens[i], not before[0].isalnum())
        named = named or (strict and _ANYBODY.fullmatch(_fold(tokens[i])))
        return bool(named) and tokens[i][0].isalpha() and (strict or not self.is_whole)


def _named(text: _Text, claim: str, parents: Sequence[Name]) -> Receivers:
    """For whom a present is that has to be kept private. In doubt nobody is named: moss may only tell the giver."""
    claimed = {p for p in parents if p.name == claim}
    if claim == _BOTH_PARENTS:
        return tuple(parents) if len(parents) > 1 else UNCLEAR
    if any(len(who) != 1 for who in text.parents()):
        return UNCLEAR  # "Mama" or "Frau Muster", and moss does not know which of them that is
    named = set().union(*text.receivers())
    everybody = set().union(*text.parents())
    if not claimed and named == everybody:
        claimed = named  # the text alone: whoever stands behind "für", if no other parent is in it
    if named - claimed or (everybody and not everybody & claimed):
        return UNCLEAR
    return tuple(p for p in parents if p in claimed)


def gift_for(texts: Sequence[str], names: Sequence[Name]) -> Receivers:
    """Is this a present for a parent, and for whom? Only for words that Claude was never asked about.

    None: both parents may read it. The parents: they are named as the receivers. `UNCLEAR`: private too, and moss
    cannot say for whom. With a word for a present only "Geschenk für Mika" is shared: one "für", right behind it
    somebody else on the list, no parent anywhere, and after it no name, unknown word or second present. What Claude has
    answered belongs into `claimed_gift`.
    """
    reader = Reader(names)
    text = reader.read(*texts, strict=True)
    if "G" in text.kinds:
        shared = _ONE_RECEIVER.fullmatch(text.kinds) and _whose_day(reader, [text]) is None
    else:
        shared = not (text.parents() and _SECRET.search(text.folded))
    return None if shared else _named(text, _NOT_CLEAR, reader.parents)


def gift_beside(text: str, beside: Sequence[str], names: Sequence[Name], others: Sequence[str] = ()) -> Receivers:
    """`gift_for` for a text that comes to others which both parents may read already.

    `beside` is read as one text with it: the title. `others` stand next to it, each on its own: the steps, the note.
    Beside "Geschenk für Mika" the text "eins für Anna" is a present too, and moss cannot say more than that. None too
    if the new text has no word for a present, names nobody who may be a parent and asks for no secret: then it tells
    nothing that the others do not.
    """
    reader = Reader(names)
    new = reader.read(text, strict=True)
    if not is_about_a_present(new) and not new.parents():
        return None
    found = gift_for((*beside, text), names)
    if found is not None:
        return found
    for other in (reader.read(one, strict=True) for one in others):
        if any(is_about_a_present(a) and _names_a_receiver(b) for a, b in ((new, other), (other, new))):
            return UNCLEAR
    return None


PRESENT_DAYS: Final = re.compile(  # days with presents, whoever gets them
    r"geburtstag|weihnacht|heiligabend|bescherung|nikolaus|christkind|advent|hochzeitstag|jahrestag|kennenlerntag"
    r"|valentin|muttertag|vatertag|namenstag|jubilaeum"
)
_GETS: Final = re.compile(r"brauch|bekomm|krieg|wuensch")
_TO_THE_DAY: Final = re.compile(rf"\bzu[mr]? (?:\S+ ){{0,3}}?\S*(?:{PRESENT_DAYS.pattern})")


def gift_for_the_day(texts: Sequence[str], names: Sequence[Name]) -> Receivers:
    """`gift_for` for an order that has no word for a present: "Laufschuhe für Jonas zum Geburtstag". The party that
    both parents plan is none: "Geburtstag von Jonas", "Geburtstag von Mika"."""
    reader = Reader(names)
    text = reader.read(*texts)
    return _named(text, _NOT_CLEAR, reader.parents) if _is_for_the_day(text) else None


def is_a_present(texts: Sequence[str], names: Sequence[Name]) -> bool:
    """Is this a present for a parent, with a word for it or only by its day? The one question for a text that Claude
    was not asked about."""
    return gift_for(texts, names) is not None or gift_for_the_day(texts, names) is not None


def _is_for_the_day(text: _Text) -> bool:
    """Does a parent get something on a day with presents? Not on the day of somebody else."""
    if not text.parents() or not PRESENT_DAYS.search(text.folded):
        return False
    if _DAY_OF_ONE.search(text.folded) and text.is_feast_of_somebody_else():
        return False
    if text.receivers() or text.is_getting():
        return True
    return "N" not in text.kinds and _TO_THE_DAY.search(text.folded) is not None


def is_about_a_present(text: _Text) -> bool:
    return "G" in text.kinds or _SECRET.search(text.folded) is not None


_FEAST_OF_A_CHILD: Final = re.compile(r"\bkindergeburtstag")


def may_be_for_a_parent(head: Sequence[str], texts: Iterable[str], names: Sequence[Name]) -> bool:
    """Could something in a plan that both read be a present or a secret between the parents? In doubt yes. It is none
    if the plan is the feast of somebody else by its title and occasion (`head`) and no text beside the present names a
    parent. In any plan it is none if its own text says that somebody else gets it, and no other text goes on with it.
    """
    reader = Reader(names)
    title = reader.read(*head)
    if _whose_day(reader, [title]) is not None:
        return True
    is_theirs = not title.parents() and ("N" in title.kinds or _FEAST_OF_A_CHILD.search(title.folded) is not None)
    typed = list(texts)
    texts = [reader.read(one) for one in typed]
    if any(text.is_for_one_parent() for text in texts):
        return True  # "Etwas Schönes für Papa besorgen" has no word for a present
    found = [(one, text) for one, text in zip(typed, texts, strict=True) if is_about_a_present(text)]
    unsure = [one for one, text in found if _SECRET.search(text.folded) or text.parents() or not is_theirs]
    if not all(_is_clearly_for_somebody_else(reader, one) for one in unsure):
        return True
    return bool(unsure) and any(_names_a_receiver(text) for text in texts)  # "Mama bekommt auch eins"


def _is_clearly_for_somebody_else(reader: Reader, one: str) -> bool:
    text = reader.read(one, strict=True)
    return text.is_clearly_for_somebody_else() and _whose_day(reader, [text]) is None


_TOO: Final = re.compile(r"\b(?:auch|ebenso|ebenfalls|eins|be?kommt|kriegt)\b|\beine[nrs]?(?= [!.?,])")


def _names_a_receiver(text: _Text) -> bool:
    """Can it go on with the present of another text: "eins für Anna", "Anna auch", "und Anna"? Not "Anna holt Saft"."""
    if text.receivers():
        return True
    return "P" in text.kinds and (
        _TOO.search(text.folded) is not None or re.fullmatch("[AP]+S", text.kinds) is not None
    )


def claimed_gift(texts: Sequence[str], names: Sequence[Name], claim: str, day: Sequence[str] = ()) -> Receivers:
    """The same for a part of an answer of Claude: `claim` is its `geschenk_fuer`, with the name of the parent back.

    A word for a present is shared only if Claude says that somebody else gets it, and no parent stands in the part, or
    somebody else stands right behind "für". Any other claim beside such a word keeps it private. `day` are the texts
    that may name a parent's own day: there no present is shared.
    """
    reader = Reader(names)
    text = reader.read(*texts)
    return _on_the_day(_whose_day(reader, [reader.read(*day)]), text, _judged(reader, text, claim))


def _judged(reader: Reader, text: _Text, claim: str) -> Receivers:
    if claim in (_NO_PRESENT, _SOMEBODY_ELSE) and "G" not in text.kinds:
        return None
    if claim == _SOMEBODY_ELSE and not _PARENTS_DAY.search(text.folded):
        if not text.parents() or text.is_for_somebody_else():
            return None
    return _named(text, claim, reader.parents)


def _whose_day(reader: Reader, texts: Iterable[_Text]) -> frozenset[Name] | None:
    """The parents whose own day one of these texts names; empty if moss cannot say whose, None if there is no such day.

    A parent and a birthday or a feast in one text are enough: then only the giver may know. Only a feast that clearly
    belongs to somebody else ("Geburtstag von Mika", "Mikas Geburtstag") is not the parent's.
    """
    found: set[frozenset[Name]] = set()
    for text in texts:
        who = text.parents()
        if _DAY_OF_BOTH.search(text.folded) or (_WEDDING.search(text.folded) and (who or "N" not in text.kinds)):
            found.add(frozenset(reader.parents))
        elif _DAY_OF_MOTHERS.search(text.folded) or (
            who and _DAY_OF_ONE.search(text.folded) and not text.is_feast_of_somebody_else()
        ):
            found.add(who[0] if len(set(who)) == 1 else frozenset())
    if not found:
        return None
    return found.pop() if len(found) == 1 else frozenset()


def _on_the_day(whose: frozenset[Name] | None, part: _Text, gift: Receivers) -> Receivers:
    """On a parent's own day no present is shared, and only a present for this parent has a named receiver."""
    if whose is None or (gift is None and "G" not in part.kinds):
        return gift
    return gift if gift is not None and whose.issuperset(gift) else UNCLEAR


def _part_gifts(whose: frozenset[Name] | None, parts: Sequence[tuple[_Text, Receivers]]) -> list[Receivers]:
    """The parts of one plan. On a parent's day one present makes each part private that names them ("ablenken")."""
    marks = [_on_the_day(whose, text, gift) for text, gift in parts]
    if whose is None or not any(gift is not None for gift in marks):
        return marks

    def names_them(text: _Text) -> bool:
        return any(not whose or not who or who & whose for who in text.parents())

    return [
        UNCLEAR if gift is None and names_them(text) else gift for (text, _), gift in zip(parts, marks, strict=True)
    ]


def _whole_gift(
    reader: Reader, title: _Text, order: Sequence[_Text], letter: _Text, claim: str, whose: frozenset[Name] | None
) -> tuple[Receivers, Why | None]:
    """Is the whole plan a present, and what says so? If not, its parts are judged one by one.

    Wide on purpose: a private plan stays with the one who wrote, who can share it. `order` has the answers too, and at
    its end the occasion and the title, which can be from the calendar.
    """
    said = (*order, letter)
    with_parent = [text for text in said if text.parents()]
    receivers = _on_the_day(whose, title, _judged(reader, title, claim))
    why: Why
    if receivers is not None:
        why = "claude" if claim not in (_SOMEBODY_ELSE, _NO_PRESENT) else "title"
    elif with_parent and any(_SECRET.search(text.folded) for text in said):
        receivers, why = _named(with_parent[0], claim, reader.parents), "secret"
    elif about := [text for text in said if text.is_for_a_parent()]:
        receivers, why = _named(about[0], claim, reader.parents), "letter" if about[0] is letter else "order"
    elif about := [text for text in order[:-2] if _TO_THE_DAY.search(text.folded) and _is_for_the_day(text)]:
        # "zum Geburtstag": the thing is the plan. In "Weihnachten planen, Erika bekommt …" it is a part, judged alone.
        # Not a title from the calendar, both know it
        receivers, why = _named(about[0], claim, reader.parents), "order"
    else:
        return None, None
    # what was written names the receiver, or nobody is named: a wrong number would tell the one who gets the present
    texts = [text for text in said if "G" in text.kinds or _SECRET.search(text.folded)]
    named = {who for text in texts for who in text.receivers() or text.parents()}
    if texts and named != {frozenset({p}) for p in receivers}:
        return UNCLEAR, why
    return receivers, why


def _one_receiver(marks: Iterable[Receivers], whose: frozenset[Name] | None) -> Receivers:
    """For whom a plan is that became private because of its parts."""
    found = {mark for mark in marks if mark is not None}
    if len(found) == 1 and UNCLEAR not in found:
        return found.pop()
    return tuple(whose) if whose is not None and len(whose) == 1 else UNCLEAR


_SMALL_WORDS: Final = frozenset(  # they tell nothing, wherever they stand
    "fuer ueber unter nach noch beim oder auch dann wenn nicht eine einen einem einer eines dies diese diesen dieser "
    "alle allen aller unser unsere unseren unserem unserer euer eure euren eurem eurer mein meine meinen meinem meiner "
    "dein deine deinen deinem deiner sein seine seinen seinem seiner ihre ihren ihrem ihrer wird werden sind haben "
    "gemeinsam zusammen wieder schon".split()
)


def _long_words(folded: str) -> set[str]:
    return {w for w in folded.split() if len(w) >= 4 and w.isalpha()} - _SMALL_WORDS


def _tells_it(headline: _Text, private: Iterable[_Text], said: set[str], names: Sequence[Name]) -> bool:
    """Does the title or the occasion share a word with a private part ("Weihnachten mit Konzertkarten")?

    `said` are the words of the occasion itself. The names on the list do not count: they tell no present, and those of
    the parents are looked at before.
    """
    listed = {_fold(w).removesuffix("s") for n in names for form in _called(n) for w in form}
    told = {w for text in private for w in _long_words(text.folded)}
    ours = {w for w in _long_words(headline.folded) - said if w.removesuffix("s") not in listed}
    return any(one.startswith(other) or other.startswith(one) for one in ours for other in told)


# ---- what may be stored ----------------------------------------------------------------------------------------------


def _stored(text: str, limit: int) -> str | None:
    """The text as the store keeps it, by the rule of the store itself; None if it refuses it."""
    try:
        return memory._text(text, limit)
    except memory.EntryError:
        return None


_NO_STOP: Final = privacy._ABBREVIATIONS - {"do", "mo", "so", "max", "min"} | {"uvm"}
_KEEPS_ITS_STOP: Final = re.compile(  # "bis zum 29.3.", "z. B.", "Teller, Becher usw.", "..."
    rf"(?:\d|\b(?:[^\W\d_]|{'|'.join(sorted(_NO_STOP))})|\.)\.\Z", re.IGNORECASE
)


def step_text(text: str) -> str:
    """A step as it is stored: without the full stop at its end, for a day comes behind it."""
    text = text.rstrip()
    is_a_stop = text.endswith(".") and len(text) > 1 and _KEEPS_ITS_STOP.search(text) is None
    return text[:-1].rstrip() if is_a_stop else text


MOST_QUESTIONS: Final = 10  # of Claude in one answer; the days of a letter that no step has come on top
AFTERWARDS: Final = timedelta(days=14)  # so long after its last day a plan may still have steps: "Kostüm zurückgeben"


def _step_fits(text: str, day: date | None, last: date, today: date) -> bool:
    """`last`: of the plan."""
    return day is not None and today <= day <= last + AFTERWARDS and _stored(text, 200) is not None


def _not_too_late(day: date | None, target: date, last: date, is_told: bool, today: date) -> date | None:
    """No step falls away only because it is late. If Claude did not know the day of the plan, a step behind it was
    meant to come before it: "Geschenk besorgen". Otherwise it may lie behind it, but not for ever."""
    if day is None or day <= last:
        return day
    return min(day, last + AFTERWARDS) if is_told else max(today, target - timedelta(days=1))


def _with_room(
    raws: Sequence[Mapping[str, Any]], marks: Sequence[Receivers], target: date, today: date
) -> list[date | None]:
    """The day of every step. A guessed one that should have been done before tomorrow gets a new day: in their order
    from tomorrow on, over a week at most and before the first step that still fits. If the plan is for tomorrow or for
    today, or a named day is today, there is no room, and all of them are for today."""
    days = [target - raw["tag"] if isinstance(raw["tag"], timedelta) else raw["tag"] for raw in raws]
    late = {i for i, raw in enumerate(raws) if isinstance(raw["tag"], timedelta) and days[i] <= today}
    tomorrow = today + timedelta(days=1)
    if target <= tomorrow:
        return [today if i in late else day for i, day in enumerate(days)]
    found = list(days)
    for shared in (True, False):  # apart: a gap between the shared steps would tell of a present
        seen = [i for i, mark in enumerate(marks) if mark is None or not shared]
        fits = [day for i in seen if i not in late and (day := days[i]) is not None and day >= today]
        start = min([tomorrow, *fits])  # never behind what has to be done today
        room = (min([target, today + timedelta(days=8), *fits]) - start).days or 1
        ours = [i for i in seen if i in late and (marks[i] is None) == shared]
        order = list(dict.fromkeys(_key_text(raws[i]["text"]) for i in sorted(ours, key=lambda i: days[i])))
        for i in ours:  # the same step twice stays one
            found[i] = start + timedelta(days=order.index(_key_text(raws[i]["text"])) * room // len(order))
    return found


def valid(plan: Plan, today: date) -> bool:
    """May this plan be stored? Title and occasion, a target that is not over, 1 to 20 steps from today to two weeks
    after the end."""
    last = plan.end_on or plan.target_on
    questions = [_stored(q, 3000) for q in plan.questions]
    return (
        _stored(plan.title, 100) is not None
        and _stored(plan.occasion, 100) is not None
        and today <= plan.target_on <= last
        and 1 <= len(plan.steps) <= memory.MAX_STEPS
        and all(_step_fits(step.text, step.due_on, last, today) for step in plan.steps)
        and len(questions) <= memory.MAX_QUESTIONS
        and None not in questions
        and len("\n".join(q for q in questions if q)) <= 3000
    )


_KINDS: Final[Mapping[str, Kind]] = {"anlass": "occasion", "post": "mail", "saison": "season"}


_OPEN_QUESTIONS: Final = "Offene Fragen klären"  # the step of a plan that has only questions
NOT_PLANNED: Final = (
    "Im Text steht auch "  # so begins the question about a day that is in no step, also for `chat_plans`
)


def _is_health(names: Sequence[Name], *texts: str) -> bool:
    """One entry is judged as a whole: "Bei Dr. Huber anrufen" is health because a day belongs to it."""
    return privacy.is_health("\n".join(texts), names)


_DAY_WORDS: Final = frozenset(["wann", "tag", "termin", "datum", "wochentag"])
_ABOUT_THE_DAY: Final = _DAY_WORDS | frozenset(  # all other words of a question that asks only for the day of a feast
    """an am um zu auf fuer von mit und welchem welcher welchen welches der die das den dem ein eine einen euer eure
    euren eurer eurem ihr euch es wollt moechtet werdet wir sollt soll sollen wird werden ist sind habt gibt steht
    findet hat passt schon bereits genau denn eigentlich noch lieber besten fest feststeht festgelegt geplant
    vorgesehen statt stattfinden sein feiern feiert gefeiert feier party""".split()
)


_FEAST_ITSELF: Final = re.compile(r"(?:kinder)?geburtstag(?:s(?:feier|party|fest))?s?|feier|party")


def _is_the_feast(title: str, names: Sequence[Name]) -> bool:
    """Is the plan the feast itself, so that its day is that of the feast? Only if the title says nothing else beside
    names, small words and the day: "Kindergeburtstag von Mika feiern", not "Raum für den Kindergeburtstag mieten"."""
    called = {_fold(word) for name in names for form in _called(name) for word in form} | _KIN | _RELATED
    words = _tokens(_fold(_WHEN.sub(" ", _CLOCK.sub(" ", _DATE.sub(" ", title)))))
    left = [word for word in words if word[0].isalpha() and not {word, word.removesuffix("s")} & called]
    feasts = [word for word in left if _FEAST_ITSELF.fullmatch(word) or word == "kinderfeier"]
    return bool(feasts) and set(left) <= _ABOUT_THE_DAY | set(feasts)


def _without_the_day(text: str, invented: date | None, feast: str, today: date) -> str:
    """What is left of a question if moss knows the day of the plan and Claude did not: "An welchem Tag wollt ihr
    feiern?" goes, with the day that Claude proposes beside it. In doubt a question stays: "Bis wann sollen die Gäste
    zusagen?", "An welchem Tag kommt Oma?". `feast`: how the plan is called, empty if it is not the feast itself; then
    moss does not know the day of the feast."""
    ours = {word.removesuffix("s") for word in _tokens(_fold(feast))}
    sentences = _SENTENCE_END.split(text)
    left, asks = [], False
    for sentence in sentences:
        words = {word for word in _tokens(_fold(sentence)) if word[0].isalnum()}
        others = {word for word in words - _ABOUT_THE_DAY if not _FEAST_ITSELF.fullmatch(word)}
        if feast and sentence.endswith("?") and words & _DAY_WORDS and {w.removesuffix("s") for w in others} <= ours:
            asks = True
        elif invented is None or invented not in days_in(sentence, today):
            left.append(sentence)
    if len(left) == len(sentences):
        return text
    if asks:  # what stands beside it is often only the proposal: "Zum Beispiel am 17. April."
        left = [one for one in left if not days_in(one, today)]
    return " ".join(left) if any("?" in one for one in left) else ""


def _invented_day(sheet: _Sheet, back: Mapping[str, Any]) -> date | None:
    """The day that Claude gives a plan, if no text of the request names it."""
    day = back["zieltag"]
    is_named = isinstance(day, date) and any(day in days_in(piece.text, sheet.today) for piece in sheet.pieces)
    return day if isinstance(day, date) and not is_named else None


def _without_guessed_days(sheet: _Sheet, back: Back, target: date) -> Back:
    """The answer to a request that has kept back the day of the plan. A day of a step that no text of it names is
    a guess then. It says only how long before the plan Claude wants the step, if Claude has guessed that day too.
    Otherwise it says no more than the order of the steps, and moss spreads them over the time that is left."""
    named = {day for piece in sheet.pieces for day in days_in(piece.text, sheet.today)}
    days = [step["tag"] for step in back["schritte"]]
    # one behind the plan is pulled before it in any case (`_not_too_late`)
    loose = [i for i, day in enumerate(days) if isinstance(day, date) and day not in named and day <= target]
    if not loose:
        return back
    order = sorted({back["schritte"][i]["tag"] for i in loose})
    left = max((target - sheet.today).days, 0)
    guessed = back["zieltag"] if not back.knows_target else None
    steps = list(back["schritte"])
    for i in loose:
        day = steps[i]["tag"]
        before = guessed - day if guessed else timedelta(left - left * (order.index(day) + 1) // (len(order) + 1))
        steps[i] = {**steps[i], "tag": before}
    found = Back({**back, "schritte": steps})
    found.own, found.knows_target = back.own, back.knows_target
    return found


def read_plan(
    back: Mapping[str, Any],
    subject: Subject,
    names: Sequence[Name],
    today: date,
    *,
    is_told: bool = True,
    invented: date | None = None,
) -> Thought | None:
    """The plan in an answer of "durchdenken" (from `bring_back`), or None if none is left that may be stored.

    A bad step or question, and one about health, is dropped and counted; health in the title or the occasion costs the
    plan, in "warum jetzt" only that. The day and the occasion of the subject stay, whatever Claude says. `is_told`:
    Claude knew the day of the plan. If not, but the plan has one, then nothing asks for it or names the `invented` one.
    A part about a present is never counted: the number would tell of it.

    Every part is judged before one is dropped: a present that falls away still makes the run secret.
    """
    title = _stored(back["titel"], 100)
    occasion = _stored(back["anlass"] if subject.occasion is None else entry_title(subject.occasion), 100)
    target: date | None = subject.day or back["zieltag"]
    if title is None or occasion is None or target is None:
        return None
    end = subject.last_day if subject.last_day is not None and subject.last_day > target else None
    asks_for_end = end in subject.open_days  # asked about before, although it was the end
    if end is None:  # "vom 7.8. bis 21.8.", typed by a parent: the second day is no deadline that nobody has planned
        typed, written = (
            max((span.last for span in spans_in(text, today) if span.first == target), default=None)
            for text in (subject.order, subject.letter)
        )
        end = max((day for day in (typed, written) if day is not None), default=None)
        asks_for_end = end != typed  # in a letter it can be one: "Anmeldung vom 1.3. bis 12.3."
    is_kept_back = not is_told and subject.day is not None
    invented = invented if is_kept_back and invented != target else None
    if invented is not None and invented in days_in(title, today):
        title = occasion
    head = (title, occasion, day_text(target, end))
    why_now = _stored(back["warum_jetzt"]["text"], 500) or ""
    if _is_health(names, *head, why_now) or invented in days_in(why_now, today):
        why_now = ""
    given = given_days(subject, today)
    reader = Reader(names)
    # the occasion of Claude is judged also if the subject has its own
    headline = reader.read(*dict.fromkeys((title, occasion, back["anlass"])))
    order = [reader.read(text) for text in (subject.order, *subject.answers, subject.occasion or "", subject.title)]
    letter = reader.read(subject.letter, letter=True)
    whose = _whose_day(reader, (headline, *order, letter))
    whole, why_private = _whole_gift(reader, headline, order, letter, back[_GIFT_FIELD], whose)
    raws = [back["warum_jetzt"], *back["schritte"], *back["fragen"]]
    # what moss assumes says as much as the question: both are judged as one
    said = [" ".join(filter(None, (raw["text"], raw.get("annahme")))) for raw in raws]
    parts = [
        (part := reader.read(text), _judged(reader, part, raw[_GIFT_FIELD]))
        for raw, text in zip(raws, said, strict=True)
    ]
    marks = _part_gifts(whose, parts)
    of_questions = marks[1 + len(back["schritte"]) :]

    steps: list[tuple[Step, int | None, Receivers]] = []
    guesses: list[bool] = []
    fitting: list[tuple[tuple[str, date], tuple[Step, int | None, bool], Receivers]] = []
    of_steps = marks[1 : 1 + len(back["schritte"])]
    days = _with_room(back["schritte"], of_steps, target, today)
    for raw, day, mark in zip(back["schritte"], days, of_steps, strict=True):
        text = step_text(raw["text"])
        # A day of a text or of an old step comes as a day. One that is counted back is a guess of Claude, who knows
        # only roughly how much time there is: it is no deadline and never answers for a day of the texts.
        guessed = isinstance(raw["tag"], timedelta) and raw["tag"] != timedelta(0)
        named_day = day
        if guessed or day not in given:  # a day that a parent or a letter names is never moved
            day = _not_too_late(day, target, end or target, is_told or guessed or raw.get("known", False), today)
        fits = _step_fits(text, day, end or target, today) and invented not in days_in(text, today)
        if fits and not _is_health(names, *head, text, day_text(day)):
            is_fixed = day in given and day == named_day and not guessed
            step = Step(memory._text(text, 200), day, is_fixed, "open")
            fitting.append(((_key_text(text), day), (step, raw["ersetzt"], guessed), mark))
    once = _once(fitting)
    for (step, number, guessed), mark in once[: memory.MAX_STEPS]:
        steps.append((step, number, mark))
        guesses.append(guessed)
    dropped_steps = _shared(marks[1 : 1 + len(back["schritte"])]) - _shared(mark for _, _, mark in fitting)
    dropped_steps += _shared(mark for _, mark in once[memory.MAX_STEPS :])

    named = {d for text in (subject.order, subject.letter, *subject.answers) for d in days_in(text, today)}
    sure = {step.due_on for (step, _, _), guessed in zip(steps, guesses, strict=False) if not guessed}
    planned = {target, None if asks_for_end else end, *subject.fixed_days, *sure}
    missing = tuple(sorted(d for d in named | set(subject.open_days) if d > today and d not in planned))
    missing = missing[: memory.MAX_QUESTIONS]
    own: list[tuple[str, Receivers]] = [
        (f"{NOT_PLANNED}{day_text(day)}. Was ist an diesem Tag zu tun?", None) for day in missing
    ]

    asked: list[tuple[str, str, Receivers]] = []
    hints: dict[str, keep.Hint] = {}
    answered: list[Receivers] = []  # moss knows it, so this one is not missing
    called = subject.title or subject.order or subject.occasion or ""  # never as Claude calls it now
    feast = called if _is_the_feast(called, names) else ""
    if is_birthday(feast) and not any(kind in "NPU" for kind in reader.read(feast).kinds):
        # "Kindergeburtstag" names nobody, so "Wann hat Mika Geburtstag?" is about this day too
        feast = " ".join([feast, *(name.name for name in names if name.rolle.casefold() == "kind")])
    for raw, mark in zip(back["fragen"], of_questions, strict=True):
        text = _stored(raw["text"], 3000)
        if text is not None and is_kept_back:
            text = _without_the_day(text, invented, feast, today)
            if not text:
                answered.append(mark)
                continue
        if text is not None and not _is_health(names, *head, text):
            asked.append((_key_text(text), text, mark))
            guess = _stored(step_text(raw.get("annahme") or ""), 200)
            if guess is not None and ("?" in guess or _is_health(names, *head, text, guess)):
                guess = None
            if guess is not None and invented is not None and invented in days_in(guess, today):
                guess = None
            place = (raw.get("schritt") or 0) - 1
            of = back["schritte"][place]["text"] if 0 <= place < len(back["schritte"]) else ""
            hints.setdefault(text, keep.Hint(_stored(step_text(of), 200), guess))
    every = _once(asked)
    # a day of the text stays, the last ones of Claude go
    questions = every[: min(MOST_QUESTIONS, memory.MAX_QUESTIONS - len(own))]
    while len("\n".join(text for text, _ in (*questions, *own))) > 3000:
        questions.pop()
    dropped_questions = _shared(of_questions) - _shared(answered) - _shared(mark for _, _, mark in asked)
    dropped_questions += _shared(mark for _, mark in every[len(questions) :])
    questions += own

    if subject.confirmed and not steps:
        steps.append((Step(_OPEN_QUESTIONS, end or target, False, "open"), None, None))
    if whole is None and any(mark is not None for mark in marks):
        why_now = ""  # both parents would read it, and something in this run is private
        private = [text for (text, _), mark in zip(parts, marks, strict=True) if mark is not None]
        given_words = _long_words(reader.read(subject.occasion or "", subject.title).folded)
        typed = {w for text in (*order, letter) for w in _long_words(text.folded)}
        given_words |= _long_words(reader.read(occasion).folded) & typed  # of the occasion, and Claude did not add it
        # "Weihnachten mit Karten für Erika", "Weihnachten mit Konzertkarten"
        if "P" in headline.kinds or _tells_it(headline, private, given_words, names):
            whole, why_private = _one_receiver(marks, whose), "title"
    plan = Plan(
        title,
        _KINDS[back["art"]],
        occasion,
        target,
        end,
        target in given,
        subject.origin,
        tuple(step for step, _, _ in steps),
        questions=tuple(text for text, _ in questions),
    )
    if not valid(plan, today) or _is_health(names, *plan_texts(PROPOSED, plan)):
        return None
    return Thought(
        plan,
        whole,
        tuple(mark for _, _, mark in steps),
        tuple(mark for _, mark in questions),
        tuple(number for _, number, _ in steps),
        why_now,
        dropped_steps,
        dropped_questions,
        why_private,
        missing,
        whole is not None or any(mark is not None for mark in marks),
        tuple({mark for mark in (whole, *marks) if mark is not None}),
        hints,
    )


def _once[K, T](parts: Iterable[tuple[K, T, Receivers]]) -> list[tuple[T, Receivers]]:
    """Of parts that say the same (`K`) only the first. If one of them is about a present, it is."""
    found: dict[K, tuple[T, Receivers]] = {}
    for key, part, mark in parts:
        first, before = found.get(key, (part, None))
        found[key] = (first, mark if before is None else before)
    return list(found.values())


def _shared(marks: Iterable[Receivers]) -> int:
    return sum(mark is None for mark in marks)


def read_ideas(
    back: Mapping[str, Any],
    known: Mapping[int, Known],
    calendar: Sequence[Event],
    names: Sequence[Name],
    today: date,
    is_there: Callable[[Idea], bool] = lambda idea: False,
) -> tuple[tuple[Idea, ...], Mapping[str, int]]:
    """The ideas in an answer of "wochenausblick" that stay, and how many fell away for which reason.

    `known` has the shared plans under the numbers of their texts; `is_there` also looks at those of the giver. A repeat
    takes none of the three places, and neither does the same idea a second time. A birthday in the `calendar` on the
    day of the idea counts like one in its title.
    """
    kept: list[Idea] = []
    dropped: Counter[str] = Counter()
    for raw in back["ideen"]:
        title, occasion, day = _stored(raw["titel"], 100), _stored(raw["anlass"], 100), raw["zieltag"]
        why_now = _stored(raw["warum_jetzt"], 500) or ""
        if title is None or occasion is None or day is None or day < today:
            dropped["invalid"] += 1
            continue
        # judged as Claude sent it: also a reason that is too long to keep may say that it is a present
        texts = (title, occasion, raw["warum_jetzt"])
        if _is_health(names, *texts, day_text(day)):
            dropped["health"] += 1
            continue
        days = [title, occasion, *(e.title for e in calendar if e.day <= day <= (e.last_day or e.day))]
        gift = claimed_gift(texts, names, raw[_GIFT_FIELD], day=days)
        idea = Idea(title, occasion, _KINDS[raw["art"]], day, why_now, raw["gleich_wie"], gift)
        # only the same title: two ideas for one occasion are two
        before = {-n: Known(k.title, k.occasion, k.day, None, "planned") for n, k in enumerate(kept, 1)}
        if is_repeat(idea, {**known, **before}) or is_there(idea):
            dropped["repeat"] += 1
        elif gift == UNCLEAR:  # no parent asked for it, so there is nobody it may be shown to
            dropped["unclear"] += 1
        elif len(kept) == MAX_IDEAS:
            dropped["many"] += 1
        else:
            kept.append(idea)
    return tuple(kept), dropped


# ---- was it there before ---------------------------------------------------------------------------------------------

_KIN: Final = frozenset(("oma", "opa", "omi", "opi", "tante", "onkel", "frau", "herr", "familie", "dr"))


def is_repeat(new: Event | Idea | Subject, known: Mapping[int, Known]) -> bool:
    """Is there a plan for this already? What a parent orders never is a repeat.

    An event: same title, and the days touch; a series is locked for half a year. An idea, within half a year: what
    Claude calls the same, the same title, or the same occasion as something proposed, rejected or expired. Beside a
    planned party the occasion alone does not count: the present for it may stand there too.
    """
    if isinstance(new, Subject):
        return False
    title = _key(new.title)
    if isinstance(new, Event):
        same = [k for k in known.values() if title and title in (_key(k.title), _key(k.occasion))]
        if new.series:
            return any(abs(new.day - k.day) < HALF_YEAR for k in same)
        return any(new.day <= (k.last_day or k.day) and k.day <= (new.last_day or new.day) for k in same)
    near = {n: k for n, k in known.items() if abs(new.day - k.day) < HALF_YEAR}
    # the numbers of the texts begin with 1; the keys below that are only for the code
    return new.same_as in {n for n in near if n > 0} or any(
        title == _key(k.title)
        or (k.standing in ("proposed", "rejected", "expired") and _key(new.occasion) == _key(k.occasion))
        for k in near.values()
    )


def _birthday_title(person: Name) -> str:
    return entry_title(f"Geburtstag von {person.name}")


def birthdays(names: Sequence[Name], today: date) -> list[Event]:
    """The stored birthdays of the next eight weeks, one for each person. In a short year 29 February is the 28th."""
    found = []
    for n in names:
        if n.art != "person" or (born := n.geburtsdatum) is None:
            continue
        for year in (today.year, today.year + 1):
            try:
                day = date(year, born.month, born.day)
            except ValueError:
                day = date(year, 2, 28)
            if today <= day <= today + AHEAD:
                found.append(Event(day, None, _birthday_title(n)))
    return sorted(found, key=lambda e: e.day)


def is_stored_birthday(entry: Event, names: Sequence[Name]) -> bool:
    """Is this the birthday of somebody in the list, on the stored day? The code finds those without Claude.

    A second name in the title that has no birthday there keeps the entry: "Geburtstag Mika und Paul" is Paul's too.
    """
    words = [_fold(w) for w in _tokens(entry.title) if w[0].isalpha()]
    title = f" {' '.join(w.removesuffix('s') for w in words)} "
    if not is_birthday(entry.title):
        return False
    day = (entry.day.day, entry.day.month)
    born = [n for n in names if n.geburtsdatum and (n.geburtsdatum.day, n.geburtsdatum.month) == day]
    called = {" ".join(_fold(w).removesuffix("s") for w in form) for n in born for form in _called(n)}
    called |= {w.removesuffix("s") for w in ("mama", "mami", "mutti", "papa", "papi", "vati") if _has_parent(born)}
    left = title
    for form in sorted(called, key=len, reverse=True):
        left = left.replace(f" {form} ", "  ")
    if left == title:
        return False
    rest = set(left.split()) - {_fold(w).removesuffix("s") for n in born for w in _tokens(n.name)}
    listed = {_fold(w).removesuffix("s") for n in names for form in _called(n) for w in form} - _KIN
    typed = {_fold(w).removesuffix("s"): w for w in _tokens(entry.title)}
    return not any(w in listed or not is_known(typed[w], False) for w in rest)


def _called(person: Name) -> list[list[str]]:
    """How somebody is called, in words: "Mika Muster" is also Mika, "Oma Erna" is also Erna, but nobody is "Oma"."""
    forms = [words for form in (person.name, *person.spitznamen) if (words := _tokens(form))]
    alone = [w for w in _tokens(person.name) if w.isalpha() and _fold(w) not in _KIN | _NO_FIRST_NAME]
    return [*forms, *([w] for w in alone[:1])]


def _has_parent(names: Sequence[Name]) -> bool:
    return any(n.rolle.casefold() == "elternteil" for n in names)


def event_text(label: str, event: Event) -> str:
    if event.count == 1:
        return titled(label, event.title, event.day, event.last_day)
    following = NO_DAY if is_birthday(event.title) else f"der nächste am {day_text(event.day)}"
    return f"{label}: {event.title}, {_series_text(event)}, {following}"


def _series_text(event: Event) -> str:
    distance = "mehrmals in der Woche" if event.every is None else f"im Abstand von {event.every} Tagen"
    return f"{event.count} Termine {distance}"


def _grid(days: Sequence[date]) -> tuple[set[date], int | None]:
    """The days on the grid of the first three in the same distance, and that distance. A gap in between is fine."""
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
    for i, (one, two) in enumerate(zip(gaps, gaps[1:], strict=False)):
        if one == two:
            return {d for d in days if (d - days[i]).days % one == 0}, one
    return set(), None


def _in_a_row(spans: Iterable[tuple[date, date]]) -> list[tuple[date, date]]:
    """Days and periods that touch become one period."""
    found: list[tuple[date, date]] = []
    for first, last in sorted(spans):
        if found and (first - found[-1][1]).days <= 1:
            found[-1] = (found[-1][0], max(found[-1][1], last))
        else:
            found.append((first, last))
    return found


def merged(entries: Iterable[CalendarEntry], today: date) -> list[Event]:
    """Calendar entries as things to think about, the next day first. What is over is left out.

    The same title on days in a row is one period. The same title at least three times in the same distance is one
    series, on one weekday or on several; its day is the next one. So are periods of the same length. Everything else
    stays single, also two days on which the Kita is closed. Entries of the last half year belong into `entries`: they
    show that the last dates of a course are still the course, so a rejected one stays rejected.
    """
    groups: dict[str, list[CalendarEntry]] = {}
    for entry in entries:
        groups.setdefault(_key(entry.title) or entry.title, []).append(entry)
    events: list[Event] = []
    for group in groups.values():
        group.sort(key=lambda e: e.day)
        clocks: dict[date, set[time | None]] = {}
        for entry in group:
            clocks.setdefault(entry.day, set()).add(entry.at)

        def at(days: Iterable[date], clocks: Mapping[date, set[time | None]] = clocks) -> time | None:
            found = set[time | None]().union(*(clocks.get(day, set()) for day in days))
            return found.pop() if len(found) == 1 else None

        title = group[0].title
        spans = {(e.day, max(e.day, e.last_day or e.day)) for e in group}
        # an extra date beside a weekly one is no period yet, three days in a row are
        long = [(a, b) for a, b in _in_a_row(spans) if (b - a).days > 1]
        single = sorted(a for a, b in spans if a == b and not any(x <= a <= y for x, y in long))
        rows = [row for n in range(7) if (row := _grid([d for d in single if d.weekday() == n]))[0]]
        if not rows:
            alone = [a for a, b in _in_a_row(spans) if a == b]
            rows = [row for row in [_grid(alone)] if row[0]]
        series = set().union(*(days for days, _ in rows))
        if ahead := [d for d in series if d >= today]:
            every = rows[0][1] if len(rows) == 1 else None
            events.append(Event(min(ahead), None, title, len(ahead), every, series=True, at=at(ahead)))
        rest = _in_a_row(span for span in spans if span[0] not in series or span[0] != span[1])
        for length in sorted({b - a for a, b in rest if a != b}):
            starts = [a for a, b in rest if b - a == length]
            rows = [row for n in range(7) if (row := _grid([d for d in starts if d.weekday() == n]))[0]]
            rows = rows or [row for row in [_grid(starts)] if row[0]]
            if ahead := [d for days, _ in rows for d in days if d >= today]:
                every = rows[0][1] if len(rows) == 1 else None
                events.append(
                    Event(min(ahead), min(ahead) + length, title, len(ahead), every, series=True, at=at(ahead))
                )
                rest = [(a, b) for a, b in rest if a not in ahead]
        events += [Event(a, None if a == b else b, title, at=at([a])) for a, b in rest if b >= today]
    return sorted(events, key=lambda e: e.day)


def shared_calendar(conn: sqlite3.Connection, today: date, *, as_said: bool = True) -> tuple[CalendarEntry, ...]:
    """The appointments a run may be told of. Only what both parents know of: what one of them has alone never goes to
    Claude. Nor does an appointment without a title: it can be a private one whose mark Google has not sent.

    `as_said`: what a parent has said of one counts already, called off it is not there, and moved it stands on its new
    day. Nobody learns who has said it, and what was said of a parent's own calendar is not known here.

    Every run begins here, so here the marks of what moss has entered reach the one place that is asked for them.
    """
    local.here().hold(store.titles_that_stay(conn))
    said = {(one.title, one.old_on): one for one in keep.said_dates(conn, memory.SHARED)} if as_said else {}
    found = []
    rows = store.shared_appointments(conn, (today - HALF_YEAR).isoformat(), (today + AHEAD).isoformat())
    for first, last, at, title in rows:
        day, end = date.fromisoformat(first), None if last is None else date.fromisoformat(last)
        begins = keep._time(at)
        if title == NO_TITLE:
            continue
        if (change := said.get((title, day))) is not None:
            if change.new_on is None:
                continue
            end = None if end is None else change.new_on + (end - day)
            day, begins = change.new_on, change.new_at
        found.append(CalendarEntry(day, end, title, begins))
    return tuple(found)


# ---- what a run needs and what it returns ----------------------------------------------------------------------------

Cause = Literal[
    "off",  # there is no door, or Claude is switched off until the next start
    "budget",  # the limit of the day or of the month
    "net",
    "timeout",
    "answer",  # there is one, and nothing of it may be used
    "filter",  # the filter or the last check let nothing out
    "memory",  # the names cannot be read, so nothing may leave until the memory is repaired; trying again is no use
    "health",  # what a parent wrote is about health: nothing was sent
    "stays",  # the small model has said that it stays here, not why: nothing was sent
    "private",  # for a private plan moss writes nothing
    "unknown",  # no such plan for this person
    "over",  # the plan is done, rejected or expired, or changed while Claude was thinking
    "nothing",  # nothing is added to a plan that runs already
    "whom",  # a present, and nobody it may be shown to
    "store",
]
# For `chat_plans`: a scan forbids this word there, because it is also the name of `confirm.answer`.
UNUSABLE: Final[Cause] = "answer"
_NET: Final = ("net", "http")
_BUDGET: Final = ("budget", "limit")

NOBODY: Final = 0  # the filter wants a number as creator; no member has this one


@dataclass(frozen=True, repr=False)
class Order:
    """What a parent wants thought through. `origin` "text": a letter of the Kita that the parent passed on."""

    text: str
    origin: Literal["person", "text"]
    day: date | None  # the day of the plan, if the parent names it
    private: bool


Reason = Literal[
    # Claude did not answer, or not with something that may be stored, or the title stays here; it comes again next week
    "unjudged",
    "no_room",
    "health",
    "whom",  # a present or a birthday of a parent, and moss does not know who prepares it
    "running",  # a running plan has its day and a word of it: probably the same, and only the parents know
]


@dataclass(frozen=True, repr=False)
class Leftover:
    """Something of the calendar, or an idea, that got no plan.

    `only_for` has the members who may read the title: None is both, and with an empty one nobody may, it only counts.
    `why`: the reason of an idea, one sentence that stands beside its title.
    """

    title: str
    day: date
    reason: Reason
    only_for: tuple[int, ...] | None
    why: str | None = None


type Source = Entry | keep.Absence | keep.Closure


@dataclass(frozen=True, repr=False)
class Connection:
    """What belongs together in this week, for both parents. It is shown as it is and nobody can say yes to it.

    `numbers` are the texts of the request it is about, `sources` the entries they come from: once one of these has
    changed, it is out of date (`is_current`).
    """

    text: str
    question: str | None = None
    numbers: tuple[int, ...] = ()
    sources: tuple[Source, ...] = ()


@dataclass(frozen=True, repr=False)
class Result:
    """What became of a run. With a `cause` nothing was stored.

    `number` is a plan both parents may see. `private` has the numbers only one parent may know of, as (member, number).
    If `is_secret`, everything else here is only for the one who asked, or in the week for the one `private` names: the
    other parent must not even learn that something is private. That holds for `why_now`, `missing`, `dropped_gifts` and
    `why_private` (why the whole plan is) too. If `private` names somebody else than the one who asked, that one must
    not learn it either. Steps and questions stand in the stored plan.

    `settled` old questions were answered. `moved` has steps that run already and that Claude names with another day, as
    (old step, new day): nothing is stored for them, the parents can be asked whether to move them. Both also stand
    beside the cause "nothing".

    `kept` has the deadlines that Claude wanted to replace by something else. They stay in the plan, and
    the parents should hear of it.

    `is_kept_alone`: the answers stand beside a plan of both, but only the one who wrote them reads them there.
    """

    cause: Cause | None = None
    number: int | None = None
    private: tuple[tuple[int, int], ...] = ()
    why_now: str = ""
    dropped_steps: int = 0
    dropped_questions: int = 0
    dropped_gifts: int = 0
    missing: tuple[date, ...] = ()
    why_private: Why | None = None
    leftover: Leftover | None = None  # only of `think_pick`: what the briefing names instead of a plan
    is_secret: bool = False  # something in this run is private, also if it was stored before or fell away
    settled: int = 0
    moved: tuple[tuple[Step, date], ...] = ()
    kept: tuple[Step, ...] = ()
    is_kept_alone: bool = False


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, scheduler.TZ).date()


def _member_of(conn: sqlite3.Connection, person: Name) -> int | None:
    """Which active parent is this person? None unless a parent has confirmed it, and for one of two equal names."""
    names = memory._names(conn)
    if sum(family.translated(name) == person for name in names.values()) != 1:
        return None
    for member, active in auth.parents(conn).items():
        name = names.get(person_of(conn, member) or 0)
        if active and name is not None and family.translated(name) == person:
            return member
    return None


def _givers(conn: sqlite3.Connection, receivers: Receivers, names: Sequence[Name]) -> tuple[int, ...]:
    """The members who give a present to these parents: whoever moss knows for certain not to get one.

    So both parents have to be linked, not only the giver. Two entries can be one person (a change that waits for a yes,
    a second entry): beside a receiver nobody is linked to, "the other parent" may be the receiver under an old name.
    """
    members = {p: _member_of(conn, p) for p in Reader(names).parents}
    if not receivers or not members.keys() >= set(receivers) or None in members.values():
        return ()
    return tuple(member for p, member in members.items() if p not in receivers and member is not None)


# ---- the texts of a request ------------------------------------------------------------------------------------------

_MONTHS: Final = tuple("Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split())
_WHO: Final = {"child": "Kind", "parent": "Elternteil", "relative": "verwandt", "other": "bekannt"}


def shoes_text(name: str, size: int | None, length: int | None, width: int | None, measured: date) -> str:
    parts = [f"Größe {size}" if size else ""]
    feet = [f"{length} lang" if length else "", f"{width} breit" if width else ""]
    parts.append("Füße " + " und ".join(f for f in feet if f) if any(feet) else "")
    known = ", ".join(p for p in parts if p)
    return f"Schuhe von {name}: {known}, gemessen im {_MONTHS[measured.month - 1]} {measured.year}"


def _distance(day: date, last: date | None, today: date) -> str:
    """Roughly how far a day is that the filter hides. Nothing for one that is over.

    Never exactly: beside the day of today the number would tell the day. The steps come back counted from it
    (`_FROM_TARGET`), so moss still puts them on their exact days.
    """
    first, end = (day - today).days, ((last or day) - today).days
    if end < 0:
        return ""
    if first < 0:
        return "läuft gerade"
    weeks = round(first / 7)
    if first < 7:
        about = "in dieser Woche"
    elif first < 90:
        about = "in etwa einer Woche" if weeks == 1 else f"in etwa {weeks} Wochen"
    else:
        about = f"in etwa {round(first / 30.4)} Monaten"
    return about if first == end else f"{about}, {end - first + 1} Tage lang"


def _born_between(person: Name, first: date, last: date) -> bool:
    born = person.geburtsdatum
    days = (first + timedelta(days=n) for n in range(min((last - first).days, 1461) + 1))  # four years
    return born is not None and any((d.day, d.month) == (born.day, born.month) for d in days)


def _is_named(text: str, person: Name) -> bool:
    """Any word of the name is enough, and for a parent "Mama" too: here a doubt only costs a distance."""
    words = {_fold(w).removesuffix("s") for w in _tokens(text)}
    called = {_fold(w).removesuffix("s") for form in _called(person) for w in form if len(w) > 2}
    folded = " ".join(map(_fold, _tokens(text)))
    return bool(words & called) or (
        person.rolle.casefold() == "elternteil" and re.search(rf"\b(?:{_PARENT_WORDS})\b", folded) is not None
    )


@dataclass(frozen=True, repr=False)
class _Written:
    """A text for a request, and the words in it that Claude wrote itself."""

    text: str
    own: tuple[str, ...] = ()
    hidden: tuple[privacy.Hidden, ...] = ()  # what was hidden when the plan it belongs to was made
    said: str = ""  # what a parent has written of it, for the small model on the device; empty if nobody has
    plan: int | None = None  # of which plan that is a title or a step


class _Sheet:
    """The pieces of one request, in their order, and what a text stands for: Claude answers with its number.

    What a family knows is added in groups, one for each entry. The filter looks at each group first, and one it does
    not let out as a whole is left away: in "durchdenken" a single blocked piece would stop everything.
    """

    def __init__(
        self, conn: sqlite3.Connection, run: str, asked_by: int | None, today: date, answered: Iterable[Entry] = ()
    ) -> None:
        """`asked_by` only for a private plan: then private entries of this person may go along. `answered`: what
        `_answered_for` has found, only for the run of the order it was asked for."""
        self.conn, self.run, self.asked_by, self.today = conn, run, asked_by, today
        self.viewer: Viewer = memory.SHARED if asked_by is None else asked_by
        # in a shared run the texts of both parents go along, so a word that only one of them has cleared stays hidden
        cleared = [memory.label(word.content) for word in answered if word.status == "active"]
        self.names, self.plain_words = family.for_filter(conn, self.viewer, cleared)
        self.hidden = family.hidden_names(conn)
        marks = memory.own_texts(conn, self.viewer)
        free = family.nameless(sorted({word for words in marks.values() for word in words}), self.names)
        self.once_hidden = memory.hidden_values(conn, self.viewer)
        # the days that are hidden somewhere in this request, so that no other text of it tells them, each with the
        # texts that call it a birthday; a day once hidden in a plan has none
        self.hidden_days: dict[privacy.Hidden, list[str]] = {
            note: [] for some in self.once_hidden.values() for note in some if note[0] == "DATUM"
        }
        self.own = {at: tuple(word for word in words if word in free) for at, words in marks.items()}
        self.said: list[_Written] = []  # what of the subject a parent has written
        self.pieces: list[Piece] = []
        self.meaning: dict[int, Any] = {}  # position of a piece -> what it stands for
        self.sources: dict[int, Source] = {}  # position of a piece -> what it comes from
        self.typed: set[int] = set()  # positions of what the parents wrote for this run, or into the shared calendar

    @functools.cached_property
    def reader(self) -> Reader:
        return Reader(self.names)

    def hide(self, text: str, *days: date | None) -> None:
        """From now on these days, which belong to this text, are told nowhere in the request."""
        self._hide(text, [("DATUM", f"{day.day}.{day.month}.") for day in days if day is not None])

    def _hide(self, text: str, notes: Iterable[privacy.Hidden]) -> None:
        for note in notes:
            if note not in self.hidden_days:
                self.hidden_days[note] = [text]
            elif self.hidden_days[note]:  # else it may be anybody's already
                self.hidden_days[note].append(text)

    def _filtered(self, pieces: Sequence[Piece], birthday: tuple[int, int] | None = None) -> Filtered | NotSent:
        return privacy.outgoing(
            self.run,
            [replace(one, hidden=tuple(dict.fromkeys((*one.hidden, *self.hidden_days)))) for one in pieces],
            names=self.names,
            plain_words=self.plain_words,
            asked_by=self.asked_by,
            today=self.today,
            birthday=birthday,
        )

    def written(self, number: int, text: str, shown: str) -> _Written:
        """`shown`, which has this text of plan `number` in it, with the words Claude wrote itself in the text, and with
        what stays hidden in all that belongs to the plan."""
        said = "" if (number, text) in self.own else text
        return _Written(shown, self.own.get((number, text), ()), self.once_hidden.get(number, ()), said, number)

    def beside(self, numbers: Iterable[int], text: str) -> _Written:
        """A text of a parent that belongs to these plans: an answer, a note, an order about one of them."""
        return _Written(text, (), tuple(dict.fromkeys(h for n in numbers for h in self.once_hidden.get(n, ()))), text)

    def add(self, *texts: str | _Written, means: Any = None, typed: bool = False) -> None:
        """Texts of the subject itself. If the filter blocks one, nothing leaves. A plain text has nothing in it that a
        parent has written, but for a day."""
        for one in (_Written(t) if isinstance(t, str) else t for t in texts):
            if one.said:
                self.said.append(one)
            if means is not None:
                self.meaning[len(self.pieces)] = means
            if typed:
                self.typed.add(len(self.pieces))
            self.pieces.append(
                Piece(text=one.text, private=False, health=False, creator=NOBODY, own=one.own, hidden=one.hidden)
            )

    def add_known(
        self,
        *texts: str | _Written,
        entry: Entry | None = None,
        source: Source | None = None,
        means: Any = None,
        typed: bool = False,
    ) -> bool:
        """What belongs to one entry, or to an appointment, as a whole or not at all. `means` is for the first text,
        `source` is what it comes from if that is no entry. What the small model has not seen yet is left away too: it
        sees it when nobody waits. A plain text is as in `add`."""
        private, health = (entry.private, entry.health) if entry else (False, False)
        creator = entry.created_by if entry and entry.created_by is not None else NOBODY
        parts = [_Written(t) if isinstance(t, str) else t for t in texts]
        group = [
            Piece(text=p.text, private=private, health=health, creator=creator, own=p.own, hidden=p.hidden)
            for p in parts
        ]
        sent = self._filtered(group)
        if isinstance(sent, NotSent) or len(sent.kept) < len(group) or _is_health(self.names, *(p.text for p in parts)):
            return False
        if not local.here().may_go(*(p.said for p in parts if p.said)):
            self._keep_verdicts(parts, None if entry is None else entry.id)
            return False
        if means is not None:
            self.meaning[len(self.pieces)] = means
        if typed:
            self.typed.add(len(self.pieces))
        if entry is not None:
            source = entry
        if source is not None:
            self.sources |= dict.fromkeys(range(len(self.pieces), len(self.pieces) + len(group)), source)
        self.pieces += group
        return True

    def _keep_verdicts(self, parts: Iterable[_Written], number: int | None = None) -> None:
        """What the small model keeps here marks its entry for good, as the word lists do when it is
        stored: after a restart nobody asks again. `number`: the entry of a text that belongs to no plan."""
        found = {number if one.plan is None else one.plan for one in parts if local.here().said_yes(one.said)}
        for one in found - {None}:
            memory.mark_stays(self.conn, self.viewer, one)

    def is_held(self) -> bool:
        """Does the small model say that the subject has to stay here? Asked on the spot, if need be."""
        if not local.here().any_stays(one.said for one in self.said):
            return False
        self._keep_verdicts(self.said)
        return True

    def tells(self, kind: Extra) -> bool:
        """May this run be told this? The lists stand at the top of this file."""
        return kind in _EXTRAS[self.run]

    def dated(
        self,
        label: str,
        title: str,
        day: date,
        last: date | None = None,
        *,
        beside: str = "",
        at: time | None = None,
    ) -> str:
        """Title and day in one text, but a day that the filter would hide is only told roughly: Christmas may be a
        birthday too. The day of anything called a birthday always is.

        `beside` is what stands in the next text and may name the one whose birthday it is.
        """
        return self.placed(f"{label}: {title}", f"{title} {beside}", day, last, at=at)

    def hide_days_of(self, text: str) -> None:
        """The days this text shows to be a birthday: "Karla wird am 3.6. sieben"."""
        sent = self._filtered([Piece(text=text, private=False, health=False, creator=NOBODY)])
        notes = () if isinstance(sent, NotSent) else privacy.hidden_in(sent, (text,), ())
        self._hide(text, (note for note in notes if note[0] == "DATUM"))

    def with_hidden_day(
        self,
        label: str,
        title: str,
        day: date,
        last: date | None = None,
        at: time | None = None,
    ) -> str:
        """For a text the family reads: a day the filter hides leaves as a placeholder, and the reply has it again.

        Then without its weekday: that would tell something of the birthday.
        """
        head = f"{label}: {title}{self._starts(at)}"
        short = f"{day:%d.%m.%Y}" + ("" if last is None or last == day else f" bis {last:%d.%m.%Y}")
        full = f"{head}, {day_text(day, last)}"
        sent = self._filtered([Piece(text=full, private=False, health=False, creator=NOBODY)])
        seen = isinstance(sent, Filtered) and sent.texts[0].endswith(day_text(day, last))
        return full if seen else f"{head}, {short}"

    def with_kept_day(self, label: str, title: str, day: date) -> str | None:
        """Title and a day that must not be told, if the filter surely puts a placeholder there: so Claude knows that
        the family knows the day, as in an order that names it, and counts back from it."""
        head = f"{label}: {title}, "
        sent = self._filtered([Piece(text=f"{head}{day:%d.%m.%Y}", private=False, health=False, creator=NOBODY)])
        if isinstance(sent, NotSent) or re.search(r", DATUM_\d+\Z", sent.texts[0]) is None:
            return None
        return f"{head}{day:%d.%m.%Y}"

    def event(self, label: str, event: Event, *, beside: str = "") -> str:
        head, title = f"{label}: {event.title}", f"{event.title} {beside}"
        if event.count == 1:
            return self.placed(head, title, event.day, event.last_day, at=event.at)
        return self.placed(
            f"{head}, {_series_text(event)}", title, event.day, before=("der nächste am ", "der nächste "), at=event.at
        )

    def shows(self, text: str, day: str) -> bool:
        """Does the filter let the day at the end of this text out?"""
        sent = self._filtered([Piece(text=text, private=False, health=False, creator=NOBODY)])
        return isinstance(sent, NotSent) or sent.texts[0].endswith(day)

    def _starts(self, at: time | None) -> str:
        return f", {at:%H:%M} Uhr" if at is not None and self.tells("times") else ""

    def placed(
        self,
        head: str,
        named: str,
        first: date,
        last: date | None = None,
        *,
        before: tuple[str, str] = ("", ""),
        at: time | None = None,
    ) -> str:
        """`head` and when it is, with the day always at the end. The one place that decides how a day is told.

        `named` is what may name the one whose day it is, `before` stands in front of the day and in front
        of the rough distance. A hidden day takes its weekday along, and a time of day never stands alone: something
        else on that day may begin then too.
        """
        day, clock = day_text(first, last), self._starts(at)
        is_one = is_birthday(head) or is_birthday(named)
        shown = f"{head}{clock}, {before[0]}{day}"
        if not is_one and self.shows(shown, day):
            return shown
        distance = "" if self._is_of_family(named, first, last) else _distance(first, last, self.today)
        if is_one and not (distance and self.tells("distances")):
            return f"{head}, {NO_DAY}" if is_birthday(head) else head
        return f"{head}{clock}, {before[1]}{distance}" if distance else head

    def _is_of_family(self, text: str, first: date, last: date | None) -> bool:
        """May a hidden day be the birthday of somebody on the list? Then nothing is told about when it is: with today's
        date and the age it would tell the birthday. In doubt it is: if a birthday names one of them, or names nobody
        and one of them was born around that day. The same for whom another text of the request names on that day."""
        family = [n for n in self.names if n.art in ("person", "tier")]
        around = timedelta(days=14)
        near = [n for n in family if _born_between(n, first - around, (last or first) + around)]
        is_one = is_birthday(text)
        said = [
            texts for d in (first, last or first) for n, texts in self.hidden_days.items() if privacy.hides_day([n], d)
        ]
        named = [n for n in family if any(not texts or any(_is_named(one, n) for one in texts) for texts in said)]
        if any(_is_named(text, n) for n in (family if is_one else [*near, *named])):
            return True
        return is_one and near != [] and all(is_known(word, False) for word in _tokens(text) if word.isalpha())

    def send(
        self, door: claude.Door | None, birthday: tuple[int, int] | None = None, announce: Announce = None
    ) -> tuple[Filtered, Back] | Cause:
        """The one call of a run."""
        if door is None:
            return "off"
        sent = self._filtered(self.pieces, birthday)
        if isinstance(sent, NotSent):
            return "health" if sent.reason == "health" else "filter"
        if announce is not None:
            announce()  # before the small model is asked: that can take a while too
        if self.is_held():
            return "stays"
        answer = _ask_claude(door, self.run, sent, self.today)
        if isinstance(answer, claude.Failed):
            return _cause(answer.reason)
        try:
            back = bring_back(sent, claude._strict_loads(answer.text), self.today)
        except claude._Abort:
            back = None
        return "answer" if back is None else (sent, back)

    def means(self, sent: Filtered, number: int | None) -> Any:
        """What the text with this number stands for; None for a number that is no text or a text without a meaning."""
        if number is None or not 1 <= number <= len(sent.kept):
            return None
        return self.meaning.get(sent.kept[number - 1])

    def source(self, sent: Filtered, number: int) -> Source | None:
        """The entry, absence or closure the text with this number comes from."""
        return self.sources.get(sent.kept[number - 1])

    def new_words(self, sent: Filtered) -> tuple[str, ...]:
        """The unknown words of what the parent wrote. Those of the family's knowledge are nobody's question."""
        return tuple(dict.fromkeys(word for position, word in sent.unknown_words if position in self.typed))


def _exact_first[T](rows: Iterable[tuple[bool, T]]) -> list[T]:
    """What has an exact day, in its order, and behind it all the rest: between two days the place would tell a hidden
    one. The numbers of the texts go by their place, so nothing else changes."""
    return [row for _, row in sorted(rows, key=lambda one: not one[0])]


def _has_day(text: str, event: Event) -> bool:
    """Does the text of this event tell its exact day?"""
    return text.endswith(day_text(event.day, event.last_day if event.count == 1 else None))


def _open_sheet(
    conn: sqlite3.Connection,
    run: str,
    asked_by: int | None,
    calendar: Iterable[CalendarEntry],
    now: int,
    answered: Iterable[Entry] = (),
) -> _Sheet:
    """The empty request of any run. It knows already which days no text of it may tell: those once hidden in a plan,
    and those of everything called a birthday, in the calendar, among the plans or among their steps."""
    sheet = _Sheet(conn, run, asked_by, _today(now), answered)
    for text, first, last in birthday_days(conn, sheet.viewer, calendar, now):
        sheet.hide(text, first, last)
    return sheet


def birthday_days(
    conn: sqlite3.Connection, viewer: Viewer, calendar: Iterable[CalendarEntry], now: int
) -> list[tuple[str, date, date | None]]:
    """Everything called a birthday, in the calendar, among the plans, their steps or what comes again, with its first
    and last day. No text of a request may tell one of these days, whatever else is on it."""
    known: list[tuple[str, date, date | None]] = [(one.title, one.day, one.last_day) for one in calendar]
    for entry, plan in _plans(conn, viewer, now):
        known.append((plan.title, plan.day, plan.last_day))
        steps = entry.content.steps if isinstance(entry.content, Plan) else ()
        known += [(step.text, step.due_on, None) for step in steps if not is_errand(step.text)]
    first = _today(now)
    for entry in _entries(conn, viewer, "rhythm", "active"):
        rhythm = entry.content
        if isinstance(rhythm, Rhythm) and is_birthday(rhythm.text) and not is_errand(rhythm.text):
            terms = agenda._terms(rhythm, first.toordinal(), (first + CALENDAR_AHEAD).toordinal())
            known += [(rhythm.text, date.fromordinal(term), None) for term in terms]
    return [one for one in known if is_birthday(one[0])]


def is_errand(text: str) -> bool:
    """Something to do for a birthday, on another day than the birthday."""
    return _ERRAND.search(_folded(text)) is not None


def _ask_claude(door: claude.Door, run: str, filtered: Filtered, today: date) -> claude.Answer | claude.Failed:
    """The one place where a thinking run leaves the house. Tests and the measuring script put stored answers here."""
    return claude.ask(door, run, filtered, today)


def _cause(reason: str) -> Cause:
    if reason in claude.OFF:
        return "off"
    if reason in _BUDGET:
        return "budget"
    if reason in _NET:
        return "net"
    if reason == "timeout":
        return "timeout"
    return "filter" if reason in ("blocked", "date") else "answer"


# ---- reading the memory ----------------------------------------------------------------------------------------------


class _DamagedError(ValueError):
    """A row that cannot be read. It never has the value."""


def _entry(conn: sqlite3.Connection, viewer: Viewer, number: int) -> Entry | None:
    try:
        return memory.entry(conn, viewer, number)
    except ValueError, TypeError:
        raise _DamagedError from None


def _entries(conn: sqlite3.Connection, viewer: Viewer, kind: memory.Kind, status: memory.Status) -> tuple[Entry, ...]:
    try:
        return memory.entries(conn, viewer, kind, status)
    except ValueError, TypeError:
        raise _DamagedError from None


def _if_damaged[**P, R](otherwise: Callable[P, R]) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """A run that meets a damaged row stops and returns `otherwise`, called with its own arguments."""

    def around(run: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(run)
        def safe(*args: P.args, **more: P.kwargs) -> R:
            try:
                return run(*args, **more)
            except _DamagedError:
                return otherwise(*args, **more)

        return safe

    return around


# ---- what the family knows -------------------------------------------------------------------------------------------


def _year_before(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return date(day.year - 1, 2, 28)


def _plans(conn: sqlite3.Connection, viewer: Viewer, now: int) -> list[tuple[Entry, Known]]:
    """Every plan this viewer may see, in any state."""
    standings: tuple[tuple[memory.Status, Standing], ...] = (
        ("active", "planned"),
        ("proposed", "proposed"),
        ("done", "done"),
        ("rejected", "rejected"),
    )
    found = []
    for status, standing in standings:
        for entry in _entries(conn, viewer, "plan", status):
            plan = entry.content
            if isinstance(plan, Plan):
                stands: Standing = "expired" if status == "proposed" and not memory.is_open(entry, now) else standing
                found.append((entry, Known(plan.title, plan.occasion, plan.target_on, plan.end_on, stands)))
    return found


_LABELS: Final[Mapping[Standing, str]] = {
    "planned": PLANNED,
    "proposed": PROPOSED,
    "done": DONE,
    "rejected": REJECTED,
    "expired": REJECTED,
}


def _is_recent(entry: Entry, known: Known, today: date) -> bool:
    """A finished plan counts for a year after its end, a rejected or expired one for a year after its day."""
    if known.standing in ("planned", "proposed"):
        return True
    end = known.day if entry.finished_at is None else _today(entry.finished_at)
    return end >= _year_before(today)


def _add_family(
    sheet: _Sheet,
    conn: sqlite3.Connection,
    calendar: Collection[CalendarEntry],
    now: int,
    *,
    without: Collection[int] = (),
    without_note: int | None = None,
    itself: Callable[[Event], bool] = lambda event: False,
    with_events: bool = True,
    days: tuple[date, date] | None = None,
) -> None:
    """What the long runs know: people, animals, shoes, circumstances, plans in every state and the next eight weeks,
    and of the rest what `_EXTRAS` lists for the run.

    `without` are the plans the run is about, `without_note` a plan whose note stands with the subject already, `itself`
    says of an appointment that it is the subject. `days`: only what comes again, is needed or is closed on these; for a
    subject whose day is hidden the caller gives none, because these days would tell it.
    """
    try:
        rules, sources = memory.rules(conn, sheet.viewer), last_time.rule_plans(conn, now)
        waits = keep.waits(conn, sheet.viewer) if sheet.tells("waits") else {}
        owners = _owners(conn, sheet.names) if sheet.tells("owners") else None
    except ValueError, TypeError:
        raise _DamagedError from None
    for entry in _entries(conn, sheet.viewer, "fact", "active"):
        fact = entry.content
        if not isinstance(fact, Fact):
            continue
        if fact.kind == "circumstance":
            label = RULE if entry.id in rules else CIRCUMSTANCE
            sheet.add_known(label + ":", sheet.beside(sources.get(entry.id, ()), fact.name), entry=entry)
        elif fact.kind in ("person", "animal"):
            sheet.add_known(
                f"{fact.name}: {_WHO[fact.role or 'other'] if fact.kind == 'person' else 'Tier'}", entry=entry
            )
            sizes = (fact.shoe_size, fact.foot_length_mm, fact.foot_width_mm)
            if fact.measured_on is not None and any(sizes):
                sheet.add_known(shoes_text(fact.name, *sizes, fact.measured_on), entry=entry)
    plans = _plans(conn, sheet.viewer, now)
    for entry, known in plans:
        plan = entry.content
        if entry.id in without or not isinstance(plan, Plan) or not _is_recent(entry, known, sheet.today):
            continue
        title = sheet.dated(
            _LABELS[known.standing],
            known.title,
            known.day,
            known.last_day,
            at=_begin(calendar, known.day, known.title, known.occasion),
        )
        day = day_text(known.day, known.last_day)
        is_told, is_open = title.endswith(day), known.standing in ("planned", "proposed")
        if is_told and is_open and sheet.tells("over") and (known.last_day or known.day) < sheet.today:
            title = f"{title.removesuffix(day)}schon vorbei, {day}"
        texts: list[str | _Written] = [sheet.written(entry.id, known.title, title)]
        if is_open:
            is_running = known.standing == "planned"  # nobody has taken a step of a proposal yet
            texts += _steps(sheet, entry.id, plan, is_told=is_told, waits=waits, owners=owners if is_running else None)
        if plan.note and entry.id != without_note:
            texts += [LAST_YEAR + ":", sheet.beside([entry.id], plan.note)]
        sheet.add_known(*texts, entry=entry, means=known)
    here = dict(enumerate(known for _, known in plans))
    others = _coming(calendar, sheet.names, sheet.today) if with_events else []
    told = [(sheet.event(OTHER_EVENT, e), e) for e in others if not itself(e) and not is_repeat(e, here)]
    for text, event in _exact_first((_has_day(*one), one) for one in told):
        sheet.add_known(_Written(text, said=event.title))
    if days is not None:
        try:
            _add_household(sheet, conn, *days)
        except ValueError, TypeError:
            raise _DamagedError from None


def typed_texts(conn: sqlite3.Connection, viewer: Viewer, now: int) -> Iterator[str]:
    """What a parent or a calendar has written of all that `_add_family` can tell in a run of this viewer, for the small
    model on the device. What is missing here is seen after the first run that has left it out."""
    today = _today(now)
    yield from (one.title for one in merged(shared_calendar(conn, today), today))
    for entry in _entries(conn, viewer, "fact", "active"):
        if isinstance(entry.content, Fact) and entry.content.kind == "circumstance" and not entry.health:
            yield entry.content.name
    for entry in _entries(conn, viewer, "rhythm", "active"):
        if isinstance(entry.content, Rhythm) and not entry.health:
            yield entry.content.text
    yield from (one.name for one in keep.closures(conn, viewer, today))
    said = keep.answers(conn, viewer)
    for entry, known in _plans(conn, viewer, now):
        plan = entry.content
        if isinstance(plan, Plan) and not entry.health and _is_recent(entry, known, today):
            yield from (plan.title, *(step.text for step in plan.steps), *([plan.note] if plan.note else []))
            yield from (one.text for one in said.get(entry.id, ()))


def _begin(calendar: Iterable[CalendarEntry], day: date, *texts: str) -> time | None:
    """When something begins that stands in the calendar on this day under a title that one of the texts has."""
    said = [_key_text(text) for text in texts]
    found = {one.at for one in calendar if one.day == day and any(_key(one.title) in text for text in said)}
    return found.pop() if len(found) == 1 else None


def _owners(conn: sqlite3.Connection, names: Sequence[Name]) -> dict[int, str]:
    """How each active parent is called in the list of the filter, so that only the placeholder leaves. Empty if moss
    does not know."""
    called = memory._names(conn)
    found = {}
    for member, is_active in auth.parents(conn).items():
        if is_active:
            person = called.get(person_of(conn, member) or 0)
            found[member] = person.name if person is not None and family.translated(person) in names else ""
    return found


def _who(step: Step, owners: Mapping[int, str]) -> str:
    if step.owner == "both":
        return ", übernommen von beiden Eltern"
    name = owners.get(step.member_id or 0) if step.owner == "member" else None
    if name is None:  # also if it was somebody who is no longer there
        return ", noch von niemandem übernommen"
    return f", übernommen von {name}" if name else ", schon übernommen"


def _steps(
    sheet: _Sheet,
    number: int,
    plan: Plan,
    *,
    is_told: bool = False,
    waits: Collection[int] = (),
    owners: Mapping[int, str] | None = None,
) -> list[_Written]:
    """`is_told`: Claude knows the day of the plan. If not, no step has a day either, only that it is overdue: together
    the days of the steps would tell the day of a birthday. Who does it is not told of a present."""
    found: list[tuple[bool, _Written]] = []
    if owners is not None and "G" in sheet.reader.read(plan.title).kinds:
        owners = None
    for step in plan.steps:
        if step.status == "dropped":
            continue
        text = f"{STEP}: {step.text}, {'erledigt' if step.status == 'done' else 'offen'}"
        if step.status == "open":
            text += ", wartet" if step.id in waits else ""
            if owners is not None and "G" not in sheet.reader.read(step.text).kinds:
                text += _who(step, owners)
            if sheet.tells("days"):
                text += _due(sheet, text, step.due_on, is_told)
        found.append((text.endswith(day_text(step.due_on)), sheet.written(number, step.text, text)))
    return _exact_first(found)


def _due(sheet: _Sheet, text: str, day: date, is_told: bool) -> str:
    late, on = day < sheet.today, day_text(day)
    whole = f", {'überfällig seit' if late else 'fällig am'} {on}"
    if is_told and not is_birthday(text) and sheet.shows(text + whole, on):
        return whole
    return ", überfällig" if late else ""


def _add_household(sheet: _Sheet, conn: sqlite3.Connection, first: date, last: date) -> None:
    """What comes again, what is closed, and who is away, from the first to the last of these days.

    A time that begins or ends on a hidden day is left away: without its days it is of no use, and would tell that
    something is on one of them.
    """

    def add(text: str, one: keep.Absence | keep.Closure) -> None:
        if text.endswith(day_text(one.first_on, one.last_on)):
            said = one.name if isinstance(one, keep.Closure) else ""
            sheet.add_known(_Written(text, said=said), source=one)

    today, done = sheet.today, keep.done_on(conn, sheet.viewer)
    for entry in _entries(conn, sheet.viewer, "rhythm", "active") if sheet.tells("routines") else ():
        if isinstance(rhythm := entry.content, Rhythm):
            begin = max(first, done.get(entry.id, date.min) + timedelta(days=1))
            terms = agenda._terms(rhythm, begin.toordinal(), last.toordinal())
            if terms:
                head = f"{ROUTINE}: {rhythm.text}, {_how_often(rhythm)}"
                text = sheet.placed(head, rhythm.text, date.fromordinal(terms[0]), before=("wieder am ", "wieder "))
                sheet.add_known(_Written(text, said=rhythm.text), entry=entry)
    owners = _owners(conn, sheet.names)
    for away in keep.absences(conn, sheet.viewer, first, last) if sheet.tells("absences") else ():
        if name := owners.get(away.member_id):
            text = sheet.placed(f"{AWAY}: {name}", name, away.first_on, away.last_on)
            add(text, away)
    for one in keep.closures(conn, sheet.viewer, first) if sheet.tells("closures") else ():
        if one.first_on <= last:
            length = (one.last_on - one.first_on).days + 1
            work = {d for n in range(length) if (d := one.first_on + timedelta(days=n)).weekday() < 5 and d >= today}
            care = "Betreuung geregelt" if work <= {cover.day for cover in one.covers} else "Betreuung offen"
            text = sheet.placed(f"{CLOSED}: {one.name}, {care}", one.name, one.first_on, one.last_on)
            add(text, one)


def _how_often(rhythm: Rhythm) -> str:
    one, many = ("jede Woche", "Wochen") if rhythm.unit == "week" else ("jeden Monat", "Monate")
    return one if rhythm.every == 1 else f"alle {rhythm.every} {many}"


def _coming(calendar: Iterable[CalendarEntry], names: Sequence[Name], today: date) -> list[Event]:
    """The calendar of the next eight weeks, without the birthdays that moss has stored."""
    return [e for e in merged(calendar, today) if e.day <= today + AHEAD and not is_stored_birthday(e, names)]


def _last_note(plans: Iterable[tuple[Entry, Known]], about: str, today: date) -> Entry | None:
    """The newest finished plan for the same occasion that has a note. `about` is a title or what a parent wrote."""
    words = f" {' '.join(w for w in _tokens(_key_text(about)) if w[0].isalnum())} "
    found = [
        entry
        for entry, known in plans
        if known.standing == "done"
        and isinstance(entry.content, Plan)
        and entry.content.note
        and not entry.health
        and _is_recent(entry, known, today)
        and f" {' '.join(w for w in _tokens(_key_text(known.occasion)) if w[0].isalnum())} " in words
    ]
    return max(found, key=lambda e: e.finished_at or 0, default=None)


def _key_text(text: str) -> str:
    return _one_line(text).casefold()


# ---- storing ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Part:
    """The steps and questions of a plan that go to the same parent."""

    steps: tuple[Step, ...]
    questions: tuple[str, ...]


def _as_plan(plan: Plan, part: _Part, title: str, origin: Literal["person", "text", "outlook"]) -> Plan:
    steps = part.steps or (Step(_OPEN_QUESTIONS, plan.end_on or plan.target_on, False, "open"),)
    return replace(plan, title=title, origin=origin, steps=steps, questions=part.questions)


def _hints_for(thought: Thought, part: _Part) -> dict[str, keep.Hint]:
    """What belongs to the questions of this part. The step only if whoever reads the question reads it too."""
    steps = {step.text for step in part.steps}
    return {
        question: hint if hint.step in steps else replace(hint, step=None)
        for question in part.questions
        if (hint := thought.hints.get(question)) is not None
    }


def _gift_title(plan: Plan, receivers: Iterable[Receivers]) -> str:
    """ "Geschenk für Jonas", or without a name if one part does not say for whom."""
    found = list(receivers)
    named = dict.fromkeys(p.name for some in found for p in some or ())
    whom = f"Geschenk für {' und '.join(named)}" if named and UNCLEAR not in found else f"Geschenke: {plan.occasion}"
    return entry_title(whom)


def _is_same(old: memory.Content, new: Plan) -> bool:
    return isinstance(old, Plan) and replace(old, steps=tuple(replace(step, id=None) for step in old.steps)) == new


def led_day(due: date, occasion: date, today: date, by: int, fixed: Iterable[date] = ()) -> date:
    """Another day for a step that has no fixed one. Earlier: not before today. Later: up to the day before the occasion
    and before the next `fixed` day of the plan, for which the step may be there. Without room it stays, and so does
    what comes behind the occasion anyway."""
    if not today <= due <= occasion:
        return due
    days = timedelta(days=3 if occasion - today <= SOON_AHEAD else 7)
    if by > 0:  # what is new is not for the same day already
        return min(due, max(due - days, today + timedelta(days=1)))
    last = min(day for day in (occasion, *fixed) if day >= due) - timedelta(days=1)
    return max(due, min(due + days, last))


# "eine Woche vorher", "drei Tage vor dem Fest": a day that a parent has given, although no calendar day stands there
_AHEAD: Final = re.compile(
    r"(?:(?P<n>\w+)\s+)?(?P<unit>tag|wochenende|woche|monat)(?:e|en|n)?\s+(?:vorher|davor|zuvor|vorab|fr(?:ü|ue)her|eher"
    r"|im voraus|vorlauf|vor(?=\s))|\b(?P<eve>vortag|vorabend|tags\s+zuvor|abends?\s+(?:vorher|davor|zuvor))",
    re.IGNORECASE,
)
_HOW_MANY: Final = {"am": 1, "ein": 1, "eine": 1, "einen": 1, "einem": 1, "einer": 1} | _NUMBER_OF
_CLAUSE: Final = re.compile(r"[,.;!?\n]|\bund\b", re.IGNORECASE)


def _given_ahead(texts: Iterable[str], steps: Sequence[Step], target: date) -> set[int] | None:
    """The places of the steps whose distance to the occasion a parent has given, with all others on the same day: "eine
    Woche vorher Kuchen und Getränke". None: there is a distance, and it is not sure which step it is for."""
    found: set[int] = set()
    for clause in (part for text in texts for part in _CLAUSE.split(text)):
        for m in _AHEAD.finditer(clause):
            number = 1 if m["eve"] else _HOW_MANY.get(m["n"].casefold()) if m["n"] else None
            if number is None and m["n"] and m["n"].isdecimal():
                number = int(m["n"][:3])
            unit = "tag" if m["eve"] else m["unit"].casefold()
            if number is None or unit in ("monat", "wochenende"):
                return None
            day, words = target - timedelta(days=number * (7 if unit == "woche" else 1)), _long_words(_fold(clause))
            there = {i: _long_words(_fold(step.text)) for i, step in enumerate(steps) if step.due_on == day}
            if not any(a.startswith(b) or b.startswith(a) for own in there.values() for a in own for b in words):
                return None
            found.update(there)
    return found


def _with_lead(
    conn: sqlite3.Connection,
    thought: Thought,
    today: date,
    said: Iterable[str] = (),
    known: Collection[int] = (),
    fixed: Collection[date] = (),
) -> Thought:
    """`said`: what a parent has written for this plan. `known`: the places of the steps that a plan has already. They
    have their day, and it moves only once. `fixed`: the deadlines of the plans that this one belongs to."""
    by, occasion = keep.lead(conn), thought.plan.target_on
    if by == 0 or (given := _given_ahead(said, thought.plan.steps, occasion)) is None:
        return thought
    fixed = {*fixed, *fixed_days(thought.plan)}
    steps = [
        step
        if step.due_fixed or step.text == _OPEN_QUESTIONS or i in known or i in given
        else replace(step, due_on=led_day(step.due_on, occasion, today, by, fixed))
        for i, step in enumerate(thought.plan.steps)
    ]
    marked = sorted(zip(steps, thought.step_gifts, thought.replaces, strict=True), key=lambda one: one[0].due_on)
    return replace(
        thought,
        plan=replace(thought.plan, steps=tuple(step for step, _, _ in marked)),
        step_gifts=tuple(gift for _, gift, _ in marked),
        replaces=tuple(number for _, _, number in marked),
    )


class _Said:
    """What a parent wrote. Whom it names is not the one who wrote it: of oneself one says "ich"."""

    def __init__(self, texts: Sequence[str], names: Sequence[Name]) -> None:
        self.reader = Reader(names)
        self.texts = [self.reader.read(text) for text in texts]
        self.parents = [who for text in self.texts for who in text.parents()]
        self.named = frozenset[Name]().union(*(who for who in self.parents if len(who) == 1))

    def names_all(self, receivers: Receivers) -> bool:
        return bool(receivers) and self.named.issuperset(receivers or ())

    def allows(self, receivers: Receivers) -> bool:
        """May the writer read this part? The receiver is named, or nobody is and the writer speaks of a present."""
        return self.names_all(receivers) or (receivers == UNCLEAR and any("G" in text.kinds for text in self.texts))

    def may_read(self, plan: Plan) -> bool:
        """Do title and occasion name only parents whom the writer has named too?"""
        head = self.reader.read(plan.title, plan.occasion)
        return all(
            self.named.issuperset(who) and bool(who or self.parents)
            for kind, who in zip(head.kinds, head.who, strict=True)
            if kind == "P"
        )


def _store_plan(
    conn: sqlite3.Connection,
    thought: Thought,
    *,
    writer: int | None,
    private_to: int | None,
    old: Entry | None,
    names: Sequence[Name],
    texts: Sequence[str],
    own: Sequence[str],
    words: Sequence[str],
    now: int,
    has: Callable[[int, Plan], bool] = lambda giver, plan: False,
    public: Collection[str] = (),
    extends: int | None = None,
) -> Result:
    """Store what Claude proposes, all of it or nothing: the shared plan, the private parts, the unknown words.

    `writer` asked for it (None: nobody did). `private_to`: the whole plan is for this parent alone. Otherwise the
    present parts of a shared plan go to the giver, the parent who does not get it. As long as moss does not know who
    that is they stay with the writer, but only if `own`, what the writer typed, says enough (`_Said`): else the writer
    may be the one who gets it. All others fall away and are counted. A whole plan stays with the writer unless Claude
    alone says that it is for a certain parent. `old` is an open proposal that this one replaces. What a giver `has`
    already is not stored again, and nothing says so.

    `public` are questions both parents have read already. `extends` is the number of the running plan that this one
    adds to.
    """
    plan = thought.plan
    parts: dict[int | None, list[int]] = {}  # to whom -> the steps, then the questions
    marks = [*thought.step_gifts, *thought.question_gifts]
    whole = thought.gift
    # one condition for everything that reaches both parents
    secret = thought.is_secret or whole is not None
    typed, read = _Said(own, names), _Said(texts, names)
    stays = writer is not None and (not whole or thought.why_private == "title" or read.names_all(whole))
    dropped = 0
    for i, mark in enumerate(marks):
        to: Iterable[int | None]
        if private_to is not None:
            to = (private_to,)
        elif whole is not None and stays:
            # on the day of the parent whom the writer has named a present is for that parent
            clear = mark is None or read.allows(mark) or (mark == UNCLEAR and read.names_all(whole))
            to = (writer,) if clear else ()
        elif whole is not None:
            to = _givers(conn, whole, names) if mark in (None, whole) else ()
        elif mark is not None:
            to = _givers(conn, mark, names) or ((writer,) if writer is not None and typed.allows(mark) else ())
        else:  # the day of an open question may be the one of the present
            text = plan.questions[i - len(plan.steps)] if i >= len(plan.steps) else ""
            is_new_day = text.startswith(NOT_PLANNED) and text not in public
            to = (writer if secret and is_new_day else None,)
        for owner in to:
            parts.setdefault(owner, []).append(i)
        dropped += not to
    if not parts:
        return Result("whom", dropped_gifts=dropped, is_secret=secret)
    if whole is not None and private_to is None and stays:  # the writer may be the one it is for
        if not read.may_read(plan) or (dropped and thought.why_private == "title"):
            plan = replace(plan, title=(neutral := f"Vorhaben am {plan.target_on:%d.%m.%Y}"), occasion=neutral)

    number: int | None = None
    private: list[tuple[int, int]] = []
    count = len(plan.steps)
    try:
        with memory._transaction(conn):
            for owner, places in parts.items():
                part = _Part(
                    tuple(plan.steps[i] for i in places if i < count),
                    tuple(plan.questions[i - count] for i in places if i >= count),
                )
                if owner is None or private_to is not None or thought.gift is not None:
                    title = plan.title
                elif gifts := [marks[i] for i in places if marks[i] is not None]:
                    title = _gift_title(plan, gifts)
                else:
                    title = plan.title
                origin = plan.origin if owner in (None, private_to, writer) else "outlook"
                content = _as_plan(plan, part, title, origin)
                if owner not in (None, private_to) and has(owner, content):
                    continue
                if old is not None and owner == private_to and _is_same(old.content, content):
                    stored: int | None = old.id
                elif old is not None and owner == private_to:
                    viewer = memory.SHARED if owner is None else owner
                    stored = memory.propose_change(conn, viewer, old.id, content, health=False, now=now)
                else:
                    by = writer if owner is None else owner
                    stored = memory.propose(
                        conn, content, created_by=by, private=owner is not None, health=False, now=now
                    )
                if stored is None:
                    raise memory.EntryError
                if (reader := writer if owner is None else owner) is not None:
                    keep.note_hints(conn, reader, stored, _hints_for(thought, part))
                if extends is not None and owner == private_to:
                    memory.set_marker(conn, f"extends-{stored}", str(extends))
                if owner is None:
                    number = stored
                else:
                    private.append((owner, stored))
            alone = secret or gift_for(texts, names) is not None
            _store_words(conn, words, writer, number, dict(private), alone, now)
    except memory.EntryError:
        return Result("store")
    is_secret = secret or private_to is not None
    if number is None and not private:
        return Result("nothing", is_secret=is_secret)
    return Result(
        None,
        number,
        tuple(private),
        thought.why_now,
        thought.dropped_steps,
        thought.dropped_questions,
        dropped,
        thought.missing,
        thought.why_private,
        is_secret=is_secret,
    )


def _mark_plans(
    conn: sqlite3.Connection, sheet: _Sheet, back: tuple[Filtered, Back], result: Result, order: str = ""
) -> None:
    """Keep beside the stored plans which words of their texts Claude wrote itself, so that they may go back to it, and
    what this request has hidden, so that it never does.

    An old mark stays only for a text that this answer does not have, and never for a word this request has blocked. If
    a name has been forgotten or changed since the call, no word may go back: nobody can say what it hid.
    `order`: what the parents wrote. What was hidden in it stays hidden, also if Claude left it out of the plan.
    """
    known = sheet.hidden <= family.hidden_names(conn)
    plans: list[tuple[Viewer, int]] = [*result.private]
    if result.number is not None:
        plans.append((memory.SHARED, result.number))
    for viewer, number in plans:
        words: dict[str, Collection[str]] = {
            text: own for (n, text), own in memory.own_texts(conn, viewer).items() if n == number
        }
        words |= back[1].own
        free = {t: privacy.without_hidden(back[0], own) for t, own in words.items()} if known else {}
        memory.mark_plan(conn, viewer, number, free, back[0], order)


def _store_words(
    conn: sqlite3.Connection,
    words: Sequence[str],
    writer: int | None,
    shared: int | None,
    private: Mapping[int, int],
    alone: bool,
    now: int,
) -> None:
    """The question "is this a name?" for each unknown word a parent wrote, with the plan as its source.

    `alone`: something in this run is private, so the other parent is not asked, the word would tell. The same if no
    shared plan came of it.
    """
    if writer is None:
        return
    alone = alone or shared is None
    source = private.get(writer, shared) if alone else shared
    for word in words:
        try:
            memory.propose(conn, Word(word, source), created_by=writer, private=alone, health=False, now=now)
        except memory.EntryError:  # one word the store refuses is no reason to lose the plan
            continue


# ---- thinking a plan through -----------------------------------------------------------------------------------------


_PLANNING: Final = "(?:planen?|feiern?|feiere|organisieren?|vorbereiten)"
_FEAST: Final = re.compile(r"geburtstag|\bwird\b")  # another one in the text may be of somebody moss does not know
# a full stop behind a number or a short word may not end it ("2. Sieger", "u. Paul"), "?" and "..." do not
_END: Final = re.compile(r" (?:!|(?<=[^\W\d_]{4} )\.)(?: (?![.!?])|$)| (?<![0-9] )\.$")


_RELATED: Final = frozenset(
    "mama mami mutti mutter papa papi vati vater bruder schwester geschwister cousin cousine sohn tochter kind enkel "
    "enkelin neffe nichte schwager schwaegerin freund freundin nachbar nachbarin zwilling".split()
)


def _birthday_field(
    texts: Sequence[str], day: date | None, names: Sequence[Name], today: date, beside: Sequence[str] = ()
) -> tuple[int, int] | None:
    """Day and month of a birthday that is planned: the day of the plan, or else the stored one.

    Only if `texts` say in one of a few forms whose birthday it is (`_whose_birthday`), and no other text of the run
    (`beside`: the answers) speaks of another feast. The word "Geburtstag" alone fits everybody. Otherwise Claude does
    not get the day and asks.
    """
    owners = {who for text in texts if (who := _whose_birthday(text, names, today))}
    feasts = [text for text in (*texts, *beside) if _FEAST.search(_fold(text)) and _fold(text) != "geburtstag"]
    if len(owners) != 1 or not all(_whose_birthday(text, names, today) in owners for text in feasts):
        return None
    who = owners.pop()
    if day is None:
        day = next(iter(who)).geburtsdatum if len(who) == 1 else None
    elif (that_day := {n for n in names if _born_between(n, day, day)}) and not that_day & who:
        return None
    return None if day is None else (day.day, day.month)


def _whose_birthday(text: str, names: Sequence[Name], today: date) -> frozenset[Name]:
    """The one on the list whose birthday the text is about; "Mama" may be either parent; in doubt nobody.

    A whole sentence has to be "Mikas 6. Geburtstag", "Geburtstag Mika" or "(den) Geburtstag von Mika", alone or with a
    word for planning in front or behind, "Mika hat (bald) Geburtstag" or "Mika wird 6 (Jahre) (alt)", with one "bitte"
    in front or behind. A number has to be the age on the next birthday. No other sentence may speak of a feast or have
    a word that may be a name.
    """
    called: dict[str, set[Name]] = {}
    for n in names:
        for words in _called(n):
            called.setdefault(" ".join(map(_fold, words)), set()).add(n)
    for word in ("mama", "mami", "mutti", "papa", "papi", "vati"):
        called.setdefault(word, {n for n in names if _has_parent([n])})
    parts = _END.split(" ".join(t for t in _tokens(text) if t != "\n"))  # the end of a line ends no sentence
    found = [part for part in parts if _FEAST.search(_fold(part))]
    if len(found) != 1:
        return frozenset()
    near = _KIN | _RELATED | {w for form in called for w in form.split()}
    for part in parts:
        words = [w for w in part.split() if w.isalpha()] if part != found[0] else []
        if any({_fold(w), _fold(w).removesuffix("s")} & near or not is_known(w, w is words[0]) for w in words):
            return frozenset()
    # "Jonas Geburtstag" may be that of Jona and that of Jonas
    owners = {frozenset(who) for name, who in called.items() if _is_feast_of(name, who, _fold(found[0]), today)}
    return owners.pop() if len(owners) == 1 else frozenset()


def _is_feast_of(name: str, persons: Collection[Name], sentence: str, today: date) -> bool:
    who = re.escape(name)
    feast = rf"(?:{who}(?:s|(?<=[sxz])(?: ['’])?)(?: (?P<nth>[1-9][0-9]{{0,2}}) \.)? geburtstag"
    feast += rf"|(?:den )?geburtstag von {who}|geburtstag {who})"
    form = rf"(?P<plan>{_PLANNING} )?{feast}(?(plan)|(?: {_PLANNING})?)|{who} hat (?:bald )?geburtstag"
    form += rf"|{who} wird (?P<age>[1-9][0-9]{{0,2}})(?: jahre?)?(?: alt)?"
    match = re.fullmatch(rf"(?P<bitte>bitte )?(?:{form})(?(bitte)|(?:(?: ,)? bitte)?)", sentence)
    number = match and (match["nth"] or match["age"])
    return match is not None and (number is None or {int(number)} == {_next_age(n, today) for n in persons})


def _next_age(person: Name, today: date) -> int | None:
    """How old somebody gets on the next birthday; today counts."""
    born = person.geburtsdatum
    return None if born is None else today.year - born.year + ((today.month, today.day) > (born.month, born.day))


def _has_birthday(text: str, name: Name) -> bool:
    """ "Mikas 5. Geburtstag", "Geburtstag von Oma Erna": the name stands right beside the word. "Mika zu Bens
    Geburtstag fahren" is not that of Mika."""
    text = " ".join(_fold(w) for w in _tokens(text))
    for form in (name.name, *name.spitznamen):
        words = [_fold(w) for w in _tokens(form)]
        who = re.escape(" ".join(words if words[0] in _KIN else words[:1]))
        between = r"(?:(?!(?:zu|bei|mit|fuer|auf) )\S+ ){0,2}"
        if re.search(rf"\b{who}s? {between}\w*geburtstag|geburtstag\w* (?:von |fuer )?{who}\b", text):
            return True
    return False


def answered_words(conn: sqlite3.Connection, member_id: int, texts: Iterable[str]) -> list[Entry]:
    """What this parent has answered about words of these texts, for an order that Claude has not judged yet. Nobody
    else knows of these answers."""
    said = leakcheck.fold("\n".join(texts))
    return [
        word
        for word in memory.waiting_words(conn, member_id)
        if word.status != "proposed"
        if re.search(rf"(?<![^\W_]){re.escape(leakcheck.fold(memory.label(word.content)))}(?![^\W_])", said)
    ]


def _answered_for(conn: sqlite3.Connection, member_id: int, texts: Iterable[str], alone: bool) -> list[Entry]:
    """Those for this run. `alone`: an order that the parent wants to be private; its answers open no shared run."""
    value = memory.WAITS_ALONE if alone else memory.WAITS
    found = answered_words(conn, member_id, texts)
    return [word for word in found if memory.marker(conn, f"guessed-{word.id}") == value]


def _after_judging(
    conn: sqlite3.Connection, member_id: int, result: Result, old: Entry | None, words: Iterable[Entry], alone: bool
) -> None:
    """After a run about what was private only until Claude has judged it. If nothing came of it for this parent, all of
    it stays as it is, and `denk` can still judge it."""
    mine = [number for member, number in result.private if member == member_id]
    new = mine[-1] if result.number is None and mine else result.number
    if new is not None:
        shared = not alone and not result.is_secret
        memory.judged(conn, member_id, None if old is None else old.id, new, [w.id for w in words], shared=shared)


@_if_damaged(lambda *_, **__: Result("memory"))
def think(
    conn: sqlite3.Connection,
    door: claude.Door | None,
    order: Order,
    calendar: Sequence[CalendarEntry],
    *,
    asked_by: int,
    now: int,
    announce: Announce = None,
    old: int | None = None,
) -> Result:
    """Think an order or a letter through and store the plan as a proposal. One call.

    `old`: the open private proposal that the code has made of the same order. The new one takes its place, and Claude
    does not hear of it.
    """
    today = _today(now)
    if order.day is not None and order.day < today:
        return Result("over")
    answered = _answered_for(conn, asked_by, [order.text], order.private)
    try:
        sheet = _open_sheet(conn, "durchdenken", asked_by if order.private else None, calendar, now, answered)
    except ValueError:
        return Result("memory")
    text = order.text
    letter = order.origin == "text"
    subject = Subject(order.origin, order.day, order="" if letter else text, letter=text if letter else "")
    if _is_health(sheet.names, text, "" if order.day is None else day_text(order.day)):
        return Result("health")
    source = _last_note(_plans(conn, sheet.viewer, now), text, today)
    label = LETTER if letter else ORDER
    birthday = _birthday_field([text], order.day, sheet.names, today)
    sheet.hide_days_of(text)
    if order.day is None or birthday is not None:
        sheet.add(f"{SUBJECT}: {label}")
    else:
        begins = _begin(calendar, order.day, text)
        sheet.add(sheet.dated(SUBJECT, label, order.day, beside=text, at=begins))
    is_shown = order.day is not None and sheet.pieces[-1].text.endswith(day_text(order.day))
    if not is_shown:
        sheet.hide(text, order.day)
    sheet.add(label + ":")
    sheet.add(_Written(text, said=text), typed=True)
    note = _add_note(sheet, source)
    subject = replace(subject, note=note)
    sheet.add(known_sentence(subject))
    learned = _add_last_time(sheet, conn, [text])
    _add_family(
        sheet,
        conn,
        calendar,
        now,
        without=() if old is None else (old,),
        without_note=source.id if source and note else None,
        itself=lambda event: event.day == order.day and _key(event.title) in _key_text(text),
        days=(order.day, order.day) if order.day is not None and is_shown else None,
    )
    back = sheet.send(door, birthday, announce)
    if isinstance(back, str):
        return Result(back)
    # without a day of its own the plan has the one that Claude proposes
    is_told = order.day is None or is_shown or birthday is not None
    raw = back[1] if is_told or order.day is None else _without_guessed_days(sheet, back[1], order.day)
    thought = read_plan(raw, subject, sheet.names, today, is_told=is_told, invented=_invented_day(sheet, raw))
    if thought is None:
        return Result("answer")
    thought = _with_lead(conn, thought, today, [text])
    before = None if old is None else _entry(conn, asked_by, old)
    if before is not None and not memory.is_open(before, now):  # the parents can write while Claude thinks
        before = None
    with memory._transaction(conn):
        result = _store_plan(
            conn,
            thought,
            writer=asked_by,
            private_to=asked_by if order.private else None,
            old=None,
            names=sheet.names,
            texts=(text,),
            own=() if letter else (text,),
            words=sheet.new_words(back[0]),
            now=now,
        )
        _mark_plans(conn, sheet, back, result, "" if letter else text)
        _mark_last_time(conn, result, learned, order.private)
        _after_judging(conn, asked_by, result, before, answered, order.private)
    return result


def _add_note(sheet: _Sheet, source: Entry | None) -> str:
    """The note of last year behind the subject; empty if there is none that may leave."""
    note = source.content.note if source and isinstance(source.content, Plan) else None
    if (
        source is None
        or not note
        or not sheet.add_known(LAST_YEAR + ":", sheet.beside([source.id], note), entry=source)
    ):
        return ""
    return note


def _add_last_time(
    sheet: _Sheet, conn: sqlite3.Connection, about: Iterable[str], without: Collection[int] = ()
) -> int | None:
    """The steps of the last time, each with the number of its own plan, so that what is hidden there stays hidden.

    Only what both parents read, also in a private order, and nothing about health. Returns the number of the old plan,
    None if nothing of it goes along.
    """
    try:
        last = last_time.latest(conn, sheet.names, about, sheet.today, without)
    except ValueError, TypeError:
        raise _DamagedError from None
    is_told = False
    for step in last.steps if last else ():
        # a day in the text and the distance to the feast would give the day of the feast: a birthday
        shown = replace(step, before=None) if days_in(step.text, sheet.today) else step
        is_told |= sheet.add_known(sheet.written(step.entry, step.text, f"{LAST_TIME}: {last_time.told(shown)}"))
    return last.numbers[0] if last and is_told else None


def _mark_last_time(conn: sqlite3.Connection, result: Result, learned: int | None, private: bool) -> None:
    """Keep beside the new proposal which old plan Claude was told of: `chat_plans.plan_text` compares with that one.

    Not beside a private part of a shared plan: it has only some of the steps.
    """
    numbers = [number for _, number in result.private] if private else [result.number]
    for number in numbers:
        if number is None:
            continue
        if learned is None or memory.entry(conn, memory.SHARED, learned) is None:  # forgotten while Claude was thinking
            memory.clear_marker(conn, f"learned-{number}")
        else:
            memory.set_marker(conn, f"learned-{number}", str(learned))


def _without_answered(thought: Thought, answered: Collection[str]) -> Thought:
    """What a parent has answered is not asked again, also if Claude puts it once more."""
    keys = {_key_text(question) for question in answered if not question.startswith(NOT_PLANNED)}
    marked = zip(thought.plan.questions, thought.question_gifts, strict=True)
    left = [(question, gift) for question, gift in marked if _key_text(question) not in keys]
    return replace(
        thought,
        plan=replace(thought.plan, questions=tuple(question for question, _ in left)),
        question_gifts=tuple(gift for _, gift in left),
    )


def _with_known_days(
    raw: Mapping[str, Any],
    target: date,
    is_told: bool,
    old: Mapping[object, Sequence[tuple[date, bool]]],
    means: Callable[[int | None], object],
    named: Collection[date],
    today: date,
) -> dict[str, Any]:
    """The answer with the days that moss knows better than Claude, so that none of them moves without a word.

    `old`: a step that stood there already, by its id and its text -> its day, and whether Claude was told that day. Of
    two with the same text the nearer one is meant, or the next one if Claude knows no day. The day stays if Claude has
    counted back to it, or has never heard it and no answer of a parent names the new one, or names one that is over.
    The same for the target. `known` in a step says that its day is the old one, which `read_plan` does not move.
    """

    def stays(new: object, told: bool) -> bool:
        return new is None or isinstance(new, timedelta) or (not told and new not in named)

    steps, used = [], Counter[tuple[str, date]]()
    for step in raw["schritte"]:
        new, text = step["tag"], step["text"]
        near = target - new if isinstance(new, timedelta) else new or target
        known = old.get(means(step["ersetzt"])) or old.get(text) or ()
        known = [one for one in known if one[1] or not used[text, one[0]]] or known
        day, told = min(known, key=lambda one: abs(one[0] - near) if one[1] else timedelta(), default=(new, True))
        if known and not told:
            used[text, day] += 1
        keeps = bool(known) and (stays(new, told) or (isinstance(new, date) and new < today))
        steps.append(dict(step) | {"tag": day if keeps else new, "known": keeps})
    return dict(raw) | {"schritte": steps} | ({"zieltag": target} if stays(raw["zieltag"], is_told) else {})


@_if_damaged(lambda *_, **__: Result("memory"))
def refine(
    conn: sqlite3.Connection,
    door: claude.Door | None,
    number: int,
    replies: Sequence[Reply],
    calendar: Sequence[CalendarEntry],
    *,
    asked_by: int,
    now: int,
    announce: Announce = None,
    is_harmless: bool = False,
    used: Collection[int] = (),
) -> Result:
    """Think a plan through again, with the answers of a parent or without any. One call.

    An open proposal is replaced by the new one. A plan that runs already stays as it is, with all that extends it: what
    is new becomes a proposal of its own, "Ergänzung: ...", or goes into the one that is still open. `number` may be the
    plan or any of its extensions, that makes no difference. If the answers turn a shared plan into a present, the
    shared one stays and the new steps go into a private plan of the one who wrote.

    A proposal that is private only until Claude has judged it is thought through like a shared one. It becomes one,
    unless it is about a present.

    `is_harmless`: neither a new word nor a day in the answers is a reason to keep them from the other parent. It counts
    only if Claude has nothing new and says too that it is about no present for a parent.

    `used`: the numbers of the notes that the answers come from. They go when the answers are stored.

    If it worked, the answers are stored beside the plan (`_keep_answers`). Of all requests only a draft has them again.
    """
    today = _today(now)
    pairs = [(None, reply) if isinstance(reply, str) else reply for reply in replies]
    answers = tuple(answer for _, answer in pairs)  # only these are the words of a parent
    entry = _entry(conn, asked_by, number)
    if entry is None or not isinstance(entry.content, Plan):
        return Result("unknown")
    if entry.health:
        return Result(_why_marked(conn, asked_by, entry))
    if not _can_change(entry, today, now):
        return Result("over")
    said = _to_keep(conn, asked_by, entry, pairs, today)
    waits = entry.status == "proposed" and memory.is_waiting(conn, number)
    unjudged = waits and memory.marker(conn, f"guessed-{number}") == memory.WAITS
    private, texts = entry.private and not unjudged, plan_texts(PROPOSED, entry.content)
    own_words = _answered_for(conn, asked_by, texts, private)
    try:
        sheet = _open_sheet(conn, "durchdenken", asked_by if private else None, calendar, now, own_words)
    except ValueError:
        return Result("memory")
    running = _running(conn, entry, sheet.viewer, now)
    whole = running.plans if running else (entry.content,)
    if running and (marked := [e for e in running.entries if e.health]):
        return Result(_why_marked(conn, asked_by, *marked))
    plan = running.base(entry.content, today) if running else entry.content
    if plan.target_on < today:  # a period that has begun: `valid` would take nothing of the answer
        return Result("over")
    subject = Subject(
        "person",
        plan.target_on if plan.target_fixed else None,
        plan.end_on if plan.target_fixed or running else None,
        plan.occasion,
        plan.title,
        answers=answers,
        fixed_days=tuple(day for one in whole for day in fixed_days(one)),
        confirmed=running is not None,
        open_days=tuple(
            d for one in whole for q in one.questions if q.startswith(NOT_PLANNED) for d in days_in(q, today)
        ),
    )
    answered = tuple(question for question, _ in pairs if question is not None)
    if any(_is_health(sheet.names, *plan_texts(PROPOSED, one), *answered, *answers) for one in whole):
        return Result("health")
    birthday = _birthday_field([plan.title, plan.occasion], plan.target_on, sheet.names, today, beside=answers)
    numbers = tuple(e.id for e in running.entries) if running else (number,)  # as in `whole`
    for text in answers:
        sheet.hide_days_of(text)
    begins = _begin(calendar, plan.target_on, plan.title, plan.occasion)
    shown_title = sheet.dated(SUBJECT, plan.title, plan.target_on, plan.end_on, at=begins)
    is_shown = shown_title.endswith(day_text(plan.target_on, plan.end_on))
    if birthday is None and shown_title.endswith((plan.title, NO_DAY)):
        shown_title = sheet.with_kept_day(SUBJECT, plan.title, plan.target_on) or shown_title
    sheet.add(sheet.written(numbers[0], plan.title, shown_title))
    if not is_shown:
        sheet.hide(plan.title, plan.target_on, plan.end_on)
    is_told = is_shown or birthday is not None
    old_days: dict[object, list[tuple[date, bool]]] = {}
    for of, one in zip(numbers, whole, strict=True):
        label = OLD_STEP if running is None else ALREADY if one is running.proposed else CONFIRMED
        rows: list[tuple[bool, tuple[_Written, int | None]]] = []
        for step in one.steps:
            if step.status != "dropped":
                if is_told:
                    shown = sheet.dated(label, step.text, step.due_on)
                else:  # the days of the steps would tell the day of the plan
                    state = "erledigt" if step.status == "done" else "überfällig" if step.due_on < today else "offen"
                    shown = f"{label}: {step.text}, {state}"
                has_day = shown.endswith(day_text(step.due_on))
                if step.due_on >= today or not is_told or running is None:  # one that is over is due today
                    known = (max(step.due_on, today), has_day)
                    old_days[step.id] = [known]
                    old_days.setdefault(step.text, []).append(known)
                rows.append((has_day, (sheet.written(of, step.text, shown), step.id)))
        for written, step_id in _exact_first(rows):
            sheet.add(written, means=step_id)
    asked = {q: sheet.written(of, q, q) for of, one in zip(numbers, whole, strict=True) for q in one.questions}
    for question, shown_question in asked.items():
        if question not in answered:
            sheet.add(QUESTION + ":", shown_question, means=_Asked(question))
    for about_it, answer in pairs:
        if about_it is not None:  # right before its answer: the instruction reads both together
            is_asked = about_it in asked
            shown = asked[about_it] if is_asked else replace(sheet.beside(numbers, about_it), said="")
            sheet.add(QUESTION + ":", shown, means=_Asked(about_it) if is_asked else None)
        sheet.add(ANSWER + ":")
        sheet.add(sheet.beside(numbers, answer), typed=True)
    source = _last_note(_plans(conn, sheet.viewer, now), plan.occasion, today)
    note = _add_note(sheet, source)
    subject = replace(subject, note=note)
    sheet.add(known_sentence(subject))
    learned = _add_last_time(sheet, conn, [plan.title, plan.occasion], numbers)
    _add_family(
        sheet,
        conn,
        calendar,
        now,
        without=numbers,
        without_note=source.id if source and note else None,
        days=(plan.target_on, plan.end_on or plan.target_on) if is_shown else None,
    )
    back = sheet.send(door, birthday, announce)
    if isinstance(back, str):
        return Result(back)
    sent, raw = back
    if not is_told:
        raw = _without_guessed_days(sheet, raw, plan.target_on)
    meant = [sheet.means(sent, n) for n in raw["geklaert"]] if answers else []
    # a day stays open until a step has it, whatever Claude says
    settled = {q.text for q in meant if isinstance(q, _Asked) and not q.text.startswith(NOT_PLANNED)}
    named = frozenset(day for answer in answers for day in days_in(answer, today))
    thought: Thought | None
    words = sheet.new_words(sent)
    is_silent = not raw["schritte"] and not raw["fragen"]
    if is_silent:  # Claude has not said whether a day or a word is about a present, so only the writer hears of them
        planned = {day for one in whole for day in (one.target_on, one.end_on, *(step.due_on for step in one.steps))}
        missing = tuple(sorted(day for day in named if day > today and day not in planned))
        claims = {raw[_GIFT_FIELD], raw["warum_jetzt"][_GIFT_FIELD]}
        is_clear = is_harmless and claims <= {_NO_PRESENT, _SOMEBODY_ELSE}
        thought = _unchanged(plan, settled, missing, bool(missing or words) and not is_clear)
    else:
        may_move = running is None and is_shown
        days = _with_known_days(raw, plan.target_on, may_move, old_days, lambda n: sheet.means(sent, n), named, today)
        days |= {"zieltag": plan.target_on} if running else {}
        invented = _invented_day(sheet, raw)
        thought = read_plan(days, subject, sheet.names, today, is_told=is_told, invented=invented)
    if thought is None:
        return Result("answer")
    again = _entry(conn, asked_by, number)  # the parents can write while Claude thinks
    if running is None:
        if again is None or again.status != entry.status:
            return Result("over")
    else:
        if again is None and running.extension is not None and running.extension.id == number:
            again = _entry(conn, asked_by, running.original.id)  # another run has written into the same extension
        elif again is not None and again.status not in (entry.status, "active"):
            return Result("over")
        running = None if again is None else _running(conn, again, sheet.viewer, now)
        if running is None or again is None or not isinstance(again.content, Plan):
            return Result("over")
        plan = running.base(again.content, today)
        whole = running.plans

    if not is_silent:
        earlier = keep.answers(conn, sheet.viewer)  # in a plan for both only what both read
        done = {a.question or "" for n in numbers for a in earlier.get(n, ())}
        if entry.private or _may_both_know(conn, asked_by, thought, answers, sheet.names):
            done |= {*answered}  # else the other parent would see that there is an answer
            settled |= {question for question in answered if question in asked and not question.startswith(NOT_PLANNED)}
        thought = _without_answered(thought, done)
        there = {_key_text(step.text) for one in whole for step in one.steps}
        thought = _with_lead(
            conn,
            thought,
            today,
            answers,
            known=[
                i
                for i, (step, n) in enumerate(zip(thought.plan.steps, thought.replaces, strict=True))
                if _key_text(step.text) in there or isinstance(sheet.means(sent, n), int)
            ],
            fixed=[day for one in whole for day in fixed_days(one)],
        )
        settled |= _asked_anew([q for one in whole for q in one.questions], thought.plan.questions)
    replaced = {i: old for i, n in enumerate(thought.replaces) if isinstance(old := sheet.means(sent, n), int)}
    old_texts = {step.id: step.text for one in whole for step in one.steps}
    renamed = {old_texts[old]: thought.plan.steps[i].text for i, old in replaced.items() if old in old_texts}
    public = {q for one in whole for q in one.questions}
    counts = Result("nothing", settled=len(settled), is_secret=thought.is_secret or entry.private)
    if is_silent:
        _store_words(conn, words, asked_by, number, {}, True, now)
        words = ()
        counts = replace(counts, missing=thought.missing)
        if not settled:
            is_shared = not entry.private and _may_both_know(conn, asked_by, thought, answers, sheet.names)
            return _keep_answers(conn, asked_by, entry, running, said, used, counts, entry.private, is_shared, now)
    old: Entry | None = again
    kept: tuple[Step, ...] = ()
    if unjudged:  # the parent may have written a present into it meanwhile
        private = thought.gift is not None or gift_for(texts, sheet.names) is not None
        old = again if private else None
    # an answer about a present must leave no trace in what the other parent reads
    if not private and gift_for(answers, sheet.names) is not None:
        settled = set()
    is_told_to_both = not private and _is_no_secret_of(conn, asked_by, thought, sheet.names)
    for_both = not private and _may_both_know(conn, asked_by, thought, answers, sheet.names)
    if thought.gift is not None and not private:  # the shared plan stays, only what is new is about the present
        old = None
        thought = _only_new(thought, replaced, public)
        if not thought.plan.steps and not thought.plan.questions:
            return _keep_answers(conn, asked_by, entry, running, said, used, counts, private, for_both, now)
        thought = replace(thought, plan=replace(thought.plan, title=_gift_title(plan, [thought.gift])))
    elif running is not None:
        old = running.extension
        thought, moved, kept = _only_added(thought, plan, running, replaced, named, settled, today)
        counts = replace(counts, moved=moved, dropped_steps=thought.dropped_steps)
        before = running.proposed
        if (
            before is not None
            and _same_parts(before, thought.plan)
            or not (thought.plan.steps or thought.plan.questions)
        ):
            with memory._transaction(conn):
                if old is not None and not thought.plan.steps and not thought.plan.questions:
                    # its questions are answered, and there was nothing else in it
                    memory._supersede(conn, old.id, running.original.id)
                _settle(conn, asked_by, running, settled, is_told_to_both)
                return _keep_answers(conn, asked_by, entry, running, said, used, counts, private, for_both, now)
        is_open = private or (is_told_to_both and for_both and not thought.is_secret)
        if old is None and not thought.plan.steps and is_open:  # only questions: they need no plan of their own
            original = running.original
            with memory._transaction(conn):
                if memory.add_questions(conn, asked_by, original.id, thought.plan.questions):
                    keep.note_hints(conn, asked_by, original.id, _hints_for(thought, _Part((), thought.plan.questions)))
                    _store_words(conn, words, asked_by, original.id, {}, private, now)
                    _settle(conn, asked_by, running, settled, is_told_to_both)
                    return _keep_answers(conn, asked_by, entry, running, said, used, counts, private, for_both, now)
    else:
        thought, kept = _with_old_steps(thought, plan, replaced, named, today, private)
        marked = zip(thought.plan.steps, thought.step_gifts, strict=True)
        days = {step.due_on for step, gift in marked if gift is None or private}
        days |= {thought.plan.target_on, thought.plan.end_on}
        thought = _with_old_questions(thought, _still_open(plan.questions, settled, days, today))
        thought = replace(thought, plan=replace(thought.plan, note=plan.note))
    thought = replace(thought, plan=replace(thought.plan, about=plan.about))

    def has(giver: int, content: Plan) -> bool:  # the same refine twice makes no second private plan
        return any(_holds(entry.content, content) for entry, _ in _plans(conn, giver, now))

    with memory._transaction(conn):
        result = _store_plan(
            conn,
            thought,
            writer=asked_by,
            private_to=asked_by if private else None,
            old=old,
            names=sheet.names,
            texts=answers,
            own=answers,
            words=words,
            now=now,
            has=has,
            public=public,
            extends=running.original.id if running and (thought.gift is None or private) else None,
        )
        _mark_plans(conn, sheet, back, result)
        for reader, stored in ((asked_by, result.number), *result.private):
            if stored is not None:
                keep.rename_steps(conn, reader, stored, renamed)
        if running is None:  # what adds to a plan does not have all its steps
            _mark_last_time(conn, result, learned, private)
        _after_judging(conn, asked_by, result, again if waits else None, own_words, private)
        if running is not None and result.cause in (None, "nothing"):
            _settle(conn, asked_by, running, settled, is_told_to_both)
        if result.cause in (None, "nothing"):
            result = _keep_answers(conn, asked_by, entry, running, said, used, result, private, for_both, now)
    if result.cause in (None, "nothing"):
        result = replace(result, settled=counts.settled, moved=counts.moved, kept=kept)
    if result.cause is None and result.number is None and not entry.private and running is None:
        return replace(result, number=number)  # the shared proposal stayed as it was
    return result


@dataclass(frozen=True, repr=False)
class _Asked:
    """What the number of an old question stands for."""

    text: str


@dataclass(frozen=True, repr=False)
class _Running:
    """A confirmed plan with all that extends it: what was confirmed, and the one proposal that is still open."""

    original: Entry
    confirmed: tuple[Entry, ...]
    extension: Entry | None

    @property
    def entries(self) -> tuple[Entry, ...]:
        return (self.original, *self.confirmed, *((self.extension,) if self.extension else ()))

    @property
    def plans(self) -> tuple[Plan, ...]:
        return tuple(e.content for e in self.entries if isinstance(e.content, Plan))

    @property
    def proposed(self) -> Plan | None:
        return self.plans[-1] if self.extension else None

    def base(self, asked: Plan, today: date) -> Plan:
        """The original; only if its day is over, with the day of the extension that was asked about."""
        plan = self.plans[0]
        if plan.target_on < today:
            return replace(plan, target_on=asked.target_on, end_on=asked.end_on, target_fixed=asked.target_fixed)
        return plan


def _running(conn: sqlite3.Connection, entry: Entry, viewer: Viewer, now: int) -> _Running | None:
    """The running plan this entry is or extends, found by the stored link; None for a proposal of its own."""
    link = memory.marker(conn, f"extends-{entry.id}")
    original = _entry(conn, viewer, int(link)) if link is not None and link.isdecimal() else None
    if original is None or not isinstance(original.content, Plan):
        if entry.status == "proposed":
            return None
        original = entry
    statuses: tuple[memory.Status, ...] = ("active", "done", "proposed")
    parts = [
        e
        for status in statuses
        for e in _entries(conn, viewer, "plan", status)
        if memory.marker(conn, f"extends-{e.id}") == str(original.id)
    ]
    confirmed = tuple(e for e in parts if e.status != "proposed")
    return _Running(original, confirmed, next((e for e in parts if memory.is_open(e, now)), None))


def _settle(
    conn: sqlite3.Connection, writer: int, running: _Running, settled: Collection[str], is_told_to_both: bool
) -> None:
    """These questions are answered. In what both parents read only if the answer may be known to both."""
    numbers = [e.id for e in running.entries if e.private or is_told_to_both]
    memory.settle_questions(conn, writer, numbers, settled)


def _is_no_secret_of(conn: sqlite3.Connection, writer: int, thought: Thought, names: Sequence[Name]) -> bool:
    """Nothing in this run has to be kept from the other parent. If all that is secret is a present for the writer, the
    writer must not notice: the answers go where they would go without it."""
    givers = [_givers(conn, receivers, names) for receivers in thought.secret_for]
    return not thought.is_secret or (bool(givers) and all(to and writer not in to for to in givers))


def _may_both_know(
    conn: sqlite3.Connection, writer: int, thought: Thought, answers: Sequence[str], names: Sequence[Name]
) -> bool:
    return _is_no_secret_of(conn, writer, thought, names) and gift_for(answers, names) is None


def _to_keep(
    conn: sqlite3.Connection, writer: int, asked: Entry, pairs: Sequence[tuple[str | None, str]], today: date
) -> list[tuple[str | None, str]]:
    """The answers as they are stored, with their questions. One without a letter belongs to the only open question."""
    questions = asked.content.questions if isinstance(asked.content, Plan) else ()
    if asked.status == "active":
        questions = tuple(question for _, question in open_questions(conn, writer, asked.id, today))
    left = {*questions} - {question for question, _ in pairs} if len(questions) == 1 else set()
    kept = []
    for question, answer in pairs:
        text = _stored(_storable(answer, 500), 500)
        if text is not None:
            kept.append((left.pop() if question is None and left else question, text))
    return kept


def _keep_answers(
    conn: sqlite3.Connection,
    writer: int,
    asked: Entry,
    running: _Running | None,
    said: Sequence[tuple[str | None, str]],
    used: Collection[int],
    result: Result,
    is_private: bool,
    is_for_both: bool,
    now: int,
) -> Result:
    """Store what this parent has answered: beside the running plan, or the new version of a proposal. The notes it
    comes from go with it.

    In what both read only if both may know it. Else beside a private plan of the writer: the running one, one that
    this run has made, or the one that was asked. Never beside a private plan of the other parent. If there is none,
    they stand beside the plan of both for the writer alone, and the result says so.
    """
    own = [number for member, number in result.private if member == writer]
    shared = running.original.id if running else result.number or asked.id
    if is_private:
        places = [running.original.id] if running and running.original.private else [asked.id, *own]
    else:
        places = [shared] if is_for_both else own
    with memory._transaction(conn):
        memory.drop_notes(conn, writer, used)
        if not said or any(memory.keep_answers(conn, writer, place, said, now) for place in places):
            return result
        return replace(result, is_kept_alone=memory.keep_answers(conn, writer, shared, said, now, alone=True))


def open_questions(conn: sqlite3.Connection, viewer: Viewer, entry_id: int, today: date) -> tuple[tuple[str, str], ...]:
    """Letter and text of what a running plan, or something that extends it, still asks. A letter never moves.

    The question about a day without a step goes when the day is over or a step that this reader sees has it.
    """
    entry = memory.entry(conn, viewer, entry_id)
    if entry is None or entry.status != "active" or not isinstance(entry.content, Plan):
        return ()
    if not entry.content.questions:
        return ()
    link = memory.marker(conn, f"extends-{entry_id}")
    original = entry_id if link is None or not link.isdecimal() else int(link)
    asks_for_a_day = any(question.startswith(NOT_PLANNED) for question in entry.content.questions)
    statuses: tuple[memory.Status, ...] = ("active", "done") if asks_for_a_day else ()
    days = {
        step.due_on
        for status in statuses
        for e in memory.entries(conn, viewer, "plan", status)
        if e.id == original or memory.marker(conn, f"extends-{e.id}") == str(original)
        if isinstance(e.content, Plan)
        for step in e.content.steps
        if step.status != "dropped"
    }
    settled = memory.settled(conn, viewer, entry_id)
    return tuple(
        (letter, question)
        for place, (letter, question) in enumerate(zip(ascii_lowercase, entry.content.questions, strict=False))
        if place not in settled and _still_open([question], (), days, today)
    )


def _unchanged(plan: Plan, settled: Collection[str], missing: tuple[date, ...], is_secret: bool) -> Thought:
    """The proposal without the settled questions, for an answer of Claude that says nothing else.

    `missing` are days the answers name. They become no question: both would read it.
    """
    left = tuple(q for q in plan.questions if q not in settled)
    bare = replace(plan, steps=tuple(replace(step, id=None) for step in plan.steps), questions=left)
    none = (None,) * len(plan.steps)
    return Thought(bare, None, none, (None,) * len(left), none, "", 0, 0, None, missing, is_secret)


def _holds(old: memory.Content, new: Plan) -> bool:
    """Does this plan have everything of the new one already?"""
    if not isinstance(old, Plan) or (_key(old.title), old.target_on) != (_key(new.title), new.target_on):
        return False
    texts = {_key_text(text) for text in (*(step.text for step in old.steps), *old.questions)}
    return texts.issuperset(_key_text(text) for text in (*(step.text for step in new.steps), *new.questions))


def _same_parts(old: Plan, new: Plan) -> bool:
    steps = [replace(step, id=None) for step in old.steps if step.text != _OPEN_QUESTIONS]
    return steps == list(new.steps) and old.questions == new.questions


def _only_added(
    thought: Thought,
    base: Plan,
    running: _Running,
    replaced: Mapping[int, int],
    named: frozenset[date],
    settled: Collection[str],
    today: date,
) -> tuple[Thought, tuple[tuple[Step, date], ...], tuple[Step, ...]]:
    """The extension anew: what it has, and behind that what neither the plan nor any extension has yet.

    A step is there already if it has the same text or if Claude says that it replaces one. If it runs and has another
    day now, it is returned as moved. In the open extension it moves itself, if the answers name the day; a deadline
    does so only with its own words, else it stays beside the new step and is returned as kept. Whatever else is left
    out and does not say the same in the same words is counted.
    """
    extension = running.proposed
    runs = [step for plan in running.plans if plan is not extension for step in plan.steps]
    ours = [step for step in (extension.steps if extension else ()) if step.text != _OPEN_QUESTIONS]
    new: list[tuple[Step, Receivers]] = []
    instead: list[tuple[Step, Receivers]] = []  # each stands for a step of the open extension, so it may not fall away
    moved: list[tuple[Step, date]] = []
    kept: list[Step] = []
    dropped = 0
    for i, (step, gift) in enumerate(zip(thought.plan.steps, thought.step_gifts, strict=True)):
        if step.text == _OPEN_QUESTIONS:
            continue
        same = [old for old in (*runs, *ours) if _key_text(old.text) == _key_text(step.text)]
        there = same or [old for old in (*runs, *ours) if old.id is not None and old.id == replaced.get(i)]
        if not there:
            new.append((step, gift))
            continue
        open_steps = [old for old in there if old in runs and old.status == "open"]
        if any(old.due_on == step.due_on for old in there):
            dropped += not same and gift is None
        elif open_steps:
            if same or step.due_on in named:
                moved.append((open_steps[0], step.due_on))
            dropped += not same and gift is None
        elif step.due_on in named and gift is None:
            stay = [old for old in there if old in ours and not same and _is_deadline(old, today)]
            kept += stay
            there = [old for old in there if old not in stay]
            (instead if any(old in ours for old in there) else new).append((step, gift))
            ours = [old for old in ours if old not in there]
        else:
            dropped += gift is None
    room = memory.MAX_STEPS - len(ours) - len(instead)
    steps = sorted([*((replace(s, id=None), None) for s in ours), *instead, *new[:room]], key=lambda one: one[0].due_on)
    dropped += _shared(gift for _, gift in new[room:])

    # a step with a mark is not for both, so it has the day only in a private plan
    planned = {base.target_on, base.end_on, *(step.due_on for step in runs)}
    planned |= {step.due_on for step, gift in steps if gift is None or running.original.private}
    waiting = _still_open(extension.questions if extension else (), settled, planned, today)
    asked = {_key_text(q) for plan in running.plans for q in plan.questions}
    marked = zip(thought.plan.questions, thought.question_gifts, strict=True)
    questions = [(q, gift) for q, gift in marked if _key_text(q) not in asked]
    plan = replace(
        base,
        title=extension_title(base.title),
        origin=extension.origin if extension else thought.plan.origin,
        note=extension.note if extension else None,
        steps=tuple(step for step, _ in steps),
        questions=tuple(q for q, _ in questions),
    )
    added = replace(
        thought,
        plan=plan,
        step_gifts=tuple(gift for _, gift in steps),
        question_gifts=tuple(gift for _, gift in questions),
        replaces=(None,) * len(steps),
        dropped_steps=thought.dropped_steps + dropped,
    )
    return _with_old_questions(added, waiting), tuple(moved), tuple(dict.fromkeys(kept))


def _is_deadline(step: Step, today: date) -> bool:
    return step.due_fixed and step.due_on >= today


def _still_open(
    questions: Iterable[str], settled: Collection[str], days: Collection[date | None], today: date
) -> list[str]:
    """The old questions that stay. One about a day stays until a step for the same readers has it."""
    return [
        q
        for q in questions
        if q not in settled
        and (not q.startswith(NOT_PLANNED) or any(d >= today and d not in days for d in days_in(q, today)))
    ]


def _asks_for(question: str) -> tuple[bool, set[str]]:
    """Does it ask for a day, and what it is about."""
    folded = _fold(question)
    return bool({*_tokens(folded)} & _DAY_WORDS), _long_words(" ".join(_tokens(folded))) - _ABOUT_THE_DAY


def _asked_anew(old: Iterable[str], new: Iterable[str]) -> set[str]:
    """The old questions that a new one asks in other words: "Feiert ihr am Geburtstag selbst oder an einem anderen
    Tag?" beside "An welchem Datum wollt ihr feiern?" In doubt the old one stays."""
    found = set()
    fresh = [(_key_text(q), *_asks_for(q)) for q in new if not q.startswith(NOT_PLANNED)]
    keys = {k for k, _, _ in fresh}
    for question in old:
        if question.startswith(NOT_PLANNED) or _key_text(question) in keys:
            continue
        for_day, about = _asks_for(question)
        for _, is_day, words in fresh:
            shared = about & words
            is_same = len(shared) >= 2 and len(shared) >= 0.6 * len(about | words)
            if is_same or (for_day and is_day and shared):
                found.add(question)
    return found


def _with_old_questions(thought: Thought, old: Sequence[str]) -> Thought:
    """The open questions stay in front. If there are too many, the last new ones of Claude go."""
    there = {_key_text(q) for q in old}
    marked = zip(thought.plan.questions, thought.question_gifts, strict=True)
    new = [(q, gift) for q, gift in marked if _key_text(q) not in there]
    count = len(new)
    while new and (len(new) + len(old) > memory.MAX_QUESTIONS or len("\n".join((*old, *(q for q, _ in new)))) > 3000):
        new.pop(max((i for i, (q, _) in enumerate(new) if not q.startswith(NOT_PLANNED)), default=len(new) - 1))
    return replace(
        thought,
        plan=replace(thought.plan, questions=(*old, *(q for q, _ in new))),
        question_gifts=((None,) * len(old) + tuple(gift for _, gift in new)),
        dropped_questions=thought.dropped_questions + count - len(new),
    )


_EXTENSION: Final = "Ergänzung: "


def extension_title(title: str) -> str:
    """How a proposal is called that adds something to a running plan. One word in front is enough."""
    return entry_title(title if title.startswith(_EXTENSION) else _EXTENSION + title)


def _can_change(entry: Entry, today: date, now: int) -> bool:
    plan = entry.content
    over = not isinstance(plan, Plan) or (plan.end_on or plan.target_on) < today
    return not over and (entry.status == "active" or memory.is_open(entry, now))


def _only_new(thought: Thought, replaced: Mapping[int, int], asked: Collection[str]) -> Thought:
    """Without what the shared plan has: the questions, and the steps that only write an old one anew. If no other step
    is there, all of them."""
    real = [i for i, step in enumerate(thought.plan.steps) if step.text != _OPEN_QUESTIONS]
    steps = [i for i in real if i not in replaced] or real
    marked = zip(thought.plan.questions, thought.question_gifts, strict=True)
    questions = [(q, gift) for q, gift in marked if q not in asked]
    return replace(
        thought,
        plan=replace(
            thought.plan,
            steps=tuple(thought.plan.steps[i] for i in steps),
            questions=tuple(q for q, _ in questions),
        ),
        step_gifts=tuple(thought.step_gifts[i] for i in steps),
        question_gifts=tuple(gift for _, gift in questions),
        replaces=tuple(thought.replaces[i] for i in steps),
    )


def _same_thing(new: str, old: str) -> bool:
    """ "Karten im Theater abholen" may stand for "Karten kaufen", "Babysitter fragen" may not."""
    things = [{_fold(word) for word in re.findall(r"\w+", text) if word[0].isupper()} for text in (new, old)]
    return bool(things[0] & things[1])


def _with_old_steps(
    thought: Thought, old: Plan, replaced: Mapping[int, int], named: frozenset[date], today: date, is_private: bool
) -> tuple[Thought, tuple[Step, ...]]:
    """The deadlines of the old proposal stay, unless a new step stands for them: about the same thing on the same day,
    or with the same words on a day the answers name. Claude alone moves no deadline, and replaces none by something
    else: such a one stays, and is returned too. In a shared plan both have to read the step that stands for it, so one
    with a mark never does.

    With more than 20 steps the last ones of Claude that are no deadline give way, but none that stands for an old one.
    """
    new = [*zip(thought.plan.steps, thought.step_gifts, thought.replaces, strict=True)]

    def by_number(deadline: Step) -> list[int]:
        """The new steps that Claude puts in its place, on its day or on one a parent has named."""
        days = {deadline.due_on, *named}
        return [
            i
            for i, (step, gift, _) in enumerate(new)
            if (gift is None or is_private) and replaced.get(i) == deadline.id and step.due_on in days
        ]

    def stands_for(deadline: Step) -> int | None:
        for i, (step, gift, _) in enumerate(new):
            if (gift is None or is_private) and (step.text, step.due_on) == (deadline.text, deadline.due_on):
                return i
        for i in by_number(deadline):
            step = new[i][0]
            if (
                (step.due_on == deadline.due_on and _same_thing(step.text, deadline.text))
                or _key_text(step.text) == _key_text(deadline.text)
                or not _is_deadline(deadline, today)
            ):
                return i
        return None

    instead = {step.id: stands_for(step) for step in old.steps if step.due_fixed}
    stay = [step for step in old.steps if step.due_fixed and instead[step.id] is None]
    kept = [(replace(step, id=None), None, None) for step in stay if _is_deadline(step, today)]
    free = sorted((i for i in range(len(new)) if i not in instead.values()), key=lambda i: (new[i][0].due_fixed, -i))
    gone = free[: max(0, len(new) + len(kept) - memory.MAX_STEPS)]
    dropped = _shared(new[i][1] for i in gone) + len(stay) - len(kept)
    new = [one for i, one in enumerate(new) if i not in gone]
    steps = sorted([*new, *kept], key=lambda one: one[0].due_on)
    thought = replace(
        thought,
        plan=replace(thought.plan, steps=tuple(step for step, _, _ in steps)),
        step_gifts=tuple(gift for _, gift, _ in steps),
        replaces=tuple(number for _, _, number in steps),
        dropped_steps=thought.dropped_steps + dropped,
    )
    return thought, tuple(step for step in stay if _is_deadline(step, today) and by_number(step))


# ---- the week --------------------------------------------------------------------------------------------------------

MAX_EVENTS: Final = 30  # in one call
MAX_BLOCKS: Final = 3
JUDGING: Final = 20.0  # seconds for the small model to see the appointments of one call that it has not seen yet
MAX_PICKS: Final = 3
Pick = Event | Idea
LEADS: Final = ("diese Woche", "bald", "hat Zeit")  # when the family has to begin, as Claude says it
SOON: Final = LEADS.index("bald")


@dataclass(frozen=True, repr=False)
class Block:
    """What one call of `judge` goes through. Ideas count only from the first block."""

    events: tuple[Event, ...]
    with_ideas: bool
    halved: bool = False


@dataclass(frozen=True, repr=False)
class Week:
    """The next eight weeks: what Claude judges, the stored birthdays nobody has planned yet, and what falls out."""

    blocks: tuple[Block, ...]
    birthdays: tuple[Event, ...]
    rest: tuple[Leftover, ...]
    cause: Cause | None = None  # only "memory": then there is no block
    today: date | None = None


@dataclass(frozen=True, repr=False)
class Judged:
    """What one call said. With `halves` it ran into the time limit, and the caller judges these two blocks instead.

    `leads`: how soon somebody has to begin, a place in `LEADS`; an entry without one counts as "bald"."""

    cause: Cause | None = None
    prepare: tuple[Event, ...] = ()
    ideas: tuple[Idea, ...] = ()
    rest: tuple[Leftover, ...] = ()
    halves: tuple[Block, ...] = ()
    added: int = 0  # entries without one clear verdict, taken as "vorbereiten"
    events: tuple[Event, ...] = ()  # the entries this call was about, also if it failed; none if it came back in halves
    ignored: int = 0  # numbers that are no entry
    dropped_ideas: Mapping[str, int] = field(default_factory=dict)  # for nobody's eyes: may be about a present
    leads: Mapping[Event, int] = field(default_factory=dict)
    connections: tuple[Connection, ...] = ()  # each for both parents, see `read_connections`


@dataclass(frozen=True, repr=False)
class Choice:
    picks: tuple[Pick, ...]
    rest: tuple[Leftover, ...]


def _leftover(conn: sqlite3.Connection, pick: Pick, reason: Reason, names: Sequence[Name]) -> Leftover:
    """The one who gets a present must not even read its title: then only the one who gives it may."""
    gift = gift_for([pick.title], names)
    if isinstance(pick, Idea) and pick.gift is not None:
        gift = pick.gift
    why = pick.why_now if isinstance(pick, Idea) and len(pick.why_now) <= MAX_POINT else None
    return Leftover(pick.title, pick.day, reason, None if gift is None else _givers(conn, gift, names), why or None)


def _views(conn: sqlite3.Connection, now: int) -> dict[Viewer, dict[int, Known]]:
    """What both parents and what each member can read, the plans under numbers no text has."""
    members = [row[0] for row in conn.execute("SELECT id FROM member ORDER BY id")]
    return {viewer: _view(conn, viewer, now) for viewer in (memory.SHARED, *members)}


def _view(conn: sqlite3.Connection, viewer: Viewer, now: int) -> dict[int, Known]:
    """A plan whose date has moved in a calendar of this viewer stands there a second time, on its new day. As long as
    nobody knows that day, every date with its title counts."""
    today = _today(now)
    plans = {entry.id: known for entry, known in _plans(conn, viewer, now)}
    found = {-1000 - n: known for n, known in plans.items()}
    for n, moved in keep.moved(conn, viewer, today, with_done=True).items():
        known = plans[n]
        if moved.new_on is not None:
            last = None if known.last_day is None else moved.new_on + (known.last_day - known.day)
            found[-2_000_000 - n] = replace(known, day=moved.new_on, last_day=last)
        elif moved.state == "unclear":
            found[-2_000_000 - n] = replace(known, day=today, last_day=today + CALENDAR_AHEAD)
    return found


def _is_planned(pick: Pick, known: Mapping[int, Known], names: Sequence[Name]) -> bool:
    """A repeat, or the birthday of a person whom a plan for this day names in other words ("Omas Feier"), or whose
    birthday a plan keeps up to two weeks before or after: the party of a child is rarely on the day itself."""
    if is_repeat(pick, known):
        return True
    whose = [n for n in names if pick.title == _birthday_title(n)]
    known = {n: k for n, k in known.items() if not _PURCHASE.search(_folded(k.title))}  # a present is no party
    same_day = [k for k in known.values() if k.day <= pick.day <= (k.last_day or k.day)]
    if any(_has_birthday(text, n) for n in whose for k in same_day for text in (k.title, k.occasion)):
        return True
    near = [k.title for k in known.values() if abs(k.day - pick.day) <= AFTERWARDS]
    return any(_has_birthday(title, n) for n in whose for title in near)


_NO_CONTENT: Final = frozenset(  # two different things on one day can both have these
    "termin termine treffen feier fest kind kinder familie familien woche wochen heute morgen abend plan planen "
    "vorbereiten vorbereitung betreuung".split()
) | frozenset(_fold(word) for word in (*_WEEKDAYS, *_MONTHS))


def _content_words(text: str, names: Sequence[Name], *, with_people: bool) -> set[str]:
    """What a title is about. Who it is about counts only between two birthdays: the course of Mika is not the party."""
    people = {_fold(w).removesuffix("s") for n in names if n.art in ("person", "tier") for f in _called(n) for w in f}
    words = {w for w in _long_words(_folded(text)) if w not in _NO_CONTENT and "geburtstag" not in w}
    return words if with_people else {w for w in words if w.removesuffix("s") not in people}


def _is_running(event: Event, known: Mapping[int, Known], names: Sequence[Name]) -> bool:
    """Is a plan running that has the day of this event, as its own or in its title, and a word of it?"""
    if event.series:
        return False
    for k in known.values():
        if k.standing != "planned" or event.day not in {k.day, *days_in(k.title, event.day)}:
            continue
        both = is_birthday(event.title) and is_birthday(f"{k.title} {k.occasion}")
        ours = _content_words(event.title, names, with_people=both)
        theirs = _content_words(f"{k.title} {k.occasion}", names, with_people=both)
        if ours & theirs:  # whole words: a car repair shop is not the car
            return True
    return False


def _is_there(
    conn: sqlite3.Connection, pick: Pick, views: Mapping[Viewer, Mapping[int, Known]], names: Sequence[Name]
) -> bool:
    """Is it planned already, for those who would read the proposal? A private plan never silences a shared one."""
    readers: Sequence[Viewer] = _leftover(conn, pick, "unjudged", names).only_for or (memory.SHARED,)
    return all(_is_planned(pick, views[reader], names) for reader in readers)


def outlook(conn: sqlite3.Connection, calendar: Sequence[CalendarEntry], now: int) -> Week:
    """The next eight weeks in blocks for `judge`. Nothing is sent. What is planned already or has begun is left out."""
    today = _today(now)
    names: Sequence[Name]
    try:
        names = family.for_filter(conn, memory.SHARED)[0]
        views = _views(conn, now)
    except ValueError:  # the memory cannot be read: nothing may be sent, and nothing gets lost
        coming = _coming(calendar, (), today)
        return Week((), (), tuple(_leftover(conn, e, "unjudged", ()) for e in coming), "memory")
    events, rest = [], []
    for event in _coming(calendar, names, today):
        if event.day < today or _is_there(conn, event, views, names):
            continue
        if _is_health(names, event_text(EVENT, event)):
            rest.append(_leftover(conn, event, "health", names))
        # It stays here, and the briefing does not say why. Or its title is nothing but a sign the store refuses: no
        # plan could have it.
        elif local.here().holds(event.title) or not _key(event.title):
            rest.append(_leftover(conn, event, "unjudged", names))
        # only what both can read counts here: a private plan would show by the proposal that is missing
        elif gift_for([event.title], names) is None and _is_running(event, views[memory.SHARED], names):
            rest.append(_leftover(conn, event, "running", names))
        else:
            events.append(event)
    room = MAX_EVENTS * MAX_BLOCKS
    rest += [_leftover(conn, event, "unjudged", names) for event in events[room:]]
    starts = range(0, len(events[:room]), MAX_EVENTS)
    blocks = [Block(tuple(events[i : i + MAX_EVENTS]), with_ideas=i == 0) for i in starts]
    born = tuple(e for e in birthdays(names, today) if not _is_there(conn, e, views, names))
    return Week(tuple(blocks) or (Block((), with_ideas=True),), born, tuple(rest), today=today)


def _not_judged(
    conn: sqlite3.Connection, door: claude.Door | None, block: Block, calendar: Sequence[CalendarEntry], now: int
) -> Judged:
    rest = tuple(_leftover(conn, e, "unjudged", ()) for e in block.events)
    return Judged("memory", rest=rest, events=block.events)


@_if_damaged(_not_judged)
def judge(
    conn: sqlite3.Connection,
    door: claude.Door | None,
    block: Block,
    calendar: Sequence[CalendarEntry],
    now: int,
) -> Judged:
    """Ask Claude which entries need work, and for ideas. One call; after a timeout the block comes back in two."""
    today = _today(now)
    try:
        sheet = _open_sheet(conn, "wochenausblick", None, calendar, now)
    except ValueError:
        return _not_judged(conn, door, block, calendar, now)
    names = sheet.names
    local.here().judge([event.title for event in block.events], JUDGING)
    told_events = [(sheet.event(EVENT, event), event) for event in block.events]
    kept = set()
    for text, event in _exact_first((_has_day(*one), one) for one in told_events):
        # an unknown word beside a present is not asked about: the question would tell
        open_words = gift_for([event.title], names) is None
        if sheet.add_known(_Written(text, said=event.title), means=event, typed=open_words):
            kept.add(event)
    events = [event for event in block.events if event in kept]
    away = [_leftover(conn, e, "unjudged", names) for e in block.events if e not in events]
    _add_family(sheet, conn, calendar, now, with_events=False, days=(today, today + AHEAD))
    back = sheet.send(door)
    if back == "timeout" and not block.halved and len(block.events) > 1:
        middle = (len(block.events) + 1) // 2
        first, second = block.events[:middle], block.events[middle:]
        return Judged(back, halves=(Block(first, block.with_ideas, True), Block(second, False, True)))
    if isinstance(back, str):
        rest = tuple(_leftover(conn, e, "unjudged", names) for e in block.events)
        return Judged(back, rest=rest, events=block.events)
    sent, answer = back
    verdicts: dict[Event, set[str]] = {e: set() for e in events}
    leads: dict[Event, int] = {}
    ignored = 0
    for raw in answer["urteile"]:
        meant = sheet.means(sent, raw["termin"])
        if isinstance(meant, Event):
            verdicts[meant].add(raw["urteil"])
            leads[meant] = min(leads.get(meant, len(LEADS)), LEADS.index(raw["vorlauf"]))
        else:
            ignored += 1
    prepare = tuple(e for e in events if verdicts[e] != {"nichts nötig"})
    ideas: tuple[Idea, ...] = ()
    connections: tuple[Connection, ...] = ()
    dropped: Mapping[str, int] = {}
    if block.with_ideas:
        told = {number: sheet.pieces[position].text for number, position in enumerate(sent.kept, 1)}
        connections = tuple(
            replace(one, sources=tuple(dict.fromkeys(filter(None, (sheet.source(sent, n) for n in one.numbers)))))
            for one in read_connections(answer, told, names, today)
        )
        views = _views(conn, now)
        known = views[memory.SHARED].copy()
        coming = [*merged(calendar, today), *birthdays(names, today)]
        # what stands in the calendar is no idea, also if it is in another block
        known |= {-1_000_000 - n: Known(e.title, "", e.day, e.last_day, "planned") for n, e in enumerate(coming)}
        for number in range(1, len(sent.kept) + 1):
            if isinstance(plan := sheet.means(sent, number), Known):
                known[number] = plan
        ideas, dropped = read_ideas(
            answer, known, coming, names, today, lambda idea: _is_there(conn, idea, views, names)
        )
        ideas = tuple(
            replace(
                i,
                why_now=i.why_now if _may_stand_there(i, told.values(), names, today) else "",
                hidden=privacy.hidden_in(sent, (i.title, i.occasion, i.why_now), [i.day]),
            )
            for i in ideas
        )
    for word in sheet.new_words(sent):
        try:
            memory.propose(conn, Word(word), created_by=None, private=False, health=False, now=now)
        except memory.EntryError:
            continue
    added = sum(len(v) != 1 for v in verdicts.values())
    return Judged(None, prepare, ideas, tuple(away), (), added, block.events, ignored, dropped, leads, connections)


MAX_CONNECTIONS: Final = 3
MAX_CONNECTION: Final = 220  # characters
MAX_ASKED: Final = 120  # characters of its question
_CLOCK: Final = re.compile(r"(?<![0-9:.])([0-9]{1,2})(?:[:.]([0-9]{2}))?\s?Uhr\b")


def _has_no_new_time(text: str, given: Iterable[str], today: date) -> bool:
    """Every day and every time of day in a text of Claude stands in what Claude was given."""

    def clocks(one: str) -> set[tuple[int, int]]:
        return {(int(hour), int(minute or 0)) for hour, minute in _CLOCK.findall(one)}

    given = tuple(given)
    return days_in(text, today) <= {day for one in given for day in days_in(one, today)} and clocks(text) <= {
        clock for one in given for clock in clocks(one)
    }


# What is left of a time once every "19:30 Uhr" and every "4.2." is taken out: "um halb acht", "bis 19:15", "am zwölften
# Februar", "am 5/2", "in drei Tagen". moss cannot compare it with what Claude was told. "Morgen" is wrong as well: the
# text is read on another day than it is written. As `_fold` writes it.
_OTHER_TIME: Final = re.compile(
    rf"\b(?:uhr|halb|viertel|dreiviertel)\b|[0-9] [:/] [0-9]|\b(?:um|gegen|ab|bis|vor|nach) (?:[0-9]+|{_NUMBER})\b"
    r"|\b(?:erst|zweit|dritt|viert|fuenft|sechst|siebt|acht|neunt|zehnt|elft|zwoelft|\w+zehnt)en\b"
    r"|(?:zwanz|dreiss)igsten\b"
    r"|\b[0-9]{1,2} \. \w|\b(?:vor|ueber)?(?:heute|gestern|morgen)\b"
    rf"|\bin (?:[0-9]+|{_NUMBER}|ein(?:em|er|igen)?|paar|wenigen|ein paar) (?:tag|woche|monat|stunde|minute)"
)
_A_WEEKDAY: Final = re.compile(r"\b(?:(mon|diens|donners|frei|sams|sonn)tag|(mittwoch|sonnabend))")
_WEEKDAY_ENDS: Final = re.compile(
    r"\b(?:(mo|di|mi|do|fr|sa|so)(?: \.)?|(mon|diens|donners|frei|sams|sonn)tag|(mittwoch|sonnabend))"
    r"(?: ,)?(?: de[nm])?$"
)
_WEEKDAY_NUMBERS: Final = {
    "mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6,
    "mon": 0, "diens": 1, "mittwoch": 2, "donners": 3, "frei": 4, "sams": 5, "sonnabend": 5, "sonn": 6,
}  # fmt: skip


def _weekday(found: re.Match[str]) -> int:
    return _WEEKDAY_NUMBERS[next(filter(None, found.groups()))]


def _folded(text: str) -> str:
    return " ".join(map(_fold, _tokens(text)))


def _has_only_told_times(text: str, about: Collection[str], given: Iterable[str], today: date) -> bool:
    """Every time in a text of Claude is one it was told, in a form that can be compared.

    `about`: the texts it speaks of, `given`: all of the request. A weekday has to be that of a day in `about` or in the
    text itself, and right before a date that of the date. A deadline may only be called one if such a text does.
    """
    if not _has_no_new_time(text, given, today) or _OTHER_TIME.search(_folded(_DATE.sub(" ", _CLOCK.sub(" ", text)))):
        return False
    days = set(days_in(text, today))
    for one in about:
        named = sorted(days_in(one, today))
        days |= {*named}
        if len(named) == 2 and " bis " in one:  # a period has every day between them
            days |= {named[0] + timedelta(days=n) for n in range(min((named[1] - named[0]).days, 7))}
    if not {_weekday(m) for m in _A_WEEKDAY.finditer(_folded(text))} <= {day.weekday() for day in days}:
        return False
    for m in _DATE.finditer(text):
        before, on = _WEEKDAY_ENDS.search(_folded(text[: m.start()])), days_in(f"am {m[0]}", today)
        if before and {day.weekday() for day in on} != {_weekday(before)}:
            return False
    told = " ".join(about).casefold()
    return all(m[0].casefold() in told for m in _DEADLINE.finditer(text))


# moss speaks here in its own voice, and what is in a calendar may come from strangers. So a text that asks for an
# answer to moss, or has a number to call, an address, an account or a password, is not shown.
_ORDERS: Final = re.compile(
    r"\bmoss\b|\bantworte[tn]?\b|@"
    r"|\b(?:ja|nein|ok|passt|erledigt|dazu|denk\w*|fertig|folgetermin|gemeinsam|ich|loesch\w*|notiz|plane|streich\w*"
    r"|verschieb\w*|vorbereiten|zeig\w*) (?:\w+ )?[0-9]|\b[0-9]+ (?:ja|nein|ok|erledigt)\b"
    r"|passwor|kennwor|zugangs|\b(?:pin|tan|iban|bic)\b|\bkonto|bankdaten|bankverbindung"
    r"|(?:strasse|str|weg|platz|allee|gasse|ring|ufer|damm)(?: \.)? [0-9]"
)
_LONG_NUMBER: Final = re.compile(r"[0-9](?:[ /-]*[0-9]){4}")


def _asks_for_something(text: str) -> bool:
    rest = _DATE.sub(" ; ", _CLOCK.sub(" ; ", text))
    return _ORDERS.search(_folded(rest)) is not None or _LONG_NUMBER.search(rest) is not None


def _may_be_said(
    parts: Sequence[str], about: Collection[str], given: Iterable[str], names: Sequence[Name], today: date
) -> bool:
    """May both parents read this text of Claude without a yes? The one check for a connection and for the reason of an
    idea: no time that was not told, nothing that asks for something, no health, no present, no parent's own day."""
    text = " ".join(parts)
    return (
        _has_only_told_times(text, about, given, today)
        and not _asks_for_something(text)
        and not _is_health(names, *parts)
        and not _tells_a_secret(parts, names)
    )


def _may_stand_there(idea: Idea, given: Collection[str], names: Sequence[Name], today: date) -> bool:
    """May the reason stand beside the title? Of a present only the giver reads it."""
    if idea.gift is not None:
        return _has_only_told_times(idea.why_now, given, given, today) and not _asks_for_something(idea.why_now)
    return _may_be_said([idea.why_now], given, given, names, today) and not _tells_a_secret(
        [idea.title, idea.occasion, idea.why_now], names
    )


def is_current(conn: sqlite3.Connection, connection: Connection) -> bool:
    """Does everything it is about still stand there as it did? A step that is done since then is enough for a no, and
    so are other days of an absence or somebody who takes care now."""

    def stands(one: Source) -> bool:
        if isinstance(one, keep.Absence):  # not whether the other parent has read of it
            now = keep.absences(conn, memory.SHARED, one.first_on, one.last_on)
            return any((a.number, a.first_on, a.last_on) == (one.number, one.first_on, one.last_on) for a in now)
        if isinstance(one, keep.Closure):
            return one in keep.closures(conn, memory.SHARED, one.last_on)
        return memory.entry(conn, memory.SHARED, one.id) == one

    try:
        return all(map(stands, connection.sources))
    except ValueError, TypeError:
        return False


def read_connections(
    back: Mapping[str, Any], given: Mapping[int, str], names: Sequence[Name], today: date
) -> tuple[Connection, ...]:
    """What belongs together in an answer of "wochenausblick", as far as both parents may read it without a yes.

    `given`: the numbered texts Claude had, before the filter; both parents know each of them. As in `read_points` the
    code judges the text itself and not only what Claude says of it: nothing about a present for a parent or on a
    parent's own day, neither in it nor in the texts it cites, and the rest stands in `_may_be_said`. What does not
    pass falls away, and nobody is told.
    """
    kept: dict[str, Connection] = {}
    for raw in back["zusammenhaenge"]:
        text, asked = _stored(raw["text"], MAX_CONNECTION), _stored(raw["frage"] or "", MAX_ASKED)
        numbers = set(raw["nummern"])
        if text is None or len(numbers) < 2 or not numbers <= given.keys():
            continue
        if raw["frage"] and (asked is None or not asked.endswith("?")):
            continue
        parts = [text, *([asked] if asked else [])]
        if not _may_be_said(parts, [given[number] for number in numbers], given.values(), names, today):
            continue
        if claimed_gift(parts, names, raw[_GIFT_FIELD], day=parts) is not None:
            continue
        if any(_tells_a_secret([given[number]], names) for number in numbers):
            continue
        kept.setdefault(text.casefold(), Connection(text, asked or None, tuple(sorted(numbers))))
    return tuple(kept.values())[:MAX_CONNECTIONS]


def _tells_a_secret(texts: Sequence[str], names: Sequence[Name]) -> bool:
    """Is it about a present that a parent may get, or about a parent's own day? Only for the second a feast that
    belongs to nobody, such as the Sommerfest, does not count."""
    reader = Reader(names)
    read = reader.read(*texts).without_common_feasts()
    return gift_for(texts, names) is not None or _whose_day(reader, [read]) is not None


def _lead(pick: Pick, judged: Sequence[Judged], today: date | None) -> int:
    """How soon somebody has to begin. For a birthday the code knows, and for an idea, the distance says it."""
    said = [one.leads[pick] for one in judged if isinstance(pick, Event) and pick in one.leads]
    if said or today is None:
        return min(said, default=SOON)
    if any(pick in one.prepare for one in judged):
        return SOON
    weeks = (pick.day - today).days / 7
    return 0 if weeks <= 3 else SOON if weeks <= 5 else SOON + 1


def choose(conn: sqlite3.Connection, week: Week, judged: Sequence[Judged]) -> Choice:
    """The three things that are thought through this week, and all others with their reason. First comes what has to
    begin first, an idea behind the dates that have to begin as soon, and then the next day. An idea that only one
    parent may read gets a place only if nothing else needs it: else the other one would see that a date has no plan.

    An entry that no call was about is among them too: the caller may stop early.
    """
    try:
        names: Sequence[Name] = family.for_filter(conn, memory.SHARED)[0]
    except ValueError:
        names = ()
    rest = [*week.rest, *(left for one in judged for left in one.rest)]
    done = {event for one in judged for event in one.events}
    rest += [_leftover(conn, e, "unjudged", names) for block in week.blocks for e in block.events if e not in done]
    found: list[Pick] = [*week.birthdays]
    for one in judged:
        found += [*one.prepare, *one.ideas]
    picks: list[Pick] = []

    def turn(pick: Pick) -> tuple[bool, int, bool, date]:
        is_idea = isinstance(pick, Idea)
        return isinstance(pick, Idea) and pick.gift is not None, _lead(pick, judged, week.today), is_idea, pick.day

    for pick in sorted(found, key=turn):
        if _needs_giver(conn, pick, names):
            rest.append(_leftover(conn, pick, "whom", names))
        elif len(picks) < MAX_PICKS:
            picks.append(pick)
        else:
            rest.append(_leftover(conn, pick, "no_room", names))
    return Choice(tuple(picks), tuple(rest))


def _needs_giver(conn: sqlite3.Connection, pick: Pick, names: Sequence[Name]) -> bool:
    """A present for a parent, or a parent's birthday, and moss does not know which member the other parent is."""
    if isinstance(pick, Idea):
        return pick.gift is not None and not _givers(conn, pick.gift, names)
    whose = [n for n in Reader(names).parents if _has_birthday(pick.title, n)]
    return any(not _givers(conn, (n,), names) for n in whose)


def _not_thought(
    conn: sqlite3.Connection, door: claude.Door | None, pick: Pick, calendar: Sequence[CalendarEntry], now: int
) -> Result:
    return Result("memory", leftover=_leftover(conn, pick, "unjudged", ()))


@_if_damaged(_not_thought)
def think_pick(
    conn: sqlite3.Connection,
    door: claude.Door | None,
    pick: Pick,
    calendar: Sequence[CalendarEntry],
    now: int,
) -> Result:
    """Think one pick through and store the plan as a proposal of moss. One call.

    Without a plan the result has the `leftover` for the briefing. A plan that came in the meantime is not made twice.
    """
    today = _today(now)
    if pick.day < today:
        return Result("over")
    try:
        sheet = _open_sheet(conn, "durchdenken", None, calendar, now)
    except ValueError:
        return _not_thought(conn, door, pick, calendar, now)
    names = sheet.names

    def without(cause: Cause, dropped_gifts: int = 0, is_secret: bool = False) -> Result:
        reason: Reason = "health" if cause == "health" else "whom" if cause == "whom" else "unjudged"
        left = _leftover(conn, pick, reason, names)
        return Result(cause, dropped_gifts=dropped_gifts, leftover=left, is_secret=is_secret)

    views = _views(conn, now)
    if _is_there(conn, pick, views, names):
        return Result("nothing")

    def is_itself(event: Event) -> bool:
        return isinstance(pick, Event) and (event.title, event.day) == (pick.title, pick.day)

    if isinstance(pick, Event):
        subject = Subject("outlook", pick.day, pick.last_day, pick.title)
        birthday = _birthday_field([pick.title], pick.day, names, today)
        # its time may have changed since it was judged
        times = [e.at for e in _coming(calendar, names, today) if is_itself(e)]
        text = sheet.event(SUBJECT, replace(pick, at=times[0]) if times else pick)
        is_shown = _has_day(text, pick)
    else:  # its day is one of Claude, so it is no deadline and never the day of a birthday
        subject = Subject("outlook", occasion=pick.occasion, title=pick.title)
        birthday = _birthday_field([pick.title, pick.occasion], None, names, today)
        text = sheet.dated(SUBJECT, pick.title, pick.day)
        is_shown = text.endswith(day_text(pick.day))
    if not is_shown:
        sheet.hide(pick.title, pick.day, pick.last_day if isinstance(pick, Event) else None)
    is_typed = isinstance(pick, Event)
    sheet.add(
        _Written(text, hidden=() if isinstance(pick, Event) else pick.hidden, said=pick.title if is_typed else "")
    )
    source = _last_note(_plans(conn, memory.SHARED, now), pick.title, today)
    note = _add_note(sheet, source)
    subject = replace(subject, note=note)
    sheet.add(known_sentence(subject))
    learned = _add_last_time(sheet, conn, [pick.title] if isinstance(pick, Event) else [pick.title, pick.occasion])
    _add_family(
        sheet,
        conn,
        calendar,
        now,
        without_note=source.id if source and note else None,
        itself=is_itself,
        days=(pick.day, (pick.last_day if isinstance(pick, Event) else None) or pick.day) if is_shown else None,
    )
    back = sheet.send(door, birthday)
    if isinstance(back, str):
        return without(back)
    raw = (
        back[1]
        if isinstance(pick, Event)
        else _with_known_days(back[1], pick.day, is_shown, {}, lambda _: None, (), today)
    )
    is_told, invented = is_shown or birthday is not None, _invented_day(sheet, raw)
    thought = read_plan(raw, subject, names, today, is_told=is_told, invented=invented)
    if thought is None:
        return without("answer")
    thought = _with_lead(conn, thought, today)
    if isinstance(pick, Idea):  # under its own title, so that next Sunday it is found again; a present stays one
        thought = replace(thought, plan=replace(thought.plan, title=pick.title))
        if pick.gift is not None:
            thought = replace(thought, gift=pick.gift if thought.gift in (None, pick.gift) else UNCLEAR)

    views = _views(conn, now)  # another run may have stored it while Claude was thinking
    if _is_there(conn, pick, views, names):
        return Result("nothing")

    def has(giver: int, content: Plan) -> bool:  # only now it is known what is private, and to whom
        new = pick if thought.gift is not None else Event(content.target_on, content.end_on, content.title)
        return _is_planned(new, views[giver], names)

    with memory._transaction(conn):
        result = _store_plan(
            conn,
            thought,
            writer=None,
            private_to=None,
            old=None,
            names=names,
            texts=(),
            own=(),
            words=(),
            now=now,
            has=has,
        )
        _mark_plans(conn, sheet, back, result)
        _mark_last_time(conn, result, learned, False)
    return (
        result if result.cause in (None, "nothing") else without(result.cause, result.dropped_gifts, result.is_secret)
    )


# ---- the far view ----------------------------------------------------------------------------------------------------
# Twice a year up to five questions about the next 18 months. Both parents read every one of them, so what only one may
# know is not made private here: it is left away, and nobody is told.

MAX_POINTS: Final = 5
MAX_POINT: Final = 170  # characters: with its number and its month it fits into one line of the briefing
FAR_MONTHS: Final = 18
Point = tuple[str, date | None]  # the question, and the first day of the month in which moss may ask it again

_YEAR_AND_MONTH: Final = re.compile(r"(20[0-9]{2})-(0[1-9]|1[0-2])")
_SENTENCE_END: Final = re.compile(rf"(?<=[.!?])\s+(?!(?:{_MONTH})(?![^\W\d_]))", re.IGNORECASE)  # not "am 15. März"
_DEADLINE: Final = re.compile(
    r"\bende[nt]\b|\bläuft\b.*\bab\b|\bablaufen\b|\babläuft\b|frist(?!ig)|stichtag|spätestens|\bbis zum\b|gültig"
    r"|(?:anmelde|einsende)schluss",  # "bis März" is a time and stands in `_WHEN`
    re.IGNORECASE,
)
_WHEN: Final = re.compile(
    rf"\b(?:{_MONTH}|(?:mon|diens|donners|frei|sams|sonn)tag|mittwoch|20[0-9]{{2}}|am [0-9]{{1,2}}|kw [0-9]{{1,2}}"
    r"|frühling|frühjahr|sommer|herbst|winter|fasching|karneval|ostern|pfingsten|advent|nikolaus|weihnachten|silvester"
    r"|nächste[nr]? (?:woche|monat))(?![^\W_])",
    re.IGNORECASE,
)
_CLAIM: Final = re.compile(  # the sentence says something, also if it ends with "?": "Die Anmeldung endet, wer geht?"
    r"\b(?:dass|daran)\b|\bwusstet ihr\b|^(?:der|die|das|ihr|nur|(?:ab|am|bis|im|in)(?! (?:wann|welche)))\b",
    re.IGNORECASE,
)


@_if_damaged(lambda *_: "memory")
def far_view(
    conn: sqlite3.Connection, door: claude.Door | None, calendar: Sequence[CalendarEntry], now: int
) -> tuple[Point, ...] | Cause:
    """Ask Claude, once, and give what both parents may read, or why there is no answer. Nothing is stored."""
    today = _today(now)
    try:
        sheet = _open_sheet(conn, "weitblick", None, calendar, now)
    except ValueError:
        return "memory"
    next_ones = {_key(event.title) for event in _coming(calendar, sheet.names, today)[:MAX_EVENTS]}
    _add_family(sheet, conn, [one for one in calendar if _key(one.title) in next_ones], now)
    back = sheet.send(door)
    if isinstance(back, str):
        return back
    sent, answer = back
    return read_points(answer, [sheet.pieces[position].text for position in sent.kept], sheet.names, today)


def read_points(back: Mapping[str, Any], given: Sequence[str], names: Sequence[Name], today: date) -> tuple[Point, ...]:
    """The points of an answer of "weitblick" that stay. `given`: the texts Claude had, before the filter."""
    days = frozenset(day for text in given for day in days_in(text, today))
    kept: dict[str, Point] = {}
    for raw in back["punkte"]:
        text, month = _stored(raw["text"], MAX_POINT), _far_month(raw["monat"], today)
        if text is None or not text.endswith("?") or (month is None and raw["monat"] is not None):
            continue
        if not days_in(text, today) <= days or any(map(_states_a_time, _SENTENCE_END.split(text))):
            continue
        if _is_health(names, text) or _is_for_a_parent(text, names, raw[_GIFT_FIELD]):
            continue
        kept.setdefault(text.casefold(), (text, None if month == today.replace(day=1) else month))
    return tuple(kept.values())[:MAX_POINTS]


def _far_month(text: str | None, today: date) -> date | None:
    found = _YEAR_AND_MONTH.fullmatch(text or "")
    if found is None:
        return None
    year, month = int(found[1]), int(found[2])
    ahead = (year - today.year) * 12 + month - today.month
    return date(year, month, 1) if 0 <= ahead <= FAR_MONTHS else None


def _states_a_time(sentence: str) -> bool:
    """moss knows no deadline, and Claude makes them up. So nothing is said about a time, it is only asked."""
    is_said = not sentence.endswith("?") or _CLAIM.search(sentence) is not None
    return is_said and (_DEADLINE.search(sentence) or _WHEN.search(sentence)) is not None


def _is_for_a_parent(text: str, names: Sequence[Name], claim: str) -> bool:
    """Can it be about a present or a surprise for a parent? Whatever names a parent or a parent's own day can."""
    if claimed_gift([text], names, claim) is not None or gift_for([text], names) is not None:
        return True
    reader = Reader(names)
    read = reader.read(text, letter=True)  # as in a letter "bei euch" is no parent
    return "P" in read.kinds or _whose_day(reader, [read]) is not None


# ---- writing one text ------------------------------------------------------------------------------------------------

MAX_WRITTEN: Final = 2000  # characters, the text and its gaps each


@dataclass(frozen=True, repr=False)
class Prepared:
    """A text or a list a parent has asked for, and what is missing in it. It is shown and never stored."""

    cause: Cause | None = None
    text: str = ""
    gaps: tuple[str, ...] = ()


_PART: Final = re.compile(r"(\s*[,;]\s*|\s*\.(?:\s+|$)|\s+und\s+)")
_COUNT: Final = re.compile(  # "8 kinder", "sind jetzt 7 kinder", not "2 kinder sind vegetarier"
    r"(?:(?:es|wir) )?(?:(?:sind|werden|kommen) )?(?:(?:es|wir|jetzt|nun|doch|nur|nur noch|insgesamt|dann|also) )*"
    r"(?:\d{1,3}|zwei|drei|vier|fuenf|sechs|sieben|acht|neun|zehn|elf|zwoelf) "
    r"(?P<whom>kinder|gaeste|personen|leute|erwachsene)(?: (?:sind|werden|kommen|es|wir|jetzt|nun|doch|nur|insgesamt))*"
)
_ASKS_COUNT: Final = re.compile(
    r"wie viele (?P<whom>kinder|gaeste|personen|leute|erwachsene)(?: (?:denn|insgesamt|genau|etwa))*"
    r"(?: (?:kommen|sind es|werden es|sind eingeladen))?(?: zu[mr] \w+)?\s*\??"
)
_CORRECTS: Final = re.compile(r"\b(?:jetzt|doch|nur noch|insgesamt)\b")


def _newest_counts(pairs: Sequence[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """The answers for a draft, in their order, without a number of guests that a later one corrects: after "8 kinder,
    bei uns" and "sind jetzt 7 kinder", "bei uns" is left of the first. Only an answer to no question corrects, and only
    if it says so or is nothing but the number. In doubt all stay: "8 kinder", then "2 kinder, vegetarisch"."""
    corrected: set[str] = set()
    kept = []
    for question, answer in reversed(pairs):
        parts = _PART.split(answer)  # the texts, and between them what separates them
        texts = [_fold(part.strip()) for part in parts[::2]]
        asked = None if question is None else _ASKS_COUNT.fullmatch(_fold(question.strip()))
        if asked is not None and _COUNT.fullmatch(f"{texts[0]} {asked['whom']}"):  # "8" says enough there
            texts[0] += f" {asked['whom']}"
        whom = [None if (m := _COUNT.fullmatch(one)) is None else m["whom"] for one in texts]
        is_about_all = question is None or asked is not None
        gone = {n for n, one in enumerate(whom) if one in corrected and is_about_all}
        if gone:
            left = [part + "".join(parts[2 * n + 1 : 2 * n + 2]) for n, part in enumerate(parts[::2]) if n not in gone]
            answer = "".join(left).strip(" ,;").removesuffix(" und")
        if question is None:
            corrected |= {
                one
                for one, text in zip(whom, texts, strict=True)
                if one is not None and (len(texts) == 1 or _CORRECTS.search(text) is not None)
            }
        if answer:
            kept.append((question, answer))
    return kept[::-1]


def _add_answers(
    sheet: _Sheet, conn: sqlite3.Connection, entry: Entry, waiting: Mapping[int, Sequence[Reply]], now: int
) -> None:
    """What the parents have said to this plan and to what extends it, each with its question. The filter looks at each
    one alone: what may not leave is missing, and the draft is written without it."""
    running = _running(conn, entry, memory.SHARED, now)
    numbers = [e.id for e in running.entries] if running else [entry.id]
    new = [(None, one) if isinstance(one, str) else one for n in numbers for one in waiting.get(n, ())]
    again = {question for question, _ in new if question is not None}  # the later answer counts
    stored = keep.answers(conn, memory.SHARED)
    old = [(one.question, one.text) for n in numbers for one in stored.get(n, ()) if one.question not in again]
    for question, text in _newest_counts([*old, *new]):
        sheet.hide_days_of(text)
        asked = () if question is None else (QUESTION + ":", replace(sheet.beside(numbers, question), said=""))
        sheet.add_known(*asked, ANSWER + ":", sheet.beside(numbers, text))


@_if_damaged(lambda *_, **__: Prepared("memory"))
def prepare(
    conn: sqlite3.Connection,
    door: claude.Door | None,
    number: int,
    order: str,
    *,
    asked_by: int,
    now: int,
    announce: Announce = None,
    waiting: Mapping[int, Sequence[Reply]] = MappingProxyType({}),
) -> Prepared:
    """Write what a parent has explicitly asked for, with the title, the day and the steps of a shared plan. One call.

    With what the parents have answered to it, and with what still waits for `fertig` of the one who asks (`waiting`, by
    the number of the plan). What waits of the other parent is not here, and nobody is told of it.

    Only the text is made: nothing is sent, ordered or stored. For a private plan or a check-up nothing leaves.
    """
    today = _today(now)
    entry = _entry(conn, asked_by, number)
    if entry is None or not isinstance(plan := entry.content, Plan):
        return Prepared("unknown")
    if entry.private:
        return Prepared("private")
    if plan.kind == "checkup":
        return Prepared("health")
    if entry.health:
        return Prepared(_why_marked(conn, asked_by, entry))
    if not _can_change(entry, today, now):
        return Prepared("over")
    try:
        calendar = shared_calendar(conn, today)
        sheet = _open_sheet(conn, "vorbereiten", None, calendar, now)
    except ValueError:
        return Prepared("memory")
    if _is_health(sheet.names, *plan_texts(PROPOSED, plan), order):
        return Prepared("health")
    sheet.hide_days_of(order)
    begins = _begin(calendar, plan.target_on, plan.title, plan.occasion)
    title = sheet.with_hidden_day(SUBJECT, plan.title, plan.target_on, plan.end_on, begins)
    sheet.add(sheet.written(number, plan.title, title), *_steps(sheet, number, plan))
    _add_answers(sheet, conn, entry, waiting, now)
    sheet.add(ORDER + ":", sheet.beside([number], order))
    back = sheet.send(door, announce=announce)
    if isinstance(back, str):
        return Prepared(back)
    text = back[1]["text"]
    gaps = tuple(gap for gap in back[1]["luecken"] if gap)
    if not 0 < len(text) <= MAX_WRITTEN or len("\n".join(gaps)) > MAX_WRITTEN:
        return Prepared("answer")
    return Prepared(None, text, gaps)
