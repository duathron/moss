"""The talk about a proposal: what a parent writes while the questions of a plan are open, however they type it.

`everything`: "alles" and "frag mich alles" below a plan of which moss has only said a part. `all_yes`: "alle ja", with
or without answers behind it, and "passt" below such a part. `at_once`: an answer without a mark, thought through.
`answers`: a message with letters, numbers of steps or several lines that belongs to the plan shown last. A
short sentence without a mark stays with `chat_plans._free_answer`.
`not_understood`: what moss says instead of "Brief" while a proposal with questions is open. `ask_if_it_belongs`:
the question whether such a message belongs to the plan shown last, and `belongs` its answer. `go_on_waiting`: the order
that waited until moss knew the parents, and `not_any_more` takes it back.

One message is judged as a whole, and in doubt moss asks one question instead of doing something.

Nothing here becomes active: `all_yes` only turns the message into the `ja 9` that `confirm.answer` reads, and that one
counts only for a proposal this parent has been shown, in full or, if `portions` allows it, a part and how many steps
there are. What is about a present or about health is judged where
every answer is, in `chat_plans._take_answers`.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial
from typing import TYPE_CHECKING, Final

from moss import (
    brain,
    chat_facts,
    chat_family,
    chat_over,
    chat_plans,
    cli_text,
    confirm,
    keep,
    memory,
    portions,
    receipt,
    state,
    thinking,
)
from moss.briefing import Part
from moss.chat_plans import _cmd, _No, quote
from moss.memory import Fact, Plan
from moss.structure import below, numbered

if TYPE_CHECKING:
    from moss.late import Knew

MANY_AT_ONCE: Final = 2  # so many answers in one message are thought through at once, unless older ones still wait
MOST_NAMED: Final = 3
_LINE_END: Final = re.compile(r"(?<=[.!?])\s+")
_IS_OURS: Final = re.compile(
    r"\b(?:ist|sind|heisst|heissen)\b.*\b(?:mein|unser)|\b(?:mein|unser)\w* .*\b(?:ist|sind|heiss)"
)
_FROM_OUTSIDE: Final = re.compile(
    r"(?:liebe[rs]? (?:eltern|familie|kinder|mama|gaeste|mitglied)|sehr geehrte|hallo zusammen)"
)
_OTHER_ORDER: Final = re.compile(r"\A(?:(?:und|bitte|ausserdem) )*(?:erinner|plane?\b|denk|merk|weck)")
_NUMBERED: Final = re.compile(r"\s*\(?(\d{1,2})\s*[.:)]\s*(?=\S)")
_SAYS_YES: Final = re.compile(r"\bja (\d+)\b")


@dataclass(frozen=True, repr=False)
class AllYes:
    """`reply`: moss answers with it and nothing is accepted. Else `instead` is read as the message, and `beside`
    stands above the reply to it. `family`: what moss has asked about below the plan, meant by the same yes.
    `is_short`: it is about the plan moss has just spoken of, so its name need not be said again. `takes`: who does
    which step, said in the same message."""

    reply: str | None = None
    instead: str = ""
    beside: str = ""
    family: tuple[int, ...] = ()
    is_short: bool = False
    takes: tuple[tuple[int, str], ...] = ()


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


def _asks_something(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> Plan | None:
    """The plan of the talk, if it still asks this parent something: a proposal, or one that runs."""
    entry = memory.entry(conn, member_id, number)
    if entry is None or entry.health or not isinstance(entry.content, Plan):
        return None
    if entry.status == "active":
        is_open = bool(portions.open_now(conn, member_id, entry, chat_plans._today(now)))
        return entry.content if is_open else None
    return _asking(conn, member_id, now).get(number)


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
    if talk.shown is None and (found := portions.asked_since(conn, member_id, today - timedelta(days=1))) is not None:
        # nobody knows any more what moss has said since, so it asks whether an answer belongs to it
        since = now - chat_plans.TALK_SECONDS - 1
        talk.shown = chat_plans._Shown(found.entry.id, {found.letter: found.question}, since, 0)


def _some(texts: Sequence[str]) -> str:
    """The first of them; all stand in the plan or beside it."""
    said = chat_plans._quoted(map(chat_plans._short, texts[:MOST_NAMED]))
    left = len(texts) - MOST_NAMED
    return said if left <= 0 else f"{said} und {left} {'weitere Antwort' if left == 1 else 'weitere Antworten'}"


def _choose(plans: dict[int, Plan], how: Callable[[int], str]) -> str:
    lines = [f"{quote(plan.title)}: {how(number)}" for number, plan in plans.items()]
    return below("Mehrere Vorschläge sind offen. Welchen meinst du?", *lines)


# ---- "alle ja" ----


def _thinks_at_once(engine: brain.Engine | None) -> bool:
    return engine is not None and engine.released


_PARTS: Final = re.compile(r"[.!;,\n]")
_CLEAR_YES: Final = r"(?:(?:das|es|so) )?passt|einplanen|plane? (?:(?:es|das|alles|bitte) )*ein"
_ANY_YES: Final = re.compile(
    r"(?:(?:und|dann|also|gut|super|prima|danke|ja|ok|okay) )*"
    rf"(?P<yes>{_CLEAR_YES}|mache? (?:das|es)|ja|jo|jep|ok|okay)"
    r"(?: (?:so|alles|bitte|danke|fuer (?:mich|uns)))*"
)
_ASKS_OPENLY: Final = re.compile(  # "Wollt ihr", "am Wochenende", "wieder" and "etwas, was" ask for a yes or a no
    r"^(?:(?:und|an|ab|auf|aus|bei|bis|fuer|in|mit|nach|seit|um|von|zu) )?"
    r"w(?:er|en|em|ann|as|arum|elche\w*|ie|ieviele?|o|ohin|omit|ofuer|oher)\b| oder "
)
ASK_ALL_OF_IT: Final = "Meinst du den ganzen Plan? Dann schreib: passt"


def _yes_to_a_part(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None
) -> tuple[str, bool] | None:
    """The answers before or behind a "passt" below a plan of which moss has only said a part, and whether the yes is
    clear: a "ja" can also answer one of its questions. None: it is no such yes, or an unclear one long
    after. A clear one long after makes `all_yes` ask which plan is meant."""
    short = chat_plans._state(member_id).short
    if short is None or "?" in text or not chat_plans.is_short(member_id, short[0]):
        return None
    entry = memory.entry(conn, member_id, short[0])
    if (
        entry is None
        or not isinstance(entry.content, Plan)
        or not portions.may_be_short(conn, member_id, entry, entry.content)
    ):
        return None  # it has become private meanwhile
    pieces, yes = _PARTS.split(text), ""
    while pieces:
        words = " ".join(chat_plans._words(pieces[-1]))
        if words and (found := _ANY_YES.fullmatch(words)) is None:
            break
        yes = yes or (found["yes"] if words and found is not None else "")
        pieces.pop()
    rest = text[: len(".".join(pieces))].strip()  # every mark between two pieces is one character
    if not yes and len(pieces) > 1:  # "passt, 13 mache ich"
        first = _ANY_YES.fullmatch(" ".join(chat_plans._words(pieces[0])))
        yes, rest = first["yes"] if first is not None else "", text[len(pieces[0]) + 1 :].strip()
    is_clear = re.fullmatch(_CLEAR_YES, yes) is not None
    if not yes or not (is_clear or (not rest and _was_said_last(conn, member_id, short[0], now, knew))):
        return None
    asked = {q for (n, q), one in keep.plan_questions(conn, member_id).items() if n == short[0] and one.asked_on}
    asked |= chat_plans._state(member_id).mentioned  # it stood there too, although it comes once more
    return rest, is_clear or all(_ASKS_OPENLY.search(thinking._fold(question)) for question in asked)


_EVERYTHING: Final = re.compile(
    r"(?:(?:bitte|zeig\w*|mir|uns|mal) )*(?:alles|alle(?: schritte)?|den ganzen plan)"
    r"(?: (?:bitte|zeigen|sehen|anzeigen))*"
)
_EVERY_QUESTION: Final = re.compile(
    r"(?:(?:bitte|zeig\w*|mir) )*(?:frag\w* (?:(?:mich|uns|bitte|mal|doch|gleich|jetzt) )*alles|alle fragen)"
    r"(?: (?:bitte|zeigen|auf einmal|jetzt|gleich))*"
)


def everything(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """ "alles" shows the plan moss speaks of with all steps, "frag mich alles" all its questions. None: it is something
    else, or there is no such plan."""
    said = " ".join(chat_plans._words(typed))
    is_steps, is_questions = _EVERYTHING.fullmatch(said) is not None, _EVERY_QUESTION.fullmatch(said) is not None
    if not is_steps and not is_questions:
        return None
    _after_a_restart(conn, member_id, now)
    talk = chat_plans._state(member_id)
    if talk.shown is None and talk.short is None:
        return None
    number = chat_plans._current(talk.short[0] if talk.short is not None else talk.shown.number if talk.shown else 0)
    entry = memory.entry(conn, member_id, number)
    if entry is None or not isinstance(entry.content, Plan) or entry.status not in ("proposed", "active"):
        return None
    if is_questions:
        return chat_plans._said(member_id, now, chat_plans.all_questions(conn, member_id, entry, now))
    if entry.status == "proposed":
        return chat_plans._said(member_id, now, chat_plans._show_proposal(conn, member_id, number, now))
    try:
        return chat_plans._said(member_id, now, chat_plans._show(conn, member_id, number, now))
    except _No:
        return None


def all_yes(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    now: int,
    knows: Callable[[int], bool],
    engine: brain.Engine | None,
    knew: Knew | None = None,
) -> AllYes | None:
    """A yes counts only for the proposal that was the last thing moss has said to this parent. `knows`: was it out
    before the message was written? None: the message is no yes to a whole proposal, or no proposal is open."""
    text = chat_plans._one_form(typed)
    found = chat_plans._ALL_YES.match(text)
    part = None if found is not None else _yes_to_a_part(conn, member_id, text, now, knew)
    if found is None and part is None:
        return None
    talk = chat_plans._state(member_id)
    if confirm.waits_for_more_than(conn, member_id, talk.told):
        return None  # something else waits for a yes, and that one was asked last
    _after_a_restart(conn, member_id, now)
    plans = {number: plan for number, plan in _open_proposals(conn, member_id, now).items() if knows(number)}
    shown = None if talk.shown is None or talk.shown is talk.unread else talk.shown
    last = None if shown is None else chat_plans._current(shown.number)
    if shown is not None and last is not None and last != shown.number and last not in plans:
        changed = memory.entry(conn, member_id, last)
        if changed is not None and memory.is_open(changed, now):
            again = chat_plans._show_proposal(conn, member_id, last, now)
            return AllYes(below("Der Vorschlag hat sich inzwischen geändert, eingeplant ist noch nichts.", again))
    if not plans:
        return None
    questions = shown.questions if shown is not None and last in plans else {}
    rest = part[0] if part is not None else text[found.end() :].strip() if found is not None else ""
    steps = {step.id for step in plans[last].steps if step.id is not None} if last in plans else set()
    takes, rest = chat_plans.split_who(conn, member_id, rest, steps) if rest else ((), rest)
    parts = (chat_plans.split_answer(rest, tuple(questions), steps) or ()) if rest else ()
    has_letter = any(part.letter is not None for part in parts)
    if last not in plans or (len(plans) > 1 and not has_letter and part is None):
        if len(plans) > 1:
            return AllYes(_choose(plans, lambda number: _cmd("ja", number)))
        [last] = plans
    if not _was_said_last(conn, member_id, last, now, knew):
        left = "\nDeine Antworten sind noch nicht notiert." if parts else ""
        return AllYes(f"Meinst du Vorschlag {last} {quote(plans[last].title)}? Dann schreib: {_cmd('ja', last)}{left}")
    if part is not None and not part[1]:
        return AllYes(ASK_ALL_OF_IT)
    if (mixed := _two_things(conn, member_id, plans[last], _family_in(rest, chat_plans._today(now))[1])) is not None:
        return AllYes(below(mixed, f"Noch nicht eingeplant. Einplanen: {_cmd('ja', last)}"))
    free = " ".join(part.text for part in parts if part.letter is None)
    if chat_plans._OBJECTS.search(thinking._fold(free)):
        way = _cmd("streiche", text=chat_plans.GAP)
        return AllYes(
            f"Noch nicht eingeplant. Was nicht hinein soll, nimmst du heraus mit: {way} und der Nummer "
            f"des Schritts. Alles einplanen: {_cmd('ja', last)}"
        )
    beside, at_once = [], False
    if parts and not {*chat_plans._words(rest)} <= chat_plans._NOTHING | chat_plans._POLITE:
        try:
            taken = chat_plans._take_answers(conn, member_id, last, rest, questions or None, now, frozenset())
        except _No as no:
            return AllYes(below(no.reply, f"Noch nicht eingeplant. Einplanen: {_cmd('ja', last)}"))
        if isinstance(taken, str):
            return AllYes(below(taken, f"Noch nicht eingeplant. Einplanen: {_cmd('ja', last)}"))
        at_once = bool(taken.kept) and not taken.before and _thinks_at_once(engine)
        said = f"{'Verstanden' if at_once else 'Notiert'}: {_some(taken.kept)}." if taken.kept else ""
        if taken.kept and not at_once and chat_plans._will_be_for_both(conn, taken.entry):
            said = f"{said} {chat_plans.BOTH_WILL_READ}"
        beside = [taken.left_out, "" if at_once and part is not None else said]
    is_short = part is not None or (len(plans) == 1 and chat_plans.is_short(member_id, last))
    asked = memory.marks(conn, member_id, "shown")
    family, talk.told = tuple(number for number in talk.told if number in asked and knows(number)), ()
    talk.thinks_on = at_once
    return AllYes(None, _cmd("ja", last), below(*beside), family, is_short, takes)


def note_said(member_id: int, reply: str, now: int) -> None:
    """After every reply: which proposal was it about? The one that it says how to accept, or whose answers it notes."""
    talk = chat_plans._state(member_id)
    named = {int(number) for number in _SAYS_YES.findall(chat_plans._IN_QUOTES.sub("", reply))}
    if not named and talk.short is not None and any(way in reply for way in (chat_plans.PASST, ASK_ALL_OF_IT)):
        named = {chat_plans._current(talk.short[0])}
    if len(named) == 1:
        talk.offered = (*named, now)
    elif talk.offered[1] >= now:  # moss has thought meanwhile
        talk.offered = (talk.offered[0], now)


def _was_said_last(conn: sqlite3.Connection, member_id: int, number: int, now: int, knew: Knew | None) -> bool:
    """Not after a reminder, another answer or a restart."""
    offered, at = chat_plans._state(member_id).offered
    return offered == number and receipt.is_last(conn, member_id, at, now, knew)


def think_on(
    conn: sqlite3.Connection,
    member_id: int,
    answered: confirm.Answer,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """After "alle ja": what comes of the answers that were noted for the plan, now that it runs. None: of none."""
    number = answered.entry_id
    if not chat_plans._state(member_id).thinks_on or answered.outcome != "activated" or number is None:
        return None
    waiting = chat_plans._answers(conn, member_id).get(number)
    if not waiting:
        return None
    try:
        said = chat_plans._think_again(conn, member_id, number, waiting, now, engine, send_now)
    except _No as no:
        said = no.reply
    return chat_plans._said(member_id, now, said)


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


def _two_things(conn: sqlite3.Connection, member_id: int, plan: Plan, text: str) -> str | None:
    """A line that is an order of its own, among answers: it must not get lost in one of them."""
    for line in text.splitlines():
        if chat_plans.is_clear_mark(line) or not line.strip():
            continue
        is_used_up = chat_plans._IS_USED_UP.search(thinking._fold(line)) is not None
        if is_used_up or _is_for_others(conn, member_id, line.strip()):
            return (
                "Das sind zwei Sachen in einer Nachricht, notiert ist noch nichts. Schick mir bitte "
                f"{quote(chat_plans._short(line.strip()))} und die Antworten zu {quote(plan.title)} getrennt."
            )
    return None


def _by_number(text: str, letters: Sequence[str]) -> str | None:
    """ "1. Garten", "2. acht" under questions with letters: the same with letters."""
    lines = [line for line in text.splitlines() if line.strip()]
    found = [_NUMBERED.match(line) for line in lines]
    if not 2 <= len(lines) <= len(letters) or [one and int(one[1]) for one in found] != [*range(1, len(lines) + 1)]:
        return None
    marked = zip(letters, lines, found, strict=False)
    return "\n".join(f"{letter}) {line[one.end() :]}" for letter, line, one in marked if one is not None)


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
    try:
        if (asked := chat_plans.shortly_answered(conn, member_id, text, now)) is not None:
            return chat_plans._said(
                member_id, now, _taken(conn, member_id, asked, text, now, engine, send_now, least=1)
            )
    except _No as no:
        return chat_plans._said(member_id, now, no.reply)
    if (dropped := chat_plans.not_needed(conn, member_id, text, now)) is not None:
        return chat_plans._said(member_id, now, dropped)
    talk, state_ = chat_plans.talk_with(member_id), chat_plans._state(member_id)
    plans = _asking(conn, member_id, now)
    if talk is None or state_.shown is None:
        is_marked = chat_plans._LINE_LETTER.match(text) is not None and chat_plans._MARK.match(text) is None
        is_marked = is_marked and chat_plans.is_clear_mark(text)
        if not is_marked or len(plans) < 2 or state_.unread is not None or _is_for_others(conn, member_id, text):
            return None
        return _ask_which(member_id, plans, now)
    number = chat_plans._current(state_.shown.number)
    entry = memory.entry(conn, member_id, number)
    if entry is None or not isinstance(entry.content, Plan) or not talk.letters:
        return None
    if (by_letter := _by_number(text, talk.letters)) is not None and not confirm.waiting(conn, member_id):
        state_.belongs = chat_plans.Belongs(now, number, by_letter)
        count = len(by_letter.splitlines())
        return f"Meinst du mit 1 bis {count} die Fragen a) bis {talk.letters[count - 1]})?"
    steps = {step.id for step in entry.content.steps if step.id is not None}
    without_family = _family_in(text, chat_plans._today(now))[1].strip() or text
    parts = chat_plans.split_answer(without_family, talk.letters, steps) or ()
    marked = [part.letter is not None or part.step is not None for part in parts]
    is_one_line = len(text.splitlines()) == 1
    if not any(marked) and (not parts or is_one_line):
        return None
    if not any(part.step is not None for part in parts) and _is_for_others(conn, member_id, without_family):
        return None  # "5 ja" with the number of a step is no command, though it looks like one
    is_ours = chat_plans.speaks_about(conn, member_id, number, text, now)
    if not any(marked):
        # no answer without a question: it can be a letter, a list or the birthday of somebody else
        if not is_ours or not chat_plans._takes_answers(talk, now):
            return None
        return _ask_belongs(conn, member_id, number, entry.content, text, now)
    if (mixed := _two_things(conn, member_id, entry.content, without_family)) is not None:
        return chat_plans._said(member_id, now, mixed)
    if marked[0]:  # one mark alone can be the start of a name, and a letter from the Kita has marks too
        is_sure = (sum(marked) > 1 or chat_plans.is_clear_mark(without_family)) and (
            is_one_line or is_ours is not False
        )
    else:
        is_sure = is_ours is True
    if not is_sure:
        return _ask_belongs(conn, member_id, number, entry.content, text, now)
    others = {n: plan for n, plan in plans.items() if n != number}
    if chat_plans.speaks_about(conn, member_id, number, text, now) is not True and any(
        chat_plans.speaks_about(conn, member_id, n, text, now) for n in others
    ):
        return _ask_which(member_id, plans, now)
    try:
        return chat_plans._said(member_id, now, _taken(conn, member_id, number, text, now, engine, send_now))
    except _No as no:
        return chat_plans._said(member_id, now, no.reply)


def _ask_belongs(
    conn: sqlite3.Connection, member_id: int, number: int, plan: Plan, text: str, now: int, *, is_plan: bool = False
) -> str | None:
    """None: something else waits for a yes. After a yes it is thought through at once, so it is said before who reads
    it."""
    if confirm.waiting(conn, member_id):
        return None
    is_plan = is_plan or chat_plans._is_long(text)
    chat_plans._state(member_id).belongs = chat_plans.Belongs(now, number, text, is_plan)
    entry = memory.entry(conn, member_id, number)
    read = " Dann lest ihr es beide." if entry is not None and not entry.private else ""
    lines = [f"Gehört das zu {quote(plan.title)}?{read}"]
    if is_plan:
        lines.append(f"Ein eigener Plan daraus? Schreib: {_cmd('plane das')}")
    return below(*lines)


def _ask_which(member_id: int, plans: dict[int, Plan], now: int) -> str:
    asked = _choose(plans, lambda number: _cmd("antwort", number, text=chat_plans.GAP))
    return chat_plans._said(member_id, now, below(asked, "Notiert ist noch nichts."))


def _taken(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    least: int = MANY_AT_ONCE,
) -> str:
    """`least`: so many answers in this message are thought through at once. Older ones wait for `fertig`, and these
    with them: moss has promised that nobody else reads them before."""
    shown = chat_plans._state(member_id).shown
    asked = None if shown is None else shown.questions
    if (held := chat_facts.hold(conn, member_id, text, now)) is not None:
        return held
    text = tell_family(conn, member_id, text, now)
    taken = chat_plans._take_answers(conn, member_id, number, text, asked, now, frozenset())
    if isinstance(taken, str):
        return taken
    return _with_answers(conn, member_id, taken, now, engine, send_now, least)


def at_once(
    conn: sqlite3.Connection,
    member_id: int,
    reply: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """`chat_plans` has just noted an answer without a mark. It goes on at once if moss had asked for it: below the part
    of a proposal, or for a plan that runs. Else `reply` stays, and the answer waits for `fertig`."""
    talk = chat_plans._state(member_id)
    taken, talk.taken = talk.taken, None
    if taken is None or not taken.kept or not _thinks_at_once(engine):
        return reply
    if taken.entry.status == "proposed" and not chat_plans.is_short(member_id, taken.entry.id):
        return reply
    return chat_plans._said(member_id, now, _with_answers(conn, member_id, taken, now, engine, send_now, 1))


def _with_answers(
    conn: sqlite3.Connection,
    member_id: int,
    taken: chat_plans._Taken,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    least: int,
) -> str:
    said = chat_plans._noted_text(conn, taken)
    waiting = chat_plans._answers(conn, member_id).get(taken.entry.id, [])
    is_open, is_short = taken.entry.status == "proposed", chat_plans.is_short(member_id, taken.entry.id)
    goes_on = (is_open and not taken.before) or least == 1
    if goes_on and _thinks_at_once(engine) and len(taken.kept) >= least:
        try:
            shown_now = chat_plans._think_again(conn, member_id, taken.entry.id, waiting, now, engine, send_now)
        except _No as no:
            lines = [said, no.reply]
        else:
            now_at = chat_plans._current(taken.entry.id)
            if is_open:
                chat_plans._state(member_id).thought = now_at
            texts = keep.answers(conn, member_id).get(now_at, ())
            is_for_both = not taken.entry.private and bool(texts) and not any(one.is_own for one in texts)
            read = "Das lest ihr beide." if is_for_both and chat_plans.BOTH_READ not in shown_now else ""
            begins = "Alles klar" if is_short else f"Notiert für {quote(taken.plan.title)}"
            understood = f"{begins}: {_some(taken.kept)}. {read}".strip()
            lines = [taken.left_out, understood, shown_now]
    elif is_open and len(taken.kept) >= MANY_AT_ONCE:
        lines = [said, chat_plans._show_proposal(conn, member_id, taken.entry.id, now)]
    else:
        lines = [said]
    return below(*lines, ask_family(conn, member_id, now))


# ---- the morning ----


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int, *, is_asked: bool) -> Part | None:
    """The question about a plan whose time has come, and what moss assumes because nobody has answered the last one."""
    found = portions.of_the_morning(conn, member_id, today, is_asked=is_asked)
    if found is None:
        return None
    said = partial(chat_plans.morning_said, conn, member_id, found, now)
    return Part(None, (), chat_plans.morning_text(found), sends=True, sent=lambda shown: said())


# ---- not understood ----


def not_understood(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """Which proposal moss still waits for, and the two ways to answer it. None: none with questions is open."""
    plans = _asking(conn, member_id, now)
    if not plans:
        return None
    lines = [
        (
            f"Offen ist noch der Vorschlag {numbered(quote(plan.title), number)}. Einplanen: {_cmd('ja', number)}. "
            f"Antworten: {_cmd('antwort', number, text=chat_plans.GAP)}"
        )
        for number, plan in [*plans.items()][-2:]
    ]
    if chat_plans._is_long(typed):
        lines.append(f"Ein eigener Plan daraus? Schreib: {_cmd('plane das')}")
    return below("Das habe ich nicht verstanden.", *lines)


def ask_before_a_second_plan(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """Claude takes "Ja, wir feiern im Garten" for something new to plan, while the questions of that feast are open."""
    talk = chat_plans._state(member_id)
    if talk.shown is None or not chat_plans._takes_answers(chat_plans.talk_with(member_id), now):
        return None
    number, text = chat_plans._current(talk.shown.number), chat_plans._one_form(typed)
    plan = _asks_something(conn, member_id, number, now)
    if plan is None:
        return None
    is_ours = chat_plans.speaks_about(conn, member_id, number, text, now)
    are_feasts = all(chat_plans._IS_A_FEAST.search(thinking._fold(one)) for one in (plan.title, text))
    if is_ours is False or not (is_ours or are_feasts):
        return None
    return _ask_belongs(conn, member_id, number, plan, text, now, is_plan=True)


def ask_if_it_belongs(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """The question whether a message that nobody has understood belongs to the plan shown last. None: it names another
    day or feast, something else waits for a yes, or no such plan asks anything."""
    talk = chat_plans._state(member_id)
    if not chat_plans._takes_answers(chat_plans.talk_with(member_id), now) or talk.shown is None:
        return None
    number = chat_plans._current(talk.shown.number)
    plan = _asks_something(conn, member_id, number, now)
    text = chat_plans._one_form(typed)
    is_about = plan is not None and chat_plans.speaks_about(conn, member_id, number, text, now)
    folded = thinking._fold(text)
    is_new = is_about is None and chat_plans._BEGINS_ANEW.search(folded) is not None
    is_other = is_new or chat_plans._is_question(text) or chat_plans._IS_USED_UP.search(folded) is not None
    if plan is None or is_about is False or is_other:
        return None
    return _ask_belongs(conn, member_id, number, plan, text, now)


def belongs(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    knew: Knew | None,
) -> str | None:
    """The reply to a yes or no to that question. None: the message is something else, or moss has written something
    since. Then the question is over, and nothing of the message is noted."""
    talk, said = chat_plans._state(member_id), confirm.read_answer(typed)
    asked, talk.belongs = talk.belongs, None
    if asked is None or said is None or not receipt.is_last(conn, member_id, asked.at, now, knew):
        return None
    if not 0 <= now - asked.at <= chat_plans.ANSWER_SECONDS:
        return None
    if asked.plan is None:  # to `offer_to_think`
        if not said.yes:
            return "Gut, dann nicht."
        talk.letter = asked.text  # if nothing comes of it, `plane das` means it still
        try:
            planned = chat_plans._plan_understood(conn, member_id, asked.text, now, engine, send_now)
        except _No as no:
            planned = no.reply
        return chat_plans._said(member_id, now, planned)
    if not said.yes:
        if asked.is_plan:
            talk.letter = asked.text
            return f"Gut, dann nicht. Ein eigener Plan daraus? Schreib: {_cmd('plane das')}"
        return below("Gut, dann nicht.", chat_over.offer(conn, member_id, asked.text, now, "asked"))
    number = chat_plans._current(asked.plan)
    try:
        reply = _taken(conn, member_id, number, asked.text, now, engine, send_now, least=1)
    except _No as no:
        reply = no.reply
    return chat_plans._said(member_id, now, reply)


def offer_to_think(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """Instead of "nicht verstanden" for "Am 27.3. fahren wir an die Ostsee": shall moss think along? Nothing is stored
    or sent before the yes, which then goes the way of every order. None: it does not name a thing and exactly one day
    ahead, it is about health, or something else waits for a yes."""
    text, today = " ".join(chat_plans._one_form(typed).split()), chat_plans._today(now)
    if chat_plans._is_long(typed) or confirm.waiting(conn, member_id):
        return None
    people = chat_over._people(conn, member_id)
    if not chat_over._is_ahead(text, people) or not chat_over._is_worth_it(text, None, people):
        return None
    if _CHANGES.search(thinking._fold(text)) is not None:
        return None
    days = thinking.days_in(text, today) or chat_plans._named_days(text, today)[0]
    if len(days) != 1 or (day := min(days)) <= today or _was_lately(day, text, today):
        return None
    if chat_plans._has_to_stay(conn, member_id, text, day):
        return None
    chat_plans._state(member_id).belongs = chat_plans.Belongs(now, None, text)
    return f"Am {chat_plans._long_day(day, today)}: {THINK_ALONG_TEXT}"


_CHANGES: Final = re.compile(
    r"\b(?:streich|loesch|absag|sag\w* .*\bab\b|verschieb|verleg)"
)  # something that moss should have
THINK_ALONG_TEXT: Final = "Soll ich da mitdenken?"
WHICH_DAY_TEXT: Final = "An welchem Tag ist das? Dann denke ich es mit dir durch."


def _was_lately(day: date, text: str, today: date) -> bool:
    """A day without a year is read as the next one: "am 3.1." in the middle of January is rather over."""
    if str(day.year) in text or day.year == today.year:
        return False
    return today - thinking.HALF_YEAR <= day - timedelta(days=365) < today


# ---- the order that waited for the names ----

KEPT_FOR: Final = 14 * 86400
_NOT_ANY_MORE: Final = re.compile(r"zurueck|nein(?: danke)?|(?:nein )?(?:lieber )?doch nicht")
_PLAN_THAT: Final = re.compile(r"(?:bitte )?plane? (?:das|es)\b(?: \w+){0,5}\W*\Z")
_FORGET_THAT: Final = re.compile(
    r"(?:nein |ach )?(?:bitte )?(?:vergiss|streiche?|loesche?) (?:das|es|den plan)"
    r"(?: (?:bitte|wieder|doch|einfach|lieber))*"
    r"(?: (?:das |es )?(?:hat sich (?:schon |eh )?erledigt|ist (?:schon |eh )?(?:erledigt|egal)|passt schon))?"
)


def is_no_more(typed: str) -> bool:
    """The forms of `not_any_more`: "zurück", "doch nicht", "vergiss das"."""
    text = " ".join(re.findall(r"\w+", thinking._fold(typed)))
    return _NOT_ANY_MORE.fullmatch(text) is not None or is_forget_that(typed)


def is_forget_that(typed: str) -> bool:
    return _FORGET_THAT.fullmatch(" ".join(re.findall(r"\w+", thinking._fold(typed)))) is not None


def lets_go(typed: str) -> bool:
    """The forms of `not_any_more` and of `plane das privat`. Decided by the text alone."""
    return is_no_more(typed) or _PLAN_THAT.match(thinking._fold(typed)) is not None


def not_any_more(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> str | None:
    """`zurück` or "nein" right after the order, and "vergiss das" also below another reply that says it still waits:
    there the other two are about that reply. With its words it goes at any time, see `chat_known.ask_to_forget`."""
    order, text = keep.waiting_order(conn, member_id), " ".join(re.findall(r"\w+", thinking._fold(typed)))
    if order is None:
        return None
    is_that = _FORGET_THAT.fullmatch(text) is not None
    times = [order.at] if is_that or _NOT_ANY_MORE.fullmatch(text) else []
    times += [chat_plans._state(member_id).waits_since] if is_that else []
    is_meant = any(receipt.is_last(conn, member_id, at, now, knew) for at in times)
    return chat_plans.drop_waiting(conn, member_id) if is_meant else None


def only_for_me(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> str | None:
    """`plane das privat` or "nur für mich" while an order waits: it is planned for this parent alone. None: no order
    waits, or the message is about another text."""
    order, text = keep.waiting_order(conn, member_id), chat_plans._one_form(typed)
    if order is None:
        return None
    is_order = _PLAN_THAT.match(thinking._fold(text)) is not None and chat_plans._for_me(text)[1]
    letter = chat_plans._state(member_id).letter
    if is_order and letter and letter != order.text:
        return None
    if not is_order and not chat_over.is_only_a_wish(conn, member_id, typed):
        return None
    name = chat_plans.order_name(conn, member_id, order)
    if order.way != "again":
        keep.let_order_wait(conn, member_id, replace(order, private=True, is_reminded=False))
        return f"Gut, {name} plane ich nur für dich."
    entry = memory.entry(conn, member_id, chat_plans._current(int(order.text)))
    if entry is None or entry.private:
        return None
    aside = chat_plans._put_aside(conn, member_id, entry, [], now)  # the plan itself is there for both already
    chat_plans.drop_waiting(conn, member_id)
    return f"Gut, bei {name} bleibt alles, wie es ist. {aside}".strip()


def go_on_waiting(
    conn: sqlite3.Connection,
    member_id: int,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """Below the reply to any message: the next question for a parent, the plan as soon as both are known, or once that
    the order still waits. None: no order waits, or moss has just asked something about the family."""
    order = keep.waiting_order(conn, member_id)
    if order is None or engine is None or now in chat_facts.asked_at(conn, member_id, now):
        return None
    if now - order.at > KEPT_FOR:
        keep.drop_order(conn, member_id)
        return None
    called = chat_plans.order_name(conn, member_id, order)
    topic = chat_family.missing_parent(conn, member_id)
    if topic is not None and not chat_family.was_asked_for(conn, member_id, topic):
        keep.let_order_wait(conn, member_id, replace(order, is_reminded=False))
        return chat_family.ask_for_a_parent(conn, member_id, topic, now)
    if topic is not None:
        if order.is_reminded:
            return None
        keep.let_order_wait(conn, member_id, replace(order, is_reminded=True))
        way = cli_text.EXAMPLE_SENTENCES[topic]
        none = " Gibt es keinen, schreib: Fragen" if topic == "partner" else ""
        chat_plans._state(member_id).waits_since = now
        known = cli_text.WAITS_FOR_TEXTS[topic]
        return f"{called} plane ich, sobald ich {known} kenne. Schreib: {way}{none}\nDoch nicht? Schreib: Vergiss das"
    keep.drop_order(conn, member_id)
    if chat_plans._today(order.at) != chat_plans._today(now) and order.way != "again":  # "morgen" is another day by now
        return f"Jetzt kenne ich euch. {called} wartet noch. Schick es mir bitte noch einmal, dann plane ich es."
    chat_family.names_are_known(conn, member_id)
    try:
        said = _planned(conn, member_id, order, now, engine, send_now)
    except _No as no:
        said = no.reply
    said = chat_plans._said(member_id, now, said)
    return below(said, ask_family(conn, member_id, now))


def _planned(
    conn: sqlite3.Connection,
    member_id: int,
    order: keep.Order,
    now: int,
    engine: brain.Engine,
    send_now: Callable[[str], object] | None,
) -> str:
    if order.way == "again":
        number = chat_plans._current(int(order.text))
        waiting = chat_plans._answers(conn, member_id).get(number, ())
        return chat_plans._think_again(conn, member_id, number, waiting, now, engine, send_now)
    text = order.text
    if order.private and not chat_plans._for_me(text)[1]:  # these two read it in the words
        text = f"privat {text}"
    if order.way == "plane":
        got = chat_plans.Command("plane", text=text)
        return chat_plans._plan(conn, member_id, got, now, engine, send_now)
    chat_plans._state(member_id).letter = order.text  # what `plane das` means if nothing comes of it now
    if order.way == "sentence":
        return chat_plans._plan_understood(conn, member_id, text, now, engine, send_now)
    got = chat_plans.Command("plane das", text="privat" if order.private else "")
    return chat_plans._plan_letter(conn, member_id, got, now, engine, send_now)
