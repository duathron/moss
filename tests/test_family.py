"""Part V4a: from memory to the name list of the filter (rows F4, F35). All names are invented."""

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from confirm_world import M2, NOW, World
from memory_world import active, add, person, set_status

from moss import family, memory
from moss.memory import Fact, Word
from moss.privacy import Filtered, Name, Piece, is_health, outgoing


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def placeholders(conn: sqlite3.Connection, text: str) -> dict[str, int]:
    """What the real filter makes of one message with the list of this moment."""
    names, plain_words = family.for_filter(conn)
    pieces = [Piece(text=text, private=False, health=False, creator=1)]
    today = date(2027, 1, 15)
    sent = outgoing("verstehen", pieces, names=names, plain_words=plain_words, asked_by=1, today=today, birthday=None)
    assert isinstance(sent, Filtered), sent
    return sent.counts


# F4: every kind, every role, nicknames, date of birth, proposed entries


@pytest.mark.parametrize(
    ("fact", "name", "placeholder"),
    [
        (person("Lena"), Name("person", "Lena", ("Leni", "Lenchen"), "kind", date(2022, 5, 1)), "KIND"),
        (Fact("person", "Lena", role="parent"), Name("person", "Lena", (), "elternteil", None), "ELTERNTEIL"),
        (Fact("person", "Lena", role="relative"), Name("person", "Lena", (), "verwandte", None), "VERWANDTE"),
        (Fact("person", "Lena", role="other"), Name("person", "Lena", (), "andere", None), "PERSON"),
        (
            Fact("animal", "Lena", ("Leni",), born_on=date(2020, 3, 2)),
            Name("tier", "Lena", ("Leni",), "", date(2020, 3, 2)),
            "TIER",
        ),
        (Fact("place", "Lena"), Name("ort", "Lena", (), "", None), "ORT"),
        (Fact("institution", "Lena"), Name("einrichtung", "Lena", (), "", None), "EINRICHTUNG"),
    ],
)
def test_f4_every_kind_and_role_reaches_the_filter(w: World, fact: Fact, name: Name, placeholder: str) -> None:
    active(w.conn, fact)
    assert family.for_filter(w.conn) == ((name,), ())
    assert placeholders(w.conn, "Kuchen für Lena") == {placeholder: 1}


def test_f4_a_practice_reaches_the_filter_as_one_so_its_name_is_health(w: World) -> None:
    active(w.conn, Fact("practice", "Lena"))
    names, plain_words = family.for_filter(w.conn)
    assert (names, plain_words) == ((Name("praxis", "Lena", (), "", None),), ())
    assert is_health("Kuchen für Lena", names)
    assert not is_health("Kuchen für Lena", ())


def test_f4_every_entry_is_in_the_list_also_a_proposed_one(w: World) -> None:
    active(w.conn, person("Lena"))
    add(w.conn, Fact("animal", "Mimi"))
    set_status(w.conn, add(w.conn, Fact("place", "Abgelehnt")), "rejected")
    active(w.conn, Fact("circumstance", "Betreuung springt selten jemand ein"))
    names, _ = family.for_filter(w.conn)
    assert [n.name for n in names] == ["Lena", "Mimi"]


@pytest.mark.parametrize(
    ("kind", "role"), [("robot", None), ("Animal", None), ("person", "pilot"), ("person", None), ("person", "")]
)
def test_f4_an_unknown_kind_or_role_is_an_error_and_there_is_no_list(w: World, kind: str, role: str | None) -> None:
    active(w.conn, person("Mimi"))
    number = active(w.conn, person("Lena"))
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute("UPDATE fact SET kind = ?, role = ? WHERE entry_id = ?", (kind, role, number))
    assert len(memory.names(w.conn)) == 2  # memory hands it on: the error is this function's
    with pytest.raises(ValueError) as info:
        family.for_filter(w.conn)
    assert str(info.value) == "unknown kind or role"
    assert info.value.__cause__ is None and info.value.__suppress_context__ is True


# F35: nothing is remembered between two messages


def test_f35_a_new_name_counts_from_the_next_message_on(w: World) -> None:
    assert placeholders(w.conn, "Kuchen für Lena") == {"UNBEKANNT": 1}
    number = add(w.conn, person("Lena"))
    assert placeholders(w.conn, "Kuchen für Lena") == {"KIND": 1}
    assert memory.reject(w.conn, M2, number, NOW).outcome == "rejected"
    assert placeholders(w.conn, "Kuchen für Lena") == {"UNBEKANNT": 1}


def test_f35_a_word_that_is_no_name_counts_at_once_and_so_does_taking_it_back(w: World) -> None:
    text = "Kuchen für Quimbel"
    assert placeholders(w.conn, text) == {"UNBEKANNT": 1}
    number = active(w.conn, Word("Quimbel"))
    assert family.for_filter(w.conn) == ((), ("Quimbel",))
    assert placeholders(w.conn, text) == {}
    assert memory.forget(w.conn, M2, entry_id=number)
    assert placeholders(w.conn, text) == {"UNBEKANNT": 1}
