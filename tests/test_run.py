import logging
from collections.abc import Callable, Iterator

import pytest

import moss.app
from moss.app import run
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL, cli_allowed
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

STRANGER = Sender("signal", "+490000000000")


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


def records(caplog: pytest.LogCaptureFixture) -> list[tuple[str, int, str]]:
    return [(r.name, r.levelno, r.getMessage()) for r in caplog.records]


def test_allowed_gets_answers_in_order() -> None:
    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "x")])
    assert run(ch, is_allowed=cli_allowed) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT), Outbound(CLI_LOCAL, UNKNOWN_TEXT)]


def test_empty_input_returns_0() -> None:
    ch = FakeChannel([])
    assert run(ch, is_allowed=cli_allowed) == 0
    assert ch.sent == []


def test_is_allowed_is_keyword_only_and_required() -> None:
    with pytest.raises(TypeError):
        run(FakeChannel([]), cli_allowed)  # type: ignore[misc]
    with pytest.raises(TypeError):
        run(FakeChannel([]))  # type: ignore[call-arg]


def test_h6_stranger_dropped(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    calls: list[Inbound] = []
    monkeypatch.setattr(moss.app, "handle", lambda m: calls.append(m) or [])
    ch = FakeChannel([Inbound(STRANGER, "Hilfe")])
    assert run(ch, is_allowed=cli_allowed) == 0
    assert calls == []
    assert ch.sent == []
    assert records(caplog) == [("moss.app", logging.INFO, "dropped message from unlisted sender")]
    assert "490000000000" not in caplog.text
    assert "Hilfe" not in caplog.text


def test_h6b_gate_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    calls: list[Inbound] = []
    real = moss.app.handle

    def spy(m: Inbound) -> list[Outbound]:
        calls.append(m)
        return real(m)

    monkeypatch.setattr(moss.app, "handle", spy)
    state = {"n": 0}

    def gate(sender: Sender) -> bool:
        state["n"] += 1
        if state["n"] == 1:
            raise KeyError("geheim")
        return True

    first, second = Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "Hilfe")
    ch = FakeChannel([first, second])
    assert run(ch, is_allowed=gate) == 0
    assert calls == [second]
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert records(caplog) == [
        ("moss.app", logging.WARNING, "gate failed: KeyError"),
        ("moss.app", logging.INFO, "dropped message from unlisted sender"),
    ]
    assert "geheim" not in caplog.text


def test_h7_handler_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    real = moss.app.handle
    state = {"n": 0}

    def flaky(m: Inbound) -> list[Outbound]:
        state["n"] += 1
        if state["n"] == 1:
            raise ValueError("geheim")
        return real(m)

    monkeypatch.setattr(moss.app, "handle", flaky)
    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "Hilfe")])
    assert run(ch, is_allowed=cli_allowed) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, HELP_TEXT)]
    assert records(caplog) == [("moss.app", logging.WARNING, "handler failed: ValueError")]
    assert all(r.exc_info is None and r.exc_text is None for r in caplog.records)
    assert "geheim" not in caplog.text


def test_send_raises_other_error_continues(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    state = {"n": 0}

    def hook(msg: Outbound) -> None:
        state["n"] += 1
        if state["n"] == 1:
            raise OSError("geheim")

    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe"), Inbound(CLI_LOCAL, "x")], send_hook=hook)
    assert run(ch, is_allowed=cli_allowed) == 0
    assert ch.sent == [Outbound(CLI_LOCAL, UNKNOWN_TEXT)]
    assert records(caplog) == [("moss.app", logging.WARNING, "handler failed: OSError")]


def test_h8_broken_pipe_on_send() -> None:
    def hook(msg: Outbound) -> None:
        raise BrokenPipeError

    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe")] * 3, send_hook=hook)
    assert run(ch, is_allowed=cli_allowed) == 1
    assert ch.consumed == 1
    assert ch.sent == []


def test_broken_pipe_in_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(m: Inbound) -> list[Outbound]:
        raise BrokenPipeError

    monkeypatch.setattr(moss.app, "handle", boom)
    ch = FakeChannel([Inbound(CLI_LOCAL, "Hilfe")] * 3)
    assert run(ch, is_allowed=cli_allowed) == 1
    assert ch.consumed == 1


def test_reply_goes_only_to_msg_sender() -> None:
    other = Sender("cli", "other")
    ch = FakeChannel([Inbound(other, "Hilfe")])
    assert run(ch, is_allowed=lambda s: True) == 0
    assert ch.sent == [Outbound(other, HELP_TEXT)]
