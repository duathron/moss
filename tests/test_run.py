import logging
import sqlite3
from collections.abc import Callable, Iterator

import pytest

import moss.app
from moss.app import MAX_AUDIT_FAILURES, run
from moss.auth import Member
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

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
