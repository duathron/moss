"""Part V4c, task C2, rows F22 and F45: the hash of the finished requests a release is bound to.

`brain.request_hash` builds the requests for fixed, invented texts as they would be sent, and sends nothing.
"""

import hashlib
import json
from datetime import date
from types import MappingProxyType
from typing import Any

import pytest

from moss import brain, claude
from moss.privacy import Filtered, NotSent

DAY = date(2027, 1, 15)


def requests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, date, bytes]]:
    """What `request_hash` builds: run, day and finished bytes."""
    built: list[tuple[str, date, bytes]] = []

    def record(run: str, filtered: Filtered, today: date) -> bytes:
        built.append((run, today, claude.request_bytes(run, filtered, today)))
        return built[-1][2]

    with monkeypatch.context() as patch:
        patch.setattr(brain, "request_bytes", record)
        brain.request_hash()
    return built


def settings(monkeypatch: pytest.MonkeyPatch, run: str, **change: Any) -> None:
    changed = claude.RUN_SETTINGS[run]._replace(**change)
    monkeypatch.setattr(claude, "RUN_SETTINGS", MappingProxyType({**claude.RUN_SETTINGS, run: changed}))


def test_f22_the_hash_covers_the_length_and_the_bytes_of_every_request(monkeypatch: pytest.MonkeyPatch) -> None:
    digest = hashlib.sha256()
    built = requests(monkeypatch)
    for _, _, body in built:
        digest.update(str(len(body)).encode() + b"\0" + body)
    assert brain.request_hash() == digest.hexdigest() and len(built) == len(brain.PROBES) + 1 == 3


def test_f22_the_requests_are_filtered_and_hold_what_a_real_one_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = [json.loads(body) for _, _, body in requests(monkeypatch)]
    texts = json.dumps([body["messages"] for body in bodies], ensure_ascii=False)
    assert "Mika" not in texts and "2019" not in texts
    assert "KIND_1" in texts and "DATUM_1" in texts and "UNBEKANNT_1" in texts
    assert {body["model"] for body in bodies} == {claude.MODEL}


@pytest.mark.parametrize(
    "change",
    [{"system": "Lies."}, {"schema": '{"type":"object"}'}, {"effort": "medium"}, {"max_tokens": 4097}],
    ids=lambda change: next(iter(change)),
)
def test_f22_instruction_schema_effort_and_limit_change_the_hash(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    before = brain.request_hash()
    for run in ("verstehen", "zuordnen"):
        with monkeypatch.context() as patch:
            settings(patch, run, **change)
            assert brain.request_hash() != before, run
    assert brain.request_hash() == before


def test_f22_the_model_changes_the_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    before = brain.request_hash()
    monkeypatch.setattr(claude, "MODEL", "another-model")
    assert brain.request_hash() != before


def test_f43_the_settings_of_another_run_change_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    before = brain.request_hash()
    settings(monkeypatch, "durchdenken", system="Denk.", effort="high", max_tokens=1)
    assert brain.request_hash() == before


def test_f45_the_day_is_fixed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The day in the request is not the day of the clock, so the hash is the same tomorrow."""
    built = requests(monkeypatch)
    assert {(run, day) for run, day, _ in built} == {("verstehen", DAY), ("zuordnen", DAY)}
    assert all(b"Freitag, 15.01.2027" in body for _, _, body in built)


def test_f45_the_day_of_the_filter_is_fixed_too(monkeypatch: pytest.MonkeyPatch) -> None:
    days: list[date] = []

    def record(*args: Any, today: date, **kw: Any) -> Any:
        days.append(today)
        return real(*args, today=today, **kw)

    real = brain.outgoing
    monkeypatch.setattr(brain, "outgoing", record)
    brain.request_hash()
    assert set(days) == {DAY}


def test_f22_a_probe_the_filter_holds_back_gives_no_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brain, "outgoing", lambda *a, **k: NotSent("error"))
    with pytest.raises(RuntimeError):
        brain.request_hash()
