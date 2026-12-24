"""Part V4b, task B2: the pause after lost answers and the numbers (rows F18, B1 to B10 of part 1d-2)."""

import contextlib
import io
import re
import sqlite3
import sys
import time

import pytest
from llm_world import FakeClock

from moss import __main__ as entry
from moss import brain, channel, claude, privacy
from moss.brain import BREAKER_FAILS, BREAKER_OPEN_SECONDS, REASONS, Health

LOST = ("net", "timeout", "http", "size", "internal")
ANSWERED = ("asked", "refusal", "answer", "schema", "length")
SILENT = tuple(r for r in REASONS if r not in (*LOST, *ANSWERED))  # they say nothing about the line


def health() -> tuple[Health, FakeClock, list[str]]:
    clock, said = FakeClock(100.0), []
    return Health(clock, said.append), clock, said


def heard(h: Health, *reasons: str) -> Health:
    for reason in reasons:
        h.heard(reason)
    return h


# ---- B1 --------------------------------------------------------------------------------------------------------------


def test_b1_constants_are_pinned() -> None:
    assert (BREAKER_FAILS, BREAKER_OPEN_SECONDS, brain.TIME_NEAR) == (2, 60, 4)
    assert (brain.MAX_INPUT_CHARS, brain.MAX_PIECE) == (4096, 275)


# ---- F18, B2, B3: what counts ----------------------------------------------------------------------------------------


def test_f18_only_five_reasons_of_the_door_count_as_lost() -> None:
    assert brain.LOST == LOST and set(LOST) < set(claude.REASONS)
    assert set(SILENT) >= {"limit", "budget", "blocked", "date", *claude.OFF, *privacy.REASONS, "family", "own"}


@pytest.mark.parametrize("reason", LOST[:2])
def test_f18_two_lost_answers_pause_until_a_minute_after_the_last_one(reason: str) -> None:
    h, clock, _ = health()
    assert not heard(h, reason).paused()  # one is not enough
    assert heard(h, reason).paused()
    clock.now = 159.999
    assert h.paused()
    clock.now = 160.0  # exactly a minute: one more try
    assert not h.paused()
    assert heard(h, reason).paused()  # it fails: closed again at once
    clock.now = 219.999
    assert h.paused()
    clock.now = 220.0
    assert not heard(h, "asked").paused() and h.fails == 0
    assert not heard(h, reason).paused()  # the row starts at 0 again


@pytest.mark.parametrize("reason", ANSWERED[:2])
def test_f18_an_answer_ends_the_row_even_if_it_is_of_no_use(reason: str) -> None:
    h, _, _ = health()
    assert not heard(h, "net", reason, "net").paused()
    assert heard(h, "net").paused()


@pytest.mark.parametrize("reason", SILENT[::6])
def test_f18_every_other_reason_neither_adds_to_the_row_nor_ends_it(reason: str) -> None:
    h, _, said = health()
    assert not heard(h, reason, reason, reason).paused() and h.fails == 0
    assert heard(h, "net", reason, "net").paused()
    assert heard(h, reason).paused() and said == ["moss: claude breaker open fails=2"]


def test_a_new_one_has_no_failure_yet() -> None:
    h, _, said = health()
    assert (h.fails, h.last_fail, h.paused(), said) == (0, 0.0, False, [])


def test_b7_a_jump_of_the_wall_clock_does_not_move_the_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    h, clock, _ = health()
    heard(h, "net", "net")
    real = time.time
    for jump in (3600, -3600):
        monkeypatch.setattr(time, "time", lambda jump=jump: real() + jump)
        assert h.paused()
    clock.advance(60)
    assert not h.paused()


# ---- B4: the numbers -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("reason", REASONS[::9])
def test_b4_every_reason_has_its_own_number(reason: str) -> None:
    h, _, _ = health()
    h.count(reason)
    assert {key: n for key, n in h.counts.items() if n} == {reason: 1}
    assert h.fails == 0


def test_b4_an_unknown_reason_is_an_error() -> None:
    with pytest.raises(KeyError):
        health()[0].count("Mia")


def test_b4_the_summary_is_one_line_of_fixed_words_and_numbers() -> None:
    h, _, _ = health()
    for reason in ("size", "family", "family"):
        h.count(reason)
    line = h.summary()
    assert re.fullmatch(r"moss: claude [a-z]+=[0-9]+(?: [a-z]+=[0-9]+)*", line)
    assert [pair.split("=")[0] for pair in line.removeprefix("moss: claude ").split(" ")] == list(REASONS)
    assert " size=1 " in line and " family=2 " in line and " net=0 " in line


# ---- B10: the lines --------------------------------------------------------------------------------------------------


def test_b10_a_line_when_the_pause_begins_and_when_it_ends() -> None:
    h, _, said = health()
    heard(h, "net")
    assert said == []
    heard(h, "timeout", "http")  # the probe after a minute fails too: said again
    assert said == ["moss: claude breaker open fails=2", "moss: claude breaker open fails=3"]
    heard(h, "schema", "asked")
    assert said[2:] == ["moss: claude breaker closed"]
    heard(h, "net", "asked", "net")
    assert len(said) == 3


def test_b10_a_fault_of_our_own_is_said_once_and_nothing_else_is() -> None:
    h, _, said = health()
    for reason in (*REASONS, *REASONS):
        h.count(reason)
    assert said == ["moss: claude family first", "moss: claude own first", "moss: claude error first"]


def test_b10_a_line_that_cannot_be_written_is_dropped() -> None:
    def gone(line: str) -> None:
        raise OSError("Mia 7351")

    h = Health(FakeClock(), gone)
    heard(h, "net", "net", "asked")
    h.count("family")
    assert h.fails == 0 and h.counts["family"] == 1


# ---- B8 --------------------------------------------------------------------------------------------------------------


def test_b8_the_channel_limit_is_not_above_the_limit_of_the_path() -> None:
    assert channel.MAX_TEXT <= brain.MAX_INPUT_CHARS


def test_b8_a_bad_byte_on_stdin_arrives_as_text_not_as_a_surrogate(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_run(cli: object, **_: object) -> int:
        seen.extend(m.text for m in cli.receive())  # type: ignore[attr-defined]
        return 0

    class Conn:
        def execute(self, *_: object) -> sqlite3.Cursor:
            return sqlite3.connect(":memory:").execute("SELECT 1 WHERE 0")  # nobody is at Signal

        def close(self) -> None:
            return None

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "only_moss", contextlib.nullcontext)
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: Conn())
    monkeypatch.setattr(entry, "run", fake_run)
    strict = io.TextIOWrapper(io.BytesIO(b"Erinnere \xff\xfe mich\n"), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", strict)
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
    assert entry.main() == 0
    assert seen == ["Erinnere �� mich"]
    assert not any(0xD800 <= ord(c) <= 0xDFFF for text in seen for c in text)
