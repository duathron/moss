"""What the filter hid in a request stays hidden in every text made from its answer (part filter-3)."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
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
from moss.thinking import Order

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


def test_a_hidden_day_that_is_the_day_of_the_plan(conn: sqlite3.Connection, asked: Fake) -> None:
    order = Order("Theater, Silke hat am 20.2. Geburtstag", "person", TARGET, False)
    asked.answers.append(answer(step("Karten holen"), fragen=[]))
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert number is not None
    assert ("DATUM", "20.2.") in memory.hidden_values(conn, SHARED)[number]
    text = again(conn, asked, add(conn, plan("Zoo", target_on=date(2027, 3, 6))))
    assert "20.02." not in text and "Theater" in text and "Tagen" not in text
    assert "DATUM_1" in prepared(conn, asked, number, "Schreib eine Karte")


# ---- what a parent does with the plan ----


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
    sent = outgoing(piece("Bastelmaterial besorgen", ("UNBEKANNT", "Bastelmaterial"), own=("bastelmaterial",)))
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
    ],
)
def test_who_turns_older_on_a_day_has_a_birthday(text: str) -> None:
    sent = outgoing(piece(text))
    assert "DATUM_1" in sent.texts[0] and "2." not in sent.texts[0] and "Mai" not in sent.texts[0]


@pytest.mark.parametrize("text", ["Das Paket wird am 2.5. geliefert", "Am 2.5. wird gegrillt um 5 Uhr"])
def test_what_is_done_on_a_day_has_none(text: str) -> None:
    assert "2.5." in outgoing(piece(text)).texts[0]


# ---- health: misspelt, torn, or only in the words together ----


@pytest.mark.parametrize(
    "word", ["Fibersaft", "Zahnartzttermin", "Anitbiotikum", "Kopfschmertzen", "huste saft", "Anti biotikum"]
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
    assert family.askable(conn, M1, "Bastelmaterial holen") == ("Bastelmaterial",)


@pytest.mark.parametrize(
    ("health", "harmless"),
    [
        ("Zucker messen bei Oma, dann spritzen", "Zucker und Mehl für den Kuchen"),
        ("Oma liegt auf Station 4", "An der nächsten Station aussteigen"),
        ("morgens zehn Tropfen einnehmen", "Der Hahn hat Tropfen, Klempner rufen"),
        ("Lena bekommt schlecht Luft", "Luft in die Reifen pumpen"),
        ("Opa erkennt uns nicht mehr", "Opa kommt nicht mit"),
        ("Er kann kaum laufen", "Er kann morgen laufen gehen"),
    ],
)
def test_words_that_mean_health_only_together(health: str, harmless: str) -> None:
    assert privacy.is_health(health, [LENA]) and not privacy.is_health(harmless, [LENA])


def test_every_line_of_the_pairs_has_two_groups_and_no_word_in_both() -> None:
    lines = privacy.PAIRS_FILE.read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and line[0] != "#" and " = " not in line]
    pairs = privacy._health_pairs()
    assert len(rules) == len(set(rules)) == len(pairs.sizes) > 200 and min(pairs.sizes) >= 2
    for word, places in pairs.whole.items():
        assert len({line for line, _ in places}) == len(places), word  # one word alone would do for both groups
