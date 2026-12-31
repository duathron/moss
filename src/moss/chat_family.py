"""The questions about the family and what the parents tell (part V9): everything that needs the memory.

`chat_facts` reads a text and knows no database. This file stores what was read, always as a proposal, and puts the
questions. `chat.py` calls it through the functions of the same names at the end of `chat_facts`.

- Nothing becomes active here. Every proposal ends in the short question of `confirm.ask`, and only `confirm.answer`,
  which this file never calls, acts on the yes.
- What to ask next is computed from the memory each time, there is no list with a counter. A question is settled by an
  active entry, by "keine" or by being left out. It counts as put (`_count`) only if the parent could answer and it ran
  out, was refused or got no fitting answer; after the second time moss leaves it out and says so.
- For ten minutes after moss has asked for a name or shown one, no short message goes to Claude: it may be the name the
  filter does not know yet. `_put` starts them, `_holds_back` decides, `hold` stands before Claude. How a question ends
  does not matter; only the yes to the last name lets longer messages go.
- Every question, and every hint that asks for a name, goes through `_put`, which ends a talk of `chat_plans`. These
  files import each other as modules only.
"""

import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any, Final, Literal

from moss import (
    brain,
    chat_facts,
    chat_known,
    chat_plans,
    cli_text,
    confirm,
    family,
    keep,
    leakcheck,
    local,
    memory,
    privacy,
    receipt,
    state,
    store,
)
from moss.memory import Entry, EntryError, Fact, Rhythm, Stock, Word
from moss.scheduler import TZ
from moss.store import Asking, Topic, TopicState
from moss.words import is_known

BASE: Final[tuple[Topic, ...]] = ("self", "partner", "children", "institutions", "animals", "address", "paper")
FOR_FILTER: Final[tuple[Topic, ...]] = ("animals", "address", "institutions")  # a gap there can let a name out
MOST: Final = 2  # times that a question is put and gets no answer
RETURN_AFTER: Final = 14 * 86400
_KINDS: Final = ("fact", "rhythm", "stock")  # what this part enters; a plan belongs to `chat_plans`
_NO_NAMES: Final[frozenset[Topic]] = frozenset({"paper", "food", "circumstances"})  # not about a name
_LET_GO: Final = 99  # in `misses` of a stopped question: the last name got its yes
_FEW_WORDS: Final = 3  # "und Wolke" is held back even then
_BETWEEN: Final = 10  # added to `misses` in a round: the proposal is about something else than the question
# About an entry, the question for the own name has another meaning: this parent wrote the version that is open.
# `Entry.created_by` stays the first author, other files go by it.
_WROTE: Final = ("self", "answered")
# In `asked_topic`, about a change of an entry: its yes takes a name out. Nobody can tell once the old entry is gone.
_TAKES_OUT: Final = ("partner", "answered")
_NOT_COUNTED_TEXT: Final = "Gut, {name} rechne ich nicht mit."
_PERSONAL: Final[frozenset[Topic]] = frozenset({"birthday", "shoe", "food"})  # about one person or animal
_NOUN_TOPICS: Final[dict[str, Topic]] = {
    "animal": "animals",
    "child": "children",
    "parent": "partner",
    "relative": "relatives",
    "other": "relatives",
    "institution": "institutions",
    "practice": "institutions",
    "place": "address",
    "elternteil": "partner",
    "papiermuell": "paper",
    "papiertonne": "paper",
    "vorrat": "food",
    "futter": "food",
}
_CORRECTED: Final = re.compile(r"nein(?:\s*[,.:;!–-]\s*|\s+)(?P<name>.+)", re.IGNORECASE | re.DOTALL)
_STARTS: Final = re.compile(r"\bab\b", re.IGNORECASE)
_REPORTS: Final = re.compile(r"\bmeldung\b", re.IGNORECASE)
_UNIT: Final = re.compile(r"\s*\([^()]*\)\Z")

_WORD_STATES: Final[tuple[memory.Status, ...]] = ("active", "rejected", "proposed")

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


def has_basic_questions(conn: sqlite3.Connection, member_id: int) -> bool:
    """Is one of the questions still open with which a parent begins?"""
    return any(topic in BASE for topic, _ in _open_questions(conn, member_id))


def knows_of(conn: sqlite3.Connection, member_id: int, topic: Topic) -> bool:
    """Is something stored that answers this question, as "institutions" or "children"?"""
    return bool(_answers(conn, member_id, topic, _active(conn, member_id)))


def _close(conn: sqlite3.Connection, member_id: int, question: Question, how: Any, now: int) -> None:
    store.set_topic_state(conn, replace(_state(conn, member_id, question), closed=how, left_at=now))


def _question(asking: Asking) -> Question:
    return asking.topic, asking.about if asking.mode == "round" and asking.topic in _PERSONAL else None


def _is_gone(question: Question) -> bool:
    """Was the question about somebody who is forgotten by now? Then it is over, and nothing is noted about it."""
    return question[0] in _PERSONAL and question[1] is None


def _count(conn: sqlite3.Connection, member_id: int, question: Question, at: int) -> int:
    """The question was put, and it ran out, was refused or got no fitting answer. How often by now."""
    row = _state(conn, member_id, question)
    if row.closed is None:
        store.set_topic_state(conn, replace(row, asked=row.asked + 1, left_at=at))
    return row.asked + 1


def _run_out(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """If the question of the round is older than ten minutes, it counts, and the round is over."""
    asking = _asking(conn, member_id, now)
    if asking is not None and asking.mode == "round" and not _is_recent(asking, now):
        if not _is_gone(_question(asking)):
            _count(conn, member_id, _question(asking), asking.asked_at)
        _end(conn, member_id, now)


def _give_up(conn: sqlite3.Connection, member_id: int, question: Question, now: int) -> list[str]:
    """Leave a question out that nobody answers, and say which. Not while the other parent has it open."""
    others = store.asking_others(conn, member_id)
    if question[0] != "self" and any(
        o.mode == "round" and _is_recent(o, now) and _question(o) == question for o in others
    ):
        store.set_topic_state(conn, replace(_state(conn, member_id, question), asked=MOST, left_at=now))
        return []
    lead = cli_text.LEFT_OUT_TEXTS[question[0]].format(name=cli_text.quote(_label(conn, member_id, question[1])))
    return [_leave(conn, member_id, question, lead, now)]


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
        lines += _give_up(conn, member_id, question, now)
    _end(conn, member_id, now)
    left = _open_questions(conn, member_id)
    if before is None or before[0] not in BASE:
        out = [topic for topic in BASE if _state(conn, member_id, (topic, None)).closed == "skipped"]
        if not out:
            return [*lines, cli_text.NO_MORE_TEXT]
        possible = cli_text.STILL_POSSIBLE_TEXT.format(sentence=cli_text.EXAMPLE_SENTENCES[out[0]])
        return [*lines, cli_text.NO_MORE_TEXT + _tell(conn, member_id, chat_facts.Hint(possible, out[0]), now)]
    skipped = any(_state(conn, member_id, (topic, None)).closed == "skipped" for topic in BASE)
    text = cli_text.ALL_ASKED_TEXT if skipped else cli_text.ALL_KNOWN_TEXT
    return [*lines, text + _more(left)]


def _more(left: list[Question]) -> str:
    if not left:
        return ""
    about = ", zum Beispiel zu Schuhgrößen" if any(topic == "shoe" for topic, _ in left) else ""
    count = "eine Frage" if len(left) == 1 else f"{len(left)} Fragen"
    return cli_text.MORE_TEXT.format(n=count, about=about)


def _ask(conn: sqlite3.Connection, member_id: int, question: Question, now: int, *, again: bool = False) -> str:
    """Put a question of the round. If a proposal waits that would answer it, moss asks about that one."""
    topic, about = question
    store.set_topic_state(conn, replace(_state(conn, member_id, question), left_at=now))
    waiting = [] if about is not None else _answers(conn, member_id, topic, _proposed(conn, member_id, now))
    if waiting:
        _put(
            conn,
            member_id,
            Asking("round", topic, _after_a_no(conn, member_id, waiting[0], now), waiting[0].id, now, 0),
            waiting[0].id,
            now,
        )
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


def _put(conn: sqlite3.Connection, member_id: int, asking: Asking | None, number: int | None, now: int) -> None:
    """The one place that puts a question: the last question of moss is the one that counts.

    `number`: the proposal that a yes would make valid. `asking`: None for a question about a word, which is no question
    about the family and starts no ten minutes.
    """
    chat_plans.end_talk(member_id)
    if asking is not None:
        store.set_asking(conn, member_id, asking)
    if number is not None and not confirm.ask(conn, member_id, "activate", now, entry_id=number):
        raise RuntimeError("nothing to ask about")
    if number is not None and asking is not None:  # the text of this question is the whole proposal
        memory.set_marker(conn, f"shown-{member_id}-{number}", _today(now).isoformat())


def _tell(conn: sqlite3.Connection, member_id: int, hint: chat_facts.Hint, now: int) -> str:
    """A reply without a question. If it asks for a name, the ten minutes start as after a question."""
    if hint.topic not in _NO_NAMES:
        asking = _asking(conn, member_id, now)
        if asking is not None and asking.mode != "stopped" and _holds_back(asking, now):
            new = replace(asking, asked_at=now)  # the open question stays
        else:
            new = Asking("stopped", hint.topic, None, None if asking is None else asking.proposal, now, 0)
        _put(conn, member_id, new, None, now)
    return hint.text


def _end(conn: sqlite3.Connection, member_id: int, now: int | None, *, let_go: bool = False) -> None:
    """Nothing is asked any more, and the ten minutes go on. `let_go`: the last name got its yes.

    The questions for the filter that the end of a round cuts off come back once, see `ask_word`.
    """
    asking = store.asking(conn, member_id)
    if asking is None:
        return
    if asking.mode == "round":
        at = asking.asked_at if now is None or not _is_recent(asking, now) else now
        for topic, about in _open_questions(conn, member_id):
            if topic in FOR_FILTER:
                store.set_topic_state(conn, replace(_state(conn, member_id, (topic, about)), left_at=at))
    misses = _LET_GO if let_go else asking.misses if asking.mode == "stopped" else 0
    asked_at = asking.asked_at if asking.mode != "single" or asking.topic not in _NO_NAMES else 0
    store.set_asking(
        conn, member_id, replace(asking, mode="stopped", proposal=None, about=None, asked_at=asked_at, misses=misses)
    )


def _asking(conn: sqlite3.Connection, member_id: int, now: int) -> Asking | None:
    """The last question. If the clock was set back, it counts as put now: recent, and for ten minutes at most."""
    asking = store.asking(conn, member_id)
    if asking is not None and asking.asked_at > now:
        asking = replace(asking, asked_at=now)
        store.set_asking(conn, member_id, asking)
    return asking


def _is_recent(asking: Asking, now: int) -> bool:
    return now - asking.asked_at <= confirm.TTL_SECONDS


def _is_let_go(asking: Asking | None) -> bool:
    """Was the last name of moss's questions confirmed, so that nothing is open?"""
    return asking is not None and asking.mode == "stopped" and asking.misses == _LET_GO


def _holds_back(asking: Asking | None, now: int, text: str = "") -> bool:
    """Can `text` be a name that the filter does not know? In a round every question counts."""
    if asking is None or not _is_recent(asking, now) or len(text) > chat_facts.MAX_SENTENCE:
        return False
    if _is_let_go(asking):
        return len(text.split()) <= _FEW_WORDS
    return asking.mode != "single" or asking.topic not in _NO_NAMES


def waits_for_a_name(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    asking = _asking(conn, member_id, now)
    return asking is not None and asking.topic not in _NO_NAMES and _holds_back(asking, now, text)


def hold(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, is_message: bool) -> str | None:
    """As `chat_facts.hold`. A message that the code reads by itself does not leave the device; a stored text can."""
    asking = _asking(conn, member_id, now)
    if asking is None or not _holds_back(asking, now, text):
        return None
    if not is_message:
        return _not_kept(conn, member_id, asking, now)
    code = brain.by_code(text, datetime.fromtimestamp(now, TZ))
    if brain.route(code) == "code":
        return None
    if code == brain.Ask("time"):
        return cli_text.NO_TIME_TEXT
    text = cli_text.STOPPED_TEXT.format(sentence=cli_text.EXAMPLE_SENTENCES[asking.topic])
    return _tell(conn, member_id, chat_facts.Hint(text, asking.topic), now)  # it asks for the name once more


def _not_kept(conn: sqlite3.Connection, member_id: int, asking: Asking, now: int) -> str:
    """Why a text for a plan was not stored, and when it works: trying again does not move that time.

    Only what is still open is named.
    """
    entry = _still_open(conn, member_id, asking.proposal, now)
    if asking.mode == "stopped" or (asking.mode == "single" and asking.proposal is not None and entry is None):
        return cli_text.NOT_KEPT_TEXT.format(time=_free_at(asking.asked_at))
    what = cli_text.WAITS_FOR_TEXTS[asking.topic]
    if entry is not None:
        numbers = cli_text.CONFIRM_TEXT.format(number=entry.id)
        what = cli_text.WAITS_FOR_YES_TEXT.format(name=cli_text.quote(memory.label(entry.content)), numbers=numbers)
    return cli_text.NOT_KEPT_WAITING_TEXT.format(what=what, time=_free_at(asking.asked_at))


def _free_at(asked_at: int) -> str:
    """The first full minute after the ten minutes."""
    after = asked_at + confirm.TTL_SECONDS + 60
    return f"{datetime.fromtimestamp(after - after % 60, TZ):%H:%M}"


def _confirm(
    conn: sqlite3.Connection, member_id: int, entry: Entry, now: int, *, answers: bool, was: Content | None = None
) -> str:
    """Ask for the yes. `answers`: the entry answers the open question, or follows one that did."""
    asking = _asking(conn, member_id, now)
    topic = _topic_of(entry.content, store.member_of(conn, entry.id) == member_id)
    link = _after_a_no(conn, member_id, entry, now)
    new = Asking("single", topic, link, entry.id, now, 0)
    if asking is not None and (_holds_back(asking, now) or asking.proposal == entry.id):
        if asking.mode == "round" and (answers or topic not in _NO_NAMES):
            personal = asking.topic in _PERSONAL
            between = (not answers or asking.misses >= _BETWEEN) if personal else topic != asking.topic
            about = asking.about if personal else link
            misses = _BETWEEN if between else 0
            new = replace(asking, proposal=entry.id, about=about, asked_at=now, misses=misses)
        elif asking.mode == "round":  # a rhythm in between: the question of the round stays as it is
            new = asking
        elif topic in _NO_NAMES and _holds_back(asking, now):  # the ten minutes since the name go on
            new = replace(asking, mode="stopped", proposal=entry.id, about=link)
    _put(conn, member_id, new, entry.id, now)
    return _question_text(conn, member_id, entry, now, was) + cli_text.RIGHT_TEXT


def _author(conn: sqlite3.Connection, entry: Entry) -> int | None:
    """Who wrote the version that is open now: the one `_change` has noted, else who told it first."""
    states = store.topic_states(conn)
    return next((s.member_id for s in states if (s.about, s.topic, s.closed) == (entry.id, *_WROTE)), entry.created_by)


def _is_theirs(conn: sqlite3.Connection, entry: Entry, member_id: int) -> bool:
    """Are these the words of the other parent? Who proposed a change of an active entry is not stored."""
    is_new = entry.status == "proposed" and entry.replaces is None
    return is_new and _author(conn, entry) not in (None, member_id)


def _names_going(old: Content, new: Content | None = None) -> list[str]:
    """The names and second names of `old`, or the word, that go with it. `new`: what stays or comes instead."""
    if isinstance(old, Word):
        return [old.word]
    if not isinstance(old, Fact) or old.kind == "circumstance":
        return []
    stay = () if new is None else _names_going(new)
    return [name for name in dict.fromkeys((old.name, *old.nicknames)) if name not in stay]


def _alters_the_filter(conn: sqlite3.Connection, member_id: int, entry: Entry) -> bool:
    """Is this a change of something the filter hides: the kind, a name or the birthday? Not of a shoe size."""
    old = None if entry.replaces is None else memory.entry(conn, member_id, entry.replaces)
    if old is None or not isinstance(old.content, Fact) or not isinstance(entry.content, Fact):
        return False
    hidden = {
        (c.kind, c.name, frozenset(c.nicknames), c.born_on)
        for c in (old.content, entry.content)
        if c.kind != "circumstance"
    }
    return len(hidden) > 1


def _question_text(conn: sqlite3.Connection, member_id: int, entry: Entry, now: int, was: Content | None = None) -> str:
    """What the yes would store, and what it would replace."""
    own = store.member_of(conn, entry.id) == member_id
    today = _today(now)
    text = chat_facts.describe(entry.content, health=entry.health, today=today, own=own)
    changed = None if entry.replaces is None else memory.entry(conn, member_id, entry.replaces)
    was = was if changed is None else changed.content
    if own and (me := store.person_of(conn, member_id)) not in (None, entry.id, entry.replaces):
        old = memory.entry(conn, member_id, me)  # the yes makes this parent somebody else
        was = was if old is None else old.content
    if _is_theirs(conn, entry, member_id):
        text = cli_text.FROM_OTHER_TEXT.format(text=text)
    if was is None or was == entry.content:
        return text
    text += cli_text.BEFORE_TEXT.format(text=chat_facts.describe_before(was, entry.content, today=today, own=own))
    if changed is None or not _alters_the_filter(conn, member_id, entry):
        return text
    return " ".join([text, cli_text.WORDS_AGAIN_TEXT, *_opened_text(_names_going(changed.content, entry.content))])


def _opened_text(names: list[str]) -> list[str]:
    """A name that goes can go to Claude again. moss does not look whether something else still hides it."""
    return [cli_text.OPENED_TEXT.format(names=", ".join(map(cli_text.quote, names)))] if names else []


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
    if not exact and isinstance(new, Fact):  # "Oma Erna", entered with this as the name
        exact = [e for e in known if _name_key(e.content) in _second_keys(new)]
    if exact or (isinstance(new, Fact) and new.kind != "person") or isinstance(new, Rhythm | Stock):
        return exact
    known = [e for e in known if _is_longer(_name_key(e.content), wanted) or _is_longer(wanted, _name_key(e.content))]
    # "Mia Sophie" with another birthday than Mia is another child
    born = new.born_on if isinstance(new, Fact) else None
    return [e for e in known if None in (born, e.content.born_on) or born == e.content.born_on]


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
        if new.called is not None:
            old = replace(old, name=new.called, nicknames=tuple(n for n in old.nicknames if n != new.called))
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
        second = tuple(n for n in dict.fromkeys(old.nicknames + new.nicknames) if n != longer.name)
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
    is_said = _REPORTS.search(typed) is not None or (new.unit == "week" and new.lead_days != chat_facts.WEEKLY_LEAD)
    if new.unit == old.unit and not is_said:
        # told in the evening itself only as long as that evening is said: on the day it is fetched would be too late
        new = replace(new, at=old.at, lead_days=old.lead_days or new.lead_days)
    if (new.unit, new.every) == (old.unit, old.every) and _STARTS.search(typed) is None:
        same_day = new.first_on.weekday() == old.first_on.weekday()
        if same_day if new.unit == "week" else new.first_on.day == old.first_on.day:
            new = replace(new, first_on=old.first_on)
    return replace(new, text=old.text)


def _is_health(conn: sqlite3.Connection, content: Content, typed: str) -> bool:
    practices = [family.translated(name) for name in memory.names(conn) if name.kind == "practice"]
    # behind the word lists the small model on the device, as for every new text of a parent
    return chat_facts.is_health_entry(
        content, typed, lambda text: privacy.is_health(text, practices) or local.here().is_yes(text)
    )


def _change(conn: sqlite3.Connection, member_id: int, old: Entry, content: Content, typed: str, now: int) -> int:
    health = _is_health(conn, content, typed)
    change = partial(memory.propose_change, conn, member_id, old.id, content, health=health, now=now)
    number = store.carry_over(conn, old.id, change)
    if old.status == "proposed" and old.replaces is None and content != old.content:  # now it is what this parent wrote
        for state in store.topic_states(conn):
            if (state.about, state.topic) == (number, "self"):
                store.set_topic_state(conn, replace(state, closed=None))
        store.set_topic_state(conn, TopicState("self", number, member_id, "answered", 0, now, None))
    base = old if old.replaces is None else memory.entry(conn, member_id, old.replaces)
    if base is not None and base.status == "active":
        how = _TAKES_OUT[1] if _names_going(base.content, content) else None
        store.set_topic_state(conn, TopicState("partner", number, None, how, 0, now, None))
    return number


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
            if isinstance(old, chat_facts.Hint):
                lines.append(_tell(conn, member_id, old, now))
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
) -> Entry | chat_facts.Hint | None:
    """The one entry that `new` changes, None for something new, or what moss says instead."""
    if isinstance(new, chat_facts.Detail) and new.name is None:
        whose = None if about is None else memory.entry(conn, member_id, about)
        return whose or chat_facts._sentence_hint("person")
    found = _same(conn, member_id, new, own, now)
    if own:
        if any(store.member_of(conn, e.id) not in (None, member_id) for e in found):
            sentence = cli_text.EXAMPLE_SENTENCES["self"]
            text = cli_text.TAKEN_TEXT.format(name=cli_text.quote(memory.label(new)), sentence=sentence)
            return chat_facts.Hint(text, "self")
        if not found:  # a new name of the same person
            entries = [*_proposed(conn, member_id, now), *_active(conn, member_id)]
            return next((e for e in entries if store.member_of(conn, e.id) == member_id), None)
    if len(found) > 1:
        return chat_facts.Hint(cli_text.SEVERAL_TEXT.format(names=_quoted(found)), "children")
    if not found and isinstance(new, chat_facts.Detail):
        return _not_a_person(conn, member_id, new, now)
    return found[0] if found else None


def _not_a_person(
    conn: sqlite3.Connection, member_id: int, new: chat_facts.Detail, now: int
) -> Entry | chat_facts.Hint:
    """ "Filou hat am 3.4.2020 Geburtstag" about an animal: an animal can have a birthday, but no shoes."""
    wanted = _key(new.name or "")
    known = [e for e in [*_proposed(conn, member_id, now), *_active(conn, member_id)] if isinstance(e.content, Fact)]
    for entry in known:
        if entry.content.kind not in ("person", "circumstance") and wanted in {
            _name_key(entry.content),
            *_second_keys(entry.content),
        }:
            if entry.content.kind == "animal" and (new.born_on or new.called) and new.measured_on is None:
                return entry
            text = _question_text(conn, member_id, entry, now)
            return chat_facts.Hint(cli_text.OTHER_KIND_TEXT.format(text=text), "children")
    text = cli_text.NOBODY_TEXT.format(name=cli_text.quote(new.name or ""), typed=new.name)
    return chat_facts.Hint(text, "children")


_A_COMPOUND: Final = re.compile(r"\b(?:ü|ue)berraschungs\w+", re.IGNORECASE)  # "Überraschungseier": no secret


def _refused_as_private(read: chat_facts.Found | chat_facts.Hint, typed: str) -> str | None:
    """Both parents always read what comes regularly and what is counted. If the message says that it is private,
    nothing is stored, and no example is shown either: that one would no longer say so."""
    if not chat_plans.is_to_keep(_A_COMPOUND.sub("", typed)):
        return None
    found = read.contents if isinstance(read, chat_facts.Found) else ()
    topic = read.topic if isinstance(read, chat_facts.Hint) else None
    if topic == "food" or any(isinstance(one, Stock) for one in found):
        return chat_plans.NOT_ONLY_FOR_YOU.format(what="einem Vorrat, und den")
    if topic == "paper" or any(isinstance(one, Rhythm) for one in found):
        return chat_plans.NOT_ONLY_FOR_YOU.format(what="etwas Regelmäßigem, und das")
    return None


def _enter(
    conn: sqlite3.Connection, member_id: int, found: chat_facts.Found, typed: str, now: int, asking: Asking | None
) -> str:
    """Store what was told and ask about the first of it. `asking`: the question it answers, if it does."""
    about = None if asking is None else _question(asking)[1]
    if (refused := _refused_as_private(found, typed)) is not None:
        return refused
    if asking is not None and asking.topic == "food":
        found = chat_facts.Found(tuple(_for_animal(c, _label(conn, member_id, about)) for c in found.contents))
    try:
        numbers, lines, all_known = _store(conn, member_id, found, typed, now, about)
    except EntryError:
        return _tell(conn, member_id, chat_facts._sentence_hint("any"), now)
    for number, was in numbers.items():
        entry = _still_open(conn, member_id, number, now)
        if entry is not None:
            return "\n".join([*lines, _confirm(conn, member_id, entry, now, answers=asking is not None, was=was)])
    if asking is not None and asking.mode == "round" and all_known:
        lines += _go_on(conn, member_id, _question(asking), now)
    return "\n".join(lines)


def enter_beside(
    conn: sqlite3.Connection, member_id: int, found: chat_facts.Found, typed: str, now: int
) -> tuple[int, ...]:
    """Propose what a longer message told beside something else. `ask_beside` asks about it later. Nothing if it is
    private or cannot be stored: then the message goes on as it is."""
    if _refused_as_private(found, typed) is not None:
        return ()
    try:
        numbers, _, _ = _store(conn, member_id, found, typed, now, None)
    except EntryError:
        return ()
    return tuple(numbers)


def ask_beside(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The question about it below another text. It is no question of a round, so the talk about a plan goes on."""
    entry = _still_open(conn, member_id, number, now)
    if entry is None or not confirm.ask(conn, member_id, "activate", now, entry_id=number):
        return None
    memory.set_marker(conn, f"shown-{member_id}-{number}", _today(now).isoformat())
    return _question_text(conn, member_id, entry, now) + cli_text.RIGHT_TEXT


def missing_parent(conn: sqlite3.Connection, member_id: int) -> Literal["self", "partner"] | None:
    """Which question about the parents has no answer yet, so that a present for one of them could be missed. None: two
    are known, or this one and that there is no other."""
    parents = [
        entry.id
        for entry in memory.entries(conn, member_id, "fact", "active")
        if isinstance(entry.content, Fact) and entry.content.role == "parent"
    ]
    if len(parents) > 1:
        return None
    if not parents or store.member_of(conn, parents[0]) != member_id:
        return "self"
    return None if _state(conn, member_id, ("partner", None)).closed == "none" else "partner"


def ask_for_a_parent(conn: sqlite3.Connection, member_id: int, topic: Topic, now: int) -> str:
    """Put this one question, outside of a round. If a proposal waits that would answer it, moss asks about that one."""
    waiting = _answers(conn, member_id, topic, _proposed(conn, member_id, now))
    if waiting:
        return _confirm(conn, member_id, waiting[0], now, answers=True)
    _put(conn, member_id, Asking("single", topic, None, None, now, 0), None, now)
    return cli_text.QUESTION_TEXTS[topic]


def was_asked_for(conn: sqlite3.Connection, member_id: int, topic: Topic) -> bool:
    """Was the last question of moss about the family this one?"""
    asking = store.asking(conn, member_id)
    return asking is not None and asking.topic == topic


def names_are_known(conn: sqlite3.Connection, member_id: int) -> None:
    """The parents are known and moss goes on with a plan: a short message is no name any more, but may answer it."""
    asking = store.asking(conn, member_id)
    if asking is not None:
        store.set_asking(conn, member_id, replace(asking, mode="stopped", proposal=None, about=None, asked_at=0))


def tell_rule(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    """Store a circumstance that is a rule, and ask for the yes. One that is known already becomes a rule at once."""
    found = chat_facts._circumstance(text)
    hint = replace(chat_facts._sentence_hint("note"), text=cli_text.RULE_HINT_TEXT)
    if isinstance(found, chat_facts.Hint):
        return _tell(conn, member_id, hint, now)
    try:
        with memory._transaction(conn):
            numbers, _, _ = _store(conn, member_id, found, text, now, None)
            [entry] = _same(conn, member_id, found.contents[0], False, now)
            memory.set_marker(conn, f"rule-{entry.id}", "1")
    except EntryError:
        return _tell(conn, member_id, hint, now)
    if entry.id not in numbers:
        return cli_text.RULE_KNOWN_TEXT
    _confirm(conn, member_id, entry, now, answers=False)
    note = cli_text.NEVER_SENT_NOTE if entry.health else ""
    return cli_text.NEW_RULE_TEXT.format(text=cli_text.quote(memory.label(entry.content)), note=note)


def _for_animal(content: Any, name: str) -> Any:
    """ "40 Dosen, 2 am Tag" does not say whose food it is, and two animals must not share one stock."""
    if not isinstance(content, Stock) or not content.label.startswith("Futter") or not name:
        return content
    label = content.label.replace("Futter", f"Futter für {name}", 1)
    return replace(content, label=label) if len(label) <= chat_facts.MAX_NAME else content


# ---- the way on --------------------------------------------------------------------------------------------------


def _sibling(conn: sqlite3.Connection, member_id: int, before: Entry, now: int) -> Entry | None:
    """The next proposal from the same message: stored together, so with the next number and at the same time.

    And by the same parent. Who proposed a change of an active entry is not stored, so there the time decides alone.
    """
    entry = _still_open(conn, member_id, before.id + 1, now)
    if entry is None or entry.created_at != before.created_at:
        return None
    is_change = entry.replaces is not None or before.replaces is not None
    return entry if is_change or _author(conn, entry) == _author(conn, before) else None


def _after_a_no(conn: sqlite3.Connection, member_id: int, entry: Entry, now: int) -> int | None:
    """What a no to `entry` leads to. Decided while it is there: the no deletes it, and then nobody can tell.

    The next one of the message, or the person whose name was to become longer: it can be somebody else.
    """
    sibling = _sibling(conn, member_id, entry, now)
    if sibling is not None:
        return sibling.id
    old = None if entry.replaces is None else memory.entry(conn, member_id, entry.replaces)
    return old.id if old is not None and _can_be_somebody_else(old, memory.label(entry.content)) else None


def _can_be_somebody_else(old: Entry, name: str) -> bool:
    """Is `name` a longer form of the name of this person, who is no parent?"""
    if old.status != "active" or not isinstance(old.content, Fact) or old.content.role in (None, "parent"):
        return False
    return _is_longer(_key(name), _name_key(old.content))


def _somebody_else(conn: sqlite3.Connection, member_id: int, old: Entry, name: str, now: int) -> str:
    """After the no to "Mia Sophie" instead of "Mia": the name may belong to a second child."""
    if not isinstance(old.content, Fact):
        raise TypeError("no person")
    new = Fact("person", name, role=old.content.role)
    health = _is_health(conn, new, name)
    number = memory.propose(conn, new, health=health, created_by=member_id, private=False, now=now)
    entry = _still_open(conn, member_id, number, now)
    if entry is None:
        raise EntryError
    return cli_text.SOMEBODY_ELSE_TEXT + _confirm(conn, member_id, entry, now, answers=True)


def _go_on(
    conn: sqlite3.Connection, member_id: int, question: Question, now: int, *, refused: bool = False
) -> list[str]:
    """The round after an answer: the next question, or the same one once more if it is still open."""
    if question not in _open_questions(conn, member_id):
        return _next(conn, member_id, now, question)
    if _count(conn, member_id, question, now) < MOST:
        return [_ask(conn, member_id, question, now, again=refused)]
    return [*_give_up(conn, member_id, question, now), *_next(conn, member_id, now, question)]


def _return_to(conn: sqlite3.Connection, member_id: int, question: Question, now: int) -> list[str]:
    """Something else came in between: moss comes back to its question, which had no answer yet."""
    if question in _open_questions(conn, member_id):
        return [_ask(conn, member_id, question, now)]
    return _next(conn, member_id, now, question)


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """As `chat_facts.after`."""
    if answered.outcome == "forgotten":
        return _after_forgetting(conn, member_id, now)
    asking, number = _asking(conn, member_id, now), answered.entry_id
    more = _after_answer(conn, member_id, answered, now)
    if answered.outcome != "activated" or number is None:
        return more
    for row in store.topic_states(conn):
        if (row.about, row.topic, row.closed) == (number, *_TAKES_OUT):
            _tell(conn, member_id, chat_facts.Hint("", "animals"), now)  # the old name is open from now on
            if asking is None or asking.proposal != number or not _is_recent(asking, now):
                return cli_text.OLD_NAME_TEXT if more is None else f"{cli_text.OLD_NAME_TEXT}\n{more}"
    return more


def _after_answer(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    asking, number = _asking(conn, member_id, now), answered.entry_id
    if number is None or answered.action != "activate":
        return None
    if answered.about == "word":
        return _after_word(conn, member_id, answered, now)
    is_asked = asking is not None and asking.proposal == number
    if answered.outcome == "entry_expired":
        entry = _still_open(conn, member_id, number, now)
        return None if entry is None else _confirm(conn, member_id, entry, now, answers=is_asked)
    if asking is None or not is_asked or answered.outcome not in ("activated", "rejected", "not_open"):
        return None  # not open: the other parent was faster, and moss goes on
    if not _is_recent(asking, now):
        return None
    question, is_between = _question(asking), asking.mode == "round" and asking.misses >= _BETWEEN
    if question[0] == "food" and question[1] is not None and answered.outcome == "activated" and not is_between:
        _close(conn, member_id, question, "answered", now)
    entry = memory.entry(conn, member_id, number)  # None after a nein
    own = store.member_of(conn, number) == member_id
    named = answered.outcome == "activated" and entry is not None and _topic_of(entry.content, own) not in _NO_NAMES
    if asking.mode != "round":
        _end(conn, member_id, now, let_go=named)
    link = None if question[1] is not None else asking.about
    if entry is not None:
        sibling = _sibling(conn, member_id, entry, now)
    else:
        sibling = _still_open(conn, member_id, link, now)
        # active too: the next one of the message (a higher number), if the other parent has confirmed it meanwhile
        old = None if link is None or link > number else memory.entry(conn, member_id, link)
        if old is not None and answered.refused is not None and _can_be_somebody_else(old, answered.refused):
            return _somebody_else(conn, member_id, old, answered.refused, now)
    if sibling is not None:
        return _confirm(conn, member_id, sibling, now, answers=True)
    if asking.mode == "round":
        refused = answered.outcome == "rejected"
        if is_between:
            lines = _return_to(conn, member_id, question, now)
        else:
            lines = _go_on(conn, member_id, question, now, refused=refused)
        left = store.asking(conn, member_id)
        if named and left is not None and left.mode == "stopped":
            _end(conn, member_id, now, let_go=True)
        return "\n".join(lines)
    return None


def _after_forgetting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """The ten minutes begin again if they run: only now the filter does not know the name any more.

    A question whose person is gone is over, and so is a question about a proposal that is gone. The round goes on.
    """
    asking = _asking(conn, member_id, now)
    if asking is None or not _holds_back(asking, now):
        return None
    asking = replace(asking, asked_at=now)
    store.set_asking(conn, member_id, asking)
    if asking.mode == "stopped" or _still_open(conn, member_id, asking.proposal, now) is not None:
        return None
    if asking.mode == "single":
        _end(conn, member_id, now)
        return None
    return "\n".join(_return_to(conn, member_id, _question(asking), now))


def _for_the_order(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Asking | None:
    """An order waits until moss knows both parents, for days if need be. So a message that is nothing but a name still
    answers the question for it."""
    if keep.waiting_order(conn, member_id) is None or chat_facts._names_somebody(text) != "name":
        return None
    asked, topic = store.asking(conn, member_id), missing_parent(conn, member_id)
    if asked is None or topic is None or asked.topic != topic:
        return None
    read = chat_facts.answer_to(topic, text, _today(now))
    return replace(asked, mode="single", proposal=None, asked_at=now) if isinstance(read, chat_facts.Found) else None


# ---- a message ---------------------------------------------------------------------------------------------------


def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """As `chat_facts.claim`."""
    _run_out(conn, member_id, now)
    command = chat_facts.command(text)
    if command in ("hello", "questions"):
        return _begin(conn, member_id, now, hello=command == "hello")
    if command in ("skip", "end"):
        return _skip(conn, member_id, now) if command == "skip" else _stop(conn, member_id, now)
    if command is not None:
        return _was_useful(conn, member_id, command == "useful")
    asked, wish = chat_facts.knows(text), chat_facts.forget_wish(text)
    behind = chat_facts.behind_command(text)
    if behind is not None and chat_known.is_shown(conn, member_id, behind[1]):  # "Vergiss Bei uns springt niemand ein"
        asked = chat_facts.Knows(behind[1]) if behind[0] == "show" else None
        wish = chat_facts.ForgetWish(name=behind[1]) if behind[0] == "forget" else None
    if asked is not None:
        if asked.is_family:
            return chat_known.family(conn, member_id, now)
        return chat_known.show(conn, member_id, asked.about, now)
    if wish is not None:
        hint = wish if isinstance(wish, chat_facts.Hint) else chat_known.ask_to_forget(conn, member_id, wish, now)
        return _tell(conn, member_id, hint, now)
    asking = _asking(conn, member_id, now)
    if not _holds_back(asking, now, text):
        asking = _for_the_order(conn, member_id, text, now)
    today, half = _today(now), _halves.pop(member_id, None) if _asks_on(conn, member_id, now) else None
    pending = None if asking is None else _still_open(conn, member_id, asking.proposal, now)
    read = _from_tonight(chat_facts.sentence(text, today), text, now)
    if half is not None and not isinstance(read, chat_facts.Found):
        if (made := chat_facts.completed(half.part, text, today)) is not None:
            return _enter(conn, member_id, made, f"{half.part.thing}: {text}", now, None)
        if chat_facts.does_not_know(text):
            return _keep_as_thought(conn, member_id, half, now)
    if isinstance(read, chat_facts.Hint) and read.part is not None and _is_somebody(conn, member_id, read.part.thing):
        if read.part.asks_who:
            return chat_known.show(conn, member_id, read.part.thing, now)
        read = None  # "Ben ist alle"
    if read is not None:
        if asking is not None and asking.mode != "stopped" and pending is None:
            fits = chat_facts.answer_to(asking.topic, text, today)
            if isinstance(fits, chat_facts.Found) and (
                isinstance(read, chat_facts.Hint) or fits.contents == read.contents
            ):
                return _enter(conn, member_id, fits, text, now, asking)
        if isinstance(read, chat_facts.Hint):
            if (refused := _refused_as_private(read, text)) is not None:
                return refused
            if read.part is not None:
                return _ask_on(conn, member_id, read, read.part, text, now)
            return _tell(conn, member_id, read, now)
        return _enter(conn, member_id, read, text, now, None)
    if asking is None or asking.mode == "stopped":
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    if pending is None and asking.topic not in _PERSONAL and text in confirm.YES | confirm.NO:
        following = _still_open(conn, member_id, asking.about, now)
        if following is not None:  # the other parent was faster with the one before it
            return _confirm(conn, member_id, following, now, answers=True)
    if pending is not None:
        return _not_yes_or_no(conn, member_id, pending, asking, text, now)
    if asking.mode == "single" and asking.proposal is not None:
        return None
    return _answer(conn, member_id, asking, text, now)


@dataclass(frozen=True, repr=False)
class _Half:
    """A supply for which moss has just asked what is missing. Only in memory: after a restart it is told again."""

    part: chat_facts.Part
    said: str
    asked_at: int


_halves: dict[int, _Half] = {}


def _asks_on(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Is the question about the rest of a supply still the last thing that moss has written?"""
    half = _halves.get(member_id)
    if half is None or not 0 <= now - half.asked_at <= confirm.TTL_SECONDS:
        return False
    last = receipt.last_text(conn, member_id, now)
    return half.asked_at == now or (last is not None and last.at == half.asked_at)


def _stock_of(conn: sqlite3.Connection, member_id: int, thing: str) -> Stock | None:
    found = (e.content for e in _active(conn, member_id) if isinstance(e.content, Stock))
    return next((stock for stock in found if _name_key(stock) == _key(thing)), None)


def _is_somebody(conn: sqlite3.Connection, member_id: int, thing: str) -> bool:
    facts = [e.content for e in _active(conn, member_id) if isinstance(e.content, Fact)]
    named = {key for f in facts if f.kind in ("person", "animal") for key in (_name_key(f), *_second_keys(f))}
    return _key(thing) in named


def _ask_on(
    conn: sqlite3.Connection, member_id: int, hint: chat_facts.Hint, part: chat_facts.Part, text: str, now: int
) -> str:
    """A supply of which something is missing: the use per day that is stored, or a question. Or who somebody is."""
    if part.asks_who:
        _halves[member_id] = _Half(part, text, now)
        return _tell(conn, member_id, hint, now)
    stored = _stock_of(conn, member_id, part.thing)
    if part.amount is None and part.use is None:
        return _tell(conn, member_id, chat_facts.short_hint(part.thing, is_stored=stored is not None), now)
    if part.use is None and stored is not None:
        if (made := chat_facts.with_known_use(part, stored, _today(now))) is not None:
            return _enter(conn, member_id, made, text, now, None)
    _halves[member_id] = _Half(part, text, now)
    return _tell(conn, member_id, hint, now)


def _keep_as_thought(conn: sqlite3.Connection, member_id: int, half: _Half, now: int) -> str:
    """Without the number moss cannot count, but the sentence must not be lost."""
    from moss import chat_over  # here, not above: `chat_over` itself imports `chat_facts`

    offer = chat_over.offer(conn, member_id, half.said, now, "asked")
    return "\n".join(filter(None, (_NOT_COUNTED_TEXT.format(name=cli_text.quote(half.part.thing)), offer)))


def _from_tonight(
    read: chat_facts.Found | chat_facts.Hint | None, text: str, now: int
) -> chat_facts.Found | chat_facts.Hint | None:
    """What goes out every Wednesday evening, told on a Wednesday morning, goes out today for the first time."""
    here = datetime.fromtimestamp(now, TZ)
    if not isinstance(read, chat_facts.Found) or not isinstance(rhythm := read.contents[0], Rhythm):
        return read
    is_tonight = rhythm.lead_days == 0 and rhythm.at is not None and here.time() < rhythm.at
    if not is_tonight or (rhythm.unit, rhythm.every) != ("week", 1) or _STARTS.search(text) is not None:
        return read
    if rhythm.first_on - here.date() != timedelta(days=7):
        return read
    return replace(read, contents=(replace(rhythm, first_on=here.date()), *read.contents[1:]))


def _was_useful(conn: sqlite3.Connection, member_id: int, useful: bool) -> str:
    """The answer to the last line of the weekly briefing: 1 or 0 for its week, without the person. One 1 wins.

    The week is the one of the last Sunday up to the day of the briefing, which is caught up on Monday if need be.
    """
    sent = memory.marker(conn, f"weekly-{member_id}")
    if sent is None:
        return cli_text.NO_BRIEFING_YET_TEXT
    day = date.fromisoformat(sent)
    year, week, _ = (day - timedelta(days=day.isoweekday() % 7)).isocalendar()
    key = f"success-{year:04}-{week:02}"
    if useful or memory.marker(conn, key) is None:
        memory.set_marker(conn, key, "1" if useful else "0")
    return cli_text.USEFUL_THANKS_TEXT


def _begin(conn: sqlite3.Connection, member_id: int, now: int, *, hello: bool) -> str:
    if not hello:
        return "\n".join(_next(conn, member_id, now, None))
    left = _open_questions(conn, member_id)
    if any(topic in BASE for topic, _ in left):
        return "\n".join([cli_text.HELLO_TEXT, *_next(conn, member_id, now, None)])
    return cli_text.HELLO_TEXT + _more(left)


def _skip(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    asking = _asking(conn, member_id, now)
    if asking is None or asking.mode == "stopped" or not _is_recent(asking, now):
        return cli_text.NO_QUESTION_TEXT
    lead = " ".join([cli_text.SKIPPED_TEXT, *_stays(conn, member_id, asking, now)])
    question = _question(asking)
    if asking.mode == "single":
        if asking.proposal is None:  # the question that came back
            _close(conn, member_id, question, "skipped", now)
        _end(conn, member_id, now)
        return lead
    if _is_gone(question):
        return "\n".join([lead, *_next(conn, member_id, now, question)])
    return "\n".join([_leave(conn, member_id, question, lead, now), *_next(conn, member_id, now, question)])


def _stop(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    asking = _asking(conn, member_id, now)
    if asking is None or asking.mode == "stopped" or not _is_recent(asking, now):
        return cli_text.NO_QUESTION_TEXT
    stays = _stays(conn, member_id, asking, now)
    _end(conn, member_id, now)
    return "\n".join([*stays, cli_text.ENDED_TEXT])


def _stays(conn: sqlite3.Connection, member_id: int, asking: Asking, now: int) -> list[str]:
    entry = _still_open(conn, member_id, asking.proposal, now)
    if entry is None:
        return []
    return [cli_text.STAYS_PROPOSED_TEXT.format(name=cli_text.quote(memory.label(entry.content)), number=entry.id)]


def _answer(conn: sqlite3.Connection, member_id: int, asking: Asking, text: str, now: int) -> str:
    """The message is no sentence and no command, and a question is open: it is the answer, or it does not fit."""
    question = _question(asking)
    if asking.mode == "round" and _is_gone(question):  # the other parent has forgotten that person meanwhile
        return "\n".join(_next(conn, member_id, now, question))
    read = chat_facts.answer_to(asking.topic, text, _today(now))
    if read == "none" and not _is_none_of(asking.topic, text):
        read = chat_facts.Hint(cli_text.ANSWER_HINTS[asking.topic], asking.topic)
    if isinstance(read, chat_facts.Found):
        return _enter(conn, member_id, read, text, now, asking)
    if read == "none":
        _close(conn, member_id, question, "none", now)
        if asking.mode == "round":
            return "\n".join([cli_text.SKIPPED_TEXT, *_next(conn, member_id, now, question)])
        _end(conn, member_id, now)
        return cli_text.SKIPPED_TEXT
    # an empty message says nothing, and a bare word was for another question, for example about a reminder
    is_bare = text.strip() in {"", *confirm.YES, *confirm.NO} or state.command(text) == "done"
    misses = asking.misses if asking.proposal is None else 0  # they were about a proposal that is gone by now
    if is_bare or misses == 0:
        new = replace(asking, proposal=None, misses=misses + (not is_bare), asked_at=now)
        _put(conn, member_id, new, None, now)
        return read.text
    left = _give_up(conn, member_id, question, now)
    if asking.mode == "round":
        return "\n".join([*left, *_next(conn, member_id, now, question)])
    _end(conn, member_id, now)
    return "\n".join(left) or cli_text.SKIPPED_TEXT


def _is_none_of(topic: Topic, text: str) -> bool:
    """ "Keine Kita" is no answer to the question about animals."""
    keys = [chat_facts._key(word) for word in re.findall(r"\w+", text)]
    named = {_NOUN_TOPICS.get(chat_facts._group(key) or key) for key in keys} - {None}
    return not named or topic in named


def _not_yes_or_no(conn: sqlite3.Connection, member_id: int, entry: Entry, asking: Asking, text: str, now: int) -> str:
    """A proposal waits for its yes. Only "Nein, Filou" changes it: the name that is there stays protected."""
    if text.strip() in confirm.YES | confirm.NO:  # to a question that was let go: put it again, it decides nothing
        return _confirm(conn, member_id, entry, now, answers=True)
    # what the other parent has told gets a yes or a no, but no other name: it would stand there as told by that one
    theirs = _is_theirs(conn, entry, member_id)
    name = None if theirs else _corrected(entry.content, text, _today(now))
    own = store.member_of(conn, entry.id) == member_id
    no_name = name is not None and chat_facts.is_everyday(name.name, person=name.kind == "person")
    if name is not None and not no_name and all(e.id == entry.id for e in _same(conn, member_id, name, own, now)):
        return _replace(conn, member_id, entry, name, asking, text, now)
    if asking.misses in (0, _BETWEEN):
        _put(conn, member_id, replace(asking, misses=asking.misses + 1, asked_at=now), entry.id, now)
        asked = cli_text.YES_OR_NO_TEXT.format(text=_question_text(conn, member_id, entry, now))
        topic = _topic_of(entry.content, own)
        if name is not None and no_name:
            sentence = cli_text.EXAMPLE_SENTENCES[topic].partition(",")[0].replace("…", name.name)
            return asked + cli_text.EVERYDAY_CORRECTION_TEXT.format(word=cli_text.quote(name.name), sentence=sentence)
        return asked if theirs or topic in _NO_NAMES else asked + cli_text.OTHER_NAME_TEXT
    lines = _stays(conn, member_id, asking, now)
    question, is_between = _question(asking), asking.misses >= _BETWEEN
    if asking.mode == "round" and not is_between and question in _open_questions(conn, member_id):
        _give_up(conn, member_id, question, now)  # without its line: the proposal stays, and moss has said so
    sibling = _sibling(conn, member_id, entry, now)
    if sibling is not None:
        lines.append(_confirm(conn, member_id, sibling, now, answers=True))
    elif asking.mode == "round":
        lines += _return_to(conn, member_id, question, now) if is_between else _next(conn, member_id, now, question)
    else:
        _end(conn, member_id, now)
    return "\n".join(lines)


def is_asking(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Does moss take the next message for a name, or for the yes to one?"""
    asking = _asking(conn, member_id, now)
    return asking is not None and asking.mode != "stopped" and _holds_back(asking, now)


def ask_for_the_yes(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """Put the open "Richtig?" once more, without counting it. None: no proposal waits for its yes."""
    asking = _asking(conn, member_id, now)
    entry = None if asking is None else _still_open(conn, member_id, asking.proposal, now)
    if asking is None or entry is None:
        return None
    _put(conn, member_id, replace(asking, asked_at=now), entry.id, now)
    return cli_text.YES_OR_NO_TEXT.format(text=_question_text(conn, member_id, entry, now))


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
    while (following := _sibling(conn, member_id, row[-1], now)) is not None:
        row.append(following)
    with memory._transaction(conn):
        number = _change(conn, member_id, entry, new, typed, now)
        for other in row[1:]:
            _change(conn, member_id, other, other.content, "", now)
    changed = _still_open(conn, member_id, number, now)
    if changed is None:
        raise EntryError
    return _confirm(conn, member_id, changed, now, answers=True)


def runs_out(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, *, is_told: bool
) -> tuple[str, tuple[str, ...]] | None:
    """As `chat_facts.runs_out`. `is_told`: Claude says that there is something to remember. Without that it has to be a
    thing that families use up, or one that moss counts already: "der Parkplatz wird knapp"."""
    from moss import chat_over  # here, not above: `chat_over` itself imports `chat_facts`

    short = chat_facts.runs_short(text)
    if short is None or _is_somebody(conn, member_id, short.name):
        return None
    is_stored = _stock_of(conn, member_id, short.name) is not None
    if not is_told and not (short.is_plain and (is_stored or chat_over.is_used_up(short.name))):
        return None
    hint = chat_facts.short_hint(short.name, is_stored=is_stored)
    return _refused_as_private(hint, text) or _tell(conn, member_id, hint, now), short.rest


def handle(conn: sqlite3.Connection, member_id: int, text: str, now: int, wish: brain.Wish) -> str:
    """As `chat_facts.handle`."""
    if wish.intent == "wissen eintragen":
        if (short := runs_out(conn, member_id, text, now, is_told=True)) is not None:
            from moss import chat_over  # here, not above: `chat_over` itself imports `chat_facts`

            return "\n".join(filter(None, (short[0], chat_over.once_more(short[1]))))
        return _tell(conn, member_id, chat_facts.how_to_tell(), now)
    if wish.intent == "wissen zeigen":
        return chat_known.show(conn, member_id, wish.text, now)
    return _tell(conn, member_id, chat_known.name_command(conn, member_id, wish.text, now), now)


def ask_word(
    conn: sqlite3.Connection, member_id: int, words: Sequence[str], question_open: bool, now: int, text: str
) -> str | None:
    """As `chat_facts.ask_word`. Without a word to ask about: the one return of a question that was left out."""
    asking = _asking(conn, member_id, now)
    is_quiet = asking is None or not _is_recent(asking, now)
    if question_open or not (is_quiet or _is_let_go(asking)):
        return None
    candidates = family.can_be_ordinary(conn, member_id, _with_hidden(conn, member_id, words, text))
    word = _unasked(conn, member_id, candidates, now)
    if word is not None:
        _put(conn, member_id, None, word.id, now)
        memory.set_marker(conn, f"asked-{member_id}-{word.id}", _today(now).isoformat())
        return cli_text.WORD_QUESTION_TEXT.format(word=cli_text.quote(memory.label(word.content)))
    if not is_quiet:
        return None
    if any(now - (s.returned_at or 0) < RETURN_AFTER for s in store.topic_states(conn)):
        return None
    for topic in FOR_FILTER:
        row = _state(conn, member_id, (topic, None))
        if row.closed not in (None, "skipped") or row.left_at == 0 or row.returned_at is not None:
            continue
        if now - row.left_at < RETURN_AFTER:
            continue
        if _answers(conn, member_id, topic, [*_active(conn, member_id), *_proposed(conn, member_id, now)]):
            continue
        store.set_topic_state(conn, replace(row, returned_at=now))
        _put(conn, member_id, Asking("single", topic, None, None, now, 0), None, now)
        return cli_text.RETURN_TEXTS[topic]
    return None


def _with_hidden(conn: sqlite3.Connection, member_id: int, words: Sequence[str], text: str) -> list[str]:
    """The unknown words, and those the filter knows only because the other parent has privately called them a name.

    Without a question about them this parent could tell. The answer changes nothing: a name wins over a word.
    """
    seen = [e.content for status in _WORD_STATES[:2] for e in memory.entries(conn, member_id, "word", status)]
    shown = {leakcheck.fold(memory.label(content)) for content in seen}
    hidden = {leakcheck.fold(word) for word in memory.called_names(conn)} - shown
    if not hidden:
        return list(words)
    listed = [s for name in memory.names(conn) for s in (name.name, *name.nicknames)]
    known = {leakcheck.fold(part) for name in listed for part in name.split()}

    def is_unknown(word: str) -> bool:
        form = leakcheck.fold(word)
        return any(h in form for h in hidden) and not any(k in form for k in known) and not is_known(word, False)

    found = [word for word in re.findall(r"[^\W\d_]+", text) if word in words or is_unknown(word)]
    return [*found, *(word for word in words if word not in found)]


def _unasked(conn: sqlite3.Connection, member_id: int, words: Iterable[str], now: int) -> Entry | None:
    """The first of these words without an answer that this parent was never asked about. Only this one is stored.

    The filter can also report a word that has its answer, if a stored name stands inside it.
    """
    asked = memory.marks(conn, member_id, "asked")
    for word in words:
        if len(word) == 1 or chat_facts.is_everyday(word, person=False):
            continue  # "Am" in "Am Anger" is blocked for its place in the text, and moss knows it
        try:
            memory.propose(conn, Word(word), created_by=member_id, private=True, health=False, now=now)
        except EntryError:  # too long, or with signs that nothing stored may have
            continue
        same = _same_word(conn, member_id, word)
        if all(memory.is_open(entry, now) and entry.id not in asked for entry in same):
            return same[0]
    return None


def _same_word(conn: sqlite3.Connection, member_id: int, word: str) -> list[Entry]:
    """What this parent may see about the word, in any status."""
    form = leakcheck.fold(word)
    return [
        entry
        for status in _WORD_STATES
        for entry in memory.entries(conn, member_id, "word", status)
        if leakcheck.fold(memory.label(entry.content)) == form
    ]


_LONGEST_WORD: Final = 100  # as `memory` stores it


def unasked(conn: sqlite3.Connection, member_id: int, title: str, now: int) -> tuple[str, ...]:
    """As `chat_facts.unasked`."""
    try:
        words = family.askable(conn, member_id, title)
    except ValueError:  # the list is not usable: then nothing goes to Claude either
        return ()
    asked = memory.marks(conn, member_id, "asked")
    found: dict[str, str] = {}
    for word in words:
        if not 1 < len(word) <= _LONGEST_WORD or chat_facts.is_everyday(word, person=False):
            continue
        same = _same_word(conn, member_id, word)
        if all(memory.is_open(e, now) and (e.id not in asked or memory.is_waiting(conn, e.id)) for e in same):
            found.setdefault(leakcheck.fold(word), word)
    return tuple(found.values())


def ask_first(conn: sqlite3.Connection, member_id: int, words: Sequence[str], now: int) -> tuple[int, ...]:
    """As `chat_facts.ask_first`."""
    numbers = []
    for word in words:
        number = next((entry.id for entry in _same_word(conn, member_id, word)), None)
        if number is None:
            number = memory.propose(conn, Word(word), created_by=member_id, private=True, health=False, now=now)
        if number is None:
            raise EntryError
        memory.set_marker(conn, f"asked-{member_id}-{number}", _today(now).isoformat())
        numbers.append(number)
    return tuple(numbers)


def open_words(conn: sqlite3.Connection, member_id: int, numbers: Sequence[int], now: int) -> tuple[str, ...]:
    """As `chat_facts.open_words`."""
    entries = (memory.entry(conn, member_id, number) for number in numbers)
    return tuple(_how_to_answer(entry) for entry in entries if entry is not None and memory.is_open(entry, now))


def _how_to_answer(entry: Entry) -> str:
    how = cli_text.CONFIRM_WORD_TEXT.format(number=entry.id)
    return f"{cli_text.quote(memory.label(entry.content))} ({how})"


def _after_word(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """A late answer: how to give it now. After "it is a name": who that is, unless another question is open."""
    if answered.outcome == "entry_expired" and answered.entry_id is not None:
        entry = memory.entry(conn, member_id, answered.entry_id)
        if entry is None or not memory.is_open(entry, now):
            return None
        return _how_to_answer(entry)
    asking = _asking(conn, member_id, now)
    is_asked = asking is not None and asking.mode != "stopped" and _is_recent(asking, now)
    if answered.outcome != "rejected" or answered.text is None or is_asked:
        return None
    sentence = cli_text.NAME_SENTENCES["animals"].format(word=answered.text)
    if not isinstance(chat_facts.sentence(sentence, _today(now)), chat_facts.Found):
        return None
    return _tell(conn, member_id, chat_facts.Hint(cli_text.WHO_IS_IT_TEXT.format(sentence=sentence), "animals"), now)


def waiting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """As `chat_facts.waiting`."""
    return chat_known.waiting(conn, member_id, now)


def asked_at(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[int, ...]:
    """As `chat_facts.asked_at`."""
    half = (_halves[member_id].asked_at,) if _asks_on(conn, member_id, now) else ()
    asking = store.asking(conn, member_id)
    if asking is None or asking.mode == "stopped" or not 0 <= now - asking.asked_at <= confirm.TTL_SECONDS:
        return half
    return (asking.asked_at, *half)


def stop_asking(conn: sqlite3.Connection, member_id: int, now: int | None) -> None:
    """As `chat_facts.stop_asking`."""
    if now is not None:
        _run_out(conn, member_id, now)
    asking = store.asking(conn, member_id)
    if asking is None or asking.mode == "stopped":
        return
    _end(conn, member_id, now)
