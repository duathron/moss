"""Part V6: what belongs in which briefing. Rows P, R, S, L and G of the plan; every date is written by hand.

2027: 15 January is a Friday, 7 and 14 February, 28 March and 31 October are Sundays.
"""

import ast
import hashlib
import runpy
import shutil
import sqlite3
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from memory_world import dump, person, plan, rhythm, step, stock

from moss import agenda, memory, store
from moss.agenda import Item
from moss.memory import Content, Word
from moss.scheduler import TZ

EARLY = datetime(2027, 1, 15, 9, 0, tzinfo=TZ)  # a yes long before everything below
EVENING = time(18, 0)


def d(text: str) -> date:
    """`02-07` is 7 February 2027; a full date stays as it is."""
    return date.fromisoformat(text if len(text) == 10 else f"2027-{text}")


def at(text: str) -> datetime:
    day, clock = text.split(" ")
    return datetime.combine(d(day), time.fromisoformat(clock), TZ)


def days(first: str, last: str) -> list[date]:
    return [d(first) + timedelta(days=n) for n in range((d(last) - d(first)).days + 1)]


# ---- task 1: rhythm ----------------------------------------------------------------------------------------------


def told(content: Any, first: str, last: str, yes: datetime = EARLY) -> list[tuple[date, date]]:
    """(day of the daily briefing, day it is about) with a briefing every morning."""
    return [
        (day, term)
        for day in days(first, last)
        for term in agenda.rhythm_due(content, yes, day, last_daily=day - timedelta(days=1)).upcoming
    ]


def terms(content: Any, first: str, last: str) -> list[date]:
    assert content.lead_days == 0
    found = told(content, first, last)
    assert all(day == term for day, term in found)
    return [term for _, term in found]


def test_r1_the_31st_of_every_month_stays_the_31st() -> None:
    rent = rhythm("Miete", first_on=d("01-31"), every=1, unit="month", lead_days=0, at=None)
    assert terms(rent, "01-16", "05-31") == [d("01-31"), d("02-28"), d("03-31"), d("04-30"), d("05-31")]


def test_r2_the_29th_of_february_every_year() -> None:
    yearly = rhythm(first_on=d("2024-02-29"), every=12, unit="month", lead_days=0, at=None)
    assert terms(yearly, "2027-02-01", "2028-03-31") == [d("2027-02-28"), d("2028-02-29")]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (rhythm(first_on=d("01-30"), unit="month", lead_days=0), ["01-30", "02-28", "03-30", "04-30"]),
        (rhythm(first_on=d("01-29"), unit="month", lead_days=0), ["01-29", "02-28", "03-29", "04-29"]),
        (rhythm(first_on=d("2026-11-30"), every=3, unit="month", lead_days=0), ["02-28"]),
    ],
)
def test_r3_short_months(content: Any, expected: list[str]) -> None:
    assert terms(content, "01-16", "04-30") == [d(e) for e in expected]


def test_r3_every_three_months_and_every_two_weeks_over_the_new_year() -> None:
    quarter = rhythm(first_on=d("2027-08-31"), every=3, unit="month", lead_days=0)
    assert terms(quarter, "2027-08-01", "2028-06-01") == [
        d("2027-08-31"),
        d("2027-11-30"),
        d("2028-02-29"),
        d("2028-05-31"),
    ]
    fortnight = rhythm(first_on=d("2027-12-08"), every=2, unit="week", lead_days=0)
    assert terms(fortnight, "2027-12-01", "2028-02-01") == [
        d("2027-12-08"),
        d("2027-12-22"),
        d("2028-01-05"),
        d("2028-01-19"),
    ]


def test_r3_the_notice_lies_before_the_turn_of_the_month_and_the_year() -> None:
    monthly = rhythm(first_on=d("2028-01-02"), unit="month", lead_days=5, at=None)
    assert told(monthly, "2027-12-01", "2028-02-28") == [
        (d("2027-12-28"), d("2028-01-02")),
        (d("2028-01-28"), d("2028-02-02")),
        (d("2028-02-26"), d("2028-03-02")),
    ]


def test_r4_nothing_before_the_first_day() -> None:
    weekly = rhythm(first_on=d("03-03"), lead_days=1)
    assert told(weekly, "01-16", "03-10") == [(d("03-02"), d("03-03")), (d("03-09"), d("03-10"))]


def test_r4_a_lead_longer_than_the_beat_tells_every_date_once() -> None:
    weekly = rhythm(first_on=d("03-03"), lead_days=10)
    assert told(weekly, "02-01", "03-14") == [
        (d("02-21"), d("03-03")),
        (d("02-28"), d("03-10")),
        (d("03-07"), d("03-17")),
        (d("03-14"), d("03-24")),
    ]


def test_r4_a_late_yes_tells_every_date_still_to_come_once() -> None:
    weekly = rhythm(first_on=d("03-03"), lead_days=10)
    assert told(weekly, "03-01", "03-14", at("03-01 12:00")) == [
        (d("03-02"), d("03-03")),
        (d("03-02"), d("03-10")),
        (d("03-07"), d("03-17")),
        (d("03-14"), d("03-24")),
    ]


def single(content: Any, day: str, yes: datetime = EARLY) -> date | None:
    return agenda.rhythm_due(content, yes, d(day), last_daily=None).single


def test_r5_the_bin_is_told_the_day_before_and_not_again() -> None:
    papers = rhythm(first_on=d("01-20"), lead_days=1, at=time(19, 0))  # Wednesdays
    assert told(papers, "02-01", "02-07") == [(d("02-02"), d("02-03"))]
    assert [day for day in days("02-01", "02-07") if single(papers, day.isoformat())] == [d("02-02")]
    assert single(papers, "02-02") == d("02-03")


def test_r5_without_a_time_there_is_no_single_message() -> None:
    assert single(rhythm(lead_days=1, at=None), "02-02") is None


@pytest.mark.parametrize(("first", "last"), [("03-27", "03-29"), ("10-30", "11-01")])
def test_r6_the_days_around_a_clock_change_come_once_each(first: str, last: str) -> None:
    three = days(first, last)
    for lead in (0, 1):
        for start in three:
            weekly = rhythm(first_on=start, lead_days=lead, at=None)
            notice = start - timedelta(days=lead)
            assert told(weekly, (three[0] - timedelta(days=1)).isoformat(), last) == [(notice, start)]


@pytest.mark.parametrize(
    ("yes", "singles", "daily"),
    [
        ("02-02 12:00", ["02-02", "02-09"], [("02-03", "02-03"), ("02-09", "02-10")]),
        ("02-02 19:30", ["02-09"], [("02-03", "02-03"), ("02-09", "02-10")]),
        ("02-02 19:00", ["02-09"], [("02-03", "02-03"), ("02-09", "02-10")]),
        ("02-03 08:00", ["02-09"], [("02-09", "02-10")]),
        ("02-02 05:00", ["02-02", "02-09"], [("02-02", "02-03"), ("02-09", "02-10")]),  # before that day's briefing
    ],
)
def test_r7_a_yes_after_the_day_of_the_notice(yes: str, singles: list[str], daily: list[tuple[str, str]]) -> None:
    papers = rhythm(first_on=d("01-20"), lead_days=1, at=time(19, 0))
    since = yes[:5]  # a day before the yes would mean a wrong clock (A3)
    assert [x for x in days(since, "02-10") if single(papers, x.isoformat(), at(yes))] == [d(s) for s in singles]
    assert told(papers, since, "02-10", at(yes)) == [(d(a), d(b)) for a, b in daily]


def test_r8_a_yes_three_days_after_the_notice_is_told_once_with_the_date() -> None:
    monthly = rhythm(first_on=d("02-20"), unit="month", lead_days=7, at=None)  # notice on 13 February
    assert told(monthly, "02-16", "03-01", at("02-16 12:00")) == [(d("02-17"), d("02-20"))]


@pytest.mark.parametrize(("unit", "first"), [("week", "9999-12-29"), ("month", "9999-12-15")])
def test_s3_a_rhythm_at_the_end_of_time_has_no_next_date(unit: str, first: str) -> None:
    last = rhythm(first_on=d(first), unit=unit, lead_days=0, at=None)
    end = date.max
    assert agenda.rhythm_due(last, EARLY, d(first), last_daily=None).upcoming == (d(first),)
    assert agenda.rhythm_due(last, EARLY, end, last_daily=end - timedelta(days=1)).upcoming == ()
    long = rhythm(first_on=d(first), unit=unit, lead_days=365, at=None)
    assert agenda.rhythm_due(long, EARLY, end, last_daily=None).upcoming == ()


def test_s3_a_notice_today_for_a_date_after_the_end_of_time() -> None:
    last = rhythm(first_on=date.max, lead_days=7, at=time(19, 0))
    assert agenda.rhythm_due(last, EARLY, date.max, last_daily=None) == agenda.RhythmDue((), None, None)


def test_s3_a_rhythm_at_the_beginning_of_time() -> None:
    old = rhythm(first_on=date.min, lead_days=365, at=None)
    assert told(old, "02-01", "02-07") == [(d("02-07"), d("2028-02-07"))]  # Mondays


# ---- task 1: stock -----------------------------------------------------------------------------------------------


def cat_food(**changes: Any) -> Any:
    base = {"amount": 1000, "per_day": 150, "lead_days": 3, "buffer_days": 1, "counted_on": d("02-01")}
    return stock(**(base | changes))


def test_s1_the_day_to_order() -> None:
    due = agenda.stock_due(cat_food(), d("02-01"))  # six whole days: 1 to 6 February, nothing left on the 7th
    assert (due.order_on, due.days_left) == (d("02-03"), 6)
    assert agenda.stock_due(cat_food(), d("02-05")).days_left == 2
    assert agenda.stock_due(cat_food(), d("02-09")).days_left == 0


@pytest.mark.parametrize(
    ("changes", "order_on", "left"),
    [
        ({"amount": 900}, "02-03", 6),  # exactly six days
        ({"amount": 899}, "02-02", 5),
        ({"amount": 0}, "01-28", 0),
        ({"amount": 30, "per_day": 1}, "02-27", 30),  # 0.30 at 0.01 a day: 1 February to 2 March, empty on the 3rd
        ({"amount": 29, "per_day": 1}, "02-26", 29),
    ],
)
def test_s2_exact_days(changes: dict[str, int], order_on: str, left: int) -> None:
    due = agenda.stock_due(cat_food(**changes), d("02-01"))
    assert (due.order_on, due.days_left) == (d(order_on), left)


HUGE = 2**63 - 1


@pytest.mark.parametrize(
    ("changes", "order_on"),
    [
        ({"amount": HUGE, "per_day": 1}, date.max),
        ({"lead_days": HUGE}, date.min),
        ({"buffer_days": HUGE}, date.min),
        ({"counted_on": date.max}, date.max),
        ({"counted_on": date.min, "amount": 0}, date.min),
    ],
)
def test_s3_huge_numbers_stay_inside_the_calendar(changes: dict[str, Any], order_on: date) -> None:
    due = agenda.stock_due(cat_food(**changes), d("02-01"))
    assert due.order_on == order_on
    assert due.days_left >= 0


# ---- task 2: where a step belongs --------------------------------------------------------------------------------


def place(day: str | date, *, due: str = "02-10", yes: str = "01-15 09:00", **changes: Any) -> agenda.Placement:
    today = d(day) if isinstance(day, str) else day
    options: dict[str, Any] = {"last_daily": today - timedelta(days=1), "responsible": True, "own_yes": False}
    return agenda.placement(d(due), at(yes), today, **(options | changes))


def test_p1_p2_every_day_from_eight_before_to_thirty_after() -> None:
    """Due on Wednesday 10 February."""
    week = {d("02-07"), d("02-08"), d("02-09")}  # the weekly briefing of the Sunday before, or caught up after it
    for day in days("02-02", "03-12"):
        weekly = "week" if day in week else "overdue" if day > d("02-10") else None
        mine = place(day)
        assert mine.daily is (d("02-10") <= day <= d("02-13")), day
        assert mine.followup == (EVENING if day == d("02-10") else None), day
        assert mine.weekly == weekly, day
        other = place(day, responsible=False)
        assert other == agenda.Placement(daily=day == d("02-10"), followup=None, weekly=weekly), day


def test_p3_a_step_never_goes_by_itself() -> None:
    assert place("2028-03-16").weekly == "overdue"  # 400 days later
    assert place(date.max).weekly == "overdue"


def test_p7_a_yes_after_the_day_counts_from_the_yes() -> None:
    yes = "02-12 12:00"
    assert [x for x in days("02-13", "02-20") if place(x, yes=yes).daily] == [d("02-13"), d("02-14"), d("02-15")]
    assert not any(place(x, yes=yes, responsible=False).daily for x in days("02-13", "02-20"))
    assert all(place(x, yes=yes).weekly == "overdue" for x in days("02-12", "02-20"))
    assert place("02-12", yes=yes).followup == EVENING


def test_p7_a_yes_at_1759_still_gets_the_followup() -> None:
    assert place("02-10", yes="02-10 17:59").followup == EVENING
    assert place("02-10", yes="02-10 17:59", own_yes=True).followup == EVENING


@pytest.mark.parametrize(
    ("due", "clock"), [("02-10", "18:01"), ("02-10", "18:00"), ("02-10", "22:59"), ("02-14", "20:00")]
)
def test_p10_a_yes_after_six_reaches_the_other_at_once(due: str, clock: str) -> None:
    yes = f"{due} {clock}"
    assert place(due, due=due, yes=yes).followup == time.fromisoformat(clock)
    assert place(due, due=due, yes=yes, own_yes=True).followup is None
    assert place(due, due=due, yes=yes, responsible=False).followup is None
    assert place(d(due) + timedelta(days=1), due=due, yes=yes, own_yes=True).daily is True


def test_p10_a_late_yes_to_a_step_that_was_over_already_waits_for_the_morning() -> None:
    assert place("02-12", yes="02-12 20:00").followup is None
    assert place("02-13", yes="02-12 20:00").daily is True


def test_p9_due_on_a_sunday() -> None:
    sunday = place("02-14", due="02-14")
    assert sunday == agenda.Placement(daily=True, followup=None, weekly="today")
    assert place("02-07", due="02-14").weekly == "week"  # the last day of that week
    assert place("02-07", due="02-15").weekly is None


@pytest.mark.parametrize(("day", "last"), [("02-08", "02-14"), ("02-13", "02-14"), ("02-14", "02-21")])
def test_g4_the_week_ends_on_the_next_sunday(day: str, last: str) -> None:
    after = (d(last) + timedelta(days=1)).isoformat()
    assert place(day, due=last).weekly == "week"
    assert place(day, due=after).weekly is None


def test_g4_today_is_left_to_the_daily_briefing_on_a_weekday() -> None:
    assert place("02-08", due="02-08").weekly is None
    assert place("02-08", due="02-07").weekly == "overdue"


# ---- task 4: after days without a briefing (the arithmetic) ------------------------------------------------------


@pytest.mark.parametrize("gap", [1, 3, 4, 30])
def test_g1_everything_from_the_gap_is_told(gap: int) -> None:
    today = d("06-16")
    last = today - timedelta(days=gap + 1)
    for back in range(1, gap + 1):
        due = (today - timedelta(days=back)).isoformat()
        assert place(today, due=due, last_daily=last).daily is True
        assert place(today, due=due, last_daily=last, responsible=False).daily is False
        assert place(today + timedelta(days=1), due=due, last_daily=today).daily is (back < 3)
    before = last.isoformat()  # that day had its briefing
    assert place(today, due=before, last_daily=last).daily is (gap + 1 <= 3)


def test_g1_a_yes_on_the_last_day_with_a_briefing_is_caught_up() -> None:
    assert place("02-20", yes="02-12 12:00", last_daily=d("02-12")).daily is True
    assert place("02-20", yes="02-12 05:00", last_daily=d("02-12")).daily is False  # that briefing named it


@pytest.mark.parametrize("last", [None, "06-16", "06-20"])
def test_g3_without_a_usable_last_day_there_is_no_gap(last: str | None) -> None:
    given = None if last is None else d(last)
    assert place("06-16", due="06-13", last_daily=given).daily is True
    assert place("06-16", due="06-12", last_daily=given).daily is False
    weekly = rhythm(first_on=d("01-20"), lead_days=1, at=None)
    assert agenda.rhythm_due(weekly, EARLY, d("06-15"), last_daily=given).upcoming == (
        d("06-16"),
    )  # also a second time
    if last != "06-16":
        assert agenda.rhythm_due(weekly, EARLY, d("06-17"), last_daily=given) == agenda.RhythmDue((), None, None)


def test_g2_a_rhythm_in_the_gap() -> None:
    """Last briefing on Monday 14 June, today is Friday 18 June."""

    def due(term: str, lead: int = 1, **changes: Any) -> agenda.RhythmDue:
        content = rhythm(first_on=d(term), every=9, lead_days=lead, at=None)
        options: dict[str, Any] = {"last_daily": d("06-14")}
        return agenda.rhythm_due(content, EARLY, d("06-18"), **(options | changes))

    assert due("06-17") == agenda.RhythmDue((), d("06-17"), None)
    assert due("06-18") == agenda.RhythmDue((d("06-18"),), None, None)
    assert due("06-19", 2) == agenda.RhythmDue((d("06-19"),), None, None)
    assert due("06-15") == agenda.RhythmDue((), None, None)  # told on Monday
    assert due("06-17", last_daily=d("06-18")) == agenda.RhythmDue((), None, None)


def test_g2_only_the_last_missed_date_and_only_once() -> None:
    weekly = rhythm(first_on=d("01-20"), lead_days=0, at=None)  # Wednesdays
    due = agenda.rhythm_due(weekly, EARLY, d("06-18"), last_daily=d("05-18"))
    assert due == agenda.RhythmDue((), d("06-16"), None)
    assert agenda.rhythm_due(weekly, EARLY, d("06-19"), last_daily=d("06-18")).missed is None


def test_g2_a_missed_date_does_not_hide_the_next_one() -> None:
    weekly = rhythm(first_on=d("01-20"), lead_days=1, at=None)
    due = agenda.rhythm_due(weekly, EARLY, d("06-15"), last_daily=d("06-04"))
    assert due == agenda.RhythmDue((d("06-16"),), d("06-09"), None)


@pytest.mark.parametrize(
    ("yes", "missed"), [("06-15 12:00", "06-16"), ("06-16 12:00", None), ("06-16 05:00", None), ("06-17 12:00", None)]
)
def test_g2_only_dates_after_the_yes_are_missed(yes: str, missed: str | None) -> None:
    weekly = rhythm(first_on=d("01-20"), lead_days=0, at=None)
    due = agenda.rhythm_due(weekly, at(yes), d("06-18"), last_daily=d("05-18"))
    assert due.missed == (None if missed is None else d(missed))


# ---- fix round 1: a yes that lies in the future, because the clock was ahead and is right again ------------------


def test_a3_a_yes_later_than_today_counts_as_given_long_ago() -> None:
    """Said on 7 April by a wrong clock; the step is due on Tuesday 30 March."""
    for day in days("03-22", "04-06"):
        for responsible in (True, False):
            wrong = place(day, due="03-30", yes="04-07 20:00", responsible=responsible)
            assert wrong == place(day, due="03-30", responsible=responsible), day
    assert place("03-30", due="03-30", yes="04-07 20:00", own_yes=True).followup == EVENING


def test_a3_a_rhythm_is_told_although_the_yes_lies_in_the_future() -> None:
    papers = rhythm(first_on=d("03-30"), lead_days=0, at=time(19, 0))
    yes = at("04-07 20:00")
    assert told(papers, "03-28", "04-06", yes) == [(d("03-30"), d("03-30")), (d("04-06"), d("04-06"))]
    assert [x for x in days("03-28", "04-06") if single(papers, x.isoformat(), yes)] == [d("03-30"), d("04-06")]
    assert agenda.rhythm_due(papers, yes, d("04-01"), last_daily=d("03-28")).missed == d("03-30")


# ---- task 3: the lists from the memory ---------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


def propose(
    w: World,
    content: Content,
    *,
    by: int | None = M1,
    private: bool = False,
    made: datetime = EARLY,
    health: bool = False,
) -> int:
    health = health or (isinstance(content, memory.Plan) and content.kind == "checkup")  # the memory insists on it
    number = memory.propose(w.conn, content, created_by=by, private=private, health=health, now=int(made.timestamp()))
    assert number is not None
    said = content.origin in ("person", "text") if isinstance(content, memory.Plan) else not isinstance(content, Word)
    if said and by is not None:  # the chat shows it to the one who said it, and notes that
        memory.set_marker(w.conn, f"shown-{by}-{number}", made.date().isoformat())
    return number


def chat_shown(w: World) -> dict[tuple[int, int], date]:
    return {(m, n): date.fromisoformat(on) for m in (M1, M2) for n, on in memory.marks(w.conn, m, "shown").items()}


def add(w: World, content: Content, *, yes: datetime = EARLY, yes_by: int = M1, **options: Any) -> int:
    """An active entry, through the real yes; the proposal is as old as the yes."""
    number = propose(w, content, made=yes, **options)
    assert memory.activate(w.conn, yes_by, number, int(yes.timestamp())).outcome == "activated"
    return number


def todo(
    w: World, text: str, due: str, *, yes: datetime = EARLY, yes_by: int = M1, private: bool = False, **who: Any
) -> int:
    """A plan with this one step; the number of the step."""
    content = plan(f"Plan {text}", target_on=d("2029-01-01"), steps=(step(text, due_on=d(due), **who),))
    entry = memory.entry(w.conn, M1, add(w, content, yes=yes, yes_by=yes_by, private=private))
    assert entry is not None and isinstance(entry.content, memory.Plan)
    number = entry.content.steps[0].id
    assert number is not None
    return number


MINE = {"owner": "member", "member_id": M1}
YOURS = {"owner": "member", "member_id": M2}


def daily(w: World, member: int, day: str, last: str | None = None) -> tuple[Item, ...]:
    return agenda.daily(w.conn, member, d(day), last_daily=None if last is None else d(last))


def weekly(
    w: World, member: int, day: str, shown: dict[int, date] | None = None, asked: dict[int, date] | None = None
) -> tuple[Item, ...]:
    """`shown` and `asked` by number only: both parents on the same day."""
    seen, again = ({(m, n): on for n, on in (by or {}).items() for m in (M1, M2)} for by in (shown, asked))
    return agenda.weekly(w.conn, member, d(day), shown=chat_shown(w) | seen, asked=again)


def singles(w: World, member: int, day: str) -> tuple[Item, ...]:
    return agenda.singles(w.conn, member, d(day))


def brief(items: tuple[Item, ...]) -> list[tuple[str, str]]:
    return [(i.block, i.text) for i in items]


def texts(items: tuple[Item, ...], block: str) -> list[str]:
    return [i.text for i in items if i.block == block]


def test_p2_the_other_parent_sees_overdue_only_in_the_weekly_briefing(world: World) -> None:
    todo(world, "Kerzen", "02-10", **MINE)
    assert brief(daily(world, M1, "02-10")) == brief(daily(world, M2, "02-10")) == [("today", "Kerzen")]
    assert brief(daily(world, M1, "02-11")) == [("overdue", "Kerzen")]
    assert daily(world, M2, "02-11") == ()
    assert brief(weekly(world, M1, "02-14")) == brief(weekly(world, M2, "02-14")) == [("overdue", "Kerzen")]
    assert (brief(singles(world, M1, "02-10")), singles(world, M2, "02-10")) == ([("followup", "Kerzen")], ())


@pytest.mark.parametrize("owner", ["both", "open"])
def test_p4_both_and_open_reach_both_parents(world: World, owner: str) -> None:
    todo(world, "Kerzen", "02-10", owner=owner)
    for member in (M1, M2):
        assert brief(daily(world, member, "02-10")) == [("today", "Kerzen")]
        assert brief(singles(world, member, "02-10")) == [("followup", "Kerzen")]
        assert brief(daily(world, member, "02-11")) == [("overdue", "Kerzen")]


def test_p5_the_step_of_a_disabled_parent_counts_as_open(world: World) -> None:
    todo(world, "Kerzen", "02-10", **YOURS)
    assert daily(world, M1, "02-11") == ()
    world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert brief(singles(world, M1, "02-10")) == [("followup", "Kerzen")]
    assert brief(daily(world, M1, "02-11")) == [("overdue", "Kerzen")]
    [item] = daily(world, M1, "02-10")
    assert (item.owner, item.member_id) == ("open", None)
    assert brief(weekly(world, M1, "01-31")) == [("unowned", "Kerzen")]


def test_nobody_but_an_active_member_gets_a_list(world: World) -> None:
    todo(world, "Kerzen", "02-10", owner="both")
    world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    for member in (M2, 99):
        assert daily(world, member, "02-10") == weekly(world, member, "02-07") == singles(world, member, "02-10") == ()


def test_p6_a_moved_step_gets_a_followup_on_the_new_day(world: World) -> None:
    number = todo(world, "Kerzen", "02-10", **MINE)
    now = int(at("02-10 19:00").timestamp())
    assert memory.change_step(world.conn, M1, number, "move", now, due_on=d("02-12")).outcome == "changed"
    assert singles(world, M1, "02-10") == daily(world, M1, "02-11") == ()
    [item] = singles(world, M1, "02-12")
    assert (item.block, item.number, item.kind, item.at, item.on) == ("followup", number, "step", EVENING, d("02-12"))
    assert item.shows_on == d("02-12")


def test_p8_what_is_done_dropped_or_finished_is_nowhere(world: World) -> None:
    steps = tuple(step(t, due_on=d("02-10"), owner="both") for t in ("Erledigt", "Gestrichen", "Offen"))
    add(world, plan(steps=steps))
    now = int(at("02-01 12:00").timestamp())
    first, second, _ = (i.number for i in daily(world, M1, "02-10"))
    memory.change_step(world.conn, M1, first, "done", now)
    memory.change_step(world.conn, M1, second, "drop", now)
    finished = todo(world, "Fertig", "02-10", owner="both")
    assert memory.change_step(world.conn, M1, finished, "done", now).outcome == "finished"
    assert brief(daily(world, M1, "02-10")) == [("today", "Offen")]
    assert brief(singles(world, M1, "02-10")) == [("followup", "Offen")]
    assert brief(weekly(world, M1, "02-07")) == [("week", "Offen")]
    assert brief(weekly(world, M1, "02-14")) == [("overdue", "Offen")]


def test_p9_due_on_a_sunday_is_still_open_in_the_weekly_and_nowhere_else(world: World) -> None:
    todo(world, "Kerzen", "02-14", owner="both")
    assert brief(weekly(world, M1, "02-14")) == [("today", "Kerzen")]
    assert singles(world, M1, "02-14") == ()


@pytest.mark.parametrize(("due", "clock"), [("02-10", "18:01"), ("02-10", "22:59"), ("02-14", "20:00")])
@pytest.mark.parametrize(
    ("who", "reached"), [(MINE, []), (YOURS, [M2]), ({"owner": "open"}, [M2]), ({"owner": "both"}, [M2])]
)
def test_p10_the_yes_in_the_evening(
    world: World, due: str, clock: str, who: dict[str, Any], reached: list[int]
) -> None:
    todo(world, "Kerzen", due, yes=at(f"{due} {clock}"), yes_by=M1, **who)
    found = {m: singles(world, m, due) for m in (M1, M2)}
    assert [m for m in (M1, M2) if found[m]] == reached
    assert all(i.at == time.fromisoformat(clock) for m in reached for i in found[m])
    morning = (d(due) + timedelta(days=1)).isoformat()
    responsible = [M1, M2] if "member_id" not in who else [who["member_id"]]
    assert [m for m in (M1, M2) if texts(daily(world, m, morning), "overdue")] == responsible


def test_l9_an_empty_day_is_an_empty_list(world: World) -> None:
    assert daily(world, M1, "02-10") == weekly(world, M1, "02-07") == singles(world, M1, "02-10") == ()


def lists(w: World, member: int) -> list[tuple[Item, ...]]:
    """Every list on every day the entries of the tests below touch."""
    shown = {(m, n): d("02-07") for n in range(1, 40) for m in (M1, M2)}
    return [
        found
        for day in days("02-01", "02-28")
        for found in (
            agenda.daily(w.conn, member, day, last_daily=None),
            agenda.daily(w.conn, member, day, last_daily=d("01-20")),
            agenda.weekly(w.conn, member, day, shown={}, asked={}),
            agenda.weekly(w.conn, member, day, shown=shown, asked={}),
            agenda.singles(w.conn, member, day),
        )
    ]


def test_l1_l13_a_private_entry_changes_nothing_for_the_other_parent(world: World) -> None:
    child = add(world, person())
    for n in range(5):
        propose(world, plan(f"Idee {n}", origin="outlook", target_on=d(f"03-0{n + 1}")), by=None)
    todo(world, "Kerzen", "02-10", owner="both")
    add(world, rhythm())
    before = lists(world, M2)
    todo(world, "Geheim fällig", "02-10", private=True, owner="open")
    todo(world, "Geheim überfällig", "01-20", private=True, **MINE)
    propose(world, plan("Geheim eins", origin="outlook", target_on=d("02-27")), private=True)
    propose(world, plan("Geheim zwei", origin="code", target_on=d("02-28")), private=True)
    propose(world, plan("Geheim Chat"), private=True)
    checkup = plan("Geheim drei", kind="checkup", origin="code", about=child, end_on=d("03-01"))
    propose(world, checkup, private=True)
    assert lists(world, M2) == before
    mine = weekly(world, M1, "02-07")
    assert texts(mine, "new") == ["Geheim drei", "Geheim eins", "Geheim zwei"]
    assert texts(mine, "more") == [f"Idee {n}" for n in range(5)]
    assert texts(mine, "again") == ["Geheim Chat"]
    theirs = weekly(world, M2, "02-07")
    assert (texts(theirs, "new"), texts(theirs, "more")) == (["Idee 0", "Idee 1", "Idee 2"], ["Idee 3", "Idee 4"])
    assert texts(daily(world, M1, "02-10"), "today") == ["Kerzen", "Geheim fällig"]


def test_l2_nothing_proposed_is_due(world: World) -> None:
    propose(world, plan(steps=(step(due_on=d("02-10"), owner="both"),)))
    propose(world, rhythm(first_on=d("02-10"), lead_days=0))
    propose(world, stock(counted_on=d("02-01"), amount=0))
    for day in days("02-05", "02-12"):
        assert daily(world, M1, day.isoformat()) == singles(world, M1, day.isoformat()) == ()
    assert {i.block for i in weekly(world, M1, "02-07")} == {"again"}


def test_l3_a_proposal_of_moss(world: World) -> None:
    def idea(title: str, made: str) -> int:
        return propose(world, plan(title, origin="outlook", target_on=d("05-01")), by=None, made=at(f"{made} 17:00"))

    sunday = "03-07"
    ids = {t: idea(t, m) for t, m in {"Alter 1": "03-06", "Alter 7": "02-28", "Alter 60": "01-06"}.items()}
    assert texts(weekly(world, M1, sunday), "new") == list(ids)
    shown = {ids["Alter 1"]: d("02-28"), ids["Alter 7"]: d(sunday)}
    found = weekly(world, M1, sunday, shown)
    assert (texts(found, "again"), texts(found, "new")) == (["Alter 1"], ["Alter 7", "Alter 60"])
    asked = {ids["Alter 1"]: d(sunday)}
    assert weekly(world, M1, sunday, shown, asked) == found  # calculated once more on the same evening
    assert "Alter 1" not in {i.text for i in weekly(world, M1, "03-08", shown, asked)}
    assert memory.mark_asked_again(world.conn, M1, ids["Alter 1"], int(at("03-07 18:00").timestamp()))
    assert texts(weekly(world, M1, "03-13", shown), "again") == ["Alter 1", "Alter 7"]  # the mark alone hides nothing
    memory.reject(world.conn, M1, ids["Alter 60"], int(at("03-07 18:01").timestamp()))
    for day in ("03-14", "03-21"):  # expired, rejected
        assert [i.text for i in weekly(world, M1, day, shown)] == ["Alter 7"]


def test_l3_memory_decides_what_is_open(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    propose(world, plan("Idee", origin="outlook"), by=None)
    asked: list[int] = []
    monkeypatch.setattr(memory, "is_open", lambda entry, now: asked.append(now))
    assert weekly(world, M1, "02-07") == ()
    assert asked == [int(at("02-07 18:00").timestamp())]


def test_l4_what_came_from_the_chat_is_asked_again_from_the_next_sunday_on(world: World) -> None:
    contents = {
        "Plan": plan("Plan", target_on=d("05-01")),
        "Brief": plan("Brief", target_on=d("05-01"), origin="text"),
        "Tonne": rhythm("Tonne"),
        "Futter": stock("Futter"),
        "Lena": person(),
    }
    for made in ("02-06 23:59", "02-07 00:00"):
        for content in contents.values():
            propose(world, content, made=at(made))
    first = weekly(world, M1, "02-07")
    assert [i.block for i in first] == ["again"] * 5
    assert [i.text for i in first] == list(contents)
    assert [i.kind for i in first] == ["plan", "plan", "rhythm", "stock", "fact"]
    assert weekly(world, M1, "02-08") == tuple(  # caught up on Monday: what came on Sunday waits for its own Sunday
        replace(i, shows_on=d("02-08")) for i in first
    )
    assert len(weekly(world, M1, "02-14")) == 10


def test_l4_the_other_parent_was_not_in_the_chat_and_sees_it_twice_too(world: World) -> None:
    numbers = [propose(world, c, made=at("02-06 12:00")) for c in (rhythm("Tonne"), plan("Fest", target_on=d("05-01")))]
    propose(world, plan("frisch", target_on=d("05-01")), made=at("02-07 12:00"))
    assert brief(weekly(world, M1, "02-07")) == [("again", "Tonne"), ("again", "Fest")]
    assert brief(weekly(world, M2, "02-07")) == [("new", "Tonne"), ("new", "Fest")]
    shown = {n: d("02-07") for n in numbers}
    assert brief(weekly(world, M2, "02-14", shown))[:2] == [("again", "Tonne"), ("again", "Fest")]
    assert brief(weekly(world, M2, "02-21", shown, {n: d("02-14") for n in numbers})) == [("new", "frisch")]


def test_l4_only_the_marker_says_who_has_seen_it_not_the_creator(world: World) -> None:
    """Both add a step to one open proposal. Its creator stays Anna, but the last version is by Jonas."""
    number = propose(world, plan("Fest", target_on=d("05-01")), made=at("02-04 12:00"))
    steps = (step("Kerzen"), step("Kuchen"))
    changed = memory.propose_change(
        world.conn,
        M2,
        number,
        plan("Fest", target_on=d("05-01"), steps=steps),
        health=False,
        now=int(at("02-05 12:00").timestamp()),
    )
    memory.set_marker(world.conn, f"shown-{M2}-{changed}", "2027-02-05")
    entry = memory.entry(world.conn, M1, changed)
    assert entry is not None and entry.created_by == M1
    assert brief(weekly(world, M1, "02-07")) == [("new", "Fest")]
    assert brief(weekly(world, M2, "02-07")) == [("again", "Fest")]


def test_l5_an_unknown_word_is_never_in_a_list(world: World) -> None:
    propose(world, Word("Halskette"))
    add(world, Word("Kerze"))
    assert all(found == () for found in lists(world, M1))


def test_l4_a_new_version_nobody_has_seen_is_new_also_after_the_second_question(world: World) -> None:
    """The marker of the second question moves to the new version, the one of the reading does not (W3-0)."""
    old = propose(world, idea("Zoo"), by=None)
    for kind, day in (("shown", "2027-02-07"), ("asked", "2027-02-14")):
        memory.set_marker(world.conn, f"{kind}-{M1}-{old}", day)
    new = memory.propose_change(
        world.conn, M2, old, idea("Zoo teuer"), health=False, now=int(at("02-16 12:00").timestamp())
    )
    asked = {n: date.fromisoformat(day) for n, day in memory.marks(world.conn, M1, "asked").items()}
    assert asked == {new: d("02-14")}
    [item] = weekly(world, M1, "02-21", {}, asked)
    assert (item.number, item.block) == (new, "new")


def test_l11_a_proposal_whose_day_is_over_is_not_asked(world: World) -> None:
    for title, target, end in (
        ("Ziel gestern", "02-06", None),
        ("Ziel heute", "02-07", None),
        ("Ende gestern", "02-01", "02-06"),
        ("Ende heute", "02-01", "02-07"),
        ("läuft", "02-01", "02-20"),
    ):
        end_on = None if end is None else d(end)
        propose(world, plan(title, origin="outlook", target_on=d(target), end_on=end_on), by=None)
    found = weekly(world, M1, "02-07")
    assert [i.text for i in found] == ["Ziel heute", "Ende heute", "läuft"]
    assert (found[2].on, found[2].until) == (d("02-01"), d("02-20"))


def test_a_checkup_needs_its_child_to_be_asked_but_not_to_go_on(world: World) -> None:
    child = add(world, person())
    exam = plan(
        "U7",
        kind="checkup",
        origin="code",
        about=child,
        target_on=d("03-01"),
        steps=(step("Termin", due_on=d("02-10")),),
    )
    propose(world, exam, private=True)
    add(world, exam, private=True)
    [due] = daily(world, M1, "02-10")
    [asked] = weekly(world, M1, "02-14")[1:]
    assert [(i.checkup, i.child) for i in (due, asked)] == [(True, child)] * 2
    assert memory.forget(world.conn, M1, entry_id=child)  # a shared check-up goes with the child, a private one stays
    [due] = daily(world, M1, "02-10")
    assert (due.checkup, due.child) == (True, None)
    assert brief(weekly(world, M1, "02-14")) == [("overdue", "Termin")]


def test_l12_every_proposal_is_shown_in_full_exactly_twice(world: World) -> None:
    child = add(world, person())
    ends = {"U in 29": "03-08", "U in 28": "03-07"}
    for title, end in ends.items():
        exam = plan(title, kind="checkup", origin="code", about=child, target_on=d("03-05"), end_on=d(end))
        propose(world, exam, by=None)
    targets = {"G": "03-04", "F": "03-02", "E": "02-28", "D": "02-26", "C": "02-24", "B": "02-22", "A": "02-20"}
    for n, (title, target) in enumerate(targets.items()):
        propose(world, plan(title, origin=("outlook", "code")[n % 2], target_on=d(target)), by=None)
    shown: dict[int, date] = {}
    asked: dict[int, date] = {}
    seen: list[tuple[list[str], list[str], list[str]]] = []
    for sunday in ("02-07", "02-14", "02-21", "02-28", "03-07"):
        found = weekly(world, M1, sunday, shown, asked)
        assert found == weekly(world, M2, sunday, shown, asked)
        seen.append((sorted(texts(found, "again")), texts(found, "new"), texts(found, "more")))
        for item in found:  # what V10 will do
            if item.block == "new":
                shown[item.number] = d(sunday)
            if item.block == "again":
                asked[item.number] = d(sunday)
                assert memory.mark_asked_again(world.conn, M1, item.number, int(at(f"{sunday} 18:00").timestamp()))
    assert seen == [
        ([], ["U in 28", "A", "B"], ["C", "D", "E", "F", "G", "U in 29"]),
        (["A", "B", "U in 28"], ["U in 29", "C", "D"], ["E", "F", "G"]),
        (["C", "D", "U in 29"], ["E", "F", "G"], []),
        (["E", "F", "G"], [], []),
        ([], [], []),
    ]


def test_l6_the_order_is_always_the_same(world: World) -> None:
    """Stored in the opposite order of what is expected, so the numbers alone would give the wrong one."""
    child = add(world, person())
    propose(world, plan("Neu", origin="outlook"), by=None)
    propose(world, plan("Chat"))
    add(world, stock("Futter spät", counted_on=d("02-07"), amount=1350))  # empty on the 16th, order on the 6th
    add(world, stock("Futter früh", counted_on=d("02-07"), amount=1200))
    add(world, rhythm("ohne Uhrzeit", first_on=d("02-07"), lead_days=0, at=None))
    add(world, rhythm("19 Uhr", first_on=d("02-07"), lead_days=0, at=time(19, 0)))
    add(world, rhythm("7 Uhr", first_on=d("02-07"), lead_days=0, at=time(7, 0)))
    add(world, rhythm("verpasst", first_on=d("02-05"), lead_days=0, at=None))
    todo(world, "in 14 Tagen", "02-21")
    todo(world, "Mittwoch", "02-10", **MINE)
    todo(world, "heute zwei", "02-07", owner="both")
    todo(world, "heute eins", "02-07", owner="both")
    todo(world, "vorgestern", "02-05", owner="both")
    todo(world, "vor drei Tagen", "02-04", owner="both")
    assert child == 1
    assert brief(daily(world, M1, "02-07", "02-03")) == [
        ("overdue", "vor drei Tagen"),
        ("overdue", "vorgestern"),
        ("today", "heute zwei"),
        ("today", "heute eins"),
        ("rhythm", "7 Uhr"),
        ("rhythm", "19 Uhr"),
        ("rhythm", "ohne Uhrzeit"),
        ("missed", "verpasst"),
        ("stock", "Futter früh"),
        ("stock", "Futter spät"),
    ]
    assert brief(weekly(world, M1, "02-07")) == [
        ("overdue", "vor drei Tagen"),
        ("overdue", "vorgestern"),
        ("today", "heute zwei"),
        ("today", "heute eins"),
        ("week", "Mittwoch"),
        ("week", "verpasst"),
        ("week", "ohne Uhrzeit"),
        ("week", "19 Uhr"),
        ("week", "7 Uhr"),
        ("unowned", "in 14 Tagen"),
        ("stock", "Futter früh"),
        ("stock", "Futter spät"),
        ("again", "Chat"),
        ("new", "Neu"),
    ]


def test_a14_singles_put_the_followups_first_then_the_rhythms_by_time(world: World) -> None:
    add(world, rhythm("20 Uhr", first_on=d("02-10"), lead_days=0, at=time(20, 0)))
    add(world, rhythm("7 Uhr", first_on=d("02-10"), lead_days=0, at=time(7, 0)))
    todo(world, "Kerzen", "02-10", owner="both")
    todo(world, "Laterne", "02-10", owner="both")
    found = singles(world, M1, "02-10")
    assert [(i.block, i.text, i.at) for i in found] == [
        ("followup", "Kerzen", EVENING),
        ("followup", "Laterne", EVENING),
        ("rhythm", "7 Uhr", time(7, 0)),
        ("rhythm", "20 Uhr", time(20, 0)),
    ]


def test_l7_an_open_step_of_this_week_stands_there_once(world: World) -> None:
    for text, due in (("morgen", "02-08"), ("in 14 Tagen", "02-21"), ("in 15 Tagen", "02-22")):
        todo(world, text, due)
    todo(world, "beide", "02-20", owner="both")
    assert brief(weekly(world, M1, "02-07")) == [("week", "morgen"), ("unowned", "in 14 Tagen")]


def test_an_item_says_everything_v10_needs(world: World) -> None:
    number = todo(world, "Kerzen", "02-10", due_fixed=True, **MINE)
    papers = add(world, rhythm())
    food = add(world, stock(counted_on=d("02-01"), buffer_days=1))
    [bin_, cat] = daily(world, M1, "02-02", "02-01") + daily(world, M1, "02-03", "02-02")
    assert (bin_.kind, bin_.number, bin_.shows_on, bin_.on, bin_.at) == (
        "rhythm",
        papers,
        d("02-02"),
        d("02-03"),
        time(19, 0),
    )
    assert (cat.kind, cat.number, cat.on, cat.days_left) == ("stock", food, d("02-03"), 4)
    [candles] = [i for i in daily(world, M1, "02-10") if i.kind == "step"]
    assert (candles.number, candles.title, candles.owner, candles.member_id) == (number, "Plan Kerzen", "member", M1)
    assert (candles.fixed, candles.at, candles.days_left, candles.checkup) == (True, None, None, False)


def test_r5_the_week_names_the_day_of_the_bin_itself(world: World) -> None:
    add(world, rhythm())
    assert [(i.block, i.on) for i in weekly(world, M1, "02-07")] == [("week", d("02-10"))]


def test_s3_one_impossible_stock_does_not_break_the_rest(world: World) -> None:
    todo(world, "Kerzen", "02-10", owner="both")
    add(world, stock("viel", amount=HUGE, per_day=1))
    add(world, stock("lange Lieferzeit", lead_days=HUGE), yes=at("02-09 12:00"))
    add(world, stock("großer Puffer", amount=HUGE, buffer_days=HUGE), yes=at("02-09 12:00"))
    add(world, rhythm("spät", first_on=date.max, lead_days=365))
    assert brief(daily(world, M1, "02-10")) == [
        ("today", "Kerzen"),
        ("stock", "lange Lieferzeit"),
        ("stock", "großer Puffer"),
    ]
    assert texts(weekly(world, M1, "02-14"), "stock") == ["lange Lieferzeit", "großer Puffer"]
    for day in (date.min, date.max):
        agenda.daily(world.conn, M1, day, last_daily=None)
        agenda.weekly(world.conn, M1, day, shown={}, asked={})
        agenda.singles(world.conn, M1, day)


def test_s4_only_the_new_count_counts(world: World) -> None:
    old = add(world, stock(counted_on=d("02-01"), buffer_days=1))
    now = int(at("02-02 12:00").timestamp())
    new = memory.propose_change(
        world.conn, M1, old, stock(counted_on=d("02-02"), amount=3000, buffer_days=1), health=False, now=now
    )
    waiting = stock(counted_on=d("02-02"), amount=750, buffer_days=1)  # would be due on the 3rd as well
    memory.propose_change(world.conn, M1, old, waiting, health=False, now=now)
    assert [i.number for i in daily(world, M1, "02-03")] == [old]  # still the old one: nobody said yes
    assert memory.activate(world.conn, M1, new, now).outcome == "activated"
    assert daily(world, M1, "02-03") == ()
    assert [(i.number, i.on) for i in daily(world, M1, "02-18")] == [(new, d("02-18"))]  # empty on the 22nd


@pytest.mark.parametrize("amount", [1000, 0])
def test_s5_a_stock_entered_on_tuesday_is_told_on_wednesday(world: World, amount: int) -> None:
    add(world, stock(counted_on=d("02-02"), amount=amount, buffer_days=2), yes=at("02-02 12:00"))
    for member in (M1, M2):
        assert brief(daily(world, member, "02-03")) == [("stock", "Katzenfutter")]
    assert brief(weekly(world, M1, "02-28")) == [("stock", "Katzenfutter")]
    assert singles(world, M1, "02-03") == ()


def test_a8_a_stock_is_in_the_weekly_from_the_week_of_the_order_on(world: World) -> None:
    add(world, stock(counted_on=d("02-01"), amount=3000, buffer_days=3))  # empty on the 21st, order on the 15th
    assert weekly(world, M1, "02-07") == ()
    assert [i.days_left for i in weekly(world, M1, "02-14")] == [7]


def test_l8_no_content_in_repr_and_log(world: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(0)
    todo(world, "Quastenflosser", "02-10")
    add(world, rhythm("Quastenflosser", first_on=d("02-10"), lead_days=0))
    add(world, stock("Quastenflosser", amount=0))
    propose(world, plan("Quastenflosser"))
    propose(world, person("Quastenflosser"))
    found = daily(world, M1, "02-10") + weekly(world, M1, "02-07") + singles(world, M1, "02-10")
    assert {i.kind for i in found} == {"step", "rhythm", "stock", "plan", "fact"}
    assert all(i.text == "Quastenflosser" for i in found)
    assert "Quastenflosser" not in repr(found) + str(found) + caplog.text


# ---- task 4: after days without a briefing, the command, the scans -----------------------------------------------


def test_g1_g5_the_gap_belongs_to_one_person(world: World) -> None:
    todo(world, "meins", "06-11", **MINE)
    todo(world, "deins", "06-11", **YOURS)
    todo(world, "offen", "06-11")
    add(world, stock("Futter", counted_on=d("06-11"), amount=1500))  # empty on the 21st, order on the 11th
    assert brief(daily(world, M1, "06-16", "06-10")) == [
        ("overdue", "meins"),
        ("overdue", "offen"),
        ("stock", "Futter"),
    ]
    assert daily(world, M2, "06-16", "06-15") == ()
    assert texts(daily(world, M2, "06-16", "06-10"), "overdue") == ["deins", "offen"]
    assert daily(world, M1, "06-17", "06-16") == ()


def test_g2_missed_and_coming_rhythms_after_a_gap(world: World) -> None:
    for text, term in (("gestern", "06-17"), ("heute", "06-18"), ("morgen", "06-19")):
        add(world, rhythm(text, first_on=d(term), lead_days=1, at=time(19, 0)))
    found = daily(world, M1, "06-18", "06-14")
    assert [(i.block, i.text, i.on) for i in found] == [
        ("rhythm", "heute", d("06-18")),
        ("rhythm", "morgen", d("06-19")),
        ("missed", "gestern", d("06-17")),
    ]
    assert [i.text for i in singles(world, M1, "06-18")] == ["morgen"]  # never the one of yesterday


@pytest.mark.parametrize(("day", "left"), [("02-08", ["Mittwoch", "Sonntag"]), ("02-13", ["Sonntag"])])
def test_g4_a_weekly_briefing_caught_up_later(world: World, day: str, left: list[str]) -> None:
    todo(world, "überfällig", "02-05", **MINE)
    todo(world, "heute", day, **MINE)
    todo(world, "Mittwoch", "02-10", **MINE)
    todo(world, "Sonntag", "02-14", **MINE)
    todo(world, "Montag danach", "02-15", **MINE)
    add(world, rhythm("Tonne heute", first_on=d(day), lead_days=0))
    add(world, stock("Futter heute", counted_on=d(day), amount=1500))
    add(world, stock("Futter gestern", counted_on=d(day), amount=1350))
    found = weekly(world, M1, day)
    assert texts(found, "week") == left
    assert "überfällig" in texts(found, "overdue")
    assert not {"heute", "Tonne heute", "Futter heute"} & {i.text for i in found}
    assert texts(found, "stock") == ["Futter gestern"]
    assert {"heute", "Tonne heute", "Futter heute"} <= {i.text for i in daily(world, M1, day)}


class Command:
    """`python -m moss.agenda` inside this process: (exit code, stdout, stderr)."""

    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.path, self.monkeypatch, self.capsys = path, monkeypatch, capsys

    def __call__(self, member: int, day: str = "2027-03-28", path: Path | None = None) -> tuple[Any, str, str]:
        argv = ["agenda", "--db", str(path or self.path), "--member", str(member), "--day", day]
        self.monkeypatch.setattr(sys, "argv", argv)
        self.monkeypatch.delitem(sys.modules, "moss.agenda", raising=False)
        with pytest.raises(SystemExit) as stop:
            runpy.run_module("moss.agenda", run_name="__main__")
        out, err = self.capsys.readouterr()
        return stop.value.code, out, err


@pytest.fixture
def command(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Command:
    return Command(world.path, monkeypatch, capsys)


def test_l10_the_command_prints_the_same_twice_and_changes_nothing(world: World, command: Command) -> None:
    todo(world, "Kerzen", "03-28", owner="both")
    todo(world, "Geheim", "03-28", private=True, **MINE)
    add(world, rhythm("Tonne", first_on=d("03-28"), lead_days=0))
    propose(world, plan("Ostern", origin="outlook", target_on=d("04-20")), by=None)
    before = dump(world.conn)
    first = command(M1)
    code, out, err = first
    assert (code, err) == (0, "")
    assert command(M1) == first
    assert [line for line in out.splitlines() if not line.startswith(" ")] == [
        "Tagesbriefing 28.03.2027",
        "Wochenbriefing 28.03.2027",
        "Einzelmeldungen 28.03.2027",
    ]
    assert (out.count("Kerzen (Plan Kerzen)"), out.count("Geheim (Plan Geheim)"), out.count("Ostern")) == (2, 2, 1)
    code, out, err = command(M2)
    assert (code, err, "Kerzen" in out, "Geheim" in out) == (0, "", True, False)
    assert dump(world.conn) == before


def test_the_command_on_an_empty_day_and_for_nobody(command: Command) -> None:
    code, out, _ = command(M1)
    assert (code, out.splitlines()[1::2]) == (0, ["  nichts"] * 3)
    assert command(99) == (4, "", "moss-agenda: no such active member\n")
    assert command(M1, "morgen")[0] == 2


def test_the_command_needs_a_store_and_makes_none(world: World, command: Command) -> None:
    missing = world.path.with_name("none.db")
    assert command(M1, path=missing) == (3, "", "moss-agenda: database missing\n")
    assert not missing.exists()


def test_l10_calculating_writes_nothing(world: World) -> None:
    test_l6_the_order_is_always_the_same(world)
    before = dump(world.conn)
    world.conn.execute("PRAGMA query_only = ON")  # a write would raise
    assert any(lists(world, M1))
    assert dump(world.conn) == before


MAY_IMPORT = {
    "argparse",
    "os",
    "sys",
    "calendar",
    "collections.abc",
    "dataclasses",
    "datetime",
    "pathlib",
    "sqlite3",
    "typing",
}
MAY_IMPORT |= {"moss.memory", "moss.scheduler", "moss.store"}
MAY_USE = {"entries", "is_active_member", "is_open", "label"}  # of `memory`, besides its types


def source_problems(source: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names if a.name not in MAY_IMPORT]
        if isinstance(node, ast.ImportFrom):
            names = {f"moss.{a.name}" for a in node.names} if node.module == "moss" else {node.module}
            out += sorted(str(n) for n in names - MAY_IMPORT)
            if node.module == "moss.memory":
                out += [a.name for a in node.names if not a.name[0].isupper()]
            if node.module == "moss.store":
                out += [a.name for a in node.names if a.name in ("open_store", "migrate", "scrub")]
            if node.module == "moss.scheduler":
                out += [a.name for a in node.names if a.name not in ("TZ", "MORNING", "EVENING")]
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "memory":
            if node.attr not in MAY_USE and not node.attr[0].isupper():
                out.append(node.attr)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and "execute" in node.func.attr:
            out.append(node.func.attr)
        if isinstance(node, ast.Name) and node.id in ("getattr", "logging", "__import__"):
            out.append(node.id)
    return out


SOURCE = Path(agenda.__file__).read_text(encoding="utf-8")


def test_l10_the_source_reads_only() -> None:
    assert source_problems(SOURCE) == []
    assert "memory.entries(" in SOURCE


@pytest.mark.parametrize(
    "plant",
    [
        "from moss import claude",
        "from moss import privacy",
        "import moss.channel",
        "from moss.channel import Outbound",
        "from moss.memory import claim_notice",
        "from moss.scheduler import tick",
        "from moss.store import open_store",
        "memory.claim_notice(c, 1, 'daily', 0, d, counts=False, now=0)",
        "memory.mark_asked_again(c, 1, 1, 0)",
        "memory.names(c)",
        "conn.execute('DELETE FROM entry')",
        "getattr(memory, 'forget')",
        "import logging",
    ],
)
def test_l10_null_control_each_plant_is_found(plant: str) -> None:
    assert source_problems(SOURCE + "\n" + plant + "\n") != []


# ---- fix round 1: the lists --------------------------------------------------------------------------------------


@pytest.mark.parametrize("stamp", [int(at("04-07 20:00").timestamp()), 253402300799])  # the last one the store takes
def test_a3_the_lists_after_the_clock_was_corrected(world: World, stamp: int) -> None:
    todo(world, "Kerzen", "03-30", owner="both")
    add(world, rhythm("Tonne", first_on=d("03-30"), lead_days=0))
    propose(world, plan("Chat", target_on=d("05-01")))

    def everything() -> list[tuple[Item, ...]]:
        return [f(world, M1, x) for x in ("03-28", "03-30", "03-31", "04-04") for f in (daily, singles, weekly)]

    expected = everything()
    assert brief(expected[3]) == [("today", "Kerzen"), ("rhythm", "Tonne")]
    world.conn.execute("UPDATE entry SET decided_at = ? WHERE decided_at IS NOT NULL", (stamp,))
    world.conn.execute("DROP TRIGGER entry_fixed")
    world.conn.execute("UPDATE entry SET created_at = ?", (stamp,))
    assert everything() == expected


@pytest.mark.parametrize("health", [True, False])
def test_every_item_carries_the_health_of_its_entry(world: World, health: bool) -> None:
    add(world, plan("Knie", steps=(step(due_on=d("02-10")),)), health=health)
    add(world, rhythm(first_on=d("02-10"), lead_days=0), health=health)
    add(world, stock(amount=0), health=health)
    for origin in ("person", "outlook"):
        propose(world, plan(origin=origin), health=health)
    propose(world, stock("Salbe"), health=health)
    found = daily(world, M1, "02-10", "01-14") + weekly(world, M1, "02-07") + singles(world, M1, "02-10")
    assert {i.kind for i in found} == {"step", "rhythm", "stock", "plan"}
    assert {i.block for i in found} == {"today", "rhythm", "stock", "week", "again", "new", "followup"}
    assert {i.health for i in found} == {health}


def test_a5_known_open_one_unreadable_row_stops_the_lists_of_both_parents(world: World) -> None:
    """Loud, never a list with a hole. `memory.entries` reads a row before it asks who may see it, so even a private
    row of the other parent does it. If this test turns red because M1 gets a list: strike the residual."""
    hidden = add(world, plan("Geheim"), by=M2, private=True, yes_by=M2)
    todo(world, "Kerzen", "02-10", owner="both")
    world.conn.execute("DELETE FROM plan WHERE entry_id = ?", (hidden,))
    for member in (M1, M2):
        with pytest.raises(TypeError) as caught:
            daily(world, member, "02-10")
        assert "Geheim" not in str(caught.value)


# ---- fix round 1: the command only looks -------------------------------------------------------------------------

BROKEN = (5, "", "moss-agenda: the lists could not be calculated\n")


def folder(path: Path) -> dict[str, tuple[int, int, bytes]]:
    """Everything in the folder of the store: names, rights, times and bytes."""
    found = {}
    for p in sorted(path.parent.iterdir()):
        info = p.stat()
        found[p.name] = (info.st_mode, info.st_mtime_ns, p.read_bytes())
    return found


def test_a1_an_error_prints_one_fixed_line_and_no_content(world: World, command: Command) -> None:
    hidden = add(world, plan("Quastenflosser"), by=M2, private=True, yes_by=M2)
    world.conn.execute(
        "UPDATE plan SET title = CAST(CAST(title AS BLOB) || x'FF' AS TEXT) WHERE entry_id = ?", (hidden,)
    )
    with pytest.raises(sqlite3.OperationalError, match="Quastenflosser"):  # what must not reach the screen
        daily(world, M1, "02-10")
    world.close()
    assert command(M1) == command(M2) == BROKEN
    assert command(2**70) == BROKEN


def test_a2_the_command_leaves_a_closed_store_as_it_is(world: World, command: Command) -> None:
    todo(world, "Kerzen", "03-28", owner="both")
    world.conn.execute("INSERT INTO app_meta (key, value) VALUES ('scrub_due', '7')")  # a start would work it off
    world.close()
    before = folder(world.path)
    assert list(before) == ["m.db"]
    code, out, err = command(M1)
    assert (code, err, "Kerzen" in out) == (0, "", True)
    assert folder(world.path) == before


def left_behind(world: World, tmp_path: Path, *names: str) -> Path:
    """The files as a moss that was killed leaves them: the last writes are in the WAL only."""
    target = tmp_path / "left"
    target.mkdir(mode=0o700)
    for name in names:
        shutil.copy2(world.path.with_name(name), target / name)
    return target / "m.db"


def test_a2_the_command_sees_the_wal_and_leaves_it(world: World, command: Command, tmp_path: Path) -> None:
    world.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    todo(world, "Kerzen", "03-28", owner="both")
    path = left_behind(world, tmp_path, "m.db", "m.db-wal", "m.db-shm")
    before = folder(path)
    code, out, err = command(M1, path=path)
    assert (code, err, "Kerzen" in out) == (0, "", True)
    assert folder(path) == before


def test_a2_a_wal_that_cannot_be_read_without_writing_is_refused(
    world: World, command: Command, tmp_path: Path
) -> None:
    todo(world, "Kerzen", "03-28", owner="both")
    path = left_behind(world, tmp_path, "m.db", "m.db-wal")
    before = folder(path)
    assert command(M1, path=path) == (3, "", "moss-agenda: database was not closed, start moss once\n")
    assert folder(path) == before


def test_a2_an_unfinished_rollback_journal_is_refused(world: World, command: Command) -> None:
    world.close()
    world.path.with_name("m.db-journal").write_bytes(b"x")
    before = folder(world.path)
    assert command(M1) == (3, "", "moss-agenda: database was not closed, start moss once\n")
    assert folder(world.path) == before


@pytest.mark.parametrize(
    ("version", "message"),
    [
        (0, "database schema is not the current one"),
        (6, "database schema is not the current one"),
        (99, "database schema is newer than this moss"),
    ],
)
def test_a2_another_schema_is_refused_and_not_changed(
    command: Command, tmp_path: Path, version: int, message: str
) -> None:
    home = tmp_path / "other"
    home.mkdir(mode=0o700)
    path = home / "m.db"
    if version == 0:
        path.touch(mode=0o600)  # an empty file
    else:
        with pytest.MonkeyPatch.context() as m:
            m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:version])
            conn = store.open_store(path)
        conn.execute(f"PRAGMA user_version = {version}")
        conn.close()
    before = folder(path)
    assert list(before) == ["m.db"]
    assert command(M1, path=path) == (3, "", f"moss-agenda: {message}\n")
    assert folder(path) == before


def test_a6_a_file_set_to_read_only_keeps_no_trace_that_stops_moss(world: World, command: Command) -> None:
    todo(world, "Kerzen", "03-28", owner="both")
    world.close()
    world.path.chmod(0o400)
    before = folder(world.path)
    code, out, err = command(M1)
    assert (code, err, "Kerzen" in out) == (0, "", True)
    assert folder(world.path) == before
    world.path.chmod(0o600)
    store.open_store(world.path, create=False).close()


# ---- fix round 1, M3: what one parent sees never depends on what is private to the other -------------------------


class Sundays:
    """What V10 will do with the weekly lists: calculate, send, note per person, and tell the memory last."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.shown: dict[tuple[int, int], date] = {}
        self.asked: dict[tuple[int, int], date] = {}
        self.full: Counter[tuple[int, int]] = Counter()

    def lists(self, day: date, members: tuple[int, ...] = (M1, M2)) -> dict[int, tuple[Item, ...]]:
        shown = chat_shown(self.w) | self.shown
        return {m: agenda.weekly(self.w.conn, m, day, shown=shown, asked=self.asked) for m in members}

    def send(self, day: date, *, paused: int | None = None) -> dict[int, tuple[Item, ...]]:
        members = tuple(m for m in (M1, M2) if m != paused)
        found = self.lists(day, members)
        for member, items in found.items():
            for item in items:
                if item.block in ("new", "again"):
                    (self.shown if item.block == "new" else self.asked)[member, item.number] = day
                    self.full[member, item.number] += 1
        for number in {n for _, n in self.asked}:
            waiting = self.viewers(number)
            if waiting and all((m, number) in self.asked for m in waiting):
                memory.mark_asked_again(self.w.conn, waiting[0], number, stamp(day))
        assert self.lists(day, members) == found  # after a crash the same evening gives the same lists
        return found

    def viewers(self, number: int) -> list[int]:
        """The active parents who may see it."""
        conn = self.w.conn
        return [m for m in (M1, M2) if memory.is_active_member(conn, m) and memory.entry(conn, m, number) is not None]

    def is_open(self, number: int, day: date) -> bool:
        entry = memory.entry(self.w.conn, self.viewers(number)[0], number)
        return entry is not None and memory.is_open(entry, stamp(day))


def stamp(day: date) -> int:
    return int(datetime.combine(day, EVENING, TZ).timestamp())


def idea(title: str, target: str = "2028-01-01", **changes: Any) -> memory.Plan:
    return plan(title, **({"origin": "outlook", "target_on": d(target)} | changes))


def pick(*key: object, below: int) -> int:
    """The same invented number for the same key, on every machine."""
    return int.from_bytes(hashlib.sha256(repr(key).encode()).digest()[:8]) % below


def family(base: Path, seed: int, *, secret: bool) -> list[tuple[Item, ...]]:
    """Every list of parent 2 over ten Sundays and the days between. Without `secret` the private entries of parent 1
    are forgotten at once, so that all numbers stay the same."""
    base.mkdir()
    w = World(base)
    sundays, out = Sundays(w), []
    chat: dict[int, int] = {}  # who was asked in the chat already
    for n in range(14):  # seven private ideas of each parent stand before most of what follows
        by = (M1, M2)[n % 2]
        number = propose(w, idea(f"Vorn {n}", "02-22"), by=by, private=True)
        if by == M1 and not secret:
            assert memory.forget(w.conn, M1, entry_id=number)
    for week in range(10):
        sunday = d("02-07") + timedelta(days=7 * week)
        monday = datetime.combine(sunday - timedelta(days=6), time(12, 0), TZ)
        for n in range(pick(seed, week, "count", below=24)):
            key = (seed, week, n)
            private = pick(*key, "private", below=2) == 1
            by = (M1, M2)[pick(*key, "by", below=2)]
            origin = ("outlook", "code", "outlook", "code", "person", "text")[pick(*key, "origin", below=6)]
            target = sunday + timedelta(days=pick(*key, "target", below=90))
            due = sunday + timedelta(days=pick(*key, "due", below=20) - 5)
            content = plan(f"Idee {key}", origin=origin, target_on=target, steps=(step(due_on=due),))
            if pick(*key, "active", below=4) == 0:
                content = replace(content, target_on=d("2029-01-01"))
                number = add(w, content, by=by, private=private, yes=monday, yes_by=by)
            else:
                number = propose(w, content, by=by, private=private, made=monday)
                if origin in ("person", "text"):
                    chat[number] = by
            if private and by == M1 and not secret:
                assert memory.forget(w.conn, M1, entry_id=number)
        out.append(sundays.send(sunday)[M2])
        for day in days(sunday.isoformat(), (sunday + timedelta(days=6)).isoformat()):
            out += [agenda.daily(w.conn, M2, day, last_daily=None), agenda.singles(w.conn, M2, day)]
    ended = 0
    for number in {n for _, n in sundays.full}:
        viewers = sundays.viewers(number)
        entry = memory.entry(w.conn, viewers[0], number)
        if entry is not None and entry.asked_again_at is not None:
            assert [sundays.full[m, number] + (chat.get(number) == m) for m in viewers] == [2] * len(viewers)
            ended += len(viewers) == 2
    assert ended  # there are shared proposals that both have seen in full twice
    w.close()
    return out


@pytest.mark.parametrize("seed", range(12))
def test_m3_private_entries_of_one_parent_change_no_list_of_the_other(tmp_path: Path, seed: int) -> None:
    """Both have private entries, and moss marks what was asked. No proposal ends before both saw it in full twice."""
    without = family(tmp_path / "without", seed, secret=False)
    assert family(tmp_path / "with", seed, secret=True) == without
    blocks = {i.block for items in without for i in items}
    assert {"new", "more", "again", "today"} <= blocks  # the family is not too quiet to show anything


@pytest.mark.parametrize("secret", [False, True])
def test_m3_the_case_of_the_gate_two_weeks(world: World, secret: bool) -> None:
    """Parent 2 hides Z, and parent 1 may hide X: for parent 2, C is a title first and shown in full a week later."""
    if secret:
        propose(world, idea("X", "03-01"), private=True)
    propose(world, idea("Z", "03-01"), by=M2, private=True)
    for title in ("A", "B", "C"):
        propose(world, idea(title), by=None)
    sundays = Sundays(world)
    first, second = (sundays.send(d(x))[M2] for x in ("02-07", "02-14"))
    assert brief(first) == [("new", "Z"), ("new", "A"), ("new", "B"), ("more", "C")]
    assert brief(second) == [("again", "Z"), ("again", "A"), ("again", "B"), ("new", "C")]


@pytest.mark.parametrize("secret", [False, True])
def test_m3_each_parent_is_asked_again_at_their_own_pace(world: World, secret: bool) -> None:
    """Without X, parent 1 is asked about C again a week before parent 2. That does not end C for parent 2."""
    if secret:
        propose(world, idea("X", "03-01"), private=True)
    propose(world, idea("Z", "03-01"), by=M2, private=True)
    for title in ("A", "B", "C"):
        propose(world, idea(title), by=None)
    sundays = Sundays(world)
    found = [brief(sundays.send(d(x))[M2]) for x in ("02-07", "02-14", "02-21", "02-28")]
    assert found[2:] == [[("again", "C")], []]


def six_private_of_parent_2(w: World) -> int:
    for n in range(6):
        propose(w, idea(f"Z{n}", "03-01"), by=M2, private=True)
    return propose(w, idea("C"), by=None)


def blocks_of_c(found: dict[int, tuple[Item, ...]]) -> dict[int, list[str]]:
    return {m: [i.block for i in items if i.text == "C"] for m, items in found.items()}


def test_m3_no_proposal_ends_before_both_parents_saw_it_in_full_twice(world: World) -> None:
    number, sundays = six_private_of_parent_2(world), Sundays(world)
    assert [blocks_of_c(sundays.send(d(x))) for x in ("02-07", "02-14", "02-21", "02-28", "03-07")] == [
        {M1: ["new"], M2: ["more"]},
        {M1: ["again"], M2: ["more"]},
        {M1: [], M2: ["new"]},
        {M1: [], M2: ["again"]},
        {M1: [], M2: []},
    ]
    assert [sundays.is_open(number, d(x)) for x in ("02-28", "03-06", "03-07")] == [True, True, False]


def test_m3_a_parent_who_is_switched_off_is_not_waited_for(world: World) -> None:
    number, sundays = six_private_of_parent_2(world), Sundays(world)
    for day in ("02-07", "02-14"):
        sundays.send(d(day))
    world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert blocks_of_c(sundays.send(d("02-21"))) == {M1: [], M2: []}  # the last answer still missing was theirs
    assert [sundays.is_open(number, d(x)) for x in ("02-27", "02-28")] == [True, False]


def test_m3_a_parent_who_is_paused_is_waited_for(world: World) -> None:
    number, sundays = propose(world, idea("C"), by=None), Sundays(world)
    alone = [blocks_of_c(sundays.send(d(day), paused=M2))[M1] for day in ("02-07", "02-14", "02-21", "02-28")]
    assert alone == [["new"], ["again"], [], []]  # nobody is asked a third time while moss waits
    assert sundays.is_open(number, d("03-07"))
    found = [blocks_of_c(sundays.send(d(day)))[M2] for day in ("03-07", "03-14", "03-21")]
    assert found == [["new"], ["again"], []]
    assert not sundays.is_open(number, d("03-21"))


# ---- round 2, M4: what the other parent said in the chat has three places of its own ------------------------------


def test_m4_unanswered_chat_items_leave_the_ideas_of_moss_their_places(world: World) -> None:
    for n in range(3):
        propose(world, rhythm(f"Tonne {n}"))
    for title, target in (("in 10 Tagen", "02-17"), ("in 5 Tagen", "02-12")):
        propose(world, idea(title, target), by=None)
    ideas = [("new", "in 5 Tagen"), ("new", "in 10 Tagen")]
    assert brief(weekly(world, M2, "02-07")) == [*ideas, *(("new", f"Tonne {n}") for n in range(3))]
    assert brief(weekly(world, M1, "02-07")) == [*(("again", f"Tonne {n}") for n in range(3)), *ideas]


def test_m4_three_chat_items_every_week_do_not_hold_back_an_idea_of_moss(world: World) -> None:
    propose(world, idea("Idee", "03-09"), by=None)
    sundays, seen = Sundays(world), []
    for week in range(5):
        sunday = d("02-07") + timedelta(days=7 * week)
        monday = datetime.combine(sunday - timedelta(days=6), time(12, 0), TZ)
        for n in range(3):
            propose(world, rhythm(f"Tonne {week} {n}"), made=monday)
        found = sundays.send(sunday)[M2]
        seen.append([i.block for i in found if i.text == "Idee"])
        assert texts(found, "new")[-3:] == [f"Tonne {week} {n}" for n in range(3)]
    assert seen == [["new"], ["again"], [], [], []]


def test_m4_each_group_has_its_own_limit_and_everything_gets_its_turn(world: World) -> None:
    propose(world, plan("Fest", target_on=d("05-01")))  # the lowest number: it has waited longest
    for n in range(4):
        propose(world, rhythm(f"Tonne {n}"))
    for n in range(4):
        propose(world, idea(f"Idee {n}", f"05-0{n + 1}"), by=None)
    sundays = Sundays(world)
    found = [sundays.send(d(day))[M2] for day in ("02-07", "02-14", "02-21", "02-28")]
    first = ["Idee 0", "Idee 1", "Idee 2", "Fest", "Tonne 0", "Tonne 1"]
    rest = ["Idee 3", "Tonne 2", "Tonne 3"]
    assert [(texts(f, "new"), texts(f, "more"), sorted(texts(f, "again"))) for f in found] == [
        (first, rest, []),
        (rest, [], sorted(first)),
        ([], [], sorted(rest)),
        ([], [], []),
    ]


def test_m4_three_chat_items_every_week_do_not_hold_back_a_chat_plan(world: World) -> None:
    sundays, seen = Sundays(world), []
    for week in range(5):
        sunday = d("02-07") + timedelta(days=7 * week)
        monday = datetime.combine(sunday - timedelta(days=6), time(12, 0), TZ)
        for n in range(3):
            propose(world, rhythm(f"Tonne {week} {n}"), made=monday)
        if week == 0:
            propose(world, plan("Fest", target_on=d("03-09")), made=monday)
        seen.append([i.block for i in sundays.send(sunday)[M2] if i.text == "Fest"])
    assert seen == [["more"], ["new"], ["again"], [], []]


def test_m4_from_the_chat_first_what_is_due_until_the_next_weekly_briefing(world: World) -> None:
    propose(world, rhythm("Tonne"))
    for title, target, end in (
        ("in 8 Tagen", "02-15", None),
        ("in 7 Tagen", "02-14", None),
        ("morgen", "02-08", None),
        ("läuft", "02-01", "03-20"),
    ):
        propose(world, plan(title, target_on=d(target), end_on=None if end is None else d(end)))
    for day in ("02-07", "02-08"):  # on the Sunday, and caught up on Monday, when "morgen" is "läuft" as well
        found = weekly(world, M2, day)
        assert (sorted(texts(found, "new")), texts(found, "more")) == (
            ["in 7 Tagen", "läuft", "morgen"],
            ["Tonne", "in 8 Tagen"],
        )
    assert texts(weekly(world, M2, "02-07"), "new") == ["läuft", "morgen", "in 7 Tagen"]
