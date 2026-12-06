import io
import os
import sqlite3
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest

from moss import admin
from moss.auth import AuthError, Member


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


FOUR_BYTE_256 = ("\U0001f600" * 256).encode()

# invalid before the store is opened: no db file may appear
INVALID_BEFORE_STORE = [
    b"",
    b"a\rb\n",
    b"local\nx\n",
    b" local\n",
    b"\xff\xfe\n",
    b"a" * 1027,
    b"local\r\r\n",
    b"\n",
    b"a\x00b\n",
    b"local \n",
    b"a\xe2\x80\x8bb\n",  # zero width space: category Cf
    FOUR_BYTE_256 + b"\r\r",  # 1026 bytes: a read cut at 1025 would turn it into a valid address
    FOUR_BYTE_256 + b"\n\n",
]


@pytest.mark.parametrize("data", INVALID_BEFORE_STORE)
def test_a18b_invalid_stdin(db: Path, data: bytes) -> None:
    r = add(db, data)
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: member invalid\n")
    assert b"Traceback" not in r.stderr
    assert not db.exists()


def test_a18b_257_ascii_chars_pass_the_reader_and_fail_the_db_check(db: Path) -> None:
    r = add(db, b"a" * 257 + b"\n")
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: member invalid\n")
    assert addresses(db) == []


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


def test_a18b_256_chars_accepted(db: Path) -> None:
    assert add(db, b"a" * 256 + b"\n").returncode == 0
    assert addresses(db) == [("cli", "a" * 256)]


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


def test_usage_and_error_without_arguments() -> None:
    r = run_admin([])
    assert (r.returncode, r.stdout) == (2, b"")
    assert r.stderr == (
        b"usage: moss-admin [-h] --db DB {add-member,disable-member} ...\n"
        b"moss-admin: error: the following arguments are required: --db, command\n"
    )


def test_add_member_requires_channel_and_role_in_that_order(db: Path) -> None:
    r = run_admin(["--db", str(db), "add-member"], b"local\n")
    assert r.returncode == 2
    assert r.stderr == (
        b"usage: moss-admin add-member [-h] --channel {cli,signal} --role {parent}\n"
        b"moss-admin add-member: error: the following arguments are required: --channel, --role\n"
    )
    assert not db.exists()


def test_disable_member_requires_id(db: Path) -> None:
    r = run_admin(["--db", str(db), "disable-member"])
    assert r.returncode == 2
    assert r.stderr.splitlines()[-1] == b"moss-admin disable-member: error: the following arguments are required: --id"
    assert not db.exists()


# in-process: the pieces a subprocess run cannot see


class FakeConn:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def stdin_of(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))


@pytest.mark.parametrize(
    "data", [b"a" * 1027, b"\xff\n", b"", b"a\rb\n"], ids=["too-long", "decode", "empty", "control-char"]
)
def test_read_address_errors_hide_their_context(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    stdin_of(monkeypatch, data)
    with pytest.raises(AuthError) as info:
        admin.read_address()
    assert str(info.value) == "member invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_read_address_reads_at_most_one_byte_past_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    class Spy(io.BytesIO):
        sizes: list[int | None]

        def read(self, size: int | None = -1) -> bytes:
            self.sizes.append(size)
            return super().read(size)

    spy = Spy(b"local\n")
    spy.sizes = []
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(buffer=spy))
    assert admin.read_address() == "local"
    assert spy.sizes == [1027]


def run_main(monkeypatch: pytest.MonkeyPatch, argv: list[str], data: bytes = b"") -> int:
    monkeypatch.setattr(sys, "argv", ["moss-admin", *argv])
    stdin_of(monkeypatch, data)
    return admin.main()


def test_main_returns_0_and_closes_the_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = FakeConn()
    monkeypatch.setattr(admin, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(admin, "add_member", lambda c, ch, a, r: Member(5, "parent"))
    assert run_main(monkeypatch, ["--db", "x", "add-member", "--channel", "cli", "--role", "parent"], b"a\n") == 0
    assert capsys.readouterr().out == "member 5\n"
    assert conn.closed == 1


def test_main_closes_the_connection_on_auth_error_and_maps_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = FakeConn()

    def refuse(c: object, member_id: int) -> None:
        raise AuthError("member unknown")

    monkeypatch.setattr(admin, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(admin, "disable_member", refuse)
    assert run_main(monkeypatch, ["--db", "x", "disable-member", "--id", "3"]) == 4
    assert capsys.readouterr().err == "moss-admin: member unknown\n"
    assert conn.closed == 1


def test_main_does_not_swallow_unexpected_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = FakeConn()

    def boom(c: object, member_id: int) -> None:
        raise RuntimeError("SECRET")

    monkeypatch.setattr(admin, "open_store", lambda path, **kw: conn)
    monkeypatch.setattr(admin, "disable_member", boom)
    with pytest.raises(RuntimeError, match="SECRET"):
        run_main(monkeypatch, ["--db", "x", "disable-member", "--id", "3"])
    assert conn.closed == 1


def test_disable_member_does_not_create_a_missing_db(db: Path) -> None:
    r = run_admin(["--db", str(db), "disable-member", "--id", "1"])
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss-admin: database missing\n")
    assert list(db.parent.iterdir()) == []


@pytest.mark.parametrize(("command", "create"), [("add-member", True), ("disable-member", False)])
def test_only_add_member_opens_with_create(monkeypatch: pytest.MonkeyPatch, command: str, create: bool) -> None:
    seen: list[dict[str, object]] = []

    def opener(path: object, **kw: object) -> FakeConn:
        seen.append(kw)
        return FakeConn()

    monkeypatch.setattr(admin, "open_store", opener)
    monkeypatch.setattr(admin, "add_member", lambda c, ch, a, r: Member(1, "parent"))
    monkeypatch.setattr(admin, "disable_member", lambda c, i: None)
    argv = ["--db", "x", command, *(["--channel", "cli", "--role", "parent"] if create else ["--id", "1"])]
    assert run_main(monkeypatch, argv, b"a\n") == 0
    assert seen == [{"create": create}]
