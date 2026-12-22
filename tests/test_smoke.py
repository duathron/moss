import argparse
import ast
import io
import json
import os
import re
import select
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from release_world import valid_artifact, write_artifact

from moss import __main__ as entry
from moss import store
from moss.__main__ import build_parser
from moss.audit import record
from moss.auth import Member, member_for
from moss.channel import Inbound, Sender
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT
from moss.scheduler import TZ
from moss.store import MIGRATIONS

USAGE = (
    b"usage: moss [-h] --channel {cli} --db DB [--llm {off,ollama}] [--llm-url LLM_URL] [--llm-release LLM_RELEASE]\n"
)


def env(**extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    base["PYTHONIOENCODING"] = "utf-8"
    base["COLUMNS"] = "200"  # argparse wraps its usage line at the terminal width: pin it
    base.update(extra)
    return base


def run_moss(args: list[str], data: bytes = b"", **extra: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss", *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(**extra),
        check=False,
    )


def run_admin(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss.admin", *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(),
        check=False,
    )


def db_path(tmp_path: Path) -> Path:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    return d / "m.db"


def enrolled(tmp_path: Path) -> str:
    """A real store with the CLI user `local` enrolled, made through the real admin entry."""
    p = db_path(tmp_path)
    r = run_admin(["--db", str(p), "add-member", "--channel", "cli", "--role", "parent"], b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1\n", b"")
    return str(p)


HELP = HELP_TEXT.encode() + b"\n"
UNKNOWN = UNKNOWN_TEXT.encode() + b"\n"
FIRST_CONTACT = "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch. Ich speichere nichts ohne deine Bestätigung.\n"
KI_NOTICE = (
    "Ich verstehe deine Sätze mit einem Sprachmodell auf unserem Heimrechner. "
    "Gespeichert wird nur, was du mit ja bestätigst.\n"
)
FIRST_CONTACT_LLM = FIRST_CONTACT + KI_NOTICE  # the greeting when the model is on


def test_h5_invalid_utf8_input(tmp_path: Path) -> None:
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], b"\xff\n")
    assert (p.returncode, p.stdout, p.stderr) == (0, FIRST_CONTACT.encode() + UNKNOWN, b"")  # the first message


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ([], b"moss: error: the following arguments are required: --channel, --db\n"),
        (
            ["--channel", "telegram"],
            b"moss: error: argument --channel: invalid choice: 'telegram' (choose from 'cli')\n",
        ),
        (["--channel", "x"], b"moss: error: argument --channel: invalid choice: 'x' (choose from 'cli')\n"),
        (["--channel", "cli", "extra"], b"moss: error: the following arguments are required: --db\n"),
    ],
)
def test_h10_bad_args(args: list[str], error: bytes) -> None:
    p = run_moss(args)
    assert (p.returncode, p.stdout, p.stderr) == (2, b"", USAGE + error)


def test_h11_channel_choices_pinned() -> None:
    actions = [a for a in build_parser()._actions if a.dest == "channel"]
    assert len(actions) == 1
    assert list(actions[0].choices) == ["cli"]
    assert actions[0].required is True
    assert isinstance(actions[0], argparse._StoreAction)


@pytest.mark.parametrize(
    ("data", "out"),
    [
        (b"Hilfe\n", HELP),
        (b"xyz\n", FIRST_CONTACT.encode() + UNKNOWN),
        (b"Hilfe\nxyz\n", HELP + UNKNOWN),
        (b"", b""),
    ],
)
def test_h13_end_to_end(tmp_path: Path, data: bytes, out: bytes) -> None:
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], data)
    assert (p.returncode, p.stdout, p.stderr) == (0, out, b"")


def test_h15_ascii_stdout_replaced(tmp_path: Path) -> None:
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], b"Hilfe\n", PYTHONIOENCODING="ascii")
    assert (p.returncode, p.stdout, p.stderr) == (0, HELP_TEXT.encode("ascii", errors="replace") + b"\n", b"")
    assert b"?" in p.stdout


def test_h14_broken_pipe(tmp_path: Path) -> None:
    p = subprocess.Popen(
        [sys.executable, "-m", "moss", "--channel", "cli", "--db", enrolled(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env(),
        start_new_session=True,
    )
    try:
        assert p.stdout is not None
        p.stdout.close()
        p.stdout = None
        _, err = p.communicate(b"Hilfe\n" * 5, timeout=30)
        assert (p.returncode, err) == (1, b"")
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait(timeout=10)


def test_s12_db_start(tmp_path: Path) -> None:
    p = Path(enrolled(tmp_path))
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, HELP, b"")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    c = sqlite3.connect(p)
    assert c.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
    c.close()


def test_a15_enroll_then_ask_leaves_one_audit_row(tmp_path: Path) -> None:
    p = Path(enrolled(tmp_path))
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout) == (0, HELP)
    c = sqlite3.connect(p)
    rows = c.execute("SELECT at, event, member_id FROM audit").fetchall()
    assert [(e, m) for _, e, m in rows] == [("accepted", 1)]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", rows[0][0])
    assert c.execute("SELECT count(*) FROM audit_drop").fetchone() == (0,)
    c.close()


def test_a16_null_control_no_active_member(tmp_path: Path) -> None:
    p = Path(enrolled(tmp_path))
    r = run_admin(["--db", str(p), "disable-member", "--id", "1"])
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1 disabled\n", b"")
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout) == (0, b"")
    c = sqlite3.connect(p)
    assert c.execute("SELECT count(*) FROM audit").fetchone() == (0,)
    assert c.execute("SELECT event, n FROM audit_drop").fetchall() == [("dropped_unlisted", 1)]
    c.close()


def test_a17_db_is_required() -> None:
    r = run_moss(["--channel", "cli"])
    assert r.returncode == 2
    assert r.stderr.splitlines()[-1] == b"moss: error: the following arguments are required: --db"


def test_a17_missing_db_is_not_created(tmp_path: Path) -> None:
    p = db_path(tmp_path)
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss: database missing\n")
    assert list(p.parent.iterdir()) == []


def test_s13_db_too_open(tmp_path: Path) -> None:
    p = db_path(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o644)
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss: database file permissions too open\n")


class FakeConn:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def close(self) -> None:
        self.log.append("close")


def stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))


def test_s14_connection_closed_after_run(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: (log.append(f"open {path} {kw}"), FakeConn(log))[1])
    monkeypatch.setattr(entry, "run", lambda *a, **k: (log.append("run"), 0)[1])
    stdio(monkeypatch)
    assert entry.main() == 0
    assert log == ["open x.db {'create': False}", "run", "close"]


def test_s14_connection_closed_when_run_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []

    def boom(*a: object, **k: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: FakeConn(log))
    monkeypatch.setattr(entry, "run", boom)
    stdio(monkeypatch)
    with pytest.raises(RuntimeError, match="boom"):
        entry.main()
    assert log == ["close"]


def test_run_gets_member_for_and_record_bound_to_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}
    conn = FakeConn([])
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(entry, "run", lambda ch, **k: (seen.update(k), 0)[1])
    stdio(monkeypatch)
    assert entry.main() == 0
    assert sorted(seen) == ["audit", "interval", "member_for", "respond", "tick"]
    assert (seen["member_for"].func, seen["member_for"].args) == (member_for, (conn,))  # type: ignore[attr-defined]
    assert (seen["audit"].func, seen["audit"].args) == (record, (conn,))  # type: ignore[attr-defined]


@pytest.mark.parametrize("rc", [0, 5])
def test_main_returns_run_rc_and_closes(monkeypatch: pytest.MonkeyPatch, rc: int) -> None:
    log: list[str] = []
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: FakeConn(log))
    monkeypatch.setattr(entry, "run", lambda *a, **k: rc)
    stdio(monkeypatch)
    assert entry.main() == rc
    assert log == ["close"]


def test_db_option_pinned() -> None:
    actions = [a for a in build_parser()._actions if a.dest == "db"]
    assert len(actions) == 1
    assert actions[0].required is True
    assert actions[0].default is None
    assert actions[0].option_strings == ["--db"]


def test_unexpected_error_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(path: object, **kw: object) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", broken)
    with pytest.raises(RuntimeError, match="unexpected"):
        entry.main()


def test_run_gets_a_tick_bound_to_the_cli_channel_and_the_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}
    chans: list[object] = []
    conn = FakeConn([])
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(entry, "run", lambda ch, **k: (chans.append(ch), seen.update(k), 0)[2])
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(entry.scheduler, "tick", lambda *a: calls.append(a) or "result")
    monkeypatch.setattr(entry.time, "time", lambda: 1_800_000_000.9)
    stdio(monkeypatch)
    assert entry.main() == 0
    assert seen["interval"] == 30
    assert seen["tick"]() == "result"  # type: ignore[operator]
    assert len(calls) == 1
    got_conn, now, channel, only, send = calls[0]
    assert (got_conn, now, channel, only) == (conn, 1_800_000_000, "cli", "local")
    assert send == chans[0].send  # type: ignore[attr-defined]
    assert type(now) is int


def reminder_row(path: str) -> tuple[object, ...]:
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT done_at, outcome FROM reminder").fetchone()
    finally:
        c.close()


def add_reminder_cli(path: str, at: str) -> None:
    r = run_admin(["--db", path, "add-reminder", "--member", "1", "--at", at], b"Zahnarzt Muster\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"reminder 1\n", b"")


def iso(offset_seconds: int) -> str:
    return datetime.fromtimestamp(int(time.time()) + offset_seconds, UTC).isoformat(timespec="seconds")


def test_e22_smoke_late_reminder_is_sent_at_start_then_the_message_is_answered(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-3600))
    r = run_moss(["--channel", "cli", "--db", p], b"Hilfe\n")
    assert (r.returncode, r.stderr) == (0, b"")
    lines = r.stdout.decode().split("\n")
    assert lines[0].startswith("Erinnerung (verspätet, fällig ")
    assert lines[0].endswith("): Zahnarzt Muster")
    assert "\n".join(lines[1:]) == HELP_TEXT + "\n"
    done_at, outcome = reminder_row(p)
    assert outcome == "sent"
    assert isinstance(done_at, int)


def test_e22b_null_control_future_reminder_is_not_sent(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(3600))
    r = run_moss(["--channel", "cli", "--db", p], b"Hilfe\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, HELP, b"")
    assert reminder_row(p) == (None, None)


def test_e22_the_reminder_is_sent_once_over_two_starts(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-3600))
    assert run_moss(["--channel", "cli", "--db", p], b"").stdout.startswith("Erinnerung (verspätet".encode())
    r = run_moss(["--channel", "cli", "--db", p], b"Hilfe\n")
    assert (r.returncode, r.stdout) == (0, HELP)


def test_c18_main_binds_respond_to_chat_with_the_connection_and_an_aware_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}
    conn = FakeConn([])
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(entry, "run", lambda ch, **k: (seen.update(k), 0)[1])
    calls: list[tuple[object, ...]] = []
    engines: list[object] = []
    monkeypatch.setattr(entry.chat, "respond", lambda *a, engine: (calls.append(a), engines.append(engine), "reply")[2])
    stdio(monkeypatch)
    assert entry.main() == 0
    msg = Inbound(Sender("cli", "local"), "ja")
    assert seen["respond"](Member(7351, "parent"), msg) == "reply"  # type: ignore[operator]
    assert len(calls) == 1
    assert engines == [None]  # `--llm off` (the default): no engine
    got_conn, member_id, got_msg, now = calls[0]
    assert (got_conn, member_id, got_msg) == (conn, 7351, msg)
    assert isinstance(now, datetime)
    assert now.tzinfo is TZ
    assert abs(now.timestamp() - time.time()) < 5


def test_c18_main_hands_an_engine_to_respond_only_with_ollama(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}
    engines: list[object] = []
    artifact = write_artifact(tmp_path)  # a valid release: the real check runs here
    monkeypatch.setattr(
        sys,
        "argv",
        ["moss", "--channel", "cli", "--db", "x.db", "--llm", "ollama", "--llm-url", "http://127.0.0.1:18999"]
        + ["--llm-release", str(artifact)],
    )
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: FakeConn([]))
    monkeypatch.setattr(entry, "run", lambda ch, **k: (seen.update(k), 0)[1])
    monkeypatch.setattr(entry.chat, "respond", lambda *a, engine: engines.append(engine) or [])
    stdio(monkeypatch)
    assert entry.main() == 0
    seen["respond"](Member(7351, "parent"), Inbound(Sender("cli", "local"), "ja"))  # type: ignore[operator]
    assert len(engines) == 1
    assert engines[0] is not None


def ask_and_answer(tmp_path: Path, answer: bytes) -> tuple[subprocess.CompletedProcess[bytes], list[tuple[str]]]:
    p = enrolled(tmp_path)
    r = run_moss(["--channel", "cli", "--db", p], b"Erinnere mich morgen um 15 Uhr an den Zahnarzt\n" + answer)
    c = sqlite3.connect(p)
    rows = c.execute("SELECT text FROM reminder").fetchall()
    pending = c.execute("SELECT count(*) FROM pending").fetchone()
    c.close()
    assert pending == (0,)
    return r, rows


def test_c20_smoke_ja_saves_through_the_real_entry(tmp_path: Path) -> None:
    r, rows = ask_and_answer(tmp_path, b"ja\n")
    out = r.stdout.decode()
    assert (r.returncode, r.stderr) == (0, b"")
    assert "Erinnerung am " in out
    assert "Richtig? Antworte ja oder nein." in out
    assert "Gespeichert. Ich erinnere dich am " in out
    assert rows == [("den Zahnarzt",)]


def test_c20_null_control_nein_saves_nothing(tmp_path: Path) -> None:
    r, rows = ask_and_answer(tmp_path, b"nein\n")
    out = r.stdout.decode()
    assert (r.returncode, r.stderr) == (0, b"")
    assert "Richtig? Antworte ja oder nein." in out
    assert "Verworfen. Es wurde nichts gespeichert." in out
    assert "Gespeichert" not in out
    assert rows == []


def run_demo(path: str, member: int) -> subprocess.CompletedProcess[bytes]:
    script = Path(__file__).parents[1] / "scripts" / "memory_demo.py"
    return subprocess.run(
        [sys.executable, str(script), "--db", path, "--member", str(member)],
        input=b"",
        capture_output=True,
        timeout=30,
        env=env(),
        check=False,
    )


def test_u4_an_old_store_saves_a_reminder_and_then_plans_by_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = db_path(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", MIGRATIONS[:6])
        c = store.open_store(p)
        c.execute("INSERT INTO member (channel, address, role) VALUES ('cli', 'local', 'parent')")
        assert c.execute("PRAGMA user_version").fetchone() == (6,)
        c.close()
    first = run_moss(["--channel", "cli", "--db", str(p)], b"Erinnere mich morgen um 15 Uhr an den Zahnarzt\nja\n")
    assert (first.returncode, first.stderr) == (0, b"")
    assert "Gespeichert. Ich erinnere dich am " in first.stdout.decode()
    demo = run_demo(str(p), 1)
    assert (demo.returncode, demo.stderr) == (0, b"")
    assert demo.stdout.decode().splitlines() == [
        "1 Plan Laternenfest",
        "2 Rhythm Papiertonne",
        "3 Stock Katzenfutter",
        "4 Fact Lena Muster",
        "5 Word Halskette",
    ]
    second = run_moss(["--channel", "cli", "--db", str(p)], b"ja\nja 1\nnein 2\nja 1\n")
    assert (second.returncode, second.stderr) == (0, b"")
    assert second.stdout.decode() == (
        UNKNOWN_TEXT
        + "\nEingeplant: „Laternenfest“.\nGut, „Papiertonne“ merke ich mir nicht.\n"
        + "Unter dieser Nummer ist kein Vorschlag offen.\n"
    )
    c = sqlite3.connect(p)
    assert c.execute("SELECT id, status FROM entry ORDER BY id").fetchall() == [
        (1, "active"),
        (3, "proposed"),
        (4, "proposed"),
        (5, "proposed"),
    ]
    assert c.execute("SELECT text FROM reminder").fetchall() == [("den Zahnarzt",)]
    c.close()


def test_the_demo_refuses_an_unknown_member_and_a_missing_store(tmp_path: Path) -> None:
    r = run_demo(enrolled(tmp_path), 9)
    assert (r.returncode, r.stdout, r.stderr) == (2, b"", b"memory_demo: no such active member\n")
    assert run_demo(str(tmp_path / "d" / "none.db"), 1).returncode == 3


# --- part 1c-3 (row P13): the real entry point honours a pause across two runs ---

PAUSED_RE = re.compile(
    r"Pause bis (\d\d):(\d\d) Uhr\. Bis dahin schicke ich dir keine Erinnerungen\. "
    r"Mit Weiter geht es sofort weiter\.\n"
)


def minutes_off(hh: str, mm: str, ts: float) -> int:
    """How many minutes the printed HH:MM is away from the Berlin wall clock of `ts`, around midnight too."""
    at = datetime.fromtimestamp(ts, TZ)
    diff = abs((int(hh) * 60 + int(mm)) - (at.hour * 60 + at.minute))
    return min(diff, 1440 - diff)


def test_p13_pause_holds_the_reminder_in_the_next_run(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    t0 = time.time()
    r = run_moss(["--channel", "cli", "--db", p], b"Pause\n")
    assert (r.returncode, r.stderr) == (0, b"")
    out = r.stdout.decode()
    assert out.startswith(FIRST_CONTACT)
    m = PAUSED_RE.fullmatch(out.removeprefix(FIRST_CONTACT))
    assert m is not None
    assert minutes_off(m.group(1), m.group(2), t0 + 7200) <= 1
    add_reminder_cli(p, iso(-60))
    r = run_moss(["--channel", "cli", "--db", p], b"")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")
    c = sqlite3.connect(p)
    assert c.execute("SELECT claimed_at, done_at, outcome FROM reminder").fetchall() == [(None, None, None)]
    c.close()


def test_p13_null_control_without_the_pause_the_reminder_is_sent(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-60))
    r = run_moss(["--channel", "cli", "--db", p], b"")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"Erinnerung: Zahnarzt Muster\n", b"")
    c = sqlite3.connect(p)
    assert c.execute("SELECT outcome FROM reminder").fetchall() == [("sent",)]
    c.close()


def test_p13_weiter_in_a_later_run_releases_the_reminder(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    assert run_moss(["--channel", "cli", "--db", p], b"Pause\n").returncode == 0
    add_reminder_cli(p, iso(-60))
    r = run_moss(["--channel", "cli", "--db", p], b"Weiter\n")
    assert (r.returncode, r.stderr) == (0, b"")
    assert r.stdout == b"Pause beendet. Wartende Erinnerungen schicke ich dir gleich.\n"
    r = run_moss(["--channel", "cli", "--db", p], b"")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"Erinnerung: Zahnarzt Muster\n", b"")


# --- part 1b, row B35: erledigt, später and the nudge through the real entry point ---

NOTHING_OPEN = "Es wartet gerade nichts auf deine Antwort."
MUSTER = "Zahnarzt Muster"
SENT_NOW = f"Erinnerung: {MUSTER}\n".encode()


def rows(path: str, sql: str) -> list[tuple[object, ...]]:
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def test_b35a_erledigt_settles_the_reminder_sent_at_start(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-60))
    r = run_moss(["--channel", "cli", "--db", p], b"erledigt\n")
    reply = f"{FIRST_CONTACT}Erledigt: „{MUSTER}“. Danke.\n"
    assert (r.returncode, r.stdout, r.stderr) == (0, SENT_NOW + reply.encode(), b"")
    assert [(a, b) for a, b, _ in rows(p, "SELECT reminder_id, kind, at FROM receipt")] == [(1, "done")]


def test_b35a_null_control_without_a_reminder_nothing_is_settled(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    r = run_moss(["--channel", "cli", "--db", p], b"erledigt\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, f"{FIRST_CONTACT}{NOTHING_OPEN}\n".encode(), b"")
    assert rows(p, "SELECT count(*) FROM receipt") == [(0,)]


def test_b35b_later_with_a_duration_adds_a_copy_that_is_not_due_yet(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-60))
    before = int(time.time())
    r = run_moss(["--channel", "cli", "--db", p], "später 2 h\n".encode())
    after = int(time.time())
    assert (r.returncode, r.stderr) == (0, b"")
    out = r.stdout.decode()
    assert out.startswith(SENT_NOW.decode() + FIRST_CONTACT + "Gut, ich erinnere dich am ")
    assert out.endswith(f" noch einmal an „{MUSTER}“.\n")
    due = rows(p, "SELECT due_at FROM reminder WHERE id = 2")[0][0]
    assert isinstance(due, int)
    assert before // 60 * 60 + 7200 - 60 <= due <= after // 60 * 60 + 7200 + 60  # minute start plus two hours
    assert [(a, b) for a, b, _ in rows(p, "SELECT reminder_id, kind, at FROM receipt")] == [(1, "later")]
    again = run_moss(["--channel", "cli", "--db", p], b"")
    assert (again.returncode, again.stdout, again.stderr) == (0, b"", b"")


def test_b35b_null_control_without_later_there_is_no_copy(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    add_reminder_cli(p, iso(-60))
    r = run_moss(["--channel", "cli", "--db", p], b"Hilfe\n")
    assert (r.returncode, r.stderr) == (0, b"")
    assert rows(p, "SELECT count(*) FROM reminder") == [(1,)]
    assert rows(p, "SELECT count(*) FROM receipt") == [(0,)]


def berlin_quiet() -> bool:
    """An independent oracle: the Berlin hour from the clock, the limits 23 and 6 as literals."""
    hour = datetime.now(TZ).hour
    return hour >= 23 or hour < 6


def nudge_scenario(tmp_path: Path, attempt: int) -> tuple[bool | None, bytes, list[tuple[object, ...]], bytes]:
    """Send at start, set the send time back 1900 s, start again: (quiet or None, second stdout, nudges, third)."""
    base = tmp_path / f"try{attempt}"
    base.mkdir()
    p = enrolled(base)
    add_reminder_cli(p, iso(-60))
    assert run_moss(["--channel", "cli", "--db", p], b"").stdout == SENT_NOW
    c = sqlite3.connect(p)
    c.execute("UPDATE reminder SET done_at = done_at - 1900 WHERE id = 1")
    c.commit()
    c.close()
    quiet_before = berlin_quiet()
    second = run_moss(["--channel", "cli", "--db", p], b"")
    quiet_after = berlin_quiet()
    third = run_moss(["--channel", "cli", "--db", p], b"")
    assert second.returncode == 0
    assert second.stderr == b""
    quiet = quiet_before if quiet_before == quiet_after else None
    return quiet, second.stdout, rows(p, "SELECT reminder_id FROM nudge"), third.stdout


def settled_scenario(tmp_path: Path) -> tuple[bool, bytes, list[tuple[object, ...]], bytes]:
    for attempt in range(3):
        quiet, out, nudges, third = nudge_scenario(tmp_path, attempt)
        if quiet is not None:  # the clock did not cross the edge of the quiet hours during the run
            return quiet, out, nudges, third
    raise AssertionError("the clock crossed the quiet edge in three runs in a row")


def test_b35c_the_nudge_comes_once_outside_the_quiet_hours(tmp_path: Path) -> None:
    quiet, second, nudges, third = settled_scenario(tmp_path)
    if not quiet:
        assert second == f"Noch offen: {MUSTER}\nAntworte erledigt oder später.\n".encode()
        assert nudges == [(1,)]
        assert third == b""  # never a second one


def test_b35c_in_quiet_hours_only_absence(tmp_path: Path) -> None:
    """Absence only: in the quiet hours nothing is sent and no nudge row exists. It is no proof of the nudge."""
    quiet, second, nudges, third = settled_scenario(tmp_path)
    if quiet:
        assert (second, nudges, third) == (b"", [], b"")


# --- part 1d-2 task 4 (rows E6-E9, E16): the real entry with the model path, against a loopback fake server ---
# This file imports nothing of the model stack (`moss.llm`, `moss.brain`, `llm_world`): its fake server is plain
# `socket`, so the N9 scan (row S9) does not list it and `subprocess` stays allowed here (`S603`).

CONFIG_ERROR = b"moss: error: invalid LLM endpoint: only a private IPv4 literal with a port is allowed\n"
SUMMARY_FIELDS = ["ok", "net", "timeout", "http", "chunked", "size", "json", "schema", "internal"]
SUMMARY_FIELDS += ["skipped", "special", "fallback"]
SUMMARY = re.compile(r"moss: llm ok=\d+( [a-z]+=\d+)+")
LLM_ERROR_URLS = ("http://8.8.8.8", "http://localhost", "https://127.0.0.1", "http://[::1]", "http://Geheim123")
LOOPBACK_URL = re.compile(r"http://127\.0\.0\.1:")
URL_SHAPE = re.compile(r"https?://[\w.:\[\]-]+/?")
QUESTION = b"Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?\n"


def ollama_reply(intent: str, when: str, text: str) -> bytes:
    inner = json.dumps({"intent": intent, "when": when, "text": text}, ensure_ascii=False)
    outer = {
        "model": "m",
        "created_at": "2026-12-11T10:00:00Z",
        "message": {"role": "assistant", "content": inner},
        "done_reason": "stop",
        "done": True,
        "total_duration": 1,
    }
    body = json.dumps(outer, ensure_ascii=False).encode()
    return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body


CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n"


class LoopServer:
    """A one-thread server on 127.0.0.1 (port 0, or `MOSS_FAKE_PORT`): `reply` answers every request, `None` closes."""

    def __init__(self, reply: bytes | None) -> None:
        self.reply = reply
        self.connections = 0
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        port = int(os.environ.get("MOSS_FAKE_PORT", "0"))  # a fixed port lets a sandbox profile name it (task 5)
        if port:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.port: int = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    linger = True  # a dead server resets (RST) instead of a quiet close (FIN); a test may switch it off

    def _run(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            self.connections += 1
            try:
                conn.settimeout(0.5)
                if self.reply is not None:
                    conn.recv(65536)
                    conn.sendall(self.reply)
                elif self.linger:
                    # SO_LINGER on, timeout 0: close() sends a reset at once, so the client never sees a clean EOF
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            except OSError:
                pass
            finally:
                conn.close()

    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=5)
        self.sock.close()


@pytest.fixture
def served() -> Iterator[Callable[[bytes | None], LoopServer]]:
    made: list[LoopServer] = []

    def make(reply: bytes | None) -> LoopServer:
        made.append(LoopServer(reply))
        return made[-1]

    yield make
    for server in made:
        server.close()


def wait_for_connections(server: LoopServer, count: int) -> None:
    """The server thread counts an accept a moment after the client is done: wait for `count`, bounded (5 s).

    It only waits; the caller still asserts the exact count, so a server that counts too many is still caught.
    """
    deadline = time.monotonic() + 5
    while server.connections < count and time.monotonic() < deadline:
        time.sleep(0.01)


def probe(server: LoopServer) -> str:
    """What a raw client sees: `reset` (the connect, the send or the read raised), `eof` (a clean empty read)."""
    try:
        with socket.create_connection(("127.0.0.1", server.port), timeout=5) as client:
            client.sendall(b"POST / HTTP/1.1\r\n\r\n")
            return "eof" if client.recv(4096) == b"" else "data"
    except ConnectionResetError, BrokenPipeError:
        return "reset"


def test_dead_server_fake_always_resets(served: Callable[[bytes | None], LoopServer]) -> None:
    server = served(None)
    # without linger about 4 in 100 probes read a clean EOF (measured 11 of 300), so 300 probes find it almost surely
    assert [probe(server) for _ in range(300)] == ["reset"] * 300
    # a reset at connect lets the client finish before the server thread counts the accept: wait for it, bounded
    wait_for_connections(server, 300)
    assert server.connections == 300


def run_llm(args: list[str], data: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss", *args],
        input=data,
        capture_output=True,
        timeout=60,
        env=env(),
        check=False,
    )


def run_flags(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=60,
        env=env(),
        check=False,
    )


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--llm", "ollama"], b"moss: error: --llm ollama needs --llm-url\n"),
        (
            ["--llm", "off", "--llm-url", "http://127.0.0.1:18999"],
            b"moss: error: --llm-url only goes with --llm ollama\n",
        ),
        (["--llm-url", "http://127.0.0.1:18999"], b"moss: error: --llm-url only goes with --llm ollama\n"),
        (
            ["--llm", "ollama", "--llm-url", "http://127.0.0.1:18999"],
            b"moss: error: --llm ollama needs --llm-release\n",
        ),
        (["--llm-release", "Geheim456.json"], b"moss: error: --llm-release only goes with --llm ollama\n"),
        (
            ["--llm", "off", "--llm-release", "Geheim456.json"],
            b"moss: error: --llm-release only goes with --llm ollama\n",
        ),
        (
            ["--llm", "bogus"],
            b"moss: error: argument --llm: invalid choice: 'bogus' (choose from 'off', 'ollama')\n",
        ),
        *[(["--llm", "ollama", "--llm-url", url], CONFIG_ERROR) for url in LLM_ERROR_URLS],
    ],
)
def test_e6_bad_flags_exit_2_before_the_store_and_never_name_the_url(extra: list[str], message: bytes) -> None:
    p = run_flags(["--channel", "cli", "--db", "/nonexistent-dir/m.db", *extra])
    assert (p.returncode, p.stdout, p.stderr) == (2, b"", USAGE + message)
    if "http://Geheim123" in extra:
        assert b"Geheim123" not in p.stderr
    assert b"Geheim456" not in p.stderr  # the path of the release never comes back


# --- part 1e-2 (rows F1, F2, F3, F6): the release gate through the real entry, as a process ---

GATE_URL = "http://127.0.0.1:18999"
SENTINEL = "Sentinel-1e2-Zebrastreifen"


def gate_run(tmp_path: Path, raw: bytes | None, db: str | None = None, name: str = "release.json") -> tuple[int, bytes]:
    """`--llm ollama` with the artifact `raw` on a database that does not exist: (exit code, stderr)."""
    artifact = write_artifact(tmp_path, raw, name=name)
    missing = str(tmp_path / "nowhere" / "m.db") if db is None else db
    args = [
        "--channel",
        "cli",
        "--db",
        missing,
        "--llm",
        "ollama",
        "--llm-url",
        GATE_URL,
        "--llm-release",
        str(artifact),
    ]
    p = run_flags(args)
    assert p.stdout == b""
    return p.returncode, p.stderr


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"model": f"{SENTINEL}-content"}, "model"),
        ({"prompt_hash": "f" * 64}, "prompt"),
        ({"src_sha256": "f" * 64}, "source"),
        ({"judge_sha256": "f" * 64}, "judge"),
        ({"code_only": True}, "verdict"),
        ({"n_llm": 0}, "inconsistent"),
        ({"set_kind": "claude"}, "schema"),
    ],
)
def test_f2_the_real_entry_refuses_each_kind_of_artifact_with_exit_2_before_the_store(
    tmp_path: Path, over: dict[str, object], reason: str
) -> None:
    rc, err = gate_run(tmp_path, json.dumps(valid_artifact(**over)).encode(), name=f"{SENTINEL}-path.json")
    assert (rc, err) == (2, USAGE + f"moss: error: --llm-release: refused: {reason}\n".encode())  # not 3: no store
    assert SENTINEL.encode() not in err


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"", "json"),
        (b"\xef\xbb\xbf" + json.dumps(valid_artifact()).encode(), "encoding"),
        (b"x" * 70000, "unreadable"),  # above the cap the file reader refuses it, `check` never sees it
    ],
)
def test_f2_the_real_entry_refuses_broken_bytes_before_the_store(tmp_path: Path, raw: bytes, reason: str) -> None:
    assert gate_run(tmp_path, raw) == (2, USAGE + f"moss: error: --llm-release: refused: {reason}\n".encode())


def test_f2_the_real_entry_refuses_a_missing_file_before_the_store(tmp_path: Path) -> None:
    args = ["--channel", "cli", "--db", str(tmp_path / "nowhere" / "m.db"), "--llm", "ollama", "--llm-url", GATE_URL]
    p = run_flags(args + ["--llm-release", str(tmp_path / f"{SENTINEL}.json")])
    assert (p.returncode, p.stdout, p.stderr) == (2, b"", USAGE + b"moss: error: --llm-release: refused: unreadable\n")


def test_f3_null_control_a_valid_artifact_passes_the_gate_and_the_missing_database_answers_3(tmp_path: Path) -> None:
    rc, err = gate_run(tmp_path, None)
    assert rc == 3  # the check was passed; the store is what stops it now
    assert b"refused" not in err


def test_f6_the_real_entry_binds_the_judge_hash(tmp_path: Path) -> None:
    other = json.dumps(valid_artifact(judge_sha256="0" * 64)).encode()
    assert gate_run(tmp_path, other) == (2, USAGE + b"moss: error: --llm-release: refused: judge\n")


def llm_flag_problems(src: str) -> list[str]:
    """E6 scan: every `subprocess.run`/`Popen` passes `stdin=` or `input=`; every URL is loopback with a port or a
    listed error case (the string and the f-string forms)."""
    bad: list[str] = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                if node.func.attr in ("run", "Popen"):
                    keys = {k.arg for k in node.keywords}
                    if not keys & {"stdin", "input"}:
                        bad.append(f"{node.lineno}: subprocess.{node.func.attr} without stdin or input")
        text: str | None = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            text = str(node.values[0].value)
        if text and URL_SHAPE.fullmatch(text) and not LOOPBACK_URL.match(text) and text not in LLM_ERROR_URLS:
            bad.append(f"{node.lineno}: url outside the loopback and the error list")
    return bad


def test_e6_scan_the_real_file_is_clean_and_sees_real_calls() -> None:
    src = Path(__file__).read_text(encoding="utf-8")
    assert llm_flag_problems(src) == []
    assert "subprocess.run(" in src
    assert "subprocess.Popen(" in src
    assert 'f"http://127.0.0.1:' in src
    assert all(f'"{url}"' in src for url in LLM_ERROR_URLS)


@pytest.mark.parametrize(
    "plant",
    [
        "import subprocess\nsubprocess.run(['x', '--llm-url', 'a'])\n",
        "import subprocess\nsubprocess.Popen(['x'])\n",
        "U = 'http://192.0.2.1:9'\n",
        "U = 'https://127.0.0.1:9'\n",
        "def f(p):\n    return f'http://example.invalid:{p}'\n",
    ],
)
def test_e6_scan_null_control_each_plant_is_found(plant: str) -> None:
    assert llm_flag_problems(plant) != []


@pytest.mark.parametrize(
    "fine",
    [
        "import subprocess\nsubprocess.run(['x'], stdin=subprocess.DEVNULL)\n",
        "import subprocess\nsubprocess.run(['x'], input=b'')\n",
        "def f(p):\n    return f'http://127.0.0.1:{p}'\n",
        "U = 'http://127.0.0.1:18999'\n",
    ],
)
def test_e6_scan_null_control_allowed_forms_stay_green(fine: str) -> None:
    assert llm_flag_problems(fine) == []


def sentence_run(server: LoopServer, data: bytes, tmp_path: Path) -> tuple[subprocess.CompletedProcess[bytes], str]:
    path = enrolled(tmp_path)
    artifact = write_artifact(tmp_path)
    p = run_llm(
        [
            "--channel",
            "cli",
            "--db",
            path,
            "--llm",
            "ollama",
            "--llm-url",
            server.url(),
            "--llm-release",
            str(artifact),
        ],
        data,
    )
    return p, path


def test_e7_the_real_entry_asks_the_model_only_for_the_sentence(
    tmp_path: Path, served: Callable[[bytes | None], LoopServer]
) -> None:
    server = served(ollama_reply("erinnerung", "morgen um 15 Uhr", "den Zahnarzt"))
    p, path = sentence_run(server, QUESTION + b"ja\nHilfe\nPause\nsp\xc3\xa4ter 5 Minuten\n", tmp_path)
    out = p.stdout.decode()
    assert p.returncode == 0
    assert out.startswith(FIRST_CONTACT_LLM + "Erinnerung am ")
    assert "„den Zahnarzt“\nRichtig? Antworte ja oder nein.\n" in out
    assert "Gespeichert. Ich erinnere dich am " in out
    wait_for_connections(server, 1)
    assert server.connections == 1  # the sentence; none for ja, Hilfe, Pause, später
    assert rows(path, "SELECT text FROM reminder") == [("den Zahnarzt",)]
    assert SUMMARY.fullmatch(p.stderr.decode().strip())
    assert p.stderr.decode().startswith("moss: llm ok=1 ")


def test_e7_null_control_without_the_model_flag_the_same_sentence_is_not_understood(tmp_path: Path) -> None:
    path = enrolled(tmp_path)
    p = run_llm(["--channel", "cli", "--db", path, "--llm", "off"], QUESTION)
    assert (p.returncode, p.stdout, p.stderr) == (0, FIRST_CONTACT.encode() + UNKNOWN, b"")


def test_e8_a_dead_server_is_asked_twice_then_the_breaker_holds(
    tmp_path: Path, served: Callable[[bytes | None], LoopServer]
) -> None:
    server = served(None)
    p, path = sentence_run(server, QUESTION * 3, tmp_path)
    assert p.returncode == 0
    assert p.stdout == FIRST_CONTACT_LLM.encode() + UNKNOWN * 3
    wait_for_connections(server, 2)
    assert server.connections == 2
    lines = p.stderr.decode().splitlines()
    assert lines[0] == "moss: llm breaker open fails=2"
    assert SUMMARY.fullmatch(lines[1])
    assert lines[1] == (
        "moss: llm ok=0 net=2 timeout=0 http=0 chunked=0 size=0 json=0 schema=0 internal=0"
        " skipped=1 special=0 fallback=0"
    )
    assert len(lines) == 2
    assert rows(path, "SELECT count(*) FROM pending") == [(0,)]


def test_e9_chunked_is_counted_apart_from_http(tmp_path: Path, served: Callable[[bytes | None], LoopServer]) -> None:
    server = served(CHUNKED)
    p, _ = sentence_run(server, QUESTION, tmp_path)
    line = p.stderr.decode().strip()
    assert SUMMARY.fullmatch(line)
    fields = [part.split("=")[0] for part in line.split()[2:]]
    assert fields == SUMMARY_FIELDS
    assert len(set(fields)) == len(fields)
    assert " chunked=1 " in line
    assert " http=0 " in line
    assert str(server.port) not in line
    assert "127.0.0.1" not in line
    assert "Zahnarzt" not in line


def test_e9_off_has_an_empty_stderr(tmp_path: Path) -> None:
    p = run_llm(["--channel", "cli", "--db", enrolled(tmp_path), "--llm", "off"], b"Hilfe\n")
    assert (p.returncode, p.stderr) == (0, b"")


def read_lines_until(p: subprocess.Popen[bytes], wanted: int, seconds: float) -> list[str]:
    """The stderr lines that arrive within `seconds`, at most `wanted` of them (reads the pipe, not stdin)."""
    assert p.stderr is not None
    fd = p.stderr.fileno()
    buffer = b""
    end = time.monotonic() + seconds
    while buffer.count(b"\n") < wanted and time.monotonic() < end:
        ready, _, _ = select.select([fd], [], [], 0.2)
        if ready:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buffer += chunk
    return buffer.decode().splitlines()


LINE = re.compile(r"moss: llm (breaker (open fails=[0-9]+|closed)|special first|fallback first)")


def test_e16_state_changes_show_before_stdin_closes(
    tmp_path: Path, served: Callable[[bytes | None], LoopServer]
) -> None:
    server = served(None)
    p = subprocess.Popen(
        [sys.executable, "-m", "moss", "--channel", "cli", "--db", enrolled(tmp_path)]
        + ["--llm", "ollama", "--llm-url", server.url(), "--llm-release", str(write_artifact(tmp_path))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env(),
        start_new_session=True,
    )
    try:
        assert p.stdin is not None
        p.stdin.write(b"Bitte <think>Zahnarzt</think> morgen\n<think>nochmal</think>\n" + QUESTION * 2)
        p.stdin.flush()
        early = read_lines_until(p, 2, 10.0)  # stdin is still open
        assert early == ["moss: llm special first", "moss: llm breaker open fails=2"]
        assert all(LINE.fullmatch(line) for line in early)
        p.stdin.close()
        _, err = p.communicate(timeout=30)
        rest = err.decode().splitlines()
        assert len(rest) == 1
        assert SUMMARY.fullmatch(rest[0])
        assert rest[0].endswith(" special=2 fallback=0")
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait(timeout=10)
