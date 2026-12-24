"""A store with the Muster family and a stand-in for Claude, for the tests of the runs that store something (part V5).
Every answer of Claude is written by hand, none was recorded. "Sent" is the filtered request, all the door ever gets."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from memory_world import active
from thinking_world import plan_answer, question, step

from moss import claude, memory, privacy, thinking
from moss.memory import SHARED, Fact, Plan, Step
from moss.privacy import Filtered

TODAY = date(2027, 1, 15)
TARGET = date(2027, 2, 20)
DOOR: Any = object()  # nobody looks into it: `Fake` stands where the door is asked
Answer = dict[str, Any] | str | Callable[[Filtered], dict[str, Any]]


class Fake:
    """Stands for the one call. Each answer is used once; a word instead of an answer is the reason of a failure."""

    def __init__(self) -> None:
        self.answers: list[Answer] = []
        self.sent: list[Filtered] = []

    def __call__(self, door: object, run: str, filtered: Filtered, today: date) -> claude.Answer | claude.Failed:
        assert door is DOOR and run == filtered.run and today == TODAY
        self.sent.append(filtered)
        answer = self.answers.pop(0)
        if isinstance(answer, str):
            return claude.Failed(answer)  # type: ignore[arg-type]
        return claude.Answer(json.dumps(answer(filtered) if callable(answer) else answer), 1, 1)

    @property
    def text(self) -> str:
        last = self.sent[-1]
        return "\n".join([*last.texts, repr(last.ages), repr(last.birthday)])


def filtered_once() -> Callable[..., Filtered | privacy.NotSent]:
    """The shipped filter, asked once for the same arguments. All of them count, and its answer cannot be changed."""
    once = lru_cache(maxsize=4096)(privacy.outgoing)

    def outgoing(run: str, pieces: Any, *, names: Any, plain_words: Any, **more: Any) -> Filtered | privacy.NotSent:
        return once(run, tuple(pieces), names=tuple(names), plain_words=tuple(plain_words), **more)

    return outgoing


def put_in_place(monkeypatch: pytest.MonkeyPatch) -> Fake:
    made = Fake()
    # this family sends the same few texts again and again: each is filtered once per test
    monkeypatch.setattr(privacy, "outgoing", filtered_once())
    is_health = lru_cache(maxsize=4096)(privacy.is_health)
    monkeypatch.setattr(privacy, "is_health", lambda text, names: is_health(text, tuple(names)))
    monkeypatch.setattr(thinking, "_ask_claude", made)
    return made


def family_store(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    world = World(tmp_path)
    for fact in (
        Fact("person", "Mika Muster", ("Miki",), "child", date(2021, 11, 4), 178, 70, 29, date(2026, 10, 5)),
        Fact("person", "Erika Muster", role="parent", born_on=date(1988, 6, 20)),
        Fact("person", "Jonas Muster", ("Papa",), "parent"),
        Fact("person", "Oma Erna", role="relative", born_on=date(1955, 2, 13)),
        Fact("animal", "Luna"),
        Fact("institution", "Kita Sonnenschein"),
        Fact("circumstance", "Betreuung springt selten jemand ein."),
    ):
        active(world.conn, fact)
    yield world.conn
    world.close()


def link(conn: sqlite3.Connection, *linked: str) -> None:
    """Erika is the first member, Jonas the second: as if they had said so in the chat. Only these are linked."""
    conn.execute("DELETE FROM person_member")
    for name, member in (("Erika Muster", M1), ("Jonas Muster", M2)):
        if name in linked:
            [(number,)] = conn.execute("SELECT entry_id FROM fact WHERE name = ?", (name,)).fetchall()
            conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (number, member))


def tag(sent: Filtered, name: str) -> str:
    """The placeholder of this person in the request."""
    return next(key for key, value in sent._back.items() if value == name)


def answer(*steps: dict[str, Any], **more: Any) -> dict[str, Any]:
    base = {"titel": "Theater", "anlass": "Theater", "zieltag": "2027-02-20", "fragen": [question()]}
    return plan_answer(**(base | {"schritte": list(steps) or [step(tag="2027-02-01")]} | more))


def plan(title: str = "Theater", **more: Any) -> Plan:
    steps = (
        Step("Karten kaufen", date(2027, 2, 1), True, "open"),
        Step("Programm lesen", date(2027, 2, 5), False, "open"),
    )
    return replace(Plan(title, "occasion", title, TARGET, None, True, "person", steps), **more)


def stored(conn: sqlite3.Connection, number: int | None, viewer: Any = SHARED) -> memory.Entry:
    assert number is not None
    entry = memory.entry(conn, viewer, number)
    assert entry is not None
    return entry


def content(conn: sqlite3.Connection, number: int | None, viewer: Any = SHARED) -> Plan:
    plan = stored(conn, number, viewer).content
    assert isinstance(plan, Plan)
    return plan


def proposals(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM entry WHERE status = 'proposed'").fetchone()[0])
