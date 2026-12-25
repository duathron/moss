"""Questions about what moss has stored (part W6-3)."""

import sqlite3
from collections.abc import Callable

from moss.brain import Engine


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
