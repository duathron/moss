"""The question on the morning after an appointment about health (part V11, task 3), and what a parent answers to it.

Everything here is decided on the device, and nothing is stored: the answer to a simple reply is a sentence that makes a
proposal once the parent sends it. What waits for an answer is in `chat_plans`, only in memory and without any title.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from itertools import groupby
from typing import TYPE_CHECKING, Final

from moss import chat_facts, chat_plans, confirm, thinking
from moss.briefing import MAX_TITLES, Appointment, appointments, shared_appointments
from moss.chat_plans import Bare, day_words, key
from moss.cli_text import quote
from moss.scheduler import TZ

if TYPE_CHECKING:
    from moss.late import Knew

LAST_DAYS: Final = timedelta(days=14)  # what is older nobody is asked about, however long moss was off
EXAMPLE_IN: Final = timedelta(days=14)  # the day in the example
_ASK: Final = "Gibt es einen Folgetermin? Wenn nicht, schreib einfach nichts. Sonst "
_EXAMPLE: Final = "schreib diesen Satz mit dem richtigen Tag, der hier ist nur ein Beispiel: "
_READY: Final = "Dann schreib: "
_ALSO: Final = "\nOder für dich allein: "
_NO_VISIT: Final = "Gut."

# Only for this question, in the form of `key`; the filter for health has its own list. In doubt moss asks nothing.
_STOP: Final = re.compile(
    # cancelled or moved
    r"abgesagt|\babsage|faellt aus|ausgefallen|entfaellt|verschoben|verlegt|storniert"
    # a farewell
    r"|einschlaefer|hospiz|palliativ|abbruch|abtreib|fehlgeburt|totgeburt|sternenkind|sterbe|beerdig|bestatt|trauer"
    # somebody visits, calls or collects
    r"|\bbesuch|\bkranken(?:haus)?besuch|\banruf|\brueckruf|telefon|abhol|\babzuholen|\bbesorgen|apotheke"
    # no doctor at all
    r"|blutspend|elternabend|kurs(?:e|es|en)?\b"
)


def _kind(title: str) -> str:
    """The title without digits and signs: "Logopädie Mika 1/10" and "Logopädie Mika 2/10" are the same course."""
    return " ".join(re.findall(r"[^\W\d_]+", key(title)))


def _found(
    conn: sqlite3.Connection, member_id: int, since: date, today: date
) -> tuple[list[Appointment], list[Appointment]]:
    """What ended since then and may have a follow-up: what both parents know of, and what only this one does.

    Not if this person can read of a later date of the same kind, and not if a plan for it asks already.
    """
    yesterday = today - timedelta(days=1)
    since = max(since, today - LAST_DAYS)
    known = appointments(conn, member_id, since, today + thinking.AHEAD)
    found = [
        one
        for one in known
        if one.at is not None and since <= one.end <= yesterday and _STOP.search(key(one.title)) is None
        if not any(other.day > one.end and _kind(other.title) == _kind(one.title) for other in known)
        if chat_plans._is_health(conn, member_id, one.title, one.day, asks=False)
        if not chat_plans.asks_by_itself(conn, member_id, one.title, one.day, one.end)
    ]
    shared = shared_appointments(conn, since, yesterday)
    return [one for one in found if one in shared], [one for one in found if one not in shared]


def _were(those: Sequence[Appointment], today: date) -> str:
    """`Am Mo 22.02. war „A“, gestern waren „B“ und „C“.` It names five titles at most."""
    by_day = sorted(those, key=lambda one: one.end)
    said = []
    for end, group in groupby(by_day[:MAX_TITLES], key=lambda one: one.end):
        titles = [quote(one.title) for one in group]
        when = "gestern" if end == today - timedelta(days=1) else f"am {day_words(end, today)}"
        names = " und ".join(filter(None, (", ".join(titles[:-1]), titles[-1])))
        said.append(f"{when} {'war' if len(titles) == 1 else 'waren'} {names}")
    more = len(those) - MAX_TITLES
    text = ", ".join(said) + (f", dazu {more} weitere" if more > 0 else "")
    return f"{text[0].upper()}{text[1:]}."


def _sentence(
    conn: sqlite3.Connection, member_id: int, those: Sequence[Appointment], day: str, now: int, *, private: bool
) -> str:
    """The command for the next one. With the title only if there is no doubt which of them is meant."""
    title = those[0].title if len(those) == 1 else None
    return chat_plans.follow_up(conn, member_id, title, day, now, private=private)


def _example_day(now: int) -> str:
    return f"{datetime.fromtimestamp(now, TZ).date() + EXAMPLE_IN:%d.%m.}"


def question(conn: sqlite3.Connection, member_id: int, since: date, now: int) -> str:
    """The question for the visits that ended since then, or "". What stands only in the own calendar is offered as a
    private plan."""
    today = datetime.fromtimestamp(now, TZ).date()
    lines = []
    for those, private in zip(_found(conn, member_id, since, today), (False, True), strict=True):
        if those:
            sentence = _sentence(conn, member_id, those, _example_day(now), now, private=private)
            lines.append(f"{_were(those, today)} {_ASK}{_EXAMPLE}{sentence}")
    return "\n".join(lines)


def answer(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> str | None:
    """The reply to a simple answer to the question of this morning. None: the message is something else.

    It changes nothing and asks nobody. What still waits for a yes or no comes first, and a question that the writer
    could not know yet gets no answer (`knew`, as in `chat.respond`).
    """
    asked = chat_plans.visits_asked(member_id)
    if asked is None or (knew is not None and not knew.text(asked.at)):
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    if datetime.fromtimestamp(asked.at, TZ).date() != today:
        return None
    if confirm.asked_at(conn, member_id, now) or chat_facts.asked_at(conn, member_id, now):
        return None
    got = chat_plans.visit_answer(typed, now)
    if got is None:
        return None
    if got == Bare(False):
        chat_plans.end_visits(member_id)
        return _NO_VISIT
    both, own = _found(conn, member_id, asked.since, today)

    def write(day: str) -> str:
        ways = [_sentence(conn, member_id, those, day, now, private=False) for those in (both,) if those]
        if own or not both:  # if the calendar is gone meanwhile, the private one is the safe one
            ways.append(_sentence(conn, member_id, own, day, now, private=True))
        return _ALSO.join(ways)

    if isinstance(got, Bare):
        return f"Dann {_EXAMPLE}{write(_example_day(now))}"
    return chat_plans.with_day(got, write, _READY, now)
