"""The answer to a choice of up to five things (part W8-0): which numbers a message names, and what became of them.

`confirm.ask_choice` stores the choice, `confirm.choose` carries it out. Words that name one of the things are read
before, by `chat_match.answer`.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime
from typing import Final, Literal

from moss import chat_plans, confirm, keep, matching, receipt
from moss.chat_back import ended, name_of, receipts, thing
from moss.cli_text import (
    ASKED_ABOVE_HINT,
    ASKED_ABOVE_TEXT,
    BACK_HINT,
    ENTRY_EXPIRED_PREFIX,
    ENTRY_FAILED_TEXT,
    UNDONE_TEXTS,
    UNSURE_FORGET_TEXT,
    quote,
)
from moss.memory import Option
from moss.scheduler import TZ
from moss.visible import one_form

WHICH_TEXT: Final = "Welche Nummer meinst du? Zum Beispiel 1, alle oder keins."
RANGE_TEXT: Final = "Zur Auswahl stehen {numbers}. Welche meinst du? Oder schreib keins."
ONLY_ONE_TEXT: Final = "Es geht nur um diese eine Sache. Ja oder nein?"
_WORD: Final = re.compile(r"[\w]+|[^\w\s.,!\ufe0f\u20e3]")  # without what makes an emoji of the "1"
_BESIDE: Final = frozenset("der die das den dem nummer nr und nur bitte ist sind ja".split())
_DONE: Final = frozenset({"erledigt", "fertig", "gemacht"})
_NONE: Final = frozenset({"keins", "keine", "keinen", "keiner", "keines", "nichts", "nein"})
_ALL: Final = frozenset({"alle", "alles"})
_NUMBERS: Final = {
    word: str(n)
    for n, (number, first) in enumerate(
        zip("eins zwei drei vier fünf".split(), "erst zweit dritt viert fünft".split(), strict=True), 1
    )
    for word in (number, *(first + end for end in ("e", "en", "er", "es")))
}
_SPAN: Final = re.compile(r"(\d{1,2}) (?:[-–]|bis) (\d{1,2})")


def places(text: str, options: Sequence[Option], size: int) -> tuple[int, ...] | None:
    """The numbers a message picks, () for none of them. None: it is no answer in numbers, or not a clear one."""
    words = _words(text)
    said = [word for word in words if word not in _BESIDE and word not in _DONE]
    if len(said) == len([word for word in words if word not in _BESIDE]):
        if said and {*said} <= _NONE:
            return ()
    elif not _can_be_done(options):
        return None  # "2 erledigt" is no yes to striking the second
    if size == 1 and options[0].action == "forget" and "ja" not in words:
        return None  # it cannot be taken back
    if said in (["alle"], ["alles"], ["alle", str(size)]) or (size == 2 and said in (["beide"], ["alle", "beide"])):
        return tuple(range(1, size + 1))
    numbers = _numbers(said)
    return numbers if numbers and 1 <= numbers[0] and numbers[-1] <= size else None


def one_of(text: str, size: int) -> tuple[int, ...] | Literal["which"] | None:
    """The answer to a choice of which only one can be picked: its number, () for none, "which" for a yes, several or
    a number that is not there. None: it is no answer to it."""
    if any(word in _DONE for word in _words(text)):
        return None
    picked, said = places(text, (), size), confirm.read_answer(text)
    if picked is not None:
        return picked if len(picked) <= 1 else "which"
    if said is not None:
        return "which" if said.yes else ()
    return "which" if _ask_again(text, (), size) is not None else None


def _words(text: str) -> list[str]:
    return [_NUMBERS.get(word, word) for word in _WORD.findall(one_form(text).casefold())]


def _numbers(said: Sequence[str]) -> tuple[int, ...]:
    """In order, "1-3" as all three. Empty if there is anything else."""
    spans = [range(int(a), int(b) + 1) for a, b in _SPAN.findall(" ".join(said))]
    rest = _SPAN.sub("", " ".join(said)).split()
    if not all(word.isascii() and word.isdigit() and len(word) < 3 for word in rest):
        return ()
    return tuple(sorted({*map(int, rest), *(n for span in spans for n in span)}))


def _can_be_done(options: Sequence[Option]) -> bool:
    return all(one.action in ("done", "did") for one in options)


def _ask_again(text: str, options: Sequence[Option], size: int) -> str | None:
    """It names a number, but not clearly one of these things. A whole command as "erledigt 37" is none."""
    words = _words(text)
    said = [word for word in words if word not in _BESIDE and word not in _DONE]
    has_done = any(word in _DONE for word in words)
    is_all = bool(said) and {*said} <= {*_ALL, "beide"}
    numbers = _numbers(said)
    if not numbers and not is_all:
        return None
    is_in = is_all or any(1 <= n <= size for n in numbers)
    if size == 1 and options[0].action == "forget" and is_in:
        return UNSURE_FORGET_TEXT
    if has_done:
        return WHICH_TEXT if is_in and not _can_be_done(options) else None
    if size == 1:
        return ONLY_ONE_TEXT
    return RANGE_TEXT.format(numbers=" und ".join(filter(None, (", ".join(map(str, range(1, size))), str(size)))))


def asked_above_text(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """To "erledigt" while a question waits for yes or no. If one reminder waits too: how to say that it is meant."""
    waiting = receipt.waiting(conn, member_id, now)
    text = waiting[0][1] if len(waiting) == 1 else ""
    # moss proposes only a sentence that it reads as this very thing
    hits = matching.look(matching.read(f"{text} erledigt"), [matching.Candidate(text)]) if 0 < len(text) <= 60 else ()
    if not any(hit.is_clean for hit in hits):
        return ASKED_ABOVE_TEXT
    return ASKED_ABOVE_TEXT + ASKED_ABOVE_HINT.format(text=quote(text), word=text)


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
            return UNSURE_FORGET_TEXT if confirm.choice(conn, member_id, now) is not None else None
        picked = (1,) if said.yes else ()
    if picked is None:
        is_open = confirm.choice(conn, member_id, now) is not None
        return _ask_again(text, question.options, question.size) if is_open else None
    return chosen_text(conn, member_id, confirm.choose(conn, member_id, picked, now), now)


def chosen_text(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str:
    """The reply to what `confirm.choose` has done."""
    return receipts(chosen_lines(conn, member_id, answered, now))


def chosen_lines(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> list[str]:
    if answered.outcome == "kept":
        return [UNDONE_TEXTS["choice"]]
    if answered.outcome == "entry_expired":
        return [ENTRY_EXPIRED_PREFIX + UNDONE_TEXTS["choice"]]
    if answered.outcome != "carried_out" or not answered.chosen:
        return [ENTRY_FAILED_TEXT]
    today = datetime.fromtimestamp(now, TZ).date()
    lines = [_said(conn, member_id, one, today) for one in answered.chosen]
    if any(one.outcome == "done" and one.option.action != "forget" for one in answered.chosen):
        lines.append(BACK_HINT)
    return lines


def _said(conn: sqlite3.Connection, member_id: int, one: keep.Chosen, today: date) -> str:
    option, name = one.option, thing(one.option.step_id, one.text)
    if one.outcome == "changed":
        what = "Etwas davon" if one.text is None else name
        return f"{what} hat sich inzwischen geändert, ich lasse es so."
    if one.outcome == "already":
        if one.is_dropped:
            return f"{name} ist schon gestrichen."
        return f"{name} steht schon so da." if option.action in ("take", "give") else f"{name} ist schon erledigt."
    day = "" if option.due_on is None else chat_plans.day_words(option.due_on, today)
    if option.action == "move" and one.due_at is not None:
        at = datetime.fromtimestamp(one.due_at, TZ)
        return f"{name}: Ich erinnere dich am {chat_plans.day_words(at.date(), today)} um {at:%H:%M} Uhr."
    other = name_of(conn, member_id, keep.other_parent(conn, member_id)) if option.action == "give" else ""
    if option.action == "give" and option.reminder_id is not None:
        if option.due_on is None or one.due_at is None:
            return f"{name} übernimmt {other}, dich erinnere ich nicht mehr."
        at = datetime.fromtimestamp(one.due_at, TZ)
        return f"{name} geht an {other}, {day} um {at:%H:%M} Uhr. Dich erinnere ich nicht mehr."
    stock = {1: "ist bestellt", 2: "ist wieder da", 3: "ist aufgebraucht"}.get(option.state or 0, "")
    return ended(
        {
            "done": f"Danke, {name} ist erledigt",
            "drop": f"Gestrichen: {name}",
            "move": f"{name} liegt jetzt auf {day}",
            "wait": f"{name} wartet, am {day} frage ich nach",
            "take": f"{name} machst jetzt du",
            "give": f"{name} übernimmt {other}",
            "forget": f"Vergessen: {name}",
            "stock": f"{name} {stock}",
            "did": f"Danke, {name} ist erledigt, {day}",
        }[option.action]
    )
