"""Part W3-0: the markers of moss, how they move with a number, and the change of a check-up (rows M1 to M4, F38)."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import TODAY, active, add, dump, person, plan, rhythm, shoes, step
from test_memory_steps import Failing

from moss import checkups, confirm, memory
from moss.memory import SHARED, EntryError, Fact, Plan, Word
from moss.scheduler import TZ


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
    "visits-7351",
    "told-7351-2027022220270226143",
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


# M2, M4


def yes(w: World, target: int, content: Any, now: int = NOW) -> int:
    """A parent changes something stored and says yes, through the real door."""
    number = memory.propose_change(w.conn, M1, target, content, health=False, now=now)
    assert confirm.answer(w.conn, M1, f"ja {number}", now).outcome == "activated"
    return number


def test_m2_a_marker_goes_on_with_the_number_it_is_about(w: World) -> None:
    ids = [active(w.conn, person(name)) for name in ("Lena", "Emil", *"ABCDEFGHI")]
    one, eleven = ids[0], ids[10]
    assert (one, eleven) == (1, 11)
    for key in ("checkup-1-9", "checkup-1-10", "checkup-11-8", "checkup-2-1", "asked-1-11", "asked-2-1", "asked-11-2"):
        memory.set_marker(w.conn, key, "2027-01-10")
    for key in ("shown-2-1", "announced-2-1", "shown-1-11", "daily-1", "success-2027-01"):
        memory.set_marker(w.conn, key, "2027-01-11")
    new = yes(w, one, shoes(27))
    assert new == 12
    assert markers(w.conn) == {
        "checkup-12-9": "2027-01-10",
        "checkup-12-10": "2027-01-10",
        "checkup-11-8": "2027-01-10",
        "checkup-2-1": "2027-01-10",
        "asked-1-11": "2027-01-10",
        "asked-2-12": "2027-01-10",
        "asked-11-2": "2027-01-10",
        "shown-1-11": "2027-01-11",
        "daily-1": "2027-01-11",
        "success-2027-01": "2027-01-11",
    }


def test_m2_an_edited_proposal_was_asked_but_nobody_has_seen_it(w: World) -> None:
    old = add(w.conn, plan())
    for key in (f"asked-{M1}-{old}", f"asked-{M2}-{old}", f"shown-{M1}-{old}", f"announced-{M1}-{old}"):
        memory.set_marker(w.conn, key, "2027-01-10")
    new = memory.propose_change(w.conn, M2, old, plan("Feier"), health=False, now=NOW)
    assert markers(w.conn) == {f"asked-{M1}-{new}": "2027-01-10", f"asked-{M2}-{new}": "2027-01-10"}


def test_m2_a_marker_of_the_new_number_wins(w: World) -> None:
    old = active(w.conn, person())
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    memory.set_marker(w.conn, f"asked-{M1}-{old}", "2026-05-03")
    memory.set_marker(w.conn, f"asked-{M1}-{new}", "2027-01-10")
    assert confirm.answer(w.conn, M1, f"ja {new}", NOW).outcome == "activated"
    assert markers(w.conn) == {f"asked-{M1}-{new}": "2027-01-10"}


def test_m2_a_proposal_that_only_waits_moves_nothing(w: World) -> None:
    lena = active(w.conn, person())
    memory.set_marker(w.conn, f"checkup-{lena}-9", "1")
    new = memory.propose_change(w.conn, M1, lena, shoes(27), health=False, now=NOW)
    assert markers(w.conn) == {f"checkup-{lena}-9": "1"}
    assert confirm.answer(w.conn, M1, f"nein {new}", NOW).outcome == "rejected"
    assert markers(w.conn) == {f"checkup-{lena}-9": "1"}


@pytest.mark.parametrize("way", ["no", "forget", "with the target", "with a reminder"])
def test_m2_markers_go_away_with_their_number(w: World, way: str) -> None:
    lena = active(w.conn, person())
    change = memory.propose_change(w.conn, M1, lena, shoes(27), health=False, now=NOW)
    source = {"source_reminder": 1} if way == "with a reminder" else {"source_entry": change}
    if way == "with a reminder":
        put_row(w.conn, 1, None, text="Fackel kaufen")
    word = add(w.conn, Word("Fackel", **source), private=way == "with a reminder")
    kept = add(w.conn, rhythm())
    for number in (word, kept) if way == "with a reminder" else (change, word, kept):
        for kind in ("asked", "shown", "announced"):
            memory.set_marker(w.conn, f"{kind}-{M2}-{number}", "2027-01-10")
        memory.set_marker(w.conn, f"checkup-{number}-9", "1")
    if way == "no":
        assert memory.reject(w.conn, M1, change, NOW).outcome == "rejected"
    elif way == "with a reminder":
        assert memory.forget(w.conn, M1, reminder_id=1)
    else:
        assert memory.forget(w.conn, M1, entry_id=change if way == "forget" else lena)
    left = {f"{kind}-{M2}-{kept}" for kind in ("asked", "shown", "announced")}
    left |= {"reminder-last"} if way == "with a reminder" else set()  # its number is never given again
    assert set(markers(w.conn)) == left | {f"checkup-{kept}-9"}


def test_m4_a_failure_halfway_leaves_every_marker_at_the_old_number(w: World) -> None:
    lena = active(w.conn, person())
    for key in (f"checkup-{lena}-9", f"checkup-{lena}-10", f"asked-{M1}-{lena}", f"shown-{M1}-{lena}"):
        memory.set_marker(w.conn, key, "2027-01-10")
    new = memory.propose_change(w.conn, M1, lena, shoes(27), health=False, now=NOW)
    before = dump(w.conn)
    halfway = 0
    for n in range(1, 99):
        failing: Any = Failing(w.conn, n)
        w.conn.execute("BEGIN IMMEDIATE")  # as `confirm.answer` holds it
        try:
            memory.activate(failing, M1, new, NOW)
        except sqlite3.OperationalError:
            assert dump(w.conn) == before
            halfway += 1
        w.conn.execute("COMMIT")
        if not failing.hit:
            break
    assert halfway >= 5  # the status, three markers and the entry
    assert set(markers(w.conn)) == {f"checkup-{new}-9", f"checkup-{new}-10", f"asked-{M1}-{new}"}


def at(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 17, tzinfo=TZ).timestamp())


BORN = date(2022, 9, 15)  # U9 from 15.08.2027 to 14.03.2028
START = date(2027, 7, 4)


def child(w: World, name: str = "Lena", **changes: Any) -> int:
    return active(w.conn, person(name, nicknames=(), born_on=BORN, **changes))


def due(w: World, day: date = START) -> tuple[int, ...]:
    """What V10 does: the forgotten check-ups come from the store."""
    return checkups.propose_due(w.conn, forgotten=memory.checkup_marks(w.conn), now=at(day))


# M3


def content(w: World, number: int) -> Plan:
    got = memory.entry(w.conn, SHARED, number)
    assert got is not None and isinstance(got.content, Plan)
    return got.content


LATEST = date(2028, 3, 14)


@pytest.mark.parametrize("end", [None, date(2027, 9, 30), date(2030, 1, 1)])
def test_m3_a_parent_changes_a_check_up_and_its_end_stays(w: World, end: date | None) -> None:
    lena = child(w)
    (old,) = due(w)
    mine = replace(content(w, old), title="Zum Kinderarzt", target_on=date(2027, 9, 1), end_on=end, origin="code")
    new = memory.propose_change(w.conn, M1, old, mine, health=False, now=at(START))
    got = content(w, new)
    assert (got.title, got.target_on, got.end_on, got.origin) == (mine.title, mine.target_on, LATEST, "person")
    assert due(w) == ()  # V7 neither closes it nor proposes the check-up again
    # the birth date is corrected: the changed proposal has the wrong days and nobody can say yes to it any more
    fact = memory.entry(w.conn, SHARED, lena)
    assert fact is not None and isinstance(fact.content, Fact)
    yes(w, lena, replace(fact.content, born_on=date(2022, 12, 15)), at(START))
    due(w)
    assert confirm.answer(w.conn, M1, f"ja {new}", at(START)).outcome == "not_open"
    copies = [e.content for e in memory.entries(w.conn, SHARED, "plan", "proposed")]
    assert [(c.title, c.end_on, c.origin) for c in copies if isinstance(c, Plan)] == [(mine.title, LATEST, "person")]


@pytest.mark.parametrize("changes", [{"kind": "occasion"}, {"occasion": "Kinderarzt"}, {"about": 2}, {"about": None}])
def test_m3_a_changed_check_up_is_still_this_check_up_of_this_child(w: World, changes: dict[str, Any]) -> None:
    lena, _emil = child(w), active(w.conn, person("Emil", role="relative"))
    (old,) = due(w)
    mine = replace(content(w, old), title="Zum Kinderarzt", note="Impfpass", steps=(step("anrufen"),), **changes)
    new = memory.propose_change(w.conn, M1, old, mine, health=False, now=at(START))
    got = content(w, new)
    assert (got.kind, got.occasion, got.about) == ("checkup", "U9", lena)
    assert (got.title, got.note, [s.text for s in got.steps]) == ("Zum Kinderarzt", "Impfpass", ["anrufen"])
    assert due(w) == ()
    assert confirm.answer(w.conn, M1, f"nein {new}", at(START)).outcome == "rejected"
    assert due(w, date(2027, 9, 5)) == ()


def test_m3_a_check_up_with_another_occasion_is_free(w: World) -> None:
    lena, emil = child(w), child(w, "Emil")
    old = add(w.conn, plan(kind="checkup", occasion="Zahnarzt", about=lena), health=True)
    mine = plan(kind="season", occasion="Kieferorthopäde", about=emil, end_on=date(2027, 5, 1), origin="text")
    new = content(w, memory.propose_change(w.conn, M1, old, mine, health=False, now=NOW))
    assert (new.kind, new.occasion, new.about, new.end_on, new.origin) == (
        "season",
        "Kieferorthopäde",
        emil,
        date(2027, 5, 1),
        "text",
    )


def test_m3_moss_itself_changes_what_it_wants(w: World) -> None:
    """`checkups._close` replaces a proposal as `SHARED`: its copy says "code" as before."""
    lena = child(w)
    (old,) = due(w)
    mine = replace(content(w, old), end_on=None)
    new = memory.propose_change(w.conn, SHARED, old, mine, health=True, now=at(START))
    assert content(w, new) == replace(mine, steps=content(w, new).steps)
    (again,) = due(w)
    fact = memory.entry(w.conn, SHARED, lena)
    assert fact is not None and isinstance(fact.content, Fact)
    yes(w, lena, replace(fact.content, born_on=date(2022, 12, 15)), at(START))
    due(w)
    assert memory.entry(w.conn, SHARED, again) is None
    assert {content(w, e.id).origin for e in memory.entries(w.conn, SHARED, "plan", "proposed")} == {"code"}


def test_m3_only_a_check_up_keeps_its_end(w: World) -> None:
    old = add(w.conn, plan(end_on=date(2027, 2, 12), origin="text"))
    new = memory.propose_change(w.conn, M1, old, plan(end_on=date(2027, 2, 20), origin="text"), health=False, now=NOW)
    assert (content(w, new).end_on, content(w, new).origin) == (date(2027, 2, 20), "text")


def test_m3_a_first_day_after_the_latest_one_is_refused(w: World) -> None:
    child(w)
    (old,) = due(w)
    before = dump(w.conn)
    with pytest.raises(EntryError):
        late = replace(content(w, old), target_on=date(2028, 3, 15), end_on=None)
        memory.propose_change(w.conn, M1, old, late, health=True, now=at(START))
    assert dump(w.conn) == before


def test_the_step_by_number_has_a_public_name(w: World) -> None:
    secret = active(w.conn, plan("Geschenk"), private=True)
    found = memory.find_step(w.conn, M1, secret + 2)
    assert found is not None and (found[0].id, found[1].title, found[2].text) == (secret, "Geschenk", "Kerzen kaufen")
    assert memory.find_step(w.conn, M2, secret + 2) is None
    assert memory.find_step(w.conn, M1, secret + 3) is None
