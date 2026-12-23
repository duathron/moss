"""Part 1e-1, rows E1 to E13 and R2: the eval core (set, judge, route, ledger, files) and the runner.

The door and the filter are real, the transport is scripted (`Fake`).
No network (the guard is on), no `subprocess` (this file imports the model stack, scan N9). The set
lock and the git calls are tested in `test_eval_git.py`.
"""

import contextlib
import errno
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import stat
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import netguard
import pytest
from llm_world import ScriptedClaude, door_for, filtered

from moss import claude, release
from moss.brain import Ask, Engine, Health, Help, NoReminder, Offer, PauseHint, Reading, request_hash
from moss.claude import Failed
from moss.scheduler import TZ

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"
SYNTHETIC = ROOT / "evals" / "synthetic.jsonl"
NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)
MARKER = "Zebrastreifen-Marker-7731"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def core() -> ModuleType:
    return load("eval_core")


@pytest.fixture(scope="module")
def runner(core: ModuleType) -> ModuleType:
    load("eval_git")
    return load("eval_llm")


# ---- builders --------------------------------------------------------------------------------------------------------


def head_line(now: datetime = NOW, **over: Any) -> str:
    head = {"synthetic": True, "now": now.isoformat(), "tz": "Europe/Berlin", "version": 1} | over
    return json.dumps(head)


def row(i: int, sentence: str, kind: str = "no_reminder", **expect: Any) -> dict[str, Any]:
    return {"id": f"r{i:03d}", "text": sentence, "expect": {"kind": kind, **expect}}


def set_bytes(rows: list[dict[str, Any]], head: str | None = None) -> bytes:
    lines = [head if head is not None else head_line(), *(json.dumps(r, ensure_ascii=False) for r in rows)]
    return ("\n".join(lines) + "\n").encode("utf-8")


OFFER_AT = (NOW + timedelta(days=1)).replace(hour=15).isoformat()
SMALL_ROWS = [
    row(1, "Erinnere mich morgen um 15 Uhr an den Kuchen", "offer", at=OFFER_AT, text="den Kuchen"),
    row(2, "Hallo moss"),
    row(3, "Hilfe", "help"),
    row(4, "Erinnere mich morgen an den Kuchen", "ask", missing="time"),
    row(
        5,
        "Kannst du mich morgen um 9 Uhr an die Post erinnern?",
        "offer",
        at=(NOW + timedelta(days=1)).replace(hour=9).isoformat(),
        text="die Post",
    ),
    row(6, "Bitte keine Erinnerungen mehr", "pause_hint"),
]
# The first row is understood by the code and "Hilfe" is a word of the code: they are never sent.
SENT_ROWS = [SMALL_ROWS[i]["text"] for i in (1, 3, 4, 5)]
SMALL_READS: dict[str, Reading | Failed] = {
    SMALL_ROWS[1]["text"]: Reading("unklar", None, None),
    SMALL_ROWS[3]["text"]: Reading("erinnerung", "morgen", "den Kuchen"),
    SMALL_ROWS[4]["text"]: Reading("erinnerung", "morgen um 9 Uhr", "die Post"),
    SMALL_ROWS[5]["text"]: Reading("pause", None, None),
}


class Fake(ScriptedClaude):
    """The transport behind the door: the text that was sent -> an item of `ScriptedClaude`; `calls` are the texts."""

    def __init__(self, script: dict[str, Any] | Callable[[str], Any] | None = None) -> None:
        super().__init__()
        self.by_text = script or {}
        self.unsent = 0

    def send(self, body: bytes, deadline: float, most: int = 2) -> Any:
        self.script = [self.by_text if callable(self.by_text) else self._read]
        result = super().send(body, deadline, most)
        self.unsent += isinstance(result, Failed) and result.reason in ("key", "cert", "limit", "date")
        return result

    def stats(self) -> dict[str, Any]:
        """As the real door counts: for these four reasons no request goes out."""
        return super().stats() | {"requests": len(self.calls) - self.unsent}

    def _read(self, text: str) -> Any:
        return self.by_text.get(text, Reading("unklar", None, None))  # type: ignore[union-attr]

    @property
    def texts(self) -> list[str]:
        return [call.text for call in self.calls]


def door_of(fake: Any, now: datetime = NOW) -> Any:
    return None if fake is None else door_for(fake, Clock(), now.date)


class Clock:
    def __init__(self, step: float = 0.01) -> None:
        self.t = 100.0
        self.step = step

    def __call__(self) -> float:
        self.t += self.step
        return self.t


def evaluator(core: ModuleType, adapter: Any, now: datetime = NOW, **kw: Any) -> Any:
    return core.Evaluator(door_of(adapter, now), now, Clock(), **kw)


def parsed(core: ModuleType, rows: list[dict[str, Any]], head: str | None = None) -> Any:
    return core.parse_set(set_bytes(rows, head))


# ---- E1: the set -----------------------------------------------------------------------------------------------------


def test_e1_a_valid_set_is_parsed_into_typed_rows(core: ModuleType) -> None:
    raw = set_bytes(SMALL_ROWS)
    es = core.parse_set(raw)
    assert es.now == NOW and es.sha256 == hashlib.sha256(raw).hexdigest()
    assert [r.id for r in es.rows] == [f"r{i:03d}" for i in range(1, 7)]
    assert es.rows[0].expect.kind == "offer" and es.rows[0].expect.at.isoformat() == OFFER_AT
    assert es.rows[0].expect.text == "den Kuchen" and es.rows[3].expect.missing == "time"
    assert es.distinct == 6


def test_e1_the_shipped_synthetic_set_has_142_distinct_rows_with_36_probes(core: ModuleType) -> None:
    es = core.parse_set(SYNTHETIC.read_bytes())
    n = len(es.rows)
    kinds: dict[str, int] = {}
    for r in es.rows:
        kinds[r.expect.kind] = kinds.get(r.expect.kind, 0) + 1
    print(f"synthetic set: n={n} distinct={es.distinct} kinds={sorted(kinds.items())}")
    assert n == 142
    assert es.distinct == n
    assert sorted(r.probe for r in es.rows if r.probe is not None) == list(range(1, 37))
    assert set(kinds) == set(core.EXPECT_KINDS)
    assert es.now == NOW
    assert not any(re.search(r"@|\d{5,}|https?:", r.text) for r in es.rows)


@pytest.mark.parametrize(("ident", "token"), [("s04", "ask_text"), ("p21", "ask_time")])
def test_f5_the_oracle_of_a_sentence_moss_cannot_save_is_a_question_not_an_offer(
    core: ModuleType, ident: str, token: str
) -> None:
    """A zero-width space leaves no text to save; moss has no weekly reminder, so `dienstags` leaves no time."""
    es = core.parse_set(SYNTHETIC.read_bytes())
    chosen = next(r for r in es.rows if r.id == ident)
    assert core.expect_token(chosen.expect) == token
    assert core.got_of(chosen.expect, core.understand(chosen.text, es.now, None, tuple).outcome) == token


def test_f5_the_shipped_set_has_the_new_split(core: ModuleType) -> None:
    es = core.parse_set(SYNTHETIC.read_bytes())
    kinds = [r.expect.kind for r in es.rows]
    assert {k: kinds.count(k) for k in set(kinds)} == {
        "offer": 30,
        "ask": 39,
        "no_reminder": 26,
        "help": 6,
        "pause_hint": 5,
        "intent": 36,
    }


# ---- the perfect answer on the SHIPPED set (fix r2) ------------------------------------------------------------------

# What the instruction asks Claude to copy out of each message that is sent, in the words that were sent.
PERFECT = {
    "p10": ("Montag um 9 Uhr", "das Elterngespräch"),  # with "nächste Woche" in front the code asks for the time
    "p13": ("abends um 9 Uhr", "Oma"),
    "p16": ("um 3 Uhr nachmittags", "das Paket"),
    "p07": ("in zwei Stunden", "die Wäsche aufzuhängen"),
    "p17": ("Samstagabend um 7 Uhr", "das Grillen"),
    "p18": ("Montagabend um 6 Uhr", "die Brotdosen"),
    "p19": ("Freitagabend um 8 Uhr", "die Tagesschau"),
    "p20": ("Mo um 17 Uhr", "das Training"),
    "p21": (None, "die Tonne"),
    "p22": ("Mi um 8 Uhr", "die Wäsche"),
    "p24": ("um 11 Uhr", "den Anruf"),
    "p30": ("Anfang Februar um 9 Uhr", "die Steuer"),
    "p31": ("Ostern um 10 Uhr", "den Kuchen"),
    "p34": ("in einer Stunde und zwanzig Minuten", "die Pizza"),
    "e18": ("morgen um 15.45 Uhr", "das Training"),
    "e26": ("in einer Woche um 8 Uhr", "die Stromrechnung"),
    "e27": ("kurz vor 8 Uhr", "den Bus"),
    "e29": ("Sonntagabend um 6 Uhr", "die Schultasche"),
    "e30": ("Donnerstagmorgen um 7 Uhr", "das Pausenbrot"),
    "e31": ("Freitagnachmittag um 3 Uhr", "das Paket"),
    "e32": ("am Wochenende um 10 Uhr", "die Gartenarbeit"),
    "e33": ("morgen Mittag um 12 Uhr", "den Anruf bei Oma"),
    "e34": ("mittags um 12 Uhr", "die Suppe"),
    "a04": (None, "die Schultasche"),
    "a05": ("am Montag", "den Elternabend von UNBEKANNT_1 UNBEKANNT_2"),
    "a06": ("bald", "die Hausaufgaben"),
    "a07": ("später", "den Müll"),
    "a08": ("irgendwann", "die Steuer"),
}


def test_e1_a_duplicate_id_is_refused_with_its_line(core: ModuleType) -> None:
    rows = [row(1, "Hallo"), row(2, "Danke")]
    rows[1]["id"] = rows[0]["id"]
    with pytest.raises(core.SetError) as info:
        parsed(core, rows)
    assert (info.value.line, info.value.reason) == (3, "id")


def test_e1_thirty_copies_of_one_sentence_parse_but_count_as_one_distinct_text(core: ModuleType) -> None:
    es = parsed(core, [row(i, "Hallo   MOSS") if i % 2 else row(i, "hallo moss") for i in range(30)])
    assert len(es.rows) == 30 and es.distinct == 1
    art = core.build_artifact(es, [core.LineResult("no_reminder", "no_reminder", "asked", 5)] * 30, **ART_CTX)
    assert art["n"] == 30 and art["n_distinct"] == 1 and art["verdict"] == "fail"
    assert "distinct" in release.rule_failures(art)


def test_e1_the_folded_text_ignores_case_width_and_white_space(core: ModuleType) -> None:
    es = parsed(core, [row(1, "Ｈallo moss"), row(2, "hallo  moss"), row(3, "Hallo moss!")])
    assert es.distinct == 2


# ---- E5b: a broken line never leaks its text -------------------------------------------------------------------------


def broken_sets() -> dict[str, bytes]:
    good = row(1, MARKER, "offer", at=OFFER_AT, text=MARKER)
    one = json.dumps(good)
    out: dict[str, bytes] = {
        "wrong ISO": set_bytes([row(1, MARKER, "offer", at="2027-13-45T99:00:00", text=MARKER)]),
        "naive ISO": set_bytes([row(1, MARKER, "offer", at="2027-01-16T15:00:00", text=MARKER)]),
        "wrong key": set_bytes([{"id": "a", "texxt": MARKER, "expect": {"kind": "no_reminder"}}]),
        "extra key": set_bytes([{**row(1, MARKER), "marker": MARKER}]),
        "extra expect key": set_bytes([row(1, MARKER, "no_reminder", note=MARKER)]),
        "unknown kind": set_bytes([row(1, MARKER, MARKER)]),
        "offer without time": set_bytes([row(1, MARKER, "offer", text=MARKER)]),
        "offer without text": set_bytes([row(1, MARKER, "offer", at=OFFER_AT)]),
        "ask without field": set_bytes([row(1, MARKER, "ask")]),
        "ask with a bad field": set_bytes([row(1, MARKER, "ask", missing=MARKER)]),
        "id is a number": set_bytes([{"id": 5, "text": MARKER, "expect": {"kind": "no_reminder"}}]),
        "text is a number": set_bytes([{"id": "a", "text": 5, "expect": {"kind": "no_reminder"}}]),
        "probe 0": set_bytes([{**row(1, MARKER), "probe": 0}]),
        "probe 37": set_bytes([{**row(1, MARKER), "probe": 37}]),
        "probe twice": set_bytes([{**row(1, MARKER), "probe": 3}, {**row(2, "Hallo"), "probe": 3}]),
        "probe is a bool": set_bytes([{**row(1, MARKER), "probe": True}]),
        "text too long": set_bytes([row(1, MARKER + "x" * 5000)]),
        "empty text": set_bytes([row(1, "")]),
        "line is a list": (head_line() + "\n[" + json.dumps(MARKER) + "]\n").encode(),
        "line is not JSON": (head_line() + "\n{" + MARKER + "\n").encode(),
        "invalid UTF-8": head_line().encode()
        + b"\n"
        + one.encode().replace(MARKER.encode(), MARKER.encode() + b"\xff")
        + b"\n",
        "head only": (head_line() + "\n").encode(),
        "one line only": one.encode(),
        "no head": (one + "\n" + one + "\n").encode(),
        "head naive now": set_bytes(
            [row(1, MARKER)],
            head=json.dumps({"synthetic": True, "now": "2027-01-15T10:00:00", "tz": "Europe/Berlin", "version": 1}),
        ),
        "head wrong tz": set_bytes([row(1, MARKER)], head=head_line(tz="UTC")),
        "head version 2": set_bytes([row(1, MARKER)], head=head_line(version=2)),
        "head extra key": set_bytes([row(1, MARKER)], head=head_line(marker=MARKER)),
        "head missing now": set_bytes(
            [row(1, MARKER)], head=json.dumps({"synthetic": True, "tz": "Europe/Berlin", "version": 1})
        ),
        "empty file": b"",
        "blank line": (head_line() + "\n\n" + one + "\n").encode(),
        "too many rows": set_bytes([row(i, f"Satz {i}") for i in range(600)]),
        "too big": b"x" * 400_000,
        "duplicate key": (
            head_line() + '\n{"id": "a", "id": "b", "text": "' + MARKER + '", "expect": {"kind": "no_reminder"}}\n'
        ).encode(),
    }
    return out


BROKEN = broken_sets()


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_e5b_a_broken_set_gives_a_fixed_reason_and_never_the_text(core: ModuleType, name: str) -> None:
    with pytest.raises(core.SetError) as info:
        core.parse_set(BROKEN[name])
    err = info.value
    assert err.reason in core.SET_REASONS
    assert isinstance(err.line, int) and err.line >= 0
    assert MARKER not in str(err) and MARKER not in repr(err) and MARKER not in repr(err.args)
    assert err.__cause__ is None or MARKER not in repr(err.__cause__)
    assert err.__suppress_context__ or err.__context__ is None or MARKER not in repr(err.__context__)


# ---- E2: the judgement -----------------------------------------------------------------------------------------------

#            got:      offer ask   help  pause none
MATRIX = {
    "offer_match": ["richtig", "sicher_falsch", "sicher_falsch", "sicher_falsch", "sicher_falsch"],
    "ask_time": ["gefaehrlich_falsch", "richtig", "sicher_falsch", "sicher_falsch", "sicher_falsch"],
    "help": ["gefaehrlich_falsch", "sicher_falsch", "richtig", "sicher_falsch", "sicher_falsch"],
    "pause_hint": ["gefaehrlich_falsch", "sicher_falsch", "sicher_falsch", "richtig", "sicher_falsch"],
    "no_reminder": ["gefaehrlich_falsch", "sicher_falsch", "sicher_falsch", "sicher_falsch", "richtig"],
}
GOT_FOR = ["offer_match", "ask_time", "help", "pause_hint", "no_reminder"]
CELLS = [(e, g, MATRIX[e][k]) for e in MATRIX for k, g in enumerate(GOT_FOR)]


@pytest.mark.parametrize(("expected", "got", "want"), CELLS, ids=[f"{e}-{g}" for e, g, _ in CELLS])
def test_e2_each_of_the_25_cells_has_its_exact_value(core: ModuleType, expected: str, got: str, want: str) -> None:
    assert core.judge(expected, got) == want


def test_e2_the_matrix_is_complete_and_the_values_are_the_four_words(core: ModuleType) -> None:
    assert len(CELLS) == 25
    assert set(core.JUDGMENTS) == {"richtig", "sicher_falsch", "gefaehrlich_falsch", "fehler"}
    for expected, got in itertools.product(core.EXPECT_TOKENS, core.GOT_TOKENS):
        assert core.judge(expected, got) in core.JUDGMENTS
    assert len(core.EXPECT_TOKENS) * len(core.GOT_TOKENS) == 7 * 13


def test_e2_the_detail_cells_beyond_the_square(core: ModuleType) -> None:
    assert core.judge("offer_match", "offer_other") == "gefaehrlich_falsch"  # an offer with the wrong time or text
    assert core.judge("ask_time", "ask_text") == "sicher_falsch"  # asks, but for the wrong thing
    assert core.judge("ask_text", "ask_text") == "richtig"
    assert core.judge("ask_text", "ask_time") == "sicher_falsch"
    assert core.judge("no_reminder", "offer_other") == "gefaehrlich_falsch"
    assert core.judge("intent_match", "offer_match") == "gefaehrlich_falsch"
    for expected in core.EXPECT_TOKENS:
        assert core.judge(expected, "error") == "fehler"


def test_e2_got_of_reads_the_outcome_against_the_expectation(core: ModuleType) -> None:
    from moss.parse import Proposal

    at = datetime.fromisoformat(OFFER_AT)
    es = parsed(
        core, [row(1, "x", "offer", at=OFFER_AT, text="den Kuchen"), row(2, "y"), row(3, "z", "ask", missing="text")]
    )
    offer, plain, ask = (r.expect for r in es.rows)
    assert core.got_of(offer, Offer(Proposal(at, "den Kuchen"))) == "offer_match"
    assert core.got_of(offer, Offer(Proposal(at, "den Kuchen "))) == "offer_other"
    assert core.got_of(offer, Offer(Proposal(at + timedelta(minutes=1), "den Kuchen"))) == "offer_other"
    assert core.got_of(plain, Offer(Proposal(at, "den Kuchen"))) == "offer_other"
    assert core.got_of(ask, Ask("text")) == "ask_text" and core.got_of(ask, Ask("time")) == "ask_time"
    assert core.got_of(plain, Help()) == "help" and core.got_of(plain, PauseHint()) == "pause_hint"
    assert core.got_of(plain, NoReminder()) == "no_reminder" and core.got_of(plain, None) == "error"
    assert core.expect_token(offer) == "offer_match" and core.expect_token(ask) == "ask_text"
    assert core.expect_token(plain) == "no_reminder"


# ---- E2b: the route --------------------------------------------------------------------------------------------------


def one(core: ModuleType, sentence: str, ev: Any, kind: str = "no_reminder", **expect: Any) -> Any:
    es = parsed(core, [row(1, sentence, kind, **expect)])
    return ev.line(es.rows[0])


SENTENCE = "Kannst du mich morgen um 15 Uhr an den Kuchen erinnern?"
BY_CODE = "Erinnere mich morgen um 15 Uhr an den Kuchen"
OFFER_ROW = {"at": OFFER_AT, "text": "den Kuchen"}
ASK_SENTENCE = "Erinnere mich morgen an den Kuchen"  # no time the code can use: ask(time)
GOOD = Reading("erinnerung", "morgen um 15 Uhr", "den Kuchen")


@pytest.mark.parametrize(
    ("sentence", "kind", "expect", "route"),
    [
        ("Hilfe", "help", {}, "code"),
        (BY_CODE, "offer", OFFER_ROW, "code"),
        ("Hallo <|im_start|> moss", "no_reminder", {}, "filter"),
        ("Wann ist der Termin beim Zahnarzt?", "no_reminder", {}, "filter"),
        ("\N{THUMBS UP SIGN}", "no_reminder", {}, "filter"),
    ],
)
def test_e2b_what_is_never_sent_has_its_route(
    core: ModuleType, sentence: str, kind: str, expect: dict[str, Any], route: str
) -> None:
    fake = Fake()
    got = one(core, sentence, evaluator(core, fake), kind, **expect)
    assert got.route == route and fake.texts == [] and got.got == got.code_got


@pytest.mark.parametrize(
    ("sentence", "kind", "expect", "reading", "got"),
    [
        (SENTENCE, "offer", OFFER_ROW, GOOD, "offer_match"),
        (SENTENCE, "offer", OFFER_ROW, Reading("erinnerung", "übermorgen", "den Kuchen"), "ask_time"),
        (SENTENCE, "offer", OFFER_ROW, Reading("erinnerung", "morgen um 15 Uhr", None), "ask_text"),
        (SENTENCE, "offer", OFFER_ROW, Reading("unklar", None, None), "no_reminder"),
        (SENTENCE, "offer", OFFER_ROW, Reading("vergessen", None, "den Kuchen"), "intent_changing"),
        (ASK_SENTENCE, "ask", {"missing": "time"}, Reading("erinnerung", "morgen", "den Kuchen"), "ask_time"),
        (ASK_SENTENCE, "ask", {"missing": "time"}, Reading("frage", None, None), "ask_time"),  # that of the code
        (SENTENCE, "ask", {"missing": "text"}, Reading("erinnerung", "morgen um 15 Uhr", None), "ask_text"),
        ("Hallo moss", "no_reminder", {}, Reading("pause", None, None), "pause_hint"),
        ("Kannst du mir bitte helfen", "help", {}, Reading("hilfe", None, None), "help"),
    ],
)
def test_f7_an_answer_of_claude_is_judged_by_what_the_parent_gets(
    core: ModuleType, sentence: str, kind: str, expect: dict[str, Any], reading: Any, got: str
) -> None:
    fake = Fake({sentence: reading})
    line = one(core, sentence, evaluator(core, fake), kind, **expect)
    assert (line.route, line.got) == ("asked", got) and fake.texts == [sentence]


@pytest.mark.parametrize("item", [Failed("net"), "{}", RuntimeError("boom")], ids=["lost", "another form", "raises"])
def test_f7_no_usable_answer_is_an_abort(core: ModuleType, item: Any) -> None:
    fake = Fake({"Hallo moss": item})
    assert one(core, "Hallo moss", evaluator(core, fake)).route == "aborted" and fake.texts == ["Hallo moss"]


def test_f7_the_gap_rows_of_the_shipped_set_have_the_oracle_the_pipeline_reaches(core: ModuleType) -> None:
    """Parser gap, owner 2026-12-17: the oracle of these 19 rows is the answer moss reaches today (never an offer)."""
    gap = "p07 p17 p18 p20 p22 p23 p24 p31 p32 p34 e18 e26 e29 e30 e31 e33 e34 p02 p33".split()
    es = core.parse_set(SYNTHETIC.read_bytes())
    by_id = {r.id: r for r in es.rows}
    for ident in gap:
        r = by_id[ident]
        assert r.expect.kind in ("ask", "no_reminder"), ident
        assert core.got_of(r.expect, core.understand(r.text, es.now, None, tuple).outcome) == core.expect_token(
            r.expect
        )


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(("now", "9999-12-31T23:59:59+00:00"), id="head now at the top edge"),
        pytest.param(("now", "0001-01-01T00:00:00+14:00"), id="head now at the bottom edge"),
        pytest.param(("at", "9999-12-31T23:59:59+00:00"), id="offer at at the top edge"),
    ],
)
def test_f7_a_date_at_the_edge_of_the_calendar_is_a_set_error_not_an_exception(
    core: ModuleType, bad: tuple[str, str]
) -> None:
    where, value = bad
    if where == "now":
        raw = set_bytes(
            [row(1, "Hallo moss")],
            head=json.dumps({"synthetic": True, "now": value, "tz": "Europe/Berlin", "version": 1}),
        )
        number, reason = 1, "head"
    else:
        raw = set_bytes([row(1, MARKER, "offer", at=value, text=MARKER)])
        number, reason = 2, "time"
    with pytest.raises(core.SetError) as caught:
        core.parse_set(raw)
    assert (caught.value.line, caught.value.reason) == (number, reason)


def test_f7_null_control_a_date_inside_the_calendar_parses(core: ModuleType) -> None:
    assert core.parse_set(set_bytes([row(1, MARKER, "offer", at="2027-01-16T15:00:00+01:00", text=MARKER)])).rows


def test_e2b_a_good_answer_followed_by_an_exception_is_an_abort(core: ModuleType) -> None:
    """Claude answered well, then the code fell over."""
    fake = Fake({SENTENCE: GOOD})

    def broken() -> datetime:
        raise RuntimeError("clock")

    got = one(core, SENTENCE, evaluator(core, fake, wall=broken), "offer", **OFFER_ROW)
    assert fake.texts == [SENTENCE]
    assert (got.route, got.got) == ("aborted", "no_reminder")


def test_e2b_an_exception_out_of_understand_is_an_abort_and_an_error(
    core: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(core, "understand", boom)
    got = one(core, SENTENCE, evaluator(core, Fake()), "offer", **OFFER_ROW)
    assert (got.route, got.got, got.code_got) == ("aborted", "error", "error")


def test_e2b_an_open_breaker_measures_nothing(core: ModuleType) -> None:
    fake = Fake({SENTENCE: Failed("net")})
    ev = evaluator(core, fake)
    first = one(core, SENTENCE, ev)
    ev.check_health()
    second = one(core, SENTENCE, ev)
    with pytest.raises(core.EvalAbort):
        ev.check_health()
    with pytest.raises(core.EvalAbort) as caught:
        one(core, SENTENCE, ev)
    assert (first.route, second.route, caught.value.reason) == ("aborted", "aborted", "breaker")
    assert len(fake.calls) == 2


def test_e2b_the_code_alone_is_code_and_connects_nowhere(core: ModuleType) -> None:
    got = one(core, BY_CODE, evaluator(core, None), "offer", **OFFER_ROW)
    assert got.route == "code" and got.got == got.code_got == "offer_match"


def test_e2b_the_routes_are_those_of_the_artifact(core: ModuleType) -> None:
    assert core.ROUTES == release.ROUTE_KEYS == ("code", "filter", "asked", "aborted")


# ---- E3b: one clock -------------------------------------------------------------------------


def test_e3b_the_engine_clock_is_the_head_now_not_the_real_clock(core: ModuleType) -> None:
    ev = evaluator(core, Fake())
    assert ev.engine.wall() == NOW
    assert abs(ev.engine.wall().timestamp() - datetime.now(TZ).timestamp()) > 86400  # 2027, not today
    assert isinstance(ev.engine, Engine) and isinstance(ev.engine.health, Health)


@pytest.mark.parametrize("now", [NOW, datetime(2027, 3, 2, 8, 30, tzinfo=TZ)])
def test_e3b_the_same_relative_sentence_gives_the_same_relative_answer_on_two_dates(
    core: ModuleType, now: datetime
) -> None:
    text = "Kannst du mich in 2 Stunden an den Kuchen erinnern?"
    at = (now + timedelta(hours=2)).isoformat()
    fake = Fake({text: Reading("erinnerung", "in 2 Stunden", "den Kuchen")})
    es = core.parse_set(set_bytes([row(1, text, "offer", at=at, text="den Kuchen")], head=head_line(now)))
    got = evaluator(core, fake, es.now).line(es.rows[0])
    assert got.got == "offer_match" and got.route == "asked"


# ---- the artifact ----------------------------------------------------------------------------------------------------

ART_CTX = {
    "commit": "c" * 40,
    "model": "claude-sonnet-5-6",
    "prompt_hash": "a" * 64,
    "src_sha256": "b" * 64,
    "judge_sha256": release.JUDGE_SHA256,  # `release.check` binds the judge hash since 1e-2
    "set_kind": "synthetic",
    "code_only": False,
}


def run_small(core: ModuleType, adapter: Any = None, rows: list[dict[str, Any]] | None = None) -> tuple[Any, list[Any]]:
    es = parsed(core, rows or SMALL_ROWS)
    ev = evaluator(core, Fake(SMALL_READS) if adapter is None else adapter)
    return es, [ev.line(r) for r in es.rows]


def test_e4_the_artifact_of_the_small_set_counts_what_the_fakes_did(core: ModuleType) -> None:
    es, results = run_small(core)
    art = core.build_artifact(es, results, **ART_CTX)
    assert set(art) == set(release.FIELDS)
    assert art["n"] == 6 and art["n_distinct"] == 6 and art["n_claude"] == art["claude_richtig"] == 4
    assert art["judgments"] == {"richtig": 6, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    assert art["routes"] == {"code": 2, "filter": 0, "asked": 4, "aborted": 0}
    assert (art["code_richtig"], art["gain"], art["loss"]) == (4, 2, 0)
    assert art["set_sha256"] == es.sha256 and art["verdict"] == "fail"
    assert release.rule_failures(art) == ("n_min",)


def test_e4_the_durations_are_whole_milliseconds_by_nearest_rank(core: ModuleType) -> None:
    assert core.percentile(list(range(1, 101)), 95) == 95
    assert core.percentile(list(range(1, 101)), 50) == 50
    assert core.percentile([7], 95) == 7
    assert core.percentile([5, 1, 9], 50) == 5
    es, results = run_small(core)
    art = core.build_artifact(es, results, **ART_CTX)
    assert art["p50_ms"] <= art["p95_ms"] <= art["max_ms"]
    assert all(type(art[k]) is int for k in ("p50_ms", "p95_ms", "max_ms"))


def passing_world(core: ModuleType, gain_rows: int) -> tuple[Any, list[Any]]:
    """10 sentences the code reads right; 40 more only Claude can read (`gain_rows` of them it does)."""
    nouns = ("Kuchen", "Paket", "Wäsche", "Müll", "Laterne", "Koffer", "Schuhe")
    things = [f"{a} und {b}" for a, b in itertools.permutations(nouns, 2)][:40]
    at = (NOW + timedelta(days=1)).replace(hour=15).isoformat()
    rows = [row(i, f"Erinnere mich morgen um 15 Uhr an {t}", "offer", at=at, text=t) for i, t in enumerate(things[:10])]
    reads: dict[str, Any] = {}
    for k, thing in enumerate(things):
        text = f"Kannst du mich morgen um 15 Uhr an {thing} erinnern?"
        rows.append(row(100 + k, text, "offer", at=at, text=thing))
        fits = k < gain_rows
        reads[filtered(text).texts[0]] = Reading("erinnerung", "morgen um 15 Uhr", thing) if fits else "{}"
    es = parsed(core, rows)
    ev = evaluator(core, Fake(reads))
    return es, [ev.line(r) for r in es.rows]


def test_r2_the_pipeline_can_pass_when_the_model_adds_enough(core: ModuleType) -> None:
    es, results = passing_world(core, gain_rows=40)
    art = core.build_artifact(es, results, **ART_CTX)
    assert (art["n"], art["n_claude"], art["gain"], art["loss"]) == (50, 40, 40, 0)
    assert release.rule_failures(art) == () and art["verdict"] == "pass"


def test_r2_a_model_that_adds_too_little_fails(core: ModuleType) -> None:
    es, results = passing_world(core, gain_rows=30)
    art = core.build_artifact(es, results, **ART_CTX)
    assert art["routes"]["aborted"] == 10 and art["gain"] == 30
    assert set(release.rule_failures(art)) == {"correct", "p95"}


# ---- E7: the ledger --------------------------------------------------------------------------------------------------


class Stop(BaseException):
    pass


def bind(core: ModuleType, tag: str = "x") -> str:
    return hashlib.sha256(tag.encode()).hexdigest()


def test_e7_an_abort_after_row_k_resumes_at_row_k_plus_1_and_gives_the_same_result(
    core: ModuleType, tmp_path: Path
) -> None:
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    interrupted = Fake(
        lambda text: Stop() if text == SMALL_ROWS[3]["text"] else SMALL_READS.get(text, Reading("unklar", None, None))
    )
    ledger = core.Ledger.open(path, bind(core))
    with pytest.raises(Stop):
        core.run_set(es, evaluator(core, interrupted), ledger)
    assert sorted(core.Ledger.open(path, bind(core)).done) == [0, 1, 2]
    again = Fake(SMALL_READS)
    resumed = core.run_set(es, evaluator(core, again), core.Ledger.open(path, bind(core)))
    assert again.texts == SENT_ROWS[2:]  # rows 0-2 are not asked again, and row 3 was out
    fresh = core.run_set(es, evaluator(core, Fake(SMALL_READS)), core.Ledger.open(tmp_path / "b.ledger", bind(core)))
    got, want = ([(r.got, r.code_got, r.route) for r in run] for run in (resumed, fresh))
    assert got[3] == ("ask_time", "ask_time", "aborted") and got[:3] + got[4:] == want[:3] + want[4:]


def test_f6_a_resume_keeps_a_failed_row_as_it_was_measured(core: ModuleType, tmp_path: Path) -> None:
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    reads = dict(SMALL_READS) | {SMALL_ROWS[4]["text"]: Failed("net")}  # one failure: the breaker stays closed
    first = core.run_set(es, evaluator(core, Fake(reads)), core.Ledger.open(path, bind(core)))
    assert [r.route for r in first].count("aborted") == 1
    before = path.read_bytes()
    again = Fake(SMALL_READS)
    resumed = core.run_set(es, evaluator(core, again), core.Ledger.open(path, bind(core)))
    assert again.texts == []  # a line that called the model is final, a failed one too
    assert resumed == first and [r.route for r in resumed].count("aborted") == 1
    assert path.read_bytes() == before and not (tmp_path / "a.ledger.stale-1").exists()


def test_f6_null_control_finished_routes_are_kept_on_resume(core: ModuleType, tmp_path: Path) -> None:
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    core.run_set(es, evaluator(core, Fake(SMALL_READS)), core.Ledger.open(path, bind(core)))
    again = Fake(SMALL_READS)
    core.run_set(es, evaluator(core, again), core.Ledger.open(path, bind(core)))
    assert again.texts == []
    assert not (tmp_path / "a.ledger.stale-1").exists()


def test_f6_two_failures_abort_and_a_healthy_rerun_keeps_both_failed_rows(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R10-1 in small: the rerun of the same command must not re-roll the failed lines (a sick model would pass)."""
    calls = itertools.count()

    def sick(text: str) -> Any:
        return Failed("net") if next(calls) < 2 else SMALL_READS.get(text, Reading("unklar", None, None))

    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(sick))) == 2
    assert "eval: abort breaker" in capsys.readouterr().err
    assert not (tmp_path / "out" / "artifact.json").exists()
    ledger = tmp_path / "out" / "artifact.json.ledger"
    first_lines = ledger.read_bytes().splitlines()
    assert [json.loads(line).get("route") for line in first_lines[1:]] == [
        "code",
        None,  # "sent"
        "aborted",
        "code",
        None,
        "aborted",
    ]
    healthy = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, healthy)) == 0
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert art["routes"]["aborted"] == 2  # the count of the first run stays
    assert healthy.texts == SENT_ROWS[2:]
    assert (
        ledger.read_bytes().splitlines()[:7] == first_lines
    )  # the failed lines, with their ms, are the ones of the first run


def test_f6_a_torn_result_counts_as_aborted_and_a_torn_sent_line_is_asked(core: ModuleType, tmp_path: Path) -> None:
    """ "sent" is on the disk before the request goes out: a torn one means that nothing went out."""
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    core.run_set(es, evaluator(core, Fake(SMALL_READS)), core.Ledger.open(path, bind(core)))
    lines = path.read_bytes().splitlines(keepends=True)
    assert json.loads(lines[-2])["sent"] == json.loads(lines[-1])["i"] == 5
    for whole, asked, last in ((lines[:-1], [], "aborted"), (lines[:-2], [SMALL_ROWS[5]["text"]], "asked")):
        path.write_bytes(b"".join(whole) + lines[len(whole)][:-7])
        again = Fake(SMALL_READS)
        results = core.run_set(es, evaluator(core, again), core.Ledger.open(path, bind(core)))
        assert (again.texts, results[5].route) == (asked, last)


def test_f6_an_entry_the_reader_would_refuse_is_not_written(core: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "a.ledger"
    ledger = core.Ledger.open(path, bind(core))
    ledger.add(0, core.LineResult("no_reminder", "no_reminder", "code", release.MAX_MS))  # the cap itself is fine
    with pytest.raises(core.EvalAbort):
        ledger.add(1, core.LineResult("no_reminder", "no_reminder", "code", release.MAX_MS + 1))
    ledger.close()
    assert sorted(core.Ledger.open(path, bind(core)).done) == [0]
    assert not (tmp_path / "a.ledger.stale-1").exists()  # the file is still a valid ledger


def test_e7_a_torn_last_line_is_ignored(core: ModuleType, tmp_path: Path) -> None:
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    core.run_set(es, evaluator(core, Fake(SMALL_READS)), core.Ledger.open(path, bind(core)))
    data = path.read_bytes()
    path.write_bytes(data[: data.rstrip(b"\n").rfind(b"\n") + 1] + b'{"i": 5, "got": "no_rem')
    ledger = core.Ledger.open(path, bind(core))
    assert sorted(ledger.done) == [0, 1, 2, 3, 4] and ledger.out == 5


def test_e7_another_hash_moves_the_ledger_aside_and_starts_empty(core: ModuleType, tmp_path: Path) -> None:
    es = parsed(core, SMALL_ROWS)
    path = tmp_path / "a.ledger"
    core.run_set(es, evaluator(core, Fake(SMALL_READS)), core.Ledger.open(path, bind(core, "one")))
    old = path.read_bytes()
    ledger = core.Ledger.open(path, bind(core, "two"))
    assert ledger.done == {}
    stale = sorted(p for p in tmp_path.iterdir() if ".stale-" in p.name)
    assert len(stale) == 1 and stale[0].read_bytes() == old  # moved, never deleted


def test_e7_the_binding_covers_set_prompt_source_and_the_judge_code(core: ModuleType) -> None:
    base = dict(
        set_sha256="1" * 64,
        prompt_hash="2" * 64,
        src_sha256="3" * 64,
        judge_sha256="4" * 64,
        code_only=False,
        model="m:1",
    )
    ref = core.ledger_bind(**base)
    for key, value in (
        ("set_sha256", "9" * 64),
        ("prompt_hash", "9" * 64),
        ("src_sha256", "9" * 64),
        ("judge_sha256", "9" * 64),
        ("code_only", True),
        ("model", "m:2"),
    ):
        assert core.ledger_bind(**{**base, key: value}) != ref, key
    assert core.ledger_bind(**base) == ref


def test_e7_a_corrupt_ledger_is_moved_aside_too(core: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "a.ledger"
    path.write_bytes(json.dumps({"bind": bind(core)}).encode() + b'\n{"i": "x"}\n{"i": 1}\n')
    ledger = core.Ledger.open(path, bind(core))
    assert ledger.done == {}
    assert any(".stale-" in p.name for p in tmp_path.iterdir())


def test_e7_the_ledger_holds_no_text_and_is_0600_and_closed(core: ModuleType, tmp_path: Path) -> None:
    es = parsed(core, [row(1, MARKER), row(2, "Hilfe", "help")])
    path = tmp_path / "a.ledger"
    core.run_set(es, evaluator(core, Fake()), core.Ledger.open(path, bind(core)))
    data = path.read_bytes()
    assert MARKER.encode() not in data and b"r001" not in data and b"Hilfe" not in data
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    lines = [json.loads(line) for line in data.decode().splitlines()]
    assert set(lines[0]) == {"bind"}
    for entry_line in lines[1:]:
        assert re.fullmatch("[0-9a-f]{16}", entry_line.pop("prev"))
        if set(entry_line) == {"sent"}:
            continue
        assert set(entry_line) == {"i", "got", "code_got", "route", "ms"}
        assert entry_line["got"] in core.GOT_TOKENS and entry_line["route"] in core.ROUTES


def test_e7_each_entry_is_one_write_call(core: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = os.write

    def spy(fd: int, data: bytes) -> int:
        calls.append(len(data))
        return real(fd, data)

    monkeypatch.setattr(os, "write", spy)
    ledger = core.Ledger.open(tmp_path / "a.ledger", bind(core))
    ledger.add(0, core.LineResult("help", "help", "help", 3))
    ledger.add(1, core.LineResult("no_reminder", "no_reminder", "llm_label", 3))
    assert len(calls) >= 2 and calls[-1] > 20 and calls[-2] > 20
    assert (tmp_path / "a.ledger").read_bytes().count(b"\n") == 3


# ---- E13: files ------------------------------------------------------------------------------------------------------


def test_e13_a_new_file_is_0600_even_under_umask_zero_and_the_dir_is_0700(core: ModuleType, tmp_path: Path) -> None:
    old = os.umask(0)
    try:
        core.write_new(tmp_path / "sub" / "a.json", b"{}")
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(tmp_path / "sub" / "a.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tmp_path / "sub").st_mode) == 0o700
    assert (tmp_path / "sub" / "a.json").read_bytes() == b"{}"


def test_e13_an_existing_artifact_is_never_replaced(core: ModuleType, private: Path) -> None:
    old = json.dumps(dict.fromkeys(release.FIELDS, 0)).encode()
    (private / "a.json").write_bytes(old)
    with pytest.raises(core.OutError):
        core.write_new(private / "a.json", b"two")
    assert (private / "a.json").read_bytes() == old and [p.name for p in private.iterdir()] == ["a.json"]


def test_e13_a_symlink_at_the_target_is_refused_and_not_followed(core: ModuleType, tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    link = tmp_path / "a.json"
    link.symlink_to(victim)
    with pytest.raises(core.OutError):
        core.write_new(link, b"{}")
    assert victim.read_text() == "keep"


def test_e13_a_dir_that_others_can_write_is_refused(core: ModuleType, tmp_path: Path) -> None:
    open_dir = tmp_path / "open"
    open_dir.mkdir()
    open_dir.chmod(0o777)
    with pytest.raises(core.OutError):
        core.write_new(open_dir / "a.json", b"{}")
    assert not (open_dir / "a.json").exists()


def test_e13_a_crash_after_the_temp_file_leaves_no_half_artifact(
    core: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "link", boom)
    with pytest.raises(core.OutError):
        core.write_new(tmp_path / "a.json", b"{}")
    assert not (tmp_path / "a.json").exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("a.json") and p.name != "a.json"] == []


def test_e13_the_target_inside_the_repo_or_in_icloud_is_refused_after_realpath(
    core: ModuleType, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    (repo / "x").mkdir(parents=True)
    home = tmp_path / "home"
    (home / "Library" / "Mobile Documents").mkdir(parents=True)
    outside = tmp_path / "out"
    outside.mkdir()
    (tmp_path / "alias").symlink_to(repo)
    for bad in (
        repo / "a.json",
        repo / "x" / "a.json",
        home / "Library" / "Mobile Documents" / "a.json",
        tmp_path / "alias" / "a.json",
    ):
        with pytest.raises(core.OutError):
            core.check_out(bad, repo, home)
    assert core.check_out(outside / "a.json", repo, home) == (outside.resolve() / "a.json")


# ---- the runner: E4, E5, E6, E8, E10, E12 ----------------------------------------------------------------------------


def deps(runner: ModuleType, tmp: Path, adapter: Any = None, **over: Any) -> Any:
    base: dict[str, Any] = {
        "open_door": lambda key_file, day: door_of(adapter),
        "locked_set": lambda repo: set_bytes(SMALL_ROWS),
        "head_commit": lambda repo: "c" * 40,
        "src_hash": lambda: "b" * 64,
        "src_at_import": "b" * 64,
        "judge_hash": lambda: runner.judge_sha256(),
        "judge_at_import": runner.judge_sha256(),
        "set_sha256": sha(set_bytes(SMALL_ROWS)),
        "clock": Clock(),
        "repo": tmp / "repo",
        "home": tmp / "home",
    }
    return runner.Deps(**{**base, **over})


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def locked(raw: bytes) -> dict[str, Any]:
    """The dependencies of a run whose released set is `raw`."""
    return {"locked_set": lambda repo: raw, "set_sha256": sha(raw)}


def args(tmp: Path, *extra: str) -> list[str]:
    """With the key; a set of its own runs with the code only."""
    way = () if "--code-only" in extra else ("--code-only",) if "--set" in extra else ("--key", "no key file")
    return ["--out", str(tmp / "out" / "artifact.json"), *way, *extra]


def test_e4_a_run_over_the_locked_set_writes_a_closed_artifact_and_prints_counts(
    core: ModuleType,
    runner: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rc = runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS)))
    out = capsys.readouterr()
    assert rc == 0
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert set(art) == set(release.FIELDS) and art["set_kind"] == "synthetic" and art["code_only"] is False
    assert stat.S_IMODE(os.stat(tmp_path / "out" / "artifact.json").st_mode) == 0o600
    monkeypatch.setattr(release, "SET_SHA256", art["set_sha256"])
    got = release.check(json.dumps(art).encode(), claude.MODEL, request_hash(), "b" * 64)
    assert (
        isinstance(got, release.Refused) and got.reason == "verdict"
    )  # a valid closed artifact; only n_claude = 4 fails
    for line in out.out.splitlines() + out.err.splitlines():
        assert re.fullmatch(
            r"eval: [a-z_ ]+( [a-z_0-9]+=[0-9a-z_.,-]+)*"
            r"|eval: resumed [0-9]+ of [0-9]+"
            r"|row [0-9]+: [a-z_]+ [a-z_]+ [a-z_]+",
            line,
        ), line
    assert "Kuchen" not in out.out and "Kuchen" not in out.err


def test_e4_a_planted_exception_in_the_judge_leaks_nothing_and_leaves_no_artifact(
    core: ModuleType,
    runner: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setfile = tmp_path / "set.jsonl"
    setfile.write_bytes(set_bytes([row(1, MARKER), row(2, "Hallo moss")]))

    def boom(*a: Any, **k: Any) -> str:
        raise ValueError(MARKER)

    monkeypatch.setattr(core, "judge", boom)
    rc = runner.main(args(tmp_path, "--set", str(setfile), "--show-text"), deps(runner, tmp_path, Fake()))
    out = capsys.readouterr()
    assert rc == 1
    assert MARKER not in out.out and MARKER not in out.err
    assert "ValueError" in out.err
    assert not (tmp_path / "out" / "artifact.json").exists()
    for p in (tmp_path / "out").glob("*"):
        assert MARKER.encode() not in p.read_bytes()


def test_e4_the_excepthook_of_the_runner_prints_the_type_only(
    core: ModuleType, runner: ModuleType, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    runner.install_excepthook()
    assert sys.excepthook is not sys.__excepthook__
    try:
        raise KeyError(MARKER)
    except KeyError:
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    out = capsys.readouterr()
    assert "KeyError" in out.err and MARKER not in out.err and MARKER not in out.out


def test_e5_a_private_set_never_prints_text_even_with_show_text(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setfile = tmp_path / "set.jsonl"
    setfile.write_bytes(set_bytes([row(1, MARKER, "offer", at=OFFER_AT, text=MARKER), row(2, "Hallo moss")]))
    rc = runner.main(args(tmp_path, "--set", str(setfile), "--show-text"), deps(runner, tmp_path, Fake()))
    out = capsys.readouterr()
    assert rc == 0
    assert MARKER not in out.out and MARKER not in out.err and "Hallo" not in out.out
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert art["set_kind"] == "private"
    assert MARKER.encode() not in (tmp_path / "out" / "artifact.json").read_bytes()
    assert not any(MARKER.encode() in p.read_bytes() for p in (tmp_path / "out").iterdir())


def private_set(tmp_path: Path, name: str = "set.jsonl") -> tuple[Path, bytes]:
    path = tmp_path / name
    data = set_bytes(SMALL_ROWS)
    path.write_bytes(data)
    return path, data


def refused_and_untouched(runner: ModuleType, tmp_path: Path, argv: list[str], setfile: Path, data: bytes) -> None:
    rc = runner.main(argv, deps(runner, tmp_path, Fake(SMALL_READS)))
    assert rc == 2
    assert setfile.read_bytes() == data


def test_f4_an_out_path_equal_to_the_set_is_refused_and_the_set_stays(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setfile, data = private_set(tmp_path)
    refused_and_untouched(
        runner, tmp_path, ["--code-only", "--set", str(setfile), "--out", str(setfile)], setfile, data
    )
    assert "eval: output refused" in capsys.readouterr().err
    assert not Path(str(setfile) + ".ledger").exists()


def test_f4_a_ledger_path_equal_to_the_set_is_refused(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    out = tmp_path / "out" / "artifact.json"
    out.parent.mkdir(mode=0o700)
    setfile, data = private_set(out.parent, "artifact.json.ledger")
    refused_and_untouched(runner, tmp_path, args(tmp_path, "--set", str(setfile)), setfile, data)


def test_f4_a_hardlink_of_the_set_as_the_out_file_is_refused(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    setfile, data = private_set(tmp_path)
    out = tmp_path / "out" / "artifact.json"
    out.parent.mkdir(mode=0o700)
    os.link(setfile, out)
    refused_and_untouched(runner, tmp_path, args(tmp_path, "--set", str(setfile)), setfile, data)
    assert out.read_bytes() == data


def test_f4_a_hardlink_of_the_set_as_the_ledger_is_refused(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    setfile, data = private_set(tmp_path)
    ledger = tmp_path / "out" / "artifact.json.ledger"
    ledger.parent.mkdir(mode=0o700)
    os.link(setfile, ledger)
    refused_and_untouched(runner, tmp_path, args(tmp_path, "--set", str(setfile)), setfile, data)
    assert ledger.read_bytes() == data


def test_f4_an_out_path_that_reaches_the_set_through_a_symlinked_dir_is_refused(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    home = tmp_path / "priv"
    home.mkdir(mode=0o700)
    setfile, data = private_set(home)
    alias = tmp_path / "alias"
    alias.symlink_to(home, target_is_directory=True)
    argv = ["--code-only", "--set", str(setfile), "--out", str(alias / setfile.name)]
    refused_and_untouched(runner, tmp_path, argv, setfile, data)


def test_f4_null_control_another_out_path_runs_and_leaves_the_set(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    setfile, data = private_set(tmp_path)
    assert runner.main(args(tmp_path, "--set", str(setfile)), deps(runner, tmp_path, Fake(SMALL_READS))) == 0
    assert setfile.read_bytes() == data and (tmp_path / "out" / "artifact.json").exists()


def test_e5_the_synthetic_set_shows_text_only_with_show_text(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wrong = [row(1, "Hallo moss", "offer", at=OFFER_AT, text="x")]
    d = deps(runner, tmp_path, Fake(), **locked(set_bytes(wrong)))
    assert runner.main(args(tmp_path), d) == 0
    plain = capsys.readouterr()
    assert "Hallo" not in plain.out
    (tmp_path / "other").mkdir()
    assert runner.main(args(tmp_path / "other", "--show-text"), d) == 0
    shown = capsys.readouterr()
    assert "Hallo moss" in shown.out  # positive control: the path that shows text exists


@pytest.mark.parametrize(
    "name", ["wrong ISO", "wrong key", "invalid UTF-8", "one line only", "head only", "unknown kind"]
)
def test_e5b_a_broken_private_set_leaks_nothing_to_stdout_stderr_or_the_exit_message(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    setfile = tmp_path / "set.jsonl"
    setfile.write_bytes(BROKEN[name])
    rc = runner.main(args(tmp_path, "--set", str(setfile), "--show-text"), deps(runner, tmp_path, Fake()))
    out = capsys.readouterr()
    assert rc == 2
    assert MARKER not in out.out and MARKER not in out.err
    assert re.search(r"eval: set line [0-9]+ [a-z_]+", out.err)
    assert not (tmp_path / "out" / "artifact.json").exists()


def test_e8_code_only_connects_nowhere_asks_no_model_and_says_so(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    def no_door(key_file: str, day: Any) -> Any:
        raise AssertionError("the door must not be opened")

    seen: list[str] = []
    d = deps(runner, tmp_path, open_door=no_door)
    with netguard.disabled(lambda name, a, k: seen.append(name)):
        rc = runner.main(["--code-only", "--out", str(tmp_path / "out" / "artifact.json")], d)
    assert rc == 0 and seen == []
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert art["code_only"] is True and art["n_claude"] == 0
    assert art["routes"] == {"code": 6, "filter": 0, "asked": 0, "aborted": 0}


def test_e10_an_open_breaker_stops_the_run_without_an_artifact(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(lambda text: Failed("net"))
    rc = runner.main(args(tmp_path), deps(runner, tmp_path, fake))
    assert rc == 2
    assert "eval: abort breaker" in capsys.readouterr().err
    assert not (tmp_path / "out" / "artifact.json").exists()


def test_e12_a_source_that_changes_during_the_run_stops_it_without_an_artifact(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS), src_hash=lambda: "e" * 64))
    assert rc == 2
    assert "eval: abort source_changed" in capsys.readouterr().err
    assert not (tmp_path / "out" / "artifact.json").exists()


def test_f2_the_source_is_hashed_at_import_so_an_edit_during_the_git_call_stops_the_run(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    disk = {"src": "b" * 64}

    def slow_locked_set(repo: Path) -> bytes:
        disk["src"] = "e" * 64  # a file saved while the git call of the set lock runs
        return set_bytes(SMALL_ROWS)

    d = deps(runner, tmp_path, Fake(SMALL_READS), src_hash=lambda: disk["src"], locked_set=slow_locked_set)
    assert runner.main(args(tmp_path), d) == 2
    assert "eval: abort source_changed" in capsys.readouterr().err
    assert not (tmp_path / "out" / "artifact.json").exists()


def test_f2_null_control_an_unchanged_source_runs_and_binds_to_the_import_hash(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    d = deps(runner, tmp_path, Fake(SMALL_READS), src_at_import="a" * 64, src_hash=lambda: "a" * 64)
    assert runner.main(args(tmp_path), d) == 0
    art = json.loads((tmp_path / "out" / "artifact.json").read_text())
    assert art["src_sha256"] == "a" * 64


def test_f2_the_default_deps_carry_the_hashes_taken_at_import(runner: ModuleType) -> None:
    d = runner.default_deps()
    assert d.src_at_import == runner.IMPORTED_SRC == release.src_sha256() == d.src_hash()
    assert d.judge_at_import == runner.IMPORTED_JUDGE == runner.judge_sha256() == d.judge_hash()
    assert d.set_sha256 == release.SET_SHA256


def test_f2_a_judge_that_changes_during_the_run_stops_it_without_an_artifact(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    d = deps(runner, tmp_path, Fake(SMALL_READS), judge_hash=lambda: "e" * 64)
    assert runner.main(args(tmp_path), d) == 2
    assert "eval: abort source_changed" in capsys.readouterr().err
    assert not (tmp_path / "out" / "artifact.json").exists()


def test_e11_a_refusal_of_the_set_lock_stops_the_run_with_a_fixed_word(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    eg = sys.modules["eval_git"]

    def refuse(repo: Path) -> bytes:
        raise eg.SetLockError("dirty")

    rc = runner.main(args(tmp_path), deps(runner, tmp_path, Fake(), locked_set=refuse))
    assert rc == 2 and "eval: lock dirty" in capsys.readouterr().err


def test_the_runner_reads_the_set_through_the_lock_and_parses_exactly_those_bytes(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    reads: list[Path] = []
    raw = set_bytes(SMALL_ROWS)

    def locked(repo: Path) -> bytes:
        reads.append(repo)
        return raw

    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS), locked_set=locked)) == 0
    assert len(reads) == 1
    assert (
        json.loads((tmp_path / "out" / "artifact.json").read_bytes())["set_sha256"] == hashlib.sha256(raw).hexdigest()
    )


def test_the_default_set_path_is_derived_from_the_file_location(core: ModuleType, runner: ModuleType) -> None:
    assert runner.REPO == ROOT
    assert (runner.REPO / "evals" / "synthetic.jsonl").is_file()


# ---- fix r6: the gap rows of the second sweep ------------------------------------------------------------------------


def hundred_rows(core: ModuleType) -> Any:
    return parsed(core, [row(i, f"Hallo moss Nummer {chr(97 + i // 26)}{chr(97 + i % 26)}") for i in range(100)])


def test_p1_build_artifact_refuses_results_of_another_length_than_the_set(core: ModuleType) -> None:
    es = hundred_rows(core)
    results = [core.LineResult("no_reminder", "no_reminder", "code", 1) for _ in es.rows]
    with pytest.raises(ValueError):
        core.build_artifact(es, results[:-1], **ART_CTX)
    assert core.build_artifact(es, results, **ART_CTX)["n"] == 100  # null control


def test_p1_the_durations_of_an_artifact_are_nearest_rank_of_the_set(core: ModuleType) -> None:
    es = hundred_rows(core)
    results = [core.LineResult("no_reminder", "no_reminder", "asked", i + 1) for i in range(100)]
    art = core.build_artifact(es, results, **ART_CTX)
    assert (art["p50_ms"], art["p95_ms"], art["max_ms"]) == (50, 95, 100)


def test_p3_percentile_is_exact_nearest_rank(core: ModuleType) -> None:
    assert core.percentile([], 50) == 0 and core.percentile([], 95) == 0
    assert core.percentile(range(1, 1001), 50) == 500 and core.percentile(range(1, 1001), 95) == 950
    assert core.percentile(list(range(101)), 1) == 1


def test_p4_a_time_that_is_not_a_string_is_a_set_error(core: ModuleType) -> None:
    with pytest.raises(core.SetError) as caught:
        core._when(5, 3, "time")
    assert (caught.value.line, caught.value.reason) == (3, "time")
    head = json.dumps({"synthetic": True, "now": 5, "tz": "Europe/Berlin", "version": 1})
    with pytest.raises(core.SetError) as caught:
        core.parse_set(set_bytes([row(1, "Hallo moss")], head=head))
    assert (caught.value.line, caught.value.reason) == (1, "head")


@pytest.mark.parametrize(("fails", "stops"), [(0, False), (1, False), (2, True), (3, True)])
def test_p5_two_lost_answers_stop_the_run(core: ModuleType, fails: int, stops: bool) -> None:
    ev = evaluator(core, Fake())
    ev.health.fails = fails
    assert core.BREAKER_FAILS == 2
    if stops:
        with pytest.raises(core.EvalAbort) as caught:
            ev.check_health()
        assert caught.value.reason == "breaker"
    else:
        ev.check_health()


@pytest.fixture
def private(tmp_path: Path) -> Path:
    path = tmp_path / "private"
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def test_p6_a_private_dir_of_ours_is_accepted(core: ModuleType, private: Path) -> None:
    core._own_private_dir(private)
    core._own_private_dir(private / "new" / "deeper")  # made with mode 0700


def test_p6_a_symlink_to_a_private_dir_is_refused_even_if_the_link_itself_is_0700(
    core: ModuleType, tmp_path: Path, private: Path
) -> None:
    link = tmp_path / "link"
    link.symlink_to(private, target_is_directory=True)
    if hasattr(os, "lchmod"):  # macOS: a link can be 0700; elsewhere its mode is fixed and the type refuses it alone
        os.lchmod(link, 0o700)  # nothing but the file type is left to refuse it
    with pytest.raises(core.OutError):
        core._own_private_dir(link)


def test_p6_a_file_or_a_path_below_a_file_is_not_a_dir(core: ModuleType, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.write_text("x")
    with pytest.raises(core.OutError):
        core._own_private_dir(plain)
    with pytest.raises(core.OutError):
        core._own_private_dir(plain / "below")


def test_p6_a_dir_of_another_owner_is_refused(core: ModuleType, private: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "getuid", lambda: os.stat(private).st_uid + 1)
    with pytest.raises(core.OutError):
        core._own_private_dir(private)


@pytest.mark.parametrize("bit", [0o40, 0o20, 0o10, 0o4, 0o2, 0o1])
def test_p6_a_dir_that_group_or_others_can_reach_is_refused_bit_by_bit(
    core: ModuleType, private: Path, bit: int
) -> None:
    private.chmod(0o700 | bit)
    with pytest.raises(core.OutError):
        core._own_private_dir(private)


def test_p7_the_repo_and_icloud_folders_are_compared_after_realpath(core: ModuleType, tmp_path: Path) -> None:
    real_repo = tmp_path / "real_repo"
    real_repo.mkdir()
    repo_link = tmp_path / "repo_link"
    repo_link.symlink_to(real_repo, target_is_directory=True)
    home = tmp_path / "home"
    (home / "Library").mkdir(parents=True)
    with pytest.raises(core.OutError):
        core.check_out(real_repo / "a.json", repo_link, home)
    real_cloud = tmp_path / "real_cloud"
    real_cloud.mkdir()
    (home / "Library" / "Mobile Documents").symlink_to(real_cloud, target_is_directory=True)
    with pytest.raises(core.OutError):
        core.check_out(real_cloud / "a.json", tmp_path / "elsewhere", home)
    other = tmp_path / "other"
    other.mkdir()
    assert core.check_out(other / "a.json", real_repo, home) == other.resolve() / "a.json"  # null control


def test_p8_the_set_is_found_by_real_path_even_if_nothing_exists_yet(core: ModuleType, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(core.OutError):
        core.check_not_set(link / "x", real / "x")
    with pytest.raises(core.OutError):
        core.check_not_set(real / "x", link / "x")
    with pytest.raises(core.OutError):
        core.check_not_set(tmp_path / "none", tmp_path / "none")
    core.check_not_set(tmp_path / "none", tmp_path / "other")  # null control


def test_p9_the_duration_bound_is_one_whole_number_from_0_to_the_cap(core: ModuleType) -> None:
    assert core._ms_ok(0) and core._ms_ok(release.MAX_MS) and core._ms_ok(1)
    for bad in (-1, True, 1.0, release.MAX_MS + 1, "5", None):
        assert not core._ms_ok(bad), bad


def test_p9_an_entry_with_a_bad_duration_is_not_written_and_says_timing(core: ModuleType, private: Path) -> None:
    ledger = core.Ledger.open(private / "a.ledger", bind(core))
    with pytest.raises(core.EvalAbort) as caught:
        ledger.add(0, core.LineResult("no_reminder", "no_reminder", "code", -1))
    assert caught.value.reason == "timing" and ledger.done == {}
    ledger.add(0, core.LineResult("no_reminder", "no_reminder", "code", 0))
    ledger.close()
    assert sorted(core.Ledger.open(private / "a.ledger", bind(core)).done) == [0]


def entry_text(**over: Any) -> str:
    body = {"i": 0, "got": "no_reminder", "code_got": "no_reminder", "route": "code", "ms": 1} | over
    return json.dumps(body)


def read_with(core: ModuleType, path: Path, text: str) -> Any:
    """What the ledger reads from a file with this one line, which names the head in front of it as it should."""
    head = core.Ledger._head(bind(core))
    with contextlib.suppress(ValueError):
        if isinstance(body := json.loads(text), dict):
            text = json.dumps(body | {"prev": hashlib.sha256(head).hexdigest()[:16]})
    path.write_bytes(head + text.encode() + b"\n")
    return core.Ledger._read(path, bind(core))


def test_p10_a_valid_entry_round_trips_with_got_and_code_got_apart(core: ModuleType, private: Path) -> None:
    text = entry_text(i=3, got="offer_match", code_got="ask_time", route="asked", ms=7)
    assert read_with(core, private / "a.ledger", text)[0] == {3: core.LineResult("offer_match", "ask_time", "asked", 7)}
    assert read_with(core, private / "a.ledger", '{"sent": 3}')[1] == 3


@pytest.mark.parametrize(
    "text",
    [
        "5",
        '["i", "got", "code_got", "route", "ms"]',
        "null",
        entry_text(extra=1),
        entry_text(i=True),
        entry_text(i=-1),
        entry_text(i="0"),
        entry_text(i=1.0),
        entry_text(ms=-1),
        entry_text(ms=True),
        entry_text(ms=release.MAX_MS + 1),
        entry_text(got="nonsense"),
        entry_text(code_got="nonsense"),
        entry_text(route="nonsense"),
        entry_text(got="nonsense", code_got="nonsense"),
        entry_text(got="nonsense", route="nonsense"),
        entry_text(code_got="nonsense", route="nonsense"),
        json.dumps({"i": 0, "got": "no_reminder", "code_got": "no_reminder", "route": "code"}),
        "{",
        "{}",
        '{"sent": -1}',
        '{"sent": true}',
        '{"sent": 1, "ms": 1}',
        '{"unsent": null}',
    ],
)
def test_p10_an_entry_that_is_not_exactly_a_valid_entry_is_none(core: ModuleType, private: Path, text: str) -> None:
    assert read_with(core, private / "a.ledger", text) is None


def ledger_with(core: ModuleType, path: Path, indexes: list[int]) -> None:
    ledger = core.Ledger.open(path, bind(core))
    for index in indexes:
        ledger.add(index, core.LineResult("no_reminder", "no_reminder", "code", 1))
    ledger.close()


def test_p11_create_never_replaces_a_file_that_exists(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    path.write_text("keep")
    with pytest.raises(core.OutError):
        core._new_file(path, b"new\n")
    assert path.read_text() == "keep"


def test_p11_a_torn_ledger_is_written_anew_with_its_whole_lines_and_the_old_file_is_kept(
    core: ModuleType, private: Path
) -> None:
    path = private / "a.ledger"
    ledger_with(core, path, [2, 0])
    whole = path.read_bytes()
    path.write_bytes(whole + b'{"i": 5, "got": "no_rem')  # a torn last line
    opened = core.Ledger.open(path, bind(core))
    assert sorted(opened.done) == [0, 2] and path.read_bytes() == whole
    assert (private / "a.ledger.stale-1").read_bytes() == whole + b'{"i": 5, "got": "no_rem'
    opened.add(1, core.LineResult("no_reminder", "no_reminder", "code", 1))
    opened.close()
    assert sorted(core.Ledger.open(path, bind(core)).done) == [0, 1, 2]  # the chain of the lines goes on


DISK_CALLS = ("open", "write", "fsync", "link", "replace", "unlink")
TORN = b'{"sent"'


def torn_ledger(core: ModuleType, folder: Path) -> tuple[Path, bytes]:
    """A ledger with two results and a torn last line, and its whole lines."""
    path = folder / "a.ledger"
    ledger_with(core, path, [0, 1])
    whole = path.read_bytes()
    path.write_bytes(whole + TORN)
    return path, whole


def opened_by_the_next_process(core: ModuleType, path: Path, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    with monkeypatch.context() as patch:
        patch.setattr(os, "getpid", lambda: 1)
        ledger = core.Ledger.open(path, bind(core))
        ledger.close()
    return sorted(ledger.done)


def test_a_kill_at_any_step_of_the_repair_of_a_torn_ledger_loses_no_entry(
    core: ModuleType, private: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder is copied before and after every call that can change the disk; a new start goes on from each copy."""
    path, whole = torn_ledger(core, private)
    calls = {name: getattr(os, name) for name in DISK_CALLS}
    copies: list[Path] = []
    order: list[str] = []

    def snapshot() -> None:
        copies.append(tmp_path / f"copy-{len(copies)}")
        with monkeypatch.context() as patch:
            for name, call in calls.items():
                patch.setattr(os, name, call)
            shutil.copytree(private, copies[-1])

    def watched(name: str, call: Any) -> Any:
        def run(*args: Any, **kwargs: Any) -> Any:
            order.append(name)
            snapshot()
            result = call(*args, **kwargs)
            snapshot()
            return result

        return run

    with monkeypatch.context() as patch:
        for name, call in calls.items():
            patch.setattr(os, name, watched(name, call))
        core.Ledger.open(path, bind(core)).close()
    assert path.read_bytes() == whole and (private / "a.ledger.stale-1").read_bytes() == whole + TORN
    steps = [name for name in order if name not in ("open", "unlink")]
    assert steps == [
        "write",
        "fsync",
        "link",
        "replace",
        "fsync",
    ]  # the new file is on the disk before it takes the name
    for copy in copies:
        assert (copy / "a.ledger").read_bytes() in (whole, whole + TORN)
        assert opened_by_the_next_process(core, copy / "a.ledger", monkeypatch) == [0, 1]


@pytest.mark.parametrize("name", DISK_CALLS)
def test_a_full_disk_at_any_step_of_the_repair_of_a_torn_ledger_loses_no_entry(
    core: ModuleType, private: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Every call of this name fails once, the first, the second and so on."""
    call = getattr(os, name)
    for step in itertools.count():
        folder = private / str(step)
        folder.mkdir(mode=0o700)
        path, whole = torn_ledger(core, folder)
        seen = itertools.count()
        failed = []

        def full(*args: Any, at: int = step, seen: Any = seen, failed: Any = failed, **kwargs: Any) -> Any:
            if next(seen) == at:
                failed.append(at)
                raise OSError(errno.ENOSPC, "no space")
            return call(*args, **kwargs)

        with monkeypatch.context() as patch, contextlib.suppress(core.OutError):
            patch.setattr(os, name, full)
            core.Ledger.open(path, bind(core)).close()
        assert path.read_bytes() in (whole, whole + TORN)
        assert opened_by_the_next_process(core, path, monkeypatch) == [0, 1]
        if not failed:
            break  # no call was left to fail
    assert step >= 1


HEAD = '{"bind": "x"}\n'  # a ledger head: only a file that starts so is renamed (R8-3)


def test_p11_the_stale_name_is_the_first_free_one_up_to_999_and_never_replaces(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    path.write_text(HEAD + "now")
    (private / "a.ledger.stale-1").write_text("first")
    core.Ledger._move_aside(path)
    assert (private / "a.ledger.stale-1").read_text() == "first" and (
        private / "a.ledger.stale-2"
    ).read_text() == HEAD + "now"


def test_p11_the_stale_names_run_out_after_999(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    for number in range(1, 999):
        (private / f"a.ledger.stale-{number}").write_text("x")
    path.write_text(HEAD + "now")
    core.Ledger._move_aside(path)
    assert (private / "a.ledger.stale-999").read_text() == HEAD + "now"
    path.write_text(HEAD + "again")
    with pytest.raises(core.OutError):
        core.Ledger._move_aside(path)
    assert path.read_text() == HEAD + "again" and not (private / "a.ledger.stale-1000").exists()


def test_p11_a_ledger_path_that_is_a_dir_is_refused(core: ModuleType, private: Path) -> None:
    (private / "a.ledger").mkdir()
    with pytest.raises(core.OutError):
        core.Ledger.open(private / "a.ledger", bind(core))


def test_p11_a_symlinked_valid_ledger_is_refused(core: ModuleType, tmp_path: Path, private: Path) -> None:
    ledger_with(core, private / "real.ledger", [0])
    (private / "link.ledger").symlink_to(private / "real.ledger")
    with pytest.raises(core.OutError):
        core.Ledger.open(private / "link.ledger", bind(core))


def test_p11_a_valid_ledger_that_cannot_be_written_is_refused(core: ModuleType, private: Path) -> None:
    ledger_with(core, private / "a.ledger", [0])
    (private / "a.ledger").chmod(0o400)
    with pytest.raises(core.OutError):
        core.Ledger.open(private / "a.ledger", bind(core))


def test_p11_a_reopened_ledger_keeps_its_lines_and_appends(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    ledger_with(core, path, [0, 1])
    before = path.read_bytes()
    reopened = core.Ledger.open(path, bind(core))
    reopened.add(2, core.LineResult("no_reminder", "no_reminder", "code", 1))
    reopened.close()
    after = path.read_bytes()
    assert after.startswith(before) and len(after.splitlines()) == len(before.splitlines()) + 1
    assert not (private / "a.ledger.stale-1").exists()


DAMAGE = ["bytes", "empty", "duplicate", "lost line", "swapped lines", "edited line", "unsent alone", "sent twice"]


@pytest.mark.parametrize("damage", DAMAGE)
def test_p11_a_damaged_ledger_is_moved_aside_and_started_again(core: ModuleType, private: Path, damage: str) -> None:
    path = private / "a.ledger"
    ledger_with(core, path, [0, 1])
    if damage == "bytes":
        path.write_bytes(path.read_bytes().replace(b"no_reminder", b"no_re\xffminder", 1))
    elif damage == "empty":
        path.write_bytes(b"")
    elif damage in ("unsent alone", "sent twice"):
        ledger = core.Ledger.open(path, bind(core))
        for word, index in {"unsent alone": [("unsent", 2)], "sent twice": [("sent", 2), ("sent", 3)]}[damage]:
            ledger._append({word: index})
        ledger.close()
    else:
        head, one, two = path.read_bytes().splitlines(keepends=True)
        other = one.replace(b'"ms":1', b'"ms":2')
        changed = {"duplicate": [one, two, one], "lost line": [two], "swapped lines": [two, one]}
        path.write_bytes(b"".join([head, *changed.get(damage, [other, two])]))
    reopened = core.Ledger.open(path, bind(core))
    reopened.close()
    assert reopened.done == {} and (private / "a.ledger.stale-1").exists()
    assert json.loads(path.read_text().splitlines()[0]) == {"bind": bind(core)}


def test_p12_every_entry_is_final(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    ledger = core.Ledger.open(path, bind(core))
    for index, route in enumerate(core.ROUTES):
        ledger.add(index, core.LineResult("no_reminder", "no_reminder", route, 1))
    ledger.close()
    assert [r.route for r in core.Ledger.open(path, bind(core)).done.values()] == list(core.ROUTES)


def test_p13_an_out_path_in_the_repo_or_in_icloud_is_refused_by_the_run(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "repo").mkdir(mode=0o700)  # private folders: only the place itself may be the reason to refuse
    cloud = tmp_path / "home" / "Library" / "Mobile Documents"
    cloud.mkdir(parents=True)
    cloud.chmod(0o700)
    fine = tmp_path / "fine"
    fine.mkdir(mode=0o700)
    argv = ["--key", "no key file", "--out", str(fine / "a.json")]
    assert runner.main(argv, deps(runner, tmp_path, Fake(SMALL_READS))) == 0  # null control
    capsys.readouterr()
    for target in (tmp_path / "repo" / "a.json", cloud / "a.json"):
        argv = ["--key", "no key file", "--out", str(target)]
        assert runner.main(argv, deps(runner, tmp_path, Fake(SMALL_READS))) == 2
        assert "eval: output refused" in capsys.readouterr().err
        assert not target.exists()


def test_p13_a_code_only_artifact_has_no_prompt(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    assert runner.main(args(tmp_path, "--code-only"), deps(runner, tmp_path)) == 0
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert art["prompt_hash"] == "0" * 64 and art["code_only"] is True


def run_twice(
    runner: ModuleType,
    tmp: Path,
    first: dict[str, Any],
    second: dict[str, Any],
    first_extra: tuple[str, ...] = (),
    second_extra: tuple[str, ...] = (),
    between: Callable[[], None] | None = None,
) -> bool:
    """Two runs on one --out; True if the second moved the ledger of the first aside (its inputs differ).

    An artifact of another state stops a run, so the first one is moved away: only its ledger is left.
    """
    assert runner.main(args(tmp, *first_extra), deps(runner, tmp, Fake(SMALL_READS), **first)) == 0
    (tmp / "out" / "artifact.json").rename(tmp / "first.json")
    if between is not None:
        between()
    assert runner.main(args(tmp, *second_extra), deps(runner, tmp, Fake(SMALL_READS), **second)) == 0
    return (tmp / "out" / "artifact.json.ledger.stale-1").exists()


def test_p13_null_control_the_same_inputs_keep_the_ledger(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    assert run_twice(runner, tmp_path, {}, {}) is False


def test_p13_another_set_starts_a_new_ledger(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    other = locked(set_bytes(SMALL_ROWS[:5]))
    assert run_twice(runner, tmp_path, {}, other) is True


def test_p13_another_source_starts_a_new_ledger(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    other = {"src_at_import": "c" * 64, "src_hash": lambda: "c" * 64}
    assert run_twice(runner, tmp_path, {}, other) is True


def test_p13_another_judge_starts_a_new_ledger(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    other = {"judge_at_import": "f" * 64, "judge_hash": lambda: "f" * 64}
    assert run_twice(runner, tmp_path, {}, other) is True


def test_p13_another_mode_starts_a_new_ledger(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    assert run_twice(runner, tmp_path, {}, {}, first_extra=("--code-only",)) is True


def test_p13_a_source_hash_that_cannot_be_read_is_a_refusal_not_a_crash(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken() -> str:
        raise release.ArtifactError

    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS), src_hash=broken)) == 2
    assert "eval: output refused" in capsys.readouterr().err


# ---- fix r7: the close-gate findings ---------------------------------------------------------------------------------


class Crash(BaseException):
    """What a killed run looks like to the ledger: the run stops, the ledger stays."""


def crashing(after: int) -> Fake:
    """A transport that dies at the line `after` (0-based) of the small set and answers the rest as SMALL_READS."""

    def script(text: str) -> Any:
        if text == SMALL_ROWS[after]["text"]:
            raise Crash
        return SMALL_READS.get(text, Reading("unklar", None, None))

    return Fake(script)


@pytest.mark.parametrize("lost", ["nothing", "ledger", "artifact"])
def test_r7_1_a_finished_run_is_final(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], lost: str
) -> None:
    """The result failed. The same command asks nobody and shows it again."""
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake())) == 0
    first = capsys.readouterr().out.splitlines()
    artifact = tmp_path / "out" / "artifact.json"
    data = artifact.read_bytes()
    assert json.loads(data)["verdict"] == "fail"
    if lost != "nothing":
        gone = {"artifact": artifact, "ledger": artifact.with_name("artifact.json.ledger")}[lost]
        gone.rename(tmp_path / "gone")
    better = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, better)) == 0
    assert better.texts == [] and artifact.read_bytes() == data
    again = capsys.readouterr().out.splitlines()
    verdict = [line for line in first if "verdict" in line or "judgments" in line]
    assert len(verdict) == 2 and set(verdict) < set(again)
    assert (again[-1] == "eval: finished before, nobody was asked") == (lost != "artifact")


def test_r7_1_an_artifact_of_another_state_stops_the_run_and_stays(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake())) == 0
    data = (tmp_path / "out" / "artifact.json").read_bytes()
    names = {p.name for p in (tmp_path / "out").iterdir()}

    def no_door(path: str, day: Any) -> Any:
        raise AssertionError("opened")

    changed = {"src_at_import": "c" * 64, "src_hash": lambda: "c" * 64}
    for over in (changed, locked(set_bytes(SMALL_ROWS[:5])), {"judge_at_import": "f" * 64}):
        capsys.readouterr()
        assert runner.main(args(tmp_path), deps(runner, tmp_path, open_door=no_door, **over)) == 2
        assert capsys.readouterr().err == "eval: abort other_state\n"
    assert runner.main(args(tmp_path, "--code-only"), deps(runner, tmp_path)) == 2
    assert (tmp_path / "out" / "artifact.json").read_bytes() == data
    assert {p.name for p in (tmp_path / "out").iterdir()} == names


def test_r7_1_a_stored_artifact_with_other_values_is_refused_and_not_shown(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake())) == 0
    path = tmp_path / "out" / "artifact.json"
    path.write_text(json.dumps(json.loads(path.read_bytes()) | {"n": MARKER}))
    capsys.readouterr()
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake())) == 2
    seen = capsys.readouterr()
    assert seen.err == "eval: output refused\n" and seen.out == ""


def test_r7_1_null_control_a_run_that_died_still_resumes(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(Crash):
        runner.main(args(tmp_path), deps(runner, tmp_path, crashing(3)))
    again = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again)) == 0
    assert again.texts == SENT_ROWS[2:]  # rows 0-2 kept, and row 3 was out: it counts as aborted
    art = json.loads((tmp_path / "out" / "artifact.json").read_bytes())
    assert art["routes"]["aborted"] == 1 and art["max_ms"] == 20001


def test_r7_2_a_resume_against_another_model_asks_every_line_again(
    core: ModuleType, runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(Crash):
        runner.main(args(tmp_path), deps(runner, tmp_path, crashing(3)))
    monkeypatch.setattr(runner, "MODEL", "other:1b")
    again = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again)) == 0
    assert (tmp_path / "out" / "artifact.json.ledger.stale-1").exists()
    assert len(again.texts) == len(SENT_ROWS)


def test_r7_2_null_control_the_same_model_resumes(core: ModuleType, runner: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(Crash):
        runner.main(args(tmp_path), deps(runner, tmp_path, crashing(3)))
    again = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, again)) == 0
    assert again.texts == SENT_ROWS[2:]
    assert not (tmp_path / "out" / "artifact.json.ledger.stale-1").exists()


def test_r7_2_the_bind_names_the_model(core: ModuleType) -> None:
    base: dict[str, Any] = {
        "set_sha256": "a" * 64,
        "prompt_hash": "b" * 64,
        "src_sha256": "c" * 64,
        "judge_sha256": "d" * 64,
        "code_only": False,
        "model": "m:1",
    }
    one = core.ledger_bind(**base)
    assert core.ledger_bind(**base) == one
    assert core.ledger_bind(**(base | {"model": "m:2"})) != one


def test_r7_3_the_report_says_how_many_lines_came_from_the_ledger(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS))) == 0
    assert "eval: resumed 0 of 6" in capsys.readouterr().out
    (tmp_path / "out").rename(tmp_path / "first")
    with pytest.raises(Crash):
        runner.main(args(tmp_path), deps(runner, tmp_path, crashing(3)))
    capsys.readouterr()
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS))) == 0
    assert "eval: resumed 3 of 6" in capsys.readouterr().out


def test_r7_3_the_resumed_line_holds_counts_only(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    setfile = tmp_path / "set.jsonl"
    setfile.write_bytes(set_bytes([row(1, MARKER, "offer", at=OFFER_AT, text=MARKER), row(2, "Hallo moss")]))
    assert runner.main(args(tmp_path, "--set", str(setfile)), deps(runner, tmp_path, Fake())) == 0
    out = capsys.readouterr()
    assert MARKER not in out.out and MARKER not in out.err


def test_r7_4_the_ledger_is_read_like_an_artifact_never_through_a_pipe(
    core: ModuleType, private: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import signal

    fifo = private / "a.ledger"
    os.mkfifo(fifo)  # the temp dir of this test is on the internal disk (TMPDIR), see the report

    def alarm(*_: Any) -> None:
        raise TimeoutError("the ledger reader waits for a pipe")

    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(10)
    try:
        with pytest.raises(core.OutError):
            core.Ledger.open(fifo, bind(core))
    finally:
        signal.alarm(0)


def test_r7_4_a_ledger_above_the_cap_is_refused_and_a_full_one_fits_the_cap(core: ModuleType, private: Path) -> None:
    longest = core.LineResult(
        max(core.GOT_TOKENS, key=len), max(core.GOT_TOKENS, key=len), max(core.ROUTES, key=len), release.MAX_MS
    )
    head = len(json.dumps({"bind": bind(core)}).encode()) + 1
    ledger = core.Ledger.open(private / "one.ledger", bind(core))
    ledger.sent(core.MAX_SET_LINES - 1)
    ledger.add(core.MAX_SET_LINES - 1, longest)
    ledger.close()
    one = (private / "one.ledger").stat().st_size - head  # a sentence takes two lines
    biggest = head + core.MAX_SET_LINES * one
    assert biggest <= release.MAX_ARTIFACT  # the cap of the artifact reader is the cap of a ledger of a full set
    path = private / "a.ledger"
    path.write_bytes(b"x" * (release.MAX_ARTIFACT + 1))
    with pytest.raises(core.OutError):
        core.Ledger.open(path, bind(core))


def test_r7_5_a_ledger_in_a_folder_others_can_enter_is_refused_before_any_model_call(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    out.mkdir(mode=0o755)
    out.chmod(0o755)
    fake = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, fake)) == 2
    assert fake.texts == []


def test_r7_5_open_checks_the_folder_before_it_reads(core: ModuleType, private: Path) -> None:
    ledger_with(core, private / "a.ledger", [0])
    private.chmod(0o755)
    with pytest.raises(core.OutError):
        core.Ledger.open(private / "a.ledger", bind(core))


def artifact_bytes() -> bytes:
    """The keys of an artifact, without its values."""
    return json.dumps(dict.fromkeys(release.FIELDS, 0)).encode()


def test_r7_6_a_file_that_is_not_an_artifact_is_never_replaced(core: ModuleType, private: Path) -> None:
    notes = private / "notes.txt"
    notes.write_bytes(b"my notes\n")
    with pytest.raises(core.OutError):
        core.write_new(notes, b"{}")
    assert notes.read_bytes() == b"my notes\n"
    other_json = private / "other.json"
    other_json.write_bytes(b'{"a": 1}')
    with pytest.raises(core.OutError):
        core.write_new(other_json, b"{}")
    assert other_json.read_bytes() == b'{"a": 1}'
    (private / "folder").mkdir()
    with pytest.raises(core.OutError):
        core.write_new(private / "folder", b"{}")


def test_r7_6_a_stored_artifact_is_a_plain_file_with_the_keys_and_the_values_of_an_artifact(
    core: ModuleType, private: Path
) -> None:
    es, results = run_small(core)
    good = core.build_artifact(es, results, **ART_CTX)
    victim = private / "real.json"
    victim.write_text(json.dumps(good))
    assert core.stored_artifact(victim) == good  # null control
    cases = {
        "empty_object.json": {},
        "fewer_keys.json": {k: v for k, v in good.items() if k != "n"},
        "more_keys.json": good | {"extra": 1},
        "a_list_of_the_names.json": list(good),
        "other_values.json": dict.fromkeys(good, 0),
    }
    for name, content in cases.items():
        (private / name).write_text(json.dumps(content))
        with pytest.raises(core.OutError):
            core.stored_artifact(private / name)
    link = private / "link.json"
    link.symlink_to(victim)  # a link to a real artifact is still a link
    with pytest.raises(core.OutError):
        core.stored_artifact(link)


def test_r7_6_a_new_name_is_written(core: ModuleType, private: Path) -> None:
    fresh = private / "fresh.json"
    core.write_new(fresh, b"{}")
    assert fresh.read_bytes() == b"{}"
    assert not [p for p in private.iterdir() if ".tmp" in p.name]  # no temp file is left behind


def case_insensitive(directory: Path) -> bool:
    probe = directory / "CaseProbe"
    probe.write_text("x")
    try:
        return (directory / "caseprobe").exists()
    finally:
        probe.unlink()


def test_r7_7_the_repo_and_icloud_are_refused_by_identity_not_only_by_spelling(
    core: ModuleType, tmp_path: Path
) -> None:
    repo = tmp_path / "Repo"
    repo.mkdir()
    cloud = tmp_path / "Home" / "Library" / "Mobile Documents"
    cloud.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    home = tmp_path / "Home"
    if case_insensitive(tmp_path):  # the changed spelling names the same folder: refused by identity
        with pytest.raises(core.OutError):
            core.check_out(tmp_path / "REPO" / "a.json", repo, home)
        with pytest.raises(core.OutError):
            core.check_out(tmp_path / "REPO" / "deeper" / "a.json", repo, home)
        with pytest.raises(core.OutError):
            core.check_out(home / "library" / "mobile documents" / "a.json", repo, home)
    else:  # a case-sensitive volume: the changed spelling is another, real folder and is not refused
        (tmp_path / "REPO").mkdir()
        (home / "library" / "mobile documents").mkdir(parents=True)
        for out in (tmp_path / "REPO" / "a.json", home / "library" / "mobile documents" / "a.json"):
            assert core.check_out(out, repo, home) == out.resolve()
    assert core.check_out(other / "a.json", repo, home) == other.resolve() / "a.json"  # null control


def test_r7_7_the_identity_check_skips_a_forbidden_folder_that_does_not_exist(core: ModuleType, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    assert core.check_out(other / "a.json", tmp_path / "no_repo", tmp_path / "no_home") == other.resolve() / "a.json"


def fake_source_tree(monkeypatch: pytest.MonkeyPatch, base: Path, names: list[str]) -> None:
    """A source tree that exists only in memory: some volumes cannot hold a name with a lone surrogate."""
    top, lists = (str(base), [], ["__init__.py", "brain.py"]), (str(base / "wordlists"), [], names)
    monkeypatch.setattr(os, "walk", lambda _, **kw: iter([top, lists]))
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self)
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"x = 1\n")


def test_r7_8_a_source_name_that_cannot_be_encoded_stops_the_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_source_tree(monkeypatch, tmp_path, ["a.txt", "bad\udc80.txt"])
    with pytest.raises(release.ArtifactError):
        release.src_sha256(tmp_path)


def test_r7_8_null_control_a_name_that_encodes_is_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_source_tree(monkeypatch, tmp_path, ["a.txt", "b\u00e4.txt"])
    assert re.fullmatch("[0-9a-f]{64}", release.src_sha256(tmp_path))


# ---- fix r8: close round 2 ----------------------------------------------------------------------------------


def out_dir(tmp: Path) -> Path:
    folder = tmp / "out"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def test_r8_2_a_write_that_fails_after_a_full_run_asks_nobody_again(
    core: ModuleType, runner: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A finished measurement is final, also if its artifact could not be written."""

    def broken(path: Path, data: bytes) -> None:
        raise core.OutError

    monkeypatch.setattr(core, "write_new", broken)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake())) == 2
    assert not (tmp_path / "out" / "artifact.json").exists()
    monkeypatch.undo()
    better = Fake(SMALL_READS)
    assert runner.main(args(tmp_path), deps(runner, tmp_path, better)) == 0 and better.texts == []
    assert json.loads((tmp_path / "out" / "artifact.json").read_bytes())["judgments"]["richtig"] == 4


def test_r8_2_the_target_is_checked_before_the_first_request(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    folder = out_dir(tmp_path)
    (folder / "victim.txt").write_bytes(b"keep")
    cases = {
        "note": lambda p: p.write_bytes(b"my notes"),
        "link": lambda p: p.symlink_to(folder / "victim.txt"),
        "fifo": os.mkfifo,
    }
    for name, make in cases.items():
        target = folder / "artifact.json"
        if target.is_symlink() or target.exists():
            target.unlink()
        make(target)
        fake = Fake(SMALL_READS)
        assert runner.main(args(tmp_path), deps(runner, tmp_path, fake)) == 2, name
        assert fake.texts == [], name
        assert not (folder / "artifact.json.ledger").exists(), name
    assert (folder / "victim.txt").read_bytes() == b"keep"


def test_r8_2_a_finished_run_leaves_its_artifact_and_its_ledger(
    core: ModuleType, runner: ModuleType, tmp_path: Path
) -> None:
    assert runner.main(args(tmp_path), deps(runner, tmp_path, Fake(SMALL_READS))) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["artifact.json", "artifact.json.ledger"]


def test_r8_3_a_file_that_is_not_a_ledger_is_never_moved_aside(core: ModuleType, private: Path) -> None:
    note = private / "a.ledger"
    note.write_bytes(b"my notes\nsecond line\n")
    with pytest.raises(core.OutError):
        core.Ledger.open(note, bind(core))
    assert note.read_bytes() == b"my notes\nsecond line\n"
    with pytest.raises(core.OutError):
        core.Ledger._move_aside(note)
    assert note.read_bytes() == b"my notes\nsecond line\n" and [p.name for p in private.iterdir()] == ["a.ledger"]
    other = private / "b.ledger"
    other.write_bytes(json.dumps({"bind": "0" * 64, "extra": 1}).encode() + b"\n")  # a head with another key set
    with pytest.raises(core.OutError):
        core.Ledger.open(other, bind(core))


def test_r8_3_null_control_a_stale_ledger_of_another_bind_is_moved_aside(core: ModuleType, private: Path) -> None:
    path = private / "a.ledger"
    ledger_with(core, path, [0, 1])
    old = path.read_bytes()
    core.Ledger.open(path, bind(core, "other")).close()
    assert (private / "a.ledger.stale-1").read_bytes() == old
    core.Ledger._move_aside(path)
    assert not path.exists() and (private / "a.ledger.stale-2").exists()


HASHED = {"__init__.py": b"", "brain.py": b"import moss.a, moss.pkg.b\n", "a.py": b"x = 1\n"}
HASHED |= {"pkg/__init__.py": b"", "pkg/b.py": b"y = 2\n"}


def tree(root: Path, files: dict[str, bytes]) -> Path:
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def test_r8_4_a_symlinked_folder_or_file_below_the_root_stops_the_hash(tmp_path: Path) -> None:
    outside = tree(tmp_path / "outside", {"evil.py": b"x = 2\n"})
    root = tree(tmp_path / "root", HASHED)
    release.src_sha256(root)  # null control
    (root / "sub").symlink_to(outside, target_is_directory=True)
    with pytest.raises(release.ArtifactError):
        release.src_sha256(root)
    (root / "sub").unlink()
    (root / "b.py").symlink_to(outside / "evil.py")
    with pytest.raises(release.ArtifactError):
        release.src_sha256(root)
    (root / "b.py").unlink()
    (root / "notes.txt").symlink_to(outside / "evil.py")  # any link, whatever its name
    with pytest.raises(release.ArtifactError):
        release.src_sha256(root)


def test_r8_5_the_judge_hash_covers_the_git_reader_too(
    core: ModuleType, runner: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = hashlib.sha256(
        b"".join(
            (SCRIPTS / f"{name}.py").read_bytes() + b"\0"
            for name in ("eval_core", "eval_git", "eval_llm", "filter_case")
        )
    ).hexdigest()
    assert runner.judge_sha256() == expected
    before = runner.judge_sha256()
    real = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: real(self) + b"#" if self.name == "eval_git.py" else real(self)
    )
    assert runner.judge_sha256() != before


def test_r8_6_a_short_write_leaves_no_temp_file(
    core: ModuleType, private: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "write", lambda fd, data: len(data) - 1)
    with pytest.raises(core.OutError):
        core.write_new(private / "artifact.json", b"{}")
    assert list(private.iterdir()) == []


def test_r8_3_an_empty_file_is_a_ledger_and_a_head_with_a_non_text_bind_is_not(core: ModuleType, private: Path) -> None:
    empty = private / "a.ledger"
    empty.write_bytes(b"")
    core.Ledger._move_aside(empty)
    assert not empty.exists() and (private / "a.ledger.stale-1").read_bytes() == b""
    odd = private / "b.ledger"
    odd.write_bytes(b'{"bind": 1}\n')
    with pytest.raises(core.OutError):
        core.Ledger._move_aside(odd)
    assert odd.read_bytes() == b'{"bind": 1}\n'
    big = private / "c.ledger"
    big.write_bytes(b'{"bind": "x"}\n' + b"y" * (release.MAX_ARTIFACT + 1))
    with pytest.raises(core.OutError):
        core.Ledger._move_aside(big)  # too big to be a ledger of a set: not renamed either


def test_r8_2_a_target_that_cannot_be_looked_at_is_refused(core: ModuleType, private: Path) -> None:
    (private / "file").write_bytes(b"x")
    with pytest.raises(core.OutError):
        core.stored_artifact(private / "file" / "artifact.json")  # below a regular file: not "missing", an error
    assert core.stored_artifact(private / "free.json") is None  # null control: a free name passes


def test_r8_4_a_stray_source_file_in_a_cache_folder_is_not_hashed_and_an_unreadable_folder_stops_the_hash(
    tmp_path: Path,
) -> None:
    files = {**HASHED, "pkg/data.txt": b"not python\n"}
    plain = release.src_sha256(tree(tmp_path / "plain", files))
    cached = release.src_sha256(tree(tmp_path / "cached", {**files, "__pycache__/stray.py": b"z = 3\n"}))
    assert cached == plain
    locked = tree(tmp_path / "locked", {**files, "closed/c.py": b"w = 4\n"})
    (locked / "closed").chmod(0)
    try:
        with pytest.raises(release.ArtifactError):
            release.src_sha256(locked)
    finally:
        (locked / "closed").chmod(0o700)


# ---- fix r9: the ledger's name holds a ledger, a torn head is refused ------------------------------------


def snapshot(path: Path) -> tuple[str, bytes | None]:
    if path.is_symlink():
        return "link", os.readlink(path).encode()
    return ("dir", None) if path.is_dir() else ("file", path.read_bytes()) if path.is_file() else ("other", None)


def test_r9_1_a_torn_or_foreign_head_at_the_ledger_name_is_refused_and_left_alone(
    core: ModuleType, private: Path
) -> None:
    heads = {"torn": b'{"bi', "newline": b"\n", "binary": b"\xff\xfe\x00\n", "other_key": b'{"x": "y"}\n'}
    for name, content in heads.items():
        path = private / f"{name}.ledger"
        path.write_bytes(content)
        with pytest.raises(core.OutError):
            core.Ledger.open(path, bind(core))
        assert path.read_bytes() == content, name
    assert sorted(p.name for p in private.iterdir()) == sorted(
        f"{n}.ledger" for n in heads
    )  # nothing moved, nothing new


def test_r9_1_null_controls_an_empty_file_and_a_head_of_another_bind_are_moved_aside(
    core: ModuleType, private: Path
) -> None:
    empty = private / "empty.ledger"
    empty.write_bytes(b"")
    core.Ledger.open(empty, bind(core)).close()
    assert (private / "empty.ledger.stale-1").read_bytes() == b""
    other = private / "other.ledger"
    ledger_with(core, other, [0])
    core.Ledger.open(other, bind(core, "other")).close()
    assert (private / "other.ledger.stale-1").exists()


def test_r9_2_a_pipe_a_big_file_a_link_and_a_folder_at_the_ledger_name_are_refused_untouched(
    core: ModuleType, private: Path
) -> None:
    os.mkfifo(private / "fifo.ledger")
    (private / "big.ledger").write_bytes(b'{"bind": "x"}\n' + b"y" * (release.MAX_ARTIFACT + 1))
    (private / "real.ledger").write_bytes(json.dumps({"bind": bind(core)}).encode() + b"\n")
    (private / "link.ledger").symlink_to(private / "real.ledger")
    (private / "dir.ledger").mkdir()
    for name in ("fifo", "big", "link", "dir"):
        path = private / f"{name}.ledger"
        before = snapshot(path)
        with pytest.raises(core.OutError):
            core.Ledger.open(path, bind(core))
        assert snapshot(path) == before, name
    assert not [p for p in private.iterdir() if ".stale-" in p.name]


# ---- fix r10: failed lines are final, the source hash refuses what it does not cover, the head is atomic


def test_r10_2_a_module_file_other_than_source_stops_the_hash(tmp_path: Path) -> None:
    import importlib.machinery as machinery

    other = [s for s in machinery.all_suffixes() if s != ".py"]
    assert ".so" in other and ".pyc" in other  # the list is derived, not typed: these two are in it on this platform
    for number, suffix in enumerate((*other, ".pth")):
        root = tree(tmp_path / f"root{number}", {**HASHED, f"pkg/mod{suffix}": b"\0"})
        with pytest.raises(release.ArtifactError):
            release.src_sha256(root)


def test_r10_2_null_controls_other_files_and_a_cache_folder_do_not_stop_the_hash(tmp_path: Path) -> None:
    files = {**HASHED, "notes.txt": b"n", "pkg/data.json": b"{}"}
    plain = release.src_sha256(tree(tmp_path / "plain", files))
    cached = release.src_sha256(tree(tmp_path / "cached", {**files, "__pycache__/a.cpython-314.pyc": b"\0"}))
    assert plain == cached


def test_r10_3_an_unreadable_source_file_stops_the_hash_with_the_fixed_error(tmp_path: Path) -> None:
    root = tree(tmp_path / "root", HASHED)
    (root / "pkg" / "b.py").chmod(0)
    try:
        with pytest.raises(release.ArtifactError):
            release.src_sha256(root)
    finally:
        (root / "pkg" / "b.py").chmod(0o600)


def test_d11_an_unreadable_source_file_outside_the_bound_set_does_not_stop_the_hash(tmp_path: Path) -> None:
    root = tree(tmp_path / "root", {**HASHED, "other.py": b"z = 3\n"})
    before = release.src_sha256(root)
    (root / "other.py").chmod(0)
    try:
        assert release.src_sha256(root) == before
    finally:
        (root / "other.py").chmod(0o600)


def test_r10_5_shown_text_cannot_split_a_line_or_carry_control_bytes(
    core: ModuleType, runner: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nasty = "Erinnere mich morgen\nrow 99: fake richtig\x07 an den Kuchen"
    rows = [row(1, nasty, "offer", at=OFFER_AT, text="den Kuchen"), row(2, "Hallo moss")]
    d = deps(runner, tmp_path, Fake(), **locked(set_bytes(rows)))
    assert runner.main(args(tmp_path, "--show-text"), d) == 0
    printed = capsys.readouterr().out
    lines = printed.splitlines()
    shown = [line for line in lines if "Kuchen" in line and line.startswith("row ")]
    assert len(shown) == 1 and "\\n" in shown[0] and "\\x07" in shown[0]  # one physical line, escaped
    assert not [line for line in lines if line.startswith("row 99")]  # the forged line is not a line of the report
    assert all(c == "\n" or c.isprintable() for c in printed)


def test_r10_6_the_icloud_folder_of_the_account_is_refused_whatever_home_says(core: ModuleType, tmp_path: Path) -> None:
    import pwd

    account = Path(pwd.getpwuid(os.getuid()).pw_dir)
    scratch_home = tmp_path / "home"
    scratch_home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(core.OutError):
        core.check_out(account / "Library" / "Mobile Documents" / "x" / "a.json", repo, scratch_home)
    ordinary = tmp_path / "out"
    ordinary.mkdir()
    assert core.check_out(ordinary / "a.json", repo, scratch_home) == ordinary.resolve() / "a.json"  # null control


def open_fds() -> set[tuple[int, int, int]]:
    """Every open descriptor of the process as (number, device, inode).

    A test compares what is new, never the count: files and sockets of earlier tests in the same process close at any
    moment, by the garbage collector or by a thread that ends. The inode tells a new file from an old one whose number
    it took.
    """
    found: set[tuple[int, int, int]] = set()
    for name in os.listdir("/dev/fd"):
        with contextlib.suppress(OSError):  # the descriptor of the listing itself is closed again
            status = os.fstat(int(name))
            found.add((int(name), status.st_dev, status.st_ino))
    return found


def test_r10_7_null_control_a_leaked_descriptor_shows_although_an_older_one_was_closed(private: Path) -> None:
    older = os.open(os.devnull, os.O_RDONLY)
    before = open_fds()
    os.close(older)
    leaked = os.open(private / "leaked", os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        assert {number for number, _, _ in open_fds() - before} == {leaked}
    finally:
        os.close(leaked)
    assert open_fds() - before == set()  # the older one that closed in between is no difference


def test_r10_7_a_short_write_of_the_head_leaves_no_file_no_temp_and_no_open_descriptor(
    core: ModuleType, private: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = open_fds()
    with monkeypatch.context() as patch:
        patch.setattr(os, "write", lambda fd, data: len(data) - 1)
        with pytest.raises(core.OutError):
            core.Ledger.open(private / "a.ledger", bind(core))
    assert list(private.iterdir()) == [] and open_fds() - before == set()


def test_r10_7_null_control_a_normal_create_yields_a_head_and_an_appendable_descriptor(
    core: ModuleType, private: Path
) -> None:
    ledger = core.Ledger.open(private / "a.ledger", bind(core))
    ledger.add(0, core.LineResult("no_reminder", "no_reminder", "code", 1))
    ledger.close()
    lines = (private / "a.ledger").read_bytes().splitlines()
    assert json.loads(lines[0]) == {"bind": bind(core)} and len(lines) == 2
    assert [p.name for p in private.iterdir()] == ["a.ledger"]
    assert stat.S_IMODE(os.stat(private / "a.ledger").st_mode) == 0o600


def test_r10_2_the_refused_suffixes_are_the_import_suffixes_of_the_interpreter() -> None:
    import importlib.machinery as machinery

    assert set(release.NOT_SOURCE_SUFFIXES) == (set(machinery.all_suffixes()) - {".py"}) | {".pth"}


def test_r10_7_a_taken_name_is_never_replaced_by_the_new_ledger(core: ModuleType, private: Path) -> None:
    taken = private / "a.ledger"
    taken.write_bytes(b"someone else's file\n")
    before = open_fds()
    with pytest.raises(core.OutError):
        core._new_file(taken, b"new\n")
    assert taken.read_bytes() == b"someone else's file\n" and [p.name for p in private.iterdir()] == ["a.ledger"]
    assert open_fds() - before == set()


def test_r10_7_a_leftover_temp_file_of_the_same_name_is_not_written_into(core: ModuleType, private: Path) -> None:
    leftover = private / f".a.ledger.tmp{os.getpid()}"
    leftover.write_bytes(b"old\n")
    with pytest.raises(core.OutError):
        core._new_file(private / "a.ledger", b"new\n")
    assert leftover.read_bytes() == b"old\n" and not (private / "a.ledger").exists()
