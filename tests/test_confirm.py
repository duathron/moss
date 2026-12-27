import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from confirm_world import (
    DUE,
    M1,
    M2,
    NO_LITERALS,
    NOW,
    TEXT,
    YES_LITERALS,
    World,
    proposal,
)

import moss.scheduler
from moss import confirm
from moss.confirm import Answer


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def offered(w: World, member: int = M1, due: int = DUE, text: str = TEXT, at: int = NOW) -> None:
    confirm.offer(w.conn, member, proposal(due, text), at)


def test_constants() -> None:
    assert confirm.TTL_SECONDS == 600
    assert confirm.YES == frozenset(YES_LITERALS)
    assert confirm.NO == frozenset(NO_LITERALS)
    assert len(confirm.YES) == 9
    assert len(confirm.NO) == 9


def test_answer_is_frozen_and_typed() -> None:
    assert Answer("none", None) == Answer("none", None)
    with pytest.raises(AttributeError):
        Answer("none", None).outcome = "saved"  # type: ignore[misc]


# C2


def test_c2_ja_saves(w: World) -> None:
    offered(w)
    assert w.pending() == [(M1, TEXT, DUE, NOW)]
    assert w.reminders() == []
    assert confirm.answer(w.conn, M1, "ja", NOW + 60) == Answer("saved", DUE, text=TEXT)
    assert w.reminders() == [(M1, TEXT, DUE)]
    assert w.pending() == []
    assert w.conn.in_transaction is False


def test_offer_replaces_the_pending_row_of_the_member(w: World) -> None:
    offered(w, text="eins", due=DUE, at=NOW)
    offered(w, text="zwei", due=DUE + 60, at=NOW + 5)
    assert w.pending() == [(M1, "zwei", DUE + 60, NOW + 5)]
    assert w.conn.in_transaction is False


# C3


@pytest.mark.parametrize(
    ("literal", "pad"),
    [("Ja.", (" ", "")), ("JA!", ("\t", "\n"))],
)
def test_c3_every_yes_literal_saves(w: World, literal: str, pad: tuple[str, str]) -> None:
    offered(w)
    assert confirm.answer(w.conn, M1, pad[0] + literal + pad[1], NOW + 1) == Answer("saved", DUE, text=TEXT)
    assert len(w.reminders()) == 1


# C3b

LOOKALIKES = [
    "jaa",
    "ja genug",
    "ｊａ",
    "jа",  # Cyrillic a
    "j​a",  # zero-width space inside
    "",
    "ja?",
    "ja\x00",
]


@pytest.mark.parametrize("text", LOOKALIKES)
def test_c3b_everything_else_is_dropped(w: World, text: str) -> None:
    offered(w)
    assert confirm.answer(w.conn, M1, text, NOW + 1) == Answer("dropped", None)
    assert w.reminders() == []
    assert w.pending() == []
    assert w.conn.in_transaction is False


@pytest.mark.parametrize("text", ["neiin"])
def test_c3b_near_misses_of_nein_are_dropped_not_discarded(w: World, text: str) -> None:
    offered(w)
    assert confirm.answer(w.conn, M1, text, NOW + 1).outcome == "dropped"


# C4


@pytest.mark.parametrize("literal", ["Nein.", "NEIN!"])
def test_c4_nein_discards(w: World, literal: str) -> None:
    offered(w)
    assert confirm.answer(w.conn, M1, f" {literal}\n", NOW + 1) == Answer("discarded", None)
    assert w.pending() == []
    assert w.reminders() == []
    assert w.conn.in_transaction is False


def test_c4_nein_after_ttl_is_still_discarded_not_expired(w: World) -> None:
    offered(w)
    assert confirm.answer(w.conn, M1, "nein", NOW + 601).outcome == "discarded"


# C5


@pytest.mark.parametrize(
    ("delay", "outcome"),
    [(600, "saved"), (601, "expired"), (-1, "expired")],
)
def test_c5_ttl_is_two_sided(w: World, delay: int, outcome: str) -> None:
    offered(w, at=NOW)
    # the proposal's due time must stay ahead of the answer time for every delay, so move it far out
    w.conn.execute("UPDATE pending SET due_at = ?", (NOW + 10**8,))
    got = confirm.answer(w.conn, M1, "ja", NOW + delay)
    assert got.outcome == outcome
    assert got.due_at == (NOW + 10**8 if outcome == "saved" else None)
    assert len(w.reminders()) == (1 if outcome == "saved" else 0)
    assert w.pending() == []
    assert w.conn.in_transaction is False


def test_c5_ttl_counts_from_created_at_not_from_due(w: World) -> None:
    offered(w, at=NOW - 590)
    assert confirm.answer(w.conn, M1, "ja", NOW + 5).outcome == "saved"  # 595 s after the offer
    offered(w, at=NOW - 598)
    assert confirm.answer(w.conn, M1, "ja", NOW + 5).outcome == "expired"  # 603 s after the offer


# C6 / C8


@pytest.mark.parametrize("text", ["nein"])
def test_c8_anything_without_pending_is_none(w: World, text: str) -> None:
    assert confirm.answer(w.conn, M1, text, NOW).outcome == "none"


# C10


@pytest.mark.parametrize(("now", "outcome"), [(NOW + 59, "saved"), (NOW + 60, "past")])
def test_c10_due_equal_to_now_is_past(w: World, now: int, outcome: str) -> None:
    offered(w, due=NOW + 60)
    assert confirm.answer(w.conn, M1, "ja", now).outcome == outcome


# C12


def test_c12_other_member_cannot_answer(w: World) -> None:
    offered(w, member=M1)
    before = w.pending()
    assert confirm.answer(w.conn, M2, "ja", NOW + 1) == Answer("none", None)
    assert w.pending() == before
    assert w.reminders() == []
    assert confirm.answer(w.conn, M2, "nein", NOW + 1).outcome == "none"
    assert w.pending() == before
    assert confirm.answer(w.conn, M2, "jo", NOW + 1).outcome == "none"
    assert w.pending() == before


def test_c12_each_member_has_their_own_row(w: World) -> None:
    offered(w, member=M1, text="eins")
    offered(w, member=M2, text="zwei")
    assert confirm.answer(w.conn, M2, "ja", NOW + 1).outcome == "saved"
    assert w.reminders() == [(M2, "zwei", DUE)]
    assert w.pending() == [(M1, "eins", DUE, NOW)]


# C15 family


def test_c15_add_reminder_is_called_once_with_the_stored_values(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    offered(w)
    calls: list[tuple[object, ...]] = []

    def spy(conn: sqlite3.Connection, member_id: int, text: str, at: object, by: int | None, *, private: bool) -> int:
        calls.append((conn is w.conn and by is None, member_id, text, at))
        return 1

    monkeypatch.setattr(moss.scheduler, "add_reminder", spy)
    assert confirm.answer(w.conn, M1, "ja", NOW + 1).outcome == "saved"
    assert len(calls) == 1
    ok, member, text, at = calls[0]
    assert (ok, member, text) == (True, M1, TEXT)
    assert at == proposal().at
    assert str(getattr(at, "tzinfo", None)) == "Europe/Berlin"


def test_c15c_unrepresentable_due_is_failed(w: World) -> None:
    w.conn.execute(
        "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, 253402300799, ?)", (M1, TEXT, NOW)
    )
    assert confirm.answer(w.conn, M1, "ja", NOW + 1) == Answer("failed", None)
    assert w.pending() == []
    assert w.reminders() == []
    assert w.conn.in_transaction is False


def test_c15c_value_error_while_building_the_datetime_is_failed(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    offered(w)

    class Boom:
        @staticmethod
        def fromtimestamp(*a: object, **k: object) -> object:
            raise ValueError("x")

    monkeypatch.setattr(confirm, "datetime", Boom)
    assert confirm.answer(w.conn, M1, "ja", NOW + 1) == Answer("failed", None)
    assert w.pending() == []
    assert w.reminders() == []


def test_c15d_busy_database_error_propagates(w: World) -> None:
    offered(w)
    w.conn.execute("PRAGMA busy_timeout = 0")
    other = sqlite3.connect(w.path, autocommit=True)
    other.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            confirm.answer(w.conn, M1, "ja", NOW + 1)
        assert w.conn.in_transaction is False
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert w.pending() == [(M1, TEXT, DUE, NOW)]
    assert w.reminders() == []


def test_c15d_busy_error_does_not_roll_back_the_other_writer(w: World) -> None:
    offered(w)
    w.conn.execute("PRAGMA busy_timeout = 0")
    other = sqlite3.connect(w.path, autocommit=True)
    other.execute("BEGIN IMMEDIATE")
    other.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (7352, 'kept', 1800000999)")
    try:
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            confirm.answer(w.conn, M1, "ja", NOW + 1)
        assert other.in_transaction is True
    finally:
        other.execute("COMMIT")
        other.close()
    assert w.reminders() == [(M2, "kept", 1800000999)]


def test_c15b_deactivated_member_is_failed(w: World) -> None:
    offered(w)
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    assert confirm.answer(w.conn, M1, "ja", NOW + 1) == Answer("failed", None)
    assert w.pending() == []
    assert w.reminders() == []
    assert w.conn.in_transaction is False


def test_every_exit_leaves_no_open_transaction(w: World) -> None:
    for text, at in [("ja", NOW + 1), ("nein", NOW + 1), ("x", NOW + 1), ("ja", NOW + 9999)]:
        offered(w)
        confirm.answer(w.conn, M1, text, at)
        assert w.conn.in_transaction is False
    confirm.answer(w.conn, M1, "ja", NOW)
    assert w.conn.in_transaction is False


def test_answer_runs_as_one_immediate_transaction(w: World) -> None:
    offered(w)
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    confirm.answer(w.conn, M1, "ja", NOW + 1)
    w.conn.set_trace_callback(None)
    assert seen[0] == "BEGIN IMMEDIATE"
    assert seen[-1] == "COMMIT"
    assert seen.count("BEGIN IMMEDIATE") == 1
    assert seen.count("COMMIT") == 1
    assert "ROLLBACK" not in seen


def test_rollback_is_issued_on_an_unexpected_error(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    offered(w)
    seen: list[str] = []
    w.conn.set_trace_callback(seen.append)
    monkeypatch.setattr(moss.scheduler, "add_reminder", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        confirm.answer(w.conn, M1, "ja", NOW + 1)
    w.conn.set_trace_callback(None)
    assert seen.count("ROLLBACK") == 1
    assert "COMMIT" not in seen
    assert w.pending() == [(M1, TEXT, DUE, NOW)]


def test_the_pending_row_is_deleted_before_add_reminder_runs(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    offered(w)
    seen: list[int] = []

    def spy(conn: sqlite3.Connection, member_id: int, text: str, at: object, by: int | None, *, private: bool) -> int:
        seen.append(conn.execute("SELECT count(*) FROM pending").fetchone()[0])
        return 1

    monkeypatch.setattr(moss.scheduler, "add_reminder", spy)
    confirm.answer(w.conn, M1, "ja", NOW + 1)
    assert seen == [0]
