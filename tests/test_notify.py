"""Part V10, task 3: when moss speaks by itself, what it notes, and the limit of three. Rows D, G, T, E, U, W4 to W7,
P1, P4 and X6 of the plan. Looked at are the messages that went out and the store.

2027: 2 February is a Tuesday, 7, 14, 21 and 28 February, 28 March and 31 October are Sundays.
"""

import ast
import logging
import re
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from memory_world import person, plan, rhythm, step
from test_agenda import MINE, add, at, d, idea, propose, todo

from moss import (
    agenda,
    app,
    briefing,
    chat,
    chat_plans,
    checkups,
    confirm,
    keep,
    lookahead,
    memory,
    notify,
    scheduler,
    state,
    thinking,
)
from moss.auth import Member
from moss.channel import Inbound, Outbound, Sender
from moss.cli_text import NOT_OPEN_TEXT, USEFUL_THANKS_TEXT
from moss.lookahead import Thinking
from moss.memory import Plan, Step, Word
from moss.notify import Round
from moss.scheduler import briefing_due
from moss.store import open_store
from moss.thinking import Judged, Result

NAMES = {"local": M1, "other": M2}
# No access to Claude, as `thinking` answers without a door.
OFF = Thinking(
    outlook=thinking.outlook,
    judge=lambda conn, block, calendar, now: Judged("off", events=block.events),
    choose=thinking.choose,
    think_pick=lambda conn, pick, calendar, now: Result("off"),
)


class Crash(BaseException):
    """The process is gone: nothing in moss catches this."""


class Live:
    """moss with both parents. `go` lets it be that time for one round; `sent` has (parent, time, text)."""

    def __init__(self, w: World) -> None:
        self.w = w
        self.now = 0
        self.sent: list[tuple[int, str, str]] = []
        self.ended: list[int] = []
        self.thinking = OFF
        self.before: Callable[[int, str], None] = lambda member, text: None
        self.after: Callable[[int, str], None] = lambda member, text: None
        self.restart()

    def restart(self) -> None:
        """A new process: only the store stays."""
        self.w.conn.close()
        self.w.conn = open_store(self.w.path, create=False)
        self.round = Round(self.w.conn, "cli", None, self.send, self.ended.append, self.thinking)

    def send(self, msg: Outbound) -> None:
        member = NAMES[msg.recipient.id]
        self.before(member, msg.text)
        self.sent.append((member, f"{datetime.fromtimestamp(self.now, scheduler.TZ):%m-%d %H:%M}", msg.text))
        self.after(member, msg.text)

    def go(self, *times: str) -> None:
        for when in times:
            self.now = int(at(when).timestamp())
            self.round.run(self.now)

    def through(self, first: str, last: str) -> None:
        """Every quarter of an hour on the clock on the wall, the last one included."""
        when, end = at(first).replace(tzinfo=None), at(last).replace(tzinfo=None)
        while when <= end:
            self.now = int(when.replace(tzinfo=scheduler.TZ).timestamp())
            self.round.run(self.now)
            when += timedelta(minutes=15)

    def to(self, member: int, *starts: str) -> list[str]:
        """When something that begins like this came to this parent."""
        return [when for who, when, text in self.sent if who == member and (not starts or text.startswith(starts))]

    def mark(self, key: str) -> str | None:
        return memory.marker(self.w.conn, key)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


@pytest.fixture
def live(world: World) -> Live:
    return Live(world)


DAY, WEEK, MADE_UP = "Guten Morgen", ("Eure Woche", "Nachgeholt"), "Quastenflosser"
FOLLOWUP, PROPOSAL = "Heute noch offen", "Vorschlag "


# ---- when a briefing is due: the clock and the marker alone ------------------------------------------------------


@pytest.mark.parametrize(
    ("clock", "due"),
    [
        ("06:44", False),
        ("06:45", True),
        ("17:59", True),
        ("18:00", False),
    ],
)
def test_d1_the_time_of_the_daily_briefing(clock: str, due: bool) -> None:
    now = at(f"02-02 {clock}")
    assert briefing_due("daily", now, None) is due
    assert briefing_due("daily", now, d("02-01")) is due
    assert briefing_due("daily", now, d("02-02")) is False
    assert briefing_due("daily", now, d("02-10")) is due  # noted by a clock that ran ahead


@pytest.mark.parametrize(
    ("now", "last", "due"),
    [
        ("02-07 17:59", "01-31", False),
        ("02-07 18:00", "01-31", True),
        ("02-07 18:00", "02-07", False),
        ("02-07 18:00", "02-15", True),  # noted by a clock that ran ahead: only the Sunday counts
        ("02-08 18:00", "01-31", True),
        ("02-08 18:00", "02-07", False),
        ("02-08 18:00", None, False),  # a new member starts on a Sunday
        ("02-11 18:00", "01-31", False),
    ],
)
def test_d5_when_the_weekly_briefing_is_due(now: str, last: str | None, due: bool) -> None:
    assert briefing_due("weekly", at(now), None if last is None else d(last)) is due


# ---- rows D ------------------------------------------------------------------------------------------------------


def test_d2_an_empty_day_sends_nothing_and_is_noted(live: Live) -> None:
    live.go("02-02 06:45")
    assert live.sent == [] and live.mark(f"daily-{M1}") == "2027-02-02"
    assert live.w.conn.execute("SELECT count(*) FROM notice").fetchone() == (0,)


@pytest.mark.parametrize(
    "off",
    [
        5,
    ],
)
@pytest.mark.parametrize(
    ("start", "comes"),
    [
        ("07:00", "07:00"),
    ],
)
def test_d3_after_days_off_one_briefing_and_no_pile(live: Live, off: int, start: str, comes: str | None) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    add(live.w, rhythm("Tonne", first_on=d("02-02"), lead_days=0, at=time(9)))
    live.go("02-01 06:45")
    back = d("02-01") + timedelta(days=off + 1)
    live.restart()
    live.through(f"{back:%m-%d} {start}", f"{back:%m-%d} 22:45")
    on_the_day = live.to(M1, DAY)
    assert on_the_day == ([] if comes is None else [f"{back:%m-%d} {comes}"])
    assert len(live.to(M1)) <= 3
    after = back + timedelta(days=1)
    live.through(f"{after:%m-%d} 06:00", f"{after:%m-%d} 07:00")
    if comes is None:
        assert live.to(M1, DAY) == [f"{after:%m-%d} 06:45"]
        assert "Kerzen" in live.sent[-1][2] and "Verpasst: „Tonne“" in live.sent[-1][2]


def test_d4_the_bin(live: Live) -> None:
    add(live.w, rhythm("Papiertonne rausstellen", first_on=d("02-03")))
    live.through("02-02 06:00", "02-03 22:45")
    assert [(when, text) for who, when, text in live.sent if who == M1] == [
        ("02-02 06:45", "Guten Morgen. Heute ist Dienstag, 02.02.\n\nAußerdem\n• Heute Abend: Papiertonne rausstellen"),
        ("02-02 19:00", "Papiertonne rausstellen, morgen ist es so weit."),
    ]


@pytest.mark.parametrize(
    ("start", "comes"),
    [
        ("02-14 19:00", "02-14 19:00"),
        ("02-14 23:30", "02-15 18:00"),
        ("02-18 07:00", "02-21 18:00"),
    ],
)
def test_d5_a_week_that_was_missed(live: Live, start: str, comes: str) -> None:
    live.go("02-07 18:00")
    number = propose(live.w, idea("Zoo"), by=None, made=at("02-08 12:00"))
    live.restart()
    live.through(start, "02-21 19:00")
    weeks = live.to(M1, *WEEK)[1:]
    assert weeks == ([comes] if comes == "02-21 18:00" else [comes, "02-21 18:00"])
    named = [(when, text) for who, when, text in live.sent if who == M1 and ": Zoo," in text and f"({number})" in text]
    assert [when for when, _ in named] == weeks
    assert ["ich frage zum letzten Mal" in text for _, text in named] == [False, True][: len(named)]


# ---- rows T: the clock -------------------------------------------------------------------------------------------


def test_t1_a_clock_that_ran_ahead_costs_no_briefing(live: Live) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    todo(live.w, "Kuchen", "02-10", owner="both")
    live.go("02-10 06:45", "02-10 18:00", "02-14 18:00")
    live.sent.clear()
    live.through("02-02 07:00", "02-14 18:30")
    assert live.to(M1, DAY)[0] == "02-02 07:00" and "02-10 06:45" in live.to(M1, DAY)
    assert live.to(M1, *WEEK) == ["02-07 18:00", "02-14 18:00"]


def test_t2_a_clock_set_back_sends_nothing_twice_but_the_day(live: Live) -> None:
    todo(live.w, "Kerzen", "02-03", owner="both")
    todo(live.w, "Kuchen", "02-02", owner="both")
    add(live.w, rhythm("Tonne", first_on=d("02-03"), lead_days=0, at=time(9)))
    live.through("02-02 06:45", "02-03 19:00")
    before = list(live.sent)
    live.through("02-03 18:00", "02-03 20:00")
    assert live.sent == before
    live.through("02-02 06:45", "02-03 20:00")
    assert {text[:10] for _, _, text in live.sent[len(before) :]} == {DAY[:10]}


@pytest.mark.parametrize("sunday", ["03-28", "10-31"])
def test_t3_when_the_clocks_change(live: Live, sunday: str) -> None:
    before = d(sunday) - timedelta(days=1)
    todo(live.w, "Kerzen", sunday, owner="both")
    live.through(f"{before:%m-%d} 22:00", f"{sunday} 22:45")
    assert live.to(M1) == [f"{sunday} 06:45", f"{sunday} 18:00"]


def test_t4_the_quiet_hours(live: Live) -> None:
    add(live.w, rhythm("früh", first_on=d("02-02"), lead_days=0, at=time(5)))
    add(live.w, rhythm("spät", first_on=d("02-02"), lead_days=0, at=time(23, 30)))
    live.go("02-02 05:00", "02-02 05:59")
    assert live.sent == []
    live.go("02-02 06:00")
    assert live.to(M1) == ["02-02 06:00"] and live.sent[0][2] == "früh, heute (verspätet, geplant 05:00)."
    live.go("02-02 06:45", "02-02 22:59", "02-02 23:00", "02-02 23:30", "02-03 00:30", "02-03 06:00")
    assert live.to(M1) == ["02-02 06:00", "02-02 06:45"]
    assert "Heute Abend: spät" in live.sent[-1][2]


def test_t5_a_pause_holds_only_the_one_who_asked_for_it(live: Live) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    state.pause(live.w.conn, M1, int(at("02-02 06:30").timestamp()))
    live.through("02-02 06:30", "02-02 09:00")
    assert (live.to(M1, DAY), live.to(M2, DAY)) == (["02-02 08:30"], ["02-02 06:45"])
    state.pause(live.w.conn, M1, int(at("02-07 17:30").timestamp()))
    live.through("02-07 17:30", "02-07 20:00")
    assert (live.to(M1, *WEEK), live.to(M2, *WEEK)) == (["02-07 19:30"], ["02-07 18:00"])


def test_t6_somebody_who_is_switched_off_gets_nothing(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    real = briefing.daily_text

    def and_off(*args: Any, **more: Any) -> str:
        if args[1] == M2:  # between the calculation and the sending
            live.w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
        return real(*args, **more)

    monkeypatch.setattr(briefing, "daily_text", and_off)
    live.through("02-02 06:45", "02-08 19:00")
    assert live.to(M2) == [] and live.to(M1) != []


# ---- rows G: the messages of their own and the limit -------------------------------------------------------------


def done(live: Live, step_id: int, when: str) -> None:
    result = memory.change_step(live.w.conn, M1, step_id, "done", int(at(when).timestamp()))
    assert result.outcome in ("changed", "finished")


def test_g1_what_was_done_at_noon_is_not_asked_for(live: Live) -> None:
    number = todo(live.w, "Kerzen", "02-02", owner="both")
    live.go("02-02 06:45", "02-02 17:59")
    done(live, number, "02-02 12:00")
    live.go("02-02 18:00")
    assert live.to(M1, FOLLOWUP) == []


def test_g2_four_steps_are_one_followup(live: Live) -> None:
    numbers = [todo(live.w, f"Schritt {n}", "02-02", owner="both") for n in range(4)]
    live.through("02-02 18:00", "02-02 19:00")
    live.restart()
    live.through("02-02 19:00", "02-02 22:45")
    assert live.to(M1, FOLLOWUP) == ["02-02 18:00"]
    text = next(text for who, _, text in live.sent if who == M1)
    assert all(f"({n})" in text for n in numbers)
    assert memory.counted(live.w.conn, M1, d("02-02")) == 1


def test_g3_the_limit_keeps_a_place_for_the_followup(live: Live) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    for hour in (8, 10, 12, 19):
        add(live.w, rhythm(f"um {hour}", first_on=d("02-02"), lead_days=0, at=time(hour)))
    live.through("02-02 07:00", "02-02 22:45")
    assert live.to(M1)[1:] == ["02-02 08:00", "02-02 10:00", "02-02 18:00"]
    assert memory.counted(live.w.conn, M1, d("02-02")) == 3
    rows = live.w.conn.execute("SELECT count(*) FROM notice WHERE member_id = ? AND kind = 'rhythm'", (M1,)).fetchone()
    assert rows == (4,)  # what did not fit is noted, so it does not come late


@pytest.mark.parametrize("day", ["02-07"])
def test_g4_a_late_yes_of_the_other_goes_out_at_once(live: Live, day: str) -> None:
    for hour in (8, 10, 19):
        add(live.w, rhythm(f"um {hour}", first_on=d(day), lead_days=0, at=time(hour)))
    live.through(f"{day} 07:00", f"{day} 19:45")
    before = len(live.to(M1))
    todo(live.w, "Kerzen", day, yes=at(f"{day} 20:00"), yes_by=M2, owner="both", due_fixed=True)
    live.go(f"{day} 20:01")
    assert live.to(M1, FOLLOWUP) == [f"{day} 20:01"] and len(live.to(M1)) == before + 1
    assert live.to(M2, FOLLOWUP) == []  # who said yes knows it
    todo(live.w, "Kuchen", day, yes=at(f"{day} 22:59"), yes_by=M2, owner="both")
    live.go(f"{day} 23:00", f"{day} 23:30")
    assert len(live.to(M1)) == before + 1


def test_g5_reminders_of_their_own_do_not_count(live: Live) -> None:
    for n in range(10):
        put_row(live.w.conn, n + 1, None, text=f"Termin {n}")
    live.go("02-02 08:00")
    assert len(live.to(M1, "Erinnerung")) == 10
    assert memory.counted(live.w.conn, M1, d("02-02")) == 0


def test_g9_a_rhythm_with_a_lead_that_found_no_place_is_in_the_next_morning(live: Live) -> None:
    for hour in (8, 9):
        add(live.w, rhythm(f"um {hour}", first_on=d("02-02"), lead_days=0, at=time(hour)))
    live.go("02-02 06:45", "02-02 08:00", "02-02 09:00")
    add(live.w, rhythm("Tonne", first_on=d("02-03"), lead_days=1, at=time(11)), yes=at("02-02 10:00"))
    live.go("02-02 11:00")
    assert not any("Tonne" in text for _, _, text in live.sent)
    live.go("02-03 06:45")
    assert "Heute: Tonne" in live.sent[-1][2]


# ---- one row of numbers for steps and entries --------------------------------------------------------------------


def test_n1_no_number_is_both_a_step_and_an_entry(live: Live) -> None:
    conn = live.w.conn
    for n in range(4):
        propose(live.w, Word(f"Wort{n}"), by=None)
        todo(live.w, f"Schritt {n}", "02-02", owner="both")
        add(live.w, rhythm(f"Rhythmus {n}"))
        last = propose(live.w, idea(f"Idee {n}", steps=tuple(step(f"S{k}", due_on=d("05-01")) for k in range(3))))
        if n % 2:  # what was forgotten never gives its numbers away again
            assert memory.forget(conn, M1, entry_id=last)
    found = [row[0] for row in conn.execute("SELECT id FROM entry UNION ALL SELECT id FROM step")]
    assert len(found) == len(set(found))
    high = max(found)
    new = todo(live.w, "Danach", "02-02")
    assert new > high + 3  # after the highest that was ever given, not the highest that is still there


@pytest.mark.parametrize(("word", "when"), [("ja", "02-02 06:45"), ("nein", "02-07 18:00")])
def test_n1_a_yes_or_no_to_a_step_decides_nothing_else(live: Live, word: str, when: str) -> None:
    for name in ("Struppi", "Minka"):
        propose(live.w, Word(name), by=None)
    propose(live.w, rhythm("Papiertonne", first_on=d("03-03")), by=M2)
    steps = [todo(live.w, f"Schritt {n}", "02-02", owner="both") for n in range(5)]
    propose(live.w, idea("Zeltlager"), by=None)
    live.go(when)
    before = live.w.conn.execute("SELECT id, status FROM entry ORDER BY id").fetchall()
    printed = next(text for who, _, text in live.sent if who == M1)
    for number in steps:
        assert f"({number})" in printed
        [reply] = chat.respond(live.w.conn, M1, Inbound(Sender("cli", "local"), f"{word} {number}"), at(when))
        assert reply.text == (
            f"{number} ist ein Schritt, kein Vorschlag. Wenn er gemacht ist, schreib: erledigt {number}."
        )
    assert live.w.conn.execute("SELECT id, status FROM entry ORDER BY id").fetchall() == before


def test_n1_a_step_that_is_done_offers_no_command_that_would_fail(live: Live) -> None:
    number = add(live.w, plan("Laternenfest", steps=(step("Kerzen"), step("Saft")))) + 1  # the plan still runs
    memory.change_step(live.w.conn, M1, number, "done", int(at("02-02 08:00").timestamp()))
    [reply] = chat.respond(live.w.conn, M1, Inbound(Sender("cli", "local"), f"ja {number}"), at("02-02 12:00"))
    assert reply.text == NOT_OPEN_TEXT


def test_n1_a_private_step_of_the_other_looks_like_no_number_at_all(live: Live) -> None:
    number = todo(live.w, "Kette abholen", "02-02", private=True, **MINE)
    replies = [
        chat.respond(live.w.conn, M2, Inbound(Sender("cli", "other"), f"ja {n}"), at("02-02 12:00"))[0].text
        for n in (number, 99)
    ]
    assert replies[0] == replies[1] == NOT_OPEN_TEXT


# ---- row G6: a crash or an error of the channel, at every message ------------------------------------------------


def busy(live: Live) -> None:
    """Something for every kind of message: Tuesday 9 and Sunday 14 February."""
    todo(live.w, "Kerzen", "02-09", owner="both")
    add(live.w, rhythm("Tonne", first_on=d("02-09"), lead_days=0, at=time(9)))
    for n in range(3):
        propose(live.w, idea(f"Idee {n}"), by=None)
        propose(live.w, plan(f"Chat {n}", target_on=d("05-01")), by=M2)
    memory.set_marker(live.w.conn, f"weekly-{M1}", "2027-02-07")
    memory.set_marker(live.w.conn, f"weekly-{M2}", "2027-02-07")


SPAN = {DAY: ("02-09", "06:45"), "„Tonne“": ("02-09", "09:00"), FOLLOWUP: ("02-09", "18:00")}
SPAN |= {key: ("02-14", "18:00") for key in ("Eure Woche",)}


def is_it(kind: str, member: int, text: str) -> bool:
    """Is this the message to Anna that is about to break?"""
    return member == M1 and text.startswith(kind)


def run_day(live: Live, on: str) -> None:
    live.through(f"{on} 06:45", f"{on} 21:00")


def quiet_run(tmp_path: Path, on: str) -> list[str]:
    """Every text to Anna on this day if nothing breaks."""
    tmp_path.mkdir()
    w = World(tmp_path)
    live = Live(w)
    busy(live)
    run_day(live, on)
    w.close()
    return [text for who, _, text in live.sent if who == M1]


@pytest.mark.parametrize(
    ("kind", "point", "times"),
    [
        (DAY, "before", 1),
        (DAY, "before", 2),
        (DAY, "after", 1),
        (DAY, "after", 2),
        ("Eure Woche", "before", 1),
        ("Eure Woche", "after", 1),
    ],
)
def test_g6_a_crash_costs_one_message_at_most(
    live: Live, tmp_path: Path, kind: str, point: str, times: int, caplog: pytest.LogCaptureFixture
) -> None:
    on, clock = SPAN[kind]
    normal = quiet_run(tmp_path / "quiet", on)
    busy(live)
    left = [times]

    def crash(member: int, text: str) -> None:
        if is_it(kind, member, text) and left[0]:
            left[0] -= 1
            raise Crash

    setattr(live, point, crash)
    if clock != "06:45":
        hour = at(f"{on} {clock}") - timedelta(minutes=15)
        live.through(f"{on} 06:45", f"{hour:%m-%d %H:%M}")
    for _ in range(times):
        with pytest.raises(Crash):
            live.go(f"{on} {clock}")
        live.restart()
    live.through(f"{on} {clock}", f"{on} 21:00")
    got = [text for who, _, text in live.sent if who == M1]
    after_restart, normal_gap = briefing.GAP_TEXTS["incomplete"], briefing.GAP_TEXTS["off"]
    got = [text.replace(after_restart, normal_gap) for text in got]  # the outlook does not outlive the process
    broken = next(text for text in normal if is_it(kind, M1, text))
    want = {("before", 1): 1, ("before", 2): 0, ("after", 1): 2, ("after", 2): 2}[point, times]
    assert got.count(broken) == want
    assert [text for text in got if text != broken] == [text for text in normal if text != broken]
    assert live.mark("sending") == "-"
    assert ("given up" in caplog.text) is (times == 2)


@pytest.mark.parametrize(
    "kind",
    [
        DAY,
        "Eure Woche",
    ],
)
def test_g6_an_error_of_the_channel_is_tried_again_after_two_minutes(live: Live, tmp_path: Path, kind: str) -> None:
    on, clock = SPAN[kind]
    normal = quiet_run(tmp_path / "quiet", on)
    busy(live)
    broken: list[str] = []

    def fail(member: int, text: str) -> None:
        if is_it(kind, member, text) and not broken:
            broken.append(text)
            raise OSError(MADE_UP)

    live.before = fail
    if clock != "06:45":
        live.through(f"{on} 06:45", f"{at(f'{on} {clock}') - timedelta(minutes=15):%m-%d %H:%M}")
    live.go(f"{on} {clock}")
    minute = at(f"{on} {clock}")
    before = len(live.to(M1))
    live.go(f"{minute + timedelta(minutes=1):%m-%d %H:%M}")
    assert broken and len(live.to(M1)) == before
    live.go(f"{minute + timedelta(minutes=2):%m-%d %H:%M}")
    assert len(live.to(M1)) > before
    live.through(f"{minute + timedelta(minutes=15):%m-%d %H:%M}", f"{on} 21:00")
    assert [text for who, _, text in live.sent if who == M1] == normal
    assert len([1 for who, _, _ in live.sent if who == M2]) > 0  # the other parent waits for nothing


def test_g6_a_week_that_was_given_up_has_asked_nothing(live: Live) -> None:
    number = propose(live.w, idea("Zoo"), by=None)

    def crash(member: int, text: str) -> None:
        if member == M1:
            raise Crash

    live.before = crash
    for _ in range(2):
        with pytest.raises(Crash):
            live.go("02-07 18:00")
        live.restart()
    live.before = lambda member, text: None
    live.go("02-07 18:00")
    assert memory.marks(live.w.conn, M1, "announced") == {} != memory.marks(live.w.conn, M2, "announced")
    live.go("02-14 18:00")
    [text] = [text for who, _, text in live.sent if who == M1 and text.startswith(WEEK)]
    assert ": Zoo," in text and f"({number})" in text and "zum letzten Mal" not in text


@pytest.mark.parametrize("arrives", [True, False])
def test_g6_five_tries_are_enough_if_the_channel_keeps_failing(live: Live, arrives: bool) -> None:
    """With Signal an error may come although the message has arrived. Then moss waits for a sign of this parent."""
    todo(live.w, "Kerzen", "02-09", owner="both")
    tries: list[str] = []

    def fail(member: int, text: str) -> None:
        if member == M1:
            tries.append(f"{datetime.fromtimestamp(live.now, scheduler.TZ):%H:%M} {text[:12]}")
            raise OSError

    setattr(live, "after" if arrives else "before", fail)
    start = int(at("02-09 06:45").timestamp())
    for minute in range(16 * 60):
        live.now = start + 60 * minute
        live.round.run(live.now)
    assert tries == [f"{clock} Guten Morgen" for clock in ("06:45", "06:47", "06:57", "07:57", "08:57")] + [
        f"{clock} Heute noch o" for clock in ("18:00", "18:02", "18:12", "19:12", "20:12")
    ]
    assert live.mark(f"daily-{M1}") is None  # nobody has told what takes several days: the next morning does
    assert len(live.to(M2)) == 2
    for _ in range(3):  # one last try, however often this parent writes from now on
        live.now += 180
        live.round.heard(M1)
        live.round.run(live.now)
    assert tries[10:] == ["22:47 Heute noch o"]


@pytest.mark.parametrize(("place", "stored", "when"), [(1, "1", "02-08 07:00"), (2, "0", "02-10 07:00")])
def test_w8_the_answers_that_monday_asks_for_count(live: Live, when: str, place: int, stored: str) -> None:
    live.go("02-07 18:00", "02-08 06:45")
    text = [text for who, _, text in live.sent if who == M1][-1]
    said = re.search(r"Sag: (.+) oder (.+)\.$", text)
    assert said is not None
    [reply] = chat.respond(live.w.conn, M1, Inbound(Sender("cli", "local"), said[place]), at(when))
    assert (reply.text, live.mark("success-2027-05")) == (USEFUL_THANKS_TEXT, stored)


@pytest.mark.parametrize("last", ["2027-01-31"])
def test_g6_a_week_the_channel_refused_is_caught_up_on_monday(live: Live, last: str | None) -> None:
    propose(live.w, idea("Zeltlager"), by=None)
    if last is not None:
        memory.set_marker(live.w.conn, f"weekly-{M1}", last)
    tries: list[str] = []

    def fail(member: int, text: str) -> None:
        if member == M1 and text.startswith(WEEK):
            tries.append(f"{datetime.fromtimestamp(live.now, scheduler.TZ):%a %H:%M}")
            if tries[-1].startswith("Sun"):
                raise OSError

    live.before = fail
    start = int(at("02-07 18:00").timestamp())
    for minute in range(29 * 60):
        live.now = start + 60 * minute
        live.round.run(live.now)
    assert tries == ["Sun 18:00", "Sun 18:02", "Sun 18:12", "Sun 19:12", "Sun 20:12", "Mon 18:00"]
    assert live.mark(f"weekly-{M1}") == "2027-02-08"
    assert [who for who, _, text in live.sent if ": Zeltlager," in text] == [M2, M1]


def test_g6_nothing_goes_out_if_it_cannot_be_noted(live: Live, caplog: pytest.LogCaptureFixture) -> None:
    busy(live)
    live.w.conn.execute("CREATE TRIGGER t BEFORE INSERT ON app_meta BEGIN SELECT RAISE(ABORT, 'Quastenflosser'); END")
    live.go("02-09 06:45", "02-09 09:00", "02-09 18:00")
    assert live.sent == [] and MADE_UP not in caplog.text


def test_g6_a_message_that_is_sent_but_never_noted_comes_twice_and_no_more(live: Live) -> None:
    todo(live.w, "Kerzen", "02-09", owner="both")
    live.w.conn.execute(
        "CREATE TRIGGER t BEFORE INSERT ON app_meta WHEN NEW.key GLOB 'daily-*' BEGIN SELECT RAISE(ABORT, 'full'); END"
    )
    live.through("02-09 06:45", "02-09 17:45")
    assert live.to(M1, DAY) == ["02-09 06:45", "02-09 07:00"]


# ---- rows G7, G8: what a parent says after a message -------------------------------------------------------------


def test_g7_a_message_takes_the_short_question_with_it(live: Live) -> None:
    number = add(live.w, person("Hilde"))
    now = int(at("02-02 06:44").timestamp())
    assert confirm.ask(live.w.conn, M1, "forget", now, entry_id=number)
    live.go("02-02 06:44")
    assert confirm.waiting(live.w.conn, M1)  # a round that sends nothing leaves the question
    todo(live.w, "Kerzen", "02-02", owner="both")
    live.go("02-02 06:45")
    assert confirm.answer(live.w.conn, M1, "ja", now + 90).outcome == "none"
    assert memory.entry(live.w.conn, M1, number) is not None


@pytest.mark.parametrize(
    "word",
    [
        "ja",
    ],
)
def test_g7_a_bare_word_after_the_week_decides_nothing(live: Live, word: str) -> None:
    number = propose(live.w, idea("Zoo"), by=None)
    live.go("02-07 18:00")
    assert confirm.answer(live.w.conn, M1, word, live.now + 60).outcome == "none"
    entry = memory.entry(live.w.conn, M1, number)
    assert entry is not None and entry.status == "proposed" and not confirm.waiting(live.w.conn, M1)


def test_g8_every_message_ends_the_talk_of_the_one_who_gets_it(live: Live) -> None:
    todo(live.w, "Kerzen", "02-02", **MINE)
    live.go("02-02 06:44")
    assert live.ended == []
    live.w.conn.execute("DELETE FROM app_meta WHERE key = ?", (f"daily-{M2}",))
    memory.set_marker(live.w.conn, f"daily-{M2}", "2027-02-02")
    live.go("02-02 06:45")
    assert live.ended == [M1]
    live.go("02-02 18:00")
    assert live.ended == [M1, M1]
    put_row(live.w.conn, 1, None, member=M2, text="Paket")
    live.go("02-02 18:01")
    assert live.ended == [M1, M1, M2]
    live.go("02-02 18:32")
    assert live.sent[-1][2].startswith("Noch offen: Paket") and live.ended == [M1, M1, M2, M2]
    assert live.sent[-1][0] == M2


def test_g8_a_talk_that_cannot_be_ended_never_holds_a_reminder_back(live: Live) -> None:
    def broken(member: int) -> None:
        raise OSError(MADE_UP)

    live.round = Round(live.w.conn, "cli", None, live.send, broken, OFF)
    put_row(live.w.conn, 1, None, text="Paket")
    todo(live.w, "Kerzen", "02-02", owner="both")
    live.go("02-02 07:00")
    assert [text[:10] for _, _, text in live.sent] == ["Erinnerung"]  # the briefing would leave the talk open


def test_x8_a_reply_at_once_counts_nothing_and_ends_nothing(live: Live) -> None:
    say = notify.reply_now(live.send, Sender("cli", "local"))
    say("Moment, ich denke kurz nach.")
    assert [text for _, _, text in live.sent] == ["Moment, ich denke kurz nach."] and live.ended == []
    assert live.w.conn.execute("SELECT count(*) FROM notice").fetchone() == (0,)


# ---- rows W4 to W7: the week -------------------------------------------------------------------------------------


def test_a_title_on_sunday_is_nothing_that_was_read(live: Live) -> None:
    """So the first yes shows the whole proposal, and only what was named gets its second and last question."""
    numbers = [propose(live.w, idea(f"Idee {n}"), by=None) for n in range(4)]
    live.go("02-07 18:00")
    [text] = [text for who, _, text in live.sent if who == M1]
    assert [f"({n})" in text for n in numbers] == [True, True, True, False]
    assert "\n• 1 weiterer Vorschlag, zu sehen mit: zeig\n" in text
    assert memory.marks(live.w.conn, M1, "shown") == {}
    assert memory.marks(live.w.conn, M1, "announced") == dict.fromkeys(numbers[:3], "2027-02-07")
    say = Inbound(Sender("cli", "local"), f"ja {numbers[0]}")
    for part in (
        "Den kennst du noch nicht ganz.",
        "Gut, „Idee 0“ ist eingeplant.",
    ):  # null control: the second yes counts
        live.now += 60
        [reply] = chat.respond(live.w.conn, M1, say, datetime.fromtimestamp(live.now, scheduler.TZ))
        assert reply.text.startswith(part), reply.text
    live.go("02-14 18:00")
    text = [text for who, _, text in live.sent if who == M1][-1]
    said = ["zum letzten Mal" in line for n in numbers[1:] for line in text.splitlines() if f"({n})" in line]
    assert said == [True, True, False]


def test_a_proposal_read_in_the_chat_today_is_not_asked_for_the_last_time(live: Live) -> None:
    number = propose(live.w, idea("Zoo"), by=None)
    memory.set_marker(live.w.conn, f"shown-{M1}-{number}", "2027-02-07")
    live.go("02-07 18:00")
    live.go("02-14 18:00")
    weeks = [text for who, _, text in live.sent if who == M1]
    assert [(": Zoo," in text, "zum letzten Mal" in text) for text in weeks] == [(True, False), (True, True)]


def asked_again(live: Live, number: int) -> int | None:
    entry = memory.entry(live.w.conn, M1, number)
    assert entry is not None
    return entry.asked_again_at


def test_w5_the_seven_days_begin_when_both_were_asked(live: Live) -> None:
    number = propose(live.w, idea("Zoo"), by=None)
    secret = propose(live.w, idea("Kette"), private=True)
    live.go("02-07 18:00")
    state.pause(live.w.conn, M2, int(at("02-14 17:30").timestamp()))
    live.go("02-14 18:00", "02-14 18:30")
    assert asked_again(live, number) is None and asked_again(live, secret) == int(at("02-14 18:00").timestamp())
    live.go("02-14 19:30")
    assert asked_again(live, number) == int(at("02-14 19:30").timestamp())


def test_w5_a_version_nobody_has_seen_does_not_begin_to_close(live: Live) -> None:
    """The second question of the old version goes along to the new one, its first reading does not."""
    number = propose(live.w, idea("Zoo"), by=None)
    live.go("02-07 18:00")
    state.pause(live.w.conn, M2, int(at("02-14 17:30").timestamp()))
    live.go("02-14 18:00")
    new = memory.propose_change(
        live.w.conn, M2, number, idea("Zoo teuer", "04-20"), health=False, now=int(at("02-14 18:10").timestamp())
    )
    memory.set_marker(live.w.conn, f"asked-{M2}-{new}", "2027-02-14")
    live.restart()
    live.go("02-14 18:20")
    assert asked_again(live, new) is None
    live.go("02-21 18:00")
    [line] = [line for line in live.sent[-1][2].splitlines() if ": Zoo teuer," in line and f"({new})" in line]
    assert "zum letzten Mal" not in line


@pytest.mark.parametrize("how", ["nothing in the list", "failed", "start"])
def test_w6_the_pass_comes_also_for_what_is_in_no_list(live: Live, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    number = propose(live.w, idea("Zoo"), by=None)
    live.go("02-07 18:00", "02-08 06:45", "02-13 11:00")
    for member in (M1, M2):
        memory.set_marker(live.w.conn, f"asked-{member}-{number}", "2027-02-13")
        memory.set_marker(live.w.conn, f"asked-{member}-99", "2027-02-13")  # a number without an entry
    if how == "start":
        live.restart()
        live.go("02-13 05:00")
    else:
        if how == "failed":
            monkeypatch.setattr(agenda, "weekly", lambda *_, **__: 1 / 0)
        live.go("02-13 12:00")
        assert asked_again(live, number) is None
        live.go("02-14 18:00")
    assert asked_again(live, number) is not None


def test_w7_five_words_and_then_the_rest(live: Live) -> None:
    words = ("Halskette", "Filou", "Herbstbasteln", "Tragt", "Kneller", "Dattelpalme")
    numbers = [propose(live.w, Word(word), by=None) for word in words]
    secret = propose(live.w, Word("Ohrring"), private=True)
    old = propose(live.w, Word("Kerze"), by=None)
    memory.mark_asked_again(live.w.conn, M1, old, int(at("02-06 12:00").timestamp()))  # the chat has asked
    for sunday in (7, 14, 21):  # on Monday another question has its turn
        live.go(f"02-{sunday:02} 18:00", f"02-{sunday + 1:02} 06:45", f"02-{sunday + 6} 06:45")
    said = [[text for who, _, text in live.sent if who == m and "kenne ich noch nicht" in text] for m in (M1, M2)]
    assert [[w for w in (*words, "Ohrring", "Kerze") if f"„{w}“" in text] for text in said[0]] == [
        list(words[:5]),
        [words[5], "Ohrring"],
    ]
    assert [[w for w in (*words, "Ohrring", "Kerze") if f"„{w}“" in text] for text in said[1]] == [
        list(words[:5]),
        [words[5]],
    ]
    assert asked_again(live, numbers[0]) == int(at("02-13 06:45").timestamp())
    assert asked_again(live, secret) == int(at("02-20 06:45").timestamp())


# ---- rows P: nothing private reaches the other parent ------------------------------------------------------------


def a_week(base: Path, *, secret: bool) -> list[tuple[int, str, str]]:
    """Every message to Jonas in two weeks. Without `secret` what Anna keeps to herself is forgotten at once."""
    base.mkdir()
    w = World(base)
    live = Live(w)

    def hide(number: int) -> None:
        if not secret:
            assert memory.forget(w.conn, M1, entry_id=number)

    for n in range(4):
        hide(propose(w, idea(f"{MADE_UP} {n}"), private=True))
        propose(w, idea(f"Idee {n}"), by=None)
    for n in range(6):
        hide(propose(w, Word(f"{MADE_UP}{n}"), private=True))
        propose(w, Word(f"Wort{n}"), by=None)
    for day in ("01-30", "02-02", "02-07", "02-09"):
        hide(add(w, plan(MADE_UP, steps=(step(MADE_UP, due_on=d(day), **MINE),)), private=True))
        todo(w, f"Schritt {day}", day, owner="both")
    for hour in (11, 12):
        add(w, rhythm(f"um {hour}", first_on=d("02-02"), lead_days=0, at=time(hour)))
    live.through("02-01 06:00", "02-14 22:45")
    w.close()
    assert any(MADE_UP in text for who, _, text in live.sent if who == M1) is secret
    return [message for message in live.sent if message[0] == M2]


def test_p1_p4_what_anna_hides_changes_no_letter_of_what_jonas_gets(tmp_path: Path) -> None:
    without = a_week(tmp_path / "without", secret=False)
    assert a_week(tmp_path / "with", secret=True) == without
    assert not any(MADE_UP in text for _, _, text in without)
    assert {"02-02 11:00", "02-02 12:00", "02-02 18:00", "02-07 18:00"} <= {when for _, when, _ in without}


# ---- rows E: errors ----------------------------------------------------------------------------------------------


def damage(live: Live, number: int, day: str) -> None:
    """A day no program can read, as a broken disk would leave it."""
    live.w.conn.execute("PRAGMA ignore_check_constraints = ON")
    live.w.conn.execute("UPDATE plan SET target_on = ? WHERE entry_id = ?", (day, number))


@pytest.mark.parametrize("private", [True, False])
def test_e1_a_broken_entry_is_told_once_a_day(live: Live, private: bool, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    number = add(live.w, plan(MADE_UP), private=private)
    todo(live.w, "Kerzen", "02-02", owner="both")
    damage(live, number, MADE_UP)
    live.through("02-02 06:45", "02-02 09:45")
    put_row(live.w.conn, 1, None, text="Paket")
    live.go("02-02 09:50")
    for member in (M1, M2):
        assert live.to(member, briefing.FAILED_TEXT) == ["02-02 06:45"]
    assert live.to(M1, "Erinnerung") == ["02-02 09:50"]
    assert "ValueError" in caplog.text and MADE_UP not in caplog.text
    damage(live, number, "2027-05-01")
    live.go("02-02 10:00")
    assert live.to(M1, DAY) == live.to(M2, DAY) == ["02-02 10:00"]


def test_e2_an_error_of_one_parent_leaves_the_other_alone(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    todo(live.w, "Kerzen", "02-02", owner="both")
    real = agenda.daily

    def broken(conn: Any, member: int, *args: Any, **more: Any) -> Any:
        return 1 / 0 if member == M1 else real(conn, member, *args, **more)

    monkeypatch.setattr(agenda, "daily", broken)
    live.go("02-02 06:45")
    assert [(who, text[:12]) for who, _, text in live.sent] == [(M1, briefing.FAILED_TEXT[:12]), (M2, DAY)]


class Silent:
    """A channel without a message, until as many rounds as wanted have gone by."""

    def __init__(self, live: Live, rounds: int) -> None:
        self.live, self.rounds, self.seen = live, rounds, 0
        self.over = threading.Event()

    def receive(self) -> Iterator[Inbound]:
        self.over.wait(20)
        return iter(())

    def send(self, msg: Outbound) -> None:
        self.live.send(msg)


STEPS = {
    "checkups": (checkups, "propose_due"),
    "briefings": (agenda, "daily"),
    "singles": (agenda, "singles"),
    "pass": (memory, "mark_asked_again"),
}


def real_run(live: Live, times: list[str]) -> int:
    """The real loop of moss, one round for each of these times."""
    channel = Silent(live, len(times))

    def tick() -> None:
        if channel.seen >= len(times):
            return
        live.now = int(at(times[channel.seen]).timestamp())
        try:
            live.round.run(live.now)
        finally:
            channel.seen += 1
            if channel.seen == channel.rounds:
                channel.over.set()

    result = app.run(
        channel,
        member_for=lambda sender: Member(M1, "parent"),
        audit=lambda event, member: None,
        tick=tick,
        interval=0.001,
        respond=lambda member, msg: [],
    )
    channel.over.set()
    return result


@pytest.mark.parametrize("name", STEPS)
def test_e3_an_error_in_one_step_stops_nothing_else(live: Live, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    todo(live.w, "Kerzen", "02-07", yes=at("02-07 20:00"), yes_by=M2, owner="both", due_fixed=True)
    number = propose(live.w, idea("Zoo"), by=None)
    for member in (M1, M2):
        memory.set_marker(live.w.conn, f"asked-{member}-{number}", "2027-02-01")
        memory.set_marker(live.w.conn, f"shown-{member}-{number}", "2027-01-31")
    add(live.w, person("Lena", born_on=d("2025-06-01")))
    calls: list[int] = []

    def broken(*_: object, **__: object) -> None:
        calls.append(1)
        raise OSError(MADE_UP)

    monkeypatch.setattr(*STEPS[name], broken)
    put_row(live.w.conn, 1, None, text="Paket")
    day = "02-08" if name == "briefings" else "02-07"
    clocks = ("07:00", "07:01", "07:02", "07:03") if name == "briefings" else ("20:01", "20:02", "20:03", "20:04")
    assert real_run(live, [f"{day} {clock}" for clock in clocks]) == 0
    assert len(calls) >= 4
    assert live.to(M1, "Erinnerung") == [f"{day} {clocks[0]}"]
    if name != "briefings":
        assert (live.to(M1, FOLLOWUP) == []) is (name == "singles")
        assert live.to(M1, *WEEK) == ["02-07 20:01"]
    assert (asked_again(live, number) is None) is (name == "pass")


def test_e3_before_a_message_an_error_is_caught_too(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checkups, "propose_due", lambda *_, **__: 1 / 0)
    live.round.before_message(int(at("02-02 12:00").timestamp()))


def test_e3_a_database_that_stays_locked_ends_moss_as_before(live: Live) -> None:
    put_row(live.w.conn, 1, None, text="Paket")
    live.w.conn.execute("PRAGMA busy_timeout = 0")
    live.w.reader.execute("BEGIN IMMEDIATE")
    assert real_run(live, [f"02-02 07:0{n}" for n in range(9)]) == 6
    live.w.reader.execute("ROLLBACK")


@pytest.mark.parametrize(
    "start",
    [
        "Erinnerung",
        DAY,
    ],
)
def test_e3_a_closed_output_ends_moss_at_once(live: Live, start: str) -> None:
    put_row(live.w.conn, 1, None, text="Paket")
    busy(live)

    def closed(member: int, text: str) -> None:
        if text.startswith(start):
            raise BrokenPipeError

    live.before = closed
    times = ["02-09 06:45", "02-09 09:00", "02-09 18:00", "02-14 18:00", "02-14 18:15"]
    assert real_run(live, times) == 1


# ---- rows U: the check-ups ---------------------------------------------------------------------------------------


def open_exams(live: Live) -> dict[str, date | None]:
    now = live.now
    return {
        e.content.occasion: e.content.end_on
        for e in memory.entries(live.w.conn, M1, "plan", "proposed")
        if isinstance(e.content, memory.Plan) and e.content.kind == "checkup" and memory.is_open(e, now)
    }


def test_u1_after_a_new_birthday_the_old_checkup_cannot_be_confirmed(live: Live) -> None:
    child = add(live.w, person("Lena", born_on=d("2025-06-01")))
    live.go("02-02 12:00")
    [old] = [e.id for e in memory.entries(live.w.conn, M1, "plan", "proposed")]
    days = open_exams(live)
    new = person("Lena", born_on=d("2025-05-20"))
    change = memory.propose_change(live.w.conn, M1, child, new, health=False, now=live.now)
    assert confirm.answer(live.w.conn, M1, f"ja {change}", live.now).outcome == "activated"
    live.round.before_message(live.now)
    assert confirm.answer(live.w.conn, M1, f"ja {old}", live.now).outcome == "not_open"
    assert open_exams(live).keys() == days.keys() and open_exams(live) != days


def test_u2_the_run_is_one_transaction_and_knows_what_was_forgotten(
    live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(live.w, person("Lena", born_on=d("2025-06-01")))
    inside: list[object] = []
    real = checkups.propose_due

    def look(conn: Any, *, forgotten: Any, now: int) -> Any:
        inside.append((conn.in_transaction, type(forgotten)))
        return real(conn, forgotten=forgotten, now=now)

    monkeypatch.setattr(checkups, "propose_due", look)
    live.go("02-02 12:00")
    second = Live(live.w)  # another process, right behind
    second.go("02-02 12:00")
    assert inside == [(True, frozenset)] * 2
    assert len(memory.entries(live.w.conn, M1, "plan", "proposed")) == 1


# ---- the source --------------------------------------------------------------------------------------------------


def test_x6_no_error_brings_content_into_the_log(live: Live, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    todo(live.w, MADE_UP, "02-09", owner="both")
    add(live.w, rhythm(MADE_UP, first_on=d("02-09"), lead_days=0, at=time(9)))
    propose(live.w, idea(MADE_UP), by=None)
    propose(live.w, Word(MADE_UP), by=None)

    def fail(member: int, text: str) -> None:
        raise OSError(text)

    live.before = fail
    live.go("02-09 06:45", "02-09 09:00", "02-09 18:00", "02-14 18:00")
    assert "OSError" in caplog.text
    assert not [s for s in (MADE_UP, "local", "other", str(M1), str(M2)) if s in caplog.text]


@pytest.mark.parametrize("module", [notify, lookahead])
def test_o6_the_parts_that_send_know_nothing_of_the_door_to_claude(module: Any) -> None:
    names = {
        name
        for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8")))
        for name in (
            [getattr(node, "id", None), getattr(node, "attr", None)]
            + [alias.name for alias in getattr(node, "names", []) if isinstance(alias, ast.alias)]
        )
    }
    assert not names & {"ask", "outgoing", "claude", "Door", "privacy"}


# ---- suggestions that nobody has taken (part W9-14a) -------------------------------------------------------------


def suggested(live: Live, title: str, *steps: Step, by: int = M1, target: str = "02-20", **more: Any) -> list[int]:
    """A plan as Claude makes it, with the numbers of its steps."""
    content = plan(title, occasion="Feier", target_on=d(target), steps=steps)
    found = memory.entry(live.w.conn, by, add(live.w, content, by=by, yes_by=by, **more))
    assert found is not None and isinstance(found.content, Plan)
    return [one.id or 0 for one in found.content.steps]


def morning(live: Live, day: str, member: int) -> str:
    """What the briefing of this morning says, or nothing."""
    return "\n".join(text for who, when, text in live.sent if (who, when) == (member, f"{day} 06:45"))


def says(live: Live, member: int, text: str, when: str) -> str:
    return "\n".join(one.text for one in chat.respond(live.w.conn, member, Inbound(Sender("cli", "x"), text), at(when)))


def counted(text: str) -> int:
    found = re.findall(r"(\d+) älteren? Schritte? hat noch niemand übernommen, ", text)
    assert len(found) <= 1
    return int(found[0]) if found else 0


def soon(text: str) -> list[tuple[str, str, str]]:
    """Of each line about a plan that is near: its title, the day and how many steps are open."""
    return re.findall(
        r"^• Für (.+?), (.+), (?:ist|sind) (\d+) älterer? Schritte? noch nicht übernommen, ansehen: zeig \d+$",
        text,
        re.M,
    )


def test_14a_a_suggestion_is_named_once_and_then_counted_for_each_parent(live: Live) -> None:
    """The number is the one of the steps that the named question shows as free, without those with another reason to
    stand there: taken, a deadline, not a suggestion."""
    guessed = suggested(
        live,
        "Kinderfest",
        step("Gäste einladen", due_on=d("02-02")),
        step("Kuchen backen", due_on=d("02-02"), **MINE),
        step("Raum bezahlen", due_on=d("02-02"), due_fixed=True),
        step("Spiele planen", due_on=d("02-03")),
        step("Tische leihen", due_on=d("02-02"), owner="both"),
    )
    [secret] = suggested(live, "Überraschung", step("Musik aussuchen", due_on=d("02-02")), private=True)
    live.through("02-02 06:00", "02-05 22:45")
    assert [day for day in ("02-02", "02-03", "02-04", "02-05") if "Gäste einladen" in morning(live, day, M2)] == [
        "02-02"
    ]
    for member, seen in ((M1, 1), (M2, 0)):
        assert [counted(morning(live, day, member)) for day in ("02-02", "02-03", "02-04", "02-05")] == [
            0,
            1 + seen,
            2 + seen,
            0,  # the same number as yesterday
        ]
        short, last = morning(live, "02-03", member), morning(live, "02-05", member)
        assert short.index("Raum bezahlen") < short.index("Spiele planen")  # nothing is left out: first what is late
        assert "Raum bezahlen" in last and "Tische leihen" in last
        assert ("Kuchen backen" in last) is (member == M1)
        asked = [text for who, _, text in live.sent if who == member and text.startswith(FOLLOWUP)]
        assert [("Gäste einladen" in text, "Spiele planen" in text) for text in asked] == [(True, False), (False, True)]
        shown = says(live, member, "Was ist offen?", "02-05 23:00").splitlines()
        free = [line for line in shown if re.search(r" offen seit \S+ \S+ \(\d+\)$", line)]  # nobody behind it
        assert len([line for line in free if "Raum bezahlen" not in line]) == 2 + seen
    heard = [text for who, _, text in live.sent if who == M2]
    assert not any("Musik" in text or "Überraschung" in text or f"({secret})" in text for text in heard)
    # a parent who deals with it finds it again by name
    says(live, M2, f"ich {guessed[3]}", "02-05 23:01")
    says(live, M2, f"verschiebe {guessed[0]} auf Sonntag", "02-05 23:02")
    live.go("02-06 06:45", "02-07 06:45")
    taken = morning(live, "02-06", M2)
    assert "Spiele planen" in taken and counted(taken) == 0
    for member in (M1, M2):
        text = morning(live, "02-07", member)
        assert "Gäste einladen" in text and counted(text) == 0  # a Sunday: the week says it


def test_14a_a_deadline_and_a_taken_step_stand_there_every_morning_until_the_plan_is_over(live: Live) -> None:
    taken, *_ = suggested(
        live,
        "Kinderfest",
        step("Gäste einladen", due_on=d("02-02")),
        step("Raum bezahlen", due_on=d("02-02"), due_fixed=True),
        step("Kuchen backen", due_on=d("02-02"), **MINE),
        step("Deko kaufen", due_on=d("02-02")),
        step("Kerzen anzünden", due_on=d("02-12"), **MINE),
        target="02-12",
    )
    exam = (step("Termin machen", due_on=d("02-02")), step("Heft suchen", due_on=d("02-02"), **MINE))
    add(live.w, plan("U7", kind="checkup", occasion="U7", target_on=d("02-12"), steps=exam))
    days = [f"02-{day:02}" for day in range(2, 18)]
    for day in days:
        live.go(f"{day} 06:45")
        if day == "02-07":
            says(live, M2, f"ich {taken}", "02-07 12:00")

    def named(member: int, text: str) -> list[str]:
        """Without the question of the 13th, which names all of them."""
        return [day for day in days if text in morning(live, day, member) and day != "02-13"]

    assert named(M1, "Raum bezahlen") == named(M2, "Raum bezahlen") == named(M1, "Kuchen backen") == days[:11]
    assert named(M1, "Termin machen") == named(M2, "Termin machen") == days[:4]  # health, and nobody has taken it
    assert named(M1, "Heft suchen") == days[:11]
    assert named(M2, "Kuchen backen") == ["02-02"] and named(M1, "Gäste einladen") == ["02-02"]
    assert named(M2, "Gäste einladen") == ["02-02", *days[6:11]]
    assert [counted(morning(live, day, M1)) for day in ("02-03", "02-07", "02-08", "02-10", "02-14")] == [2, 0, 1, 0, 0]
    assert counted(morning(live, "02-08", M2)) == 1
    assert "Kinderfest“ war gestern" in morning(live, "02-13", M2)
    assert named(M1, "Kerzen anzünden") == ["02-12", "02-14", "02-15"]  # at least three more mornings


def test_14a_the_number_alone_sends_no_morning_and_ends_with_the_plan(live: Live) -> None:
    suggested(
        live, "Kinderfest", step("Gäste einladen", due_on=d("02-02")), step("Spiele planen", due_on=d("02-02")),
        target="02-07",
    )  # fmt: skip
    live.go("02-02 06:45", "02-03 06:45")
    assert live.to(M1, DAY) == live.to(M2, DAY) == ["02-02 06:45"]
    todo(live.w, "Kerzen", "02-04", **MINE)
    days = ("02-04", "02-05", "02-06", "02-07", "02-08", "02-09")
    live.go(*(f"{day} 06:45" for day in days))
    assert [counted(morning(live, day, M1)) for day in days] == [2, 0, 0, 0, 0, 0]
    for member in (M1, M2):  # on its last two days the plan is worth a morning, also when nothing else is there
        assert [soon(morning(live, day, member)) for day in days] == [
            [], [], [("Kinderfest", "morgen", "2")], [("Kinderfest", "heute", "2")], [], [],
        ]  # fmt: skip
    assert "„Kinderfest“ war gestern" in morning(live, "02-08", M1) and "Gäste" in morning(live, "02-08", M2)
    assert "Kerzen" in morning(live, "02-09", M1) and live.to(M2, DAY) == [
        "02-02 06:45", "02-04 06:45", "02-06 06:45", "02-07 06:45", "02-08 06:45",
    ]  # fmt: skip


def test_14a_the_last_two_days_name_the_plan_and_a_command_that_works(live: Live) -> None:
    """Three plans at most, the first day of a longer one, and nothing about what the other parent keeps private."""
    early = {"due_on": d("02-02")}
    trip = plan("Fasching", occasion="Feier", target_on=d("02-07"), end_on=d("02-09"), steps=(step("Hut", **early),))
    add(live.w, trip)
    suggested(live, "Flohmarkt", step("Kisten packen", **early), step("Preise kleben", **early), target="02-08")
    suggested(live, "Überraschung", step("Musik aussuchen", **early), target="02-08", private=True)
    guess = plan("Ausflug", occasion="Feier", target_on=d("02-08"), target_fixed=False, steps=(step("Karte", **early),))
    add(live.w, guess)
    live.go("02-05 06:45", "02-06 06:45", "02-07 06:45", "02-07 18:00", "02-08 06:45", "02-09 06:45")
    fair, own = ("Flohmarkt", "morgen", "2"), ("Überraschung", "morgen", "1")
    for member, others, left in ((M1, [fair, own], 1), (M2, [fair, ("Ausflug", "etwa morgen", "1")], 0)):
        assert not morning(live, "02-05", member)
        first = morning(live, "02-06", member)
        assert soon(first) == [("Fasching", "morgen", "1")] and counted(first) == (4 if member == M1 else 3)
        [week] = [text for who, _, text in live.sent if who == member and text.startswith(WEEK)]
        for text in (morning(live, "02-07", member), week):
            assert soon(text) == [("Fasching", "heute", "1"), *others] and counted(text) == (
                left if text == week else 0
            )
            assert not any(word in text for word in ("Hut", "Kisten", "Preise", "Musik", "Karte"))
        found = re.findall(r"^• Für (.+?), .+: (.+)$", week, re.M)
        assert len(found) == 3
        words = {"Fasching": "Hut", "Flohmarkt": "Preise", "Überraschung": "Musik", "Ausflug": "Karte"}
        for title, command in found:
            shown = says(live, member, command, "02-07 19:00")
            assert title in shown and words[title] in shown, (command, shown)
        assert counted(morning(live, "02-09", member)) == 1  # the longer one has begun and is not over
    heard = "\n".join(text for who, _, text in live.sent if who == M2)
    assert "Überraschung" not in heard and "Musik" not in heard


def test_14a_a_late_yes_is_named_in_the_first_morning_that_knows_of_it(live: Live) -> None:
    suggested(live, "Kinderfest", step("Gäste einladen", due_on=d("02-01")), yes=at("02-03 12:00"))
    live.go("02-03 18:00", "02-04 06:45", "02-05 06:45")
    for member in (M1, M2):
        assert "Gäste einladen" in morning(live, "02-04", member) and not morning(live, "02-05", member)
        # the event is far away: the parent who did not say yes hears of it in the morning, as before
        assert live.to(member, FOLLOWUP) == (["02-03 18:00"] if member == M1 else [])


def test_14a_the_week_names_those_of_the_day_and_counts_the_older_ones(live: Live) -> None:
    old, *_ = suggested(
        live,
        "Kinderfest",
        step("Gäste einladen", due_on=d("02-02")),
        step("Raum bezahlen", due_on=d("02-02"), due_fixed=True),
        step("Spiele planen", due_on=d("02-07")),
        step("Kuchen backen", due_on=d("02-03"), **MINE),
        step("Deko kaufen", due_on=d("02-04")),
    )
    suggested(live, "Überraschung", step("Musik aussuchen", due_on=d("02-03")), private=True)
    suggested(live, "Fasching", step("Kostüme nähen", due_on=d("02-02")), target="02-06")  # over: asked about before
    live.go("02-07 18:00")
    for member, n in ((M1, 3), (M2, 2)):
        [week] = [text for who, _, text in live.sent if who == member and text.startswith(WEEK)]
        assert counted(week) == n and "Gäste" not in week and "Deko" not in week and "Kostüme" not in week
        assert all(word in week for word in ("Raum bezahlen", "Spiele planen", "Kuchen backen"))
        assert ("Musik" in week, f"ich {old}" in week) == (False, False)
        shown = says(live, member, "Was ist offen?", "02-07 18:30").splitlines()[2:]
        assert len([line for line in shown if ", für " not in line]) == n + 3  # nobody does it


@pytest.mark.parametrize(("evening", "guess"), [("02-07", "etwa Mi 10.02."), ("02-10", "etwa heute")])
def test_16_the_week_names_the_plans_of_its_days_and_the_mornings_as_before(
    live: Live, evening: str, guess: str
) -> None:
    """On Sunday and caught up on Wednesday. Three plans at most, the next ones first, every step counted once."""
    old = {"due_on": d("02-02")}
    suggested(live, "Flohmarkt", step("Kisten packen", **old), target="02-15")  # the day after this week
    suggested(live, "Kinderfest", step("Gäste einladen", **old), step("Deko kaufen", **old), target="02-14")
    suggested(live, "Fasching", step("Hut", **old), target="02-13", private=True)
    steps = (step("Karte", **old),)
    add(live.w, plan("Ausflug", occasion="Feier", target_on=d("02-10"), target_fixed=False, steps=steps))
    suggested(live, "Überraschung", step("Musik aussuchen", **old), target="02-12", private=True)
    for member in (M1, M2):
        memory.set_marker(live.w.conn, f"weekly-{member}", "2027-01-31")
    live.go(f"{evening} 18:00")
    trip, own = ("Ausflug", guess, "1"), ("Überraschung", "Fr 12.02.", "1")
    hat, feast = ("Fasching", "Sa 13.02.", "1"), ("Kinderfest", "So 14.02.", "2")
    for member, named, left in ((M1, [trip, own, hat], 3), (M2, [trip, feast], 1)):
        [week] = [text for who, _, text in live.sent if who == member and text.startswith(WEEK)]
        assert soon(week) == named and counted(week) == left, week
        assert "Es steht nichts an" not in week  # nothing else is there
    if evening == "02-07":
        live.go("02-08 06:45", "02-09 06:45")
        for member in (M1, M2):  # the week has said the number, and it is still the same
            text = morning(live, "02-08", member)
            assert text and soon(text) == [] and counted(text) == 0
            text = morning(live, "02-09", member)
            assert soon(text) == [("Ausflug", "etwa morgen", "1")] and counted(text) == 0
    heard = "\n".join(text for who, _, text in live.sent if who == M2)
    assert not any(word in heard for word in ("Überraschung", "Musik", "Fasching", "Hut"))


def test_14a_what_a_parent_has_said_and_what_is_about_health_stays_by_name(live: Live) -> None:
    """Through the chat, as a need, as an addition to a running plan and as an order that Claude did not see. The null
    control is the same plan with a step of moss."""
    conn = live.w.conn
    names = ("Gäste einladen", "Tische leihen", "Deko")
    [_, waits, fest] = suggested(live, "Kinderfest", *(step(one, due_on=d("02-19")) for one in names))
    assert keep.set_wait(conn, M1, waits, d("02-08"), "die Kita", int(at("02-01 11:00").timestamp()))
    number = memory.find_step(conn, M1, fest)
    assert number is not None
    need, now = "karten fürs planetarium am 19.2. besorgen", int(at("02-01 12:00").timestamp())
    said = [chat_plans.small_plan(conn, M1, need, now, message=need, is_wish=True) or ""]  # after Claude has read it
    said.append(says(live, M1, f"dazu {number[0].id}: Luftballons kaufen", "02-01 12:01"))
    said.append(says(live, M1, "plane Flohmarkt vom 8.2. bis 10.2.: Kisten packen, Preise kleben", "02-01 12:02"))
    said.append(says(live, M1, "plane Kuchen backen am 20.2.", "02-01 12:02"))
    for reply in said:
        offered = re.search(r"ja (\d+)", reply)
        assert offered is not None, reply
        says(live, M1, f"ja {offered[1]}", "02-01 12:03")
    exam = (step("Termin machen", due_on=d("02-08")), step("Bogen abgeben", due_on=d("02-08"), due_fixed=True))
    add(live.w, plan("U7", kind="checkup", occasion="U7", target_on=d("02-20"), steps=exam))
    jab = (step("Impfpass einreichen", due_on=d("02-08"), due_fixed=True), step("Arzt suchen", due_on=d("02-08")))
    add(live.w, plan("Impfung", occasion="Impfung", target_on=d("02-20"), steps=jab), health=True)
    conn.execute("UPDATE step SET due_on = '2027-02-08' WHERE due_fixed = 0 AND text NOT LIKE 'Gäste%'")
    live.go("02-08 06:45", "02-09 06:45", "02-10 06:45")
    text, own = (
        morning(live, "02-10", M1),
        ("planetarium besorgen", "Luftballons kaufen", "Preise kleben", "Vorbereiten: Kuchen backen"),
    )
    assert all(one in text for one in (*own, "Tische leihen", "Termin machen")), text
    assert "Deko" in morning(live, "02-08", M1) and "Deko" not in text
    assert (counted(morning(live, "02-09", M1)), counted(text)) == (1, 0)  # the same number is told once
    # after the three mornings: a deadline stays also when it is about health, but not the one of a check-up
    live.go("02-11 06:45", "02-12 06:45")
    text = morning(live, "02-12", M1)
    words = ("Impfpass einreichen", "Kuchen backen", "Bogen abgeben", "Termin machen", "Arzt suchen")
    assert [word in text for word in words] == [True, True, False, False, False]
