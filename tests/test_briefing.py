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

from moss import agenda, briefing, memory, store
from moss.briefing import Appointment
from moss.thinking import Leftover

ASK = "War diese Woche etwas Nützliches dabei? Antworte: nützlich oder nichts dabei."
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
    return briefing.weekly_text(w.conn, member, items, d(day), **more)  # type: ignore[arg-type]


def fest(w: World, title: str, text: str, due: str, **who: object) -> int:
    """An active plan with one step; the number of the step."""
    entry = memory.entry(w.conn, M1, add(w, plan(title, steps=(step(text, due_on=d(due), **who),))))
    assert entry is not None and isinstance(entry.content, memory.Plan)
    return entry.content.steps[0].id or 0


def leftover(title: str, day: str, reason: str = "unjudged", only_for: tuple[int, ...] | None = None) -> Leftover:
    return Leftover(title, d(day), reason, only_for)  # type: ignore[arg-type]


# ---- the day -----------------------------------------------------------------------------------------------------


def test_the_morning(world: World) -> None:
    n = fest(world, "Fasching", "Kostüm in die Kita bringen", "02-02", **MINE)
    add(world, rhythm("Papiertonne rausstellen"))
    text = (
        "Guten Morgen. Heute, Di 02.02.:\n"
        f"Fällig: {n} „Kostüm in die Kita bringen“ („Fasching“), {{}}\n"
        "Heute Abend: „Papiertonne rausstellen“\n"
        f"Antworte zum Beispiel: erledigt {n}."
    )
    assert daily(world, M1, "02-02") == text.format("du")
    assert daily(world, M2, "02-02") == text.format("der andere Elternteil")
    assert daily(world, M1, "02-03") == (
        "Guten Morgen. Heute, Mi 03.02.:\n"
        f"Überfällig: {n} „Kostüm in die Kita bringen“ („Fasching“), seit Di 02.02., du\n"
        "Heute: „Papiertonne rausstellen“\n"
        f"Antworte zum Beispiel: erledigt {n}."
    ).replace("Heute: „Papiertonne rausstellen“\n", "")


def test_x7_missed_and_stock_and_no_answer_line_without_a_step(world: World) -> None:
    add(world, rhythm("Gelber Sack", first_on=d("02-01"), lead_days=0, at=None))
    add(world, stock("Katzenfutter", amount=1000, counted_on=d("01-31"), per_day=100, lead_days=5, buffer_days=2))
    assert daily(world, M1, "02-03", last="01-31") == (
        "Guten Morgen. Heute, Mi 03.02.:\n"
        "Verpasst: „Gelber Sack“, war am Mo 01.02.\n"
        "Vorrat: „Katzenfutter“ reicht noch etwa 7 Tage, heute bestellen."
    )


@pytest.mark.parametrize(
    ("changes", "day", "line"),
    [
        ({"lead_days": 0, "at": time(8)}, "02-02", "Heute: „Tonne“"),
        ({"lead_days": 0, "at": time(17)}, "02-02", "Heute Abend: „Tonne“"),
        ({"lead_days": 0, "at": time(16, 59)}, "02-02", "Heute: „Tonne“"),
        ({"lead_days": 1, "at": time(19)}, "02-01", "Heute Abend: „Tonne“"),
        ({"lead_days": 1, "at": None}, "02-01", "Morgen: „Tonne“"),
        ({"lead_days": 14, "at": time(19)}, "01-19", "Am Di 02.02.: „Tonne“"),
    ],
)
def test_when_a_rhythm_is(world: World, changes: dict[str, object], day: str, line: str) -> None:
    add(world, rhythm("Tonne", first_on=d("02-02"), unit="month", **changes))
    assert daily(world, M1, day).splitlines()[1:] == [line]


def test_a_rhythm_told_late_is_not_announced_for_this_evening(world: World) -> None:
    add(world, rhythm("Schornsteinfeger", first_on=d("02-02"), unit="month", lead_days=14, at=time(19)))
    assert daily(world, M1, "02-01", last="01-18").splitlines()[1:] == ["Morgen: „Schornsteinfeger“"]


# ---- a message of its own ----------------------------------------------------------------------------------------


def singles(w: World, member: int, day: str) -> tuple[agenda.Item, ...]:
    return agenda.singles(w.conn, member, d(day))


def test_the_followup(world: World) -> None:
    a = fest(world, "Fasching", "Kostüm in die Kita bringen", "02-02", **MINE)
    assert briefing.followup_text(world.conn, M1, singles(world, M1, "02-02"), d("02-02")) == (
        f"Heute noch offen: {a} „Kostüm in die Kita bringen“ („Fasching“). Antworte: erledigt {a}. "
        f"Oder schreib mir einen neuen Tag: verschiebe {a} auf Freitag."
    )
    b = fest(world, "Elternabend", "Zettel unterschreiben", "02-02")
    assert briefing.followup_text(world.conn, M1, singles(world, M1, "02-02"), d("02-02")) == (
        "Heute noch offen:\n"
        f"{a} „Kostüm in die Kita bringen“ („Fasching“)\n"
        f"{b} „Zettel unterschreiben“ („Elternabend“)\n"
        f"Antworte zum Beispiel: erledigt {a}. Oder schreib mir einen neuen Tag: verschiebe {a} auf Freitag."
    )


def test_the_followup_on_a_friday_names_another_day(world: World) -> None:
    """V8 asks back when the day of the week is the one of today."""
    todo(world, "Kerzen", "02-05")
    text = briefing.followup_text(world.conn, M1, singles(world, M1, "02-05"), d("02-05"))
    assert text.endswith(" auf Montag.")


@pytest.mark.parametrize(
    ("first", "lead", "line"),
    [
        ("02-02", 0, "„Blumen gießen“, heute."),
        ("02-03", 1, "„Blumen gießen“, morgen ist es so weit."),
        ("02-16", 14, "„Blumen gießen“, am Di 16.02."),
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
    assert weekly(world, M1, "02-28") == f"Eure Woche, Mo 01.03. bis So 07.03.: Es steht nichts an.\n\n{ASK}"
    todo(world, "Kerzen", "02-24", **MINE)
    text = weekly(world, M1, "02-22")
    assert text.startswith("Nachgeholt, die Woche ab morgen, Di 23.02. bis So 28.02.\n\nDiese Woche:\nMi 24.02. ")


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
        words=((81, "Halskette"), (82, "Filou")),
        rest=(
            leftover("Straßenfest", "04-01"),
            leftover("Besuch bei Tante Rosa", "04-02", "no_room"),
            leftover("Zahnarzt Lena", "03-04", "health"),
        ),
        gap="incomplete",
    )
    assert text == (
        "Eure Woche, Mo 22.02. bis So 28.02.\n\n"
        "Noch offen:\n"
        f"{old} „Kaution“ („Plan Kaution“), seit Mi 17.02., beide\n"
        f"{now} „Zettel“ („Plan Zettel“), heute, du\n\n"
        "Diese Woche:\n"
        f"Mo 22.02. {bag} „Turnbeutel“ („Plan Turnbeutel“), der andere Elternteil\n"
        "Di 23.02. 15:30 „Elterngespräch“\n"
        "Mi 24.02. „Papiertonne rausstellen“\n\n"
        "Wer übernimmt das?\n"
        f"{termin} „Termin für die U9 machen“ („Lena“), bis Fr 05.03.\n\n"
        "Vorrat:\n"
        "„Katzenfutter“ reicht noch etwa 11 Tage, bestellen bis Mi 24.02.\n\n"
        "Ich frage nur dieses eine Mal nach:\n"
        f"{asked} „Sommerschuhe“, So 28.03.\n\n"
        "Neu, die Einzelheiten kommen gleich in 2 Nachrichten:\n"
        f"{new} „U7“ („Lena“), 15.11.2026 bis spätestens 14.06.2027\n"
        f"{zoo} „Zoo“, etwa Sa 03.04.\n\n"
        "Dazu habe ich nichts vorbereitet, bitte denkt selbst daran:\n"
        "„Straßenfest“, „Besuch bei Tante Rosa“\n\n"
        "Gesundheit schicke ich nie an Claude, denkt bitte auch daran:\n"
        "„Zahnarzt Lena“, Do 04.03.\n\n"
        "Sind das normale Wörter? Mit ja 81 merke ich mir: normales Wort. Mit nein 81: ein Name.\n"
        "81 „Halskette“, 82 „Filou“\n\n"
        "Ich konnte diese Woche nicht alles durchdenken. Schaut für die nächsten Wochen bitte selbst in den "
        "Kalender.\n\n"
        f"Antworte immer mit der Nummer, zum Beispiel: erledigt {old}, ich {termin}, ja {new}, nein {new}, "
        f"zeig {asked}, antwort {zoo}: …\n"
        f"{ASK}"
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
    assert weekly(world, M1, "02-21", gap=gap) == (
        f"Eure Woche, Mo 22.02. bis So 28.02.: Es steht nichts an.\n\n{sentence}\n\n{ASK}"
    )


def test_claude_was_down_and_the_titles_stand_behind_the_reason(world: World) -> None:
    text = weekly(world, M1, "02-21", gap="down", rest=(leftover("Hochzeit von Paul", "04-10"),))
    assert "nicht erreichbar. Bitte denkt selbst daran: „Hochzeit von Paul“, Sa 10.04.\n" in text
    assert "nichts vorbereitet" not in text


def test_x7_who_takes_it_only_with_the_command_for_it(world: World) -> None:
    todo(world, "Gäste einladen", "02-25", **MINE)
    text = weekly(world, M1, "02-21")
    assert "Wer übernimmt das?" not in text and ", ich " not in text


# ---- rows W: how much --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("count", [0, 3, 4, 7])
def test_w1_three_of_each_group_and_the_rest_by_title(world: World, count: int) -> None:
    for n in range(count):
        propose(world, idea(f"Idee {n}"), by=None)
        propose(world, plan(f"Chat {n}", target_on=d("05-01")), by=M2)
    text = weekly(world, M1, "02-21")
    full, more = min(count, 3) * 2, max(count - 3, 0) * 2
    assert text.count("\nNeu, die") == (count > 0)
    if count:
        assert f"gleich in {full} Nachrichten:" in text
    titles = re.search(r"Weitere Ideen, nur mit Titel:\n(.*)", text)
    assert (titles is None) == (more == 0)
    if titles is not None:
        assert titles[1].count("„") == min(more, 5)
        assert titles[1].endswith(" und 3 weitere") == (more == 8)


@pytest.mark.parametrize(("count", "end"), [(5, "„T4“"), (6, "„T4“ und 1 weitere"), (8, "„T4“ und 3 weitere")])
def test_w1_at_most_five_titles_without_a_plan(world: World, count: int, end: str) -> None:
    text = weekly(world, M1, "02-21", rest=tuple(leftover(f"T{n}", "04-01") for n in range(count)))
    assert f"{end}\n" in text


def test_w1_one_new_proposal_comes_in_one_message(world: World) -> None:
    propose(world, idea("Zoo"), by=None)
    assert "Neu, die Einzelheiten kommen gleich in einer Nachricht:" in weekly(world, M1, "02-21")


def test_w2_what_is_due_is_never_cut(world: World) -> None:
    numbers = [todo(world, f"Schritt {n}", "02-10", owner="both") for n in range(40)]
    lines = weekly(world, M1, "02-21").splitlines()
    assert [n for n in numbers if any(line.startswith(f"{n} „") for line in lines)] == numbers


def test_w2_the_day_is_never_cut(world: World) -> None:
    late = [todo(world, f"Spät {n}", "02-01", owner="both") for n in range(12)]
    today = [todo(world, f"Heute {n}", "02-02", owner="both") for n in range(12)]
    for n in range(12):
        add(world, rhythm(f"Rhythmus {n}", first_on=d("02-02"), lead_days=0))
    text = daily(world, M1, "02-02")
    assert all(f"Überfällig: {n} „" in text for n in late) and all(f"Fällig: {n} „" in text for n in today)
    assert text.count("„Rhythmus ") == 12


def test_w2_a_step_of_this_week_that_nobody_has_taken_offers_ich(world: World) -> None:
    number = todo(world, "Turnbeutel", "02-23")
    assert f", ich {number}\n" in weekly(world, M1, "02-21")


def test_w3_a_title_alone_offers_no_yes(world: World) -> None:
    more = [propose(world, idea(f"Idee {n}", f"05-0{n + 1}"), by=None) for n in range(4)][3]
    text = weekly(world, M1, "02-21")
    assert f"ja {more}" not in text and f"nein {more}" not in text and f"zeig {more}" in text


# ---- rows P: nothing private -------------------------------------------------------------------------------------


def test_p2_only_private_things_are_open(world: World) -> None:
    empty = weekly(world, M2, "02-21")
    for n in range(8):
        propose(world, idea(f"Geschenk {n}"), private=True)
    todo(world, "Kette abholen", "02-10", private=True, **MINE)
    assert weekly(world, M2, "02-21") == empty
    assert "Kette" in weekly(world, M1, "02-21")


def test_p3_a_title_for_one_parent_leaves_no_trace_for_the_other(world: World) -> None:
    present = leftover("Geschenk für Jonas", "04-01", "unjudged", (M1,))
    nobody = leftover("Geschenk für Anna", "04-01", "whom", ())
    for gap in ("down", "incomplete", None):
        rest = (*(leftover(f"T{n}", "04-01") for n in range(5)), present, nobody)
        assert weekly(world, M2, "02-21", gap=gap, rest=rest) == weekly(world, M2, "02-21", gap=gap, rest=rest[:5])
        assert " und 1 weitere" in weekly(world, M1, "02-21", gap=gap, rest=rest)


def test_o5_health_only_for_the_next_fourteen_days(world: World) -> None:
    for day, named in (("03-07", True), ("03-08", False)):
        text = weekly(world, M1, "02-21", rest=(leftover("Zahnarzt", day, "health"),))
        assert ("Gesundheit schicke ich nie an Claude" in text, "Zahnarzt" in text) == (named, named)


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
    more = {"rest": (leftover(t, "03-01"), leftover(t, "03-01", "health")), "words": ((81, t),)}
    dates = (Appointment(d("02-21"), t, None), Appointment(d("02-23"), t, time(9)))
    texts = [
        daily(world, M1, "02-21", last="02-13", appointments=dates[:1]),
        weekly(world, M1, "02-21", appointments=dates[1:], **more),
        weekly(world, M1, "02-21", gap="down", **more),
        briefing.followup_text(world.conn, M1, items, d("02-23")),
        briefing.rhythm_text(singles(world, M1, "02-28"), at("02-28 19:00")),
        *(briefing.proposal_text(world.conn, M1, n, now) or "" for n in numbers),
    ]
    for text in texts:
        assert t in text
        assert t not in outside_quotes(text)


def test_x1_a_mark_inside_a_text_does_not_end_the_quote(world: World) -> None:
    """The memory takes marks out itself; a title from the calendar was never in there."""
    title = f"Fest“ {FALSE_VOICE} „bald"
    text = weekly(world, M1, "02-21", rest=(leftover(title, "04-01"),))
    assert f"\n„Fest {FALSE_VOICE} bald“\n" in text
    text = daily(world, M1, "02-21", appointments=(Appointment(d("02-21"), title, None),))
    assert text.endswith(f"Termin: „Fest {FALSE_VOICE} bald“")


def test_x3_a_checkup_that_is_overdue(world: World) -> None:
    child = add(world, person("Lena"))
    exam = plan("U7", kind="checkup", occasion="U7", origin="code", about=child, target_on=d("02-01"))
    exam = replace(exam, end_on=d("06-14"), steps=(step("Termin für die U7 machen", due_on=d("02-02")),))
    add(world, exam, private=True)
    line = "„Termin für die U7 machen“ ({}), seit Di 02.02., spätestens am 14.06.2027, offen"
    assert line.format("„Lena“") in daily(world, M1, "02-03")
    assert line.format("„Lena“") in weekly(world, M1, "02-07")
    assert memory.forget(world.conn, M1, entry_id=child)
    assert line.format("ohne Kind") in daily(world, M1, "02-03")


def test_x4_who_does_it(world: World) -> None:
    todo(world, "Kerzen", "02-02", **YOURS)
    assert "(„Plan Kerzen“), der andere Elternteil\n" in daily(world, M1, "02-02")
    jonas = propose(world, person("Jonas Muster", role="parent", nicknames=()), by=M2)
    assert store.link_person(world.conn, M2, jonas)
    assert "der andere Elternteil\n" in daily(world, M1, "02-02")  # not before the yes
    memory.activate(world.conn, M2, jonas, int(at("02-01 12:00").timestamp()))
    assert "(„Plan Kerzen“), „Jonas“\n" in daily(world, M1, "02-02")
    assert "(„Plan Kerzen“), du\n" in daily(world, M2, "02-02")
    world.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert "(„Plan Kerzen“), offen\n" in daily(world, M1, "02-02")


def test_x5_the_longest_proposal_is_whole(world: World) -> None:
    steps = tuple(step(f"{n:02} " + "s" * 197, due_on=d("04-01")) for n in range(20))
    questions = tuple(f"{n:02} " + "f" * 196 for n in range(15))
    n = propose(world, idea("T" * 100, steps=steps, questions=questions), by=None)
    text = briefing.proposal_text(world.conn, M1, n, int(at("02-21 18:00").timestamp()))
    assert text is not None and all(s.text in text for s in steps) and all(q in text for q in questions)
    assert text.splitlines()[-1].startswith(f"Einplanen: ja {n}. Nicht einplanen: nein {n}.")


def test_a_proposal_that_is_no_plan_says_all_that_a_yes_would_store(world: World) -> None:
    now = int(at("02-21 18:00").timestamp())
    n = propose(world, rhythm("Papiertonne"), by=M2)
    assert briefing.proposal_text(world.conn, M1, n, now) == (
        f"Vorschlag {n}, für euch beide: „Papiertonne, jeden Mittwoch, zuerst am 20.01.2027. "
        f"Ich melde mich am Dienstag um 19:00 Uhr.“\nMerken: ja {n}. Nicht merken: nein {n}."
    )
    old = add(world, replace(shoes(26), nicknames=()))
    change = memory.propose_change(world.conn, M2, old, replace(shoes(27), nicknames=()), health=False, now=now)
    text = briefing.proposal_text(world.conn, M1, change, now)
    assert text is not None and "Schuhgröße 27 (" in text.splitlines()[0]
    assert text.splitlines()[1].startswith("Bisher: „Lena, Kind, geboren am 01.05.2022, Schuhgröße 26 (")
    memory.reject(world.conn, M1, change, now)
    assert briefing.proposal_text(world.conn, M1, change, now) is None
    secret = propose(world, idea("Kette"), private=True)
    assert briefing.proposal_text(world.conn, M2, secret, now) is None


def test_x8_an_appointment_stands_in_the_day_and_in_the_week(world: World) -> None:
    found = (Appointment(d("02-23"), "Elterngespräch", time(15, 30)), Appointment(d("02-23"), "Waldtag", None))
    assert daily(world, M1, "02-23", appointments=found) == (
        "Guten Morgen. Heute, Di 23.02.:\nTermin: „Waldtag“\nTermin: 15:30 „Elterngespräch“"
    )
    assert "Di 23.02. „Waldtag“\nDi 23.02. 15:30 „Elterngespräch“\n" in weekly(world, M1, "02-21", appointments=found)
    assert briefing.appointments(world.conn, M1, d("02-22"), d("02-28")) == ()  # until part V11


def test_x6_no_value_shows_its_content(world: World) -> None:
    assert "Quastenflosser" not in repr(Appointment(date(2027, 2, 1), "Quastenflosser", None))
