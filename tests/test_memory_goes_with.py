"""Part W3-0: what goes with a forgotten check-up, child or name, and what stays (rows F21 to F23 and F38)."""

import ast
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import active, add, dump, person, plan, rhythm, set_status, step, stock
from test_memory_forget import count, rows
from test_memory_steps import Failing

from moss import checkups, confirm, leakcheck, memory, privacy, words
from moss.memory import SHARED, Fact, Plan, Word
from moss.scheduler import TZ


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
        ("institution", "Kita Sonnenschein", "Kitas", False),  # here it says what the place is
        ("institution", "Kita Sonnenschein", "Kita", True),  # by `leakcheck.fold` too
        ("circumstance", "Emil isst kein Fleisch", "Fleisch", False),
    ],
)
def test_f23_only_a_whole_part_of_the_name_goes(
    w: World, kind: Any, name: str, word: str, goes: bool, status: str
) -> None:
    fact = active(w.conn, Fact(kind, name, role="other" if kind == "person" else None))
    answer = add(w.conn, Word(word), private=True, by=M2)
    set_status(w.conn, answer, status)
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
def test_f23_a_word_goes_also_if_another_name_has_it(
    w: World, name: str, other: str, nicknames: tuple[str, ...], word: str, status: str
) -> None:
    first = active(w.conn, person(name, nicknames=()))
    set_status(w.conn, second := add(w.conn, person(other, nicknames=nicknames)), status)
    answer = active(w.conn, Word(word))
    forget(w, first)
    assert left(w, [answer, second]) == [second]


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
    """Without the list nobody knows whether "geburtstag" is a word: then it counts as one."""
    lena = child(w)
    going = [active(w.conn, Word("Lenageburtstag")), active(w.conn, Word("Lenaxyzquark"), private=True, by=M2)]
    kept = active(w.conn, Word("Katzenfutter"))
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


def test_f23_words_that_hang_on_each_other_go_in_any_order(w: World) -> None:
    """The second answer came from a word that is reached only after it."""
    first = active(w.conn, Word("Quimbel"))
    middle = active(w.conn, Word("Fackel", source_entry=first))
    last = active(w.conn, Word("Laterne", source_entry=middle))
    same = active(w.conn, Word("Quark"))
    w.conn.execute(
        "UPDATE word SET word = 'Quimbel', folded = 'quimbel', source_entry = ? WHERE entry_id = ?", (last, same)
    )
    forget(w, first)
    assert left(w, [first, middle, last, same]) == []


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
