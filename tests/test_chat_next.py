"""Part W7-2: "Beim nächsten Schwimmen: Badekappe ist zu klein".

Everything goes through `chat.respond`, the real reading of a calendar and whole rounds. 2027: 7, 14, 21 and 28 February
are Sundays; swimming is on Wednesday. All names are made up.
"""

import time as clock
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from confirm_world import M1, M2
from memory_world import active, person, rhythm, set_status
from test_calendar import on, whole
from test_chat_moved import Home

from moss import chat, chat_next, keep, memory
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL

CAP = "Beim nächsten Schwimmen: Badekappe ist zu klein"
SWIMS = [on("Schwimmen", f"2027-{day}") for day in ("02-10", "02-17", "02-24")]
WEEK, MORNING = "2027-02-07 18:00", "2027-02-10 06:45"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Home]:
    made = Home(tmp_path, monkeypatch, capsys)
    made.at("2027-02-07 12:00")
    yield made
    made.w.close()


def number(home: Home) -> int:
    return keep.thoughts(home.conn, M1)[-1].number


def lines(text: str) -> list[str]:
    return [line.removeprefix("• ") for line in text.split("\n") if line.startswith("• Zu „")]


def test_it_is_told_in_the_week_and_on_the_morning_and_then_rests(home: Home) -> None:
    home.first(familie=(None, SWIMS))
    said, n = home.say(CAP), number(home)
    assert said == (
        f"Notiert, nur für dich: „Badekappe ist zu klein“ ({n}). Ich achte auf „Schwimmen“, das nächste Mal am "
        f"Mi 10.02. Teilen: gemeinsam {n}. Weg damit: Vergiss {n}."
    )
    week = home.week(WEEK)
    assert lines(week[M1]) == [f"Zu „Schwimmen“ am Mi 10.02.: „Badekappe ist zu klein“, nur für dich ({n})"]
    assert lines(home.briefing("2027-02-09 06:45")[M1]) == []
    morning = home.briefing(MORNING)
    assert lines(morning[M1]) == [f"Zu „Schwimmen“ heute: „Badekappe ist zu klein“, nur für dich ({n})"]
    assert "Badekappe" not in week[M2] + morning[M2]
    assert lines(home.week("2027-02-14 18:00")[M1] + home.briefing("2027-02-17 06:45")[M1]) == []


def test_each_time_comes_again_and_again(home: Home) -> None:
    home.first(familie=(None, SWIMS))
    assert "Ich achte jedes Mal auf „Schwimmen“, das nächste Mal am Mi 10.02." in home.say(
        "Jedes Mal beim Schwimmen: Euro für den Schrank"
    )
    for day in ("02-10", "02-17", "02-24"):
        assert len(lines(home.briefing(f"2027-{day} 06:45")[M1])) == 1
    assert "schon genannt" not in home.say("zeig Gedanken")


def test_written_on_the_day_itself_it_means_the_next_one(home: Home) -> None:
    home.first(familie=(None, SWIMS))
    home.at("2027-02-10 06:30")
    assert "das nächste Mal am Mi 17.02." in home.say(CAP)
    assert lines(home.briefing(MORNING)[M1]) == []
    assert len(lines(home.briefing("2027-02-17 06:45")[M1])) == 1


def test_without_a_date_moss_says_so_and_finds_a_later_one(home: Home) -> None:
    nothing = "Ich achte auf „Schwimmen“, finde aber noch nichts dafür."
    assert f"{nothing} Einen Kalender lese ich noch nicht. Teilen:" in home.say(CAP)
    home.first(familie=(None, [on("Turnen", "2027-02-10")]))
    assert f"{nothing} Teilen:" in home.say(CAP)
    home.conn.execute("UPDATE calendar SET problem = 'login'")
    assert f"{nothing} Den Kalender konnte ich seit So 07.02. nicht lesen" in home.say(CAP)
    home.then("2027-02-08 12:00", familie=SWIMS)
    assert len(lines(home.briefing(MORNING)[M1])) == 3


def test_a_morning_that_did_not_get_out_counts_for_nothing(home: Home) -> None:
    home.first(familie=(None, SWIMS))
    home.say(CAP)
    assert len(lines(home.week(WEEK)[M1])) == 1  # the week alone does not settle it
    assert len(lines(home.week("2027-02-14 18:00")[M1])) == 1  # moss was off on the 10th
    assert len(lines(home.briefing("2027-02-17 06:45")[M1])) == 1


@pytest.mark.parametrize("is_noted", [True, False])
def test_a_rhythm_that_was_told_the_day_before_sends_a_morning(home: Home, is_noted: bool) -> None:
    swim = rhythm("Schwimmen Mika", first_on=date(2027, 2, 10), every=1, lead_days=1, at=None)
    active(home.conn, swim, now=int(home.now.timestamp()))
    if is_noted:
        assert "das nächste Mal am Mi 10.02. mit „Schwimmen Mika“." in home.say(CAP)
    assert "Morgen: Schwimmen Mika" in home.briefing("2027-02-09 06:45")[M1]
    text = home.briefing(MORNING)[M1]
    assert text.startswith("Guten Morgen. Zu „Schwimmen Mika“ heute: ") if is_noted else text == ""


@pytest.mark.parametrize(
    ("word", "wrong", "right"),
    [
        ("Elternabend", "Eltern kommen zu Besuch", "Elternabend Kita"),
        ("Musikschule", "Schule zu", "Musikschule Jona"),
        ("Zahnarzt Jona", "Zahnarzt Ben", "Kinderzahnarzt Jona"),
        ("Zahnarzt Jona", "Zahnarzt Jonathan", "Zahnarzt Jona"),
    ],
)
def test_a_date_that_is_not_meant_does_not_use_it_up(home: Home, word: str, wrong: str, right: str) -> None:
    active(home.conn, person("Jona", nicknames=()))
    home.first(familie=(None, [on(right, "2027-02-24")]))
    home.say(f"Beim nächsten {word}: Heft mitnehmen")
    home.then("2027-02-08 12:00", familie=[on(wrong, "2027-02-10"), on(right, "2027-02-24")])
    assert lines(home.briefing(MORNING)[M1]) == []
    assert len(lines(home.briefing("2027-02-24 06:45")[M1])) == 1


def test_of_a_rhythm_and_an_appointment_the_earlier_day_counts(home: Home) -> None:
    active(home.conn, rhythm("Schwimmen", first_on=date(2027, 2, 12)), now=int(home.now.timestamp()))
    begun = whole("Schwimmen", "2027-02-06", "2027-02-10")
    home.first(familie=(None, [begun, on("Schwimmen", "2027-02-16")]))
    assert "das nächste Mal am Fr 12.02." in home.say(CAP)
    home.then("2027-02-07 13:00", familie=[on("Schwimmen", "2027-02-11")])
    assert "das nächste Mal am Do 11.02." in home.say(CAP)


def test_many_thoughts_and_many_appointments_are_quick(home: Home) -> None:
    home.first(familie=(None, [on(f"Treffen Gruppe{n} im Haus{n % 97}", "2027-02-10") for n in range(2000)]))
    now = int(home.now.timestamp())
    for n in range(200):
        keep.note_thought(home.conn, M1, f"Gedanke {n}", f"Gruppe{n * 9}", now, is_always=False)
    began = clock.monotonic()
    part = chat_next.weekly(home.conn, M1, date(2027, 2, 7), now)
    assert clock.monotonic() - began < 8
    assert part is not None
    assert [line.text for line in part.lines][3] == "und 197 weitere, alle zeigt: zeig Gedanken"
    morning = chat_next.daily(home.conn, M1, date(2027, 2, 10), now)
    assert morning is not None and [line.number for line in morning.lines].count(None) == 1  # "und 190 weitere"
    assert len(morning.lines) == 11


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("Beim nächsten Mal: Badekappe einpacken", None),
        ("Beim nächsten Schwimmen um 16:30 Badekappe", None),
        ("Beim nächsten Schwimmen: erinnere mich morgen um 8 an die Badekappe", "Morgen"),
        ("Kopf leeren: beim nächsten Schwimmen Badekappe", "Das ist alles neu für mich:"),
        ("Beim nächsten Termin: Versichertenkarte", "Worauf soll ich achten?"),
        (
            f"Beim nächsten Schwimmen: {'Badekappe ' * 25}",
            "Das ist mir zu lang, höchstens 60 Zeichen vor dem Doppelpunkt",
        ),
        ("Beim nächsten Schwimmen: Badekappe \ue000", "Ein Zeichen darin kann ich nicht speichern."),
    ],
    ids=["no word", "clock", "reminder", "list", "says little", "long", "sign"],
)
def test_what_is_no_such_thought_is_not_stored(home: Home, text: str, reply: str | None) -> None:
    now = int(home.now.timestamp())
    if reply is None or reply == "Morgen":  # as before: another part, or Claude, reads it
        assert chat_next.claim(home.conn, M1, text, now, None, None) is None
    else:
        assert home.say(text).startswith(reply)
    assert keep.thoughts(home.conn, M1) == ()


def test_shared_each_parent_hears_only_of_dates_they_see(home: Home) -> None:
    home.first(anna=(M1, SWIMS[:1]), familie=(None, SWIMS[1:2]))
    home.say(CAP)
    n = number(home)
    assert home.say(f"gemeinsam {n}") == (
        f"Geteilt: „Badekappe ist zu klein“ ({n}), beim nächsten „Schwimmen“. Das lest ihr jetzt beide."
    )
    week, morning = home.week(WEEK), home.briefing(MORNING)
    assert len(lines(week[M1])) == len(lines(morning[M1])) == 1
    assert lines(week[M2]) == lines(morning[M2]) == []
    morning = home.briefing("2027-02-17 06:45")  # in the calendar for both
    assert lines(morning[M1]) == []  # the note counts for each of them alone
    assert lines(morning[M2]) == [f"Zu „Schwimmen“ heute: „Badekappe ist zu klein“, vom anderen Elternteil ({n})"]


def test_it_is_never_let_go_like_an_ordinary_thought(home: Home) -> None:
    home.say(CAP)
    keep.carry_out(home.conn, M1, memory.Gathered("thoughts", ("Turnbeutel",)), int(home.now.timestamp()))
    weeks = [home.week(f"2027-{day} 18:00")[M1] for day in ("02-07", "02-14", "02-21", "02-28")]
    assert "1 Gedanke wartet, " in weeks[2] and "Gedanke" not in weeks[3]  # null control
    assert not any("Badekappe" in week for week in weeks)
    n = number(home) - 1
    assert f"„Badekappe ist zu klein“, nur für dich, beim nächsten „Schwimmen“ ({n})\n" in home.say("zeig Gedanken")
    home.then("2027-03-01 12:00") if home.events else home.first(familie=(None, [on("Schwimmen", "2027-03-03")]))
    assert len(lines(home.briefing("2027-03-03 06:45")[M1])) == 1


def test_the_commands_for_such_a_thought(home: Home) -> None:
    home.first(familie=(None, SWIMS))
    home.say(CAP)
    n = number(home)
    assert home.say(f"zeig {n}").endswith(f"\nTeilen: gemeinsam {n}. Planen: plane {n} am … Weg damit: Vergiss {n}.")
    home.briefing(MORNING)
    home.at("2027-02-10 12:00")
    assert home.say("zeig Gedanken").endswith(f"beim nächsten „Schwimmen“, schon genannt ({n})")
    assert home.say(f"behalte {n} bis Oktober") == (
        f"{n} wartet auf „Schwimmen“, nicht auf einen Monat. Geändert habe ich nichts."
    )
    assert home.say(f"behalte {n}") == "Gut, ich spreche es beim nächsten „Schwimmen“ wieder an."
    assert len(lines(home.briefing("2027-02-17 06:45")[M1])) == 1
    [planned] = chat.respond(home.conn, M1, Inbound(CLI_LOCAL, f"plane {n} am 1.3."), home.now)  # without Claude
    assert "aus dem Gedanken" in planned.text
    keep.keep_thought(home.conn, M1, n, None)
    [plan] = memory.entries(home.conn, M1, "plan", "proposed")
    set_status(home.conn, plan.id, "active")
    assert lines(home.briefing("2027-02-24 06:45")[M1]) == []  # its words stand in a plan now
    home.say("Beim nächsten Egon Huber: Salbe mitbringen")
    home.say("Beim nächsten Fotografen: Hemd")
    for typed in (f"Vergiss {number(home)}", "Vergiss Egon Huber"):
        assert "vergessen" in home.say(typed).lower()
        home.say("ja")
    assert keep.thoughts(home.conn, M1) == ()
