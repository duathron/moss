"""Part 1d-2, task 2: the time words of the parser behind the span rule (rows V1-V3).

One source (`parse.DAY_WORDS`, derived from the constants of `parse.py`) and three ways to check it: a second
derivation from the source text (V1), a classification of every module constant (V2), the behaviour of the real
parser against a pool of words it must not read (V3). All lists are written here, not read from the code under test.
"""

import ast
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from time_corpus import NOW_MORNING, full_phrases, reads

from moss import parse

PARSE_SRC = Path(parse.__file__)
# the constants that hold words of the time language; the first nine hold the neighbour words (the day words)
NEIGHBOUR_CONSTANTS = (
    "_WEEKDAYS",
    "_DAY_OFFSET",
    "_MORNING",
    "_AFTERNOON",
    "_EVENING",
    "_NO_CLOCK",
    "_MONTHS",
    "_MONTH_ABBR",
    "_MONTH_ALIAS",
)
TIME_CONSTANTS = (*NEIGHBOUR_CONSTANTS, "_NUMBER_OF", "_REL", "_DAY_PART", "_PART", "_TIME_PART")
OTHER_CONSTANTS = (
    "Missing",
    "TZ",
    "SNOOZE_DEFAULT_SECONDS",
    "SNOOZE_MIN_SECONDS",
    "SNOOZE_MAX_SECONDS",
    "MAX_WHEN",
    "MAX_SNOOZE_REST",
    "MAX_SNOOZE_TEXT",
    "MAX_YEAR_AHEAD",
    "_PAST_SLIP_DAYS",
    "_TOMORROW_FROM_HOUR",
    "_TRIGGER",
    "_CONNECTOR",
    "_LATER_WORDS",
    "_SNOOZE_UNIT",
    "_UNIT_ALIAS",
    "_PARTS",
    "_MONTH_NUMBER",
    "_DAY_TIME",
    "_TIME_DAY",
    "_TIME_ONLY",
    "_DAY_PART_TIME",
    "_DAY_TIME_PART",
    "_DAY_PART_ONLY",
    "_PART_TIME",
    "_TIME_PART_ONLY",
    "_SPAN_NEUTRAL",
    "_REFUSED_TIME_WORDS",
    "_LETTERS",
    "_GROUP_NAME",
    "DAY_WORDS",
)
# words of time the grammar does not read: they only make moss ask (`test_brain_beside.py`), `parse` never uses them
BESIDE_CONSTANTS = (
    "_WEEKDAY",
    "_SPAN_OF_DAYS",
    "_FEAST",
    "_ENDING",
    "_TENS",
    "_ORDINAL",
    "_TIME_WHOLE",
    "_TIME_INSIDE",
    "_JUST_BEFORE",
    "_BEFORE_DAY",
    "_SHORT_DAYS",
)
WEEKDAYS = {"montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"}
DAYS = {"heute", "morgen", "übermorgen", "uebermorgen"}
PAST_DAYS = {"gestern", "vorgestern"}
MORNING = {"früh", "frueh", "morgens"}
AFTERNOON = {"nachmittag", "nachmittags"}
EVENING = {"abend", "abends"}
NO_CLOCK = {"vormittag", "vormittags", "mittag", "mittags", "nacht", "nachts"}  # read, never turned into a time
MONTHS = {
    "januar",
    "februar",
    "märz",
    "april",
    "mai",
    "juni",
    "juli",
    "august",
    "september",
    "oktober",
    "november",
    "dezember",
}
MONTH_SHORT = {"jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez", "sept", "maerz"}
WORD = WEEKDAYS | DAYS | PAST_DAYS | MORNING | AFTERNOON | EVENING | NO_CLOCK | MONTHS | MONTH_SHORT
NUMBERS = {
    "eins",
    "zwei",
    "drei",
    "vier",
    "fünf",
    "fuenf",
    "sechs",
    "sieben",
    "acht",
    "neun",
    "zehn",
    "elf",
    "zwölf",
    "zwoelf",
}
OWN = {
    "am",
    "einem",
    "einer",
    "halb",
    "in",
    "min",
    "minute",
    "minuten",
    "std",
    "stunde",
    "stunden",
    "tag",
    "tagen",
    "uhr",
    "um",
} | NUMBERS
NEUTRAL = {"am", "einem", "einer", "in", "um", "uhr"}  # grammar words that carry no time of their own
REFUSED = {"viertel", "dreiviertel"}  # time words people write next to a clock time, refused by the grammar (R-1f-1)
GRAMMAR = (
    "_REL",
    "_DAY_TIME",
    "_TIME_DAY",
    "_TIME_ONLY",
    "_DAY_PART_TIME",
    "_DAY_TIME_PART",
    "_DAY_PART_ONLY",
    "_PART_TIME",
    "_TIME_PART_ONLY",
)
NOT_NEIGHBOURS_WITH_I = {"in", "min", "minute", "minuten", "einem", "einer"}
LETTERS = re.compile(r"[^\W\d_]{2,}")
GROUP_NAME = re.compile(r"\(\?P<\w+>")


def module_assignments() -> dict[str, ast.expr]:
    """Every assignment at module level of `parse.py`, by name (read from the source text, not from the module)."""
    out: dict[str, ast.expr] = {}
    for node in ast.parse(PARSE_SRC.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            out[node.target.id] = node.value
    return out


def strings_in(node: ast.expr) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def derived() -> tuple[set[str], set[str]]:
    """(neighbour words, all words of the time constants), derived from the source text."""
    assigned = module_assignments()
    neighbours = {s.lower() for name in NEIGHBOUR_CONSTANTS for s in strings_in(assigned[name]) if s.isalpha()}
    every: set[str] = set()
    for name in TIME_CONSTANTS:
        for text in strings_in(assigned[name]):
            every.update(LETTERS.findall(GROUP_NAME.sub("", text).lower()))
    return neighbours, every


# ---- V1 --------------------------------------------------------------------------------------------------------------


def test_v1_the_day_words_equal_a_second_derivation_from_the_source_text() -> None:
    neighbours, every = derived()
    assert neighbours == WORD
    assert parse.DAY_WORDS == WORD | (OWN - NEUTRAL) | REFUSED  # every word of the grammar except the neutral ones
    assert set(parse._SPAN_NEUTRAL) == NEUTRAL
    assert set(parse._REFUSED_TIME_WORDS) == REFUSED
    assert every == WORD | OWN
    assert WORD.isdisjoint(OWN)
    print(f"V1: {len(parse.DAY_WORDS)} neighbour words, {len(every)} words of the time constants")


def test_v1_the_set_is_a_frozenset_of_lower_case_words() -> None:
    assert isinstance(parse.DAY_WORDS, frozenset)
    assert all(w == w.lower() and w.isalpha() for w in parse.DAY_WORDS)


def probe(word: str) -> str:
    """A phrase in which the grammar reads `word` (it is read at `NOW_MORNING`, Fr 2027-01-15 10:00)."""
    if word in MORNING:
        return f"morgen {word} um 7 Uhr"
    if word in AFTERNOON:
        return f"morgen {word} um 3 Uhr"
    if word in EVENING or word in NO_CLOCK:
        return f"morgen {word} um 8 Uhr"
    if word in MONTHS or word in MONTH_SHORT:
        day = 10 if word.startswith("dez") else 20  # the 20 December of last year is only 26 days past: a question
        return f"{day}. {word} um 15 Uhr"
    return f"{word} um 15 Uhr"


@pytest.mark.parametrize("word", sorted(WORD - PAST_DAYS - NO_CLOCK))
def test_v1_no_dead_word_every_day_word_is_read_by_the_parser(word: str) -> None:
    assert reads(probe(word), NOW_MORNING) is not None, word


@pytest.mark.parametrize("word", sorted(PAST_DAYS | NO_CLOCK))
def test_v1_the_words_the_grammar_knows_but_never_turns_into_a_time_are_matched_not_read(word: str) -> None:
    phrase = probe(word) if word in NO_CLOCK else f"{word} um 15 Uhr"
    assert reads(phrase, NOW_MORNING) is None, word
    shapes = (parse._DAY_PART_TIME, parse._DAY_TIME) if word in NO_CLOCK else (parse._DAY_TIME, parse._TIME_DAY)
    assert any(shape.fullmatch(phrase) for shape in shapes), word  # the grammar matched it, the rule refused it
    assert not any(shape.fullmatch(phrase.replace(word, "xyzzy")) for shape in shapes), word  # null control


# ---- V2 --------------------------------------------------------------------------------------------------------------


def test_v2_every_module_constant_is_classified() -> None:
    assigned = set(module_assignments())
    classified = set(TIME_CONSTANTS) | set(OTHER_CONSTANTS) | set(BESIDE_CONSTANTS)
    assert assigned - classified == set(), (
        "a new constant of parse.py: time language? then decide TIME and DAY_WORDS/OWN"
    )
    assert classified - assigned == set()
    assert set(TIME_CONSTANTS).isdisjoint(OTHER_CONSTANTS)
    print(f"V2: {len(assigned)} constants, TIME {len(TIME_CONSTANTS)}, OTHER {len(OTHER_CONSTANTS)}")


def test_v2_the_grammar_never_uses_a_word_it_cannot_read() -> None:
    readers = ("is_time_word", "names_time", "is_ordinal", "holds_time", "shifts_time", "names_day", "is_short_day")
    users: dict[str, set[str]] = {}
    for node in ast.parse(PARSE_SRC.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef):
            users[node.name] = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    found = {name for name, used in users.items() if used & {*BESIDE_CONSTANTS, *readers}}
    assert found == {"names_time", "is_ordinal", "holds_time", "shifts_time", "is_short_day"}


def test_v2_constants_that_compose_time_constants_carry_no_letters_of_their_own() -> None:
    assigned = module_assignments()
    composing = []
    for name in OTHER_CONSTANTS:
        names = {n.id for n in ast.walk(assigned[name]) if isinstance(n, ast.Name)}
        if names & set(TIME_CONSTANTS):
            composing.append(name)
            own = [w for s in strings_in(assigned[name]) for w in LETTERS.findall(GROUP_NAME.sub("", s))]
            assert own == [], (name, own)
    assert composing == [
        "_PARTS",
        "_MONTH_NUMBER",
        "_DAY_TIME",
        "_TIME_DAY",
        "_TIME_ONLY",
        "_DAY_PART_TIME",
        "_DAY_TIME_PART",
        "_DAY_PART_ONLY",
        "_PART_TIME",
        "_TIME_PART_ONLY",
    ]
    print(f"V2: composing constants {composing}")


# ---- V3 --------------------------------------------------------------------------------------------------------------

POOL = (
    "früh frueh abends abend morgens vormittags vormittag nachmittags nachmittag nachts nacht mittags mittag "
    "mitternacht später spaeter viertel dreiviertel nächsten nächste naechste kommenden wochenende montags "
    "dienstags mittwochs donnerstags freitags samstags sonntags mo di mi do fr sa so wochentag werktag ostern mitte "
    "anfang ende bis gegen ab vor nach noch jetzt sofort gleich zahnarzt sitzung oma tonne training heut morgn "
    "übermorgn woche wochen monat monate jahr jahre sekunden sekunde stündlich täglich diese dieser diesen den die "
    "der das ein eine einen und oder an auf zu von mit bei für nicht bitte danke "
    "sonnabend silvester weihnachten heiligabend montagabend sonntagmorgen mitternachts nachmitternacht halbe "
    "halbieren halbtags jänner sommer winter herbst frühling frühstück abendessen mittagessen nachtruhe gesternabend "
    "morgenfrüh übergestern uebergestern viertelstunde dreißig neunzehn zwölfte achtel achte fünfte zwo dreizehn "
    "vierzehn mrz sonnenaufgang"
).split()


def phrase_words() -> list[list[str]]:
    return [p.split(" ") for p in full_phrases(NOW_MORNING)]


def substitutions(words: list[str], pool_word: str) -> Iterator[str]:
    for k in range(len(words)):  # one word replaced
        yield " ".join([*words[:k], pool_word, *words[k + 1 :]])
    for k in range(len(words) + 1):  # inserted at every gap
        yield " ".join([*words[:k], pool_word, *words[k:]])


def test_v3_the_parser_reads_no_word_the_plan_does_not_know() -> None:
    started = time.thread_time()
    _, every = derived()
    pool = sorted(set(POOL) - every)
    phrases = phrase_words()
    tried = 0
    accepted: list[str] = []
    for pool_word in pool:
        for words in phrases:
            for candidate in substitutions(words, pool_word):
                tried += 1
                if reads(candidate, NOW_MORNING) is not None:
                    accepted.append(candidate)
    elapsed = time.thread_time() - started
    print(
        f"V3: {len(pool)} pool words, {len(phrases)} phrases, {tried} substitutions, "
        f"{len(accepted)} accepted, {elapsed:.1f} s"
    )
    assert accepted == []
    assert len(pool) > 100 and tried > 100000
    assert elapsed < 20.0


def test_v3_dotted_and_dotless_i_variants_open_no_gap_for_a_day_word() -> None:
    _, every = derived()
    with_i = sorted(w for w in every if "i" in w)
    phrases = phrase_words()
    tried = 0
    read_from: set[str] = set()
    gaps: list[str] = []
    for word in with_i:
        for variant in (word.replace("i", "ı"), word.replace("i", "İ")):
            for words in phrases:
                for k in range(len(words)):
                    tried += 1
                    text = " ".join([*words[:k], variant, *words[k + 1 :]])
                    if reads(text, NOW_MORNING) is not None:
                        read_from.add(word)
                        if word in parse.DAY_WORDS and not parse.is_time_word(variant):
                            gaps.append(variant)
    print(f"V3 dotted i: {len(with_i) * 2} variants, {tried} replacements, read from {sorted(read_from)}")
    assert tried > 1000
    assert read_from <= NOT_NEIGHBOURS_WITH_I
    assert read_from & parse.DAY_WORDS == {"min", "minute", "minuten"}  # read through a variant, so the fold must hold
    assert gaps == []


def test_v3_the_dotless_and_the_dotted_capital_i_fold_to_the_neighbour() -> None:
    assert parse.is_time_word("mınute") is True
    assert parse.is_time_word("MİNUTE") is True
    assert parse.is_time_word("minuze") is False  # null control: a letter other than the i is no neighbour


# ---- H1: the structural guard: a word of the compiled grammar without a decision fails here --------------------------


def grammar_words() -> set[str]:
    words: set[str] = set()
    for name in GRAMMAR:
        words.update(LETTERS.findall(GROUP_NAME.sub("", getattr(parse, name).pattern).lower()))
    return words


def test_h1_every_word_of_the_compiled_grammar_is_a_neighbour_or_decided_neutral() -> None:
    words = grammar_words()
    assert len(words) > 60
    assert words <= parse.DAY_WORDS | set(parse._SPAN_NEUTRAL), sorted(
        words - parse.DAY_WORDS - set(parse._SPAN_NEUTRAL)
    )


def test_h1_the_neutral_words_are_words_of_the_grammar_and_not_neighbours() -> None:
    assert set(parse._SPAN_NEUTRAL) <= grammar_words()
    assert set(parse._SPAN_NEUTRAL).isdisjoint(parse.DAY_WORDS)
    assert all(reason.strip() for reason in parse._SPAN_NEUTRAL.values())


@pytest.mark.parametrize("word", ["halb", "viertel", "dreiviertel", "acht", "zwölf", "stunden", "min", "tagen"])
def test_h1_the_words_next_to_a_clock_time_are_neighbours(word: str) -> None:
    assert parse.is_time_word(word)


@pytest.mark.parametrize("word", ["um", "uhr", "am", "in", "einer", "einem"])
def test_h1_null_control_the_neutral_words_are_not_neighbours(word: str) -> None:
    assert not parse.is_time_word(word)


def test_r4_d_a_literal_list_of_neighbours_and_neutral_words_independent_of_the_derivation() -> None:
    """A hand list, not derived from the grammar patterns (the structural test shares `_LETTERS` with the code)."""
    for word in (
        "halb",
        "früh",
        "morgens",
        "abend",
        "nachmittag",
        "zwei",
        "zwölf",
        "viertel",
        "dreiviertel",
        "morgen",
        "übermorgen",
    ):
        assert word in parse.DAY_WORDS, word
    for word in ("um", "uhr", "am", "in"):
        assert word not in parse.DAY_WORDS, word
