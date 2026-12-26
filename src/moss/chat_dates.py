"""What a parent says of an appointment, a journey or a stock (part W8-2)."""

import sqlite3
from collections.abc import Callable

from moss import brain
from moss.briefing import Appointment


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """In `more.first`, right before `chat_match.claim`."""
    return None


def beside(conn: sqlite3.Connection, member_id: int, found: Appointment) -> str:
    """Stands behind this appointment in every briefing of this parent, with its own blank before it, or ""."""
    return ""
