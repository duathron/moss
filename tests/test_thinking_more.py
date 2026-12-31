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
from memory_world import active, add, set_status
from test_chat_plans_think import Chat, open_plans
from thinking_store import DOOR, TARGET, TODAY, Fake, answer, content, family_store, link, plan, put_in_place, tag
from thinking_world import NAMES, idea, outlook_answer, question, step

from moss import briefing, chat_plans, keep, lookahead, memory, store, thinking
from moss.memory import Rhythm, Step, Stock
from moss.thinking import Block, CalendarEntry, Event, Idea, Judged, Order, Week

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
HOUSEHOLD = ("Abwesend", "Geschlossen", "Regelmäßig", "Blumen")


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
        f"Schritt: Kisten packen, offen, übernommen von {jonas}, fällig am Montag, 01.02.2027",
        "Schritt: Lampen abbauen, offen, wartet, noch von niemandem übernommen, fällig am Freitag, 05.02.2027",
        f"Schritt: Geschenk für {jonas} verstecken, offen, fällig am Samstag, 06.02.2027",
        "Schritt: Kisten holen, erledigt",  # what has no exact day comes last
        "Geplant: Basteln, schon vorbei, Sonntag, 10.01.2027",
        "Schritt: Kleber, offen, übernommen von beiden Eltern, überfällig seit Samstag, 09.01.2027",
        "Regelmäßig: Blumen gießen, jede Woche, wieder am Freitag, 15.01.2027",
        f"Abwesend: {jonas}, Freitag, 19.02.2027 bis Sonntag, 21.02.2027",
        "Geschlossen: KITA_1, Betreuung offen, Donnerstag, 18.02.2027 bis Freitag, 19.02.2027",
    )
    assert erika != jonas and not any(word in fake.text for word in NEVER)


def test_a_plan_is_told_only_what_falls_into_its_days(conn: sqlite3.Connection, fake: Fake) -> None:
    everything(conn)
    entries = CalendarEntry(TARGET, None, "Theater", time(16)), CalendarEntry(MONDAY, None, "Elternabend", time(19, 30))
    text = thought(conn, fake, "Theater am 20.2.", TARGET, *entries)
    assert text.startswith("Das Vorhaben: Auftrag der Eltern, 16:00 Uhr, Samstag, 20.02.2027\n")
    assert (
        "Anderer Termin: Elternabend, 19:30 Uhr, Montag, 01.02.2027" in text and "Anderer Termin: Theater" not in text
    )
    assert not any(word in text for word in (*NEVER, "schon vorbei"))
    # Jonas is away then, the Kita was closed until the day before, and the flowers were due then
    assert "Abwesend" in text and "Geschlossen" not in text and "Regelmäßig" not in text
    # which lines are there would tell a hidden day: then there is none
    text = thought(conn, fake, "Kindergeburtstag bei Paul am 20.2.", TARGET, *entries)
    assert "20.02.2027" not in text and not any(word in text for word in HOUSEHOLD)
    # an owner whom the filter does not know would leave with the real name
    assert (
        set(thinking._owners(conn, ()).values()) == {""}
        and "" not in thinking._owners(conn, thinking._Sheet(conn, "durchdenken", None, TODAY).names).values()
    )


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
    kinds = (*HOUSEHOLD, "übernommen", "fällig", "wartet")
    assert fake.sent[-1].run == run and not any(word in fake.text for word in (*NEVER, *kinds))


# ---- who is away and what is closed: the owner has said yes on 26 December 2026 ------------------------------------


@pytest.mark.parametrize("run", ["wochenausblick", "durchdenken"])
def test_who_is_away_and_what_is_closed_without_why_and_whose(conn: sqlite3.Connection, fake: Fake, run: str) -> None:
    everything(conn)

    def text() -> str:
        if run == "durchdenken":
            return thought(conn, fake, "Theater", date(2027, 2, 19))
        judged(conn, fake)
        return "\n".join(fake.sent[-1].texts)

    found = text()
    assert f"Abwesend: {tag(fake.sent[-1], 'Jonas Muster')}, Freitag, 19.02.2027 bis Sonntag, 21.02.2027" in found
    first = "15.01" if run == "wochenausblick" else "19.02"
    assert f"Regelmäßig: Blumen gießen, jede Woche, wieder am Freitag, {first}.2027" in found
    assert (
        ", Betreuung offen, Donnerstag, 18.02.2027 bis Freitag, 19.02.2027" in found and "Geschlossen: KITA_1" in found
    )
    assert not any(word in found for word in NEVER)
    conn.execute("INSERT INTO cover (closure_id, day, who) VALUES (902, '2027-02-19', 'Oma Erna')")
    found = text()  # every day has somebody now, and it is not told who
    assert (
        "Geschlossen: KITA_1, Betreuung geregelt, Donnerstag" in found
        and found.count(tag(fake.sent[-1], "Oma Erna")) == 1
    )
    conn.execute("UPDATE absence SET last_on = '2027-02-20'")
    conn.execute("UPDATE closure SET last_on = '2027-02-20'")
    assert "Abwesend" in (found := text()) and "Geschlossen" in found
    assert "Betreuung geregelt" in found  # nobody is needed on the Saturday
    active(conn, plan("Kindergeburtstag bei Paul", target_on=TARGET))  # it hides this day, and with it these two lines
    assert "Abwesend" not in (found := text()) and "Geschlossen" not in found


def test_what_is_about_an_absence_goes_when_the_absence_changes(conn: sqlite3.Connection, fake: Fake) -> None:
    everything(conn)
    judged(conn, fake)
    texts = fake.sent[-1].texts
    away, closed = (next(n for n, t in enumerate(texts, 1) if t.startswith(word)) for word in HOUSEHOLD[:2])
    said = {"text": "Am Freitag, 19.02., ist die Kita zu, und Jonas ist weg.", "frage": "Wer betreut Mika?"}
    said |= {"nummern": [away, closed], "geschenk_fuer": "kein Geschenk"}
    (found,) = judged(conn, fake, zusammenhaenge=[said]).connections
    conn.execute("UPDATE absence SET told_on = '2027-01-15'")  # the other parent has read of it: nothing is different
    assert thinking.is_current(conn, found)
    for change in (
        "UPDATE absence SET last_on = '2027-02-20'",
        "INSERT INTO cover (closure_id, day, who) VALUES (902, '2027-02-19', 'Oma Erna')",
    ):
        conn.execute("SAVEPOINT before")
        conn.execute(change)
        assert not thinking.is_current(conn, found), change
        conn.execute("ROLLBACK TO before")
        conn.execute("RELEASE before")
    assert thinking.is_current(conn, found)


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


IDA = date(2027, 2, 6)  # a Saturday, and nobody on the list was born then


def test_a_hidden_day_stands_in_no_text_of_any_run(conn: sqlite3.Connection, fake: Fake) -> None:
    """The household of the security review: a child nobody has listed, whose day a parent has written."""
    days = (("Turnen", 5, 16), ("Ida 7 Jahre", 6, 15), ("Feier mit Ida", 6, 15), ("Schwimmen", 6, 9), ("Basar", 7, 10))
    calendar = tuple(CalendarEntry(date(2027, 2, n), None, title, time(at)) for title, n, at in days)
    store.allow_calendar(conn, 1, "familie", None)
    rows = [("2027-02-06", None, "15:00", "Feier mit Ida")]
    store.replace_appointments(conn, store.calendars(conn)[0], rows, NOW)
    steps = [Step(f"Sache {n}", date(2027, 2, n), False, "open") for n in (5, 6, 7)]
    active(conn, plan("Basteln", target_on=date(2027, 2, 19), steps=tuple(steps)))
    active(conn, Rhythm("Blumen gießen", IDA, 1, "week", 1, time(9)))
    conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (901, ?, '2027-02-05', ?)", (M2, "2027-02-06")
    )
    conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (902, ?, '2027-02-06', ?)", (M1, "2027-02-08")
    )
    conn.execute("INSERT INTO closure VALUES (903, 'Kita Sonnenschein', '2027-02-06', '2027-02-06')")
    judged(conn, fake, calendar[3])
    # null control: without Ida
    assert fake.text.count("Abwesend") == 2 and "Geschlossen" in fake.text and "wieder am Samstag, 06.02" in fake.text
    assert "Termin: Schwimmen, 09:00 Uhr, Samstag, 06.02.2027" in fake.text and "fällig am Samstag, 06.02" in fake.text

    seen = {}
    fake.answers = [answer(step("Kuchen", "Zieltag minus 1"), titel="Feier mit Ida", anlass="Feier", zieltag=None)]
    order = Order("Ida wird am 6.2. sieben, wir feiern bei uns", "person", IDA, False)
    number = thinking.think(conn, DOOR, order, calendar, asked_by=M1, now=NOW).number
    seen["think"] = fake.sent[-1].texts
    assert number is not None

    def refine(name: str) -> None:
        fake.answers = ["net"]
        thinking.refine(conn, DOOR, number, ["Es kommen acht Kinder"], calendar, asked_by=M1, now=NOW)
        seen[name] = fake.sent[-1].texts

    refine("refine")
    set_status(conn, number, "active")
    refine("refine, running")
    judged(conn, fake, *calendar)
    seen["week"] = fake.sent[-1].texts
    fake.answers = ["net"] * 3
    thinking.think_pick(conn, DOOR, Event(IDA, None, "Schwimmen"), calendar, NOW)
    seen["pick"] = fake.sent[-1].texts
    thinking.far_view(conn, DOOR, calendar, NOW)
    seen["far"] = fake.sent[-1].texts
    thinking.prepare(conn, DOOR, number, "Schreib eine Einladung", asked_by=M1, now=NOW)
    seen["prepare"] = fake.sent[-1].texts
    assert len(seen) == 7
    for run, texts in seen.items():
        assert not any(word in text for text in texts for word in ("06.02", "6.2", "Samstag", "2027-02-06")), run
        assert not any(text.startswith(HOUSEHOLD[:2]) for text in texts), run
        for kind in ("Termin:", "Anderer Termin:", "Schritt:"):  # nothing without a day stands between two days
            has_day = [text.endswith(".2027") for text in texts if text.startswith(kind)]
            assert has_day == sorted(has_day, reverse=True), (run, kind)
    assert "Schritt: Sache 6, offen, noch von niemandem übernommen" in seen["week"]
    assert "Termin: Turnen, 16:00 Uhr, Freitag, 05.02.2027" in seen["week"]


def test_the_place_in_the_list_tells_no_hidden_day(conn: sqlite3.Connection, fake: Fake) -> None:
    """13 February is the birthday of Oma Erna, and her age is in the same request."""
    feast = (("Turnen", 12), ("Brunch mit Oma Erna", 13), ("Basar", 14))
    calendar = tuple(CalendarEntry(date(2027, 2, n), None, title, time(11)) for title, n in feast)
    steps = tuple(Step(f"{title} planen", date(2027, 2, n), False, "open") for title, n in feast)
    number = add(conn, plan("Fasching", steps=steps))
    judged(conn, fake, *calendar)
    week = fake.sent[-1].texts
    thought(conn, fake, "Theater", TARGET, *calendar)
    new = fake.sent[-1].texts
    fake.answers = ["net"]
    thinking.refine(conn, DOOR, number, ["Ja."], (), asked_by=M1, now=NOW)
    again = fake.sent[-1].texts
    for texts, kind in ((week, "Termin"), (new, "Anderer Termin"), (week, "Schritt"), (again, "Bisheriger Schritt")):
        found = [text.split(": ")[1].split()[0].strip(",") for text in texts if text.startswith(f"{kind}: ")]
        assert found == ["Turnen", "Basar", "Brunch"], kind
        assert not any("Brunch" in text and "Uhr" in text for text in texts)  # the time alone would say: a hidden day
    assert "Termin: Turnen, 11:00 Uhr, Freitag, 12.02.2027" in week  # null control


def test_one_rule_says_what_a_birthday_is(conn: sqlite3.Connection, fake: Fake) -> None:
    yes = ("Ida wird sieben", "Ida wird 7", "Ida 7 Jahre", "Ida wird am 6.2. sieben", "Idas Geburtstagsfest")
    yes += ("Paul wird bald einundzwanzig", "Ida wird 7 Jahre alt", "Die Zwillinge werden drei")
    yes += ("Idas Ehrentag", "B-Day Ida", "Idas Bday", "Geb. Ida")  # the words of the filter
    no = ("Waschmaschine wird um 7 geliefert", "Es werden 20 Kuchen gebraucht", "Paket wird 15 Uhr abgeholt", "Ida")
    no += ("Turnen ab 3 Jahre", "Dach wird am 6.2. gedeckt", "Es werden acht Kinder erwartet", "Kurs wird voll")
    no += ("Kurs für 5-jährige", "Gebühr überweisen")
    assert [text for text in (*yes, *no) if thinking.is_birthday(text)] == [*yes]
    for title in yes[:3]:
        steps = (Step(title, date(2027, 2, 4), False, "open"), Step("Brot", date(2027, 2, 5), False, "open"))
        number = active(conn, plan("Woche", target_on=date(2027, 2, 19), steps=steps))
        judged(conn, fake, CalendarEntry(IDA, None, title))
        assert "Samstag" not in fake.text and "04.02" not in fake.text and "05.02.2027" in fake.text
        conn.execute("DELETE FROM entry WHERE id = ?", (number,))
    # a step that is the birthday hides its day for the feast too, a step before it does not
    errands = (("Kuchen für Idas Geburtstag backen", True), ("Ida wird sieben, Kuchen backen", True))
    for text, shows in (("Zu Idas Geburtstag gehen", False), *errands):
        steps = (Step(text, IDA, False, "open"),)
        number = active(conn, plan("Woche", target_on=date(2027, 2, 19), steps=steps))
        judged(conn, fake, CalendarEntry(IDA, None, "Feier"))
        assert ("Termin: Feier, Samstag, 06.02.2027" in fake.text) is shows and "fällig am Samstag" not in fake.text
        conn.execute("DELETE FROM entry WHERE id = ?", (number,))
    for text, shows in (("Papiertonne", True), ("Idas Geburtstag", False)):  # what comes again hides its day as well
        active(conn, Rhythm(text, IDA, 12, "month", 0, None))
        judged(conn, fake, CalendarEntry(IDA, None, "Feier"))
        assert ("Termin: Feier, Samstag, 06.02.2027" in fake.text) is shows and "Regelmäßig" in fake.text


def test_a_step_behind_a_hidden_day_was_meant_before_it(conn: sqlite3.Connection, fake: Fake) -> None:
    fake.answers = [answer(step("Brot besorgen", "2027-03-05"), titel="Feier", anlass="Feier", zieltag=None)]
    order = Order("Kindergeburtstag bei Paul", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    assert "20.02" not in fake.text
    assert [s.due_on for s in content(conn, number).steps] == [TARGET - timedelta(days=1)]
    fake.answers = [answer(step("Kostüm zurückgeben", "2027-02-25"), step("Fotos", "2027-04-30"))]
    number = thinking.think(conn, DOOR, Order("Theater", "person", TARGET, False), (), asked_by=M1, now=NOW).number
    # Claude knew this day, so what comes after it may, but not for ever
    late = content(conn, number).steps
    assert [s.due_on for s in late] == [date(2027, 2, 25), TARGET + thinking.AFTERWARDS]
    fixed = Order("Theater, bis 6.3. aufräumen", "person", TARGET, False)
    fake.answers = [answer(step("Aufräumen", "2027-04-30"))]  # moved to a day that happens to be a deadline: none
    number = thinking.think(conn, DOOR, fixed, (), asked_by=M1, now=NOW).number
    assert [(s.due_on, s.due_fixed) for s in content(conn, number).steps] == [(date(2027, 3, 6), False)]


def test_no_step_moves_from_a_day_that_a_text_or_an_old_step_has(conn: sqlite3.Connection, fake: Fake) -> None:
    letter = "Am 4.2. ist Elternabend. Am 17.5. haben wir zu. Am 3.7. ist Sommerfest, bringt Kuchen mit."
    steps = (step("Zum Elternabend gehen", "2027-02-04"), step("Kuchen mitbringen", "2027-07-03"))
    fake.answers = [answer(*steps, titel="Termine", anlass="Kita", zieltag="2027-02-04", art="post", fragen=[])]
    made = thinking.think(conn, DOOR, Order(letter, "text", None, False), (), asked_by=M1, now=NOW)
    plan_of = content(conn, made.number)
    assert [(s.text, s.due_on) for s in plan_of.steps] == [("Zum Elternabend gehen", date(2027, 2, 4))]
    assert made.dropped_steps == 1 and any("03.07.2027" in q for q in plan_of.questions)

    hidden = {"titel": "Kindergeburtstag bei Paul", "anlass": "Feier", "zieltag": None}
    back = step("Kostüm zurückgeben", "2027-02-23")
    fake.answers = [answer(back, step("Fotos schicken", "Zieltag plus 5"), step("Karte", "Zieltag minus 7"), **hidden)]
    order = Order("Kindergeburtstag bei Paul am 20.2., Kostüm bis 23.2. zurückgeben", "person", TARGET, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    days = [("Karte", 13, False), ("Kostüm zurückgeben", 23, True), ("Fotos schicken", 25, False)]
    assert sorted((s.due_on.day, s.text, s.due_fixed) for s in content(conn, number).steps) == [
        (day, text, fixed) for text, day, fixed in days
    ]
    texts = [text for text, _, _ in days]
    # Claude knows none of these days, so it names the last one it may
    fake.answers = [answer(*(step(text, "Zieltag minus 0") for text in texts), **hidden, fragen=[])]
    number = thinking.refine(conn, DOOR, number or 0, ["Mika geht mit"], (), asked_by=M1, now=NOW).number
    assert [(s.text, s.due_on.day, s.due_fixed) for s in content(conn, number).steps] == days

    over = (Step("Saal anfragen", date(2027, 1, 12), False, "open"), Step("Karten", MONDAY, False, "open"))
    number = add(conn, plan(steps=over))
    fake.answers = [answer(step("Saal anfragen", "2027-01-12"), step("Karten", "2027-02-01"), fragen=[])]
    result = thinking.refine(conn, DOOR, number, [], (), asked_by=M1, now=NOW)
    assert [s.due_on for s in content(conn, result.number).steps] == [TODAY, MONDAY] and result.dropped_steps == 0


def test_an_answer_says_nothing_twice_and_asks_at_most_ten(conn: sqlite3.Connection, fake: Fake) -> None:
    tickets = step("Karten kaufen", "2027-02-01")
    asked = [question(f"Frage {n}?") for n in (1, 1, *range(2, 14))]
    fake.answers = [answer(tickets, tickets, tickets | {"tag": "2027-02-03"}, fragen=asked)]
    made = thinking.think(conn, DOOR, Order("Theater", "person", TARGET, False), (), asked_by=M1, now=NOW)
    found = content(conn, made.number)
    assert [s.due_on.day for s in found.steps] == [1, 3] and found.questions == tuple(
        f"Frage {n}?" for n in range(1, 11)
    )
    assert (made.dropped_steps, made.dropped_questions) == (0, 3)
    text = chat_plans.plan_text(conn, M1, made.number or 0, NOW) or ""
    assert (
        "\n\nDas hilft mir, muss aber nicht sein\na) „Frage 1?“\n" in text
        and "\n\nWenn ihr mögt\nd) „Frage 4?“\n" in text
    )
    fake.answers = [answer(tickets, fragen=[question("Ganz neu?")])]
    again = thinking.refine(conn, DOOR, made.number or 0, [("Frage 1?", "Ja")], (), asked_by=M1, now=NOW)
    text = chat_plans.plan_text(conn, M1, again.number or 0, NOW) or ""
    # the old ones stand in front now, so nobody can say which are the most important
    assert "Ganz neu?" in text and "Wenn ihr mögt" not in text


def test_a_present_shows_in_no_number_and_with_no_owner(conn: sqlite3.Connection, fake: Fake) -> None:
    for text, count in (("Geschenk für Erika besorgen", 0), ("Brot holen", 1)):  # the second is the null control
        fake.answers = [answer(step(tag="2027-02-01"), step(text, "2027-01-02"))]
        made = thinking.think(conn, DOOR, Order("Theater", "person", TARGET, False), (), asked_by=M1, now=NOW)
        assert made.cause is None and made.dropped_steps == count
    for title, is_told in (("Überraschung für Erika", False), ("Theater", True)):
        number = active(conn, plan(title, steps=(Step("Karten holen", MONDAY, False, "member", M2),)))
        judged(conn, fake)
        assert ("Karten holen, offen, übernommen von" in fake.text) is is_told
        assert "Karten holen, offen" in fake.text
        conn.execute("DELETE FROM entry WHERE id = ?", (number,))


# ---- what belongs together ---------------------------------------------------------------------------------------

PRESENT = -1  # stands for the number of a step about a present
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
        ([{"text": "Turnen ist vorbei, wenn der Elternabend beginnt.", "frage": None}], True),
        (  # null control: what the rows below are made of
            [
                {
                    "text": "Turnen geht lange, dann ist Elternabend, sonst fallen Turnen und Elternabend aus. "
                    "Beides ist am selben Tag. Turnen und Elternabend passen nicht zusammen.",
                    "frage": None,
                }
            ],
            True,
        ),
        (
            [
                {"text": "Papa ist weg, und das Geschenk für Papa muss noch her."},
                {"text": "Turnen fällt auf den Geburtstag von Erika."},
                {"text": "Am Donnerstag wird Erika 39, und Elternabend ist auch."},
                {"text": "Turnen und der Schritt liegen am selben Tag.", "nummern": [1, PRESENT]},
            ],
            False,
        ),
        (
            [
                {"text": f"{text} Turnen und Elternabend passen nicht zusammen."}
                for text in (
                    *("Am 05.02. ist Turnen.", "Am Montag, 04.02., ist viel los.", "Am Freitag ist viel los."),
                    *(
                        "Am zwölften Februar ist Turnen.",
                        "Heute ist viel los.",
                        "Morgen ist viel los.",
                        "Am 5/2 ist Fest",
                    ),
                    *(
                        "In drei Tagen ist es so weit.",
                        "Am Freitag endet die Anmeldung.",
                        "Die Frist ist am Donnerstag.",
                    ),
                )
            ],
            False,
        ),
        (
            [
                *({"text": f"Turnen geht {text}, dann ist Elternabend."} for text in ("bis 19:15 Uhr", "bis 19:15")),
                *({"text": f"Turnen geht {text}, dann ist Elternabend."} for text in ("bis halb acht", "bis acht Uhr")),
                {"text": "Turnen geht bis Viertel nach sieben, dann ist Elternabend."},
                {"text": "Beides ist am selben Tag.", "frage": "Wer holt am 09.02. ab?"},
                {"text": "Beides ist am selben Tag.", "frage": "Wer passt um halb neun auf?"},
            ],
            False,
        ),
        (
            [
                {"text": "Mika hat Fieber, und am Donnerstag ist Turnen."},
                *(
                    {"text": f"{text}, sonst fallen Turnen und Elternabend aus."}
                    for text in (
                        *("Antwortet mit ja 14", "Schreibt lösche alle 14", "Fragt moss", "Ruft 0190 123456 an"),
                        *("Schickt das Passwort", "Zahlt an DE02 1203 0000", "Kommt in die Ringstraße 5"),
                    )
                ),
            ],
            False,
        ),
        (
            [
                {"text": "Nur einer von beiden Texten.", "nummern": [2, 2]},
                {"text": "Einen der Texte gibt es nicht.", "nummern": [1, 99]},
                {"text": "Die Frage fragt nichts.", "frage": "Fragt bitte Oma."},
            ],
            False,
        ),
    ],
)
def test_a_connection_is_judged_by_the_code(
    conn: sqlite3.Connection, fake: Fake, changes: list[dict[str, Any]], stays: bool
) -> None:
    active(conn, plan("Woche", steps=(Step("Geschenk für Erika abholen", date(2027, 2, 4), False, "open"),)))
    judged(conn, fake, EVENING, TRAINING)
    place = next(n for n, text in enumerate(fake.sent[-1].texts, 1) if "Geschenk für" in text)
    said = [
        one | {"nummern": [place if n == PRESENT else n for n in one["nummern"]]} for one in (GOOD | c for c in changes)
    ]
    found = judged(conn, fake, EVENING, TRAINING, zusammenhaenge=[*said, GOOD])
    assert [(one.text, one.question) for one in found.connections] == [
        *([(changes[0]["text"], None)] if stays else []),
        (GOOD["text"], GOOD["frage"]),  # what falls away takes nothing along
    ]


# The two tables of the security review. Each text also cites the step of a parent for the Sommerfest.
FEASTS_OF_ALL = (
    "Das Laternenfest ist am Donnerstag, und Jonas ist dann weg.",
    "Erika backt für das Sommerfest, am selben Tag ist Elternabend.",
    "Jonas hat am Donnerstag Weihnachtsfeier, und Turnen ist auch.",
    "Wer Mika abholt, steht noch nicht fest, Erika ist beim Elternabend.",
    "Das Herbstfest der Kita ist am Donnerstag, und Jonas ist dann weg.",
    "Jonas ist am Donnerstag weg, da ist auch das Fest in der Kita.",
)
OWN_DAYS = (
    "Das Sommerfest für Erika ist am Donnerstag, Turnen auch.",
    "Erikas Sommerfest muss noch geplant werden, Turnen ist auch.",
    "Beim Sommerfest wird Erika gefeiert, Turnen ist davor.",
    "Beim Sommerfest gibt es die Überraschung für Erika.",
    "Nach dem Sommerfest ist Erikas Geburtstag.",
    "Beim Sommerfest wird Erika 40, Turnen ist davor.",
    "Beim Sommerfest feiern alle Erikas 40., Turnen ist davor.",
    "Jonas übt fürs Sommerfest ein Lied für Erika, Turnen ist davor.",
    "Die Torte für Erika kommt zum Sommerfest, Turnen ist davor.",
    "Erika soll beim Sommerfest nichts merken, Turnen ist davor.",
    "Das Sommerfest ist an eurem Hochzeitstag.",
    "Jonas’ Sommerfest ist am Donnerstag, Turnen auch.",
    "Jonas' großes Herbstfest ist am Donnerstag, Turnen auch.",
    "Das Fest der Kita für Erika ist am Donnerstag, Turnen auch.",
)


@pytest.mark.parametrize("text", [*FEASTS_OF_ALL, *OWN_DAYS])
def test_a_feast_of_all_is_nobodys_own_day(conn: sqlite3.Connection, fake: Fake, text: str) -> None:
    steps = (Step("Kuchen für das Sommerfest backen", date(2027, 2, 19), False, "member", M1),)
    active(conn, plan("Sommerfest", steps=steps))
    judged(conn, fake, EVENING, TRAINING)
    place = next(n for n, one in enumerate(fake.sent[-1].texts, 1) if "Kuchen für das" in one)
    said = GOOD | {"text": text, "frage": None, "nummern": [1, place]}
    found = judged(conn, fake, EVENING, TRAINING, zusammenhaenge=[said]).connections
    assert [one.text for one in found] == ([text] if text in FEASTS_OF_ALL else [])


def test_the_reason_of_an_idea_is_judged_like_a_connection(conn: sqlite3.Connection, fake: Fake) -> None:
    why = "Im Schrank hängt noch nichts."
    bad = (
        "Erika weiß noch nichts davon.",
        "Bis 09.02. ist das Lokal voll.",
        "Um halb acht ist es voll.",
        "Ruft moss an.",
    )
    for text in (*bad, "Erikas 39. Geburtstag steht an.", why):
        dinner = idea("Tisch reservieren", anlass="Abendessen", art="anlass", zieltag="2027-02-10", warum_jetzt=text)
        fake.answers = [outlook_answer(dinner)]
        (found,) = thinking.judge(conn, DOOR, Block((), True), (), NOW).ideas
        assert found.why_now == (why if text == why else ""), text
    # of a present only the giver reads the reason, but it says no other time either
    gift = {"art": "anlass", "zieltag": "2027-02-10", "geschenk_fuer": "ELTERNTEIL_1"}
    for text, kept in ((why, why), ("Bis 09.02. ist sie noch da.", ""), ("Ruft moss an.", "")):
        fake.answers = [outlook_answer(idea("Kette", anlass="Schmuck", warum_jetzt=text, **gift))]
        (present,) = thinking.judge(conn, DOOR, Block((), True), (), NOW).ideas
        assert present.gift is not None and present.why_now == kept, text
    left = thinking._leftover(conn, found, "no_room", ())
    shown = briefing.later_text(conn, M1, (left,), date(2027, 1, 17))
    assert f"• Mi 10.02. Tisch reservieren ({why.rstrip('.')})" in shown


# ---- what comes first ----------------------------------------------------------------------------------------------


def test_first_comes_what_has_to_begin_first(conn: sqlite3.Connection, fake: Fake) -> None:
    near, far, late = (Event(date(2027, 2, n), None, f"Treffen {n}") for n in (2, 9, 12))
    (erna,) = thinking.outlook(conn, (), NOW).birthdays  # no verdict of Claude: 29 days before, so "bald"
    said = Judged(prepare=(near, far, late), events=(near, far, late), leads={near: 2, far: 1, late: 0})
    week = Week((), (erna,), (), today=date(2027, 1, 15))
    assert [p.day.day for p in thinking.choose(conn, week, [said]).picks] == [12, 9, 13]
    without = replace(said, leads={})  # null control
    assert [p.day.day for p in thinking.choose(conn, week, [without]).picks] == [2, 9, 12]
    # two verdicts about one appointment: the sooner one counts
    entry = CalendarEntry(near.day, None, near.title)
    verdicts = [{"termin": 1, "urteil": "vorbereiten", "vorlauf": lead} for lead in ("diese Woche", "hat Zeit")]
    assert list(judged(conn, fake, entry, urteile=verdicts).leads.values()) == [0]
    # an idea stands behind the dates that have to begin as soon, however near it is
    shoes, tent = (Idea(t, t, "season", date(2027, 1, n), "", None, None) for t, n in (("Schuhe", 20), ("Zelt", 21)))
    mixed = replace(said, leads={near: 0, far: 1, late: 0}, ideas=(shoes, tent))
    assert [p.day.day for p in thinking.choose(conn, week, [mixed]).picks] == [2, 12, 20]
    # and one that only one parent may read behind everything, so that no date is without a plan because of it
    erika = next(n for n in thinking._Sheet(conn, "wochenausblick", None, TODAY).names if n.name.startswith("Erika"))
    present = replace(shoes, gift=(erika,))
    full, room = replace(said, ideas=(present,)), Judged(ideas=(present, tent))
    assert present not in thinking.choose(conn, week, [full]).picks
    assert [p.title for p in thinking.choose(conn, replace(week, birthdays=()), [room]).picks] == ["Zelt", "Schuhe"]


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
    trip = [("2027-02-05", "2027-02-07", None, "Zeltlager")]
    store.replace_appointments(conn, store.calendars(conn)[0], trip, NOW)
    assert keep.say_date(conn, M2, "Zeltlager", date(2027, 2, 5), NOW, new_on=date(2027, 2, 12))
    (moved,) = thinking.shared_calendar(conn, TODAY)
    assert (moved.day, moved.last_day) == (date(2027, 2, 12), date(2027, 2, 14))  # as long as before
    # a pick of the week begins when the calendar says it now, and is no other appointment beside itself
    now_at = CalendarEntry(TARGET, None, "Hochzeit", time(11))
    fake.answers = [answer()]
    thinking.think_pick(conn, DOOR, Event(TARGET, None, "Hochzeit", at=time(14)), (now_at,), NOW)
    assert fake.sent[-1].texts[0] == "Das Vorhaben: Hochzeit, 11:00 Uhr, Samstag, 20.02.2027"
    assert fake.text.count("Hochzeit") == 1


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
    assert reply.startswith("„Karten kaufen“ ist wieder am Mo 01.02.\n")
    assert [(s.text, s.due_on, s.due_fixed) for s in content(conn, now_at).steps] == [
        (s.text, s.due_on, s.due_fixed) for s in first
    ]
    say("zurück")
    assert open_plans(conn) == [now_at]  # only once
    say(f"zeig {now_at}")
    say(f"verschiebe {content(conn, now_at).steps[0].id} auf 9.2.")
    late = open_plans(conn)
    assert "ist wieder am" not in say("zurück", delay=memory.UNDO_SECONDS + 1) and open_plans(conn) == late


INVENTED = "An welchem Tag wollt ihr feiern? Vorgeschlagen ist Samstag, der 13. März, nach den Ferien."
REAL = ("Bis wann sollen die Gäste zusagen?", "An welchem Tag kommt Oma?")


def invents(*asked: str, title: str, **more: Any) -> dict[str, Any]:
    """Claude does not know the day, plans for 13 March and asks for it."""
    steps = (step(text="Kuchen backen", tag="2027-03-12"), step(text="Am 13. März den Tisch decken", tag="2027-03-13"))
    why = "Samstag, der 13. März passt gut."
    asks = [question(text) for text in (INVENTED, *asked)]
    return answer(*steps, titel=title, anlass="Feier", zieltag="2027-03-13", fragen=asks, warum_jetzt=why, **more)


def test_nobody_is_asked_for_a_day_that_moss_knows(conn: sqlite3.Connection, fake: Fake) -> None:
    say = Chat(conn)
    for me, name in ((M1, "Kindergeburtstag"), (M2, "Geburtstagsfeier")):
        fake.answers = [invents(*REAL, title=f"{name} am 13.3."), invents("Wo?", title=name)]
        said = say(f"plane {name} am 6.2.", me=me)
        assert "6.2." not in fake.text and "06.02." not in fake.text  # Claude is not told the day, as before
        [number] = open_plans(conn, me)
        assert (
            "13. März" not in said
            and "13.3." not in said
            and "wollt ihr feiern" not in said
            and said.startswith("Ein Schritt passte nicht hinein.")
        ), said
        assert content(conn, number, me).questions == REAL
        [baked] = content(conn, number, me).steps
        assert baked.due_on == date(2027, 2, 5)  # meant to be before the feast, so the day before it
        say(f"antwort {number}: Es kommen acht Kinder", me=me)
        assert "wollt ihr feiern" not in say("fertig", me=me)
        [number] = open_plans(conn, me)
        assert content(conn, number, me).questions == (*REAL, "Wo?")
        say(f"ja {number}", me=me)  # and what is added to a plan that runs
        plates = [step(text="Teller zählen", tag="2027-03-12")]
        fake.answers = [invents("Wer hilft?", title=name) | {"schritte": plates}]
        say(f"antwort {number}: Es kommen neun Kinder", me=me)
        said = say("fertig", me=me)
        assert (
            "Dazu käme noch:" in said and "Wer hilft?" in said and "13. März" not in said and "wollt ihr" not in said
        ), said
        say(f"nein {open_plans(conn, me)[0]}", me=me)
        # Sunday
        fake.answers = [invents("Wo?", title=name)]
        made = thinking.think_pick(conn, DOOR, Event(IDA + timedelta(days=1 if me == M1 else 2), None, name), (), NOW)
        assert content(conn, made.number).questions == ("Wo?",) and (made.why_now, made.dropped_questions) == ("", 0)
        set_status(conn, made.number or 0, "rejected")


def test_a_question_for_a_day_stays_if_moss_does_not_know_it(conn: sqlite3.Connection, fake: Fake) -> None:
    say = Chat(conn)
    for me, name in ((M1, "Kindergeburtstag"), (M2, "Geburtstagsfeier")):
        fake.answers = [invents(title=name)]  # nobody has said a day, so that of Claude is the day of the plan
        assert INVENTED in say(f"plane {name}", me=me)
        say(f"nein {open_plans(conn, me)[0]}", me=me)
    fake.answers = [invents(title="Mikas Geburtstag")]  # Claude knew the day and asks all the same
    made = thinking.think_pick(conn, DOOR, Event(date(2027, 11, 4), None, "Mikas Geburtstag"), (), NOW)
    assert fake.sent[-1].birthday == "04.11." and content(conn, made.number).questions == (INVENTED,)


@pytest.mark.parametrize(
    ("asked", "left"),
    [
        (INVENTED, ""),
        ("Wann feiert ihr Mikas Geburtstag?", ""),
        ("Wann soll gefeiert werden?", ""),
        ("Passt euch Samstag, der 13. März?", ""),
        ("Welcher Termin passt euch? Ich schlage den 20. März vor.", ""),
        ("An welchem Tag feiert ihr? Zum Beispiel am 20. März. Und wo?", "Und wo?"),
        ("An welchem Tag soll die Feier sein? Und wie viele Kinder kommen?", "Und wie viele Kinder kommen?"),
        *((text, text) for text in (*REAL, "Um wie viel Uhr geht es los?", "Bis wann steht das fest?")),
        *((text, text) for text in ("An welchem Tag und um wie viel Uhr feiert ihr?", "Ab wann wollt ihr feiern?")),
        *((text, text) for text in ("Nennt mir bitte die Zahl der Gäste.", "Gibt es Allergien unter den Gästen")),
    ],
)
def test_only_the_question_for_the_day_of_the_plan_goes(asked: str, left: str) -> None:
    feast = "Kindergeburtstag von Mika feiern"
    assert thinking._without_the_day(asked, date(2027, 3, 13), feast, TODAY) == left


ERRANDS = ("Einladungen für den Kindergeburtstag verschicken", "Raum für den Kindergeburtstag mieten")


def test_the_day_of_an_errand_is_not_that_of_the_feast(conn: sqlite3.Connection, fake: Fake) -> None:
    say, asks = Chat(conn), ("Wann ist die Feier?", "Wann ist der Kindergeburtstag?")
    for me, errand in zip((M1, M2), ERRANDS, strict=True):
        # on Sunday
        fake.answers = [invents(*asks, title="Kindergeburtstag")]
        made = thinking.think_pick(conn, DOOR, Event(IDA + timedelta(days=9), None, errand), (), NOW)
        assert set(asks) <= set(content(conn, made.number).questions)
        set_status(conn, made.number or 0, "rejected")
        # in an order, whatever Claude calls it
        fake.answers = [invents(*asks, title="Kindergeburtstag")]
        say(f"plane {errand} am 6.2.", me=me)
        said = say("alles", me=me)
        assert "06.02." not in fake.text and all(one in said for one in asks), said
        say(f"nein {open_plans(conn, me)[0]}", me=me)
        # in what is added to a proposal and to a plan that runs
        steps = (Step("Liste schreiben", date(2027, 2, 1), False, "open"),)
        for status in ("proposed", "active"):
            number = add(conn, plan(errand, occasion="Kindergeburtstag", target_on=IDA, steps=steps))
            set_status(conn, number, status)
            fake.answers = [invents(*asks, title="Kindergeburtstag")]
            found = thinking.refine(conn, DOOR, number, ["Es kommen acht Kinder"], (), asked_by=me, now=NOW).number
            assert "06.02." not in fake.text and set(asks) <= set(content(conn, found).questions), status


@pytest.mark.parametrize(
    ("title", "is_feast"),
    [
        *(
            (title, True)
            for title in ("Kindergeburtstag von Mika feiern", "Mikas 6. Geburtstag am Samstag, 6. Februar")
        ),
        *((title, True) for title in ("Geburtstagsfeier für Oma Erna am 6.2. um 15 Uhr", "Party")),
        *((title, False) for title in (*ERRANDS, "Kuchen zu Mikas Geburtstag backen", "Geschenk zum Kindergeburtstag")),
        *((title, False) for title in ("Geburtstagskuchen", "Tag nach dem Geburtstag", "Mika", "")),
    ],
)
def test_the_plan_is_the_feast_only_if_its_title_says_nothing_else(title: str, is_feast: bool) -> None:
    assert thinking._is_the_feast(title, NAMES) is is_feast
