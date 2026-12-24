"""Part 1c-3: the pause and greeting state of a member (rows P1, P1b, P1c, P4-P6, P9, P14)."""

import ast
import re
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from moss import state
from moss.store import open_store

NOW = 1_800_000_000
M1 = 7351
M2 = 7352


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    c = open_store(d / "m.db")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7352, 'cli', 'other', 'parent')")
    yield c
    c.close()


def paused_at(c: sqlite3.Connection, member: int = M1) -> int | None:
    row = c.execute("SELECT paused_at FROM member_state WHERE member_id = ?", (member,)).fetchone()
    return None if row is None else row[0]


def greeted_at(c: sqlite3.Connection, member: int = M1) -> int | None:
    row = c.execute("SELECT greeted_at FROM member_state WHERE member_id = ?", (member,)).fetchone()
    return None if row is None else row[0]


# --- command (P1, P1b, P1c) ---


@pytest.mark.parametrize(
    "text",
    [
        "Pause",
        "pause",
        "PAUSE",
        "Stopp",
        "stopp",
        "Stop",
        "Pause.",
        "Stopp!",
        "STOPP!!!",
        " Pause ",
        "Stopp bitte",
        "Pause bitte!",
        "Stopp, bitte",
        "Pause. Bitte!",
        "Pause\tbitte",
        "Ｐａｕｓｅ",
        "Pause,bitte",
        "Pause…",  # NFKC makes the ellipsis three dots
        "Pause!bitte",
        "stopp.bitte",
        "pause,",
        "pause!.,  \t",
    ],
)
def test_p1_pause_words(text: str) -> None:
    assert state.command(text) == "pause"


@pytest.mark.parametrize(
    "text", ["Weiter", "weiter", "WEITER", "Weiter.", "Weiter bitte", " weiter! ", "Weiter, bitte"]
)
def test_p1_weiter_words(text: str) -> None:
    assert state.command(text) == "weiter"


@pytest.mark.parametrize(
    "text",
    [
        "Pause machen",
        "Pausen",
        "Pause?",
        "bitte Pause",
        "bitte",
        "pause bitte bitte",
        "pause bitte danke",
        "pausebitte",
        "paus",
        "pаuse",  # Cyrillic a
        "Erinnere mich morgen um 15 Uhr an die Pause",
        "",
        "   ",
        "Halt",
        "Ruhe",
        "pausen bitte",
        "halt bitte",
        "ja",
        "stopp stopp",
        ", bitte",
        "weiter machen",
        "pause​",
        "pause bitte?",
        "stoppp",
        "los",
        "weiterr",
        "pause;",
        "pause:",
        "pause-",
        "pause~",
        "pause; bitte?",
        "pause bitte;",
    ],
)
def test_p1b_not_a_command(text: str) -> None:
    assert state.command(text) is None


@pytest.mark.parametrize(
    "text",
    ["erledigt", "Erledigt", "ERLEDIGT!", " ok ", "OK.", "okay", "gemacht", "Ｏｋ", "Erledigt, bitte", "ok bitte"],
)
def test_b6_done_words(text: str) -> None:
    assert state.command(text) == "done"


@pytest.mark.parametrize(
    "text",
    ["ja", "nein", "okey", "ok ok", "erledigt?", "schon erledigt", "nicht erledigt", "оk", "erledigtbitte", "später"],
)
def test_b6c_not_a_done_word(text: str) -> None:
    assert state.command(text) is None


def test_b6_the_pause_words_are_unchanged() -> None:
    assert [state.command(t) for t in ("Pause", "Stopp", "stop", "Weiter")] == ["pause", "pause", "pause", "weiter"]


def test_p1b_bitte_alone_after_separator_is_not_a_command() -> None:
    assert state.command(".bitte") is None
    assert state.command(" , bitte") is None


def _inputs(n: int) -> list[str]:
    """The three adversarial shapes (a long run of separators with a non-separator behind it), about 2n chars each."""
    return [
        " " * (2 * n),
        "pause" + " ." * n + "x",
        "," * (2 * n) + "bittex",
        "pause" + ", " * n + "bitte",
        "ok" + " ." * n + "x",
        "erledigt" + ", " * n + "bitte",
    ]


def _best(inputs: list[str]) -> float:
    """Smallest of 3 timings of 5 rounds over all inputs: the minimum shrugs off a loaded machine."""
    runs = []
    for _ in range(3):
        start = time.perf_counter()
        for _ in range(5):
            for text in inputs:
                state.command(text)
        runs.append(time.perf_counter() - start)
    return min(runs)


def test_p1c_long_inputs_are_linear() -> None:
    long_inputs, short_inputs = _inputs(2048), _inputs(204)
    assert [state.command(t) for t in long_inputs] == [None, None, None, "pause", None, "done"]
    # 10x the input: linear work costs about 10x, a quadratic scan about 100x; the line is 40x
    assert _best(long_inputs) < 40 * _best(short_inputs)


# --- live ---


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(-7201, False), (-7200, False), (-7199, True), (-1, True), (0, True), (1, False)],
)
def test_live_bounds(offset: int, expected: bool) -> None:
    assert state.live(NOW + offset, NOW) is expected


def test_live_none_is_not_paused() -> None:
    assert state.live(None, NOW) is False


def test_pause_seconds_is_two_hours() -> None:
    assert state.PAUSE_SECONDS == 7200


# --- pause / resume / paused_until (P1, P4, P5, P6) ---


def test_pause_stores_the_start_and_returns_the_end(conn: sqlite3.Connection) -> None:
    assert state.pause(conn, M1, NOW) == NOW + 7200
    assert paused_at(conn) == NOW
    assert paused_at(conn, M2) is None


def test_p5_a_repeated_pause_renews_and_does_not_add(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    assert state.pause(conn, M1, NOW + 3600) == NOW + 3600 + 7200
    assert paused_at(conn) == NOW + 3600


def test_pause_keeps_the_greeting(conn: sqlite3.Connection) -> None:
    assert state.first_contact(conn, M1, NOW - 5) is True
    state.pause(conn, M1, NOW)
    assert greeted_at(conn) == NOW - 5
    assert paused_at(conn) == NOW


def test_p4_resume_while_paused(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    assert state.resume(conn, M1, NOW + 60) is True
    assert paused_at(conn) is None


def test_p4_resume_without_pause(conn: sqlite3.Connection) -> None:
    assert state.resume(conn, M1, NOW) is False
    assert paused_at(conn) is None


def test_p4_resume_after_it_ran_out_clears_the_stale_value(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    assert state.resume(conn, M1, NOW + 7200) is False
    assert paused_at(conn) is None


def test_p4_resume_with_a_stale_value_in_the_future(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW + 100)
    assert state.resume(conn, M1, NOW) is False
    assert paused_at(conn) is None


def test_p4_resume_with_a_start_one_second_ahead(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW + 1)
    assert state.resume(conn, M1, NOW) is False
    assert paused_at(conn) is None


def test_p4_resume_touches_only_its_member_and_keeps_the_greeting(conn: sqlite3.Connection) -> None:
    state.first_contact(conn, M1, NOW - 5)
    state.pause(conn, M1, NOW)
    state.pause(conn, M2, NOW)
    state.resume(conn, M1, NOW + 1)
    assert paused_at(conn, M2) == NOW
    assert greeted_at(conn) == NOW - 5


def test_resume_rolls_back_and_reraises_on_error(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    conn.execute(
        "CREATE TEMP TRIGGER no_clear BEFORE UPDATE OF paused_at ON member_state "
        "WHEN NEW.paused_at IS NULL BEGIN SELECT RAISE(ABORT, 'no'); END"
    )
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    with pytest.raises(sqlite3.IntegrityError):
        state.resume(conn, M1, NOW + 1)
    conn.set_trace_callback(None)
    assert "ROLLBACK" in seen
    assert "COMMIT" not in seen
    assert conn.in_transaction is False
    assert paused_at(conn) == NOW


class Interrupting:
    """A connection whose UPDATE raises a non-Exception (KeyboardInterrupt), like a Ctrl-C in the middle."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self.real = real
        self.seen: list[str] = []

    @property
    def in_transaction(self) -> bool:
        return self.real.in_transaction

    def execute(self, sql: str, *args: object) -> sqlite3.Cursor:
        self.seen.append(sql)
        if sql.startswith("UPDATE member_state"):
            raise KeyboardInterrupt
        return self.real.execute(sql, *args)


def test_resume_rolls_back_on_a_keyboard_interrupt_too(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    wrapped = Interrupting(conn)
    with pytest.raises(KeyboardInterrupt):
        state.resume(wrapped, M1, NOW + 1)  # type: ignore[arg-type]
    assert wrapped.seen[-1] == "ROLLBACK"
    assert "COMMIT" not in wrapped.seen
    assert conn.in_transaction is False
    assert paused_at(conn) == NOW


def test_resume_begins_immediate_outside_the_try(conn: sqlite3.Connection) -> None:
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    state.resume(conn, M1, NOW)
    conn.set_trace_callback(None)
    assert seen[0] == "BEGIN IMMEDIATE"
    assert seen[-1] == "COMMIT"


def test_resume_on_a_busy_database_raises_before_any_transaction(tmp_path: Path) -> None:
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    c = open_store(d / "m.db")
    c.execute("INSERT INTO member (id, channel, address, role) VALUES (7351, 'cli', 'local', 'parent')")
    assert c.execute("PRAGMA busy_timeout").fetchone() == (5000,)
    c.execute("PRAGMA busy_timeout = 50")  # nobody has to wait five seconds for the refusal here
    other = sqlite3.connect(d / "m.db", autocommit=True, timeout=0.05)
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError):
        state.resume(c, M1, NOW)
    other.execute("ROLLBACK")
    other.close()
    c.close()


def test_paused_until(conn: sqlite3.Connection) -> None:
    assert state.paused_until(conn, M1, NOW) is None
    state.pause(conn, M1, NOW)
    assert state.paused_until(conn, M1, NOW + 7199) == NOW + 7200
    assert state.paused_until(conn, M1, NOW + 7200) is None
    assert state.paused_until(conn, M1, NOW - 1) is None
    assert state.paused_until(conn, M2, NOW) is None


def test_p6_clock_step_back_ends_the_pause(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW + 1)
    assert state.paused_until(conn, M1, NOW) is None
    assert state.resume(conn, M1, NOW) is False


# --- first_contact (P9) ---


def test_p9_first_contact_once(conn: sqlite3.Connection) -> None:
    assert state.first_contact(conn, M1, NOW) is True
    assert greeted_at(conn) == NOW
    assert state.first_contact(conn, M1, NOW + 50) is False
    assert greeted_at(conn) == NOW


def test_p9c_first_contact_is_per_member(conn: sqlite3.Connection) -> None:
    assert state.first_contact(conn, M1, NOW) is True
    assert state.first_contact(conn, M2, NOW + 9) is True
    assert greeted_at(conn) == NOW
    assert greeted_at(conn, M2) == NOW + 9


def test_first_contact_after_a_pause_row_exists(conn: sqlite3.Connection) -> None:
    state.pause(conn, M1, NOW)
    assert state.first_contact(conn, M1, NOW + 1) is True
    assert paused_at(conn) == NOW
    assert greeted_at(conn) == NOW + 1


def test_first_contact_at_time_zero_counts_as_greeted(conn: sqlite3.Connection) -> None:
    assert state.first_contact(conn, M1, 0) is True
    assert state.first_contact(conn, M1, 5) is False
    assert greeted_at(conn) == 0


def test_r10_a_clock_before_1970_raises(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        state.first_contact(conn, M1, -1)
    with pytest.raises(sqlite3.IntegrityError):
        state.pause(conn, M1, -1)
    assert paused_at(conn) is None
    assert greeted_at(conn) is None


# --- P14: state.py writes only member_state ---

_WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER)\b")


def write_targets(source: str) -> list[str]:
    """Every string constant that holds a write statement."""
    consts = [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return [c for c in consts if _WRITE.search(c)]


def bad_writes(source: str) -> list[str]:
    ok = re.compile(r"^(INSERT INTO member_state\b|UPDATE member_state SET\b)")
    return [s for s in write_targets(source) if not ok.match(s)]


def test_p14_state_writes_only_member_state() -> None:
    source = Path(state.__file__).read_text(encoding="utf-8")
    assert len(write_targets(source)) >= 2  # positive control: the scan sees the real writes
    assert bad_writes(source) == []
    assert not re.search(r"\b(reminder|pending|member|audit)\b\s+(SET|VALUES|WHERE)", source)


def test_p14_null_control_the_scan_sees_a_planted_write() -> None:
    planted = 'x = "UPDATE reminder SET done_at = 1"\ny = "DELETE FROM pending"\n'
    assert bad_writes(planted) == ["UPDATE reminder SET done_at = 1", "DELETE FROM pending"]


def test_p14_state_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(state.__file__).read_text(encoding="utf-8"))
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= {"sqlite3", "unicodedata", "typing"}
