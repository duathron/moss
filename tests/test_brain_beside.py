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
    # a weekday with a part of the day, in any mix
    *(f"{day}{part}" for day in ("Montag", "Freitag", "Sonntag") for part in ("abend", "morgen", "nachmittag", "s")),
    # a week, a month, a stretch of days
    *("nächste Woche", "übernächste Woche", "am Wochenende", "nächsten Monat", "in zwei Wochen", "kommende Woche"),
    *("in den Ferien", "in den Osterferien", "nach dem Urlaub", "nächstes Jahr", "jeden Montag"),
    # a day by its number in words
    *("am ersten", "am dritten", "am siebten", "am zwölften", "am dreizehnten", "am einundzwanzigsten"),
    # feast days
    *("Ostern", "an Ostern", "Weihnachten", "an Heiligabend", "am Karfreitag", "am Ostermontag", "Silvester"),
    *("an Pfingsten", "zu Nikolaus", "am Feiertag", "an Fronleichnam"),
    # another word with a day in it
    *("zum Sonntagsessen", "am Monatsende", "zur Weihnachtsfeier"),
    # a noun nobody has accounted for, right before the time
    *("zur Kirmes", "beim Grillen", "Mo", "zu Papas Geburtstag"),
]


@pytest.mark.parametrize("beside", BESIDE)
@pytest.mark.parametrize("clock", ["um 8 Uhr", "8:30 Uhr"])
def test_a_word_of_time_before_the_piece_leads_to_the_question(beside: str, clock: str) -> None:
    sentence = f"Kannst du mich {beside} {clock} an {TEXT} erinnern?"
    assert weigh(sentence, clock, TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize("beside", [b for b in BESIDE if b not in ("zur Kirmes", "beim Grillen", "Mo")])
@pytest.mark.parametrize("at_the_end", [False, True])
def test_a_word_of_time_after_the_piece_or_at_the_other_end_leads_to_the_question(
    beside: str, at_the_end: bool
) -> None:
    message = f"Kannst du mich um 8 Uhr {beside} an {TEXT} erinnern?"
    if at_the_end:  # farther away than `TIME_NEAR` words
        message = f"Es wäre {beside} schön, wenn du mich bitte noch an {TEXT} erinnern könntest, um 8 Uhr"
    assert weigh(message, "um 8 Uhr", TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize("beside", ["Freitagabend", "nächste Woche", "am Wochenende", "am zwölften", "Ostern"])
def test_the_text_does_not_hide_a_time(beside: str) -> None:
    text = f"{TEXT} {beside}"
    assert weigh(f"Kannst du mich um 8 Uhr an {text} erinnern?", "um 8 Uhr", text, NOW) == Ask("time", text)


@pytest.mark.parametrize("piece", ["Montag um 9 Uhr", "am Montag um 9 Uhr"])
@pytest.mark.parametrize("beside", ["nächste Woche", "übernächsten", "jeden", "in zwei Wochen"])
def test_a_piece_with_its_day_is_too_short_beside_another_word_of_time(beside: str, piece: str) -> None:
    assert weigh(f"Kannst du mich {beside} {piece} an {TEXT} erinnern?", piece, TEXT, NOW) == Ask("time", TEXT)


@pytest.mark.parametrize("word", ["vor", "kurz vor", "nach", "gegen", "ab", "bis", "ungefähr"])
def test_a_word_that_moves_the_clock_time_leads_to_the_question(word: str) -> None:
    assert weigh(f"Kannst du mich {word} 8 Uhr an {TEXT} erinnern?", "8 Uhr", TEXT, NOW) == Ask("time", TEXT)


# A second day in digits or as an abbreviation, however far away (Skeptic, m7).
@pytest.mark.parametrize(
    "rest",
    [
        *("am 20.", "am 5", "bis zum 5.", "erst am 1.", "und zwar am 12.", "die ist vom 3.", "bis 24.12.", "Am 20."),
        *("Sa reicht", "erst Di", "Mo oder Mi", "Do", "Fr", "MO", "erst SA", "am So", "bis So.", "ab So"),
        *("ab 20.", "den 20.", "dem 20.", "der 20. passt", "den 20", "20.1.", "20.01. passt"),
        *(
            "den 3. Oktober",
            "der 3. Mai",
            "den 20. einen Kuchen backen",
            "den 20. passt es Oma",
            "am 20. Kuchen backen",
            "den 20. Danke",
            "den 20.\nLiebe Grüße",
            "den 20. LG Papa",
            "den 20. Oma anrufen",
            "den 20. Papa Bescheid geben",
            "Den 20. Danke",
            "ab 20. Danke",
            "den 20 wegen Oma",
            "den 20 einen Kuchen dazu",
            "den 20 bitte Oma",
            "der 20 wegen Oma",
            "dem 20. wegen Oma",
            "von den 3 kleinen Kindern",  # once too often, the price of the rows above
            "mit den 2. Schuhen",
        ),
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
        *("wir sind 4 Personen", "So ist es besser", "es sind noch 20", "am Regal liegen 3 Hemden"),
        *("mit den 3 Kindern", "der 2 Hunde wegen", "ab 5 Personen", "es war so", "So"),
        *("mit der 3. Klasse", "aus dem 1. Stock", "von den 3 Kindern", "der 3. Klasse wegen"),
    ],
)
def test_a_number_or_a_word_that_is_no_day_stays_an_offer(rest: str) -> None:
    message = f"Kannst du mich um 18 Uhr an {TEXT} erinnern, das wäre wirklich sehr nett von dir, {rest}"
    assert isinstance(weigh(message, "um 18 Uhr", TEXT, NOW), Offer)


@pytest.mark.parametrize(
    ("text", "days"),
    [
        *((day, [day]) for day in ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "MO", "DI", "MI", "DO", "FR", "SA")),
        *((f"{word} So", [f"{word} So"]) for word in ("am", "ab", "bis", "zum", "vom", "Am")),
        ("bis SO", ["bis SO"]),
        *((f"{w} 5", [f"{w} 5"]) for w in ("am", "zum", "vom", "bis", "ab", "den", "der", "dem", "Am")),
        *((d, [d]) for d in ("20.1.", "20.01.", "1.2.")),
        ("der 3. Oktober", []),  # the month counts by itself, see above
        *((t, []) for t in ("der 3. Klasse", "dem 1. Stock", "den 3 Kindern", "der 4 Bälle", "ab 5 Personen")),
        *((t, [t[:5]]) for t in ("den 3. Oktober", "den 2. Schuh", "den 3 kleinen Kindern", "der 4 neue Ball")),
        *((t, [t[:6]]) for t in ("den 20. Danke", "Den 20.\nDanke", "den 20 wegen Oma", "der 20 bitte Oma")),
        ("ab 20. Danke", ["ab 20"]),
        *((t, []) for t in ("der 20. Danke", "dem 20.\nDanke", "den 20 Danke")),  # what is left open
        *((t, [t[:6]]) for t in ("den 20. einen Kuchen", "den 20 passt Oma", "den 20 um 9", "den 20. (Kuchen)")),
        *((t, [t[:4]]) for t in ("am 3. Kuchen", "am 3 Kuchen")),
        ("vom 3 Personen", ["vom 3"]),  # these four always mean a day, as before
        ("Sa oder Mo", ["Sa", "Mo"]),
        *((t, []) for t in ("So", "so", "sa", "mo", "am so", "wie So", "Mond", "Dino")),
        *((t, []) for t in ("4 Personen", "den 3 Kindern", "der 2 Hunde", "ab 5 Personen", "den 12 Äpfeln")),
        *((t, []) for t in ("um 5", "den 5b", "1.2", "3.", "leiden 5", "Nummer 5")),
    ],
)
def test_short_days(text: str, days: list[str]) -> None:
    assert [text[a:b] for a, b in short_days(text)] == days


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        *((t, True) for t in ("das Paket am 20.", "den Brief vom 3.", "die Einladung zum 40.", "die Liste bis 5")),
        *((t, True) for t in ("Mo", "das Turnen Mi und Di", "das Turnen MO", "das Turnen am So", "den Zettel 20.1.")),
        *((t, False) for t in ("die 3 Hemden", "die 20 Becher", "die Liste für 4 Personen", "die Schuhe der 3 Kinder")),
        *((t, False) for t in ("den Brief der 3. Klasse", "das Bild von den 3 Kindern", "das Rad aus dem 1. Stock")),
        *((t, True) for t in ("den 2. Schuh", "das Bild von den 3 kleinen Kindern", "den Brief, den 20. Oma")),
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
        ("Kannst du mich um 18 Uhr an das Abendessen erinnern?", "um 18 Uhr", "das Abendessen"),
        ("Kannst du mich um 18 Uhr an den Elternabend erinnern?", "um 18 Uhr", "den Elternabend"),
        ("Kannst du mich um 18 Uhr an den Wocheneinkauf erinnern?", "um 18 Uhr", "den Wocheneinkauf"),
        ("Kannst du mich um 18 Uhr an die Ostereier erinnern?", "um 18 Uhr", "die Ostereier"),
        ("Kannst du mich um 18 Uhr an die nächste Rechnung erinnern?", "um 18 Uhr", "die nächste Rechnung"),
        ("Kannst du mich um 18 Uhr an den ersten Brief erinnern?", "um 18 Uhr", "den ersten Brief"),
        ("Kannst du mich bitte um 18 Uhr an die Wäsche erinnern?", "um 18 Uhr", "die Wäsche"),
        ("Sag mir um 18 Uhr Bescheid, dass die Wäsche fertig ist", "um 18 Uhr", "die Wäsche fertig ist"),
        ("Bitte um 18 Uhr an die Wäsche erinnern", "um 18 Uhr", "die Wäsche"),
        (
            "Wir sind 4 Personen und haben viel zu tun, kannst du mich um 18 Uhr an die Wäsche erinnern?",
            "um 18 Uhr",
            TEXT,
        ),
        ("Erinnerung um 18 Uhr: die Wäsche", "um 18 Uhr", "die Wäsche"),
        ("Bitte eine Erinnerung um 18 Uhr an die Wäsche", "um 18 Uhr", "die Wäsche"),
        ("Kannst du mich am 18:00 Uhr an die Wäsche erinnern?", "18:00 Uhr", TEXT),  # the number of the time itself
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
    [
        *((p, False) for p in ("um 8 Uhr", "8:30 Uhr", "um halb acht", "abends um 8 Uhr")),
        *(
            (p, True)
            for p in ("morgen um 8 Uhr", "Fr. 15.1. um 8 Uhr", "am 3. Mai um 8 Uhr", "in 2 Stunden", "Montag um 8")
        ),
    ],
)
def test_names_day(piece: str, expected: bool) -> None:
    assert names_day(piece) is expected
