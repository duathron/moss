import argparse
import io
import os
import re
import signal
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from moss import __main__ as entry
from moss.__main__ import build_parser
from moss.audit import record
from moss.auth import member_for
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

USAGE = b"usage: moss [-h] --channel {cli} --db DB\n"


def env(**extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    base["PYTHONIOENCODING"] = "utf-8"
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


def test_h5_invalid_utf8_input(tmp_path: Path) -> None:
    p = run_moss(["--channel", "cli", "--db", enrolled(tmp_path)], b"\xff\n")
    assert (p.returncode, p.stdout, p.stderr) == (0, UNKNOWN, b"")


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
        (b"xyz\n", UNKNOWN),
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
    assert c.execute("PRAGMA user_version").fetchone() == (2,)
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
    assert sorted(seen) == ["audit", "member_for"]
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
