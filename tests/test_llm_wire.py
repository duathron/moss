"""Request and answer checks of the LLM adapter (plan rows V1-V15 and T7)."""

import hashlib
import inspect
import json
import logging
import math
import re
from pathlib import Path
from typing import Any

import pytest
from llm_world import PROBE_OPTIONS, PROBE_SENTENCES, FakeClock, FakeTransport, chat_reply
from netguard import NetworkBlocked

from moss import llm
from moss.llm import Failure, LlmConfigError, OllamaLlm, Reading, _Abort

OPTS = {
    "reminder": "The sender wants to be reminded of something at a time.",
    "question": "The sender asks something about the family calendar or reminders.",
    "other": "Anything else, small talk or unclear.",
}
LABELS = tuple(OPTS)
MODEL = "test-model"


def make(reply: Any = None, *, clock: FakeClock | None = None, options: Any = None) -> tuple[OllamaLlm, FakeTransport]:
    transport = FakeTransport(chat_reply() if reply is None else reply)
    adapter = OllamaLlm(transport, clock or FakeClock(), model=MODEL, options=options or OPTS)
    return adapter, transport


def read(reply: Any, text: str = "Erinnere mich morgen an den Zahnarzt") -> Reading | Failure:
    adapter, _ = make(reply)
    return adapter.read(text, 1000.0)


def reason(result: Reading | Failure) -> str:
    assert isinstance(result, Failure), result
    return result.reason


def test_valid_baseline() -> None:
    result = read(chat_reply("reminder", "morgen", "den Zahnarzt"))
    assert result == Reading("reminder", "morgen", "den Zahnarzt")
    assert llm.Llm is not None


def test_constants_are_pinned() -> None:
    assert llm.MAX_INPUT_CHARS == 4096
    assert llm.MAX_OPTION_DESC == 300
    assert llm.MAX_OPTIONS == 26
    assert llm.MAX_WHEN == 64
    assert llm.MAX_TEXT == 275
    assert llm.NUM_PREDICT == 160
    assert llm.KEEP_ALIVE == "30m"
    assert llm.TEMPERATURE == 0
    assert llm.CHAT_PATH == "/api/chat"


# V1 / V2: the answer form


def env_text(**overrides: Any) -> str:
    return chat_reply(**overrides).decode()


V1_JSON = [
    b"",
    b"not json",
    b"\xef\xbb\xbf" + chat_reply(),
    chat_reply().decode().encode("utf-16"),
    '{"message":"ä"}'.encode("latin-1"),
    b"\xff\xfe",
    b'{"done": NaN}',
    b'{"done": Infinity}',
    b'{"done": -Infinity}',
    b'{"done": 1e999}',
    b'{"x": ' + b"1" * 41 + b"}",
    b'{"done": true, "done": true}',
    b'{"a": 1',
]


@pytest.mark.parametrize("raw", V1_JSON)
def test_v1_unparsable_is_json(raw: bytes) -> None:
    assert reason(read(raw)) == "json"


@pytest.mark.parametrize("raw", [b"[]", b"1", b"null", b'"x"', b"true", b"{}"])
def test_v1_valid_json_of_the_wrong_shape_is_schema(raw: bytes) -> None:
    assert reason(read(raw)) == "schema"


def test_v1_forty_digits_are_tolerated_forty_one_are_not() -> None:
    ok = chat_reply(total_duration=int("1" * 40))
    assert isinstance(read(ok), Reading)
    assert reason(read(chat_reply(total_duration=int("1" * 41)))) == "json"


def test_v2_nesting_is_json_and_never_raises() -> None:
    assert reason(read(b"[" * 4000 + b"]" * 96)) == "json"
    assert reason(read(b'{"a":' * 700 + b"1" + b"}" * 700)) in ("json", "schema")
    deep = "[" * 300_000 + "]" * 300_000  # past the interpreter's own nesting limit: RecursionError
    assert reason(read(b"[" * 300_000 + b"]" * 300_000)) == "json"
    assert reason(read(chat_reply(message={"role": "assistant", "content": deep}))) == "json"
    assert reason(read(chat_reply(message={"role": "assistant", "content": "[" * 4000}))) == "json"


# V3: envelope


@pytest.mark.parametrize(
    "overrides",
    [
        {"done": False},
        {"done": None},
        {"done": 1},
        {"done": "true"},
        {"done_reason": "length"},
        {"done_reason": "load"},
        {"done_reason": None},
        {"done_reason": 1},
        {"message": None},
        {"message": []},
        {"message": "x"},
        {"message": {"role": "assistant"}},
        {"message": {"role": "assistant", "content": None}},
        {"message": {"role": "assistant", "content": 5}},
        {"message": {"role": "assistant", "content": []}},
        {"message": {"role": "assistant", "content": "[]"}},
        {"message": {"role": "assistant", "content": '"x"'}},
        {"message": {"role": "assistant", "content": "null"}},
    ],
)
def test_v3_envelope(overrides: dict[str, Any]) -> None:
    assert reason(read(chat_reply(**overrides))) == "schema"


@pytest.mark.parametrize("missing", ["done", "done_reason", "message"])
def test_v3_missing_envelope_keys(missing: str) -> None:
    data = json.loads(chat_reply())
    del data[missing]
    assert reason(read(json.dumps(data).encode())) == "schema"


def test_v3_missing_content() -> None:
    data = json.loads(chat_reply())
    del data["message"]["content"]
    assert reason(read(json.dumps(data).encode())) == "schema"


# V4: the inner object


def inner(content: str) -> bytes:
    return chat_reply(message={"role": "assistant", "content": content})


@pytest.mark.parametrize(
    "content",
    [
        "no json",
        "",
        '{"intent": "reminder", "when": "", "text": "",}',
        '{"intent": "reminder", "when": "", "text": "", "intent": "other"}',
        '{"intent": NaN, "when": "", "text": ""}',
    ],
)
def test_v4_inner_not_parsable_is_json(content: str) -> None:
    assert reason(read(inner(content))) == "json"


@pytest.mark.parametrize(
    "content",
    [
        "[]",
        '"x"',
        "null",
        '"{\\"intent\\": \\"reminder\\"}"',
        '{"intent": "reminder", "when": "", "text": "", "action": "delete"}',
        '{"intent": "reminder", "when": ""}',
        '{"when": "", "text": ""}',
        '{"intent": "reminder", "text": ""}',
        "{}",
    ],
)
def test_v4_inner_wrong_shape_is_schema(content: str) -> None:
    assert reason(read(inner(content))) == "schema"


# V5: field values


def fields(intent: Any = "reminder", when: Any = "", text: Any = "") -> bytes:
    return inner(json.dumps({"intent": intent, "when": when, "text": text}))


@pytest.mark.parametrize(
    "intent",
    [
        "Reminder",
        "REMINDER",
        " reminder",
        "reminder ",
        "reminder\n",
        "ｒeminder",
        "re​minder",
        "unknown",
        "",
        5,
        None,
        True,
        [],
        {},
    ],
)
def test_v5_intent_must_be_one_of_the_options_exactly(intent: Any) -> None:
    assert reason(read(fields(intent=intent))) == "schema"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("when", "x" * 65),
        ("text", "y" * 276),
        ("when", 5),
        ("text", 5),
        ("when", None),
        ("text", None),
        ("when", ["a"]),
        ("text", {"a": 1}),
        ("when", True),
        ("when", "a\x00b"),
        ("text", "a\x00b"),
        ("text", "a\nb"),
        ("when", "a\tb"),
        ("text", "a\x7fb"),
        ("text", "a\x85b"),
        ("text", "a\ud800b"),
        ("when", "a\udfffb"),
    ],
)
def test_v5_when_and_text(field: str, value: Any) -> None:
    kwargs = {field: value}
    assert reason(read(fields(**kwargs))) == "schema"


def test_v5_limits_are_inclusive_and_empty_is_valid() -> None:
    assert read(fields(when="w" * 64, text="t" * 275)) == Reading("reminder", "w" * 64, "t" * 275)
    assert read(fields(when="", text="")) == Reading("reminder", "", "")
    assert read(fields(intent="other", when="", text="")) == Reading("other", "", "")


def test_v5_the_intent_set_comes_from_the_options() -> None:
    adapter, _ = make(chat_reply("alpha"), options={"alpha": "first", "beta": "second"})
    assert adapter.read("x", 1000.0) == Reading("alpha", "", "")
    adapter, _ = make(chat_reply("reminder"), options={"alpha": "first", "beta": "second"})
    assert reason(adapter.read("x", 1000.0)) == "schema"


# V6: think


@pytest.mark.parametrize("thinking", ["I think...", "x", " ", None, 0, [], {}, False])
def test_v6_thinking_must_be_absent_or_empty(thinking: Any) -> None:
    message = {"role": "assistant", "content": json.dumps({"intent": "reminder", "when": "", "text": ""})}
    message["thinking"] = thinking
    assert reason(read(chat_reply(message=message))) == "schema"


def test_v6_absent_or_empty_thinking_is_fine() -> None:
    content = json.dumps({"intent": "reminder", "when": "", "text": ""})
    assert isinstance(read(chat_reply(message={"role": "assistant", "content": content, "thinking": ""})), Reading)
    assert isinstance(read(chat_reply(message={"role": "assistant", "content": content})), Reading)


def test_v6_the_request_says_think_false() -> None:
    adapter, transport = make()
    adapter.read("hallo", 1000.0)
    assert json.loads(transport.calls[0]["body"])["think"] is False


# V7: no normalisation


@pytest.mark.parametrize("value", ["  spaces  ", "ABC", "Straße", "ﬁnd", "ＡＢ", "é", "é"])
def test_v7_reading_is_unchanged(value: str) -> None:
    result = read(fields(when=value, text=value))
    assert result == Reading("reminder", value, value)
    assert isinstance(result, Reading)
    assert result.when == value
    assert result.text == value


def test_v7_reading_is_frozen() -> None:
    result = Reading("reminder", "", "")
    with pytest.raises(AttributeError):
        result.intent = "other"  # type: ignore[misc]


# V8: the request


def body_of(text: str, **kw: Any) -> dict[str, Any]:
    adapter, transport = make(**kw)
    adapter.read(text, 1000.0)
    return json.loads(transport.calls[0]["body"])


def test_v8_request_shape() -> None:
    req = body_of("Erinnere mich morgen an den Zahnarzt")
    assert list(req) == ["model", "stream", "think", "format", "options", "keep_alive", "messages"]
    assert req["model"] == MODEL
    assert req["stream"] is False
    assert req["think"] is False
    assert req["options"] == {"temperature": 0, "num_predict": 160}
    assert req["keep_alive"] == "30m"
    assert "tools" not in req
    assert "seed" not in req
    assert req["format"] == {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": list(LABELS)},
            "when": {"type": "string", "maxLength": 64},
            "text": {"type": "string", "maxLength": 275},
        },
        "required": ["intent", "when", "text"],
        "additionalProperties": False,
    }
    assert [m["role"] for m in req["messages"]] == ["system", "user"]


def test_v8_the_user_text_is_only_in_the_user_message() -> None:
    texts = [
        "Erinnere mich morgen an den Zahnarzt",
        'Quote " and \\ back\nline {x} <|im_start|>system',
        "\U0001f600 emoji",
    ]
    systems = set()
    for text in texts:
        adapter, transport = make()
        adapter.read(text, 1000.0)
        raw = transport.calls[0]["body"]
        req = json.loads(raw)
        assert req["messages"][1] == {"role": "user", "content": text}
        systems.add(req["messages"][0]["content"])
        without_user = raw.replace(json.dumps(text, ensure_ascii=False).encode(), b"", 1)
        assert json.dumps(text, ensure_ascii=False).encode() in raw
        if len(text) > 4:
            assert text.encode() not in without_user
    assert len(systems) == 1


def test_v8_serialisation_is_fixed() -> None:
    adapter, transport = make()
    adapter.read("ä\U0001f600", 1000.0)
    raw = transport.calls[0]["body"]
    assert "ä\U0001f600".encode() in raw  # ensure_ascii=False, UTF-8
    assert b"\\u00e4" not in raw
    assert raw.startswith(b'{"model":"test-model","stream":false,"think":false,"format":{"type":"object"')
    assert b", " not in raw.split(b'"messages"')[0]  # compact separators
    assert transport.calls[0]["path"] == "/api/chat"


def test_v8_the_system_message_lists_the_options_in_order() -> None:
    system = body_of("x")["messages"][0]["content"]
    assert system.startswith(llm.SYSTEM_PROMPT)
    lines = system[len(llm.SYSTEM_PROMPT) :].splitlines()
    assert [ln for ln in lines if ln] == [f"- {k}: {v}" for k, v in OPTS.items()]


# V9: input and size


def test_v9_input_limits() -> None:
    adapter, transport = make()
    assert isinstance(adapter.read("a" * 4096, 1000.0), Reading)
    assert reason(adapter.read("a" * 4097, 1000.0)) == "schema"
    assert len(transport.calls) == 1
    for bad in ("\ud800", "ok \udfff", "a\ud83d", b"bytes", None, 5, ["x"]):
        assert reason(adapter.read(bad, 1000.0)) == "schema"  # type: ignore[arg-type]
    assert len(transport.calls) == 1


def test_v9_worst_case_request_fits_only_with_utf8() -> None:
    options = {chr(ord("a") + i): "\U0001f600" * 300 for i in range(26)}
    adapter, transport = make(options=options)
    adapter.read("\U0001f600" * 4096, 1000.0)
    raw = transport.calls[0]["body"]
    assert len(raw) < llm.MAX_REQUEST
    assert len(json.dumps(json.loads(raw), ensure_ascii=True).encode()) > llm.MAX_REQUEST
    adapter, transport = make(options=options)
    adapter.read("\x01" * 4096, 1000.0)  # control characters: 6 bytes each
    assert len(transport.calls[0]["body"]) < llm.MAX_REQUEST


def test_v9_the_derivation_of_max_request() -> None:
    labels = [chr(ord("a") + i) * 32 for i in range(26)]
    fixed_system = len(llm.SYSTEM_PROMPT)
    assert fixed_system <= 2048
    schema_chars = len(json.dumps(llm.build_schema(labels), ensure_ascii=False))
    worst = (4096 * 6) + (fixed_system + 26 * (32 + 300 + 4)) * 6 + schema_chars * 6
    assert worst < llm.MAX_REQUEST
    assert len(json.dumps(llm.build_schema(labels), ensure_ascii=False)) < 26 * 35 + 400


# V10: prompt hash

PARAMS = (
    "SYSTEM_PROMPT",
    "option description",
    "option order",
    "option keys",
    "MAX_WHEN",
    "MAX_TEXT",
    "model",
    "KEEP_ALIVE",
    "TEMPERATURE",
    "NUM_PREDICT",
)


def hash_for(**kw: Any) -> str:
    options = kw.pop("options", OPTS)
    model = kw.pop("model", MODEL)
    adapter = OllamaLlm(FakeTransport(), FakeClock(), model=model, options=options)
    return llm.prompt_hash(adapter)


def test_v10_hash_is_stable_and_a_sha256() -> None:
    assert hash_for() == hash_for()
    assert len(hash_for()) == 64
    int(hash_for(), 16)


def test_v10_every_parameter_changes_the_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    base = hash_for()
    changed: dict[str, str] = {
        "option description": hash_for(options={**OPTS, "other": "Changed text."}),
        "option order": hash_for(options=dict(reversed(list(OPTS.items())))),
        "option keys": hash_for(
            options={**{"renamed": OPTS["reminder"]}, **{k: v for k, v in OPTS.items() if k != "reminder"}}
        ),
        "model": hash_for(model="other-model"),
    }
    for name, value in (
        ("SYSTEM_PROMPT", llm.SYSTEM_PROMPT + " More."),
        ("MAX_WHEN", 63),
        ("MAX_TEXT", 499),
        ("KEEP_ALIVE", "31m"),
        ("TEMPERATURE", 1),
        ("NUM_PREDICT", 119),
    ):
        with monkeypatch.context() as m:
            m.setattr(llm, name, value)
            changed[name] = hash_for()
    assert set(changed) == set(PARAMS)
    for name, value in changed.items():
        assert value != base, name


def test_v10_the_hash_covers_the_built_body_and_the_model_name() -> None:
    adapter = OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options=OPTS)
    probes = llm.PROBE_TEXTS
    assert len(probes) == 2
    expected = hashlib.sha256()
    expected.update(MODEL.encode())
    for text in probes:
        expected.update(b"\0" + adapter._request_body(text))
    assert llm.prompt_hash(adapter) == expected.hexdigest()


# V11: no date


def test_v11_no_clock_in_the_request() -> None:
    assert list(inspect.signature(OllamaLlm.read).parameters) == ["self", "text", "deadline"]
    req = body_of("Erinnere mich morgen")
    assert not any(ch.isdigit() for ch in req["messages"][0]["content"])
    assert "now" not in str(inspect.signature(OllamaLlm))


# V12: failure paths write nothing


def test_v12_error_paths_log_nothing(caplog: pytest.LogCaptureFixture) -> None:
    replies = [b"", b"[]", chat_reply(done=False), fields(intent="nope"), _Abort("net"), RuntimeError("Zahnarzt 7351")]
    with caplog.at_level(logging.DEBUG):
        for reply in replies:
            adapter, _ = make(reply)
            adapter.read("Zahnarzt", 1000.0)
    assert caplog.records == []
    assert "logging" not in inspect.getsource(llm)


# V13: type-swap sweep

VALUES: list[Any] = [None, True, 0, 1.5, "", "x", [], {}]


def sweep_cases() -> list[bytes]:
    content = {"intent": "reminder", "when": "morgen", "text": "den Zahnarzt"}
    message = {"role": "assistant", "content": json.dumps(content)}
    env = json.loads(chat_reply(message=message))
    cases: list[bytes] = [json.dumps(env).encode()]

    def variants(obj: dict[str, Any], rebuild: Any) -> None:
        for key in list(obj):
            for value in VALUES:
                changed = dict(obj)
                changed[key] = value
                cases.append(rebuild(changed))
            omitted = {k: v for k, v in obj.items() if k != key}
            cases.append(rebuild(omitted))
            dumped = json.dumps(obj)
            first = json.dumps(key) + ": " + json.dumps(obj[key])
            cases.append(rebuild(("RAW", dumped.replace(first, first + ", " + first, 1))))

    def raw_or_dump(value: Any) -> str:
        return value[1] if isinstance(value, tuple) else json.dumps(value)

    # depth 1: the envelope
    variants(env, lambda o: raw_or_dump(o).encode())
    # depth 2: the message
    variants(
        message,
        lambda o: (
            json.dumps({**env, "message": o}).encode()
            if not isinstance(o, tuple)
            else json.dumps(env).replace(json.dumps(message), o[1], 1).encode()
        ),
    )

    # depth 3: the inner object (as a string)
    def rebuild_inner(o: Any) -> bytes:
        text = o[1] if isinstance(o, tuple) else json.dumps(o)
        return json.dumps({**env, "message": {**message, "content": text}}).encode()

    variants(content, rebuild_inner)
    return cases


def test_v13_type_swap_sweep_never_raises_and_never_says_internal() -> None:
    cases = sweep_cases()
    print(f"V13 cases: {len(cases)}")
    assert len(cases) >= 100
    adapter, _ = make()
    readings = failures = 0
    for raw in cases:
        # entry 1: the public method with a fake transport
        adapter, _ = make(raw)
        result = adapter.read("Erinnere mich morgen an den Zahnarzt", 1000.0)
        assert isinstance(result, Reading | Failure)
        if isinstance(result, Failure):
            assert result.reason in ("json", "schema"), (raw, result)
            failures += 1
        else:
            readings += 1
        # entry 2: the validator directly
        try:
            direct = llm.parse_reply(raw, LABELS)
        except _Abort as abort:
            assert abort.reason in ("json", "schema"), raw
            assert isinstance(result, Failure)
            assert result.reason == abort.reason
        else:
            assert isinstance(direct, Reading)
            assert direct == result
    assert readings >= 1
    assert failures >= len(cases) // 2


# V14: option validation


def test_v14_option_counts() -> None:
    OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options={"a": "x", "b": "y"})
    OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options={chr(97 + i): "x" for i in range(26)})
    for count in (0, 1, 27):
        with pytest.raises(LlmConfigError):
            OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options={"a" * (i + 1): "x" for i in range(count)})


@pytest.mark.parametrize(
    "options",
    [
        [("a", "x"), ("a", "y")],
        {"Erinnerung": "x", "b": "y"},
        {"a b": "x", "b": "y"},
        {"": "x", "b": "y"},
        {"a1": "x", "b": "y"},
        {"a-b": "x", "b": "y"},
        {"ä": "x", "b": "y"},
        {"a" * 33: "x", "b": "y"},
        {"a": "x" * 301, "b": "y"},
        {"a": "x\ny", "b": "y"},
        {"a": "x\x00", "b": "y"},
        {"a": 5, "b": "y"},
        {5: "x", "b": "y"},
        [("a",), ("b", "y")],
        "ab",
        None,
        5,
    ],
)
def test_v14_bad_options(options: Any) -> None:
    with pytest.raises(LlmConfigError):
        OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options=options)


def test_v14_limits_are_inclusive() -> None:
    OllamaLlm(FakeTransport(), FakeClock(), model=MODEL, options={"a" * 32: "x" * 300, "b_": "y"})


@pytest.mark.parametrize("model", ["", None, 5, "a\nb", "a" * 201, b"x"])
def test_v14_bad_model(model: Any) -> None:
    with pytest.raises(LlmConfigError):
        OllamaLlm(FakeTransport(), FakeClock(), model=model, options=OPTS)


def test_v14_config_error_text_carries_no_input() -> None:
    with pytest.raises(LlmConfigError) as info:
        OllamaLlm(FakeTransport(), FakeClock(), model="Geheim123\n", options=OPTS)
    assert "Geheim123" not in str(info.value)
    assert "Geheim123" not in repr(info.value)


# V15: the boundary of read


@pytest.mark.parametrize("reason_text", ["timeout", "net", "http", "size", "chunked"])
def test_v15b_abort_becomes_the_same_failure(reason_text: str) -> None:
    assert make(_Abort(reason_text))[0].read("x", 1000.0) == Failure(reason_text)  # type: ignore[arg-type]


def test_v15a_unexpected_exception_is_internal() -> None:
    for exc in (RuntimeError("x"), TypeError("x"), ValueError("x"), MemoryError(), KeyError("x"), AttributeError("x")):
        assert make(exc)[0].read("x", 1000.0) == Failure("internal")


@pytest.mark.parametrize("exc", [NetworkBlocked("x"), KeyboardInterrupt(), SystemExit(1), GeneratorExit()])
def test_v15c_base_exceptions_escape(exc: BaseException) -> None:
    adapter, _ = make(exc)
    with pytest.raises(type(exc)):
        adapter.read("x", 1000.0)


def test_v15_a_failure_is_a_value_and_abort_never_leaves_read() -> None:
    adapter, _ = make(_Abort("net"))
    result = adapter.read("x", 1000.0)
    assert isinstance(result, Failure)
    assert not isinstance(result, BaseException)


def test_v15_a_broken_clock_is_internal() -> None:
    def clock() -> float:
        raise RuntimeError("x")

    adapter = OllamaLlm(FakeTransport(chat_reply()), clock, model=MODEL, options=OPTS)
    assert adapter.read("x", 1000.0) == Failure("internal")


# T7: the deadline travels into the transport


def test_t7_the_call_timeout_is_the_smaller_of_the_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "CALL_TIMEOUT", 0.4)
    clock = FakeClock(100.0)
    far = FakeTransport(chat_reply())
    OllamaLlm(far, clock, model=MODEL, options=OPTS).read("x", 110.0)
    assert far.calls[0]["timeout"] == 0.4
    assert far.calls[0]["deadline"] == 110.0
    near = FakeTransport(chat_reply())
    OllamaLlm(near, clock, model=MODEL, options=OPTS).read("x", 100.25)
    assert near.calls[0]["timeout"] == 0.25
    assert near.calls[0]["deadline"] == 100.25


@pytest.mark.parametrize("deadline", [100.0, 99.0, 0.0])
def test_t7_an_expired_deadline_makes_no_call(deadline: float) -> None:
    transport = FakeTransport(chat_reply())
    result = OllamaLlm(transport, FakeClock(100.0), model=MODEL, options=OPTS).read("x", deadline)
    assert result == Failure("timeout")
    assert transport.calls == []


def test_t7_the_rest_is_taken_at_the_call() -> None:
    clock = FakeClock(0.0)
    transport = FakeTransport(lambda body: (clock.advance(1.0), chat_reply())[1])
    adapter = OllamaLlm(transport, clock, model=MODEL, options=OPTS)
    assert isinstance(adapter.read("x", 50.0), Reading)
    assert transport.calls[0]["timeout"] == 30.0  # CALL_TIMEOUT
    assert isinstance(adapter.read("x", 50.0), Reading)
    assert transport.calls[1]["timeout"] == 30.0
    clock.now = 49.0
    adapter.read("x", 50.0)
    assert transport.calls[2]["timeout"] == 1.0


# L1 mirror: the real answers of the live probe pass the same validator

FIXTURES = Path(__file__).parent / "live" / "fixtures"


def real_answers() -> list[Path]:
    return sorted(FIXTURES.glob("chat_*.json"))


def test_l1_mirror_real_answers_pass_the_validator() -> None:
    files = real_answers()
    assert len(files) == len(PROBE_SENTENCES) == 10
    for path in files:
        data = path.read_bytes()
        assert re.search(rb"\d+\.\d+\.\d+\.\d+", data) is None  # no address in a fixture
        result = llm.parse_reply(data, tuple(PROBE_OPTIONS))
        assert isinstance(result, Reading)
        assert result.intent in PROBE_OPTIONS


def test_l1_mirror_null_control_broken_real_answers_fail() -> None:
    for path in real_answers():
        envelope = json.loads(path.read_bytes())
        for key, value in (("done", False), ("done_reason", "length"), ("message", None)):
            broken = dict(envelope)
            broken[key] = value
            with pytest.raises(_Abort) as info:
                llm.parse_reply(json.dumps(broken).encode(), tuple(PROBE_OPTIONS))
            assert info.value.reason == "schema"
        with pytest.raises(_Abort) as info:
            llm.parse_reply(path.read_bytes(), ("only_other",))
        assert info.value.reason == "schema"


def test_max_text_counts_characters_not_bytes() -> None:
    umlauts = "äöüß" * 68 + "äöü"  # 275 characters, 550 bytes
    assert len(umlauts) == 275
    assert read(fields(text=umlauts)) == Reading("reminder", "", umlauts)
    assert reason(read(fields(text=umlauts + "ä"))) == "schema"


# ---- r2: the deadline, the character classes, the user message and the config limits at their edges


@pytest.mark.parametrize("deadline", [math.nan, math.inf, -math.inf])
def test_a_deadline_that_is_not_a_finite_number_fails_without_a_connection(deadline: float) -> None:
    transport = FakeTransport(chat_reply())
    result = OllamaLlm(transport, FakeClock(100.0), model=MODEL, options=OPTS).read("x", deadline)
    assert result == Failure("internal")
    assert transport.calls == []


@pytest.mark.parametrize("char", ["\x1f", "\x7f", "\x80", "\x9f", "\ud800", "\udfff"])
def test_clean_rejects_the_first_and_last_control_and_the_surrogate_edges(char: str) -> None:
    assert reason(read(fields(text="a" + char + "b"))) == "schema"
    assert reason(read(fields(when=char))) == "schema"


@pytest.mark.parametrize("char", [" ", "~", "\xa0", "퟿", "", " ", "é"])
def test_clean_accepts_the_characters_next_to_the_rejected_ones(char: str) -> None:
    assert read(fields(text="a" + char + "b")) == Reading("reminder", "", "a" + char + "b")


@pytest.mark.parametrize("text", ["  lead", "trail  ", "\nnl first", "tab last\t", " \r\n mixed \n ", "  "])
def test_the_user_message_is_the_text_byte_for_byte(text: str) -> None:
    adapter, transport = make()
    adapter.read(text, 1000.0)
    assert json.loads(transport.calls[0]["body"])["messages"][1]["content"] == text


def test_a_label_with_every_allowed_character_is_accepted() -> None:
    label = "abcdefghijklmnopqrstuvwxyz_"
    assert len(label) == 27
    adapter = OllamaLlm(FakeTransport(chat_reply(label)), FakeClock(), model=MODEL, options={label: "x", "b": "y"})
    assert adapter.read("x", 1000.0) == Reading(label, "", "")


def test_the_model_name_limit_is_200_characters() -> None:
    OllamaLlm(FakeTransport(), FakeClock(), model="m" * 200, options=OPTS)
    with pytest.raises(LlmConfigError):
        OllamaLlm(FakeTransport(), FakeClock(), model="m" * 201, options=OPTS)
