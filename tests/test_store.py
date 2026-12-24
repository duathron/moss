import errno
import hashlib
import os
import re
import sqlite3
import stat
import threading
import warnings
from collections.abc import Callable
from datetime import date, time
from pathlib import Path

import pytest

from moss import confirm, store
from moss.channel import Outbound
from moss.scheduler import tick
from moss.store import MOSS_APP_ID, StoreError, open_store

N = len(store.MIGRATIONS)  # schema version after all migrations; derived, never hard-coded


def mode(p: Path | str) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


def rows_in(c: sqlite3.Connection, table: str) -> object:
    return scalar(c, "SELECT count(*) FROM :table".replace(":table", f'"{table}"'))


def scalar(c: sqlite3.Connection, sql: str) -> object:
    return c.execute(sql).fetchone()[0]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fresh(tmp_path: Path) -> Path:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    return d / "m.db"


def refused(p: Path, message: str) -> StoreError:
    with pytest.raises(StoreError) as info:
        open_store(p)
    assert str(info.value) == message
    return info.value


class Proxy:
    """Connection wrapper: rewrites chosen statements, counts close()."""

    def __init__(
        self, conn: sqlite3.Connection, answers: dict[str, str], raises: dict[str, BaseException] | None = None
    ) -> None:
        self.conn = conn
        self.answers = answers
        self.raises = raises or {}
        self.closed = 0
        self.defensive: bool | None = None
        self.sql: list[str] = []

    @property
    def in_transaction(self) -> bool:
        return self.conn.in_transaction

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        self.sql.append(sql)
        if sql in self.raises:
            raise self.raises[sql]
        return self.conn.execute(self.answers.get(sql, sql), *args)

    def setconfig(self, *args: object) -> None:
        self.conn.setconfig(*args)

    def getconfig(self, op: int) -> bool:
        return self.conn.getconfig(op) if self.defensive is None else self.defensive

    def close(self) -> None:
        self.closed += 1
        self.conn.close()


def proxied(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, str], raises: dict[str, BaseException] | None = None
) -> list[Proxy]:
    box: list[Proxy] = []
    real = sqlite3.connect

    def fake(*args: object, **kwargs: object) -> Proxy:
        box.append(Proxy(real(*args, **kwargs), answers, raises))
        return box[-1]

    monkeypatch.setattr(sqlite3, "connect", fake)
    return box


def test_s1_fresh_database(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    c = open_store(p)
    assert mode(p) == 0o600
    c.execute("CREATE TABLE z (x)")
    assert mode(f"{p}-wal") == 0o600
    assert mode(f"{p}-shm") == 0o600
    want = {
        "journal_mode": "wal",
        "foreign_keys": 1,
        "synchronous": 2,
        "trusted_schema": 0,
        "cell_size_check": 1,
        "secure_delete": 1,
        "busy_timeout": 5000,
        "application_id": MOSS_APP_ID,
        "user_version": N,
    }
    got = {k: scalar(c, f"PRAGMA {k}") for k in want}
    assert got == want
    assert c.getconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE) is True
    assert scalar(c, "SELECT name FROM sqlite_schema WHERE name = 'app_meta'") == "app_meta"
    assert c.in_transaction is False
    c.close()


def test_s2_directory_missing(tmp_path: Path) -> None:
    refused(tmp_path / "x" / "m.db", "database directory missing")
    (tmp_path / "f").write_bytes(b"")
    refused(tmp_path / "f" / "m.db", "database directory missing")
    assert sorted(x.name for x in tmp_path.iterdir()) == ["f"]


@pytest.mark.parametrize("m", [0o755, 0o750, 0o705, 0o701])
def test_s2b_directory_too_open(tmp_path: Path, m: int) -> None:
    d = tmp_path / "d"
    d.mkdir()
    os.chmod(d, m)
    refused(d / "m.db", "database directory permissions too open")
    assert list(d.iterdir()) == []


@pytest.mark.parametrize("m", [0o644, 0o640, 0o604, 0o4600, 0o2600, 0o1600])
def test_s3_file_too_open(tmp_path: Path, m: int) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chown(p, -1, os.getgid())  # setgid survives chmod only for a file in one of our groups
    os.chmod(p, m)
    assert mode(p) == m
    refused(p, "database file permissions too open")
    assert mode(p) == m
    assert p.read_bytes() == b""


def test_s4_symlink(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    link = p.parent / "l.db"
    link.symlink_to(p)
    refused(link, "database path is a symlink")
    dangling = p.parent / "d.db"
    dangling.symlink_to(p.parent / "nowhere")
    refused(dangling, "database path is a symlink")
    assert not (p.parent / "nowhere").exists()


def test_s4b_fifo(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    os.mkfifo(p, 0o600)
    refused(p, "database file unusable")


def test_s4b_directory(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    p.mkdir()
    refused(p, "database file unusable")


def test_s4b_hard_link(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    os.link(p, p.parent / "h.db")
    refused(p, "database file unusable")
    refused(p.parent / "h.db", "database file unusable")


def skewed(s: os.stat_result, *, uid: int | None = None, nlink: int | None = None) -> os.stat_result:
    f = list(tuple(s))
    if uid is not None:
        f[4] = uid
    if nlink is not None:
        f[3] = nlink
    return os.stat_result(f)


@pytest.mark.parametrize("delta", [1, -1])
def test_s4b_foreign_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delta: int) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    real = os.fstat
    other = os.getuid() + delta if os.getuid() + delta >= 0 else os.getuid() + 2

    def other_owner(fd: int) -> os.stat_result:
        return skewed(real(fd), uid=other)

    monkeypatch.setattr(os, "fstat", other_owner)
    refused(p, "database file unusable")


def test_s4b_unlinked_file_nlink_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    real = os.fstat
    monkeypatch.setattr(os, "fstat", lambda fd: skewed(real(fd), nlink=0))
    refused(p, "database file unusable")


@pytest.mark.parametrize("delta", [1, -1])
def test_s2b_foreign_directory_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delta: int) -> None:
    p = fresh(tmp_path)
    real = os.stat
    other = os.getuid() + delta if os.getuid() + delta >= 0 else os.getuid() + 2

    def other_owner(path: object, *a: object, **k: object) -> os.stat_result:
        return skewed(real(path, *a, **k), uid=other)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "stat", other_owner)
    refused(p, "database directory permissions too open")


def test_s5_schema_version(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    for v, message in ((N + 1, "database schema is newer than this moss"), (-5, "database schema invalid")):
        c = sqlite3.connect(p, autocommit=True)
        c.execute(f"PRAGMA user_version = {v}")
        c.close()
        before = sha(p)
        refused(p, message)
        c = sqlite3.connect(p, autocommit=True)
        assert scalar(c, "PRAGMA user_version") == v
        c.close()
        assert sha(p) == before


def test_s6_no_write_path(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = sqlite3.connect(p, autocommit=True)
    seen: list[str] = []
    c.set_trace_callback(seen.append)
    assert store.migrate(c) == N
    assert seen == ["BEGIN IMMEDIATE", "PRAGMA user_version", "PRAGMA application_id", "COMMIT"]
    c.close()


def test_s7_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    c = open_store(p)
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE a (x INT) STRICT", "BOGUS STATEMENT")))
    with pytest.raises(sqlite3.OperationalError) as info:
        store.migrate(c)
    assert str(info.value) == 'near "BOGUS": syntax error'
    assert scalar(c, "PRAGMA user_version") == N
    assert scalar(c, "SELECT count(*) FROM sqlite_schema WHERE name = 'a'") == 0
    assert c.in_transaction is False
    assert scalar(c, "SELECT 7") == 7
    c.close()


def test_s7_pending_migration_applies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    c = open_store(p)
    monkeypatch.setattr(
        store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE a (x INT) STRICT", "CREATE TABLE b (y INT) STRICT"))
    )
    assert store.migrate(c) == N + 1
    assert scalar(c, "PRAGMA user_version") == N + 1
    assert scalar(c, "SELECT count(*) FROM sqlite_schema WHERE name IN ('a', 'b')") == 2
    c.close()


def test_s7b_racing_starter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE a2 (x INT) STRICT",)))
    conn_a = sqlite3.connect(p, autocommit=True, timeout=5.0, check_same_thread=False)
    conn_b = sqlite3.connect(p, autocommit=True, timeout=5.0, check_same_thread=False)
    seen: list[str] = []
    b_started = threading.Event()
    a_done = threading.Event()

    def trace_b(sql: str) -> None:
        seen.append(sql)
        if sql == "BEGIN IMMEDIATE":
            b_started.set()
            assert a_done.wait(10)

    conn_b.set_trace_callback(trace_b)
    result: list[int] = []
    errors: list[BaseException] = []

    def run_b() -> None:
        try:
            result.append(store.migrate(conn_b))
        except BaseException as exc:
            errors.append(exc)

    t = threading.Thread(target=run_b)
    t.start()
    assert b_started.wait(10)
    assert store.migrate(conn_a) == N + 1
    a_done.set()
    t.join(10)
    assert not t.is_alive()
    assert errors == []
    assert result == [N + 1]
    assert not [s for s in seen if "CREATE" in s]
    assert scalar(conn_b, "PRAGMA user_version") == N + 1
    conn_a.close()
    conn_b.close()


def test_s9_sqlite_too_old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 51, 2))
    refused(p, "sqlite too old")
    assert list(p.parent.iterdir()) == []
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 51, 3))
    open_store(p).close()
    assert store.MIN_SQLITE == (3, 51, 3)


def test_s9b_runtime_sqlite_meets_minimum() -> None:
    # CI evidence: the warnings summary of a passing run shows the runtime version.
    warnings.warn(f"runtime sqlite {sqlite3.sqlite_version}", stacklevel=1)
    assert sqlite3.sqlite_version_info >= store.MIN_SQLITE, sqlite3.sqlite_version


def test_s10_wal_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {"PRAGMA journal_mode=WAL": "PRAGMA journal_mode=DELETE"})
    refused(fresh(tmp_path), "wal mode unavailable")
    assert [b.closed for b in box] == [1]


def test_s11_not_a_moss_database_random_bytes(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    p.write_bytes(os.urandom(100))
    os.chmod(p, 0o600)
    before = sha(p)
    refused(p, "not a moss database")
    assert sha(p) == before
    assert sorted(x.name for x in p.parent.iterdir()) == ["m.db"]


@pytest.mark.parametrize(
    "setup",
    [
        ["CREATE TABLE t (x)"],
        ["PRAGMA application_id = 42"],
        ["PRAGMA application_id = 42", "PRAGMA user_version = 1"],
    ],
)
def test_s11_foreign_database_untouched(tmp_path: Path, setup: list[str]) -> None:
    p = fresh(tmp_path)
    c = sqlite3.connect(p, autocommit=True)
    assert scalar(c, "PRAGMA journal_mode") == "delete"
    for s in setup:
        c.execute(s)
    c.close()
    os.chmod(p, 0o600)
    before = sha(p)
    refused(p, "not a moss database")
    assert sha(p) == before
    assert sorted(x.name for x in p.parent.iterdir()) == ["m.db"]


def test_s11_empty_file_is_fresh(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert scalar(c, "PRAGMA application_id") == MOSS_APP_ID
    assert scalar(c, "PRAGMA journal_mode") == "wal"
    c.close()


def test_s11_reopen_is_idempotent(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert scalar(c, "SELECT count(*) FROM sqlite_schema WHERE name = 'app_meta'") == 1
    c.close()


def test_s11d_notadb_closes_and_chains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    head = bytearray(b"\xff" * 4096)
    head[:16] = b"SQLite format 3\x00"
    head[68:72] = MOSS_APP_ID.to_bytes(4, "big")
    p.write_bytes(bytes(head))
    os.chmod(p, 0o600)
    box = proxied(monkeypatch, {})
    with pytest.raises(StoreError) as info:
        open_store(p)
    assert str(info.value) == "not a moss database"
    assert isinstance(info.value.__cause__, sqlite3.DatabaseError)
    assert [b.closed for b in box] == [1]


class Closes:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.opened: list[int] = []
        self.closed: list[int] = []
        real_open, real_close = os.open, os.close

        def spy_open(*a: object, **k: object) -> int:
            fd = real_open(*a, **k)  # type: ignore[arg-type]
            self.opened.append(fd)
            return fd

        def spy_close(fd: int) -> None:
            self.closed.append(fd)
            real_close(fd)

        monkeypatch.setattr(os, "open", spy_open)
        monkeypatch.setattr(os, "close", spy_close)

    def once(self) -> bool:
        return len(self.opened) == 1 and self.closed.count(self.opened[0]) == 1


def test_s11e_fd_closed_on_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Closes(monkeypatch)
    open_store(fresh(tmp_path)).close()
    assert spy.once()


def test_s11e_fd_closed_on_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "base"
    base.mkdir(mode=0o700)
    cases: list[tuple[Path, str]] = []

    too_open = base / "open.db"
    too_open.write_bytes(b"")
    os.chmod(too_open, 0o644)
    cases.append((too_open, "database file permissions too open"))

    fifo = base / "fifo.db"
    os.mkfifo(fifo, 0o600)
    cases.append((fifo, "database file unusable"))

    linked = base / "linked.db"
    open_store(linked).close()
    os.link(linked, base / "second.db")
    cases.append((linked, "database file unusable"))

    foreign = base / "foreign.db"
    c = sqlite3.connect(foreign, autocommit=True)
    c.execute("CREATE TABLE t (x)")
    c.close()
    os.chmod(foreign, 0o600)
    cases.append((foreign, "not a moss database"))

    for path, message in cases:
        spy = Closes(monkeypatch)
        refused(path, message)
        assert spy.once(), message

    spy = Closes(monkeypatch)
    proxied(monkeypatch, {"PRAGMA journal_mode=WAL": "PRAGMA journal_mode=DELETE"})
    refused(base / "wal.db", "wal mode unavailable")
    assert spy.once()


class Err(sqlite3.Error):
    def __init__(self, name: str | None) -> None:
        super().__init__("x")
        self.sqlite_errorname = name


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("SQLITE_NOTADB", "not a moss database"),
        ("SQLITE_BUSY", "database busy"),
        ("SQLITE_BUSY_SNAPSHOT", "database busy"),
        ("SQLITE_LOCKED", "database busy"),
        ("SQLITE_FULL", "disk full"),
        ("SQLITE_READONLY", "database read-only"),
        ("SQLITE_READONLY_DIRECTORY", "database read-only"),
        ("SQLITE_IOERR", "database error"),
        (None, "database error"),
    ],
)
def test_s11b_message_for(name: str | None, message: str) -> None:
    assert store._message_for(Err(name)) == message


def test_s11b_message_for_without_attribute() -> None:
    assert store._message_for(sqlite3.Error("plain")) == "database error"


def test_s11c_quick_check_damaged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {"PRAGMA quick_check": "SELECT 'bad'"})
    refused(fresh(tmp_path), "database damaged")
    assert [b.closed for b in box] == [1]


def test_s11c_quick_check_extra_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {"PRAGMA quick_check": "SELECT 'ok' UNION ALL SELECT 'bad'"})
    refused(fresh(tmp_path), "database damaged")
    assert [b.closed for b in box] == [1]


def test_migration_error_is_mapped_and_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "MIGRATIONS", (("CREATE TABLE a (x INT) STRICT", "BOGUS STATEMENT"),))
    box = proxied(monkeypatch, {})
    with pytest.raises(StoreError) as info:
        open_store(fresh(tmp_path))
    assert str(info.value) == "database error"
    assert isinstance(info.value.__cause__, sqlite3.OperationalError)
    assert [b.closed for b in box] == [1]


def test_refusals_hide_the_cause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = refused(tmp_path / "x" / "m.db", "database directory missing")
    p = fresh(tmp_path)
    link = p.parent / "l.db"
    link.symlink_to(p.parent / "nowhere")
    symlink = refused(link, "database path is a symlink")
    real = os.open

    def deny(path: object, *a: object, **k: object) -> int:
        raise PermissionError(errno.EACCES, "denied", str(path))

    monkeypatch.setattr(os, "open", deny)
    other = refused(p, "database file unusable")
    monkeypatch.setattr(os, "open", real)
    for exc in (missing, symlink, other):
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True


def test_open_error_other_than_symlink_is_unusable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def deny(path: object, *a: object, **k: object) -> int:
        raise OSError(errno.EIO, "io")

    monkeypatch.setattr(os, "open", deny)
    refused(fresh(tmp_path), "database file unusable")


def test_interrupt_during_fstat_closes_fd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Closes(monkeypatch)

    real = os.fstat

    def interrupted(fd: int) -> os.stat_result:
        if fd in spy.opened:
            raise KeyboardInterrupt
        return real(fd)

    monkeypatch.setattr(os, "fstat", interrupted)
    with pytest.raises(KeyboardInterrupt):
        open_store(fresh(tmp_path))
    assert spy.once()


def test_connect_failure_is_mapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Closes(monkeypatch)

    def fail(*a: object, **k: object) -> sqlite3.Connection:
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(sqlite3, "connect", fail)
    with pytest.raises(StoreError) as info:
        open_store(fresh(tmp_path))
    assert str(info.value) == "database error"
    assert spy.once()


def test_connect_interrupt_propagates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Closes(monkeypatch)

    def fail(*a: object, **k: object) -> sqlite3.Connection:
        raise KeyboardInterrupt

    monkeypatch.setattr(sqlite3, "connect", fail)
    with pytest.raises(KeyboardInterrupt):
        open_store(fresh(tmp_path))
    assert spy.once()


def test_interrupt_during_setup_closes_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Closes(monkeypatch)
    box = proxied(monkeypatch, {}, {"PRAGMA synchronous=FULL": KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        open_store(fresh(tmp_path))
    assert [b.closed for b in box] == [1]
    assert spy.once()


def test_interrupt_during_migration_closes_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {}, {"BEGIN IMMEDIATE": KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        open_store(fresh(tmp_path))
    assert [b.closed for b in box] == [1]


def test_interrupt_inside_migrate_rolls_back(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    real = sqlite3.connect(p, autocommit=True)
    proxy = Proxy(real, {}, {"PRAGMA application_id": KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        store.migrate(proxy)  # type: ignore[arg-type]
    assert real.in_transaction is False
    real.close()


def make_db(path: Path, *statements: str) -> None:
    c = sqlite3.connect(path, autocommit=True)
    for st in statements:
        c.execute(st)
    c.close()
    os.chmod(path, 0o600)


def patched(path: Path, offset: int, value: int) -> None:
    raw = bytearray(path.read_bytes())
    raw[offset : offset + 4] = value.to_bytes(4, "big")
    path.write_bytes(bytes(raw))


def no_connect(*a: object, **k: object) -> None:
    raise AssertionError("sqlite3.connect must not be called")


def test_header_refuses_foreign_wal_database_without_touching_it(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    holder = sqlite3.connect(src / "f.db", autocommit=True)
    assert scalar(holder, "PRAGMA journal_mode=WAL") == "wal"
    holder.execute("CREATE TABLE t (x)")
    holder.execute("INSERT INTO t VALUES (1)")
    assert (src / "f.db-wal").stat().st_size > 0
    p = fresh(tmp_path)
    wal = Path(f"{p}-wal")
    p.write_bytes((src / "f.db").read_bytes())
    wal.write_bytes((src / "f.db-wal").read_bytes())
    holder.close()
    os.chmod(p, 0o600)
    os.chmod(wal, 0o600)
    before = (sha(p), sha(wal))
    refused(p, "not a moss database")
    assert (sha(p), sha(wal)) == before
    assert sorted(x.name for x in p.parent.iterdir()) == ["m.db", "m.db-wal"]


@pytest.mark.parametrize(
    ("edit", "case"),
    [
        (lambda p: p.write_bytes(b"X" + p.read_bytes()[1:]), "bad magic"),
        (lambda p: p.write_bytes(p.read_bytes()[:50]), "50 bytes"),
        (lambda p: p.write_bytes(p.read_bytes()[:99]), "99 bytes"),
        (lambda p: patched(p, 68, 42), "application_id 42"),
        (lambda p: patched(p, 68, 0xFFFFFFFF), "application_id -1"),
        (lambda p: patched(p, 60, 3), "user_version 3 with application_id 0"),
        (lambda p: patched(p, 60, 0x01000000), "user_version high byte with application_id 0"),
        (lambda p: patched(p, 68, 0x7FFFFFFF), "application_id above moss"),
    ],
)
def test_header_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: object, case: str) -> None:
    p = fresh(tmp_path)
    make_db(p, "CREATE VIEW v AS SELECT 1")
    assert p.stat().st_size == 4096
    edit(p)  # type: ignore[operator]
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    os.chmod(p, 0o600)
    before = sha(p)
    refused(p, "not a moss database")
    assert sha(p) == before, case
    assert sorted(x.name for x in p.parent.iterdir()) == ["m.db"]


def test_header_moss_application_id_is_accepted(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = open_store(p)
    assert scalar(c, "PRAGMA application_id") == MOSS_APP_ID
    c.close()


def test_header_oversized_user_version_with_moss_id_reaches_owner_check(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = sqlite3.connect(p, autocommit=True)
    c.execute(f"PRAGMA user_version = {N + 1}")
    c.close()
    refused(p, "database schema is newer than this moss")


@pytest.mark.parametrize(
    ("sql", "wrong"),
    [
        ("PRAGMA trusted_schema", 1),
        ("PRAGMA cell_size_check", 0),
        ("PRAGMA secure_delete", 0),
        ("PRAGMA foreign_keys", 0),
        ("PRAGMA synchronous", 1),
    ],
)
def test_pragma_read_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sql: str, wrong: int) -> None:
    box = proxied(monkeypatch, {sql: f"SELECT {wrong}"})
    refused(fresh(tmp_path), "database error")
    assert [b.closed for b in box] == [1]


def test_defensive_read_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = sqlite3.connect

    def fake(*a: object, **k: object) -> Proxy:
        px = Proxy(real(*a, **k), {})
        px.defensive = False
        box.append(px)
        return px

    box: list[Proxy] = []
    monkeypatch.setattr(sqlite3, "connect", fake)
    refused(fresh(tmp_path), "database error")
    assert [b.closed for b in box] == [1]


def test_directory_stat_error_other_than_missing(tmp_path: Path) -> None:
    f = tmp_path / "f"
    f.write_bytes(b"")
    refused(f / "d" / "m.db", "database directory missing")


def test_open_flags_and_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []
    real = os.open

    def spy(path: object, flags: int, mode: int = 0o777, **k: object) -> int:
        calls.append((flags, mode))
        return real(path, flags, mode, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", spy)
    open_store(fresh(tmp_path)).close()
    want = os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    assert calls == [(want, 0o600)]


def test_connection_is_autocommit(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert c.autocommit is True
    c.close()


@pytest.mark.parametrize("existing", [False, True])
def test_migrate_store_error_passes_through(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool) -> None:
    p = fresh(tmp_path)
    if existing:
        open_store(p).close()
    boom = StoreError("database schema invalid")

    def fail(conn: object) -> int:
        raise boom

    monkeypatch.setattr(store, "migrate", fail)
    box = proxied(monkeypatch, {})
    with pytest.raises(StoreError) as info:
        open_store(p)
    assert info.value is boom
    assert [b.closed for b in box] == [1]


def vacuumed(tmp_path: Path) -> Path:
    p = fresh(tmp_path)
    make_db(p, "CREATE TABLE t (x)", "DROP TABLE t", "VACUUM")
    assert p.stat().st_size == 4096
    return p


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (["PRAGMA application_id = 42"], "not a moss database"),
        (["PRAGMA application_id = -1"], "not a moss database"),
        (["PRAGMA application_id = 2147483647"], "not a moss database"),
        (["CREATE VIEW v AS SELECT 1"], "not a moss database"),
        (["PRAGMA application_id = 42", "PRAGMA user_version = 1"], "not a moss database"),
        (["PRAGMA application_id = 2147483647", "PRAGMA user_version = 1"], "not a moss database"),
        (["PRAGMA application_id = 1", "PRAGMA user_version = 1"], "not a moss database"),
    ],
)
def test_migrate_refuses_foreign_database_itself(tmp_path: Path, setup: list[str], message: str) -> None:
    p = fresh(tmp_path)
    c = sqlite3.connect(p, autocommit=True)
    for st in setup:
        c.execute(st)
    before = (scalar(c, "PRAGMA application_id"), scalar(c, "PRAGMA user_version"))
    with pytest.raises(StoreError) as info:
        store.migrate(c)
    assert str(info.value) == message
    assert c.in_transaction is False
    assert (scalar(c, "PRAGMA application_id"), scalar(c, "PRAGMA user_version")) == before
    c.close()


def test_migrate_schema_version_errors_itself(tmp_path: Path) -> None:
    for v, message in ((-1, "database schema invalid"), (N + 1, "database schema is newer than this moss")):
        c = sqlite3.connect(tmp_path / f"v{v}.db", autocommit=True)
        c.execute(f"PRAGMA user_version = {v}")
        with pytest.raises(StoreError) as info:
            store.migrate(c)
        assert str(info.value) == message
        c.close()


@pytest.mark.parametrize("err", [errno.EACCES, errno.EIO, errno.ENOSPC, errno.EOVERFLOW, errno.ENAMETOOLONG])
def test_open_errors_unusable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err: int) -> None:
    def fail(*a: object, **k: object) -> int:
        raise OSError(err, "x")

    monkeypatch.setattr(os, "open", fail)
    refused(fresh(tmp_path), "database file unusable")


def test_header_empty_schema_on_non_empty_file_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = vacuumed(tmp_path)
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    before = sha(p)
    refused(p, "not a moss database")
    assert sha(p) == before
    assert sorted(x.name for x in p.parent.iterdir()) == ["m.db"]


@pytest.mark.parametrize("sidecar", ["-wal", "-shm", "-journal"])
def test_zero_byte_db_next_to_foreign_sidecar_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sidecar: str
) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    side = Path(f"{p}{sidecar}")
    side.write_bytes(b"foreign sidecar bytes")
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    before = sha(side)
    refused(p, "not a moss database")
    assert sha(side) == before
    assert p.stat().st_size == 0
    assert sorted(x.name for x in p.parent.iterdir()) == sorted(["m.db", f"m.db{sidecar}"])


@pytest.mark.parametrize("sidecar", ["-wal", "-shm", "-journal"])
def test_zero_byte_sidecar_is_ignored(tmp_path: Path, sidecar: str) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    Path(f"{p}{sidecar}").write_bytes(b"")
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    c.close()


def test_crash_copy_reopens(tmp_path: Path) -> None:
    src = fresh(tmp_path)
    c = open_store(src)
    c.execute("INSERT INTO app_meta VALUES ('k', 'v')")
    assert Path(f"{src}-wal").stat().st_size > 0
    d = tmp_path / "copy"
    d.mkdir(mode=0o700)
    dst = d / "m.db"
    dst.write_bytes(src.read_bytes())
    Path(f"{dst}-wal").write_bytes(Path(f"{src}-wal").read_bytes())
    os.chmod(dst, 0o600)
    os.chmod(f"{dst}-wal", 0o600)
    c.close()
    r = open_store(dst)
    assert scalar(r, "PRAGMA user_version") == N
    assert r.execute("SELECT key, value FROM app_meta").fetchall() == [("k", "v")]
    r.close()


def test_ownership_is_in_the_main_file_before_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {"PRAGMA journal_mode=WAL": "PRAGMA journal_mode=DELETE"})
    p = fresh(tmp_path)
    refused(p, "wal mode unavailable")
    head = p.read_bytes()[:100]
    assert head[:16] == b"SQLite format 3\x00"
    assert int.from_bytes(head[68:72], "big") == MOSS_APP_ID
    assert int.from_bytes(head[60:64], "big") == N
    assert [b.closed for b in box] == [1]


def test_pending_migration_applied_after_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE later (x INT) STRICT",)))
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N + 1
    assert scalar(c, "PRAGMA journal_mode") == "wal"
    assert scalar(c, "SELECT count(*) FROM sqlite_schema WHERE name = 'later'") == 1
    c.close()


def test_fresh_file_runs_all_migrations_before_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE later (x INT) STRICT",)))
    box = proxied(monkeypatch, {"PRAGMA journal_mode=WAL": "PRAGMA journal_mode=DELETE"})
    p = fresh(tmp_path)
    refused(p, "wal mode unavailable")
    assert int.from_bytes(p.read_bytes()[60:64], "big") == N + 1
    assert [b.closed for b in box] == [1]


@pytest.mark.parametrize("sidecar", ["-wal", "-shm", "-journal"])
@pytest.mark.parametrize("dangling", [True, False])
def test_sidecar_symlink_counts_as_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sidecar: str, dangling: bool
) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    target = p.parent / "target"
    if not dangling:
        target.write_bytes(b"")
    link = Path(f"{p}{sidecar}")
    link.symlink_to(target)
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    refused(p, "not a moss database")
    assert link.is_symlink()
    assert p.stat().st_size == 0
    assert target.exists() is (not dangling)


@pytest.mark.parametrize("existing", [False, True])
def test_migrate_notadb_error_is_mapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool) -> None:
    p = fresh(tmp_path)
    if existing:
        open_store(p).close()
    cause = Err("SQLITE_NOTADB")

    def fail(conn: object) -> int:
        raise cause

    monkeypatch.setattr(store, "migrate", fail)
    box = proxied(monkeypatch, {})
    with pytest.raises(StoreError) as info:
        open_store(p)
    assert str(info.value) == "not a moss database"
    assert info.value.__cause__ is cause
    assert [b.closed for b in box] == [1]


def test_interrupt_in_second_migrate_closes_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    box = proxied(monkeypatch, {}, {"BEGIN IMMEDIATE": KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        open_store(p)
    assert [b.closed for b in box] == [1]


def test_migration_order_around_wal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    box = proxied(monkeypatch, {})
    p = fresh(tmp_path)
    open_store(p).close()
    fresh_log = box[0].sql
    wal = fresh_log.index("PRAGMA journal_mode=WAL")
    begins = [i for i, q in enumerate(fresh_log) if q == "BEGIN IMMEDIATE"]
    assert len(begins) == 2 and begins[0] < wal < begins[1]
    open_store(p).close()
    again = box[1].sql
    assert [i for i, q in enumerate(again) if q == "BEGIN IMMEDIATE"] == [again.index("PRAGMA quick_check") + 1]


def test_version_check_comes_before_directory_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 51, 2))
    refused(tmp_path / "missing" / "m.db", "sqlite too old")


def test_defensive_error_comes_before_ownership_refusal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = sqlite3.connect(p, autocommit=True)
    c.execute(f"PRAGMA user_version = {N + 1}")
    c.close()
    real = sqlite3.connect

    def fake(*a: object, **k: object) -> Proxy:
        px = Proxy(real(*a, **k), {})
        px.defensive = False
        return px

    monkeypatch.setattr(sqlite3, "connect", fake)
    refused(p, "database error")


def test_wal_refusal_comes_before_damage_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proxied(
        monkeypatch, {"PRAGMA journal_mode=WAL": "PRAGMA journal_mode=DELETE", "PRAGMA quick_check": "SELECT 'bad'"}
    )
    refused(fresh(tmp_path), "wal mode unavailable")


@pytest.mark.parametrize("first", [b"X", b"A"])
def test_header_magic_is_checked_on_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: bytes) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    raw = bytearray(p.read_bytes())
    raw[0:1] = first
    p.write_bytes(bytes(raw))
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    refused(p, "not a moss database")


@pytest.mark.parametrize("sidecar", ["-wal", "-shm", "-journal"])
def test_one_byte_sidecar_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sidecar: str) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    Path(f"{p}{sidecar}").write_bytes(b"x")
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    refused(p, "not a moss database")


def test_one_character_symlink_sidecar_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    Path(f"{p}-wal").symlink_to("x")
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    refused(p, "not a moss database")


def test_sidecar_name_too_long_counts_as_absent(tmp_path: Path) -> None:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    p = d / ("n" * 252)  # "-wal" makes 256 characters: lstat fails with ENAMETOOLONG, which counts as absent
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    refused(p, "database error")  # SQLite cannot create its own -journal / -wal files: pinned, not hidden
    assert p.stat().st_size == 0
    assert [x.name for x in d.iterdir()] == ["n" * 252]


def test_db_name_too_long_is_unusable(tmp_path: Path) -> None:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    refused(d / ("n" * 256), "database file unusable")


def columns(c: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in c.execute(f"PRAGMA table_info({table})")]


def test_a1_fresh_store_has_member_audit_tables(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert scalar(c, "PRAGMA user_version") == N
    assert columns(c, "member") == ["id", "channel", "address", "role", "active"]
    assert columns(c, "audit") == ["id", "at", "event", "member_id"]
    assert columns(c, "audit_drop") == ["hour", "event", "n"]
    c.close()


def test_a2_v1_database_migrates_to_v2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:1])
        c = open_store(p)
        c.execute("INSERT INTO app_meta VALUES ('k', 'v')")
        assert scalar(c, "PRAGMA user_version") == 1
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert c.execute("SELECT key, value FROM app_meta").fetchall() == [("k", "v")]
    assert (
        scalar(
            c, "SELECT (SELECT count(*) FROM member) + (SELECT count(*) FROM audit) + (SELECT count(*) FROM audit_drop)"
        )
        == 0
    )
    c.close()


@pytest.mark.parametrize(
    ("sql", "args"),
    [
        ("INSERT INTO audit (event, member_id) VALUES (?, ?)", ("gate_failed", 7351)),  # CHECK on event
        ("INSERT INTO audit (event, member_id) VALUES (?, ?)", ("accepted", None)),  # NOT NULL
        ("INSERT INTO audit (event, member_id) VALUES (?, ?)", ("accepted", 999)),  # FK
    ],
)
def test_a7b_audit_constraints(tmp_path: Path, sql: str, args: tuple[object, ...]) -> None:
    c = open_store(fresh(tmp_path))
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(sql, args)
    assert scalar(c, "SELECT count(*) FROM audit") == 0
    c.close()


def test_a19_migrations_pinned_per_migration() -> None:
    pins = [
        "585dfdbfc79381e9b6fb65d67e2b5ab88d4e7b844ca7effdb1e1037c3b43c8ad",
        "e37e3cdba2f6048f65dc549b9ffed82d9ac0e74c72dd34a5659bb881f5ee7e53",
        "a196548e6bf6fb11c0e4fca67996e623833bd80e7c6ef73bdbf48c6f0da30be9",
        "643b3b776224ca460a0b39718fedcf166e01fe17b493573f5e9decbdd036a370",
        "1bb3f97664d0cf7fb312c294c087f46060e5db7f8df7d94321e729c490b14a07",
        "bfc3d651786c7c447ff754a3c474ad1b365c83ffdc6c6181b317f1687f5f60be",
        "c5056528b9b78fca468ebb50085e87085d79852d941a1d1e8bd21888aa58366b",
        "0a4dc7e26d2df49564094101a06bcb7eff498e01e12a837b4a49fe5245f21491",
        "7144f78a5df030becf39d73171a35cd481cf37384ffce7732de31c54910091b7",
        "e4ce847bcb412a53372adc90ce80e2a285beeb125be8b66865369b4cc338b978",
        "9ab25c5fcbd987f04fd54589ac114f956447a58cf76f5c9973336f3b96007fd6",
    ]
    got = [hashlib.sha256("\n".join(m).encode()).hexdigest() for m in store.MIGRATIONS]
    assert got == pins


def test_d1_missing_database_not_created(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    with pytest.raises(StoreError) as info:
        open_store(p, create=False)
    assert str(info.value) == "database missing"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    assert list(p.parent.iterdir()) == []


def test_d1_create_true_makes_store(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p, create=True).close()
    assert mode(p) == 0o600
    c = open_store(p, create=False)
    assert scalar(c, "PRAGMA user_version") == N
    c.close()


def test_d1_create_false_flags_have_no_creat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    calls: list[tuple[int, int]] = []
    real = os.open

    def spy(path: object, flags: int, mode: int = 0o777, **k: object) -> int:
        calls.append((flags, mode))
        return real(path, flags, mode, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", spy)
    open_store(p, create=False).close()
    assert calls == [(os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o600)]


def test_d1_create_false_other_checks_unchanged(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    os.chmod(p, 0o644)
    with pytest.raises(StoreError) as info:
        open_store(p, create=False)
    assert str(info.value) == "database file permissions too open"
    link = p.parent / "l.db"
    link.symlink_to(p.parent / "nowhere")
    with pytest.raises(StoreError) as info:
        open_store(link, create=False)
    assert str(info.value) == "database path is a symlink"
    with pytest.raises(StoreError) as info:
        open_store(tmp_path / "nodir" / "m.db", create=False)
    assert str(info.value) == "database directory missing"


@pytest.mark.parametrize(
    ("err", "create"),
    [(errno.EACCES, False), (errno.EIO, False), (errno.ENOENT, True), (errno.EACCES, True)],
)
def test_d1_only_enoent_without_create_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, err: int, create: bool
) -> None:
    def fail(*a: object, **k: object) -> int:
        raise OSError(err, "x")

    monkeypatch.setattr(os, "open", fail)
    with pytest.raises(StoreError) as info:
        open_store(fresh(tmp_path), create=create)
    assert str(info.value) == "database file unusable"


# Behavioural pins for every clause of migration 2, on a real store (the hash test A19 only detects change).


@pytest.fixture
def real(tmp_path: Path) -> sqlite3.Connection:
    c = open_store(fresh(tmp_path))
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    yield c  # type: ignore[misc]
    c.close()


def accepts(c: sqlite3.Connection, sql: str, *args: object) -> None:
    c.execute(sql, args)


def refuses(c: sqlite3.Connection, sql: str, *args: object) -> None:
    before = c.total_changes
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(sql, args)
    assert c.total_changes == before


M = "INSERT INTO member (channel, address, role) VALUES (?, ?, ?)"
MA = "INSERT INTO member (channel, address, role, active) VALUES ('cli', 'x', 'parent', ?)"
A = "INSERT INTO audit (event, member_id) VALUES (?, ?)"
D = "INSERT INTO audit_drop (hour, event, n) VALUES (?, ?, ?)"


def test_member_channel_clause(real: sqlite3.Connection) -> None:
    accepts(real, M, "signal", "+49000000001", "parent")
    accepts(real, M, "cli", "a", "parent")
    accepts(real, M, "cli", "b", "parent")  # two cli members: no UNIQUE on channel alone
    for bad in ("whatsapp", "zz", "CLI", "Signal", "signal ", "", None):
        refuses(real, M, bad, "x", "parent")


def test_member_unique_is_the_pair(real: sqlite3.Connection) -> None:
    refuses(real, M, "cli", "local", "parent")
    accepts(real, M, "signal", "local", "parent")  # same address on another channel: no UNIQUE on address alone


def test_member_address_clause(real: sqlite3.Connection) -> None:
    accepts(real, M, "cli", "a", "parent")
    accepts(real, M, "cli", "a" * 256, "parent")
    accepts(real, M, "cli", "a\x01b", "parent")
    refuses(real, M, "cli", "", "parent")
    refuses(real, M, "cli", "a" * 257, "parent")
    refuses(real, M, "cli", "a\0b", "parent")
    refuses(real, M, "cli", "\0", "parent")
    refuses(real, M, "cli", None, "parent")
    refuses(real, M, "cli", b"ab", "parent")  # STRICT: a blob is not TEXT


def test_member_role_clause(real: sqlite3.Connection) -> None:
    accepts(real, M, "cli", "a", "parent")
    for bad in ("child", "admin", "zz", "Parent", "parent ", "", None):
        refuses(real, M, "cli", "b", bad)


def test_member_active_clause(real: sqlite3.Connection) -> None:
    assert real.execute("SELECT active FROM member WHERE id = 7351").fetchone() == (1,)  # DEFAULT 1
    accepts(real, MA, 0)
    refuses(real, MA, 1)  # (cli, x) exists now: use a fresh address below
    real.execute("DELETE FROM member WHERE address = 'x'")
    accepts(real, MA, 1)
    real.execute("DELETE FROM member WHERE address = 'x'")
    for bad in (2, -1, None):
        refuses(real, MA, bad)


def test_member_id_is_the_rowid_key(real: sqlite3.Connection) -> None:
    accepts(real, M, "cli", "a", "parent")
    accepts(real, M, "cli", "b", "parent")
    ids = [r[0] for r in real.execute("SELECT id FROM member ORDER BY id")]
    assert ids == [7351, 7352, 7353]
    refuses(real, "INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'q', 'parent')")


def test_audit_event_and_foreign_key_clauses(real: sqlite3.Connection) -> None:
    accepts(real, A, "accepted", 7351)
    accepts(real, A, "handler_failed", 7351)
    refuses(real, A, "gate_failed", 7351)
    refuses(real, A, "dropped_unlisted", 7351)
    refuses(real, A, "zz", 7351)
    refuses(real, A, None, 7351)
    refuses(real, A, "accepted", None)
    refuses(real, A, "accepted", 999)
    refuses(real, A, "accepted", "abc")  # STRICT


def test_audit_at_is_not_null_strict_and_defaults_to_now(real: sqlite3.Connection) -> None:
    refuses(real, "INSERT INTO audit (at, event, member_id) VALUES (NULL, 'accepted', 7351)")
    refuses(real, "INSERT INTO audit (at, event, member_id) VALUES (X'00', 'accepted', 7351)")
    # 'now' is fixed within one statement, so the default must equal the same format computed beside it
    at, want = real.execute(
        "INSERT INTO audit (event, member_id) VALUES ('accepted', 7351) RETURNING at, strftime(?, 'now')",
        ("%Y-%m-%dT%H:%M:%SZ",),
    ).fetchone()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", at)
    assert at == want
    assert at[5:7] == real.execute("SELECT strftime('%m', 'now')").fetchone()[0]


def test_audit_id_is_a_key(real: sqlite3.Connection) -> None:
    accepts(real, A, "accepted", 7351)
    accepts(real, A, "accepted", 7351)
    assert [r[0] for r in real.execute("SELECT id FROM audit ORDER BY id")] == [1, 2]
    refuses(real, "INSERT INTO audit (id, event, member_id) VALUES (1, 'accepted', 7351)")


def test_audit_drop_clauses(real: sqlite3.Connection) -> None:
    accepts(real, D, "2026-12-06T14", "dropped_unlisted", 1)
    accepts(real, D, "2026-12-06T14", "gate_failed", 1)  # same hour, other event
    accepts(real, D, "2026-12-06T15", "dropped_unlisted", 5)  # same event, other hour
    refuses(real, D, "2026-12-06T14", "dropped_unlisted", 1)  # primary key (hour, event)
    refuses(real, D, "2026-12-06T16", "accepted", 1)
    refuses(real, D, "2026-12-06T16", "handler_failed", 1)
    refuses(real, D, "2026-12-06T16", "zz", 1)
    refuses(real, D, "2026-12-06T16", None, 1)
    refuses(real, D, "2026-12-06T16", "gate_failed", 0)
    refuses(real, D, "2026-12-06T16", "gate_failed", -1)
    refuses(real, D, "2026-12-06T16", "gate_failed", None)
    refuses(real, D, "2026-12-06T16", "gate_failed", "abc")  # STRICT
    refuses(real, D, None, "gate_failed", 1)
    refuses(real, D, b"x", "gate_failed", 1)  # STRICT: a blob is not TEXT


# --- migration 3: reminder (part 1a, rows E1-E3) ---


def test_e1_fresh_store_has_reminder_table_and_partial_index(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert scalar(c, "PRAGMA user_version") == N
    assert columns(c, "reminder") == ["id", "member_id", "text", "due_at", "claimed_at", "done_at", "outcome"]
    idx = c.execute("SELECT sql FROM sqlite_schema WHERE type = 'index' AND name = 'reminder_open'").fetchall()
    assert len(idx) == 1
    assert "WHERE done_at IS NULL" in idx[0][0]
    assert [r[2] for r in c.execute("PRAGMA index_xinfo(reminder_open)") if r[5] == 1] == ["due_at", "id"]
    assert scalar(c, "SELECT [unique] FROM pragma_index_list('reminder') WHERE name = 'reminder_open'") == 0
    assert scalar(c, "SELECT partial FROM pragma_index_list('reminder') WHERE name = 'reminder_open'") == 1
    assert scalar(c, "SELECT strict FROM pragma_table_list WHERE name = 'reminder'") == 1
    c.close()


def test_e2_v2_database_migrates_to_v3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:2])
        c = open_store(p)
        c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
        c.execute("INSERT INTO audit (event, member_id) VALUES ('accepted', 7351)")
        assert scalar(c, "PRAGMA user_version") == 2
        assert c.execute("SELECT name FROM sqlite_schema WHERE name = 'reminder'").fetchall() == []
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert c.execute("SELECT id, channel, address, role, active FROM member").fetchall() == [
        (7351, "cli", "local", "parent", 1)
    ]
    assert c.execute("SELECT event, member_id FROM audit").fetchall() == [("accepted", 7351)]
    assert scalar(c, "SELECT count(*) FROM reminder") == 0
    c.close()


def _reminder_conn(tmp_path: Path) -> sqlite3.Connection:
    c = open_store(fresh(tmp_path))
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    return c


_INS = "INSERT INTO reminder (member_id, text, due_at, done_at, outcome) VALUES (?, ?, ?, ?, ?)"


@pytest.mark.parametrize(
    "args",
    [
        pytest.param((7351, "", 1, None, None), id="text-empty"),
        pytest.param((7351, "a" * 501, 1, None, None), id="text-501"),
        pytest.param((7351, "x", -1, None, None), id="due-negative"),
        pytest.param((7351, "x", 253402300800, None, None), id="due-too-large"),
        pytest.param((7351, "x", 1, None, "x"), id="outcome-bogus"),
        pytest.param((7351, "x", 1, None, "sent"), id="outcome-without-done"),
        pytest.param((7351, "x", 1, 5, None), id="done-without-outcome"),
        pytest.param((9999, "x", 1, None, None), id="member-unknown"),
        pytest.param((None, "x", 1, None, None), id="member-null"),
        pytest.param((7351, "x", 1.5, None, None), id="due-float-strict"),
        pytest.param((7351, None, 1, None, None), id="text-null"),
        pytest.param((7351, "x", None, None, None), id="due-null"),
    ],
)
def test_e3_reminder_constraints_refuse(tmp_path: Path, args: tuple[object, ...]) -> None:
    c = _reminder_conn(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(_INS, args)
    assert scalar(c, "SELECT count(*) FROM reminder") == 0
    c.close()


@pytest.mark.parametrize(
    "args",
    [
        pytest.param((7351, "a", 1, None, None), id="text-1"),
        pytest.param((7351, "a" * 500, 1, None, None), id="text-500"),
        pytest.param((7351, "x", 0, None, None), id="due-0"),
        pytest.param((7351, "x", 253402300799, None, None), id="due-max"),
        pytest.param((7351, "x", 1, 5, "sent"), id="done-sent"),
        pytest.param((7351, "x", 1, 5, "member_inactive"), id="done-member-inactive"),
    ],
)
def test_e3_reminder_constraints_accept(tmp_path: Path, args: tuple[object, ...]) -> None:
    c = _reminder_conn(tmp_path)
    c.execute(_INS, args)
    assert scalar(c, "SELECT count(*) FROM reminder") == 1
    c.close()


@pytest.mark.parametrize("outcome", ["x", "", "failed", "SENT", "sent ", "Sent", "inactive", "member_inactive "])
def test_e3_outcome_must_be_one_of_the_two_words_even_with_done_at(tmp_path: Path, outcome: str) -> None:
    c = _reminder_conn(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(_INS, (7351, "x", 1, 5, outcome))
    assert scalar(c, "SELECT count(*) FROM reminder") == 0
    c.close()


def test_e1_index_is_ascending_on_both_columns_and_ids_are_plain_rowids(tmp_path: Path) -> None:
    c = _reminder_conn(tmp_path)
    keys = [(r[2], r[3]) for r in c.execute("PRAGMA index_xinfo(reminder_open)") if r[5] == 1]
    assert keys == [("due_at", 0), ("id", 0)]
    assert scalar(c, "SELECT sql FROM sqlite_schema WHERE name = 'reminder_open'").endswith("WHERE done_at IS NULL")  # type: ignore[attr-defined]
    c.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (5, 7351, 'x', 1)")
    c.execute("DELETE FROM reminder WHERE id = 5")
    c.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (7351, 'x', 1)")
    assert scalar(c, "SELECT id FROM reminder") == 1  # no AUTOINCREMENT: ids of deleted rows may come back
    c.close()


def test_e3_reminder_fk_checked_with_foreign_keys_on(tmp_path: Path) -> None:
    c = _reminder_conn(tmp_path)
    c.execute(_INS, (7351, "x", 1, None, None))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("DELETE FROM member WHERE id = 7351")
    c.close()


def test_e3_claimed_at_is_optional_and_integer(tmp_path: Path) -> None:
    c = _reminder_conn(tmp_path)
    c.execute("INSERT INTO reminder (member_id, text, due_at, claimed_at) VALUES (7351, 'x', 1, 5)")
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("INSERT INTO reminder (member_id, text, due_at, claimed_at) VALUES (7351, 'x', 1, 'abc')")
    c.close()


# --- migration 4: pending (part 1c-2, row C17) ---


def test_c17_fresh_store_has_pending_table(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert scalar(c, "PRAGMA user_version") == len(store.MIGRATIONS)
    assert columns(c, "pending") == ["member_id", "text", "due_at", "created_at"]
    assert scalar(c, "SELECT strict FROM pragma_table_list WHERE name = 'pending'") == 1
    assert [r[1] for r in c.execute("PRAGMA table_info(pending)") if r[5] == 1] == ["member_id"]
    c.close()


def test_c17_v3_database_migrates_and_keeps_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:3])
        c = open_store(p)
        c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
        c.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (5, 7351, 'X', 1800000000)")
        assert scalar(c, "PRAGMA user_version") == 3
        assert c.execute("SELECT name FROM sqlite_schema WHERE name = 'pending'").fetchall() == []
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == len(store.MIGRATIONS)
    assert c.execute("SELECT id, member_id, text, due_at, claimed_at, done_at, outcome FROM reminder").fetchall() == [
        (5, 7351, "X", 1800000000, None, None, None)
    ]
    assert c.execute("SELECT count(*) FROM pending").fetchone() == (0,)
    c.close()


_P = "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?)"


def test_c17_pending_accepts_a_valid_row_and_the_bounds(real: sqlite3.Connection) -> None:
    accepts(real, _P, 7351, "x", 0, 0)
    real.execute("DELETE FROM pending")
    accepts(real, _P, 7351, "y" * 500, 253402300799, 1)
    assert real.execute("SELECT length(text), due_at, created_at FROM pending").fetchall() == [(500, 253402300799, 1)]


def test_c17_pending_text_limit_counts_characters_not_bytes(real: sqlite3.Connection) -> None:
    accepts(real, _P, 7351, "ä" * 500, 1, 1)
    real.execute("DELETE FROM pending")
    refuses(real, _P, 7351, "ä" * 501, 1, 1)


@pytest.mark.parametrize(
    "args",
    [
        (7351, "", 1, 1),
        (7351, "z" * 501, 1, 1),
        (7351, "x", -1, 1),
        (7351, "x", 253402300800, 1),
        (7351, "x", 1, -1),
        (9999, "x", 1, 1),
        (None, "x", 1, 1),
        (7351, None, 1, 1),
        (7351, "x", None, 1),
        (7351, "x", 1, None),
        (7351, b"x", 1, 1),
    ],
)
def test_c17_pending_refuses_bad_rows(real: sqlite3.Connection, args: tuple[object, ...]) -> None:
    refuses(real, _P, *args)


def test_c17_pending_one_row_per_member(real: sqlite3.Connection) -> None:
    accepts(real, _P, 7351, "x", 1, 1)
    refuses(real, _P, 7351, "y", 2, 2)


# --- migration 5: member_state (part 1c-3, row P11) ---

_S = "INSERT INTO member_state (member_id, paused_at, greeted_at) VALUES (?, ?, ?)"


def test_p11_fresh_store_has_member_state_table(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert scalar(c, "PRAGMA user_version") == len(store.MIGRATIONS)
    assert columns(c, "member_state") == ["member_id", "paused_at", "greeted_at"]
    assert scalar(c, "SELECT strict FROM pragma_table_list WHERE name = 'member_state'") == 1
    assert [r[1] for r in c.execute("PRAGMA table_info(member_state)") if r[5] == 1] == ["member_id"]
    assert [r[1] for r in c.execute("PRAGMA table_info(member_state)") if r[3] == 1] == []  # both times optional
    c.close()


def test_p11_v4_database_migrates_and_keeps_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:4])
        c = open_store(p)
        c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
        c.execute("INSERT INTO pending (member_id, text, due_at, created_at) VALUES (7351, 'X', 5, 1)")
        assert scalar(c, "PRAGMA user_version") == 4
        assert c.execute("SELECT name FROM sqlite_schema WHERE name = 'member_state'").fetchall() == []
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert c.execute("SELECT member_id, text, due_at, created_at FROM pending").fetchall() == [(7351, "X", 5, 1)]
    assert c.execute("SELECT count(*) FROM member_state").fetchone() == (0,)
    c.close()


def test_p11_member_state_accepts_valid_rows_and_the_bounds(real: sqlite3.Connection) -> None:
    accepts(real, _S, 7351, None, None)
    real.execute("DELETE FROM member_state")
    accepts(real, _S, 7351, 0, 0)
    real.execute("DELETE FROM member_state")
    accepts(real, _S, 7351, 253402300799, 2**62)
    assert real.execute("SELECT paused_at, greeted_at FROM member_state").fetchall() == [(253402300799, 2**62)]


@pytest.mark.parametrize(
    "args",
    [
        (7351, -1, None),
        (7351, 253402300800, None),
        (7351, None, -1),
        (9999, None, None),
        (None, None, None),
        (7351, "x", None),
        (7351, None, "x"),
        (7351, 1.5, None),
    ],
)
def test_p11_member_state_refuses_bad_rows(real: sqlite3.Connection, args: tuple[object, ...]) -> None:
    refuses(real, _S, *args)


def test_p11_member_state_one_row_per_member(real: sqlite3.Connection) -> None:
    accepts(real, _S, 7351, 1, 1)
    refuses(real, _S, 7351, 2, 2)


# --- migration 6: receipt, nudge, reminder_sent (part 1b, row B33) ---

_R = "INSERT INTO receipt (reminder_id, kind, at) VALUES (?, ?, ?)"
_NU = "INSERT INTO nudge (reminder_id, at) VALUES (?, ?)"


def _reminder(c: sqlite3.Connection) -> int:
    cur = c.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (7351, 'Zahnarzt Muster', 5)")
    assert cur.lastrowid is not None
    return cur.lastrowid


def test_b33_fresh_store_has_receipt_nudge_and_the_sent_index(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    assert scalar(c, "PRAGMA user_version") == N
    assert columns(c, "receipt") == ["reminder_id", "kind", "at"]
    assert columns(c, "nudge") == ["reminder_id", "at"]
    for table in ("receipt", "nudge"):
        assert c.execute("SELECT strict FROM pragma_table_list WHERE name = ?", (table,)).fetchone() == (1,)
        assert [r[1] for r in c.execute("SELECT * FROM pragma_table_info(?)", (table,)) if r[5] == 1] == ["reminder_id"]
    assert [r[1] for r in c.execute("PRAGMA table_info(receipt)") if r[3] == 1] == ["kind", "at"]
    assert [r[1] for r in c.execute("PRAGMA table_info(nudge)") if r[3] == 1] == ["at"]
    idx = c.execute("SELECT sql FROM sqlite_schema WHERE type = 'index' AND name = 'reminder_sent'").fetchall()
    assert len(idx) == 1
    assert idx[0][0].endswith("WHERE outcome = 'sent'")
    assert [r[2] for r in c.execute("PRAGMA index_xinfo(reminder_sent)") if r[5] == 1] == ["done_at"]
    assert scalar(c, "SELECT [unique] FROM pragma_index_list('reminder') WHERE name = 'reminder_sent'") == 0
    assert scalar(c, "SELECT partial FROM pragma_index_list('reminder') WHERE name = 'reminder_sent'") == 1
    c.close()


def test_b33_v5_database_migrates_and_keeps_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:5])
        c = open_store(p)
        c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
        c.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (7351, 'Zahnarzt Muster', 5)")
        c.execute("INSERT INTO member_state (member_id, paused_at) VALUES (7351, 9)")
        assert scalar(c, "PRAGMA user_version") == 5
        assert c.execute("SELECT name FROM sqlite_schema WHERE name IN ('receipt', 'nudge')").fetchall() == []
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert c.execute("SELECT member_id, text, due_at FROM reminder").fetchall() == [(7351, "Zahnarzt Muster", 5)]
    assert c.execute("SELECT member_id, paused_at FROM member_state").fetchall() == [(7351, 9)]
    assert c.execute("SELECT count(*) FROM receipt").fetchone() == (0,)
    assert c.execute("SELECT count(*) FROM nudge").fetchone() == (0,)
    c.close()


def test_b33_receipt_accepts_valid_rows_and_the_bounds(real: sqlite3.Connection) -> None:
    rid = _reminder(real)
    accepts(real, _R, rid, "done", 0)
    real.execute("DELETE FROM receipt")
    accepts(real, _R, rid, "later", 253402300799)
    assert real.execute("SELECT reminder_id, kind, at FROM receipt").fetchall() == [(rid, "later", 253402300799)]


@pytest.mark.parametrize(
    "kind, at",
    [("x", 1), ("", 1), (None, 1), ("done", -1), ("done", 253402300800), ("done", None), ("done", "x"), ("done", 1.5)],
)
def test_b33_receipt_refuses_bad_rows(real: sqlite3.Connection, kind: object, at: object) -> None:
    refuses(real, _R, _reminder(real), kind, at)


def test_b33_receipt_foreign_key_and_one_row_per_reminder(real: sqlite3.Connection) -> None:
    refuses(real, _R, 9999, "done", 1)
    refuses(real, _R, None, "done", 1)
    rid = _reminder(real)
    accepts(real, _R, rid, "done", 1)
    refuses(real, _R, rid, "later", 2)
    refuses(real, _R, rid, "done", 2)


def test_b33_nudge_accepts_valid_rows_and_the_bounds(real: sqlite3.Connection) -> None:
    rid = _reminder(real)
    accepts(real, _NU, rid, 0)
    real.execute("DELETE FROM nudge")
    accepts(real, _NU, rid, 253402300799)
    assert real.execute("SELECT reminder_id, at FROM nudge").fetchall() == [(rid, 253402300799)]


@pytest.mark.parametrize("at", [-1, 253402300800, None, "x", 1.5])
def test_b33_nudge_refuses_bad_rows(real: sqlite3.Connection, at: object) -> None:
    refuses(real, _NU, _reminder(real), at)


def test_b33_nudge_foreign_key_and_one_row_per_reminder(real: sqlite3.Connection) -> None:
    refuses(real, _NU, 9999, 1)
    rid = _reminder(real)
    accepts(real, _NU, rid, 1)
    refuses(real, _NU, rid, 2)


# --- migration 7: the memory (part V3, rows T1, U1, U3) ---

V7_TABLES = {"entry", "plan", "step", "rhythm", "stock", "fact", "word", "question", "notice"}
ENTRY = "INSERT INTO entry (kind, status, created_by, private, health, created_at) VALUES (?, ?, ?, ?, ?, 1)"
ACTIVATE = "UPDATE entry SET status = 'active', decided_by = 7351, decided_at = 5 WHERE id = ?"
PLAN = (
    "INSERT INTO plan (entry_id, title, kind, occasion, target_on, end_on, target_fixed, origin, about, questions,"
    " note) VALUES (2, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
STEP = "INSERT INTO step (entry_id, text, due_on, due_fixed, owner, member_id, status) VALUES (?, ?, ?, ?, ?, ?, ?)"
RHYTHM = "INSERT INTO rhythm (entry_id, text, first_on, every, unit, lead_days, at) VALUES (3, ?, ?, ?, ?, ?, ?)"
STOCK = (
    "INSERT INTO stock (entry_id, label, amount, counted_on, per_day, lead_days, buffer_days)"
    " VALUES (4, ?, ?, ?, ?, ?, ?)"
)
FACT = (
    "INSERT INTO fact (entry_id, kind, name, nicknames, role, born_on, foot_length_mm, foot_width_mm, shoe_size,"
    " measured_on) VALUES (5, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
WORD = "INSERT INTO word (entry_id, word, folded, source_entry, source_reminder) VALUES (6, ?, ?, ?, ?)"
QUESTION = (
    "INSERT INTO question (member_id, action, entry_id, step_id, reminder_id, new_due, new_owner, new_member, asked_at)"
    " VALUES (7352, ?, ?, ?, ?, ?, ?, ?, ?)"
)
NOTICE = "INSERT INTO notice (member_id, kind, item, day, counts, at) VALUES (?, ?, ?, ?, ?, ?)"


@pytest.fixture
def memo(real: sqlite3.Connection) -> sqlite3.Connection:
    """Entry 1: an active private plan of 7351 with the open step 1; 2 to 6: a proposed entry per kind, no content."""
    accepts(real, "INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'other', 'parent')")
    accepts(real, "INSERT INTO reminder (id, member_id, text, due_at) VALUES (1, 7351, 'Muster', 5)")
    accepts(real, ENTRY, "plan", "proposed", 7351, 1, 0)
    accepts(
        real,
        "INSERT INTO plan (entry_id, title, kind, occasion, target_on, target_fixed, origin)"
        " VALUES (1, 'Laternenfest', 'occasion', 'Laterne', '2027-11-11', 1, 'person')",
    )
    accepts(real, STEP, 1, "Laterne basteln", "2027-11-01", 0, "open", None, "open")
    accepts(real, ACTIVATE, 1)
    for kind in ("plan", "rhythm", "stock", "fact", "word"):
        accepts(real, ENTRY, kind, "proposed", 7351, 0, 0)
    return real


def test_v7_fresh_store_has_the_nine_strict_tables(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    strict = dict(c.execute("SELECT name, strict FROM pragma_table_list WHERE schema = 'main'").fetchall())
    assert {name: strict.get(name) for name in V7_TABLES} == dict.fromkeys(V7_TABLES, 1)
    # "Pflicht": no column of the nine tables has a default value
    for table in sorted(V7_TABLES):
        rows = c.execute("SELECT name, dflt_value FROM pragma_table_info(?)", (table,)).fetchall()
        assert rows and [r for r in rows if r[1] is not None] == []
    c.close()


@pytest.mark.parametrize(
    ("sql", "args"),
    [
        # A1: created as anything but proposed, or under a number that exists
        (ENTRY, ("plan", "active", 7351, 0, 0)),
        (ENTRY, ("plan", "done", 7351, 0, 0)),
        (ENTRY, ("plan", "rejected", 7351, 0, 0)),
        (
            "INSERT INTO entry (kind, status, private, health, created_at, decided_by, decided_at)"
            " VALUES ('plan', 'active', 0, 0, 1, 7351, 5)",
            (),
        ),
        (
            "INSERT INTO entry (id, kind, status, private, health, created_at) VALUES (2, 'plan', 'proposed', 0, 0, 1)"
            " ON CONFLICT (id) DO UPDATE SET status = 'active', decided_by = 7351, decided_at = 5",
            (),
        ),
        (
            "INSERT OR REPLACE INTO entry (id, kind, status, private, health, created_at, decided_by, decided_at)"
            " VALUES (2, 'plan', 'active', 0, 0, 1, 7351, 5)",
            (),
        ),
        (
            "INSERT OR REPLACE INTO entry (id, kind, status, created_by, private, health, created_at)"
            " VALUES (1, 'plan', 'proposed', 7352, 0, 0, 1)",
            (),
        ),
        # A2: a decision needs a known person and a time; forbidden transitions
        ("UPDATE entry SET status = 'active' WHERE id = 2", ()),
        ("UPDATE entry SET status = 'active', decided_at = 5 WHERE id = 2", ()),
        ("UPDATE entry SET status = 'active', decided_by = 7351 WHERE id = 2", ()),
        ("UPDATE entry SET status = 'active', decided_by = 999, decided_at = 5 WHERE id = 2", ()),
        ("UPDATE entry SET status = 'rejected' WHERE id = 2", ()),
        ("UPDATE entry SET decided_by = 7351, decided_at = 5 WHERE id = 2", ()),
        ("UPDATE entry SET status = 'done', decided_by = 7351, decided_at = 5, finished_at = 6 WHERE id = 2", ()),
        ("UPDATE entry SET status = 'proposed', decided_by = NULL, decided_at = NULL WHERE id = 1", ()),
        ("UPDATE entry SET status = 'rejected' WHERE id = 1", ()),
        ("UPDATE entry SET status = 'done' WHERE id = 1", ()),
        ("UPDATE entry SET finished_at = 6 WHERE id = 1", ()),
        # B10: kind, private, creator, number and creation time never change; health only from no to yes
        ("UPDATE entry SET private = 0 WHERE id = 1", ()),
        ("UPDATE entry SET created_by = 7352 WHERE id = 1", ()),
        ("UPDATE entry SET kind = 'word' WHERE id = 1", ()),
        ("UPDATE entry SET id = 99 WHERE id = 6", ()),
        ("UPDATE entry SET created_at = 9 WHERE id = 1", ()),
        ("UPDATE entry SET health = 2 WHERE id = 1", ()),
        # private needs a creator and is only for plans and words; both flags are mandatory
        (ENTRY, ("plan", "proposed", None, 1, 0)),
        (ENTRY, ("fact", "proposed", 7351, 1, 0)),
        (ENTRY, ("rhythm", "proposed", 7351, 1, 0)),
        (ENTRY, ("stock", "proposed", 7351, 1, 0)),
        (ENTRY, ("plan", "proposed", 7351, None, 0)),
        (ENTRY, ("plan", "proposed", 7351, 0, None)),
        (ENTRY, ("plan", "proposed", 7351, 2, 0)),
        (ENTRY, ("note", "proposed", 7351, 0, 0)),
        (ENTRY, ("plan", "proposed", 999, 0, 0)),
    ],
)
def test_t1_entry_refuses(memo: sqlite3.Connection, sql: str, args: tuple[object, ...]) -> None:
    before = list(memo.iterdump())
    refuses(memo, sql, *args)
    assert list(memo.iterdump()) == before


def test_t1_health_never_goes_back(memo: sqlite3.Connection) -> None:
    accepts(memo, "UPDATE entry SET health = 1 WHERE id = 1")
    refuses(memo, "UPDATE entry SET health = 0 WHERE id = 1")


def test_t1_entry_accepts_the_allowed_paths(memo: sqlite3.Connection) -> None:
    accepts(memo, "UPDATE entry SET status = 'done', finished_at = 6 WHERE id = 1")
    accepts(memo, ACTIVATE, 2)
    accepts(memo, "UPDATE entry SET status = 'rejected', decided_by = 7352, decided_at = 5 WHERE id = 3")
    accepts(memo, "UPDATE entry SET asked_again_at = 7 WHERE id = 4")
    accepts(memo, ENTRY, "word", "proposed", 7351, 1, 0)
    accepts(memo, ENTRY, "plan", "proposed", None, 0, 1)
    got = memo.execute("SELECT id, status FROM entry ORDER BY id").fetchall()
    assert got[:4] == [(1, "done"), (2, "active"), (3, "rejected"), (4, "proposed")]


def test_t1_a_number_is_never_given_twice(memo: sqlite3.Connection) -> None:
    accepts(memo, "DELETE FROM entry WHERE id = 6")
    accepts(memo, ENTRY, "word", "proposed", 7351, 0, 0)
    accepts(memo, "DELETE FROM step WHERE id = 1")
    accepts(memo, STEP, 1, "Kerzen kaufen", "2027-11-02", 0, "open", None, "open")
    assert memo.execute("SELECT max(id) FROM entry").fetchone() == (7,)
    assert memo.execute("SELECT id FROM step").fetchall() == [(2,)]


T100, T101 = "x" * 100, "x" * 101
OK_PLAN = ("Titel", "occasion", "Anlass", "2027-03-14", None, 1, "person", None, None, None)
OK_STEP = (1, "Text", "2027-03-14", 0, "open", None, "open")
OK_RHYTHM = ("Papiertonne", "2027-01-05", 1, "week", 1, "19:00")
OK_STOCK = ("Katzenfutter", 1000, "2027-01-05", 150, 3, 7)
OK_FACT = ("person", "Lena", "Leni", "child", "2022-05-01", 160, 62, 26, "2027-01-05")
OK_WORD = ("Halskette", "halskette", None, None)
OK_QUESTION = ("activate", 2, None, None, None, None, None, 5)
OK_NOTICE = (7351, "deadline", 1, "2027-01-05", 1, 5)


def put(row: tuple[object, ...], **at: object) -> tuple[object, ...]:
    """`row` with the values at the positions `p0`, `p1`, ... changed."""
    return tuple(at.get(f"p{i}", v) for i, v in enumerate(row))


GOOD_ROWS = [
    (PLAN, OK_PLAN),
    (PLAN, put(OK_PLAN, p0=T100, p2=T100, p4="2027-03-14", p7=5, p8="q" * 3000, p9="n" * 500)),
    (PLAN, put(OK_PLAN, p1="checkup", p5=0, p6="code")),
    (STEP, OK_STEP),
    (STEP, put(OK_STEP, p1="x" * 200, p4="member", p5=7352, p6="dropped")),
    (STEP, put(OK_STEP, p4="both", p6="done")),
    (RHYTHM, OK_RHYTHM),
    (RHYTHM, put(OK_RHYTHM, p0=T100, p2=99, p3="month", p4=0, p5=None)),
    (STOCK, OK_STOCK),
    (STOCK, put(OK_STOCK, p0=T100, p1=0, p3=1, p4=0, p5=0)),
    (FACT, OK_FACT),
    (FACT, ("animal", T100, "n" * 500, None, None, None, None, None, None)),
    (FACT, ("circumstance", "x" * 200, None, None, None, None, None, None, None)),
    (FACT, ("person", "Lena", None, "other", None, 160, None, None, "2027-01-05")),
    (WORD, OK_WORD),
    (WORD, (T100, T100, 1, None)),
    (WORD, put(OK_WORD, p3=1)),
    (QUESTION, OK_QUESTION),
    (QUESTION, ("forget", 1, None, None, None, None, None, 5)),
    (QUESTION, ("forget", None, None, 1, None, None, None, 5)),
    (QUESTION, ("done", None, 1, None, None, None, None, 5)),
    (QUESTION, ("drop", None, 1, None, None, None, None, 5)),
    (QUESTION, ("move", None, 1, None, "2027-03-14", None, None, 5)),
    (QUESTION, ("assign", None, 1, None, None, "both", None, 5)),
    (QUESTION, ("assign", None, 1, None, None, "member", 7352, 5)),
    (NOTICE, OK_NOTICE),
    (NOTICE, put(OK_NOTICE, p1="weekly", p2=0, p4=0)),
]


@pytest.mark.parametrize(("sql", "args"), GOOD_ROWS)
def test_t1_content_accepts(memo: sqlite3.Connection, sql: str, args: tuple[object, ...]) -> None:
    accepts(memo, sql, *args)


BAD_DAYS = ("2027-02-30", "2027-2-3", "12:00", "", "2461000", "2027-03-14 10:00", "2027-03-14 24:00", "now")
BAD_DAYS += ("0000-01-01", "2027-13-01", "2027-00-10", "2027-01-00", "2027-02-29", "2027-01-05\0", 2461000, 5.5)
BAD_DAYS += (b"2027-01-05",)
BAD_CLOCKS = ("24:00", "24:59", "23:60", "7:00", "19:00:00", "", "now", "12:00Z", "19:00\0", "1９:00", 1900, 0.5)
BAD_CLOCKS += (b"19:00",)


@pytest.mark.parametrize(
    ("sql", "args"),
    [
        *[(PLAN, put(OK_PLAN, p3=d)) for d in (*BAD_DAYS, None)],
        *[(PLAN, put(OK_PLAN, p4=d)) for d in (*BAD_DAYS, "2027-03-13")],
        *[(PLAN, put(OK_PLAN, p0=t)) for t in ("", T101, None)],
        *[(PLAN, put(OK_PLAN, p2=t)) for t in ("", T101, None)],
        (PLAN, put(OK_PLAN, p1="party")),
        *[(PLAN, put(OK_PLAN, p5=v)) for v in (None, 2)],
        (PLAN, put(OK_PLAN, p6="claude")),
        (PLAN, put(OK_PLAN, p7=999)),
        (PLAN, put(OK_PLAN, p8="q" * 3001)),
        (PLAN, put(OK_PLAN, p8="")),
        (PLAN, put(OK_PLAN, p9="n" * 501)),
        (PLAN, put(OK_PLAN, p9="")),
        (STEP, put(OK_STEP, p0=3)),  # no plan
        *[(STEP, put(OK_STEP, p1=t)) for t in ("", "x" * 201, None)],
        *[(STEP, put(OK_STEP, p2=d)) for d in (*BAD_DAYS, None)],
        *[(STEP, put(OK_STEP, p3=v)) for v in (None, 2)],
        (STEP, put(OK_STEP, p4="nobody")),
        (STEP, put(OK_STEP, p4="member")),  # without the person
        (STEP, put(OK_STEP, p5=7352)),  # a person, but the owner is open
        (STEP, put(OK_STEP, p4="member", p5=999)),
        (STEP, put(OK_STEP, p6="late")),
        *[(RHYTHM, put(OK_RHYTHM, p0=t)) for t in ("", T101, None)],
        *[(RHYTHM, put(OK_RHYTHM, p1=d)) for d in (*BAD_DAYS, None)],
        *[(RHYTHM, put(OK_RHYTHM, p2=v)) for v in (0, 100, None)],
        (RHYTHM, put(OK_RHYTHM, p3="day")),
        *[(RHYTHM, put(OK_RHYTHM, p4=v)) for v in (-1, 366, None)],
        *[(RHYTHM, put(OK_RHYTHM, p5=v)) for v in BAD_CLOCKS],
        *[(STOCK, put(OK_STOCK, p0=t)) for t in ("", T101, None)],
        *[(STOCK, put(OK_STOCK, p1=v)) for v in (-1, None, 1.5)],
        *[(STOCK, put(OK_STOCK, p2=d)) for d in (*BAD_DAYS, None)],
        *[(STOCK, put(OK_STOCK, p3=v)) for v in (0, None)],
        *[(STOCK, put(OK_STOCK, p4=v)) for v in (-1, None)],
        *[(STOCK, put(OK_STOCK, p5=v)) for v in (-1, None)],
        (FACT, put(OK_FACT, p0="thing")),
        *[(FACT, put(OK_FACT, p1=t)) for t in ("", T101, None)],
        *[(FACT, put(OK_FACT, p2=t)) for t in ("", "n" * 501)],
        *[(FACT, put(OK_FACT, p3=v)) for v in (None, "boss")],
        *[(FACT, put(OK_FACT, p4=d)) for d in BAD_DAYS],
        *[(FACT, put(OK_FACT, p5=v)) for v in (49, 401)],
        *[(FACT, put(OK_FACT, p6=v)) for v in (19, 201)],
        *[(FACT, put(OK_FACT, p7=v)) for v in (9, 61)],
        *[(FACT, put(OK_FACT, p8=d)) for d in (*BAD_DAYS, None)],
        (FACT, ("animal", "Mimi", None, "child", None, None, None, None, None)),
        (FACT, ("animal", "Mimi", None, None, None, 160, None, None, "2027-01-05")),
        (FACT, ("person", "Lena", None, "child", None, None, None, None, "2027-01-05")),
        (FACT, ("person", "Lena", None, "child", None, None, 62, None, None)),
        (FACT, ("person", "Lena", None, "child", None, None, None, 26, None)),
        (FACT, ("circumstance", "x" * 201, None, None, None, None, None, None, None)),
        (FACT, ("circumstance", "Satz", "Leni", None, None, None, None, None, None)),
        (FACT, ("circumstance", "Satz", None, None, "2022-05-01", None, None, None, None)),
        *[(WORD, put(OK_WORD, p0=t)) for t in ("", T101, None)],
        *[(WORD, put(OK_WORD, p1=t)) for t in ("", None)],
        (WORD, ("Halskette", "halskette", 1, 1)),  # two sources
        (WORD, put(OK_WORD, p2=999)),
        (WORD, put(OK_WORD, p3=999)),
        (QUESTION, put(OK_QUESTION, p0="save")),
        (QUESTION, put(OK_QUESTION, p1=None)),  # no target
        (QUESTION, put(OK_QUESTION, p2=1)),  # two targets
        (QUESTION, put(OK_QUESTION, p1=999)),
        (QUESTION, put(OK_QUESTION, p7=None)),
        (QUESTION, ("activate", None, 1, None, None, None, None, 5)),
        (QUESTION, ("activate", None, None, 1, None, None, None, 5)),
        (QUESTION, ("forget", None, 1, None, None, None, None, 5)),
        (QUESTION, ("done", 2, None, None, None, None, None, 5)),
        (QUESTION, ("move", None, None, 1, "2027-03-14", None, None, 5)),
        (QUESTION, ("move", None, 1, None, None, None, None, 5)),
        (QUESTION, ("move", None, 1, None, "2027-02-30", None, None, 5)),
        (QUESTION, ("done", None, 1, None, "2027-03-14", None, None, 5)),
        (QUESTION, ("assign", None, 1, None, None, None, None, 5)),
        (QUESTION, ("assign", None, 1, None, None, "member", None, 5)),
        (QUESTION, ("assign", None, 1, None, None, "both", 7352, 5)),
        (QUESTION, ("assign", None, 1, None, None, "nobody", None, 5)),
        (QUESTION, ("drop", None, 1, None, None, "both", None, 5)),
        (NOTICE, put(OK_NOTICE, p0=999)),
        (NOTICE, put(OK_NOTICE, p1="hello")),
        (NOTICE, put(OK_NOTICE, p2=0)),  # only a briefing has no subject
        (NOTICE, put(OK_NOTICE, p1="daily", p2=3)),
        *[(NOTICE, put(OK_NOTICE, p3=d)) for d in (*BAD_DAYS, None)],
        *[(NOTICE, put(OK_NOTICE, p4=v)) for v in (None, 2)],
        (NOTICE, put(OK_NOTICE, p5=-1)),
    ],
)
def test_t1_content_refuses(memo: sqlite3.Connection, sql: str, args: tuple[object, ...]) -> None:
    refuses(memo, sql, *args)


DAY_COLUMNS = [(PLAN, OK_PLAN, 3), (PLAN, OK_PLAN, 4), (STEP, OK_STEP, 2), (RHYTHM, OK_RHYTHM, 1), (STOCK, OK_STOCK, 2)]
DAY_COLUMNS += [(FACT, OK_FACT, 4), (FACT, OK_FACT, 8), (NOTICE, OK_NOTICE, 3)]
DAY_COLUMNS += [(QUESTION, ("move", None, 1, None, "2027-03-14", None, None, 5), 4)]
DATE_FUNCTIONS = ("date", "time", "datetime", "strftime", "julianday", "unixepoch", "timediff", "current_")


def test_t1_the_checks_do_not_lean_on_the_date_functions_of_sqlite(memo: sqlite3.Connection) -> None:
    """Their answers differ between versions: strftime('%H:%M', '24:00') is '24:00' up to 3.54.0, then '00:00'."""
    memo.execute("PRAGMA trusted_schema = ON")  # else a function of the test may not stand in a CHECK
    for name in ("date", "time", "datetime", "strftime"):  # the worst version: it gives everything back unchanged
        memo.create_function(name, -1, lambda *a: a[-1], deterministic=True)
    assert memo.execute("SELECT strftime('%H:%M', '24:00'), date('x')").fetchone() == ("24:00", "x")
    for value in BAD_CLOCKS:
        refuses(memo, RHYTHM, *put(OK_RHYTHM, p5=value))
    for sql, row, place in DAY_COLUMNS:
        for value in BAD_DAYS:
            refuses(memo, sql, *put(row, **{f"p{place}": value}))
        accepts(memo, "SAVEPOINT one")
        accepts(memo, sql, *row)
        accepts(memo, "ROLLBACK TO one")
        accepts(memo, "RELEASE one")
    for statement in store.MIGRATIONS[6]:
        assert not [f for f in DATE_FUNCTIONS if re.search(rf"\b{f}\s*\(|\bcurrent_", statement, re.I)]


def test_t1_the_day_columns_of_the_test_above_are_all_there_are() -> None:
    names = re.findall(r"^  (\w+_on|day|new_due) TEXT", "\n".join(store.MIGRATIONS[6]), re.M)
    assert len(names) == len(DAY_COLUMNS) == 9


def test_t1_the_checks_know_the_same_days_and_clocks_as_python(memo: sqlite3.Connection) -> None:
    def stored(sql: str, row: tuple[object, ...]) -> bool:
        accepts(memo, "SAVEPOINT one")
        try:
            memo.execute(sql, row)
        except sqlite3.IntegrityError:
            return False
        finally:
            accepts(memo, "ROLLBACK TO one")
            accepts(memo, "RELEASE one")
        return True

    def known(make: Callable[..., object], *parts: int) -> bool:
        try:
            make(*parts)
        except ValueError:
            return False
        return True

    good = 0
    for y in (0, 1, 1900, 2000, 2023, 2024, 2100, 9999):
        for m in range(14):
            for d in range(33):
                ok = known(date, y, m, d)
                good += ok
                assert stored(NOTICE, put(OK_NOTICE, p3=f"{y:04}-{m:02}-{d:02}")) is ok, (y, m, d)
    assert good == 5 * 365 + 2 * 366
    for h in range(30):
        for minute in range(62):
            ok = known(time, h, minute)
            assert stored(RHYTHM, put(OK_RHYTHM, p5=f"{h:02}:{minute:02}")) is ok, (h, minute)


def test_t1_one_row_per_member_and_per_notice(memo: sqlite3.Connection) -> None:
    accepts(memo, QUESTION, *OK_QUESTION)
    refuses(memo, QUESTION, *OK_QUESTION)
    accepts(memo, NOTICE, *OK_NOTICE)
    refuses(memo, NOTICE, *OK_NOTICE)
    for changed in ({"p0": 7352}, {"p1": "rhythm"}, {"p2": 2}, {"p3": "2027-01-06"}):
        accepts(memo, NOTICE, *put(OK_NOTICE, **changed))


def test_t1_the_error_text_carries_no_value(memo: sqlite3.Connection) -> None:
    for sql, args in ((ENTRY, ("Geheimwort", "proposed", 7351, 0, 0)), (PLAN, put(OK_PLAN, p5="Geheimwort"))):
        with pytest.raises(sqlite3.IntegrityError) as info:
            memo.execute(sql, args)
        assert "Geheimwort" not in str(info.value)


def v6_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """A version 6 file with a row in every table, and its rows as a dump."""
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:6])
        c = open_store(p)
        for sql in (
            "INSERT INTO app_meta VALUES ('k', '1')",
            "INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')",
            "INSERT INTO reminder (id, member_id, text, due_at) VALUES (1, 7351, 'Muster offen', 5)",
            "INSERT INTO reminder (id, member_id, text, due_at, done_at, outcome)"
            " VALUES (2, 7351, 'Muster', 6, 7, 'sent')",
            "INSERT INTO receipt VALUES (2, 'done', 8)",
            "INSERT INTO nudge VALUES (2, 8)",
            "INSERT INTO pending VALUES (7351, 'Muster Frage', 99, 1)",
            "INSERT INTO member_state VALUES (7351, 3, 3)",
            "INSERT INTO audit (event, member_id) VALUES ('accepted', 7351)",
            "INSERT INTO audit_drop VALUES ('2027-01-01T00', 'gate_failed', 2)",
        ):
            c.execute(sql)
        rows = inserts(c)
        assert len(rows) == 10
        assert scalar(c, "PRAGMA user_version") == 6
        c.close()
    return p, rows


def inserts(c: sqlite3.Connection) -> list[str]:
    return sorted(line for line in c.iterdump() if line.startswith("INSERT"))


def test_u1_a_v6_store_keeps_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, rows = v6_store(tmp_path, monkeypatch)
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert inserts(c) == rows
    c.close()


def test_u3_a_failing_last_statement_leaves_version_6_and_it_starts_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p, rows = v6_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", (*store.MIGRATIONS[:6], (*store.MIGRATIONS[6], "BOGUS STATEMENT")))
        refused(p, "database error")
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:6])
        c = open_store(p)
        assert scalar(c, "PRAGMA user_version") == 6
        assert inserts(c) == rows
        assert c.execute("SELECT name FROM sqlite_schema WHERE name = 'entry'").fetchall() == []
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert inserts(c) == rows
    c.close()


def test_u2_the_upgrade_changes_nothing_for_open_sent_and_answered_reminders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_800_000_000
    p = fresh(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:6])
        c = open_store(p)
        for sql in (
            "INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')",
            "INSERT INTO reminder (id, member_id, text, due_at) VALUES (1, 7351, 'offen', 1799999990)",
            "INSERT INTO reminder VALUES (2, 7351, 'gesendet', 1799999000, 1799999000, 1799999000, 'sent')",
            "INSERT INTO reminder VALUES (3, 7351, 'quittiert', 1799990000, 1799990000, 1799990000, 'sent')",
            "INSERT INTO receipt VALUES (3, 'done', 1799990001)",
            "INSERT INTO pending VALUES (7351, 'Muster Frage', 1800009999, 1799999999)",
        ):
            c.execute(sql)
        c.close()
    c = open_store(p)
    sent: list[Outbound] = []
    for later in (0, 30, 60):
        tick(c, now + later, "cli", None, sent.append)
    assert [o.text for o in sent] == ["Erinnerung: offen"]
    assert confirm.answer(c, 7351, "ja", now + 61).outcome == "saved"
    assert c.execute("SELECT text FROM reminder WHERE id > 3").fetchall() == [("Muster Frage",)]
    c.close()


# ---- part V9: migration 8 ----------------------------------------------------------------------------------------

V8_TABLES = {"person_member", "asking", "asked_topic"}


def v7_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[str]]:
    """A version 7 file with a row in every table, and its rows as a dump."""
    p, _ = v6_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:7])
        c = open_store(p)
        for sql, args in (
            ("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'other', 'parent')", ()),
            *[(ENTRY, (kind, "proposed", 7351, 0, 0)) for kind in ("plan", "rhythm", "stock", "fact", "word", "fact")],
            (ACTIVATE, (4,)),
            ("UPDATE entry SET replaces = 4 WHERE id = 6", ()),
            ("INSERT INTO plan (entry_id, title, kind, occasion, target_on, target_fixed, origin, about)"
             " VALUES (1, 'Laternenfest', 'occasion', 'Laterne', '2027-11-11', 1, 'person', 4)", ()),
            (STEP, OK_STEP),
            ("INSERT INTO rhythm VALUES (2, 'Papiertonne', '2027-01-05', 1, 'week', 1, '19:00')", ()),
            ("INSERT INTO stock VALUES (3, 'Katzenfutter', 1000, '2027-01-05', 150, 3, 7)", ()),
            ("INSERT INTO fact (entry_id, kind, name, role) VALUES (4, 'person', 'Lena', 'child')", ()),
            ("INSERT INTO fact (entry_id, kind, name, role) VALUES (6, 'person', 'Lena Muster', 'child')", ()),
            ("INSERT INTO word VALUES (5, 'Halskette', 'halskette', 1, NULL)", ()),
            (QUESTION, OK_QUESTION),
            (NOTICE, OK_NOTICE),
        ):  # fmt: skip
            c.execute(sql, args)
        filled = {name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert [t for t in filled if rows_in(c, t) == 0] == []
        assert V7_TABLES < filled
        rows = inserts(c)
        assert scalar(c, "PRAGMA user_version") == 7
        c.close()
    return p, rows


def test_f8_a_v7_store_keeps_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, rows = v7_store(tmp_path, monkeypatch)
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N >= 8
    assert inserts(c) == rows
    assert [rows_in(c, t) for t in sorted(V8_TABLES)] == [0, 0, 0]
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    accepts(c, ACTIVATE, 6)  # a change that was proposed before the upgrade still works
    c.close()


def test_f8_a_failing_last_statement_leaves_version_7_and_it_starts_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p, rows = v7_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", (*store.MIGRATIONS[:7], (*store.MIGRATIONS[7], "BOGUS STATEMENT")))
        refused(p, "database error")
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:7])
        c = open_store(p)
        assert scalar(c, "PRAGMA user_version") == 7
        assert inserts(c) == rows
        names = {name for (name,) in c.execute("SELECT name FROM sqlite_schema")}
        assert not names & {*V8_TABLES, "asked_topic_once", "entry_moves_references"}
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N
    assert inserts(c) == rows
    c.close()


def test_v8_the_new_tables_are_strict_and_have_no_defaults_and_no_date_functions(tmp_path: Path) -> None:
    c = open_store(fresh(tmp_path))
    strict = dict(c.execute("SELECT name, strict FROM pragma_table_list WHERE schema = 'main'").fetchall())
    assert {name: strict.get(name) for name in V8_TABLES} == dict.fromkeys(V8_TABLES, 1)
    for table in sorted(V8_TABLES):
        rows = c.execute("SELECT name, dflt_value FROM pragma_table_info(?)", (table,)).fetchall()
        assert rows and [r for r in rows if r[1] is not None] == []
    for statement in store.MIGRATIONS[7]:
        assert not [f for f in DATE_FUNCTIONS if re.search(rf"\b{f}\s*\(|\bcurrent_", statement, re.I)]
    c.close()


# ---- part V11: migration 9 ---------------------------------------------------------------------------------------


def test_v11_a_v8_store_keeps_every_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, _ = v7_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:8])
        c = open_store(p)
        c.execute("INSERT INTO person_member VALUES (6, 7351)")
        rows = inserts(c)
        assert scalar(c, "PRAGMA user_version") == 8
        c.close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == N >= 9
    assert inserts(c) == rows
    assert [rows_in(c, t) for t in ("calendar", "appointment")] == [0, 0]
    c.close()


CALENDAR = "INSERT INTO calendar VALUES (?, ?, ?, ?, ?)"
APPOINTMENT = "INSERT INTO appointment VALUES (?, ?, ?, ?, ?)"


@pytest.mark.parametrize(
    ("sql", "row"),
    [
        (CALENDAR, (2, "familie", None, None, None)),  # the same one twice
        (CALENDAR, (2, "", None, None, None)),
        (CALENDAR, (2, "anna", 99, None, None)),
        (CALENDAR, (2, "anna", None, -1, None)),
        (CALENDAR, (2, "anna", None, None, "sonst")),
        (APPOINTMENT, (9, "2027-02-22", None, None, "Zoo")),
        (APPOINTMENT, (1, "2027-02-30", None, None, "Zoo")),
        (APPOINTMENT, (1, "2027-02-22", "2027-02-22", None, "Zoo")),
        (APPOINTMENT, (1, "2027-02-22", "2027-02-30", None, "Zoo")),
        (APPOINTMENT, (1, "2027-02-22", None, "24:00", "Zoo")),
        (APPOINTMENT, (1, "2027-02-22", None, None, "")),
        (APPOINTMENT, (1, "2027-02-22", None, None, "x" * 101)),
    ],
)
def test_v11_the_tables_refuse(tmp_path: Path, sql: str, row: tuple[object, ...]) -> None:
    c = open_store(fresh(tmp_path))
    c.execute(CALENDAR, (1, "familie", None, None, None))
    c.execute(APPOINTMENT, (1, "2027-02-22", "2027-02-23", "23:59", "x" * 100))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(sql, row)
    c.close()
