"""Part W6-0: what moss keeps beside the entries, and one yes for several things. Rows 0-1 to 0-22 of the plan, without
the briefings (`test_more.py`). Family Muster, all invented. `NOW` is Friday, 15 January 2027, 9:00.
"""

import ast
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import fields, replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from memory_world import DAY, active, add, dump, person, plan, set_status, shoes, step, stock
from test_chat_family import Talk
from test_store import v7_store
from test_thinking_runs import all_for_erika
from thinking_store import DOOR, Fake, answer, family_store, link, put_in_place
from thinking_world import step as new_step

from moss import briefing, chat_facts, chat_head, chat_plans, confirm, keep, memory, more, store, thinking
from moss.keep import StepEvent
from moss.memory import (
    Care,
    Closing,
    Covering,
    Fact,
    Gathered,
    Give,
    Gone,
    Journey,
    PutOff,
    Section,
    Word,
)

TODAY = NOW_DT.date()


def d(text: str) -> date:
    return date.fromisoformat(f"2027-{text}")


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def yes(conn: sqlite3.Connection, content: Any, kind: Any, *, member: int = M1, before: Any = None) -> keep.Done:
    """Ask, let `before` happen, and say yes."""
    assert confirm.gather(conn, member, Gathered(kind, content), NOW)
    if before is not None:
        before()
    answered = confirm.answer(conn, member, "ja", NOW + 1)
    assert answered.outcome == "carried_out" and answered.done is not None
    return answered.done


def think(conn: sqlite3.Connection, *texts: str, member: int = M1) -> tuple[int, ...]:
    return yes(conn, texts, "thoughts", member=member).numbers


def away(conn: sqlite3.Connection, *, moves: Any = (), gives: Any = (), member: int = M1) -> keep.Done:
    return yes(conn, Journey(d("02-01"), d("02-05"), moves, gives), "away", member=member)


def closed(conn: sqlite3.Connection, name: str = "Kita Sonne", who: str | None = "Oma Erna") -> int:
    """Friday to Monday."""
    return yes(conn, Care((Closing(name, (Section(d("05-07"), d("05-10"), who),)),), ()), "care").numbers[0]


def mine(conn: sqlite3.Connection, *steps: Any, **options: Any) -> int:
    """A running plan whose steps belong to Anna."""
    own = [replace(one, owner="member", member_id=M1) for one in steps or (step(), step("Kerzen kaufen"))]
    return active(conn, plan(steps=tuple(own)), **options)


def steps_of(conn: sqlite3.Connection, number: int, viewer: int = M1) -> tuple[memory.Step, ...]:
    found = memory.entry(conn, viewer, number)
    assert found is not None and isinstance(found.content, memory.Plan)
    return found.content.steps


def put_off(one: memory.Step, new: str = "02-08") -> PutOff:
    assert one.id is not None
    return PutOff(one.id, one.due_on, d(new), one.owner, one.member_id, d("02-11"))


def give(one: memory.Step, to: int = M2) -> Give:
    assert one.id is not None
    return Give(one.id, one.due_on, one.due_fixed, d("02-11"), to)


def in_file(world: World, text: str) -> bool:
    files = [p for p in world.path.parent.iterdir() if p.name.startswith(world.path.name)]
    assert world.path in files
    return any(text.encode() in p.read_bytes() for p in files)


def rows(conn: sqlite3.Connection, table: str) -> list[Any]:
    return conn.execute("SELECT * FROM :table".replace(":table", f'"{table}"')).fetchall()


# ---- 0-1: the migration ------------------------------------------------------------------------------------------


def test_01_a_full_store_of_version_11_keeps_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, _ = v7_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:11])
        c = store.open_store(path)
        for sql in (
            "INSERT INTO person_member VALUES (6, 7351)",
            "INSERT INTO asking VALUES (7351, 'single', 'children', 4, 6, 5, 0)",
            "INSERT INTO asked_topic VALUES ('address', NULL, NULL, 'answered', 1, 5, NULL)",
            "INSERT INTO calendar VALUES (1, 'familie', NULL, 5, NULL)",
            "INSERT INTO appointment VALUES (1, '2027-02-22', NULL, '15:30', 'Zoo')",
            "INSERT INTO own_text VALUES (1, 'Laternenfest', 'laterne')",
            "INSERT INTO hidden_value VALUES (1, 'person', 'Lena')",
        ):
            c.execute(sql)
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        assert [name for name in tables if not rows(c, name)] == []
        before = {name: rows(c, name) for name in tables}
        c.close()
    before["calendar"] = [(*row, None) for row in before["calendar"]]  # the new column: nobody knows how far
    before |= {name: [(*row, None, 0) for row in before[name]] for name in ("reminder", "pending")}
    c = store.open_store(path)
    assert {name: rows(c, name) for name in tables} == before
    assert (
        c.execute("PRAGMA user_version").fetchone() == (len(store.MIGRATIONS),)
        and c.execute("PRAGMA foreign_key_check").fetchall() == []
    )
    c.close()


def v12_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, list[Any]]]:
    """A file from before part W7-0 with a row in every table, and these rows."""
    path, _ = v7_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:12])
        c = store.open_store(path)
        for sql in (
            "INSERT INTO person_member VALUES (6, 7351)",
            "INSERT INTO asking VALUES (7351, 'single', 'children', 4, 6, 5, 0)",
            "INSERT INTO asked_topic VALUES ('address', NULL, NULL, 'answered', 1, 5, NULL)",
            "INSERT INTO calendar VALUES (1, 'familie', NULL, 5, NULL, 100)",
            "INSERT INTO appointment VALUES (1, '2027-02-22', NULL, '15:30', 'Zoo')",
            "INSERT INTO own_text VALUES (1, 'Laternenfest', 'laterne')",
            "INSERT INTO hidden_value VALUES (1, 'person', 'Lena')",
            "INSERT INTO step_event SELECT 1, id, 'done', '2027-02-01', NULL, '2027-01-15' FROM step LIMIT 1",
            "INSERT INTO past_value VALUES (3, 'stock', 500, '2027-01-05')",
            "INSERT INTO settled_question VALUES (1, 0)",
            "INSERT INTO thought VALUES (1, 'Turnbeutel', 7351, 0, '2027-01-15', NULL, 'parent', 'kept')",
            "INSERT INTO thought_told VALUES (1, 7351, '2027-01-17')",
            "INSERT INTO absence VALUES (1, 7351, '2027-02-01', '2027-02-05', NULL, NULL)",
            "INSERT INTO step_offer SELECT id, 7352, 1 FROM step LIMIT 1",
            "INSERT INTO closure VALUES (1, 'Kita Sonne', '2027-05-07', '2027-05-10')",
            "INSERT INTO cover VALUES (1, 1, '2027-05-07', 'Oma Erna')",
            "INSERT INTO rule_offer SELECT id, '2027-01-15', NULL, 0 FROM step LIMIT 1",
            "INSERT INTO gathered VALUES (7351, 'thoughts', 5, NULL)",
        ):
            c.execute(sql)
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        assert [name for name in tables if not rows(c, name)] == []
        before = {name: rows(c, name) for name in tables}
        c.close()
    return path, before


def test_a_full_store_of_version_12_keeps_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, before = v12_store(tmp_path, monkeypatch)
    other = tmp_path / "other"
    other.mkdir()
    before["thought"] = [(*row, None, 0) for row in before["thought"]]  # it waits for no word
    before |= {name: [(*row, None, 0) for row in before[name]] for name in ("reminder", "pending")}
    before["absence"] = [(*row, None) for row in before["absence"]]
    c, fresh = store.open_store(path), World(other)
    assert {name: rows(c, name) for name in before} == before
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    schema = "SELECT type, name, sql FROM sqlite_schema ORDER BY type, name"
    assert c.execute(schema).fetchall() == fresh.conn.execute(schema).fetchall()
    c.close()
    fresh.close()


def test_a_migration_that_breaks_off_leaves_version_12(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, before = v12_store(tmp_path, monkeypatch)
    for last in range(1, len(store.MIGRATIONS[12]) + 1):
        with monkeypatch.context() as m:
            broken = (*store.MIGRATIONS[12][:last], "BOGUS STATEMENT")
            m.setattr(store, "MIGRATIONS", (*store.MIGRATIONS[:12], broken))
            with pytest.raises(store.StoreError):
                store.open_store(path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:12])
        c = store.open_store(path)
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        assert {name: rows(c, name) for name in tables} == before
        c.close()
    store.open_store(path).close()


def test_the_limits_of_the_new_tables(w: World) -> None:
    w.conn.execute("INSERT INTO calendar VALUES (1, 'familie', NULL, 5, NULL, NULL)")
    number = active(w.conn, plan())
    one = steps_of(w.conn, number)[0].id
    wait = "INSERT OR REPLACE INTO step_wait VALUES (?, '2027-02-12', ?, NULL)"
    said = "INSERT INTO plan_answer VALUES (NULL, ?, NULL, ?, '2027-01-15', NULL)"
    moves = "INSERT OR REPLACE INTO plan_moved VALUES (?, 1, '2027-02-11', ?, ?)"
    word = "INSERT INTO thought VALUES (NULL, 'x', 7351, 0, '2027-01-15', NULL, 'parent', 'kept', ?, ?)"
    for sql, good, bad in (
        (wait, (one, "x" * 60), (one, "x" * 61)),
        (said, (number, "x" * 500), (number, "x" * 501)),
        (moves, (number, "moved", "2027-02-18"), (number, "moved", None)),
        (moves, (number, "gone", None), (number, "gone", "2027-02-18")),
        (word, ("x" * 60, 1), ("x" * 61, 1)),
        (word, (None, 0), (None, 2)),
    ):
        w.conn.execute(sql, good)
        with pytest.raises(sqlite3.IntegrityError):
            w.conn.execute(sql, bad)


def test_appointments_are_stored_although_the_comparison_fails(w: World, caplog: pytest.LogCaptureFixture) -> None:
    w.conn.execute("INSERT INTO calendar VALUES (1, 'familie', NULL, 5, NULL, NULL)")
    number, seen = active(w.conn, plan()), list[Any]()

    def compare(old: Any, new: Any) -> None:
        seen.append((list(old), list(new)))
        keep.set_moved(w.conn, number, 1, keep.Moved(d("02-11"), "gone"))
        if len(seen) == 2:
            raise ValueError("Zahnarzt Muster")

    first, second = [("2027-02-22", None, None, "Zoo")], [("2027-02-23", None, None, "Zoo")]
    for found in (first, second):
        [calendar] = store.calendars(w.conn)
        store.replace_appointments(w.conn, calendar, found, NOW, compare)
        keep.drop_moved(w.conn, number) if len(seen) == 1 else None
    assert seen == [([], first), (first, second)]
    assert rows(w.conn, "appointment") == [(1, "2027-02-23", None, None, "Zoo")]
    assert keep.moved_in(w.conn, 1) == {}  # what it had done is undone
    assert "ValueError" in caplog.text and "Muster" not in caplog.text


# ---- 0-2 to 0-5: what became of a step and of a value ------------------------------------------------------------


def test_02_done_dropped_and_moved_leave_a_line_each(w: World) -> None:
    number = active(w.conn, plan(steps=tuple(step(f"Sache {n}") for n in range(5))))
    ids = [one.id or 0 for one in steps_of(w.conn, number)]
    memory.change_step(w.conn, M1, ids[0], "done", NOW)
    memory.change_step(w.conn, M1, ids[1], "drop", NOW + DAY)
    memory.change_step(w.conn, M1, ids[2], "move", NOW, due_on=d("02-03"))
    memory.change_step(w.conn, M1, ids[3], "assign", NOW, owner="both")  # no line
    memory.change_step(w.conn, M1, ids[4], "move", NOW, due_on=d("02-01"))  # nor for the same day
    old = d("02-01")
    assert [[getattr(e, f.name) for f in fields(e)] for e in keep.history(w.conn, M1, number)] == [
        [ids[0], "done", old, None, TODAY],
        [ids[1], "dropped", old, None, d("01-16")],
        [ids[2], "moved", old, d("02-03"), TODAY],
    ]


def test_03_nothing_says_who_it_was(w: World) -> None:
    number = active(w.conn, plan(steps=(step(), step("Kerzen"), step("Leim"))))
    first, second, _ = steps_of(w.conn, number)
    memory.change_step(w.conn, M1, first.id or 0, "done", NOW)
    memory.change_step(w.conn, M2, second.id or 0, "done", NOW)
    by_anna, by_jonas = rows(w.conn, "step_event")
    assert by_anna[2:] == by_jonas[2:]
    columns = {name for (name,) in w.conn.execute("SELECT name FROM pragma_table_info('step_event')")}
    assert (
        columns == {"id", "step_id", "kind", "old_on", "new_on", "day"} == {f.name for f in fields(StepEvent)} | {"id"}
    )


@pytest.mark.parametrize("fixed", [True, False])
def test_04_put_off_changes_only_the_day(w: World, fixed: bool) -> None:
    number = active(w.conn, plan(steps=(step(due_fixed=fixed), step("Kerzen", due_fixed=fixed))))
    first, second = (one.id or 0 for one in steps_of(w.conn, number))
    memory.change_step(w.conn, M1, first, "move", NOW, due_on=d("02-03"), put_off=True)
    memory.change_step(w.conn, M1, second, "move", NOW, due_on=d("02-03"))
    assert [(one.due_on, one.due_fixed) for one in steps_of(w.conn, number)] == [
        (d("02-03"), fixed),
        (d("02-03"), True),
    ]
    assert [e.kind for e in keep.history(w.conn, M1, number)] == ["put_off", "moved"]


def change(conn: sqlite3.Connection, number: int, content: Any) -> int:
    new = memory.propose_change(conn, M1, number, content, health=False, now=NOW)
    assert new is not None
    assert confirm.answer(conn, M1, f"ja {new}", NOW).outcome == "activated"
    return new


def test_05_old_counts_and_sizes_stay_with_their_day(w: World) -> None:
    food, lena = active(w.conn, stock()), active(w.conn, shoes(26))
    for amount, day in ((800, "01-16"), (600, "01-17")):
        food = change(w.conn, food, stock(amount=amount, counted_on=d(day)))
    food = change(w.conn, food, stock(amount=600, counted_on=d("01-19")))  # the same count on another day
    lena = change(w.conn, lena, replace(shoes(27), measured_on=d("01-18")))
    assert rows(w.conn, "past_value") == [
        (food, "stock", 1000, "2027-01-15"),
        (food, "stock", 800, "2027-01-16"),
        (food, "stock", 600, "2027-01-17"),
        (lena, "foot_length", 156, "2027-01-15"),
        (lena, "foot_width", 62, "2027-01-15"),
        (lena, "shoe", 26, "2027-01-15"),
    ]


def test_05_null_control_another_change_or_a_corrected_proposal_leaves_no_value(w: World) -> None:
    food = active(w.conn, stock())
    change(w.conn, food, stock(amount=1000, lead_days=9))
    typed = add(w.conn, stock("Hundefutter", amount=5000))
    memory.propose_change(w.conn, M1, typed, stock("Hundefutter", amount=500), health=False, now=NOW)
    ben = add(w.conn, shoes(26, "Ben"))
    corrected = replace(shoes(27, "Ben"), foot_width_mm=70)
    memory.propose_change(w.conn, M1, ben, corrected, health=False, now=NOW)
    assert rows(w.conn, "past_value") == []


# ---- 0-6: forgetting ---------------------------------------------------------------------------------------------


def a_thought(conn: sqlite3.Connection) -> int:
    return think(conn, "Quastenflosser basteln")[0]


def a_journey(conn: sqlite3.Connection) -> int:
    [number] = away(conn).numbers
    assert keep.set_absence_note(conn, M1, number, "Quastenflosser gießen")
    return number


def a_plan(conn: sqlite3.Connection) -> int:
    number = active(conn, plan("Quastenflosser", steps=(step(), step("Kerzen"))))
    first = steps_of(conn, number)[0]
    memory.change_step(conn, M1, first.id or 0, "done", NOW)
    return number


@pytest.mark.parametrize(
    "make",
    [
        a_plan,
        lambda c: change(c, active(c, stock("Quastenflosser")), stock("Quastenflosser", amount=5)),
        lambda c: change(c, active(c, shoes(26, "Quastenflosser")), shoes(27, "Quastenflosser")),
        a_thought,
        a_journey,
        lambda c: closed(c, "Quastenflosser"),
    ],
)
def test_06_forgetting_takes_everything_and_leaves_no_byte(t: Talk, make: Callable[[Any], int]) -> None:
    other = active(t.conn, stock("Mehl"))
    other = change(t.conn, other, stock("Mehl", amount=7))
    assert rows(t.conn, "past_value")
    kept = dump(t.conn)
    number = make(t.conn)
    assert in_file(t.w, "Quastenflosser")
    assert "vergessen?" in t.say(f"Vergiss {number}")
    assert t.say("ja").startswith("Vergessen")
    assert not in_file(t.w, "Quastenflosser")
    counters = ('INTO "sqlite_sequence"', "UPDATE", 'INTO "asking"', 'INTO "app_meta"', "BEGIN", "COMMIT")
    left = [line for line in dump(t.conn) if not any(word in line for word in counters)]
    assert left == [line for line in kept if not any(word in line for word in counters)]


def three_occasions(conn: sqlite3.Connection, **options: Any) -> tuple[list[int], list[int]]:
    plans = [active(conn, plan(f"Geburtstag {n}", steps=(step(f"Buch {n} kaufen"),)), **options) for n in range(3)]
    return plans, [steps_of(conn, number)[0].id or 0 for number in plans]


RULE = "Zu Geburtstagen schenken wir ein Quastenflosserbuch"


@pytest.mark.parametrize("which", [0, 1, 2])
def test_06b_an_offered_rule_goes_with_any_of_its_occasions(t: Talk, which: int) -> None:
    plans, ids = three_occasions(t.conn)
    rule = keep.offer_rule(t.conn, ids, RULE, NOW)
    # beside it: another offered rule, a yes and a no of each parent
    other = keep.offer_rule(t.conn, three_occasions(t.conn)[1], "Zu Ostern backen wir", NOW + DAY)
    active(t.conn, person("Mika", nicknames=()))
    words = [active(t.conn, Word("Laterne")), active(t.conn, Word("Halma"), by=M2, private=True)]
    for text, by in (("Mika", M1), ("Trude", M2)):
        words.append(add(t.conn, Word(text), by=by))
        set_status(t.conn, words[-1], "rejected", by=by)
    assert [e.id for e in memory.goes_along(t.conn, M1, plans[which])] == [rule]
    assert "Das lösche ich mit:" in t.say(f"Vergiss {plans[which]}")
    t.say("ja")
    assert memory.entry(t.conn, M1, rule) is None and not in_file(t.w, "Quastenflosserbuch")
    offers = {one.entry: one for one in keep.rule_offers(t.conn, NOW)}
    offer = offers.pop(None)
    assert (len(offer.steps), offer.is_open, offer.is_accepted) == (2, False, False)
    assert offers.keys() == {other} and len(offers[other].steps) == 3
    assert memory.entry(t.conn, M1, other) is not None
    assert t.conn.execute("SELECT entry_id FROM word ORDER BY entry_id").fetchall() == [(n,) for n in sorted(words)]


def test_06b_a_confirmed_rule_stays_and_the_question_says_so(t: Talk) -> None:
    plans, ids = three_occasions(t.conn)
    rule = keep.offer_rule(t.conn, ids, RULE, NOW)
    t.say(f"ja {rule}")
    [offer] = keep.rule_offers(t.conn, NOW)
    assert offer.is_accepted and not offer.is_open and offer.entry == rule
    assert f"Stehen bleiben: {rule} „{RULE}“." in t.say(f"Vergiss {plans[0]}")
    t.say("ja")
    assert rule in memory.rules(t.conn, M1)
    t.say(f"Vergiss {rule}")
    t.say("ja")
    assert [one.is_accepted for one in keep.rule_offers(t.conn, NOW)] == [True]  # never offered again


def test_06b_a_refused_rule_leaves_no_byte(t: Talk) -> None:
    _, ids = three_occasions(t.conn)
    rule = keep.offer_rule(t.conn, ids, RULE, NOW)
    t.say(f"nein {rule}")
    assert memory.entry(t.conn, M1, rule) is None
    assert t.conn.execute("SELECT count(*) FROM app_meta WHERE key = 'scrub_due'").fetchone() == (1,)


def test_06b_an_open_offer_is_shown_to_the_parent_who_has_got_it(t: Talk) -> None:
    _, ids = three_occasions(t.conn)
    rule = keep.offer_rule(t.conn, ids, RULE, NOW)
    memory.set_marker(t.conn, f"shown-{M1}-{rule}", TODAY.isoformat())  # it stood in the week of this one only
    assert t.say(f"zeig {rule}") == (
        f"Vorschlag {rule}, für euch beide: „{RULE}“. Soll das eure Regel sein? ja {rule} oder nein {rule}"
    )
    assert t.say(f"zeig {rule}", member=M2) == f"Unter {rule} finde ich nichts."
    t.say(f"ja {rule}")
    assert t.say(f"zeig {rule}") == f"Unter {rule} finde ich nichts."


def test_06b_a_rule_is_offered_once_and_never_from_something_private(w: World) -> None:
    _, ids = three_occasions(w.conn)
    assert keep.offer_rule(w.conn, ids, RULE, NOW) == keep.offer_rule(w.conn, ids[::-1], RULE, NOW + 1)
    _, fresh = three_occasions(w.conn)  # a step of an earlier offer would be refused for another reason
    with pytest.raises(memory.EntryError):  # the same day is the same offer: two would become one
        keep.offer_rule(w.conn, fresh, "Etwas anderes", NOW + 1)
    for hidden in ({"private": True}, {"health": True}):
        _, others = three_occasions(w.conn, **hidden)
        before = dump(w.conn)
        with pytest.raises(memory.EntryError):
            keep.offer_rule(w.conn, [*fresh[:2], others[0]], "Etwas anderes", NOW + DAY)
        assert dump(w.conn) == before
    ill = memory.entry(w.conn, M1, keep.offer_rule(w.conn, fresh, "Bei Fieber kommt der Kinderarzt", NOW + DAY))
    assert ill is not None and ill.health  # so it never goes to Claude


def test_06c_what_stays_with_the_name_is_named_and_nothing_private_of_the_other(t: Talk) -> None:
    active(t.conn, person("Mika", nicknames=()))
    [secret] = think(t.conn, "Mika Geheimnis")
    [shared] = think(t.conn, "Mika Turnbeutel")
    keep.share_thought(t.conn, M1, shared)
    trip = away(t.conn).numbers[0]
    keep.set_absence_note(t.conn, M1, trip, "Mika braucht Gummistiefel")
    kita = closed(t.conn, who="Mika")
    t.say("Merke dir: Mika springt selten jemand bei")
    t.say("ja")
    for member, numbers in ((M1, {secret, shared, trip, kita}), (M2, {shared, trip, kita})):
        said = t.say("Vergiss Mika", member=member)
        stays = said.partition("Stehen bleiben: ")[2]
        assert all(f"{n} " in stays for n in numbers), said
        assert ("Geheimnis" in said) is (member == M1)
        assert "Mika springt selten jemand bei" in stays
        t.say("nein", member=member)


def test_06d_the_mark_is_in_the_same_transaction_and_the_next_start_does_the_rest(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = a_thought(w.conn)
    monkeypatch.setattr(memory, "scrub", lambda conn: None)  # the power is cut right after the commit
    yes(w.conn, Gone("thought", number), "forget")
    marks = "SELECT count(*) FROM app_meta WHERE key = 'scrub_due'"
    assert w.conn.execute(marks).fetchone() == (1,)
    w.close()
    w.conn = store.open_store(w.path)
    assert w.conn.execute(marks).fetchone() == (0,) and not in_file(w, "Quastenflosser")
    w.reader = sqlite3.connect(w.path, autocommit=True)


@pytest.mark.parametrize("way", ["plan", "drop", "note", "cover"])
def test_06d_every_other_way_a_text_goes_leaves_no_byte(w: World, way: str) -> None:
    if way == "plan":
        assert keep.thought_became_plan(w.conn, M1, a_thought(w.conn))
    elif way == "drop":
        think(w.conn, "Turnbeutel")
        _, kept = keep.offer_points(w.conn, [("Quastenflosser?", d("06-01")), ("Sommerferien?", None)], NOW)
        assert keep.keep_thought(w.conn, M2, kept)
        keep.drop_offered(w.conn, d("01-15"))
        assert len(keep.thoughts(w.conn, M1)) == 3  # not older than this day
        keep.drop_offered(w.conn, d("01-16"))  # what a parent has written or kept stays, however old it is
        assert [one.text for one in keep.thoughts(w.conn, M1)] == ["Turnbeutel", "Sommerferien?"]
    elif way == "note":
        keep.set_absence_note(w.conn, M1, a_journey(w.conn), "Blumen gießen")
    else:
        number = closed(w.conn, who="Quastenflosser")
        [cover] = [one for one in keep.closures(w.conn, M1, TODAY)[0].covers if one.day == d("05-07")]
        [other] = [one for one in keep.closures(w.conn, M1, TODAY)[0].covers if one.day == d("05-10")]
        days = (Covering(number, d("05-07"), "Opa", cover.number), Covering(number, d("05-10"), None, other.number))
        yes(w.conn, Care((), days), "care")
        assert [(c.day, c.who) for c in keep.closures(w.conn, M1, TODAY)[0].covers] == [(d("05-07"), "Opa")]
    assert not in_file(w, "Quastenflosser")


# ---- 0-7 and 0-18: what is private -------------------------------------------------------------------------------


def test_07_no_sign_of_the_history_of_a_private_plan(t: Talk) -> None:
    active(t.conn, stock("Mehl"))  # Jonas knows something, else his overview ends before the line
    number = active(t.conn, plan(steps=(step(), step("Kerzen"))), private=True)
    memory.change_step(t.conn, M1, steps_of(t.conn, number)[0].id or 0, "done", NOW)
    assert keep.history(t.conn, M2, number) == () != keep.history(t.conn, M1, number)
    assert "Verlauf:" in t.say("Was weißt du?") and "Verlauf:" not in t.say("Was weißt du?", member=M2)
    shared = active(t.conn, plan("Fasching", steps=(step(), step("Kerzen"))))
    memory.change_step(t.conn, M1, steps_of(t.conn, shared)[0].id or 0, "done", NOW)
    assert "Verlauf:" in t.say("Was weißt du?", member=M2)


@pytest.mark.parametrize("message", ["Vergiss {}", "gemeinsam {}", "Was weißt du über {}?"])
def test_18_a_private_thought_of_the_other_is_like_no_number_at_all(t: Talk, message: str) -> None:
    [number] = think(t.conn, "Quastenflosser")
    think(t.conn, "Angel", member=M2)  # a thought of his own opens none of hers
    before = dump(t.conn)
    said = t.say(message.format(number), member=M2)
    assert said.replace(str(number), "99") == t.say(message.format(99), member=M2)
    assert [line for line in dump(t.conn) if "asking" not in line] == [line for line in before if "asking" not in line]
    for change_it in (keep.share_thought, keep.keep_thought, keep.thought_became_plan):
        assert change_it(t.conn, M2, number) is False
    assert not yes(t.conn, Gone("thought", number), "forget", member=M2).numbers
    assert [one.text for one in keep.thoughts(t.conn, M1)] == ["Quastenflosser"]
    assert [one.text for one in keep.thoughts(t.conn, M2)] == ["Angel"]
    assert "„Quastenflosser“" in t.say(f"Vergiss {number}")  # its own writer


def test_18_what_moss_knows_names_everything_new_with_its_number(t: Talk) -> None:
    [thought] = think(t.conn, "Turnbeutel")
    trip, kita = away(t.conn).numbers[0], closed(t.conn)
    t.say("Merke dir: Wir fahren Rad")
    t.say("ja")
    [rule] = [e.id for e in memory.entries(t.conn, M1, "fact", "active")]
    memory.set_marker(t.conn, f"rule-{rule}", "1")
    said = t.say("Was weißt du?")
    for line in (
        "Regeln: „Wir fahren Rad“",
        "Gedanken: „Turnbeutel“",
        "Unterwegs: deine Abwesenheit vom 01.02.2027 bis 05.02.2027",
        "Betreuung: die Schließzeit „Kita Sonne“ vom 07.05.2027 bis 10.05.2027",
    ):
        assert line in said.splitlines()
    assert "Umstände" not in said
    assert t.say("Was weißt du über Regeln?") == (
        f"{rule} Eure Regel: „Wir fahren Rad“.\nÄndern: Vergiss {rule}, dann Regel: … mit dem neuen Satz."
    )
    assert t.say("Was weißt du über Gedanken?") == f"{thought} „Turnbeutel“ (Gedanke), nur für dich."
    assert t.say("Welche Regeln haben wir?") == t.say("Was weißt du über Regeln?")
    many = think(t.conn, *(f"Sache {n}" for n in range(16)))
    lines = t.say("Was weißt du über Gedanken?").splitlines()  # the newest first
    assert [line.split()[0] for line in lines] == [*map(str, many[:0:-1]), "und"] and lines[-1] == "und 2 weitere"
    assert t.say("Was weißt du über Unterwegs?", member=M2).startswith(
        f"{trip} die Abwesenheit von dem anderen Elternteil"
    )
    assert "Da ist: 07.05. bis 10.05. „Oma Erna“." in t.say(f"Was weißt du über {kita}?")
    assert f"{kita} " in t.say("Was weißt du über Oma Erna?")


def test_one_day_is_no_span_and_equal_days_in_a_row_are_one(t: Talk) -> None:
    yes(t.conn, Journey(d("02-02"), d("02-02"), (), ()), "away")
    assert "Unterwegs: deine Abwesenheit am 02.02.2027" in t.say("Was weißt du?").splitlines()
    kita = yes(t.conn, Care((Closing("Kita", (Section(d("08-02"), d("08-13"), None),)),), ()), "care").numbers[0]
    for day in ("08-05", "08-06", "08-09", "08-11", "08-12"):  # Thursday, Friday, Monday; Tuesday is open
        keep._add_cover(t.conn, kita, d(day), "Opa" if day == "08-12" else "Oma")
    said = t.say(f"Was weißt du über {kita}?")
    assert "Da ist: 05.08. bis 09.08. „Oma“, 11.08. „Oma“, 12.08. „Opa“." in said


def test_a_rule_is_forgotten_by_its_number_with_or_without_the_word(t: Talk) -> None:
    rule = add(t.conn, Fact("circumstance", "Wir fahren Rad"))
    confirm.answer(t.conn, M1, f"ja {rule}", NOW)
    memory.set_marker(t.conn, f"rule-{rule}", "1")
    asked = t.say(f"Vergiss {rule}")
    assert "Soll ich „Wir fahren Rad“ vergessen?" in asked
    t.say("nein")
    assert t.say(f"Vergiss Regel {rule}") == asked
    t.say("ja")
    assert not memory.rules(t.conn, M1)
    for other in (active(t.conn, plan()), add(t.conn, Fact("circumstance", "Wir fahren Rad"))):  # no rule
        assert t.say(f"Vergiss Regel {other}") == "Dazu weiß ich nichts." and not rows(t.conn, "question")


def test_a_plan_called_like_one_of_the_new_groups_is_still_found(t: Talk) -> None:
    names = ("Reise", "Betreuung", "Unterwegs", "Regeln", "Gedanken", "Schließzeit", "Abwesenheit")
    plans = {name: active(t.conn, plan(name)) for name in names}
    for name, number in plans.items():
        assert t.say(f"Was weißt du über {name}?").startswith(f"{number} „{name}“"), name
    trip = away(t.conn).numbers[0]
    both = t.say("Was weißt du über Reise?").splitlines()
    assert [line.split()[0] for line in both] == [str(trip), str(plans["Reise"])]


def test_a_day_that_was_left_alone_ends_the_sentence_with_one_full_stop(t: Talk) -> None:
    done = keep.Done("care", (), left=(d("05-07"),))
    said = "Nicht angefasst, weil es sich inzwischen geändert hat: Fr 07.05."
    assert more.answered(t.conn, M1, done, NOW) == said  # and not that anything was done


# ---- 0-8 to 0-12: the yes ----------------------------------------------------------------------------------------


def test_08_all_of_it_or_nothing(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    texts = ("Eins", "Zwei", "Drei", "Vier")
    real, asked = keep._add_thought, []

    def third_fails(*args: Any, **more: Any) -> int:
        asked.append(args)
        if len(asked) == 3:
            raise RuntimeError
        return real(*args, **more)

    with monkeypatch.context() as m:
        m.setattr(keep, "_add_thought", third_fails)
        confirm.gather(w.conn, M1, Gathered("thoughts", texts), NOW)
        before = dump(w.conn)
        with pytest.raises(RuntimeError):
            confirm.answer(w.conn, M1, "ja", NOW + 1)
    assert len(asked) == 3 and keep.thoughts(w.conn, M1) == () and dump(w.conn) == before
    answered = confirm.answer(w.conn, M1, "ja", NOW + 2)  # the question still waits
    assert answered.done is not None and answered.done.texts == texts
    assert [(one.number, one.text) for one in keep.thoughts(w.conn, M1)] == list(
        zip(answered.done.numbers, texts, strict=True)
    )


def test_09_nothing_is_stored_without_a_yes_in_time(t: Talk) -> None:
    for text, wait in (("nein", 0), ("Was weißt du?", 0), ("ja", 601)):
        confirm.gather(t.conn, M1, Gathered("thoughts", ("Turnbeutel",)), NOW + t.now)
        t.wait(wait)
        reply = t.say(text)
        assert rows(t.conn, "thought") == [] and not confirm.gathers(t.conn, M1), text
        if text != "ja":
            assert "Davon ist nichts festgehalten." in reply
        else:
            assert "mehr als 10 Minuten her" in reply
    confirm.gather(t.conn, M1, Gathered("thoughts", ("Turnbeutel",)), NOW + t.now)
    t.wait(500)
    t.say("ja")
    assert len(rows(t.conn, "thought")) == 1


def test_10_what_changed_before_the_yes_is_left_alone_and_named(t: Talk) -> None:
    number = mine(t.conn, step(), step("Kerzen"), step("Leim"))
    first, second, _ = steps_of(t.conn, number)
    confirm.gather(t.conn, M1, Gathered("later", (put_off(first), put_off(second))), NOW)
    memory.change_step(t.conn, M2, first.id or 0, "done", NOW)
    assert f"Nicht angefasst, weil es sich inzwischen geändert hat: {first.id}." in t.say("ja")
    assert [one.due_on for one in steps_of(t.conn, number)] == [first.due_on, d("02-08"), first.due_on]


SPOILS: dict[str, Callable[[sqlite3.Connection, int, int], object]] = {
    "owner": lambda c, n, s: memory.change_step(c, M1, s, "assign", NOW, owner="both"),
    "fixed": lambda c, n, s: c.execute("UPDATE step SET due_fixed = 1 WHERE id = ?", (s,)),
    "day": lambda c, n, s: c.execute("UPDATE step SET due_on = '2027-02-02' WHERE id = ?", (s,)),
    "target": lambda c, n, s: c.execute("UPDATE plan SET target_on = '2027-02-12' WHERE entry_id = ?", (n,)),
    "receiver": lambda c, n, s: c.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,)),
}


@pytest.mark.parametrize("what", SPOILS)
def test_10b_every_condition_of_an_offer_is_looked_at_again(w: World, what: str) -> None:
    number = mine(w.conn)
    first, second = steps_of(w.conn, number)
    fine = steps_of(w.conn, mine(w.conn))[0]
    done = yes(
        w.conn,
        Journey(d("02-01"), d("02-05"), (put_off(second),), (give(first), give(fine))),
        "away",
        before=lambda: SPOILS[what](w.conn, number, first.id or 0),
    )
    assert first.id in done.left
    assert dict(done.offered) == ({} if what == "receiver" else {fine.id: M2})
    assert (second.id in done.left) is (what == "target")  # its own condition: the day of the plan
    assert len(keep.absences(w.conn, M2, d("02-01"), d("02-01"))) == 1  # the journey itself always counts


def test_10b_a_deadline_is_never_put_off_and_nothing_goes_behind_the_day_of_the_plan(w: World) -> None:
    number = mine(w.conn, step(due_fixed=True), step("Kerzen"), step("Leim"))
    first, second, third = steps_of(w.conn, number)
    done = yes(w.conn, (put_off(first), put_off(second, "02-12"), put_off(third, "02-11")), "later")
    assert done.left == (first.id, second.id) and done.moved == ((third.id, d("02-11")),)  # on the day itself: yes
    assert steps_of(w.conn, number)[:2] == (first, second)


def test_10b_nobody_gets_a_step_for_a_day_on_which_they_are_away(w: World) -> None:
    one, other = steps_of(w.conn, mine(w.conn, step(due_on=d("02-02")), step("Kerzen", due_on=d("02-04"))))

    def leaves() -> None:  # after the question was asked
        w.conn.execute(
            "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (900, ?, '2027-02-03', '2027-02-04')", (M2,)
        )

    done = yes(w.conn, Journey(d("02-01"), d("02-05"), (), (give(one), give(other))), "away", before=leaves)
    assert (done.offered, done.left) == (((one.id, M2),), (other.id,))


def test_10b_a_private_step_is_never_offered_whatever_the_list_says(w: World) -> None:
    [one, _] = steps_of(w.conn, mine(w.conn, private=True))
    assert away(w.conn, gives=(give(one),)).left == (one.id,)
    assert rows(w.conn, "step_offer") == []


def test_10b_a_day_somebody_else_has_filled_stays(w: World) -> None:
    number = closed(w.conn, who=None)
    asked = Care((), (Covering(number, d("05-07"), "Oma", None), Covering(number, d("05-10"), "Oma", None)))

    def jonas() -> None:
        yes(w.conn, Care((), (Covering(number, d("05-07"), "Opa", None),)), "care", member=M2)

    done = yes(w.conn, asked, "care", before=jonas)
    assert (done.days, done.left) == ((d("05-10"),), (d("05-07"),))
    assert [one.who for one in keep.closures(w.conn, M1, TODAY)[0].covers] == ["Opa", "Oma"]


def test_10_an_offer_ends_with_everything_that_happens_to_the_step(w: World) -> None:
    number = mine(w.conn, *(step(f"Sache {n}") for n in range(6)))
    steps = steps_of(w.conn, number)
    ids = [one.id or 0 for one in steps]
    trip = away(w.conn, gives=tuple(map(give, steps))).numbers[0]
    second = yes(w.conn, Journey(d("02-20"), d("02-21"), (), ()), "away").numbers[0]
    assert yes(w.conn, Gone("absence", second), "forget").ended == ()  # no offer was made because of that one
    assert sorted(keep.offers(w.conn, M2, TODAY)) == ids
    assert sorted(keep.offers(w.conn, M2, d("02-05"))) == ids  # its last day
    assert keep.offers(w.conn, M2, d("02-06")) == {}  # the journey is over
    memory.change_step(w.conn, M2, ids[0], "assign", NOW, owner="member", assignee=M2)
    memory.change_step(w.conn, M1, ids[1], "done", NOW)
    memory.change_step(w.conn, M1, ids[2], "drop", NOW)
    memory.change_step(w.conn, M1, ids[3], "move", NOW, due_on=d("02-03"))
    moved = yes(w.conn, (put_off(steps[4]),), "later")
    assert moved.ended == ((ids[4], M2),) and sorted(keep.offers(w.conn, M2, TODAY)) == [ids[5]]
    gone = yes(w.conn, Gone("absence", trip), "forget", member=M2)
    assert gone.ended == ((ids[5], M2),) and rows(w.conn, "step_offer") == []


def test_11_the_question_survives_a_restart(w: World) -> None:
    number = mine(w.conn)
    first, second = steps_of(w.conn, number)
    content = Journey(d("02-01"), d("02-05"), (put_off(first),), (give(second),))
    confirm.gather(w.conn, M1, Gathered("away", content), NOW)
    w.conn.close()
    w.conn = store.open_store(w.path)
    asked = memory.waiting_question(w.conn, M1)
    assert asked is not None and asked.gathered == Gathered("away", content)
    done = confirm.answer(w.conn, M1, "ja", NOW + 1).done
    assert done is not None and (done.moved, done.offered) == (((first.id, d("02-08")),), ((second.id, M2),))


def test_12_there_is_never_a_second_question(w: World) -> None:
    number = add(w.conn, stock())
    confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    confirm.gather(w.conn, M1, Gathered("thoughts", ("Turnbeutel",)), NOW)
    assert rows(w.conn, "question") == [] and len(rows(w.conn, "gathered")) == 1
    confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    assert rows(w.conn, "gathered") == [] and len(rows(w.conn, "question")) == 1
    assert confirm.answer(w.conn, M1, "ja", NOW).outcome == "activated" and rows(w.conn, "thought") == []


@pytest.mark.parametrize(
    ("kind", "content"),
    [
        ("thoughts", ()),
        ("thoughts", ("x" * 201,)),
        ("thoughts", Gone("thought", 1)),
        ("later", ("Turnbeutel",)),
        ("care", Care((Closing("Kita", (Section(d("05-07"), d("05-07"), "x" * 61),)),), ())),
        ("care", Care((Closing("Kita", (Section(d("05-08"), d("05-07"), None),)),), ())),
        ("away", Journey(d("02-05"), d("02-04"), (), ())),
        ("forget", None),
    ],
)
def test_12_a_question_whose_content_does_not_fit_is_not_noted(w: World, kind: Any, content: Any) -> None:
    before = dump(w.conn)
    assert confirm.gather(w.conn, M1, Gathered(kind, content), NOW) is False
    assert dump(w.conn) == before


# ---- 0-16: answered questions ------------------------------------------------------------------------------------

ASKED = ("Wer geht mit?", "Wo essen wir?", "Wo parken wir?")


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    yield from family_store(tmp_path)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


def show(**more: Any) -> memory.Plan:
    return plan("Theater", target_on=d("02-20"), occasion="Theater", **more)


def settle(*which: str, **more: Any) -> Any:
    def reply(sent: Any) -> dict[str, Any]:
        found = [n for n, text in enumerate(sent.texts, 1) if text in which]
        assert len(found) == len(which)
        return answer(**({"schritte": [], "fragen": [], "geklaert": found} | more))

    return reply


def refine(conn: sqlite3.Connection, number: int, *said: str, by: int = M1) -> thinking.Result:
    return thinking.refine(conn, DOOR, number, said, (), asked_by=by, now=NOW)


def left(conn: sqlite3.Connection, number: int, viewer: Any = M1, today: date = TODAY) -> str:
    return "".join(letter for letter, _ in thinking.open_questions(conn, viewer, number, today))


@pytest.mark.parametrize("steps", [[], [new_step("Taxi rufen", "2027-02-12")]])
def test_16_an_answered_question_goes_and_the_others_keep_their_letter(
    conn: sqlite3.Connection, fake: Fake, steps: list[Any]
) -> None:
    number = active(conn, show(questions=ASKED))
    fake.answers = [settle(ASKED[1], schritte=steps)]
    assert refine(conn, number, "Beim Griechen.").cause == (None if steps else "nothing")
    assert left(conn, number) == "ac" and memory.settled(conn, M2, number) == {1}


def test_16_also_in_something_that_extends_the_plan(conn: sqlite3.Connection, fake: Fake) -> None:
    number = active(conn, show())
    extension = active(conn, show(questions=ASKED))
    memory.set_marker(conn, f"extends-{extension}", str(number))
    fake.answers = [settle(ASKED[0])]
    refine(conn, number, "Zu dritt.")
    assert left(conn, extension) == "bc"


def test_16_a_run_that_fails_settles_nothing(conn: sqlite3.Connection, fake: Fake) -> None:
    number = active(conn, show(questions=ASKED))
    before = dump(conn)
    fake.answers = ["timeout"]
    assert refine(conn, number, "Zu dritt.").cause == "timeout"
    assert dump(conn) == before and left(conn, number) == "abc"


@pytest.mark.parametrize(
    ("said", "is_told"),
    [
        ("Beim Griechen, da bekommt Erika ihr Geschenk.", False),
        ("Beim Griechen.", True),
        ("Am 12.02. schaue ich nach.", False),  # nobody has said whether the day is about a present
    ],
)
def test_16b_an_answer_about_a_present_leaves_no_sign(
    conn: sqlite3.Connection, fake: Fake, said: str, is_told: bool
) -> None:
    number = active(conn, show(questions=ASKED))
    shown = [chat_plans._show(conn, m, number, NOW) for m in (M1, M2)]
    fake.answers = [settle(ASKED[1])]
    assert refine(conn, number, said, by=M2).settled == 1  # the writer reads the same as always
    assert left(conn, number) == left(conn, number, M2) == ("ac" if is_told else "abc")
    assert (chat_plans._show(conn, M1, number, NOW) == shown[0]) is not is_told
    assert (f"{said} (nur für dich)" in chat_plans._show(conn, M2, number, NOW)) is not is_told


@pytest.mark.parametrize("said", ["Beim Griechen. Überraschung für Erika.", "Beim Griechen."])
def test_16b_nor_if_a_private_plan_comes_from_it(conn: sqlite3.Connection, fake: Fake, said: str) -> None:
    link(conn, "Erika Muster", "Jonas Muster")
    number = active(conn, show(questions=ASKED))

    def reply(sent: Any) -> dict[str, Any]:
        found = [sent.texts.index(ASKED[1]) + 1]
        return all_for_erika(sent, new_step("Ring holen", "2027-02-03"), titel="Theater", fragen=[], geklaert=found)

    fake.answers = [reply]
    result = refine(conn, number, said, by=M2)
    assert result.settled == 1 and len(result.private) == 1
    assert left(conn, number) == left(conn, number, M2) == "abc"


@pytest.mark.parametrize("extends", [False, True])
def test_16b_nor_while_it_is_a_proposal(conn: sqlite3.Connection, fake: Fake, extends: bool) -> None:
    number = add(conn, show(questions=ASKED))
    if extends:
        memory.set_marker(conn, f"extends-{number}", str(active(conn, show())))
    before = chat_plans.plan_text(conn, M1, number, NOW)
    fake.answers = [settle(ASKED[1]), settle(ASKED[1])]
    refine(conn, number, "Beim Griechen, da bekommt Erika ihr Geschenk.", by=M2)
    assert chat_plans.plan_text(conn, M1, number, NOW) == before is not None
    [[mine]] = keep.answers(conn, M2).values()  # only who has written it reads it
    assert (mine.is_own, keep.answers(conn, M1)) == (True, {})
    refine(conn, number, "Beim Griechen.", by=M2)
    assert chat_plans.plan_text(conn, M1, number, NOW) is None  # a new number, without the question


def test_16b_nor_if_an_addition_that_waits_is_about_a_present(conn: sqlite3.Connection, fake: Fake) -> None:
    number = active(conn, show(questions=ASKED))
    present = show(steps=(step("Geschenk für Erika kaufen"),))
    waits = add(conn, present, by=M2, private=True)
    memory.set_marker(conn, f"extends-{waits}", str(number))
    memory.set_marker(conn, f"guessed-{waits}", memory.WAITS)
    fake.answers = [settle(ASKED[1])]
    assert refine(conn, waits, "Beim Griechen.", by=M2).settled == 1
    assert left(conn, number) == "abc"


def test_16b_what_is_settled_in_a_private_plan_is_for_its_writer(conn: sqlite3.Connection) -> None:
    number = active(conn, show(questions=ASKED), private=True)
    memory.settle_questions(conn, M1, [number], [ASKED[0]])
    assert (memory.settled(conn, M1, number), memory.settled(conn, M2, number)) == ({0}, frozenset())


def test_16c_the_question_about_a_day_goes_with_a_step_or_with_the_day(conn: sqlite3.Connection) -> None:
    question = f"{thinking.NOT_PLANNED}{thinking.day_text(d('02-12'))}. Was ist an diesem Tag zu tun?"
    number = active(conn, show(questions=(question, ASKED[0])))
    assert left(conn, number) == "ab" and left(conn, number, today=d("02-13")) == "b"
    secret = active(conn, show(steps=(step("Taxi rufen", due_on=d("02-12")),)), by=M2, private=True)
    memory.set_marker(conn, f"extends-{secret}", str(number))
    assert left(conn, number) == "ab" and left(conn, number, M2) == "b"  # only Jonas sees that step
    shared = active(conn, show(steps=(step("Taxi rufen", due_on=d("02-12")),)))
    memory.set_marker(conn, f"extends-{shared}", str(number))
    assert left(conn, number) == "b"


# ---- 0-17, 0-19, 0-21, 0-22, 0-24, 0-25 --------------------------------------------------------------------------


def test_17_the_new_marks_move_along_and_go(w: World) -> None:
    number = active(w.conn, stock())
    other = active(w.conn, stock("Mehl"))
    for one in (number, other):
        memory.set_marker(w.conn, f"rule-{one}", "1")
        memory.set_marker(w.conn, f"quiet-{M1}-{one}", "1")
    new = change(w.conn, number, stock(amount=5))
    marks = "SELECT key FROM app_meta WHERE key GLOB 'rule-*' OR key GLOB 'quiet-*' ORDER BY key"
    both = {f"rule-{other}", f"quiet-{M1}-{other}"}
    assert {key for (key,) in w.conn.execute(marks)} == both | {f"rule-{new}", f"quiet-{M1}-{new}"}
    memory.forget(w.conn, M1, entry_id=new)
    assert {key for (key,) in w.conn.execute(marks)} == both


def test_19_a_backup_holds_the_new_tables(w: World, tmp_path: Path) -> None:
    number = mine(w.conn)
    first, second = steps_of(w.conn, number)
    away(w.conn, moves=(put_off(first),), gives=(give(second),))
    think(w.conn, "Turnbeutel")
    closed(w.conn)
    keep.told(w.conn, M1, [keep.thoughts(w.conn, M1)[0].number], TODAY)
    copy = sqlite3.connect(tmp_path / "copy.db", autocommit=True)
    w.conn.backup(copy)  # what `moss.backup` puts into the file, see `test_backup.py`
    for table in ("step_event", "thought", "thought_told", "absence", "step_offer", "closure", "cover"):
        assert rows(copy, table) == rows(w.conn, table) != []
    copy.close()


def test_21_no_number_twice_also_after_the_highest_is_forgotten(w: World) -> None:
    given: list[int] = []

    def new() -> None:
        entry = mine(w.conn)
        given.extend([entry, *(one.id or 0 for one in steps_of(w.conn, entry))])
        given.extend([think(w.conn, "Eins")[0], away(w.conn).numbers[0], closed(w.conn)])

    new()
    yes(w.conn, Gone("closure", given[-1]), "forget")
    given.append(think(w.conn, "Zwei")[0])
    yes(w.conn, Gone("thought", given[-1]), "forget")
    given.append(away(w.conn).numbers[0])
    yes(w.conn, Gone("absence", given[-1]), "forget")
    new()
    memory.forget(w.conn, M1, entry_id=given[-6])
    new()
    assert given == sorted(set(given))


def test_22_the_open_question_holds_no_title_and_loses_its_content_after_ten_minutes(t: Talk) -> None:
    number = active(t.conn, plan("Quastenflosser", steps=(step("Quastenflosser malen"), step("Leim"))))
    first = steps_of(t.conn, number)[0]
    confirm.gather(t.conn, M2, Gathered("later", (put_off(first),)), NOW)
    t.say(f"Vergiss {number}")
    t.say("ja")
    assert not in_file(t.w, "Quastenflosser") and confirm.gathers(t.conn, M2)
    confirm.gather(t.conn, M2, Gathered("thoughts", ("Turnbeutel",)), NOW)
    memory.clear_gathered(t.conn, NOW)
    assert rows(t.conn, "gathered")[0][3] is not None
    memory.clear_gathered(t.conn, NOW + 1)
    assert rows(t.conn, "gathered") == [(M2, "thoughts", NOW, None)]
    t.wait(700)
    assert "mehr als 10 Minuten her" in t.say("ja", member=M2) and rows(t.conn, "thought") == []


def test_24_a_question_with_steht_is_no_answer_to_a_proposal() -> None:
    for asked in ("was steht morgen an", "was habe ich morgen", "was hatten wir gestern", "was stand gestern an"):
        assert chat_plans._ASKS.match(asked) and chat_plans._ASKS.match(f"und {asked}"), asked
    for asked in ("was liegt morgen an", "wo liegt das", "wieviel futter ist da", "und wann ist das"):
        assert chat_plans._ASKS.match(asked), asked
    for told in ("zu hause", "und zu hause", "und die oma", "was mama liegt"):
        assert not chat_plans._ASKS.match(told), told


def test_25_rather_not_is_no_answer_to_a_plan(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    number = add(t.conn, plan(questions=("Wer kommt?",)))
    t.say(f"zeig {number}")
    assert chat_plans.in_talk(M1, NOW + t.now)

    def claim(conn: Any, member_id: int, text: str, now: int, *rest: Any) -> str | None:
        if text != "Kopf leeren":
            return None
        confirm.gather(conn, member_id, Gathered("thoughts", ("Turnbeutel",)), now)
        return "Festhalten?"

    monkeypatch.setattr(chat_head, "claim", claim)
    assert t.say("Kopf leeren") == "Festhalten?"
    assert not chat_plans.in_talk(M1, NOW + t.now)
    said = t.say("lieber nicht")
    assert "Davon ist nichts festgehalten." in said and "Notiert" not in said


# ---- the rule a parent tells, the calendar, and what must not show -----------------------------------------------


def test_a_rule_is_asked_about_and_is_one_after_the_yes(t: Talk) -> None:
    said = chat_facts.tell_rule(t.conn, M1, "Zu Geburtstagen schenken wir ein Buch", NOW)
    assert said == (
        "Eure neue Regel: „Zu Geburtstagen schenken wir ein Buch“. Ich halte mich beim Planen daran, "
        "ihr könnt sie beide schon jetzt lesen. Richtig? Antworte ja oder nein."
    )
    [number] = memory.rules(t.conn, M2)
    t.say("ja")
    assert memory.rules(t.conn, M2) == {number} and rows(t.conn, "question") == []
    before = memory.entry(t.conn, M1, number)
    known = chat_facts.tell_rule(t.conn, M2, "Zu Geburtstagen schenken wir ein Buch", NOW + 9)
    assert known == "Das weiß ich schon. Ab jetzt gilt es als eure Regel."
    assert memory.entry(t.conn, M1, number) == before


def test_a_rule_without_a_text_asks_for_the_rule(t: Talk) -> None:
    for text in ("", "…", "x" * 201):
        said = chat_facts.tell_rule(t.conn, M1, text, NOW)
        assert said == "Wie heißt eure Regel? Schreib einen Satz bis 200 Zeichen dahinter: Regel: …"
    assert rows(t.conn, "entry") == []


def test_the_read_period_is_the_narrowest_of_the_calendars_this_person_sees(w: World) -> None:
    assert briefing.calendar_state(w.conn, M1) is None
    read = ((1, "familie", None, NOW, 548), (2, "anna", M1, NOW - 9 * DAY, 548), (3, "arbeit", M1, None, None))
    for row in read:
        w.conn.execute("INSERT INTO calendar VALUES (?, ?, ?, ?, NULL, ?)", row)
    hers, his = briefing.calendar_state(w.conn, M1), briefing.calendar_state(w.conn, M2)
    assert hers is not None and his is not None
    assert (his.first, his.last, his.read_on) == (date(2026, 7, 16), date(2028, 7, 16), TODAY)
    assert (hers.first, hers.last, hers.read_on) == (date(2026, 7, 16), date(2028, 7, 7), d("01-06"))
    w.conn.execute("UPDATE calendar SET days_ahead = NULL WHERE id = 1")  # read before the upgrade: eight weeks
    states = [briefing.calendar_state(w.conn, m) for m in (M1, M2)]
    assert [one and (one.last, one.read_on) for one in states] == [(d("03-12"), d("01-06")), (d("03-12"), TODAY)]


def test_thoughts_are_counted_for_each_reader_and_start_again(w: World) -> None:
    [number] = think(w.conn, "Turnbeutel")
    keep.told(w.conn, M2, [number], TODAY)  # not his to read
    assert keep.share_thought(w.conn, M1, number) and not keep.share_thought(w.conn, M1, number)
    for day in (TODAY, TODAY, d("01-22")):
        keep.told(w.conn, M1, [number], day)
    keep.told(w.conn, M2, [number], TODAY)
    assert [keep.thoughts(w.conn, m)[0].told for m in (M1, M2)] == [2, 1]
    assert keep.keep_thought(w.conn, M2, number, d("10-01"))
    [one] = keep.thoughts(w.conn, M1)
    assert (one.told, one.month, one.is_own, one.is_shared) == (0, d("10-01"), True, True)


def test_the_note_is_the_travellers_and_is_told_anew(w: World) -> None:
    [number] = away(w.conn).numbers
    keep.absence_told(w.conn, M1, [number], TODAY)  # she knows it herself
    assert not keep.absences(w.conn, M2, TODAY, d("12-31"))[0].is_told
    keep.absence_told(w.conn, M2, [number], TODAY)
    assert keep.absences(w.conn, M2, TODAY, d("12-31"))[0].is_told
    assert not keep.set_absence_note(w.conn, M2, number, "Blumen") and keep.set_absence_note(w.conn, M1, number, "Post")
    [one] = keep.absences(w.conn, M2, TODAY, d("12-31"))
    assert (one.note, one.is_told) == ("Post", False)


def test_no_type_shows_its_content_and_nothing_logs(w: World) -> None:
    think(w.conn, "Quastenflosser")
    a_journey(w.conn)
    closed(w.conn, "Quastenflosser", "Quastenflosser")
    shown = [
        *keep.thoughts(w.conn, M1),
        *keep.absences(w.conn, M1, TODAY, d("12-31")),
        *keep.closures(w.conn, M1, TODAY),
    ]
    done = yes(w.conn, ("Quastenflosser",), "thoughts")
    shown += [done, *shown[-1].covers, confirm.Answer("carried_out", None, done=done)]
    assert len(shown) == 7
    assert "Quastenflosser" not in repr(shown)
    source = Path(keep.__file__).read_text(encoding="utf-8")
    kinds = [n for n in ast.parse(source).body if isinstance(n, ast.ClassDef)]
    assert len(kinds) == 17 and all("repr=False" in ast.unparse(n.decorator_list[0]) for n in kinds)
    assert "logging" not in source


def test_word_and_fact_are_still_forgotten_as_before(t: Talk) -> None:
    number = active(t.conn, Word("Halma"), private=True)
    active(t.conn, Fact("animal", "Filou"))
    t.say("Vergiss Filou")
    assert t.say("ja").startswith("Vergessen.")
    assert memory.entry(t.conn, M1, number) is None
