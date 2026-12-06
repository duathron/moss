"""The member's own `ja` (decision E6, spec section 4): the only chat path that saves.

`answer` reads the member's pending proposal, consumes it and acts, all in ONE transaction and ONE function. The
proposal is consumed by the member's very next message whatever it says, so no offer lingers and no old `ja` can
save a later offer. A `ja` is a strict literal: no case folding beyond the listed forms, no Unicode normalisation.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from moss import scheduler
from moss.parse import Proposal
from moss.scheduler import TZ, ReminderError

TTL_SECONDS: Final = 600
YES: Final = frozenset({"ja", "Ja", "JA", "ja.", "Ja.", "JA.", "ja!", "Ja!", "JA!"})
NO: Final = frozenset({"nein", "Nein", "NEIN", "nein.", "Nein.", "NEIN.", "nein!", "Nein!", "NEIN!"})

Outcome = Literal["saved", "discarded", "expired", "past", "failed", "dropped", "none"]


@dataclass(frozen=True)
class Answer:
    outcome: Outcome
    due_at: int | None


def answer(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Answer:
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        result = Answer("none", None)
        row = conn.execute("SELECT text, due_at, created_at FROM pending WHERE member_id = ?", (member_id,)).fetchone()
        if row is not None:
            conn.execute("DELETE FROM pending WHERE member_id = ?", (member_id,))  # consumed whatever comes next
            pending_text, due_at, created_at = row
            reply = text.strip()
            if reply in YES:
                if not 0 <= now - created_at <= TTL_SECONDS:
                    result = Answer("expired", None)
                elif due_at <= now:
                    result = Answer("past", None)
                else:
                    try:
                        scheduler.add_reminder(conn, member_id, pending_text, datetime.fromtimestamp(due_at, TZ))
                        result = Answer("saved", due_at)
                    except ReminderError, ValueError, OverflowError:
                        result = Answer("failed", None)
            elif reply in NO:
                result = Answer("discarded", None)
            else:
                result = Answer("dropped", None)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return result


def offer(conn: sqlite3.Connection, member_id: int, proposal: Proposal, now: int) -> None:
    conn.execute(
        "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(member_id) DO UPDATE SET text = excluded.text, due_at = excluded.due_at, "
        "created_at = excluded.created_at",
        (member_id, proposal.text, int(proposal.at.timestamp()), now),
    )
