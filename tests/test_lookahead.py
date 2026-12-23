"""Part V10, task 4: the outlook of the week with invented results. Rows O1 to O5, O7, O8 and P3 of the plan.

`thinking.outlook` and `thinking.choose` are the real ones; the two that would ask Claude are played by `Claude`.
7 February 2027 is a Sunday. Jonas is the parent 7352.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from test_agenda import at, d, idea, propose
from test_notify import WEEK, Live

from moss import briefing, memory, scheduler, state, thinking
from moss.briefing import GAP_TEXTS, Appointment
from moss.lookahead import Thinking
from moss.scheduler import TZ, outlook_due
from moss.thinking import Block, Event, Judged, Leftover, Result

SUNDAY = "02-07"
MADE_UP = "Quastenflosser"


class Claude:
    """Judges every entry as needing work and stores a plan for every pick. `say` is one cause for each call, then
    None. Every call notes the time of its round."""

    def __init__(self, live: Live, *say: str | None) -> None:
        self.live, self.say, self.calls = live, list(say), []  # type: ignore[var-annotated]
        self.titles: list[str] = []
        live.thinking = Thinking(thinking.outlook, self.judge, thinking.choose, self.think_pick)
        live.restart()

    def answer(self, name: str) -> Any:
        self.calls.append((name, at_clock(self.live.now)))
        said = self.say.pop(0) if self.say else None
        if said == "error":
            raise ValueError(MADE_UP)
        return said

    def judge(self, conn: Any, block: Block, calendar: Sequence[Any], now: int) -> Judged:
        cause = self.answer("judge")
        if cause == "timeout" and not block.halved and len(block.events) > 1:
            first, second = block.events[:1], block.events[1:]
            return Judged(cause, halves=(Block(first, block.with_ideas, True), Block(second, False, True)))
        if cause is not None:
            left = tuple(Leftover(e.title, e.day, "unjudged", None) for e in block.events)
            return Judged(cause, rest=left, events=block.events)
        return Judged(prepare=block.events, events=block.events)

    def think_pick(self, conn: Any, pick: Event, calendar: Sequence[Any], now: int) -> Result:
        cause = self.answer("think")
        self.titles.append(pick.title)
        if cause is not None:
            who = (M1,) if "Jonas" in pick.title else None
            reason = "whom" if cause == "whom" else "unjudged"
            left = Leftover(pick.title, pick.day, reason, who)  # type: ignore[arg-type]
            return Result(cause, dropped_gifts=7, leftover=left)
        plan = idea(pick.title, pick.day.isoformat())
        return Result(number=memory.propose(conn, plan, created_by=None, private=False, health=False, now=now))


def at_clock(now: int) -> str:
    return f"{datetime.fromtimestamp(now, TZ):%m-%d %H:%M}"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


@pytest.fixture
def live(world: World) -> Live:
    for member in (M1, M2):
        memory.set_marker(world.conn, f"weekly-{member}", "2027-01-31")
    return Live(world)


@pytest.fixture
def dates(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """What the calendar has, as part V11 will give it: (title, day) for both, or for one parent."""
    found: dict[int, list[Appointment]] = {M1: [], M2: []}

    def appointments(conn: Any, member: int, first: date, last: date) -> tuple[Appointment, ...]:
        return tuple(a for a in found[member] if first <= a.day <= last)

    monkeypatch.setattr(briefing, "appointments", appointments)

    def put(*entries: tuple[str, str], only: int | None = None) -> None:
        for member in (M1, M2) if only is None else (only,):
            found[member] += [Appointment(d(day), title) for title, day in entries]

    return put


FOUR = (("Straßenfest", "03-01"), ("Hochzeit", "03-10"), ("Ausflug", "03-20"), ("Zoo", "03-25"))


def minutes(live: Live, first: str, last: str, step: int = 1) -> None:
    when = at(first)
    while when <= at(last):
        live.go(f"{when:%m-%d %H:%M}")
        when += timedelta(minutes=step)


def week_text(live: Live, member: int = M1) -> str:
    return next(text for who, _, text in reversed(live.sent) if who == member and text.startswith(WEEK))


# ---- when --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "last", "due"),
    [
        ("02-07 16:59", None, False),
        ("02-07 17:00", None, True),
        ("02-07 17:55", "01-31", True),
        ("02-07 17:56", "01-31", False),
        ("02-07 17:30", "02-07", False),
        ("02-07 17:30", "02-20", True),  # a clock that ran ahead
        ("02-08 17:00", "02-07", False),
        ("02-08 17:00", "01-31", True),
        ("02-09 17:00", "02-08", False),
    ],
)
def test_o8_when_the_outlook_begins(now: str, last: str | None, due: bool) -> None:
    assert outlook_due(at(now), None if last is None else d(last)) is due


# ---- the usual Sunday --------------------------------------------------------------------------------------------


def test_o2_one_call_in_a_round_and_the_plans_are_in_the_week(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    minutes(live, f"{SUNDAY} 16:55", f"{SUNDAY} 18:00")
    assert claude.calls == [("judge", "02-07 17:01")] + [("think", f"02-07 17:0{n}") for n in (2, 3, 4)]
    text = week_text(live)
    assert "Neu, die Einzelheiten kommen gleich in 3 Nachrichten:" in text
    assert "Dazu habe ich nichts vorbereitet, bitte denkt selbst daran:\n„Zoo“\n" in text
    assert not any(sentence in text for sentence in GAP_TEXTS.values())
    assert len(live.to(M1, "Vorschlag ")) == 3


def test_o2_nothing_begins_after_five_to_six(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    minutes(live, f"{SUNDAY} 17:53", f"{SUNDAY} 18:10")
    assert claude.calls == [("judge", "02-07 17:54"), ("think", "02-07 17:55")]
    text = week_text(live)
    assert "„Hochzeit“, „Ausflug“" in text and "„Zoo“" in text and GAP_TEXTS["incomplete"] in text


def test_o1_a_reminder_comes_first_and_the_call_waits_a_round(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    put_row(live.w.conn, 1, None, text="Paket")
    live.w.conn.execute("UPDATE reminder SET due_at = ?", (int(at(f"{SUNDAY} 17:03").timestamp()),))
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:10")
    assert live.to(M1, "Erinnerung") == ["02-07 17:03"]
    assert [when for _, when in claude.calls] == [f"02-07 17:0{n}" for n in (1, 2, 4, 5)]


# ---- what fails --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cause", "gap"),
    [
        ("off", "off"),
        ("net", "down"),
        ("timeout", "down"),
        ("budget", "quota"),
        ("answer", "incomplete"),
        ("filter", "incomplete"),
        ("error", "incomplete"),
    ],
)
@pytest.mark.parametrize("count", [0, 4])
def test_o1_each_reason_has_its_sentence_and_the_week_is_on_time(
    live: Live, dates: Callable[..., None], cause: str, gap: str, count: int, caplog: pytest.LogCaptureFixture
) -> None:
    dates(*FOUR[:count])
    claude = Claude(live, *[cause] * 20)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    text = week_text(live)
    assert [sentence in text for sentence in GAP_TEXTS.values()] == [key == gap for key in GAP_TEXTS]
    assert live.to(M1, *WEEK) == ["02-07 18:00"]
    assert all(f"„{title}“" in text for title, _ in FOUR[:count])
    assert len(claude.calls) <= 2 and MADE_UP not in caplog.text


def test_o1_the_real_functions_without_access_to_claude(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    live.thinking = Thinking(
        thinking.outlook,
        lambda conn, block, calendar, now: thinking.judge(conn, None, block, calendar, now),
        thinking.choose,
        lambda conn, pick, calendar, now: thinking.think_pick(conn, None, pick, calendar, now),
    )
    live.restart()
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    text = week_text(live)
    assert GAP_TEXTS["off"] in text and all(f"„{title}“" in text for title, _ in FOUR)


@pytest.mark.parametrize(
    ("say", "calls"),
    [
        ([None, "net", None, "net"], 4),
        (["net", "net"], 1),  # the one block failed, so there is nothing left to think through
        ([None, "net", "net"], 3),
        ([None, "error", "error"], 3),
        ([None, "whom", "whom", None], 4),  # nobody to show it to is no failure of Claude
    ],
)
def test_o3_after_two_failures_in_a_row_it_stops(
    live: Live, dates: Callable[..., None], say: list[str | None], calls: int
) -> None:
    dates(*FOUR)
    claude = Claude(live, *say)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert len(claude.calls) == calls
    text = week_text(live)
    assert all(f"„{title}“" in text for title, _ in FOUR)
    assert (GAP_TEXTS["incomplete"] in text) is ("whom" not in say and say[0] is None)


@pytest.mark.parametrize(
    ("say", "calls"),
    [
        (["net", "net"], ["judge"] * 2),
        (["net", None, "net", "net"], ["judge"] * 3 + ["think"]),
        (["net", None, "net"], ["judge"] * 3 + ["think"] * 3),
    ],
)
def test_o3_only_failures_in_a_row_count(
    live: Live, dates: Callable[..., None], say: list[str | None], calls: list[str]
) -> None:
    dates(*((f"Termin {n:02} {chr(97 + n % 26)}{chr(97 + n // 26)}", f"03-{1 + n % 28:02}") for n in range(70)))
    claude = Claude(live, *say)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert [name for name, _ in claude.calls] == calls
    assert f" und {70 - 5 - 3 * (len(calls) == 6)} weitere" in week_text(live)


def test_a_block_that_took_too_long_is_judged_in_halves(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live, "timeout")
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert [name for name, _ in claude.calls] == ["judge"] * 3 + ["think"] * 3
    assert not any(sentence in week_text(live) for sentence in GAP_TEXTS.values())


@pytest.mark.parametrize("name", ["outlook", "choose"])
def test_an_error_beside_the_calls_costs_only_the_ideas(
    live: Live, dates: Callable[..., None], name: str, caplog: pytest.LogCaptureFixture
) -> None:
    dates(*FOUR)
    claude = Claude(live)

    def broken(*_: object) -> None:
        raise ValueError(MADE_UP)

    live.thinking = live.thinking._replace(**{name: broken})
    live.restart()
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert GAP_TEXTS["incomplete"] in week_text(live)
    assert len(claude.calls) <= 1 and "ValueError" in caplog.text and MADE_UP not in caplog.text


# ---- once a week -------------------------------------------------------------------------------------------------


def test_o4_a_restart_begins_nothing_again(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:02")  # one plan is stored
    live.restart()
    minutes(live, f"{SUNDAY} 17:05", f"{SUNDAY} 18:00")
    assert len(claude.calls) == 2
    text = week_text(live)
    # the dates come back without a call, so each one without a plan is named, and the health date too
    assert "„Straßenfest“" in text and "„Hochzeit“, „Ausflug“, „Zoo“" in text and GAP_TEXTS["incomplete"] in text


def test_o4_the_day_is_noted_before_the_first_call(live: Live) -> None:
    claude = Claude(live)
    seen: list[str | None] = []
    real = claude.judge

    def look(conn: Any, *rest: Any) -> Judged:
        seen.append(memory.marker(conn, "outlook"))
        return real(conn, *rest)

    live.thinking = live.thinking._replace(judge=look)
    live.restart()
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:05")
    assert seen == ["2027-02-07"]


def test_o4_a_second_process_makes_no_second_outlook(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    other = Live(live.w)
    second = Claude(other)
    live.w.conn = other.w.conn
    live.round = type(live.round)(other.w.conn, "cli", None, live.send, live.ended.append, live.thinking)
    for n in range(10):
        live.go(f"{SUNDAY} 17:0{n}")
        other.go(f"{SUNDAY} 17:0{n}")
    assert (len(claude.calls), len(second.calls)) == (4, 0)


def test_o4_another_process_begins_at_the_same_moment(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    claude = Claude(live)
    real = scheduler.outlook_due

    def and_then_the_other(at: datetime, last: date | None) -> bool:
        found = real(at, last)
        if not live.w.conn.in_transaction:
            memory.set_marker(live.w.conn, "outlook", at.date().isoformat())
        return found

    monkeypatch.setattr(scheduler, "outlook_due", and_then_the_other)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:05")
    assert claude.calls == []


def test_o8_jonas_on_monday_costs_no_second_outlook_and_loses_no_title(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    for clock in ("17:30", "19:25", "21:20"):  # Jonas wants no messages all evening
        minutes(live, f"{SUNDAY} {'17:00' if clock == '17:30' else clock}", f"{SUNDAY} {clock}")
        state.pause(live.w.conn, M2, live.now)
        end = min(at(f"{SUNDAY} {clock}") + timedelta(minutes=110), at(f"{SUNDAY} 23:00"))
        minutes(live, f"{SUNDAY} {clock}", f"{end:%m-%d %H:%M}", 5)
    minutes(live, "02-08 16:00", "02-08 18:00", 5)
    assert len(claude.calls) == 4 and {when[:5] for _, when in claude.calls} == {SUNDAY}
    assert live.to(M2, *WEEK) == ["02-08 18:00"] and "„Zoo“" in week_text(live, M2)
    minutes(live, "02-14 17:00", "02-14 17:10")
    assert {when[:5] for _, when in claude.calls} == {SUNDAY, "02-14"}


def test_o8_the_device_was_off_on_sunday(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    minutes(live, "02-08 16:55", "02-08 18:00")
    assert claude.calls[0] == ("judge", "02-08 17:01")
    assert "gleich in 3 Nachrichten" in week_text(live)


def test_o8_a_pause_of_both_does_not_hold_it(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    for member in (M1, M2):
        state.pause(live.w.conn, member, int(at(f"{SUNDAY} 16:30").timestamp()))
    minutes(live, f"{SUNDAY} 16:30", f"{SUNDAY} 18:30")
    assert len(claude.calls) == 4
    assert live.to(M1, *WEEK) == ["02-07 18:30"] and "gleich in 3 Nachrichten" in week_text(live)


def test_no_outlook_on_a_day_without_a_briefing(live: Live) -> None:
    claude = Claude(live)
    minutes(live, "02-04 17:00", "02-04 17:10")
    minutes(live, "02-06 17:00", "02-06 17:10")
    assert claude.calls == [] and live.mark("outlook") is None


# ---- what must not happen ----------------------------------------------------------------------------------------


def test_o7_nothing_becomes_active(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    Claude(live)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    rows = live.w.conn.execute("SELECT status, count(*) FROM entry GROUP BY status").fetchall()
    assert rows == [("proposed", 3)]


@pytest.mark.parametrize("cause", ["net", "whom"])
def test_p3_a_present_that_failed_tells_the_other_nothing(live: Live, dates: Callable[..., None], cause: str) -> None:
    dates(("Überraschung für Jonas", "03-01"), *FOUR[1:3])
    Claude(live, None, cause)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert "„Überraschung für Jonas“" in week_text(live, M1)
    assert not any("Überraschung" in text or "7 " in text for who, _, text in live.sent if who == M2)
    sentences = [[s in week_text(live, m) for s in GAP_TEXTS.values()] for m in (M1, M2)]
    assert sentences[0] == sentences[1]


def test_p3_what_is_in_the_calendar_of_one_parent_only_is_not_looked_at(live: Live, dates: Callable[..., None]) -> None:
    dates(FOUR[0])
    dates((MADE_UP, "03-05"), only=M1)
    claude = Claude(live)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert claude.titles == ["Straßenfest"]
    assert not any(MADE_UP in text for _, _, text in live.sent)


def test_x6_the_log_holds_no_title(live: Live, dates: Callable[..., None], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    dates((MADE_UP, "03-01"), ("Quastenflosser zwei", "03-09"))
    propose(live.w, idea(f"{MADE_UP} drei"), by=None)
    Claude(live, None, "error")
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    assert MADE_UP not in caplog.text
