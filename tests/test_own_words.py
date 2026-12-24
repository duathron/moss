"""What Claude wrote itself may go back to Claude in that same text, and nowhere else (way a of the word filter)."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from memory_world import active, add, dump, set_status
from test_chat_plans_think import Chat
from test_door import World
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
from thinking_world import outlook_answer, question
from thinking_world import step as any_step

from moss import chat_plans, claude, memory, privacy, thinking
from moss.memory import SHARED, Fact, Plan, Step, Word
from moss.privacy import Filtered, Name, NotSent, Piece
from moss.thinking import CalendarEntry, Order

TEXT = "Bastelmaterial besorgen"  # the filter does not know the first word
ASKS = "Welches Glitzerpapier?"
BOTH = {"titel": "Theaterfest", "fragen": [question(ASKS)]}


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


def think(conn: sqlite3.Connection, asked: Fake, reply: Any = None, text: str = "Theater am 20.2.", **more: Any) -> int:
    """The number of the plan Claude made; its step, question and title have a word the filter does not know."""
    asked.answers.append(reply or answer(step(TEXT), **BOTH))
    order = Order(text, more.pop("origin", "person"), TARGET, more.pop("private", False))
    result = thinking.think(conn, DOOR, order, more.pop("calendar", ()), asked_by=M1, now=NOW)
    assert result.cause is None
    number = result.number or result.private[0][1]
    assert number is not None
    return number


def again(conn: sqlite3.Connection, asked: Fake, number: int, *replies: str, me: int = M1, **more: Any) -> str:
    """What leaves when this plan is thought through again; the answer of Claude does not matter."""
    asked.answers.append("net")
    thinking.refine(conn, DOOR, number, replies, more.pop("calendar", ()), asked_by=me, now=NOW)
    return asked.text


def marks(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return conn.execute("SELECT text, words FROM own_text ORDER BY text").fetchall()


def in_clear(text: str) -> set[str]:
    return {word for word in ("Bastelmaterial", "Glitzerpapier", "Theaterfest") if word in text}


# ---- it goes back ----


def test_title_step_and_question_of_claude_go_back(conn: sqlite3.Connection, asked: Fake) -> None:
    text = again(conn, asked, think(conn, asked))
    assert in_clear(text) == {"Bastelmaterial", "Glitzerpapier", "Theaterfest"} and "UNBEKANNT" not in text


def test_without_a_mark_all_three_are_blocked(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    conn.execute("DELETE FROM own_text")  # as in a database from before this part
    text = again(conn, asked, number)
    assert in_clear(text) == set() and "UNBEKANNT_3" in text


def test_beside_another_plan_and_in_the_week_it_goes_back_too(conn: sqlite3.Connection, asked: Fake) -> None:
    think(conn, asked)
    other = add(conn, plan("Zoo"))
    assert in_clear(again(conn, asked, other)) == {"Bastelmaterial", "Theaterfest"}  # questions do not go along there
    asked.answers.append(outlook_answer())
    week = thinking.outlook(conn, (), NOW)
    thinking.judge(conn, DOOR, week.blocks[0], (), NOW)
    assert in_clear(asked.text) == {"Bastelmaterial", "Theaterfest"}


def test_a_plan_of_the_week_has_its_marks_too(conn: sqlite3.Connection, asked: Fake) -> None:
    """Only its steps and questions: the word of the calendar was blocked, and Claude gives it back as it came."""
    event = thinking.Event(TARGET, None, "Theaterfest")
    asked.answers.append(lambda sent: answer(step(TEXT), **(BOTH | {"titel": tag(sent, "Theaterfest")})))
    number = thinking.think_pick(conn, DOOR, event, (), NOW).number
    assert number is not None and content(conn, number).title == "Theaterfest"
    assert in_clear(again(conn, asked, number)) == {"Bastelmaterial", "Glitzerpapier"}


def test_a_text_to_prepare_gets_title_and_steps(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    asked.answers.append("net")
    thinking.prepare(conn, DOOR, number, "Schreib eine Liste mit Glitzerpapier", asked_by=M1, now=NOW)
    assert in_clear(asked.text) == {"Bastelmaterial", "Theaterfest"}


def test_a_running_plan_and_its_extension(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    set_status(conn, number, "active")
    asked.answers.append(answer(step("Turntrainerin fragen", tag="2027-02-10"), titel="Theaterfest", fragen=[]))
    result = thinking.refine(conn, DOOR, number, ["Mehr Ideen bitte"], (), asked_by=M1, now=NOW)
    assert result.number not in (None, number)
    text = again(conn, asked, number)
    assert "Schon bestätigt: Bastelmaterial besorgen" in text and "Schon vorgeschlagen: Turntrainerin fragen" in text


def test_the_question_beside_its_answer(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    asked.answers.append("net")
    thinking.refine(conn, DOOR, number, [(ASKS, "das goldene")], (), asked_by=M1, now=NOW)
    assert f"{ASKS}\n" in asked.text and "das goldene" in asked.text


def test_a_question_of_an_extension(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, answer(step(TEXT), fragen=[]))
    set_status(conn, number, "active")
    asked.answers.append(answer(step("Turntrainerin fragen", tag="2027-02-10"), fragen=[question(ASKS)]))
    thinking.refine(conn, DOOR, number, ["Mehr Ideen bitte"], (), asked_by=M1, now=NOW)
    assert ASKS in again(conn, asked, number)


def test_a_second_run_keeps_the_marks_of_what_claude_does_not_repeat(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, answer(step(TEXT, tag="2027-02-20"), fragen=[]))  # the day of the order: a deadline
    asked.answers.append(answer(step("Turntrainerin fragen", tag="2027-02-10"), fragen=[]))
    new = thinking.refine(conn, DOOR, number, ["Mehr Ideen bitte"], (), asked_by=M1, now=NOW).number
    assert new is not None and TEXT in [s.text for s in content(conn, new).steps]
    text = again(conn, asked, new)
    assert "Bastelmaterial" in text and "Turntrainerin" in text


# ---- never what a parent types ----


def test_the_same_word_typed_by_a_parent_is_blocked_everywhere(conn: sqlite3.Connection, asked: Fake) -> None:
    text = again(conn, asked, think(conn, asked), "Bastelmaterial habe ich schon")
    assert in_clear(text) == {"Glitzerpapier", "Theaterfest"}
    assert "UNBEKANNT_1 habe ich schon" in text and "UNBEKANNT_1 besorgen" in text


@pytest.mark.parametrize(
    "typed",
    [
        plan("Bastelmaterial kaufen"),
        plan("Zoo", steps=(Step("Bastelmaterial abholen", date(2027, 2, 1), True, "open"),)),
        plan("Zoo", questions=("Reicht das Bastelmaterial?",)),
    ],
)
def test_a_plan_of_a_parent_with_the_word_has_no_mark(conn: sqlite3.Connection, asked: Fake, typed: Plan) -> None:
    think(conn, asked)
    number = add(conn, typed)
    assert "Bastelmaterial" not in again(conn, asked, number)


def test_a_step_a_parent_adds_beside_the_one_of_claude(conn: sqlite3.Connection, asked: Fake) -> None:
    """The mark is for that one text, not for its plan."""
    say, number = Chat(conn), think(conn, asked)
    say(f"dazu {number}: Bastelmaterial vom Nachbarn holen bis 3.2.")
    [new] = [e.id for e in memory.entries(conn, M1, "plan", "proposed")]
    text = again(conn, asked, new)
    assert "UNBEKANNT_1 vom Nachbarn holen" in text and "Bastelmaterial" not in text


def test_the_same_text_typed_in_another_plan(conn: sqlite3.Connection, asked: Fake) -> None:
    think(conn, asked)
    other = add(conn, plan("Zoo", steps=(Step(TEXT, date(2027, 2, 1), True, "open"),)))
    assert "Bastelmaterial" not in again(conn, asked, other)


def test_a_step_changed_by_a_parent_loses_its_mark(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, answer(step(TEXT), step("Turntrainerin fragen"), **BOTH))
    old = content(conn, number)
    steps = (replace(old.steps[0], id=None, text="Bastelmaterial vom Rosengarten"), replace(old.steps[1], id=None))
    new = memory.propose_change(conn, M1, number, replace(old, steps=steps), health=False, now=NOW)
    text = again(conn, asked, new)
    assert "Bastelmaterial" not in text and "Rosengarten" not in text
    assert "Turntrainerin" in text and "Theaterfest" in text  # these are still the texts of Claude


def test_a_text_that_was_away_has_no_mark_when_it_is_typed_again(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    old = content(conn, number)
    away = replace(old, steps=(Step("Karten kaufen", TARGET, True, "open"),))
    number = memory.propose_change(conn, M1, number, away, health=False, now=NOW)
    back = replace(away, steps=(Step(TEXT, TARGET, True, "open"),))
    number = memory.propose_change(conn, M1, number, back, health=False, now=NOW)
    assert "Bastelmaterial" not in again(conn, asked, number)


def test_a_text_of_claude_that_is_no_text_of_the_plan_has_none(conn: sqlite3.Connection, asked: Fake) -> None:
    """Else a parent who types the very same later would find a mark there."""
    past = step("Glitzerpapier kaufen", tag="2026-12-01")
    think(conn, asked, answer(step(TEXT), past, anlass="Theaterfest", fragen=[]))
    assert marks(conn) == [(TEXT, "bastelmaterial")]


def test_another_day_or_person_in_the_chat_keeps_the_mark(conn: sqlite3.Connection, asked: Fake) -> None:
    say, number = Chat(conn), think(conn, asked)
    [one] = content(conn, number).steps
    say(f"verschiebe {one.id} auf 5.2.")
    [new] = [e.id for e in memory.entries(conn, M1, "plan", "proposed")]
    assert new != number and content(conn, new).steps[0].due_on == date(2027, 2, 5)
    assert "Bastelmaterial besorgen" in again(conn, asked, new)


def test_the_note_of_a_parent_never_has_one(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    set_status(conn, number, "active")
    memory.set_note(conn, M1, number, TEXT, health=False)
    text = again(conn, asked, add(conn, plan("Zoo")))
    assert "Notiz vom letzten Jahr:\nUNBEKANNT_1 besorgen" in text and "Bastelmaterial" not in text


# ---- what came in with the request is not Claude's own ----


@pytest.mark.parametrize("source", ["order", "letter", "calendar"])
def test_a_word_that_was_blocked_in_the_request(conn: sqlite3.Connection, asked: Fake, source: str) -> None:
    """Claude gives it back as a placeholder, or writes the very same word by chance: neither counts."""
    typed = "Theater am 20.2. mit Bastelmaterial"
    calendar = [CalendarEntry(date(2027, 2, 3), None, "Bastelmaterial")] if source == "calendar" else []

    def reply(sent: Filtered) -> dict[str, Any]:
        return answer(step(f"{tag(sent, 'Bastelmaterial')} holen"), step("Bastelmaterial sortieren"), fragen=[])

    more: dict[str, Any] = {"calendar": calendar, "origin": "text" if source == "letter" else "person"}
    number = think(conn, asked, reply, "Theater am 20.2." if calendar else typed, **more)
    assert [s.text for s in content(conn, number).steps] == ["Bastelmaterial holen", "Bastelmaterial sortieren"]
    assert marks(conn) == []
    assert "Bastelmaterial" not in again(conn, asked, number)


@pytest.mark.parametrize(
    ("typed", "written"),
    [("Quimbelhausens", "Quimbelhausen"), ("Quimbelhausen", "Quimbelhausens"), ("Quimbelhausens", "Quimbelhausenes")],
)
def test_the_word_with_another_ending_of_a_name(
    conn: sqlite3.Connection, asked: Fake, typed: str, written: str
) -> None:
    reply = answer(step(f"{written} anrufen"), step(TEXT), fragen=[])
    number = think(conn, asked, reply, f"Theater am 20.2. mit {typed} Freundin")
    assert marks(conn) == [(TEXT, "bastelmaterial")]
    memory.forget(conn, M1, entry_id=number)  # beside it, its unmarked step would block the word
    number = think(conn, asked, reply)
    assert written in again(conn, asked, number)  # nobody has typed it here
    text = again(conn, asked, number, f"{typed} Freundin kommt mit")
    assert "Quimbelhausen" not in text and "Bastelmaterial" in text


def test_an_entry_of_the_calendar_with_the_text_of_claude(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    text = again(conn, asked, number, calendar=[CalendarEntry(date(2027, 2, 3), None, TEXT)])
    assert "Anderer Termin: UNBEKANNT_1 besorgen" in text and "Bastelmaterial" not in text


def test_a_word_that_a_later_request_blocks_loses_its_mark(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, answer(step(TEXT, tag="2027-02-20"), fragen=[]))
    asked.answers.append(answer(step("Karten kaufen", tag="2027-02-10"), fragen=[]))
    replies = ["Bastelmaterial habe ich"]
    new = thinking.refine(conn, DOOR, number, replies, (), asked_by=M1, now=NOW).number
    assert new is not None and TEXT in [s.text for s in content(conn, new).steps]
    assert "Bastelmaterial" not in again(conn, asked, new)


def test_a_word_that_touches_a_placeholder(conn: sqlite3.Connection, asked: Fake) -> None:
    def reply(sent: Filtered) -> dict[str, Any]:
        return answer(step(f"{tag(sent, 'Mika Muster')}-Glitzerpapier holen"), step(TEXT), fragen=[])

    number = think(conn, asked, reply, "Theater mit Mika am 20.2.")
    assert marks(conn) == [(TEXT, "bastelmaterial")]
    text = again(conn, asked, number)
    assert "Glitzerpapier" not in text and "Bastelmaterial" in text


def test_the_word_beside_one_that_goes_back_stays_hidden(conn: sqlite3.Connection, asked: Fake) -> None:
    """ "Koch" is an ordinary word too. Only the unknown word in front of it tells that it is a name here."""

    def reply(sent: Filtered) -> dict[str, Any]:
        return answer(step(f"Posaunenlehrerin {tag(sent, 'Koch')} anrufen"), fragen=[])

    number = think(conn, asked, reply, "Theater mit Frau Koch am 20.2.")
    assert marks(conn) == [("Posaunenlehrerin Koch anrufen", "posaunenlehrerin")]
    text = again(conn, asked, number)
    assert "Posaunenlehrerin UNBEKANNT_1 anrufen" in text and "Koch" not in text


# ---- names ----


@pytest.mark.parametrize("word", ["Huber", "Hubers", "Lidl", "Köln"])
def test_a_word_on_a_list_of_names_stays_blocked(conn: sqlite3.Connection, asked: Fake, word: str) -> None:
    number = think(conn, asked, answer(step(f"Karten bei {word} kaufen"), step(TEXT), fragen=[]))
    text = again(conn, asked, number)
    assert word not in text and "Bastelmaterial" in text


@pytest.mark.parametrize(
    "name",
    ["Bastelmaterial", "Basti Bastelmaterial", "Aster", "Astel"],  # the last one stands inside the word
)
def test_a_name_added_later(conn: sqlite3.Connection, asked: Fake, name: str) -> None:
    number = think(conn, asked)
    add(conn, Fact("person", name, role="other"))
    text = again(conn, asked, number)
    assert ("Bastelmaterial" in text) == (name == "Aster")
    assert "Glitzerpapier" in text


def test_a_small_form_of_a_name_added_later(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked, answer(step("Lieblingsröschenfest planen"), step(TEXT), fragen=[]))
    assert "Lieblingsröschenfest" in again(conn, asked, number)
    add(conn, Fact("person", "Rose", role="other"))
    text = again(conn, asked, number)
    assert "Lieblingsröschenfest" not in text and "Bastelmaterial" in text


def test_a_word_the_other_parent_calls_a_name_in_private(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    word = add(conn, Word("Bastelmaterial"), by=M2, private=True)
    set_status(conn, word, "rejected", by=M2)
    assert in_clear(again(conn, asked, number)) == {"Glitzerpapier", "Theaterfest"}
    memory.forget(conn, M2, entry_id=word)
    assert marks(conn) == [] and in_clear(again(conn, asked, number)) == set()


def test_a_forgotten_name_takes_every_mark_along(conn: sqlite3.Connection, asked: Fake) -> None:
    name = active(conn, Fact("person", "Bastelmaterial", role="other"))
    number = think(conn, asked)
    memory.forget(conn, M1, entry_id=name)
    assert marks(conn) == [] and in_clear(again(conn, asked, number)) == set()


@pytest.mark.parametrize(
    ("change", "stays"),
    [
        ({"name": "Romy Zwirbel"}, False),
        ({"name": "Quimbel Muster"}, False),
        ({"nicknames": ("Quim",)}, False),
        ({"shoe_size": 31}, True),
        ({"born_on": date(2020, 3, 4)}, True),
    ],
)
def test_a_changed_name_does_so_too(conn: sqlite3.Connection, asked: Fake, change: Any, stays: bool) -> None:
    old = Fact("person", "Quimbel Zwirbel", role="child", shoe_size=30, measured_on=TODAY)
    name = active(conn, old)
    think(conn, asked)
    new = memory.propose_change(conn, M1, name, replace(old, **change), health=False, now=NOW)
    assert marks(conn) != []
    memory.activate(conn, M1, new, NOW)
    assert (marks(conn) != []) == stays


def test_a_name_forgotten_while_claude_thinks(conn: sqlite3.Connection, asked: Fake) -> None:
    name = active(conn, Fact("person", "Bastelmaterial", role="other"))

    def reply(sent: Filtered) -> dict[str, Any]:
        memory.forget(conn, M1, entry_id=name)
        return answer(step(TEXT), **BOTH)

    number = think(conn, asked, reply)
    assert marks(conn) == [] and in_clear(again(conn, asked, number)) == set()


# ---- private and shared ----


def test_a_private_plan_opens_nothing_in_a_run_of_both(conn: sqlite3.Connection, asked: Fake) -> None:
    private = think(conn, asked, private=True)
    shared = add(conn, plan("Zoo", steps=(Step(TEXT, date(2027, 2, 1), True, "open"),)))
    text = again(conn, asked, shared)
    assert in_clear(text) == set() and "Theaterfest" not in text
    assert memory.own_texts(conn, SHARED) == {} == memory.own_texts(conn, M2) and memory.own_texts(conn, M1)
    conn.execute("DELETE FROM entry WHERE id = ?", (shared,))
    assert in_clear(again(conn, asked, private)) == {"Bastelmaterial", "Glitzerpapier", "Theaterfest"}


def test_a_word_with_a_private_yes_is_not_claudes_own(conn: sqlite3.Connection, asked: Fake) -> None:
    """It went to Claude in the clear in a private run. Shared later, the text must not open it for both."""
    set_status(conn, add(conn, Word("Glitzerpapier"), private=True), "active")
    number = think(conn, asked, answer(step("Glitzerpapier kaufen"), step(TEXT), fragen=[]), private=True)
    memory.set_marker(conn, f"guessed-{number}", "1")
    shared = memory.share(conn, M1, number, NOW)
    text = again(conn, asked, shared)
    assert "Glitzerpapier" not in text and "Bastelmaterial" in text


def test_a_forgotten_plan_leaves_no_copy_of_its_texts(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    assert any("own_text" in line and TEXT in line for line in dump(conn))
    memory.forget(conn, M1, entry_id=number)
    assert not any(TEXT in line for line in dump(conn))


def test_a_damaged_mark_is_a_cause_and_no_error(conn: sqlite3.Connection, asked: Fake) -> None:
    number = think(conn, asked)
    conn.execute("UPDATE own_text SET words = CAST(x'ff' AS TEXT)")
    calls = len(asked.sent)
    result = thinking.refine(conn, DOOR, number, (), (), asked_by=M1, now=NOW)
    assert result.cause == "memory" and len(asked.sent) == calls
    # a change by a parent does not read the mark
    new = memory.propose_change(conn, M1, number, content(conn, number), health=False, now=NOW)
    assert content(conn, new).title == "Theaterfest"


# ---- the filter and the door ----

LENA = Name("person", "Lena Muster", (), "kind", None)


def outgoing(*pieces: Piece) -> Filtered | NotSent:
    return privacy.outgoing(
        "durchdenken", pieces, names=[LENA], plain_words=(), asked_by=None, today=TODAY, birthday=None
    )


def piece(text: str, *own: str) -> Piece:
    return Piece(text=text, private=False, health=False, creator=0, own=own)


def test_the_mark_counts_for_its_piece_only() -> None:
    sent = outgoing(piece("Bastelmaterial besorgen", "bastelmaterial"), piece("Glitzerpapier kaufen", "bastelmaterial"))
    assert isinstance(sent, Filtered)
    assert sent.texts == ("Bastelmaterial besorgen", "UNBEKANNT_1 kaufen")
    assert sent.own == (("Bastelmaterial",), ()) and sent.unknown_words == ((1, "Glitzerpapier"),)


@pytest.mark.parametrize("text", ["Lenafest vorbereiten", "Lenas Quimbelfest", "Lena anrufen"])
def test_a_listed_name_wins_over_a_wrong_mark(text: str) -> None:
    sent = outgoing(piece(text, "lena", "lenas", "lenafest"))
    assert isinstance(sent, Filtered) and "Lena" not in sent.texts[0]


def test_health_is_looked_at_as_ever() -> None:
    assert outgoing(piece("Fiebersaftspritze besorgen", "fiebersaftspritze")) == NotSent("health")


def is_safe(sent: Filtered, own: Any, names: Any = (LENA,)) -> bool:
    return claude._is_safe(claude.request_bytes("durchdenken", sent, TODAY), "durchdenken", names, (), TODAY, own)


def test_the_door_knows_the_same_rule() -> None:
    sent = outgoing(piece("Bastelmaterial besorgen", "bastelmaterial"), piece("Karten kaufen"))
    assert isinstance(sent, Filtered) and is_safe(sent, sent.own)
    assert not is_safe(sent, ())
    assert not is_safe(sent, sent.own[::-1])  # the mark of another text
    assert not is_safe(sent, sent.own[:1])
    assert not is_safe(sent, sent.own, [replace(LENA, name="Bastel")])


def test_the_real_door_sends_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world = World(monkeypatch, tmp_path)
    world.day = TODAY
    sent = outgoing(piece("Bastelmaterial besorgen", "bastelmaterial"))
    assert isinstance(sent, Filtered)
    assert isinstance(claude.ask(world.door, "durchdenken", sent, TODAY), claude.Answer)


@pytest.mark.parametrize("word", ["Huber", "Lidl"])
def test_the_door_lets_no_listed_word_pass_as_claudes_own(monkeypatch: pytest.MonkeyPatch, word: str) -> None:
    monkeypatch.setattr(privacy, "_on_a_list", lambda word: False)  # a mistake in the filter
    sent = outgoing(piece(f"Karten bei {word} kaufen", word.lower()))
    assert isinstance(sent, Filtered) and word in sent.texts[0]
    assert not is_safe(sent, sent.own)
