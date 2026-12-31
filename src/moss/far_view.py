"""The far view: twice a year, questions about the next 18 months (part W6-6).

`scheduler.far_due` knows when, `thinking.far_view` asks Claude and drops what may not be shown, `keep` holds what is
left as an offer to both parents. It goes away by itself unless one of them writes `behalte`.
"""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Final

from moss import keep, memory
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.lookahead import Calendar, shared_calendar
from moss.structure import numbered
from moss.thinking import _MONTHS, Cause, Point

log = logging.getLogger(__name__)

KEPT: Final = timedelta(days=13)  # an offer that is older goes with the next outlook: on the second Sunday after it
HEADING: Final = "Ein weiter Blick, anderthalb Jahre voraus. Zu tun ist jetzt nichts"
CLOSING: Final = "Aufheben: behalte {number}. Dann spreche ich es {when} wieder an."


def look(
    conn: sqlite3.Connection,
    think: Callable[[sqlite3.Connection, Calendar, int], Sequence[Point] | Cause],
    today: date,
    now: int,
) -> None:
    """One call. Only a run that leaves something for the parents counts, else the next Sunday tries again."""
    points = think(conn, shared_calendar(conn, today), now)
    if isinstance(points, str) or not points:
        log.warning("far view failed: %s", points or "nothing left")
        return
    with memory._transaction(conn):
        keep.offer_points(conn, points, now)
        memory.set_marker(conn, "far", today.isoformat())


def _month(month: date, today: date) -> str:
    """With the year only if the same month comes before it."""
    is_near = (month.year - today.year) * 12 + month.month - today.month < 12
    return _MONTHS[month.month - 1] + ("" if is_near else f" {month.year}")


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What this parent has not had yet. Whoever gets the briefing only on Monday finds it there."""
    points = [
        one for one in keep.thoughts(conn, member_id) if (one.origin, one.state, one.told) == ("far", "offered", 0)
    ]
    if not points:
        return None
    example = next((one for one in points if one.month is not None), points[0])
    when = "nächsten Sonntag" if example.month is None else f"im {_month(example.month, today)}"
    lines = tuple(
        Line(numbered(quote(one.text) + (f", {_month(one.month, today)}" if one.month else ""), one.number), one.number)
        for one in points
    )
    closing = CLOSING.format(number=example.number, when=when)
    return Part(HEADING, lines, closing, sent=lambda shown: keep.told(conn, member_id, shown, today))
