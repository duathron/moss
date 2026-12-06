import errno
import hashlib
import os
import sqlite3
import stat
import threading
import warnings
from pathlib import Path

import pytest

from moss import store
from moss.store import MOSS_APP_ID, StoreError, open_store


def mode(p: Path | str) -> int:
    return stat.S_IMODE(os.stat(p).st_mode)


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

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        if sql in self.raises:
            raise self.raises[sql]
        return self.conn.execute(self.answers.get(sql, sql), *args)

    def setconfig(self, *args: object) -> None:
        self.conn.setconfig(*args)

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
        "user_version": 1,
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


@pytest.mark.parametrize("m", [0o644, 0o640, 0o604, 0o4600])
def test_s3_file_too_open(tmp_path: Path, m: int) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, m)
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


def test_s4b_foreign_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    p.write_bytes(b"")
    os.chmod(p, 0o600)
    real = os.fstat

    def other_owner(fd: int) -> os.stat_result:
        s = real(fd)
        return os.stat_result((s.st_mode, s.st_ino, s.st_dev, s.st_nlink, s.st_uid + 1, *tuple(s)[5:]))

    monkeypatch.setattr(os, "fstat", other_owner)
    refused(p, "database file unusable")


def test_s2b_foreign_directory_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    real = os.stat

    def other_owner(path: object, *a: object, **k: object) -> os.stat_result:
        s = real(path, *a, **k)  # type: ignore[arg-type]
        return os.stat_result((s.st_mode, s.st_ino, s.st_dev, s.st_nlink, s.st_uid + 1, *tuple(s)[5:]))

    monkeypatch.setattr(os, "stat", other_owner)
    refused(p, "database directory permissions too open")


def test_s5_schema_version(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    for v, message in ((2, "database schema is newer than this moss"), (-5, "database schema invalid")):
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
    assert store.migrate(c) == 1
    assert seen == ["BEGIN IMMEDIATE", "PRAGMA user_version", "PRAGMA application_id", "COMMIT"]
    c.close()


def test_s7_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    c = open_store(p)
    monkeypatch.setattr(store, "MIGRATIONS", (*store.MIGRATIONS, ("CREATE TABLE a (x INT) STRICT", "BOGUS STATEMENT")))
    with pytest.raises(sqlite3.OperationalError) as info:
        store.migrate(c)
    assert str(info.value) == 'near "BOGUS": syntax error'
    assert scalar(c, "PRAGMA user_version") == 1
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
    assert store.migrate(c) == 2
    assert scalar(c, "PRAGMA user_version") == 2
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
    assert store.migrate(conn_a) == 2
    a_done.set()
    t.join(10)
    assert not t.is_alive()
    assert errors == []
    assert result == [2]
    assert not [s for s in seen if "CREATE" in s]
    assert scalar(conn_b, "PRAGMA user_version") == 2
    conn_a.close()
    conn_b.close()


def test_s8_migrations_pinned() -> None:
    pins = ["585dfdbfc79381e9b6fb65d67e2b5ab88d4e7b844ca7effdb1e1037c3b43c8ad"]
    got = [hashlib.sha256("\n".join(m).encode()).hexdigest() for m in store.MIGRATIONS]
    assert got == pins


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
    assert scalar(c, "PRAGMA user_version") == 1
    assert scalar(c, "PRAGMA application_id") == MOSS_APP_ID
    assert scalar(c, "PRAGMA journal_mode") == "wal"
    c.close()


def test_s11_reopen_is_idempotent(tmp_path: Path) -> None:
    p = fresh(tmp_path)
    open_store(p).close()
    c = open_store(p)
    assert scalar(c, "PRAGMA user_version") == 1
    assert scalar(c, "SELECT count(*) FROM sqlite_schema WHERE name = 'app_meta'") == 1
    c.close()


def test_s11d_notadb_closes_and_chains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = fresh(tmp_path)
    p.write_bytes(os.urandom(100))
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
