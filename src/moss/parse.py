"""Code parser for simple German reminder sentences (part 1c-1).

Pure functions: no clock, no I/O. ``now`` is a parameter. It never guesses:
any word of the time part that the grammar does not fully consume makes the
result ``Unclear("time")``.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Final, Literal

from moss import state
from moss.scheduler import SNOOZE_DEFAULT_SECONDS, SNOOZE_MAX_SECONDS, SNOOZE_MIN_SECONDS, TZ, text_ok

Missing = Literal["time", "text"]

MAX_WHEN: Final = 64
MAX_SNOOZE_REST: Final = 24
MAX_SNOOZE_TEXT: Final = 64  # a snooze sentence is short; a longer raw text is cut before NFKC can inflate it
MAX_YEAR_AHEAD: Final = 5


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

_REL: Final = re.compile(
    r"in (?:(?P<n>[0-9]{1,3})|einer|einem) "
    r"(?:(?P<min>minute|minuten|min)|(?P<hour>stunde|stunden|std)|(?P<day>tag|tagen))",
    re.IGNORECASE,
)

_LATER_WORDS: Final = frozenset({"später", "spaeter"})
_SNOOZE_UNIT: Final = re.compile(r"(?P<n>[0-9]+)\s*(?P<unit>[^0-9\s]\S*)")
_UNIT_ALIAS: Final = {"h": "stunden"}

_DAY_PART: Final = (
    r"(?:(?P<word>heute|morgen|übermorgen|uebermorgen)"
    r"|(?:am )?(?P<weekday>montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)"
    r"|(?:am )?(?P<d>[0-9]{1,2})\.(?P<m>[0-9]{1,2})(?:\.(?P<y>[0-9]{4})|\.)?)"
)
_TIME_PART: Final = r"(?:(?P<um>um )?(?P<h>[0-9]{1,2})(?::(?P<mi>[0-9]{2}))?(?P<uhr> uhr)?)"


def _day_words() -> frozenset[str]:
    """The day words and weekdays the grammar reads, taken from its own constants (never listed a second time)."""
    group = re.search(r"\(\?P<word>([^()]*)\)", _DAY_PART)
    if group is None:
        raise ValueError("no day word group")
    return frozenset({*_WEEKDAYS, *group[1].lower().split("|")})


DAY_WORDS: Final = _day_words()


def _named(pattern: str, suffix: str) -> str:
    """Give every group of ``pattern`` a unique name so one regex can hold DAY and TIME twice."""
    return re.sub(r"\(\?P<(\w+)>", lambda m: f"(?P<{m.group(1)}{suffix}>", pattern)


_DAY_TIME: Final = re.compile(_named(_DAY_PART, "_a") + " " + _named(_TIME_PART, "_b"), re.IGNORECASE)
_TIME_DAY: Final = re.compile(_named(_TIME_PART, "_a") + " " + _named(_DAY_PART, "_b"), re.IGNORECASE)
_TIME_ONLY: Final = re.compile(_TIME_PART, re.IGNORECASE)


def _ahead(at: datetime, now: datetime) -> bool:
    return at.timestamp() > now.timestamp()


def _wall(day: date, h: int, mi: int) -> datetime:
    """A wall time in TZ; a time inside the spring gap moves forward, an ambiguous one takes fold=0."""
    at = datetime.combine(day, time(h, mi), tzinfo=TZ)
    return datetime.fromtimestamp(at.timestamp(), TZ)


def _time_of(g: dict[str, Any], suffix: str) -> tuple[int, int] | None:
    """(hour, minute) of a TIME match. H > 23 and MM > 59 are refused later by ``time()`` (a ValueError)."""
    um, uhr, mi = g[f"um{suffix}"], g[f"uhr{suffix}"], g[f"mi{suffix}"]
    if um is None and uhr is None and mi is None:
        return None  # a bare number is never a time
    h = int(g[f"h{suffix}"])
    minute = int(mi) if mi is not None else 0
    if h <= 5 and mi is None and uhr is None:
        return None  # 12-hour mix-up
    return h, minute


def _day_date(g: dict[str, Any], suffix: str, h: int, mi: int, now: datetime) -> datetime | None:
    """The date-time of a DAY with a time of day, or None when it is not ahead / not a real date."""
    today = now.date()
    word, weekday = g[f"word{suffix}"], g[f"weekday{suffix}"]
    if word is not None:
        w = word.lower()
        offset = 0 if w == "heute" else 1 if w == "morgen" else 2
        at = _wall(today + timedelta(days=offset), h, mi)
    elif weekday is not None:
        delta = (_WEEKDAYS.index(weekday.lower()) - now.weekday()) % 7
        at = _wall(today + timedelta(days=delta), h, mi)
        if not _ahead(at, now):  # only on the weekday itself: a later date is always ahead
            at = _wall(today + timedelta(days=7), h, mi)
    else:
        d, m, y = int(g[f"d{suffix}"]), int(g[f"m{suffix}"]), g[f"y{suffix}"]
        if y is not None:
            if int(y) > now.year + MAX_YEAR_AHEAD:  # a past year is refused by the "ahead" check below
                return None
            at = _wall(date(int(y), m, d), h, mi)
        else:
            at = _wall(date(now.year, m, d), h, mi)
            if not _ahead(at, now):
                at = _wall(date(now.year + 1, m, d), h, mi)
    return at if _ahead(at, now) else None


def _build(s: str, now: datetime) -> datetime | None:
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
        if t is None:
            return None
        at = _wall(now.date(), *t)
        if not _ahead(at, now):
            at = _wall(now.date() + timedelta(days=1), *t)
        return at
    return None


def parse_when(when: str, now: datetime) -> datetime | Unclear:
    """Parse the time part of a reminder. ``Unclear("time")`` for anything the grammar does not fully consume."""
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
        at = _build(s, now)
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
        if not rest:
            return datetime.fromtimestamp(start.timestamp() + SNOOZE_DEFAULT_SECONDS, TZ)
        rel = _snooze_rel(rest)
        m = _REL.fullmatch(rel)
        if m is None or m["day"] is not None:
            return unclear
        at = _build(rel, start)
        if at is None:
            return unclear
        minute_start = start.replace(second=0, microsecond=0).timestamp()
        if not SNOOZE_MIN_SECONDS <= at.timestamp() - minute_start <= SNOOZE_MAX_SECONDS:
            return unclear
        return at
    except ValueError, OverflowError:
        return unclear
