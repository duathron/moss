"""Part 1d-2, task 3: the whole `when` piece (rule `Spanne`) and the length of the text (rows G12, G13, G15), since part
V4b on the filtered text.

`weigh` says what the code makes of the pieces Claude names. A sentence the code understands is never asked about; its
pieces are weighed here all the same, because the rule must not depend on how the sentence begins."""

from datetime import datetime
from typing import Any

import pytest
from llm_world import ScriptedClaude, make_engine, no_family, weigh

from moss import brain
from moss.brain import Ask, Offer, Reading, by_code, route, understand
from moss.parse import DAY_WORDS, Proposal
from moss.scheduler import TZ

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)  # Friday
AT_06 = datetime(2027, 1, 15, 6, 0, tzinfo=TZ)
AT_21 = datetime(2027, 1, 15, 21, 0, tzinfo=TZ)
SAT_15 = datetime(2027, 1, 16, 15, 0, tzinfo=TZ)
FRI_15 = datetime(2027, 1, 15, 15, 0, tzinfo=TZ)


def kind(code: Any) -> str:
    if isinstance(code, Offer):
        return "PROPOSAL"
    if isinstance(code, Ask):
        return "U_TIME" if code.missing == "time" else "U_TEXT"
    return "NONE"


def look(sentence: str, when: str, text: str, now: datetime) -> tuple[str, Any]:
    """(code row, what becomes of the pieces). `understand` must say the same whenever it asks."""
    code, weighed = by_code(sentence, now), weigh(sentence, when, text, now)
    if route(code) == "claude":
        world = make_engine(ScriptedClaude(Reading("erinnerung", when, text)), wall_start=now)
        assert understand(sentence, now, world.engine, no_family).outcome == weighed
        assert world.claude.reads == 1
    return kind(code), weighed


# (sentence, when, text, now, code row) -- every one ends in the question for the time
SHORT = [
    ("Erinnere mich morgen um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "PROPOSAL"),
    ("Erinnere mich um 15 Uhr morgen an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "PROPOSAL"),
    ("Erinnere mich um 15 Uhr am Samstag an die Sitzung", "um 15 Uhr", "die Sitzung", NOW, "PROPOSAL"),
    ("Erinnere mich an den Kuchen morgen um 15 Uhr.", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich an den Kuchen morgen um 15 Uhr!", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich an den Kuchen morgen um 15 Uhr?", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen, um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen - um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen früh um 7 Uhr an den Kuchen", "um 7 Uhr", "den Kuchen", AT_06, "PROPOSAL"),
    ("Erinnere mich heute Abend um 20 Uhr an den Kuchen", "um 20 Uhr", "den Kuchen", AT_21, "U_TIME"),
    ("Erinnere mich morgen Abend um 8 an den Kuchen", "um 8", "den Kuchen", NOW, "PROPOSAL"),
    ("Erinnere mich morgen, also am Freitag, um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen, also am Samstag, um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen gegen Abend um 6 Uhr an den Kuchen", "um 6 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich morgen am späten Nachmittag um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich 16.01.2027 um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "PROPOSAL"),
    ("Erinnere mich MORGEN um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW, "PROPOSAL"),
    ("Kannst du mich ｍｏｒｇｅｎ um 15 Uhr an den Kuchen erinnern?", "um 15 Uhr", "den Kuchen", NOW, "NONE"),
    ("Kannst du mich am １６.０１. um 15 Uhr an den Kuchen erinnern?", "um 15 Uhr", "den Kuchen", NOW, "NONE"),
    ("Kannst du mich übermorgen um 15 Uhr an den Kuchen erinnern?", "um 15 Uhr", "den Kuchen", NOW, "NONE"),
    ("Erinnere mich morgen um 15 Uhr an Sport um 9 Uhr", "um 9 Uhr", "Sport", NOW, "PROPOSAL"),
    ("Kannst du mich morgen um 15 Uhr an den Kuchen erinnern?", "um 15 Uhr", "den Kuchen", NOW, "NONE"),
    ("Erinnere mich an den Kuchen morgen um 15 Uhr", "um 15 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Erinnere mich heute um 9 Uhr an den Kuchen", "um 9 Uhr", "den Kuchen", NOW, "U_TIME"),
    ("Kannst du mich heute um 9 Uhr an den Kuchen erinnern?", "um 9 Uhr", "den Kuchen", NOW, "NONE"),
]
SEPARATORS = [
    "…", ".", "|", "+", "*", "_", "😀", "~", "&", "=", "\\", "´", "@", "#", "'", "-", ",", " - ", ". ", " ",
    "​", "\n",
]  # fmt: skip
SEPARATED = [
    (f"Erinnere mich an den Kuchen morgen{sep}um 15 Uhr", "um 15 Uhr", "den Kuchen", NOW, "U_TIME")
    for sep in SEPARATORS
]


@pytest.mark.parametrize(("sentence", "when", "text", "now", "row"), SHORT + SEPARATED)
def test_g12_a_time_piece_that_is_too_short_leads_to_the_question(
    sentence: str, when: str, text: str, now: datetime, row: str
) -> None:
    assert look(sentence, when, text, now) == (row, Ask("time", text))


def test_g12_the_separator_list_has_the_expected_size() -> None:
    assert len(SEPARATORS) == 22
    assert len(SHORT) == 25


def test_g12_a_whole_phrase_is_an_offer() -> None:
    got = look("Erinnere mich um 15 Uhr an den Kuchen", "um 15 Uhr", "den Kuchen", NOW)
    assert got == ("PROPOSAL", Offer(Proposal(FRI_15, "den Kuchen")))
    got = look("Erinnere mich morgen um 15 Uhr an den Kuchen", "morgen um 15 Uhr", "den Kuchen", NOW)
    assert got == ("PROPOSAL", Offer(Proposal(SAT_15, "den Kuchen")))


def test_g12_the_neighbour_window_is_four_words() -> None:
    assert brain.TIME_NEAR == 4


FILLER = "und dann noch etwas"  # four words that are no day word and hold no digit


def _short(message: str, piece: str) -> bool:
    i = message.index(piece)
    assert message.count(piece) == 1
    return brain.span_short(message, i, i + len(piece))


@pytest.mark.parametrize("day_word", ["morgen", "Samstag", "16.01."])
def test_fixr1_f5_the_right_window_ends_exactly_four_words_after_the_span(day_word: str) -> None:
    near = f"Wecker um 15 Uhr {FILLER.split()[0]} {FILLER.split()[1]} {FILLER.split()[2]} {day_word}"
    assert _short(near, "um 15 Uhr") is True  # the day word is the fourth word to the right
    far = f"Wecker um 15 Uhr {FILLER} {day_word}"
    assert _short(far, "um 15 Uhr") is False  # the fifth word to the right


@pytest.mark.parametrize("day_word", ["morgen", "Samstag", "16.01."])
def test_fixr1_f5_the_left_window_starts_exactly_four_words_before_the_span(day_word: str) -> None:
    near = f"{day_word} {' '.join(FILLER.split()[1:])} um 15 Uhr Wecker"
    assert _short(near, "um 15 Uhr") is True  # the day word is the fourth word to the left
    far = f"{day_word} {FILLER} um 15 Uhr Wecker"
    assert _short(far, "um 15 Uhr") is False  # the fifth word to the left


# ---- G13 -------------------------------------------------------------------------------------------------------------


def test_g13_the_full_phrase_makes_an_offer() -> None:
    got = look("Kannst du mich morgen um 15 Uhr an den Kuchen erinnern?", "morgen um 15 Uhr", "den Kuchen", NOW)
    assert got == ("NONE", Offer(Proposal(SAT_15, "den Kuchen")))


# ---- G15: a text over the model's limit ------------------------------------------------------------------------------


@pytest.mark.parametrize(("length", "outcome"), [(275, "offer"), (276, "question")])
def test_g15_the_limit_of_the_text_is_275(length: int, outcome: str) -> None:
    # whole known words only: a cut word would become a placeholder and end in the question for another reason
    text = " ".join(["Kuchen"] * {275: 36, 276: 37}[length] + ["Paket"] * {275: 4, 276: 3}[length])
    assert len(text) == length == {"offer": brain.MAX_PIECE, "question": brain.MAX_PIECE + 1}[outcome]
    message = f"Kannst du mich morgen um 15 Uhr an {text}, erinnern?"
    world = make_engine(ScriptedClaude(Reading("erinnerung", "morgen um 15 Uhr", text)), wall_start=NOW)
    got = understand(message, NOW, world.engine, no_family).outcome
    assert got == (Offer(Proposal(SAT_15, text)) if outcome == "offer" else Ask("text"))


# ---- fix round r3: pins for the gaps the mutation sweep found --------------------------------------------------------


def _neighbour_cases() -> list[tuple[str, str]]:
    """(word, side) for every day word the grammar reads (taken from `DAY_WORDS`, not listed again)."""
    assert DAY_WORDS
    return [(word.capitalize(), side) for word in sorted(DAY_WORDS) for side in ("left", "right")]


def _neighbour_sentence(word: str, side: str) -> str:
    if side == "left":
        return f"Erinnere mich {word} um 15 Uhr an den Kuchen"
    return f"Erinnere mich um 15 Uhr {word} an den Kuchen"


@pytest.mark.parametrize(("word", "side"), _neighbour_cases())
def test_fixr3_g1_every_day_word_next_to_the_time_makes_it_too_short(word: str, side: str) -> None:
    sentence = _neighbour_sentence(word, side)
    assert _short(sentence, "um 15 Uhr") is True
    assert weigh(sentence, "um 15 Uhr", "den Kuchen", NOW) == Ask("time", "den Kuchen")


def test_fixr3_g1_the_triage_sentence_keeps_the_weekday() -> None:
    sentence = "Erinnere mich Donnerstag um 15 Uhr an den Kuchen"
    assert _short(sentence, "um 15 Uhr") is True
    assert weigh(sentence, "um 15 Uhr", "den Kuchen", NOW) == Ask("time", "den Kuchen")


def test_fixr3_g4_a_word_that_starts_at_the_end_of_the_span_is_its_neighbour_not_part_of_it() -> None:
    message = "Wecker um 15 Uhr.morgen"
    assert brain.span_short(message, 7, 17) is True


def test_fixr3_g4_a_word_that_ends_at_the_start_of_the_span_is_its_neighbour_not_part_of_it() -> None:
    message = "Wecker 15\u0334(um 8 Uhr)"
    i = message.index("(")
    assert brain.span_short(message, i, len(message)) is True


# ---- fix round r4: the word list and the window at their edges -------------------------------------------------------


def test_fixr4_words_of_a_message_with_one_word_or_a_leading_separator() -> None:
    assert brain._words("abc") == [(0, 3)]  # the one word starts at index 0 and still counts
    assert brain._words("!a") == [(1, 2)]  # a leading separator is no word
    assert brain._words("") == []


def test_fixr4_an_empty_span_after_the_only_word_sees_that_word_as_its_left_neighbour() -> None:
    assert brain.span_short("morgen", 6, 6) is True


def test_fixr4_a_word_that_touches_the_span_uses_a_place_in_the_window() -> None:
    message = "morgen xa xa xa xa̴ⓘⓝ"  # `xa̴` ends where the span `ⓘⓝ` starts
    i = message.index("ⓘ")
    assert brain.span_short(message, i, i + 2) is False
