"""What the filter hid in a request stays hidden in every text made from its answer (part filter-3)."""

import re
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, NOW
from memory_world import active, add, dump, set_status
from test_own_words import again
from thinking_store import (
    DOOR,
    TARGET,
    TODAY,
    Fake,
    answer,
    content,
    family_store,
    link,
    plan,
    put_in_place,
    tag,
)
from thinking_world import idea, outlook_answer, question
from thinking_world import step as any_step

from moss import chat_plans, claude, memory, privacy, thinking
from moss.memory import SHARED, Fact, Step, Word
from moss.privacy import Filtered, Name, NotSent, Piece
from moss.thinking import Order, day_text

# an order of a parent, what the filter must hide in it, a step Claude writes about it
CASES = [
    ("Theater am 20.2. mit Frau Sommer", "Sommer", "{} anrufen"),
    ("Theater am 20.2. mit Frau Vogel", "Vogel", "{}s Kuchen abholen"),  # with an ending
    ("Theater am 20.2. mit Frau Koch", "Koch", "mit {} reden"),
    ("Theater am 20.2. in der Lange Gasse 7", "Lange Gasse 7", "Karten in der {} holen"),
    ("Theater am 20.2., Telefon 0203 555 0123", "0203 555 0123", "{} anrufen"),
    ("Theater am 20.2., Geburtstag am 10. oder 11. Februar", "10. oder 11. Februar", "Alles bis {} klären"),
    ("Theater am 20.2., Silke hat am 10.2. Geburtstag", "10.2.", "Alles bis {} klären"),
    ("Theater am 20.2., Karla wird am 10.2. sieben", "10.2.", "Alles bis {} klären"),
]


def step(text: str, tag: str = "2027-02-01") -> dict[str, Any]:
    return any_step(text, tag)


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    chat_plans._states.clear()
    for c in family_store(tmp_path):
        link(c, "Erika Muster", "Jonas Muster")
        yield c
    chat_plans._states.clear()


def think(conn: sqlite3.Connection, asked: Fake, text: str, value: str, about: str, private: bool = False) -> int:
    """The number of a plan with a step that has the hidden value in it, as Claude gives it back."""
    asked.answers.append(lambda sent: answer(step(about.format(tag(sent, value))), fragen=[question("Wer kommt?")]))
    result = thinking.think(conn, DOOR, Order(text, "person", TARGET, private), (), asked_by=M1, now=NOW)
    assert result.cause is None
    number = result.number or result.private[0][1]
    assert number is not None and about.format(value) in [s.text for s in content(conn, number, M1).steps]
    return number


def week(conn: sqlite3.Connection, asked: Fake) -> str:
    asked.answers.append(outlook_answer())
    thinking.judge(conn, DOOR, thinking.outlook(conn, (), NOW).blocks[0], (), NOW)
    return asked.text


def prepared(conn: sqlite3.Connection, asked: Fake, number: int, order: str) -> str:
    asked.answers.append("net")
    thinking.prepare(conn, DOOR, number, order, asked_by=M1, now=NOW)
    return asked.text


# ---- every later request ----


@pytest.mark.parametrize(("text", "value", "about"), CASES)
def test_it_stays_hidden_in_every_later_run(
    conn: sqlite3.Connection, asked: Fake, text: str, value: str, about: str
) -> None:
    number = think(conn, asked, text, value, about)
    other = add(conn, plan("Zoo"))
    for sent in (
        again(conn, asked, number),
        again(conn, asked, other),
        week(conn, asked),
        prepared(conn, asked, number, f"Schreib etwas über {value}"),
    ):
        assert value not in sent


@pytest.mark.parametrize(("text", "value", "about"), CASES[:3])
def test_null_control_without_the_note_it_leaves(
    conn: sqlite3.Connection, asked: Fake, text: str, value: str, about: str
) -> None:
    number = think(conn, asked, text, value, about)
    conn.execute("DELETE FROM hidden_value")  # as in a database from before this part
    assert value in again(conn, asked, number)


@pytest.mark.parametrize("form", ["Sommers", "sommer", "Sommern", "SOMMER"])
def test_another_form_of_the_word_written_by_claude_itself(conn: sqlite3.Connection, asked: Fake, form: str) -> None:
    asked.answers.append(answer(step(f"{form} Kuchen loben"), fragen=[]))
    order = Order("Theater am 20.2. mit Frau Sommer", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    assert "sommer" not in again(conn, asked, number).lower()


def test_an_answer_of_a_parent_in_this_plan_and_nowhere_else(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    assert "UNBEKANNT_1 kommt später" in again(conn, asked, number, "Sommer kommt später")
    other = add(conn, plan("Ferien im Sommer"))
    text = again(conn, asked, other)
    assert "Ferien im Sommer" in text and "UNBEKANNT_1 anrufen" in text


def test_it_has_the_same_number_as_the_name_with_its_title(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    text = again(conn, asked, number, "Frau Sommer kommt später")
    assert "UNBEKANNT_1 anrufen" in text and "Frau UNBEKANNT_1 kommt später" in text


@pytest.mark.parametrize("day", ["20.2.", "20.02.", "20. Februar"])
def test_a_hidden_day_that_is_the_day_of_the_plan(conn: sqlite3.Connection, asked: Fake, day: str) -> None:
    order = Order(f"Theater, Silke hat am {day} Geburtstag", "person", TARGET, False)
    asked.answers.append(answer(step("Karten holen"), fragen=[]))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    assert ("DATUM", "20.2.") in memory.hidden_values(conn, SHARED)[number]
    text = again(conn, asked, add(conn, plan("Zoo", target_on=date(2027, 3, 6))))
    assert "20.02." not in text and "Theater, in etwa 5 Wochen\nSchritt: Karten holen, offen\n" in text
    assert "DATUM_1" in prepared(conn, asked, number, "Schreib eine Karte")


def test_a_listed_person_with_two_names_stays_one_person(conn: sqlite3.Connection, asked: Fake) -> None:
    """The answer brings "Mika Muster" back. As a note it was a second child, unknown to the family and without age."""

    def reply(sent: Filtered) -> dict[str, Any]:
        return answer(step(f"Karte für {tag(sent, 'Mika Muster')} kaufen"), fragen=[])

    asked.answers.append(reply)
    order = Order("Theater mit Mika Muster, Mikas Geburtstag am 4.11.", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    text = again(conn, asked, number, "Mika mag Popcorn")
    assert "Karte für KIND_1 kaufen" in text and "KIND_1 mag Popcorn" in text and "('KIND_1', 5)" in text
    assert "KIND_2" not in text


def test_the_day_of_the_plan_that_is_a_birthday_is_told_as_a_distance(conn: sqlite3.Connection, asked: Fake) -> None:
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    asked.answers.append(answer(step("Karten holen"), fragen=[]))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    first = asked.text
    assert number is not None
    for text in (first, again(conn, asked, number)):
        assert "in etwa 5 Wochen" in text and "20.02." not in text and "Samstag" not in text and "36" not in text


def test_steps_counted_from_a_day_that_claude_knows_only_roughly(conn: sqlite3.Connection, asked: Fake) -> None:
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    steps = [step("Heute", "Zieltag minus 99"), step("Torte", "Zieltag minus 7"), step("Fest", "Zieltag minus 0")]
    asked.answers.append(answer(*steps, step("Falsch", "Zieltag minus eins"), fragen=[], zieltag=None))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    found = {s.text: s.due_on for s in content(conn, number).steps}
    assert found == {"Heute": TODAY + timedelta(days=1), "Torte": date(2027, 2, 13), "Fest": TARGET}
    assert "20.02." not in again(conn, asked, number)


GUESS = TODAY + timedelta(days=35)  # what "in etwa 5 Wochen" tells


def as_told(sent: Filtered, counts_all: bool) -> list[dict[str, Any]]:
    """The old steps as Claude may write them: with the day it reads, or counted back from the rough target."""
    steps = []
    for number, text in enumerate(sent.texts, 1):
        if text.startswith("Bisheriger Schritt: "):
            title, _, when = text.removeprefix("Bisheriger Schritt: ").partition(", ")
            found = re.search(r"(\d\d)\.(\d\d)\.(\d{4})", when)
            day = date(int(found[3]), int(found[2]), int(found[1])) if found else None
            back = f"Zieltag minus {0 if day is None else (GUESS - day).days}"
            steps.append(any_step(title, back if day is None or counts_all else f"{day}", ersetzt=number))
    return steps


@pytest.mark.parametrize("counts_all", [False, True])
@pytest.mark.parametrize("numbered", [True, False])
def test_no_old_step_moves_when_the_plan_is_thought_through_again(
    conn: sqlite3.Connection, asked: Fake, counts_all: bool, numbered: bool
) -> None:
    first = [step("Einladen", "Zieltag minus 21"), step("Aufbauen", "Zieltag minus 0")]
    asked.answers.append(answer(*first, fragen=[], zieltag=None))
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    old = {s.text: s.due_on for s in content(conn, number).steps}
    assert old == {"Einladen": date(2027, 1, 30), "Aufbauen": TARGET}

    def reply(sent: Filtered) -> dict[str, Any]:
        steps = [s if numbered else s | {"ersetzt": None} for s in as_told(sent, counts_all)]
        return answer(*steps, step("Torte", " zieltag minus 7 Tage "), fragen=[], zieltag=None)

    asked.answers.append(reply)
    result = thinking.refine(conn, DOOR, number, ["Karla mag Schokolade"], (), asked_by=M1, now=NOW)
    told = "\n".join(asked.sent[-1].texts)
    assert "Einladen, offen\n" in told and "Aufbauen, offen\n" in told  # their days would tell the target
    assert result.number is not None
    now = {s.text: s.due_on for s in content(conn, result.number).steps}
    assert now == old | {"Torte": date(2027, 2, 13)}


@pytest.mark.parametrize("numbered", [True, False])
def test_an_old_step_that_is_over_or_stands_there_twice(
    conn: sqlite3.Connection, asked: Fake, monkeypatch: pytest.MonkeyPatch, numbered: bool
) -> None:
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    texts = [("Alt", "Zieltag minus 35"), ("Putzen", "Zieltag minus 21"), ("Putzen", "Zieltag minus 14")]
    asked.answers.append(answer(*(step(*one) for one in texts), fragen=[], zieltag=None))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None

    def reply(sent: Filtered) -> dict[str, Any]:
        steps = [s if numbered else s | {"ersetzt": None} for s in as_told(sent, True)]
        return answer(*steps, step("Neu", "Zieltag minus 1"), fragen=[])

    asked.answers.append(reply)
    monkeypatch.setattr("thinking_store.TODAY", date(2027, 1, 17))
    result = thinking.refine(conn, DOOR, number, ["Ja"], (), asked_by=M1, now=NOW + 2 * 86400)
    assert result.number is not None
    found = [(s.text, s.due_on.day) for s in content(conn, result.number).steps]
    assert ("Alt", 17) in found and [day for text, day in found if text == "Putzen"] == [30, 6]


def test_a_parent_moves_an_old_step(conn: sqlite3.Connection, asked: Fake) -> None:
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    asked.answers.append(answer(step("Aufbauen", "Zieltag minus 0"), fragen=[], zieltag=None))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    for reply, claude_says, day in (
        ("Aufbauen lieber am 18.2.", "2027-02-18", date(2027, 2, 18)),
        ("Lieber abends", "2027-02-19", date(2027, 2, 18)),  # nobody has named this day, the step was told with its own
    ):
        says = claude_says if reply[0] == "A" else "Zieltag minus 1"

        def rewritten(sent: Filtered, says: str = says) -> dict[str, Any]:
            return answer(any_step("Aufbauen", says, ersetzt=as_told(sent, True)[0]["ersetzt"]), fragen=[])

        asked.answers.append(rewritten)
        number = thinking.refine(conn, DOOR, number, [reply], (), asked_by=M1, now=NOW).number
        assert number is not None and [s.due_on for s in content(conn, number).steps] == [day]


@pytest.mark.parametrize("says", ["2027-02-05", "Zieltag minus 14", "Zieltag minus 15"])
def test_a_deadline_of_the_text_never_moves_without_a_word(conn: sqlite3.Connection, asked: Fake, says: str) -> None:
    order = Order("Fest am 20.2., Karla wird am 20.2. sieben. Anmeldung bis 5.2.", "text", TARGET, False)
    asked.answers.append(answer(step("Anmelden", says), fragen=[], zieltag=None))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    found = content(conn, number)
    on_its_day = [s.due_fixed for s in found.steps if s.due_on == date(2027, 2, 5)] == [True]
    asks = any(q.startswith(thinking.NOT_PLANNED) and "05.02.2027" in q for q in found.questions)
    assert on_its_day == (says == "2027-02-05") and asks != on_its_day


def test_only_a_step_on_the_target_day_itself_is_sure(conn: sqlite3.Connection, asked: Fake) -> None:
    order = Order("Fest, Karla wird am 20.2. sieben", "person", TARGET, False)
    steps = step("Aufbauen", "Zieltag minus 0"), step("Backen", "Zieltag minus 1")
    asked.answers.append(answer(*steps, fragen=[], zieltag=None))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    assert {s.text: s.due_fixed for s in content(conn, number).steps} == {"Aufbauen": True, "Backen": False}


def test_an_old_step_in_new_words_keeps_its_day(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, "Fest, Karla wird am 20.2. sieben", "Karla", "{} einladen")
    asked.answers.append(
        lambda sent: answer(as_told(sent, True)[0] | {"text": "Einladungen verteilen"}, fragen=[], zieltag=None)
    )
    result = thinking.refine(conn, DOOR, number, ["Ja"], (), asked_by=M1, now=NOW)
    assert result.number is not None
    assert [s.due_on for s in content(conn, result.number).steps] == [date(2027, 2, 1)]


def test_a_target_that_claude_leaves_out_stays(conn: sqlite3.Connection, asked: Fake) -> None:
    number = add(conn, plan("Zoo", target_fixed=False))
    asked.answers.append(answer(step("Neu"), fragen=[], zieltag=None))
    result = thinking.refine(conn, DOOR, number, ["Ja"], (), asked_by=M1, now=NOW)
    assert day_text(TARGET) in asked.text
    assert result.number is not None and content(conn, result.number).target_on == TARGET


@pytest.mark.parametrize("says", [None, "2027-02-10"])
def test_a_proposed_day_on_a_birthday_stays(conn: sqlite3.Connection, asked: Fake, says: str | None) -> None:
    """Oma Erna is born on a 13 February, so Claude hears the day of the plan only roughly."""
    day = date(2027, 2, 13)
    steps = (Step("Karten kaufen", date(2027, 2, 1), False, "open"),)
    number = add(conn, plan("Wintermarkt", target_on=day, target_fixed=False, steps=steps))
    asked.answers.append(answer(step("Neu", "Zieltag minus 5"), fragen=[], zieltag=says))
    result = thinking.refine(conn, DOOR, number, ["Wir gehen zu viert"], (), asked_by=M1, now=NOW)
    assert "13.02." not in asked.text and result.number is not None
    found = content(conn, result.number)
    assert found.target_on == day and [s.due_on for s in found.steps] == [date(2027, 2, 8)]
    asked.answers.append(answer(step("Neu", "Zieltag minus 5"), fragen=[], zieltag=says))
    pick = thinking.Idea("Eislaufen", "Eislaufen", "season", day, "", None, None)
    result = thinking.think_pick(conn, DOOR, pick, (), NOW)
    assert result.number is not None and content(conn, result.number).target_on == day


def test_the_day_of_any_other_plan_is_told(conn: sqlite3.Connection, asked: Fake) -> None:
    think(conn, asked, "Theater mit Karla am 20.2.", "Karla", "{} fragen")
    assert "Samstag, 20.02.2027" in asked.text and "in etwa" not in asked.text


# ---- what a parent does with the plan ----


def test_a_name_of_the_order_that_the_plan_does_not_have(conn: sqlite3.Connection, asked: Fake) -> None:
    asked.answers.append(answer(step("Karten holen"), fragen=[]))
    order = Order("Theater am 20.2. mit Frau Vogel", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    assert "UNBEKANNT_1 kommt später" in again(conn, asked, number, "Vogel kommt später")
    steps = (Step("Vogel fragen", TARGET, True, "open"),)
    old = content(conn, number)
    new = memory.propose_change(conn, M1, number, replace(old, steps=steps), health=False, now=NOW)
    assert "UNBEKANNT_1 fragen" in again(conn, asked, new)


def test_a_question_that_the_plan_no_longer_has(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    asked.answers.append("net")
    thinking.refine(conn, DOOR, number, [("Kommt Sommer mit?", "ja")], (), asked_by=M1, now=NOW)
    assert "Kommt UNBEKANNT_1 mit?" in asked.text


def test_the_note_of_last_year_for_the_same_occasion(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    set_status(conn, number, "active")
    memory.set_note(conn, M1, number, "Sommer früher fragen", health=False)
    conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (NOW, number))
    asked.answers.append(answer(step("Karten holen"), fragen=[]))
    thinking.think(conn, DOOR, Order("Theater am 20.2.", "person", TARGET, False), (), asked_by=M1, now=NOW)
    assert "UNBEKANNT_1 früher fragen" in asked.text and "Sommer" not in asked.text


def test_an_answer_about_the_extension_of_a_running_plan(conn: sqlite3.Connection, asked: Fake) -> None:
    number = active(conn, plan())
    asked.answers.append(lambda sent: answer(step(f"{tag(sent, 'Vogel')} fragen", "2027-02-10"), fragen=[]))
    new = thinking.refine(conn, DOOR, number, ["Frau Vogel hilft"], (), asked_by=M1, now=NOW).number
    assert new not in (None, number) and memory.hidden_values(conn, SHARED).keys() == {new}
    assert "UNBEKANNT_1 kommt später" in again(conn, asked, number, "Vogel kommt später")


# ---- the notes themselves ----


def test_notes_are_added_and_cover_the_note_and_the_days_of_the_steps(conn: sqlite3.Connection) -> None:
    steps = (Step("Karten holen", date(2027, 2, 10), True, "open"),)
    number = active(conn, plan("Besuch bei Vogel", steps=steps, note="Sommer früher fragen"))
    for text in ("Frau Vogel", "Frau Sommer", "Karla wird am 10.2. sieben"):
        memory.mark_plan(conn, SHARED, number, {}, outgoing(piece(text)))
    notes = memory.hidden_values(conn, SHARED)[number]
    assert notes == (("DATUM", "10.2."), ("UNBEKANNT", "Sommer"), ("UNBEKANNT", "Vogel"))


def test_a_step_changed_by_a_parent(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    old = content(conn, number)
    steps = (replace(old.steps[0], id=None, text="Sommer vor dem Fest fragen"),)
    new = memory.propose_change(conn, M1, number, replace(old, steps=steps), health=False, now=NOW)
    assert "UNBEKANNT_1 vor dem Fest fragen" in again(conn, asked, new)
    steps = (Step("Karten kaufen", TARGET, True, "open"),)
    gone = memory.propose_change(conn, M1, new, replace(old, steps=steps), health=False, now=NOW)
    assert memory.hidden_values(conn, SHARED).get(gone) is None  # never more than what the plan holds itself


def test_a_second_run_keeps_the_note(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    asked.answers.append(lambda sent: answer(step(f"{tag(sent, 'Sommer')} einladen"), fragen=[]))
    new = thinking.refine(conn, DOOR, number, ["Mehr Ideen"], (), asked_by=M1, now=NOW).number
    assert new is not None and content(conn, new).steps[0].text == "Sommer einladen"
    assert "UNBEKANNT_1 einladen" in again(conn, asked, new)


def test_a_private_plan_that_is_shared(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0], private=True)
    assert memory.hidden_values(conn, SHARED) == {}
    memory.set_marker(conn, f"guessed-{number}", "1")
    shared = memory.share(conn, M1, number, NOW)
    assert "UNBEKANNT_1 anrufen" in again(conn, asked, shared)


def test_a_note_for_next_year(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    set_status(conn, number, "active")
    memory.set_note(conn, M1, number, "Sommer früher fragen", health=False)
    assert "UNBEKANNT_1 früher fragen" in again(conn, asked, add(conn, plan("Zoo")))


def test_it_is_there_after_a_restart(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    path = conn.execute("PRAGMA database_list").fetchall()[0][2]
    later = sqlite3.connect(path)
    try:
        assert memory.hidden_values(later, SHARED) == {number: (("UNBEKANNT", "Sommer"),)}
    finally:
        later.close()


def test_a_later_yes_opens_the_word_again(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    set_status(conn, add(conn, Word("Sommer")), "active")
    assert "Sommer anrufen" in again(conn, asked, number)


def test_a_listed_name_that_is_forgotten_stays_hidden(conn: sqlite3.Connection, asked: Fake) -> None:
    name = active(conn, Fact("person", "Rose Klein", role="other"))
    number = think(conn, asked, "Theater am 20.2. mit Rose Klein", "Rose Klein", "{} anrufen")
    memory.forget(conn, M1, entry_id=name)
    text = again(conn, asked, number)
    assert "Rose" not in text and "Klein" not in text


def test_a_name_that_is_only_inside_a_word_of_the_plan_is_not_kept(conn: sqlite3.Connection, asked: Fake) -> None:
    """Else a forgotten name would live on in the note of a plan that never had it."""
    name = active(conn, Fact("person", "Rose Quimbel", role="other"))
    asked.answers.append(answer(step("Großes Prosecco-Regal holen"), step("Rosenkohl kaufen"), fragen=[]))
    order = Order("Theater am 20.2. mit Rose Quimbel", "person", TARGET, False)
    assert thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number is not None
    memory.forget(conn, M1, entry_id=name)
    assert memory.hidden_values(conn, SHARED) == {} and not any("Quimbel" in line for line in dump(conn))


def test_a_forgotten_plan_takes_its_notes_along(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, *CASES[0])
    assert any("hidden_value" in line and "Sommer" in line for line in dump(conn))
    memory.forget(conn, M1, entry_id=number)
    assert not any("Sommer" in line for line in dump(conn))


# ---- the week ----


def test_an_idea_of_the_week_and_the_plan_made_from_it(conn: sqlite3.Connection, asked: Fake) -> None:
    add(conn, plan("Besuch bei Frau Sommer"))

    def reply(sent: Filtered) -> dict[str, Any]:
        name = tag(sent, "Sommer")
        return outlook_answer(idea(titel=f"{name} einladen", anlass=f"{name} einladen", zieltag="2027-03-06"))

    asked.answers.append(reply)
    found = thinking.judge(conn, DOOR, thinking.outlook(conn, (), NOW).blocks[0], (), NOW)
    [one] = found.ideas
    assert one.title == "Sommer einladen" and one.hidden == (("UNBEKANNT", "Sommer"),)
    asked.answers.append(lambda sent: answer(step(f"{tag(sent, 'Sommer')} anrufen"), zieltag="2027-03-06", fragen=[]))
    number = thinking.think_pick(conn, DOOR, one, (), NOW).number
    assert "UNBEKANNT_1 einladen" in asked.text and number is not None
    assert "UNBEKANNT_1 anrufen" in again(conn, asked, number)


def test_an_idea_keeps_what_stands_in_its_occasion_its_reason_and_on_its_day(
    conn: sqlite3.Connection, asked: Fake
) -> None:
    add(conn, plan("Besuch bei Frau Sommer, Frau Vogel und Karla, Karla wird am 6.3. sieben"))

    def reply(sent: Filtered) -> dict[str, Any]:
        about, why = f"Besuch bei {tag(sent, 'Sommer')}", f"{tag(sent, 'Vogel')} fragt schon."
        return outlook_answer(idea(titel="Kuchen backen", anlass=about, warum_jetzt=why, zieltag="2027-03-06"))

    asked.answers.append(reply)
    [one] = thinking.judge(conn, DOOR, thinking.outlook(conn, (), NOW).blocks[0], (), NOW).ideas
    assert one.hidden == (("DATUM", "6.3."), ("UNBEKANNT", "Sommer"), ("UNBEKANNT", "Vogel"))


# ---- the filter and the door ----

LENA = Name("person", "Lena Muster", (), "kind", None)


def outgoing(*pieces: Piece) -> Filtered:
    sent = privacy.outgoing(
        "durchdenken", pieces, names=[LENA], plain_words=(), asked_by=None, today=TODAY, birthday=None
    )
    assert isinstance(sent, Filtered)
    return sent


def piece(text: str, *hidden: tuple[str, str], own: tuple[str, ...] = ()) -> Piece:
    return Piece(text=text, private=False, health=False, creator=0, own=own, hidden=hidden)


def test_hidden_wins_over_claudes_own_word() -> None:
    sent = outgoing(piece("Bastelkrempel besorgen", ("UNBEKANNT", "Bastelkrempel"), own=("bastelkrempel",)))
    assert sent.texts == ("UNBEKANNT_1 besorgen",) and sent.own == ((),)


def is_safe(sent: Filtered, hidden: Any) -> bool:
    body = claude.request_bytes("durchdenken", sent, TODAY)
    return claude._is_safe(body, "durchdenken", (LENA,), (), TODAY, sent.own, hidden)


@pytest.mark.parametrize(
    ("text", "note"), [("Sommers Kuchen", ("UNBEKANNT", "Sommer")), ("Geschenk bis 3.4.", ("DATUM", "3.4."))]
)
def test_the_door_knows_the_notes_too(text: str, note: tuple[str, str]) -> None:
    clear = outgoing(piece(text), piece("Ferien im Sommer"))
    noted = outgoing(piece(text, note), piece("Ferien im Sommer"))
    assert clear.texts[0] == text and noted.texts[0] != text and noted.texts[1] == "Ferien im Sommer"
    assert is_safe(noted, noted.hidden) and is_safe(clear, clear.hidden)
    assert not is_safe(clear, noted.hidden)  # a mistake in the filter
    assert is_safe(clear, ((), noted.hidden[0][:0]))


def test_the_door_takes_no_noted_word_as_claudes_own() -> None:
    clear = outgoing(piece("Sommerquax holen", own=("sommerquax",)))
    noted = outgoing(piece("Karten holen", ("UNBEKANNT", "Sommer")))
    body = claude.request_bytes("durchdenken", clear, TODAY)
    for hidden, safe in ((((),), True), (noted.hidden, False)):
        assert claude._is_safe(body, "durchdenken", (LENA,), (), TODAY, (("sommerquax",),), hidden) is safe


# ---- a birthday without the word ----


@pytest.mark.parametrize(
    "text",
    [
        "Lina wird am 2.5. sieben",
        "Lina wird am 2.5. 7",
        "Lina wird am 2.5.",
        "Am 2. Mai wird Oma siebzig",
        "Tante Karin wird fünfzig am 2.5., Karte schreiben",
        "der Nachbar wird am zweiten Mai achtzig Jahre alt",
        "Karla wird am Sonntag, 2.5. sieben",
        "Karla wird am Sonntag dem 2.5. sieben",
        "Karla wird sieben, am 2.5.",
        "Karla wird 7 (2.5.)",
        "am 2.5. ist Karla sieben",
        "Karla hat am 2. Mai Ehrentag",
        "Karla hat am 2.5. zehn Kerzen auf dem Kuchen",
    ],
)
def test_who_turns_older_on_a_day_has_a_birthday(text: str) -> None:
    sent = outgoing(piece(text))
    assert "DATUM_1" in sent.texts[0] and "2." not in sent.texts[0] and "Mai" not in sent.texts[0]


def test_the_year_somebody_was_built() -> None:
    assert outgoing(piece("Lena ist Baujahr 51")).texts == ("KIND_1 ist Baujahr DATUM_1",)


@pytest.mark.parametrize(
    "text",
    [
        "Das Paket wird am 2.5. geliefert",
        "am 2.5. ist um sieben Theater",
        "Kerzen kaufen bis 2.5.",
    ],
)
def test_what_is_done_on_a_day_has_none(text: str) -> None:
    assert "2.5." in outgoing(piece(text)).texts[0]


# ---- health: misspelt, torn, or only in the words together ----


@pytest.mark.parametrize(
    "word",
    [
        "Fibersaft",
        "Zahnartzttermin",
        "Anitbiotikum",
        "Kopfschmertzen",
        "huste saft",
        "Anti biotikum",
        "Anti-\nbiottikum",
        "Fiber",
        "übergebn",
        "Asma",
        "zeken biss",
        "grippfe",
        "de pression",
        "ma sern",
        "leuse",
        "b l u t probe",
    ],
)
def test_a_misspelt_health_word_is_health_whatever_a_parent_has_said(word: str) -> None:
    sent = privacy.outgoing(
        "durchdenken",
        [piece(f"{word} holen")],
        names=[LENA],
        plain_words=tuple(word.split()),
        asked_by=None,
        today=TODAY,
        birthday=None,
    )
    assert sent == NotSent("health")


def test_moss_does_not_ask_about_it(conn: sqlite3.Connection) -> None:
    from moss import family

    assert family.askable(conn, M1, "Fibersaft holen") == ()
    assert family.askable(conn, M1, "Bastelkrempel holen") == ("Bastelkrempel",)


@pytest.mark.parametrize(
    ("health", "harmless"),
    [
        ("Zucker messen bei Oma, dann spritzen", "Zucker und Mehl für den Kuchen"),
        ("Oma liegt auf Station 4", "An der nächsten Station aussteigen"),
        ("morgens zehn Tropfen einnehmen", "Der Hahn hat Tropfen, Klempner rufen"),
        ("Lena bekommt schlecht Luft", "Luft in die Reifen pumpen"),
        ("Opa erkennt uns nicht mehr", "Opa kommt nicht mit"),
        ("Rezept für Oma abholen", "Rezept für Apfelkuchen raussuchen"),
        ("Rezept holen Kuchen backen", "Lasagne nach dem Rezept kochen"),
        ("Rezept mitnehmen, Kuchen backen", "Neue Rezepte für die Woche suchen"),
        ("Tabletten nehmen, Spülmaschine ausräumen", "Tabletten für die Spülmaschine kaufen"),
        ("Zum Arzt mit dem Koffer", "Arztkoffer zum Spielen, Blutorangen kaufen"),
        ("Oma ist auf der Treppe gefallen", "Das neue Rad hat Oma gefallen"),
        ("Pflege Heim für Oma", "Zwei Wochen bei Oma, sie übernimmt die Betreuung"),
        ("Kopfschmertzen", "Um 10 Uhr bringen, Haus mieten, Kita hat Ausfall"),
        ("Mir ist übel", "Papa kann am Dienstag nicht, Essen vorkochen"),
        ("Lena brütet was aus", "Lena bleibt zuhause, die Kita hat zu"),
        ("Opa trinkt heimlich", "Oma will nicht mehr backen, die Katze frisst das Futter nicht"),
        ("Mein Knie ist geschwollen", "Loch am Knie flicken für Lena, Weihnachtsmann mit Bauch"),
        ("Lena ist auf die Nase gefallen von der Leiter", "Mein Kind hat die Mütze verloren, Helfer für die Klasse"),
        ("Nacken steif", "Nacken wärmen mit dem neuen Schal aus Wolle weil der alte Kragen steif ist"),
    ],
)
def test_words_that_mean_health_only_together(health: str, harmless: str) -> None:
    assert privacy.is_health(health, [LENA]) and not privacy.is_health(harmless, [LENA])


def test_a_torn_word_needs_a_part_that_nobody_knows() -> None:
    """Else "Uhr bringen" is "umbringen". Nor does it go over a comma, a number or the end of a line."""
    assert privacy.is_health("Anti biotikum", ()) and not privacy.is_health("Kinder wünschen sich ein Rad", ())
    for between in (", ", " 3 ", "\n", ". "):
        assert not privacy.is_health(f"Anti{between}biotikum", ())


def test_a_name_is_no_misspelt_health_word() -> None:
    krampitz = Name("person", "Lena Krampitz", (), "andere", None)
    assert privacy.is_health("Krampitz kommt", ()) and not privacy.is_health("Krampitz kommt", [krampitz])
    assert not privacy.is_health("Frau Krampitz kommt", ())


def test_what_is_too_long_for_a_word_is_not_compared() -> None:
    assert privacy.is_health("Kopfschmertzen", ()) and not privacy.is_health("Kopfschmertzen" + "q" * 30, ())


@pytest.mark.parametrize(
    ("name", "none"),
    [
        ("die Sache mit frau kurz klären", "die frau kurz anrufen"),
        ("hab herrn stark versprochen zu helfen", "nachbar hat angerufen"),
        ("Nachbar Kohl beschwert sich", "der nachbar kommt um drei"),
        ("mit familie jung grillen", "unsere familie trifft sich"),
        ("wechselt zur grundschule am eichenhain", "Schule am Montag, Kita im Sommer zu"),
        ("Kita Purzelbaum macht zu", "Kita Sommerfest, Kita Elternabend am Montag"),
        ("Tisch an der gesamtschule nordstern", "Grundschule Anmeldung im Herbst"),
        ('Kindergarten "Sommerfest" schreiben', "Kindergarten Sommerfest planen"),
        ("Sportverein Eintracht Beitrag zahlen", "Sportverein Beitrag zahlen"),
        ("Tag der offenen Tür gesamtschule nordhang", "Schule Parkplatz suchen"),
        ("turnverein einigkeit", "Musikschule Tonleiter üben"),
    ],
)
def test_an_ordinary_word_that_is_a_name_where_it_stands(name: str, none: str) -> None:
    assert "UNBEKANNT_1" in outgoing(piece(name)).texts[0]
    assert outgoing(piece(none)).texts == (none,)


def test_both_words_of_the_name_behind_the_place() -> None:
    assert outgoing(piece("hort villa kunterbunt überweisen")).texts == ("hort UNBEKANNT_1 UNBEKANNT_2 überweisen",)


@pytest.mark.parametrize(
    ("health", "harmless"),
    [
        ("Er möchte nicht mehr leben|sie sieht keinen Sinn mehr im Leben", "Ich mag nicht mehr in der Stadt leben"),
        ("Mein Bruder hängt wieder an der Nadel|er ist seit Jahren an der Nadel", "Nadel und Faden|Kugel an der Nadel"),
        (
            "Bin heute 100 Tage trocken|er ist seit drei Monaten trocken",
            "Telefon ist trocken|Rasen seit Monaten trocken",
        ),
        ("Sie hatte einen Rückfall|nach dem Rückfall anrufen", "Rückfall in die zweite Liga|Rückfall auf Platz zwei"),
        (
            "Lena will seit Wochen nicht mehr aufstehen|er steht seit Tagen kaum noch auf",
            "Seit Tagen müssen wir nicht früh aufstehen|Das Paket steht seit Tagen auf der Treppe, nicht abgeholt",
        ),
        ("Oma redet mit keinem mehr|Lena spricht mit keinem mehr", "Keinem davon erzählen|Mit Oma reden"),
        ("Das Herz schlägt nicht mehr|kein Herzschlag zu sehen", "Herz ausschneiden|Die Uhr schlägt nicht mehr"),
        ("Sind mit Blaulicht abgeholt worden|mit Blaulicht weggebracht", "Blaulicht-Kuchen backen|Auto mit Blaulicht"),
        (
            "Sie wollen ihn noch dabehalten|sie haben Oma dabehalten",
            "Kannst du den Schlüssel dabehalten|Oma will Lena bis Sonntag dabehalten, haben wir Zeit",
        ),
        ("Ich bin völlig ausgebrannt|Papa ist total ausgebrannt", "Kerze ist ausgebrannt|Birne im Flur ausgebrannt"),
        ("Ist seit Monaten nur noch leer und müde|seit Wochen nur noch müde", "Akku leer, Lena müde|Lena ist müde"),
        ("Ich heul nur noch|Mama weint nur noch", "Nur noch zwei Karten|Lena weint beim Abschied"),
        ("Pfleger für Oma suchen|Opas Pfleger, Opa braucht Hemden", "Pfleger im Zoo fragen|Der Pfleger zeigt Robben"),
        ("Er nimmt wieder Drogen|von Drogen abhängig", "Elternabend zum Thema Drogen|Drogen als Thema in der Schule"),
        ("Papa hängt am Tropf|Oma liegt am Tropf", "Wasserhahn tropft|Tropf Wachs aufs Papier"),
        ("Zur Beobachtung bleiben|Lena bleibt zur Beobachtung", "Beobachtung der Vögel|Bogen zur Beobachtung"),
        ("Lena hängt über der Schüssel|er hing über der Schüssel", "Schüssel über Nacht einweichen|Lampe hängt schief"),
        ("Sechs Stiche am Kinn|Knie mit drei Stichen zu", "Sechs Stiche nähen üben|Stiche beim Kartenspiel zählen"),
        (
            "Die Werte sind nicht gut, ich soll nochmal hin|Werte nicht in Ordnung, nochmal hin",
            "Pool Werte nicht ok, nochmal messen|Werte am Zähler notieren",
        ),
        (
            "Er erkennt mich nicht mehr|Oma erkennt mich oft nicht mehr",
            "Handy erkennt den Finger nicht|Ich erkenne es nicht",
        ),
        (
            "Lauter rote Punkte am Bauch|überall rote Flecken am Arm",
            "Rote Punkte aufs Kleid|Rote Punkte aufs Gesicht malen",
        ),
        (
            "Das neue Knie kriegt Oma im März|Opa bekommt eine neue Hüfte",
            "Neue Hose, Knie flicken|Oma bekommt neue Schuhe",
        ),
        ("Wir sind bald zu fünft|wir sind bald zu viert, im Mai", "Zu fünft ins Kino|Bald zu viert ins Kino"),
        ("Wir sind bald zu dritt, im Mai|wir sind bald zu sechst", "Zu dritt ins Kino|Tisch zu sechst"),
        ("Er will sich etwas antun|sie will sich was antun", "Das will ich mir nicht antun|Den Stau antun"),
        ("Sein Herz hat aufgehört zu schlagen", "Herz aus Papier|Die Glocke hat aufgehört zu schlagen"),
        ("Sie will nicht mehr da sein|er möchte nicht mehr da sein", "Um 8 da sein|Die Milch ist nicht mehr da"),
        (
            "Dass er nicht mehr da sein will|dass sie nicht mehr da sein möchte",
            "Lena will um 8 da sein|Wer will da sein",
        ),
        (
            "Er hat sich das Leben genommen|sie will sich das Leben nehmen",
            "Leben in der Bude|Zeit nehmen für das Leben",
        ),
        ("Sie will sterben|er möchte sterben", "Die Blume soll nicht sterben|Sterne basteln"),
        ("Ich wäre am liebsten tot|kein Lebensmut mehr", "Am liebsten Pizza|Mut machen für das Leben"),
        ("Sie sieht keinen Ausweg mehr|er hat genug vom Leben", "Kein Ausweg aus dem Labyrinth|Genug vom Regen"),
        (
            "Wir haben das Baby verloren|sie hat unser Baby verloren",
            "Wir haben das Spiel verloren|Das Baby hat die Mütze verloren",
        ),
        ("Mama kommt nicht mehr aus dem Bett|er steht gar nicht mehr auf", "Nicht mehr aus dem Haus|Bett beziehen"),
        ("Die Ausschabung ist am Montag|er wurde wiederbelebt", "Form ausschaben|Alte Tradition beleben"),
        ("Er wird künstlich beatmet|Papa hängt an den Schläuchen", "Künstliche Blumen kaufen|Schläuche im Garten"),
        ("Er liegt auf der Intensiv|sie verletzt sich selbst", "Intensiv üben|Sie macht es selbst"),
        ("Sie steckt sich den Finger in den Hals|er ist auf Entzug", "Finger aus dem Glas|Auf Entdeckung gehen"),
        ("Seit drei Monaten clean|er ist seit Jahren clean", "Clean Code lesen|Seit drei Monaten Regen"),
        (
            "Sie behalten Lena über Nacht da|sie behalten Opa über Nacht da",
            "Lena bleibt über Nacht|Teig über Nacht da lassen",
        ),
        (
            "Papa hat wieder angefangen zu trinken|sie hat wieder zu trinken angefangen",
            "Wieder zu Fuß|Etwas zu trinken",
        ),
        # no health word beside these neighbours, but one beside a person or a part of the body
        (
            "Lena hat gebrochen|Finger am Rad gebrochen|Lena, Arm gebrochen",
            "Das alte Brett ist gebrochen|Stuhllehne gebrochen, kleben",
        ),
        ("Gips an der Hand, Wand streichen|Lena Gips Wand", "Gips für die Löcher in der Wand|Gips für die Wand kaufen"),
        ("Läuse in der Kita, Rosen gießen|Lena Läuse Rosen", "Die Rosen haben Läuse|Zimmerpflanze hat Läuse"),
    ],
)
def test_what_hits_no_ordinary_day_is_held(health: str, harmless: str) -> None:
    for text in health.split("|"):
        assert privacy.is_health(text, [LENA]), text
    for text in harmless.split("|"):
        assert not privacy.is_health(text, [LENA]), text


@pytest.mark.parametrize(
    "text",
    """Emil Rad gebrochen|Unterarm gebrochen mit dem Fahrrad
Handwurzel gebrochen Klappstuhl
Tochter mit Fahrrad gebrochen
am Zaun gebrochen|Der Große, Gips vom Baumarkt|Unser Sohn Gips Wand
Emil Läuse Blumen|Läuse in der Gruppe Blumen, Mütze waschen
Schwager Rückfall Liga|Rückfall in alte Gewohnheiten|Lena kann mit Gips nicht basteln|Omas Rezepte diese Woche
Emil Blut am Kostüm|Unser Sohn Wunde, Kostüm aus
Lena Blut Kostüm""".replace("\n", "|").split("|"),
)
def test_in_doubt_an_ordinary_thing_makes_nothing_harmless(text: str) -> None:
    assert privacy.is_health(text, [LENA])


def test_some_things_stay_harmless_beside_a_person() -> None:
    for text in (
        "Lena will nach dem Rezept von Oma Kuchen backen",
        "Lena wünscht sich einen Krankenwagen von Playmobil",
        "Papa soll Tabletten für die Spülmaschine kaufen",
        "Opa will das Pflaster in der Einfahrt verlegen",
        "Papa ist bei der Kontrolle der Heizung da",
        "Papa kauft den Verbandskasten für das Auto",
        "Das Auto muss zur Hauptuntersuchung",
        "Hauptuntersuchung beim TÜV",
    ):
        assert not privacy.is_health(text, [LENA]), text
    for text in ("Hauptuntersuchung", "Lena mit dem Auto zur Hauptuntersuchung", "Auto zur Untersuchung"):
        assert privacy.is_health(text, [LENA]), text


def test_an_everyday_word_is_no_name_with_an_ending() -> None:
    def sent(text: str) -> str:
        names = [Name("person", name, (), "kind", None) for name in ("Lasse Muster", "Mark Koch", "Mai Schneider")]
        filtered = privacy.outgoing(
            "durchdenken", [piece(text)], names=names, plain_words=(), asked_by=None, today=TODAY, birthday=None
        )
        assert isinstance(filtered, Filtered)
        return filtered.texts[0]

    for text in ("Drachen steigen lassen", "Alte Marken sammeln", "Mama will kochen"):
        assert sent(text) == text
    for text in "Lasse|lasse|LASSE|Lasses|Lasschen|Marks|Mais|Koch|Kochs|Kochens|bei Kochen|bei schneidern".split("|"):
        assert "_1" in sent(f"{text} anrufen"), text


def test_no_everyday_word_if_another_name_is_meant() -> None:
    lasse = Name("person", "Lasse Muster", (), "kind", None)
    for names, text in (
        ([lasse, Name("person", "Lassen", (), "andere", None)], "frag lassen wegen montag"),
        ([lasse, Name("person", "Uwe Lassen", (), "andere", None)], "Drachen steigen lassen"),
        ([Name("Ort", "Kita Linde", (), "", None)], "Linden pflanzen"),
        ([Name("Ort", "Linde", (), "", None), Name("person", "Linde Muster", (), "kind", None)], "linden pflanzen"),
    ):
        sent = privacy.outgoing(
            "durchdenken", [piece(text)], names=names, plain_words=(), asked_by=None, today=TODAY, birthday=None
        )
        assert isinstance(sent, Filtered) and "_1" in sent.texts[0]


def test_a_word_hidden_once_stays_hidden_with_every_ending() -> None:
    """Linde is a surname too, so "Linden" may be the family. With Lasse the everyday word goes."""
    noted = replace(piece("Linden anrufen, Drachen steigen lassen"), hidden=(("UNBEKANNT", "Linde"),))
    assert outgoing(noted).texts == ("UNBEKANNT_1 anrufen, Drachen steigen lassen",)
    noted = replace(piece("Lasses Drachen steigen lassen"), hidden=(("UNBEKANNT", "Lasse"),))
    assert outgoing(noted).texts == ("UNBEKANNT_1 Drachen steigen lassen",)


NAMES = """Lasse Mark Linde Mai Till Kai Jette Malte Birke Falk Tore Wiebke Rose Finn Tim Ernst Wolke Marie Anna Jörg
Käthe Lange Weiß Schön Freund Wiese Groß König Jäger Kurz Klein Braun Koch Lang Bauer Schneider Müller Vogel Sommer
Fuchs Weber Kühn Reise Lampe Buche Fliege Feile Backe Kauf Schlaf Reiß Näh Pflüg Löwe Bär Hahn Stern Engel Schäfer
Böhm Jung Reich Sand Feld""".split()


@pytest.mark.parametrize("form", ["{} Muster", "Mika {}", "{}", "Mika {}-Muster", "{}, Erika"])
def test_what_the_filter_lets_out_passes_the_last_door(form: str) -> None:
    for name in NAMES:
        listed = [Name("person", form.format(name), (), "kind", None)]
        pattern = claude._name_forms(listed)
        words = [name + ending for ending in ("", "s", "es", "n", "en", "ens", "chen")]
        text = "\n".join(f"mit {word} reden\n{word.lower()} holen" for word in words)
        sent = privacy.outgoing(
            "durchdenken", [piece(text)], names=listed, plain_words=(), asked_by=None, today=TODAY, birthday=None
        )
        assert isinstance(sent, Filtered) and "_1" in sent.texts[0], name
        assert claude._is_safe_text(sent.texts[0], pattern, None, frozenset(), TODAY, privacy._Index(listed)), (
            name,
            sent.texts[0],
        )


def test_every_part_that_may_be_a_surname_is_one() -> None:
    for listed in ("Anna Bauer-Koch", "Bauer, Erika", "Bauer"):
        names = [Name("person", listed, (), "andere", None)]
        for text, goes in (("Mit Bauern reden", False), ("bei bauern essen", False), ("Kuchen backen", True)):
            sent = privacy.outgoing(
                "durchdenken", [piece(text)], names=names, plain_words=(), asked_by=None, today=TODAY, birthday=None
            )
            assert isinstance(sent, Filtered) and (sent.texts[0] == text) == goes, (listed, sent)


def test_the_door_knows_the_same_everyday_words() -> None:
    names = [Name("person", name, (), "kind", None) for name in ("Lasse Muster", "Mark Schneider")]
    listed = claude._name_forms(names)
    assert listed is not None
    assert not any(listed.search(text) for text in ("steigen lassen", "alte marken"))
    for text in ("lasse", "lasses", "lasschen", "marks", "schneidern", "lasse muster"):
        assert listed.search(text), text


def test_every_line_of_the_pairs_has_two_groups_and_no_word_in_both() -> None:
    lines = privacy.PAIRS_FILE.read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and line[0] not in "#!" and " = " not in line]
    pairs = privacy._health_pairs()
    assert len(rules) == len(set(rules)) == len(pairs.sizes) > 100 and min(pairs.sizes) >= 2
    assert len(pairs.harmless) == sum(line[:1] == "!" for line in lines) > 0
    for word, places in pairs.whole.items():
        assert len({line for line, _ in places}) == len(places), word  # one word alone would do for both groups
