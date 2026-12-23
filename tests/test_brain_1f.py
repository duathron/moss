"""Part 1f-a, row T8: the new time words next to a piece that was cut too short. Since part V4b on the filtered text.

`jetzt` is Fr 2027-01-15 10:00. Each sentence names the result of the code first, then what the code makes of the pieces
Claude names (`weigh`). Expected values are written here from the target table of the plan.
"""

from datetime import datetime

import pytest
from llm_world import weigh

from moss.brain import Ask, Offer, by_code
from moss.parse import DAY_WORDS, Proposal
from moss.scheduler import TZ

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)


def local(day: str, clock: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=TZ)


# ---- T8: a piece cut out of a longer time phrase is too short, the code answers --------------------------------------

CUT = [
    # (sentence, the piece the model cut out, the code result)
    (
        "Erinnere mich abends um 8 Uhr an die Brotdosen",
        "um 8 Uhr",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Brotdosen")),
    ),
    (
        "Erinnere mich heute Abend um 8 an die Brotdosen",
        "um 8",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Brotdosen")),
    ),
    (
        "Erinnere mich morgen früh um 7 Uhr an den Kuchen",
        "um 7 Uhr",
        Offer(Proposal(local("2027-01-16", "07:00"), "den Kuchen")),
    ),
    (
        "Erinnere mich um 8 Uhr abends an die Brotdosen",
        "um 8 Uhr",
        Offer(Proposal(local("2027-01-15", "20:00"), "die Brotdosen")),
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
def test_t8_the_cut_piece_leads_to_the_question(sentence: str, piece: str, code_result: object) -> None:
    assert by_code(sentence, NOW) == code_result
    assert weigh(sentence, piece, "irgendetwas", NOW) == Ask("time")


@pytest.mark.parametrize(
    ("sentence", "piece", "day"),
    [
        ("Erinnere mich abends um 8 Uhr an die Brotdosen", "abends um 8 Uhr", "2027-01-15"),
        ("Erinnere mich morgen Abend um 8 an die Brotdosen", "morgen Abend um 8", "2027-01-16"),
        ("Kannst du mich morgen Abend um 8 an die Brotdosen erinnern?", "morgen Abend um 8", "2027-01-16"),
    ],
)
def test_t8_a_whole_phrase_is_an_offer(sentence: str, piece: str, day: str) -> None:
    assert weigh(sentence, piece, "die Brotdosen", NOW) == Offer(Proposal(local(day, "20:00"), "die Brotdosen"))


def test_t8_every_new_word_next_to_a_time_makes_it_short() -> None:
    new = {"früh", "frueh", "morgens", "abend", "abends", "nachmittag", "nachmittags", "gestern", "vorgestern"}
    new |= {"januar", "dezember", "jan", "dez", "sept", "mär", "maerz", "nacht", "nachts", "mittags", "vormittags"}
    assert new <= DAY_WORDS
    for word in sorted(new):
        sentence = f"Erinnere mich {word.capitalize()} um 15 Uhr an den Kuchen"
        assert weigh(sentence, "um 15 Uhr", "den Kuchen", NOW) == Ask("time", "den Kuchen"), word


def test_t8_the_old_day_words_are_still_there() -> None:
    old = {"heute", "morgen", "übermorgen", "uebermorgen", "montag", "dienstag", "mittwoch", "donnerstag"}
    old |= {"freitag", "samstag", "sonntag"}
    assert old <= DAY_WORDS


# ---- T8b: a default time (morgen früh 08:00, heute Abend 18:00) never comes from a piece the model cut out -----------

DEFAULT_PIECE = [
    # (sentence, the bare default-clock phrase the model cut out)
    ("Erinnere mich morgen Abend um acht an die Brotdosen", "morgen Abend"),
    ("Erinnere mich morgen früh um sieben an die Brotdosen", "morgen früh"),
    ("Erinnere mich heute Abend gegen acht an die Brotdosen", "heute Abend"),
    ("Erinnere mich heute Abend kurz nach sieben an die Brotdosen", "heute Abend"),
    ("Erinnere mich heute Abend um acht Uhr an die Brotdosen", "heute Abend"),
    ("Erinnere mich morgen früh Viertel vor acht an die Brotdosen", "morgen früh"),
    ("Erinnere mich morgen früh um Viertel nach sechs an die Brotdosen", "morgen früh"),
    ("Erinnere mich morgen Abend in zwei Stunden an die Brotdosen", "morgen Abend"),
]


@pytest.mark.parametrize(("sentence", "piece"), DEFAULT_PIECE)
def test_t8b_a_default_time_never_comes_from_a_model_piece(sentence: str, piece: str) -> None:
    assert by_code(sentence, NOW) == Ask("time")
    assert weigh(sentence, piece, "die Brotdosen", NOW) == Ask("time", "die Brotdosen")


def test_t8b_the_bare_phrase_alone_has_no_time_for_claude_but_the_code_reads_its_default() -> None:
    sentence = "Erinnere mich morgen früh an den Müll"
    assert by_code(sentence, NOW) == Offer(Proposal(local("2027-01-16", "08:00"), "den Müll"))
    assert weigh(sentence, "morgen früh", "den Müll", NOW) == Ask("time", "den Müll")


# ---- H1: a cut next to any word of the time language is too short (halb, viertel, spelled numbers, units) ------------

H1_CUT = [
    # (sentence, the piece the model cut out)
    ("Erinnere mich um halb 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich um halb 3 Uhr an den Müll", "3 Uhr"),
    ("Erinnere mich um halb 1 Uhr an den Müll", "1 Uhr"),
    ("Erinnere mich um halb 5 Uhr an den Müll", "5 Uhr"),
    ("Erinnere mich um halb 2 Uhr an den Müll", "2 Uhr"),
    ("Erinnere mich um viertel nach 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich um dreiviertel 8 Uhr an den Müll", "8 Uhr"),
    ("Erinnere mich in einer Stunde um 8 Uhr an den Müll", "um 8 Uhr"),
    ("Erinnere mich morgen Abend um acht an den Müll", "morgen Abend"),
]


@pytest.mark.parametrize(("sentence", "piece"), H1_CUT)
def test_h1_a_cut_next_to_a_time_word_leads_to_the_question(sentence: str, piece: str) -> None:
    assert by_code(sentence, NOW) == Ask("time")
    assert weigh(sentence, piece, "den Müll", NOW) == Ask("time", "den Müll")


@pytest.mark.parametrize("piece", ["um 8 Uhr", "8 Uhr"])  # `um` and `Uhr` are neutral: the same time
def test_h1_null_control_a_cut_next_to_um_and_uhr_only_is_an_offer(piece: str) -> None:
    got = weigh("Erinnere mich um 8 Uhr an den Müll", piece, "den Müll", NOW)
    assert got == Offer(Proposal(local("2027-01-16", "08:00"), "den Müll"))


def test_h1_null_control_halb_read_by_the_code_is_an_offer() -> None:
    sentence = "Erinnere mich um halb 8 an den Müll"
    expected = Offer(Proposal(local("2027-01-16", "07:30"), "den Müll"))
    assert by_code(sentence, NOW) == expected


# ---- fix r4 C: witnesses (pin the current behaviour) -----------------------------------------------------------------

WITNESS_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=TZ)  # a Thursday


@pytest.mark.parametrize(
    ("sentence", "when", "text"),
    [
        ("Kannst du mich morgen um 8 Uhr an die zwei Termine erinnern?", "morgen um 8 Uhr", "die zwei Termine"),
        ("Erinnere mich heute um 18 Uhr: Karten für zwei Personen", "heute um 18 Uhr", "Karten für zwei Personen"),
        ("Kannst du mich um 17 Uhr an den Tag der Arbeit erinnern?", "um 17 Uhr", "den Tag der Arbeit"),
    ],
)
def test_r4_witness_r_1f_5_a_spelled_number_or_unit_word_near_a_whole_time_leads_to_the_question(
    sentence: str, when: str, text: str
) -> None:
    """R-1f-5, safe direction: with `zwei` or `Tag` near the time moss asks for the time although it is there."""
    assert weigh(sentence, when, text, WITNESS_NOW) == Ask("time", text)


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
    assert weigh(sentence, when, "den Müll", WITNESS_NOW) == Offer(Proposal(local("2026-12-18", clock), "den Müll"))
