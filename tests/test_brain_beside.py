"""Part V4b: Claude names only a part of the time, and the parent's sentence says more (Security, second round).

moss never offers a day the sentence contradicts. What the code cannot work out leads to the question for the time."""

from datetime import datetime

import pytest
from llm_world import weigh

from moss.brain import Ask, Offer
from moss.parse import DAY_WORDS, holds_time, names_day, names_time, short_days
from moss.scheduler import TZ

NOW = datetime(2027, 1, 13, 10, 0, tzinfo=TZ)  # a Wednesday
TEXT = "die Wäsche"

BESIDE = [
    "übernächste Woche",
    "jeden Montag",
    "am dritten",
    "Ostern",
    "zum Sonntagsessen",
    "zur Kirmes",
    "Mo",
]


@pytest.mark.parametrize("beside", BESIDE)
@pytest.mark.parametrize("clock", ["8:30 Uhr"])
def test_a_word_of_time_before_the_piece_leads_to_the_question(beside: str, clock: str) -> None:
    sentence = f"Kannst du mich {beside} {clock} an {TEXT} erinnern?"
    assert weigh(sentence, clock, TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize(
    ("beside", "at_the_end"),
    [*((b, False) for b in BESIDE if b not in ("zur Kirmes", "Mo")), ("am dritten", True), ("Ostern", True)],
)
def test_a_word_of_time_after_the_piece_or_at_the_other_end_leads_to_the_question(
    beside: str, at_the_end: bool
) -> None:
    message = f"Kannst du mich um 8 Uhr {beside} an {TEXT} erinnern?"
    if at_the_end:  # farther away than `TIME_NEAR` words
        message = f"Es wäre {beside} schön, wenn du mich bitte noch an {TEXT} erinnern könntest, um 8 Uhr"
    assert weigh(message, "um 8 Uhr", TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize(
    "beside",
    [
        "Freitagabend",
        "am zwölften",
    ],
)
def test_the_text_does_not_hide_a_time(beside: str) -> None:
    text = f"{TEXT} {beside}"
    assert weigh(f"Kannst du mich um 8 Uhr an {text} erinnern?", "um 8 Uhr", text, NOW) == Ask("time", text)


@pytest.mark.parametrize(
    "piece",
    [
        "Montag um 9 Uhr",
    ],
)
@pytest.mark.parametrize("beside", ["übernächsten", "in zwei Wochen", "nächste Woche"])
def test_a_piece_with_its_day_is_too_short_beside_another_word_of_time(beside: str, piece: str) -> None:
    assert weigh(f"Kannst du mich {beside} {piece} an {TEXT} erinnern?", piece, TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize(
    "word",
    [
        "kurz vor",
    ],
)
def test_a_word_that_moves_the_clock_time_leads_to_the_question(word: str) -> None:
    assert weigh(f"Kannst du mich {word} 8 Uhr an {TEXT} erinnern?", "8 Uhr", TEXT, NOW) == Ask("time", TEXT)


# A second day in digits or as an abbreviation, however far away (Skeptic, m7).
@pytest.mark.parametrize(
    "rest",
    [
        *("am 20.",),
        *("Mo oder Mi",),
        *("den 20 wegen Oma",),
    ],
)
def test_a_second_day_anywhere_leads_to_the_question(rest: str) -> None:
    message = f"Kannst du mich um 18 Uhr an {TEXT} erinnern, das wäre wirklich sehr nett von dir, {rest}"
    assert weigh(message, "um 18 Uhr", TEXT, NOW) == Ask("time", TEXT)
    first = f"Es geht {rest}, das wäre wirklich sehr nett von dir, erinnerst du mich bitte an {TEXT} um 18 Uhr"
    assert weigh(first, "um 18 Uhr", TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize(
    "rest",
    [
        *(
            "wir sind 4 Personen",
            "So ist es besser",
        ),
    ],
)
def test_a_number_or_a_word_that_is_no_day_stays_an_offer(rest: str) -> None:
    message = f"Kannst du mich um 18 Uhr an {TEXT} erinnern, das wäre wirklich sehr nett von dir, {rest}"
    assert isinstance(weigh(message, "um 18 Uhr", TEXT, NOW), Offer)


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("Mo", ["Mo"]),
        ("bis SO", ["bis SO"]),
        ("den 5", ["den 5"]),
        ("20.1.", ["20.1."]),
        ("der 3. Oktober", []),
        ("4 Personen", []),
        ("den 3 kleinen Kindern", ["den 3"]),
        ("den 20. (Kuchen)", ["den 20"]),
        ("Sa oder Mo", ["Sa", "Mo"]),
        ("So", []),
        ("um 5", []),
        ("1.2", []),
    ],
)
def test_short_days(text: str, days: list[str]) -> None:
    assert [text[a:b] for a, b in short_days(text)] == days


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        *((t, True) for t in ("das Paket am 20.", "die Liste bis 5", "Mo", "das Turnen am So", "den 2. Schuh")),
        *((t, False) for t in ("die 20 Becher", "den Brief der 3. Klasse")),
    ],
)
def test_a_day_in_digits_or_as_an_abbreviation_counts_inside_the_text_too(text: str, asks: bool) -> None:
    message = f"Kannst du mich um 18 Uhr bitte bitte bitte bitte noch an {text} erinnern?"
    got = weigh(message, "um 18 Uhr", text, NOW)
    assert got == Ask("time", text.rstrip(".")) if asks else isinstance(got, Offer), got


# The other side: an ordinary sentence stays an offer.
@pytest.mark.parametrize(
    ("sentence", "when", "text"),
    [
        ("Kannst du mich um 18 Uhr an die Ostereier erinnern?", "um 18 Uhr", "die Ostereier"),
        (
            "Wir sind 4 Personen und haben viel zu tun, kannst du mich um 18 Uhr an die Wäsche erinnern?",
            "um 18 Uhr",
            TEXT,
        ),
        # a piece with its day: what is said far away is about something else
        (
            "Gestern war ich einkaufen und bin jetzt müde, kannst du mich am Freitag um 18 Uhr an die Wäsche erinnern?",
            "am Freitag um 18 Uhr",
            TEXT,
        ),
    ],
)
def test_an_ordinary_sentence_stays_an_offer(sentence: str, when: str, text: str) -> None:
    got = weigh(sentence, when, text, NOW)
    assert isinstance(got, Offer), got
    assert got.proposal.at.hour == 18 and got.proposal.text == text


def test_every_day_word_of_the_grammar_with_a_weekday_before_it_is_read_as_a_time() -> None:
    for part in ("früh", "abend", "abends", "nachmittag", "vormittag", "mittag", "nacht"):
        assert part in DAY_WORDS
        assert names_time(f"Dienstag{part}") and holds_time(f"DIENSTAG{part.upper()}")


def test_a_word_with_a_day_in_it_and_words_that_only_look_like_one() -> None:
    assert all(
        map(
            holds_time,
            ("Sonntagsessen", "Weihnachtsfeier", "Osterferien", "Silvesterfeier", "Julihitze", "Frühschicht"),
        )
    )
    assert not any(map(holds_time, ("Kloster", "Poster", "Vertrag", "Antrag", "Wäsche", "Mail", "Erste-Hilfe-Kasten")))


@pytest.mark.parametrize(
    ("piece", "expected"),
    [("abends um 8 Uhr", False), ("am 3. Mai um 8 Uhr", True)],
)
def test_names_day(piece: str, expected: bool) -> None:
    assert names_day(piece) is expected
