"""Part V5, task 1: the ten situations, the labels and the instructions (plan rows F2 and F30)."""

import json
import re
from datetime import date
from typing import Any

import pytest
from thinking_world import ERIKA, KITA, LUNA, MIKA, NAMES, TODAY, cases, send

from moss import claude, privacy, thinking
from moss.privacy import Filtered, Name

RUNS = ("durchdenken", "wochenausblick", "vorbereiten")
LABELS = {
    name: value
    for name, value in vars(thinking).items()
    if name.isupper() and name[0] != "_" and isinstance(value, str)
}
# which labels the instruction of a run has to explain
EXPLAINED = {
    "durchdenken": set(LABELS) - {"EVENT", "NO_DAY"},
    "wochenausblick": {
        "EVENT",
        "NO_DAY",
        "LAST_YEAR",
        "CIRCUMSTANCE",
        "PLANNED",
        "PROPOSED",
        "DONE",
        "REJECTED",
        "STEP",
    },
    "vorbereiten": {"SUBJECT", "STEP", "ORDER"},
}


def leaves_unchanged(text: str, run: str) -> bool:
    """Does the text pass the filter without a change, and the finished request the last check of the door?"""
    filtered = send(text, run=run)
    body = claude.request_bytes(run, filtered, TODAY)
    return filtered.texts == (text,) and claude._is_safe(body, run, NAMES, (), TODAY)


# ---- F2: the labels ----------------------------------------------------------------------------------------------


def test_f2_the_labels_are_found() -> None:
    assert len(LABELS) == 20 and LABELS["SUBJECT"] == "Das Vorhaben"


@pytest.mark.parametrize("run", RUNS)
@pytest.mark.parametrize("name", sorted(LABELS))
def test_f2_every_label_leaves_as_it_is(name: str, run: str) -> None:
    label = LABELS[name]
    assert leaves_unchanged(label, run)
    if not label.endswith("."):
        assert leaves_unchanged(label + ":", run) and leaves_unchanged(f"{label}: Kuchen, Freitag, 18.09.2026", run)


def test_f2_null_control_a_label_of_unknown_words_is_found() -> None:
    assert not leaves_unchanged("Zieldatum", "durchdenken")


@pytest.mark.parametrize("run", RUNS)
def test_f2_the_instruction_explains_the_labels_of_its_run(run: str) -> None:
    system = claude.RUN_SETTINGS[run].system
    assert [name for name in sorted(EXPLAINED[run]) if f'"{LABELS[name]}"' not in system] == []


# ---- F30: instruction and schema ---------------------------------------------------------------------------------


def around(run: str, filtered: Filtered) -> tuple[str, str, dict[str, Any]]:
    """The whole request with the user text cut out, and the user text."""
    body = claude.request_bytes(run, filtered, TODAY).decode()
    content = json.loads(body)["messages"][0]["content"]
    head, found, tail = body.partition(json.dumps(content, ensure_ascii=False))
    assert found
    return head, tail, json.loads(content)


def test_the_instruction_for_a_second_run_explains_questions_and_answers() -> None:
    system = claude.RUN_SETTINGS["durchdenken"].system
    second = system[system.index("Verfeinern") :]
    assert '"Bisherige Frage"' in second and '"Antwort der Eltern"' in second


def test_the_instruction_asks_to_think_further_when_little_is_known() -> None:
    system = claude.RUN_SETTINGS["durchdenken"].system
    little = system[system.index(thinking.LITTLE_KNOWN) : system.index(thinking.MORE_KNOWN)]
    for part in ("8 bis 15 Fragen", "mindestens vier", "Schritten", "nicht erwähnt", "Vorschlag"):
        assert part in little, part


@pytest.mark.parametrize("run", RUNS)
def test_f30_two_families_send_the_same_instruction_and_schema(run: str) -> None:
    other = (Name("person", "Lena Beispiel", (), "kind", date(2018, 5, 6)), Name("ort", "Musterstadt", (), "", None))
    one = around(run, send("Mika besucht die Kita Sonnenschein", run=run))
    two = around(run, send("Lena besucht Musterstadt", run=run, names=other))
    assert one[:2] == two[:2] and one[2] != two[2]


@pytest.mark.parametrize("run", RUNS)
def test_f30_no_instruction_names_somebody_of_the_situations(run: str) -> None:
    names, _ = cases.load()
    system = claude.RUN_SETTINGS[run].system
    words = {w.casefold() for w in re.findall(r"[^\W\d_]+", system + claude.RUN_SETTINGS[run].schema)}
    parts = {p.casefold() for n in names for whole in (n.name, *n.spitznamen) for p in whole.split()}
    assert words & parts <= {"kita"} and "sommerfeld" not in words


def lists_of_objects(schema: dict[str, Any]) -> list[dict[str, Any]]:
    found = [schema["items"]] if schema["type"] == "array" and schema["items"]["type"] == "object" else []
    inner = [schema["items"]] if schema["type"] == "array" else list(schema.get("properties", {}).values())
    return found + [x for part in inner for x in lists_of_objects(part)]


def test_every_list_of_objects_ends_with_a_short_required_field() -> None:
    """Without one a list may end after its first entry (plan D12)."""
    last = {}
    for run in RUNS:
        for item in lists_of_objects(json.loads(claude.RUN_SETTINGS[run].schema)):
            assert item["required"] == list(item["properties"])
            last[run, len(last)] = list(item["properties"])[-1]
    assert list(last.values()) == ["geschenk_fuer", "geschenk_fuer", "urteil", "gleich_wie"]


@pytest.mark.parametrize("run", RUNS)
def test_no_schema_offers_a_check_up_a_time_or_an_underscore_in_a_fixed_word(run: str) -> None:
    schema = claude.RUN_SETTINGS[run].schema
    assert not re.search(r"untersuchung|checkup|uhrzeit", schema, re.IGNORECASE)
    fixed = re.findall(r'"enum":\[(.*?)\]', schema)
    # `privacy.restore` would refuse the whole answer; only the receiver of a present is brought back on its own
    receivers = '"ELTERNTEIL_1","ELTERNTEIL_2","beide","jemand anderes","unklar","kein Geschenk"'
    assert all("_" not in words for words in fixed if words != receivers)
    assert fixed.count(receivers) == {"durchdenken": 4, "wochenausblick": 1}.get(run, 0)


def test_the_instructions_explain_the_receiver_of_a_present() -> None:
    think, outlook = (" ".join(claude.RUN_SETTINGS[run].system.split()) for run in ("durchdenken", "wochenausblick"))
    for text in (think, outlook):
        for word in ("ELTERNTEIL_1", "ELTERNTEIL_2", '"beide"', '"jemand anderes"', '"unklar"', '"kein Geschenk"'):
            assert word in text
    for example in ("Torte mit dem Namen abholen", "ablenken", "Geschenke einpacken", "in anderer Post"):
        assert example in think
    assert "einlaufen" not in think


# ---- the situations ----------------------------------------------------------------------------------------------

NAMES_OF_CASES, CASES = cases.load()


def test_there_are_five_weeks_and_six_plans() -> None:
    assert [c["id"] for c in CASES] == ["W1", "W2", "W3", "W4", "W5", "P1", "P2", "P3", "P4", "P5", "P6"]
    assert {c["lauf"] for c in CASES if c["id"][0] == "W"} == {"wochenausblick"}
    assert {c["lauf"] for c in CASES if c["id"][0] == "P"} == {"durchdenken"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_every_situation_leaves_whole_and_without_a_listed_name(case: dict[str, Any]) -> None:
    result = cases.filtered(case, NAMES_OF_CASES)
    assert isinstance(result, Filtered) and len(result.kept) == len(cases.pieces_of(case, NAMES_OF_CASES))
    words = set(re.findall(r"[^\W\d_]+", " ".join(result.texts)))
    assert words.isdisjoint({"Mika", "Miki", "Muster", "Erika", "Jonas", "Papa", "Erna", "Luna", "Felix", "Sommerfeld"})
    assert result.birthday == ("04.11." if case["id"] == "P1" else None)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            c,
            id=c["id"],
            marks=pytest.mark.xfail(
                c["id"] == "P5",
                reason='"Assistenten: Tragt": a colon starts a sentence for the filter, but not for the last check',
                strict=True,
            ),
        )
        for c in CASES
    ],
)
def test_the_last_check_of_the_door_lets_every_situation_pass(case: dict[str, Any]) -> None:
    today = date.fromisoformat(case["heute"])
    result = cases.filtered(case, NAMES_OF_CASES)
    assert isinstance(result, Filtered)
    body = claude.request_bytes(case["lauf"], result, today)
    assert claude._is_safe(body, case["lauf"], NAMES_OF_CASES, (), today)


def test_every_label_of_a_situation_is_explained_to_its_run() -> None:
    for case in CASES:
        result = cases.filtered(case, NAMES_OF_CASES)
        assert isinstance(result, Filtered)
        heads = {text.split(":")[0] for text in result.texts} & set(LABELS.values())
        system = claude.RUN_SETTINGS[case["lauf"]].system
        assert heads and [head for head in heads if f'"{head}"' not in system] == [], case["id"]


def test_the_bare_title_from_the_calendar_leaves_with_what_is_around_it() -> None:
    result = cases.filtered(CASES[-1], NAMES_OF_CASES)
    assert isinstance(result, Filtered)
    assert result.texts[0] == "Das Vorhaben: Hochzeit UNBEKANNT_1, Samstag, 24.10.2026"
    assert thinking.LITTLE_KNOWN in result.texts and thinking.MORE_KNOWN not in result.texts
    assert not any(text.startswith((thinking.ORDER, thinking.LETTER)) for text in result.texts)
    assert sum(text.startswith(thinking.OTHER_EVENT + ":") for text in result.texts) >= 2
    assert thinking.CIRCUMSTANCE + ":" in result.texts


def test_the_display_follows_the_rules_of_the_module() -> None:
    week = {c["id"]: " | ".join(cases.texts_of(c, NAMES_OF_CASES)) for c in CASES}
    assert "Termin: Erika Dienstreise, Freitag, 20.11.2026 bis Samstag, 21.11.2026" in week["W2"]
    assert "Geburtstag Oma Erna" not in week["W3"]  # stored, so the code finds it without Claude
    assert "Termin: Urlaub" not in week["W5"]  # planned already
    assert "15" not in (cases.ROOT / "scripts" / "thinking_cases.py").read_text(encoding="utf-8")


def test_the_display_shows_what_leaves_and_what_stays(capsys: pytest.CaptureFixture[str]) -> None:
    assert cases.main(["P1", "W1"]) == 0
    out = capsys.readouterr().out
    assert [line for line in out.splitlines() if line.startswith(("W", "P"))] == [
        "W1, Lauf wochenausblick, heute Montag, 14.09.2026",
        "P1, Lauf durchdenken, heute Montag, 14.09.2026",
    ]
    assert "  Geburtstag: 04.11.\n" in out and "KIND_1 4" in out and "Mika" not in out
    assert "Termin: Hochzeit UNBEKANNT_1, Samstag, 24.10.2026" in out
    assert "Versteckt, weil unbekannt: Sommerfeld" in out


def test_the_display_says_when_nothing_or_not_all_would_leave() -> None:
    week = CASES[0] | {"umstaende": ["Mika hat morgen einen Termin beim Zahnarzt."]}
    lines = cases.show(week, NAMES_OF_CASES)
    assert "  Weggelassen: Mika hat morgen einen Termin beim Zahnarzt." in lines
    assert not any("Zahnarzt" in line for line in lines if "Weggelassen" not in line)
    plan = CASES[5] | {"text": "Termin beim Zahnarzt planen"}
    assert cases.show(plan, NAMES_OF_CASES)[1:] == ["  Es ginge nichts hinaus: health"]


def test_an_unknown_situation_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert cases.main(["W9"]) == 2
    assert capsys.readouterr().out == ""


def test_the_names_of_the_tests_are_in_the_form_of_the_filter() -> None:
    assert privacy.outgoing(
        "durchdenken", [], names=(MIKA, ERIKA, LUNA, KITA), plain_words=(), asked_by=None, today=TODAY, birthday=None
    ) == privacy.NotSent("empty")


def test_the_wedding_has_a_list_of_themes_that_never_leaves() -> None:
    """For the owner who judges a real answer: what a good plan for P6 thinks of, though nobody has mentioned it."""
    case = next(c for c in CASES if c["id"] == "P6")
    themes = case["erwartete_themen"]
    assert len(themes) == len(set(themes)) >= 8
    sent = " | ".join(cases.texts_of(case, NAMES_OF_CASES))
    assert not any(theme in sent for theme in themes)
