"""Part V5, task 2: the checking rules (plan rows F12 to F21, F32, F36, F37 and the recognition of F22).

Every answer of Claude here is written by hand in the shape the JSON reader gives; none was recorded.
"""

import ast
import re
import sqlite3
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import fields, replace
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import gift_table
import pytest
from thinking_world import (
    ERIKA,
    JONAS,
    MIKA,
    NAMES,
    PRACTICE,
    TODAY,
    idea,
    outlook_answer,
    plan_answer,
    question,
    send,
    step,
)

from moss import memory, privacy, thinking
from moss.memory import Plan, Step
from moss.privacy import Name
from moss.prompts import durchdenken, wochenausblick
from moss.store import open_store
from moss.thinking import CalendarEntry, Event, Idea, Known, Subject, Thought

TARGET = date(2026, 10, 10)
THEATER = Subject(origin="person", day=TARGET, order="Theater")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    tmp_path.chmod(0o700)
    conn = open_store(tmp_path / "moss.db", create=True)
    yield conn
    conn.close()


def read(subject: Subject = THEATER, today: date = TODAY, **more: Any) -> Thought | None:
    """An answer all the way: brought back, then read as a plan."""
    filtered = send("Theater mit Mika und Jonas", today=today)
    back = thinking.bring_back(filtered, plan_answer(**more), today)
    assert back is not None
    return thinking.read_plan(back, subject, NAMES, today)


def good(subject: Subject = THEATER, today: date = TODAY, **more: Any) -> Thought:
    thought = read(subject, today, **more)
    assert thought is not None
    return thought


def ideas(
    *found: dict[str, Any],
    known: dict[int, Known] | None = None,
    today: date = TODAY,
    calendar: Sequence[Event] = (),
) -> tuple[list[str], dict[str, int]]:
    """(titles that stay, what was dropped and why)."""
    back = thinking.bring_back(send("Mika und Jonas", run="wochenausblick"), outlook_answer(*found), today)
    assert back is not None
    kept, dropped = thinking.read_ideas(back, known or {}, calendar, NAMES, today)
    return [i.title for i in kept], dict(dropped)


# ---- F12, F13: what is a deadline --------------------------------------------------------------------------------

ONE_DAY = timedelta(days=1)
NOV_6 = date(2026, 11, 6)
UNTIL = "Bitte bis zum 6. November abgeben."


@pytest.mark.parametrize(
    "subject",
    [
        Subject(origin="outlook", day=NOV_6),
        Subject(origin="outlook", day=date(2026, 11, 1), last_day=NOV_6),
        Subject(origin="person", order=UNTIL),
        Subject(origin="text", letter=UNTIL),
        Subject(origin="person", answers=("ja", UNTIL)),
        Subject(origin="person", fixed_days=(NOV_6,)),
    ],
    ids=["calendar", "end of a period", "order", "letter", "answer", "fixed step"],
)
def test_f12_a_day_from_each_allowed_source_is_a_deadline(subject: Subject) -> None:
    assert NOV_6 in thinking.given_days(subject, TODAY)
    assert NOV_6 + timedelta(1) not in thinking.given_days(subject, TODAY)
    assert date(2027, 11, 6) not in thinking.given_days(subject, TODAY)


@pytest.mark.parametrize(
    ("day", "subject"),
    [
        (
            date(2026, 12, 20),
            Subject(origin="person", order="Weihnachten", note="Die Geschenke waren am 20.12. fertig."),
        ),
        (date(2026, 9, 18), Subject(origin="person", order="bis nächsten Freitag")),
        (TODAY, Subject(origin="text", letter="Brief vom 14.09.2026: Bitte bald abgeben.")),
        (date(2026, 11, 6), Subject(origin="text", letter="Das Fest war am 6.11.2025.")),
        (date(2026, 11, 6), Subject(origin="person")),
    ],
    ids=["note of last year", "next friday", "the day of the letter is today", "another year", "nothing said"],
)
def test_f12_a_day_from_elsewhere_is_a_proposal(day: date, subject: Subject) -> None:
    assert day not in thinking.given_days(subject, TODAY)


def test_f12_a_subject_has_no_place_for_what_never_makes_a_deadline() -> None:
    """Circumstances, days of measuring and other plans cannot be handed in, so they cannot become a deadline."""
    names = [f.name for f in fields(Subject)]
    assert names == [
        "origin",
        "day",
        "last_day",
        "occasion",
        "title",
        "order",
        "letter",
        "note",
        "answers",
        "fixed_days",
        "confirmed",
        "open_days",
    ]


def test_f12_the_target_named_by_a_person_may_be_today() -> None:
    assert TODAY in thinking.given_days(Subject(origin="outlook", day=TODAY), TODAY)


def test_f12_the_steps_of_a_plan_carry_the_mark() -> None:
    subject = replace(THEATER, letter="Anmeldung bis 1.10.")
    thought = good(subject, schritte=[step(tag="2026-10-01"), step(tag="2026-10-02"), step(tag="2026-10-10")])
    assert [s.due_fixed for s in thought.plan.steps] == [True, False, True]
    assert thought.plan.target_fixed
    assert {(s.owner, s.member_id, s.status) for s in thought.plan.steps} == {("open", None, "open")}


def test_f12_a_target_of_claude_is_a_proposal_and_never_replaces_the_one_of_a_person() -> None:
    free = good(Subject(origin="person", order="Theater"), zieltag="2026-10-20")
    assert (free.plan.target_on, free.plan.target_fixed) == (date(2026, 10, 20), False)
    assert good(zieltag="2026-10-20").plan.target_on == TARGET
    assert good(zieltag=None).plan.target_on == TARGET
    assert read(Subject(origin="person", order="Theater"), zieltag=None) is None


def test_f13_a_day_of_claude_stays_a_proposal_in_the_second_run() -> None:
    first = good(
        replace(THEATER, letter="Anmeldung bis 1.10."), schritte=[step(tag="2026-10-01"), step(tag="2026-10-05")]
    )
    days = thinking.fixed_days(first.plan)
    assert days == (date(2026, 10, 1),)
    second = good(
        replace(THEATER, fixed_days=days, answers=("wir gehen beide",)),
        schritte=[step(tag="2026-10-01"), step(tag="2026-10-05")],
    )
    assert [s.due_fixed for s in second.plan.steps] == [True, False]


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("bis 20.10. verteilen", ["2026-10-20"]),
        ("bis 20.10", ["2026-10-20"]),
        ("am 6.11.2026", ["2026-11-06"]),
        ("am 06.11.26", ["2026-11-06"]),
        ("am 6. 11. 2027", ["2027-11-06"]),
        ("2026-11-06", ["2026-11-06"]),
        ("bis zum 6. November", ["2026-11-06"]),
        ("6 November 2027", ["2027-11-06"]),
        ("6. Nov. und 3. Ma\u0308rz", ["2026-11-06", "2027-03-03"]),
        ("vom 10. bis 24. Juli", ["2027-07-10", "2027-07-24"]),
        ("10.-12.11.", ["2026-11-10", "2026-11-12"]),
        ("10./11. November", ["2026-11-10", "2026-11-11"]),
        ("30.10./6.11.", ["2026-10-30", "2026-11-06"]),
        ("am 13.9.", ["2027-09-13"]),
        ("am 14.9.", ["2026-09-14"]),
        ("am 20.10. 15 Uhr", ["2026-10-20"]),
        ("am 20.10. 2 Kuchen", ["2026-10-20"]),
        ("am 29.2.", ["2028-02-29"]),
        ("am 30. Februar", []),
        ("am 31.11.", []),
        ("um 8.10 Uhr", []),
        ("um 17 Uhr, 3 Kinder, 4,50 Euro", []),
        ("nächsten Freitag, übermorgen, in drei Wochen", []),
        ("Raum 2.10", []),
        ("um 3 bis 4.5 Kilo", []),
        ("um 3 bis 4.5 oder mehr", []),
        ("ab 1.5 Stunden", []),
        ("den 2.1 Kinder", []),
        ("bis 4.5 kg", []),
        ("bis 20.10 verteilen", ["2026-10-20"]),
        ("bis 20.10 Anmeldung", ["2026-10-20"]),
        ("bis 2.5,5 Meter", []),
        ("bis 4.5:30", []),
        ("bis 4.5 €", []),
        ("bis 4.5%", []),
        ("bis 4.5 Tag der offenen Tür", ["2027-05-04"]),
        ("bis 4.5 Tagesmutter fragen", ["2027-05-04"]),
        ("bis 20.10, dann feiern", ["2026-10-20"]),
        ("Abgabe:6.11.", ["2026-11-06"]),
        ("bis Freitag, 6.11", ["2026-11-06"]),
        ("30.10.,6.11.", ["2026-10-30", "2026-11-06"]),
        ("Punkt 1.2.3.", []),
    ],
)
def test_f12_the_days_a_text_names(text: str, want: list[str]) -> None:
    assert sorted(d.isoformat() for d in thinking.days_in(text, TODAY)) == want


# ---- F14: a wrong day --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "kept"),
    [
        ("2026-09-13", False),
        ("2026-09-14", True),
        ("2026-10-10", True),
        ("2026-10-11", False),
        ("2026-02-30", False),
        ("20261001", False),
        ("2026-W40-4", False),
        ("2026-10-01T10:00", False),
        ("1.10.2026", False),
        ("Anfang Oktober", False),
        ("", False),
        ("٢٠٢٦-10-01", False),
    ],
)
def test_f14_a_step_lies_between_today_and_the_target(tag: str, kept: bool) -> None:
    thought = good(schritte=[step("Karten", "2026-10-02"), step("Schuhe", tag)])
    assert [s.text for s in thought.plan.steps] == (["Karten", "Schuhe"] if kept else ["Karten"])
    assert thought.dropped_steps == (0 if kept else 1)


def test_f14_in_a_period_a_step_may_lie_before_its_end() -> None:
    trip = Subject(origin="outlook", day=TARGET, last_day=date(2026, 10, 17), occasion="Urlaub")
    thought = good(trip, schritte=[step(tag="2026-10-17"), step(tag="2026-10-18")])
    assert [s.due_on for s in thought.plan.steps] == [date(2026, 10, 17)] and thought.plan.end_on == date(2026, 10, 17)


@pytest.mark.parametrize(("day", "kept"), [(TODAY - timedelta(1), False), (TODAY, True)])
def test_f14_the_target_is_not_over(day: date, kept: bool) -> None:
    steps = [step(tag=TODAY.isoformat())]
    assert (read(Subject(origin="outlook", day=day), schritte=steps) is not None) == kept
    assert (read(Subject(origin="person"), zieltag=day.isoformat(), schritte=steps) is not None) == kept


def test_f14_a_hidden_day_comes_back_through_its_placeholder() -> None:
    order = "Geburtstag von Mika planen, Einladungen bis 20.10. verteilen"
    filtered = send(order)
    assert "20.10" not in filtered.texts[0] and "DATUM_1" in filtered.texts[0]
    answer = plan_answer(zieltag="2026-11-04", schritte=[step("Einladungen verteilen", "DATUM_1")])
    back = thinking.bring_back(filtered, answer, TODAY)
    assert back is not None
    thought = thinking.read_plan(back, Subject(origin="person", day=date(2026, 11, 4), order=order), NAMES, TODAY)
    assert thought is not None
    assert [(s.due_on, s.due_fixed) for s in thought.plan.steps] == [(date(2026, 10, 20), True)]
    foreign = plan_answer(schritte=[step(), step("Einladungen", "DATUM_9")])
    assert thinking.bring_back(filtered, foreign, TODAY) is None


# ---- F15, F16: one bad part of several ---------------------------------------------------------------------------


def test_f15_one_bad_idea_costs_only_itself() -> None:
    assert ideas(idea("Schuhe"), idea("Laterne", zieltag="2026-09-01"), idea("Garten")) == (
        ["Schuhe", "Garten"],
        {"invalid": 1},
    )


def test_f15_after_the_yes_questions_alone_are_enough() -> None:
    later = replace(THEATER, confirmed=True)
    thought = good(later, schritte=[], fragen=[question("Wer fährt?")])
    assert [(s.text, s.due_on, s.due_fixed) for s in thought.plan.steps] == [("Offene Fragen klären", TARGET, False)]
    assert thought.plan.questions == ("Wer fährt?",) and thought.dropped_steps == 0 and thought.replaces == (None,)
    assert len(thought.step_gifts) == 1 and thinking.valid(thought.plan, TODAY)
    assert thought.plan.steps[0].owner == "open"
    longer = good(replace(later, last_day=TARGET + timedelta(2)), schritte=[], fragen=[question("Wer fährt?")])
    assert longer.plan.steps[0].due_on == TARGET + timedelta(2)
    # nothing new at all is for `refine` to see, because an answer may still have settled a question
    assert good(later, schritte=[], fragen=[]).plan.questions == () and read(schritte=[]) is None


def test_f15_a_bad_step_is_dropped_and_counted_and_without_steps_there_is_no_plan() -> None:
    bad = step(tag="2026-01-01")
    thought = good(schritte=[bad, step("Karten kaufen"), bad])
    assert [s.text for s in thought.plan.steps] == ["Karten kaufen"] and thought.dropped_steps == 2
    assert read(schritte=[bad, bad]) is None and read(schritte=[]) is None


@pytest.mark.parametrize("bad", ["KIND_7 fragen", "siehe www.example.org", "KIND_1x fragen"])
def test_f16_a_foreign_placeholder_or_a_link_makes_the_whole_answer_invalid(bad: str) -> None:
    filtered = send("Mika", run="wochenausblick")
    answer = outlook_answer(idea("Schuhe"), idea("Laterne", warum_jetzt=bad))
    assert thinking.bring_back(filtered, answer, TODAY) is None
    assert thinking.bring_back(filtered, outlook_answer(idea("Schuhe"), idea("Laterne")), TODAY) is not None


def test_f16_a_line_end_inside_a_restored_value_costs_nothing() -> None:
    filtered = send("Abgeben in der Gartenstraße\n12 bei Mika")
    place = next(w for w in re.findall(r"[A-Z]+_[0-9]+", filtered.texts[0]) if not w.startswith("KIND"))
    back = thinking.bring_back(
        filtered, plan_answer(titel=f"In der {place}", schritte=[step(f"In der {place}")]), TODAY
    )
    assert back is not None and back["titel"] == "In der Gartenstraße 12"
    thought = thinking.read_plan(back, THEATER, NAMES, TODAY)
    assert thought is not None and thought.plan.steps[0].text == "In der Gartenstraße 12"


def test_the_answer_that_comes_back_does_not_show_itself() -> None:
    back = thinking.bring_back(send("Mika"), plan_answer(), TODAY)
    assert back is not None
    for value in (back, back["schritte"], back["schritte"][0], back["fragen"]):
        assert "Karten" not in repr(value) and "Theater" not in f"{value}" and "Wer" not in str(value)


def test_f16_the_names_come_back_in_every_text() -> None:
    answer = plan_answer(titel="Theater mit KIND_1", fragen=[question("Geht ELTERNTEIL_1 mit?")])
    back = thinking.bring_back(send("Mika und Jonas"), answer, TODAY)
    assert back is not None and back["titel"] == "Theater mit Mika Muster"
    assert back["fragen"][0]["text"] == "Geht Jonas Muster mit?"


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        "text",
        {},
        plan_answer() | {"mehr": 1},
        {k: v for k, v in plan_answer().items() if k != "fragen"},
        plan_answer(art="untersuchung"),
        plan_answer(schritte=[step(ersetzt=True)]),
        plan_answer(schritte=[step(ersetzt=1.0)]),
        plan_answer(schritte=[step(tag=None)]),
        plan_answer(schritte={"text": "x"}),
        plan_answer(titel=None),
    ],
)
def test_an_answer_of_another_shape_is_invalid(answer: object) -> None:
    assert thinking.bring_back(send("Mika"), answer, TODAY) is None


# ---- F17: invisible and special characters -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "want"),
    [
        ("Kinder\u00adgarten", "Kindergarten"),
        ("z.\u202fB. Kuchen", "z. B. Kuchen"),
        ("10\u00a0Kinder", "10 Kinder"),
        ("eins\u2009zwei\tdrei", "eins zwei drei"),
        ("Feier\u200b heute\ufeff", "Feier heute"),
        ("Feier \U0001f468\u200d\U0001f469\u200d\U0001f467", "Feier \U0001f468\U0001f469\U0001f467"),
        ("Super\u203c\ufe0f", "Super"),
        ("Wer\u2049 \u2139\ufe0f Hinweis", "Wer  Hinweis"),
        ("a\r\nb\u2028c\rd", "a\nb\nc\nd"),
        ("Sonne \u2600\ufe0f", "Sonne \u2600\ufe0f"),
    ],
)
def test_f17_cleaning(typed: str, want: str) -> None:
    assert thinking.clean(typed) == want


@pytest.mark.parametrize(
    "text", ["Kinder\u00adgarten", "10\u00a0Karten", "Fest \U0001f468\u200d\U0001f469", "Super\u203c\ufe0f"]
)
def test_f17_such_a_text_is_stored(text: str, store: sqlite3.Connection) -> None:
    thought = good(titel=text, schritte=[step(text)], fragen=[question(text)])
    number = memory.propose(store, thought.plan, created_by=None, private=False, health=False, now=0)
    assert number is not None


def test_f17_cleaning_comes_before_the_placeholders_and_the_links() -> None:
    filtered = send("Mika")
    back = thinking.bring_back(filtered, plan_answer(titel="Fest f\u00fcr KIN\u00adD_1"), TODAY)
    assert back is not None and back["titel"] == "Fest f\u00fcr Mika Muster"
    assert thinking.bring_back(filtered, plan_answer(titel="ww\u200bw.exam\u00adple.org"), TODAY) is None


# ---- F18: too long, too many -------------------------------------------------------------------------------------


def test_f18_title_occasion_and_step_at_their_limits() -> None:
    assert read(titel="x" * 100) is not None and read(titel="x" * 101) is None
    assert read(anlass="x" * 100) is not None and read(anlass="x" * 101) is None
    assert read(titel=" ") is None and read(anlass="") is None
    thought = good(schritte=[step("x" * 200), step("x" * 201)])
    assert [len(s.text) for s in thought.plan.steps] == [200] and thought.dropped_steps == 1


def test_f18_too_many_questions_are_cut_at_the_end_and_the_plan_stays() -> None:
    thought = good(fragen=[question(f"Frage {n}") for n in range(16)])
    assert thought.plan.questions == tuple(f"Frage {n}" for n in range(15)) and thought.dropped_questions == 1


def test_f18_all_questions_together_have_a_limit() -> None:
    exact = ["x" * 200] * 14 + ["y" * 186]  # with 14 line ends 3,000
    assert good(fragen=[question(q) for q in exact]).plan.questions == tuple(exact)
    over = good(fragen=[question(q) for q in [*exact[:14], "y" * 187]])
    assert over.plan.questions == tuple(exact[:14]) and over.dropped_questions == 1


def test_f18_more_than_twenty_steps_and_more_than_three_ideas() -> None:
    thought = good(schritte=[step(f"Schritt {n}") for n in range(21)])
    assert len(thought.plan.steps) == 20 and thought.dropped_steps == 1
    assert ideas(*(idea(f"Idee {n}") for n in "ABCD")) == (["Idee A", "Idee B", "Idee C"], {"many": 1})


def test_f18_a_bad_idea_takes_no_place() -> None:
    found = [idea("Idee A", zieltag="2026-01-01"), *(idea(f"Idee {n}") for n in "BCD")]
    assert ideas(*found) == (["Idee B", "Idee C", "Idee D"], {"invalid": 1})


def test_f18_what_passes_is_taken_by_the_store(store: sqlite3.Connection) -> None:
    thought = good(
        titel="x" * 100,
        anlass="y" * 100,
        schritte=[step("z" * 200, "2026-10-10") for _ in range(20)],
        fragen=[question("x" * 199) for _ in range(15)],
    )
    assert thinking.valid(thought.plan, TODAY)
    assert memory.propose(store, thought.plan, created_by=None, private=False, health=False, now=0) is not None


BASE = Plan("Theater", "occasion", "Theater", TARGET, None, True, "person", (Step("Karten", TARGET, True, "open"),))


@pytest.mark.parametrize(
    "bad",
    [
        replace(BASE, title=""),
        replace(BASE, title="x" * 101),
        replace(BASE, target_on=TODAY - timedelta(1), end_on=TARGET),  # a period that has begun
        replace(BASE, occasion="x" * 101),
        replace(BASE, target_on=TODAY - timedelta(1), steps=(Step("Karten", TODAY - timedelta(1), True, "open"),)),
        replace(BASE, steps=()),
        replace(BASE, steps=BASE.steps * 21),
        replace(BASE, steps=(*BASE.steps, Step("Karten", TARGET + timedelta(1), False, "open"))),
        replace(BASE, steps=(*BASE.steps, Step("Karten", TODAY - timedelta(1), False, "open"))),
        replace(BASE, steps=(*BASE.steps, Step(" ", TODAY, False, "open"))),
        replace(BASE, questions=("Wer?",) * 16),
    ],
)
def test_f14_f18_valid_refuses(bad: Plan) -> None:
    assert thinking.valid(BASE, TODAY) and not thinking.valid(bad, TODAY)


# ---- F19: health in the answer -----------------------------------------------------------------------------------


def test_f19_health_costs_the_idea_the_step_or_the_question() -> None:
    assert ideas(
        idea("U9 vereinbaren"),
        idea("Schuhe", warum_jetzt="Danach ist die U9."),
        idea("Laterne"),
        idea("Fest", anlass="U9"),
    ) == (["Laterne"], {"health": 3})
    allowed = "Gibt es etwas, das ein Kind nicht essen darf?"
    thought = good(
        schritte=[step("Nach Allergien fragen"), step("Karten kaufen")],
        fragen=[question("Hat ein Kind eine Allergie?"), question(allowed)],
    )
    assert [s.text for s in thought.plan.steps] == ["Karten kaufen"] and thought.plan.questions == (allowed,)
    assert (thought.dropped_steps, thought.dropped_questions) == (1, 1)


def test_f19_health_in_title_or_occasion_costs_the_plan_and_in_the_reason_only_the_reason() -> None:
    assert read(titel="Termin beim Zahnarzt") is None and read(anlass="Zahnarzt") is None
    assert good(warum_jetzt="Danach ist der Zahnarzt dran.").why_now == ""
    assert good().why_now == "Die Karten sind oft früh weg."


def test_f19_a_doctor_and_a_day_are_health_wherever_they_stand() -> None:
    doctor = step("Bei Dr. Huber anrufen")
    thought = good(schritte=[doctor, step()], fragen=[question("Was sagt Dr. Huber?"), question()])
    assert [s.text for s in thought.plan.steps] == ["Karten kaufen"] and thought.plan.questions == ("Wer geht mit?",)
    assert read(titel="Besuch bei Dr. Huber") is None and read(anlass="Dr. Huber") is None
    assert good(warum_jetzt="Dr. Huber ist bald im Urlaub.").why_now == ""
    assert ideas(idea("Besuch bei Dr. Huber"), idea("Fest", warum_jetzt="Dr. Huber kommt.")) == ([], {"health": 2})


def test_f19_the_whole_plan_is_judged_once_more_together() -> None:
    parts = [question("Sitzt ihr in Reihe U?"), question("9 Karten oder mehr?")]
    assert read(fragen=parts[:1]) is not None and read(fragen=parts[1:]) is not None and read(fragen=parts) is None


def test_f19_what_passes_is_no_health_for_the_filter_either() -> None:
    plan = good(schritte=[step("Karten kaufen"), step("Schuhe putzen")]).plan
    texts = thinking.plan_texts(thinking.PROPOSED, plan)
    assert (
        texts[0] == "Vorgeschlagen: Theater, Samstag, 10.10.2026"
        and "Bisheriger Schritt: Karten kaufen, Donnerstag, 01.10.2026" in texts
    )
    assert send(*texts).kept == tuple(range(len(texts)))


def test_f19_a_listed_practice_is_health() -> None:
    assert read(titel="Besuch bei Fuchs") is None


def test_f19_the_plan_can_be_sent_again() -> None:
    thought = good(schritte=[step("Nach Allergien fragen"), step("Karten kaufen")])
    send(thought.plan.title, *(s.text for s in thought.plan.steps), *thought.plan.questions)  # fails when blocked


# ---- F20: no time is read ----------------------------------------------------------------------------------------


def time_problems(source: str) -> list[str]:
    """`datetime` may only make a day of the clock out of `now`: `datetime.fromtimestamp(...)`, never read a text."""
    bad = []
    tree = ast.parse(source)
    fine = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "fromtimestamp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "datetime" and id(node) not in fine:
            bad.append("datetime")
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name.split(".")[0] in ("datetime", "time")]
        elif isinstance(node, ast.ImportFrom) and node.module in ("datetime", "time"):
            bad += [
                a.name
                for a in node.names
                if a.name not in ("date", "timedelta") and (a.name, a.asname) != ("datetime", None)
            ]
        elif isinstance(node, ast.Attribute) and node.attr in ("time", "datetime", "strptime", "combine", "_clock"):
            bad.append(node.attr)
    return bad


def test_f20_the_module_never_turns_text_into_a_time() -> None:
    assert time_problems(Path(thinking.__file__).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "plant",
    [
        "from datetime import time\n",
        "import datetime\n",
        "import time\n",
        "from datetime import datetime as d\n",
        "x = memory.time.fromisoformat('24:00')\n",
        "x = memory._clock\n",
        "x = datetime.fromisoformat('2026-10-10T17:00')\n",
        "x = datetime\n",
    ],
)
def test_f20_null_control_a_planted_conversion_is_found(plant: str) -> None:
    assert time_problems(Path(thinking.__file__).read_text(encoding="utf-8") + "\n" + plant) != []


def test_f20_a_time_stays_text() -> None:
    thought = good(schritte=[step("Treffen um 24:00 Uhr")])
    assert thought.plan.steps[0].text == "Treffen um 24:00 Uhr"


# ---- F21, F37: was it there before -------------------------------------------------------------------------------


def known(title: str, days: int = 0, stand: Any = "planned", occasion: str | None = None) -> Known:
    return Known(title, occasion or title, TARGET + timedelta(days), None, stand)


def an_idea(
    title: str = "Betreuung ab August klären", same_as: int | None = None, occasion: str = "Schulstart"
) -> Idea:
    return Idea(title, occasion, "occasion", TARGET, "", same_as, None)


@pytest.mark.parametrize(
    ("there", "same_as", "repeat"),
    [
        (known("Betreuung sichern", stand="proposed"), 3, True),
        (known("Betreuung sichern", stand="rejected"), 3, True),
        (known("Betreuung sichern", stand="planned"), 3, True),
        (known("Betreuung sichern", days=-150, stand="done"), 3, True),
        (known("Betreuung sichern", days=-182, stand="done"), 3, True),
        (known("Betreuung sichern", days=-183, stand="done"), 3, False),
        (known("Betreuung sichern", days=-330, stand="done"), 3, False),
        (known("Betreuung sichern", stand="proposed"), 4, False),  # the number of an event, or of nothing
        (known("Betreuung sichern", stand="proposed"), None, False),
        (known("Betreuung", occasion="Schulstart", stand="proposed"), None, True),
        (known("Betreuung", occasion="Schulstart", stand="rejected"), None, True),
        (known("Betreuung", occasion="Schulstart", stand="expired"), None, True),
        (known("Betreuung", occasion="Schulstart", stand="planned"), None, False),
        (known("Betreuung", occasion="Schulstart", stand="done"), None, False),
        (known("betreuung ab August klären", occasion="x", stand="planned"), None, True),
        (known("Betreuung ab August klären", days=-200, occasion="x", stand="planned"), None, False),
    ],
)
def test_f21_an_idea_that_was_there(there: Known, same_as: int | None, repeat: bool) -> None:
    assert thinking.is_repeat(an_idea(same_as=same_as), {3: there}) is repeat


def test_f21_a_present_may_stand_beside_the_planned_party() -> None:
    party = known("Geburtstag von Mika feiern", occasion="Geburtstag Mika")
    assert not thinking.is_repeat(an_idea("Geschenk besorgen", occasion="Geburtstag Mika"), {1: party})


def test_f21_the_order_of_a_parent_is_never_a_repeat() -> None:
    subject = Subject(origin="person", day=TARGET, occasion="Theater", order="Theater")
    assert not thinking.is_repeat(subject, {1: known("Theater", stand="rejected")})


@pytest.mark.parametrize("stand", ["planned", "proposed", "done", "rejected", "expired"])
def test_f21_an_event_is_locked_by_title_and_day_in_every_state(stand: Any) -> None:
    there = {1: known("Elternabend planen", occasion="Elternabend", stand=stand)}
    assert thinking.is_repeat(Event(TARGET, None, "Elternabend"), there)
    assert not thinking.is_repeat(Event(TARGET + timedelta(14), None, "Elternabend"), there)
    assert not thinking.is_repeat(Event(TARGET, None, "Laternenfest"), there)


def test_f21_a_period_that_has_begun_is_still_the_same() -> None:
    trip = Known("Reise", "Dienstreise", TARGET, TARGET + timedelta(3), "planned")
    assert thinking.is_repeat(Event(TARGET + timedelta(1), TARGET + timedelta(3), "Dienstreise"), {1: trip})
    assert not thinking.is_repeat(Event(TARGET + timedelta(4), None, "Dienstreise"), {1: trip})


def test_f21_the_same_idea_twice_in_one_answer_is_one() -> None:
    found = [idea("Schuhe"), idea("SCHUHE"), idea("Laterne")]
    assert ideas(*found) == (["Schuhe", "Laterne"], {"repeat": 1})


def test_f21_two_different_ideas_for_one_occasion_both_stay() -> None:
    found = [idea("Kostüm nähen", anlass="Karneval"), idea("Umzug ansehen", anlass="Karneval")]
    assert ideas(*found) == (["Kostüm nähen", "Umzug ansehen"], {})
    there = {
        1: known("Kamelle kaufen", occasion="Karneval", stand="rejected")
    }  # what a parent has rejected still locks
    assert ideas(*found, known=there) == ([], {"repeat": 2})


@pytest.mark.parametrize("number", [-1, 0, -1000])
def test_f21_a_number_below_one_is_no_number_of_a_text(number: int) -> None:
    there = {number: known("Laterne")}
    assert not thinking.is_repeat(an_idea(same_as=number), there)
    assert ideas(idea("Schuhe"), idea("Mütze", gleich_wie=number)) == (["Schuhe", "Mütze"], {})
    assert thinking.is_repeat(an_idea(same_as=1), {1: known("Laterne")})


def test_f21_a_repeat_takes_no_place_among_the_ideas() -> None:
    there = {2: known("Schuhe", stand="rejected")}
    found = [idea("Neue Schuhe", gleich_wie=2), *(idea(f"Idee {n}") for n in "ABC")]
    assert ideas(*found, known=there) == (["Idee A", "Idee B", "Idee C"], {"repeat": 1})


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("Fru\u0308hstu\u0308ck", "Frühstück"),
        ("Fest \U0001f468\u200d\U0001f469\u200d\U0001f467 \u203c\ufe0f", "fest \U0001f468\U0001f469\U0001f467"),
        ("x" * 101, "x" * 100),
        ("ELTERNABEND  Kita", "Elternabend Kita"),
        ("Erika’s „Fest“ – heute", "Erika's Fest – heute"),
        ("寿司 essen 5′", "essen 5"),
    ],
)
def test_f37_the_same_title_in_another_spelling(typed: str, stored: str) -> None:
    assert thinking.is_repeat(Event(TARGET, None, typed), {1: known(stored)})
    assert thinking.is_repeat(Event(TARGET, None, stored), {1: known(typed)})


def test_f37_the_number_of_a_placeholder_does_not_count() -> None:
    titles = []
    for texts, title in ((("Mika", "Jonas"), "Fest mit KIND_1"), (("Lena und Mika",), "Fest mit KIND_2")):
        filtered = send(*texts, names=(Name("person", "Lena Muster", (), "kind", None), *NAMES))
        back = thinking.bring_back(filtered, plan_answer(titel=title), TODAY)
        assert back is not None
        titles.append(back["titel"])
    assert thinking.is_repeat(Event(TARGET, None, titles[0]), {1: known(titles[1])})


def test_f37_a_title_of_the_calendar_is_always_stored_and_found_again(store: sqlite3.Connection) -> None:
    signs = "aß Ä’‘´,,<<..  -–—„“”′″‼️ℹ️\u00ad\u200d\u202f\u0308\u0301👨☀️寿©⌀½²°\n\t"
    for n in range(300):  # another mix each time, up to 129 characters
        raw = "Fest " + "".join(signs[(n * 7919 + i * i * (n + 3)) % len(signs)] for i in range(1 + n * 37 % 129))
        title = thinking.entry_title(raw)
        assert thinking.entry_title(title) == title and 0 < len(title) <= 100
        number = memory.propose(
            store, replace(BASE, occasion=title), created_by=None, private=False, health=False, now=0
        )
        assert number is not None
        found = memory.entry(store, "shared", number)
        assert found is not None and isinstance(found.content, Plan) and found.content.occasion == title
        there = Known(found.content.title, found.content.occasion, TARGET, None, "proposed")
        assert thinking.is_repeat(Event(TARGET, None, raw), {1: there})


def test_the_occasion_set_by_the_code_stays_whatever_claude_calls_it() -> None:
    event = Subject(origin="outlook", day=TARGET, occasion="Elternabend \u203c\ufe0f" + "x" * 120)
    thought = good(event, anlass="Kita")
    assert thought.plan.occasion == thinking.entry_title(event.occasion or "") != "Kita"
    assert thought.plan.origin == "outlook"
    assert read(replace(event, occasion="寿司"), anlass="Kita") is None  # nothing of the title can be stored


# ---- F32: how much is known --------------------------------------------------------------------------------------

FOURTEEN = "Wir wollen im Herbst mit den Kindern und Freunden in ein kleines Haus fahren"


@pytest.mark.parametrize(
    ("subject", "little"),
    [
        (Subject(origin="outlook", day=TARGET, occasion="Hochzeit"), True),
        (Subject(origin="text", letter="Am 11. November ist Laternenfest."), False),
        (Subject(origin="person", order=FOURTEEN), True),
        (Subject(origin="person", order=FOURTEEN + " – "), True),
        (Subject(origin="person", order=FOURTEEN + " bitte"), False),
        (Subject(origin="outlook", occasion="Hochzeit", note="früher anfangen"), False),
        (Subject(origin="outlook", occasion="Hochzeit", answers=("wir gehen beide",)), True),
        (Subject(origin="outlook", occasion="Hochzeit", answers=("Ja.", FOURTEEN, FOURTEEN)), True),
        (Subject(origin="outlook", occasion="Hochzeit", answers=("Ja.", FOURTEEN + " bitte")), False),
        (Subject(origin="outlook", occasion="Hochzeit", letter=" ", note="", answers=("", " ")), True),
    ],
)
def test_f32_only_what_belongs_to_the_event_counts_as_known(subject: Subject, little: bool) -> None:
    assert len(FOURTEEN.split()) == 14
    assert thinking.known_sentence(subject) == (thinking.LITTLE_KNOWN if little else thinking.MORE_KNOWN)


# ---- F36: the same title several times ---------------------------------------------------------------------------


def on(title: str, *days: int, last: int | None = None) -> list[CalendarEntry]:
    return [
        CalendarEntry(TARGET + timedelta(d), None if last is None else TARGET + timedelta(last), title) for d in days
    ]


def shape(entries: list[CalendarEntry]) -> list[tuple[int, int | None, str, int, int | None]]:
    """(day, last day, title, count, every) with days counted from TARGET."""
    return [
        ((e.day - TARGET).days, None if e.last_day is None else (e.last_day - TARGET).days, e.title, e.count, e.every)
        for e in thinking.merged(entries, TARGET)
    ]


@pytest.mark.parametrize(
    ("entries", "want"),
    [
        (on("Schwimmen", *range(0, 56, 7)), [(0, None, "Schwimmen", 8, 7)]),
        (on("Schwimmen", 0, 7, 14, 28, 35), [(0, None, "Schwimmen", 5, 7)]),
        (on("Schwimmen", 0, 3, 7, 10, 14, 17), [(0, None, "Schwimmen", 6, None)]),
        (on("Schwimmen", 0, 7, 14, 16), [(0, None, "Schwimmen", 3, 7), (16, None, "Schwimmen", 1, None)]),
        (on("Kurs", 0, 10, 20), [(0, None, "Kurs", 3, 10)]),
        (
            on("Kita geschlossen", 0, 14),
            [(0, None, "Kita geschlossen", 1, None), (14, None, "Kita geschlossen", 1, None)],
        ),
        (on("Schwimmen", 0, 7, 14, 15, 21, 28), [(0, None, "Schwimmen", 5, 7), (15, None, "Schwimmen", 1, None)]),
        # unevenly spaced is no weekly series: each day is judged
        (on("Kita geschlossen", 0, 14, 35, 42), [(d, None, "Kita geschlossen", 1, None) for d in (0, 14, 35, 42)]),
        (on("Schwimmen", 0, 14, 21, 35), [(d, None, "Schwimmen", 1, None) for d in (0, 14, 21, 35)]),
        # what is over does not count
        (on("Schwimmen", -35, -28, -21, -14, 7, 14), [(7, None, "Schwimmen", 2, 7)]),
        (on("Schwimmen", -14, -7, 0), [(0, None, "Schwimmen", 1, 7)]),
        (on("Schwimmen", -21, -14, -7), []),
        (on("Dienstreise", -2, -1, 0, 1), [(-2, 1, "Dienstreise", 1, None)]),  # has begun
        (on("Elternabend", -30, 3), [(3, None, "Elternabend", 1, None)]),
        (on("Kita geschlossen", 0, 14, 35), [(d, None, "Kita geschlossen", 1, None) for d in (0, 14, 35)]),
        (on("Dienstreise", 0, 1), [(0, 1, "Dienstreise", 1, None)]),
        (on("Dienstreise", 0, 1, 2, 3), [(0, 3, "Dienstreise", 1, None)]),
        (on("Urlaub", 0, last=7) + on("Urlaub", 8, last=9), [(0, 9, "Urlaub", 1, None)]),
        (on("Urlaub", 0, last=7) + on("urlaub ", 2), [(0, 7, "Urlaub", 1, None)]),
        (on("Fest", 5, 5), [(5, None, "Fest", 1, None)]),
        (on("Fest", 5, last=3), [(5, None, "Fest", 1, None)]),
        (
            on("B", 5) + on("A", 5) + on("C", 1),
            [(1, None, "C", 1, None), (5, None, "B", 1, None), (5, None, "A", 1, None)],
        ),
        ([], []),
    ],
)
def test_f36_merging(entries: list[CalendarEntry], want: list[Any]) -> None:
    assert shape(entries) == want
    if entries and entries[0].title != "B":
        assert shape(entries[::-1]) == want


def journeys(*days: int, nights: int = 2, title: str = "Dienstreise") -> list[CalendarEntry]:
    return [entry for d in days for entry in on(title, d, last=d + nights)]


@pytest.mark.parametrize(
    ("entries", "want"),
    [
        (journeys(*range(1, 57, 7)), [(1, 3, "Dienstreise", 8, 7)]),
        (journeys(*range(1, 57, 14), nights=1), [(1, 2, "Dienstreise", 4, 14)]),  # every other weekend
        # three single days in a row, every week, are the same thing
        ([e for d in (1, 8, 15) for e in on("Dienstreise", d, d + 1, d + 2)], [(1, 3, "Dienstreise", 3, 7)]),
        (journeys(1, 8), [(1, 3, "Dienstreise", 1, None), (8, 10, "Dienstreise", 1, None)]),
        (journeys(1, 8, 20), [(d, d + 2, "Dienstreise", 1, None) for d in (1, 8, 20)]),
        (journeys(1, 5, 8, 12, 15, 19, nights=1), [(1, 2, "Dienstreise", 6, None)]),  # twice a week
        (journeys(1, 11, 21), [(1, 3, "Dienstreise", 3, 10)]),
        # another length, or a day beside it, is another appointment
        (
            journeys(1, 8, 15) + journeys(22, nights=4) + on("Dienstreise", 30),
            [(1, 3, "Dienstreise", 3, 7), (22, 26, "Dienstreise", 1, None), (30, None, "Dienstreise", 1, None)],
        ),
        # what has begun stands for itself, what is over does not count
        (journeys(-15, -8, -1, 6, 13), [(-1, 1, "Dienstreise", 1, None), (6, 8, "Dienstreise", 2, 7)]),
        (journeys(-21, -14, -7), []),
    ],
)
def test_v11_several_days_that_repeat_are_one_series(entries: list[CalendarEntry], want: list[Any]) -> None:
    assert shape(entries) == want
    assert shape(entries[::-1]) == want


def test_f36_no_entry_is_lost() -> None:
    for n in range(1, 400):
        bits = n * 0x9E3779B97F4A7C15
        days = [d for d in range(56) if bits >> d & 1 and (bits >> d + 3 & 1 or n % 3)]
        found = thinking.merged(on("Schwimmen", *days), TARGET)
        singles = sum(e.count * (((e.last_day or e.day) - e.day).days + 1) for e in found)
        assert singles == len(days)


def test_f36_the_last_day_of_the_calendar_is_no_error() -> None:
    entries = [CalendarEntry(date.max, None, "Fest"), CalendarEntry(date.max, None, "Fest")]
    assert [e.day for e in thinking.merged(entries, TARGET)] == [date.max]


def test_f36_the_rest_of_a_series_stays_locked() -> None:
    course = on("Schwimmen", *range(0, 63, 7))
    there = {1: Known("Schwimmsachen richten", "Schwimmen", TARGET, None, "rejected")}
    for week in range(9):  # also when two dates are left, and one
        (event,) = thinking.merged(course, TARGET + timedelta(7 * week))
        assert event.day == TARGET + timedelta(7 * week) and thinking.is_repeat(event, there)


def test_f36_next_sunday_the_series_is_still_locked() -> None:
    (first,) = thinking.merged(on("Schwimmen", *range(0, 56, 7)), TARGET)
    there = {1: Known("Schwimmsachen richten", "Schwimmen", first.day, None, "rejected")}
    (later,) = thinking.merged(on("Schwimmen", *range(7, 63, 7)), TARGET)
    assert thinking.is_repeat(later, there)
    (much_later,) = thinking.merged(on("Schwimmen", *range(189, 245, 7)), TARGET)
    assert not thinking.is_repeat(much_later, there)


UNITS = (
    "Uhr h kg g cm km m ml l Std Min Stunde Stunden Minute Minuten Sekunde Sekunden Woche Wochen Tage Tagen Monate "
    "Monaten Jahre Jahren Kilo Gramm Liter Meter Zentimeter Kilometer Euro Cent Prozent Grad Kinder Personen"
)


@pytest.mark.parametrize("unit", UNITS.split())
def test_f12_a_number_in_front_of_a_unit_is_no_day(unit: str) -> None:
    assert thinking.days_in(f"ab 1.5 {unit}", TODAY) == thinking.days_in("", TODAY)
    assert thinking.days_in("ab 1.5 Anmeldung", TODAY)


def test_f35_only_a_day_to_come_is_missing() -> None:
    order = replace(THEATER, order="Am 13.9.2026, 14.9.2026 und 15.9.2026 war oder ist etwas")
    assert (TODAY.month, TODAY.day) == (9, 14) and good(order).missing == (TODAY + timedelta(1),)


def test_f15_the_step_for_questions_stands_only_alone() -> None:
    running = replace(THEATER, confirmed=True)
    assert [s.text for s in good(running).plan.steps] == ["Karten kaufen"]
    assert [s.text for s in good(running, schritte=[]).plan.steps] == ["Offene Fragen klären"]


def test_f12_the_given_days_are_days() -> None:
    subject = Subject(origin="person", order="Anmeldung bis 1.10.", fixed_days=(NOV_6,))
    assert thinking.given_days(subject, TODAY) == {date(2026, 10, 1), NOV_6}


# ---- the recognition of F22: a present between the parents -------------------------------------------------------

SHARED, UNCLEAR = None, thinking.UNCLEAR
ELSE, CLEAR = "jemand anderes", "kein Geschenk"


@pytest.mark.parametrize("rule", sorted({c.rule for c in gift_table.cases()}))
def test_f22_the_table(rule: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sentence x Claude's answer x parents listed, written by hand; `python tests/gift_table.py` prints the counts."""
    is_health = lru_cache(maxsize=1 << 14)(privacy.is_health)  # the rows ask it for the same few texts
    monkeypatch.setattr(privacy, "is_health", lambda text, names: is_health(text, tuple(names)))
    rows = [c for c in gift_table.cases() if c.rule == rule]
    assert [(c.listed, c.claim, c.text) for c in rows if gift_table.got(c) != c.want] == []
    assert {c.want for c in rows} == ({"P"} if rule.startswith("3") else {"P", "S"})  # both ways are in it


@pytest.mark.parametrize(
    ("text", "claim", "want"),
    [
        ("Etwas besorgen", JONAS.name, (JONAS,)),
        ("Etwas besorgen", "beide", (ERIKA, JONAS)),
        ("Etwas besorgen", "unklar", UNCLEAR),
        ("Geschenk für Jonas besorgen", CLEAR, (JONAS,)),
        ("Geschenk für Jonas besorgen", ELSE, (JONAS,)),
        ("Geschenk für Papa besorgen", CLEAR, (JONAS,)),  # his nickname
        ("Jonas besorgt das Geschenk für Erika", ERIKA.name, (ERIKA,)),
        ("Geschenke für Erika und Jonas", "beide", (ERIKA, JONAS)),
        ("Geschenke für Erika und Jonas", CLEAR, (ERIKA, JONAS)),
        ("Geschenk für den armen müden Jonas", CLEAR, (JONAS,)),
        ("Geschenke für Mika und den armen müden Jonas", CLEAR, (JONAS,)),
        *((f"Geschenke für Mika {a} Jonas", CLEAR, (JONAS,)) for a in ("und", "oder", "sowie", ",", "&", "+", "/")),
        ("Geschenk für euch beide", "beide", (ERIKA, JONAS)),
        # the text and Claude do not agree, or the text leaves it open: only the giver may know
        ("Jonas besorgt das Geschenk für Erika", CLEAR, UNCLEAR),
        ("Geschenk für Erika", JONAS.name, UNCLEAR),
        ("Mit Erika essen gehen", JONAS.name, UNCLEAR),
        ("Geschenke für Erika und Jonas", JONAS.name, UNCLEAR),
        ("Geschenk für Mama", JONAS.name, UNCLEAR),
        ("Geschenk für Frau Muster", CLEAR, UNCLEAR),
        ("Geschenk für Frau Muster", JONAS.name, UNCLEAR),
        ("Mama bekommt einen Gutschein", JONAS.name, UNCLEAR),
        ("Erikas Geschenk verstecken", CLEAR, UNCLEAR),
    ],
)
def test_f22_for_whom_a_present_is(text: str, claim: str, want: tuple[Name, ...]) -> None:
    assert thinking.claimed_gift([text], NAMES, claim) == want


SECRETS = (
    *("Das bleibt geheim, Erika", "Heimlich mit Erika treffen", "Erika bitte nichts verraten", "Wer verrät es Erika?"),
    *("Psst, Erika", "Kein Wort zu Erika", "Erika darf es nicht wissen", "Erika soll nichts wissen"),
    *("Erika soll nichts von dem ganzen Plan wissen", "Dass Erika nichts weiß", "Erika soll nichts erfahren"),
    *("Damit Erika nichts erfährt", "Erika soll nichts bemerken", "Erika soll nichts merken"),
    *("Erika soll nichts mitbekommen", "Erika soll nichts mitkriegen", "Erika hat nichts mitgekriegt"),
    *("Erika nichts sagen", "Erika nichts gesagt", "Erika nichts weitersagen", "Erika nichts erzählen"),
    *("Erika soll nichts sehen", "Dass ihr nichts seht, Erika", "Damit Erika nichts sieht", "Erika soll nichts ahnen"),
    *("Erika weiß noch nichts", "Erika weiß bisher davon noch nichts", "Erika ahnt noch nichts"),
    *("Erika sagen wir nichts", "Sag Erika bitte noch nichts", "Sag es Erika nicht"),
    *("Erika bekommt davon nichts mit", "Erika kriegt nichts mit", "Erika bekommt bisher davon noch nichts mit"),
    *("Erika bekommt es nicht mit", "Erika bekommt nichts davon mit"),
)


@pytest.mark.parametrize("text", SECRETS)
def test_f22_each_word_for_a_secret_beside_a_parent(text: str) -> None:
    assert thinking.gift_for([text], NAMES) == UNCLEAR
    if not text.startswith(("Psst", "Dass ihr")):  # there an unknown word or "ihr" may be a parent too
        assert thinking.gift_for([text.replace("Erika", "Mika")], NAMES) is SHARED


@pytest.mark.parametrize("text", ["Erika kauft nichts", "Erika weiß den Weg", "Nichts vergessen, Erika", "Erika sagen"])
def test_f22_words_that_are_near_a_secret(text: str) -> None:
    assert thinking.gift_for([text], NAMES) is SHARED


@pytest.mark.parametrize(
    "word",
    "Schenkel Schenkels Schenkeln Oberschenkel Unterschenkel ausschenken ausgeschenkt einschenken eingeschenkt".split(),
)
def test_f22_a_thigh_and_a_drink_are_no_present(word: str) -> None:
    assert thinking.gift_for([f"Etwas {word}"], NAMES) is SHARED
    assert thinking.gift_for([f"Etwas {word} und Geschenk"], NAMES) == UNCLEAR


OWN_DAYS = (
    *(f"Erikas {day}" for day in ("Geburtstag", "Namenstag", "Ehrentag", "Party", "Feier", "Fest", "Jubiläum")),
    *("Wegen Erikas Festes", "Erika und ihre Feste", "Erika bei Festen", "Erikas Fests", "Erika geb. 20.6."),
    *("Erika wird 40", "Ich werde 40, Erika", "Erika wurde 40", "Erikas 40. steht an", "Mika wird 7 mit Erika"),
    *("Silberhochzeit", "Silberne Hochzeit", "Goldene Hochzeit", "Hochzeitsjubiläum", "Muttertag", "Vatertag"),
    *("Geburtstag der Frau", "Geburtstag von der Frau", "Geburtstag des Mannes", "Geburtstag von dem Mann"),
    *("Geburtstag vom Mann", "Hochzeitstag", "Jahrestag", "Kennenlerntag", "Valentinstag"),
)
OTHER_DAYS = (
    *("Kindergeburtstag mit Erika", "Feiertag mit Erika", "Erikas Festplatte", "Erika kommt bis 10. Januar"),
    *("Erikas 10.10. mit Mika", "Erika wird Trainerin", "Hochzeit von Mika", "Geburtstag", "Fest"),
)


@pytest.mark.parametrize(("day", "own"), [*((d, True) for d in OWN_DAYS), *((d, False) for d in OTHER_DAYS)])
def test_f22_each_word_for_the_day_of_a_parent(day: str, own: bool) -> None:
    want = UNCLEAR if own else SHARED
    assert thinking.claimed_gift(["Geschenk besorgen"], NAMES, ELSE, day=[day]) == want


@pytest.mark.parametrize("day", ["Muttertag", "Vatertag", "Hochzeitstag"])
def test_f22_a_present_for_such_a_day_is_for_a_parent(day: str) -> None:
    assert thinking.claimed_gift([f"Geschenk zum {day}"], NAMES, ELSE) == UNCLEAR


@pytest.mark.parametrize("word", "dich mich dir mir Frau Herr Herrn Mann beide beiden mein unser ihre".split())
def test_f22_a_word_that_may_be_a_parent_behind_the_receiver(word: str) -> None:
    assert thinking.gift_for([f"Geschenk für Mika, {word} fragen"], NAMES) == UNCLEAR
    assert thinking.gift_for([f"Geschenk für Mika, morgen {word}"], NAMES) == UNCLEAR
    assert thinking.gift_for(["Geschenk für Mika, morgen fragen"], NAMES) is SHARED


@pytest.mark.parametrize("word", "Oma Opa Omi Opi Tante Onkel Frau Herr Familie Dr".split())
def test_f8_a_word_for_kin_may_be_a_name(word: str) -> None:
    person = Name("person", f"{word} Berta", (), "verwandte", None)  # so "Berta" is hers, but the word alone is not
    assert [w for form in thinking._called(person) for w in form if len(form) == 1] == ["Berta"]
    assert thinking._has_birthday(f"Geburtstag von {word} Berta", person)
    assert not thinking._has_birthday(f"Geburtstag von {word} Hilde", person)


BIRTHDAY = date(2026, 11, 4)  # of Mika, and here of three others
SAME_DAY = (
    Name("person", "Opa Hans Peters", ("Kleine Maus", "Zwockel", "Knuffel Zwockel"), "verwandte", BIRTHDAY),
    Name("person", "Erika", (), "elternteil", BIRTHDAY),
    Name("person", "Max", ("Keks",), "bekannt", None),
)


@pytest.mark.parametrize(
    ("title", "is_his"),
    [
        *((f"Geburtstag {form}", True) for form in ("Mika", "Hans", "Hans Peters", "Kleine Maus", "Knuffel Zwockel")),
        *((f"{form} hat Geburtstag", True) for form in ("Mama", "Mami", "Mutti", "Papa", "Papi", "Vati")),
        ("Geburtstag Mika, abends feiern", True),
        ("Geburtstag Mika, Oma backt", True),
        ("Mikas 5. Geburtstag", True),
        ("Geburtstag", False),
        ("Mika feiert", False),
        ("Geburtstag Oma Erna", False),  # on another day
        ("Geburtstag Mika und Keks", False),  # an ordinary word, but here somebody is called so
        ("Geburtstag Mika und Kühn", False),  # a name, though there is such a word in small letters
        ("Geburtstag Mika und Paul", False),
    ],
)
def test_f8_the_calendar_has_a_birthday_that_moss_has_stored(title: str, is_his: bool) -> None:
    assert thinking.is_stored_birthday(Event(BIRTHDAY, None, title), (*NAMES, *SAME_DAY)) is is_his


def test_f8_mama_is_a_parent_and_a_title_is_no_part_of_a_name() -> None:
    assert not thinking.is_stored_birthday(Event(BIRTHDAY, None, "Mama hat Geburtstag"), NAMES)
    assert thinking._called(PRACTICE) == [["Dr", ".", "Fuchs"], ["Fuchs"]]


def test_no_value_can_be_changed() -> None:
    values = [
        v for v in vars(thinking).values() if hasattr(v, "__dataclass_params__") and v.__module__ == "moss.thinking"
    ]
    assert len(values) > 15 and all(v.__dataclass_params__.frozen and not v.__dataclass_params__.repr for v in values)


@pytest.mark.parametrize(
    ("day", "own"),
    [
        # the feast is Mika's if he stands right there, and then nobody else within two words, across any sign
        ("Geburtstag vom Mika planen und Jonas fragen", False),
        ("Geburtstag Mika, danach Jonas abholen", True),
        ("Mikas Geburtstag heute planen, Jonas fragen", False),
        ("Erika fragen wegen Mika: Geburtstag", True),
        ("Jonas, Mika Geburtstag", True),
        ("Jonas. Mika Geburtstag", True),
        ("Geburtstag Mika. Jonas kommt", True),
        ("Geburtstag Mika, Jonas kommt", True),
        ("Jonas kommt, Mika wird 7", True),
        ("Kuchen für den Geburtstag Mika backen und Jonas fragen", False),
        ("Papageschenk zum Geburtstag", True),
    ],
)
def test_f22_a_feast_is_that_of_somebody_else_only_if_no_parent_is_near(day: str, own: bool) -> None:
    want = UNCLEAR if own else SHARED
    assert thinking.claimed_gift(["Geschenk besorgen"], NAMES, ELSE, day=[day]) == want


def test_f22_an_unknown_name_near_a_feast_may_be_the_missing_parent() -> None:
    one = tuple(n for n in NAMES if n is not ERIKA)
    for text, want in (
        ("Geburtstag Mika. Anna kommt", UNCLEAR),
        ("Geburtstag Mika, danach kommt dann wohl Anna", SHARED),
    ):
        assert thinking.claimed_gift(["Geschenk für Mika"], one, ELSE, day=[text]) == want


@pytest.mark.parametrize(
    ("title", "part", "tells"),
    [
        ("Konzertkarten", "Ein Konzert", True),
        ("Ein Konzert", "Konzertkarten", True),
        ("Ein Bett", "Unter das Bett legen", True),  # four letters are enough
        ("Ein Tee", "Tee kochen", False),
        ("Plan 2027", "Karten 2027", False),
        ("Ein Wiedersehen", "Wieder anrufen", False),  # "wieder" tells nothing, so its beginning does not either
        ("Hans besuchen", "Etwas mit Hans", False),  # a name on the list, also with an s of its own
        ("Mikas Tee", "Mikas Kuchen", False),
        ("Ein Fest", "Kuchen", False),
    ],
)
def test_f22_which_words_of_a_title_tell_a_private_part(title: str, part: str, tells: bool) -> None:
    names = (*NAMES, Name("person", "Opa Hans", (), "verwandte", None))
    reader = thinking._Reader(names)
    assert thinking._tells_it(reader.read(title), [reader.read(part)], set(), names) is tells


def test_f22_a_plan_for_both_parents_names_nobody() -> None:
    both = [step(f"Etwas für ELTERNTEIL_{n}", geschenk_fuer=f"ELTERNTEIL_{n}") for n in (1, 2)]
    thought = thinking.read_plan(
        thinking.bring_back(
            send("Theater mit Jonas und Erika"), plan_answer(titel="Abend mit Erika", schritte=both), TODAY
        )
        or {},
        replace(THEATER, order=""),
        NAMES,
        TODAY,
    )
    assert thought is not None and set(thought.step_gifts) == {(ERIKA,), (JONAS,)} and thought.gift == UNCLEAR
    day = good(
        Subject(origin="outlook", day=TARGET, occasion="Hochzeitstag"),
        titel="Hochzeitstag mit Erika",
        schritte=[step("Kette holen", geschenk_fuer="unklar")],
    )
    assert (day.gift, day.why_private) == (UNCLEAR, "title")


def test_f22_the_title_of_the_presents() -> None:
    def title(*receivers: Any) -> str:
        return thinking._gift_title(good().plan, receivers)

    assert title((JONAS,)) == "Geschenk für Jonas Muster"
    assert title((JONAS,), (ERIKA, JONAS)) == "Geschenk für Jonas Muster und Erika Muster"
    assert title((JONAS,), UNCLEAR) == title(UNCLEAR) == title() == "Geschenke: Theater"


@pytest.mark.parametrize(
    ("said", "title", "may"),
    [
        ("Theater mit Erika", "Abend mit Erika", True),
        ("Theater mit Erika", "Abend mit Jonas", False),
        ("Theater mit Erika", "Abend mit Erika und Jonas", False),
        ("Theater mit Erika", "Abend mit Mama", True),  # the writer has named a parent
        ("Theater", "Abend mit Mama", False),
        ("Theater", "Theater", True),
        ("Theater mit Mika", "Theater mit Mika", True),
        ("Mama fragen", "Abend mit Mama", True),
        ("Mama fragen", "Abend mit Erika", False),
    ],
)
def test_f22_a_writer_reads_the_names_he_wrote(said: str, title: str, may: bool) -> None:
    assert thinking._Said([said], NAMES).may_read(replace(good().plan, title=title, occasion="Fest")) is may


def test_f22_a_name_both_parents_have_names_nobody() -> None:
    both = [Name("person", n, ("Schnecke",), "elternteil", None) for n in ("Erika", "Jonas")]
    said = thinking._Said(["Schnecke fragen"], both)
    assert said.parents == [frozenset(both)] and said.named == frozenset()
    assert thinking._Said(["Schnecke und Jonas"], both).named == {both[1]}


def test_f22_a_first_name_that_a_parent_shares_names_nobody() -> None:
    grandpa = Name("person", "Opa Hans", ("Jonas",), "verwandte", None)
    assert thinking.gift_for(["Geschenk für Jonas"], (*NAMES, grandpa)) == UNCLEAR
    assert thinking.gift_for(["Geschenk für Jonas Muster"], (*NAMES, grandpa)) == (JONAS,)


def test_f22_an_empty_list_of_names_keeps_every_present_private() -> None:
    assert thinking.claimed_gift(["Geschenk für Anna"], (), ELSE) == UNCLEAR
    assert thinking.gift_for(["Baum kaufen"], ()) is SHARED


def test_f22_asked_and_never_asked_cannot_be_mixed_up() -> None:
    text = ["Geschenk für Mika"]
    assert thinking.gift_for(text, NAMES) is SHARED
    for claim in (CLEAR, "unklar", ""):
        assert thinking.claimed_gift(text, NAMES, claim) == UNCLEAR
    with pytest.raises(TypeError):
        thinking.gift_for(text, NAMES, CLEAR)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        thinking.claimed_gift(text, NAMES)  # type: ignore[call-arg]


def test_f22_both_parents_are_named_only_if_both_are_listed() -> None:
    one = tuple(n for n in NAMES if n is not ERIKA)
    assert thinking.claimed_gift(["Etwas besorgen"], one, "beide") == UNCLEAR


@pytest.mark.parametrize(("name", "typed"), [("René", "Rene"), ("Änni", "Aenni"), ("Zoë", "Zoe")])
def test_f22_a_name_in_another_spelling(name: str, typed: str) -> None:
    parent = Name("person", name, (), "elternteil", None)
    for text in (f"Geschenk für {typed}", f"Geschenk für {name}"):
        assert thinking.gift_for([text], (parent, JONAS, MIKA)) == (parent,)


def test_f22_the_work_grows_with_the_length_and_not_faster() -> None:
    """Counted are the lines of the module that run, not seconds: a busy machine changes nothing."""
    for bit in ("Geschenk für Mika und für Mika und ", "für ", "für die liebe ", "Mika, ", "Geschenk ", "Erikas "):
        steps = [lines_run(lambda n=n, bit=bit: thinking.gift_for([(bit * n)[:n]], NAMES)) for n in (2500, 10_000)]
        assert steps[1] < 5 * steps[0], bit


def test_f22_the_order_is_read_once_and_not_for_each_part() -> None:
    def lines(order: str, parts: int) -> int:
        steps = [step("Karten kaufen") for _ in range(parts)]
        return lines_run(lambda: good(replace(THEATER, order=order), schritte=steps))

    long = "Weihnachten planen. " * 400
    assert lines(long, 12) - lines("Theater", 12) < 1.1 * (lines(long, 1) - lines("Theater", 1))


def lines_run(call: Any) -> int:
    count = 0

    def trace(frame: Any, event: str, arg: object) -> Any:
        nonlocal count
        if frame.f_code.co_filename != thinking.__file__:
            return None
        count += event == "line"
        return trace

    before = sys.gettrace()
    sys.settrace(trace)
    try:
        call()
    finally:
        sys.settrace(before)
    return count


P2 = "Weihnachten planen: Geschenke besorgen und die Feiertage mit Oma Erna und der Familie von Jonas aufteilen."
CHRISTMAS = {"titel": "Weihnachten", "anlass": "Weihnachten"}


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ({"order": P2}, None),
        ({"order": "Überraschung für Erika planen"}, "secret"),
        ({"letter": "Überraschung für Erika planen"}, "secret"),
        ({"order": "Jonas backt", "answers": ("Es wird eine Überraschung",)}, "secret"),  # anywhere in what was said
        ({"order": "Jonas backt", "letter": "Es wird eine Überraschung"}, "secret"),
        ({"order": "Es wird eine Überraschung", "letter": "Jonas backt"}, "secret"),
        ({"order": "Geschenk für Erika"}, "order"),
        ({"answers": ("Geschenk für Erika",)}, "order"),
        ({"letter": "Geschenk für Erika"}, "letter"),
        ({"occasion": "Konzert, Erika soll nichts wissen"}, "secret"),  # the title of a calendar entry
        ({"order": "Geschenke besorgen", "answers": ("Karten für Erika",)}, None),  # not one sentence
    ],
)
def test_f22_the_plan_says_why_it_is_private(said: dict[str, Any], why: str | None) -> None:
    thought = good(replace(THEATER, **({"order": ""} | said)), **CHRISTMAS)
    assert (thought.gift is not SHARED, thought.why_private) == (why is not None, why)


@pytest.mark.parametrize(
    ("said", "claim", "want"),
    [
        ({"order": "Überraschung für Erika planen"}, CLEAR, (ERIKA,)),
        ({"order": "Überraschung für Erika planen"}, "ELTERNTEIL_1", UNCLEAR),  # Claude's number is wrong
        ({"letter": "Überraschung für Erika: Konzertkarten"}, "ELTERNTEIL_1", UNCLEAR),
        ({"answers": ("Das Geschenk ist für Erika, Konzertkarten",)}, "ELTERNTEIL_1", UNCLEAR),
        ({"occasion": "Geschenk für Erika"}, "ELTERNTEIL_1", UNCLEAR),
        ({"answers": ("Geschenke besorgen",)}, "ELTERNTEIL_1", UNCLEAR),  # nobody is named
        ({"letter": "Überraschung für Erika und Jonas"}, "ELTERNTEIL_1", UNCLEAR),
        ({"letter": "Überraschung für Erika und Jonas"}, "beide", (ERIKA, JONAS)),
        ({"letter": "Hallo Erika, eine Überraschung für Jonas"}, "ELTERNTEIL_1", (JONAS,)),
        ({"answers": ("Das Geschenk ist für Jonas",)}, "ELTERNTEIL_1", (JONAS,)),
        ({"order": "Abend mit Erika"}, "ELTERNTEIL_1", (JONAS,)),  # no present is named there
        ({"letter": "Überraschung für Erika planen"}, CLEAR, (ERIKA,)),
        ({"order": "Es wird eine Überraschung", "letter": "Etwas für Erika"}, CLEAR, UNCLEAR),
        ({"order": "Erika soll nichts wissen"}, "ELTERNTEIL_1", UNCLEAR),  # a secret counts like a present
        ({"order": "Geschenk für Erika"}, CLEAR, (ERIKA,)),
        ({"letter": "Geschenk für Erika"}, CLEAR, (ERIKA,)),
        ({"order": "Geschenk für Mama"}, CLEAR, UNCLEAR),
    ],
)
def test_f22_for_whom_a_whole_plan_is(said: dict[str, Any], claim: str, want: tuple[Name, ...]) -> None:
    assert good(replace(THEATER, **({"order": ""} | said)), **CHRISTMAS, geschenk_fuer=claim).gift == want


@pytest.mark.parametrize("who", [ERIKA, JONAS])
@pytest.mark.parametrize(
    ("said", "named"),
    [
        ({"order": "Geburtstag von Erika und Jonas"}, ()),
        ({"order": "Geburtstag von Erika", "letter": "Geburtstag von Jonas"}, ()),
        ({"order": "Geburtstag von Erika"}, (ERIKA,)),
    ],
)
def test_f22_the_day_of_two_parents_names_nobody(said: dict[str, Any], named: tuple[Name, ...], who: Name) -> None:
    step = {"text": f"Geschenk für {who.name}", "tag": TODAY, "ersetzt": None, "geschenk_fuer": who.name}
    back = {"titel": "Feier", "anlass": "Feier", "art": "anlass", "zieltag": TODAY, "geschenk_fuer": ELSE}
    back |= {"warum_jetzt": {"text": "", "geschenk_fuer": CLEAR}, "schritte": [step], "fragen": []}
    thought = thinking.read_plan(back, replace(THEATER, day=TODAY, **said), NAMES, TODAY)
    assert thought is not None and thought.step_gifts == ((who,) if who in named else UNCLEAR,)


def test_f22_a_receiver_does_not_stand_in_the_next_sentence() -> None:
    assert thinking.claimed_gift(["Geschenk für Samstag. Erika fragen"], NAMES, "unklar") == UNCLEAR
    assert thinking.claimed_gift(["Geschenk für Erika. Karten holen"], NAMES, "unklar") == (ERIKA,)


def test_f22_an_unknown_name_in_the_order_may_be_the_missing_parent() -> None:
    back = thinking.bring_back(send("Theater"), plan_answer(**CHRISTMAS), TODAY)
    assert back is not None
    order = replace(THEATER, order="Geschenk für Anna abholen")
    for names, why in ((NAMES, None), (tuple(n for n in NAMES if n is not ERIKA), "order")):
        thought = thinking.read_plan(back, order, names, TODAY)
        assert thought is not None and thought.why_private == why


@pytest.mark.parametrize(
    ("titel", "anlass", "claim", "want", "why"),
    [
        ("Weihnachten", "Weihnachten", CLEAR, SHARED, None),
        ("Weihnachten", "Weihnachten", ELSE, SHARED, None),
        ("Weihnachten", "Weihnachten", "ELTERNTEIL_1", (JONAS,), "claude"),
        ("Weihnachten", "Weihnachten", "beide", UNCLEAR, "claude"),
        ("Weihnachten", "Weihnachten", "unklar", UNCLEAR, "claude"),
        ("Weihnachten", "Weihnachten", "ELTERNTEIL_2", UNCLEAR, "claude"),  # not in this request
        ("Für ELTERNTEIL_1", "Überraschung zum Geburtstag", ELSE, (JONAS,), "title"),
        ("Kochkurs für ELTERNTEIL_1", "Geschenk", ELSE, (JONAS,), "title"),
        ("Wochenende planen", "Geschenk für ELTERNTEIL_1", ELSE, (JONAS,), "title"),
        ("Abend zu zweit", "Überraschung", CLEAR, UNCLEAR, "title"),
        ("Geschenke besorgen", "Weihnachten", CLEAR, UNCLEAR, "title"),
        ("Geschenke besorgen", "Weihnachten", ELSE, SHARED, None),
    ],
)
def test_f22_title_and_claude_make_the_whole_plan_private(
    titel: str, anlass: str, claim: str, want: tuple[Name, ...] | None, why: str | None
) -> None:
    thought = good(titel=titel, anlass=anlass, geschenk_fuer=claim)
    if claim == "beide":
        want = (ERIKA, JONAS)
    assert (thought.gift, thought.why_private) == (want, why)


def test_f22_christmas_is_a_shared_plan_with_private_parts() -> None:
    thought = good(
        replace(THEATER, order=P2),
        **CHRISTMAS,
        schritte=[
            step("Baum kaufen"),
            step("Geschenke für die Kinder besorgen", geschenk_fuer=ELSE),
            step("Geschenke besorgen"),
            step("Geschenk für ELTERNTEIL_1", geschenk_fuer="ELTERNTEIL_1"),
            step("Kette beim Juwelier abholen", geschenk_fuer="beide"),
        ],
        fragen=[question("Wer kocht?"), question("Was schenkt ihr euch?")],
        warum_jetzt="Geschenke sind oft früh weg.",
    )
    assert thought.gift is SHARED
    assert thought.step_gifts == (SHARED, SHARED, UNCLEAR, (JONAS,), (ERIKA, JONAS))
    assert thought.question_gifts == (SHARED, UNCLEAR)
    assert thought.why_now == ""  # shown to both


def test_a_reason_that_is_too_long_is_left_out() -> None:
    assert good(warum_jetzt="Bald " * 99 + "jetzt").why_now == "Bald " * 99 + "jetzt"
    assert good(warum_jetzt="Bald " * 99 + "jetzt!").why_now == ""


def test_f22_the_reason_has_a_receiver_of_its_own() -> None:
    why = "Geschenke sind oft früh weg."
    for whole in (CLEAR, ELSE):
        assert good(**CHRISTMAS, geschenk_fuer=whole, warum_jetzt=why, warum_fuer=ELSE).why_now == why
        assert good(**CHRISTMAS, geschenk_fuer=whole, warum_jetzt=why).why_now == ""
        # no word for a present: only Claude can say it
        karten = "Die Konzertkarten für {} sind schnell weg."
        assert (
            good(
                **CHRISTMAS, geschenk_fuer=whole, warum_jetzt=karten.format("ELTERNTEIL_1"), warum_fuer="ELTERNTEIL_1"
            ).why_now
            == ""
        )
        assert good(**CHRISTMAS, geschenk_fuer=whole, warum_jetzt=karten.format("alle")).why_now == karten.format(
            "alle"
        )
    assert good(**CHRISTMAS, geschenk_fuer="unklar", warum_jetzt=why).why_now == why  # the whole plan is private


@pytest.mark.parametrize(
    ("day", "claim", "want"),
    [
        ("Geburtstag von ELTERNTEIL_1", "ELTERNTEIL_1", (JONAS,)),
        ("Geburtstag von Erika", "ELTERNTEIL_1", UNCLEAR),  # the numbers mixed up: Erika would be told as the giver
        ("Geburtstag von ELTERNTEIL_1", "beide", UNCLEAR),
        ("Geburtstag von ELTERNTEIL_1 und Erika", "beide", UNCLEAR),
        ("Geburtstag meiner Frau", "ELTERNTEIL_1", UNCLEAR),
        ("Geburtstag meiner Frau und ELTERNTEIL_1", "ELTERNTEIL_1", UNCLEAR),
        ("Muttertag", "ELTERNTEIL_1", UNCLEAR),  # moss does not know who is the mother
        ("Vatertag für ELTERNTEIL_1", "ELTERNTEIL_1", (JONAS,)),
        ("Hochzeitstag", "ELTERNTEIL_1", (JONAS,)),
        ("Hochzeitstag", "beide", (ERIKA, JONAS)),
        ("Geburtstag von KIND_1", "ELTERNTEIL_1", (JONAS,)),
    ],
)
def test_f22_the_receiver_is_the_one_of_the_day(day: str, claim: str, want: tuple[Name, ...]) -> None:
    for texts in ({"titel": day, "anlass": "Feier"}, {"titel": "Feier", "anlass": day}):
        for text in ("Geschenk besorgen", "Tisch bestellen"):
            assert good(**texts, schritte=[step(text, geschenk_fuer=claim)]).step_gifts == (want,)
        assert good(**texts, geschenk_fuer=claim).gift == want


def test_f8_f26_the_instruction_asks_for_the_day_and_for_the_number_of_a_moved_step() -> None:
    text = " ".join(durchdenken.SYSTEM.split())
    assert "Steht nirgends, an welchem Tag das Vorhaben ist, dann ist eine der Fragen die nach dem Tag." in text
    assert "einen anderen Tag, dann nenne ihn mit dem neuen Tag und mit seiner Nummer in ersetzt." in text


def test_f22_the_instruction_names_the_days_of_the_parents() -> None:
    text = " ".join(durchdenken.SYSTEM.split())
    assert '"Geschenke einpacken" zu Weihnachten oder zum Festtag eines Kindes' in text
    own = "Wird ein Elternteil ein Jahr älter oder ist es sein Festtag, dann steht bei jedem Geschenk der Platzhalter"
    assert own in text  # the door's tests forbid the name of its field "Geburtstag" here
    assert "titel und anlass nennen nie ein Geschenk oder eine Überraschung" in text
    week = " ".join(wochenausblick.SYSTEM.split())
    assert "titel und anlass nennen nie ein Geschenk" in week
    assert "Am Geburtstag oder Festtag eines Elternteils steht bei jedem Geschenk der Platzhalter" in week


def test_f22_a_question_and_the_reason_know_the_day_too() -> None:
    found = [question("Wer packt die Geschenke ein?", geschenk_fuer=ELSE)]
    why = "Geschenke sind oft früh weg."
    thought = good(titel="Muttertag", anlass="Feier", fragen=found, warum_jetzt=why, warum_fuer=ELSE)
    assert thought.gift is SHARED and thought.question_gifts == (UNCLEAR,) and thought.why_now == ""
    assert good(titel="Geschenke zum Muttertag", geschenk_fuer=ELSE).why_private == "title"


def test_f22_an_idea_knows_its_day() -> None:
    found = [
        idea("Geschenk basteln", anlass="Muttertag", geschenk_fuer=ELSE),
        idea("Tisch bestellen", anlass="Geburtstag von Erika", geschenk_fuer="ELTERNTEIL_1"),
        idea("Kuchen backen", anlass="Vatertag", geschenk_fuer=ELSE),
        idea("Geschenk einpacken", anlass="Geburtstag von Mika", geschenk_fuer=ELSE),
    ]
    assert ideas(*found) == (["Kuchen backen", "Geschenk einpacken"], {"unclear": 2})


def test_f22_an_idea_knows_the_day_in_the_calendar() -> None:
    found = [idea("Feier im Mai", warum_jetzt="Geschenke sind früh weg.", geschenk_fuer=ELSE), idea("Tisch bestellen")]
    day = date(2026, 10, 10)
    for event in (Event(day, None, "Geburtstag Erika"), Event(day - ONE_DAY, day + ONE_DAY, "Erika hat Geburtstag")):
        assert ideas(*found, calendar=[event]) == (["Tisch bestellen"], {"unclear": 1})
    for event in (Event(day, None, "Geburtstag Mika"), Event(day + ONE_DAY, None, "Geburtstag Erika")):
        assert ideas(*found, calendar=[event]) == (["Feier im Mai", "Tisch bestellen"], {})


@pytest.mark.parametrize("where", ["order", "letter", "occasion"])
def test_f22_a_harmless_title_does_not_hide_the_day(where: str) -> None:
    steps = [
        step("Geschenke einpacken", geschenk_fuer=ELSE),
        step("Kette abholen", geschenk_fuer="ELTERNTEIL_1"),
        step("Tisch bestellen"),
        step("ELTERNTEIL_2 ablenken"),
    ]
    said = {where: "Geburtstag von Erika planen"}
    subject = replace(THEATER, **({"order": ""} | said))
    back = thinking.bring_back(
        send("Jonas und Erika"), plan_answer(titel="Feier", anlass="Feier", schritte=steps), TODAY
    )
    assert back is not None
    thought = thinking.read_plan(back, subject, NAMES, TODAY)
    # Claude's number is that of Jonas: the wrong one, so nobody is named
    # the occasion of the calendar becomes the one of the plan, and there Erika can be read
    assert thought is not None and thought.gift == ((ERIKA,) if where == "occasion" else SHARED)
    assert thought.step_gifts == (UNCLEAR, UNCLEAR, SHARED, UNCLEAR)


PARTY = ("Torte mit dem Namen von ELTERNTEIL_1 abholen", "ELTERNTEIL_1 ablenken", "Tisch bestellen", "Mit Erika backen")


@pytest.mark.parametrize(
    ("titel", "anlass", "present", "private"),
    [
        ("Feier", "Geburtstag von ELTERNTEIL_1", "ELTERNTEIL_1", (0, 1)),
        ("Feier", "Geburtstag von ELTERNTEIL_1", "unklar", (0, 1)),
        ("Namenstag von ELTERNTEIL_1", "Feier", "ELTERNTEIL_1", (0, 1)),
        ("Hochzeitstag", "Feier", "ELTERNTEIL_1", (0, 1, 3)),  # the day of both
        *(
            (day, "Feier", "ELTERNTEIL_1", (0, 1, 3))
            for day in ("Muttertag", "Vatertag", "Jahrestag", "Valentinstag", "Kennenlerntag", "Hochzeitstage")
        ),
        ("Besuch von ELTERNTEIL_1", "Feier", "ELTERNTEIL_1", (0, 1)),  # who celebrates is not worked out
        ("Besuch von ELTERNTEIL_1", "Theater", "ELTERNTEIL_1", ()),  # no day of theirs
        ("Feier", "Geburtstag von ELTERNTEIL_1", CLEAR, ()),  # nobody plans a present
        ("Feier", "Geburtstag von ELTERNTEIL_1", ELSE, ()),
        ("Feier", "Geburtstag von Erika", "ELTERNTEIL_1", (3,)),  # somebody gets a present, moss cannot say who
        ("Feier", "Geburtstag von KIND_1", "ELTERNTEIL_1", ()),
        ("Weihnachten", "Weihnachten", "ELTERNTEIL_1", ()),
    ],
)
def test_f22_on_a_parents_own_day_the_name_alone_tells(
    titel: str, anlass: str, present: str, private: tuple[int, ...]
) -> None:
    steps = [*(step(text) for text in PARTY), step("Kette abholen", geschenk_fuer=present)]
    thought = good(titel=titel, anlass=anlass, schritte=steps)
    # a parent in the title or the occasion, and something in the plan is private: then all of it is
    told = any(name in titel + anlass for name in ("ELTERNTEIL_1", "Erika")) and present not in (CLEAR, ELSE)
    assert (thought.gift is not SHARED) is told and thought.why_private == ("title" if told else None)
    assert tuple(n for n, gift in enumerate(thought.step_gifts[:-1]) if gift is not SHARED) == private


def test_f22_on_such_a_day_a_named_receiver_stays_named() -> None:
    steps = [step("Geschenk für ELTERNTEIL_1", geschenk_fuer="ELTERNTEIL_1"), step("ELTERNTEIL_1 ablenken")]
    thought = good(titel="Feier", anlass="Geburtstag von ELTERNTEIL_1", schritte=steps)
    assert thought.step_gifts == ((JONAS,), UNCLEAR)


@pytest.mark.parametrize("day", ["Geburtstag von Mika planen. Jonas hat Spätschicht.", "Mikas Geburtstag"])
@pytest.mark.parametrize("where", ["order", "letter", "occasion", "titel", "anlass"])
def test_f22_the_feast_of_a_child_keeps_its_presents_shared(where: str, day: str) -> None:
    def marks(text: str) -> tuple[Any, ...]:
        steps = [step("Geschenke einpacken", geschenk_fuer=ELSE), step("Tisch bestellen")]
        answer = {"titel": "Nachmittag", "anlass": "Nachmittag", "schritte": steps}
        said = {} if where in answer else {where: text}
        back = thinking.bring_back(
            send("Mika und Jonas"), plan_answer(**answer | ({} if said else {where: text})), TODAY
        )
        assert back is not None
        thought = thinking.read_plan(back, replace(THEATER, **({"order": ""} | said)), NAMES, TODAY)
        assert thought is not None
        return thought.step_gifts

    assert marks(day) == (SHARED, SHARED)
    assert marks("Geburtstag von Jonas planen. Mika hat Turnen.") == (UNCLEAR, SHARED)
    assert marks("Geburtstag von Mika und Jonas planen.") == (UNCLEAR, SHARED)
    assert marks("Geburtstag am Samstag planen. Jonas hat Spätschicht.") == (UNCLEAR, SHARED)


@pytest.mark.parametrize(
    ("titel", "steps", "want"),
    [
        ("Weihnachten mit Karten für ELTERNTEIL_1", [step(geschenk_fuer="ELTERNTEIL_1")], (JONAS,)),
        ("Weihnachten mit ELTERNTEIL_1", [step(geschenk_fuer="ELTERNTEIL_1"), step(geschenk_fuer="unklar")], UNCLEAR),
        ("Weihnachten mit ELTERNTEIL_1", [step()], SHARED),
        ("Weihnachten mit KIND_1", [step(geschenk_fuer="ELTERNTEIL_1")], SHARED),
    ],
)
def test_f22_a_parent_in_the_title_makes_a_plan_with_a_private_part_private(
    titel: str, steps: list[dict[str, Any]], want: Any
) -> None:
    assert good(titel=titel, anlass="Winter", schritte=steps).gift == want
    assert good(titel="Winter", anlass=titel, schritte=steps).gift == want


@pytest.mark.parametrize(
    ("titel", "anlass", "private"),
    [
        ("Weihnachten mit Konzertkarten", "Weihnachten", True),
        ("Weihnachten", "Weihnachten mit Konzertkarten", True),
        ("Weihnachten und Konzert", "Weihnachten", True),  # the beginning of a word is enough
        ("Weihnachten", "Weihnachten", False),  # the word of the occasion itself tells nothing
        ("Weihnachten mit Mika", "Weihnachten", False),
        ("Weihnachten unter allen", "Weihnachten", False),
        ("Weihnachten am Kamin", "Weihnachten", False),
    ],
)
def test_f22_a_title_that_shares_a_word_with_a_private_part_makes_all_private(
    titel: str, anlass: str, private: bool
) -> None:
    kauf = step("Konzertkarten unter Mikas Bett legen, zu Weihnachten", geschenk_fuer="ELTERNTEIL_1")
    order = Subject(origin="person", order="Weihnachten planen")
    thought = good(order, titel=titel, anlass=anlass, schritte=[step("Baum holen"), kauf])
    assert (thought.gift, thought.why_private) == (((JONAS,), "title") if private else (SHARED, None))
    assert thought.is_secret
    open_step = step("Konzertkarten kaufen")
    assert good(order, titel=titel, anlass=anlass, schritte=[open_step]).is_secret is False
    # a word it shares only with a step both may read tells nothing
    baum = good(order, titel="Weihnachten mit Baum", anlass=anlass, schritte=[step("Baum holen"), kauf])
    assert (baum.gift is SHARED) is ("Konzert" not in anlass)
    # a word of the occasion in the calendar has been read by both already
    calendar = Subject(origin="outlook", day=TARGET, occasion=titel)
    assert good(calendar, titel=titel, schritte=[kauf]).gift is SHARED


def test_f22_the_reason_is_not_shown_beside_a_private_part() -> None:
    assert good(titel="Fest", anlass="Fest", schritte=[step(geschenk_fuer="unklar")]).why_now == ""
    assert good(titel="Fest", anlass="Fest", fragen=[question(geschenk_fuer="unklar")]).why_now == ""


def test_one_very_long_word_does_not_hold_moss_up() -> None:
    start = time.perf_counter()
    for day in (
        "Erika " + "a" * 100_000,
        "Erika " * 8_000 + "Feier " * 50,
        "Erika, " + "Mika, " * 8_000 + "Geburtstag",
    ):
        thinking.claimed_gift(("Geschenk einpacken",), NAMES, ELSE, day=(day,))
    assert time.perf_counter() - start < 5


def test_f22_mama_may_be_the_one_of_the_day() -> None:
    steps = [step("Mama ablenken"), step("Kette abholen", geschenk_fuer="ELTERNTEIL_1")]
    thought = good(titel="Feier", anlass="Geburtstag von ELTERNTEIL_1", schritte=steps)
    assert thought.step_gifts == (UNCLEAR, (JONAS,))


def test_f22_a_surname_counts_only_if_nobody_shares_it() -> None:
    def private(text: str, *names: Name) -> bool:
        return thinking.claimed_gift((text,), names, "jemand anderes") is not SHARED

    koch = replace(ERIKA, name="Erika Koch", spitznamen=())
    assert private("Geschenk mit Koch besorgen", koch, JONAS)
    assert not private("Geschenk mit Muster besorgen", koch, JONAS, MIKA)
    two = replace(ERIKA, spitznamen=()), replace(JONAS, spitznamen=())
    assert not private("Geschenk mit Muster besorgen", *two)  # two are enough
    assert private("Geschenk mit Erika besorgen", *two)


def test_f22_a_surname_with_a_title_names_nobody() -> None:
    koch = replace(ERIKA, name="Erika Koch")
    for text in ("Geschenk für Frau Muster", "Geschenk für Herrn Muster", "Geschenk für Herr Koch"):
        assert thinking.claimed_gift((text,), (koch, JONAS), "unklar") == UNCLEAR
        assert thinking.claimed_gift((text,), (koch, JONAS), JONAS.name) == UNCLEAR
        assert thinking.gift_for((text,), (koch, JONAS)) == UNCLEAR


def test_f22_a_title_is_no_first_name() -> None:
    names = (replace(ERIKA, name="Frau Erika Muster"), replace(JONAS, name="Herr Jonas Muster"))
    assert thinking.claimed_gift(("Geschenk mit Frau Sommerfeld besorgen",), names, "jemand anderes") is SHARED
    assert thinking.claimed_gift(("Geschenk mit Herr Winter besorgen",), names, "jemand anderes") is SHARED
    assert thinking.claimed_gift(("Geschenk mit Erika besorgen",), names, "jemand anderes") is not SHARED


def test_f22_a_list_with_odd_or_no_names_breaks_nothing() -> None:
    text = ("Mika's Geschenk besorgen",)  # the single s must not count as the ending of an empty name
    odd = replace(ERIKA, spitznamen=("",)), replace(JONAS, name=", Jonas")
    assert thinking.claimed_gift(text, (*odd, MIKA), "jemand anderes") is SHARED
    assert thinking.gift_for(("Mika's Fest",), ()) is SHARED


def test_f22_a_receiver_that_was_not_in_the_request_is_unclear() -> None:
    answer = plan_answer(schritte=[step(geschenk_fuer="ELTERNTEIL_2"), step(geschenk_fuer="beide")])
    back = thinking.bring_back(send("Theater mit Jonas"), answer, TODAY)
    assert back is not None and [s["geschenk_fuer"] for s in back["schritte"]] == ["unklar", "beide"]


def test_f22_an_idea_is_judged_whole_and_told_to_nobody_when_unclear() -> None:
    back = thinking.bring_back(
        send("Mika und Jonas und Erika", run="wochenausblick"),
        outlook_answer(
            idea("Abend planen", warum_jetzt="Ein Geschenk für ELTERNTEIL_1 fehlt."),
            idea("Geschenk für Mama", geschenk_fuer=ELSE),
            idea("Kette kaufen", geschenk_fuer="ELTERNTEIL_2"),
            idea("Abend zu zweit", anlass="Überraschung"),
            idea("Geschenk besorgen", geschenk_fuer=ELSE),
        ),
        TODAY,
    )
    assert back is not None
    kept, dropped = thinking.read_ideas(back, {}, (), NAMES, TODAY)
    assert [(i.title, i.gift) for i in kept] == [
        ("Abend planen", (JONAS,)),
        ("Kette kaufen", (ERIKA,)),
        ("Geschenk besorgen", None),
    ]
    assert dropped == {"unclear": 2}


# ---- the values --------------------------------------------------------------------------------------------------


def test_the_marks_stay_beside_the_steps_that_stay() -> None:
    steps = [
        step(ersetzt=4),
        step(tag="2026-01-01", ersetzt=5),
        step("Schuhe putzen", ersetzt=6),
        step("Tasche packen"),
    ]
    thought = good(schritte=steps)
    assert thought.replaces == (4, 6, None) and len(thought.step_gifts) == len(thought.plan.steps) == 3


INSIDE = (
    *(thinking._Text, thinking._Reader, thinking._Part, thinking._Sheet, thinking._Said, thinking._Asked),
    thinking._Running,
    thinking._DamagedError,
    thinking._Written,
)


def test_no_value_shows_its_content() -> None:
    values = [good(), THEATER, known("Theater"), an_idea(), Event(TARGET, None, "Theater"), *on("Theater", 0)]
    values += [thinking.Order("Theater", "person", TARGET, False), thinking.Result(why_now="Theater")]
    event, left = Event(TARGET, None, "Theater"), thinking.Leftover("Theater", TARGET, "health", None)
    block = thinking.Block((event,), True)
    values += [left, block, thinking.Week((block,), (event,), (left,)), thinking.Judged(None, (event,), rest=(left,))]
    values += [thinking.Choice((event,), (left,)), thinking.Prepared(text="Theater", gaps=("Theater",))]
    values += thinking.spans_in("vom 10.10. bis 12.10.", TODAY)
    ours = {t for t in vars(thinking).values() if isinstance(t, type) and t.__module__ == "moss.thinking"}
    assert {type(v) for v in values} | {*INSIDE, thinking.Back} == ours
    assert not any(word in repr(v) for v in values for word in ("Theater", "2026", "10, 10", "Schulstart"))


@pytest.mark.parametrize(
    ("text", "beside", "want"),
    [
        ("Baum kaufen", "Weihnachtsgeschenke", SHARED),  # tells nothing that the title does not
        ("Kette für Jonas", "Weihnachtsgeschenke", (JONAS,)),
        ("Kette für Rosine", "Weihnachtsgeschenke", UNCLEAR),  # an unknown word may be a parent
        ("Kette für Jonas", "Geburtstag Mika", SHARED),
        ("Geschenk für Jonas", "Geburtstag Mika", (JONAS,)),
        ("Geschenk für Mika", "Geburtstag Mika", SHARED),
        ("nichts verraten", "Fest mit Jonas", UNCLEAR),
    ],
)
def test_f22_a_new_text_beside_a_shared_one(text: str, beside: str, want: tuple[Name, ...]) -> None:
    assert thinking.gift_beside(text, [beside], NAMES) == want
