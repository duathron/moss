"""Part V4b, task B4: what a parent reads, by the one reason of `understand` (plan V4, D7, D8, D10; F16 to F47)."""

import re
import sqlite3
import unicodedata
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, NOW, NOW_DT, SENTENCE, World, put_row
from llm_world import ScriptedClaude, make_engine
from memory_world import active

from moss import brain, chat, claude, cli_text, memory, scheduler
from moss.brain import REASONS, Offer, Reading, by_code
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Failed
from moss.memory import Fact
from moss.privacy import NotSent
from moss.visible import one_form, plain

UNKNOWN = "Das habe ich nicht verstanden. Schreibe Hilfe für eine Übersicht."
HEALTH = (
    "Das klingt nach Gesundheit, das schicke ich nicht an Claude. Schreib mir bitte Tag, Uhrzeit und Text, "
    "zum Beispiel: Erinnere mich am Freitag um 14 Uhr an den Zahnarzt."
)
LETTER = (
    "In dem Text geht es auch um Gesundheit, darum schicke ich ihn nicht an Claude. Schreib mir bitte in einem "
    "eigenen Satz, woran ich dich wann erinnern soll."
)
DOWN = (
    "Ich kann gerade nicht nachdenken. Einfache Sätze verstehe ich trotzdem, zum Beispiel: "
    "Erinnere mich morgen um 15 Uhr an das Paket."
)
QUOTA = (
    "Mein Kontingent für Claude ist gerade aufgebraucht. Einfache Sätze verstehe ich weiter, zum Beispiel: "
    "Erinnere mich morgen um 15 Uhr an das Paket."
)
DAMAGED = (
    "Mein Gedächtnis ist beschädigt. Wer moss eingerichtet hat, muss es sich ansehen. Bis dahin schicke ich nichts an "
    "Claude. Deine Erinnerungen kommen weiter, und einfache Sätze verstehe ich auch, zum Beispiel: "
    "Erinnere mich morgen um 15 Uhr an das Paket."
)
NOTICE = (
    "Was ich nicht selbst verstehe oder wobei ich weiterdenken soll, liest Claude, ein Sprachmodell von Anthropic in "
    "den USA. Namen, die ich kenne, ersetze ich vorher durch Platzhalter. Was ich als Gesundheit erkenne, schicke ich "
    "nicht. Gespeichert wird nur, was du mit ja bestätigst."
)
WHEN = "Wann soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."
WHEN_PARCEL = (
    "Wann soll ich dich an ‚das Paket‘ erinnern? Schreib es mir bitte in einem Satz, zum Beispiel: "
    "Erinnere mich morgen um 15 Uhr an das Paket."
)
OPEN = "Kannst du mich morgen um 15 Uhr an das Paket erinnern?"
ASKS = "Erinnere mich bald an das Paket"
OF_THE_DOOR = {
    **dict.fromkeys(("refusal", "answer", "schema", "length"), UNKNOWN),
    **dict.fromkeys(("limit", "budget"), QUOTA),
    **dict.fromkeys(("net", "timeout", "http", "size", "internal", "blocked", "auth", "cert", "key", "date"), DOWN),
}


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, *script: Any, released: bool = True, delay: int = 0, access: bool = True) -> str:
    """The reply to one message of a moss that has just started."""
    engine = make_engine(ScriptedClaude(*script), released=released, wall_start=NOW_DT).engine if access else None
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay), engine=engine)
    return out.text


# ---- F16, F47: every reason has its text ----------------------------------------------------------------------------


def test_f47_the_table_has_exactly_the_reasons_of_brain() -> None:
    assert set(chat.WHY_TEXTS) == set(REASONS)
    assert set(OF_THE_DOOR) == set(claude.REASONS)


@pytest.mark.parametrize("reason", claude.REASONS)
def test_f16_each_reason_of_the_door(w: World, reason: Any) -> None:
    assert say(w, OPEN, Failed(reason)) == OF_THE_DOOR[reason]
    assert say(w, ASKS, Failed(reason), delay=1) == WHEN  # the question of the code comes first


@pytest.mark.parametrize(
    ("message", "reply"),
    [
        ("Wann ist die Impfung von Mia Muster?", HEALTH),
        ("Erinnere mich heut um 20 Uhr an die Tabletten", WHEN),
        ("Liebe Eltern,\nam 12.2. feiern wir.\nWer krank ist, bleibt zu Hause.", LETTER),
        ("Wer krank ist, bleibt zu Hause. " + "Bitte bringt einen Kuchen mit. " * 9, LETTER),
        ("👍", UNKNOWN),
        ("Hallo <think>pause</think>", UNKNOWN),
        ("Kuchen " * 600, f"{UNKNOWN}\nSoll ich aus dem Text einen Plan machen, dann schreib: plane das"),
    ],
)
def test_f16_f3_what_the_filter_or_the_length_stops(w: World, message: str, reply: str) -> None:
    assert say(w, message) == reply


@pytest.mark.parametrize(("size", "reply"), [(275, HEALTH), (276, LETTER)])
def test_f3_a_letter_begins_above_275_characters(w: World, size: int, reply: str) -> None:
    message = ("Bitte bringt Kuchen mit, wer nicht krank ist " * 7)[: size - 1] + "."
    assert len(message) == size
    assert say(w, message) == reply


def test_f16_a_fault_of_our_own_and_the_pause(w: World) -> None:
    assert say(w, OPEN, RuntimeError("Mia 7351")) == DOWN
    engine = make_engine(ScriptedClaude(Failed("net"), Failed("net")), wall_start=NOW_DT).engine
    replies = [chat.respond(w.conn, M1, Inbound(CLI_LOCAL, OPEN), NOW_DT, engine=engine)[0].text for _ in range(3)]
    assert replies == [DOWN] * 3 and engine.health.counts["pause"] == 1


def test_f16_without_a_release_or_an_access_it_is_as_before(w: World) -> None:
    assert say(w, OPEN, released=False) == say(w, OPEN, access=False) == UNKNOWN


def test_family_a_damaged_memory_says_that_it_needs_repair(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "lists_intact", lambda conn: False)
    assert say(w, OPEN) == DAMAGED
    assert say(w, ASKS, delay=1) == WHEN
    assert say(w, SENTENCE, delay=2).startswith("Erinnerung am ")


def test_family_a_locked_database_is_not_called_a_damage(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(conn: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(memory, "names", locked)
        assert say(w, OPEN) == DOWN
    assert say(w, OPEN, Reading("erinnerung", "morgen um 15 Uhr", "das Paket"), delay=1).startswith("Erinnerung am ")


def test_family_reminders_still_come_while_the_memory_is_damaged(w: World) -> None:
    number = active(w.conn, Fact("animal", "Luna"))
    put_row(w.conn, 1, None)
    w.conn.execute("DROP TRIGGER IF EXISTS fact_frozen")
    w.conn.execute("PRAGMA foreign_keys = OFF")
    w.conn.execute("DELETE FROM fact WHERE entry_id = ?", (number,))
    assert not memory.lists_intact(w.conn)
    assert say(w, OPEN) == DAMAGED
    sent: list[Any] = []
    scheduler.tick(w.conn, NOW + 1, "cli", CLI_LOCAL.id, sent.append)
    assert [out.text.endswith("Zahnarzt Muster") for out in sent] == [True]


def test_f16_a_fault_inside_the_filter(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brain, "outgoing", lambda *a, **k: NotSent("error"))
    script = ScriptedClaude()
    engine = make_engine(script, wall_start=NOW_DT).engine
    assert chat.respond(w.conn, M1, Inbound(CLI_LOCAL, OPEN), NOW_DT, engine=engine)[0].text == DOWN
    assert engine.health.counts["error"] == 1 and script.reads == 0


@pytest.mark.parametrize(
    ("reason", "reply"),
    [
        *((r, UNKNOWN) for r in ("code", "asked", "off", "long", "empty", "marker")),
        *((r, DOWN) for r in ("pause", "own", "private", "error")),
        *(("health", HEALTH), ("family", DAMAGED)),
        *OF_THE_DOOR.items(),
    ],
)
def test_f16_every_cell_of_the_table(reason: str, reply: str) -> None:
    assert chat.why_text(reason, OPEN) == reply


# ---- D4, D10: the question with the parent's own words --------------------------------------------------------------


def test_d10_the_question_for_the_time_names_the_text_and_shows_a_sentence_the_code_understands(w: World) -> None:
    assert say(w, ASKS, Reading("erinnerung", "bald", "das Paket")) == WHEN_PARCEL
    example = WHEN_PARCEL.split("zum Beispiel: ")[1]
    assert say(w, example, delay=1).startswith("Erinnerung am Sa, 16.01.2027 um 15:00 Uhr: „das Paket“")


@pytest.mark.parametrize("text", [cli_text.HEALTH_TEXT, DOWN, QUOTA, DAMAGED, WHEN])
def test_d10_every_example_is_understood_by_the_code(text: str) -> None:
    assert isinstance(by_code(text.split("zum Beispiel: ")[1], NOW_DT), Offer)


@pytest.mark.parametrize(
    "text", ["das Paket um 17 Uhr", "Oma, morgen, an das Bad", "{} und {0} %s", "später", "(a) 👍 ‚b‘"]
)
def test_d10_the_code_understands_the_example_with_any_text(text: str) -> None:
    got = by_code(chat.question_text(brain.Ask("time", text)).split("zum Beispiel: ")[1], NOW_DT)
    assert isinstance(got, Offer) and (got.proposal.text, got.proposal.at.hour) == (text, 15)


# ---- an "h" the door does not take for an hour ---------------------------------------------------------------------


def an_h(number: str) -> str:
    return (
        f"Bei „{number}“ weiß ich nicht, ob du eine Uhrzeit oder eine Hausnummer meinst, deshalb schicke ich es nicht "
        "an Claude. Schreib die Uhrzeit bitte mit „Uhr“, zum Beispiel: Erinnere mich am Freitag um 19 Uhr an den "
        "Elternabend."
    )


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Elternabend 19h", an_h("19h")),
        ("Turnen 15 h", an_h("15 h")),
        ("Wir wohnen Am Anger 7h, bitte merken", an_h("7h")),
        ("Elternabend 19 Uhr", DOWN),  # refused for something else
        ("Elternabend 119h", DOWN),
        ("Turnen 15 heute", DOWN),
        ("Elternabend 19:30h", DOWN),  # "30h" would not be the number that was typed
        ("Erinnere mich bald an den Elternabend 19h", None),  # the code asks for the time by itself
    ],
)
def test_h_a_refused_message_with_an_h_behind_a_number_says_why(w: World, message: str, expected: str | None) -> None:
    """The refusal is planted: which "h" the door takes for an hour is its own matter."""
    world = make_engine(ScriptedClaude(Failed("blocked")), wall_start=NOW_DT)
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, message), NOW_DT, engine=world.engine)
    if expected is None:
        assert out.text.startswith("Wann soll ich dich ")
    else:
        assert out.text == expected
    assert world.health.counts["blocked"] == 1 and sum(world.health.counts.values()) == 1


def test_h_any_other_reason_keeps_its_own_text(w: World) -> None:
    assert say(w, "Die Impfung von Mia ist 15h") == HEALTH
    for reason in set(REASONS) - {"blocked"}:
        assert chat.why_text(reason, "Elternabend 19h") == chat.WHY_TEXTS[reason]


# ---- F17: the notice ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("access", "released"), [(False, True), (True, False), (True, True)])
def test_f17_the_notice_stands_in_the_help_and_the_first_hello_with_every_access(
    tmp_path: Path, access: bool, released: bool
) -> None:
    world = World(tmp_path, greeted=False)
    unclear = Reading("unklar", None, None)
    given = {"access": access, "released": released}
    goes_out = access  # thinking may send without the release for understanding
    hello, tail = cli_text.FIRST_CONTACT_TEXT, f"\n{NOTICE}" if goes_out else ""
    try:
        first = say(world, "Das geht so", unclear, **given)
        assert first == hello + (f"{NOTICE}\n" if goes_out else "") + UNKNOWN
        assert say(world, "Hilfe", **given, delay=1) == cli_text.HELP_TEXT + tail
        assert say(world, "Das geht so", unclear, **given, delay=2) == UNKNOWN
    finally:
        world.close()


def test_f17_the_help_as_the_first_message_has_the_notice_once(tmp_path: Path) -> None:
    world = World(tmp_path, greeted=False)
    try:
        assert say(world, "Hilfe") == f"{cli_text.HELP_TEXT}\n{NOTICE}"
    finally:
        world.close()


# ---- F29, D8: one spelling ------------------------------------------------------------------------------------------


def test_f29_two_spellings_reach_the_store_and_claude_as_one(w: World) -> None:
    typed = "Kannst du mich morgen um 15 Uhr an Mia’s Wa\u0308sche erinnern?"
    script = ScriptedClaude(lambda text: Reading("erinnerung", "morgen um 15 Uhr", text.split(" an ")[1][:-10]))
    engine = make_engine(script, wall_start=NOW_DT).engine
    memory_name = plain("Mia’s Wa\u0308sche")
    chat.respond(w.conn, M1, Inbound(CLI_LOCAL, typed), NOW_DT, engine=engine)
    [call] = script.calls
    assert "’" not in call.text and "Wäsche" in call.text
    say(w, "nein", delay=1)
    say(w, typed.replace("Kannst du mich", "Erinnere mich").removesuffix(" erinnern?"), delay=2)
    assert [row[1] for row in w.pending()] == ["Mia's Wäsche"] == [memory_name]


def test_f29_a_yes_still_counts_letter_by_letter(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "ja\u0308", Reading("unklar", None, None), delay=1).startswith(cli_text.DROPPED_PREFIX)
    assert w.reminders() == []


@pytest.mark.parametrize("text", ["Wa\u0308sche", "Mia’s", "Äpfel’", "ﬁn 1² 👍🏽 a\u200bb\n„c“"])
def test_f29_the_form_changes_nothing_but_the_two_spellings(text: str) -> None:
    got = one_form(text)
    assert got == one_form(got) and "’" not in got
    assert got == unicodedata.normalize("NFC", text.replace("’", "'"))


def test_f17_no_text_names_a_code_a_reason_or_a_machine_at_home() -> None:
    texts = [*chat.WHY_TEXTS.values(), cli_text.CLAUDE_NOTICE, cli_text.HEALTH_LONG_TEXT, cli_text.NO_TIME_FOR_TEXT]
    assert not [t for t in texts if re.search(r"Heimrechner|API|Fehler|\t|[a-z]+_[a-z]+", t.format(text=""))]
