"""Part 1d-2, task 3: the whole `when` piece (rule `Spanne`) and the text length, seen from `from_reading` and
`understand` (rows G12, G13, G15).

Each row names the code result of its sentence first (`by_code` is pinned), then the class of the model answer
(`llm_class`: P, T, X or G), then what `understand` returns."""

from datetime import datetime
from typing import Any

import pytest
from llm_world import ScriptedLlm, chat_reply, make_engine

from moss import brain, llm
from moss.brain import Ask, NoReminder, Offer, Ungrounded, _View, by_code, from_reading, llm_class, understand
from moss.llm import Reading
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


def look(sentence: str, when: str, text: str, now: datetime) -> tuple[str, str, Any, Any]:
    """(code row, class of the model answer, result of `understand`, result of the code alone)."""
    code = by_code(sentence, now)
    reading = Reading("erinnerung", when, text)
    cls = llm_class(code, from_reading(reading, _View(sentence), now))
    world = make_engine(ScriptedLlm(reading), wall_start=now)
    return kind(code), cls, understand(sentence, now, world.engine).outcome, code


# (sentence, when, text, now, code row) -- every one is class G, the result is the code's own
SHORT = [
    ("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "PROPOSAL"),
    ("Erinnere mich um 15 Uhr morgen an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "PROPOSAL"),
    ("Erinnere mich um 15 Uhr am Samstag an die Sitzung", "um 15 Uhr", "die Sitzung", NOW, "PROPOSAL"),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr.", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr!", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr?", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen, um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen - um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen früh um 7 Uhr an den Zahnarzt", "um 7 Uhr", "den Zahnarzt", AT_06, "PROPOSAL"),
    ("Erinnere mich heute Abend um 20 Uhr an den Zahnarzt", "um 20 Uhr", "den Zahnarzt", AT_21, "U_TIME"),
    ("Erinnere mich morgen Abend um 8 an den Zahnarzt", "um 8", "den Zahnarzt", NOW, "PROPOSAL"),
    ("Erinnere mich morgen, also am Freitag, um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen, also am Samstag, um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen gegen Abend um 6 Uhr an den Zahnarzt", "um 6 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich morgen am späten Nachmittag um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich 16.01.2027 um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "PROPOSAL"),
    ("Erinnere mich MORGEN um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW, "PROPOSAL"),
    ("Kannst du mich ｍｏｒｇｅｎ um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", "den Zahnarzt", NOW, "NONE"),
    ("Kannst du mich am １６.０１. um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", "den Zahnarzt", NOW, "NONE"),
    ("Kannst du mich übermorgen um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", "den Zahnarzt", NOW, "NONE"),
    ("Erinnere mich morgen um 15 Uhr an Sport um 9 Uhr", "um 9 Uhr", "Sport", NOW, "PROPOSAL"),
    ("Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", "den Zahnarzt", NOW, "NONE"),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Erinnere mich heute um 9 Uhr an den Zahnarzt", "um 9 Uhr", "den Zahnarzt", NOW, "U_TIME"),
    ("Kannst du mich heute um 9 Uhr an den Zahnarzt erinnern?", "um 9 Uhr", "den Zahnarzt", NOW, "NONE"),
]
SEPARATORS = [
    "…", ".", "|", "+", "*", "_", "😀", "~", "&", "=", "\\", "´", "@", "#", "'", "-", ",", " - ", ". ", " ",
    "​", "\n",
]  # fmt: skip
SEPARATED = [
    (f"Erinnere mich an den Zahnarzt morgen{sep}um 15 Uhr", "um 15 Uhr", "den Zahnarzt", NOW, "U_TIME")
    for sep in SEPARATORS
]


@pytest.mark.parametrize(("sentence", "when", "text", "now", "row"), SHORT + SEPARATED)
def test_g12_a_time_piece_that_is_too_short_is_not_grounded_and_the_code_answers(
    sentence: str, when: str, text: str, now: datetime, row: str
) -> None:
    got_row, cls, outcome, code = look(sentence, when, text, now)
    assert got_row == row
    assert cls == "G"
    assert outcome == code
    assert not (isinstance(outcome, Offer) and outcome.proposal.at in (FRI_15, datetime(2027, 1, 15, 7, 0, tzinfo=TZ)))


def test_g12_the_separator_list_has_the_expected_size() -> None:
    assert len(SEPARATORS) == 22
    assert len(SHORT) == 25


def test_g12_a_whole_phrase_is_class_p() -> None:
    row, cls, outcome, code = look("Erinnere mich um 15 Uhr an den Zahnarzt", "um 15 Uhr", "den Zahnarzt", NOW)
    assert (row, cls) == ("PROPOSAL", "P")
    assert outcome == Offer(Proposal(FRI_15, "den Zahnarzt"))
    row, cls, outcome, code = look(
        "Erinnere mich morgen um 15 Uhr an den Zahnarzt", "morgen um 15 Uhr", "den Zahnarzt", NOW
    )
    assert (row, cls) == ("PROPOSAL", "P")
    assert outcome == Offer(Proposal(SAT_15, "den Zahnarzt"))


def test_g12_a_real_contradiction_of_the_times_stays_t_and_asks_for_the_time() -> None:
    row, cls, outcome, _ = look(
        "Erinnere mich morgen um 15 Uhr an die Sitzung um 9 Uhr", "um 9 Uhr", "die Sitzung", NOW
    )
    assert (row, cls) == ("PROPOSAL", "T")
    assert outcome == Ask("time")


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


# ---- G13 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sentence", "when", "expected"),
    [
        ("Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", NoReminder()),
        ("Erinnere mich an den Zahnarzt morgen um 15 Uhr", "um 15 Uhr", Ask("time")),
        ("Erinnere mich heute um 9 Uhr an den Zahnarzt", "um 9 Uhr", Ask("time")),
        ("Kannst du mich heute um 9 Uhr an den Zahnarzt erinnern?", "um 9 Uhr", NoReminder()),
    ],
)
def test_g13_no_offer_with_the_wrong_day_when_the_code_found_nothing(sentence: str, when: str, expected: Any) -> None:
    _, cls, outcome, _ = look(sentence, when, "den Zahnarzt", NOW)
    assert cls == "G"
    assert outcome == expected


def test_g13_the_full_phrase_makes_an_offer() -> None:
    row, cls, outcome, _ = look(
        "Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?", "morgen um 15 Uhr", "den Zahnarzt", NOW
    )
    assert (row, cls) == ("NONE", "P")
    assert outcome == Offer(Proposal(SAT_15, "den Zahnarzt"))


# ---- G15: a text over the model's limit --------------------------------------------------------------------------

LONG = " ".join(f"wort{n:03d}" for n in range(1, 40))[:300].rstrip()


def test_g15_the_long_text_is_a_fixture_of_the_right_size() -> None:
    assert len(LONG) <= 300
    assert len(LONG) > 276


SENTENCES = {
    "PROPOSAL": f"Erinnere mich morgen um 15 Uhr an {LONG}",
    "NONE": f"Kannst du mich morgen um 15 Uhr an {LONG} erinnern?",
    "U_TIME": f"Erinnere mich an {LONG} morgen um 15 Uhr",
}


@pytest.mark.parametrize("row", list(SENTENCES))
def test_g15_a_text_over_the_limit_goes_to_the_code(row: str) -> None:
    sentence = SENTENCES[row]
    got_row, cls, outcome, code = look(sentence, "morgen um 15 Uhr", LONG[:276], NOW)
    assert got_row == row
    assert cls == "G"
    assert outcome == code
    if row == "PROPOSAL":
        assert isinstance(code, Offer) and code.proposal.text == LONG


@pytest.mark.parametrize("length", [274, 275])
def test_g15_up_to_the_limit_the_text_is_taken(length: int) -> None:
    text = "q" * length
    sentence = f"Kannst du mich morgen um 15 Uhr an {text} erinnern?"
    row, cls, outcome, _ = look(sentence, "morgen um 15 Uhr", text, NOW)
    assert (row, cls) == ("NONE", "P")
    assert outcome == Offer(Proposal(SAT_15, text))


def test_g15_the_unit_is_the_length_of_the_model_text_not_of_the_piece() -> None:
    piece = "a" * 137 + "ﬁ" + "b" * 137  # 275 characters in the message; 276 once the ligature is `fi`
    model = "a" * 137 + "fi" + "b" * 137
    assert len(piece) == 275 and len(model) == 276
    sentence = f"Kannst du mich morgen um 15 Uhr an {piece} erinnern?"
    row, cls, outcome, _ = look(sentence, "morgen um 15 Uhr", model, NOW)
    assert (row, cls) == ("NONE", "G")
    assert outcome == NoReminder()


def test_g15_the_real_adapter_already_refuses_a_text_over_the_limit() -> None:
    from llm_world import FakeClock, FakeTransport

    from moss.llm import OllamaLlm

    adapter = OllamaLlm(
        FakeTransport(chat_reply("erinnerung", "morgen um 15 Uhr", "x" * 276)),
        FakeClock(100.0),
        model=brain.MODEL,
        options=brain.LABELS,
    )
    world = make_engine(adapter)
    assert understand(SENTENCES["NONE"], NOW, world.engine).outcome == NoReminder()
    assert world.health.counts["schema"] == 1
    assert llm.MAX_TEXT == 275 == brain.MAX_MODEL_TEXT


# ---- fix round r3: pins for the gaps the mutation sweep found ----------------------------------------------------


def _neighbour_cases() -> list[tuple[str, str]]:
    """(word, side) for every day word the grammar reads (taken from `DAY_WORDS`, not listed again)."""
    assert DAY_WORDS
    return [(word.capitalize(), side) for word in sorted(DAY_WORDS) for side in ("left", "right")]


def _neighbour_sentence(word: str, side: str) -> str:
    if side == "left":
        return f"Erinnere mich {word} um 15 Uhr an den Zahnarzt"
    return f"Erinnere mich um 15 Uhr {word} an den Zahnarzt"


@pytest.mark.parametrize(("word", "side"), _neighbour_cases())
def test_fixr3_g1_every_day_word_next_to_the_time_makes_it_too_short(word: str, side: str) -> None:
    sentence = _neighbour_sentence(word, side)
    assert _short(sentence, "um 15 Uhr") is True
    got = from_reading(Reading("erinnerung", "um 15 Uhr", "den Zahnarzt"), _View(sentence), NOW)
    assert got == Ungrounded()


def test_fixr3_g1_the_triage_sentence_keeps_the_weekday() -> None:
    sentence = "Erinnere mich Donnerstag um 15 Uhr an den Zahnarzt"
    assert _short(sentence, "um 15 Uhr") is True
    assert from_reading(Reading("erinnerung", "um 15 Uhr", "den Zahnarzt"), _View(sentence), NOW) == Ungrounded()


def test_fixr3_g4_a_word_that_starts_at_the_end_of_the_span_is_its_neighbour_not_part_of_it() -> None:
    message = "Wecker um 15 Uhr.morgen"
    assert brain.span_short(message, 7, 17) is True


def test_fixr3_g4_a_word_that_ends_at_the_start_of_the_span_is_its_neighbour_not_part_of_it() -> None:
    message = "Wecker 15\u0334(um 8 Uhr)"
    i = message.index("(")
    assert brain.span_short(message, i, len(message)) is True


def test_fixr3_g4_through_ground_a_word_that_begins_with_a_mark_after_the_span() -> None:
    message = "Wecker um 8 Uh\u24e1\u03345"  # the last letter of the span is circled: no word character
    got = from_reading(Reading("erinnerung", "um 8 Uhr", "Wecker"), _View(message), NOW)
    assert got == Ungrounded()


def test_fixr3_g4_through_ground_a_word_that_ends_with_a_mark_before_the_span() -> None:
    message = "Wecker 15\u0334\u24e4\u24dc 8 Uhr"  # the first letter of the span is circled: no word character
    got = from_reading(Reading("erinnerung", "um 8 Uhr", "Wecker"), _View(message), NOW)
    assert got == Ungrounded()


# ---- fix round r4: the word list and the window at their edges ---------------------------------------------------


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
