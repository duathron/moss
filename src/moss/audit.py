"""Audit log: one row per member message; strangers and gate failures only raise an hourly counter.

Nothing here ever holds message text or a stranger's address.
"""

import sqlite3
from typing import Literal

Event = Literal["accepted", "handler_failed", "dropped_unlisted", "gate_failed"]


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
