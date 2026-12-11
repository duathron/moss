"""SQLite store: WAL, hardened, private file, append-only expand/contract migrations.

Migration rule (expand/contract): a migration only adds. Removing or renaming something
comes in a later migration, after no code reads the old shape. Applied migrations are never
edited (pinned by a test); the schema version is `PRAGMA user_version`.
"""

import errno
import os
import sqlite3
import stat
from pathlib import Path
from typing import Final

MIN_SQLITE: Final = (3, 51, 3)  # sqlite.org/wal.html: WAL-reset bug in 3.7.0 to 3.51.2, fixed in 3.51.3
MOSS_APP_ID: Final = 0x6D6F7373  # ASCII "moss"
MIGRATIONS: Final[tuple[tuple[str, ...], ...]] = (
    (
        "CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT",
        f"PRAGMA application_id = {MOSS_APP_ID}",
    ),
    (
        """CREATE TABLE member (
  id INTEGER PRIMARY KEY,
  channel TEXT NOT NULL CHECK (channel IN ('cli', 'signal')),
  address TEXT NOT NULL CHECK (length(address) BETWEEN 1 AND 256 AND instr(address, char(0)) = 0),
  role TEXT NOT NULL CHECK (role IN ('parent')),
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  UNIQUE (channel, address)
) STRICT""",
        """CREATE TABLE audit (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  event TEXT NOT NULL CHECK (event IN ('accepted', 'handler_failed')),
  member_id INTEGER NOT NULL REFERENCES member(id)
) STRICT""",
        """CREATE TABLE audit_drop (
  hour TEXT NOT NULL,
  event TEXT NOT NULL CHECK (event IN ('dropped_unlisted', 'gate_failed')),
  n INTEGER NOT NULL CHECK (n >= 1),
  PRIMARY KEY (hour, event)
) STRICT""",
    ),
    (
        """CREATE TABLE reminder (
  id INTEGER PRIMARY KEY,
  member_id INTEGER NOT NULL REFERENCES member(id),
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
  due_at INTEGER NOT NULL CHECK (due_at BETWEEN 0 AND 253402300799),
  claimed_at INTEGER,
  done_at INTEGER,
  outcome TEXT CHECK (outcome IN ('sent', 'member_inactive')),
  CHECK ((done_at IS NULL) = (outcome IS NULL))
) STRICT""",
        "CREATE INDEX reminder_open ON reminder (due_at, id) WHERE done_at IS NULL",
    ),
    (
        """CREATE TABLE pending (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
  due_at INTEGER NOT NULL CHECK (due_at BETWEEN 0 AND 253402300799),
  created_at INTEGER NOT NULL CHECK (created_at >= 0)
) STRICT""",
    ),
    (
        """CREATE TABLE member_state (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  paused_at INTEGER CHECK (paused_at IS NULL OR paused_at BETWEEN 0 AND 253402300799),
  greeted_at INTEGER CHECK (greeted_at IS NULL OR greeted_at >= 0)
) STRICT""",
    ),
    (
        """CREATE TABLE receipt (
  reminder_id INTEGER PRIMARY KEY REFERENCES reminder(id),
  kind TEXT NOT NULL CHECK (kind IN ('done', 'later')),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799)
) STRICT""",
        """CREATE TABLE nudge (
  reminder_id INTEGER PRIMARY KEY REFERENCES reminder(id),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799)
) STRICT""",
        "CREATE INDEX reminder_sent ON reminder (done_at) WHERE outcome = 'sent'",
    ),
)


HARDENING: Final = (  # (pragma, value to set, value read back)
    ("trusted_schema", "OFF", 0),
    ("cell_size_check", "ON", 1),
    ("secure_delete", "ON", 1),
    ("foreign_keys", "ON", 1),
    ("synchronous", "FULL", 2),
)


class StoreError(Exception):
    """str(exc) is always one of the fixed messages in this module: never a path or data."""


def _message_for(exc: sqlite3.Error) -> str:
    name = getattr(exc, "sqlite_errorname", None) or ""
    if name == "SQLITE_NOTADB":
        return "not a moss database"
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return "database busy"
    if name == "SQLITE_FULL":
        return "disk full"
    if name.startswith("SQLITE_READONLY"):
        return "database read-only"
    return "database error"


def _check_dir(directory: Path) -> None:
    try:
        st = os.stat(directory)
    except OSError:
        raise StoreError("database directory missing") from None
    if not stat.S_ISDIR(st.st_mode):
        raise StoreError("database directory missing")
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise StoreError("database directory permissions too open")


def _open_file(path: Path, create: bool) -> int:
    """Open the file once, check everything on that one descriptor, return it (caller closes)."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise StoreError("database path is a symlink") from None
        if exc.errno == errno.ENOENT and not create:
            raise StoreError("database missing") from None
        raise StoreError("database file unusable") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise StoreError("database file unusable")
        if st.st_mode & 0o7077:
            raise StoreError("database file permissions too open")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _check_header(fd: int, path: Path) -> None:
    """Decide from the open descriptor, before SQLite touches anything, whether this may be our file.

    Ownership lives in the main file only (migration 1 commits `application_id` before WAL mode starts),
    so moss's own database always identifies itself. Anything else is refused if it has a non-empty
    sidecar, because SQLite would replay or discard that sidecar on connect and so change the file.
    """
    head = os.pread(fd, 100, 0)
    # a header shorter than 72 bytes has no bytes 68:72, so it reads as application_id 0 and is not ours
    ours = head[:16] == b"SQLite format 3\x00" and int.from_bytes(head[68:72], "big") == MOSS_APP_ID
    if not ours:
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                # lstat: a symlink counts as present (its size is the length of its target, never 0)
                size = os.lstat(f"{path}{suffix}").st_size
            except OSError:
                continue
            if size > 0:
                raise StoreError("not a moss database")
        if os.fstat(fd).st_size != 0:
            raise StoreError("not a moss database")


def _check_owner(conn: sqlite3.Connection) -> int:
    """Plain reads only. Refuse a file that is not ours or not understood; return its schema version."""
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    a = conn.execute("PRAGMA application_id").fetchone()[0]
    if v < 0:
        raise StoreError("database schema invalid")
    if v > len(MIGRATIONS):
        raise StoreError("database schema is newer than this moss")
    if v == 0 and (a != 0 or conn.execute("SELECT count(*) FROM sqlite_schema").fetchone()[0] > 0):
        raise StoreError("not a moss database")
    if v > 0 and a != MOSS_APP_ID:
        raise StoreError("not a moss database")
    return v


def open_store(path: Path, *, create: bool = True) -> sqlite3.Connection:
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise StoreError("sqlite too old")
    _check_dir(path.parent)
    fd = _open_file(path, create)
    conn: sqlite3.Connection | None = None
    try:
        _check_header(fd, path)
        conn = sqlite3.connect(path, autocommit=True, timeout=5.0)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        for name, value, expected in HARDENING:
            conn.execute(f"PRAGMA {name}={value}")
            if conn.execute(f"PRAGMA {name}").fetchone()[0] != expected:
                raise StoreError("database error")
        if conn.getconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE) is not True:
            raise StoreError("database error")
        if _check_owner(conn) == 0:
            migrate(conn)  # still in rollback-journal mode: the main file gets application_id first
        if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise StoreError("wal mode unavailable")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise StoreError("database damaged")
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise StoreError(_message_for(exc)) from exc
    except BaseException:
        if conn is not None:
            conn.close()
        raise
    finally:
        os.close(fd)
    try:
        migrate(conn)
    except sqlite3.Error as exc:
        conn.close()
        raise StoreError(_message_for(exc)) from exc
    except BaseException:
        conn.close()
        raise
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        v = _check_owner(conn)
        if v < len(MIGRATIONS):
            for migration in MIGRATIONS[v:]:
                for statement in migration:
                    conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(MIGRATIONS)
