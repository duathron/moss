"""Part V3: steps, notes and the short question by number (rows T18, T21, T21b and the second half of T22)."""

import inspect
import re
import sqlite3
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import TODAY, active, add, dump, plan, rhythm, set_status, shoes, step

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
    done = memory.change_step(w.conn, M2, 2, "done", NOW)
    assert shape(done) == ("changed", "Schritt 1", "Laternenfest")
    assert memory.change_step(w.conn, M1, 3, "move", NOW, due_on=LATER).outcome == "changed"
    assert memory.change_step(w.conn, M1, 4, "drop", NOW).outcome == "changed"
    assert memory.change_step(w.conn, M1, 5, "assign", NOW, owner="member", assignee=M2).outcome == "changed"
    assert memory.change_step(w.conn, M1, 6, "assign", NOW, owner="both").outcome == "changed"
    got = steps(w, number)
    assert [s.status for s in got] == ["done", "open", "dropped", "open", "open"]
    assert [s.due_on for s in got] == [base[0].due_on, LATER, *[base[0].due_on] * 3]
    assert [s.due_fixed for s in got] == [False, True, False, False, False]
    assert [(s.owner, s.member_id) for s in got] == [("open", None)] * 3 + [("member", M2), ("both", None)]
    assert w.conn.in_transaction is False


@pytest.mark.parametrize("last", ["done", "drop"])
def test_t18_the_last_open_step_finishes_the_plan(w: World, last: Any) -> None:
    number = active(w.conn, plan())
    assert memory.change_step(w.conn, M1, 2, "drop", NOW + 1).outcome == "changed"
    assert memory.change_step(w.conn, M1, 3, "move", NOW + 1, due_on=LATER).outcome == "changed"
    result = memory.change_step(w.conn, M1, 3, last, NOW + 2)
    assert shape(result) == ("finished", "Kerzen kaufen", "Laternenfest")
    got = memory.entry(w.conn, M1, number)
    assert got is not None and (got.status, got.finished_at) == ("done", NOW + 2)


@pytest.mark.parametrize("status", ["proposed", "done"])
def test_t18_only_steps_of_an_active_plan_change(w: World, status: str) -> None:
    set_status(w.conn, add(w.conn, plan()), status)
    before = dump(w.conn)
    for action, new in (("done", {}), ("drop", {}), ("move", {"due_on": LATER}), ("assign", {"owner": "both"})):
        assert memory.change_step(w.conn, M1, 2, action, NOW, **new).outcome == "refused"
    assert dump(w.conn) == before


@pytest.mark.parametrize("first", ["done"])
def test_t18_a_closed_step_never_changes_again(w: World, first: Any) -> None:
    active(w.conn, plan())
    memory.change_step(w.conn, M1, 2, first, NOW)
    before = dump(w.conn)
    for action, new in (("done", {}), ("drop", {}), ("move", {"due_on": LATER}), ("assign", {"owner": "both"})):
        assert memory.change_step(w.conn, M2, 2, action, NOW, **new).outcome == "refused"
    assert dump(w.conn) == before


def test_t18_a_change_without_its_value_is_refused(w: World) -> None:
    active(w.conn, plan())
    before = dump(w.conn)
    for action in ("move", "assign", "delete"):
        assert memory.change_step(w.conn, M1, 2, action, NOW).outcome == "refused"
    for new in ({"owner": "member"}, {"owner": "member", "assignee": 999}, {"owner": "open", "assignee": M1}):
        assert memory.change_step(w.conn, M1, 2, "assign", NOW, **new).outcome == "refused"
    with pytest.raises(EntryError):
        memory.change_step(w.conn, M1, 2, "move", NOW, due_on="2027-02-30")
    assert dump(w.conn) == before


# T22, second half


def test_t22_a_private_step_is_never_handed_to_the_other(w: World) -> None:
    active(w.conn, plan("Geschenk"), private=True)
    before = dump(w.conn)
    for new in ({"owner": "member", "assignee": M2}, {"owner": "both"}):
        assert memory.change_step(w.conn, M1, 2, "assign", NOW, **new).outcome == "refused"
        assert confirm.ask(w.conn, M1, "assign", NOW, step_id=2, **new) is False
    assert dump(w.conn) == before
    assert memory.change_step(w.conn, M1, 2, "assign", NOW, owner="member", assignee=M1).outcome == "changed"
    assert memory.change_step(w.conn, M1, 2, "assign", NOW, owner="open").outcome == "changed"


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
    assert attempts(w, M2, secret, 2, proposal) == unknown
    assert dump(w.conn) == before
    assert unknown == [("unknown", None, None)] * 3 + [False] * 5 + ["entry invalid"]
    # the same calls of the creator all work
    assert attempts(w, M1, secret, 2, proposal) == [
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
        ("extends-", "1"),
        ("extends-0", "1"),
        ("extends-7 ", "1"),
    ):
        with pytest.raises(EntryError):
            memory.set_marker(w.conn, key, value)
    with pytest.raises(EntryError):
        memory.marker(w.conn, "scrub_due")
    assert dump(w.conn) == before


def links(w: World) -> dict[str, str]:
    return dict(w.conn.execute("SELECT key, value FROM app_meta WHERE key LIKE 'extends%'"))


def test_t21b_a_link_follows_both_plans_to_their_new_numbers(w: World) -> None:
    base, more, other = (add(w.conn, plan(title)) for title in ("Fest", "Ergänzung", "Ausflug"))
    memory.set_marker(w.conn, f"extends-{more}", str(base))
    memory.set_marker(w.conn, "success-2027-02", str(base))  # a count that looks like the number
    more = memory.propose_change(w.conn, M1, more, plan("Mehr"), health=False, now=NOW)
    assert links(w) == {f"extends-{more}": str(base)}
    base = memory.propose_change(w.conn, M1, base, plan("Feier"), health=False, now=NOW)
    assert links(w) == {f"extends-{more}": str(base)}
    memory.propose_change(w.conn, M1, other, plan("Reise"), health=False, now=NOW)
    assert links(w) == {f"extends-{more}": str(base)}
    memory._supersede(w.conn, more, base)  # an extension with nothing left goes into its plan
    assert links(w) == {} and memory.entry(w.conn, M1, more) is None
    assert memory.marker(w.conn, "success-2027-02") == "1"


def test_t21b_without_the_original_the_first_confirmed_extension_stands_for_it(w: World) -> None:
    base, waiting, late, early = (add(w.conn, plan(title)) for title in ("Fest", "Drei", "Zwei", "Eins"))
    set_status(w.conn, base, "active")
    for number, at in ((late, NOW + 9), (early, NOW)):
        set_status(w.conn, number, "active")
        w.conn.execute("UPDATE entry SET decided_at = ? WHERE id = ?", (at, number))
    for number in (waiting, late, early):
        memory.set_marker(w.conn, f"extends-{number}", str(base))
    memory.set_marker(w.conn, "success-2027-02", str(base))
    assert memory.forget(w.conn, M1, entry_id=base)
    assert links(w) == {f"extends-{waiting}": str(early), f"extends-{late}": str(early)}
    assert memory.forget(w.conn, M1, entry_id=late)
    assert links(w) == {f"extends-{waiting}": str(early)}
    assert memory.forget(w.conn, M1, entry_id=early)  # nothing confirmed is left to extend
    assert links(w) == {} and memory.marker(w.conn, "success-2027-02") == str(base)


def test_an_extension_that_goes_too_is_no_heir(w: World) -> None:
    base, early, late, last = (active(w.conn, plan(title)) for title in ("Fest", "Eins", "Zwei", "Drei"))
    for number in (early, late, last):
        memory.set_marker(w.conn, f"extends-{number}", str(base))
    memory._delete(w.conn, [early, base])  # by now nothing asks any more who follows the first one
    assert links(w) == {f"extends-{last}": str(late)}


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


STEP, ENTRY, REMINDER = {"step_id": 2}, {"entry_id": 4}, {"reminder_id": 1}


@pytest.mark.parametrize(
    ("action", "options"),
    [
        ("done", ENTRY),
        ("done", {**STEP, "assignee": M1}),
        ("assign", {**ENTRY, "owner": "both"}),
        ("forget", STEP),
        ("activate", REMINDER),
        ("forget", {**ENTRY, **STEP}),
        ("move", {**STEP, "due_on": "2027-02-08"}),
        ("assign", {**STEP, "owner": "member"}),
    ],
)
def test_ask_says_false_to_an_action_that_does_not_fit(w: World, action: Any, options: dict[str, Any]) -> None:
    active(w.conn, plan())
    add(w.conn, plan("Zweites"))
    put_row(w.conn, 1, None)
    before = dump(w.conn)
    assert confirm.ask(w.conn, M1, action, NOW, **options) is False
    assert dump(w.conn) == before


def test_ask_accepts_every_action_that_fits(w: World) -> None:
    active(w.conn, plan())
    add(w.conn, plan("Zweites"))
    put_row(w.conn, 1, None)
    fitting: list[tuple[Any, dict[str, Any]]] = [
        ("activate", ENTRY),
        ("forget", ENTRY),
        ("forget", REMINDER),
        ("done", STEP),
        ("drop", STEP),
        ("move", {**STEP, "due_on": LATER}),
        ("assign", {**STEP, "owner": "both"}),
        ("assign", {**STEP, "owner": "member", "assignee": M2}),
    ]
    assert all(confirm.ask(w.conn, M1, action, NOW, **options) for action, options in fitting)


@pytest.mark.parametrize(("days", "outcome"), [(-1, "past"), (0, "changed")])
def test_t18_a_step_never_moves_to_a_day_that_is_over(w: World, days: int, outcome: str) -> None:
    active(w.conn, plan())
    day = TODAY + timedelta(days=days)
    before = dump(w.conn)
    assert confirm.ask(w.conn, M1, "move", NOW, step_id=2, due_on=day) is (outcome == "changed")
    assert memory.change_step(w.conn, M1, 2, "move", NOW, due_on=day).outcome == outcome
    if outcome == "past":
        assert dump(w.conn) == before


# A refused or broken write inside the caller's own transaction leaves nothing behind


class Failing:
    """The connection, but the n-th writing statement from now on fails instead of running."""

    def __init__(self, conn: sqlite3.Connection, n: int) -> None:
        self.conn, self.left, self.hit = conn, n, False

    @property
    def in_transaction(self) -> bool:
        return self.conn.in_transaction

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        if sql.startswith(("INSERT", "UPDATE", "DELETE")):
            self.left -= 1
            if self.left == 0:
                self.hit = True
                raise sqlite3.OperationalError("disk I/O error")
        return self.conn.execute(sql, *args)


Write = Callable[[Any], object]
FLAGS: dict[str, Any] = {"created_by": M1, "private": False, "health": False, "now": NOW}


# the numbers of the store below: a plan and its steps, one after the other
def said_something_else(conn: Any) -> None:
    with memory.one_operation(conn, M1):
        memory.end_undo(conn, M1)


WRITES: dict[str, Write] = {
    "propose": lambda c: memory.propose(c, plan("Neu"), **FLAGS),
    "propose_change (edit)": lambda c: memory.propose_change(c, M1, 3, plan("Neu"), health=True, now=NOW),
    "propose_change (active)": lambda c: memory.propose_change(c, M1, 6, shoes(27), health=True, now=NOW),
    "activate": lambda c: memory.activate(c, M1, 7, NOW),
    "reject": lambda c: memory.reject(c, M1, 7, NOW),
    "reject (kept)": lambda c: memory.reject(c, M1, 3, NOW),
    "forget (entry)": lambda c: memory.forget(c, M1, entry_id=1),
    "forget (reminder)": lambda c: memory.forget(c, M1, reminder_id=1),
    "change_step": lambda c: memory.change_step(c, M1, 2, "done", NOW),
    "set_note": lambda c: memory.set_note(c, M1, 1, "Notiz", health=True),
    "mark_health": lambda c: memory.mark_health(c, M1, 1),
    "mark_asked_again": lambda c: memory.mark_asked_again(c, M1, 3, NOW),
    "put_question": lambda c: memory.put_question(c, M1, memory.Question("forget", NOW, entry_id=3)),
    "take_question": lambda c: memory.take_question(c, M1),
    "claim_notice": lambda c: memory.claim_notice(c, M1, "daily", 0, TODAY, counts=False, now=NOW),
    "set_marker": lambda c: memory.set_marker(c, "intro", "1"),
    "clear_marker": lambda c: memory.clear_marker(c, "guessed-9"),
    "set_told": lambda c: memory.set_told(c, M1, [1, 2], TODAY),
    "share": lambda c: memory.share(c, M1, 9, NOW),
    "let_wait": lambda c: memory.let_wait(c, M1, 9, [12], alone=False),
    "mark_plan": lambda c: memory.mark_plan(c, M1, 1, {"Laterne basteln": ["laterne"]}),
    "judged": lambda c: memory.judged(c, M1, 9, 3, [12], shared=True),
    "settle_questions": lambda c: memory.settle_questions(c, M1, [1], ["Wer kommt?", "Wann?"]),
    "add_questions": lambda c: memory.add_questions(c, M1, 1, ["Wo?"]),
    "clear_gathered": lambda c: memory.clear_gathered(c, NOW + 1),
    "drop_talks": lambda c: memory.drop_talks(c),
    "keep_answers": lambda c: memory.keep_answers(c, M1, 1, [("Wer kommt?", "Alle"), (None, "Mit Laterne")], NOW),
    "add_notes": lambda c: memory.add_notes(c, M1, 1, [("Wer kommt?", "Alle"), (None, "Mit Laterne")], NOW),
    "strike_note": lambda c: memory.strike_note(c, M2),
    "drop_notes": lambda c: memory.drop_notes(c, M2, [1, 2]),
    "notes_asked": lambda c: memory.notes_asked(c, M2, 1),
    "move_plan": lambda c: memory.move_plan(c, M1, 1, 7, NOW),
    "add_step": lambda c: memory.add_step(c, M1, 1, "Kerzen", NOW),
    "note_undo": lambda c: memory.note_undo(c, M1, memory.Undo("receipt", reminder_id=1), NOW),
    "end_undo": lambda c: said_something_else(c),
    "clear_passing": lambda c: memory.clear_passing(c, NOW + memory.UNDO_SECONDS + 1),
}


@pytest.mark.parametrize(("name", "joined"), [(name, i % 2 == 0) for i, name in enumerate(WRITES)])
def test_a_write_that_fails_halfway_leaves_nothing(w: World, name: str, joined: bool) -> None:
    fest = active(w.conn, plan(steps=(step(),), questions=("Wer kommt?", "Wann?")))
    add(w.conn, plan("Zweites"))
    old = active(w.conn, shoes(26))
    memory.propose_change(w.conn, M1, old, shoes(28), health=False, now=NOW)
    add(w.conn, Word("Fackel", source_entry=fest))
    memory.set_marker(w.conn, f"guessed-{add(w.conn, plan('Karte'), private=True)}", "1")
    assert active(w.conn, Word("Kiste"), by=M1, private=True) == 12
    put_row(w.conn, 1, NOW - 9)
    w.conn.execute("INSERT INTO nudge VALUES (1, ?)", (NOW,))
    w.conn.execute("INSERT INTO receipt VALUES (1, 'done', ?)", (NOW,))
    confirm.ask(w.conn, M1, "done", NOW, step_id=2)
    confirm.gather(w.conn, M2, memory.Gathered("thoughts", ("Turnbeutel",)), NOW)
    if name == "drop_talks":
        w.conn.execute("UPDATE gathered SET kind = 'talk'")
    memory.note_undo(w.conn, M1, memory.Undo("receipt", reminder_id=1), NOW)
    memory.add_notes(w.conn, M2, fest, [("Wer kommt?", "Alle"), (None, "Mit Laterne")], NOW)
    n = 1
    while True:
        if joined:
            w.conn.execute("BEGIN IMMEDIATE")
            w.conn.execute("INSERT INTO app_meta VALUES (?, '1')", (f"before {n}",))
        before = dump(w.conn)
        failing = Failing(w.conn, n)
        try:
            WRITES[name](failing)
        except sqlite3.OperationalError:
            assert dump(w.conn) == before
        assert w.conn.in_transaction is joined
        if joined:
            w.conn.execute("COMMIT")
        if not failing.hit:
            break
        n += 1
    assert n > 1  # at least one write was made to fail
    assert dump(w.conn) != before  # and without a fault the call does something


@pytest.mark.parametrize("bad", [plan(steps=(step(), step("a\nb"))), Word("x", source_entry=999)])
def test_a_refused_proposal_in_the_callers_transaction_leaves_no_half_entry(w: World, bad: Any) -> None:
    old = add(w.conn, plan())
    w.conn.execute("BEGIN IMMEDIATE")
    first = memory.propose(w.conn, plan("Gut"), **FLAGS)
    before = dump(w.conn)
    with pytest.raises(EntryError):
        memory.propose(w.conn, bad, **FLAGS)
    with pytest.raises(EntryError):
        memory.propose_change(w.conn, M1, old, bad, health=False, now=NOW)
    assert dump(w.conn) == before
    w.conn.execute("COMMIT")
    assert [e.id for e in memory.entries(w.conn, M1, "plan", "proposed")] == [old, first]


def test_a_failure_inside_two_nested_writes_undoes_both(w: World) -> None:
    w.conn.execute("BEGIN IMMEDIATE")
    before = dump(w.conn)
    with pytest.raises(EntryError):
        with memory._transaction(w.conn):
            memory.set_marker(w.conn, "intro", "1")
            memory.propose(w.conn, plan(steps=()), **FLAGS)
    assert dump(w.conn) == before
    w.conn.execute("COMMIT")


def test_every_write_function_is_in_the_list_above() -> None:
    writing = {
        name
        for name, found in inspect.getmembers(memory, inspect.isfunction)
        if found.__module__ == "moss.memory" and not name.startswith("_")
        if "_transaction(" in (source := inspect.getsource(found)) or re.search(r'"(INSERT|UPDATE|DELETE) ', source)
    }
    assert writing == {name.split(" ")[0] for name in WRITES}
