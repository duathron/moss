"""What a parent wants to hear at the next date of a kind (part W7-2): "Beim nächsten Schwimmen: ..."."""

import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Final

from moss import chat_forms
from moss.brain import Engine
from moss.briefing import Part

HOW_TEXT: Final = "Das habe ich nicht verstanden. Soll ich es mir nur für dich merken, schreib es mit Doppelpunkt, zum "
HOW_TEXT += "Beispiel: Beim nächsten Schwimmen: Badekappe einpacken"


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    form = chat_forms.read(text, member_id, now)
    return HOW_TEXT if form is not None and form.kind == "next" and form.is_nearly else None


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    return None


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    return None
