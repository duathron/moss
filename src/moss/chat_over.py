"""No sentence is lost, and what is over is asked about once (part W8-4)."""

import sqlite3
from datetime import date

from moss.briefing import Part


def offer(conn: sqlite3.Connection, member_id: int, text: str, now: int, reason: str) -> str | None:
    """Below the answer to a message that nobody understood. `reason`: as in `chat.WHY_TEXTS`. It may store a
    question."""
    return None


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What is still open after the day of a plan."""
    return None


def expired(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """A message of its own while `confirm.lapsed` has an offer. Once it is out, the offer is deleted."""
    return None


def greeting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """A message of its own before the first morning briefing, for a parent who has never written. It counts as greeted
    then."""
    return None
