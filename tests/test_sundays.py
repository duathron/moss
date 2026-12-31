"""Part W9-2: the two Sundays, and what comes of the answers. Each case was seen red once with its fault built in.

Anna is M1 and Jonas is M2. 2027: 1 February is a Monday, 7 and 14 February are Sundays. Who begins on that Monday has
the first Sunday on day 7 and the second one on day 14; who begins on Friday the 5th has them on day 10 and day 17.
"""

import re
import runpy
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from datetime import date, time, timedelta
from pathlib import Path

import pytest
from confirm_world import M1, M2, under
from memory_world import active, person, plan, rhythm, step, stock
from test_agenda import MINE, at, d, todo
from test_notify import DAY, FOLLOWUP, WEEK
from test_settling import Claude, Home, fresh, home, late_knew
from thinking_store import DOOR, Fake, family_store, put_in_place
from thinking_store import answer as claude_says
from thinking_store import plan as old_plan
from thinking_world import step as told_step

from moss import audit, briefing, cli_text, keep, late, memory, notify, pilot, settling, store, sundays, thinking
from moss.agenda import Item
from moss.channel import NotSent
from moss.memory import Fact, Plan
from moss.thinking import Connection, Leftover

FIRST = "Bis zu drei kurze Fragen"
OVERVIEW = "So habe ich euch verstanden"
AREAS = ("school", "birthdays", "shopping", "household", "animals", "dates")

__all__ = ("fresh", "home")  # fixtures


def begin(home: Home, day: str, *members: int) -> None:
    for member in members or (M1,):
        settling.begin(home.conn, member, int(at(f"{day} 20:00").timestamp()))
        for topic in (*settling._FIRST_DAY, *AREAS):
            settling._settle(home.conn, member, topic, int(at(f"{day} 20:00").timestamp()))


def says(home: Home, member: int, **who: str) -> None:
    """What this parent has answered about the areas."""
    for topic, answer in who.items():
        settling._settle(home.conn, member, topic, 0, answer=answer)  # type: ignore[arg-type]


def ideas(home: Home, count: int, made: str = "02-06 12:00") -> None:
    """Proposals of moss."""
    for n in range(count):
        steps = (step(f"Schritt {n}", due_on=d("02-20")),)
        content = plan(f"Idee {n}", target_on=d(f"02-{21 + n}"), origin="outlook", steps=steps)
        now = int(at(made).timestamp())
        assert memory.propose(home.conn, content, created_by=None, private=False, health=False, now=now)


def ask(home: Home, topic: settling.Topic) -> None:
    """Only this one is open."""
    home.conn.execute("DELETE FROM settling_question WHERE sunday > 0")
    settling._put(home.conn, M1, topic, home.now)


def texts(home: Home, member: int = M1) -> list[str]:
    return [text for who, _, text in home.sent if who == member]


def setting(home: Home, member: int = M1) -> tuple[int | None, int | None]:
    return home.conn.execute("SELECT most_new, lead FROM settling WHERE member_id = ?", (member,)).fetchone()


# ---- the first Sunday --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("begun", "sunday"), [("02-04", "02-07"), ("02-05", "02-14")])
def test_the_first_sunday_is_from_the_fourth_day_on(home: Home, begun: str, sunday: str) -> None:
    begin(home, begun)
    ideas(home, 1)
    home.go("02-07 18:00", "02-07 18:15")
    if sunday != "02-07":
        assert home.to(M1, FIRST) == []
        home.go("02-14 18:00", "02-14 18:15")
    assert home.to(M1, FIRST) == [f"{sunday} 18:00"] and home.to(M2, FIRST) == []
    assert texts(home)[-1].startswith(FIRST)  # below the briefing and what it has announced
    assert " „Idee 0“," in texts(home)[-2]


def test_the_next_question_comes_only_after_the_answer(home: Home) -> None:
    begin(home, "02-01")
    home.go("02-07 18:00", "02-07 18:30", "02-07 20:00")
    assert len(home.to(M1, FIRST)) == 1 and home.states()["amount"] == [1, "open", None]
    assert home.say("nützlich", "02-07 20:01") != cli_text.UNKNOWN_TEXT  # it is for the weekly briefing
    assert home.conn.execute("SELECT count(*) FROM app_meta WHERE key LIKE 'success-%'").fetchone() == (1,)
    said = home.say("Das waren zu viele", "02-07 20:02")
    assert "nur einen Vorschlag" in said and said.endswith(settling.SUNDAY_TEXTS["lead"])
    said = home.say("Überspringen")
    assert said == f"{settling.SKIPPED_TEXT}\n{settling.SUNDAY_TEXTS['missing']}"
    assert "nichts dabei" not in home.say("nichts dabei")  # for the briefing too, not what was missing
    assert home.states()["missing"][1:] == ["open", None]
    assert "„Ein Hinweis auf die Ferien“" in home.say("Ein Hinweis auf die Ferien")
    home.go("02-07 20:30")
    assert len(home.to(M1)) == 2  # the briefing and the one message


def test_a_question_that_did_not_get_out_was_not_asked(home: Home) -> None:
    begin(home, "02-01")

    def refuse(member: int, text: str) -> None:
        if text.startswith(FIRST):
            raise NotSent

    home.before = refuse
    home.go("02-07 18:00")
    assert "amount" not in home.states()
    home.before = lambda member, text: None
    home.restart()
    home.go("02-07 18:10", "02-07 18:20")
    assert home.to(M1, FIRST) == ["02-07 18:10"]
    # the answer with the next question in it is lost: that question comes by itself
    spoken = late.Spoken(home.conn, home.now)
    home.now += 60
    assert spoken.begin(M1, 1, home.now, home.now)
    home.say("passt")
    spoken.lost(M1, home.now, home.now, may_repeat=False)
    assert "lead" not in home.states()
    home.go("02-07 18:40")
    assert settling.SUNDAY_TEXTS["lead"] in texts(home)


def test_a_week_caught_up_on_monday_brings_the_one_question_of_that_day(home: Home) -> None:
    begin(home, "02-01")
    home.conn.execute("DELETE FROM settling_question WHERE topic = 'school'")
    active(home.conn, Fact("institution", "Kita Sonnenschein"))
    memory.set_marker(home.conn, f"weekly-{M1}", "2027-01-31")
    morning = home.morning("02-08")  # nothing ran on Sunday
    assert DAY in morning and "Kita und Schule" not in morning
    home.go("02-08 18:00")
    assert home.to(M1, FIRST) == ["02-08 18:00"]
    morning = home.morning("02-09")  # one question a day
    assert "etwas Nützliches" in morning and "Kita und Schule" not in morning
    assert "Kita und Schule" in home.morning("02-10")


def test_twice_without_an_answer_and_later(fresh: Callable[[], Home]) -> None:
    for said, reply in (("", ""), ("später", settling.NEXT_SUNDAY_TEXT)):
        home = fresh()
        begin(home, "02-01")
        home.go("02-07 18:00")
        if said:
            assert home.say(said, "02-07 19:00") == reply
        assert home.say("zu viel", "02-08 19:00") == cli_text.UNKNOWN_TEXT  # over with the morning
        home.go("02-14 18:00", "02-15 18:00")
        last = texts(home)[-1]
        assert last.startswith(OVERVIEW) and last.endswith(settling.SUNDAY_TEXTS["amount"])
        assert settling.SUNDAY_TEXTS["lead"] not in last
        said = home.say("zu wenig", "02-15 19:00")
        assert "bis zu fünf" in said and settling.SUNDAY_TEXTS["lead"] not in said  # nothing new on the second one
        home.go("02-21 18:00", "02-28 18:00")
        assert len(home.to(M1, FIRST, OVERVIEW)) == 2


def test_what_was_missing_stays_here_and_other_things_go_out(home: Home) -> None:
    claude = Claude()
    begin(home, "02-01", M1, M2)
    settling._put(home.conn, M1, "missing", int(at("02-07 18:00").timestamp()))
    long = "Mir hat gefehlt, dass der Trockner kaputt ist und wir vor dem Urlaub dringend einen neuen Trockner brauchen"
    assert long in home.say(long, "02-07 18:05", claude=claude)
    assert claude.calls == []
    ask(home, "missing")
    assert settling.before(home.conn, M1, home.now).stays_here  # the second lock, if no code takes the message
    said = home.say("Warum kam eigentlich kein Hinweis auf den Elternabend in der Schule?", claude=claude)
    assert claude.calls == [], said
    ask(home, "missing")
    assert "noch offen" in home.say("Ach so") and "„Mehr Ideen“" in home.say("Mehr Ideen")
    says(home, M1, missing=long)
    assert long in home.say("Einspielen") and long not in home.say("Einspielen", member=M2)
    assert home.say("Gefehlt: " + "x" * 501) == sundays.MISSING_LONG_TEXT
    ask(home, "amount")
    home.say(LOUD, "02-12 12:00", claude=claude)
    assert claude.reads == 1  # with another question, and days later, it is a message like every other


LOUD = "Der Trockner ist kaputt, wir brauchen dringend einen neuen vor dem Urlaub"


def test_no_way_leads_from_what_was_missing_to_claude(
    fresh: Callable[[], Home], caplog: pytest.LogCaptureFixture
) -> None:
    """The ways of S1. What is said, one after the other; `None`: nothing was asked before."""
    caplog.set_level(0)
    evening = "02-07 18:05"
    ways: tuple[tuple[str | None, tuple[tuple[str, str], ...]], ...] = (
        ("missing", ((LOUD, "02-08 07:10"),)),  # after the briefing of Monday
        ("missing", ((LOUD, evening), (f"Und noch etwas: {LOUD}", "02-07 18:06"))),
        ("reminder", ((LOUD, "02-07 19:10"),)),
        ("missing", (("später", evening), (LOUD, "02-07 18:30"))),
        ("missing", (("Überspringen", evening), (LOUD, "02-07 18:30"))),
        ("missing", ((LOUD, evening), ("plane das", "02-07 18:06"))),
        ("amount", (("zu viel, der Streit mit der Chefin kostet mich alle Kraft", evening), ("plane das", evening))),
        (None, ((f"Gefehlt: Warum? {LOUD}", evening), ("plane das", evening))),
        (None, ((f"gefehlt hat mir, dass du merkst: {LOUD}", evening),)),
        (None, ((f"Mir hat gefehlt, dass du merkst: {LOUD}", evening),)),
        (None, ((f"Es hat mir ein Hinweis gefehlt: {LOUD}", evening),)),
        (None, ((f"gefelt: {LOUD}", evening), (LOUD, "02-07 18:14"))),
        ("missing", (("später", evening), ("ja", "02-07 18:30"))),  # too short to be held back with a word
    )
    for before, said in ways:
        home, claude = fresh(), Claude()
        begin(home, "02-01", M1, M2)
        home.now = int(at("02-07 18:00").timestamp())
        if before in ("missing", "amount", "reminder"):
            settling._put(home.conn, M1, "missing" if before == "reminder" else before, home.now)  # type: ignore[arg-type]
        if before == "reminder":
            home.say("Erinnere mich am 7.2.2027 um 19 Uhr an den Müll")
            home.say("ja")
            home.go("02-07 19:00")
        for text, when in said:
            home.say(text, when, claude=claude)
        assert claude.calls == [], said
        assert "Trockner" not in repr([text for who, _, text in home.sent if who == M2])
    assert "Trockner" not in caplog.text and "Chefin" not in caplog.text
    home, claude = fresh(), Claude()  # the door does open: without the question, and after the protection has ended
    begin(home, "02-01")
    home.say(LOUD, evening, claude=claude)
    assert len(claude.calls) == 1
    home.say("Gefehlt: Ferien", evening, claude=claude)
    assert home.say(LOUD, "02-07 18:14", claude=claude).endswith(sundays.NOT_SENT_TEXT) and len(claude.calls) == 1
    home.say(LOUD, "02-07 18:14", claude=claude)  # the same again: it was meant for moss
    assert len(claude.calls) == 2


def test_nothing_was_missing_and_nothing_was_written(home: Home) -> None:
    begin(home, "02-01")
    home.now = int(at("02-07 18:00").timestamp())
    for text in ("nö", "nee", "passt", "alles gut", "nichts, alles super", "Top!", "mir fällt nichts ein"):
        ask(home, "missing")
        assert home.say(text).startswith(sundays.NOTHING_MISSING_TEXT), text
        assert home.states()["missing"][1:] == ["answered", None]
    assert home.say("Gefehlt: nichts") == sundays.NOTHING_MISSING_TEXT
    ask(home, "missing")
    assert home.say("kannst du später nochmal fragen") == settling.NEXT_SUNDAY_TEXT
    for text in ("Gefehlt:", "Gefehlt: \n", "Gefehlt: \0"):
        assert home.say(text) == sundays.MISSING_EMPTY_TEXT
    assert home.states()["missing"][1:] == ["open", None]
    assert "„Ferien heute“" in home.say("Gefehlt: Ferien\n\0heute")


# ---- how much, how early -----------------------------------------------------------------------------------------


def test_how_much_and_how_early_are_read_from_short_answers(home: Home) -> None:
    begin(home, "02-01")
    said = {
        "amount": {
            "zu viel": (1, None),
            "es war viel zu viel": (1, None),
            "weniger bitte": (1, None),
            "zu wenig": (5, None),
            "passt so": (3, None),
            "nein, passt": (3, None),
            "eher zu viel als zu wenig": (1, None),
        },
        # the trap: what came too early shall come later
        "lead": {"zu früh": (None, -1), "eher zu spät": (None, 1), "passt": (None, 0), "etwas später": (None, -1)},
    }
    for topic, forms in said.items():
        for text, wanted in forms.items():
            home.conn.execute("UPDATE settling SET most_new = NULL, lead = NULL")
            home.now = int(at("02-07 18:00").timestamp())
            ask(home, topic)  # type: ignore[arg-type]
            home.say(text)
            assert setting(home) == wanted, text
        for text in ("nicht zu viel", "ja"):
            ask(home, topic)  # type: ignore[arg-type]
            assert "noch offen" in home.say(text), text
        before = setting(home)
        ask(home, topic)  # type: ignore[arg-type]
        home.say("zu viel 31, zu früh 32")
        assert setting(home) == before
        # the word of an answer, and behind it something else: another message
        others = {
            "amount": "mehr Milch kaufen|mehr Zeit bitte|zu wenig Windeln|zu viel los heute|zu viel Wäsche"
            "|weniger Zucker kaufen|zu viel. Morgen Milch kaufen",
            "lead": "später noch Oma anrufen|Später Müll rausbringen|zu spät dran heute|früher Feierabend machen",
        }
        for text in others[topic].split("|"):
            ask(home, topic)  # type: ignore[arg-type]
            home.say(text)
            assert (setting(home), home.states()[topic][1]) == (before, "open"), text
        ask(home, topic)  # type: ignore[arg-type]
        word = {"amount": "zu viel", "lead": "zu früh"}[topic]
        assert f"einzeln: „ja 4“, „{word}“" in home.say(f"ja 4, {word}") and setting(home) == before
        for text in (f"{word}, leider", f"{word} für mich, weil alles auf einmal kommt", f"Ja. {word.capitalize()}!"):
            ask(home, topic)  # type: ignore[arg-type]
            home.say(text)
            assert home.states()[topic][1] == "answered", text
    home.conn.execute("UPDATE settling SET most_new = NULL, lead = NULL")
    # at any time, one step after the other, and with the way back
    for text, wanted in (
        ("Vorschläge: weniger", (1, None)),
        ("Vorschläge: weniger", (1, None)),
        ("mehr Vorschläge", (3, None)),
        ("Vorlauf: später", (3, -1)),
        ("Vorlauf: früher", (3, 0)),
        ("Vorlauf: zu spät", (3, 1)),
    ):
        home.say(text, "03-20 10:00")
        assert setting(home) == wanted, text
    assert "Vorlauf: später" in home.say("zurück")
    home.say("Vorschlag 5")
    assert setting(home) == (3, 1)


def test_less_means_one_by_name_and_no_deadline_is_missing(home: Home) -> None:
    begin(home, "02-01", M1, M2)
    ideas(home, 4)
    todo(home.w, "Reisepass abholen", "02-10", **MINE, due_fixed=True)
    home.say("Erinnere mich am 8.2.2027 um 9 Uhr an den Zahnarzt", "02-06 12:00")
    home.say("ja")
    assert "Ab dem nächsten Wochenbriefing" in home.say("Vorschläge: weniger")
    home.go("02-07 18:00", "02-07 18:15", "02-08 09:00")
    week, other = (next(text for text in texts(home, one) if text.startswith(WEEK)) for one in (M1, M2))
    assert (week.count(" „Idee "), other.count(" „Idee ")) == (1, 3) and "Reisepass abholen" in week
    assert (
        "\n• 3 weitere Vorschläge, alle zeigt: zeig\n" in week
        and "\n• 1 weiterer Vorschlag, zu sehen mit: zeig\n" in other
    )
    assert any("Zahnarzt" in text for text in texts(home)[-2:])


def test_a_proposal_for_this_week_is_always_named(home: Home) -> None:
    begin(home, "02-01", M1, M2)
    ideas(home, 3)
    for title, fixed, target in (("Anmeldung", "02-14", "02-28"), ("Elternabend", "02-20", "02-09")):
        steps = (step("Zettel abgeben", due_on=d(fixed), due_fixed=True),)
        content = plan(title, target_on=d(target), origin="outlook", steps=steps)
        now = int(at("02-06 12:00").timestamp())
        assert memory.propose(home.conn, content, created_by=None, private=False, health=False, now=now)
    home.say("Vorschläge: weniger", "02-06 12:00")
    home.go("02-07 18:00", "02-07 18:15")
    [week] = [text for text in texts(home) if text.startswith(WEEK)]
    assert [week.count(f" „{name}") for name in ("Anmeldung", "Elternabend", "Idee")] == [1, 1, 0]
    assert "\n• 3 weitere Vorschläge, alle zeigt: zeig\n" in week


def test_a_setting_ends_what_back_can_reach(home: Home) -> None:
    begin(home, "02-01")
    for text in ("Vorschläge: mehr", "Vorlauf: später", "Gefehlt: Ferien", "Einspielen neu"):
        number = todo(home.w, "Kerzen kaufen", "02-10", **MINE)
        home.say(f"erledigt {number}", "02-06 12:00")
        home.say(text)
        home.say("zurück")
        assert home.conn.execute("SELECT status FROM step WHERE id = ?", (number,)).fetchone() == ("done",), text


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    yield from family_store(tmp_path)


def test_the_lead_moves_only_new_steps_without_a_day(conn: sqlite3.Connection, fake: Fake) -> None:
    """Friday, 15 January; the theatre is on 20 February, the short trip on 5 February."""

    def days(first: int | None, second: int | None, target: str, *steps: str) -> list[str]:
        for member, lead in ((M1, first), (M2, second)):
            conn.execute("INSERT OR IGNORE INTO settling (member_id, begun_at) VALUES (?, 0)", (member,))
            conn.execute("UPDATE settling SET lead = ? WHERE member_id = ?", (lead, member))
        fake.answers = [
            claude_says(*(told_step(f"Schritt {n}", day) for n, day in enumerate(steps)), zieltag=target, fragen=[])
        ]
        order = thinking.Order("Theater, Anmeldung bis 1. Februar", "person", date.fromisoformat(target), False)
        result = thinking.think(conn, DOOR, order, (), asked_by=M1, now=int(at("01-15 09:00").timestamp()))
        entry = memory.entry(conn, memory.SHARED, result.number or 0)
        assert entry is not None and isinstance(entry.content, Plan)
        found = {one.text: f"{one.due_on:%m-%d}" for one in entry.content.steps}
        return [found[f"Schritt {n}"] for n in range(len(steps))]

    far = ("2027-02-20", "2027-02-01", "2027-02-10", "2027-01-18", "2027-02-17")  # the first one is the fixed day
    assert days(None, None, *far) == ["02-01", "02-10", "01-18", "02-17"]
    # "zu früh": later, but before the day, and before the next fixed day, for which the step may be there
    assert days(-1, None, *far) == ["02-01", "02-17", "01-25", "02-19"]
    close = ("2027-02-20", "2027-02-01", "2027-01-28", "2027-02-19", "2027-02-20", "2027-01-31")
    assert days(-1, None, *close) == ["02-01", "01-31", "02-19", "02-20", "01-31"]
    assert days(1, 1, *far) == ["02-01", "02-03", "01-16", "02-10"]  # earlier, never before tomorrow
    assert days(1, -1, *far) == days(1, 0, *far) == ["02-01", "02-10", "01-18", "02-17"]
    assert days(None, 1, "2027-02-05", "2027-01-25") == ["01-22"]  # soon: three days
    assert days(None, -1, "2027-02-05", "2027-01-25") == ["01-28"]
    assert thinking.led_day(d("02-20"), d("02-20"), d("01-15"), -1) == d("02-20")  # never the other way round
    conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert days(None, 1, *far) == ["02-01", "02-10", "01-18", "02-17"]  # who is gone has no say
    # an idea of moss has it too
    conn.execute("UPDATE settling SET lead = 1 WHERE member_id = ?", (M1,))
    fake.answers = [claude_says(told_step("Lampions kaufen", "2027-02-10"), zieltag="2027-02-20", fragen=[])]
    pick = thinking.Event(d("02-20"), None, "Lichterfest im Garten")
    result = thinking.think_pick(conn, DOOR, pick, (), int(at("01-15 09:00").timestamp()))
    assert result.number is not None
    due = conn.execute("SELECT due_on FROM step WHERE text = 'Lampions kaufen'").fetchall()
    assert due == [("2027-02-03",)]


def test_a_distance_that_a_parent_has_given_stays(conn: sqlite3.Connection, fake: Fake) -> None:
    """The party is on 20 February, `lead` 1: what nobody has said moves a week."""
    conn.execute("UPDATE settling SET lead = 1 WHERE member_id = ?", (M1,))
    now, moved, kept = int(at("01-15 09:00").timestamp()), "02-06", "02-13"
    for said, cake, games in (
        ("", moved, moved),
        ("eine Woche vorher Kuchen bestellen", kept, kept),  # the other one of that day too
        ("sieben Tage vor dem Fest den Kuchen bestellen", kept, kept),
        ("Kuchen zwei Wochen vorher bestellen", kept, kept),  # not the day of this step: none moves
        ("ein paar Tage vorher Blumen holen", kept, kept),
    ):
        steps = (told_step("Kuchen bestellen", "2027-02-13"), told_step("Spiele ausdenken", "2027-02-13"))
        fake.answers = [claude_says(*steps, zieltag="2027-02-20", fragen=[])]
        order = thinking.Order(f"Gartenfest, {said}", "person", d("02-20"), False)
        number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=now).number
        entry = memory.entry(conn, memory.SHARED, number or 0)
        assert entry is not None and isinstance(entry.content, Plan)
        found = {one.text: f"{one.due_on:%m-%d}" for one in entry.content.steps}
        assert (found["Kuchen bestellen"], found["Spiele ausdenken"]) == (cake, games), said
    # in an answer as well
    for said, day in (("Wir sind zu viert", "02-03"), ("Wir sind vier, drei Tage davor Blumen holen", "02-10")):
        number = memory.propose(conn, old_plan(), created_by=M1, private=False, health=False, now=now)
        fake.answers = [claude_says(told_step("Babysitter fragen", "2027-02-10"), fragen=[])]
        result = thinking.refine(conn, DOOR, number, (said,), (), asked_by=M1, now=now)
        entry = memory.entry(conn, memory.SHARED, result.number or 0)
        assert entry is not None and isinstance(entry.content, Plan)
        assert {f"{one.due_on:%m-%d}" for one in entry.content.steps if one.text == "Babysitter fragen"} == {day}


def test_a_step_moves_only_once_when_a_plan_is_thought_through_again(conn: sqlite3.Connection, fake: Fake) -> None:
    conn.execute("UPDATE settling SET lead = 1 WHERE member_id = ?", (M1,))
    now = int(at("01-15 09:00").timestamp())
    number = memory.propose(conn, old_plan(), created_by=M1, private=False, health=False, now=now)
    fake.answers = [
        claude_says(told_step("Programm lesen", "2027-02-05"), told_step("Babysitter fragen", "2027-02-10"), fragen=[])
    ]
    result = thinking.refine(conn, DOOR, number, ("Wir sind zu viert",), (), asked_by=M1, now=now)
    entry = memory.entry(conn, memory.SHARED, result.number or 0)
    assert entry is not None and isinstance(entry.content, Plan)
    found = {one.text: f"{one.due_on:%m-%d}" for one in entry.content.steps}
    assert found == {"Karten kaufen": "02-01", "Programm lesen": "02-05", "Babysitter fragen": "02-03"}


# ---- "meist Jonas" -----------------------------------------------------------------------------------------------


def lines(home: Home, member: int, day: str = "02-07") -> str:
    """The weekly briefing of this parent."""
    before = len(home.sent)
    home.go(f"{day} 18:00")
    return next(text for who, _, text in home.sent[before:] if who == member and text.startswith(WEEK))


def name_both(home: Home) -> None:
    for member, name in ((M1, "Anna Muster"), (M2, "Jonas Muster")):
        number = active(home.conn, person(name, nicknames=(), role="parent", born_on=None))
        home.conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (number, member))
    active(home.conn, person("Mika Muster", nicknames=(), born_on=None))


def test_the_table_of_the_answers(fresh: Callable[[], Home]) -> None:
    table = (
        ("me", "other", ", meist du", ", meist Anna"),
        ("other", "me", ", meist Jonas", ", meist du"),
        ("me", "me", "", ""),
        ("other", "other", "", ""),
        ("me", "both", "", ""),
        ("turns", "turns", "", ""),
        ("me", None, "", ""),  # the other one has not answered: not a word
    )
    for first, second, *seen in table:
        home = fresh()
        name_both(home)
        begin(home, "02-01", M1, M2)
        says(home, M1, shopping=first)
        if second is not None:
            says(home, M2, shopping=second)
        todo(home.w, "Einkauf erledigen", "02-10")
        home.go("02-07 18:00")
        for member, word in zip((M1, M2), seen, strict=True):
            [week] = [text for text in texts(home, member) if text.startswith(WEEK)]
            [line] = [one for one in week.splitlines() if one.startswith("• Einkauf erledigen")]
            assert re.search(rf"Einkauf erledigen(?:, Plan Einkauf erledigen)?{word} \(\d+\)$", line), line
        shown, other = (home.say("Einspielen", "02-07 20:00", member=member) for member in (M1, M2))
        is_apart = {first, second} in ({"me"}, {"other"})
        for text in (shown, other):
            assert ("Beim Einkauf seht ihr das verschieden, klärt es kurz." in text) is is_apart
        if second is None:
            assert "Einkauf und Vorräte: meistens du." in shown and "Einkauf und Vorräte: " not in other


def test_the_word_stands_beside_steps_stock_and_rhythms_and_never_beside_these(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    for goal in ("GOAL", "WEEK_GOAL"):  # every line is looked at
        monkeypatch.setattr(briefing, goal, 10_000)
    name_both(home)
    begin(home, "02-01", M1, M2)
    mine = dict.fromkeys(AREAS, "other")
    says(home, M1, **mine)
    says(home, M2, **dict.fromkeys(AREAS, "me"))
    active(home.conn, stock("Katzenfutter", counted_on=d("02-01"), amount=900))
    active(home.conn, rhythm("Papiermüll rausstellen", first_on=d("02-10")))
    with_word = {"Kitarucksack packen": "Kitarucksack", "Kuchen für den Geburtstag backen": "Kuchen"}
    without = {
        "Einkauf für den Geburtstag": {},  # two areas
        "Angebot prüfen": {},  # none
        "Hundert Euro an Frau Müller": {},  # no dog, no bin
        "Schulbuch bestellen": MINE,  # it has an owner
        "Hausaufgaben ansehen": {"private": True},
        "Geschenk für Jonas kaufen": {},
        "Geschenk besorgen": {},  # nobody knows for whom
        "Geburtstag von Anna planen": {},
        "Klassentreffen organisieren": {},
        "Zeugnisse für Bewerbung kopieren": {},
        "Winterstreu kaufen": {},
        "Regentonne reparieren": {},
    }
    for text in with_word:
        todo(home.w, text, "02-10")
    for text, more in without.items():
        todo(home.w, text, "02-10", **more)
    week = lines(home, M1).splitlines()
    for text in (*with_word, "Katzenfutter", "Papiermüll rausstellen"):
        [line] = [one for one in week if text in one]
        assert re.search(r", meist Jonas(?: \(\d+\))?$", line), line
    for text in without:
        [line] = [one for one in week if f"• {text}, " in one]
        assert "meist" not in line, line
    assert "Papiermüll rausstellen, meist Jonas" in home.morning("02-09")
    assert "packen, meist Jonas (" in home.morning("02-10")
    assert "meist" not in "\n".join(text for _, _, text in home.sent if text.startswith(FOLLOWUP))


def test_the_word_never_goes_to_claude(home: Home) -> None:
    name_both(home)
    begin(home, "02-01", M1, M2)
    says(home, M1, shopping="other")
    says(home, M2, shopping="me")
    todo(home.w, "Einkauf für die Woche", "02-10")
    assert "meist Jonas" in lines(home, M1)
    claude = Claude()
    home.say("Der Wocheneinkauf hat sich doch schon längst irgendwie von selbst geregelt", "02-07 20:00", claude=claude)
    assert claude.calls and "meist" not in repr(claude.calls)
    for name in ("thinking", "lookahead", "chat_match", "brain", "claude"):
        source = Path(sundays.__file__).with_name(f"{name}.py").read_text()
        assert "sundays" not in source and "usually" not in source


# ---- the overview ------------------------------------------------------------------------------------------------


def test_the_overview_of_the_second_sunday(home: Home) -> None:
    name_both(home)
    begin(home, "02-01", M1, M2)
    says(home, M1, birthdays="me", shopping="me", household="both")
    says(home, M2, birthdays="me", shopping="other", household="both")
    home.say("Regel: Am Sonntag kocht Papa", "02-06 12:00")
    home.say("ja")
    home.say("Vorschläge: weniger", member=M1)
    home.say("Vorlauf: später", member=M2)
    # no reply tells what the other one has said
    alone = home.say("Vorlauf: später", member=M2)
    home.say("Vorlauf: früher", member=M1)
    assert home.say("Vorlauf: später", member=M2) == alone
    home.say("Vorlauf: später", member=M1)
    home.say("Briefing um 9", member=M2)
    home.say("Gefehlt: Hinweis auf die Ferien", member=M2)
    home.go("02-07 18:00")
    assert home.to(M1, OVERVIEW) == []
    home.go("02-14 18:00", "02-14 18:15", "02-15 18:00", "02-16 18:00", "02-21 18:00", "02-22 18:00")
    assert home.to(M1, OVERVIEW) == home.to(M2, OVERVIEW) == ["02-15 18:00"]
    anna, jonas = (next(t for t in texts(home, one) if t.startswith(OVERVIEW)) for one in (M1, M2))
    for text in (anna, jonas):
        assert "Bei Geburtstagen seht ihr das verschieden, klärt es kurz." in text
        assert "Haushalt und Tonnen: ihr beide." in text and "Am Sonntag kocht Papa" in text
    assert "Einkauf und Vorräte: meistens du." in anna and "Einkauf und Vorräte: meistens Anna." in jonas
    assert (
        "Vorschläge am Sonntag: einer und dazu, was dringend ist." in anna
        and "Vorschläge am Sonntag: bis zu drei." in jonas
    )
    assert "um 06:45 Uhr" in anna and "09:00" not in anna and "um 09:00 Uhr" in jonas
    assert "später." in jonas and "wie am Anfang." in anna
    assert "Ferien" in jonas and "Ferien" not in anna
    # every command that it names does something
    for command in ("Geburtstage: beide", "Haushalt: ich", "Briefing um 8", "Vorschläge: mehr", "Vorlauf: später"):
        assert command in anna and home.say(command, "02-22 10:00") != cli_text.UNKNOWN_TEXT


def test_an_answer_waits_a_week_for_the_other_parent(fresh: Callable[[], Home]) -> None:
    """Row 8 too: with only one parent everything comes."""
    for begins, seen in (("", "02-15"), ("02-12", "02-22"), ("02-01", "02-15")):
        home = fresh()
        name_both(home)
        begin(home, "02-01", M1)
        says(home, M1, shopping="me")
        if begins:
            begin(home, begins, M2)
        number = todo(home.w, "Einkauf erledigen", "03-10")
        home.through("02-07 18:00", "02-07 19:00")
        home.through("02-14 18:00", "02-14 19:00")
        home.through("02-15 18:00", "02-15 19:00")
        assert len(home.to(M1, FIRST)) == len(home.to(M1, OVERVIEW)) == 1
        assert "Einkauf und Vorräte: meistens du." in texts(home)[-1]
        assert bool(home.to(M2, FIRST, OVERVIEW)) == (begins == "02-01")
        found = Item("week", "step", number, "Einkauf erledigen", d("02-14"), False, owner="open", title="Woche")
        days = [d("02-15") + timedelta(days=n) for n in range(12)]
        word = {day: sundays.usually(home.conn, M2, found, day) for day in days}
        assert word == {day: ", meist Anna" if day >= d(seen) else "" for day in days}
        # her own answer stands beside it from her own overview on, whatever the other one does
        assert {sundays.usually(home.conn, M1, found, day) for day in days} == {", meist du"}


def test_begin_again_is_for_one_parent_alone(home: Home, caplog: pytest.LogCaptureFixture) -> None:
    begin(home, "02-01", M1, M2)
    says(home, M1, shopping="me")
    says(home, M2, shopping="other")
    home.say("Vorschläge: weniger", "02-10 10:00")
    home.conn.execute("UPDATE settling SET agreed_at = ?", (home.now,))
    home.say("Gefehlt: Hinweis auf die Ferien")
    settling._settle(home.conn, M1, "counts", home.now, "skipped")
    for text in ("Einspielen noch einmal", "Einspielen nochmal", "zeig Einspielen"):
        assert home.say(text).startswith(OVERVIEW), text
    home.now = int(at("03-01 10:00").timestamp())
    settling._put(home.conn, M1, "lead", home.now)  # still open while it begins again
    other = home.states(M2), home.begun(M2)
    assert home.say("Einspielen neu", "03-01 10:00") == sundays.AGAIN_TEXT  # a Monday
    assert "KeyError" not in caplog.text
    assert (home.states(M2), home.begun(M2)) == other
    assert setting(home) == (1, None) and "shopping" not in home.states()
    assert home.conn.execute("SELECT count(*) FROM settling WHERE agreed_at IS NOT NULL").fetchone() == (2,)
    assert "Wann soll dein Morgenbriefing" in home.morning("03-02")
    home.go("03-07 18:00", "03-14 18:00", "03-15 18:00")
    assert home.to(M1, FIRST) == ["03-07 18:00"] and home.to(M1, OVERVIEW) == ["03-15 18:00"]
    assert home.states()["counts"][1] == "skipped"
    # what was missing is there until there is a new answer, and moss asks for it again
    assert "Ferien" in home.say("Einspielen") and "missing" not in settling._asked(home.conn, M1)
    home.say("Gefehlt: Müllkalender")
    assert "Müllkalender" in home.say("Einspielen") and "Ferien" not in repr(home.states())


def test_the_first_sunday_was_missed(home: Home) -> None:
    begin(home, "02-01")
    home.go("02-14 18:00")
    assert home.to(M1, FIRST) == ["02-14 18:00"] and home.to(M1, OVERVIEW) == []
    assert settling.SUNDAY_TEXTS["lead"] in home.say("passt", "02-14 18:05")
    assert home.say("später") == settling.NEXT_SUNDAY_TEXT + settling.LATER_IS_NO_LEAD_TEXT
    home.go("02-21 18:00", "02-22 18:00", "02-28 18:00")
    assert home.to(M1, OVERVIEW) == ["02-22 18:00"] and texts(home)[-2].endswith(settling.SUNDAY_TEXTS["lead"])


def test_an_error_costs_no_briefing_and_no_peace(fresh: Callable[[], Home], monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> str:
        raise ValueError

    for module, name in ((pilot, "summary"), (keep, "most_new"), (sundays, "usually"), (sundays, "due")):
        home = fresh()
        begin(home, "02-01")
        ideas(home, 4)
        todo(home.w, "Kerzen kaufen", "02-10")
        with monkeypatch.context() as m:
            m.setattr(module, name, broken)
            home.go("02-07 18:00", "02-07 18:15")
        [week] = [text for text in texts(home) if text.startswith(WEEK)]
        assert week.count(" „Idee ") == 3, name
    home = fresh()
    begin(home, "02-01")
    monkeypatch.setattr(settling, "_put", broken)  # the note after it is out
    home.go(*(f"02-07 18:{minute:02}" for minute in range(40)))
    assert len(home.to(M1, FIRST)) == 2


# ---- the sums and the list of messages ---------------------------------------------------------------------------


def test_the_sums_of_the_week(home: Home) -> None:
    home.now = int(at("02-02 10:00").timestamp())
    home.agree()

    def summary(day: str = "02-07 18:00") -> str:
        moment = at(day)
        return pilot.summary(home.conn, int(moment.timestamp()), settling.sunday_of(moment.date()))

    for what, n in (("code", 70), ("claude", 13), ("nobody", 16), ("asked", 7)):
        pilot.add(home.conn, home.now, what, n)  # type: ignore[arg-type]
    assert summary() == "Claude hat diese Woche unter 50 Cent gekostet."  # 99 messages, and never "nichts"
    pilot.add(home.conn, home.now, "code")
    shares, cost = summary().splitlines()
    assert "80 % verstanden, bei 10 % nachgefragt" in shares and "unter 50 Cent" in cost  # 84 and 7
    for more, said in ((0.48, "unter 50 Cent"), (0.52, "rund 50 Cent"), (0.9, "rund 1 US-"), (1.4, "rund 1,50 US-")):
        home.conn.execute("DELETE FROM pilot_count WHERE what = 'tokens_out'")
        pilot.add(home.conn, home.now, "tokens_out", round(more / pilot.USD_OUT * 1_000_000))
        assert f"diese Woche {said}" in summary(), more
    assert summary("02-08 18:00") == summary()  # caught up on Monday it is still that week
    home.go("02-07 18:00", "02-08 06:45", "02-09 06:45")
    said = [when for _, when, text in home.sent if shares.replace("diese", "letzte") in text]
    assert said == ["02-08 06:45"] * 2
    home.say("Mitzählen nein", "02-08 10:00", member=M2)
    assert summary() == ""
    price = runpy.run_path(str(Path(__file__).parents[1] / "scripts" / "claude_call.py"))["cost"]
    assert price(1_000_000, 0) == pytest.approx(pilot.USD_IN) and price(0, 1_000_000) == pytest.approx(pilot.USD_OUT)


def test_who_has_written_when_is_forgotten_after_two_weeks(home: Home) -> None:
    kept = ("2027-02-06T12:00:01Z", "2027-02-20T11:59:59Z", "2027-02-21T11:00:00Z")
    for at_ in (*kept, "2027-02-06T11:59:00Z", "2027-02-21T12:01:00Z", "2031-01-01T00:00:00Z"):
        audit.record(home.conn, "accepted", M1)
        home.conn.execute("UPDATE audit SET at = ? WHERE id = (SELECT max(id) FROM audit)", (at_,))
    home.go("02-20 13:00")  # 12:00 in UTC
    assert tuple(at_ for (at_,) in home.conn.execute("SELECT at FROM audit ORDER BY at")) == kept


def test_the_seconds_are_forgotten_after_the_second_sunday_too(home: Home) -> None:
    begin(home, "02-05")
    settling._put(home.conn, M1, "amount", int(at("02-14 18:00").timestamp()))
    home.go("02-21 18:00", "02-22 18:00")  # day 18
    assert home.states()["amount"] == [2, "open", None]
    before = late_knew(int(at("02-22 18:00").timestamp()))
    home.go("02-22 18:01")
    assert home.say("zu wenig", "02-22 20:50", knew=before) == cli_text.UNKNOWN_TEXT  # written before the question
    assert "bis zu fünf" in home.say("zu wenig", "02-22 21:00")
    home.go("02-23 07:00")
    rows = home.conn.execute("SELECT asked_at FROM settling_question WHERE member_id = ?", (M1,)).fetchall()
    assert all(at_ == settling._day_start(at_) for (at_,) in rows)
    assert keep.most_new(home.conn, M1) == 5


# ---- one message on Sunday, and at most one question in a morning (corrections of wave 9) ------------------------


def test_a_full_week_is_one_message_and_leaves_nothing_out_in_silence(home: Home) -> None:
    home.past_the_first_day(M1, M2)
    ideas(home, 5)
    fixed = [todo(home.w, f"Formular Nummer {n} abgeben", f"02-{8 + n % 7:02}", due_fixed=True) for n in range(8)]
    late = [todo(home.w, f"Rechnung {n} zahlen", "02-05", due_fixed=True, **MINE) for n in range(6)]
    for n in range(20):
        todo(home.w, f"Eine Kleinigkeit {n} erledigen", f"02-{8 + n % 7:02}", **MINE)
    for n in range(9):
        now = int(at("02-06 12:00").timestamp())
        keep.carry_out(home.conn, M1, memory.Gathered("thoughts", (f"Gedanke {n}",)), now)
    home.go("02-07 18:00", "02-07 18:15", "02-07 19:00")
    [week, *others] = [text for text in texts(home) if not text.startswith(DAY)]
    assert week.startswith(WEEK) and [text[: len(FIRST)] for text in others] == [FIRST]
    assert len(week) <= briefing.WEEK_GOAL * 1.25  # so many deadlines are more than the goal
    assert all(f"({number})" in week for number in (*fixed, *late))  # no deadline is missing
    small = week.count("• Eine Kleinigkeit") + int(re.findall(r"Dazu (\d+) weitere, alle zeigt: Was steht", week)[0])
    assert small == 20 and week.count(" „Idee ") == 3 and "2 weitere Vorschläge, alle zeigt: zeig" in week
    assert "9 Gedanken warten, ansehen: zeig Gedanken" in week and not re.search(r"Gedanke \d", week)


def test_what_left_the_sunday_comes_one_question_a_morning(home: Home) -> None:
    home.past_the_first_day(M1)
    for topic in AREAS:
        settling._settle(home.conn, M1, topic, 0)
    home.now = int(at("02-06 12:00").timestamp())
    home.agree()
    for word in ("Dattelpalme", "Herbstbasteln"):
        memory.propose(home.conn, memory.Word(word), created_by=M1, private=True, health=False, now=home.now)
    asks = {"useful": "etwas Nützliches", "words": "kenne ich noch nicht. Ist das ein Name", "sums": "gekostet"}
    seen: dict[str, list[str]] = {name: [] for name in asks}
    for week in (7, 14):
        home.go(f"02-{week:02} 18:00")
        assert not any(words in texts(home)[-1] for words in asks.values())
        if week == 14:  # null control: with a request there is the line about its cost
            pilot.add(home.conn, home.now, "tokens_out", 100)
        for day in range(week + 1, week + 7):
            said = home.morning(f"02-{day:02}")
            found = [name for name, words in asks.items() if words in said]
            assert not {"useful", "words"} <= {*found}, said
            for name in found:
                seen[name].append(f"02-{day:02}")
    assert seen == {"useful": ["02-08", "02-15"], "words": ["02-10"], "sums": ["02-15"]}


def test_only_a_day_that_somebody_has_set_can_be_overdue(home: Home) -> None:
    for text, is_fixed in (("Anmeldung abgeben", True), ("Farbe aussuchen", False)):
        todo(home.w, text, "02-03", due_fixed=is_fixed, **MINE)
    morning = home.morning("02-04")
    home.go("02-07 18:00")
    week = texts(home)[-1]
    for text, word, other in (
        ("Anmeldung abgeben", "Überfällig", "Noch offen"),
        ("Farbe aussuchen", "Noch offen", "Überfällig"),
    ):
        for said in (morning, week):
            assert text in "".join(under(said, word)) and text not in "".join(under(said, other)), said


FITS = ("passt", "Passt so", "zu viel", "eher zu wenig", "Das war zu viel", "ja, passt")
FITS_NOT = (
    "passt mir morgen um 5",
    "passt Donnerstag?",
    "zu viel Milch gekauft",
    "Der Schrank passt nicht",
    "das ist mir zu spät für Mika",
    "gut",
)


def test_an_exact_answer_still_counts_after_another_message(fresh: Callable[[], Home]) -> None:
    for text, counts in (*((one, True) for one in FITS), *((one, False) for one in FITS_NOT)):
        home = fresh()
        begin(home, "02-01")
        home.go("02-07 18:00")
        todo(home.w, "Tasche packen", "02-07", yes=at("02-07 18:05"), yes_by=M2, due_fixed=True, **MINE)
        home.go("02-07 18:07")
        assert texts(home)[-1].startswith(FOLLOWUP)  # moss has written since, as in the real week
        assert home.states()["amount"][1] == "open"
        home.say(text, "02-07 20:00")
        assert (home.states()["amount"][1] == "answered") is counts, text
    home = fresh()  # the evening is the end of it
    begin(home, "02-01")
    active(home.conn, rhythm("Papiermüll rausstellen", first_on=d("02-08"), lead_days=1, at=time(19)))
    home.go("02-07 18:00", "02-07 19:00")
    home.say("passt", "02-08 08:00")
    assert home.states()["amount"][1] == "open"


def test_too_much_is_for_the_question_of_the_sunday_whatever_came_since(fresh: Callable[[], Home]) -> None:
    def reads(home: Home, number: int) -> None:
        assert "„Idee 0“" in home.say(f"zeig {number}")

    def agrees(home: Home, number: int) -> None:
        assert "„Idee 0“" in home.say(f"ja {number}")

    def is_reminded(home: Home, number: int) -> None:
        home.say("Erinnere mich um 18:30 an den Kuchen")
        home.say("ja")
        home.go("02-07 18:30")
        assert "Kuchen" in texts(home)[-1]

    def has_planned(home: Home, number: int) -> None:
        home.say(f"ja {number}")
        assert "Wer kümmert sich um" in home.say(f"ja {number}")

    def is_offered(home: Home, number: int) -> None:
        home.say("Kopf leeren: Ring, Reise")

    for since in (reads, agrees, is_reminded, has_planned, is_offered):
        for text, most in (("zu viel", 1), ("Zu wenig", 5), ("das war eher zu viel, danke", 1), ("passt", None)):
            home = fresh()
            begin(home, "02-01")
            ideas(home, 1)
            home.go("02-07 18:00")
            number = max(one.id for one in memory.entries(home.conn, M1, "plan", "proposed"))
            home.now += 60
            since(home, number)
            home.now += 60
            home.say(text)
            assert setting(home)[0] == most, (since.__name__, text)
    # the next question is about something else: it comes once more, and nothing is noted for a plan
    home.say(f"zeig {number}")
    ask(home, "lead")
    home.say(f"zeig {number}")
    assert "zu früh oder zu spät" in home.say("zu viel") and setting(home) == (None, None)
    assert "zu früh oder zu spät" not in home.say("zu früh") and setting(home) == (None, -1)


def test_what_belongs_together_comes_on_sunday_and_the_rest_is_never_lost(
    fresh: Callable[[], Home], monkeypatch: pytest.MonkeyPatch
) -> None:
    def outlook(*found: object) -> Callable[..., object]:
        return lambda self, today, now: found

    rest = (
        Leftover("Klassenfest", d("04-01"), "limit", None),
        Leftover("Nestersuche", d("03-27"), "limit", None, "Ostern ist früh."),
        Leftover("Kette abholen", d("03-20"), "limit", (M1,)),
    )
    together = Connection("Zwei Dinge liegen auf einem Tag.", "Wer geht wohin?")
    line = "Für später habe ich nichts vorbereitet"
    for restarts in (False, True):
        home = fresh()
        home.past_the_first_day(M1, M2)
        for member in (M1, M2):
            for topic in AREAS:
                settling._settle(home.conn, member, topic, 0)
        with monkeypatch.context() as m:
            m.setattr(notify.Round, "_outlook", outlook(rest, None, (together,)))
            home.go("02-07 18:00")
        for member in (M1, M2):
            week = next(text for text in texts(home, member) if text.startswith(WEEK))
            assert "\n• Zwei Dinge liegen auf einem Tag. Wer geht wohin?" in week and line not in week
        if restarts:
            home.restart()
        monkeypatch.setattr(notify.Round, "_outlook", outlook((), None, ()))  # as after a change in the calendar
        anna, after = (home.morning(f"02-{day:02}") for day in (8, 9))
        assert all(
            one in anna for one in ("Do 01.04. Klassenfest\n", "Sa 27.03. Nestersuche", "Ostern ist früh", "Kette")
        )
        assert line not in after and anna.count("?") == 1
        jonas = "\n".join(texts(home, M2)[-2:])
        assert "Klassenfest" in jonas and "Kette" not in "\n".join(texts(home, M2))
        assert home.conn.execute("SELECT * FROM week_later").fetchall() == []


def test_the_line_for_later_ends_with_its_week_or_its_calendar(home: Home) -> None:
    keep.set_later(home.conn, M1, d("02-07"), "Etwas")
    home.go("02-13 05:00")
    assert keep.later(home.conn, M1, d("02-07")) == "Etwas" and keep.later(home.conn, M2, d("02-07")) == ""
    home.go("02-14 05:00")
    assert home.conn.execute("SELECT * FROM week_later").fetchall() == []
    keep.set_later(home.conn, M1, d("02-14"), "Etwas")
    store.allow_calendar(home.conn, 1, "c", None)
    assert keep.later(home.conn, M1, d("02-14")) == "Etwas"  # nobody reads it who did not before
    store.allow_calendar(home.conn, 1, "c", M2)
    assert keep.later(home.conn, M1, d("02-14")) == ""
    keep.set_later(home.conn, M1, d("02-14"), "Etwas")
    assert store.forget_calendar(home.conn, 1) and keep.later(home.conn, M1, d("02-14")) == ""


def test_a_proposal_that_was_only_counted_was_not_announced(
    fresh: Callable[[], Home], monkeypatch: pytest.MonkeyPatch
) -> None:
    links = tuple(Connection(f"Zusammenhang {n}.", "Wer?") for n in range(3))
    monkeypatch.setattr(notify.Round, "_outlook", lambda self, today, now: ((), None, links))
    for events, is_named in ((0, True), (120, False)):
        home = fresh()
        home.past_the_first_day(M1)
        ideas(home, 1)
        dates = tuple(briefing.Appointment(d("02-10"), f"Termin {n} im Kalender") for n in range(events))
        with monkeypatch.context() as m:
            m.setattr(briefing, "appointments", lambda *a, dates=dates: dates)
            home.go("02-07 18:00")
        [week] = [text for text in texts(home) if text.startswith(WEEK)]
        assert (" „Idee 0“," in week) is is_named and bool(memory.marks(home.conn, M1, "announced")) is is_named
        assert ("Zusammenhang 2. Wer?" in week) is is_named
        assert ("Zusammenhang 1. Zusammenhang 2." in keep.later(home.conn, M1, d("02-07"))) is not is_named


def test_the_command_beside_a_number_shows_all_that_was_left_out(fresh: Callable[[], Home]) -> None:
    def numbers(text: str) -> set[int]:
        return {int(one) for one in re.findall(r" \((\d+)\)", text)}

    def days(fixed: bool, *some: str) -> Sequence[memory.Step]:
        return [step(f"Etwas {day}", due_on=d(day), due_fixed=fixed) for day in some]

    seen = set()
    for size in (4, 6, 10):
        home = fresh()
        home.past_the_first_day(M1)
        for n in range(size):
            fixed = days(True, "02-04", "02-06", "02-07", "02-09", "02-12")
            active(
                home.conn,
                plan(f"Plan {n}", target_on=d("02-25"), steps=(*fixed, *days(False, "02-05", "02-10", "02-18"))),
            )
        home.go("02-07 18:00")
        [week] = [text for text in texts(home) if text.startswith(WEEK)]
        everything = {one.id for e in memory.entries(home.conn, M1, "plan", "active") for one in e.content.steps}  # type: ignore[union-attr]
        found = set()
        for block in week.split("\n\n"):
            all_of_it = r"(?:und|Dazu) (\d+) weitere, alle zeigt: (.*)"
            left = re.search(rf"{all_of_it}|(\d+) ältere Schritte .*\. Alles Offene zeigt: (.*)", block)
            if left is not None:
                command = left[2] or left[4]
                more = numbers(home.say(command)) - numbers(week)
                assert len(more) >= int(left[1] or left[3]), command
                found |= more
                seen.add(command)
        assert found | numbers(week) >= everything
    assert seen == {"Was ist offen?", "Was ist überfällig?", "Was steht nächste Woche an?"}
