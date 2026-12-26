"""The sums of the pilot (part W9-1): how often moss understood, how often it asked for nothing, and what Claude costs.

Only numbers for a whole week and for both parents together: no row tells of a person, a day or a message. moss counts
only while both have agreed, for eight weeks, then it deletes everything. A message that was refused because it is about
health counts as `nobody` and never as a kind of its own.
"""

import logging
import sqlite3
from datetime import datetime
from typing import Final, Literal

from moss import auth
from moss.scheduler import TZ

log = logging.getLogger(__name__)

What = Literal[
    *("code", "claude", "nobody", "down"),  # who has understood a message; `down`: Claude could not be asked
    *("asked", "asked_needless", "taken_back"),
    *("tokens_in", "tokens_out", "slow"),
]
SECONDS: Final = 8 * 7 * 86400  # the end of the pilot, counted from the second yes
SLOW: Final = 10  # an answer that took longer, in seconds


def _began(conn: sqlite3.Connection) -> int | None:
    """When the second parent agreed. None: not both have, or there are no two."""
    agreed = dict(conn.execute("SELECT member_id, agreed_at FROM settling WHERE agreed_at IS NOT NULL").fetchall())
    active = [member for member, is_active in auth.parents(conn).items() if is_active]
    return max(agreed.values()) if len(active) > 1 and all(member in agreed for member in active) else None


def state(conn: sqlite3.Connection, now: int) -> Literal["waits", "counts", "over"]:
    """A yes from the future is no yes: the clock was wrong, and nobody knows when the eight weeks end."""
    began = _began(conn)
    return "waits" if began is None else "counts" if began <= now < began + SECONDS else "over"


def add(conn: sqlite3.Connection, now: int, what: What, n: int = 1) -> None:
    """Counting must never cost an answer: an error here is only logged, by its kind."""
    if n < 1:
        return
    try:
        if state(conn, now) != "counts":
            return
        year, week, _ = datetime.fromtimestamp(now, TZ).isocalendar()
        conn.execute(
            "INSERT INTO pilot_count (week, what, n) VALUES (?, ?, ?) "
            "ON CONFLICT (week, what) DO UPDATE SET n = n + excluded.n",
            (f"{year:04}-{week:02}", what, n),
        )
    except sqlite3.Error as exc:
        log.warning("not counted: %s", type(exc).__name__)


def end(conn: sqlite3.Connection, now: int) -> None:
    """Eight weeks after the second yes nothing is left of it, and nothing if that yes is in the future."""
    conn.execute(
        "DELETE FROM pilot_count WHERE (SELECT max(agreed_at) FROM settling) NOT BETWEEN ? AND ?",
        (now - SECONDS + 1, now),
    )


def wipe(conn: sqlite3.Connection) -> None:
    """A parent has said no."""
    conn.execute("DELETE FROM pilot_count")
