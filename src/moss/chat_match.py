"""Assigns what a parent reports in their own words to the one thing that is stored (part W8-1).

Every hook is called by the core already and says "not mine" until then. `matching` may be imported here.
"""

import sqlite3
from collections.abc import Callable, Sequence
from datetime import date
from typing import TYPE_CHECKING

from moss import brain
from moss.briefing import Part
from moss.memory import Option

if TYPE_CHECKING:
    from moss.late import Knew


def crossed(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew, quote_of: str | None
) -> str | None:
    """For every message that comes over Signal, before anything else. A text is the whole answer to it."""
    return None


def answer(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, options: Sequence[Option], size: int
) -> str | None:
    """Only while a choice waits, before `chat_choice` reads its numbers. None: that one reads the message. To carry
    something out: `confirm.choose` with the places."""
    return None


def while_asked(conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None) -> str | None:
    """Only while a yes or no is asked, before `confirm.answer` reads the message. With a text the question stays."""
    return None


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The last one of `more.first`, before `chat_plans.claim`."""
    return None


def before_receipt(conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None) -> str | None:
    """After `chat_plans.claim`, before a bare `erledigt` settles the reminder asked last. Not after a dropped offer."""
    return None


def handle(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: brain.Engine | None, wish: brain.Wish
) -> str | None:
    """Before `chat_plans.handle`, for `erledigt`, `streichen`, `übergeben` and `verschieben`."""
    return None


def unclear(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    understood: brain.Understood,
) -> str | None:
    """After the run "verstehen": for one of the four intents that `handle` left alone, and for what nobody
    understood."""
    return None


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What the other parent has reported."""
    return None
