"""Part W6-4: rules of the family, told or offered (plan rows 4-8 to 4-15). moss runs with both parents and without
Claude; whether Claude keeps to a rule only a real run can show.

Sundays: 10 January, 7 February, 14 March, 11 July and 15 August 2027.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, World
from feasts import feast
from memory_world import active, add, person
from test_agenda import at
from test_notify import Live
from thinking_store import DOOR, Fake, answer, put_in_place

from moss import chat, chat_plans, chat_rules, keep, memory, thinking
from moss.channel import Inbound, Sender
from moss.memory import SHARED, Fact
from moss.prompts import durchdenken
from moss.thinking import Order

KINDS = {
    "Fahrt in den Zoo": (("fahrt", "in", "den", "zoo"), "Fahrt in den Zoo"),
    "Urlaub an der Nordsee 2026": (("urlaub", "an", "der", "nordsee"), "Urlaub an der Nordsee"),
    "Lenas 5. Geburtstag": (("geburtstag",), "Geburtstag"),
    "Geburtstag von Mika und Ben": (("geburtstag",), "Geburtstag"),
    "Ausflug mit Mika": (("ausflug", "mit"), "Ausflug"),
    "Besuch bei Ben": (("besuch", "bei"), "Besuch"),
    "Besuch von Ben": (("besuch",), "Besuch"),
    "St. Martin": (("st", "martin"), "St. Martin"),
    "Mika 2026": ((), ""),
}
FIRST, HALF_YEAR_LATER = "01-10 18:00", "07-11 18:00"
ASKS, AGAIN = "Dreimal gleich bei ", "Weiter jedes Mal gleich bei "
BOOK = {"Buch besorgen": "done 5"}


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    chat_plans._states.clear()
    world = World(tmp_path)
    for name in ("Mika", "Ben", "Lena"):
        active(world.conn, person(name, nicknames=()))
    running = Live(world)
    yield running
    running.w.close()


def say(live: Live, text: str, when: str = "01-10 19:00", member: int = M1) -> str:
    who = Sender("cli", "local" if member == M1 else "other")
    [out] = chat.respond(live.w.conn, member, Inbound(who, text), at(when))
    return out.text


def thrice(live: Live, *does: dict[str, str]) -> list[int]:
    """The birthdays of three children in three years, with the same step each time or with these."""
    names = ("Geburtstag Mika", "Geburtstag von Ben 2025", "Lenas 5. Geburtstag", "Geburtstag Mika")
    done = does or (BOOK, BOOK, BOOK)
    return [
        feast(live.w.conn, one, title=name, occasion=name, on=date(2023 + n, 11, 4))
        for n, (name, one) in enumerate(zip(names, done, strict=False))
    ]


def offered(live: Live, member: int = M1) -> list[str]:
    """Every line of a weekly briefing that offers a rule, and nothing else may name the step."""
    texts = [text for who, _, text in live.sent if who == member]
    lines = [line.removeprefix("• ") for text in texts for line in text.splitlines()]
    return [line for line in lines if line.startswith((ASKS, AGAIN))]


def number_in(line: str) -> int:
    return int(line.rpartition(" ")[2])


# ---- told by a parent --------------------------------------------------------------------------------------------


def test_4_8_a_told_rule_waits_for_the_yes_and_has_its_own_group(live: Live) -> None:
    word = "neue Regel:"
    assert say(live, f"{word}Zu Geburtstagen schenken wir ein Buch") == (
        "Eure neue Regel: „Zu Geburtstagen schenken wir ein Buch“. Daran halte ich mich beim Planen, und ihr könnt sie "
        "beide schon jetzt lesen. Passt das so?"
    )
    [waits] = memory.entries(live.w.conn, SHARED, "fact", "proposed")
    say(live, "ja")
    say(live, "Merke dir: Oma kommt mittwochs")
    say(live, "ja")
    [rule] = memory.rules(live.w.conn, M2)
    assert rule == waits.id
    entry = memory.entry(live.w.conn, M2, rule)
    assert entry is not None and memory.label(entry.content) == "Zu Geburtstagen schenken wir ein Buch"
    for group, there, not_there in (("Regeln", "schenken", "mittwochs"), ("Umstände", "mittwochs", "schenken")):
        shown = say(live, f"Was weißt du über {group}?", member=M2)
        assert there in shown and not_there not in shown


def test_4_8_null_another_sentence_is_no_rule(live: Live) -> None:
    """More of them in `test_takers.py`."""
    assert "neue Regel" not in say(live, "Regeln: keine") and memory.rules(live.w.conn, M1) == frozenset()


def test_4_9_what_is_known_becomes_a_rule_at_once(live: Live) -> None:
    text = "Schuhe bleiben im Flur"
    known = active(live.w.conn, Fact("circumstance", text))
    assert say(live, f"Regel: {text}") == "Das weiß ich schon, ab jetzt gilt es als eure Regel."
    assert memory.rules(live.w.conn, M1) == {known}
    assert say(live, "Was weißt du über Regeln?").count(text) == 1 and text not in say(
        live, "Was weißt du über Umstände?"
    )


def test_4_9_null_a_circumstance_without_a_yes_is_asked_about(live: Live) -> None:
    waits = add(live.w.conn, Fact("circumstance", "Schuhe bleiben im Flur"))
    assert say(live, "Regel: Schuhe bleiben im Flur").endswith("Passt das so?")
    assert memory.rules(live.w.conn, M1) == {waits}


# ---- what Claude gets --------------------------------------------------------------------------------------------


def request(live: Live, claude: Fake) -> tuple[str, ...]:
    claude.answers.append(answer())
    order = Order("Theater am 20.2.", "person", None, False)
    assert thinking.think(live.w.conn, DOOR, order, (), asked_by=M1, now=NOW).cause is None
    return claude.sent[-1].texts


def test_4_10_4_15_a_rule_goes_along_until_it_is_forgotten_and_never_about_health(
    live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude = put_in_place(monkeypatch)
    practice = active(live.w.conn, Fact("practice", "Sonnental"))
    for text in ("Regel: Mika bekommt immer ein Buch", "Regel: Nach Sonnental gibt es Eis", "Merke dir: Es ist eng"):
        reply = say(live, text)
        assert ("Sonnental" in text) is ("Claude" in reply)
        assert (
            not any("bekommt immer" in one for one in request(live, claude)) or "Mika" not in text
        )  # not before the yes
        say(live, "ja")
    memory.forget(live.w.conn, M1, entry_id=practice)  # the mark of the rule still says health
    texts = request(live, claude)
    assert texts[texts.index("Regel:") + 1] == "KIND_1 bekommt immer ein Buch"
    assert texts[texts.index("Umstand:") + 1] == "Es ist eng" and texts.count("Regel:") == 1
    assert not any("Eis" in text.split() for text in texts)
    assert "Sagen der Auftrag oder eine Antwort der Eltern etwas anderes, gilt das." in durchdenken.SYSTEM
    assert "Eine Regel gilt vor dem letzten Mal." in durchdenken.SYSTEM
    rule = min(memory.rules(live.w.conn, M1))
    say(live, f"Vergiss {rule}")
    say(live, "ja")
    assert "Regel:" not in request(live, claude)


# ---- 4-11, 4-12: what is offered ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("did", "line", "stored"),
    [
        ("done 5", "„Buch besorgen“", "Bei Geburtstag gehört immer dazu: Buch besorgen"),
        ("drop", "„Buch besorgen“ gestrichen", "Bei Geburtstag lassen wir weg: Buch besorgen"),
    ],
)
def test_4_11_the_third_time_is_offered(live: Live, did: str, line: str, stored: str) -> None:
    thrice(live, *[{"Buch besorgen": did, f"Sache {n}": "done 5"} for n in range(3)])
    live.go(FIRST)
    [told] = offered(live)
    number = number_in(told)
    assert told == f"{ASKS}„Geburtstag“: {line}. Soll das eure Regel sein? ja {number} oder nein {number}"
    assert memory.rules(live.w.conn, M1) == {number}
    assert stored in say(live, f"ja {number}")
    assert stored in say(live, "Was weißt du über Regeln?", member=M2)


@pytest.mark.parametrize(
    "does",
    [
        (BOOK, BOOK),
        (BOOK, {"Buch besorgen": "drop", "Torte": "done 1"}, BOOK),
        (BOOK, {"Buch einpacken": "done 5"}, BOOK),  # nearly the same step
        (BOOK, BOOK, BOOK, {"Buch besorgen": "drop", "Torte": "done 1"}),
        ({"Buch besorgen": "drop"},) * 3,  # called off each time
        ({"Mikas Buch besorgen": "done 5"},) * 3,  # for one child, so not for all
        (BOOK, BOOK, {"Buch besorgen": "done 5", "Musik": ""}),  # the third one is not over
    ],
)
def test_4_11_null_not_three_times_the_same(live: Live, does: tuple[dict[str, str], ...]) -> None:
    thrice(live, *does)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == [] and memory.rules(live.w.conn, M1) == frozenset()


def test_4_11_null_an_extension_is_no_occasion_of_its_own(live: Live) -> None:
    first, _ = thrice(live, BOOK, BOOK)
    feast(live.w.conn, BOOK, title="Ergänzung: Geburtstag", occasion="Geburtstag Mika", extends=first)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_11_null_once_done_and_once_dropped_in_the_same_occasion(live: Live) -> None:
    *_, last = thrice(live)
    feast(live.w.conn, {"Buch besorgen": "drop"}, title="Ergänzung: Geburtstag", extends=last)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_11_only_the_last_three_count_and_feasts_of_two_weeks_are_one(live: Live) -> None:
    feast(live.w.conn, {"Buch besorgen": "drop", "Torte": "done 1"}, on=date(2022, 11, 4))
    thrice(live, BOOK)
    for day in (4, 5, 17):  # family, day care, friends: the last one is 13 days after the first
        feast(live.w.conn, BOOK, title="Geburtstag Mika", occasion="Geburtstag Mika", on=date(2024, 11, day))
    live.go("01-03 18:00")
    assert live.to(M1, "Eure Woche") and offered(live) == []
    feast(live.w.conn, BOOK, on=date(2025, 11, 4))
    live.go(FIRST)
    assert len(offered(live)) == 1


def test_4_11_the_occasion_reads_as_it_was_written_without_names(live: Live) -> None:
    people = chat_rules._people(live.w.conn)
    assert {text: chat_rules._kind(text, people) for text in KINDS} == KINDS


def test_4_11_null_the_opposite_of_a_rule_is_not_offered(live: Live) -> None:
    active(live.w.conn, Fact("circumstance", "Bei Geburtstag lassen wir weg: Buch besorgen"))
    thrice(live)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == []


@pytest.mark.parametrize("how", ["private", "health", "words"])
def test_4_12_nothing_private_and_nothing_about_health_counts(live: Live, how: str) -> None:
    text = "Salbe aus der Apotheke holen" if how == "words" else "Buch besorgen"
    thrice(live, {text: "done 5"}, {text: "done 5"})
    more: dict[str, Any] = {"private": {"private": True, "by": M1}, "health": {"health": True}, "words": {}}[how]
    feast(live.w.conn, {text: "done 5"}, **more)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == offered(live, M2) == []


def test_4_11_null_what_is_a_rule_already_is_not_offered(live: Live) -> None:
    active(live.w.conn, Fact("circumstance", "Bei Geburtstag gehört immer dazu: Buch besorgen"))
    thrice(live)
    live.go(FIRST)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_11_a_line_that_would_be_cut_gives_way_to_the_next(live: Live) -> None:
    long = "Girlande " + "und noch eine Girlande " * 5 + "aufhängen"
    thrice(live, *[{long: "done 5", "Buch besorgen": "done 5"}] * 3)
    live.go(FIRST)
    [line] = offered(live)
    assert "„Buch besorgen“" in line


# ---- 4-13: when it comes again -----------------------------------------------------------------------------------


def after_a_no(live: Live, how: str = "nein") -> None:
    """The offer of 10 January, answered or left alone."""
    thrice(live)
    live.go(FIRST)
    [line] = offered(live)
    if how != "silence":
        say(live, f"{how} {number_in(line)}")
    live.go("01-17 18:00", "01-24 18:00")
    live.sent.clear()


def another(live: Live, does: dict[str, str], on: date = date(2027, 5, 20)) -> None:
    feast(live.w.conn, does, title="Geburtstag Ben", occasion="Geburtstag Ben", on=on)


@pytest.mark.parametrize("how", ["nein", "silence"])
def test_4_13_the_same_comes_after_half_a_year_with_a_new_case_and_then_waits_again(live: Live, how: str) -> None:
    after_a_no(live, how)
    assert memory.rules(live.w.conn, M1) == frozenset() or not keep.rule_offers(live.w.conn, live.now)[0].is_open
    another(live, BOOK)
    live.go("07-04 18:00")  # a week too early
    assert live.to(M1, "Eure Woche") and offered(live) == []
    live.go(HALF_YEAR_LATER)
    [line] = offered(live)
    number = number_in(line)
    assert line == (
        f"{AGAIN}„Geburtstag“: „Buch besorgen“. Soll das jetzt eure Regel sein? ja {number} oder nein {number}"
    )
    assert offered(live, M2) == [line]
    say(live, f"nein {number}", "07-11 19:00")
    live.sent.clear()
    another(live, BOOK, date(2027, 9, 9))
    live.go("2028-01-09 18:00")  # half a year counts from the last offer, not from the first
    assert live.to(M1, "Eure Woche") and offered(live) == []
    live.go("2028-01-16 18:00")
    assert len(offered(live)) == 1


@pytest.mark.parametrize(
    "since", [(), ({"Buch besorgen": "drop", "Torte": "done 1"}, BOOK, BOOK, BOOK), ({"Ball kaufen": "done 5"},)]
)
def test_4_13_null_without_a_new_case_or_with_an_exception_it_stays_away(
    live: Live, since: tuple[dict[str, str], ...]
) -> None:
    after_a_no(live)
    for month, does in enumerate(since, start=3):
        another(live, does, date(2027, month, 20))
    live.go(HALF_YEAR_LATER)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_13_null_what_was_over_on_the_day_of_the_offer_is_no_new_case(live: Live) -> None:
    thrice(live, BOOK, BOOK)
    feast(live.w.conn, BOOK, on=date(2027, 1, 15))  # done on 10 January, five days before
    live.go(FIRST)
    say(live, f"nein {number_in(offered(live)[0])}")
    live.sent.clear()
    live.go(HALF_YEAR_LATER)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_13_after_a_yes_never_again_also_if_the_rule_was_forgotten(live: Live) -> None:
    after_a_no(live, "ja")
    [rule] = memory.rules(live.w.conn, M1)
    memory.forget(live.w.conn, M1, entry_id=rule)
    another(live, BOOK)
    live.go(HALF_YEAR_LATER)
    assert live.to(M1, "Eure Woche") and offered(live) == []


def test_4_13_something_else_waits_for_thirty_days(live: Live) -> None:
    both = BOOK | {"Deko": "drop"}
    thrice(live, both, both, both)
    live.go(FIRST)
    [first] = offered(live)
    say(live, f"nein {number_in(first)}")
    live.go("01-17 18:00", "01-24 18:00", "01-31 18:00", "02-07 18:00")
    assert offered(live) == [first]
    live.go("02-14 18:00")
    [_, second] = offered(live)
    assert "Buch" in first and second.startswith(f"{ASKS}„Geburtstag“: „Deko“ gestrichen.")


def test_4_13b_both_parents_get_the_same_offer_also_later_and_after_a_failure(live: Live) -> None:
    thrice(live)

    def broken(member: int, text: str) -> None:
        if member == M2:
            raise OSError

    live.before = broken
    live.go(FIRST)
    assert len(offered(live)) == 1 and offered(live, M2) == []
    live.before = lambda member, text: None
    live.restart()
    live.go("01-11 18:00")
    [line] = offered(live)
    assert offered(live, M2) == [line]
    number = number_in(line)
    for when, is_open in (("01-18 17:45", True), ("01-18 18:00", False)):  # seven days after the second was asked
        entry = memory.entry(live.w.conn, M1, number)
        assert entry is not None and memory.is_open(entry, int(at(when).timestamp())) is is_open
    live.go("01-17 18:00")
    assert offered(live) == offered(live, M2) == [line]


def test_4_13b_null_an_open_offer_that_no_longer_holds_is_not_repeated(live: Live) -> None:
    thrice(live)

    def broken(member: int, text: str) -> None:
        if member == M2:
            raise OSError

    live.before = broken
    live.go(FIRST)
    assert len(offered(live)) == 1
    another(live, {"Buch besorgen": "drop", "Torte": "done 1"}, date(2027, 1, 28))
    live.before = lambda member, text: None
    live.restart()
    live.go("01-31 18:00")
    assert live.to(M2, "Eure Woche") and offered(live, M2) == []


def test_4_13c_a_no_holds_as_long_as_one_of_the_three_is_there(live: Live) -> None:
    three = thrice(live)
    live.go(FIRST)
    say(live, f"nein {number_in(offered(live)[0])}")
    live.sent.clear()
    for number in three[:2]:
        memory.forget(live.w.conn, M1, entry_id=number)
    for month in (2, 3):
        another(live, BOOK, date(2027, month, 1))
    live.go("03-14 18:00")
    assert live.to(M1, "Eure Woche") and offered(live) == []
    memory.forget(live.w.conn, M1, entry_id=three[2])  # null control: nothing is left of the no
    another(live, BOOK, date(2027, 3, 16))
    live.go("03-21 18:00")
    assert offered(live)[0].startswith(ASKS)


# ---- 4-14 and the filter -----------------------------------------------------------------------------------------


def test_4_14_the_offer_stands_in_its_line_and_nowhere_else(live: Live, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    thrice(live)
    other = add(live.w.conn, Fact("circumstance", "Oma kommt mittwochs"), now=int(at("01-08 09:00").timestamp()))
    live.through("01-10 18:00", "01-10 21:00")
    live.go("01-11 07:00", "01-17 18:00", "01-18 07:00")
    for member in (M1, M2):
        texts = [text for who, _, text in live.sent if who == member]
        assert sum(text.count("Buch besorgen") for text in texts) == 1
        assert any("„Oma kommt mittwochs, " in text and f"({other})" in text for text in texts)  # as before
    assert "Buch" not in caplog.text and "Geburtstag" not in caplog.text


def test_a_rule_that_moss_offered_keeps_hidden_what_its_plans_have_hidden(
    live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name is an ordinary word, and nobody knows it as a name any more."""
    claude = put_in_place(monkeypatch)
    three = thrice(live, *[{"Mit Sonne backen": "done 5"}] * 3)
    live.go(FIRST)
    say(live, f"ja {number_in(offered(live)[0])}")
    assert any("Sonne" in text for text in request(live, claude))  # null control: nothing was hidden
    live.w.conn.execute("INSERT INTO hidden_value VALUES (?, 'UNBEKANNT', 'Sonne')", (three[0],))
    assert not any("Sonne" in text for text in request(live, claude))
