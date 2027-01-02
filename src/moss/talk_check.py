"""What the code recalculates in an answer of the run `gespraech` (part W13-1). Only texts, no store.

A day and a time may stand in an operation only if the parent has named them, in this message or before it in the talk,
or the list has them. `when.read` reads them as everywhere in moss, and it says too if a day was named that it cannot
read. What Claude has written before counts for nothing: a mistake must not carry the next one. The text is held to
less, because it changes nothing: a written date and a clock time in it have to stand somewhere in the request, and it
must not say that something is stored, sent or done.
"""

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import chat_plans, parse, privacy, when, words
from moss.scheduler import TZ

_MONTH: Final = "|".join(sorted(map(re.escape, parse._MONTH_NUMBER), key=len, reverse=True))
_WEEKDAY: Final = "|".join(parse._WEEKDAYS)

# ---- days and times in digits ------------------------------------------------------------------------------------

_WRITTEN: Final = re.compile(
    rf"(?:\b({_WEEKDAY}|mo|di|mi|do|fr|sa|so)\b[.,]? (?:den |dem )?)?"
    rf"(?<![\d.:])(\d{{1,2}})\. ?(?:(\d{{1,2}})\.(?:(\d{{4}}|\d{{2}})(?!\d))?|({_MONTH})\b\.?(?: (\d{{4}}))?)",
    re.IGNORECASE,
)


def written_days(text: str, today: date) -> list[frozenset[date]]:
    """Of each date in digits or with the name of its month the days it may be: without a year this one or the next.
    None of them if it is no day, or not on the weekday that stands before it."""
    return [days for days, _ in _written(text, today)]


def _written(text: str, today: date) -> Iterator[tuple[frozenset[date], str]]:
    """The same, and what stands behind each of them."""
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
        yield frozenset(days), text[m.end() :]


def times_in(text: str) -> list[frozenset[time]]:
    """Of each clock time in a text of the program or of Claude the times it may be."""
    return when.clocks(_WRITTEN.sub(" | ", text))[1]


# ---- which thing -------------------------------------------------------------------------------------------------

_OF_A_REMINDER: Final = re.compile(r"\berinnerung(?: nummer| nr\.?)? (\d+)", re.IGNORECASE)
_BARE: Final = re.compile(r"(?<![\w.,:])\d+(?![\w:]|[.,]\d)(?! ?[%€])")
_WORD: Final = re.compile(r"[^\W\d_]{2,}")
_SMALL: Final = frozenset(
    "ab alt am an auf aus bei bis da das dem den der des die ein er es für im in ja mal mit nach neu nie nur ob ohne "
    "so sie um und uns vom von vor was weg wer wie wir wo zu zum zur "
    # with a capital only because they begin the text: "Etwas grillen"
    "alle alles auch beim bitte dein deine diese diesen dieser dieses doch drei eine einen einer etwas euer eure hier "
    "ihre immer irgendwas jede jeden jeder jedes jemand jetzt kein keine keinen mehr mein meine neue neuen neuer neues "
    "nicht nichts noch oder ohne schon sehr sein seine unser unsere unter viel viele wegen welche wenn wieder zwei "
    "über".split()
)


def _numbers(said: when.Read) -> tuple[frozenset[int], frozenset[int]]:
    """The numbers in the words of a parent that are no day, no time and no amount: those that moss has given to
    anything, and those of a reminder ("Erinnerung 12"), which have a row of their own."""
    of_a_reminder = frozenset(int(m[1]) for m in _OF_A_REMINDER.finditer(said.rest))
    rest = _OF_A_REMINDER.sub(" | ", said.rest)
    behind = {m: re.match(r"\W*(\w*)", rest[m.end() :]) for m in _BARE.finditer(rest)}
    counted = {m for m, word in behind.items() if word and chat_plans.key(word[1]) in chat_plans._COUNTED - {"von"}}
    return frozenset(int(m[0]) for m in behind if m not in counted), of_a_reminder


def names_it(said: str, texts: Iterable[str]) -> bool:
    """Does a parent name this thing by a word of it or of its plan, also mistyped? "über" and "kaufen" name nothing."""
    heard = {word.casefold() for word in _WORD.findall(said)}
    own = {word for text in texts for word in _WORD.findall(text) if word.lower() not in _SMALL}
    nouns = {word for word in own if word[0].isupper()}
    # of a text all in small letters what is no everyday word, and a verb only if there is nothing else
    plain = {word for word in own if not words.is_small_word(word)} or {word for word in own if words.is_verb(word)}
    return any(_is_like(one, two.casefold()) for one in heard for two in nouns or plain)


def _is_like(heard: str, own: str) -> bool:
    """The same word, one in the other, or one slip away from it if what the parent wrote is no word."""
    if heard == own or (min(len(heard), len(own)) > 3 and (heard in own or own in heard)):
        return True
    return min(len(heard), len(own)) > 4 and chat_plans._is_slip(heard, own) and not words.is_known(heard, False)


# ---- a slip of the pen --------------------------------------------------------------------------------------------

# Beside the words of the list, which are in the request anyway. A closed list: no word is added because one was missed.
# Not "merken", "kaufen", "warten" and "Woche": Merkel, Kaufer, Warren and Wocher are one slip away.
_MEANT: Final = (
    *(one.capitalize() for one in parse._WEEKDAYS),
    *"heute morgen übermorgen Wochenende".split(),
    *"erledigt fertig streichen gestrichen löschen absagen abgesagt verschieben verschoben verlegen verlegt".split(),
    *"übernehmen übernimmt bestellen bestellt gekauft besorgen besorgt bezahlen bezahlt".split(),
    *"behalten ablehnen annehmen erinnern erinnere Erinnerung vergessen Kalender Termin eintragen".split(),
)
_MONTHS_MEANT: Final = tuple(one.capitalize() for one in parse._MONTHS if len(one) > 3)  # "Mai" has too many neighbours
# First names and surnames one slip away from these that are on no list of names
_NAMES_BESIDE: Final = frozenset(
    """freytag freidag freitas sontag montagu montau morgan morgon morgin morger morges morgel moorgen morten morden
    heuter heuthe heutz heuts heuse heuke heune heite fettig ferdig fertik fertil streichan kalander terman termini
    julia julie jule julio jula julin juline junia junie juna june juno jonis juris juri joni augusta auguste
    augusto augusti marz merz maerz""".split()
)
_SHORTEST: Final = 5  # letters: a shorter word is one slip away from too many others
_SHORTEST_MONTH: Final = 4
_SHORTEST_LISTED: Final = 7  # "Blumel" and "Bucher" are surnames


def guess(typed: str, listed: Iterable[str], *, is_month: bool = False) -> str | None:
    """The one word that this unknown one may be a slip for: one letter wrong, or a "ch" at its end for a "g". Nobody
    mistypes the first letter. None if no word fits or more than one, or if it is a name. `listed`: the words of the
    lines beside it. `is_month`: it stands behind the number of a day, and only there a month is meant."""
    small = typed.casefold()
    if len(small) < (_SHORTEST_MONTH if is_month else _SHORTEST) or small in _NAMES_BESIDE:
        return None
    closed = (*_MEANT, *(_MONTHS_MEANT if is_month else ()))
    forms = (small, f"{small[:-2]}g") if small.endswith("ch") else (small,)
    fits = {
        word.casefold(): word
        for word in (*listed, *closed)
        if word[0].casefold() == small[0]
        and any(form == word.casefold() or chat_plans._is_slip(form, word.casefold()) for form in forms)
    }
    meant = next(iter(fits.values())) if len(fits) == 1 else None
    is_long = meant is not None and min(len(small), len(meant)) >= _SHORTEST_LISTED
    return meant if is_long or meant in closed else None


_DAY_IN_FRONT: Final = re.compile(r"(?<![\w.,:])(?:0?[1-9]|[12]\d|3[01])\. ?$")


def stands_behind_a_day(typed: str, texts: Iterable[str]) -> bool:
    """Does this word stand only behind the number of a day, wherever it stands: "5. juil"?"""
    found = [text[: m.start()] for text in texts for m in _WORD.finditer(text) if m[0].casefold() == typed.casefold()]
    return bool(found) and all(_DAY_IN_FRONT.search(before) for before in found)


def as_meant(text: str, guesses: Mapping[str, str]) -> str:
    """What a parent has written, with the words that Claude reads as guesses."""
    return re.sub(r"[^\W\d_]+", lambda m: guesses.get(m[0].casefold(), m[0]), text)


# ---- what is known -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Known:
    """`days` and `times`: what an operation may have. `is_day_named`: the parent has spoken of a day or a time that is
    not over. `is_day_open`: of one that the code cannot read, so another one may be meant; the line before the yes
    shows it. `typed`: what the
    parent has written, the new message first, `numbers`: those in each of them. `own`: this and the list without the
    titles of a calendar, which somebody else may have written. `said`: every text of the request, for what Claude
    writes. `new`: what the new message alone names."""

    new: when.Read
    days: frozenset[date]
    times: frozenset[time]
    is_day_open: bool
    is_time_open: bool
    is_day_named: bool
    typed: tuple[str, ...]
    numbers: tuple[tuple[frozenset[int], frozenset[int]], ...]
    own: tuple[str, ...]
    said: tuple[str, ...]
    now: int

    @property
    def today(self) -> date:
        return datetime.fromtimestamp(self.now, TZ).date()

    def has_day(self, day: date) -> bool:
        return self.is_day_open or day in self.days

    def has_time(self, at: time) -> bool:
        return self.is_time_open or at in self.times


def known(
    parent: Iterable[str], listed: Iterable[str], others: Iterable[str], now: int, typed: Iterable[str] = ()
) -> Known:
    """`parent`: the message and what this parent has written before it, `typed` the same with its slips of the pen.
    `listed`: the lines of the list as they went
    out: a day that the filter has hidden there is not one of them. `others`: what else stands in the request."""
    parent, listed, others = tuple(parent), tuple(listed), tuple(others)
    today = datetime.fromtimestamp(now, TZ).date()
    heard = [when.read(text, now) for text in parent]
    days = {day for one in heard for day in one.days}
    times = {at for one in heard for some in one.times for at in some}
    # A day of the list is meant if the message names none itself: "am freitag" is not the day of something else
    if not heard[0].is_day_named:
        days |= {today, *(day for text in listed for some in written_days(text, today) for day in some)}
    if not heard[0].times:
        times |= {at for text in listed for some in times_in(text) for at in some}
    return Known(
        heard[0],
        frozenset(days),
        frozenset(times),
        # the last time a parent speaks of a day counts
        next((one.is_day_open for one in heard if one.is_day_named or one.is_day_open), False),
        next((one.is_time_open for one in heard if one.times or one.is_time_open), False),
        any(one.is_day_open or any(day >= today for day in one.days) for one in heard),
        parent,
        tuple(map(_numbers, heard)),
        (*parent, *typed, *listed),
        (*parent, *listed, *others),
        now,
    )


# ---- the text of Claude ------------------------------------------------------------------------------------------

# What only the program can do, and only after a yes
_STORED: Final = re.compile(
    r"\b(?:ein|auf|ab|vor)?ge(?:tragen|plant|schrieben|merkt|legt|setzt|stellt|nommen|speichert|ändert"
    r"|löscht|hakt|strichen|schickt)\b"
    r"|\b(?:gespeichert|notiert|vermerkt|verschoben|verlegt|umgeplant|übergeben|weitergegeben|zugeteilt|hinterlegt"
    r"|verschickt|gesendet|benachrichtigt|informiert|zusammengelegt|storniert)\b"
    r"|\bbescheid (?:gegeben|gesagt)\b|\b(?:weiß|wissen)\b.{0,25}\bbescheid\b"
    r"|\b(?:erinnerung|termin|plan|vorhaben|eintrag|das|alles|es) (?:(?:steht|stehen)(?: \w+)?|ist (?:drin|raus))"
    r"\s*[.!]*$",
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
_SENTENCES: Final = re.compile(r"(?<=[.!?])(?!(?<=\d\.)\s+[a-zäöü])\s+|\n+")  # not in "am 08.02. eingetragen"
_BY_THE_LIST: Final = re.compile(r"\blaut (?:der )?liste\b", re.IGNORECASE)
# How a thing of the list is, and not what has just become of it: "ist am Montag eingetragen"
_STANDS: Final = re.compile(
    r"\b(?:eingetragen|geplant|eingeplant|vorgemerkt|notiert|vermerkt|steht|stehen)\b", re.IGNORECASE
)
_JUST_NOW: Final = re.compile(
    r"\b(?:ich|jetzt|nun|neu|hiermit|soeben|gerade|eben|dann|damit|auch|wieder)\b", re.IGNORECASE
)
type Listed = tuple[str, date | None, str]  # its words, its day and its kind
_CALENDAR: Final = re.compile(r"kalender", re.IGNORECASE)
# not "in den Kalender" and not "ändere es bitte im Kalender"
_IN_IT: Final = re.compile(r"^(?!.*\bbitte\b).*\b(?:im|in \w*em)(?: \w+)? \w*kalender\b", re.IGNORECASE)


def _is_by_the_list(sentence: str, things: Iterable[Listed], now: int, asked: str) -> bool:
    """Does it only say where a thing of the list stands, with its own day? A proposal is not planned before its yes,
    and only appointments are in the calendar. `asked`: the message, which may be about the calendar too."""
    rest = _STANDS.sub(" ", sentence)
    if rest == sentence or _STORED.search(rest) or _JUST_NOW.search(sentence):
        return False
    days, is_calendar = when.read(sentence, now).days, _CALENDAR.search(f"{asked}\n{sentence}") is not None
    may = [
        (name, day) for name, day, kind in things if kind == "appointment" or not (is_calendar or kind == "proposal")
    ]
    return any(day in days and names_it(sentence, [name]) for name, day in may)


def _is_not_in_the_calendar(sentence: str, things: Iterable[Listed]) -> bool:
    """Does it say of something in the list that it is in the calendar, and no appointment has this name?"""
    if not _IN_IT.search(sentence):
        return False
    kinds = {kind for name, _, kind in things if names_it(sentence, [name])}
    return bool(kinds) and "appointment" not in kinds


def claims(text: str, said: Iterable[str], *, reminds: bool, things: Iterable[Listed] = (), now: int = 0) -> bool:
    """Does it say that something was stored, sent or done that nobody has told, or promise a reminder that no operation
    is there for? `said`: the new message first. `things`: what the list has."""
    said, things = tuple(said), tuple(things)
    told, asked = " ".join(said).lower(), said[0] if said else ""
    for sentence in _SENTENCES.split(text):
        if _ONLY_THOUGHT.search(sentence):
            continue
        is_stored = _STORED.search(sentence) and not _is_by_the_list(sentence, things, now, asked)
        if is_stored or _is_not_in_the_calendar(sentence, things) or (not reminds and _PROMISE.search(sentence)):
            return True
        done = {word.lower() for word in _DONE.findall(sentence)}
        if not _BY_THE_LIST.search(sentence) and any(word not in told for word in done):
            return True
    return False


_NEXT_SENTENCE: Final = re.compile(
    r"(?:(?<=[^\W\d_]{3})\.|(?<=[“\")])\.|[!?])[“\")]*\s+(?=[A-ZÄÖÜ„])|\n+"
)  # not behind "08.05." and not behind "z. B."


_POINT: Final = re.compile(r"\s*(?:[-–•*]|\d{1,2}[.)])\s")  # of a list


def in_front(text: str, is_fine: Callable[[str], bool]) -> str:
    """The sentences in front of the first one that is not fine, "" if there are none or if they end within a list."""
    ends = [
        m.end()
        for m in _NEXT_SENTENCE.finditer(text)
        if not text[: m.start()].casefold().endswith(tuple(f" {one}" for one in privacy._ABBREVIATIONS))
    ]
    end = next((end for end in reversed(ends) if is_fine(text[:end])), 0)
    front, rest = text[:end].rstrip(), text[end:]
    is_within = _POINT.match(rest) or (_POINT.match(front.rpartition("\n")[2]) and "\n" not in text[len(front) : end])
    return "" if is_within or front.rstrip("*_ ").endswith(":") else front


_ENDS_AS_A_QUESTION: Final = re.compile(r"(?:[^.!?\n]|\.(?=\d))*\?")

# Where somebody can be reached: as the filter calls it, or a number that it has let pass
_CONTACT: Final = re.compile(
    r"(?<!\w)(?:TELEFON|EMAIL|LINK|ADRESSE|KENNZEICHEN|KENNNUMMER)_[1-9]\d*|(?<![\w.])(?:\+|00?)[1-9][\d /()-]{4,}\d"
)


def fault_of(
    text: str,
    known: Known,
    days: Iterable[date],
    times: Iterable[time],
    *,
    reminds: bool,
    written: Callable[[str], str] = lambda placeholder: placeholder,
    things: Iterable[Listed] = (),
) -> str | None:
    """Why the text of an answer cannot be shown, None if it can. `days` and `times`: of the operations beside it.
    `written`: what a placeholder stands for, `things`: see `claims`. A question may name the day before or after a
    known one: "Soll der Kuchen schon am 14.02. fertig sein?" says nothing that could be wrong. A number or an address
    out of the title of an appointment, which somebody else may have written, never stands there as the word of moss."""
    for one in _CONTACT.findall(text):
        if not any(one in own or written(one) in own for own in known.own):
            return "contact"
    # before the days: what is only an unknown day can be cut out (`in_front`)
    if claims(text, known.said, reminds=reminds, things=things, now=known.now):
        return "claim"
    said_days = {day for one in known.said for some in written_days(one, known.today) for day in some}
    said_days |= {*days, *known.days, known.today}
    beside = {day + timedelta(days=n) for day in said_days for n in (-1, 1)}
    for some, behind in () if known.is_day_open else _written(text, known.today):
        if not some & said_days and not (some & beside and _ENDS_AS_A_QUESTION.match(behind)):
            return "date"
    said_times = {at for one in known.said for some in times_in(one) for at in some} | {*times, *known.times}
    if not known.is_time_open and any(not some & said_times for some in times_in(text)):
        return "time"
    return None


def is_own(text: str, known: Known, people: Iterable[str] = (), about: Iterable[str] = ()) -> bool:
    """May this be the text of something new? The parent has named the matter in this talk, and it holds only numbers
    and names that the parent, the list or the family has. A word that is on no list may be a name: one of the parent
    has to be in it ("Reifentermin" beside "reifen"). `about`: the titles of the things that the message is about: it
    may have only their number, or "da"."""
    about = tuple(about)
    if not any(names_it(one, [text]) for one in (*known.typed, *about)):
        return False
    said = " ".join((*known.own, *people, *about)).lower()
    if any(number not in re.findall(r"\d+", said) for number in re.findall(r"\d+", text)):
        return False
    heard = {word for word in re.findall(r"[^\W\d_]{4,}", said)}
    for n, word in enumerate(re.findall(r"[^\W\d_]+", text)):
        small = word.lower()
        if n == 0 and words.is_small_word(small):  # "Runder Geburtstag": a capital only because it begins the text
            continue
        if word[0].isupper() and not words.is_known(word, False) and small not in said:
            if not any(_is_like(one, small) for one in heard):
                return False
    return True
