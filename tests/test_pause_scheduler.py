"""Part 1c-3: a paused member's reminders are held, then caught up (rows P2, P3, P3b, P6, P6b)."""

import sqlite3
from pathlib import Path

import pytest

from moss import scheduler, state
from moss.channel import Outbound, Sender
from moss.scheduler import tick
from moss.store import open_store

NOW = 1_800_000_000  # 2027-01-15T08:00:00Z, 09:00 Berlin
M1 = 7351
M2 = 7352


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    c = open_store(d / "m.db")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'other', 'parent')")
    return c


def put(c: sqlite3.Connection, rid: int, due_at: int, member: int = M1, text: str = "Zahnarzt Muster") -> None:
    c.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (?, ?, ?, ?)", (rid, member, text, due_at))


def row(c: sqlite3.Connection, rid: int) -> tuple[int | None, int | None, str | None]:
    return c.execute("SELECT claimed_at, done_at, outcome FROM reminder WHERE id = ?", (rid,)).fetchone()


class Sink:
    def __init__(self) -> None:
        self.sent: list[Outbound] = []

    def __call__(self, msg: Outbound) -> None:
        self.sent.append(msg)


def run_tick(c: sqlite3.Connection, now: int, sink: Sink) -> scheduler.Tick:
    return tick(c, now, "cli", None, sink)


def test_p2_a_paused_member_gets_nothing_and_the_other_member_is_unaffected(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10, M1, "Eins")
    put(conn, 2, NOW - 10, M2, "Zwei")
    state.pause(conn, M1, NOW - 5)
    sink = Sink()
    assert run_tick(conn, NOW, sink) == scheduler.Tick(1, 0)
    assert sink.sent == [Outbound(Sender("cli", "other"), "Erinnerung: Zwei")]
    assert row(conn, 1) == (None, None, None)  # held: not claimed, not marked
    assert row(conn, 2)[1:] == (NOW, "sent")


def test_p2_held_rows_stay_held_on_every_tick_of_the_pause(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    state.pause(conn, M1, NOW)
    sink = Sink()
    for t in (NOW, NOW + 30, NOW + 3600, NOW + 7199):
        assert run_tick(conn, t, sink) == scheduler.Tick(0, 0)
    assert sink.sent == []
    assert row(conn, 1) == (None, None, None)


def test_p3_caught_up_after_the_pause(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW + 600)
    put(conn, 2, NOW + 7100)
    state.pause(conn, M1, NOW)
    sink = Sink()
    assert run_tick(conn, NOW + 7199, sink) == scheduler.Tick(0, 0)
    assert sink.sent == []
    assert run_tick(conn, NOW + 7200, sink) == scheduler.Tick(2, 0)
    late = scheduler.render("Zahnarzt Muster", NOW + 600, "late")
    assert [m.text for m in sink.sent] == [late, "Erinnerung: Zahnarzt Muster"]
    assert "verspätet" in sink.sent[0].text
    assert "verspätet" not in sink.sent[1].text  # 100 s overdue: under the 300 s rule (residual R-1c3-7)


def test_p3_a_row_that_falls_due_during_the_pause_waits_for_it(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    put(conn, 1, NOW + 60)
    sink = Sink()
    assert run_tick(conn, NOW + 60, sink) == scheduler.Tick(0, 0)
    assert run_tick(conn, NOW + 7200, sink) == scheduler.Tick(1, 0)


def test_p3b_the_claim_rechecks_the_pause(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    assert scheduler._due_rows(conn, NOW, "cli", None) == [1]
    state.pause(conn, M1, NOW)  # committed between the due query and the claim
    assert scheduler._claim(conn, 1, NOW) is False
    assert row(conn, 1) == (None, None, None)


def test_p3b_an_unpaused_claim_still_succeeds(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    assert scheduler._claim(conn, 1, NOW) is True
    assert row(conn, 1)[0] == NOW


def test_p3b_a_pause_of_another_member_does_not_block_the_claim(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    state.pause(conn, M2, NOW)
    assert scheduler._claim(conn, 1, NOW) is True


def test_p3_resume_releases_the_held_rows_at_once(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    state.pause(conn, M1, NOW)
    sink = Sink()
    assert run_tick(conn, NOW + 5, sink) == scheduler.Tick(0, 0)
    assert state.resume(conn, M1, NOW + 6) is True
    assert run_tick(conn, NOW + 6, sink) == scheduler.Tick(1, 0)


def test_p6_a_clock_step_back_ends_the_pause(conn: sqlite3.Connection) -> None:
    put(conn, 1, NOW - 10)
    state.pause(conn, M1, NOW + 1)
    sink = Sink()
    assert run_tick(conn, NOW, sink) == scheduler.Tick(1, 0)


_P6B = [("paused_at", off) for off in (None, -7201, -7200, -7199, -1, 0, 1)] + [
    ("greeted_only", None),
    ("no_row", None),
]


@pytest.mark.parametrize(("seed", "offset"), _P6B)
def test_p6b_the_sql_hold_equals_state_live(conn: sqlite3.Connection, seed: str, offset: int | None) -> None:
    put(conn, 1, NOW - 10)
    value = None if offset is None else NOW + offset
    if seed == "paused_at":
        conn.execute("INSERT INTO member_state (member_id, paused_at) VALUES (?, ?)", (M1, value))
    elif seed == "greeted_only":
        conn.execute("INSERT INTO member_state (member_id, greeted_at) VALUES (?, ?)", (M1, 5))
    held = scheduler._due_rows(conn, NOW, "cli", None) == []
    assert held is state.live(value, NOW)
    assert scheduler._claim(conn, 1, NOW) is (not state.live(value, NOW))


def test_the_pause_is_applied_in_both_queries_by_one_shared_condition() -> None:
    assert scheduler._NOT_PAUSED in scheduler._DUE_ROWS
    assert scheduler._NOT_PAUSED in scheduler._CLAIM
    assert scheduler._DUE_ROWS.count("member_state") == 1
    assert scheduler._CLAIM.count("member_state") == 1
    assert ":pause" in scheduler._NOT_PAUSED


def test_the_pause_bind_is_the_pause_length(conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    put(conn, 1, NOW - 10)
    state.pause(conn, M1, NOW - 3000)
    monkeypatch.setattr(state, "PAUSE_SECONDS", 2000)  # a pause of 2000 s is over after 3000 s
    assert scheduler._due_rows(conn, NOW, "cli", None) == [1]
    assert scheduler._claim(conn, 1, NOW) is True
