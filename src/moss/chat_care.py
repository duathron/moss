"""The days on which nobody is there for the children (part W6-5)."""

import sqlite3
from collections.abc import Callable
from datetime import date

from moss.brain import Engine
from moss.briefing import Part
from moss.keep import Done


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


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    return ""
