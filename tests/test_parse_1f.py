"""Part 1f-a: times of day, `halb`, month names, `gestern`, and the bare `später` rounded to the full minute.

`jetzt` is Fr 2027-01-15 10:00 (as in `golden_parse.json`) unless a row names another. Every expected value is written
here from the target table of the plan, never computed with the code under test. Rows T1 to T7, T10 and T13; the
sentences with the model are in `test_brain_1f.py`, the vocabulary rows in `test_brain_vocab.py`.
"""

from datetime import datetime

import pytest

from moss.parse import MAX_YEAR_AHEAD, Proposal, Unclear, parse, parse_when, snooze
from moss.scheduler import TZ

NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)  # Friday
ASK = Unclear("time")


def at(day: str, clock: str, offset: str = "+01:00") -> str:
    return f"{day}T{clock}:00{offset}"


def when(w: str, now: datetime = NOW) -> str | Unclear:
    got = parse_when(w, now)
    if isinstance(got, Unclear):
        return got
    assert got.tzinfo is TZ
    return got.isoformat()


def local(day: str, clock: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=TZ)


# ---- T1: a time of day alone (the default of the word is an assumption, F1) ---------------------------------------


@pytest.mark.parametrize(
    ("w", "want"),
    [
        ("MORGEN FRÜH", at("2027-01-16", "08:00")),
        ("morgen frueh", at("2027-01-16", "08:00")),
        ("heute Abend", at("2027-01-15", "18:00")),
    ],
)
def test_t1_a_day_and_a_time_of_day_alone_offer_the_default_of_the_word(w: str, want: str) -> None:
    assert when(w) == want


@pytest.mark.parametrize(
    "w",
    [
        "abends",
        "Freitag früh",
        "morgen mittags",
    ],
)
def test_t1_no_default_without_a_day_word_or_for_a_word_without_one(w: str) -> None:
    assert when(w) == ASK


def test_t1_the_default_is_a_time_of_the_chosen_day_through_the_whole_sentence() -> None:
    got = parse("Erinnere mich morgen früh an den Zahnarzt", NOW)
    assert got == Proposal(local("2027-01-16", "08:00"), "den Zahnarzt")
    got = parse("Erinnere mich heute Abend daran, dass die Tonne raus muss", NOW)
    assert got == Proposal(local("2027-01-15", "18:00"), "die Tonne raus muss")


# ---- T2: a time of day with a clock time, both orders --------------------------------------------------------------


@pytest.mark.parametrize(
    ("w", "want"),
    [
        ("morgen abends um 8:30", at("2027-01-16", "20:30")),
        ("morgen Abend um 20 Uhr", at("2027-01-16", "20:00")),
        ("morgen nachmittags um 3 Uhr", at("2027-01-16", "15:00")),
    ],
)
def test_t2_a_time_of_day_with_a_clock_time(w: str, want: str) -> None:
    assert when(w) == want


@pytest.mark.parametrize(
    "w",
    [
        "morgen früh um 15 Uhr",  # a contradiction
        "morgen Abend um 7 Uhr früh",
        "morgen Abend um 12",  # noon or midnight
    ],
)
def test_t2_what_is_no_clear_time_of_day_asks(w: str) -> None:
    assert when(w) == ASK


def test_t2_a_clock_time_that_is_past_today_rolls_only_without_a_day() -> None:
    late = datetime(2027, 1, 15, 21, 0, tzinfo=TZ)
    assert when("abends um 8 Uhr", late) == at("2027-01-16", "20:00")
    assert when("um 8 abends", late) == at("2027-01-16", "20:00")
    assert when("heute um 8 abends", late) == ASK
    assert when("heute Abend um 8", late) == ASK


# ---- T3: never in the past, "heute" never rolls ---------------------------------------------------------------------

TODAY_PHRASES = [
    "heute früh",
    "heute Abend",
    "heute früh um 7 Uhr",
    "heute früh um 7:30",
    "heute Abend um 8",
    "heute um 8 abends",
    "heute halb acht abends",
    "heute um halb acht",
    "heute halb 8",
    "heute nachmittags um 3 Uhr",
]


@pytest.mark.parametrize("hour", [0, 9, 23])
def test_t3_no_offer_is_in_the_past_and_today_never_rolls(hour: int) -> None:
    now = datetime(2027, 1, 15, hour, 0, tzinfo=TZ)
    for w in TODAY_PHRASES:
        got = parse_when(w, now)
        if isinstance(got, Unclear):
            continue
        assert got.timestamp() > now.timestamp(), (w, hour)
        assert got.date() == now.date(), (w, hour)


@pytest.mark.parametrize(
    ("hour", "want"),
    [
        (7, at("2027-01-15", "08:00")),
        (8, ASK),  # 08:00 sharp is not ahead of 08:00
    ],
)
def test_t3_heute_frueh_is_offered_only_before_its_time(hour: int, want: str | Unclear) -> None:
    now = datetime(2027, 1, 15, hour, 0, tzinfo=TZ)
    assert when("heute früh", now) == (want if want is ASK else want)


@pytest.mark.parametrize(
    ("hour", "want"),
    [
        (17, at("2027-01-15", "18:00")),
        (18, ASK),
    ],
)
def test_t3_heute_abend_is_offered_only_before_eighteen_hundred(hour: int, want: str | Unclear) -> None:
    now = datetime(2027, 1, 15, hour, 0, tzinfo=TZ)
    assert when("heute Abend", now) == want


# ---- T4: the ambiguous stays a question -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "w",
    [
        "nachts",
        "Samstagabend um 8",
    ],
)
def test_t4_the_ambiguous_asks(w: str) -> None:
    assert when(w) == ASK


def test_t4_morgen_read_as_a_time_of_day_after_heute_is_never_offered() -> None:
    # `morgen` after `heute` could mean "this morning" (past or 08:00) or "tomorrow": the grammar reads neither
    for w in ("heute morgen", "heute morgen um 11", "heute Morgen um 9 Uhr", "heute früh morgen"):
        assert when(w) == ASK


# ---- T5: `halb N` is (N-1):30 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("w", "want"),
    [
        ("halb acht", at("2027-01-16", "07:30")),
        ("um halb zwoelf", at("2027-01-15", "11:30")),
        ("morgen halb drei nachmittags", at("2027-01-16", "14:30")),
    ],
)
def test_t5_halb_n_is_n_minus_one_thirty(w: str, want: str) -> None:
    assert when(w) == want


@pytest.mark.parametrize(
    "w",
    [
        "halb drei",
        "viertel acht",
        "viertel vor 8",
    ],
)
def test_t5_what_is_no_clear_half_asks(w: str) -> None:
    assert when(w) == ASK


@pytest.mark.parametrize(
    ("n", "want"),
    [
        (5, ASK),
        (6, at("2027-01-16", "05:30")),
        (12, at("2027-01-15", "11:30")),
        (13, ASK),
    ],
)
def test_t5_the_borders_of_n(n: int, want: str | Unclear) -> None:
    assert when(f"halb {n}") == want
    assert when(f"um halb {n}") == want


@pytest.mark.parametrize(
    ("n", "want"),
    [
        (2, at("2027-01-16", "01:30")),
        (13, ASK),
    ],
)
def test_t5_with_a_morning_word_the_twelve_hour_rule_is_resolved(n: int, want: str | Unclear) -> None:
    assert when(f"morgen halb {n} früh") == want


# ---- T6: month names ------------------------------------------------------------------------------------------------

# at `jetzt` NOW every month name below lies ahead: the 20th of that month of 2027


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("Januar", at("2027-01-20", "09:00")),
        ("Maerz", at("2027-03-20", "09:00")),
        ("Mai", at("2027-05-20", "09:00", "+02:00")),
        ("Sept.", at("2027-09-20", "09:00", "+02:00")),
        ("Dez.", at("2027-12-10", "09:00")),
    ],
)
def test_t6_every_month_name_reads_as_its_own_month(name: str, want: str) -> None:
    # the 20th of each month of 2027 (the 10th of December), `jetzt` 2027-01-15
    day = 10 if name.lower().startswith("dez") else 20  # the 20 December of last year is 26 days past: a question
    assert when(f"am {day}. {name} um 9 Uhr", NOW) == want
    assert when(f"{day}. {name} um 9 Uhr", NOW) == want


@pytest.mark.parametrize(
    ("w", "want"),
    [
        ("am 20. Januar 9 Uhr", at("2027-01-20", "09:00")),
        ("um 9 Uhr 20. Januar", at("2027-01-20", "09:00")),
        ("am 3. Januar 2032 um 9 Uhr", at("2032-01-03", "09:00")),
    ],
)
def test_t6_a_month_name_date_with_a_time(w: str, want: str) -> None:
    assert when(w) == want


@pytest.mark.parametrize(
    "w",
    [
        "am 3. Januar 2033 um 9 Uhr",  # more than MAX_YEAR_AHEAD
        "am 20. Januar",  # no time
        "am 30. Februar um 9 Uhr",
    ],
)
def test_t6_what_is_no_clear_date_asks(w: str) -> None:
    assert when(w) == ASK


def test_t6_leap_day_two_ways() -> None:
    assert when("am 29. Februar um 9", datetime(2028, 1, 15, 9, 0, tzinfo=TZ)) == at("2028-02-29", "09:00")
    assert when("am 29. Februar um 9", datetime(2027, 3, 1, 9, 0, tzinfo=TZ)) == ASK
    assert when("am 29. Februar 2028 um 9", NOW) == at("2028-02-29", "09:00")
    assert when("am 29. Februar 2029 um 9", NOW) == ASK


def test_t6_the_year_bound_is_the_named_constant() -> None:
    assert MAX_YEAR_AHEAD == 5
    last = NOW.year + MAX_YEAR_AHEAD
    assert when(f"am 3. Januar {last} um 9 Uhr") == at(f"{last}-01-03", "09:00")
    assert when(f"am 3. Januar {last + 1} um 9 Uhr") == ASK
    assert when(f"3.1.{last + 1} um 9") == ASK


def test_t6_through_the_whole_sentence() -> None:
    got = parse("Erinnere mich am 20. Januar um 9 Uhr an den Zahnarzt", NOW)
    assert got == Proposal(local("2027-01-20", "09:00"), "den Zahnarzt")
    assert parse("Erinnere mich am 3. Januar um 9 Uhr an den Zahnarzt", NOW) == ASK
    assert parse("Erinnere mich am 20. Januar an den Zahnarzt", NOW) == ASK


# ---- T6b: one rule for `d.m.` and a month name: a date without a year that is past -----------------------------------

FORMS = [
    ("am 1. Januar um 9 Uhr", "am 1. Januar"),
    ("1.1. um 9", "1.1."),
]


@pytest.mark.parametrize("w", [FORMS[0][0]])
@pytest.mark.parametrize(
    ("jetzt", "want"),
    [
        ("2027-01-02T10:00", ASK),  # 1 day past
        ("2027-01-28T10:00", ASK),  # 27 days past
        ("2027-01-29T10:00", at("2028-01-01", "09:00")),  # 28 days past: next year
        ("2027-12-31T10:00", at("2028-01-01", "09:00")),  # ahead the next day only because 2027 is long gone
    ],
)
def test_t6b_a_past_date_without_a_year_is_a_question_for_less_than_28_days(
    w: str, jetzt: str, want: str | Unclear
) -> None:
    assert when(w, local(*jetzt.split("T"))) == want


@pytest.mark.parametrize("w", ["am 15. Januar um 9 Uhr", "am 15.01. um 9"])
def test_t6b_today_with_a_time_that_is_past_is_a_question_never_next_year(w: str) -> None:
    assert when(w, NOW) == ASK  # 10:00 is past 09:00 today
    assert when(w, datetime(2027, 1, 15, 8, 59, tzinfo=TZ)) == at("2027-01-15", "09:00")
    assert when(w, datetime(2027, 1, 15, 9, 0, tzinfo=TZ)) == ASK  # 09:00 sharp is not ahead


def test_t6b_both_forms_give_the_same_answer_on_a_sweep_of_days() -> None:
    # the one function behind both: the same date in both spellings, every day of a year, one answer
    for ordinal in range(0, 366, 7):
        now = datetime.fromordinal(datetime(2027, 1, 1).toordinal() + ordinal).replace(hour=10, tzinfo=TZ)
        for day, month, name in ((1, 1, "Januar"), (20, 12, "Dezember"), (10, 6, "Juni"), (28, 2, "Februar")):
            by_name = when(f"am {day}. {name} um 9 Uhr", now)
            by_dots = when(f"am {day}.{month}. um 9 Uhr", now)
            assert by_name == by_dots, (ordinal, day, name)


# ---- T7: past day words ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "w",
    [
        "vorgestern um 23 Uhr",
        "gestern Abend um 11",
    ],
)
def test_t7_a_past_day_asks_and_is_never_an_offer(w: str) -> None:
    assert when(w) == ASK
    assert parse(f"Erinnere mich {w} an X", NOW) == ASK


# ---- T10: the bare `später` falls due at the full minute ---------------------------------------------------------


@pytest.mark.parametrize(
    ("jetzt", "want"),
    [
        ("2027-01-15T09:00:59", at("2027-01-15", "09:30")),
        ("2027-01-15T23:59:30", at("2027-01-16", "00:29")),
    ],
)
def test_t10_bare_later_is_thirty_minutes_from_the_minute_start(jetzt: str, want: str) -> None:
    now = datetime.fromisoformat(jetzt).replace(tzinfo=TZ)
    got = snooze("später", now)
    assert isinstance(got, datetime)
    assert got.isoformat() == want
    assert got.second == 0
    assert got.microsecond == 0


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("später 20 min", at("2027-01-15", "09:20")),
        ("später in 2 Stunden", at("2027-01-15", "11:00")),
    ],
)
def test_t10_the_paths_with_a_duration_are_unchanged(text: str, want: str) -> None:
    now = datetime(2027, 1, 15, 9, 0, 59, tzinfo=TZ)
    got = snooze(text, now)
    assert isinstance(got, datetime)
    assert got.isoformat() == want


def test_t10_across_the_spring_gap_and_the_double_hour() -> None:
    before = datetime(2027, 3, 28, 1, 45, 20, tzinfo=TZ)  # 00:45:20 UTC, the clocks jump at 01:00 UTC
    got = snooze("später", before)
    assert isinstance(got, datetime)
    assert got.isoformat() == "2027-03-28T03:15:00+02:00"
    autumn = datetime(2027, 10, 31, 2, 45, 20, fold=0, tzinfo=TZ)  # still summer time
    got = snooze("später", autumn)
    assert isinstance(got, datetime)
    assert got.isoformat() == "2027-10-31T02:15:00+01:00"


# ---- T13: wall times in the spring gap and the double hour go through `_wall` ----------------------------------------

SPRING = datetime(2027, 3, 27, 10, 0, tzinfo=TZ)  # the clocks jump from 02:00 to 03:00 on 2027-03-28
AUTUMN = datetime(2027, 10, 30, 10, 0, tzinfo=TZ)  # 02:00 to 03:00 summer time happens twice on 2027-10-31


@pytest.mark.parametrize("w", ["morgen halb drei früh"])
def test_t13_a_time_of_day_in_the_spring_gap_moves_forward(w: str) -> None:
    assert when(w, SPRING) == "2027-03-28T03:30:00+02:00"


def test_t13_an_evening_and_a_half_on_those_days_keep_their_offsets() -> None:
    assert when("morgen Abend um 8", SPRING) == "2027-03-28T20:00:00+02:00"
    assert when("morgen halb acht abends", SPRING) == "2027-03-28T19:30:00+02:00"
    assert when("morgen Abend um 8", AUTUMN) == "2027-10-31T20:00:00+01:00"
    assert when("morgen halb acht abends", AUTUMN) == "2027-10-31T19:30:00+01:00"
    assert when("am 28. März um 2:30", datetime(2027, 3, 1, 10, 0, tzinfo=TZ)) == "2027-03-28T03:30:00+02:00"
    assert when("am 31. Oktober um 2:30", datetime(2027, 10, 1, 10, 0, tzinfo=TZ)) == "2027-10-31T02:30:00+02:00"


# ---- F2: `morgen` + a part of day without a clock time is Ask in the small hours (before 04:00) --------------------


def _at(clock: str) -> datetime:
    return datetime.fromisoformat(f"2027-01-15T{clock}").replace(tzinfo=TZ)


def test_f2_null_controls_heute_and_explicit_clock_times_are_unchanged_at_night() -> None:
    assert parse_when("heute früh", _at("00:30")) == _at("08:00")
    assert parse_when("morgen um 8", _at("00:30")) == _at("08:00").replace(day=16)
    assert parse_when("morgen früh um 7", _at("00:30")) == Unclear("time")  # since fix r3 (H2): a morning word asks too


def test_f2_the_switch_off_is_ask_and_the_switch_on_is_the_default() -> None:
    assert parse_when("morgen früh", _at("10:00"), default_clock=False) == Unclear("time")
    assert parse_when("morgen früh um 7", _at("10:00"), default_clock=False) == _at("07:00").replace(day=16)


# ---- G1: the small-hours rule follows the offset of the day word (morgen, übermorgen), not a word -----------------

FUTURE_DEFAULT = [
    "übermorgen früh",
]


@pytest.mark.parametrize("phrase", FUTURE_DEFAULT)
def test_g1_a_future_day_word_with_a_default_time_is_ask_before_four(phrase: str) -> None:
    assert parse_when(phrase, _at("03:59")) == Unclear("time")


@pytest.mark.parametrize("phrase", FUTURE_DEFAULT)
def test_g1_a_future_day_word_with_a_default_time_is_an_offer_from_four(phrase: str) -> None:
    assert isinstance(parse_when(phrase, _at("04:00")), datetime)


@pytest.mark.parametrize("phrase", ["Morgen früh", "ÜBERMORGEN ABEND"])
def test_g1_the_rule_ignores_the_case_of_the_day_word(phrase: str) -> None:
    assert parse_when(phrase, _at("00:30")) == Unclear("time")
    assert isinstance(parse_when(phrase, _at("04:00")), datetime)


# ---- H2: before 04:00 a later day word + a morning word is Ask also with a clock time -----------------------------

H2_PHRASES = [
    "morgen früh 7 Uhr",
]


@pytest.mark.parametrize("phrase", H2_PHRASES)
def test_h2_a_later_day_and_a_morning_word_with_a_clock_time_is_ask_before_four(phrase: str) -> None:
    assert parse_when(phrase, _at("03:00")) == Unclear("time")
    assert parse_when(phrase, _at("03:59")) == Unclear("time")


def test_h2_null_controls_unchanged_phrases_at_night() -> None:
    at = _at("03:00")
    assert parse_when("morgen um 7", at) == _at("07:00").replace(day=16)  # no morning word: main behaviour
    assert parse_when("morgen Abend um 8", at) == _at("20:00").replace(day=16)  # an evening word
    assert parse_when("früh um 7", at) == _at("07:00")  # no day word: today
    assert parse_when("heute früh um 7", at) == _at("07:00")  # offset 0


# ---- fix r4 A: the edges of the hour ranges of a part of day (pins for the sweep survivors) -----------------------

NIGHT_NOW = datetime(2026, 12, 14, 0, 30, tzinfo=TZ)


def _day14(clock: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-14T{clock}").replace(tzinfo=TZ)


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("heute nachmittags 17 Uhr", "17:00"),  # upper edge of the 24-hour form
        ("heute abends 23 Uhr", "23:00"),  # upper edge of the evening
    ],
)
def test_r4_the_edges_of_the_hours_of_a_part_of_day_are_read(phrase: str, expected: str) -> None:
    assert parse_when(phrase, NIGHT_NOW) == _day14(expected)


@pytest.mark.parametrize(
    "phrase",
    [
        "heute nachmittags 18 Uhr",  # one past the upper edge (83ffca4: Ask)
        "heute abends 4 Uhr",  # one below the evening (83ffca4: Ask)
    ],
)
def test_r4_one_past_each_edge_is_ask(phrase: str) -> None:
    assert parse_when(phrase, NIGHT_NOW) == Unclear("time")


# ---- fix r4 B: H2 with every morning word, not only `früh` -------------------------------------------------------


@pytest.mark.parametrize("phrase", ["morgen morgens um 7", "morgen frueh um 7"])
def test_r4_h2_every_morning_word_asks_before_four_and_offers_from_four(phrase: str) -> None:
    assert parse_when(phrase, _at("03:00")) == Unclear("time")
    assert isinstance(parse_when(phrase, _at("04:00")), datetime)
