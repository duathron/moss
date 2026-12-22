"""Part V2b: the command for the one real call (plan row L7, test T35). Here it only ever meets fakes."""

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest
from door_world import new_process
from test_claude import KEY, MARK, Factory, error, key_file, make, message, ok

from moss import claude
from moss.privacy import NotSent

SCRIPT = Path(__file__).parent.parent / "scripts" / "claude_call.py"
spec = importlib.util.spec_from_file_location("claude_call", SCRIPT)
assert spec is not None and spec.loader is not None
call = importlib.util.module_from_spec(spec)
spec.loader.exec_module(call)

ANSWER = {"type": "text", "text": json.dumps({"thema": MARK})}


def run(
    folder: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], *replies: Any
) -> tuple[int, str, Factory]:
    factory = Factory(*(replies or (ok(message([ANSWER])),)))
    transport = make(factory)
    new_process(monkeypatch)
    monkeypatch.setattr(claude, "_Transport", lambda key: transport)
    code = call.main([key_file(folder, f"MOSS_CLAUDE_KEY={KEY}\n")])
    out, err = capfd.readouterr()
    assert err == ""
    return code, out, factory


def test_t35_it_shows_duration_tokens_and_cost_and_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    code, out, factory = run(tmp_path, monkeypatch, capfd)
    assert code == 0 and len(factory.requests) == 1
    # 400 tokens at 2 USD and 30 at 10 USD a million, 10 % on top for the US: 0.00121
    assert re.sub(r"[0-9]+,[0-9] s|(?<=ms=)[0-9]+", "N", out) == (
        "claude probe ok status=200 ms=N in=400 out=30 DATUM=1 KIND=1 UNBEKANNT=1\n"
        "Ergebnis: ok\nDauer: N\nTokens: 400 hinein, 30 heraus\nKosten: 0,0012 USD (nach den gemeldeten Tokens)\n"
    )
    assert MARK not in out and "KIND_1" not in out and "sk-ant" not in out


def test_the_one_text_is_fixed_and_leaves_filtered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _, _, factory = run(tmp_path, monkeypatch, capfd)
    payload = json.loads(factory.requests[0][2])
    user = json.loads(payload["messages"][0]["content"])
    assert list(user) == ["Heute", "Texte"] and user["Texte"] == {
        "1": "KIND_1 ist am DATUM_1 geboren und geht am Samstag um 15 Uhr mit UNBEKANNT_1 schwimmen."
    }
    assert payload["system"] == claude.RUN_SETTINGS["probe"].system


@pytest.mark.parametrize(
    ("reply", "reason"), [(error(401), "auth"), (error(400, MARK), "http"), (ok(message(stop="refusal")), "refusal")]
)
def test_t35_a_failure_shows_its_fixed_word(
    reply: Any, reason: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    code, out, factory = run(tmp_path, monkeypatch, capfd, reply)
    assert code == 1 and len(factory.requests) == 1
    assert f"Ergebnis: {reason}\n" in out and MARK not in out


def test_t35_without_a_good_key_nothing_is_sent_and_no_path_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    new_process(monkeypatch)
    assert call.main([str(tmp_path / "Mika.env")]) == 1
    out, err = capfd.readouterr()
    assert "Ergebnis: key\n" in out and "Kosten: 0,0000 USD " in out and "Mika" not in out + err


def test_the_cap_stops_before_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    assert call.CAP == 0.50 and 0.05 < call.most_it_can_cost() < call.CAP
    settings = claude.RUN_SETTINGS["probe"]._replace(max_tokens=30_000)  # two requests of it cost over 0.50 USD
    monkeypatch.setattr(call, "RUN_SETTINGS", {"probe": settings})
    code, out, factory = run(tmp_path, monkeypatch, capfd)
    assert (code, out) == (2, "Nicht gestartet: der Aufruf könnte mehr als 0,50 USD kosten.\n")
    assert factory.conns == []


def test_a_text_the_filter_stops_is_not_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(call, "outgoing", lambda *a, **k: NotSent("error"))
    code, out, factory = run(tmp_path, monkeypatch, capfd)
    assert (code, out) == (2, "Nicht gestartet: der Filter ist nicht einsatzbereit.\n") and factory.conns == []


@pytest.mark.parametrize("arguments", [[], ["a", KEY], [f"--key={KEY}"], ["--key", KEY]])
def test_it_takes_the_key_file_and_repeats_nothing(arguments: list[str], capfd: pytest.CaptureFixture[str]) -> None:
    assert call.main(arguments) == 2
    assert capfd.readouterr() == ("Aufruf: claude_call.py PFAD_DER_SCHLUESSELDATEI\n", "")
