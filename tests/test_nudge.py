"""Part 1b: the one nudge for a reminder nobody answered (rows B16, B17, B23-B32, B36, B37 for the nudge code)."""

import ast
import logging
import sqlite3
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, MUSTER, NOW, World, put_row
from log_guard import leaks, watch

from moss import chat, scheduler, state
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.scheduler import TZ, Tick, tick

T0 = NOW
NUDGE = f"Noch offen: {MUSTER}\nAntworte erledigt oder später."


@pytest.fixture(autouse=True)
def _logs_stay_clean(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    watch(caplog)
    yield
    assert leaks(caplog) == []


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def run(w: World, now: int, send: Callable[[Outbound], None] | None = None) -> tuple[Tick, list[Outbound]]:
    sent: list[Outbound] = []
    result = tick(w.conn, now, "cli", None, send or sent.append)
    return result, sent


def nudges(w: World) -> list[tuple[int, int]]:
    return w.reader.execute("SELECT reminder_id, at FROM nudge ORDER BY reminder_id").fetchall()


def say(w: World, text: str, now: int, member: int = M1) -> str:
    out = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), datetime.fromtimestamp(now, TZ))
    return out[0].text


def texts(sent: list[Outbound]) -> list[str]:
    return [m.text for m in sent]


def test_render_nudge_is_the_exact_text() -> None:
    assert scheduler.render_nudge(MUSTER) == NUDGE
    assert scheduler.render_nudge("a\nb") == "Noch offen: a\nb\nAntworte erledigt oder später."


def test_the_nudge_constants() -> None:
    assert (scheduler.NUDGE_AFTER_SECONDS, scheduler.NUDGE_GAP_SECONDS, scheduler.NUDGE_MAX_PER_DAY) == (1800, 1800, 3)


# B23: the window


@pytest.mark.parametrize(("at", "count"), [(T0 + 1799, 0), (T0 + 1800, 1), (T0 + 43200, 1), (T0 + 43201, 0)])
def test_b23_the_window_edges(w: World, at: int, count: int) -> None:
    put_row(w.conn, 1, T0)
    _, sent = run(w, at)
    assert texts(sent) == [NUDGE] * count
    assert len(nudges(w)) == count


def test_b23_a_send_time_in_the_future_waits_until_the_clock_catches_up(w: World) -> None:
    put_row(w.conn, 1, NOW + 100)
    assert run(w, NOW)[1] == []
    assert run(w, NOW + 100 + 1799)[1] == []
    assert texts(run(w, NOW + 100 + 1800)[1]) == [NUDGE]


@pytest.mark.parametrize("kind", ["done", "later"])
def test_b23_null_control_a_receipt_means_never(w: World, kind: str) -> None:
    put_row(w.conn, 1, T0)
    w.conn.execute("INSERT INTO receipt (reminder_id, kind, at) VALUES (1, ?, ?)", (kind, T0 + 5))
    for at in (T0 + 1800, T0 + 5000, T0 + 43200):
        assert run(w, at)[1] == []
    assert nudges(w) == []


# B24: once


def test_b24_exactly_one_nudge_with_the_exact_text(w: World) -> None:
    put_row(w.conn, 1, T0)
    first, sent = run(w, T0 + 1800)
    assert first == Tick(0, 0)
    assert texts(sent) == [NUDGE]
    assert sent[0].recipient.channel == "cli"
    assert sent[0].recipient.id == "local"
    for at in (T0 + 1830, T0 + 3600, T0 + 20000):
        assert run(w, at)[1] == []
    assert nudges(w) == [(1, T0 + 1800)]
    again = sqlite3.connect(w.path, autocommit=True)
    assert again.execute("SELECT count(*) FROM nudge").fetchone() == (1,)
    again.close()


# B25: who is not nudged


def test_b25_member_inactive_outcome_unsent_and_inactive_member_get_nothing(w: World) -> None:
    put_row(w.conn, 1, T0, outcome="member_inactive")
    w.conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at) VALUES (2, ?, 'Spaeter Muster', ?)", (M1, T0 + 10**6)
    )
    put_row(w.conn, 3, T0, member=M2)
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    for at in (T0 + 1800, T0 + 5000):
        assert run(w, at)[1] == []
    assert nudges(w) == []


def test_b25_another_channel_and_another_address_get_nothing(w: World) -> None:
    w.conn.execute("INSERT INTO member (id, channel, address, role) VALUES (7353, 'signal', 'sig', 'parent')")
    put_row(w.conn, 1, T0, member=7353)
    assert run(w, T0 + 1800)[1] == []
    assert nudges(w) == []
    put_row(w.conn, 2, T0, member=M1)
    sent: list[Outbound] = []
    assert tick(w.conn, T0 + 1800, "cli", "other", sent.append) == Tick(0, 0)
    assert sent == []
    assert nudges(w) == []


def test_b25_null_control_the_right_channel_and_address_do_get_one(w: World) -> None:
    put_row(w.conn, 1, T0, member=M1)
    sent: list[Outbound] = []
    tick(w.conn, T0 + 1800, "cli", "local", sent.append)
    assert texts(sent) == [NUDGE]


# B26: the quiet night moves a nudge to the morning (winter, 15./16.01.2027)


def test_b26a_before_the_night_a_nudge_comes_after_thirty_minutes(w: World) -> None:
    put_row(w.conn, 1, 1_800_046_800)  # 22:00
    assert run(w, 1_800_048_599)[1] == []  # 22:29:59
    assert texts(run(w, 1_800_048_600)[1]) == [NUDGE]  # 22:30:00


def test_b26b_a_nudge_that_falls_into_the_night_comes_at_six(w: World) -> None:
    put_row(w.conn, 1, 1_800_048_600)  # 22:30
    assert run(w, 1_800_050_399)[1] == []  # 22:59:59, age 1799
    assert run(w, 1_800_050_400)[1] == []  # 23:00:00, age 1800 but quiet
    assert run(w, 1_800_075_599)[1] == []  # 05:59:59
    assert texts(run(w, 1_800_075_600)[1]) == [NUDGE]  # 06:00:00, age 27000
    assert run(w, 1_800_075_630)[1] == []
    assert nudges(w) == [(1, 1_800_075_600)]


def test_b26c_a_reminder_sent_at_half_past_five_is_nudged_at_six(w: World) -> None:
    put_row(w.conn, 1, 1_800_073_800)  # 05:30
    assert run(w, 1_800_075_599)[1] == []
    assert texts(run(w, 1_800_075_600)[1]) == [NUDGE]


def test_b26_the_quiet_check_runs_once_per_tick_and_decides_the_whole_phase(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    put_row(w.conn, 1, T0)
    calls: list[int] = []
    real = scheduler.in_quiet_hours
    monkeypatch.setattr(scheduler, "in_quiet_hours", lambda at: calls.append(at) or real(at))
    run(w, T0 + 1800)
    assert calls == [T0 + 1800]


# B16: a snooze into the night: the reminder goes out, its nudge waits for the morning


def test_b16_the_copy_goes_out_in_the_night_and_its_nudge_at_six(w: World) -> None:
    put_row(w.conn, 1, 1_800_049_800)  # 22:50
    assert say(w, "später", 1_800_050_100).startswith("Gut, ich erinnere dich am Fr, 15.01.2027 um 23:25 Uhr")
    assert w.reader.execute("SELECT due_at FROM reminder WHERE id = 2").fetchone() == (1_800_051_900,)
    result, sent = run(w, 1_800_051_900)
    assert result == Tick(1, 0)
    assert texts(sent) == [f"Erinnerung: {MUSTER}"]  # E5 holds no reminders (Q2)
    assert run(w, 1_800_075_599)[1] == []
    assert texts(run(w, 1_800_075_600)[1]) == [NUDGE]
    assert nudges(w) == [(2, 1_800_075_600)]  # none for the settled first reminder


# B17: the answer goes to the reminder asked last


def test_b17_a_receipt_after_a_nudge_settles_the_nudged_reminder(w: World) -> None:
    put_row(w.conn, 1, T0)
    put_row(w.conn, 2, T0 + 600, text="Brot Muster")
    _, sent = run(w, T0 + 1800)
    assert texts(sent) == [NUDGE]  # R1 only; R2 is not old enough
    assert say(w, "erledigt", T0 + 1900) == f"Erledigt: „{MUSTER}“. Danke. Noch offen: 1."
    assert w.reader.execute("SELECT reminder_id FROM receipt").fetchall() == [(1,)]


# B27: the pause holds the nudge, it does not cancel it


def test_b27_a_pause_holds_the_nudge_until_it_ends(w: World) -> None:
    put_row(w.conn, 1, T0)
    state.pause(w.conn, M1, T0 + 600)  # ends T0 + 7800
    assert run(w, T0 + 1800)[1] == []
    assert run(w, T0 + 7799)[1] == []
    assert texts(run(w, T0 + 7800)[1]) == [NUDGE]


def test_b27_weiter_releases_the_nudge(w: World) -> None:
    put_row(w.conn, 1, T0)
    state.pause(w.conn, M1, T0 + 600)
    state.resume(w.conn, M1, T0 + 2000)
    assert texts(run(w, T0 + 2030)[1]) == [NUDGE]


def test_b27_a_pause_that_outlasts_the_window_cancels_it(w: World) -> None:
    put_row(w.conn, 1, T0)
    put_row(w.conn, 2, T0, member=M2, text="Brot Muster")
    state.pause(w.conn, M1, T0 + 36100)  # ends T0 + 43300
    _, sent = run(w, T0 + 43200)
    assert texts(sent) == [scheduler.render_nudge("Brot Muster")]  # the other member is not paused (null control)
    assert [m.recipient.id for m in sent] == ["other"]
    assert run(w, T0 + 43301)[1] == []
    assert nudges(w) == [(2, T0 + 43200)]


# B28: the nudge cannot flood


def test_b28a_one_nudge_per_member_per_half_hour_newest_first(w: World) -> None:
    put_row(w.conn, 1, T0, text="Alt Muster")
    put_row(w.conn, 2, T0, text="Neu Muster")
    put_row(w.conn, 3, T0, member=M2, text="Anderes Muster")
    _, sent = run(w, T0 + 1800)
    assert sorted(texts(sent)) == sorted(scheduler.render_nudge(t) for t in ("Neu Muster", "Anderes Muster"))
    assert nudges(w) == [(2, T0 + 1800), (3, T0 + 1800)]
    assert run(w, T0 + 1830)[1] == []
    assert run(w, T0 + 3599)[1] == []
    assert texts(run(w, T0 + 3600)[1]) == [scheduler.render_nudge("Alt Muster")]


def test_b28b_at_most_three_a_day_per_member(w: World) -> None:
    for i in range(1, 5):
        put_row(w.conn, i, T0, text=f"Nr {i}")
    for at in (T0 + 1800, T0 + 3600, T0 + 5400, T0 + 7200, T0 + 43200):
        run(w, at)
    assert [r[0] for r in nudges(w)] == [2, 3, 4]  # newest first: ids 4, 3, 2; never the fourth


def test_b28b_the_day_window_opens_again_after_24_hours(w: World) -> None:
    for i in range(1, 4):
        put_row(w.conn, i, T0, text=f"Nr {i}")
    put_row(w.conn, 4, T0 + 80000, text="Nr 4")
    for at in (T0 + 1800, T0 + 3600, T0 + 5400):
        run(w, at)
    assert len(nudges(w)) == 3
    assert run(w, T0 + 81800)[1] == []  # three nudges in the last 24 hours
    assert texts(run(w, T0 + 89800)[1]) == [scheduler.render_nudge("Nr 4")]  # two of them are older than 24 hours


# B29: the claim checks again


@pytest.mark.parametrize("what", ["receipt", "pause", "other nudge"])
def test_b29_a_change_between_the_selection_and_the_claim_stops_the_nudge(
    w: World, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    put_row(w.conn, 1, T0)
    put_row(w.conn, 2, T0 - 5000, text="Brot Muster")
    other = sqlite3.connect(w.path, autocommit=True)
    selected: list[list[int]] = []

    def act() -> None:
        if what == "receipt":
            other.execute("INSERT INTO receipt (reminder_id, kind, at) VALUES (1, 'done', ?)", (T0 + 1700,))
        elif what == "pause":
            other.execute("UPDATE member_state SET paused_at = ? WHERE member_id = ?", (T0 + 1700, M1))
        else:
            other.execute("INSERT INTO nudge (reminder_id, at) VALUES (2, ?)", (T0 + 1700,))

    real = scheduler._nudge_rows

    def wrapped(*args: object) -> list[int]:
        rows = real(*args)  # type: ignore[arg-type]
        selected.append(rows)
        act()
        return rows

    monkeypatch.setattr(scheduler, "_nudge_rows", wrapped)
    _, sent = run(w, T0 + 1800)
    other.close()
    assert selected == [[1, 2]]  # both were selected before the change
    assert sent == [] if what != "receipt" else texts(sent) == [scheduler.render_nudge("Brot Muster")]
    assert nudges(w) == ([(2, T0 + 1700)] if what == "other nudge" else [(2, T0 + 1800)] if what == "receipt" else [])


def test_b29_the_shared_conditions_stand_literally_in_selection_and_claim() -> None:
    for sql in (scheduler._NUDGE_ROWS, scheduler._NUDGE_CLAIM):
        assert sql.count(scheduler._NOT_PAUSED) == 1
        assert sql.count(scheduler.UNRECEIPTED) == 1
        assert sql.count(scheduler._NUDGE_ELIGIBLE) == 1


def test_b29_the_claim_is_one_insert_select_and_a_lost_race_is_skipped(w: World) -> None:
    put_row(w.conn, 1, T0)
    assert scheduler._claim_nudge(w.conn, 1, T0 + 1800) is True
    assert scheduler._claim_nudge(w.conn, 1, T0 + 1800) is False
    assert nudges(w) == [(1, T0 + 1800)]


# B30: a failing send gives the claim back


def test_b30_a_failed_send_keeps_the_claim_so_there_is_no_second_try(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    put_row(w.conn, 1, T0)
    put_row(w.conn, 2, T0, member=M2, text="Brot Muster")
    calls = {"n": 0}
    sent: list[Outbound] = []

    def flaky(msg: Outbound) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("Zahnarzt local 7351")
        sent.append(msg)

    result, _ = run(w, T0 + 1800, flaky)
    assert result == Tick(0, 0)  # nudges are not counted as reminders
    assert len(sent) == 1  # the failure did not stop the other row
    assert [r[0] for r in nudges(w)] == [1, 2]  # at most once, like after a crash (R-1b-3): the claim stays
    for at in (T0 + 1830, T0 + 3600, T0 + 20000):
        assert run(w, at, flaky)[1] == []
    assert calls["n"] == 2  # no further attempt in any later tick
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == ["nudge send failed: RuntimeError"]  # exactly one line


def test_b30_after_a_failed_send_the_reminder_can_still_be_settled(w: World) -> None:
    put_row(w.conn, 1, T0)

    def boom(_msg: Outbound) -> None:
        raise RuntimeError("x")

    run(w, T0 + 1800, boom)
    assert say(w, "erledigt", T0 + 1900) == f"Erledigt: „{MUSTER}“. Danke."
    assert w.reader.execute("SELECT reminder_id, kind FROM receipt").fetchall() == [(1, "done")]


def test_b30_a_broken_pipe_propagates_and_the_claim_stays(w: World) -> None:
    put_row(w.conn, 1, T0)

    def pipe(_msg: Outbound) -> None:
        raise BrokenPipeError

    with pytest.raises(BrokenPipeError):
        run(w, T0 + 1800, pipe)
    assert nudges(w) == [(1, T0 + 1800)]
    assert run(w, T0 + 1801)[1] == []


def test_n11_a_member_deactivated_after_the_claim_gets_nothing(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    put_row(w.conn, 1, T0)
    real = scheduler._claim_nudge

    def claim_then_deactivate(conn: sqlite3.Connection, reminder_id: int, now: int) -> bool:
        got = real(conn, reminder_id, now)
        conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
        return got

    monkeypatch.setattr(scheduler, "_claim_nudge", claim_then_deactivate)
    _, sent = run(w, T0 + 1800)
    assert sent == []
    assert nudges(w) == [(1, T0 + 1800)]  # the claim stays: no nudge for a member who is gone


class RefusingConnection:
    def execute(self, *_args: object) -> object:
        raise sqlite3.IntegrityError("UNIQUE constraint failed")


def test_n12_an_integrity_error_on_the_claim_counts_as_skipped() -> None:
    assert scheduler._claim_nudge(RefusingConnection(), 1, T0) is False  # type: ignore[arg-type]


def test_n12_other_database_errors_are_not_swallowed() -> None:
    class Locked:
        def execute(self, *_args: object) -> object:
            raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        scheduler._claim_nudge(Locked(), 1, T0)  # type: ignore[arg-type]


def test_n10_the_day_limit_counts_each_member_alone(w: World) -> None:
    for i in range(1, 4):
        put_row(w.conn, i, T0, text=f"Nr {i}")
    put_row(w.conn, 4, T0 + 6000, member=M2, text="Brot Muster")
    for at in (T0 + 1800, T0 + 3600, T0 + 5400):
        run(w, at)
    assert [r[0] for r in nudges(w)] == [1, 2, 3]  # M1 is at the limit
    _, sent = run(w, T0 + 7800)
    assert [(m.recipient.id, m.text) for m in sent] == [("other", scheduler.render_nudge("Brot Muster"))]


def test_b30_a_failure_is_logged_by_class_only(w: World, caplog: pytest.LogCaptureFixture) -> None:
    put_row(w.conn, 1, T0)

    def boom(_msg: Outbound) -> None:
        raise RuntimeError("Zahnarzt local 7351")

    run(w, T0 + 1800, boom)
    assert [r.getMessage() for r in caplog.records if r.name == "moss.scheduler"] == ["nudge send failed: RuntimeError"]


def test_b30_the_log_counts_nudges_without_naming_anything(w: World, caplog: pytest.LogCaptureFixture) -> None:
    put_row(w.conn, 1, T0)
    run(w, T0 + 1800)
    assert [r.getMessage() for r in caplog.records if r.name == "moss.scheduler"] == ["nudges sent: 1"]


# B31: reminders first


def test_b31_reminders_go_out_before_nudges_and_tick_counts_only_reminders(w: World) -> None:
    put_row(w.conn, 1, T0)
    w.conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at) VALUES (2, ?, 'Brot Muster', ?)", (M1, T0 + 1790)
    )
    result, sent = run(w, T0 + 1800)
    assert result == Tick(1, 0)
    assert texts(sent) == ["Erinnerung: Brot Muster", NUDGE]


# B32: the query plan


def test_b32_the_selection_uses_the_sent_index(w: World) -> None:
    w.conn.executemany(
        "INSERT INTO reminder (member_id, text, due_at, done_at, outcome) VALUES (?, 'x', ?, ?, 'sent')",
        [(M1, i, i) for i in range(1, 20001)],
    )
    w.conn.executemany(
        "INSERT INTO reminder (member_id, text, due_at, done_at, outcome) VALUES (?, 'y', ?, ?, 'member_inactive')",
        [(M1, i, i) for i in range(20001, 21001)],
    )
    params = {
        "now": 30000,
        "after": scheduler.NUDGE_AFTER_SECONDS,
        "awaiting": scheduler.AWAITING_SECONDS,
        "pause": state.PAUSE_SECONDS,
        "gap": scheduler.NUDGE_GAP_SECONDS,
        "max": scheduler.NUDGE_MAX_PER_DAY,
        "channel": "cli",
        "only": None,
    }
    details = [r[3] for r in w.conn.execute("EXPLAIN QUERY PLAN " + scheduler._NUDGE_ROWS, params)]
    assert any("USING INDEX reminder_sent" in d and d.lstrip("|- ").startswith("SEARCH r") for d in details), details
    assert not [d for d in details if d.lstrip("|- ").startswith("SCAN r")], details  # M-3: the main branch only
    assert not [d for d in details if "TEMP B-TREE" in d], details


def test_b32_null_control_without_the_sent_condition_the_plan_scans(w: World) -> None:
    w.conn.executemany(
        "INSERT INTO reminder (member_id, text, due_at, done_at, outcome) VALUES (?, 'x', ?, ?, 'sent')",
        [(M1, i, i) for i in range(1, 20001)],
    )
    params = {
        "now": 30000,
        "after": 1800,
        "awaiting": 43200,
        "pause": state.PAUSE_SECONDS,
        "gap": 1800,
        "max": 3,
        "channel": "cli",
        "only": None,
    }
    sql = scheduler._NUDGE_ROWS.replace("r.outcome = 'sent' AND ", "")
    assert sql != scheduler._NUDGE_ROWS
    details = [r[3] for r in w.conn.execute("EXPLAIN QUERY PLAN " + sql, params)]
    assert [d for d in details if d.lstrip("|- ").startswith("SCAN r")], details


# B37: nothing from a message is ever formatted into the nudge SQL

SQL_WORDS = ("SELECT", "INSERT", "UPDATE", "DELETE", "WHERE")
ALLOWED = {"_OPEN", "_NOT_PAUSED", "_NUDGE_ELIGIBLE", "UNRECEIPTED"}


def sql_fstring_names(source: str) -> list[str]:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.JoinedStr):
            literal = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if any(word in literal for word in SQL_WORDS):
                names += [
                    v.value.id if isinstance(v.value, ast.Name) else "?"
                    for v in node.values
                    if isinstance(v, ast.FormattedValue)
                ]
    return names


def test_b37_the_scheduler_formats_only_its_own_constants_into_sql() -> None:
    names = sql_fstring_names(Path(scheduler.__file__).read_text())
    assert names  # positive control: the real f-strings are seen
    assert set(names) <= ALLOWED
    assert "_NUDGE_ELIGIBLE" in names


def test_b37_null_control_a_planted_value_is_caught() -> None:
    assert sql_fstring_names('q = f"SELECT x WHERE t = {text}"\n') == ["text"]
    assert sql_fstring_names('q = f"INSERT {msg.text}"\n') == ["?"]


def test_b37_a_text_with_sql_characters_is_nudged_unchanged(w: World) -> None:
    text = "Zahnarzt'; DROP TABLE nudge; -- %"
    put_row(w.conn, 1, T0, text=text)
    assert texts(run(w, T0 + 1800)[1]) == [scheduler.render_nudge(text)]
    assert nudges(w) == [(1, T0 + 1800)]


def test_log_guard_sees_a_planted_nudge_log_line(caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("moss.scheduler").info("nudge %s", "Zahnarzt Muster")
    assert len(leaks(caplog)) == 1
    caplog.clear()
