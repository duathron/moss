import logging
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from moss import scheduler
from moss.app import run
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL
from moss.scheduler import ReminderError, Tick, add_reminder, due, render, tick
from moss.store import open_store

NOW = 1_800_000_000  # 2027-01-15T08:00:00Z, 09:00 Berlin
TEXT = "Zahnarzt Muster"
LOCAL = Sender("cli", "local")


def mkdb(tmp_path: Path) -> sqlite3.Connection:
    d = tmp_path / "d"
    d.mkdir(mode=0o700, exist_ok=True)
    conn = open_store(d / "m.db")
    conn.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    return conn


def put(
    conn: sqlite3.Connection,
    rid: int,
    due_at: int,
    *,
    member: int = 7351,
    claimed_at: int | None = None,
    text: str = TEXT,
) -> None:
    conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at, claimed_at) VALUES (?, ?, ?, ?, ?)",
        (rid, member, text, due_at, claimed_at),
    )


def row(conn: sqlite3.Connection, rid: int) -> tuple[int | None, int | None, str | None]:
    return conn.execute("SELECT claimed_at, done_at, outcome FROM reminder WHERE id = ?", (rid,)).fetchone()


class Sink:
    def __init__(self, fail_on: dict[int, BaseException] | None = None) -> None:
        self.sent: list[Outbound] = []
        self.fail_on = fail_on or {}
        self.calls = 0

    def __call__(self, msg: Outbound) -> None:
        self.calls += 1
        if self.calls in self.fail_on:
            raise self.fail_on[self.calls]
        self.sent.append(msg)


def texts(sink: Sink) -> list[str]:
    return [m.text for m in sink.sent]


def run_tick(conn: sqlite3.Connection, now: int, sink: Sink, only: str | None = "local", channel: str = "cli") -> Tick:
    return tick(conn, now, channel, only, sink)


# E4


@pytest.mark.parametrize(
    ("delta", "want"), [(1, "wait"), (0, "now"), (-300, "now"), (-301, "late"), (-299, "now"), (-100000, "late")]
)
def test_e4_due(delta: int, want: str) -> None:
    assert due(NOW + delta, NOW) == want


def test_e4_constants() -> None:
    assert (scheduler.TICK_SECONDS, scheduler.LEASE_SECONDS, scheduler.LATE_AFTER_SECONDS) == (30, 120, 300)
    assert (scheduler.MAX_DUE_AT, scheduler.MAX_TEXT) == (253402300799, 500)
    assert str(scheduler.TZ) == "Europe/Berlin"


# E5


def test_e5_render() -> None:
    assert render(TEXT, NOW, "now") == "Erinnerung: Zahnarzt Muster"
    assert render(TEXT, 1774747800, "late") == "Erinnerung (verspätet, fällig 29.03. 03:30): Zahnarzt Muster"
    assert render(TEXT, 1798120800, "late") == "Erinnerung (verspätet, fällig 24.12. 15:00): Zahnarzt Muster"
    with pytest.raises(ValueError):
        render(TEXT, NOW, "wait")


# E6


def test_e6_sends_due_rows_in_order(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 2, NOW - 10, text="zwei")
    put(c, 1, NOW - 10, text="eins")
    put(c, 3, NOW + 1, text="drei")
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(2, 0)
    assert texts(s) == ["Erinnerung: eins", "Erinnerung: zwei"]
    assert [m.recipient for m in s.sent] == [LOCAL, LOCAL]
    assert row(c, 1) == (NOW, NOW, "sent")
    assert row(c, 2) == (NOW, NOW, "sent")
    assert row(c, 3) == (None, None, None)


def test_e6_orders_by_due_at_before_id(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 5, text="spaet")
    put(c, 2, NOW - 20, text="frueh")
    s = Sink()
    run_tick(c, NOW, s)
    assert texts(s) == ["Erinnerung: frueh", "Erinnerung: spaet"]


def test_e6_due_exactly_now_is_sent(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW)
    assert run_tick(c, NOW, Sink()) == Tick(1, 0)


# E7


def test_e7_idempotent(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(1, 0)
    assert run_tick(c, NOW, s) == Tick(0, 0)
    assert run_tick(c, NOW + 10_000, s) == Tick(0, 0)  # nothing is due again; the unanswered reminder is nudged once
    assert texts(s) == [f"Erinnerung: {TEXT}", scheduler.render_nudge(TEXT)]


# E8


def test_e8_inactive_member_is_marked_without_send(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    c.execute("UPDATE member SET active = 0 WHERE id = 7351")
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(1, 0)
    assert s.sent == []
    assert row(c, 1) == (NOW, NOW, "member_inactive")


def test_e8_member_disabled_inside_claim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    real = scheduler._claim

    def disable_then_claim(conn: sqlite3.Connection, rid: int, now: int) -> bool:
        conn.execute("UPDATE member SET active = 0 WHERE id = 7351")
        return real(conn, rid, now)

    monkeypatch.setattr(scheduler, "_claim", disable_then_claim)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(1, 0)
    assert s.sent == []
    assert row(c, 1) == (NOW, NOW, "member_inactive")


# E9, E9b


def test_e9_other_channel_untouched(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'signal', 'local', 'parent')")
    put(c, 1, NOW - 10, member=7352)
    s = Sink()
    assert run_tick(c, NOW, s, only=None) == Tick(0, 0)
    assert s.sent == []
    assert row(c, 1) == (None, None, None)


def test_e9b_only_address_is_served(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'bob', 'parent')")
    put(c, 1, NOW - 10, member=7351, text="fuer local")
    put(c, 2, NOW - 10, member=7352, text="fuer bob")
    s = Sink()
    assert run_tick(c, NOW, s, only="local") == Tick(1, 0)
    assert texts(s) == ["Erinnerung: fuer local"]
    assert row(c, 1) == (NOW, NOW, "sent")
    assert row(c, 2) == (None, None, None)


def test_e9b_no_only_address_serves_the_channel(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'bob', 'parent')")
    put(c, 1, NOW - 10, member=7351)
    put(c, 2, NOW - 10, member=7352)
    s = Sink()
    assert run_tick(c, NOW, s, only=None) == Tick(2, 0)
    assert {m.recipient for m in s.sent} == {LOCAL, Sender("cli", "bob")}


# E10, E10b, E10c, E10d


def test_e10_failing_send_is_retried_after_lease(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10, text="eins")
    put(c, 2, NOW - 10, text="zwei")
    s = Sink(fail_on={1: RuntimeError("SECRET Zahnarzt")})
    assert run_tick(c, NOW, s) == Tick(1, 1)
    assert texts(s) == ["Erinnerung: zwei"]
    assert row(c, 1) == (NOW, None, None)
    assert row(c, 2) == (NOW, NOW, "sent")
    assert [r.getMessage() for r in caplog.records if r.name == "moss.scheduler"] == [
        "reminder send failed: RuntimeError",
        "reminders done: 1",
    ]
    assert run_tick(c, NOW + 119, s) == Tick(0, 0)
    assert texts(s) == ["Erinnerung: zwei"]
    assert run_tick(c, NOW + 120, s) == Tick(1, 0)
    assert texts(s) == ["Erinnerung: zwei", "Erinnerung: eins"]
    assert row(c, 1) == (NOW + 120, NOW + 120, "sent")


def test_e10_all_failing_logs_only_failures_and_no_done_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    s = Sink(fail_on={1: OSError("x")})
    assert run_tick(c, NOW, s) == Tick(0, 1)
    assert [r.getMessage() for r in caplog.records if r.name == "moss.scheduler"] == ["reminder send failed: OSError"]


def test_e10b_claim_in_the_future_is_expired(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10, claimed_at=NOW + 3600)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(1, 0)
    assert len(s.sent) == 1
    assert row(c, 1) == (NOW, NOW, "sent")


@pytest.mark.parametrize(("ahead", "sends"), [(60, 0), (120, 0), (121, 1)])
def test_e10d_live_claim_of_a_later_clock_is_not_stolen(tmp_path: Path, ahead: int, sends: int) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10, claimed_at=NOW + ahead)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(sends, 0)
    assert len(s.sent) == sends


def test_e10c_broken_pipe_propagates(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    put(c, 2, NOW - 10)
    s = Sink(fail_on={1: BrokenPipeError()})
    with pytest.raises(BrokenPipeError):
        run_tick(c, NOW, s)
    assert s.calls == 1
    assert row(c, 1) == (NOW, None, None)
    assert row(c, 2) == (None, None, None)


# E11


def test_e11_crash_after_claim_is_sent_after_lease(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 200, claimed_at=NOW - 120)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(1, 0)
    assert len(s.sent) == 1


def test_e11_live_claim_waits(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 200, claimed_at=NOW - 119)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(0, 0)
    assert s.sent == []


def test_done_row_is_never_sent_again_even_with_old_claim(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 200, claimed_at=NOW - 500)
    c.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = 1", (NOW - 400,))
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(0, 0)
    assert s.sent == []


# E12


def test_e12_lost_claim_race_skips_the_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = mkdb(tmp_path)
    b = open_store(tmp_path / "d" / "m.db")
    put(a, 1, NOW - 10, text="eins")
    put(a, 2, NOW - 10, text="zwei")
    assert scheduler._claim(a, 1, NOW) is True
    monkeypatch.setattr(scheduler, "_due_rows", lambda *args: [1, 2])
    s = Sink()
    assert run_tick(b, NOW, s) == Tick(1, 0)
    assert texts(s) == ["Erinnerung: zwei"]
    assert row(a, 1) == (NOW, None, None)
    assert row(a, 2) == (NOW, NOW, "sent")
    b.close()


def test_claim_returns_false_for_done_and_for_live_claim(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10, claimed_at=NOW - 60)
    put(c, 2, NOW - 10)
    c.execute("UPDATE reminder SET done_at = 1, outcome = 'sent' WHERE id = 2")
    assert scheduler._claim(c, 1, NOW) is False
    assert scheduler._claim(c, 2, NOW) is False
    assert scheduler._claim(c, 3, NOW) is False


# E13, E14


def test_e13_no_batch_limit(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    for i in range(1, 26):
        put(c, i, NOW - 10)
    s = Sink()
    assert run_tick(c, NOW, s) == Tick(25, 0)
    assert len(s.sent) == 25
    assert run_tick(c, NOW, s) == Tick(0, 0)


def test_e14_late_reminder_is_marked(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 400)
    s = Sink()
    run_tick(c, NOW, s)
    assert s.sent[0].text.startswith("Erinnerung (verspätet, fällig ")
    assert s.sent[0].text.endswith("): Zahnarzt Muster")


def test_e14_on_time_reminder_is_not_marked(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 300)
    s = Sink()
    run_tick(c, NOW, s)
    assert texts(s) == ["Erinnerung: Zahnarzt Muster"]


def test_sqlite_errors_propagate(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    c.close()
    with pytest.raises(sqlite3.ProgrammingError):
        run_tick(c, NOW, Sink())


# add_reminder (rows E21/E21b share the rules; direct tests)

AT = datetime(2027, 1, 15, 10, 0, tzinfo=timezone(timedelta(hours=1)))


def test_add_reminder_stores_floor_of_the_instant(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    rid = add_reminder(c, 7351, TEXT, AT)
    assert rid == 1
    assert c.execute("SELECT member_id, text, due_at, claimed_at, done_at, outcome FROM reminder").fetchall() == [
        (7351, TEXT, NOW + 3600, None, None, None)
    ]
    rid2 = add_reminder(c, 7351, TEXT, AT.replace(microsecond=900_000))
    assert c.execute("SELECT due_at FROM reminder WHERE id = ?", (rid2,)).fetchone() == (NOW + 3600,)
    assert rid2 == 2


def test_add_reminder_floors_negative_fractions(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    add_reminder(c, 7351, TEXT, datetime(1970, 1, 1, 0, 0, 0, 500_000, tzinfo=UTC))
    add_reminder(c, 7351, TEXT, datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC))
    assert c.execute("SELECT due_at FROM reminder ORDER BY id").fetchall() == [(0,), (1,)]
    with pytest.raises(ReminderError):
        add_reminder(c, 7351, TEXT, datetime(1969, 12, 31, 23, 59, 59, 500_000, tzinfo=UTC))


def test_add_reminder_accepts_range_ends_and_control(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    add_reminder(c, 7351, "Zahnarzt Muster 15 Uhr", AT)
    add_reminder(c, 7351, "a", datetime(1970, 1, 1, tzinfo=UTC))
    add_reminder(c, 7351, "a" * 500, datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC))
    assert c.execute("SELECT count(*) FROM reminder").fetchone() == (3,)
    assert c.execute("SELECT max(due_at) FROM reminder").fetchone() == (253402300799,)


def _bad_cases() -> list[tuple[str, dict[str, object]]]:
    utc = UTC
    return [
        ("naive", {"at": datetime(2027, 1, 15, 10, 0)}),
        ("before-epoch", {"at": datetime(1969, 12, 31, 23, 59, tzinfo=utc)}),
        ("year-1", {"at": datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))}),
        ("above-max-fraction", {"at": datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=utc)}),
        ("above-max-offset", {"at": datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-1)))}),
        ("member-unknown", {"member_id": 9999}),
        ("member-huge", {"member_id": 99999999999999999999}),
        ("member-zero", {"member_id": 0}),
        ("member-negative", {"member_id": -1}),
        ("member-above-int64", {"member_id": 2**63}),
        ("text-empty", {"text": ""}),
        ("text-501", {"text": "a" * 501}),
        ("bell", {"text": "a\x07b"}),
        ("lead-space", {"text": " a"}),
        ("trail-space", {"text": "a "}),
        ("nbsp", {"text": "a b"}),
        ("ideographic-space", {"text": "a　b"}),
        ("line-sep", {"text": "a b"}),
        ("para-sep", {"text": "a b"}),
        ("rlo", {"text": "a‮b"}),
        ("newline", {"text": "a\nb"}),
        ("tab", {"text": "a\tb"}),
        ("surrogate", {"text": "a\ud800b"}),
        ("private-use", {"text": "ab"}),
        ("unassigned", {"text": "a͸b"}),
        ("format-zwsp", {"text": "a​b"}),
    ]


@pytest.mark.parametrize(("name", "over"), _bad_cases(), ids=[n for n, _ in _bad_cases()])
def test_add_reminder_refuses(tmp_path: Path, name: str, over: dict[str, object]) -> None:
    c = mkdb(tmp_path)
    args: dict[str, object] = {"member_id": 7351, "text": TEXT, "at": AT} | over
    with pytest.raises(ReminderError) as info:
        add_reminder(c, **args)  # type: ignore[arg-type]
    assert str(info.value) == "reminder invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    assert c.execute("SELECT count(*) FROM reminder").fetchone() == (0,)


# one character of every Unicode category a text may contain: only C*, Zl, Zp and Zs other than U+0020 are refused
ACCEPTED_BY_CATEGORY = {
    "Lu": "A", "Ll": "a", "Lt": "\u01c5", "Lm": "\u02b0", "Lo": "\u4e2d",
    "Mn": "\u0301", "Mc": "\u0903", "Me": "\u20dd",
    "Nd": "7", "Nl": "\u2160", "No": "\u00b2",
    "Pc": "_", "Pd": "-", "Ps": "(", "Pe": ")", "Pi": "\u00ab", "Pf": "\u00bb", "Po": "!",
    "Sm": "+", "Sc": "$", "Sk": "^", "So": "\u00a9",
    "Zs": " ",
}  # fmt: skip


def test_accepted_characters_cover_every_allowed_category() -> None:
    import unicodedata

    assert {unicodedata.category(c) for c in ACCEPTED_BY_CATEGORY.values()} == set(ACCEPTED_BY_CATEGORY)
    all_cats = {unicodedata.category(chr(i)) for i in range(0x110000)}
    assert all_cats - set(ACCEPTED_BY_CATEGORY) == {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}


@pytest.mark.parametrize("cat", sorted(ACCEPTED_BY_CATEGORY))
def test_add_reminder_accepts_every_non_control_category(tmp_path: Path, cat: str) -> None:
    c = mkdb(tmp_path)
    text = "a" + ACCEPTED_BY_CATEGORY[cat] + "b"
    add_reminder(c, 7351, text, AT)
    assert c.execute("SELECT text FROM reminder").fetchone() == (text,)


@pytest.mark.parametrize("cat", ["Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"])
def test_add_reminder_refuses_every_special_category(tmp_path: Path, cat: str) -> None:
    import unicodedata

    chars = [chr(i) for i in range(0x110000) if unicodedata.category(chr(i)) == cat]
    c = mkdb(tmp_path)
    for ch in (chars[0], chars[-1]):
        with pytest.raises(ReminderError):
            add_reminder(c, 7351, "a" + ch + "b", AT)


def test_add_reminder_refuses_every_space_separator_but_the_plain_one(tmp_path: Path) -> None:
    import unicodedata

    c = mkdb(tmp_path)
    spaces = [chr(i) for i in range(0x110000) if unicodedata.category(chr(i)) == "Zs" and chr(i) != " "]
    assert len(spaces) >= 6
    for ch in spaces:
        with pytest.raises(ReminderError):
            add_reminder(c, 7351, "a" + ch + "b", AT)


def test_add_reminder_refuses_disabled_member(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.execute("UPDATE member SET active = 0 WHERE id = 7351")
    with pytest.raises(ReminderError):
        add_reminder(c, 7351, TEXT, AT)
    assert c.execute("SELECT count(*) FROM reminder").fetchone() == (0,)


def test_add_reminder_maps_integrity_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = mkdb(tmp_path)
    monkeypatch.setattr("moss.visible.MAX_TEXT", 1000)  # the Python check lets it through, the CHECK refuses it
    with pytest.raises(ReminderError) as info:
        add_reminder(c, 7351, "a" * 501, AT)
    assert str(info.value) == "reminder invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_add_reminder_text_limit_follows_constant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c = mkdb(tmp_path)
    monkeypatch.setattr("moss.visible.MAX_TEXT", 3)
    add_reminder(c, 7351, "abc", AT)
    with pytest.raises(ReminderError):
        add_reminder(c, 7351, "abcd", AT)


def test_add_reminder_message_is_fixed() -> None:
    assert str(ReminderError()) == "reminder invalid"


# --- row E20: nothing about a reminder reaches a log record ---

FORBIDDEN = ("Zahnarzt", "local", "bob", "7351", "7352", "SECRET")
ALLOWED = re.compile(
    r"reminder send failed: [A-Za-z]+|reminders done: \d+|tick failed: [A-Za-z]+|scheduler unavailable, stopping"
    r"|audit failed: [A-Za-z]+|audit unavailable, stopping|gate failed: [A-Za-z]+|handler failed: [A-Za-z]+"
    r"|dropped message from unlisted sender|dropped over-long line"
)


def offending(caplog: pytest.LogCaptureFixture) -> list[str]:
    bad = []
    for r in caplog.records:
        text = r.getMessage() + repr(r.args) + str(r.exc_info) + str(r.exc_text)
        if any(f in text for f in FORBIDDEN) or not ALLOWED.fullmatch(r.getMessage()):
            bad.append(r.getMessage())
    return bad


class Chan:
    def __init__(self, n: int) -> None:
        self.n = n

    def receive(self) -> Iterator[Inbound]:
        for _ in range(self.n):
            yield Inbound(CLI_LOCAL, "Hilfe")

    def send(self, msg: Outbound) -> None: ...


def test_e20_no_log_record_carries_reminder_data(tmp_path, caplog: pytest.LogCaptureFixture) -> None:  # type: ignore[no-untyped-def]
    caplog.set_level(logging.DEBUG)
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'bob', 'parent')")
    for i in range(1, 6):
        put(c, i, NOW - 400)
    put(c, 6, NOW - 10, member=7352)
    c.execute("UPDATE member SET active = 0 WHERE id = 7352")
    tick(c, NOW, "cli", "local", Sink(fail_on={1: RuntimeError("SECRET Zahnarzt local 7351")}))
    tick(c, NOW + 120, "cli", "local", Sink())
    tick(c, NOW + 130, "cli", None, Sink(fail_on={1: OSError("SECRET")}))
    boom = {1: OSError("SECRET Zahnarzt"), 2: OSError("SECRET"), 3: OSError("SECRET")}
    calls = [0]

    def bad_tick() -> None:
        calls[0] += 1
        if calls[0] in boom:
            raise boom[calls[0]]

    run(
        Chan(2),
        member_for=lambda s: None,
        audit=lambda e, m: (_ for _ in ()).throw(OSError("SECRET")),
        tick=bad_tick,
        interval=0.0,
        respond=lambda m, msg: [],
    )
    assert caplog.records, "the scenario must log something, else the check is vacuous"
    assert any(r.name == "moss.scheduler" for r in caplog.records)
    assert any(r.name == "moss.app" and r.getMessage().startswith("tick failed") for r in caplog.records)
    assert offending(caplog) == []


def test_e20_null_control_a_planted_log_call_is_caught(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("moss.scheduler").info("reminder %s due", "Zahnarzt Muster")
    assert offending(caplog) == ["reminder Zahnarzt Muster due"]


@pytest.mark.parametrize("planted", ["reminder 1 sent", "to local", "member 7351 done"])
def test_e20_null_control_ids_addresses_and_members_are_caught(caplog: pytest.LogCaptureFixture, planted: str) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("moss.scheduler").info(planted)
    assert offending(caplog) == [planted]


def test_scheduler_module_logs_under_its_own_name() -> None:
    assert scheduler.log.name == "moss.scheduler"


def test_exit_6_does_not_crash_the_interpreter_while_the_reader_blocks_on_stdin() -> None:
    code = (
        "import sys\n"
        "from moss.app import run\n"
        "from moss.channels.cli import CliChannel\n"
        "n = [0]\n"
        "def tick():\n"
        "    n[0] += 1\n"
        "    if n[0] > 1:\n"
        "        raise OSError('x')\n"
        "sys.exit(run(CliChannel(), member_for=lambda s: None, audit=lambda e, m: None, tick=tick, interval=0.01, "
        "respond=lambda m, msg: []))\n"
    )
    p = subprocess.Popen(  # noqa: S603 - our own interpreter and a constant script
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        p.wait(timeout=20)  # stdin stays open: the reader thread is blocked in readline
        assert p.stderr is not None
        err = p.stderr.read()
    finally:
        if p.stdin is not None and not p.stdin.closed:
            p.stdin.close()
        p.kill()
    assert p.returncode == 6
    assert b"Fatal" not in err
    assert err.count(b"tick failed: OSError") == 3
    assert b"scheduler unavailable, stopping" in err


# --- boundaries found by the sweep ---


def test_due_rows_lists_only_open_due_rows_of_the_channel(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)  # open
    put(c, 2, NOW - 10, claimed_at=NOW - 120)  # expired claim
    put(c, 3, NOW - 10, claimed_at=NOW - 119)  # live claim
    put(c, 4, NOW - 10, claimed_at=NOW + 121)  # claim in the future
    put(c, 5, NOW - 10, claimed_at=NOW + 120)  # live claim of a later clock
    put(c, 6, NOW + 1)  # not due
    put(c, 7, NOW - 10)
    c.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = 7", (NOW - 5,))  # done
    assert scheduler._due_rows(c, NOW, "cli", None) == [1, 2, 4]
    assert scheduler._due_rows(c, NOW, "cli", "local") == [1, 2, 4]
    assert scheduler._due_rows(c, NOW, "cli", "bob") == []
    assert scheduler._due_rows(c, NOW, "signal", None) == []


def test_due_rows_are_in_due_order_then_id_order(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    for rid, due_at in [(1, NOW - 30), (2, NOW - 10), (3, NOW - 20), (4, NOW - 10), (5, NOW - 30)]:
        put(c, rid, due_at)
    assert scheduler._due_rows(c, NOW, "cli", None) == [1, 5, 3, 2, 4]


def test_due_rows_order_is_served_by_the_partial_index(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    plan = " ".join(
        str(r[3])
        for r in c.execute(
            "EXPLAIN QUERY PLAN " + scheduler._DUE_ROWS,
            {"now": NOW, "lease": 120, "pause": 7200, "channel": "cli", "only": None},
        )
    )
    assert "reminder_open" in plan
    assert "TEMP B-TREE" not in plan


def test_add_reminder_accepts_the_largest_member_id(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    for mid in (2**62 + 5, 2**63 - 1):
        c.execute("INSERT INTO member (id, channel, address, role) VALUES (?, 'signal', ?, 'parent')", (mid, str(mid)))
        rid = add_reminder(c, mid, TEXT, AT)
        assert c.execute("SELECT member_id FROM reminder WHERE id = ?", (rid,)).fetchone() == (mid,)


def test_add_reminder_does_not_hide_other_database_errors(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.close()
    with pytest.raises(sqlite3.ProgrammingError):
        add_reminder(c, 7351, TEXT, AT)


def test_add_reminder_does_not_hide_a_locked_database(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    other = open_store(tmp_path / "d" / "m.db")
    other.execute("BEGIN IMMEDIATE")
    c.execute("PRAGMA busy_timeout = 0")
    try:
        with pytest.raises(sqlite3.OperationalError):
            add_reminder(c, 7351, TEXT, AT)
    finally:
        other.execute("ROLLBACK")
        other.close()


@pytest.mark.parametrize("exc", [OverflowError, ValueError, OSError])
def test_add_reminder_maps_a_failing_timestamp(tmp_path: Path, exc: type[Exception]) -> None:
    class Bad(datetime):
        def timestamp(self) -> float:
            raise exc("SECRET")

    c = mkdb(tmp_path)
    bad = Bad(2027, 1, 15, 10, 0, tzinfo=UTC)
    with pytest.raises(ReminderError) as info:
        add_reminder(c, 7351, TEXT, bad)
    assert str(info.value) == "reminder invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    assert c.execute("SELECT count(*) FROM reminder").fetchone() == (0,)


def test_reminder_error_is_a_plain_exception() -> None:
    assert ReminderError.__mro__[1] is Exception


@pytest.mark.parametrize("mid", [0, -5])
def test_add_reminder_refuses_member_ids_below_one_even_if_such_a_row_exists(tmp_path: Path, mid: int) -> None:
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (?, 'signal', 'x', 'parent')", (mid,))
    with pytest.raises(ReminderError):
        add_reminder(c, mid, TEXT, AT)
    assert c.execute("SELECT count(*) FROM reminder").fetchone() == (0,)


def test_e8_an_inactive_member_does_not_stop_the_other_rows(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    c.execute("INSERT INTO member (id, channel, address, role, active) VALUES (7352, 'cli', 'bob', 'parent', 0)")
    put(c, 1, NOW - 20, member=7352)
    put(c, 2, NOW - 10, text="zwei")
    s = Sink()
    assert run_tick(c, NOW, s, only=None) == Tick(2, 0)
    assert texts(s) == ["Erinnerung: zwei"]
    assert row(c, 1) == (NOW, NOW, "member_inactive")
    assert row(c, 2) == (NOW, NOW, "sent")


def test_e14_late_text_names_the_due_time_not_the_send_time(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 400)  # 08:53:20 Berlin
    s = Sink()
    run_tick(c, NOW, s)
    assert texts(s) == ["Erinnerung (verspätet, fällig 15.01. 08:53): Zahnarzt Muster"]


def test_render_uses_berlin_time_whatever_the_machine_zone_is(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        assert render(TEXT, 1774747800, "late") == "Erinnerung (verspätet, fällig 29.03. 03:30): Zahnarzt Muster"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_keyboard_interrupt_in_send_is_not_swallowed(tmp_path: Path) -> None:
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    put(c, 2, NOW - 10)
    s = Sink(fail_on={1: KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        run_tick(c, NOW, s)
    assert s.calls == 1
    assert row(c, 1) == (NOW, None, None)


def test_send_failure_is_logged_as_warning_and_done_as_info(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    c = mkdb(tmp_path)
    put(c, 1, NOW - 10)
    put(c, 2, NOW - 10)
    run_tick(c, NOW, Sink(fail_on={1: RuntimeError("x")}))
    assert [(r.levelno, r.getMessage()) for r in caplog.records if r.name == "moss.scheduler"] == [
        (logging.WARNING, "reminder send failed: RuntimeError"),
        (logging.INFO, "reminders done: 1"),
    ]
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)


def test_text_ok_is_public_and_keeps_the_rules() -> None:
    assert not hasattr(scheduler, "_text_ok")
    assert scheduler.text_ok("Zahnarzt Muster") is True
    assert scheduler.text_ok("x" * scheduler.MAX_TEXT) is True
    assert scheduler.text_ok("x" * (scheduler.MAX_TEXT + 1)) is False
    assert scheduler.text_ok("") is False
    assert scheduler.text_ok(" x") is False
    assert scheduler.text_ok("x ") is False
    assert scheduler.text_ok("a\u202eb") is False
    assert scheduler.text_ok("a\u200bb") is False
    assert scheduler.text_ok("a\u00a0b") is False
    assert scheduler.text_ok("a\u2028b") is False
    assert scheduler.text_ok("a\u2029b") is False
    assert scheduler.text_ok("a\x00b") is False
    assert scheduler.text_ok("a b") is True
