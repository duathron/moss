"""Shared world of the 1c-2 tests: a real file store, two members, a second connection for reads."""

import sqlite3
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from moss import chat_enter, chat_family, chat_plans
from moss.parse import Proposal
from moss.scheduler import TZ
from moss.store import open_store

NOW = 1_800_000_000  # 2027-01-15 09:00 Berlin, a Friday
NOW_DT = datetime.fromtimestamp(NOW, TZ)
DUE = int(datetime(2027, 1, 16, 15, 0, tzinfo=TZ).timestamp())  # Sa, 16.01.2027 15:00 Berlin
TEXT = "den Zahnarzt"
SENTENCE = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
M1 = 7351
M2 = 7352

YES_LITERALS = ("ja", "Ja", "JA", "ja.", "Ja.", "JA.", "ja!", "Ja!", "JA!")
NO_LITERALS = ("nein", "Nein", "NEIN", "nein.", "Nein.", "NEIN.", "nein!", "Nein!", "NEIN!")


class World:
    """`greeted=True` (the default) marks both members as already greeted, so the 1c-2 reply texts stay bare, and their
    first two weeks as long over."""

    def __init__(self, tmp_path: Path, *, greeted: bool = True) -> None:
        chat_plans._states.clear()  # what moss knows only in memory belongs to one store
        chat_plans._newer.clear()
        chat_family._halves.clear()
        chat_enter._halves.clear()
        d = tmp_path / "d"
        d.mkdir(mode=0o700, exist_ok=True)
        self.path = d / "m.db"
        self.conn = open_store(self.path)
        self.conn.execute("PRAGMA synchronous = OFF")  # speed only; `test_store.py` looks after the durability
        self.conn.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
        self.conn.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'other', 'parent')")
        if greeted:
            self.conn.execute("INSERT INTO member_state (member_id, greeted_at) VALUES (7351, 0)")
            self.conn.execute("INSERT INTO member_state (member_id, greeted_at) VALUES (7352, 0)")
            self.conn.execute("INSERT INTO settling (member_id, begun_at) VALUES (7351, 0), (7352, 0)")
        self.reader = sqlite3.connect(self.path, autocommit=True)

    def reminders(self) -> list[tuple[int, str, int]]:
        return self.reader.execute("SELECT member_id, text, due_at FROM reminder ORDER BY id").fetchall()

    def pending(self) -> list[tuple[int, str, int, int]]:
        return self.reader.execute(
            "SELECT member_id, text, due_at, created_at FROM pending ORDER BY member_id"
        ).fetchall()

    def state(self, member: int = M1) -> tuple[int | None, int | None] | None:
        """(paused_at, greeted_at) of the member, or None without a row."""
        return self.reader.execute(
            "SELECT paused_at, greeted_at FROM member_state WHERE member_id = ?", (member,)
        ).fetchone()

    def close(self) -> None:
        self.reader.close()
        self.conn.close()


def proposal(due: int = DUE, text: str = TEXT) -> Proposal:
    return Proposal(datetime.fromtimestamp(due, TZ), text)


MUSTER = "Zahnarzt Muster"


def put_row(
    conn: sqlite3.Connection,
    rid: int,
    done_at: int | None,
    *,
    member: int = M1,
    text: str = MUSTER,
    outcome: str = "sent",
) -> None:
    """A reminder row as the scheduler leaves it: done at `done_at` with `outcome`; `done_at=None` is still open."""
    conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at, done_at, outcome) VALUES (?, ?, ?, ?, ?, ?)",
        (rid, member, text, done_at or 0, done_at, None if done_at is None else outcome),
    )


def under(text: str, heading: str) -> list[str]:
    """The lines of the part with this heading, without their bullets. Nothing if there is no such part."""
    found = [part.split("\n") for part in text.split("\n\n")]
    return [line.removeprefix("• ") for lines in found if lines[0] == heading for line in lines[1:]]


def lines_of(blocks: Iterable[Any]) -> list[str]:
    """What the extra blocks of a briefing add to it, line by line, with their headings."""
    found: list[str] = []
    for one in blocks:
        lines = [one] if isinstance(one, str) else [one.heading, *one.lines, getattr(one, "closing", None)]
        found += [getattr(line, "text", line) for line in lines if line]
    return found
