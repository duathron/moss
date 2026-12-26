"""Steps that wait for somebody else (part W7-1): "37 wartet auf den Handwerker, bis Freitag"."""

import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Final

from moss import chat_forms
from moss.brain import Engine
from moss.briefing import Part

HOW_TEXT: Final = "Das habe ich nicht verstanden. Schreib es so, jeden Schritt einzeln: {n} wartet auf …, bis …"


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    form = chat_forms.read(text, member_id, now)
    if form is None or form.kind != "wait" or not form.is_nearly:
        return None
    return HOW_TEXT.format(n=form.number)


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    return None
