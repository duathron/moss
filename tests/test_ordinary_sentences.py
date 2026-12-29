"""Part W10-3: the family and the state of moss in ordinary sentences. All of it is read by the code: `Talk.say` fails
if a message goes to Claude."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from confirm_world import M1, M2
from test_chat_family import Q, Talk

from moss import chat_facts, chat_plans, chat_state, cli_text, memory, receipt
from moss.memory import Fact, Rhythm


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    chat_plans._states.clear()
    receipt.begin(0)
    talk = Talk(tmp_path)
    talk.say("Hallo")  # the introduction
    yield talk
    talk.w.close()


def people(t: Talk) -> dict[str, tuple[str, str | None]]:
    found = [e.content for e in memory.entries(t.conn, M1, "fact", "active")]
    return {one.name: (one.kind, one.role) for one in found if isinstance(one, Fact)}


@pytest.mark.parametrize(
    ("text", "name", "stored"),
    [
        ("Füge Ben Muster als Kind hinzu", "Ben Muster", ("person", "child")),
        ("Kannst du bitte Lea Muster als Tochter aufnehmen?", "Lea Muster", ("person", "child")),
        ("Neues Familienmitglied: Ben Muster, Sohn", "Ben Muster", ("person", "child")),
        ("Oma Erna gehört auch zur Familie", "Erna", ("person", "relative")),
        ("Wir haben noch eine Tochter, Lea", "Lea", ("person", "child")),
        ("Die Freundin von Mika heißt Ida", "Ida", ("person", "other")),
        ("Der Sohn von Paula heißt Tim", "Tim", ("person", "relative")),  # no child of this family
        ("Neue Lehrerin: Frau Beispiel", "Frau Beispiel", ("person", "other")),
        ("Füge Minka als Katze hinzu", "Minka", ("animal", None)),
        ("Füge die Kita Regenbogen hinzu", "Kita Regenbogen", ("institution", None)),
    ],
)
def test_somebody_joins_after_a_yes(t: Talk, text: str, name: str, stored: tuple[str, str | None]) -> None:
    assert "Richtig?" in t.say(text) and name not in people(t)
    t.say("ja")
    assert people(t)[name] == stored


def test_who_that_is_is_asked_once(t: Talk) -> None:
    asked = t.say("Karl Beispiel gehört auch zur Familie")
    assert asked == cli_text.WHO_IS_TEXT.format(name="„Karl Beispiel“")
    t.say("mein Onkel")
    t.say("ja")
    assert people(t)["Karl Beispiel"] == ("person", "relative")


def test_several_are_confirmed_one_after_the_other(t: Talk) -> None:
    t.say("Füge Ben und Lea als Kinder hinzu")
    assert "„Lea“" in t.say("ja") and "Lea" not in people(t)
    t.say("ja")
    assert {"Ben", "Lea"} <= {*people(t)}


@pytest.mark.parametrize(
    "text", ["Füge Milch hinzu", "Die Torte gehört auch dazu", "Leg eine Decke an", "Noch ein Paket Windeln"]
)
def test_a_thing_does_not_join_the_family(text: str) -> None:
    assert chat_facts.sentence(text, date(2027, 1, 15)) is None


def test_a_birthday_without_a_year_comes_every_year(t: Talk) -> None:
    t.say("Tante Paula hat am 3. Mai Geburtstag")
    t.say("ja")
    t.say("ja")
    [every] = [e.content for e in memory.entries(t.conn, M1, "rhythm", "active")]
    assert isinstance(every, Rhythm)
    assert (every.first_on, every.every, every.unit) == (date(2027, 5, 3), 12, "month")


def test_a_person_gets_the_right_name_and_day(t: Talk) -> None:
    for text in ("Unser Kind heißt Ida", "Ida heißt eigentlich Ida Beispiel", "Ida hat am 20.2.2021 Geburtstag"):
        t.say(text)
        t.say("ja")
    [ida] = [e.content for e in memory.entries(t.conn, M1, "fact", "active")]
    assert isinstance(ida, Fact)
    assert (ida.name, ida.role, ida.born_on) == ("Ida Beispiel", "child", date(2021, 2, 20))


def test_family_shows_who_is_known_and_how_to_change_it(t: Talk) -> None:
    assert t.say("Familie") == cli_text.NO_FAMILY_TEXT
    t.all("Unser Kind heißt Ida", "ja", "Unser Hund heißt Rex", "ja")
    shown = t.say("Wer gehört zur Familie?")
    assert "„Ida“" in shown and "„Rex“" in shown and shown.endswith(cli_text.FAMILY_HOW_TEXT)


def test_such_a_sentence_counts_during_the_round(t: Talk) -> None:
    t.until("animals")
    t.say("Onkel Karl gehört auch zur Familie")
    after = t.say("ja")
    assert people(t)["Karl"] == ("person", "relative") and Q["animals"] in after


@pytest.mark.parametrize("text", ["Füge die Nummer von Oma hinzu", "Oma soll dir auch schreiben können"])
def test_who_may_write_is_set_on_the_pi(t: Talk, text: str) -> None:
    assert t.say(text) == cli_text.WHO_MAY_WRITE_TEXT and people(t) == {}


# ---- the state of moss ----


@pytest.mark.parametrize("text", ["Was ist das Protokoll?", "Was gibt es morgen in der Pause?"])
def test_what_something_is_is_no_question_about_the_state(t: Talk, text: str) -> None:
    assert chat_state.claim(t.conn, M1, text, 0, None) is None


def test_the_protocol_of_this_parent_only(t: Talk) -> None:
    t.say("Protokoll an")
    assert t.say("ist das protokoll noch an?") == "Ja, dein Protokoll ist an. Ausschalten und löschen: Protokoll aus"
    t.say("Hallo", member=M2)
    assert t.say("Läuft das Protokoll?", member=M2) == "Nein, dein Protokoll ist aus. Einschalten: Protokoll an"
    assert t.say("Ist das Protokoll aus?", member=M2).startswith("Dein Protokoll ist aus.")


def test_the_pause_and_the_next_briefing(t: Talk) -> None:
    assert "keine Pause" in t.say("Bist du auf Pause?")
    t.say("Pause")
    assert "Uhr ist Pause. Beenden: Weiter" in t.say("Wie lange ist noch Pause?")
    assert "keine Pause" in t.say("Ist gerade Pause?", member=M2)
    t.say("Weiter")
    t.say("Briefing um 8")
    assert t.say("Wann kommt das nächste Briefing?").startswith("Morgen um 08:00 Uhr")


@pytest.mark.parametrize(
    ("question", "answer"),
    [("Wie bist du eingestellt?", "Morgenbriefing um"), ("Ist Claude erreichbar?", "Soweit ich weiß, ja.")],
)
def test_the_settings_and_claude(t: Talk, question: str, answer: str) -> None:
    assert answer in t.say(question)


@pytest.mark.parametrize("text", ["Wann ist die Pause bei Mika?", "Was ist mit dem Protokoll vom Elternabend?"])
def test_a_question_about_something_else_is_none_of_these(t: Talk, text: str) -> None:
    assert chat_state.claim(t.conn, M1, text, 0, None) is None
