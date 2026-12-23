"""Part V9, rows F5, F6, F7 and F31: who is which person, and the state of the questions (migration 8)."""

import logging
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, get_args

import pytest
from confirm_world import M1, M2, NOW, World
from memory_world import DAY, active, add, dump, person, set_status

from moss import confirm, memory, store
from moss.memory import Fact
from moss.store import Asking, TopicState, carry_over, link_person, member_of, person_of

ANNA = Fact("person", "Anna Muster", role="parent")
JONAS = Fact("person", "Jonas Muster", role="parent")
MIA = person("Mia Muster", nicknames=())


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def says(w: World, number: int, word: str = "ja", member: int = M1) -> str:
    """The way a parent answers: `ja 14`."""
    return confirm.answer(w.conn, member, f"{word} {number}", NOW).outcome


def me(w: World, fact: Fact = ANNA, member: int = M1) -> int:
    number = add(w.conn, fact, by=member)
    assert link_person(w.conn, member, number)
    return number


def change(w: World, target: int, content: Fact, member: int = M1) -> int:
    return carry_over(
        w.conn, target, lambda: memory.propose_change(w.conn, member, target, content, health=False, now=NOW)
    )


def links(w: World) -> list[tuple[int, int]]:
    return w.reader.execute("SELECT member_id, entry_id FROM person_member ORDER BY 1, 2").fetchall()


# ---- F5: a link counts only after the yes ------------------------------------------------------------------------


def test_f5_a_proposed_person_is_nobody_yet(w: World) -> None:
    number = me(w)
    assert person_of(w.conn, M1) is None
    assert says(w, number) == "activated"
    assert person_of(w.conn, M1) == number
    assert person_of(w.conn, M2) is None


def test_f5_a_no_leaves_nobody_or_the_old_person(w: World) -> None:
    assert says(w, me(w), "nein") == "rejected"
    assert person_of(w.conn, M1) is None and links(w) == []
    anna = me(w)
    says(w, anna)
    assert says(w, me(w, replace(ANNA, name="Anne Muster")), "nein") == "rejected"
    assert person_of(w.conn, M1) == anna


def test_f5_an_expired_proposal_or_another_message_links_nobody(w: World) -> None:
    number = me(w)
    assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    assert confirm.answer(w.conn, M1, "Danke", NOW).outcome == "dropped"
    assert person_of(w.conn, M1) is None
    assert memory.mark_asked_again(w.conn, M1, number, NOW - 8 * DAY)
    assert says(w, number) == "not_open"
    assert person_of(w.conn, M1) is None


# ---- F6: the number changes, the references stay -----------------------------------------------------------------


def shoe_question(w: World, about: int, member: int = M1, proposal: int | None = None) -> None:
    store.set_asking(w.conn, member, Asking("round", "shoe", about, proposal, NOW, 1))
    store.set_topic_state(w.conn, TopicState("shoe", about, None, "skipped", 2, NOW, None))


def test_f6_a_change_after_the_yes_keeps_the_person_and_the_questions(w: World) -> None:
    anna = me(w)
    says(w, anna)
    mia = active(w.conn, MIA)
    shoe_question(w, mia)
    anna2 = change(w, anna, replace(ANNA, born_on=date(1990, 1, 2)))
    mia2 = change(w, mia, replace(MIA, shoe_size=27, measured_on=date(2027, 1, 15)))
    assert person_of(w.conn, M1) == anna  # until the yes
    assert [s.about for s in store.topic_states(w.conn)] == [mia]
    says(w, anna2)
    says(w, mia2, member=M2)
    assert person_of(w.conn, M1) == anna2 != anna
    assert links(w) == [(M1, anna2)]
    assert store.topic_states(w.conn) == (TopicState("shoe", mia2, None, "skipped", 2, NOW, None),)
    asking = store.asking(w.conn, M1)
    assert asking is not None and asking.about == mia2


def test_f6_a_no_to_the_change_leaves_everything_as_it_was(w: World) -> None:
    mia = active(w.conn, MIA)
    shoe_question(w, mia)
    before = dump(w.conn)
    assert says(w, change(w, mia, replace(MIA, name="Maja")), "nein") == "rejected"
    assert [line for line in dump(w.conn) if "sqlite_sequence" not in line] == [
        line for line in before if "sqlite_sequence" not in line
    ]


def test_f6_a_change_before_the_yes_keeps_the_person_and_the_questions(w: World) -> None:
    ana = me(w, replace(ANNA, name="Ana Muster"))
    store.set_asking(w.conn, M1, Asking("round", "self", None, ana, NOW, 0))
    anna = change(w, ana, ANNA)
    assert links(w) == [(M1, anna)]
    asking = store.asking(w.conn, M1)
    assert asking is not None and asking.proposal == anna  # the yes still belongs to the question of the round
    says(w, anna)
    assert person_of(w.conn, M1) == anna
    mia = add(w.conn, MIA)
    shoe_question(w, mia, member=M2)
    mia2 = change(w, mia, replace(MIA, name="Maja"))
    asking = store.asking(w.conn, M2)
    assert asking is not None and (asking.about, asking.proposal) == (mia2, None)
    assert store.topic_states(w.conn) == (TopicState("shoe", mia2, None, "skipped", 2, NOW, None),)


def test_f6_a_break_in_the_middle_changes_nothing(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    ana = me(w, replace(ANNA, name="Ana Muster"))
    shoe_question(w, ana, proposal=ana)
    before = dump(w.conn)

    def breaks() -> int:
        memory.propose_change(w.conn, M1, ana, ANNA, health=False, now=NOW)
        raise RuntimeError

    with pytest.raises(RuntimeError):
        carry_over(w.conn, ana, breaks)
    assert dump(w.conn) == before
    assert not w.conn.in_transaction
    w.conn.execute("CREATE TRIGGER late BEFORE INSERT ON person_member BEGIN SELECT RAISE(ABORT, 'full'); END")
    with pytest.raises(sqlite3.IntegrityError):
        change(w, ana, ANNA)
    w.conn.execute("DROP TRIGGER late")
    assert dump(w.conn) == before


def test_f6_inside_the_transaction_of_the_caller_only_the_change_is_undone(w: World) -> None:
    ana = me(w, replace(ANNA, name="Ana Muster"))
    w.conn.execute("BEGIN IMMEDIATE")
    before = dump(w.conn)
    with pytest.raises(memory.EntryError):
        change(w, ana, replace(ANNA, name=""))
    assert w.conn.in_transaction and dump(w.conn) == before
    anna = change(w, ana, ANNA)
    w.conn.execute("COMMIT")
    assert links(w) == [(M1, anna)]


def test_f6_null_control_without_the_trigger_the_person_is_lost(w: World) -> None:
    anna = me(w)
    says(w, anna)
    w.conn.execute("DROP TRIGGER entry_moves_references")
    says(w, change(w, anna, replace(ANNA, born_on=date(1990, 1, 2))))
    assert person_of(w.conn, M1) is None


def test_f6_a_question_state_of_the_new_number_never_stops_the_yes(w: World) -> None:
    mia = active(w.conn, MIA)
    new = change(w, mia, replace(MIA, name="Maja"))
    for about in (mia, new):
        store.set_topic_state(w.conn, TopicState("shoe", about, None, None, 1, NOW, None))
    assert says(w, new) == "activated"
    assert [s.about for s in store.topic_states(w.conn)] == [new]


# ---- F7: two persons, two members --------------------------------------------------------------------------------


def test_f7_a_new_name_replaces_the_old_person(w: World) -> None:
    says(w, me(w))
    new = me(w, Fact("person", "Berta Muster", role="parent"))
    says(w, new)
    assert person_of(w.conn, M1) == new and links(w) == [(M1, new)]


def test_f7_a_person_that_is_known_already_is_linked_without_a_second_one(w: World) -> None:
    jonas = active(w.conn, JONAS)
    new = change(w, jonas, replace(JONAS, born_on=date(1988, 3, 4)), M2)
    assert link_person(w.conn, M2, new)
    assert person_of(w.conn, M2) is None
    says(w, new, member=M2)
    assert person_of(w.conn, M2) == new
    assert [n.name for n in memory.names(w.conn)] == ["Jonas Muster"]


def test_f7_the_person_of_the_other_parent_is_refused(w: World) -> None:
    anna = me(w)
    assert not link_person(w.conn, M2, anna)  # still a proposal
    says(w, anna)
    assert not link_person(w.conn, M2, anna)
    assert member_of(w.conn, anna) == M1
    new = change(w, anna, replace(ANNA, name="Anna M."), M2)
    assert member_of(w.conn, new) == M1  # whose person it would become
    assert not link_person(w.conn, M2, new)
    says(w, new, member=M2)
    assert (person_of(w.conn, M1), person_of(w.conn, M2)) == (new, None)


def test_f7_only_a_proposed_parent_can_be_linked(w: World) -> None:
    for number in (add(w.conn, MIA), add(w.conn, Fact("animal", "Filou")), active(w.conn, JONAS), 999):
        assert not link_person(w.conn, M1, number)
        assert member_of(w.conn, number) is None
    assert links(w) == []
    number = me(w)
    assert link_person(w.conn, M1, number)  # said twice
    assert links(w) == [(M1, number)]


def test_f7_a_forgotten_person_is_nobody(w: World) -> None:
    anna = me(w)
    says(w, anna)
    shoe_question(w, anna)
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=anna)
    assert confirm.answer(w.conn, M1, "ja", NOW).outcome == "forgotten"
    assert person_of(w.conn, M1) is None and links(w) == []
    assert store.topic_states(w.conn) == ()
    assert store.asking(w.conn, M1) == Asking("round", "shoe", None, None, NOW, 1)  # the time still protects


# ---- the state of the questions ----------------------------------------------------------------------------------


def test_the_state_comes_back_as_it_was_stored(w: World) -> None:
    assert store.asking(w.conn, M1) is None and store.topic_states(w.conn) == ()
    mia = active(w.conn, MIA)
    for state in (
        Asking("round", "animals", None, None, NOW, 0),
        Asking("single", "address", None, None, NOW, 2),
        Asking("stopped", "shoe", mia, 99, NOW, 1),
    ):
        store.set_asking(w.conn, M1, state)
        assert store.asking(w.conn, M1) == state
    assert store.asking(w.conn, M2) is None
    states = (
        TopicState("self", None, M1, "skipped", 1, NOW, None),
        TopicState("self", None, M2, None, 0, NOW, None),
        TopicState("animals", None, None, "none", 1, NOW, None),
        TopicState("shoe", mia, None, None, 1, NOW, None),
    )
    for state in states:
        store.set_topic_state(w.conn, state)
    assert store.topic_states(w.conn) == states
    changed = TopicState("animals", None, None, "skipped", 2, NOW + 5, NOW + 6)
    store.set_topic_state(w.conn, changed)  # the same question: one row
    assert store.topic_states(w.conn) == (*states[:2], changed, states[3])


# ---- F31: numbers and fixed words only ---------------------------------------------------------------------------

ARTIFICIAL = "Quimbelwort"
GOOD_ASKING: dict[str, Any] = dict(mode="round", topic="shoe", about=None, proposal=None, asked_at=NOW, misses=0)
GOOD_TOPIC: dict[str, Any] = dict(
    topic="shoe", about=None, member_id=None, closed=None, asked=1, left_at=NOW, returned_at=None
)


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        *[("asking", field, ARTIFICIAL) for field in GOOD_ASKING],
        *[("topic", field, ARTIFICIAL) for field in GOOD_TOPIC],
        *[("asking", field, None) for field in ("mode", "topic", "asked_at", "misses")],
        *[("topic", field, None) for field in ("topic", "asked", "left_at")],
        *[("asking", field, -1) for field in ("proposal", "asked_at", "misses")],
        *[("topic", field, -1) for field in ("asked", "left_at", "returned_at")],
        ("asking", "about", 999),
        ("topic", "about", 999),
        ("topic", "member_id", M1),  # only the first question is asked for each parent
    ],
)
def test_f31_nothing_but_numbers_and_fixed_words(
    w: World, caplog: pytest.LogCaptureFixture, kind: str, field: str, value: object
) -> None:
    before = dump(w.conn)
    with caplog.at_level(logging.DEBUG), pytest.raises(sqlite3.IntegrityError) as info:
        if kind == "asking":
            store.set_asking(w.conn, M1, Asking(**{**GOOD_ASKING, field: value}))
        else:
            store.set_topic_state(w.conn, TopicState(**{**GOOD_TOPIC, field: value}))
    assert ARTIFICIAL not in str(info.value) and ARTIFICIAL not in caplog.text
    assert dump(w.conn) == before


def test_f31_the_rows_of_the_test_above_are_fine_without_the_change(w: World) -> None:
    store.set_asking(w.conn, M1, Asking(**GOOD_ASKING))
    store.set_topic_state(w.conn, TopicState(**GOOD_TOPIC))
    with pytest.raises(sqlite3.IntegrityError):  # and the first question needs its parent
        store.set_topic_state(w.conn, TopicState(**{**GOOD_TOPIC, "topic": "self"}))


def test_f31_the_database_knows_exactly_the_topics_of_the_code(w: World) -> None:
    for topic in get_args(store.Topic.__value__):
        store.set_asking(w.conn, M1, Asking(**{**GOOD_ASKING, "topic": topic}))
    listed = [line for line in store.MIGRATIONS[7] if "topic IN" in line]
    assert len(listed) == 2
    for line in listed:
        words = line.split("topic IN (")[1].split(")")[0].replace("'", "").split(", ")
        assert words == list(get_args(store.Topic.__value__))


def test_f31_the_name_stays_in_the_memory(w: World, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        number = me(w, replace(ANNA, name=ARTIFICIAL))
        store.set_asking(w.conn, M1, Asking("round", "self", number, number, NOW, 0))
        store.set_topic_state(w.conn, TopicState("self", number, M1, None, 1, NOW, None))
        number = change(w, number, replace(ANNA, name=ARTIFICIAL + "a"))
        says(w, number)
        with pytest.raises(memory.EntryError) as info:
            change(w, number, replace(ANNA, name=ARTIFICIAL, shoe_size=99))
    rows = [line for line in dump(w.conn) if "person_member" in line or "ask" in line]
    assert any('INTO "asking"' in line for line in rows) and any('INTO "asked_topic"' in line for line in rows)
    seen = [*rows, repr(store.asking(w.conn, M1)), repr(store.topic_states(w.conn)), str(info.value), caplog.text]
    assert not [text for text in seen if ARTIFICIAL in text]


def test_an_ended_entry_is_no_person(w: World) -> None:
    """Only an active entry counts, whatever put it into another state."""
    number = me(w)
    set_status(w.conn, number, "done")
    assert person_of(w.conn, M1) is None


def test_an_answered_street_is_marked_and_the_count_stays(w: World) -> None:
    store.mark_answered(w.conn, "address", NOW)  # typed as a sentence, never asked
    assert store.topic_states(w.conn) == (TopicState("address", None, None, "answered", 0, NOW, None),)
    store.set_topic_state(w.conn, TopicState("address", None, None, "skipped", 2, NOW + 5, NOW + 6))
    store.mark_answered(w.conn, "address", NOW + 9)
    assert store.topic_states(w.conn) == (TopicState("address", None, None, "answered", 2, NOW + 5, NOW + 6),)
    with pytest.raises(sqlite3.IntegrityError):
        store.mark_answered(w.conn, "self", NOW)


def test_f5_the_yes_leaves_the_other_open_name_of_this_parent_alone(w: World) -> None:
    """Two names proposed, both still open: the yes to one must not break the link of the other."""
    first, second = me(w), me(w, replace(ANNA, name="Anne Muster"))
    says(w, first)
    assert links(w) == [(M1, first), (M1, second)]
    says(w, second)
    assert person_of(w.conn, M1) == second and links(w) == [(M1, second)]
