"""Part W6-6: the far view, rows 6-1 to 6-6 of the plan. Every answer of Claude is invented, nothing leaves the house.

2027: 3, 10 and 17 January, 7 February and 4 July are Sundays. 2034 begins with one.
"""

import json
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import FakeClock
from memory_world import active, plan
from test_agenda import at, d
from test_notify import WEEK, Live
from thinking_store import DOOR
from thinking_world import NAMES

from moss import claude, far_view, keep, memory, scheduler, store, thinking
from moss.__main__ import ahead
from moss.brain import Engine, Health
from moss.memory import Fact
from moss.privacy import Name
from moss.scheduler import TZ

SCHOOL = "Mika wird sechs. Wisst ihr, wann bei euch die Anmeldung für die Schule läuft?"
HOLIDAYS = "Wer ist in den Ferien da, wenn die Kita wegfällt?"
HEADING = "Der weite Blick auf die nächsten anderthalb Jahre. Ihr müsst jetzt nichts tun:"
FAR = "weitblick"


def point(text: str = SCHOOL, month: str | None = "2027-03", gift: str = "kein Geschenk") -> dict[str, Any]:
    return {"text": text, "monat": month, "geschenk_fuer": gift}


class Claude:
    """Stands where the door is asked. The outlook fails; the far view gets `points`, or this failure."""

    def __init__(self) -> None:
        self.points: list[dict[str, Any]] | str = [point(), point(HOLIDAYS, None)]
        self.asked: list[tuple[str, str]] = []
        self.text = ""

    def __call__(self, door: object, run: str, filtered: Any, today: date) -> Any:
        assert door is DOOR and run == filtered.run
        self.asked.append((run, f"{today:%m-%d}"))
        if run != FAR:
            return claude.Failed("net")
        self.text = "\n".join(filtered.texts)
        if self.points == "error":
            raise ValueError("Quastenflosser")
        if isinstance(self.points, str):
            return claude.Failed("net")
        return claude.Answer(json.dumps({"punkte": self.points}), 1, 1)

    @property
    def far(self) -> list[str]:
        return [day for run, day in self.asked if run == FAR]


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> Claude:
    made = Claude()
    monkeypatch.setattr(thinking, "_ask_claude", made)
    return made


@pytest.fixture
def live(tmp_path: Path, asked: Claude) -> Iterator[Live]:
    """Wired as `moss` does it."""
    w = World(tmp_path)
    for member in (M1, M2):
        memory.set_marker(w.conn, f"weekly-{member}", "2026-12-27")
    active(w.conn, Fact("person", "Mika Muster", role="child", born_on=date(2021, 3, 4)))
    one = Live(w)
    one.thinking = ahead(Engine(DOOR, False, Health(FakeClock(0.0), print), lambda: NOW_DT))
    one.restart()
    yield one
    w.close()


def evening(live: Live, day: str, first: str = "17:00", last: str = "18:00") -> None:
    when = at(f"{day} {first}")
    while when <= at(f"{day} {last}"):
        live.go(f"{when:%Y-%m-%d %H:%M}")
        when += timedelta(minutes=1)


def week(live: Live, member: int = M1) -> str:
    return next(text for who, _, text in reversed(live.sent) if who == member and text.startswith(WEEK))


# ---- 6-1, 6-2: when ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "tried", "last", "due"),
    [
        ("2034-01-01 17:00", None, None, True),
        ("2027-07-04 17:55", "2027-01-03", "2027-01-03", True),
        ("2027-01-10 17:00", "2027-01-03", None, True),  # the device was off, or the run failed
        ("2028-01-02 17:00", "2027-01-31", "2027-01-31", True),  # July has failed
        ("2027-01-10 17:00", None, "2027-01-17", True),  # noted by a clock that ran ahead
        ("2027-01-10 17:00", "2027-01-03", "2027-01-03", False),
        ("2027-01-03 17:10", "2027-01-03", None, False),
        ("2027-02-07 17:00", None, None, False),
        ("2027-08-01 17:00", None, None, False),
        ("2027-01-04 17:00", None, None, False),
        ("2027-01-03 16:59", None, None, False),
        ("2027-01-03 17:56", None, None, False),
    ],
)
def test_1_a_sunday_in_january_or_july_once_in_half_a_year(
    now: str, tried: str | None, last: str | None, due: bool
) -> None:
    assert scheduler.far_due(at(now), tried and d(tried), last and d(last)) is due


def test_2_the_outlook_comes_first_and_the_far_view_once(live: Live, asked: Claude) -> None:
    evening(live, "2027-01-03", last="17:20")
    live.restart()
    evening(live, "2027-01-03", first="17:21")
    assert asked.asked[-1] == (FAR, "01-03") and asked.far == ["01-03"] and len(asked.asked) > 1
    first, second = (one.number for one in keep.thoughts(live.w.conn, M1))
    block = (
        f"{HEADING}\n{first} „{SCHOOL}“ (März)\n{second} „{HOLIDAYS}“\n"
        f"Aufheben: behalte {first}. Dann spreche ich es im März wieder an."
    )
    assert block in week(live, M1) and block in week(live, M2)
    evening(live, "2027-01-10")
    assert asked.far == ["01-03"] and HEADING not in week(live)


def test_2_no_call_after_the_last_minute(live: Live, asked: Claude) -> None:
    evening(live, "2027-01-03", first="17:56")
    assert asked.asked == [] and live.mark("far-tried") is None
    evening(live, "2027-01-10")
    assert asked.far == ["01-10"]


def test_2_without_access_nothing_is_tried(live: Live, asked: Claude) -> None:
    live.thinking = ahead(None)
    live.restart()
    evening(live, "2027-01-03")
    assert live.mark("far-tried") is None and asked.asked == []


# ---- 6-3: what goes to Claude ------------------------------------------------------------------------------------


def test_3_nothing_private_and_nothing_about_health(live: Live, asked: Claude) -> None:
    conn = live.w.conn
    active(conn, Fact("circumstance", "Im Sommer fahren wir gern ans Meer."))
    active(conn, Fact("circumstance", "Mika nimmt jeden Tag Tabletten."), health=True)
    active(conn, plan("Ausflug", target_on=d("05-01")), private=True)
    active(conn, plan("Sommerfest", target_on=d("05-02")))
    for number, title, reader in ((1, "Straßenfest", None), (2, "Umzug", M2)):
        store.allow_calendar(conn, number, f"calendar-{number}", reader)
        conn.execute(
            "INSERT INTO appointment (calendar_id, day, title) VALUES (?, ?, ?)", (number, f"2027-01-2{number}", title)
        )
    evening(live, "2027-01-03")
    for text in ("ans Meer", "Sommerfest, Sonntag, 02.05.2027", "Straßenfest, Donnerstag, 21.01.2027"):
        assert text in asked.text
    for text in ("Tabletten", "Ausflug", "01.05.2027", "Umzug", "22.01.2027"):  # the filter hides no day
        assert text not in asked.text


def test_3_no_more_appointments_than_in_one_call_of_the_outlook(live: Live, asked: Claude) -> None:
    conn = live.w.conn
    store.allow_calendar(conn, 1, "calendar-1", None)
    rows = [(f"2027-01-{4 + n // 2:02}", f"Termin {n}") for n in range(thinking.MAX_EVENTS + 1)]
    conn.executemany("INSERT INTO appointment (calendar_id, day, title) VALUES (1, ?, ?)", rows)
    evening(live, "2027-01-03")
    assert asked.text.count("Anderer Termin:") == thinking.MAX_EVENTS
    assert "Termin 29," in asked.text and "Termin 30," not in asked.text


# ---- 6-4: what is dropped ----------------------------------------------------------------------------------------

GIVEN = ("Geplant: Zoo, Samstag, 06.02.2027",)


def left(*points: dict[str, Any]) -> list[str]:
    return [text for text, _ in thinking.read_points({"punkte": list(points)}, GIVEN, NAMES, date(2027, 1, 3))]


BAD = {
    "no question": [point("Denkt an die Ferien.")],
    "a day of its own": [point("Habt ihr am 15. März Zeit?")],
    "a month out of reach": [point(month="2028-08"), point(month="2026-12"), point(month="bald")],
    "too long for its line": [point("Was macht ihr " + "x" * 156 + "?")],
    "a time is said": [
        point("Mika muss im März angemeldet sein. Habt ihr das im Blick?"),
        point("Die Bewerbung muss vor Ostern da sein. Klappt das?"),
        point("In KW 11 ist Anmeldung. Wer geht hin?"),
        point("Am 15/3 ist Anmeldung, wer geht?"),
    ],
    "a deadline is said": [
        point("Die Anmeldung endet bald. Wusstet ihr das?"),
        point("Der Ausweis läuft bald ab. Wer kümmert sich?"),
        point("Die Frist ist kurz. Wer kümmert sich?"),
        point("Der Stichtag kommt bald. Wer kümmert sich?"),
        point("Meldet Mika spätestens zum Schulfest an. Klappt das?"),
        point("Mika braucht bis zum Schulfest einen Platz. Klappt das?"),
        point("Es gibt einen Anmeldeschluss. Kennt ihr ihn?"),
        point("Der Ausweis ist nicht mehr lange gültig. Wer kümmert sich?"),
    ],
    "a question says it": [
        point("Wisst ihr, dass die Anmeldung bald endet?"),
        point("Wusstet ihr schon von der Anmeldung im März?"),
        point("Denkt ihr daran, Mika bis März anzumelden?"),
    ],
    "Claude says it is a present": [
        point("Habt ihr schon eine Idee?", gift="ELTERNTEIL_1"),
        point("Habt ihr schon eine Idee?", gift="unklar"),
    ],
    "it sounds like a present": [point("Habt ihr eine Überraschung geplant?", gift="jemand anderes")],
    "it names a parent": [
        point("Erika Muster wird vierzig. Wollt ihr das groß machen?"),
        point("Soll Papa etwas Besonderes bekommen?"),
    ],
    "the day of a parent": [point("Wer besorgt etwas zum Muttertag?")],
    "health": [point("Steht bei Mika wieder eine Impfung an?"), point("Braucht ihr einen Termin bei Dr. Fuchs?")],
}


@pytest.mark.parametrize("bad", BAD.values(), ids=BAD)
def test_4_a_point_that_may_not_be_shown_goes_alone(bad: list[dict[str, Any]]) -> None:
    for one in bad:
        assert left(one, point(HOLIDAYS)) == [HOLIDAYS], one


def test_4_what_looks_like_it_stays() -> None:
    for good in (
        point(month="2028-07"),
        point("Was macht ihr " + "x" * 155 + "?"),
        point("Was braucht ihr für den Zoo am 06.02.?"),
        point("Wisst ihr, wann die Anmeldung endet?"),
        point("Bis wann müsst ihr den Hortplatz für 2028 anmelden?"),
        point("Läuft Mikas Ausweis vor der Reise im Juli ab?"),
        point("Ist Mikas Ausweis bis zum Urlaub im Juli noch gültig?"),
        point("Wisst ihr, ob es für die Anmeldung zur Schule 2028 eine Frist gibt?"),
        point("Wer besorgt das Geschenk für Mika?", gift="jemand anderes"),
        point("Feiert ihr Mikas Geburtstag wieder zu Hause?"),
    ):
        assert left(good) == [good["text"]]


def test_4_the_month_that_runs_already_is_no_month() -> None:
    back = {"punkte": [point(month="2027-01")]}
    assert thinking.read_points(back, GIVEN, NAMES, date(2027, 1, 3)) == ((SCHOOL, None),)


def test_4_the_names_of_the_family_count() -> None:
    names = [Name("person", "Valentin Muster", (), "kind", None), Name("praxis", "Fuchsbau", (), "", None), *NAMES]
    for text, stays in (
        ("Welche Schule passt zu Valentin?", 1),
        ("Was macht ihr am Valentinstag?", 0),
        ("Wer ruft beim Fuchsbau an?", 0),  # a practice
    ):
        assert len(thinking.read_points({"punkte": [point(text)]}, GIVEN, names, date(2027, 1, 3))) == stays, text


def test_4_never_more_than_five_and_none_twice() -> None:
    texts = [f"Was macht ihr in den Ferien, Teil {word}?" for word in ("eins", "zwei", "drei", "vier", "fünf", "sechs")]
    assert left(point(texts[0]), *map(point, texts)) == texts[:5]


# ---- 6-5: a run that fails ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        "net",
        "error",
        [point("Kennt ihr https://muster.example?"), point()],
        [point("Was plant KIND_7?"), point()],
        [point("Denkt an die Ferien.")],
    ],
    ids=["net", "error", "link", "foreign placeholder", "nothing left"],
)
def test_5_the_week_comes_as_ever_and_the_next_sunday_tries_again(
    live: Live, asked: Claude, answer: Any, caplog: pytest.LogCaptureFixture
) -> None:
    active(live.w.conn, plan(target_on=d("02-11")))
    asked.points = answer
    evening(live, "2027-01-03")
    assert asked.far == ["01-03"] and HEADING not in week(live)
    assert "Quastenflosser" not in week(live) and "Einen Teil" not in week(live)
    assert keep.thoughts(live.w.conn, M1) == ()
    said = [one.getMessage() for one in caplog.records if one.name == "moss.far_view"]
    cause = "net" if answer == "net" else "answer" if len(answer) == 2 else "nothing left"
    assert said == ([] if answer == "error" else [f"far view failed: {cause}"])  # `notify` names the type of an error
    asked.points = [point()]
    evening(live, "2027-01-10")
    assert asked.far == ["01-03", "01-10"] and HEADING in week(live)


# ---- 6-6: kept or gone -------------------------------------------------------------------------------------------


def test_6_after_two_weeks_only_what_was_kept_is_left(live: Live) -> None:
    def in_file(text: str) -> bool:
        return any(text.encode() in p.read_bytes() for p in live.w.path.parent.iterdir() if p.name.startswith("m.db"))

    evening(live, "2027-01-03")
    first, _ = (one.number for one in keep.thoughts(live.w.conn, M1))
    assert keep.keep_thought(live.w.conn, M2, first, date(2027, 3, 1))
    evening(live, "2027-01-10")
    assert len(keep.thoughts(live.w.conn, M1)) == 2 and in_file(HOLIDAYS)
    evening(live, "2027-01-17")
    [kept] = keep.thoughts(live.w.conn, M1)
    assert (kept.number, kept.state, kept.month, kept.told) == (first, "kept", date(2027, 3, 1), 0)
    assert in_file(SCHOOL) and not in_file(HOLIDAYS)


def test_6_a_month_that_comes_twice_has_its_year_and_without_one_it_is_the_next_sunday(
    live: Live, asked: Claude
) -> None:
    asked.points = [point(month="2028-03")]
    evening(live, "2027-01-03")
    assert "“ (März 2028)\n" in week(live) and week(live).count("im März 2028 wieder an.") == 1
    asked.points = [point(HOLIDAYS, None)]
    evening(live, "2027-07-04")
    assert "Dann spreche ich es nächsten Sonntag wieder an." in week(live)


def test_6_the_longest_point_keeps_its_question_mark_and_its_month(live: Live, asked: Claude) -> None:
    asked.points = [point("Was macht ihr " + "x " * 77 + "x?", "2028-02")]
    assert len(asked.points[0]["text"]) == thinking.MAX_POINT
    evening(live, "2027-01-03")
    assert "x?“ (Februar 2028)\n" in week(live)


def test_6_who_was_not_reached_on_sunday_gets_it_with_the_next_briefing(live: Live) -> None:
    evening(live, "2027-01-03", last="17:59")
    numbers = [one.number for one in keep.thoughts(live.w.conn, M1)]
    now = int(datetime(2027, 1, 3, 18, tzinfo=TZ).timestamp())

    before = far_view.weekly(live.w.conn, M1, d("2027-01-03"), now)
    assert before is not None
    before.sent(numbers[:1])
    after = far_view.weekly(live.w.conn, M1, d("2027-01-03"), now)
    other = far_view.weekly(live.w.conn, M2, d("2027-01-03"), now)
    assert after is not None and other is not None
    assert ([line.number for line in after.lines], [line.number for line in other.lines]) == (numbers[1:], numbers)
