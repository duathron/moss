import logging
import queue
import sqlite3
import threading
import time
import types
from collections.abc import Callable, Iterator

import pytest

import moss.app
from moss.app import MAX_AUDIT_FAILURES, MAX_TICK_FAILURES
from moss.app import run as app_run
from moss.auth import Member
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT


def real_run(channel: object, *args: object, **kw: object) -> int:
    """`app.run` with the 1c-2 `respond` defaulted to the 0f reply path; `handle` is looked up at call time."""
    kw.setdefault("respond", lambda m, msg: moss.app.handle(msg))
    return app_run(channel, *args, **kw)  # type: ignore[arg-type]


def run(channel: object, *args: object, **kw: object) -> int:
    """The 0f tests do not care about the scheduler: a no-op tick and a long interval."""
    kw.setdefault("tick", lambda: None)
    kw.setdefault("interval", 60)
    return real_run(channel, *args, **kw)


STRANGER = Sender("signal", "+490000000000")
MEMBER = Member(7351, "parent")


def member_only(sender: Sender) -> Member | None:
    return MEMBER if sender == CLI_LOCAL else None


class FakeChannel:
    def __init__(self, inbound: list[Inbound], send_hook: Callable[[Outbound], None] | None = None) -> None:
        self.inbound = inbound
        self.sent: list[Outbound] = []
        self.consumed = 0
        self.send_hook = send_hook

    def receive(self) -> Iterator[Inbound]:
        for msg in self.inbound:
            self.consumed += 1
            yield msg

    def send(self, msg: Outbound) -> None:
        if self.send_hook is not None:
            self.send_hook(msg)
        self.sent.append(msg)


class Audit:
    """Fake audit sink. `fail(event, n)` is the n-th call overall (1-based) and decides if it raises."""

    def __init__(self, fails: Callable[[str, int], bool] | None = None) -> None:
        self.calls: list[tuple[str, int | None]] = []
        self.fails = fails

    def __call__(self, event: str, member_id: int | None) -> None:
        self.calls.append((event, member_id))
        if self.fails is not None and self.fails(event, len(self.calls)):
            raise sqlite3.OperationalError("SECRET disk I/O error")


def records(caplog: pytest.LogCaptureFixture) -> list[tuple[str, int, str]]:
    return [(r.name, r.levelno, r.getMessage()) for r in caplog.records]


def hilfe(n: int = 1, sender: Sender = CLI_LOCAL) -> list[Inbound]:
    return [Inbound(sender, "Hilfe") for _ in range(n)]


def test_a8_member_gets_answers_in_order_and_one_audit_call() -> None:
    audit = Audit()
    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "x")])
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT), Outbound(CLI_LOCAL, UNKNOWN_TEXT)]
    assert audit.calls == [("accepted", 7351), ("accepted", 7351)]


def test_empty_input_returns_0() -> None:
    audit = Audit()
    ch = FakeChannel([])
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == []
    assert audit.calls == []


def test_member_for_and_audit_are_keyword_only_and_required() -> None:
    with pytest.raises(TypeError):
        run(FakeChannel([]), member_only, Audit())  # type: ignore[misc]
    with pytest.raises(TypeError):
        run(FakeChannel([]))  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        run(FakeChannel([]), member_for=member_only)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        run(FakeChannel([]), audit=Audit())  # type: ignore[call-arg]


def test_respond_is_keyword_only_and_required() -> None:
    with pytest.raises(TypeError):
        app_run(FakeChannel([]), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        app_run(FakeChannel([]), member_only, Audit(), lambda: None, 60, lambda m, msg: [])  # type: ignore[misc]


def test_tick_and_interval_are_keyword_only_and_required() -> None:
    with pytest.raises(TypeError):
        real_run(FakeChannel([]), member_for=member_only, audit=Audit(), interval=60)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        real_run(FakeChannel([]), member_for=member_only, audit=Audit(), tick=lambda: None)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        real_run(FakeChannel([]), member_only, Audit(), lambda: None, 60)  # type: ignore[misc]


def test_a9_stranger_dropped(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    calls: list[Inbound] = []
    monkeypatch.setattr(moss.app, "handle", lambda m: calls.append(m) or [])
    audit = Audit()
    ch = FakeChannel([Inbound(STRANGER, "Hilfe")])
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert calls == []
    assert ch.sent == []
    assert audit.calls == [("dropped_unlisted", None)]
    assert records(caplog) == [("moss.app", logging.INFO, "dropped message from unlisted sender")]
    assert "490000000000" not in caplog.text
    assert "Hilfe" not in caplog.text


def test_a10_gate_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    calls: list[Inbound] = []
    real = moss.app.handle

    def spy(m: Inbound) -> list[Outbound]:
        calls.append(m)
        return real(m)

    monkeypatch.setattr(moss.app, "handle", spy)
    state = {"n": 0}

    def gate(sender: Sender) -> Member | None:
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("SECRET")
        return MEMBER

    audit = Audit()
    first, second = Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "Hilfe")
    ch = FakeChannel([first, second])
    assert run(ch, member_for=gate, audit=audit) == 0
    assert calls == [second]
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert audit.calls == [("gate_failed", None), ("accepted", 7351)]
    assert records(caplog) == [("moss.app", logging.WARNING, "gate failed: RuntimeError")]
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)
    assert "SECRET" not in caplog.text


def test_a10_gate_failure_audit_comes_after_the_log() -> None:
    order: list[str] = []

    def gate(sender: Sender) -> Member | None:
        raise KeyError("x")

    def audit(event: str, member_id: int | None) -> None:
        order.append(f"audit {event}")

    handler = logging.Handler()
    handler.emit = lambda record: order.append(f"log {record.getMessage()}")  # type: ignore[method-assign]
    logging.getLogger("moss.app").addHandler(handler)
    try:
        run(FakeChannel(hilfe()), member_for=gate, audit=audit)
    finally:
        logging.getLogger("moss.app").removeHandler(handler)
    assert order == ["log gate failed: KeyError", "audit gate_failed"]


def test_a11_audit_failure_on_accepted_is_fail_closed(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    audit = Audit(lambda event, n: n == 1)
    ch = FakeChannel(hilfe(2))
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert audit.calls == [("accepted", 7351), ("accepted", 7351)]
    assert records(caplog) == [("moss.app", logging.WARNING, "audit failed: OperationalError")]
    assert "SECRET" not in caplog.text
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)


def test_a11b_three_member_audit_failures_in_a_row_stop_moss(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    audit = Audit(lambda event, n: True)
    ch = FakeChannel(hilfe(4))
    assert run(ch, member_for=member_only, audit=audit) == 5
    assert len(audit.calls) == 3
    assert ch.sent == []
    assert ch.consumed == 3
    msgs = [m for _, _, m in records(caplog)]
    assert msgs == ["audit failed: OperationalError"] * 3 + ["audit unavailable, stopping"]
    assert records(caplog)[-1][1] == logging.ERROR


def test_max_audit_failures_is_three() -> None:
    assert MAX_AUDIT_FAILURES == 3


def test_a11c_success_resets_the_counter() -> None:
    audit = Audit(lambda event, n: n in (1, 2, 4, 5))
    ch = FakeChannel(hilfe(5))
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert len(audit.calls) == 5
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]


def test_a11d_strangers_do_not_reset_the_counter() -> None:
    audit = Audit(lambda event, n: event in ("accepted", "handler_failed"))
    msgs = [*hilfe(2), *hilfe(5, STRANGER), *hilfe(3)]
    ch = FakeChannel(msgs)
    assert run(ch, member_for=member_only, audit=audit) == 5
    assert ch.consumed == 8
    assert [e for e, _ in audit.calls].count("dropped_unlisted") == 5


def test_a11e_drop_failures_do_not_count() -> None:
    audit = Audit(lambda event, n: event == "dropped_unlisted")
    ch = FakeChannel([*hilfe(2, STRANGER), *hilfe(2), *hilfe(2, STRANGER)])
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert len(ch.sent) == 2


def test_a11f_failing_stranger_writes_do_not_inflate_the_member_count() -> None:
    audit = Audit(lambda event, n: event == "dropped_unlisted" or n == 4)
    ch = FakeChannel([*hilfe(3, STRANGER), *hilfe(2)])  # call 4 is the first member write and fails once
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]


def gate_raises_on(*numbers: int) -> Callable[[Sender], Member | None]:
    state = {"n": 0}

    def gate(sender: Sender) -> Member | None:
        state["n"] += 1
        if state["n"] in numbers:
            raise KeyError("x")
        return MEMBER

    return gate


def test_a11g_failing_gate_writes_do_not_inflate_the_member_count() -> None:
    audit = Audit(lambda event, n: event == "gate_failed" or n == 3)  # call 3 is the first member write
    ch = FakeChannel(hilfe(4))
    assert run(ch, member_for=gate_raises_on(1, 2), audit=audit) == 0
    assert [e for e, _ in audit.calls][:3] == ["gate_failed", "gate_failed", "accepted"]


def test_a11h_gate_writes_do_not_reset_the_member_count() -> None:
    audit = Audit(lambda event, n: event == "accepted")
    ch = FakeChannel(hilfe(8))
    assert run(ch, member_for=gate_raises_on(3, 4, 5, 6, 7), audit=audit) == 5
    assert ch.consumed == 8
    assert [e for e, _ in audit.calls].count("gate_failed") == 5


def log_and_audit_order(inbound: list[Inbound], gate: Callable[[Sender], Member | None]) -> list[str]:
    order: list[str] = []

    def audit(event: str, member_id: int | None) -> None:
        order.append(f"audit {event}")

    handler = logging.Handler()
    handler.emit = lambda record: order.append(f"log {record.getMessage()}")  # type: ignore[method-assign]
    logger = logging.getLogger("moss.app")
    old = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        run(FakeChannel(inbound), member_for=gate, audit=audit)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)
    return order


def test_a9_drop_log_comes_before_the_audit_write() -> None:
    order = log_and_audit_order(hilfe(1, STRANGER), member_only)
    assert order == ["log dropped message from unlisted sender", "audit dropped_unlisted"]


def test_a13_handler_log_comes_before_the_audit_write(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(m: Inbound) -> list[Outbound]:
        raise ValueError("x")

    monkeypatch.setattr(moss.app, "handle", boom)
    order = log_and_audit_order(hilfe(1), member_only)
    assert order == ["audit accepted", "log handler failed: ValueError", "audit handler_failed"]


def test_a12_drop_and_gate_audit_failures_never_stop_moss(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    audit = Audit(lambda event, n: True)
    ch = FakeChannel(hilfe(100, STRANGER))
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert len(audit.calls) == 100
    assert [m for _, _, m in records(caplog)].count("audit failed: OperationalError") == 100
    assert ch.consumed == 100

    def gate(sender: Sender) -> Member | None:
        raise KeyError("x")

    audit2 = Audit(lambda event, n: True)
    ch2 = FakeChannel(hilfe(100))
    assert run(ch2, member_for=gate, audit=audit2) == 0
    assert len(audit2.calls) == 100


def test_a13_handler_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    real = moss.app.handle
    state = {"n": 0}

    def flaky(m: Inbound) -> list[Outbound]:
        state["n"] += 1
        if state["n"] == 1:
            raise ValueError("geheim")
        return real(m)

    monkeypatch.setattr(moss.app, "handle", flaky)
    audit = Audit()
    ch = FakeChannel(hilfe(2))
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert audit.calls == [("accepted", 7351), ("handler_failed", 7351), ("accepted", 7351)]
    assert records(caplog) == [("moss.app", logging.WARNING, "handler failed: ValueError")]
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)
    assert "geheim" not in caplog.text


def test_a13b_handler_failed_audit_failure_counts_toward_the_limit() -> None:
    state = {"n": 0}

    def hook(msg: Outbound) -> None:
        state["n"] += 1
        if state["n"] == 1:
            raise OSError("geheim")

    # call 1 accepted ok, call 2 handler_failed fails (count 1), calls 3 and 4 accepted fail (count 3)
    audit = Audit(lambda event, n: n >= 2)
    ch = FakeChannel(hilfe(5), send_hook=hook)
    assert run(ch, member_for=member_only, audit=audit) == 5
    assert [e for e, _ in audit.calls] == ["accepted", "handler_failed", "accepted", "accepted"]
    assert ch.consumed == 3


def test_a13c_handler_failed_audit_failure_alone_never_stops() -> None:
    def hook(msg: Outbound) -> None:
        raise OSError("geheim")

    audit = Audit(lambda event, n: event == "handler_failed")  # every accepted write works and resets the count
    ch = FakeChannel(hilfe(6), send_hook=hook)
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert len(audit.calls) == 12


def test_send_raises_other_error_continues(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    state = {"n": 0}

    def hook(msg: Outbound) -> None:
        state["n"] += 1
        if state["n"] == 1:
            raise OSError("geheim")

    audit = Audit()
    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "x")], send_hook=hook)
    assert run(ch, member_for=member_only, audit=audit) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, UNKNOWN_TEXT)]
    assert records(caplog) == [("moss.app", logging.WARNING, "handler failed: OSError")]
    assert audit.calls == [("accepted", 7351), ("handler_failed", 7351), ("accepted", 7351)]


def test_h8_broken_pipe_on_send() -> None:
    def hook(msg: Outbound) -> None:
        raise BrokenPipeError

    audit = Audit()
    ch = FakeChannel(hilfe(3), send_hook=hook)
    assert run(ch, member_for=member_only, audit=audit) == 1
    assert ch.consumed == 1
    assert ch.sent == []
    assert audit.calls == [("accepted", 7351)]


def test_broken_pipe_in_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(m: Inbound) -> list[Outbound]:
        raise BrokenPipeError

    monkeypatch.setattr(moss.app, "handle", boom)
    ch = FakeChannel(hilfe(3))
    assert run(ch, member_for=member_only, audit=Audit()) == 1
    assert ch.consumed == 1


def test_reply_goes_only_to_msg_sender() -> None:
    other = Sender("cli", "other")
    ch = FakeChannel([Inbound(other, "Hilfe")])
    assert run(ch, member_for=lambda s: Member(2, "parent"), audit=Audit()) == 0
    assert ch.sent == [Outbound(other, HELP_TEXT)]


def test_audit_gets_the_members_id_not_the_senders() -> None:
    audit = Audit()
    ch = FakeChannel(hilfe(1))
    run(ch, member_for=lambda s: Member(42, "parent"), audit=audit)
    assert audit.calls == [("accepted", 42)]


SECRETS = ("Zahnarzt", "+49000000001", "7351")


def leaks(caplog: pytest.LogCaptureFixture) -> bool:
    return any(w in r.getMessage() or w in str(r.args) for r in caplog.records for w in SECRETS)


def scenario(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sender = Sender("signal", "+49000000001")
    text = "Zahnarzt Muster 0151"
    msgs = [Inbound(sender, text)]
    member = Member(7351, "parent")
    audit: Callable[[str, int | None], None] = Audit()
    gate: Callable[[Sender], Member | None] = lambda s: member  # noqa: E731
    if kind == "unlisted":
        gate = lambda s: None  # noqa: E731
    elif kind == "gate_raises":

        def gate(s: Sender) -> Member | None:
            raise RuntimeError("SECRET")

    elif kind == "audit_fail_once":
        audit = Audit(lambda e, n: n == 1)
        msgs = [Inbound(sender, text)] * 2
    elif kind == "audit_down":
        audit = Audit(lambda e, n: True)
        msgs = [Inbound(sender, text)] * 4
    elif kind == "handler_raises":

        def boom(m: Inbound) -> list[Outbound]:
            raise ValueError("SECRET")

        monkeypatch.setattr(moss.app, "handle", boom)
    run(FakeChannel(msgs), member_for=gate, audit=audit)


KINDS = ["member", "unlisted", "gate_raises", "audit_fail_once", "audit_down", "handler_raises"]


@pytest.mark.parametrize("kind", KINDS)
def test_a14_no_log_record_holds_text_address_or_member_id(
    kind: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    scenario(kind, monkeypatch)
    assert caplog.records or kind == "member"
    assert not leaks(caplog)
    assert "SECRET" not in caplog.text


def test_a14_null_control_the_check_sees_a_planted_leak(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("moss.app").info("accepted member %s", 7351)
    assert leaks(caplog)
    caplog.clear()
    logging.getLogger("moss.app").info("text %s", "+49000000001")
    assert leaks(caplog)
    caplog.clear()
    logging.getLogger("moss.app").info("text %s", "Zahnarzt")
    assert leaks(caplog)


# --- part 1a: the tick, rows E15-E20 ---


class Ticker:
    """Fake tick: records the channel's consumed count at every call; can sleep and raise on chosen calls."""

    def __init__(
        self, ch: FakeChannel | None = None, *, sleep: float = 0.0, raises: dict[int, BaseException] | None = None
    ):
        self.ch = ch
        self.sleep = sleep
        self.raises = raises or {}
        self.seen: list[int | None] = []

    def __call__(self) -> None:
        self.seen.append(self.ch.consumed if self.ch is not None else None)
        if self.sleep:
            time.sleep(self.sleep)
        if len(self.seen) in self.raises:
            raise self.raises[len(self.seen)]


class BlockingChannel:
    """Blocks `block` seconds in receive() before EOF."""

    def __init__(self, block: float, items: list[Inbound] | None = None) -> None:
        self.block = block
        self.items = items or []
        self.sent: list[Outbound] = []

    def receive(self) -> Iterator[Inbound]:
        yield from self.items
        time.sleep(self.block)

    def send(self, msg: Outbound) -> None:
        self.sent.append(msg)


def test_e15_first_tick_runs_before_any_message_is_read() -> None:
    audit = Audit()
    ch = FakeChannel(hilfe())
    ticker = Ticker(ch, sleep=0.2)
    assert real_run(ch, member_for=member_only, audit=audit, tick=ticker, interval=60) == 0
    assert ticker.seen[0] == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert audit.calls == [("accepted", 7351)]


def test_e15_channel_is_never_read_ahead() -> None:
    ch = FakeChannel(hilfe(3))
    ticker = Ticker(ch)
    seen_at_send: list[int] = []
    ch.send_hook = lambda m: seen_at_send.append(ch.consumed)
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=60) == 0
    assert seen_at_send == [1, 2, 3]
    assert ticker.seen == [0]  # one catch-up tick before the first request, none while the interval runs


def test_tick_runs_after_a_message_once_the_deadline_has_passed() -> None:
    ch = FakeChannel(hilfe(2))
    ticker = Ticker(ch)
    ch.send_hook = lambda m: time.sleep(0.05)
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.01) == 0
    assert ticker.seen[0] == 0
    assert 1 in ticker.seen  # a tick between message 1 and message 2: no later than the first message's reply


def test_e16_ticks_while_the_channel_blocks() -> None:
    ch = BlockingChannel(0.5)
    ticker = Ticker()
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.02) == 0
    assert len(ticker.seen) >= 3


def test_e16_interval_is_the_gap_between_ticks() -> None:
    ch = BlockingChannel(0.35)
    ticker = Ticker()
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.1) == 0
    assert 3 <= len(ticker.seen) <= 5  # 1 initial + about 3 timer ticks; never one per loop pass


def test_e16_message_after_a_wait_is_handled() -> None:
    ch = BlockingChannel(0.0, hilfe())
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=lambda: None, interval=0.01) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]


def test_e17_three_tick_failures_in_a_row_stop_moss(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    boom = {1: OSError("SECRET"), 2: OSError("SECRET"), 3: OSError("SECRET"), 4: OSError("SECRET")}
    ticker = Ticker(raises=boom)
    ch = BlockingChannel(5.0)
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.01) == 6
    assert len(ticker.seen) == 3
    assert [m for _, _, m in records(caplog)] == ["tick failed: OSError"] * 3 + ["scheduler unavailable, stopping"]
    assert records(caplog)[-1][1] == logging.ERROR
    assert "SECRET" not in caplog.text
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)


def test_max_tick_failures_is_three() -> None:
    assert MAX_TICK_FAILURES == 3


def test_e17_success_resets_the_tick_counter() -> None:
    boom = {1: OSError("x"), 2: OSError("x"), 4: OSError("x"), 5: OSError("x")}
    ticker = Ticker(raises=boom)
    ch = BlockingChannel(0.3)
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.02) == 0
    assert len(ticker.seen) >= 6


def test_e17_tick_and_audit_counters_are_separate() -> None:
    audit = Audit(lambda event, n: event == "accepted" and n <= 2)
    ticker = Ticker(raises={1: OSError("x"), 2: OSError("x")})
    ch = FakeChannel(hilfe(3))
    # two audit failures + two tick failures: neither counter reaches 3 on its own
    assert real_run(ch, member_for=member_only, audit=audit, tick=ticker, interval=0.0) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]


def test_e18_broken_pipe_in_tick_returns_1_before_reading() -> None:
    ch = FakeChannel(hilfe(2))
    ticker = Ticker(ch, raises={1: BrokenPipeError()})
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=60) == 1
    assert ch.consumed == 0
    assert len(ticker.seen) == 1


def test_e18_broken_pipe_in_a_later_tick_returns_1() -> None:
    ch = BlockingChannel(5.0)
    ticker = Ticker(raises={2: BrokenPipeError()})
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0.01) == 1


def test_e18_a_broken_pipe_is_not_counted_as_a_tick_failure(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ch = FakeChannel([])
    assert (
        real_run(ch, member_for=member_only, audit=Audit(), tick=Ticker(raises={1: BrokenPipeError()}), interval=1) == 1
    )
    assert records(caplog) == []


def test_e19_receive_error_after_one_message_is_raised_in_the_main_thread() -> None:
    class Failing:
        def __init__(self) -> None:
            self.sent: list[Outbound] = []

        def receive(self) -> Iterator[Inbound]:
            yield Inbound(CLI_LOCAL, "Hilfe")
            raise OSError("read failed")

        def send(self, msg: Outbound) -> None:
            self.sent.append(msg)

    ch = Failing()
    with pytest.raises(OSError, match="read failed"):
        real_run(ch, member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]


def test_receive_error_before_the_first_message_is_raised() -> None:
    class Failing:
        def receive(self) -> Iterator[Inbound]:
            raise OSError("read failed")
            yield  # pragma: no cover

        def send(self, msg: Outbound) -> None: ...

    with pytest.raises(OSError, match="read failed"):
        real_run(Failing(), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)


def test_reader_thread_is_a_daemon_and_does_not_outlive_eof() -> None:
    before = set(threading.enumerate())  # readers of earlier tests may end meanwhile
    assert real_run(FakeChannel(hilfe(2)), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60) == 0
    deadline = time.monotonic() + 5
    while set(threading.enumerate()) - before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert set(threading.enumerate()) - before == set()


def test_reader_thread_is_a_daemon_while_blocked() -> None:
    seen: list[bool] = []

    class Spy:
        def receive(self) -> Iterator[Inbound]:
            seen.append(threading.current_thread().daemon)
            time.sleep(0.2)
            return
            yield  # pragma: no cover

        def send(self, msg: Outbound) -> None: ...

    assert real_run(Spy(), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60) == 0
    assert seen == [True]


def test_tick_runs_on_the_main_thread_and_receive_does_not() -> None:
    threads: list[threading.Thread] = []

    class Spy:
        def receive(self) -> Iterator[Inbound]:
            threads.append(threading.current_thread())
            yield Inbound(CLI_LOCAL, "Hilfe")

        def send(self, msg: Outbound) -> None:
            threads.append(threading.current_thread())

    ticks: list[threading.Thread] = []
    assert (
        real_run(
            Spy(),
            member_for=member_only,
            audit=Audit(),
            tick=lambda: ticks.append(threading.current_thread()),
            interval=0,
        )
        == 0
    )
    assert threads[0] is not threading.main_thread()
    assert threads[1] is threading.main_thread()
    assert ticks and all(t is threading.main_thread() for t in ticks)


# --- part 1a: the loop's timing and its failure modes, with the reply always ready ---


class Boom(BaseException):
    pass


def test_a_non_exception_error_from_receive_reaches_the_main_thread() -> None:
    class Failing:
        def receive(self) -> Iterator[Inbound]:
            raise Boom
            yield  # pragma: no cover

        def send(self, msg: Outbound) -> None: ...

    with pytest.raises(Boom):
        real_run(Failing(), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)


def test_a_non_exception_error_after_a_message_reaches_the_main_thread() -> None:
    class Failing:
        def receive(self) -> Iterator[Inbound]:
            yield Inbound(CLI_LOCAL, "Hilfe")
            raise Boom

        def send(self, msg: Outbound) -> None: ...

    with pytest.raises(Boom):
        real_run(Failing(), member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)


@pytest.mark.parametrize("exc", [RuntimeError("x"), sqlite3.OperationalError("x"), KeyError("x"), ValueError("x")])
def test_e17_any_exception_from_the_tick_counts(exc: Exception, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ticker = Ticker(raises={1: exc, 2: exc, 3: exc})
    assert real_run(BlockingChannel(5.0), member_for=member_only, audit=Audit(), tick=ticker, interval=0.01) == 6
    assert [(lvl, m) for _, lvl, m in records(caplog)] == [
        (logging.WARNING, f"tick failed: {type(exc).__name__}")
    ] * 3 + [(logging.ERROR, "scheduler unavailable, stopping")]


class Harness:
    """Makes the reader's reply always ready when the main thread asks (so no tick can come from a timeout),
    records every wait the main thread asks for, and replaces the clock by one the test moves."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, start: float = 100.0) -> None:
        self.now = start
        self.timeouts: list[float] = []
        outer = self

        class Q(queue.Queue):  # type: ignore[type-arg]
            def get(self, block: bool = True, timeout: float | None = None) -> object:
                if timeout is not None:
                    outer.timeouts.append(timeout)
                    time.sleep(0.05)  # the reader thread has answered by now
                return super().get(block, timeout)

        monkeypatch.setattr(moss.app, "queue", types.SimpleNamespace(Queue=Q, Empty=queue.Empty))
        monkeypatch.setattr(moss.app, "time", types.SimpleNamespace(monotonic=lambda: outer.now))

    def audit(self, step: float) -> Callable[[str, int | None], None]:
        def audit(event: str, member_id: int | None) -> None:
            self.now += step

        return audit


def test_wait_is_the_time_left_until_the_next_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    ticker = Ticker()
    ch = FakeChannel(hilfe(2))
    assert real_run(ch, member_for=member_only, audit=h.audit(3), tick=ticker, interval=10) == 0
    assert h.timeouts == [10.0, 7.0, 4.0]
    assert len(ticker.seen) == 1


def test_tick_after_a_message_once_the_deadline_has_passed_and_the_next_deadline_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    ticker = Ticker()
    ch = FakeChannel(hilfe(3))
    assert real_run(ch, member_for=member_only, audit=h.audit(3), tick=ticker, interval=5) == 0
    # initial tick at 100; message 1 at 103 (no tick); message 2 at 106 (tick, next deadline 111); message 3 at 109
    assert h.timeouts == [5.0, 2.0, 5.0, 2.0]
    assert len(ticker.seen) == 2


def test_the_deadline_after_a_late_tick_is_counted_from_now(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    ch = FakeChannel(hilfe(1))
    assert real_run(ch, member_for=member_only, audit=h.audit(50), tick=lambda: None, interval=5) == 0
    assert h.timeouts == [5.0, 5.0]  # message at 150 is past the deadline 105: tick, next deadline 155


def test_the_wait_is_never_negative(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    ticks = iter(range(10_000))
    monkeypatch.setattr(moss.app, "time", types.SimpleNamespace(monotonic=lambda: 100.0 + next(ticks)))  # +1 per read
    ch = FakeChannel(hilfe(2))
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=lambda: None, interval=0.5) == 0
    assert h.timeouts
    assert all(t == 0.0 for t in h.timeouts)


def test_a_broken_pipe_in_the_tick_after_a_message_returns_1(monkeypatch: pytest.MonkeyPatch) -> None:
    Harness(monkeypatch)
    ch = FakeChannel(hilfe(3))
    ticker = Ticker(raises={2: BrokenPipeError()})
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0) == 1
    assert len(ticker.seen) == 2
    assert ch.consumed == 1


def test_three_tick_failures_after_messages_return_6(monkeypatch: pytest.MonkeyPatch) -> None:
    Harness(monkeypatch)
    ch = FakeChannel(hilfe(8))
    ticker = Ticker(raises={2: OSError("x"), 3: OSError("x"), 4: OSError("x")})
    assert real_run(ch, member_for=member_only, audit=Audit(), tick=ticker, interval=0) == 6
    assert len(ticker.seen) == 4
    assert ch.consumed == 3


def test_a_failed_tick_after_a_message_still_moves_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    ch = FakeChannel(hilfe(2))
    ticker = Ticker(raises={2: OSError("x")})
    assert real_run(ch, member_for=member_only, audit=h.audit(30), tick=ticker, interval=10) == 0
    # initial tick at 100, message 1 at 130: tick fails, one failure counted, loop goes on
    assert len(ticker.seen) >= 2


# --- fix round r1: E15 pinned with a sleep before the record, and KeyboardInterrupt is never swallowed ---


def test_e15_first_tick_sees_nothing_consumed_even_after_it_slept() -> None:
    ch = FakeChannel(hilfe(2))
    seen: list[int] = []

    def tick() -> None:
        time.sleep(0.2)  # a reader that was asked too early has consumed an item by now
        seen.append(ch.consumed)

    assert real_run(ch, member_for=member_only, audit=Audit(), tick=tick, interval=60) == 0
    assert seen == [0]


def test_e15_first_tick_broken_pipe_after_sleeping_returns_1_with_nothing_consumed() -> None:
    ch = FakeChannel(hilfe(2))

    def tick() -> None:
        time.sleep(0.2)
        raise BrokenPipeError

    assert real_run(ch, member_for=member_only, audit=Audit(), tick=tick, interval=60) == 1
    time.sleep(0.1)
    assert ch.consumed == 0


def _interrupt(*args: object) -> None:
    raise KeyboardInterrupt


def test_keyboard_interrupt_in_the_tick_is_not_counted() -> None:
    with pytest.raises(KeyboardInterrupt):
        real_run(FakeChannel(hilfe()), member_for=member_only, audit=Audit(), tick=_interrupt, interval=60)


def test_keyboard_interrupt_in_the_audit_is_not_counted() -> None:
    def audit(event: str, member_id: int | None) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        real_run(FakeChannel(hilfe()), member_for=member_only, audit=audit, tick=lambda: None, interval=60)


def test_keyboard_interrupt_in_the_gate_is_not_swallowed() -> None:
    with pytest.raises(KeyboardInterrupt):
        real_run(FakeChannel(hilfe()), member_for=_interrupt, audit=Audit(), tick=lambda: None, interval=60)


def test_keyboard_interrupt_in_a_handler_send_is_not_swallowed() -> None:
    ch = FakeChannel(hilfe(), send_hook=_interrupt)
    with pytest.raises(KeyboardInterrupt):
        real_run(ch, member_for=member_only, audit=Audit(), tick=lambda: None, interval=60)


# --- 1c-2, row C18: the loop sends what `respond` returns ---


def test_c18_respond_reply_is_sent_and_gets_the_member_and_the_message() -> None:
    reply = [Outbound(CLI_LOCAL, "eins"), Outbound(CLI_LOCAL, "zwei")]
    seen: list[tuple[Member, Inbound]] = []
    audit = Audit()
    msgs = hilfe(1)
    ch = FakeChannel(msgs)
    assert run(ch, member_for=member_only, audit=audit, respond=lambda m, msg: (seen.append((m, msg)), reply)[1]) == 0
    assert ch.sent == reply
    assert audit.calls == [("accepted", 7351)]
    assert seen == [(MEMBER, msgs[0])]


def test_c18_respond_is_never_called_for_a_stranger() -> None:
    audit = Audit()
    ch = FakeChannel(hilfe(2, STRANGER))
    assert run(ch, member_for=member_only, audit=audit, respond=lambda m, msg: pytest.fail("called")) == 0
    assert ch.sent == []
    assert audit.calls == [("dropped_unlisted", None), ("dropped_unlisted", None)]


def test_c18_respond_failure_is_audited_like_a_handler_failure() -> None:
    def boom(m: Member, msg: Inbound) -> list[Outbound]:
        raise RuntimeError("x")

    audit = Audit()
    ch = FakeChannel(hilfe(1))
    assert run(ch, member_for=member_only, audit=audit, respond=boom) == 0
    assert audit.calls == [("accepted", 7351), ("handler_failed", 7351)]
    assert ch.sent == []
