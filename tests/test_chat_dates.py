"""Part W8-2: what parents say of appointments and of being away in plain sentences, and two questions.

Today is Friday, 15 January 2027, 09:00. Every row has sentences that look alike and must change nothing: they go on to
the end of the way and are not understood there. All of it is made up.
"""

from collections.abc import Iterator
from datetime import date, time
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from memory_world import active, dump, person, plan, rhythm, step, stock
from test_agenda import MINE, YOURS, at, d
from test_chat_load import calendar, parents, say
from test_notify import Live

from moss import keep, memory, store
from moss.chat_over import KEEP_TEXT

NOT_MINE = "Das habe ich nicht verstanden."
SELF = "Im Kalender bitte selbst ändern. Stimmt das nicht? Schreib: zurück"
SAME = "Es hat sich nichts geändert."
ROWS = [
    ("01-21", None, "16:00", "Turnen Mika"),
    ("01-28", None, "16:00", "Turnen Mika"),
    ("01-25", None, "19:30", "Elternabend Kita"),
    ("01-19", "01-21", None, "Jonas Dienstreise Hamburg"),
    ("02-05", "02-07", None, "Oma Hilde kommt"),
    ("02-04", None, "09:00", "Fasching in der Kita"),
]


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    world = World(tmp_path)
    parents(world)
    active(world.conn, person("Mika", nicknames=()))
    active(world.conn, person("Oma Hilde", nicknames=("Hilde",), role="relative", born_on=None))
    yield Live(world)
    world.close()


@pytest.fixture
def w(live: Live) -> World:
    calendar(live.w, *ROWS)
    return live.w


def fasching(w: World) -> tuple[int, list[int]]:
    steps = (
        step("Kostüm nähen", due_on=d("02-02"), **MINE),
        step("Kuchen backen", due_on=d("02-03"), **YOURS),
        step("Geld abgeben", due_on=d("02-01"), due_fixed=True, owner="both"),
    )
    number = active(w.conn, plan("Fasching in der Kita", occasion="Fasching", target_on=d("02-04"), steps=steps))
    return number, [one.id or 0 for one in stored_plan(w, number).steps]


def stored_plan(w: World, number: int) -> memory.Plan:
    entry = memory.entry(w.conn, M1, number)
    assert entry is not None and isinstance(entry.content, memory.Plan)
    return entry.content


def changes_nothing(w: World, *sentences: str, member: int = M1) -> None:
    """Nobody understands them. At most moss offers to keep exactly this sentence as a thought (part W8-4), and a no
    leaves the whole store as it was."""

    def stored() -> list[str]:
        return [row for row in dump(w.conn) if "audit" not in row]

    for text in sentences:
        before = stored()
        said = say(w, text, member=member)
        assert said.startswith(NOT_MINE), text
        if said.endswith(KEEP_TEXT):
            [offer] = [row for row in stored() if row not in before]
            assert offer.startswith(f"INSERT INTO \"gathered\" VALUES({member},'thoughts',") and text in offer, text
            say(w, "nein", member=member)
        assert before == stored(), text


def told(live: Live, member: int, when: str) -> str:
    """The briefing of this moment."""
    live.sent.clear()
    live.go(when)
    return "\n".join(text for who, _, text in live.sent if who == member)


# ---- appointments ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "answer", "kept", "alike"),
    [
        (
            "Leider fällt Turnen nächste Woche aus.",
            f"„Turnen Mika“ am Do 21.01. fällt aus. {SELF}",
            ("Turnen Mika", d("01-21"), "off", None, None),
            [
                "Fällt Turnen nächste Woche aus?",
                "Vielleicht fällt Turnen am 21.1. aus",
                "Jonas sagt, Turnen fällt am 21.1. aus",
                "Kuchen fällt am 21.1. aus",
                "Der Kuchen für Fasching fällt aus",
                "Turnen ist leider nicht",  # what is not there needs a day
            ],
        ),
        (
            "Turnen von Mika fällt am 21.1. aus",
            f"„Turnen Mika“ am Do 21.01. fällt aus. {SELF}",
            ("Turnen Mika", d("01-21"), "off", None, None),
            [
                "Turnen von Jonas fällt am 21.1. aus",
                "Schuhe von Mika fallen am 21.1. aus",
                "Turnen anmelden fällt am 21.1. aus",
            ],
        ),
        (
            "Elternabend Kita verschoben auf den 26.1. um 18 Uhr",
            f"„Elternabend Kita“ jetzt Di 26.01. um 18:00 Uhr statt Mo 25.01. {SELF}",
            ("Elternabend Kita", d("01-25"), "moved", d("01-26"), time(18)),
            ["Elternabend Kita vielleicht verschoben auf 26.1.", "Zahnarzt verschoben auf 26.1."],
        ),
        (
            "Turnen fällt aus",
            f"Welcher Tag? {SAME} Schreib zum Beispiel: Turnen am 21.01. fällt aus",
            None,
            ["Turnen fällt bis Ostern aus", "Turnen fällt mir schwer", "Mika fällt aus"],
        ),
        (
            "Oma kommt doch nicht",
            f"„Oma Hilde kommt“ vom Fr 05.02. bis So 07.02. fällt aus. {SELF}",
            ("Oma Hilde kommt", d("02-05"), "off", None, None),
            ["Jonas kommt nicht", "Das Geschenk für Oma kommt nicht", "Das Kostüm kommt am Freitag"],
        ),
        (
            "der Elternabend ist jetzt am 26. um 18 Uhr",
            f"„Elternabend Kita“ jetzt Di 26.01. um 18:00 Uhr statt Mo 25.01. {SELF}",
            ("Elternabend Kita", d("01-25"), "moved", d("01-26"), time(18)),
            [
                "der Elternabend ist am 26.",
                "der Elternabend ist jetzt am 26. oder 27.",
                "der Elternabend ist jetzt doch nicht am 26.",
                "der Elternabend ist jetzt wichtig",
                "der Zahnarzt ist jetzt am 26.",
            ],
        ),
    ],
)
def test_what_is_said_of_an_appointment(
    w: World, text: str, answer: str, kept: tuple[object, ...] | None, alike: list[str]
) -> None:
    changes_nothing(w, *alike)
    assert say(w, text) == answer
    said = [(one.title, one.old_on, one.state, one.new_on, one.new_at) for one in keep.said_dates(w.conn, M2)]
    assert said == ([] if kept is None else [kept])
    if kept is not None:
        assert say(w, "zurück").startswith("Zurückgenommen.")
        assert keep.said_dates(w.conn, M1) == ()


def test_both_read_who_said_it_until_the_calendar_shows_it(live: Live, w: World) -> None:
    say(w, "Turnen am 21.1. fällt aus")
    say(w, "Elternabend ist jetzt am 26.1.")
    assert "Turnen Mika (fällt aus, sagt Anna)" in told(live, M2, "01-17 18:00").replace("„", "").replace("“", "")
    assert "(fällt aus, hast du gesagt)" in "\n".join(text for who, _, text in live.sent if who == M1)
    assert "Verlegt auf Di 26.01.: „Elternabend Kita“, vorher Mo 25.01., sagt Anna" in told(live, M2, "01-26 06:45")
    assert say(w, "Vergiss Elternabend", member=M2, when=at("01-26 07:00")).startswith("Vergessen, was zu ")
    say(w, "Turnen am 28.1. fällt aus")
    assert [one.old_on.day for one in keep.said_dates(w.conn, M1)] == [21, 28]
    [familie] = store.calendars(w.conn)
    rows = [("2027-01-29", None, "16:00", "Turnen Mika")]
    store.replace_appointments(w.conn, familie, rows, live.now)
    # what is over stays as long as moss could still ask about a plan of that day
    assert [one.old_on.day for one in keep.said_dates(w.conn, M1)] == [21]
    store.replace_appointments(w.conn, familie, rows, live.now + 3 * 86_400)
    assert keep.said_dates(w.conn, M1) == ()


def test_the_own_calendar_of_one_parent_shows_nowhere_else(live: Live) -> None:
    w = live.w
    calendar(w, ("01-21", None, "16:00", "Töpfern"), member=M1)
    calendar(w, ("01-22", None, "16:00", "Chor"), member=M2)
    assert say(w, "Töpfern ist jetzt am 22.1.").startswith("„Töpfern“ jetzt Fr 22.01.")
    changes_nothing(w, "Töpfern fällt am 21.1. aus", "Töpfern fällt doch nicht aus", member=M2)
    for text in ("Was weißt du?", "Was weißt du über Termine?", "Was ist am 22.1.?", "Vergiss Termin 1"):
        answer = say(w, text, member=M2)
        assert "Töpfern" not in answer and "Geänderte" not in answer, text
    weekly = [told(live, M2, when) for when in ("01-17 18:00", "01-21 06:45", "01-22 06:45")]
    assert "Chor" in weekly[0] and "Töpfern" not in str(weekly) and "erlegt" not in str(weekly)
    assert "Geänderte Termine: „Töpfern“ am Do 21.01. jetzt Fr 22.01., hast du gesagt" in say(w, "Was weißt du?")
    assert store.forget_calendar(w.conn, M1)
    assert w.conn.execute("SELECT count(*) FROM said_date").fetchone() == (0,)


def test_it_takes_place_after_all(w: World) -> None:
    fasching(w)
    say(w, "Turnen am 21.1. fällt aus")
    say(w, "der Elternabend ist jetzt am 26.")
    changes_nothing(w, "Turnen fällt vielleicht doch nicht aus", "Basar fällt doch nicht aus")
    say(w, "Fällt Turnen doch nicht aus?")
    assert say(w, "der Elternabend fällt doch nicht aus").endswith(f"Mo 25.01. schon so im Kalender. {SAME}")
    assert [one.title for one in keep.said_dates(w.conn, M1)] == ["Turnen Mika", "Elternabend Kita"]
    assert say(w, "Turnen fällt doch nicht aus") == "Gut, „Turnen Mika“ am Do 21.01. gilt wieder wie im Kalender."
    assert say(w, "der Elternabend ist doch nicht verlegt").startswith("Gut, „Elternabend Kita“ am Mo 25.01. gilt")
    assert keep.said_dates(w.conn, M1) == ()

    say(w, "Turnen am 21.1. fällt aus")
    say(w, "Turnen am 28.1. fällt aus")
    asked = f"Welcher Tag? {SAME} Schreib zum Beispiel: Turnen am 21.01. fällt doch nicht aus"
    assert say(w, "Turnen fällt doch nicht aus") == asked
    assert say(w, asked.rpartition(": ")[2]).startswith("Gut, „Turnen Mika“ am Do 21.01.")
    assert [one.old_on for one in keep.said_dates(w.conn, M1)] == [d("01-28")]

    say(w, "Fasching fällt aus")
    say(w, "alle")
    assert say(w, "Fasching findet doch statt").endswith("Schritte, die weggefallen sind, bleiben gestrichen.")


def test_half_past_is_near_the_old_time_or_moss_asks(w: World) -> None:
    more = [("2027-01-26", None, "08:30", "Fotograf"), ("2027-01-27", None, "14:00", "Schwimmen")]
    [familie] = store.calendars(w.conn)
    rows = [("2027-01-25", None, "19:30", "Elternabend Kita"), *more]
    store.replace_appointments(w.conn, familie, rows, int(at("01-15 08:00").timestamp()))
    changes_nothing(w, "Elternabend ist jetzt um halb", "Elternabend ist jetzt um halb dreizehn")
    assert say(w, "Elternabend ist jetzt um halb neun").startswith(
        "„Elternabend Kita“ am Mo 25.01. jetzt um 20:30 Uhr statt 19:30 Uhr."
    )
    assert say(w, "Fotograf ist jetzt um halb 10").startswith("„Fotograf“ am Di 26.01. jetzt um 09:30 Uhr")
    before = keep.said_dates(w.conn, M1)
    asked = say(w, "Schwimmen ist jetzt um halb neun")
    assert asked.startswith(f"Um 08:30 oder um 20:30 Uhr? {SAME}") and keep.said_dates(w.conn, M1) == before
    assert say(w, asked.rpartition(": ")[2]).startswith("„Schwimmen“ am Mi 27.01. jetzt um 20:30 Uhr statt 14:00")


def test_an_appointment_and_a_report_in_one_message(w: World) -> None:
    _, ids = fasching(w)
    both = "Erledigt: {} „Kostüm nähen“.\n„Turnen Mika“ am Do 21.01. fällt aus. " + SELF

    def is_done() -> bool:
        return stored_plan(w, plan_of(w)).steps[0].status == "done"

    for text in ("Turnen am 21.1. fällt aus und Kostüm ist genäht", "Kostüm ist genäht. Turnen fällt am 21.1. aus."):
        assert say(w, text) == both.format(ids[0])
        assert is_done() and len(keep.said_dates(w.conn, M1)) == 1
        said = say(w, "zurück")
        assert "„Kostüm nähen“ ist wieder offen" in said and "„Turnen Mika“ gilt wieder" in said
        assert not is_done() and keep.said_dates(w.conn, M1) == ()

    assert "bleibt offen" in say(w, "Turnen am 21.1. fällt aus, Kostüm ist noch nicht genäht")
    assert not is_done() and len(keep.said_dates(w.conn, M1)) == 1
    say(w, "zurück")

    asked = say(w, "Turnen am 21.1. fällt aus und Kostüm ist gekauft")  # one question at a time
    assert asked.startswith("Das schreib mir bitte noch einmal allein: „Turnen am 21.1. fällt aus“\n")
    assert asked.endswith("ja oder nein") and not is_done() and keep.said_dates(w.conn, M1) == ()

    for text, is_told in (("Turnen", True), ("Kuchen", False)):  # only a real appointment can get lost
        asked = say(w, f"Jonas sagt, {text} fällt am 21.1. aus und Kostüm ist genäht")
        assert asked.endswith("„Kostüm nähen“ erledigt? ja oder nein")
        assert ("noch einmal allein: " in asked) == is_told
        assert not is_done() and keep.said_dates(w.conn, M1) == ()


def plan_of(w: World) -> int:
    [(number,)] = w.conn.execute("SELECT entry_id FROM plan WHERE occasion = 'Fasching'").fetchall()
    return int(number)


def test_a_plan_loses_steps_only_by_choice(w: World) -> None:
    number, ids = fasching(w)
    changes_nothing(w, "Fasching fällt vielleicht aus")
    text = say(w, "Fasching fällt aus")
    assert "Welche Schritte fallen weg?\n1 „Kostüm nähen“\n2 „Kuchen backen“ (Jonas)\n3 „Geld abgeben“" in text
    assert {one.status for one in stored_plan(w, number).steps} == {"open"}
    assert say(w, "1 und 3").count("Gestrichen") == 2
    assert [one.status for one in stored_plan(w, number).steps if one.id in ids] == ["dropped", "open", "dropped"]
    # taking it back is only about the steps, and says so
    assert say(w, "zurück").endswith(
        "„Fasching in der Kita“ fällt weiter aus. "
        "Findet es doch statt, schreib: Fasching in der Kita fällt doch nicht aus"
    )
    assert say(w, "Fasching in der Kita fällt doch nicht aus").startswith("Gut, „Fasching in der Kita“")


def test_a_report_while_moss_asks_what_falls_away_strikes_nothing(w: World) -> None:
    number, _ = fasching(w)
    other = active(w.conn, plan("Elternabend Kita", target_on=d("02-20"), steps=(step("Saft", due_on=d("02-19")),)))
    assert "Saft" not in say(w, "Elternabend fällt aus")  # a plan of the same name for another day
    say(w, "Fasching fällt aus")
    say(w, "Kuchen ist gebacken")
    assert [one.status for one in stored_plan(w, number).steps] == ["open", "done", "open"]
    say(w, "Fasching fällt aus")
    say(w, "Kostüm")  # its name alone is an answer
    assert [one.status for one in stored_plan(w, number).steps] == ["dropped", "done", "open"]
    assert {one.status for one in stored_plan(w, other).steps} == {"open"}


def test_who_is_away_on_the_new_day_is_said(w: World) -> None:
    say(w, "Jonas ist vom 26.1. bis 28.1. auf Dienstreise")
    say(w, "ja")
    assert "Jonas ist bis Do 28.01. weg. Wer geht hin?" in say(w, "Elternabend ist jetzt am 26.1.").replace("„", "")
    assert "weg" not in say(w, "Elternabend ist jetzt am 29.1.")


def test_what_was_said_of_a_date_is_forgotten_by_title_and_day(w: World) -> None:
    for text in ("Turnen am 21.1. fällt aus", "Turnen am 28.1. fällt aus", "Elternabend ist jetzt am 26.1."):
        say(w, text)
    shown = say(w, "Was weißt du über Turnen?")
    assert "Löschen: Vergiss Termin Turnen Mika am 21.01.2027" in shown and "Vergiss Termin 1" not in shown
    asked = say(w, "Vergiss Termin Turnen")
    assert asked.endswith("Schreib den Tag dazu, zum Beispiel: Vergiss Termin Turnen Mika am 21.01.2027")
    for text in ("Vergiss Termin 1", "Vergiss Termin Turnen am 22.1.", "Vergiss Termin Turnen am 21.01.2028"):
        say(w, text)
        assert len(keep.said_dates(w.conn, M1)) == 3, text
    assert say(w, asked.rpartition(": ")[2]).startswith("Vergessen, was zu „Turnen Mika“ am Do 21.01.")
    assert say(w, "Vergiss Termin Turnen am 28.1.").startswith("Vergessen, was zu „Turnen Mika“ am Do 28.01.")
    assert say(w, "Vergiss Termin Elternabend").startswith("Vergessen, was zu „Elternabend Kita“")


def test_a_plan_moves_by_the_command_the_answer_names(w: World) -> None:
    number, _ = fasching(w)
    hidden = active(w.conn, plan("Überraschung", target_on=d("02-04")), private=True, by=M2)
    text = say(w, "Fasching ist auf den 8.2. verschoben")
    command = f"nimm {number} mit auf 08.02."
    assert text.endswith(f"mitnehmen: {command}") and stored_plan(w, number).target_on == d("02-04")
    unknown = say(w, "nimm 999 mit auf 08.02.")
    assert say(w, f"nimm {hidden} mit auf 08.02.") == unknown.replace("999", str(hidden))
    assert say(w, command).endswith(
        f"Mit zurück geht das nicht. Doch der alte Tag? Schreib: nimm {number} mit auf 04.02."
    )
    assert stored_plan(w, number).target_on == d("02-08")
    assert say(w, "Fasching ist jetzt am 4.2.").endswith(f"mitnehmen: nimm {number} mit auf 04.02.")
    say(w, f"nimm {number} mit auf 04.02.")
    assert stored_plan(w, number).target_on == d("02-04")


# ---- away --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "lines", "who", "alike"),
    [
        (
            "wir sind vom 24.3. bis 6.4. im urlaub",
            ["Ihr seid weg von Mi 24.03. bis Di 06.04.", "In die Zeit fällt: „Papiertonne“ (Mi 24.03., Mi 31.03.)."],
            [(M1, None), (M2, M1)],
            [
                "sind wir vom 24.3. bis 6.4. im urlaub?",
                "wir sind im urlaub",
                "wir sind nicht vom 24.3. bis 6.4. im urlaub",
                "wir sind vielleicht vom 24.3. bis 6.4. im urlaub",
            ],
        ),
        (
            "wir sind vom 24. bis 26. märz an der Ostsee",
            ["Ihr seid weg von Mi 24.03. bis Fr 26.03.", "In die Zeit fällt: „Papiertonne“ (Mi 24.03.)."],
            [(M1, None), (M2, M1)],
            [
                "wir waren an der Ostsee",
                "wir sind an der Ostsee",  # a place alone is not a journey
                "Mika ist vom 24. bis 26. März an der Ostsee",
                "Oma ist bis Mittwoch da",
                "Zahnarzt war von Montag bis Mittwoch zu",
                "wir sind von Montag bis Mittwoch in der Klinik",
                "wir sind von Montag bis Mittwoch in Reha",
                "wir sind am Samstag an der Ostsee",
            ],
        ),
        (
            "Jonas ist nächste Woche auf Dienstreise",
            ["Jonas ist weg von Mo 18.01. bis So 24.01.", "Genauer: Jonas ist vom 19.01. bis 21.01. weg"],
            [(M2, M1)],
            [
                "Mika ist nächste Woche im Urlaub",
                "Oma ist nächste Woche verreist",
                "Jonas ist nächste Woche nicht weg",
                "Jonas ist nächste Woche krank",
            ],
        ),
    ],
)
def test_away_for_both_or_the_other_one(
    live: Live, w: World, text: str, lines: list[str], who: list[tuple[int, int | None]], alike: list[str]
) -> None:
    active(w.conn, rhythm())
    changes_nothing(w, *alike)
    asked = say(w, text).split("\n")
    assert [line for line in asked if line in lines] == lines
    assert not keep.absences(w.conn, M1, date.min, date.max)
    assert say(w, "ja").startswith("Notiert: ")
    found = keep.absences(w.conn, M1, date.min, date.max)
    assert [(one.member_id, one.from_member) for one in found] == who
    theirs = next(one.number for one in found if one.member_id == M2)
    entered = f"Von „Anna“ eingetragen. Stimmt das nicht, schreib: Vergiss {theirs}"
    assert entered in told(live, M2, "01-16 06:45")
    assert "eingetragen" not in told(live, M2, "01-17 06:45")  # only once
    say(w, f"Vergiss {theirs}", member=M2)
    assert say(w, "ja", member=M2).startswith("Vergessen")
    assert theirs not in {one.number for one in keep.absences(w.conn, M1, date.min, date.max)}


# ---- closing days and questions ----------------------------------------------------------------------------------


def test_the_kita_is_closed_in_a_sentence(w: World) -> None:
    changes_nothing(w, "Kita ist am 4.2. nicht zu", "Kita ist am 4.2. vielleicht zu", "die Kita ist zu weit weg")
    for text in ("Kita ist am 4.2. zu", "am 4.2. hat die Kita geschlossen"):
        asked = say(w, text).removeprefix("Die Frage von eben gilt nicht mehr.\n")
        assert asked.startswith("Kita zu, 1 Tag: Do 04.02.") and "„Fasching in der Kita“" in asked
    assert "Schreib: Kita zu 15.01. oder Kita zu 22.01." in say(w, "die Kita ist am Freitag zu")
    assert not keep.closures(w.conn, M1, date.min)


def test_two_questions(w: World) -> None:
    _, ids = fasching(w)
    active(w.conn, stock(counted_on=date(2027, 1, 2)))
    changes_nothing(w, "haben wir noch milch?", "haben wir noch zeit?", "was fehlt noch für ostern?")
    left = "„Katzenfutter“ ist rechnerisch seit Fr 08.01. aufgebraucht, noch nicht bestellt."
    assert say(w, "haben wir noch katzenfutter?") == left
    for report, answer in (
        ("Katzenfutter ist bestellt", "rechnerisch seit Fr 08.01. aufgebraucht, bestellt am Fr 15.01."),
        ("Katzenfutter ist da", "seit Fr 15.01. wieder da, wie viel, weiß ich nicht."),
        ("Katzenfutter ist alle", "seit Fr 15.01. aufgebraucht, noch nicht bestellt."),
    ):
        say(w, report)
        for text in ("haben wir noch katzenfutter?", "ist Katzenfutter bestellt?"):  # one stock, one answer
            assert say(w, text).endswith(f"„Katzenfutter“ ist {answer}"), text
    for text in ("was fehlt noch für fasching?", "was ist noch zu tun für fasching?"):
        assert [int(line.split()[0]) for line in say(w, text).split("\n")] == [ids[2], ids[0], ids[1]]
