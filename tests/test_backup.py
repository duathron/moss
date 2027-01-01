"""Part V13, task 1: backup, way back, clearing (rows B1 to B9). Throwaway keys in a GNUPGHOME of their own."""

import os
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import NamedTuple

import pytest
from confirm_world import M1, World, put_row
from memory_world import add, plan

from moss import backup, memory, store
from moss.backup import BackupError
from moss.store import StoreError, open_store

GPG = next((place for place in backup.GPG_PLACES if os.access(place, os.X_OK)), None)
needs_gpg = pytest.mark.skipif(GPG is None, reason=f"no gpg at {' or '.join(backup.GPG_PLACES)}")
NOW = datetime(2027, 1, 15, 2, 30, tzinfo=UTC)
NAME = "moss-20270115T023000Z.db.gpg"
WORD = "Quastenflosser"  # stands in every free text of the invented family, and never in an output


class Keys(NamedTuple):
    home: Path  # GNUPGHOME with the private key
    public: Path
    private: Path
    empty: Path  # a GNUPGHOME without any key; its question for a passphrase only leaves the file `asked`


@pytest.fixture(scope="session")
def keys() -> Iterator[Keys]:
    # directly below TMPDIR: the path of a socket of gpg-agent may have only about 100 characters
    with tempfile.TemporaryDirectory(prefix="mg-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        k = Keys(folder / "k", folder / "public.asc", folder / "private.asc", folder / "e")
        k.home.mkdir(mode=0o700)
        k.empty.mkdir(mode=0o700)

        def gpg(*args: str) -> bytes:
            command = [str(GPG), "--homedir", str(k.home), "--batch", "--quiet", "--passphrase", "", *args]
            return subprocess.run(command, capture_output=True, timeout=25, check=True).stdout

        try:
            gpg("--quick-generate-key", "moss-probe", "default", "default", "never")
            k.public.write_bytes(gpg("--armor", "--export", "moss-probe"))
            k.private.write_bytes(gpg("--armor", "--export-secret-keys", "moss-probe"))
            for file in (k.public, k.private):
                file.chmod(0o600)
            ask = folder / "pinentry"
            ask.write_text(f"#!/bin/sh\ntouch '{folder}/asked'\nexit 1\n")
            ask.chmod(0o700)
            (k.empty / "gpg-agent.conf").write_text(f"pinentry-program {ask}\n")
            yield k
        finally:
            for home in (k.home, k.empty):
                stop = [str(Path(str(GPG)).with_name("gpgconf")), "--homedir", str(home), "--kill", "all"]
                subprocess.run(stop, capture_output=True, timeout=25, check=False)


@pytest.fixture
def w(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    """moss runs: its connection stays open. Two members, two plans (one private), one reminder."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("GNUPGHOME", raising=False)
    (tmp_path / "home").mkdir(mode=0o700)
    (tmp_path / "out").mkdir(mode=0o700)
    world = World(tmp_path)
    world.conn.execute("UPDATE member SET address = ? WHERE id = ?", (WORD, M1))
    world.conn.execute("INSERT INTO app_meta VALUES ('x', ?)", (WORD,))
    add(world.conn, plan(WORD, note=WORD))
    add(world.conn, plan(WORD), private=True)
    put_row(world.conn, 1, None, text=WORD)
    yield world
    world.close()


def out(w: World) -> Path:
    return w.path.parent.parent / "out"


def listing(folder: Path) -> dict[str, bytes]:
    """Without the lock file of `store.only_moss`: it is empty and stays."""
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file() and p.suffix != ".lock"}


def opened(sealed: Path, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> bytes:
    with monkeypatch.context() as m:
        m.setenv("GNUPGHOME", str(keys.home))
        return backup.unseal(sealed.read_bytes())


def run(*args: object, gnupghome: Path | None = None, before: str = "") -> tuple[int, str, str]:
    """The real entry in a process of its own. Whatever it prints, it is no content."""
    env = {k: v for k, v in os.environ.items() if k != "GNUPGHOME"} | {"PYTHONIOENCODING": "utf-8"}
    if gnupghome is not None:
        env["GNUPGHOME"] = str(gnupghome)
    start = ["-c", f"import sys\n{before}\nfrom moss import backup\nsys.exit(backup.main())"]
    command = [sys.executable, *(start if before else ["-m", "moss.backup"]), *map(str, args)]
    done = subprocess.run(command, env=env, capture_output=True, timeout=25, check=False)
    printed, errors = done.stdout.decode(), done.stderr.decode()
    assert WORD not in printed + errors and "Traceback" not in errors
    return done.returncode, printed, errors


# ---- there and back, as a person does it


@needs_gpg
def test_there_and_back_through_the_real_entry(w: World, keys: Keys) -> None:
    store.allow_calendar(w.conn, 1, WORD, None)
    store.set_target(w.conn, 1)
    store.enter_appointment(w.conn, M1, ("2027-02-10", None, "10:00", WORD), 60, 1, health=True)  # waits for Google
    rc, line, err = run("make", "--db", w.path, "--to", out(w), "--key", keys.public)
    assert (rc, err) == (0, "")
    (sealed,) = out(w).iterdir()
    assert line == (f"Gesichert: {sealed.name}. 2 Mitglieder, 2 Einträge, 1 Erinnerungen. Alte gelöscht: 0.\n")
    assert sealed.stat().st_mode & 0o777 == 0o600
    new = w.path.with_name("neu.db")
    rc, line, err = run("restore", "--from", sealed, "--to", new, gnupghome=keys.home)
    day = datetime.now(backup.TZ).strftime("%d.%m.%Y")
    assert (rc, err) == (0, "")
    assert line == f"Zurückgeholt: neu.db. Sicherung vom {day}. 2 Mitglieder, 2 Einträge, 1 Erinnerungen.\n"
    assert new.stat().st_mode & 0o777 == 0o600

    def looks() -> dict[str, tuple[int, int]]:
        # not read: closing a file here would drop the locks that this process, the running moss, has on it
        files = [p for p in w.path.parent.iterdir() if not p.name.endswith("-shm")]
        return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in files if p != new}

    before = looks()
    rc, line, err = run("swap", "--new", new, "--db", w.path)  # moss still runs
    assert (rc, line) == (3, "")
    assert err == "moss-backup: moss läuft noch oder etwas anderes nutzt die Datenbank. Nichts geändert.\n"
    assert looks() == before and new.exists()

    put_row(w.conn, 2, None, text="nach der Sicherung")
    w.close()
    rc, line, err = run("swap", "--new", new, "--db", w.path)
    assert (rc, err) == (0, "")
    (aside,) = w.path.parent.glob("m.db.alt-*")
    assert line == f"Getauscht. Die alte Datenbank liegt jetzt in {aside.name}.\n"
    assert not new.exists()
    for path, reminders in ((w.path, 1), (aside, 2)):
        conn = open_store(path, create=False)
        assert conn.execute("SELECT count(*) FROM reminder").fetchone() == (reminders,)
        assert [one.title for one in store.waiting_entries(conn)] == [WORD] == [*store.titles_that_stay(conn)]
        assert store.target_calendar(conn) is not None
        conn.close()


# ---- B1 to B4, B9: what is in the backup, and what the backup does to the database


@needs_gpg
def test_b1_the_newest_entry_is_in_it_and_moss_goes_on(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    put_row(w.conn, 2, None, text="eben erst gesagt")
    assert b"eben erst gesagt" not in w.path.read_bytes()  # so far only in the file beside it
    backup.make(w.path, out(w), keys.public, NOW)
    assert b"eben erst gesagt" in opened(out(w) / NAME, keys, monkeypatch)
    put_row(w.conn, 3, None, text="danach")
    other = sqlite3.connect(w.path)
    assert other.execute("SELECT count(*) FROM reminder").fetchone() == (3,)
    other.close()


@needs_gpg
def test_b2_no_file_on_the_disk_has_a_readable_word(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    root = w.path.parent.parent
    monkeypatch.setenv("TMPDIR", str(root / "home"))
    backup.make(w.path, out(w), keys.public, NOW)
    files = [p for p in root.rglob("*") if p.is_file()]
    assert {p.parent.name for p in files if WORD.encode() in p.read_bytes()} == {"d"}  # only the database itself
    assert [p for p in files if p.parent.name != "d"] == [out(w) / NAME]
    assert opened(out(w) / NAME, keys, monkeypatch).count(WORD.encode()) >= 5


def test_b2_the_plain_copy_needs_no_temporary_file(w: World) -> None:
    """A file that SQLite makes and deletes at once is not seen above. Here the process may not write a single byte."""
    w.conn.execute("BEGIN")
    w.conn.executemany("INSERT INTO app_meta VALUES (?, ?)", [(f"k{i}", "x" * 400) for i in range(20_000)])
    w.conn.execute("COMMIT")
    code = (
        "import resource, sys\nfrom pathlib import Path\nfrom moss import backup\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))\n"
        "print(len(backup.image_of(Path(sys.argv[1]))) > 8_000_000)"
    )
    done = subprocess.run([sys.executable, "-c", code, str(w.path)], capture_output=True, timeout=25, check=False)
    assert (done.returncode, done.stdout) == (0, b"True\n"), done.stderr.decode()


def test_b3_what_was_forgotten_is_not_in_it(w: World) -> None:
    number = add(w.conn, plan("Geheimfach", note="Geheimfach"))
    w.conn.execute("PRAGMA secure_delete = OFF")  # the worst case: the deleted bytes stay in the file
    assert memory.forget(w.conn, M1, entry_id=number)
    w.conn.execute("PRAGMA wal_checkpoint")
    assert b"Geheimfach" in w.path.read_bytes()
    image = backup.image_of(w.path)
    assert b"Geheimfach" not in image and WORD.encode() in image


@needs_gpg
def test_b4_only_the_database_is_in_it(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    (w.path.parent / "claude.env").write_text("KEY=erfundenes-geheimnis\n")
    (w.path.parent / "leben.txt").write_text("https://example.invalid/erfundenes-geheimnis\n")
    backup.make(w.path, out(w), keys.public, NOW)
    image = opened(out(w) / NAME, keys, monkeypatch)
    pages, size = int.from_bytes(image[28:32], "big"), int.from_bytes(image[16:18], "big")
    assert image.startswith(b"SQLite format 3\x00") and len(image) == pages * size
    assert b"erfundenes-geheimnis" not in image


def test_b9_a_newer_program_does_not_change_the_database(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    before = listing(w.path.parent)
    later = (*store.MIGRATIONS, ("CREATE TABLE later (x TEXT) STRICT",))
    monkeypatch.setattr(store, "MIGRATIONS", later)
    image = backup.image_of(w.path)
    after = listing(w.path.parent)
    assert {n: d for n, d in after.items() if n != "m.db-shm"} == {n: d for n, d in before.items() if n != "m.db-shm"}
    assert backup.numbers_in(image) == "2 Mitglieder, 2 Einträge, 1 Erinnerungen"
    assert w.conn.execute("PRAGMA user_version").fetchone() == (len(later) - 1,)


# ---- B5: a broken backup never gets the name, and nothing old is deleted

OLD = [f"moss-202601{day:02d}T023000Z.db.gpg" for day in range(1, 6)]


def with_old(w: World) -> dict[str, bytes]:
    for name in OLD:
        (out(w) / name).write_bytes(b"alt")
    return listing(out(w))


def fake_gpg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    program = tmp_path / "gpg"
    program.write_text(f"#!/bin/sh\ncat > /dev/null\n{script}\n")
    program.chmod(0o700)
    monkeypatch.setattr(backup, "GPG_PLACES", (str(program),))


@needs_gpg
@pytest.mark.parametrize("damage", ["page", "value"])
def test_b5_a_damaged_database(w: World, keys: Keys, damage: str) -> None:
    before = with_old(w)
    if damage == "value":  # one that the table does not allow: only the check finds it, copying does not
        w.conn.execute("PRAGMA ignore_check_constraints = ON")
        w.conn.execute("UPDATE member SET active = 7")
    w.close()
    if damage == "page":
        data = bytearray(w.path.read_bytes())
        data[4096 * 3 : 4096 * 3 + 200] = b"\xff" * 200
        w.path.write_bytes(data)
    rc, line, err = run("make", "--db", w.path, "--to", out(w), "--key", keys.public)
    assert (rc, line) == (3, "") and err.startswith("moss-backup: Die Datenbank ist nicht in Ordnung: ")
    assert listing(out(w)) == before


@needs_gpg
def test_b5_a_full_disk(w: World, keys: Keys) -> None:
    before = with_old(w)
    full = "import resource; resource.setrlimit(resource.RLIMIT_FSIZE, (900, 900))"
    rc, line, err = run("make", "--db", w.path, "--to", out(w), "--key", keys.public, before=full)
    assert (rc, line, err) == (3, "", "moss-backup: Das ging nicht: File too large.\n")
    assert listing(out(w)) == before


@needs_gpg
def test_b5_stopped_in_the_middle(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    before = with_old(w)

    def stop(_fd: int) -> None:
        # what a hard kill would leave here: not the final name yet
        assert listing(out(w)).keys() - before.keys() == {f"{NAME}.part"}
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", stop)
    with pytest.raises(KeyboardInterrupt):
        backup.make(w.path, out(w), keys.public, NOW)
    assert listing(out(w)) == before


@pytest.mark.parametrize(
    "script",
    [
        "printf half; exit 2",
        "printf '[GNUPG:] END_ENCRYPTION\\n' >&2; printf half; exit 2",
        "printf half",  # says all is well, but not that it came to the end
        "printf '[GNUPG:] END_ENCRYPTION\\n' >&2",  # nothing came out
    ],
)
def test_b5_gpg_breaks(w: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    before = with_old(w)
    fake_gpg(tmp_path, monkeypatch, script)
    with pytest.raises(BackupError, match="konnte nicht verschlüsseln"):
        backup.make(w.path, out(w), some_public_key(tmp_path), NOW)
    assert listing(out(w)) == before


def test_b5_gpg_is_missing(w: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = with_old(w)
    monkeypatch.setattr(backup, "GPG_PLACES", (str(tmp_path / "gpg"),))
    with pytest.raises(BackupError, match="gpg fehlt"):
        backup.make(w.path, out(w), some_public_key(tmp_path), NOW)
    assert listing(out(w)) == before


@needs_gpg
def test_b5_an_entry_that_moss_cannot_read(w: World, keys: Keys) -> None:
    """The backup is kept and can be brought back, but it never takes the place of an older one."""
    before = with_old(w)
    w.conn.execute("PRAGMA foreign_keys = OFF")
    w.conn.execute("DELETE FROM plan WHERE entry_id = 1")  # the head of an entry without its content
    rc, line, err = run("make", "--db", w.path, "--to", out(w), "--key", keys.public)
    (name,) = listing(out(w)).keys() - before.keys()
    assert (rc, line) == (3, "")
    assert err == (
        f"moss-backup: Gesichert: {name}, aber moss kann nicht alles darin lesen, darum bleiben alle alten liegen.\n"
    )
    assert before.items() <= listing(out(w)).items()
    new = w.path.with_name("neu.db")
    rc, line, err = run("restore", "--from", out(w) / name, "--to", new, gnupghome=keys.home)
    assert (rc, err) == (0, "")
    assert line.endswith(". Achtung: moss kann nicht alles darin lesen.\n")
    conn = sqlite3.connect(new)
    assert conn.execute("SELECT count(*) FROM plan").fetchone() == (1,)  # the other one is there
    conn.close()


def test_b5_the_copy_is_looked_at_once_more(w: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = with_old(w)
    image = bytearray(backup.image_of(w.path))
    image[4096 * 3 : 4096 * 3 + 200] = b"\xff" * 200
    monkeypatch.setattr(backup, "image_of", lambda _: bytes(image))
    with pytest.raises((StoreError, sqlite3.Error)):
        backup.make(w.path, out(w), some_public_key(tmp_path), NOW)
    assert listing(out(w)) == before


@needs_gpg
def test_b5_a_second_one_in_the_same_second(w: World, keys: Keys) -> None:
    backup.make(w.path, out(w), keys.public, NOW)
    before = listing(out(w))
    with pytest.raises(FileExistsError):
        backup.make(w.path, out(w), keys.public, NOW)
    assert listing(out(w)) == before


def test_b1_the_copy_is_made_in_one_transaction(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    class Watched(sqlite3.Connection):
        def backup(self, *args: object, **options: object) -> None:
            seen.append(self.in_transaction)
            super().backup(*args, **options)

    monkeypatch.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=Watched))
    backup.image_of(w.path)
    assert seen == [True]


# ---- the key


def some_public_key(tmp_path: Path) -> Path:
    key = tmp_path / "some.asc"
    key.write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\n")
    key.chmod(0o600)
    return key


@needs_gpg
def test_the_private_key_is_refused_and_a_file_others_can_change(w: World, keys: Keys, tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="gehört nicht auf dieses Gerät"):
        backup.make(w.path, out(w), keys.private, NOW)
    both = tmp_path / "both.asc"
    both.write_bytes(keys.public.read_bytes() + keys.private.read_bytes())
    with pytest.raises(BackupError, match="gehört nicht auf dieses Gerät"):
        backup.make(w.path, out(w), both, NOW)
    open_to_all = tmp_path / "open.asc"
    open_to_all.write_bytes(keys.public.read_bytes())
    open_to_all.chmod(0o666)
    with pytest.raises(BackupError, match="können andere ändern"):
        backup.make(w.path, out(w), open_to_all, NOW)
    assert listing(out(w)) == {}


# ---- B6: clearing


def test_b6_only_own_old_files_go_and_three_stay(tmp_path: Path) -> None:
    def name(days: int) -> str:
        return f"moss-{(NOW - timedelta(days=days)).strftime(backup.STAMP)}.db.gpg"

    foreign = {
        "moss.db",
        "urlaub.jpg",
        f"kopie-{name(60)}",
        f"{name(60)}.txt",
        name(60).replace("moss", "Moss"),
        "moss-20260231T023000Z.db.gpg",  # a day that does not exist
        "moss-2026-01-01.db.gpg",
    }
    for file in foreign | {name(d) for d in range(20)} | {f"{name(40)}.part", f"{name(1)}.part"}:
        (tmp_path / file).write_bytes(b"x")
    (tmp_path / name(50)).mkdir()
    (tmp_path / name(51)).symlink_to(tmp_path / "moss.db")
    assert backup.clear(tmp_path, NOW) == 6  # 15 to 19 days, and what a killed run left 40 days ago
    kept = foreign | {name(d) for d in range(15)} | {f"{name(1)}.part", name(50), name(51)}
    assert {p.name for p in tmp_path.iterdir()} == kept
    # no new one for a long time
    assert backup.clear(tmp_path, NOW + timedelta(days=44)) == 13
    assert {p.name for p in tmp_path.iterdir()} == foreign | {name(d) for d in (0, 1, 2, 50, 51)}


@needs_gpg
def test_b6_a_good_backup_clears(w: World, keys: Keys) -> None:
    with_old(w)
    assert backup.make(w.path, out(w), keys.public, NOW).endswith("Alte gelöscht: 3.")
    assert sorted(listing(out(w))) == [*OLD[-2:], NAME]


FUTURE = "moss-20990101T000000Z.db.gpg"


@needs_gpg
def test_b6_with_a_file_from_the_future_nothing_is_cleared(w: World, keys: Keys) -> None:
    (out(w) / FUTURE).write_bytes(b"neu")
    before = with_old(w)
    rc, line, err = run("make", "--db", w.path, "--to", out(w), "--key", keys.public)
    assert (rc, err) == (0, "")
    assert line.endswith(". Nichts gelöscht: Eine Datei trägt einen Tag in der Zukunft. Stimmt die Uhr?\n")
    assert before.items() <= listing(out(w)).items() and len(listing(out(w))) == len(before) + 1


@needs_gpg
def test_b8_a_backup_from_the_future_is_refused(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    backup.make(w.path, out(w), keys.public, NOW)
    (out(w) / FUTURE).write_bytes((out(w) / NAME).read_bytes())
    new = w.path.with_name("neu.db")
    rc, line, err = run("restore", "--from", out(w) / FUTURE, "--to", new, gnupghome=keys.home)
    assert (rc, line) == (3, "") and "trägt einen Tag in der Zukunft" in err
    assert not new.exists()
    monkeypatch.setenv("GNUPGHOME", str(keys.home))
    with pytest.raises(BackupError, match="in der Zukunft"):
        backup.restore(out(w) / NAME, new, NOW - timedelta(hours=25))
    assert backup.restore(out(w) / NAME, new, NOW - timedelta(hours=23)).startswith("Zurückgeholt")


# ---- B7: nothing is ever written over


@pytest.mark.parametrize("taken", ["neu.db", "neu.db-wal", "neu.db-journal", "neu.db.part"])
def test_b7_restore_refuses_a_name_in_use(w: World, taken: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(backup, "unseal", lambda _: backup.image_of(w.path))
    (w.path.parent / taken).write_bytes(b"da")
    before = listing(w.path.parent)
    with pytest.raises(BackupError, match="überschreibe nichts"):
        backup.restore(w.path, w.path.with_name("neu.db"), NOW)
    assert listing(w.path.parent).keys() == before.keys()
    assert (w.path.parent / taken).read_bytes() == b"da"


def test_b7_a_file_that_appears_at_the_last_moment_stays(tmp_path: Path) -> None:
    def late(part: Path, path: Path) -> None:
        path.write_bytes(b"da")
        backup._move(part, path)

    with pytest.raises(FileExistsError):
        backup._write_new(tmp_path / "neu.db", b"neu", late)
    assert listing(tmp_path) == {"neu.db": b"da"}


def restored(w: World) -> Path:
    new = w.path.with_name("neu.db")
    backup._write_new(new, backup.image_of(w.path), backup._move)
    return new


def test_b7_swap_takes_a_damaged_database_away_with_its_side_files(w: World) -> None:
    new = restored(w)
    w.close()
    w.path.write_bytes(b"kaputt")
    Path(f"{w.path}-wal").write_bytes(b"rest")
    backup.swap(new, w.path, NOW)
    aside = "m.db.alt-20270115T023000Z"
    files = listing(w.path.parent)
    assert files.keys() == {"m.db", aside, f"{aside}-wal"}
    assert (files[aside], files[f"{aside}-wal"]) == (b"kaputt", b"rest")
    assert backup.numbers_in(backup.image_of(w.path)) == "2 Mitglieder, 2 Einträge, 1 Erinnerungen"


def test_b7_a_swap_that_breaks_puts_everything_back(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    new = restored(w)
    w.close()
    open_store(new, create=False).close()
    Path(f"{w.path}-wal").write_bytes(b"rest")
    before, real = listing(w.path.parent), backup._move

    def broken(old: Path, place: Path) -> None:
        if old == new:
            raise OSError
        real(old, place)

    monkeypatch.setattr(backup, "_move", broken)
    with pytest.raises(OSError):
        backup.swap(new, w.path, NOW)
    assert listing(w.path.parent) == before


def test_b7_swap_refuses_a_new_file_that_is_no_database(w: World) -> None:
    w.close()
    new = w.path.with_name("neu.db")
    new.write_bytes(b"irgendetwas")
    new.chmod(0o600)
    before = listing(w.path.parent)
    with pytest.raises(StoreError, match="not a moss database"):
        backup.swap(new, w.path, NOW)
    assert listing(w.path.parent) == before


def test_b7_swap_refuses_a_new_file_that_is_in_use(w: World) -> None:
    new = restored(w)
    w.close()
    other = open_store(new, create=False)
    before = {p.name for p in w.path.parent.iterdir()}
    rc, line, err = run("swap", "--new", new, "--db", w.path)
    assert (rc, line) == (3, "")
    assert err == "moss-backup: Die neue Datei ist noch in Benutzung. Nichts geändert.\n"
    assert {p.name for p in w.path.parent.iterdir()} == before | {"m.db.lock"}
    other.close()


# ---- B8: ways a backup is no good


@pytest.mark.parametrize(
    "script",
    ["printf half; printf '[GNUPG:] DECRYPTION_OKAY\\n' >&2; exit 2", "printf half"],  # one sign of the two each
)
def test_b8_gpg_must_say_twice_that_all_is_well(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    fake_gpg(tmp_path, monkeypatch, script)
    with pytest.raises(BackupError, match="beschädigt"):
        backup.unseal(b"x")


@needs_gpg
def test_b8_more_than_the_limit_is_not_unpacked(w: World, keys: Keys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GNUPGHOME", str(keys.home))
    monkeypatch.setattr(backup, "MAX_IMAGE", 1_000_000)
    assert len(backup.unseal(backup.seal(b"x" * 1_000_000, keys.public))) == 1_000_000
    with pytest.raises(BackupError, match="zu groß"):
        backup.unseal(backup.seal(b"x" * 1_000_001, keys.public))
    # `make` must not let such a one take the place of those that still come back
    before = with_old(w)
    monkeypatch.setattr(backup, "MAX_IMAGE", 1000)
    with pytest.raises(BackupError, match="größer, als `restore` annimmt"):
        backup.make(w.path, out(w), keys.public, NOW)
    assert listing(out(w)).keys() - before.keys() == {NAME} and before.items() <= listing(out(w)).items()


@needs_gpg
def test_b8_a_file_with_a_passphrase_asks_nobody(w: World, keys: Keys) -> None:
    command = [str(GPG), "--homedir", str(keys.home), "--batch", "--pinentry-mode", "loopback", "--passphrase", "x"]
    done = subprocess.run([*command, "--symmetric"], input=b"x", capture_output=True, timeout=25, check=True)
    (out(w) / OLD[0]).write_bytes(done.stdout)
    new = w.path.with_name("neu.db")
    rc, _, err = run("restore", "--from", out(w) / OLD[0], "--to", new, gnupghome=keys.empty)
    assert (rc, new.exists()) == (3, False) and "beschädigt" in err
    assert not (keys.empty.parent / "asked").exists()


@needs_gpg
def test_b8_wrong_key_changed_file_foreign_database(w: World, keys: Keys) -> None:
    backup.make(w.path, out(w), keys.public, NOW)
    good = (out(w) / NAME).read_bytes()
    foreign = sqlite3.connect(":memory:")
    foreign.execute("CREATE TABLE t (x)")
    changed = bytearray(good)
    changed[len(good) // 2] ^= 1
    broken = "Die Sicherung ist beschädigt, verändert oder zu groß."
    cases = [
        (good, keys.empty, "Der private Schlüssel zu dieser Sicherung fehlt."),
        (bytes(changed), keys.home, broken),
        (good[: len(good) // 2], keys.home, broken),
        (good[:-1], keys.home, broken),
        (b"", keys.home, broken),
        (backup.seal(foreign.serialize(), keys.public), keys.home, "not a moss database."),
        (backup.seal(b"kein SQLite", keys.public), keys.home, "not a moss database."),
    ]
    foreign.close()
    before = listing(w.path.parent).keys()
    for data, home, sentence in cases:
        (out(w) / OLD[0]).write_bytes(data)
        rc, line, err = run("restore", "--from", out(w) / OLD[0], "--to", w.path.with_name("neu.db"), gnupghome=home)
        assert (rc, line) == (3, "") and err.endswith(f"{sentence}\n"), (sentence, err)
        assert listing(w.path.parent).keys() == before
