"""Part V5, task 2: the checking rules (plan rows F12 to F21, F32, F36, F37 and the recognition of F22).

Every answer of Claude here is written by hand in the shape the JSON reader gives; none was recorded.
"""

import ast
import re
import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import fields, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import gift_table
import pytest
from thinking_world import (
    ERIKA,
    JONAS,
    MIKA,
    NAMES,
    TODAY,
    idea,
    outlook_answer,
    plan_answer,
    question,
    send,
    step,
)

from moss import memory, thinking
from moss.memory import Plan, Step
from moss.privacy import Name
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
    *found: dict[str, Any], known: dict[int, Known] | None = None, today: date = TODAY
) -> tuple[list[str], dict[str, int]]:
    """(titles that stay, what was dropped and why)."""
    back = thinking.bring_back(send("Mika und Jonas", run="wochenausblick"), outlook_answer(*found), today)
    assert back is not None
    kept, dropped = thinking.read_ideas(back, known or {}, NAMES, today)
    return [i.title for i in kept], dict(dropped)


# ---- F12, F13: what is a deadline --------------------------------------------------------------------------------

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
    assert thinking.is_given_date(NOV_6, subject, TODAY)
    assert not thinking.is_given_date(NOV_6 + timedelta(1), subject, TODAY)
    assert not thinking.is_given_date(date(2027, 11, 6), subject, TODAY)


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
    assert not thinking.is_given_date(day, subject, TODAY)


def test_f12_a_subject_has_no_place_for_what_never_makes_a_deadline() -> None:
    """Circumstances, days of measuring and other plans cannot be handed in, so they cannot become a deadline."""
    names = [f.name for f in fields(Subject)]
    assert names == [
        "origin",
        "day",
        "last_day",
        "occasion",
        "order",
        "letter",
        "note",
        "answers",
        "fixed_days",
        "confirmed",
    ]


def test_f12_the_target_named_by_a_person_may_be_today() -> None:
    assert thinking.is_given_date(TODAY, Subject(origin="outlook", day=TODAY), TODAY)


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
    assert read(later, schritte=[], fragen=[]) is None and read(schritte=[]) is None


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
    bad = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name.split(".")[0] in ("datetime", "time")]
        elif isinstance(node, ast.ImportFrom) and node.module in ("datetime", "time"):
            bad += [a.name for a in node.names if a.name not in ("date", "timedelta")]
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
    found = [idea("Schuhe"), idea("SCHUHE"), idea("Neue Stiefel", anlass="Schuhe"), idea("Laterne")]
    assert ideas(*found) == (["Schuhe", "Laterne"], {"repeat": 2})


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
        (Subject(origin="outlook", occasion="Hochzeit", answers=("wir gehen beide",)), False),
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
        (on("Schwimmen", 0, 14, 21, 35), [(0, None, "Schwimmen", 4, 7)]),
        (on("Schwimmen", -35, -28, -21, -14, 7, 14), [(7, None, "Schwimmen", 6, 7)]),  # two are left
        (on("Schwimmen", -14, -7, 0), [(0, None, "Schwimmen", 3, 7)]),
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


# ---- the recognition of F22: a present between the parents -------------------------------------------------------

ONE, NONE = tuple(n for n in NAMES if n is not ERIKA), tuple(n for n in NAMES if n.rolle != "elternteil")
SHARED, UNCLEAR = None, thinking.UNCLEAR
SAFE_SIDE = (2460, 14)  # of the generated table: parts, whole plans


@pytest.mark.parametrize(
    ("texts", "both", "one", "none"),
    [
        # a receiver moss knows, who is no parent, is named as the receiver
        (("Geschenk für Mika besorgen", "Weihnachten"), SHARED, SHARED, SHARED),
        (("Geschenke für Mika und Oma Erna besorgen",), SHARED, SHARED, SHARED),
        (("Für Mika und Oma Erna ein Geschenk besorgen",), SHARED, SHARED, SHARED),
        (("Geschenk für die Kinder besorgen",), SHARED, SHARED, SHARED),
        (("Mikas Geschenk einpacken", "Weihnachten"), SHARED, SHARED, SHARED),
        (("Mika bekommt ein Geschenk",), SHARED, SHARED, SHARED),
        (("Geschenk für die liebe Oma besorgen",), SHARED, SHARED, SHARED),
        (("Annas Geschenk für Mika einpacken",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika", "Geschenk einpacken"), SHARED, SHARED, SHARED),
        (("Geschenke für die Erzieherinnen der Kita Sonnenschein",), SHARED, SHARED, SHARED),
        (("Etwas besorgen", "Geschenk für Mika Muster"), SHARED, SHARED, SHARED),  # what Claude claims
        # the whole plan is the feast of such a person
        (("Geschenk besorgen", "Geburtstag Mika"), SHARED, SHARED, SHARED),
        (("Geschenk besorgen", "Geburtstag von Mika planen. Etwa 8 Kinder kommen."), SHARED, SHARED, SHARED),
        (("Geschenk besorgen", "Oma Ernas Geburtstag"), SHARED, SHARED, SHARED),
        (("Geschenk mit Oma Erna aussuchen", "Geburtstag von Mika"), SHARED, SHARED, SHARED),
        # a parent who gives
        (("Jonas holt das Geschenk ab", "Geburtstag Mika"), SHARED, SHARED, UNCLEAR),
        (("Jonas besorgt das Geschenk für Mika",), SHARED, SHARED, SHARED),
        # strangers with a title, a wedding, a children's party: no parent, once both parents are listed
        (("Abschiedsgeschenk für Frau Sommerfeld besorgen",), SHARED, UNCLEAR, UNCLEAR),
        (("Geschenk für Herrn Sommerfeld",), SHARED, UNCLEAR, UNCLEAR),
        (("Geschenk besorgen", "Hochzeit Sommerfeld"), SHARED, UNCLEAR, UNCLEAR),
        (("Geschenk für Paul besorgen", "Kindergeburtstag bei Paul"), SHARED, UNCLEAR, UNCLEAR),
        (("Geschenk für Frau Muster",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für meine Frau",), UNCLEAR, UNCLEAR, UNCLEAR),
        # nobody is proven
        (("Geschenk besorgen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenke besorgen", "Weihnachten"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Überraschungsabend planen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk mit Mika basteln", "Weihnachten"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk in der Kita basteln",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika besorgen, Überraschung vorbereiten",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Babysitter für Mika suchen wegen der Überraschung",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mikas Papa",), UNCLEAR, UNCLEAR, UNCLEAR),
        # a name nobody has listed
        (("Geschenk für Anna",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk besorgen", "Geburtstag Anna"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika besorgen", "Geburtstag Anna"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika und Anna besorgen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika, Anna und Paul besorgen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Annas Geschenk verstecken", "Geburtstag Mika"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika besorgen, Gutschein Anna",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Mika, Anna bekommt auch ein Geschenk",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Jonas besorgt das Geschenk für Anna",), UNCLEAR, UNCLEAR, UNCLEAR),
        # the parents
        (("Geschenk für Jonas besorgen", "Weihnachten"), (JONAS,), (JONAS,), UNCLEAR),
        (("Geschenk für Jonas Muster besorgen",), (JONAS,), (JONAS,), UNCLEAR),
        (("Geschenke für Mika und Jonas kaufen",), (JONAS,), (JONAS,), UNCLEAR),
        (("Erikas Geschenk verstecken",), (ERIKA,), UNCLEAR, UNCLEAR),
        (("Kleingeschenke für Jonas",), (JONAS,), (JONAS,), UNCLEAR),
        (("Geburtstagsüberraschung für Jonas",), (JONAS,), (JONAS,), UNCLEAR),
        (("Jonas bekommt einen Gutschein",), (JONAS,), (JONAS,), UNCLEAR),
        (("Geschenk besorgen", "Geburtstag Jonas"), (JONAS,), (JONAS,), UNCLEAR),
        (("Was wünscht sich Jonas?",), (JONAS,), (JONAS,), UNCLEAR),
        (("Jonas besorgt das Geschenk für Erika",), (ERIKA,), UNCLEAR, UNCLEAR),
        (("Geschenk für Jonas besorgen", "Geburtstag Erika"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Jonas besorgen, Überraschung vorbereiten",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk mit Jonas kaufen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenk für Papa besorgen",), (JONAS,), (JONAS,), UNCLEAR),
        (("Geschenk für Mama besorgen",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Geschenke für Erika und Jonas kaufen",), (ERIKA, JONAS), UNCLEAR, UNCLEAR),
        (("Geschenk für beide Eltern",), (ERIKA, JONAS), UNCLEAR, UNCLEAR),
        (("Geschenke füreinander besorgen",), (ERIKA, JONAS), UNCLEAR, UNCLEAR),
        (("Geschenk besorgen", "Hochzeitstag"), (ERIKA, JONAS), UNCLEAR, UNCLEAR),
        (("Geschenk besorgen", "Muttertag"), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Muttertagsgeschenk für Mika basteln",), UNCLEAR, UNCLEAR, UNCLEAR),
        (("Papageschenk mit Mika basteln", "Geburtstag Mika"), UNCLEAR, UNCLEAR, UNCLEAR),
        # no present at all
        (("Karten für Anna kaufen",), SHARED, SHARED, SHARED),
        (("Saft wird eingeschenkt, Jonas hilft",), SHARED, SHARED, SHARED),
        (("Glückwunschkarte für Erika schreiben",), SHARED, SHARED, SHARED),
        (("Wunschtermin mit Jonas abstimmen",), SHARED, SHARED, SHARED),
        (("Was wünscht ihr euch zum Essen?", "Sommerfest"), SHARED, SHARED, SHARED),
        ((), SHARED, SHARED, SHARED),
    ],
)
def test_f22_recognition(
    texts: tuple[str, ...], both: tuple[Name, ...] | None, one: tuple[Name, ...] | None, none: tuple[Name, ...] | None
) -> None:
    for order in (texts, texts[::-1]):  # no text counts more than another
        assert [thinking.gift_for(order, names) for names in (NAMES, ONE, NONE)] == [both, one, none]


@pytest.mark.parametrize(
    "texts",
    [
        # Skeptic M1
        ("Für Oma Erna eine Karte kaufen und Erika ein Geschenk besorgen",),
        ("Für die Kinder ist alles da, nun Erikas Geschenk besorgen",),
        ("Für die Kita Kuchen backen und Jonas mit Konzertkarten überraschen",),
        ("Für Mika ist alles da, das Geschenk von Erika fehlt noch: Jonas besorgen",),
        ("Erikas Geschenk für Mikas Feier und Jonas sein Geschenk verstecken",),
        ("Schuhe", "Für Mika ist alles besorgt, das Geschenk für den Tag von Erika noch nicht."),
        # Skeptic M2, Security M2
        ("Für Erika", "Überraschung zum Geburtstag"),
        ("Kochkurs für Jonas", "Geschenk"),
        ("Wochenende planen", "Geschenk für Jonas"),
        ("Abend zu zweit", "Überraschung für Erika"),
        # Security M1, M4
        ("Geschenk mit Mika aussuchen", "Geburtstag Erika"),
        ("Geschenk in der Kita basteln", "Geburtstag von Jonas"),
        ("Überraschungsabend", "Abend", "Überraschung für Erika planen, sie darf nichts wissen"),
        # Security m1
        *((f"Geschenk für {who} besorgen", "Weihnachten") for who in ("dich", "ihn", "sie", "den Ehemann")),
        *((f"Geschenk für {who} besorgen", "Weihnachten") for who in ("die Ehefrau", "deine Liebste", "Muttern")),
        *(("Geschenk für Mika", day) for day in ("Jahrestag", "Kennenlerntag", "Hochzeitstage", "Valentin")),
        # Security m2
        ("Geschenk für Mika besorgen, Erika bekommt auch eins",),
        ("Geschenke für Mika, dann Erika",),
        ("Geschenk für Mika kaufen, Gutschein Erika",),
        ("Geschenk für Oma Erna und natürlich auch noch Erika",),
        # Security m3 and m5
        ("Etwas Schönes besorgen", "Geschenk für Mika Muster und Anna"),
        ("Etwas Schönes besorgen", "Geschenk für Mika Muster und Mama"),
        ("Gesche\u0332nk für Erika besorgen",),
    ],
)
def test_f22_no_finding_of_the_gates_is_shared(texts: tuple[str, ...]) -> None:
    for names in (NAMES, ONE, NONE):
        assert thinking.gift_for(texts, names) is not SHARED


@pytest.mark.parametrize(
    "texts",
    [
        ("Was schenkt ihr Mika?", "Geburtstag von Mika"),
        ("Das Geschenk verpacken", "Mikas Geburtstag"),
        ("Gibt es schon ein Geschenk?", "Geburtstag von Mika"),
        ("Geschenk für den Geburtstag von Mika besorgen",),
        ("Geschenk zum Geburtstag von Mika besorgen", "Oktober"),
        ("Gastgeschenke für die Kinder packen", "Geburtstag Mika"),
        ("Ideen für ein Geschenk sammeln", "Geburtstag von Mika"),
        ("Geschenk besorgen", "Geburtstag von Mika", "Mika wird fünf, da lohnt sich ein früher Anfang."),
        ("Abschiedsgeschenk für Frau Sommerfeld aussuchen", "Abschiedsfeier Kita Sonnenschein"),
        ("Geschenk für das Brautpaar besorgen", "Hochzeit Sommerfeld"),
        ("Was soll das Geschenk kosten?", "Hochzeit Sommerfeld"),
        ("Geschenk für Oma Erna besorgen", "Weihnachten"),
    ],
)
def test_f22_everyday_presents_stay_shared(texts: tuple[str, ...]) -> None:
    assert thinking.gift_for(texts, NAMES) is SHARED


@pytest.mark.parametrize(
    "texts",
    [
        ("Geschenk zum Geburtstag von Erika besorgen",),
        ("Geschenk für den Geburtstag von Anna besorgen",),
        ("Geschenk zum Geburtstag besorgen",),
        ("Überraschungsabend planen. Für Mika Babysitter suchen.",),
        ("Mit Erika essen gehen", "Überraschung besorgen", "Geschenk für Mika"),
        ("Mit Erika essen gehen", "Geschenk besorgen", "Geschenk für Mika"),
        ("Geschenk für Mika basteln", "Muttertag"),
        ("Geschenk für Mika besorgen, nichts der Mama verraten",),
        ("Geschenk für Oma", "Erika darf nichts wissen"),
        ("Geburtstag von Mika", "Überraschung für ihn"),
        ("Geschenk für die Kinder und Schatz",),
        ("Mika bastelt Jonas ein Geschenk",),
        ("Geschenk für Mika, du bekommst auch eins",),
    ],
)
def test_f22_and_these_do_not(texts: tuple[str, ...]) -> None:
    assert thinking.gift_for(texts, NAMES) is not SHARED


def test_f22_a_first_name_that_a_parent_shares() -> None:
    grandpa = Name("person", "Opa Jonas", (), "verwandte", None)
    child = Name("person", "Jonas Beispiel", (), "kind", None)
    for more in ((grandpa,), (child,), (grandpa, child)):
        names = (*NAMES, *more)
        assert thinking.gift_for(["Geschenk für Jonas"], names) == UNCLEAR
        assert thinking.gift_for(["Was wünscht sich Jonas?"], names) == UNCLEAR
        assert thinking.gift_for(["Geschenk für Jonas Muster"], names) == (JONAS,)
        assert thinking.gift_for(["Geschenk für Opa Jonas"], names) is SHARED
    assert thinking.gift_for(["Geschenk für Jonas Beispiel"], (*NAMES, child)) is SHARED
    twin = Name("person", "Jonas Muster", (), "kind", None)
    assert thinking.gift_for(["Geschenk für Jonas Muster"], (*NAMES, twin)) == UNCLEAR


@pytest.mark.parametrize(("name", "typed"), [("René", "Rene"), ("Änni", "Aenni"), ("Zoë", "Zoe")])
def test_f22_a_name_in_another_spelling(name: str, typed: str) -> None:
    parent = Name("person", name, (), "elternteil", None)
    for text in (f"Geschenk für {typed}", f"Geschenk für {name}"):
        assert thinking.gift_for([text], (parent, JONAS, MIKA)) == (parent,)


def test_f22_the_generated_table() -> None:
    """Receiver x helper x occasion x title x names listed; `python tests/gift_table.py` prints where."""
    total, where = gift_table.count()
    assert total["part", "unsafe"] == total["plan", "unsafe"] == 0
    assert total["part", "for a parent"] > 9000 and total["part", "for somebody else"] > 6000
    assert total["plan", "for a parent"] > 200 and total["plan", "for somebody else"] > 100
    # kept from both without need: only while a parent is missing, who may be "Frau Sommerfeld"
    assert {listed for _, _, listed, _, _ in where} == {"one"}
    assert (total["part", "safe side"], total["plan", "safe side"]) == SAFE_SIDE


def test_f22_the_work_grows_with_the_length_and_not_faster() -> None:
    """Counted are the lines of the module that run, not seconds: a busy machine changes nothing."""
    for bit in ("Geschenk für Mika und für Mika und ", "für ", "für die liebe ", "Mika, ", "Geschenk ", "Erikas "):
        steps = [lines_run(lambda n=n, bit=bit: thinking.gift_for([(bit * n)[:n]], NAMES)) for n in (2500, 10_000)]
        assert steps[1] < 5 * steps[0], bit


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


def test_f22_a_long_reason_is_not_judged_at_all() -> None:
    assert good(warum_jetzt="x" * 500).why_now == "x" * 500
    assert good(warum_jetzt="Geschenk für Mika und " * 100).why_now == ""


def test_f22_a_plan_marks_the_whole_and_each_part() -> None:
    thought = good(
        titel="Weihnachten",
        schritte=[
            step("Baum kaufen"),
            step("Geschenk für ELTERNTEIL_1 besorgen"),
            step("Etwas", geschenk_fuer="beide"),
        ],
        fragen=[question("Wer kocht?"), question("Was schenkt ihr ELTERNTEIL_1?")],
    )
    assert thought.gift is None
    assert thought.step_gifts == (None, (JONAS,), (ERIKA, JONAS)) and thought.question_gifts == (None, UNCLEAR)


PLAN = ("Weihnachten", "Weihnachten")
P2 = "Weihnachten planen: Geschenke besorgen und die Feiertage mit Oma Erna und der Familie von Jonas aufteilen."


@pytest.mark.parametrize(
    ("order", "both", "one", "none"),
    [
        # only presents in general, or for somebody who is no parent: the plan stays shared
        ("Weihnachten planen, Geschenke besorgen", SHARED, SHARED, SHARED),
        (P2, SHARED, SHARED, SHARED),
        ("Weihnachten mit Mika feiern und Geschenke besorgen", SHARED, SHARED, SHARED),
        ("Weihnachten planen, Geschenke für die Kinder besorgen", SHARED, SHARED, SHARED),
        ("Weihnachten planen", SHARED, SHARED, SHARED),
        # a present together with a parent or somebody unknown
        ("Überraschung für Erika planen, sie darf nichts wissen", (ERIKA,), UNCLEAR, UNCLEAR),
        ("Geschenk für Anna zum 2.5.", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Geschenk für Jonas besorgen", (JONAS,), (JONAS,), UNCLEAR),
        ("Weihnachten planen, Geschenke für Mika und Erika", (ERIKA,), UNCLEAR, UNCLEAR),
        ("Erika hat Geburtstag. Ein Geschenk wäre gut.", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Geschenk für dich besorgen", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Anna mit einem Ausflug überraschen", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Einen Abend zu zweit als Überraschung planen", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Muttertag planen, Geschenke besorgen", SHARED, SHARED, SHARED),
    ],
)
def test_f22_the_order_makes_the_whole_plan_private(
    order: str, both: tuple[Name, ...] | None, one: tuple[Name, ...] | None, none: tuple[Name, ...] | None
) -> None:
    assert [thinking.gift_for(PLAN, names, order=[order]) for names in (NAMES, ONE, NONE)] == [both, one, none]


@pytest.mark.parametrize(
    ("part", "both", "one", "none"),
    [
        ("Baum kaufen", SHARED, SHARED, SHARED),
        ("Mit Erika den Baum aussuchen", SHARED, SHARED, SHARED),
        ("Geschenke für die Kinder besorgen", SHARED, SHARED, SHARED),
        ("Geschenk für Oma Erna besorgen", SHARED, SHARED, SHARED),
        ("Geschenke besorgen", UNCLEAR, UNCLEAR, UNCLEAR),
        ("Geschenk für Jonas besorgen", (JONAS,), (JONAS,), UNCLEAR),
        ("Geschenk für Erika besorgen", (ERIKA,), UNCLEAR, UNCLEAR),
        ("Geschenk für Anna besorgen", UNCLEAR, UNCLEAR, UNCLEAR),
    ],
)
def test_f22_in_a_shared_plan_each_part_is_judged_alone(
    part: str, both: tuple[Name, ...] | None, one: tuple[Name, ...] | None, none: tuple[Name, ...] | None
) -> None:
    order = ["Weihnachten planen, Geschenke besorgen"]
    assert [thinking.gift_for((part, *PLAN), names, order=order) for names in (NAMES, ONE, NONE)] == [both, one, none]


def test_f22_christmas_is_a_shared_plan_with_private_parts() -> None:
    parts = ("Baum kaufen", "Geschenke für die Kinder besorgen", "Geschenke besorgen", "Geschenk für ELTERNTEIL_1")
    thought = good(
        replace(THEATER, order=P2),
        titel="Weihnachten",
        anlass="Weihnachten",
        schritte=[step(text) for text in parts],
        fragen=[question("Wer kocht?"), question("Was schenkt ihr euch?")],
        warum_jetzt="Geschenke sind oft früh weg.",
    )
    assert thought.gift is SHARED and thought.step_gifts == (SHARED, SHARED, UNCLEAR, (JONAS,))
    assert thought.question_gifts == (SHARED, UNCLEAR)
    assert thought.why_now == ""  # shown to both, and nobody can say whose present it speaks of


def test_f22_the_whole_plan_is_private_by_title_occasion_order_or_answer() -> None:
    assert good(titel="Geschenk für ELTERNTEIL_1").gift == (JONAS,)
    assert good(titel="Abend zu zweit", anlass="Überraschung für ELTERNTEIL_1").gift == (JONAS,)
    assert good(titel="Geschenke besorgen").gift == UNCLEAR
    order = replace(THEATER, order="Überraschung für Erika planen, sie darf nichts wissen")
    thought = good(order, titel="Überraschungsabend", anlass="Abend", schritte=[step("Tisch bestellen")])
    assert thought.gift == (ERIKA,) and thought.step_gifts == ((ERIKA,),)
    assert good(replace(THEATER, answers=("Das wird ein Geschenk für Jonas",))).gift == (JONAS,)
    birthday = Subject(origin="person", day=TARGET, order="Geburtstag von Mika planen. Etwa 8 Kinder kommen.")
    shared = good(birthday, titel="Feier", anlass="Geburtstag", schritte=[step("Geschenk besorgen")])
    assert shared.gift is SHARED and shared.step_gifts == (SHARED,)  # the order proves whose feast it is
    secret = good(replace(THEATER, order="Geschenke besorgen"), warum_jetzt="Ein Geschenk für ELTERNTEIL_1 fehlt noch.")
    assert secret.gift is SHARED and secret.why_now == ""


def test_f22_an_idea_is_judged_whole_and_told_to_nobody_when_unclear() -> None:
    back = thinking.bring_back(
        send("Mika und Jonas und Erika", run="wochenausblick"),
        outlook_answer(
            idea("Abend planen", warum_jetzt="Ein Geschenk für ELTERNTEIL_1 fehlt."),
            idea("Geschenk für Mama"),
            idea("Schuhe", warum_jetzt="Für KIND_1 ist alles besorgt, das Geschenk für ELTERNTEIL_2 noch nicht."),
            idea("Abend zu zweit", anlass="Überraschung"),
            idea("Etwas besorgen", geschenk_fuer="KIND_1"),
        ),
        TODAY,
    )
    assert back is not None
    kept, dropped = thinking.read_ideas(back, {}, NAMES, TODAY)
    assert [(i.title, i.gift) for i in kept] == [
        ("Abend planen", (JONAS,)),
        ("Schuhe", (ERIKA,)),
        ("Etwas besorgen", None),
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


def test_no_value_shows_its_content() -> None:
    values = [good(), THEATER, known("Theater"), an_idea(), Event(TARGET, None, "Theater"), *on("Theater", 0)]
    ours = {t for t in vars(thinking).values() if isinstance(t, type) and t.__module__ == "moss.thinking"}
    assert {type(v) for v in values} | {thinking._Mark, thinking._People, thinking._Evidence, thinking.Back} == ours
    assert not any(word in repr(v) for v in values for word in ("Theater", "2026", "10, 10", "Schulstart"))
