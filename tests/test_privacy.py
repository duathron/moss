"""Part V1b: the filter in front of every external API (plan rows T1 to T15, T27, T30 to T32; ways W1 to W21).

These tests run with the real word lists of part V1a.
"""

import copy
import logging
import pickle
import random
import re
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from privacy_world import (
    FAMILY,
    ME,
    MIKA,
    OTHER,
    TODAY,
    install,
    out,
    person,
    piece,
    plain_part,
    reason,
    send,
    thing,
    visible,
)

from moss import privacy, words
from moss.privacy import Filtered, NotSent, Piece
from moss.words import is_known

# ---- T1 to T5: listed names -------------------------------------------------------------------------------------

T1_FORMS = [
    "Mika",
    "mika",
    "MIKA",
    "Mikas",
    "Mikaes",
    "Mika's",
    "Mika’s",
    "Mika´s",
    "Mika'",
    "Mikan",
    "Mikaen",
    "Mikaens",
    "Míka",
    "Mi\u200bka",
    "Mi\u00adka",
    "Mi\u0336ka",
    "Ｍｉｋａ",
    "Mi-\nka",
    "Miki",
    "Mikis",
]


@pytest.mark.parametrize("form", T1_FORMS)
def test_t1_every_form_of_a_listed_name_gets_the_same_number(form: str) -> None:
    assert out(f"heute kommt Mika und {form} singt") == "heute kommt KIND_1 und KIND_1 singt"


@pytest.mark.parametrize("form", ["Jürgen", "Juergen", "JÜRGEN", "jürgens", "Ju\u0308rgen"])
def test_t1_umlaut_spellings_are_one_name(form: str) -> None:
    assert out(f"{form} kommt") == "ELTERNTEIL_1 kommt"


def test_t1_null_control_without_endings_the_blossom_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, lambda word, start: True)
    assert out("Roses Fest") == "KIND_1 Fest"
    monkeypatch.setattr(privacy, "ENDINGS", ())
    assert visible(out("Roses Fest"), "Roses") == ["Roses"]


def test_t2_a_normal_word_that_only_starts_like_a_name_stays() -> None:
    assert out("Benzin und Rosenkohl kaufen") == "Benzin und Rosenkohl kaufen"


def test_t3_a_listed_name_wins_over_the_flower() -> None:
    assert out("die Rose blüht") == "die KIND_1 blüht"


def test_t3_null_control_without_the_list_the_flower_stays() -> None:
    # "Rose" is a first name for the real lists, so it is unknown when nobody of that name is listed
    assert out("die Rose blüht", names=()) == "die UNBEKANNT_1 blüht"
    assert out("die Blume blüht", names=(thing("Tier", "Blume"),)) == "die TIER_1 blüht"
    assert out("die Blume blüht", names=()) == "die Blume blüht"


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Mikageburtstag", "KIND_1-geburtstag"),
        ("Mikasgeburtstag", "KIND_1-geburtstag"),
        ("Rosegeburtstag", "KIND_1-geburtstag"),
        ("Mika-Geburtstag", "KIND_1-Geburtstag"),
        ("Oma-Erna-Fest", "VERWANDTE_1-Fest"),
        ("Mikaxyz", "UNBEKANNT_1"),
        ("MikaMeier", "UNBEKANNT_1"),
        ("Lieblingsmika", "UNBEKANNT_1"),
    ],
)
def test_t4_a_name_inside_a_compound_is_never_visible(text: str, want: str) -> None:
    assert out(text) == want


ANNA = person("Anna Muster", "Elternteil")
TOM = person("Tom Muster", "Kind")


@pytest.mark.parametrize("text", ["Anna Muster", "Muster, Anna", "Anna-Muster", "Anna\nMuster", "AnnaMuster"])
def test_t5_the_whole_name_is_one_person_in_every_order(text: str) -> None:
    assert out(f"{text} kommt", names=(ANNA, TOM)) == "ELTERNTEIL_1 kommt"


def test_t5_parts_of_a_name() -> None:
    assert out("Muster kommt", names=(ANNA,)) == "ELTERNTEIL_1 kommt"
    assert out("Muster kommt", names=(ANNA, TOM)) == "FAMILIE_1 kommt"
    assert out("Familie Muster und Anna", names=(ANNA, TOM)) == "Familie FAMILIE_1 und ELTERNTEIL_1"


def test_t5_a_particle_and_a_kinship_word_are_no_names_of_their_own() -> None:
    assert out("der Brief von Oma", names=(person("Anna von der Heide"), *FAMILY)) == "der Brief von Oma"


def test_t5_two_people_with_the_same_first_name_share_one_placeholder() -> None:
    names = (person("Anna Muster", "Kind"), person("Anna Beispiel", "Verwandte"))
    assert out("Anna kommt", names=names) == "PERSON_1 kommt"


@pytest.mark.parametrize("text", ["Rose Marie", "Rose-Marie", "rose marie", "Rosemarie"])
def test_t5_a_name_split_into_words_is_still_the_name(text: str) -> None:
    assert out(f"{text} kommt", names=(person("Rosemarie"),)) == "KIND_1 kommt"


def test_t5_short_words_do_not_melt_into_a_name() -> None:
    assert out("ja, an uns", names=(person("Jaan"),)) == "ja, an uns"


KITA, PRAXIS = thing("Einrichtung", "Kita Sonnenschein"), thing("Praxis", "Praxis am Park")


def test_t5b_parts_of_places_count_and_generic_words_do_not() -> None:
    names = (KITA, PRAXIS)
    assert out("Sonnenschein hat zu", names=names) == "KITA_1 hat zu"
    assert out("Kita Sonnenschein hat zu", names=names) == "KITA_1 hat zu"
    assert out("die Kita hat zu", names=names) == "die Kita hat zu"
    assert reason(send("im Park", names=names)) == "health"


def test_t5b_null_control_without_the_practice_the_park_stays() -> None:
    assert out("im Park", names=(KITA,)) == "im Park"


# ---- T6: patterns -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("rufe 0171 2345678", "rufe TELEFON_1"),
        ("rufe 0203/123456", "rufe TELEFON_1"),
        ("rufe +49 171 2345678", "rufe TELEFON_1"),
        ("rufe +49 (0)171 / 23-45-678", "rufe TELEFON_1"),
        ("rufe (0203) 12 34 56", "rufe TELEFON_1"),
        ("Tel:0203 1234", "Tel:TELEFON_1"),
        ("an erika.muster@example.org bitte", "an EMAIL_1 bitte"),
        ("auf https://example.org/a?b=Rose steht", "auf LINK_1 steht"),
        ("auf kita-sonnenschein.example steht", "auf LINK_1 steht"),
        ("auf www.example.org/sommer steht", "auf LINK_1 steht"),
        ("auf DE12 3456 7890 1234 5678 90 bitte", "auf KENNNUMMER_1 bitte"),
        ("wohnt Bahnhofstraße 12", "wohnt ADRESSE_1"),
        ("wohnt Lange Straße 12 a", "wohnt ADRESSE_1"),
        ("wohnt Musterstr. 5", "wohnt ADRESSE_1"),
        ("wohnt Am Hof 3", "wohnt ADRESSE_1"),
        ("wohnt in 12345 Sommer", "wohnt in ADRESSE_1"),
    ],
)
def test_t6_patterns_become_placeholders(text: str, want: str) -> None:
    assert out(text) == want


T6B = [
    "um 15 Uhr",
    "um 8.30 Uhr",
    "3 Kuchen",
    "am 12.03.",
    "am 5. Mai 2027",
    "von 15 bis 17 Uhr",
    "im Mai 15 Kinder",
    "125,00 Euro",
]


@pytest.mark.parametrize("text", T6B)
def test_t6b_times_amounts_and_coming_dates_stay(text: str) -> None:
    assert out(text) == text


T6C = [
    "M-XY 123",
    "M XY 1234",
    "A123456789",
    "12/345/67890",
    "12345",
    "03042019",
    "3/4/2019",
    "1234",
    "3 4 19",
    "A1B2C3",
]


@pytest.mark.parametrize("text", T6C)
def test_t6c_no_digit_of_an_identifier_is_left(text: str) -> None:
    assert not re.search(r"[0-9]", plain_part(out(f"Nummer {text} bitte")))


def test_w21_null_control_every_number_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_is_plain_run", lambda *a: True)
    assert "123456" in out("Nummer 123456 bitte")


def test_t6_a_placeholder_never_melts_with_a_digit() -> None:
    assert out("Mika2 kommt") == "KIND_1 2 kommt"
    assert out("3Rose") == "3 KIND_1"


# ---- T7: dates of birth -----------------------------------------------------------------------------------------

T7 = ["3.4.2019", "03.04.19", "3. April 2019", "3 April 2019", "2019-04-03", "3. 4. 2019", "3|4|2019", "April 2019"]


@pytest.mark.parametrize(
    ("day", "names", "frame"),
    [
        *((day, (), "am {} war es schön") for day in T7),
        (T7[0], (), "geboren am {}"),
        (T7[0], FAMILY, "geboren am {}"),
        (T7[0], FAMILY, "am {} war es schön"),
    ],
)
def test_t7_a_past_date_never_leaves(day: str, names: tuple[privacy.Name, ...], frame: str) -> None:
    assert out(frame.format(day), names=names) == frame.format("DATUM_1")


@pytest.mark.parametrize(
    "text",
    [
        "geboren am 20.04.2026",
        "geboren am 20.4.",
        "hat am 12.03. Geburtstag",
        "hat am 12. März Geburtstag",
        "Geburtstag: 20. 4. 26",
        "geboren am dritten April",
        "im April 26 geboren",
        "geboren am dritten vierten 2026",
    ],
)
def test_t7a_every_date_next_to_a_birth_word_is_replaced(text: str) -> None:
    result = out(text, names=())
    assert "DATUM_1" in result
    assert visible(result, "März", "April", "dritten", "vierten") == []
    assert not re.search(r"[0-9]", plain_part(result))


@pytest.mark.parametrize("text", ["am 3.4.", "am 03.04.2027", "am 3. April", "am dritten April", "am 3. 4. 19"])
def test_t7a_a_stored_birthday_is_replaced_without_a_birth_word(text: str) -> None:
    assert out(text) == "am DATUM_1"


def test_t7a_null_control_the_same_day_of_nobody_stays() -> None:
    assert out("am 3.4.", names=()) == "am 3.4."


def test_w14_null_control_without_the_date_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_must_hide_date", lambda *a: False)
    assert "3. April 2019" in out("geboren am 3. April 2019", names=())


def test_t7_a_listed_name_that_is_a_month_does_not_show_in_a_date() -> None:
    assert out("am 5. Mai 2027", names=(person("Mai"),)) == "am 5.5.2027"


@pytest.mark.parametrize(
    ("born", "today", "want"),
    [
        (date(2019, 4, 3), date(2026, 4, 2), 6),
        (date(2019, 4, 3), date(2026, 4, 3), 7),
        (date(2020, 2, 29), date(2026, 2, 28), 5),
        (date(2020, 2, 29), date(2026, 3, 1), 6),
        (date(2020, 2, 29), date(2028, 2, 29), 8),
        (date(2026, 4, 1), TODAY, 0),
        (date(2027, 4, 1), TODAY, None),
    ],
)
def test_t7_age_in_full_years(born: date, today: date, want: int | None) -> None:
    assert privacy.age(born, today) == want


def test_t7_ages_go_with_the_placeholder_and_never_with_a_message() -> None:
    result = send("Mika und Rose", run="durchdenken")
    assert isinstance(result, Filtered) and result.ages == (("KIND_1", 7),)
    message = send("Mika und Rose")
    assert isinstance(message, Filtered) and message.ages == ()


def test_t7b_the_birthday_field() -> None:
    result = send("Geburtstag von Mika am 3.4.2019", run="durchdenken", birthday=(3, 4))
    assert isinstance(result, Filtered)
    assert result.birthday == "03.04."
    assert result.texts == ("Geburtstag von KIND_1 am DATUM_1",)


@pytest.mark.parametrize("run", ["verstehen", "wochenausblick", "vorbereiten"])
def test_t7b_no_other_run_takes_a_birthday(run: str) -> None:
    with pytest.raises(ValueError, match="^birthday not allowed$"):
        send("Geburtstag", run=run, birthday=(3, 4))


@pytest.mark.parametrize("bad", [(3, 4, 2019), date(2019, 4, 3), "03.04.2019", (31, 2), (0, 1), (True, 4)])
def test_t7b_a_birthday_with_a_year_or_no_real_day_is_an_error(bad: object) -> None:
    with pytest.raises(ValueError, match="^birthday not allowed$"):
        send("Geburtstag", run="durchdenken", birthday=bad)  # type: ignore[arg-type]


# ---- T8, T9: unlisted names and unknown words -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Laura kommt", "UNBEKANNT_1 kommt"),
        ("mit laura", "mit UNBEKANNT_1"),
        ("Till kommt", "UNBEKANNT_1 kommt"),
        ("Frau Koch", "Frau UNBEKANNT_1"),
        ("frau koch kommt", "frau UNBEKANNT_1 kommt"),
        ("Herr Dr. Sommer kommt", "Herr UNBEKANNT_1. UNBEKANNT_2 kommt"),
        ("Mia Sommer", "UNBEKANNT_1 UNBEKANNT_2"),
        ("Mika Sommer", "KIND_1 UNBEKANNT_1"),
        ("Mikas Fest", "KIND_1 Fest"),
        ("Frau\nKoch kommt", "Frau\nUNBEKANNT_1 kommt"),
        ("Frau A. Koch kommt", "Frau UNBEKANNT_1. UNBEKANNT_2 kommt"),
        ("A. Koch kommt", "UNBEKANNT_1. UNBEKANNT_2 kommt"),
        ("Mia-Sommer", "UNBEKANNT_1-UNBEKANNT_2"),
        ("Feldmann", "UNBEKANNT_1"),
        ("am 3. Till kommt", "am 3. UNBEKANNT_1 kommt"),
        ("bitte\nNur Kuchen", "bitte\nUNBEKANNT_1 Kuchen"),
    ],
)
def test_t8_unlisted_names_become_placeholders(text: str, want: str) -> None:
    assert out(text) == want


def test_t8_null_control_without_the_name_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_is_name_context", lambda *a: False)
    assert visible(out("Frau Koch und Mia Sommer"), "Koch", "Sommer") == ["Koch", "Sommer"]


T8B = ["der Koch", "Per Post", "Nur noch heute. Per Post", "KUCHEN"]


@pytest.mark.parametrize("text", T8B)
def test_t8b_normal_words_stay(text: str) -> None:
    assert out(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "heute kommt Mkia",
        "der Schnurbelwutz singt",
        "Мика kommt",
        "Mіka kommt",
        "ميكا kommt",
        "🎉🎂 Kuchen",
        "Please pick up the parcel",
        "Kuchen_Sommer",
        "٣٤٥٦٧٨٩",
    ],
)
def test_t9_every_word_that_leaves_is_known(text: str) -> None:
    result = plain_part(out(text, names=()))
    assert all(is_known(w, True) for w in re.findall(r"\w+", result))
    assert set(re.sub(r"\w", "", result)) <= set(privacy.PUNCTUATION) | {" ", "\n"}


def test_t9_null_control_a_vocabulary_that_knows_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, lambda word, start: True)
    assert "Schnurbelwutz" in out("der Schnurbelwutz singt")


def test_w1_null_control_a_filter_that_does_nothing_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "Mika und Laura rufe 0171 2345678"
    assert visible(out(text), "Mika", "Laura", "2345678") == []
    monkeypatch.setattr(privacy, "_items", lambda s, *a: [privacy._Item(0, len(s), None, "", s)])
    assert visible(out(text), "Mika", "Laura", "2345678") == ["Mika", "Laura", "2345678"]


def test_t18_a_confirmed_word_is_known_but_never_beats_a_listed_name() -> None:
    assert out("der Wutzel singt", plain=("Wutzel",)) == "der Wutzel singt"
    assert out("die Rose blüht", plain=("Rose", "Mika")) == "die KIND_1 blüht"
    assert out("mit Mika", plain=("Mika",)) == "mit KIND_1"


def test_unknown_words_come_back_for_the_local_question_with_their_piece() -> None:
    result = send("Kuchen", "mit Laura und Frau Koch und KIND_1", run="wochenausblick")
    assert isinstance(result, Filtered) and result.unknown_words == ((1, "Laura"),)


# ---- T10: health ------------------------------------------------------------------------------------------------

T10_HITS = [
    "Zahnarzttermin",
    "aerztin",
    "Ärztin",
    "Mika ist krank",
    "OP am Montag",
    "U7a",
    "U 7",
    "J1",
    "Rezept",
    "Kinder-\narzt",
    "Kran-ken-haus",
    "Arz\u200bt",
    "Termin bei Dr. Sommer",
    "Rose hat sich übergeben",
    "5mg",
]
T10_HARMLESS = [
    "Schwarztee",
    "Harztour",
    "am allergernsten Kuchen",
    "Opa kommt",
]


@pytest.mark.parametrize("text", T10_HITS)
def test_t10_health_is_never_sent(text: str) -> None:
    assert privacy.is_health(text, ())
    assert reason(send(text)) == "health"


@pytest.mark.parametrize("text", T10_HARMLESS)
def test_t10_harmless_counterparts_are_sent(text: str) -> None:
    assert not privacy.is_health(text, ())
    assert isinstance(send(text), Filtered)


def test_t10_the_practice_and_the_flag_count_too() -> None:
    assert privacy.is_health("im Park", (PRAXIS,)) and not privacy.is_health("im Park", ())
    assert reason(send(piece("Kuchen", health=True))) == "health"


def test_t10b_a_paraphrase_goes_out_filtered() -> None:
    assert out("Mika ist ganz heiß") == "KIND_1 ist ganz heiß"


def test_t10_only_the_weekly_run_drops_the_entry_and_keeps_the_rest() -> None:
    result = send("Kuchen", "Zahnarzt", "Laterne", run="wochenausblick")
    assert isinstance(result, Filtered) and result.texts == ("Kuchen", "Laterne") and result.kept == (0, 2)
    assert reason(send("Zahnarzt", run="wochenausblick")) == "health"
    for run in ("verstehen", "durchdenken", "vorbereiten"):
        assert reason(send("Kuchen", "Zahnarzt", run=run)) == "health"


def test_w12_null_control_without_the_health_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "is_health", lambda *a: False)
    assert isinstance(send("Mika ist krank"), Filtered)


@pytest.mark.parametrize("left", [None, 0.5])
def test_t10_without_the_whole_health_list_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, left: float | None
) -> None:
    whole = privacy.HEALTH_FILE.read_bytes()
    monkeypatch.setattr(words, "_DIR", tmp_path)
    if left is not None:  # cut at the end of a line: nothing in it looks wrong
        (tmp_path / "gesundheit.txt").write_bytes(whole[: whole.index(b"\n", int(len(whole) * left)) + 1])
    privacy._health_list.cache_clear()
    try:
        assert reason(send("Kuchen")) == "error"
    finally:
        privacy._health_list.cache_clear()


# ---- T11: private entries ---------------------------------------------------------------------------------------


def test_t11_private_goes_out_only_for_its_creator_thinking_it_through() -> None:
    mine = piece("Kuchen für Rose", private=True, creator=ME)
    assert isinstance(send(mine, run="durchdenken", asked_by=ME), Filtered)
    assert reason(send(mine, run="durchdenken", asked_by=OTHER)) == "private"
    assert reason(send(mine, run="durchdenken", asked_by=None)) == "private"
    for run in ("verstehen", "vorbereiten", "wochenausblick"):
        assert reason(send(mine, run=run, asked_by=ME)) == "private"
    week = send("Laterne", mine, run="wochenausblick")
    assert isinstance(week, Filtered) and week.kept == (0,)


@pytest.mark.parametrize("missing", ["private", "health", "creator"])
def test_t11_a_missing_flag_is_an_error(missing: str) -> None:
    given = {"text": "Kuchen", "private": False, "health": False, "creator": ME}
    del given[missing]
    with pytest.raises(TypeError):
        Piece(**given)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [{"private": None}, {"private": 0}, {"health": "nein"}, {"creator": None}])
def test_t11_a_flag_of_the_wrong_type_is_an_error(bad: dict[str, object]) -> None:
    given: dict[str, object] = {"text": "Kuchen", "private": False, "health": False, "creator": ME}
    with pytest.raises(TypeError, match="^piece needs private, health and creator$"):
        Piece(**(given | bad))  # type: ignore[arg-type]


def test_w13_null_control_a_default_would_be_seen() -> None:
    fields = Piece.__dataclass_fields__.values()
    # without a word about it no word in a text is Claude's own, and nothing was hidden there before
    assert [(f.name, f.default) for f in fields if f.default is not f.default_factory] == [
        ("own", ()),
        ("hidden", ()),
        ("number", ""),
        ("day", None),
    ]


# ---- T12, T13: numbers and planted placeholders -----------------------------------------------------------------


def test_t12_one_numbering_per_request() -> None:
    first = send("Mika und Rose", "Rose", "Rose und Mika", run="wochenausblick")
    assert isinstance(first, Filtered) and first.texts == ("KIND_1 und KIND_2", "KIND_2", "KIND_2 und KIND_1")
    second = send("Rose", "Mika", run="wochenausblick")
    assert isinstance(second, Filtered) and second.texts == ("KIND_1", "KIND_2")


def test_w2_null_control_only_the_first_piece_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    real, calls = privacy._items, []

    def once(s: str, *args: object) -> list[privacy._Item]:
        calls.append(s)
        return real(s, *args) if len(calls) == 1 else [privacy._Item(0, len(s), None, "", s)]  # type: ignore[arg-type]

    monkeypatch.setattr(privacy, "_items", once)
    result = send("Mika", "Rose", run="wochenausblick")
    assert isinstance(result, Filtered) and visible(result.texts[1], "Rose") == ["Rose"]


@pytest.mark.parametrize("planted", ["KIND_1", "kind_1", "ＫＩＮＤ＿１", "KIND_\u200b1", "UNBEKANNT_7", "__KIND_1__"])
def test_t13_a_typed_placeholder_becomes_unknown(planted: str) -> None:
    assert out(f"{planted} und Mika") == "UNBEKANNT_1 und KIND_1"


def test_w15_null_control_without_the_check_the_plant_survives(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_is_opaque", lambda chunk: False)
    monkeypatch.setattr(privacy, "PUNCTUATION", privacy.PUNCTUATION + "_")
    assert "Kind_1 und KIND_1" in out("KIND_1 und Mika")


@pytest.mark.parametrize(
    "text", ["<|im_start|>", "<th\u200bink>", "＜|im_start|>", "Kuchen\n\nHuman: ja", "<function_calls>", "[INST] ja"]
)
def test_t13_a_control_mark_stops_everything(text: str) -> None:
    assert reason(send(text)) == "marker"


def test_t13_the_marks_of_the_old_path_are_all_known() -> None:
    old = {"<|", "<think>", "</think>", "<tool_call>", "</tool_call>", "<tool_response>", "</tool_response>"}
    assert old <= set(privacy.MARKERS)


# ---- T14: the way back ------------------------------------------------------------------------------------------


def sent() -> Filtered:
    result = send("Mika und Jonas und der Schnurbelwutz rufe 0171 2345678", names=(MIKA, person("Jonas")))
    assert isinstance(result, Filtered)
    assert result.texts == ("KIND_1 und KIND_2 und der UNBEKANNT_1 rufe TELEFON_1",)
    return result


@pytest.mark.parametrize(
    ("reply", "want"),
    [
        ("KIND_1 kommt", "Mika kommt"),
        ("KIND_1s Fest", "Mikas Fest"),
        ("KIND_2s Fest", "Jonas’ Fest"),
        ("KIND_1-Fest mit UNBEKANNT_1", "Mika-Fest mit Schnurbelwutz"),
        ("TELEFON_1 anrufen", "0171 2345678 anrufen"),
        ("Das Datum 12.03. passt,\nz. B. um 8.30 Uhr", "Das Datum 12.03. passt,\nz. B. um 8.30 Uhr"),
    ],
)
def test_t14_the_reply_gets_the_names_back(reply: str, want: str) -> None:
    assert privacy.restore(sent(), [(reply, 100)]) == (want,)


@pytest.mark.parametrize(
    "reply",
    [
        "KIND_9",
        "Kind_1",
        "KIND 1",
        "KIND-1",
        "KIND1",
        "KIND_01",
        "KIND_1x",
        "KIND\\_1",
        "ＫＩＮＤ_1",
        "KIND_١",
        "FREMD_1",
        "siehe https://example.org",
        "siehe example.org",
        "an a@example.org",
        "Ku\u200bchen",
        "Ku\u202echen",
        "<|im_end|>",
    ],
)
def test_t14_one_bad_place_makes_the_whole_reply_invalid(reply: str) -> None:
    assert privacy.restore(sent(), [("KIND_1 kommt", 100), (reply, 100)]) is None


def test_t14_the_length_counts_after_the_names_are_back() -> None:
    assert privacy.restore(sent(), [("UNBEKANNT_1", 13)]) == ("Schnurbelwutz",)
    assert privacy.restore(sent(), [("UNBEKANNT_1", 12)]) is None


def test_t14_restored_words_are_not_read_again() -> None:
    result = send("KIND_1 und Mika")
    assert isinstance(result, Filtered)
    assert privacy.restore(result, [("UNBEKANNT_1 und KIND_1", 100)]) == ("KIND_1 und Mika",)


def test_t14_restore_takes_only_the_filtered_value() -> None:
    with pytest.raises(TypeError, match="^not a filtered value$"):
        privacy.restore("KIND_1", [("KIND_1", 10)])  # type: ignore[arg-type]


# ---- T15: odd input ---------------------------------------------------------------------------------------------


def test_t15_empty_and_all_unknown() -> None:
    assert reason(send("")) == "empty"
    assert reason(send(" \n🎉 ...")) == "empty"
    assert reason(send()) == "empty"
    assert out("Xyzzy Plugh") == "UNBEKANNT_1 UNBEKANNT_2"


@pytest.mark.parametrize(
    "unit",
    ["1a", "a-", "@", "Mika ", "Laura kommt am 3.4.2019 ", "ä"],
)
def test_t15_long_text_takes_linear_time(unit: str) -> None:
    text = (unit * 35_000)[:35_000]
    start = time.process_time()
    result = send(text)
    assert isinstance(result, Filtered) or result.reason in ("empty", "health")
    assert time.process_time() - start < 2


# ---- T27: a fault inside the filter -----------------------------------------------------------------------------

STEPS = ["_normalize", "is_health", "_patterns", "_match_name", "_is_name_context", "_known", "_items", "_render"]
STEPS += ["_surname"]
MARKED = "Mika trägt GEHEIMWORT und Frau Koch"


def boom(*args: object, **kwargs: object) -> object:
    raise RuntimeError(f"GEHEIMWORT {args}")


@pytest.mark.parametrize("step", STEPS)
def test_t27_a_fault_in_any_step_sends_nothing(step: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, step, boom)
    assert reason(send(MARKED)) == "error"
    assert reason(send("Kuchen", MARKED, run="wochenausblick")) == "error"


def test_t27_null_control_every_step_is_really_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    reached = set()

    def watch(step: str, real: Callable[..., object]) -> Callable[..., object]:
        def call(*args: object) -> object:
            reached.add(step)
            return real(*args)

        return call

    for step in STEPS:
        monkeypatch.setattr(privacy, step, watch(step, getattr(privacy, step)))
    assert isinstance(send(MARKED), Filtered)
    assert reached == set(STEPS)


def test_t27_a_missing_vocabulary_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(word: str, start: bool) -> bool:
        raise ImportError("words")

    install(monkeypatch, gone)
    assert reason(send("Kuchen")) == "error"


# ---- T21 (the value itself), T30 to T32: what can be seen of the text -------------------------------------------


def test_t21_the_value_cannot_be_built_copied_or_serialised() -> None:
    value = send("Mika")
    assert isinstance(value, Filtered)
    with pytest.raises(TypeError):
        Filtered()  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="^only the filter builds this value$"):
        Filtered(object(), "verstehen", ("x",), (0,), None, (), (), {}, (), (), (), (), ())
    for attempt in (copy.copy, copy.deepcopy, pickle.dumps, copy.replace):
        with pytest.raises(TypeError):
            attempt(value)
    with pytest.raises(AttributeError):
        value.texts = ("Mika",)  # type: ignore[misc]
    with pytest.raises(AttributeError, match="^read-only$"):
        value._texts = ("Mika",)
    with pytest.raises(TypeError, match="^no subclass$"):
        type("Fake", (Filtered,), {})


def test_t30_t31_nothing_is_printed_logged_or_raised(
    capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    result = send(MARKED)
    assert isinstance(result, Filtered)
    privacy.restore(result, [("KIND_9 GEHEIMWORT", 100)])
    with monkeypatch.context() as m:
        m.setattr(privacy, "_known", boom)
        failed = send(MARKED)
    printed = capfd.readouterr()
    seen = printed.out + printed.err + caplog.text + repr(failed) + str(result.counts)
    assert "GEHEIMWORT" not in seen and "Mika" not in seen
    assert result.counts == {"KIND": 1, "UNBEKANNT": 2}


@pytest.mark.parametrize(
    "attempt",
    [
        lambda: Piece(text="GEHEIMWORT", private=None, health=False, creator=1),  # type: ignore[arg-type]
        lambda: Piece(text=b"GEHEIMWORT", private=False, health=False, creator=1),  # type: ignore[arg-type]
        lambda: privacy.Name("GEHEIMWORT", "GEHEIMWORT", (), "", None),
        lambda: privacy.Name("Person", "GEHEIMWORT", "GEHEIMWORT", "Kind", None),  # type: ignore[arg-type]
        lambda: privacy.Name("Person", "GEHEIMWORT", (), "Kind", "GEHEIMWORT"),  # type: ignore[arg-type]
        lambda: send("GEHEIMWORT", run="GEHEIMWORT"),
        lambda: send("GEHEIMWORT", birthday=("GEHEIMWORT", 1)),  # type: ignore[arg-type]
        lambda: NotSent("GEHEIMWORT"),
    ],
)
def test_t31_an_error_carries_no_input(attempt: Callable[[], object]) -> None:
    with pytest.raises((TypeError, ValueError)) as caught:
        attempt()
    assert "GEHEIMWORT" not in repr(caught.value) and caught.value.__cause__ is None


def test_t32_no_representation_shows_a_text_or_a_name() -> None:
    value = send("Mika trägt GEHEIMWORT", run="durchdenken")
    for thing_ in (value, MIKA, piece("GEHEIMWORT")):
        shown = repr(thing_) + str(thing_) + f"{thing_}" + repr([thing_])
        assert not any(s in shown for s in ("GEHEIMWORT", "Mika", "Miki", "KIND_1", "2019"))


def test_l3_null_control_a_plain_dataclass_would_show_it() -> None:
    from dataclasses import make_dataclass

    assert "Mika" in repr(make_dataclass("Plain", ["name"])("Mika"))


# ---- all steps together: whatever the mix, only known words leave -----------------------------------------------

GLUE = [" ", " ", " ", "-", ", ", ". ", "\n", "\n\n", "/", "", "_", "'", ": ", "\u200b", "(", ") ", "🎉", "·"]
MIX = [
    *("Mika", "mikas", "MIKI", "Rose", "Ben", "Jürgen", "Juergens", "Oma", "Erna", "Luna"),
    *("Laura", "till", "Meiers", "Мика", "Xaver", "KIND_1", "Frau", "Herr", "Dr"),
    *("Kuchen", "am", "Sommer", "koch", "MAI", "geboren", "Geburtstag", "bitte", "Fest"),
    *("3.4.2019", "12.03.", "15", "0171", "2345678", "8:30", "Uhr", "3", "April", "2019", "a@b.example", "Weg"),
]
LISTED = re.compile(r"(mika|miki|rose|ben|j(ü|ue)rgen|erna|luna)(s|es|n|en|ens)?", re.IGNORECASE)


def test_mixed_texts_never_show_more_than_known_words() -> None:
    rng = random.Random(20261222)  # noqa: S311 - a fixed seed for a reproducible test, no secret
    for _ in range(3000):
        text = "".join(rng.choice(MIX) + rng.choice(GLUE) for _ in range(rng.randrange(1, 9)))
        result = send(text)
        if isinstance(result, NotSent):
            assert result.reason in ("empty", "health"), (text, result.reason)
            continue
        rest = plain_part(result.texts[0])
        words = re.findall(r"[^\W\d]+", rest)
        assert not any(LISTED.fullmatch(w) for w in words), (text, result.texts)
        assert all(is_known(w, True) or is_known(w.capitalize(), False) for w in words), (text, result.texts)
        assert "2019" not in rest and "2345678" not in rest and "0171" not in rest, (text, result.texts)
        reply = " ".join(p for p in re.findall(r"[A-Z]+_[0-9]+", result.texts[0]) if p[:4] not in ("EMAI", "LINK"))
        assert privacy.restore(result, [(reply, 10_000)]) is not None, (text, result.texts)


# ---- the names as roles, for the small model on this device -----------------------------------------------------

ROLES = [
    *(person(name, rolle=rolle) for name, rolle in (("Anna Muster", "elternteil"), ("Jonas Muster", "elternteil"))),
    *(person(name, rolle="kind") for name in ("Mika Muster", "Lasse Muster", "Rose Muster")),
    *(person(name, rolle="verwandte") for name in ("Oma Hilde", "Hedwig")),
    *(person(name, rolle="andere") for name in ("Frau Seidel",)),
    thing("tier", "Minka"),
    thing("einrichtung", "Kita Sonnenschein"),
]


@pytest.mark.parametrize(
    ("typed", "read"),
    [
        ("Jonas holt Mikas Jacke, anna nicht", "Elternteil holt Kinds Jacke, Elternteil nicht"),
        ("MIKA's Rad und Jonas' Rad", "Kinds Rad und Elternteils Rad"),
        ("Mikageburtstag am 3.4. um 15 Uhr", "Kindgeburtstag am 3.4. um 15 Uhr"),
        ("Minka braucht Futter", "Haustier braucht Futter"),
        ("Hilde und oma hildes Garten", "Oma und Omas Garten"),  # it stands in the name
        ("Hedwig kommt, oma Hedwig auch", "jemand kommt, Oma auch"),  # and here only in the text
        ("Frau Seidel ruft an", "jemand ruft an"),
        ("wir lassen das, Lasse kommt", "wir lassen das, Kind kommt"),
        ("die Rose blüht", "die Kind blüht"),  # the list wins, as for Claude
        ("Laura  geht in die Kita Sonnenschein, die Musters nicht", None),
    ],
)
def test_the_small_model_reads_what_the_list_says_of_a_name(typed: str, read: str | None) -> None:
    assert privacy.with_roles(ROLES)(typed) == (typed if read is None else read)
    assert privacy.with_roles(())(typed) == typed
