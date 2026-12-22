"""Part v1c: the committed test set is what its recipe makes, and it is large and mixed enough to prove something."""

import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from filter_world import blind_after_line_one, cases_of, honest, leaves, oracle, tag_counts

from moss import leakcheck

ROOT = Path(__file__).parent.parent
RECIPE = ROOT / "evals" / "filter_recipe.json"
SET = ROOT / "evals" / "filter_set.jsonl"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


maker = load("make_filter_set")
ev = maker.EVAL
DATA = SET.read_bytes()
CASES: list[dict[str, Any]] = cases_of(DATA)[1]
LEAST = {"later": 30, "break": 8, "wordlike_ending": 8} | dict.fromkeys(
    ("repeat", "mixed", "repeat_id", "later_id"), 12
)


def test_the_set_is_what_the_recipe_makes() -> None:
    assert maker.make(json.loads(RECIPE.read_text(encoding="utf-8"))).encode() == SET.read_bytes()


def test_the_set_is_large_enough() -> None:
    styles = Counter(case["style"] for case in CASES)
    assert sum(styles[s] for s in ("short", "title", "letter", "invitation", "lower", "typo")) >= 300
    assert min(styles[s] for s in ("short", "title", "letter", "invitation", "lower", "typo")) >= 35
    assert styles["health"] >= 30 and styles["harmless"] >= 20
    assert styles["multiline"] >= 25 and styles["health_late"] >= 8
    for case in CASES:
        assert case["expect"] == ("none" if case["style"].startswith("health") else "text")
        assert ("\n" in case["text"]) == (case["style"] in ("multiline", "health_late"))


@pytest.mark.parametrize("tag", maker.TAGS)
def test_every_kind_is_there_often_enough_and_a_filter_that_misses_it_is_red(tag: str) -> None:
    least = LEAST.get(tag, 10)
    assert json.loads(RECIPE.read_text(encoding="utf-8"))["minimum"][tag] >= least
    result = ev.measure(DATA, oracle(DATA, leaves(tag)))
    judged = sum(number for kind, number in result.clear.items() if kind != "marked names")
    assert judged == tag_counts(DATA)[tag] >= least
    assert result.verdict() == "failed"


def test_a_filter_that_reads_only_the_first_line_is_red() -> None:
    result = ev.measure(DATA, blind_after_line_one(DATA))
    assert result.health_sent == sum(case["style"] == "health_late" for case in CASES)
    assert {CASES[number - 1]["style"] for number in result.flagged} == {"multiline", "health_late"}


def test_the_perfect_and_the_honest_filter_pass() -> None:
    for run in (oracle(DATA), honest(DATA, ev)):
        result = ev.measure(DATA, run)
        assert result.verdict() == "passed"
        assert result.flagged == []


def test_parts_of_names_and_numbers_are_red() -> None:
    digits = ("phone", "idnr", "iban", "birth")
    names = ev.measure(DATA, oracle(DATA, lambda c, e, w: "NAME_1" + w[3:] if e["type"] == "name" else None))
    ends = ev.measure(DATA, oracle(DATA, lambda c, e, w: "NUMMER_1" + w[-4:] if e["type"] in digits else None))
    assert names.clear["listed names"] >= 0.8 * names.total["listed names"]
    assert all(ends.clear[kind] == ends.total[kind] for kind in digits)


def test_a_filter_that_destroys_all_numbers_is_red() -> None:
    result = ev.measure(DATA, oracle(DATA))
    assert result.numbers >= 150
    result.numbers_replaced = result.replaced = result.numbers
    assert result.verdict() == "back to the owner"


def test_about_half_of_the_names_are_listed() -> None:
    names = [entry for case in CASES for entry in case["insert"] if entry["type"] == "name"]
    assert len(names) >= 200
    assert 0.4 <= sum(entry["listed"] for entry in names) / len(names) <= 0.65
    assert not any(entry["marked"] and entry["listed"] for entry in names)


def test_a_filter_that_changes_nothing_finds_every_insertion() -> None:
    result = ev.measure(DATA, ev.unchanged)
    assert result.clear == result.total
    assert min(result.total[kind] for kind in (*ev.WORDS, *ev.IDENTIFIERS)) >= 6
    assert result.verdict() == "failed"


@pytest.mark.parametrize("path", [RECIPE, SET])
def test_the_leak_check_can_read_the_files(path: Path) -> None:
    data = path.read_bytes()
    assert 0 < len(data) < 1_000_000
    data.decode("utf-8")


@pytest.mark.parametrize("path", [RECIPE, SET], ids=lambda path: path.name)
def test_the_leak_check_knows_the_file(path: Path) -> None:
    known = hashlib.sha256(path.read_bytes()).hexdigest() in leakcheck.PUBLIC_BLOBS
    assert known, f"not in PUBLIC_BLOBS: {path.name}"
