"""What moss knows, in the chat (part V9): the places where `chat.py` calls this file.

They are empty until V9 fills them (part V4b made them); `chat.py` stays as it is.

Nothing here calls `confirm.answer`: `chat.py` has done so before, and after an error it brings an offer back.
"""

import sqlite3
from collections.abc import Callable, Sequence
from typing import Final

from moss import brain, confirm
from moss.cli_text import NOT_YET_TEXT

# What Claude may understand that this file answers. `chat.py` takes the owner of every intent from here.
INTENTS: Final = ("wissen eintragen", "wissen zeigen", "vergessen")


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself, after `chat_plans.claim`. None: not ours.

    A bare `ja` or `nein` and the fixed words never come here. The rest is as in `chat_plans.claim`.
    """
    return None


def handle(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    wish: brain.Wish,
) -> str:
    """The answer to an intent of `INTENTS` that Claude understood. It never changes anything without a `ja`.

    It may store a question with `confirm.ask`. If it raises, that question is gone again.
    """
    return NOT_YET_TEXT


def ask_word(
    conn: sqlite3.Connection, member_id: int, words: Sequence[str], question_open: bool, now: int
) -> str | None:
    """A question below the reply about one of the words the filter did not know, as typed.

    Called once for every message that got past the filter, also with no word. `question_open`: the reply
    itself asks something, or an offer or a question of this parent waits. Then ask nothing: a new question would take
    the place of that one, and a `ja` would answer the wrong thing.

    The words are from a message of this parent, so they are private to this parent: never show or store them for both.
    """
    return None


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """As `chat_plans.after`, and only if that one had nothing to say."""
    return None


def is_command(text: str) -> bool:
    """Would this file take the message by its text alone? Reads no database and changes nothing."""
    return False


def stop_asking(conn: sqlite3.Connection, member_id: int) -> None:
    """End the open round of questions for this member."""
