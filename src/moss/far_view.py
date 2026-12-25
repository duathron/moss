"""The far view: twice a year, questions about the next 18 months (part W6-6)."""

import sqlite3
from datetime import date

from moss.briefing import Part


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """The block of the weekly briefing. None: nothing to say."""
    return None
