"""The first two weeks with moss (part W9-1): the first day, the time of the morning briefing, who takes care of what.

- A parent begins with their first own message, never with the greeting of moss. `first_day` alone decides from when the
  two weeks count.
- On the first day moss asks one thing after the other in the chat, always below an answer: the family (`chat_family`),
  what is on their mind (`chat_head`), when the briefing shall come, and whether it may count. From the second day on
  there is one question in a morning briefing, and none on a Sunday. What nobody answers comes a second time and then
  never again.
- What was asked, when and how often is in the store, so a restart loses nothing. A question of the morning is noted
  once the briefing is out.
- "ich", "beide" or "um 7" is an answer only while the question is the last thing moss has asked or sent, and until the
  next morning briefing (`_current`). `Briefing um 8` and `Mitzählen nein` count at any time.
- A short message that nobody understands gets the question once more instead of going to Claude (`not_understood`).
- Everything comes from the program. Nothing here goes to Claude, and no text tells what the other parent has said.
"""

import difflib
import re
import sqlite3
from collections.abc import Iterable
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
    chat_over,
    chat_plans,
    confirm,
    keep,
    matching,
    memory,
    parse,
    pilot,
    receipt,
    scheduler,
    store,
)
from moss.briefing import Line, Part
from moss.memory import Gathered
from moss.scheduler import TZ

if TYPE_CHECKING:
    from moss.late import Knew

DAYS: Final = 14  # so long the morning briefing comes every day
LAST_ASKING: Final = 13  # the last day with a question about an area
MOST: Final = 2  # times that a question is put
LATE_MORNING: Final = time(8)  # after it moss says what a late briefing means

Topic = Literal[
    *("family", "head", "time", "counts"),
    *("school", "birthdays", "shopping", "household", "animals", "dates"),
    *("amount", "lead", "missing"),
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
FAMILY_TEXT: Final = f"Ein paar Fragen zu eurer Familie habe ich noch. Magst du, schreib: Fragen. {_SKIP}"
HEAD_TEXT: Final = (
    "Was geht dir gerade im Kopf herum? Schreib alles in eine Nachricht, so: Kopf leeren: …, …, … "
    f"Was nach „Kopf leeren:“ steht, liest nur du, auch Claude nicht. {_SKIP}"
)
HEAD_ASKS_TEXT: Final = "Das ging nicht an Claude. Soll ich es als Gedanken festhalten, schreib davor: Kopf leeren: …"
TIME_TEXT: Final = (
    "Wann soll dein Morgenbriefing kommen? Es geht von 6 bis 11 Uhr, sonst bleibt es bei "
    f"{{time}}. Zum Beispiel: um 7:30. {_SKIP}"
)
NO_SUCH_TIME_TEXT: Final = "Das Morgenbriefing geht nur von 6 bis 11 Uhr. Zum Beispiel: Briefing um 7:30"
TIME_SET_TEXT: Final = "Gut, dein Morgenbriefing kommt ab {day} um {time} Uhr."
TIME_KEPT_TEXT: Final = "Gut, dein Morgenbriefing kommt weiter um {time} Uhr."
TIME_LATE_TEXT: Final = " Termine vor {time} Uhr am selben Tag stehen dann erst danach im Briefing."
TIME_CHANGE_TEXT: Final = " Ändern geht immer, zum Beispiel: Briefing um 8"
COUNTS_TEXT: Final = (
    "Darf ich acht Wochen lang mitzählen, wie oft ich euch verstehe, wie oft ich nachfrage und "
    "was Claude kostet? Nur Summen je Woche für euch beide zusammen, keine Texte und keine "
    f"Namen. Danach lösche ich sie. Ich fange erst an, wenn ihr beide ja gesagt habt. {_SKIP}"
)
COUNTS_YES_TEXT: Final = "Danke. Ich zähle, sobald ihr beide ja gesagt habt. Doch nicht? Schreib: Mitzählen nein"
COUNTS_BEGIN_TEXT: Final = (
    "Danke. Ihr habt beide ja gesagt, ab jetzt zähle ich acht Wochen lang. Doch nicht? Schreib: Mitzählen nein"
)
COUNTS_NO_TEXT: Final = (
    "Gut, ich zähle nichts. Falls es schon Summen gab, sind sie gelöscht. Doch mitzählen? Schreib: Mitzählen ja"
)
COUNTS_OVER_TEXT: Final = "Die acht Wochen sind vorbei, ich zähle nicht mehr."
COUNTS_UNSURE_TEXT: Final = "Meinst du das Mitzählen? Dann schreib: Mitzählen ja. Oder: Mitzählen nein"
AREA_TEXT: Final = (
    "Wer kümmert sich bei euch meistens um {area}? Sag: ich, {other}, beide oder wechselnd. "
    f"Eure Antworten zeige ich euch später beiden. {_SKIP}"
)
_NOTED: Final[dict[Who, str]] = {
    "me": "meistens du",
    "other": "meistens {name}",
    "both": "ihr beide",
    "turns": "mal so, mal so",
}
# The questions of the first Sunday, see `sundays`
SUNDAY_TEXTS: Final[dict[Topic, str]] = {
    "amount": f"Waren dir meine Vorschläge zu viel oder zu wenig? Sag: zu viel, zu wenig oder passt. {_SKIP}",
    "lead": f"Kommen meine Schritte zu früh oder zu spät? Sag: zu früh, zu spät oder passt. {_SKIP}",
    # the promise is about the command, so it holds whenever it is read (`sundays.missed`)
    "missing": "Was hat dir gefehlt? Schreib es so: Gefehlt: … Was nach „Gefehlt:“ steht, liest nur du, auch Claude "
    f"nicht. Von selbst ändere ich daran nichts. {_SKIP}",
}
AGAIN_TEXT: Final = "Meine Frage ist noch offen: {question}"
SKIPPED_TEXT: Final = "Gut, das lasse ich aus."
LATER_TEXT: Final = "Gut, ich frage morgens noch einmal."
NEXT_SUNDAY_TEXT: Final = "Gut, ich frage nächsten Sonntag noch einmal."
NOT_AGAIN_TEXT: Final = "Gut, dann frage ich nicht noch einmal."
LATER_IS_NO_LEAD_TEXT: Final = " Wolltest du sagen, dass ich mich später melden soll? Dann schreib: Vorlauf: später"
NOTHING_DUE_TEXT: Final = "Guten Morgen! Heute steht bei mir nichts an."
NO_DATE_TEXT: Final = "Guten Morgen! Heute steht bei mir kein Termin und kein Schritt an."  # if a proposal waits

_MARKS: Final = ("settling-passed", "settling-later", "settling-head")
SHORT: Final = 6  # words: so short a message can be an answer that moss has not understood
_ALIKE: Final = 0.78  # of two words, for one that is only mistyped
_COMMANDS: Final = tuple("ueberspringen schluss spaeter hilfe fragen pause weiter zurueck".split()) + ("kopf leeren",)
_TWO_WORDS: Final = re.compile(r"\s*(\w+\s+\w+)[\s:.,;!–-]*(.*)", re.DOTALL)

_CLOCK_WORD: Final = re.compile(r"[0-9]{1,2}[:.][0-9]{2}|\d+|[^\W\d_]+")
_HOURS: Final = {chat_plans.key(word): number for word, number in parse._NUMBER_OF.items()} | {"ein": 1}
_CLOCK: Final = re.compile(
    rf"(?:(?P<part>halb|viertel nach|viertel vor|dreiviertel) )?(?P<h>[0-9]{{1,2}}|{'|'.join(_HOURS)})"
    r"(?:[:.](?P<m>[0-9]{2}))?(?: uhr(?: (?P<late>[0-9]{2}|dreissig|fuenfzehn))?)?"
)
_PARTS: Final = {"halb": (-1, 30), "viertel nach": (0, 15), "viertel vor": (-1, 45), "dreiviertel": (-1, 45)}


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_AROUND_CLOCK: Final = chat_plans._PARTICLES | _set(
    "um gegen ab so etwa ungefaehr circa ca dann morgens frueh immer am besten vielleicht also mir reicht es "
    "das ist wie punkt"
)
_AS_IT_IS: Final = _set("passt bleibt bleiben lassen lass kann bisher")
_BRIEFING: Final = re.compile(r"\W*(?:(?:bitte|mein|das)\s+)*(?:morgen)?briefing\b\W*(?P<when>.+)", re.IGNORECASE)
_COUNTING: Final = re.compile(
    r"(?:bitte )?(?:mitz(?:ä|ae)hlen[:,]? (?P<said>ja|nein)|nicht (?:mehr )?mitz(?:ä|ae)hlen)(?: bitte)?"
)
_AREA_FIRST: Final = re.compile(r"\s*(?P<area>[^\W\d]+)(?: und [^\W\d]+)?\s*:\s*(?P<who>.+)", re.DOTALL)
_AROUND_WHO: Final = chat_plans._PARTICLES | _set(
    """meist meistens immer eher hauptsaechlich eigentlich oft fast alles allein alleine leider das die der den mein
    meine macht mach mache machen bin ist sind kuemmert kuemmere kuemmern sich mich uns und oder na also darum drum
    so natuerlich gleich"""
)
_WHO: Final[dict[str, Who]] = {
    **dict.fromkeys(("ich", "selbst"), "me"),
    **dict.fromkeys(("andere", "andre", "anderer", "elternteil", "mann", "frau", "partner", "partnerin"), "other"),
    **dict.fromkeys(("beide", "zusammen", "gemeinsam", "wir"), "both"),
    **dict.fromkeys(("wechselnd", "abwechselnd", "unterschiedlich"), "turns"),
}
_NO_OPINION: Final = _set("egal weiss nicht ich keine ahnung mir ist es das")
_LATER: Final = _set("spaeter nachher morgen")
_AROUND_LATER: Final = chat_plans._PARTICLES | _set("frag frage fragen kannst du mich noch einmal wieder erst dann")
_NOTHING: Final = frozenset({"nichts", "gerade nichts", "nix", "nein", "keine", "nichts besonderes"})
# A "ja" or "nein" is an answer to one of these: not while moss asks for another yes
ASK_YES_OR_NO: Final[frozenset[Topic]] = frozenset(("family", "head", "counts"))
_ASKING: Final = frozenset(("question", "choice", "time", "plan", "facts"))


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


def sunday_of(today: date) -> date:
    """The Sunday a weekly briefing of this day is about, also if it is caught up later."""
    return today - timedelta(days=today.isoweekday() % 7)


def sunday_number(conn: sqlite3.Connection, member_id: int, today: date) -> int | None:
    """1 for the first Sunday from the fourth day of this parent on, 2 for the one after it, and so on. None before."""
    first = first_day(conn, member_id)
    number = 0 if first is None else (sunday_of(today) - first - timedelta(days=3)).days // 7 + 1
    return number if number > 0 else None


def is_first_sunday(conn: sqlite3.Connection, member_id: int, today: date) -> bool:
    """Is this the Sunday, or the morning after it, on which the first of the three questions went out?"""
    return memory.marker(conn, f"settling-sunday-{member_id}") == sunday_of(today).isoformat()


def _day(at: int) -> date:
    return datetime.fromtimestamp(at, TZ).date()


def _day_start(at: int) -> int:
    return max(0, int(datetime.combine(_day(at), time(), TZ).timestamp()))


def forget_times(conn: sqlite3.Connection, now: int) -> None:
    """After the 14 days only the day is left of when a parent has written, agreed and was asked."""
    for (member_id,) in conn.execute("SELECT member_id FROM settling").fetchall():
        first, key = first_day(conn, member_id), f"settling-missing-{member_id}"
        if memory.marker(conn, key) is not None and not _guards(conn, member_id, now):
            memory.clear_marker(conn, key)
        if first is None or (_day(now) - first).days < DAYS or _current(conn, member_id, now) is not None:
            continue
        for table, column in (("settling", "begun_at"), ("settling", "agreed_at"), ("settling_question", "asked_at")):
            rows = conn.execute(
                f"SELECT DISTINCT {column} FROM {table} "  # noqa: S608 - only these three
                f"WHERE member_id = ? AND {column} IS NOT NULL",
                (member_id,),
            ).fetchall()
            for at in {at for (at,) in rows if at != _day_start(at)}:
                conn.execute(
                    f"UPDATE {table} SET {column} = ? WHERE member_id = ? AND {column} = ?",  # noqa: S608 - as above
                    (_day_start(at), member_id, at),
                )
        for mark in _MARKS:
            if memory.marker(conn, f"{mark}-{member_id}") is not None:
                memory.clear_marker(conn, f"{mark}-{member_id}")


# ---- what was asked ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Asked:
    topic: Topic
    at: int
    tries: int
    state: Literal["open", "answered", "skipped"]


def _asked(conn: sqlite3.Connection, member_id: int) -> dict[Topic, _Asked]:
    rows = conn.execute(  # the second Sunday has only an answer of before `Einspielen neu`
        "SELECT topic, asked_at, tries, state FROM settling_question WHERE member_id = ? AND sunday < 2 "
        "ORDER BY asked_at",
        (member_id,),
    )
    return {row[0]: _Asked(*row) for row in rows}


def _last_open(conn: sqlite3.Connection, member_id: int) -> _Asked | None:
    # in the second in which one is settled the next one is asked
    last = max(_asked(conn, member_id).values(), key=lambda one: (one.at, one.state == "open"), default=None)
    return last if last is not None and last.state == "open" else None


def _current(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None = None) -> _Asked | None:
    """The question that an answer of now can mean. The one rule for all of them: it is the last thing moss has asked or
    has sent by itself (`passed`), as far as the writer could know. The next morning briefing ends it too."""
    asked = _last_open(conn, member_id)
    if asked is None or not _is_in_time(conn, member_id, asked, now) or (knew is not None and not knew.text(asked.at)):
        return None
    since = memory.marker(conn, f"settling-passed-{member_id}")
    is_passed = since is not None and (knew is None or knew.text(int(since)))
    return None if is_passed or memory.marker(conn, f"settling-later-{member_id}") is not None else asked


def _passed_this_evening(
    conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None
) -> tuple[Topic | None, bool]:
    """A question of a Sunday that is over only because moss has written since, on the same evening. And does anything
    else wait for a word? Then "passt" is for that, but nobody says "zu viel" to it."""
    asked = _last_open(conn, member_id)
    if asked is None or asked.topic not in SUNDAY_TEXTS or _day(asked.at) != _day(now):
        return None, False
    if knew is not None and not knew.text(asked.at):
        return None, False
    is_later = memory.marker(conn, f"settling-later-{member_id}") is not None
    waits = confirm.asked_at(conn, member_id, now) or receipt.waiting(conn, member_id, now)
    return asked.topic, bool(is_later or waits or _is_something_open(conn, member_id, now))


def _is_in_time(conn: sqlite3.Connection, member_id: int, asked: _Asked, now: int) -> bool:
    """The second Sunday can lie behind the 14 days, where no briefing has to come: so its question ends by the clock,
    in the morning after it."""
    if asked.topic not in SUNDAY_TEXTS:
        return day_of(conn, member_id, _day(now)) is not None
    after = _day(asked.at) + timedelta(days=1)
    return datetime.fromtimestamp(now, TZ) < datetime.combine(after, scheduler.morning_on(conn, member_id, after), TZ)


def passed(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """moss has asked something else, or has written by itself. In the store, so a restart changes nothing."""
    if _last_open(conn, member_id) is not None and memory.marker(conn, f"settling-passed-{member_id}") is None:
        memory.set_marker(conn, f"settling-passed-{member_id}", str(now))


def asks(reply: str) -> bool:
    """Does this text of moss want an answer? Not the line that names `zurück`, and not a question that is a command.
    The open question, put once more, is still the same one."""
    if reply.startswith(AGAIN_TEXT.partition("{")[0]):
        return False
    return chat_plans._ASKS_YES_OR_NO.search(_bare(reply)) is not None


def _bare(reply: str) -> str:
    return _COMMAND_ASKS.sub("", chat_plans.without_hints(reply))


def asks_back(reply: str) -> bool:
    """Does moss ask for a piece that is missing in the message? Not a yes or no, and nothing it asks by itself."""
    return _ASKS_BACK.search(_bare(reply)) is not None


_COMMAND_ASKS: Final = re.compile(r"Was wei(?:ß|ss)t du[^?\n]*\?")
_ASKS_BACK: Final = re.compile(
    r"\b(?:(?:Ab|An|Auf|Bis|Zu)(?: zu)? (?:wann|we[lr]\w*)|Welche[rsnm]?|Wann soll|Was (?:davon|meinst|soll)|Meinst du"
    r"|Wer macht|Woran|Worauf)\b[^.?!\n]*\?"
)


def _put(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> None:
    conn.execute(
        "INSERT INTO settling_question (member_id, topic, sunday, asked_at, tries, state) "
        "VALUES (?, ?, ?, ?, 1, 'open') "
        "ON CONFLICT (member_id, topic, sunday) DO UPDATE SET asked_at = excluded.asked_at, tries = tries + 1",
        (member_id, topic, topic in SUNDAY_TEXTS, now),
    )
    memory.clear_marker(conn, f"settling-passed-{member_id}")
    memory.clear_marker(conn, f"settling-later-{member_id}")
    if topic in SUNDAY_TEXTS and memory.marker(conn, f"settling-sunday-{member_id}") is None:
        memory.set_marker(conn, f"settling-sunday-{member_id}", sunday_of(_day(now)).isoformat())
    if topic == "missing":  # who answers it on Monday, or after something else, means it too
        after = datetime.combine(_day(now) + timedelta(days=2), time(), TZ)
        guard(conn, member_id, int(after.timestamp()))


def guard(conn: sqlite3.Connection, member_id: int, until: int) -> None:
    """Until then no message goes to Claude that may be about what was missing, whatever came in between."""
    memory.set_marker(conn, f"settling-missing-{member_id}", str(until))


def _guards(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    until = memory.marker(conn, f"settling-missing-{member_id}")
    return until is not None and now < int(until) <= now + 2 * 86400 + 3600  # not from a clock that ran ahead


def _settle(
    conn: sqlite3.Connection,
    member_id: int,
    topic: Topic,
    now: int,
    state: Literal["answered", "skipped"] = "answered",
    answer: str | None = None,
) -> None:
    """Also for what a parent did before moss has asked for it."""
    conn.execute(
        "INSERT INTO settling_question (member_id, topic, sunday, asked_at, tries, state, answer) "
        "VALUES (?, ?, ?, ?, 1, ?, ?) "
        "ON CONFLICT (member_id, topic, sunday) DO UPDATE SET state = excluded.state, answer = excluded.answer",
        (member_id, topic, topic in SUNDAY_TEXTS, now, state, answer),
    )


def _postpone(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> str:
    """The parent has asked for it, so it costs no try. It comes first on the next morning with a question. One of the
    first Sunday comes on the second one, and never after that."""
    if topic in SUNDAY_TEXTS:
        memory.set_marker(conn, f"settling-later-{member_id}", str(now))
        said = NEXT_SUNDAY_TEXT if is_first_sunday(conn, member_id, _day(now)) else NOT_AGAIN_TEXT
        return said + (LATER_IS_NO_LEAD_TEXT if topic == "lead" else "")
    conn.execute(
        "UPDATE settling_question SET tries = 1 WHERE member_id = ? AND topic = ? AND sunday = 0", (member_id, topic)
    )
    memory.set_marker(conn, f"settling-later-{member_id}", str(now))
    return LATER_TEXT


def unsaid(conn: sqlite3.Connection, member_id: int, begun: int) -> None:
    """The answer moss has made from `begun` on did not get out: nobody has read the question in it, and a first message
    was no beginning."""
    conn.execute(
        "DELETE FROM settling_question WHERE member_id = ? AND asked_at >= ? AND state = 'open'", (member_id, begun)
    )
    conn.execute("DELETE FROM settling WHERE member_id = ? AND begun_at >= ?", (member_id, begun))
    since = memory.marker(conn, f"settling-passed-{member_id}")
    if since is not None and int(since) >= begun:  # what has passed it was not read either
        memory.clear_marker(conn, f"settling-passed-{member_id}")


def _other_name(conn: sqlite3.Connection, member_id: int, unnamed: str = "der andere") -> str:
    """The first name of the other parent, also if only this one has told it so far."""
    other = keep.other_parent(conn, member_id)
    if other is not None and store.person_of(conn, other) is not None:
        name = chat_back.name_of(conn, member_id, other)
        return unnamed if name == chat_back.name_of(conn, member_id, None) else name
    own = store.person_of(conn, member_id)
    parents = [
        one
        for one in memory.entries(conn, member_id, "fact", "active")
        if isinstance(one.content, memory.Fact) and one.content.role == "parent" and one.id != own
        # without a person of their own it could be themselves whom the other parent has named
        if own is not None or one.created_by == member_id
    ]
    return memory.label(parents[0].content).split()[0] if len(parents) == 1 else unnamed


def _text(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> str:
    if topic in _AREAS:
        return AREA_TEXT.format(area=_AREAS[topic], other=_other_name(conn, member_id))
    if topic in SUNDAY_TEXTS:
        return SUNDAY_TEXTS[topic]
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
    """The one question of the morning. `is_asked`: something else in this briefing waits for an answer. Then, and while
    anything else is open, this one waits for a day."""
    day = day_of(conn, member_id, today)
    if day is None or not 1 < day <= LAST_ASKING or today.isoweekday() == 7:
        return None
    if is_asked or _is_something_open(conn, member_id, now) or _is_sunday_owed(conn, member_id, today):
        return None
    asked = {topic: one for topic, one in _asked(conn, member_id).items() if topic not in SUNDAY_TEXTS}
    last = _last_open(conn, member_id)
    once = [topic for topic, one in asked.items() if one.state == "open" and one.tries < MOST]
    is_later = last is not None and memory.marker(conn, f"settling-later-{member_id}") is not None
    order: list[Topic] = [
        *([last.topic] if last is not None and last.topic in asked and is_later else []),
        *(topic for topic in _FIRST_DAY if topic not in asked),
        *(topic for topic in once if topic == "time"),  # until it is answered every briefing may come at a wrong time
        *(topic for topic in _AREAS if topic not in asked),
        *once,
    ]
    topic = next((topic for topic in order if _is_there(conn, member_id, topic)), None)
    if topic is None:
        return None
    line = Line(_text(conn, member_id, topic, now))
    return Part(None, (line,), sends=True, sent=lambda shown: _put(conn, member_id, topic, now))


def _is_sunday_owed(conn: sqlite3.Connection, member_id: int, today: date) -> bool:
    """Is the weekly briefing caught up this evening? Then its question is the one of the day."""
    last = memory.marker(conn, f"weekly-{member_id}")
    evening = datetime.combine(today, scheduler.EVENING, TZ)
    return sunday_number(conn, member_id, today) in (1, 2) and scheduler.briefing_due(
        "weekly", evening, None if last is None else date.fromisoformat(last)
    )


def _is_something_open(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Has moss just asked something else, or has a reminder just come?"""
    last = receipt.last_text(conn, member_id, now)
    is_new = last is not None and 0 <= now - last.at <= confirm.TTL_SECONDS
    waits = is_new and last is not None and (last.is_alarm or last.kind in _ASKING)
    return waits or confirm.choice(conn, member_id, now) is not None or chat_over._is_asked(conn, member_id, now)


def comes_daily(conn: sqlite3.Connection, member_id: int, today: date) -> bool:
    """Does the briefing come today even if there is nothing in it? Not yet on the day on which a parent begins."""
    day = day_of(conn, member_id, today)
    return day is not None and day > 1


# ---- a message ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Before:
    """What was open before moss took up a message."""

    topic: Topic | None = None  # the question of the first two weeks that an answer can mean, see `_current`
    is_in_round: bool = False  # the questions about the family
    thoughts: tuple[str, ...] = ()  # "Soll ich das Neue festhalten?"
    empties_head: bool = False  # what nobody understands may be a thought: it must not go to Claude
    has_missed: bool = False  # the same for what was missing, see `guard`
    evening: Topic | None = None  # asked this Sunday evening, but moss has sent something else since
    has_other: bool = False  # and that, or something else, waits for a word

    @property
    def has_thoughts(self) -> bool:
        return bool(self.thoughts)

    @property
    def stays_here(self) -> bool:
        """Whatever the message is: it does not go to Claude."""
        return self.empties_head or self.has_missed or self.topic == "missing"


@dataclass(frozen=True)
class Reply:
    """`way_out`: the command that changes it again, for a `zurück`."""

    text: str
    way_out: str | None = None


def before(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None = None) -> Before:
    asked, asking = _current(conn, member_id, now, knew), store.asking(conn, member_id)
    topic, thoughts = None if asked is None else asked.topic, confirm.thoughts_asked_about(conn, member_id)
    head = memory.marker(conn, f"settling-head-{member_id}")
    has_just = head is not None and 0 <= now - int(head) <= confirm.TTL_SECONDS
    is_in_round = asking is not None and asking.mode == "round"
    evening, has_other = _passed_this_evening(conn, member_id, now, knew) if topic is None else (None, False)
    is_guarded = _guards(conn, member_id, now)
    return Before(topic, is_in_round, thoughts, topic == "head" or has_just, is_guarded, evening, has_other)


def take(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before) -> Reply | None:
    """The reply to a short answer to the open question, and to the commands that change a setting at any time. None:
    the message is something else, or it is for something else that moss has asked."""
    if was.topic is None and not _may_be_a_command(typed):
        return None
    with memory._transaction(conn):
        command = _command(conn, member_id, typed, now)
        if command is not None or was.topic is None:
            return command
        words = chat_plans._words(typed)
        if _skips(typed):
            _settle(conn, member_id, was.topic, now, "skipped")
            return Reply(SKIPPED_TEXT)
        if _puts_off(typed):
            return Reply(_postpone(conn, member_id, was.topic, now))
        if was.topic in _AREAS and (who := _who(conn, member_id, typed)) is not None:
            return _take_who(conn, member_id, was.topic, who, now)
        if was.topic == "time" and (at := _clock(typed) or _as_it_is(typed)) is not None:
            return _take_time(conn, member_id, at, now)
        if was.topic == "counts" and (said := confirm.read_answer(typed)) is not None:
            # moss must not count without a clear yes
            is_clear = said.is_plain or not said.yes
            return _take_counts(conn, member_id, said.yes, now) if is_clear else Reply(COUNTS_UNSURE_TEXT)
        if was.topic == "head" and " ".join(words) in _NOTHING:
            _settle(conn, member_id, "head", now)
            return Reply("Gut.")
        said = confirm.read_answer(typed)
        if was.topic == "family" and said is not None and not said.yes:
            _settle(conn, member_id, "family", now, "skipped")
            return Reply(SKIPPED_TEXT)
        if said is not None and not receipt.waiting(conn, member_id, now):  # else it is for the reminder, as always
            return Reply(_again(conn, member_id, was.topic, now))
    return None


def _skips(typed: str) -> bool:
    words = {*chat_plans._words(typed)}
    return chat_facts.command(typed) == "skip" or (words <= _NO_OPINION and bool(words & {"egal", "ahnung", "weiss"}))


def _puts_off(typed: str) -> bool:
    words = {*chat_plans._words(typed)}
    return chat_facts.command(typed) == "end" or (words <= _LATER | _AROUND_LATER and bool(words & _LATER))


def _as_it_is(typed: str) -> Literal["as it is"] | None:
    words = {*chat_plans._words(typed)}
    return "as it is" if words & _AS_IT_IS and words <= _AS_IT_IS | _AROUND_CLOCK else None


def is_answer(conn: sqlite3.Connection, member_id: int, typed: str, was: Before) -> bool:
    """Would `take` read this as the answer to the open question? Without a yes and a no. Changes nothing."""
    if was.topic is None:
        return False
    if _skips(typed) or _puts_off(typed):
        return True
    if was.topic in _AREAS:
        return _who(conn, member_id, typed) is not None
    return was.topic == "time" and (_clock(typed) or _as_it_is(typed)) is not None


def is_setting(conn: sqlite3.Connection, member_id: int, typed: str) -> bool:
    """A command that `take` follows at any time. Changes nothing."""
    briefing = _BRIEFING.fullmatch(typed.strip())
    is_time = briefing is not None and _clock(briefing["when"]) is not None
    return is_time or _counting(typed) is not None or _area(conn, member_id, typed) is not None


def _counting(typed: str) -> re.Match[str] | None:
    return _COUNTING.fullmatch(" ".join(typed.casefold().split()).strip(" .!"))


def _may_be_a_command(typed: str) -> bool:
    return any((_counting(typed), _BRIEFING.fullmatch(typed.strip()), _AREA_FIRST.fullmatch(typed)))


def _command(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> Reply | None:
    """`Mitzählen nein`, `Briefing um 8`, `Einkauf: beide`: at any time, whatever is asked."""
    counting = _counting(typed)
    if counting is not None:
        return _take_counts(conn, member_id, counting["said"] == "ja", now)
    briefing = _BRIEFING.fullmatch(typed.strip())
    if briefing is not None and (at := _clock(briefing["when"])) is not None:
        return _take_time(conn, member_id, at, now)
    found = _area(conn, member_id, typed)
    return None if found is None else _take_who(conn, member_id, *found, now)


def _area(conn: sqlite3.Connection, member_id: int, typed: str) -> tuple[Topic, Who] | None:
    """`Einkauf: beide`."""
    named = _AREA_FIRST.fullmatch(typed)
    if named is not None and (who := _who(conn, member_id, named["who"])) is not None:
        asked, area = _asked(conn, member_id), chat_plans.key(named["area"])
        for topic, words in _AREAS.items():
            may_be_said = topic in asked or _is_there(conn, member_id, topic)  # the overview names those not asked too
            if may_be_said and area in chat_plans._words(words) and area not in _AROUND_WHO | {"eure"}:
                return topic, who
    return None


def _names(conn: sqlite3.Connection, member_id: int) -> dict[str, Who]:
    """The first names of both, as this parent may read them."""
    found: dict[str, Who] = {}
    if store.person_of(conn, member_id) is not None:
        found[chat_plans.key(chat_back.name_of(conn, member_id, member_id))] = "me"
    found[chat_plans.key(_other_name(conn, member_id, unnamed=""))] = "other"
    return {name: who for name, who in found.items() if name}


def _who(conn: sqlite3.Connection, member_id: int, typed: str) -> Who | None:
    """Every word must be known: "ich 37" and "ich nicht" are no answers."""
    words, known = chat_plans._words(typed), _WHO | _names(conn, member_id)
    if {*words} - known.keys() - _AROUND_WHO or "?" in typed:
        return None
    said = {known[word] for word in words if word in known}
    if "turns" in said or words.count("mal") > 1:
        return "turns"
    if "both" in said or len(said) > 1:
        return "both"
    return said.pop() if said else None


def _take_who(conn: sqlite3.Connection, member_id: int, topic: Topic, who: Who, now: int) -> Reply:
    _settle(conn, member_id, topic, now, answer=who)
    memory.end_undo(conn, member_id)
    area = _AREAS[topic].removeprefix("die ").removeprefix("eure ")
    noted = _NOTED[who].format(name=_other_name(conn, member_id, "der andere Elternteil"))
    return Reply(f"Danke, notiert: {area}, {noted}.", f"{area.split()[0]}: {'ich' if who == 'both' else 'beide'}")


def _clock(typed: str) -> time | Literal["none"] | None:
    """The time in "um 7", "7 Uhr 30", "halb sieben". "none": one that no clock shows. None: this is no time."""
    words = [chat_plans.key(word) for word in _CLOCK_WORD.findall(typed)]
    found = _CLOCK.fullmatch(" ".join(word for word in words if word not in _AROUND_CLOCK))
    if found is None:
        return None
    hour = _HOURS.get(found["h"]) or int(found["h"])
    late = {"dreissig": "30", "fuenfzehn": "15"}.get(found["late"], found["late"])
    back, minute = _PARTS.get(found["part"], (0, int(found["m"] or late or 0)))
    try:
        return time(hour + back, minute)
    except ValueError:
        return "none"


def _take_time(conn: sqlite3.Connection, member_id: int, at: time | Literal["none", "as it is"], now: int) -> Reply:
    here = datetime.fromtimestamp(now, TZ)
    old = scheduler.morning_on(conn, member_id, here.date() + timedelta(days=1))
    if at == "as it is":
        _settle(conn, member_id, "time", now)
        return Reply(TIME_KEPT_TEXT.format(time=f"{old:%H:%M}") + TIME_CHANGE_TEXT)
    if isinstance(at, str) or not scheduler.EARLIEST_MORNING <= at <= scheduler.LATEST_MORNING:
        return Reply(NO_SUCH_TIME_TEXT)
    last = memory.marker(conn, f"daily-{member_id}")
    first = scheduler.set_morning(conn, member_id, at, here, None if last is None else date.fromisoformat(last))
    _settle(conn, member_id, "time", now)
    memory.end_undo(conn, member_id)
    said = TIME_SET_TEXT.format(day="heute" if first == here.date() else "morgen", time=f"{at:%H:%M}")
    late = TIME_LATE_TEXT.format(time=f"{at:%H:%M}") if at > LATE_MORNING else ""
    return Reply(said + late + TIME_CHANGE_TEXT, f"Briefing um {old:%H:%M}")


def _take_counts(conn: sqlite3.Connection, member_id: int, is_yes: bool, now: int) -> Reply:
    """A no ends it at once for both, and nothing of it is left."""
    _settle(conn, member_id, "counts", now)
    memory.end_undo(conn, member_id)
    if not is_yes:
        conn.execute("UPDATE settling SET agreed_at = NULL WHERE member_id = ?", (member_id,))
        pilot.wipe(conn)
        return Reply(COUNTS_NO_TEXT, "Mitzählen ja")
    # who says yes a second time begins no new eight weeks
    conn.execute(
        "UPDATE settling SET agreed_at = ? WHERE member_id = ? AND (agreed_at IS NULL OR agreed_at > ?)",
        (now, member_id, now),
    )
    text = {"waits": COUNTS_YES_TEXT, "counts": COUNTS_BEGIN_TEXT, "over": COUNTS_OVER_TEXT}[pilot.state(conn, now)]
    return Reply(text, "Mitzählen nein")


# ---- what nobody has understood ----------------------------------------------------------------------------------


def _again(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> str:
    return AGAIN_TEXT.format(question=_text(conn, member_id, topic, now))


def comes_back(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> str | None:
    """The question once more, below something that has come in between and is over."""
    return still_open(conn, member_id, now, before(conn, member_id, now, knew))


def still_open(conn: sqlite3.Connection, member_id: int, now: int, was: Before) -> str | None:
    """The question once more, instead of a hint about an older one."""
    return None if was.topic is None else _again(conn, member_id, was.topic, now)


def _names_a_day(text: str, now: int) -> bool:
    """A day or a clock time. "morgens" and "abends" are none: "morgens ich, abends Jonas"."""
    is_hour = chat_head._AN_HOUR.search(text) is not None
    return chat_plans._cut_day(text, now).day is not None or is_hour or re.search(r"[0-9]", text) is not None


def _has_a_thing(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    """Is there something in it to come back to? "weiß nicht" and "Gute Nacht" are nothing."""
    if not chat_plans._WORD.findall(text):
        return False
    return chat_over._has_a_thing(text, matching.read(text, chat_over._people(conn, member_id)))


def _wants_something_else(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """Surely no answer: it names a thing, and a day or more than a few words with it. An answer with its reason is one:
    "meistens Jonas, weil ..." """
    words = chat_plans._words(text)
    if "weil" in words or not _has_a_thing(conn, member_id, text):
        return False
    return len(words) > SHORT or _names_a_day(text, now)


def _begins_like_an_answer(topic: Topic | None, text: str) -> bool:
    if topic == "time":
        return any(_clock(" ".join(text.split()[:n])) is not None for n in (1, 2, 3))
    return topic == "counts" and bool({*chat_plans._words(text)[:1]} & (chat_plans._SAY_YES | chat_plans._SAY_NO))


def _looks_like(text: str, commands: Iterable[str]) -> bool:
    plain = " ".join(chat_plans._words(text))
    return any(difflib.SequenceMatcher(None, plain, one).ratio() >= _ALIKE for one in commands)


def is_nearly_the_head(text: str) -> bool:
    """Does the message begin with a mistyped `Kopf leeren`? "Kopf leer gefegt" is written correctly."""
    found = _TWO_WORDS.fullmatch(text)
    is_empty = re.match(r"\s*kopf\s+leer\s+\w", text, re.IGNORECASE) is not None
    return found is not None and not is_empty and _looks_like(found[1], ("kopf leeren",))


def to_the_head(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    """`Kopf leeren: ...`, also mistyped, while moss has just asked for it. None: the message is something else."""
    found = _TWO_WORDS.fullmatch(text)
    if not was.empties_head or found is None or not _looks_like(found[1], ("kopf leeren",)):
        return None
    with memory._transaction(conn):
        if chat_plans._words(found[2]):
            return _with_the_others(conn, member_id, found[2], now, was)
        _keep_waiting(conn, member_id, now, was)
        return chat_head.HOW_TEXT


def _with_the_others(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    """These thoughts and those that still wait for a yes, in one question."""
    said = chat_head.claim(conn, member_id, "Kopf leeren: " + "\n".join((*was.thoughts, text)), now, None, None)
    _keep_waiting(conn, member_id, now, was)  # the new ones could not be taken
    chat_plans.end_talk(member_id)
    chat_plans.forget_text(member_id)
    memory.set_marker(conn, f"settling-head-{member_id}", str(now))
    return said


def _keep_waiting(conn: sqlite3.Connection, member_id: int, now: int, was: Before) -> None:
    """A message that was no answer does not throw away the thoughts moss has just asked about."""
    if was.thoughts and not confirm.asks_about_thoughts(conn, member_id):
        confirm.gather(conn, member_id, Gathered("thoughts", was.thoughts), now)


def not_understood(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    """The reply to a message that no other code understands, while a question is open or right after a thought. None:
    it goes on, and with `was.empties_head` without Claude."""
    if was.topic is None and not was.empties_head:
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    with memory._transaction(conn):
        if was.empties_head:
            return _thought(conn, member_id, text, now, was)
        if was.topic is None or _wants_something_else(conn, member_id, text, now):
            return None
        return _again(conn, member_id, was.topic, now)


def _thought(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    if was.topic is not None and _begins_like_an_answer(was.topic, text):  # the question after it is open already
        return _again(conn, member_id, was.topic, now)
    if _has_a_thing(conn, member_id, text) and not _looks_like(text, _COMMANDS):
        _keep_waiting(conn, member_id, now, was)
        return HEAD_ASKS_TEXT if "?" in text else _with_the_others(conn, member_id, text, now, was)
    _keep_waiting(conn, member_id, now, was)
    return None if was.topic is None else _again(conn, member_id, was.topic, now)


def go_on(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before, *, asks: bool) -> str | None:
    """The next question of the first day, below the answer to the message that has settled the one before it.
    `asks`: that answer is a question itself."""
    if day_of(conn, member_id, _day(now)) is None:
        return None
    asked, command = _asked(conn, member_id), chat_facts.command(typed)
    asking = store.asking(conn, member_id)
    is_in_round = asking is not None and asking.mode == "round" and bool(chat_facts.asked_at(conn, member_id, now))
    is_over = not is_in_round and (was.is_in_round or command in ("hello", "questions"))
    with memory._transaction(conn):
        if is_over and "family" not in asked:
            _settle(conn, member_id, "family", now)
        has_thoughts = confirm.asks_about_thoughts(conn, member_id)
        if has_thoughts and not was.has_thoughts and "head" in asked:
            _settle(conn, member_id, "head", now)
        if was.empties_head and (has_thoughts or was.has_thoughts):  # the next one can be on its way
            memory.set_marker(conn, f"settling-head-{member_id}", str(now))
        asked = _asked(conn, member_id)
        is_settled = was.topic is not None and asked[was.topic].state != "open"
        is_turn = is_over or is_settled or (was.has_thoughts and "head" in asked)
        is_first_day = day_of(conn, member_id, _day(now)) == 1  # later the mornings ask, one question a day
        if command == "end" or not is_turn or not is_first_day or asks:
            return None
        last = _last_open(conn, member_id)
        is_passed = memory.marker(conn, f"settling-passed-{member_id}") is not None
        if last is not None and was.has_thoughts and is_passed:  # only by one more thought: this question comes back
            conn.execute(
                "UPDATE settling_question SET asked_at = ? WHERE member_id = ? AND topic = ? AND sunday = 0",
                (now, member_id, last.topic),
            )
            memory.clear_marker(conn, f"settling-passed-{member_id}")
            return _text(conn, member_id, last.topic, now)
        topic = next((topic for topic in _FIRST_DAY if topic not in asked), None)
        if topic is None or topic == "family" or any(asked[one].state == "open" for one in _FIRST_DAY if one in asked):
            return None
        _put(conn, member_id, topic, now)
    chat_plans.end_visits(member_id)  # the last question of moss counts
    return _text(conn, member_id, topic, now)
