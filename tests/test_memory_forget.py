"""Part V3: forgetting removes the rows and the bytes (rows T30 to T33)."""

import logging
import re
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW, World, put_row
from memory_world import active, add, person, plan, rhythm, set_status, shoes, step

from moss import confirm, memory, receipt, scheduler, store
from moss.memory import Word
from moss.store import SCRUB_DUE, open_store


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def count(path: Path, mark: str) -> int:
    """How often `mark` stands in the three files of the database."""
    files = [Path(f"{path}{suffix}") for suffix in ("", "-wal", "-shm")]
    return sum(f.read_bytes().count(mark.encode()) for f in files if f.exists())


def due(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM app_meta WHERE key = ?", (SCRUB_DUE,)).fetchone() is not None


def rows(w: World, table: str) -> int:
    return len([line for line in w.conn.iterdump() if line.startswith(f'INSERT INTO "{table}" ')])


# T30


def test_t30_everything_that_hangs_on_an_entry_goes_with_it(w: World) -> None:
    lena = active(w.conn, person())
    other = add(w.conn, plan("Bleibt", about=lena))
    fest = active(w.conn, plan("Laternenfest"))
    waiting = add(w.conn, Word("Fackel", source_entry=fest))
    known = active(w.conn, Word("Stockbrot", source_entry=fest))
    kept = add(w.conn, Word("Kerze", source_entry=other))
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=fest)
    assert confirm.ask(w.conn, M2, "done", NOW, step_id=fest + 1)
    assert memory.forget(w.conn, M1, entry_id=fest) is True
    assert [memory.entry(w.conn, M1, n) for n in (fest, waiting, known)] == [None] * 3
    assert rows(w, "question") == 0
    assert (rows(w, "entry"), rows(w, "plan"), rows(w, "step"), rows(w, "word")) == (3, 1, 2, 1)
    assert memory.entry(w.conn, M1, kept) is not None
    assert add(w.conn, rhythm()) == kept + 1  # a number is never given twice
    # a forgotten person leaves the plan, without the reference
    assert memory.forget(w.conn, M2, entry_id=lena) is True
    got = memory.entry(w.conn, M1, other)
    assert got is not None and got.content.about is None


def test_the_number_of_a_forgotten_reminder_is_never_given_again(w: World) -> None:
    """Moss counts tries and lost receipts by this number, in memory: a new reminder must not inherit them."""

    def new(text: str) -> int:
        return scheduler.add_reminder(w.conn, M1, text, datetime.fromtimestamp(NOW + 60, scheduler.TZ))

    first, second, third = new("Laterne"), new("Kerzen"), new("Kerzen")
    assert (second, third) == (first + 1, first + 2)
    assert memory.forget(w.conn, M1, reminder_id=second) is True  # both with this text
    assert new("Fackel") == third + 1
    assert memory.forget(w.conn, M1, reminder_id=third + 1) is True
    assert memory.forget(w.conn, M1, reminder_id=first) is True  # an older one does not take the number back
    w.conn.close()
    w.conn = open_store(w.path, create=False)
    assert new("Stockbrot") == third + 2


def test_t30_open_replacements_and_their_words_go_too(w: World) -> None:
    old = active(w.conn, shoes(26))
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    add(w.conn, Word("Fackel", source_entry=new))
    assert memory.forget(w.conn, M1, entry_id=old) is True
    assert (rows(w, "entry"), rows(w, "fact"), rows(w, "word")) == (0, 0, 0)


@pytest.mark.parametrize("status", ["proposed", "done", "rejected"])
def test_t30_an_entry_can_be_forgotten_in_every_status(w: World, status: str) -> None:
    number = add(w.conn, plan())
    set_status(w.conn, number, status)
    assert memory.forget(w.conn, M1, entry_id=number) is True
    assert (rows(w, "entry"), due(w.conn)) == (0, True)


def test_nothing_is_forgotten_for_a_foreign_or_unknown_number(w: World) -> None:
    secret = active(w.conn, plan("Geschenk"), private=True)
    put_row(w.conn, 1, None)
    before = list(w.conn.iterdump())
    assert memory.forget(w.conn, M2, entry_id=secret) is False
    assert memory.forget(w.conn, M2, entry_id=999) is False
    assert memory.forget(w.conn, M2, reminder_id=1) is False
    assert memory.forget(w.conn, M1, reminder_id=2) is False
    assert list(w.conn.iterdump()) == before


# T31: the bytes. Each trial builds a file of 150 to 400 mixed changes, then forgets the rest in two halves.


class Dice:
    """A fixed sequence per seed (a linear congruential generator): the trials are the same on every machine."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def up_to(self, n: int) -> int:
        """0 to n - 1."""
        self.state = (self.state * 6364136223846793005 + 1442695040888963407) % 2**64
        return (self.state >> 33) % n

    def between(self, low: int, high: int) -> int:
        return low + self.up_to(high - low + 1)


def busy_store(path: Path, seed: int, reminders: bool) -> tuple[sqlite3.Connection, dict[int, str]]:
    """A used store and the mark that stands in every text of each living entry (or reminder).

    One transaction for all changes: SQLite moves the same rows between the same pages, but writes them only once.
    """
    rng = Dice(seed)
    conn = open_store(path)
    conn.execute("PRAGMA synchronous = OFF")  # speed only
    conn.execute("INSERT INTO member (id, channel, address, role) VALUES (1, 'cli', 'a', 'parent')")
    conn.execute("BEGIN")
    marks: dict[int, str] = {}
    made = 0

    def fill(mark: str, limit: int) -> str:
        return " ".join([mark] * rng.between(1, limit // (len(mark) + 1)))

    for _ in range(rng.between(150, 400)):
        roll = rng.up_to(100)
        if roll < 55 or len(marks) < 5:
            made += 1
            mark = f"Q{seed:03d}x{made:05d}Z"
            if reminders:
                cur = conn.execute(
                    "INSERT INTO reminder (member_id, text, due_at) VALUES (1, ?, ?)",
                    (fill(mark, 500), rng.between(0, 10**6)),
                )
                number = cur.lastrowid
            else:
                steps = tuple(step(fill(mark, 200)) for _ in range(rng.between(1, 8)))
                number = add(conn, plan(fill(mark, 100), occasion=mark, steps=steps, note=fill(mark, 500)), by=1)
                add(conn, Word(mark, source_entry=number), by=1)
            assert number is not None
            marks[number] = mark
            continue
        number = list(marks)[rng.up_to(len(marks))]
        if roll < 85 and reminders:
            conn.execute("UPDATE reminder SET claimed_at = 9, done_at = 9, outcome = 'sent' WHERE id = ?", (number,))
        elif roll < 85:
            conn.execute("UPDATE plan SET note = ? WHERE entry_id = ?", (fill(marks[number], 500), number))
        elif reminders:
            conn.execute("DELETE FROM reminder WHERE id = ?", (number,))
            del marks[number]
        else:
            memory.forget(conn, 1, entry_id=number)
            del marks[number]
    conn.execute("COMMIT")
    return conn, marks


# Seeds of the trials. Up to SQLite 3.54 `secure_delete` and a checkpoint alone leave bytes in some of them; 3.55.0 left
# none in 300 other trials. So that every version has something to remove, the first half goes without `secure_delete`.
SEEDS = {True: (390, 296, 264, 396, 365), False: (301, 200, 175, 165, 155)}


def standing(path: Path) -> set[str]:
    """Every mark that stands anywhere in the three files of the database, forgotten or not."""
    files = [Path(f"{path}{suffix}") for suffix in ("", "-wal", "-shm")]
    return {m.decode() for f in files if f.exists() for m in re.findall(rb"Q\d{3}x\d{5}Z", f.read_bytes())}


@pytest.mark.parametrize("reminders", [True, False])
def test_t31_after_the_scrub_no_byte_is_left(tmp_path: Path, reminders: bool) -> None:
    folder = tmp_path / "d"
    folder.mkdir(mode=0o700)
    for seed in SEEDS[reminders]:
        path = folder / f"{seed}.db"
        conn, living = busy_store(path, seed, reminders)
        numbers = sorted(living)
        middle = len(numbers) // 2
        for half, secure in ((numbers[:middle], 0), (numbers[middle:], 1)):
            assert conn.execute(f"PRAGMA secure_delete = {secure}").fetchone()[0] == secure
            conn.execute("BEGIN")
            for number in half:
                if reminders:
                    assert memory.forget(conn, 1, reminder_id=number)
                else:
                    assert memory.forget(conn, 1, entry_id=number)
                del living[number]
            conn.execute("COMMIT")
            assert due(conn) is True
            if not secure:  # null control on the same file: without `VACUUM` something stays
                assert conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
                assert standing(path) > set(living.values())
            assert memory.scrub(conn) is True
            assert due(conn) is False
            assert standing(path) == set(living.values())
        assert living == {}
        conn.close()


# T32: the scrub that could not finish


def test_t32_an_open_reader_delays_it_to_the_next_start(w: World, caplog: pytest.LogCaptureFixture) -> None:
    number = active(w.conn, plan("Geheimwort"))
    w.conn.execute("PRAGMA busy_timeout = 0")
    w.reader.execute("BEGIN")
    w.reader.execute("SELECT count(*) FROM entry").fetchone()
    assert memory.forget(w.conn, M1, entry_id=number) is True
    assert memory.scrub(w.conn) is False
    assert memory.entry(w.conn, M1, number) is None
    assert due(w.conn) is True
    assert [r.getMessage() for r in caplog.records] == ["scrub incomplete, next start repeats it: busy"]
    assert count(w.path, "Geheimwort") > 0
    w.reader.execute("COMMIT")
    w.conn.close()
    w.conn = open_store(w.path)
    assert count(w.path, "Geheimwort") == 0
    assert due(w.conn) is False


def test_t32_a_crash_before_the_scrub_is_made_up_for_at_the_next_start(w: World) -> None:
    number = active(w.conn, plan("Geheimwort"))
    memory.forget(w.conn, M1, entry_id=number)
    assert count(w.path, "Geheimwort") > 0  # stopped right here
    second = open_store(w.path)
    assert count(w.path, "Geheimwort") == 0
    assert due(second) is False
    second.close()


def test_t32_a_scrub_that_fails_never_keeps_moss_from_starting(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    memory.forget(w.conn, M1, entry_id=active(w.conn, plan()))
    w.conn.execute("BEGIN")  # VACUUM is not possible inside a transaction
    assert memory.scrub(w.conn) is False
    w.conn.execute("COMMIT")
    assert [r.getMessage() for r in caplog.records] == ["scrub incomplete, next start repeats it: OperationalError"]
    monkeypatch.setattr(store, "scrub", lambda conn: False)
    open_store(w.path).close()


def test_the_scrub_keeps_its_working_copy_in_memory_and_runs_only_when_due(w: World) -> None:
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    memory.scrub(w.conn)
    w.conn.set_trace_callback(None)
    assert seen[1:4] == ["PRAGMA temp_store = MEMORY", "VACUUM", "PRAGMA wal_checkpoint(TRUNCATE)"]


def test_a_start_without_the_mark_does_not_scrub(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(store, "scrub", lambda conn: bool(calls.append(1)))
    open_store(w.path).close()
    assert calls == []
    memory.forget(w.conn, M1, entry_id=active(w.conn, plan()))
    open_store(w.path).close()
    assert calls == [1]


# T33: a reminder with everything `später` made of it


def test_t33_a_snoozed_reminder_goes_with_all_its_copies(w: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    text = "Geheimwort abholen"
    put_row(w.conn, 1, NOW - 10, text=text)
    w.conn.execute("INSERT INTO nudge VALUES (1, ?)", (NOW - 5,))
    assert receipt.settle(w.conn, M1, "later", NOW, NOW + 600).outcome == "later"
    w.conn.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = 2", (NOW + 600,))
    assert receipt.settle(w.conn, M1, "later", NOW + 700, NOW + 1400).outcome == "later"
    put_row(w.conn, 7, None, member=M2, text=text)
    put_row(w.conn, 8, None, text="Bleibt")
    add(w.conn, Word("Geheimwort", source_reminder=1), private=True)
    add(w.conn, Word("Abholung", source_reminder=3), private=True)
    kept = add(w.conn, Word("Kiste", source_reminder=7), private=True, by=M2)
    assert (rows(w, "reminder"), rows(w, "receipt"), rows(w, "nudge")) == (5, 2, 1)

    assert memory.forget(w.conn, M1, reminder_id=3) is True
    assert [(r[0], r[1]) for r in w.reminders()] == [(M2, text), (M1, "Bleibt")]
    assert (rows(w, "receipt"), rows(w, "nudge"), rows(w, "word"), rows(w, "entry")) == (0, 0, 1, 1)
    assert memory.entry(w.conn, M2, kept) is not None
    assert memory.forget(w.conn, M2, reminder_id=7) is True
    assert memory.scrub(w.conn) is True
    assert count(w.path, "Geheimwort") == 0
    assert "Geheimwort" not in caplog.text


# Two processes: each one repeats only what it has scrubbed itself


@pytest.mark.parametrize("at", ["VACUUM", "DELETE FROM app_meta"])
def test_t32_the_mark_of_another_process_survives_this_scrub(
    w: World, caplog: pytest.LogCaptureFixture, at: str
) -> None:
    first, second = active(w.conn, plan("Geheimwort")), active(w.conn, plan("Schattenwort"))
    other = open_store(w.path)
    memory.forget(w.conn, M1, entry_id=first)
    fired: list[str] = []

    def hook(sql: str) -> None:
        if sql.startswith(at) and not fired:
            fired.append(sql)
            memory.forget(other, M1, entry_id=second)

    w.conn.set_trace_callback(hook)
    assert memory.scrub(w.conn) is False
    w.conn.set_trace_callback(None)
    assert len(fired) == 1
    assert [r.getMessage() for r in caplog.records] == ["scrub incomplete, next start repeats it: newer mark"]
    other.close()  # the other process dies before its own scrub
    assert due(w.conn) is True
    w.conn.close()
    w.conn = open_store(w.path)
    assert due(w.conn) is False
    assert count(w.path, "Geheimwort") + count(w.path, "Schattenwort") == 0


def test_t32_a_new_mark_never_equals_an_old_one(w: World) -> None:
    """The other process may scrub in between and set the mark anew: a counter from 1 would look unchanged."""
    seen = []
    for _ in range(20):
        memory.forget(w.conn, M1, entry_id=add(w.conn, plan()))
        seen.append(w.conn.execute("SELECT value FROM app_meta WHERE key = ?", (SCRUB_DUE,)).fetchone()[0])
        memory.forget(w.conn, M1, entry_id=add(w.conn, plan()))  # while the mark is still there
        seen.append(w.conn.execute("SELECT value FROM app_meta WHERE key = ?", (SCRUB_DUE,)).fetchone()[0])
        assert memory.scrub(w.conn) is True
        assert due(w.conn) is False
    assert len(set(seen)) == 40
    assert all(value.isascii() and value.isdigit() for value in seen)
