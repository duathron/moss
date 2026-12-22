"""Part 1d-2, task 2: constants, circuit breaker and counters of the model path (rows B1-B4, B7, B8, B10)."""

import io
import re
import sys
import time
from typing import get_args

import pytest
from llm_world import FakeClock, FakeTransport

from moss import __main__ as entry
from moss import brain, channel, llm
from moss.brain import BREAKER_FAILS, BREAKER_OPEN_SECONDS, Failure, Health, Reading, Reason, route
from moss.llm import OllamaLlm

REASONS = get_args(Reason)
FAILS = [r for r in REASONS if r not in ("json", "schema")]  # the reasons that count as "no answer from the model"
ANSWERS = [Failure("json"), Failure("schema"), Reading("erinnerung", "", "")]
FIXED = ("ok", "skipped", "special", "fallback")


def health() -> tuple[Health, FakeClock]:
    clock = FakeClock(100.0)
    return Health(clock), clock


# ---- B1 ----------------------------------------------------------------------------------------------------------


def test_b1_constants_are_pinned() -> None:
    assert brain.MODEL == "qwen3.8:27b"
    assert brain.BREAKER_FAILS == 2
    assert brain.BREAKER_OPEN_SECONDS == 60
    assert brain.TIME_NEAR == 4
    assert brain.MAX_INPUT_CHARS == 4096
    assert brain.TOTAL_BUDGET == 30.0 == llm.CALL_TIMEOUT
    assert tuple(brain.SPECIAL_MARKERS) == (
        "<|",
        "<think>",
        "</think>",
        "<tool_call>",
        "</tool_call>",
        "<tool_response>",
        "</tool_response>",
    )


def test_b1_the_labels_are_pinned_in_order_and_text() -> None:
    assert list(brain.LABELS.items()) == [
        ("erinnerung", "The sender wants to be reminded of something, usually at a time."),
        ("hilfe", "The sender asks how this assistant works or what it can do."),
        ("pause", "The sender wants to receive no reminders for a while."),
        ("frage", "The sender asks a question that does not create a reminder."),
        ("unklar", "Anything else: small talk, or the message cannot be read."),
    ]
    assert all(len(d) <= llm.MAX_OPTION_DESC for d in brain.LABELS.values())


def test_b1_the_adapter_accepts_the_model_and_the_labels() -> None:
    adapter = OllamaLlm(FakeTransport(), FakeClock(), model=brain.MODEL, options=brain.LABELS)
    assert adapter is not None


def test_b1_a_failure_has_one_of_the_fixed_reasons_and_no_text() -> None:
    assert brain.REASONS == ("net", "timeout", "http", "chunked", "size", "json", "schema", "internal")
    with pytest.raises(ValueError, match="^unknown failure reason$"):
        Failure("Zahnarzt 7351")  # type: ignore[arg-type]


# ---- B2 ----------------------------------------------------------------------------------------------------------


def test_b2_route_follows_the_breaker() -> None:
    h, clock = health()
    assert route(h, clock()) == "llm"
    h.record(Failure("net"))
    assert route(h, clock()) == "llm"  # one lost answer does not open it
    h.record(Failure("timeout"))  # last failure at 100.0
    assert BREAKER_FAILS == 2
    assert route(h, 100.0) == "code"
    assert route(h, 159.999) == "code"  # until `last_fail + 60`, the end excluded
    assert BREAKER_OPEN_SECONDS == 60
    assert route(h, 160.0) == "llm"  # exactly 60.0 s: one probe goes through
    clock.now = 160.0
    h.record(Failure("net"))  # the probe fails: the row is 3, closed again at once
    assert route(h, 160.0) == "code"
    assert route(h, 219.999) == "code"
    assert route(h, 220.0) == "llm"
    h.record(Reading("erinnerung", "", ""))  # the probe answers
    assert h.fails == 0
    assert route(h, 220.0) == "llm"
    h.record(Failure("net"))
    assert route(h, 220.0) == "llm"  # the row starts at 0 again


# ---- B3 ----------------------------------------------------------------------------------------------------------


def test_b3_the_two_sets_come_from_the_reason_type() -> None:
    assert set(FAILS) | {"json", "schema"} == set(REASONS)
    assert len(REASONS) == 8
    print(f"B3: {len(REASONS)} reasons, {len(FAILS)} count as lost answers")


@pytest.mark.parametrize("reason", FAILS)
def test_b3_every_reason_but_json_and_schema_counts(reason: Reason) -> None:
    h, clock = health()
    assert h.record(Failure(reason)) is None
    assert h.fails == 1
    assert h.record(Failure(reason)) == "open"
    assert h.fails == 2
    assert route(h, clock()) == "code"


@pytest.mark.parametrize("answer", ANSWERS, ids=["json", "schema", "reading"])
def test_b3_an_answer_resets_the_row(answer: Failure | Reading) -> None:
    h, clock = health()
    h.record(Failure("net"))
    h.record(answer)
    assert h.fails == 0
    h.record(Failure("net"))
    assert route(h, clock()) == "llm"  # fail, answer, fail: not open


def test_b3_internal_of_the_adapter_counts_as_a_lost_answer() -> None:
    h, clock = health()
    h.record(Failure("internal"))
    h.record(Failure("internal"))
    assert route(h, clock()) == "code"
    assert h.counts["internal"] == 2 and h.counts["fallback"] == 0


def test_b3_the_cases_that_never_reached_the_model_do_not_touch_the_breaker() -> None:
    h, clock = health()
    for key in ("special", "skipped", "fallback", "special"):
        h.note(key)
    assert h.fails == 0 and route(h, clock()) == "llm"
    h.record(Failure("net"))
    h.note("fallback")
    assert h.fails == 1


# ---- B4 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("reason", REASONS)
def test_b4_every_reason_has_its_own_counter(reason: Reason) -> None:
    h, _ = health()
    h.record(Failure(reason))
    assert h.counts[reason] == 1
    assert sum(v for k, v in h.counts.items() if k != reason) == 0


def test_b4_chunked_and_http_stay_apart() -> None:
    h, _ = health()
    h.record(Failure("chunked"))
    assert (h.counts["chunked"], h.counts["http"]) == (1, 0)


def test_b4_the_key_set_is_the_reasons_plus_the_four_fixed_ones() -> None:
    h, _ = health()
    assert set(REASONS).isdisjoint(FIXED)
    assert set(h.counts) == set(REASONS) | set(FIXED)
    assert len(h.counts) == len(REASONS) + 4
    assert list(h.counts) == ["ok", *REASONS, "skipped", "special", "fallback"]


def test_b4_the_sum_without_the_noted_keys_is_the_number_of_records() -> None:
    h, _ = health()
    h.record(Reading("erinnerung", "", ""))
    h.record(Failure("net"))
    h.record(Failure("internal"))
    h.record(Failure("json"))
    h.note("special")
    h.note("skipped")
    h.note("fallback")
    assert sum(v for k, v in h.counts.items() if k not in ("skipped", "special", "fallback")) == 4


def test_b4_note_takes_three_keys_and_says_when_it_is_the_first() -> None:
    h, _ = health()
    for key in ("skipped", "special", "fallback"):
        assert h.note(key) is True
        assert h.note(key) is False
    for bad in ("ok", "net", "internal", "unknown", ""):
        with pytest.raises(ValueError, match="unknown counter"):
            h.note(bad)


def test_b4_summary_is_one_fixed_line_with_counters_only() -> None:
    h, _ = health()
    h.record(Failure("chunked"))
    line = h.summary()
    names = "|".join(["ok", *REASONS, "skipped", "special", "fallback"])
    assert re.fullmatch(rf"moss: llm ((?:{names})=[0-9]+)(?: (?:{names})=[0-9]+)*", line)
    assert [kv.split("=")[0] for kv in line.removeprefix("moss: llm ").split(" ")] == [
        "ok",
        *REASONS,
        "skipped",
        "special",
        "fallback",
    ]
    assert "http=0 chunked=1" in line


# ---- B7 ----------------------------------------------------------------------------------------------------------


def test_b7_a_jump_of_the_wall_clock_does_not_move_the_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    h, clock = health()
    h.record(Failure("net"))
    h.record(Failure("net"))
    real = time.time
    for jump in (3600, -3600):
        monkeypatch.setattr(time, "time", lambda jump=jump: real() + jump)
        assert route(h, clock()) == "code"
        assert route(h, clock() + 60.0) == "llm"


# ---- B8 ----------------------------------------------------------------------------------------------------------


def test_b8_the_channel_limit_is_not_above_the_adapter_limit() -> None:
    assert channel.MAX_TEXT <= brain.MAX_INPUT_CHARS


def test_b8_a_bad_byte_on_stdin_arrives_as_text_not_as_a_surrogate(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_run(cli: object, **_: object) -> int:
        seen.extend(m.text for m in cli.receive())  # type: ignore[attr-defined]
        return 0

    class Conn:
        def close(self) -> None:
            return None

    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", "x.db"])
    monkeypatch.setattr(entry, "open_store", lambda path, **kw: Conn())
    monkeypatch.setattr(entry, "run", fake_run)
    strict = io.TextIOWrapper(io.BytesIO(b"Erinnere \xff\xfe mich\n"), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", strict)
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO()))
    assert entry.main() == 0
    assert seen == ["Erinnere �� mich"]
    assert not any(0xD800 <= ord(c) <= 0xDFFF for text in seen for c in text)


# ---- B10 ---------------------------------------------------------------------------------------------------------


def test_b10_record_reports_the_change_of_state() -> None:
    h, clock = health()
    assert h.record(Failure("net")) is None  # one failure
    assert h.record(Failure("timeout")) == "open"  # the second: open
    assert h.record(Failure("net")) == "open"  # every failure after that reports it again
    clock.now = 200.0
    assert h.record(Failure("http")) == "open"  # the probe fails
    assert h.record(Reading("erinnerung", "", "")) == "closed"  # the first answer after a row of >= 2
    assert h.record(Reading("erinnerung", "", "")) is None
    assert h.record(Failure("net")) is None
    assert h.record(Failure("schema")) is None
    assert h.record(Failure("net")) is None  # fail, schema, fail: not open


@pytest.mark.parametrize("answer", ANSWERS, ids=["json", "schema", "reading"])
def test_b10_every_kind_of_answer_closes_an_open_breaker(answer: Failure | Reading) -> None:
    h, _ = health()
    h.record(Failure("net"))
    h.record(Failure("net"))
    assert h.record(answer) == "closed"
    assert h.record(answer) is None


@pytest.mark.parametrize("reason", FAILS)
def test_b10_open_for_every_reason(reason: Reason) -> None:
    h, _ = health()
    assert h.record(Failure(reason)) is None
    assert h.record(Failure(reason)) == "open"


# ---- fix round r4 ------------------------------------------------------------------------------------------------


def test_fixr4_a_new_counter_has_no_failure_yet() -> None:
    h, _ = health()
    assert h.last_fail == 0.0


def test_fixr4_the_routes_are_llm_and_code() -> None:
    assert get_args(brain.Route) == ("llm", "code")
