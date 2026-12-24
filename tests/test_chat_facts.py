"""Part V9, task 2: reading the answers and sentences about the family (rows F2, F10 to F14, F17, F24, F28, F34)."""

import ast
import dataclasses
import inspect
import itertools
import re
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date, time, timedelta
from functools import cache, partial
from itertools import pairwise
from pathlib import Path
from time import process_time
from typing import Any, Literal, get_args
from zlib import crc32

import pytest
from confirm_world import M1, NOW, World
from memory_world import TODAY, add, set_status

from moss import chat_facts, chat_plans, cli_text, confirm, memory, privacy
from moss.chat_facts import (
    Detail,
    ForgetWish,
    Found,
    Hint,
    Knows,
    answer_to,
    command,
    describe,
    forget_wish,
    is_command,
    is_health_entry,
    knows,
    sentence,
)
from moss.memory import Fact, Rhythm, Stock
from moss.store import Topic
from moss.words import WordListError

TOPICS: tuple[Topic, ...] = get_args(Topic.__value__)
NAME_TOPICS: tuple[Topic, ...] = ("self", "partner", "children", "institutions", "animals", "address")


def got(reading: object) -> list[object]:
    """What was understood; a hint or nothing is a failure that shows the hint."""
    assert isinstance(reading, Found), getattr(reading, "text", reading)
    return list(reading.contents)


def names(reading: object) -> list[str]:
    return [c.name for c in got(reading) if isinstance(c, Fact)]


def hint(reading: object) -> str:
    assert isinstance(reading, Hint), reading if not isinstance(reading, Found) else names(reading)
    return reading.text


def rhythm(text: str, today: date = TODAY) -> Rhythm:
    (content,) = got(sentence(text, today))
    assert isinstance(content, Rhythm)
    return content


def stock(text: str) -> Stock:
    (content,) = got(sentence(text, TODAY))
    assert isinstance(content, Stock)
    return content


# ---- F2: the address ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Lange Reihe 12, 12345 Musterstadt",
        "Lange Reihe 12\n12345 Musterstadt",
        "Lange Reihe 12, 12345 Musterstadt?",
        "Lange Reihe 12a 12345 Musterstadt",
        "Lange Reihe 12-14, D-12345 Musterstadt.",
        "Lange Reihe, Musterstadt",
        "lange reihe 12, musterstadt",
        "Lange Reihe 12 in Musterstadt",
        "12345 Musterstadt, Lange Reihe 12",
        "Lange Reihe 12\n12345 Musterstadt\nDeutschland",
        "Wir wohnen Lange Reihe 12, 12345 Musterstadt",
        "Wir wohnen in Musterstadt, Lange Reihe 12",
        "Lange Reihe 12 Musterstadt",
        "Straße: Lange Reihe\nOrt: Musterstadt",
    ],
)
def test_f2_street_and_town_are_two_entries_without_numbers(text: str) -> None:
    assert got(answer_to("address", text, TODAY)) == [Fact("place", "Lange Reihe"), Fact("place", "Musterstadt")]
    if text.startswith("Wir wohnen L"):
        assert isinstance(sentence(text, TODAY), Found)


def test_f2_names_of_streets_that_are_not_simple() -> None:
    assert names(answer_to("address", "Straße des 17. Juni 135, 12345 Musterstadt", TODAY))[0] == "Straße des 17. Juni"
    assert names(answer_to("address", "Im Winkel 3, Musterstadt an der Lahn", TODAY)) == [
        "Im Winkel",
        "Musterstadt an der Lahn",
    ]


@pytest.mark.parametrize(
    "text",
    ["Lange Reihe", "Lange Reihe 12", "Musterstadt", "12345 Musterstadt", "sind gerade umgezogen", "Was meinst du?"]
    + [
        "ach egal",
        "👍",
        "Danke",
        "nein",
        "ja",
        "12, 14",
        "Lange Reihe 12, 2. Stock, Musterstadt",
        "keine Ahnung, sorry",
    ],
)
def test_f2_half_an_address_gets_the_example(text: str) -> None:
    assert hint(answer_to("address", text, TODAY)) == cli_text.ANSWER_HINTS["address"]


# ---- F10: birthdays ----------------------------------------------------------------------------------------------

BAD_BIRTHDAYS = ["5.1.", "5. Januar", "5.1.27", "5.1.22", "16.01.2027", "30.02.2022", "5 Jahre", "2022", "5.1.1822"]
GOOD_BIRTHDAYS = ["5. Januar 2022", "5.1.2022", "05.01.2022", "5. 1. 2022", "5. Jan. 2022", "05.01.2022."]


@pytest.mark.parametrize("day", BAD_BIRTHDAYS)
def test_f10_a_birthday_that_cannot_be_stored_gets_the_example(day: str) -> None:
    assert hint(answer_to("children", f"Mia {day}", TODAY)) == cli_text.ANSWER_HINTS["birthday"]
    assert hint(answer_to("birthday", day, TODAY)) == cli_text.ANSWER_HINTS["birthday"]
    assert hint(sentence(f"Erna ist unsere Oma, geboren am {day}", TODAY)) == cli_text.BIRTHDAY_HINT


@pytest.mark.parametrize("day", GOOD_BIRTHDAYS)
def test_f10_a_birthday(day: str) -> None:
    born = date(2022, 1, 5)
    assert got(answer_to("children", f"Mia {day}", TODAY)) == [Fact("person", "Mia", role="child", born_on=born)]
    assert got(answer_to("birthday", day, TODAY)) == [Detail(born_on=born)]
    assert got(sentence(f"Mia ist unser Kind, geboren am {day}", TODAY)) == [
        Fact("person", "Mia", role="child", born_on=born)
    ]


def test_f10_today_is_a_birthday_and_tomorrow_is_not() -> None:
    assert got(answer_to("birthday", f"{TODAY:%d.%m.%Y}", TODAY)) == [Detail(born_on=TODAY)]
    assert isinstance(answer_to("birthday", f"{TODAY + timedelta(1):%d.%m.%Y}", TODAY), Hint)


# ---- F11: several names ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Filou und Minka",
        "Filou\nMinka",
        "Filou\n\nMinka\n",
        "zwei Katzen, Filou und Minka",
        "Wir haben zwei Katzen: Filou und Minka",
        "filou und minka",
        "Filou, Minka",
        "Filou & Minka!",
        "Filou und Minka?",
        "Kater Filou und Katze Minka",
        "ein Kater, Filou, und eine Katze, Minka",
        "Filou, Minka und Filou",
        "Sie heißen Filou und Minka",
        "Hund: Filou, Katze: Minka",
        "Filou (Hund), Minka (Katze)",
        "Filou der Kater und Minka",
    ],
)
def test_f11_every_name_is_an_entry_of_its_own(text: str) -> None:
    assert got(answer_to("animals", text, TODAY)) == [Fact("animal", "Filou"), Fact("animal", "Minka")]


@pytest.mark.parametrize(
    "text",
    [
        "Mia 5.1.2022 und Ben 12.8.2024",
        "Mia 5.1.2022\nBen 12.8.2024",
        "Mia, 5.1.2022, Ben, 12.8.2024",
        "Mia (5.1.2022), Ben (12.8.2024)",
        "Mia, geboren am 5. Januar 2022, und Ben, geb. 12.08.2024",
        "zwei Kinder: Mia 5.1.2022, Ben 12.8.2024",
        "Unsere Kinder heißen Mia 5.1.2022 und Ben 12.8.2024",
    ],
)
def test_f11_every_child_keeps_its_own_birthday(text: str) -> None:
    assert got(answer_to("children", text, TODAY)) == [
        Fact("person", "Mia", role="child", born_on=date(2022, 1, 5)),
        Fact("person", "Ben", role="child", born_on=date(2024, 8, 12)),
    ]


def test_f11_a_child_without_a_birthday_and_a_day_without_a_child() -> None:
    assert got(answer_to("children", "Mia und Ben 12.8.2024", TODAY)) == [
        Fact("person", "Mia", role="child"),
        Fact("person", "Ben", role="child", born_on=date(2024, 8, 12)),
    ]
    assert isinstance(answer_to("children", "5.1.2022", TODAY), Hint)
    assert isinstance(answer_to("children", "Mia und unsere Katze Minka", TODAY), Hint)
    assert isinstance(answer_to("children", "Mia 5.1.2022 6.1.2022", TODAY), Hint)


def test_f11_one_name_that_does_not_fit_saves_none() -> None:
    assert isinstance(answer_to("animals", "Filou und noch einer", TODAY), Hint)
    assert "Genau" in hint(answer_to("animals", "Filou, Genau", TODAY))


def test_f11_the_two_parents_are_one_name_each() -> None:
    for topic in ("self", "partner"):
        assert got(answer_to(topic, "Anna Muster", TODAY)) == [Fact("person", "Anna Muster", role="parent")]
        assert isinstance(answer_to(topic, "Anna und Jonas", TODAY), Hint)
    assert names(answer_to("self", "Ich heiße Anna von der Muster", TODAY)) == ["Anna von der Muster"]
    assert names(answer_to("self", "anna muster", TODAY)) == ["Anna Muster"]
    assert names(answer_to("partner", "mein Mann heißt Jonas", TODAY)) == ["Jonas"]


def test_f11_kita_and_school() -> None:
    for text in ("Kita Sonnenschein, Grundschule Musterstadt", "Kita Sonnenschein und die Grundschule Musterstadt"):
        assert names(answer_to("institutions", text, TODAY)) == ["Kita Sonnenschein", "Grundschule Musterstadt"]
    assert names(answer_to("institutions", "Kita Sonne, Mond und Sterne", TODAY)) == ["Kita Sonne, Mond und Sterne"]
    assert names(answer_to("institutions", "Sonnenschein", TODAY)) == ["Sonnenschein"]
    assert isinstance(answer_to("institutions", "Kita", TODAY), Hint)
    assert isinstance(answer_to("institutions", "Mia: Kita Sonnenschein", TODAY), Hint)
    assert isinstance(answer_to("institutions", "Mia geht noch in keine Kita", TODAY), Hint)


@pytest.mark.parametrize(
    "text", ["keine", "Keine.", "keins", "keiner", "Nein, keine", "keine Haustiere", "Wir haben keine", "noch keine"]
)
def test_none_is_an_answer_of_its_own(text: str) -> None:
    assert answer_to("animals", text, TODAY) == "none"
    assert isinstance(answer_to("self", text, TODAY), Hint)
    assert isinstance(answer_to("address", text, TODAY), Hint)


@pytest.mark.parametrize("topic", TOPICS)
@pytest.mark.parametrize("text", ["ja", "nein", "Nein.", "", " \n ", "?", "👍", "Was meinst du?", "ach egal"])
def test_no_answer_can_be_given_with_yes_or_no(topic: Topic, text: str) -> None:
    assert isinstance(answer_to(topic, text, TODAY), Hint)


def test_the_other_answers() -> None:
    assert got(answer_to("shoe", "27", TODAY)) == [Detail(shoe_size=27, measured_on=TODAY)]
    assert got(answer_to("shoe", "Größe 27", TODAY)) == [Detail(shoe_size=27, measured_on=TODAY)]
    for text in ("Fuß 168 mm", "168 mm", "16,8 cm"):
        assert got(answer_to("shoe", text, TODAY)) == [Detail(foot_length_mm=168, measured_on=TODAY)]
    for text in ("27,5", "9", "61", "Fuß 40 mm", "Fuß 401 mm", "groß"):
        assert isinstance(answer_to("shoe", text, TODAY), Hint)
    assert got(answer_to("food", "40 Dosen, 2 am Tag", TODAY)) == [Stock("Futter (Dosen)", 4000, TODAY, 200, 3, 3)]
    assert isinstance(answer_to("food", "40 Dosen", TODAY), Hint)
    erna = Fact("person", "Erna", ("Oma Erna",), "relative", date(1955, 2, 13))
    for text in ("Oma Erna 13.2.1955", "„Erna“, Oma, 13.02.1955", "Erna ist unsere Oma, geboren am 13.2.1955"):
        assert got(answer_to("relatives", text, TODAY)) == [erna]
    assert isinstance(answer_to("relatives", "Oma Erna", TODAY), Hint)
    assert got(answer_to("circumstances", "Oma Erna springt ein", TODAY)) == [
        Fact("circumstance", "Oma Erna springt ein")
    ]


# ---- F12: the rhythm ---------------------------------------------------------------------------------------------

WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
FRIDAY = TODAY


@pytest.mark.parametrize("number", range(7))
def test_f12_every_weekday(number: int) -> None:
    day = WEEKDAYS[number]
    first = FRIDAY + timedelta((number - 4 - 1) % 7 + 1)
    want = Rhythm("Papiermüll", first, 1, "week", 1, time(19, 0))
    for text in (f"Papiermüll jeden {day}", f"Papiermüll {day.lower()}s", f"Jeden {day} Papiermüll"):
        assert got(sentence(text, FRIDAY)) == [want]
    for text in (day, f"{day.lower()}s", f"am {day}", f"immer {day.lower()}s", f"jeden {day}", f"jede Woche {day}"):
        assert got(answer_to("paper", text, FRIDAY)) == [want]
    shown = describe(want, health=False, today=FRIDAY)
    assert shown == (
        f"„Papiermüll“, jeden {day}, zuerst am {first:%d.%m.%Y}. Ich melde mich am {WEEKDAYS[number - 1]} um 19:00 Uhr."
    )


@pytest.mark.parametrize(
    ("text", "want", "shown"),
    [
        (
            "Papiermüll alle 2 Wochen mittwochs",
            Rhythm("Papiermüll", date(2027, 1, 20), 2, "week", 1, time(19, 0)),
            "„Papiermüll“, alle 2 Wochen mittwochs, zuerst am 20.01.2027. Ich melde mich am Dienstag um 19:00 Uhr.",
        ),
        (
            "Papiermüll jeden zweiten Mittwoch ab 27.1.",
            Rhythm("Papiermüll", date(2027, 1, 27), 2, "week", 1, time(19, 0)),
            "„Papiermüll“, alle 2 Wochen mittwochs, zuerst am 27.01.2027. Ich melde mich am Dienstag um 19:00 Uhr.",
        ),
        (
            "Papiermüll alle 14 Tage ab 27.01.2027, Meldung um 18:30",
            Rhythm("Papiermüll", date(2027, 1, 27), 2, "week", 1, time(18, 30)),
            "„Papiermüll“, alle 2 Wochen mittwochs, zuerst am 27.01.2027. Ich melde mich am Dienstag um 18:30 Uhr.",
        ),
        (
            "Zahnarzt alle 6 Monate ab 01.03.2027",
            Rhythm("Zahnarzt", date(2027, 3, 1), 6, "month", 14, None),
            "„Zahnarzt“, alle 6 Monate, zuerst am 01.03.2027. Es steht 14 Tage vorher im Briefing.",
        ),
        (
            "Miete jeden Monat am 31.",
            Rhythm("Miete", date(2027, 1, 31), 1, "month", 14, None),
            "„Miete“, jeden Monat am 31. (in kürzeren Monaten am letzten Tag), zuerst am 31.01.2027. "
            "Es steht 14 Tage vorher im Briefing.",
        ),
        (
            "Taschengeld am 1. jeden Monats, Meldung um 8 Uhr",
            Rhythm("Taschengeld", date(2027, 2, 1), 1, "month", 14, time(8, 0)),
            "„Taschengeld“, jeden Monat am 1., zuerst am 01.02.2027. Ich melde mich 14 Tage vorher um 08:00 Uhr.",
        ),
        (
            "Der Papiermüll wird jeden Mittwoch abgeholt",
            Rhythm("Papiermüll", date(2027, 1, 20), 1, "week", 1, time(19, 0)),
            "„Papiermüll“, jeden Mittwoch, zuerst am 20.01.2027. Ich melde mich am Dienstag um 19:00 Uhr.",
        ),
        (
            "Schwimmen jeden Mittwoch um 16 Uhr",
            Rhythm("Schwimmen um 16 Uhr", date(2027, 1, 20), 1, "week", 1, time(19, 0)),
            "„Schwimmen um 16 Uhr“, jeden Mittwoch, zuerst am 20.01.2027. Ich melde mich am Dienstag um 19:00 Uhr.",
        ),
    ],
)
def test_f12_the_question_says_exactly_what_is_stored(tmp_path: Path, text: str, want: Rhythm, shown: str) -> None:
    assert rhythm(text) == want
    w = World(tmp_path)
    stored = memory.entry(w.conn, M1, add(w.conn, rhythm(text)))
    w.close()
    assert stored is not None and stored.content == want
    assert describe(stored.content, health=False, today=TODAY) == shown


@pytest.mark.parametrize(
    ("lead", "clock", "report"),
    [
        (1, None, "Es steht 1 Tag vorher im Briefing."),
        (2, None, "Es steht 2 Tage vorher im Briefing."),
        (1, time(19), "Ich melde mich am Dienstag um 19:00 Uhr."),
        (7, time(19), "Ich melde mich 7 Tage vorher um 19:00 Uhr."),
    ],
)
def test_f12_one_day_is_no_plural(lead: int, clock: time | None, report: str) -> None:
    shown = describe(Rhythm("Papiertonne", date(2027, 1, 20), 1, "week", lead, clock), health=False, today=TODAY)
    assert shown.endswith(f"zuerst am 20.01.2027. {report}")


def test_f12_a_month_that_has_no_31st() -> None:
    assert rhythm("Miete jeden Monat am 31.", date(2027, 2, 1)).first_on == date(2027, 3, 31)
    assert rhythm("Miete jeden Monat am 15.").first_on == date(2027, 2, 15)  # never today


def test_f12_what_moss_must_not_assume_is_asked_for_with_what_it_understood() -> None:
    assert "Papiermüll alle 2 Wochen mittwochs" in hint(sentence("Papiermüll alle 2 Wochen", TODAY))
    assert "Filter wechseln alle 6 Monate ab 01.02.2027" in hint(sentence("Filter wechseln alle 6 Monate", TODAY))
    assert hint(answer_to("paper", "alle 2 Wochen", TODAY)) == cli_text.ANSWER_HINTS["paper"]


@pytest.mark.parametrize(
    "text",
    [
        "Zahnarzt halbjährlich ab März",
        "Papiermüll jeden Mittwoch und Samstag",
        "Papiermüll jeden zweiten Mittwoch im Monat",
        "Papiermüll alle 10 Tage",
    ]
    + ["Papiermüll jeden ersten Mittwoch im Monat", "Papiermüll jeden Mittwoch ab 1.1.2026", "Papiermüll jeden"]
    + ["Papiermüll jeden Mittwoch ab 30.02.2027", "Papiermüll jeden Mittwoch, Meldung um 25 Uhr", "Vitamine täglich"]
    + ["Papiermüll alle 0 Wochen mittwochs", "Miete jeden Monat am 32.", "Papiermüll jeden Mittwoch, Meldung abends"],
)
def test_f12_a_rhythm_that_cannot_be_stored_gets_an_example(text: str) -> None:
    hint(sentence(text, TODAY))


# ---- F13: the quiet hours ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("clock", "fine"), [("22:59", True), ("23:00", False), ("05:59", False), ("06:00", True)])
def test_f13_no_report_in_the_quiet_hours(clock: str, fine: bool) -> None:
    read = sentence(f"Papiermüll jeden Mittwoch, Meldung um {clock}", TODAY)
    if fine:
        (content,) = got(read)
        assert isinstance(content, Rhythm) and content.at == time.fromisoformat(clock)
    else:
        assert hint(read) == (
            "Von 23 bis 6 Uhr melde ich mich nie. Nenn mir bitte eine andere Zeit, zum Beispiel: "
            "Papiermüll jeden Mittwoch, Meldung um 19 Uhr"
        )


def test_f13_the_suggestion_can_be_sent_as_it_is() -> None:
    for text in ("Zahnarzt alle 6 Monate ab 01.03.2027, Meldung um 5:30", "Miete jeden Monat am 3., Meldung um 0 Uhr"):
        suggestion = hint(sentence(text, TODAY)).split("zum Beispiel: ")[1]
        plain = sentence(text.split(", Meldung")[0], TODAY)
        want, read = got(plain)[0], rhythm(suggestion)
        assert isinstance(want, Rhythm)
        assert (read.first_on, read.every, read.unit, read.at) == (want.first_on, want.every, want.unit, time(19, 0))


# ---- F14: health -------------------------------------------------------------------------------------------------


def health_words(text: str) -> bool:
    """Stands in for `privacy.is_health`, which is not on `main` yet: one of its rules needs more than the title."""
    low = text.casefold()
    return any(w in low for w in ("wurmkur", "allergie", "u9")) or ("zahnarzt" in low and "monate" in low)


@pytest.mark.parametrize(
    ("text", "health"),
    [
        ("Zahnarzt alle 6 Monate ab 01.03.2027", True),
        ("U9 Termin alle 12 Monate ab 01.03.2027", True),
        ("Wurmkur: 6 Tabletten, 1 am Tag", True),
        ("Merke dir: Mia hat eine Nussallergie", True),
        ("Unser Kinderarzt heißt Dr. Fuchs", True),
        ("Papiermüll jeden Mittwoch", False),
        ("Unsere Kita heißt Sonnenschein", False),
        ("Katzenfutter: 40 Dosen, 2 am Tag", False),
    ],
)
def test_f14_health_is_seen_in_the_entry_and_in_the_sentence(text: str, health: bool) -> None:
    (content,) = got(sentence(text, TODAY))
    assert isinstance(content, Fact | Rhythm | Stock)
    assert is_health_entry(content, text, health_words) is health


def test_f14_every_text_of_the_entry_is_asked_about() -> None:
    asked: list[str] = []

    def note(text: str) -> bool:
        asked.append(text)
        return False

    assert not is_health_entry(Fact("person", "Erna", ("Oma Erna", "Nana"), "relative"), "Satz", note)
    assert asked == ["Satz", "Erna", "Oma Erna", "Nana"]
    assert is_health_entry(
        Rhythm("U9", TODAY, 1, "month", 14, None), "mittwochs", health_words
    )  # not only the sentence


def test_f14_a_replacement_keeps_the_flag(tmp_path: Path) -> None:
    w = World(tmp_path)
    old = add(w.conn, rhythm("Zahnarzt alle 6 Monate ab 01.03.2027"), health=True)
    set_status(w.conn, old, "active")
    new = memory.propose_change(w.conn, M1, old, rhythm("Zahnarzt alle 5 Monate ab 01.03.2027"), health=False, now=NOW)
    entry = memory.entry(w.conn, M1, new)
    w.close()
    assert entry is not None and entry.health
    assert "nie an Claude" in describe(entry.content, health=entry.health, today=TODAY)
    assert "nie an Claude" not in describe(entry.content, health=False, today=TODAY)


# ---- F17: long texts and invisible signs -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ("X" + "x" * 99, "X" + "x" * 99),
        ("X" + "x" * 100, None),
        ("Filou 🐱", "Filou"),
        ("🐱", None),
        ("Filou\n", "Filou"),
        ("„Filou“", "Filou"),
        ('"Filou"', "Filou"),
        ("Fil\u200bou", None),  # may be one name or two: moss does not guess
        ("Filou\u202e", "Filou"),
        ("O’Malley", "O'Malley"),
        ("Zoe\u0308", "Zoë"),
        ("Karl-Heinz", "Karl-Heinz"),
        ("فيلو", None),
        ("Filou\x00", "Filou"),
        ("Filou2", None),
    ],
)
def test_f17_what_is_shown_is_what_is_stored(tmp_path: Path, typed: str, name: str | None) -> None:
    readings = [answer_to("animals", typed, TODAY), sentence(f"Unser Tier heißt {typed}", TODAY)]
    w = World(tmp_path)
    for read in readings:
        if name is None:
            assert isinstance(read, Hint)
            continue
        (content,) = got(read)
        stored = memory.entry(w.conn, M1, add(w.conn, content))
        assert stored is not None and stored.content == content == Fact("animal", name)
        assert describe(stored.content, health=False, today=TODAY) == f"„{name}“ ist ein Tier von euch."
    w.close()


@pytest.mark.parametrize(
    ("typed", "stored"),
    [("x" * 200, True), ("x" * 201, False), ("Oma kommt „oft“\nam Freitag", True), ("🎉", False), ("", False)],
)
def test_f17_a_circumstance(tmp_path: Path, typed: str, stored: bool) -> None:
    read = sentence(f"Merke dir: {typed}", TODAY)
    if not stored:
        assert isinstance(read, Hint)
        return
    (content,) = got(read)
    w = World(tmp_path)
    entry = memory.entry(w.conn, M1, add(w.conn, content))
    w.close()
    assert entry is not None and entry.content == content


def test_f17_nothing_a_parent_can_type_makes_it_fall_over() -> None:
    pieces = ["Unser Tier heißt", "ist unser Hund", "jeden", "alle 99", "Monate", "ab 31.12.9999", "Merke dir:", "\n"]
    pieces += [
        "Katzenfutter:",
        "99999 Dosen",
        "0 am Tag",
        "Meldung um",
        "99:99",
        "👍",
        "\x00",
        "„",
        "Vergiss",
        "²",
        "١",
    ]
    pieces += [
        "Mia hat Schuhgröße",
        "geboren am",
        "31.04.2020",
        "Wir wohnen in",
        "12345",
        ",",
        ".",
        "-",
        "Was weißt du",
    ]
    for one in pieces:
        for two in pieces:
            for three in ("", "Mittwoch", "²", "9999999999999999999999"):
                text = f"{one} {two} {three}"
                for day in (TODAY, date(9999, 12, 31), date(1, 1, 1)):
                    sentence(text, day)
                is_command(text)
                for topic in TOPICS:
                    answer_to(topic, text, TODAY)


# ---- the stock ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Katzenfutter: 40 Dosen, 2 am Tag", ("Katzenfutter (Dosen)", 4000, 200)),
        ("Katzenfutter: 2 am Tag, 40 Dosen", ("Katzenfutter (Dosen)", 4000, 200)),
        ("40 Dosen Katzenfutter, 2 am Tag", ("Katzenfutter (Dosen)", 4000, 200)),
        ("Katzenfutter 40 Dosen, 2 Dosen pro Tag", ("Katzenfutter (Dosen)", 4000, 200)),
        ("Katzenfutter: noch 40 Dosen, 1 Dose am Tag", ("Katzenfutter (Dosen)", 4000, 100)),
        ("Katzenfutter: 40 Dosen, eine am Tag", ("Katzenfutter (Dosen)", 4000, 100)),
        ("Windeln: 60, 6 am Tag", ("Windeln", 6000, 600)),
        ("60 Windeln, 6 am Tag", ("Windeln", 6000, 600)),
        ("Trockenfutter: 2,5 kg, 0,15 kg am Tag", ("Trockenfutter (kg)", 250, 15)),
        ("Trockenfutter: 3 kg, 150 g am Tag", ("Trockenfutter (g)", 300000, 15000)),
        ("Vitamin D3: 60 Tabletten, 1 am Tag", ("Vitamin D3 (Tabletten)", 6000, 100)),
    ],
)
def test_a_stock(text: str, want: tuple[str, int, int]) -> None:
    label, amount, per_day = want
    assert stock(text) == Stock(label, amount, TODAY, per_day, 3, 3)


@pytest.mark.parametrize(
    "text",
    ["Katzenfutter: 40 Dosen, 0 am Tag", "Katzenfutter: 2 am Tag", "Futter: 3 Säcke, 150 g am Tag"]
    + ["Futter: 1.000 Dosen, 2 am Tag", "Katzenfutter: 40 Dosen, 2,555 am Tag", "Katzenfutter: viele, 2 am Tag"],
)
def test_a_stock_that_would_be_wrong_gets_an_example(text: str) -> None:
    hint(sentence(text, TODAY))


def test_a_stock_without_the_daily_use_names_what_was_understood() -> None:
    assert hint(sentence("Katzenfutter: 40 Dosen", TODAY)) == (
        "Wie viel davon braucht ihr am Tag? Schreib es bitte in einem Satz, zum Beispiel: "
        "Katzenfutter: 40 Dosen, 2 am Tag"
    )


def test_what_the_questions_say() -> None:
    def shown(text: str, today: date = TODAY) -> str:
        (content,) = got(sentence(text, TODAY))
        assert isinstance(content, Fact | Rhythm | Stock)
        return describe(content, health=False, today=today)

    food = "Katzenfutter: 40 Dosen, 2 am Tag"
    rest = "Ich melde mich, bevor es knapp wird, gerechnet mit 3 Tagen Lieferzeit und 3 Tagen Reserve."
    assert shown(food) == f"„Katzenfutter (Dosen)“: heute 40, 2 am Tag. {rest}"
    assert shown(food, TODAY + timedelta(3)) == f"„Katzenfutter (Dosen)“: am 15.01.2027 noch 40, 2 am Tag. {rest}"
    assert shown("Futter: 2,5 kg, 0,15 kg am Tag").startswith("„Futter (kg)“: heute 2,5, 0,15 am Tag.")
    assert shown("Erna ist unsere Oma, geboren am 13.2.1955") == "„Erna“, Oma, geboren am 13.02.1955."
    assert shown("Mia ist unser Kind") == "„Mia“, Kind."
    assert shown("Unsere Kita heißt Sonnenschein") == "Eure Einrichtung: „Kita Sonnenschein“."
    assert shown("Unser Kindergarten heißt Sonnenschein") == "Eure Einrichtung: „Kindergarten Sonnenschein“."
    assert shown("Unsere Schule heißt Goethe Grundschule") == "Eure Einrichtung: „Goethe Grundschule“."
    assert shown("Unser Kinderarzt heißt Dr. Fuchs") == "Eure Praxis: „Dr. Fuchs“."
    assert shown("Wir wohnen in Musterstadt") == "„Musterstadt“ gehört zu eurer Adresse."
    assert shown("Merke dir: Bei uns springt selten jemand ein") == (
        "Ich merke mir: „Bei uns springt selten jemand ein“. Das hilft mir beim Planen."
    )
    mia = Fact("person", "Mia", role="child", shoe_size=27, measured_on=TODAY)
    assert describe(mia, health=False, today=TODAY) == "„Mia“, Kind, Schuhgröße 27 (gemessen am 15.01.2027)."
    mia = Fact("person", "Mia", role="child", foot_length_mm=168, measured_on=TODAY)
    assert describe(mia, health=False, today=TODAY) == "„Mia“, Kind, Fuß 168 mm (gemessen am 15.01.2027)."


# ---- F24: a wish to forget ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Vergiss Filou", ForgetWish(name="Filou")),
        ("vergiss bitte Filou", ForgetWish(name="Filou")),
        ("Bitte vergiss Filou!", ForgetWish(name="Filou")),
        ("Vergiss Filou, bitte", ForgetWish(name="Filou")),
        ("Vergiss unseren Kater Filou", ForgetWish(name="Filou")),
        ("Vergiss die U9", ForgetWish(name="U9")),
        ("Vergiss Kita Sonnenschein", ForgetWish(name="Kita Sonnenschein")),
        ("Vergiss 14", ForgetWish(entry=14)),
        ("Vergiss Nummer 14.", ForgetWish(entry=14)),
        ("Vergiss Erinnerung 4", ForgetWish(reminder=4)),
        ("vergiss die Erinnerung 4", ForgetWish(reminder=4)),
        ("Vergiss 012", ForgetWish(name="012")),
        ("Vergiss 0", ForgetWish(name="0")),
        ("Vergiss 12345678901", ForgetWish(name="12345678901")),
        ("Vergiss Erinnerung 012", ForgetWish(name="Erinnerung 012")),
    ],
)
def test_f24_a_wish_to_forget(text: str, want: ForgetWish) -> None:
    assert forget_wish(text) == want
    assert is_command(text)


@pytest.mark.parametrize(
    "text", ["Vergiss", "Vergiss bitte", "Vergiss!", "Vergiss alles", "Vergiss alles bitte", "Vergiss es"]
)
def test_f24_a_wish_without_a_target_gets_the_example(text: str) -> None:
    assert hint(forget_wish(text)) == cli_text.FORGET_HINT
    assert is_command(text)


@pytest.mark.parametrize(
    "text",
    [
        "Vergiss nicht die Laterne",
        "Vergiss nicht, Filou zu füttern",
        "Vergiss die Laterne nicht",
        "vergiss bitte nie Filou",
    ]
    + ["Vergissmeinnicht", "Ich vergiss Filou immer", "Hab ich Filou vergessen?", "Vergiss " + "x" * 200],
)
def test_f24_no_wish_to_forget(text: str) -> None:
    assert forget_wish(text) is None
    assert not is_command(text)


# ---- F28: the sentences ------------------------------------------------------------------------------------------

FILOU, MINKA = Fact("animal", "Filou"), Fact("animal", "Minka")
ERNA = Fact("person", "Erna", ("Oma Erna",), "relative", date(1955, 2, 13))
BEN = Fact("person", "Ben", role="child")
PAPER = Rhythm("Papiermüll", date(2027, 1, 20), 1, "week", 1, time(19, 0))
SENTENCES: list[tuple[str, object]] = [
    ("Filou ist unser Hund", FILOU),
    ("Filou ist unser neuer Kater", FILOU),
    ("Unser Hund heißt Filou", FILOU),
    ("Filou heißt unser Hund", FILOU),
    ("filou ist unser hund", FILOU),
    ("Unsere Katze heißt Minka", MINKA),
    ("Unsere neue Katze heisst Minka", MINKA),
    ("Minka ist meine Katze", MINKA),
    ("Unser Tier heißt Morgen", Fact("animal", "Morgen")),
    ("Erna ist unsere Oma, geboren am 13.02.1955", ERNA),
    ("Unsere Oma heißt Erna, geboren am 13.02.1955", ERNA),
    ("Erna ist unsere liebe Oma, geb. 13.2.1955", ERNA),
    ("Unser Kind heißt Ben", BEN),
    ("Ben ist unser Kind", BEN),
    ("Ben ist unser jüngster Sohn", BEN),
    ("Jonas ist mein Mann", Fact("person", "Jonas", role="parent")),
    ("Lena ist unsere Babysitterin", Fact("person", "Lena", role="other")),
    ("Mia hat Schuhgröße 28", Detail("Mia", shoe_size=28, measured_on=TODAY)),
    ("Mia hat jetzt Schuhgröße 28", Detail("Mia", shoe_size=28, measured_on=TODAY)),
    ("Schuhgröße 28 hat Mia", Detail("Mia", shoe_size=28, measured_on=TODAY)),
    ("Unsere Straße heißt Lange Reihe", Fact("place", "Lange Reihe")),
    ("Unsere neue Straße heißt Lange Reihe 12", Fact("place", "Lange Reihe")),
    ("Lange Reihe heißt unsere Straße", Fact("place", "Lange Reihe")),
    ("Wir wohnen in Musterstadt", Fact("place", "Musterstadt")),
    ("Wir wohnen jetzt in 12345 Musterstadt", Fact("place", "Musterstadt")),
    ("In Musterstadt wohnen wir", Fact("place", "Musterstadt")),
    ("Unsere Kita heißt Sonnenschein", Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))),
    ("Unsere neue Kita heißt Sonnenschein", Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))),
    ("Sonnenschein ist unsere Kita", Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))),
    ("Kita Sonnenschein ist unsere Kita", Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))),
    ("Unser Kinderarzt heißt Dr. Fuchs", Fact("practice", "Dr. Fuchs")),
    ("Dr. Fuchs ist unser neuer Kinderarzt", Fact("practice", "Dr. Fuchs")),
    ("Papiermüll jeden Mittwoch", PAPER),
    ("Jeden Mittwoch Papiermüll", PAPER),
    ("Merken: Papiermüll jeden Mittwoch", PAPER),
    ("Katzenfutter: 40 Dosen, 2 am Tag", Stock("Katzenfutter (Dosen)", 4000, TODAY, 200, 3, 3)),
    ("40 Dosen Katzenfutter, 2 am Tag", Stock("Katzenfutter (Dosen)", 4000, TODAY, 200, 3, 3)),
    ("Merke dir: Bei uns springt selten jemand ein", Fact("circumstance", "Bei uns springt selten jemand ein")),
    ("Merk dir bitte, dass Oma freitags kommt", Fact("circumstance", "Oma freitags kommt")),
    ("Merke dir: Filou ist unser Hund", FILOU),
]


@pytest.mark.parametrize(("text", "want"), SENTENCES)
@pytest.mark.parametrize("end", ["", "!", ".", " 🙂"])
def test_f28_every_sentence_is_read_without_claude(text: str, want: object, end: str) -> None:
    if end == " 🙂" and "Merk" in text:
        return  # a circumstance keeps the text as it was typed
    assert got(sentence(text + end, TODAY)) == [want]
    assert is_command(text + end)


@pytest.mark.parametrize(
    "text",
    ["Filou ist unser", "Filou ist unser neuer", "Unsere Katze heißt", "Unser Dackel heißt Filou", "Unser Kind heißt"]
    + [
        "Filou ist unser Dackel",
        "Erna ist unsere Oma, geboren am",
        "Unsere Straße heißt",
    ]
    + [
        "Wir wohnen in der 12",
        "Mia hat Schuhgröße",
        "Mias Schuhgröße ist 28",
        "Unsere Kita heißt",
    ]
    + ["Unser Kinderarzt heißt", "Papiermüll jeden", "Papiermüll alle 2 Wochen", "Katzenfutter: 40 Dosen", "Merke dir:"]
    + ["Merke dir", "Filou ist unser Hund und Minka unsere Katze", "Unser Hund heißt nicht mehr Filou"]
    + ["Unsere Adresse ist Lange Reihe"]
    + ["Filou ist unser Hund. Kannst du ihn dir merken?", "Morgen ist unser Hund"],
)
def test_f28_a_sentence_that_starts_like_one_gets_an_example(text: str) -> None:
    hint(sentence(text, TODAY))
    assert is_command(text)


def test_f28_several_sentences_in_one_message() -> None:
    for text in (
        "Filou ist unser Hund\nMinka ist unsere Katze",
        "Filou ist unser Hund. Minka ist unsere Katze.",
        "Filou ist unser Hund und Minka ist unsere Katze",
        "Unser Hund heißt Filou und unsere Katze Minka",
    ):
        assert got(sentence(text, TODAY)) == [FILOU, MINKA]
    assert got(sentence("Filou und Minka sind unsere Katzen", TODAY)) == [FILOU, MINKA]
    assert got(sentence("Unsere Kinder heißen Mia und Ben", TODAY)) == [replace_name(BEN, "Mia"), BEN]


def replace_name(fact: Fact, name: str) -> Fact:
    return Fact(fact.kind, name, role=fact.role)


@pytest.mark.parametrize(
    "text",
    [
        "Morgen ist unser Termin",
        "Freitag ist unser Hochzeitstag",
        "Das ist unser Hund",
        "Wie heißt unser Hund?",
        "Er ist unser Kater",
        "Morgen ist unsere Kita geschlossen",
        "Können wir jeden Mittwoch schwimmen gehen?",
        "Jeden Mittwoch haben wir Schwimmen",
        "Wann ist Elternabend?",
        "Ist Filou krank?",
        "Lass Filou bitte nicht aufs Sofa",
        "Welche Schuhgröße hat Mia?",
        "Wir brauchen 40 Dosen",
        "Mia trinkt 2 Flaschen am Tag",
        "Einladung: 8 Kinder kommen am Samstag",
        "Erinnere mich jeden Mittwoch an Papiermüll",
        "Erinnere mich morgen um 15 Uhr an das Paket",
        "Erinnerung: Papiermüll jeden Mittwoch",
        "plane Geburtstag Mia am 5. Januar",
        "plane Papiermüll jeden Mittwoch",
        "antwort 14: 8 Kinder",
        "antwort 14: 40 Dosen, 2 am Tag",
        "zeig 14",
        "erledigt 37",
        "verschiebe 37 auf Freitag",
        "vorbereiten 14: Einladung",
        "Pause",
        "Hilfe",
        "ja 14",
        "Milch",
        "Filou",
        "Filou und Minka",
        "keine",
        "keiner",
        "nein",
        "ok",
        "später",
        "Mittwoch",
        "",
        "Liebe Eltern,\nam Freitag ist unser Sommerfest. " + "Bitte bringt etwas mit. " * 8,
    ],
)
def test_f28_other_messages_are_left_alone(text: str) -> None:
    assert sentence(text, TODAY) is None
    assert not is_command(text)


def test_f28_the_length_of_a_sentence() -> None:
    long = "Unser Hund heißt Filou" + " " * 0 + ", " + "x" * 176
    assert len(long) == 200 and isinstance(sentence(long, TODAY), Hint)
    assert sentence(long + "x", TODAY) is None  # the normal way, see V9-R8


# ---- the fixed commands and `is_command` -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [("Hallo", "hello"), ("hallo!", "hello"), ("Hallo moss", "hello"), ("Start", "hello"), ("Fragen", "questions")]
    + [("Überspringen", "skip"), ("ueberspringen.", "skip"), ("Schluss", "end"), ("schluß", "end")]
    + [("nützlich", "useful"), ("Nuetzlich!", "useful"), ("nichts dabei", "useless"), ("Fragen, bitte", "questions")],
)
def test_the_fixed_commands(text: str, want: str) -> None:
    assert command(text) == want
    assert is_command(text)


@pytest.mark.parametrize(
    "text", ["Hallo Oma kommt", "Fragen kostet nichts", "Schluss damit", "weiter", "später", "ok", "nichts"]
)
def test_no_fixed_command(text: str) -> None:
    assert command(text) is None
    assert not is_command(text)


@pytest.mark.parametrize(
    ("text", "about"),
    [("Was weißt du?", None), ("was weisst du", None), ("Was weist du alles?", None), ("Was weißt du über uns?", None)]
    + [
        ("Was weißt du über Mia?", "Mia"),
        ("Was weißt du ueber Rhythmen", "Rhythmen"),
        ("Was weißt du von Mia?", "Mia"),
    ],
)
def test_what_do_you_know(text: str, about: str | None) -> None:
    assert knows(text) == Knows(about)
    assert is_command(text)


@pytest.mark.parametrize("text", ["Was weißt du, wann Elternabend ist?", "Was weißt du noch nicht?", "Was weiß Mia?"])
def test_another_question_is_left_alone(text: str) -> None:
    assert knows(text) is None
    assert not is_command(text)


def test_is_command_does_not_depend_on_the_day() -> None:
    texts = [text for text, _ in SENTENCES] + [
        f"Papiermüll jeden Mittwoch ab {d}.{m}." for d in (1, 31) for m in (1, 2, 12)
    ]
    texts += [f"Mia ist unser Kind, geboren am {y}" for y in ("1.1.1900", "1.1.2027", "1.1.2100")]
    for text in texts:
        for day in (date(1, 1, 1), date(2027, 12, 31), date(9999, 12, 31)):
            assert (sentence(text, day) is not None) is is_command(text) is True, text


PLACES = {
    "claim",
    "handle",
    "hold",
    "ask_word",
    "unasked",
    "ask_first",
    "open_words",
    "after",
    "waiting",
    "asked_at",
    "stop_asking",
}  # what `chat.py` and `chat_plans.py` call


def test_the_reading_functions_get_no_way_to_chat_store_or_net() -> None:
    tree = ast.parse(inspect.getsource(chat_facts))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom) for a in n.names}
    assert not imported & {"chat", "claude", "privacy", "words", "store", "memory", "checkups"}
    # a database and `chat_family` only at the places, and there only to hand over
    assert way_to_the_database(tree) == []
    for plant in (
        "def f(c):\n    chat_family.claim(c, 1, '', 0)\n",
        "def f(c: sqlite3.Connection):\n    return 1\n",
        "def f(c):\n    return confirm.ask(c)\n",
        "def claim(c):\n    chat_family.claim(c)\n    return None\n",
        "x = chat_family.claim\n",
    ):
        assert way_to_the_database(ast.parse(inspect.getsource(chat_facts) + "\n\n" + plant)), plant
    # and nothing but names of words, types and one limit from the files that hold them
    from_filter = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "moss.privacy"]
    assert [a.name for n in from_filter for a in n.names] == ["_PARTICLES"]  # a set of words, no function
    from_words = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "moss.words"]
    assert {a.name for n in from_words for a in n.names} == {
        "is_known",  # is it an ordinary word?
        "is_surname",
        "load",  # is it one that is written small?
        "WordListError",
    }
    from_store = [
        n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module in ("moss.store", "moss.memory")
    ]
    types_and_a_limit = {"Topic", "Fact", "Rhythm", "Stock", "MAX_SECOND_NAMES"}
    assert {a.name for n in from_store for a in n.names} == types_and_a_limit


def way_to_the_database(tree: ast.Module) -> list[str]:
    """Where the file uses the database or `chat_family`, except a place that is one call and nothing else."""
    out = []
    for node in tree.body:
        used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} & {"sqlite3", "confirm", "chat_family"}
        if not used:
            continue
        if not isinstance(node, ast.FunctionDef) or node.name not in PLACES:
            out.append(ast.unparse(node)[:40])
            continue
        call = [n for n in node.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        in_body = {n.id for s in call for n in ast.walk(s) if isinstance(n, ast.Name)}
        if (
            len(call) != 1
            or in_body & {"sqlite3", "confirm"}
            or not isinstance(getattr(call[0], "value", None), ast.Call)
        ):
            out.append(node.name)
    return out


# ---- F34: everyday words -----------------------------------------------------------------------------------------

EVERYDAY = [
    "Danke",
    "Morgen",
    "Sonntag",
    "Mai",
    "bis später",
    "Hilfe",
    "keine Ahnung",
    "Guten Morgen",
    "Hallo",
    "genau",
]
EVERYDAY += [
    "passt",
    "ok",
    "Pause",
    "Überspringen",
    "Vielen Dank",
    "gerne",
    "Weiter",
    "heute Abend",
    "morgen",
    "tschüss",
]


@pytest.mark.parametrize("topic", NAME_TOPICS)
@pytest.mark.parametrize("text", EVERYDAY)
def test_f34_an_everyday_word_is_no_name(topic: Topic, text: str) -> None:
    said = hint(answer_to(topic, text, TODAY))
    if topic != "address":  # there a single word gets the example of a whole address
        assert f"„{text}“" in said and "Alltagswort" in said


@pytest.mark.parametrize("topic", [t for t in NAME_TOPICS if t != "address"])
def test_f34_the_sentence_that_moss_names_works(topic: Topic) -> None:
    offered = hint(answer_to(topic, "Morgen", TODAY)).split("schreib: ")[1]
    read = sentence(offered, TODAY) or answer_to(topic, offered, TODAY)
    assert names(read) == ["Kita Morgen" if topic == "institutions" else "Morgen"]


def test_f34_names_that_only_look_like_everyday_words() -> None:
    for name in ("Sonne", "Will", "Jan", "Rose", "Mai Muster", "Flocke", "Tiger"):
        assert names(answer_to("animals", name, TODAY)) == [name]


# ---- every example is understood ---------------------------------------------------------------------------------


def examples_of(text: str) -> list[str]:
    """What stands behind "zum Beispiel:" and the like, one by one."""
    found = re.findall(
        r"(?:[zZ]um Beispiel|mit Komma|dahinter): (.+?)(?:\. (?:Oder|Sonst|Habt)|\.?$)", text, re.MULTILINE
    )
    return [one for part in found for one in re.split(r" · |, oder: ", part)]


def is_read(topic: Topic | None, text: str) -> bool:
    read = sentence(text, TODAY)
    if topic is not None and not isinstance(read, Found):
        return answer_to(topic, text, TODAY) == "none" or isinstance(answer_to(topic, text, TODAY), Found)
    return isinstance(read, Found)


HINTS: list[tuple[Topic | None, str]] = [
    *((topic, texts[topic]) for topic in TOPICS for texts in (cli_text.ANSWER_HINTS, cli_text.QUESTION_TEXTS)),
    *((None, text) for text in cli_text.SENTENCE_HINTS.values()),
    ("children", cli_text.BIRTHDAY_HINT),
    *((None, f"zum Beispiel: {text}") for text in cli_text.EXAMPLE_SENTENCES.values()),
    *((None, f"zum Beispiel: {text}") for text in cli_text.HOW_TO_TELL_TEXT.splitlines()[1:]),
]


@pytest.mark.parametrize(("topic", "text"), HINTS)
def test_an_example_works_as_it_stands_or_stores_nothing(topic: Topic | None, text: str) -> None:
    """Rule of the V8 gates: a name is never made up. "…" stands for it, and only with a name in its place it counts."""
    for example in examples_of(text):
        if "…" in example and topic != "birthday":  # there only the date is read, and moss has asked for that one
            assert not is_read(topic, example), example
        assert is_read(topic, example.replace("…", "Quimbel")), example


def test_the_examples_are_found() -> None:
    assert sum(len(examples_of(text)) for _, text in HINTS) >= 48


def test_no_text_makes_up_a_name() -> None:
    texts = [value for name, value in vars(cli_text).items() if name.isupper()]
    said = " ".join(str(value) for value in texts)
    assert not re.search(r"\b(?:Anna|Jonas|Mia|Ben|Erna|Filou|Minka|Struppi|Sonnenschein|Muster\w*|Fuchs)\b", said)


def test_no_content_shows_in_repr() -> None:
    word = "Quimbel"
    for value in (
        sentence(f"Unser Tier heißt {word}", TODAY),
        sentence(f"{word} hat Schuhgröße 28", TODAY),
        sentence(f"{word}: 40 Dosen", TODAY),
        Detail(word),
        forget_wish(f"Vergiss {word}"),
        knows(f"Was weißt du über {word}?"),
    ):
        assert value is not None and word not in repr(value)


# ---- F28: the closed list of forms with the most private data -----------------------------------------------------

STREET, TOWN = Fact("place", "Lange Reihe"), Fact("place", "Musterstadt")
MIA_BORN = Detail("Mia", born_on=date(2022, 1, 5))
PRIVATE_FORMS: list[tuple[str, list[object]]] = [
    ("Mia hat am 5.1.2022 Geburtstag", [MIA_BORN]),
    ("Mia hat am 5. Januar 2022 Geburtstag", [MIA_BORN]),
    ("Mia ist am 5.1.2022 geboren", [MIA_BORN]),
    ("Mia wurde am 05.01.2022 geboren", [MIA_BORN]),
    ("Oma Erna ist am 13.2.1955 geboren", [Detail("Oma Erna", born_on=date(1955, 2, 13))]),
    ("Unsere Adresse ist Lange Reihe 12, 12345 Musterstadt", [STREET, TOWN]),
    ("Unsere neue Adresse lautet: Lange Reihe 12, Musterstadt", [STREET, TOWN]),
    ("unsere adresse ist lange reihe 12, musterstadt", [STREET, TOWN]),
    ("Wir wohnen in der Langen Reihe 12", [STREET]),
    ("Wir wohnen in der Langen Reihe", [STREET]),
    ("Wir wohnen in der Langen Reihe 12 in Musterstadt", [STREET, TOWN]),
    ("Wir wohnen jetzt in der Langen Reihe 12a, 12345 Musterstadt", [STREET, TOWN]),
    ("Wir wohnen in der Lange Reihe 12 in 12345 Musterstadt", [STREET, TOWN]),
    ("Wir wohnen in Musterstadt in der Langen Reihe 12", [STREET, TOWN]),
    ("Wir wohnen in Frankfurt am Main", [Fact("place", "Frankfurt am Main")]),
    ("Wir wohnen an der Musterstraße", [Fact("place", "Musterstraße")]),
    ("Wir wohnen in der Musterstraße 5", [Fact("place", "Musterstraße")]),
    ("Wir wohnen am Alten Markt 3", [Fact("place", "Am Alten Markt", ("Alten Markt",))]),
    ("Wir wohnen im Winkel 3", [Fact("place", "Im Winkel", ("Winkel",))]),
    ("Wir wohnen in Musterstadt, Lange Reihe 12", [STREET, TOWN]),
    ("Wir wohnen Lange Reihe 12, Musterstadt", [STREET, TOWN]),
    ("Wir wohnen seit 2020 in Musterstadt", [TOWN]),
    ("Unser Hund Filou", [FILOU]),
    ("Unser neuer Hund Filou", [FILOU]),
    ("Unser Hund Filou und unsere Katze Minka", [FILOU, MINKA]),
    ("Unser Hund Filou\nUnsere Katze Minka", [FILOU, MINKA]),
    ("Unser Sohn Ben", [BEN]),
    ("Unser Sohn heißt Ben und unsere Katze Minka", [BEN, MINKA]),
    ("Meine Frau Anna", [Fact("person", "Anna", role="parent")]),
    ("Unser Hund heißt Filou", [FILOU]),
    ("Ich heiße Jonas", [Fact("person", "Jonas", role="parent")]),
    ("ich heisse jonas", [Fact("person", "Jonas", role="parent")]),
    ("Mia geht in die Kita Sonnenschein", [Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))]),
    ("Mia und Ben gehen in die Kita Sonnenschein", [Fact("institution", "Kita Sonnenschein", ("Sonnenschein",))]),
    ("Ben geht jetzt auf die Grundschule am Park", [Fact("institution", "Grundschule am Park", ("Park",))]),
]


@pytest.mark.parametrize(("text", "want"), PRIVATE_FORMS)
@pytest.mark.parametrize("end", ["", ".", "!"])
def test_f28_private_forms_stay_on_the_device(text: str, want: list[object], end: str) -> None:
    assert got(sentence(text + end, TODAY)) == want
    assert is_command(text + end)


@pytest.mark.parametrize("text", ["Mia hat am 5.1.2035 Geburtstag", "Mia ist am 31.2.2022 geboren"])
def test_f28_an_impossible_birthday_gets_the_example(text: str) -> None:
    assert hint(sentence(text, TODAY)) == cli_text.BIRTHDAY_HINT
    assert is_command(text)


@pytest.mark.parametrize(
    "text",
    [
        "Mia hat am Samstag Geburtstag",
        "Wer hat am 5.1.2022 Geburtstag?",
        "Mia hat am 5.1. Geburtstag",
        "Mia hat bald Geburtstag",
        "Goethe ist am 28.8.1749 geboren",
        "Mia hat am 5.1.2022 Geburtstag gefeiert",
        "Unsere Adresse ist falsch",
        "Unsere Adresse ist falsch, bitte ändern",
        "Unsere Adresse ist seit 2020 neu",
        "Unsere Adresse ist Thema beim Elternabend",
        "Wir wohnen in der Nähe",
        "Wir wohnen in der Nähe vom Bahnhof",
        "Wir wohnen in der Nähe in Musterstadt",
        "Wir wohnen in der Stadt",
        "Wir wohnen in einem Haus",
        "Wir wohnen in einer ruhigen Straße",
        "Wir wohnen in der gleichen Straße",
        "Wir wohnen im Haus 5",
        "Wir wohnen in der 3. Etage",
        "Wir wohnen dann bei Oma",
        "Wir wohnen am Wochenende bei Oma",
        "Wir wohnen weit weg, leider",
        "Wir wohnen",
        "Unser Hund muss zum Tierarzt",
        "Unser Hund bellt",
        "Unser Hund Filou muss zum Tierarzt",
        "Unser Hund Tierarzt",
        "Unser Hund Samstag",
        "Unsere Kinder kommen später",
        "Unser Kind ist krank",
        "Unsere Oma kommt morgen",
        "Unser Urlaub Dänemark",
        "Ich heiße euch willkommen",
        "ich heiße alle willkommen",
        "Mia geht in die Kita",
        "Mia geht in die Kita und bleibt bis drei",
        "Mia geht in die Kita am Montag",
        "Mia geht in die Schule zum Basteln",
        "Mia geht in die Schule mit Ben",
        "Morgen geht Mia in die Kita",
        "Sie geht in die Kita Sonnenschein",
        "Mia geht nicht in die Kita Sonnenschein",
        "Oma kommt freitags",
        "Die Oma kommt jeden Freitag",
        "Sommerfest: 8 Kinder, 2 am Tag",
        "Sommerfest: 20 Gäste, 2 am Tag",
    ],
)
def test_f28_everyday_sentences_go_on_to_understanding(text: str) -> None:
    assert sentence(text, TODAY) is None
    assert not is_command(text)


def test_the_own_person_and_the_street_are_marked() -> None:
    me = Fact("person", "Jonas", role="parent")
    for read in (sentence("Ich heiße Jonas", TODAY), answer_to("self", "Jonas", TODAY)):
        assert isinstance(read, Found) and (read.own, read.street) == (me, None)
    for text in ("Wir wohnen in der Langen Reihe 12 in Musterstadt", "Unsere Straße heißt Lange Reihe"):
        read = sentence(text, TODAY)
        assert isinstance(read, Found) and (read.own, read.street) == (None, STREET)
    read = answer_to("address", "Lange Reihe 12, Musterstadt", TODAY)
    assert isinstance(read, Found) and read.street == STREET
    read = sentence("Ich heiße Jonas. Unsere Straße heißt Lange Reihe", TODAY)
    assert isinstance(read, Found) and (read.own, read.street) == (me, STREET)
    for read in (sentence("Wir wohnen in Musterstadt", TODAY), answer_to("partner", "Jonas", TODAY)):
        assert isinstance(read, Found) and (read.own, read.street) == (None, None)


def test_the_time_of_day_that_a_rhythm_cannot_hold_is_shown() -> None:
    (turnen,) = got(sentence("Turnen jeden Dienstag 16 Uhr", TODAY))
    assert describe(turnen, health=False, today=TODAY) == (
        "„Turnen 16 Uhr“, jeden Dienstag, zuerst am 19.01.2027. Ich melde mich am Montag um 19:00 Uhr."
    )


def test_f24_the_number_with_an_article() -> None:
    wish = forget_wish("Vergiss die 14")
    assert isinstance(wish, ForgetWish) and (wish.entry, wish.reminder, wish.name) == (14, None, None)


def test_grandma_coming_is_no_rhythm_but_a_note() -> None:
    assert hint(sentence("Merk dir Oma kommt freitags", TODAY)) == cli_text.SENTENCE_HINTS["note"]
    assert got(sentence("Merke dir: Oma kommt freitags", TODAY)) == [Fact("circumstance", "Oma kommt freitags")]


# ---- after the gates of tasks 1 and 2 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("own", "shown"),
    [
        (True, "„Jonas Muster“, das bist du."),
        (False, "„Jonas Muster“, der andere Elternteil."),
    ],
)
def test_the_question_says_who_is_meant(own: bool, shown: str) -> None:
    """Security M1: the yes links a person to a parent, so the parent has to read which one."""
    jonas = Fact("person", "Jonas Muster", role="parent")
    assert describe(jonas, health=False, today=TODAY, own=own) == shown
    with pytest.raises(ValueError, match="own"):
        describe(jonas, health=False, today=TODAY)


def test_only_a_parent_is_you_or_the_other_one() -> None:
    assert describe(Fact("person", "Mia", role="child"), health=False, today=TODAY, own=True) == "„Mia“, Kind."


@pytest.mark.parametrize(
    "text",
    [
        "Mein Mann heißt Jonas",
        "mein mann jonas",
        "Sie heißt Anna",
        "Das ist Jonas",
        "Unser Hund heißt Filou",
        "Ihr Anna",
    ],
)
def test_a_name_of_somebody_else_never_becomes_the_own_one(text: str) -> None:
    assert isinstance(answer_to("self", text, TODAY), Hint)


NO_ANSWERS = """ne nee neee noe nö nope no nix jaa mhm hä lol idk kp Schatz Test Wozu Geheim Privat Danke später
    egal genau nein Nein! NÖ""".split()


@pytest.mark.parametrize("topic", get_args(Topic.__value__))
@pytest.mark.parametrize("text", [*NO_ANSWERS, "weiß nicht", "mach ich später", "Danke dir", "keine Ahnung", "was?"])
def test_what_is_no_answer_is_none_for_every_question(topic: Topic, text: str) -> None:
    """One list for every question, not one for each."""
    assert isinstance(answer_to(topic, text, TODAY), Hint), topic


def test_a_name_of_two_alphabets_is_asked_again() -> None:
    mixed = "Sonn\N{CYRILLIC SMALL LETTER IE}"
    for read in (
        answer_to("animals", mixed, TODAY),
        answer_to("institutions", f"Kita {mixed}", TODAY),
        answer_to("relatives", f"Oma {mixed} 13.2.1955", TODAY),
        sentence(f"Unser Hund heißt {mixed}", TODAY),
        sentence(f"Unsere Kita ist {mixed}", TODAY),
    ):
        assert isinstance(read, Hint) and read.text == cli_text.LETTERS_HINT


def test_without_the_word_list_nothing_is_guessed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The message then goes on to the filter, and that one refuses to send without the list."""

    def broken(word: str, sentence_start: bool) -> bool:
        raise WordListError

    monkeypatch.setattr(chat_facts, "is_known", broken)
    assert sentence("Unser Hund ist Minka", TODAY) is None
    assert sentence("Unser Hund heißt Minka", TODAY) == Found((Fact("animal", "Minka"),))


@pytest.mark.parametrize(
    "text",
    # V8 plan, section 2: the table of D1, `gemeinsam` of D11, and "b: 8 Kinder" of D6
    """plane Geburtstag Mika am 14.3.|plane das|zeig 14|zeig|antwort 14: freitags|fertig|zurück|denk 14|erledigt 37
    verschiebe 37 auf Freitag|streiche 37|ich 31 32|beide 33|Jonas 34|offen 34|dazu 14: Kuchen jeden Freitag
    dazu 14: 8 Flaschen, 2 am Tag|vorbereiten 14: Unser Hund heißt Filou|notiz 14: immer freitags|notiz: immer freitags
    folgetermin 12.5.|folgetermin 18 alle 6 Monate|gemeinsam 17|a: freitags|b: 8 Kinder|b: Unser Hund heißt Filou
    o: immer samstags|Dazu 14: Unsere Kita heißt Sonnenschein|DAZU 14: immer freitags""".replace("\n", "|").split("|"),
)
def test_the_commands_of_the_plans_are_never_taken(text: str) -> None:
    assert not is_command(text.strip()) and sentence(text.strip(), TODAY) is None


def test_every_opening_of_the_plans_keeps_a_sentence_away() -> None:
    for word in chat_plans.OPENINGS:
        assert not is_command(f"{word} 14: Papiermüll jeden Mittwoch"), word
        assert not is_command(f"{word} Papiermüll jeden Mittwoch"), word
    assert is_command("Papiermüll jeden Mittwoch")


# m8 of the review: lines that no test had noticed


def test_a_circumstance_about_health_says_that_it_stays_here() -> None:
    fact = Fact("circumstance", "Mia hat Asthma")
    assert "nie an Claude" in describe(fact, health=True, today=TODAY)
    assert "nie an Claude" not in describe(fact, health=False, today=TODAY)


@pytest.mark.parametrize(
    "text",
    [
        "Katzenfutter: 3 Säcke, 150 g am Tag",
        "Gutes neues teures Bio Futter: 40 Dosen, 2 am Tag",
    ],
)
def test_a_stock_that_does_not_fit_is_not_stored(text: str) -> None:
    assert not isinstance(sentence(text, TODAY), Found)


def test_the_limits_of_the_forms() -> None:
    assert isinstance(sentence("Zahnarzt alle 99 Wochen ab 1.3.2027", TODAY), Found)
    assert not isinstance(sentence("Zahnarzt alle 100 Wochen ab 1.3.2027", TODAY), Found)
    assert isinstance(answer_to("children", "Mia 5.1.2022, Mia 12.8.2024", TODAY), Hint)
    assert isinstance(answer_to("relatives", "Oma Erna 13.2.1955 und noch viele", TODAY), Hint)
    assert sentence("Wir wohnen bei Musterstadt", TODAY) is None and sentence("wir wohnen bei oma", TODAY) is None
    about = "Was weißt du über Mia" + " Mia" * 44  # 197 characters
    assert knows(about) is not None and knows(about + " Mia") is None
    assert forget_wish("Vergiss " + "Mia " * 47) is not None and forget_wish("Vergiss " + "Mia " * 49) is None
    eight = "Kita Eins Zwo Dru Vir Fum Sex Sib"
    assert isinstance(answer_to("institutions", eight, TODAY), Found)
    assert isinstance(answer_to("institutions", f"{eight} Och", TODAY), Hint)
    for word in ("vielleicht", "gleich", "Vielleicht", "Gleich"):
        assert isinstance(answer_to("animals", word, TODAY), Hint)


def test_a_very_long_answer_is_not_read_at_all() -> None:
    assert isinstance(answer_to("animals", "Filou und Minka" + " und Momo" * 40, TODAY), Hint)
    assert isinstance(answer_to("circumstances", "Meistens hilft Oma Erna. " * 20, TODAY), Hint)


# ---- running time ------------------------------------------------------------------------------------------------
# One message must never hold moss, and with it the reminders of both parents. The hostile texts are not a list: they
# are made from the patterns themselves, every repeated part of every pattern in `chat_facts.py`.

LIMIT = 0.5  # seconds of computing for one call


def written(node: ast.expr) -> str:
    """The pattern in a call inside a function. Anything this cannot read fails the test."""
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return str(getattr(chat_facts, node.id))
    if isinstance(node, ast.FormattedValue):
        return written(node.value)
    if isinstance(node, ast.JoinedStr):
        return "".join(map(written, node.values))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return written(node.left) + written(node.right)
    assert isinstance(node, ast.Attribute) and node.attr == "pattern" and isinstance(node.value, ast.Name)
    return str(getattr(chat_facts, node.value.id).pattern)


@cache  # nobody changes it
def patterns() -> dict[str, str]:
    """Every pattern in the module, by its name or, inside a function, by its place."""
    found = {name: p.pattern for name, p in vars(chat_facts).items() if isinstance(p, re.Pattern)}
    found |= {f"_CADENCES {n}": p.pattern for n, p in enumerate(chat_facts._CADENCES)}
    for node in ast.walk(ast.parse(inspect.getsource(chat_facts))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
        ):
            if node.func.value.id == "re" and node.func.attr != "compile":
                found[f"line {node.lineno}:{node.col_offset}"] = written(node.args[0])
    return found


def test_every_pattern_is_looked_at() -> None:
    source = inspect.getsource(chat_facts)
    assert len(patterns()) == len(re.findall(r"\bre\.(?!Pattern|Match|IGNORECASE|ASCII|DOTALL|I\b)\w+\(", source)) + (
        len(chat_facts._CADENCES) - 1
    )


def fits(kind: object, value: Any, char: str) -> bool:
    name = str(kind)
    if name == "ANY":
        return True
    if name == "NOT_LITERAL":
        return ord(char) != value
    if name == "CATEGORY":
        category = str(value)
        inside = char.isspace() if "SPACE" in category else char.isdigit() if "DIGIT" in category else char.isalnum()
        return inside != ("NOT" in category)
    if name == "RANGE":
        return bool(value[0] <= ord(char) <= value[1])
    if name == "LITERAL":
        return ord(char) == value
    negated = str(value[0][0]) == "NEGATE"  # IN
    return any(fits(k, v, char) for k, v in value[negated:]) != negated


def samples(tree: Any, chars: str, more: int) -> list[str]:
    """Texts that match: one for each way through, every repeat `more` times beyond the least."""
    texts = [""]
    for kind, value in tree:
        name = str(kind)
        if name == "LITERAL":
            parts = [chr(value)]
        elif name == "SUBPATTERN":
            parts = samples(value[3], chars, more)
        elif name == "BRANCH":
            parts = [text for way in value[1] for text in samples(way, chars, more)[:2]]
        elif name.endswith("REPEAT"):
            times = min(value[0] + more, int(value[1]))
            parts = [text * times for text in samples(value[2], chars, more)]
        elif name in ("ANY", "NOT_LITERAL", "CATEGORY", "IN"):
            parts = [next(c for c in (*chars, *map(chr, range(0x21, 0x2100))) if fits(kind, value, c))]
        else:  # AT and the looks ahead and behind take no characters
            continue
        texts = [a + b for a in texts[:3] for b in dict.fromkeys(parts)]
    return texts


def repeats(tree: Any, before: str = "") -> Iterator[tuple[str, Any]]:
    """Every repeated part, with a text that leads up to it."""
    for item in tree:
        kind, value = str(item[0]), item[1]
        if kind.endswith("REPEAT"):
            if value[1] > 1:
                yield before, value[2]
            yield from repeats(value[2], before)
        elif kind == "SUBPATTERN":
            yield from repeats(value[3], before)
        elif kind == "BRANCH":
            for way in value[1]:
                yield from repeats(way, before)
        elif kind.startswith("ASSERT"):  # a look ahead or behind
            yield from repeats(value[1], before)
        before += samples([item], " a1,.!-", 0)[0]


def hostile(pattern: str, size: int) -> set[str]:
    texts = set()
    for before, part in repeats(re._parser.parse(pattern, re.IGNORECASE)):
        for chars in (" a1,.!-", "a1 ,.!-", "!., a1-", "1a ,.!-"):
            for more in (0, 1, 2):
                for unit in filter(None, samples(part, chars, more)):
                    for end in ("x", " x", "!?", "\n"):
                        texts.add((before + unit * size)[: size - len(end)] + end)
    return texts


@pytest.mark.parametrize(
    ("pattern", "char"), [("(?:[äöü]+)+b", "ä"), ("(?=(?:a+)+b)", "a"), ("x(?:[^ -~]+)+b", "\x7f")]
)
def test_the_hostile_texts_reach_every_kind_of_repeat(pattern: str, char: str) -> None:
    assert any(char * 100 in text for text in hostile(pattern, 200))


@pytest.mark.parametrize("line", patterns())
def test_no_pattern_takes_long_on_a_hostile_text(line: str) -> None:
    """Up to the longest text that reaches the patterns; a longer one is refused before them (the test below)."""
    pattern = re.compile(patterns()[line], re.IGNORECASE)
    for text in sorted(hostile(pattern.pattern, chat_facts.MAX_SENTENCE)):
        begin = process_time()
        pattern.search(text)
        pattern.fullmatch(text)
        assert process_time() - begin < LIMIT, (pattern.pattern, text)


@pytest.mark.parametrize("line", patterns())
def test_no_call_takes_long_on_a_hostile_text(line: str) -> None:
    for size in (chat_facts.MAX_SENTENCE, 4096):
        texts = sorted(hostile(patterns()[line], size))
        for text in texts[:: max(1, len(texts) // 60)]:
            assert slowest_call(text) < LIMIT, (line, text[:80])


@cache  # many patterns lead to the same text
def slowest_call(text: str) -> float:
    slowest = 0.0
    for call in (
        is_command,
        lambda t: sentence(t, TODAY),
        *(partial(answer_to, topic, today=TODAY) for topic in TOPICS),
    ):
        begin = process_time()
        call(text)
        slowest = max(slowest, process_time() - begin)
    return slowest


def test_the_message_that_stopped_moss() -> None:
    for text in ("Kommst du " + "bitte!!! " * 20 + "heim", "danke. " * 28 + "x", "Merke dir: " + "danke. " * 580 + "x"):
        begin = process_time()
        is_command(text)
        assert process_time() - begin < LIMIT


# ---- a confirmed Kita is always hidden ----------------------------------------------------------------------------


def leaves(w: World, text: str) -> str:
    """What the real filter lets out, with the names that are in the memory now."""
    kinds = {"institution": "einrichtung", "place": "ort", "animal": "tier", "practice": "praxis"}
    listed = [privacy.Name(kinds[n.kind], n.name, n.nicknames, "", None) for n in memory.names(w.conn)]
    piece = privacy.Piece(text=text, private=False, health=False, creator=M1)
    out = privacy.outgoing("verstehen", [piece], names=listed, plain_words=(), asked_by=M1, today=TODAY, birthday=None)
    if not isinstance(out, privacy.Filtered):
        assert privacy.is_health(text, listed), out
        return ""  # held back
    return out.texts[0]


# typed, stored, the pieces that must never leave
KITAS = [
    ("Kita Haus für Kinder", "Kita Haus für Kinder", ["Haus für Kinder"]),
    ("Unsere Kita heißt Haus für Kinder", "Kita Haus für Kinder", ["Haus für Kinder"]),
    ("Städtische Kita Haus für Kinder", "Städtische Kita Haus für Kinder", ["Haus für Kinder"]),
    ("Kita Kirche", "Kita Kirche", ["Kirche"]),
    ("Unsere Kita heißt Turnhalle", "Kita Turnhalle", ["Turnhalle"]),
    ("Mia geht in die Kita Sonnenschein", "Kita Sonnenschein", ["Sonnenschein"]),
    # the six cases of the fourth gate round
    ("Haus der Kinder Kita Neustadt", "Haus der Kinder Kita Neustadt", ["Haus der Kinder"]),
    ("Kita Haus für Kinder in Neustadt", "Kita Haus für Kinder in Neustadt", ["Haus für Kinder"]),
    ("Kita im Haus für Kinder", "Kita im Haus für Kinder", ["Haus für Kinder"]),
    ("Grundschule an der Kirche", "Grundschule an der Kirche", ["Kirche"]),
    ("Kita-Kirche", "Kita-Kirche", ["Kirche"]),
    ("Kita-Haus für Kinder", "Kita-Haus für Kinder", ["Haus für Kinder"]),
    ("Kita 3 Kirche", "Kita 3 Kirche", ["Kirche"]),
    ("Kita 3 Haus für Kinder", "Kita 3 Haus für Kinder", ["Haus für Kinder"]),
    ("Kinderladen Haus für Kinder", "Kinderladen Haus für Kinder", ["Haus für Kinder"]),
    # and of the fifth: a mark is no part of a word, and a long dash is a break
    ("Unsere Kita heißt Kita 3, Kirche", "Kita 3, Kirche", ["Kirche"]),
    ("Kita 3. Kirche", "Kita 3. Kirche", ["Kirche"]),
    ("Kita'Kirche", "Kita'Kirche", ["Kirche"]),
    ("Kita–Kirche", "Kita-Kirche", ["Kirche"]),
    ("Haus für Kinder—Kita", "Haus für Kinder-Kita", ["Haus für Kinder"]),
    ("Kita – Kirche", "Kita Kirche", ["Kirche"]),
    ("Kita…Kirche", "Kita Kirche", ["Kirche"]),
]


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


@pytest.mark.parametrize(("typed", "name", "pieces"), KITAS)
def test_a_confirmed_kita_never_leaves(w: World, typed: str, name: str, pieces: list[str]) -> None:
    """Typed, stored, yes, real filter; then changed, and at last forgotten."""
    (kita,) = got(answer_to("institutions", typed, TODAY))
    assert isinstance(kita, Fact) and kita.name == name
    messages = [f"Morgen Fest im {piece}" for piece in pieces]
    assert [leaves(w, m) for m in messages] == messages

    def hidden() -> bool:
        return all(piece not in leaves(w, f"Morgen Fest im {piece}") for piece in (*pieces, name))

    number = add(w.conn, kita)
    assert confirm.answer(w.conn, M1, f"ja {number}", NOW).outcome == "activated" and hidden()
    (other,) = got(answer_to("institutions", "Kita Regenbogen", TODAY))
    assert isinstance(other, Fact)
    changed = memory.propose_change(w.conn, M1, number, other, health=False, now=NOW)
    assert hidden() and "Regenbogen" not in leaves(w, "Fest im Regenbogen")
    assert confirm.answer(w.conn, M1, f"ja {changed}", NOW).outcome == "activated"
    assert "Regenbogen" not in leaves(w, "Fest im Regenbogen")
    back = memory.propose_change(w.conn, M1, changed, kita, health=False, now=NOW)
    assert confirm.answer(w.conn, M1, f"ja {back}", NOW).outcome == "activated" and hidden()
    assert memory.forget(w.conn, M1, entry_id=back)
    assert memory.names(w.conn) == () and [leaves(w, m) for m in messages] == messages


NOUNS = ["Kita", "Kindergarten", "Grundschule"]
ORDINARY = """Haus Kinder Kirche Turnhalle Zentrum Jugend Garten Park Sonne Mond Sterne Wald Wiese Forscher
    Blume Brücke""".split()
SMALL = ["für", "der", "im", "am", "und", "an der", "zum", "bei den"]


class Dice:
    """Varied and the same in every run."""

    def __init__(self) -> None:
        self.thrown = 0

    def choice[X](self, of: Sequence[X]) -> X:
        self.thrown += 1
        return of[crc32(str(self.thrown).encode()) % len(of)]

    def says(self, of_ten: int) -> bool:
        return self.choice(range(10)) < of_ten


def made_names(count: int) -> Iterator[str]:
    """Names of ordinary words only: the noun in every place, small words, a number, hyphens, a town at the end."""
    dice = Dice()
    for n in range(count):
        parts = [dice.choice(ORDINARY)]
        for _ in range(n % 4):
            small = [dice.choice(SMALL)] if dice.says(5) else []
            parts += [*small, dice.choice([word for word in ORDINARY if word not in parts])]
        at = dice.choice([k for k in range(len(parts) + 1) if k == len(parts) or parts[k] not in SMALL])
        front = [dice.choice(NOUNS)]
        if dice.says(2):
            front.append(str(dice.choice(range(1, 31))))
        if at < len(parts) and dice.says(3):
            front.append(dice.choice(SMALL))
        parts[at:at] = front
        if dice.says(3):
            parts += dice.choice([["in", "Neustadt"], ["Neustadt"]])
        name = parts[0]
        for before, part in pairwise(parts):
            capitals = before[0].isupper() and part[0].isupper()
            name += ("-" if capitals and dice.says(2) else " ") + part
        yield name


BREAKS = [" ", " ", " ", "-", ", ", ". ", ".", "'", "–", "—", " – ", " - "]


def marked_names(count: int) -> Iterator[str]:
    """Like `made_names`, with other marks between the words."""
    dice = Dice()
    for name in made_names(count):
        words = re.split(r"[ -]", name)
        yield words[0] + "".join(dice.choice(BREAKS) + word for word in words[1:])


def long_names(count: int) -> Iterator[str]:
    """Names with so many words that not all pieces fit into the memory, the first as long as a name may be."""
    dice = Dice()
    yield LONGEST
    for _ in range(count):
        name = dice.choice(NOUNS)
        spaces = 0
        while len(name) < 85:
            space = spaces < 6 and dice.says(4)
            spaces += space
            name += (" " if space else "-") + dice.choice([word for word in ORDINARY if word not in name])
        yield name


LONGEST = "Kita Haus-Kirche-Turnhalle-Zentrum-Jugend-Garten-Park-Sonne-Mond-Sterne-Wald-Wiesen-Forscher-Brücken"


def content(piece: str) -> int:
    """How many words of a piece say something: no small word, no number, no noun for the kind of house."""
    small = {w for s in SMALL for w in s.split()} | {"in"}
    return sum(not (w in small or w.isdigit() or w in NOUNS) for w in words_of(piece))


def words_of(name: str) -> list[str]:
    return re.findall(r"[^\W_]+", name)


def pieces_of(name: str) -> list[str]:
    """Every connected piece, cut at everything that is no letter and no digit."""
    words = list(re.finditer(r"[^\W_]+", name))
    return [name[a.start() : b.end()] for n, a in enumerate(words) for b in words[n:]]


@pytest.mark.parametrize(
    ("names", "at_least"),
    [(made_names(400), (300, 1500)), (marked_names(400), (200, 600)), (long_names(25), (26, 1500))],
    ids=["usual", "marks", "long"],
)
def test_no_piece_of_a_confirmed_name_leaves(w: World, names: Iterator[str], at_least: tuple[int, int]) -> None:
    """A property, not a list of cases: whatever the name looks like, no piece with two words that say something."""
    read = tried = 0
    for name in dict.fromkeys(names):
        reading = answer_to("institutions", name, TODAY)
        if isinstance(reading, Hint) or len(got(reading)) > 1:
            continue  # refused, or "und" separates two of them
        (kita,) = got(reading)
        assert isinstance(kita, Fact) and words_of(kita.name) == words_of(name)  # no two words became one
        name = kita.name
        read += 1
        number = add(w.conn, kita)
        assert confirm.answer(w.conn, M1, f"ja {number}", NOW).outcome == "activated"
        secret = [p for p in pieces_of(name) if content(p) >= 2 or (content(p) == content(name) and p in ORDINARY)]
        for piece in secret:
            out = leaves(w, f"Morgen ist Fest: {piece}")
            assert not [p for p in secret if p in out], (name, piece, out)
            tried += 1
        assert memory.forget(w.conn, M1, entry_id=number)
    assert read >= at_least[0] and tried >= at_least[1], (read, tried)


# how the other names come in, and one whose shorter form would leave
OTHERS = [
    ("Unsere Kinderarztpraxis heißt {}", "practice", "Zentrum für Kinder Neustadt", "Zentrum für Kinder"),
    ("Unsere Kinderarztpraxis heißt {}", "practice", "Praxis Haus der Kinder", "Haus der Kinder"),
    ("Unser Hund heißt {}", "animal", "Haus Kirche Turnhalle", "Haus Kirche"),
    ("Unser Wohnort heißt {}", "place", "Stadt der Kinder Neustadt", "Stadt der Kinder"),
    ("Unsere Straße heißt {}", "place", "Haus der Jugend Straße", "Haus der Jugend"),
    ("Wir wohnen {} 5", "place", "an der Straße der Jugend und Kinder", "Jugend und Kinder"),
]


@pytest.mark.parametrize(("form", "kind", "name", "piece"), OTHERS)
def test_no_shorter_form_of_another_name_leaves(w: World, form: str, kind: str, name: str, piece: str) -> None:
    """The filter hides every name of ordinary words only as a whole, not only that of a Kita."""
    (fact,) = got(sentence(form.format(name), TODAY))
    assert isinstance(fact, Fact) and fact.kind == kind and fact.name.casefold() == name.casefold()
    message = f"Morgen Fest: {piece}"
    assert leaves(w, message) == message
    number = add(w.conn, fact)
    assert confirm.answer(w.conn, M1, f"ja {number}", NOW).outcome == "activated"
    assert piece not in leaves(w, message)
    if kind == "practice":
        assert leaves(w, message) == ""  # as health, like the whole name


def test_a_practice_hides_no_single_word_of_two(w: World) -> None:
    (practice,) = got(sentence("Unsere Kinderarztpraxis heißt Praxis Kirche", TODAY))
    assert practice == Fact("practice", "Praxis Kirche")
    add(w.conn, practice)
    assert leaves(w, "Konzert in der Kirche") == "Konzert in der Kirche"


DOG = Fact("animal", "Haus Kirche Turnhalle", ("Haus Kirche", "Kirche Turnhalle"))
ROAD = Fact("place", "Haus Kirche Straße", ("Haus Kirche", "Kirche Straße"))
LANE = Fact("place", "An der Alten Kirche", ("Alten Kirche",))
CITY = Fact("place", "Bad Haus Neustadt", ("Bad Haus", "Haus Neustadt"))


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Unser Hund heißt Haus Kirche Turnhalle", [DOG]),
        ("Unser Hund heißt Haus Kirche Turnhalle, geboren am 3.4.2020", [replace(DOG, born_on=date(2020, 4, 3))]),
        ("Unsere Straße heißt Haus Kirche Straße", [ROAD]),
        ("Unser Wohnort heißt Bad Haus Neustadt", [CITY]),
        ("Unsere Adresse ist Haus Kirche Straße 5", [ROAD]),
        ("Unsere Adresse ist Haus Kirche Straße 5, 12345 Bad Haus Neustadt", [ROAD, CITY]),
        ("Wir wohnen in Bad Haus Neustadt", [CITY]),
        ("Wir wohnen an der Alten Kirche 5 in Bad Haus Neustadt", [LANE, CITY]),
        ("Wir wohnen in Bad Haus Neustadt an der Alten Kirche 5", [LANE, CITY]),
    ],
)
def test_every_sentence_gives_the_second_names(text: str, want: list[Fact]) -> None:
    assert got(sentence(text, TODAY)) == want


def test_the_answers_give_the_second_names_too() -> None:
    assert got(answer_to("animals", DOG.name, TODAY)) == [DOG]
    assert got(answer_to("address", "Haus Kirche Straße 5, 12345 Bad Haus Neustadt", TODAY)) == [ROAD, CITY]


def test_only_persons_and_circumstances_are_built_without_second_names() -> None:
    calls = [n for n in ast.walk(ast.parse(inspect.getsource(chat_facts))) if isinstance(n, ast.Call)]
    kinds = [ast.unparse(n.args[0]) for n in calls if isinstance(n.func, ast.Name) and n.func.id == "Fact"]
    assert set(kinds) == {"'person'", "'circumstance'", "kind", "f.kind"}  # `_fact`, and a change of a person's role


@pytest.mark.parametrize(
    ("name", "second"),
    [
        ("Grundschule am Park", ("Park",)),
        ("Grundschule 3", ()),
        ("Haus für Kinder", ()),  # the whole name is on the list anyway
        ("Kirche", ()),
        ("Kinderhaus Kirche", ()),  # two words that say something, so the same
        ("Kita Kinderhaus Sonne", ("Kinderhaus Sonne",)),
        ("Kita Kirche Neustadt", ("Kirche Neustadt",)),
        ("Kita Haus für Kinder in Neustadt", ("Haus für Kinder", "Kinder in Neustadt", "Haus für Kinder in Neustadt")),
    ],
)
def test_the_second_names(name: str, second: tuple[str, ...]) -> None:
    assert got(answer_to("institutions", name, TODAY)) == [Fact("institution", name, second)]


def test_the_limit_of_the_second_names_is_the_one_of_the_memory(w: World) -> None:
    """A name as long as the limit is stored, one character more is refused."""
    add(w.conn, Fact("institution", "Kita Muster", ("a" * memory.MAX_SECOND_NAMES,)))
    with pytest.raises(memory.EntryError):
        add(w.conn, Fact("institution", "Kita Muster", ("a" * (memory.MAX_SECOND_NAMES + 1),)))


def test_the_longest_name_is_stored_with_all_its_pairs(w: World) -> None:
    """No name fails because of its second names: the pairs come first, then the longer pieces while there is room."""
    assert len(LONGEST) == chat_facts.MAX_NAME
    (kita,) = got(answer_to("institutions", LONGEST, TODAY))
    assert isinstance(kita, Fact)
    words = LONGEST.removeprefix("Kita ").split("-")
    pairs = [f"{a}-{b}" for a, b in pairwise(words)]
    assert list(kita.nicknames[: len(pairs)]) == pairs
    longer = kita.nicknames[len(pairs) :]
    assert longer and list(longer) == sorted(longer, key=len)
    left_out = min(len(p) for p in pieces_of(LONGEST) if content(p) > 2 and p not in kita.nicknames and "Kita" not in p)
    assert len("\n".join(kita.nicknames)) + 1 + left_out > memory.MAX_SECOND_NAMES
    number = add(w.conn, kita)
    assert confirm.answer(w.conn, M1, f"ja {number}", NOW).outcome == "activated"
    assert memory.names(w.conn)[0].nicknames == kita.nicknames


def test_the_parent_reads_only_the_name_as_typed() -> None:
    (kita,) = got(answer_to("institutions", "Kita Haus für Kinder in Neustadt", TODAY))
    assert isinstance(kita, Fact) and kita.nicknames
    assert describe(kita, health=False, today=TODAY) == "Eure Einrichtung: „Kita Haus für Kinder in Neustadt“."


@pytest.mark.parametrize("text", ["Schule", "Grundschule", "Unsere Schule heißt Grundschule"])
def test_a_noun_alone_is_no_name(text: str) -> None:
    assert isinstance(answer_to("institutions", text, TODAY), Hint)


# ---- a question shows everything that its yes stores ----------------------------------------------------------------

_DAYS = (date(2020, 4, 3), date(2021, 6, 5))
_FACT_VALUES: dict[str, tuple[object, ...]] = {
    "kind": ("animal", "place", "institution", "practice", "person"),
    "name": ("Filou", "Minka"),
    "nicknames": ((), ("Miez",), ("Oma Filou",), ("Miez", "Mauz"), ("Oma Filou", "Miez")),
    "born_on": (None, *_DAYS),
    "foot_length_mm": (None, 168, 170),
    "foot_width_mm": (None, 64, 66),
    "shoe_size": (None, 27, 28),
    "measured_on": (None, *_DAYS),
}
_RHYTHM_VALUES: dict[str, tuple[object, ...]] = {
    "text": ("Papiermüll", "Biomüll"),
    "first_on": tuple(TODAY + timedelta(n) for n in (1, 2, 8, 31, 62)),
    "every": (1, 2, 12),
    "unit": ("week", "month"),
    "lead_days": (0, 1, 6, 7, 8, 14),
    "at": (None, time(18), time(18, 30)),
}
_STOCK_VALUES: dict[str, tuple[object, ...]] = {
    "label": ("Futter", "Windeln"),
    "amount": (4000, 4001, 4010),
    "counted_on": (TODAY, *_DAYS),
    "per_day": (200, 205),
    "lead_days": (2, 3),
    "buffer_days": (2, 3),
}


def _all_of(cls: type, values: dict[str, tuple[object, ...]]) -> list[Fact | Rhythm | Stock]:
    assert set(values) | {"role"} >= {f.name for f in dataclasses.fields(cls)}, "a field nobody shows"
    return [cls(**dict(zip(values, row, strict=True))) for row in itertools.product(*values.values())]


@pytest.mark.parametrize("own", [True, False])
def test_m5_no_two_entries_have_the_same_question(own: bool) -> None:
    facts = [f for f in _all_of(Fact, _FACT_VALUES) if isinstance(f, Fact)]
    roles: tuple[Literal["child", "parent", "relative", "other"], ...] = ("child", "parent", "relative", "other")
    facts = [dataclasses.replace(f, role=role) for f in facts for role in (roles if f.kind == "person" else (None,))]
    facts += [Fact("circumstance", name) for name in ("Filou", "Minka")]
    entries = [*facts, *_all_of(Rhythm, _RHYTHM_VALUES), *_all_of(Stock, _STOCK_VALUES)]
    shown = {describe(e, health=False, today=TODAY, own=own) for e in entries}
    assert len(shown) == len(entries) > 10_000


def test_every_hint_knows_what_it_asks_for() -> None:
    """`chat_family` takes from the topic whether the next message may be a name."""
    no_names = {"paper", "food", "circumstances"}
    hints: list[object] = [chat_facts._sentence_hint(kind) for kind in cli_text.SENTENCE_HINTS]
    hints += [answer_to(topic, "x" * 201, TODAY) for topic in TOPICS]
    hints.append(chat_facts.how_to_tell())
    for shown in hints:
        assert isinstance(shown, Hint)
        asks = re.search(r"heißt …|Namen|… hat|Oma …|: … 0|Straße", shown.text) is not None
        assert asks is (shown.topic not in no_names) or shown.topic in ("shoe", "birthday"), shown.text


def test_m5_only_the_parts_of_the_name_are_not_shown() -> None:
    """They follow from the name. Every other second name stands in the question."""
    (kita,) = got(answer_to("institutions", "Kita Sonnenschein", TODAY))
    assert isinstance(kita, Fact) and kita.nicknames == ("Sonnenschein",)
    plain = "Eure Einrichtung: „Kita Sonnenschein“."
    assert describe(kita, health=False, today=TODAY) == plain
    more = replace(kita, nicknames=("Sonnenschein", "Sonne"))
    assert describe(more, health=False, today=TODAY) == f"{plain[:-1]}, auch „Sonnenschein“ und „Sonne“."


def test_m5_the_note_about_health_is_shown_wherever_it_is_not_plain() -> None:
    for content in (Fact("animal", "Filou"), Fact("person", "Mia", role="child"), Fact("place", "Lange Reihe")):
        assert describe(content, health=True, today=TODAY).endswith(cli_text.NEVER_SENT_NOTE)
