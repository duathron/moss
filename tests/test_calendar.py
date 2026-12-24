"""Part V11, tasks 1 and 3: what moss reads from the calendars, who sees it, and what never leaves. Rows 1 to 18 and
24 of the plan, from a file. The commands are the real ones; every answer is written by hand in the form of Google
(Familie Muster).

2027: 21 February is a Sunday; the clocks change on 28 March.
"""

import io
import json
import signal
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest
import thinking_store
from confirm_world import M1, M2, World
from memory_world import active, add, plan, set_status, step
from test_smoke import enrolled, run_moss

from moss import briefing, calendar, chat, lookahead, memory, notify, store, thinking
from moss.brain import Engine, Health
from moss.briefing import Appointment
from moss.channel import Inbound, Sender
from moss.chat_plans import HEALTH_STAYS
from moss.lookahead import Lookahead, Thinking
from moss.memory import Fact
from moss.scheduler import TZ
from moss.thinking import CalendarEntry

NAMES = {"familie": "Familie Muster", "anna": "Anna", "jonas": "Jonas", "arbeit": "Arbeit"}  # id in Google: its name
MADE_UP = "Quastenflosser"
FORGOTTEN = f"Kalender 2: vergessen, mit allen Terminen\n{calendar.STAYS_TEXT}\n"
SUNDAY = datetime(2027, 2, 21, 17, 0, tzinfo=TZ)
Event = dict[str, Any]
OWN = {"status": "confirmed", "organizer": {"self": True}}  # written in this calendar


def timed(title: str, begin: str, end: str, **more: Any) -> Event:
    return {"summary": title, "start": {"dateTime": begin}, "end": {"dateTime": end}} | OWN | more


def on(title: str, day: str, clock: str = "15:30", **more: Any) -> Event:
    return timed(title, f"{day}T{clock}:00+01:00", f"{day}T{clock}:59+01:00", **more)


def whole(title: str, first: str, after: str, **more: Any) -> Event:
    """All day. `after` is the day after the last one, as Google names it."""
    return {"summary": title, "start": {"date": first}, "end": {"date": after}} | OWN | more


def never(*args: object) -> Any:
    raise AssertionError("nobody asks Claude here")


class Family:
    """The store of two parents, and the file that stands for Google."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.w = World(tmp_path)
        self.conn = self.w.conn
        self.file = tmp_path / "answer.json"
        self.events: dict[str, list[Event]] = {}
        self.now = SUNDAY
        self.is_read_often = True  # as the service does it: at each briefing the last run was good
        self._patch, self._capsys = monkeypatch, capsys
        monkeypatch.setattr(calendar, "wall_clock", lambda: self.now)

    def answer(self) -> dict[str, Any]:
        listed = [{"id": one, "summary": NAMES[one]} for one in self.events]
        pages = {one: [{"items": found}] for one, found in self.events.items()}
        return {"calendarList": [{"items": listed}], "events": pages}

    def write(self, answer: object = None) -> None:
        self.file.write_text(json.dumps(self.answer() if answer is None else answer), encoding="utf-8")

    def run(self, *args: str, say: str = "ja\n") -> tuple[int, str]:
        with self._patch.context() as m:
            m.setattr(sys, "argv", ["moss-calendar", "--db", str(self.w.path), "--file", str(self.file), *args])
            m.setattr(sys, "stdin", io.StringIO(say))
            code = calendar.main()
        seen = self._capsys.readouterr()
        return code, seen.out + seen.err

    def allow(self, source_id: str, reader: int | None) -> None:
        self.write()
        number = [*self.events].index(source_id) + 1
        code, out = self.run("--allow", str(number), "--for", "both" if reader is None else str(reader))
        assert code == 0 and out.endswith("Erlaubt.\n")

    def read(self) -> int:
        self.write()
        return self.run("--read")[0]

    def have(self, **calendars: tuple[int | None, list[Event]]) -> None:
        """Allow these and read them: the id, who sees it, the events."""
        self.events = {source_id: found for source_id, (_, found) in calendars.items()}
        for source_id, (reader, _) in calendars.items():
            self.allow(source_id, reader)
        assert self.read() == 0

    def briefing(self, when: str) -> dict[int, str]:
        """What the round of this minute sends each parent."""
        sent = {"local": "", "other": ""}

        def send(msg: Any) -> None:
            sent[msg.recipient.id] += msg.text

        thinks = Thinking(thinking.outlook, never, thinking.choose, never, is_on=False)
        at = int(datetime.fromisoformat(when).replace(tzinfo=TZ).timestamp())
        if self.is_read_often:
            self.conn.execute("UPDATE calendar SET read_at = ? WHERE read_at IS NOT NULL", (at,))
        round_ = notify.Round(self.conn, "cli", None, send, lambda member: None, thinks)
        round_.run(at)
        return {M1: sent["local"], M2: sent["other"]}

    def rows(self) -> list[tuple[str, str | None, str | None, str]]:
        return self.conn.execute("SELECT day, last_day, at, title FROM appointment ORDER BY day, at, title").fetchall()

    def titles(self) -> list[str]:
        return [row[3] for row in self.rows()]

    def in_file(self, text: str) -> bool:
        """Do the bytes of the database, or of what lies beside it, hold this text?"""
        files = [p for p in self.w.path.parent.iterdir() if p.name.startswith(self.w.path.name)]
        assert self.w.path in files
        return any(text.encode() in p.read_bytes() for p in files)


@pytest.fixture
def family(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Family]:
    made = Family(tmp_path, monkeypatch, capsys)
    yield made
    made.w.close()


# ---- the briefings -----------------------------------------------------------------------------------------------


def test_1_today_stands_in_the_morning(family: Family) -> None:
    family.have(familie=(None, [on("Elterngespräch", "2027-02-22"), on("Waldtag", "2027-02-23")]))
    text = "Guten Morgen. Heute, Mo 22.02.:\nTermin: 15:30 „Elterngespräch“"
    assert family.briefing("2027-02-22 06:45") == {M1: text, M2: text}
    assert "Elterngespräch" not in family.briefing("2027-02-23 06:45")[M1]


def test_2_next_week_stands_in_the_sunday_with_day_and_time(family: Family) -> None:
    family.have(familie=(None, [on("Elterngespräch", "2027-02-24"), on("Zoo", "2027-03-01")]))
    assert "Diese Woche:\nMi 24.02. 15:30 „Elterngespräch“\n\n" in family.briefing("2027-02-21 18:00")[M1]


def test_3_a_calendar_nobody_allowed_is_nowhere(family: Family) -> None:
    family.have(familie=(None, [on("Elterngespräch", "2027-02-22")]))
    family.events["arbeit"] = [on(MADE_UP, "2027-02-22")]
    assert family.read() == 0
    assert family.in_file("Elterngespräch")
    assert not any(family.in_file(text) for text in (MADE_UP, "arbeit", "Arbeit"))
    family.allow("arbeit", None)  # null control
    assert family.read() == 0
    assert family.in_file(MADE_UP) and MADE_UP in family.briefing("2027-02-21 18:00")[M1]


def test_4_a_new_calendar_waits_for_a_yes_and_the_numbers_stay(family: Family) -> None:
    family.events = {"familie": [on("Waldtag", "2027-02-22")], "anna": [on("Friseur", "2027-02-22")]}
    family.write()
    for say in ("nein\n", "\n", "", "jaja\n"):
        code, out = family.run("--allow", "2", "--for", "both", say=say)
        assert code == 0 and out.endswith("Nichts geändert.\n")
        assert out.startswith("2 „Anna“, für beide\nDiesen Kalender lesen? Arbeitskalender bitte nicht.")
    assert family.read() == 0 and family.rows() == []
    family.allow("anna", M1)
    lines = "1 „Familie Muster“: wird nicht gelesen\n2 „Anna“: nur für Mitglied 7351, zuletzt gelesen: noch nie\n"
    assert family.run("--show") == (0, lines)
    assert family.read() == 0 and family.titles() == ["Friseur"]
    family.events = {"jonas": [], "familie": []}  # a new one stands first, and Anna's is no longer shared
    family.write()
    heads = [line.split(":")[0] for line in family.run("--show")[1].splitlines()]
    assert heads == ["1 „Jonas“", "2 nicht mehr geteilt", "3 „Familie Muster“"]


def test_4_only_an_active_parent_can_be_the_reader(family: Family) -> None:
    family.events = {"familie": []}
    family.write()
    family.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    for number, reader in (("1", str(M2)), ("1", "99"), ("5", "both")):
        assert family.run("--allow", number, "--for", reader)[0] == 4
    assert store.calendars(family.conn) == ()


@pytest.mark.parametrize("reader", [M1, None])
def test_5_what_is_for_one_parent_leaves_no_trace_for_the_other(family: Family, reader: int | None) -> None:
    events = [on(MADE_UP, "2027-02-22"), whole("Zahnarzt", "2027-02-23", "2027-02-24")]
    family.have(anna=(reader, events))
    week = family.briefing("2027-02-21 18:00")
    morning = family.briefing("2027-02-22 06:45")
    assert MADE_UP in week[M1] and MADE_UP in morning[M1]
    if reader is None:  # null control
        assert MADE_UP in week[M2] and MADE_UP in morning[M2]
        return
    assert week[M2] == (
        "Eure Woche, Mo 22.02. bis So 28.02.: Es steht nichts an.\n\n"
        "Neue Ideen fehlen, Claude ist nicht eingeschaltet.\n\n" + briefing.USEFUL_TEXT
    )
    assert morning[M2] == ""


# ---- what both know of, and what goes to Claude ------------------------------------------------------------------


def shared(family: Family) -> list[CalendarEntry]:
    return list(lookahead._calendar(family.conn, family.now.date()))


def test_7_the_same_in_both_own_calendars_is_shared_and_stands_there_once(family: Family) -> None:
    same = on("Konzert", "2027-02-23")
    family.have(
        anna=(M1, [same, on("Fest", "2027-02-24"), whole("Reise", "2027-02-25", "2027-02-27")]),
        jonas=(M2, [same, on("Feier", "2027-02-24"), whole("Reise", "2027-02-25", "2027-02-28")]),
    )
    # another title, or another last day, is another appointment
    assert shared(family) == [CalendarEntry(date(2027, 2, 23), None, "Konzert")]
    for text in family.briefing("2027-02-21 18:00").values():
        assert text.count("Di 23.02. 15:30 „Konzert“") == 1


def test_7_twice_for_one_parent_is_not_shared(family: Family) -> None:
    family.have(anna=(M1, [on("Konzert", "2027-02-23")]), arbeit=(M1, [on("Konzert", "2027-02-23")]))
    assert shared(family) == []
    found = briefing.appointments(family.conn, M1, date(2027, 2, 23), date(2027, 2, 23))
    assert [(a.title, a.at) for a in found] == [("Konzert", time(15, 30))]


@pytest.fixture
def ask(family: Family, monkeypatch: pytest.MonkeyPatch) -> Callable[[], str]:
    """The whole outlook with the real filter: the texts that would go to Claude. The day is 15 January 2027."""
    fake = thinking_store.put_in_place(monkeypatch)
    family.now = datetime.combine(thinking_store.TODAY, time(17), TZ)
    now, door = int(family.now.timestamp()), thinking_store.DOOR
    thinks = Thinking(
        thinking.outlook,
        lambda conn, block, entries, now: thinking.judge(conn, door, block, entries, now),
        thinking.choose,
        lambda conn, pick, entries, now: thinking.think_pick(conn, door, pick, entries, now),
    )

    def run() -> str:
        fake.sent.clear()
        # without a verdict everything needs work, so the calls about single appointments leave too; they fail
        fake.answers[:] = [{"urteile": [], "ideen": []}, "net", "net", "net"]
        ahead = Lookahead(thinks, family.now.date())
        ahead.begin(family.conn, now)
        while not ahead.is_over:
            ahead.step(family.conn, now)
        assert len(fake.sent) >= 2
        return "\n".join(text for one in fake.sent for text in one.texts)

    return run


@pytest.mark.parametrize("both_active", [True, False])
def test_6_the_own_calendar_never_goes_to_claude(family: Family, ask: Callable[[], str], both_active: bool) -> None:
    own = [on("Klassentreffen", "2027-01-30"), on("Friseur", "2027-01-19")]
    family.have(anna=(M1, own), familie=(None, [on("Laternenfest", "2027-02-03")]))
    if not both_active:
        family.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    text = ask()
    assert "Laternenfest" in text and "Klassentreffen" not in text and "Friseur" not in text
    family.allow("anna", None)  # null control
    assert "Klassentreffen" in ask()


def test_6_an_appointment_without_a_title_stays_with_the_parents(family: Family, ask: Callable[[], str]) -> None:
    """Behind it can be a private one whose mark Google has not sent."""
    bare = [on("", "2027-01-18"), whole("\u200b", "2027-01-30", "2027-02-01")]
    family.have(familie=(None, [*bare, on("Laternenfest", "2027-02-03")]))
    text = ask()
    assert "Laternenfest" in text and "ohne Titel" not in text
    for when in ("2027-01-17 18:00", "2027-01-18 06:45"):
        assert "15:30 „Termin ohne Titel“" in family.briefing(when)[M1]


def test_6_the_own_calendar_of_a_parent_who_left_shares_nothing(family: Family) -> None:
    same = [on("Konzert", "2027-02-23")]
    family.have(anna=(M1, same), jonas=(M2, same))
    assert len(shared(family)) == 1
    family.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert shared(family) == []


def test_8_and_9_several_days(family: Family, ask: Callable[[], str]) -> None:
    kita, wood = whole("Kita zu", "2027-01-18", "2027-01-21"), whole("Waldtag", "2027-01-19", "2027-01-20")
    family.have(familie=(None, [kita, wood]))
    assert family.rows()[0] == ("2027-01-18", "2027-01-20", None, "Kita zu")
    assert ask().count("Termin: Kita zu, Montag, 18.01.2027 bis Mittwoch, 20.01.2027") >= 1
    week = family.briefing("2027-01-17 18:00")[M1]
    assert "Mo 18.01. „Kita zu“, bis Mi 20.01.\nDi 19.01. „Waldtag“\n" in week
    mornings = [family.briefing(f"2027-01-{day} 06:45")[M1] for day in (18, 19, 20)]
    assert mornings == [
        "Guten Morgen. Heute, Mo 18.01.:\nTermin: „Kita zu“, bis Mi 20.01.",
        "Guten Morgen. Heute, Di 19.01.:\nTermin: „Waldtag“",
        "",
    ]


def test_8_a_journey_of_every_week_stands_once_and_hides_nothing(family: Family) -> None:
    weeks = ("02-23", "02-26"), ("03-02", "03-05"), ("03-09", "03-12"), ("03-16", "03-19"), ("03-23", "03-26")
    trips = [whole("Papa auf Dienstreise", f"2027-{first}", f"2027-{after}") for first, after in weeks]
    dates = [on("Taufe", "2027-04-10"), on("Einschulung", "2027-04-12")]
    family.have(familie=(None, [*trips, *dates]))
    text = family.briefing("2027-02-21 18:00")[M1]
    assert "bitte denkt selbst daran:\n„Papa auf Dienstreise“, „Taufe“, „Einschulung“\n" in text


def test_8_a_morning_that_was_missed_is_made_up_for(family: Family) -> None:
    hut = timed("Hütte", "2027-02-23T10:00:00+01:00", "2027-02-25T09:30:00+01:00")
    kita = whole("Kita zu", "2027-02-22", "2027-02-26")
    away, over = whole("Ferien", "2027-02-20", "2027-02-27"), on("Waldtag", "2027-02-22")
    family.have(familie=(None, [kita, hut, away, over]))
    first = "Guten Morgen. Heute, So 21.02.:\nTermin: „Ferien“, seit Sa 20.02., bis Fr 26.02."
    assert family.briefing("2027-02-21 06:45")[M1] == first
    text = "Guten Morgen. Heute, Mi 24.02.:\n"
    text += "Termin: „Kita zu“, seit Mo 22.02., bis Do 25.02.\nTermin: „Hütte“, seit Di 23.02., bis Do 25.02."
    assert family.briefing("2027-02-24 06:45") == {M1: text, M2: text}
    assert family.briefing("2027-02-25 06:45") == {M1: "", M2: ""}  # told once


def test_8_what_moss_learns_late_stands_in_one_morning(family: Family) -> None:
    kita = whole("Kita zu", "2027-02-22", "2027-02-27")
    family.have(familie=(None, [kita]))
    assert "„Kita zu“, bis Fr 26.02." in family.briefing("2027-02-22 06:45")[M1]
    # learned on Monday after the briefing: one of the same days, one that began before, one that is over by then
    more = [whole("Oma zu Besuch", "2027-02-22", "2027-02-27"), whole("Messe", "2027-02-19", "2027-02-24")]
    family.events["familie"] += [*more, whole("Umzug", "2027-02-20", "2027-02-23")]
    assert family.read() == 0
    text = "Guten Morgen. Heute, Di 23.02.:\nTermin: „Messe“, seit Fr 19.02., bis Di 23.02.\n"
    text += "Termin: „Oma zu Besuch“, seit Mo 22.02., bis Fr 26.02."
    assert family.briefing("2027-02-23 06:45") == {M1: text, M2: text}
    assert family.briefing("2027-02-24 06:45") == {M1: "", M2: ""}
    # whoever may see the calendar only now reads what still runs
    family.events["anna"] = [whole("Fortbildung", "2027-02-22", "2027-02-27")]
    family.allow("anna", M2)
    assert family.read() == 0
    text = "Guten Morgen. Heute, Do 25.02.:\nTermin: „Fortbildung“, seit Mo 22.02., bis Fr 26.02."
    assert family.briefing("2027-02-25 06:45") == {M1: "", M2: text}


def test_8_what_moss_notes_about_it_names_nothing_and_goes(family: Family) -> None:
    def notes() -> list[str]:
        return [row[0] for row in family.conn.execute("SELECT key FROM app_meta WHERE key GLOB 'told-*'")]

    family.have(familie=(None, [whole(MADE_UP, "2027-02-22", "2027-02-25")]))
    family.briefing("2027-02-22 06:45")
    assert len(notes()) == 2 and all(len(one.rpartition("-")[2]) == 19 for one in notes())
    assert family.run("--forget", "1")[0] == 0
    assert family.briefing("2027-02-23 06:45") == {M1: "", M2: ""} and notes() == []


def test_8_the_week_names_what_still_runs(family: Family) -> None:
    away, over = whole("Ferien", "2027-02-15", "2027-02-24"), whole("Fasching", "2027-02-15", "2027-02-22")
    family.have(familie=(None, [away, over]))
    text = family.briefing("2027-02-21 18:00")[M1]
    assert "Diese Woche:\nMo 15.02. „Ferien“, bis Di 23.02.\n" in text and "Fasching" not in text


@pytest.mark.parametrize(
    ("begin", "end", "row"),
    [
        ("2027-02-22T23:30:00Z", "2027-02-23T00:30:00Z", ("2027-02-23", None, "00:30")),
        ("2027-02-22T22:30:00Z", "2027-02-22T22:45:00Z", ("2027-02-22", None, "23:30")),
        ("2027-03-28T00:30:00Z", "2027-03-28T01:30:00Z", ("2027-03-28", None, "01:30")),
        ("2027-03-28T01:30:00Z", "2027-03-28T02:30:00Z", ("2027-03-28", None, "03:30")),
        ("2027-03-28T22:30:00Z", "2027-03-28T23:00:00Z", ("2027-03-29", None, "00:30")),
        ("2027-02-20T20:00:00+01:00", "2027-02-21T01:00:00+01:00", ("2027-02-20", None, "20:00")),  # a party
        ("2027-02-22T08:00:00+01:00", "2027-02-26T14:00:00+01:00", ("2027-02-22", "2027-02-26", "08:00")),  # a journey
        ("2027-02-22T00:00:00+01:00", "2027-02-24T00:00:00+01:00", ("2027-02-22", "2027-02-23", "00:00")),
        ("2027-02-20T10:00:00+01:00", "2027-02-21T09:30:00+01:00", ("2027-02-20", "2027-02-21", "10:00")),  # a night
        ("2027-02-20T20:00:00+01:00", "2027-02-21T06:00:00+01:00", ("2027-02-20", None, "20:00")),
        ("2027-02-20T20:00:00+01:00", "2027-02-21T06:01:00+01:00", ("2027-02-20", "2027-02-21", "20:00")),
        ("2027-02-20T03:00:00+01:00", "2027-02-21T03:00:00+01:00", ("2027-02-20", "2027-02-21", "03:00")),  # 24 hours
        ("2027-02-20T08:00:00+01:00", "2027-02-20T18:00:00+01:00", ("2027-02-20", None, "08:00")),
    ],
)
def test_10_the_day_is_the_one_in_berlin(family: Family, begin: str, end: str, row: tuple[str, ...]) -> None:
    family.have(familie=(None, [timed("Fest", begin, end)]))
    assert family.rows() == [(*row, "Fest")]


def test_11_only_placeholders_leave_and_the_word_is_asked(family: Family, ask: Callable[[], str]) -> None:
    fact = Fact("person", "Mika Muster", role="child")
    child = memory.propose(family.conn, fact, created_by=M1, private=False, health=False, now=0)
    assert child is not None
    memory.activate(family.conn, M1, child, 0)
    family.have(familie=(None, [on("Ausflug mit Mika und Brömmelix", "2027-01-30")]))
    text = ask()
    assert "Ausflug mit" in text and "Mika" not in text and "Brömmelix" not in text
    [word] = memory.entries(family.conn, M1, "word", "proposed")
    assert f"{word.id} „Brömmelix“" in family.briefing("2027-01-17 18:00")[M1]


def test_12_health_never_leaves_and_stands_in_the_week(family: Family, ask: Callable[[], str]) -> None:
    family.have(familie=(None, [on("Kinderarzt Mika", "2027-01-19"), on("Laternenfest", "2027-01-20")]))
    text = ask()
    assert "Laternenfest" in text and "arzt" not in text.casefold()
    week = family.briefing("2027-01-17 18:00")[M1]
    assert "denkt bitte auch daran:\n„Kinderarzt Mika“, Di 19.01.\n" in week


# ---- after an appointment about health ---------------------------------------------------------------------------

ASK = (
    "Gibt es einen Folgetermin? Wenn nicht, schreib einfach nichts. Sonst schreib diesen Satz mit dem richtigen Tag, "
    "der hier ist nur ein Beispiel: "
)
SENTENCE = "plane Folgetermin Kinderarzt Mika am 10.03."
KINDERARZT = on("Kinderarzt Mika", "2027-02-23", "09:00")
AFTER = f"Guten Morgen. Gestern war „Kinderarzt Mika“. {ASK}{SENTENCE}"


def test_24_the_morning_after_asks_both_once(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT]))
    assert ASK not in family.briefing("2027-02-23 06:45")[M1]
    assert family.briefing("2027-02-24 06:45") == {M1: AFTER, M2: AFTER}  # alone it is reason enough
    for when in ("2027-02-24 06:46", "2027-02-24 12:00", "2027-02-25 06:45", "2027-02-26 06:45"):
        assert family.briefing(when) == {M1: "", M2: ""}


def test_24_moss_was_off_for_two_days(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT, on("Tierarzt Bello", "2027-02-25"), on("Zahnarzt", "2027-02-21")]))
    family.briefing("2027-02-22 06:45")
    text = (
        "Guten Morgen. Am Di 23.02. war „Kinderarzt Mika“, gestern war „Tierarzt Bello“. "
        + ASK
        + "plane Folgetermin am 12.03."
    )
    assert family.briefing("2027-02-26 06:45") == {M1: text, M2: text}  # the dentist was asked about on Monday
    assert family.briefing("2027-02-27 06:45") == {M1: "", M2: ""}


@pytest.mark.parametrize(
    ("event", "asks"),
    [
        (KINDERARZT, True),
        (on("Tierarzt", "2027-02-23"), True),
        (on("Dr. Huber", "2027-02-23"), True),
        (on("Elterngespräch", "2027-02-23"), False),
        (whole("Kita zu, Krankheit", "2027-02-23", "2027-02-24"), False),
        (whole("Kinderarzt", "2027-02-23", "2027-02-24"), False),
        (timed("Klinik", "2027-02-21T08:00:00+01:00", "2027-02-23T14:00:00+01:00"), True),  # its last day counts
        (timed("Klinik", "2027-02-23T08:00:00+01:00", "2027-02-25T14:00:00+01:00"), False),
    ],
)
def test_24_only_health_with_a_time_of_day_that_is_over(family: Family, event: Event, asks: bool) -> None:
    family.have(familie=(None, [event]))
    family.briefing("2027-02-23 06:45")
    assert (ASK in family.briefing("2027-02-24 06:45")[M1]) is asks


@pytest.mark.parametrize(
    ("day", "options", "status", "asks"),
    [
        ("2027-02-23", {"health": True}, "active", False),
        ("2027-02-23", {"health": True}, "done", False),
        ("2027-02-23", {"health": True}, "proposed", True),
        ("2027-02-22", {"health": True}, "active", True),
        ("2027-02-23", {"health": False}, "active", True),
    ],
)
def test_24_not_if_a_plan_for_it_asks_already(
    family: Family, day: str, options: dict[str, bool], status: str, asks: bool
) -> None:
    family.have(familie=(None, [KINDERARZT]))
    target = date.fromisoformat(day)
    number = add(
        family.conn, plan("Kinderarzt", target_on=target, steps=(step("Kinderarzt", due_on=target),)), **options
    )
    set_status(family.conn, number, status)
    assert (ASK in family.briefing("2027-02-24 06:45")[M1]) is asks


@pytest.mark.parametrize(
    ("day", "is_dropped", "asks"),
    [("2027-02-23", False, False), ("2027-02-23", True, True), ("2027-02-20", False, True)],
)
def test_24_of_a_check_up_only_the_day_of_the_visit_counts(
    family: Family, day: str, is_dropped: bool, asks: bool
) -> None:
    family.have(familie=(None, [KINDERARZT]))
    steps = (
        step("Termin für die U7 machen", due_on=date(2027, 2, 23)),
        step("zur U7 gehen", due_on=date.fromisoformat(day)),
    )
    child = active(family.conn, Fact("person", "Mika Muster", role="child"))
    first, last = date(2027, 2, 1), date(2027, 4, 30)
    checkup = plan("U7", kind="checkup", occasion="U7", about=child, target_on=first, end_on=last, steps=steps)
    active(family.conn, checkup, by=None, health=True)
    if is_dropped:
        family.conn.execute("UPDATE step SET status = 'dropped' WHERE text = 'zur U7 gehen'")
    assert (ASK in family.briefing("2027-02-24 06:45")[M1]) is asks


@pytest.mark.parametrize(
    ("weeks", "asks"), [(("02-09", "02-16", "02-23", "03-02"), False), (("02-09", "02-16", "02-23"), True)]
)
def test_24_a_later_date_in_the_calendar_is_the_follow_up(family: Family, weeks: tuple[str, ...], asks: bool) -> None:
    family.have(familie=(None, [on("Logopädie Mika", f"2027-{day}") for day in weeks]))
    assert (ASK in family.briefing("2027-02-24 06:45")[M1]) is asks


def test_24_the_own_calendar_asks_only_its_reader_and_offers_a_private_plan(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT]), anna=(M1, [on("Zahnarzt", "2027-02-23")]))
    got = family.briefing("2027-02-24 06:45")
    assert got[M2] == AFTER
    assert got[M1] == f"{AFTER}\nGestern war „Zahnarzt“. {ASK}plane privat Folgetermin Zahnarzt am 10.03."


def test_24_below_everything_else_of_the_morning(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT, on("Waldtag", "2027-02-24")]))
    active(family.conn, plan(target_on=date(2027, 3, 1), steps=(step(due_on=date(2027, 2, 24)),)))
    family.is_read_often = False
    lines = family.briefing("2027-02-24 06:45")[M1].splitlines()
    starts = ("Guten Morgen. Heute, Mi 24.02.:", "Fällig: ", "Termin: 15:30 „Waldtag“", "Den Kalender ", "Antworte ")
    assert [line.startswith(start) for line, start in zip(lines, starts, strict=False)] == [True] * 5
    assert lines[5:] == [AFTER.removeprefix("Guten Morgen. ")]


@pytest.mark.parametrize("private", [False, True])
def test_24_the_sentence_of_the_question_leads_to_a_plan(
    family: Family, monkeypatch: pytest.MonkeyPatch, private: bool
) -> None:
    fake = thinking_store.put_in_place(monkeypatch)
    now = datetime(2027, 2, 24, 7, 0, tzinfo=TZ)
    engine = Engine(thinking_store.DOOR, True, Health(lambda: 0.0, print), lambda: now)
    family.have(familie=(M1 if private else None, [KINDERARZT]))

    def say(typed: str) -> str:
        [answer] = chat.respond(family.conn, M1, Inbound(Sender("cli", "local"), typed), now, engine=engine)
        return answer.text

    asked = family.briefing("2027-02-24 06:45")[M1]
    offered = say(asked.rpartition("Beispiel: ")[2].replace("10.03.", "12.3."))
    readers = "nur für dich" if private else "für euch beide"
    assert offered.startswith(f"{HEALTH_STAYS}\nVorschlag 1, {readers}: „Folgetermin Kinderarzt Mika“, Fr 12.03.\n")
    assert memory.entries(family.conn, M1, "plan", "active") == ()  # nothing without a yes
    assert "Eingeplant" in say("ja 1")
    [kept] = memory.entries(family.conn, M1, "plan", "active")
    assert kept.health and kept.private is private
    assert len(memory.entries(family.conn, M2, "plan", "active")) == (0 if private else 1)
    assert fake.sent == []  # Claude was there, and nobody asked it
    assert "Fällig: 2 „Folgetermin Kinderarzt Mika“" in family.briefing("2027-03-12 06:45")[M1]


def test_24_a_briefing_that_did_not_get_out_asks_the_next_morning(
    family: Family, monkeypatch: pytest.MonkeyPatch
) -> None:
    kita = whole("Kita zu", "2027-02-24", "2027-02-27")
    family.have(familie=(None, [KINDERARZT, kita]))
    with monkeypatch.context() as m:
        m.setattr(notify.Round, "deliver", lambda self, member, kind, number, text, at, done: done(False))
        assert family.briefing("2027-02-24 06:45") == {M1: "", M2: ""}
    text = "Guten Morgen. Heute, Do 25.02.:\nTermin: „Kita zu“, seit Mi 24.02., bis Fr 26.02.\n"
    text += f"Am Di 23.02. war „Kinderarzt Mika“. {ASK}{SENTENCE.replace('10.', '11.')}"
    assert family.briefing("2027-02-25 06:45") == {M1: text, M2: text}


def test_24_a_week_of_the_family_over_the_real_start(tmp_path: Path) -> None:
    """The invented calendar of the README, read again every night. On Thursday and Friday moss is off."""
    path = enrolled(tmp_path)
    sample = str(Path(__file__).parent.parent / "scripts" / "calendar_muster.json")

    def read(when: str, *args: str) -> None:
        done = run_moss(["calendar", "--db", path, "--file", sample, *args], b"ja\n", when)
        assert (done.returncode, done.stderr) == (0, b"")

    def says(when: str, typed: str = "") -> str:
        done = run_moss(["--channel", "cli", "--db", path], typed.encode(), when)
        assert (done.returncode, done.stderr) == (0, b"")
        return done.stdout.decode()

    read("2027-02-22 05:00", "--allow", "1", "--for", "both")
    week = {}
    for day in ("22", "23", "24", "27", "28"):
        read(f"2027-02-{day} 05:00", "--read")
        week[day] = says(f"2027-02-{day} 06:45")
    question = AFTER.removeprefix("Guten Morgen. ")
    assert week == {
        "22": "Guten Morgen. Heute, Mo 22.02.:\nTermin: 15:30 „Elterngespräch“\n",
        "23": "Guten Morgen. Heute, Di 23.02.:\nTermin: 09:00 „Kinderarzt Mika“\n",
        "24": f"Guten Morgen. Heute, Mi 24.02.:\nTermin: „Kita zu“, bis Fr 26.02.\n{question}\n",
        "27": "",
        "28": "",
    }
    offered = says("2027-02-28 12:00", "plane Folgetermin am 12.3.\n")
    assert "Vorschlag 1, für euch beide: „Folgetermin“, Fr 12.03." in offered
    assert "Eingeplant" in says("2027-02-28 12:01", "ja 1\n")
    assert "Fällig: 2 „Folgetermin“" in says("2027-03-12 06:45")


# ---- what is not stored, and what goes again ---------------------------------------------------------------------


def test_13_private_and_the_kinds_that_are_no_appointment(family: Family) -> None:
    outside = [{"visibility": "private"}, {"visibility": "confidential"}, {"status": "cancelled"}]
    outside += [
        {"eventType": kind} for kind in ("focusTime", "outOfOffice", "workingLocation", "fromGmail", "somethingNew")
    ]
    inside = [{}, {"visibility": "public"}]
    events = [on(f"{MADE_UP} {n}", "2027-02-22", **more) for n, more in enumerate(outside)]
    events += [on(f"Termin {n}", "2027-02-22", **more) for n, more in enumerate(inside)]
    family.have(familie=(None, [*events, {"id": "x", "status": "cancelled"}]))
    assert family.titles() == [f"Termin {n}" for n in range(2)]
    assert not family.in_file(MADE_UP)


# as Google's page on the kinds of events describes it: private, free, all day, every year
BIRTHDAY = {"eventType": "birthday", "visibility": "private", "transparency": "transparent"}


def test_13_birthdays_of_google_stay_out_and_one_written_by_hand_is_in(family: Family) -> None:
    fest = [whole(MADE_UP, "2027-02-22", "2027-02-23", **BIRTHDAY)]
    fest.append(whole(MADE_UP, "2027-02-22", "2027-02-23", eventType="birthday"))
    family.have(familie=(None, [*fest, whole("Oma Geburtstag", "2027-02-22", "2027-02-23")]))
    assert family.titles() == ["Oma Geburtstag"]
    assert "„Oma Geburtstag“" in family.briefing("2027-02-22 06:45")[M1]


def test_14_description_place_and_guests_are_not_stored(family: Family) -> None:
    more = {"description": f"{MADE_UP} eins", "location": f"{MADE_UP} zwei"}
    guests = [{"displayName": f"{MADE_UP} drei"}]
    family.have(familie=(None, [on("Elterngespräch", "2027-02-22", attendees=guests, **more)]))
    assert family.in_file("Elterngespräch") and not family.in_file(MADE_UP)


INVITED = {"organizer": {"email": "x@example.org"}}


@pytest.mark.parametrize(
    ("more", "is_in"),
    [
        ({}, True),
        ({"attendees": [{"responseStatus": "declined"}]}, True),  # a guest cannot come, the family can
        ({"attendees": [{"self": True, "responseStatus": "accepted"}], "attendeesOmitted": True}, True),
        ({"attendees": [{"self": True, "responseStatus": "declined"}]}, False),
        (INVITED | {"attendees": [{"self": True, "responseStatus": "needsAction"}]}, False),
        (INVITED | {"attendees": [{"self": True, "responseStatus": "accepted"}]}, False),  # the sender can write that
        (INVITED | {"creator": {"self": True}}, False),
        ({"organizer": {"self": "true"}}, False),
        ({"organizer": None}, False),
        ({"attendees": "x"}, False),
        ({"guestsCanModify": False}, True),
        ({"guestsCanModify": True}, False),  # a guest could write the title
        ({"guestsCanModify": "true"}, False),
    ],
)
def test_an_invitation_from_outside_and_what_was_declined_stay_out(family: Family, more: Event, is_in: bool) -> None:
    family.have(familie=(None, [on(MADE_UP, "2027-02-22", **more), on("Waldtag", "2027-02-22")]))
    assert family.titles() == ([MADE_UP, "Waldtag"] if is_in else ["Waldtag"])
    assert family.in_file(MADE_UP) is is_in and not family.in_file("example.org")
    assert (MADE_UP in family.briefing("2027-02-22 06:45")[M1]) is is_in
    left_out = "" if is_in else ", Einladungen weggelassen: 1"
    assert family.run("--read") == (0, f"Kalender 1: {2 if is_in else 1} Termine{left_out}\n")


def test_an_invitation_that_cannot_be_read_stops_nothing(family: Family) -> None:
    family.have(familie=(None, [{"summary": 5, "start": "x"} | INVITED, on("Waldtag", "2027-02-22")]))
    assert family.titles() == ["Waldtag"]


def test_15_what_was_deleted_goes_with_the_next_run(family: Family) -> None:
    many = [on(f"{MADE_UP} {n}", "2027-02-22") for n in range(300)]
    family.have(familie=(None, [*many, on("Waldtag", "2027-02-23")]))
    assert family.in_file(MADE_UP)
    del family.events["familie"][:300]
    assert family.read() == 0
    assert family.titles() == ["Waldtag"]
    assert family.in_file("Waldtag") and not family.in_file(MADE_UP)


def test_16_forget_removes_one_calendar_at_once(family: Family) -> None:
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]), anna=(M1, [on(MADE_UP, "2027-02-22")]))
    family.file.rename(family.file.with_name("away"))  # it works without the source
    assert family.in_file(MADE_UP)
    assert family.run("--forget", "2") == (0, FORGOTTEN)
    assert family.titles() == ["Waldtag"] and [one.id for one in store.calendars(family.conn)] == [1]
    assert not family.in_file(MADE_UP)
    assert family.run("--forget", "2")[0] == 4


def test_16_a_run_that_began_before_a_forget_stores_nothing(family: Family) -> None:
    """Its number may belong to another calendar by now, for another reader."""
    family.have(anna=(M1, [on("Friseur", "2027-02-22")]))
    [old] = store.calendars(family.conn)
    assert store.forget_calendar(family.conn, old.id)
    store.allow_calendar(family.conn, old.id, "familie", None)
    store.replace_appointments(family.conn, old, [("2027-02-22", None, None, "Friseur")], 5)
    store.set_calendar_problem(family.conn, old, "unreadable")
    [new] = store.calendars(family.conn)
    assert family.rows() == [] and (new.read_at, new.problem) == (None, None)


def test_16_only_who_takes_a_calendar_from_the_other_is_told_what_stays(family: Family) -> None:
    family.events = {"familie": []}
    family.write()
    told = []
    for reader in ("both", "both", str(M1), str(M2), "both"):
        code, out = family.run("--allow", "1", "--for", reader)
        assert code == 0
        told.append(calendar.STAYS_TEXT in out)
    assert told == [False, False, True, False, False]
    assert "Vergiss" in calendar.STAYS_TEXT


@pytest.mark.parametrize("is_active", [True, False])
def test_the_calendar_of_a_parent_who_left_is_not_read_and_goes(family: Family, is_active: bool) -> None:
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]), jonas=(M2, [on(MADE_UP, "2027-02-22")]))
    family.conn.execute("UPDATE member SET active = ? WHERE id = ?", (is_active, M2))
    family.write({})
    assert family.run("--read")[0] == 4  # a run that cannot read takes only what belongs to nobody any more
    assert family.titles() == ([MADE_UP, "Waldtag"] if is_active else ["Waldtag"])
    assert family.in_file(MADE_UP) is is_active
    family.events["jonas"].append(on("Zahnarzt", "2027-02-24"))
    family.write()
    code, out = family.run("--read")
    assert code == 0
    if is_active:  # null control
        assert family.titles() == [MADE_UP, "Waldtag", "Zahnarzt"]
        return
    assert out == "Kalender 1: 1 Termine\nKalender 2: das Mitglied ist nicht aktiv, wird nicht gelesen\n"
    assert family.titles() == ["Waldtag"] and not family.in_file(MADE_UP)


@pytest.mark.parametrize("number", [str(2**63), "9" * 5000, "0", "-1"])
def test_a_number_that_cannot_be_one_is_a_sentence(
    family: Family, capsys: pytest.CaptureFixture[str], number: str
) -> None:
    family.events = {"familie": []}
    family.write()
    for args in ((f"--forget={number}",), (f"--allow={number}", "--for=both"), ("--allow=1", f"--for={number}")):
        with pytest.raises(SystemExit) as info:
            family.run(*args)
        assert info.value.code == 2 and "keine Nummer" in capsys.readouterr().err
    assert family.run("--forget", str(2**63 - 1))[0] == 4  # null control: there is only no such calendar


GOOD = on("Zoo", "2027-02-25")


@pytest.mark.parametrize(
    "pages",
    [
        [{"items": [GOOD], "nextPageToken": "2"}],  # the second page never came
        [{"items": [GOOD]}, {"error": {"code": 500}}],
        [{"items": [GOOD, "x"]}],
        [{"items": [GOOD, {"summary": MADE_UP} | OWN]}],
        [{"items": [GOOD, timed(MADE_UP, "2027-02-25T10:00:00", "2027-02-25T11:00:00")]}],  # without a time zone
        [{"items": [GOOD, timed(MADE_UP, "9999-12-31T23:59:00-10:00", "9999-12-31T23:59:00-10:00")]}],
        [{"items": [GOOD, GOOD | {"summary": 5}]}],
        [],
        7,
        None,
    ],
)
def test_17_a_broken_answer_leaves_what_was_there(family: Family, pages: object) -> None:
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]), anna=(M1, [on("Friseur", "2027-02-22")]))
    family.events["anna"] = [on("Kino", "2027-02-22")]
    answer = family.answer()
    answer["events"]["familie"] = pages
    family.write(answer)
    code, out = family.run("--read")
    first, second = out.splitlines()
    assert (code, second) == (4, "Kalender 2: 1 Termine")
    assert first.startswith("Kalender 1: nicht lesbar, der alte Stand bleibt. Die Antwort des Kalenders ist un")
    assert family.titles() == ["Kino", "Waldtag"]  # the other calendar is not held up
    assert [one.problem for one in store.calendars(family.conn)] == ["unreadable", None]
    answer["events"]["familie"] = [{"items": [GOOD], "nextPageToken": "2"}, {"items": [on("Ausflug", "2027-02-26")]}]
    family.write(answer)
    assert family.run("--read")[0] == 0  # null control: two whole pages
    assert family.titles() == ["Kino", "Zoo", "Ausflug"]
    assert [one.problem for one in store.calendars(family.conn)] == [None, None]


@pytest.mark.parametrize("data", [b"", b"{", b"[]", b"\xff", b"[" * 200_000])
def test_17_a_broken_file_leaves_what_was_there(family: Family, data: bytes) -> None:
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]))
    family.file.write_bytes(data)
    assert family.run("--read")[0] == 4 and family.titles() == ["Waldtag"]
    assert family.run("--show") == (4, "moss-calendar: Die Kalenderdatei lässt sich nicht lesen.\n")


@pytest.mark.parametrize("is_killed", [True, False])
def test_17_a_run_that_is_killed_while_it_stores_leaves_what_was_there(family: Family, is_killed: bool) -> None:
    """The hard end of a run that hangs on the Pi. False is the null control: the same run without it."""
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]))
    [one] = store.calendars(family.conn)
    rows = [("2027-02-25", None, None, "Zoo"), ("2027-02-26", None, None, "Kino")]
    code = """if True:
        import os, pathlib, signal, sys
        from moss import store
        conn = store.open_store(pathlib.Path(sys.argv[1]), create=False)
        seen = []
        def look(sql):
            seen.extend([sql] if "INSERT INTO appointment" in sql else [])
            if len(seen) == 2 and sys.argv[2] == "True":  # the old rows are gone, the first new one is there
                os.kill(os.getpid(), signal.SIGKILL)
        conn.set_trace_callback(look)
        [one] = store.calendars(conn)
        store.replace_appointments(conn, one, ROWS, one.read_at + 60)
        assert len(seen) == 2
    """.replace("ROWS", repr(rows))
    command = [sys.executable, "-c", code, str(family.w.path), str(is_killed)]
    env = {"HOME": str(family.w.path.parent)}
    done = subprocess.run(command, env=env, check=False, timeout=20)  # noqa: S603 - argv list of our own interpreter
    assert done.returncode == (-signal.SIGKILL if is_killed else 0)
    [after] = store.calendars(family.conn)
    assert family.titles() == (["Waldtag"] if is_killed else ["Zoo", "Kino"])
    assert (after == one) == is_killed


def test_17_a_file_that_is_too_large_leaves_what_was_there(family: Family) -> None:
    family.have(familie=(None, [on("Waldtag", "2027-02-23")]))
    family.events["familie"] = [GOOD]
    data = json.dumps(family.answer()).encode()
    family.file.write_bytes(data.ljust(calendar.MAX_BYTES + 1))
    assert family.run("--read")[0] == 4 and family.titles() == ["Waldtag"]
    family.file.write_bytes(data.ljust(calendar.MAX_BYTES))  # null control
    assert family.run("--read")[0] == 0 and family.titles() == ["Zoo"]


@pytest.mark.parametrize(
    ("summary", "title"),
    [
        ("Elterngespräch um 8 – Raum 2", "Elterngespräch um 8 – Raum 2"),
        ("", "Termin ohne Titel"),
        ("\u200b\x07 \n", "Termin ohne Titel"),
        ("Fest\x1b[2J\nam\u202e See\ud800", "Fest[2J am See"),
        ("x" * 5000, "x" * 100),
    ],
)
def test_18_odd_titles(family: Family, summary: str, title: str) -> None:
    without = {key: value for key, value in GOOD.items() if key != "summary"}
    family.have(familie=(None, [on(summary, "2027-02-22"), without]))
    assert family.titles() == [title, "Termin ohne Titel"]
    assert f"Termin: 15:30 „{title}“" in family.briefing("2027-02-22 06:45")[M1]


def test_the_output_of_a_run_has_numbers_only(family: Family) -> None:
    family.have(familie=(None, [on(MADE_UP, "2027-02-22")]))
    assert family.run("--read") == (0, "Kalender 1: 1 Termine\n")
    assert "familie" not in repr(store.calendars(family.conn))
    assert MADE_UP not in repr(Appointment(date(2027, 2, 22), MADE_UP))


def test_only_half_a_year_back_and_eight_weeks_ahead(family: Family) -> None:
    days = (("2026-08-21", "2026-08-22"), ("2026-08-22", "2026-08-23"))
    days += (("2027-04-18", "2027-04-19"), ("2027-04-19", "2027-04-20"))
    family.have(familie=(None, [whole("Kurs", *pair) for pair in days]))
    assert [row[0] for row in family.rows()] == ["2026-08-22", "2027-04-18"]
