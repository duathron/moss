"""The answer to a choice of up to five things (part W8-0): which numbers a message names, and what became of them.

`confirm.ask_choice` stores the choice, `confirm.choose` carries it out. Words that name one of the things are read
before, by `chat_match.answer`.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime
from typing import Final

from moss import chat_plans, confirm, keep
from moss.chat_back import ended, name_of, thing
from moss.cli_text import (
    BACK_HINT,
    ENTRY_EXPIRED_PREFIX,
    ENTRY_FAILED_TEXT,
    UNDONE_TEXTS,
    UNSURE_FORGET_TEXT,
)
from moss.memory import Option
from moss.scheduler import TZ
from moss.visible import one_form

WHICH_TEXT: Final = "Welche Nummer meinst du? Schreib zum Beispiel 1, alle oder keins."
_WORD: Final = re.compile(r"[\w]+|[^\w\s.,!]")
_BESIDE: Final = frozenset("der die das den nummer nr und nur bitte ist sind ja".split())
_DONE: Final = frozenset({"erledigt", "fertig", "gemacht"})
_NONE: Final = frozenset({"keins", "keine", "keinen", "keiner", "keines", "nichts", "nein"})
_ALL: Final = frozenset({"alle", "alles"})


def places(text: str, options: Sequence[Option], size: int) -> tuple[int, ...] | None:
    """The numbers a message picks, () for none of them. None: it is no answer in numbers."""
    words = _WORD.findall(one_form(text).casefold())
    said = [word for word in words if word not in _BESIDE]
    if any(word in _DONE for word in said):
        if any(one.action not in ("done", "did") for one in options):
            return None  # "2 erledigt" is no yes to striking the second
        said = [word for word in said if word not in _DONE]
    if said and {*said} <= _NONE:
        return ()
    if said and (len(said) == 1 and said[0] in _ALL or (said == ["beide"] and size == 2)):
        return tuple(range(1, size + 1))
    if not said or not all(word.isascii() and word.isdigit() and len(word) < 3 for word in said):
        return None
    numbers = tuple(sorted({int(word) for word in said}))
    return numbers if 1 <= numbers[0] and numbers[-1] <= size else None


def answer(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """None: no choice waits, or this is no answer to it."""
    question = confirm.asked_choice(conn, member_id)
    if question is None:
        return None
    picked, said = places(text, question.options, question.size), confirm.read_answer(text)
    if picked is None and said is not None:
        if said.yes and question.size > 1:
            return WHICH_TEXT if confirm.choice(conn, member_id, now) is not None else None
        if said.yes and not said.is_plain and question.options[0].action == "forget":
            return UNSURE_FORGET_TEXT
        picked = (1,) if said.yes else ()
    if picked is None:
        return None
    return chosen_text(conn, member_id, confirm.choose(conn, member_id, picked, now), now)


def chosen_text(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str:
    """The reply to what `confirm.choose` has done."""
    if answered.outcome == "kept":
        return UNDONE_TEXTS["choice"]
    if answered.outcome == "entry_expired":
        return ENTRY_EXPIRED_PREFIX + UNDONE_TEXTS["choice"]
    if answered.outcome != "carried_out" or not answered.chosen:
        return ENTRY_FAILED_TEXT
    today = datetime.fromtimestamp(now, TZ).date()
    lines = [_said(conn, member_id, one, today) for one in answered.chosen]
    if any(one.outcome == "done" and one.option.action != "forget" for one in answered.chosen):
        lines.append(BACK_HINT)
    return "\n".join(lines)


def _said(conn: sqlite3.Connection, member_id: int, one: keep.Chosen, today: date) -> str:
    option, name = one.option, thing(one.option.step_id, one.text)
    if one.outcome == "changed":
        what = "Etwas davon" if one.text is None else name
        return f"{what} hat sich inzwischen geändert, ich lasse es so."
    if one.outcome == "already":
        return f"{name} steht schon so da." if option.action in ("take", "give") else f"{name} ist schon erledigt."
    day = "" if option.due_on is None else chat_plans.day_words(option.due_on, today)
    if option.action == "move" and one.due_at is not None:
        at = datetime.fromtimestamp(one.due_at, TZ)
        return f"{name}: Ich erinnere dich am {chat_plans.day_words(at.date(), today)} um {at:%H:%M} Uhr."
    other = name_of(conn, member_id, keep.other_parent(conn, member_id)) if option.action == "give" else ""
    if option.action == "give" and option.reminder_id is not None:
        return f"{name} geht an {other}, dich erinnere ich nicht mehr."
    stock = {1: "ist bestellt", 2: "ist wieder da", 3: "ist aufgebraucht"}.get(option.state or 0, "")
    return ended(
        {
            "done": f"Erledigt: {name}",
            "drop": f"Gestrichen: {name}",
            "move": f"{name} liegt jetzt auf {day}",
            "wait": f"{name} wartet. Am {day} frage ich nach",
            "take": f"{name} steht jetzt bei dir",
            "give": f"{name} geht an {other}",
            "forget": f"Vergessen: {name}",
            "stock": f"{name} {stock}",
            "did": f"Erledigt: {name}, {day}",
        }[option.action]
    )
