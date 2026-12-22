"""Part V7: the check-ups of children, their windows and the proposals in time. All children are invented.

The expected numbers and days are written down by hand, never made with `checkups.window`.
"""

from datetime import date

import pytest

from moss import checkups
from moss.checkups import EXAMS, Window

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
        "J1": "13 und 14 Jahre keine 15.03.2038 bis 14.03.2040 14.03.2040",
    }
    assert "Stand: 22.12.2026" in out
    assert "18.06.2027" in out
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


@pytest.mark.parametrize("born", ["2025-02-29", "15.03.2025", "9999-12-31", ""])
def test_t7_the_command_refuses_a_day_that_is_no_birthday(
    born: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        run(monkeypatch, "--born", born)
    assert stopped.value.code == 2
    assert "--born: a past day like 2025-03-15" in capsys.readouterr().err
