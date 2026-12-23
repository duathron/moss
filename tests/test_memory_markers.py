"""Part W3-0: the markers of moss, how they move with a number, and the change of a check-up (rows M1 to M4, F38)."""

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World
from memory_world import TODAY, dump

from moss import memory
from moss.memory import EntryError


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def markers(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(conn.execute("SELECT key, value FROM app_meta WHERE key <> 'scrub_due' ORDER BY key"))


# M1

GOOD = (
    "intro",
    "outlook",
    "sending",
    "success-2027-02",
    "daily-7351",
    "weekly-1",
    "failed-10",
    "shown-7351-14",
    "asked-1-9",
    "announced-2-100",
    "checkup-12-11",
)


def test_m1_every_marker_moss_needs_can_be_set_and_read(w: World) -> None:
    for key in GOOD:
        memory.set_marker(w.conn, key, "2027-01-15")
    assert [memory.marker(w.conn, key) for key in GOOD] == ["2027-01-15"] * len(GOOD)
    # day, member, kind, number and attempt of the message that is just going out
    longest = "2027-01-15-9999999-5-999999999-2"
    assert len(longest) == 32
    memory.set_marker(w.conn, "sending", longest)
    assert memory.marker(w.conn, "sending") == longest


@pytest.mark.parametrize(
    "key",
    [
        "Struppi",
        "daily",
        "daily-",
        "daily-0",
        "daily-07351",
        "daily-7351-1",
        "daily-Anna",
        "weekly--1",
        "shown-1",
        "shown-1-",
        "shown-01-2",
        "asked-1-02",
        "asked-1-0",
        "asked-1-2-3",
        "asked-1-Struppi",
        "asked-1-٤",
        "asked-1-*",
        "announced-1-2\n",
        " checkup-1-9",
        "checkup-1",
        "checkup-1-U9",
        "checkup-01-9",
        "sending-1",
        "success-2027-2",
        "scrub_due",
        "",
        None,
        5,
    ],
)
def test_m1_any_other_key_is_refused(w: World, key: Any) -> None:
    before = dump(w.conn)
    with pytest.raises(EntryError) as caught:
        memory.set_marker(w.conn, key, "1")
    assert str(caught.value) == "entry invalid"
    with pytest.raises(EntryError):
        memory.marker(w.conn, key)
    assert dump(w.conn) == before


@pytest.mark.parametrize("value", ["Struppi", "", "1\n", "2027-01-15 ", "1" * 33, "٤", 5, None])
def test_m1_a_value_is_never_a_text(w: World, value: Any) -> None:
    for key in ("asked-1-2", "sending", "checkup-1-9"):
        with pytest.raises(EntryError):
            memory.set_marker(w.conn, key, value)
    assert markers(w.conn) == {}


def test_m1_the_marks_of_one_member_by_number(w: World) -> None:
    for key, day in (
        ("asked-1-9", "2027-01-10"),
        ("asked-1-19", "2027-01-17"),
        ("asked-11-9", "2027-01-03"),
        ("shown-1-4", "2027-01-03"),
        ("daily-1", "2027-01-15"),
        ("checkup-1-7", "1"),
    ):
        memory.set_marker(w.conn, key, day)
    assert memory.marks(w.conn, 1, "asked") == {9: "2027-01-10", 19: "2027-01-17"}
    assert memory.marks(w.conn, 1, "shown") == {4: "2027-01-03"}
    assert memory.marks(w.conn, 1, "announced") == {}
    assert memory.marks(w.conn, 2, "asked") == {}
    wrong: Any
    for wrong in ("checkup", "daily", "a*", None):
        with pytest.raises(EntryError):
            memory.marks(w.conn, 1, wrong)


def test_m1_the_markers_of_the_check_ups_as_a_set(w: World) -> None:
    assert memory.checkup_marks(w.conn) == frozenset()
    for key in ("checkup-1-9", "checkup-11-9", "asked-1-9", "intro"):
        memory.set_marker(w.conn, key, "1")
    assert memory.checkup_marks(w.conn) == {"checkup-1-9", "checkup-11-9"}


def test_m1_noted_says_whether_the_message_is_in_the_list(w: World) -> None:
    def noted(member: int = M1, kind: Any = "followup", item: int = 4, day: date = TODAY) -> bool:
        return memory.noted(w.conn, member, kind, item, day)

    assert noted() is False
    assert memory.claim_notice(w.conn, M1, "followup", 4, TODAY, counts=True, now=NOW)
    before = dump(w.conn)
    assert noted() is True
    assert [noted(member=M2), noted(kind="rhythm"), noted(item=5), noted(day=date(2027, 1, 16))] == [False] * 4
    assert dump(w.conn) == before  # it only looks
