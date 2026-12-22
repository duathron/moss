"""The check-ups of children in Germany (part V7): the official table, the window of a child, the proposals in time.

    python -m moss.checkups --born 2025-03-15

prints the table with its sources and the windows of an invented child, to lay it beside the official page.

- Only what the G-BA lays down is in the table. Nothing is looked up on the net: `CHECKED_ON` says how old it is.
- In doubt the window is the narrower one, so that no day is named on which the insurance no longer pays.
"""

import argparse
import sys
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss.scheduler import TZ

CHECKED_ON: Final = date(2026, 12, 22)
U10_APPLIES_FROM: Final = date(2027, 6, 18)  # six months after 18.12.2026, when the decision came into force
HALF_MONTH: Final = timedelta(days=14)  # "4½ months": four months and 14 days, the last one included


@dataclass(frozen=True)
class Exam:
    """`period` and `tolerance` are the first and the last day, week or month of life, or year of age, as printed in
    the source. The day of birth is the first day of life; the n-th month of life starts after n-1 full months."""

    name: str
    unit: Literal["birth", "day", "week", "month", "year"]
    period: tuple[int, int]
    tolerance: tuple[int, float] | None


EXAMS: Final = (
    Exam("U1", "birth", (0, 0), None),
    Exam("U2", "day", (3, 10), (3, 14)),
    Exam("U3", "week", (4, 5), (3, 8)),
    Exam("U4", "month", (3, 4), (2, 4.5)),
    Exam("U5", "month", (6, 7), (5, 8)),
    Exam("U6", "month", (10, 12), (9, 14)),
    Exam("U7", "month", (21, 24), (20, 27)),
    Exam("U7a", "month", (34, 36), (33, 38)),
    Exam("U8", "month", (46, 48), (43, 50)),
    Exam("U9", "month", (60, 64), (58, 66)),
    Exam("U10", "year", (9, 10), None),
    Exam("J1", "year", (13, 14), None),
)

SOURCES: Final = (
    (
        "Kinder-Richtlinie des G-BA, § 2, in Kraft seit 20.08.2026 (U1 bis U9)",
        "https://www.g-ba.de/downloads/62-492-4251/Kinder-RL_2026-06-18_iK-2026-08-20.pdf",
    ),
    (
        "Beschluss des G-BA vom 20.08.2026, in Kraft seit 18.12.2026 (U10)",
        "https://www.g-ba.de/beschluesse/7982/",
    ),
    (
        "Pressemitteilung des G-BA dazu, Vergütung (U10)",
        "https://www.g-ba.de/presse/pressemitteilungen-meldungen/1350/",
    ),
    (
        "Jugendgesundheitsuntersuchungs-Richtlinie des G-BA, heutige Fassung (J1)",
        "https://www.g-ba.de/downloads/62-492-1270/RL-JUG_2016-07-21_iK-2017-01-01.pdf",
    ),
    (
        "Dieselbe Richtlinie, Fassung ab 25.05.2027 (J1)",
        "https://www.g-ba.de/downloads/17-98-6190/JGU-RL_Vorabversion_2026-08-20_2026-11-25_2026-11-25_iK-2027-05-25_WZ.pdf",
    ),
    (
        "Zweite Quelle, Zeiträume U1 bis U9: Bundesgesundheitsministerium, Stand 13.05.2026",
        "https://www.bundesgesundheitsministerium.de/themen/praevention/kindergesundheit/frueherkennungsuntersuchung-bei-kindern",
    ),
    (
        "Zweite Quelle, Toleranzen U2 bis U9 und J1: KV Baden-Württemberg, 14.03.2017",
        "https://www.kvbawue.de/praxis/aktuelles/nachrichten-zum-praxisalltag/news-artikel/frueherkennungsuntersuchungen-bei-kindern",
    ),
)
NOTES: Final = (
    "Alle Untersuchungen der Tabelle zahlt die gesetzliche Krankenkasse.",
    "U10: neu, 9 und 10 Jahre, anwendbar erst ab 18.06.2027. Wer vorher 11 wird, hat kein Fenster.",
    "    Die Vergütung der Praxen ist noch nicht festgelegt.",
    "J1: bis 24.05.2027 sind auch 12 Monate davor und danach erlaubt, ab 25.05.2027 nicht mehr. moss nennt nur",
    "    die Zeit, die in beiden Fassungen gilt.",
    "Nicht in der Tabelle, weil der G-BA sie nicht festlegt: die freiwillige U10 (7 bis 8 Jahre), U11 und J2.",
    "    Einzelne Kassen zahlen sie. moss meldet sie nicht.",
    "Frühgeborene: Es gelten dieselben Zeiträume, ohne Korrektur.",
)


# ---- the window --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Window:
    """`first` and `last` day of the period, and the `latest` day on which the check-up is still possible."""

    first: date
    last: date
    latest: date


def _after_months(born: date, months: int) -> tuple[date, bool]:
    """The same day of the month, `months` later. A month without it gives its last day and False."""
    year, month = divmod(born.year * 12 + born.month - 1 + months, 12)
    length = monthrange(year, month + 1)[1]
    return date(year, month + 1, min(born.day, length)), born.day <= length


def _start(exam: Exam, born: date) -> date:
    n = exam.period[0]
    if exam.unit == "day":
        return born + timedelta(days=n - 1)
    if exam.unit == "week":
        return born + timedelta(weeks=n - 1)
    day, exists = _after_months(born, n - 1 if exam.unit == "month" else n * 12)
    return day if exists else day + timedelta(days=1)


def _end(exam: Exam, born: date, n: float) -> date:
    whole = int(n)
    if exam.unit == "day":
        return born + timedelta(days=whole - 1)
    if exam.unit == "week":
        return born + timedelta(weeks=whole, days=-1)
    day, _ = _after_months(born, whole if exam.unit == "month" else (whole + 1) * 12)
    return day - timedelta(days=1) + (HALF_MONTH if n > whole else timedelta(0))


def window(exam: Exam, born: date) -> Window | None:
    """The days for a child born on `born`; None for the U1 (at birth) and for a U10 that comes too late."""
    if exam.unit == "birth":
        return None
    first, last = _start(exam, born), _end(exam, born, exam.period[1])
    if exam.name == "U10":
        first = max(first, U10_APPLIES_FROM)
        if first > last:
            return None
    return Window(first, last, last if exam.tolerance is None else _end(exam, born, exam.tolerance[1]))


# ---- the page ----------------------------------------------------------------------------------------------------


def _span(exam: Exam, span: tuple[int, float]) -> str:
    first, last = span
    if exam.unit == "year":
        return f"{first} und {last} Jahre"
    unit = {"day": "Lebenstag", "week": "Lebenswoche", "month": "Lebensmonat"}[exam.unit]
    return f"{first}. bis {int(last)}{'½' if last > int(last) else ''}. {unit}"


def _row(exam: Exam, born: date) -> tuple[str, ...]:
    if exam.unit == "birth":
        return exam.name, "direkt nach der Geburt", "-", "-", "-"
    tolerance = "keine" if exam.tolerance is None else _span(exam, exam.tolerance)
    found = window(exam, born)
    days = ("-", "-") if found is None else (f"{_german(found.first)} bis {_german(found.last)}", _german(found.latest))
    return exam.name, _span(exam, exam.period), tolerance, *days


def _german(day: date) -> str:
    return f"{day:%d.%m.%Y}"


def page(born: date) -> str:
    head = ("", "Zeitraum", "Toleranz", f"Geboren am {_german(born)}", "Spätestens")
    rows = [head, *(_row(exam, born) for exam in EXAMS)]
    widths = [max(len(row[i]) for row in rows) for i in range(len(head))]
    table = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip() for row in rows]
    sources = [line for title, address in SOURCES for line in (title, f"    {address}")]
    lines = (
        "Untersuchungen für Kinder",
        f"Stand: {_german(CHECKED_ON)}",
        "",
        *table,
        "",
        *NOTES,
        "",
        "Quellen",
        *sources,
    )
    return "\n".join(lines) + "\n"


def _birthday(value: str) -> date:
    try:
        born = date.fromisoformat(value)
    except ValueError:
        born = date.max
    if born > datetime.now(TZ).date():
        raise argparse.ArgumentTypeError("a past day like 2025-03-15")
    return born


def main() -> int:
    parser = argparse.ArgumentParser(prog="moss-checkups")
    parser.add_argument("--born", type=_birthday, required=True)
    sys.stdout.write(page(parser.parse_args().born))
    return 0


if __name__ == "__main__":
    sys.exit(main())
