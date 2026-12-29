"""The talk about a proposal: what a parent writes while the questions of a plan are open, however they type it.

`all_yes`: "alle ja", with or without answers behind it. `answers`: a message with letters, numbers of steps or several
lines that belongs to the plan shown last. A short sentence without a mark stays with `chat_plans._free_answer`.
`not_understood`: what moss says instead of "Brief" while a proposal with questions is open.

Nothing here becomes active: `all_yes` only turns the message into the `ja 9` that `confirm.answer` reads, and that one
counts only for a proposal this parent has been shown in full. What is about a present or about health is judged where
every answer is, in `chat_plans._take_answers`.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from moss import brain, chat_facts, chat_family, chat_plans, confirm, memory, state, thinking
from moss.chat_plans import _cmd, _No, quote
from moss.memory import Fact, Plan

MANY_AT_ONCE: Final = 2  # so many answers in one message are thought through at once, without `fertig`
MOST_NAMED: Final = 3
_LINE_END: Final = re.compile(r"(?<=[.!?])\s+")
_IS_OURS: Final = re.compile(
    r"\b(?:ist|sind|heisst|heissen)\b.*\b(?:mein|unser)|\b(?:mein|unser)\w* .*\b(?:ist|sind|heiss)"
)
_FROM_OUTSIDE: Final = re.compile(
    r"(?:liebe[rs]? (?:eltern|familie|kinder|mama|gaeste|mitglied)|sehr geehrte|hallo zusammen)"
)
_OTHER_ORDER: Final = re.compile(r"\A(?:bitte )?(?:erinner|plane?\b|denk|merk)")


@dataclass(frozen=True, repr=False)
class AllYes:
    """`reply`: moss answers with it and nothing is accepted. Else `instead` is read as the message, and `beside`
    stands above the reply to it. `family`: what moss has asked about below the plan, meant by the same yes."""

    reply: str | None = None
    instead: str = ""
    beside: str = ""
    family: tuple[int, ...] = ()


def _open_proposals(conn: sqlite3.Connection, member_id: int, now: int) -> dict[int, Plan]:
    """The proposals that this parent has been shown in full and that a yes could still accept."""
    seen = memory.marks(conn, member_id, "shown")
    return {
        entry.id: entry.content
        for entry in memory.entries(conn, member_id, "plan", "proposed")
        if entry.id in seen and isinstance(entry.content, Plan) and confirm.can_answer(entry, entry.content, now)
    }


def _asking(conn: sqlite3.Connection, member_id: int, now: int) -> dict[int, Plan]:
    """Those of them whose questions can be answered: what is about health never goes to Claude."""
    found = {n: memory.entry(conn, member_id, n) for n in _open_proposals(conn, member_id, now)}
    return {
        number: entry.content
        for number, entry in found.items()
        if entry is not None and not entry.health and isinstance(entry.content, Plan) and entry.content.questions
    }


def _after_a_restart(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """What was shown last is only in memory. If only one proposal asks something, its letters still find it."""
    talk = chat_plans._state(member_id)
    if not talk.is_new:
        return
    talk.is_new = False
    today = chat_plans._today(now)
    days = {today.isoformat(), (today - timedelta(days=1)).isoformat()}
    seen = memory.marks(conn, member_id, "shown")
    asking = {number: plan for number, plan in _asking(conn, member_id, now).items() if seen[number] in days}
    if talk.shown is None and len(asking) == 1:
        [(number, plan)] = asking.items()
        talk.shown = chat_plans._Shown(number, chat_plans.lettered(plan), None, 0)


def _some(texts: Sequence[str]) -> str:
    """The first of them; all stand in the plan or beside it."""
    said = chat_plans._quoted(map(chat_plans._short, texts[:MOST_NAMED]))
    left = len(texts) - MOST_NAMED
    return said if left <= 0 else f"{said} und {left} {'weitere Antwort' if left == 1 else 'weitere Antworten'}"


def _choose(plans: dict[int, Plan], how: Callable[[int], str]) -> str:
    lines = [f"{quote(plan.title)}: {how(number)}" for number, plan in plans.items()]
    return "\n".join(["Mehrere Vorschläge sind offen. Welchen meinst du?", *lines])


# ---- "alle ja" ----


def all_yes(
    conn: sqlite3.Connection, member_id: int, typed: str, now: int, knows: Callable[[int], bool] = lambda number: True
) -> AllYes | None:
    """None: the message is no yes to a whole proposal, or no proposal is open. `knows`: was this proposal out before
    the message was written? Nobody says yes to one that they could not have read."""
    text = chat_plans._one_form(typed)
    found = chat_plans._ALL_YES.match(text)
    if found is None:
        return None
    talk = chat_plans._state(member_id)
    if confirm.waits_for_more_than(conn, member_id, talk.told):
        return None  # something else waits for a yes, and that one was asked last
    _after_a_restart(conn, member_id, now)
    plans = {number: plan for number, plan in _open_proposals(conn, member_id, now).items() if knows(number)}
    if not plans:
        return None
    shown = None if talk.shown is None or talk.shown is talk.unread else talk.shown
    last = None if shown is None else chat_plans._current(shown.number)
    questions = shown.questions if shown is not None and last in plans else {}
    rest = text[found.end() :].strip()
    steps = {step.id for step in plans[last].steps if step.id is not None} if last in plans else set()
    parts = (chat_plans.split_answer(rest, tuple(questions), steps) or ()) if rest else ()
    has_letter = any(part.letter is not None for part in parts)
    if last not in plans or (len(plans) > 1 and not has_letter):
        if len(plans) > 1:
            return AllYes(_choose(plans, lambda number: _cmd("ja", number)))
        [last] = plans
    free = " ".join(part.text for part in parts if part.letter is None)
    if chat_plans._OBJECTS.search(thinking._fold(free)):
        way = _cmd("streiche", text=chat_plans.GAP)
        return AllYes(
            f"Noch nicht eingeplant. Was nicht hinein soll, nimmst du heraus mit: {way} und der Nummer des Schritts. "
            f"Alles einplanen: {_cmd('ja', last)}"
        )
    beside = []
    if parts and not {*chat_plans._words(rest)} <= chat_plans._NOTHING | chat_plans._POLITE:
        try:
            taken = chat_plans._take_answers(conn, member_id, last, rest, questions or None, now, frozenset())
        except _No as no:
            return AllYes(f"{no.reply}\nNoch nicht eingeplant. Einplanen: {_cmd('ja', last)}")
        if isinstance(taken, str):
            return AllYes(f"{taken}\nNoch nicht eingeplant. Einplanen: {_cmd('ja', last)}")
        said = f"Notiert: {_some(taken.kept)}." if taken.kept else ""
        if taken.kept and chat_plans._will_be_for_both(conn, taken.entry):
            said = f"{said} {chat_plans.BOTH_WILL_READ}"
        beside = [taken.left_out, said]
    asked = memory.marks(conn, member_id, "shown")
    family, talk.told = tuple(number for number in talk.told if number in asked and knows(number)), ()
    return AllYes(None, _cmd("ja", last), "\n".join(filter(None, beside)), family)


# ---- answers ----


def _family_in(text: str, today: date) -> tuple[list[chat_facts.Found], str]:
    """The sentences in a longer message that say who somebody of the family is, and the message without them."""
    found, lines = list[chat_facts.Found](), []
    for line in text.splitlines():
        left = []
        for sentence in _LINE_END.split(line.strip()):
            read = chat_facts.sentence(sentence, today) if _IS_OURS.search(thinking._fold(sentence)) else None
            is_person = isinstance(read, chat_facts.Found) and all(
                isinstance(one, Fact) and one.kind == "person" for one in read.contents
            )
            if isinstance(read, chat_facts.Found) and is_person and read.own is None:
                found.append(read)
            else:
                left.append(sentence)
        lines.append(" ".join(left))
    return found, "\n".join(lines)


def tell_family(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str:
    """Proposes who is named in a longer message, before anything of it is thought about: from now on the filter hides
    the name. The message without these sentences, or as it was if it says nothing else."""
    talk = chat_plans._state(member_id)
    found, rest = _family_in(typed, chat_plans._today(now))
    if not found or not rest.strip():
        return typed
    talk.told = tuple(n for one in found for n in chat_family.enter_beside(conn, member_id, one, typed, now))
    return rest


def ask_family(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """The question about the first of them that is still open, below everything else."""
    for number in chat_plans._state(member_id).told:
        if (asked := chat_family.ask_beside(conn, member_id, number, now)) is not None:
            return f"Außerdem: {asked}"
    return None


def after_family(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """Below the reply to that question: the next one, or the proposal that still waits. None: it was not that one."""
    talk = chat_plans._state(member_id)
    if answered.entry_id is None or answered.entry_id not in talk.told:
        return None
    if answered.outcome != "entry_expired":
        talk.told = tuple(number for number in talk.told if number != answered.entry_id)
    if (asked := ask_family(conn, member_id, now)) is not None:
        return asked
    last = None if talk.shown is None else chat_plans._current(talk.shown.number)
    plan = None if last is None else _open_proposals(conn, member_id, now).get(last)
    return None if plan is None else f"{quote(plan.title)} ist noch offen. Einplanen: {_cmd('ja', last)}"


def _is_for_others(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    folded = thinking._fold(text).strip()
    names = [parent.name for parent in chat_plans._parents(conn, member_id) if parent.name is not None]
    return (
        chat_plans.command(text, names) is not None
        or state.command(text) is not None
        or chat_facts.is_command(text)
        or _FROM_OUTSIDE.match(folded) is not None
        or _OTHER_ORDER.match(folded) is not None
    )


def answers(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a message that answers the questions of the proposal shown last. None: it is something else."""
    text = chat_plans._one_form(typed)
    _after_a_restart(conn, member_id, now)
    talk, state_ = chat_plans.talk_with(member_id), chat_plans._state(member_id)
    plans = _asking(conn, member_id, now)
    if talk is None or state_.shown is None:
        is_marked = chat_plans._LINE_LETTER.match(text) is not None and chat_plans._MARK.match(text) is None
        if not is_marked or len(plans) < 2 or state_.unread is not None or _is_for_others(conn, member_id, text):
            return None
        return _ask_which(member_id, plans, now)
    number = chat_plans._current(state_.shown.number)
    entry = memory.entry(conn, member_id, number)
    if entry is None or not isinstance(entry.content, Plan) or not talk.letters:
        return None
    steps = {step.id for step in entry.content.steps if step.id is not None}
    parts = chat_plans.split_answer(text, talk.letters, steps) or ()
    is_marked = any(part.letter is not None or part.step is not None for part in parts)
    is_short = len(text) <= chat_plans.MAX_ANSWER and len(text.splitlines()) == 1
    if not parts or (is_short and not is_marked):
        return None
    without_family = _family_in(text, chat_plans._today(now))[1].strip()
    if not any(part.step is not None for part in parts) and _is_for_others(conn, member_id, without_family or text):
        return None  # "5 ja" with the number of a step is no command, though it looks like one
    if not is_marked:
        is_ours = chat_plans.speaks_about(conn, member_id, number, text, now)
        if not chat_plans._takes_answers(talk, now) or not is_ours:
            return None
    others = {n: plan for n, plan in plans.items() if n != number}
    if chat_plans.speaks_about(conn, member_id, number, text, now) is not True and any(
        chat_plans.speaks_about(conn, member_id, n, text, now) for n in others
    ):
        return _ask_which(member_id, plans, now)
    try:
        return chat_plans._said(member_id, now, _taken(conn, member_id, number, text, now, engine, send_now))
    except _No as no:
        return chat_plans._said(member_id, now, no.reply)


def _ask_which(member_id: int, plans: dict[int, Plan], now: int) -> str:
    asked = _choose(plans, lambda number: _cmd("antwort", number, text=chat_plans.GAP))
    return chat_plans._said(member_id, now, f"{asked}\nNotiert habe ich noch nichts.")


def _taken(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    shown = chat_plans._state(member_id).shown
    asked = None if shown is None else shown.questions
    if (held := chat_facts.hold(conn, member_id, text, now)) is not None:
        return held
    text = tell_family(conn, member_id, text, now)
    taken = chat_plans._take_answers(conn, member_id, number, text, asked, now, frozenset())
    if isinstance(taken, str):
        return taken
    said = chat_plans._noted_text(conn, taken)
    waiting = chat_plans._answers(conn, member_id).get(taken.entry.id, [])
    is_open = taken.entry.status == "proposed"
    if is_open and engine is not None and engine.released and taken.kept and len(waiting) >= MANY_AT_ONCE:
        try:
            shown_now = chat_plans._think_again(conn, member_id, taken.entry.id, waiting, now, engine, send_now)
        except _No as no:
            lines = [said, no.reply]
        else:
            lines = [taken.left_out, f"Verstanden für {quote(taken.plan.title)}: {_some(taken.kept)}.", shown_now]
    elif is_open and len(taken.kept) >= MANY_AT_ONCE:
        lines = [said, chat_plans._show_proposal(conn, member_id, taken.entry.id, now)]
    else:
        lines = [said]
    return "\n".join(filter(None, (*lines, ask_family(conn, member_id, now))))


# ---- not understood ----


def not_understood(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """Which proposal moss still waits for, and the two ways to answer it. None: none with questions is open."""
    plans = _asking(conn, member_id, now)
    if not plans:
        return None
    lines: Sequence[str] = [
        f"Offen ist noch Vorschlag {number} {quote(plan.title)}. Einplanen: {_cmd('ja', number)}. "
        f"Fragen beantworten: {_cmd('antwort', number, text=chat_plans.GAP)}"
        for number, plan in [*plans.items()][-2:]
    ]
    return "\n".join(["Das habe ich nicht verstanden.", *lines])
