"""Part W6-2, "Ich bin Dienstag bis Donnerstag weg" (plan section 3.3, rows 2-6b to 2-15). Today is Friday, 15 January
2027, 09:00; the journey is from Tuesday, 19 January, to Thursday, 21 January."""

from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW_DT, World
from test_agenda import MINE, YOURS, at, d
from test_chat_load import one, parents, say, stored
from test_notify import Live

from moss import confirm, keep, memory

ASK = "Ich bin Dienstag bis Donnerstag weg"
READS = "Jonas liest ab Di 19.01. im Morgenbriefing, dass du weg bist."
END = "Soll ich es so machen?"


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    world = World(tmp_path)
    parents(world)
    yield Live(world)
    world.close()


@pytest.fixture
def w(live: Live) -> World:
    return live.w


def away(w: World, text: str = ASK, *, member: int = M1, when: datetime = NOW_DT) -> int:
    """Said and answered with yes: the number of the journey."""
    assert END in say(w, text, member=member, when=when)
    assert say(w, "ja", member=member, when=when).startswith("Notiert.")
    return max(one.number for one in keep.absences(w.conn, member, date.min, date.max))


def days(w: World) -> list[tuple[date, date]]:
    return [(one.first_on, one.last_on) for one in keep.absences(w.conn, M1, date.min, date.max)]


def mornings(live: Live, member: int) -> list[str]:
    found = [text for who, _, text in live.sent if who == member and text.startswith("Guten Morgen")]
    live.sent.clear()
    return found


# ---- the question ------------------------------------------------------------------------------------------------


def test_the_example_of_the_plan(w: World) -> None:
    waits = one(w, "Kisten sortieren", "01-20", **MINE)
    fixed = one(w, "Anmeldung abgeben", "01-20", due_fixed=True, **MINE)
    late = one(w, "Kuchen backen", "01-21", "01-21", **MINE)
    private = one(w, "Buch bestellen", "01-20", private=True, due_fixed=True, **MINE)
    shared = one(w, "Beide", "01-20", owner="both")
    for text, day, who in (("Seins", "01-20", YOURS), ("Montag", "01-18", MINE)):
        one(w, text, day, due_fixed=True, **who)
    assert say(w, ASK) == (
        "Du bist weg von Di 19.01. bis Do 21.01. In den Tagen liegt bei dir:\n"
        f"Kann warten, ich lege es auf Fr 22.01.: Kisten sortieren, Fest ({waits})\n"
        f"Biete ich Jonas an, es hat eine Frist: Anmeldung abgeben, Fest, Mi 20.01. ({fixed})\n"
        f"Biete ich Jonas an, nach deiner Reise ist es zu spät: Kuchen backen, Fest, Do 21.01. ({late})\n"
        f"Bleibt bei dir, nur du siehst es: Buch bestellen, Fest, Mi 20.01. ({private})\n"
        f"Gehört euch beiden oder noch niemandem: Beide, Fest, Mi 20.01. ({shared})\n"
        "Bis Jonas annimmt, bleibt es deins.\n"
        f"{READS}\n{END}"
    )
    said = say(w, "ja")
    [journey] = keep.absences(w.conn, M1, d("01-19"), d("01-21"))
    assert said == (
        f"Notiert. {fixed} und {late} sind Jonas angeboten. Gibt es etwas, das nur du weißt? "
        f"Schreib: Notiz {journey.number}: …, Jonas liest es am Di 19.01. im Morgenbriefing."
    )
    assert (stored(w, waits).due_on, stored(w, waits).due_fixed) == (d("01-22"), False)
    assert set(keep.offers(w.conn, M2, d("01-15"))) == {fixed, late}
    assert stored(w, fixed).member_id == M1 and stored(w, shared).due_on == d("01-20")


def test_what_can_wait_until_the_day_after_and_never_into_a_holiday(w: World) -> None:
    just = one(w, "Torte bestellen", "01-20", "01-22", **MINE)
    holiday = one(w, "Koffer packen", "01-20", "01-21", title="Urlaub", end_on=d("01-30"), **MINE)
    said = say(w, ASK)
    assert f"auf Fr 22.01.: Torte bestellen, Fest ({just})\n" in said
    assert f"nach deiner Reise ist es zu spät: Koffer packen, Urlaub, Mi 20.01. ({holiday})\n" in said


def test_a_step_is_not_put_into_another_journey(w: World) -> None:
    away(w, "Ich bin vom 20.1. bis 22.1. weg")
    away(w, "Ich bin vom 23.1. bis 24.1. weg", member=M2)  # his journey moves nothing of hers
    waits, stays = one(w, "Kisten", "01-19", **MINE), one(w, "Kuchen", "01-19", "01-21", **MINE)
    said = say(w, "Ich bin Dienstag weg")
    assert f"auf Sa 23.01.: Kisten, Fest ({waits})\n" in said and f"zu spät: Kuchen, Fest, Di 19.01. ({stays})" in said
    waits, stays = one(w, "Regal", "01-15", **MINE), one(w, "Brot", "01-15", "01-21", **MINE)
    said = say(w, "Land unter")
    assert f"• Regal, heute, dann Sa 23.01. ({waits})\n" in said
    assert f"• Brot, Fest, heute, du, weil du danach weg bist ({stays})\n" in said


@pytest.mark.parametrize("has_step", [True, False])
def test_2_6b_the_question_says_that_the_other_parent_will_read_of_it(w: World, has_step: bool) -> None:
    if has_step:
        one(w, "Buch bestellen", "01-20", private=True, **MINE)
    said = say(w, ASK)
    assert f"\n{READS}\n" in said and ("liegt bei dir kein Schritt." in said) is not has_step


def test_2_11_one_parent_alone(w: World) -> None:
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    waits, fixed = one(w, "Kisten", "01-20", **MINE), one(w, "Anmeldung", "01-20", due_fixed=True, **MINE)
    free, both = one(w, "Zelt leihen", "01-20"), one(w, "Kuchen", "01-20", due_fixed=True, owner="both")
    assert say(w, ASK) == (
        "Du bist weg von Di 19.01. bis Do 21.01. In den Tagen liegt bei dir:\n"
        f"Kann warten, ich lege es auf Fr 22.01.: Kisten, Fest ({waits}); Zelt leihen, Fest ({free})\n"
        f"Bleibt bei dir: Anmeldung, Fest, Mi 20.01. ({fixed}); Kuchen, Fest, Mi 20.01. ({both})\n{END}"
    )
    said = say(w, "ja")
    [journey] = keep.absences(w.conn, M1, d("01-19"), d("01-19"))
    assert said == f"Notiert. Ändert sich was, schreib: Vergiss {journey.number}."
    assert keep.offers(w.conn, M1, d("01-15")) == {}


@pytest.mark.parametrize(
    ("text", "first", "last"),
    [
        ("Ich bin vom 20.1. bis 22.1. nicht da", "01-20", "01-22"),
        ("ich bin am Dienstag verreist.", "01-19", "01-19"),
        ("Ich bin morgen unterwegs", "01-16", "01-16"),
        ("Ich bin bis Montag weg", "01-15", "01-18"),
        ("Ich bin Di-Do weg", "01-19", "01-21"),
        ("Bin Dienstag bis Donnerstag weg", "01-19", "01-21"),
        ("bin von Dienstag bis Donnerstag auf Dienstreise", "01-19", "01-21"),
        ("Ich bin vom 28. Januar bis 2. Februar weg", "01-28", "02-02"),
        ("Ich bin Dienstag bis Montag weg", "01-19", "01-25"),
        ("Ich bin vom 20.1. bis 20.3. weg", "01-20", "03-20"),
    ],
)
def test_2_7_the_days_are_read(w: World, text: str, first: str, last: str) -> None:
    away(w, text)
    assert days(w) == [(d(first), d(last))]


@pytest.mark.parametrize(
    ("when", "text", "first", "last"),
    [
        ("01-15", "bin nächste woche di bis do in kassel", "01-19", "01-21"),
        ("01-15", "bin di-do nächste woche in kassel", "01-19", "01-21"),
        ("01-15", "Ich bin nächste Woche Mittwoch weg", "01-20", "01-20"),
        ("01-15", "bin übernächste woche do bis mo in berlin", "01-28", "02-01"),
        ("01-15", "bin nächste woche mo bis mo weg", "01-18", "01-25"),
        ("01-13", "bin diese woche di bis do in kassel", "01-13", "01-14"),  # it runs since yesterday
        ("01-17", "bin nächste woche di bis do in kassel", "01-19", "01-21"),  # a Sunday
        ("01-17", "bin diese woche di bis do in kassel", "01-19", "01-21"),
        ("01-15", "bin diese woche di bis do in kassel", None, None),  # over, and no Sunday
        ("01-15", "bin nächste woche di und do nicht da", None, None),
        ("01-15", "bin nächste woche di bis do nicht in kassel", None, None),
        ("01-15", "bin nächste woche di bis do in behandlung", None, None),
        ("01-15", "mika ist nächste woche di bis do in kassel", None, None),
    ],
)
def test_the_days_of_a_named_week(w: World, when: str, text: str, first: str | None, last: str | None) -> None:
    now = at(f"{when} 09:00")
    said = say(w, text, when=now)
    if first is None or last is None:
        assert "Du bist weg" not in said
        say(w, "ja", when=now)
        assert days(w) == []
        return
    assert f"{d(last):%d.%m.}" in said  # the question names the date
    say(w, "ja", when=now)
    assert days(w) == [(d(first), d(last))]


def test_2_7_over_the_new_year(w: World) -> None:
    away(w, "Ich bin vom 30.12. bis 2.1. weg", when=at("12-20 09:00"))
    assert days(w) == [(d("2027-12-30"), d("2028-01-02"))]


@pytest.mark.parametrize(
    "text",
    [
        "Ich bin dann mal weg",
        "Ich bin Anna",
        "Ich bin am Freitag nicht da, erinnere mich am Donnerstag an den Müll",
        "Ich bin morgen um 15 Uhr weg",
        "Ich bin am Dienstag nicht weg",
    ],
)
def test_2_7_everything_else_is_not_ours(w: World, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    said = say(w, text)
    monkeypatch.setattr("moss.chat_away.claim", lambda *args: None)
    w.conn.execute("DELETE FROM asking")
    confirm.drop_question(w.conn, M1)
    assert "weg von" not in said and "Schreib: Ich bin" not in said and days(w) == []
    say(w, "Hilfe")  # so that it is again the first one moss does not understand
    assert say(w, text) == said


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("Ich bin ab Dienstag weg", "Bis wann? Schreib: Ich bin Dienstag bis … weg"),
        (
            "Ich bin am Freitag weg",
            "Meinst du heute oder in einer Woche? Schreib: Ich bin am 15.01. weg oder Ich bin am 22.01. weg",
        ),
        (
            "Ich bin vom 12.1. bis 14.1. weg",
            "Meinst du von Mi 12.01.2028 bis Fr 14.01.2028? "
            "Dann schreib das Jahr dazu: Ich bin vom 12.01.2028 bis 14.01.2028 weg",
        ),
        (
            "Ich bin bis Freitag weg",
            "Meinst du heute oder in einer Woche? "
            "Schreib: Ich bin am 15.01. weg oder Ich bin vom 15.01. bis 22.01. weg",
        ),
        ("Ich bin vom 14.1. bis 17.1. weg", "Diese Tage gehen nicht"),
        ("Ich bin vom 20.1. bis 21.3. weg", "Diese Tage gehen nicht"),  # 61 days
    ],
)
def test_2_7_days_that_need_another_word(w: World, text: str, said: str) -> None:
    assert say(w, text).startswith(said)
    say(w, "ja")
    assert days(w) == []


def test_2_7_words_for_days_that_moss_does_not_read(w: World) -> None:
    for when in ("am Wochenende", "nächste Woche", "heute und morgen", "nächsten Dienstag", "vom 30. bis 2.2."):
        assert say(w, f"Ich bin {when} weg") == "Schreib die Tage dazu: Ich bin Samstag bis Sonntag weg", when


def test_a_second_journey_on_the_same_days_needs_the_first_one_gone(w: World) -> None:
    number = away(w)
    assert say(w, "Ich bin am 21.1. weg") == (
        "Du bist bei mir schon weg von Di 19.01. bis Do 21.01. "
        f"Hat sich das geändert, schreib zuerst: Vergiss {number}."
    )


def test_2_5_without_a_yes_nothing_is_kept(w: World) -> None:
    number = one(w, "Kisten", "01-20", **MINE)
    say(w, ASK)
    assert say(w, "nein") == "Nichts geändert."
    assert days(w) == [] and stored(w, number).due_on == d("01-20")


# ---- what the other parent learns --------------------------------------------------------------------------------


def test_2_8_a_private_step_reaches_the_other_parent_nowhere(live: Live) -> None:
    w = live.w
    one(w, "Kette kaufen", "01-20", private=True, due_fixed=True, **MINE)
    one(w, "Gravur abholen", "01-19", private=True, **MINE)
    number = away(w)
    said = [say(w, text, member=M2) for text in (f"zeig {number}", "Was weißt du?", "zeig", "Land unter")]
    live.go("01-19 07:00", "01-20 07:00", "01-21 07:00")
    said += [text for who, _, text in live.sent if who == M2]
    assert "Anna ist bis Do 21.01. weg." in said[-1]  # null control: there is something to read
    assert not any(word in text for text in said for word in ("Kette", "Gravur", "Angeboten", "angeboten"))


def test_a_private_step_that_nobody_has_is_the_own_one(w: World) -> None:
    number = one(w, "Kette kaufen", "01-20", private=True)
    one(w, "Tüten kaufen", "01-20")  # null control: anybody can do it
    assert f"liegt bei dir:\nKann warten, ich lege es auf Fr 22.01.: Kette kaufen, Fest ({number})\nGehört" in say(
        w, ASK
    )
    say(w, "ja")
    assert stored(w, number).due_on == d("01-22")


def test_2_8b_the_question_of_the_other_parent_is_the_same_with_a_private_step(tmp_path: Path) -> None:
    said = []
    for name in ("with", "without"):
        (tmp_path / name).mkdir()
        w = World(tmp_path / name)
        parents(w)
        kept = one(w, "Kette kaufen", "01-20", private=True, **MINE)
        if name == "without":
            w.conn.execute("UPDATE step SET due_on = '2027-02-01' WHERE id = ?", (kept,))
        number = away(w)
        said.append((say(w, f"Vergiss {number}", member=M2), say(w, "ja", member=M2)))
        assert stored(w, kept).due_on == d("01-22" if name == "with" else "02-01")
        w.close()
    assert said[0] == said[1] and "Verschobene Tage bleiben, wie sie sind." in said[0][0]


def test_2_9_the_step_stays_with_the_traveller_until_the_other_one_takes_it(live: Live) -> None:
    w = live.w
    number = one(w, "Anmeldung abgeben", "01-19", due_fixed=True, **MINE)
    away(w)
    live.go("01-19 07:00", "01-19 18:00")
    assert live.to(M1, "Heute noch offen") and not live.to(M2, "Heute noch offen")
    assert f"Anmeldung abgeben, Fest, Anna, dir angeboten ({number})" in live.sent[1][2]


def test_2_9_after_the_other_parent_has_taken_it(live: Live) -> None:
    w = live.w
    number = one(w, "Anmeldung abgeben", "01-19", due_fixed=True, **MINE)
    away(w)
    assert say(w, f"ich {number}", member=M2).startswith("Gut, du machst „Anmeldung abgeben“")
    assert keep.offers(w.conn, M1, d("01-15")) == {}
    live.go("01-19 07:00", "01-19 18:00")
    assert live.to(M2, "Heute noch offen") and not live.to(M1, "Heute noch offen")


@pytest.mark.parametrize(
    "command",
    ["erledigt {step}", "streiche {step}", "verschiebe {step} auf 25.1.", "beide {step}", "Vergiss {journey}.", ""],
)
def test_2_10_when_an_offer_ends(w: World, command: str) -> None:
    number = one(w, "Anmeldung abgeben", "01-20", due_fixed=True, **MINE)
    journey = away(w)
    assert list(keep.offers(w.conn, M2, d("01-21"))) == [number]
    if command:
        said = say(w, command.format(step=number, journey=journey))
        if said.endswith("?"):
            say(w, "ja")
    assert keep.offers(w.conn, M2, d("01-21" if command else "01-22")) == {}


# ---- the morning briefing, and the note --------------------------------------------------------------------------


def test_2_12_all_of_it_once_and_then_one_short_line_that_sends_nothing(live: Live) -> None:
    w = live.w
    steps = [one(w, text, "01-21", due_fixed=True, **MINE) for text in ("Anmeldung", "Rückgabe")]
    number = away(w)
    told = say(w, f"Notiz {number}: Schlüssel liegt\nbei Omi")
    assert told == "Notiert: „Schlüssel liegt bei Omi“. Jonas liest es am Di 19.01. im Morgenbriefing."
    live.go("01-18 07:00")
    assert mornings(live, M2) == []
    live.go("01-19 07:00")
    assert mornings(live, M2) == [
        "Guten Morgen. Anna ist bis Do 21.01. weg. Dazu die Notiz: „Schlüssel liegt bei Omi“. "
        f"Angeboten: Anmeldung, Fest, Do 21.01. ({steps[0]}); Rückgabe, Fest, Do 21.01. ({steps[1]}). "
        f"Übernehmen: ich {steps[0]} {steps[1]}."
    ]
    live.go("01-20 07:00")
    assert mornings(live, M2) == []  # the short line alone is no reason for a briefing
    one(w, "Tonne", "01-21", due_fixed=True, **YOURS)
    live.go("01-21 07:00")
    [text] = mornings(live, M2)
    assert f"\n• Anna ist bis Do 21.01. weg. Notiz: zeig {number}.\n" in f"{text}\n" and "Schlüssel" not in text
    assert "du bist weg" not in text


def test_2_12_after_a_missed_morning_and_never_after_the_journey(live: Live) -> None:
    away(live.w)
    one(live.w, "Rückgabe", "01-23", due_fixed=True, **MINE)
    away(live.w, "Ich bin am 23.1. weg")
    live.go("01-20 07:00")
    assert "weg" not in "".join(text for who, _, text in live.sent if who == M1)  # the traveller knows it
    [text] = mornings(live, M2)
    assert "ist bis Do 21.01. weg." in text and "Rückgabe" not in text  # that one belongs to the other journey
    live.go("01-24 07:00")
    assert mornings(live, M2) == []


def test_2_12_told_after_the_briefing_of_the_day(live: Live) -> None:
    w = live.w
    early = say(w, "Ich bin heute weg", when=at("01-15 05:00"))
    assert "Jonas liest im nächsten Morgenbriefing, dass du weg bist." in early
    live.go("01-15 07:00")
    assert "Jonas liest ab Sa 16.01. im Morgenbriefing" in say(w, "Ich bin morgen weg")
    late, there = (one(w, text, day, due_fixed=True, **MINE) for text, day in (("Heute", "01-15"), ("Morgen", "01-16")))
    said = say(w, "Ich bin heute bis Sonntag weg")
    assert f"Bleibt bei dir, Jonas liest es zu spät, sag es bitte selbst: Heute, Fest, Fr 15.01. ({late})\n" in said
    assert f"an, es hat eine Frist: Morgen, Fest, Sa 16.01. ({there})" in said
    assert "Jonas liest im nächsten Morgenbriefing, dass du weg bist." in said
    say(w, "ja")
    live.go("01-15 10:00", "01-16 07:00")
    assert len(mornings(live, M2)) == 1


def test_2_12_too_late_for_any_briefing(live: Live) -> None:
    live.go("01-15 07:00")
    one(live.w, "Alt", "01-14", due_fixed=True, **MINE)
    one(live.w, "Älter", "01-13", owner="both")
    number = one(live.w, "Anmeldung", "01-15", due_fixed=True, **MINE)
    said = say(live.w, "Ich bin heute weg")
    assert (
        f"liest es zu spät, sag es bitte selbst: Anmeldung, Fest, Fr 15.01. ({number})" in said
        and "Biete ich" not in said
    )
    assert "Dazu ist 1 Schritt überfällig, den habe ich nicht angefasst.\n" in said
    assert "Das nächste Morgenbriefing kommt dafür zu spät, sag es Jonas bitte selbst." in said
    assert say(live.w, "ja").startswith("Notiert. Ändert sich was, schreib: Vergiss ")


def test_2_12_a_new_note_is_told_the_next_morning(live: Live) -> None:
    number = away(live.w)
    live.go("01-19 07:00")
    mornings(live, M2)
    said = say(live.w, f"Notiz {number}: Oma kommt", when=at("01-19 12:00"))
    assert said == "Notiert: „Oma kommt“. Jonas liest es im nächsten Morgenbriefing."
    live.go("01-20 07:00")
    assert mornings(live, M2) == ["Guten Morgen. Anna ist bis Do 21.01. weg. Dazu die Notiz: „Oma kommt“."]


def test_the_note_is_for_the_traveller_to_write_and_for_both_to_read(w: World) -> None:
    number = away(w)
    assert say(w, f"Notiz {number}: Hallo", member=M2) == "Die Notiz schreibt, wer verreist."
    assert say(w, f"Notiz {number}") == f"Schreib die Notiz hinter den Doppelpunkt: Notiz {number}: …"
    assert say(w, f"Notiz {number}: {'x' * 501}").startswith("Die Notiz ist zu lang, 501 Zeichen, höchstens 500 gehen.")
    say(w, f"Notiz {number}: {'x' * 500}")
    say(w, f"Notiz {number}: Oma kommt")
    assert say(w, f"zeig {number}", member=M2) == (
        f"{number}: Anna ist weg von Di 19.01. bis Do 21.01. Notiz: „Oma kommt“."
    )
    assert say(w, f"zeig {number}").startswith(f"{number}: Du bist weg von ")
    assert "finde ich" in say(w, f"Notiz {number + 1}: Hallo")  # null control: no journey, answered as before


# ---- with "Land unter", and both away ----------------------------------------------------------------------------


def test_2_13_a_step_that_is_offered_can_be_put_off_and_the_offer_ends(w: World) -> None:
    number = one(w, "Kuchen backen", "01-20", "01-24", **MINE)
    say(w, "Ich bin vom 20.1. bis 24.1. weg")
    say(w, "ja")
    assert number in keep.offers(w.conn, M2, d("01-20"))
    when = at("01-20 09:00")
    assert "Kuchen" not in say(w, "Land unter", member=M2, when=when)
    assert "dann So 24.01., das ist der Tag von „Fest“, du, Jonas angeboten (" in say(w, "Land unter", when=when)
    assert say(w, "ja", when=when) == (
        f"Verschoben: {number}. Es bleibt ein Vorschlag, keine Frist. Das Angebot an Jonas ist damit weg."
    )
    assert keep.offers(w.conn, M2, d("01-20")) == {}


def test_2_14_no_message_of_its_own(live: Live) -> None:
    w = live.w
    away(w)
    live.through("01-19 06:30", "01-21 20:00")
    assert [when for _, when, _ in live.sent] == ["01-19 06:45"]
    assert [memory.counted(w.conn, member, d("01-19")) for member in (M1, M2)] == [0, 0]


def test_2_15_nothing_is_offered_for_a_day_on_which_both_are_away(w: World) -> None:
    one(w, "Mittwoch", "01-20", due_fixed=True, **MINE)
    there = one(w, "Dienstag", "01-19", due_fixed=True, **MINE)
    away(w, "Ich bin am 20.1. weg", member=M2)
    assert "Bleibt bei dir, Jonas ist dann auch weg: " in say(w, ASK)
    say(w, "ja")
    assert list(keep.offers(w.conn, M1, d("01-15"))) == [there]


def test_an_offer_to_a_parent_without_a_name_ends(w: World) -> None:
    number = one(w, "Kuchen backen", "01-20", "01-24", **MINE)
    w.conn.execute("DELETE FROM person_member")
    assert "\nBiete ich dem anderen Elternteil an" in say(w, "Ich bin vom 20.1. bis 24.1. weg")
    say(w, "ja")
    when = at("01-20 09:00")
    say(w, "Land unter", when=when)
    assert say(w, "ja", when=when).endswith("Das Angebot an den anderen Elternteil ist damit weg.")
    assert stored(w, number).due_on == d("01-24")


def test_2_15_who_travels_later_reads_what_was_offered_to_him(w: World) -> None:
    number = one(w, "Anmeldung", "01-20", due_fixed=True, **MINE)
    away(w)
    line = f"liegt bei dir:\nDir angeboten, Anna ist auch weg: Anmeldung, Fest, Mi 20.01. ({number})\n"
    assert line in say(w, "Ich bin am 20.1. weg", member=M2)
    assert line not in say(w, "Ich bin am 21.1. weg", member=M2)


def test_2_15_nothing_is_offered_to_who_is_away_since_the_question(w: World) -> None:
    number = one(w, "Anmeldung", "01-20", due_fixed=True, **MINE)
    assert f"Biete ich Jonas an, es hat eine Frist: Anmeldung, Fest, Mi 20.01. ({number})" in say(w, ASK)
    away(w, "Ich bin am 20.1. weg", member=M2)
    said = say(w, "ja")
    assert "angeboten" not in said and f"Das hat sich inzwischen geändert, ich lasse es so: {number}." in said


# ---- a closing day for which the traveller is entered ----------------------------------------------------------------


def closing(w: World, name: str, **who: str) -> None:
    """The institution is closed on each of these days ("d19": 19 January), and this is who is there. "": nobody."""
    for day, there in who.items():
        on = f"2027-01-{day[1:]}"
        added = w.conn.execute("INSERT INTO closure (name, first_on, last_on) VALUES (?, ?, ?)", (name, on, on))
        if there:
            w.conn.execute("INSERT INTO cover (closure_id, day, who) VALUES (?, ?, ?)", (added.lastrowid, on, there))


CARE = "das zählt dann als offen"


def test_care_the_traveller_reads_which_closing_days_open(w: World) -> None:
    closing(w, "Kita", d18="Anna", d19="Anna", d20="Anna", d21="Oma", d22="Anna")
    closing(w, "Hort", d21="Anna")
    assert say(w, ASK).splitlines()[1:] == [
        READS,
        f"Di 19.01. bis Mi 20.01. bist du für „Kita“, Do 21.01. für „Hort“ eingetragen, {CARE}.",
        END,
    ]
    assert say(w, "ja").splitlines()[1:] == ["Eintragen: Betreuung 19.1.: Oma"]


def test_care_nothing_if_the_journey_opens_no_day(w: World) -> None:
    closing(w, "Kita", d18="Anna", d19="Anna und Oma", d20="Jonas", d21="")
    assert CARE not in say(w, ASK) and "Eintragen" not in say(w, "ja")


def test_care_is_counted_as_in_the_map(w: World) -> None:
    """Jonas is away already: his own day is open without her, the one of both opens only now."""
    away(w, member=M2)
    closing(w, "Kita", d19="Jonas", d20="Anna und Jonas")
    assert f"\nMi 20.01. bist du für „Kita“ eingetragen, {CARE}.\n" in say(w, ASK)
    assert say(w, "ja").endswith("\nEintragen: Betreuung 20.1.: Oma")
    assert "das zählt als offen: Di 19.01. bis Mi 20.01." in say(w, "Betreuung")


def test_care_shows_nothing_private_of_the_other_parent(tmp_path: Path) -> None:
    said = []
    for name in ("without", "with"):
        (tmp_path / name).mkdir()
        world = World(tmp_path / name)
        parents(world)
        closing(world, "Kita", d19="Anna", d20="Jonas")
        if name == "with":
            one(world, "Geheimnis", "01-20", private=True, due_fixed=True, **MINE)
        said.append((say(world, ASK, member=M2), say(world, "ja", member=M2).partition("\n")[2]))
        world.close()
    assert said[0] == said[1] and CARE in said[0][0] and "Eintragen" in said[0][1]


def test_care_the_morning_of_an_open_closing_day(live: Live) -> None:
    w = live.w
    away(w, "Ich bin Dienstag weg")
    closing(w, "Kita", d18="", d19="Anna", d20="Oma", d21="")
    live.go("01-18 07:00")
    assert mornings(live, M1) == []  # alone it is no reason for a briefing
    for day in ("19", "20", "21"):
        one(w, "Tonne", f"01-{day}", due_fixed=True, owner="both")
        live.go(f"01-{day} 07:00")
        texts = [text for _, _, text in live.sent if text.startswith("Guten Morgen")]
        assert len(texts) == 2  # both parents
        assert all(
            ("\n• „Kita“ zu, bei mir steht niemand, der da ist.\n" in f"{text}\n") is (day != "20") for text in texts
        )
        live.sent.clear()
