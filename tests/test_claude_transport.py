"""Part 1e-3, rows C1b, C2, C2b, C3, C3b and the golden bodies: `scripts/claude_transport.py` with fakes only.

The transport takes a connection factory; here it is always a fake. No socket to the internet, no `subprocess` (this
file imports the model stack, scan N9), no key of a real account: the keys below are made up.
"""

import ast
import http.client
import importlib.util
import json
import os
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from moss.brain import LABELS
from moss.llm import SYSTEM_PROMPT, Failure, OllamaLlm, Reading, _Abort, build_schema

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"
KEY = "sk-ant-" + "A1b2C3d4" * 5
SENTINEL = "Zebrastreifen-Sentinel-4417"
TEXT_A = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
TEXT_B = "Hallo moss"
ALLOWED = frozenset({TEXT_A, TEXT_B})
SYSTEM = SYSTEM_PROMPT + "\n".join(f"- {label}: {description}" for label, description in LABELS.items())


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ct() -> ModuleType:
    return load("claude_transport")


# ---- fakes -----------------------------------------------------------------------------------------------------------


def message(blocks: list[dict[str, Any]] | None = None, stop: str = "end_turn", **over: Any) -> dict[str, Any]:
    if blocks is None:
        blocks = [
            {
                "type": "text",
                "text": json.dumps({"intent": "erinnerung", "when": "morgen um 15 Uhr", "text": "den Zahnarzt"}),
            }
        ]
    body: dict[str, Any] = {
        "id": "msg_01" + SENTINEL,
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": blocks,
        "stop_reason": stop,
        "usage": {"input_tokens": 400, "output_tokens": 30},
    }
    return body | over


class Resp:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.reads = 0

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self._headers.get(name.lower(), default)

    def read(self, size: int = -1) -> bytes:
        self.reads += 1
        if size < 0:
            size = len(self._body)
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def read1(self, size: int = -1) -> bytes:
        return self.read(size)


class Conn:
    """A connection that records the request and answers with what `reply` makes of the request body."""

    def __init__(self, owner: Factory, host: str, port: int, context: ssl.SSLContext, timeout: float) -> None:
        self.owner = owner
        self.host, self.port, self.context, self.timeout = host, port, context, timeout
        self.debug: int | None = None
        self.closed = False
        self.sock = None

    def set_debuglevel(self, level: int) -> None:
        self.debug = level

    def request(self, method: str, url: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> None:
        self.owner.requests.append((method, url, body, dict(headers or {})))

    def getresponse(self) -> Resp:
        reply = self.owner.reply
        item = reply(self.owner.requests[-1]) if callable(reply) else reply
        if isinstance(item, BaseException):
            raise item
        return item  # type: ignore[no-any-return]

    def close(self) -> None:
        self.closed = True


class Factory:
    def __init__(self, reply: Any = None) -> None:
        self.reply = reply if reply is not None else (lambda _request: ok_reply())
        self.requests: list[tuple[str, str, bytes | None, dict[str, str]]] = []
        self.conns: list[Conn] = []
        self.raise_on_make: BaseException | None = None

    def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
        if self.raise_on_make is not None:
            raise self.raise_on_make
        conn = Conn(self, host, port, context, timeout)
        self.conns.append(conn)
        return conn


def ok_reply(payload: dict[str, Any] | None = None) -> Resp:
    return Resp(200, json.dumps(payload or message()).encode(), {"Content-Type": "application/json"})


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        self.t += 0.01
        return self.t


def make(ct: ModuleType, factory: Factory, model: str = "claude-haiku-5-5", **over: Any) -> Any:
    kw: dict[str, Any] = {
        "model": model,
        "key": KEY,
        "allowed_texts": ALLOWED,
        "max_calls": 10,
        "connection_factory": factory,
        "clock": Clock(),
    }
    return ct.ClaudeTransport(**(kw | over))


def adapter(ct: ModuleType, factory: Factory, model: str = "claude-haiku-5-5", **over: Any) -> tuple[OllamaLlm, Any]:
    transport = make(ct, factory, model, **over)
    return OllamaLlm(transport, Clock(), model=model, options=LABELS), transport


def read(llm: OllamaLlm, text: str = TEXT_A) -> Reading | Failure:
    return llm.read(text, 10_000.0)


# ---- golden bodies: one per model ------------------------------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(LABELS)},
        "when": {"type": "string"},
        "text": {"type": "string"},
    },
    "required": ["intent", "when", "text"],
    "additionalProperties": False,
}


def golden(model: str, thinking: dict[str, str]) -> dict[str, Any]:
    return {
        "model": model,
        "max_tokens": 512,
        "system": SYSTEM,
        "messages": [{"role": "user", "content": TEXT_A}],
        "thinking": thinking,
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    }


@pytest.mark.parametrize(
    ("model", "thinking"),
    [("claude-haiku-5-5", {"type": "disabled"}), ("claude-sonnet-5-5", {"type": "between_tools"})],
)
def test_golden_the_request_body_and_headers_of_each_model(
    ct: ModuleType, model: str, thinking: dict[str, str]
) -> None:
    factory = Factory()
    llm, _ = adapter(ct, factory, model)
    assert read(llm) == Reading("erinnerung", "morgen um 15 Uhr", "den Zahnarzt")
    [(method, url, body, headers)] = factory.requests
    assert (method, url) == ("POST", "/v1/messages")
    assert body is not None and json.loads(body) == golden(model, thinking)
    assert headers == {
        "content-type": "application/json",
        "accept": "application/json",
        "accept-encoding": "identity",
        "anthropic-version": "2026-10-21",
        "x-api-key": KEY,
    }
    forbidden = {"temperature", "top_p", "top_k", "tools", "tool_choice", "fallbacks", "options", "keep_alive", "think"}
    assert not forbidden & set(json.loads(body))


def test_the_model_comes_from_the_constant_not_from_the_body(ct: ModuleType) -> None:
    factory = Factory()
    llm, _ = adapter(ct, factory)
    llm._model = "qwen-something-else"  # the Ollama body now names another model
    read(llm)
    assert json.loads(factory.requests[0][2] or b"")["model"] == "claude-haiku-5-5"


def test_an_unknown_model_is_refused_at_construction(ct: ModuleType) -> None:
    with pytest.raises(ValueError):
        make(ct, Factory(), "claude-opus-5-5")


def test_the_connection_goes_to_the_constant_host_with_a_verifying_context(ct: ModuleType) -> None:
    factory = Factory()
    llm, _ = adapter(ct, factory)
    read(llm)
    [conn] = factory.conns
    assert (conn.host, conn.port) == ("api.anthropic.com", 443)
    assert conn.context.verify_mode == ssl.CERT_REQUIRED and conn.context.check_hostname is True
    assert conn.debug == 0 and conn.closed is True and 0 < conn.timeout <= 30.0


# ---- C2: the answer runs through OllamaLlm and the grounding ---------------------------------------------------------


def test_c2_the_answer_is_read_by_the_unchanged_parser(ct: ModuleType) -> None:
    llm, _ = adapter(
        ct,
        Factory(
            lambda _: ok_reply(
                message([{"type": "text", "text": json.dumps({"intent": "unklar", "when": "", "text": ""})}])
            )
        ),
    )
    assert read(llm) == Reading("unklar", "", "")


def test_c2_the_envelope_is_built_by_json_dumps_so_a_hostile_text_cannot_break_out(ct: ModuleType) -> None:
    hostile = json.dumps({"intent": "erinnerung", "when": 'a"}, "done": false, "x": "', "text": "t\\"})
    llm, _ = adapter(ct, Factory(lambda _: ok_reply(message([{"type": "text", "text": hostile}]))))
    got = read(llm)
    assert isinstance(got, Reading) and got.when == 'a"}, "done": false, "x": "' and got.text == "t\\"


# ---- C2b: nothing but one finished text block is a Reading -----------------------------------------------------------

GOOD = json.dumps({"intent": "erinnerung", "when": "morgen", "text": "den Zahnarzt"})
THINK = {"type": "thinking", "thinking": "", "signature": "sig"}
TEXT = {"type": "text", "text": GOOD}
BAD_ANSWERS = {
    "done_false_in_text": message([{"type": "text", "text": json.dumps({"done": False, "done_reason": "stop"})}]),
    "two_text_blocks": message([TEXT, TEXT]),
    "tool_use": message([{"type": "tool_use", "id": "t", "name": "x", "input": {}}], stop="tool_use"),
    "thinking_and_text": message([THINK, TEXT]),
    "refusal": message([], stop="refusal"),
    "refusal_with_text": message([TEXT], stop="refusal"),
    "max_tokens": message([TEXT], stop="max_tokens"),
    "pause_turn": message([TEXT], stop="pause_turn"),
    "empty_content": message([]),
    "empty_text": message([{"type": "text", "text": ""}]),
    "extra_key_in_text": message(
        [{"type": "text", "text": json.dumps({"intent": "unklar", "when": "", "text": "", "x": 1})}]
    ),
    "not_json_text": message([{"type": "text", "text": "Gern!"}]),
    "content_not_a_list": message(None, content="x"),
    "text_not_a_string": message([{"type": "text", "text": 5}]),
    "no_stop_reason": {k: v for k, v in message().items() if k != "stop_reason"},
}


@pytest.mark.parametrize("name", sorted(BAD_ANSWERS))
def test_c2b_a_bad_answer_is_a_failure_never_a_reading(ct: ModuleType, name: str) -> None:
    llm, _ = adapter(ct, Factory(lambda _: ok_reply(BAD_ANSWERS[name])))
    got = read(llm)
    assert isinstance(got, Failure), name
    assert got.reason in ("schema", "json")  # the text of an answer that is no JSON is a json failure


@pytest.mark.parametrize(
    "resp",
    [
        Resp(200, b"{not json}"),
        Resp(200, b"[1]"),
        Resp(200, b'{"a":1,"a":2}'),
        Resp(200, b"x" * 40000),
        Resp(200, b"{}", {"Content-Length": "40000"}),
        Resp(200, b"{}", {"Content-Encoding": "gzip"}),
        Resp(429, b"{}"),
        Resp(500, b"{}"),
        Resp(529, b"{}"),
        Resp(301, b"{}"),
    ],
)
def test_c2b_a_bad_http_answer_is_a_failure(ct: ModuleType, resp: Resp) -> None:
    llm, _ = adapter(ct, Factory(resp))
    assert isinstance(read(llm), Failure)


def test_c2b_a_body_over_the_cap_is_not_read_to_the_end(ct: ModuleType) -> None:
    resp = Resp(200, b"x" * 10_000_000)
    llm, _ = adapter(ct, Factory(resp))
    got = read(llm)
    assert got == Failure("size")
    assert resp.reads <= 40


# ---- usage and stop reasons are kept as small closed values ----------------------------------------------------------


def test_stats_hold_only_ints_and_enum_words(ct: ModuleType) -> None:
    replies = iter(
        [
            ok_reply(message(usage={"input_tokens": 400, "output_tokens": 30, "x": "Zebra"})),
            ok_reply(message([], stop="refusal", usage={"input_tokens": "evil", "output_tokens": True})),
            ok_reply(message(stop="Zebrastreifen")),
        ]
    )
    llm, transport = adapter(ct, Factory(lambda _: next(replies)))
    for _ in range(3):
        read(llm)
    stats = transport.stats()
    assert stats == {
        "calls": 3,
        "input_tokens": 800,
        "output_tokens": 60,
        "stop_reasons": {"end_turn": 1, "refusal": 1, "other": 1},
        "first": {"stop_reason": "end_turn", "input_tokens": 400, "output_tokens": 30},
    }
    assert "Zebra" not in json.dumps(stats)


# ---- C1b: the lock inside the transport ------------------------------------------------------------------------------


def post_body(text: str, system: str = SYSTEM, extra_messages: list[dict[str, str]] | None = None) -> bytes:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": text}, *(extra_messages or [])]
    fmt = build_schema(tuple(LABELS))  # what moss itself sends, `maxLength` included
    return json.dumps({"model": "m", "stream": False, "format": fmt, "messages": messages}).encode()


def post(transport: Any, body: bytes) -> bytes:
    return transport.post("/api/chat", body, 5.0, 10_000.0)  # type: ignore[no-any-return]


def test_c1b_a_planted_text_outside_the_set_makes_no_connection_and_stops_the_run(ct: ModuleType) -> None:
    factory = Factory()
    transport = make(ct, factory)
    with pytest.raises(_Abort):
        post(transport, post_body("Ein Satz, den niemand freigegeben hat"))
    assert factory.conns == [] and factory.requests == []
    assert transport.fatal == "lock"


@pytest.mark.parametrize(
    "body",
    [
        post_body(TEXT_A, system=SYSTEM + " "),
        post_body(TEXT_A, system="Du bist ein Assistent"),
        post_body(TEXT_A, extra_messages=[{"role": "user", "content": TEXT_B}]),
        json.dumps({"messages": [{"role": "user", "content": TEXT_A}]}).encode(),
        json.dumps(
            {"messages": [{"role": "system", "content": SYSTEM}, {"role": "assistant", "content": TEXT_A}]}
        ).encode(),
        json.dumps({"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": 5}]}).encode(),
        json.dumps({"messages": "x"}).encode(),
        json.dumps([1]).encode(),
        b"\xff\xfe",
        b"{",
    ],
)
def test_c1b_a_changed_system_prompt_or_an_odd_body_makes_no_connection(ct: ModuleType, body: bytes) -> None:
    factory = Factory()
    transport = make(ct, factory)
    with pytest.raises(_Abort):
        post(transport, body)
    assert factory.conns == [] and transport.fatal == "lock"


def test_c1b_every_text_of_the_set_passes_the_lock(ct: ModuleType) -> None:
    factory = Factory()
    transport = make(ct, factory)
    for text in sorted(ALLOWED):
        post(transport, post_body(text))
    assert len(factory.conns) == 2 and transport.fatal is None


def test_c1b_after_max_calls_there_is_no_connection(ct: ModuleType) -> None:
    factory = Factory()
    transport = make(ct, factory, max_calls=2)
    post(transport, post_body(TEXT_A))
    post(transport, post_body(TEXT_A))
    with pytest.raises(_Abort):
        post(transport, post_body(TEXT_A))
    assert len(factory.conns) == 2 and transport.fatal == "calls"


def test_c1b_a_fatal_stop_stays_for_every_later_call(ct: ModuleType) -> None:
    factory = Factory()
    transport = make(ct, factory)
    with pytest.raises(_Abort):
        post(transport, post_body("Fremder Satz"))
    with pytest.raises(_Abort):
        post(transport, post_body(TEXT_A))
    assert factory.conns == []


# ---- C3: the key, and what no path may leak --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", [KEY + "\n", KEY + "€", KEY[:10], "", KEY + " ", "sk ant" + "x" * 30, "x" * 201, KEY + "\r\nX-Evil: 1"]
)
def test_c3_a_key_of_the_wrong_shape_is_refused_before_any_connection(ct: ModuleType, bad: str) -> None:
    factory = Factory()
    with pytest.raises(ValueError) as info:
        make(ct, factory, key=bad)
    assert factory.conns == [] and factory.requests == []
    assert (not bad.strip() or bad.strip() not in str(info.value)) and "sk-ant" not in str(info.value)


def test_c3_the_key_is_in_no_repr_str_or_vars(ct: ModuleType) -> None:
    transport = make(ct, Factory())
    for shown in (
        repr(transport),
        str(transport),
        repr(vars(transport)),
        str(vars(transport)),
        repr(transport.__dict__),
    ):
        assert KEY not in shown and "sk-ant" not in shown
    assert "claude-haiku-5-5" in repr(transport)
    assert KEY not in json.dumps(transport.stats())


def test_c3_a_401_or_403_is_fatal_and_its_body_is_never_read(ct: ModuleType) -> None:
    for status, word in ((401, "auth"), (403, "auth")):
        resp = Resp(status, SENTINEL.encode())
        factory = Factory(resp)
        transport = make(ct, factory)
        with pytest.raises(_Abort) as info:
            post(transport, post_body(TEXT_A))
        assert transport.fatal == word and resp.reads == 0
        assert SENTINEL not in repr(info.value) and SENTINEL not in str(info.value)


def test_c3_a_certificate_error_is_fatal_and_carries_no_text(ct: ModuleType) -> None:
    factory = Factory(ssl.SSLCertVerificationError(1, SENTINEL))
    transport = make(ct, factory)
    with pytest.raises(_Abort) as info:
        post(transport, post_body(TEXT_A))
    assert transport.fatal == "cert"
    assert SENTINEL not in repr(info.value) and SENTINEL not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__ is True


def test_c3_another_ssl_error_is_a_failure_not_a_stop(ct: ModuleType) -> None:
    factory = Factory(ssl.SSLError(SENTINEL))
    llm, transport = adapter(ct, factory)
    assert read(llm) == Failure("net") and transport.fatal is None


def test_c3_a_key_that_the_connection_refuses_does_not_leak_through_the_exception(ct: ModuleType) -> None:
    class Strict(Factory):
        def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
            conn = super().__call__(host, port, context, timeout)

            def request(
                method: str, url: str, body: bytes | None = None, headers: dict[str, str] | None = None
            ) -> None:
                raise ValueError(f"Invalid header value {headers['x-api-key']!r}")  # what http.client's putheader says

            conn.request = request  # type: ignore[method-assign]
            return conn

    llm, transport = adapter(ct, Strict())
    got = read(llm)
    assert got == Failure("internal") and transport.fatal is None
    assert KEY not in json.dumps(transport.stats())


# ---- C3b: no environment variable chooses the address ----------------------------------------------------------------


def test_c3b_a_base_url_in_the_environment_changes_nothing(ct: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-" + "Z" * 40)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    factory = Factory()
    llm, _ = adapter(ct, factory)
    read(llm)
    [conn] = factory.conns
    assert (conn.host, conn.port) == ("api.anthropic.com", 443)
    assert factory.requests[0][3]["x-api-key"] == KEY


def test_the_cert_environment_is_off_while_the_context_is_made_and_back_afterwards(
    ct: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")
    monkeypatch.setenv("SSL_CERT_DIR", "/nonexistent")
    seen: list[tuple[str | None, str | None]] = []
    real = ssl.create_default_context

    def spy(*args: Any, **kwargs: Any) -> ssl.SSLContext:
        seen.append((os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR")))
        return real(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", spy)
    llm, _ = adapter(ct, Factory())
    read(llm)
    assert seen == [(None, None)]
    assert os.environ["SSL_CERT_FILE"] == "/nonexistent/ca.pem" and os.environ["SSL_CERT_DIR"] == "/nonexistent"


def test_the_cert_environment_is_back_after_an_error_too(ct: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(SENTINEL)))
    llm, _ = adapter(ct, Factory())
    assert read(llm) == Failure("internal")
    assert os.environ["SSL_CERT_FILE"] == "/nonexistent/ca.pem"


# ---- the deadline ----------------------------------------------------------------------------------------------------


def test_a_deadline_in_the_past_makes_no_connection(ct: ModuleType) -> None:
    factory = Factory()
    transport = make(ct, factory)
    with pytest.raises(_Abort):
        transport.post("/api/chat", post_body(TEXT_A), 5.0, 0.0)
    assert factory.conns == []


def test_a_timeout_is_a_failure_and_no_stop(ct: ModuleType) -> None:
    llm, transport = adapter(ct, Factory(TimeoutError(SENTINEL)))
    assert read(llm) == Failure("timeout") and transport.fatal is None


def test_r3_the_watchdog_shuts_down_the_raw_socket_of_a_blocked_call(ct: ModuleType) -> None:
    class Sock:
        def __init__(self) -> None:
            self.down = threading.Event()
            self.calls: list[str] = []

        def shutdown(self, how: int) -> None:
            self.calls.append("shutdown")
            self.down.set()

        def close(self) -> None:
            self.calls.append("close")

    sock = Sock()

    class Blocked(Conn):
        def connect(self) -> None:
            self.sock = sock  # type: ignore[assignment]

        def getresponse(self) -> Resp:
            sock.down.wait(10)  # a peer that never answers: only the shutdown ends this
            raise OSError("closed")

    class BlockedFactory(Factory):
        def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
            return Blocked(self, host, port, context, timeout)

    transport = make(ct, BlockedFactory(), connection_factory=BlockedFactory(), clock=time.monotonic)
    start = time.monotonic()
    with pytest.raises(_Abort) as info:
        transport.post("/api/chat", post_body(TEXT_A), 1.0, start + 1.0)
    assert info.value.reason == "timeout" and sock.calls[:2] == ["shutdown", "close"]
    assert time.monotonic() - start < 3.0


# ---- fix r2: A the lock pins `format`, B the body read ends at the deadline, C no key log file ----------------------


def test_r2_a_a_planted_format_is_refused_before_any_connection(ct: ModuleType) -> None:
    planted = {"type": "object", "description": SENTINEL}
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": TEXT_A}]
    factory = Factory()
    transport = make(ct, factory)
    for fmt in (planted, None, "x", build_schema(("erinnerung",))):
        body = json.dumps({"model": "m", "format": fmt, "messages": messages}).encode()
        with pytest.raises(_Abort):
            post(transport, body)
        assert transport.fatal == "lock" and factory.conns == [] and factory.requests == []
    no_format = json.dumps({"model": "m", "messages": messages}).encode()
    with pytest.raises(_Abort):
        post(make(ct, factory), no_format)
    assert factory.conns == []


def test_r2_a_the_exact_moss_body_still_sends_and_no_sentinel_is_in_a_request(ct: ModuleType) -> None:
    factory = Factory()
    llm, transport = adapter(ct, factory)
    assert isinstance(read(llm), Reading) and transport.fatal is None
    assert len(factory.requests) == 1 and SENTINEL.encode() not in (factory.requests[0][2] or b"")


class Drip:
    """A loopback server: reads one request, answers `Content-Length: 40`, sends the 40 bytes `step` seconds apart."""

    BODY = (b'{"stop_reason":"end_turn","content":[]}' + b" " * 40)[:40]

    def __init__(self, step: float, mode: str = "length") -> None:
        """mode: `length` (Content-Length), `close` (Connection: close), `chunked` (the chunk-size line is the drip),
        `header` (the status line and the headers are the drip; the body comes at once)."""
        self.step = step
        self.mode = mode
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        conn, _ = self.listener.accept()
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(4096)
            head, _, rest = data.partition(b"\r\n\r\n")
            need = int(next(x.split(b":")[1] for x in head.split(b"\r\n") if x.lower().startswith(b"content-length")))
            while len(rest) < need:
                rest += conn.recv(4096)
            head_out = b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\n"
            slow_head, slow_body, payload = b"", True, self.BODY
            if self.mode == "close":
                head_out = b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\nConnection: close\r\n\r\n"
            elif self.mode == "chunked":
                size = b"0000000000000028\r\n"  # 18 bytes: long enough to outlast the deadline when dripped
                head_out, slow_head, slow_body = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", size, False
                payload = self.BODY + b"\r\n0\r\n\r\n"
            elif self.mode == "header":
                slow_head, slow_body, head_out = head_out, False, b""
            self.send(conn, head_out)
            self.send(conn, slow_head, drip=True)
            self.send(conn, payload, drip=slow_body)
        except OSError:
            return
        finally:
            conn.close()
            self.listener.close()

    def send(self, conn: socket.socket, data: bytes, drip: bool = False) -> None:
        if not (drip and self.step):
            if data:
                conn.sendall(data)
            return
        for i in range(len(data)):
            conn.sendall(data[i : i + 1])
            time.sleep(self.step)

    def factory(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)


def test_r2_b_a_peer_that_drips_is_cut_off_at_the_total_deadline(ct: ModuleType) -> None:
    server = Drip(0.5)
    transport = make(ct, Factory(), connection_factory=server.factory, clock=time.monotonic)
    start = time.monotonic()
    with pytest.raises(_Abort) as info:
        transport.post("/api/chat", post_body(TEXT_A), 2.0, start + 2.0)
    assert info.value.reason == "timeout"
    assert time.monotonic() - start < 4.0


def test_r2_b_the_same_body_at_once_returns_normally(ct: ModuleType) -> None:
    server = Drip(0.0)
    transport = make(ct, Factory(), connection_factory=server.factory, clock=time.monotonic)
    start = time.monotonic()
    out = transport.post("/api/chat", post_body(TEXT_A), 2.0, start + 2.0)
    assert json.loads(out)["done"] is False and time.monotonic() - start < 2.0


def test_r2_c_no_key_log_file_is_set_or_made(ct: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    logfile = tmp_path / "keys.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(logfile))
    factory = Factory()
    llm, _ = adapter(ct, factory)
    read(llm)
    [conn] = factory.conns
    assert conn.context.keylog_filename is None and not logfile.exists()
    assert os.environ["SSLKEYLOGFILE"] == str(logfile)  # back afterwards
    control = tmp_path / "control.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(control))
    assert ssl.create_default_context().keylog_filename == str(control)  # a plain context would log: the control


# ---- fix r3: one watchdog per call bounds every phase after the name lookup --------------------------------------


def watchdogs() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name == "claude-watchdog" and t.is_alive()]


@pytest.mark.parametrize("mode", ["close", "chunked", "header"])
def test_r3_a_drip_in_any_phase_is_cut_off_at_the_total_deadline(ct: ModuleType, mode: str) -> None:
    server = Drip(0.4, mode)
    transport = make(ct, Factory(), connection_factory=server.factory, clock=time.monotonic)
    start = time.monotonic()
    with pytest.raises(_Abort) as info:
        transport.post("/api/chat", post_body(TEXT_A), 2.0, start + 2.0)
    assert info.value.reason == "timeout"
    assert time.monotonic() - start < 4.0
    assert watchdogs() == []


@pytest.mark.parametrize("mode", ["length", "close", "chunked", "header"])
def test_r3_the_same_server_answering_at_once_returns_normally(ct: ModuleType, mode: str) -> None:
    server = Drip(0.0, mode)
    transport = make(ct, Factory(), connection_factory=server.factory, clock=time.monotonic)
    start = time.monotonic()
    out = transport.post("/api/chat", post_body(TEXT_A), 2.0, start + 2.0)
    assert json.loads(out)["done"] is False and time.monotonic() - start < 2.0
    assert watchdogs() == []


def test_r3_no_thread_is_left_behind_on_any_path(ct: ModuleType) -> None:
    class Boom(Factory):
        def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
            conn = super().__call__(host, port, context, timeout)

            def getresponse() -> Resp:
                raise RuntimeError(SENTINEL)

            conn.getresponse = getresponse  # type: ignore[method-assign]
            return conn

    before = threading.active_count()
    for factory in (Factory(), Boom(), Factory(Resp(401, b"x")), Factory(TimeoutError("x"))):
        transport = make(ct, factory, clock=time.monotonic)
        try:
            transport.post("/api/chat", post_body(TEXT_A), 30.0, time.monotonic() + 30.0)
        except _Abort:
            pass
        assert watchdogs() == [] and threading.active_count() <= before


def test_r3_a_call_without_a_socket_still_checks_the_deadline_on_every_read(ct: ModuleType) -> None:
    ticks = iter(range(1000))

    def clock() -> float:  # every look at the clock is one second later
        return 100.0 + next(ticks)

    class Never:
        status = 200

        def getheader(self, name: str, default: str | None = None) -> str | None:
            return default

        def read1(self, size: int = -1) -> bytes:
            return b"x"  # never ends: only the deadline stops it

    transport = make(ct, Factory(Never()), clock=clock)
    with pytest.raises(_Abort) as info:
        transport.post("/api/chat", post_body(TEXT_A), 30.0, 100.0 + 400)
    assert info.value.reason == "timeout"


# ---- the scans of the file ----------------------------------------------------------------------------------------

SOURCES = ("claude_transport", "eval_compare")


def tree(name: str) -> ast.AST:
    return ast.parse((SCRIPTS / f"{name}.py").read_text())


def forbidden_in(src: ast.AST) -> list[str]:
    bad: list[str] = []
    for node in ast.walk(src):
        if isinstance(node, ast.Import):
            bad += [
                a.name
                for a in node.names
                if a.name.split(".")[0] in ("urllib", "requests", "httpx", "socket", "subprocess")
            ]
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
            "urllib",
            "requests",
            "httpx",
            "socket",
            "subprocess",
        ):
            bad.append(node.module or "")
        elif isinstance(node, ast.Attribute) and node.attr in (
            "_create_unverified_context",
            "CERT_NONE",
            "CERT_OPTIONAL",
            "_create_default_https_context",
        ):
            bad.append(node.attr)
        elif isinstance(node, ast.Name) and node.id in ("_create_unverified_context", "CERT_NONE", "CERT_OPTIONAL"):
            bad.append(node.id)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr in ("check_hostname", "verify_mode"):
                    bad.append(f"assign {target.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "set_debuglevel":
            if not (node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 0):
                bad.append("debuglevel")
    return bad


@pytest.mark.parametrize("name", SOURCES)
def test_the_ast_scan_finds_nothing_in_the_files(name: str) -> None:
    assert forbidden_in(tree(name)) == []


@pytest.mark.parametrize(
    "planted",
    [
        "import ssl\nctx = ssl.create_default_context()\nctx.verify_mode = ssl.CERT_NONE\n",
        "import ssl\nctx = ssl.create_default_context()\nctx.check_hostname = False\n",
        "import ssl\nctx = ssl._create_unverified_context()\n",
        "import urllib.request\n",
        "from urllib import request\n",
        "import requests\n",
        "import httpx\n",
        "import subprocess\n",
        "conn.set_debuglevel(1)\n",
        "ctx.verify_mode = other\n",
    ],
)
def test_the_ast_scan_sees_each_planted_bad_line(planted: str) -> None:
    assert forbidden_in(ast.parse(planted)) != []


def test_the_transport_names_no_other_key_variable_and_has_no_key_option() -> None:
    for name in SOURCES:
        strings = {n.value for n in ast.walk(tree(name)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        assert not {s for s in strings if "ANTHROPIC_API_KEY" in s or "ANTHROPIC_BASE_URL" in s or s == "--api-key"}
    names = {
        n.value for n in ast.walk(tree("eval_compare")) if isinstance(n, ast.Constant) and n.value == "MOSS_CLAUDE_KEY"
    }
    assert len(names) == 1


def test_the_transport_file_has_no_effect_at_import(ct: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: calls.append("ctx"))
    load("claude_transport")
    assert calls == []
