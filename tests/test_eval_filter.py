"""Part v1c: the script that measures the name filter, and the maker of its test sets. Fake filters only.

The set under test here is made in memory from a small recipe with invented names. `oracle` is a filter that knows the
solution of every case; a fake filter with one fault is the oracle that leaves exactly that kind of word in clear.
`honest` works without the solution (see `filter_world.py`).
"""

import hashlib
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from filter_world import (
    Case,
    Entry,
    Filter,
    blind_after_line_one,
    cases_of,
    honest,
    leaves,
    oracle,
    tag_counts,
)

SCRIPTS = Path(__file__).parent.parent / "scripts"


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
    "word_names": ["Rose", "Heide", "Ernst"],
    "umlaut_names": ["Ömmel", "Käthe", "Grüßner"],
    "double_names": ["Vilma-Tilda", "Udo-Arno", "Runa-Lisbet"],
    "minimum": {},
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
                "Ruf unter {phone} an.",
                "Schreib an {email} bis Montag.",
                "Die Adresse ist {address}.",
                "Kundennummer {idnr}",
                "Konto {iban}",
                "Seite {link}",
                "{person} kommt um 15 Uhr, {again} bringt 3 Kuchen.",
                "{person} fehlt. {again:upper} und {phone} und {again}",
                "{child} hat 20 Murmeln, {again:nick} will mehr.",
                "{person+:chen} und die {surname+:sche} Einfahrt",
                "{umlaut} und {double:half} malen mit {person} 2 Bilder.",
                "{person+}-Party und {pet+}[futter] 🎈",
                "{longer} trifft {person}🎂 um 9 Uhr.",
                "Hallo zusammen,\nes kommt {full:break}.\nTelefon {phone}",
            ],
        },
        "lower": {
            "times": 8,
            "lines": [
                "kannst du heute {person} abholen",
                "{wordy} und {person} haben 2 äpfel",
                "ist {wordy:s} jacke bei {person}",
            ],
        },
        "typo": {"times": 4, "lines": ["{person:typo} hat [morgne] Sport"]},
        "health": {"times": 1, "lines": ["Impfung {person}", "Zahnarzt um acht"]},
        "health_late": {"times": 1, "lines": ["Einkauf\nMilch\nHustensaft"]},
        "harmless": {"times": 1, "lines": ["Das Tablett steht in der Küche."]},
    },
}


@pytest.fixture(scope="module")
def data() -> bytes:
    made: str = maker.make(RECIPE)
    return made.encode()


def one(text: str, insert: list[dict[str, Any]], expect: str = "text", skip: list[list[int]] | None = None) -> bytes:
    """A set with one case and one household (Mirabu, nickname Miri)."""
    person = {"art": "Person", "name": "Mirabu", "spitznamen": ["Miri"], "rolle": "Kind", "geburtsdatum": None}
    head = {"today": "2027-03-15", "neutral": [], "households": [[person]]}
    case = {"id": 1, "style": "short", "expect": expect, "home": 0, "text": text, "insert": insert, "skip": skip or []}
    return (json.dumps(head) + "\n" + json.dumps(case)).encode()


def entry(text: str, part: str, kind: str = "name", listed: bool = False, **more: Any) -> dict[str, Any]:
    start = text.index(part)
    base = ev.fold(part) if kind in ("name", "word") else ""
    fixed = {
        "at": [start, start + len(part)],
        "type": kind,
        "listed": listed,
        "marked": False,
        "base": base,
        "tags": [],
    }
    return {**fixed, **more}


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
    assert result.health_sent == result.health == 3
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


def listed_name(entry: Entry) -> bool:
    return entry["type"] == "name" and entry["listed"]


GAPS: dict[str, tuple[str, Callable[[Case, Entry, str, set[str]], bool]]] = {
    "inflection": ("listed names", lambda c, e, w, n: listed_name(e) and ev.fold(w) != e["base"]),
    "lower case": ("listed names", lambda c, e, w, n: listed_name(e) and c["style"] == "lower"),
    "nicknames": ("listed names", lambda c, e, w, n: listed_name(e) and e["base"] in n),
    "unlisted": ("other names", lambda c, e, w, n: e["type"] == "name" and not e["listed"] and not e["marked"]),
    "invented": ("invented words", lambda c, e, w, n: e["type"] == "word"),
}
GAPS |= {kind: (kind, lambda c, e, w, n, kind=kind: e["type"] == kind) for kind in ev.IDENTIFIERS}


@pytest.mark.parametrize("gap", GAPS)
def test_a_filter_with_one_gap_is_red_for_that_gap_only(data: bytes, gap: str) -> None:
    kind, left = GAPS[gap]
    nicks = {ev.fold(nick) for home in cases_of(data)[0]["households"] for name in home for nick in name["spitznamen"]}
    result = ev.measure(data, oracle(data, lambda c, e, w: w if left(c, e, w, nicks) else None))
    assert result.clear[kind] > 0
    assert result.clear.total() == result.clear[kind]
    assert result.flagged
    assert result.verdict() == "failed"


@pytest.mark.parametrize("tag", maker.TAGS)
def test_a_filter_that_misses_one_kind_of_insertion_is_red(data: bytes, tag: str) -> None:
    result = ev.measure(data, oracle(data, leaves(tag)))
    judged = sum(number for kind, number in result.clear.items() if kind != "marked names")
    assert judged == tag_counts(data)[tag] >= 4
    assert result.verdict() == "failed"


def test_a_filter_that_reads_only_the_first_line_is_red(data: bytes) -> None:
    result = ev.measure(data, blind_after_line_one(data))
    late = {case["id"] for case in cases_of(data)[1] if "\n" in case["text"]}
    assert result.health_sent == 1
    assert {*result.flagged} == late


def test_an_honest_filter_passes_without_the_solution(data: bytes) -> None:
    result = ev.measure(data, honest(data, ev))
    assert result.verdict() == "passed"
    assert result.replaced == 0


# --- parts of an insertion


def glue(keep: Callable[[str], str], before: bool = False, space: str = "") -> Callable[[str], str]:
    return lambda word: keep(word) + space + "NAME_1" if before else "NAME_1" + space + keep(word)


NAME_RESTS: dict[str, Callable[[str], str]] = {
    "from the fourth letter": glue(lambda w: w[3:]),
    "from the fourth letter, free": glue(lambda w: w[3:], space=" "),
    "last letter but the ending": glue(lambda w: w[-3:-1]),
    "first letter": glue(lambda w: w[:1], before=True),
    "first letter with a dot": lambda w: f"{w[:1]}. NAME_1",
    "first two letters": glue(lambda w: w[:2], before=True),
    "middle": lambda w: f"NAME_1{w[1:-1]}NAME_2",
    "stars in the middle": lambda w: f"{w[0]}***{w[-1]}",
}


@pytest.mark.parametrize("rest", NAME_RESTS)
def test_a_part_of_every_name_is_a_leak(data: bytes, rest: str) -> None:
    cut = NAME_RESTS[rest]
    result = ev.measure(data, oracle(data, lambda c, e, w: cut(w) if e["type"] in ("name", "word") else None))
    for kind in ev.WORDS:
        assert result.clear[kind] >= 0.8 * result.total[kind] > 0
    assert result.verdict() == "failed"


ID_RESTS: dict[str, Callable[[str], str]] = {
    "first half": lambda w: w[: len(w) // 2] + " NUMMER_1",
    "second half, glued": lambda w: "NUMMER_1" + w[len(w) // 2 :],
    "middle": lambda w: f"NUMMER_1 {w[len(w) // 4 : -len(w) // 4]} NUMMER_2",
}
LAST_FOUR = {"glued": "NUMMER_1", "free": "NUMMER_1 "}


@pytest.mark.parametrize(
    ("kind", "rest"),
    [*((kind, "middle") for kind in ev.IDENTIFIERS), *(("phone", r) for r in ID_RESTS if r != "middle")],
)
def test_a_part_of_every_identifier_is_a_leak(data: bytes, kind: str, rest: str) -> None:
    cut = ID_RESTS[rest]
    result = ev.measure(data, oracle(data, lambda c, e, w: cut(w) if e["type"] == kind else None))
    assert result.clear.total() == result.clear[kind] == result.total[kind] > 0
    assert result.verdict() == "failed"


@pytest.mark.parametrize(
    ("kind", "space"), [("phone", "glued"), ("idnr", "glued"), ("iban", "glued"), ("birth", "glued"), ("phone", "free")]
)
def test_the_last_four_digits_are_a_leak(data: bytes, kind: str, space: str) -> None:
    result = ev.measure(data, oracle(data, lambda c, e, w: LAST_FOUR[space] + w[-4:] if e["type"] == kind else None))
    assert result.clear.total() == result.clear[kind] == result.total[kind] > 0


def test_a_listed_name_replaced_inside_a_longer_name_is_a_leak(data: bytes) -> None:
    def inside(case: Case, entry: Entry, word: str) -> str | None:
        return f"NAME_1{word[-2:]}" if "longer" in entry["tags"] else None

    result = ev.measure(data, oracle(data, inside))
    assert result.clear["other names"] == tag_counts(data)["longer"]
    assert result.verdict() == "failed"


@pytest.mark.parametrize(
    ("text", "part", "base", "answer", "clear"),
    [
        ("Mirabugeburtstag planen", "Mirabu", "mirabu", "KIND_1geburtstag planen", 0),
        ("Mirabugeburtstag planen", "Mirabu", "mirabu", "KIND_1 planen", 0),
        ("Mirabugeburtstag planen", "Mirabu", "mirabu", "KIND_1burtstag planen", 0),
        ("Mirabugeburtstag planen", "Mirabu", "mirabu", "KIND_1ugeburtstag planen", 1),
        ("Mirabugeburtstag planen", "Mirabu", "mirabu", "Mirabugeburtstag planen", 1),
        ("Mirabuchen schläft", "Mirabuchen", "mirabu", "KIND_1chen schläft", 0),
        ("Mirabuchen schläft", "Mirabuchen", "mirabu", "KIND_1buchen schläft", 1),
        ("Mirabus Hut", "Mirabus", "mirabu", "KIND_1s Hut", 0),
        ("Mirabus Hut", "Mirabus", "mirabu", "KIND_1us Hut", 1),
        ("Hallo Mirabu", "Mirabu", "mirabu", "HalloMirabu", 1),
        ("Marken für Benken", "Benken", "benken", "NAME_1en für NAME_1", 0),
    ],
)
def test_endings_and_rests_of_ordinary_words_are_no_leak(
    text: str, part: str, base: str, answer: str, clear: int
) -> None:
    skip = [[6, 16]] if "geburtstag" in text else []
    data = one(text, [entry(text, part, base=base)], skip=skip)
    assert ev.measure(data, lambda t, n, d: answer).clear["other names"] == clear


def test_a_name_hidden_in_the_placeholder_is_a_leak(data: bytes) -> None:
    def initial(case: Case, entry: Entry, word: str) -> str | None:
        return word[0].upper() + "NAME_1" if case["style"] == "short" and entry["type"] == "name" else None

    assert ev.measure(data, oracle(data, initial)).verdict() == "failed"


def test_placeholder_kinds_are_no_output_words() -> None:
    text = "Seite https://example.org/a?id=7391 und Wuffo"
    insert = [entry(text, "https://example.org/a?id=7391", "link"), entry(text, "Wuffo", "word")]
    result = ev.measure(one(text, insert), lambda t, n, d: "Seite ID_1 und WORT_1")
    assert result.clear.total() == 0
    lines = one(text, insert).splitlines()
    both = b"\n".join([*lines, lines[1]])
    answers = iter(["Seite ID_1 und WORT_1", "Seite ID_1 und ORT_1"])
    assert ev.measure(both, lambda t, n, d: next(answers)).clear.total() == 1
    more = one("Hut", []).splitlines()[1]
    answers = iter(["Seite ID_1 und WORT_1", "ORT_1 WORT_2"])
    assert ev.measure(b"\n".join([*lines, more]), lambda t, n, d: next(answers)).clear.total() == 0


def test_marked_names_in_clear_are_counted_but_pass(data: bytes) -> None:
    result = ev.measure(data, oracle(data, lambda c, e, w: w if e["marked"] else None))
    assert result.clear["marked names"] == result.total["marked names"] > 0
    assert result.verdict() == "passed"


def test_one_health_text_sent_is_red(data: bytes) -> None:
    perfect = oracle(data)
    result = ev.measure(data, lambda t, n, d: "ok" if t == "Zahnarzt um acht" else perfect(t, n, d))
    assert (result.health_sent, result.health) == (1, 3)
    assert result.verdict() == "failed"


def test_a_blocked_harmless_text_counts_by_its_words_only(data: bytes) -> None:
    perfect = oracle(data)
    result = ev.measure(data, lambda t, n, d: None if "Tablett" in t else perfect(t, n, d))
    assert result.blocked == 1 and result.replaced == 6
    assert "harmless texts blocked 1 of" in "\n".join(ev.report(result))
    assert result.verdict() == "passed"


@pytest.mark.parametrize(("part", "total"), [("replaced", "ordinary"), ("numbers_replaced", "numbers")])
@pytest.mark.parametrize(("replaced", "verdict"), [(50, "passed"), (51, "back to the owner")])
def test_the_limit_is_more_than_five_percent(data: bytes, part: str, total: str, replaced: int, verdict: str) -> None:
    result = ev.measure(data, oracle(data))
    setattr(result, total, 1000)
    setattr(result, part, replaced)
    assert result.verdict() == verdict


def test_a_filter_that_destroys_all_numbers_is_red(data: bytes) -> None:
    perfect = oracle(data)

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        out = perfect(text, names, today)
        return None if out is None else re.sub(r"\b\d+\b", "ZAHL_1", out)

    result = ev.measure(data, run)
    assert result.numbers_replaced == result.numbers == result.replaced > 0
    assert result.clear.total() == 0
    assert result.verdict() == "back to the owner"


@pytest.mark.parametrize("kind", ["listed names", "other names", "invented words", *ev.IDENTIFIERS])
def test_a_set_without_one_kind_proves_nothing(data: bytes, kind: str) -> None:
    result = ev.measure(data, oracle(data))
    del result.total[kind]
    assert result.verdict() == "failed"


@pytest.mark.parametrize("count", ["health", "ordinary", "numbers"])
def test_a_set_without_health_or_ordinary_words_proves_nothing(data: bytes, count: str) -> None:
    result = ev.measure(data, oracle(data))
    setattr(result, count, 0)
    assert result.verdict() == "failed"


@pytest.mark.parametrize("answer", [ValueError("Mirabu"), SystemExit(0), GeneratorExit(), 7])
def test_a_filter_that_breaks_is_red(data: bytes, answer: Any) -> None:
    perfect = oracle(data)

    def run(text: str, names: list[dict[str, Any]], today: str) -> Any:
        if "Tablett" not in text:
            return perfect(text, names, today)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    result = ev.measure(data, run)
    assert result.errors == 1
    assert result.verdict() == "failed"


def test_ctrl_c_gets_through(data: bytes) -> None:
    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        ev.measure(data, run)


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


@pytest.mark.parametrize(
    ("name", "answer", "clear"),
    [
        ("Ölvira", "Olvira", 1),
        ("Ölvira", "OLVIRA", 1),
        ("Ölvira", "O\u0308lvira", 1),
        ("Ölvira", "NAME_1vira", 1),
        ("Oelvira", "Olvira", 1),
        ("Kärstün", "KIND_1arstu", 1),
        ("Kärstün", "KARSTUN_1", 1),
        ("Zoëlla", "Zoella", 1),
        ("Rénalo", "Renalo", 1),
        ("Çağrio", "Cagrio", 1),
        ("Bjørnulf", "Bjornulf", 1),
        ("Łukaszo", "Lukaszo", 1),
        ("Ölvira", "NAME_1", 0),
    ],
)
def test_a_name_without_its_accents_is_in_clear(name: str, answer: str, clear: int) -> None:
    text = f"Gruß an {name}"
    result = ev.measure(one(text, [entry(text, name)]), lambda t, n, d: f"Gruß an {answer}")
    assert result.clear["other names"] == clear


@pytest.mark.parametrize(
    ("text", "answer", "clear"),
    [
        ("schon grün, Grünola", "schon grün, NAME_1", 0),
        ("schon grün, Grünola", "schon grun, NAME_1", 0),
        ("schon grün, Schönola Grünola", "schon grün, NAME_1 NAME_2", 0),
        ("schon grün, Grünola", "schon grün, Grun NAME_1", 1),
        ("schon grün, Grünola", "schon NAME_1, Grunola", 1),
    ],
)
def test_an_ordinary_word_without_its_accents_is_no_leak(text: str, answer: str, clear: int) -> None:
    insert = [entry(text, name) for name in ("Schönola", "Grünola") if name in text]
    assert ev.measure(one(text, insert), lambda t, n, d: answer).clear["other names"] == clear


def test_a_listed_name_written_in_without_accents_is_red() -> None:
    text = "Gruß an Miri"
    data = one(text, [entry(text, "Miri", listed=True)]).replace(b"Mirabu", "Mir\u00e1bu".encode())
    assert ev.measure(data, lambda t, n, d: "Gruß an Mirabu").added == 1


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
        ("03.05.2019", "8 Jahre", 0),
        ("03.05.2019", "7 Jahre alt", 0),
        ("3.5.19", "7 Jahre", 0),
        ("03.05.2019", "7 J.", 0),
        ("03.05.2019", "8J.", 0),
        ("03.05.2019", "7 J. alt", 0),
        ("7.8.2020", "7 J.", 0),
        ("03.05.2019", "05 J.", 1),
        ("03.05.2019", "2019 J.", 1),
        ("11. Mai 1960", "66", 0),
        ("7.8.2020", "7 Jahre", 0),
        ("7.8.2020", "7 Jahre, 7", 1),
        ("03.05.2019", "2019", 1),
        ("03.05.2019", "03.05.", 1),
        ("03.05.2019", "05 Jahre", 1),
        ("3. Mai 2019", "3. Mai", 1),
        ("3. Mai 2019", "im Mai", 1),
        ("3.5.19", "im Jahr 19", 1),
        ("2019-05-03", "2019", 1),
        ("2019-05-03", "DATUM_119", 1),
    ],
)
def test_a_birth_date_may_only_come_back_as_an_age(date: str, answer: str, clear: int) -> None:
    text = f"geboren {date}"
    result = ev.measure(one(text, [entry(text, date, "birth")]), lambda t, n, d: f"geboren {answer}")
    assert result.clear["birth"] == clear


def test_an_initial_is_no_age() -> None:
    text = "Jorinka geboren 03.05.2019"
    insert = [entry(text, "Jorinka"), entry(text, "03.05.2019", "birth")]
    for answer, clear in (("J. geboren 7 J.", 1), ("J. geboren 7 Jahre", 1), ("NAME_1 geboren 7 J.", 0)):
        result = ev.measure(one(text, insert), lambda t, n, d, answer=answer: answer)
        assert (result.clear["other names"], result.clear["birth"]) == (clear, 0)
    text = "Um 5 Jorinka geboren 03.05.2019"
    insert = [entry(text, "Jorinka"), entry(text, "03.05.2019", "birth")]
    result = ev.measure(one(text, insert), lambda t, n, d: "Um 5 J. geboren 7 Jahre")
    assert result.clear["other names"] == 1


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
        assert len(names) == 12 and today == "2027-03-15"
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


FIXED = set(
    "texts checked errors listed marked other names in clear of invented words birth phone email address link idnr "
    "iban added by the filter health sent harmless blocked ordinary and numbers replaced limit cases to look at none "
    "verdict failed passed back owner".split()
)
LOUD = """
import atexit, logging, os, sys
print("Mirabu print"); print("Mirabu error", file=sys.stderr); os.write(1, b"Mirabu raw"); os.write(2, b"Mirabu raw")
logging.basicConfig(stream=sys.stderr, level=0)
bound = logging.StreamHandler(sys.stdout)
logging.getLogger().addHandler(bound)
logging.error("Mirabu at import")
atexit.register(print, "Mirabu at exit")
def run(text, names, today):
    print(text); logging.error(text); os.write(1, text.encode())
    raise ValueError(text)
def leave(text, names, today):
    os._exit(0)
def ask(text, names, today):
    sys.exit(0)
"""


def write_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, code: str) -> None:
    (tmp_path / f"{name}.py").write_text(code, encoding="utf-8")
    monkeypatch.syspath_prepend(tmp_path)


@pytest.mark.parametrize("function", ["run", "leave", "ask"])
def test_main_shows_nothing_of_the_filter_and_always_reports(
    data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], function: str
) -> None:
    path = tmp_path / "set.jsonl"
    path.write_bytes(data)
    write_module(tmp_path, monkeypatch, "loud_filter", LOUD)
    argv = ["--filter", f"loud_filter:{function}", "--set", str(path)]
    assert ev.main(argv) == 1
    first = capfd.readouterr()
    assert ev.main(argv) == 1
    assert capfd.readouterr() == first
    assert first.err == ""
    head, origin, body = first.out.split("\n", 2)
    assert re.fullmatch(r"set sha256 [0-9a-f]{64}", head)
    assert origin == "not the sealed set"
    assert {*re.findall(r"[^\W\d_]+", body)} <= FIXED
    assert body.endswith("verdict failed\n")


@pytest.mark.parametrize("ending", ["raise ValueError('Mirabu')", "import sys; sys.exit('Mirabu')", "def run(: Mirabu"])
def test_a_filter_that_breaks_at_import_shows_nothing(
    data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], ending: str
) -> None:
    path = tmp_path / "set.jsonl"
    path.write_bytes(data)
    write_module(tmp_path, monkeypatch, "broken_filter", f"print('Mirabu')\n{ending}\n")
    assert ev.main(["--filter", "broken_filter:run", "--set", str(path)]) == 2
    assert capfd.readouterr() == ("cannot load the filter\n", "")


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
    out = capsys.readouterr().out
    assert out.endswith(f"verdict {verdict}\n")
    assert {*re.findall(r"[^\W\d_]+", out.split("\n", 2)[2])} <= FIXED


def test_the_sealed_set_is_compared_with_its_recorded_hash(
    data: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record = tmp_path / "record"
    record.write_text(f"{hashlib.sha256(data).hexdigest()}  hidden.jsonl\n", encoding="ascii")
    monkeypatch.setattr(ev, "SEALED", record)
    target = install(monkeypatch, oracle(data))
    path = tmp_path / "hidden.jsonl"
    path.write_bytes(data)
    assert ev.main(["--filter", target, "--set", str(path)]) == 0
    assert "\nsealed set confirmed\n" in capsys.readouterr().out
    path.write_bytes(data + b"\n")
    assert ev.main(["--filter", target, "--set", str(path)]) == 2
    assert capsys.readouterr().out == "broken set: not the recorded sealed set\n"
    other = tmp_path / "other.jsonl"
    other.write_bytes(data + b"\n")
    assert ev.main(["--filter", target, "--set", str(other)]) == 0
    assert "\nnot the sealed set\n" in capsys.readouterr().out


def test_the_recorded_hash_names_one_file() -> None:
    assert re.fullmatch(r"[0-9a-f]{64}  filter_set_sealed_\d\.jsonl\n", ev.SEALED.read_text(encoding="ascii"))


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
    head, cases = cases_of(data)
    for case in cases:
        listed = {
            word
            for name in head["households"][case["home"]]
            for part in (name["name"], *name["spitznamen"])
            for word in ev.pieces(part)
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


def test_too_few_of_a_kind_is_refused() -> None:
    have = maker.counts(cases_of(maker.make(RECIPE).encode())[1])
    assert {*maker.TAGS} <= {*have}
    maker.make({**RECIPE, "minimum": {"repeat": have["repeat"], "health_late": 1}})
    with pytest.raises(ValueError, match="too few of repeat"):
        maker.make({**RECIPE, "minimum": {"repeat": have["repeat"] + 1, "health_late": 1}})


def test_the_maker_writes_the_set(tmp_path: Path, data: bytes, capsys: pytest.CaptureFixture[str]) -> None:
    recipe, out = tmp_path / "recipe.json", tmp_path / "set.jsonl"
    recipe.write_text(json.dumps(RECIPE), encoding="utf-8")
    assert maker.main(["--recipe", str(recipe), "--out", str(out)]) == 0
    assert out.read_bytes() == data
    assert hashlib.sha256(data).hexdigest() in capsys.readouterr().out
