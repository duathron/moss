"""Part V4b: what a failed call leaves waiting for a yes, and whether something waits (`confirm`)."""

import sqlite3
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, proposal
from memory_world import DAY, add, dump, plan, seen

from moss import confirm, memory

INSIDE = "Schnurbelwutz 7351"
OLD = NOW - 590  # ten seconds before it expires


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def rows(w: World) -> tuple[list[Any], list[Any]]:
    """Everything that waits, of both parents, as another connection sees it."""
    asked = w.reader.execute("SELECT * FROM question ORDER BY member_id").fetchall()
    return w.pending(), asked


def ask(w: World, number: int, member: int = M1, at: int = NOW) -> None:
    assert confirm.ask(w.conn, member, "activate", at, entry_id=number)


def fail_after(w: World, act: Any, error: type[BaseException] = RuntimeError) -> None:
    with pytest.raises(error, match=INSIDE) as caught, confirm.undone_on_error(w.conn, M1):
        act()
        raise error(INSIDE)
    assert type(caught.value) is error
    assert w.conn.in_transaction is False


# ---- waiting ---------------------------------------------------------------------------------------------------------


def test_waiting_sees_an_offer_and_a_question_of_this_parent_only_and_keeps_them(w: World) -> None:
    assert confirm.waiting(w.conn, M1) is False
    confirm.offer(w.conn, M1, proposal(), NOW)
    before = rows(w)
    assert (confirm.waiting(w.conn, M1), confirm.waiting(w.conn, M2)) == (True, False)
    assert rows(w) == before
    ask(w, seen(w.conn, add(w.conn, plan())), M2)
    before = rows(w)
    assert confirm.waiting(w.conn, M2) is True
    assert rows(w) == before and w.conn.in_transaction is False
    assert confirm.answer(w.conn, M2, "ja", NOW + 1).outcome == "activated"
    assert confirm.waiting(w.conn, M2) is False


def statements(w: World, act: Any) -> list[str]:
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    act()
    w.conn.set_trace_callback(None)
    return seen


@pytest.mark.parametrize("asked", [False, True])
def test_waiting_and_a_block_without_an_error_only_read(w: World, asked: bool) -> None:
    """They run for every message: no lock, and a database another process is writing to costs no reply."""
    if asked:
        ask(w, add(w.conn, plan()))
        confirm.offer(w.conn, M1, proposal(), NOW)

    def act() -> None:
        assert confirm.waiting(w.conn, M1) is asked
        with confirm.undone_on_error(w.conn, M1):
            pass

    w.conn.execute("PRAGMA busy_timeout = 0")
    w.reader.execute("BEGIN IMMEDIATE")
    seen = statements(w, act)
    w.reader.execute("ROLLBACK")
    assert len(seen) == 8 and all(sql.startswith("SELECT ") for sql in seen)


def test_waiting_question_reads_every_field_as_take_question_does(w: World) -> None:
    number = add(w.conn, plan())
    memory.activate(w.conn, M1, number, NOW)
    found = memory.entry(w.conn, M1, number)
    assert found is not None
    [first, *_] = found.content.steps  # type: ignore[union-attr]
    later = first.due_on + timedelta(days=1)
    for question in (
        memory.Question("forget", NOW, entry_id=number),
        memory.Question("move", NOW, step_id=first.id, due_on=later),
        memory.Question("assign", NOW, step_id=first.id, owner="member", assignee=M2),
    ):
        assert memory.put_question(w.conn, M1, question)
        assert memory.waiting_question(w.conn, M1) == question
        assert memory.waiting_question(w.conn, M1) == question  # still there
        assert memory.take_question(w.conn, M1) == question
        assert memory.waiting_question(w.conn, M1) is None


def test_waiting_question_and_take_question_agree_on_age_and_member(w: World) -> None:
    """Neither judges the age, `answer` does: an expired question is read, and a yes to it is told so."""
    number = add(w.conn, plan())
    for at in (NOW, NOW - DAY):
        ask(w, number, M2, at)
        assert memory.waiting_question(w.conn, M1) is None and memory.take_question(w.conn, M1) is None
        read = memory.waiting_question(w.conn, M2)
        assert read is not None and read.asked_at == at
        assert memory.take_question(w.conn, M2) == read
    ask(w, number, at=NOW - DAY)
    assert confirm.waiting(w.conn, M1) is True
    assert confirm.answer(w.conn, M1, "ja", NOW).outcome == "entry_expired"


def test_waiting_question_and_take_question_refuse_the_same_damaged_row(w: World) -> None:
    ask(w, add(w.conn, plan()))
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute("UPDATE question SET new_due = 'kaputt'")
    for read in (memory.waiting_question, memory.take_question):
        with pytest.raises(ValueError, match="isoformat"):
            read(w.conn, M1)


def test_a_question_seen_waiting_and_taken_by_somebody_else_reaches_no_yes(w: World) -> None:
    number = add(w.conn, plan())
    before = dump(w.conn)
    ask(w, number)
    assert confirm.waiting(w.conn, M1) is True
    assert memory.take_question(w.reader, M1) is not None
    assert memory.take_question(w.conn, M1) is None  # only one gets it
    assert confirm.answer(w.conn, M1, "ja", NOW + 1).outcome == "none"
    assert dump(w.conn) == before


# ---- undone_on_error -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("what", "error"), [("ask", RuntimeError), ("offer", KeyboardInterrupt), ("both", sqlite3.OperationalError)]
)
def test_undo_takes_back_what_was_asked_in_the_call(w: World, what: str, error: type[BaseException]) -> None:
    number = add(w.conn, plan())
    before = dump(w.conn)

    def left() -> list[str]:  # the text of an offer that is gone must leave the file, and that is noted
        return [line for line in dump(w.conn) if "'scrub_due'" not in line]

    def act() -> None:
        if what != "offer":
            ask(w, number)
        if what != "ask":
            confirm.offer(w.conn, M1, proposal(), NOW)
        assert rows(w) != ([], [])

    fail_after(w, act, error)
    assert rows(w) == ([], []) and left() == before
    assert confirm.answer(w.conn, M1, "ja", NOW + 1).outcome == "none"


def test_undo_rolls_back_an_open_transaction(w: World) -> None:
    number = add(w.conn, plan())
    before = dump(w.conn)

    def act() -> None:
        w.conn.execute("BEGIN IMMEDIATE")
        ask(w, number)
        confirm.offer(w.conn, M1, proposal(), NOW)

    fail_after(w, act)
    assert dump(w.conn) == before
    assert confirm.answer(w.conn, M1, "ja", NOW + 1).outcome == "none"


def test_undo_after_an_error_with_nothing_asked_changes_nothing(w: World) -> None:
    add(w.conn, plan())
    before = dump(w.conn)
    fail_after(w, lambda: None)
    assert dump(w.conn) == before


def test_undo_what_the_call_stored_elsewhere_stays(w: World) -> None:
    numbers: list[int] = []
    fail_after(w, lambda: numbers.append(add(w.conn, plan())))
    assert memory.entry(w.conn, M1, numbers[0]) is not None


@pytest.mark.parametrize("replaced", [False, True])
def test_undo_brings_an_older_question_and_offer_back_with_their_old_times(w: World, replaced: bool) -> None:
    first, second = add(w.conn, plan()), add(w.conn, plan("Fasching"))
    ask(w, first, at=OLD)
    confirm.offer(w.conn, M1, proposal(), OLD)
    before = rows(w)

    def act() -> None:
        if replaced:
            ask(w, second)
            confirm.offer(w.conn, M1, proposal(text="das Paket"), NOW)
        else:
            assert confirm.answer(w.conn, M1, "x", NOW).outcome == "dropped"
        assert rows(w) != before

    fail_after(w, act)
    assert rows(w) == before


def test_undo_an_old_question_expires_as_if_nothing_had_happened(w: World) -> None:
    first, second = add(w.conn, plan()), add(w.conn, plan("Fasching"))
    ask(w, first, at=OLD)
    fail_after(w, lambda: ask(w, second))
    assert confirm.answer(w.conn, M1, "ja", NOW + 11).outcome == "entry_expired"


def test_undo_never_touches_the_question_of_the_other_parent(w: World) -> None:
    number = add(w.conn, plan())
    ask(w, number, M2)
    confirm.offer(w.conn, M2, proposal(), NOW)
    before = rows(w)
    fail_after(w, lambda: ask(w, number))
    assert rows(w) == before
    # and what the call did for the other parent is not its business either
    fail_after(w, lambda: confirm.drop_question(w.conn, M2))
    assert rows(w) == (before[0], [])


def test_undo_if_the_old_question_cannot_come_back_nothing_waits(w: World) -> None:
    """Its proposal was decided meanwhile: rather a lost question than one nobody has seen."""
    first, second = add(w.conn, plan()), add(w.conn, plan("Fasching"))
    ask(w, first)
    confirm.offer(w.conn, M1, proposal(), NOW)

    def act() -> None:
        memory.reject(w.conn, M1, first, NOW)
        ask(w, second)

    fail_after(w, act)
    assert rows(w) == ([], [])


def test_undo_an_error_while_putting_back_clears_both_and_hides_no_first_error(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = add(w.conn, plan()), add(w.conn, plan("Fasching"))
    ask(w, first)

    def broken(*_: Any) -> Any:
        raise ValueError("second error")

    def act() -> None:
        ask(w, second)
        monkeypatch.setattr(memory, "put_question", broken)

    fail_after(w, act)
    assert rows(w) == ([], [])


def test_undo_a_locked_database_does_not_hide_the_first_error(w: World) -> None:
    number = add(w.conn, plan())
    w.conn.execute("PRAGMA busy_timeout = 0")

    def act() -> None:
        ask(w, number)
        w.reader.execute("BEGIN IMMEDIATE")

    fail_after(w, act)
    w.reader.execute("ROLLBACK")


def test_undo_is_not_entered_inside_a_transaction_and_leaves_that_one_alone(w: World) -> None:
    w.conn.execute("BEGIN IMMEDIATE")
    number = add(w.conn, plan())
    with pytest.raises(RuntimeError, match="transaction"), confirm.undone_on_error(w.conn, M1):
        pytest.fail("entered")
    assert w.conn.in_transaction is True
    w.conn.execute("COMMIT")
    assert memory.entry(w.conn, M1, number) is not None


def test_undo_without_an_error_everything_stays(w: World) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    with confirm.undone_on_error(w.conn, M1):
        ask(w, number)
    assert confirm.answer(w.conn, M1, "ja", NOW + DAY // 200).outcome == "activated"
