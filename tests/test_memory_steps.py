"""Part V3: steps, notes and the short question by number (rows T18, T21, T21b and the second half of T22)."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import active, add, dump, plan, rhythm, set_status, step

from moss import confirm, memory
from moss.memory import SHARED, EntryError, Plan, Step, Word

LATER = date(2027, 2, 8)


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def steps(w: World, entry_id: int, viewer: int = M1) -> list[Step]:
    got = memory.entry(w.conn, viewer, entry_id)
    assert got is not None and isinstance(got.content, Plan)
    return list(got.content.steps)


def shape(result: memory.StepResult) -> tuple[Any, ...]:
    return result.outcome, result.text, result.title


# T18


def test_t18_each_change_of_a_step(w: World) -> None:
    number = active(w.conn, plan(steps=tuple(step(f"Schritt {i}") for i in range(1, 6))))
    base = steps(w, number)
    done = memory.change_step(w.conn, M2, 1, "done", NOW)
    assert shape(done) == ("changed", "Schritt 1", "Laternenfest")
    assert memory.change_step(w.conn, M1, 2, "move", NOW, due_on=LATER).outcome == "changed"
    assert memory.change_step(w.conn, M1, 3, "drop", NOW).outcome == "changed"
    assert memory.change_step(w.conn, M1, 4, "assign", NOW, owner="member", assignee=M2).outcome == "changed"
    assert memory.change_step(w.conn, M1, 5, "assign", NOW, owner="both").outcome == "changed"
    got = steps(w, number)
    assert [s.status for s in got] == ["done", "open", "dropped", "open", "open"]
    assert [s.due_on for s in got] == [base[0].due_on, LATER, *[base[0].due_on] * 3]
    assert [s.due_fixed for s in got] == [False, True, False, False, False]
    assert [(s.owner, s.member_id) for s in got] == [("open", None)] * 3 + [("member", M2), ("both", None)]
    assert w.conn.in_transaction is False


@pytest.mark.parametrize("last", ["done", "drop"])
def test_t18_the_last_open_step_finishes_the_plan(w: World, last: Any) -> None:
    number = active(w.conn, plan())
    assert memory.change_step(w.conn, M1, 1, "drop", NOW + 1).outcome == "changed"
    assert memory.change_step(w.conn, M1, 2, "move", NOW + 1, due_on=LATER).outcome == "changed"
    result = memory.change_step(w.conn, M1, 2, last, NOW + 2)
    assert shape(result) == ("finished", "Kerzen kaufen", "Laternenfest")
    got = memory.entry(w.conn, M1, number)
    assert got is not None and (got.status, got.finished_at) == ("done", NOW + 2)


@pytest.mark.parametrize("status", ["proposed", "rejected", "done"])
def test_t18_only_steps_of_an_active_plan_change(w: World, status: str) -> None:
    set_status(w.conn, add(w.conn, plan()), status)
    before = dump(w.conn)
    for action, new in (("done", {}), ("drop", {}), ("move", {"due_on": LATER}), ("assign", {"owner": "both"})):
        assert memory.change_step(w.conn, M1, 1, action, NOW, **new).outcome == "refused"
    assert dump(w.conn) == before


@pytest.mark.parametrize("first", ["done", "drop"])
def test_t18_a_closed_step_never_changes_again(w: World, first: Any) -> None:
    active(w.conn, plan())
    memory.change_step(w.conn, M1, 1, first, NOW)
    before = dump(w.conn)
    for action, new in (("done", {}), ("drop", {}), ("move", {"due_on": LATER}), ("assign", {"owner": "both"})):
        assert memory.change_step(w.conn, M2, 1, action, NOW, **new).outcome == "refused"
    assert dump(w.conn) == before


def test_t18_a_change_without_its_value_is_refused(w: World) -> None:
    active(w.conn, plan())
    before = dump(w.conn)
    for action in ("move", "assign", "delete"):
        assert memory.change_step(w.conn, M1, 1, action, NOW).outcome == "refused"
    for new in ({"owner": "member"}, {"owner": "member", "assignee": 999}, {"owner": "open", "assignee": M1}):
        assert memory.change_step(w.conn, M1, 1, "assign", NOW, **new).outcome == "refused"
    with pytest.raises(EntryError):
        memory.change_step(w.conn, M1, 1, "move", NOW, due_on="2027-02-30")
    assert dump(w.conn) == before


# T22, second half


def test_t22_a_private_step_is_never_handed_to_the_other(w: World) -> None:
    active(w.conn, plan("Geschenk"), private=True)
    before = dump(w.conn)
    for new in ({"owner": "member", "assignee": M2}, {"owner": "both"}):
        assert memory.change_step(w.conn, M1, 1, "assign", NOW, **new).outcome == "refused"
        assert confirm.ask(w.conn, M1, "assign", NOW, step_id=1, **new) is False
    assert dump(w.conn) == before
    assert memory.change_step(w.conn, M1, 1, "assign", NOW, owner="member", assignee=M1).outcome == "changed"
    assert memory.change_step(w.conn, M1, 1, "assign", NOW, owner="open").outcome == "changed"


# T21: everything that writes by number


def attempts(w: World, who: int, entry_id: int, step_id: int, proposal: int) -> list[object]:
    """What `who` gets for writing to an active plan, its step and a proposal, by number."""
    got: list[object] = []
    for action, new in (("done", {}), ("move", {"due_on": LATER}), ("assign", {"owner": "open"})):
        got.append(shape(memory.change_step(w.conn, who, step_id, action, NOW, **new)))
    got.append(memory.set_note(w.conn, who, entry_id, "Notiz", health=False))
    got.append(confirm.ask(w.conn, who, "forget", NOW, entry_id=entry_id))
    got.append(confirm.ask(w.conn, who, "activate", NOW, entry_id=proposal))
    got.append(confirm.ask(w.conn, who, "drop", NOW, step_id=step_id))
    got.append(memory.mark_asked_again(w.conn, who, proposal, NOW))
    try:
        got.append(memory.propose_change(w.conn, who, proposal, plan("Neu"), health=False, now=NOW) > 0)
    except EntryError as exc:
        got.append(str(exc))
    return got


def test_t21_the_other_parent_gets_the_answers_of_an_unknown_number(w: World) -> None:
    secret = active(w.conn, plan("Geschenk", steps=tuple(step(f"S{i}") for i in range(4))), private=True)
    proposal = add(w.conn, plan("Idee"), private=True)
    before = dump(w.conn)
    unknown = attempts(w, M2, 999, 999, 999)
    assert attempts(w, M2, secret, 1, proposal) == unknown
    assert dump(w.conn) == before
    assert unknown == [("unknown", None, None)] * 3 + [False] * 5 + ["entry invalid"]
    # the same calls of the creator all work
    assert attempts(w, M1, secret, 1, proposal) == [
        ("changed", "S0", "Geschenk"),
        ("refused", None, None),  # the step is done by now
        ("refused", None, None),
        True,
        True,
        True,
        False,  # a closed step
        True,
        True,
    ]


def test_ask_about_a_reminder_needs_the_own_one(w: World) -> None:
    put_row(w.conn, 1, None)
    assert confirm.ask(w.conn, M2, "forget", NOW, reminder_id=1) is False
    assert confirm.ask(w.conn, M1, "forget", NOW, reminder_id=2) is False
    assert confirm.ask(w.conn, M1, "forget", NOW, reminder_id=1) is True


def test_ask_keeps_one_question_per_member_and_refuses_a_wrong_shape(w: World) -> None:
    first, second = add(w.conn, plan()), add(w.conn, rhythm())
    assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=first)
    assert confirm.ask(w.conn, M2, "activate", NOW, entry_id=first)
    assert confirm.ask(w.conn, M1, "forget", NOW + 5, entry_id=second)
    rows = w.reader.execute("SELECT member_id, action, entry_id, asked_at FROM question ORDER BY 1").fetchall()
    assert rows == [(M1, "forget", second, NOW + 5), (M2, "activate", first, NOW)]
    before = dump(w.conn)
    with pytest.raises(EntryError):
        confirm.ask(w.conn, M1, "done", NOW, entry_id=second)
    with pytest.raises(EntryError):
        confirm.ask(w.conn, M1, "forget", NOW, entry_id=second, step_id=1)
    assert confirm.ask(w.conn, M1, "forget", NOW) is False
    assert dump(w.conn) == before


def test_ask_to_activate_needs_an_open_proposal(w: World) -> None:
    number = active(w.conn, rhythm())
    assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=number) is False
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=number) is True


# T21b


def test_t21b_a_note_is_kept_and_can_only_add_health(w: World) -> None:
    number = active(w.conn, plan())
    assert memory.set_note(w.conn, M2, number, "Nächstes Mal früher anfangen", health=False) is True
    got = memory.entry(w.conn, M1, number)
    assert got is not None and (got.content.note, got.health) == ("Nächstes Mal früher anfangen", False)
    w.conn.execute("UPDATE entry SET status = 'done', finished_at = 5 WHERE id = ?", (number,))
    assert memory.set_note(w.conn, M1, number, "x" * 500, health=True) is True
    assert memory.set_note(w.conn, M1, number, "Kerzen reichen", health=False) is True
    got = memory.entry(w.conn, M1, number)
    assert got is not None and (got.content.note, got.health) == ("Kerzen reichen", True)


def test_t21b_a_note_needs_a_running_or_finished_plan_and_a_valid_text(w: World) -> None:
    proposed, other = add(w.conn, plan()), active(w.conn, rhythm())
    good = active(w.conn, plan("Gut"))
    before = dump(w.conn)
    assert memory.set_note(w.conn, M1, proposed, "Notiz", health=False) is False
    assert memory.set_note(w.conn, M1, other, "Notiz", health=False) is False
    for text in ("", "x" * 501, "a\nb"):
        with pytest.raises(EntryError):
            memory.set_note(w.conn, M1, good, text, health=False)
    assert dump(w.conn) == before


def test_t21b_a_proposal_is_asked_again_only_once(w: World) -> None:
    number = add(w.conn, plan())
    assert memory.mark_asked_again(w.conn, SHARED, number, NOW) is True
    assert memory.mark_asked_again(w.conn, SHARED, number, NOW + 9) is False
    got = memory.entry(w.conn, M1, number)
    assert got is not None and got.asked_again_at == NOW
    assert memory.mark_asked_again(w.conn, SHARED, active(w.conn, Word("Laterne")), NOW) is False


def test_t21b_a_marker_holds_digits_and_never_a_text(w: World) -> None:
    assert memory.marker(w.conn, "outlook") is None
    memory.set_marker(w.conn, "outlook", "2027-01-15")
    memory.set_marker(w.conn, "outlook", "2027-01-16")
    memory.set_marker(w.conn, "success-2027-02", "4")
    memory.set_marker(w.conn, "intro", "1")
    got = [memory.marker(w.conn, key) for key in ("outlook", "success-2027-02", "intro")]
    assert got == ["2027-01-16", "4", "1"]
    before = dump(w.conn)
    for key, value in (
        ("outlook", "Laterne"),
        ("outlook", ""),
        ("outlook", "1\n"),
        ("outlook", "٤"),
        ("outlook", "1" * 33),
        ("outlook", 5),
        ("Laterne", "1"),
        ("intro\n", "1"),
        ("scrub_due", "1"),
        ("success-2027-1", "1"),
    ):
        with pytest.raises(EntryError):
            memory.set_marker(w.conn, key, value)
    with pytest.raises(EntryError):
        memory.marker(w.conn, "scrub_due")
    assert dump(w.conn) == before


# T28


def test_t28_a_message_of_moss_is_noted_once_and_counted_per_day_and_person(w: World) -> None:
    day, next_day = date(2027, 1, 15), date(2027, 1, 16)

    def claim(kind: Any, item: int, *, counts: bool = True, on: date = day, member: int = M1) -> bool:
        return memory.claim_notice(w.conn, member, kind, item, on, counts=counts, now=NOW)

    assert [claim("followup", 4), claim("followup", 4), claim("deadline", 4), claim("rhythm", 2)] == [
        True,
        False,
        True,
        True,
    ]
    assert claim("daily", 0, counts=False) is True
    assert claim("deadline", 5, counts=False) is True  # the second deadline in the same message
    assert memory.counted(w.conn, M1, day) == 3
    assert (memory.counted(w.conn, M1, next_day), memory.counted(w.conn, M2, day)) == (0, 0)
    assert [claim("followup", 4, on=next_day), claim("followup", 4, member=M2)] == [True, True]
    assert (memory.counted(w.conn, M1, next_day), memory.counted(w.conn, M2, day)) == (1, 1)
    before = dump(w.conn)
    for kind, item, member in (("other", 1, M1), ("daily", 1, M1), ("followup", 0, M1), ("followup", 1, 999)):
        with pytest.raises(EntryError):
            claim(kind, item, member=member)
    assert dump(w.conn) == before
