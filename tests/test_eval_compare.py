"""Part 1e-3, rows C1, C3, C3b, C4 and the closed output: `scripts/eval_compare.py` with fakes only.

No real model, no key of a real account, no network (the guard is on and the connection factory is a fake), no
`subprocess` (this file imports the model stack, scan N9). The set lock and the git calls are tested in
`test_eval_git.py`; here the lock is a function the run is given, and the tests prove the run uses what it returns.
"""

import hashlib
import importlib.util
import json
import os
import re
import ssl
import stat
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from moss.brain import LABELS
from moss.llm import Failure, Reading
from moss.scheduler import TZ

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"
NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)
KEY = "sk-ant-" + "A1b2C3d4" * 5
SENTINEL = "Zebrastreifen-Sentinel-4417"
OFFER_AT = (NOW + timedelta(days=1)).replace(hour=15).isoformat()


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cmp() -> ModuleType:
    load("eval_core")
    load("eval_git")
    load("eval_llm")
    load("claude_transport")
    return load("eval_compare")


@pytest.fixture(scope="module")
def eg() -> ModuleType:
    return sys.modules.get("eval_git") or load("eval_git")


# ---- the set and the fakes -------------------------------------------------------------------------------------------


def row(i: int, sentence: str, kind: str = "no_reminder", **expect: Any) -> dict[str, Any]:
    return {"id": f"r{i:03d}", "text": sentence, "expect": {"kind": kind, **expect}}


def set_bytes(rows: list[dict[str, Any]]) -> bytes:
    head = {"synthetic": True, "now": NOW.isoformat(), "tz": "Europe/Berlin", "version": 1}
    return ("\n".join([json.dumps(head), *(json.dumps(r, ensure_ascii=False) for r in rows)]) + "\n").encode("utf-8")


ROWS = [
    row(1, "Erinnere mich morgen um 15 Uhr an den Zahnarzt", "offer", at=OFFER_AT, text="den Zahnarzt"),
    row(2, "Hallo moss"),
    row(3, "Hilfe", "help"),
    row(4, "Erinnere mich morgen an den Zahnarzt", "ask", missing="time"),
    row(
        5,
        "Kannst du mich morgen um 9 Uhr an die Post erinnern?",
        "offer",
        at=(NOW + timedelta(days=1)).replace(hour=9).isoformat(),
        text="die Post",
    ),
    row(6, "Bitte keine Erinnerungen mehr", "pause_hint"),
]
SET = set_bytes(ROWS)
READS: dict[str, Reading | Failure] = {
    ROWS[0]["text"]: Reading("erinnerung", "morgen um 15 Uhr", "den Zahnarzt"),
    ROWS[1]["text"]: Reading("unklar", "", ""),
    ROWS[3]["text"]: Reading("erinnerung", "morgen", "den Zahnarzt"),
    ROWS[4]["text"]: Reading("erinnerung", "morgen um 9 Uhr", "die Post"),
    ROWS[5]["text"]: Reading("pause", "", ""),
}


class Fake:
    """The local model: text -> Reading | Failure | exception."""

    def __init__(self, script: dict[str, Any] | None = None) -> None:
        self.script = script if script is not None else READS
        self.calls: list[str] = []

    def read(self, text: str, deadline: float) -> Reading | Failure:
        self.calls.append(text)
        item = self.script.get(text, Reading("unklar", "", ""))
        if isinstance(item, BaseException):
            raise item
        return item  # type: ignore[no-any-return]


class Clock:
    def __init__(self, step: float = 0.01) -> None:
        self.t = 100.0
        self.step = step

    def __call__(self) -> float:
        self.t += self.step
        return self.t


class Resp:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self._headers.get(name.lower(), default)

    def read(self, size: int = -1) -> bytes:
        size = len(self._body) if size < 0 else size
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk

    def read1(self, size: int = -1) -> bytes:
        return self.read(size)


def answer(reading: Reading | None, stop: str = "end_turn", **over: Any) -> Resp:
    blocks = (
        [{"type": "text", "text": json.dumps({"intent": reading.intent, "when": reading.when, "text": reading.text})}]
        if reading is not None
        else []
    )
    body = {
        "id": "msg_01" + SENTINEL,
        "type": "message",
        "role": "assistant",
        "content": blocks,
        "stop_reason": stop,
        "usage": {"input_tokens": 400, "output_tokens": 30},
    } | over
    return Resp(200, json.dumps(body).encode())


class Conn:
    def __init__(self, owner: Factory, host: str, port: int, context: ssl.SSLContext, timeout: float) -> None:
        self.owner, self.host, self.port, self.context, self.timeout = owner, host, port, context, timeout
        self.sock = None

    def set_debuglevel(self, level: int) -> None:
        return None

    def request(self, method: str, url: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> None:
        self.owner.requests.append(json.loads(body or b"{}"))
        self.owner.headers.append(dict(headers or {}))

    def getresponse(self) -> Resp:
        request = self.owner.requests[-1]
        model = request["model"]
        text = request["messages"][0]["content"]
        item = self.owner.script(model, text)
        if isinstance(item, BaseException):
            raise item
        return item  # type: ignore[no-any-return]

    def close(self) -> None:
        return None


class Factory:
    """The connection factory of the run: records every request, answers by `script(model, text)`."""

    def __init__(self, script: Callable[[str, str], Any] | None = None) -> None:
        self.script = script or (lambda model, text: answer(READS.get(text)))
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.made: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int, context: ssl.SSLContext, timeout: float) -> Conn:
        self.made.append((host, port))
        return Conn(self, host, port, context, timeout)


def deps(cmp: ModuleType, tmp: Path, factory: Factory, local: Fake | None = None, **over: Any) -> Any:
    local = local if local is not None else Fake()
    base: dict[str, Any] = {
        "adapter_factory": lambda url, clock: local,
        "connection_factory": factory,
        "locked_set": lambda repo: SET,
        "src_hash": lambda: "b" * 64,
        "src_at_import": "b" * 64,
        "prompt_hash": lambda a: "a" * 64,
        "clock": Clock(),
        "repo": tmp / "repo",
        "home": tmp / "home",
        "environ": {"MOSS_CLAUDE_KEY": KEY},
    }
    return cmp.Deps(**{**base, **over})


def args(tmp: Path, *extra: str) -> list[str]:
    return ["--url", "http://127.0.0.1:18999", "--out", str(tmp / "out" / "compare.json"), *extra]


def outfiles(tmp: Path) -> list[Path]:
    folder = tmp / "out"
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.exists() else []


def everything_written(tmp: Path, out: str, err: str) -> str:
    parts = [out, err]
    parts += [p.read_bytes().decode("utf-8", errors="replace") for p in outfiles(tmp)]
    return "\n".join(parts)


# ---- a finished run: schema, counts, output ----------------------------------------------------------------------

LABEL_ORDER = ("local", "haiku", "sonnet", "code")
ENTRY_KEYS = {
    "model",
    "judgments",
    "routes",
    "n_llm",
    "code_richtig",
    "gain",
    "loss",
    "p50_ms",
    "p95_ms",
    "max_ms",
    "verdict",
    "api",
}
API_KEYS = {"calls", "input_tokens", "output_tokens", "stop_reasons"}
STOP_WORDS = {"end_turn", "max_tokens", "stop_sequence", "tool_use", "pause_turn", "refusal", "other"}


def test_a_finished_run_writes_a_closed_compare_json_with_four_entries(
    cmp: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    factory = Factory()
    d = deps(cmp, tmp_path, factory)
    assert cmp.main(args(tmp_path), d) == 0
    path = tmp_path / "out" / "compare.json"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    body = json.loads(path.read_bytes())
    assert set(body) == {"schema_version", "set_sha256", "n", "n_distinct", "models"}
    assert body["set_sha256"] == hashlib.sha256(SET).hexdigest() and body["n"] == 6
    assert tuple(body["models"]) == LABEL_ORDER
    for label, entry in body["models"].items():
        assert set(entry) == ENTRY_KEYS, label
        assert sum(entry["judgments"].values()) == 6 and sum(entry["routes"].values()) == 6
    assert body["models"]["local"]["model"] == "qwen3.8:27b"
    assert body["models"]["haiku"]["model"] == "claude-haiku-5-5"
    assert body["models"]["sonnet"]["model"] == "claude-sonnet-5-5"
    assert body["models"]["code"]["model"] == "code" and body["models"]["code"]["api"] is None
    assert body["models"]["local"]["api"] is None
    for label in ("haiku", "sonnet"):
        api = body["models"][label]["api"]
        assert set(api) == API_KEYS and api["calls"] == 5  # the help line never reaches the model
        assert api["input_tokens"] == 5 * 400 and api["output_tokens"] == 5 * 30
        assert api["stop_reasons"] == {"end_turn": 5} and set(api["stop_reasons"]) <= STOP_WORDS
        assert body["models"][label]["routes"]["llm"] == 3 and body["models"][label]["routes"]["llm_label"] == 2
        assert body["models"][label]["n_llm"] == 5
    assert "msg_01" not in path.read_text() and SENTINEL not in path.read_text()
    assert KEY not in everything_written(tmp_path, *capsys.readouterr())
    assert "MOSS_CLAUDE_KEY" not in d.environ


def test_the_output_lines_are_closed(cmp: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, Factory())) == 0
    out = capsys.readouterr()
    for line in out.out.splitlines() + out.err.splitlines():
        assert re.fullmatch(r"compare: [a-z_ ]+( [a-z_0-9]+=[0-9a-z_.,-]+)*", line), line
    assert "Zahnarzt" not in out.out + out.err and SENTINEL not in out.out + out.err
    assert re.search(r"^compare: first haiku stop_reason=end_turn input_tokens=400 output_tokens=30$", out.out, re.M)


def test_each_claude_model_gets_its_own_requests_and_the_set_is_asked_once_each(
    cmp: ModuleType, tmp_path: Path
) -> None:
    factory = Factory()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory)) == 0
    models = [r["model"] for r in factory.requests]
    assert models == ["claude-haiku-5-5"] * 5 + ["claude-sonnet-5-5"] * 5
    assert {h["x-api-key"] for h in factory.headers} == {KEY}


def test_the_local_model_is_asked_through_the_unchanged_adapter(cmp: ModuleType, tmp_path: Path) -> None:
    local = Fake()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, Factory(), local)) == 0
    assert len(local.calls) == 5 + 1  # five lines and the warm-up


def test_the_ledgers_are_finished_runs_moved_aside_and_hold_no_text(cmp: ModuleType, tmp_path: Path) -> None:
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, Factory())) == 0
    names = sorted(p.name for p in outfiles(tmp_path))
    assert names[0] == "compare.json"
    assert len([n for n in names if ".stale-" in n]) >= 3
    for p in outfiles(tmp_path):
        assert "Zahnarzt" not in p.read_text(errors="replace")


# ---- C1: only through the set lock; refusal before any network call ----------------------------------------------


def test_c1_a_refused_set_means_no_call_to_anyone_and_no_file(
    cmp: ModuleType, eg: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(repo: Path) -> bytes:
        raise eg.SetLockError("dirty")

    factory, local = Factory(), Fake()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory, local, locked_set=refuse)) == 2
    assert factory.made == [] and factory.requests == [] and local.calls == []
    assert outfiles(tmp_path) == []
    assert "compare: lock dirty" in capsys.readouterr().err


def test_c1_the_run_uses_the_bytes_the_lock_returned_not_the_file_on_disk(cmp: ModuleType, tmp_path: Path) -> None:
    other = set_bytes([row(1, "Ein ganz anderer Satz, den die Sperre nie sah")])
    repo = tmp_path / "repo"
    (repo / "evals").mkdir(parents=True)
    (repo / "evals" / "synthetic.jsonl").write_bytes(other)
    factory = Factory()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory)) == 0
    texts = {r["messages"][0]["content"] for r in factory.requests}
    assert texts <= {r["text"] for r in ROWS}
    assert json.loads((tmp_path / "out" / "compare.json").read_bytes())["set_sha256"] == hashlib.sha256(SET).hexdigest()


def test_c1_the_default_lock_is_the_one_of_the_first_part(cmp: ModuleType, eg: ModuleType) -> None:
    d = cmp.default_deps()
    assert d.locked_set is sys.modules["eval_git"].locked_set
    assert d.connection_factory is None and d.adapter_factory is None


def fake_git(blobs: dict[str, bytes]) -> Callable[[Any], bytes]:
    def run(args: Any) -> bytes:
        if args[:2] != ["cat-file", "blob"]:
            raise AssertionError(args)
        ref = args[2].split(":")[0]
        if ref not in blobs:
            raise load_git().GitExit
        return blobs[ref]

    return run


def load_git() -> ModuleType:
    return sys.modules["eval_git"]


@pytest.mark.parametrize(
    "case", ["symlink", "changed_byte", "crlf", "fifo", "untracked", "staged_only", "differs_from_origin", "no_origin"]
)
def test_c1_each_case_of_the_lock_refuses_before_any_call(
    cmp: ModuleType, eg: ModuleType, tmp_path: Path, case: str, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "repo"
    (repo / "evals").mkdir(parents=True)
    target = repo / "evals" / "synthetic.jsonl"
    blobs = {"HEAD": SET, "refs/remotes/origin/main": SET}
    if case == "symlink":
        (tmp_path / "real.jsonl").write_bytes(SET)
        target.symlink_to(tmp_path / "real.jsonl")
    elif case == "fifo":
        os.mkfifo(target)
    else:
        target.write_bytes(SET)
    if case == "changed_byte":
        target.write_bytes(SET.replace(b"Hallo", b"Hallu"))
    elif case == "crlf":
        target.write_bytes(SET.replace(b"\n", b"\r\n"))
    elif case == "untracked":
        del blobs["HEAD"]
    elif case == "staged_only":
        blobs["HEAD"] = SET + b" "
    elif case == "differs_from_origin":
        blobs["refs/remotes/origin/main"] = SET + b" "
    elif case == "no_origin":
        del blobs["refs/remotes/origin/main"]
    factory, local = Factory(), Fake()
    d = deps(cmp, tmp_path, factory, local, locked_set=lambda r: eg.locked_set(r, git=fake_git(blobs)), repo=repo)
    assert cmp.main(args(tmp_path), d) == 2
    assert factory.made == [] and local.calls == [] and outfiles(tmp_path) == []
    assert re.search(r"compare: lock [a-z_]+", capsys.readouterr().err)


def test_c1_a_good_lock_passes_the_same_way(cmp: ModuleType, eg: ModuleType, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "evals").mkdir(parents=True)
    (repo / "evals" / "synthetic.jsonl").write_bytes(SET)
    blobs = {"HEAD": SET, "refs/remotes/origin/main": SET}
    d = deps(cmp, tmp_path, Factory(), locked_set=lambda r: eg.locked_set(r, git=fake_git(blobs)), repo=repo)
    assert cmp.main(args(tmp_path), d) == 0


# ---- C3: the key --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", [KEY + "\n", KEY + "€", KEY[:10], "", KEY + " ", "x" * 201, KEY + "\r\nX-Evil: 1", "sk ant " + "x" * 30]
)
def test_c3_a_key_of_the_wrong_shape_stops_the_run_before_any_call(
    cmp: ModuleType, tmp_path: Path, bad: str, capsys: pytest.CaptureFixture[str]
) -> None:
    factory, local = Factory(), Fake()
    d = deps(cmp, tmp_path, factory, local, environ={"MOSS_CLAUDE_KEY": bad})
    assert cmp.main(args(tmp_path), d) == 2
    assert factory.made == [] and factory.requests == [] and local.calls == []
    assert outfiles(tmp_path) == []
    seen = capsys.readouterr()
    assert seen.err.strip() == "compare: abort key" and seen.out == ""
    assert "MOSS_CLAUDE_KEY" not in d.environ


def test_c3_no_key_at_all_and_only_the_other_variable_stop_the_run(cmp: ModuleType, tmp_path: Path) -> None:
    for env in ({}, {"ANTHROPIC_API_KEY": KEY}, {"ANTHROPIC_AUTH_TOKEN": KEY}):
        factory, local = Factory(), Fake()
        assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory, local, environ=dict(env))) == 2
        assert factory.made == [] and local.calls == []


def test_c3_there_is_no_key_option(cmp: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    factory = Factory()
    assert cmp.main([*args(tmp_path), "--api-key", KEY], deps(cmp, tmp_path, factory)) == 2
    assert factory.made == []
    seen = capsys.readouterr()
    assert KEY not in seen.out + seen.err


def test_c3_the_key_is_taken_out_of_the_environment_once_read(cmp: ModuleType) -> None:
    env = {"MOSS_CLAUDE_KEY": KEY, "OTHER": "x"}
    assert cmp.load_key(env) == KEY
    assert env == {"OTHER": "x"}
    env = {"MOSS_CLAUDE_KEY": KEY + "\n"}
    with pytest.raises(cmp.core.EvalAbort):
        cmp.load_key(env)
    assert env == {}


def test_c3_the_real_environment_is_the_default_and_loses_the_variable(
    cmp: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOSS_CLAUDE_KEY", KEY)
    d = cmp.default_deps()
    assert d.environ is os.environ
    assert cmp.load_key(d.environ) == KEY and "MOSS_CLAUDE_KEY" not in os.environ


@pytest.mark.parametrize("leak", ["ssl_error", "http_401", "http_403", "cert_error", "local_exception", "refusal_body"])
def test_c3_no_leak_path_reaches_stdout_stderr_the_file_or_a_ledger(
    cmp: ModuleType, tmp_path: Path, leak: str, capsys: pytest.CaptureFixture[str]
) -> None:
    def script(model: str, text: str) -> Any:
        if leak == "ssl_error":
            return ssl.SSLError(SENTINEL + KEY)
        if leak == "http_401":
            return Resp(401, (SENTINEL + KEY).encode())
        if leak == "http_403":
            return Resp(403, (SENTINEL + KEY).encode())
        if leak == "cert_error":
            return ssl.SSLCertVerificationError(1, SENTINEL + KEY)
        return (
            answer(READS.get(text))
            if leak != "refusal_body"
            else Resp(
                200,
                json.dumps({"stop_reason": "refusal", "content": [{"type": "text", "text": SENTINEL + KEY}]}).encode(),
            )
        )

    local = Fake({t: RuntimeError(SENTINEL + KEY) for t in READS}) if leak == "local_exception" else Fake()
    factory = Factory(script)
    d = deps(cmp, tmp_path, factory, local)
    cmp.main(args(tmp_path), d)
    seen = capsys.readouterr()
    written = everything_written(tmp_path, seen.out, seen.err)
    assert SENTINEL not in written and KEY not in written and "sk-ant" not in written
    assert "MOSS_CLAUDE_KEY" not in d.environ


# ---- C3b ----------------------------------------------------------------------------------------------------------


def test_c3b_a_base_url_and_a_proxy_in_the_environment_change_nothing(
    cmp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    factory = Factory()
    assert (
        cmp.main(
            args(tmp_path),
            deps(cmp, tmp_path, factory, environ={"MOSS_CLAUDE_KEY": KEY, "ANTHROPIC_BASE_URL": "http://127.0.0.1:9"}),
        )
        == 0
    )
    assert factory.made and set(factory.made) == {("api.anthropic.com", 443)}


# ---- C4: a failed line is a line; a stop is a stop ----------------------------------------------------------------


def test_c4_a_timeout_and_a_refusal_are_failed_lines_and_the_run_goes_on(cmp: ModuleType, tmp_path: Path) -> None:
    def script(model: str, text: str) -> Any:
        if text == ROWS[0]["text"]:
            return TimeoutError(SENTINEL)
        if text == ROWS[4]["text"]:
            return answer(None, stop="refusal")
        return answer(READS.get(text))

    factory = Factory(script)
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory)) == 0
    body = json.loads((tmp_path / "out" / "compare.json").read_bytes())
    for label in ("haiku", "sonnet"):
        entry = body["models"][label]
        assert entry["routes"]["failed"] == 2 and entry["routes"]["llm"] == 1
        assert entry["api"]["stop_reasons"] == {"end_turn": 3, "refusal": 1}
        assert entry["api"]["calls"] == 5
    assert body["models"]["local"]["routes"]["failed"] == 0


def test_c4_every_line_failing_stops_that_model_by_the_clock_of_failures_and_writes_no_file(
    cmp: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    many = [row(i, f"Satz Nummer {i} von Familie Muster") for i in range(1, 30)]
    factory = Factory(lambda model, text: TimeoutError(SENTINEL))
    d = deps(cmp, tmp_path, factory, locked_set=lambda r: set_bytes(many))
    assert cmp.main(args(tmp_path), d) == 2
    assert capsys.readouterr().err.strip() == "compare: abort breaker"
    assert len(factory.requests) < len(many)
    assert not (tmp_path / "out" / "compare.json").exists()


@pytest.mark.parametrize(
    ("item", "word"),
    [
        (Resp(401, b"x"), "auth"),
        (Resp(403, b"x"), "auth"),
        (ssl.SSLCertVerificationError(1, "x"), "cert"),
    ],
)
def test_c4_cert_401_403_stop_the_whole_run_with_no_file_and_no_second_call(
    cmp: ModuleType, tmp_path: Path, item: Any, word: str, capsys: pytest.CaptureFixture[str]
) -> None:
    factory = Factory(lambda model, text: item)
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory)) == 2
    assert len(factory.requests) == 1
    assert capsys.readouterr().err.strip() == f"compare: abort {word}"
    assert not (tmp_path / "out" / "compare.json").exists()


def test_c4_a_stop_in_the_second_model_keeps_the_finished_lines_of_the_first_for_a_new_run(
    cmp: ModuleType, tmp_path: Path
) -> None:
    def script(model: str, text: str) -> Any:
        return Resp(401, b"x") if model == "claude-sonnet-5-5" else answer(READS.get(text))

    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, Factory(script))) == 2
    again = Factory()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, again)) == 0
    assert {r["model"] for r in again.requests} == {"claude-sonnet-5-5"}  # haiku: all five lines were resumed
    assert (tmp_path / "out" / "compare.json").exists()


def test_the_source_changing_during_the_run_stops_it(
    cmp: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, Factory(), src_hash=lambda: "c" * 64)) == 2
    assert capsys.readouterr().err.strip() == "compare: abort source_changed"
    assert not (tmp_path / "out" / "compare.json").exists()


def test_a_local_model_that_never_answers_stops_the_run(cmp: ModuleType, tmp_path: Path) -> None:
    local = Fake(
        {t: Failure("net") for t in [*READS, "Erinnere mich morgen um 15 Uhr an den Zahnarzt von Familie Muster"]}
    )
    factory = Factory()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory, local)) == 2
    assert factory.made == []


def test_an_existing_compare_json_is_never_replaced(cmp: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "out").mkdir(mode=0o700)
    (tmp_path / "out" / "compare.json").write_text("mine")
    factory = Factory()
    assert cmp.main(args(tmp_path), deps(cmp, tmp_path, factory)) == 2
    assert factory.made == [] and (tmp_path / "out" / "compare.json").read_text() == "mine"


def test_the_output_may_not_be_in_the_repository(cmp: ModuleType, tmp_path: Path) -> None:
    factory = Factory()
    d = deps(cmp, tmp_path, factory)
    argv = ["--url", "http://127.0.0.1:18999", "--out", str(d.repo / "compare.json")]
    assert cmp.main(argv, d) == 2 and factory.made == []


def test_the_labels_of_the_run_follow_the_brain(cmp: ModuleType) -> None:
    assert tuple(LABELS) == tuple(cmp.core.LABELS)
