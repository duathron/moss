"""What the code recalculates in an answer of the run `gespraech` (part W13-1). Only texts, no store.

A day and a time may stand in an operation only if the parent has named them, in this message or before it in the talk,
or the list has them. What Claude has written before counts for nothing: a mistake must not carry the next one. The text
is held to less, because it changes nothing: a written date and a clock time in it have to stand somewhere in the
request, and it must not say that something is stored, sent or done.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import chat_plans, parse, words
from moss.scheduler import TZ

_NUMBER: Final = "|".join((*parse._NUMBER_OF, "ein"))
_MONTH: Final = "|".join(sorted(map(re.escape, parse._MONTH_NUMBER), key=len, reverse=True))
_WEEKDAY: Final = "|".join(parse._WEEKDAYS)
_LONGEST: Final = 6  # words that name one day and its time: "am Freitag, den 12. März um"

# ---- days --------------------------------------------------------------------------------------------------------

_SHORT_DAYS: Final = tuple(name[:2] for name in parse._WEEKDAYS)
_ONLY_A_DAY: Final = re.compile(
    r"\b(?:(?:am|bis zum|zum|vom|den|der) (\d{1,2})\.?|(?:ab|bis|seit) (\d{1,2})\.)(?![\d:]|\.?\d| ?(?:uhr|h)\b)"
    rf"(?! ?(?:{_MONTH})\b)",
    re.IGNORECASE,
)
_SHORT: Final = re.compile(
    r"\b(?:(?:am|bis|ab|vom|zum|seit) (mo|di|mi|do|fr|sa|so)|(mo|di|mi|do|fr|sa)(?= (?:bis|und|oder|um|früh|abend)))\b",
    re.IGNORECASE,
)
_NEXT: Final = re.compile(rf"\b(?:nächste|naechste|kommende)[rsnm]? ({_WEEKDAY}|wochenende)\b", re.IGNORECASE)
_WEEKEND: Final = re.compile(r"\bwochenende\b", re.IGNORECASE)


def days_in(text: str, now: int) -> frozenset[date]:
    """Every day that a parent names in this text. What may mean two days counts for both: the parent reads the day
    once more before the yes. What has been read is gone: "Freitag in zwei Wochen" is not "Freitag" too."""
    today = datetime.fromtimestamp(now, TZ).date()
    found: set[date] = set()

    def next_one(m: re.Match[str]) -> set[date]:  # of this week, or of the next one
        name = m[1].lower()
        first = _weekend(today) if name == "wochenende" else {_coming(parse._WEEKDAYS.index(name), today)}
        return {day + timedelta(days=plus) for day in first for plus in (0, 7)}

    def of_the_month(m: re.Match[str]) -> set[date]:
        ahead = (today + timedelta(days=n) for n in range(62))
        return {*[day for day in ahead if day.day == int(m[1] or m[2])][:1]}

    forms: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], Iterable[date]]], ...] = (
        (parse._WEEKDAY_FAR, lambda m: parse.weekday_far(m[0], today)),
        (_NEXT, next_one),
        (_SHORT, lambda m: {_coming(_SHORT_DAYS.index((m[1] or m[2]).lower()), today)}),
        (_ONLY_A_DAY, of_the_month),
        (_WEEKEND, lambda m: _weekend(today)),
    )
    for line in text.splitlines():
        for form, read in forms:
            for m in form.finditer(line):
                found |= {*read(m)}
            line = form.sub(" | ", line)
        found |= _read(line.split(), now)
    return frozenset(found)


def _read(pieces: list[str], now: int) -> set[date]:
    """As the code reads a day everywhere else, the longest words first."""
    found: set[date] = set()
    start = 0
    while start < len(pieces):
        for end in range(min(len(pieces), start + _LONGEST), start, -1):
            read = chat_plans.read_day(" ".join(pieces[start:end]).strip(" ,;:!?()„“"), now)
            days = {read.day} if isinstance(read, chat_plans.Day) else {*read.options}
            if days:
                found |= days
                start = end - 1
                break
        start += 1
    return found


def _coming(weekday: int, today: date) -> date:
    return today + timedelta(days=(weekday - today.weekday()) % 7 or 7)


def _weekend(today: date) -> set[date]:
    saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    return {saturday, saturday + timedelta(days=1)} if today.weekday() != 6 else {today, saturday}


_WRITTEN: Final = re.compile(
    rf"(?:\b({_WEEKDAY}|mo|di|mi|do|fr|sa|so)\b[.,]? (?:den |dem )?)?"
    rf"(?<![\d.:])(\d{{1,2}})\. ?(?:(\d{{1,2}})\.(?:(\d{{4}}|\d{{2}})(?!\d))?|({_MONTH})\b\.?(?: (\d{{4}}))?)",
    re.IGNORECASE,
)


def written_days(text: str, today: date) -> list[frozenset[date]]:
    """Of each date in digits or with the name of its month the days it may be: without a year this one or the next.
    None of them if it is no day, or not on the weekday that stands before it."""
    found = []
    for m in _WRITTEN.finditer(text):
        month = int(m[3]) if m[3] else parse._MONTH_NUMBER[m[5].lower()]
        year = m[4] or m[6]
        years = [int(year) + (2000 if len(year) == 2 else 0)] if year else [today.year, today.year + 1]
        days = set()
        for one in years:
            try:
                days.add(date(one, month, int(m[2])))
            except ValueError:
                continue
        if m[1]:
            days = {day for day in days if parse._WEEKDAYS[day.weekday()].startswith(m[1].lower()[:2])}
        found.append(frozenset(days))
    return found


# ---- times -------------------------------------------------------------------------------------------------------

_CLOCK: Final = re.compile(
    r"(?<![\d.:])([01]?\d|2[0-3])(?::([0-5]\d)(?!\d)|\.([0-5]\d)(?= ?(?:uhr|h)\b))", re.IGNORECASE
)
_HALF: Final = re.compile(rf"\b(halb|viertel nach|viertel vor|dreiviertel) (\d{{1,2}}|{_NUMBER})\b", re.IGNORECASE)
_HOUR: Final = re.compile(
    rf"\b(?:um|ab|gegen|bis|so um)(?: etwa| ca\.?| kurz)? (\d{{1,2}}|{_NUMBER})(?![\w:]|\.\d|\. ?(?:{_MONTH})\b)"
    rf"|(?<![\w:.])(\d{{1,2}}|{_NUMBER}) ?(?:uhr|h)\b"
    r"|(?<![\w:.])(\d{1,2}) ?(?:bis|-|–) ?(?=\d{1,2} ?(?:uhr|h)\b)",
    re.IGNORECASE,
)
_MINUTES: Final = {"halb": -30, "viertel nach": 15, "viertel vor": -15, "dreiviertel": -15}


def times_in(text: str) -> list[frozenset[time]]:
    """Of each clock time the times it may be: "um 5" is five in the morning or in the afternoon."""
    found = [frozenset({time(int(m[1]), int(m[2] or m[3]))}) for m in _CLOCK.finditer(text)]
    text = _CLOCK.sub(" ", text)
    for m in _HALF.finditer(text):
        found.append(_both(_hours(m[2]) * 60 + _MINUTES[m[1].lower()]))
    text = _HALF.sub(" ", text)
    hours = [_hours(m[1] or m[2] or m[3]) for m in _HOUR.finditer(text)]
    return found + [_both(hour * 60) for hour in hours if hour <= 24]


def _hours(word: str) -> int:
    return int(word) if word.isdecimal() else parse._NUMBER_OF.get(word.lower(), 1)


def _both(minutes: int) -> frozenset[time]:
    halves = {minutes, minutes + 720} if minutes < 780 else {minutes}
    return frozenset(time(one // 60 % 24, one % 60) for one in halves)


# ---- which thing -------------------------------------------------------------------------------------------------

_AMOUNT: Final = re.compile(
    r"\b\d+(?:[.,]\d+)? ?(?:%|€|x\b|mal\b|euro\b|cent\b|stück|kilo|kg\b|liter|tage?n?\b|wochen?\b"
    r"|monate?n?\b|jahre?n?\b|stunden?\b|minuten?\b|min\b)",
    re.IGNORECASE,
)
_OF_A_REMINDER: Final = re.compile(r"\berinnerung(?: nummer| nr\.?)? (\d+)", re.IGNORECASE)
_BARE: Final = re.compile(r"(?<![\w.,:])\d+(?![\w:]|[.,]\d)")
_WORD: Final = re.compile(r"[^\W\d_]{4,}")


def numbers_in(text: str) -> tuple[frozenset[int], frozenset[int]]:
    """The numbers in the words of a parent that are no day, no time and no amount: those that moss has given to
    anything, and those of a reminder ("Erinnerung 12"), which have a row of their own."""
    for form in (_WRITTEN, _ONLY_A_DAY, _CLOCK, _HALF, _HOUR, _AMOUNT):
        text = form.sub(" | ", text)
    of_a_reminder = frozenset(int(m[1]) for m in _OF_A_REMINDER.finditer(text))
    return frozenset(map(int, _BARE.findall(_OF_A_REMINDER.sub(" | ", text)))), of_a_reminder


def names_it(said: str, texts: Iterable[str]) -> bool:
    """Does a parent name this thing by a word of it or of its plan? "über" and "kaufen" name nothing."""
    heard = {word.casefold() for word in _WORD.findall(said)}
    own = {word for text in texts for word in _WORD.findall(text)}
    nouns = {word for word in own if word[0].isupper()}  # of a text all in small letters what is no everyday word
    own = {word.casefold() for word in nouns or own if nouns or not (words.is_small_word(word) or words.is_verb(word))}
    return any(one in two or two in one for one in heard for two in own)


# ---- what is known -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Known:
    """`days` and `times`: what an operation may have. `said`: every text of the request, as the parent would read it,
    for what Claude writes."""

    days: frozenset[date]
    times: frozenset[time]
    said: tuple[str, ...]
    now: int

    @property
    def today(self) -> date:
        return datetime.fromtimestamp(self.now, TZ).date()


def known(parent: Iterable[str], listed: Iterable[str], others: Iterable[str], now: int) -> Known:
    """`parent`: the message and what this parent has written before it. `listed`: the lines of the list as they went
    out: a day that the filter has hidden there is not one of them. `others`: what else stands in the request."""
    parent, listed, others = tuple(parent), tuple(listed), tuple(others)
    today = datetime.fromtimestamp(now, TZ).date()
    days = {day for text in parent for day in days_in(text, now)} | {today}
    days |= {day for text in listed for some in written_days(text, today) for day in some}
    times = {at for text in (*parent, *listed) for some in times_in(text) for at in some}
    return Known(frozenset(days), frozenset(times), (*parent, *listed, *others), now)


# ---- the text of Claude ------------------------------------------------------------------------------------------

# What only the program can do, and only after a yes
_STORED: Final = re.compile(
    r"\b(?:ein|auf|ab|vor)?ge(?:tragen|plant|schrieben|merkt|legt|nommen|speichert|ändert|löscht|hakt|strichen|schickt)\b"
    r"|\b(?:gespeichert|notiert|vermerkt|verschoben|verlegt|umgeplant|übergeben|weitergegeben|zugeteilt|hinterlegt"
    r"|verschickt|gesendet|benachrichtigt|informiert|zusammengelegt|storniert)\b"
    r"|\bbescheid (?:gegeben|gesagt)\b|\b(?:weiß|wissen)\b.{0,25}\bbescheid\b"
    r"|\b(?:erinnerung|termin|plan|vorhaben|eintrag|das|alles|es) (?:steht|stehen)(?: \w+)?\s*[.!]*$",
    re.IGNORECASE,
)
# What can be true out there: then somebody has said it, or the list has it
_DONE: Final = re.compile(r"\b(erledigt|abgehakt|bestellt|gekauft|gebucht|reserviert|bezahlt|besorgt)\b", re.IGNORECASE)
_PROMISE: Final = re.compile(
    r"\b(?:erinnere ich|ich erinnere|melde ich mich|ich melde mich|ich sage? .{0,25}bescheid|sage? ich .{0,25}bescheid"
    r"|ich trage|trage ich|ich gebe .{0,25}weiter|gebe ich .{0,25}weiter|merke ich|ich merke|ich notiere"
    r"|notiere ich)\b",
    re.IGNORECASE,
)
_ONLY_THOUGHT: Final = re.compile(
    r"\?\s*$|\b(?:wenn|sobald|falls|ob|bevor|soll|sollte|sollen|sollten|kann|kannst|können|könnte|könntest|muss|musst|müssen"
    r"|müsste|möchtest|magst|willst|würde|würdest|lässt|nicht|nie|kein|keine|keinen|nach (?:deinem|einem) ja)\b",
    re.IGNORECASE,
)
_SENTENCES: Final = re.compile(r"(?<=[.!?])\s+|\n+")
_BY_THE_LIST: Final = re.compile(r"\blaut (?:der )?liste\b", re.IGNORECASE)


def claims(text: str, said: Iterable[str], *, reminds: bool) -> bool:
    """Does it say that something was stored, sent or done that nobody has told, or promise a reminder that no operation
    is there for?"""
    told = " ".join(said).lower()
    for sentence in _SENTENCES.split(text):
        if _ONLY_THOUGHT.search(sentence):
            continue
        if _STORED.search(sentence) or (not reminds and _PROMISE.search(sentence)):
            return True
        done = {word.lower() for word in _DONE.findall(sentence)}
        if not _BY_THE_LIST.search(sentence) and any(word not in told for word in done):
            return True
    return False


def fault_of(text: str, known: Known, days: Iterable[date], times: Iterable[time], *, reminds: bool) -> str | None:
    """Why the text of an answer cannot be shown, None if it can. `days` and `times`: of the operations beside it."""
    today = known.today
    said_days = {day for one in known.said for some in written_days(one, today) for day in some}
    if any(not some & (known.days | said_days | {*days}) for some in written_days(text, today)):
        return "date"
    said_times = {at for one in known.said for some in times_in(one) for at in some}
    if any(not some & (known.times | said_times | {*times}) for some in times_in(text)):
        return "time"
    return "claim" if claims(text, known.said, reminds=reminds) else None


def is_own(text: str, known: Known) -> bool:
    """Does the text of a new reminder or thought hold only numbers, days and names that somebody has said? A word that
    is on no list may be a name: one of the request has to be in it ("Reifentermin" beside "reifen")."""
    said = " ".join(known.said).lower()
    if any(number not in re.findall(r"\d+", said) for number in re.findall(r"\d+", text)):
        return False
    heard = {word for word in re.findall(r"[^\W\d_]{4,}", said)}
    for word in re.findall(r"[^\W\d_]+", text):
        small = word.lower()
        if word[0].isupper() and not words.is_known(word, False) and small not in said:
            if not any(one in small for one in heard):
                return False
    return True
