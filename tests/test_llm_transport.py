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
    assert llm._READ_SIZE == 4096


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


def test_t15d_clean_close_before_any_byte_is_net() -> None:
    # 1d-3 (R-1d2-23): FIN with no response byte counts as `net`, the same as a reset (E8 covers the reset for real)
    server = RawServer("answer", b"")
    try:
        with pytest.raises(_Abort) as info:
            real_transport(server.port).post(PATH, REQ, 30.0, time.monotonic() + 5)
        assert info.value.reason == "net"
    finally:
        server.close()


def test_t15e_clean_close_after_some_response_bytes_is_http() -> None:
    # one byte is enough: the answer began and broke off, which is a bad answer, not a missing server
    server = RawServer("drain_answer", b"HTTP/1.1 200")
    try:
        with pytest.raises(_Abort) as info:
            real_transport(server.port).post(PATH, REQ, 30.0, time.monotonic() + 5)
        assert info.value.reason == "http"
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
        [b"H"],  # one byte is enough to make it a broken answer, not a missing server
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


def test_t18_eof_before_any_response_byte_is_net() -> None:
    # 1d-3: a connection that ends before the first response byte is a network failure, the same as a reset
    result, sock, _ = run([])
    assert result == "net"
    assert sock.recv_calls == 1


# T19 no progress


def test_t19_send_returning_zero_ends() -> None:
    result, sock, _ = run(send_zero=True)
    assert result == "net"
    assert sock.send_calls == 1


def test_t19_recv_returning_nothing_ends_with_a_stopped_clock() -> None:
    result, sock, _ = run([])
    assert result == "net"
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


# ---- r2: the head is read against one bound and checked once; EOF and no-progress end at once (no clock help)

MAX_HEAD = 256 + 2 + 8192 + 4  # status line, CRLF, header block, blank line: the longest valid head
STATUS_256 = b"HTTP/1.1 200 " + b"A" * 243


def test_the_head_bound_is_derived_from_the_two_limits() -> None:
    assert llm._MAX_HEAD == MAX_HEAD == 8454


@pytest.mark.parametrize(
    "stream",
    [
        pytest.param(b"A" * 30000, id="no CRLF at all"),
        pytest.param(b"HTTP/1.1 200 OK\r\n" + b"X: a\r\n" * 6000, id="headers without a blank line"),
        pytest.param(b"HTTP/1.1 200 " + b"A" * 30000, id="endless status line"),
    ],
)
def test_an_endless_head_stops_at_exactly_the_bound(stream: bytes) -> None:
    # one byte per read: the client must stop at the bound, not at the end of the data (a clock would also end it)
    result, sock, _ = run(split_every(stream), recv_cost=0.001)
    assert result == "http"
    assert sock.bytes_read == MAX_HEAD


def test_the_longest_valid_head_passes_even_when_it_arrives_byte_by_byte() -> None:
    hdr = b"X-Pad: " + b"a" * (8192 - len(b"X-Pad: ") - 2 - len(b"Content-Length: 5"))
    data = raw(STATUS_256, hdr, b"Content-Length: 5")
    assert data.index(b"\r\n\r\n") + 4 == MAX_HEAD
    for pieces in (split_every(data), split_every(data, 100), split_every(data, 4096), [data]):
        result, _, _ = run(pieces)
        assert result == b"hello"


@pytest.mark.parametrize("size", [1, 100, 4096])
def test_a_256_byte_status_line_in_several_chunks_is_accepted(size: int) -> None:
    result, _, _ = run(split_every(raw(STATUS_256, b"Content-Length: 5"), size))
    assert result == b"hello"


@pytest.mark.parametrize("size", [1, 100, 4096])
@pytest.mark.parametrize(
    "data",
    [
        raw(STATUS_256 + b"A", b"Content-Length: 5"),
        raw(b"HTTP/1.1 200 OK", b"X-Pad: " + b"a" * 8186, b"Content-Length: 5"),
    ],
    ids=["status 257", "headers 8193"],
)
def test_one_over_a_limit_is_http_however_it_arrives(data: bytes, size: int) -> None:
    result, _, _ = run(split_every(data, size))
    assert result == "http"


@pytest.mark.parametrize(
    "chunks",
    [
        [b"HTTP/1.1 200 OK\r\nContent-Length: 55"],  # the last byte is a digit
        [b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r"],
        [b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhel"],
    ],
)
def test_eof_ends_every_phase_as_http_not_as_a_timeout(chunks: list[bytes]) -> None:
    # recv_cost makes a loop that ignores EOF run into the deadline: that would be "timeout"
    result, sock, _ = run(chunks, recv_cost=1.0, timeout=5.0)
    assert result == "http"
    assert sock.recv_calls <= 3


def test_a_send_that_returns_zero_is_net_at_once_not_a_timeout() -> None:
    result, sock, _ = run(send_zero=True, send_cost=1.0, timeout=5.0)
    assert result == "net"
    assert sock.send_calls == 1


def test_a_tab_in_the_reason_phrase_is_accepted() -> None:
    result, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 O\tK")])
    assert result == b"hello"


@pytest.mark.parametrize("byte", [b"\x00", b"\x01", b"\x1f", b"\x7f", b"\x80", b"\xff"])
def test_control_and_eight_bit_bytes_in_the_status_line_or_a_header_are_http(byte: bytes) -> None:
    status, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 O" + byte + b"K")])
    header, _, _ = run([with_status(b"Content-Length: 5", b"X: a" + byte + b"b")])
    assert (status, header) == ("http", "http")


@pytest.mark.parametrize(
    "headers",
    [
        (b"Content-Length: 5", b"Foo"),  # a token and no colon
        (b"Content-Length: 5", b"Bad Name: x"),  # a space inside the name
        (b"Content-Length: 5", b": x"),  # an empty name
        (b"Transfer-Encoding : chunked", b"Content-Length: 5"),  # a space before the colon is not chunked, it is bad
        (b"Content-Length : 5",),
        (b"Content-Length: 5", b"Bad(Name): x"),
        # folded lines WITH a colon: a leading space or tab must never read as a header (smuggling shape)
        (b"Content-Length: 5", b" X: y"),
        (b"Content-Length: 5", b"\tX: y"),
        (b"Content-Length: 5", b"\tTransfer-Encoding: chunked"),
        (b"Content-Length: 5", b" Transfer-Encoding: chunked"),
        (b"Content-Length: 5", b" Content-Length: 5"),
        (b" Content-Length: 5",),
        (b"\tContent-Length: 5",),
    ],
)
def test_a_malformed_header_line_is_http(headers: tuple[bytes, ...]) -> None:
    result, _, _ = run([with_status(*headers)])
    assert result == "http"


def test_content_length_zero_is_an_empty_body() -> None:
    result, _, _ = run([with_status(b"Content-Length: 0", body=b"")])
    assert result == b""


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (b"4096", None),
        (b"4097", "size"),
        (b"999999999", "size"),  # nine digits: still a number
        (b"1000000000", "http"),  # ten digits: not worth parsing
        (b"9" * 5000, "http"),  # more digits than int() converts: must not become "internal"
    ],
)
def test_content_length_digit_limits(value: bytes, reason: str | None) -> None:
    body = b"x" * 4096 if reason is None else b""
    result, _, _ = run([with_status(b"Content-Length: " + value, body=body)])
    assert result == (body if reason is None else reason)


@pytest.mark.parametrize("bad", [bytearray(b"{}"), memoryview(b"{}"), "{}", None])
def test_a_body_that_is_not_bytes_is_internal_and_nothing_is_sent(bad: object) -> None:
    sock = FakeSocket(FakeClock(), [OK])
    factory = FakeFactory(sock)
    transport = SocketTransport(EP, FakeClock(), factory)
    with pytest.raises(_Abort) as caught:
        transport.post(PATH, bad, 30.0, 1000.0)  # type: ignore[arg-type]
    assert caught.value.reason == "internal"
    assert factory.calls == 0
    assert sock.sent == b""


# ---- r3: the whole head reading, one row per check (inventory: moss-1d1/head-inventory.md)


@pytest.mark.parametrize("size", [None, 1])
@pytest.mark.parametrize("tail", [b"", OK], ids=["only the blank line", "a valid answer behind it"])
def test_a_head_that_begins_with_the_blank_line_is_http_at_once(tail: bytes, size: int | None) -> None:
    data = b"\r\n\r\n" + tail
    clock = FakeClock()
    sock = FakeSocket(clock, split_every(data, size) if size else [data], recv_cost=1.0)
    transport = SocketTransport(EP, clock, FakeFactory(sock))
    with pytest.raises(_Abort) as caught:
        transport.post(PATH, REQ, 30.0, 1000.0)
    assert caught.value.reason == "http"
    # the terminator is found at index 0 as soon as its fourth byte is in: the client reads no further
    assert sock.recv_calls == (4 if size else 1)
    assert clock.now == sock.recv_calls  # and the clock never gets near a deadline


def test_the_reads_ask_for_the_read_size_and_then_for_exactly_the_rest() -> None:
    body = b"x" * 4096
    head = b"HTTP/1.1 200 OK\r\nContent-Length: 4096\r\n\r\n"
    result, sock, _ = run([head, body])
    assert result == body
    assert sock.recv_sizes == [4096, 4096]
    result, sock, _ = run([head + b"x", body[1:]])
    assert result == body
    assert sock.recv_sizes == [4096, 4095]
    result, sock, _ = run([http_response(b"abcdefghij")[:-7], b"defghij"])
    assert result == b"abcdefghij"
    assert sock.recv_sizes == [4096, 7]


_NAME_CHARS = "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


def test_every_token_character_is_allowed_in_a_header_name() -> None:
    assert len(_NAME_CHARS) == 77
    for c in _NAME_CHARS:
        result, _, _ = run([with_status(b"Content-Length: 5", ("A" + c + "b: x").encode())])
        assert result == b"hello", repr(c)


def test_every_other_byte_is_refused_inside_a_header_name() -> None:
    # the colon ends the name, so it can never be inside one
    wrong = [b for b in range(256) if chr(b) not in _NAME_CHARS and b != ord(":")]
    assert len(wrong) == 256 - 77 - 1
    for b in wrong:
        result, _, _ = run([with_status(b"Content-Length: 5", b"A" + bytes([b]) + b"b: x")])
        assert result == "http", b


def test_every_printable_byte_is_allowed_in_the_status_line_and_in_a_header_value() -> None:
    for b in range(0x20, 0x7F):
        c = bytes([b])
        status, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 O" + c + b"K")])
        header, _, _ = run([with_status(b"Content-Length: 5", b"X-V: a" + c + b"b")])
        assert (status, header) == (b"hello", b"hello"), b
    for tab in (b"\t",):
        status, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 O" + tab + b"K")])
        header, _, _ = run([with_status(b"Content-Length: 5", b"X-V: a" + tab + b"b")])
        assert (status, header) == (b"hello", b"hello")


def test_every_other_byte_is_refused_in_the_status_line_and_in_a_header_value() -> None:
    wrong = [b for b in range(256) if not (0x20 <= b <= 0x7E or b == 0x09)]
    assert len(wrong) == 256 - 95 - 1
    for b in wrong:
        c = bytes([b])
        status, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 O" + c + b"K")])
        header, _, _ = run([with_status(b"Content-Length: 5", b"X-V: a" + c + b"b")])
        assert (status, header) == ("http", "http"), b


def test_every_digit_is_allowed_in_the_content_length() -> None:
    for text in ("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "4096"):
        body = b"x" * int(text)
        result, _, _ = run([with_status(b"Content-Length: " + text.encode(), body=body)])
        assert result == body, text


def test_no_other_byte_is_a_digit_in_the_content_length() -> None:
    body = b"x" * 55
    for b in [0x09, *range(0x20, 0x7F)]:
        if chr(b).isdigit():
            continue
        value = b"5" + bytes([b]) + b"5"
        result, _, _ = run([with_status(b"Content-Length: " + value, body=body)])
        assert result == "http", b


@pytest.mark.parametrize(
    "status",
    [
        b"HTTP/1.1 200OK",
        b"HTTP/1.1 2000",
        b"HTTP/1.1  200",
        b"HTTP/1.1 200\t",
        b"HTTP/1.1\t200 OK",
        b"HTTP/1.0 200 OK",
        b"HTTP/1.2 200 OK",
        b"http/1.1 200 OK",
        b" HTTP/1.1 200 OK",
        b"HTTP/1.1 201 OK",
        b"HTTP/1.1 100 OK",
        b"HTTP/1.1 20 OK",
        b"HTTP/1.1",
        b"",
    ],
)
def test_the_status_line_must_be_exactly_the_one_form(status: bytes) -> None:
    result, _, _ = run([with_status(b"Content-Length: 5", status=status)])
    assert result == "http"


def test_a_status_only_head_without_a_blank_line_after_it_is_http() -> None:
    result, _, _ = run([b"HTTP/1.1 200 OK\r\n\r\nhello"])  # no Content-Length at all
    assert result == "http"
    result, _, _ = run([b"HTTP/1.1 200 OK\r\n\r\n"])
    assert result == "http"


def test_the_header_line_count_is_32_and_the_block_is_8192_bytes() -> None:
    ok_lines = [b"X-%d: a" % i for i in range(31)] + [b"Content-Length: 5"]
    assert run([with_status(*ok_lines)])[0] == b"hello"
    assert run([with_status(*ok_lines[:-1], b"X-31: a", b"Content-Length: 5")])[0] == "http"
    pad = b"X-Pad: " + b"a" * (8192 - len(b"X-Pad: ") - 2 - len(b"Content-Length: 5"))
    assert run([with_status(pad, b"Content-Length: 5")])[0] == b"hello"
    assert run([with_status(pad + b"a", b"Content-Length: 5")])[0] == "http"


def test_a_send_that_reports_a_negative_count_is_net() -> None:
    result, sock, _ = run(send_result=-1, send_cost=1.0, timeout=5.0)
    assert result == "net"
    assert sock.send_calls == 1


def test_the_first_blank_line_ends_the_head_even_when_the_body_holds_another() -> None:
    body = b"he\r\n\r\nllo"
    result, _, _ = run([with_status(b"Content-Length: 9", body=body)])
    assert result == body


def test_an_endless_head_in_full_reads_stops_after_the_read_that_passes_the_bound() -> None:
    result, sock, _ = run(split_every(b"A" * 40000, 4096))
    assert result == "http"
    assert sock.bytes_read == 3 * 4096  # 4096, 8192 (below 8454), 12288 (past it)


@pytest.mark.parametrize("last", [b"\x00", b"\x01", b"\x0b", b"\x7f", b"\x80", b"\xff", b"\r", b"\n"])
def test_a_bad_last_byte_of_the_status_line_or_of_a_header_line_is_http(last: bytes) -> None:
    status, _, _ = run([with_status(b"Content-Length: 5", status=b"HTTP/1.1 200 OK" + last)])
    header, _, _ = run([with_status(b"Content-Length: 5", b"X-V: ok" + last)])
    value, _, _ = run([with_status(b"Content-Length: 5", b"X-V:" + last)])
    assert (status, header, value) == ("http", "http", "http")


def test_a_bare_line_feed_inside_the_header_block_is_http_not_two_headers() -> None:
    assert run([with_status(b"Content-Length: 5", b"X: a\nY: b")])[0] == "http"
    assert run([with_status(b"X: a\nContent-Length: 5")])[0] == "http"


def test_headers_with_names_close_to_the_special_ones_are_ignored() -> None:
    for extra in (
        b"Content-Type: application/json",
        b"Date: Mon, 01 Jan 2001 00:00:00 GMT",
        b"Transfer: x",
        b"Transfer-Encodings: x",
        b"Transfer-Encodin: x",
        b"Content-Enc: x",
        b"Content-Encodings: x",
        b"Content-Encodin: x",
        b"Content-Lengths: 7",
        b"Content-Lengt: 7",
        b"X-Content-Length: 7",
        b"X-Transfer-Encoding: chunked",
        b"X-Content-Encoding: gzip",
    ):
        assert run([with_status(extra, b"Content-Length: 5")])[0] == b"hello", extra
        assert run([with_status(b"Content-Length: 5", extra)])[0] == b"hello", extra


def test_a_header_name_with_every_token_character_is_allowed() -> None:
    name = _NAME_CHARS.encode()
    assert run([with_status(b"Content-Length: 5", name + b": x")])[0] == b"hello"


@pytest.mark.parametrize("value", [b":5", b"5:", b": 5", b"5 :", b"+5", b"5.0", b"0x5", b"5e0"])
def test_a_content_length_value_that_is_not_plain_digits_is_http(value: bytes) -> None:
    assert run([with_status(b"Content-Length: " + value)])[0] == "http"


# ---- r4: the order of the checks must not matter. Every byte at every position of a head: never "internal".

HEAD_BYTES_PINNED = frozenset(range(0x20, 0x7F)) | {0x09}
CORPUS_MESSAGE = b"HTTP/1.1 200 OK\r\nX-Name: some value\r\nContent-Length: 5\r\n\r\nhello"
CORPUS_HEAD_LEN = CORPUS_MESSAGE.index(b"\r\n\r\n") + 4
CORPUS_REASONS = {"http", "size", "chunked"}  # a verdict about the reply; never net, timeout, json, schema, internal
# bytes that may be replaced by anything allowed without changing the verdict: the reason phrase and the X-Name value
CORPUS_FREE = set(range(CORPUS_MESSAGE.index(b"OK"), CORPUS_MESSAGE.index(b"OK") + 2)) | set(
    range(CORPUS_MESSAGE.index(b"some"), CORPUS_MESSAGE.index(b"some") + len(b"some value"))
)


def test_the_head_bytes_are_printable_ascii_and_tab() -> None:
    assert llm._HEAD_BYTES == HEAD_BYTES_PINNED
    assert llm._printable(bytes(sorted(HEAD_BYTES_PINNED)))
    assert not llm._printable(b"a\x00b")


def test_every_byte_at_every_position_of_the_head_gives_a_verdict_never_an_exception() -> None:
    cases = 0
    for position in range(CORPUS_HEAD_LEN):
        for value in range(256):
            if value == CORPUS_MESSAGE[position]:
                continue
            data = CORPUS_MESSAGE[:position] + bytes([value]) + CORPUS_MESSAGE[position + 1 :]
            result, _, _ = run([data])
            cases += 1
            where = (position, value)
            assert isinstance(result, bytes) or result in CORPUS_REASONS, where
            if value not in llm._HEAD_BYTES:
                assert result == "http", where
            elif position in CORPUS_FREE:
                assert result == b"hello", where
    assert cases == CORPUS_HEAD_LEN * 255


def test_the_corpus_reaches_both_outcomes_for_the_bytes_it_allows() -> None:
    # null control of the corpus itself: an allowed byte on the Content-Length digit changes the verdict, so the
    # loop above is not green by never reaching the parser
    digit = CORPUS_MESSAGE.index(b"Length: 5") + len(b"Length: ")
    ok = CORPUS_MESSAGE[:digit] + b"5" + CORPUS_MESSAGE[digit + 1 :]
    bad = CORPUS_MESSAGE[:digit] + b"x" + CORPUS_MESSAGE[digit + 1 :]
    assert run([ok])[0] == b"hello"
    assert run([bad])[0] == "http"
