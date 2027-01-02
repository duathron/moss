"""Part W13-1: the one reader for the days and clock times in the words of a parent (`when`)."""

from datetime import date, datetime, time

import pytest

from moss import when
from moss.scheduler import TZ

NOW = int(datetime(2027, 2, 11, 20, 15, tzinfo=TZ).timestamp())  # a Thursday


def days(text: str) -> set[str]:
    return {f"{day:%m-%d}" for day in when.read(text, NOW).days}


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("den 12. märz, oder am 20. april", "03-12 04-20"),
        ("das am 20. oder 21., 15.-19.2.", "02-15 02-19 02-20 02-21"),
        ("vom 3. bis 10. März", "03-03 03-10"),
        ("den 18ten", "02-18"),
        ("übernächsten freitag", "02-19 02-26"),  # it may mean both, as "nächsten freitag"
        ("freitag nächster woche", "02-19"),
        ("am freitag in der nächsten woche", "02-19"),
        ("bei den reifen reicht auch freitag in zwei wochen", "02-26"),
        ("heute in zwei wochen", "02-25"),
        ("in vierzehn tagen", "02-25"),
        ("ich bin mo bis mi weg", "02-15 02-17"),
        ("am wochenende", "02-13 02-14"),
        ("heut abend", "02-11"),
        ("ich hab 3 kuchen und 20 teller", ""),
        ("das erste ist erledigt, das mache ich so um den kuchen", ""),
        ("voriges jahr, letzten freitag und vor zwei wochen", ""),  # over
        ("letzte woche war voll, am freitag geht es", "02-12"),
        ("nach dem wochenende", "02-15"),
        ("am 11.", "02-11 03-11"),  # said on the 11th
    ],
)
def test_the_days_in_a_message(text: str, wanted: str) -> None:
    assert days(text) == {*wanted.split()} and not when.read(text, NOW).is_day_open


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("in einer stunde", "21:15"),
        ("in 10 minuten", "20:25"),
        ("um 15.30", "15:30"),
        ("7 uhr 30", "07:30 19:30"),
        ("viertel vier", "03:15 15:15"),
        ("fünf vor acht", "07:55 19:55"),
        ("fünf nach halb 4", "03:35 15:35"),
        ("von 3 bis 5", "03:00 05:00 15:00 17:00"),
        ("bis 18 uhr", "18:00"),
        ("8 uhr morgens", "08:00"),
        ("am 12.3. kommen 20 leute", ""),
    ],
)
def test_the_times_in_a_message(text: str, wanted: str) -> None:
    found = when.read(text, NOW)
    assert {at for some in found.times for at in some} == {time.fromisoformat(at) for at in wanted.split()}
    assert not found.is_time_open


def test_what_speaks_of_a_time_and_cannot_be_read_is_told() -> None:
    for text in ("am dritten märz", "ende februar", "am ostermontag", "am freitg", "drei tage später"):
        assert when.read(text, NOW).is_day_open and not when.read(text, NOW).days, text
    for text in ("mittags", "morgen früh", "um mitternacht", "eine stunde später", "in einer halben stunde"):
        assert when.read(text, NOW).is_time_open and not when.read(text, NOW).times, text


def test_a_time_alone_is_today_or_tomorrow_and_what_was_read_is_gone_from_the_rest() -> None:
    assert days("um 9 an die steuer") == {"02-11", "02-12"} and days("am 20. um 9") == {"02-20"}
    assert when.read("schreib 12 am 20. märz um 9 auf", NOW).rest == "schreib 12 | | auf"
    assert when.days_meant("nächste Woche", NOW)[0] == date(2027, 2, 15)
