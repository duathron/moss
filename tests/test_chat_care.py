"""Part W6-5: the days on which nobody is there for the children. Rows 5-1 to 5-9 of the plan.

2027: 1 March is a Monday, 7 May a Friday, 2 and 9 August are Mondays, 4 July is a Sunday.
"""

import time
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from memory_world import dump
from test_notify import WEEK, Live

from moss import chat, chat_care, keep, store
from moss.channel import MAX_TEXT, Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import UNDONE_TEXTS
from moss.scheduler import TZ

MARCH = "2027-03-01 10:00"
KITA = "Kita zu: 7.5., 2.8. bis 6.8. (Opa), 9.8. bis 20.8."
ASK = "Soll ich das so festhalten?"
NOTICE = "Betreuung: Von Mo 09.08. bis Fr 20.08. ist noch niemand eingetragen. Eintragen: Betreuung 9.8. bis 20.8.: …"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, when: str = MARCH, member: int = M1) -> str:
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), datetime.fromisoformat(when).replace(tzinfo=TZ))
    return out.text


def kept(w: World, *texts: str, when: str = MARCH, member: int = M1) -> None:
    for text in texts:
        assert ASK in say(w, text, when, member)
        reply = say(w, "ja", when, member)
        assert reply.startswith("Notiert.") and "Das hat sich inzwischen geändert" not in reply


def named(w: World) -> None:
    """Anna, Jonas and Mika are known."""
    for member, line in ((M1, "Ich bin Anna"), (M2, "Ich bin Jonas"), (M1, "Unser Sohn heißt Mika")):
        say(w, line, member=member)
        assert say(w, "ja", member=member).startswith("Notiert")


def stored(w: World) -> list[tuple[str, str]]:
    return w.reader.execute("SELECT first_on, last_on FROM closure ORDER BY id").fetchall()


def who(w: World) -> dict[str, str]:
    return dict(w.reader.execute("SELECT day, who FROM cover ORDER BY id").fetchall())


def calendars(w: World, *rows: tuple[int | None, str, str | None, str]) -> None:
    """Whose calendar (None: of both), day, time and title."""
    for number, member in enumerate(dict.fromkeys(row[0] for row in rows), 1):
        store.allow_calendar(w.conn, number, f"calendar-{number}", member)
        [one] = [c for c in store.calendars(w.conn) if c.id == number]
        found = [(day, None, clock, title) for whose, day, clock, title in rows if whose == member]
        store.replace_appointments(w.conn, one, found, 5)


# ---- 5-1, 5-4: reading days --------------------------------------------------------------------------------------


def test_1_the_example_of_the_plan(w: World) -> None:
    calendars(w, (None, "2027-05-07", "19:00", "Elternabend"))
    assert say(w, KITA) == (
        "Kita zu, 16 Tage\n"
        "• Fr 07.05.: offen\n• Mo 02.08. bis Fr 06.08.: „Opa“\n• Mo 09.08. bis Fr 20.08.: offen\n\n"
        "Geklärt sind 5, offen 11.\n"
        "Der erste offene Tag ist Fr 07.05.\n"
        "Die längste Lücke: Mo 09.08. bis Fr 20.08., 10 Tage.\n\n"
        "In deinen und den gemeinsamen Kalendern steht dann: Fr 07.05. 19:00 „Elternabend“\n\n" + ASK
    )
    assert say(w, "ja") == "Notiert. Offen sind noch 11 Tage, zuerst Fr 07.05.\nDie ganze Karte zeigt: Betreuung"
    assert stored(w) == [("2027-05-07", "2027-05-07"), ("2027-08-02", "2027-08-06"), ("2027-08-09", "2027-08-20")]
    assert who(w) == {f"2027-08-0{n}": "Opa" for n in range(2, 7)}


@pytest.mark.parametrize(
    ("typed", "when", "days"),
    [
        ("23.12. bis 7.1.", MARCH, [("2027-12-23", "2028-01-07")]),
        ("23.12. bis 7.1.", "2027-12-28 10:00", [("2027-12-23", "2028-01-07")]),  # it has begun already
        ("23.2.", MARCH, [("2028-02-23", "2028-02-23")]),  # over since a week: the next one
        ("1.3.", MARCH, [("2027-03-01", "2027-03-01")]),  # today
        ("29.2.", MARCH, [("2028-02-29", "2028-02-29")]),
        ("22.7. bis 3.9.", MARCH, [("2027-07-22", "2027-09-03")]),  # the summer of a school
        (
            "Fr, 7. Mai und 2.-6.8.27\n- vom Mo 20.12. bis zum 3.1.2028 (Oma, Opa)",
            MARCH,
            [("2027-05-07", "2027-05-07"), ("2027-08-02", "2027-08-06"), ("2027-12-20", "2028-01-03")],
        ),
    ],
)
def test_1_days_and_ranges_also_over_the_end_of_a_year(
    w: World, typed: str, when: str, days: list[tuple[str, str]]
) -> None:
    kept(w, f"Kita zu: {typed}", when=when)
    assert stored(w) == days
    assert set(who(w).values()) == ({"Oma, Opa"} if "Oma" in typed else set())


@pytest.mark.parametrize(
    "text", ["Kita: Sonnenschein", "Unsere Kita heißt Sonnenschein", "Betreuung: 40 Dosen, 2 am Tag"]
)
def test_1_other_sentences_keep_their_meaning(w: World, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    reply = say(w, text)
    assert "Kita zu" not in reply and stored(w) == []
    say(w, "nein")
    monkeypatch.setattr(chat_care, "claim", lambda *args: None)
    # as if this file were still empty; a second question about the same has another number
    assert [c for c in say(w, text) if not c.isdigit()] == [c for c in reply if not c.isdigit()]


# 7.5. is a Friday
@pytest.mark.parametrize(
    "typed",
    ["32.8.", "30.2.", "20.8. bis 2.8.", "Do 7.5.", "7.5. (Do)", "Do 7.5. bis 10.5.", "7.5. bis Di 10.5.", "ab 24.12."],
)
def test_4_one_wrong_day_and_nothing_is_taken_over(w: World, typed: str) -> None:
    before = dump(w.conn)
    assert say(w, f"Kita zu: 3.5., {typed}, 4.5.") == (
        f"„{typed}“ kann ich nicht als Tag lesen. Schreib zum Beispiel: Kita zu: 7.5., 2.8. bis 20.8."
    )
    assert dump(w.conn) == before  # no question either, so no yes can reach it


def test_4_a_day_that_is_over_or_too_far(w: World) -> None:
    before = dump(w.conn)
    assert "18 Monate" in say(w, "Kita zu: 3.5., 7.5.2029")
    assert say(w, "Kita zu 2027: 4.1., 5.1.") == "Schon vorbei: „4.1.“, „5.1.“. Übernommen habe ich nichts."
    assert dump(w.conn) == before
    assert "\nSchon vorbei, zählt nicht: „4.1.2027“\n" in say(w, "Kita zu: 3.5., 4.1.2027")
    assert say(w, "ja").startswith("Notiert.") and stored(w) == [("2027-05-03", "2027-05-03")]


# ---- whole letters, and who is somebody --------------------------------------------------------------------------

SUMMER = ("2027-07-26", "2027-08-13")
NEW_YEAR = ("2027-12-24", "2027-12-31")
MAY = ("2027-05-07", "2027-05-07")


@pytest.mark.parametrize(
    ("letter", "when", "days"),
    [
        (
            "Kita zu 2027: 04.01., 07.05. (Brückentag), 26.07.–13.08., 24.12.-31.12.",
            "2026-12-28 10:00",
            [("2027-01-04", "2027-01-04"), MAY, SUMMER, NEW_YEAR],
        ),
        (
            "Kita-Schließtage 2027:\n• 04.01.2027 (Betriebsausflug)\n• 07.05.2027 (Brückentag nach Himmelfahrt)\n"
            "• 26.07.2027 bis 13.08.2027 (Sommerschließung)\n• 24.12.2027 bis 31.12.2027 (zwischen den Jahren)",
            MARCH,
            [MAY, SUMMER, NEW_YEAR],
        ),
        ("Kindergarten zu: 07.05., ab 26.7. bis 13.8.", MARCH, [MAY, SUMMER]),
        ("Kita zu Freitag 7.5., Montag 17. Mai, vom 26.7. bis zum 13.8.", MARCH, [MAY, ("2027-05-17",) * 2, SUMMER]),
        ("Kita geschlossen:\n07.05. (Fr)\n26.07. - 13.08. (15 Tage, ab 12 Uhr)", MARCH, [MAY, SUMMER]),
    ],
)
def test_five_letters_give_these_days_and_all_of_them_are_open(
    w: World, letter: str, when: str, days: list[tuple[str, str]]
) -> None:
    kept(w, letter, when=when)
    assert stored(w) == days and who(w) == {}


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("Schließtage 2027: 7.5.", "Welche Kita oder Schule? Schreib zum Beispiel: Kita zu 2027: 7.5., 2.8. bis 20.8."),
        ("Unsere Schließtage:\n7.5.", "Welche Kita oder Schule? Schreib zum Beispiel: Kita zu: 7.5., 2.8. bis 20.8."),
        ("Kita zu 2027/28: 7.5.", "Welche Tage? Schreib zum Beispiel: Kita zu: 7.5., 2.8. bis 20.8."),
    ],
)
def test_the_beginning_of_a_letter_gets_the_example(w: World, text: str, reply: str) -> None:
    assert say(w, text) == reply


def test_a_long_message_does_not_stop_moss() -> None:
    begun = time.monotonic()
    for start in ("Betreuung", "Betreuung 7.5.", "Kita zu", "Kita", "Schließtage", "Schließtage " * 300, "7 " * 2000):
        for filler in (" ", " \n", "1 ", "a "):
            text = (start + filler * MAX_TEXT)[: MAX_TEXT - 1]
            for form in (chat_care._COVERED, chat_care._CLOSED, chat_care._LETTER, chat_care._NO_COLON):
                for end in ("x", ":"):
                    form.fullmatch(text + end)
    assert time.monotonic() - begun < 15  # each of them once; the slow form alone took 37 seconds


def test_old_letters_are_read_or_refused(w: World) -> None:
    for typed in ("Kİta zu: 7.5.", "Kita zu: Dİ 11.5.", "Kita zu: 7.5. (Dİ)", "Kita zu: 7. Aprİl"):
        assert "Schreib zum Beispiel: Kita zu" in say(w, typed)
    assert say(w, "ſchule zu: ſa 7.8., 6. Auguſt").startswith("Schule zu, 1 Tag: Fr 06.08.\n")


def test_a_forgotten_colon_gets_the_example_and_an_order_stays_one(w: World) -> None:
    for typed in ("Betreuung 7.5. Frau Quastenflosser", "Betreuung 9.8. bis 13.8. Oma"):
        assert say(w, typed) == "Da fehlt ein Doppelpunkt. Schreib zum Beispiel: Betreuung 7.5.: Oma"
    for typed in (
        "Betreuung 7.5. absagen?",
        "Betreuung 7.5. Oma fragen",
        "Betreuung 7.5. Frau Muster absagen",
        "Betreuung 7.5. Oma?",
    ):
        assert chat_care.claim(w.conn, M1, typed, 1_803_891_600, None, None) is None


def test_only_somebody_moss_knows_is_there_and_a_reason_is_named(w: World) -> None:
    named(w)
    typed = "3.5. (Anna), 4.5. (Oma Jonas und Babysitter), 5.5. (Mika), 6.5. (Oma Geburtstag), 7.5. (Anna bis 6.8.)"
    typed += ", 10.5. (Oma, Brückentag)"
    reply = say(w, f"Kita zu: {typed}")
    assert (
        "\nNicht als Person genommen: „Mika“, „Oma Geburtstag“, „Anna bis 6.8.“, „Oma, Brückentag“. "
        "Ist doch jemand da, schreib nach dem Ja zum Beispiel: Betreuung 5.5.: Oma\n" in reply
    )
    assert "Geklärt sind 2, offen 4." in reply
    say(w, "ja")
    assert who(w) == {"2027-05-03": "Anna", "2027-05-04": "Oma Jonas und Babysitter"}


def test_a_doubt_is_nobody(w: World) -> None:
    named(w)
    kept(w, "Kita zu: 9.8. bis 13.8.")
    before = dump(w.conn)
    for whom in ("Anna bis Mittwoch", "Oma nur montags", "Oma?", "vielleicht Oma", "Oma\nBetreuung 10.8.: Opa"):
        assert "nicht sicher, wer wann da ist" in say(w, f"Betreuung 9.8. bis 13.8.: {whom}")
    assert dump(w.conn) == before
    for whom in ("noch unklar", "weiß noch nicht", "keine Ahnung", "nicht Oma"):
        assert say(w, f"Betreuung 9.8.: {whom}") == "Das steht schon so bei mir."  # open
    kept(w, "Betreuung 9.8.: Jan von Muster", "Betreuung 10.8.: ich")  # any name, and the other one reads "ich" too
    assert who(w) == {"2027-08-09": "Jan von Muster", "2027-08-10": "Anna"}


def test_a_parent_who_is_away_is_not_there(w: World) -> None:
    named(w)
    kept(w, "Kita zu: 9.8. bis 13.8. (Jonas), 16.8. bis 20.8. (Jonas, Oma)")
    assert "Für alle Tage steht jemand da." in say(w, "Betreuung") and "unterwegs" not in say(w, "Betreuung")
    assert chat_care.weekly(w.conn, M1, date(2027, 7, 4), 0) is None
    w.conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (99, ?, '2027-08-11', '2027-08-17')", (M2,)
    )
    reply = say(w, "Betreuung")
    assert reply == say(w, "Betreuung", member=M2)
    assert (
        "\nJonas ist dann unterwegs, das zählt als offen: Mi 11.08. bis Fr 13.08.\n"
        "Jonas ist dann unterwegs: Mo 16.08. bis Di 17.08.\nGeklärt sind 7, offen 3.\n" in reply
    )
    assert "\nJonas ist dann unterwegs, das zählt als offen: Di 17.08.\n" in say(w, "Betreuung 17.8.: Jonas")
    part = chat_care.weekly(w.conn, M1, date(2027, 7, 4), 0)
    assert part is not None and part.lines[0].text == (
        "Betreuung: Von Mi 11.08. bis Fr 13.08. ist niemand da, Jonas ist dann unterwegs. "
        "Eintragen: Betreuung 11.8. bis 13.8.: …"
    )


# ---- 5-2, 5-3: counting ------------------------------------------------------------------------------------------


def test_2_a_weekend_counts_nothing_and_parts_no_gap(w: World) -> None:
    reply = say(w, "Kita zu: 7.5. bis 10.5., 15.5., 22.5. bis 23.5.")
    assert "Kita zu, 2 Tage: Fr 07.05. bis Mo 10.05.\n" in reply
    assert "Da ist noch niemand eingetragen.\n" in reply
    assert "\nWochenende, zählt nicht: Sa 15.05., Sa 22.05. bis So 23.05.\n" in reply
    reply = say(w, "Kita zu: 5.5., 7.5. bis 10.5.")
    assert "Die längste Lücke: Fr 07.05. bis Mo 10.05., 2 Tage." in reply
    say(w, "nein")
    assert say(w, "Kita zu: 15.5.") == "Wochenende, zählt nicht: Sa 15.05.\nNichts geändert."
    assert stored(w) == []


def test_3_a_day_counts_once_for_each_institution(w: World) -> None:
    kept(w, "Kita zu: 2.8. bis 6.8. (Oma)", "Kita zu: 5.8. bis 10.8.")
    assert say(w, "Betreuung").startswith(
        "Kita zu, 7 Tage\n• Mo 02.08. bis Fr 06.08.: „Oma“\n• Mo 09.08. bis Di 10.08.: offen\n\n"
        "Geklärt sind 5, offen 2.\n"
    )
    kept(w, "Schule zu: 5.8. bis 6.8.")  # nobody is there for the school child
    assert say(w, "Lückenkarte").startswith(
        "Kita zu, 7 Tage\n• Mo 02.08. bis Fr 06.08.: „Oma“\n• Mo 09.08. bis Di 10.08.: offen\n\n"
        "Schule zu, 2 Tage\n• Do 05.08. bis Fr 06.08.: offen\n\n"
        "Geklärt sind 3, offen 4.\nDer erste offene Tag ist Do 05.08. (Schule).\n"
    )
    part = chat_care.weekly(w.conn, M1, date(2027, 6, 27), 0)
    assert part is not None and part.lines[0].text.startswith("Betreuung (Kita und Schule): Von Do 05.08. bis Di")
    assert say(w, "Betreuung 9.8. bis 10.8.: Opa") and say(w, "ja").startswith(
        "Notiert. Offen sind noch 2 Tage, zuerst Do 05.08. (Schule).\n"
    )


def test_3_what_is_stored_already_is_named_and_nobody_is_lost(w: World) -> None:
    kept(w, "Kita zu: 1.3. bis 5.3. (Oma), 7.5. (Opa), 7.5.")  # today is open or not like any other day
    assert "Kita zu, 6 Tage\n• Mo 01.03. bis Fr 05.03.: „Oma“\n• Fr 07.05.: „Opa“\n" in say(w, "Betreuung")
    reply = say(w, "Kita zu: 1.3., 2.3. (offen), 3.3. (Opa)")
    assert "\n• Mo 01.03.: „Oma“\n• Di 02.03.: offen\n• Mi 03.03.: „Opa“\n\nGeklärt sind 2, offen 1.\n" in reply
    assert "\nBisher steht da: Di 02.03. bis Mi 03.03. „Oma“\n" in reply
    assert "\nSteht schon bei mir: Mo 01.03. bis Fr 05.03. (löschen: Vergiss 1)\n" in reply
    say(w, "ja")
    reply = say(w, "Betreuung")
    assert "• Mi 03.03.: „Opa“\n• Do 04.03. bis Fr 05.03.: „Oma“\n• Fr 07.05.: „Opa“\n" in reply
    assert "Der erste offene Tag ist Di 02.03." in reply
    kept(w, "Kita zu: 4.3. (Oma)")  # the same once more: nothing has changed meanwhile
    assert "zweimal etwas anderes" in say(w, "Kita zu: 8.3. (Oma), 8.3. (offen)")


def test_a_whole_year_has_a_line_for_each_range_and_fits_a_phone(w: World) -> None:
    kept(
        w,
        "Kita zu: 26.3., 7.5. (Oma), 17.5. (Oma), 28.5., 2.8. bis 6.8. (Opa), 9.8. bis 13.8., 4.10., "
        "24.12. bis 31.12., 3.1.",
    )
    reply = say(w, "Betreuung")
    assert reply.startswith(
        "Kita zu, 22 Tage\n• Fr 26.03.: offen\n• Fr 07.05.: „Oma“\n• Mo 17.05.: „Oma“\n• Fr 28.05.: offen\n"
        "• Mo 02.08. bis Fr 06.08.: „Opa“\n• Mo 09.08. bis Fr 13.08.: offen\n• Mo 04.10.2027: offen\n"
        "• Fr 24.12.2027 bis Mo 03.01.2028: offen\n"
    )
    assert "\nAlle Nummern: Was weißt du über Betreuung?\n" in reply and "\nLöschen" not in reply
    assert reply.endswith("Eintragen: Betreuung 26.3.: Oma. Löschen: Vergiss 1.")


# ---- 5-5: the calendars ------------------------------------------------------------------------------------------


def test_5_only_the_own_and_the_shared_calendar(w: World) -> None:
    calendars(
        w,
        (M1, "2027-05-07", "09:00", "Frühdienst"),
        (M2, "2027-05-07", "10:00", "Quastenflosser"),
        (None, "2027-05-07", "19:00", "Elternabend"),
        (None, "2027-05-10", None, "Flohmarkt"),  # between two open days
        (None, "2027-05-11", None, "Zahnarzt"),
    )
    kept(w, "Kita zu: 7.5., 10.5. (Oma), 11.5.")
    head = "In deinen und den gemeinsamen Kalendern steht dann"
    assert f"{head}\n• Fr 07.05. 09:00 Frühdienst\n• Fr 07.05. 19:00 Elternabend\n• Di 11.05. Zahnarzt\n\n" in say(
        w, "Betreuung"
    )
    assert f"{head}\n• Fr 07.05. 10:00 Quastenflosser\n• Fr 07.05. 19:00 Elternabend\n" in say(
        w, "Betreuung", member=M2
    )


def test_5_the_map_is_the_same_with_and_without_a_calendar_of_the_other(w: World) -> None:
    kept(w, "Kita zu: 7.5.")
    before = say(w, "Betreuung")
    calendars(w, *((M2, "2027-05-07", None, f"Quastenflosser {n}") for n in range(7)))
    assert say(w, "Betreuung") == before
    assert say(w, "Betreuung", member=M2).count("Quastenflosser") == 4  # and "und 3 weitere"
    assert "\n• und 3 weitere\n" in say(w, "Betreuung", member=M2)


# ---- 5-6, 5-7: the weekly briefing -------------------------------------------------------------------------------


@pytest.fixture
def live(w: World) -> Live:
    return Live(w)


def notices(live: Live) -> list[tuple[int, str]]:
    return [(who, when) for who, when, text in live.sent if text.startswith(WEEK) and "\n• Betreuung: " in text]


def test_6_once_on_the_right_sunday_for_both(live: Live) -> None:
    kept(live.w, KITA)
    live.go(*(f"2027-{day} 18:00" for day in ("06-20", "06-27", "07-04", "07-11", "07-18")))  # 50, 43, 36, 29, 22
    assert notices(live) == [(M1, "07-04 18:00"), (M2, "07-04 18:00")]
    assert f"• {NOTICE}" in live.sent[4][2].split("\n")


def test_6_a_gap_from_a_friday_and_a_second_one_in_the_week(w: World) -> None:
    kept(w, "Kita zu: 11.8., 13.8.")  # Wednesday and Friday: 38 and 40 days
    found = [chat_care.weekly(w.conn, M1, date(2027, *day), 0) for day in ((6, 27), (7, 4), (7, 11))]
    assert [part and part.lines[0].text for part in found] == [
        None,
        "Betreuung: Am Mi 11.08. ist noch niemand eingetragen (und eine weitere Lücke). Eintragen: Betreuung 11.8.: …",
        None,
    ]


def test_6_a_briefing_that_comes_late_has_the_same_gap(live: Live) -> None:
    kept(live.w, KITA)
    live.go("2027-06-27 18:00", "2027-07-06 18:00", "2027-07-11 18:00")  # nobody was there on Sunday, 4 July
    assert notices(live) == [(M1, "07-06 18:00"), (M2, "07-06 18:00")]
    assert NOTICE in live.sent[2][2]


def test_7_no_notice_if_somebody_is_there_by_then(live: Live) -> None:
    kept(live.w, KITA, "Betreuung 9.8. bis 20.8.: Oma")
    live.go("2027-07-04 18:00")
    assert len(live.sent) == 2 and notices(live) == []


# ---- 5-8: the yes ------------------------------------------------------------------------------------------------


def test_8_nothing_without_a_yes_and_both_read_the_map(w: World) -> None:
    for text in ("nein", "Hilfe"):
        say(w, "Kita zu: 7.5.")
        assert UNDONE_TEXTS["care"] in say(w, text)
        assert stored(w) == []
    kept(w, "Kita zu: 7.5.")
    say(w, "Betreuung 7.5.: Oma")
    say(w, "nein")
    assert who(w) == {}
    assert (
        say(w, "Betreuung")
        == say(w, "Betreuung", member=M2)
        == (
            "Kita zu, 1 Tag: Fr 07.05.\nDa ist noch niemand eingetragen.\n"
            "Eintragen: Betreuung 7.5.: Oma. Löschen: Vergiss 1."
        )
    )


def test_8_who_is_there_for_every_institution_and_open_again(w: World) -> None:
    kept(w, "Kita zu: 7.5.", "Hort zu: 7.5., 10.5.")
    assert say(w, "Betreuung 7.5. bis 14.5.: Oma") == (
        "Kita und Hort zu, Fr 07.05. bis Mo 10.05.: „Oma“ ist da.\n"
        "An den anderen Tagen steht bei mir keine Schließzeit.\n" + ASK
    )
    assert say(w, "ja") == "Notiert. Für alle Tage steht jemand da."
    assert say(w, "Betreuung 10.5.: offen") == f"Hort zu, Mo 10.05.: offen.\nBisher steht da: Mo 10.05. „Oma“\n{ASK}"
    assert say(w, "ja").startswith("Notiert. Offen ist noch 1 Tag: Mo 10.05.")
    assert say(w, "Betreuung 10.5.: offen") == "Das steht schon so bei mir."
    assert say(w, "Betreuung 11.5.: Oma") == "An dem Tag steht bei mir keine Schließzeit."


def test_8_the_line_of_the_briefing_as_it_stands_stores_nothing(w: World) -> None:
    kept(w, KITA)
    assert say(w, NOTICE.partition("Eintragen: ")[2]).startswith("Wer ist dann da?")
    assert say(w, "ja").startswith("Notiert") is False


def test_8b_what_the_other_has_entered_before_the_yes_stays(w: World) -> None:
    kept(w, "Kita zu: 7.5. bis 10.5.")
    say(w, "Betreuung 7.5. bis 10.5.: Oma")
    kept(w, "Betreuung 7.5.: Opa", member=M2)
    assert "Das hat sich inzwischen geändert, ich lasse es so: Fr 07.05." in say(w, "ja")
    assert who(w) == {"2027-05-07": "Opa", "2027-05-10": "Oma"}
    # the same if the days are entered once more
    assert "steht jemand da" in say(w, "Kita zu: 7.5. (Babysitter), 10.5. (Oma)")
    kept(w, "Betreuung 7.5.: offen", "Betreuung 10.5.: Opa", member=M2)
    assert "inzwischen geändert, ich lasse es so: Fr 07.05., Mo 10.05." in say(w, "ja")
    assert "• Mo 10.05.: „Opa“\n\nGeklärt ist 1, offen 1." in say(w, "Betreuung")
    # and if the other one has entered a closure that was not there before
    say(w, "Kita zu: 13.5. (Oma), 14.5. (Oma)")
    kept(w, "Kita zu: 13.5. (Opa)", member=M2)
    assert "inzwischen geändert, ich lasse es so: Do 13.05." in say(w, "ja")
    assert "• Do 13.05.: „Opa“\n• Fr 14.05.: „Oma“\n" in say(w, "Betreuung")


def test_8b_the_institution_is_named_if_the_question_had_several(w: World) -> None:
    kept(w, "Kita zu: 7.5.", "Hort zu: 7.5.")
    say(w, "Betreuung 7.5.: Oma")
    kita = next(one.number for one in keep.closures(w.conn, M1, date(2027, 5, 7)) if one.name == "Kita")
    w.conn.execute("INSERT INTO cover (closure_id, day, who) VALUES (?, '2027-05-07', 'Opa')", (kita,))
    said = say(w, "ja")
    assert "Das hat sich inzwischen geändert, ich lasse es so: Fr 07.05. („Kita“)." in said and "Hort“)." not in said


@pytest.mark.parametrize(
    ("talk", "there"),
    [
        # who asked first has a closure that the other one's question did not know
        ("J Kita zu: 7.5. (Opa)|A Kita zu: 7.5.|A ja|A Betreuung 7.5.: Oma|J ja|A ja", "Opa"),
        ("A Kita zu: 7.5. (Opa)|J Kita zu: 7.5.|J ja|J Betreuung 7.5.: Oma|J ja|A ja", "Oma"),
        # two closures have this day, and only one of them has somebody
        ("A Kita zu: 7.5. (Opa), 7.5.|A ja|A Betreuung 7.5.: Oma|J Betreuung 7.5.: Opa|J ja|A ja", "Opa"),
        ("A Kita zu: 7.5., 7.5. (Opa)|A ja|A Betreuung 7.5.: Oma|J Betreuung 7.5.: offen|J ja|A ja", None),
        ("A Kita zu: 7.5. (Oma), 7.5.|A ja|A Betreuung 7.5.: Oma|J Betreuung 7.5.: offen|J ja|A ja", None),
    ],
)
def test_8b_in_all_closures_of_the_institution(w: World, talk: str, there: str | None) -> None:
    replies = [say(w, line[2:], member=M1 if line[0] == "A" else M2) for line in talk.split("|")]
    assert "Das hat sich inzwischen geändert, ich lasse es so: Fr 07.05." in replies[-1]
    assert not any("Das hat sich inzwischen geändert" in reply for reply in replies[:-1])
    shown = "\nDa ist noch niemand eingetragen.\n" if there is None else f"\n• Fr 07.05.: „{there}“\n"
    assert shown in say(w, "Betreuung")


# ---- 5-9: forgetting ---------------------------------------------------------------------------------------------


def test_9_forgetting_takes_the_days_and_who_was_there(w: World) -> None:
    kept(w, "Kita zu: 7.5., 10.5. (Oma)", "Betreuung 7.5.: Quastenflosser")
    first, second = (one.number for one in keep.closures(w.conn, M1, date(2027, 3, 1)))
    say(w, f"Vergiss {first}")
    say(w, "ja")
    assert say(w, "Betreuung").startswith("Kita zu, 1 Tag: Mo 10.05.\nDa ist: Mo 10.05. „Oma“\n")
    assert say(w, "Betreuung").endswith(f"Vergiss {second}.")
    assert "Quastenflosser" not in "\n".join(dump(w.conn))
