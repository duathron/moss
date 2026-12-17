"""Part 1f-a, rows T8 and T9: the new time words next to a piece the model cut short, and `combine` as it was.

`jetzt` is Fr 2027-01-15 10:00. Each sentence names the code result first, then the class of the model answer and what
`understand` returns. Expected values are written here from the target table of the plan.
"""

from datetime import datetime

import pytest
from llm_world import ScriptedLlm, make_engine

from moss.brain import (
    Ask,
    LlmLabel,
    LlmProposal,
    NoReminder,
    Offer,
    Ungrounded,
    _View,
    by_code,
    combine,
    from_reading,
    llm_class,
    understand,
)
from moss.llm import Reading
from moss.parse import DAY_WORDS, Proposal
from moss.scheduler import TZ

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)


def local(day: str, clock: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=TZ)


def look(sentence: str, when: str, text: str, now: datetime = NOW) -> tuple[object, str, object]:
    """(result of the code alone, class of the model answer, result of `understand`)."""
    code = by_code(sentence, now)
    cls = llm_class(code, from_reading(Reading("erinnerung", when, text), _View(sentence), now))
    world = make_engine(ScriptedLlm(Reading("erinnerung", when, text)), wall_start=now)
    return code, cls, understand(sentence, now, world.engine).outcome


# ---- T8: a piece cut out of a longer time phrase is too short, the code answers ----------------------------------

CUT = [
    # (sentence, the piece the model cut out, the code result)
    (
        "Erinnere mich abends um 8 Uhr an die Tabletten",
        "um 8 Uhr",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Tabletten")),
    ),
    (
        "Erinnere mich heute Abend um 8 an die Tabletten",
        "um 8",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Tabletten")),
    ),
    (
        "Erinnere mich morgen früh um 7 Uhr an den Zahnarzt",
        "um 7 Uhr",
        Offer(Proposal(local("2027-01-16", "07:00"), "den Zahnarzt")),
    ),
    (
        "Erinnere mich um 8 Uhr abends an die Tabletten",
        "um 8 Uhr",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Tabletten")),
    ),
    (
        "Erinnere mich nachmittags um 3 Uhr an das Paket",
        "um 3 Uhr",
        Offer(Proposal(local("2027-01-15", "15:00"), "das Paket")),
    ),
    ("Erinnere mich am 3. Januar um 8 an die Steuer", "um 8", Ask("time")),
    (
        "Erinnere mich am 20. Januar um 8 an die Steuer",
        "um 8",
        Offer(Proposal(local("2027-01-20", "08:00"), "die Steuer")),
    ),
    ("Erinnere mich gestern um 9 Uhr an die Sitzung", "um 9 Uhr", Ask("time")),
    ("Erinnere mich vorgestern um 9 Uhr an die Sitzung", "um 9 Uhr", Ask("time")),
    ("Erinnere mich um 9 Uhr gestern an die Sitzung", "um 9 Uhr", Ask("time")),
]


@pytest.mark.parametrize(("sentence", "piece", "code_result"), CUT)
def test_t8_the_cut_piece_is_not_grounded_and_the_code_answers(sentence: str, piece: str, code_result: object) -> None:
    code, cls, outcome = look(sentence, piece, "irgendetwas")
    assert code == code_result
    assert cls == "G"
    assert outcome == code_result


def test_t8_a_whole_phrase_is_class_p() -> None:
    sentence = "Erinnere mich abends um 8 Uhr an die Tabletten"
    code, cls, outcome = look(sentence, "abends um 8 Uhr", "die Tabletten")
    assert cls == "P"
    assert outcome == code == Offer(Proposal(local("2027-01-15", "20:00"), "die Tabletten"))


def test_t8_a_whole_phrase_with_a_day_is_class_p() -> None:
    sentence = "Erinnere mich morgen Abend um 8 an die Tabletten"
    code, cls, outcome = look(sentence, "morgen Abend um 8", "die Tabletten")
    assert cls == "P"
    assert outcome == code == Offer(Proposal(local("2027-01-16", "20:00"), "die Tabletten"))


def test_t8_every_new_word_next_to_a_time_makes_it_short() -> None:
    new = {"früh", "frueh", "morgens", "abend", "abends", "nachmittag", "nachmittags", "gestern", "vorgestern"}
    new |= {"januar", "dezember", "jan", "dez", "sept", "mär", "maerz", "nacht", "nachts", "mittags", "vormittags"}
    assert new <= DAY_WORDS
    for word in sorted(new):
        sentence = f"Erinnere mich {word.capitalize()} um 15 Uhr an den Zahnarzt"
        got = from_reading(Reading("erinnerung", "um 15 Uhr", "den Zahnarzt"), _View(sentence), NOW)
        assert got == Ungrounded(), word


def test_t8_the_old_day_words_are_still_there() -> None:
    old = {"heute", "morgen", "übermorgen", "uebermorgen", "montag", "dienstag", "mittwoch", "donnerstag"}
    old |= {"freitag", "samstag", "sonntag"}
    assert old <= DAY_WORDS


# ---- T9: `combine` as it was -------------------------------------------------------------------------------------

SENTENCE = "Erinnere mich morgen Abend um 8 an den Zahnarzt"
CODE = Offer(Proposal(local("2027-01-16", "20:00"), "den Zahnarzt"))


def test_t9_the_new_code_offer_with_a_model_answer_of_another_time_is_a_question() -> None:
    other = LlmProposal(Proposal(local("2027-01-16", "18:00"), "den Zahnarzt"))
    assert by_code(SENTENCE, NOW) == CODE
    assert llm_class(CODE, other) == "T"
    assert combine(CODE, other) == Ask("time")


def test_t9_the_new_code_offer_with_the_same_time_stays() -> None:
    same = LlmProposal(Proposal(local("2027-01-16", "20:00"), "den Zahnarzt"))
    assert llm_class(CODE, same) == "P"
    assert combine(CODE, same) == CODE


def test_t9_the_new_code_offer_stays_when_the_model_names_another_label() -> None:
    assert combine(CODE, LlmLabel("frage")) == CODE
    assert combine(CODE, LlmLabel("hilfe")) == CODE


def test_t9_the_new_code_offer_stays_when_the_model_gave_nothing_usable() -> None:
    assert combine(CODE, Ungrounded()) == CODE


def test_t9_the_whole_sentence_with_a_model_that_reads_another_time() -> None:
    sentence = "Erinnere mich morgen Abend um 8 Uhr an die Sitzung um 9 Uhr"
    code, cls, outcome = look(sentence, "um 9 Uhr", "die Sitzung")
    assert code == Offer(Proposal(local("2027-01-16", "20:00"), "die Sitzung um 9 Uhr"))
    assert cls == "T"
    assert outcome == Ask("time")


def test_t9_the_whole_sentence_with_a_label_keeps_the_code_offer() -> None:
    world = make_engine(ScriptedLlm(Reading("frage", "", "")), wall_start=NOW)
    assert understand(SENTENCE, NOW, world.engine).outcome == CODE


def test_t9_a_model_offer_where_the_code_has_no_reading_is_the_models() -> None:
    sentence = "Kannst du mich morgen Abend um 8 an den Zahnarzt erinnern?"
    assert by_code(sentence, NOW) == NoReminder()
    reading = Reading("erinnerung", "morgen Abend um 8", "den Zahnarzt")
    world = make_engine(ScriptedLlm(reading), wall_start=NOW)
    assert understand(sentence, NOW, world.engine).outcome == CODE


# ---- T8b: a default time (morgen früh 08:00, heute Abend 18:00) never comes from a piece the model cut out --------

DEFAULT_PIECE = [
    # (sentence, the bare default-clock phrase the model cut out)
    ("Erinnere mich morgen Abend um acht an die Tabletten", "morgen Abend"),
    ("Erinnere mich morgen früh um sieben an die Tabletten", "morgen früh"),
    ("Erinnere mich heute Abend gegen acht an die Tabletten", "heute Abend"),
    ("Erinnere mich heute Abend kurz nach sieben an die Tabletten", "heute Abend"),
    ("Erinnere mich heute Abend um acht Uhr an die Tabletten", "heute Abend"),
    ("Erinnere mich morgen früh Viertel vor acht an die Tabletten", "morgen früh"),
    ("Erinnere mich morgen früh um Viertel nach sechs an die Tabletten", "morgen früh"),
    ("Erinnere mich morgen Abend in zwei Stunden an die Tabletten", "morgen Abend"),
]


@pytest.mark.parametrize(("sentence", "piece"), DEFAULT_PIECE)
def test_t8b_a_default_time_never_comes_from_a_model_piece(sentence: str, piece: str) -> None:
    code, cls, outcome = look(sentence, piece, "die Tabletten")
    assert code == Ask("time")
    assert cls == "G"
    assert outcome == Ask("time")


def test_t8b_null_control_a_model_piece_with_its_own_time_is_still_a_proposal() -> None:
    sentence = "Erinnere mich morgen Abend um 8 an die Tabletten"
    code, cls, outcome = look(sentence, "morgen Abend um 8", "die Tabletten")
    assert code == Offer(Proposal(local("2027-01-16", "20:00"), "die Tabletten"))
    assert cls == "P"
    assert outcome == code


def test_t8b_null_control_the_code_reads_the_default_time_of_the_whole_sentence() -> None:
    sentence = "Erinnere mich morgen früh an den Müll"
    expected = Offer(Proposal(local("2027-01-16", "08:00"), "den Müll"))
    assert by_code(sentence, NOW) == expected
    assert look(sentence, "morgen früh", "den Müll")[2] == expected


# ---- H1: a cut next to any word of the time language is too short (halb, viertel, spelled numbers, units) ----------

H1_CUT = [
    # (sentence, the piece the model cut out)
    ("Erinnere mich um halb 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich um halb 3 Uhr an den Müll", "3 Uhr"),
    ("Erinnere mich um halb 1 Uhr an den Müll", "1 Uhr"),
    ("Erinnere mich um halb 5 Uhr an den Müll", "5 Uhr"),
    ("Erinnere mich um viertel nach 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich um dreiviertel 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich in einer Stunde um 8 Uhr an den Müll", "um 8 Uhr"),
    ("Erinnere mich morgen Abend um acht an den Müll", "morgen Abend"),
]


@pytest.mark.parametrize(("sentence", "piece"), H1_CUT)
def test_h1_a_cut_next_to_a_time_word_is_ungrounded_and_the_branch_asks(sentence: str, piece: str) -> None:
    code, cls, outcome = look(sentence, piece, "den Müll")
    assert code == Ask("time")
    assert cls == "G"
    assert outcome == Ask("time")


def test_h1_null_control_a_cut_next_to_um_and_uhr_only_is_a_proposal() -> None:
    sentence = "Erinnere mich um 8 Uhr an den Müll"
    expected = Offer(Proposal(local("2027-01-16", "08:00"), "den Müll"))
    for piece in ("um 8 Uhr", "8 Uhr"):  # `um` and `Uhr` are neutral: the same time, class P
        code, cls, outcome = look(sentence, piece, "den Müll")
        assert (code, cls, outcome) == (expected, "P", expected), piece


def test_h1_null_control_halb_read_by_the_code_is_an_offer() -> None:
    sentence = "Erinnere mich um halb 8 an den Müll"
    expected = Offer(Proposal(local("2027-01-16", "07:30"), "den Müll"))
    assert by_code(sentence, NOW) == expected


# ---- fix r4 B: one more halb row ---------------------------------------------------------------------------------


def test_r4_h1_halb_2_uhr_cut_2_uhr_asks() -> None:
    code, cls, outcome = look("Erinnere mich um halb 2 Uhr an den Müll", "2 Uhr", "den Müll")
    assert (code, cls, outcome) == (Ask("time"), "G", Ask("time"))


# ---- fix r4 C: witnesses (pin the current behaviour) -------------------------------------------------------------

WITNESS_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=TZ)  # a Thursday


def _final(sentence: str, when: str, text: str) -> object:
    return look(sentence, when, text, WITNESS_NOW)[2]


@pytest.mark.parametrize(
    ("sentence", "when", "text", "expected"),
    [
        (
            "Kannst du mich morgen um 8 Uhr an die zwei Termine erinnern?",
            "morgen um 8 Uhr",
            "die zwei Termine",
            NoReminder(),
        ),
        (
            "Erinnere mich heute um 18 Uhr: Tickets für zwei Personen",
            "heute um 18 Uhr",
            "Tickets für zwei Personen",
            Ask("time"),
        ),
        ("Kannst du mich um 17 Uhr an den Tag der Arbeit erinnern?", "um 17 Uhr", "den Tag der Arbeit", NoReminder()),
    ],
)
def test_r4_witness_r_1f_5_a_spelled_number_or_unit_word_near_a_cut_drops_the_reminder(
    sentence: str, when: str, text: str, expected: object
) -> None:
    """R-1f-5, safe direction: a model-only reminder with `zwei` or `Tag` near the time is dropped or asked."""
    assert _final(sentence, when, text) == expected


@pytest.mark.parametrize(
    ("sentence", "when", "clock"),
    [
        ("Erinnere mich in einer Woche um 8 Uhr an den Müll", "um 8 Uhr", "08:00"),
        ("Erinnere mich um 8 Uhr dreißig an den Müll", "um 8 Uhr", "08:00"),
        ("Erinnere mich kurz vor 8 Uhr an den Müll", "8 Uhr", "08:00"),
    ],
)
def test_r4_witness_r_1d2_17_known_bad_a_cut_next_to_a_word_outside_the_time_language_is_an_offer(
    sentence: str, when: str, clock: str
) -> None:
    """R-1d2-17, PERMANENT and pinned BAD: `Woche`, `dreißig`, `kurz vor` are no words of the grammar, so the cut is
    not short and the wrong time is offered. Protected only by the Offer text with day and time and the parent's `ja`.
    A fix flips this row and must update the residual."""
    out = _final(sentence, when, "den Müll")
    assert out == Offer(Proposal(local("2026-12-18", clock), "den Müll"))
