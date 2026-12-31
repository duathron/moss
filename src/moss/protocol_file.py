"""The file of the voluntary protocol (`protocol`), the one of the feedback (`feedback`), and what whoever looks after
the device reads of both.

Two files: a version of moss from before the feedback empties a protocol with a table that it does not know.

Beside the database, 0600. Without `brain` and all that belongs to it: `moss.admin` reads here, and a program that loads
those modules leaves byte code behind, which a start with Claude must not find (`access`).
"""

import logging
import os
import sqlite3
import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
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
_FEEDBACK_SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS told (member_id INTEGER PRIMARY KEY) STRICT",
    "CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY, member_id INTEGER NOT NULL, number INTEGER NOT NULL, "
    "at INTEGER NOT NULL, version TEXT NOT NULL, text TEXT NOT NULL, confidential INTEGER NOT NULL, about TEXT, "
    "beside TEXT, seen INTEGER NOT NULL DEFAULT 0, UNIQUE (member_id, number)) STRICT",
)
_DAMAGED: Final = ("SQLITE_CORRUPT", "SQLITE_NOTADB")


# ---- the file ----------------------------------------------------------------------------------------------------


class Missing(Exception):  # noqa: N818 - no error: nobody has switched it on
    pass


def path_of(database: Path) -> Path:
    return database.with_name(f"{database.name}.protokoll")


def feedback_path_of(database: Path) -> Path:
    return database.with_name(f"{database.name}.feedback")


def path_beside(conn: sqlite3.Connection) -> Path:
    return path_of(_database(conn))


def _database(conn: sqlite3.Connection) -> Path:
    return Path(next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main"))


@contextmanager
def opened(path: Path, *, create: bool = False, schema: Sequence[str] = _SCHEMA) -> Iterator[sqlite3.Connection]:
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
            for table in schema:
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
    _forget_in(path_beside(conn), _SCHEMA, delete_old, now)


def forget_old_feedback(conn: sqlite3.Connection, now: int) -> None:
    """The same for the feedback."""
    _forget_in(feedback_path_of(_database(conn)), _FEEDBACK_SCHEMA, _delete_old_feedback, now)


def _forget_in(path: Path, schema: Sequence[str], delete: Callable[[sqlite3.Connection, int], None], now: int) -> None:
    _shut(path)
    try:
        with opened(path, schema=schema) as file:
            # one damaged page can lie where nothing else here looks, and then every message fails on it
            is_ours = _is_ours(file, schema) and file.execute("PRAGMA quick_check(1)").fetchall() == [("ok",)]
            if is_ours:
                delete(file, now)
    except Missing:
        return
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorname", "") not in _DAMAGED:
            raise
        is_ours = False
    if not is_ours:
        os.truncate(path, 0)
        log.warning("protocol or feedback damaged, emptied")


def _shut(path: Path) -> None:
    """Only a plain file of moss itself; anything else is refused in `opened`."""
    try:
        found = os.lstat(path)
    except FileNotFoundError:
        return
    is_own = stat.S_ISREG(found.st_mode) and found.st_uid == os.getuid() and found.st_nlink == 1
    if is_own and stat.S_IMODE(found.st_mode) != 0o600:
        os.chmod(path, 0o600)
        log.warning("rights of the protocol or the feedback were wrong, set back")


def _is_ours(file: sqlite3.Connection, schema: Sequence[str]) -> bool:
    """Has it these tables, as written here, and no others?"""
    found = {sql for (sql,) in file.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")}
    return found == {sql.replace("IF NOT EXISTS ", "") for sql in schema}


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


def _reported(database: Path, at: int) -> str:
    """Only what was reported, the oldest message first, and not by whom: no number either, for each parent has their
    own."""
    try:
        with opened(path_of(database)) as file:
            rows = file.execute(
                f"SELECT {_COLUMNS} FROM note WHERE text IS NOT NULL AND reported_at BETWEEN ? AND ? "  # noqa: S608
                "ORDER BY at, reported_at",
                (at - REPORTED_SECONDS, at + _CLOCK_SECONDS),
            ).fetchall()
    except Missing:
        rows = []
    return "\n\n".join(Entry(*row).lines(is_numbered=False) for row in rows)


# ---- the feedback ---


@dataclass(frozen=True, repr=False)
class Feedback:
    """`id`: its number for whoever looks after the device. `number`: the one for its parent, who counts from 1.
    `about`: how moss took the message before it, without a word of the family; None if there is nothing to say.
    `beside`: that message, if the parent wanted it so."""

    id: int
    number: int
    at: int
    version: str
    text: str
    is_confidential: bool
    about: str | None
    beside: str | None

    @property
    def when(self) -> str:
        at = datetime.fromtimestamp(self.at, TZ)
        return f"{_WEEKDAYS[at.weekday()]}, {at:%d.%m. %H:%M}"

    def lines(self) -> str:
        mark = f" {CONFIDENTIAL}" if self.is_confidential else ""
        said = [f"Nummer {self.id}, {self.when}, Version {self.version}{mark}", f"„{self.text}“"]
        said.append(f"Nachricht davor: {self.about or 'nichts bekannt'}")
        said += [f"Sie lautete: „{self.beside}“"] if self.beside is not None else []
        return "\n".join(said)


CONFIDENTIAL: Final = "(vertraulich, bitte nicht weitergeben)"
_FEEDBACK_COLUMNS: Final = "id, number, at, version, text, confidential, about, beside"
_IS_KEPT: Final = "at BETWEEN :now - :kept AND :now + :clock"


def _kept(now: int) -> dict[str, int]:
    return {"now": now, "kept": REPORTED_SECONDS, "clock": _CLOCK_SECONDS}


def _delete_old_feedback(file: sqlite3.Connection, now: int) -> None:
    file.execute(f"DELETE FROM feedback WHERE NOT ({_IS_KEPT})", _kept(now))  # noqa: S608


@contextmanager
def _opened_feedback(database: Path, *, create: bool = False) -> Iterator[sqlite3.Connection]:
    with opened(feedback_path_of(database), create=create, schema=_FEEDBACK_SCHEMA) as file:
        yield file


def add_feedback(
    conn: sqlite3.Connection,
    member_id: int,
    now: int,
    version: str,
    text: str,
    about: str | None,
    *,
    confidential: bool,
) -> tuple[int, bool]:
    """Its number for this parent, and whether it is the first one ever."""
    with _opened_feedback(_database(conn), create=True) as file:
        [(number,)] = file.execute(
            "INSERT INTO feedback (member_id, number, at, version, text, confidential, about) "
            "SELECT ?1, (SELECT ifnull(max(number), 0) + 1 FROM feedback WHERE member_id = ?1), ?2, ?3, ?4, ?5, ?6 "
            "RETURNING number",
            (member_id, now - now % 60, version, text, confidential, about),
        ).fetchall()
        is_first = file.execute("INSERT OR IGNORE INTO told VALUES (?)", (member_id,)).rowcount == 1
    return number, is_first


def lay_beside(conn: sqlite3.Connection, member_id: int, number: int, text: str) -> bool:
    return _change_feedback(conn, "UPDATE feedback SET beside = ?3", member_id, number, text)


def delete_feedback(conn: sqlite3.Connection, member_id: int, number: int) -> bool:
    return _change_feedback(conn, "DELETE FROM feedback", member_id, number)


def _change_feedback(conn: sqlite3.Connection, what: str, member_id: int, number: int, *more: str) -> bool:
    """False: there is none with this number."""
    try:
        with _opened_feedback(_database(conn)) as file:
            sql = f"{what} WHERE member_id = ?1 AND number = ?2"
            return file.execute(sql, (member_id, number, *more)).rowcount == 1
    except Missing:
        return False


def feedback_of(conn: sqlite3.Connection, member_id: int, now: int) -> list[Feedback]:
    """That of this parent, the latest first."""
    sql = f"SELECT {_FEEDBACK_COLUMNS} FROM feedback WHERE member_id = :member AND {_IS_KEPT} ORDER BY number DESC"  # noqa: S608
    try:
        with _opened_feedback(_database(conn)) as file:
            return [Feedback(*row) for row in file.execute(sql, {"member": member_id, **_kept(now)})]
    except Missing:
        return []


# ---- for whoever looks after the device ---


def _all_feedback(database: Path, at: int, *, is_to_share: bool) -> str:
    """That of both parents, the latest first, and from now on it counts as seen."""
    sql = f"SELECT {_FEEDBACK_COLUMNS} FROM feedback WHERE {_IS_KEPT} ORDER BY id DESC"  # noqa: S608
    try:
        with _opened_feedback(database) as file:
            found = [Feedback(*row) for row in file.execute(sql, _kept(at))]
            file.execute("UPDATE feedback SET seen = 1 WHERE seen = 0")
    except Missing:
        return ""
    shown = [one for one in found if not (is_to_share and one.is_confidential)]
    parts = [one.lines() for one in shown]
    if (left := len(found) - len(shown)) > 0:
        parts.append(f"Vertraulich und hier ausgelassen: {left}")
    return "\n\n".join([FEEDBACK_HEAD, *parts]) if parts else ""


FEEDBACK_HEAD: Final = "Feedback, das neueste zuerst. Namen sind ersetzt."
REPORTED_HEAD: Final = "Aus dem Protokoll gemeldet:"
FEEDBACK_UNREADABLE_TEXT: Final = "Das Feedback ist nicht lesbar."
REPORTED_UNREADABLE_TEXT: Final = "Was aus dem Protokoll gemeldet ist, ist nicht lesbar."


def reported_text(database: Path, now: datetime | None = None, *, is_to_share: bool = False) -> str:
    """The feedback, then what was reported from the protocol, and of neither who it was. `is_to_share`: without the
    confidential feedback, for whoever repairs moss. If one of the two files is unreadable, the other one is read."""
    at = int((now or datetime.now(UTC)).timestamp())
    feedback = reported = None
    with suppress(sqlite3.Error, store.StoreError):
        feedback = _all_feedback(database, at, is_to_share=is_to_share)
    with suppress(sqlite3.Error, store.StoreError):
        reported = _reported(database, at)
    if feedback is None and reported is None:
        raise store.StoreError("feedback and protocol unreadable")
    parts = [FEEDBACK_UNREADABLE_TEXT if feedback is None else feedback]
    if reported:
        parts += [REPORTED_HEAD if parts[0] else "", reported]
    elif reported is None:
        parts.append(REPORTED_UNREADABLE_TEXT)
    return "\n\n".join(filter(None, parts)) or NOTHING_REPORTED_TEXT


def feedback_count(database: Path, now: datetime | None = None) -> str:
    """One line for `mossd status`, or nothing."""
    at = int((now or datetime.now(UTC)).timestamp())
    sql = f"SELECT count(*), ifnull(sum(seen = 0), 0) FROM feedback WHERE {_IS_KEPT}"  # noqa: S608
    try:
        with _opened_feedback(database) as file:
            [(count, new)] = file.execute(sql, _kept(at)).fetchall()
    except Missing:
        return ""
    except sqlite3.Error:
        raise store.StoreError("feedback unreadable") from None
    return f"{count} in den letzten acht Wochen, {new or 'nichts'} neu. Lesen: sudo mossd reports" if count else ""
