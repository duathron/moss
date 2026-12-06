import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest


def run_admin(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - argv list of our own interpreter
        [sys.executable, "-m", "moss.admin", *args],
        input=data,
        capture_output=True,
        timeout=30,
        check=False,
    )


@pytest.fixture
def db(tmp_path: Path) -> Path:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    return d / "m.db"


def add(db: Path, data: bytes, channel: str = "cli") -> subprocess.CompletedProcess[bytes]:
    return run_admin(["--db", str(db), "add-member", "--channel", channel, "--role", "parent"], data)


def addresses(db: Path) -> list[tuple[str, str]]:
    c = sqlite3.connect(db)
    rows = c.execute("SELECT channel, address FROM member ORDER BY id").fetchall()
    c.close()
    return rows


def test_add_member_prints_id_and_stores(db: Path) -> None:
    r = add(db, b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1\n", b"")
    assert addresses(db) == [("cli", "local")]
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600


def test_add_member_signal_channel(db: Path) -> None:
    r = add(db, b"+49000000001\n", channel="signal")
    assert (r.returncode, r.stdout) == (0, b"member 1\n")
    assert addresses(db) == [("signal", "+49000000001")]


def test_address_is_never_read_from_argv(db: Path) -> None:
    r = run_admin(["--db", str(db), "add-member", "--channel", "cli", "--role", "parent", "local"], b"x\n")
    assert r.returncode == 2
    assert not db.exists()


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"a\rb\n",
        b"local\nx\n",
        b" local\n",
        b"\xff\xfe\n",
        b"a" * 257 + b"\n",
        b"a" * 1027,
        b"local\r\r\n",
        b"\n",
        b"a\x00b\n",
        b"local \n",
        b"a\xe2\x80\x8bb\n",  # zero width space: category Cf
    ],
)
def test_a18b_invalid_stdin(db: Path, data: bytes) -> None:
    r = add(db, data)
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: member invalid\n")
    assert b"Traceback" not in r.stderr
    assert addresses(db) == [] if db.exists() else True


@pytest.mark.parametrize("data", [b"local\r\n", b"local\n", b"local"])
def test_a18b_valid_stdin(db: Path, data: bytes) -> None:
    r = add(db, data)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1\n", b"")
    assert addresses(db) == [("cli", "local")]


def test_a18b_1026_bytes_of_four_byte_chars_accepted(db: Path) -> None:
    address = "\U0001f600" * 256
    data = address.encode() + b"\r\n"
    assert len(data) == 1026
    r = add(db, data)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1\n", b"")
    assert addresses(db) == [("cli", address)]


def test_a18b_256_chars_accepted_and_257_chars_rejected_by_db(db: Path) -> None:
    assert add(db, b"a" * 256 + b"\n").returncode == 0
    r = add(db, b"a" * 257 + b"\n")
    assert (r.returncode, r.stderr) == (4, b"moss-admin: member invalid\n")
    assert len(addresses(db)) == 1


def test_a18_duplicate(db: Path) -> None:
    assert add(db, b"local\n").returncode == 0
    r = add(db, b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: member exists\n")
    assert len(addresses(db)) == 1


def test_a18_db_permissions_too_open(db: Path) -> None:
    db.write_bytes(b"")
    os.chmod(db, 0o644)
    r = add(db, b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss-admin: database file permissions too open\n")


def test_a18_disable_unknown(db: Path) -> None:
    assert add(db, b"local\n").returncode == 0
    r = run_admin(["--db", str(db), "disable-member", "--id", "9999"])
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: member unknown\n")


def test_disable_member_output_and_effect(db: Path) -> None:
    assert add(db, b"local\n").returncode == 0
    r = run_admin(["--db", str(db), "disable-member", "--id", "1"])
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1 disabled\n", b"")
    c = sqlite3.connect(db)
    assert c.execute("SELECT active FROM member").fetchall() == [(0,)]
    c.close()


def test_missing_db_option_is_rc_2(db: Path) -> None:
    r = run_admin(["add-member", "--channel", "cli", "--role", "parent"], b"local\n")
    assert r.returncode == 2
    assert r.stderr.splitlines()[-1].endswith(b"the following arguments are required: --db")


@pytest.mark.parametrize(
    "args",
    [
        ["--db", "X", "add-member", "--channel", "whatsapp", "--role", "parent"],
        ["--db", "X", "add-member", "--channel", "cli", "--role", "child"],
        ["--db", "X", "disable-member", "--id", "abc"],
        ["--db", "X"],
    ],
)
def test_bad_arguments_are_rc_2(db: Path, args: list[str]) -> None:
    r = run_admin([a if a != "X" else str(db) for a in args], b"local\n")
    assert r.returncode == 2
    assert not db.exists()


def test_store_error_is_rc_3_without_path(tmp_path: Path) -> None:
    r = add(tmp_path / "nodir" / "m.db", b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss-admin: database directory missing\n")


def test_admin_creates_the_db_but_moss_does_not(db: Path) -> None:
    assert not db.exists()
    assert add(db, b"local\n").returncode == 0
    assert db.exists()
