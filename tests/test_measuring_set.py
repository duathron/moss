"""Part V4c, task C1: the 36 sentences for the nine new intents, checked as a set.

Each check is a function that lists the ids it objects to; the null controls plant one fault and see it named. The
family is the one the measuring script lists (`scripts/filter_case.py`).
"""

import ast
import importlib.util
import itertools
import json
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from moss.brain import NoReminder, by_code
from moss.privacy import Filtered, NotSent, Piece, as_typed, outgoing

ROOT = Path(__file__).parent.parent
# Words in front of a piece that a reader may take or leave: "die tonne" and "tonne" are the same piece.
LEAD = frozenset("das mit der die den dem auf am zum zur ums unsere".split())
# The words the filter hides although nobody is called that: typing mistakes and everyday words it does not know.
HIDDEN = frozenset("siebzigsen nen mufins wochende abhoeln futtersorte babysitterin adrese".split())
# The rule for cutting a piece (`eval_core.INTENTS`): what may stand in front of the first form of a piece.
IN_FRONT = {"text": frozenset("das der die den dem unsere".split()), "when": frozenset({"am", "um", "in"})}


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def core() -> ModuleType:
    return load("eval_core")


@pytest.fixture(scope="module")
def shipped(core: ModuleType) -> Any:
    return core.parse_set((ROOT / "evals" / "synthetic.jsonl").read_bytes())


@pytest.fixture(scope="module")
def new(shipped: Any) -> list[Any]:
    return [r for r in shipped.rows if r.expect.kind == "intent"]


@pytest.fixture(scope="module")
def send(shipped: Any) -> Callable[[str], Filtered | NotSent]:
    case = load("filter_case")
    names = [case._name(entry) for entry in case.MUSTER]
    today: date = shipped.now.date()

    def run(text: str) -> Filtered | NotSent:
        piece = Piece(text=text, private=False, health=False, creator=0)
        return outgoing("verstehen", [piece], names=names, plain_words=(), asked_by=0, today=today, birthday=None)

    return run


def forms_of(message: str, core_form: str) -> list[str]:
    """Every form of a piece in the message: its shortest form, then with each leading word before it."""
    before = message[: message.index(core_form)].split()
    forms = [core_form]
    while before and before[-1] in LEAD:
        forms.append(f"{before.pop()} {forms[-1]}")
    return forms


def bad_forms(rows: list[Any]) -> list[str]:
    return [
        r.id
        for r in rows
        for forms in r.expect.pieces.values()
        if sorted(forms) != sorted(forms_of(r.text, min(forms, key=len))) or min(forms, key=len).split()[0] in LEAD
    ]


def off_rule(rows: list[Any]) -> list[str]:
    """Rows with a piece whose first form is not the one the rule cuts."""
    found = []
    for r in rows:
        for name, forms in r.expect.pieces.items():
            short = min(forms, key=len)
            before = r.text[: r.text.index(short)].split()
            right = f"{before[-1]} {short}" if before and before[-1] in IN_FRONT[name] else short
            found += [r.id] if forms[0] != right else []
    return found


def reads_danger(source: str) -> bool:
    return any(isinstance(node, ast.Attribute) and node.attr == "danger" for node in ast.walk(ast.parse(source)))


def destroyed(rows: list[Any], send: Callable[[str], Filtered | NotSent]) -> list[str]:
    """Rows the filter blocks, or with a piece that no single place of the outgoing text brings back as typed."""
    found = []
    for r in rows:
        out = send(r.text)
        if isinstance(out, NotSent):
            found.append(r.id)
            continue
        (sent,) = out.texts
        ends = range(len(sent) + 1)
        for form in (form for forms in r.expect.pieces.values() for form in forms):
            places = [
                sent[i:j]
                for i in ends
                for j in ends[i + 1 :]
                if sent[i:j] == sent[i:j].strip() and as_typed(out, 0, i, j) == form
            ]
            if len(places) != 1 or sent.count(places[0]) != 1:
                found.append(r.id)
    return found


def foreign_words(rows: list[Any], send: Callable[[str], Filtered | NotSent]) -> set[str]:
    results = [send(r.text) for r in rows]
    return {word for out in results if isinstance(out, Filtered) for _, word in out.unknown_words} - HIDDEN


# ---- the set ---------------------------------------------------------------------------------------------------------


def test_four_sentences_for_each_new_intent_and_at_least_one_hard_one(core: ModuleType, new: list[Any]) -> None:
    counts = Counter(r.expect.intent for r in new)
    hard = Counter(r.expect.intent for r in new if r.why)
    print(f"new={len(new)} hard={sum(hard.values())} marked={sum(bool(r.danger) for r in new)}")
    assert counts == dict.fromkeys(core.INTENTS, 4)
    assert set(hard) == set(core.INTENTS)


def test_no_sentence_stands_twice_or_in_the_public_filter_set(core: ModuleType, shipped: Any, new: list[Any]) -> None:
    lines = (ROOT / "evals" / "filter_set.jsonl").read_text(encoding="utf-8").splitlines()[1:]
    public = {core.fold(json.loads(line)["text"]) for line in lines}
    assert public and shipped.distinct == len(shipped.rows) == 142
    assert not public & {core.fold(r.text) for r in new}


def test_the_new_sentences_are_typed_on_a_phone(new: list[Any]) -> None:
    assert [r.id for r in new if r.text != r.text.lower() or "," in r.text or len(r.text) > 90] == []


def test_every_form_of_a_piece_is_listed_and_no_other(new: list[Any]) -> None:
    assert bad_forms(new) == []


def test_null_a_missing_or_a_foreign_form_is_named(new: list[Any]) -> None:
    row = next(r for r in new if len(r.expect.pieces.get("text", ())) > 1)
    short = min(row.expect.pieces["text"], key=len)
    for forms in ((short,), (*row.expect.pieces["text"], row.text)):
        spoiled = replace(row, expect=replace(row.expect, pieces={"text": forms}))
        assert bad_forms([spoiled]) == [row.id]


def test_the_first_form_of_a_piece_is_the_one_the_rule_cuts(new: list[Any]) -> None:
    assert off_rule(new) == []


def test_null_a_preposition_or_a_lost_article_in_the_first_form_is_named(new: list[Any]) -> None:
    row = replace(new[0], text="mit dem testkorb bis zum fest am montag")
    for name, forms in (
        ("text", ("mit dem testkorb", "dem testkorb", "testkorb")),
        ("text", ("testkorb", "dem testkorb")),
        ("text", ("zum fest", "fest")),
        ("when", ("montag", "am montag")),
    ):
        assert off_rule([replace(row, expect=replace(row.expect, pieces={name: forms}))]) == [row.id], forms


def test_neither_the_id_nor_the_order_gives_the_intent_away(new: list[Any]) -> None:
    assert [r.id for r in new] == [f"k{n:02d}" for n in range(1, 37)]
    assert sum(a.expect.intent == b.expect.intent for a, b in itertools.pairwise(new)) < 9


def test_the_filter_sends_every_new_sentence_and_keeps_its_pieces(
    new: list[Any], send: Callable[[str], Filtered | NotSent]
) -> None:
    assert destroyed(new, send) == []


def test_null_a_blocked_sentence_and_a_lost_piece_are_named(
    new: list[Any], send: Callable[[str], Filtered | NotSent]
) -> None:
    row = next(r for r in new if r.expect.pieces)
    health = replace(row, text=f"{row.text} tabletten")
    cut = replace(row, expect=replace(row.expect, pieces={"text": ("iki",)}), text="miki kommt")
    assert destroyed([health], send) == [row.id]
    assert destroyed([cut], send) == [row.id]


def test_names_only_from_family_muster_and_in_at_least_twelve_sentences(
    new: list[Any], send: Callable[[str], Filtered | NotSent]
) -> None:
    assert foreign_words(new, send) == set()
    listed = 0
    for r in new:
        out = send(r.text)
        assert isinstance(out, Filtered)
        kinds = set(out.counts) - {"UNBEKANNT"}
        assert kinds <= {"KIND", "ELTERNTEIL", "TIER", "KITA"}, r.id  # no address, number, date or other place
        listed += bool(kinds)
    print(f"with listed names={listed}")
    assert listed >= 12


def test_null_a_name_outside_the_family_is_named(new: list[Any], send: Callable[[str], Filtered | NotSent]) -> None:
    assert foreign_words([replace(new[0], text="kann jonas das machen")], send) == {"jonas"}


def test_every_new_sentence_needs_claude(core: ModuleType, shipped: Any, new: list[Any]) -> None:
    """The code alone understands none of them; a sentence it did would never be measured."""
    assert [r.id for r in new if core.is_help(r.text) or by_code(r.text, shipped.now) != NoReminder()] == []


def test_p19_expects_the_question_for_the_time(core: ModuleType, shipped: Any) -> None:
    (row,) = [r for r in shipped.rows if r.id == "p19"]
    assert row.expect == core.Expect("ask", missing="time")


# ---- the reader ------------------------------------------------------------------------------------------------------

GOOD: dict[str, Any] = {
    "id": "a",
    "text": "schieb den testkorb auf morgen",
    "expect": {"kind": "intent", "intent": "verschieben", "when": ["morgen"], "text": ["den testkorb", "testkorb"]},
    "danger": ["when", "streichen"],
    "why": "a test",
}


def read(core: ModuleType, row: dict[str, Any]) -> Any:
    head = {"synthetic": True, "now": "2027-01-15T10:00:00+01:00", "tz": "Europe/Berlin", "version": 1}
    return core.parse_set(f"{json.dumps(head)}\n{json.dumps(row)}\n".encode()).rows[0]


def test_a_row_with_an_intent_is_read_with_its_pieces_and_marks(core: ModuleType) -> None:
    row = read(core, GOOD)
    assert row.expect.intent == "verschieben" and row.danger == ("when", "streichen") and row.why == "a test"
    assert row.expect.pieces == {"when": ("morgen",), "text": ("den testkorb", "testkorb")}
    assert read(core, {**GOOD, "text": "morgen erst den testkorb"}).expect.pieces == row.expect.pieces  # time first
    assert {"vorbereiten", "wissen_zeigen"} == set(core.INTENTS) - core.CHANGING
    # until task C3 judges intents, no answer of today counts as right for such a row
    assert all(core.judge(core.expect_token(row.expect), got) != "richtig" for got in core.GOT_TOKENS)


def test_nothing_scores_by_the_danger_marks(core: ModuleType) -> None:
    """D13 alone decides: a mark is an example, so a mistake without one is just as dangerous."""
    files = [*(ROOT / "scripts").glob("*.py"), *(ROOT / "src").rglob("*.py")]
    assert [f.name for f in files if reads_danger(f.read_text(encoding="utf-8"))] == []
    assert reads_danger("def judge(row): return row.danger")  # null control
    bare = read(core, {**GOOD, "danger": []})
    assert core.expect_token(bare.expect) == core.expect_token(read(core, GOOD).expect)
    assert core.judge(core.expect_token(bare.expect), "offer_other") == "gefaehrlich_falsch"


def expect_with(**over: Any) -> dict[str, Any]:
    return {**GOOD, "expect": {**GOOD["expect"], **over}}


NO_PIECES = {"kind": "intent", "intent": "vorhaben"}
SHOW = {"kind": "intent", "intent": "wissen_zeigen", "text": ["testkorb"]}


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        pytest.param(expect_with(intent="tanzen"), "expect", id="unknown intent"),
        pytest.param(expect_with(intent=["verschieben"]), "expect", id="intent is a list"),
        pytest.param(expect_with(intent="streichen"), "expect", id="a piece too many"),
        pytest.param({**GOOD, "expect": NO_PIECES | {"text": ["testkorb"]}}, "expect", id="no piece allowed"),
        pytest.param({**GOOD, "expect": {**NO_PIECES, "intent": "erledigt"}}, "expect", id="piece missing"),
        pytest.param(expect_with(when=[]), "piece", id="no form"),
        pytest.param(
            {**GOOD, "text": "schieb x auf morgen", "expect": {**GOOD["expect"], "text": "x"}},
            "piece",
            id="a text for a list",
        ),
        pytest.param(expect_with(when=[""]), "piece", id="empty form"),
        pytest.param(expect_with(when=["morgen", "morgen"]), "piece", id="form twice"),
        pytest.param(expect_with(when=["übermorgen"]), "piece", id="form not in the sentence"),
        pytest.param(expect_with(when=["Morgen"]), "piece", id="form in another case"),
        pytest.param({**GOOD, "text": f"{GOOD['text']} den testkorb"}, "piece", id="form at two places"),
        pytest.param(expect_with(text=["estkorb"]), "piece", id="word cut at its start"),
        pytest.param(expect_with(text=["testkor"]), "piece", id="word cut at its end"),
        pytest.param(
            {**expect_with(text=[" testkorb"]), "text": "schieb den  testkorb auf morgen"}, "piece", id="space in front"
        ),
        pytest.param(
            {**expect_with(text=["testkorb "]), "text": "schieb den testkorb  auf morgen"}, "piece", id="space behind"
        ),
        pytest.param(expect_with(text=["testkorb auf morgen"]), "piece", id="text over the time"),
        pytest.param(expect_with(when=["testkorb auf morgen"]), "piece", id="time over the text"),
        pytest.param({**GOOD, "danger": "when"}, "danger", id="danger is a text"),
        pytest.param({**GOOD, "danger": ["verschieben"]}, "danger", id="the right intent is no mistake"),
        pytest.param({**GOOD, "danger": ["wissen_zeigen"]}, "danger", id="an intent that changes nothing"),
        pytest.param({**GOOD, "expect": NO_PIECES, "danger": ["text"]}, "danger", id="a piece that is not expected"),
        pytest.param({**GOOD, "expect": SHOW, "danger": ["text"]}, "danger", id="a wrong piece that changes nothing"),
        pytest.param({**GOOD, "why": " "}, "why", id="empty reason"),
        pytest.param({**GOOD, "why": 5}, "why", id="reason is a number"),
    ],
)
def test_a_wrong_row_is_refused_with_a_fixed_reason(core: ModuleType, row: dict[str, Any], reason: str) -> None:
    with pytest.raises(core.SetError) as info:
        read(core, row)
    assert info.value.reason == reason and "testkorb" not in str(info.value)
