"""Which parent goes to an appointment (part W9-11): "zum Elternabend geh ich, Jonas bleibt bei den Kindern".

- Only appointments that both parents read, and only a sentence of which every word is understood. Nothing about health
  or about something that shall stay private: such a message goes on as if this file did not exist.
- It is stored after a yes (`keep.set_goes`), for one day: the next one if the appointment comes every week. "Ich geh
  doch nicht" takes it away after a yes too, and `zurück` takes that back.
- moss names sentences that can be sent as they stand. Only `offer` makes them and only `_offered` reads them, before
  everything else: with the whole title and its day no step can be meant. There a "nicht" counts at once. If only the
  day does not fit, moss names the right one: the calendar may have moved the appointment since.
- The other parent reads it once in the morning if it says something about them, with the sentence that undoes it.
- Who takes, brings or fetches a child without an appointment is nothing moss can keep. It says so (`cannot`).
- Nothing here goes to Claude, neither what is stored nor a sentence that was read here.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Final, Literal, NamedTuple

from moss import briefing, chat_dates, chat_known, chat_plans, confirm, keep, matching, memory, scheduler, store
from moss.brain import Engine
from moss.briefing import Appointment, Line, Part
from moss.chat_dates import _Thing
from moss.chat_plans import day_words, key
from moss.cli_text import BACK_HINT, GATHERED_TEXT, quote
from moss.keep import Done, SaidGoes
from moss.memory import AskedGoes, Fact, Gathered, Goes
from moss.scheduler import TZ

EVERY_TEXT: Final = "Jede Woche kann ich mir das noch nicht merken, nur für einen Tag."
EXAMPLE_TEXT: Final = " Schreib zum Beispiel: "
CANNOT_TEXT: Final = (
    "Wer wann ein Kind nimmt, bringt oder holt, kann ich mir nicht merken. "
    "Als Erinnerung geht es: Erinnere mich am … um … Uhr an …"
)
TOO_LATE_TEXT: Final = "Das nächste Morgenbriefing kommt dafür zu spät, sag es {him} bitte selbst."

NOBODY_TEXT: Final = "noch niemand eingetragen"

type _Who = Literal["me", "other", "both", "?"]
type _How = Literal["go", "bring", "do"]

_VERBS: Final[dict[str, str]] = {
    **dict.fromkeys(("geh", "gehe", "geht", "gehen"), "go"),
    **dict.fromkeys(("fahr", "fahre", "faehrt", "fahren"), "drive"),
    **dict.fromkeys(("bring", "bringe", "bringt", "bringen", "begleite", "begleitet", "begleiten"), "bring"),
    **dict.fromkeys(("mach", "mache", "macht", "machen", "uebernehm", "uebernehme", "uebernimmt"), "do"),
    **dict.fromkeys(("uebernehmen", "nehm", "nehme", "nimmt", "nehmen"), "do"),
}
_HELLO: Final = re.compile(
    r"\A(?:(?:hallo|hey|hi|moss|ach|oh|so|also|info|ok|okay|ja|gut|alles klar|(?:ü|ue)brigens)\b[\s,.:!]*)+",
    re.IGNORECASE,
)
_AT: Final = re.compile(
    r"\b(?:um|ab) (?:halb \w+|\d{1,2}(?:[:.]\d\d)?)(?: ?uhr)?(?!\w)|\b\d{1,2}:\d\d(?: ?uhr)?", re.IGNORECASE
)
_EVERY: Final = re.compile(
    r"\b(?:immer|jede[nrs]? (?:woche|mal|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)|jedesmal"
    r"|(?:mon|diens|donners|frei|sams|sonn)tags|mittwochs|ab (?:jetzt|sofort)|von nun an|k(?:ü|ue)nftig|in zukunft"
    r"|meistens|meist|normalerweise|abwechselnd)\b",
    re.IGNORECASE,
)
_TO: Final = chat_plans._set("zum zur zu ins auf in")
_INSIDE: Final = chat_plans._set("in im bei beim an am")  # "zum Elternabend in der Kita"
_SMALL: Final = chat_plans._set("hin allein alleine dann gern gerne natuerlich klar selbst selber")
_ARTICLES: Final = chat_plans._set("der die das den dem unser unsere unseren unserem")
_CHILDREN: Final = chat_plans._set("kinder kindern kids jungs maedels kleinen beiden")
_TOGETHER: Final = chat_plans._set("beide zusammen gemeinsam alle")


class _Family(NamedTuple):
    """Names as `key` writes them, each a single word."""

    me: frozenset[str]
    other: frozenset[str]
    others: frozenset[str]  # everybody else moss knows


@dataclass(frozen=True, repr=False)
class _Said:
    """`words` name the appointment, `names` are those of children in the sentence."""

    who: _Who
    how: _How
    words: tuple[str, ...]
    names: tuple[str, ...]
    days: chat_dates.Days
    stays: int = 0
    is_not: bool = False
    is_too: bool = False
    is_every: bool = False


def _family(conn: sqlite3.Connection, member_id: int) -> _Family:
    names: dict[int, set[str]] = {}
    for entry in memory.entries(conn, member_id, "fact", "active"):
        fact = entry.content
        if isinstance(fact, Fact) and fact.kind == "person":
            words = fact.name.split()
            called = [*(words if key(words[0]) in matching._KIN else words[:1]), *fact.nicknames]  # "Oma Hilde"
            names[entry.id] = {key(one) for one in called if " " not in one}

    def own(member: int | None) -> set[str]:
        return names.pop((None if member is None else store.person_of(conn, member)) or 0, set())

    me, other = own(member_id), own(keep.other_parent(conn, member_id))
    others = {name for one in names.values() for name in one}
    return _Family(frozenset(me | {"ich"}), frozenset(other - me), frozenset(others - me - other))


# ---- the sentence ------------------------------------------------------------------------------------------------


def _any(words: Iterable[str]) -> str:
    return "|".join(sorted(map(re.escape, words), key=len, reverse=True)) or r"(?!)"


def _who_stays(text: str, family: _Family) -> tuple[str, _Who, int] | None:
    """The sentence without the half about the one who stays at home, and who that is. None: there is no such half."""
    somebody, child = rf"(?:{_any(family.me | family.other)})", rf"(?:{_any(family.others | _CHILDREN)})"
    kids = rf"(?:bei|mit) (?:den )?{child}(?: und {child})*|auf (?:die )?{child}(?: und {child})* auf"
    verb = r"(?:bleibe?|bleibt|ist|bin|passe?|passt)"
    stays = (
        rf"(?:(?P<a>{somebody}) {verb}|{verb} (?P<b>{somebody}))(?: (?:dann|solange|derweil|hier|da))*"
        rf" (?:(?P<kids>{kids})|(?:daheim|zu ?hause)(?P<more> (?:{kids}))?)"
    )
    joined = r"(?:(?:und|aber|dafuer|dann|derweil|waehrend) )*"
    for form in (rf"(?P<go>.+?) {joined}{stays}", rf"{stays} {joined}(?P<go>.+)"):
        if (m := re.fullmatch(form, text)) is not None:
            who: _Who = "me" if (m["a"] or m["b"]) in family.me else "other"
            return m["go"], who, 1 if m["kids"] or m["more"] else 2
    return None


def _read(text: str, family: _Family, now: int) -> _Said | None:
    """Who goes where. "?": somebody asks. None: it is no such sentence, or has one word more than this file knows."""
    typed = chat_plans._one_form(text)
    if len(typed) > chat_dates.MOST_CHARS or len(typed.splitlines()) != 1:
        return None
    bare = _HELLO.sub("", " ".join(typed.split()), count=1)
    is_question = re.match(r"wer\b", bare, re.IGNORECASE) is not None
    if "?" in bare and not is_question:
        return None
    once = _EVERY.sub(" ", bare)
    timeless = _AT.sub(" ", once)
    tokens, days = chat_dates._cut_day(timeless.rstrip(" ?!"), now)
    line = " ".join(word for word in map(key, tokens) if word)
    other = f"(?:{_any(family.other)})"
    line = re.sub(rf"\b(?:ich und {other}|{other} und ich)\b", "wir", line)
    if key(bare.partition(" ")[0]) in _VERBS:
        return None  # "geh ich zum Elternabend" is a question without its mark
    half = None if is_question else _who_stays(line, family)
    words = (line if half is None else half[0]).split()
    spots = [n for n, word in enumerate(words) if word in _VERBS]
    if len(spots) != 1:
        return None
    [at] = spots
    subjects: dict[str, _Who] = {"wir": "both", "wer": "?"}
    subjects |= {name: "other" for name in family.other} | {name: "me" for name in family.me}
    place = 0 if at == 1 and words[0] in subjects else at + 1
    who = subjects.get(words[place]) if place < len(words) else None
    if who is None or (who == "?") != is_question:
        return None
    rest = [word for n, word in enumerate(words) if n not in (at, place)]
    is_not, is_too = "nicht" in rest, "auch" in rest
    if is_not and (timeless != bare or {*rest} & ((_SMALL - {"hin"}) | _TOGETHER | {"mit"})):
        return None  # "nicht allein", "nicht um 8", "nicht jeden Dienstag": somebody goes all the same
    rest = [word for word in rest if word not in _SMALL]
    rest = [word for word in rest if word not in ("nicht", "auch")]
    names: list[str] = []
    if "mit" in rest:
        n = rest.index("mit")
        end = n + 1
        while end < len(rest) and rest[end] in family.others | _CHILDREN | {"den", "und"}:
            end += 1
        names = [word for word in rest[n + 1 : end] if word in family.others]
        if who == "me" and rest[n + 1 : n + 2] and rest[n + 1] in family.other:
            who, end = "both", n + 2
        elif end == n + 1:  # "ich geh mit zum Elternabend"
            is_too = True
        rest = rest[:n] + rest[end:]
    if who == "both":
        rest = [word for word in rest if word not in _TOGETHER]
    rest = [word for word in rest if word not in _CHILDREN]  # "zum Turnfest bringt Jonas die Kinder"
    kind = _VERBS[words[at]]
    if kind != "do":
        to = next((n for n, word in enumerate(rest) if word in _TO), None)
        front = [] if to is None else rest[:to]  # whom somebody brings, "die" of "die Kinder" too
        if to is None or (front and kind == "go"):
            return None
        if any(word not in family.others | _ARTICLES | {"und"} for word in front):
            return None
        kind = kind if kind != "drive" else "bring" if front else "go"
        names += [word for word in front if word in family.others]
        rest = rest[to + 1 :]
    names += [word for word in rest if word in family.others]
    thing = tuple(word for word in rest if word not in chat_dates._FILL)
    if not {*thing} - family.others - chat_plans._PLACES - _INSIDE:
        return None  # "ich geh in die Kita" is no appointment there
    if half is not None and ({who, half[1]} != {"me", "other"} or is_not):
        return None
    how: _How = "go" if kind == "go" else "bring" if kind == "bring" else "do"
    stays = 0 if half is None else half[2]
    return _Said(who, how, thing, tuple(names), days, stays, is_not, is_too, is_every=once != bare)


# ---- the appointment ---------------------------------------------------------------------------------------------


def _things(conn: sqlite3.Connection, member_id: int, said: _Said, family: _Family, now: int) -> list[_Thing]:
    """What the words can mean among the appointments that both read, with the dates that are not over."""
    dates, people = _dates(conn, member_id, now), chat_dates._people(conn, member_id)
    titles = list(dict.fromkeys(one.title for one in dates))
    words = [*said.words, *(name for name in said.names if name not in said.words)]
    found = chat_dates._meant(words, titles, people, visit=False)
    if not found:
        found = chat_dates._meant([w for w in words if w not in _INSIDE], titles, people, visit=False)
    if not found and said.names:  # "ich bring Mika zum Schwimmen", and the calendar names no child
        bare = [title for title in titles if not family.others & {*chat_plans._words(title)}]
        found = chat_dates._meant([w for w in words if w not in said.names], bare, people, visit=False)
    if not found and len(said.words) == 1 and re.fullmatch(r"\w{4,}en", said.words[0]):  # "Schwimmen macht Jonas"
        stem = said.words[0][:-2]
        found = [title for title in titles if {stem, f"{stem}kurs"} & {*chat_plans._words(title)}]
        if mine := [title for title in found if {*said.names} & {*chat_plans._words(title)}]:
            found = mine
    return [_Thing(title, tuple(one for one in dates if one.title == title)) for title in found]


def _dates(conn: sqlite3.Connection, member_id: int, now: int) -> list[Appointment]:
    """All that both read and that is not over. One that a parent has said to be moved stands by its old day."""
    here = datetime.fromtimestamp(now, TZ)
    today = here.date()
    found = [
        one
        for one in briefing.shared_appointments(conn, today, date.max)
        if one.day >= today and (_now_on(conn, member_id, one) > today or not _is_over(one, here))
    ]
    there, both = {(one.title, one.day) for one in found}, store.goes_dates(conn)
    late = dict.fromkeys(
        Appointment(one.old_on, one.title)
        for one in keep.said_dates(conn, member_id)
        if one.new_on is not None and one.old_on < today <= one.new_on and (one.title, one.new_on) not in there
        if (one.old_on.isoformat(), one.title) in both
    )
    return [*late, *found]


def _is_over(one: Appointment, here: datetime) -> bool:
    """An hour after it has begun, nobody says any more who goes."""
    if one.day != here.date() or one.at is None:
        return False
    return datetime.combine(one.day, one.at) + timedelta(hours=1) <= here.replace(tzinfo=None)


def _now_on(conn: sqlite3.Connection, member_id: int, one: Appointment) -> date:
    """Its day, or the one a parent has said it was moved to."""
    said = (s.new_on for s in keep.said_dates(conn, member_id) if (s.title, s.old_on) == (one.title, one.day))
    return next(said, None) or one.day


def _of(conn: sqlite3.Connection, member_id: int, found: Appointment) -> SaidGoes | None:
    goes = (one for one in keep.goes(conn, member_id) if (one.title, one.day) == (found.title, found.day))
    return next((one for one in goes if one.who != "nobody"), None)


def _on(conn: sqlite3.Connection, member_id: int, thing: _Thing, days: chat_dates.Days) -> list[Appointment]:
    """Its dates on these days, also on the day it was moved to. Two on one day are one."""
    found = [one for one in thing.dates if not days or {one.day, _now_on(conn, member_id, one)} & {*days}]
    return list({one.day: one for one in reversed(found)}.values())[::-1]


def _place(conn: sqlite3.Connection, member_id: int, found: Appointment, now: int) -> str:
    """ "„Elternabend“, Do 04.03., 19:30 Uhr"."""
    today = datetime.fromtimestamp(now, TZ).date()
    clock = "" if found.at is None else f", {found.at:%H:%M} Uhr"
    day = _now_on(conn, member_id, found)
    moved = "" if day == found.day else f" (jetzt {day_words(day, today)})"
    return f"{quote(found.title)}, {day_words(found.day, today)}{clock}{moved}"


_OFFERED: Final = re.compile(
    r"(?P<title>.+) am (?P<day>\d{1,2}\.\d{1,2}\.(?:\d{4})?) "
    r"(?:mach (?P<me>ich)|macht (?P<name>.+?)|machen wir(?P<both> beide)?)(?P<no> nicht)?",
    re.IGNORECASE,
)


class _Offered(NamedTuple):
    """`dates`: all with this title. `found`: the one on `day`, if there is one."""

    who: _Who
    is_not: bool
    day: date
    dates: list[Appointment]
    found: Appointment | None


def _offered(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> _Offered | None:
    """The sentences of `offer`. None: there is no appointment with the whole title."""
    m = _OFFERED.fullmatch(" ".join(chat_plans._one_form(text).split()).rstrip(" .!"))
    if m is None or (m["me"] is None and m["name"] is None and (m["both"] is None) == (m["no"] is None)):
        return None
    who: _Who = "both"
    if m["me"]:
        who = "me"
    elif m["name"]:
        family, name = _family(conn, member_id), key(m["name"])
        if name not in family.me | family.other:
            return None
        who = "me" if name in family.me else "other"
    day, words = chat_plans.read_day(m["day"], now), chat_plans._words(m["title"])
    if not words or not isinstance(day, chat_plans.Day):
        return None
    dates = [
        one
        for one in _dates(conn, member_id, now)
        if chat_plans._words(chat_plans._one_form(one.title)) == words
        if not chat_plans._has_to_stay(conn, member_id, one.title, asks=False)
    ]
    if not dates:
        return None
    on_day = [one for one in dates if day.day in (one.day, _now_on(conn, member_id, one))]
    found = min(on_day, key=lambda one: _now_on(conn, member_id, one) != day.day, default=None)
    return _Offered(who, m["no"] is not None, day.day, dates, found)


def offer(conn: sqlite3.Connection, member_id: int, found: Appointment, end: str, now: int) -> str:
    """A sentence that this parent can send as it stands. "" if moss would not read it back as this appointment."""
    for day in (_now_on(conn, member_id, found), found.day):
        text = f"{found.title} am {chat_plans._typed_day(day, now)} {end}"
        read = _offered(conn, member_id, text, now)
        if read is None or read.found is None:
            continue
        if (read.found.title, read.found.day) == (found.title, found.day):
            return text
    return ""


def _which(conn: sqlite3.Connection, member_id: int, found: Sequence[Appointment], end: str, now: int) -> str:
    today, titles = datetime.fromtimestamp(now, TZ).date(), list(dict.fromkeys(one.title for one in found))
    names = [day_words(_now_on(conn, member_id, one), today) for one in found]
    if len(titles) > 1:
        names = list(map(quote, titles))
    ask = f"Welcher {'Termin' if len(titles) > 1 else 'Tag'}: {', '.join(names[: briefing.MAX_TITLES])}?"
    example = offer(conn, member_id, found[0], end, now)
    return f"{ask} {chat_plans.NOTHING_CHANGED}{example and EXAMPLE_TEXT + example}"


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _ended(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


# ---- a message ---------------------------------------------------------------------------------------------------


def _claim(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, loose: bool) -> str | None:
    """`loose`: "Schwimmen macht Jonas" may be about a step too, so everything else comes first."""
    if (meant := _meant(conn, member_id, text, now, loose=loose)) is None:
        return None
    said, things = meant
    if said.who == "?":
        return _who_text(conn, member_id, said, things, now)
    return (_not_any_more if said.is_not else _ask)(conn, member_id, said, things, now)


def is_said(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """Who goes to an appointment that moss knows, or the question who does. Changes nothing."""
    found = (_meant(conn, member_id, text, now, loose=loose) for loose in (False, True))
    return _offered(conn, member_id, text, now) is not None or any(one is not None for one in found)


def _meant(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, loose: bool):
    if keep.other_parent(conn, member_id) is None or not memory.lists_intact(conn):
        return None
    family = _family(conn, member_id)
    said = _read(text, family, now)
    if said is None or loose != (said.how == "do" and said.who != "?"):
        return None
    if chat_dates._is_somebody_elses(chat_plans._one_form(text), now):
        return None
    if chat_plans.is_to_keep(text, chat_plans.called(conn, member_id)) or chat_plans._has_to_stay(
        conn, member_id, text, asks=False
    ):
        return None
    if said.who != "?" and chat_plans.in_talk(member_id, now):
        return None  # it may be the answer to a question of a plan
    things = _things(conn, member_id, said, family, now)
    things = [one for one in things if not chat_plans._has_to_stay(conn, member_id, one.title, asks=False)]
    return (said, things) if things else None


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """In `more.first`, before `chat_match.claim`."""
    return _claim(conn, member_id, text, now, loose=False)


def claim_loose(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """Right after `chat_match.claim`."""
    return _claim(conn, member_id, text, now, loose=True)


def claim_offered(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """Before everything else in `more.first`."""
    if keep.other_parent(conn, member_id) is None or not memory.lists_intact(conn):
        return None
    read = _offered(conn, member_id, text, now)
    if read is None:
        return None
    who, is_not, day, dates, found = read
    if found is None:
        words = chat_plans._words(chat_plans._one_form(dates[0].title))
        texts = [] if is_not else _open_texts(conn, member_id)
        if any(chat_plans._words(chat_plans._one_form(one)) == words for one in texts):
            return None  # a step or a reminder with exactly these words may be taken on any day
        now_on = tuple(replace(one, day=_now_on(conn, member_id, one)) for one in dates)
        return chat_dates._not_there([_Thing(dates[0].title, now_on)], (day,), now)
    if not is_not:
        return _ask_about(conn, member_id, found, _Said(who, "do", (), (), ()), now)
    new = _without(conn, member_id, found, who)
    if new is None:
        says = chat_known.who_goes(conn, member_id, found.title, found.day, moved_to=_now_on(conn, member_id, found))
        return f"Das steht nicht bei mir. {_ended(f'{_place(conn, member_id, found, now)}: {says or NOBODY_TEXT}')}"
    if not keep.set_goes(conn, member_id, new, now):
        raise RuntimeError("an appointment that was there is gone")
    return _changed(conn, member_id, found, now)


def _end(conn: sqlite3.Connection, member_id: int, who: _Who, *, is_not: bool = False) -> str:
    if who == "both":
        return "machen wir nicht" if is_not else "machen wir beide"
    names = chat_plans.called(conn, member_id)
    return (f"macht {names[0]}" if who == "other" and names else "mach ich") + (" nicht" if is_not else "")


def _ask(conn: sqlite3.Connection, member_id: int, said: _Said, things: Sequence[_Thing], now: int) -> str:
    end = _end(conn, member_id, said.who)
    if said.is_every:
        example = offer(conn, member_id, things[0].dates[0], end, now)
        return EVERY_TEXT + (example and EXAMPLE_TEXT + example)
    there = [(thing, found) for thing in things if (found := _on(conn, member_id, thing, said.days))]
    if not there:
        return chat_dates._not_there(things, said.days, now)
    if len(there) > 1:
        return _which(conn, member_id, [found[0] for _, found in there], end, now)
    return _ask_about(conn, member_id, there[0][1][0], said, now)


def _ask_about(conn: sqlite3.Connection, member_id: int, found: Appointment, said: _Said, now: int) -> str:
    old, today = _of(conn, member_id, found), datetime.fromtimestamp(now, TZ).date()
    goer = {"me": member_id, "other": keep.other_parent(conn, member_id)}.get(said.who)
    if said.is_too and old is not None and old.member_id != goer:
        goer = None
    day, stays = _now_on(conn, member_id, found), 0 if goer is None else said.stays
    what = Goes(found.title, found.day, day, said.how, "both" if goer is None else "one", goer, stays)
    place, says = _place(conn, member_id, found, now), chat_known.goes_text(conn, member_id, what)
    before = "" if old is None else chat_known.goes_text(conn, member_id, old)
    if old is not None and (before, old.by, old.agreed_on) == (says, member_id, day):
        return f"Das steht schon so bei mir. {_ended(f'{place}: {says}')}"
    _gather(conn, member_id, what, now)
    lines = [_ended(f"{place}: {says}")]
    if sum(one.title == found.title for one in _dates(conn, member_id, now)) > 1:
        lines[0] += " Nur für diesen Tag."
    said_of = (one for one in keep.said_dates(conn, member_id) if (one.title, one.old_on) == (found.title, found.day))
    if (off := next(said_of, None)) is not None and off.new_on is None:
        lines.append(f"Bei mir steht aber: fällt aus, {_ended(chat_known.who_said(conn, member_id, off))}")
    if before not in ("", says):
        was = chat_known.who_goes(conn, member_id, found.title, found.day, today, moved_to=day)
        lines.append(f"Bisher steht da: {_ended(was)}")
    lines.append("Soll ich das eintragen? Ihr lest es dann beide.")
    return "\n".join(lines)


def _gather(conn: sqlite3.Connection, member_id: int, what: Goes, now: int) -> None:
    """The yes counts only as long as nothing else stands there than now."""
    over = keep.goes_there(conn, member_id, what.title, what.day)
    asked = AskedGoes(what.title, what.day, what.agreed_on, what.how, what.who, what.member_id, what.stays, over)
    if not confirm.gather(conn, member_id, Gathered("goes", asked), now):
        raise RuntimeError("nothing to ask about")


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """After the yes. If something else stands there meanwhile, it says what."""
    if not done.days:
        there = [Appointment(one[0], one[1]) for one in done.left if isinstance(one, tuple)]
        if not there or (there[0].day.isoformat(), there[0].title) not in store.goes_dates(conn):
            return ""  # the appointment itself is not there any more
        day, today = _now_on(conn, member_id, there[0]), datetime.fromtimestamp(now, TZ).date()
        says = chat_known.who_goes(conn, member_id, there[0].title, there[0].day, today, moved_to=day)
        return f"Notiert: {_ended(f'{_place(conn, member_id, there[0], now)}: {says or NOBODY_TEXT}')}"
    return _changed(conn, member_id, Appointment(done.days[0], done.texts[0]), now)


def _changed(conn: sqlite3.Connection, member_id: int, found: Appointment, now: int) -> str:
    """What stands there now, and who will read it."""
    goes = (one for one in keep.goes(conn, member_id) if (one.title, one.day) == (found.title, found.day))
    one = next(goes, None)
    if one is None:
        return GATHERED_TEXT
    says, here = chat_known.goes_text(conn, member_id, one), datetime.fromtimestamp(now, TZ)
    word = "Eingetragen" if says else "Geändert"
    lines = [_ended(f"{word}: {_place(conn, member_id, found, now)}: {says or NOBODY_TEXT}")]
    if one.for_member is not None:
        he = chat_known._parent(conn, member_id, one.for_member)
        if _now_on(conn, member_id, found) == here.date() and here.time() >= scheduler.EARLIEST_MORNING:
            lines.append(TOO_LATE_TEXT.format(him=he.replace("der andere", "dem anderen")))
        else:
            lines.append(f"{_upper(he)} liest es im nächsten Briefing.")
    return "\n".join([*lines, BACK_HINT])


def _without(conn: sqlite3.Connection, member_id: int, found: Appointment, who: _Who) -> Goes | None:
    """What is left if `who` does not go. None: they are not entered there."""
    old, both = _of(conn, member_id, found), {member_id, keep.other_parent(conn, member_id)}
    gone = {"me": {member_id}, "other": both - {member_id}}.get(who, both)
    if old is None or not (old.who == "both" or old.member_id in gone):
        return None
    left = both - gone if old.who == "both" else set()
    goer = left.pop() if left else None
    day = _now_on(conn, member_id, found)
    return Goes(found.title, found.day, day, old.how, "nobody" if goer is None else "one", goer)


def _not_any_more(
    conn: sqlite3.Connection, member_id: int, said: _Said, things: Sequence[_Thing], now: int
) -> str | None:
    """ "Zum Elternabend geh ich doch nicht". None: that was never entered, so it tells moss nothing."""
    dates = [one for thing in things for one in _on(conn, member_id, thing, said.days)]
    fitting = [(one, new) for one in dates if (new := _without(conn, member_id, one, said.who)) is not None]
    if not fitting:
        return None
    if len(fitting) > 1:
        return _which(conn, member_id, [one for one, _ in fitting], _end(conn, member_id, said.who, is_not=True), now)
    [(found, new)] = fitting
    _gather(conn, member_id, new, now)
    today, day = datetime.fromtimestamp(now, TZ).date(), _now_on(conn, member_id, found)
    was = chat_known.who_goes(conn, member_id, found.title, found.day, today, moved_to=day)
    left = chat_known.goes_text(conn, member_id, new)
    then = f" Dann steht da: {_ended(left)}" if left else ""
    place = _place(conn, member_id, found, now)
    return f"Bei mir steht: {_ended(f'{place}: {was}')}\nSoll ich das wegnehmen?{then}"


def _who_text(conn: sqlite3.Connection, member_id: int, said: _Said, things: Sequence[_Thing], now: int) -> str | None:
    """ "Wer geht zum Elternabend?" None: "wer macht ...?" is about a step as long as nobody is entered."""
    today = datetime.fromtimestamp(now, TZ).date()
    found = [dates[0] for thing in things if (dates := _on(conn, member_id, thing, said.days))]
    says = [chat_known.said_of(conn, member_id, one, today) for one in found]
    is_said = [_of(conn, member_id, one) is not None for one in found]
    if said.how == "do" and not any(is_said):
        return None
    if not found:
        return chat_dates._not_there(things, said.days, now)
    lines = []
    for one, who, is_there in zip(found, says, is_said, strict=True):
        nobody = "" if is_there else NOBODY_TEXT
        lines.append(_ended(f"{_place(conn, member_id, one, now)}: {'; '.join(filter(None, (who, nobody)))}"))
    if not is_said[0] and (how := offer(conn, member_id, found[0], "mach ich", now)):
        lines.append(f"Eintragen: {how}")
    return "\n".join(lines)


# ---- what moss cannot keep ---------------------------------------------------------------------------------------

_TAKES: Final = chat_plans._set("nehm nehme nimmt nehmen")
_CARES: Final = _TAKES | chat_plans._set("bring bringe bringt hol hole holt")
_CARING: Final = chat_plans._set("bringen holen abholen hinbringen")
_AROUND: Final = chat_plans._set(
    """und ab um bis von vom zur zum in aus die der den dem das mal dann heute morgen uebermorgen frueh mittags mittag
    nachmittag nachmittags abend abends halb viertel nach vor uhr tag tage woche ganze ganzen naechste diese allein
    alleine wieder hin selbst immer am montag dienstag mittwoch donnerstag freitag samstag sonntag ein eins zwei drei
    vier fuenf sechs sieben acht neun zehn elf zwoelf"""
)


def _open_texts(conn: sqlite3.Connection, member_id: int) -> list[str]:
    """The open steps this parent reads and their own open reminders."""
    plans = (entry.content for entry in memory.entries(conn, member_id, "plan", "active"))
    steps = [s.text for plan in plans if isinstance(plan, memory.Plan) for s in plan.steps if s.status == "open"]
    return steps + [one.text for one in memory.own_reminders(conn, member_id) if not one.done]


def cannot(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """ "Ich nehm Ben ab halb 11", "Bringen und Holen mach ich": the children, but no appointment. In `more.last`, right
    before Claude, who could only take it for something that is stored. None: it is something else, or there is a step
    or a reminder it may be about."""
    typed = chat_plans._one_form(text)
    if len(typed) > chat_dates.MOST_CHARS or "?" in typed or not memory.lists_intact(conn):
        return None
    words, family = chat_plans._words(_HELLO.sub("", " ".join(typed.split()), count=1)), _family(conn, member_id)
    somebody = [word for word in words if word in family.me | family.other | {"wir"}]
    children = {word for word in words if word in family.others | _CHILDREN}
    does = {word for word in words if word in _CARES or _VERBS.get(word) == "do"}
    nouns = {word for word in words if word in _CARING}
    known = {*somebody, *children, *does, *nouns} | _AROUND | chat_plans._PLACES
    if any(word not in known and not word[0].isdigit() for word in words) or len(somebody) != 1:
        return None
    if not (does if nouns else children and does & _CARES) or chat_plans._has_to_stay(
        conn, member_id, text, asks=False
    ):
        return None
    if does & _TAKES and not nouns:
        return CANNOT_TEXT
    for there in ({*chat_plans._words(one)} for one in _open_texts(conn, member_id)):
        if any("hol" in word or "bring" in word for word in there) and (not children or children & there):
            return None
    return CANNOT_TEXT


# ---- the other parent --------------------------------------------------------------------------------------------


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What the other one has said about this parent, once, with the sentence that undoes it."""
    lines = []
    for one in keep.goes(conn, member_id):
        found = Appointment(one.day, one.title)
        day = _now_on(conn, member_id, found)
        if one.for_member != member_id or day < today:
            continue
        by, on = chat_known._parent(conn, member_id, one.by), _place(conn, member_id, found, now)
        if one.who == "nobody":
            how = offer(conn, member_id, found, "mach ich", now)
            how = how and f" Gehst du, schreib: {how}"
            lines.append(Line(f"{on}: Niemand ist mehr eingetragen, sagt {by}.{how}", one.number))
            continue
        if one.stays and one.member_id != member_id:
            how = chat_known.forget_goes(conn, member_id, one)
        else:
            is_in = one.who == "both" or one.member_id == member_id
            how = offer(conn, member_id, found, "mach ich nicht" if is_in else "mach ich", now)
        way = f"schreib: {how}" if how else f"sag es {by.replace('der andere', 'dem anderen')} bitte selbst"
        says = chat_known.goes_text(conn, member_id, one) + chat_known.agreed_on(one, day, today)
        lines.append(Line(f"{_upper(by)} hat eingetragen: {on}: {_ended(says)} Passt das nicht, {way}", one.number))
    if not lines:
        return None
    return Part(None, tuple(lines), sends=True, sent=lambda shown: keep.goes_told(conn, member_id, shown))
