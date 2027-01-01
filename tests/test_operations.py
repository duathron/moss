"""Part W13-1: the table of everything moss can change for a parent (`operations`)."""

import importlib
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest
from test_chat_plans_steps import MODULES, writers

from moss import chat_plans, keep, memory, operations, scheduler, talk_probe
from moss.assign_probe import NOW, Household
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
        "memory.drop_talks",
    },
    "part of an operation of the table": {
        *("memory.forget", "keep.set_done_on", "keep.set_stock", "keep.set_wait", "memory.note_undo"),
        *("memory.end_undo", "memory.settle_questions", "memory.move_plan"),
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
    "talk": "what Claude proposed itself",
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


def view(home: Household) -> set[str]:
    """What both parents have, as short lines: "A" sees all, of "J" the steps, the reminders and the reports."""
    found = set()
    for who, member in (("A", home.writer), ("J", home.other)):
        waits = keep.waits(home.conn, member)
        for one in operations.desk(home.conn, member, home.now).things.values():
            if who == "J" and one.kind not in ("step", "alarm"):
                continue
            last = one.last if one.last != one.day else None
            days = [f"{day:%d.%m.}" for day in (one.day, last) if day is not None]
            until = f"wartet bis {waits[one.number].until:%d.%m.}" if one.is_waiting else ""
            state = one.gone.state if one.gone else memory.marker(home.conn, f"stock-{one.number}") or ""
            at = f"{one.at:%H:%M}" if one.at else ""
            found.add(" ".join(filter(None, (who, one.kind, one.text, *days, at, one.owner or "", until, state))))
        for told in keep.reports(home.conn, member):
            found.add(f"{who} liest {told.what} {memory.find_step(home.conn, member, told.step_id)[2].text}")
    return found


HALL, CAKE, PARTY = "Turnhalle anfragen", "Kuchen für das Buffet backen", "Kindergeburtstag Mika"
GONE = "lösche ich, zurück geht das nicht"
STAYS = ", zurücknehmen kann ich das nicht"
HALL_ROWS = {"A step Turnhalle anfragen 08.02. other", "J step Turnhalle anfragen 08.02. me"}
CAKE_ROWS = {f"{who} step {CAKE} 04.02." for who in "AJ"}
PARTY_ROWS = HALL_ROWS | {
    *("A step Einladungen verteilen 20.02. me", "J step Einladungen verteilen 20.02. other"),
    *("A step Kuchen bestellen 08.03.", "J step Kuchen bestellen 08.03."),
}
LATER = {"08.02.": "15.02.", "20.02.": "27.02.", "08.03.": "15.03."}
# For each row: the thing, the values, the line, what is gone then and what is new
EXPECTED: list[tuple[str, str | None, dict[str, Any], str, set[str], set[str]]] = [
    ("erledigt step", HALL, {}, f"„{HALL}“ ist erledigt", HALL_ROWS, {f"J liest done {HALL}"}),
    ("erledigt alarm", "Fotos abholen", {}, "„Fotos abholen“ ist erledigt", {"A alarm Fotos abholen 26.03. 09:00"},
     set()),
    ("erledigt rhythm", "Papiertonne rausstellen", {"tag": date(2027, 2, 3)},
     "„Papiertonne rausstellen“ ist erledigt, Mi 03.02.", {"A rhythm Papiertonne rausstellen 03.02."}, set()),
    ("streichen step", CAKE, {}, f"„{CAKE}“ fällt weg", CAKE_ROWS, set()),
    ("streichen alarm", "Fotos abholen", {}, "Die Erinnerung „Fotos abholen“ fällt weg",
     {"A alarm Fotos abholen 26.03. 09:00"}, set()),
    ("streichen plan", PARTY, {}, f"Den ganzen Plan „{PARTY}“ {GONE}", {f"A plan {PARTY} 13.03.", *PARTY_ROWS}, set()),
    ("streichen stock", "Katzenfutter", {}, f"Den Vorrat „Katzenfutter“ {GONE}", {"A stock Katzenfutter"}, set()),
    ("streichen rhythm", "Papiertonne rausstellen", {}, f"Das Regelmäßige „Papiertonne rausstellen“ {GONE}",
     {"A rhythm Papiertonne rausstellen 03.02."}, set()),
    ("streichen thought", None, {}, f"Den Gedanken „Schwimmkurs für den Sommer suchen“ {GONE}",
     {"A thought Schwimmkurs für den Sommer suchen offered"}, set()),
    ("streichen absence", None, {}, f"Den Eintrag „Jonas ist weg“ {GONE}",
     {"A absence Jonas ist weg 15.02. 19.02. other"}, set()),
    ("streichen appointment", "Flötenstunde Mika", {},
     "„Flötenstunde Mika“ am Do 04.02. fällt aus, im Kalender bitte selbst ändern",
     {"A appointment Flötenstunde Mika 04.02. 17:00"}, set()),
    ("verschieben appointment", "Flötenstunde Mika", {"tag": date(2027, 2, 9), "zeit": time(16)},
     "„Flötenstunde Mika“ vom Do 04.02. ist jetzt am Di 09.02. um 16:00 Uhr, im Kalender bitte selbst ändern",
     {"A appointment Flötenstunde Mika 04.02. 17:00"}, {"A appointment Flötenstunde Mika 09.02. 16:00"}),
    ("verschieben step", HALL, {"tag": date(2027, 2, 12)}, f"„{HALL}“ ist dann am Fr 12.02. dran", HALL_ROWS,
     {f"A step {HALL} 12.02. other", f"J step {HALL} 12.02. me", f"J liest moved {HALL}"}),
    ("verschieben alarm", "Fotos abholen", {"zeit": time(17)}, "„Fotos abholen“ kommt am Fr 26.03. um 17:00 Uhr",
     {"A alarm Fotos abholen 26.03. 09:00"}, {"A alarm Fotos abholen 26.03. 17:00"}),
    ("verschieben plan", PARTY, {"tag": date(2027, 3, 20)},
     f"Der Plan „{PARTY}“ ist dann am Sa 20.03., offene Schritte rücken mit, Fristen bleiben{STAYS}",
     {f"A plan {PARTY} 13.03.", *PARTY_ROWS},
     {f"A plan {PARTY} 20.03.", *(one.replace(day, LATER[day]) for one in PARTY_ROWS for day in LATER if day in one)}),
    ("übergeben step", HALL, {"person": "me"}, f"„{HALL}“: Das machst du", HALL_ROWS,
     {f"A step {HALL} 08.02. me", f"J step {HALL} 08.02. other", f"J liest assigned {HALL}"}),
    ("übergeben step", CAKE, {"person": "other"}, f"„{CAKE}“: Das macht Jonas", CAKE_ROWS,
     {f"A step {CAKE} 04.02. other", f"J step {CAKE} 04.02. me", f"J liest assigned {CAKE}"}),
    ("übergeben step", CAKE, {"person": "both"}, f"„{CAKE}“: Das macht ihr beide", set(), {f"J liest assigned {CAKE}"}),
    ("übergeben alarm", "Fotos abholen", {"person": "other"}, "Die Erinnerung „Fotos abholen“ geht an Jonas",
     {"A alarm Fotos abholen 26.03. 09:00"}, {"J alarm Fotos abholen 26.03. 09:00"}),
    ("warten step", CAKE, {}, f"„{CAKE}“ wartet, ich frage am Fr 05.02. nach", CAKE_ROWS,
     {f"{one} wartet bis 05.02." for one in CAKE_ROWS}),
    ("weiter step", "Reisepass beantragen", {}, "„Reisepass beantragen“ wartet nicht mehr",
     {f"{who} step Reisepass beantragen 25.02. wartet bis 12.02." for who in "AJ"},
     {f"{who} step Reisepass beantragen 25.02. wartet bis 01.02." for who in "AJ"}),
    *(
        (f"{name} stock", "Katzenfutter", {}, f"„Katzenfutter“ ist {name}", {"A stock Katzenfutter"},
         {f"A stock Katzenfutter {state}-2027-02-02"})
        for name, state in (("bestellt", 1), ("wieder da", 2), ("leer", 3))
    ),
    ("annehmen proposal", "Ostsee über Ostern", {}, "„Ostsee über Ostern“ ({n}) plane ich ein",
     {"A proposal Ostsee über Ostern 27.03."},
     {"A plan Ostsee über Ostern 27.03. 30.03.", *(f"{who} step Unterkunft suchen 20.02." for who in "AJ")}),
    ("ablehnen proposal", "Ostsee über Ostern", {}, f"„Ostsee über Ostern“ ({{n}}) fällt weg{STAYS}",
     {"A proposal Ostsee über Ostern 27.03."}, set()),
    ("behalten thought", None, {}, "Den Gedanken „Schwimmkurs für den Sommer suchen“ behalte ich",
     {"A thought Schwimmkurs für den Sommer suchen offered"}, {"A thought Schwimmkurs für den Sommer suchen kept"}),
    ("erinnern", None, {"tag": date(2027, 2, 4), "zeit": time(17), "text": "Eis", "person": "both"},
     "Ich erinnere euch beide am Do 04.02. um 17:00 Uhr: „Eis“", set(),
     {f"{who} alarm Eis 04.02. 17:00" for who in "AJ"}),
    ("erinnern", None, {"tag": date(2027, 2, 4), "zeit": time(17), "text": "Eis", "person": "other"},
     "Ich erinnere Jonas am Do 04.02. um 17:00 Uhr: „Eis“", set(), {"J alarm Eis 04.02. 17:00"}),
    ("merken", None, {"text": "Eis"}, "Ich merke mir „Eis“", set(), set()),  # of one parent alone: it never goes out
    ("abwesend", None, {"tag": date(2027, 2, 4), "bis": date(2027, 2, 7)}, "Du bist weg: Do 04.02. bis So 07.02.",
     set(),
     {"A absence Anna ist weg 04.02. 07.02. me"}),
    ("abwesend", None, {"tag": date(2027, 2, 4), "person": "other"}, "Jonas ist weg: Do 04.02.", set(),
     {"A absence Jonas ist weg 04.02. other"}),
    ("eintragen", None, {"tag": date(2027, 2, 4), "zeit": time(20), "ende": time(22), "text": "Kino"},
     "„Kino“ kommt in euren Kalender, ihr seht es beide: Do 04.02., 20:00 bis 22:00 Uhr",
     set(), {"A appointment Kino 04.02. 20:00"}),
    ("ergänzen plan", PARTY, {"text": "Eis", "tag": date(2027, 2, 9), "person": "other"},
     f"Neu bei „{PARTY}“: „Eis“, bis Di 09.02., das macht Jonas", set(),
     {"A step Eis 09.02. other", "J step Eis 09.02. me"}),
    ("mitdenken", None, {"text": "Umzug"}, "„Umzug“", set(), set()),
]  # fmt: skip


def act_for(desk: Desk, row: str, text: str | None, values: dict[str, Any]) -> Act:
    name, _, kind = row.rpartition(" ") if row.split()[-1] in {kind for _, kind in ROWS} else (row, "", "")
    found = [one for one in desk.things.values() if one.kind == kind and text in (None, one.text)]
    act = operations.act_of(name, found[0] if kind else None, values, desk)
    assert isinstance(act, Act), act
    return act


def test_every_row_does_what_its_line_says_and_nothing_else() -> None:
    options, gathered, done = set(), set(), set()
    for name, text, values, line, gone, new in EXPECTED:
        with talk_probe.household() as home:
            desk = desk_of(home)
            act, before, was = act_for(desk, name, text, values), view(home), dump(home)
            row = operations.row_of(act)
            for call in row.calls(act, desk):
                options |= {one.action for one in call.values[1]} if call.store == "keep.carry_out_options" else set()
                gathered |= {call.values[1].kind} if call.store == "keep.carry_out" else set()
            number = "" if act.thing is None else act.thing.number
            assert operations.line(act, desk) == line.format(n=number)
            assert carry_out(home, [act], desk), name
            after = view(home)
            assert (before - after, after - before) == (gone, new), name
            assert (dump(home) == was) is (act.name == operations.THINK_ALONG), name
            done.add((row.name, row.kind))
            again = {"wieder da", "bestellt", "leer", "warten"}  # may be said twice
            if act.thing is not None and row.ends and act.name not in again:
                assert operations.calls([act], desk_of(home)) == CHANGED
    assert done == set(ROWS)
    assert options == {*get_args(memory.OptionAction)}
    assert gathered == {*get_args(memory.GatheredKind)} - {*GATHERED_LEFT_OUT}


def thing(desk: Desk, text: str, kind: str = "step") -> operations.Thing:
    return next(one for one in desk.things.values() if (one.text, one.kind) == (text, kind))


def test_what_is_done_ends_the_reminder_about_it_too(home: Household) -> None:
    for text in ("Turnhalle anfragen", "Katzenfutter bestellen", "Blumen bestellen"):
        scheduler.add_reminder(home.conn, home.writer, text, NOW + timedelta(days=2))
    desk = desk_of(home)
    wanted = [Act("erledigt", thing(desk, HALL)), Act("bestellt", thing(desk, "Katzenfutter", "stock"))]
    assert all(operations.line(act, desk).endswith(", die Erinnerung daran auch") for act in wanted)
    assert carry_out(home, wanted, desk)
    left = {one.text for one in desk_of(home).things.values() if one.kind == "alarm"}
    assert "Blumen bestellen" in left and not left & {HALL, "Katzenfutter bestellen"}


def test_a_line_tells_two_things_with_the_same_words_apart(home: Household) -> None:
    desk = desk_of(home)
    cake = thing(desk, "Kuchen bestellen")
    scheduler.add_reminder(home.conn, home.writer, "Kuchen bestellen", NOW + timedelta(days=3))
    memory.add_step(
        home.conn, home.writer, thing(desk, "Fasching in der Kita", "plan").number, "Kuchen bestellen", home.now
    )
    now = desk_of(home)
    assert operations.line(Act("erledigt", cake), desk) == "„Kuchen bestellen“ ist erledigt"
    lines = {
        operations.line(Act("erledigt", one), now).partition("“ ")[2]
        for one in now.things.values()
        if one.text == cake.text
    }
    assert lines == {
        "(Kindergeburtstag Mika, Mo 08.03.) ist erledigt, die Erinnerung daran auch",
        "(Fasching in der Kita, Fr 05.02.) ist erledigt, die Erinnerung daran auch",
        "(Erinnerung, Fr 05.02., 20:15 Uhr) ist erledigt",
    }


def test_one_yes_works_in_every_order(home: Household) -> None:
    """The last open step is done, and the plan gets a new one and another day: done first, the plan would be over."""
    desk = desk_of(home)
    plan, step = thing(desk, "Ausflug an den See", "plan"), thing(desk, "Picknick planen")
    wanted = [Act("erledigt", step), Act("verschieben", plan, date(2027, 4, 16)), Act("ergänzen", plan, text="Eis")]
    assert operations.misfit(wanted[0], wanted[1:]) is None and carry_out(home, wanted, desk)
    now = desk_of(home)
    assert thing(now, "Eis").day == thing(now, plan.text, "plan").day == date(2027, 4, 16)
    whole = Act("streichen", plan)
    assert operations.misfit(whole, [Act("erledigt", step)]) == operations.misfit(Act("erledigt", step), [whole])
    assert operations.misfit(whole, [Act("erledigt", step)]) == "beside another"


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
    for day, text in ((None, "Blumen besorgen"), (named, "Torte abholen")):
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
    desk, misfit = desk_of(home), operations.misfit
    one, other, plan = thing(desk, HALL), thing(desk, CAKE), thing(desk, PARTY, "plan")
    given, new = Act("übergeben", one, who="other"), Act("ergänzen", plan, text="Kerzen")
    assert misfit(Act("verschieben", one, day=desk.today), [given]) is misfit(Act("erledigt", other), [given]) is None
    assert misfit(Act("ergänzen", plan, text="Karte"), [new]) is None and misfit(new, [new]) == "twice"
    assert misfit(Act("erledigt", one), [given]) == misfit(Act("übergeben", one, who="me"), [given]) == "beside another"
    mine = Act("erinnern", day=desk.today, at=time(21), text="Eis", who="me")
    assert misfit(replace(mine, who="other"), [mine]) is None  # the same for the other parent


def test_the_prompt_file_holds_the_table_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    assert operations.schema() == gespraech.SCHEMA and operations.instruction() in gespraech.SYSTEM
    monkeypatch.setattr(operations, "TABLE", TABLE[1:])
    assert operations.instruction() not in gespraech.SYSTEM
    monkeypatch.setattr(operations, "NAMES", operations.NAMES[1:])
    assert operations.schema() != gespraech.SCHEMA
