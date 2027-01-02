"""Code parser for simple German reminder sentences (part 1c-1).

Pure functions: no clock, no I/O. ``now`` is a parameter. It never guesses:
any word of the time part that the grammar does not fully consume makes the
result ``Unclear("time")``. Where a phrase has two readings it is a question, never an offer, and an offer is
never in the past.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

from moss import state
from moss.visible import text_ok

Missing = Literal["time", "text"]

TZ: Final = ZoneInfo("Europe/Berlin")
SNOOZE_DEFAULT_SECONDS: Final = 1800
SNOOZE_MIN_SECONDS: Final = 300
SNOOZE_MAX_SECONDS: Final = 86400
MAX_WHEN: Final = 64
MAX_SNOOZE_REST: Final = 24
MAX_SNOOZE_TEXT: Final = 64  # a snooze sentence is short; a longer raw text is cut before NFKC can inflate it
MAX_YEAR_AHEAD: Final = 5
_PAST_SLIP_DAYS: Final = 28  # a date without a year that passed less than this many days ago may be a slip: ask


@dataclass(frozen=True)
class Unclear:
    missing: Missing


@dataclass(frozen=True)
class Proposal:
    at: datetime
    text: str


_TRIGGER: Final = re.compile(
    r"(?:bitte,?\s+)?(?:erinnere\s+mich|erinner\s+mich|erinnerung)(?:[,:]\s*|\s+|\Z)", re.IGNORECASE
)
_CONNECTOR: Final = re.compile(r"(?:^|\s)(?:daran,?\s+dass|dass|an)(?:\s|\Z)", re.IGNORECASE)

_WEEKDAYS: Final = ("montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag")
# the day words and their distance in days; the past ones are read and then never an offer (their date is not ahead)
_DAY_OFFSET: Final = {"heute": 0, "morgen": 1, "übermorgen": 2, "uebermorgen": 2, "gestern": -1, "vorgestern": -2}
# the words of a time of day; only the first three groups ever become a time (see `_hour_in`, `_default_clock`)
_MORNING: Final = ("früh", "frueh", "morgens")
_AFTERNOON: Final = ("nachmittag", "nachmittags")
_EVENING: Final = ("abend", "abends")
_NO_CLOCK: Final = ("vormittag", "vormittags", "mittag", "mittags", "nacht", "nachts")  # read, never made a time
_PARTS: Final = (*_MORNING, *_AFTERNOON, *_EVENING, *_NO_CLOCK)
_MONTHS: Final = (
    "januar",
    "februar",
    "märz",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "dezember",
)
_MONTH_ABBR: Final = ("jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez")
_MONTH_ALIAS: Final = {"maerz": 3, "sept": 9}
_MONTH_NUMBER: Final = {
    **{name: n for n, name in enumerate(_MONTHS, 1)},
    **{name: n for n, name in enumerate(_MONTH_ABBR, 1)},
    **_MONTH_ALIAS,
}
_NUMBER_OF: Final = {
    "eins": 1,
    "zwei": 2,
    "drei": 3,
    "vier": 4,
    "fünf": 5,
    "fuenf": 5,
    "sechs": 6,
    "sieben": 7,
    "acht": 8,
    "neun": 9,
    "zehn": 10,
    "elf": 11,
    "zwölf": 12,
    "zwoelf": 12,
}

_REL: Final = re.compile(
    r"in (?:(?P<n>[0-9]{1,3})|einer|einem) "
    r"(?:(?P<min>minute|minuten|min)|(?P<hour>stunde|stunden|std)|(?P<day>tag|tagen))",
    re.IGNORECASE,
)

# A weekday with the week it is in, in both orders: "Freitag in zwei Wochen", "nächste Woche am Freitag"
_WEEKS: Final = (
    r"(?:in ([0-9]{1,2}|eine[rm]|" + "|".join(_NUMBER_OF) + r") wochen?"
    r"|(?:(?:in )?der )?(über|ueber)?(?:nächste|naechste|kommende)[rn]? woche)"
)
_WEEKDAY_FAR: Final = re.compile(
    rf"\b(?:(?:am )?({'|'.join(_WEEKDAYS)}),? {_WEEKS}|{_WEEKS},? (?:am )?({'|'.join(_WEEKDAYS)}))\b", re.IGNORECASE
)

_LATER_WORDS: Final = frozenset({"später", "spaeter"})
_SNOOZE_UNIT: Final = re.compile(r"(?P<n>[0-9]+)\s*(?P<unit>[^0-9\s]\S*)")
_UNIT_ALIAS: Final = {"h": "stunden"}

_DAY_PART: Final = (
    "(?:(?P<word>" + "|".join(_DAY_OFFSET) + ")"
    "|(?:am )?(?P<weekday>" + "|".join(_WEEKDAYS) + ")"
    r"|(?:am )?(?P<d>[0-9]{1,2})\.(?P<m>[0-9]{1,2})(?:\.(?P<y>[0-9]{4})|\.)?"
    r"|(?:am )?(?P<dn>[0-9]{1,2})\. (?P<mon>"
    + "|".join(_MONTHS)
    + "|(?:"
    + "|".join((*_MONTH_ABBR, *_MONTH_ALIAS))
    + r")\.?)"
    r"(?: (?P<yn>[0-9]{4}))?)"
)
_PART: Final = "(?P<part>" + "|".join(_PARTS) + ")"
_TIME_PART: Final = (
    r"(?:(?P<um>um )?(?P<h>[0-9]{1,2})(?::(?P<mi>[0-9]{2}))?(?P<uhr> uhr)?"
    r"|(?P<hum>um )?halb (?P<half>[0-9]{1,2}|" + "|".join(_NUMBER_OF) + "))"
)


# Words of the grammar that a model piece may be cut next to without changing its time: they carry no time of their own
# (`um 8` and `8` are the same time; the day words, the units and the numbers carry the rest). Every other word of the
# grammar is a neighbour in `span_short`. One line per word; a word of the grammar not here is a neighbour.
_SPAN_NEUTRAL: Final = {
    "um": "`um 8` is `8`: only a connector",
    "uhr": "`8 Uhr` is `8`: only a unit mark of the clock number",
    "am": "`am Freitag` is `Freitag`: the weekday or the date is the neighbour",
    "in": "`in einer Stunde` is carried by the unit word and the number",
    "einer": "the article of `in einer Stunde`, a very common word; the unit word after it is the neighbour",
    "einem": "the article of `in einem Tag`, a very common word; the unit word after it is the neighbour",
}
# Words people write next to a clock time that the grammar refuses on purpose (residual R-1f-1): neighbours all the same
_REFUSED_TIME_WORDS: Final = ("viertel", "dreiviertel")
_LETTERS: Final = re.compile(r"[^\W\d_]{2,}")
_GROUP_NAME: Final = re.compile(r"\(\?P<\w+>")


def _day_words() -> frozenset[str]:
    """The words of the time language that a time piece must not be cut next to: every alphabetic word of the grammar
    (`_REL`, `_DAY_PART`, `_PART`, `_TIME_PART`: day words, weekdays, times of day, months, `halb`, spelled numbers,
    units) except the neutral ones, and the refused time words. Taken from the patterns, never listed again."""
    words: set[str] = set()
    for pattern in (_REL.pattern, _DAY_PART, _PART, _TIME_PART):
        words.update(_LETTERS.findall(_GROUP_NAME.sub("", pattern).lower()))
    return frozenset(words - _SPAN_NEUTRAL.keys() | set(_REFUSED_TIME_WORDS))


DAY_WORDS: Final = _day_words()


# Words of time the grammar does not read. `parse` never uses them: they only say that a sentence speaks of a time the
# code has not worked out. All in the form of `_time_form`. The day words of the grammar are taken from above.
_WEEKDAY: Final = "(?:" + "|".join(_WEEKDAYS) + ")"
_SPAN_OF_DAYS: Final = "(?:woche|monat|quartal|jahr|ferien|urlaub)"
_FEAST: Final = (
    "(?:oster|pfingst|weihnacht|silvester|neujahr|nikolaus|advent|karneval|fasching|fastnacht|himmelfahrt|"
    "fronleichnam|allerheiligen|halloween|heiligabend|dreikönig|reformation)"
)
_ENDING: Final = "(?:e|en|er|es|em|n|s)?"
_TENS: Final = "(?:zwanzig|(?:drei|vier|fünf|fuenf|sech|sieb|acht|neun)(?:zig|ssig)|hundert)"
_ORDINAL: Final = re.compile(
    "(?:.*und)?(?:erst|zweit|dritt|viert|fünft|fuenft|sechst|siebt|siebent|acht|neunt|(?:.*zehn|elf|zwölf|zwoelf)t|"
    ".*(?:zig|ssig)st)(?:e|en|er|es|em)"
)
_TIME_WHOLE: Final = re.compile(
    f"{_WEEKDAY}s?(?:{'|'.join(_PARTS)}|morgen)?s?|heut|{_SPAN_OF_DAYS}{_ENDING}|wochenende{_ENDING}|"
    f"{_FEAST}{_ENDING}|(?:.*und)?{_TENS}|(?:drei|vier|fünf|fuenf|sech|sieb|acht|neun)zehn"
)
_TIME_INSIDE: Final = re.compile(
    f"{_WEEKDAY}|{'|'.join(dict.fromkeys(p for p in (*_PARTS, 'morgen', 'heut')))}|{_SPAN_OF_DAYS}|"
    f"(?<!p)(?<!l){_FEAST}|{'|'.join(m for m in _MONTHS if len(m) > 3)}|{_TENS}|zehn|stunde|minute|sekunde|"
    "täglich|wöchentlich|monatlich|jährlich|nächst|kommend|folgend|jede|tag(?:e|en|es|s)?$"
)
# What stands right before a clock time and changes it: "kurz vor 8 Uhr", "ab 8 Uhr", "mo 8 Uhr"
_JUST_BEFORE: Final = frozenset(
    (
        "vor nach gegen ab bis seit kurz etwa ca circa zirka ungefähr rund spätestens frühestens mo di mi do fr sa so"
    ).split()
)
# A day in digits or as an abbreviation. "So" begins sentences and "sa" is no day, so the spelling counts. A number
# with a noun directly behind it is no day ("den 3 Kindern"); with a point that holds only for "der" and "dem" ("der 3.
# Klasse"), because "den 20. Oma anrufen" names a day. A month counts by itself.
_SHORT_DAY: Final = re.compile(
    r"\b(?:Mo|Di|Mi|Do|Fr|Sa|MO|DI|MI|DO|FR|SA)\b"
    r"|\b(?i:am|ab|bis|zum|vom)\W+(?:So|SO)\b"
    r"|\b(?i:am|zum|vom|bis)\W+\d+\b"
    r"|\b(?i:ab|den)\W+\d+\b(?!\s+[A-ZÄÖÜ])"
    r"|\b(?i:der|dem)\W+\d+\b(?!\.?\s+[A-ZÄÖÜ])"
    r"|\b\d{1,2}\.\d{1,2}\."
)


def _time_form(word: str) -> str:
    # the grammar reads a dotless or dotted capital I as an i (re.IGNORECASE)
    return unicodedata.normalize("NFKC", word).casefold().replace("ı", "i").replace("i̇", "i")


def is_time_word(word: str) -> bool:
    """A word of the grammar's time language or a number: it is about a time wherever it stands."""
    form = _time_form(word)
    return form in DAY_WORDS or any(c in "0123456789" for c in form)


def names_time(word: str) -> bool:
    """A time the grammar does not read, as a whole word: "Freitagabend", "Wochenende", "Ostern", not "Abendessen"."""
    return _TIME_WHOLE.fullmatch(_time_form(word)) is not None


def is_ordinal(word: str) -> bool:
    return _ORDINAL.fullmatch(_time_form(word)) is not None


def holds_time(word: str) -> bool:
    """A word that has a time in it, anywhere: compounds, "nächste", "Osterferien", "zwölften"."""
    return _TIME_INSIDE.search(_time_form(word)) is not None or names_time(word) or is_ordinal(word)


def shifts_time(word: str) -> bool:
    return _time_form(word) in _JUST_BEFORE


def short_days(text: str) -> list[tuple[int, int]]:
    """The places of the days in digits or as an abbreviation: "am 20.", "20.1.", "Sa", "bis So"."""
    return [found.span() for found in _SHORT_DAY.finditer(text)]


def names_day(text: str) -> bool:
    """Does a time the grammar has read say its day itself, or count from now? Else it is a bare clock time."""
    words = {_time_form(word) for word in _LETTERS.findall(text)}
    units = {"minute", "minuten", "min", "stunde", "stunden", "std", "tag", "tagen"}
    return not words.isdisjoint({*_DAY_OFFSET, *_WEEKDAYS, *_MONTH_NUMBER, *units}) or bool(re.search(r"\d\.", text))


def _named(pattern: str, suffix: str) -> str:
    """Give every group of ``pattern`` a unique name so one regex can hold DAY and TIME twice."""
    return re.sub(r"\(\?P<(\w+)>", lambda m: f"(?P<{m.group(1)}{suffix}>", pattern)


_DAY_TIME: Final = re.compile(_named(_DAY_PART, "_a") + " " + _named(_TIME_PART, "_b"), re.IGNORECASE)
_TIME_DAY: Final = re.compile(_named(_TIME_PART, "_a") + " " + _named(_DAY_PART, "_b"), re.IGNORECASE)
_TIME_ONLY: Final = re.compile(_TIME_PART, re.IGNORECASE)
_DAY_PART_TIME: Final = re.compile(
    _named(_DAY_PART, "_d") + " " + _named(_PART, "_p") + " " + _named(_TIME_PART, "_t"), re.IGNORECASE
)
_DAY_TIME_PART: Final = re.compile(
    _named(_DAY_PART, "_d") + " " + _named(_TIME_PART, "_t") + " " + _named(_PART, "_p"), re.IGNORECASE
)
_DAY_PART_ONLY: Final = re.compile(_named(_DAY_PART, "_d") + " " + _named(_PART, "_p"), re.IGNORECASE)
_PART_TIME: Final = re.compile(_named(_PART, "_p") + " " + _named(_TIME_PART, "_t"), re.IGNORECASE)
_TIME_PART_ONLY: Final = re.compile(_named(_TIME_PART, "_t") + " " + _named(_PART, "_p"), re.IGNORECASE)


def _ahead(at: datetime, now: datetime) -> bool:
    return at.timestamp() > now.timestamp()


def _wall(day: date, h: int, mi: int) -> datetime:
    """A wall time in TZ; a time inside the spring gap moves forward, an ambiguous one takes fold=0."""
    at = datetime.combine(day, time(h, mi), tzinfo=TZ)
    return datetime.fromtimestamp(at.timestamp(), TZ)


def _hour_in(part: str, h: int) -> int | None:
    """The hour (0-23) that the clock hour H means in a time of day, or None when H does not belong to it.

    Only the hours that cannot mean something else: a morning is 1-11, an afternoon 1-5 (+12) or 13-17, an evening
    5-11 (+12) or 17-23. Noon, midnight and the night are never guessed.
    """
    word = part.lower()
    if word in _MORNING:
        return h if 1 <= h <= 11 else None
    if word in _AFTERNOON:
        return h + 12 if 1 <= h <= 5 else h if 13 <= h <= 17 else None
    if word in _EVENING:
        return h + 12 if 5 <= h <= 11 else h if 17 <= h <= 23 else None
    return None


_TOMORROW_FROM_HOUR: Final = 4  # before this hour a bare `morgen` + part (default time) is Ask


def _small_hours(g: dict[str, Any], now: datetime) -> bool:
    """A day word of a later day (`morgen`, `übermorgen`: by offset), said before `_TOMORROW_FROM_HOUR`."""
    word = g["word_d"]
    return word is not None and _DAY_OFFSET[word.lower()] >= 1 and now.hour < _TOMORROW_FROM_HOUR


def _default_clock(part: str) -> tuple[int, int] | None:
    """The assumed time of a day word with a time of day and no clock time: `morgen früh`, `heute Abend`."""
    word = part.lower()
    if word in _MORNING:
        return 8, 0
    if word in _EVENING:
        return 18, 0
    return None


def _time_of(g: dict[str, Any], suffix: str, part: str | None = None) -> tuple[int, int] | None:
    """(hour, minute) of a TIME match, with the time of day it is said in (if any).

    H > 23 and MM > 59 are refused later by ``time()`` (a ValueError). `halb N` is (N-1):30 for N 2-12.
    """
    half = g[f"half{suffix}"]
    if half is not None:
        n = int(half) if half.isdigit() else _NUMBER_OF.get(half.lower())
        if n is None or not 2 <= n <= 12:
            return None
        h, minute = n - 1, 30
        if part is None and h < 5:
            return None  # 12-hour mix-up: halb drei is 02:30 or 14:30
    else:
        um, uhr, mi = g[f"um{suffix}"], g[f"uhr{suffix}"], g[f"mi{suffix}"]
        if um is None and uhr is None and mi is None:
            return None  # a bare number is never a time
        h = int(g[f"h{suffix}"])
        minute = int(mi) if mi is not None else 0
        if part is None and h <= 5 and mi is None and uhr is None:
            return None  # 12-hour mix-up
    if part is None:
        return h, minute
    hour = _hour_in(part, h)
    return None if hour is None else (hour, minute)


def _undated(d: int, m: int, h: int, mi: int, now: datetime) -> datetime | None:
    """A date without a year, the one rule for `d.m.` and a month name: the next such date, unless one has passed less
    than `_PAST_SLIP_DAYS` days ago (the sender may have slipped, this year or in the old year): then None."""
    today = now.date()
    this = _wall(date(now.year, m, d), h, mi)
    if _ahead(this, now):
        try:
            last = date(now.year - 1, m, d)
        except ValueError:  # 29 February of a year that has none
            return this
        return None if (today - last).days < _PAST_SLIP_DAYS else this
    if (today - date(now.year, m, d)).days < _PAST_SLIP_DAYS:
        return None
    return _wall(date(now.year + 1, m, d), h, mi)


def _day_date(g: dict[str, Any], suffix: str, h: int, mi: int, now: datetime) -> datetime | None:
    """The date-time of a DAY with a time of day, or None when it is not ahead / not a real date."""
    today = now.date()
    word, weekday = g[f"word{suffix}"], g[f"weekday{suffix}"]
    if word is not None:
        offset = _DAY_OFFSET.get(word.lower())
        if offset is None:
            return None
        at = _wall(today + timedelta(days=offset), h, mi)
    elif weekday is not None:
        delta = (_WEEKDAYS.index(weekday.lower()) - now.weekday()) % 7
        at = _wall(today + timedelta(days=delta), h, mi)
        if not _ahead(at, now):  # only on the weekday itself: a later date is always ahead
            at = _wall(today + timedelta(days=7), h, mi)
    else:
        if g[f"d{suffix}"] is not None:
            d, m, y = int(g[f"d{suffix}"]), int(g[f"m{suffix}"]), g[f"y{suffix}"]
        else:
            d, y = int(g[f"dn{suffix}"]), g[f"yn{suffix}"]
            m = _MONTH_NUMBER.get(g[f"mon{suffix}"].lower().removesuffix("."))
            if m is None:
                return None
        if y is not None:
            if int(y) > now.year + MAX_YEAR_AHEAD:  # a past year is refused by the "ahead" check below
                return None
            at = _wall(date(int(y), m, d), h, mi)
        else:
            undated = _undated(d, m, h, mi, now)
            if undated is None:
                return None
            at = undated
    return at if _ahead(at, now) else None


def weekday_far(text: str, today: date) -> tuple[date, ...]:
    """The days that a weekday with its week may mean, () if the text is anything else.

    It is one day while the weekday is still ahead in this week. On a Saturday "Freitag in einer Woche" may be the
    Friday of next week or the one after it: then both come back. "nächste Woche" is always the next one of the
    calendar."""
    found = _WEEKDAY_FAR.fullmatch(text)
    if found is None:
        return ()
    count, name = found[2] or found[4], found[1] or found[6]
    weeks = (
        (2 if found[3] or found[5] else 1)
        if count is None
        else int(count)
        if count.isdecimal()
        else _NUMBER_OF.get(count.lower(), 1)
    )
    away = _WEEKDAYS.index(name.lower()) - today.weekday()
    if weeks < 1:
        return ()
    in_week = today + timedelta(days=away + 7 * weeks)
    return (in_week, in_week + timedelta(days=7)) if count is not None and away < 0 else (in_week,)


def _in_its_week(s: str, now: datetime) -> str | None:
    """The same words with a date for the weekday and its week; None if they may mean two days."""
    found = _WEEKDAY_FAR.search(s)
    if found is None:
        return s
    days = weekday_far(found[0], now.date())
    return f"{s[: found.start()]}{days[0]:%d.%m.%Y}{s[found.end() :]}" if len(days) == 1 else None


def _build(s: str, now: datetime, default_clock: bool = True) -> datetime | None:
    dated = _in_its_week(s, now)
    if dated is None:
        return None
    s = dated
    rel = _REL.fullmatch(s)
    if rel is not None:
        n = int(rel["n"]) if rel["n"] is not None else 1  # at most 999 (three digits); 0 is refused below
        if rel["day"] is not None:
            at = _wall(now.date() + timedelta(days=n), now.hour, now.minute)
        else:
            seconds = n * 60 if rel["min"] is not None else n * 3600
            at = datetime.fromtimestamp(now.timestamp() + seconds, TZ).replace(second=0, microsecond=0)
        return at if _ahead(at, now) else None
    m = _DAY_TIME.fullmatch(s)
    if m is not None:
        g = m.groupdict()
        t = _time_of(g, "_b")
        return None if t is None else _day_date(g, "_a", *t, now)
    m = _TIME_DAY.fullmatch(s)
    if m is not None:
        g = m.groupdict()
        t = _time_of(g, "_a")
        return None if t is None else _day_date(g, "_b", *t, now)
    m = _TIME_ONLY.fullmatch(s)
    if m is not None:
        t = _time_of(m.groupdict(), "")
        return None if t is None else _next_clock(t, now)
    return _build_part(s, now, default_clock)


def _next_clock(t: tuple[int, int], now: datetime) -> datetime:
    """A time without a day: today when it is ahead, else the same time tomorrow."""
    at = _wall(now.date(), *t)
    if not _ahead(at, now):
        at = _wall(now.date() + timedelta(days=1), *t)
    return at


def _build_part(s: str, now: datetime, default_clock: bool = True) -> datetime | None:
    """The shapes with a time of day (früh, abends, ...): day + part + time, day + time + part, day + part (the
    default time of the part, only for heute/morgen/übermorgen and only when `default_clock`), and part + time or
    time + part without a day."""
    for shape in (_DAY_PART_TIME, _DAY_TIME_PART):
        m = shape.fullmatch(s)
        if m is not None:
            g = m.groupdict()
            if g["part_p"].lower() in _MORNING and _small_hours(g, now):
                return None  # `morgen früh 7 Uhr` at 02:00: tomorrow or this morning? Ask
            t = _time_of(g, "_t", g["part_p"])
            return None if t is None else _day_date(g, "_d", *t, now)
    m = _DAY_PART_ONLY.fullmatch(s)
    if m is not None:
        g = m.groupdict()
        t = _default_clock(g["part_p"]) if default_clock and g["word_d"] is not None else None
        if t is not None and _small_hours(g, now):
            t = None  # "morgen früh" in the small hours: tomorrow or this morning? Ask
        return None if t is None else _day_date(g, "_d", *t, now)
    for shape in (_PART_TIME, _TIME_PART_ONLY):
        m = shape.fullmatch(s)
        if m is not None:
            g = m.groupdict()
            t = _time_of(g, "_t", g["part_p"])
            return None if t is None else _next_clock(t, now)
    return None


def parse_when(when: str, now: datetime, default_clock: bool = True) -> datetime | Unclear:
    """Parse the time part of a reminder. ``Unclear("time")`` for anything the grammar does not fully consume.

    `default_clock` False: a day + part of day without a clock time (``morgen früh``) is Unclear instead of the
    default time. The model path passes False: a piece the model cut out never gets a time the code did not read."""
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    unclear = Unclear("time")
    try:
        now = now.astimezone(TZ)
    except OverflowError:
        return unclear
    if len(when) > MAX_WHEN:
        return unclear
    s = " ".join(unicodedata.normalize("NFKC", when).split())
    try:
        at = _build(s, now, default_clock)
    except ValueError, OverflowError:
        return unclear
    return unclear if at is None else at


def proposal_of(at: datetime, text: str) -> Proposal | Unclear:
    """The one place that shapes a reminder text: one end mark `.` or `!` is cut, the ends are stripped, and the
    text must pass `text_ok`. `parse` and the model path (`brain`) both come through here."""
    if text.endswith((".", "!")):
        text = text[:-1]
    text = text.strip()
    if not text_ok(text):
        return Unclear("text")
    return Proposal(at, text)


def parse(message: str, now: datetime) -> Proposal | Unclear | None:
    """Parse ``[bitte] TRIGGER WHEN CONNECTOR TEXT``. ``None`` when the message is no reminder sentence."""
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    message = message.strip()
    trigger = _TRIGGER.match(message)
    if trigger is None:
        return None
    rest = message[trigger.end() :]
    connector = _CONNECTOR.search(rest)
    if connector is None:
        when, text = rest, ""
    else:
        when, text = rest[: connector.start()], rest[connector.end() :]
    at = parse_when(when, now)
    if isinstance(at, Unclear):
        return at
    return proposal_of(at, text)


def _snooze_rel(rest: str) -> str:
    """`in <n> <unit>` for the rest of a snooze sentence, in the shape `_REL` reads; the rest stays as it is."""
    rest = rest.removeprefix("in ")
    if rest.startswith("eine "):
        rest = "einer " + rest[len("eine ") :]
    m = _SNOOZE_UNIT.fullmatch(rest)
    if m is not None:
        rest = f"{m['n']} {_UNIT_ALIAS.get(m['unit'], m['unit'])}"
    return "in " + rest


def snooze(text: str, now: datetime) -> datetime | Unclear | None:
    """`später [in] <n> <min|h>`: when the copy falls due. `None` is no snooze sentence; `Unclear("time")` is a
    snooze sentence with a duration that is not usable (never guessed, never set to the default)."""
    if now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    unclear = Unclear("time")
    if len(text) > MAX_SNOOZE_TEXT:
        return None
    words = state.normalize(text).split(None, 1)
    if not words or words[0] not in _LATER_WORDS:
        return None
    rest = words[1] if len(words) > 1 else ""
    if len(rest) > MAX_SNOOZE_REST:
        return None
    rest = " ".join(rest.split())
    try:
        start = now.astimezone(TZ)
        minute_start = start.replace(second=0, microsecond=0).timestamp()
        if not rest:  # like a duration, counted from the full minute
            return datetime.fromtimestamp(minute_start + SNOOZE_DEFAULT_SECONDS, TZ)
        rel = _snooze_rel(rest)
        m = _REL.fullmatch(rel)
        if m is None or m["day"] is not None:
            return unclear
        at = _build(rel, start)
        if at is None:
            return unclear
        if not SNOOZE_MIN_SECONDS <= at.timestamp() - minute_start <= SNOOZE_MAX_SECONDS:
            return unclear
        return at
    except ValueError, OverflowError:
        return unclear
