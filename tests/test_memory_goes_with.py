"""Part W3-0: what goes with a forgotten check-up, child or name, and what stays (rows F21 to F23 and F38)."""

import ast
import itertools
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import fields, replace
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import active, add, dump, person, plan, rhythm, set_status, step, stock
from test_memory_forget import count, rows
from test_memory_steps import Failing

from moss import checkups, confirm, family, memory, privacy, store, words
from moss.memory import SHARED, Fact, Plan, Word
from moss.scheduler import TZ
from moss.store import Asking, TopicState, carry_over, link_person, person_of


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


BORN = date(2022, 9, 15)  # U9 from 15.08.2027 to 14.03.2028
START = date(2027, 7, 4)


def at(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 17, tzinfo=TZ).timestamp())


def child(w: World, name: str = "Lena", **changes: Any) -> int:
    return active(w.conn, person(name, **{"nicknames": (), "born_on": BORN, **changes}))


def due(w: World, day: date) -> list[tuple[int | None, str]]:
    """What V10 does: the forgotten check-ups come from the store. The new proposals as (child, check-up)."""
    made = checkups.propose_due(w.conn, forgotten=memory.checkup_marks(w.conn), now=at(day))
    found = [memory.entry(w.conn, SHARED, n) for n in made]
    return [(e.content.about, e.content.occasion) for e in found if e is not None and isinstance(e.content, Plan)]


def exam(about: int | None, name: str = "U9", title: str = "", **changes: Any) -> Plan:
    return plan(title or name, kind="checkup", occasion=name, about=about, **changes)


def every_status(w: World, content: Plan) -> list[int]:
    """The same check-up proposed, active, done, rejected, and as an expired copy."""
    numbers = [add(w.conn, content, health=True) for _ in range(5)]
    for number, status in zip(numbers, ("proposed", "active", "done", "rejected"), strict=False):
        set_status(w.conn, number, status)
    assert memory.mark_asked_again(w.conn, SHARED, numbers[4], 0)
    return numbers


def left(w: World, numbers: list[int]) -> list[int]:
    return [n for n in numbers if w.conn.execute("SELECT 1 FROM entry WHERE id = ?", (n,)).fetchone()]


def forget(w: World, number: int, who: int = M1) -> None:
    """The real way: the short question and the yes."""
    assert confirm.ask(w.conn, who, "forget", NOW, entry_id=number)
    assert confirm.answer(w.conn, who, "ja", NOW).outcome == "forgotten"


# F21


def test_f21_a_forgotten_check_up_never_comes_back(w: World) -> None:
    lena, emil = child(w), child(w, "Emil")
    assert due(w, START) == [(lena, "U9"), (emil, "U9")]
    number = next(e.id for e in memory.entries(w.conn, SHARED, "plan", "proposed"))
    forget(w, number)
    assert memory.checkup_marks(w.conn) == {f"checkup-{lena}-9"}
    for week in range(54):
        made = due(w, START + timedelta(weeks=week))
        assert (lena, "U9") not in made
    # a corrected birthday gives the child a new number, and other days for the U9
    fact = memory.entry(w.conn, SHARED, lena)
    assert fact is not None and isinstance(fact.content, Fact)
    later = replace(fact.content, born_on=date(2023, 9, 15))
    new = memory.propose_change(w.conn, M1, lena, later, health=False, now=NOW)
    assert confirm.answer(w.conn, M2, f"ja {new}", NOW).outcome == "activated"
    assert memory.checkup_marks(w.conn) == {f"checkup-{new}-9"}
    seen = [made for week in range(54) for made in due(w, date(2028, 7, 2) + timedelta(weeks=week))]
    assert [made for made in seen if made[0] == new] == []


def test_f21_a_no_forgets_nothing_and_sets_no_marker(w: World) -> None:
    lena = child(w)
    number = add(w.conn, exam(lena), health=True)
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=number)
    before = dump(w.conn)
    assert confirm.answer(w.conn, M1, "nein", NOW).outcome == "kept"
    assert memory.checkup_marks(w.conn) == frozenset()
    assert left(w, [number]) == [number]
    assert [line for line in before if '"question"' not in line] == [x for x in dump(w.conn) if '"question"' not in x]


def test_f21_all_shared_copies_go_and_nothing_else(w: World) -> None:
    lena, emil = child(w), child(w, "Emil")
    shared = every_status(w, exam(lena))
    kept = [
        *every_status(w, exam(emil)),
        *every_status(w, exam(lena, "U8")),
        *every_status(w, exam(None)),
        add(w.conn, exam(lena), private=True, health=True),
        add(w.conn, exam(lena), private=True, health=True, by=M2),
        add(w.conn, plan("U9", occasion="U9", about=lena)),
    ]
    forget(w, shared[1])
    assert left(w, shared) == []
    assert left(w, [lena, emil, *kept]) == [lena, emil, *kept]
    assert memory.checkup_marks(w.conn) == {f"checkup-{lena}-9"}


@pytest.mark.parametrize("who", [M1, M2])
def test_f21_a_private_check_up_goes_alone_and_silences_nobody(w: World, who: int) -> None:
    lena = child(w)
    secret = add(w.conn, exam(lena), private=True, health=True, by=who)
    shared = every_status(w, exam(lena))
    forget(w, secret, who)
    assert left(w, [secret, *shared]) == shared
    assert memory.checkup_marks(w.conn) == frozenset()


@pytest.mark.parametrize("content", [exam(None), exam(1, "Zahnarzt"), plan("U9", occasion="U9", about=1)])
def test_f21_anything_else_goes_alone_without_a_marker(w: World, content: Plan) -> None:
    assert child(w) == 1
    first, second = (add(w.conn, content, health=True) for _ in range(2))
    forget(w, first)
    assert left(w, [first, second]) == [second]
    assert memory.checkup_marks(w.conn) == frozenset()


@pytest.mark.parametrize("target", ["check-up", "child"])
def test_f21_a_stop_anywhere_leaves_all_of_it(w: World, target: str) -> None:
    lena = child(w)
    exams = every_status(w, exam(lena))
    active(w.conn, Word("Lena"))
    memory.set_marker(w.conn, f"checkup-{lena}-8", "1")
    before = dump(w.conn)
    stopped = 0
    for n in range(1, 999):
        failing: Any = Failing(w.conn, n)
        w.conn.execute("BEGIN IMMEDIATE")
        try:
            memory.forget(failing, M1, entry_id=lena if target == "child" else exams[0])
        except sqlite3.OperationalError:
            assert dump(w.conn) == before
            stopped += 1
        w.conn.execute("COMMIT")
        if not failing.hit:
            break
    assert stopped > 5
    assert left(w, exams) == []


# F22


def test_f22_a_forgotten_child_leaves_nothing_that_names_it(w: World) -> None:
    lena = child(w, "Quirlinde", nicknames=("Quirli",))
    emil = child(w, "Emil")
    gone = [
        *every_status(w, exam(lena, title="U9 Quirlinde", steps=(step("mit Quirli hingehen"),))),
        add(w.conn, exam(lena, "Zahnarzt", "Quirlinde zum Zahnarzt"), health=True, by=M2),
        memory.propose_change(w.conn, M1, lena, person("Quirlindis", born_on=BORN), health=False, now=NOW),
    ]
    gone += [
        active(w.conn, Word("Quirlchen", source_entry=gone[1])),
        add(w.conn, Word("Quirlspiel", source_entry=gone[4]), private=True, by=M2),
        active(w.conn, Word("Quirli")),
        active(w.conn, Word("Halskette")),
    ]
    set_status(w.conn, name_word := add(w.conn, Word("quirlinde"), private=True, by=M2), "rejected")
    gone.append(name_word)
    kept = [
        emil,
        *every_status(w, exam(emil)),
        add(w.conn, exam(lena), private=True, health=True, by=M2),
        add(w.conn, exam(lena), private=True, health=True),
        add(w.conn, plan("Fest", about=lena)),
    ]
    put_row(w.conn, 1, None, text="Schuhe kaufen")
    for number in (lena, *gone):
        memory.set_marker(w.conn, f"asked-{M1}-{number}", "2027-01-10")
        memory.set_marker(w.conn, f"shown-{M2}-{number}", "2027-01-10")
    memory.set_marker(w.conn, f"checkup-{lena}-8", "1")
    assert count(w.path, "Quirl") > 0
    forget(w, lena)
    assert left(w, [lena, *gone]) == []
    assert left(w, kept) == kept
    assert rows(w, "reminder") == 1
    assert w.conn.execute("SELECT key FROM app_meta").fetchall() == []
    assert count(w.path, "Quirl") + count(w.path, "quirl") == 0
    # what stays about the child has lost it
    assert [memory.entry(w.conn, who, n).content.about for who, n in ((M2, kept[6]), (M1, kept[7]), (M1, kept[8]))] == [
        None
    ] * 3


def told(w: World, about: int, member: int = M1) -> None:
    """The last question to the member, and how far it is, are about this person."""
    store.set_asking(w.conn, member, Asking("round", "shoe", about, about, NOW, 1))
    store.set_topic_state(w.conn, TopicState("shoe", about, None, "skipped", 2, NOW, None))


def parent(w: World, name: str, member: int) -> int:
    number = add(w.conn, person(name, nicknames=(), role="parent"), by=member)
    assert link_person(w.conn, member, number)
    assert memory.activate(w.conn, member, number, NOW).outcome == "activated"
    return number


def points_to(w: World) -> dict[str, set[int]]:
    """Every number of an entry that is kept outside of it, by the place. Only the places that have one."""
    places = {
        "link": "SELECT entry_id FROM person_member",
        "asking": "SELECT about FROM asking WHERE about IS NOT NULL",
        "topic": "SELECT about FROM asked_topic WHERE about IS NOT NULL",
        "word": "SELECT source_entry FROM word WHERE source_entry IS NOT NULL",
        "question": "SELECT entry_id FROM question WHERE entry_id IS NOT NULL",
        "replaces": "SELECT replaces FROM entry WHERE replaces IS NOT NULL",
    }
    found = {place: {n for (n,) in w.conn.execute(sql)} for place, sql in places.items()}
    keys = [key for (key,) in w.conn.execute("SELECT key FROM app_meta WHERE key GLOB 'asked-*'")]
    found["marker"] = {int(key.rsplit("-", 1)[1]) for key in keys}
    return {place: numbers for place, numbers in found.items() if numbers}


ANNE = person("Anne Muster", nicknames=(), role="parent")


@pytest.mark.parametrize("who", [M1, M2])
def test_f22_a_forgotten_parent_leaves_no_link_no_question_and_no_marker(w: World, who: int) -> None:
    anna, jonas = parent(w, "Anna Muster", M1), parent(w, "Jonas Muster", M2)
    change = memory.propose_change(w.conn, M1, anna, ANNE, health=False, now=NOW)
    assert link_person(w.conn, M1, change)
    for about, member in ((anna, M1), (jonas, M2), (change, M2)):
        told(w, about, member)
    for number in (anna, change, jonas):
        memory.set_marker(w.conn, f"asked-{M2}-{number}", "2027-01-10")
    words = [active(w.conn, Word("Anna")), active(w.conn, Word("Fackel", source_entry=change))]
    assert confirm.ask(w.conn, M1 + M2 - who, "activate", NOW, entry_id=change)
    assert confirm.ask(w.conn, who, "forget", NOW, entry_id=anna)
    assert confirm.answer(w.conn, who, "ja", NOW).outcome == "forgotten"
    assert left(w, [anna, change, *words, jonas]) == [jonas]
    assert points_to(w) == {"link": {jonas}, "topic": {jonas}, "marker": {jonas}}
    assert (person_of(w.conn, M1), person_of(w.conn, M2)) == (None, jonas)
    # the time still protects, and the number of the last answer is never given to another entry
    assert store.asking(w.conn, M1) == Asking("round", "shoe", None, anna, NOW, 1)
    assert store.asking(w.conn, M2) == Asking("round", "shoe", None, change, NOW, 1)
    assert add(w.conn, Word("Halskette")) > words[-1]
    assert w.conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_f22_a_forgotten_change_leaves_the_parent_and_the_questions(w: World) -> None:
    anna = parent(w, "Anna Muster", M1)
    told(w, anna)
    memory.set_marker(w.conn, f"asked-{M1}-{anna}", "2027-01-10")
    before = points_to(w)
    change = memory.propose_change(w.conn, M2, anna, ANNE, health=False, now=NOW)
    memory.set_marker(w.conn, f"asked-{M1}-{change}", "2027-01-17")
    told(w, change, M2)
    forget(w, change)
    assert points_to(w) == before
    assert person_of(w.conn, M1) == anna


@pytest.mark.parametrize("confirmed", [True, False])
def test_f22_all_that_points_to_a_parent_goes_on_to_the_new_number(w: World, confirmed: bool) -> None:
    if confirmed:
        old = parent(w, "Anna Muster", M1)
    else:
        old = add(w.conn, person("Anna Muster", nicknames=(), role="parent"))
        assert link_person(w.conn, M1, old)
    told(w, old)
    memory.set_marker(w.conn, f"asked-{M1}-{old}", "2027-01-10")
    word = add(w.conn, Word("Halskette", source_entry=old))
    number = carry_over(w.conn, old, lambda: memory.propose_change(w.conn, M1, old, ANNE, health=False, now=NOW))
    assert memory.activate(w.conn, M1, number, NOW).outcome == "activated"
    assert left(w, [old, number, word]) == [number, word]
    assert points_to(w) == dict.fromkeys(("link", "asking", "topic", "word", "marker"), {number})
    forget(w, number)
    assert points_to(w) == {} and left(w, [word]) == []


def test_f22_nothing_private_of_the_other_is_told_or_deleted(w: World) -> None:
    """The check-up of the other parent and their open question stay, and the answer is the same with and without."""
    lena = child(w)
    secret = [
        add(w.conn, exam(lena, title="Lena heimlich"), private=True, health=True, by=M2),
        add(w.conn, Word("Lena"), private=True, by=M2),
    ]
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=lena)
    told = confirm.answer(w.conn, M1, "ja", NOW)
    assert left(w, secret) == secret
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=child(w))
    w.conn.execute("DELETE FROM entry WHERE id IN (?, ?)", secret)
    assert confirm.answer(w.conn, M1, "ja", NOW) == told


def test_f22_an_open_question_goes_if_the_person_can_see_it(w: World) -> None:
    lena = child(w)
    own = add(w.conn, Word("Lena"), private=True)
    shared = add(w.conn, Word("Lena"), by=M2)
    forget(w, lena)
    assert left(w, [shared, own]) == []


def test_f22_the_name_in_an_open_change_is_the_same_name(w: World) -> None:
    lena = child(w)
    memory.propose_change(w.conn, M1, lena, person("Lena Lotte", born_on=BORN), health=False, now=NOW)
    both, new = active(w.conn, Word("Lena")), active(w.conn, Word("Lotte"))
    forget(w, lena)
    assert left(w, [both, new]) == []


def test_f22_a_check_up_of_a_proposed_change_goes_with_the_child(w: World) -> None:
    lena = child(w)
    change = memory.propose_change(w.conn, M1, lena, person(born_on=BORN), health=False, now=NOW)
    number = add(w.conn, exam(change), health=True)
    forget(w, lena)
    assert left(w, [lena, change, number]) == []


def test_f22_a_proposed_change_takes_the_answers_about_its_name_and_nothing_of_the_child(w: World) -> None:
    lena = child(w)
    exams = every_status(w, exam(lena))
    word = active(w.conn, Word("Lena"))
    change = memory.propose_change(w.conn, M1, lena, person(born_on=BORN), health=False, now=NOW)
    forget(w, change)
    assert left(w, [lena, *exams, word, change]) == [lena, *exams]


def test_f22_the_check_ups_stay_when_the_person_is_no_child(w: World) -> None:
    oma = child(w, "Olga", role="relative")
    exams = every_status(w, exam(oma))
    forget(w, oma)
    assert left(w, [oma, *exams]) == exams


# F23


def leaves(w: World, text: str, viewer: int = M1) -> str:
    """What Claude gets of a text of this parent, with the lists of the store. Empty if nothing leaves."""
    names, plain_words = family.for_filter(w.conn, viewer)
    out = privacy.outgoing(
        "wochenausblick",
        [privacy.Piece(text=text, private=False, health=False, creator=viewer)],
        names=names,
        plain_words=plain_words,
        asked_by=None,
        today=date(2027, 1, 17),
        birthday=None,
    )
    return out.texts[0] if isinstance(out, privacy.Filtered) and out.texts else ""


def in_the_clear(w: World, words_: list[str]) -> set[str]:
    """Those of the words that Claude gets to read in a text of any of the two parents."""
    return {word for word in words_ for who in (M1, M2) if word in leaves(w, f"Kuchen für {word} backen", who)}


@pytest.mark.parametrize("who", [M1, M2])
def test_f23_a_forgotten_name_is_hidden_again(w: World, who: int) -> None:
    pet = active(w.conn, Fact("animal", "Struppi", ("Struppel",)))
    word = active(w.conn, Word("Struppi"), private=True, by=who)
    nick = active(w.conn, Word("Struppel"), by=M2)
    forget(w, pet)
    assert left(w, [word, nick]) == []
    assert in_the_clear(w, ["Struppi", "Struppel"]) == set()


@pytest.mark.parametrize(
    ("kind", "name", "word", "goes"),
    [
        ("person", "Mika Koch", "Koch", True),
        ("person", "Mika Koch", "KOCH", True),
        ("person", "Mika Koch", "Mika Koch", True),
        ("person", "Mika Koch", "Mik", False),
        ("person", "Mika Koch", "a K", False),
        ("person", "Mika Koch", "Mikado", False),
        ("person", "Anna-Lena", "Lena", True),
        ("person", "Anna-Lena", "Anna-Lena", True),
        ("animal", "Größchen", "GRÖSSCHEN", True),
        ("place", "Im Winkel", "Winkel", True),
        ("institution", "Kita Sonnenschein", "Sonnenschein", True),
        ("practice", "Praxis Dr. Weiß", "Weiss", True),
        ("person", "Jörg", "Joerg", True),
        ("person", "Joerg", "JÖRG", True),
        ("person", "Jörg", "Jorg", True),  # not for the filter, but for `leakcheck.fold`
        ("person", "Mika Koch", "Mika²", True),  # the filter reads "Mika2"
        ("person", "Mia Strauß", "Strauss", True),
        ("person", "Mia Strauss", "Strauß", True),
        ("animal", "Struppi", "Struppis", True),
        ("animal", "Struppi", "Struppi's", True),
        ("animal", "Struppi", "Struppichen", True),
        ("animal", "Struppi", "Struppigeburtstag", True),
        ("animal", "Struppi", "Strupp", False),
        ("person", "Anna-Lena", "Annalena", True),
        ("person", "Anna-Lena", "Lenas", True),
        ("person", "Jonas", "Jona", False),
        ("person", "Jona", "Jonas", True),  # the filter reads it as "belongs to Jona"
        ("person", "Rosen", "Rose", False),
        ("person", "Rose", "Rosen", True),
        ("person", "Rose", "Rosine", False),
        ("person", "Mia Schule", "Schule", True),
        ("person", "Mia Schule", "Schules", True),  # for a person it is a surname
        ("institution", "Kita Sonnenschein", "Kitas", False),  # the filter lets it through without any answer
        ("institution", "Kita Sonnenschein", "Kita", True),  # by `leakcheck.fold` too
        ("circumstance", "Emil isst kein Fleisch", "Fleisch", False),
    ],
)
def test_f23_a_no_goes_only_with_a_whole_part_of_the_name(
    w: World, kind: Any, name: str, word: str, goes: bool
) -> None:
    """Of the other parent too. All others stay, because a "no" protects."""
    fact = active(w.conn, Fact(kind, name, role="other" if kind == "person" else None))
    set_status(w.conn, answer := add(w.conn, Word(word), private=True, by=M2), "rejected")
    forget(w, fact)
    assert left(w, [answer]) == ([] if goes else [answer])


@pytest.mark.parametrize("status", ["proposed", "active"])
@pytest.mark.parametrize(
    ("name", "other", "nicknames", "word"),
    [
        ("Mika Muster", "Anna Muster", (), "Muster"),
        ("Mika Muster", "Anna", ("Muster",), "Muster"),
        ("Mika Muster", "Muster-Winkel", (), "Muster"),
        ("Jörg", "Joerg Muster", (), "Joerg"),
        ("Jona", "Jonas", (), "Jonas"),
        ("Anna-Lena", "Lena", (), "Lenas"),
        ("Mika Koch", "Lena Koch", (), "Koch Mika"),
        ("Marie", "Rosemarie", (), "Rose Marie"),
        ("Jona", "Jonas", (), "Jonasgeburtstag"),
    ],
)
def test_f23_a_no_goes_also_if_another_name_has_it(
    w: World, name: str, other: str, nicknames: tuple[str, ...], word: str, status: str
) -> None:
    first = active(w.conn, person(name, nicknames=()))
    set_status(w.conn, second := add(w.conn, person(other, nicknames=nicknames)), status)
    set_status(w.conn, answer := add(w.conn, Word(word)), "rejected")
    forget(w, first)
    assert left(w, [answer, second]) == [second]


def test_f23_a_no_to_the_second_name_goes_too(w: World) -> None:
    pet = active(w.conn, Fact("animal", "Struppi", ("Quimbel",)))
    set_status(w.conn, no := add(w.conn, Word("Quimbels"), private=True, by=M2), "rejected")
    forget(w, pet)
    assert left(w, [no]) == []


def test_f23_a_sentence_is_no_name(w: World) -> None:
    fact, word = active(w.conn, Fact("circumstance", "Mika und Muster")), active(w.conn, Word("Muster"))
    forget(w, fact)
    assert left(w, [word]) == [word]


def test_f23_a_damaged_word_list_does_not_stop_the_yes(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the list nobody knows whether the rest behind the name is a word: then the "no" is linked with it."""
    lena = child(w)
    going = [active(w.conn, Word("Katzenfutter")), active(w.conn, Word("Lenaxyzquark"), private=True, by=M2)]
    set_status(w.conn, linked := add(w.conn, Word("Lenageburtstag")), "rejected")
    going.append(linked)
    set_status(w.conn, kept := add(w.conn, Word("Wolke")), "rejected")
    monkeypatch.setitem(words._SHA256, "words-1.txt", "0")
    words._load.cache_clear()
    try:
        with pytest.raises(words.WordListError):
            words.load()
        forget(w, lena)
    finally:
        words._load.cache_clear()
    assert left(w, [lena, *going, kept]) == [kept]


# what goes along, for the question of V9


def along(w: World, number: int, who: int = M1) -> list[int]:
    return [e.id for e in memory.goes_along(w.conn, who, number)]


@pytest.mark.parametrize("who", [M1, M2])
def test_along_names_exactly_what_the_person_loses(w: World, who: int) -> None:
    lena = child(w)
    exams = every_status(w, exam(lena))
    change = memory.propose_change(w.conn, M1, lena, person("Lena Lotte", born_on=BORN), health=False, now=NOW)
    entries = [*exams, change]
    entries += [active(w.conn, Word(word)) for word in ("Lena", "Lotte", "Lenas", "Halskette")]
    entries += [active(w.conn, Word("Lenachen"), private=True), active(w.conn, Word("Lenalein"), private=True, by=M2)]
    entries += [active(w.conn, plan("Fest", about=lena)), active(w.conn, rhythm())]
    for target in (exams[0], lena):
        seen = [n for n in entries if memory.entry(w.conn, who, n) is not None]
        before = dump(w.conn)
        told = along(w, target, who)
        assert dump(w.conn) == before
        forget(w, target, who)
        assert sorted(told) == [n for n in seen if n != target and not left(w, [n])] != []


def test_along_shows_nothing_of_what_the_other_parent_has_in_private(w: World) -> None:
    lena = child(w, "Jörg")
    exams = every_status(w, exam(lena))
    active(w.conn, Word("Jörg"), private=True)
    active(w.conn, Word("Jorgs"), private=True)
    asked = [lena, exams[0]]
    before = [memory.goes_along(w.conn, M1, n) for n in asked]
    secret = [
        add(w.conn, exam(lena), private=True, health=True, by=M2),
        add(w.conn, Word("Joerg"), private=True, by=M2),
        active(w.conn, Word("Jörg"), private=True, by=M2),
        active(w.conn, Word("Quark", source_entry=lena), private=True, by=M2),
    ]
    set_status(w.conn, no := add(w.conn, Word("Jörgs"), private=True, by=M2), "rejected")
    assert [memory.goes_along(w.conn, M1, n) for n in asked] == before
    # and not that there is an entry at all
    assert [memory.goes_along(w.conn, M1, n) for n in (*secret, no, 9999)] == [()] * 6


def test_along_does_not_show_a_hidden_answer_by_an_own_one(w: World) -> None:
    """The own "yes" goes because of the other parent's private "no": naming it would tell of the "no"."""
    trip = active(w.conn, plan())
    yes = active(w.conn, Word("Quimbel"), private=True)
    own = active(w.conn, Word("Fackel", source_entry=trip))
    assert along(w, trip) == [own]
    set_status(w.conn, add(w.conn, Word("Quimbel", source_entry=trip), private=True, by=M2), "rejected")
    assert along(w, trip) == [own]
    forget(w, trip)
    assert left(w, [yes, own]) == []


def test_along_is_empty_for_what_goes_alone(w: World) -> None:
    lena = child(w)
    alone = [active(w.conn, rhythm()), active(w.conn, Word("Katze")), active(w.conn, plan("Fest", about=lena))]
    alone.append(add(w.conn, exam(lena), private=True, health=True))
    add(w.conn, exam(lena), health=True)
    assert [along(w, n) for n in alone] == [[]] * 4


def test_f23_the_words_of_other_things_stay(w: World) -> None:
    word = active(w.conn, Word("Katzenfutter"), private=True)
    for content in (stock(), rhythm("Katzenfutter"), plan("Katzenfutter")):
        forget(w, active(w.conn, content))
    assert left(w, [word]) == [word]


@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize("source", ["plan", "rhythm", "stock", "circumstance", "word", "reminder", "no to a fact"])
def test_f23_a_no_that_goes_takes_every_yes_to_the_word_along(w: World, source: str, who: int) -> None:
    """The "no" of one parent holds back the private "yes" of the other. Neither may be left alone."""
    other = M2 if who == M1 else M1
    contents = {
        "plan": plan(),
        "rhythm": rhythm(),
        "stock": stock(),
        "circumstance": Fact("circumstance", "Kein Fisch"),
    }
    yes = active(w.conn, Word("Quimbels"), private=True, by=other)
    number = None
    if source == "reminder":
        put_row(w.conn, 1, None, text="Quimbel anrufen", member=who)
        called = Word("Quimbels", source_reminder=1)
    elif source == "word":
        called = Word("Quimbels")
    else:
        number = add(w.conn, contents.get(source, person("Emil")), by=who)
        called = Word("Quimbels", source_entry=number)
    no = add(w.conn, called, private=True, by=who)
    set_status(w.conn, no, "rejected")
    assert in_the_clear(w, ["Quimbels"]) == set()
    if source == "reminder":
        assert confirm.ask(w.conn, who, "forget", NOW, reminder_id=1)
        assert confirm.answer(w.conn, who, "ja", NOW).outcome == "forgotten"
    elif source == "no to a fact":
        assert confirm.answer(w.conn, who, f"nein {number}", NOW).outcome == "rejected"
    else:
        forget(w, no if number is None else number, who)
    assert left(w, [no, yes]) == []
    assert in_the_clear(w, ["Quimbels"]) == set()


@pytest.mark.parametrize("word", ["Wolke", "Sonne", "Marienkirche", "Quimbel"])
@pytest.mark.parametrize("source", ["plan", "reminder", "word", "no to a fact"])
def test_f23_a_no_of_the_other_parent_stays_when_a_yes_goes(w: World, word: str, source: str) -> None:
    """It only protects. Without it an everyday word that is somebody's name would leave in the clear."""
    set_status(w.conn, no := add(w.conn, Word(word), private=True, by=M2), "rejected")
    if source == "reminder":
        put_row(w.conn, 1, None, text="Post holen")
        yes = active(w.conn, Word(word, source_reminder=1), private=True)
        assert confirm.ask(w.conn, M1, "forget", NOW, reminder_id=1)
        text = "ja"
    elif source == "word":
        yes = active(w.conn, Word(word))
        assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=yes)
        text = "ja"
    else:
        number = add(w.conn, plan() if source == "plan" else person("Emil", nicknames=()))
        yes = active(w.conn, Word(word, source_entry=number))
        text = f"nein {number}"
        if source == "plan":
            assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=number)
            text = "ja"
    assert in_the_clear(w, [word]) == set()
    assert confirm.answer(w.conn, M1, text, NOW).outcome in ("forgotten", "rejected")
    assert left(w, [yes, no]) == [no]
    assert in_the_clear(w, [word]) == set()


def test_f23_a_yes_that_goes_takes_nothing_along(w: World) -> None:
    """It holds nothing back, so the private answers of the other parent stay."""
    others = [active(w.conn, Word(word), private=True, by=M2) for word in ("Halskette", "Quimbel", "Quimbels")]
    for word in ("Halskette", "Quimbel"):
        forget(w, active(w.conn, Word(word), private=True))
    assert left(w, others) == others


def test_f23_an_open_question_about_a_word_with_the_name_in_it_stays(w: World) -> None:
    lena = active(w.conn, person("Quimbel", nicknames=()))
    asked = [add(w.conn, Word("Quimbelball"), private=True, by=who) for who in (M1, M2)]
    forget(w, lena)
    assert left(w, asked) == asked


@pytest.mark.parametrize(
    "damage", ["UPDATE fact SET role = 'pilot'", "UPDATE fact SET born_on = 'Rose'", "UPDATE fact SET kind = 'robot'"]
)
@pytest.mark.parametrize("kind", ["fact", "word"])
def test_f23_a_damaged_row_does_not_stop_the_forgetting(w: World, kind: str, damage: str) -> None:
    lena, yes = child(w), active(w.conn, Word("Halskette"))
    other = child(w, "Emil")
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute(f"{damage} WHERE entry_id = ?", (other,))
    forget(w, lena if kind == "fact" else yes)
    assert left(w, [lena, yes]) == ([] if kind == "fact" else [lena])


NO_TEXT = {  # bytes that are no UTF-8
    "name": "UPDATE fact SET name = CAST(x'51756dff' AS TEXT) WHERE entry_id = ?",
    "nicknames": "UPDATE fact SET nicknames = CAST(x'51756dff' AS TEXT) WHERE entry_id = ?",
    "kind": "UPDATE fact SET kind = CAST(x'51756dff' AS TEXT) WHERE entry_id = ?",
    "word": "UPDATE word SET word = CAST(x'51756dff' AS TEXT) WHERE entry_id = ?",
}


@pytest.mark.parametrize("by", [M1, M2])
@pytest.mark.parametrize("way", ["forget", "nein", "no", "yes", "plan", "reminder"])
@pytest.mark.parametrize("damaged", ["name", "nicknames", "kind", "yes", "no", "open"])
def test_f23_an_unreadable_row_does_not_stop_the_forgetting(w: World, damaged: str, way: str, by: int) -> None:
    """An unreadable "yes" goes with the others. An unreadable "no" or question stays: nobody can say it is linked."""
    other = child(w, "Emil")
    status = {"yes": "active", "no": "rejected"}.get(damaged, "proposed")
    set_status(w.conn, broken := add(w.conn, Word("Zwirbel"), private=True, by=by), status)
    yes = [active(w.conn, Word("Halskette")), active(w.conn, Word("Katzenfutter"), private=True, by=M2)]
    put_row(w.conn, 1, None, text="Post", member=M1)
    if way == "forget":
        target = active(w.conn, person("Knurzel", nicknames=()))
    elif way == "nein":
        target = add(w.conn, person("Knurzel", nicknames=()))
    elif way == "plan":
        target = active(w.conn, plan())
    elif way == "reminder":
        target = add(w.conn, Word("Fackel", source_reminder=1), private=True)
    else:
        target = add(w.conn, Word("Fackel"))
        set_status(w.conn, target, "rejected" if way == "no" else "active")
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute(NO_TEXT.get(damaged, NO_TEXT["word"]), (other if damaged in NO_TEXT else broken,))
    along_too = [] if way in ("nein", "reminder") else along(w, target)
    if way == "nein":
        assert memory.reject(w.conn, M1, target, NOW).outcome == "rejected"
    elif way == "reminder":
        assert memory.forget(w.conn, M1, reminder_id=1)
    else:
        forget(w, target)
    all_go = way in ("forget", "nein", "no")
    gone = yes + [broken] * (damaged == "yes") if all_go else []
    assert left(w, [target, *yes, broken]) == [n for n in (*yes, broken) if n not in gone]
    # an unreadable answer cannot be shown, and one of the other parent must not be
    assert along_too == ([yes[0]] if all_go and way != "nein" else [])


@pytest.mark.parametrize("column", ["name", "nicknames", "kind"])
def test_f23_an_unreadable_open_change_does_not_stop_the_forgetting(w: World, column: str) -> None:
    fact = active(w.conn, person("Knurzel", nicknames=()))
    change = memory.propose_change(w.conn, M1, fact, person("Rosine", nicknames=()), health=False, now=NOW)
    answers = [active(w.conn, Word(word)) for word in ("Knurzels", "Halskette")]
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute(NO_TEXT[column], (change,))
    forget(w, fact)
    assert left(w, [fact, change, *answers]) == []


@pytest.mark.parametrize("way", ["child", "check-up"])
def test_f22_an_unreadable_check_up_does_not_stop_the_forgetting(w: World, way: str) -> None:
    """It goes with the child. With another check-up it stays: nobody can say that it is the same one."""
    lena = child(w)
    exams = every_status(w, exam(lena))
    broken = active(w.conn, exam(lena), health=True)
    damage = "UPDATE plan SET occasion = CAST(x'5537ff' AS TEXT) WHERE entry_id = ?"
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute(damage, (broken,))
    assert set(along(w, lena if way == "child" else exams[0])) == {*exams} - ({exams[0]} if way != "child" else set())
    forget(w, lena if way == "child" else exams[0])
    assert left(w, [lena, *exams, broken]) == ([] if way == "child" else [lena, broken])


def test_f23_a_word_is_no_source(w: World) -> None:
    """An answer that hangs on another answer stays, without its source: a "no" must not go for that."""
    first = active(w.conn, Word("Quimbel"))
    set_status(w.conn, no := add(w.conn, Word("Wolke", source_entry=first), private=True, by=M2), "rejected")
    forget(w, first)
    assert left(w, [first, no]) == [no]
    kept = memory.entry(w.conn, M2, no)
    assert kept is not None and kept.content == Word("Wolke")


# when a name goes or changes, every "yes" goes

NAMES: tuple[tuple[Any, str], ...] = (
    ("person", "Knurzel"),
    ("animal", "Knurzel"),
    ("place", "Haus Knurzel"),
    ("institution", "Kita Knurzel"),
    ("practice", "Praxis Knurzel"),
)
FAR = ("Zorbel", "Katzenfutter", "Koch", "Fackel")  # nothing links them with the names


def fact(kind: Any, name: str, *second: str, **changes: Any) -> Fact:
    return Fact(kind, name, second, role="other" if kind == "person" else None, **changes)


def answers(w: World) -> tuple[list[int], list[int]]:
    """Every "yes": shared and private, of both parents. And a "no" and a question of each that stay."""
    yes = [active(w.conn, Word(FAR[n]), private=n > 1, by=(M1, M2)[n % 2]) for n in range(4)]
    stay = [add(w.conn, Word(word), private=True, by=who) for word in ("Wolke", "Sonne") for who in (M1, M2)]
    for number in stay[:2]:
        set_status(w.conn, number, "rejected")
    return yes, stay


@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize(
    "way", ["forget", "nein", "other name", "second name", "no second name", "open", "open change"]
)
@pytest.mark.parametrize(("kind", "name"), NAMES)
def test_f23_every_yes_goes_when_a_name_goes_or_changes(w: World, kind: Any, name: str, way: str, who: int) -> None:
    second = ("Emil",) if way == "no second name" else ()
    number = (add if way in ("nein", "open") else active)(w.conn, fact(kind, name, *second))
    if way == "open change":
        open_change = memory.propose_change(w.conn, who, number, fact(kind, "Rosine"), health=False, now=NOW)
    yes, stay = answers(w)
    if way == "forget":
        assert along(w, number, who) == [n for n in yes if memory.entry(w.conn, who, n) is not None]
        forget(w, number, who)
    elif way == "nein":
        assert memory.reject(w.conn, who, number, NOW).outcome == "rejected"
    elif way == "open change":
        assert memory.reject(w.conn, who, open_change, NOW).outcome == "rejected"
    else:
        to = {"second name": (name, "Emil"), "no second name": (name,)}.get(way, ("Rosine",))
        change = memory.propose_change(w.conn, who, number, fact(kind, *to), health=False, now=NOW)
        if way != "open":  # an open proposal is replaced at once, an active entry with the yes
            assert left(w, yes) == yes  # nothing goes before the change is confirmed
            assert memory.activate(w.conn, who, change, NOW).outcome == "activated"
    assert left(w, [*yes, *stay]) == stay


def test_f23_every_yes_goes_when_the_kind_of_a_name_changes(w: World) -> None:
    """No way through the memory changes it today, so the two entries are put there by hand."""
    old, new = active(w.conn, fact("person", "Knurzel")), active(w.conn, Fact("animal", "Knurzel"))
    yes, stay = answers(w)
    memory._supersede(w.conn, old, new)
    assert left(w, [old, new, *yes, *stay]) == [new, *stay]


@pytest.mark.parametrize("way", ["ja", "nein", "forget", "open"])
@pytest.mark.parametrize(
    "changes",
    [{"shoe_size": 27, "measured_on": date(2027, 1, 15)}, {"role": "relative"}],
)
def test_f23_a_change_that_keeps_the_name_takes_nothing(w: World, changes: dict[str, Any], way: str) -> None:
    old = person("Knurzel", nicknames=("Emil", "Rosine"), role="other")
    number = (add if way == "open" else active)(w.conn, old)
    yes, stay = answers(w)
    yes.append(active(w.conn, Word("Knurzels"), private=True))
    change = memory.propose_change(w.conn, M1, number, replace(old, **changes), health=False, now=NOW)
    if way == "ja":
        assert memory.activate(w.conn, M1, change, NOW).outcome == "activated"
    elif way == "nein":
        assert memory.reject(w.conn, M1, change, NOW).outcome == "rejected"
    elif way == "forget":
        assert along(w, change) == []
        forget(w, change)
    assert left(w, [number, change, *yes, *stay]) == [
        *([number] if way in ("nein", "forget") else [change]),
        *yes,
        *stay,
    ]


@pytest.mark.parametrize("way", ["ja", "nein", "forget", "open"])
@pytest.mark.parametrize(("was", "then"), [(None, BORN), (BORN, date(2022, 9, 16)), (BORN, None)])
def test_f23_every_yes_goes_when_a_birth_date_changes(w: World, was: date | None, then: date | None, way: str) -> None:
    """The filter hides the birth date too, and what stands inside it: added, changed and taken out."""
    old = fact("person", "Knurzel", born_on=was)
    number = (add if way == "open" else active)(w.conn, old)
    yes, stay = answers(w)
    change = memory.propose_change(w.conn, M1, number, replace(old, born_on=then), health=False, now=NOW)
    if way == "ja":
        assert memory.activate(w.conn, M1, change, NOW).outcome == "activated"
    elif way == "nein":
        assert memory.reject(w.conn, M1, change, NOW).outcome == "rejected"
    elif way == "forget":
        assert along(w, change) == [n for n in yes if memory.entry(w.conn, M1, n) is not None]
        forget(w, change)
    assert left(w, [number, change, *yes, *stay]) == [number if way in ("nein", "forget") else change, *stay]


# Every field of a name the filter gets, with a change of that field alone. True: the filter hides by it.
FIELDS: dict[str, tuple[dict[str, Any], bool]] = {
    "art": ({"kind": "animal", "role": None}, True),
    "name": ({"name": "Rosine"}, True),
    "spitznamen": ({"nicknames": ("Emil",)}, True),
    "geburtsdatum": ({"born_on": BORN}, True),
    "rolle": ({"role": "child"}, False),  # shown by the next test
}


def test_f23_every_field_the_filter_gets_is_decided() -> None:
    """Red as soon as `privacy.Name` gets a field nobody has decided on."""
    assert set(FIELDS) == {field.name for field in fields(privacy.Name)}


@pytest.mark.parametrize("field", FIELDS)
def test_f23_a_yes_goes_with_every_field_the_filter_hides_by(w: World, field: str) -> None:
    changes, hides = FIELDS[field]
    old = fact("person", "Knurzel")
    first, second = active(w.conn, old), active(w.conn, replace(old, **changes))
    (one, other), _plain_words = family.for_filter(w.conn, M1)  # nothing else is handed over
    differs = {f.name for f in fields(privacy.Name) if getattr(one, f.name) != getattr(other, f.name)}
    assert differs == ({"art", "rolle"} if field == "art" else {field})  # only a person has a role
    yes, stay = answers(w)
    memory._supersede(w.conn, first, second)
    assert left(w, [*yes, *stay]) == (stay if hides else [*yes, *stay])


@pytest.mark.parametrize("around", ["", "Mika Quimbel", "Knurzel Haus", "Lina Knurzel"])
def test_f23_a_role_hides_nothing(around: str) -> None:
    """Why the role is not compared: with every role the same stretches are hidden, only the placeholder differs."""
    texts = [
        "Knurzel am Dienstag, Zorbel mitbringen",
        "Jonte Knurzel Zorbel und Knurzels Zorbel, Emil Koch",
        "Frau Knurzel, Tante Emil und Oma Knurzel Sommer",
        "Familie Knurzel, die Knurzels, Knurzelgeburtstag, KNURZEL",
        "Hauptstraße, gleich links Knurzel Zorbel 7",
        "Knurzel, Haus 7, bei Zorbel",
        "Im April mit Zorbel 2022 gefeiert, am 3.4. bei Knurzel, 2022",
        "Hauptstraße, 3.4. bei Zorbel 7",
        "Mika Quimbel und Quimbel Knurzel, Lina Zorbel",
    ]
    others = [privacy.Name("ort" if "Haus" in around else "person", around, (), "kind", None)] if around else []
    seen = set()
    for role in family._ROLES.values():
        names = [privacy.Name("person", "Jonte Knurzel", ("Emil",), role, date(2022, 4, 3)), *others]
        for listed in (names, names[::-1]):  # a changed entry gets a new number, so another place in the list
            out = privacy.outgoing(
                "wochenausblick",
                [privacy.Piece(text=text, private=False, health=False, creator=M1) for text in texts],
                names=listed,
                plain_words=("Zorbel",),
                asked_by=None,
                today=date(2027, 1, 17),
                birthday=None,
            )
            assert isinstance(out, privacy.Filtered) and len(out.texts) == len(texts)
            seen.add(tuple(re.sub(rf"{privacy._ANY_KIND}_[0-9]+", "#", text) for text in out.texts))
    assert len(seen) == 1
    assert "Zorbel" in str(seen) and "#" in str(seen)


@pytest.mark.parametrize("way", ["open", "ja"])
@pytest.mark.parametrize(
    ("joined", "apart", "word", "text", "want"),
    [
        ("Terhorst", "Ter Horst", "Ter", "Ter, Horst kommt", "PERSON_1 kommt"),
        ("Terhorst", "Ter Horst", "Ter", "Kuchen für Ter/Horst backen", "Kuchen für PERSON_1 backen"),
        ("Tequimbel", "Te Quimbel", "Te", "Kuchen für te quimbel backen", "Kuchen für PERSON_1 backen"),
    ],
)
def test_f23_a_new_shoe_size_opens_nothing_although_the_entry_moves(
    w: World, joined: str, apart: str, word: str, text: str, want: str, way: str
) -> None:
    """The changed entry goes to the end of the list, the "yes" stays, and the same is hidden."""
    old = fact("person", joined, shoe_size=25, measured_on=date(2026, 12, 1))
    number = active(w.conn, old)
    active(w.conn, fact("person", apart))
    yes = active(w.conn, Word(word), private=True)
    assert leaves(w, text) == want
    change = memory.propose_change(w.conn, M1, number, replace(old, shoe_size=26), health=False, now=NOW)
    if way == "ja":
        assert memory.activate(w.conn, M1, change, NOW).outcome == "activated"
    assert left(w, [yes]) == [yes]
    assert leaves(w, text) == want


APRIL = person("Mika Quimbel", nicknames=(), born_on=date(2022, 4, 3))


@pytest.mark.parametrize(
    ("before", "after", "text"),
    [
        (Fact("practice", "Praxis Knurzel"), None, "Knurzel am Dienstag, Zorbel mitbringen"),
        (Fact("place", "Quimbelhof"), None, "Quimbelhof, bei Zorbel, Haus 7"),
        (Fact("place", "Sonne"), None, "Sonne, bei Zorbel, Haus 7"),
        (person("Wolke", nicknames=()), None, "Hauptstraße, gleich links Wolke Zorbel 7"),
        (person("Mika Koch", nicknames=()), person("Koch", nicknames=()), "Treffen Zorbel Koch Weg 3"),
        (person("Rosemarie", nicknames=()), None, "Kuchen für Zorbel Rose Marie backen"),
        (APRIL, replace(APRIL, born_on=date(2022, 8, 14)), "Im April mit Zorbel 2022 gefeiert"),
        (APRIL, replace(APRIL, born_on=None), "April Zorbel, 2022"),
    ],
)
def test_f23_what_a_name_hid_around_it_stays_hidden(w: World, before: Fact, after: Fact | None, text: str) -> None:
    """The ways the reviews found. The rule needs no list of them."""
    number = active(w.conn, before)
    for word in ("Zorbel", "Rose", "Marie"):
        active(w.conn, Word(word))
    assert in_the_clear(w, ["Zorbel"]) == {"Zorbel"}
    was = leaves(w, text)
    assert "Rose" not in was and ("Zorbel" not in was or "Rose" in text)
    if after is None:
        forget(w, number)
    else:
        change = memory.propose_change(w.conn, M1, number, after, health=False, now=NOW)
        assert memory.activate(w.conn, M1, change, NOW).outcome == "activated"
    now = leaves(w, text)
    assert now and not [word for word in ("Zorbel", "Rose", "Marie") if word in now]


@pytest.mark.parametrize("seed", range(60))
def test_f23_a_yes_goes_exactly_when_a_name_goes_or_changes(w: World, seed: int) -> None:
    """Random steps of both parents. What `family` could give to the filter before and after a step decides."""
    throws = itertools.count()

    def pick(*options: Any) -> Any:
        return options[int.from_bytes(sha256(f"{seed} {next(throws)}".encode()).digest()[:8]) % len(options)]

    def some_fact(kind: Any) -> Fact:
        return fact(kind, pick("Knurzel", "Quimbel"), *pick((), ("Emil",)), born_on=pick(None, BORN))

    kinds = [kind for kind, _ in NAMES]
    done = {"all go": 0, "all stay": 0}
    for turn in range(120):
        who = pick(M1, M2)
        numbers = [n for (n,) in w.conn.execute("SELECT id FROM entry ORDER BY id")]
        every = {n: e for n in numbers for m in (M1, M2) if (e := memory.entry(w.conn, m, n))}
        mine = [e for n in numbers if (e := memory.entry(w.conn, who, n))]
        do = pick("fact", "other", "yes", "yes", "yes", "no", "question", "forget", "nein", "ja", "change")
        if do == "fact":
            (add if pick(True, False) else active)(w.conn, some_fact(pick(*kinds)), by=who)
        elif do == "other":
            content = pick(plan(), rhythm(), stock(), Fact("circumstance", "Kein Fisch"))
            active(w.conn, content, by=who)
            put_row(w.conn, turn + 1, None, text=f"Post {turn}", member=who)
        elif do in ("yes", "no", "question"):
            word = Word(pick("Knurzels", "Wolke", *FAR), source_entry=pick(None, None, *(e.id for e in mine)))
            reminders = [r.id for r in memory.own_reminders(w.conn, who)]
            if word.source_entry is None and reminders and pick(True, False):
                word = replace(word, source_reminder=pick(*reminders))
            sourced = word.source_entry is not None or word.source_reminder is not None
            private = sourced or pick(True, False)
            number = memory.propose(w.conn, word, created_by=who, private=private, health=False, now=NOW)
            if number is not None and do != "question":
                set_status(w.conn, number, "active" if do == "yes" else "rejected")
        else:
            facts = [e for e in mine if isinstance(e.content, Fact) and e.content.kind != "circumstance"]
            open_ = [e for e in facts if e.status == "proposed"]
            reminder = pick(None, None, *(r.id for r in memory.own_reminders(w.conn, who))) if do == "forget" else None
            targets = {"forget": mine, "change": facts}.get(do, open_)
            if reminder is None and not targets:
                continue
            target = pick(*targets) if reminder is None else None
            new = None
            if target is None:
                assert memory.forget(w.conn, who, reminder_id=reminder)
            elif do == "forget":
                assert memory.forget(w.conn, who, entry_id=target.id)
            elif do == "nein":
                assert memory.reject(w.conn, who, target.id, NOW).outcome == "rejected"
            elif do == "ja":
                new = target if memory.activate(w.conn, who, target.id, NOW).outcome == "activated" else None
            else:
                assert isinstance(target.content, Fact)
                number = memory.propose_change(
                    w.conn, who, target.id, some_fact(target.content.kind), health=False, now=NOW
                )
                new = memory.entry(w.conn, who, number)
            stayed = set(left(w, [*every]))
            gone = {n: e for n, e in every.items() if n not in stayed}

            def same(one: Any, other: Any) -> bool:
                pair = [(c.kind, c.name, c.nicknames, c.born_on) for c in (one.content, other.content)]
                return pair[0] == pair[1]

            lost = [
                e
                for e in gone.values()
                if (isinstance(e.content, Word) and e.status == "rejected")
                or (
                    isinstance(e.content, Fact)
                    and e.content.kind != "circumstance"
                    and not (new is not None and same(new, e))
                    and not (e.replaces in stayed and same(every[e.replaces], e))
                )
            ]
            yes = [e for e in every.values() if isinstance(e.content, Word) and e.status == "active"]
            if lost:
                assert not [e for e in yes if e.id in stayed]
                done["all go"] += len(yes) > 0
            else:
                # a replaced entry hands its words on, and a word is no source
                moved = {
                    None if target is None or do in ("forget", "nein") else target.replaces if do == "ja" else target.id
                }
                sources = {n for n, e in gone.items() if not isinstance(e.content, Word)} - moved
                own_reason = [
                    e.id
                    for e in yes
                    if (target is not None and e.id == target.id)
                    or getattr(e.content, "source_entry", None) in sources
                    or (reminder is not None and getattr(e.content, "source_reminder", None) == reminder)
                ]
                assert [e.id for e in yes if e.id not in stayed] == own_reason
                done["all stay"] += len(yes) > len(own_reason)
    assert all(done.values()), done


def test_f23_an_open_question_takes_no_answer_along_and_stays_itself(w: World) -> None:
    """Nobody has said anything with it, so it holds nothing back."""
    first = active(w.conn, plan())
    yes = active(w.conn, Word("Quimbel"), private=True, by=M2)
    asked = add(w.conn, Word("Quimbel", source_entry=first), private=True)
    forget(w, first)
    assert left(w, [yes, asked]) == [yes]
    asked = add(w.conn, Word("Quimbel"), private=True)
    forget(w, yes, M2)
    assert left(w, [yes, asked]) == [asked]


# F38


def test_f38_the_marker_is_made_in_one_place(w: World) -> None:
    lena = child(w)
    for number, name in enumerate(("U1", "U2", "U3", "U4", "U5", "U6", "U7", "U8", "U9", "U10", "U7a", "J1"), 1):
        entry = memory.entry(w.conn, SHARED, add(w.conn, exam(lena, name), health=True))
        assert entry is not None
        before = memory.checkup_marks(w.conn)
        forget(w, entry.id)
        (key,) = memory.checkup_marks(w.conn) - before
        assert key == f"checkup-{lena}-{number}" == memory.checkup_key(lena, name) == checkups.forget_key(entry)
    assert {e.name for e in checkups.EXAMS} == set(memory.CHECKUP_NUMBERS)
    assert memory.checkup_key(lena, "Zahnarzt") is None


@pytest.mark.parametrize("name", [e.name for e in checkups.EXAMS if e.name not in checkups.NOT_PROPOSED])
def test_f38_the_marker_of_forget_holds_back_exactly_this_check_up(w: World, name: str) -> None:
    born = date(2026, 1, 15) if name != "U10" else date(2018, 1, 15)
    lena = child(w, born_on=born)
    window = checkups.window(next(e for e in checkups.EXAMS if e.name == name), born)
    assert window is not None
    day = window.latest
    w.conn.execute("BEGIN")
    without = due(w, day)
    w.conn.execute("ROLLBACK")
    assert (lena, name) in without
    forget(w, add(w.conn, exam(lena, name), health=True))
    assert due(w, day) == [made for made in without if made != (lena, name)]


def test_f38_memory_never_imports_the_check_ups() -> None:
    tree = ast.parse(Path(memory.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names |= {getattr(node, "module", None) or "", *(alias.name for alias in node.names)}
    assert "moss" in names and not [name for name in names if "checkups" in name]
