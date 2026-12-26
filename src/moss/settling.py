"""The first two weeks with moss (part W9-1): the first day, the time of the morning briefing, who takes care of what.

- A parent begins with their first own message, never with the greeting of moss. `first_day` alone decides from when the
  two weeks count.
- On the first day moss asks one thing after the other in the chat, always below an answer: the family (`chat_family`),
  what is on their mind (`chat_head`), when the briefing shall come, and whether it may count. From the second day on
  there is one question in a morning briefing, and none on a Sunday. What nobody answers comes a second time and then
  never again.
- What was asked, when and how often is in the store, so a restart loses nothing. A question of the morning is noted
  once the briefing is out.
- "ich", "beide" or "um 7" is an answer only while the question is open: on its own day, and if moss has asked nothing
  else since.
- Everything comes from the program. Nothing here goes to Claude, and no text tells what the other parent has said.
"""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Final, Literal

from moss import (
    auth,
    brain,
    chat_back,
    chat_facts,
    chat_family,
    chat_head,
    chat_plans,
    confirm,
    keep,
    memory,
    receipt,
    scheduler,
    store,
)
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.scheduler import TZ

if TYPE_CHECKING:
    from moss.late import Knew

DAYS: Final = 14  # so long the morning briefing comes every day
LAST_ASKING: Final = 13  # the last day with a question about an area
MOST: Final = 2  # times that a question is put

Topic = Literal[
    *("family", "head", "time", "counts"),
    *("school", "birthdays", "shopping", "household", "animals", "dates"),
]
Who = Literal["me", "other", "both", "turns"]
_FIRST_DAY: Final[tuple[Topic, ...]] = ("family", "head", "time", "counts")
_AREAS: Final[dict[Topic, str]] = {
    "school": "Kita und Schule",
    "birthdays": "Geburtstage und Geschenke",
    "shopping": "Einkauf und Vorräte",
    "household": "Haushalt und Tonnen",
    "animals": "eure Tiere",
    "dates": "die Termine der Kinder",
}
# An area is asked about only if moss knows of something in it. `chat_family` knows these by the same names.
_NEEDS: Final[dict[Topic, store.Topic]] = {"school": "institutions", "animals": "animals", "dates": "children"}

_SKIP: Final = "Oder: Überspringen"
FAMILY_TEXT: Final = "Ein paar Fragen zu eurer Familie habe ich noch. Dafür schreib: Fragen"
HEAD_TEXT: Final = (
    "Was geht dir gerade im Kopf herum? Schreib alles in eine Nachricht, so: Kopf leeren: …, …, … "
    f"Das liest nur du, auch Claude nicht. {_SKIP}"
)
TIME_TEXT: Final = (
    "Wann soll dein Morgenbriefing kommen? Es geht von 6 bis 11 Uhr, ohne Antwort kommt es um {time}. "
    f"Schreib zum Beispiel: um 7:30. {_SKIP}"
)
NO_SUCH_TIME_TEXT: Final = "Das Morgenbriefing geht nur von 6 bis 11 Uhr. Schreib zum Beispiel: um 7:30"
TIME_SET_TEXT: Final = "Gut, dein Morgenbriefing kommt ab {day} um {time} Uhr."
COUNTS_TEXT: Final = (
    "Darf ich acht Wochen lang mitzählen, wie oft ich euch verstehe, wie oft ich nachfrage und was Claude kostet? "
    "Nur Summen je Woche für euch beide zusammen, keine Texte und keine Namen. Danach lösche ich sie. "
    "Ich zähle erst, wenn ihr beide ja gesagt habt. Antworte ja oder nein."
)
COUNTS_YES_TEXT: Final = "Danke. Ich zähle, sobald ihr beide ja gesagt habt."
COUNTS_NO_TEXT: Final = "Gut, dann zähle ich nichts."
COUNTS_UNSURE_TEXT: Final = "Meinst du das Mitzählen? Dann schreib: Mitzählen ja. Oder: Mitzählen nein"
AREA_TEXT: Final = (
    "Wer kümmert sich bei euch meistens um {area}? Antworte: ich, der andere, beide oder wechselnd. "
    f"Eure Antworten zeige ich euch später beiden. {_SKIP}"
)
_NOTED: Final[dict[Who, str]] = {
    "me": "meistens du",
    "other": "meistens {name}",
    "both": "ihr beide",
    "turns": "mal so, mal so",
}
SKIPPED_TEXT: Final = "Gut, das lasse ich aus."
LATER_TEXT: Final = "Gut, Schluss für heute."
NOTHING_DUE_TEXT: Final = "Guten Morgen. Bei mir steht heute nichts an."

_CLOCK: Final = re.compile(
    r"(?:(?:um|gegen|ab|morgens|lieber|bitte)\s+)*(?:(?P<half>halb)\s+)?(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?"
    r"(?:\s*uhr)?(?:\s+(?:bitte|morgens))?",
    re.ASCII,
)
_COUNTING: Final = re.compile(r"mitz(?:ä|ae)hlen,?\s+(?P<said>ja|nein)")
_AROUND_WHO: Final = frozenset("meist meistens immer eher das macht mache machen wir na also bitte".split())
_WHO: Final[dict[str, Who]] = {
    "ich": "me",
    "der andere": "other",
    "die andere": "other",
    "der andere elternteil": "other",
    "beide": "both",
    "zusammen": "both",
    "gemeinsam": "both",
    "wechselnd": "turns",
    "abwechselnd": "turns",
    "mal so mal so": "turns",
}
_NOTHING: Final = frozenset({"nichts", "gerade nichts", "nix", "nein", "keine", "nichts besonderes"})


# ---- the two weeks -----------------------------------------------------------------------------------------------


def begin(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """This parent has written. Only the first time counts."""
    conn.execute("INSERT OR IGNORE INTO settling (member_id, begun_at) VALUES (?, ?)", (member_id, now))


def first_day(conn: sqlite3.Connection, member_id: int) -> date | None:
    """The first of the 14 days of this parent, None before that. The one place that decides whose beginning counts:
    now everybody has days of their own. If they shall wait for each other, this is the later of both."""
    row = conn.execute("SELECT begun_at FROM settling WHERE member_id = ?", (member_id,)).fetchone()
    return None if row is None else _day(row[0])


def day_of(conn: sqlite3.Connection, member_id: int, today: date) -> int | None:
    """Which of the 14 days it is for this parent, None outside of them."""
    first = first_day(conn, member_id)
    number = 0 if first is None else (today - first).days + 1
    return number if 1 <= number <= DAYS else None


def _day(at: int) -> date:
    return datetime.fromtimestamp(at, TZ).date()


# ---- what was asked ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Asked:
    topic: Topic
    at: int
    tries: int
    state: Literal["open", "answered", "skipped"]


def _asked(conn: sqlite3.Connection, member_id: int) -> dict[Topic, _Asked]:
    rows = conn.execute(
        "SELECT topic, asked_at, tries, state FROM settling_question WHERE member_id = ? AND sunday = 0 "
        "ORDER BY asked_at",
        (member_id,),
    )
    return {row[0]: _Asked(*row) for row in rows}


def _open(conn: sqlite3.Connection, member_id: int, now: int) -> _Asked | None:
    """The question that an answer of now can mean: the last one, on its own day."""
    # in the second in which one is settled the next one is asked
    last = max(_asked(conn, member_id).values(), key=lambda one: (one.at, one.state == "open"), default=None)
    return last if last is not None and last.state == "open" and _day(last.at) == _day(now) else None


def _put(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> None:
    conn.execute(
        "INSERT INTO settling_question (member_id, topic, asked_at, tries, state) VALUES (?, ?, ?, 1, 'open') "
        "ON CONFLICT (member_id, topic, sunday) DO UPDATE SET asked_at = excluded.asked_at, tries = tries + 1",
        (member_id, topic, now),
    )


def _settle(
    conn: sqlite3.Connection,
    member_id: int,
    topic: Topic,
    now: int,
    state: Literal["answered", "skipped"] = "answered",
    answer: Who | None = None,
) -> None:
    """Also for what a parent did before moss has asked for it."""
    conn.execute(
        "INSERT INTO settling_question (member_id, topic, asked_at, tries, state, answer) VALUES (?, ?, ?, 1, ?, ?) "
        "ON CONFLICT (member_id, topic, sunday) DO UPDATE SET state = excluded.state, answer = excluded.answer",
        (member_id, topic, now, state, answer),
    )


def unsaid(conn: sqlite3.Connection, member_id: int, begun: int) -> None:
    """The answer moss has made from `begun` on did not get out: nobody has read the question in it, and a first message
    was no beginning."""
    conn.execute(
        "DELETE FROM settling_question WHERE member_id = ? AND asked_at >= ? AND state = 'open'", (member_id, begun)
    )
    conn.execute("DELETE FROM settling WHERE member_id = ? AND begun_at >= ?", (member_id, begun))


def _text(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> str:
    if topic in _AREAS:
        return AREA_TEXT.format(area=_AREAS[topic])
    morning = scheduler.morning_on(conn, member_id, _day(now) + timedelta(days=1))
    texts = {"family": FAMILY_TEXT, "head": HEAD_TEXT, "time": TIME_TEXT.format(time=f"{morning:%H:%M}")}
    return texts.get(topic, COUNTS_TEXT)


# ---- the morning -------------------------------------------------------------------------------------------------


def _is_there(conn: sqlite3.Connection, member_id: int, topic: Topic) -> bool:
    """Is there anything to ask about? Who takes care of something is a question for two."""
    if topic == "family":
        return chat_family.has_basic_questions(conn, member_id)
    if topic in _AREAS and sum(auth.parents(conn).values()) < 2:
        return False
    return topic not in _NEEDS or chat_family.knows_of(conn, member_id, _NEEDS[topic])


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int, *, is_asked: bool) -> Part | None:
    """The one question of the morning. `is_asked`: something else in this briefing waits for an answer, so this one
    waits for a day."""
    day = day_of(conn, member_id, today)
    if day is None or not 1 < day <= LAST_ASKING or today.isoweekday() == 7 or is_asked:
        return None
    asked = _asked(conn, member_id)
    once = [topic for topic, one in asked.items() if one.state == "open" and one.tries < MOST]
    never = [topic for topic in (*_FIRST_DAY, *_AREAS) if topic not in asked]
    topic = next((topic for topic in (*never, *once) if _is_there(conn, member_id, topic)), None)
    if topic is None:
        return None
    line = Line(_text(conn, member_id, topic, now))
    return Part(None, (line,), sends=True, sent=lambda shown: _put(conn, member_id, topic, now))


def comes_daily(conn: sqlite3.Connection, member_id: int, today: date) -> bool:
    """Does the briefing come today even if there is nothing in it? Not yet on the day on which a parent begins."""
    day = day_of(conn, member_id, today)
    return day is not None and day > 1


# ---- a message ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Before:
    """What was open before moss took up a message."""

    topic: Topic | None
    is_in_round: bool  # the questions about the family
    has_thoughts: bool  # "Soll ich sie festhalten?"


def before(conn: sqlite3.Connection, member_id: int, now: int) -> Before:
    asked, asking = _open(conn, member_id, now), store.asking(conn, member_id)
    return Before(
        None if asked is None else asked.topic,
        asking is not None and asking.mode == "round",
        confirm.asks_about_thoughts(conn, member_id),
    )


def answer(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> str | None:
    """The reply to a short answer to the open question. None: the message is something else, or something else that
    moss has asked waits for it. `knew`: as in `chat.respond`."""
    asked = _open(conn, member_id, now)
    if asked is None or (knew is not None and not knew.text(asked.at)) or _waits(conn, member_id, now):
        return None
    command = chat_facts.command(typed)
    with memory._transaction(conn):
        if command == "skip":
            _settle(conn, member_id, asked.topic, now, "skipped")
            return SKIPPED_TEXT
        if command == "end":
            return LATER_TEXT
        if asked.topic in _AREAS:
            return _who(conn, member_id, asked.topic, typed, now)
        if asked.topic == "time":
            return _time(conn, member_id, typed, now)
        if asked.topic == "counts":
            return _counts(conn, member_id, typed, asked.at, now)
        if asked.topic == "head" and " ".join(chat_plans._words(typed)) in _NOTHING:
            _settle(conn, member_id, "head", now)
            return "Gut."
    return None


def _waits(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Has moss asked something else that the next message can answer?"""
    return bool(
        confirm.asked_at(conn, member_id, now)
        or chat_facts.asked_at(conn, member_id, now)
        or chat_plans.in_talk(member_id, now)
        or chat_plans.takes_ok(member_id, now, lambda at: True)
    )


def _who(conn: sqlite3.Connection, member_id: int, topic: Topic, typed: str, now: int) -> str | None:
    other = keep.other_parent(conn, member_id)
    names = {" ".join(chat_plans._words(name)): who for name, who in _first_names(conn, member_id, other)}
    said = " ".join(word for word in chat_plans._words(typed) if word not in _AROUND_WHO)
    who = names.get(said) or _WHO.get(said)
    if who is None:
        return None
    _settle(conn, member_id, topic, now, answer=who)
    memory.end_undo(conn, member_id)
    area = _AREAS[topic]
    noted = _NOTED[who].format(name=chat_back.name_of(conn, member_id, other).replace("dem anderen", "der andere"))
    return f"Danke, notiert: {area[0].upper()}{area[1:]}, {noted}."


def _first_names(conn: sqlite3.Connection, member_id: int, other: int | None) -> list[tuple[str, Who]]:
    """The first names of both, as this parent may read them. Without a name there is none to compare."""
    pairs: tuple[tuple[int | None, Who], ...] = ((member_id, "me"), (other, "other"))
    known = [(member, who) for member, who in pairs if member is not None and store.person_of(conn, member) is not None]
    return [(chat_back.name_of(conn, member_id, member), who) for member, who in known]


def _time(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    found = _CLOCK.fullmatch(" ".join(typed.casefold().split()).strip(" .,!"))
    if found is None:
        return None
    try:
        at = time(int(found["h"]), int(found["m"] or 0))
        if found["half"]:
            at = time(at.hour - 1, 30)
    except ValueError:
        return NO_SUCH_TIME_TEXT
    if not scheduler.EARLIEST_MORNING <= at <= scheduler.LATEST_MORNING:
        return NO_SUCH_TIME_TEXT
    here = datetime.fromtimestamp(now, TZ)
    last = memory.marker(conn, f"daily-{member_id}")
    first = scheduler.set_morning(conn, member_id, at, here, None if last is None else date.fromisoformat(last))
    _settle(conn, member_id, "time", now)
    memory.end_undo(conn, member_id)
    return TIME_SET_TEXT.format(day="heute" if first == here.date() else "morgen", time=f"{at:%H:%M}")


def _counts(conn: sqlite3.Connection, member_id: int, typed: str, asked_at: int, now: int) -> str | None:
    """Only a plain yes, and only if it can mean nothing else: moss must not count without one."""
    clear = _COUNTING.fullmatch(typed.casefold().strip(" .!"))
    said = confirm.read_answer(typed)
    if clear is not None:
        is_yes = clear["said"] == "ja"
    elif said is None or not said.is_plain:
        return None
    elif receipt.came_between(conn, member_id, asked_at, now):
        return COUNTS_UNSURE_TEXT
    else:
        is_yes = said.yes
    conn.execute("UPDATE settling SET agreed_at = ? WHERE member_id = ?", (now if is_yes else None, member_id))
    _settle(conn, member_id, "counts", now)
    memory.end_undo(conn, member_id)
    return COUNTS_YES_TEXT if is_yes else COUNTS_NO_TEXT


def from_the_head(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """What a parent writes right after "Was geht dir gerade im Kopf herum?", if nothing else understands it. It must
    not go to Claude."""
    asked = _open(conn, member_id, now)
    if asked is None or asked.topic != "head" or now - asked.at > confirm.TTL_SECONDS or "?" in text:
        return None
    words = chat_plans._words(text)
    if not words or {*words} <= chat_plans._PARTICLES | chat_plans._SAY_YES | chat_plans._SAY_NO:
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    return chat_head.claim(conn, member_id, f"Kopf leeren: {text}", now, engine, send_now)


def go_on(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before) -> str | None:
    """The next question of the first day, below the answer to the message that has settled the one before it."""
    if day_of(conn, member_id, _day(now)) is None:
        return None
    asked, command = _asked(conn, member_id), chat_facts.command(typed)
    asking = store.asking(conn, member_id)
    is_in_round = asking is not None and asking.mode == "round" and bool(chat_facts.asked_at(conn, member_id, now))
    is_over = not is_in_round and (was.is_in_round or command in ("hello", "questions"))
    with memory._transaction(conn):
        if is_over and "family" not in asked:
            _settle(conn, member_id, "family", now)
        if confirm.asks_about_thoughts(conn, member_id) and not was.has_thoughts and "head" in asked:
            _settle(conn, member_id, "head", now)
        asked = _asked(conn, member_id)
        is_settled = was.topic is not None and asked[was.topic].state != "open"
        is_turn = is_over or is_settled or (was.has_thoughts and "head" in asked)
        is_first_day = day_of(conn, member_id, _day(now)) == 1  # later the mornings ask, one question a day
        if command == "end" or not is_turn or not is_first_day or _waits(conn, member_id, now):
            return None
        topic = next((topic for topic in _FIRST_DAY if topic not in asked), None)
        if topic is None or topic == "family" or any(asked[one].state == "open" for one in _FIRST_DAY if one in asked):
            return None
        _put(conn, member_id, topic, now)
    chat_plans.end_visits(member_id)  # the last question of moss counts
    return _text(conn, member_id, topic, now)
