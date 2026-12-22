"""The HTTPS transport to the Claude API (part V2a). Nothing calls it yet: the one public door comes with part V2b.

Only the standard library. The host is a constant, the certificate is verified, no environment variable chooses an
address, a proxy or a certificate file, and a redirect is never followed. One absolute deadline covers a call with its
one retry. What comes back is an `Answer` or a `Failed` with a fixed word; texts, messages of the API, request ids and
the key are in no `repr`, no exception and no counter. Nothing is done at import.
"""

import contextlib
import http.client
import json
import math
import os
import re
import ssl
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from moss.leakcheck import ConfigError, _read_env_file
from moss.llm import _Abort, _strict_loads

HOST: Final = "api.anthropic.com"
PORT: Final = 443
PATH: Final = "/v1/messages"
API_VERSION: Final = "2026-10-21"
MODEL: Final = "claude-sonnet-5-6"
INFERENCE_GEO: Final = "us"  # owner decision 2026-12-22: the model runs in the US only
MAX_TOTAL: Final = 30.0  # seconds for a call with its retry; the loop of moss waits no longer than this
RETRY_WAIT: Final = 0.5  # seconds before the retry, if the server names no time
RETRY_STATUS: Final = (429, 500, 504, 529)
MAX_RESPONSE: Final = 1024 * 1024  # 16,000 tokens fit with room: 65 bytes per token
MAX_ERROR: Final = 4096
KEY_NAME: Final = "MOSS_CLAUDE_KEY"
KEY_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{20,200}")
STOP_REASONS: Final = (
    "end_turn",
    "max_tokens",
    "stop_sequence",
    "tool_use",
    "pause_turn",
    "refusal",
    "model_context_window_exceeded",
    "schema_enforcement_failed",
)
# A spend limit the owner set answers 400 and has no error code, only these two fixed beginnings; the cap of the
# usage tier answers 429 with the code (reference: rate limits).
LIMIT_MESSAGES: Final = (
    "You have reached your specified API usage limits",
    "You have reached your specified workspace API usage limits",
)
LIMIT_CODE: Final = "enforced_spend_limit_reached"
_READ_SIZE: Final = 4096
_COUNT_MAX: Final = 10**9
_SHUT_RDWR: Final = 2  # `socket.SHUT_RDWR`; this file does not import `socket`
_CERT_ENV: Final = ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE")  # the last one would write the session keys

Reason = Literal[
    "net", "timeout", "http", "size", "answer", "schema", "refusal", "length", "auth", "cert", "budget", "internal"
]
REASONS: Final = (
    "net",
    "timeout",
    "http",
    "size",
    "answer",
    "schema",
    "refusal",
    "length",
    "auth",
    "cert",
    "budget",
    "internal",
)

ConnectionFactory = Callable[[str, int, ssl.SSLContext, float], Any]


@dataclass(frozen=True)
class Answer:
    """The one text of a finished answer. The text is not in the `repr`."""

    text: str = field(repr=False)
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Failed:
    """A call without an answer, as a value (never raised). `auth` and `cert` stay until the next start."""

    reason: Reason

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown reason")


class KeyRefusedError(ValueError):
    """The key or its file is not acceptable. The message never carries a value or a path."""

    def __init__(self) -> None:
        super().__init__("key refused")


class _Stop(Exception):  # noqa: N818 - internal control flow, never leaves `send`
    """One attempt failed. `wait` is the time before a retry; None forbids it."""

    def __init__(self, reason: Reason, wait: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.wait = wait


def _read_key(path: str) -> str:
    """The key from its own file, one line `MOSS_CLAUDE_KEY=...`, under the file rules of `leakcheck`."""
    try:
        values = _read_env_file(path)
    except ConfigError, ValueError:
        values = {}
    key = values.get(KEY_NAME, "")
    if set(values) != {KEY_NAME} or KEY_PATTERN.fullmatch(key) is None:
        raise KeyRefusedError
    return key


def _request_body(system: str, text: str, schema: Mapping[str, object], *, effort: str, max_tokens: int) -> bytes:
    """The finished request. No `thinking` (always on), no `temperature`, no tools, no fallback model."""
    payload = {
        "model": MODEL,
        "max_tokens": max_tokens,
        "inference_geo": INFERENCE_GEO,
        "system": system,
        "messages": [{"role": "user", "content": text}],
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    }
    try:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("text is not valid Unicode") from None


def _https(host: str, port: int, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
    return http.client.HTTPSConnection(host, port, timeout=timeout, context=context)


@contextlib.contextmanager
def _without_cert_env() -> Iterator[None]:
    """The certificate variables are off while the context is made (OpenSSL reads them there), then back."""
    saved = {name: os.environ.pop(name) for name in _CERT_ENV if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def _count(value: object) -> int:
    return value if type(value) is int and 0 <= value <= _COUNT_MAX else 0


def _retry_wait(response: Any) -> float | None:
    """Seconds before a retry of this answer, None if the server forbids one or names no usable time."""
    if (response.getheader("x-should-retry") or "true").strip().lower() != "true":
        return None
    after = response.getheader("Retry-After")
    if after is None:
        return RETRY_WAIT
    return float(after) if re.fullmatch(r"[0-9]{1,4}", after) else None


def _limit_reached(raw: bytes) -> bool:
    """Does this error say that a spend limit is reached? The text is only compared, never kept."""
    try:
        parsed = _strict_loads(raw)
    except _Abort:
        return False
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if not isinstance(error, dict):
        return False
    details, text = error.get("details"), error.get("message")
    if isinstance(details, dict) and details.get("error_code") == LIMIT_CODE:
        return True
    return isinstance(text, str) and text.startswith(LIMIT_MESSAGES)


class _Watchdog:
    """One timer for one attempt: at the deadline it shuts the raw socket down, so a blocked `recv` returns at once.

    Per-read socket timeouts cannot bound a call through `http.client` (a dripped chunk-size line, a socket it drops
    after the headers). The timer is the bound; `fired` tells the caller that the time was up, whatever came back.
    """

    def __init__(self, conn: Any, delay: float) -> None:
        self.fired = False
        self._conn = conn
        self._sock: Any = None
        self._lock = threading.Lock()
        self._timer = threading.Timer(delay, self._fire)
        self._timer.name = "claude-watchdog"
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def attach(self, sock: Any) -> None:
        with self._lock:
            self._sock = sock
            late = self.fired
        if late:
            self._kill(sock)

    def _fire(self) -> None:
        with self._lock:
            self.fired = True
            sock = self._sock if self._sock is not None else getattr(self._conn, "sock", None)
        self._kill(sock)

    @staticmethod
    def _kill(sock: Any) -> None:
        if sock is None:
            return
        with contextlib.suppress(OSError):
            sock.shutdown(_SHUT_RDWR)
        with contextlib.suppress(OSError):
            sock.close()

    def stop(self) -> None:
        self._timer.cancel()
        self._timer.join()


class _Transport:
    """Sends finished bytes to the Messages API: at most two identical requests per call, no stream."""

    def __init__(
        self,
        key: str,
        *,
        connection_factory: ConnectionFactory = _https,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(key, str) or KEY_PATTERN.fullmatch(key) is None:
            raise KeyRefusedError
        self._factory = connection_factory
        self._clock = clock
        self._sleep = sleep
        self._headers = lambda: {  # the key lives in this closure: not in `repr`, `str` or `vars`
            "content-type": "application/json",
            "accept": "application/json",
            "accept-encoding": "identity",
            "anthropic-version": API_VERSION,
            "x-api-key": key,
        }
        self._off: Reason | None = None
        self._calls = 0
        self._requests = 0
        self._input = 0
        self._output = 0
        self._results: dict[str, int] = {}
        self._stops: dict[str, int] = {}
        self._statuses: dict[int, int] = {}

    def __repr__(self) -> str:
        return "_Transport()"

    def stats(self) -> dict[str, Any]:
        """Only numbers under fixed words and HTTP statuses."""
        return {
            "calls": self._calls,
            "requests": self._requests,
            "input_tokens": self._input,
            "output_tokens": self._output,
            "results": dict(self._results),
            "stop_reasons": dict(self._stops),
            "statuses": dict(self._statuses),
        }

    def send(self, body: bytes, deadline: float) -> Answer | Failed:
        """One call. `deadline` is a time of the clock and covers the retry. Never raises an `Exception`."""
        self._calls += 1
        result = self._send(body, deadline)
        word = result.reason if isinstance(result, Failed) else "ok"
        self._results[word] = self._results.get(word, 0) + 1
        return result

    def _send(self, body: bytes, deadline: float) -> Answer | Failed:
        if self._off is not None:
            return Failed(self._off)
        if type(body) is not bytes or not math.isfinite(deadline):  # a caller bug: no connection
            return Failed("internal")
        limit = min(deadline, self._clock() + MAX_TOTAL)
        try:
            return self._attempt(body, limit)
        except _Stop as stop:
            reason, wait = stop.reason, stop.wait
        if wait is None or self._clock() + wait >= limit:
            return Failed(reason)
        self._sleep(wait)
        try:
            return self._attempt(body, limit)
        except _Stop as stop:
            return Failed(stop.reason)

    def _attempt(self, body: bytes, limit: float) -> Answer:
        """One request. Raises `_Stop` and no other `Exception`."""
        try:
            return self._exchange(body, limit)
        except _Stop:
            raise
        except _Abort:
            raise _Stop("answer") from None
        except TimeoutError:
            raise _Stop("timeout") from None
        except ssl.SSLCertVerificationError:
            self._off = "cert"
            raise _Stop("cert") from None
        except OSError, http.client.IncompleteRead:
            raise _Stop("net", RETRY_WAIT) from None
        except http.client.HTTPException:
            raise _Stop("http") from None
        except Exception:
            raise _Stop("internal") from None

    def _rest(self, limit: float) -> float:
        rest = limit - self._clock()
        if rest <= 0:
            raise _Stop("timeout")
        return rest

    def _exchange(self, body: bytes, limit: float) -> Answer:
        self._rest(limit)
        with _without_cert_env():
            context = ssl.create_default_context()
        conn = self._factory(HOST, PORT, context, self._rest(limit))
        watch = _Watchdog(conn, self._rest(limit))
        watch.start()  # from here on the whole exchange ends at `limit`, whatever the peer does
        try:
            try:
                conn.set_debuglevel(0)
                connect = getattr(conn, "connect", None)
                if connect is not None:  # the raw socket is known from here on, even if `http.client` drops its own
                    connect()
                    watch.attach(getattr(conn, "sock", None))
                self._requests += 1
                conn.request("POST", PATH, body=body, headers=self._headers())
                response = conn.getresponse()
                self._statuses[response.status] = self._statuses.get(response.status, 0) + 1
                if response.status != 200:
                    raise self._refused(response, limit)
                raw = self._body(response, limit)
            except Exception:
                if watch.fired:  # the socket was shut down under the call: whatever it raised, the time was up
                    raise _Stop("timeout") from None
                raise
            if watch.fired:
                raise _Stop("timeout")
        finally:
            watch.stop()
            with contextlib.suppress(Exception):
                conn.close()
        return self._answer(raw, _retry_wait(response))

    def _refused(self, response: Any, limit: float) -> _Stop:
        """What an answer other than 200 means. Its text is read only to find a reached spend limit."""
        status = response.status
        if status in (401, 403):
            self._off = "auth"
            return _Stop("auth")
        if status == 402:
            return _Stop("budget")
        if status in (400, 429):
            raw = b""
            with contextlib.suppress(OSError, http.client.HTTPException):
                raw = self._take(response, MAX_ERROR, limit)
            if _limit_reached(raw):
                return _Stop("budget")
        if status not in RETRY_STATUS or (status == 429 and response.getheader("Retry-After") is None):
            return _Stop("http")
        return _Stop("http", _retry_wait(response))

    def _take(self, response: Any, most: int, limit: float) -> bytes:
        """At most `most` bytes of the body."""
        data = bytearray()
        while len(data) < most:
            self._rest(limit)  # on every turn, with or without a socket
            chunk = response.read1(min(_READ_SIZE, most - len(data)))  # one `recv`; the watchdog ends one that blocks
            if not chunk:
                break
            data += chunk
        return bytes(data)

    def _body(self, response: Any, limit: float) -> bytes:
        if response.getheader("Content-Encoding") is not None:
            raise _Stop("http")
        length = response.getheader("Content-Length")
        if length is not None and (re.fullmatch(r"[0-9]{1,9}", length) is None or int(length) > MAX_RESPONSE):
            raise _Stop("size")
        raw = self._take(response, MAX_RESPONSE + 1, limit)
        if len(raw) > MAX_RESPONSE:
            raise _Stop("size")
        if length is not None and len(raw) < int(length):  # `read1` does not tell that the connection broke off
            raise _Stop("net", _retry_wait(response))
        return raw

    def _answer(self, raw: bytes, wait: float | None) -> Answer:
        """The one text of a finished message. Thinking before it is skipped; anything else is no answer."""
        message = _strict_loads(raw)
        if not isinstance(message, dict):
            raise _Stop("answer")
        stop = message.get("stop_reason")
        word = stop if isinstance(stop, str) and stop in STOP_REASONS else "other"
        self._stops[word] = self._stops.get(word, 0) + 1
        usage = message.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        used = (_count(usage.get("input_tokens")), _count(usage.get("output_tokens")))
        self._input += used[0]
        self._output += used[1]
        if word == "schema_enforcement_failed":
            raise _Stop("schema", wait)
        if word == "refusal":
            raise _Stop("refusal")
        if word in ("max_tokens", "model_context_window_exceeded"):
            raise _Stop("length")
        blocks = message.get("content")
        if word != "end_turn" or not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
            raise _Stop("answer")
        while blocks and blocks[0].get("type") in ("thinking", "redacted_thinking"):
            blocks = blocks[1:]
        if len(blocks) != 1 or blocks[0].get("type") != "text":
            raise _Stop("answer")
        text = blocks[0].get("text")
        if not isinstance(text, str) or not text:
            raise _Stop("answer")
        return Answer(text, *used)
