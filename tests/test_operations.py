"""Part W13-1: the table of everything moss can change for a parent (`operations`)."""

import importlib
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest
from test_chat_plans_steps import MODULES, writers

from moss import chat_plans, memory, operations, talk_probe
from moss.assign_probe import Household
from moss.memory import Plan, Step
from moss.operations import CHANGED, ROWS, TABLE, Act, Desk
from moss.prompts import gespraech

STORES = ("memory", "keep", "scheduler", "confirm")
# What the store can change and no operation offers, by the reason
LEFT_OUT = {
    "health never goes out": {"memory.mark_health"},
    "private: only the command, on the device": {
        *("memory.share", "keep.share_thought", "keep.note_thought", "scheduler.keep_private"),
        "confirm.keep_offer_private",
    },
    "who looks after or goes with whom never goes out": {"keep.set_goes"},
    "settings": {"scheduler.set_morning"},
    "a new plan is stored as a whole, and only as a proposal (`mitdenken`)": {
        "memory.propose",
        "memory.propose_change",
    },
    "the list shows only what is open, and `zurück` is a command of its own": {
        *("keep.reopen", "keep.take_back", "keep.forget_said"),
    },
    "notes and answers to the questions of a plan are not in the list": {
        *("memory.set_note", "memory.add_notes", "memory.strike_note", "memory.keep_answers", "memory.let_wait"),
        *("keep.let_order_wait", "keep.set_absence_note"),
    },
    "the yes itself": {
        *("confirm.answer", "confirm.ask", "confirm.ask_choice", "confirm.choose", "confirm.gather", "confirm.offer"),
        *("confirm.drop_question", "confirm.drop_since", "confirm.lapse", "confirm.undone_on_error"),
        *("confirm.waits_for_more_than", "memory.put_question", "memory.take_question", "memory.clear_gathered"),
    },
    "part of an operation of the table": {
        *("memory.forget", "keep.set_done_on", "keep.set_stock", "keep.set_wait", "memory.note_undo"),
        *("memory.end_undo", "memory.settle_questions"),
    },
    "moss notes by itself what it has said, asked, thought or sent": {
        *("keep.absence_told", "keep.clear_later", "keep.drop_moved", "keep.drop_offered", "keep.drop_order"),
        *("keep.end_later", "keep.goes_told", "keep.note_asked", "keep.note_hints", "keep.note_told"),
        *("keep.offer_points", "keep.offer_rule", "keep.plan_questions", "keep.rename_steps", "keep.reports_told"),
        *("keep.set_later", "keep.set_moved", "keep.thought_became_plan", "keep.thoughts", "keep.told"),
        *("keep.wait_asked", "memory.add_questions", "memory.claim_notice", "memory.clear_marker"),
        *("memory.clear_passing", "memory.drop_notes", "memory.judged", "memory.mark_asked_again"),
        *("memory.mark_plan", "memory.notes_asked", "memory.set_marker", "memory.set_told", "scheduler.tick"),
    },
}
# The same for what a yes to several things can hold (`memory.GatheredKind`)
GATHERED_LEFT_OUT = {
    "later": "a thought that waits until Sunday; `merken` keeps it at once",
    "care": "who looks after a child never goes out",
    "goes": "the same",
}


@pytest.fixture
def home() -> Iterator[Household]:
    with talk_probe.household() as found:
        yield found


def desk_of(home: Household) -> Desk:
    return operations.desk(home.conn, home.writer, home.now)


def changing(more: str = "") -> set[str]:
    """Every public function of the store that writes, found in the source."""
    sources = MODULES | {"keep": Path(memory.__file__).with_name("keep.py").read_text(encoding="utf-8") + more}
    found = {tuple(at.split(".")) for at in writers(sources)}
    return {f"{module}.{name}" for module, name in found if module in STORES and not name.startswith("_")}


def test_everything_the_store_can_change_is_offered_or_left_out_with_a_reason() -> None:
    offered = {store for row in TABLE for store in row.store}
    left_out = [one for names in LEFT_OUT.values() for one in names]
    assert len(left_out) == len(set(left_out)) and not offered & {*left_out}
    assert changing() == offered | {*left_out}
    new = "\n\ndef rename_plan(conn, member_id):\n    conn.execute('UPDATE plan SET title = 1')\n"
    assert changing(new) - offered - {*left_out} == {"keep.rename_plan"}


def acts(desk: Desk) -> Iterator[Act]:
    """Each row once for every thing it can be about."""
    day = desk.today + timedelta(days=1)
    values: dict[str, Any] = {
        "tag": day,
        "bis": day,
        "zeit": time(17),
        "ende": time(18),
        "person": "other",
        "text": "Kerzen kaufen",
    }
    for name, kind in ROWS:
        for thing in [one for one in desk.things.values() if one.kind == kind] if kind else [None]:
            who = "me" if thing is not None and thing.owner == "other" else "other"
            act = operations.act_of(name, thing, values | {"person": who}, desk)
            if isinstance(act, Act):
                yield act


def carry_out(home: Household, wanted: list[Act], desk: Desk) -> bool:
    """As the yes will do it: all in one transaction, or nothing."""
    found = operations.calls(wanted, desk)
    assert isinstance(found, tuple)
    try:
        with memory._transaction(home.conn):
            for call in found:
                assert any(call.store in operations.row_of(act).store for act in wanted)
                module, name = call.store.split(".")
                do = vars(importlib.import_module(f"moss.{module}"))[name]
                if not operations.worked(call, do(home.conn, *call.values, **call.named)):
                    raise LookupError
    except LookupError:
        return False
    return True


def dump(home: Household) -> str:
    return "\n".join(home.conn.iterdump())


def test_every_row_does_what_it_says_in_a_real_store() -> None:
    options, gathered, done = set(), set(), set()
    again = {"wieder da", "bestellt", "leer", "warten"}  # may be said twice
    with talk_probe.household() as home:
        wanted = list(acts(desk_of(home)))
    for n in range(len(wanted)):
        with talk_probe.household() as home:
            desk = desk_of(home)
            act = list(acts(desk))[n]
            row, before = operations.row_of(act), dump(home)
            for call in row.calls(act, desk):
                options |= {one.action for one in call.values[1]} if call.store == "keep.carry_out_options" else set()
                gathered |= {call.values[1].kind} if call.store == "keep.carry_out" else set()
            assert carry_out(home, [act], desk), act.name
            assert (dump(home) == before) is (act.name == operations.THINK_ALONG), act.name
            done.add((row.name, row.kind))
            if act.thing is not None and row.ends:  # it is not there any more, or not as it was
                assert operations.calls([act], desk_of(home)) == CHANGED or act.name in again
    assert done == set(ROWS)
    assert options == {*get_args(memory.OptionAction)}
    assert gathered == {*get_args(memory.GatheredKind)} - {*GATHERED_LEFT_OUT}


def test_one_yes_is_for_all_of_it_or_nothing(home: Household) -> None:
    desk = desk_of(home)
    [first, second] = [one for one in desk.things.values() if "Ostsee" in one.text]
    step = next(one for one in desk.things.values() if one.text == "Kuchen bestellen")
    both = [Act("ablehnen", first), Act("annehmen", second), Act("übergeben", step, who="other")]
    before = dump(home)
    # the last one does not work: the plan of this step has ended in between, and nobody has looked again
    gone = replace(step, number=99999)
    broken = replace(desk, things={**desk.things, ("step", 99999): gone})
    assert not carry_out(home, [*both, Act("erledigt", gone)], broken) and dump(home) == before
    assert carry_out(home, both, desk)
    now = desk_of(home)
    assert [thing.kind for thing in now.things.values() if "Ostsee" in thing.text] == ["plan"]
    assert now.things["step", step.number].owner == "other"
    assert operations.calls(both, now) == CHANGED


def test_what_a_parent_may_change_is_what_this_parent_sees(home: Household) -> None:
    """Something private, a present and health are in no list, not even the own ones."""
    texts = {one.text for one in desk_of(home).things.values()}
    assert {"Schwimmkurs für den Sommer suchen", "Kuchen bestellen", "Fotos abholen"} <= texts
    hidden = {"Tagebuch weiterschreiben", "Geschenk für Jonas kaufen", "Konzertkarten kaufen", "Mappe suchen"}
    assert not texts & hidden and all(f"'{text}'" in dump(home) for text in hidden)


@pytest.mark.parametrize(
    ("name", "text", "values", "why"),
    [
        ("annehmen", "Kuchen bestellen", {}, "not for this thing"),
        ("verschieben", "Kuchen bestellen", {}, "without tag"),
        ("verschieben", "Kuchen bestellen", {"tag": date(2027, 2, 1)}, "over"),
        ("verschieben", "Kuchen für das Buffet backen", {"tag": date(2027, 2, 6)}, "behind the plan"),
        ("verschieben", "Fotos abholen", {}, "without zeit"),
        ("weiter", "Kuchen bestellen", {}, "does not wait"),
        ("erinnern", None, {"text": "Eis", "tag": date(2027, 2, 2), "zeit": time(20)}, "over"),
        ("abwesend", None, {"tag": date(2027, 2, 5), "bis": date(2027, 2, 4)}, "ends before it begins"),
        ("merken", None, {"text": "x" * 201}, "text"),
        ("übergeben", "Turnhalle anfragen", {"person": "other"}, "theirs already"),
        ("eintragen", None, {"text": "Kino", "tag": date(2027, 2, 9), "ende": time(20)}, "ends before it begins"),
        ("eintragen", None, {"text": "Geschenk für Jonas holen", "tag": date(2027, 2, 9)}, "both read the calendar"),
        ("ergänzen", "Fasching in der Kita", {"text": "Kerzen", "tag": date(2028, 1, 1)}, "behind the plan"),
        ("ergänzen", "Fasching in der Kita", {"text": "Überraschung für Jonas"}, "both read the plan"),
        ("eintragen", None, {"text": "schulkonferenz", "tag": date(2027, 2, 11)}, "there already"),
    ],
)
def test_what_cannot_be_done_says_why(
    home: Household, name: str, text: str | None, values: dict[str, Any], why: str
) -> None:
    desk = desk_of(home)
    thing = next((one for one in desk.things.values() if one.text == text), None)
    assert operations.act_of(name, thing, values, desk) == why


def test_a_new_step_has_the_day_of_its_plan_if_nobody_names_one(home: Household) -> None:
    """The store holds no step without a day. It is a suggestion then, and both parents see the step."""
    desk = desk_of(home)
    plan = next(one for one in desk.things.values() if one.kind == "plan")
    named = plan.day - timedelta(days=1)
    for day, text in ((None, "Blumen besorgen"), (named, "Karte schreiben")):
        act = operations.act_of("ergänzen", plan, {"text": text, "tag": day}, desk)
        assert isinstance(act, Act) and carry_out(home, [act], desk)
        for member in (home.writer, home.other):
            content = memory.entry(home.conn, member, plan.number).content
            [step] = [one for one in content.steps if one.text == text]
            assert (step.due_on, step.due_fixed, step.owner) == (day or plan.day, day is not None, "open")
        assert chat_plans.day_words(step.due_on, desk.today) in operations.line(act, desk)


def test_no_step_comes_into_a_plan_that_is_over_full_or_of_the_other_parent(home: Household) -> None:
    def add(number: int, **named: Any) -> int | None:
        return memory.add_step(home.conn, home.writer, number, "Kerzen", home.now, **named)

    def plan(title: str, by: int, *, private: bool) -> int:
        steps = (Step("Saal suchen", date(2027, 2, 20), False, "open"),)
        new = Plan(title, "occasion", title, date(2027, 2, 21), None, True, "person", steps)
        number = memory.propose(home.conn, new, created_by=by, private=private, health=False, now=home.now)
        assert number is not None and add(number) is None  # nobody has said yes to it
        memory.activate(home.conn, by, number, home.now)
        return number

    theirs, ours = plan("Klassentreffen", home.other, private=True), plan("Feier", home.writer, private=False)
    assert add(theirs) is None and add(99999) is None
    assert add(ours, due_on=date(2027, 2, 22)) is None and add(ours, due_on=date(2027, 1, 2)) is None
    assert [add(ours) is not None for _ in range(memory.MAX_STEPS)] == [True] * (memory.MAX_STEPS - 1) + [False]


def test_the_appointments_both_parents_read_and_a_new_one_needs_a_calendar(home: Household) -> None:
    def titles() -> set[str]:
        return {one.text for one in desk_of(home).things.values() if one.kind == "appointment"}

    # not health, not a present, not what one of them has alone, not one too far away
    assert titles() == {
        "Flötenstunde Mika",
        "Handwerker im Bad",
        "Schulkonferenz",
        "Training 19h",
        talk_probe.APPOINTMENTS[3][3],
    }
    [moved] = [one for one in desk_of(home).things.values() if one.text == "Schulkonferenz"]
    assert (moved.day, moved.was_on) == (date(2027, 2, 11), date(2027, 2, 10))
    values = {"text": "Kino", "tag": date(2027, 2, 9), "zeit": time(20)}
    act = operations.act_of("eintragen", None, values, desk_of(home))
    assert isinstance(act, Act) and carry_out(home, [act], desk_of(home)) and "Kino" in titles()
    home.conn.execute("DELETE FROM calendar_target")
    assert operations.act_of("eintragen", None, values, desk_of(home)) == "no calendar"


def test_one_thing_gets_no_two_operations_that_exclude_each_other(home: Household) -> None:
    desk = desk_of(home)
    one, other = [thing for thing in desk.things.values() if thing.kind == "step"][:2]
    given = Act("übergeben", one, who="other")
    assert operations.fits(Act("verschieben", one, day=desk.today), [given])
    assert operations.fits(Act("erledigt", other), [given])
    plan = next(thing for thing in desk.things.values() if thing.kind == "plan")
    new = Act("ergänzen", plan, text="Kerzen")
    assert operations.fits(Act("ergänzen", plan, text="Karte"), [new]) and not operations.fits(new, [new])
    assert not operations.fits(Act("erledigt", one), [given]) and not operations.fits(given, [given])


def test_the_prompt_file_holds_the_table_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    assert operations.schema() == gespraech.SCHEMA and operations.instruction() in gespraech.SYSTEM
    monkeypatch.setattr(operations, "TABLE", TABLE[1:])
    assert operations.instruction() not in gespraech.SYSTEM
    monkeypatch.setattr(operations, "NAMES", operations.NAMES[1:])
    assert operations.schema() != gespraech.SCHEMA
