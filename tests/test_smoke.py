import argparse
import io
import os
import signal
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from moss import __main__ as entry
from moss.__main__ import build_parser
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

USAGE = b"usage: moss [-h] --channel {cli} [--db DB]\n"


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


HELP = HELP_TEXT.encode() + b"\n"
UNKNOWN = UNKNOWN_TEXT.encode() + b"\n"


def test_h5_invalid_utf8_input() -> None:
    p = run_moss(["--channel", "cli"], b"\xff\n")
    assert (p.returncode, p.stdout, p.stderr) == (0, UNKNOWN, b"")


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ([], b"moss: error: the following arguments are required: --channel\n"),
        (
            ["--channel", "telegram"],
            b"moss: error: argument --channel: invalid choice: 'telegram' (choose from 'cli')\n",
        ),
        (["--channel", "x"], b"moss: error: argument --channel: invalid choice: 'x' (choose from 'cli')\n"),
        (["--channel", "cli", "extra"], b"moss: error: unrecognized arguments: extra\n"),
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
def test_h13_end_to_end(data: bytes, out: bytes) -> None:
    p = run_moss(["--channel", "cli"], data)
    assert (p.returncode, p.stdout, p.stderr) == (0, out, b"")


def test_h15_ascii_stdout_replaced() -> None:
    p = run_moss(["--channel", "cli"], b"Hilfe\n", PYTHONIOENCODING="ascii")
    assert (p.returncode, p.stdout, p.stderr) == (0, HELP_TEXT.encode("ascii", errors="replace") + b"\n", b"")
    assert b"?" in p.stdout


def test_h14_broken_pipe() -> None:
    p = subprocess.Popen(
        [sys.executable, "-m", "moss", "--channel", "cli"],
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


def db_path(tmp_path: Path) -> Path:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    return d / "m.db"


def test_s12_db_start(tmp_path: Path) -> None:
    p = db_path(tmp_path)
    r = run_moss(["--channel", "cli", "--db", str(p)], b"Hilfe\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, HELP, b"")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    c = sqlite3.connect(p)
    assert c.execute("PRAGMA user_version").fetchone() == (1,)
    c.close()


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
    monkeypatch.setattr(entry, "open_store", lambda path: (log.append(f"open {path}"), FakeConn(log))[1])
    monkeypatch.setattr(entry, "run", lambda *a, **k: (log.append("run"), 0)[1])
    stdio(monkeypatch)
    assert entry.main() == 0
    assert log == ["open x.db", "run", "close"]


def test_s14_connection_closed_when_run_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []

    def boom(*a: object, **k: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path: FakeConn(log))
    monkeypatch.setattr(entry, "run", boom)
    stdio(monkeypatch)
    with pytest.raises(RuntimeError, match="boom"):
        entry.main()
    assert log == ["close"]


def test_without_db_no_store(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(path: object) -> None:
        raise AssertionError("open_store must not be called")

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli"])
    monkeypatch.setattr(entry, "open_store", forbidden)
    monkeypatch.setattr(entry, "run", lambda *a, **k: 0)
    stdio(monkeypatch)
    assert entry.main() == 0


def test_db_option_pinned() -> None:
    actions = [a for a in build_parser()._actions if a.dest == "db"]
    assert len(actions) == 1
    assert actions[0].required is False
    assert actions[0].default is None
    assert actions[0].option_strings == ["--db"]


def test_unexpected_error_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(path: object) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", broken)
    with pytest.raises(RuntimeError, match="unexpected"):
        entry.main()
