"""Audit log: one row per member message; strangers and gate failures only raise an hourly counter.

Nothing here ever holds message text or a stranger's address.
"""

import sqlite3
from typing import Final, Literal

Event = Literal["accepted", "handler_failed", "dropped_unlisted", "gate_failed"]


DAYS: Final = 14


def clear_old(conn: sqlite3.Connection, now: int) -> None:
    """Who has written when is kept for two weeks. A row of tomorrow or later is from a clock that ran ahead: it would
    stay for as long as that clock was wrong."""
    conn.execute(
        "DELETE FROM audit WHERE at < strftime('%Y-%m-%dT%H:%M:%SZ', ?, 'unixepoch') "
        "OR at > strftime('%Y-%m-%dT%H:%M:%SZ', ?, 'unixepoch')",
        (now - DAYS * 86400, now + 86400),
    )


def record(conn: sqlite3.Connection, event: Event, member_id: int | None) -> None:
    """One statement, autocommit. SQLite errors propagate."""
    if event in ("accepted", "handler_failed"):
        conn.execute("INSERT INTO audit (event, member_id) VALUES (?, ?)", (event, member_id))
    else:
        conn.execute(
            "INSERT INTO audit_drop (hour, event, n) VALUES (strftime('%Y-%m-%dT%H', 'now'), ?, 1) "
            "ON CONFLICT (hour, event) DO UPDATE SET n = n + 1",
            (event,),
        )
