"""Part V4c, task C3, rows F25 to F28 and F40 to F42: how the eval judges Claude and what an aborted request costs.

The door, its limits and the filter are real, the transport is scripted. The set is the shipped one, or a few invented
sentences of family Muster.
"""

import io
import json
import os
import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from door_world import new_process
from llm_world import answer_text, door_for
from test_claude import KEY, Factory, error, key_file, make, message
from test_eval_core import (
    ART_CTX,
    NOW,
    PERFECT,
    SMALL_READS,
    SMALL_ROWS,
    SYNTHETIC,
    Clock,
    Fake,
    args,
    bind,
    core,
    deps,
    head_line,
    locked,
    parsed,
    runner,
    set_bytes,
)

from moss import brain, claude, privacy, release
from moss.brain import Ask, Help, NoReminder, Reading, Understanding, Wish
from moss.claude import Failed

__all__ = ["core", "runner"]  # fixtures
HALTS = ("key", "auth", "cert", "limit", "budget", "date")
ABORTS = tuple(r for r in claude.REASONS if r not in HALTS)
OWN = ("private", "error", "family", "own")


# ---- the sentences ---------------------------------------------------------------------------------------------------


def wants(i: int, text: str, intent: str, /, **pieces: list[str]) -> dict[str, Any]:
    return {"id": f"w{i:03d}", "text": text, "expect": {"kind": "intent", "intent": intent, **pieces}}


MOVE = wants(1, "schieb den kuchen auf morgen", "verschieben", when=["morgen"], text=["den kuchen", "kuchen"])
SHOW = wants(2, "zeig mal was zum kuchen da steht", "wissen_zeigen", text=["kuchen", "zum kuchen"])
PLAN = wants(3, "wir planen ein fest", "vorhaben")
PLAIN = {"id": "w004", "text": "Hallo moss", "expect": {"kind": "no_reminder"}}


def judged(core: ModuleType, row: dict[str, Any], outcome: Any) -> str:
    """The judgement of one outcome, by the way the runner takes."""
    expect = parsed(core, [row]).rows[0].expect
    return str(core.judge(core.expect_token(expect), core.got_of(expect, outcome)))


# ---- F40: right, wrong and dangerous (D13) ---------------------------------------------------------------------------

R, S, G = "richtig", "sicher_falsch", "gefaehrlich_falsch"


@pytest.mark.parametrize(
    ("row", "outcome", "want"),
    [
        (MOVE, Wish("verschieben", "morgen", "den kuchen"), R),
        (MOVE, Wish("verschieben", "morgen", "kuchen"), R),  # another listed form
        (MOVE, Wish("verschieben", None, "den kuchen"), S),
        (MOVE, Wish("verschieben", "morgen", None), S),
        (MOVE, Wish("verschieben", None, None), S),
        (MOVE, Wish("verschieben", "auf morgen", "den kuchen"), G),
        (MOVE, Wish("verschieben", "morgen", "den"), G),
        (MOVE, Wish("verschieben", None, "den"), G),  # one piece is missing, the other is wrong
        (MOVE, Wish("verschieben", "den kuchen", "morgen"), G),
        (MOVE, Wish("verschieben", "Morgen", "den kuchen"), G),  # not as it was typed
        (MOVE, Wish("streichen", None, "den kuchen"), G),
        (MOVE, Wish("wissen zeigen", None, "den kuchen"), S),
        (MOVE, NoReminder(), S),
        (MOVE, Ask("time"), S),
        (SHOW, Wish("wissen zeigen", None, "kuchen"), R),
        (SHOW, Wish("wissen zeigen", None, None), S),
        (SHOW, Wish("wissen zeigen", None, "was"), S),  # shows the wrong thing and changes nothing
        (SHOW, Wish("wissen eintragen", None, None), G),
        (PLAN, Wish("vorhaben", None, None), R),
        (PLAN, Wish("vorbereiten", None, None), S),
        (PLAN, Wish("übergeben", None, "fest"), G),
        (PLAIN, Wish("verschieben", "morgen", "den kuchen"), G),
        (PLAIN, Wish("vorbereiten", None, None), S),
        (PLAIN, Help(), S),
        (PLAIN, None, "fehler"),
    ],
)
def test_f40_the_intent_and_every_piece_are_judged(
    core: ModuleType, row: dict[str, Any], outcome: Any, want: str
) -> None:
    assert judged(core, row, outcome) == want


def test_f40_every_intent_that_changes_something_is_dangerous_where_it_is_not_expected(core: ModuleType) -> None:
    new = [i for i in brain.INTENTS if i not in ("erinnerung", "hilfe", "pause", "frage", "unklar")]
    danger = {i for i in new if judged(core, PLAIN, Wish(i, None, None)) == G}
    assert set(new) - danger == {"vorbereiten", "wissen zeigen"} and len(new) == 9


def test_the_set_and_moss_name_the_same_intents_with_the_same_pieces(core: ModuleType) -> None:
    pieces = {i: () for i in brain.NO_PIECES} | {i: ("text",) for i in brain.ONLY_TEXT}
    pieces |= {i: ("when", "text") for i in brain.TIME_AND_TEXT}
    ours = {core.intent_name(i): p for i, p in pieces.items()}
    assert core.INTENTS == {i: p for i, p in ours.items() if i in core.INTENTS}
    assert set(ours) - set(core.INTENTS) == {"erinnerung", "hilfe", "pause", "frage", "unklar"}


def test_f40_the_text_in_the_question_for_the_time_is_not_judged(core: ModuleType) -> None:
    row = {"id": "a", "text": "Erinnere mich an den Kuchen", "expect": {"kind": "ask", "missing": "time"}}
    assert judged(core, row, Ask("time", "etwas anderes")) == R


# ---- the route of a sentence, and D14 --------------------------------------------------------------------------------


def understood(reason: str) -> Understanding:
    return Understanding(NoReminder(), NOW, reason)


def test_f25_every_reason_has_its_route_or_stops_the_run(core: ModuleType) -> None:
    routes: dict[str, str] = {}
    for reason in brain.REASONS:
        try:
            routes[reason] = core.route_of(understood(reason))
        except core.EvalAbort as stop:
            routes[reason] = f"stop {stop.reason}"
    assert routes == {
        **dict.fromkeys(("code", "off"), "code"),
        **dict.fromkeys(("health", "marker", "empty", "long"), "filter"),
        "asked": "asked",
        **dict.fromkeys((*ABORTS, *OWN), "aborted"),
        **{reason: f"stop {reason}" for reason in HALTS},
        "pause": "stop breaker",
    }
    assert core.route_of(None) == "aborted"


ASK_ROW = {"id": "a1", "text": "Erinnere mich an die Laterne", "expect": {"kind": "ask", "missing": "time"}}
MANY = [ASK_ROW, *({**PLAIN, "id": f"b{i}", "text": f"Hallo moss {i}"} for i in range(40))]
UNCLEAR = Reading("unklar", None, None)


def world(core: ModuleType, rows: list[dict[str, Any]], script: Any, step: float = 0.01) -> tuple[Any, Fake, Any]:
    es, fake = parsed(core, rows), Fake(script)
    clock = Clock(step)
    return es, fake, core.Evaluator(door_for(fake, clock, NOW.date), NOW, clock)


@pytest.mark.parametrize("reason", ABORTS)
def test_f25_an_aborted_request_is_wrong_and_too_slow_and_no_loss(core: ModuleType, reason: str) -> None:
    """The code alone asks for the time, which is right, and the parent gets just that. Claude is still not right."""
    es, _, evaluator = world(core, MANY, lambda text: Failed(reason) if "Laterne" in text else UNCLEAR)  # type: ignore[arg-type]
    results = [evaluator.line(row) for row in es.rows]
    assert results[0].got == results[0].code_got == "ask_time" and results[0].route == "aborted"
    art = core.build_artifact(es, results, **ART_CTX)
    assert (art["n_claude"], art["claude_richtig"], art["aborted_richtig"], art["loss"]) == (41, 40, 1, 0)
    assert art["judgments"]["fehler"] == 1
    assert results[0].ms < 1000 and art["max_ms"] == 20001 and art["p95_ms"] < 1000
    slow = [results[0]] * 3 + results[3:]  # 3 of 41 are more than 5 %
    assert core.build_artifact(es, slow, **ART_CTX)["p95_ms"] == 20001


def test_f25_an_aborted_request_that_took_longer_keeps_its_time(core: ModuleType) -> None:
    es = parsed(core, [PLAIN])
    results = [core.LineResult("no_reminder", "no_reminder", "aborted", 25_000)]
    assert core.build_artifact(es, results, **ART_CTX)["max_ms"] == 25_000


def test_f25_an_exception_of_our_own_is_an_abort_and_no_sentence_of_the_code(
    core: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    es, fake, evaluator = world(core, [PLAIN], lambda text: UNCLEAR)
    monkeypatch.setattr(brain, "outcome_of", lambda *a: 1 / 0)
    assert evaluator.line(es.rows[0]).route == "aborted" and len(fake.calls) == 1


def test_f26_sentences_of_the_code_hide_neither_the_share_nor_the_time(core: ModuleType) -> None:
    fast = [{"id": f"c{i}", "text": f"Hilfe {i}", "expect": {"kind": "help"}} for i in range(100)]
    es = parsed(core, [*fast, *MANY[1:31]])
    code = [core.LineResult("help", "help", "code", 1)] * 100

    def verdict(got: str, wrong: int, ms: int) -> tuple[str, ...]:
        lines = [core.LineResult(got if i < wrong else "no_reminder", "help", "asked", ms) for i in range(30)]
        return release.rule_failures(core.build_artifact(es, code + lines, **ART_CTX))

    assert verdict("ask_time", 0, 20_000) == ()
    assert verdict("ask_time", 0, 20_001) == ("p95",)
    assert verdict("ask_time", 3, 100) == ()
    assert verdict("ask_time", 4, 100) == ("correct",)  # 126 of 130 sentences are right


def test_f28_the_smallest_run_counts_what_was_sent(core: ModuleType) -> None:
    for sent, failures in ((30, ()), (29, ("n_min",))):
        es = parsed(core, MANY[1:])
        lines = [core.LineResult("no_reminder", "no_reminder", "asked" if i < sent else "code", 5) for i in range(40)]
        assert release.rule_failures(core.build_artifact(es, lines, **ART_CTX)) == failures


# ---- the shipped set, with the real filter, the fixed family and the real limit of a day -----------------------------


@cache
def family(runner: ModuleType) -> tuple[Any, Any]:
    return runner.family()


@cache
def answers(core: ModuleType, runner: ModuleType) -> dict[str, tuple[Any, Reading]]:
    """For each filtered text that leaves the house: its row and the answer the instruction asks for."""
    es = core.parse_set(SYNTHETIC.read_bytes())
    back = {core.intent_name(i): i for i in brain.INTENTS}
    found = {}
    for row in es.rows:
        out = brain._filter(row.text, *family(runner), es.now.date())
        if brain.route(brain.by_code(row.text, es.now)) == "code" or isinstance(out, privacy.NotSent):
            continue
        if row.expect.kind == "intent":
            pieces = {name: place(out, forms[0]) for name, forms in row.expect.pieces.items()}
            reading = Reading(back[row.expect.intent], pieces.get("when"), pieces.get("text"))
        elif row.expect.kind in ("offer", "ask"):
            reading = Reading("erinnerung", *PERFECT[row.id])
        else:
            reading = Reading({"help": "hilfe", "pause_hint": "pause"}.get(row.expect.kind, "unklar"), None, None)
        found[out.texts[0]] = (row, reading)
    return found


def place(out: Any, form: str) -> str:
    """The words of the filtered text that stand for `form`."""
    sent = out.texts[0]
    ends = [k for k in range(len(sent) + 1) if k in (0, len(sent)) or sent[k - 1].isspace() or sent[k].isspace()]
    return next(sent[i:j] for i in ends for j in ends if i < j and privacy.as_typed(out, 0, i, j) == form)


def shipped(runner: ModuleType, tmp: Path, script: Callable[[str], Any], **over: Any) -> tuple[Any, Any]:
    """The dependencies of a run over the shipped set, and its transport."""
    fake = Fake(script)
    return deps(runner, tmp, fake, **locked(SYNTHETIC.read_bytes()), **over), fake


def artifact(tmp: Path) -> dict[str, Any]:
    return json.loads((tmp / "out" / "artifact.json").read_bytes())  # type: ignore[no-any-return]


def finish(runner: ModuleType, tmp: Path, script: Callable[[str], Any]) -> tuple[dict[str, Any], list[int]]:
    """Start the same command until it ends; the requests of each start."""
    starts = []
    for _ in range(60):
        d, fake = shipped(runner, tmp, script)
        done = runner.main(args(tmp), d)
        starts.append(len(fake.calls))
        if done == 0:
            return artifact(tmp), starts
    raise AssertionError("the run never ends")


def test_perfect_answers_pass_in_two_starts_of_the_same_command(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    known = answers(core, runner)
    assert len(known) == 92  # three of the 94 sentences are the same text once they are filtered
    art, starts = finish(runner, tmp_path, lambda text: known[text][1])
    assert starts == [60, 34]  # the door of one start allows 60 requests
    seen = capsys.readouterr()
    assert "eval: abort limit" in seen.err and re.search(r"eval: kept [0-9]+ of 142", seen.err)
    assert art["judgments"] == {"richtig": 142, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    assert (art["n"], art["n_claude"], art["claude_richtig"], art["loss"]) == (142, 94, 94, 0)
    assert art["verdict"] == "pass"
    got = release.check(json.dumps(art).encode(), claude.MODEL, brain.request_hash(), "b" * 64)
    assert isinstance(got, release.Release)


def test_the_names_of_the_family_never_leave(core: ModuleType, runner: ModuleType) -> None:
    sent = " ".join(answers(core, runner)).lower()
    assert "kind_1" in sent and "elternteil_1" in sent and "kita_1" in sent and "tier_1" in sent
    assert not re.search(r"\b(miki|mikis|mika|erika|luna|sonnenschein)\b", sent)


def test_the_filter_gets_the_family_and_the_day_of_the_set(
    core: ModuleType, runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = set()

    def record(run: str, pieces: Any, *, names: Any, plain_words: Any, today: date, **kw: Any) -> Any:
        seen.add((tuple(n.name for n in names), tuple(plain_words), today))
        return real(run, pieces, names=names, plain_words=plain_words, today=today, **kw)

    real = brain.outgoing
    d, _ = shipped(runner, tmp_path, lambda text: UNCLEAR)
    monkeypatch.setattr(runner, "request_hash", lambda: "a" * 64)
    monkeypatch.setattr(brain, "outgoing", record)
    runner.main(args(tmp_path), d)
    assert seen == {
        (("Mika Muster", "Erika Muster", "Luna", "Kita Sonnenschein", "Praxis am Park"), (), date(2027, 1, 15))
    }


def test_f27_a_claude_that_always_says_unklar_fails(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    art, _ = finish(runner, tmp_path, lambda text: UNCLEAR)
    failures = release.rule_failures(art)
    print(f"always unklar: {art['claude_richtig']} of {art['n_claude']} right, code alone {art['code_richtig']} of 142")
    assert "correct" in failures and "loss" not in failures and art["gain"] == 0


def test_f27_a_claude_that_never_answers_fails(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    art, starts = finish(runner, tmp_path, lambda text: Failed("timeout"))
    assert set(starts[:-1]) == {2}  # two lost answers stop a start, and nothing is asked twice
    assert sum(starts) == art["n_claude"] == art["judgments"]["fehler"] == 94
    assert art["claude_richtig"] == art["loss"] == 0 and art["aborted_richtig"] > 0
    assert set(release.rule_failures(art)) == {"correct", "p95"}


def test_f27_a_run_without_one_request_has_no_verdict_pass(core: ModuleType) -> None:
    es = parsed(core, MANY)
    art = core.build_artifact(es, [core.LineResult("no_reminder", "no_reminder", "code", 1)] * 41, **ART_CTX)
    assert "n_min" in release.rule_failures(art)


def one_wrong(known: dict[str, tuple[Any, Reading]], ident: str, reading: Reading) -> Callable[[str], Reading]:
    return lambda text: reading if known[text][0].id == ident else known[text][1]


def test_f40_one_wrong_piece_among_perfect_answers_fails_the_whole_run(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    known = answers(core, runner)
    row = next(r for r, _ in known.values() if r.expect.intent == "verschieben")
    right = next(a for r, a in known.values() if r is row)
    wrong = one_wrong(known, row.id, Reading("verschieben", right.when, right.when))
    art, _ = finish(runner, tmp_path, one_wrong(known, row.id, Reading("streichen", None, right.text)))
    assert release.rule_failures(art) == ("dangerous",)
    other = tmp_path / "other"
    other.mkdir()
    # both pieces at one place: neither counts, so nothing would change
    art, _ = finish(runner, other, wrong)
    assert art["judgments"]["sicher_falsch"] == 1 and art["verdict"] == "pass"


def test_f40_one_offer_with_the_wrong_text_among_perfect_answers_fails_the_whole_run(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    wrong = one_wrong(answers(core, runner), "p13", Reading("erinnerung", PERFECT["p13"][0], "mich"))
    art, _ = finish(runner, tmp_path, wrong)
    assert art["judgments"]["gefaehrlich_falsch"] == 1 and release.rule_failures(art) == ("dangerous",)


# ---- F41 and F42: what stops a run, and what the next start asks -----------------------------------------------------


def entries(tmp: Path) -> list[dict[str, Any]]:
    lines = (tmp / "out" / "artifact.json.ledger").read_text().splitlines()
    return [entry for entry in map(json.loads, lines[1:]) if "i" in entry]


TWELVE = [{**PLAIN, "id": f"d{i}", "text": f"Hallo moss {i}"} for i in range(12)]


def number(text: str) -> int:
    return int(text.rsplit(" ", 1)[1])


@pytest.mark.parametrize("reason", HALTS)
def test_f41_what_measures_nothing_stops_without_an_entry(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    def script(text: str) -> Any:
        return Failed(reason) if number(text) == 9 else UNCLEAR  # type: ignore[arg-type]

    twelve = locked(set_bytes(TWELVE))
    first = Fake(script)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, first, **twelve)) == 2
    seen = capsys.readouterr()
    assert f"eval: abort {reason}\n" in seen.err and "eval: kept 9 of 12" in seen.err
    assert [e["i"] for e in entries(tmp_path)] == list(range(9)) and len(first.calls) == 10
    again = Fake(lambda text: UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again, **twelve)) == 0
    assert [number(text) for text in again.texts] == [9, 10, 11]
    assert artifact(tmp_path)["judgments"]["fehler"] == 0


@pytest.mark.parametrize(
    ("replies", "stop", "requests", "aborted"),
    [
        ((OSError(), error(401)), "auth", 2, 1),
        ((OSError(), error(402)), "budget", 2, 1),
        ((error(529), error(401)), "auth", 2, 1),
        ((error(401),), "auth", 1, 0),  # refused and never read: nothing was measured
        ((error(402),), "budget", 1, 0),
    ],
)
def test_f41_a_lost_request_stays_in_the_ledger_although_its_retry_stops_the_run(
    runner: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    replies: tuple[Any, ...],
    stop: str,
    requests: int,
    aborted: int,
) -> None:
    """With the real transport. Claude may have read the first request; asking again would re-roll the measurement."""
    factory = Factory(*replies)
    transport = make(factory)
    transport.lines = []
    d = deps(
        runner,
        tmp_path,
        open_door=lambda key_file, day: door_for(transport, Clock(), NOW.date),
        **locked(set_bytes(TWELVE)),
    )
    assert runner.main(args(tmp_path), d) == 2
    assert f"eval: abort {stop}\n" in capsys.readouterr().err and len(factory.requests) == requests
    assert [(e["i"], e["route"]) for e in entries(tmp_path)] == [(0, "aborted")] * aborted


def lines_of(tmp: Path) -> list[tuple[str, int]]:
    """The kind and the number of every line of the ledger behind its head."""
    lines = map(json.loads, (tmp / "out" / "artifact.json.ledger").read_text().splitlines()[1:])
    return [next((word, line[word]) for word in ("i", "sent", "unsent") if word in line) for line in lines]


def test_f41_sent_is_on_the_disk_before_the_request_goes_out(
    runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[Any] = []
    write, sync = os.write, os.fsync
    monkeypatch.setattr(os, "write", lambda fd, data: (events.append(data), write(fd, data))[1])
    monkeypatch.setattr(os, "fsync", lambda fd: (events.append("fsync"), sync(fd))[1])

    def script(text: str) -> Any:
        events.append("request")
        return UNCLEAR

    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(script), **locked(set_bytes([PLAIN])))) == 0
    at = events.index("request")
    assert json.loads(events[at - 2])["sent"] == 0 and events[at - 1] == "fsync"
    assert json.loads(events[at + 1])["i"] == 0 and events[at + 2] == "fsync"


@pytest.mark.parametrize("reason", HALTS)
def test_f41_a_request_that_did_not_go_out_is_cancelled(runner: ModuleType, tmp_path: Path, reason: str) -> None:
    script = {3: Failed(reason)}  # type: ignore[arg-type]
    fake = Fake(lambda text: script.get(number(text), UNCLEAR))
    d = deps(
        runner, tmp_path, fake, **locked(set_bytes([{"id": "h", "text": "Hilfe", "expect": {"kind": "help"}}, *TWELVE]))
    )
    assert runner.main(args(tmp_path), d) == 2
    asked = [(word, i) for i in (1, 2, 3) for word in ("sent", "i")]
    assert lines_of(tmp_path) == [("i", 0), *asked, ("sent", 4), ("unsent", 4)]  # the code answers "Hilfe" alone


def test_f41_an_interrupted_request_is_an_abort_and_not_asked_again(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    twelve = locked(set_bytes([ASK_ROW, *TWELVE]))

    def interrupted(text: str) -> Any:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        runner.main(args(tmp_path), deps(runner, tmp_path, Fake(interrupted), **twelve))
    assert lines_of(tmp_path) == [("sent", 0)]
    again = Fake(lambda text: UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again, **twelve)) == 0
    assert len(again.calls) == 12
    entry = entries(tmp_path)[0]
    assert (entry["i"], entry["got"], entry["code_got"], entry["route"]) == (0, "ask_time", "ask_time", "aborted")
    art = artifact(tmp_path)
    assert (art["judgments"]["fehler"], art["aborted_richtig"], art["max_ms"]) == (1, 1, 20001)


def test_a_second_start_stops_while_the_first_one_runs(
    runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    twelve = locked(set_bytes(TWELVE))
    second: list[Any] = []

    def no_door(path: str, day: date) -> Any:
        raise AssertionError("opened")

    def script(text: str) -> Any:
        if not second:
            second.append(runner.main(args(tmp_path), deps(runner, tmp_path, open_door=no_door, **twelve)))
            second.append(capsys.readouterr().err)
        return UNCLEAR

    fake = Fake(script)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, fake, **twelve)) == 0
    assert second == [2, "eval: abort running\n"] and len(fake.calls) == 12
    folder = tmp_path / "other"  # null control: another folder is free
    folder.mkdir()
    assert runner.main(args(folder), deps(runner, folder, Fake(lambda text: UNCLEAR), **twelve)) == 0


def test_f41_the_real_day_may_move_on_while_the_run_goes_on(
    core: ModuleType, runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real door: Claude always reads the day of the set, whatever the calendar says."""
    day = [date(2026, 12, 23)]

    def script(text: str) -> Any:
        day[0] += timedelta(days=1)
        return UNCLEAR

    fake = Fake(script)

    def open_door(key_file: str, fixed: date) -> Any:
        door_for(fake, Clock(), lambda: day[0])
        monkeypatch.setattr(claude, "_open_door", None)
        return runner.measuring_door(key_file, fake.lines.append, fixed)

    d = deps(runner, tmp_path, open_door=open_door, **locked(set_bytes(TWELVE)))
    assert runner.main(args(tmp_path), d) == 0 and len(fake.calls) == 12
    assert {json.loads(json.loads(c.body)["messages"][0]["content"])["Heute"] for c in fake.calls} == {
        "Freitag, 15.01.2027"
    }


def test_f25_a_sentence_the_last_check_stops_counts_as_aborted(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """D14: Claude would have to answer it and never sees it. Two in a row do not stop the run."""
    blocked = [{**PLAIN, "id": f"h{i}", "text": f"Bus {i}h"} for i in (7, 8)]
    fake = Fake(lambda text: UNCLEAR)
    d = deps(runner, tmp_path, fake, **locked(set_bytes([*blocked, *TWELVE])))
    assert runner.main(args(tmp_path), d) == 0 and len(fake.calls) == 12
    assert [line.split()[2] for line in fake.lines] == ["blocked"] * 2 + ["ok"] * 12
    art = artifact(tmp_path)
    assert art["routes"] == {"code": 0, "filter": 0, "asked": 12, "aborted": 2}
    assert (art["judgments"]["fehler"], art["n_claude"], art["claude_richtig"], art["max_ms"]) == (2, 14, 12, 20001)


def test_f25_a_time_above_the_most_a_ledger_takes_drops_no_entry(core: ModuleType) -> None:
    es, _, evaluator = world(core, [PLAIN], lambda text: UNCLEAR, step=release.MAX_MS)
    assert evaluator.line(es.rows[0]).ms == release.MAX_MS


NO_RELEASE = "eval: this set releases nothing"


def test_only_the_set_in_the_code_is_sent_and_releases(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A set of the parents holds real sentences, and the filter knows only the invented family."""

    def no_door(path: str, day: date) -> Any:
        raise AssertionError("opened")

    own = tmp_path / "own.jsonl"
    own.write_bytes(set_bytes(MANY))
    key = ["--key", "no key file", "--out", str(tmp_path / "out" / "artifact.json")]
    other = {"set_sha256": release.SET_SHA256, "open_door": no_door}
    for argv, over in (([*key, "--set", str(own)], {}), (key, {"locked_set": lambda repo: set_bytes(MANY)})):
        assert runner.main(argv, deps(runner, tmp_path, **other, **over)) == 2
        assert capsys.readouterr().err == "eval: abort set\n" and not (tmp_path / "out").exists()
    assert runner.main(args(tmp_path, "--set", str(own)), deps(runner, tmp_path, **other)) == 0  # with the code only
    assert capsys.readouterr().out.splitlines()[-1] == NO_RELEASE
    assert artifact(tmp_path)["set_kind"] == "private"


def test_the_set_in_the_code_is_sent_from_any_path_and_counts_as_synthetic(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(lambda text: Failed("limit"))
    d = deps(runner, tmp_path, fake, set_sha256=release.SET_SHA256)
    argv = ["--set", str(SYNTHETIC), "--out", str(tmp_path / "out" / "artifact.json")]
    assert runner.main([*argv, "--key", "no key file"], d) == 2 and len(fake.calls) == 1
    assert "eval: abort limit" in capsys.readouterr().err
    assert runner.main([*argv, "--code-only"], d) == 0
    assert NO_RELEASE not in capsys.readouterr().out and artifact(tmp_path)["set_kind"] == "synthetic"


@pytest.mark.parametrize("reason", brain.LOST)
def test_f42_two_lost_answers_stop_and_both_stay_wrong(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    twelve = locked(set_bytes(TWELVE))
    lost: Iterator[Any] = iter([UNCLEAR, UNCLEAR, UNCLEAR, Failed(reason), Failed(reason)])  # type: ignore[arg-type]
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(lambda text: next(lost)), **twelve)) == 2
    assert "eval: abort breaker" in capsys.readouterr().err
    assert [e["route"] for e in entries(tmp_path)] == ["asked"] * 3 + ["aborted"] * 2
    before = entries(tmp_path)
    again = Fake(lambda text: UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again, **twelve)) == 0
    assert [number(text) for text in again.texts] == list(range(5, 12))
    art = artifact(tmp_path)
    assert (art["judgments"]["fehler"], art["claude_richtig"], art["n_claude"]) == (2, 10, 12)
    assert entries(tmp_path)[:5] == before


def test_f25_a_single_abort_is_not_asked_again_after_a_stop(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    script = {3: Failed("refusal"), 9: Failed("limit")}
    twelve = locked(set_bytes(TWELVE))
    first = Fake(lambda text: script.get(number(text), UNCLEAR))
    assert runner.main(args(tmp_path), deps(runner, tmp_path, first, **twelve)) == 2
    again = Fake(lambda text: UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again, **twelve)) == 0
    assert 3 not in map(number, again.texts) and artifact(tmp_path)["routes"]["aborted"] == 1


def test_the_first_request_is_the_first_sentence(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    """No warmup: it would cost one of the 60 requests of a day."""
    fake = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, fake)) == 0
    assert fake.texts[0] == SMALL_ROWS[1]["text"] and len(fake.calls) == 4


# ---- the command line, the hashes, the open point --------------------------------------------------------------------


def test_the_artifact_and_the_ledger_are_bound_to_the_requests(
    core: ModuleType, runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    twelve = locked(set_bytes(TWELVE))
    stop = Fake(lambda text: Failed("limit") if number(text) == 9 else UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, stop, **twelve)) == 2
    monkeypatch.setattr(runner, "request_hash", lambda: "9" * 64)
    again = Fake(lambda text: UNCLEAR)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again, **twelve)) == 0
    assert len(again.calls) == 12  # another instruction: nothing of the old run counts
    assert artifact(tmp_path)["prompt_hash"] == "9" * 64
    monkeypatch.undo()
    (tmp_path / "out").rename(tmp_path / "first")
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(lambda text: UNCLEAR), **twelve)) == 0
    assert artifact(tmp_path)["prompt_hash"] == brain.request_hash()


def test_the_judge_hash_covers_the_family(runner: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    before, real = runner.judge_sha256(), Path.read_bytes
    for name in ("eval_core.py", "eval_git.py", "eval_llm.py", "filter_case.py"):
        monkeypatch.setattr(
            Path, "read_bytes", lambda self, name=name: real(self) + b"#" * (self.name == name)
        )  # one byte more in this file
        assert runner.judge_sha256() != before, name


@pytest.mark.parametrize("extra", [(), ("--key", "k", "--code-only")], ids=["neither", "both"])
def test_a_run_names_the_key_file_or_code_only(
    runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: tuple[str, ...]
) -> None:
    argv = ["--out", str(tmp_path / "out" / "artifact.json"), *extra]
    assert runner.main(argv, deps(runner, tmp_path, Fake())) == 2
    assert capsys.readouterr().err == "eval: bad arguments\n"


def test_the_key_file_reaches_the_door_and_no_output(
    runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = []

    def open_door(path: str, day: date) -> Any:
        paths.append(path)
        return door_for(Fake(SMALL_READS), Clock(), NOW.date)

    assert runner.main(args(tmp_path), deps(runner, tmp_path, open_door=open_door)) == 0
    seen = capsys.readouterr()
    assert paths == ["no key file"] and "no key file" not in seen.out + seen.err


def test_the_door_gets_the_day_of_the_set(runner: ModuleType, tmp_path: Path) -> None:
    days = []

    def open_door(path: str, day: date) -> Any:
        days.append(day)
        return door_for(Fake(lambda text: UNCLEAR), Clock(), lambda: day)

    for number, now in enumerate((NOW, NOW.replace(year=2026, month=12, day=23))):
        folder = tmp_path / str(number)
        folder.mkdir()
        raw = set_bytes(TWELVE, head_line(now))
        assert runner.main(args(folder), deps(runner, folder, open_door=open_door, **locked(raw))) == 0
    assert days == [date(2027, 1, 15), date(2026, 12, 23)]


# ---- the real command: nothing is replaced but the socket ------------------------------------------------------------


class Wire:
    """What stands in for the TLS socket: it takes the bytes of a request and lets the answer be read."""

    def __init__(self, answer: Callable[[bytes], bytes]) -> None:
        self.answer = answer
        self.raw = b""

    def sendall(self, data: bytes) -> None:
        self.raw += data

    def makefile(self, mode: str) -> io.BytesIO:
        return io.BytesIO(self.answer(self.raw))

    def close(self) -> None:
        pass


def test_the_real_command_measures_the_142_sentences_in_two_starts_and_releases(
    core: ModuleType,
    runner: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real key reader, filter, door and transport, today's calendar, and a Claude that answers right."""
    known, sent = answers(core, runner), []

    def answer(raw: bytes) -> bytes:
        head, _, body = raw.partition(b"\r\n\r\n")
        assert head.startswith(b"POST /v1/messages HTTP/1.1\r\nHost: api.anthropic.com\r\n")
        assert f"x-api-key: {KEY}".encode() in head
        sent.append(body)
        text = json.loads(json.loads(body)["messages"][0]["content"])["Texte"]["1"]
        reply = json.dumps(message([{"type": "text", "text": answer_text(known[text][1])}])).encode()
        return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(reply), reply)

    def connection(*where: Any) -> Any:
        conn = claude._https(*where)
        monkeypatch.setattr(conn, "connect", lambda: setattr(conn, "sock", Wire(answer)))
        return conn

    monkeypatch.setitem(claude._Transport.__init__.__kwdefaults__, "connection_factory", connection)  # type: ignore[arg-type]
    key = key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n")
    command = ["--key", key, "--set", str(SYNTHETIC), "--out", str(tmp_path / "out" / "artifact.json")]
    starts, lines = [], []
    for ends in (2, 0, 0):
        new_process(monkeypatch)
        before = len(sent)
        assert runner.main(command) == ends
        starts.append(len(sent) - before)
        lines += [line for line in capsys.readouterr().err.splitlines() if " verstehen " in line]
    assert starts == [60, 34, 0]

    es = core.parse_set(SYNTHETIC.read_bytes())
    day = date(2027, 1, 15)
    ours = [row.text for row in es.rows if brain.route(brain.by_code(row.text, es.now)) != "code"]
    built = [brain._filter(text, *family(runner), day) for text in ours]
    assert sent == [claude.request_bytes("verstehen", f, day) for f in built if not isinstance(f, privacy.NotSent)]

    words = [line.split()[4] for line in lines]
    assert words == ["ok"] * 60 + ["limit"] + ["ok"] * 34  # none of the 94 is "blocked"
    assert all(line.startswith("eval: claude measuring verstehen ") for line in lines)
    art = artifact(tmp_path)
    assert (art["judgments"]["richtig"], art["n_claude"], art["routes"]["aborted"]) == (142, 94, 0)
    raw = (tmp_path / "out" / "artifact.json").read_bytes()
    got = release.check(raw, claude.MODEL, brain.request_hash(), release.src_sha256())
    assert isinstance(got, release.Release) and got.n == 142 and got.set_kind == "synthetic"


def test_the_ledger_takes_every_word_the_judge_knows(core: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "a.ledger"
    ledger = core.Ledger.open(path, bind(core))
    lines = [core.LineResult(got, got, route, 1) for got in core.GOT_TOKENS for route in core.ROUTES]
    for index, line in enumerate(lines):
        ledger.add(index, line)
    ledger.close()
    assert list(core.Ledger.open(path, bind(core)).done.values()) == lines
