"""Plans in the chat (part V8). So far only the one text that shows a proposal, for the chat and for the briefing.

Everything is read as the person who gets the text. What is stored stands in „…“, and `memory` keeps no quotation mark
in a stored text, so a letter of the Kita can never go on in the voice of moss.
"""

import sqlite3
from datetime import date, datetime
from typing import Final

from moss import memory
from moss.memory import Plan, Step
from moss.scheduler import TZ

_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_FAR: Final = 183  # days: from here on a day without its year could be taken for the one of another year
_GUESS: Final = "etwa"  # moss proposed this day, nobody named it


def _day(day: date, today: date) -> str:
    year = f"{day:%Y}" if abs((day - today).days) >= _FAR else ""
    return f"{_WEEKDAYS[day.weekday()]} {day:%d.%m.}{year}"


def _step_line(step: Step, plan: Plan, today: date) -> str:
    if not step.due_fixed:
        source = _GUESS
    else:
        source = "laut Text" if plan.origin == "text" else "fest"
    return f"{step.id} „{step.text}“, {source} bis {_day(step.due_on, today)}"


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

    None unless `number` is a plan this person may see and can still answer. The caller cannot tell why: a private
    proposal of the other parent is like a number that never existed.
    """
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or not memory.is_open(found, now):
        return None
    plan = found.content
    today = datetime.fromtimestamp(now, TZ).date()
    readers = "nur für dich" if found.private else "für euch beide"
    lines = [f"Vorschlag {number}, {readers}: {_title(conn, member_id, plan, today)}"]
    lines += [_step_line(step, plan, today) for step in plan.steps]
    if not plan.target_fixed or not all(step.due_fixed for step in plan.steps):
        lines.append(f"(„{_GUESS}“ heißt: von mir vorgeschlagen.)")
    answers = f"Einplanen: ja {number}. Nicht einplanen: nein {number}."
    if plan.questions:  # at most 15: a to o. A day of the text that is in no step is one of them
        lines.append("Du musst nichts beantworten. Es hilft mir aber:")
        lines += [f"{chr(ord('a') + i)}) „{question}“" for i, question in enumerate(plan.questions)]
        answers += f" Fragen beantworten: antwort {number}: und dein Text."
    return "\n".join([*lines, answers])
