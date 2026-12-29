"""Encrypted backup of the database, also while moss runs, and the way back: python -m moss.backup make|restore|swap.

`make` copies the database into memory, removes there what was forgotten, checks the copy and hands it to `gpg`. It
needs only the public key. The plain database never touches the disk, not as a temporary file either. `restore` writes
a new file and never over one. `swap` puts that file in the place of the database and lays the old one aside.
Printed are numbers, days and the names of files, never content. How to use it: docs/backup.md.
"""

import argparse
import contextlib
import fcntl
import os
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, get_args

from moss import crash, memory, store
from moss.scheduler import TZ

GPG_PLACES: Final = ("/opt/homebrew/bin/gpg", "/usr/bin/gpg")  # Homebrew on the Mac, Debian on the Pi
GPG_SECONDS: Final = 300
KEEP: Final = timedelta(days=14)
KEEP_LAST: Final = 3
MAX_IMAGE: Final = 200_000_000  # bytes. A family needs a few million; a hostile file could fill the memory of the Pi
STAMP: Final = "%Y%m%dT%H%M%SZ"
OWN: Final = re.compile(r"moss-([0-9]{8}T[0-9]{6}Z)\.db\.gpg(\.part)?")  # `.part`: left by a run that was killed
SIDECARS: Final = ("-wal", "-shm", "-journal")
SHM_IN_USE: Final = 128  # sqlite.org/walformat.html: every open connection holds a shared lock on this byte of `-shm`


class BackupError(Exception):
    """str(exc) is a fixed sentence, never data."""


# ---- the copy ----------------------------------------------------------------------------------------------------


def _memory() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", autocommit=True)
    conn.execute("PRAGMA temp_store = MEMORY")  # else `VACUUM` and the check write plain pages into temporary files
    for name, value, _ in store.HARDENING:
        conn.execute(f"PRAGMA {name}={value}")
    return conn


def _check(conn: sqlite3.Connection) -> None:
    if store._check_owner(conn) == 0:
        raise store.StoreError("not a moss database")
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise store.StoreError("database damaged")


def image_of(db: Path) -> bytes:
    """The whole database as the bytes of one file. Reads only: no migration, no change, moss may run. Without what says
    who has done something: moss keeps that for a week at most, and a backup longer. The sums of the pilot and the
    list of messages stay out for the same reason: moss deletes them after a while."""
    store._check_dir(db.parent)
    fd = store._open_file(db, create=False)
    try:
        store._check_header(fd, db)
    finally:
        os.close(fd)  # before SQLite opens the file: closing it later would drop SQLite's own locks
    source = sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True, autocommit=True, timeout=5.0)
    with contextlib.closing(source), contextlib.closing(_memory()) as copy:
        source.execute("BEGIN")
        source.execute("SELECT count(*) FROM sqlite_schema").fetchone()  # holds one state; `backup` alone waits forever
        source.backup(copy)
        _check(copy)
        there = {name for (name,) in copy.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        for name in ("undo", "report", "choice", "pilot_count", "audit"):
            if name in there:  # not before version 14 or 15
                copy.execute(f"DELETE FROM {name}")  # noqa: S608 - only these five
        copy.execute("VACUUM")  # writes every page anew: nothing forgotten is left between the rows
        image = copy.serialize()
    return image[:18] + b"\x01\x01" + image[20:]  # "not in WAL mode": whole without a `-wal` beside it


@contextlib.contextmanager
def _opened(image: bytes) -> Iterator[sqlite3.Connection]:
    """The image in memory. Refuses what is not a whole database of moss."""
    if image[:16] != b"SQLite format 3\x00":
        raise store.StoreError("not a moss database")
    with contextlib.closing(_memory()) as conn:
        conn.deserialize(image)
        _check(conn)
        yield conn


def numbers_in(image: bytes) -> str | None:
    """How much is in it, read as moss reads it. None when moss cannot read all of it. Refuses a damaged database."""
    with _opened(image) as conn:
        try:
            store.migrate(conn)  # only this copy in memory; the file gets it when moss opens it
            members = [number for (number,) in conn.execute("SELECT id FROM member")]
            (reminders,) = conn.execute("SELECT count(*) FROM reminder").fetchone()
            entries = {
                e.id
                for viewer in (memory.SHARED, *members)  # a private one is seen only by its own parent
                for kind in get_args(memory.Kind)
                for status in get_args(memory.Status)
                for e in memory.entries(conn, viewer, kind, status)
            }
        except Exception:  # whatever it is, a backup with one bad entry is better than none
            return None
    return f"{len(members)} Mitglieder, {len(entries)} Einträge, {reminders} Erinnerungen"


# ---- gpg ---------------------------------------------------------------------------------------------------------


def _gpg(args: list[str], data: bytes) -> tuple[int, bytes, set[str]]:
    """Exit status, output and the status words of `gpg`. Its other messages are dropped."""
    program = next((place for place in GPG_PLACES if os.access(place, os.X_OK)), None)
    if program is None:
        raise BackupError("gpg fehlt. Bitte GnuPG installieren.")
    options = ["--batch", "--no-tty", "--no-options", "--no-random-seed-file", "--status-fd", "2", "--output", "-"]
    try:
        done = subprocess.run(
            [program, *options, *args], input=data, capture_output=True, timeout=GPG_SECONDS, check=False
        )
    except subprocess.TimeoutExpired:
        raise BackupError("gpg hat nicht geantwortet.") from None
    words = {line.split()[1] for line in done.stderr.splitlines() if line.startswith(b"[GNUPG:] ")}
    return done.returncode, done.stdout, {word.decode("ascii", "replace") for word in words}


def _check_public_key(key: Path) -> None:
    """Whoever can change this file can read every later backup. And the private key must not lie on this device."""
    try:
        st = os.stat(key)
        text = key.read_bytes()
    except OSError:
        raise BackupError("Den öffentlichen Schlüssel kann ich nicht lesen.") from None
    if b"PRIVATE KEY" in text:
        raise BackupError("In der Schlüsseldatei steht der private Schlüssel. Er gehört nicht auf dieses Gerät.")
    if not text.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----"):
        raise BackupError("Die Schlüsseldatei enthält keinen öffentlichen Schlüssel.")
    if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022:
        raise BackupError("Die Schlüsseldatei können andere ändern. Bitte die Rechte auf 0600 setzen.")


def seal(image: bytes, key: Path) -> bytes:
    args = ["--no-keyring", "--recipient-file", str(key.absolute()), "--encrypt"]
    status, sealed, words = _gpg(args, image)
    if status != 0 or "END_ENCRYPTION" not in words or not sealed:
        raise BackupError("gpg konnte nicht verschlüsseln. Es gibt keine neue Sicherung.")
    return sealed


def unseal(sealed: bytes) -> bytes:
    # `error`: a file that wants a passphrase is none of ours, so nobody is asked for one
    args = ["--pinentry-mode", "error", "--max-output", str(MAX_IMAGE), "--decrypt"]
    status, image, words = _gpg(args, sealed)
    if status == 0 and "DECRYPTION_OKAY" in words:
        return image
    if "NO_SECKEY" in words:
        raise BackupError("Der private Schlüssel zu dieser Sicherung fehlt.")
    raise BackupError("Die Sicherung ist beschädigt, verändert oder zu groß.")


def is_sealed(data: bytes) -> bool:
    """Does this begin as `seal` writes it: keys for a recipient, then encrypted data (RFC 9580, 4.2 and 5)? It asks no
    `gpg` and no key, so it says nothing about whether the rest is whole."""
    at, has_key = 0, False
    while at + 6 < len(data) and data[at] & 0x80:
        first, size = data[at], data[at + 1]
        tag = first & 0x3F if first & 0x40 else first >> 2 & 0x0F
        if tag in (18, 20):  # encrypted and protected against changes
            return has_key
        if tag != 1:  # not a key for a recipient
            return False
        if first & 0x40:
            head = 2
            if size >= 192:  # no such key is that long
                return False
        else:
            head = 1 + (1 << (first & 3))
            if head > 5:  # a length that is not told
                return False
            size = int.from_bytes(data[at + 1 : at + head])
        at, has_key = at + head + size, True
    return False


# ---- files -------------------------------------------------------------------------------------------------------


def _sync(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _move(old: Path, new: Path) -> None:
    """Like a rename, but it fails when `new` exists."""
    os.link(old, new, follow_symlinks=False)
    os.unlink(old)


def _write_new(path: Path, data: bytes, place: Callable[[Path, Path], None]) -> None:
    """The file gets its name only once it is whole and on the disk."""
    part = path.with_name(f"{path.name}.part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with open(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(fd)
        if os.path.lexists(path):
            raise FileExistsError
        place(part, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
        raise
    _sync(path.parent)


def is_name(name: str) -> bool:
    """Is this the name of a finished backup?"""
    return _made_at(name) is not None and not name.endswith(".part")


def _made_at(name: str) -> datetime | None:
    if (match := OWN.fullmatch(name)) is None:
        return None
    try:
        return datetime.strptime(match[1], STAMP).replace(tzinfo=UTC)
    except ValueError:  # the 31st of February: not a name that moss gives
        return None


def files_in(folder: Path) -> list[str]:
    """The names of the plain files. A link counts for nothing."""
    with os.scandir(folder) as found:
        return [entry.name for entry in found if entry.is_file(follow_symlinks=False)]


def outdated(names: Iterable[str], now: datetime) -> list[str] | None:
    """Which of these may go, here as in the Drive: own names older than 14 days, but never the last three backups.

    None when one is dated after now: the clock is wrong or was, so no age counts and nothing may go.
    """
    own = sorted(((at, name) for name in set(names) if (at := _made_at(name)) is not None), reverse=True)
    if own and own[0][0] > now:
        return None
    last = [name for _, name in own if is_name(name)][:KEEP_LAST]
    return [name for at, name in own if at < now - KEEP and name not in last]


def clear(folder: Path, now: datetime) -> int | None:
    """Delete what is outdated. How many it deleted, or None: see `outdated`."""
    if (old := outdated(files_in(folder), now)) is None:
        return None
    for name in old:
        os.unlink(folder / name)
    return len(old)


# ---- the three commands ------------------------------------------------------------------------------------------


def make(db: Path, folder: Path, key: Path, now: datetime) -> str:
    _check_public_key(key)
    if not folder.is_dir():
        raise BackupError("Den Ordner für die Sicherungen gibt es nicht.")
    image = image_of(db)
    numbers = numbers_in(image)
    path = folder / f"moss-{now.astimezone(UTC).strftime(STAMP)}.db.gpg"
    _write_new(path, seal(image, key), os.rename)  # no hard link: a stick may not know them
    done = f"Gesichert: {path.name}"
    if numbers is None:
        raise BackupError(f"{done}, aber moss kann nicht alles darin lesen, darum bleiben alle alten liegen.")
    if len(image) > MAX_IMAGE:
        raise BackupError(f"{done}, aber sie ist größer, als `restore` annimmt, darum bleiben alle alten liegen.")
    try:
        cleared = clear(folder, now)
    except OSError:
        raise BackupError(f"{done}. {numbers}. Alte Sicherungen ließen sich nicht löschen.") from None
    if cleared is None:
        return f"{done}. {numbers}. Nichts gelöscht: Eine Datei trägt einen Tag in der Zukunft. Stimmt die Uhr?"
    return f"{done}. {numbers}. Alte gelöscht: {cleared}."


def restore(source: Path, target: Path, now: datetime) -> str:
    store._check_dir(target.parent)
    if any(os.path.lexists(f"{target}{suffix}") for suffix in ("", ".part", *SIDECARS)):
        raise BackupError("Das Ziel gibt es schon. Ich überschreibe nichts, bitte einen neuen Namen nehmen.")
    at = _made_at(source.name)
    if at is not None and at > now + timedelta(days=1):
        raise BackupError("Die Sicherung trägt einen Tag in der Zukunft. Die Uhr war falsch, oder sie ist nicht echt.")
    image = unseal(source.read_bytes())
    numbers = numbers_in(image) or "Achtung: moss kann nicht alles darin lesen"
    _write_new(target, image, _move)
    day = "" if at is None else f"Sicherung vom {at.astimezone(TZ):%d.%m.%Y}. "
    return f"Zurückgeholt: {target.name}. {day}{numbers}."


@contextlib.contextmanager
def _nobody_uses(db: Path) -> Iterator[None]:
    """Refuses while another process has the database open, and keeps moss from starting with it."""
    with contextlib.ExitStack() as held:
        try:
            with contextlib.suppress(FileNotFoundError):  # SQLite removes it with the last connection
                fd = os.open(f"{db}-shm", os.O_RDWR | os.O_NOFOLLOW)
                held.callback(os.close, fd)
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, SHM_IN_USE)
            held.enter_context(store.only_moss(db))
        except BlockingIOError, PermissionError, store.InUse:
            raise BackupError("moss läuft noch oder etwas anderes nutzt die Datenbank. Nichts geändert.") from None
        yield


def swap(new: Path, db: Path, now: datetime) -> str:
    store._check_dir(db.parent)
    os.close(store._open_file(db, create=False))  # only looks at it: the old one may be damaged
    if new.parent.resolve() != db.parent.resolve():
        raise BackupError("Die neue Datei muss im selben Ordner liegen wie die Datenbank.")
    if new.name == db.name:
        raise BackupError("Das ist zweimal dieselbe Datei.")
    with _nobody_uses(db):
        # As moss would at its start: check it, bring it to the schema of this moss. The last one to close it folds all
        # into the one file, so a file left beside it means that somebody still uses it.
        store.open_store(new, create=False).close()
        if any(os.path.lexists(f"{new}{suffix}") for suffix in SIDECARS):
            raise BackupError("Die neue Datei ist noch in Benutzung. Nichts geändert.")
        aside = db.with_name(f"{db.name}.alt-{now.astimezone(UTC).strftime(STAMP)}")
        if any(os.path.lexists(f"{aside}{suffix}") for suffix in ("", *SIDECARS)):
            raise BackupError("Den Namen für die alte Datenbank gibt es schon. Bitte noch einmal versuchen.")
        # the database first: without it moss does not start, so a crash in between can lose nothing
        moves = [(db, aside)]
        moves += [(Path(f"{db}{s}"), Path(f"{aside}{s}")) for s in SIDECARS if os.path.lexists(f"{db}{s}")]
        done: list[tuple[Path, Path]] = []
        try:
            for old, place in [*moves, (new, db)]:
                _move(old, place)
                done.append((old, place))
        except BaseException:
            for old, place in reversed(done):
                _move(place, old)
            raise
        _sync(db.parent)
    return f"Getauscht. Die alte Datenbank liegt jetzt in {aside.name}."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-backup")
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("make")
    one.add_argument("--db", type=Path, required=True)
    one.add_argument("--to", type=Path, required=True)
    one.add_argument("--key", type=Path, required=True)
    two = sub.add_parser("restore")
    two.add_argument("--from", type=Path, required=True, dest="source")
    two.add_argument("--to", type=Path, required=True)
    three = sub.add_parser("swap")
    three.add_argument("--new", type=Path, required=True)
    three.add_argument("--db", type=Path, required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    now = datetime.now(UTC)
    try:
        if args.command == "make":
            line = make(args.db, args.to, args.key, now)
        elif args.command == "restore":
            line = restore(args.source, args.to, now)
        else:
            line = swap(args.new, args.db, now)
    except BackupError as exc:
        line = str(exc)
    except store.StoreError as exc:
        line = f"Die Datenbank ist nicht in Ordnung: {exc}."
    except sqlite3.Error as exc:
        line = f"Die Datenbank ist nicht in Ordnung: {store._message_for(exc)}."
    except OSError as exc:
        line = f"Das ging nicht: {exc.strerror or type(exc).__name__}."  # never its name: that is a path
    else:
        print(line)
        return 0
    print(f"moss-backup: {line}", file=sys.stderr)
    return 3


if __name__ == "__main__":
    crash.keep_quiet()
    crash.hear_a_stop()
    sys.exit(main())
