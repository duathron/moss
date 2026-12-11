"""Transport of the LLM adapter (plan rows T1-T22 except T7): deadlines per phase, narrow HTTP/1.1, no text."""

import inspect
import logging
import time
from typing import Any

import pytest
from llm_world import FakeClock, FakeFactory, FakeSocket, RawServer, http_response, split_every

from moss import llm
from moss.llm import Endpoint, SocketTransport, _Abort

EP = Endpoint("127.0.0.1", 11434)
BODY = b'{"a":1}'
OK = http_response(BODY)
PATH = "/api/chat"
REQ = b'{"model":"m"}'


def run(
    chunks: Any = (OK,),
    *,
    deadline: float = 1000.0,
    timeout: float = 30.0,
    clock: FakeClock | None = None,
    body: bytes = REQ,
    **sock_kw: Any,
) -> tuple[bytes | str, FakeSocket, FakeFactory]:
    """Returns (response bytes | abort reason, the socket, the factory). Checks T20 (every socket closed) every time."""
    clock = clock or FakeClock()
    sock = FakeSocket(clock, chunks, **sock_kw)
    factory = FakeFactory(sock)
    transport = SocketTransport(EP, clock, factory)
    try:
        result: bytes | str = transport.post(PATH, body, timeout, deadline)
    except _Abort as abort:
        result = abort.reason
    assert factory.closed() == factory.calls  # T20
    return result, sock, factory


def test_constants_are_pinned() -> None:
    assert llm.CONNECT_TIMEOUT == 3.0
    assert llm.CALL_TIMEOUT == 30.0
    assert llm.MAX_STATUS_LINE == 256
    assert llm.MAX_HEADER_BYTES == 8192
    assert llm.MAX_HEADER_LINES == 32
    assert llm.MAX_RESPONSE == 4096
    assert llm.MAX_REQUEST == 131072


def test_ok_baseline() -> None:
    result, sock, factory = run()
    assert result == BODY
    assert factory.calls == 1


def test_failure_and_abort_types() -> None:
    reasons = ("net", "timeout", "http", "chunked", "size", "json", "schema", "internal")
    for reason in reasons:
        assert llm.Failure(reason).reason == reason
    with pytest.raises(ValueError):  # noqa: PT011
        llm.Failure("other")  # type: ignore[arg-type]
    assert issubclass(_Abort, Exception)
    assert _Abort("net").reason == "net"
    with pytest.raises(AttributeError):
        llm.Failure("net").reason = "http"  # type: ignore[misc]


# T1, T1b


@pytest.mark.parametrize(
    ("exc", "reason"),
    [
        (ConnectionRefusedError("x"), "net"),
        (OSError("x"), "net"),
        (TimeoutError("x"), "timeout"),
    ],
)
def test_t1_connect_errors(exc: BaseException, reason: str) -> None:
    result, sock, _ = run(fail={"connect": exc})
    assert result == reason
    assert sock.send_calls == 0


@pytest.mark.parametrize("phase", ["send", "recv"])
@pytest.mark.parametrize("exc", [ConnectionResetError("x"), BrokenPipeError("x"), InterruptedError("x")])
def test_t1b_errors_mid_exchange(phase: str, exc: BaseException) -> None:
    result, sock, _ = run(fail={phase: exc})
    assert result == "net"
    assert sock.closed == 1


# T2-T4, T5, T6, T6b, T7 (T7 lives in the wire tests), T8, T8b


def drip(data: bytes) -> list[bytes]:
    return split_every(data, 1)


@pytest.mark.parametrize("part", ["status", "header", "body"])
def test_t2_t3_t4_dripping_response_times_out(part: str) -> None:
    body = b"x" * 1000
    # a response whose status line / header block / body is delivered one byte per recv
    full = b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + body
    if part == "status":
        chunks = drip(full)
    elif part == "header":
        chunks = [b"HTTP/1.1 200 OK\r\n"] + drip(full[len(b"HTTP/1.1 200 OK\r\n") :])
    else:
        chunks = [full[: full.index(b"\r\n\r\n") + 4]] + drip(body)
    result, sock, _ = run(chunks, recv_cost=0.1, deadline=0.3)
    assert result == "timeout"
    assert sock.recv_calls <= 4
    for value, at in sock.timeouts:
        assert value is not None
        assert value <= 0.3 - at + 1e-9


def test_t5_send_phase_loops_over_partial_sends() -> None:
    result, sock, _ = run(send_limit=1, send_cost=0.1, deadline=0.35)
    assert result == "timeout"
    assert sock.send_calls <= 4
    assert sock.recv_calls == 0


def test_t5_partial_sends_assemble_the_whole_request() -> None:
    result, sock, _ = run(send_limit=7)
    assert result == BODY
    assert sock.sent.endswith(REQ)
    assert sock.send_calls > 10


def test_t6_one_deadline_over_all_phases() -> None:
    chunks = split_every(OK, len(OK) // 2 + 1)
    result, sock, _ = run(chunks, connect_cost=0.1, send_cost=0.1, recv_cost=0.2, deadline=0.35)
    assert result == "timeout"
    assert sock.recv_calls >= 1  # the answer phase is where it ran out


def test_t6b_settimeout_values_per_phase() -> None:
    _, sock, _ = run(timeout=10.0, deadline=100.0)
    assert sock.values()[0] == 3.0  # connect: CONNECT_TIMEOUT
    assert set(sock.values()[1:]) == {10.0}  # later phases: the smaller of timeout and the rest of the deadline
    _, sock, _ = run(timeout=100.0, deadline=2.0)
    assert sock.values()[0] == 2.0  # connect: the rest is below CONNECT_TIMEOUT
    assert set(sock.values()[1:]) == {2.0}


def test_t8_expired_deadline_opens_no_socket() -> None:
    clock = FakeClock(5.0)
    result, _, factory = run(clock=clock, deadline=5.0)
    assert result == "timeout"
    assert factory.calls == 0
    result, _, factory = run(clock=FakeClock(5.0), deadline=6.0, timeout=0.0)
    assert result == "timeout"
    assert factory.calls == 0


def test_t8b_rest_exactly_zero_is_a_timeout_never_settimeout_zero() -> None:
    result, sock, _ = run(connect_cost=0.5, deadline=0.5)
    assert result == "timeout"
    assert sock.send_calls == 0
    assert all(v is not None and v > 0 for v in sock.values())


# T9 sizes


def test_t9_declared_size_over_the_limit() -> None:
    head = b"HTTP/1.1 200 OK\r\nContent-Length: 100000000\r\n\r\n"
    result, sock, _ = run([head + b"x" * 5000])
    assert result == "size"
    assert sock.bytes_read <= len(head) + 5000
    result, sock, _ = run([http_response(b"x" * 4097)])
    assert result == "size"
    result, _, _ = run([http_response(b"x" * 4096)])
    assert result == b"x" * 4096


def test_t9_body_reads_stop_at_the_declared_length() -> None:
    body = b"y" * 4096
    result, sock, _ = run(split_every(http_response(body) + b"z" * 100_000, 1000))
    assert result == body
    assert sock.bytes_read <= 4096 + 1024 + 4096  # head + body + at most one read buffer of surplus


# T10 head limits and forms


def raw(*lines: bytes, body: bytes = b"hello") -> bytes:
    return b"\r\n".join(lines) + b"\r\n\r\n" + body


def with_status(*headers: bytes, status: bytes = b"HTTP/1.1 200 OK", body: bytes = b"hello") -> bytes:
    return raw(status, *headers, body=body)


T10_BAD = {
    "status 257": (raw(b"HTTP/1.1 200 " + b"A" * 244, b"Content-Length: 5"), "http"),  # 257 bytes
    "headers 8193": (with_status(b"X-Pad: " + b"a" * 8186, b"Content-Length: 5"), "http"),
    "33 header lines": (with_status(*[b"X-%d: a" % i for i in range(32)], b"Content-Length: 5"), "http"),
    "no colon": (with_status(b"Content-Length 5"), "http"),
    "NUL": (with_status(b"Content-Length: 5", b"X: a\x00b"), "http"),
    "continuation": (with_status(b"Content-Length: 5", b" folded"), "http"),
    "continuation tab": (with_status(b"Content-Length: 5", b"\tfolded"), "http"),
    "plus": (with_status(b"Content-Length: +5"), "http"),
    "letters": (with_status(b"Content-Length: 5a"), "http"),
    "minus": (with_status(b"Content-Length: -1"), "http"),
    "arabic digit": (with_status("Content-Length: ٥".encode()), "http"),
    "missing": (with_status(b"X: y"), "http"),
    "leading zero": (with_status(b"Content-Length: 05"), "http"),
    "empty value": (with_status(b"Content-Length:"), "http"),
    "bare LF": (b"HTTP/1.1 200 OK\nContent-Length: 5\n\nhello", "http"),
    "bare CR in value": (with_status(b"Content-Length: 5", b"X: a\rb"), "http"),
}


@pytest.mark.parametrize("name", list(T10_BAD))
def test_t10_malformed_head(name: str) -> None:
    data, reason = T10_BAD[name]
    result, _, _ = run([data])
    assert result == reason


def test_t10_the_boundaries_are_inclusive() -> None:
    status_256 = b"HTTP/1.1 200 " + b"A" * 243
    assert len(status_256) == 256
    result, _, _ = run([raw(status_256, b"Content-Length: 5")])
    assert result == b"hello"
    hdr = b"X-Pad: " + b"a" * (8192 - len(b"X-Pad: ") - 2 - len(b"Content-Length: 5"))
    block = b"\r\n".join([hdr, b"Content-Length: 5"])
    assert len(block) == 8192
    result, _, _ = run([raw(b"HTTP/1.1 200 OK", hdr, b"Content-Length: 5")])
    assert result == b"hello"
    lines = [b"X-%d: a" % i for i in range(31)] + [b"Content-Length: 5"]
    result, _, _ = run([with_status(*lines)])
    assert result == b"hello"


@pytest.mark.parametrize(
    "line",
    [
        b"Content-Length: 5",
        b"Content-Length:5",
        b"Content-Length:  \t5",
        b"Content-Length: 5 \t",
        b"Content-Length:\t5\t",
        b"CONTENT-LENGTH: 5",
        b"content-length: 5",
    ],
)
def test_t10_valid_forms(line: str) -> None:
    result, _, _ = run([with_status(line)])
    assert result == b"hello"


@pytest.mark.parametrize(
    "headers",
    [
        (b"Transfer-Encoding: chunked", b"Content-Length: 5"),
        (b"Content-Length: 5", b"Transfer-Encoding: chunked"),
        (b"Transfer-Encoding: chunked",),
        (b"transfer-encoding: Chunked",),
        (b"TRANSFER-ENCODING: identity",),
        (b"Transfer-Encoding: chunked;q=1",),
        (b"Transfer-Encoding: gzip, chunked", b"Content-Length: 5"),
        (b"Transfer-Encoding:", b"Content-Length: 5"),
    ],
)
def test_t10b_transfer_encoding_is_chunked(headers: tuple[bytes, ...]) -> None:
    result, _, _ = run([with_status(*headers)])
    assert result == "chunked"


@pytest.mark.parametrize(
    "headers",
    [
        (b"Content-Length: 5", b"content-length: 5"),
        (b"Content-Length: 5", b"Content-Length: 5"),
        (b"Content-Length: 5", b"CONTENT-LENGTH: 6"),
        (b"Content-Length : 5",),
        (b"Content-Length: 5", b"Content-Encoding: gzip"),
        (b"Content-Length: 5", b"Content-Encoding: identity"),
        (b"Content-Length: 5", b"content-encoding: GZIP"),
    ],
)
def test_t10b_other_refusals_are_http(headers: tuple[bytes, ...]) -> None:
    result, _, _ = run([with_status(*headers)])
    assert result == "http"


# T11 status


@pytest.mark.parametrize("status", [b"HTTP/1.1 200", b"HTTP/1.1 200 OK", b"HTTP/1.1 200 Fine thanks"])
def test_t11_ok_statuses(status: bytes) -> None:
    result, _, _ = run([with_status(b"Content-Length: 5", status=status)])
    assert result == b"hello"


@pytest.mark.parametrize(
    "status",
    [
        b"HTTP/1.0 200",
        b"HTTP/2 200",
        b"HTTP/1.1 2000",
        b"HTTP/1.1 20",
        b"http/1.1 200",
        b"HTTP/1.1  200",
        b"HTTP/1.1 200OK",
        b"HTTP/1.1 100",
        b"HTTP/1.1 204",
        b"HTTP/1.1 301",
        b"HTTP/1.1 302",
        b"HTTP/1.1 304",
        b"HTTP/1.1 400",
        b"HTTP/1.1 404",
        b"HTTP/1.1 429",
        b"HTTP/1.1 500",
        b"HTTP/1.1 503",
        b"",
        b"garbage",
    ],
)
def test_t11_other_statuses_are_http(status: bytes) -> None:
    result, _, factory = run([with_status(b"Content-Length: 5", b"Location: http://x", status=status)])
    assert result == "http"
    assert factory.calls == 1  # no redirect is followed


def test_t12_surplus_bytes_are_ignored() -> None:
    result, _, _ = run([with_status(b"Content-Length: 3", body=b"abcdefgh")])
    assert result == b"abc"


# T13 request bytes


def test_t13_request_bytes_exact() -> None:
    _, sock, _ = run()
    expected = (
        b"POST /api/chat HTTP/1.1\r\n"
        b"Host: 127.0.0.1:11434\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: %d\r\n"
        b"Connection: close\r\n"
        b"\r\n" % len(REQ)
    ) + REQ
    assert sock.sent == expected
    assert sock.connected_to == ("127.0.0.1", 11434)


def test_t13_oversized_request_never_connects() -> None:
    result, _, factory = run(body=b"x" * (llm.MAX_REQUEST + 1))
    assert result == "size"
    assert factory.calls == 0
    result, _, _ = run(body=b"x" * llm.MAX_REQUEST)
    assert result == BODY


def test_t13_bad_path_is_internal() -> None:
    clock = FakeClock()
    factory = FakeFactory(FakeSocket(clock, [OK]))
    transport = SocketTransport(EP, clock, factory)
    for path in ("api/chat", "/a b", "/a\r\nX: y", ""):
        with pytest.raises(_Abort) as info:
            transport.post(path, REQ, 30.0, 1000.0)
        assert info.value.reason == "internal"
    assert factory.calls == 0


# T14 proxies


def test_t14_proxy_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "http://203.0.113.9:3128")
    result, sock, factory = run()
    assert result == BODY
    assert factory.calls == 1
    assert sock.connected_to == ("127.0.0.1", 11434)


# T15 real raw sockets


def real_transport(port: int) -> SocketTransport:
    return SocketTransport(Endpoint("127.0.0.1", port))


def test_t15a_silent_server_times_out() -> None:
    server = RawServer("silent")
    try:
        started = time.monotonic()
        with pytest.raises(_Abort) as info:
            real_transport(server.port).post(PATH, REQ, 30.0, time.monotonic() + 0.3)
        assert info.value.reason == "timeout"
        assert time.monotonic() - started < 2.0
    finally:
        server.close()


def test_t15b_dripping_server_times_out_on_the_deadline() -> None:
    server = RawServer("drip")
    try:
        started = time.monotonic()
        with pytest.raises(_Abort) as info:
            real_transport(server.port).post(PATH, REQ, 30.0, time.monotonic() + 0.3)
        assert info.value.reason == "timeout"
        assert time.monotonic() - started < 2.0
    finally:
        server.close()


def test_t15c_valid_answer() -> None:
    server = RawServer("answer", OK)
    try:
        assert real_transport(server.port).post(PATH, REQ, 30.0, time.monotonic() + 5) == BODY
        assert server.connections == 1
    finally:
        server.close()


# T16 errors carry no text


def test_t16_no_text_in_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    leaked_text = "Zahnarzt local 7351"
    with caplog.at_level(logging.DEBUG):
        result, sock, _ = run(fail={"connect": OSError(leaked_text)})
        clock = FakeClock()
        transport = SocketTransport(EP, clock, FakeFactory(FakeSocket(clock, fail={"recv": OSError(leaked_text)})))
        with pytest.raises(_Abort) as info:
            transport.post(PATH, REQ, 30.0, 1000.0)
    assert result == "net"
    for text in (repr(info.value), str(info.value), repr(llm.Failure("net")), str(llm.Failure("net"))):
        assert "Zahnarzt" not in text
        assert "7351" not in text
    assert info.value.__cause__ is None
    assert caplog.records == []


# T17 BaseException escapes, T17b Exception becomes internal


class Boom(BaseException):  # noqa: N818
    pass


@pytest.mark.parametrize("phase", ["connect", "send", "recv", "close"])
@pytest.mark.parametrize("exc_type", [Boom, KeyboardInterrupt])
def test_t17_base_exceptions_escape(phase: str, exc_type: type[BaseException]) -> None:
    clock = FakeClock()
    sock = FakeSocket(clock, [OK], fail={phase: exc_type("x")})
    factory = FakeFactory(sock)
    with pytest.raises(exc_type):
        SocketTransport(EP, clock, factory).post(PATH, REQ, 30.0, 1000.0)
    assert sock.closed == 1


@pytest.mark.parametrize("phase", ["connect", "send", "recv", "close"])
@pytest.mark.parametrize("exc", [RuntimeError("x"), TypeError("x"), ValueError("x"), UnicodeError("x"), MemoryError()])
def test_t17b_unexpected_exceptions_are_internal(phase: str, exc: BaseException) -> None:
    result, sock, _ = run(fail={phase: exc})
    assert result == "internal"
    assert sock.closed == 1


def test_t17b_factory_failure_is_classified() -> None:
    def factory_os() -> Any:
        raise OSError("no fd")

    def factory_runtime() -> Any:
        raise RuntimeError("x")

    for factory, reason in ((factory_os, "net"), (factory_runtime, "internal")):
        with pytest.raises(_Abort) as info:
            SocketTransport(EP, FakeClock(), factory).post(PATH, REQ, 30.0, 1000.0)
        assert info.value.reason == reason


# T18 EOF in every phase


@pytest.mark.parametrize(
    "chunks",
    [
        [],
        [b"HTTP/1.1 2"],
        [b"HTTP/1.1 200 OK\r\n"],
        [b"HTTP/1.1 200 OK\r\nContent-Le"],
        [b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n"],
        [b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n"],
        [b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhel"],
    ],
)
def test_t18_eof_is_never_a_success(chunks: list[bytes]) -> None:
    result, _, _ = run(chunks)
    assert result == "http"


# T19 no progress


def test_t19_send_returning_zero_ends() -> None:
    result, sock, _ = run(send_zero=True)
    assert result == "net"
    assert sock.send_calls == 1


def test_t19_recv_returning_nothing_ends_with_a_stopped_clock() -> None:
    result, sock, _ = run([])
    assert result == "http"
    assert sock.recv_calls == 1


# T20 closing


def test_t20_close_oserror_changes_nothing() -> None:
    result, sock, _ = run(fail={"close": OSError("x")})
    assert result == BODY
    assert sock.closed == 1
    result, sock, _ = run(fail={"connect": ConnectionRefusedError(), "close": OSError("x")})
    assert result == "net"


# T21 any split


def test_t21_every_split_point_gives_the_same_result() -> None:
    for cut in range(1, len(OK)):
        result, _, _ = run([OK[:cut], OK[cut:]])
        assert result == BODY, cut
    for size in (1, 2, 3, 7):
        result, _, _ = run(split_every(OK, size))
        assert result == BODY, size


# T22 clock


def test_t22_default_clock_is_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    assert inspect.signature(SocketTransport).parameters["clock"].default is time.monotonic
    real = time.time()
    monkeypatch.setattr(time, "time", lambda: real + 3600)
    sock = FakeSocket(FakeClock(), [OK])
    transport = SocketTransport(EP, socket_factory=FakeFactory(sock))
    assert transport.post(PATH, REQ, 30.0, time.monotonic() + 5.0) == BODY


# H6: the transport accepts an Endpoint only


@pytest.mark.parametrize("bad", ["127.0.0.1:11434", ("127.0.0.1", 11434), None, b"127.0.0.1"])
def test_h6_transport_needs_an_endpoint(bad: object) -> None:
    factory = FakeFactory()
    with pytest.raises(TypeError):
        SocketTransport(bad, FakeClock(), factory)  # type: ignore[arg-type]
    assert factory.calls == 0
