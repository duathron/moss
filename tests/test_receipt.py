"""Part 1b: `receipt.settle`, the one transaction behind `erledigt` and `später` (rows B9-B12, B14, B29, B37)."""

import dataclasses
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, MUSTER, NOW, World, put_row

from moss import receipt, scheduler
from moss.receipt import Settled
from moss.scheduler import TZ


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def receipts(w: World) -> list[tuple[int, str, int]]:
    return w.reader.execute("SELECT reminder_id, kind, at FROM receipt ORDER BY reminder_id").fetchall()


def reminders(w: World) -> list[tuple[int, int, str, int, int | None]]:
    return w.reader.execute("SELECT id, member_id, text, due_at, done_at FROM reminder ORDER BY id").fetchall()


# B9: the reminder asked last is the one answered, newest first


def test_b9_the_newest_sent_reminder_is_settled_first(w: World) -> None:
    put_row(w.conn, 1, NOW - 100, text="Brot Muster")
    put_row(w.conn, 2, NOW - 50)
    assert receipt.settle(w.conn, M1, "done", NOW) == Settled("done", MUSTER, 1, None)
    assert receipts(w) == [(2, "done", NOW)]
    assert receipt.settle(w.conn, M1, "done", NOW + 5) == Settled("done", "Brot Muster", 0, None)
    assert receipts(w) == [(1, "done", NOW + 5), (2, "done", NOW)]


def test_b9_equal_send_times_settle_the_higher_id_first(w: World) -> None:
    put_row(w.conn, 1, NOW - 50, text="Brot Muster")
    put_row(w.conn, 2, NOW - 50)
    assert receipt.settle(w.conn, M1, "done", NOW).text == MUSTER
    assert receipts(w) == [(2, "done", NOW)]


# B10: what counts as waiting for an answer


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param(lambda c: None, id="no reminder at all"),
        pytest.param(lambda c: put_row(c, 1, None), id="only a future one"),
        pytest.param(lambda c: put_row(c, 1, NOW - 10, outcome="member_inactive"), id="member_inactive"),
        pytest.param(lambda c: put_row(c, 1, NOW - 43201), id="sent 43201 s ago"),
    ],
)
def test_b10_nothing_waits(w: World, setup: object) -> None:
    setup(w.conn)  # type: ignore[operator]
    assert receipt.settle(w.conn, M1, "done", NOW) == Settled("none", None, 0, None)
    assert receipts(w) == []


@pytest.mark.parametrize("sent", [NOW - 43200, NOW + 100])
def test_b10_the_window_edge_and_a_clock_step_back_still_settle(w: World, sent: int) -> None:
    put_row(w.conn, 1, sent)
    assert receipt.settle(w.conn, M1, "done", NOW) == Settled("done", MUSTER, 0, None)
    assert receipts(w) == [(1, "done", NOW)]


def test_b10_the_window_is_the_awaiting_constant(w: World) -> None:
    assert scheduler.AWAITING_SECONDS == 43200
    put_row(w.conn, 1, NOW - scheduler.AWAITING_SECONDS - 1)
    assert receipt.settle(w.conn, M1, "done", NOW).outcome == "none"


# B11: once


def test_b11_a_second_done_finds_nothing_and_keeps_the_first_time(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert receipt.settle(w.conn, M1, "done", NOW).outcome == "done"
    assert receipt.settle(w.conn, M1, "done", NOW + 60) == Settled("none", None, 0, None)
    assert receipt.settle(w.conn, M1, "later", NOW + 61, until=NOW + 3600).outcome == "none"
    assert receipts(w) == [(1, "done", NOW)]
    assert len(reminders(w)) == 1


def test_b11_two_connections_settle_one_reminder_exactly_once(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    barrier = threading.Barrier(2, timeout=10)
    results: list[Settled] = []
    errors: list[BaseException] = []

    def work() -> None:
        from moss.store import open_store

        c = open_store(w.path)
        try:
            barrier.wait()
            results.append(receipt.settle(c, M1, "done", NOW))
        except BaseException as exc:  # noqa: BLE001 - reported through the list, asserted below
            errors.append(exc)
        finally:
            c.close()

    threads = [threading.Thread(target=work) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert errors == []
    assert sorted(r.outcome for r in results) == ["done", "none"]
    assert receipts(w) == [(1, "done", NOW)]


# B12: the member's own reminders only


def test_b12_another_members_reminder_is_not_settled(w: World) -> None:
    put_row(w.conn, 1, NOW - 10, member=M1)
    assert receipt.settle(w.conn, M2, "done", NOW) == Settled("none", None, 0, None)
    assert receipt.settle(w.conn, M2, "later", NOW, until=NOW + 3600) == Settled("none", None, 0, None)
    assert receipts(w) == []
    assert len(reminders(w)) == 1
    assert receipt.settle(w.conn, M1, "done", NOW).outcome == "done"


# later: one transaction, a copy with the same text


def test_later_writes_the_receipt_and_a_copy_in_one_transaction(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    result = receipt.settle(w.conn, M1, "later", NOW, until=NOW + 1800)
    w.conn.set_trace_callback(None)
    assert result == Settled("later", MUSTER, 0, NOW + 1800)
    assert receipts(w) == [(1, "later", NOW)]
    assert reminders(w) == [(1, M1, MUSTER, NOW - 10, NOW - 10), (2, M1, MUSTER, NOW + 1800, None)]
    verbs = [s.split(None, 3)[0:3] for s in seen if s.split(None, 1)[0] in ("BEGIN", "INSERT", "COMMIT", "ROLLBACK")]
    assert verbs == [
        ["BEGIN", "IMMEDIATE"],
        ["INSERT", "INTO", "receipt"],
        ["INSERT", "INTO", "reminder"],
        ["COMMIT"],
    ]


def test_later_counts_the_other_waiting_reminders(w: World) -> None:
    put_row(w.conn, 1, NOW - 100, text="Brot Muster")
    put_row(w.conn, 2, NOW - 50)
    assert receipt.settle(w.conn, M1, "later", NOW, until=NOW + 1800) == Settled("later", MUSTER, 1, NOW + 1800)


def test_later_the_copy_is_due_at_until_in_berlin_time(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    receipt.settle(w.conn, M1, "later", NOW, until=NOW + 7200)
    assert datetime.fromtimestamp(reminders(w)[1][3], TZ) == datetime(2027, 1, 15, 11, 0, tzinfo=TZ)


# B14: it works or it changes nothing


def test_b14_a_copy_that_cannot_be_added_changes_nothing(w: World) -> None:
    put_row(w.conn, 1, NOW - 10, text="Zahnarzt\nMuster")  # written past text_ok, straight into the database
    assert receipt.settle(w.conn, M1, "later", NOW, until=NOW + 1800) == Settled("failed", None, 0, None)
    assert receipts(w) == []
    assert len(reminders(w)) == 1
    assert w.conn.in_transaction is False
    assert receipt.settle(w.conn, M1, "done", NOW + 1) == Settled("done", "Zahnarzt\nMuster", 0, None)


@pytest.mark.parametrize("until", [NOW, NOW - 1, 0, -5])
def test_b14_until_not_after_now_fails_without_a_write(w: World, until: int) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert receipt.settle(w.conn, M1, "later", NOW, until=until) == Settled("failed", None, 0, None)
    assert receipts(w) == []
    assert len(reminders(w)) == 1
    assert w.conn.in_transaction is False


def test_b14_later_without_until_fails(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert receipt.settle(w.conn, M1, "later", NOW) == Settled("failed", None, 0, None)
    assert receipts(w) == []


def test_b14_until_one_second_after_now_is_accepted(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert receipt.settle(w.conn, M1, "later", NOW, until=NOW + 1).outcome == "later"


@pytest.mark.parametrize("until", [2**62, 253402300800])
def test_b14_an_until_the_store_refuses_fails(w: World, until: int) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert receipt.settle(w.conn, M1, "later", NOW, until=until) == Settled("failed", None, 0, None)
    assert receipts(w) == []
    assert len(reminders(w)) == 1


class Failing:
    """A connection that raises on the first statement starting with `prefix`; everything else goes through."""

    def __init__(self, real: sqlite3.Connection, prefix: str, exc: BaseException) -> None:
        self.real = real
        self.prefix = prefix
        self.exc = exc
        self.seen: list[str] = []

    @property
    def in_transaction(self) -> bool:
        return self.real.in_transaction

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        self.seen.append(sql)
        if sql.startswith(self.prefix):
            raise self.exc
        return self.real.execute(sql, *args)


@pytest.mark.parametrize("exc", [sqlite3.OperationalError("disk I/O error"), KeyboardInterrupt()])
def test_b14_an_error_after_the_receipt_insert_rolls_everything_back(w: World, exc: BaseException) -> None:
    put_row(w.conn, 1, NOW - 10)
    wrapped = Failing(w.conn, "INSERT INTO reminder", exc)
    with pytest.raises(type(exc)):
        receipt.settle(wrapped, M1, "later", NOW, until=NOW + 1800)  # type: ignore[arg-type]
    assert wrapped.seen[-1] == "ROLLBACK"
    assert "COMMIT" not in wrapped.seen
    assert w.conn.in_transaction is False
    assert receipts(w) == []
    assert len(reminders(w)) == 1
    assert receipt.settle(w.conn, M1, "done", NOW + 1).outcome == "done"


def test_b14_a_busy_database_raises_before_any_transaction(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    other = sqlite3.connect(w.path, autocommit=True, timeout=0.05)
    other.execute("BEGIN IMMEDIATE")
    busy = sqlite3.connect(w.path, autocommit=True, timeout=0.05)
    wrapped = Failing(busy, "never matches", RuntimeError())
    with pytest.raises(sqlite3.OperationalError):
        receipt.settle(wrapped, M1, "done", NOW)  # type: ignore[arg-type]
    assert wrapped.seen == ["BEGIN IMMEDIATE"]  # no ROLLBACK for a transaction that never began
    other.execute("ROLLBACK")
    other.close()
    busy.close()


# B29 (part): the one waiting-for-an-answer condition is shared


def test_b29_settle_selects_through_the_shared_unreceipted_condition(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    receipt.settle(w.conn, M1, "done", NOW)
    w.conn.set_trace_callback(None)
    selects = [s for s in seen if s.lstrip().startswith("SELECT")]
    assert len(selects) == 1  # F-11: one query finds the target and counts the rest
    assert selects[0].count(scheduler.UNRECEIPTED) == 1


# B37: text from the member never becomes SQL


@pytest.mark.parametrize("text", ["Zahnarzt'; DROP TABLE reminder; --", "100 % „sicher“; x", "a'b\"c%_"])
def test_b37_a_text_with_sql_characters_is_only_bound(w: World, text: str) -> None:
    put_row(w.conn, 1, NOW - 10, text=text)
    assert receipt.settle(w.conn, M1, "later", NOW, until=NOW + 1800) == Settled("later", text, 0, NOW + 1800)
    assert [r[2] for r in reminders(w)] == [text, text]
    w.conn.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE id = 2", (NOW + 1800,))  # the copy went out
    assert receipt.settle(w.conn, M1, "done", NOW + 1801).text == text


def test_settled_is_frozen_and_hashable() -> None:
    settled = Settled("none", None, 0, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        settled.outcome = "done"  # type: ignore[misc]
    assert isinstance(hash(settled), int)
    assert hash(settled) == hash(Settled("none", None, 0, None))
