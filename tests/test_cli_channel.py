import io
import logging

import pytest

from moss.channel import MAX_TEXT, Inbound, Sender
from moss.channels.cli import CLI_LOCAL, CliChannel, cli_allowed, sanitize


def read_all(text: str) -> list[Inbound]:
    return list(CliChannel(stdin=io.StringIO(text)).receive())


def test_h3_terminators_and_blank_lines() -> None:
    assert read_all("Hilfe\r\n\n   \nx\r\r\na") == [
        Inbound(CLI_LOCAL, "Hilfe"),
        Inbound(CLI_LOCAL, "x\r"),
        Inbound(CLI_LOCAL, "a"),
    ]


def test_h3_empty_input() -> None:
    assert read_all("") == []


class SpyIn(io.StringIO):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.sizes: list[int] = []

    def readline(self, size: int = -1, /) -> str:
        self.sizes.append(size)
        return super().readline(size)


def test_h4_over_long_lines(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    data = "a" * 4096 + "\n" + "c" * 4096 + "\r\n" + "d" * 4097 + "\n" + "e" * 100_000 + "\n" + "b"
    spy = SpyIn(data)
    out = list(CliChannel(stdin=spy).receive())
    assert out == [Inbound(CLI_LOCAL, "a" * 4096), Inbound(CLI_LOCAL, "c" * 4096), Inbound(CLI_LOCAL, "b")]
    assert [(r.name, r.levelno, r.getMessage()) for r in caplog.records] == [
        ("moss.channels.cli", logging.INFO, "dropped over-long line")
    ] * 2
    assert set(spy.sizes) == {MAX_TEXT + 2}


def test_h4_over_long_at_eof_without_lf(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    spy = SpyIn("f" * 4097)
    assert list(CliChannel(stdin=spy).receive()) == []
    assert [(r.name, r.levelno, r.getMessage()) for r in caplog.records] == [
        ("moss.channels.cli", logging.INFO, "dropped over-long line")
    ]
    assert set(spy.sizes) == {MAX_TEXT + 2}


def test_h4_long_line_without_lf_then_more_lines(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    spy = SpyIn("g" * 9000 + "\nok\n")
    assert list(CliChannel(stdin=spy).receive()) == [Inbound(CLI_LOCAL, "ok")]
    assert len(caplog.records) == 1
    assert set(spy.sizes) == {MAX_TEXT + 2}


def test_h4_no_content_in_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    list(CliChannel(stdin=io.StringIO("secret" * 1000 + "\n")).receive())
    assert "secret" not in caplog.text


def test_receive_defaults_to_sys_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("Hilfe\n"))
    assert list(CliChannel().receive()) == [Inbound(CLI_LOCAL, "Hilfe")]


def test_h6a_cli_allowed() -> None:
    assert cli_allowed(CLI_LOCAL) is True
    assert cli_allowed(Sender("signal", "local")) is False
    assert cli_allowed(Sender("cli", "x")) is False


class SpyOut(io.StringIO):
    def __init__(self) -> None:
        super().__init__()
        self.flushes = 0

    def flush(self) -> None:
        self.flushes += 1
        super().flush()


def test_h9_sanitize() -> None:
    assert sanitize("a\x1b[2J\x1b]0;x\x07\r\tb\nc") == "a�[2J�]0;x���b\nc"


def test_sanitize_other_cc() -> None:
    assert sanitize("\x00\x85\x9b\x7f") == "�" * 4
    assert sanitize("Grüße ‮") == "Grüße ‮"


def test_h9_send() -> None:
    from moss.channel import Outbound

    out = SpyOut()
    CliChannel(stdout=out).send(Outbound(CLI_LOCAL, "a\x1b[2J\x07\r\tb\nc"))
    assert out.getvalue() == "a�[2J���b\nc\n"
    assert out.flushes == 1


def test_send_defaults_to_sys_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    from moss.channel import Outbound

    buf = SpyOut()
    monkeypatch.setattr("sys.stdout", buf)
    CliChannel().send(Outbound(CLI_LOCAL, "x"))
    assert buf.getvalue() == "x\n"
    assert buf.flushes == 1
