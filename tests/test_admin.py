import io
import os
import sqlite3
import stat
import subprocess
import sys
import types
from pathlib import Path

import pytest
from test_smoke import env

from moss import admin
from moss.auth import AuthError, Member


def run_admin(args: list[str], data: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - argv list of our own interpreter
        [sys.executable, "-m", "moss.admin", *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(),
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


SIGNAL_ID = "0a1b2c3d-0000-4000-8000-00000000000a"


def test_add_member_signal_channel(db: Path) -> None:
    r = add(db, f"{SIGNAL_ID}\n".encode(), channel="signal")
    assert (r.returncode, r.stdout) == (0, b"member 1\n")
    assert addresses(db) == [("signal", SIGNAL_ID)]


@pytest.mark.parametrize(
    "wrong",
    ["+49000000001", "Mika Muster", "muster.01", "u:muster.01", SIGNAL_ID.upper(), f"PNI:{SIGNAL_ID}", SIGNAL_ID[:-1]],
)
def test_a_signal_member_needs_the_fixed_identifier(db: Path, wrong: str) -> None:
    r = add(db, f"{wrong}\n".encode(), channel="signal")
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", f"moss-admin: {admin.NOT_SIGNAL}\n".encode())
    assert wrong.encode() not in r.stderr
    assert not db.exists()
    assert add(db, f"{wrong}\n".encode()).returncode == 0  # only the channel `signal` asks for it


def move(db: Path, number: int, to: str) -> tuple[int, bytes, bytes]:
    r = run_admin(["--db", str(db), "move-member", "--id", str(number)], f"{to}\n".encode())
    assert to.encode() not in r.stdout + r.stderr
    return r.returncode, r.stdout, r.stderr


def test_13_a_parent_moves_to_signal_and_keeps_the_number(db: Path) -> None:
    add(db, b"local\n")
    assert move(db, 1, SIGNAL_ID) == (0, b"member 1 moved\n", b"")
    assert addresses(db) == [("signal", SIGNAL_ID)]
    other = SIGNAL_ID[:-1] + "b"  # the way back from a wrong identifier
    assert move(db, 1, other) == (0, b"member 1 moved\n", b"")
    assert addresses(db) == [("signal", other)]


def test_13_a_move_that_cannot_be_changes_nothing(db: Path) -> None:
    assert move(db, 1, SIGNAL_ID) == (3, b"", b"moss-admin: database missing\n") and not db.exists()
    add(db, b"local\n")
    add(db, f"{SIGNAL_ID}\n".encode(), channel="signal")
    before = addresses(db)
    assert move(db, 1, "+49000000001") == (4, b"", f"moss-admin: {admin.NOT_SIGNAL}\n".encode())
    assert move(db, 1, SIGNAL_ID) == (4, b"", b"moss-admin: member exists\n")
    assert move(db, 7, SIGNAL_ID[:-1] + "b") == (4, b"", b"moss-admin: member unknown\n")
    run_admin(["--db", str(db), "disable-member", "--id", "1"])
    assert move(db, 1, SIGNAL_ID[:-1] + "b") == (4, b"", b"moss-admin: member unknown\n")
    assert addresses(db) == before


OTHER_ID = SIGNAL_ID[:-1] + "b"


def swap(db: Path, number: int, other: int) -> tuple[int, bytes, bytes]:
    r = run_admin(["--db", str(db), "move-member", "--id", str(number), "--swap-with", str(other)])
    return r.returncode, r.stdout, r.stderr


def test_two_parents_swap_their_identifiers(db: Path) -> None:
    add(db, f"{OTHER_ID}\n".encode(), channel="signal")
    add(db, f"{SIGNAL_ID}\n".encode(), channel="signal")
    assert swap(db, 1, 2) == (0, b"member 1 and 2 swapped\n", b"")
    assert addresses(db) == [("signal", SIGNAL_ID), ("signal", OTHER_ID)]


def test_a_parent_gets_back_the_identifier_that_a_disabled_entry_holds(db: Path) -> None:
    add(db, b"local\n")
    add(db, f"{SIGNAL_ID}\n".encode(), channel="signal")
    run_admin(["--db", str(db), "disable-member", "--id", "2"])
    assert move(db, 1, SIGNAL_ID) == (4, b"", b"moss-admin: member exists\n")
    assert swap(db, 1, 2) == (0, b"member 1 and 2 swapped\n", b"")
    assert addresses(db) == [("signal", SIGNAL_ID), ("cli", "local")]


def test_a_swap_that_cannot_be_changes_nothing(db: Path) -> None:
    add(db, b"local\n")
    add(db, f"{SIGNAL_ID}\n".encode(), channel="signal")
    add(db, f"{OTHER_ID}\n".encode(), channel="signal")
    run_admin(["--db", str(db), "disable-member", "--id", "3"])
    before = addresses(db)
    # an unknown one, the same one twice, a disabled one first
    for number, other in ((1, 7), (7, 1), (2, 2), (3, 2)):
        assert swap(db, number, other) == (4, b"", b"moss-admin: member unknown\n")
    # an active parent would end up at the terminal
    for number, other in ((1, 2), (2, 1)):
        assert swap(db, number, other) == (4, b"", b"moss-admin: member not at signal\n")
    assert addresses(db) == before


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
        b"usage: moss-admin [-h] --db DB {add-member,disable-member,add-reminder,move-member} ...\n"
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
        admin.read_line(admin.MAX_ADDRESS_BYTES, AuthError("member invalid"))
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
    assert admin.read_line(admin.MAX_ADDRESS_BYTES, AuthError("member invalid")) == "local"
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


# --- add-reminder (part 1a, rows E21, E21b, E21c) ---

NOW = 1_800_000_000
TEXT = b"Zahnarzt Muster\n"


def enrol(db: Path) -> None:
    r = add(db, b"local\n")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"member 1\n", b"")


def remind(
    db: Path, data: bytes, *, at: str = "2027-01-15T10:00+01:00", member: str = "1"
) -> subprocess.CompletedProcess[bytes]:
    return run_admin(["--db", str(db), "add-reminder", "--member", member, "--at", at], data)


def reminders(db: Path) -> list[tuple[int, int, str, int, object, object, object]]:
    c = sqlite3.connect(db)
    rows = c.execute("SELECT id, member_id, text, due_at, claimed_at, done_at, outcome FROM reminder ORDER BY id")
    out = rows.fetchall()
    c.close()
    return out


@pytest.mark.parametrize("at", ["2027-01-15T10:00+01:00", "2027-01-15T10:00:00.9+01:00"])
def test_e21_add_reminder(db: Path, at: str) -> None:
    enrol(db)
    r = remind(db, TEXT, at=at)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"reminder 1\n", b"")
    assert reminders(db) == [(1, 1, "Zahnarzt Muster", NOW + 3600, None, None, None)]


def test_e21_second_reminder_gets_the_next_id_and_crlf_is_accepted(db: Path) -> None:
    enrol(db)
    assert remind(db, TEXT).stdout == b"reminder 1\n"
    assert remind(db, b"Zahnarzt Muster\r\n").stdout == b"reminder 2\n"
    assert [r[2] for r in reminders(db)] == ["Zahnarzt Muster", "Zahnarzt Muster"]


def test_e21_text_without_newline_is_accepted(db: Path) -> None:
    enrol(db)
    assert remind(db, b"Zahnarzt Muster").returncode == 0


def test_e21_text_of_500_characters_with_four_bytes_each_is_accepted(db: Path) -> None:
    enrol(db)
    r = remind(db, ("\U0001f600" * 500).encode() + b"\n")
    assert (r.returncode, r.stderr) == (0, b"")
    assert reminders(db)[0][2] == "\U0001f600" * 500


E21B_TEXT = [
    pytest.param(b"\n", id="empty"),
    pytest.param(b"a" * 501 + b"\n", id="501"),
    pytest.param(b"a\x07b\n", id="bell"),
    pytest.param(b" a\n", id="lead-space"),
    pytest.param(b"a \n", id="trail-space"),
    pytest.param("a b".encode(), id="nbsp"),
    pytest.param("a　b".encode(), id="ideographic-space"),
    pytest.param("a b".encode(), id="line-separator"),
    pytest.param("a‮b".encode(), id="rlo"),
    pytest.param(b"a" * 2003, id="2003-bytes"),
    pytest.param(b"\xff\n", id="not-utf8"),
    pytest.param(b"a\nb\n", id="two-lines"),
]


@pytest.mark.parametrize("data", E21B_TEXT)
def test_e21b_bad_text(db: Path, data: bytes) -> None:
    enrol(db)
    r = remind(db, data)
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: reminder invalid\n")
    assert reminders(db) == []


E21B_ARGS = [
    pytest.param({"at": "2027-01-15T10:00"}, id="naive"),
    pytest.param({"at": "morgen"}, id="not-a-date"),
    pytest.param({"at": "1969-12-31T23:59+00:00"}, id="before-epoch"),
    pytest.param({"at": "0001-01-01T00:00+01:00"}, id="year-1"),
    pytest.param({"at": "9999-12-31T23:59:59.999999+00:00"}, id="floors-to-max-plus-1"),
    pytest.param({"at": "9999-12-31T23:59:59-01:00"}, id="max-plus-offset"),
    pytest.param({"member": "9999"}, id="member-unknown"),
    pytest.param({"member": "99999999999999999999"}, id="member-huge"),
    pytest.param({"member": "0"}, id="member-zero"),
]


@pytest.mark.parametrize("over", E21B_ARGS)
def test_e21b_bad_arguments(db: Path, over: dict[str, str]) -> None:
    enrol(db)
    r = remind(db, TEXT, **over)
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: reminder invalid\n")
    assert reminders(db) == []


def test_e21b_disabled_member(db: Path) -> None:
    enrol(db)
    assert run_admin(["--db", str(db), "disable-member", "--id", "1"]).returncode == 0
    r = remind(db, TEXT)
    assert (r.returncode, r.stdout, r.stderr) == (4, b"", b"moss-admin: reminder invalid\n")
    assert reminders(db) == []


def test_e21b_accepted_range_ends(db: Path) -> None:
    enrol(db)
    assert remind(db, TEXT, at="1970-01-01T00:00:00+00:00").returncode == 0
    assert remind(db, TEXT, at="9999-12-31T23:59:59+00:00").returncode == 0
    assert [r[3] for r in reminders(db)] == [0, 253402300799]


def test_e21c_missing_database_is_not_created(db: Path) -> None:
    r = remind(db, TEXT)
    assert (r.returncode, r.stdout, r.stderr) == (3, b"", b"moss-admin: database missing\n")
    assert list(db.parent.iterdir()) == []


def test_add_reminder_requires_member_and_at() -> None:
    assert run_admin(["--db", "x", "add-reminder", "--at", "2027-01-15T10:00+01:00"]).returncode == 2
    assert run_admin(["--db", "x", "add-reminder", "--member", "1"]).returncode == 2
    assert run_admin(["--db", "x", "add-reminder", "--member", "abc", "--at", "x"]).returncode == 2


def test_add_member_still_reads_the_address_not_a_reminder(db: Path) -> None:
    r = run_admin(["--db", str(db), "add-member", "--channel", "cli", "--role", "parent"], b"local\n")
    assert r.returncode == 0


def test_read_line_raises_the_given_error_with_hidden_context(monkeypatch: pytest.MonkeyPatch) -> None:
    from moss.scheduler import ReminderError

    stdin_of(monkeypatch, b"a" * 2004)
    with pytest.raises(ReminderError) as info:
        admin.read_line(2002, ReminderError())
    assert str(info.value) == "reminder invalid"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_max_reminder_bytes() -> None:
    assert admin.MAX_REMINDER_BYTES == 2002


def test_add_member_does_not_read_a_reminder_text_and_add_reminder_does_not_read_an_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[int] = []
    monkeypatch.setattr(admin, "read_line", lambda n, e: (reads.append(n), "x")[1])
    monkeypatch.setattr(admin, "open_store", lambda path, **kw: FakeConn())
    monkeypatch.setattr(admin, "add_member", lambda c, ch, a, r: Member(5, "parent"))
    monkeypatch.setattr(admin, "add_reminder", lambda c, m, t, a: 7)
    run_main_bare(monkeypatch, ["--db", "x", "add-member", "--channel", "cli", "--role", "parent"])
    assert reads == [1026]
    reads.clear()
    run_main_bare(monkeypatch, ["--db", "x", "add-reminder", "--member", "1", "--at", "2027-01-15T10:00+01:00"])
    assert reads == [2002]


def run_main_bare(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["moss-admin", *argv])
    return admin.main()


@pytest.mark.parametrize("at", [" 2027-01-15T10:00+01:00", "2027-01-15T10:00+01:00 ", "2027-01-15T10:00+01:00\n"])
def test_e21b_at_with_surrounding_whitespace_is_refused(db: Path, at: str) -> None:
    enrol(db)
    r = remind(db, TEXT, at=at)
    assert (r.returncode, r.stderr) == (4, b"moss-admin: reminder invalid\n")
    assert reminders(db) == []


def test_parse_at_hides_the_value_error() -> None:
    from moss.scheduler import ReminderError

    with pytest.raises(ReminderError) as info:
        admin._parse_at("morgen")
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_keyboard_interrupt_while_parsing_the_time_is_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    class Stub:
        @staticmethod
        def fromisoformat(value: str) -> None:
            raise KeyboardInterrupt

    monkeypatch.setattr(admin, "datetime", Stub)
    with pytest.raises(KeyboardInterrupt):
        admin._parse_at("2027-01-15T10:00+01:00")
