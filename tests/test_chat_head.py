"""Part W6-1, rows 1-1 to 1-14: `Kopf leeren`, thoughts, and their block in the weekly briefing.

Everything goes through `chat.respond` or a whole round of `notify`. Today is Friday, 15.01.2027; all names are made up.
"""

import logging
import sqlite3
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import TODAY, active, add, dump, person, plan, rhythm, step, stock
from test_chat_plans_think import HEALTHY, Chat, open_plans, started
from test_notify import Live
from thinking_store import Fake, answer, content, family_store, link, put_in_place, stored

from moss import chat, chat_head, chat_over, chat_plans, keep, memory, scheduler, store
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Fact

ASKS = "Soll ich das Neue festhalten? Antworte ja oder nein."
ALL_NEW = "Das ist alles neu für mich:"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, *script: Any, member: int = M1, delay: int = 0) -> str:
    """With a door to Claude that is open: a request the test does not expect fails it (row 1-10)."""
    claude = ScriptedClaude(*script)
    now = NOW_DT + timedelta(seconds=delay)
    engine = make_engine(claude, wall_start=now).engine
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), now, engine=engine)
    assert claude.reads == 0
    return out.text


def thought(conn: sqlite3.Connection, text: str = "Turnbeutel", *, member: int = M1, shared: bool = False) -> int:
    done = keep.carry_out(conn, member, memory.Gathered("thoughts", (text,)), NOW)
    if shared:
        assert keep.share_thought(conn, member, done.numbers[0])
    return done.numbers[0]


def texts(w: World, member: int = M1) -> list[str]:
    return [one.text for one in keep.thoughts(w.conn, member)]


def lone_step(w: World, text: str, due: date, title: str = "Laternenfest", **more: Any) -> int:
    """The number of the only step of an active plan."""
    number = active(w.conn, plan(title, target_on=date(2027, 3, 1), steps=(step(text, due_on=due),)), **more)
    found = memory.entry(w.conn, M1, number)
    assert found is not None and isinstance(found.content, memory.Plan) and found.content.steps[0].id is not None
    return found.content.steps[0].id


# ---- 1-1, 1-5: a list and its yes --------------------------------------------------------------------------------


def test_1_1_commas_and_lines_separate_and_empty_points_fall_away(w: World) -> None:
    reply = say(w, "Kopf-leeren: Turnbeutel,, 1,5 Liter Milch;\n- [ ] Geschenk für Ben.\n , turnbeutel")
    assert reply == f"{ALL_NEW} „Turnbeutel“, „1,5 Liter Milch“, „Geschenk für Ben“.\n{ASKS}"
    assert say(w, "ja") == (
        "Festgehalten: 1 „Turnbeutel“, 2 „1,5 Liter Milch“, 3 „Geschenk für Ben“. Nur du siehst sie. "
        "Sonntags stehen höchstens 5 Gedanken im Wochenbriefing, alle zeigt: zeig Gedanken. "
        "Teilen: gemeinsam 1. Planen: plane 1 am Freitag."
    )
    assert texts(w) == ["Turnbeutel", "1,5 Liter Milch", "Geschenk für Ben"] and texts(w, M2) == []


def test_1_1_one_point_alone_without_a_colon(w: World) -> None:
    assert say(w, "Bitte kopf leeren Turnbeutel") == f"{ALL_NEW} „Turnbeutel“.\n{ASKS}"
    assert say(w, "ja").startswith("Festgehalten: 1 „Turnbeutel“. Nur du siehst das. ")


def test_1_1_without_a_point_moss_says_how(w: World) -> None:
    assert say(w, "Kopf leer") == say(w, "Kopf leeren: …") == say(w, "Kopf leeren bitte") == chat_head.HOW_TEXT
    say_unknown(w, "Kopf leer gefegt")


def test_1_1_a_list_that_nearly_begins_right_does_not_go_to_claude(w: World) -> None:
    for start in ("Guten Morgen! Kopf leeren", "🧠 Kopf leeren", "Kopf leere", "Kopf bitte leeren", "Kopf ausleeren"):
        assert say(w, f"{start}: Turnbeutel, Geschenk") == chat_head.HOW_TEXT
    say_unknown(w, "Ich will den Kopf leeren und dann ins Kino")
    say_unknown(w, "Ich muss den Kopf leeren um 18:30 Uhr")


def test_1_1_a_numbered_list_loses_its_numbers(w: World) -> None:
    assert say(w, "Kopf leeren:\n1. Milch\n2. Brot\n3. Mai Fest").startswith(
        f"{ALL_NEW} „Milch“, „Brot“, „3. Mai Fest“."
    )
    assert say(w, "Kopf leeren: 1. Klasse anmelden").splitlines()[1].startswith(f"{ALL_NEW} „1. Klasse anmelden“.")


@pytest.mark.parametrize("then", ["nein", "Turnen fällt aus"])
def test_1_5_without_a_yes_nothing_is_stored_or_logged(w: World, then: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    before = dump(w.conn)
    say(w, "Kopf leeren: Quastenflosser")
    if then == "nein":
        assert say(w, then) == "Davon ist nichts festgehalten."
    else:
        say_unknown(w, then)
    assert [line for line in dump(w.conn) if "Quastenflosser" in line] == [] == texts(w)
    assert len(dump(w.conn)) == len(before) and "Quastenflosser" not in caplog.text


def say_unknown(w: World, text: str) -> str:
    """A sentence that goes on to Claude as today."""
    claude = ScriptedClaude(Reading("unklar", None, None))
    engine = make_engine(claude, wall_start=NOW_DT).engine
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT, engine=engine)
    assert claude.reads == 1
    return out.text


def say_plain(w: World, text: str) -> str:
    """Without any access to Claude."""
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT)
    return out.text


# ---- 1-2, 1-3, 1-4, 1-12: what is there already ------------------------------------------------------------------


def test_1_2_every_source_is_found_and_other_words_are_new(w: World) -> None:
    lantern = lone_step(w, "Laterne basteln", date(2027, 2, 5))
    [fest] = [e.id for e in memory.entries(w.conn, M1, "plan", "active")]
    offered = add(w.conn, plan("Sommerfest", target_on=date(2027, 7, 3), steps=(step("Grill leihen"),)))
    active(w.conn, stock(amount=3300))
    active(w.conn, rhythm("Papiertonne"))
    active(w.conn, Fact("circumstance", "Der Turnbeutel bleibt in der Schule"))
    active(w.conn, person("Oma Erna", nicknames=(), role="relative", born_on=None))
    store.allow_calendar(w.conn, 1, "shared", None)
    [calendar] = store.calendars(w.conn)
    store.replace_appointments(w.conn, calendar, [("2027-01-20", None, "15:30", "Zahnarzt")], NOW)
    scheduler.add_reminder(w.conn, M1, "Paket abholen", datetime(2027, 1, 18, 9, 0, tzinfo=scheduler.TZ))
    note = thought(w.conn, "Fotobuch")
    reply = say(
        w,
        "Kopf leeren: Laterne, Laternenfest, Grill leihen, Katzenfutter, Papiertonne, Turnbeutel, der Zahnarzt, "
        "Paket, Fotobuch, Sportzeug, Oma, Geschenk für Ben",
    )
    assert reply.splitlines() == [
        "Acht davon habe ich schon:",
        f"{lantern} „Laterne basteln“ („Laternenfest“), bis Fr 05.02., offen",
        f"{fest} „Laternenfest“, Mo 01.03.",
        "„Katzenfutter“ reicht noch etwa 22 Tage",
        "„Papiertonne“, regelmäßig, das nächste Mal Mi 20.01.",
        "Notiert: „Der Turnbeutel bleibt in der Schule“",
        "Termin „Zahnarzt“, Mi 20.01. 15:30",
        "Erinnerung „Paket abholen“, Mo 18.01. um 09:00 Uhr",
        f"{note} „Fotobuch“, schon als Gedanke da",
        # a proposal can still be refused, so the point is kept
        f"Neu für mich: „Grill leihen“ (ähnlich: {offered} „Sommerfest“, Sa 03.07., noch nicht bestätigt), "
        "„Sportzeug“, „Oma“, „Geschenk für Ben“.",
        ASKS,
    ]


STEPS = ("Zaun reparieren", "Kita-Zettel abgeben", "Geschenk für Oma", "Kuchen backen", "Jacke bezahlen", "Kapitel 3")
DATES = [
    ("2027-01-20", None, "15:30", "Zahnarzt"),
    ("2027-01-18", None, "10:00", "Mika Zahnarzt"),
    ("2027-02-02", None, None, "Klassenfahrt"),
    ("2027-01-18", None, "16:00", "Turnen"),
    ("2027-01-23", None, None, "Feier bei Oma"),
]


def much(w: World) -> None:
    active(w.conn, plan("Sommerfest", target_on=date(2027, 3, 1), steps=tuple(step(text) for text in STEPS)))
    active(w.conn, Fact("circumstance", "Ben mag keine Nüsse"))
    active(w.conn, stock(amount=3300))
    store.allow_calendar(w.conn, 1, "shared", None)
    [calendar] = store.calendars(w.conn)
    store.replace_appointments(w.conn, calendar, DATES, NOW)
    paid = scheduler.add_reminder(w.conn, M1, "Miete", datetime(2027, 1, 14, 9, 0, tzinfo=scheduler.TZ))
    w.conn.execute("UPDATE reminder SET done_at = due_at, outcome = 'sent' WHERE id = ?", (paid,))


def test_1_2_in_doubt_a_point_is_new(w: World) -> None:
    much(w)
    new = (
        "Mika abholen, Klassenfahrt bezahlen, Zahnarzt bezahlen, Zahnarzt morgen, Zahnarzt am Freitag, Zahnarzt um 8, "
        "kein Turnen am Montag, Zaun streichen, Eier, Nüsse, Geschenk für Ben, Sommerfest bezahlen, Kapitel 4, "
        "Jacke nicht bezahlen, Katzenfutter bestellen, Turnbeutel, Klassenfahrt am 3.2., "
        "Zahnarzt am 20.1. um 8, Miete"
    )
    reply = say(w, f"Kopf leeren: {new}")
    assert reply.startswith(ALL_NEW) and all(f"„{point}“" in reply for point in new.split(", "))
    assert "„Zahnarzt morgen“ (ähnlich: Termin „Zahnarzt“, Mi 20.01. 15:30), " in reply and "„Eier“, " in reply


def test_1_2_the_same_words_are_known(w: World) -> None:
    much(w)
    reply = say(
        w,
        "Kopf leeren: den Zaun reparieren, Zahnarzt am 20.1., Turnen am Montag, Klassenfahrt, kita-zettel, "
        "Kuchen backen, Geschenk für die Oma, Katzenfutter, sommerfest, Kapitel 3",
    )
    assert reply.startswith("Das habe ich schon:") and "für mich" not in reply


def test_the_day_of_a_point_is_read_once(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    much(w)
    read, cut_day = list[str](), chat_plans._cut_day
    monkeypatch.setattr(chat_plans, "_cut_day", lambda text, now: read.append(text) or cut_day(text, now))
    points = [f"P{n} " + "am Montag um " * 14 + "x" for n in range(10, 30)]  # as long as a message can be
    assert say(w, f"Kopf leeren: {', '.join(points)}").endswith(ASKS)
    assert read == points


@pytest.mark.parametrize("point", ["Rezept morgen um 8", "heute noch Bank", "Müll um acht", "Oma nächste Woche"])
def test_1_4_moss_says_that_a_thought_with_a_time_reminds_nobody(w: World, point: str) -> None:
    lone_step(w, "Laterne basteln", date(2027, 2, 5))
    lines = say(w, f"Kopf leeren: Laterne, {point}").splitlines()
    assert chat_head.NO_REMINDER_TEXT in lines and chat_head.NOTHING_DUE_TEXT not in lines
    lines = say(w, "Kopf leeren: Laterne, Rezept").splitlines()
    assert chat_head.NO_REMINDER_TEXT not in lines and chat_head.NOTHING_DUE_TEXT in lines


def test_1_2_what_sleeps_comes_with_the_command_that_wakes_it(w: World) -> None:
    n = thought(w.conn)
    [far] = keep.offer_points(w.conn, [("Schule finden?", None)], NOW)
    for sunday in (3, 10):
        keep.told(w.conn, M1, [n], date(2027, 1, sunday))
    message = "Kopf leeren: Turnbeutel, Schule finden"
    assert f"{n} „Turnbeutel“, schon als Gedanke da" in say(w, message)
    keep.told(w.conn, M1, [n], TODAY)
    assert say(w, message).splitlines()[1:3] == [
        f"{n} „Turnbeutel“, losgelassen, wieder aufnehmen: behalte {n}",
        f"{far} „Schule finden?“, noch nicht festgehalten, festhalten: behalte {far}",
    ]
    assert say(w, "zeig Gedanken").splitlines() == [
        f"{n} „Turnbeutel“, nur für dich, losgelassen",
        f"{far} „Schule finden?“, noch nicht festgehalten",
    ]
    assert say(w, "zeig Gedanken", member=M2) == f"{far} „Schule finden?“, noch nicht festgehalten"
    say(w, f"behalte {n}")
    assert f"{n} „Turnbeutel“, schon als Gedanke da" in say(w, message)


def test_1_2_the_two_nearest_hits_and_at_most_ten_lines(w: World) -> None:
    for n in (3, 1, 2):
        lone_step(w, "Kuchen backen", date(2027, 2, n), f"Fest {n}")
    lines = say(w, "Kopf leeren: Kuchen").splitlines()
    assert lines[0] == "Das habe ich schon:" and ["Mo 01.02." in lines[1], "Di 02.02." in lines[2]] == [True, True]
    assert lines[3:] == [chat_head.NOTHING_DUE_TEXT]
    names = [f"Wort{letter}" for letter in "abcdefghijkl"]
    for name in names:
        thought(w.conn, name)
    lines = say(w, f"Kopf leeren: {', '.join(names)}").splitlines()
    assert len(lines) == 13 and lines[11] == "und 2 weitere"


@pytest.mark.parametrize("kind", ["plan", "thought", "calendar"])
def test_1_3_what_only_the_other_parent_sees_is_new(w: World, kind: str) -> None:
    message = "Kopf leeren: Fahrrad für Jonas"
    before = say(w, message, member=M2)
    say(w, "nein", member=M2)
    if kind == "plan":
        lone_step(w, "Fahrrad für Jonas", TODAY, private=True)
    elif kind == "thought":
        thought(w.conn, "Fahrrad für Jonas")
    else:
        store.allow_calendar(w.conn, 1, "anna", M1)
        [calendar] = store.calendars(w.conn)
        store.replace_appointments(w.conn, calendar, [("2027-01-15", None, None, "Fahrrad für Jonas")], NOW)
    assert say(w, message, member=M2) == before == f"{ALL_NEW} „Fahrrad für Jonas“.\n{ASKS}"
    assert say(w, message).startswith("Das habe ich schon:")  # and the one who has it is told


def test_1_4_due_until_tomorrow_counts_only_what_was_found(w: World) -> None:
    today = lone_step(w, "Laterne basteln", TODAY)
    tomorrow = lone_step(w, "Zettel abgeben", TODAY + timedelta(days=1))
    lone_step(w, "Kerzen kaufen", TODAY + timedelta(days=2))
    lone_step(w, "Müll rausbringen", TODAY)  # nobody has asked for it
    reply = say(w, "Kopf leeren: Laterne, Zettel, Kerzen")
    assert reply.splitlines()[-1] == f"Bis morgen fällig: {today}, {tomorrow}."


def test_1_12_with_everything_known_moss_asks_nothing_and_never_says_done(w: World) -> None:
    lone_step(w, "Laterne basteln", date(2027, 2, 5))
    reply = say(w, "Kopf leeren: Laterne")
    assert reply.startswith("Das habe ich schon:\n") and ASKS not in reply
    assert "erledigt" not in reply.lower()


# ---- 1-10b, 1-13: limits, and other questions that are open ------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "reply"),
    [
        (
            ", ".join(f"P{n}" for n in range(21)),
            "Das ist mir zu viel auf einmal, höchstens 20 Punkte. Schick erst die eine Hälfte, antworte mit ja, dann "
            "die andere.",
        ),
        ("Brot, Lauf 🏃\u200d♀️", chat_head.SIGN_TEXT.format(text="„Lauf 🏃♀️“")),
        ("a" * 201, f"Ein Punkt ist zu lang, höchstens 200 Zeichen: „{'a' * 39}…“"),
    ],
)
def test_1_10b_too_much_is_refused_here(w: World, message: str, reply: str) -> None:
    before = dump(w.conn)
    assert say(w, f"Kopf leeren: {message}") == reply
    assert dump(w.conn) == before


def test_1_10b_just_enough(w: World) -> None:
    points = [*(f"P{n}" for n in range(19)), "a" * 200]
    assert say(w, f"Kopf leeren: {', '.join(points)}").endswith(ASKS)
    say(w, "ja")
    assert texts(w) == points


def test_1_13_in_the_middle_of_the_first_questions(w: World) -> None:
    say(w, "Fragen")
    before = [e.id for e in memory.entries(w.conn, M1, "fact", "proposed")]
    assert say(w, "Kopf leeren: Turnbeutel").endswith(ASKS)
    assert [e.id for e in memory.entries(w.conn, M1, "fact", "proposed")] == before
    # the last question of moss was the one for the yes, so this is no answer to the one for a name
    assert "das bist du" not in say(w, "Paula")
    assert [e.id for e in memory.entries(w.conn, M1, "fact", "proposed")] == before and texts(w) == []


# ---- the commands for a thought ----------------------------------------------------------------------------------


def test_the_commands_for_a_thought(w: World) -> None:
    n = thought(w.conn)
    assert say(w, f"zeig {n}") == (
        f"{n} „Turnbeutel“ (Gedanke), nur für dich.\n"
        f"Aufheben: behalte {n}. Teilen: gemeinsam {n}. Planen: plane {n} am … Weg damit: Vergiss {n}."
    )
    assert say(w, f"gemeinsam {n}") == f"Geteilt: {n} „Turnbeutel“. Das lest ihr jetzt beide."
    assert texts(w, M2) == ["Turnbeutel"]
    assert say(w, f"gemeinsam {n}") == f"{n} „Turnbeutel“ könnt ihr schon beide lesen."
    assert say(w, f"gemeinsam {n} 99") == say(w, "gemeinsam 98 99").replace("98", str(n))  # not only a part of it
    say(w, "Fragen")
    say(w, f"streiche {n}")
    assert "das bist du" not in say(w, "Paula")  # the last question was the one about the thought
    assert say(w, f"streiche {n}").endswith("Antworte ja oder nein.") and texts(w) == ["Turnbeutel"]
    assert say(w, "ja") == "Vergessen: „Turnbeutel“." and texts(w) == []


def test_a_number_that_only_counts_something_is_no_thought(w: World) -> None:
    assert thought(w.conn) == 1
    assert say_plain(w, "behalte 1 Stück Kuchen").endswith(chat_over.KEEP_TEXT)
    say(w, "nein")
    assert say_plain(w, "plane 1 Woche Ostsee am 3.7.").startswith(chat_plans.BY_MYSELF)
    for tail in (
        "nächste Woche",
        "mit Oma",
        "für Samstag",
        "gestern",
        "Ende Mai",
        "bald",
        "am Wochenende",
        "nächstes Mal",
    ):
        assert say(w, f"plane 1 {tail}") == chat_head.WHICH_DAY_TEXT.format(n=1)
    assert texts(w) == ["Turnbeutel"] and keep.thoughts(w.conn, M1)[0].month is None


def test_1_14_a_thought_and_a_step_together_change_nothing(w: World) -> None:
    due = lone_step(w, "Laterne basteln", TODAY)
    n = thought(w.conn)
    before = dump(w.conn)
    assert say(w, f"erledigt {n} {due}") == (
        f"{n} ist ein Gedanke, kein Schritt. Schreib es getrennt: erledigt {due}, Vergiss {n}."
    )
    assert dump(w.conn) == before


@pytest.mark.parametrize(
    "command", ["erledigt {n}", "zeig {n}", "gemeinsam {n}", "plane {n} am Montag", "streiche {n}"]
)
def test_1_14_the_private_thought_of_the_other_is_a_number_that_does_not_exist(w: World, command: str) -> None:
    n = thought(w.conn)
    reply = say(w, command.format(n=n), member=M2)
    assert reply == say(w, command.format(n=99), member=M2).replace("99", str(n)) and "Turnbeutel" not in reply
    assert texts(w) == ["Turnbeutel"]


@pytest.mark.parametrize(
    ("typed", "said", "month"),
    [
        ("behalte {n}", "im nächsten Wochenbriefing", None),
        ("behalte {n} bis Februar", "im Februar", date(2027, 2, 1)),
        ("behalte {n} bis Januar", "im Januar 2028", date(2028, 1, 1)),  # this one has begun
    ],
)
def test_1_8_keep_a_thought_until_a_month(w: World, typed: str, said: str, month: date | None) -> None:
    n = thought(w.conn)
    assert say(w, typed.format(n=n)) == f"Gut, ich spreche es {said} wieder an."
    assert keep.thoughts(w.conn, M1)[0].month == month


def test_1_8_a_point_of_the_far_view_brings_its_month(w: World) -> None:
    school, holiday = keep.offer_points(w.conn, [("Schule?", date(2027, 3, 1)), ("Ferien?", None)], NOW)
    assert say(w, f"behalte {school}", member=M2) == "Gut, ich spreche es im März wieder an."
    assert say(w, f"behalte {holiday} bis Mai") == "Gut, ich spreche es im Mai wieder an."
    assert say(w, f"behalte {holiday} bis Freitag") == chat_head.WHICH_MONTH_TEXT.format(n=holiday)
    kept = [(one.state, one.month) for one in keep.thoughts(w.conn, M1)]
    assert kept == [("kept", date(2027, 3, 1)), ("kept", date(2027, 5, 1))]


# ---- 1-9, 1-11: a thought becomes a plan -------------------------------------------------------------------------


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    chat_plans._states.clear()
    for c in family_store(tmp_path):
        link(c, "Erika Muster", "Jonas Muster")
        yield c
    chat_plans._states.clear()


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


def test_1_9_the_proposal_stands_and_the_thought_goes(conn: sqlite3.Connection, claude: Fake) -> None:
    n, chat_ = thought(conn, "Theater"), Chat(conn)
    assert chat_(f"plane {n}") == chat_head.WHICH_DAY_TEXT.format(n=n)
    assert chat_(f"plane {n} am Freitag") == (  # today is one
        f"Meinst du heute oder in einer Woche? Schreib: plane {n} am 15.01. oder plane {n} am 22.01."
    )
    assert claude.sent == [] and len(keep.thoughts(conn, M1)) == 1
    claude.answers.append(answer())
    reply = chat_(f"plane {n} am 20.2.")
    [number] = open_plans(conn)
    assert reply.startswith(f"Vorschlag {number}, nur für dich: „Theater“") and len(claude.sent) == 1
    assert stored(conn, number, M1).private and content(conn, number, M1).target_on == date(2027, 2, 20)
    assert reply.endswith(chat_head.BECOMES_TEXT.format(n=n)) and len(keep.thoughts(conn, M1)) == 1
    assert open_plans(conn, M2) == [] and chat_head.weekly(conn, M1, date(2027, 1, 17), NOW) is not None
    chat_(f"ja {number}")
    assert chat_head.weekly(conn, M1, date(2027, 1, 17), NOW) is None
    assert chat_("zeig Gedanken") == chat_head.NO_THOUGHTS_TEXT and memory.marker(conn, f"thought-{number}") is None


def test_1_9_what_is_missing_in_the_plan_stays_as_a_thought(conn: sqlite3.Connection, claude: Fake) -> None:
    n, chat_ = thought(conn, "Theater mit Oma, aber nicht am Montag"), Chat(conn)
    claude.answers.append(answer())
    assert chat_(f"plane {n} am 20.2.").endswith(chat_head.NOT_ALL_TEXT.format(n=n))
    [number] = open_plans(conn)
    memory.set_marker(conn, f"thought-{number}", str(n))  # as if the words had been in it when it was made
    chat_(f"ja {number}")
    assert len(keep.thoughts(conn, M1)) == 1 and str(n) in chat_("zeig Gedanken")


@pytest.mark.parametrize("end", ["nein", "Vergiss", "lapsed", "thought"])
def test_1_9_the_link_ends_with_the_proposal_or_the_thought(conn: sqlite3.Connection, claude: Fake, end: str) -> None:
    n, chat_ = thought(conn, "Theater", shared=True), Chat(conn)
    claude.answers.append("net")
    chat_(f"plane {n} am 20.2.")
    [number] = open_plans(conn)
    assert memory.marker(conn, f"thought-{number}") == str(n)
    if end == "nein":
        chat_(f"nein {number}")
    elif end == "Vergiss":
        assert memory.forget(conn, M1, entry_id=number)
    elif end == "lapsed":
        conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW - 8 * 86400, number))
    else:
        assert keep.thought_became_plan(conn, M1, n)  # gone, as after `Vergiss 57`
        chat_("zeig Gedanken")
        assert memory.marker(conn, f"thought-{number}") is None
        chat_(f"ja {number}")
        assert stored(conn, number).status == "active"
    chat_("zeig Gedanken")
    assert memory.marker(conn, f"thought-{number}") is None and len(keep.thoughts(conn, M1)) == (end != "thought")


def test_1_9_own_steps_come_along_and_the_other_parent_learns_nothing(conn: sqlite3.Connection, claude: Fake) -> None:
    n, chat_ = thought(conn, "Theater: Karten kaufen"), Chat(conn)
    claude.answers.append("net")
    chat_(f"plane {n} am 20.2.")
    [number] = open_plans(conn)
    assert "Karten kaufen" in [one.text for one in content(conn, number, M1).steps]
    [one] = keep.carry_out(conn, M1, memory.Gathered("thoughts", ("Zoo",)), NOW).numbers
    claude.answers.append("net")
    chat_(f"plane {one} am 20.2.")
    before, unknown = dump(conn), chat_("zeig 99", me=M2)
    link = memory.marker(conn, f"thought-{open_plans(conn)[-1]}")
    assert chat_("zeig Gedanken", me=M2) == chat_head.NO_THOUGHTS_TEXT
    assert chat_(f"zeig {one}", me=M2) == unknown.replace("99", str(one))
    assert dump(conn) == before and link == str(one)  # a message of the other one changes none of it


def test_1_9_nothing_was_planned_so_the_thought_stays(conn: sqlite3.Connection, claude: Fake) -> None:
    n = thought(conn, ("Theater " * 20).strip())  # too long for a title, and Claude does not answer
    claude.answers.append("net")
    assert "als Titel zu lang" in Chat(conn)(f"plane {n} am 20.2.")
    assert open_plans(conn) == [] and len(keep.thoughts(conn, M1)) == 1


@pytest.mark.parametrize("is_gift", [True, False])
def test_1_9b_a_shared_thought_stays_if_the_proposal_is_private(
    conn: sqlite3.Connection, claude: Fake, is_gift: bool
) -> None:
    n = thought(conn, "Geschenk für Erika" if is_gift else "Theater", member=M2, shared=True)
    claude.answers.append("net")
    reply = Chat(conn)(f"plane {n} am 20.2.", me=M2)
    [number] = open_plans(conn, M2)
    assert stored(conn, number, M2).private is is_gift
    assert reply.endswith(chat_head.STAYS_TEXT.format(n=n)) is is_gift
    chat_ = Chat(conn)
    chat_(f"ja {number}", me=M2)
    chat_("zeig Gedanken", me=M2 if is_gift else M1)
    for parent in (M1, M2):
        assert len(keep.thoughts(conn, parent)) == is_gift


def test_1_9b_a_thought_that_was_shared_after_its_private_proposal_stays(
    conn: sqlite3.Connection, claude: Fake
) -> None:
    n, chat_ = thought(conn, "Theater"), Chat(conn)
    claude.answers.append("net")
    chat_(f"plane {n} am 20.2.")
    [number] = open_plans(conn)
    chat_(f"gemeinsam {n}")
    chat_(f"ja {number}")
    assert stored(conn, number, M1).private and stored(conn, number, M1).status == "active"
    for parent in (M1, M2):
        assert "„Theater“" in chat_("zeig Gedanken", me=parent)


@pytest.mark.parametrize("far", [False, True])
def test_a_yes_does_not_forget_what_the_other_parent_has_kept_meanwhile(w: World, far: bool) -> None:
    [n] = keep.offer_points(w.conn, [("Turnbeutel", None)], NOW) if far else [thought(w.conn, shared=True)]
    say(w, f"Vergiss {n}")
    say(w, f"behalte {n}" if far else f"behalte {n} bis Mai", member=M2)
    reply = say(w, "ja")
    assert reply.startswith("Nichts vergessen.\nNicht angefasst") and str(n) in reply
    assert texts(w) == texts(w, M2) == ["Turnbeutel"]
    say(w, f"Vergiss {n}")
    assert say(w, "ja") == "Vergessen: „Turnbeutel“." and texts(w) == []


def test_1_11_health_is_noted_and_never_leaves(conn: sqlite3.Connection, claude: Fake) -> None:
    chat_ = Chat(conn)
    chat_(f"Kopf leeren: {HEALTHY}")
    chat_("ja")
    [one] = keep.thoughts(conn, M1)
    assert one.text == HEALTHY
    chat_(f"plane {one.number} am 20.2.")
    assert claude.sent == [] and [stored(conn, n, M1).health for n in open_plans(conn)] == [True]


def test_1_13_in_the_middle_of_the_talk_about_a_proposal(conn: sqlite3.Connection, claude: Fake) -> None:
    chat_ = Chat(conn)
    started(chat_, claude)
    before = chat_plans.noted(M1)
    assert chat_("Kopf leeren: Turnbeutel").endswith(ASKS)
    chat_("lieber nicht")
    assert chat_plans.noted(M1) == before and len(claude.sent) == 1 and keep.thoughts(conn, M1) == ()


# ---- 1-6, 1-7, 1-8: the weekly briefing --------------------------------------------------------------------------


@pytest.fixture
def live(w: World) -> Live:
    return Live(w)


SUNDAYS = ("01-17 18:00", "01-24 18:00", "01-31 18:00", "02-07 18:00")
GONE = f"Losgelassen: „Turnbeutel“. {chat_head.LET_GO_ONE}"


def blocks(live: Live, member: int = M1) -> list[str]:
    """What each weekly briefing of this parent says about the thought."""
    found = [text for who, _, text in live.sent if who == member and text.startswith(("Eure Woche", "Nachgeholt"))]
    return ["\n".join(line for line in text.splitlines() if "Turnbeutel" in line) for text in found]


def test_1_6_two_briefings_then_let_go_once_then_silent(live: Live) -> None:
    n = thought(live.w.conn)
    [point] = keep.offer_points(live.w.conn, [("Turnbeutel?", None)], NOW)  # of the far view, nobody has kept it
    live.go(*SUNDAYS, "02-14 18:00")
    far = f"{point} „Turnbeutel?“"  # once in its own block, where the thoughts wait for a week; never among them
    assert blocks(live) == [far, *[f"{n} „Turnbeutel“, nur für dich"] * 2, GONE, ""]
    assert blocks(live, M2) == [far, *[""] * 4]
    assert not any("Gedanken" in text for who, _, text in live.sent if who == M2)
    assert len(keep.thoughts(live.w.conn, M1)) == 2  # only silent
    assert "Es steht nichts an" not in live.sent[0][2]


def test_1_6_a_briefing_that_did_not_get_out_does_not_count(live: Live) -> None:
    n = thought(live.w.conn)

    def fails(member: int, text: str) -> None:
        raise OSError

    live.before = fails
    live.go("01-17 18:00")
    assert keep.thoughts(live.w.conn, M1)[0].told == 0
    live.before = lambda member, text: None
    live.go(*SUNDAYS[1:])
    assert blocks(live) == [f"{n} „Turnbeutel“, nur für dich"] * 2 + [GONE]


def test_1_7_a_shared_thought_counts_for_each_parent(live: Live) -> None:
    n = thought(live.w.conn)
    live.go(SUNDAYS[0])
    assert keep.share_thought(live.w.conn, M1, n)
    live.go(*SUNDAYS[1:])
    assert blocks(live) == [f"{n} „Turnbeutel“, nur für dich", f"{n} „Turnbeutel“", GONE, ""]
    assert blocks(live, M2) == ["", *[f"{n} „Turnbeutel“, vom anderen Elternteil"] * 2, GONE]


def test_1_8_silent_until_the_month_begins(live: Live) -> None:
    n = thought(live.w.conn)
    live.go(SUNDAYS[0])
    assert say(live.w, f"behalte {n} bis Februar", delay=3 * 86400).endswith("im Februar wieder an.")
    live.go(*SUNDAYS[1:], "02-14 18:00", "02-21 18:00")
    line = f"{n} „Turnbeutel“, nur für dich"
    assert blocks(live) == [line, "", "", line, line, GONE]


def test_1_8_over_the_turn_of_the_year(w: World) -> None:
    n = thought(w.conn)
    november = datetime.combine(date(2027, 11, 10), time(9), scheduler.TZ)
    say(w, f"behalte {n} bis Februar", delay=int((november - NOW_DT).total_seconds()))
    told = [chat_head.weekly(w.conn, M1, day, NOW) is not None for day in (date(2027, 12, 5), date(2028, 2, 1))]
    assert told == [False, False]  # Tuesday, 1 February: still the briefing of 30 January
    assert chat_head.weekly(w.conn, M1, date(2028, 2, 6), NOW) is not None


def test_the_block_has_at_most_seven_lines_and_lets_nobody_go_unnamed(live: Live) -> None:
    for n in range(4):
        thought(live.w.conn, f"Altes {n} " + "x" * 60)
    live.go(*SUNDAYS[:2])
    for n in range(7):
        thought(live.w.conn, f"Neues {n} " + "y" * 185)
    live.go(SUNDAYS[2])
    text = next(text for who, _, text in reversed(live.sent) if who == M1)
    block = next(part for part in text.split("\n\n") if part.startswith("Gedanken.")).splitlines()
    assert len(block) == 7 and block[5] == "und 3 weitere" and max(map(len, block)) < 200
    assert block[6].startswith("Losgelassen: „Altes 0 x") and block[6].endswith(chat_head.LET_GO_MORE)
    told = {one.text[:7]: one.told for one in keep.thoughts(live.w.conn, M1)}
    assert [told[f"Altes {n}"] for n in range(4)] == [3, 3, 2, 2]  # the other two are named a week later
    assert [told[f"Neues {n}"] for n in range(7)] == [1, 1, 1, 1, 0, 0, 0]
