"""Part V10, task 2: the texts of the briefings. Rows X, W1 to W3, P2, P3, P5; every expected text is written by hand.

2027: 2 February is a Tuesday, 7, 14 and 21 February are Sundays.
"""

import ast
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, time
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from memory_world import person, plan, rhythm, shoes, step, stock
from test_agenda import MINE, YOURS, add, at, chat_shown, d, idea, propose, todo

from moss import agenda, briefing, chat_plans, memory, store
from moss.briefing import Appointment
from moss.thinking import Connection, Leftover

OFF = "Neue Ideen fehlen, Claude ist nicht eingeschaltet."


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


def daily(w: World, member: int, day: str, last: str | None = None, **more: tuple[Appointment, ...]) -> str:
    items = agenda.daily(w.conn, member, d(day), last_daily=None if last is None else d(last))
    return briefing.daily_text(w.conn, member, items, d(day), **more)


def weekly(w: World, member: int, day: str, **more: object) -> str:
    items = agenda.weekly(w.conn, member, d(day), shown=chat_shown(w), asked={})
    items = briefing.named(items, sum(item.block in ("new", "again") for item in items), d(day))
    return briefing.weekly_text(w.conn, member, items, d(day), **more).text  # type: ignore[arg-type]


def fest(w: World, title: str, text: str, due: str, **who: object) -> int:
    """An active plan with one step; the number of the step."""
    entry = memory.entry(w.conn, M1, add(w, plan(title, steps=(step(text, due_on=d(due), **who),))))
    assert entry is not None and isinstance(entry.content, memory.Plan)
    return entry.content.steps[0].id or 0


def leftover(title: str, day: str, reason: str = "unjudged", only_for: tuple[int, ...] | None = None) -> Leftover:
    return Leftover(title, d(day), reason, only_for)  # type: ignore[arg-type]


def calendar(w: World, *rows: tuple[str, str, str | None]) -> None:
    """In the calendar of both: title, day, time."""
    w.conn.execute(
        "INSERT OR IGNORE INTO calendar (id, source_id, read_at, days_ahead) VALUES (1, 'c', 1802000000, 99)"
    )
    for title, day, clock in rows:
        w.conn.execute(
            "INSERT INTO appointment (calendar_id, day, at, title) VALUES (1, ?, ?, ?)",
            (d(day).isoformat(), clock, title),
        )


# ---- the day -----------------------------------------------------------------------------------------------------


def test_the_morning(world: World) -> None:
    n = fest(world, "Fasching", "Kostüm in die Kita bringen", "02-02", **MINE)
    add(world, rhythm("Papiertonne rausstellen"))
    text = (
        "Guten Morgen. Heute ist Dienstag, 02.02.\n\n"
        f"Heute dran\n• Kostüm in die Kita bringen, Fasching, {{}} ({n})\n\n"
        "Außerdem\n• Heute Abend: Papiertonne rausstellen\n\n"
        f"Zum Beispiel: erledigt {n}"
    )
    assert daily(world, M1, "02-02") == text.format("du")
    assert daily(world, M2, "02-02") == text.format("der andere Elternteil")
    assert daily(world, M1, "02-03") == (
        "Guten Morgen. Heute ist Mittwoch, 03.02.\n\n"
        f"Noch offen\n• Kostüm in die Kita bringen, Fasching, seit Di 02.02., du ({n})\n\n"
        f"Zum Beispiel: erledigt {n}"
    )


def test_how_to_tick_off_a_step_is_said_once_and_not_if_the_evening_says_it(world: World) -> None:
    n = fest(world, "Fasching", "Kostüm in die Kita bringen", "02-02", **MINE)
    how = f"\nZum Beispiel: erledigt {n}"
    assert [daily(world, M1, day).endswith(how) for day in ("02-02", "02-03", "02-04")] == [True, True, False]
    items = agenda.daily(world.conn, M1, d("02-02"), last_daily=None)
    assert how not in briefing.daily_text(world.conn, M1, items, d("02-02"), evening={n})
    assert "Kostüm" in daily(world, M1, "02-04")  # the step itself stays


def test_x7_missed_and_stock_and_no_answer_line_without_a_step(world: World) -> None:
    add(world, rhythm("Gelber Sack", first_on=d("02-01"), lead_days=0, at=None))
    add(world, stock("Katzenfutter", amount=1000, counted_on=d("01-31"), per_day=100, lead_days=5, buffer_days=2))
    assert daily(world, M1, "02-03", last="01-31") == (
        "Guten Morgen. Heute ist Mittwoch, 03.02.\n\n"
        "Außerdem\n• Verpasst: Gelber Sack, war am Mo 01.02.\n\n"
        "Vorrat\n• Katzenfutter reicht noch etwa 7 Tage, heute bestellen"
    )


@pytest.mark.parametrize(
    ("changes", "day", "line"),
    [
        ({"lead_days": 0, "at": time(17)}, "02-02", "Heute Abend: Tonne"),
        ({"lead_days": 0, "at": time(16, 59)}, "02-02", "Heute: Tonne"),
        ({"lead_days": 14, "at": time(19)}, "01-19", "Am Di 02.02.: Tonne"),
    ],
)
def test_when_a_rhythm_is(world: World, changes: dict[str, object], day: str, line: str) -> None:
    add(world, rhythm("Tonne", first_on=d("02-02"), unit="month", **changes))
    assert daily(world, M1, day).splitlines()[1:] == ["", "Außerdem", f"• {line}"]


# ---- a message of its own ----------------------------------------------------------------------------------------


def singles(w: World, member: int, day: str) -> tuple[agenda.Item, ...]:
    return agenda.singles(w.conn, member, d(day))


def test_the_followup(world: World) -> None:
    a = fest(world, "Fasching", "Kostüm in die Kita bringen", "02-02", **MINE)
    assert briefing.followup_text(world.conn, M1, singles(world, M1, "02-02"), d("02-02")) == (
        f"Heute noch offen: Kostüm in die Kita bringen, Fasching ({a})\n"
        f"Schreib: erledigt {a}. Oder: verschiebe {a} auf Freitag"
    )
    b = fest(world, "Elternabend", "Zettel unterschreiben", "02-02")
    assert briefing.followup_text(world.conn, M1, singles(world, M1, "02-02"), d("02-02")) == (
        "Heute noch offen\n\n"
        f"• Kostüm in die Kita bringen, Fasching ({a})\n"
        f"• Zettel unterschreiben, Elternabend ({b})\n\n"
        f"Zum Beispiel: erledigt {a} oder verschiebe {a} auf Freitag"
    )


def test_the_followup_on_a_friday_names_another_day(world: World) -> None:
    """V8 asks back when the day of the week is the one of today."""
    todo(world, "Kerzen", "02-05")
    text = briefing.followup_text(world.conn, M1, singles(world, M1, "02-05"), d("02-05"))
    assert text.endswith(" auf Montag")


@pytest.mark.parametrize(
    ("first", "lead", "line"),
    [
        ("02-02", 0, "Blumen gießen, heute."),
        ("02-03", 1, "Blumen gießen, morgen ist es so weit."),
        ("02-16", 14, "Blumen gießen, am Di 16.02."),
    ],
)
def test_x7_a_rhythm_on_its_own(world: World, first: str, lead: int, line: str) -> None:
    add(world, rhythm("Blumen gießen", first_on=d(first), unit="month", lead_days=lead, at=time(19)))
    items = singles(world, M1, "02-02")
    assert briefing.rhythm_text(items, at("02-02 19:05")) == line
    late = briefing.rhythm_text(items, at("02-02 19:06"))
    assert late == line.removesuffix(".") + ("." if first == "02-16" else "") + " (verspätet, geplant 19:00)."


# ---- the week ----------------------------------------------------------------------------------------------------


def test_the_empty_week_and_the_one_caught_up(world: World) -> None:
    assert weekly(world, M1, "02-28") == "Eure Woche, 1. bis 7. März: Es steht nichts an."
    todo(world, "Kerzen", "02-24", **MINE)
    text = weekly(world, M1, "02-22")
    assert text.startswith("Nachgeholt, die Woche ab morgen, 23. bis 28. Februar\n\nMittwoch, 24.02.\n• ")


def test_the_week_with_every_block(world: World) -> None:
    lena = add(world, person("Lena"))
    old = todo(world, "Kaution", "02-17", owner="both")
    now = todo(world, "Zettel", "02-21", **MINE)
    bag = todo(world, "Turnbeutel", "02-22", **YOURS)
    add(world, rhythm("Papiertonne rausstellen", first_on=d("02-24")))
    exam = plan("U9", kind="checkup", occasion="U9", origin="code", about=lena, target_on=d("03-20"), end_on=d("04-20"))
    due = add(world, replace(exam, steps=(step("Termin für die U9 machen", due_on=d("03-05")),)))
    add(world, stock("Katzenfutter", amount=2400, counted_on=d("02-20"), per_day=200, lead_days=5, buffer_days=3))
    asked = propose(world, idea("Sommerschuhe", "03-28"), by=None)
    memory.set_marker(world.conn, f"shown-{M1}-{asked}", "2027-02-14")
    u7 = replace(exam, title="U7", occasion="U7", target_on=d("2026-11-15"), end_on=d("2027-06-14"))
    new = propose(world, u7, by=None)
    zoo = propose(world, idea("Zoo", "04-03", target_fixed=False, questions=("Kommen alle mit?",)), by=None)
    entry = memory.entry(world.conn, M1, due)
    assert entry is not None and isinstance(entry.content, memory.Plan)
    termin = entry.content.steps[0].id
    text = weekly(
        world,
        M1,
        "02-21",
        appointments=(Appointment(d("02-23"), "Elterngespräch", time(15, 30)),),
        rest=(
            leftover("Straßenfest", "03-01"),
            leftover("Besuch bei Tante Rosa", "04-02", "no_room"),
            leftover("Zahnarzt Lena", "03-04", "health"),
        ),
        gap="incomplete",
    )
    assert text == (
        "Eure Woche, 22. bis 28. Februar\n\n"
        "Noch offen\n"
        f"• Kaution, Plan Kaution, seit Mi 17.02., ihr beide ({old})\n"
        f"• Zettel, Plan Zettel, heute, du ({now})\n\n"
        f"Montag, 22.02.\n• Turnbeutel, Plan Turnbeutel, der andere Elternteil ({bag})\n\n"
        "Dienstag, 23.02.\n• 15:30 Elterngespräch\n\n"
        "Mittwoch, 24.02.\n• Papiertonne rausstellen\n\n"
        "Vorrat\n• Katzenfutter reicht noch etwa 11 Tage, bestellen bis Mi 24.02.\n\n"
        "Gesundheit, daran denkt bitte selbst\n• Do 04.03. Zahnarzt Lena\n\n"
        "Kommt bald, nichts vorbereitet\n• Mo 01.03. Straßenfest\n\n"
        "Das braucht euch noch\n"
        f"• Termin für die U9 machen, Lena, bis Fr 05.03. ({termin})\n"
        f"• Wer übernimmt {termin}? Zum Beispiel: ich {termin} oder der andere {termin}\n"
        f"• Vorschlag: U7, Lena, 15.11.2026 bis spätestens 14.06.2027 ({new})\n"
        f"• Vorschlag: Zoo, etwa Sa 03.04. ({zoo})\n"
        f"• Vorschlag: Sommerschuhe, So 28.03., ich frage zum letzten Mal ({asked})\n\n"
        "Ich konnte diese Woche nicht alles durchdenken. Schaut für die nächsten Wochen bitte selbst in den "
        "Kalender.\n\n"
        f"Zum Beispiel: erledigt {old} oder zeig {new}. Einplanen: ja {new}"
    )


@pytest.mark.parametrize(
    ("gap", "sentence"),
    [
        ("off", OFF),
        ("quota", "Neue Ideen fehlen diesmal, das Kontingent für Claude ist aufgebraucht."),
        ("down", "Neue Ideen fehlen diesmal, Claude war nicht erreichbar."),
        (
            "incomplete",
            "Ich konnte diese Woche nicht alles durchdenken. Schaut für die nächsten Wochen bitte selbst in den "
            "Kalender.",
        ),
    ],
)
def test_x7_each_reason_has_its_one_sentence(world: World, gap: str, sentence: str) -> None:
    assert weekly(world, M1, "02-21", gap=gap) == (f"Eure Woche, 22. bis 28. Februar: Es steht nichts an.\n{sentence}")


# ---- rows W: how much --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("count", [0, 4, 7])
def test_w1_three_of_each_group_and_the_rest_as_a_number(world: World, count: int) -> None:
    for n in range(count):
        propose(world, idea(f"Idee {n}"), by=None)
        propose(world, plan(f"Chat {n}", target_on=d("05-01")), by=M2)
    text = weekly(world, M1, "02-21")
    more = max(count - 3, 0) * 2
    assert len(re.findall(r"\n• Vorschlag: (?:Idee|Chat)", text)) == min(count, 3) * 2
    assert (f"• {more} weitere Vorschläge, alle zeigt: zeig" in text) == (more > 0)


def test_w1_what_is_without_a_plan_stands_once_near_or_later(world: World) -> None:
    """Up to the end of the week everything, then five within two weeks; the others are for another morning."""
    rest = tuple(leftover(f"T{n}", day) for n, day in enumerate(("02-24",) * 6 + ("03-04",) * 6 + ("04-01",) * 6))
    calendar(world, *((f"T{n}", "03-04", None) for n in range(6, 12)))
    week = weekly(world, M1, "02-21", rest=rest)
    later = briefing.later_text(world.conn, M1, rest, d("02-21"))
    assert [f". T{n}\n" in week for n in range(18)] == [n < 11 for n in range(18)]
    assert "Do 04.03. T10\n• und 1 weitere, alle zeigt: Was steht in den nächsten 2 Wochen an?" in week
    assert [f". T{n}\n" in f"{later}\n" for n in range(18)] == [
        n >= 12 for n in range(18)
    ]  # no command would show an idea
    calendar(world, *((f"T{n}", "04-01", None) for n in range(12, 18)))
    later = briefing.later_text(world.conn, M1, rest, d("02-21"))
    assert [f". T{n}\n" in f"{later}\n" for n in range(18)] == [11 <= n < 16 for n in range(18)]
    assert later.endswith("\n• und 2 weitere, alle zeigt: Was steht in den nächsten 6 Wochen an?")
    assert briefing.later_text(world.conn, M1, rest[:11], d("02-21")) == ""


def test_w2_what_is_due_is_never_left_out_in_silence(world: World) -> None:
    """The nearest first, then how many more there are and where: they are counted and all stand there."""
    numbers = [fest(world, "Fest", f"Schritt {n}", "02-10", owner="both", due_fixed=True) for n in range(40)]
    lines = weekly(world, M1, "02-21").splitlines()
    shown = [n for n in numbers if any(line.endswith(f"ihr beide ({n})") for line in lines)]
    assert shown == numbers[: len(shown)] and len(shown) >= briefing.LEAST_FIXED
    assert f"• und {40 - len(shown)} weitere, alle zeigt: Was ist überfällig?" in lines


def test_w2_the_day_is_never_cut(world: World) -> None:
    """Only what waits since a day that moss has guessed is counted."""
    guessed = [todo(world, f"Irgendwann {n}", "02-01", owner="both") for n in range(12)]
    late = [todo(world, f"Spät {n}", "02-01", owner="both", due_fixed=True) for n in range(12)]
    today = [todo(world, f"Heute {n}", "02-02", owner="both") for n in range(12)]
    for n in range(12):
        add(world, rhythm(f"Rhythmus {n}", first_on=d("02-02"), lead_days=0))
    text = daily(world, M1, "02-02")
    heads = [text.index(f"\n{head}\n") for head in ("Heute dran", "Überfällig", "Noch offen")]
    assert heads == sorted(heads)  # what is due today is not below a list that is cut
    assert all(f"({n})\n" in text for n in (*late, *today)) and text.count(": Rhythmus ") == 12
    shown = [n for n in guessed if f"({n})\n" in text]
    assert shown == guessed[: len(shown)] and len(shown) < 12
    assert f"\n• und {12 - len(shown)} weitere, alle zeigt: Was ist offen?\n" in text


def test_the_week_has_more_room_than_a_morning(world: World) -> None:
    for n in range(40):
        todo(world, f"Eine Kleinigkeit {n} erledigen", "02-24", owner="both")
    assert 1500 < len(weekly(world, M1, "02-21")) <= 1750
    assert 1300 < len(daily(world, M1, "02-25")) <= 1500


def test_w2_suggestions_go_before_deadlines(world: World) -> None:
    fixed = [todo(world, f"Frist {n}", "02-24", owner="both", due_fixed=True) for n in range(12)]
    for n in range(30):
        todo(world, f"Idee {n}", "02-23", owner="both")
    text = weekly(world, M1, "02-21")
    assert "weitere, alle zeigt: Was steht nächste Woche an?" in text and all(f"({n})\n" in text for n in fixed)


@pytest.mark.parametrize(
    ("text", "is_whole"),
    [
        ("Das Geld für den großen Ausflug bitte überweisen, spätestens am Freitag", True),
        ("Das Geld für den großen Ausflug bitte überweisen, es sind 15 Euro", True),
        ("Das Geld für den großen Ausflug bitte überweisen, es sind zwölf Euro", True),
        ("Das Geld für den großen Ausflug bitte überweisen, bis 12.03.", True),
        ("Das Geld für den großen Ausflug bitte überweisen, noch vor Ostern", True),
        ("Das Geld für den großen Ausflug bitte überweisen und die Liste abhaken", False),
        ("Am Freitag das Geld für den großen Ausflug bitte überweisen und abhaken", False),
    ],
)
def test_a_step_is_not_cut_where_it_counts(world: World, text: str, is_whole: bool) -> None:
    fest(world, "Fest", text, "02-23", owner="both")
    for shown in (weekly(world, M1, "02-21"), daily(world, M1, "02-23")):
        assert (f"• {text}, Fest" in shown) is is_whole and ("…, Fest" in shown) is not is_whole


def test_two_plans_never_look_the_same(world: World) -> None:
    same, other = "Kindergeburtstag feiern mit allen Freunden von ", "Sommerfest"
    for title in (f"{same}Mika", f"{same}Ben", other, other):
        fest(world, title, "Kuchen backen", "02-23", owner="both")
    for shown in (weekly(world, M1, "02-21"), daily(world, M1, "02-23")):
        titles = re.findall(r"• Kuchen backen, (.*?), ihr beide", shown)
        assert len({*titles}) == 4 and "…" not in "".join(titles), shown


def test_the_week_stands_in_the_order_of_its_days(world: World) -> None:
    steps = tuple(step(f"Schritt {day}", due_on=d(f"02-{day}"), owner="both") for day in (27, 23))
    add(world, plan("Fest", steps=steps))
    calendar(world, ("Zahnarzt Mika", "02-25", "08:15"), ("Zahnarzt Mika", "02-25", "09:00"))
    ill = (leftover("Zahnarzt Mika", "02-25", "health"),)
    text = weekly(world, M1, "02-21", rest=ill, appointments=(Appointment(d("02-25"), "Turnen"),))
    assert re.findall(r"^\w+tag, (\d\d)\.02\.", text, re.M) == ["23", "25", "27"]
    assert "daran denkt bitte selbst\n• Do 25.02., 08:15 und 09:00 Zahnarzt Mika\n" in f"{text}\n"


def test_health_of_the_week_stands_once_with_its_note(world: World) -> None:
    """The line below is for the week after, and for what the calendar of this parent does not list."""
    dates = (Appointment(d("02-25"), "Zahnarzt Mika", time(8, 15)), Appointment(d("02-25"), "Turnen"))
    rest = (
        leftover("Zahnarzt Mika", "02-25", "health"),
        leftover("Impfung Ben", "02-26", "health"),
        leftover("Kinderarzt Ben", "03-04", "health"),
        leftover("Turnen", "02-25", "health", (M2,)),
    )
    text = weekly(world, M1, "02-21", rest=rest, appointments=dates)
    assert text.count("Zahnarzt Mika") == 1
    day = "Donnerstag, 25.02.\n• 08:15 Zahnarzt Mika (Gesundheit, nichts vorbereitet)\n"
    assert f"{day}• Turnen\n" in text  # nobody else learns what only the other one may read
    assert "Gesundheit, daran denkt bitte selbst\n• Fr 26.02. Impfung Ben\n• Do 04.03. Kinderarzt Ben" in text
    for n in range(40):
        todo(world, f"Frist {n}", "02-22", owner="both", due_fixed=True)
    full = weekly(world, M1, "02-21", rest=rest, appointments=dates)
    assert "Zahnarzt Mika (Gesundheit" in full and "• Turnen" in full  # only deadlines are counted


def test_what_belongs_to_a_running_plan_is_not_called_unprepared(world: World) -> None:
    kinds = [("Flohmarkt", "03-04", "running"), ("Straßenfest", "03-04", "unjudged"), ("Ausflug", "04-01", "running")]
    rest = tuple(leftover(*one) for one in kinds)
    text = weekly(world, M1, "02-21", rest=rest)
    assert "Gehört wohl zu einem Plan, der schon läuft\n• Do 04.03. Flohmarkt\n" in f"{text}\n"
    assert "Kommt bald, nichts vorbereitet\n• Do 04.03. Straßenfest\n" in text and "Ausflug" not in text
    assert briefing.later_text(world.conn, M1, rest, d("02-21")) == ""
    many = tuple(leftover(f"T{n}", "03-04", "running") for n in range(6))
    assert "Do 04.03. T4\n• und 1 weitere, alle zeigt: Was steht in den nächsten 2 Wochen an?" in weekly(
        world, M1, "02-21", rest=many
    )
    assert "Kette" not in weekly(world, M1, "02-21", rest=(leftover("Kette", "03-04", "running", (M2,)),))


def test_the_week_names_a_plan_once(world: World) -> None:
    steps = tuple(step(f"Schritt {n}", due_on=d(f"02-2{n}"), owner="both") for n in (3, 5))
    add(world, plan("Fest", steps=steps))
    fest(world, "Basar", "Kuchen backen", "02-24", owner="both")
    found = re.findall(r"^• (.*), ihr beide", weekly(world, M1, "02-21"), re.M)
    assert found == ["Schritt 3, Fest", "Kuchen backen, Basar", "Schritt 5, Fest"]  # each day can be read alone
    for n in range(45):
        fest(world, f"Mehr {n}", f"Nummer {n}", "02-26", owner="both")
    assert weekly(world, M1, "02-21").count("Fest") == 1  # there is no room for it


def test_the_title_stands_behind_the_first_step_that_is_left(world: World) -> None:
    first, second = step("Karten", due_on=d("02-23")), step("Saal", due_on=d("02-25"), due_fixed=True)
    add(world, plan("Fest", steps=(first, second)))
    for n in range(70):
        fest(world, f"Mehr {n}", f"Nummer {n}", "02-22" if n < 5 else "02-26", due_fixed=n >= 5)
    text = weekly(world, M1, "02-21")
    assert "Karten" not in text and "\n• Saal, Fest (" in text


def test_of_many_free_steps_the_deadlines_are_asked_for_first(world: World) -> None:
    free = [todo(world, f"Ding {n}", "02-02", due_fixed=n > 6) for n in range(10)]
    text = daily(world, M1, "02-02")
    [asked] = re.findall(r"• Wer übernimmt (.*)\? Zum", text)
    named = [int(n) for n in re.findall(r"\d+", asked)]
    assert named == [*free[:3], *free[7:]] and "\n• Auch frei: 4 weitere, alle zeigt: Was ist offen?" in text


def test_the_morning_names_a_plan_once(world: World) -> None:
    steps = tuple(step(f"Schritt {n}", due_on=d("02-01"), owner="both") for n in range(3))
    add(world, plan("Fest", steps=steps))
    text = daily(world, M1, "02-02")
    assert text.count("Fest") == 1 and "\nNoch offen, Fest\n" in text
    assert len(re.findall(r"^• Schritt \d, seit Mo 01\.02\., ihr beide \(\d+\)$", text, re.M)) == 3


def test_w3_below_a_title_alone_the_look_at_it_stands_before_the_yes(world: World) -> None:
    n = propose(world, idea("Idee"), by=None)
    text = weekly(world, M1, "02-21")
    assert text.endswith(f"({n})\n\nZum Beispiel: zeig {n}. Einplanen: ja {n}") and f"nein {n}" not in text


# ---- rows P: nothing private -------------------------------------------------------------------------------------


def test_p2_only_private_things_are_open(world: World) -> None:
    empty = weekly(world, M2, "02-21")
    for n in range(8):
        propose(world, idea(f"Geschenk {n}"), private=True)
    todo(world, "Kette abholen", "02-10", private=True, **MINE)
    assert weekly(world, M2, "02-21") == empty
    assert "Kette" in weekly(world, M1, "02-21")


def test_p3_a_title_for_one_parent_leaves_no_trace_for_the_other(world: World) -> None:
    present = leftover("Geschenk für Jonas", "03-04", "unjudged", (M1,))
    nobody = leftover("Geschenk für Anna", "03-04", "whom", ())
    for gap in ("down", "incomplete", None):
        rest = (*(leftover(f"T{n}", "03-04") for n in range(4)), present, nobody)
        assert weekly(world, M2, "02-21", gap=gap, rest=rest) == weekly(world, M2, "02-21", gap=gap, rest=rest[:4])
        assert "Geschenk für Jonas" in weekly(world, M1, "02-21", gap=gap, rest=rest)


def test_o5_health_only_for_the_next_fourteen_days(world: World) -> None:
    for day, named in (("03-07", True), ("03-08", False)):
        text = weekly(world, M1, "02-21", rest=(leftover("Zahnarzt", day, "health"),))
        assert ("Gesundheit, daran denkt bitte selbst" in text, "Zahnarzt" in text) == (named, named)


def done_problems(source: str) -> list[int]:
    """Row P5: nobody is told who has done what or how much."""
    return [n.lineno for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and n.value == "done"]


def test_p5_the_texts_never_read_what_is_done() -> None:
    source = Path(briefing.__file__).read_text(encoding="utf-8")
    assert done_problems(source) == []
    assert done_problems(source + '\nX = memory.entries(c, 1, "plan", "done")\n') != []


# ---- rows X ------------------------------------------------------------------------------------------------------

FALSE_VOICE = "Antworte ja 99"


def outside_quotes(text: str) -> str:
    return re.sub("„[^„“]*“", "", text)


def test_x1_stored_text_never_speaks_as_moss(world: World) -> None:
    t = FALSE_VOICE
    child = add(world, person(t, nicknames=()))
    exam = plan(t, kind="checkup", occasion=t, origin="code", about=child, target_on=d("02-21"), end_on=d("03-20"))
    add(world, replace(exam, steps=(step(t, due_on=d("02-20")),)))
    add(
        world,
        plan(t, steps=(step(t, due_on=d("02-21"), **MINE), step(t, due_on=d("02-23")), step(t, due_on=d("03-01")))),
    )
    add(world, rhythm(t, first_on=d("02-21"), lead_days=0))
    add(world, stock(t, amount=0))
    numbers = [
        propose(world, content, by=by)
        for content in (
            idea(t, questions=(t,), note=t),
            exam,
            plan(t, target_on=d("05-01")),
            rhythm(t),
            stock(t),
            person(t, nicknames=(t,)),
        )
        for by in (None, M2)
    ]
    items = singles(world, M1, "02-23")
    now = int(at("02-21 18:00").timestamp())
    more = {"rest": (leftover(t, "03-01"), leftover(t, "03-01", "health"))}
    dates = (Appointment(d("02-21"), t, None), Appointment(d("02-23"), t, time(9)))
    texts = [
        daily(world, M1, "02-21", last="02-13", appointments=dates[:1]),
        weekly(world, M1, "02-21", appointments=dates[1:], **more),
        weekly(world, M1, "02-21", gap="down", **more),
        briefing.followup_text(world.conn, M1, items, d("02-23")),
        briefing.rhythm_text(singles(world, M1, "02-28"), at("02-28 19:00")),
        *(text for n in numbers if (text := chat_plans.plan_text(world.conn, M1, n, now)) is not None),
    ]
    for text in texts:
        assert t in text
        assert t not in outside_quotes(text)


def test_x1_a_mark_inside_a_text_does_not_end_the_quote(world: World) -> None:
    """The memory takes marks out itself; a title from the calendar was never in there."""
    title = f"Fest“ {FALSE_VOICE} „bald"
    text = weekly(world, M1, "02-21", rest=(leftover(title, "03-04"),))
    assert f"• Do 04.03. „Fest {FALSE_VOICE} bald“" in text
    text = daily(world, M1, "02-21", appointments=(Appointment(d("02-21"), title, None),))
    assert text.endswith(f"Termine\n• „Fest {FALSE_VOICE} bald“")


def test_x3_a_checkup_that_is_overdue(world: World) -> None:
    child = add(world, person("Lena"))
    exam = plan("U7", kind="checkup", occasion="U7", origin="code", about=child, target_on=d("02-01"))
    exam = replace(exam, end_on=d("06-14"), steps=(step("Termin für die U7 machen", due_on=d("02-02")),))
    add(world, exam, private=True)
    line = "Termin für die U7 machen, {}, seit Di 02.02., spätestens am 14.06.2027 ("
    assert line.format("Lena") in daily(world, M1, "02-03")
    assert line.format("Lena") in weekly(world, M1, "02-07")
    assert memory.forget(world.conn, M1, entry_id=child)
    assert line.format("ohne Kind") in daily(world, M1, "02-03")


def test_x4_who_does_it(world: World) -> None:
    todo(world, "Kerzen", "02-02", **YOURS)
    assert "Plan Kerzen, der andere Elternteil (" in daily(world, M1, "02-02")
    jonas = propose(world, person("Jonas Muster", role="parent", nicknames=()), by=M2)
    assert store.link_person(world.conn, M2, jonas)
    assert "der andere Elternteil (" in daily(world, M1, "02-02")  # not before the yes
    memory.activate(world.conn, M2, jonas, int(at("02-01 12:00").timestamp()))
    assert "Plan Kerzen, Jonas (" in daily(world, M1, "02-02")
    assert "Plan Kerzen, du (" in daily(world, M2, "02-02")
    world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    text = daily(world, M1, "02-02")  # nobody does it: the line names nobody, and the question stands once for all
    assert "• Kerzen, Plan Kerzen (2)\n" in text and "• Wer übernimmt 2? Zum Beispiel: ich 2" in text
    todo(world, "Lampions", "02-02")
    assert "• Wer übernimmt 2 und 5? Zum Beispiel: ich 2" in daily(world, M1, "02-02")


def test_x5_the_longest_proposal_is_whole(world: World) -> None:
    steps = tuple(step(f"{n:02} " + "s" * 197, due_on=d("04-01")) for n in range(20))
    questions = tuple(f"{n:02} " + "f" * 196 for n in range(15))
    n = propose(world, idea("T" * 100, steps=steps, questions=questions), by=None)
    text = chat_plans.plan_text(world.conn, M1, n, int(at("02-21 18:00").timestamp()))
    assert text is not None and all(s.text in text for s in steps) and all(q in text for q in questions)
    assert text.splitlines()[-1].startswith(f"Einplanen: ja {n}. Weglassen: nein {n}")


def test_a_proposal_that_is_no_plan_says_all_that_a_yes_would_store(world: World) -> None:
    now = int(at("02-18 18:00").timestamp())
    n = propose(world, rhythm("Papiertonne"), by=M2)
    old = add(world, replace(shoes(26), nicknames=()))
    change = memory.propose_change(world.conn, M2, old, replace(shoes(27), nicknames=()), health=False, now=now)
    lines = weekly(world, M1, "02-21").splitlines()
    place = lines.index("Das braucht euch noch")
    ask = "• Soll ich mir das merken? "
    assert lines[place + 1] == (
        f"{ask}„Papiertonne, jeden Mittwoch, zuerst am 20.01.2027. Ich melde mich am Dienstag um 19:00 Uhr.“ ({n})"
    )
    assert lines[place + 2].startswith("• Stimmt das? „Lena ist euer Kind, geboren am 01.05.2022, Schuhgröße 27 (")
    assert " Bisher: „Lena ist euer Kind, geboren am 01.05.2022, Schuhgröße 26 (" in lines[place + 2]
    assert lines[place + 2].endswith(f" ({change})") and lines[-1] == f"Zum Beispiel: ja {n}"


def test_x8_an_appointment_stands_in_the_day_and_in_the_week(world: World) -> None:
    found = (Appointment(d("02-23"), "Elterngespräch", time(15, 30)), Appointment(d("02-23"), "Waldtag", None))
    assert daily(world, M1, "02-23", appointments=found) == (
        "Guten Morgen. Heute ist Dienstag, 23.02.\n\nTermine\n• 15:30 Elterngespräch\n• Waldtag"
    )
    assert "Dienstag, 23.02.\n• 15:30 Elterngespräch\n• Waldtag" in weekly(world, M1, "02-21", appointments=found)


def test_x6_no_value_shows_its_content(world: World) -> None:
    assert "Quastenflosser" not in repr(Appointment(date(2027, 2, 1), "Quastenflosser", None))


def test_a_week_beyond_the_most_gets_shorter_step_by_step(world: World) -> None:
    """The titles of plans, the names of proposals, what comes later, deadlines down to three: only as far as needed."""
    for n in range(20):
        fest(
            world,
            f"Vorhaben Nummer {n}",
            f"Frist {n} für ein Formular",
            f"02-{22 + n % 7}",
            owner="both",
            due_fixed=True,
        )
    fest(world, "Alt", "Idee ohne Tag", "02-20", owner="both")
    late = [fest(world, f"Spät {n}", f"Abgabe {n}", "02-19", owner="both", due_fixed=True) for n in range(9)]
    propose(world, idea("Zirkus"))
    near = [(f"Bald {n} mit einem Namen", "03-04") for n in range(5)]
    calendar(world, *((title, day, None) for title, day in near))
    rest = (
        *(leftover(*one) for one in near),
        leftover("Nur eine Idee", "03-05"),
        leftover("Impfung", "03-03", "health"),
    )
    links = tuple(Connection(f"Zusammenhang {n}.", f"Wer {n}?") for n in range(3))

    def week(events: int) -> briefing.Week:
        items = agenda.weekly(world.conn, M1, d("02-21"), shown=chat_shown(world), asked={})
        dates = tuple(Appointment(d("02-24"), f"Termin {n} mit einem Namen") for n in range(events))
        items = briefing.named(items, 3, d("02-21"))
        return briefing.weekly_text(world.conn, M1, items, d("02-21"), appointments=dates, rest=rest, connections=links)

    seen = []
    for events in range(0, 120):
        found = week(events)
        text = found.text
        fixed = len(re.findall(r"• Frist \d+ für", text)), sum(f"ihr beide ({n})" in text for n in late)
        steps = (", Vorhaben" not in text, ": Zirkus, " not in text, "Bald 1" not in text, fixed == (3, 3))
        assert steps == tuple(sorted(steps, reverse=True)), text  # in this order
        assert text.count("• Termin ") == events and ". Impfung" in text and "Nur eine Idee" in text and min(fixed) >= 3
        assert bool(found.named) is (": Zirkus, " in text)
        assert found.for_later == (
            "Was diese Woche noch zusammenhängt: Zusammenhang 1. Zusammenhang 2." if steps[2] else ""
        )
        assert len(text) <= briefing.MOST or all(steps), text
        seen.append(sum(steps))
        if steps[1]:
            assert "\n• 1 Vorschlag, zu sehen mit: zeig" in text
        if steps[2]:
            assert "Zusammenhang 0. Wer 0?\n• und 2 weitere, dazu mehr in einem der nächsten Morgenbriefings" in text
            assert (
                "Fr 05.03. Nur eine Idee\n• und 5 weitere, alle zeigt: Was steht in den nächsten 2 Wochen an?" in text
            )
    assert {*seen} >= {0, 1, 4} and len(text) > briefing.MOST


def test_a_morning_beyond_the_most_keeps_three_of_each(world: World) -> None:
    for n in range(30):
        fest(world, f"Vorhaben Nummer {n}", f"Alte Frist {n} für ein Formular", "02-01", owner="both", due_fixed=True)
        fest(world, f"Vorhaben Zahl {n}", f"Neue Frist {n} für ein Formular", "02-02", owner="both", due_fixed=True)
    dates = tuple(Appointment(d("02-02"), f"Termin {n}") for n in range(180))
    few, many = (daily(world, M1, "02-02", appointments=dates[:n]) for n in (3, 180))
    assert briefing.MOST - 150 < len(few) <= briefing.MOST and few.count("• Termin ") == 3 and "Vorhaben" not in few
    assert (many.count(" Alte Frist "), many.count(" Neue Frist "), many.count("• Termin ")) == (3, 3, 180)
    assert many.index(" Neue Frist ") < many.index("\nÜberfällig\n")
    assert "\n• und 27 weitere, alle zeigt: Was ist überfällig?\n" in many
    assert "\n• und 27 weitere, alle zeigt: Was ist offen?\n" in many
