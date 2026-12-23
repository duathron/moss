"""Part V7: the check-ups of children, their windows and the proposals in time. All children are invented.

The expected numbers and days are written down by hand, never made with `checkups.window`.
"""

import io
import re
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from memory_world import active, add, person, plan, set_status

from moss import checkups, memory, privacy
from moss.checkups import EXAMS, Window
from moss.memory import SHARED, Entry, Fact, Plan, Step
from moss.privacy import NotSent, Piece
from moss.scheduler import TZ

ALL = {exam.name: exam for exam in EXAMS}

# Copied from section 3 of the plan gate's report, where the reviewer wrote the numbers down from g-ba.de himself:
# unit, period, tolerance. J1 and U10 count years of age, "4 ½" is the 4.5.
SOURCE = {
    "U2": ("day", (3, 10), (3, 14)),
    "U3": ("week", (4, 5), (3, 8)),
    "U4": ("month", (3, 4), (2, 4.5)),
    "U5": ("month", (6, 7), (5, 8)),
    "U6": ("month", (10, 12), (9, 14)),
    "U7": ("month", (21, 24), (20, 27)),
    "U7a": ("month", (34, 36), (33, 38)),
    "U8": ("month", (46, 48), (43, 50)),
    "U9": ("month", (60, 64), (58, 66)),
    "U10": ("year", (9, 10), None),
    "J1": ("year", (13, 14), None),
}


def days(exam: str, born: date) -> Window:
    found = checkups.window(ALL[exam], born)
    assert found is not None
    return found


# ---- the table ---------------------------------------------------------------------------------------------------


def test_t1_the_table_is_the_official_one() -> None:
    table = {e.name: (e.unit, e.period, e.tolerance) for e in EXAMS if e.name != "U1"}
    assert table == SOURCE
    assert [e.name for e in EXAMS] == ["U1", *SOURCE]


def test_t1_u1_is_right_after_the_birth_and_has_no_window() -> None:
    assert checkups.window(ALL["U1"], date(2025, 3, 15)) is None


# ---- the windows -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exam", "first", "last", "latest"),
    [
        ("U2", date(2025, 3, 17), date(2025, 3, 24), date(2025, 3, 28)),
        ("U3", date(2025, 4, 5), date(2025, 4, 18), date(2025, 5, 9)),
        ("U4", date(2025, 5, 15), date(2025, 7, 14), date(2025, 7, 28)),
        ("U5", date(2025, 8, 15), date(2025, 10, 14), date(2025, 11, 14)),
        ("U6", date(2025, 12, 15), date(2026, 3, 14), date(2026, 5, 14)),
        ("U7", date(2026, 11, 15), date(2027, 3, 14), date(2027, 6, 14)),
        ("U7a", date(2027, 12, 15), date(2028, 3, 14), date(2028, 5, 14)),
        ("U8", date(2028, 12, 15), date(2029, 3, 14), date(2029, 5, 14)),
        ("U9", date(2030, 2, 15), date(2030, 7, 14), date(2030, 9, 14)),
    ],
)
def test_t2_t9_born_in_the_middle_of_a_month(exam: str, first: date, last: date, latest: date) -> None:
    assert days(exam, date(2025, 3, 15)) == Window(first, last, latest)


@pytest.mark.parametrize(
    ("exam", "first", "last", "latest"),
    [
        ("U2", date(2024, 2, 2), date(2024, 2, 9), date(2024, 2, 13)),
        ("U3", date(2024, 2, 21), date(2024, 3, 5), date(2024, 3, 26)),
        ("U4", date(2024, 3, 31), date(2024, 5, 30), date(2024, 6, 13)),
        ("U5", date(2024, 7, 1), date(2024, 8, 30), date(2024, 9, 29)),
        ("U6", date(2024, 10, 31), date(2025, 1, 30), date(2025, 3, 30)),
        ("U7", date(2025, 10, 1), date(2026, 1, 30), date(2026, 4, 29)),
        ("U7a", date(2026, 10, 31), date(2027, 1, 30), date(2027, 3, 30)),
        ("U8", date(2027, 10, 31), date(2028, 1, 30), date(2028, 3, 30)),
        ("U9", date(2028, 12, 31), date(2029, 5, 30), date(2029, 7, 30)),
    ],
)
def test_t2_t3_t9_born_on_a_31st(exam: str, first: date, last: date, latest: date) -> None:
    assert days(exam, date(2024, 1, 31)) == Window(first, last, latest)


@pytest.mark.parametrize(
    ("exam", "born", "first", "last", "latest"),
    [
        # 29 February
        ("U4", date(2024, 2, 29), date(2024, 4, 29), date(2024, 6, 28), date(2024, 7, 12)),
        ("U7", date(2024, 2, 29), date(2025, 10, 29), date(2026, 2, 27), date(2026, 5, 28)),
        ("U8", date(2024, 2, 29), date(2027, 11, 29), date(2028, 2, 28), date(2028, 4, 28)),
        ("U10", date(2024, 2, 29), date(2033, 3, 1), date(2035, 2, 27), date(2035, 2, 27)),
        ("J1", date(2024, 2, 29), date(2037, 3, 1), date(2039, 2, 27), date(2039, 2, 27)),
        # a 30th and a 31st that meet February
        ("U6", date(2025, 5, 30), date(2026, 3, 1), date(2026, 5, 29), date(2026, 7, 29)),
        ("U4", date(2024, 10, 31), date(2024, 12, 31), date(2025, 2, 27), date(2025, 3, 13)),
        # over the end of a year, from the first of a month
        ("U4", date(2025, 9, 1), date(2025, 11, 1), date(2025, 12, 31), date(2026, 1, 14)),
    ],
)
def test_t3_t9_ends_of_months(exam: str, born: date, first: date, last: date, latest: date) -> None:
    assert days(exam, born) == Window(first, last, latest)


def test_t5_j1_from_the_13th_birthday_to_the_day_before_the_15th() -> None:
    assert days("J1", date(2014, 7, 20)) == Window(date(2027, 7, 20), date(2029, 7, 19), date(2029, 7, 19))


@pytest.mark.parametrize(
    ("born", "first", "last"),
    [
        (date(2018, 1, 1), date(2027, 6, 18), date(2028, 12, 31)),  # 9 already, the rule is not in use yet
        (date(2018, 6, 18), date(2027, 6, 18), date(2029, 6, 17)),
        (date(2018, 9, 1), date(2027, 9, 1), date(2029, 8, 31)),
        (date(2016, 6, 19), date(2027, 6, 18), date(2027, 6, 18)),  # one single day is left
    ],
)
def test_t6_u10_starts_with_the_day_the_rule_applies(born: date, first: date, last: date) -> None:
    assert days("U10", born) == Window(first, last, last)


@pytest.mark.parametrize("born", [date(2016, 6, 1), date(2016, 6, 18)])
def test_t6_no_u10_for_a_child_that_is_11_before_the_rule_applies(born: date) -> None:
    assert checkups.window(ALL["U10"], born) is None


def test_a_window_shows_no_day_of_a_child() -> None:
    assert "2025" not in repr(days("U7", date(2025, 3, 15)))


# ---- the page ----------------------------------------------------------------------------------------------------


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr("sys.argv", ["moss.checkups", *args])
    return checkups.main()


def test_t8_the_page_shows_table_windows_sources_and_date(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "--born", "2025-03-15") == 0
    out = capsys.readouterr().out
    rows = {line.split()[0]: " ".join(line.split()[1:]) for line in out.splitlines() if line.split()}
    assert {name: rows[name] for name in ALL} == {
        "U1": "direkt nach der Geburt - - -",
        "U2": "3. bis 10. Lebenstag 3. bis 14. Lebenstag 17.03.2025 bis 24.03.2025 28.03.2025",
        "U3": "4. bis 5. Lebenswoche 3. bis 8. Lebenswoche 05.04.2025 bis 18.04.2025 09.05.2025",
        "U4": "3. bis 4. Lebensmonat 2. bis 4½. Lebensmonat 15.05.2025 bis 14.07.2025 28.07.2025",
        "U5": "6. bis 7. Lebensmonat 5. bis 8. Lebensmonat 15.08.2025 bis 14.10.2025 14.11.2025",
        "U6": "10. bis 12. Lebensmonat 9. bis 14. Lebensmonat 15.12.2025 bis 14.03.2026 14.05.2026",
        "U7": "21. bis 24. Lebensmonat 20. bis 27. Lebensmonat 15.11.2026 bis 14.03.2027 14.06.2027",
        "U7a": "34. bis 36. Lebensmonat 33. bis 38. Lebensmonat 15.12.2027 bis 14.03.2028 14.05.2028",
        "U8": "46. bis 48. Lebensmonat 43. bis 50. Lebensmonat 15.12.2028 bis 14.03.2029 14.05.2029",
        "U9": "60. bis 64. Lebensmonat 58. bis 66. Lebensmonat 15.02.2030 bis 14.07.2030 14.09.2030",
        "U10": "9 und 10 Jahre keine 15.03.2034 bis 14.03.2036 14.03.2036",
        "J1": "13 und 14 Jahre siehe unten 15.03.2038 bis 14.03.2040 14.03.2040",
    }
    assert "Stand: 22.12.2026" in out
    assert "18.06.2027" in out
    assert "aber nur in diesen Zeiträumen samt Toleranz" in out
    assert [line.split()[-1] for line in out.splitlines() if "https://" in line] == [
        "https://www.g-ba.de/downloads/62-492-4251/Kinder-RL_2026-06-18_iK-2026-08-20.pdf",
        "https://www.g-ba.de/beschluesse/7982/",
        "https://www.g-ba.de/presse/pressemitteilungen-meldungen/1350/",
        "https://www.g-ba.de/downloads/62-492-1270/RL-JUG_2016-07-21_iK-2017-01-01.pdf",
        "https://www.g-ba.de/downloads/17-98-6190/JGU-RL_Vorabversion_2026-08-20_2026-11-25_2026-11-25_iK-2027-05-25_WZ.pdf",
        "https://www.bundesgesundheitsministerium.de/themen/praevention/kindergesundheit/frueherkennungsuntersuchung-bei-kindern",
        "https://www.kvbawue.de/praxis/aktuelles/nachrichten-zum-praxisalltag/news-artikel/frueherkennungsuntersuchungen-bei-kindern",
    ]


def test_t6_the_page_says_when_there_is_no_window(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "--born", "2016-06-01") == 0
    row = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("U10"))
    assert row.split() == ["U10", "9", "und", "10", "Jahre", "keine", "-", "-"]


def test_t8_the_page_survives_an_output_without_umlauts(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr("sys.stdout", io.TextIOWrapper(raw, encoding="ascii"))
    assert run(monkeypatch, "--born", "2025-03-15") == 0
    sys.stdout.flush()
    assert b"14.06.2027" in raw.getvalue()


@pytest.mark.parametrize("born", ["2025-02-29", "15.03.2025", "9999-12-31", ""])
def test_t7_the_command_refuses_a_day_that_is_no_birthday(
    born: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        run(monkeypatch, "--born", born)
    assert stopped.value.code == 2
    assert "--born: a past day like 2025-03-15" in capsys.readouterr().err


# ---- the proposals -----------------------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


def at(day: date, hour: int = 17) -> int:
    return int(datetime(day.year, day.month, day.day, hour, tzinfo=TZ).timestamp())


def child(w: World, born: date | None, name: str = "Lena") -> int:
    return active(w.conn, person(name, nicknames=(), born_on=born))


def due(w: World, day: date, forgotten: tuple[str, ...] = ()) -> tuple[int, ...]:
    return checkups.propose_due(w.conn, forgotten=forgotten, now=at(day))


def checkup(e: Entry) -> Plan:
    assert isinstance(e.content, Plan)
    return e.content


def stored(w: World, exam: str | None = None) -> list[Entry]:
    """Every check-up in the store, whatever became of it."""
    statuses: tuple[memory.Status, ...] = ("proposed", "active", "done", "rejected")
    found = [e for status in statuses for e in memory.entries(w.conn, SHARED, "plan", status)]
    return [e for e in found if exam in (None, checkup(e).occasion)]


def titles(w: World, numbers: tuple[int, ...]) -> list[tuple[int | None, str]]:
    found = [memory.entry(w.conn, SHARED, n) for n in numbers]
    return [(checkup(e).about, checkup(e).occasion) for e in found if e is not None]


def sundays(first: date, last: date) -> list[date]:
    assert first.isoweekday() == 7
    return [first + timedelta(weeks=i) for i in range((last - first).days // 7 + 1)]


class Briefing:
    """The weekly briefing as V6 and V10 will do it: a new proposal is shown, asked again a week later, then not."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.shown: dict[int, date] = {}

    def run(self, day: date, forgotten: tuple[str, ...] = ()) -> list[str]:
        due(self.w, day, forgotten)
        seen = []
        for e in memory.entries(self.w.conn, SHARED, "plan", "proposed"):
            if not memory.is_open(e, at(day)) or e.asked_again_at is not None:
                continue
            if e.id in self.shown:
                assert memory.mark_asked_again(self.w.conn, SHARED, e.id, at(day))
            self.shown.setdefault(e.id, day)
            seen.append(checkup(e).occasion)
        return seen


def silent(w: World, exam: str, first: date, last: date) -> list[date]:
    """The Sundays on which parents who never answer see the check-up."""
    briefing = Briefing(w)
    return [day for day in sundays(first, last) if exam in briefing.run(day)]


def test_o1_every_proposal_is_marked_as_health_and_the_mark_stays(world: World) -> None:
    child(world, date(2025, 3, 15))
    briefing = Briefing(world)
    for day in sundays(date(2025, 3, 16), date(2027, 6, 13)):
        briefing.run(day)
    found = stored(world)
    assert {checkup(e).occasion for e in found} == {"U3", "U4", "U5", "U6", "U7"}
    assert all(e.health and not e.private and e.created_by is None for e in found)
    changed = memory.propose_change(
        world.conn, SHARED, briefing_open(world, briefing), plan("Laterne"), health=False, now=at(date(2027, 5, 30))
    )
    after = memory.entry(world.conn, SHARED, changed)
    assert after is not None and after.health


def briefing_open(w: World, briefing: Briefing) -> int:
    return next(n for n in briefing.shown if memory.is_open(memory.entry(w.conn, SHARED, n), at(date(2027, 5, 30))))


def test_o3_twice_on_the_same_day_and_every_week_until_the_next_check_up(world: World) -> None:
    lena = child(world, date(2025, 3, 15))
    day = date(2026, 11, 15)
    assert titles(world, due(world, day)) == [(lena, "U7")]
    assert due(world, day) == ()
    for sunday in sundays(day, date(2027, 10, 31)):  # never shown, so it stays open: no second one beside it
        assert due(world, sunday) == ()
    assert len(stored(world)) == 1


@pytest.mark.parametrize(
    ("exam", "born", "start", "end", "seen"),
    [
        (
            "U5",
            date(2027, 3, 15),
            date(2027, 3, 21),
            date(2027, 12, 26),
            [(2027, 7, 4), (2027, 7, 11), (2027, 8, 15), (2027, 8, 22), (2027, 10, 17), (2027, 10, 24)],
        ),
        (
            "U9",
            date(2022, 9, 15),
            date(2027, 1, 3),
            date(2028, 4, 30),
            [(2027, 7, 4), (2027, 7, 11), (2027, 8, 15), (2027, 8, 22), (2028, 2, 20), (2028, 2, 27)],
        ),
        (
            "J1",
            date(2014, 7, 20),
            date(2027, 1, 3),
            date(2029, 8, 26),
            [(2027, 6, 13), (2027, 6, 20), (2027, 7, 25), (2027, 8, 1), (2029, 6, 24), (2029, 7, 1)],
        ),
        (
            "U10",
            date(2018, 9, 10),
            date(2027, 1, 3),
            date(2029, 10, 28),
            [(2027, 8, 1), (2027, 8, 8), (2027, 9, 12), (2027, 9, 19), (2029, 8, 12), (2029, 8, 19)],
        ),
    ],
)
def test_o4_parents_who_never_answer_see_it_on_these_sundays(
    world: World, exam: str, born: date, start: date, end: date, seen: list[tuple[int, int, int]]
) -> None:
    child(world, born)
    assert silent(world, exam, start, end) == [date(*day) for day in seen]


@pytest.mark.parametrize(
    ("born", "seen"),
    [
        # born on a Monday: the Sunday after the start is also the one after "4 weeks before the latest day"
        (date(2027, 3, 15), [(2027, 3, 21), (2027, 3, 28), (2027, 4, 11), (2027, 4, 18)]),
        # any other day: a Sunday lies between the two, so there is a third pair, still before the latest day (08.05.)
        (date(2027, 3, 14), [(2027, 3, 14), (2027, 3, 21), (2027, 4, 4), (2027, 4, 11), (2027, 4, 18), (2027, 4, 25)]),
    ],
)
def test_o4_the_u3_starts_with_the_birth(world: World, born: date, seen: list[tuple[int, int, int]]) -> None:
    child(world, born)
    assert silent(world, "U3", date(2027, 3, 14), date(2027, 6, 27)) == [date(*day) for day in seen]


@pytest.mark.parametrize("answer", ["active", "rejected", "done"])
@pytest.mark.parametrize("proposal", [1, 2, 3])
def test_o4b_an_answer_ends_it(world: World, answer: str, proposal: int) -> None:
    child(world, date(2022, 9, 15))
    briefing = Briefing(world)
    for day in sundays(date(2027, 7, 4), date(2028, 6, 25)):
        briefing.run(day)
        found = stored(world, "U9")
        if len(found) == proposal and all(e.status == "proposed" for e in found):
            number = found[-1].id
            if answer == "rejected":
                assert memory.reject(world.conn, M1, number, at(day)).outcome == "rejected"
            else:
                assert memory.activate(world.conn, M1, number, at(day)).outcome == "activated"
            if answer == "done":
                for step in checkup(found[-1]).steps:
                    assert step.id is not None
                    memory.change_step(world.conn, M1, step.id, "done", at(day))
    assert [e.status for e in stored(world, "U9")] == ["proposed"] * (proposal - 1) + [answer]


def test_o4b_one_that_is_still_open_has_no_second_beside_it(world: World) -> None:
    child(world, date(2022, 9, 15))
    for day in sundays(date(2027, 7, 4), date(2028, 6, 25)):  # only its title was shown, so nobody marks it
        due(world, day)
    assert len(stored(world, "U9")) == 1


def test_o5_each_child_has_its_own_and_nobody_else_has_one(world: World) -> None:
    born = date(2025, 3, 15)
    twins = [child(world, born, "Lena"), child(world, born, "Emil")]
    younger = child(world, date(2026, 6, 1), "Jonas")
    add(world.conn, person("Mia", nicknames=(), born_on=born))  # nobody has said yes to this one
    active(world.conn, Fact("person", "Kim Muster", role="parent", born_on=born))
    active(world.conn, Fact("person", "Toni Muster", role="relative", born_on=born))
    active(world.conn, Fact("animal", "Minka", born_on=born))
    made = titles(world, due(world, date(2026, 11, 15)))
    assert made == [(twins[0], "U7"), (twins[1], "U7"), (younger, "U5")]


def test_o5_a_no_for_one_twin_is_no_answer_for_the_other(world: World) -> None:
    twins = [child(world, date(2022, 9, 15), name) for name in ("Lena", "Emil")]
    first = due(world, date(2027, 7, 4))
    memory.reject(world.conn, M1, first[0], at(date(2027, 7, 4)))
    memory.mark_asked_again(world.conn, SHARED, first[1], at(date(2027, 7, 11)))
    assert titles(world, due(world, date(2027, 8, 15))) == [(twins[1], "U9")]


def only(w: World, day: date) -> Plan:
    made = due(w, day)
    assert len(made) == 1
    found = memory.entry(w.conn, SHARED, made[0])
    assert found is not None
    return checkup(found)


def steps(p: Plan) -> list[tuple[str, date, bool, str]]:
    return [(s.text, s.due_on, s.due_fixed, s.owner) for s in p.steps]


def test_o6_a_child_added_with_four_years_gets_only_what_is_still_possible(world: World) -> None:
    child(world, date(2023, 1, 15))
    made = only(world, date(2027, 1, 17))
    assert (made.occasion, made.target_on, made.end_on) == ("U8", date(2026, 10, 15), date(2027, 3, 14))
    assert steps(made) == [
        ("Termin für die U8 machen", date(2027, 1, 31), False, "open"),
        ("zur U8 gehen", date(2027, 3, 14), True, "open"),  # the period is over, so the latest day
    ]


@pytest.mark.parametrize(
    ("day", "appointment", "visit"),
    [
        (date(2026, 6, 29), date(2026, 7, 13), date(2026, 7, 14)),
        (date(2026, 6, 30), date(2026, 7, 14), date(2026, 7, 14)),
        (date(2026, 7, 1), date(2026, 7, 14), date(2026, 7, 14)),
        (date(2026, 7, 14), date(2026, 7, 14), date(2026, 7, 14)),
        # the period is over: the latest day
        (date(2026, 7, 15), date(2026, 7, 29), date(2026, 9, 14)),
        (date(2026, 9, 6), date(2026, 9, 14), date(2026, 9, 14)),
        (date(2026, 9, 14), date(2026, 9, 14), date(2026, 9, 14)),
    ],
)
def test_o6_the_days_of_the_steps(world: World, day: date, appointment: date, visit: date) -> None:
    child(world, date(2021, 3, 15))
    assert [s.due_on for s in only(world, day).steps] == [appointment, visit]


@pytest.mark.parametrize("born", [date(2027, 3, 14), date(2022, 9, 15), date(2014, 7, 20), date(2018, 9, 10)])
def test_o6_a_yes_at_the_last_moment_has_no_step_in_the_past(world: World, born: date) -> None:
    """Shown on a Sunday, asked again on the next, and answered with yes just before the seven days are over.

    The one exception is the rule of the plan (C7): proposed inside the period, both steps end with it, and the yes
    can come after that. Among these children it is the U3 to 17.04.2027 and the U4 to 13.07.2027.
    """
    child(world, born)
    briefing = Briefing(world)
    answered, late = 0, []
    for day in sundays(date(2027, 3, 14), date(2029, 12, 30)):
        for e in memory.entries(world.conn, SHARED, "plan", "proposed"):
            last_moment = at(day) - 1
            if memory.is_open(e, last_moment) and not memory.is_open(e, at(day)):
                world.conn.execute("SAVEPOINT try")
                outcome = memory.activate(world.conn, M1, e.id, last_moment).outcome
                world.conn.execute("ROLLBACK TO try")
                world.conn.execute("RELEASE try")
                if outcome == "activated":  # "past" when the latest day is over
                    answered += 1
                    if min(s.due_on for s in checkup(e).steps) < day:
                        late.append((checkup(e).occasion, [s.due_on for s in checkup(e).steps]))
        briefing.run(day)
    assert answered >= 3
    ended = [("U3", [date(2027, 4, 17)] * 2), ("U4", [date(2027, 7, 13)] * 2)]
    assert late == (ended if born == date(2027, 3, 14) else [])


def test_o6_the_device_was_off_on_the_day(world: World) -> None:
    child(world, date(2022, 9, 15))
    assert due(world, date(2027, 7, 3)) == ()
    assert only(world, date(2027, 7, 25)).occasion == "U9"


def test_o7_a_corrected_child_keeps_its_check_up(world: World) -> None:
    lena = child(world, date(2025, 3, 15), "Lehna")
    day = date(2026, 11, 15)
    assert len(due(world, day)) == 1
    fixed = memory.propose_change(world.conn, M1, lena, person(born_on=date(2025, 3, 15)), health=False, now=at(day))
    assert due(world, day) == ()  # before the yes
    assert memory.activate(world.conn, M1, fixed, at(day)).outcome == "activated"
    assert due(world, day) == ()
    assert [checkup(e).about for e in stored(world)] == [fixed]


TYPED = date(2023, 3, 15)  # U9 from 15.02.2028 to 14.09.2028
TRUE = date(2022, 9, 15)  # U9 from 15.08.2027 to 14.03.2028
RIGHT = (date(2027, 8, 15), date(2028, 3, 14))


def correct(w: World, number: int, day: date, **changes: object) -> int:
    """A parent corrects the child and says yes to it: the child has a new number from then on."""
    old = memory.entry(w.conn, SHARED, number)
    assert old is not None and isinstance(old.content, Fact)
    new = memory.propose_change(w.conn, M1, number, replace(old.content, **changes), health=False, now=at(day))
    assert memory.activate(w.conn, M1, new, at(day)).outcome == "activated"
    return new


def can_answer(w: World, day: date, exam: str = "U9") -> list[Entry]:
    return [e for e in stored(w, exam) if memory.is_open(e, at(day))]


def dates(p: Plan) -> tuple[date, date | None]:
    return p.target_on, p.end_on


def test_r3_corrected_before_the_first_proposal(world: World) -> None:
    lena = child(world, TYPED)
    assert due(world, date(2027, 7, 4)) == ()
    correct(world, lena, date(2027, 7, 6), born_on=TRUE)
    assert dates(only(world, date(2027, 7, 11))) == RIGHT


@pytest.mark.parametrize("asked", [False, True])
def test_r3_corrected_while_the_proposal_is_open(world: World, asked: bool) -> None:
    lena = child(world, TYPED)
    first, later = date(2028, 1, 9), date(2028, 1, 16)
    (old,) = due(world, first)
    if asked:
        assert memory.mark_asked_again(world.conn, SHARED, old, at(later))
    new = correct(world, lena, later, born_on=TRUE)
    made = only(world, later)
    assert (dates(made), made.about) == (RIGHT, new)
    assert steps(made)[1] == ("zur U9 gehen", date(2028, 3, 14), True, "open")
    assert [dates(checkup(e)) for e in can_answer(world, later)] == [RIGHT]
    assert memory.activate(world.conn, M1, old, at(later)).outcome == "not_open"
    assert due(world, later) == ()


@pytest.mark.parametrize("asked", [False, True])
def test_r3_corrected_while_open_and_the_right_days_are_far_away(world: World, asked: bool) -> None:
    lena = child(world, date(2022, 3, 15))  # U9 from 15.02.2027
    day = date(2027, 1, 10)
    (old,) = due(world, day)
    if asked:
        assert memory.mark_asked_again(world.conn, SHARED, old, at(day))
    correct(world, lena, day, born_on=TRUE)
    for sunday in sundays(day, date(2027, 6, 27)):
        assert due(world, sunday) == ()
        assert can_answer(world, sunday) == []
    assert memory.activate(world.conn, M1, old, at(day)).outcome == "not_open"
    assert dates(only(world, date(2027, 7, 4))) == RIGHT


@pytest.mark.parametrize(
    "changes",
    [{"born_on": None}, {"born_on": date(2028, 6, 1)}, {"born_on": date(2019, 1, 1)}, {"role": "relative"}],
)
def test_r3_corrected_to_a_child_without_this_check_up(world: World, changes: dict[str, object]) -> None:
    lena = child(world, TRUE)
    day = date(2027, 8, 1)
    due(world, day)
    correct(world, lena, day, **changes)
    due(world, day)
    assert can_answer(world, day) == []


def test_r3_no_u10_is_left_for_a_child_that_is_older_than_typed(world: World) -> None:
    lena = child(world, date(2017, 12, 1))
    day = date(2027, 5, 9)
    due(world, day)
    correct(world, lena, day, born_on=date(2016, 6, 10))
    assert due(world, day) == ()
    assert can_answer(world, day, "U10") == []


def test_r3_corrected_and_corrected_back(world: World) -> None:
    lena = child(world, TRUE)
    day = date(2027, 7, 4)
    due(world, day)
    wrong = correct(world, lena, day, born_on=date(2023, 9, 15))
    due(world, day)  # the U8 of a younger child
    assert can_answer(world, day) == []
    correct(world, wrong, day, born_on=TRUE)
    assert dates(only(world, day)) == RIGHT


def test_r3_corrected_after_the_silence_it_is_proposed_with_the_right_days(world: World) -> None:
    lena = child(world, TYPED)
    briefing = Briefing(world)
    for day in sundays(date(2028, 1, 9), date(2028, 1, 23)):
        briefing.run(day)
    assert can_answer(world, date(2028, 1, 23)) == []
    correct(world, lena, date(2028, 1, 23), born_on=TRUE)
    assert dates(only(world, date(2028, 1, 23))) == RIGHT


def test_r3_a_no_counts_for_the_check_up_and_not_for_its_days(world: World) -> None:
    lena = child(world, TYPED)
    day = date(2028, 1, 9)
    (number,) = due(world, day)
    assert memory.reject(world.conn, M2, number, at(day)).outcome == "rejected"
    correct(world, lena, day, born_on=TRUE)
    for sunday in sundays(day, date(2028, 10, 1)):
        due(world, sunday)
    assert [(e.id, e.status) for e in stored(world, "U9")] == [(number, "rejected")]


def test_r3_after_the_yes_the_plan_keeps_its_days(world: World) -> None:
    lena = child(world, TYPED)
    day = date(2028, 1, 9)
    (number,) = due(world, day)
    assert memory.activate(world.conn, M1, number, at(day)).outcome == "activated"
    correct(world, lena, day, born_on=TRUE)
    for sunday in sundays(day, date(2028, 10, 1)):
        due(world, sunday)
    (left,) = stored(world, "U9")
    assert (left.id, left.status, dates(checkup(left))) == (number, "active", (date(2028, 2, 15), date(2028, 9, 14)))


def test_r3_days_a_parent_changed_are_left_alone(world: World) -> None:
    child(world, TRUE)
    day = date(2027, 7, 4)
    own = replace(only(world, day), origin="person", target_on=date(2027, 9, 1))
    (old,) = can_answer(world, day)
    changed = memory.propose_change(world.conn, M1, old.id, own, health=True, now=at(day))
    assert due(world, day) == ()
    assert [e.id for e in can_answer(world, day)] == [changed]


def test_r3_a_correction_that_moves_only_the_first_day(world: World) -> None:
    lena = child(world, date(2024, 1, 30))
    day = date(2025, 9, 7)
    due(world, day)
    correct(world, lena, day, born_on=date(2024, 1, 31))
    due(world, day)
    assert [dates(checkup(e)) for e in can_answer(world, day, "U7")] == [(date(2025, 10, 1), date(2026, 4, 29))]


def edited(w: World, day: date, step: Step) -> int:
    """A parent changes the first step of the open U9; the days of the check-up stay as they are."""
    (old,) = can_answer(w, day)
    p = checkup(old)
    own = replace(p, origin="person", steps=(step, *p.steps[1:]))
    return memory.propose_change(w.conn, M1, old.id, own, health=True, now=at(day))


@pytest.mark.parametrize("owner", [None, M2])
def test_r3_a_proposal_a_parent_has_edited_does_not_keep_old_days(world: World, owner: int | None) -> None:
    lena = child(world, TYPED)
    day = date(2028, 1, 9)
    due(world, day)
    step = Step("Praxis anrufen", date(2028, 1, 20), True, "open" if owner is None else "member", owner)
    number = edited(world, day, step)
    assert due(world, day) == ()  # nothing was corrected: the edit stays
    assert [e.id for e in can_answer(world, day)] == [number]
    if owner is not None:  # disabled since then: the proposal can be closed all the same
        world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (owner,))
    correct(world, lena, day, born_on=TRUE)
    assert dates(only(world, day)) == RIGHT
    assert [dates(checkup(e)) for e in can_answer(world, day)] == [RIGHT]
    assert memory.activate(world.conn, M1, number, at(day)).outcome == "not_open"


@pytest.mark.parametrize("born", [TRUE, None])
@pytest.mark.parametrize("end", [None, date(2027, 9, 30)])
def test_r3_a_check_up_a_parent_typed_stays_and_can_be_answered(
    world: World, born: date | None, end: date | None
) -> None:
    lena = child(world, born)
    day = date(2027, 7, 4)
    typed = plan("U9", kind="checkup", occasion="U9", about=lena, target_on=date(2027, 9, 1), end_on=end)
    number = add(world.conn, typed, health=True, now=at(day))
    assert due(world, day) == ()
    assert [(e.id, dates(checkup(e))) for e in can_answer(world, day)] == [(number, (date(2027, 9, 1), end))]
    assert memory.activate(world.conn, M1, number, at(day)).outcome == "activated"


def test_r3_a_yes_to_the_old_number_after_the_run_is_not_open(world: World) -> None:
    """What V10 does: the yes to the child, `propose_due`, and only then the next message."""
    lena = child(world, TYPED)
    sunday, monday = date(2028, 1, 9), date(2028, 1, 10)
    (old,) = due(world, sunday)
    correct(world, lena, monday, born_on=TRUE)
    (new,) = due(world, monday)
    assert memory.activate(world.conn, M1, old, at(monday, 18)).outcome == "not_open"
    assert memory.activate(world.conn, M1, new, at(monday, 18)).outcome == "activated"
    assert [dates(checkup(e)) for e in stored(world, "U9") if e.status == "active"] == [RIGHT]


def test_r3_a_stop_while_closing_changes_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    lena = child(world, TYPED)
    day = date(2028, 1, 9)
    (old,) = due(world, day)
    correct(world, lena, day, born_on=TRUE)
    with monkeypatch.context() as m:
        m.setattr(memory, "mark_asked_again", lambda *_: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            due(world, day)
    assert not world.conn.in_transaction
    assert [e.id for e in stored(world, "U9")] == [old]
    assert dates(only(world, day)) == RIGHT


def test_r3_it_runs_inside_a_transaction_of_the_caller(world: World) -> None:
    lena = child(world, TYPED)
    day = date(2028, 1, 9)
    (old,) = due(world, day)
    correct(world, lena, day, born_on=TRUE)
    world.conn.execute("BEGIN IMMEDIATE")
    assert dates(only(world, day)) == RIGHT
    assert world.conn.in_transaction
    world.conn.execute("ROLLBACK")
    assert [e.id for e in stored(world, "U9")] == [old]


@pytest.mark.parametrize("born", [None, date(2027, 1, 18), date(9999, 12, 31), date(1985, 6, 1), date(1, 1, 1)])
def test_t7_no_birthday_a_future_one_or_a_grown_up_child(world: World, born: date | None) -> None:
    child(world, born)
    assert due(world, date(2027, 1, 17)) == ()


def test_the_day_is_the_one_in_berlin(world: World) -> None:
    child(world, date(2022, 9, 15))
    before = int(datetime(2027, 7, 3, 23, 59, 59, tzinfo=TZ).timestamp())  # 21:59:59 UTC
    assert checkups.propose_due(world.conn, forgotten=(), now=before) == ()
    assert len(checkups.propose_due(world.conn, forgotten=(), now=before + 1)) == 1


def test_o8_these_are_all_the_words_a_family_can_see(world: World) -> None:
    born = date(2025, 3, 15)
    child(world, born)
    for exam in EXAMS:
        found = checkups.window(exam, born)
        if found is not None:
            due(world, found.first)
    texts = [
        (p.title, p.occasion, *(s.text for s in p.steps), p.questions, p.note) for p in map(checkup, stored(world))
    ]
    assert texts == [
        ("U3", "U3", "Termin für die U3 machen", "zur U3 gehen", (), None),
        ("U4", "U4", "Termin für die U4 machen", "zur U4 gehen", (), None),
        ("U5", "U5", "Termin für die U5 machen", "zur U5 gehen", (), None),
        ("U6", "U6", "Termin für die U6 machen", "zur U6 gehen", (), None),
        ("U7", "U7", "Termin für die U7 machen", "zur U7 gehen", (), None),
        ("U7a", "U7a", "Termin für die U7a machen", "zur U7a gehen", (), None),
        ("U8", "U8", "Termin für die U8 machen", "zur U8 gehen", (), None),
        ("U9", "U9", "Termin für die U9 machen", "zur U9 gehen", (), None),
        ("U10 (neu, 9 und 10 Jahre)", "U10", "Termin für die U10 machen", "zur U10 gehen", (), None),
        ("J1", "J1", "Termin für die J1 machen", "zur J1 gehen", (), None),
    ]


@pytest.mark.parametrize(
    ("born", "day", "title", "first"),
    [
        (date(2017, 12, 1), date(2027, 5, 9), "U10 (neu, 9 und 10 Jahre, ab 18.06.2027)", date(2027, 6, 18)),
        (date(2017, 12, 1), date(2027, 6, 17), "U10 (neu, 9 und 10 Jahre, ab 18.06.2027)", date(2027, 6, 18)),
        (date(2017, 12, 1), date(2027, 6, 18), "U10 (neu, 9 und 10 Jahre)", date(2027, 6, 18)),
        # nine only after the rule applies: the first day of this child, never one on which nobody pays
        (date(2018, 7, 20), date(2027, 6, 13), "U10 (neu, 9 und 10 Jahre, ab 20.07.2027)", date(2027, 7, 20)),
    ],
)
def test_t6_the_u10_says_from_which_day_it_counts(world: World, born: date, day: date, title: str, first: date) -> None:
    child(world, born)
    made = only(world, day)
    assert (made.title, made.occasion, made.target_on) == (title, "U10", first)


def test_c7_the_whole_proposal(world: World) -> None:
    lena = child(world, date(2025, 3, 15))
    made = due(world, date(2026, 10, 4))
    found = memory.entry(world.conn, M2, made[0])
    assert found is not None and found.status == "proposed"
    p = checkup(found)
    assert (p.kind, p.origin, p.about) == ("checkup", "code", lena)
    assert (p.target_on, p.end_on, p.target_fixed) == (date(2026, 11, 15), date(2027, 6, 14), True)
    assert steps(p) == [
        ("Termin für die U7 machen", date(2026, 10, 18), False, "open"),
        ("zur U7 gehen", date(2027, 3, 14), True, "open"),
    ]


def test_o9_the_latest_day_is_the_last_one(world: World) -> None:
    child(world, date(2021, 3, 15))
    latest = date(2026, 9, 14)
    made = due(world, latest)
    assert titles(world, made) == [(1, "U9")]
    assert memory.activate(world.conn, M1, made[0], at(latest, 23)).outcome == "activated"


def test_o9_the_day_after_it_there_is_none(world: World) -> None:
    child(world, date(2021, 3, 15))
    assert due(world, date(2026, 9, 15)) == ()


@pytest.mark.parametrize("running", [False, True])
def test_o10_a_forgotten_check_up_does_not_come_back(world: World, running: bool) -> None:
    lena, emil = child(world, date(2022, 9, 15), "Lena"), child(world, date(2022, 9, 15), "Emil")
    start = date(2027, 7, 4)
    number = due(world, start)[0]
    if running:
        assert memory.activate(world.conn, M1, number, at(start)).outcome == "activated"
    found = memory.entry(world.conn, SHARED, number)
    assert found is not None and checkup(found).about == lena
    key = checkups.forget_key(found)
    assert key == f"checkup-{lena}-9"
    assert memory.forget(world.conn, M1, entry_id=number)
    briefing = Briefing(world)
    for day in sundays(start, date(2028, 7, 2)):
        briefing.run(day, (key,))
    assert {checkup(e).about for e in stored(world, "U9")} == {emil}
    assert titles(world, due(world, date(2031, 8, 10), (key,))) == [(lena, "U10"), (emil, "U10")]


def test_o10_null_control_without_the_marker_it_comes_back(world: World) -> None:
    child(world, date(2022, 9, 15))
    assert memory.forget(world.conn, M1, entry_id=due(world, date(2027, 7, 4))[0])
    assert len(due(world, date(2027, 7, 11))) == 1


def test_o10_the_marker_that_moved_with_the_child_still_holds(world: World) -> None:
    lena = child(world, TRUE)
    day = date(2027, 7, 4)
    (number,) = due(world, day)
    found = memory.entry(world.conn, SHARED, number)
    assert found is not None
    old_key = checkups.forget_key(found)
    assert memory.forget(world.conn, M1, entry_id=number)
    new = correct(world, lena, day, shoe_size=27, measured_on=day)
    assert (old_key, new != lena) == (f"checkup-{lena}-9", True)
    for sunday in sundays(day, date(2028, 7, 2)):
        assert due(world, sunday, (f"checkup-{new}-9",)) == ()
    assert len(due(world, day, (f"checkup-{lena}-9",))) == 1  # left at the old number it would hold nothing back


def head(content: Plan, *, private: bool = False) -> Entry:
    return Entry(40, "plan", "active", M1, private, True, 0, None, M1, 0, None, None, content)


def marked(exam: str, about: int | None = 12, *, private: bool = False) -> str | None:
    return checkups.forget_key(head(plan(exam, kind="checkup", occasion=exam, about=about), private=private))


def test_o10_a_private_plan_of_one_parent_does_not_silence_the_other() -> None:
    assert marked("U9", private=True) is None


def test_o10_one_marker_is_no_list_of_markers(world: World) -> None:
    with pytest.raises(TypeError):
        checkups.propose_due(world.conn, forgotten="checkup-1-11", now=at(date(2027, 7, 4)))


def test_o10_the_marker_holds_numbers_only_and_they_never_change() -> None:
    keys = {exam.name: marked(exam.name) for exam in EXAMS}
    assert keys == {
        "U1": "checkup-12-1",
        "U2": "checkup-12-2",
        "U3": "checkup-12-3",
        "U4": "checkup-12-4",
        "U5": "checkup-12-5",
        "U6": "checkup-12-6",
        "U7": "checkup-12-7",
        "U7a": "checkup-12-11",
        "U8": "checkup-12-8",
        "U9": "checkup-12-9",
        "U10": "checkup-12-10",
        "J1": "checkup-12-12",
    }
    assert all(key is not None and re.fullmatch(r"checkup-[0-9]+-[0-9]+", key) for key in keys.values())


def test_o10_no_marker_for_anything_else() -> None:
    assert marked("U7", about=None) is None
    assert marked("Zahnarzt") is None
    assert checkups.forget_key(head(plan("U7", kind="occasion", occasion="U7", about=12))) is None


def test_o10_no_marker_for_an_entry_that_is_no_plan() -> None:
    assert checkups.forget_key(replace(head(plan()), kind="fact", content=person())) is None


def test_o11_a_forgotten_child_gets_nothing_new(world: World) -> None:
    lena = child(world, date(2022, 9, 15))
    start = date(2027, 7, 4)
    number = due(world, start)[0]
    set_status(world.conn, number, "active")
    assert memory.forget(world.conn, M1, entry_id=lena)
    for day in sundays(start, date(2028, 7, 2)):
        assert due(world, day) == ()
    (left,) = stored(world)
    assert (left.id, left.status, checkup(left).about) == (number, "active", None)


def test_o3_another_plan_about_the_child_is_no_check_up(world: World) -> None:
    lena = child(world, date(2025, 3, 15))
    own = Plan(
        "U7",
        "occasion",
        "U7",
        date(2027, 1, 1),
        None,
        True,
        "person",
        (Step("Fest", date(2027, 1, 1), True, "open"),),
        lena,
    )
    active(world.conn, own)
    assert len(due(world, date(2026, 11, 15))) == 1


# ---- nothing of it goes to Claude --------------------------------------------------------------------------------


def outlook(*pieces: Piece) -> privacy.Filtered | NotSent:
    return privacy.outgoing(
        "wochenausblick", pieces, names=(), plain_words=(), asked_by=None, today=date(2027, 1, 17), birthday=None
    )


def every_check_up(w: World) -> list[Entry]:
    born = date(2025, 3, 15)
    child(w, born)
    for exam in EXAMS:
        found = checkups.window(exam, born)
        if found is not None:
            due(w, found.first)
    assert len(stored(w)) == 10
    return stored(w)


def words(e: Entry) -> list[str]:
    return [checkup(e).title, checkup(e).occasion, *(s.text for s in checkup(e).steps)]


def test_o1_the_mark_alone_keeps_a_check_up_out_of_the_weekly_outlook(world: World) -> None:
    assert not isinstance(
        outlook(Piece(text="Laterne basteln", private=False, health=False, creator=M1)), NotSent
    )  # the text itself may go
    for e in every_check_up(world):
        assert outlook(Piece(text="Laterne basteln", private=e.private, health=e.health, creator=M1)) == NotSent(
            "health"
        )


def test_o2_every_text_is_health_without_the_mark(world: World) -> None:
    for e in every_check_up(world):
        for text in words(e):
            assert privacy.is_health(text, ())
            assert outlook(Piece(text=text, private=False, health=False, creator=M1)) == NotSent("health")
