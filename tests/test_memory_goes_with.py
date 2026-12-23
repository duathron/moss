"""Part W3-0: what goes with a forgotten check-up, child or name, and what stays (rows F21 to F23 and F38)."""

import ast
import contextlib
import itertools
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import active, add, dump, person, plan, rhythm, set_status, step, stock
from test_memory_forget import count, rows
from test_memory_steps import Failing

from moss import checkups, confirm, family, leakcheck, memory, privacy, store, words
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
    ]
    set_status(w.conn, name_word := add(w.conn, Word("quirlinde"), private=True, by=M2), "rejected")
    gone.append(name_word)
    kept = [
        emil,
        *every_status(w, exam(emil)),
        add(w.conn, exam(lena), private=True, health=True, by=M2),
        add(w.conn, exam(lena), private=True, health=True),
        add(w.conn, plan("Fest", about=lena)),
        active(w.conn, Word("Halskette")),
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
    word = active(w.conn, Word("Halskette", source_entry=old))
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


def ordinary(w: World) -> list[str]:
    """Every word confirmed as ordinary, whoever did it: more than the list of one parent, so the harder case.

    Without those that a parent has called a name, as in `memory.plain_words`.
    """

    def words(status: Any) -> list[str]:
        found = {e.id: e.content for who in (M1, M2) for e in memory.entries(w.conn, who, "word", status)}
        return [content.word for content in found.values() if isinstance(content, Word)]

    called = {leakcheck.fold(word) for word in words("rejected")}
    return [word for word in words("active") if leakcheck.fold(word) not in called]


def hidden(w: World, text: str) -> bool:
    """Does the filter hide the name in `text` from Claude, with the words confirmed so far?"""
    piece = privacy.Piece(text=text, private=False, health=False, creator=M1)
    out = privacy.outgoing(
        "wochenausblick",
        (piece,),
        names=(),
        plain_words=ordinary(w),
        asked_by=None,
        today=date(2027, 1, 17),
        birthday=None,
    )
    assert isinstance(out, privacy.Filtered)
    return text not in out.texts


@pytest.mark.parametrize("who", [M1, M2])
def test_f23_a_forgotten_name_is_hidden_again(w: World, who: int) -> None:
    pet = active(w.conn, Fact("animal", "Struppi", ("Struppel",)))
    word = active(w.conn, Word("Struppi"), private=True, by=who)
    nick = active(w.conn, Word("Struppel"), by=M2)
    assert not hidden(w, "Struppi bürsten")
    forget(w, pet)
    assert left(w, [word, nick]) == []
    assert hidden(w, "Struppi bürsten") and hidden(w, "Struppel bürsten")


@pytest.mark.parametrize("status", ["active", "rejected"])
@pytest.mark.parametrize(
    ("kind", "name", "word", "goes"),
    [
        ("person", "Mika Koch", "Koch", True),
        ("person", "Mika Koch", "KOCH", True),
        ("person", "Mika Koch", "Mika Koch", True),
        ("person", "Mika Koch", "Mik", "yes"),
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
        ("animal", "Struppi", "Strupp", "yes"),
        ("person", "Anna-Lena", "Annalena", True),
        ("person", "Anna-Lena", "Lenas", True),
        ("person", "Jonas", "Jona", "yes"),
        ("person", "Jona", "Jonas", True),  # the filter reads it as "belongs to Jona"
        ("person", "Rosen", "Rose", "yes"),
        ("person", "Rose", "Rosen", True),
        ("person", "Rose", "Rosine", False),
        ("person", "Mia Schule", "Schule", True),
        ("person", "Mia Schule", "Schules", True),  # for a person it is a surname
        ("institution", "Kita Sonnenschein", "Kitas", False),  # the filter lets it through without any answer
        ("institution", "Kita Sonnenschein", "Kita", True),  # by `leakcheck.fold` too
        ("circumstance", "Emil isst kein Fleisch", "Fleisch", False),
    ],
)
def test_f23_only_a_whole_part_of_the_name_goes(
    w: World, kind: Any, name: str, word: str, goes: bool | str, status: str
) -> None:
    """Goes "yes": such a piece of the letters goes only as a "yes". A "no" protects and needs the whole part."""
    fact = active(w.conn, Fact(kind, name, role="other" if kind == "person" else None))
    answer = add(w.conn, Word(word), private=True, by=M2)
    set_status(w.conn, answer, status)
    forget(w, fact)
    assert left(w, [answer]) == ([] if goes is True or (goes == "yes" and status == "active") else [answer])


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
def test_f23_a_word_goes_also_if_another_name_has_it(
    w: World, name: str, other: str, nicknames: tuple[str, ...], word: str, status: str
) -> None:
    first = active(w.conn, person(name, nicknames=()))
    set_status(w.conn, second := add(w.conn, person(other, nicknames=nicknames)), status)
    answer = active(w.conn, Word(word))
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


ARTS = {"person": "person", "animal": "tier", "place": "ort", "institution": "einrichtung", "practice": "praxis"}


def sent(w: World, word: str) -> str:
    """What Claude gets of a text with this word: the lists of the store go to the filter."""
    out = privacy.outgoing(
        "wochenausblick",
        [privacy.Piece(text=f"Kuchen für {word} backen", private=False, health=False, creator=M1)],
        names=[privacy.Name(ARTS[n.kind], n.name, n.nicknames, "", n.born_on) for n in memory.names(w.conn)],
        plain_words=ordinary(w),
        asked_by=None,
        today=date(2027, 1, 17),
        birthday=None,
    )
    assert isinstance(out, privacy.Filtered)
    return out.texts[0]


MIDDLE = "Kuchen für {} backen"
PLACES = (MIDDLE, "{} kommt am Freitag", "Frage: {} backen", "Kuchen für das Sofa-{} backen", "Kuchen für {}s Sofa")


def in_the_clear(w: World, probes: Any, viewer: int | None = None, places: tuple[str, ...] = (MIDDLE,)) -> set[Any]:
    """Those of the words that Claude gets to read in a text of this parent, or of any of the two. With more than one
    place in a sentence, the pairs of place and word."""
    found = set()
    asked = [(place, p) for place in places for p in probes]
    for who in (M1, M2) if viewer is None else (viewer,):
        names, plain_words = family.for_filter(w.conn, who)
        out = privacy.outgoing(
            "wochenausblick",
            [privacy.Piece(text=place.format(p), private=False, health=False, creator=who) for place, p in asked],
            names=names,
            plain_words=plain_words,
            asked_by=None,
            today=date(2027, 1, 17),
            birthday=None,
        )
        assert isinstance(out, privacy.Filtered) and len(out.texts) == len(asked)
        found |= {pair for pair, text in zip(asked, out.texts, strict=True) if pair[1] in text}
    return found if len(places) > 1 else {p for _, p in found}


@pytest.mark.parametrize(
    ("kind", "name", "other"),
    [
        ("place", "Friedrichshafen", "Friedrich"),
        ("place", "Ludwigshafen", "Ludwig"),
        ("animal", "Rosengarten", "Rose"),
        ("animal", "Emilkatze", "Emil"),
        ("institution", "Kita Annablume", "Anna"),
    ],
)
def test_f23_another_name_in_the_word_does_not_keep_it(w: World, kind: Any, name: str, other: str) -> None:
    fact, word = active(w.conn, Fact(kind, name)), name.split()[-1]
    active(w.conn, person(other, nicknames=()))
    active(w.conn, Word(word))
    assert word not in sent(w, word)
    forget(w, fact)
    assert word not in sent(w, word)


@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize(
    ("name", "ordinary_word", "called"),
    [("Jörg", "Jorg", "Jörg"), ("Käthe", "Kathe", "Käthe"), ("Jörg", "Jorgs", "Jörgs")],
)
def test_f23_no_answer_opens_a_spelling_when_the_other_one_goes(
    w: World, name: str, ordinary_word: str, called: str, who: int
) -> None:
    """One parent has called the name a name, which held back the other parent's "ordinary" for a similar spelling."""
    lena = child(w, name)
    yes = active(w.conn, Word(ordinary_word), private=True)
    set_status(w.conn, no := add(w.conn, Word(called), private=True, by=M2), "rejected")
    assert ordinary_word not in sent(w, ordinary_word)
    forget(w, lena, who)
    assert ordinary_word not in sent(w, ordinary_word)
    assert left(w, [yes, no]) == []


def test_f23_a_no_that_goes_because_it_came_from_the_child_opens_nothing(w: World) -> None:
    lena = child(w)
    yes = active(w.conn, Word("Quimbel"), private=True, by=M2)
    set_status(w.conn, no := add(w.conn, Word("Quimbel", source_entry=lena)), "rejected")
    assert "Quimbel" not in sent(w, "Quimbel")
    forget(w, lena)
    assert "Quimbel" not in sent(w, "Quimbel")
    assert left(w, [no, yes]) == []


@pytest.mark.parametrize("later", ["no", "new surname"])
def test_f23_the_name_stays_hidden_when_its_second_entry_goes_too(w: World, later: str) -> None:
    first = active(w.conn, person("Mika Struppmann", nicknames=()))
    second = add(w.conn, person("Lena Struppmann", nicknames=()))
    active(w.conn, Word("Struppmann"))
    if later == "new surname":
        set_status(w.conn, second, "active")
    forget(w, first)
    if later == "no":
        assert confirm.answer(w.conn, M1, f"nein {second}", NOW).outcome == "rejected"
    else:
        new = memory.propose_change(w.conn, M1, second, person("Lena Muster"), health=False, now=NOW)
        assert confirm.answer(w.conn, M1, f"ja {new}", NOW).outcome == "activated"
    assert "Struppmann" not in sent(w, "Struppmann")


def test_f23_a_damaged_word_list_does_not_stop_the_yes(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the list nobody knows which "yes" the name has held back: then moss asks again about all of them."""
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


def test_along_names_an_own_answer_of_the_same_form(w: World) -> None:
    trip = active(w.conn, plan())
    no = add(w.conn, Word("Quimbel", source_entry=trip))
    yes = active(w.conn, Word("Quark"))
    w.conn.execute("UPDATE word SET word = 'Quimbel', folded = 'quimbel' WHERE entry_id = ?", (yes,))
    set_status(w.conn, no, "rejected")
    assert along(w, trip) == [no, yes]


def test_along_is_empty_for_what_goes_alone(w: World) -> None:
    lena = child(w)
    alone = [active(w.conn, rhythm()), active(w.conn, Word("Katze")), active(w.conn, plan("Fest", about=lena))]
    alone.append(add(w.conn, exam(lena), private=True, health=True))
    add(w.conn, exam(lena), health=True)
    assert [along(w, n) for n in alone] == [[]] * 4


def every(w: World, who: int) -> list[int]:
    return [n for (n,) in w.conn.execute("SELECT id FROM entry").fetchall() if memory.entry(w.conn, who, n) is not None]


SPELLINGS = ("Jörg", "Joerg", "JÖRG", "Jörgs", "Joergs", "Jörg-Quimbel", "Quimbel", "Quimbels", "Gößmann", "Gössmann")


def test_f23_a_forgotten_child_leaves_in_no_spelling(w: World) -> None:
    """The whole way: the lists of the store go to the filter, before and after the yes."""

    def leaves(text: str) -> list[str]:
        """The spellings that go out in the clear."""
        names = [privacy.Name("person", n.name, n.nicknames, "kind", n.born_on) for n in memory.names(w.conn)]
        out = []
        for spelling in SPELLINGS:
            got = privacy.outgoing(
                "wochenausblick",
                [privacy.Piece(text=text.format(spelling), private=False, health=False, creator=M1)],
                names=names,
                plain_words=ordinary(w),
                asked_by=None,
                today=date(2027, 1, 17),
                birthday=None,
            )
            assert isinstance(got, privacy.Filtered)
            out += [spelling] if any(part in got.texts[0] for part in spelling.split("-")) else []
        return out

    lena = child(w, "Jörg-Quimbel Gößmann")
    for spelling in SPELLINGS:
        for who in (M1, M2):
            flags: dict[str, Any] = {"created_by": who, "private": True, "health": False, "now": NOW}
            number = memory.propose(w.conn, Word(spelling), **flags)
            if number is not None:  # stored already, only in capitals
                set_status(w.conn, number, "active")
    assert len(ordinary(w)) == 2 * (len(SPELLINGS) - 2)  # "JÖRG" and "Gössmann" are stored with "Jörg" and "Gößmann"
    for text in ("Kuchen für {}", "Kuchen für {} backen"):
        assert leaves(text) == []
    forget(w, lena)
    for text in ("Kuchen für {}", "Kuchen für {} backen"):
        assert leaves(text) == []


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
    assert "Quimbels" not in sent(w, "Quimbels")
    if source == "reminder":
        assert confirm.ask(w.conn, who, "forget", NOW, reminder_id=1)
        assert confirm.answer(w.conn, who, "ja", NOW).outcome == "forgotten"
    elif source == "no to a fact":
        assert confirm.answer(w.conn, who, f"nein {number}", NOW).outcome == "rejected"
    else:
        forget(w, no if number is None else number, who)
    assert left(w, [no, yes]) == []
    assert "Quimbels" not in sent(w, "Quimbels")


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


@pytest.mark.parametrize(
    ("no", "yes"),
    [
        ("Quimbel", "Quimbels"),
        ("Quimbels", "Quimbel"),
        ("Quimbels", "Quimbelgeburtstag"),
        ("Quimbel", "Lieblingsquimbel"),
        ("Jörge", "Joerge"),
        ("Joerge", "Lieblingsjörge"),
        ("Quimbel's", "Lieblingsquimbel"),
        ("Quimbe", "Quimbchen"),
        ("Kus", "Kuquark"),
    ],
)
def test_f23_a_no_that_goes_takes_every_yes_that_it_held_back(w: World, no: str, yes: str) -> None:
    trip = active(w.conn, plan())
    answer = active(w.conn, Word(yes), private=True, by=M2)
    set_status(w.conn, called := add(w.conn, Word(no, source_entry=trip)), "rejected")
    assert in_the_clear(w, [yes]) == set()
    forget(w, trip)
    assert left(w, [answer, called]) == []
    assert in_the_clear(w, [yes]) == set()


def test_f23_a_very_short_name_is_taken_as_it_is(w: World) -> None:
    """Without its s it would be found in every word with an "a"."""
    trip, answer = active(w.conn, plan()), active(w.conn, Word("Quark"), private=True, by=M2)
    set_status(w.conn, add(w.conn, Word("As", source_entry=trip)), "rejected")
    forget(w, trip)
    assert left(w, [answer]) == [answer]


def test_f23_a_yes_that_goes_takes_nothing_along(w: World) -> None:
    """It holds nothing back, so the private answers of the other parent stay."""
    others = [active(w.conn, Word(word), private=True, by=M2) for word in ("Halskette", "Quimbel", "Quimbels")]
    for word in ("Halskette", "Quimbel"):
        forget(w, active(w.conn, Word(word), private=True))
    assert left(w, others) == others


HELD = [
    ("Quimbel", "Lieblingsquimbel"),
    ("Quimbel", "Quimbelball"),
    ("Quimbel", "Quimbelxyzzy"),
    ("Knurzel", "Schlossknurzel"),
    ("Rose", "Lieblingsröschenfest"),
    ("Rose", "Superröschen"),
    ("Bert", "Lieblingsbärtchen"),
    ("Mia", "Dynamiakram"),
]


@pytest.mark.parametrize("way", ["forget", "no", "change", "change after the yes"])
@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize(("name", "yes"), HELD)
def test_f23_a_yes_that_the_name_held_back_goes_with_it(w: World, name: str, yes: str, who: int, way: str) -> None:
    fact = person(name, nicknames=())
    number = (add if way in ("no", "change") else active)(w.conn, fact)
    answer = active(w.conn, Word(yes), private=True, by=who)
    kept = active(w.conn, Word("Zwirbeltopf"), private=True, by=who)
    assert in_the_clear(w, [yes, "Zwirbeltopf"]) == {"Zwirbeltopf"}
    if way == "forget":
        forget(w, number)
    elif way == "no":
        assert memory.reject(w.conn, M1, number, NOW).outcome == "rejected"
    else:
        new = person("Emil", nicknames=())
        changed = memory.propose_change(w.conn, M1, number, new, health=False, now=NOW)
        assert left(w, [answer]) == ([] if way == "change" else [answer])
        assert memory.activate(w.conn, M1, changed, NOW).outcome == "activated"
    assert left(w, [answer, kept]) == [kept]
    assert in_the_clear(w, [yes, "Zwirbeltopf"]) == {"Zwirbeltopf"}


def test_f23_an_open_question_about_a_word_with_the_name_in_it_stays(w: World) -> None:
    lena = active(w.conn, person("Quimbel", nicknames=()))
    asked = [add(w.conn, Word("Quimbelball"), private=True, by=who) for who in (M1, M2)]
    forget(w, lena)
    assert left(w, asked) == asked


@pytest.mark.parametrize("way", ["name", "no"])
def test_f23_a_short_name_takes_only_what_would_open(w: World, way: str) -> None:
    """Claude reads "Halskette" with any answer and with none, "Balquark" only with a yes that "Al" holds back."""
    trip = active(w.conn, plan())
    if way == "name":
        going = active(w.conn, person("Al", nicknames=()))
    else:
        set_status(w.conn, going := add(w.conn, Word("Al", source_entry=trip)), "rejected")
    chain, quark = (active(w.conn, Word(word), private=True, by=M2) for word in ("Halskette", "Balquark"))
    assert in_the_clear(w, ["Halskette", "Balquark"]) == {"Halskette"}
    forget(w, going if way == "name" else trip)
    assert left(w, [going, chain, quark]) == [chain]
    assert in_the_clear(w, ["Halskette", "Balquark"]) == {"Halskette"}


@pytest.mark.parametrize("way", ["name", "no"])
def test_f23_a_yes_stays_while_another_name_holds_it(w: World, way: str) -> None:
    """And goes with that one."""
    trip = active(w.conn, plan())
    first = active(w.conn, person("Mia", nicknames=()))
    set_status(w.conn, second := add(w.conn, Word("Quark", source_entry=trip)), "rejected")
    answer = active(w.conn, Word("Dynamiaquark"), private=True, by=M2)
    order = (first, trip) if way == "name" else (trip, first)
    forget(w, order[0])
    assert left(w, [answer]) == [answer] and in_the_clear(w, ["Dynamiaquark"]) == set()
    forget(w, order[1])
    assert left(w, [answer, second]) == [] and in_the_clear(w, ["Dynamiaquark"]) == set()


def goes_away(w: World, name: str, way: str) -> int | None:
    """Store the name in one of the ways a name is known; what to forget, or None if `lose` has another way."""
    if way == "no":
        trip = active(w.conn, plan())
        set_status(w.conn, add(w.conn, Word(name, source_entry=trip)), "rejected")
        return trip
    fact = person("Emil", nicknames=(name,)) if way == "second name" else person(name, nicknames=())
    return (active if way in ("name", "second name") else add)(w.conn, fact)


def lose(w: World, number: int, way: str) -> None:
    if way == "nein":
        assert memory.reject(w.conn, M1, number, NOW).outcome == "rejected"
    elif way == "change":
        changed = memory.propose_change(w.conn, M1, number, person("Emil", nicknames=()), health=False, now=NOW)
        assert memory.activate(w.conn, M1, changed, NOW).outcome == "activated"
    else:
        forget(w, number)


WAYS = ("name", "second name", "no", "nein", "change")


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize(
    ("name", "yes"),
    [("Lan", "Lang"), ("Tar", "Stark"), ("Tim", "Optimal"), ("Ann", "Bekannt"), ("Al", "Royalen"), ("Lan", "lang")],
)
def test_f23_a_word_known_only_in_some_places_goes_too(w: World, name: str, yes: str, who: int, way: str) -> None:
    """The filter passes "Lang" at the start of a sentence without any answer, in the middle only with one."""
    probes = [yes, yes.lower(), yes.capitalize(), yes.upper()]
    without = in_the_clear(w, probes, places=PLACES)
    number = goes_away(w, name, way)
    assert number is not None
    answer = active(w.conn, Word(yes), private=True, by=who)
    before = in_the_clear(w, probes, places=PLACES)
    lose(w, number, way)
    assert in_the_clear(w, probes, places=PLACES) - before <= without
    assert left(w, [answer]) == []


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize(
    ("name", "answered", "typed"),
    [
        ("Rosemarie", ("Rose", "Marie"), "Rose Marie"),
        ("Rosemarie", ("Rose", "Marie"), "Rose-Marie"),
        ("Rosemarie", ("Rose", "Maries"), "Rose Maries"),
        ("Rosemarie", ("Rose", "Mariechen"), "Rose Mariechen"),
        ("Gartenbert", ("Bert",), "Garten Bert"),
        ("Bergmann", ("Chen",), "Bergmann Chen"),
        ("Annalena", ("Achen",), "Annalen Achen"),
        ("Gartena", ("Achen",), "Garten Achen"),
        ("Björn", ("Bjö", "Rnchens"), "Bjö Rnchens"),
        ("Weißbach", ("Weißb", "ächlein"), "Weißb-ächlein"),
        ("Rosemarie", ("Rosemari", "Eens"), "Rosemari Eens"),
        ("Sonnenquimbel", ("Quimbel",), "Sonnen Quimbel"),
        ("Annalenamia", ("Anna", "Lena", "Mia"), "Anna Lena Mia"),
        ("Quimbelgartenstraße", ("Gartenstr", "Quimbel"), "Quimbel Gartenstr"),
        ("Quimbelstraße", ("Asse",), "Quimbelstr aße"),
        ("Quimbelgartenstr", ("Gartenstraße", "Quimbel"), "Quimbel Gartenstraße"),
    ],
)
def test_f23_the_pieces_of_a_name_go_with_it(
    w: World, name: str, answered: tuple[str, ...], typed: str, who: int, way: str
) -> None:
    number = goes_away(w, name, way)
    assert number is not None
    answers = [active(w.conn, Word(word), private=True, by=who) for word in answered]
    kept = active(w.conn, Word("Zwirbeltopf"), private=True, by=who)
    assert in_the_clear(w, [typed]) == set()
    lose(w, number, way)
    assert left(w, [*answers, kept]) == [kept]
    assert in_the_clear(w, [typed]) == set()


@pytest.mark.parametrize("who", [M1, M2])
@pytest.mark.parametrize("typed", ["Wolke Stark", "Wolke-Stark", "Wolke von Stark", "Wolke STARK"])
@pytest.mark.parametrize("listed", ["Wolke", "Wolke Quimbel", "second name", "no"])
def test_f23_a_surname_goes_with_the_name_it_stood_behind(w: World, listed: str, typed: str, who: int) -> None:
    number = goes_away(w, "Wolke", listed) if listed in WAYS else active(w.conn, person(listed, nicknames=()))
    assert number is not None
    answers = [active(w.conn, Word(word), private=True, by=who) for word in ("Stark", "Zwirbeltopf")]
    assert in_the_clear(w, [typed, "Stark"], viewer=who) == {"Stark"}
    forget(w, number)
    assert left(w, answers) == answers[1:]
    assert in_the_clear(w, [typed]) == set()


def test_f23_a_surname_answered_as_a_small_word_goes_too(w: World) -> None:
    """The word "bald" is no surname as it was typed, but the answer holds for "Bald" as well."""
    wolke = active(w.conn, person("Wolke", nicknames=()))
    answer = active(w.conn, Word("bald"), private=True, by=M2)
    assert in_the_clear(w, ["Wolke Bald"]) == set()
    forget(w, wolke)
    assert left(w, [answer]) == [] and in_the_clear(w, ["Wolke Bald"]) == set()


def test_f23_a_name_that_becomes_a_place_no_longer_hides_a_surname(w: World) -> None:
    """The same letters stay listed, but only behind a person the filter looks for a surname."""
    lena = active(w.conn, person("Lena", nicknames=()))
    add(w.conn, Fact("institution", "Kita Lena"))
    answer = active(w.conn, Word("Stark"), private=True, by=M2)
    assert in_the_clear(w, ["Lena Stark"]) == set()
    forget(w, lena)
    assert left(w, [answer]) == [] and in_the_clear(w, ["Stark"]) == set()


def test_f23_a_piece_of_a_name_that_stays_goes_too(w: World) -> None:
    """Which words are read together depends on all names: without "Rosemarie", "Marie Luise" is one."""
    rose = active(w.conn, person("Rosemarie", nicknames=()))
    for name in ("Marieluise", "Luiseanna"):
        active(w.conn, person(name, nicknames=()))
    answer = active(w.conn, Word("Anna"), private=True, by=M2)
    assert in_the_clear(w, ["Rose Marie Luise Anna"]) == set()
    out = [family.for_filter(w.conn, M2)]
    forget(w, rose)
    out.append(family.for_filter(w.conn, M2))
    assert [plain_words for _, plain_words in out] == [("Anna",), ()] and left(w, [answer]) == []


ONE_WORD = ("Rosemarie", "Annalena", "Bergmann", "Björnhard", "Weißbach", "Gartenröse", "Emil", "Al", "Käthe", "Paul")


def test_the_spellings_are_all_that_the_filter_takes_for_a_name() -> None:
    """Looked for with the filter itself: the name without up to two of its last letters, one letter changed or added,
    and every ending. Each hit must be a part of one that `privacy._spellings` names."""
    ends = ["", *("".join(e) for n in (1, 2, 3, 4) for e in itertools.product("aens", repeat=n))]
    ends += [a + b + c for a in ("", *"aeiouy") for b in ("chen", "lein") for c in ("", *"aens", "es", "en", "ens")]
    for name in ONE_WORD:
        index = privacy._Index([privacy.Name("person", name, (), "", None)])
        (form,) = index.forms
        known = "\n".join(privacy._spellings(form))
        stems = {form[: len(form) - n] for n in range(3) if n < len(form)}
        stems |= {s[:i] + c + s[i + k :] for s in stems for i in range(len(s) + 1) for c in "aeiou" for k in (0, 1)}
        found = {stem + end for stem in stems for end in ends if index.find_word(stem + end) is not None}
        assert len(found) > 10 and not [word for word in found if word not in known]
        missing = set(privacy._spellings(form)) - {w for w in privacy._spellings(form) if index.find_word(w)}
        assert not missing


def typed_apart(name: str) -> Iterator[tuple[str, ...]]:
    """Every way to type a name in two or three pieces of two letters or more: as listed, with an ending, small."""
    last = max(name.rfind(v) for v in "aou")
    changed = name[:last] + {"a": "ä", "o": "ö", "u": "ü"}[name[last]] + name[last + 1 :] if last >= 0 else name
    stems = {name, name.rstrip("aeiou"), changed, changed.rstrip("aeiou"), name.replace("ß", "ss").replace("ö", "oe")}
    words = {name + e for e in ("", "s", "es", "n", "en", "ens")}
    words |= {stem + e for stem in stems for e in ("chen", "lein", "chens")}
    for word in sorted(words):
        for cuts in (c for n in (1, 2) for c in itertools.combinations(range(2, len(word) - 1), n)):
            edges = (0, *cuts, len(word))
            if all(b - a > 1 for a, b in itertools.pairwise(edges)):
                yield tuple(word[a:b] for a, b in itertools.pairwise(edges))


def hidden_pieces(texts: list[str], names: Any, plain_words: Any) -> list[bool]:
    pieces = [privacy.Piece(text=f"Kuchen für {t} backen", private=False, health=False, creator=M1) for t in texts]
    run: Any = {"asked_by": None, "today": date(2027, 1, 17), "birthday": None}
    out = privacy.outgoing("wochenausblick", pieces, names=names, plain_words=plain_words, **run)
    assert isinstance(out, privacy.Filtered) and len(out.texts) == len(texts)
    return [t not in text for t, text in zip(texts, out.texts, strict=True)]


@pytest.mark.parametrize("name", ONE_WORD)
def test_f23_no_way_to_type_a_name_apart_opens(name: str) -> None:
    """A fixed sample of all ways, each piece answered as ordinary. The filter says what is hidden, before and after."""
    ways = sorted(set(typed_apart(name)), key=lambda way: sha256("|".join(way).encode()).digest())[:60]
    listed = [privacy.Name("person", name, (), "kind", None)]
    hidden = 0
    for n, way in enumerate(ways):
        way = tuple(piece.capitalize() for piece in way) if n % 3 else way
        text = ("-" if n % 2 else " ").join(way)
        judged = privacy.judge(listed, (), way)
        counted = [word for word, counts in zip(way, judged.counts, strict=True) if counts]
        if hidden_pieces([text], listed, counted) == [False]:
            continue
        hidden += 1
        going = privacy.opened((listed, ()), ((), ()), way)
        kept = [word for word, goes in zip(way, going, strict=True) if not goes]
        assert hidden_pieces([text], (), kept) == hidden_pieces([text], (), ()), text
    assert hidden > 10


def test_f23_a_change_that_keeps_the_name_takes_no_piece_along(w: World) -> None:
    number = active(w.conn, person("Rosemarie", nicknames=()))
    answers = [active(w.conn, Word(word), private=True, by=M2) for word in ("Rose", "Marie")]
    for new in (person("Rosemarie", nicknames=(), shoe_size=27, measured_on=date(2027, 1, 15)), person("Rosemarie")):
        number = memory.propose_change(w.conn, M1, number, new, health=False, now=NOW)
        assert memory.activate(w.conn, M1, number, NOW).outcome == "activated"
    assert left(w, answers) == answers


@pytest.mark.parametrize(
    "shape",
    [
        lambda n: "chenlein".rjust(32, "q") + n,
        lambda n: "q" * 57 + n,
        lambda n: "q" * 24 + n,
        lambda n: n + "garten",
        lambda n: n * 33,
    ],
)
def test_the_work_for_many_hostile_words_is_bounded(monkeypatch: pytest.MonkeyPatch, shape: Any) -> None:
    """Counted in letters for the filter, not with a clock. Beyond the limit nobody knows, so every "yes" goes."""
    words_ = [shape("".join(t)) for t in itertools.islice(itertools.product("abcdefghijklmno", repeat=3), 2000)]
    counts: list[int] = []
    real = privacy.outgoing

    def counting(run: str, pieces: Any, **rest: Any) -> Any:
        counts.append(sum(len(piece.text) for piece in pieces))
        return real(run, pieces, **rest)

    monkeypatch.setattr(privacy, "outgoing", counting)
    lists = [privacy.Name("person", "Quimbel", (), "kind", None)], ()
    with contextlib.suppress(ValueError):
        privacy.opened(lists, ((), ()), words_)
    assert sum(counts) <= 45_000


def test_f23_more_than_the_filter_may_look_at_takes_every_yes(w: World) -> None:
    fact = active(w.conn, person("Quimbel", nicknames=()))
    letters = itertools.islice(itertools.product("abcdefghij", repeat=3), 500)
    answers = [active(w.conn, Word("X" + "".join(t) + "q" * 96), private=True, by=M2) for t in letters]
    set_status(w.conn, no := add(w.conn, Word("Wolke"), private=True, by=M2), "rejected")
    forget(w, fact)
    assert left(w, [*answers, no]) == [no]


def test_f23_a_piece_stays_while_another_name_holds_it(w: World) -> None:
    """It is not in force, so nothing opens. It goes with that other name."""
    first = add(w.conn, person("Quimbelbert", nicknames=()))
    second = add(w.conn, person("Bert", nicknames=()))
    answer = active(w.conn, Word("Bert"), private=True, by=M2)
    lose(w, first, "nein")
    assert left(w, [answer]) == [answer] and in_the_clear(w, ["Quimbel Bert"]) == set()
    lose(w, second, "nein")
    assert left(w, [answer]) == []


def test_along_names_the_own_pieces_and_no_hidden_one(w: World) -> None:
    fact = active(w.conn, person("Rosemarie", nicknames=()))
    own = [active(w.conn, Word(word), private=True) for word in ("Rose", "Marie")]
    assert along(w, fact) == own
    active(w.conn, Word("Marie"), private=True, by=M2)
    set_status(w.conn, add(w.conn, Word("Rosen"), private=True, by=M2), "rejected")
    assert along(w, fact) == own
    forget(w, fact)
    assert left(w, own) == []


def test_the_work_for_a_hostile_word_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Counted in pieces for the filter: each word once, and no more than its letters for each of two small endings."""
    counts: list[int] = []
    real = privacy.outgoing

    def counting(run: str, pieces: Any, **rest: Any) -> Any:
        counts.append(len(pieces))
        return real(run, pieces, **rest)

    monkeypatch.setattr(privacy, "outgoing", counting)
    hostile = ["chen" * 25, "chen" * 3, "x" * 33 + "chenlein", "x" * 92 + "chen", "x" * 100, "x" * 32 + "chenlein"]
    assert privacy.judge((), (), hostile).counts == (False, False, False, False, True, True)
    assert sum(counts) <= len(hostile) + 2 * 40
    counts.clear()
    assert privacy.judge((), (), ["Zwirbelkätzchenkörbchen"]).counts == (True,)
    assert sum(counts) <= 1 + 2 * 23


def test_along_what_was_announced_goes_even_if_a_hidden_no_still_holds_it(w: World) -> None:
    """If it stayed, the person would learn of the private "no" of the other parent."""
    trip = active(w.conn, plan())
    set_status(w.conn, own := add(w.conn, Word("Quimbel", source_entry=trip)), "rejected")
    yes = active(w.conn, Word("Quimbelball"))
    set_status(w.conn, hidden_no := add(w.conn, Word("Quimbels"), private=True, by=M2), "rejected")
    assert along(w, trip) == [own, yes]
    forget(w, trip)
    assert left(w, [own, yes, hidden_no]) == [hidden_no]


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
    """Every "yes" goes with a name or a "no", as with any other damage. An unreadable "no" stays: it only protects.
    An open question decides nothing, so an unreadable one changes nothing."""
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
    all_go = way in ("forget", "nein", "no") and damaged != "open"
    gone = yes + [broken] * (damaged == "yes") if all_go else []
    if damaged == "yes" and by == M1 and way != "nein":
        gone = gone[:1] + gone[2:]  # the own ones go first, as announced; without the unreadable one the rest is clear
    assert left(w, [target, *yes, broken]) == [n for n in (*yes, broken) if n not in gone]
    # an unreadable answer cannot be shown, and one of the other parent must not be
    hidden = damaged in ("yes", "no") and by == M2
    assert along_too == ([yes[0]] if all_go and way != "nein" and not hidden else [])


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


def linked(word: Word, names: list[str]) -> bool:
    """A whole part of the name, or the filter finds the name in it."""
    parts = [f" {' '.join(re.findall(r'\\w+', leakcheck.fold(text)))} " for text in (word.word, *names)]
    return any(parts[0] in name for name in parts[1:]) or any(
        privacy.mentions([word.word], [privacy.Name("person", name, (), "", None) for name in names])
    )


FAMILY = ("Mika Quimbel", "Jörg Fackel", "Rosine", "Lena Wolke", "Al", "Rose", "Emil")
FAMILY += ("Lan", "Tar", "Tim Fackel", "Rosemarie", "Gartenbert", "Sonnenquimbel", "Rosengarten")
WORDS = ("Quimbel", "Quimbels", "Mika", "Jörg", "Joerg", "Jorg", "Fackel", "Rosine", "Rosines", "Wolke", "Wolken")
WORDS += ("Sonne", "Marienkirche", "Knurzel", "Knurzels", "Knurzelgeburtstag", "Lieblingsknurzel", "Lena")
WORDS += ("Lang", "lang", "Stark", "Optimal", "Marie", "Rose", "Bert", "Sonnenquimbel")
PROBES = (
    *WORDS,
    "Sonnen",
    "Rosen",
    "Garten",
    "Maries",
    "Lieblingsquimbel",
    "Superröschen",
    "Halskette",
    "Rose Marie",
    "Garten Bert",
    "Garten-Bert",
    "Sonnen Quimbel",
    "Rosen Garten",
    "LANG",
    "Rose Maries",
    "Wolke Stark",
    "Emil Lang",
    "Rose von Stark",
)
WORDS += ("Lieblingsquimbel", "Quimbelball", "Superröschen", "Lieblingsröschenfest", "Halskette", "Balquark", "Al")


@pytest.mark.parametrize("seed", range(40))
def test_f23_nothing_opens_whatever_the_parents_answer_and_forget(w: World, seed: int) -> None:
    """Asked as moss asks before it sends, for both parents: nothing hidden is in the clear after a deletion, but for
    words that the filter knows without any answer. And no answer goes without a reason.
    """
    throws = itertools.count()

    def pick(*options: Any) -> Any:
        return options[int.from_bytes(sha256(f"{seed} {next(throws)}".encode()).digest()[:8]) % len(options)]

    places = PLACES[:2]
    known = in_the_clear(w, PROBES, places=places)
    middle = {p for place, p in known if place == MIDDLE}
    assert {"Wolke", "Sonne", "Marienkirche"} <= middle and not {"Quimbel", "Knurzel", "Jorg", "Lang"} & middle
    reminders = 0
    lost_a_no = opened = 0
    for turn in range(300):
        if turn >= 80 and opened and lost_a_no:  # long enough, and both cases occurred
            break
        who = pick(M1, M2)
        mine = [n for (n,) in w.conn.execute("SELECT id FROM entry ORDER BY id") if memory.entry(w.conn, who, n)]

        def of_kind(kind: str, seen: Any = mine, viewer: int = who) -> list[int]:
            found = (memory.entry(w.conn, viewer, n) for n in seen)
            return [e.id for e in found if e is not None and e.kind == kind]

        do = pick("fact", "plan", "reminder", "word", "word", "word", "word", "forget", "no", "change")
        if do == "fact":
            add(w.conn, person(pick(*FAMILY), nicknames=()), by=who)
        elif do == "plan":
            active(w.conn, plan(), by=who, private=pick(True, False, False))
        elif do == "reminder":
            reminders += 1
            put_row(w.conn, reminders, None, text=f"Post {reminders}", member=who)
        elif do == "word":
            source = pick(None, *of_kind("plan"), *of_kind("fact"))
            own = [r.id for r in memory.own_reminders(w.conn, who)]
            word = Word(pick(*WORDS), source_entry=source)
            if source is None and own and pick(True, False):
                word = Word(word.word, source_reminder=pick(*own))
            private = source is not None or word.source_reminder is not None or pick(True, False)
            number = memory.propose(w.conn, word, created_by=who, private=private, health=False, now=NOW)
            if number is not None:
                set_status(w.conn, number, pick("active", "active", "rejected", "proposed"))
        else:
            open_facts = of_kind("fact")  # none is ever confirmed here
            own = [r.id for r in memory.own_reminders(w.conn, who)]
            target: dict[str, int] = {}
            if do in ("no", "change") and open_facts:
                target = {"entry_id": pick(*open_facts)}
            elif do == "forget" and own and pick(True, False, False):
                target = {"reminder_id": pick(*own)}
            elif do == "forget" and mine:
                target = {"entry_id": pick(*mine)}
            if not target:
                continue
            before = {n: memory.entry(w.conn, m, n) for m in (M1, M2) for n in every(w, m)}
            clear = [in_the_clear(w, PROBES, m, places) for m in (M1, M2)]
            counted = {m: family.for_filter(w.conn, m)[1] for m in (M1, M2)}
            if do == "no":
                assert memory.reject(w.conn, who, target["entry_id"], NOW).outcome == "rejected"
            elif do == "change":
                new = person(pick(*FAMILY), nicknames=())
                memory.propose_change(w.conn, who, target["entry_id"], new, health=False, now=NOW)
            else:
                assert memory.forget(w.conn, who, **target)
            for m, was in zip((M1, M2), clear, strict=True):
                opened_now = in_the_clear(w, PROBES, m, places) - was - known
                # what opens needs no answer: none of its words has one that was in force and still is
                in_force = set(counted[m]) & set(family.for_filter(w.conn, m)[1])
                assert not [x for x in opened_now if x[1] in was or in_force & set(re.split(r"[ -]", x[1]))]
            gone = {n: e for n, e in before.items() if e is not None and not left(w, [n])}
            names = [e.content.name for e in gone.values() if isinstance(e.content, Fact)] if do == "forget" else []
            for n, e in gone.items():
                if not isinstance(e.content, Word) or n == target.get("entry_id"):
                    continue
                if e.content.source_entry in set(gone) - {None} or "reminder_id" in target or linked(e.content, names):
                    continue
                assert e.status != "rejected"  # a "no" goes for no other reason
                assert e.status == "active" and e.created_by is not None
                # and a "yes" only if it was held back, is a piece of a name that was hidden, or a surname
                hidden = [x.content.name for x in before.values() if x is not None and isinstance(x.content, Fact)]
                hidden += [x.content.word for x in before.values() if isinstance(getattr(x, "content", None), Word)]
                piece = any(e.content.word.lower() in re.sub(r"\W", "", f"{name}s".lower()) for name in hidden)
                assert piece or words.is_surname(e.content.word) or e.content.word not in counted[e.created_by]
                opened += 1
            lost_a_no += sum(e.status == "rejected" for e in gone.values())
    assert opened
    assert lost_a_no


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
