"""Plans in the chat (part V8): the one text that shows a proposal, for the chat and for the briefing, and the places
where `chat.py` calls this file. Those are empty until V8 fills them (part V4b made them); `chat.py` stays as it is.

Everything is read as the person who gets the text. What is stored stands in „…“, and `memory` keeps no quotation mark
in a stored text, so a letter of the Kita can never go on in the voice of moss.

Nothing here calls `confirm.answer`: `chat.py` has done so before, and after an error it brings an offer back.
"""

import sqlite3
from collections.abc import Callable
from datetime import date, datetime
from string import ascii_lowercase
from typing import Final

from moss import brain, confirm, memory
from moss.cli_text import NOT_YET_TEXT, UNSEEN_TEXT
from moss.memory import Plan, Step
from moss.scheduler import TZ

# What Claude may understand that this file answers. `chat.py` takes the owner of every intent from here.
INTENTS: Final = ("vorhaben", "vorbereiten", "erledigt", "streichen", "übergeben", "verschieben")
_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_FAR: Final = 183  # days: from here on a day without its year could be taken for the one of another year
_GUESS: Final = "etwa"  # moss proposed this day, nobody named it
_TEXT_DAY: Final = "Im Text steht auch "  # so `thinking` (V5) begins its question about a day that is in no step


def _day(day: date, today: date) -> str:
    year = f"{day:%Y}" if abs((day - today).days) >= _FAR else ""
    return f"{_WEEKDAYS[day.weekday()]} {day:%d.%m.}{year}"


def _source(step: Step, plan: Plan) -> str:
    """Who named the day. The days of a check-up are calculated from the official table: nobody named them."""
    if plan.kind == "checkup":
        return ""
    if not step.due_fixed:
        return _GUESS
    return "laut Text" if plan.origin == "text" else "fest"


def _owner(step: Step, member_id: int) -> str:
    """Empty for an open step. A member has no name yet: `store.person_of` comes with part V9."""
    if step.owner == "open":
        return ""
    if step.owner == "both":
        return ", für euch beide"
    return ", für dich" if step.member_id == member_id else ", für den anderen Elternteil"


def _step_line(step: Step, plan: Plan, member_id: int, today: date) -> str:
    until = f"{_source(step, plan)} bis {_day(step.due_on, today)}".strip()
    return f"{step.id} „{step.text}“, {until}{_owner(step, member_id)}"


def lettered(plan: Plan) -> dict[str, str]:
    """Letter -> question, by the place in the stored list: what is shown and what an answer "b: ..." means."""
    return dict(zip(ascii_lowercase, plan.questions, strict=False))


def _title(conn: sqlite3.Connection, member_id: int, plan: Plan, today: date) -> str:
    """Title and day. A check-up has its child and the latest day on which it is still possible, both with the year."""
    child = ""
    if plan.kind == "checkup":
        about = None if plan.about is None else memory.entry(conn, member_id, plan.about)
        child = " ohne Kind" if about is None else f" für „{memory.label(about.content)}“"
    if plan.kind == "checkup" and plan.end_on is not None:
        days = f"{plan.target_on:%d.%m.%Y} bis spätestens {plan.end_on:%d.%m.%Y}"
    else:
        days = _day(plan.target_on, today)
        if plan.end_on is not None and plan.end_on != plan.target_on:
            days += f" bis {_day(plan.end_on, today)}"
    guess = "" if plan.target_fixed else f"{_GUESS} "
    return f"„{plan.title}“{child}, {guess}{days}"


def plan_text(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The whole proposal in one message, never shortened.

    None unless `number` is a plan this person may see and can still say yes to. The caller cannot tell why: a private
    proposal of the other parent is like a number that never existed. The caller asks for active members only.
    """
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or not memory.is_open(found, now):
        return None
    plan = found.content
    if memory._is_past(plan.target_on if plan.end_on is None else plan.end_on, now):  # as `memory.activate` decides
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    readers = "nur für dich" if found.private else "für euch beide"
    lines = [f"Vorschlag {number}, {readers}: {_title(conn, member_id, plan, today)}"]
    lines += [_step_line(step, plan, member_id, today) for step in plan.steps]
    if not plan.target_fixed or any(_source(step, plan) == _GUESS for step in plan.steps):
        lines.append(f"(„{_GUESS}“ heißt: von mir vorgeschlagen.)")
    if plan.note is not None:
        lines.append(f"Notiz: „{plan.note}“")
    questions = lettered(plan)
    days = [f"{letter}) „{q}“" for letter, q in questions.items() if q.startswith(_TEXT_DAY)]
    if days:
        lines += ["Das kann eine Frist sein, und ich habe keinen Schritt dafür:", *days]
    optional = [f"{letter}) „{q}“" for letter, q in questions.items() if not q.startswith(_TEXT_DAY)]
    if optional:
        lines += ["Du musst nichts beantworten. Es hilft mir aber:", *optional]
    answers = f"Einplanen: ja {number}. Nicht einplanen: nein {number}."
    if questions:
        answers += f" Fragen beantworten: antwort {number}: und dein Text."
    return "\n".join([*lines, answers])


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself, before anybody else reads it. None: not ours.

    A `ja` or `nein` without a question comes here too, and `ok`. `engine`: the access to Claude, with or without the
    release for understanding. `send_now` sends one message before the answer; without it that message is left out. It
    is bound to the person who writes, for this message only: never keep it, and never use it for the other parent.

    Nobody tells this function that an offered reminder was dropped just now: an `ok` can be meant for that one, so it
    must never decide a proposal.
    """
    return None


def handle(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    wish: brain.Wish,
) -> str:
    """The answer to an intent of `INTENTS` that Claude understood. It never changes anything without a `ja`.

    It may store a question with `confirm.ask`. If it raises, that question is gone again.
    """
    return NOT_YET_TEXT


def show_unseen(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The whole proposal for a parent who said yes before having seen it. None if there is nothing left to show."""
    shown = plan_text(conn, member_id, number, now)
    return None if shown is None else f"{UNSEEN_TEXT}\n{shown}"


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """A line below the reply to a yes or no about an entry or a step. What was answered is stored already."""
    return None


def in_talk(member_id: int, now: int) -> bool:
    """Does this file take the next message as a free answer?"""
    return False


def end_talk(member_id: int) -> None:
    """The next message is no free answer any more."""
