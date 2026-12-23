"""Part V4a: from memory to the name list of the filter (rows F4, F35). All names are invented."""

import inspect
import sqlite3
from collections.abc import Callable, Iterator
from datetime import date
from itertools import permutations, product
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World
from memory_world import active, add, person, plan, set_status

from moss import family, memory, privacy
from moss.memory import SHARED, Fact, Viewer, Word
from moss.privacy import Filtered, Name, NotSent, Piece, is_health, outgoing, restore


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def sent(conn: sqlite3.Connection, text: str, run: str = "verstehen", viewer: Viewer = SHARED) -> Filtered:
    """What the real filter makes of one message with the list of this moment."""
    names, plain_words = family.for_filter(conn, viewer)
    pieces = [Piece(text=text, private=False, health=False, creator=1)]
    today = date(2027, 1, 15)
    result = outgoing(run, pieces, names=names, plain_words=plain_words, asked_by=1, today=today, birthday=None)
    assert not isinstance(result, NotSent), result
    return result


def placeholders(conn: sqlite3.Connection, text: str) -> dict[str, int]:
    return sent(conn, text).counts


def assert_empty(error: BaseException) -> None:
    """The error says nothing about the family, also not in what a debugger or a log could find behind it."""
    assert str(error) == "family list unusable"
    assert error.__context__ is None and error.__cause__ is None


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
    assert family.for_filter(w.conn, SHARED) == ((name,), ())
    assert placeholders(w.conn, "Kuchen für Lena") == {placeholder: 1}


def test_f4_a_practice_reaches_the_filter_as_one_so_its_name_is_health(w: World) -> None:
    active(w.conn, Fact("practice", "Lena"))
    names, plain_words = family.for_filter(w.conn, SHARED)
    assert (names, plain_words) == ((Name("praxis", "Lena", (), "", None),), ())
    assert is_health("Kuchen für Lena", names)
    assert not is_health("Kuchen für Lena", ())


def test_f4_every_entry_is_in_the_list_also_a_proposed_one(w: World) -> None:
    active(w.conn, person("Lena"))
    add(w.conn, Fact("animal", "Mimi"))
    set_status(w.conn, add(w.conn, Fact("place", "Abgelehnt")), "rejected")
    active(w.conn, Fact("circumstance", "Betreuung springt selten jemand ein"))
    names, _ = family.for_filter(w.conn, SHARED)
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
    with pytest.raises(family.Damaged) as info:
        family.for_filter(w.conn, SHARED)
    assert_empty(info.value)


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
    assert family.for_filter(w.conn, SHARED) == ((), ("Quimbel",))
    assert placeholders(w.conn, text) == {}
    assert memory.forget(w.conn, M2, entry_id=number)
    assert placeholders(w.conn, text) == {"UNBEKANNT": 1}


# Words the parents answered: "ja" is an ordinary word, "nein" is a name. In doubt it stays hidden.


def answer(w: World, member_id: int, word: str, *, is_name: bool, private: bool = False) -> None:
    number = add(w.conn, Word(word), by=member_id, private=private)
    decide = memory.reject if is_name else memory.activate
    assert decide(w.conn, member_id, number, NOW).outcome == ("rejected" if is_name else "activated")


@pytest.mark.parametrize("name_first", [True, False])
@pytest.mark.parametrize(
    ("name", "word"),
    [
        (a, b)
        for pair in [("Goessmann", "Gößmann"), ("Joerg", "Jörg"), ("Oezlem", "Özlem")]
        for a, b in permutations(pair)
    ],
)
def test_f35_a_name_of_one_parent_is_never_an_ordinary_word_in_another_spelling(
    w: World, name: str, word: str, name_first: bool
) -> None:
    answers = [(M1, name, True), (M2, word, False)]
    for member_id, spelling, is_name in answers if name_first else reversed(answers):
        answer(w, member_id, spelling, is_name=is_name)
    assert memory.plain_words(w.conn, SHARED) == (word,)  # memory compares in another form: this function has to see it
    names, plain_words = family.for_filter(w.conn, SHARED)
    assert ([n.name for n in names], plain_words) == ([name], ())
    assert [sent(w.conn, f"Kuchen für {x}").texts for x in (name, word)] == [("Kuchen für PERSON_1",)] * 2


@pytest.mark.parametrize("fact", [person("Joerg"), person("Mimi", nicknames=("Joerg",))])
def test_f35_a_stored_name_or_nickname_is_never_an_ordinary_word(w: World, fact: Fact) -> None:
    active(w.conn, fact)
    answer(w, M1, "Jörg", is_name=False)
    answer(w, M1, "Quimbel", is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ("Quimbel",)
    assert placeholders(w.conn, "Kuchen für Jörg") == {"KIND": 1}


@pytest.mark.parametrize("word", ["Stark", "Lang", "Will", "Kurz"])
def test_d9_a_word_confirmed_as_a_name_is_replaced_also_where_it_could_be_a_word(w: World, word: str) -> None:
    text = f"{word} kommt morgen"
    assert sent(w.conn, text).texts == (text,)  # at the start of a sentence it is an ordinary word
    answer(w, M1, word, is_name=True)
    (name,), plain_words = family.for_filter(w.conn, SHARED)
    assert (name.art, name.name, name.rolle, name.geburtsdatum, plain_words) == ("person", word, "andere", None, ())
    assert sent(w.conn, text).texts == ("PERSON_1 kommt morgen",)
    assert sent(w.conn, f"Morgen kommt {word}").texts == ("Morgen kommt PERSON_1",)


def test_d9_the_price_an_ordinary_word_that_is_also_a_name_is_replaced_too(w: World) -> None:
    for word in ("Lang", "Will"):
        answer(w, M1, word, is_name=True)
    assert sent(w.conn, "Lang schlafen").texts == ("PERSON_1 schlafen",)
    assert sent(w.conn, "ich will lang schlafen").texts == ("ich PERSON_1 PERSON_2 schlafen",)
    assert sent(w.conn, "eine lange Reise").texts == ("eine lange Reise",)


def test_d9_a_word_the_list_already_covers_does_not_blur_who_is_meant(w: World) -> None:
    active(w.conn, person("Lena Stark"))
    active(w.conn, person("Anna-Mia", nicknames=()))
    for word in ("Lena", "Leni", "Stark", "Anna-Mia"):
        answer(w, M1, word, is_name=True)
    names, _ = family.for_filter(w.conn, SHARED)
    assert [n.name for n in names] == ["Lena Stark", "Anna-Mia"]
    assert placeholders(w.conn, "Kuchen für Lena") == {"KIND": 1}


@pytest.mark.parametrize("member_id", [M1, M2])
@pytest.mark.parametrize("name_first", [True, False])
@pytest.mark.parametrize(
    ("child", "other"),
    [("Jona", "Jonas"), ("Jöna", "Joenas"), ("Joena", "Jönas"), ("Han", "Hans"), ("Rose", "Röschen")],
)
def test_d9_a_called_name_that_looks_like_a_form_of_a_listed_one_is_a_person_of_its_own(
    w: World, child: str, other: str, name_first: bool, member_id: int
) -> None:
    def the_child() -> None:
        active(w.conn, person(child, nicknames=()))

    def the_other() -> None:
        answer(w, member_id, other, is_name=True)

    for step in (the_other, the_child) if name_first else (the_child, the_other):
        step()
    both = sent(w.conn, f"{child} und {other} kommen", "durchdenken")
    assert both.texts == ("KIND_1 und PERSON_1 kommen",)
    assert both.ages == (("KIND_1", 4),)
    alone = sent(w.conn, f"{other} Kuchen", "durchdenken")
    assert (alone.texts, alone.ages) == (("PERSON_1 Kuchen",), ())
    assert restore(both, [(both.texts[0], 100)]) == (f"{child} und {other} kommen",)
    assert restore(alone, [(alone.texts[0], 100)]) == (f"{other} Kuchen",)


def test_d9_without_a_confirmed_name_the_genitive_reading_stays(w: World) -> None:
    """Known: moss cannot tell Jonas from the cake of Jona until a parent says that Jonas is somebody."""
    active(w.conn, person("Jona", nicknames=()))
    assert sent(w.conn, "Jona und Jonas kommen").texts == ("KIND_1 und KIND_1 kommen",)


def test_d9_two_spellings_of_one_name_are_one_entry(w: World) -> None:
    answer(w, M1, "Goessmann", is_name=True)
    answer(w, M2, "Gößmann", is_name=True)
    assert [n.name for n in family.for_filter(w.conn, SHARED)[0]] == ["Goessmann"]


# D-1: the filter knows a name also inside a word, so an ordinary word must not carry one anywhere

LISTS = {
    "fact": lambda name: person(name, nicknames=()),
    "nickname": lambda name: person("Mimi", nicknames=(name,)),
    "part": lambda name: person(f"Mimi {name}", nicknames=()),
    "called": None,
}


@pytest.mark.parametrize("name_first", [True, False])
@pytest.mark.parametrize("where", LISTS)
@pytest.mark.parametrize("name", ["Quimbel", "Gößmar", "Goessmar"])
def test_d1_no_word_with_a_listed_name_in_it_is_ordinary(w: World, name: str, where: str, name_first: bool) -> None:
    spellings = {name, name.replace("Göß", "Goess"), name.replace("Goess", "Göß")}
    words = [
        word
        for s in sorted(spellings)
        for word in (s, f"{s}party", f"{s}tag", f"Lieblings{s.lower()}", f"Vor{s.lower()}party", f"{s}s", f"{s}chen")
    ]

    def the_name() -> None:
        if (fact := LISTS[where]) is None:
            answer(w, M1, name, is_name=True)
        else:
            active(w.conn, fact(name))

    def the_words() -> None:
        for word in words:
            if where != "called" or word != name:  # memory asks about one spelling only once
                answer(w, M2, word, is_name=False)
        answer(w, M2, "Halmaturnier", is_name=False)

    for step in (the_name, the_words) if name_first else (the_words, the_name):
        step()
    assert family.for_filter(w.conn, SHARED)[1] == ("Halmaturnier",)
    for word in words:
        text = sent(w.conn, f"Kuchen für {word}").texts[0]
        assert "quimbel" not in text.lower() and "mar" not in text.lower(), text


@pytest.mark.parametrize(
    ("name", "word"),
    [
        ("Ina", "Chinapfanne"),  # no shortest length: the price is a placeholder too many
        ("Rose", "Röschenparty"),  # the small form has other letters: here only the filter itself sees the name
    ],
)
def test_d1_short_names_and_small_forms_count_too(w: World, name: str, word: str) -> None:
    active(w.conn, person(name, nicknames=()))
    answer(w, M1, word, is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ()


@pytest.mark.parametrize("called", [True, False])
@pytest.mark.parametrize(
    ("name", "word"),
    [
        ("Rose", "Lieblingsröschen"),
        ("Rose", "Röschenfest"),
        ("Rose", "Lieblingsröschenfest"),
        ("Rose", "Röschensfest"),
        ("Rose", "LIEBLINGSRÖSCHENFEST"),
        ("Rose", "Kuchenröschenkuchen"),  # not only the first or the last ending
        ("Rose", "Vorrösleintag"),
        ("Lena", "Lenchentag"),
        ("Karl", "Kärlchenfest"),
    ],
)
def test_f1_a_small_form_counts_anywhere_in_a_word(w: World, name: str, word: str, called: bool) -> None:
    if called:
        answer(w, M1, name, is_name=True)
    else:
        active(w.conn, person(name, nicknames=()))
    answer(w, M2, word, is_name=False)
    answer(w, M2, "Zorkelkuchen", is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ("Zorkelkuchen",)
    assert word not in sent(w.conn, f"Kuchen für {word}").texts[0]


EVERYDAY = """
    Mädchen Kuchen Kaninchen Fräulein Märchen Hähnchen Eichhörnchen Brötchen Plätzchen Würstchen Päckchen Körbchen
    Kätzchen Hündchen Vögelchen Bärchen Häschen Mäuschen Schäfchen Entchen Pferdchen Männchen Tierchen Blümchen Bäumchen
    Sternchen Häuschen Bettchen Deckchen Jäckchen Mützchen Söckchen Höschen Täschchen Fläschchen Gläschen Tässchen
    Büchlein Veilchen Gänseblümchen Schneeglöckchen Rotkäppchen Dornröschen Schneewittchen Bisschen Stückchen Grübchen
    Vöglein Sträußchen Ständchen Pärchen Teilchen Knochen Drachen Wochenende Zeichen München Kirchen Allein Familie
    Mädchenabend Kaninchenstall Märchenstunde Brötchentüte Plätzchendose Drachenfest Kirchenchor Kuchenbuffet
    Seepferdchen Meerschweinchen Glühwürmchen Sandmännchen Strichmännchen Wochenplan Zeichenkurs
""".split()


def test_f1_everyday_words_with_such_an_ending_still_pass(w: World) -> None:
    assert len(EVERYDAY) >= 50
    for name in ("Lena", "Emma", "Marie", "Greta", "Paul", "Jonas", "Felix", "Karl"):
        active(w.conn, person(name, nicknames=()))
    for word in EVERYDAY:
        answer(w, M1, word, is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == tuple(EVERYDAY)
    text = " ".join(f"Morgen gibt es {word}!" for word in EVERYDAY)
    assert sent(w.conn, text).texts == (text,)


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("Anna", {"Männchen", "Sandmännchen", "Strichmännchen"}),
        ("Nina", {"Kaninchen", "Kaninchenstall"}),
        ("Ada", {"Mädchen", "Mädchenabend"}),
        ("Rose", {"Dornröschen"}),
        ("Erna", {"Sternchen"}),
    ],
)
def test_f1_the_price_some_names_keep_an_everyday_word_from_being_ordinary(
    w: World, name: str, words: set[str]
) -> None:
    active(w.conn, person(name, nicknames=()))
    for word in EVERYDAY:
        answer(w, M1, word, is_name=False)
    assert set(EVERYDAY) - set(family.for_filter(w.conn, SHARED)[1]) == words


def test_the_filter_is_asked_once_and_without_the_ordinary_words(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """With them it would look at the ordinary words first, and only the second look would be left."""
    answer(w, M1, "Rose", is_name=True)
    for word in ("Röschenparty", "Halmaturnier"):
        answer(w, M2, word, is_name=False)
    asked: list[tuple[object, list[str]]] = []

    def spy(run: str, pieces: list[Piece], **how: object) -> Filtered | NotSent:
        asked.append((how["plain_words"], [n.name for n in how["names"]]))  # type: ignore[attr-defined]
        return outgoing(run, pieces, **how)  # type: ignore[arg-type]

    monkeypatch.setattr(privacy, "outgoing", spy)
    assert family.for_filter(w.conn, SHARED)[1] == ("Halmaturnier",)
    assert asked == [((), ["Rose"])]


def test_a_confirmed_word_is_compared_as_the_filter_writes_it(w: World) -> None:
    answer(w, M1, "Halma\u017fport", is_name=False)  # the old long s, which the filter writes as "s"
    assert sent(w.conn, "Morgen ist Halma\u017fport").texts == ("Morgen ist Halmasport",)


# E-1, E-2: the filter itself is asked, so its exceptions and its short forms count here too


def looks_like_a_small_form() -> list[tuple[str, str]]:
    """Each word the filter does not read as a small form, with every name its letters would lead to."""
    pairs = [(word, stem) for word in privacy._NO_SMALL_FORM for stem in privacy._without_diminutive(word)]
    return sorted({(word.title(), stem.title()) for word, stem in pairs if len(stem) > 2})


def test_e1_no_called_name_covers_another_one_that_the_filter_does_not_find_through_it(w: World) -> None:
    """All pairs from the filter's own list ("Kirchen" and "Kira"), and the ones of the reviews with umlauts."""
    typed = [
        ("Plätzchen", "Platz"),
        ("Hähnchen", "Hahn"),
        ("Jäckchen", "Jack"),
        ("Mädchen", "Mady"),
        ("Märchen", "Mara"),
    ]
    pairs = [*looks_like_a_small_form(), *typed]
    assert {word.lower() for word, _ in pairs} >= privacy._NO_SMALL_FORM and ("Kirchen", "Kira") in pairs
    for first, second in (order for pair in pairs for order in permutations(pair)):
        people = family._people((first, second), [])
        assert sorted(n.name for n in people) == sorted((first, second))
        for word in (first, second):
            pieces = [Piece(text=f"Morgen kommt {word}", private=False, health=False, creator=1)]
            pieces += [Piece(text=f"{word} kommt", private=False, health=False, creator=1)]
            today = date(2027, 1, 15)
            result = outgoing("verstehen", pieces, names=people, plain_words=(), asked_by=1, today=today, birthday=None)
            assert isinstance(result, Filtered)
            assert result.texts == ("Morgen kommt PERSON_1", "PERSON_1 kommt"), (first, second)


@pytest.mark.parametrize("member_id", [M1, M2])
@pytest.mark.parametrize(
    "words",
    [
        order
        for pair in [
            ("Kirchen", "Kira"),
            ("Plätzchen", "Platz"),
            ("Hähnchen", "Hahn"),
            ("Jäckchen", "Jack"),
            ("Mädchen", "Mady"),
            ("Märchen", "Mara"),
            ("Brunchen", "Bruno"),
            ("Heinlein", "Hein"),
            ("Gretchen", "Greta"),
            ("Quimbelchen", "Quimbel"),
            ("Röschen", "Rose"),
        ]
        for order in permutations(pair)
    ],
)
def test_e1_two_called_names_are_two_people_unless_one_is_the_genitive(
    w: World, words: tuple[str, str], member_id: int
) -> None:
    for asked, word in zip((member_id, M1 + M2 - member_id), words, strict=True):
        answer(w, asked, word, is_name=True)
    text = "{} und {} kommen".format(*words)
    result = sent(w.conn, text)
    assert result.texts == ("PERSON_1 und PERSON_2 kommen",)
    assert restore(result, [(result.texts[0], 100)]) == (text,)
    assert [sent(w.conn, f"Morgen kommt {word}").texts for word in words] == [("Morgen kommt PERSON_1",)] * 2


@pytest.mark.parametrize("member_id", [M1, M2])
@pytest.mark.parametrize("name_first", [True, False])
@pytest.mark.parametrize(
    ("street", "word"),
    [
        (street, word)
        for street, words in {
            "Lindenstraße": ["Lindenstrparty", "Lindenstrfest", "Vorlindenstr", "Lindenstraßenfest", "Lindenstr"],
            "Lindenstrasse": ["Lindenstrfest", "Vorlindenstr"],
            "Lindenstr": ["Lindenstraßenfest", "Lindenstrfest", "Vorlindenstraße"],
            "Lindenstraßenbahn": ["Vorlindenstraßenbahn"],
        }.items()
        for word in words
    ],
)
def test_e2_a_listed_street_counts_in_its_long_and_its_short_form(
    w: World, street: str, word: str, name_first: bool, member_id: int
) -> None:
    def the_street() -> None:
        active(w.conn, Fact("place", street))

    def the_word() -> None:
        answer(w, member_id, word, is_name=False)

    for step in (the_street, the_word) if name_first else (the_word, the_street):
        step()
    answer(w, member_id, "Strandquimbel", is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ("Strandquimbel",)
    assert "inden" not in sent(w.conn, f"Treffen beim {word}").texts[0]


def test_e2_two_words_that_are_one_listed_name_together_stay_hidden(w: World) -> None:
    active(w.conn, person("Rosemarie", nicknames=()))
    for word in ("Rose", "Marie"):
        answer(w, M1, word, is_name=False)
    assert placeholders(w.conn, "Kuchen für Rose Marie") == {"KIND": 1}


def test_e1_a_called_name_of_two_letters_does_not_hide_every_word_with_the_first(w: World) -> None:
    answer(w, M1, "As", is_name=True)
    answer(w, M2, "Halmaturnier", is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ("Halmaturnier",)
    assert sent(w.conn, "Morgen kommt As").texts == ("Morgen kommt PERSON_1",)


def test_e1_a_called_name_the_filter_would_let_through_stops_everything(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer(w, M1, "Stark", is_name=True)
    assert len(family.for_filter(w.conn, SHARED)[0]) == 1
    monkeypatch.setattr(family, "_people", lambda called, listed: [])
    with pytest.raises(ValueError) as info:
        family.for_filter(w.conn, SHARED)
    assert_empty(info.value)


def test_e1_a_fault_in_the_filter_gives_no_list(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    answer(w, M1, "Halmaturnier", is_name=False)
    monkeypatch.setattr(privacy, "_items", None)
    with pytest.raises(ValueError) as info:
        family.for_filter(w.conn, SHARED)
    assert_empty(info.value)
    assert type(info.value) is ValueError


@pytest.mark.parametrize("word", ["🎉", "Fieber"])
def test_a_word_the_filter_drops_or_stops_is_not_handed_on_and_no_fault(w: World, word: str) -> None:
    answer(w, M1, word, is_name=False)
    assert family.for_filter(w.conn, SHARED) == ((), ())
    answer(w, M1, "Halmaturnier", is_name=False)
    assert family.for_filter(w.conn, SHARED) == ((), ("Halmaturnier",))


@pytest.mark.parametrize("word", ["🎉", "?!", "18.05."])
def test_a_called_name_without_a_word_in_it_is_no_fault(w: World, word: str) -> None:
    answer(w, M1, word, is_name=True)
    assert len(family.for_filter(w.conn, SHARED)[0]) == 1


def test_a_confirmed_word_the_filter_knows_only_at_the_start_of_a_sentence_is_handed_on(w: World) -> None:
    assert placeholders(w.conn, "Morgen kommt Stark") == {"UNBEKANNT": 1}
    answer(w, M1, "Stark", is_name=False)
    assert sent(w.conn, "Morgen kommt Stark").texts == ("Morgen kommt Stark",)


def test_a_word_shared_by_two_entries_is_not_ordinary_either(w: World) -> None:
    active(w.conn, person("Rose", nicknames=()))
    active(w.conn, Fact("place", "Rose"))
    answer(w, M1, "Röschenparty", is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == ()


def test_e3_known_the_way_back_writes_the_form_the_parent_was_asked_about(w: World) -> None:
    """Known: the filter keeps one spelling for a person. Nothing leaves; `as_typed` gives the typed word."""
    answer(w, M1, "Starks", is_name=True)
    result = sent(w.conn, "Stark kommt morgen")
    assert restore(result, [(result.texts[0], 100)]) == ("Starks kommt morgen",)
    assert privacy.as_typed(result, 0, 0, len("PERSON_1")) == "Stark"


def test_d1_a_called_short_form_of_a_street_counts(w: World) -> None:
    active(w.conn, Fact("place", "Quimbelstraße"))
    answer(w, M1, "Quimbelstr", is_name=True)
    answer(w, M1, "Quimbelstrfest", is_name=False)
    names, plain_words = family.for_filter(w.conn, SHARED)
    assert ([n.name for n in names], plain_words) == (["Quimbelstraße", "Quimbelstr"], ())


@pytest.mark.parametrize("word", ["Quimbelstraße", "Quimbelstrasse"])
def test_d1_a_called_street_in_the_listed_spelling_is_no_second_entry(w: World, word: str) -> None:
    active(w.conn, Fact("place", "Quimbelstraße"))
    answer(w, M1, word, is_name=True)
    assert [n.name for n in family.for_filter(w.conn, SHARED)[0]] == ["Quimbelstraße"]
    assert placeholders(w.conn, "Treffen in der Quimbelstraße") == {"ORT": 1}


def test_d1_ordinary_words_still_pass(w: World) -> None:
    active(w.conn, person("Lena Stark"))
    active(w.conn, person("Oma Erna", role="relative", nicknames=()))
    active(w.conn, Fact("institution", "Haus der Quimbel"))
    answer(w, M1, "Goessmar", is_name=True)
    answer(w, M1, "🎉", is_name=True)
    # "Oma", "Haus" and "der" are no names for the filter either
    words = ("Halmaturnier", "Omabesuchstag", "Hausparty", "Derbyfan", "Bastelkram", "Gosmar")
    for word in words:
        answer(w, M2, word, is_name=False)
    assert family.for_filter(w.conn, SHARED)[1] == words
    assert sent(w.conn, "Das Halmaturnier ist morgen").texts == ("Das Halmaturnier ist morgen",)


# D-2, D-4: one person, whatever ending the word had when the parent was asked


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize(
    ("word", "base", "genitive"),
    [
        ("Starks", "Stark", "Starks"),
        ("Stark", "Stark", "Starks"),
        ("Kurz's", "Kurz", "Kurz'"),
        ("Kurz'", "Kurz", "Kurz'"),
        ("Hans", "Hans", "Hans'"),
        ("Hans'", "Hans", "Hans'"),
        ("Max", "Max", "Max'"),
        ("Max's", "Max", "Max'"),
        ("Hans's", "Hans", "Hans'"),
    ],
)
def test_d2_a_called_name_is_replaced_with_and_without_its_genitive(
    w: World, word: str, base: str, genitive: str, private: bool
) -> None:
    answer(w, M1, word, is_name=True, private=private)
    assert len(family.for_filter(w.conn, SHARED)[0]) == 1
    assert sent(w.conn, f"{base} kommt morgen").texts == ("PERSON_1 kommt morgen",)
    text = sent(w.conn, f"{genitive} Kuchen und {base}").texts[0]
    assert base not in text and placeholders(w.conn, f"{genitive} Kuchen und {base}") == {"PERSON": 1}


@pytest.mark.parametrize(
    "words", [w for pair in product(["Quimbel"], ["Quimbels", "Quimbel's", "Quimbel'"]) for w in permutations(pair)]
)
def test_d4_a_called_name_and_its_genitive_are_one_person(w: World, words: tuple[str, str]) -> None:
    for member_id, word in zip((M1, M2), words, strict=True):
        answer(w, member_id, word, is_name=True)
    names, _ = family.for_filter(w.conn, SHARED)
    assert [n.name for n in names] == ["Quimbel"]
    assert placeholders(w.conn, "Quimbel und Quimbels Kuchen") == {"PERSON": 1}


@pytest.mark.parametrize("words", list(permutations(["Hans", "Hans's", "Hans'"])))
def test_d4_a_name_on_s_with_an_apostrophe_is_one_person(w: World, words: tuple[str, ...]) -> None:
    for word in words:
        answer(w, M1, word, is_name=True)
    assert [n.name for n in family.for_filter(w.conn, SHARED)[0]] == ["Hans"]
    assert placeholders(w.conn, "Hans und Hans' Kuchen und Hans's Ball") == {"PERSON": 1}


def test_d3_a_private_answer_counts_for_both_parents(w: World) -> None:
    answer(w, M1, "Goessmann", is_name=True, private=True)
    answer(w, M2, "Gößmann", is_name=False)
    assert ([n.name for n in family.for_filter(w.conn, SHARED)[0]], family.for_filter(w.conn, SHARED)[1]) == (
        ["Goessmann"],
        (),
    )


# A private yes to an ordinary word is about the texts of that parent only


@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("creator", [M1, M2])
def test_viewer_a_private_yes_opens_the_filter_for_its_creator_only(w: World, creator: int, private: bool) -> None:
    answer(w, creator, "Quimbel", is_name=False, private=private)
    for viewer in (M1, M2, SHARED):
        clear = not private or viewer == creator
        assert family.for_filter(w.conn, viewer) == ((), ("Quimbel",) if clear else ())
        text = sent(w.conn, "Kuchen für Quimbel", viewer=viewer).texts[0]
        assert text == ("Kuchen für Quimbel" if clear else "Kuchen für UNBEKANNT_1")


# after a shared answer nobody is asked again: so the first of two different ones is private
@pytest.mark.parametrize("second_private", [True, False])
@pytest.mark.parametrize("name_first", [True, False])
@pytest.mark.parametrize(("first", "second"), [(M1, M2), (M2, M1)])
def test_viewer_a_called_name_counts_for_everybody(
    w: World, first: int, second: int, name_first: bool, second_private: bool
) -> None:
    answer(w, first, "Quimbel", is_name=name_first, private=True)
    answer(w, second, "Quimbel", is_name=not name_first, private=second_private)
    for viewer in (M1, M2, SHARED):
        names, plain_words = family.for_filter(w.conn, viewer)
        assert ([n.name for n in names], plain_words) == (["Quimbel"], ())
        assert sent(w.conn, "Kuchen für Quimbel", viewer=viewer).texts == ("Kuchen für PERSON_1",)


def test_viewer_a_word_that_becomes_shared_counts_for_both_and_taking_that_back_leaves_the_private_one(
    w: World,
) -> None:
    answer(w, M1, "Quimbel", is_name=False, private=True)
    assert [family.for_filter(w.conn, v)[1] for v in (M1, M2, SHARED)] == [("Quimbel",), (), ()]
    number = add(w.conn, Word("Quimbel"), by=M2)
    assert family.for_filter(w.conn, M2)[1] == ()  # only asked so far
    assert memory.activate(w.conn, M2, number, NOW).outcome == "activated"
    for viewer in (M1, M2, SHARED):
        assert sent(w.conn, "Kuchen für Quimbel", viewer=viewer).texts == ("Kuchen für Quimbel",)
    assert memory.forget(w.conn, M2, entry_id=number)
    assert [family.for_filter(w.conn, v)[1] for v in (M1, M2, SHARED)] == [("Quimbel",), (), ()]


@pytest.mark.parametrize("function", [family.for_filter, memory.plain_words])
def test_viewer_no_caller_can_forget_it(function: Callable[..., object]) -> None:
    viewer = inspect.signature(function).parameters["viewer"]
    assert viewer.default is inspect.Parameter.empty


def test_d9_an_open_question_about_a_word_is_neither_a_name_nor_an_ordinary_word(w: World) -> None:
    add(w.conn, Word("Quimbel"))
    assert family.for_filter(w.conn, SHARED) == ((), ())
    assert placeholders(w.conn, "Kuchen für Quimbel") == {"UNBEKANNT": 1}


# Damaged rows: a shorter list would let a name out, so there is no list at all

DAMAGE = {
    "status": "UPDATE entry SET status = 'lost' WHERE id = :n",
    "done": "UPDATE entry SET status = 'done', finished_at = 1 WHERE id = :n",
    "entry gone": "DELETE FROM entry WHERE id = :n",
    "content gone": "DELETE FROM {table} WHERE entry_id = :n",
    "kind of the entry": "UPDATE entry SET kind = 'stock' WHERE id = :n",
    "no text": "UPDATE {table} SET {column} = '' WHERE entry_id = :n",
    "marks only": "UPDATE {table} SET {column} = char(769) || char(8203) WHERE entry_id = :n",
    "broken UTF-8": "UPDATE {table} SET {column} = CAST(x'526f7365ff' AS TEXT) WHERE entry_id = :n",
}
DAMAGE_OF_A_NAME = {
    "a person as a circumstance": "UPDATE fact SET kind = 'circumstance' WHERE entry_id = :n",
    "empty nickname": "UPDATE fact SET nicknames = 'Leni' || char(10) WHERE entry_id = :n",
    "date of birth": "UPDATE fact SET born_on = 'Rose' WHERE entry_id = :n",
}


@pytest.mark.parametrize(
    ("content", "damage"),
    [(c, d) for c in ("fact", "word", "called") for d in DAMAGE] + [("fact", d) for d in DAMAGE_OF_A_NAME],
)
def test_damaged_rows_give_no_list_and_an_error_without_content(w: World, content: str, damage: str) -> None:
    active(w.conn, person("Mimi"))
    number = add(w.conn, person("Lena") if content == "fact" else Word("Lena"))
    set_status(w.conn, number, "rejected" if content == "called" else "active")
    family.for_filter(w.conn, SHARED)
    for trigger in w.conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        w.conn.execute(f"DROP TRIGGER {trigger[0]}")
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute("PRAGMA foreign_keys = OFF")
    table, column = ("fact", "name") if content == "fact" else ("word", "word")
    change = (DAMAGE | DAMAGE_OF_A_NAME)[damage].format(table=table, column=column)
    assert w.conn.execute(change, {"n": number}).rowcount == 1
    with pytest.raises(family.Damaged) as info:
        family.for_filter(w.conn, SHARED)
    assert_empty(info.value)


def test_a_closed_database_is_an_error_but_no_damage(tmp_path: Path) -> None:
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.close()
    with pytest.raises(ValueError) as info:
        family.for_filter(conn, SHARED)
    assert_empty(info.value)
    assert type(info.value) is ValueError


@pytest.mark.parametrize("function", ["lists_intact", "names", "called_names", "plain_words"])
def test_a_locked_database_is_an_error_but_no_damage(w: World, monkeypatch: pytest.MonkeyPatch, function: str) -> None:
    def locked(*_: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(memory, function, locked)
    with pytest.raises(ValueError) as info:
        family.for_filter(w.conn, SHARED)
    assert_empty(info.value)
    assert type(info.value) is ValueError


def test_a_circumstance_and_finished_or_rejected_plans_are_no_damage(w: World) -> None:
    active(w.conn, Fact("circumstance", "Betreuung springt selten jemand ein"))
    set_status(w.conn, add(w.conn, plan()), "done")
    set_status(w.conn, add(w.conn, plan("Fasching")), "rejected")
    assert family.for_filter(w.conn, SHARED) == ((), ())


def test_e1_the_work_for_a_hostile_word_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Counted in pieces for the filter: each word once, and no more than its letters for each of two small endings."""
    counts: list[int] = []
    real = privacy.outgoing

    def counting(run: str, pieces: Any, **rest: Any) -> Any:
        counts.append(len(pieces))
        return real(run, pieces, **rest)

    monkeypatch.setattr(privacy, "outgoing", counting)
    fine = ("x" * 100, "x" * 32 + "chenlein", "Zwirbelkätzchenkörbchen")
    hostile = ("chen" * 25, "chen" * 3, "x" * 33 + "chenlein", "x" * 92 + "chen")
    assert family._still_ordinary((*hostile, *fine), (), ()) == fine
    assert sum(counts) <= len(hostile) + len(fine) + 4 * 40
