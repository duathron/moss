"""Part W13-1: the days, times and claims in a text of Claude (`talk_check`), and in the words of a parent."""

from datetime import date, datetime, time

import pytest

from moss import talk_check
from moss.scheduler import TZ

NOW = int(datetime(2027, 2, 11, 20, 15, tzinfo=TZ).timestamp())  # a Thursday


@pytest.mark.parametrize(
    ("text", "days", "times"),
    [
        ("bei den reifen reicht auch freitag in zwei wochen", {"02-26"}, set()),
        ("morgen, und die torte am 20.2. bitte", {"02-12", "02-20"}, set()),
        ("am 20. oder nächsten freitag", {"02-12", "02-19", "02-20"}, set()),  # it may mean both
        ("ich bin mo bis mi weg", {"02-15", "02-17"}, set()),
        ("vom 3. bis 10. März", {"03-03", "03-10"}, set()),
        ("am wochenende", {"02-13", "02-14"}, set()),
        ("heute abend um 7", {"02-11"}, {7, 19}),
        ("15 bis 18 uhr", set(), {15, 18}),
        ("ich hab 3 kuchen und 20 teller", set(), set()),
    ],
)
def test_the_days_and_times_a_parent_names(text: str, days: set[str], times: set[int]) -> None:
    assert talk_check.days_in(text, NOW) == {date.fromisoformat(f"2027-{day}") for day in days}
    assert {at for some in talk_check.times_in(text) for at in some} == {time(hour) for hour in times}


SAID = ("den kuchen macht jonas, am freitag um 9", "Schritt: Punsch kaufen, erledigt, Montag, 15.02.2027")
KNOWN = talk_check.known(SAID[:1], SAID[1:], ("Um 11 Uhr passt es, am 20.02.2027.",), NOW)


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        ("Dann bleibt morgen nur der Punsch, am 15.02.2027.", None),
        ("Am 16.02.2027 ist nichts.", "date"),
        ("Das geht bis 9 Uhr.", None),
        ("Das geht bis 10 Uhr.", "time"),
        ("Der Kuchen ist bei Jonas eingetragen.", "claim"),
        ("Ich habe es gespeichert.", "claim"),
        ("Jonas weiß Bescheid.", "claim"),
        ("Ich erinnere dich daran.", "claim"),
        ("Der Punsch ist schon erledigt.", None),  # the list says so
        ("Die Reifen sind bestellt.", "claim"),
        ("Wenn die Reifen bestellt sind, sag es mir.", None),
        ("Eingetragen ist noch nichts, das kommt erst nach deinem Ja.", None),
    ],
)
def test_a_text_that_says_more_than_is_known_is_dropped(text: str, fault: str | None) -> None:
    assert talk_check.fault_of(text, KNOWN, (), (), reminds=False) == fault


def test_an_operation_takes_no_day_or_time_from_a_sentence_of_moss() -> None:
    assert date(2027, 2, 12) in KNOWN.days and date(2027, 2, 15) in KNOWN.days and time(9) in KNOWN.times
    assert date(2027, 2, 20) not in KNOWN.days and time(11) not in KNOWN.times
    # but the text may say it again, or what the operation beside it holds
    assert talk_check.fault_of("Am 20.02.2027 um 11 Uhr.", KNOWN, (), (), reminds=False) is None
    held = talk_check.fault_of("Am 21.02.2027.", KNOWN, [date(2027, 2, 21)], (), reminds=False)
    assert held is None and talk_check.fault_of("Am 21.02.2027.", KNOWN, (), (), reminds=False) == "date"


def test_a_new_text_brings_no_name_and_no_number() -> None:
    assert talk_check.is_own("Kuchen backen", KNOWN) and talk_check.is_own("Punsch für Jonas", KNOWN)
    assert not talk_check.is_own("Kuchen für Schnurbelwutz", KNOWN) and not talk_check.is_own("7 Kuchen", KNOWN)
