"""The file that says "moss works" (part V14): a small job outside reads it and tells somebody if it gets old.

A sign means: this round has run to its end, Signal has answered lately, and the database can be written. What `notify`
catches for one step does not count, or one message that is stuck or one damaged entry would make moss look dead.
"""

import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final

log = logging.getLogger(__name__)

SETTLED_SECONDS: Final = 120  # a moss that crashes again and again gives no sign


def is_taken(path: Path, db: Path) -> bool:
    """Would the sign replace the database, a file beside it that belongs to it, or anything that is no such sign?"""
    for one in (path, path.with_name(f"{path.name}.new")):
        is_beside = one.parent.resolve() == db.parent.resolve()
        if is_beside and one.name.casefold().startswith(db.name.casefold()):
            return True
        if one.exists() and not (one.is_file() and re.fullmatch(b"[0-9]*\\n?", one.read_bytes())):
            return True
    return False


def after(
    tick: Callable[[], None],
    conn: sqlite3.Connection,
    is_connected: Callable[[], bool],
    path: Path,
    now: Callable[[], datetime],
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[], None]:
    """The same round, and then the sign. Errors of the round go on as before, errors of the sign stop nothing."""
    start, last = clock(), ""

    def round_and_sign() -> None:
        nonlocal last
        tick()
        if clock() - start < SETTLED_SECONDS or not is_connected():
            return
        try:
            _write_something(conn)
            _replace(path, f"{int(now().timestamp())}\n")
        except Exception as exc:
            if type(exc).__name__ != last:  # not every 30 seconds
                last = type(exc).__name__
                log.warning("no sign of life: %s", last)
            return
        last = ""

    return round_and_sign


def _write_something(conn: sqlite3.Connection) -> None:
    """A round without work does not notice that the disk is full. The version is set to what it is: that writes a page,
    which an `UPDATE` without a change does not."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        [(version,)] = conn.execute("PRAGMA user_version").fetchall()
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _replace(path: Path, line: str) -> None:
    """Whoever reads it finds the old time or the new one, never a half."""
    new = path.with_name(f"{path.name}.new")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, line.encode("ascii"))
    finally:
        os.close(fd)
    os.replace(new, path)
