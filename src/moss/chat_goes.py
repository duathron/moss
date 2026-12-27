"""Which parent goes to an appointment (part W9-11): "zum Elternabend geh ich, Jonas bleibt bei den Kindern".

- Only appointments that both parents read, and only a sentence of which every word is understood. Nothing about health
  or about something that shall stay private: such a message goes on as if this file did not exist.
- It is stored after a yes (`keep.set_goes`), for one day: the next one if the appointment comes every week. "Ich geh
  doch nicht" takes it away at once, and `zurück` takes that back.
- The other parent reads it once in the morning if it says something about them, with the sentence that undoes it.
- Who takes, brings or fetches a child without an appointment is nothing moss can keep. It says so (`cannot`).
- Nothing here goes to Claude, neither what is stored nor a sentence that was read here.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal, NamedTuple

from moss import briefing, chat_dates, chat_known, chat_plans, confirm, keep, matching, memory, scheduler, store
from moss.brain import Engine
from moss.briefing import Appointment, Line, Part
from moss.chat_dates import _Thing
from moss.chat_plans import day_words, key
from moss.cli_text import BACK_HINT, GATHERED_TEXT, YES_NO_TEXT, quote
from moss.keep import Done, SaidGoes
from moss.memory import Fact, Gathered, Goes
from moss.scheduler import TZ

EVERY_TEXT: Final = "Für jede Woche kann ich mir das noch nicht merken, nur für einen Tag. Schreib zum Beispiel: "
CANNOT_TEXT: Final = (
    "Wer wann ein Kind nimmt, bringt oder holt, kann ich mir nicht merken. "
    "Als Erinnerung geht es: Erinnere mich am … um … Uhr an …"
)
TOO_LATE_TEXT: Final = "Das nächste Morgenbriefing kommt dafür zu spät, sag es {him} bitte selbst."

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
    tokens, days = chat_dates._cut_day(_AT.sub(" ", once).rstrip(" ?!"), now)
    line = " ".join(word for word in map(key, tokens) if word)
    other = f"(?:{_any(family.other)})"
    line = re.sub(rf"\b(?:ich und {other}|{other} und ich)\b", "wir", line)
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
    rest = [word for n, word in enumerate(words) if n not in (at, place) and word not in _SMALL]
    is_not, is_too = "nicht" in rest, "auch" in rest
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
    here, people = datetime.fromtimestamp(now, TZ), chat_dates._people(conn, member_id)
    dates = [
        one
        for one in briefing.shared_appointments(conn, here.date(), date.max)
        if one.day >= here.date() and not _is_over(one, here)
    ]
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
        found = [title for title in titles if any(word.startswith(stem) for word in chat_plans._words(title))]
        if mine := [title for title in found if {*said.names} & {*chat_plans._words(title)}]:
            found = mine
    return [_Thing(title, tuple(one for one in dates if one.title == title)) for title in found]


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


def _example(title: str, day: date, end: str, now: int) -> str:
    return f"{title} am {chat_plans._typed_day(day, now)} {end}"


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _ended(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


# ---- a message ---------------------------------------------------------------------------------------------------


def _claim(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, loose: bool) -> str | None:
    """`loose`: "Schwimmen macht Jonas" may be about a step too, so everything else comes first."""
    if keep.other_parent(conn, member_id) is None or not memory.lists_intact(conn):
        return None
    family = _family(conn, member_id)
    said = _read(text, family, now)
    if said is None or loose != (said.how == "do" and said.who != "?"):
        return None
    if chat_dates._is_somebody_elses(chat_plans._one_form(text), now):
        return None
    if chat_plans.is_to_keep(text, chat_plans.called(conn, member_id)) or chat_plans._is_health(conn, member_id, text):
        return None
    if said.who != "?" and chat_plans.in_talk(member_id, now):
        return None  # it may be the answer to a question of a plan
    things = _things(conn, member_id, said, family, now)
    things = [one for one in things if not chat_plans._is_health(conn, member_id, one.title)]
    if not things:
        return None
    if said.who == "?":
        return _who_text(conn, member_id, said, things, now)
    return (_not_any_more if said.is_not else _ask)(conn, member_id, said, things, now)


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


def _end(conn: sqlite3.Connection, member_id: int, who: _Who) -> str:
    if who == "both":
        return "machen wir beide"
    names = chat_plans.called(conn, member_id)
    return f"macht {names[0]}" if who == "other" and names else "mach ich"


def _ask(conn: sqlite3.Connection, member_id: int, said: _Said, things: Sequence[_Thing], now: int) -> str:
    end, today = _end(conn, member_id, said.who), datetime.fromtimestamp(now, TZ).date()
    if said.is_every:
        return EVERY_TEXT + _example(things[0].title, things[0].dates[0].day, end, now)
    there = [(thing, found) for thing in things if (found := _on(conn, member_id, thing, said.days))]
    if not there:
        return chat_dates._not_there(things, said.days, now)
    if len(there) > 1:
        return chat_dates._which([_Thing(thing.title, tuple(found)) for thing, found in there], "", now, end)
    [(thing, dates)] = there
    found, old = dates[0], _of(conn, member_id, dates[0])
    goer = {"me": member_id, "other": keep.other_parent(conn, member_id)}.get(said.who)
    if said.is_too and old is not None and old.member_id != goer:
        goer = None
    day, stays = _now_on(conn, member_id, found), 0 if goer is None else said.stays
    what = Goes(found.title, found.day, day, said.how, "both" if goer is None else "one", goer, stays)
    place, says = _place(conn, member_id, found, now), chat_known.goes_text(conn, member_id, what)
    before = "" if old is None else chat_known.goes_text(conn, member_id, old)
    if old is not None and (before, old.by, old.agreed_on) == (says, member_id, day):
        return f"Das steht schon so bei mir. {_ended(f'{place}: {says}')}"
    if not confirm.gather(conn, member_id, Gathered("goes", what), now):
        raise RuntimeError("nothing to ask about")
    lines = [_ended(f"{place}: {says}")]
    if len(thing.dates) > 1:
        lines[0] += " Nur für diesen Tag."
    if before not in ("", says):
        was = chat_known.who_goes(conn, member_id, found.title, found.day, today, moved_to=day)
        lines.append(f"Bisher steht da: {_ended(was)}")
    lines.append(f"Soll ich das eintragen? Ihr lest es dann beide. {YES_NO_TEXT}")
    return "\n".join(lines)


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """After the yes."""
    if not done.days:
        return ""
    one = _of(conn, member_id, Appointment(done.days[0], done.texts[0]))
    if one is None:
        return GATHERED_TEXT
    on = f"{quote(one.title)}, {day_words(one.day, datetime.fromtimestamp(now, TZ).date())}"
    return _told(conn, member_id, f"Eingetragen: {on}: {chat_known.goes_text(conn, member_id, one)}", one, now)


def _told(conn: sqlite3.Connection, member_id: int, text: str, one: SaidGoes | None, now: int) -> str:
    """With what the other parent will read of it."""
    lines, here = [_ended(text)], datetime.fromtimestamp(now, TZ)
    if one is not None and one.for_member is not None:
        he = chat_known._parent(conn, member_id, one.for_member)
        if one.day == here.date() and here.time() >= scheduler.EARLIEST_MORNING:
            lines.append(TOO_LATE_TEXT.format(him=he.replace("der andere", "dem anderen")))
        else:
            lines.append(f"{_upper(he)} liest es im nächsten Briefing.")
    return "\n".join([*lines, BACK_HINT])


def _not_any_more(
    conn: sqlite3.Connection, member_id: int, said: _Said, things: Sequence[_Thing], now: int
) -> str | None:
    """ "Zum Elternabend geh ich doch nicht". None: that was never entered, so it tells moss nothing."""
    both = {member_id, keep.other_parent(conn, member_id)}
    gone = {"me": {member_id}, "other": both - {member_id}}.get(said.who, both)
    for one in (one for thing in things for one in _on(conn, member_id, thing, said.days)):
        old = _of(conn, member_id, one)
        if old is None or not (gone & both if old.who == "both" else old.member_id in gone):
            continue
        left = both - gone if old.who == "both" else set()
        goer = left.pop() if left else None
        day = _now_on(conn, member_id, one)
        new = Goes(one.title, one.day, day, old.how, "nobody" if goer is None else "one", goer)
        if not keep.set_goes(conn, member_id, new, now):
            raise RuntimeError("an appointment that was there is gone")
        says = chat_known.goes_text(conn, member_id, new) or "noch niemand eingetragen"
        stored = next((s for s in keep.goes(conn, member_id) if (s.title, s.day) == (one.title, one.day)), None)
        return _told(conn, member_id, f"Geändert: {_place(conn, member_id, one, now)}: {says}", stored, now)
    return None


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
        nobody = "" if is_there else "noch niemand eingetragen"
        lines.append(_ended(f"{_place(conn, member_id, one, now)}: {'; '.join(filter(None, (who, nobody)))}"))
    if not is_said[0]:
        lines.append(f"Eintragen: {_example(found[0].title, found[0].day, 'mach ich', now)}")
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
    if not (does if nouns else children and does & _CARES) or chat_plans._is_health(conn, member_id, text):
        return None
    if does & _TAKES and not nouns:
        return CANNOT_TEXT
    plans = (entry.content for entry in memory.entries(conn, member_id, "plan", "active"))
    texts = [s.text for plan in plans if isinstance(plan, memory.Plan) for s in plan.steps if s.status == "open"]
    texts += [one.text for one in memory.own_reminders(conn, member_id) if not one.done]
    for there in ({*chat_plans._words(one)} for one in texts):
        if any("hol" in word or "bring" in word for word in there) and (not children or children & there):
            return None
    return CANNOT_TEXT


# ---- the other parent --------------------------------------------------------------------------------------------


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What the other one has said about this parent, once, with the sentence that undoes it."""
    lines = []
    for one in keep.goes(conn, member_id):
        if one.for_member != member_id or one.day < today:
            continue
        by, on = chat_known._parent(conn, member_id, one.by), f"{quote(one.title)}, {day_words(one.day, today)}"
        if one.who == "nobody":
            how = _example(one.title, one.day, "mach ich", now)
            lines.append(Line(f"{on}: Niemand ist mehr eingetragen, sagt {by}. Gehst du, schreib: {how}", one.number))
            continue
        if one.who == "both" or one.member_id == member_id:
            how = _example(one.title, one.day, "mach ich nicht", now)
        elif one.stays:
            how = f"Vergiss Termin {one.title} am {one.day:%d.%m.%Y}"
        else:
            how = _example(one.title, one.day, "mach ich", now)
        says = chat_known.goes_text(conn, member_id, one)
        lines.append(Line(f"{_upper(by)} hat eingetragen: {on}: {says}. Passt das nicht, schreib: {how}", one.number))
    if not lines:
        return None
    return Part(None, tuple(lines), sends=True, sent=lambda shown: keep.goes_told(conn, member_id, shown))
