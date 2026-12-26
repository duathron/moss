"""Plans whose date has moved in the calendar (part W7-2): "nimm 14 mit"."""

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
    return None


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    return None
