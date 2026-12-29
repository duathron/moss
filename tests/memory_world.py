"""Shared content of the memory tests (part V3): the Muster family, all invented."""

import sqlite3
from dataclasses import replace
from datetime import date, time
from typing import Any

from confirm_world import M1, M2, NOW

from moss import memory
from moss.memory import Content, Fact, Plan, Rhythm, Step, Stock, Word

TODAY = date(2027, 1, 15)  # the Berlin day of `confirm_world.NOW`
DAY = 86400


def step(text: str = "Laterne basteln", **changes: Any) -> Step:
    return replace(Step(text, date(2027, 2, 1), False, "open"), **changes)


def plan(title: str = "Laternenfest", **changes: Any) -> Plan:
    base = Plan(title, "occasion", "Laterne", date(2027, 2, 11), None, True, "person", (step(), step("Kerzen kaufen")))
    return replace(base, **changes)


def person(name: str = "Lena", **changes: Any) -> Fact:
    return replace(Fact("person", name, ("Leni", "Lenchen"), "child", date(2022, 5, 1)), **changes)


def shoes(size: int = 26, name: str = "Lena") -> Fact:
    return person(name, foot_length_mm=size * 6, foot_width_mm=62, shoe_size=size, measured_on=TODAY)


def rhythm(text: str = "Papiertonne", **changes: Any) -> Rhythm:
    return replace(Rhythm(text, date(2027, 1, 20), 1, "week", 1, time(19, 0)), **changes)


def stock(label: str = "Katzenfutter", **changes: Any) -> Stock:
    return replace(Stock(label, 1000, TODAY, 150, 3, 7), **changes)


SAMPLES: dict[str, Content] = {
    "plan": plan(),
    "rhythm": rhythm(),
    "stock": stock(),
    "fact": person(),
    "word": Word("Halskette"),
}


def add(
    conn: sqlite3.Connection,
    content: Content,
    *,
    by: int | None = M1,
    private: bool = False,
    health: bool = False,
    now: int = NOW,
) -> int:
    number = memory.propose(conn, content, created_by=by, private=private, health=health, now=now)
    assert number is not None
    return number


def seen(conn: sqlite3.Connection, number: int, *members: int) -> int:
    """These parents (else both) have been shown this plan in full: only then their yes counts."""
    for member in members or (M1, M2):
        memory.set_marker(conn, f"shown-{member}-{number}", "2027-01-15")
    return number


def set_status(conn: sqlite3.Connection, entry_id: int, status: str, by: int = M1, at: int = NOW) -> None:
    """The status set by plain SQL: only for tests that are not about the way to a yes."""
    if status in ("active", "done"):
        conn.execute(
            "UPDATE entry SET status = 'active', decided_by = ?, decided_at = ? WHERE id = ?", (by, at, entry_id)
        )
    if status == "done":
        conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (at, entry_id))
    if status == "rejected":
        conn.execute(
            "UPDATE entry SET status = 'rejected', decided_by = ?, decided_at = ? WHERE id = ?", (by, at, entry_id)
        )


def parents(conn: sqlite3.Connection) -> None:
    """Else moss asks who they are before it plans with Claude."""
    for name in ("Erika Muster", "Jonas Muster"):
        active(conn, Fact("person", name, role="parent"))


def active(conn: sqlite3.Connection, content: Content, **options: Any) -> int:
    number = add(conn, content, **options)
    set_status(conn, number, "active")
    return number


def dump(conn: sqlite3.Connection) -> list[str]:
    return list(conn.iterdump())
