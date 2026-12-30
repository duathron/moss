"""Ordinary questions about the state of moss (part W10-3): "ist das Protokoll noch an?", "wann kommt das nächste
Briefing?".

- One table: the words of a topic, and the words that may stand around them. Every word of the message has to be one of
  these, so "Wann ist die Pause bei Mika?" goes on as if this file did not exist.
- The answer comes from the functions that know the state, in one line: the state, and the word that changes it.
- Only what this parent has set. Nothing goes to Claude.
"""

import logging
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Final

from moss import chat_plans, local, memory, protocol, scheduler, state, sundays
from moss.brain import Engine
from moss.scheduler import TZ

log = logging.getLogger(__name__)

PROTOCOL_TEXTS: Final = {
    True: "Ja, dein Protokoll ist an. Ausschalten und löschen: Protokoll aus",
    False: "Nein, dein Protokoll ist aus. Einschalten: Protokoll an",
}
PAUSED_TEXT: Final = "Ja, bis {until:%H:%M} Uhr. Beenden: Weiter"
NOT_PAUSED_TEXT: Final = "Nein. Zwei Stunden Ruhe: Pause"
MORNING_TEXT: Final = "{day} um {at:%H:%M} Uhr, wenn etwas ansteht. Andere Uhrzeit: Briefing um 8"
WEEK_TEXT: Final = "{day} um {at:%H:%M} Uhr kommt eure Woche."
CLAUDE_TEXTS: Final = {
    "none": "Nein, Claude ist hier nicht eingerichtet. Einfache Sätze verstehe ich trotzdem.",
    "off": "Nein, Claude lässt mich gerade nicht hinein. Das lässt sich nur am Raspberry Pi beheben: sudo mossd status",
    "lost": "Gerade nicht, zuletzt kam keine Antwort. Ich versuche es bei der nächsten Nachricht wieder.",
    "ok": "Soweit ich weiß, ja. Ob Claude antwortet, merke ich erst, wenn ich etwas frage.",
}
BROKEN_TEXT: Final = (
    "Fast alles. Das kleine Sprachmodell auf dem Raspberry Pi antwortet seit über einer Stunde nicht. Ob etwas nach "
    "Gesundheit klingt, erkenne ich darum nur an einzelnen Wörtern. Am Raspberry Pi nachsehen: sudo mossd status"
)
_DOES_ALL_WORK: Final = re.compile(
    r"(?:laeuft|funktioniert|geht|klappt) (?:(?:bei dir|denn|noch|gerade|jetzt) )*alles(?: noch| gut| rund| bei dir)*"
    r"|ist (?:bei dir )?(?:noch )?alles (?:ok|okay|in ordnung|gut)"
)

_TOPICS: Final = {
    "protocol": chat_plans._set("protokoll protokollierst"),
    "pause": chat_plans._set("pause pausiert pausierst ruhe"),
    "next": chat_plans._set("briefing morgenbriefing wochenbriefing nachricht meldest meldung hoere"),
    "settings": chat_plans._set("eingestellt einstellung einstellungen"),
    "claude": chat_plans._set("claude"),
}
_FIRST: Final = chat_plans._set(
    """ist sind bist hast habe haben laeuft laeufst wann wie bis um welche was gibt funktioniert geht steht antwortet
    kommt protokollierst pausierst erreichst kannst"""
)
_AROUND: Final = _FIRST | chat_plans._set(
    """das dein mein unser die der den du ich wir mir mich dich uns noch jetzt gerade denn eigentlich schon an aus aktiv
    auf in im lange von dir viel uhr naechste naechstes naechsten wieder als es erreichbar da online moss alles
    eingeschaltet angeschaltet ausgeschaltet eben mal bitte bekomme meine deine zu heute morgen ein"""
)

_OFF: Final = chat_plans._set("aus ausgeschaltet")  # asked the other way round, so no yes or no stands in front


def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: Engine | None) -> str | None:
    """None: not such a question."""
    words = chat_plans._words(text)
    if _DOES_ALL_WORK.fullmatch(" ".join(words)) is not None and local.here().is_broken():
        return BROKEN_TEXT  # else this question goes the way of every message
    topics = [name for name, about in _TOPICS.items() if not about.isdisjoint(words)]
    if len(topics) != 1 or len(words) < 2 or words[0] not in _FIRST:
        return None
    if not {*words} <= _AROUND | _TOPICS[topics[0]]:
        return None
    if topics[0] in ("protocol", "pause") and (words[0] == "was" or "morgen" in words):
        return None  # "Was ist das Protokoll?", "Was gibt es morgen in der Pause?"
    if topics[0] == "claude":
        return CLAUDE_TEXTS[_claude(engine)]
    if topics[0] == "next" and words[0] not in ("wann", "um", "kommt"):
        return None  # "Was ist im Briefing?"
    answer = _ANSWERS[topics[0]](conn, member_id, now)
    if _OFF.isdisjoint(words):
        return answer
    answer = answer.removeprefix("Ja, ").removeprefix("Nein, ")
    return answer[:1].upper() + answer[1:]


def _protocol(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    try:
        return PROTOCOL_TEXTS[protocol.is_on(conn, member_id, now)]
    except Exception as exc:  # as `protocol` does for a file that no version of moss has written
        log.warning("protocol not read: %s", type(exc).__name__)
        return protocol.UNREADABLE_TEXT


def _pause(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    until = state.paused_until(conn, member_id, now)
    return NOT_PAUSED_TEXT if until is None else PAUSED_TEXT.format(until=datetime.fromtimestamp(until, TZ))


def _next(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """The daily briefing or the one of Sunday evening, whichever comes first."""
    at = datetime.fromtimestamp(now, TZ)
    today = at.date()
    last = {kind: memory.marker(conn, f"{kind}-{member_id}") for kind in ("daily", "weekly")}
    had = {kind: day is not None and date.fromisoformat(day) == today for kind, day in last.items()}
    morning = scheduler.morning_on(conn, member_id, today)
    if at.time() < morning and not had["daily"]:
        return MORNING_TEXT.format(day="Heute", at=morning)
    if today.isoweekday() == 7 and at.time() < scheduler.EVENING and not had["weekly"]:
        return WEEK_TEXT.format(day="Heute", at=scheduler.EVENING)
    return MORNING_TEXT.format(day="Morgen", at=scheduler.morning_on(conn, member_id, today + timedelta(1)))


def _claude(engine: Engine | None) -> str:
    if engine is None:
        return "none"
    if any(engine.health.counts[reason] for reason in ("auth", "cert", "key")):  # until the next start
        return "off"
    return "lost" if engine.health.fails else "ok"


_ANSWERS: Final[dict[str, Callable[[sqlite3.Connection, int, int], str]]] = {
    "protocol": _protocol,
    "pause": _pause,
    "next": _next,
    "settings": sundays.overview,
}
