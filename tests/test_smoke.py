import argparse
import ast
import contextlib
import io
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from moss import __main__ as entry
from moss import backup, store
from moss.__main__ import build_parser
from moss.audit import record
from moss.auth import Member, member_for
from moss.channel import Inbound, Sender
from moss.chat_plans import ANSWER_FREELY
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT, UNSEEN_TEXT
from moss.scheduler import TZ
from moss.store import MIGRATIONS

USAGE = b"usage: moss [-h] --channel {cli,signal} --db DB [--llm {claude}] [--echo] [--alive FILE]\n"


HOME = tempfile.TemporaryDirectory(prefix="moss-home-")  # empty: a start that opens the key finds none, not a real one


def env(**extra: str) -> dict[str, str]:
    """For every process of the tests that starts moss."""
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    base["PYTHONIOENCODING"] = "utf-8"
    base["HOME"] = HOME.name
    base["COLUMNS"] = "200"  # argparse wraps its usage line at the terminal width: pin it
    base.update(extra)
    return base


RUN_AT = str(Path(__file__).parent / "run_at.py")
NOON = "2027-02-03 12:00"  # a Wednesday: no briefing of the week, no quiet hours
NOON_TS = int(datetime.fromisoformat(NOON).replace(tzinfo=TZ).timestamp())


def run_moss(args: list[str], data: bytes = b"", at: str = NOON, **extra: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, RUN_AT, at, *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(**extra),
        check=False,
    )


def test_every_start_gets_an_empty_home_of_its_own() -> None:
    given = env()["HOME"]
    assert given != os.environ.get("HOME") and list(Path(given).iterdir()) == []
    code = "from moss import access; from pathlib import Path; print(Path(access.FOLDER).expanduser())"
    seen = subprocess.run([sys.executable, "-c", code], input=b"", capture_output=True, timeout=30, env=env())
    assert seen.stdout.decode() == f"{given}/.config/moss\n"


def test_moss_starts_as_a_module_without_the_help_of_a_test(tmp_path: Path) -> None:
    command = [sys.executable, "-m", "moss", "--channel", "cli", "--db", str(db_path(tmp_path))]
    p = subprocess.run(command, input=b"", capture_output=True, timeout=30, env=env(), check=False)
    assert (p.returncode, p.stdout, p.stderr) == (3, b"", b"moss: database missing\n")


def run_admin(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss.admin", *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(),
        check=False,
    )


def start_code(code: str, *args: str, **extra: str) -> subprocess.Popen[bytes]:
    """A process that goes on while the test looks at it."""
    pipe = subprocess.PIPE
    return subprocess.Popen([sys.executable, "-c", code, *args], stdin=pipe, stdout=pipe, stderr=pipe, env=env(**extra))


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
FIRST_CONTACT = (
    "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch. Neues gilt erst nach deinem Ja. "
    "Mit Fragen lerne ich eure Familie kennen.\n"
)


def test_h5_invalid_utf8_input(tmp_path: Path) -> None:
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], b"\xff\n")
    assert (p.returncode, p.stdout, p.stderr) == (0, FIRST_CONTACT.encode() + UNKNOWN, b"")  # the first message


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ([], b"moss: error: the following arguments are required: --channel, --db\n"),
        (
            ["--channel", "telegram"],
            b"moss: error: argument --channel: invalid choice: 'telegram' (choose from 'cli', 'signal')\n",
        ),
        (["--channel", "x"], b"moss: error: argument --channel: invalid choice: 'x' (choose from 'cli', 'signal')\n"),
        (["--channel", "cli", "extra"], b"moss: error: the following arguments are required: --db\n"),
    ],
)
def test_h10_bad_args(args: list[str], error: bytes) -> None:
    p = run_moss(args)
    assert (p.returncode, p.stdout, p.stderr) == (2, b"", USAGE + error)


def test_h11_channel_choices_pinned() -> None:
    actions = [a for a in build_parser()._actions if a.dest == "channel"]
    assert len(actions) == 1
    assert list(actions[0].choices) == ["cli", "signal"]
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
        [sys.executable, RUN_AT, NOON, "--channel", "cli", "--db", enrolled(tmp_path)],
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

    def execute(self, sql: str, values: tuple[object, ...]) -> sqlite3.Cursor:
        """Nobody is at Signal: the only thing `main` itself asks the store."""
        assert sql.startswith("SELECT 1 FROM member") and values == ("signal",)
        return sqlite3.connect(":memory:").execute("SELECT 1 WHERE 0")

    def close(self) -> None:
        self.log.append("close")


def stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
    monkeypatch.setattr(entry, "only_moss", contextlib.nullcontext)  # these tests have no database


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
    stdio(monkeypatch)
    with pytest.raises(RuntimeError, match="unexpected"):
        entry.main()


def test_run_gets_the_round_bound_to_the_cli_channel_and_the_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}
    conn = store.open_store(Path(enrolled(tmp_path)))

    def run(channel: object, **given: object) -> int:
        seen.update(given)
        with pytest.raises(ZeroDivisionError):  # an error of the reminders reaches the loop, which counts it
            given["tick"]()  # type: ignore[operator]
        return 0

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(entry, "run", run)
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(entry.notify.scheduler, "tick", lambda *a: calls.append(a) or 1 / 0)
    monkeypatch.setattr(entry, "wall_clock", lambda: datetime.fromtimestamp(1_800_000_000.9, TZ))
    stdio(monkeypatch)
    assert entry.main() == 0
    assert seen["interval"] == 30
    [(got_conn, now, channel, only, _, _)] = calls
    assert (got_conn, now, channel, only) == (conn, 1_800_000_000, "cli", "local")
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
    return datetime.fromtimestamp(NOON_TS + offset_seconds, UTC).isoformat(timespec="seconds")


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
    monkeypatch.setattr(
        entry.chat, "respond", lambda *a, engine, send_now: (calls.append((*a, engine, send_now)), "reply")[1]
    )
    stdio(monkeypatch)
    assert entry.main() == 0
    msg = Inbound(Sender("cli", "local"), "ja")
    assert seen["respond"](Member(7351, "parent"), msg) == "reply"  # type: ignore[operator]
    assert len(calls) == 1
    got_conn, member_id, got_msg, now, engine, send_now = calls[0]
    assert engine is None  # no switch
    assert (got_conn, member_id, got_msg) == (conn, 7351, msg)
    assert isinstance(now, datetime)
    assert now.tzinfo is TZ
    assert abs(now.timestamp() - time.time()) < 5
    send_now("Moment.")  # type: ignore[operator]
    sys.stdout.flush()
    assert sys.stdout.buffer.getvalue() == b"Moment.\n"  # type: ignore[attr-defined]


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
    assert "Gespeichert: „den Zahnarzt“. Ich erinnere dich am " in out
    assert rows == [("den Zahnarzt",)]


def test_c20_null_control_nein_saves_nothing(tmp_path: Path) -> None:
    r, rows = ask_and_answer(tmp_path, b"nein\n")
    out = r.stdout.decode()
    assert (r.returncode, r.stderr) == (0, b"")
    assert "Richtig? Antworte ja oder nein." in out
    assert "Verworfen. Es wurde nichts gespeichert." in out
    assert "Gespeichert" not in out
    assert rows == []


def test_the_sample_calendar_of_the_readme(tmp_path: Path) -> None:
    """Allowed, read and in the briefing, each time through the real command."""
    db = ["--db", str(db_path(tmp_path))]
    run_admin([*db, "add-member", "--channel", "cli", "--role", "parent"], b"local\n")
    sample = ["--file", str(Path(__file__).parents[1] / "scripts" / "calendar_muster.json")]

    def run_calendar(*args: str) -> str:
        p = subprocess.run(
            [sys.executable, RUN_AT, "2027-02-21 17:00", "calendar", *db, *sample, *args],
            input=b"ja\n",
            capture_output=True,
            timeout=30,
            env=env(),
            check=False,
        )
        assert (p.returncode, p.stderr) == (0, b"")
        return p.stdout.decode()

    assert "3 „Arbeit“: wird nicht gelesen\n" in run_calendar("--show")
    run_calendar("--allow", "1", "--for", "both")
    run_calendar("--allow", "2", "--for", "1")
    assert run_calendar("--read") == ("Kalender 1: 12 Termine, Einladungen weggelassen: 1\nKalender 2: 2 Termine\n")
    bare = [sys.executable, "-m", "moss.calendar", *db, "--forget", "2"]
    p = subprocess.run(bare, input=b"", capture_output=True, timeout=30, env=env(), check=False)
    assert p.stdout.decode().startswith("Kalender 2: vergessen, mit allen Terminen\n")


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
    today = f"{datetime.now(TZ):%Y-%m-%d} 12:00"  # the demo writes its days from today on
    start = ["--channel", "cli", "--db", str(p)]
    first = run_moss(start, b"Erinnere mich morgen um 15 Uhr an den Zahnarzt\nja\n", at=today)
    assert (first.returncode, first.stderr) == (0, b"")
    assert "Gespeichert: „den Zahnarzt“. Ich erinnere dich am " in first.stdout.decode()
    demo = run_demo(str(p), 1)
    assert (demo.returncode, demo.stderr) == (0, b"")
    assert demo.stdout.decode().splitlines() == [
        "1 Plan Laternenfest",
        "4 Rhythm Papiertonne",
        "5 Stock Katzenfutter",
        "6 Fact Lena Muster",
        "7 Word Halskette",
    ]
    second = run_moss(start, b"ja\nja 1\nja\nja 1\nnein 4\nja 1\n", at=today)
    assert (second.returncode, second.stderr) == (0, b"")
    before, _, rest = second.stdout.decode().partition(f"\n{UNSEEN_TEXT}\nVorschlag 1, für euch beide: „Laternenfest“")
    assert before == UNKNOWN_TEXT  # nobody has read a proposal yet
    _, _, after = rest.partition(
        f"Einplanen: ja 1. Nicht einplanen: nein 1. Fragen beantworten: antwort 1: …\n{ANSWER_FREELY}\n"
    )
    assert after == (
        "Schreib bitte die Nummer dazu: ja 1.\nEingeplant: „Laternenfest“.\nGut, „Papiertonne“ merke ich mir nicht.\n"
        + "Unter dieser Nummer ist kein Vorschlag offen.\n"
    )
    c = sqlite3.connect(p)
    assert c.execute("SELECT id, status FROM entry ORDER BY id").fetchall() == [
        (1, "active"),
        (5, "proposed"),
        (6, "proposed"),
        (7, "proposed"),
    ]
    assert c.execute("SELECT text FROM reminder").fetchall() == [("den Zahnarzt",)]
    c.close()


def family_demo(path: str, *more: str) -> subprocess.CompletedProcess[bytes]:
    script = Path(__file__).parents[1] / "scripts" / "family_demo.py"
    return subprocess.run(
        [sys.executable, str(script), "--db", path, *more],
        input=b"",
        capture_output=True,
        timeout=30,
        env=env(),
        check=False,
    )


def test_g9_g10_a_family_tells_asks_and_forgets_through_the_real_entry(tmp_path: Path) -> None:
    """Part V9: the round with the Muster family, and beside it what Claude would get before and after."""
    p = enrolled(tmp_path)

    def says(*texts: str) -> str:
        r = run_moss(["--channel", "cli", "--db", p], "".join(f"{text}\n" for text in texts).encode())
        assert (r.returncode, r.stderr) == (0, b"")
        return r.stdout.decode()

    def claude_gets() -> str:
        r = family_demo(p, "--member", "1")
        assert (r.returncode, r.stderr) == (0, b"")
        return r.stdout.decode()

    open_sentence = "Du schreibst:   Lass Filou bitte nicht aufs Sofa\nClaude bekäme:  {}\nGesendet wurde nichts.\n"
    assert claude_gets() == open_sentence.format("Lass Filou bitte nicht aufs Sofa")
    hello = says("Hallo", "Anna Muster", "ja", "Jonas Muster", "ja", "Mia 05.01.2022", "ja", "Kita Sonnenschein", "ja")
    assert hello.startswith("Hallo! Ich bin moss, ein Computerprogramm, kein Mensch.\nNeues gilt erst nach deinem Ja.")
    assert hello.endswith("Habt ihr keine, schreib: keine.\n")
    rest = says("Filou", "ja", "Lange Reihe, Musterstadt", "ja", "ja", "mittwochs", "ja")
    assert "Das Wichtigste weiß ich jetzt." in rest
    assert claude_gets() == open_sentence.format("Lass TIER_1 bitte nicht aufs Sofa")
    known = says("Was weißt du?")
    for line in ("Familie: „Anna Muster“ (du), „Jonas Muster“, „Mia“", "Tiere: „Filou“", "Regelmäßig: „Papiermüll“"):
        assert line in known
    asked = says("Vergiss Filou", "nein", "Vergiss Filou", "ja", "Was weißt du?")
    assert "Danach kann wieder an Claude gehen: „Filou“." in asked and "Nichts vergessen." in asked
    assert "Vergessen. Der Eintrag ist gelöscht.\n" in asked and "Tiere:" not in asked
    assert claude_gets() == open_sentence.format("Lass Filou bitte nicht aufs Sofa")
    assert says("Hilfe") == HELP_TEXT + "\n"


def test_the_family_demo_says_if_nothing_would_go_out_and_refuses_as_the_other_one(tmp_path: Path) -> None:
    p = enrolled(tmp_path)
    r = family_demo(p, "--member", "1", "Wann ist die Impfung von Mia?")
    assert r.stdout.decode().splitlines()[1] == "Claude bekäme:  nichts (health)"
    r = family_demo(p, "--member", "9")
    assert (r.returncode, r.stdout, r.stderr) == (2, b"", b"family_demo: no such active member\n")
    assert family_demo(str(tmp_path / "d" / "none.db"), "--member", "1").returncode == 3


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
    r = run_moss(["--channel", "cli", "--db", p], b"Pause\n")
    assert (r.returncode, r.stderr) == (0, b"")
    out = r.stdout.decode()
    assert out.startswith(FIRST_CONTACT)
    m = PAUSED_RE.fullmatch(out.removeprefix(FIRST_CONTACT))
    assert m is not None
    assert minutes_off(m.group(1), m.group(2), NOON_TS + 7200) <= 1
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
    r = run_moss(["--channel", "cli", "--db", p], "später 2 h\n".encode())
    assert (r.returncode, r.stderr) == (0, b"")
    out = r.stdout.decode()
    assert out.startswith(SENT_NOW.decode() + FIRST_CONTACT + "Gut, ich erinnere dich am ")
    assert out.endswith(f" noch einmal an „{MUSTER}“.\n")
    due = rows(p, "SELECT due_at FROM reminder WHERE id = 2")[0][0]
    assert isinstance(due, int)
    assert NOON_TS + 7200 <= due <= NOON_TS + 7200 + 60  # minute start plus two hours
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


def nudged_at(tmp_path: Path, clock: str) -> tuple[bytes, list[tuple[object, ...]], bytes]:
    """The reminder went out at 22:50, moss starts again at this time, twice: (stdout, nudges, second stdout)."""
    p = enrolled(tmp_path)
    due = datetime(2027, 2, 2, 22, 49, tzinfo=TZ).isoformat()
    add_reminder_cli(p, due)
    assert run_moss(["--channel", "cli", "--db", p], b"", at="2027-02-02 22:50").stdout == SENT_NOW
    second = run_moss(["--channel", "cli", "--db", p], b"", at=clock)
    third = run_moss(["--channel", "cli", "--db", p], b"", at=clock)
    assert (second.returncode, second.stderr) == (0, b"")
    return second.stdout, rows(p, "SELECT reminder_id FROM nudge"), third.stdout


def test_b35c_the_nudge_comes_once_outside_the_quiet_hours(tmp_path: Path) -> None:
    text = f"Noch offen: {MUSTER}\nAntworte erledigt oder später.\n".encode()
    assert nudged_at(tmp_path, "2027-02-03 06:01") == (text, [(1,)], b"")  # never a second one


def test_b35c_in_quiet_hours_nothing(tmp_path: Path) -> None:
    assert nudged_at(tmp_path, "2027-02-02 23:30") == (b"", [], b"")


# --- without the switch for Claude moss runs by code alone (with it: `test_access_start.py`) ---
# This file imports nothing of the model stack (`moss.claude`, `moss.brain`, `llm_world`), so the N9 scan (row S9) does
# not list it and `subprocess` stays allowed here (`S603`).


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--llm", "ollama"], "argument --llm: invalid choice: 'ollama' (choose from 'claude')"),
        (["--llm", "off"], "argument --llm: invalid choice: 'off' (choose from 'claude')"),
        (["--llm-url", "http://127.0.0.1:1"], "unrecognized arguments: --llm-url http://127.0.0.1:1"),
        (["--llm-release", "r.json"], "unrecognized arguments: --llm-release r.json"),
    ],
)
def test_the_old_model_switches_are_unknown_and_stop_before_the_store(extra: list[str], message: str) -> None:
    p = run_moss(["--channel", "cli", "--db", "/nonexistent-dir/m.db", *extra])
    assert (p.returncode, p.stdout, p.stderr) == (
        2,
        b"",
        USAGE + f"moss: error: {message}\n".encode(),
    )  # not 3: no store


def test_a_sentence_only_a_model_could_read_is_not_understood_and_stderr_stays_empty(tmp_path: Path) -> None:
    question = b"Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?\n"
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], question)
    assert (p.returncode, p.stdout, p.stderr) == (0, FIRST_CONTACT.encode() + UNKNOWN, b"")


def runs_without_stdin(src: str) -> list[int]:
    """The lines of every `subprocess.run`/`Popen` that passes neither `stdin=` nor `input=`: it could wait forever."""
    return [
        n.lineno
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call)
        and ast.unparse(n.func) in ("subprocess.run", "subprocess.Popen")
        and not {k.arg for k in n.keywords} & {"stdin", "input"}
    ]


def test_e6_scan_every_process_of_this_file_gets_its_stdin() -> None:
    src = Path(__file__).read_text(encoding="utf-8")
    assert runs_without_stdin(src) == []
    assert "subprocess.run(" in src and "subprocess.Popen(" in src


def test_e6_scan_null_control() -> None:
    assert runs_without_stdin("import subprocess\nsubprocess.run(['x'])\nsubprocess.Popen(['x'])\n") == [2, 3]
    assert runs_without_stdin("subprocess.run(['x'], stdin=0)\nsubprocess.run(['x'], input=b'')\n") == []


def test_the_thinking_script_runs_every_situation_without_a_call() -> None:
    root = Path(__file__).parent.parent
    run = subprocess.run(
        [sys.executable, "-I", str(root / "scripts" / "thinking_cases.py"), "--stored"],
        input=b"",
        capture_output=True,
        timeout=25,
        env=env(),
        check=False,
    )
    out = run.stdout.decode()
    assert run.returncode in (0, 1) and run.stderr == b""  # 1: an answer is missing
    heads = [line.split(",")[0] for line in out.splitlines() if ", Lauf " in line]
    assert heads == ["W1", "W2", "W3", "W4", "W5", "P1", "P2", "P3", "P4", "P5", "P6"]
    assert "Bisher ausgegeben: " in out


# ---- E1 and E2: one moss for each database -----------------------------------------------------------------------

ONE = b"moss: Mit dieser Datenbank l\xc3\xa4uft moss schon.\n"
# answers one message and is gone, without any cleaning up
GONE = (
    "import os, sys\nfrom moss import __main__ as m\nfrom moss.channels.cli import CliChannel\nreal = CliChannel.send\n"
    "def send(self, msg):\n    real(self, msg)\n    sys.stdout.flush()\n    os._exit(9)\n"
    "CliChannel.send = send\nsys.exit(m.main())\n"
)


def test_e1_the_second_moss_ends_with_one_sentence(tmp_path: Path) -> None:
    path = enrolled(tmp_path)
    terminal = ["--channel", "cli", "--db", path]
    due = ["add-reminder", "--member", "1", "--at"]
    assert run_admin(["--db", path, *due, "2026-01-15T10:00:00+01:00"], b"Laterne\n").returncode == 0
    first = subprocess.Popen(
        [sys.executable, RUN_AT, NOON, *terminal], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env()
    )
    with first:
        assert first.stdin is not None and first.stdout is not None
        assert first.stdout.readline().endswith(b"Laterne\n")  # it runs; nobody says that a second time
        for args in (terminal, ["--channel", "signal", "--db", path], ["--channel", "signal", "--echo", "--db", path]):
            second = run_moss(args, b"Hilfe\n")
            assert (second.returncode, second.stdout, second.stderr) == (3, b"", ONE)
        # the operator's commands may run beside it
        assert run_admin(["--db", path, *due, "2030-01-15T10:00:00+01:00"], b"Kerzen\n").returncode == 0
        assert backup.numbers_in(backup.image_of(Path(path))) == "1 Mitglieder, 0 Einträge, 2 Erinnerungen"
        first.stdin.close()
        assert (first.wait(timeout=20), first.stdout.read()) == (0, b"")
    third = run_moss(terminal)
    assert (third.returncode, third.stdout) == (0, b"")


def test_e2_after_a_crash_moss_starts_again(tmp_path: Path) -> None:
    terminal = ["--channel", "cli", "--db", enrolled(tmp_path)]
    gone = subprocess.run(
        [sys.executable, "-c", GONE, *terminal], input=b"Hilfe\n", capture_output=True, timeout=25, env=env()
    )
    assert gone.returncode == 9 and gone.stdout != b""
    done = run_moss(terminal, b"Hilfe\n")
    assert (done.returncode, done.stderr) == (0, b"") and done.stdout != b""


# stores two appointments in place of what is there; sys.argv[2] says whether it is killed in between
STORES = """if True:
    import os, signal, sys
    from pathlib import Path
    from moss import store
    conn = store.open_store(Path(sys.argv[1]), create=False)
    seen = []
    def look(sql):
        seen.extend([sql] if "INSERT INTO appointment" in sql else [])
        if len(seen) == 2 and sys.argv[2] == "True":  # the old rows are gone, the first new one is there
            os.kill(os.getpid(), signal.SIGKILL)
    conn.set_trace_callback(look)
    [one] = store.calendars(conn)
    new = [("2027-02-25", None, None, "Zoo"), ("2027-02-26", None, None, "Kino")]
    store.replace_appointments(conn, one, new, one.read_at + 60)
    assert len(seen) == 2
"""


@pytest.mark.parametrize("is_killed", [True, False])
def test_a_calendar_run_that_is_killed_while_it_stores_leaves_what_was_there(tmp_path: Path, is_killed: bool) -> None:
    """The hard end of a run that hangs on the Pi. False is the null control: the same run without it."""
    path = enrolled(tmp_path)
    with contextlib.closing(store.open_store(Path(path), create=False)) as conn:
        store.allow_calendar(conn, 1, "familie", None)
        [one] = store.calendars(conn)
        store.replace_appointments(conn, one, [("2027-02-23", None, None, "Waldtag")], NOON_TS)
    command = [sys.executable, "-c", STORES, path, str(is_killed)]
    done = subprocess.run(command, input=b"", capture_output=True, timeout=25, env=env(), check=False)
    assert (done.returncode, done.stderr) == (-signal.SIGKILL if is_killed else 0, b"")
    after = [("Waldtag",)] if is_killed else [("Zoo",), ("Kino",)]
    assert rows(path, "SELECT title FROM appointment ORDER BY day") == after
    assert rows(path, "SELECT read_at FROM calendar") == [(NOON_TS if is_killed else NOON_TS + 60,)]
