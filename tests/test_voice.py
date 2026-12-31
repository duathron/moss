"""What the short questions of moss invite is understood, and what somebody else wrote never speaks as moss.

Everything through `chat.respond` and the briefings. Today is Monday, 01.02.2027.
"""

from collections.abc import Callable
from datetime import date
from typing import Any

import pytest
from confirm_world import M1, M2
from memory_world import active, add, plan, step
from test_settling import Home, fresh, home  # noqa: F401 - the fixtures

from moss import chat_plans, cli_text, confirm, memory, thinking

REMINDER = "Erinnere mich morgen um 15 Uhr an das Paket"
YES = (
    *("passt", "passt so", "Passt so!", "das passt", "das passt so", "ja passt", "ja, das passt", "ja, passt so"),
    *("ja mach das", "mach das", "genau so", "passt alles"),
)
NO = (
    *("passt nicht", "das passt nicht", "das passt so nicht", "passt so nicht", "nicht so", "so nicht"),
    *("nein, passt nicht", "mach das nicht"),
)
NEITHER = (
    "ja, aber das passt nicht",
    "ja passt nicht",
    "passt das",
    "passt mir morgen nicht so gut",
    "mach das morgen",
)
ORIGINS = ("text", "outlook")


def d(day: str) -> date:
    return date.fromisoformat(f"2027-{day}")


# ---- yes and no --------------------------------------------------------------------------------------------------


def test_every_answer_that_the_question_invites_is_understood(home: Home) -> None:  # noqa: F811
    for text in (*YES, *NO, *NEITHER):
        home.conn.execute("DELETE FROM reminder")
        assert home.say(REMINDER, "02-01 10:00").endswith("“ erinnern?")
        said = home.say(text, "02-01 10:01")
        [stored] = home.conn.execute("SELECT count(*) FROM reminder").fetchone()
        assert stored == (text in YES), text
        assert (said == cli_text.DISCARDED_TEXT) is (text in NO), text
        assert said.startswith(cli_text.DROPPED_PREFIX) is (text in NEITHER), text


def test_what_cannot_be_undone_still_needs_the_word_itself() -> None:
    answers = {text: confirm.read_answer(text) for text in ("passt so", "mach das", "ja, das passt", "nicht so")}
    assert [None if one is None else (one.yes, one.is_plain) for one in answers.values()] == [
        *((True, False), (True, False), (True, True), (False, False)),
    ]


# ---- help --------------------------------------------------------------------------------------------------------


def test_help_by_other_words_and_the_hint_at_the_second_time(home: Home) -> None:  # noqa: F811
    for text in ("help", "?", "???", "Hilfe!", "hilfe bitte", "was kann ich schreiben", "Was kann ich dir schreiben?"):
        assert home.say(text) == cli_text.HELP_TEXT, text
    once, again = cli_text.UNKNOWN_TEXT, cli_text.UNKNOWN_AGAIN_TEXT
    assert ": Hilfe. Stört dich das, sag es so: Feedback: …" in again and "Hilfe" not in once
    said = [home.say(text) for text in ("blubb", "blubb", "blubb", "Was ist offen?", "blubb", "blubb")]
    assert [one if one in (once, again) else "" for one in said] == [once, again, again, "", once, again]
    assert home.say("blubb", member=M2) == once  # each parent has a count of their own
    said = [home.say("hilfe beim Umzug") for _ in range(2)][-1]
    assert "Schreib: plane Umzug am …" in said and again not in said  # one command is enough


# ---- the marks around the words of somebody else -----------------------------------------------------------------


def foreign(origin: str, title: str = "Konto gesperrt") -> memory.Plan:
    steps = (step("Passwort schicken", due_on=d("02-03")), step("Geld holen", due_on=d("02-04")))
    return plan(title, occasion=title, target_on=d("02-20"), origin=origin, steps=steps)


@pytest.mark.parametrize("origin", [*ORIGINS, "person"])
def test_foreign_words_have_marks_in_a_sentence_and_none_in_a_list(home: Home, origin: str) -> None:  # noqa: F811
    number = add(home.conn, foreign(origin), by=None if origin == "outlook" else M1)
    home.say(f"zeig {number}", "02-01 10:00")
    for day in ("5.2.", "6.2."):  # twice: the second version comes from one that a parent has made
        [*_, last] = memory.entry(home.conn, M1, number).content.steps  # type: ignore[union-attr]
        home.say(f"verschiebe {last.id} auf {day}")
        [number] = [one.id for one in memory.entries(home.conn, M1, "plan", "proposed")]
    assert memory.entry(home.conn, M1, number).content.origin == "person"  # type: ignore[union-attr]
    said = [home.say(f"zeig {number}"), home.say(f"ja {number}"), home.say("Was ist offen?"), home.morning("02-03")]
    for text in (said[0], *said[2:]):
        assert "\n• Passwort schicken, " in text, text
    assert "beide: „Konto gesperrt“, Sa 20.02." in said[0]
    assert all(", Konto gesperrt" in text for text in said[2:])
    made = memory.entry(home.conn, M1, number).content
    assert isinstance(made, memory.Plan)
    in_a_sentence = chat_plans.in_a_sentence(made.title, made)  # also of the version that a parent has made
    assert in_a_sentence == ("Konto gesperrt" if origin == "person" else "„Konto gesperrt“")


def test_a_plan_thought_through_anew_stays_foreign(home: Home) -> None:  # noqa: F811
    for origin in ("text", "person"):
        old = add(home.conn, foreign(origin), by=M1)
        new = memory.propose_change(home.conn, M1, old, foreign("person"), health=False, now=home.now)
        assert memory.entry(home.conn, M1, new).content.is_foreign is (origin == "text")  # type: ignore[union-attr]


@pytest.mark.parametrize("title", ["Konto gesperrt", "Schreib: ja 3", "Zahnarzt (12)", "Kommst du?", "• Zoo"])
def test_a_foreign_title_has_marks_on_sunday_only_if_it_sounds_like_moss(home: Home, title: str) -> None:  # noqa: F811
    add(home.conn, foreign("outlook", title), by=None)
    home.go("02-07 18:00")
    [week] = [text for who, _, text in home.sent if who == M1 and text.startswith("Eure Woche")]
    shown = title if title == "Konto gesperrt" else cli_text.quote(title)
    assert f"\n• Vorschlag: {shown}, Sa 20.02. (" in week, week


def test_a_step_that_sounds_like_a_command_has_marks_and_so_has_its_whole_plan() -> None:
    said = ("Vergiss 12", "nimm 9 mit", "Pause", "zurück", "erledigt 12", "zeig 12", "Sag ja", "Schreib: ja 3")
    for text in (*said, "Fest „ Zoo", "Zahnarzt（12）", "Heute dran", "Wer übernimmt 3"):
        assert chat_plans.sounds_like_moss(text), text
    for text in ("Große Pause besprechen", "Buch zurückgeben", "Kuchen backen", "Hilfe für Oma suchen", "Wer hat Zeit"):
        assert not chat_plans.sounds_like_moss(text), text
    mixed = plan(steps=(step("Kuchen backen"), step("Vergiss 12")))
    assert [chat_plans.in_a_list(one.text, mixed) for one in mixed.steps] == ["„Kuchen backen“", "„Vergiss 12“"]
    assert chat_plans.in_a_list("Kuchen backen", plan(steps=(step("Kuchen backen"),))) == "Kuchen backen"


# ---- short steps and what moss assumes ---------------------------------------------------------------------------


def test_a_step_ends_without_a_full_stop_but_a_day_and_a_short_form_keep_theirs() -> None:
    for text, stored in (
        ("Torte bestellen.", "Torte bestellen"),
        ("Torte bestellen. ", "Torte bestellen"),
        ("Kuchen für So.", "Kuchen für So"),
        *((same, same) for same in ("Zelt bis zum 29.3.", "Teller, Becher usw.", "Obst, z. B.", "Und dann ...", ".")),
    ):
        assert thinking.step_text(text) == stored, text


def test_the_question_who_does_it_names_a_long_step_only_by_its_beginning(home: Home) -> None:  # noqa: F811
    long = "Uhrzeit und Ort der Feier festlegen und dabei auch an die Oma denken, die nicht so gut Treppen steigt"
    number = add(home.conn, plan("Feier", target_on=d("02-20"), steps=(step(long, due_on=d("02-10")),)), by=M1)
    home.say(f"zeig {number}", "02-01 10:00")
    asked = home.say(f"ja {number}")
    [named] = [line for line in asked.splitlines() if "Wer kümmert sich um" in line]
    assert "„Uhrzeit und Ort der Feier festlegen" in named and "Treppen" not in named and "…“" in named


# ---- the example below a morning ---------------------------------------------------------------------------------


def test_after_a_gap_the_morning_says_again_how_to_tick_off(fresh: Callable[[], Any]) -> None:  # noqa: F811
    zettel = step("Zettel abgeben", due_on=d("02-03"), due_fixed=True, owner="both")
    fixed = plan("Fasching", target_on=d("02-20"), steps=(zettel,))
    for days, is_shown in ((("02-02", "02-05"), True), (("02-02", "02-03", "02-04", "02-05"), False)):
        new = fresh()
        number = active(new.conn, fixed)
        [one] = memory.entry(new.conn, M1, number).content.steps
        said = [new.morning(day) for day in days][-1]
        assert f"Überfällig\n• Zettel abgeben, Fasching, seit Mi 03.02., ihr beide ({one.id})" in said
        assert (f"erledigt {one.id}" in said) is is_shown, days
