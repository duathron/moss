"""Part W8-3: what the runs of Claude are told beside the plans, what stays in the house, and what belongs together. The
whole request is looked at, never a single field. Every answer of Claude is written by hand."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, put_row
from memory_world import active, add
from test_chat_plans_think import Chat, open_plans
from thinking_store import DOOR, TARGET, Fake, answer, content, family_store, link, plan, put_in_place, tag
from thinking_world import outlook_answer, step

from moss import chat_plans, keep, lookahead, memory, store, thinking
from moss.memory import Rhythm, Step, Stock
from moss.thinking import Block, CalendarEntry, Event, Judged, Order, Week

REASON, NOTE, AMOUNT = "Handwerker Kabelsalat meldet sich", "Flug über Kleckersdorf", 4221
CONCERT, MONDAY = date(2027, 2, 13), date(2027, 2, 1)  # the first is the birthday of Oma Erna


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    chat_plans._states.clear()
    for c in family_store(tmp_path):
        link(c, "Erika Muster", "Jonas Muster")
        yield c
    chat_plans._states.clear()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


def everything(conn: sqlite3.Connection) -> None:
    """Of every kind something that may leave, and beside it what may not."""
    steps = (
        Step("Kisten holen", date(2027, 1, 18), False, "member", M1),
        Step("Kisten packen", MONDAY, False, "member", M2),
        Step("Lampen abbauen", date(2027, 2, 5), False, "open"),
        Step("Geschenk für Papa verstecken", date(2027, 2, 6), False, "member", M1),
    )
    number = active(conn, plan("Umzug", target_on=TARGET, steps=steps))
    done, _, waits, _ = (one.id or 0 for one in content(conn, number).steps)
    memory.change_step(conn, M1, done, "done", NOW)
    assert keep.set_wait(conn, M1, waits, date(2027, 1, 25), REASON, NOW)
    active(conn, plan("Basteln", target_on=date(2027, 1, 10), steps=(Step("Kleber", date(2027, 1, 9), False, "both"),)))
    active(conn, Rhythm("Blumen gießen", date(2027, 1, 8), 1, "week", 1, time(9)))
    active(conn, Stock("Katzenfutter", AMOUNT, date(2027, 1, 15), 100, 3, 3))
    put_row(conn, M1, None, text="Paket abholen")
    conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on, note) VALUES (901, ?, '2027-02-19', '2027-02-21', ?)",
        (M2, NOTE),
    )
    conn.execute("INSERT INTO closure VALUES (902, 'Kita Sonnenschein', '2027-02-18', '2027-02-19')")
    conn.execute("INSERT INTO cover (closure_id, day, who) VALUES (902, '2027-02-18', 'Oma Erna')")


NEVER = (REASON, "Kabelsalat", NOTE, "Kleckersdorf", str(AMOUNT), "Paket", "Vorrat", "Katzenfutter")
# all three wait for the yes of the owner, the last one goes with the absences
NOT_YET = ("Abwesend", "Geschlossen", "Regelmäßig", "Blumen")


def judged(conn: sqlite3.Connection, fake: Fake, *calendar: CalendarEntry, **more: Any) -> Judged:
    fake.answers = [outlook_answer(**more)]
    events = tuple(Event(one.day, one.last_day, one.title, at=one.at) for one in calendar)
    return thinking.judge(conn, DOOR, Block(events, True), calendar, NOW)


def thought(conn: sqlite3.Connection, fake: Fake, text: str, day: date | None, *calendar: CalendarEntry) -> str:
    fake.answers = [answer(step(tag="2027-01-20"), zieltag="2027-02-20")]
    thinking.think(conn, DOOR, Order(text, "person", day, False), calendar, asked_by=M1, now=NOW)
    return "\n".join(fake.sent[-1].texts)


# ---- the whole request, and what never stands in it --------------------------------------------------------------


def test_the_week_is_told_all_it_may_know_and_nothing_else(conn: sqlite3.Connection, fake: Fake) -> None:
    everything(conn)
    judged(conn, fake, CalendarEntry(TARGET, None, "Turnfest", time(9, 30)))
    erika, jonas = tag(fake.sent[-1], "Erika Muster"), tag(fake.sent[-1], "Jonas Muster")
    texts = fake.sent[-1].texts
    assert texts[0] == "Termin: Turnfest, 09:30 Uhr, Samstag, 20.02.2027"
    assert texts[texts.index("Geplant: Umzug, Samstag, 20.02.2027") :] == (
        "Geplant: Umzug, Samstag, 20.02.2027",
        "Schritt: Kisten holen, erledigt",
        f"Schritt: Kisten packen, offen, übernommen von {jonas}, fällig am Montag, 01.02.2027",
        "Schritt: Lampen abbauen, offen, wartet, noch von niemandem übernommen, fällig am Freitag, 05.02.2027",
        f"Schritt: Geschenk für {jonas} verstecken, offen, fällig am Samstag, 06.02.2027",
        "Geplant: Basteln, schon vorbei, Sonntag, 10.01.2027",
        "Schritt: Kleber, offen, übernommen von beiden Eltern, überfällig seit Samstag, 09.01.2027",
    )
    assert erika != jonas and not any(word in fake.text for word in (*NEVER, *NOT_YET))


def test_a_plan_is_told_only_what_falls_into_its_days(
    conn: sqlite3.Connection, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    everything(conn)
    entries = CalendarEntry(TARGET, None, "Theater", time(16)), CalendarEntry(MONDAY, None, "Elternabend", time(19, 30))
    text = thought(conn, fake, "Theater am 20.2.", TARGET, *entries)
    assert text.startswith("Das Vorhaben: Auftrag der Eltern, 16:00 Uhr, Samstag, 20.02.2027\n")
    assert (
        "Anderer Termin: Elternabend, 19:30 Uhr, Montag, 01.02.2027" in text and "Anderer Termin: Theater" not in text
    )
    assert not any(word in text for word in (*NEVER, *NOT_YET, "schon vorbei"))
    monkeypatch.setattr(thinking, "_NOT_YET", ())
    text = thought(conn, fake, "Zoo am 20.2.", TARGET, *entries)
    # Jonas is away then, the Kita was closed until the day before, and the flowers were due then
    assert "Abwesend" in text and "Geschlossen" not in text and "Regelmäßig" not in text


@pytest.mark.parametrize("run", ["weitblick", "vorbereiten"])
def test_the_other_runs_get_nothing_new(conn: sqlite3.Connection, fake: Fake, run: str) -> None:
    everything(conn)
    store.allow_calendar(conn, 1, "familie", None)
    rows = [("2027-02-20", None, "16:00", "Theater"), ("2027-02-01", None, "19:30", "Elternabend")]
    store.replace_appointments(conn, store.calendars(conn)[0], rows, NOW)
    fake.answers = ["net"]
    if run == "weitblick":
        thinking.far_view(conn, DOOR, lookahead.shared_calendar(conn, date(2027, 1, 15)), NOW)
        assert "Uhr" not in fake.text
    else:
        number = active(conn, plan())
        thinking.prepare(conn, DOOR, number, "Schreib eine Einladung", asked_by=M1, now=NOW)
        assert "16:00 Uhr" in fake.text and "19:30" not in fake.text and "Umzug" not in fake.text
    kinds = (*NOT_YET, "übernommen", "fällig", "wartet")
    assert fake.sent[-1].run == run and not any(word in fake.text for word in (*NEVER, *kinds))


# ---- kinds that the owner has not confirmed yet ------------------------------------------------------------------


@pytest.mark.parametrize("run", ["wochenausblick", "durchdenken"])
def test_nobody_is_told_who_is_away_and_what_is_closed(
    conn: sqlite3.Connection, fake: Fake, monkeypatch: pytest.MonkeyPatch, run: str
) -> None:
    everything(conn)

    def text() -> str:
        if run == "durchdenken":
            return thought(conn, fake, "Theater", date(2027, 2, 19))
        judged(conn, fake)
        return "\n".join(fake.sent[-1].texts)

    before = text().replace("Das Vorhaben: Auftrag der Eltern, Freitag, 19.02.2027", "")
    assert not any(word in before for word in (*NOT_YET, "18.02", "19.02", "21.02", "Betreuung offen"))
    monkeypatch.setattr(thinking, "_NOT_YET", ("absences",))  # the routines do not go out alone
    assert "Geschlossen" in (found := text()) and "Regelmäßig" not in found and "Abwesend" not in found
    monkeypatch.setattr(thinking, "_NOT_YET", ("closures",))  # one switch for both
    found = text()
    assert f"Abwesend: {tag(fake.sent[-1], 'Jonas Muster')}, Freitag, 19.02.2027 bis Sonntag, 21.02.2027" in found
    first = "15.01" if run == "wochenausblick" else "19.02"
    assert f"Regelmäßig: Blumen gießen, jede Woche, wieder am Freitag, {first}.2027" in found
    assert "Geschlossen" not in found
    monkeypatch.setattr(thinking, "_NOT_YET", ())
    found = text()
    assert (
        ", Betreuung offen, Donnerstag, 18.02.2027 bis Freitag, 19.02.2027" in found and "Geschlossen: KITA_1" in found
    )
    assert not any(word in found for word in NEVER)


# ---- a hidden day --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("run", ["wochenausblick", "durchdenken"])
def test_the_birthday_of_the_family_stays_hidden_in_the_whole_request(
    conn: sqlite3.Connection, fake: Fake, run: str
) -> None:
    days = (date(2027, 1, 30), date(2027, 2, 6), CONCERT)  # two weeks, one week and no day before
    steps = tuple(Step(f"Sache {n}", day, False, "open") for n, day in enumerate(days))
    active(conn, plan("Geburtstag Oma Erna", target_on=CONCERT, steps=steps))
    calendar = CalendarEntry(CONCERT, None, "Geburtstag Oma Erna", time(15))
    if run == "durchdenken":
        thought(conn, fake, "Zoo", None, calendar)
    else:
        judged(conn, fake, calendar)
    for told in ("30.01", "06.02", "13.02", "Samstag", "15:00", "Woche", "fällig", "1955"):
        assert told not in fake.text, told
    assert fake.text.count("Schritt: Sache") == 3
    active(conn, plan("Theater", target_on=TARGET, steps=steps))  # null control: the same steps of another plan
    judged(conn, fake, calendar)
    assert "Schritt: Sache 0, offen, noch von niemandem übernommen, fällig am Samstag, 30.01.2027" in fake.text


def test_the_party_of_another_child_is_told_roughly_with_its_time(conn: sqlite3.Connection, fake: Fake) -> None:
    paul = CalendarEntry(date(2027, 2, 18), None, "Kindergeburtstag bei Paul", time(15))
    judged(conn, fake, paul, CalendarEntry(date(2027, 2, 18), None, "Geburtstag Oma Erna", time(17)))
    party, feast = fake.sent[-1].texts[:2]
    assert party == "Termin: Kindergeburtstag bei UNBEKANNT_1, 15:00 Uhr, in etwa 5 Wochen"
    assert feast.endswith(", Tag nicht genannt") and "18.02" not in fake.text and "17:00" not in fake.text


def test_a_step_behind_a_hidden_day_was_meant_before_it(conn: sqlite3.Connection, fake: Fake) -> None:
    fake.answers = [answer(step("Brot besorgen", "2027-03-05"), titel="Feier", anlass="Feier", zieltag=None)]
    order = Order("Kindergeburtstag bei Paul", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert "20.02" not in fake.text
    assert [s.due_on for s in content(conn, number).steps] == [TARGET - timedelta(days=1)]
    fake.answers = [answer(step("Kostüm zurückgeben", "2027-02-25"), step("Fotos", "2027-04-30"))]
    number = thinking.think(conn, DOOR, Order("Theater", "person", TARGET, False), (), asked_by=M1, now=NOW).number
    # Claude knew this day, so what comes after it may, but not for ever
    assert [s.due_on for s in content(conn, number).steps] == [date(2027, 2, 25), TARGET + thinking.AFTERWARDS]


# ---- what belongs together ---------------------------------------------------------------------------------------

EVENING = CalendarEntry(date(2027, 2, 4), None, "Elternabend", time(19, 30))
TRAINING = CalendarEntry(date(2027, 2, 4), None, "Turnen", time(16))
GOOD = {
    "text": "Am Donnerstag, 04.02., liegen Turnen und Elternabend um 19:30 Uhr am selben Tag.",
    "frage": "Wer bringt die Kinder?",
    "nummern": [1, 2],
    "geschenk_fuer": "kein Geschenk",
}


@pytest.mark.parametrize(
    ("changes", "stays"),
    [
        ([{"text": "Turnen endet, wenn der Elternabend beginnt.", "frage": None}], True),
        (
            [
                {"text": "Papa ist weg, und das Geschenk für Papa muss noch her."},
                {"text": "Turnen fällt auf den Geburtstag von Erika."},
            ],
            False,
        ),
        ([{"text": "Am 05.02. ist Turnen, und der Elternabend ist am Tag davor."}], False),
        ([{"text": "Turnen endet um 19:15 Uhr, dann ist Elternabend."}], False),
        ([{"text": "Mika hat Fieber, und am Donnerstag ist Turnen."}], False),
        (
            [
                {"text": "Nur einer von beiden Texten.", "nummern": [2, 2]},
                {"text": "Die Frage fragt nichts.", "frage": "Fragt bitte Oma."},
            ],
            False,
        ),
    ],
)
def test_a_connection_is_judged_by_the_code(
    conn: sqlite3.Connection, fake: Fake, changes: list[dict[str, Any]], stays: bool
) -> None:
    found = judged(conn, fake, EVENING, TRAINING, zusammenhaenge=[*(GOOD | one for one in changes), GOOD])
    assert [(one.text, one.question) for one in found.connections] == [
        *([(changes[0]["text"], None)] if stays else []),
        (GOOD["text"], GOOD["frage"]),  # what falls away takes nothing along
    ]


# ---- what comes first ----------------------------------------------------------------------------------------------


def test_first_comes_what_has_to_begin_first(conn: sqlite3.Connection) -> None:
    near, far, late = (Event(date(2027, 2, n), None, f"Treffen {n}") for n in (2, 9, 12))
    (erna,) = thinking.outlook(conn, (), NOW).birthdays  # no verdict of Claude: 29 days before, so "bald"
    said = Judged(prepare=(near, far, late), events=(near, far, late), leads={near: 2, far: 1, late: 0})
    week = Week((), (erna,), (), today=date(2027, 1, 15))
    assert [p.day.day for p in thinking.choose(conn, week, [said]).picks] == [12, 9, 13]
    without = replace(said, leads={})  # null control
    assert [p.day.day for p in thinking.choose(conn, week, [without]).picks] == [2, 9, 12]


# ---- through the chat --------------------------------------------------------------------------------------------


def test_plane_knows_the_calendar_as_the_parents_have_said_it(conn: sqlite3.Connection, fake: Fake) -> None:
    store.allow_calendar(conn, 1, "familie", None)
    rows = [("2027-02-01", None, "19:30", "Elternabend"), ("2027-02-03", None, "10:00", "Flohmarkt")]
    store.replace_appointments(conn, store.calendars(conn)[0], rows, NOW)
    assert keep.say_date(conn, M2, "Flohmarkt", date(2027, 2, 3), NOW)
    assert keep.say_date(conn, M2, "Elternabend", MONDAY, NOW, new_on=date(2027, 2, 4), new_at=time(20))
    fake.answers = [answer()]
    Chat(conn)("plane Theater am 20.2.")
    assert "Anderer Termin: Elternabend, 20:00 Uhr, Donnerstag, 04.02.2027" in fake.sent[-1].texts
    assert "Flohmarkt" not in fake.text and "19:30" not in fake.text and "01.02.2027" not in fake.text


def test_back_takes_a_moved_step_of_a_proposal_back(conn: sqlite3.Connection, fake: Fake) -> None:
    say = Chat(conn)
    number = add(conn, plan())
    say(f"zeig {number}")
    first = content(conn, number).steps
    say(f"verschiebe {first[0].id} auf 9.2.")
    [now_at] = open_plans(conn)
    assert content(conn, now_at).steps[0].due_on == date(2027, 2, 9)
    reply = say("zurück")
    [now_at] = open_plans(conn)
    assert reply.startswith("„Karten kaufen“ liegt wieder auf Mo 01.02.\nVorschlag ")
    assert [(s.text, s.due_on, s.due_fixed) for s in content(conn, now_at).steps] == [
        (s.text, s.due_on, s.due_fixed) for s in first
    ]
    say("zurück")
    assert open_plans(conn) == [now_at]  # only once
