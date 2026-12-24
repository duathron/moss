"""Sender allowlist (decision E2): who may talk to moss. Members live in the store."""

import sqlite3
from dataclasses import dataclass
from typing import Literal

from moss.channel import Sender

Role = Literal["parent"]


@dataclass(frozen=True)
class Member:
    """An enrolled member. No address field: the address never leaves the lookup."""

    id: int
    role: Role


class AuthError(Exception):
    """Always raised `from None`; str(exc) is one of the fixed messages here, never an address."""


def member_for(conn: sqlite3.Connection, sender: Sender) -> Member | None:
    """Exact (BINARY) match on channel and address, active members only. Never writes."""
    row = conn.execute(
        "SELECT id, role FROM member WHERE channel = ? AND address = ? AND active = 1",
        (sender.channel, sender.id),
    ).fetchone()
    if row is None:
        return None
    return Member(row[0], row[1])


def parents(conn: sqlite3.Connection) -> dict[int, bool]:
    """Every parent who was ever enrolled, by number, and whether they are active now."""
    rows = conn.execute("SELECT id, active FROM member WHERE role = 'parent' ORDER BY id")
    return {number: bool(active) for number, active in rows}


def add_member(conn: sqlite3.Connection, channel: str, address: str, role: Role) -> Member:
    try:
        cur = conn.execute("INSERT INTO member (channel, address, role) VALUES (?, ?, ?)", (channel, address, role))
    except sqlite3.IntegrityError as exc:
        if getattr(exc, "sqlite_errorname", "") == "SQLITE_CONSTRAINT_UNIQUE":
            raise AuthError("member exists") from None
        raise AuthError("member invalid") from None
    assert cur.lastrowid is not None  # noqa: S101 - an INSERT that succeeded always has a rowid
    return Member(cur.lastrowid, role)


def move_member(conn: sqlite3.Connection, member_id: int, channel: str, address: str) -> None:
    """The same parent somewhere else. The number stays, and with it all that belongs to it. Active members only."""
    try:
        moved = conn.execute(
            "UPDATE member SET channel = ?, address = ? WHERE id = ? AND active = 1", (channel, address, member_id)
        ).rowcount
    except sqlite3.IntegrityError as exc:
        if getattr(exc, "sqlite_errorname", "") == "SQLITE_CONSTRAINT_UNIQUE":
            raise AuthError("member exists") from None
        raise AuthError("member invalid") from None
    if moved == 0:
        raise AuthError("member unknown") from None


def swap_members(conn: sqlite3.Connection, member_id: int, other_id: int) -> None:
    """Two entries were registered the wrong way round, or the other one, disabled, holds what this one needs.

    Both numbers stay, and with them all that belongs to them. Every active one is at Signal afterwards.
    """
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        rows = conn.execute(
            "SELECT id, channel, address, active FROM member WHERE id IN (?, ?)", (member_id, other_id)
        ).fetchall()
        found = {number: (channel, address, bool(active)) for number, channel, address, active in rows}
        if len(found) != 2 or not found[member_id][2]:
            raise AuthError("member unknown") from None
        mine, other = found[member_id], found[other_id]
        if other[0] != "signal" or (other[2] and mine[0] != "signal"):
            raise AuthError("member not at signal") from None
        move = "UPDATE member SET channel = ?, address = ? WHERE id = ?"
        conn.execute(move, ("cli", f"swap {member_id} {other_id}", other_id))  # no two may have the same one
        conn.execute(move, (*other[:2], member_id))
        conn.execute(move, (*mine[:2], other_id))
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise


def has_active(conn: sqlite3.Connection, channel: str) -> bool:
    return conn.execute("SELECT 1 FROM member WHERE channel = ? AND active = 1", (channel,)).fetchone() is not None


def disable_member(conn: sqlite3.Connection, member_id: int) -> None:
    if conn.execute("UPDATE member SET active = 0 WHERE id = ?", (member_id,)).rowcount == 0:
        raise AuthError("member unknown") from None
