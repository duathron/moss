"""Part W7-2: the date of a running plan has moved in the calendar, and `nimm 14 mit`.

The calendars are read by the real command from a file, the replies come from `chat.respond`, the briefings from a whole
round. 2027: 7, 14, 21 and 28 February are Sundays, the party is on Saturday, 20 February. All names are made up.
"""

import sqlite3
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from llm_world import ScriptedClaude, make_engine
from memory_world import active, person, plan, step
from test_calendar import Event, Family, on, whole

from moss import calendar, chat, chat_forms, keep, lookahead, memory, thinking
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.google import CalendarError
from moss.memory import Plan
from moss.scheduler import TZ

PARTY = "Kindergeburtstag Mia"
OLD, NEW, LATER = "2027-02-20", "2027-02-27", "2027-03-06"
WEEK = "2027-02-14 18:00"
MOVED = f"„{PARTY}“: Der Termin liegt jetzt am Sa 27.02. statt am Sa 20.02."
SEKT = (step("Sekt", due_on=date(2027, 2, 20)),)
NOTHING = "Es hat sich nichts geändert."


def d(day: str) -> date:
    return date.fromisoformat(day)


class Home(Family):
    """The first reading is on Sunday, 7 February, the next ones follow from Wednesday on."""

    def at(self, when: str) -> None:
        self.now = datetime.fromisoformat(when).replace(tzinfo=TZ)

    def first(self, **calendars: tuple[int | None, list[Event]]) -> None:
        self.at("2027-02-07 12:00")
        self.have(**calendars)

    def then(self, when: str = "2027-02-10 12:00", **events: list[Event]) -> None:
        self.at(when)
        self.events |= events
        assert self.read() == 0

    def say(self, text: str, member: int = M1) -> str:
        """With a door to Claude that is open: a request fails the test."""
        self.now += timedelta(minutes=1)
        claude = ScriptedClaude()
        engine = make_engine(claude, wall_start=self.now).engine
        [out] = chat.respond(self.conn, member, Inbound(CLI_LOCAL, text), self.now, engine=engine)
        assert claude.reads == 0
        return out.text

    def week(self, when: str = WEEK) -> dict[int, str]:
        self.at(when)
        return self.briefing(when)

    def plan(self, number: int, viewer: int = M1) -> Plan:
        found = memory.entry(self.conn, viewer, number)
        assert found is not None and isinstance(found.content, Plan)
        return found.content

    def days(self, number: int, viewer: int = M1) -> list[str]:
        """The first day of the plan, and those of its steps."""
        found = self.plan(number, viewer)
        return [f"{day:%m-%d}" for day in (found.target_on, *(one.due_on for one in found.steps))]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Home]:
    made = Home(tmp_path, monkeypatch, capsys)
    yield made
    made.w.close()


def party(conn: sqlite3.Connection, title: str = PARTY, steps: Iterable[memory.Step] | None = None, **more: Any) -> int:
    """Two suggestions and a deadline."""
    options = {name: more.pop(name) for name in ("private", "by", "health") if name in more}
    given = (
        step("Kuchen backen", due_on=d("2027-02-19")),
        step("Einladungen", due_on=d("2027-02-16")),
        step("Halle bezahlen", due_on=d("2027-02-15"), due_fixed=True),
    )
    base = {"occasion": PARTY, "target_on": d(OLD), "steps": tuple(given if steps is None else steps)}
    return active(conn, plan(title, **(base | more)), **options)


def extend(conn: sqlite3.Connection, first: int, **more: Any) -> int:
    number = party(conn, f"{PARTY}: Ergänzung", [step("Musik", due_on=d("2027-02-18"))], **more)
    memory.set_marker(conn, f"extends-{number}", str(first))
    return number


def offered(home: Home) -> set[str]:
    """The entries of the shared calendars that Claude would be asked about."""
    now = int(home.now.timestamp())
    week = thinking.outlook(home.conn, lookahead._calendar(home.conn, home.now.date()), now)
    return {f"{event.title} {event.day:%m-%d}" for block in week.blocks for event in block.events}


# ---- one that moves ----------------------------------------------------------------------------------------------


def test_a_week_later_is_no_new_thing_and_stands_once_in_the_week_of_each_parent(home: Home) -> None:
    n = party(home.conn)
    done = party(home.conn, "Basar", occasion="Basar")
    home.conn.execute("UPDATE entry SET status = 'done', finished_at = 0 WHERE id = ?", (done,))
    home.first(familie=(None, [on(PARTY, OLD), on("Basar", OLD)]))
    assert "nimm " not in home.week("2027-02-07 18:00")[M1]
    home.then(familie=[on(PARTY, NEW), on("Taufe", NEW), on("Basar", NEW)])
    assert offered(home) == {"Taufe 02-27"}  # null control: the other title
    text = home.week()
    ids = [one.id for one in home.plan(n).steps]
    lines = f"Fristen bleiben stehen: {ids[2]} „Halle bezahlen“ (Mo 15.02.)\n{n} {MOVED} Alles mitnehmen: nimm {n} mit"
    assert sorted(lines.split("\n")) == sorted(
        line for line in text[M1].split("\n") if "nimm " in line or "Frist" in line
    )
    assert MOVED in text[M2]
    assert not any("nimm " in one for one in home.week("2027-02-21 18:00").values())
    assert f"Alles mitnehmen: nimm {n} mit" in home.say(f"verschiebe {n} auf 27.2.")
    assert home.days(n) == ["02-20", "02-19", "02-16", "02-15"]  # nobody has said yes


def test_the_command_takes_suggestions_and_extensions_and_leaves_deadlines(home: Home) -> None:
    n = party(home.conn)
    more, other = extend(home.conn, n), party(home.conn, "Theater", occasion="Theater")
    later = extend(home.conn, n, target_on=d("2027-02-21"))
    over = on(PARTY, "2027-02-08")  # by the second reading it is over and counts no more
    home.first(familie=(None, [over, on(PARTY, OLD)]))
    home.then(familie=[over, on(PARTY, NEW)])
    assert home.week()[M1].count("nimm ") == 1  # the extension has no line of its own
    cake, letters, hall = (one.id for one in home.plan(n).steps)
    [music] = (one.id for one in home.plan(more).steps)
    assert home.say(f"nimm {n} mit") == (
        f"„{PARTY}“ ist jetzt am Sa 27.02. Mitgenommen: {letters} (Di 23.02.), {music} (Do 25.02.), "
        f"{cake} (Fr 26.02.). Fristen stehen noch: {hall} „Halle bezahlen“ (Mo 15.02.). Ändern: verschiebe {hall} auf …"
    )
    assert (home.days(n), home.days(more)) == (["02-27", "02-26", "02-23", "02-15"], ["02-27", "02-25"])
    assert home.days(other) == ["02-20", "02-19", "02-16", "02-15"]
    assert home.days(later) == ["02-21", "02-18"]
    assert [one.due_fixed for one in home.plan(n).steps] == [False, False, True]
    home.then("2027-02-15 12:00")
    assert offered(home) == set()


def test_on_the_sunday_after_the_old_day_the_command_still_works(home: Home) -> None:
    n, gone = party(home.conn), party(home.conn, "Turnfest", occasion="Turnfest")
    home.first(familie=(None, [on(PARTY, OLD), on("Turnfest", OLD)]))
    home.then("2027-02-15 12:00", familie=[on(PARTY, NEW)])
    home.then("2027-02-21 12:00")
    text = home.week("2027-02-21 18:00")[M1]
    assert MOVED in text
    assert "„Turnfest“: Der Termin" not in text  # null control: what is gone and over asks nothing
    home.then("2027-02-22 12:00", familie=[on(PARTY, NEW), on(PARTY, "2027-08-20")])  # the next one with this title
    assert home.say(f"nimm {n} mit").startswith(f"„{PARTY}“ ist jetzt am Sa 27.02. ")
    assert home.plan(gone).target_on == d(OLD)


def test_a_journey_moves_with_its_last_day(home: Home) -> None:
    n = party(home.conn, "Zelten", [step("Packen", due_on=d("2027-02-18"))], occasion="Zelten", end_on=d("2027-02-22"))
    home.first(familie=(None, [whole("Zelten", OLD, "2027-02-23")]))
    home.then(familie=[whole("Zelten", "2027-02-22", "2027-02-25")])  # the days still touch
    home.week()
    [pack] = (one.id for one in home.plan(n).steps)
    assert home.say(f"nimm {n} mit") == (
        f"„Zelten“ ist jetzt vom Mo 22.02. bis Mi 24.02. Mitgenommen: {pack} (Sa 20.02.)."
    )
    assert home.plan(n).end_on == d("2027-02-24")
    home.then("2027-02-15 12:00", familie=[whole("Zelten", "2027-02-21", "2027-02-24")])  # earlier, two days the same
    assert offered(home) == set()
    assert "am So 21.02. statt am Mo 22.02." in home.say(f"zeig {n}")
    home.then("2027-02-15 13:00", familie=[])
    home.then("2027-02-15 14:00", familie=[whole("Zelten", "2027-02-23", "2027-02-26")])  # made anew
    assert "am Di 23.02. statt am Mo 22.02." in home.say(f"zeig {n}")


def test_nobody_moves_it_twice(home: Home) -> None:
    n = party(home.conn)
    more = extend(home.conn, n)
    home.first(anna=(M1, [on(PARTY, OLD)]), familie=(None, [on(PARTY, OLD)]))
    home.then(anna=[on(PARTY, NEW)], familie=[on(PARTY, NEW)])
    assert all(MOVED in one for one in home.week().values())
    assert "ist jetzt am Sa 27.02." in home.say(f"nimm {n} mit")
    for member, number in ((M2, n), (M1, more), (M1, n)):
        assert home.say(f"nimm {number} mit", member) == f"Unter {number} finde ich keinen verlegten Termin. {NOTHING}"
    assert (home.days(n)[0], home.days(more)) == ("02-27", ["02-27", "02-25"])


@pytest.mark.parametrize("yes_between", [True, False])
def test_a_date_that_moves_twice_ends_on_the_right_day(home: Home, yes_between: bool) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    assert MOVED in home.week()[M1]
    if yes_between:
        home.say(f"nimm {n} mit")
    home.then("2027-02-17 12:00", familie=[on(PARTY, LATER)])
    old = "27.02" if yes_between else "20.02"
    assert f"liegt jetzt am Sa 06.03. statt am Sa {old}." in home.week("2027-02-21 18:00")[M1]
    assert "ist jetzt am Sa 06.03." in home.say(f"nimm {n} mit")
    # a suggestion that would be over is for today
    assert home.days(n)[:2] == ["03-06", "03-05"]


def test_between_briefing_and_command_it_moved_again(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    home.week()
    home.then("2027-02-15 12:00", familie=[on(PARTY, LATER)])
    said = home.say(f"nimm {n} mit")
    assert said.startswith(f"Noch hat sich nichts geändert.\n{n} „{PARTY}“: Der Termin liegt jetzt am Sa 06.03. statt")
    assert home.days(n)[0] == "02-20"
    assert "ist jetzt am Sa 06.03." in home.say(f"nimm {n} mit")


def test_moved_forward_no_step_lies_before_today(home: Home) -> None:
    steps = [step("Einladungen", due_on=d("2027-02-12")), step("Kuchen", due_on=d("2027-02-19"))]
    n = party(home.conn, steps=steps)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, "2027-02-17")])
    home.week()
    first, second = (one.id for one in home.plan(n).steps)
    assert f"Mitgenommen: {first} (So 14.02.), {second} (Di 16.02.)." in home.say(f"nimm {n} mit")


# ---- one that moss cannot place ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ([on(PARTY, OLD), on(PARTY, "2027-02-13"), on(PARTY, NEW)], [on(PARTY, "2027-02-13"), on(PARTY, NEW)]),
        ([on(PARTY, OLD)], [on(PARTY, NEW), on(PARTY, LATER)]),
        ([on(PARTY, OLD)], [whole(PARTY, NEW, "2027-03-01")]),
        ([whole(PARTY, "2027-02-19", "2027-02-21")], [whole(PARTY, "2027-02-26", "2027-02-28")]),
        ([on(PARTY, OLD)], [on(PARTY, "2028-08-10")]),  # so far moss had never read: it may have been there before
    ],
    ids=["series", "two", "longer", "other first day", "far"],
)
def test_without_one_clear_new_day_moss_asks(home: Home, before: list[Event], after: list[Event]) -> None:
    n = party(home.conn)
    home.first(familie=(None, before))
    home.then(familie=after)
    home.then("2027-02-10 13:00")  # reading the same again makes nothing clearer
    said = f"{n} „{PARTY}“: Der Termin steht nicht mehr am Sa 20.02. im Kalender, "
    said += "den neuen Tag kann ich nicht sicher zuordnen. "
    assert f"{said}Schreib ihn: nimm {n} mit auf …" in home.week("2027-02-10 18:00")[M1] + home.week()[M1]
    assert offered(home) == set()  # none of these dates is a new thing
    home.say(f"nimm {n} mit")
    assert "Schreib ihn" in home.say(f"nimm {n} mit")  # without a day also the second time
    assert home.days(n)[0] == "02-20"
    assert "ist jetzt am Sa 27.02." in home.say(f"nimm {n} mit auf 27.2.")
    assert home.days(n)[0] == "02-27"


def test_two_calendars_with_two_new_days_are_unclear(home: Home) -> None:
    n = party(home.conn)
    home.first(anna=(M1, [on(PARTY, OLD)]), familie=(None, [on(PARTY, OLD)]))
    home.then(anna=[on(PARTY, NEW)], familie=[on(PARTY, LATER)])
    week = home.week()
    assert f"Schreib ihn: nimm {n} mit auf …" in week[M1]
    assert "liegt jetzt am Sa 06.03. statt" in week[M2]  # who sees only one of them reads that one


def test_gone_asks_whether_it_still_counts_and_back_is_silent(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[])
    text = home.week()[M1]
    question = f"{n} „{PARTY}“: Der Termin am Sa 20.02. steht nicht mehr im Kalender. Gilt er noch? "
    question += f"Wenn nicht: Vergiss {n}. "
    assert f"{question}Neuer Tag: nimm {n} mit auf …" in text and "Fristen" not in text
    asked = home.say(f"nimm {n} mit auf Sonntag")
    assert (
        asked == f"Meinst du heute oder in einer Woche? Schreib: nimm {n} mit auf 14.02. oder nimm {n} mit auf 21.02."
    )
    assert home.say(f"nimm {n} mit auf 1.2.2020").endswith(f"Schreib den Tag dahinter: nimm {n} mit auf …")
    home.then("2027-02-14 19:00", familie=[on(PARTY, NEW), on(PARTY, LATER)])
    assert "Schreib ihn" in home.briefing("2027-02-15 06:45")[M1]  # another thing to read
    home.then("2027-02-15 12:00", familie=[on(PARTY, OLD)])
    assert "keinen verlegten Termin" in home.say(f"nimm {n} mit auf 27.2.")
    assert keep.moved_in(home.conn, 1) == {}
    home.then("2027-02-16 12:00", familie=[])
    assert home.say(f"nimm {n} mit auf 20.2.") == f"„{PARTY}“ bleibt am Sa 20.02."
    assert "keinen verlegten Termin" in home.say(f"nimm {n} mit auf 27.2.")
    assert home.days(n) == ["02-20", "02-19", "02-16", "02-15"]


# ---- what is no move ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["page", "login"])
def test_a_calendar_that_was_not_read_whole_says_nothing(home: Home, why: str) -> None:
    party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.at("2027-02-10 12:00")
    if why == "page":
        broken = home.answer() | {"events": {"familie": [{"items": [on(PARTY, NEW)], "nextPageToken": "2"}]}}
        home.write(broken)
        assert home.run("--read")[0] == 4
    else:

        def refused(*args: object) -> Any:
            raise CalendarError("Google verlangt eine neue Anmeldung.", "login")

        assert not calendar.read(home.conn, calendar.Source(refused, refused), home.now)
    assert "nimm " not in home.week()[M1]
    home.then("2027-02-15 12:00", familie=[on(PARTY, NEW)])  # null control
    assert "nimm " in home.week("2027-02-21 18:00")[M1]


@pytest.mark.parametrize("why", ["clock", "checkup", "begun", "first"])
def test_nothing_has_moved(home: Home, why: str) -> None:
    before, after = [on(PARTY, OLD)], [on(PARTY, NEW)]
    if why == "clock":
        after = [on(PARTY, OLD, "17:00")]
    if why == "checkup":
        child = active(home.conn, person("Mia"))
        party(home.conn, kind="checkup", origin="code", about=child, health=True)
    elif why == "begun":
        party(home.conn, target_on=d("2027-02-08"), end_on=d(OLD))
        before, after = [whole(PARTY, "2027-02-08", "2027-02-21")], [whole(PARTY, "2027-02-22", "2027-03-07")]
    else:
        party(home.conn)
    if why == "first":  # a calendar that was never read before
        home.first(familie=(None, after))
    else:
        home.first(familie=(None, before))
    home.then(familie=after)
    assert not any("nimm " in one or "im Kalender" in one for one in home.week().values())


# ---- who may know ------------------------------------------------------------------------------------------------


def test_a_date_that_only_one_parent_sees_stays_with_this_one(home: Home) -> None:
    n = party(home.conn)
    home.first(anna=(M1, [on(PARTY, OLD)]))
    home.then(anna=[on(PARTY, NEW)])
    week = home.week()
    assert f"{MOVED} Den neuen Tag lest ihr dann beide. Alles mitnehmen: nimm {n} mit" in week[M1]
    assert "Kalender" not in week[M2] and "nimm " not in week[M2]
    assert home.say(f"nimm {n} mit", M2) == f"Unter {n} finde ich keinen verlegten Termin. {NOTHING}"
    assert not any(word in home.say(f"zeig {n}", M2) for word in ("verlegt", "27.02", "nimm ", "Kalender"))
    home.say(f"nimm {n} mit")
    assert "Kalender" not in home.say(f"zeig {n}", M2)


def test_the_own_calendar_of_one_parent_hides_nothing_from_both(home: Home) -> None:
    party(home.conn)
    home.first(anna=(M1, [on(PARTY, OLD)]), familie=(None, [on(PARTY, NEW)]))
    home.then(anna=[on(PARTY, NEW)])
    assert offered(home) == {f"{PARTY} 02-27"}
    home.conn.execute("DELETE FROM plan_moved")
    home.then("2027-02-11 12:00", anna=[], familie=[on(PARTY, OLD)])
    home.then("2027-02-12 12:00", familie=[on(PARTY, NEW)])  # null control: the calendar for both
    assert offered(home) == set()


def test_the_private_extension_of_the_other_parent_stays_and_nobody_hears_of_it(home: Home) -> None:
    n = party(home.conn)
    hidden = extend(home.conn, n, private=True, by=M2)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    week = home.week()
    assert week[M2].count("nimm ") == 1 and "Ergänzung" not in week[M1]
    [music] = (one.id for one in home.plan(hidden, M2).steps)
    assert f"{music} (" not in home.say(f"nimm {n} mit")
    assert home.days(hidden, M2) == ["02-20", "02-18"]
    week = home.week("2027-02-21 18:00")
    assert f"{hidden} „{PARTY}: Ergänzung“: Der Termin" in week[M2] and "Ergänzung" not in week[M1]
    home.say(f"nimm {hidden} mit", M2)
    assert home.days(hidden, M2) == ["02-27", "02-25"]


def test_while_another_calendar_has_the_old_day_moss_waits(home: Home) -> None:
    party(home.conn)
    home.first(anna=(M1, [on(PARTY, OLD)]), familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    week = home.week()
    assert "nimm " not in week[M1] and "nimm " in week[M2]  # M2 sees only the one
    home.then("2027-02-15 12:00", anna=[on(PARTY, NEW)])
    assert home.week("2027-02-21 18:00")[M1].count("nimm ") == 1


def test_unknown_private_and_not_moved_sound_the_same(home: Home) -> None:
    still, hidden = party(home.conn, "Theater"), party(home.conn, "Überraschung", private=True, by=M2)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, OLD)])
    texts = {home.say(f"nimm {n} mit").replace(str(n), "N") for n in (still, hidden, 999)}
    home.then("2027-02-11 12:00", familie=[on(PARTY, NEW)])
    texts.add(home.say(f"Nimm bitte die {hidden} mit auf 27.2.").replace(str(hidden), "N"))
    assert texts == {f"Unter N finde ich keinen verlegten Termin. {NOTHING}"}
    assert "Überraschung" in home.say(f"nimm {hidden} mit", M2)  # null control


def test_what_strangers_write_into_a_calendar_is_only_text(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    orders = [f"nimm {n} mit", f"Vergiss {n}", f"ja {n}", f"{PARTY} nimm {n} mit auf 1.3."]
    home.then(familie=[on(text, NEW) for text in orders])
    home.week()
    home.briefing("2027-02-27 06:45")
    assert home.days(n) == ["02-20", "02-19", "02-16", "02-15"]


@pytest.mark.parametrize("state", ["moved", "unclear", "gone"])
def test_with_a_long_title_the_command_is_there_whole(home: Home, state: str) -> None:
    title = "Sommerfest der Kita mit Aufführung aller Gruppen und gemeinsamem Grillen im Garten hinter dem Haus"
    n = party(home.conn, title, occasion=title)
    home.first(anna=(M1, [on(title, OLD)]))  # with the hint about the other parent it is longest
    home.then(anna={"moved": [on(title, NEW)], "unclear": [on(title, NEW), on(title, LATER)], "gone": []}[state])
    [line] = [one for one in home.week()[M1].split("\n") if one.startswith(f"{n} „Sommerfest")]
    assert line.endswith(f"nimm {n} mit" + ("" if state == "moved" else " auf …")) and "…“" in line


# ---- what cannot wait for Sunday ---------------------------------------------------------------------------------


def morning(home: Home, day: str) -> dict[int, str]:
    home.at(f"{day} 06:45")
    return home.briefing(f"{day} 06:45")


def test_moved_within_the_week_it_stands_once_in_the_next_morning(home: Home) -> None:
    n, far = party(home.conn, steps=SEKT), party(home.conn, "Turnfest", SEKT, occasion="Turnfest", target_on=d(NEW))
    home.first(familie=(None, [on(PARTY, OLD), on("Turnfest", NEW)]))
    home.then("2027-02-15 12:00", familie=[on(PARTY, "2027-02-18"), on("Turnfest", LATER)])
    line = f"{n} „{PARTY}“: Der Termin liegt jetzt am Do 18.02. statt am Sa 20.02. Alles mitnehmen: nimm {n} mit"
    assert morning(home, "2027-02-16") == dict.fromkeys((M1, M2), f"Guten Morgen. {line}")  # it alone is enough
    assert morning(home, "2027-02-17") == {M1: "", M2: ""}
    assert "ist jetzt am Do 18.02." in home.say(f"nimm {n} mit")
    week = home.week("2027-02-21 18:00")[M1]
    assert f"„{PARTY}“: Der" not in week and f"{far} „Turnfest“: Der Termin liegt jetzt am Sa 06.03." in week


def test_when_the_new_day_is_over_moss_says_that(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then("2027-02-17 12:00", familie=[on(PARTY, "2027-02-17")])
    home.then("2027-02-17 20:00", familie=[on(PARTY, "2027-02-17"), on(PARTY, "2027-08-20")])
    line = f"{n} „{PARTY}“: Der Termin war schon am Mi 17.02., nicht erst am Sa 20.02. Alles erledigt? "
    line += f"Dann: Vergiss {n}. Neuer Tag: nimm {n} mit auf …"
    home.then("2027-02-18 05:00")
    assert line in morning(home, "2027-02-18")[M1]
    assert line not in morning(home, "2027-02-19")[M1]
    assert home.say(f"nimm {n} mit") == f"Noch hat sich nichts geändert.\n{line}"
    assert "ist jetzt am Fr 26.02." in home.say(f"nimm {n} mit auf 26.2.")


# ---- how it is written -------------------------------------------------------------------------------------------


def test_every_way_to_write_it_gets_an_answer_from_the_code(home: Home) -> None:
    n = party(home.conn, steps=SEKT)
    other = party(home.conn, "Turnfest", SEKT, occasion="Turnfest", questions=("Wer kommt mit?",))
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    home.week()
    for typed in (
        *("ja, nimm {} mit", "nimm {} und 15 mit", "nimm {}, 15 mit", "Kannst du {} mitnehmen?", "nimm {} mit?"),
        *("nimm {} „Kindergeburtstag Mia“ mit", "ok nimm {} mit zum 27.2.", "nimm {} mit und 15 auch"),
    ):
        home.say(f"antwort {other}: Oma")  # from here on a free sentence would be an answer to this plan
        said = home.say(typed.format(n))
        assert said.endswith(f"nimm {n} mit. Mit einem anderen Tag: nimm {n} mit auf …"), typed
    assert home.days(n) == ["02-20", "02-20"]
    days = iter(["1.3.", "2.3.", "3.3.", "4.3.", "5.3."])
    for typed in ("nimm {} mit zum {}", "nimm {} mit am {}", "nimm {} mit auf den {}", "nimm {} auf den {} mit"):
        day = next(days)
        home.conn.execute("UPDATE plan SET target_on = ? WHERE entry_id = ?", (OLD, n))
        keep.set_moved(home.conn, n, 1, keep.Moved(d(OLD), "moved", d(NEW)))
        home.say(typed.format(n, day))
        assert home.days(n)[0] == f"03-0{day[0]}", typed
    home.conn.execute("UPDATE plan SET target_on = ? WHERE entry_id = ?", (OLD, n))
    keep.set_moved(home.conn, n, 1, keep.Moved(d(OLD), "moved", d(NEW)))
    home.say(f"zeig {n}")
    assert "ist jetzt am Sa 27.02." in home.say(f"nehme {n} mit")
    for typed in ("nimm 2 Brote mit", "nimm 2 mit in die Kita", "Wir nehmen 3 Kuchen mit", "nimm die Badekappe mit"):
        assert chat_forms.read(typed, M2, int(home.now.timestamp())) is None, typed


# ---- more than one -----------------------------------------------------------------------------------------------


def test_a_week_has_room_for_three_and_only_what_was_shown_counts_as_read(home: Home) -> None:
    fixed = [step(f"Frist {n}", due_on=d(f"2027-02-{n}"), due_fixed=True) for n in (15, 16, 17, 18)]
    names = ["Basar", "Turnfest", "Zelten", "Chor"]
    plans = [party(home.conn, name, fixed if name == "Basar" else SEKT, occasion=name) for name in names]
    home.first(familie=(None, [on(name, OLD) for name in names]))
    home.then(familie=[on(name, NEW) for name in names])
    week = home.week()[M1]
    assert [f"nimm {n} mit" in week for n in plans] == [True, True, True, False]
    assert "(Di 16.02.) und 2 weitere\n" in week
    assert home.say(f"nimm {plans[3]} mit").startswith("Noch hat sich nichts geändert.")
    assert "ist jetzt am Sa 27.02." in home.say(f"nimm {plans[2]} mit")


def test_what_the_other_parent_has_in_a_calendar_does_not_keep_a_line_away(home: Home) -> None:
    party(home.conn)
    home.first(anna=(M1, [on(PARTY, OLD)]), familie=(None, [on(PARTY, OLD)]))
    home.then(anna=[], familie=[on(PARTY, NEW)])
    assert MOVED in home.week()[M2]
    home.then("2027-02-15 12:00", familie=[on(PARTY, OLD)])
    home.then("2027-02-16 12:00", familie=[on(PARTY, NEW)])
    assert MOVED in morning(home, "2027-02-17")[M2]


def test_if_a_comparison_fails_an_older_new_day_counts_no_more(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    home.then(familie=[on(PARTY, NEW)])
    home.week()
    with monkeypatch.context() as patch:
        patch.setattr(calendar, "_what_happened", lambda *args: 1 / 0)
        home.then("2027-02-15 12:00", familie=[on(PARTY, LATER)])
    home.then("2027-02-15 13:00")
    assert "keinen verlegten Termin" in home.say(f"nimm {n} mit")


# ---- with a step that waits (part W7-1) --------------------------------------------------------------------------


def test_a_step_that_waits_goes_along_and_still_waits(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on(PARTY, OLD)]))
    cake = home.plan(n).steps[0].id or 0
    assert "ruht bis Do 18.02." in home.say(f"{cake} wartet auf den Bäcker, bis 18.2.")
    before = keep.waits(home.conn, M1)
    home.then(familie=[on(PARTY, NEW)])
    home.week()
    assert f"{cake} (Fr 26.02.)" in home.say(f"nimm {n} mit")
    assert keep.waits(home.conn, M1) == before and set(before) == {cake}


def test_a_full_week_has_the_gap_and_the_move_and_ordinary_thoughts_wait(home: Home) -> None:
    names = ["Basar", "Turnfest", "Zelten"]
    fixed = [step("Zahlen", due_on=d("2027-02-19"), due_fixed=True)]
    for name in names:
        party(home.conn, name, fixed, occasion=name)
    home.first(familie=(None, [on(name, OLD) for name in names]))
    home.say("Kita zu: 25.3.")
    home.say("ja")
    now = int(home.now.timestamp())
    keep.carry_out(home.conn, M1, memory.Gathered("thoughts", tuple(f"Gedanke {n}" for n in range(9))), now)
    for n in range(4):
        keep.note_thought(home.conn, M1, f"Heft {n}", "Turnen", now, is_always=False)
    home.then(familie=[*(on(name, NEW) for name in names), on("Turnen", "2027-02-17")])
    week = home.week()[M1]
    assert "Betreuung" in week and week.count("Alles mitnehmen") == 3 and week.count("Zu „Turnen“") == 4
    first = [f"„Gedanke {n}“" in week for n in range(9)]
    assert not all(first)
    later = "".join(home.week(f"2027-{day} 18:00")[M1] for day in ("02-21", "02-28", "03-07"))
    assert all(seen or f"„Gedanke {n}“" in later for n, seen in enumerate(first))


def test_a_morning_with_a_question_and_a_thought_has_both_once(home: Home) -> None:
    n = party(home.conn)
    home.first(familie=(None, [on("Schwimmen", "2027-02-10"), on("Schwimmen", "2027-02-11")]))
    cake = home.plan(n).steps[0].id or 0
    home.say("Beim nächsten Schwimmen: Badekappe")
    home.say(f"{cake} wartet auf den Bäcker, bis 10.2.")
    parts = f"{cake} „Kuchen backen“ sollte bis Mi 10.02. ruhen", "Zu „Schwimmen“ heute: "
    first, second = (morning(home, day)[M1] for day in ("2027-02-10", "2027-02-11"))
    assert [first.count(part) for part in parts] == [1, 1]
    assert [second.count(part) for part in parts] == [0, 0]
