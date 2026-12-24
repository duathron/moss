"""Part V8: a present never reaches the parent who gets it, and never gets lost without a word.

Every state of the family list that the chat can lead to: who is listed, who is linked, what waits for a yes, and
parents who are called the same. Claude's answers are written by hand.
"""

import itertools
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World
from memory_world import active, add
from thinking_store import DOOR, TARGET, Fake, answer, content, put_in_place, tag
from thinking_world import step

from moss import family, memory, thinking
from moss.memory import SHARED, Fact
from moss.privacy import Filtered
from moss.store import carry_over, link_person
from moss.thinking import CalendarEntry, Event, Order, Result

ERIKA = Fact("person", "Erika Muster", (), "parent")
JONAS = Fact("person", "Jonas Muster", (), "parent")
KIM = Fact("person", "Kim Muster", (), "parent")
COUPLES = {
    "different": (ERIKA, JONAS),
    "equal first names": (KIM, Fact("person", "Kim Sommer", (), "parent")),
    "equal full names": (KIM, replace(KIM, nicknames=("Kiki",))),
    "equal in all": (KIM, KIM),
}
WAITING = ["nothing", "a birthday", "a new name", "a second entry", "a second entry, confirmed"]
STATES = [
    *(("different", waiting) for waiting in WAITING),
    *((couple, waiting) for couple in COUPLES if couple != "different" for waiting in ("nothing", WAITING[-1])),
]
CHRISTMAS, EVENING = "Weihnachten planen", "Abend planen"


@dataclass(frozen=True)
class State:
    listed: tuple[int, ...]
    linked: tuple[int, ...]
    changed: int  # whose entry has something waiting
    called: dict[int, set[str]]  # every full name on the list that is this parent


def states(tmp_path: Path, couple: str, waiting: str) -> Iterator[tuple[State, sqlite3.Connection]]:
    folders = itertools.count()
    for listed in ((M1,), (M2,), (M1, M2)):
        for linked in ((), (M1,), (M2,), (M1, M2)):
            for changed in listed if waiting != "nothing" else listed[:1]:
                if not set(linked) <= set(listed):
                    continue
                folder = tmp_path / str(next(folders))
                folder.mkdir()
                world = World(folder)
                called: dict[int, set[str]] = {M1: set(), M2: set()}
                for member, fact in zip((M1, M2), COUPLES[couple], strict=True):
                    if member not in listed:
                        continue
                    number = add(world.conn, fact)
                    called[member].add(fact.name)
                    if member in linked:
                        assert link_person(world.conn, member, number)
                    assert memory.activate(world.conn, member, number, NOW).outcome == "activated"
                    if member == changed:
                        called[member].add(change(world.conn, number, fact, waiting))
                yield State(listed, linked, changed, called), world.conn
                world.close()


def change(conn: sqlite3.Connection, number: int, fact: Fact, waiting: str) -> str:
    """Another entry for the same person, as far as the chat can make one. How it is called."""
    if waiting == "nothing":
        return fact.name
    if waiting in ("a birthday", "a new name"):
        new = replace(fact, born_on=date(1988, 6, 20)) if waiting == "a birthday" else replace(fact, name="Rika Muster")
        carry_over(conn, number, lambda: memory.propose_change(conn, M1, number, new, health=False, now=NOW))
        return new.name
    second = replace(fact, name="Rika Muster")
    (active if waiting.endswith("confirmed") else add)(conn, second)
    return second.name


def private_plans(conn: sqlite3.Connection, member: int) -> set[int]:
    return {e.id for e in memory.entries(conn, member, "plan", "proposed") if e.private}


def tells(conn: sqlite3.Connection, number: int, viewer: Any) -> bool:
    return any("Kette" in one.text for one in content(conn, number, viewer).steps)


def ask(conn: sqlite3.Connection, fake: Fake, text: str, claim: str, whole: bool, by: int | None) -> Result:
    """Claude says that `claim` gets the chain. An appointment names everybody, so that Claude can name them too."""
    names = [n.name for n in family.for_filter(conn, SHARED)[0]]
    calendar = [CalendarEntry(date(2027, 1, 20 + n), None, f"Essen mit {name}") for n, name in enumerate(names)]

    def made(sent: Filtered) -> dict[str, Any]:
        gift = claim if claim in ("beide", "unklar") else tag(sent, claim)
        kette = step("Kette besorgen", "2027-02-02", geschenk_fuer="kein Geschenk" if whole else gift)
        found = answer(step("Baum kaufen", "2027-02-01"), kette, titel="Fest", anlass="Fest", fragen=[])
        return found | ({"geschenk_fuer": gift} if whole else {})

    fake.answers = [made]
    if by is None:
        return thinking.think_pick(conn, DOOR, Event(TARGET, None, text), calendar, NOW)
    return thinking.think(conn, DOOR, Order(text, "person", TARGET, False), calendar, asked_by=by, now=NOW)


@pytest.mark.parametrize("waiting", WAITING)
@pytest.mark.parametrize("couple", COUPLES)
def test_the_receiver_never_reads_it_and_somebody_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, couple: str, waiting: str
) -> None:
    fake, seen, given = put_in_place(monkeypatch), 0, 0
    for state, conn in states(tmp_path, couple, waiting):
        listed = [n.name for n in family.for_filter(conn, SHARED)[0]]
        # with one on the list "beide" is as good as "unklar", and such a plan stays with the one who asked (part V5)
        claims = [*sorted({*listed}), *(["beide"] if len(listed) > 1 else [])]
        for claim, whole, by in itertools.product(claims, (False, True), (M1, M2, None)):
            receivers = {M1, M2} if claim == "beide" else {m for m, names in state.called.items() if claim in names}
            result = ask(conn, fake, EVENING if whole else CHRISTMAS, claim, whole, by)
            new = {m: private_plans(conn, m) for m in (M1, M2)}
            readers = {m for m, plans in new.items() for n in plans if tells(conn, n, m)}
            why = (state, claim, whole, by, result.cause, result.private, result.dropped_gifts)
            assert not readers & receivers, why
            assert result.number is None or not tells(conn, result.number, SHARED), why
            assert readers or result.dropped_gifts or result.cause in ("whom", "answer"), (
                why
            )  # no third number to answer with
            if result.leftover is not None:  # nobody has asked: the briefing counts it, and names it to no receiver
                assert not receivers & set(result.leftover.only_for or ()), why
            certain = len(state.linked) == 2 and waiting == "nothing" and couple in ("different", "equal first names")
            if certain and claim != "beide":
                assert readers == {M1, M2} - receivers, why
                given += 1
            conn.execute("DELETE FROM entry WHERE kind = 'plan'")  # the next run must not find it there already
            seen += 1
    assert seen >= 60 and (given > 0) is (waiting == "nothing" and couple in ("different", "equal first names"))


@pytest.mark.parametrize(("couple", "waiting"), STATES)
def test_what_the_other_one_has_typed_stays_with_him(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, couple: str, waiting: str
) -> None:
    """He knows of it already, so nothing is told to him, and nothing gets lost."""
    fake = put_in_place(monkeypatch)
    for state, conn in states(tmp_path, couple, waiting):
        for receiver, writer in ((M1, M2), (M2, M1)):
            for name in sorted(state.called[receiver]):
                before = private_plans(conn, receiver)
                result = ask(conn, fake, f"Geschenk für {name} besorgen", "unklar", True, writer)
                why = (state, name, writer, result)
                assert private_plans(conn, receiver) == before and result.number is None, why
                assert [m for m, _ in result.private] == [writer], why


@pytest.mark.parametrize(("couple", "waiting"), STATES)
def test_a_title_in_the_calendar_is_named_to_no_receiver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, couple: str, waiting: str
) -> None:
    fake = put_in_place(monkeypatch)
    for state, conn in states(tmp_path, couple, waiting):
        for name in sorted({n for names in state.called.values() for n in names}):
            fake.answers = ["net"]
            left = thinking.think_pick(conn, DOOR, Event(TARGET, None, f"Geschenk für {name}"), (), NOW).leftover
            receivers = {m for m, names in state.called.items() if name in names}
            assert left is not None and left.only_for is not None and not receivers & set(left.only_for), (state, name)
