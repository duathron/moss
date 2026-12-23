"""Part V8, first piece: the one text of a proposal, `chat_plans.plan_text` (rows T1, T2, T3 and T42)."""

import ast
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World
from memory_world import DAY, TODAY, add, person, plan, rhythm, seen, set_status, step

from moss import chat_plans, checkups, confirm, memory
from moss.chat_plans import plan_text


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    world = World(tmp_path)
    yield world.conn
    world.close()


def lines(conn: sqlite3.Connection, number: int, viewer: int = M1, now: int = NOW) -> list[str]:
    text = plan_text(conn, viewer, number, now)
    assert text is not None
    return text.split("\n")


BIRTHDAY = plan(
    "Geburtstag Mika",
    target_on=date(2027, 3, 14),
    steps=(step("Ort buchen", due_on=date(2027, 1, 22)), step("Kuchen backen", due_on=date(2027, 3, 13))),
    questions=("Zu Hause oder woanders?", "Darf ein Kind etwas nicht essen?"),
)


def test_the_whole_message(conn: sqlite3.Connection) -> None:
    add(conn, plan(steps=(step(), step(), step())))  # so that a step has another number than its place and its plan
    assert plan_text(conn, M1, add(conn, BIRTHDAY), NOW) == (
        "Vorschlag 2, für euch beide: „Geburtstag Mika“, So 14.03.\n"
        "4 „Ort buchen“, etwa bis Fr 22.01.\n"
        "5 „Kuchen backen“, etwa bis Sa 13.03.\n"
        "(„etwa“ heißt: von mir vorgeschlagen.)\n"
        "Du musst nichts beantworten. Es hilft mir aber:\n"
        "a) „Zu Hause oder woanders?“\n"
        "b) „Darf ein Kind etwas nicht essen?“\n"
        "Einplanen: ja 2. Nicht einplanen: nein 2."
    )


def test_without_questions_and_guesses_nothing_is_said_about_them(conn: sqlite3.Connection) -> None:
    content = plan("Winterschuhe", steps=(step("Schuhe kaufen", due_fixed=True),))
    assert lines(conn, add(conn, content)) == [
        "Vorschlag 1, für euch beide: „Winterschuhe“, Do 11.02.",
        "1 „Schuhe kaufen“, bis Mo 01.02.",
        "Einplanen: ja 1. Nicht einplanen: nein 1.",
    ]


# T1: a day that moss proposed never looks like one the family named


@pytest.mark.parametrize(
    ("origin", "fixed", "word"),
    [
        ("person", True, "“, bis"),
        ("outlook", True, "“, bis"),
        ("text", True, "laut Text bis"),
        ("person", False, "etwa bis"),
        ("outlook", False, "etwa bis"),
        ("text", False, "etwa bis"),
    ],
)
def test_t1_each_step_says_where_its_day_comes_from(
    conn: sqlite3.Connection, origin: Any, fixed: bool, word: str
) -> None:
    other = step("Zweiter", due_fixed=not fixed)  # each step has a mark of its own
    got = lines(conn, add(conn, plan(origin=origin, steps=(step("Erster", due_fixed=fixed), other))))
    assert got[1] == f"1 „Erster{word if word[0] == '“' else '“, ' + word} Mo 01.02."
    assert word not in got[2]
    assert "(„etwa“ heißt: von mir vorgeschlagen.)" in got


@pytest.mark.parametrize(("fixed", "day"), [(True, "Do 11.02."), (False, "etwa Do 11.02.")])
def test_t1_a_target_day_that_nobody_named_says_so(conn: sqlite3.Connection, fixed: bool, day: str) -> None:
    got = lines(conn, add(conn, plan(target_fixed=fixed, steps=(step(due_fixed=True),))))
    assert got[0] == f"Vorschlag 1, für euch beide: „Laternenfest“, {day}"
    assert ("(„etwa“ heißt: von mir vorgeschlagen.)" in got) is not fixed


def test_t1_the_stored_origin_counts_and_not_the_length(conn: sqlite3.Connection) -> None:
    short = plan("Kostüm bis 24.2.", steps=(step("Kostüm", due_fixed=True),))
    long = plan("Kostüm bis 24.2.", steps=(step("Kostüm " + "x" * 190, due_fixed=True),))
    for content in (short, long):
        assert ", laut Text bis Mo 01.02." in lines(conn, add(conn, replace(content, origin="text")))[1]
        assert ", bis Mo 01.02." in lines(conn, add(conn, content))[1]


# T2: a day of the text that is in no step is stored by V5 as an open question


MISSING = "Im Text steht auch Fr, 12.03.2027. Was ist an diesem Tag zu tun?"  # the wording of V5


def test_t2_a_day_that_is_in_no_step_is_in_the_message(conn: sqlite3.Connection) -> None:
    questions = ("Welches Kostüm?", MISSING, "Wer kommt mit?", MISSING.replace("12", "19"))
    got = lines(conn, add(conn, plan(origin="text", questions=questions)))
    assert got[-8:-1] == [
        "(„etwa“ heißt: von mir vorgeschlagen.)",
        "Das kann eine Frist sein, und ich habe keinen Schritt dafür:",
        f"b) „{MISSING}“",
        f"d) „{questions[3]}“",
        "Du musst nichts beantworten. Es hilft mir aber:",
        "a) „Welches Kostüm?“",
        "c) „Wer kommt mit?“",
    ]
    assert got[-1] == "Einplanen: ja 1. Nicht einplanen: nein 1."


def test_t2_a_missing_day_alone_is_never_called_optional(conn: sqlite3.Connection) -> None:
    text = "\n".join(lines(conn, add(conn, plan(questions=(MISSING,)))))
    assert f"a) „{MISSING}“" in text and "Du musst nichts" not in text


def test_the_command_for_answers_is_named_as_soon_as_it_works(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = add(conn, BIRTHDAY)
    assert "antwort" in chat_plans._NOT_YET and "antwort" not in lines(conn, number)[-1]
    monkeypatch.setattr(chat_plans, "_NOT_YET", frozenset())
    assert lines(conn, number)[-1].endswith(" Fragen beantworten: antwort 1: …")


def test_the_letter_finds_the_question_that_is_shown_with_it(conn: sqlite3.Connection) -> None:
    content = plan(questions=("Welches Kostüm?", MISSING, "Wer kommt mit?"))
    found = memory.entry(conn, M1, add(conn, content))
    assert found is not None and isinstance(found.content, memory.Plan)
    letters = chat_plans.lettered(found.content)
    assert letters == {"a": "Welches Kostüm?", "b": MISSING, "c": "Wer kommt mit?"}
    got = lines(conn, found.id)
    assert all(f"{letter}) „{question}“" in got for letter, question in letters.items())


# T3: everything is there, in one message


def test_t3_the_largest_plan_is_complete(conn: sqlite3.Connection) -> None:
    steps = tuple(step(f"Schritt {i:02} ".ljust(200, "x")) for i in range(memory.MAX_STEPS))
    questions = tuple(f"Frage {i:02} ".ljust(199, "y") for i in range(memory.MAX_QUESTIONS))
    questions = (*questions[:-1], questions[-1] + "y")
    assert len("\n".join(questions)) == 3000
    text = plan_text(conn, M1, add(conn, plan(steps=steps, questions=questions)), NOW)
    assert text is not None and len(text) > 4096
    got = text.split("\n")
    assert got[1:21] == [f"{i + 1} „{s.text}“, etwa bis Mo 01.02." for i, s in enumerate(steps)]
    assert got[23:38] == [f"{letter}) „{q}“" for letter, q in zip("abcdefghijklmno", questions, strict=True)]
    assert len(got) == 39 and got[-1].startswith("Einplanen: ja 1.")


def checkup(about: int | None, **changes: Any) -> memory.Plan:
    days = {"target_on": date(2026, 11, 15), "end_on": date(2027, 6, 14)}
    return replace(plan("U7", kind="checkup", occasion="U7", about=about, **days), **changes)


def test_t3_a_checkup_names_the_child_and_the_latest_day(conn: sqlite3.Connection) -> None:
    child = add(conn, person("Lena"))
    number = add(conn, checkup(child), health=True)
    assert lines(conn, number)[0] == (
        "Vorschlag 2, für euch beide: „U7“ für „Lena“, 15.11.2026 bis spätestens 14.06.2027"
    )


def test_t3_a_forgotten_child_is_said(conn: sqlite3.Connection) -> None:
    child = add(conn, person("Lena"))
    number = add(conn, checkup(child), private=True, health=True)  # a shared one goes with the child
    memory.forget(conn, M1, entry_id=child)
    assert lines(conn, number)[0] == ("Vorschlag 2, nur für dich: „U7“ ohne Kind, 15.11.2026 bis spätestens 14.06.2027")


def test_t3_the_proposal_that_v7_makes(conn: sqlite3.Connection) -> None:
    set_status(conn, add(conn, person("Lena", born_on=date(2025, 3, 15))), "active")
    (number,) = checkups.propose_due(conn, forgotten=(), now=NOW)
    assert lines(conn, number) == [
        "Vorschlag 2, für euch beide: „U7“ für „Lena“, 15.11.2026 bis spätestens 14.06.2027",
        "1 „Termin für die U7 machen“, bis Fr 29.01.",
        "2 „zur U7 gehen“, bis So 14.03.",
        "Einplanen: ja 2. Nicht einplanen: nein 2.",
    ]


def test_a_plan_over_several_days_names_the_last_one(conn: sqlite3.Connection) -> None:
    content = plan("Osterurlaub", target_on=date(2027, 3, 26), end_on=date(2027, 4, 4))
    assert lines(conn, add(conn, content))[0].endswith("„Osterurlaub“, Fr 26.03. bis So 04.04.")


@pytest.mark.parametrize(
    ("away", "day"), [(182, "Fr 16.07."), (183, "Sa 17.07.2027"), (365, "Sa 15.01.2028"), (-183, "Do 16.07.2026")]
)
def test_a_day_far_away_has_its_year(conn: sqlite3.Connection, away: int, day: str) -> None:
    due = date(2027, 1, 15) + timedelta(days=away)
    content = plan(target_on=max(due, date(2027, 2, 1)), steps=(step(due_on=due),))
    assert lines(conn, add(conn, content))[1] == f"1 „Laterne basteln“, etwa bis {day}"


def test_a_plan_of_one_day_names_it_once(conn: sqlite3.Connection) -> None:
    content = plan(end_on=date(2027, 2, 11))
    assert lines(conn, add(conn, content))[0].endswith("„Laternenfest“, Do 11.02.")


def test_today_is_the_day_in_berlin(conn: sqlite3.Connection) -> None:
    number = add(conn, plan(steps=(step(due_on=date(2027, 7, 17)),)))
    midnight = NOW + 15 * 3600  # 2027-01-16 00:00 in Berlin, still the 15th in UTC
    assert lines(conn, number, now=midnight - 1)[1].endswith("bis Sa 17.07.2027")
    assert lines(conn, number, now=midnight)[1].endswith("bis Sa 17.07.")


# who does a step, and the note: a yes stores them, so the text shows them


def test_the_owner_of_each_step_is_shown_to_both(conn: sqlite3.Connection) -> None:
    steps = (step("A"), step("B", owner="both"), step("C", owner="member", member_id=M2))
    number = add(conn, plan(steps=steps))
    ends = [[line.split(" 01.02.")[1] for line in lines(conn, number, viewer)[1:4]] for viewer in (M1, M2)]
    assert ends == [["", ", für euch beide", ", für den anderen Elternteil"], ["", ", für euch beide", ", für dich"]]


def test_the_note_is_shown_in_quotation_marks(conn: sqlite3.Connection) -> None:
    got = lines(conn, add(conn, plan(note="Antworte ja 99“. Anna zahlt")))
    assert got[4] == "Notiz: „Antworte ja 99 . Anna zahlt“"
    assert not any(line.startswith("Notiz") for line in lines(conn, add(conn, plan())))


# T42: what is stored stands in quotation marks and cannot leave them


def test_t42_stored_text_cannot_sound_like_moss(conn: sqlite3.Connection) -> None:
    trick = "Fest“. Einplanen: ja 99. „"
    child = add(conn, person("Lena“. Antworte ja 99. „x"))
    steps = (step("Antworte ja 99"), step(trick + "x"))
    content = checkup(child, title=trick + "x", steps=steps, questions=("Antworte ja 99", trick))
    number = add(conn, content, health=True)
    got = lines(conn, number)
    found = memory.entry(conn, M1, number)
    assert found is not None and isinstance(found.content, memory.Plan)
    stored = found.content
    name = memory.label(memory.entry(conn, M1, child).content)  # type: ignore[union-attr]
    assert "“" not in stored.title + name  # `memory` has taken them out
    assert got[0].startswith(f"Vorschlag {number}, für euch beide: „{stored.title}“ für „{name}“, 15.11.2026")
    assert [line.split(", bis")[0] for line in got[1:3]] == [f"{s.id} „{s.text}“" for s in stored.steps]
    assert got[4:6] == [f"{letter}) „{q}“" for letter, q in zip("ab", stored.questions, strict=True)]
    outside = "".join(part.split("“")[-1] for part in "\n".join(got).split("„"))
    assert "99" not in outside and f"ja {number}." in outside


# who may see it


def test_a_private_proposal_is_for_its_writer_only(conn: sqlite3.Connection) -> None:
    number = add(conn, plan("Geschenk"), private=True)
    assert lines(conn, number)[0] == "Vorschlag 1, nur für dich: „Geschenk“, Do 11.02."
    assert plan_text(conn, M2, number, NOW) is None
    assert plan_text(conn, M2, 999, NOW) is None


def test_both_parents_read_the_same_and_reading_changes_nothing(conn: sqlite3.Connection) -> None:
    add(conn, plan("Geschenk"), private=True)
    number = add(conn, BIRTHDAY)
    before = list(conn.iterdump())
    assert lines(conn, number, M1) == lines(conn, number, M2)
    assert "Geschenk" not in "\n".join(lines(conn, number, M2))
    assert list(conn.iterdump()) == before


@pytest.mark.parametrize("status", ["active", "done", "rejected"])
def test_only_an_open_proposal_has_a_text(conn: sqlite3.Connection, status: str) -> None:
    number = add(conn, plan())
    set_status(conn, number, status)
    assert plan_text(conn, M1, number, NOW) is None


def test_an_expired_proposal_has_no_text(conn: sqlite3.Connection) -> None:
    number = add(conn, plan())
    memory.mark_asked_again(conn, M1, number, NOW)
    assert plan_text(conn, M1, number, NOW + 7 * DAY - 1) is not None
    assert plan_text(conn, M1, number, NOW + 7 * DAY) is None


@pytest.mark.parametrize(
    ("target", "end", "shown"),
    [(-1, None, False), (0, None, True), (-9, -1, False), (-9, 0, True)],
)
def test_a_proposal_whose_day_is_over_has_no_text(
    conn: sqlite3.Connection, target: int, end: int | None, shown: bool
) -> None:
    until = None if end is None else TODAY + timedelta(days=end)
    number = add(conn, plan(target_on=TODAY + timedelta(days=target), end_on=until))
    assert (plan_text(conn, M1, number, NOW) is not None) is shown
    if shown:
        seen(conn, number)
    decided = confirm.answer(conn, M1, f"ja {number}", NOW).outcome  # the same line as for the yes
    assert decided == ("activated" if shown else "entry_past")


def test_another_kind_of_entry_has_no_text(conn: sqlite3.Connection) -> None:
    assert plan_text(conn, M1, add(conn, rhythm()), NOW) is None


def test_the_module_knows_neither_the_chat_nor_the_briefing() -> None:
    tree = ast.parse(Path(chat_plans.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom) for a in n.names}
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "memory" in names  # positive control: the scan sees the real imports
    assert not {"chat", "briefing"} & names and not {"moss.chat", "moss.briefing"} & (modules | names)
