"""The Claude transport of part 1e-3: one `Transport.post` of `moss.llm` that talks to the Messages API of Claude.

It sits behind the unchanged `OllamaLlm`: the adapter builds its Ollama request body, this class turns it into a
Messages request, and turns the answer into the Ollama envelope that `parse_reply` reads. Parse, grounding and judgement
stay the code of moss.

Only the standard library (`http.client`, `ssl`, `json`). The host is a constant, the context verifies the certificate,
no environment variable chooses an address or a certificate file. A text that is not in the set it was given, and a
system prompt that is not the one of moss, never leave the machine: the check runs before any connection. Nothing is
done at import.
"""

import contextlib
import http.client
import json
import os
import re
import ssl
import threading
import time
from collections.abc import Callable, Collection, Iterator
from typing import Any, Final

from moss.brain import LABELS
from moss.llm import SYSTEM_PROMPT, _Abort, _strict_loads, build_schema

HOST: Final = "api.anthropic.com"
PORT: Final = 443
PATH: Final = "/v1/messages"
API_VERSION: Final = "2026-10-21"  # the current one in the reference of the API (curl examples, api-version guide)
MAX_TOKENS: Final = 512  # the answer is three short fields; with thinking off nothing else counts against it
EFFORT: Final = "low"
MAX_RESPONSE: Final = 32768
_READ_SIZE: Final = 4096
KEY_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{20,200}")
# model id -> the `thinking` setting that is as low as the model allows (reference: model guide, thinking table):
# Haiku 5.5 accepts `disabled` at effort `high` or below; Sonnet 5.5 rejects `disabled` and takes `between_tools`.
MODELS: Final = {
    "claude-haiku-5-5": {"type": "disabled"},
    "claude-sonnet-5-5": {"type": "between_tools"},
}
STOP_REASONS: Final = ("end_turn", "max_tokens", "stop_sequence", "tool_use", "pause_turn", "refusal", "other")
FATAL: Final = ("lock", "calls", "auth", "cert")
EXPECTED_SYSTEM: Final = SYSTEM_PROMPT + "\n".join(f"- {label}: {description}" for label, description in LABELS.items())
_SHUT_RDWR: Final = 2  # `socket.SHUT_RDWR` (this file imports no `socket`: the scan of the tests forbids it)
_COUNT_MAX: Final = 10**9
_CERT_ENV: Final = ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE")  # the last one would write the session keys
EXPECTED_FORMAT: Final = build_schema(tuple(LABELS))  # the schema moss itself sends (`OllamaLlm`), not a list by hand

ConnectionFactory = Callable[[str, int, ssl.SSLContext, float], Any]


class KeyRefusedError(ValueError):
    """The key is not of the shape of a key. The message never carries the value."""

    def __init__(self) -> None:
        super().__init__("key refused")


def _https(host: str, port: int, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
    return http.client.HTTPSConnection(host, port, timeout=timeout, context=context)


@contextlib.contextmanager
def _without_cert_env() -> Iterator[None]:
    """`SSL_CERT_FILE` and `SSL_CERT_DIR` are off while the context is made (OpenSSL reads them there), then back."""
    saved = {name: os.environ.pop(name) for name in _CERT_ENV if name in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def _strip(schema: object) -> object:
    """The schema without `maxLength`: the structured-output format of the API does not take it (parse_reply checks)."""
    if isinstance(schema, dict):
        return {k: _strip(v) for k, v in schema.items() if k != "maxLength"}
    if isinstance(schema, list):
        return [_strip(v) for v in schema]
    return schema


def _count(value: object) -> int:
    return value if type(value) is int and 0 <= value <= _COUNT_MAX else 0


class _Watchdog:
    """One timer for one call: at the deadline it shuts the raw socket down, so a blocked `recv` returns at once.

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


class ClaudeTransport:
    """`Transport.post` over HTTPS to the Messages API. One request per call, no retry, no stream."""

    def __init__(
        self,
        model: str,
        key: str,
        allowed_texts: Collection[str],
        max_calls: int,
        connection_factory: ConnectionFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if model not in MODELS:
            raise ValueError("unknown model")
        if not isinstance(key, str) or KEY_PATTERN.fullmatch(key) is None:
            raise KeyRefusedError
        self._model = model
        self._allowed = frozenset(allowed_texts)
        self._max_calls = max_calls
        self._factory = connection_factory if connection_factory is not None else _https
        self._clock = clock
        self._headers = lambda: {  # the key lives in this closure: not in `repr`, `str` or `vars`
            "content-type": "application/json",
            "accept": "application/json",
            "accept-encoding": "identity",
            "anthropic-version": API_VERSION,
            "x-api-key": key,
        }
        self._calls = 0
        self._input = 0
        self._output = 0
        self._stops: dict[str, int] = {}
        self._first: dict[str, Any] | None = None
        self.fatal: str | None = None

    def __repr__(self) -> str:
        return f"ClaudeTransport(model={self._model!r})"

    def stats(self) -> dict[str, Any]:
        """Only ints and enum words: the calls, the tokens, how the answers ended, and the first answer."""
        return {
            "calls": self._calls,
            "input_tokens": self._input,
            "output_tokens": self._output,
            "stop_reasons": dict(self._stops),
            "first": dict(self._first) if self._first is not None else None,
        }

    # ---- the lock ----------------------------------------------------------------------------------------------------

    def _stop(self, word: str) -> _Abort:
        self.fatal = self.fatal or word
        return _Abort("internal")

    def _checked(self, body: bytes) -> tuple[str, object]:
        """(user text, schema) of the Ollama body, if it is exactly what moss sends and the text is in the set."""
        try:
            parsed = _strict_loads(body)
        except _Abort:
            raise self._stop("lock") from None
        messages = parsed.get("messages") if isinstance(parsed, dict) else None
        if not isinstance(messages, list) or len(messages) != 2 or not all(isinstance(m, dict) for m in messages):
            raise self._stop("lock")
        system, user = messages
        if system.get("role") != "system" or system.get("content") != EXPECTED_SYSTEM:
            raise self._stop("lock")
        text = user.get("content")
        if user.get("role") != "user" or not isinstance(text, str) or text not in self._allowed:
            raise self._stop("lock")
        schema = parsed.get("format")  # type: ignore[union-attr]
        if schema != EXPECTED_FORMAT:
            raise self._stop("lock")
        return text, schema

    def _request(self, text: str, parsed_format: object) -> bytes:
        payload = {
            "model": self._model,
            "max_tokens": MAX_TOKENS,
            "system": EXPECTED_SYSTEM,
            "messages": [{"role": "user", "content": text}],
            "thinking": MODELS[self._model],
            "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": _strip(parsed_format)}},
        }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    # ---- the call ----------------------------------------------------------------------------------------------------

    def post(self, path: str, body: bytes, timeout: float, deadline: float) -> bytes:
        if self.fatal is not None:
            raise _Abort("internal")
        text, schema = self._checked(body)
        if self._calls >= self._max_calls:
            raise self._stop("calls")
        self._calls += 1
        now = self._clock()
        limit = min(deadline, now + timeout)
        if limit - now <= 0:
            raise _Abort("timeout")
        request = self._request(text, schema)
        try:
            return self._exchange(request, limit)
        except _Abort:
            raise
        except TimeoutError:
            raise _Abort("timeout") from None
        except ssl.SSLCertVerificationError:
            self.fatal = "cert"
            raise _Abort("net") from None
        except OSError:
            raise _Abort("net") from None
        except http.client.HTTPException:
            raise _Abort("http") from None
        except Exception:
            raise _Abort("internal") from None

    def _rest(self, limit: float) -> float:
        rest = limit - self._clock()
        if rest <= 0:
            raise _Abort("timeout")
        return rest

    def _exchange(self, request: bytes, limit: float) -> bytes:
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
                conn.request("POST", PATH, body=request, headers=self._headers())
                response = conn.getresponse()
                status = response.status
                if status in (401, 403):
                    self.fatal = "auth"
                    raise _Abort("http")
                if status != 200:
                    raise _Abort("http")
                raw = self._body(response, limit)
            except Exception:
                if watch.fired:  # the socket was shut down under the call: whatever it raised, the time was up
                    raise _Abort("timeout") from None
                raise
            if watch.fired:
                raise _Abort("timeout")
        finally:
            watch.stop()
            with contextlib.suppress(Exception):
                conn.close()
        return self._envelope(raw)

    def _body(self, response: Any, limit: float) -> bytes:
        if response.getheader("Content-Encoding") is not None:
            raise _Abort("http")
        length = response.getheader("Content-Length")
        if length is not None and (not length.isascii() or not length.isdigit() or int(length) > MAX_RESPONSE):
            raise _Abort("size")
        data = b""
        while True:
            self._rest(limit)  # on every turn, with or without a socket
            chunk = response.read1(_READ_SIZE)  # one `recv` at most; the watchdog ends a read that blocks
            if not chunk:
                return data
            data += chunk
            if len(data) > MAX_RESPONSE:
                raise _Abort("size")

    def _envelope(self, raw: bytes) -> bytes:
        """The answer as the Ollama envelope `parse_reply` reads; anything but one finished text is "not done"."""
        message = _strict_loads(raw)
        if not isinstance(message, dict):
            raise _Abort("schema")
        stop = message.get("stop_reason")
        word = stop if isinstance(stop, str) and stop in STOP_REASONS else "other"
        usage = message.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        used = (_count(usage.get("input_tokens")), _count(usage.get("output_tokens")))
        self._input += used[0]
        self._output += used[1]
        self._stops[word] = self._stops.get(word, 0) + 1
        if self._first is None:
            self._first = {"stop_reason": word, "input_tokens": used[0], "output_tokens": used[1]}
        blocks = message.get("content")
        text = None
        if word == "end_turn" and isinstance(blocks, list) and len(blocks) == 1 and isinstance(blocks[0], dict):
            block = blocks[0]
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                text = block["text"]
        if text is None:
            return json.dumps({"done": False, "done_reason": word}).encode("ascii")
        envelope = {"done": True, "done_reason": "stop", "message": {"role": "assistant", "content": text}}
        return json.dumps(envelope).encode("utf-8")
