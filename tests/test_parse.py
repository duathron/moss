import time
from datetime import UTC, datetime

import pytest

from moss.parse import MAX_WHEN, Proposal, Unclear, parse, parse_when
from moss.scheduler import TZ

NOW = datetime(2027, 1, 15, 9, 0, tzinfo=TZ)  # Friday; 1_800_000_000 is 2027-01-15 09:00 Berlin
T = Unclear("time")


def iso(r: object) -> str:
    assert isinstance(r, datetime)
    assert r.tzinfo is TZ
    return r.isoformat()


def when(w: str, now: datetime = NOW) -> str | Unclear:
    r = parse_when(w, now)
    return r if isinstance(r, Unclear) else iso(r)


def test_now_is_the_documented_instant() -> None:
    assert int(NOW.timestamp()) == 1_800_000_000
    assert NOW.weekday() == 4


def test_unclear_is_frozen_and_typed() -> None:
    assert Unclear("time") == Unclear("time")
    assert Unclear("time") != Unclear("text")
    with pytest.raises(AttributeError):
        T.missing = "text"  # type: ignore[misc]
    assert MAX_WHEN == 64


OK_CASES = [
    # P3
    ("um 8 Uhr", "2027-01-16T08:00:00+01:00"),
    ("um 10 Uhr", "2027-01-15T10:00:00+01:00"),
    ("um 8", "2027-01-16T08:00:00+01:00"),
    # P2 / P1 (WHEN parts)
    ("heute 18:30", "2027-01-15T18:30:00+01:00"),
    ("heute um 18:30", "2027-01-15T18:30:00+01:00"),
    ("morgen um 15 Uhr", "2027-01-16T15:00:00+01:00"),
    # P4
    ("am Dienstag um 7:15", "2027-01-19T07:15:00+01:00"),
    ("Dienstag 7:15", "2027-01-19T07:15:00+01:00"),
    # P5
    ("Freitag um 10", "2027-01-15T10:00:00+01:00"),
    ("Freitag um 8", "2027-01-22T08:00:00+01:00"),
    # P6
    ("am 14.12. um 15:00", "2027-12-14T15:00:00+01:00"),  # 32 days past this year: next year (1f-a, F3)
    ("am 14.12 um 15 Uhr", "2027-12-14T15:00:00+01:00"),
    ("am 15.01. um 9:01", "2027-01-15T09:01:00+01:00"),
    # P7
    ("am 1.2.2027 um 9", "2027-02-01T09:00:00+01:00"),
    # P8
    ("in 20 Minuten", "2027-01-15T09:20:00+01:00"),
    ("in 2 Stunden", "2027-01-15T11:00:00+01:00"),
    ("in einer Stunde", "2027-01-15T10:00:00+01:00"),
    ("in 3 Tagen", "2027-01-18T09:00:00+01:00"),
    # P12 ok variant
    ("um 3 Uhr", "2027-01-16T03:00:00+01:00"),
    # P14c
    ("am 1.2.2032 um 9", "2032-02-01T09:00:00+01:00"),
    # P18 (other now below), P19
    ("übermorgen um 9", "2027-01-17T09:00:00+01:00"),
    ("uebermorgen um 9", "2027-01-17T09:00:00+01:00"),
    # P22
    ("um 8", "2027-01-16T08:00:00+01:00"),
]


@pytest.mark.parametrize(("w", "want"), OK_CASES)
def test_when_ok(w: str, want: str) -> None:
    assert when(w) == want


def test_every_weekday_name_and_order_and_case() -> None:
    days = {
        "montag": "18",
        "dienstag": "19",
        "mittwoch": "20",
        "donnerstag": "21",
        "freitag": "15",
        "samstag": "16",
        "sonntag": "17",
    }
    for name, d in days.items():
        want = f"2027-01-{d}T10:00:00+01:00"
        assert when(f"{name} um 10 Uhr") == want
        assert when(f"am {name} um 10 Uhr") == want
        assert when(f"AM {name.upper()} UM 10 UHR") == want
        assert when(f"um 10 Uhr {name}") == want
        assert when(f"um 10 Uhr am {name}") == want


def test_time_day_order_and_case() -> None:
    assert when("um 9:30 morgen") == "2027-01-16T09:30:00+01:00"
    assert when("9:30 Uhr heute") == "2027-01-15T09:30:00+01:00"
    assert when("15 Uhr am 14.12.") == "2027-12-14T15:00:00+01:00"
    assert when("um 15 Uhr 24.12.2027") == "2027-12-24T15:00:00+01:00"
    assert when("MORGEN UM 15 UHR") == "2027-01-16T15:00:00+01:00"
    assert when("Übermorgen um 9") == "2027-01-17T09:00:00+01:00"
    assert when("ÜBERMORGEN um 9") == "2027-01-17T09:00:00+01:00"
    assert when("heute um 18 Uhr") == "2027-01-15T18:00:00+01:00"
    assert when("morgen 9 Uhr") == "2027-01-16T09:00:00+01:00"
    assert when("morgen 9:05") == "2027-01-16T09:05:00+01:00"
    assert when("um 9:05 Uhr") == "2027-01-15T09:05:00+01:00"
    assert when("9:05 Uhr") == "2027-01-15T09:05:00+01:00"
    assert when("9:05") == "2027-01-15T09:05:00+01:00"
    assert when("9 Uhr") == "2027-01-16T09:00:00+01:00"
    assert when("um 09:05") == "2027-01-15T09:05:00+01:00"


def test_time_alone_is_today_only_when_strictly_ahead() -> None:
    assert when("um 9:01") == "2027-01-15T09:01:00+01:00"
    assert when("um 9 Uhr") == "2027-01-16T09:00:00+01:00"
    assert when("um 8:59") == "2027-01-16T08:59:00+01:00"
    late = datetime(2027, 1, 15, 8, 59, 59, 500000, tzinfo=TZ)
    assert when("um 9 Uhr", late) == "2027-01-15T09:00:00+01:00"


def test_day_with_time_not_ahead_is_unclear() -> None:
    assert when("heute um 9 Uhr") == T
    assert when("heute um 8:59") == T
    assert when("heute um 9:01") == "2027-01-15T09:01:00+01:00"
    assert when("heute um 8 Uhr") == T
    assert when("Freitag um 9 Uhr") == "2027-01-22T09:00:00+01:00"
    assert when("Freitag um 9:01") == "2027-01-15T09:01:00+01:00"


def test_time_bounds() -> None:
    assert when("um 0 Uhr") == "2027-01-16T00:00:00+01:00"
    assert when("um 0:00") == "2027-01-16T00:00:00+01:00"
    assert when("um 23 Uhr") == "2027-01-15T23:00:00+01:00"
    assert when("um 23:59") == "2027-01-15T23:59:00+01:00"
    assert when("um 24 Uhr") == T
    assert when("um 24:00") == T
    assert when("um 15:60") == T
    assert when("um 15:59") == "2027-01-15T15:59:00+01:00"
    assert when("um 15:99") == T
    assert when("um 99 Uhr") == T
    assert when("um 100 Uhr") == T
    assert when("um 9:5") == T
    assert when("um 9:123") == T
    assert when("um 009 Uhr") == T


def test_low_hours_need_uhr_or_minutes() -> None:
    assert when("um 3") == T
    assert when("um 0") == T
    assert when("um 5") == T
    assert when("um 05") == T
    assert when("um 6") == "2027-01-16T06:00:00+01:00"
    assert when("um 5 Uhr") == "2027-01-16T05:00:00+01:00"
    assert when("um 5:00") == "2027-01-16T05:00:00+01:00"
    assert when("um 5:30 Uhr") == "2027-01-16T05:30:00+01:00"
    assert when("um 1 Uhr") == "2027-01-16T01:00:00+01:00"
    assert when("morgen um 4") == T
    assert when("morgen um 4 Uhr") == "2027-01-16T04:00:00+01:00"
    assert when("4 Uhr") == "2027-01-16T04:00:00+01:00"
    assert when("4:00") == "2027-01-16T04:00:00+01:00"


def test_bare_number_is_no_time() -> None:
    assert when("12") == T
    assert when("morgen 9") == T
    assert when("9") == T
    assert when("9 morgen") == T
    assert when("morgen") == T  # null control: a day alone never becomes noon
    assert when("heute") == T
    assert when("Freitag") == T
    assert when("am 24.12.") == T
    assert when("übermorgen") == T


def test_rel_units_and_bounds() -> None:
    assert when("in einem Tag") == "2027-01-16T09:00:00+01:00"
    assert when("in einer Minute") == "2027-01-15T09:01:00+01:00"
    assert when("in einer Stunde") == "2027-01-15T10:00:00+01:00"
    assert when("in einem Tag") == "2027-01-16T09:00:00+01:00"
    assert when("in einem Tagen") == "2027-01-16T09:00:00+01:00"
    assert when("in 5 min") == "2027-01-15T09:05:00+01:00"
    assert when("in 5 minute") == "2027-01-15T09:05:00+01:00"
    assert when("in 5 minuten") == "2027-01-15T09:05:00+01:00"
    assert when("in 5 std") == "2027-01-15T14:00:00+01:00"
    assert when("in 5 stunde") == "2027-01-15T14:00:00+01:00"
    assert when("in 5 stunden") == "2027-01-15T14:00:00+01:00"
    assert when("in 5 tag") == "2027-01-20T09:00:00+01:00"
    assert when("in 5 tagen") == "2027-01-20T09:00:00+01:00"
    assert when("IN 5 MIN") == "2027-01-15T09:05:00+01:00"
    assert when("in 1 min") == "2027-01-15T09:01:00+01:00"
    assert when("in 1 std") == "2027-01-15T10:00:00+01:00"
    assert when("in 1 tag") == "2027-01-16T09:00:00+01:00"
    assert when("in 999 min") == "2027-01-16T01:39:00+01:00"
    assert when("in 999 std") == "2027-02-26T00:00:00+01:00"
    assert when("in 999 tag") == "2029-10-10T09:00:00+02:00"
    assert when("in 0 min") == T
    assert when("in 000 min") == T
    assert when("in 0 std") == T
    assert when("in 0 tagen") == T
    assert when("in 1000 min") == T
    assert when("in 20") == T
    assert when("in min") == T
    assert when("in 5 sekunden") == T
    assert when("in 5 wochen") == T
    assert when("in zwei Stunden") == T
    assert when("in 2,5 Stunden") == T
    assert when("in -2 Stunden") == T
    assert when("in 2  Stunden") == "2027-01-15T11:00:00+01:00"


def test_rel_one_minute_wording_pin() -> None:
    # 'minute' (singular) is a listed unit, so '1 minute' is understood
    assert when("in 1 minute") == "2027-01-15T09:01:00+01:00"


def test_rel_drops_seconds_and_micros() -> None:
    n = datetime(2027, 1, 15, 9, 0, 45, 123456, tzinfo=TZ)
    assert when("in 20 Minuten", n) == "2027-01-15T09:20:00+01:00"
    assert when("in 2 Stunden", n) == "2027-01-15T11:00:00+01:00"
    assert when("in 3 Tagen", n) == "2027-01-18T09:00:00+01:00"  # P14b
    assert when("in 1 Minute", n) == "2027-01-15T09:01:00+01:00"


def test_rel_adds_real_seconds_over_dst_P8b() -> None:
    spring = datetime(2027, 3, 28, 1, 30, tzinfo=TZ)
    r = parse_when("in 2 Stunden", spring)
    assert iso(r) == "2027-03-28T04:30:00+02:00"
    assert r.timestamp() - spring.timestamp() == 7200
    autumn = datetime(2027, 10, 31, 1, 30, tzinfo=TZ)
    assert autumn.utcoffset().total_seconds() == 7200
    r = parse_when("in 2 Stunden", autumn)
    assert iso(r) == "2027-10-31T02:30:00+01:00"
    assert r.timestamp() - autumn.timestamp() == 7200


def test_utc_now_is_converted_P8c() -> None:
    n = datetime(2027, 1, 15, 23, 30, tzinfo=UTC)
    assert when("heute um 10", n) == "2027-01-16T10:00:00+01:00"


@pytest.mark.parametrize(
    "w",
    [
        "um 24 Uhr",
        "um 15:60",
        "am 31.02.",
        "am 0.1.",
        "in 0 Minuten",
        "in 1000 Minuten",
        "um 3",
        "um 15.30",
        "am 31.02. um 9",
        "am 0.1. um 9",
        "am 1.0. um 9",
        "am 1.13. um 9",
        "am 32.1. um 9",
        "am 31.04. um 9",
        "am 100.1. um 9",
        "am 1.100. um 9",
        "am 1.1.202 um 9",
        "am 1.1.20277 um 9",
        "am 1.1.2027. um 9",
        "am 1.1.. um 9",
        "am 1..1. um 9",
        "am .1.2027 um 9",
        "am 24,12. um 9",
    ],
)
def test_P12_unclear(w: str) -> None:
    assert when(w) == T


@pytest.mark.parametrize(
    "w",
    [
        "morgen um 15 Uhr um 16 Uhr",
        "heute morgen um 9",
        "morgen in 2 Stunden",
        "morgen um 9 Uhr 30",
        "nächsten Freitag um 10",
        "am 1.2.28 um 9",
        "am 1.1.0000 um 9",
        "am 1.1.2027 um 9",
        "um 9 Uhr Uhr",
        "um um 9",
        "morgen morgen um 9",
        "morgen  um9",
        "morgenum 9",
        "morgen um 9 Uhr heute",
        "montag dienstag um 9",
        "um 9 uhr 24.12. 25.12.",
        "",
        " ",
        "um",
        "uhr",
        "am",
        "am um 9",
    ],
)
def test_P7_P13_grammar_leftovers_are_unclear(w: str) -> None:
    assert when(w) == T


def test_whitespace_collapsed_and_trimmed() -> None:
    assert when("  morgen   um \t 15  Uhr  ") == "2027-01-16T15:00:00+01:00"
    assert when("morgen\num 9") == "2027-01-16T09:00:00+01:00"
    assert when("morgen um 9 Uhr") == "2027-01-16T09:00:00+01:00"


def test_P14_dst_wall_times() -> None:
    assert when("am 28.03. um 2:30") == "2027-03-28T03:30:00+02:00"
    assert when("am 31.10. um 2:30") == "2027-10-31T02:30:00+02:00"


def test_P14b_fold_safe_compare_and_dst_days() -> None:
    n = datetime(2027, 10, 31, 2, 15, fold=1, tzinfo=TZ)
    assert n.utcoffset().total_seconds() == 3600
    assert when("um 2:30 Uhr", n) == "2027-11-01T02:30:00+01:00"
    n2 = datetime(2027, 3, 25, 2, 30, tzinfo=TZ)
    assert when("in 3 Tagen", n2) == "2027-03-28T03:30:00+02:00"
    n3 = datetime(2027, 1, 15, 9, 0, 45, tzinfo=TZ)
    assert when("in 3 Tagen", n3) == "2027-01-18T09:00:00+01:00"


def test_P14c_year_bounds_and_overflow() -> None:
    assert when("am 1.2.2033 um 9") == T
    assert when("am 1.2.2026 um 9") == T
    assert when("am 1.2.2027 um 9") == "2027-02-01T09:00:00+01:00"
    assert when("am 15.01.2027 um 9:01") == "2027-01-15T09:01:00+01:00"
    assert when("am 15.01.2027 um 9 Uhr") == T
    assert when("am 1.2.2032 um 9") == "2032-02-01T09:00:00+01:00"
    assert when("am 31.12.2032 um 9") == "2032-12-31T09:00:00+01:00"
    end = datetime(9999, 12, 31, 23, 30, tzinfo=UTC)
    assert when("um 9", end) == T
    last = datetime(9999, 12, 31, 12, 0, tzinfo=TZ)
    assert when("morgen um 9", last) == T
    assert when("in 3 Tagen", last) == T
    assert when("am 1.1. um 9", last) == T
    assert when("Montag um 10", last) == T
    assert when("um 8", last) == T


def test_P18_year_change() -> None:
    n = datetime(2027, 12, 31, 23, 30, tzinfo=TZ)
    assert when("morgen um 8", n) == "2028-01-01T08:00:00+01:00"
    assert when("am 1.1. um 8", n) == "2028-01-01T08:00:00+01:00"


def test_P18b_leap_day() -> None:
    assert when("am 29.02. um 9", datetime(2028, 3, 1, 9, 0, tzinfo=TZ)) == T
    assert when("am 29.02. um 9", datetime(2027, 3, 1, 9, 0, tzinfo=TZ)) == T
    assert when("am 29.02. um 9", datetime(2028, 1, 15, 9, 0, tzinfo=TZ)) == "2028-02-29T09:00:00+01:00"
    assert when("am 29.02.2028 um 9", NOW) == "2028-02-29T09:00:00+01:00"
    assert when("am 29.02.2029 um 9", NOW) == T


def test_P17_naive_now_raises() -> None:
    with pytest.raises(ValueError):
        parse_when("morgen um 9", datetime(2027, 1, 15, 9, 0))
    with pytest.raises(ValueError):
        parse_when("", datetime(2027, 1, 15, 9, 0))


def test_P21_when_hostile_sizes() -> None:
    cases = [
        "x" * (MAX_WHEN + 1),
        "morgen" + " " * 55 + "um 9",  # 65 chars, valid once collapsed
        "9" * 4000,
        "ﷺ" * 1365,
    ]
    for w in cases:
        best = 1.0
        for _ in range(5):
            t0 = time.perf_counter()
            r = parse_when(w, NOW)
            best = min(best, time.perf_counter() - t0)
        assert r == T
        assert best < 0.05


def test_max_when_boundary() -> None:
    ok = "morgen" + " " * 54 + "um 9"
    assert len(ok) == MAX_WHEN
    assert when(ok) == "2027-01-16T09:00:00+01:00"
    assert when(ok + " ") == T


def test_P15_unicode_digits_and_nfkc() -> None:
    assert when("um １５ Uhr") == "2027-01-15T15:00:00+01:00"
    assert when("um ١٥ Uhr") == T
    assert when("um ١٥:٣٠") == T
    assert when("um 1٥ Uhr") == T


def test_P22_parse_when_without_trigger() -> None:
    assert when("um 8") == "2027-01-16T08:00:00+01:00"
    assert when("morgen") == T
    assert when("") == T


# ---- Task 2: parse -------------------------------------------------------------------------------

X = Unclear("text")


def pr(message: str, now: datetime = NOW) -> tuple[str, str] | Unclear | None:
    r = parse(message, now)
    if r is None or isinstance(r, Unclear):
        return r
    assert isinstance(r, Proposal)
    return iso(r.at), r.text


def test_proposal_is_frozen() -> None:
    p = Proposal(NOW, "x")
    assert (p.at, p.text) == (NOW, "x")
    with pytest.raises(AttributeError):
        p.text = "y"  # type: ignore[misc]


def test_P1() -> None:
    assert pr("Erinnere mich morgen um 15 Uhr an den Zahnarzt") == ("2027-01-16T15:00:00+01:00", "den Zahnarzt")


def test_P2() -> None:
    assert pr("Erinnerung: heute 18:30 an Muster anrufen") == ("2027-01-15T18:30:00+01:00", "Muster anrufen")
    assert pr("erinnerung heute um 18:30 dass Muster anruft") == ("2027-01-15T18:30:00+01:00", "Muster anruft")


def test_P3_to_P8_through_parse() -> None:
    a = "Erinnere mich "
    assert pr(a + "um 8 Uhr an Turnbeutel") == ("2027-01-16T08:00:00+01:00", "Turnbeutel")
    assert pr(a + "um 10 Uhr an Turnbeutel") == ("2027-01-15T10:00:00+01:00", "Turnbeutel")
    assert pr(a + "um 8 an Turnbeutel") == ("2027-01-16T08:00:00+01:00", "Turnbeutel")
    assert pr(a + "am Dienstag um 7:15 an Elternabend") == ("2027-01-19T07:15:00+01:00", "Elternabend")
    assert pr(a + "Dienstag 7:15 an Elternabend") == ("2027-01-19T07:15:00+01:00", "Elternabend")
    assert pr(a + "Freitag um 10 an X") == ("2027-01-15T10:00:00+01:00", "X")
    assert pr(a + "Freitag um 8 an X") == ("2027-01-22T08:00:00+01:00", "X")
    assert pr(a + "nächsten Freitag um 10 an X") == T
    assert pr(a + "am 14.12. um 15:00 an Geschenke") == ("2027-12-14T15:00:00+01:00", "Geschenke")
    assert pr(a + "am 14.12 um 15 Uhr an Geschenke") == ("2027-12-14T15:00:00+01:00", "Geschenke")
    assert pr(a + "am 24.12. um 15:00 an Geschenke") == T  # 22 days past: a slip, a question (1f-a, F3)
    assert pr(a + "am 10.01. um 9 an X") == T  # 5 days past: a slip, a question (1f-a, F3); was next year
    assert pr(a + "am 15.01. um 9 an X") == T  # today, and 09:00 is not ahead of 09:00; was next year
    assert pr(a + "am 10.12. um 9 an X") == ("2027-12-10T09:00:00+01:00", "X")  # 36 days past: next year
    assert pr(a + "am 1.2.2027 um 9 an X") == ("2027-02-01T09:00:00+01:00", "X")
    for w in ("am 1.1.2027 um 9", "am 1.2.28 um 9", "am 1.1.0000 um 9"):
        assert pr(f"{a}{w} an X") == T
    assert pr(a + "in 20 Minuten an den Ofen") == ("2027-01-15T09:20:00+01:00", "den Ofen")
    assert pr(a + "in 2 Stunden an den Ofen") == ("2027-01-15T11:00:00+01:00", "den Ofen")
    assert pr(a + "in einer Stunde an den Ofen") == ("2027-01-15T10:00:00+01:00", "den Ofen")
    assert pr(a + "in 3 Tagen an den Ofen") == ("2027-01-18T09:00:00+01:00", "den Ofen")


def test_P8b_P8c_P14_P14b_P14c_P18_P18b_through_parse() -> None:
    spring = datetime(2027, 3, 28, 1, 30, tzinfo=TZ)
    assert pr("Erinnere mich in 2 Stunden an X", spring) == ("2027-03-28T04:30:00+02:00", "X")
    autumn = datetime(2027, 10, 31, 1, 30, tzinfo=TZ)
    assert pr("Erinnere mich in 2 Stunden an X", autumn) == ("2027-10-31T02:30:00+01:00", "X")
    utc = datetime(2027, 1, 15, 23, 30, tzinfo=UTC)
    assert pr("Erinnere mich heute um 10 an X", utc) == ("2027-01-16T10:00:00+01:00", "X")
    assert pr("Erinnere mich am 28.03. um 2:30 an X") == ("2027-03-28T03:30:00+02:00", "X")
    assert pr("Erinnere mich am 31.10. um 2:30 an X") == ("2027-10-31T02:30:00+02:00", "X")
    fold = datetime(2027, 10, 31, 2, 15, fold=1, tzinfo=TZ)
    assert pr("Erinnere mich um 2:30 Uhr an X", fold) == ("2027-11-01T02:30:00+01:00", "X")
    assert pr("Erinnere mich in 3 Tagen an X", datetime(2027, 3, 25, 2, 30, tzinfo=TZ)) == (
        "2027-03-28T03:30:00+02:00",
        "X",
    )
    assert pr("Erinnere mich in 3 Tagen an X", datetime(2027, 1, 15, 9, 0, 45, tzinfo=TZ)) == (
        "2027-01-18T09:00:00+01:00",
        "X",
    )
    assert pr("Erinnere mich am 1.2.2032 um 9 an X") == ("2032-02-01T09:00:00+01:00", "X")
    assert pr("Erinnere mich am 1.2.2033 um 9 an X") == T
    assert pr("Erinnere mich um 9 an X", datetime(9999, 12, 31, 23, 30, tzinfo=UTC)) == T
    new_year = datetime(2027, 12, 31, 23, 30, tzinfo=TZ)
    assert pr("Erinnere mich morgen um 8 an X", new_year) == ("2028-01-01T08:00:00+01:00", "X")
    assert pr("Erinnere mich am 1.1. um 8 an X", new_year) == ("2028-01-01T08:00:00+01:00", "X")
    leap = "Erinnere mich am 29.02. um 9 an X"
    assert pr(leap, datetime(2028, 3, 1, 9, 0, tzinfo=TZ)) == T
    assert pr(leap, datetime(2027, 3, 1, 9, 0, tzinfo=TZ)) == T
    assert pr(leap, datetime(2028, 1, 15, 9, 0, tzinfo=TZ)) == ("2028-02-29T09:00:00+01:00", "X")


@pytest.mark.parametrize(
    "m",
    ["Erinnere mich morgen an den Müll", "Erinnere mich an den Müll", "Erinnere mich an den Müll morgen um 9"],
)
def test_P9(m: str) -> None:
    assert pr(m) == T


@pytest.mark.parametrize(
    "m",
    [
        "Erinnere mich morgen um 15 Uhr",
        "Erinnere mich morgen um 15 Uhr an",
        "Erinnere mich morgen um 15 Uhr dass",
        "Erinnere mich morgen um 15 Uhr an  .",
        "Erinnere mich morgen um 15 Uhr an !",
        "Erinnere mich morgen um 15 Uhr daran, dass",
        "Erinnere mich morgen um 15 Uhr an   ",
    ],
)
def test_P10(m: str) -> None:
    assert pr(m) == X


def test_P10b() -> None:
    assert pr("Erinnere mich morgen um 9 an Zahnarzt .") == ("2027-01-16T09:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere  mich, morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnerung:morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Bitte, erinnere mich morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnerung, morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnerung,morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("erinner mich morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich: morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 an X!") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 an X.") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 an X..") == ("2027-01-16T09:00:00+01:00", "X.")
    assert pr("Erinnere mich morgen um 9 an X?") == ("2027-01-16T09:00:00+01:00", "X?")
    assert pr("  Erinnere mich morgen um 9 an X  ") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9  an   Zahnarzt") == ("2027-01-16T09:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere mich\tmorgen um 9\tan\nX") == ("2027-01-16T09:00:00+01:00", "X")


@pytest.mark.parametrize(
    "m",
    [
        "Erinnere mich 12 an Eier",
        "Erinnere mich morgen 9 an X",
        "Erinnere mich morgen um 9 Zahnarzt anrufen",
        "Erinnere mich",
        "Erinnerung",
        "Erinnere mich an",
        "Erinnere mich morgen um 9 Uhr, an X",
        "Erinnere mich morgen anum 9 an X",
        "Erinnere mich morgen um 9 Uhr bei X",
    ],
)
def test_P10c(m: str) -> None:
    assert pr(m) == T


@pytest.mark.parametrize(
    "m",
    [
        "Wann kommt der Bus?",
        "Hilfe",
        "",
        "   ",
        "Zahnarzt morgen 15 Uhr",
        "Kannst du mich morgen erinnern",
        "Erinnerungen morgen um 9 an X",
        "Erinnerungsdienst morgen um 9 an X",
        "Erinnere mir morgen um 9 an X",
        "Erinnere mich.morgen um 9 an X",
        "Erinnermich morgen um 9 an X",
        "Ich möchte eine Erinnerung morgen um 9 an X",
        "Bitte, bitte erinnere mich morgen um 9 an X",
        "Bitteerinnere mich morgen um 9 an X",
    ],
)
def test_P11_none(m: str) -> None:
    assert pr(m) is None


def test_P11_bitte_alone_is_a_trigger_only_with_a_word() -> None:
    assert pr("Bitte Erinnerung morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Bitte erinnere mich") == T
    assert pr("Erinnere mich: ") == T


@pytest.mark.parametrize(
    "w",
    ["um 24 Uhr", "um 15:60", "am 31.02.", "am 0.1.", "in 0 Minuten", "in 1000 Minuten", "um 3", "um 15.30"],
)
def test_P12_through_parse(w: str) -> None:
    assert pr(f"Erinnere mich {w} an X") == T
    assert pr("Erinnere mich um 3 Uhr an X") == ("2027-01-16T03:00:00+01:00", "X")


@pytest.mark.parametrize(
    "w",
    [
        "morgen um 15 Uhr um 16 Uhr",
        "heute morgen um 9",
        "morgen in 2 Stunden",
        "morgen um 9 Uhr 30",
    ],
)
def test_P13_through_parse(w: str) -> None:
    assert pr(f"Erinnere mich {w} an X") == T


def test_P15() -> None:
    assert pr("ERINNERE MICH MORGEN UM 15 UHR AN Zahnarzt") == ("2027-01-16T15:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere mich morgen um 15 Uhr AN Zahnarzt") == ("2027-01-16T15:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere mich morgen um 15 Uhr DASS Zahnarzt") == ("2027-01-16T15:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere mich morgen um 15 Uhr DARAN, DASS Zahnarzt") == ("2027-01-16T15:00:00+01:00", "Zahnarzt")
    assert pr("Erinnere mich um \uff11\uff15 Uhr an X") == ("2027-01-15T15:00:00+01:00", "X")
    assert pr("Erinnere mich um \u0661\u0665 Uhr an X") == T
    assert pr("Bitte erinnere mich morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("BITTE, ERINNERE MICH morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("ERINNERUNG morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("ERINNER MICH morgen um 9 an X") == ("2027-01-16T09:00:00+01:00", "X")


def test_P16_text_is_verbatim_and_not_searched() -> None:
    assert pr("Erinnere mich morgen um 9 an Guten Morgen sagen") == ("2027-01-16T09:00:00+01:00", "Guten Morgen sagen")
    assert pr("Erinnere mich um 15 Uhr an Mittwoch-Treffen") == ("2027-01-15T15:00:00+01:00", "Mittwoch-Treffen")
    assert pr("Erinnere mich morgen um 9 an Maßnahmen für Straße") == (
        "2027-01-16T09:00:00+01:00",
        "Maßnahmen für Straße",
    )
    assert pr("Erinnere mich morgen um 9 an H\u2082O \u00bd m\u00b2") == (
        "2027-01-16T09:00:00+01:00",
        "H\u2082O \u00bd m\u00b2",
    )
    assert pr("Erinnere mich morgen um 9 an Anruf an Muster dass morgen") == (
        "2027-01-16T09:00:00+01:00",
        "Anruf an Muster dass morgen",
    )


def test_P16b() -> None:
    assert pr("Erinnere mich morgen um 9 daran, dass X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 daran dass X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 an zu Hause anrufen") == ("2027-01-16T09:00:00+01:00", "zu Hause anrufen")
    assert pr("Erinnere mich morgen um 9 dass X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 daran,   dass X") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Erinnere mich morgen um 9 daran, an X") == T  # 'daran,' alone is not a connector word
    assert pr("Erinnere mich morgen um 9 dasselbe X") == T
    assert pr("Erinnere mich morgen um 9 anrufen X") == T
    assert pr("Erinnere mich morgen um 9 Zahnarzt dass X") == T
    assert pr("Erinnere mich morgen um 9 X an") == T


def test_P17_parse_naive_now_raises() -> None:
    n = datetime(2027, 1, 15, 9, 0)
    for m in ("Erinnere mich morgen um 9 an X", "Hilfe", ""):
        with pytest.raises(ValueError):
            parse(m, n)


def test_P20_text_refused_by_text_ok() -> None:
    base = "Erinnere mich morgen um 9 an "
    assert pr(base + "x" * 500) == ("2027-01-16T09:00:00+01:00", "x" * 500)
    assert pr(base + "x" * 501) == X
    assert pr(base + "a\u202eb") == X
    assert pr(base + "a\u200bb") == X
    assert pr(base + "a\u00a0b") == X
    assert pr(base + "a\x00b") == X
    assert pr(base + "   X   ") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr(base + "X ! ") == ("2027-01-16T09:00:00+01:00", "X")
    assert pr(base + "x" * 500 + ".") == ("2027-01-16T09:00:00+01:00", "x" * 500)


def test_P21_hostile_sizes_through_parse() -> None:
    pre = "Erinnere mich "
    msgs = [
        pre + "x" * (MAX_WHEN + 1) + " an X",
        pre + "9" * 4000 + " an X",
        pre + "\ufdfa" * 1365 + " an X",
        (pre + "9" * 4000 + " an X")[:4096],
        pre + " " * 4000 + "morgen um 9 an X",
    ]
    for m in msgs:
        best = 1.0
        for _ in range(5):
            t0 = time.perf_counter()
            r = parse(m, NOW)
            best = min(best, time.perf_counter() - t0)
        assert best < 0.05
        assert r == T or (isinstance(r, Proposal) and r.text == "X")
    assert parse(msgs[0], NOW) == T
    assert parse(msgs[1], NOW) == T
    assert parse(msgs[2], NOW) == T
    assert parse(msgs[4], NOW) == Proposal(datetime(2027, 1, 16, 9, 0, tzinfo=TZ), "X")


# ---- sweep witnesses: neighbours of every word set stay unclear ------------------------------------


@pytest.mark.parametrize(
    "w",
    [
        "gestern um 9",
        "vorgestern um 9",
        "wochenende um 9",
        "am wochenende um 9",
        "werktag um 9",
        "in 5 sekunde",
        "in 5 sekunden",
        "in 5 sek",
        "in 5 h",
        "in 1 woche",
        "in 2 wochen",
        "in 1 monat",
        "in einen Tag",
        "um 9 gestern",
        "9uhr",
        "um 9uhr",
        "morgen um 9uhr",
        "um9 Uhr",
        "am1.2. um 9",
        "am 1.2.um 9",
        "am 1.2x um 9",
        "am 1.2x2027 um 9",
        "am 1.2.2027x um 9",
        "am1.2.2027 um 9",
    ],
)
def test_neighbouring_words_and_glue_are_unclear(w: str) -> None:
    assert when(w) == T


def test_digits_nine_are_accepted_everywhere() -> None:
    assert when("am 1.9. um 9") == "2027-09-01T09:00:00+02:00"
    assert when("am 9.9. um 9:09") == "2027-09-09T09:09:00+02:00"
    assert when("am 9.12. um 19:59") == "2027-12-09T19:59:00+01:00"
    assert when("am 1.2.2029 um 9") == "2029-02-01T09:00:00+01:00"
    assert when("am 1.2.2030 um 19") == "2030-02-01T19:00:00+01:00"
    assert when("am 1.2.2031 um 9") == "2031-02-01T09:00:00+01:00"
    assert when("am 9.2.2027 um 9") == "2027-02-09T09:00:00+01:00"


def test_rel_at_the_end_of_time_is_unclear() -> None:
    last = datetime(9999, 12, 31, 23, 0, tzinfo=TZ)
    assert when("in 2 Stunden", last) == T
    assert when("in 30 Minuten", last) == "9999-12-31T23:30:00+01:00"
    assert when("in 90 Minuten", last) == T


@pytest.mark.parametrize(
    "m",
    [
        "Erinnere uns morgen um 9 an X",
        "Merke dir morgen um 9 an X",
        "Erinnern morgen um 9 an X",
        "Bitte erinnere uns morgen um 9 an X",
    ],
)
def test_neighbouring_trigger_words_are_none(m: str) -> None:
    assert pr(m) is None


def test_trigger_spacing_and_separators() -> None:
    ok = ("2027-01-16T09:00:00+01:00", "X")
    assert pr("Bitte  erinnere mich morgen um 9 an X") == ok
    assert pr("Bitte,  erinnere mich morgen um 9 an X") == ok
    assert pr("erinner  mich morgen um 9 an X") == ok
    assert pr("erinnere  mich morgen um 9 an X") == ok
    assert pr("Erinnerung  morgen um 9 an X") == ok
    assert pr("Erinnerung;morgen um 9 an X") is None
    assert pr("Erinnerung.morgen um 9 an X") is None
    assert pr("Bitteerinnere mich morgen um 9 an X") is None
    assert pr("Bitte,erinnere mich morgen um 9 an X") is None
    assert pr("Erinnerung :morgen um 9 an X") == T  # a space then ':' leaves ':' in WHEN


@pytest.mark.parametrize(
    "m",
    [
        "Erinnere mich morgen um 9 zu Hause anrufen",
        "Erinnere mich morgen um 9 für Muster X",
        "Erinnere mich morgen um 9 fuer Muster X",
        "Erinnere mich morgen um 9 weil X",
        "Erinnere mich morgen um 9 Uhran X",
        "Erinnere mich morgen um 9 Uhr Plan X",
        "Erinnere mich morgen um 9 Uhrdass X",
        "Erinnere mich morgen um 9 an:X",
    ],
)
def test_neighbouring_connectors_are_unclear(m: str) -> None:
    assert pr(m) == T


def test_connector_cut_is_at_the_first_whole_word() -> None:
    ok = ("2027-01-16T09:00:00+01:00", "Mann an Muster")
    assert pr("Erinnere mich morgen um 9 an Mann an Muster") == ok
    assert pr("Erinnere mich morgen um 9 dass Mann an Muster") == ok
    assert pr("Erinnere mich morgen um 9 an dass X") == ("2027-01-16T09:00:00+01:00", "dass X")
    assert pr("Erinnere mich morgen um 9 dass an X") == ("2027-01-16T09:00:00+01:00", "an X")


def test_leading_zero_runs_do_not_widen_the_fields() -> None:
    assert when("am 001.2. um 9") == T
    assert when("am 1.002. um 9") == T
    assert when("in 0005 Minuten") == T
    assert when("um 009:05") == T
    assert when("am 01.02.2027 um 09:05") == "2027-02-01T09:05:00+01:00"


def test_result_does_not_depend_on_the_machine_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    for zone in ("Pacific/Auckland", "America/Los_Angeles"):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        try:
            assert when("morgen um 15 Uhr") == "2027-01-16T15:00:00+01:00"
            assert when("am 28.03. um 2:30") == "2027-03-28T03:30:00+02:00"
            assert when("Dienstag 7:15") == "2027-01-19T07:15:00+01:00"
            assert when("in 3 Tagen") == "2027-01-18T09:00:00+01:00"
        finally:
            monkeypatch.undo()
            time.tzset()


def test_c21_residual_r_1c1_8() -> None:
    assert parse("Erinnert mich morgen um 9 an X", NOW) is None
    assert parse_when("in 3 Tage", NOW) == Unclear("time")
