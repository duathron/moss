import sqlite3
from pathlib import Path

import pytest

from moss.audit import record
from moss.store import open_store


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    c = open_store(d / "m.db")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    yield c  # type: ignore[misc]
    c.close()


def test_a7_record_all_four_events(conn: sqlite3.Connection) -> None:
    record(conn, "accepted", 7351)
    record(conn, "handler_failed", 7351)
    record(conn, "dropped_unlisted", None)
    record(conn, "gate_failed", None)
    assert conn.execute("SELECT event, member_id FROM audit ORDER BY id").fetchall() == [
        ("accepted", 7351),
        ("handler_failed", 7351),
    ]
    assert conn.execute("SELECT event, n FROM audit_drop ORDER BY event").fetchall() == [
        ("dropped_unlisted", 1),
        ("gate_failed", 1),
    ]


def test_a7_second_drop_in_same_hour_counts_up(conn: sqlite3.Connection) -> None:
    record(conn, "dropped_unlisted", None)
    record(conn, "gate_failed", None)
    record(conn, "dropped_unlisted", None)
    rows = conn.execute("SELECT event, n FROM audit_drop ORDER BY event").fetchall()
    assert rows == [("dropped_unlisted", 2), ("gate_failed", 1)]


def test_a7_hour_and_time_formats(conn: sqlite3.Connection) -> None:
    record(conn, "accepted", 7351)
    record(conn, "dropped_unlisted", None)
    import re

    at = conn.execute("SELECT at FROM audit").fetchone()[0]
    hour = conn.execute("SELECT hour FROM audit_drop").fetchone()[0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d", hour)
    assert at.startswith(hour)


def test_a7_one_statement_autocommit(conn: sqlite3.Connection) -> None:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    record(conn, "accepted", 7351)
    assert len(seen) == 1
    assert conn.in_transaction is False
    seen.clear()
    record(conn, "gate_failed", None)
    assert len(seen) == 1
    assert conn.in_transaction is False


def test_a7_sqlite_errors_propagate(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        record(conn, "accepted", 999)  # FK
    with pytest.raises(sqlite3.IntegrityError):
        record(conn, "accepted", None)  # NOT NULL
    conn.close()
    with pytest.raises(sqlite3.ProgrammingError):
        record(conn, "gate_failed", None)
