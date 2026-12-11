"""LLM adapter: the only network point of moss towards the language model (Ollama in the home network).

Part 1d-1. Nothing in the entry path calls this module (scan S3); part 1d-2 wires it. The adapter only reads:
it takes one message and returns a strictly checked reading or a failure, and never writes anywhere.
"""

import ipaddress
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, Protocol

CONNECT_TIMEOUT: Final = 3.0
CALL_TIMEOUT: Final = 30.0  # upper bound per call, above the measured cold start; the caller limits it with a deadline
MAX_STATUS_LINE: Final = 256
MAX_HEADER_BYTES: Final = 8192
MAX_HEADER_LINES: Final = 32
MAX_RESPONSE: Final = 4096  # a valid answer stays below 2048 bytes (Content-Length); the rest is reserve
MAX_REQUEST: Final = 131072
_READ_SIZE: Final = 4096

ALLOWED_NETS: Final = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
DEFAULT_PORT: Final = 11434
CONFIG_ERROR_MESSAGE: Final = "invalid LLM endpoint: only a private IPv4 literal with a port is allowed"


class LlmConfigError(ValueError):
    """The endpoint or the configuration is not allowed. The message never carries the input value."""

    def __init__(self) -> None:
        super().__init__(CONFIG_ERROR_MESSAGE)


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int

    def __post_init__(self) -> None:
        host, port = self.host, self.port
        if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
            raise LlmConfigError
        try:
            addr = ipaddress.IPv4Address(host)
        except ValueError:
            raise LlmConfigError from None
        if str(addr) != host or not any(addr in net for net in ALLOWED_NETS):
            raise LlmConfigError


_DIGITS: Final = frozenset("0123456789")


def parse_url(value: str) -> Endpoint:
    """`http://IPv4[:port][/]` and nothing else. Default port 11434."""
    if not isinstance(value, str) or not value.startswith("http://"):
        raise LlmConfigError
    rest = value[len("http://") :]
    if rest.endswith("/"):
        rest = rest[:-1]
    host, separator, port_text = rest.partition(":")
    if not separator:
        return Endpoint(host, DEFAULT_PORT)
    if not 1 <= len(port_text) <= 5 or not set(port_text) <= _DIGITS or port_text != str(int(port_text)):
        raise LlmConfigError
    return Endpoint(host, int(port_text))


Reason = Literal["net", "timeout", "http", "chunked", "size", "json", "schema", "internal"]
REASONS: Final = ("net", "timeout", "http", "chunked", "size", "json", "schema", "internal")


@dataclass(frozen=True)
class Failure:
    """A failed call, as a value (never raised). Carries a reason and no text."""

    reason: Reason

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown failure reason")


class _Abort(Exception):  # noqa: N818 - internal control flow of the transport, not a public error
    """The only thing `Transport.post` raises. `OllamaLlm.read` turns it into a `Failure`."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason = reason


class Transport(Protocol):
    def post(self, path: str, body: bytes, timeout: float, deadline: float) -> bytes: ...


_TOKEN: Final = frozenset("!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_PATH_CHARS: Final = frozenset("/_.-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _new_socket() -> socket.socket:
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def _close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        return


def _printable(data: bytes, *, allow_tab: bool) -> bool:
    return all(0x20 <= b <= 0x7E or (allow_tab and b == 0x09) for b in data)


class SocketTransport:
    """One POST over a plain socket to a private IPv4 endpoint. Narrow HTTP/1.1: one request, `Connection: close`,
    status 200, `Content-Length` only. One absolute deadline covers connect, send and receive."""

    def __init__(
        self,
        endpoint: Endpoint,
        clock: Callable[[], float] = time.monotonic,
        socket_factory: Callable[[], socket.socket] | None = None,
    ) -> None:
        if not isinstance(endpoint, Endpoint):
            raise TypeError("endpoint must be an Endpoint")
        self._endpoint = endpoint
        self._clock = clock
        self._factory = _new_socket if socket_factory is None else socket_factory

    def post(self, path: str, body: bytes, timeout: float, deadline: float) -> bytes:
        if not isinstance(path, str) or not path.startswith("/") or not set(path) <= _PATH_CHARS:
            raise _Abort("internal")
        if not isinstance(body, bytes):
            raise _Abort("internal")
        if len(body) > MAX_REQUEST:
            raise _Abort("size")
        now = self._clock()
        limit = min(deadline, now + timeout)
        if limit - now <= 0:
            raise _Abort("timeout")
        try:
            sock = self._factory()
            try:
                return self._exchange(sock, path, body, limit)
            finally:
                _close(sock)
        except _Abort:
            raise
        except TimeoutError:
            raise _Abort("timeout") from None
        except OSError:
            raise _Abort("net") from None
        except Exception:
            raise _Abort("internal") from None

    def _arm(self, sock: socket.socket, limit: float, cap: float | None = None) -> None:
        rest = limit - self._clock()
        if rest <= 0:
            raise _Abort("timeout")
        sock.settimeout(rest if cap is None else min(cap, rest))

    def _exchange(self, sock: socket.socket, path: str, body: bytes, limit: float) -> bytes:
        host, port = self._endpoint.host, self._endpoint.port
        self._arm(sock, limit, CONNECT_TIMEOUT)
        sock.connect((host, port))
        head = (
            f"POST {path} HTTP/1.1\r\nHost: {host}:{port}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        request = head + body
        sent = 0
        while sent < len(request):
            self._arm(sock, limit)
            count = sock.send(request[sent:])
            if count <= 0:
                raise _Abort("net")
            sent += count
        buffer = b""
        while True:
            end = buffer.find(b"\r\n\r\n")
            if end >= 0:
                break
            first = buffer.find(b"\r\n")
            if (len(buffer) if first < 0 else first) > MAX_STATUS_LINE:
                raise _Abort("http")
            if len(buffer) > MAX_STATUS_LINE + 2 + MAX_HEADER_BYTES + 4:
                raise _Abort("http")
            self._arm(sock, limit)
            chunk = sock.recv(_READ_SIZE)
            if not chunk:
                raise _Abort("http")
            buffer += chunk
        length = self._content_length(buffer[:end])
        received = buffer[end + 4 :]
        while len(received) < length:
            self._arm(sock, limit)
            chunk = sock.recv(min(length - len(received), _READ_SIZE))
            if not chunk:
                raise _Abort("http")
            received += chunk
        return received[:length]

    @staticmethod
    def _content_length(head: bytes) -> int:
        """Checks the status line and every header; returns the one `Content-Length`."""
        first = head.find(b"\r\n")
        status, block = (head, b"") if first < 0 else (head[:first], head[first + 2 :])
        if len(status) > MAX_STATUS_LINE or len(block) > MAX_HEADER_BYTES:
            raise _Abort("http")
        if not (status == b"HTTP/1.1 200" or status.startswith(b"HTTP/1.1 200 ")) or not _printable(
            status, allow_tab=True
        ):
            raise _Abort("http")
        lines = block.split(b"\r\n") if block else []
        if len(lines) > MAX_HEADER_LINES:
            raise _Abort("http")
        lengths: list[str] = []
        transfer_encoding = content_encoding = False
        for line in lines:
            if not line or line[:1] in (b" ", b"\t") or not _printable(line, allow_tab=True):
                raise _Abort("http")
            name, colon, value = line.partition(b":")
            text = name.decode("ascii")
            if not colon or not text or not set(text) <= _TOKEN:
                raise _Abort("http")
            key = text.lower()
            if key == "transfer-encoding":
                transfer_encoding = True
            elif key == "content-encoding":
                content_encoding = True
            elif key == "content-length":
                lengths.append(value.strip(b" \t").decode("ascii"))
        if transfer_encoding:
            raise _Abort("chunked")
        if content_encoding or len(lengths) != 1:
            raise _Abort("http")
        text = lengths[0]
        if not text or not set(text) <= _DIGITS or (len(text) > 1 and text[0] == "0") or len(text) > 9:
            raise _Abort("http")
        if int(text) > MAX_RESPONSE:
            raise _Abort("size")
        return int(text)
