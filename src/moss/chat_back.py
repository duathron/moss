"""`zurück` for what a parent has changed (part W8-0). `keep.take_back` does it, here are the words.

An answer to a plan that is only noted belongs to `chat_plans`: whichever is younger is taken back.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Final

from moss import chat_facts, chat_plans, confirm, keep, memory, pilot, receipt, state, store, structure
from moss.cli_text import (
    BACK_HINT,
    CHANGE_TEXT,
    CROSSED_TEXT,
    NOT_BACK_TEXT,
    NOT_ENTERED_BACK_TEXT,
    NOTHING_BACK_TEXT,
    WAY_OUT_TEXT,
    quote,
)
from moss.scheduler import TZ
from moss.structure import below, numbered

if TYPE_CHECKING:
    from moss.late import Knew

# For ten minutes after a change, as long as nothing is asked and moss has written nothing else since.
_WRONG: Final = re.compile(
    r"(?:(?:ja|nein|nee?|n(?:ö|oe))[, ]+)*(?:(?:das (?:ist|war) )?falsch|(?:das )?stimmt (?:so |doch |gar )*nicht)"
    r"|doch nicht"
)


def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None) -> str | None:
    """None: this is not about taking back."""
    changed = keep.changed_at(conn, member_id, now)
    if chat_plans.command(text, ()) == chat_plans.Command("zurück"):
        noted = chat_plans.answered_at(conn, member_id)
        if changed is None:
            if noted is not None:
                return None
            last = receipt.last_text(conn, member_id, now, knew)
            if last is not None and last.kind == "back":
                return NOTHING_BACK_TEXT
            if chat_plans.has_plan(member_id) and (last is None or last.kind == "plan"):
                return None
            if last is not None and last.about == "enter":
                return NOT_ENTERED_BACK_TEXT
            way_out = None if last is None or last.kind != "info" else last.thing
            text = CHANGE_TEXT if last is not None and last.about == "setting" else WAY_OUT_TEXT
            return NOT_BACK_TEXT + ("" if way_out is None else text.format(how=way_out))
        if noted is not None and noted > changed:
            return None
    elif changed is None or _WRONG.fullmatch(state.normalize(text)) is None:
        return None
    elif now - changed > confirm.TTL_SECONDS or chat_facts.asked_at(conn, member_id, now):
        return None
    elif (last := receipt.last_text(conn, member_id, now, knew)) is None or last.kind != "changed":
        return None
    if knew is not None and not knew.text(changed):
        return CROSSED_TEXT.format(text=quote(text.strip()))
    today = datetime.fromtimestamp(now, TZ).date()
    chat_plans.end_talk(member_id)
    done = keep.take_back(conn, member_id, now)
    lines = [_said(conn, member_id, one, today) for one in done]
    if any(one.outcome == "back" for one in done):
        for n, one in enumerate(done):
            if one.outcome == "maybe":  # not a second "Zurückgenommen" in one answer
                other = name_of(conn, member_id, keep.other_parent(conn, member_id)).replace(
                    "dem anderen", "den anderen"
                )
                lines[n] = f"Die Erinnerung für {other} entfällt, falls sie noch nicht draußen war."
        lines.insert(0, "Zurückgenommen.")
        pilot.add(conn, now, "taken_back")
    return " ".join([*lines, *_still_off(conn, member_id, done)])


def _still_off(conn: sqlite3.Connection, member_id: int, done: tuple[keep.TakenBack, ...]) -> list[str]:
    """The steps that fell away with an appointment are back, but it is still called off: that was another message."""
    steps = [one.was.step_id for one in done if one.outcome == "back" and one.was.action == "drop"]
    plans = [found[1] for number in steps if (found := memory.find_step(conn, member_id, number or 0)) is not None]
    off = {(one.title, one.old_on) for one in keep.said_dates(conn, member_id) if one.new_on is None}
    named = dict.fromkeys(plan.title for plan in plans if (plan.title, plan.target_on) in off)
    return [
        f"{quote(title)} fällt weiter aus. Findet es doch statt, schreib: {title} fällt doch nicht aus"
        for title in named
    ]


def thing(number: int | None, text: str | None) -> str:
    """A step with its number, anything else without: only a step can be named by it."""
    return numbered(quote(text or ""), number)


_TICKED: Final = re.compile(r"Danke, (?P<name>„[^“]*“(?: \(\d+\))?) ist erledigt\.(?P<more> .+)?")


def receipts(lines: Sequence[str]) -> str:
    """The answer after something was done, one line for each thing. Several receipts become a list, the way back is the
    hint below it."""
    ticked = [(line, _TICKED.fullmatch(line)) for line in lines]
    if sum(found is not None for _, found in ticked) < 2:
        return below(*lines)
    names = [f"{found['name']}{'.' + found['more'] if found['more'] else ''}" for _, found in ticked if found]
    others = [line for line, found in ticked if found is None and line != BACK_HINT]
    hint = BACK_HINT if BACK_HINT in lines else ""
    return structure.message("Danke, das ist erledigt", [structure.Part("", names), *others], hint)


def _said(conn: sqlite3.Connection, member_id: int, one: keep.TakenBack, today: date) -> str:
    was, name = one.was, thing(one.was.step_id, one.text)
    if one.outcome == "maybe":
        return "Zurückgenommen, falls sie noch nicht draußen war."
    if one.outcome == "gone":
        return f"Die neue Erinnerung an {name} war schon draußen, ich lasse es so."
    if one.outcome == "changed":
        what = "Etwas davon" if one.text is None else name
        return f"{what} hat sich inzwischen geändert, ich lasse es so."
    reason = " Worauf, weiß ich nicht mehr." if one.lost_reason else ""
    if was.action == "move" and was.old_on is not None:
        waits = "" if was.old_until is None else f" und wartet bis {chat_plans.day_words(was.old_until, today)}"
        return ended(f"{name} ist wieder am {chat_plans.day_words(was.old_on, today)}{waits}") + reason
    if was.action == "assign":
        return ended(f"{name} {_whose(conn, member_id, was)}")
    if was.action == "wait":
        if was.old_until is None:
            return f"{name} wartet nicht mehr."
        return ended(f"{name} wartet wieder bis {chat_plans.day_words(was.old_until, today)}") + reason
    if was.action == "later":
        return f"{name} ist wieder offen, die neue Erinnerung entfällt."
    if was.action in ("stock", "said", "goes"):
        return f"Bei {name} gilt wieder, was vorher da war."
    waited = " Dass es auf etwas gewartet hat, weiß ich nicht mehr." if one.had_wait else ""
    return f"{name} ist wieder offen.{waited}"


def ended(sentence: str) -> str:
    """With one full stop: a day may bring its own ("auf Mo 01.02.")."""
    return sentence if sentence.endswith(".") else f"{sentence}."


def _whose(conn: sqlite3.Connection, member_id: int, was: memory.Undo) -> str:
    if was.old_owner == "both":
        return "ist wieder bei euch beiden"
    if was.old_owner != "member":
        return "ist wieder frei"
    return (
        "ist wieder bei dir"
        if was.old_member == member_id
        else f"ist wieder bei {name_of(conn, member_id, was.old_member)}"
    )


def name_of(conn: sqlite3.Connection, member_id: int, other: int | None) -> str:
    """The first name of the other parent, as this one may read it."""
    number = None if other is None else store.person_of(conn, other)
    found = None if number is None else memory.entry(conn, member_id, number)
    return "dem anderen Elternteil" if found is None else memory.label(found.content).split()[0]
