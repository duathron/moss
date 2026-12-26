"""Per-member state (part 1c-3): the two-hour pause and the one-time greeting.

The table stores the pause START, not its end: one rule serves both clock directions. A step back to before the
start ends the pause at once; a step back inside the pause stretches it by at most the step. The only table
written here is `member_state`. Nothing here logs a text, an address or an id.
"""

import sqlite3
import unicodedata
from typing import Final, Literal

PAUSE_SECONDS: Final = 7200

Command = Literal["pause", "weiter", "done"]

_PAUSE_WORDS: Final = frozenset({"pause", "stopp", "stop"})
_DONE_WORDS: Final = frozenset({"erledigt", "ok", "okay", "gemacht"})
_SEPARATORS: Final = ",.!"
_POLITE: Final = "bitte"


def _cut(t: str) -> str:
    """`t` without trailing whitespace and `,.!`: one backwards walk, one slice (linear)."""
    i = len(t)
    while i > 0 and (t[i - 1].isspace() or t[i - 1] in _SEPARATORS):
        i -= 1
    return t[:i]


def normalize(text: str) -> str:
    """NFKC, trimmed, casefolded, without trailing `,.!` and without a `bitte` that follows a separator (linear)."""
    t = _cut(unicodedata.normalize("NFKC", text).strip().casefold())
    if t.endswith(_POLITE):
        head = t[: -len(_POLITE)]
        if head and _cut(head) != head:  # a separator stands before `bitte`
            t = _cut(head)
    return t


def command(text: str) -> Command | None:
    """An exact command word, optionally followed by `bitte`; anything else is not a command."""
    t = normalize(text)
    if t in _PAUSE_WORDS:
        return "pause"
    if t == "weiter":
        return "weiter"
    if t in _DONE_WORDS:
        return "done"
    return None


def live(paused_at: int | None, now: int) -> bool:
    return paused_at is not None and paused_at <= now < paused_at + PAUSE_SECONDS


def pause(conn: sqlite3.Connection, member_id: int, now: int) -> int:
    """Start (or renew, never extend) the pause. Returns its end."""
    conn.execute(
        "INSERT INTO member_state (member_id, paused_at) VALUES (?, ?) "
        "ON CONFLICT(member_id) DO UPDATE SET paused_at = excluded.paused_at",
        (member_id, now),
    )
    return now + PAUSE_SECONDS


def resume(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """End the pause. True only if a live pause was ended; a stale value is cleared too."""
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        row = conn.execute("SELECT paused_at FROM member_state WHERE member_id = ?", (member_id,)).fetchone()
        old = None if row is None else row[0]
        conn.execute("UPDATE member_state SET paused_at = NULL WHERE member_id = ?", (member_id,))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise
    return live(old, now)


def paused_until(conn: sqlite3.Connection, member_id: int, now: int) -> int | None:
    """The end of a live pause, else None."""
    row = conn.execute("SELECT paused_at FROM member_state WHERE member_id = ?", (member_id,)).fetchone()
    if row is not None and live(row[0], now):
        return row[0] + PAUSE_SECONDS
    return None


def first_contact(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """True exactly once per member: the call that marks the greeting."""
    cur = conn.execute(
        "INSERT INTO member_state (member_id, greeted_at) VALUES (?, ?) "
        "ON CONFLICT(member_id) DO UPDATE SET greeted_at = excluded.greeted_at WHERE member_state.greeted_at IS NULL",
        (member_id, now),
    )
    return cur.rowcount == 1


def is_greeted(conn: sqlite3.Connection, member_id: int) -> bool:
    """Has this member got the greeting? Changes nothing."""
    row = conn.execute("SELECT greeted_at FROM member_state WHERE member_id = ?", (member_id,)).fetchone()
    return row is not None and row[0] is not None
