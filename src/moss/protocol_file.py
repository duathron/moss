"""The file of the voluntary protocol (`protocol`), and the reported cases for whoever looks after the device.

Beside the database, 0600. Without `brain` and all that belongs to it: `moss.admin` reads here, and a program that loads
those modules leaves byte code behind, which a start with Claude must not find (`access`).
"""

import logging
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

from moss import pilot, store
from moss.scheduler import TZ

log = logging.getLogger(__name__)

KEPT_SECONDS: Final = 7 * 86400
REPORTED_SECONDS: Final = pilot.SECONDS
NOTHING_REPORTED_TEXT: Final = "Nichts gemeldet."
LEFT_OUT: Final = "ausgelassen"
WITHOUT_TEXT: Final = "nicht verstanden, ohne Text"

By = Literal["code", "claude", "nobody", "down", "crossed"]
_BY_TEXTS: Final[dict[By, str]] = {
    "code": "verstanden",
    "claude": "verstanden mit Claude",
    "nobody": "nicht verstanden",
    "down": "nicht verstanden, Claude war nicht erreichbar",
    "crossed": "nicht aufgenommen, hat sich mit einer Nachricht von moss überschnitten",
}
NOT_UNDERSTOOD: Final = ("nobody", "down")
_ASKED: Final = "nachgefragt"
_CLOCK_SECONDS: Final = 86400  # so far a clock may be behind without costing a report

_SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS taking_part (member_id INTEGER PRIMARY KEY) STRICT",
    "CREATE TABLE IF NOT EXISTS note (member_id INTEGER NOT NULL, number INTEGER NOT NULL, at INTEGER NOT NULL, "
    "by TEXT NOT NULL, asked INTEGER NOT NULL, text TEXT, reply TEXT, reported_at INTEGER, "
    "PRIMARY KEY (member_id, number)) STRICT",
)
_DAMAGED: Final = ("SQLITE_CORRUPT", "SQLITE_NOTADB")


# ---- the file ----------------------------------------------------------------------------------------------------


class Missing(Exception):  # noqa: N818 - no error: nobody has switched it on
    pass


def path_of(database: Path) -> Path:
    return database.with_name(f"{database.name}.protokoll")


def path_beside(conn: sqlite3.Connection) -> Path:
    return path_of(Path(next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")))


@contextmanager
def opened(path: Path, *, create: bool = False) -> Iterator[sqlite3.Connection]:
    """One transaction in the file. Raises `Missing` without one, and `StoreError` or `sqlite3.Error`."""
    if not create and not os.path.lexists(path):
        raise Missing
    store._check_dir(path.parent)
    os.close(store._open_file(path, create))
    file = sqlite3.connect(path, autocommit=True, timeout=1.0)
    try:
        for name, value, _ in store.HARDENING:
            file.execute(f"PRAGMA {name}={value}")
        file.execute("PRAGMA temp_store=MEMORY")
        file.execute("BEGIN IMMEDIATE")
        try:
            for table in _SCHEMA:
                file.execute(table)
            before = file.total_changes
            yield file
            file.execute("COMMIT")
        finally:
            if file.in_transaction:
                file.execute("ROLLBACK")
        if file.total_changes > before:
            try:
                file.execute("VACUUM")  # `secure_delete` alone leaves copies, see `store.scrub`
            except sqlite3.Error as exc:
                log.warning("protocol not cleaned, the next change repeats it: %s", type(exc).__name__)
    finally:
        file.close()


def is_on(file: sqlite3.Connection, member_id: int) -> bool:
    return file.execute("SELECT 1 FROM taking_part WHERE member_id = ?", (member_id,)).fetchone() is not None


def delete_old(file: sqlite3.Connection, now: int) -> None:
    """Also what lies in the future: the clock was wrong, and it would stay too long."""
    file.execute(
        "DELETE FROM note WHERE reported_at IS NULL AND at NOT BETWEEN :now - :kept AND :now "
        "OR reported_at NOT BETWEEN :now - :reported AND :now + :clock",
        {"now": now, "kept": KEPT_SECONDS, "reported": REPORTED_SECONDS, "clock": _CLOCK_SECONDS},
    )


def forget_old(conn: sqlite3.Connection, now: int) -> None:
    """In every round of moss, also when nobody writes. A file that is damaged or has other tables is emptied: nobody
    can read it, and nothing in it would ever be deleted. For the same reason too open rights are set back."""
    path = path_beside(conn)
    _shut(path)
    try:
        with opened(path) as file:
            is_ours = _is_ours(file)
            if is_ours:
                delete_old(file, now)
    except Missing:
        return
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorname", "") not in _DAMAGED:
            raise
        is_ours = False
    if not is_ours:
        os.truncate(path, 0)
        log.warning("protocol damaged, emptied")


def _shut(path: Path) -> None:
    """Only a plain file of moss itself; anything else is refused in `opened`."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return
    is_own = stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid() and found.st_nlink == 1
    if is_own and stat.S_IMODE(found.st_mode) != 0o600:
        os.chmod(path, 0o600)
        log.warning("rights of the protocol were wrong, set back")


def _is_ours(file: sqlite3.Connection) -> bool:
    """Has it these tables, as written here, and no others?"""
    found = {sql for (sql,) in file.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")}
    return found == {sql.replace("IF NOT EXISTS ", "") for sql in _SCHEMA}


# ---- its entries ---

_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def cut(text: str, size: int) -> str:
    return text if len(text) <= size else f"{text[: size - 1]}…"


@dataclass(frozen=True, repr=False)
class Entry:
    number: int
    at: int
    by: str
    asked: bool
    text: str | None
    reply: str | None
    reported_at: int | None

    @property
    def is_left_out(self) -> bool:
        return self.text is None

    def lines(self, size: int | None = None, *, is_numbered: bool = True) -> str:
        at = datetime.fromtimestamp(self.at, TZ)
        if self.is_left_out:
            what = [WITHOUT_TEXT if self.by in NOT_UNDERSTOOD else LEFT_OUT]
        else:
            what = [_BY_TEXTS.get(self.by, "unbekannt")]  # type: ignore[call-overload]
        what += [_ASKED] * self.asked + ["gemeldet"] * (is_numbered and self.reported_at is not None)
        head = f"{_WEEKDAYS[at.weekday()]}, {at:%d.%m. %H:%M}: {', '.join(what)}"
        if is_numbered:
            head = f"Nummer {self.number}, {head}"
        if self.is_left_out:
            return head
        texts = (self.text or "", self.reply or "")
        if size is not None:
            texts = tuple(cut(" ".join(text.split()), size) for text in texts)  # type: ignore[assignment]
        return f"{head}\nNachricht: „{texts[0]}“\nAntwort: „{texts[1]}“"


_COLUMNS: Final = "number, at, by, asked, text, reply, reported_at"


def entries(file: sqlite3.Connection, member_id: int) -> list[Entry]:
    rows = file.execute(f"SELECT {_COLUMNS} FROM note WHERE member_id = ? ORDER BY number DESC", (member_id,))  # noqa: S608
    return [Entry(*row) for row in rows]


def reported_text(database: Path, now: datetime | None = None) -> str:
    """Only what was reported, the oldest message first, and not by whom: no number either, for each parent has their
    own."""
    at = int((now or datetime.now(UTC)).timestamp())
    try:
        with opened(path_of(database)) as file:
            rows = file.execute(
                f"SELECT {_COLUMNS} FROM note WHERE text IS NOT NULL AND reported_at BETWEEN ? AND ? "  # noqa: S608
                "ORDER BY at, reported_at",
                (at - REPORTED_SECONDS, at + _CLOCK_SECONDS),
            ).fetchall()
    except Missing:
        rows = []
    except sqlite3.Error:
        raise store.StoreError("protocol unreadable") from None
    return "\n\n".join(Entry(*row).lines(is_numbered=False) for row in rows) or NOTHING_REPORTED_TEXT
