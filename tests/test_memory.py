"""Part V3: proposing, replacing and reading entries (rows T10, T17, T19, T20, T22 to T25, T27)."""

import inspect
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import DAY, SAMPLES, TODAY, active, add, dump, person, plan, rhythm, set_status, shoes, step, stock

from moss import memory
from moss.memory import SHARED, EntryError, Fact, Word
from moss.scheduler import TZ


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def refused(w: World, content: Any, **options: Any) -> None:
    """The fixed error without content, and not one row changed."""
    before = dump(w.conn)
    with pytest.raises(EntryError) as info:
        add(w.conn, content, **options)
    assert str(info.value) == "entry invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    assert dump(w.conn) == before
    assert w.conn.in_transaction is False


# T19: each kind, complete, and what is refused


@pytest.mark.parametrize("kind", list(SAMPLES))
def test_t19_a_complete_entry_is_stored_as_a_proposal(w: World, kind: str) -> None:
    number = add(w.conn, SAMPLES[kind], health=True)
    got = memory.entry(w.conn, M1, number)
    assert got is not None
    assert (got.id, got.kind, got.status, got.created_by) == (number, kind, "proposed", M1)
    assert (got.private, got.health, got.created_at, got.replaces) == (False, True, NOW, None)
    assert (got.asked_again_at, got.decided_by, got.decided_at, got.finished_at) == (None, None, None, None)
    if kind == "plan":
        assert [s.id for s in got.content.steps] == [number + 1, number + 2]
        got = replace(got, content=replace(got.content, steps=tuple(replace(s, id=None) for s in got.content.steps)))
    assert got.content == SAMPLES[kind]
    assert w.conn.in_transaction is False


FULL = [
    plan(
        "x" * 100,
        kind="season",
        occasion="y" * 100,
        end_on=date(2027, 2, 11),
        target_fixed=False,
        origin="outlook",
        steps=tuple(step("s" * 200, owner="both", due_fixed=True) for _ in range(20)),
        questions=("Geschenk besorgt?",) * 15,
        note="n" * 500,
    ),
    plan(steps=(step(owner="member", member_id=M2),)),
    plan(questions=("q" * 500, "q" * 500, "q" * 500, "q" * 500, "q" * 500, "q" * 495)),  # 2995 + 5 line ends
    rhythm("x" * 100, every=24, unit="month", lead_days=0, at=None),
    stock("x" * 100, amount=0),
    person("x" * 100, nicknames=("n" * 100, "n" * 100, "n" * 100, "n" * 100, "n" * 96)),  # 496 + 4 line ends
    person(role="other", nicknames=(), born_on=None),
    shoes(),
    person(foot_length_mm=160, measured_on=TODAY),
    Fact("animal", "Mimi"),
    Fact("practice", "Praxis Muster"),
    Fact("circumstance", "x" * 200),
    Word("x" * 100),
]


@pytest.mark.parametrize("content", FULL)
def test_t19_the_limits_are_reached(w: World, content: Any) -> None:
    got = memory.entry(w.conn, M1, add(w.conn, content))
    assert got is not None
    back = got.content
    if isinstance(back, memory.Plan):
        back = replace(back, steps=tuple(replace(s, id=None) for s in back.steps))
    assert back == content


HIDDEN = "Lat\u200berne"
BAD = [
    *[plan(t) for t in ("", " x", "x" * 101, HIDDEN, "a\nb", None, 5)],
    *[plan(occasion=t) for t in ("", "x" * 101, HIDDEN)],
    plan(kind="party"),
    plan(origin="claude"),
    plan(target_on="2027-02-30"),
    plan(target_on=None),
    plan(target_on=datetime(2027, 2, 11, 10, 0)),
    plan(end_on="2027-02-30"),
    plan(end_on=date(2027, 2, 10)),
    plan(target_fixed=None),
    plan(steps=()),
    plan(steps=(step(),) * 21),
    *[plan(steps=(step(t),)) for t in ("", "x" * 201, HIDDEN)],
    plan(steps=(step(due_on="2027-02-30"),)),
    plan(steps=(step(due_on=None),)),
    plan(steps=(step(due_fixed=None),)),
    plan(steps=(step(status="done"),)),
    plan(steps=(step(owner="nobody"),)),
    plan(steps=(step(owner="member"),)),
    plan(steps=(step(owner="open", member_id=M1),)),
    plan(steps=(step(owner="member", member_id=999),)),
    plan(questions=("Frage?",) * 16),
    plan(questions=("q" * 500, "q" * 500, "q" * 500, "q" * 500, "q" * 500, "q" * 496)),
    plan(questions=("",)),
    plan(questions=("a\nb",)),
    plan(note="n" * 501),
    plan(note=HIDDEN),
    plan(about=999),
    rhythm(""),
    rhythm("x" * 101),
    rhythm(first_on="2027-02-30"),
    rhythm(every=0),
    rhythm(unit="day"),
    rhythm(lead_days=-1),
    *[rhythm(at=v) for v in ("19:00", "24:00")],
    rhythm(at=time(19, 0, 30)),
    stock(HIDDEN),
    stock(amount=-1),
    stock(amount=2**63),
    stock(per_day=0),
    stock(counted_on=None),
    person("x" * 101),
    person(HIDDEN),
    person(role=None),
    person(nicknames=("n" * 100, "n" * 100, "n" * 100, "n" * 100, "n" * 97)),
    person(nicknames=("a\nb",)),
    person(nicknames=("",)),
    person(shoe_size=26),
    person(measured_on=TODAY),
    Fact("animal", "Mimi", role="child"),
    Fact("circumstance", "x" * 201),
    Fact("circumstance", "Oma Muster springt ein", ("Leni",)),
    Fact("thing", "Mimi"),
    Word("x" * 101),
    Word(""),
    Word("x", source_entry=999),
    Word("x", source_reminder=999),
]
LONE = "\ud800"  # half of a surrogate pair: no valid text, and SQLite cannot store it
BAD_TYPES = [
    *[None, 5, "Laternenfest", {"title": "x"}, [plan()], plan],
    *[plan(kind=k) for k in (LONE, {"a": 1}, ["occasion"], None, b"mail")],
    *[plan(origin=o) for o in (LONE, 1)],
    *[plan(title=t) for t in (LONE, b"Fest", ["Fest"])],
    *[plan(target_fixed=v) for v in (1, "ja", 0.0)],
    *[plan(about=v) for v in ("1", 1.0, True, 2**70)],
    *[plan(questions=v) for v in (None, "Geschenk?", ["Geschenk?"], (5,), (None,))],
    *[plan(steps=v) for v in (None, "ab", [step()], ({"text": "x"},), (None,), ("Laterne",))],
    *[plan(steps=(step(**{k: v}),)) for k, v in (("text", LONE), ("owner", LONE), ("owner", 1), ("member_id", "1"))],
    *[plan(steps=(step(**{k: v}),)) for k, v in (("due_fixed", 1), ("due_on", 5), ("status", LONE), ("id", "1"))],
    *[rhythm(unit=v) for v in (LONE, 1)],
    *[rhythm(every=v) for v in ("1", 1.0, True, None)],
    rhythm(at=1900),
    *[stock(amount=v) for v in ("5", 5.0, True, {})],
    *[person(nicknames=v) for v in ("Mimi", None, ["Mimi"], (b"Mimi",))],
    *[person(role=v) for v in (LONE, {})],
    person(born_on="2022-05-01"),
    Fact(LONE, "Mimi"),
    Fact({}, "Mimi"),
    Word(LONE),
    Word(None),
    Word("x", source_entry="1"),
    Word("x", source_reminder={}),
]


@pytest.mark.parametrize("content", BAD)
def test_t19_everything_else_is_refused_and_nothing_is_stored(w: World, content: Any) -> None:
    refused(w, content)


@pytest.mark.parametrize("content", BAD_TYPES, ids=range(len(BAD_TYPES)))
def test_t19_a_wrong_type_is_refused_like_a_wrong_value(w: World, content: Any) -> None:
    refused(w, content)
    old = add(w.conn, person())
    before = dump(w.conn)
    with pytest.raises(EntryError):
        memory.propose_change(w.conn, M1, old, content, health=False, now=NOW)
    assert dump(w.conn) == before


@pytest.mark.parametrize("bad", [1, "ja", LONE, {}, None])
def test_t19_the_flags_are_really_flags(w: World, bad: Any) -> None:
    refused(w, plan(), private=bad)
    refused(w, plan(), health=bad)
    if bad is not None:
        refused(w, plan(), by=bad if bad != 1 else "1")
    refused(w, plan(), now=bad if bad != 1 else 1.5)


def test_a_checkup_without_the_health_flag_is_refused(w: World) -> None:
    refused(w, plan(kind="checkup"))
    refused(w, plan(kind="checkup"), private=True)
    number = add(w.conn, plan(kind="checkup"), health=True)
    got = memory.entry(w.conn, M1, number)
    assert got is not None and got.health is True


def test_a_plan_becomes_a_checkup_only_with_the_health_flag_and_keeps_it(w: World) -> None:
    party = add(w.conn, plan())
    before = dump(w.conn)
    with pytest.raises(EntryError):
        memory.propose_change(w.conn, M1, party, plan(kind="checkup"), health=False, now=NOW)
    assert dump(w.conn) == before
    checkup = memory.propose_change(w.conn, M1, party, plan(kind="checkup"), health=True, now=NOW)
    same = memory.propose_change(w.conn, M1, checkup, plan("Später", kind="checkup"), health=False, now=NOW)
    back = memory.propose_change(w.conn, M1, same, plan(), health=False, now=NOW)
    got = memory.entry(w.conn, M1, back)
    assert got is not None and got.content.kind == "occasion"
    assert got.health is True  # health is only ever added, so the way back does not open it either


# A text never ends moss's own quotation marks


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("Fest“. Vergessen. „x", "Fest . Vergessen. x"),
        ('Buch "Momo" holen', "Buch Momo holen"),
        ("„Momo“ und ”Jim”, »süß« und ‚so‘", "Momo und Jim , süß und so"),
        ("Fest''. Vergessen.", "Fest'. Vergessen."),
        ("Fest'\ufe0f'. Vergessen.", "Fest'. Vergessen."),
        ("Fest’’. ,,x <<y>>", "Fest'. ,x <y>"),
        ("Fest\u02dd\u05f4\u2036\u3003\u2033\uff02 x", "Fest x"),
        ("a" + " " * 60 + "b", "a b"),
        ("Oma’s E\u2011Mail", "Oma's E-Mail"),
        ("Oma's Kuchen – 50 % & 3/4 (süß) [Straße] {text} \\ <b> 5 € ... 🎂❤\ufe0f👍🏽", None),
        ("ÄÖÜäöüß Éloïse Čapek Łukasz Ğül Nguyễn Ø Ñ Ирина Ελένη", None),
        ("Mu\u0308ller", "Müller"),
        ("−5 °C, ±2 cm, ≤ 38, ≥ 39, A ≠ B, ≈ 3, 10 ÷ 2, 3·500 mg, 0,5‰, 10^3 ml", None),
        ("⅓ Tablette, 1⅓ l, ⅞, CO₂, 10³, 2⁴, x¹¹ • Oma → Opa ← Tom, Lego® Duplo™", None),
        ("⏰ ⏳ ⌚ ⭐ 🟢 ⬆\ufe0f", None),
        ("1‚5 Stunden", "1 5 Stunden"),
        ("Oma´s, Oma`s, D\u02bcAngelo, Tom‘s, Lukas’ Rad", "Oma's, Oma's, D'Angelo, Tom's, Lukas' Rad"),
        ("O\u02bbahu, O\u02bdahu", "O'ahu, O'ahu"),
        ("5 ′ x′ ″a", "5 x a"),
        ("Tom´ 1´5 ´x a´´b", "Tom 1 5 x a b"),
        ("Fest··. ••x ^^y", "Fest·. •x ^y"),
        ("1\ufe0f\u20e3 x", "1 x"),
    ],
)
def test_a_text_is_stored_without_marks_that_end_a_quotation(w: World, given: str, kept: str | None) -> None:
    kept = given if kept is None else kept  # None: stays as typed
    every_text = plan(given, occasion=given, steps=(step(given),), questions=(given,), note=given)
    contents = [every_text, rhythm(given), stock(given), person(given, nicknames=(given,)), Word(given)]
    contents.append(Fact("circumstance", given))
    expected = [
        plan(kept, occasion=kept, steps=(step(kept),), questions=(kept,), note=kept),
        rhythm(kept),
        stock(kept),
        person(kept, nicknames=(kept,)),
        Word(kept),
        Fact("circumstance", kept),
    ]
    for content, wanted in zip(contents, expected, strict=True):
        got = memory.entry(w.conn, M1, add(w.conn, content))
        assert got is not None
        back = got.content
        if isinstance(back, memory.Plan):
            back = replace(back, steps=tuple(replace(s, id=None) for s in back.steps))
        assert back == wanted
        assert memory.label(back) == kept


@pytest.mark.parametrize("given", ["“", "„“", "日本", "\u05f4 \u05f4", "\ufe0f"])
def test_a_text_of_which_nothing_is_left_is_refused(w: World, given: str) -> None:
    refused(w, plan(given))


@pytest.mark.parametrize(
    "given", "５ ٣ Ⅳ ① ㉑ ⁄ ∞ √ ∙ ∶ ↑ ⁻ 五 ％ ℃ ㎏ № º Ｌ ₺ ¥ 日 ش ש ᐦ ꞌ \u02ee \u02ba \u02bb".split()
)
def test_a_text_with_a_value_that_cannot_be_kept_is_refused(w: World, given: str) -> None:
    refused(w, plan(f"Fest {given} x"))
    refused(w, plan(steps=(step(f"1{given}5"),)))


@pytest.mark.parametrize("given", ["5′", "5′ 3″", "3″ Rohr", "½″", "2‴", "5\u0301′"])
def test_a_prime_behind_a_number_is_a_unit_and_refuses_the_text(w: World, given: str) -> None:
    refused(w, plan(given))


def test_a_word_is_known_in_the_form_it_is_stored_in(w: World) -> None:
    add(w.conn, Word("Momo“"))
    assert memory.propose(w.conn, Word("momo“"), created_by=M1, private=False, health=False, now=NOW) is None
    assert memory.propose(w.conn, Word("momo"), created_by=M1, private=False, health=False, now=NOW) is None


def test_t19_the_flags_and_the_creator_are_mandatory(w: World) -> None:
    for missing in ("created_by", "private", "health", "now"):
        options: dict[str, Any] = {"created_by": M1, "private": False, "health": False, "now": NOW}
        del options[missing]
        with pytest.raises(TypeError):
            memory.propose(w.conn, plan(), **options)
    refused(w, plan(), private=None)
    refused(w, plan(), health=None)
    refused(w, plan(), private=True, by=None)
    refused(w, plan(), by=999)


@pytest.mark.parametrize("kind", ["rhythm", "stock", "fact"])
def test_t19_only_plans_and_words_can_be_private(w: World, kind: str) -> None:
    refused(w, SAMPLES[kind], private=True)


def test_a_plan_can_point_to_a_person_or_an_animal_only(w: World) -> None:
    lena, mimi = add(w.conn, person()), add(w.conn, Fact("animal", "Mimi"))
    place, other = add(w.conn, Fact("place", "Musterstadt")), add(w.conn, rhythm())
    for about in (lena, mimi):
        got = memory.entry(w.conn, M1, add(w.conn, plan(about=about)))
        assert got is not None and got.content.about == about
    refused(w, plan(about=place))
    refused(w, plan(about=other))


def test_a_proposal_of_moss_for_one_parent_is_private_whatever_its_origin(w: World) -> None:
    gift = add(w.conn, plan("Geschenk", origin="outlook"), by=M2, private=True)
    both = add(w.conn, plan("Winterschuhe", origin="outlook"), by=None)
    assert [e.id for e in memory.entries(w.conn, M2, "plan", "proposed")] == [gift, both]
    assert [e.id for e in memory.entries(w.conn, M1, "plan", "proposed")] == [both]


# T22: a private plan and who does a step


@pytest.mark.parametrize(
    ("owner", "member", "ok"),
    [("member", M2, False), ("both", None, False), ("member", M1, True), ("open", None, True)],
)
def test_t22_a_step_of_a_private_plan_never_goes_to_the_other(w: World, owner: Any, member: Any, ok: bool) -> None:
    content = plan(steps=(step(), step("Kerzen", owner=owner, member_id=member)))
    if ok:
        add(w.conn, content, private=True)
    else:
        refused(w, content, private=True)
    add(w.conn, content)  # the same steps in a shared plan are fine


def test_a_disabled_member_gets_no_step(w: World) -> None:
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    refused(w, plan(steps=(step(owner="member", member_id=M2),)))


# T23, T8 (first half): a change is a new proposal, and who made it and who sees it stays


def test_t23_the_owner_changes_a_private_proposal(w: World) -> None:
    old = add(w.conn, plan(), private=True, health=True)
    word = add(w.conn, Word("Halskette", source_entry=old), private=True)
    new = memory.propose_change(w.conn, M1, old, plan("Neu"), health=False, now=NOW + 5)
    assert new > word
    assert memory.entry(w.conn, M1, old) is None
    got = memory.entry(w.conn, M1, new)
    assert got is not None
    assert (got.private, got.created_by, got.health, got.status, got.content.title) == (
        True,
        M1,
        True,
        "proposed",
        "Neu",
    )
    assert memory.entry(w.conn, M2, new) is None
    kept = memory.entry(w.conn, M1, word)
    assert kept is not None and kept.content.source_entry == new
    assert w.conn.in_transaction is False


def test_t23_the_other_parent_cannot_and_it_reads_like_an_unknown_number(w: World) -> None:
    old = add(w.conn, plan(), private=True)
    before = dump(w.conn)
    for viewer, number in ((M2, old), (SHARED, old), (M2, 999)):
        with pytest.raises(EntryError, match="^entry invalid$"):
            memory.propose_change(w.conn, viewer, number, plan("Neu"), health=False, now=NOW)
    assert dump(w.conn) == before


def test_a_change_can_add_health_and_the_caller_has_no_word_on_the_rest(w: World) -> None:
    old = add(w.conn, plan())
    got = memory.entry(w.conn, M1, memory.propose_change(w.conn, M2, old, plan("Neu"), health=True, now=NOW))
    assert got is not None and (got.health, got.created_by) == (True, M1)
    assert not {"private", "created_by"} & set(inspect.signature(memory.propose_change).parameters)


def test_a_change_of_an_active_entry_leaves_it_alone_until_the_yes(w: World) -> None:
    old = active(w.conn, shoes(26))
    before = memory.entry(w.conn, M1, old)
    new = memory.propose_change(w.conn, SHARED, old, shoes(27), health=False, now=NOW)
    assert memory.entry(w.conn, M1, old) == before
    got = memory.entry(w.conn, M1, new)
    assert got is not None and (got.replaces, got.status) == (old, "proposed")
    # a change of the change still replaces the same entry
    third = memory.entry(w.conn, M1, memory.propose_change(w.conn, M2, new, shoes(28), health=False, now=NOW))
    assert third is not None and third.replaces == old
    assert memory.entry(w.conn, M1, new) is None


def test_t12b_what_cannot_be_replaced(w: World) -> None:
    targets = {
        "active plan": (active(w.conn, plan()), plan()),
        "other kind": (active(w.conn, person()), rhythm()),
        "rejected": (add(w.conn, plan("Nein")), plan()),
        "done": (add(w.conn, plan("Fertig")), plan()),
        "unknown": (999, person()),
        "private of the other": (add(w.conn, plan("Geschenk"), private=True, by=M2), plan()),
        "expired": (add(w.conn, person("Alt")), person()),
        "word": (active(w.conn, Word("Halskette")), Word("Kette")),
    }
    set_status(w.conn, targets["rejected"][0], "rejected")
    set_status(w.conn, targets["done"][0], "done")
    w.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW - 7 * DAY, targets["expired"][0]))
    before = dump(w.conn)
    for name, (target, content) in targets.items():
        with pytest.raises(EntryError):
            memory.propose_change(w.conn, M1, target, content, health=False, now=NOW)
        assert dump(w.conn) == before, name
    good = active(w.conn, person("Gut"))
    memory.propose_change(w.conn, M1, good, person("Besser"), health=False, now=NOW)  # positive control


FACTS = ("person", "animal", "place", "institution", "practice", "circumstance")


def fact(kind: str, name: str = "Muster") -> Fact:
    return Fact(kind, name, role="other" if kind == "person" else None)


@pytest.mark.parametrize("old_kind", FACTS)
@pytest.mark.parametrize("state", ["proposed", "active"])
def test_t12b_a_fact_is_replaced_only_by_the_same_kind_of_fact(w: World, old_kind: str, state: str) -> None:
    old = add(w.conn, fact(old_kind))
    about = add(w.conn, plan(about=old)) if old_kind in ("person", "animal") else None
    if state == "active":
        set_status(w.conn, old, "active")
    before = dump(w.conn)
    for kind in FACTS:
        if kind != old_kind:
            with pytest.raises(EntryError):
                memory.propose_change(w.conn, M1, old, fact(kind), health=False, now=NOW)
            assert dump(w.conn) == before
    new = memory.propose_change(w.conn, M1, old, fact(old_kind, "Neu"), health=False, now=NOW)
    if about is not None:
        got = memory.entry(w.conn, M1, about)
        assert got is not None and got.content.about == (new if state == "proposed" else old)


def test_t12b_the_kind_of_the_fact_is_checked_again_at_the_yes(w: World) -> None:
    old, other = active(w.conn, person()), add(w.conn, fact("place"))
    w.conn.execute("UPDATE entry SET replaces = ? WHERE id = ?", (old, other))
    assert memory.activate(w.conn, M1, other, NOW).outcome == "failed"
    got = memory.entry(w.conn, M1, old)
    assert got is not None and got.status == "active"


def test_a_failing_change_keeps_the_old_proposal(w: World) -> None:
    old = add(w.conn, plan())
    before = dump(w.conn)
    with pytest.raises(EntryError):
        memory.propose_change(w.conn, M1, old, plan("x" * 101), health=False, now=NOW)
    with pytest.raises(EntryError):
        memory.propose_change(w.conn, M1, old, plan(target_fixed=None), health=False, now=NOW)
    assert dump(w.conn) == before


# T10: how long a proposal can be answered


@pytest.mark.parametrize(
    ("asked_again", "now", "is_open"),
    [
        (None, NOW + 60 * DAY, True),
        (NOW, NOW + 7 * DAY - 1, True),
        (NOW, NOW + 7 * DAY, False),
        (NOW, NOW - 5, True),
    ],
)
def test_t10_open_until_seven_days_after_the_second_question(
    w: World, asked_again: Any, now: int, is_open: Any
) -> None:
    number = add(w.conn, plan())
    w.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (asked_again, number))
    got = memory.entry(w.conn, M1, number)
    assert got is not None and memory.is_open(got, now) is is_open


@pytest.mark.parametrize(
    ("asked", "briefing"),
    [
        (datetime(2026, 10, 18, 18, 0, tzinfo=TZ), datetime(2026, 10, 25, 18, 0, tzinfo=TZ)),  # 7 days and 1 hour
        (datetime(2027, 3, 21, 18, 0, tzinfo=TZ), datetime(2027, 3, 28, 18, 0, tzinfo=TZ)),  # 7 days less 1 hour
        (datetime(2027, 1, 17, 18, 0, tzinfo=TZ), datetime(2027, 1, 24, 18, 0, tzinfo=TZ)),
    ],
)
def test_t10_the_seven_days_end_with_the_next_weekly_briefing(w: World, asked: datetime, briefing: datetime) -> None:
    number = add(w.conn, plan())
    memory.mark_asked_again(w.conn, M1, number, int(asked.timestamp()))
    got = memory.entry(w.conn, M1, number)
    assert got is not None
    end = int(briefing.timestamp())
    assert [memory.is_open(got, at) for at in (end - 1, end)] == [True, False]


@pytest.mark.parametrize("status", ["active", "done", "rejected"])
def test_t10_a_decided_entry_is_not_open(w: World, status: str) -> None:
    number = add(w.conn, plan())
    set_status(w.conn, number, status)
    got = memory.entry(w.conn, M1, number)
    assert got is not None and memory.is_open(got, NOW) is False


# T17, T20: reading by status and by viewer


@pytest.mark.parametrize("kind", list(SAMPLES))
def test_t17_a_proposal_is_not_read_as_active(w: World, kind: str) -> None:
    number = active(w.conn, SAMPLES[kind])
    other = {"plan": plan("B"), "rhythm": rhythm("B"), "stock": stock("B"), "fact": person("B"), "word": Word("B")}
    proposed = add(w.conn, other[kind])
    assert [e.id for e in memory.entries(w.conn, M1, kind, "active")] == [number]
    assert [e.id for e in memory.entries(w.conn, M1, kind, "proposed")] == [proposed]
    with pytest.raises(TypeError):
        memory.entries(w.conn, M1, kind)


@pytest.mark.parametrize("status", ["proposed", "active", "done", "rejected"])
@pytest.mark.parametrize("kind", ["plan", "word"])
def test_t20_a_private_entry_is_read_only_by_its_creator(w: World, kind: str, status: str) -> None:
    secret = add(w.conn, plan("Geschenk") if kind == "plan" else Word("Halskette"), private=True)
    shared = add(w.conn, plan() if kind == "plan" else Word("Laterne"))
    for number in (secret, shared):
        set_status(w.conn, number, status)
    for viewer, seen in ((M1, [secret, shared]), (M2, [shared]), (SHARED, [shared])):
        got = memory.entries(w.conn, viewer, kind, status)
        assert [e.id for e in got] == seen
        assert [n for n in (secret, shared) if memory.entry(w.conn, viewer, n) is not None] == seen


def test_entry_of_an_unknown_number_is_none(w: World) -> None:
    assert memory.entry(w.conn, M1, 1) is None
    assert memory.entries(w.conn, M1, "plan", "active") == ()


# T24: unknown words


def test_t24_a_word_belongs_to_whoever_wrote_its_source(w: World) -> None:
    gift = add(w.conn, plan("Geschenk"), private=True)
    kita = add(w.conn, plan(origin="text"), by=None)
    put_row(w.conn, 5, None)
    from_gift = add(w.conn, Word("Halskette", source_entry=gift), private=True)
    from_reminder = add(w.conn, Word("Ohrring", source_reminder=5), private=True)
    from_kita = add(w.conn, Word("Fackel", source_entry=kita), by=None)
    from_text = add(w.conn, Word("Stockbrot"), by=None)
    assert [e.id for e in memory.entries(w.conn, M1, "word", "proposed")] == [
        from_gift,
        from_reminder,
        from_kita,
        from_text,
    ]
    assert [e.id for e in memory.entries(w.conn, M2, "word", "proposed")] == [from_kita, from_text]
    # a word that would show the other parent its private source is refused
    refused(w, Word("Kette", source_entry=gift))
    refused(w, Word("Kette", source_entry=gift), by=None)
    refused(w, Word("Kette", source_entry=gift), by=M2, private=True)
    refused(w, Word("Kette", source_reminder=5))
    refused(w, Word("Kette", source_reminder=5), by=M2, private=True)


@pytest.mark.parametrize("status", ["proposed", "active", "rejected"])
def test_t24_a_known_word_is_not_asked_again(w: World, status: str) -> None:
    number = add(w.conn, Word("Straße"), by=None)
    set_status(w.conn, number, status)
    before = dump(w.conn)
    for text, by, private in (("Straße", None, False), ("strasse", None, False), ("STRASSE", M1, True)):
        got = memory.propose(w.conn, Word(text), created_by=by, private=private, health=False, now=NOW)
        assert got is None
    assert dump(w.conn) == before


def test_t24_a_private_word_does_not_hide_the_shared_question(w: World) -> None:
    add(w.conn, Word("Halskette"), private=True)
    assert memory.propose(w.conn, Word("halskette"), created_by=M1, private=True, health=False, now=NOW) is None
    add(w.conn, Word("Halskette"), private=True, by=M2)
    shared = add(w.conn, Word("halskette"), by=None)
    assert [e.id for e in memory.entries(w.conn, SHARED, "word", "proposed")] == [shared]


# T25: own reminders


def test_t25_only_the_own_reminders(w: World) -> None:
    put_row(w.conn, 1, None, text="Zahnarzt Muster")
    put_row(w.conn, 2, None, text="Geschenk abholen", member=M2)
    put_row(w.conn, 3, NOW - 5, text="Elternabend")
    got = memory.own_reminders(w.conn, M1)
    assert [(r.id, r.text, r.due_at, r.done) for r in got] == [
        (1, "Zahnarzt Muster", 0, False),
        (3, "Elternabend", NOW - 5, True),
    ]


# T27: what the filter gets


def test_t27_names_are_active_and_proposed_and_never_a_circumstance(w: World) -> None:
    active(w.conn, person("Lena"))
    add(w.conn, Fact("animal", "Mimi", ("Mimmi",)))
    set_status(w.conn, add(w.conn, person("Abgelehnt")), "rejected")
    active(w.conn, Fact("circumstance", "Betreuung springt selten jemand ein"))
    assert [(n.kind, n.name, n.nicknames, n.role, n.born_on) for n in memory.names(w.conn)] == [
        ("person", "Lena", ("Leni", "Lenchen"), "child", date(2022, 5, 1)),
        ("animal", "Mimi", ("Mimmi",), None, None),
    ]


def test_t27_plain_words_are_only_the_confirmed_ones(w: World) -> None:
    active(w.conn, Word("Laterne"))
    active(w.conn, Word("Halskette"), private=True)
    add(w.conn, Word("Offen"))
    set_status(w.conn, add(w.conn, Word("Name")), "rejected")
    assert memory.plain_words(w.conn, M1) == ("Laterne", "Halskette")
    assert memory.plain_words(w.conn, M2) == memory.plain_words(w.conn, memory.SHARED) == ("Laterne",)


def test_t27_a_word_one_parent_calls_a_name_is_not_plain(w: World) -> None:
    active(w.conn, Word("Rose"), private=True)
    set_status(w.conn, add(w.conn, Word("rose"), private=True, by=M2), "rejected")
    assert [memory.plain_words(w.conn, viewer) for viewer in (M1, M2, memory.SHARED)] == [(), (), ()]
