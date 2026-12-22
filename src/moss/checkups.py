"""The check-ups of children in Germany (part V7): the official table, the window of a child, the proposals in time.

    python -m moss.checkups --born 2025-03-15

prints the table with its sources and the windows of an invented child, to lay it beside the official page.

- Only what the G-BA lays down is in the table. Nothing is looked up on the net: `CHECKED_ON` says how old it is.
- A proposal of this module is always marked as health, and so never goes to Claude. It names the check-up, no child.
- A marker (`forget_key`) carries the number of the child's entry. When that entry is replaced (a new shoe size), its
  markers must move to the new number, in the same transaction, or the forgotten check-up comes back.
- In doubt the window is the narrower one, so that no day is named on which the insurance no longer pays.
"""

import argparse
import sqlite3
import sys
from calendar import monthrange
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss import memory
from moss.memory import SHARED, Entry, Fact, Plan, Status, Step
from moss.scheduler import TZ

CHECKED_ON: Final = date(2026, 12, 22)
U10_APPLIES_FROM: Final = date(2027, 6, 18)  # six months after 18.12.2026, when the decision came into force
HALF_MONTH: Final = timedelta(days=14)  # "4½ months": four months and 14 days, the last one included
BEFORE_START: Final = timedelta(weeks=6)
BEFORE_LATEST: Final = timedelta(weeks=4)
ANSWER: Final = timedelta(days=14)  # a proposal is asked again after a week and then open for another one
NOT_PROPOSED: Final = ("U1", "U2")  # over in the first days, mostly still in the hospital
STATUSES: Final[tuple[Status, ...]] = ("proposed", "active", "done", "rejected")


@dataclass(frozen=True)
class Exam:
    """`period` and `tolerance` are the first and the last day, week or month of life, or year of age, as printed in
    the source. The day of birth is the first day of life; the n-th month of life starts after n-1 full months.
    `number` stands for the check-up in a stored marker, so it never changes."""

    name: str
    number: int
    unit: Literal["birth", "day", "week", "month", "year"]
    period: tuple[int, int]
    tolerance: tuple[int, float] | None


EXAMS: Final = (
    Exam("U1", 1, "birth", (0, 0), None),
    Exam("U2", 2, "day", (3, 10), (3, 14)),
    Exam("U3", 3, "week", (4, 5), (3, 8)),
    Exam("U4", 4, "month", (3, 4), (2, 4.5)),
    Exam("U5", 5, "month", (6, 7), (5, 8)),
    Exam("U6", 6, "month", (10, 12), (9, 14)),
    Exam("U7", 7, "month", (21, 24), (20, 27)),
    Exam("U7a", 11, "month", (34, 36), (33, 38)),
    Exam("U8", 8, "month", (46, 48), (43, 50)),
    Exam("U9", 9, "month", (60, 64), (58, 66)),
    Exam("U10", 10, "year", (9, 10), None),
    Exam("J1", 12, "year", (13, 14), None),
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
    "Die gesetzliche Krankenkasse zahlt alle Untersuchungen der Tabelle, aber nur in diesen Zeiträumen samt Toleranz.",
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


# ---- the proposals -----------------------------------------------------------------------------------------------


def _key(child: int, exam: Exam) -> str:
    return f"checkup-{child}-{exam.number}"


def forget_key(entry: Entry) -> str | None:
    """The marker to set before this check-up is forgotten; None for an entry that is no check-up of a child.

    None too for a private plan: the marker would end the check-up for the other parent, who knows nothing of it.
    """
    plan = entry.content
    if entry.private or not isinstance(plan, Plan) or plan.kind != "checkup" or plan.about is None:
        return None
    exam = next((e for e in EXAMS if e.name == plan.occasion), None)
    return None if exam is None else _key(plan.about, exam)


def _day(at: int) -> date:
    return datetime.fromtimestamp(at, TZ).date()


def _last_reason(found: Window, today: date) -> date | None:
    """The last day up to today on which there was a reason to propose the check-up; None before the first one."""
    reasons = (found.first - BEFORE_START, found.first, found.latest - BEFORE_LATEST)
    return max((day for day in reasons if day <= today), default=None)


def _wanted(earlier: list[Entry], found: Window, now: int) -> bool:
    """Still possible, no answer yet, none that is still open, and a new reason since the last proposal."""
    today = _day(now)
    if today > found.latest:
        return False
    reason = _last_reason(found, today)
    if reason is None:
        return False
    if any(e.status != "proposed" or memory.is_open(e, now) for e in earlier):
        return False
    return all(_day(e.created_at) < reason for e in earlier)


def _is_stale(e: Entry, found: Window | None) -> bool:
    """A proposal made here with other days than the child has now: the birth date was corrected.

    One that a parent typed is never stale, whatever its days are. An edit of ours keeps `created_by` None: the parent
    may have moved the first day in it, but the end stays the latest day of the check-up.
    """
    if e.status != "proposed" or not isinstance(e.content, Plan) or e.created_by is not None:
        return False
    if found is None or e.content.end_on != found.latest:
        return True
    return e.content.origin == "code" and e.content.target_on != found.first


def _close(conn: sqlite3.Connection, e: Entry) -> None:
    """Nobody can say yes to this proposal any more. It is not a no, so it ends nothing.

    `memory` has no way to take a proposal back. So it is replaced by a copy from 1970 that was asked again then.
    Both in one transaction: the caller's, if there is one.
    """
    if not isinstance(e.content, Plan):
        return
    steps = tuple(replace(s, owner="open", member_id=None) for s in e.content.steps)  # the owner may be disabled
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        copy = memory.propose_change(conn, SHARED, e.id, replace(e.content, steps=steps), health=True, now=0)
        memory.mark_asked_again(conn, SHARED, copy, 0)
        if own:
            conn.execute("COMMIT")
    except BaseException:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _title(exam: Exam, found: Window, today: date) -> str:
    if exam.name != "U10":
        return exam.name
    # the voluntary U10 of some insurances has the same name, but is for 7 and 8 years
    start = f", ab {_german(found.first)}" if today < U10_APPLIES_FROM else ""
    return f"U10 (neu, 9 und 10 Jahre{start})"


def _proposal(exam: Exam, found: Window, child: int, today: date) -> Plan:
    visit = found.last if today <= found.last else found.latest
    return Plan(
        title=_title(exam, found, today),
        kind="checkup",
        occasion=exam.name,
        target_on=found.first,
        end_on=found.latest,
        target_fixed=True,
        origin="code",
        steps=(
            Step(f"Termin für die {exam.name} machen", min(today + ANSWER, visit), due_fixed=False, owner="open"),
            Step(f"zur {exam.name} gehen", visit, due_fixed=True, owner="open"),
        ),
        about=child,
    )


def propose_due(conn: sqlite3.Connection, *, forgotten: Collection[str], now: int) -> tuple[int, ...]:
    """Store a proposal for every check-up that needs one today and return the numbers. A second call adds nothing.

    `forgotten` are the markers from `forget_key` that are set. Child and occasion together say which check-up it is.
    An open proposal whose days are no longer right, because the child was corrected, is closed.
    So call this after every yes to a fact about a child too, before the next message is handled: until then a yes to
    the old proposal stores the old days.
    """
    if isinstance(forgotten, str):  # "checkup-1-1" is in "checkup-1-11"
        raise TypeError("markers needed")
    today = _day(now)
    known: dict[tuple[int | None, str], list[Entry]] = {}
    for status in STATUSES:
        for e in memory.entries(conn, SHARED, "plan", status):
            if isinstance(e.content, Plan) and e.content.kind == "checkup":
                known.setdefault((e.content.about, e.content.occasion), []).append(e)
    made = []
    for person in memory.entries(conn, SHARED, "fact", "active"):
        fact = person.content
        if not isinstance(fact, Fact):
            continue
        is_child = fact.role == "child" and fact.born_on is not None and fact.born_on <= today
        born = fact.born_on if is_child else None
        for exam in EXAMS:
            if exam.name in NOT_PROPOSED or _key(person.id, exam) in forgotten:
                continue
            found = None if born is None else window(exam, born)
            earlier = known.get((person.id, exam.name), [])
            for e in earlier:
                if _is_stale(e, found) and memory.is_open(e, now):
                    _close(conn, e)
            if found is None or not _wanted([e for e in earlier if not _is_stale(e, found)], found, now):
                continue
            plan = _proposal(exam, found, person.id, today)
            made.append(memory.propose(conn, plan, created_by=None, private=False, health=True, now=now))
    return tuple(number for number in made if number is not None)  # None is for words only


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
    if exam.name == "J1":  # it changes on 25.05.2027: see NOTES
        tolerance = "siehe unten"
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
    born = parser.parse_args().born
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.write(page(born))
    return 0


if __name__ == "__main__":
    sys.exit(main())
