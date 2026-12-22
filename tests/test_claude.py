"""Part V2a: the HTTPS transport to the Claude API (`src/moss/claude.py`), with fakes and a loopback server only.

Row ids (W7, T23, L4 ...) are those of the plan. No socket to the internet (the network guard is on), no key of a real
account, no real sentence: keys and texts below are made up. The source scans of the module are in `test_llm_scans.py`.
"""

import http.client
import importlib.util
import json
import logging
import os
import socket
import ssl
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import netguard
import pytest

from moss import claude
from moss.claude import Answer, Failed, KeyRefusedError
from moss.llm import LlmConfigError, parse_url

KEY = "sk-ant-" + "A1b2C3d4" * 5
MARK = "Zebrastreifen-Sentinel-4417"
SYSTEM = "Ordne die Nachricht ein."
TEXT = "KIND_1 hat morgen um 15 Uhr Schwimmen"
SCHEMA = {
    "type": "object",
    "properties": {"thema": {"type": "string"}},
    "required": ["thema"],
    "additionalProperties": False,
}
BODY = claude._request_body(SYSTEM, TEXT, SCHEMA, effort="low", max_tokens=4096)
REPLY = json.dumps({"thema": "Schwimmen"})
THINK = {"type": "thinking", "thinking": "", "signature": "sig" + MARK}
REDACTED = {"type": "redacted_thinking", "data": "xx" + MARK}
OUT = {"type": "text", "text": REPLY}
SPEND = "enforced_spend_limit_reached"


# ---- fakes -----------------------------------------------------------------------------------------------------------


def message(blocks: Any = None, stop: Any = "end_turn", **over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "msg_01" + MARK,
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-6",
        "content": [THINK, OUT] if blocks is None else blocks,
        "stop_reason": stop,
        "usage": {"input_tokens": 400, "output_tokens": 30, "inference_geo": "us"},
    }
    return body | over


class Resp:
    def __init__(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.body = body
        self.headers = {"request-id": "req_" + MARK} | {k.lower(): v for k, v in (headers or {}).items()}
        self.taken = 0

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name.lower(), default)

    def read1(self, size: int = -1) -> bytes:
        end = len(self.body) if size < 0 else self.taken + size
        chunk = self.body[self.taken : end]
        self.taken += len(chunk)
        return chunk


def ok(payload: dict[str, Any] | None = None, **headers: str) -> Resp:
    return Resp(200, json.dumps(message() if payload is None else payload).encode(), headers)


def error(status: int, text: str = MARK, code: str | None = None, headers: dict[str, str] | None = None) -> Resp:
    detail: dict[str, Any] = {"type": "x_error", "message": text}
    if code is not None:
        detail["details"] = {"error_code": code}
    return Resp(status, json.dumps({"type": "error", "error": detail, "request_id": "req_" + MARK}).encode(), headers)


class Conn:
    """A connection that records the request and answers with the next scripted reply (an exception is raised)."""

    def __init__(self, owner: Factory, host: str, port: int, context: ssl.SSLContext, timeout: float) -> None:
        self.owner = owner
        self.host, self.port, self.context, self.timeout = host, port, context, timeout
        self.debug: int | None = None
        self.closed = False
        self.sock: Any = None

    def set_debuglevel(self, level: int) -> None:
        self.debug = level

    def request(self, method: str, url: str, body: bytes, headers: dict[str, str]) -> None:
        self.owner.requests.append((method, url, body, dict(headers)))

    def getresponse(self) -> Any:
        item = self.owner.replies[min(len(self.owner.requests), len(self.owner.replies)) - 1]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, Resp):
            item.taken = 0  # a reply that is used again starts again
        return item

    def close(self) -> None:
        self.closed = True


class Factory:
    """Makes the connections; the last reply repeats, so a call too many is counted and not hidden by an error."""

    def __init__(self, *replies: Any) -> None:
        self.replies = replies or (ok(),)
        self.requests: list[tuple[str, str, bytes, dict[str, str]]] = []
        self.conns: list[Conn] = []

    def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
        conn = Conn(self, host, port, context, timeout)
        self.conns.append(conn)
        return conn


class Clock:
    """Every look is `step` seconds later; `sleep` moves it and keeps what was asked for."""

    def __init__(self, step: float = 0.001) -> None:
        self.t = 100.0
        self.step = step
        self.slept: list[float] = []

    def __call__(self) -> float:
        self.t += self.step
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def make(factory: Any, clock: Clock | None = None) -> Any:
    clock = clock or Clock()
    return claude._Transport(KEY, connection_factory=factory, clock=clock, sleep=clock.sleep)


def send(*replies: Any, deadline: float = 120.0) -> tuple[Any, Factory, Any, Clock]:
    """(result, factory, transport, clock) of one call; it starts at 100, so there are 20 seconds."""
    factory, clock = Factory(*replies), Clock()
    transport = make(factory, clock)
    return transport.send(BODY, deadline), factory, transport, clock


GOOD = Answer(REPLY, 400, 30)


# ---- a loopback server, for what only a real socket shows ------------------------------------------------------------


class Server:
    """Answers one connection per play. A play is a list of (bytes, step): step 0 sends at once, else byte by byte."""

    def __init__(self, *plays: list[tuple[bytes, float]]) -> None:
        self.plays = plays
        self.seen: list[bytes] = []
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.listener.settimeout(10)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        with self.listener:
            for play in self.plays:
                try:
                    conn, _ = self.listener.accept()
                except OSError:
                    return
                with conn:
                    try:
                        self.one(conn, play)
                    except OSError:
                        continue

    def one(self, conn: socket.socket, play: list[tuple[bytes, float]]) -> None:
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        head, _, rest = data.partition(b"\r\n\r\n")
        need = int(next(x.split(b":")[1] for x in head.split(b"\r\n") if x.lower().startswith(b"content-length")))
        while len(rest) < need:
            rest += conn.recv(4096)
        self.seen.append(head + b"\r\n\r\n" + rest)
        for part, step in play:
            if not step:
                conn.sendall(part)
                continue
            for i in range(len(part)):
                conn.sendall(part[i : i + 1])
                time.sleep(step)

    def factory(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> http.client.HTTPConnection:
        server = self.port

        class Plain(http.client.HTTPConnection):
            default_port = 443  # so that the Host header is the one of the real connection

            def connect(self) -> None:
                self.sock = socket.create_connection(("127.0.0.1", server), timeout)

        return Plain(host, port, timeout=timeout)


def real(server: Server) -> Any:
    return claude._Transport(KEY, connection_factory=server.factory)


def http_ok(extra: bytes = b"") -> tuple[bytes, bytes]:
    body = json.dumps(message()).encode()
    return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n%s\r\n" % (len(body), extra), body


def play(mode: str, step: float) -> list[tuple[bytes, float]]:
    head, body = http_ok(b"Connection: close\r\n" if mode == "close" else b"")
    if mode == "header":
        return [(head, step), (body, 0)]
    if mode == "chunked":
        size = b"%016x\r\n" % len(body)  # the chunk-size line is the drip
        return [
            (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", 0),
            (size, step),
            (body + b"\r\n0\r\n\r\n", 0),
        ]
    return [(head, 0), (body, step)]


# ---- W7 / T23: the whole request -------------------------------------------------------------------------------------

GOLDEN = {
    "model": "claude-sonnet-5-6",
    "max_tokens": 4096,
    "inference_geo": "us",
    "system": SYSTEM,
    "messages": [{"role": "user", "content": TEXT}],
    "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
}


def test_t23_the_whole_request_on_the_wire_is_the_golden_one() -> None:
    server = Server(play("length", 0))
    assert real(server).send(BODY, time.monotonic() + 5) == GOOD
    [raw] = server.seen
    head, _, body = raw.partition(b"\r\n\r\n")
    first, *lines = head.decode("ascii").split("\r\n")
    assert first == "POST /v1/messages HTTP/1.1"
    assert sorted(line.lower() for line in lines) == sorted(
        [
            "host: api.anthropic.com",
            f"content-length: {len(BODY)}",
            "content-type: application/json",
            "accept: application/json",
            "accept-encoding: identity",
            "anthropic-version: 2026-10-21",
            f"x-api-key: {KEY.lower()}",
        ]
    )
    assert body == BODY and json.loads(body) == GOLDEN


def test_t23_the_body_has_no_other_field_and_carries_umlauts_as_utf8() -> None:
    body = claude._request_body("Prüfe", "größer", SCHEMA, effort="high", max_tokens=16000)
    assert list(json.loads(body)) == list(GOLDEN)
    assert "größer".encode() in body
    assert json.loads(body)["output_config"]["effort"] == "high" and json.loads(body)["max_tokens"] == 16000


def test_t23_a_text_that_is_no_utf8_is_refused_without_the_text() -> None:
    with pytest.raises(ValueError) as info:
        claude._request_body(SYSTEM, MARK + "\ud800", SCHEMA, effort="low", max_tokens=1)
    assert MARK not in "".join(traceback.format_exception(info.value))


def test_the_connection_goes_to_the_constant_host_with_a_verifying_context() -> None:
    _, factory, _, _ = send()
    [conn] = factory.conns
    assert (conn.host, conn.port) == ("api.anthropic.com", 443)
    assert conn.context.verify_mode == ssl.CERT_REQUIRED and conn.context.check_hostname is True
    assert conn.debug == 0 and conn.closed is True and 0 < conn.timeout <= 20.0


# ---- T28: reading the answer -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("before", [[], [THINK], [THINK, THINK], [REDACTED], [THINK, REDACTED]])
def test_t28_thinking_before_the_one_text_is_skipped(before: list[Any]) -> None:
    result, factory, _, _ = send(ok(message([*before, OUT])))
    assert result == GOOD and len(factory.requests) == 1


@pytest.mark.parametrize(
    ("stop", "reason", "calls"),
    [
        ("max_tokens", "length", 1),
        ("model_context_window_exceeded", "length", 1),
        ("refusal", "refusal", 1),
        ("stop_sequence", "answer", 1),
        ("tool_use", "answer", 1),
        ("pause_turn", "answer", 1),
        ("schema_enforcement_failed", "schema", 2),
        (MARK, "answer", 1),
        (None, "answer", 1),
        (["end_turn"], "answer", 1),
    ],
)
def test_t28_a_good_text_counts_only_at_end_turn(stop: Any, reason: str, calls: int) -> None:
    result, factory, _, _ = send(ok(message(stop=stop)))
    assert result == Failed(reason) and len(factory.requests) == calls


UNFIT = {
    "two texts": [OUT, OUT],
    "only thinking": [THINK],
    "nothing": [],
    "empty text": [{"type": "text", "text": ""}],
    "thinking after the text": [OUT, THINK],
    "text is no string": [{"type": "text", "text": 5}],
    "tool": [{"type": "tool_use", "id": "t", "name": "x", "input": {}}],
    "tool with a text": [{"type": "tool_use", "text": REPLY}],
    "block is no object": ["x"],
    "content is no list": "x",
    "content is an object": {"type": "text"},
}


@pytest.mark.parametrize("name", sorted(UNFIT))
def test_t28_anything_but_one_text_is_no_answer(name: str) -> None:
    result, factory, _, _ = send(ok(message(UNFIT[name])))
    assert result == Failed("answer") and len(factory.requests) == 1


@pytest.mark.parametrize("raw", [b"", b"{no json}", b"[1]", b'{"a":1,"a":2}', b"\xff\xfe", b"null"])
def test_t28_a_body_that_is_no_message_is_no_answer(raw: bytes) -> None:
    result, factory, _, _ = send(Resp(200, raw))
    assert result == Failed("answer") and len(factory.requests) == 1


def test_t28_a_message_without_a_stop_reason_is_no_answer() -> None:
    payload = message()
    del payload["stop_reason"]
    assert send(ok(payload))[0] == Failed("answer")


def test_t28_odd_token_counts_become_zero() -> None:
    odd = {"input_tokens": MARK, "output_tokens": True}
    assert send(ok(message(usage=odd)))[0] == Answer(REPLY, 0, 0)
    assert send(ok(message(usage=MARK)))[0] == Answer(REPLY, 0, 0)
    assert send(ok(message(usage={"input_tokens": -1, "output_tokens": 10**12})))[0] == Answer(REPLY, 0, 0)


# ---- T25: retries ----------------------------------------------------------------------------------------------------

FAILED_SCHEMA = message([THINK], stop="schema_enforcement_failed")
RESET = ConnectionResetError(MARK)


@pytest.mark.parametrize(
    "first",
    [
        error(500),
        error(504),
        error(529),
        error(429, headers={"Retry-After": "2"}),
        ok(FAILED_SCHEMA),
        RESET,
        http.client.RemoteDisconnected(MARK),
        http.client.IncompleteRead(MARK.encode()),
        Resp(200, b'{"a"', {"Content-Length": "900"}),
        ssl.SSLError(MARK),
    ],
)
def test_t25_one_retry_sends_the_same_bytes_and_can_succeed(first: Any) -> None:
    result, factory, _, _ = send(first, ok())
    assert result == GOOD
    assert len(factory.requests) == 2 and factory.requests[0] == factory.requests[1]
    assert factory.requests[1][2] is BODY
    assert [c.closed for c in factory.conns] == [True, True]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (error(529), "http"),
        (error(429, headers={"Retry-After": "0"}), "http"),
        (ok(FAILED_SCHEMA), "schema"),
        (RESET, "net"),
    ],
)
def test_t25_there_is_never_a_third_request(reply: Any, reason: str) -> None:
    result, factory, _, _ = send(reply)
    assert result == Failed(reason) and len(factory.requests) == 2


@pytest.mark.parametrize("status", [201, 204, 301, 302, 400, 404, 408, 409, 413, 418, 429, 502, 503])
def test_t25_other_statuses_are_not_retried(status: int) -> None:
    result, factory, _, clock = send(error(status), ok())
    assert result == Failed("http") and len(factory.requests) == 1 and clock.slept == []


@pytest.mark.parametrize(
    "first",
    [
        error(500, headers={"x-should-retry": "false"}),
        error(529, headers={"x-should-retry": "False"}),
        error(529, headers={"x-should-retry": "false, false"}),
        error(429, headers={"x-should-retry": "false", "Retry-After": "1"}),
        ok(FAILED_SCHEMA, **{"x-should-retry": "false"}),
        Resp(200, b"{", {"Content-Length": "900", "x-should-retry": "false"}),
    ],
)
def test_t25_x_should_retry_false_forbids_the_retry(first: Resp) -> None:
    result, factory, _, _ = send(first, ok())
    assert isinstance(result, Failed) and len(factory.requests) == 1


def test_t25_x_should_retry_true_opens_no_new_case() -> None:
    assert len(send(error(529, headers={"x-should-retry": "true"}), ok())[1].requests) == 2
    assert len(send(error(400, headers={"x-should-retry": "true"}), ok())[1].requests) == 1


def test_t25_the_wait_is_the_one_the_server_names_or_the_short_one() -> None:
    assert send(error(429, headers={"Retry-After": "7"}), ok())[3].slept == [7.0]
    assert send(error(529, headers={"Retry-After": "3"}), ok())[3].slept == [3.0]
    assert send(error(529), ok())[3].slept == [0.5]


@pytest.mark.parametrize("after", ["20", "9999", "99999999999", "-1", "1.5", "soon", "", "٣"])
def test_t25_a_wait_beyond_the_deadline_or_an_odd_one_means_no_retry(after: str) -> None:
    result, factory, _, clock = send(error(429, headers={"Retry-After": after}), ok())
    assert result == Failed("http") and len(factory.requests) == 1 and clock.slept == []


@pytest.mark.parametrize("status", [401, 403])
def test_t25_a_refused_key_switches_the_transport_off(status: int) -> None:
    refused = error(status)
    result, factory, transport, _ = send(refused, ok())
    assert result == Failed("auth") and refused.taken == 0
    assert transport.send(BODY, 120.0) == Failed("auth")
    assert len(factory.conns) == 1  # the second call opened nothing


def test_t25_a_bad_certificate_switches_the_transport_off() -> None:
    result, factory, transport, _ = send(ssl.SSLCertVerificationError(1, MARK), ok())
    assert result == Failed("cert")
    assert transport.send(BODY, 120.0) == Failed("cert") and len(factory.conns) == 1


def test_t25_other_failures_leave_the_transport_on() -> None:
    _, factory, transport, _ = send(error(400), ok())
    assert transport.send(BODY, 120.0) == GOOD and len(factory.conns) == 2


# ---- T25b: the spend limit -------------------------------------------------------------------------------------------

ORG = "You have reached your specified API usage limits. You will regain access on 2027-02-01 at 00:00 UTC."
WORKSPACE = "You have reached your specified workspace API usage limits. You will regain access on 2027-02-01."


@pytest.mark.parametrize(
    "reply",
    [
        error(402),
        error(400, ORG),
        error(400, WORKSPACE),
        error(429, "x", SPEND),
        error(429, "x", SPEND, {"Retry-After": "1"}),
    ],
)
def test_t25b_a_reached_limit_is_the_reason_budget_and_is_not_retried(reply: Resp) -> None:
    result, factory, _, _ = send(reply, ok())
    assert result == Failed("budget") and len(factory.requests) == 1


@pytest.mark.parametrize(
    "reply",
    [
        error(400),
        error(400, "Note: " + ORG),
        error(429, "x", "ramp_limit_exceeded"),
        error(404, ORG),
        Resp(400, b"no json"),
        Resp(400, b"[1]"),
        Resp(400, b'{"error": "x"}'),
        Resp(400, b'{"error": {"message": 5, "details": "x"}}'),
        Resp(400, b""),
    ],
)
def test_t25b_an_ordinary_error_is_no_reached_limit(reply: Resp) -> None:
    assert send(reply, ok())[0] == Failed("http")


def test_t25b_at_most_4_kb_of_an_error_are_read_and_only_for_400_and_429() -> None:
    for status, taken in ((400, 4096), (429, 4096), (402, 0), (404, 0), (500, 0)):
        reply = Resp(status, b"x" * 100_000, {"x-should-retry": "false"})
        send(reply)
        assert reply.taken == taken, status


def test_t25b_an_error_body_that_breaks_off_is_an_ordinary_error() -> None:
    class Breaks(Resp):
        def read1(self, size: int = -1) -> bytes:
            raise ConnectionResetError(MARK)

    result, factory, _, _ = send(Breaks(400), ok())
    assert result == Failed("http") and len(factory.requests) == 1


# ---- T26 / W11: no redirect, nothing from the environment ------------------------------------------------------------

ENVIRONMENT = {
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "https_proxy": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
    "ANTHROPIC_API_KEY": "sk-ant-" + "Z" * 40,
    "ANTHROPIC_AUTH_TOKEN": "Z" * 40,
    "ANTHROPIC_LOG": "debug",
    "SSL_CERT_FILE": "/nonexistent/ca.pem",
    "SSL_CERT_DIR": "/nonexistent",
}


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_t26_a_redirect_is_a_failure_and_is_not_followed(status: int) -> None:
    result, factory, _, _ = send(error(status, headers={"Location": "https://example.org/v1/messages"}), ok())
    assert result == Failed("http")
    assert [(c.host, c.port) for c in factory.conns] == [("api.anthropic.com", 443)]


def test_t26_the_environment_changes_nothing_in_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    result, factory, _, _ = send()
    assert result == GOOD
    assert (factory.conns[0].host, factory.conns[0].port) == ("api.anthropic.com", 443)
    assert factory.requests[0][3]["x-api-key"] == KEY and factory.requests[0][2] == BODY


def test_t26_the_real_connection_ignores_a_proxy_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ENVIRONMENT.items():
        monkeypatch.setenv(name, value)
    asked: list[Any] = []

    def record(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        asked.append((name, args[0]))
        raise ConnectionRefusedError(MARK)

    clock = Clock()
    transport = claude._Transport(KEY, clock=clock, sleep=clock.sleep)
    with netguard.disabled(record):
        assert transport.send(BODY, 120.0) == Failed("net")
    assert asked == [("create_connection", ("api.anthropic.com", 443))] * 2


def test_t26_the_cert_variables_are_off_while_the_context_is_made_and_back_afterwards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE")
    for name in names:
        monkeypatch.setenv(name, "/nonexistent/" + name)
    seen: list[list[str | None]] = []
    plain = ssl.create_default_context

    def spy() -> ssl.SSLContext:
        seen.append([os.environ.get(name) for name in names])
        return plain()

    monkeypatch.setattr(ssl, "create_default_context", spy)
    send()
    assert seen == [[None, None, None]]
    assert [os.environ[name] for name in names] == ["/nonexistent/" + name for name in names]


def test_t26_the_cert_variables_are_back_after_an_error_too(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> ssl.SSLContext:
        raise RuntimeError(MARK)

    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")
    monkeypatch.setattr(ssl, "create_default_context", broken)
    assert send()[0] == Failed("internal")
    assert os.environ["SSL_CERT_FILE"] == "/nonexistent/ca.pem"


def test_t26_no_file_with_session_keys_is_made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    logfile = tmp_path / "keys.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(logfile))
    _, factory, _, _ = send()
    assert factory.conns[0].context.keylog_filename is None and not logfile.exists()
    control = tmp_path / "control.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(control))
    assert ssl.create_default_context().keylog_filename == str(control)  # a plain context would write it


# ---- T29: size and deadline ------------------------------------------------------------------------------------------


def watchdogs() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name == "claude-watchdog"]


def test_t29_a_very_long_valid_answer_is_read() -> None:
    long = json.dumps({"thema": "Ä" * 60_000})
    signed = THINK | {"signature": "s" * 100_000}
    result, _, _, _ = send(ok(message([signed, {"type": "text", "text": long}])))
    assert result == Answer(long, 400, 30)


def test_t29_an_answer_over_the_limit_is_not_read_to_the_end() -> None:
    endless = Resp(200, b"x" * (claude.MAX_RESPONSE + 100_000))
    result, factory, _, _ = send(endless)
    assert result == Failed("size") and endless.taken == claude.MAX_RESPONSE + 1 and len(factory.requests) == 1
    exact = json.dumps(message()).encode().ljust(claude.MAX_RESPONSE)
    assert send(Resp(200, exact))[0] == GOOD


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        ({"Content-Length": str(claude.MAX_RESPONSE + 1)}, "size"),
        ({"Content-Length": "-5"}, "size"),
        ({"Content-Length": "٣"}, "size"),
        ({"Content-Encoding": "gzip"}, "http"),
    ],
)
def test_t29_a_header_that_does_not_fit_stops_before_the_body(headers: dict[str, str], reason: str) -> None:
    reply = Resp(200, json.dumps(message()).encode(), headers)
    assert send(reply)[0] == Failed(reason) and reply.taken == 0


@pytest.mark.parametrize("mode", ["length", "close", "chunked", "header"])
def test_t29_a_server_that_drips_is_cut_off_at_the_deadline(mode: str) -> None:
    server = Server(play(mode, 0.1))
    start = time.monotonic()
    assert real(server).send(BODY, start + 0.8) == Failed("timeout")
    assert 0.7 < time.monotonic() - start < 2.5
    assert watchdogs() == []


@pytest.mark.parametrize("mode", ["length", "close", "chunked", "header"])
def test_t29_the_same_server_answering_at_once_is_read(mode: str) -> None:
    assert real(Server(play(mode, 0))).send(BODY, time.monotonic() + 5) == GOOD
    assert watchdogs() == []


def test_t29_the_deadline_covers_the_retry() -> None:
    server = Server([(b"HTTP/1.1 529 x\r\nContent-Length: 0\r\n\r\n", 0)], play("length", 0.1))
    start = time.monotonic()
    assert real(server).send(BODY, start + 1.5) == Failed("timeout")
    assert len(server.seen) == 2 and 1.4 < time.monotonic() - start < 3.0


def test_t29_the_connection_that_breaks_off_in_the_body_is_retried_over_a_real_socket() -> None:
    head, body = http_ok()
    server = Server([(head + body[:20], 0)], [(head + body, 0)])
    assert real(server).send(BODY, time.monotonic() + 5) == GOOD
    assert len(server.seen) == 2 and server.seen[0] == server.seen[1]


def test_t29_no_call_lasts_longer_than_the_fixed_maximum() -> None:
    class Never(Resp):
        def read1(self, size: int = -1) -> bytes:
            return b"x"

    clock = Clock(step=1.0)
    assert make(Factory(Never(200)), clock).send(BODY, 100_000.0) == Failed("timeout")
    assert clock.t <= 100.0 + 33


@pytest.mark.parametrize("deadline", [0.0, 100.0, float("nan"), float("inf"), float("-inf")])
def test_t29_a_deadline_that_is_over_or_no_number_opens_no_connection(deadline: float) -> None:
    result, factory, _, _ = send(deadline=deadline)
    assert isinstance(result, Failed) and result.reason in ("timeout", "internal") and factory.conns == []


@pytest.mark.parametrize("body", ["text", bytearray(b"{}"), None])
def test_only_finished_bytes_are_sent(body: Any) -> None:
    factory = Factory()
    assert make(factory).send(body, 120.0) == Failed("internal") and factory.conns == []


def test_t29_a_timeout_of_the_socket_is_not_retried() -> None:
    result, factory, _, _ = send(TimeoutError(MARK), ok())
    assert result == Failed("timeout") and len(factory.requests) == 1


def test_t29_the_watchdog_shuts_down_the_socket_of_a_blocked_call() -> None:
    class Sock:
        def __init__(self) -> None:
            self.down = threading.Event()
            self.calls: list[str] = []

        def shutdown(self, how: int) -> None:
            assert how == socket.SHUT_RDWR
            self.calls.append("shutdown")
            self.down.set()

        def close(self) -> None:
            self.calls.append("close")

    sock = Sock()

    class Blocked(Conn):
        def connect(self) -> None:
            self.sock = sock

        def getresponse(self) -> Any:
            sock.down.wait(10)  # a peer that never answers: only the shutdown ends this
            raise OSError("closed")

    class BlockedFactory(Factory):
        def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
            return Blocked(self, host, port, context, timeout)

    start = time.monotonic()
    transport = claude._Transport(KEY, connection_factory=BlockedFactory())
    assert transport.send(BODY, start + 0.5) == Failed("timeout")
    assert sock.calls[:2] == ["shutdown", "close"] and time.monotonic() - start < 3.0


def test_t29_no_thread_is_left_behind_on_any_path() -> None:
    before = threading.active_count()
    for reply in (ok(), RuntimeError(MARK), error(401), error(529), TimeoutError(MARK)):
        send(reply)
        assert watchdogs() == [] and threading.active_count() <= before


# ---- T30 to T33 / L1 to L5, L8: nothing leaves but numbers and fixed words -------------------------------------------


def refuses_the_header(self: Conn, method: str, url: str, body: bytes, headers: dict[str, str]) -> None:
    raise ValueError(f"Invalid header value {headers['x-api-key']!r} {body!r}")  # what `putheader` says


LEAKS: dict[str, Any] = {
    "good answer": ok(message([THINK, {"type": "text", "text": MARK}])),
    "refusal": ok(message([{"type": "text", "text": MARK}], stop="refusal", stop_details={"explanation": MARK})),
    "unknown stop reason": ok(message(stop=MARK)),
    "no json": Resp(200, MARK.encode()),
    "error 400": error(400),
    "limit": error(400, ORG + MARK),
    "error 401": error(401),
    "error 529": error(529),
    "ssl error": ssl.SSLError(MARK + KEY),
    "certificate": ssl.SSLCertVerificationError(1, MARK + KEY),
    "reset": RESET,
    "http exception": http.client.BadStatusLine(MARK + KEY),
    "any exception": RuntimeError(MARK + KEY),
    "header refused": None,
}


@pytest.mark.parametrize("name", sorted(LEAKS))
def test_l1_to_l8_no_text_key_message_or_id_is_shown_anywhere(
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    if name == "header refused":
        monkeypatch.setattr(Conn, "request", refuses_the_header)
    factory, clock = Factory(LEAKS[name]) if LEAKS[name] is not None else Factory(), Clock()
    transport = make(factory, clock)
    body = claude._request_body(SYSTEM, TEXT + MARK, SCHEMA, effort="low", max_tokens=16)
    result = transport.send(body, 120.0)
    shown = [repr(result), str(result), f"{result}", repr(transport), str(transport), repr(vars(transport))]
    shown += [json.dumps(transport.stats()), caplog.text, *capfd.readouterr()]
    for text in shown:
        assert MARK not in text and TEXT not in text and "sk-ant" not in text and "req_" not in text
    assert isinstance(result, Answer) is (name == "good answer")


def test_t30_the_counters_are_numbers_under_fixed_words() -> None:
    replies = (ok(), ok(message(stop="refusal")), ok(message(stop=MARK)), error(529), error(404))
    factory, clock = Factory(*replies), Clock()
    transport = make(factory, clock)
    for _ in range(4):
        transport.send(BODY, 1000.0)
    assert transport.stats() == {
        "calls": 4,
        "requests": 5,
        "input_tokens": 1200,
        "output_tokens": 90,
        "results": {"ok": 1, "refusal": 1, "answer": 1, "http": 1},
        "stop_reasons": {"end_turn": 1, "refusal": 1, "other": 1},
        "statuses": {200: 3, 529: 1, 404: 1},
    }


def test_t30_the_counters_are_a_copy() -> None:
    _, _, transport, _ = send()
    transport.stats()["results"]["ok"] = 99
    assert transport.stats()["results"] == {"ok": 1}


def test_t32_the_answer_hides_its_text_but_still_holds_it() -> None:
    assert repr(GOOD) == "Answer(input_tokens=400, output_tokens=30)" and GOOD.text == REPLY


def test_a_failure_takes_only_a_fixed_word() -> None:
    with pytest.raises(ValueError) as info:
        Failed(MARK)  # type: ignore[arg-type]
    assert MARK not in str(info.value)


# ---- T33 / L5: the key and its file ----------------------------------------------------------------------------------

BAD_KEYS = [KEY + "\n", KEY + "€", KEY[:10], "", KEY + " ", "sk ant" + "x" * 30, "x" * 201, KEY + "\r\nX-Evil: 1"]


@pytest.mark.parametrize("bad", [*BAD_KEYS, None, KEY.encode()])
def test_t33_a_key_of_the_wrong_shape_is_refused_without_the_value(bad: Any) -> None:
    with pytest.raises(KeyRefusedError) as info:
        claude._Transport(bad)
    assert "".join(traceback.format_exception_only(info.value)) == "moss.claude.KeyRefusedError: key refused\n"


def key_file(folder: Path, text: str | bytes, mode: int = 0o600) -> str:
    path = folder / "claude.env"
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    path.chmod(mode)
    return str(path)


def test_t33_the_key_is_read_from_its_own_file(tmp_path: Path) -> None:
    assert claude._read_key(key_file(tmp_path, f"# Familie Muster\nMOSS_CLAUDE_KEY={KEY}\n")) == KEY


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o620, 0o644, 0o601])
def test_t33_a_file_that_others_can_open_is_refused(tmp_path: Path, mode: int) -> None:
    with pytest.raises(KeyRefusedError):
        claude._read_key(key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n", mode))


def test_t33_a_file_of_another_owner_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n")
    monkeypatch.setattr(os, "getuid", lambda: os.stat(path).st_uid + 1)
    with pytest.raises(KeyRefusedError):
        claude._read_key(path)


def test_t33_a_link_a_pipe_a_folder_and_no_file_are_refused(tmp_path: Path) -> None:
    link, pipe = tmp_path / "link", tmp_path / "pipe"
    link.symlink_to(key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n"))
    os.mkfifo(pipe, 0o600)
    for path in (link, pipe, tmp_path, tmp_path / "none", "\0"):
        with pytest.raises(KeyRefusedError):
            claude._read_key(str(path))


@pytest.mark.parametrize(
    "content",
    [
        "",
        KEY,
        f"ANTHROPIC_API_KEY={KEY}\n",
        f"MOSS_CLAUDE_KEY={KEY}\nOTHER=x\n",
        f"MOSS_CLAUDE_KEY={KEY}\nMOSS_CLAUDE_KEY={KEY}\n",
        f'MOSS_CLAUDE_KEY="{KEY}"\n',
        "MOSS_CLAUDE_KEY=\n",
        f"MOSS_CLAUDE_KEY={KEY}\n#".encode() + b"\xff",
        f"MOSS_CLAUDE_KEY={KEY}\n#" + "x" * 70_000,
    ],
)
def test_t33_a_file_with_other_content_is_refused_without_the_content(tmp_path: Path, content: str | bytes) -> None:
    path = key_file(tmp_path, content)
    with pytest.raises(KeyRefusedError) as info:
        claude._read_key(path)
    shown = "".join(traceback.format_exception(info.value))
    assert "sk-ant" not in shown and info.value.__context__ is None


def test_t33_a_key_in_the_environment_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOSS_CLAUDE_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with pytest.raises(KeyRefusedError):
        claude._read_key(str(tmp_path / "none"))


# ---- W18 / T24b, and the import --------------------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["api.anthropic.com", "160.79.104.10", "153.61.224.1"])
def test_t24b_the_old_way_through_llm_cannot_reach_the_claude_api(host: str) -> None:
    for url in (f"http://{host}", f"https://{host}", f"http://{host}:443"):
        with pytest.raises(LlmConfigError):
            parse_url(url)


def test_the_module_does_nothing_at_import(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def record(*args: Any, **kwargs: Any) -> None:
        calls.append("call")

    monkeypatch.setattr(ssl, "create_default_context", record)
    monkeypatch.setattr(threading, "Timer", record)
    spec = importlib.util.find_spec("moss.claude")
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    assert calls == []
