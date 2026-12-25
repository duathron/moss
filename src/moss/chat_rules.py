"""Rules of the family, told or offered (part W6-4)."""

import sqlite3
from collections.abc import Callable
from datetime import date

from moss.brain import Engine
from moss.briefing import Part


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    return None


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """The block of the weekly briefing. None: nothing to say."""
    return None
