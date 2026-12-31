"""Part V10, task 4: the outlook of the week with invented results. Rows O1 to O5, O7, O8 and P3 of the plan.

`thinking.outlook` and `thinking.choose` are the real ones; the two that would ask Claude are played by `Claude`.
7 February 2027 is a Sunday. Jonas is the parent 7352.
"""

import itertools
import logging
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from memory_world import active, plan
from test_agenda import at, d, idea, propose
from test_notify import DAY, WEEK, Live

from moss import chat, memory, scheduler, state, store, thinking
from moss.briefing import GAP_TEXTS
from moss.channel import Inbound, Sender
from moss.lookahead import Lookahead, Thinking
from moss.memory import Step
from moss.scheduler import TZ, outlook_due
from moss.thinking import Block, Connection, Event, Judged, Leftover, Result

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


JUST_READ = int(datetime(2100, 1, 1, tzinfo=TZ).timestamp())  # at any time of these tests: nothing to complain about


@pytest.fixture
def dates(live: Live) -> Callable[..., None]:
    """What the calendar has: (title, day) in one for both, or in the own one of this parent."""

    def put(*entries: tuple[str, str], only: int | None = None) -> None:
        conn, number = live.w.conn, only or 1
        store.allow_calendar(conn, number, f"calendar-{number}", only)
        rows = [(number, d(day).isoformat(), title) for title, day in entries]
        conn.executemany("INSERT INTO appointment (calendar_id, day, title) VALUES (?, ?, ?)", rows)
        conn.execute("UPDATE calendar SET read_at = ?", (JUST_READ,))

    return put


FOUR = (("Straßenfest", "03-01"), ("Hochzeit", "03-10"), ("Ausflug", "03-20"), ("Zoo", "03-25"))


def minutes(live: Live, first: str, last: str, step: int = 1) -> None:
    when = at(first)
    while when <= at(last):
        live.go(f"{when:%m-%d %H:%M}")
        when += timedelta(minutes=step)


def week_text(live: Live, member: int = M1) -> str:
    """The weekly briefing, and below it the morning after it: what had no room on Sunday stands there."""
    week = next(text for who, _, text in reversed(live.sent) if who == member and text.startswith(WEEK))
    now = datetime.fromtimestamp(live.now, TZ)
    if now.hour >= 18:
        live.go(f"{now + timedelta(days=1):%m-%d} 06:45")
    return "\n\n".join([week, *(text for who, _, text in live.sent[-2:] if who == member and text.startswith(DAY))])


# ---- when --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "last", "due"),
    [
        ("02-07 16:59", None, False),
        ("02-07 17:00", None, True),
        ("02-07 17:55", "01-31", True),
        ("02-07 17:56", "01-31", False),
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
    assert "Das braucht euch noch\n• Vorschlag: Straßenfest, Mo 01.03. (1)\n" in text
    assert "Für später, denkt bitte selbst daran, vorbereitet ist nichts\n• Do 25.03. Zoo\n" in text
    assert not any(sentence in text for sentence in GAP_TEXTS.values())
    assert len(live.to(M1)) == 2  # no proposal in a message of its own


def test_o2_nothing_begins_after_five_to_six(live: Live, dates: Callable[..., None]) -> None:
    dates(*FOUR)
    claude = Claude(live)
    minutes(live, f"{SUNDAY} 17:53", f"{SUNDAY} 18:10")
    assert claude.calls == [("judge", "02-07 17:54"), ("think", "02-07 17:55")]
    text = week_text(live)
    assert "\n• Mi 10.03. Hochzeit\n• Sa 20.03. Ausflug\n• Do 25.03. Zoo\n" in text and GAP_TEXTS["incomplete"] in text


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
    ("cause", "gap", "count"),
    [
        ("off", "off", 0),
        ("net", "down", 4),
        ("budget", "quota", 4),
        ("answer", "incomplete", 4),
        ("error", "incomplete", 4),
    ],
)
def test_o1_each_reason_has_its_sentence_and_the_week_is_on_time(
    live: Live, dates: Callable[..., None], cause: str, gap: str, count: int, caplog: pytest.LogCaptureFixture
) -> None:
    dates(*FOUR[:count])
    claude = Claude(live, *[cause] * 20)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 18:00")
    text = week_text(live)
    assert [sentence in text for sentence in GAP_TEXTS.values()] == [key == gap for key in GAP_TEXTS]
    assert live.to(M1, *WEEK) == ["02-07 18:00"]
    assert all(title in text for title, _ in FOUR[:count])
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
    assert GAP_TEXTS["off"] in text and all(title in text for title, _ in FOUR)


@pytest.mark.parametrize(
    ("say", "calls"),
    [
        ([None, "net", None, "net"], 4),
        (["net", "net"], 1),  # the one block failed, so there is nothing left to think through
        ([None, "net", "net"], 3),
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
    assert all(title in text for title, _ in FOUR)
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
    assert (
        "• Vorschlag: Straßenfest, Mo 01.03. (1)" in text
        and "\n• Mi 10.03. Hochzeit\n• Sa 20.03. Ausflug\n• Do 25.03. Zoo\n" in text
        and GAP_TEXTS["incomplete"] in text
    )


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
    assert live.to(M2, *WEEK) == ["02-08 18:00"] and "• Do 25.03. Zoo\n" in week_text(live, M2)
    minutes(live, "02-14 17:00", "02-14 17:10")
    assert {when[:5] for _, when in claude.calls} == {SUNDAY, "02-14"}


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
    assert "Überraschung für Jonas" in week_text(live, M1)
    assert not any("Überraschung" in text or "(7)" in text or "7 " in text for who, _, text in live.sent if who == M2)
    sentences = [[s in week_text(live, m) for s in GAP_TEXTS.values()] for m in (M1, M2)]
    assert sentences[0] == sentences[1]


@pytest.mark.parametrize("is_changed", [False, True])
def test_what_belongs_together_stands_in_the_week_of_both(
    live: Live, dates: Callable[..., None], monkeypatch: pytest.MonkeyPatch, is_changed: bool
) -> None:
    dates(*FOUR[:1])
    judge = Claude.judge
    found = (Connection("Zwei Dinge liegen auf einem Tag.", "Wer geht wohin?"),)
    monkeypatch.setattr(Claude, "judge", lambda *given: replace(judge(*given), connections=found))
    Claude(live)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:30")
    if is_changed:  # what was said about the old calendar may be wrong by now
        live.w.conn.execute("UPDATE appointment SET day = '2027-03-02'")
    minutes(live, f"{SUNDAY} 17:31", f"{SUNDAY} 18:00")
    said = "Was diese Woche zusammenhängt\n• Zwei Dinge liegen auf einem Tag. Wer geht wohin?\n"
    assert [said in week_text(live, member) for member in (M1, M2)] == [not is_changed] * 2
    now = datetime.fromtimestamp(live.now + 60, TZ)  # an "ok" to the question in it is no answer to anything stored
    assert [one.text for one in chat.respond(live.w.conn, M1, Inbound(Sender("cli", "local"), "ok"), now)] == ["Gut."]


def test_what_belongs_together_goes_when_its_plan_has_changed(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, day = live.w.conn, date(2027, 3, 20)
    names = [("Umzug", "Kisten packen"), ("Ausflug", "Brote")]
    moving, trip = (active(conn, plan(t, target_on=day, steps=(Step(s, day, False, "open"),))) for t, s in names)
    judge = Claude.judge

    def about(number: int, text: str) -> Connection:
        return Connection(
            text, sources=tuple(e for e in memory.entries(conn, memory.SHARED, "plan", "active") if e.id == number)
        )

    found = (about(moving, "Die Kisten sind offen."), about(trip, "Die Brote sind offen."))
    monkeypatch.setattr(Claude, "judge", lambda *given: replace(judge(*given), connections=found))
    Claude(live)
    minutes(live, f"{SUNDAY} 17:00", f"{SUNDAY} 17:20")
    [entry] = (e for e in memory.entries(live.w.conn, M1, "plan", "active") if e.id == moving)
    memory.change_step(live.w.conn, M1, entry.content.steps[0].id, "done", live.now)
    minutes(live, f"{SUNDAY} 17:21", f"{SUNDAY} 18:00")
    assert "Die Brote sind offen." in week_text(live, M1) and "Die Kisten" not in week_text(live, M1)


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


# ---- the calendar changes while the outlook runs (part V11) ------------------------------------------------------


def narrow(live: Live) -> None:
    store.allow_calendar(live.w.conn, 1, "calendar-1", M1)


def forget(live: Live) -> None:
    assert store.forget_calendar(live.w.conn, 1)


def delete(live: Live) -> None:
    [one] = [c for c in store.calendars(live.w.conn) if c.id == 1]
    store.replace_appointments(live.w.conn, one, [], live.now)


def nothing(live: Live) -> None:
    pass


@pytest.mark.parametrize(
    ("change", "before"),
    [
        *itertools.product((narrow, nothing), ("17:01", "17:02", "17:03", "17:59")),
        (forget, "17:01"),
        (delete, "17:02"),
    ],
)
def test_s1_what_is_not_shared_any_more_goes_nowhere(
    live: Live, dates: Callable[..., None], change: Callable[[Live], None], before: str
) -> None:
    dates(*FOUR[1:], ("Kinderarzt", "02-16"))
    live.w.conn.execute("INSERT INTO calendar (id, source_id, read_at) VALUES (2, 'calendar-2', ?)", (JUST_READ,))
    live.w.conn.execute("INSERT INTO appointment (calendar_id, day, title) VALUES (2, '2027-03-01', 'Straßenfest')")
    claude = Claude(live, None, "answer")  # the first plan fails, so its title waits for the briefing
    last = at(f"{SUNDAY} {before}")
    minutes(live, f"{SUNDAY} 17:00", f"{last - timedelta(minutes=1):%m-%d %H:%M}")
    made = len(claude.titles)
    seen: list[str] = []
    ask = live.thinking.judge

    def judge(conn: Any, block: Block, calendar: Sequence[Any], now: int) -> Judged:
        seen.extend(e.title for e in (*block.events, *calendar))
        return ask(conn, block, calendar, now)

    live.round._lookahead._thinking = live.thinking._replace(judge=judge)  # type: ignore[union-attr]
    change(live)
    minutes(live, f"{last:%m-%d %H:%M}", f"{SUNDAY} 18:00")
    gone = ["Hochzeit", "Ausflug", "Zoo", "Kinderarzt"]
    later = {*claude.titles[made:], *seen}
    # what stands in the own calendar of a parent stays in the days of the week
    texts = [re.sub(r"Diese Woche:\n.*?\n\n", "", week_text(live, m), flags=re.S) for m in (M1, M2)]
    if change is nothing:  # null control
        assert "Zoo" in texts[1] and "Kinderarzt" in texts[1]
        assert before == "17:59" or later & {*gone}
        return
    assert not later & {*gone}
    for title in ("Zoo", "Kinderarzt"):
        assert title not in texts[0] and title not in texts[1]
    # what is still shared is not lost: thought through, or named
    assert "Straßenfest" in claude.titles and "Straßenfest" in week_text(live, M2)


@pytest.mark.parametrize("after", [None, 1, 2])
def test_s1_a_stored_birthday_stays_and_an_idea_from_the_old_calendar_goes(world: World, after: int | None) -> None:
    """Forgotten after the first of two calls that judge, or after both. An idea may carry the title that is gone."""
    conn, names = world.conn, ("Waldtag", "Flohmarkt")
    for number, title in enumerate(names, 1):
        store.allow_calendar(conn, number, f"calendar-{number}", None)
        row = (number, "2027-03-01", title)
        conn.execute("INSERT INTO appointment (calendar_id, day, title) VALUES (?, ?, ?)", row)
    wood, market = (Event(d("03-01"), None, title) for title in names)
    born = Event(d("03-05"), None, "Geburtstag von Mika")
    idea_ = thinking.Idea("Gummistiefel zum Waldtag", "Waldtag", "occasion", d("03-01"), "", None, None)
    ill = Leftover("Waldtag", d("03-01"), "unjudged", None)
    week = thinking.Week((Block((wood,), with_ideas=True), Block((market,), with_ideas=False)), (born,), ())
    tried: list[str] = []

    def think_pick(conn: Any, pick: Any, calendar: Sequence[Any], now: int) -> Result:
        tried.append(pick.title)
        return Result(None)

    def judge(conn: Any, block: Block, calendar: Sequence[Any], now: int) -> Judged:
        ideas, rest = ((idea_,), (ill,)) if block.with_ideas else ((), ())
        return Judged(prepare=block.events, ideas=ideas, rest=rest, events=block.events)

    ahead = Lookahead(Thinking(lambda *a: week, judge, thinking.choose, think_pick), d(SUNDAY))
    ahead.begin(conn, 0)
    for n in range(1, 9):
        if not ahead.is_over:
            ahead.step(conn, 0)
        if n == after:
            store.forget_calendar(conn, 1)
    said = {*tried, *(left.title for left in ahead.result(conn)[0])}
    if after is None:  # null control
        assert said == {"Waldtag", "Gummistiefel zum Waldtag", "Flohmarkt", "Geburtstag von Mika"}
    else:
        assert "Geburtstag von Mika" in said and not any("Waldtag" in title for title in said)
        assert "Flohmarkt" in said
