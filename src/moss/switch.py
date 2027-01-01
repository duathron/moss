"""Who answers a message first: the code, or Claude (part W13-2).

`is_for_code` is the one question. It changes nothing and asks nobody. Yes for three things only:

- what has to stay on this device, also mistyped as far as the code knows it: something private, what is on a parent's
  mind (`Kopf leeren`), who looks after a child, the protocol and what was missing. Health and presents are judged once
  more by `talk.answer`, before anything goes out;
- a message that is one exact command from end to end;
- an answer to what moss has asked and still has open.

Everything else is for Claude, also if it holds the words of a command. Each part of moss knows its own forms: here
stands only whom to ask, and `FORMS` has every part of `more._FRONT` (a test compares).
"""

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from types import ModuleType
from typing import TYPE_CHECKING, Final

from moss import (
    brain,
    chat_ask,
    chat_away,
    chat_care,
    chat_choice,
    chat_dates,
    chat_enter,
    chat_facts,
    chat_forms,
    chat_goes,
    chat_head,
    chat_kind,
    chat_load,
    chat_match,
    chat_moved,
    chat_next,
    chat_open,
    chat_plans,
    chat_rules,
    chat_state,
    chat_talk,
    chat_wait,
    confirm,
    keep,
    matching,
    memory,
    protocol,
    receipt,
    settling,
    state,
    sundays,
)
from moss.parse import snooze
from moss.scheduler import TZ
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew


@dataclass(frozen=True, repr=False)
class Heard:
    """A message, and what `chat` knows of it already. `is_kept`: it is private, or the answer to a question about such
    a message. `is_time`: it gives the time or the thing that moss has just asked for. `is_taken`: it asks for the help,
    or it says who takes what."""

    conn: sqlite3.Connection
    member_id: int
    text: str
    now: int
    was: settling.Before
    knew: Knew | None = None
    engine: brain.Engine | None = None
    is_kept: bool = False
    is_time: bool = False
    is_taken: bool = False
    one: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "one", one_form(self.text))


def is_for_code(heard: Heard) -> bool:
    return heard.is_taken or _stays_here(heard) or _is_answer(heard) or is_command(heard)


# ---- what stays here ---------------------------------------------------------------------------------------------


def leaves_in_no_form(heard: Heard) -> bool:
    """It has to stay on this device, so no other request may have it either. Not so a command or an answer: what of it
    may leave decides the part that takes it."""
    if stays_by_form(heard.conn, heard.member_id, heard.text, heard.now):
        return True
    return not is_command(heard) and (heard.is_kept or not (heard.is_taken or _is_answer(heard)))


def may_be_released(heard: Heard) -> bool:
    """Has no rule of the code anything against it? A yes of the parent is only about what the small model has said."""
    return not _stays_here(heard)


def _stays_here(heard: Heard) -> bool:
    conn, me, now = heard.conn, heard.member_id, heard.now
    if heard.is_kept or heard.was.stays_here or stays_by_form(conn, me, heard.text, now):
        return True
    if chat_facts.asked_at(conn, me, now):  # the names of the family are asked for
        return True
    return protocol.is_about(heard.text)


def stays_by_form(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """What is on a parent's mind, who looks after a child or goes with it, for what a step waits, what was missing: by
    its words alone. None of it stands in a later request either."""
    one = one_form(text)
    if _is_head(one) or chat_care.is_about_care(one, now) or sundays.missed(text) is not None:
        return True
    return _has_form(one, member_id, now, "wait") or chat_goes.is_said(conn, member_id, one, now)


def _is_head(one: str) -> bool:
    return chat_head.is_about_the_head(one) or settling.is_nearly_the_head(one)


def _has_form(one: str, member_id: int, now: int, kind: str) -> bool:
    form = chat_forms.read(one, member_id, now)
    return form is not None and form.kind == kind and (not form.is_nearly or kind == "next")


# What of a message each part takes as it stands. None of its sentences: whatever else the part understands is free
# speech, and that is for Claude.
FORMS: Final[dict[ModuleType, Callable[[Heard], bool]]] = {
    chat_head: lambda heard: _is_head(heard.one),
    chat_load: lambda heard: chat_load.is_order(heard.one),
    chat_away: lambda heard: chat_away.is_order(heard.one, heard.now),
    chat_care: lambda heard: chat_care.is_about_care(heard.one, heard.now),
    chat_rules: lambda heard: chat_rules._TOLD.fullmatch(heard.one) is not None,
    chat_open: lambda heard: chat_open._SWITCH.fullmatch(heard.one) is not None,
    chat_wait: lambda heard: _has_form(heard.one, heard.member_id, heard.now, "wait"),
    chat_moved: lambda heard: _has_form(heard.one, heard.member_id, heard.now, "take"),
    chat_next: lambda heard: _has_form(heard.one, heard.member_id, heard.now, "next"),
    chat_dates: lambda heard: False,
    # Claude has no operation for who goes with whom
    chat_goes: lambda heard: chat_goes.is_said(heard.conn, heard.member_id, heard.one, heard.now),
    chat_match: lambda heard: False,
}


# ---- an exact command --------------------------------------------------------------------------------------------


def is_command(heard: Heard) -> bool:
    conn, me, now, text = heard.conn, heard.member_id, heard.now, heard.one
    names = [parent.name for parent in chat_plans._parents(conn, me) if parent.name is not None]
    return (
        isinstance(chat_plans.command(text, names), chat_plans.Command)
        or state.command(text) in ("pause", "weiter")
        or confirm._NUMBERED.fullmatch(text.strip()) is not None
        or any(is_form(heard) for is_form in FORMS.values())
        or settling.is_setting(conn, me, heard.text)
        or sundays.is_setting(heard.text)
        or chat_kind.is_greeting(text)
        or _is_plain_reminder(heard)
        # "vergiss es, hat sich erledigt" names nothing: it is about the talk
        or (chat_facts.is_command(text) and not chat_talk.is_forget_that(text))
        or chat_state.claim(conn, me, text, now, heard.engine) is not None
        or chat_ask.at_once(conn, me, text, now) is not None
        or _is_question(heard)
    )


def _is_question(heard: Heard) -> bool:
    """A question of a fixed form, and the code has an answer. Claude does not see all that a parent may: who asks for a
    Saturday gets it from the code. If that finds nothing by this name, Claude may know what is meant."""
    said = chat_ask.claim(heard.conn, heard.member_id, heard.one, heard.now, heard.engine, None)
    return said is not None and not chat_ask.has_not_found(said)


def _is_plain_reminder(heard: Heard) -> bool:
    """One reminder, and the code reads all of it: "Erinnere mich morgen um 15 Uhr an das Paket"."""
    if len([part for part in matching._CLAUSE.split(heard.one) if re.search(r"\w", part)]) != 1:
        return False
    return isinstance(brain.by_code(heard.text, datetime.fromtimestamp(heard.now, TZ)), brain.Offer)


# ---- an answer to what is open -----------------------------------------------------------------------------------


def _is_answer(heard: Heard) -> bool:
    conn, me, now, text = heard.conn, heard.member_id, heard.now, heard.one
    if heard.is_time or chat_enter.is_answer(conn, me, text, now, heard.knew):
        return True
    if (waiting := confirm.choice(conn, me, now)) is not None and (
        chat_choice.places(text, *waiting) is not None or chat_match.picks(conn, me, text, now, *waiting)
    ):
        return True
    if settling.is_answer(conn, me, heard.text, heard.was) or sundays.is_answer(heard.text, heard.was):
        return True
    if chat_plans.is_answer(conn, me, text, now) or chat_plans.says_who(conn, me, text, now):
        return True
    if _is_about_a_visit(heard) or _is_about_an_order(heard):
        return True
    is_rung = bool(receipt.waiting(conn, me, now))
    if confirm.read_answer(heard.text) is not None:
        return is_asked(heard) or (is_rung and not has_claude_asked(heard))
    if state.command(text) == "done":
        last = receipt.last_text(conn, me, now, heard.knew)
        return is_rung or is_asked(heard) or (last is not None and last.kind == "rhythm")
    if chat_kind.is_polite(text):  # with a proposal of Claude it is for Claude: the code would let that go
        return is_asked(heard) and confirm.asks_about_a_talk(conn, me) is None
    return is_rung and _is_receipt(heard)


def has_claude_asked(heard: Heard) -> bool:
    """Is a question of Claude in free words the last thing that moss has said?"""
    last = receipt.last_text(heard.conn, heard.member_id, heard.now, heard.knew)
    return last is not None and last.about == "talk"


def is_asked(heard: Heard) -> bool:
    """Does anything wait for a yes or a no? Not what `confirm.held` knows."""
    conn, me, now = heard.conn, heard.member_id, heard.now
    talk = chat_plans._state(me)
    return bool(
        confirm.waiting(conn, me)  # also if its ten minutes are over: then that is the answer
        or any((talk.belongs, talk.notes, talk.visits, talk.was))
        or chat_plans.in_talk(me, now)
        or chat_plans.asked_where(me, now)
        or heard.was.topic
        or heard.was.evening
        or protocol.has_asked(conn, me, now, heard.knew)
    )


def _is_receipt(heard: Heard) -> bool:
    """ "hab ich", "mach ich", "morgen": only if the reminder that waits is the last thing moss has said."""
    conn, me, now = heard.conn, heard.member_id, heard.now
    if snooze(heard.one, datetime.fromtimestamp(now, TZ)) is not None:
        return True
    last = receipt.last_text(conn, me, now, heard.knew)
    if last is None or not last.is_alarm or not memory.lists_intact(conn):
        return False
    desk = chat_match._Desk(conn, me, now)
    return chat_match._short(desk, heard.one) is not None or chat_match._is_bare_have(heard.one)


def _is_about_a_visit(heard: Heard) -> bool:
    """It may be about a doctor, so it stays here."""
    asked = chat_plans.visits_asked(heard.member_id)
    return asked is not None and chat_plans.visit_answer(heard.text, heard.now) is not None


def _is_about_an_order(heard: Heard) -> bool:
    """ "zurück", "nein" or "vergiss das" while an order waits for the names of the family."""
    return keep.waiting_order(heard.conn, heard.member_id) is not None and chat_talk.lets_go(heard.text)
