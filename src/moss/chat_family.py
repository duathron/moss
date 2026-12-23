"""The questions about the family and what the parents tell (part V9): everything that needs the memory.

`chat_facts` reads a text and knows no database. This file stores what was read, always as a proposal, and puts the
questions. `chat.py` calls it through the functions of the same names at the end of `chat_facts`.

- Nothing becomes active here. Every proposal ends in the short question of `confirm.ask`, and only `confirm.answer`,
  which this file never calls, acts on the yes.
- What to ask next is computed from the memory each time, there is no list with a counter. A question is settled by an
  active entry, by "keine" or by being left out, and it is put twice at most.
- For ten minutes after a question of a round, or about a name, no short message goes to Claude: it may be the name the
  filter does not know yet.
- Every question goes through `_put`, which ends a talk of `chat_plans`. These files import each other as modules only.
"""

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime
from functools import partial
from typing import Any, Final

from moss import brain, chat_facts, chat_plans, cli_text, confirm, memory, privacy, state, store
from moss.memory import Entry, EntryError, Fact, Rhythm, Stock
from moss.scheduler import TZ
from moss.store import Asking, Topic, TopicState

BASE: Final[tuple[Topic, ...]] = ("self", "partner", "children", "institutions", "animals", "address", "paper")
FOR_FILTER: Final[tuple[Topic, ...]] = ("animals", "address", "institutions")  # a gap there can let a name out
MOST: Final = 2  # times that a question is put
RETURN_AFTER: Final = 14 * 86400
_KINDS: Final = ("fact", "rhythm", "stock")  # what this part enters; a plan belongs to `chat_plans`
_NO_NAMES: Final[frozenset[Topic]] = frozenset({"paper", "food", "circumstances"})  # not about a name
_CORRECTED: Final = re.compile(r"nein(?:\s*[,.:;!–-]\s*|\s+)(?P<name>.+)", re.IGNORECASE | re.DOTALL)
_STARTS: Final = re.compile(r"\bab\b", re.IGNORECASE)
_REPORTS: Final = re.compile(r"\bmeldung\b", re.IGNORECASE)
_UNIT: Final = re.compile(r"\s*\([^()]*\)\Z")

type Content = Fact | Rhythm | Stock
type Question = tuple[Topic, int | None]  # and about whom; None for the family


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _key(text: str) -> str:
    return " ".join(chat_facts._key(word) for word in text.split())


# ---- what is stored ----------------------------------------------------------------------------------------------


def _active(conn: sqlite3.Connection, member_id: int) -> list[Entry]:
    return [entry for kind in _KINDS for entry in memory.entries(conn, member_id, kind, "active")]


def _proposed(conn: sqlite3.Connection, member_id: int, now: int) -> list[Entry]:
    found = [entry for kind in _KINDS for entry in memory.entries(conn, member_id, kind, "proposed")]
    return [entry for entry in found if memory.is_open(entry, now)]


def _still_open(conn: sqlite3.Connection, member_id: int, number: int | None, now: int) -> Entry | None:
    found = None if number is None else memory.entry(conn, member_id, number)
    return found if found is not None and found.kind in _KINDS and memory.is_open(found, now) else None


def _topic_of(content: Any, own: bool) -> Topic:
    """The question that an entry would be the answer to."""
    if isinstance(content, Rhythm):
        return "paper"
    if isinstance(content, Stock):
        return "food"
    if content.kind == "person":
        if content.role == "parent":
            return "self" if own else "partner"
        return "children" if content.role == "child" else "relatives"
    by_kind: dict[str, Topic] = {"animal": "animals", "place": "address", "circumstance": "circumstances"}
    return by_kind.get(content.kind, "institutions")


def _answers(conn: sqlite3.Connection, member_id: int, topic: Topic, entries: list[Entry]) -> list[Entry]:
    """Those of `entries` that settle a question about the family once they are active."""
    if topic == "address":  # a place does not say whether it is a street: `_store` has noted which one is
        streets = {s.about for s in store.topic_states(conn) if s.topic == "address" and s.closed == "answered"}
        return [e for e in entries if e.id in streets]
    found = [e for e in entries if _topic_of(e.content, store.member_of(conn, e.id) == member_id) == topic]
    if topic == "paper":
        return [e for e in found if "papier" in _key(memory.label(e.content))]
    return [e for e in found if not isinstance(e.content, Fact) or e.content.kind != "practice"]


# ---- what to ask next --------------------------------------------------------------------------------------------


def _state(conn: sqlite3.Connection, member_id: int, question: Question) -> TopicState:
    topic, about = question
    who = member_id if topic == "self" else None
    for row in store.topic_states(conn):
        if (row.topic, row.about, row.member_id) == (topic, about, who):
            return row
    return TopicState(topic, about, who, None, 0, 0, None)


def _open_questions(conn: sqlite3.Connection, member_id: int) -> list[Question]:
    """Every question without an answer, in the order in which they are put. Computed, never stored."""
    active = _active(conn, member_id)
    asked: list[Question] = [(topic, None) for topic in BASE]
    people = [(e.id, e.content) for e in active if isinstance(e.content, Fact)]
    children = [(number, fact) for number, fact in people if fact.role == "child"]
    asked += [("birthday", number) for number, child in children if child.born_on is None]
    asked += [
        ("shoe", number) for number, child in children if child.shoe_size is None and child.foot_length_mm is None
    ]
    animals = [number for number, fact in people if fact.kind == "animal"]
    if sum("futter" in _key(e.content.label) for e in active if isinstance(e.content, Stock)) < len(animals):
        asked += [("food", number) for number in animals]
    asked += [("relatives", None), ("circumstances", None)]
    return [
        (topic, about)
        for topic, about in asked
        if _state(conn, member_id, (topic, about)).closed is None
        and (about is not None or not _answers(conn, member_id, topic, active))
    ]


def _close(conn: sqlite3.Connection, member_id: int, question: Question, how: Any, now: int) -> None:
    store.set_topic_state(conn, replace(_state(conn, member_id, question), closed=how, left_at=now))


def _leave(conn: sqlite3.Connection, member_id: int, question: Question, lead: str, now: int) -> str:
    """The question counts as left out. If that leaves a gap in the filter, the parent reads what it means."""
    _close(conn, member_id, question, "skipped", now)
    waits = _answers(conn, member_id, question[0], _proposed(conn, member_id, now))
    gap = cli_text.GAP_TEXTS.get(question[0])
    return lead if gap is None or waits else f"{lead} {gap}".strip()


def _next(conn: sqlite3.Connection, member_id: int, now: int, before: Question | None) -> list[str]:
    """Put the next question of the round, or end it. `before`: the one that is settled or left out now."""
    lines = []
    for question in _open_questions(conn, member_id):
        if question[0] not in BASE and before is not None and before[0] in BASE:
            break  # the other questions come only if the parent asks for them
        if _state(conn, member_id, question).asked < MOST:
            return [*lines, _ask(conn, member_id, question, now)]
        lines.append(_leave(conn, member_id, question, cli_text.LEFT_OUT_TEXT, now))
    _end(conn, member_id)
    left = _open_questions(conn, member_id)
    if before is None or before[0] not in BASE:
        out = [topic for topic in BASE if _state(conn, member_id, (topic, None)).closed == "skipped"]
        possible = cli_text.STILL_POSSIBLE_TEXT.format(sentence=cli_text.EXAMPLE_SENTENCES[out[0]]) if out else ""
        return [*lines, cli_text.NO_MORE_TEXT + possible]
    skipped = any(_state(conn, member_id, (topic, None)).closed == "skipped" for topic in BASE)
    text = cli_text.ALL_ASKED_TEXT if skipped else cli_text.ALL_KNOWN_TEXT
    return [*lines, text + _more(left)]


def _more(left: list[Question]) -> str:
    if not left:
        return ""
    about = ", zum Beispiel zu Schuhgrößen" if any(topic == "shoe" for topic, _ in left) else ""
    count = "eine Frage" if len(left) == 1 else f"{len(left)} Fragen"
    return cli_text.MORE_TEXT.format(n=count, about=about)


def _ask(
    conn: sqlite3.Connection, member_id: int, question: Question, now: int, *, again: bool = False, counts: bool = True
) -> str:
    """Put a question of the round. If a proposal waits that would answer it, moss asks about that one."""
    topic, about = question
    row = _state(conn, member_id, question)
    store.set_topic_state(conn, replace(row, asked=row.asked + counts, left_at=now))
    waiting = [] if about is not None else _answers(conn, member_id, topic, _proposed(conn, member_id, now))
    if waiting:
        _put(conn, member_id, Asking("round", topic, about, waiting[0].id, now, 0), waiting[0].id, now)
        return _question_text(conn, member_id, waiting[0], now) + cli_text.RIGHT_TEXT
    _put(conn, member_id, Asking("round", topic, about, None, now, 0), None, now)
    text = cli_text.AGAIN_TEXTS.get(topic) if again else None
    return text or cli_text.QUESTION_TEXTS[topic].format(name=cli_text.quote(_label(conn, member_id, about)))


def _quoted(entries: Iterable[Entry]) -> str:
    return ", ".join(cli_text.quote(memory.label(entry.content)) for entry in entries)


def _label(conn: sqlite3.Connection, member_id: int, number: int | None) -> str:
    found = None if number is None else memory.entry(conn, member_id, number)
    return "" if found is None else memory.label(found.content)


# ---- putting a question ------------------------------------------------------------------------------------------


def _put(conn: sqlite3.Connection, member_id: int, asking: Asking, number: int | None, now: int) -> None:
    """The one place that puts a question: the last question of moss is the one that counts.

    `number`: the proposal that a yes would make valid.
    """
    chat_plans.end_talk(member_id)
    store.set_asking(conn, member_id, asking)
    if number is not None and not confirm.ask(conn, member_id, "activate", now, entry_id=number):
        raise RuntimeError("nothing to ask about")


def _end(conn: sqlite3.Connection, member_id: int) -> None:
    """The last question has its answer: nothing holds the next message back."""
    asking = store.asking(conn, member_id)
    if asking is not None:
        store.set_asking(conn, member_id, replace(asking, mode="stopped", proposal=None, asked_at=0))


def _is_recent(asking: Asking, now: int) -> bool:
    return 0 <= now - asking.asked_at <= confirm.TTL_SECONDS


def _holds_back(asking: Asking | None, now: int) -> bool:
    """Can a short message be a name that the filter does not know? In a round every question counts."""
    return asking is not None and _is_recent(asking, now) and (asking.mode != "single" or asking.topic not in _NO_NAMES)


def _confirm(
    conn: sqlite3.Connection, member_id: int, entry: Entry, now: int, *, answers: bool, was: Content | None = None
) -> str:
    """Ask for the yes. `answers`: the entry answers the open question, or follows one that did."""
    asking = store.asking(conn, member_id)
    topic = _topic_of(entry.content, store.member_of(conn, entry.id) == member_id)
    new = Asking("single", topic, None, entry.id, now, 0)
    if asking is not None and (_holds_back(asking, now) or asking.proposal == entry.id):
        if asking.mode == "round" and (answers or topic not in _NO_NAMES):
            new = replace(asking, proposal=entry.id, asked_at=now, misses=0)
        elif asking.mode == "round":  # a rhythm in between: the question of the round stays as it is
            new = asking
        elif topic in _NO_NAMES and (asking.mode == "stopped" or not answers):  # the ten minutes since the name go on
            new = replace(asking, mode="stopped", proposal=entry.id)
    _put(conn, member_id, new, entry.id, now)
    return _question_text(conn, member_id, entry, now, was) + cli_text.RIGHT_TEXT


def _question_text(conn: sqlite3.Connection, member_id: int, entry: Entry, now: int, was: Content | None = None) -> str:
    """What the yes would store, and what it would replace."""
    own = store.member_of(conn, entry.id) == member_id
    today = _today(now)
    text = chat_facts.describe(entry.content, health=entry.health, today=today, own=own)
    old = None if entry.replaces is None else memory.entry(conn, member_id, entry.replaces)
    was = was if old is None else old.content
    if was is None or was == entry.content:
        return text
    return text + cli_text.BEFORE_TEXT.format(text=chat_facts.describe_before(was, entry.content, today=today, own=own))


# ---- storing what was told ---------------------------------------------------------------------------------------


def _same(
    conn: sqlite3.Connection, member_id: int, new: Content | chat_facts.Detail, own: bool, now: int
) -> list[Entry]:
    """The entries that `new` is about: active ones, or the proposal that is to replace them."""
    proposed = _proposed(conn, member_id, now)
    replaced = {entry.replaces for entry in proposed}
    known = [e for e in _active(conn, member_id) if e.id not in replaced] + proposed
    if isinstance(new, chat_facts.Detail):
        known = [e for e in known if isinstance(e.content, Fact) and e.content.kind == "person"]
        wanted = _key(new.name or "")
    else:
        known = [e for e in known if type(e.content) is type(new)]
        wanted = _name_key(new)
    if isinstance(new, Fact):
        known = [e for e in known if e.content.kind == new.kind and _may_be(e.content, new)]
        if new.role == "parent" and not own:
            known = [e for e in known if store.member_of(conn, e.id) != member_id]
    exact = [e for e in known if _name_key(e.content) == wanted or wanted in _second_keys(e.content)]
    if exact or (isinstance(new, Fact) and new.kind != "person") or isinstance(new, Rhythm | Stock):
        return exact
    return [e for e in known if _is_longer(_name_key(e.content), wanted) or _is_longer(wanted, _name_key(e.content))]


def _name_key(content: Content) -> str:
    return _key(_UNIT.sub("", memory.label(content)))


def _second_keys(content: Content) -> set[str]:
    return {_key(name) for name in content.nicknames} if isinstance(content, Fact) else set()


def _is_longer(name: str, first: str) -> bool:
    """ "Mia Muster" is Mia."""
    return name.startswith(first + " ")


def _may_be(old: Fact, new: Fact) -> bool:
    """A child never becomes its mother, whatever both are called."""
    return old.role == new.role or ("other" in (old.role, new.role) and "parent" not in (old.role, new.role))


def _merged(old: Content, new: Content | chat_facts.Detail, typed: str, today: date) -> Content:
    """The entry with what is new. What was not said stays."""
    if isinstance(new, chat_facts.Detail) and isinstance(old, Fact):
        if new.born_on is not None:
            old = replace(old, born_on=new.born_on)
        if new.measured_on is None:
            return old
        before = old if old.measured_on == today else None  # what was measured on another day is over
        return replace(
            old,
            shoe_size=new.shoe_size or (before and before.shoe_size),
            foot_length_mm=new.foot_length_mm or (before and before.foot_length_mm),
            foot_width_mm=before and before.foot_width_mm,
            measured_on=new.measured_on,
        )
    if isinstance(new, Fact) and isinstance(old, Fact):
        longer = new if _is_longer(_name_key(new), _name_key(old)) else old
        role = old.role if new.role == "other" else new.role
        second = tuple(dict.fromkeys(old.nicknames + new.nicknames))
        if len("\n".join(second)) > memory.MAX_SECOND_NAMES:
            second = old.nicknames
        return replace(
            longer,
            nicknames=second,
            role=role,
            born_on=new.born_on or old.born_on,
            shoe_size=old.shoe_size,
            foot_length_mm=old.foot_length_mm,
            foot_width_mm=old.foot_width_mm,
            measured_on=old.measured_on,
        )
    if isinstance(new, Stock) and isinstance(old, Stock):
        return replace(new, lead_days=old.lead_days, buffer_days=old.buffer_days)
    if not isinstance(new, Rhythm) or not isinstance(old, Rhythm):
        raise TypeError("two kinds")
    if new.unit == old.unit and _REPORTS.search(typed) is None:
        new = replace(new, at=old.at, lead_days=old.lead_days)
    if (new.unit, new.every) == (old.unit, old.every) and _STARTS.search(typed) is None:
        same_day = new.first_on.weekday() == old.first_on.weekday()
        if same_day if new.unit == "week" else new.first_on.day == old.first_on.day:
            new = replace(new, first_on=old.first_on)
    return replace(new, text=old.text)


def _is_health(conn: sqlite3.Connection, content: Content, typed: str) -> bool:
    practices = [memory.for_the_filter(name) for name in memory.names(conn) if name.kind == "practice"]
    return chat_facts.is_health_entry(content, typed, partial(privacy.is_health, names=practices))


def _change(conn: sqlite3.Connection, member_id: int, old: Entry, content: Content, typed: str, now: int) -> int:
    health = _is_health(conn, content, typed)
    change = partial(memory.propose_change, conn, member_id, old.id, content, health=health, now=now)
    return store.carry_over(conn, old.id, change)


def _store(
    conn: sqlite3.Connection, member_id: int, found: chat_facts.Found, typed: str, now: int, about: int | None
) -> tuple[dict[int, Content | None], list[str], bool]:
    """Propose everything that was told, all of it or nothing: every name is protected from now on.

    The new numbers in a row, each with what stood there before, the lines about the rest, and whether all of that rest
    is known already.
    """
    numbers: dict[int, Content | None] = {}
    lines: list[str] = []
    all_known = True
    today = _today(now)
    with memory._transaction(conn):
        for content in found.contents:
            own = content is found.own
            old = _target(conn, member_id, content, own, now, about)
            if isinstance(old, str):
                lines.append(old)
                all_known = False
                continue
            if old is None:
                options: dict[str, Any] = {"created_by": member_id, "private": False, "now": now}
                number = memory.propose(conn, content, health=_is_health(conn, content, typed), **options)
                was = None
            else:
                renamed = own and isinstance(content, Fact) and not _same(conn, member_id, content, own, now)
                merged = (
                    replace(old.content, name=content.name) if renamed else _merged(old.content, content, typed, today)
                )
                is_new = merged != old.content
                is_settled = old.status == "active" and not (own and store.member_of(conn, old.id) is None)
                was = old.content if is_new else None
                number = old.id
                # several in one message get numbers in a row, for `_sibling`
                if is_new or (not is_settled and (old.status == "active" or len(found.contents) > 1)):
                    number = _change(conn, member_id, old, merged, typed, now)
                elif is_settled:
                    lines.append(cli_text.KNOWN_TEXT.format(text=_question_text(conn, member_id, old, now)))
            if number is None:
                raise EntryError
            if own and not store.link_person(conn, member_id, number) and store.member_of(conn, number) != member_id:
                raise EntryError
            if content is found.street:
                store.set_topic_state(conn, TopicState("address", number, None, "answered", 0, now, None))
            if _still_open(conn, member_id, number, now) is not None:
                numbers[number] = was
    return numbers, lines, all_known


def _target(
    conn: sqlite3.Connection, member_id: int, new: Content | chat_facts.Detail, own: bool, now: int, about: int | None
) -> Entry | str | None:
    """The one entry that `new` changes, None for something new, or what moss says instead."""
    if isinstance(new, chat_facts.Detail) and new.name is None:
        return (None if about is None else memory.entry(conn, member_id, about)) or cli_text.SENTENCE_HINTS["person"]
    found = _same(conn, member_id, new, own, now)
    if own:
        if any(store.member_of(conn, e.id) not in (None, member_id) for e in found):
            sentence = cli_text.EXAMPLE_SENTENCES["self"]
            return cli_text.TAKEN_TEXT.format(name=cli_text.quote(memory.label(new)), sentence=sentence)
        if not found:  # a new name of the same person
            entries = [*_proposed(conn, member_id, now), *_active(conn, member_id)]
            return next((e for e in entries if store.member_of(conn, e.id) == member_id), None)
    if len(found) > 1:
        return cli_text.SEVERAL_TEXT.format(names=_quoted(found))
    if not found and isinstance(new, chat_facts.Detail):
        return cli_text.NOBODY_TEXT.format(name=cli_text.quote(new.name or ""), typed=new.name)
    return found[0] if found else None


def _enter(
    conn: sqlite3.Connection, member_id: int, found: chat_facts.Found, typed: str, now: int, asking: Asking | None
) -> str:
    """Store what was told and ask about the first of it. `asking`: the question it answers, if it does."""
    about = None if asking is None else asking.about
    if asking is not None and asking.topic == "food":
        found = chat_facts.Found(tuple(_for_animal(c, _label(conn, member_id, about)) for c in found.contents))
    try:
        numbers, lines, all_known = _store(conn, member_id, found, typed, now, about)
    except EntryError:
        return cli_text.SENTENCE_HINTS["any"]
    for number, was in numbers.items():
        entry = _still_open(conn, member_id, number, now)
        if entry is not None:
            return "\n".join([*lines, _confirm(conn, member_id, entry, now, answers=asking is not None, was=was)])
    if asking is not None and asking.mode == "round" and all_known:
        lines += _go_on(conn, member_id, (asking.topic, about), now)
    return "\n".join(lines)


def _for_animal(content: Any, name: str) -> Any:
    """ "40 Dosen, 2 am Tag" does not say whose food it is, and two animals must not share one stock."""
    if not isinstance(content, Stock) or not content.label.startswith("Futter") or not name:
        return content
    label = content.label.replace("Futter", f"Futter für {name}", 1)
    return replace(content, label=label) if len(label) <= chat_facts.MAX_NAME else content


# ---- the way on --------------------------------------------------------------------------------------------------


def _sibling(conn: sqlite3.Connection, member_id: int, number: int, asked_at: int, now: int) -> Entry | None:
    """The next proposal from the same message: they were stored together, so their numbers are in a row."""
    entry = _still_open(conn, member_id, number + 1, now)
    if entry is None:
        return None
    before = memory.entry(conn, member_id, number)  # None after a nein
    together = entry.created_at <= asked_at if before is None else entry.created_at == before.created_at
    return entry if together else None


def _go_on(
    conn: sqlite3.Connection, member_id: int, question: Question, now: int, *, refused: bool = False
) -> list[str]:
    """The round after an answer: the next question, or the same one once more if it is still open."""
    if question not in _open_questions(conn, member_id):
        return _next(conn, member_id, now, question)
    if _state(conn, member_id, question).asked < MOST:
        return [_ask(conn, member_id, question, now, again=refused)]
    left = _leave(conn, member_id, question, "", now)
    return [*([left] if left else []), *_next(conn, member_id, now, question)]


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """As `chat_facts.after`."""
    asking, number = store.asking(conn, member_id), answered.entry_id
    if number is None or answered.action != "activate":
        return None
    is_asked = asking is not None and asking.proposal == number
    if answered.outcome == "entry_expired":
        entry = _still_open(conn, member_id, number, now)
        return None if entry is None else _confirm(conn, member_id, entry, now, answers=is_asked)
    if asking is None or not is_asked or answered.outcome not in ("activated", "rejected"):
        return None
    if not _is_recent(asking, now):
        return None
    if asking.topic == "food" and asking.about is not None and answered.outcome == "activated":
        _close(conn, member_id, ("food", asking.about), "answered", now)
    sibling = _sibling(conn, member_id, number, asking.asked_at, now)
    if sibling is not None:
        return _confirm(conn, member_id, sibling, now, answers=True)
    if asking.mode == "round":
        refused = answered.outcome == "rejected"
        entry = memory.entry(conn, member_id, number)  # None after a nein
        if entry is not None and asking.about is None:
            if _topic_of(entry.content, store.member_of(conn, number) == member_id) != asking.topic:
                # something else in between: moss comes back to its question, which had no answer yet
                return _ask(conn, member_id, (asking.topic, None), now, counts=False)
        return "\n".join(_go_on(conn, member_id, (asking.topic, asking.about), now, refused=refused))
    if asking.mode == "stopped":
        store.set_asking(conn, member_id, replace(asking, proposal=None))
    else:
        _end(conn, member_id)
    return None


# ---- a message ---------------------------------------------------------------------------------------------------


def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """As `chat_facts.claim`."""
    command = chat_facts.command(text)
    if command in ("hello", "questions"):
        return _begin(conn, member_id, now, hello=command == "hello")
    if command in ("skip", "end"):
        return _skip(conn, member_id, now) if command == "skip" else _stop(conn, member_id, now)
    if command is not None or chat_facts.knows(text) is not None or chat_facts.forget_wish(text) is not None:
        return cli_text.NOT_YET_TEXT  # tasks 4 and 5; the name in it must not go to Claude meanwhile
    asking = store.asking(conn, member_id)
    if not _holds_back(asking, now):
        asking = None
    today, is_short = _today(now), len(text) <= chat_facts.MAX_SENTENCE
    pending = None if asking is None else _still_open(conn, member_id, asking.proposal, now)
    read = chat_facts.sentence(text, today)
    if read is not None:
        if asking is not None and asking.mode != "stopped" and pending is None and is_short:
            fits = chat_facts.answer_to(asking.topic, text, today)
            if isinstance(fits, chat_facts.Found) and (
                isinstance(read, chat_facts.Hint) or fits.contents == read.contents
            ):
                return _enter(conn, member_id, fits, text, now, asking)
        return read.text if isinstance(read, chat_facts.Hint) else _enter(conn, member_id, read, text, now, None)
    if asking is None or not is_short:
        return None
    code = brain.by_code(text, datetime.fromtimestamp(now, TZ))
    if code == brain.Ask("time"):
        return cli_text.NO_TIME_TEXT  # else Claude would look for the time
    if brain.route(code) == "code":
        return None
    if pending is not None and asking.mode != "stopped":
        return _not_yes_or_no(conn, member_id, pending, asking, text, now)
    if asking.mode == "stopped" or (asking.mode == "single" and asking.proposal is not None):
        return cli_text.STOPPED_TEXT.format(sentence=cli_text.EXAMPLE_SENTENCES[asking.topic])
    return _answer(conn, member_id, asking, text, now)


def _begin(conn: sqlite3.Connection, member_id: int, now: int, *, hello: bool) -> str:
    if not hello:
        return "\n".join(_next(conn, member_id, now, None))
    left = _open_questions(conn, member_id)
    if any(topic in BASE for topic, _ in left):
        return "\n".join([cli_text.HELLO_TEXT, *_next(conn, member_id, now, None)])
    return cli_text.HELLO_TEXT + _more(left)


def _skip(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    asking = store.asking(conn, member_id)
    if asking is None or asking.mode == "stopped" or not _is_recent(asking, now):
        return cli_text.NO_QUESTION_TEXT
    lead = " ".join([cli_text.SKIPPED_TEXT, *_stays(conn, member_id, asking, now)])
    if asking.mode == "single":
        _end(conn, member_id)
        return lead
    question = (asking.topic, asking.about)
    return "\n".join([_leave(conn, member_id, question, lead, now), *_next(conn, member_id, now, question)])


def _stop(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    asking = store.asking(conn, member_id)
    if asking is None or asking.mode == "stopped" or not _is_recent(asking, now):
        return cli_text.NO_QUESTION_TEXT
    stays = _stays(conn, member_id, asking, now)
    store.set_asking(conn, member_id, replace(asking, mode="stopped", proposal=None))
    return "\n".join([*stays, cli_text.ENDED_TEXT])


def _stays(conn: sqlite3.Connection, member_id: int, asking: Asking, now: int) -> list[str]:
    entry = _still_open(conn, member_id, asking.proposal, now)
    if entry is None:
        return []
    return [cli_text.STAYS_PROPOSED_TEXT.format(name=cli_text.quote(memory.label(entry.content)), number=entry.id)]


def _answer(conn: sqlite3.Connection, member_id: int, asking: Asking, text: str, now: int) -> str:
    """The message is no sentence and no command, and a question is open: it is the answer, or it does not fit."""
    question = (asking.topic, asking.about)
    read = chat_facts.answer_to(asking.topic, text, _today(now))
    if isinstance(read, chat_facts.Found):
        return _enter(conn, member_id, read, text, now, asking)
    if read == "none":
        _close(conn, member_id, question, "none", now)
        if asking.mode == "round":
            return "\n".join([cli_text.SKIPPED_TEXT, *_next(conn, member_id, now, question)])
        _end(conn, member_id)
        return cli_text.SKIPPED_TEXT
    # an empty message says nothing, and a bare word was for another question, for example about a reminder
    is_bare = text.strip() in {"", *confirm.YES, *confirm.NO} or state.command(text) == "done"
    if is_bare or asking.misses == 0:
        _put(conn, member_id, replace(asking, misses=asking.misses + (not is_bare), asked_at=now), None, now)
        return read.text
    if asking.mode == "round":
        left = _leave(conn, member_id, question, cli_text.LEFT_OUT_TEXT, now)
        return "\n".join([left, *_next(conn, member_id, now, question)])
    store.set_asking(conn, member_id, replace(asking, mode="stopped"))
    return cli_text.LEFT_OUT_TEXT


def _not_yes_or_no(conn: sqlite3.Connection, member_id: int, entry: Entry, asking: Asking, text: str, now: int) -> str:
    """A proposal waits for its yes. Only "Nein, Filou" changes it: the name that is there stays protected."""
    if text.strip() in confirm.YES | confirm.NO:  # to a question that was let go: put it again, it decides nothing
        return _confirm(conn, member_id, entry, now, answers=True)
    name = _corrected(entry.content, text, _today(now))
    own = store.member_of(conn, entry.id) == member_id
    no_name = name is not None and chat_facts.is_everyday(name.name, person=name.kind == "person")
    if name is not None and not no_name and all(e.id == entry.id for e in _same(conn, member_id, name, own, now)):
        return _replace(conn, member_id, entry, name, asking, text, now)
    if asking.misses == 0:
        _put(conn, member_id, replace(asking, misses=1, asked_at=now), entry.id, now)
        asked = cli_text.YES_OR_NO_TEXT.format(text=_question_text(conn, member_id, entry, now))
        topic = _topic_of(entry.content, own)
        if name is not None and no_name:
            sentence = cli_text.EXAMPLE_SENTENCES[topic].partition(",")[0].replace("…", name.name)
            return asked + cli_text.EVERYDAY_CORRECTION_TEXT.format(word=cli_text.quote(name.name), sentence=sentence)
        return asked if topic in _NO_NAMES else asked + cli_text.OTHER_NAME_TEXT
    lines = _stays(conn, member_id, asking, now)
    question = (asking.topic, asking.about)
    if asking.mode == "round":
        store.set_topic_state(conn, replace(_state(conn, member_id, question), asked=MOST, left_at=now))
    sibling = _sibling(conn, member_id, entry.id, asking.asked_at, now)
    if sibling is not None:
        lines.append(_confirm(conn, member_id, sibling, now, answers=True))
    elif asking.mode == "round":
        lines += _go_on(conn, member_id, question, now)
    else:
        store.set_asking(conn, member_id, replace(asking, mode="stopped", proposal=None))
    return "\n".join(lines)


def _corrected(content: Any, text: str, today: date) -> Fact | None:
    """The entry with the name from "Nein, Filou", read as strictly as the answer to the question."""
    m = _CORRECTED.fullmatch(text.strip())
    if m is None or not m["name"][0].isupper() or not isinstance(content, Fact) or content.kind == "circumstance":
        return None
    name = m["name"]
    topic = _topic_of(content, own=False)
    if topic == "address":
        read = chat_facts.answer_to("address", f"{name.rstrip(' .!')}, Musterstadt", today)
    else:
        read = chat_facts.answer_to("children" if topic == "relatives" else topic, name, today)
    if not isinstance(read, chat_facts.Found) or len(read.contents) != (2 if topic == "address" else 1):
        return None
    new = read.contents[0]
    if not isinstance(new, Fact):
        return None
    return replace(content, name=new.name, nicknames=new.nicknames, born_on=new.born_on or content.born_on)


def _replace(
    conn: sqlite3.Connection, member_id: int, entry: Entry, new: Fact, asking: Asking, typed: str, now: int
) -> str:
    """The other name instead of the proposal. The ones from the same message move behind it, see `_sibling`."""
    row = [entry]
    while (following := _sibling(conn, member_id, row[-1].id, asking.asked_at, now)) is not None:
        row.append(following)
    with memory._transaction(conn):
        number = _change(conn, member_id, entry, new, typed, now)
        for other in row[1:]:
            _change(conn, member_id, other, other.content, "", now)
    changed = _still_open(conn, member_id, number, now)
    if changed is None:
        raise EntryError
    return _confirm(conn, member_id, changed, now, answers=True)


def handle(wish: brain.Wish) -> str:
    """As `chat_facts.handle`."""
    return cli_text.HOW_TO_TELL_TEXT if wish.intent == "wissen eintragen" else cli_text.NOT_YET_TEXT


def ask_word(conn: sqlite3.Connection, member_id: int, question_open: bool, now: int) -> str | None:
    """As `chat_facts.ask_word`. So far only the one return of a question for the filter that was left out."""
    asking = store.asking(conn, member_id)
    if question_open or (asking is not None and _is_recent(asking, now)):
        return None
    if any(now - (s.returned_at or 0) < RETURN_AFTER for s in store.topic_states(conn)):
        return None
    for topic in FOR_FILTER:
        row = _state(conn, member_id, (topic, None))
        if row.closed not in (None, "skipped") or row.asked == 0 or row.returned_at is not None:
            continue
        if now - row.left_at < RETURN_AFTER:
            continue
        if _answers(conn, member_id, topic, [*_active(conn, member_id), *_proposed(conn, member_id, now)]):
            continue
        store.set_topic_state(conn, replace(row, closed="skipped", returned_at=now))
        _put(conn, member_id, Asking("single", topic, None, None, now, 0), None, now)
        return cli_text.RETURN_TEXTS[topic]
    return None


def stop_asking(conn: sqlite3.Connection, member_id: int, now: int | None) -> None:
    """As `chat_facts.stop_asking`. The question does not count as put: another talk has pushed it aside."""
    asking = store.asking(conn, member_id)
    if asking is None or asking.mode == "stopped":
        return
    if asking.mode == "round" and now is not None and _is_recent(asking, now):
        row = _state(conn, member_id, (asking.topic, asking.about))
        store.set_topic_state(conn, replace(row, asked=max(0, row.asked - 1)))
    store.set_asking(conn, member_id, replace(asking, mode="stopped", proposal=None))
