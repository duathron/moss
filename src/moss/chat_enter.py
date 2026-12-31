"""An appointment for the calendar of both parents (part W12-1): "Trag am 14.2. um 10 Uhr den Zahnarzt ein".

- The code alone reads it, on this device: no message goes to Claude for it, and the small model only says whether it is
  about health. An order (`claim`) is looked at before anything can leave. News of an appointment (`offer`) is taken up
  only where nothing else in moss does something with the message.
- Nothing is entered without a yes. After it the appointment is there for both parents at once (`store`), and
  `calendar.py` brings it to Google. Nothing here says that Google has it already.
- What a parent wants to keep, and a present, never goes into that calendar: then moss offers a reminder.
"""

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final

from moss import briefing, chat_dates, chat_plans, confirm, family, matching, memory, parse, receipt, store, thinking
from moss.briefing import Appointment, Line, Part
from moss.chat_plans import Day, DayAsk, key
from moss.cli_text import quote
from moss.keep import Done
from moss.memory import Entering, Gathered
from moss.parse import Proposal
from moss.scheduler import TZ
from moss.structure import below
from moss.thinking import entry_title

if TYPE_CHECKING:
    from moss.late import Knew

MOST_CHARS: Final = 200
MOST_WORDS: Final = 8  # in the title of an appointment that nobody has called one
AN_HOUR: Final = 60
EARLY: Final = time(9)  # what begins before it is told on the morning before
NIGHT_ENDS: Final = time(6)  # as in `calendar`: an evening may last so long
LATE: Final = 600  # seconds: after that Google should have it
FLAG: Final = "eintragen"  # beside the database: tells the service of the calendar that something waits

NOT_SET_UP_TEXT: Final = "In den Kalender eintragen kann ich noch nicht."
ONLY_SHARED_TEXT: Final = "In den Kalender schreibe ich das nicht, den lest ihr beide."
OVER_TEXT: Final = "Der Tag ist schon vorbei, das trage ich nicht ein."
WHAT_TEXT: Final = "Was soll ich eintragen? Zum Beispiel: Trag am 14.2. um 10 Uhr den Zahnarzt ein"
ONE_BY_ONE_TEXT: Final = "Bitte einen Termin nach dem anderen: schick mir für jeden eine eigene Nachricht."
WHICH_DAY_TEXT: Final = "An welchem Tag ist das? Zum Beispiel: {day}"
WHAT_TIME_TEXT: Final = "Um wie viel Uhr? Sonst schreib: ganztägig"
ASK_TEXT: Final = "Soll ich das in euren Kalender eintragen? Ihr seht es dann beide."
SUNDAY_TEXT: Final = "Das ist ein Sonntag, stimmt der Tag?"
NOTHING_TEXT: Final = "Gut, ich trage nichts ein."
DONE_TEXT: Final = "Gut, mache ich. In Google steht es in etwa zwei Minuten."
WAITS_TEXT: Final = "Gemerkt. Google nimmt es gerade nicht an, ich versuche es weiter."
TOLD_TEXT: Final = "Ich erinnere euch beide {when}."
EARLY_TEXT: Final = "Morgen früh"
LATE_TEXT: Final = "Noch nicht in Google: {what}. Ich versuche es weiter, vergessen wird nichts."
WHY_TEXTS: Final = {  # what only somebody at the device can change
    "login": "Google verlangt eine neue Anmeldung am moss-Gerät.",
    "refused": "Am moss-Gerät muss der Kalender zum Eintragen neu gewählt werden.",
}

_FILL: Final = r"(?:(?:bitte|mal|doch|noch|auch|mir|uns|schnell|kurz|dann|nun|jetzt)\s+)*"
_PUT: Final = r"(?:schreibe?|trage?|setze?|packe?|nimm|mache?|tue?|notiere?|stelle?)"
_INTO: Final = "eintragen|setzen|schreiben|packen|machen|tun|stellen|aufnehmen"


def _form(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# An order is what is left of the message without its day and its time. These are the words of the order in it; without
# them the rest is the title.
_CALENDAR: Final = _form(
    r"\b(?P<into>ins?|im)\s+(?:(?:den|dem|unse?re[nm]|eure[nm]|meine[nm]|deine[nm]|einen)\s+)?"
    r"(?:(?P<whose>(?:(?!(?:ins?|im|den|dem)\b)[\w-]+\s+){0,2}?[\w-]*?)-?kalender|google)\b"
)
_OURS: Final = _form(r"(?:(?:google|familien?|termin|moss|gemeinsamen?|geteilten?|normalen?|bitte|mal)[\s-]*)*")
_NAMED: Final = _form(  # "Neuer Termin: ...", "Leg einen Termin an: ...", "Bitte in den Kalender: ..."
    rf"{_FILL}(?:(?:(?:ein(?:en)?\s+)?(?:neue[rn]?\s+)?|noch\s+ein(?:en)?\s+)(?:termin|kalendereintrag|kalender)"
    r"|(?:(?:(?:den|einen)\s+)?(?:neuen\s+)?termin\s+)?eintragen(?:\s+bitte)?|bitte)?\s*:"
    rf"|{_FILL}(?:lege?|erstelle?)\s+{_FILL}(?:den|einen)\s+(?:neuen\s+)?termin(?:\s+an)?\b\s*:?"
)
_THAT: Final = _form(  # "..., trag das bitte ein"
    rf"[,.;:]?\s+(?:und\s+)?{_FILL}{_PUT}\s+{_FILL}(?:das|es|ihn|sie|den\s+termin)(?:\s+(?:bitte|mal|noch))*"
    r"(?P<ein>\s+ein)?\Z"
)
_ASKS: Final = _form(
    r"(?:(?:kannst|könntest|koenntest|würdest|wuerdest|magst)\s+du|ich\s+(?:möchte|moechte|will|würde\s+gerne?))\s+"
)
_PUTS: Final = _form(rf"{_FILL}(?P<put>{_PUT})(?=\s)")
_EIN: Final = _form(r"\s+ein\Z")
_EIN_FIRST: Final = _form(rf"\s+{_FILL}ein\b")
_NEW: Final = _form(r"(?:ein(?:en)?\s+)?neue[rn]?\s+(?=termin\s)")
_AROUND: Final = _form(rf"\A[\s,:]*{_FILL}|\s+bitte\Z")
_AT_THE_END: Final = _form(rf"\s+(?P<word>{_INTO})\??\Z")
_ORDER: Final = _form(  # to do something, and with it no appointment: "Lösch den Zahnarzttermin am 14.2."
    rf"{_FILL}(?:{_PUT}|(?:lösch|loesch|entfern|streich|stornier|bestätig|bestaetig|vereinbar|verschieb|verleg|änder"
    r"|aender|buch|fahr|geh|bring|hol|ruf|sag|leg|erstell|schau|guck|such|zeig|frag|pass|erinner|merk|kauf|bestell"
    r"|besorg|mach|wart|komm|denk)(?:e|)|vergiss|gib|sieh|sprich|lies)\b"
)
_NEXT_TIME: Final = _form(r"beim\s+n(?:ä|ae)chsten\b")  # "Beim nächsten Termin: Versichertenkarte" is of `chat_next`
_HELLO: Final = _form(r"(?:(?:hallo|hey|hi|moss|ach|oh|so|also|ok|okay)\b[\s,.:!]*)+")
_THANKS: Final = _form(r"[\s,.!]*(?:\b(?:bitte|danke)\b[\s,.!]*)*\Z")
_ONLY_FOR_ME: Final = _form(
    r"[\s,.(]*(?:aber\s+)?\b(?:das\s+ist\s+)?(?:nur\s+(?:f(?:ü|ue)r\s+mich|bei\s+mir)|privat|geheim)\b[).]*"
)

# ---- the time ----

_HOURS: Final = "eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split()
_PART: Final = r"(?:morgens|früh|frueh|vormittags?|mittags?|nachmittags?|abends?|nachts?)"
_BEFORE: Final = r"(?:(?:für|fuer|um|ab|gegen|von|so|circa|ca\.?)\s+)*"
_DIGITS: Final = r"\d{1,2}(?:[:.]\d\d)?"
_IN_WORDS: Final = rf"(?:\d{{1,2}}|{'|'.join(_HOURS)}|ein)"
_CLOCK: Final = _form(
    rf"\b{_BEFORE}(?:(?P<half>halb|dreiviertel|viertel(?:\s+(?:vor|nach))?)\s+(?P<hour>{_IN_WORDS})(?:\s+uhr)?"
    rf"|(?P<few>\d{{1,2}}|fünf|zehn|zwanzig)\s+(?P<way>vor|nach)\s+(?P<hour2>{_IN_WORDS})(?:\s+uhr)?"
    r"|(?P<h>\d{1,2}):(?P<m>[0-5]\d)(?:\s*(?:uhr|h))?"
    r"|(?P<h2>\d{1,2})\.(?P<m2>[0-5]\d)\s*uhr"
    r"|(?<=\bum\s)(?P<h5>\d{1,2})\.(?P<m5>[0-5]\d)(?![.\d])"
    r"|(?P<h3>\d{1,2})\s*(?:uhr|h)(?:\s+(?P<m3>[0-5]\d)(?![.\d]))?"
    rf"|(?:(?<=\bum\s)|(?<=\bab\s)|(?<=\bgegen\s))(?:(?P<h4>\d{{1,2}})(?![.:]?\d|\.\s?(?:{chat_plans._MONTH_WORD})|\.\S)"
    rf"|(?P<word>{'|'.join(_HOURS)})(?:\s+uhr)?))"
    rf"(?!\w)(?:\s+(?P<part>{_PART})\b)?"
)
_SPAN: Final = _form(
    rf"\b(?P<front>{_BEFORE}|zwischen\s+)(?P<a>{_DIGITS})(?![.\d])(?P<uhr>\s*uhr)?[\s,]*"
    rf"(?:bis|-|–|(?<=\s)und(?=\s))\s*(?:um\s+)?(?P<b>{_DIGITS})(?![.\d])(?P<end>\s*uhr)?"
)
_UNTIL: Final = _form(rf"[\s,]*\bbis\s+(?:um\s+)?(?P<b>{_DIGITS})(?![.\d])(?:\s*uhr)?")
_PART_ALONE: Final = _form(rf"\b(?:am\s+)?(?P<part>{_PART})\b")
_LONG: Final = _form(
    r"[\s,(]*\b(?:f(?:ü|ue)r|dauert|dauer:?)\s+(?:(?:ca\.?|circa|etwa|ungef(?:ä|ae)hr)\s+)?"
    r"(?P<n>\d{1,3}(?:[.,]\d)?|eine\s+halbe|eineinhalb|anderthalb|eine|zwei|drei|vier)\s*(?P<unit>st(?:unden?|d)|h|min(?:uten)?)\b[.)]*"
)
_WHOLE_DAY: Final = _form(r"\b(?:ganzt(?:ä|ae)gig|ganztags|den\s+ganzen\s+tag|ganzer\s+tag|ganzen\s+tag)\b")
_ANY_TIME: Final = _form(
    r"(?:das\s+)?(?:ist\s+)?(?:egal|(?:weiß|weiss)\s+(?:ich\s+)?(?:noch\s+)?nicht|keine\s+(?:ahnung|uhrzeit)"
    r"|steht\s+noch\s+nicht\s+fest)"
)

# ---- the day ----

_FOR_DAY: Final = _form(
    rf"\bf(?:ü|ue)r\s+(?=(?:den\s+|diesen\s+|n(?:ä|ae)chsten\s+|kommenden\s+)?"
    rf"(?:\d{{1,2}}\.|(?:{'|'.join(parse._WEEKDAYS)}|heute|(?:über|ueber)?morgen)\b))"
)
_ALONE: Final = _form(rf"\b(?:am|den|zum)\s+\d{{1,2}}\.(?!\s?\d|\s?(?:{chat_plans._MONTH_WORD}))")
_WITH_DATE: Final = _form(
    rf"\b(?P<d>\d{{1,2}})\.\s?(?:(?P<m>\d{{1,2}})\.?|(?P<name>{chat_plans._MONTH_WORD})\b\.?)\s?(?P<y>\d{{4}})?"
)
# `re.IGNORECASE` takes "Aprİl" and "Samſtag" for a month and a weekday, but no table of `parse` has them
_IN_A_TABLE: Final = (*parse._WEEKDAYS, *chat_plans._SHORT_DAYS, *_HOURS, chat_plans._MONTH_WORD)
_DAY_WORD: Final = _form(rf"\b(?:{'|'.join(_IN_A_TABLE)})\b")
_ODD: Final = str.maketrans("İıſ", "Iis")
_NEXT: Final = _form(rf"\bn(?:ä|ae)chste[nr]\s+(?P<day>{'|'.join(parse._WEEKDAYS)})")
_GONE_BY: Final = _form(r"\b(?:vor)?gestern\b")

# ---- the title ----

_VISIT: Final = _form(
    r"arzt|ärzt|aerzt|praxis|\bdr\b|doktor|klinik|krankenhaus|hebamme|impfung|vorsorge|\bu\d\d?a?\b|therap|logop|orthop"
    r"|kieferorthop|physio|osteopath|röntgen|roentgen|labor\b|untersuchung|zahn"
)
_OFFICE: Final = _form(r"\bamt\b|\w+amt\b|behörde|behoerde|bürgerbüro|buergerbuero|sparkasse|\bbank\b|notar|anwalt")
_EVENT: Final = _form(  # without a day it is still clear what "Trag den Elternabend ein" wants
    r"(?:\S+\s)?\w*(?:abend|sprechtag|gespräch|friseur|turnier|fest|feier|ausflug|konzert|treffen|besuch|probe|kurs)"
)
_IS_ONE: Final = _form(r"\b\w*termine?\b")
_LEADS: Final = _form(
    r"\A(?:(?:bitte|noch|auch|mal|und|dass|also|den|die|das|der|dem|einen|eine|ein|unseren|unsere|unser|mit|für|fuer|am"
    r"|um|ist|haben|hat|habe)\s+)+(?=\S)"
)
_HAS: Final = _form(
    r"(?P<who>\S+(?:\s\S+){0,2}?)\s+(?:hat|hab|habe|haben|bekommt|bekomme|bekommen|kriegt)\s+(?P<what>.+)"
)
_HAS_FIRST: Final = _form(r"(?:hat|hab|habe|haben|bekommt|bekommen)\s+(?P<who>\S+)\s+(?P<what>.+)")
_IS_FIRST: Final = _form(r"(?:ist|sind|findet|finden|steht|beginnt)\s+(?P<what>.+?)(?:\s+(?:statt|an))?")
_IS_LAST: Final = _form(r"(?P<what>.+?)\s+(?:ist|sind|beginnt|(?:findet|finden)\s+statt|steht\s+an)")
_MUST: Final = _form(
    r"(?:(?:wir|ich)\s+(?:müssen|muessen|muss|gehen|gehe|fahren|fahre|sollen|soll|sind|bin)"
    r"|(?:müssen|muessen|muss|gehen|gehe|fahren|fahre|sollen|soll|sind|bin)\s+(?:wir|ich))\s+"
    r"(?:mit\s+(?=\S+\s+(?:zu|in)))?(?P<what>.+)"
)
_SHALL: Final = _form(r"(?P<who>\S+)\s+(?:muss|soll)\s+(?P<what>(?:zu[mr]?|ins?|beim?)\s.+)")
_TO: Final = _form(r"\A(?:zu[mr]?|beim?)\s+(?=\S)")
_WE: Final = frozenset({"ich", "wir"})
_SMALL: Final = chat_plans._set(  # the words in small letters that a title may have
    """der die das den dem des ein eine einen einem einer beim bei mit zum zur zu im in ins am an auf von vom fuer und
    oder unser unsere unseren unserem mein meine meinen meinem dr hause neuen neue neuer ersten erste zweiten zweite
    dritten"""
)
_ENDS_OPEN: Final = _SMALL - {"hause"}  # "Ruf den Kinderarzt an": no title ends like this
# With one of these it is no news of an appointment, but a report, a doubt, a change or something regular.
_NO_NEWS: Final = chat_plans._set(
    """nicht kein keine keinen vielleicht evtl eventuell ob wenn falls dass weil war waren wars wurde wurden hatte
    hatten gestern vorgestern vorhin eben bisher schon verschoben verlegt statt stattdessen abgesagt faellt aus
    doch jetzt nun seit ab bis spaetestens vorher zu offen frei geschlossen auf krank weg da urlaub fieber moss
    du dich dir jeden jede jedes immer erledigt fertig vorbei"""
)
_VERBS: Final = chat_plans._set(
    "ist bin sind kommt kommen kommst hat haben habe war geht gehen macht holt bringt nimmt"
)
_JOINS: Final = _form(r"\bals\s+\w+$|\bnummer\b|\bgeburtstag\b")
_ELSEWHERE: Final = _form(r"\berinner|\w*liste\b|\bnichts\b|\beingetragen\b")  # a reminder, another list, no order
_FACT: Final = _form(r"praxis|hebamme|\bunser|\bdr\b")  # "Trag die Praxis Muster ein": of the family, without a day
_SHORT: Final = _form(r"\b(dr|prof|fr|hr|str|nr)\.")
_NOTHING_YET: Final = chat_plans._set("was etwas das es ihn sie termine alles sowas")


@dataclass(frozen=True, repr=False)
class Wanted:
    """An appointment as far as it was read. `days`: the two that a weekday can mean today. `minutes`: None if nobody
    has said how long. `is_whole`: a whole day, or nobody knows the time."""

    title: str = ""
    day: date | None = None
    days: tuple[date, ...] = ()
    is_over: bool = False
    at: time | None = None
    minutes: int | None = None
    is_whole: bool = False
    is_two: bool = False  # two times that are no "von ... bis"


@dataclass(frozen=True, repr=False)
class _Half:
    """What moss has asked about: a piece that is missing, or the yes. Until something else is said a parent can also
    correct the day or the time."""

    wanted: Wanted
    asked_at: int
    is_kept: bool
    is_health: bool
    has_asked: bool = False  # for the time: moss does so once


@dataclass(frozen=True, repr=False)
class Said:
    """The answer, with `proposal` as the sentence before a reminder that the chat offers. `is_private`: only for its
    writer. `asks`: a piece is missing."""

    text: str
    proposal: Proposal | None = None
    is_private: bool = False
    asks: bool = False
    is_lost: bool = False  # no answer: a piece was asked for, and this message has none


_halves: dict[int, _Half] = {}  # as in `chat_family`: gone after a start, and then the parent says it once more


# ---- reading -----------------------------------------------------------------------------------------------------


def _hour(words: str) -> int:
    return int(words) if words.isdecimal() else 1 if words.lower() == "ein" else _HOURS.index(words.lower()) + 1


def _in_the_day(hour: int, minute: int, part: str, title: str) -> time | None:
    """ "um 3" is in the afternoon, "halb acht" in the morning unless something says evening. The question shows it."""
    if hour > 23:
        return None
    part = key(part)
    is_late = part.startswith(("nachmittag", "abend")) or (not part and "abend" in key(title) and hour >= 5)
    if (hour < 12 and is_late) or (0 < hour < 7 and (not part or part.startswith("mittag"))):
        hour += 12
    return time(hour, minute)


def _before_or_after(hour: int, minutes: int, part: str, title: str) -> time | None:
    """So many minutes from this hour. "halb eins" is after noon, unless something says night."""
    at = (hour * 60 + minutes) % (24 * 60)
    if hour == 1 and at < 60 and not key(part).startswith(("nacht", "morgens", "frueh")):
        at += 12 * 60
    return _in_the_day(at // 60, at % 60, part, title)


def _time_of(found: re.Match[str], part: str, title: str) -> time | None:
    part = found["part"] or part
    if found["half"] is not None:
        hour, word = _hour(found["hour"]), " ".join(key(found["half"]).split())
        before = {"halb": 30, "dreiviertel": 15, "viertel": 45, "viertel vor": 15, "viertel nach": -15}[word]
        if not 1 <= hour <= 12 and word != "viertel vor" and word != "viertel nach":
            return None
        return _before_or_after(hour, -before, part, title)
    if found["few"] is not None:
        few = {"fünf": 5, "zehn": 10, "zwanzig": 20}.get(found["few"].lower()) or int(found["few"])
        few = few if found["way"].lower() == "nach" else -few
        return _before_or_after(_hour(found["hour2"]), few, part, title) if abs(few) < 60 else None
    if found["word"] is not None:
        return _in_the_day(_hour(found["word"]), 0, part, title)
    hour, minute = next(
        (h, m) for h, m in (("h", "m"), ("h2", "m2"), ("h5", "m5"), ("h3", "m3"), ("h4", "h4")) if found[h] is not None
    )
    minutes = 0 if hour == minute else int(found[minute] or 0)
    # "03:00" and "6:20" stand for themselves, "3:30" is in the afternoon like "um 3"
    if not part and hour in ("h", "h2", "h5") and (len(found[hour]) == 2 or int(found[hour]) >= NIGHT_ENDS.hour):
        return None if int(found[hour]) > 23 else time(int(found[hour]), minutes)
    return _in_the_day(int(found[hour]), minutes, part, title)


def _cut_time(text: str) -> tuple[str, time | None, int | None, bool]:
    """The words without a time, the time, how long it takes, and whether something of it is not clear."""
    minutes_to = None
    span = next(
        (
            one
            for one in _SPAN.finditer(text)
            if (one["front"].lower().startswith("zwischen") or " und " not in one[0].lower())
            and (one["uhr"] or one["end"] or ":" in one[0] or re.search(r"\b(?:von|um|ab)\b", one["front"], re.I))
        ),
        None,
    )
    if span is not None:
        minutes_to = span["b"]
        text = f"{text[: span.start()]} um {span['a'].replace('.', ':')} Uhr {text[span.end() :]}"
    elif (until := _UNTIL.search(text)) is not None and _CLOCK.search(text) is not None:
        minutes_to = until["b"]
        text = f"{text[: until.start()]} {text[until.end() :]}"
    clocks = list(_CLOCK.finditer(text))
    part = ""
    if clocks:
        rest = f"{text[: clocks[0].start()]} {text[clocks[0].end() :]}"
        # "am Nachmittag um 3", "morgen früh um 8", but not the title "Elternabend"
        if clocks[0]["part"] is None and (alone := _PART_ALONE.search(rest)) is not None:
            part, rest = alone["part"], f"{rest[: alone.start()]} {rest[alone.end() :]}"
    else:
        rest = text
    if len(clocks) != 1:
        return rest, None, None, len(clocks) > 1 or minutes_to is not None
    at = _time_of(clocks[0], part, rest)
    if at is None or minutes_to is None:
        return rest, at, None, at is None
    hour, _, minute = minutes_to.replace(".", ":").partition(":")
    end = _in_the_day(int(hour), int(minute or 0), "", "") if int(minute or 0) < 60 else None
    if end is None:
        return rest, at, None, True
    long = (end.hour - at.hour) * 60 + end.minute - at.minute
    if long <= 0 and int(hour) <= NIGHT_ENDS.hour:  # "von 20 bis 2"
        end = time(int(hour), end.minute)
        long = (end.hour - at.hour) * 60 + end.minute - at.minute
    if long <= 0 and end <= NIGHT_ENDS:
        long += 24 * 60
    return (rest, at, long, False) if long > 0 else (rest, None, None, True)


def _cut_day(text: str, now: int) -> tuple[str, Wanted]:
    today = datetime.fromtimestamp(now, TZ).date()
    text = _FOR_DAY.sub("", text)
    if (alone := _ALONE.search(text)) is not None and (days := chat_dates._named(alone[0].strip(), now)):
        return f"{text[: alone.start()]} {text[alone.end() :]}", Wanted(day=days[0])
    cut = chat_plans._cut_day(" ".join(text.split()), now)
    if isinstance(cut.day, Day):
        return cut.text, Wanted(day=cut.day.day, is_over=cut.day.day < today)
    if isinstance(cut.day, DayAsk) and cut.day.options:
        return cut.text, Wanted(days=cut.day.options)
    if (later := _NEXT.search(text)) is not None:  # this one or the one after it: nobody knows but the parent
        read = chat_plans.read_day(later["day"], now)
        near = read.day if isinstance(read, Day) else today + timedelta(days=7)
        return cut.text, Wanted(days=(near, near + timedelta(days=7)))
    if _GONE_BY.search(text) is not None:
        return cut.text, Wanted(is_over=True)
    named = _WITH_DATE.search(text)
    if named is not None:
        try:
            month = int(named["m"]) if named["m"] else parse._MONTH_NUMBER[named["name"].lower()]
            day = date(int(named["y"] or today.year), month, int(named["d"]))
        except ValueError:  # there is no such day
            return cut.text, Wanted()
        if day < today:
            return cut.text, Wanted(is_over=True)
    return cut.text, Wanted()


def _title(text: str) -> str:
    """What is left once the order, the day and the time are gone, as a line in a calendar."""
    text = " ".join(re.sub(r"\s*,(?:\s*,)*\s*", ", ", text).split()).strip(" ,.;:!-–")
    if (has := _HAS_FIRST.fullmatch(text) or _HAS.fullmatch(text)) is not None:
        what = _LEADS.sub("", has["what"], count=1)
        who = _LEADS.sub("", has["who"], count=1)
        text = what if key(who) in _WE else f"{who}: {what}"
    elif (found := _MUST.fullmatch(text) or _IS_FIRST.fullmatch(text) or _IS_LAST.fullmatch(text)) is not None:
        text = _TO.sub("", found["what"])
    elif (found := _SHALL.fullmatch(text)) is not None:
        text = f"{found['who']}: {_TO.sub('', found['what'])}"
    text = _LEADS.sub("", text, count=1).strip(" ,.;:!-–")
    return entry_title(text[:1].upper() + text[1:])


def _cut_long(text: str) -> tuple[str, int | None]:
    """ "für 2 Stunden", "dauert 30 Minuten"."""
    if (found := _LONG.search(text)) is None:
        return text, None
    words = {"eine halbe": 0.5, "eineinhalb": 1.5, "anderthalb": 1.5, "eine": 1, "zwei": 2, "drei": 3, "vier": 4}
    n = words.get(" ".join(found["n"].lower().split())) or float(found["n"].replace(",", "."))
    minutes = int(n if found["unit"].lower().startswith("m") else n * 60)
    if not 0 < minutes <= 24 * 60:
        return text, None
    return f"{text[: found.start()]} {text[found.end() :]}", minutes


def _read(text: str, now: int) -> tuple[Wanted, str]:
    """All that this text says of an appointment, and the words of its title as they were typed."""
    text = _DAY_WORD.sub(lambda word: word[0].translate(_ODD), text)
    is_whole = _WHOLE_DAY.search(text) is not None
    rest, long = _cut_long(_WHOLE_DAY.sub(" ", text))
    rest, at, minutes, is_unclear = _cut_time(rest)
    rest, found = _cut_day(rest, now)
    is_whole = is_whole and at is None and not is_unclear
    # a second day that is left: "am 3. und 10.2."
    is_two = (is_unclear and len(_CLOCK.findall(text)) > 1) or (found.day is not None and bool(_WITH_DATE.search(rest)))
    minutes = None if at is None else minutes or long
    found = replace(found, title=_title(rest), at=at, minutes=minutes, is_whole=is_whole, is_two=is_two)
    return _on_its_day(found, now), rest


def _on_its_day(found: Wanted, now: int) -> Wanted:
    """The weekday of today is the one in a week if its time is over. Today at a time that is over is over."""
    here = datetime.fromtimestamp(now, TZ)
    if found.days and found.at is not None and found.at <= here.time():
        return replace(found, day=found.days[-1], days=())
    if found.day == here.date() and found.at is not None and found.at <= here.time():
        return replace(found, is_over=True)
    return found


def _after_hello(text: str) -> str:
    line = " ".join(text.split())
    return line[found.end() :] if (found := _HELLO.match(line)) is not None else line


def _bare(line: str) -> str:
    """Without what only says for whom it is, and without a thank-you behind it."""
    return _THANKS.sub("", _ONLY_FOR_ME.sub("", chat_plans._for_me(line)[0]))


def _ordered(text: str, now: int) -> Wanted | None:
    """The appointment in an order to enter it. None: it is none, or something else is to be kept."""
    if len(text) > MOST_CHARS:
        return None
    bare = _bare(_after_hello(text))
    if _NEXT_TIME.match(bare) or chat_plans._REGULAR.search(bare) is not None or "dass" in chat_plans._words(bare):
        return None
    found, rest = _read(re.sub(r"\s*:(?!\d)\s*", " : ", bare), now)  # else the colon behind a day goes with it
    if (order := _thing(rest)) is None:
        return None
    what, is_loose = _AROUND.sub("", order[0]).replace(" : ", ": "), order[1]
    if thinking.spans_in(_SPAN.sub(" ", bare), datetime.fromtimestamp(now, TZ).date()):
        return None  # several days: that is no single appointment
    found = replace(found, title=_title(what))
    has_day = bool(found.day or found.days or found.is_over)
    if key(found.title) in ("mich", "dich"):
        return None
    if {*chat_plans._words(found.title)} <= _NOTHING_YET:
        found = replace(found, title="")
    if is_loose and _ORDER.match(bare) is not None:
        return None  # "Schau in den Kalender", "Lösch den Zahnarzt am 14.2. in den Kalender"
    if is_loose and found.title and not _is_a_title(found.title, is_small=text == text.lower()):
        return None  # "Jonas soll den Zahnarzt eintragen"
    is_named = _CALENDAR.search(bare) is not None or _IS_ONE.search(bare) is not None
    if is_named or found.at is not None or found.is_whole:
        return found
    if _JOINS.search(what) is not None or {*chat_plans._words(what)} & _VERBS:
        return None  # "Trag Ben als Kind ein", "Trag ein: Am Freitag ist Oma da"
    if not has_day and _FACT.search(what) is not None:
        return None
    return found if has_day or _VISIT.search(what) is not None or _EVENT.fullmatch(found.title) is not None else None


def _thing(rest: str) -> tuple[str, bool] | None:
    """The title in an order without its day and time, as typed. None: it is no order to enter something. The second:
    the order stands only behind it, so it can be something else: "Jonas soll den Zahnarzt eintragen"."""
    calendar = _CALENDAR.search(rest)
    text = " ".join(_CALENDAR.sub(" ", rest).split()).strip(" ,;.")
    if _ELSEWHERE.search(text) is not None:
        return None
    if (found := _NAMED.match(text)) is not None and (found[0].strip(": ") or calendar is not None):
        return text[found.end() :], False
    if (found := _THAT.search(text)) is not None and (found["ein"] or calendar is not None):
        return text[: found.start()], True
    end = _AT_THE_END.search(text)
    is_entered = end is not None and (calendar is not None or key(end["word"]) == "eintragen")
    if (found := _ASKS.match(text)) is not None:
        return (text[found.end() : end.start()], False) if end is not None and is_entered else None
    if (found := _PUTS.match(text)) is not None:
        what = text[found.end() :]
        # the "ein" of "trag ... ein" is the last one: the first can belong to the title, "ein Elterngespräch"
        ein = (_EIN.search(what) or _EIN_FIRST.match(what)) if key(found["put"]).startswith("trag") else None
        if ein is None:
            return None if calendar is None else (what, False)
        return f"{what[: ein.start()]} {what[ein.end() :]}".strip(" ,:"), False
    if re.search(r":(?!\d)", text) is not None:
        return None  # "Kopf leeren: ... eintragen", "Neuer Termin beim Zahnarzt: Zähne putzen"
    if (found := _NEW.match(text)) is not None:
        return text[found.end() :], True
    if end is not None and is_entered:
        return text[: end.start()], True
    return None if calendar is None or calendar["into"].lower() == "im" or "?" in rest else (text, True)


def _told(text: str, now: int) -> Wanted | None:
    """The appointment in a sentence that only tells of one: "Kinderarzt Freitag 9 Uhr". In doubt None."""
    if len(text) > MOST_CHARS or "\n" in text.strip() or chat_plans._is_question(text):
        return None
    parted = re.search(r"[.!;]\s+\S", _WITH_DATE.sub(" ", _SHORT.sub(r"\1", text)))
    if parted is not None or chat_plans._REGULAR.search(text) is not None or _ORDER.match(_after_hello(text)):
        return None
    found, rest = _read(_bare(text), now)
    is_one = _IS_ONE.search(text) is not None
    if not found.title or found.is_over or found.is_two or not (found.day or found.days):
        return None
    if found.at is None and not found.is_whole and not is_one and _VISIT.search(found.title) is None:
        return None
    left = rest
    if (span := _SPAN.search(text)) is not None:
        left = left.replace(span[0], " ")
    typed = {*chat_plans._words(_CLOCK.sub(" ", _UNTIL.sub(" ", _SPAN.sub(" ", text))))}
    if typed & _NO_NEWS or {*chat_plans._words(left)} & _NO_NEWS:
        return None
    return found if _is_a_title(found.title, is_small=text == text.lower()) else None


def _is_a_title(title: str, *, is_small: bool) -> bool:
    """Only things and names, no sentence of its own. `is_small`: typed without any capital letter."""
    words = chat_plans._WORD.findall(title)
    if not words or len(words) > MOST_WORDS or key(words[-1]) in _ENDS_OPEN:
        return False
    if is_small:
        return _VISIT.search(title) is not None and all(matching.doing_of(word) is None for word in words)
    return all(word[0].isupper() or word[0].isdigit() or key(word) in _SMALL for word in words)


# ---- the way to the yes ------------------------------------------------------------------------------------------


def _waiting(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> _Half | None:
    """What moss has asked about, if that is still the last thing its writer could read."""
    is_open = is_waiting(conn, member_id, now, knew)
    half = _halves.pop(member_id, None)
    return half if is_open else None


def is_waiting(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> bool:
    """Would the next words of this parent be about an appointment? Asking changes nothing."""
    half = _halves.get(member_id)
    if half is None or not 0 <= now - half.asked_at <= confirm.TTL_SECONDS:
        return False
    return receipt.is_last(conn, member_id, half.asked_at, now, knew)


def claim(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None, *, is_kept: bool, stays_here: bool
) -> Said | None:
    """An order, or the answer to the last question about one. None: it is something else.

    `is_kept`: the parent wants to keep it. `stays_here`: nothing of the message may go to Claude."""
    half = _waiting(conn, member_id, now, knew)
    if (found := _ordered(text, now)) is not None:
        if not found.title:
            return Said(WHAT_TEXT)
        found = replace(found, title=_with_names(conn, member_id, found.title))
        is_ours = (its := _CALENDAR.search(text)) is None or _OURS.fullmatch(its["whose"] or "") is not None
        is_kept |= not is_ours or _ONLY_FOR_ME.search(text) is not None
        half = _Half(found, now, is_kept, stays_here or _is_health(conn, member_id, text, found))
        return _go_on(conn, member_id, half, now)
    if half is None:
        return None
    if _ONLY_FOR_ME.fullmatch(_NO_BUT.sub("", text.strip(" !"), count=1)) is not None:
        return _go_on(conn, member_id, replace(half, asked_at=now, is_kept=True, has_asked=False), now)
    if (said := confirm.read_answer(text)) is not None:
        # a yes is none to "an welchem Tag": the same question once more
        return (
            _go_on(conn, member_id, replace(half, asked_at=now, has_asked=False), now)
            if said.yes
            else Said(NOTHING_TEXT)
        )
    if (more := _completed(half, text, now)) is None:
        was = half.wanted
        is_open = was.day is None or (was.at is None and not was.is_whole)
        return Said("", is_lost=True) if is_open else None
    return _go_on(
        conn,
        member_id,
        replace(more, asked_at=now, is_kept=half.is_kept or is_kept or _ONLY_FOR_ME.search(text) is not None),
        now,
    )


def offer(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    *,
    is_kept: bool,
    stays_here: bool,
    is_whole: bool = False,
) -> Said | None:
    """Shall moss enter what this message only tells? Nobody else has made anything of it. `is_whole`: only if it says
    the day and the time."""
    if (found := _told(text, now)) is None or (is_whole and (found.at is None or not (found.day or found.days))):
        return None
    found = replace(found, title=_with_names(conn, member_id, found.title))
    return _go_on(
        conn, member_id, _Half(found, now, is_kept, stays_here or _is_health(conn, member_id, text, found)), now
    )


def _with_names(conn: sqlite3.Connection, member_id: int, title: str) -> str:
    """ "zahnarzt für mika" with the name as the family writes it. Only names that this parent may read."""
    facts = [one.content for one in memory.entries(conn, member_id, "fact", "active")]
    names = [name for one in facts if isinstance(one, memory.Fact) for name in (one.name, *one.nicknames)]
    known = {key(word): word for name in names for word in name.split()}
    words = [known.get(key(word), word) if word.islower() and word not in _SMALL else word for word in title.split(" ")]
    return entry_title(" ".join(words))


def _is_health(conn: sqlite3.Connection, member_id: int, text: str, found: Wanted) -> bool:
    """For the mark of the entry. The small model is asked here, where a parent waits for the answer: what it says now
    is stored, and nobody has to ask it again after a start."""
    return any([chat_plans._is_health(conn, member_id, one, found.day) for one in (text, found.title)])


_NO_BUT: Final = _form(r"\A(?:(?:nein|nee?|nö|doch|ach|sorry|halt|stimmt|moment)[\s,.!]+)+")
_SAYS_NOTHING: Final = chat_plans._set(
    "am um der den das es ist dann bitte uhr also erst nur und so ja jetzt doch lieber"
)


def _completed(half: _Half, text: str, now: int) -> _Half | None:
    """With the day or the time in this message, if there is nothing else in it."""
    if len(text) > MOST_CHARS:
        return None
    said = _ONLY_FOR_ME.sub("", _NO_BUT.sub("", text.strip(" !"), count=1)).strip()
    said = re.sub(r"\A(\d{1,2})\.(1[3-9]|[2-5]\d)\Z", r"\1:\2", said)  # there is no such month
    said = said if re.search(r"\b(?:am|den|der)\s+\d{1,2}\.\Z", said) else said.rstrip(" .")
    was = half.wanted
    has_day = was.day is not None
    if has_day and half.has_asked and was.at is None and not was.is_whole:
        if _ANY_TIME.fullmatch(said):
            return replace(half, wanted=replace(was, is_whole=True))
        said = re.sub(rf"\A(\d{{1,2}}(?:[:.]\d\d)?|{'|'.join(_HOURS)})\Z", r"um \1", said, flags=re.IGNORECASE)
        said = re.sub(r"\A(\d{1,2}(?::\d\d)?)\s*(bis|-|–)\s*(\d{1,2}(?::\d\d)?)\Z", r"von \1 bis \3 Uhr", said)
    new, rest = _read(said, now)
    if not {*chat_plans._words(rest)} <= _SAYS_NOTHING:
        return None
    if new.day is None and not (new.days or new.is_over or new.at or new.is_whole):
        return None
    if new.day is None and not new.days and not new.is_over:
        new = replace(new, day=was.day, days=was.days, is_over=was.is_over)
    if new.at is None and not new.is_whole:
        new = replace(new, at=was.at, minutes=was.minutes, is_whole=was.is_whole)
    elif new.minutes is None and was.at is not None:
        new = replace(new, minutes=was.minutes)
    is_over = new.is_over or (new.day is not None and new.day < datetime.fromtimestamp(now, TZ).date())
    return replace(half, wanted=_on_its_day(replace(new, title=was.title, is_over=is_over), now))


def _is_for_one(conn: sqlite3.Connection, member_id: int, title: str) -> bool:
    """Is it a present or a surprise? In doubt yes: both read that calendar, and moss takes nothing out of it."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return True
    text = thinking.Reader(names).read(title)
    if thinking.is_about_a_present(text) or thinking.gift_for_the_day([title], names) is not None:
        return True
    is_visit = any(form.search(title) is not None for form in (_VISIT, _OFFICE, _IS_ONE))
    return text.is_for_one_parent() and not is_visit  # "Ring für Erika", but not "Zahnarzt für Jonas"


def _go_on(conn: sqlite3.Connection, member_id: int, half: _Half, now: int) -> Said:
    """The next question about it, or why it is not entered."""
    chat_plans.end_talk(member_id)
    found, today = half.wanted, datetime.fromtimestamp(now, TZ).date()
    if found.is_two:
        return Said(ONE_BY_ONE_TEXT)
    if found.is_over:
        return Said(OVER_TEXT)
    is_private = half.is_kept or _is_for_one(conn, member_id, found.title)
    if found.day is None:
        _halves[member_id] = half
        if found.days:
            days = " oder ".join(chat_plans.day_words(day, today) for day in found.days)
            return Said(f"Welcher Tag: {days}?", asks=True)
        example = chat_plans._typed_day(today + timedelta(days=30), now)
        return Said(WHICH_DAY_TEXT.format(day=example), asks=True)
    if is_private or store.target_calendar(conn) is None:
        why = ONLY_SHARED_TEXT if is_private else NOT_SET_UP_TEXT
        return Said(why, _reminder(found, now), is_private=is_private)
    if (there := _same(conn, found)) is not None:
        return Said(f"Das steht schon im Kalender: {_line(there, today)}.")
    if found.at is None and not found.is_whole:
        if half.has_asked:
            return Said(NOTHING_TEXT)
        _halves[member_id] = replace(half, has_asked=True)
        return Said(WHAT_TIME_TEXT, asks=True)
    at = None if found.at is None else f"{found.at:%H:%M}"
    minutes = None if found.at is None else found.minutes or AN_HOUR
    entering = Entering(found.title, found.day, at, minutes, half.is_health)
    if not confirm.gather(conn, member_id, Gathered("enter", entering), now):
        raise RuntimeError("nothing to ask about")
    _halves[member_id] = half
    says = _line(Appointment(found.day, found.title, found.at), today, _ends(found))
    return Said(below(f"{says}.", _beside(conn, member_id, found), ASK_TEXT))


def _ends(found: Wanted) -> str:
    """Only if a parent has said how long."""
    if found.at is None or found.minutes is None:
        return ""
    return f" bis {datetime.combine(date.min, found.at) + timedelta(minutes=found.minutes):%H:%M}"


def _line(one: Appointment, today: date, until: str = "") -> str:
    """ "So, 14.02., 10:00: Folgetermin", with its year if that is not clear."""
    year = f"{one.day.year}" if one.day - today > timedelta(days=180) else ""
    when = "ganztägig" if one.at is None else f"{one.at:%H:%M}{until}"
    return f"{chat_plans._WEEKDAYS[one.day.weekday()]}, {one.day:%d.%m.}{year}, {when}: {one.title}"


def _same(conn: sqlite3.Connection, found: Wanted) -> Appointment | None:
    """The same thing in a calendar of both, at this time or if one of them has none."""
    assert found.day is not None  # noqa: S101 - `_go_on` has asked for it
    keys = chat_dates._keys(found.title)
    there = (one for one in briefing.shared_appointments(conn, found.day, found.day) if one.day == found.day)
    return next(
        (
            one
            for one in there
            if chat_dates._keys(one.title) == keys and (None in (one.at, found.at) or one.at == found.at)
        ),
        None,
    )


def _beside(conn: sqlite3.Connection, member_id: int, found: Wanted) -> str:
    """One line at most: a day that can hardly be right, or what this parent has at that time."""
    assert found.day is not None  # noqa: S101 - as above
    is_shut = _VISIT.search(found.title) is not None or _OFFICE.search(found.title) is not None
    if found.day.weekday() == 6 and is_shut:
        return SUNDAY_TEXT
    if found.at is None:
        return ""
    begin = datetime.combine(found.day, found.at)
    end = begin + timedelta(minutes=found.minutes or AN_HOUR)
    for one in briefing.appointments(conn, member_id, found.day, found.day):
        if one.at is None or one.day != found.day or chat_dates.beside(conn, member_id, one):
            continue
        other = datetime.combine(one.day, one.at)  # moss knows only when it begins
        if begin < other + timedelta(minutes=AN_HOUR) and other < end:
            return f"Um {one.at:%H:%M} steht da schon {quote(one.title)}."
    return ""


def _reminder(found: Wanted, now: int) -> Proposal:
    """In the evening before it, or an hour before if that is over: at its own time it would be too late."""
    assert found.day is not None  # noqa: S101 - as above
    today = datetime.fromtimestamp(now, TZ).date()
    text = _line(Appointment(found.day, found.title, found.at), today).partition(": ")[0]
    text = text.removesuffix(", ganztägig")
    begin = datetime.combine(found.day, found.at or EARLY, TZ)
    before = datetime.combine(found.day - timedelta(days=1), time(18), TZ)
    tries = (before, (begin.astimezone(UTC) - timedelta(hours=1)).astimezone(TZ), begin)
    at = next((one for one in tries if one.timestamp() > now + 60), begin)
    return Proposal(at, f"{found.title} ({text})")


# ---- after the yes, and in the briefings ---------------------------------------------------------------------------


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The database has it. The service of the calendar is told here, so after the yes is stored and not before."""
    _halves.pop(member_id, None)
    if done.left:
        return ""
    if not done.days:
        return f"{quote(done.texts[0])} steht inzwischen schon da."
    _call_the_service(conn)
    says = DONE_TEXT if store.target_problem(conn) is None else WAITS_TEXT
    here = datetime.fromtimestamp(now, TZ)
    if done.days[0] == here.date():
        return says  # no briefing comes before it
    # the briefing of a Sunday, at 18:00, tells the week from Monday on
    sunday = here.date() + timedelta(days=6 - here.weekday() + (7 if here.weekday() == 6 and here.hour >= 18 else 0))
    when = "im Briefing für die Woche und am Morgen" if done.days[0] > sunday else "am Morgen"
    return f"{says} {TOLD_TEXT.format(when=when)}"


def _call_the_service(conn: sqlite3.Connection) -> None:
    """`moss-calendar.path` waits for this file. Without it the entry leaves with the next reading."""
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if path:
        Path(path).with_name(FLAG).touch(mode=0o600)


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What begins early tomorrow, and once what does not get through to Google."""
    tomorrow = today + timedelta(days=1)
    early = [
        one
        for one in briefing.appointments(conn, member_id, tomorrow, tomorrow)
        if one.day == tomorrow and one.at is not None and one.at < EARLY
    ]
    says = partial(chat_dates.beside, conn, member_id)
    lines = [Line(briefing._clock(one, today, says, title=briefing._plain), under=EARLY_TEXT) for one in early]
    late = store.late_entries(conn, member_id, now - LATE)
    if late:
        ats = [None if one.at is None else time.fromisoformat(one.at) for one in late]
        those = [Appointment(date.fromisoformat(one.day), one.title, at) for one, at in zip(late, ats, strict=True)]
        lines.append(Line(LATE_TEXT.format(what="; ".join(_line(one, today) for one in those))))
    if late and (why := WHY_TEXTS.get(store.target_problem(conn) or "")) is not None:
        lines.append(Line(why))

    def sent(shown: tuple[int, ...]) -> None:
        store.set_late_told(conn, [one.id for one in late], today.isoformat())

    return Part(None, tuple(lines), sends=True, sent=sent) if lines else None
