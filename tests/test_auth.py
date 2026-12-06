import dataclasses
import sqlite3
from pathlib import Path

import pytest

from moss.auth import AuthError, Member, add_member, disable_member, member_for
from moss.channel import Sender
from moss.store import open_store

LOCAL = Sender("cli", "local")


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    c = open_store(d / "m.db")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    yield c  # type: ignore[misc]
    c.close()


def count(c: sqlite3.Connection) -> int:
    return c.execute("SELECT count(*) FROM member").fetchone()[0]


def test_a3_active_member_found(conn: sqlite3.Connection) -> None:
    assert member_for(conn, LOCAL) == Member(7351, "parent")


def test_member_has_no_address_field() -> None:
    assert [f for f in Member.__dataclass_fields__] == ["id", "role"]


@pytest.mark.parametrize(
    "sender",
    [
        Sender("cli", "other"),
        Sender("signal", "local"),
        Sender("cli", "Local"),
        Sender("cli", "local "),
        Sender("cli", ""),
    ],
)
def test_a4_unknown_sender_is_none_and_read_only(conn: sqlite3.Connection, sender: Sender) -> None:
    before = conn.total_changes
    assert member_for(conn, sender) is None
    assert conn.total_changes == before


def test_a4_disabled_member_is_none(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE member SET active = 0 WHERE id = 7351")
    before = conn.total_changes
    assert member_for(conn, LOCAL) is None
    assert conn.total_changes == before


def test_a5_sql_injection_text_is_none(conn: sqlite3.Connection) -> None:
    assert member_for(conn, Sender("cli", "x' OR '1'='1")) is None
    assert member_for(conn, Sender("cli", "local' --")) is None


@pytest.mark.parametrize(
    ("channel", "address", "role", "message"),
    [
        ("cli", "local", "parent", "member exists"),
        ("cli", "b", "child", "member invalid"),
        ("whatsapp", "b", "parent", "member invalid"),
        ("cli", "", "parent", "member invalid"),
        ("cli", "a" * 257, "parent", "member invalid"),
        ("cli", "a\0b", "parent", "member invalid"),
    ],
)
def test_a6_add_member_refusals(conn: sqlite3.Connection, channel: str, address: str, role: str, message: str) -> None:
    before = count(conn)
    with pytest.raises(AuthError) as info:
        add_member(conn, channel, address, role)  # type: ignore[arg-type]
    assert str(info.value) == message
    assert count(conn) == before
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    if len(address) > 3:  # shorter ones are substrings of the fixed words by chance
        assert address not in str(info.value)


def test_a6_address_not_in_message(conn: sqlite3.Connection) -> None:
    with pytest.raises(AuthError) as info:
        add_member(conn, "cli", "local", "parent")
    assert "local" not in str(info.value)
    assert info.value.__suppress_context__ is True


@pytest.mark.parametrize("n", [1, 256])
def test_a6b_address_bounds_accepted(conn: sqlite3.Connection, n: int) -> None:
    m = add_member(conn, "signal", "a" * n, "parent")
    assert member_for(conn, Sender("signal", "a" * n)) == m
    assert m.role == "parent"


def test_add_member_returns_new_id(conn: sqlite3.Connection) -> None:
    m = add_member(conn, "signal", "+49000000001", "parent")
    assert m.id == conn.execute("SELECT id FROM member WHERE address = '+49000000001'").fetchone()[0]
    assert m.id != 7351


def test_a6c_disable_keeps_audit_rows(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO audit (event, member_id) VALUES ('accepted', 7351)")
    assert disable_member(conn, 7351) is None
    assert conn.execute("SELECT active FROM member WHERE id = 7351").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM audit WHERE member_id = 7351").fetchone() == (1,)
    assert member_for(conn, LOCAL) is None


def test_a6c_disable_unknown(conn: sqlite3.Connection) -> None:
    before = conn.total_changes
    with pytest.raises(AuthError) as info:
        disable_member(conn, 9999)
    assert str(info.value) == "member unknown"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    assert conn.total_changes == before
    assert conn.execute("SELECT active FROM member WHERE id = 7351").fetchone() == (1,)


def test_member_for_is_a_single_select(conn: sqlite3.Connection) -> None:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    member_for(conn, LOCAL)
    assert len(seen) == 1
    assert seen[0].startswith("SELECT id, role FROM member")


def test_member_is_frozen() -> None:
    m = Member(1, "parent")
    with pytest.raises(dataclasses.FrozenInstanceError):
        m.id = 2  # type: ignore[misc]


class BrokenConn:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def execute(self, *a: object) -> object:
        raise self.exc


def test_add_member_maps_only_integrity_errors() -> None:
    boom = sqlite3.OperationalError("SECRET disk I/O error")
    with pytest.raises(sqlite3.OperationalError) as info:
        add_member(BrokenConn(boom), "cli", "x", "parent")  # type: ignore[arg-type]
    assert info.value is boom


def test_add_member_integrity_error_without_a_name_is_invalid() -> None:
    with pytest.raises(AuthError) as info:
        add_member(BrokenConn(sqlite3.IntegrityError("x")), "cli", "x", "parent")  # type: ignore[arg-type]
    assert str(info.value) == "member invalid"
