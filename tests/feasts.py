"""Occasions that are over, for the tests of part W6-4. Planned, confirmed and then done step by step."""

import sqlite3
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta

from memory_world import active

from moss import memory
from moss.memory import Plan, Step
from moss.scheduler import TZ


def at(day: date) -> int:
    return int(datetime.combine(day, time(9), TZ).timestamp())


def feast(
    conn: sqlite3.Connection,
    does: Mapping[str, str],
    *,
    on: date = date(2026, 11, 4),
    title: str = "Geburtstag Mika",
    occasion: str = "Geburtstag",
    extends: int | None = None,
    note: str | None = None,
    by: int | None = None,
    private: bool = False,
    health: bool = False,
) -> int:
    """`does`: step -> what became of it, in days before the feast: "done 5", "drop", "move 6, done 5", "off 6, drop".
    A step without a word stays open. The first day of each step is 10 days before."""
    steps = tuple(Step(text, on - timedelta(days=10), False, "open") for text in does)
    plan = Plan(title, "occasion", occasion, on, None, True, "outlook", steps, note=note)
    options = {} if by is None else {"by": by}
    number = active(conn, plan, private=private, health=health, now=at(on - timedelta(days=40)), **options)
    if extends is not None:
        memory.set_marker(conn, f"extends-{number}", str(extends))
    viewer = by if by is not None and private else memory.SHARED
    found = memory.entry(conn, viewer, number)
    assert found is not None and isinstance(found.content, Plan)
    for step in found.content.steps:
        assert step.id is not None
        for one in filter(None, does[step.text].split(", ")):
            what, _, days = one.partition(" ")
            day = on - timedelta(days=int(days or 10))
            early = at(on - timedelta(days=30))
            actor: int = by or 7351
            if what in ("move", "off"):
                got = memory.change_step(conn, actor, step.id, "move", early, due_on=day, put_off=what == "off")
            else:
                got = memory.change_step(conn, actor, step.id, "done" if what == "done" else "drop", at(day))
            assert got.outcome in ("changed", "finished")
    return number
