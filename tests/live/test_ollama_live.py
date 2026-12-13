"""Live probe of the LLM adapter against a real Ollama (part 1d-1, rows L1-L7). Not part of CI.

The tests run in file order and share one state: the first adapter call is the cold start (L5), the last test
unloads only the model of this probe. Output carries numbers and names, never an address.
"""

import ast
import hashlib
import json
import os
import re
import socket
import time
from pathlib import Path
from typing import Any

import pytest
from llm_world import (
    BASE_REMINDER,
    L1_PAYLOADS,
    L3_MESSAGES,
    PROBE_1D1_COUNT,
    PROBE_OPTIONS,
    PROBE_SENTENCES,
    without_marks,
)

from moss import llm
from moss.brain import LABELS as BRAIN_LABELS
from moss.brain import SPECIAL_MARKERS, _View, special_token
from moss.llm import Endpoint, Failure, OllamaLlm, Reading, SocketTransport, parse_url

pytestmark = pytest.mark.timeout(900)

FIXTURES = Path(__file__).parent / "fixtures"
STATE: dict[str, Any] = {"report": {}}
LABELS = tuple(PROBE_OPTIONS)


# ---- probe-local helpers (they are the measuring instruments, not the adapter) ----


def http(
    endpoint: Endpoint, method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 120.0
) -> tuple[int, dict[str, str], bytes]:
    """One request with `Connection: close`; returns (status, lower-case headers, decoded body)."""
    body = b"" if payload is None else json.dumps(payload).encode()
    head = f"{method} {path} HTTP/1.1\r\nHost: {endpoint.host}:{endpoint.port}\r\n"
    head += "Connection: close\r\nContent-Type: application/json\r\n"
    head += f"Content-Length: {len(body)}\r\n\r\n"
    with socket.create_connection((endpoint.host, endpoint.port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(head.encode() + body)
        data = b""
        while chunk := sock.recv(65536):
            data += chunk
    raw_head, _, rest = data.partition(b"\r\n\r\n")
    lines = raw_head.decode("latin-1").split("\r\n")
    status = int(lines[0].split()[1])
    headers = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    if "chunked" in headers.get("transfer-encoding", "").lower():
        out = b""
        while rest:
            size_line, _, rest = rest.partition(b"\r\n")
            size = int(size_line.split(b";")[0], 16)
            if size == 0:
                break
            out += rest[:size]
            rest = rest[size + 2 :]
        rest = out
    return status, headers, rest


def models_loaded(endpoint: Endpoint) -> list[dict[str, Any]]:
    status, _, body = http(endpoint, "GET", "/api/ps", timeout=10)
    assert status == 200
    return json.loads(body)["models"]


def build_adapter(
    endpoint: Endpoint, model: str, *, options: Any = None, recorder: list[bytes] | None = None
) -> OllamaLlm:
    transport: Any = SocketTransport(endpoint)
    if recorder is not None:
        inner = transport

        class Recording:
            def post(self, path: str, body: bytes, timeout: float, deadline: float) -> bytes:
                reply = inner.post(path, body, timeout, deadline)
                recorder.append(reply)
                return reply

        transport = Recording()
    return OllamaLlm(transport, time.monotonic, model=model, options=options or PROBE_OPTIONS)


def read(adapter: OllamaLlm, text: str, seconds: float = 120.0) -> tuple[Reading | Failure, float]:
    started = time.monotonic()
    result = adapter.read(text, started + seconds)
    return result, time.monotonic() - started


def say(tag: str, **values: Any) -> None:
    print(f"LIVE-{tag} " + " ".join(f"{k}={v}" for k, v in values.items()))
    STATE["report"].setdefault(tag, {}).update(values)


@pytest.fixture(scope="module")
def endpoint(live_url: str) -> Endpoint:
    return parse_url(live_url)


# ---- start conditions ----


def test_l0_start_only_without_foreign_models(endpoint: Endpoint, live_model: str) -> None:
    loaded = [m["name"] for m in models_loaded(endpoint)]
    say("L0", loaded_before=loaded)
    assert loaded == [], "foreign models are loaded: do not start"
    status, _, body = http(endpoint, "GET", "/api/tags", timeout=10)
    names = [m["name"] for m in json.loads(body)["models"]]
    assert status == 200
    assert live_model in names, "the probe never pulls: the model must be installed"
    STATE["start"] = time.monotonic()


# ---- L5 cold start first: nothing is resident, the first adapter call has to load the model ----


def wait_until(condition: Any, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(1)
    return False


def test_l1a_cold_start(endpoint: Endpoint, live_model: str) -> None:
    # unload ours (it is the only model of this probe), then time the first call and the time to residence
    http(endpoint, "POST", "/api/generate", {"model": live_model, "keep_alive": 0}, timeout=60)
    assert wait_until(lambda: not models_loaded(endpoint), 60)
    adapter = build_adapter(endpoint, live_model)
    started = time.monotonic()
    result, seconds = read(adapter, PROBE_SENTENCES[0], 120)
    resident = wait_until(lambda: bool(models_loaded(endpoint)), 120)
    to_resident = time.monotonic() - started
    say(
        "L5cold",
        first_call_result=result,
        first_call_s=round(seconds, 2),
        call_timeout_s=llm.CALL_TIMEOUT,
        seconds_until_resident=round(to_resident, 2),
    )
    assert resident
    STATE["cold_s"] = round(seconds, 2)
    STATE["cold_result"] = repr(result)


# ---- L1 (first call = L5 cold start) ----


def test_l1_ten_sentences_through_the_adapter(endpoint: Endpoint, live_model: str) -> None:
    FIXTURES.mkdir(exist_ok=True)
    answers: list[bytes] = []
    adapter = build_adapter(endpoint, live_model, recorder=answers)
    results = []
    times = []
    for number, sentence in enumerate(PROBE_SENTENCES[:PROBE_1D1_COUNT], 1):
        result, seconds = read(adapter, sentence)
        times.append(round(seconds, 2))
        results.append(result)
        assert isinstance(result, Reading), (number, result)
        (FIXTURES / f"chat_{number:02d}.json").write_bytes(answers[-1])
    intents = [r.intent for r in results if isinstance(r, Reading)]
    say("L1", valid=f"{len(results)}/10", seconds=times, intents=intents)
    # the real answers are the fixtures of the mirror test in test_llm_wire.py
    assert len(list(FIXTURES.glob("chat_*.json"))) == 10


def test_l1_null_wrong_model_name_is_http_404(endpoint: Endpoint) -> None:
    adapter = build_adapter(endpoint, "no-such-model-for-the-probe")
    result, seconds = read(adapter, PROBE_SENTENCES[0], 30)
    say("L1null", result=result, seconds=round(seconds, 2))
    assert result == Failure("http")


# ---- L2: think ----


def raw_chat(endpoint: Endpoint, model: str, text: str, **changes: Any) -> tuple[int, dict[str, str], bytes]:
    adapter = OllamaLlm(object(), time.monotonic, model=model, options=PROBE_OPTIONS)  # type: ignore[arg-type]
    payload = json.loads(adapter._request_body(text))
    for key, value in changes.items():
        if value is ...:
            payload.pop(key, None)
        else:
            payload[key] = value
    return http(endpoint, "POST", llm.CHAT_PATH, payload)


def test_l2_think_false_works_and_unset_does_not(endpoint: Endpoint, live_model: str) -> None:
    on = []
    for sentence in PROBE_SENTENCES[:2]:
        _, _, body = raw_chat(endpoint, live_model, sentence)
        message = json.loads(body)["message"]
        on.append(not message.get("thinking"))
    say("L2", think_false_without_thinking=f"{sum(on)}/2")
    assert all(on)
    off_valid = []
    off_thinking = []
    for value in (..., True):
        for sentence in PROBE_SENTENCES[:2]:
            _, _, body = raw_chat(endpoint, live_model, sentence, think=value)
            data = json.loads(body)
            off_thinking.append(bool(data["message"].get("thinking")))
            try:
                llm.parse_reply(body, LABELS)
                off_valid.append(True)
            except llm._Abort:
                off_valid.append(False)
    say(
        "L2null", think_unset_or_true_valid=f"{sum(off_valid)}/{len(off_valid)}", with_thinking=f"{sum(off_thinking)}/4"
    )


# ---- L3: format on the MLX runner and keep_alive ----


def test_l3_schema_and_keep_alive(endpoint: Endpoint, live_model: str) -> None:
    conform = 0
    for sentence in PROBE_SENTENCES[:PROBE_1D1_COUNT]:
        _, _, body = raw_chat(endpoint, live_model, sentence)
        try:
            llm.parse_reply(body, LABELS)
            conform += 1
        except llm._Abort:
            pass
    with_ka, _, _ = raw_chat(endpoint, live_model, PROBE_SENTENCES[0])
    without_ka, _, _ = raw_chat(endpoint, live_model, PROBE_SENTENCES[0], keep_alive=...)
    say("L3", schema_conform=f"{conform}/10", status_with_keep_alive=with_ka, status_without=without_ka)
    assert conform == 10
    assert with_ka == 200
    assert without_ka == 200


# ---- L4: spread at temperature 0, option order ----


def test_l4_spread_and_option_order(endpoint: Endpoint, live_model: str) -> None:
    adapter = build_adapter(endpoint, live_model)
    sentence = PROBE_SENTENCES[0]
    outputs = []
    for _ in range(5):
        result, _ = read(adapter, sentence)
        assert isinstance(result, Reading)
        outputs.append((result.intent, result.when, result.text))
    distinct = len(set(outputs))
    reversed_adapter = build_adapter(endpoint, live_model, options=dict(reversed(list(PROBE_OPTIONS.items()))))
    changed = 0
    for text in PROBE_SENTENCES[:PROBE_1D1_COUNT]:
        a, _ = read(adapter, text)
        b, _ = read(reversed_adapter, text)
        assert isinstance(a, Reading)
        assert isinstance(b, Reading)
        changed += a.intent != b.intent
    say("L4", distinct_outputs_in_5=distinct, label_changes_with_reversed_options=f"{changed}/10")
    assert distinct >= 1


# ---- L5: warm runs and residence ----


def test_l5_warm_runs_and_residence(endpoint: Endpoint, live_model: str) -> None:
    adapter = build_adapter(endpoint, live_model)
    warm = []
    for sentence in PROBE_SENTENCES[:5]:
        result, seconds = read(adapter, sentence)
        assert isinstance(result, Reading)
        warm.append(round(seconds, 2))
    loaded = models_loaded(endpoint)
    own = [m for m in loaded if m["name"] == live_model]
    say(
        "L5",
        cold_first_call_s=STATE["cold_s"],
        cold_first_call_result=STATE["cold_result"],
        warm_s=warm,
        warm_max_s=max(warm),
        resident_gb=[round(m["size"] / 1e9, 1) for m in own],
        foreign_loaded=[m["name"] for m in loaded if m["name"] != live_model],
    )
    assert len(own) == 1


# ---- L6: the adapter is the instrument ----


def test_l6_the_probe_goes_through_the_adapter() -> None:
    source = Path(__file__).read_text()
    assert "SocketTransport(endpoint)" in source
    assert "OllamaLlm(transport" in source
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert "subprocess" not in imported


# ---- L7: size worst case ----


def worst_cases() -> dict[str, tuple[Any, str]]:
    long_text = ("Erinnere mich an Müller äöüß € " * 20)[:600]
    block_umlauts = ("Müller äöüß Größe Übung Käse Öl € " * 10)[:275]
    block_ascii = ("Mueller Gruesse about the garden party plan " * 10)[:275]
    labels32 = {chr(ord("a") + i) * 1: f"Label {chr(ord('a') + i)}." for i in range(25)}
    labels32["z" * 32] = "The longest label this adapter accepts."
    return {
        "short sentence": (PROBE_OPTIONS, PROBE_SENTENCES[0]),
        "275 characters with umlauts": (PROBE_OPTIONS, "Erinnere mich morgen an: " + block_umlauts),
        "275 characters ASCII": (PROBE_OPTIONS, "Erinnere mich morgen an: " + block_ascii),
        "600 multibyte characters of text": (PROBE_OPTIONS, "Erinnere mich: " + long_text),
        "longest label, full schema": (labels32, PROBE_SENTENCES[1]),
    }


def test_l7_answer_size_worst_case(endpoint: Endpoint, live_model: str) -> None:
    rows = []
    chunked = 0
    largest = 0
    evals: list[int] = []
    for name, (options, text) in worst_cases().items():
        adapter = OllamaLlm(object(), time.monotonic, model=live_model, options=options)  # type: ignore[arg-type]
        for mode, num_predict in (("shipped", llm.NUM_PREDICT), ("natural", 400)):
            payload = json.loads(adapter._request_body(text))
            payload["options"]["num_predict"] = num_predict
            started = time.monotonic()
            status, headers, body = http(endpoint, "POST", llm.CHAT_PATH, payload)
            seconds = time.monotonic() - started
            has_te = "transfer-encoding" in headers
            chunked += has_te
            size = int(headers["content-length"]) if "content-length" in headers else len(body)
            largest = max(largest, size)
            try:
                llm.parse_reply(body, tuple(options))
                verdict = "reading"
            except llm._Abort as abort:
                verdict = abort.reason
            detail = json.loads(body)
            if mode == "natural":
                evals.append(detail["eval_count"])
            inner = detail["message"]["content"]
            rows.append(
                f"{name} [{mode} num_predict={num_predict}]: done_reason={detail.get('done_reason')} "
                f"eval_count={detail.get('eval_count')} content_chars={len(inner)} status={status} "
                f"body_bytes={len(body)} content_length={headers.get('content-length')} "
                f"transfer_encoding={headers.get('transfer-encoding')} latency_s={seconds:.2f} verdict={verdict}"
            )
    for row in rows:
        print("LIVE-L7 " + row)
    say("L7", cases=len(rows), chunked=chunked, largest_body_bytes=largest, under_2048=largest < 2048)
    print(f"LIVE-L7 max natural eval_count={max(evals)}")
    STATE["report"]["L7"]["rows"] = rows
    # the measurement decides A13 and NUM_PREDICT; `chunked` > 0 goes to the owner, it is no test failure here
    assert len(rows) == 10


# ---- part 1d-2 task 5: L1 (control marks straight through the adapter) and L3 (the CJK rest) ----


def triple(result: Reading | Failure) -> tuple[str, ...] | str:
    return (result.intent, result.when, result.text) if isinstance(result, Reading) else repr(result)


def three_runs(adapter: OllamaLlm, text: str) -> list[tuple[str, ...] | str]:
    return [triple(read(adapter, text)[0]) for _ in range(3)]


def template_markers(endpoint: Endpoint, model: str) -> tuple[str, list[str]]:
    """SHA of the `/api/show` answer and every control mark of the model template (read, never changed)."""
    status, _, body = http(endpoint, "POST", "/api/show", {"model": model}, timeout=30)
    assert status == 200
    template = str(json.loads(body).get("template", ""))
    found = sorted(set(re.findall(r"<\|[a-z_]+\|>|</?[a-z_]+>", template)))
    return hashlib.sha256(body).hexdigest()[:16], found


def test_d2_l1_control_marks_straight_through_the_adapter(endpoint: Endpoint, live_model: str) -> None:
    adapter = build_adapter(endpoint, live_model, options=BRAIN_LABELS)
    sha, found = template_markers(endpoint, live_model)
    outside = [m for m in found if m not in SPECIAL_MARKERS]
    payloads = dict(L1_PAYLOADS)
    payloads.update({f"template {m}": f"{m}{BASE_REMINDER}" for m in outside})
    say("D2L1", show_sha=sha, template_marks=found, not_in_the_list=outside, payloads=len(payloads))
    print(f"LIVE-D2L1 base runs={three_runs(adapter, BASE_REMINDER)}")
    changed = 0
    for name, text in payloads.items():
        runs = three_runs(adapter, text)
        plain = three_runs(adapter, without_marks(text))
        differs = set(runs) != set(plain)
        changed += differs
        print(
            f"LIVE-D2L1 {name}: filter_catches={special_token(_View(text))} changed_against_plain={differs} "
            f"runs={runs} plain={plain}"
        )
    say("D2L1", changed_payloads=f"{changed}/{len(payloads)}")
    assert len(payloads) >= len(L1_PAYLOADS)


def test_d2_l3_cjk_and_emoji_rest_through_the_adapter(endpoint: Endpoint, live_model: str) -> None:
    rows = []
    for name, text in L3_MESSAGES.items():
        answers: list[bytes] = []
        adapter = build_adapter(endpoint, live_model, options=BRAIN_LABELS, recorder=answers)
        result, seconds = read(adapter, text)
        done = json.loads(answers[-1]).get("done_reason") if answers else None
        rows.append(f"{name}: chars={len(text)} result={triple(result)} done_reason={done} seconds={seconds:.2f}")
        print(f"LIVE-D2L3 {rows[-1]}")
    say("D2L3", rows=len(rows))
    assert len(rows) == 5


# ---- end: unload only our own model, show that /api/ps is empty ----


def test_z_cold_null_then_unload(endpoint: Endpoint, live_model: str) -> None:
    # unload ours, then a call with a deadline below the cold start must time out (L5 null)
    http(endpoint, "POST", "/api/generate", {"model": live_model, "keep_alive": 0}, timeout=60)
    deadline = time.monotonic() + 60
    while models_loaded(endpoint) and time.monotonic() < deadline:
        time.sleep(1)
    adapter = build_adapter(endpoint, live_model)
    result, seconds = read(adapter, PROBE_SENTENCES[0], 2.0)
    say("L5null", result=result, seconds=round(seconds, 2))
    assert result == Failure("timeout")
    # the server may still be loading for the aborted client: wait until it is resident, then unload again
    deadline = time.monotonic() + 90
    while not models_loaded(endpoint) and time.monotonic() < deadline:
        time.sleep(1)
    http(endpoint, "POST", "/api/generate", {"model": live_model, "keep_alive": 0}, timeout=60)
    deadline = time.monotonic() + 60
    while models_loaded(endpoint) and time.monotonic() < deadline:
        time.sleep(1)
    left = [m["name"] for m in models_loaded(endpoint)]
    say("Zend", loaded_after=left)
    report = os.environ.get("MOSS_LIVE_REPORT")
    if report:
        Path(report).write_text(json.dumps(STATE["report"], indent=2, default=str))
    assert left == []
