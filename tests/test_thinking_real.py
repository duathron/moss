"""Part V5, F31: what `scripts/thinking_cases.py` may spend. Every answer is written by hand."""

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from door_world import open_door
from test_claude import Factory, make, message, ok
from thinking_world import cases, plan_answer, step

from moss import claude, thinking
from moss.claude import Answer, Failed

ASKED = thinking._ask_claude
PLAN = json.dumps(
    plan_answer(titel="Theater", anlass="Theater", zieltag="2026-11-04", schritte=[step(tag="2026-10-01")])
)


class Paid:
    """Stands for `claude.ask` in the script."""

    def __init__(self, result: Callable[[], Any]) -> None:
        self.result, self.calls = result, 0

    def __call__(self, *_: object) -> Any:
        self.calls += 1
        return self.result()


@pytest.fixture
def file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(cases, "ANSWERS", tmp_path / "answers.jsonl")
    monkeypatch.setattr(cases, "measuring_door", lambda key_file, log, day: object())
    return tmp_path / "answers.jsonl"


def paid(monkeypatch: pytest.MonkeyPatch, result: Callable[[], Any]) -> Paid:
    made = Paid(result)
    monkeypatch.setattr(cases, "ask", made)
    return made


def lines(file: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("arguments", "code"),
    [(["P1"], 0), (["--stored"], 1), (["--real"], 2), (["P1", "--real", "key"], 2)],
)
def test_f31_without_the_switch_and_a_key_file_there_is_no_call(
    file: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str], code: int
) -> None:
    def no_door(*_: object) -> None:
        raise AssertionError

    ask = paid(monkeypatch, lambda: Answer(PLAN, 1, 1))
    monkeypatch.setattr(cases, "measuring_door", no_door)
    assert cases.main(arguments) == code
    assert ask.calls == 0 and not file.exists() and thinking._ask_claude is ASKED


def test_f31_the_same_command_goes_on_and_pays_nothing_twice(
    file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = paid(monkeypatch, lambda: Answer(PLAN, 3000, 2000))
    assert cases.main(["--real", "key", "P1"]) == 0
    first = capsys.readouterr().out
    assert ask.calls == 1 and "Vorschlag: Theater, Mittwoch, 04.11.2026" in first
    assert lines(file)[-1]["usd"] == pytest.approx((3000 * 2.2 + 2000 * 11) / 1e6)
    assert cases.main(["--real", "key", "P1", "P2"]) == 0 and ask.calls == 2
    capsys.readouterr()
    assert cases.main(["--stored", "P1"]) == 0 and ask.calls == 2
    assert capsys.readouterr().out.startswith(first[: first.index("Bisher")])


def test_f31_one_start_asks_for_one_day_and_the_next_goes_on(
    file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[tuple[str, date]] = []
    monkeypatch.setattr(cases, "measuring_door", lambda key_file, log, day: opened.append((key_file, day)) or object())
    ask = paid(monkeypatch, lambda: Answer(PLAN, 1, 1))
    assert cases.main(["--real", "key", "P1", "P2", "P6"]) == 1
    assert opened == [("key", date(2026, 9, 14))] and ask.calls == 2  # P1 and P6 have the same day
    assert "Ein Start fragt nur für einen Tag" in capsys.readouterr().out
    assert cases.main(["--real", "key", "P1", "P6", "P2"]) == 0
    assert opened[1:] == [("key", date(2026, 10, 5))] and ask.calls == 3
    assert cases.main(["--real", "key", "P1", "P6", "P2"]) == 0 and len(opened) == 2  # nothing missing, no door


def test_f31_the_real_door_takes_the_day_of_the_situation(
    file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = make(Factory(ok(message([{"type": "text", "text": PLAN}]))))
    door = open_door(monkeypatch, tmp_path, transport, today=lambda: date(2027, 5, 5), fixed=date(2026, 9, 14))
    monkeypatch.setattr(cases, "measuring_door", lambda key_file, log, day: door)
    monkeypatch.setattr(cases, "ask", claude.ask)
    assert cases.main(["--real", "key", "P1"]) == 0 and "antwort" in lines(file)[-1]
    assert cases.main(["--real", "key", "P2"]) == 1 and lines(file)[-1]["grund"] == "date"  # and not for another day


def test_f31_the_cap_is_checked_before_the_call_and_holds_over_all_runs(
    file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = paid(monkeypatch, lambda: Answer(PLAN, 1, 16_000))
    monkeypatch.setattr(cases, "CAP", 0.5)
    assert cases.main(["--real", "key", "P1", "P2", "P3"]) == 1
    # one call may cost up to 0.37 USD and did cost 0.18: a second one could lift the sum over 0.50
    assert ask.calls == 1 and "Angehalten" in capsys.readouterr().out
    assert cases.main(["--real", "key", "P1", "P2", "P3"]) == 1 and ask.calls == 1
    monkeypatch.setattr(cases, "CAP", 0.6)
    assert cases.main(["--real", "key", "P1", "P2", "P3"]) == 1 and ask.calls == 2
    assert cases.CAP == 0.6 and sum({line["versuch"]: line["usd"] for line in lines(file)}.values()) < 0.6


def test_f31_a_second_run_at_the_same_time_asks_nothing(
    file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    codes = []

    def second() -> Answer:
        codes.append(cases.main(["--real", "key", "P2"]))
        return Answer(PLAN, 1, 1)

    ask = paid(monkeypatch, second)
    assert cases.main(["--real", "key", "P1"]) == 0 and codes == [1] and ask.calls == 1
    assert "schon ein echter Lauf" in capsys.readouterr().err
    assert cases.main(["--stored", "P1"]) == 0


def test_f31_the_cap_is_three_dollars_and_no_answer_can_cost_more_than_assumed() -> None:
    assert cases.CAP == 3.0
    assert cases.most_it_can_cost("durchdenken", b"x" * 1000) == pytest.approx(2 * (1000 * 2.2 + 16_000 * 11) / 1e6)


def test_f31_a_run_that_dies_in_a_call_has_paid_the_most(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def die() -> None:
        raise KeyboardInterrupt

    paid(monkeypatch, die)
    with pytest.raises(KeyboardInterrupt):
        cases.main(["--real", "key", "P1"])
    assert thinking._ask_claude is ASKED
    (line,) = lines(file)
    assert line["usd"] > 0.35 and "antwort" not in line
    with file.open("a", encoding="utf-8") as half:
        half.write('{"versuch": 2, "anfr')
    with pytest.raises(KeyboardInterrupt):  # the line after the half one is whole, so this call is counted too
        cases.main(["--real", "key", "P1"])
    assert cases.Answers(file, None).spent == pytest.approx(2 * line["usd"])
    ask = paid(monkeypatch, lambda: Answer(PLAN, 1, 1))
    assert cases.main(["--real", "key", "P1"]) == 0 and ask.calls == 1
    answers = cases.Answers(file, None)
    assert answers.spent > 0.7 and len(answers.stored) == 1


@pytest.mark.parametrize("reason", ["blocked", "date", "limit", "key", "net", "answer"])
def test_f31_a_failure_is_paid_unless_the_door_did_not_send(
    file: Path, monkeypatch: pytest.MonkeyPatch, reason: Any
) -> None:
    ask = paid(monkeypatch, lambda: Failed(reason))
    free = reason in ("blocked", "date", "limit", "budget", "auth", "cert", "key")
    assert cases.main(["--real", "key", "P1", "P6"]) == (1 if free else 0)
    assert ask.calls == (1 if free else 2)
    assert (cases.Answers(file, None).spent == 0) is free


def test_f31_an_answer_to_another_request_is_out_of_date(
    file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paid(monkeypatch, lambda: Answer(PLAN, 1, 1))
    cases.main(["--real", "key", "P1"])
    assert "Veraltet" not in capsys.readouterr().out
    stored = lines(file)
    file.write_text(json.dumps(stored[-1] | {"anfrage": "0" * 64}) + "\n", encoding="utf-8")
    assert cases.main(["--stored", "P1"]) == 1
    out = capsys.readouterr().out
    assert "Veraltet: 1 " in out and "Ohne gespeicherte Antwort: 1 " in out
    cases.main(["--stored", "P2"])
    assert "Veraltet" not in capsys.readouterr().out  # P1 was not looked at
