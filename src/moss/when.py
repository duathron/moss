"""The days and clock times that the words of a parent name: the one reader for them (part W13-1).

`chat_plans.read_day` reads words that are one day and nothing else. `days_meant` adds what may be several ("nächste
Woche", "nächsten Freitag"), and `read` finds all days and times in a whole message. Nobody has to understand the rest
of it: what speaks of a time and was not worked out is told by `is_day_open` and `is_time_open`, so that a caller does
not take it for "nobody has said a day".
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import chat_plans, parse, words
from moss.chat_plans import Day, key
from moss.scheduler import TZ

type Days = tuple[date, ...]


def _form(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# ---- a clock time ------------------------------------------------------------------------------------------------

NIGHT_ENDS: Final = time(6)  # as in `calendar`: an evening may last so long
_HOURS: Final = "eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split()
_PART: Final = r"(?:morgens|früh|frueh|vormittags?|mittags?|nachmittags?|abends?|nachts?)"
_BEFORE: Final = r"(?:(?:für|fuer|um|ab|gegen|von|so|circa|ca\.?)\s+)*"
_DIGITS: Final = r"\d{1,2}(?:[:.]\d\d)?"
_IN_WORDS: Final = rf"(?:\d{{1,2}}|{'|'.join(_HOURS)}|ein)"
_CLOCK: Final = _form(
    rf"\b{_BEFORE}(?:(?P<half>halb|dreiviertel|viertel(?:\s+(?:vor|nach))?)\s+(?P<hour>{_IN_WORDS})(?:\s+uhr)?"
    rf"|(?P<few>\d{{1,2}}|fünf|zehn|zwanzig)\s+(?P<way>vor|nach)\s+(?P<to_half>halb\s+)?(?P<hour2>{_IN_WORDS})(?:\s+uhr)?"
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


def spans(text: str) -> Iterator[re.Match[str]]:
    """ "von 3 bis 5", "15-18 Uhr", "zwischen 9 und 11". Not "2-3 Kuchen"."""
    for one in _SPAN.finditer(text):
        if " und " in one[0].lower() and not one["front"].lower().startswith("zwischen"):
            continue
        if one["uhr"] or one["end"] or ":" in one[0] or re.search(r"\b(?:von|um|ab)\b", one["front"], re.IGNORECASE):
            yield one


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
        few = (few if found["way"].lower() == "nach" else -few) - (30 if found["to_half"] else 0)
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


# ---- a day -------------------------------------------------------------------------------------------------------

_BEFORE_DAY: Final = _form(r"(?:(?:am|an|vom|von|auf|zum|f(?:ü|ue)r|de[nmr])\s+)+")
_DAY_OF_MONTH: Final = _form(r"(?:am|vom|zum|auf|de[nm])(?: de[nm])? (\d{1,2})\.")
_WEEK: Final = _form(r"(?:in der )?(?:(diese)|n(?:ä|ae)chste|kommende)[nr]? woche")
_COMING: Final = _form(  # this one or the one after it: nobody knows but the parent
    rf"(?:((?:ü|ue)ber)?n(?:ä|ae)chste|kommende)[snmr]? ({'|'.join(parse._WEEKDAYS)}|wochenende)"
)
_WEEKEND: Final = _form(r"(?:das |dieses |übers )?wochenende")


def days_meant(words: str, now: int) -> Days:
    """The days these words can mean: one, two for the weekday of today, seven for a week. () if they name none."""
    today = datetime.fromtimestamp(now, TZ).date()
    if (week := _WEEK.fullmatch(words)) is not None:
        monday = today - timedelta(days=today.weekday()) + timedelta(days=0 if week[1] else 7)
        return tuple(day for n in range(7) if (day := monday + timedelta(days=n)) >= today)
    if (alone := _DAY_OF_MONTH.fullmatch(words)) is not None:
        days = (today + timedelta(days=n) for n in range(62))
        return next(((day,) for day in days if day.day == int(alone[1])), ())
    words = _BEFORE_DAY.sub("", words, count=1)
    if _WEEKEND.fullmatch(words) is not None:
        return tuple(sorted(today + timedelta(days=(name - today.weekday()) % 7) for name in (5, 6)))
    if (coming := _COMING.fullmatch(words)) is not None:
        names = (5, 6) if coming[2].lower() == "wochenende" else (parse._WEEKDAYS.index(coming[2].lower()),)
        near = [today + timedelta(days=(name - today.weekday()) % 7 or 7) for name in names]
        weeks = (1, 2) if coming[1] else (0, 1)
        return tuple(sorted(day + timedelta(weeks=n) for day in near for n in weeks))
    if far := parse.weekday_far(words, today):
        return far
    read = chat_plans.read_day(words, now)
    return (read.day,) if isinstance(read, Day) else read.options


# ---- a whole message ---------------------------------------------------------------------------------------------

_LONGEST: Final = 6  # words that name one day
_SHORT: Final = _form(  # "am Mo", "Mo bis Mi", not "so um 7"
    r"\b(?:(?<=\bam )|(?<=\bbis )|(?<=\bab )|(?<=\bvom )|(?<=\bzum )"
    r"|(?=\w\w\.? (?:bis|und|oder|um|früh|abend)\b)(?!so))"
    r"(mo|di|mi|do|fr|sa|so)\b\.?"
)
_FROM_NOW: Final = _form(rf"\b{parse._REL.pattern}(?!\w)")
_ONE_MONTH: Final = _form(  # "3. bis 10. März", "15.-19.2."
    rf"(\d{{1,2}})\.? ?(bis(?: zum)?|und|oder|-|–|/) ?(\d{{1,2}})\.( ?)(\d{{1,2}}\.|(?:{chat_plans._MONTH_WORD})\b)"
)
_TWO_DAYS: Final = _form(  # "am 20. oder 21.", "vom 15. bis 19."
    rf"\b(am|vom|den) (\d{{1,2}})\.? ?(bis|und|oder|-|–|/) ?(\d{{1,2}})\.(?! ?(?:\d|(?:{chat_plans._MONTH_WORD})\b))"
)
_FROM: Final = _form(r"(?:ab|bis|seit)(?: zum| dem)? ")
_ENDS: Final = " ,;:!?()„“.-–"
_OF_A_CLOCK: Final = frozenset(map(key, parse._PARTS)) | chat_plans._set(
    "uhr min minute minuten std stunde stunden viertelstunde viertel dreiviertel mitternacht"
)
_BEFORE_AN_ORDINAL: Final = chat_plans._set("am zum vom ab bis")
_OF_A_DAY: Final = chat_plans._set("tag tage tagen mo di mi do fr sa")
_GONE_BY: Final = _form(  # "voriges Jahr", "letzten Freitag", "vor zwei Wochen": over, so no day that anybody means now
    rf"\b(?:(?:im|am|in|zu|vom|seit)\s+(?:de[mnr]\s+)?)?(?:letzte|vorige|vergangene)[nrsm]?\s+"
    rf"(?:{'|'.join(parse._WEEKDAYS)}|{parse._SPAN_OF_DAYS}{parse._ENDING}|wochenende|{parse._FEAST}{parse._ENDING})\b"
    rf"|\bvor\s+(?:\d+|eine[mnr]?|zwei|drei|vier|fünf|sechs|ein paar|einigen)\s+"
    rf"(?:tag|{parse._SPAN_OF_DAYS}){parse._ENDING}\b"
)


@dataclass(frozen=True, repr=False)
class Read:
    """`days`: every one that is named, both if the words may mean two. `times`: for each clock time what it may be:
    "um 5" is in the morning or in the afternoon. `is_day_named`: False if only a clock time stands for them: "um 9" is
    today or tomorrow, but the parent has not said so. `rest`: the text without them."""

    days: frozenset[date]
    times: tuple[frozenset[time], ...]
    is_day_named: bool
    is_day_open: bool
    is_time_open: bool
    rest: str


def read(text: str, now: int) -> Read:
    here, text = datetime.fromtimestamp(now, TZ), " ".join(chat_plans._one_form(text).split())
    days, times = set[date](), list[frozenset[time]]()

    text = _SHORT.sub(lambda m: next(one for one in parse._WEEKDAYS if one.startswith(m[1].lower())), text)
    text = re.sub(r"\b(\d{1,2})te[nrs]?\b", r"\1.", _GONE_BY.sub(" | ", text))  # "den 18ten"

    def from_now(m: re.Match[str]) -> str:  # "in einer Stunde" says the day too
        at = None if m["day"] else parse.parse_when(m[0], here)
        if not isinstance(at, datetime):
            return m[0]
        days.add(at.date())
        times.append(frozenset({at.time()}))
        return " | "

    text, found = clocks(_FROM_NOW.sub(from_now, text))
    times += found
    parts = {key(word) for word in re.findall(r"\w+", chat_plans._spelled(text, here.date()))} & _OF_A_CLOCK
    text = _ONE_MONTH.sub(r"\1.\4\5 \2 \3.\4\5", _TWO_DAYS.sub(r"\1 \2. \3 am \4.", text))
    pieces, rest, start = text.split(), list[str](), 0
    while start < len(pieces):
        end = start
        while end < min(len(pieces), start + _LONGEST) and _may_be_of_a_day(pieces[end]):
            end += 1
        while end > start and not (named := _days_of(" ".join(pieces[start:end]).strip(_ENDS[:-3]), now)):
            end -= 1
        if end > start:
            days |= _behind(named) if rest and key(rest[-1]) == "nach" else named
            rest.append("|")
        else:
            rest.append(pieces[start])
        start = max(end, start + 1)
    left = [word for piece in rest for word in re.findall(r"[\w.]+", piece) if word.strip(".")]
    is_open = any(_speaks_of_a_day(word, before) for before, word in zip(["", *left], left, strict=False))
    is_named = bool(days)
    if times and not days and not is_open:  # "um 9" in the evening is the next morning
        days |= {here.date(), here.date() + timedelta(days=1)}
    shifted = any(parse.shifts_time(a) and parse.is_time_word(b) for a, b in zip(left, left[1:], strict=False))
    is_time_open = shifted or bool(parts and not times)
    return Read(frozenset(days), tuple(times), is_named, is_open, is_time_open, " ".join(rest))


def clocks(text: str) -> tuple[str, list[frozenset[time]]]:
    """The text without its clock times, and for each of them what it may be."""
    for one in [*spans(text)]:
        both = " ".join(f"um {one[end].replace('.', ':')} Uhr" for end in ("a", "b"))
        text = text.replace(one[0], f" {both} ", 1)
    text = _UNTIL.sub(lambda m: f" um {m['b'].replace('.', ':')} Uhr", text)
    found = []
    for m in _CLOCK.finditer(text):
        at, typed = _time_of(m, "", ""), next(filter(None, map(m.group, _HOUR_GROUPS)))
        if at is None:
            continue
        is_sure = m["part"] or (typed.isdecimal() and (int(typed) > 12 or typed.startswith("0")))
        found.append(frozenset({at} if is_sure else {at, at.replace(hour=(at.hour + 12) % 24)}))
    return _CLOCK.sub(" | ", text), found


_HOUR_GROUPS: Final = ("h", "h2", "h3", "h4", "h5", "hour", "hour2", "word")


def _may_be_of_a_day(piece: str) -> bool:
    return chat_plans._is_day_word(piece) or parse.names_time(piece.strip(_ENDS)) or key(piece) in ("einer", "einem")


_NEXT_WEEK: Final = _form(r"\b(?:n(?:ä|ae)chste|kommende)[nr]? woche\b")
_NIGHT: Final = 4  # hours: until then it is still the day before for whoever has not slept


def _days_of(named: str, now: int) -> set[date]:
    """What the words may mean. In the night "morgen" may be the day that has begun already, and on a Sunday "nächste
    Woche" may be the one that begins tomorrow or the one after it."""
    here = datetime.fromtimestamp(now, TZ)
    days = _days_at(named, here)
    if days and here.hour < _NIGHT:
        days |= {day for day in _days_at(named, here - timedelta(hours=_NIGHT)) if day >= here.date()}
    return days


def _behind(named: set[date]) -> set[date]:
    """ "nach dem Wochenende" is the Monday: the day when these are over."""
    return {day + timedelta(days=1) for day in named} - named


def _days_at(named: str, here: datetime) -> set[date]:
    named = f"am {named[m.end() :]}" if (m := _FROM.match(named)) else named
    is_short = re.fullmatch(r".* \d{1,2}", named) is not None  # "am 20" without its point
    days = {*days_meant(f"{named}." if is_short else named, int(here.timestamp()))}
    if days == {here.date()} and _DAY_OF_MONTH.fullmatch(f"{named}." if is_short else named):
        # "am 30.", said on the 30th: today or that of the next month, and nobody knows but the parent
        ahead = (here.date() + timedelta(days=n) for n in range(1, 62))
        days.add(next(day for day in ahead if day.day == here.day))
    if here.weekday() == 6 and _NEXT_WEEK.search(named):
        days |= {day + timedelta(days=7) for day in days}
    return days


def _speaks_of_a_day(word: str, before: str) -> bool:
    bare = word.strip(".")
    if key(bare) in _OF_A_CLOCK:
        return False
    if chat_plans._names_a_day([word]) or parse.names_time(bare) or key(bare) in _OF_A_DAY:
        return True
    if parse.is_ordinal(bare):  # "am dritten", but not "das erste ist erledigt"
        return key(before) in _BEFORE_AN_ORDINAL
    if key(bare).endswith(parse._WEEKDAYS):  # "Ostermontag"
        return True
    return (
        len(bare) > 4
        and not words.is_known(bare, False)
        and any(chat_plans._is_slip(key(bare), key(name)) for name in (*parse._WEEKDAYS, *parse._DAY_OFFSET))
    )
