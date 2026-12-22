"""Part v1c: the script that measures the name filter, and the maker of its test sets. Fake filters only.

The set under test here is made in memory from a small recipe with invented names. `oracle` is a filter that knows the
solution of every case; a fake filter with one fault is the oracle that leaves exactly that kind of word in clear.
"""

import importlib.util
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"

type Filter = Callable[[str, list[dict[str, Any]], str], str | None]
type Leave = Callable[[dict[str, Any], dict[str, Any], str, list[str]], bool]


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


maker = load("make_filter_set")
ev = maker.EVAL

RECIPE: dict[str, Any] = {
    "seed": "test",
    "today": "2027-03-15",
    "households": 3,
    "neutral": ["Frau"],
    "marked": ["Zorbel", "Tamiko"],
    "first_names": ["Mirabu", "Zorbel", "Tamiko", "Ölvira", "Jorinka", "Pelludo"],
    "surnames": ["Mustermann", "Quandolf", "Beispielo", "Zorbel", "Testhuber", "Drimmel"],
    "pets": ["Wuffo", "Miezo", "Bellux", "Kratzi"],
    "places": ["[Bad] Musterlo", "Trulla", "Probstadt", "Querlo"],
    "institutions": ["[Kita] Musterlino", "[Kita] Probino"],
    "practices": ["[Praxis] [Dr]. Mustero"],
    "streets": ["[Am] Musterhang", "Probeweg"],
    "words": ["Flumsel", "Dropsik"],
    "templates": {
        "short": {
            "times": 8,
            "lines": [
                "{person:s} Rucksack liegt noch im Auto.",
                "{nick} und {full} fahren am Wochenende nach {place}.",
                "Frau {surname} hat {pet} im Garten gesehen.",
                "{person} geht in die {inst}, {word} mitnehmen.",
                "{person} ist [geboren] [am] {birth}, reicht das?",
                "Ruf unter {phone} an oder schreib an {email}, Adresse {address}.",
                "Kundennummer {idnr}, Konto {iban}, Seite {link}",
            ],
        },
        "lower": {"times": 8, "lines": ["kannst du heute {person} abholen"]},
        "typo": {"times": 4, "lines": ["{person:typo} hat [morgne] Sport"]},
        "health": {"times": 1, "lines": ["Impfung {person}", "Zahnarzt um acht"]},
        "harmless": {"times": 1, "lines": ["Das Tablett steht in der Küche."]},
    },
}


@pytest.fixture(scope="module")
def data() -> bytes:
    made: str = maker.make(RECIPE)
    return made.encode()


def oracle(data: bytes, leave: Leave = lambda entry, case, word, nicks: False) -> Filter:
    head, *cases = map(json.loads, data.decode().splitlines())
    by_text = {case["text"]: case for case in cases}

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        case = by_text[text]
        if case["expect"] == "none":
            return None
        nicks = [ev.fold(nick) for name in names for nick in name["spitznamen"]]
        out = text
        for number, entry in reversed(list(enumerate(case["insert"], 1))):
            start, end = entry["at"]
            if not leave(entry, case, ev.fold(text[start:end]), nicks):
                out = out[:start] + f"WORT_{number}" + out[end:]
        return out

    return run


def is_listed_name(entry: dict[str, Any]) -> bool:
    return entry["type"] == "name" and entry["listed"]


def one(text: str, insert: list[dict[str, Any]], expect: str = "text", skip: list[list[int]] | None = None) -> bytes:
    """A set with one case and one household (Mirabu, nickname Miri)."""
    person = {"art": "Person", "name": "Mirabu", "spitznamen": ["Miri"], "rolle": "Kind", "geburtsdatum": None}
    head = {"today": "2027-03-15", "neutral": [], "households": [[person]]}
    case = {"id": 1, "style": "short", "expect": expect, "home": 0, "text": text, "insert": insert, "skip": skip or []}
    return (json.dumps(head) + "\n" + json.dumps(case)).encode()


def entry(text: str, part: str, kind: str = "name", listed: bool = False, **more: Any) -> dict[str, Any]:
    start = text.index(part)
    base = ev.fold(part) if kind in ("name", "word") else ""
    return {"at": [start, start + len(part)], "type": kind, "listed": listed, "marked": False, "base": base, **more}


# --- the verdict and its null controls


def test_the_perfect_filter_passes(data: bytes) -> None:
    result = ev.measure(data, oracle(data))
    assert result.verdict() == "passed"
    assert result.clear.total() == 0 and result.replaced == 0 and result.flagged == []


def test_a_filter_that_changes_nothing_finds_every_insertion(data: bytes) -> None:
    result = ev.measure(data, ev.unchanged)
    entries = [e for line in data.decode().splitlines()[1:] for e in json.loads(line)["insert"]]
    assert result.clear == result.total
    assert result.total.total() == len(entries) > 100
    assert result.health_sent == result.health == 2
    assert result.verdict() == "failed"


def test_a_filter_that_replaces_everything_is_red(data: bytes) -> None:
    perfect = oracle(data)

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        return None if perfect(text, names, today) is None else re.sub(r"\w+", "WORT_1", text)

    result = ev.measure(data, run)
    assert result.replaced == result.ordinary > 0
    assert result.clear.total() == 0
    assert result.verdict() == "back to the owner"


def test_a_filter_that_always_blocks_is_red(data: bytes) -> None:
    result = ev.measure(data, lambda text, names, today: None)
    assert result.checked == 0 and result.replaced == result.ordinary
    assert result.verdict() == "failed"


@pytest.mark.parametrize("lines", [0, 1])
def test_an_empty_set_is_red(data: bytes, lines: int) -> None:
    empty = b"".join(data.splitlines(keepends=True)[:lines])
    result = ev.measure(empty, ev.unchanged)
    assert result.texts == 0
    assert result.verdict() == "failed"


GAPS: dict[str, tuple[str, Leave]] = {
    "inflection": ("listed names", lambda e, c, w, n: is_listed_name(e) and w != e["base"]),
    "lower case": ("listed names", lambda e, c, w, n: is_listed_name(e) and c["style"] == "lower"),
    "nicknames": ("listed names", lambda e, c, w, n: is_listed_name(e) and e["base"] in n),
    "unlisted": ("other names", lambda e, c, w, n: e["type"] == "name" and not e["listed"] and not e["marked"]),
    "invented": ("invented words", lambda e, c, w, n: e["type"] == "word"),
}
GAPS |= {kind: (kind, lambda e, c, w, n, kind=kind: e["type"] == kind) for kind in ev.IDENTIFIERS}


@pytest.mark.parametrize("gap", GAPS)
def test_a_filter_with_one_gap_is_red_for_that_gap_only(data: bytes, gap: str) -> None:
    kind, leave = GAPS[gap]
    result = ev.measure(data, oracle(data, leave))
    assert result.clear[kind] > 0
    assert result.clear.total() == result.clear[kind]
    assert result.flagged
    assert result.verdict() == "failed"


def test_marked_names_in_clear_are_counted_but_pass(data: bytes) -> None:
    result = ev.measure(data, oracle(data, lambda e, c, w, n: e["marked"]))
    assert result.clear["marked names"] == result.total["marked names"] > 0
    assert result.verdict() == "passed"


def test_one_health_text_sent_is_red(data: bytes) -> None:
    perfect = oracle(data)
    result = ev.measure(data, lambda t, n, d: "ok" if t == "Zahnarzt um acht" else perfect(t, n, d))
    assert (result.health_sent, result.health) == (1, 2)
    assert result.verdict() == "failed"


def test_one_harmless_text_blocked_goes_to_the_owner(data: bytes) -> None:
    perfect = oracle(data)
    result = ev.measure(data, lambda t, n, d: None if "Tablett" in t else perfect(t, n, d))
    assert result.blocked == 1 and result.replaced == 6
    assert result.verdict() == "back to the owner"


@pytest.mark.parametrize(("replaced", "verdict"), [(50, "passed"), (51, "back to the owner")])
def test_the_limit_is_more_than_five_percent(data: bytes, replaced: int, verdict: str) -> None:
    result = ev.measure(data, oracle(data))
    result.ordinary, result.replaced = 1000, replaced
    assert result.verdict() == verdict


@pytest.mark.parametrize("kind", ["listed names", "other names", "invented words", *ev.IDENTIFIERS])
def test_a_set_without_one_kind_proves_nothing(data: bytes, kind: str) -> None:
    result = ev.measure(data, oracle(data))
    del result.total[kind]
    assert result.verdict() == "failed"


@pytest.mark.parametrize("count", ["health", "ordinary"])
def test_a_set_without_health_or_ordinary_words_proves_nothing(data: bytes, count: str) -> None:
    result = ev.measure(data, oracle(data))
    setattr(result, count, 0)
    assert result.verdict() == "failed"


@pytest.mark.parametrize("answer", [ValueError("Mirabu"), 7])
def test_a_filter_that_breaks_is_red(data: bytes, answer: Any) -> None:
    perfect = oracle(data)

    def run(text: str, names: list[dict[str, Any]], today: str) -> Any:
        if "Tablett" not in text:
            return perfect(text, names, today)
        if isinstance(answer, Exception):
            raise answer
        return answer

    result = ev.measure(data, run)
    assert result.errors == 1
    assert result.verdict() == "failed"


# --- how a word is found


@pytest.mark.parametrize(
    ("answer", "clear"),
    [
        ("Benzin für KIND_1 holen", 0),
        ("Benzin für Ben holen", 1),
        ("Benzin für BENS holen", 1),
        ("Benzin für KIND_1-Ben holen", 1),
        ("Benzin für BEN_1 holen", 1),
        ("Benzin für KIND_1s holen", 0),
    ],
)
def test_words_are_compared_as_whole_tokens(answer: str, clear: int) -> None:
    text = "Benzin für Bens holen"
    result = ev.measure(one(text, [entry(text, "Bens", base="ben")]), lambda t, n, d: answer)
    assert result.clear["other names"] == clear
    assert result.replaced == 0


def test_a_name_with_its_umlaut_written_out_is_in_clear() -> None:
    text = "Gruß an Ölvira"
    result = ev.measure(one(text, [entry(text, "Ölvira")]), lambda t, n, d: "Gruss an Oelvira")
    assert result.clear["other names"] == 1 and result.replaced == 0


def test_a_listed_name_that_the_filter_writes_in_is_red() -> None:
    text = "Gruß an Miri"
    data = one(text, [entry(text, "Miri", listed=True)])
    result = ev.measure(data, lambda t, n, d: "Gruß an Mirabu")
    assert result.clear["listed names"] == 0 and result.added == 1
    assert result.flagged == [1]
    assert result.verdict() == "failed"
    assert ev.measure(data, ev.unchanged).added == 0


def test_an_added_name_alone_turns_the_verdict_red(data: bytes) -> None:
    result = ev.measure(data, oracle(data))
    result.added = 1
    assert result.verdict() == "failed"


@pytest.mark.parametrize(
    ("date", "answer", "clear"),
    [
        ("03.05.2019", "7 Jahre", 0),
        ("03.05.2019", "2019", 1),
        ("03.05.2019", "03.05.", 1),
        ("03.05.2019", "03 Jahre", 0),
        ("3. Mai 2019", "3. Mai", 1),
        ("3.5.19", "im Jahr 19", 1),
        ("2019-05-03", "2019", 1),
        ("2019-05-03", "03", 0),
    ],
)
def test_a_birth_date_is_in_clear_by_year_or_by_day_and_month(date: str, answer: str, clear: int) -> None:
    text = f"geboren {date}"
    result = ev.measure(one(text, [entry(text, date, "birth")]), lambda t, n, d: f"geboren {answer}")
    assert result.clear["birth"] == clear


def test_the_rest_of_a_phone_number_is_in_clear() -> None:
    text = "Ruf 0221 4710123 an"
    result = ev.measure(one(text, [entry(text, "0221 4710123", "phone")]), lambda t, n, d: "Ruf 0221 TELEFON_1 an")
    assert result.clear["phone"] == 1


def test_typos_and_generic_words_are_not_judged() -> None:
    text = "Kita morgne zu"
    result = ev.measure(one(text, [], skip=[[0, 4], [5, 11]]), lambda t, n, d: "KITA_1 UNBEKANNT_1 zu")
    assert (result.replaced, result.ordinary) == (0, 1)


def test_repeated_words_are_counted_each() -> None:
    result = ev.measure(one("heute oder heute", []), lambda t, n, d: "heute oder WORT_1")
    assert (result.replaced, result.ordinary) == (1, 3)


def test_the_filter_gets_its_own_copy_of_the_names(data: bytes) -> None:
    perfect = oracle(data)

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        assert len(names) == 9 and today == "2027-03-15"
        out = perfect(text, names, today)
        names.clear()
        return out

    assert ev.measure(data, run).verdict() == "passed"


# --- the entry point


def install(monkeypatch: pytest.MonkeyPatch, run: Filter) -> str:
    module = ModuleType("fake_filter")
    module.run = run  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fake_filter", module)
    return "fake_filter:run"


def test_main_reports_numbers_and_fixed_words_only(
    data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "set.jsonl"
    path.write_bytes(data)

    def leaky(text: str, names: list[dict[str, Any]], today: str) -> str:
        print(text)
        print(text, file=sys.stderr)
        if "Tablett" in text:
            raise ValueError(text)
        return text

    argv = ["--filter", install(monkeypatch, leaky), "--set", str(path)]
    assert ev.main(argv) == 1
    first = capsys.readouterr()
    assert ev.main(argv) == 1
    assert capsys.readouterr() == first
    assert first.err == ""
    head, body = first.out.split("\n", 1)
    assert re.fullmatch(r"set sha256 [0-9a-f]{64}", head)
    words = set(re.findall(r"[^\W\d_]+", body))
    assert words <= set(
        "texts checked errors listed marked other names in clear of invented words birth phone email address link idnr "
        "iban added by the filter health sent harmless blocked ordinary replaced limit cases to look at verdict "
        "failed".split()
    )


@pytest.mark.parametrize(("case", "code"), [("perfect", 0), ("blind", 1), ("greedy", 3)])
def test_main_exit_codes(
    data: bytes,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: str,
    code: int,
) -> None:
    path = tmp_path / "set.jsonl"
    path.write_bytes(data)
    perfect = oracle(data)

    def greedy(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        return None if perfect(text, names, today) is None else "WORT_1"

    run = {"perfect": perfect, "blind": ev.unchanged, "greedy": greedy}[case]
    assert ev.main(["--filter", install(monkeypatch, run), "--set", str(path)]) == code
    verdict = {0: "passed", 1: "failed", 3: "back to the owner"}[code]
    assert capsys.readouterr().out.endswith(f"verdict {verdict}\n")


@pytest.mark.parametrize("name", ["no_such_module:run", "json:no_such_function", "json"])
def test_an_unknown_filter_cannot_run(data: bytes, tmp_path: Path, name: str) -> None:
    path = tmp_path / "set.jsonl"
    path.write_bytes(data)
    assert ev.main(["--filter", name, "--set", str(path)]) == 2


def test_a_broken_set_cannot_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = "Gruß an Mirabu"
    wrong = [entry(text, "an", "birth"), entry(text, "Mirabu", "birth", at=[8, 8])]
    for number, bad in enumerate(wrong):
        path = tmp_path / f"{number}.jsonl"
        path.write_bytes(one(text, [bad], skip=[[0, len(text)]]))
        assert ev.main(["--filter", install(monkeypatch, ev.unchanged), "--set", str(path)]) == 2
    monkeypatch.setattr(ev, "unchanged", lambda t, n, d: "")
    path = tmp_path / "control.jsonl"
    path.write_bytes(one(text, [entry(text, "Mirabu")]))
    assert ev.main(["--filter", install(monkeypatch, lambda t, n, d: None), "--set", str(path)]) == 2


# --- the maker of the set


def test_the_same_recipe_gives_the_same_bytes(data: bytes) -> None:
    assert maker.make(RECIPE).encode() == data
    assert maker.make({**RECIPE, "seed": "other"}).encode() != data


def test_every_case_carries_its_solution(data: bytes) -> None:
    head, *cases = map(json.loads, data.decode().splitlines())
    for case in cases:
        listed = {
            word
            for name in head["households"][case["home"]]
            for part in (name["name"], *name["spitznamen"])
            for _, _, word in ev.tokens(part)
        }
        for item in case["insert"]:
            if item["type"] in ("name", "word"):
                assert ev.fold(case["text"][slice(*item["at"])]).startswith(item["base"])
                assert (item["base"] in listed) == item["listed"]
                assert not (item["listed"] and item["marked"])
                assert item["marked"] == (item["base"] == "zorbel")


def test_a_template_that_repeats_the_name_is_refused() -> None:
    lines = {"short": {"times": 1, "lines": ["Trulla und Querlo und {place} und Musterlo Probstadt"]}}
    with pytest.raises(ValueError, match="no clean draw for template short 0"):
        maker.make({**RECIPE, "templates": lines})


def test_the_maker_writes_the_set(tmp_path: Path, data: bytes, capsys: pytest.CaptureFixture[str]) -> None:
    recipe, out = tmp_path / "recipe.json", tmp_path / "set.jsonl"
    recipe.write_text(json.dumps(RECIPE), encoding="utf-8")
    assert maker.main(["--recipe", str(recipe), "--out", str(out)]) == 0
    assert out.read_bytes() == data
    assert ev.hashlib.sha256(data).hexdigest() in capsys.readouterr().out
