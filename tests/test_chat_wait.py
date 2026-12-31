"""Part W7-1: a step that waits for somebody, and what is due on the Monday after the week.

Today is Friday, 15 January 2027, 09:00. 17, 24 and 31 January are Sundays. Everything is read where a parent reads it:
in a reply or in a briefing that went out.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from confirm_world import M1, M2, World, under
from llm_world import ScriptedClaude, make_engine
from memory_world import stock
from test_agenda import MINE, YOURS, add, at, d
from test_chat_away import END, away
from test_chat_load import one, parents, say, stored
from test_notify import Live

from moss import chat, chat_forms, keep, last_time, memory
from moss.channel import Inbound, NotSent
from moss.channels.cli import CLI_LOCAL

CRAFT = "wartet auf den Handwerker, bis"
UNREAD = "Den Tag lese ich nicht, oder er ist schon vorbei. Schreib ihn zum Beispiel so:"
HOW = "Das habe ich nicht verstanden. Schreib jeden Schritt einzeln, so: {n} wartet auf …, bis …"


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    world = World(tmp_path)
    parents(world)
    yield Live(world)
    world.close()


@pytest.fixture
def w(live: Live) -> World:
    return live.w


def told(live: Live, *times: str, member: int = M1) -> str:
    """All that this parent reads at these times. Plans with one title have their number behind it, not told here."""
    live.sent.clear()
    live.go(*times)
    return re.sub(r"(, Fest), Plan \d+", r"\1", "\n".join(text for who, _, text in live.sent if who == member))


def lines(text: str, number: int) -> list[str]:
    """Every line about the thing with this number, without the bullet."""
    found = [line.removeprefix("Guten Morgen. ").removeprefix("• ") for line in text.splitlines()]
    return [line for line in found if f"({number})" in line]


def under_open(live: Live, when: str) -> str:
    return "\n".join(under(told(live, when), "Noch offen"))


def question(number: int, text: str, until: str, end: str = "Sonst steht es ab morgen wieder bei den offenen.") -> str:
    return (
        f"„{text}“ ({number}) sollte bis {until} ruhen, wartet auf „den Handwerker“. "
        f"Fertig: erledigt {number}. Noch nicht: {number} wartet bis … {end}"
    ).rstrip()


# ---- a suggestion rests ------------------------------------------------------------------------------------------


def test_it_rests_until_its_day_then_one_question_and_then_it_is_open(live: Live) -> None:
    tiles, beside = one(live.w, "Fliesen", "01-20", **MINE), one(live.w, "Farbe", "01-20", **MINE)
    assert say(live.w, f"{tiles} {CRAFT} 22.1.") == (
        f"„Fliesen“ ({tiles}) ruht bis Fr 22.01., wartet auf „den Handwerker“. Dann frage ich einmal nach. "
        "Das lest ihr beide."
    )
    for when in ("01-17 18:00", "01-20 06:45", "01-20 18:00"):  # the week, the morning, the question at six
        said = told(live, when)
        assert "Fliesen" not in said and "Farbe" in said, when
    said = told(live, "01-22 06:45")
    assert lines(said, tiles) == [question(tiles, "Fliesen", "Fr 22.01.")]
    assert lines(said, beside) == under(said, "Noch offen") == [f"Farbe, Fest, seit Mi 20.01., du ({beside})"]
    assert "Fliesen" not in told(live, "01-22 18:00")
    for when in ("01-23 06:45", "01-24 06:45"):
        assert f"Fliesen, Fest, seit Mi 20.01., du ({tiles})" in under(told(live, when), "Noch offen")
    assert under(told(live, "01-24 18:00"), "Noch offen")[0].startswith("Fliesen, Fest, ")


def test_the_question_alone_is_worth_a_briefing(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-15", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert told(live, "01-21 06:45") == ""
    assert told(live, "01-22 06:45") == f"Guten Morgen. {question(tiles, 'Fliesen', 'Fr 22.01.')}"


def test_a_step_long_overdue_comes_back_in_the_morning(live: Live) -> None:
    """For three mornings if its plan is over, and for every one if it is still ahead."""
    old, plain = (one(live.w, text, "01-10", "01-10", **MINE) for text in ("Fliesen", "Farbe"))
    ahead = one(live.w, "Leiter", "01-10", **MINE)
    live.w.conn.execute("UPDATE plan SET target_fixed = 0 WHERE target_on < '2027-02-01'")  # nobody asks after it
    for number in (old, ahead):
        say(live.w, f"{number} {CRAFT} 22.1.")
    told(live, "01-21 06:45", "01-22 06:45")
    found = [told(live, f"01-{day} 06:45") for day in (23, 26, 27)]
    assert [bool(lines(said, old)) for said in found] == [True, True, False]
    assert all(lines(said, ahead) for said in found)
    assert not any(lines(said, plain) for said in found)  # null control: counted from the old day


def test_a_sunday_brings_it_back_in_the_evening_among_the_open_ones(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 24.1.")
    assert question(tiles, "Fliesen", "So 24.01.") in told(live, "01-24 06:45")
    week = told(live, "01-24 18:00")
    assert under(week, "Noch offen") == lines(week, tiles) and len(lines(week, tiles)) == 1
    assert "Diese Woche" not in week


@pytest.mark.parametrize("is_out", [False, True])
def test_a_question_that_did_not_get_out_is_asked_the_next_morning(live: Live, is_out: bool) -> None:
    tiles, beside = one(live.w, "Fliesen", "01-20", **MINE), one(live.w, "Farbe", "01-22", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")

    def fails(member: int, text: str) -> None:
        if not is_out:
            raise NotSent("offline")

    live.before = fails
    live.go("01-22 06:45")
    live.before = lambda member, text: None
    said = told(live, "01-23 06:45")
    assert len(lines(said, tiles)) == len(lines(said, beside)) == 1
    assert ("sollte bis Fr 22.01. ruhen" in said) is not is_out
    assert (lines(said, tiles)[0] in under(said, "Noch offen")) is is_out
    assert lines(under_open(live, "01-24 06:45"), tiles) != []


def test_on_the_day_it_is_due_the_question_stands_for_the_one_at_six(live: Live) -> None:
    tiles, beside = one(live.w, "Fliesen", "01-22", **MINE), one(live.w, "Farbe", "01-22", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert question(tiles, "Fliesen", "Fr 22.01.") in told(live, "01-22 06:45")
    said = told(live, "01-22 18:00")
    assert lines(said, beside)[0].startswith("Heute noch offen: Farbe, ") and "Fliesen" not in said


def test_a_question_that_comes_a_week_late_counts_from_its_morning(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert question(tiles, "Fliesen", "Fr 22.01.") in told(live, "01-29 06:45")
    assert lines(under_open(live, "01-30 06:45"), tiles) != []


def test_a_step_due_later_says_when_it_is_its_turn(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-27", **MINE)
    assert "nach. Dran ist er am Mi 27.01. Das lest" in say(live.w, f"{tiles} {CRAFT} 22.1.")
    end = "Sonst ist es am Mi 27.01. dran."
    assert question(tiles, "Fliesen", "Fr 22.01.", end) in told(live, "01-22 06:45")
    assert told(live, "01-23 06:45") == ""
    assert f"{tiles}" in told(live, "01-24 06:45", "01-25 06:45", "01-26 06:45", "01-27 06:45")


def test_nobody_is_asked_to_take_a_step_that_rests(live: Live) -> None:
    rests, free = one(live.w, "Fliesen", "01-26"), one(live.w, "Farbe", "01-26")
    say(live.w, f"{rests} {CRAFT} 22.1.")
    fixed = one(live.w, "Antrag", "01-26", due_fixed=True)
    say(live.w, f"{fixed} wartet bis 22.1.")
    week = told(live, "01-17 18:00")
    ends = f"Antrag, Fest, bis Di 26.01., wartet bis Fr 22.01. ({fixed})"
    asks = f"Wer übernimmt {free} und {fixed}? Zum Beispiel: ich {free} oder Jonas {fixed}"
    assert under(week, "Das braucht euch noch") == [f"Farbe, Fest, bis Di 26.01. ({free})", ends, asks]
    assert "Fliesen" not in week


# ---- a real deadline is told all the same ------------------------------------------------------------------------


def test_a_deadline_is_told_with_whom_it_waits_for(live: Live) -> None:
    due, rests = one(live.w, "Antrag", "01-20", due_fixed=True, **MINE), one(live.w, "Fliesen", "01-20", **MINE)
    assert "nach. Die Frist am Mi 20.01. melde ich trotzdem. Das lest" in say(live.w, f"{due} {CRAFT} 22.1.")
    say(live.w, f"{rests} {CRAFT} 22.1.")
    ends = ", wartet auf „den Handwerker“ bis Fr 22.01."
    assert under(told(live, "01-17 18:00"), "Mittwoch, 20.01.") == [f"Antrag, Fest, du{ends} ({due})"]
    said = told(live, "01-20 06:45")
    assert f"Antrag, Fest, du{ends} ({due})" in said and "Fliesen" not in said
    assert lines(told(live, "01-20 18:00"), due) == [f"Heute noch offen: Antrag, Fest{ends} ({due})"]
    assert f"Antrag, Fest, seit Mi 20.01., du{ends} ({due})" in told(live, "01-21 06:45")
    said = told(live, "01-22 06:45")
    assert lines(said, due) == [
        question(due, "Antrag", "Fr 22.01.").replace("Fertig:", "Frist war am Mi 20.01. Fertig:")
    ]
    assert under(told(live, "01-23 06:45"), "Überfällig") == [f"Antrag, Fest, seit Mi 20.01., du ({due})"]


def test_a_deadline_long_over_comes_back_after_its_question(live: Live) -> None:
    due, plain = (one(live.w, text, "01-14", "01-14", due_fixed=True, **MINE) for text in ("Antrag", "Beitrag"))
    live.w.conn.execute("UPDATE plan SET target_fixed = 0 WHERE target_on < '2027-02-01'")  # nobody asks after it
    say(live.w, f"{due} {CRAFT} 22.1.")
    found = [told(live, f"01-{day} 06:45") for day in (18, 22, 23, 26, 27)]
    assert [bool(lines(said, due)) for said in found] == [False, True, True, True, False]
    assert not any(lines(said, plain) for said in found)  # null control: silent since the 17th


def test_the_week_says_whom_a_deadline_waits_for_wherever_it_stands(live: Live) -> None:
    late, today, monday = (one(live.w, "Antrag", day, due_fixed=True, **MINE) for day in ("01-15", "01-17", "01-25"))
    for number in (late, today, monday):
        say(live.w, f"{number} {CRAFT} 29.1.")
    ends = ", wartet auf „den Handwerker“ bis Fr 29.01."
    week = told(live, "01-17 18:00")
    for heading, number in (("Überfällig", late), ("Noch offen", today)):
        assert under(week, heading) == lines(week, number) and lines(week, number)[0].endswith(f"{ends} ({number})")
    [line] = lines(week, monday)
    assert under(week, "Schon für Montag, 25.01.") == [line] and line.endswith(f"{ends} ({monday})")


def test_a_deadline_on_the_day_of_the_question_stands_there_once(live: Live) -> None:
    due = one(live.w, "Antrag", "01-22", due_fixed=True, **YOURS)
    said = say(live.w, f"{due} {CRAFT} 22.1.")
    assert "Dann frage ich einmal bei Jonas nach." in said
    live.go("01-22 06:45")
    [mine] = [text for who, _, text in live.sent if who == M1]
    [his] = [text for who, _, text in live.sent if who == M2]
    assert len(lines(his, due)) == 1 and "ruhen, wartet auf „den Handwerker“. Frist heute. Fertig" in his
    assert lines(mine, due) == [f"Antrag, Fest, Jonas, wartet auf „den Handwerker“ bis Fr 22.01. ({due})"]


# ---- what a parent types -----------------------------------------------------------------------------------------


def test_a_new_day_keeps_the_reason_and_a_new_reason_takes_its_place(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 18.1.")
    told(live, "01-18 06:45")
    monday = say(live.w, f"{tiles} wartet bis Montag", when=at("01-18 09:00"))
    assert "Meinst du in einer Woche?" in monday and monday.endswith(f"Schreib: {tiles} wartet bis 25.01.")
    said = say(live.w, f"{tiles} wartet bis 25.01.", when=at("01-18 09:00"))
    assert said == f"„Fliesen“ ({tiles}) ruht bis Mo 25.01., wartet auf „den Handwerker“. Dann frage ich einmal nach."
    assert "sollte bis Mo 25.01. ruhen" in told(live, "01-25 06:45")  # it asks again
    live.w.conn.execute("DELETE FROM app_meta WHERE key = 'scrub_due'")
    said = say(live.w, f"{tiles} wartet bis Mittwoch auf die Lieferung", when=at("01-25 09:00"))
    assert live.w.conn.execute("SELECT count(*) FROM app_meta WHERE key = 'scrub_due'").fetchone() == (1,)
    assert "ruht bis Mi 27.01., wartet auf „die Lieferung“." in said


def test_a_present_is_no_reason_that_both_may_read(w: World) -> None:
    shared, own = one(w, "Schrank", "01-20"), one(w, "Kiste", "01-20", private=True)
    reason = "wartet auf das Geschenk für Jonas, bis Dienstag"
    said = say(w, f"{shared} {reason}")
    assert said.startswith("Das klingt nach einem Geschenk") and said.endswith(f"{shared} wartet bis 19.01.")
    assert "Gespeichert ist nichts." in said
    assert "nur für mich" not in (said := say(w, f"{shared} wartet auf Post nur für mich, bis Dienstag"))
    assert "nichts gespeichert" in said and keep.waits(w.conn, M1) == {}
    said = say(w, f"{own} {reason}")
    assert "wartet auf „das Geschenk für Jonas“" in said and "beide" not in said
    assert own not in keep.waits(w.conn, M2)
    [mine, his] = [say(w, "Was weißt du?", member=who) for who in (M1, M2)]
    assert "Wartet auf andere: 1 Schritt" in mine and "Wartet auf andere" not in his


def test_when_moss_is_not_sure_about_a_present_the_same_words_again_count(w: World) -> None:
    number = one(w, "Schrank", "01-20")
    text = f"{number} wartet auf das Geschenk von Paul, bis Dienstag"
    for other in (text.replace("Dienstag", "Mittwoch"), text):  # only the very same words
        assert say(w, other).startswith("Ist das ein Geschenk") and keep.waits(w.conn, M1) == {}
    assert say(w, text).endswith("Das lest ihr beide.")


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("", "Bis wann? Schreib: {n} wartet auf …, bis …"),
        ("auf den Handwerker", "Bis wann? Schreib: {n} wartet auf den Handwerker, bis …"),
        ("auf Post, bis irgendwann", f"{UNREAD} {{n}} wartet auf Post, bis 22.01."),
        ("auf Post, bis 14.1.", f"{UNREAD} {{n}} wartet auf Post, bis 22.01."),
        ("auf …, bis …", "Bis wann? Schreib: {n} wartet auf …, bis …"),
        ("auf …, bis irgendwann", f"{UNREAD} {{n}} wartet bis 22.01."),
        ("bis heute", "Bis wann? Der Tag muss nach heute liegen. Schreib: {n} wartet bis …"),
        (
            "auf Post, bis Freitag",
            "Der Tag muss nach heute liegen. Meinst du in einer Woche? Schreib: {n} wartet auf Post, bis 22.01.",
        ),
        (
            "auf " + "x" * 61 + ", bis Dienstag",
            "Das ist mir zu lang, höchstens 60 Zeichen gehen. Geändert habe ich nichts.",
        ),
    ],
)
def test_what_needs_another_word_stores_nothing(w: World, text: str, said: str) -> None:
    number = one(w, "Fliesen", "01-20", **MINE)
    assert say(w, f"{number} wartet {text}") == said.format(n=number)
    assert keep.waits(w.conn, M1) == {}


def test_a_day_after_the_plan_and_sixty_characters_are_stored(w: World) -> None:
    number = one(w, "Fliesen", "01-20", "01-21", **MINE)
    said = say(w, f"{number} wartet auf {'x' * 60}, bis 22.1.")
    assert "Das ist nach „Fest“ (Do 21.01.)." in said and number in keep.waits(w.conn, M1)


def test_a_number_that_cannot_wait_and_a_private_one_like_none(w: World) -> None:
    private, done = one(w, "Kette", "01-20", private=True), one(w, "Farbe", "01-20")
    say(w, f"erledigt {done}")
    [his, nobody] = [say(w, f"{n} {CRAFT} 22.1.", member=M2).replace(str(n), "N") for n in (private, 4711)]
    assert his == nobody and "Unter N finde ich keinen offenen Schritt." in his
    assert say(w, f"{done} {CRAFT} 22.1.") == "„Farbe“ ist schon erledigt."
    assert keep.waits(w.conn, M1) == {}
    assert "ruht bis" in say(w, f"{private} {CRAFT} 22.1.")  # null control: the own one


def test_a_step_of_an_open_proposal_waits_for_its_yes(w: World) -> None:
    said = say(w, "plane Feier am 5.2.: Fliesen bis 20.1.")
    [plan] = memory.entries(w.conn, M1, "plan", "proposed")
    assert isinstance(plan.content, memory.Plan) and f"({plan.id})\n" in said
    said = say(w, f"{plan.content.steps[0].id} {CRAFT} 22.1.")
    assert "noch nicht eingeplant" in said and f"Einplanen: ja {plan.id}." in said


@pytest.mark.parametrize(
    "text", ["4711 wartet auf Quastenflosser, bis Dienstag", "4711 wartet noch auf Quastenflosser"]
)
def test_no_such_sentence_goes_to_claude(w: World, text: str) -> None:
    claude = ScriptedClaude()
    [out] = chat.respond(
        w.conn,
        M1,
        Inbound(CLI_LOCAL, text),
        at("01-15 09:00"),
        engine=make_engine(claude, wall_start=at("01-15 09:00")).engine,
    )
    assert claude.reads == 0 and "4711" in out.text


NEARLY = (
    "{n} Kette wartet auf Quastenflosser, bis Dienstag",
    "{n} „Kette“ wartet noch auf Quastenflosser",
    "{n} „Farbe“ wartet auf Quastenflosser, bis Dienstag",  # another step than the number says
    "{n} Kette fürs neue Rad wartet auf Quastenflosser",
    "Privat: {n} wartet auf Quastenflosser, bis Dienstag",
    "Nur für mich: {n} Kette wartet auf Quastenflosser",
    "Bei {n} warten wir auf Quastenflosser",
    "Fliesen {n} wartet auf Quastenflosser",
    "Aufgabe {n} wartet auf Quastenflosser, bis Dienstag",
    "Wir warten bei {n} auf Quastenflosser",
    "warte {n} auf Quastenflosser",
    "warten bei {n} auf Quastenflosser",
    "{n}wartet auf Quastenflosser",
    "0{n} wartet auf Quastenflosser",
    "{n} kann bis Freitag warten",
    "{n} wartet nicht mehr auf Post sondern auf Quastenflosser",
    "{n} wartett auf Quastenflosser",
    "{n} Kette warted auf Quastenflosser",
    "{n} warten auf Quastenflosser",
)
SEVERAL = (
    "{n} wartet auf Post und 5 auf Quastenflosser, bis Dienstag",
    "{n} wartet auf Post, bis Dienstag, 5 wartet auf Quastenflosser, bis Mittwoch",
    "{n} wartet auf Post, bis Dienstag\n5 wartet auf Quastenflosser, bis Mittwoch",
    "{n} wartet auf Post, 5 auch, bis Dienstag",
    "{n} wartet bis Dienstag auf Post und 5 auf Quastenflosser",
    "{n} wartet auf Post, bis sie da ist, bis Dienstag",
    "{n} wartet auf Post, bis Dienstag und 5 auf Quastenflosser",
)


@pytest.mark.parametrize("texts", [NEARLY, SEVERAL])
def test_what_is_nearly_the_form_stores_nothing_and_stays_here(w: World, texts: tuple[str, ...]) -> None:
    number, claude = one(w, "Kette", "01-20", **MINE), ScriptedClaude()
    engine = make_engine(claude, wall_start=at("01-15 09:00")).engine
    for text in texts:
        message = Inbound(CLI_LOCAL, text.format(n=number))
        [out] = chat.respond(w.conn, M1, message, at("01-15 09:00"), engine=engine)
        assert out.text == HOW.format(n=number), text
    assert claude.reads == 0 and keep.waits(w.conn, M1) == {}


def test_an_ordinary_sentence_is_not_nearly_the_form() -> None:
    for text in (
        "3 Kinder warten auf den Bus",
        "3 freunde warten auf uns",
        "die 2 großen warten draußen",
        "8 warten schon",
        "2 müssen noch auf ihre Eltern warten",
        "Den 14. warten wir ab",
        "warte 5 Minuten",
        "wir warten seit 4 Wochen auf den Handwerker",
        "Wir warten bei 4 Grad auf den Bus",
        "Um 4 wartet Oma auf uns",
        "4 Uhr wartet Oma auf uns",
        "3 Wochen wartet Jonas schon auf den Brief",
        "1 Kind wartet auf uns",
        "3 Kinder kommen, Oma wartet auf uns",
        "Klasse 4 wartet auf die Zeugnisse",
    ):
        assert chat_forms.read(text, M1, int(at("01-15 09:00").timestamp())) is None, text


def test_the_name_of_the_step_may_stand_beside_its_number(w: World) -> None:
    number = one(w, "Kette kaufen", "01-20", **MINE)
    assert f"„Kette kaufen“ ({number}) ruht bis Fr 22.01." in say(w, f"{number} „Kette kaufen“ {CRAFT} 22.1.")
    assert keep.waits(w.conn, M1)[number].reason == "den Handwerker"


def test_it_waits_no_longer(live: Live) -> None:
    w = live.w
    tiles, later = one(w, "Fliesen", "01-10", **MINE), one(w, "Farbe", "01-27")
    private = one(w, "Kette", "01-20", private=True)
    for number in (tiles, later, private):
        say(w, f"{number} {CRAFT} 29.1.")
    marked = "SELECT count(*) FROM app_meta WHERE key = 'scrub_due'"
    w.conn.execute("DELETE FROM app_meta WHERE key = 'scrub_due'")
    [his, nobody] = [say(w, f"{n} wartet nicht mehr", member=M2).replace(str(n), "N") for n in (private, 4711)]
    assert not keep.end_wait(w.conn, M2, private, int(at("01-15 09:00").timestamp()))
    assert his == nobody and keep.waits(w.conn, M1)[private].reason == "den Handwerker"
    assert w.conn.execute(marked).fetchone() == (0,)
    assert say(w, f"{tiles} wartet nicht mehr") == f"„Fliesen“ ({tiles}) wartet nicht mehr und ist wieder offen."
    assert w.conn.execute(marked).fetchone() == (1,)
    assert say(w, f"{later} wartet nicht mehr auf den Handwerker").endswith("wieder offen. Dran ist er am Mi 27.01.")
    assert w.conn.execute("SELECT count(*) FROM step_wait WHERE reason IS NOT NULL").fetchone() == (1,)
    said = told(live, "01-16 06:45")  # overdue for long, and still it is back
    assert under(said, "Noch offen") == [f"Fliesen, Fest, seit So 10.01., du ({tiles})"]
    free = one(w, "Regal", "01-20", **MINE)
    assert "wartet auf niemanden. Geändert habe ich nichts." in say(w, f"{free} wartet nicht mehr")


# ---- together with the other commands ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "stays"),
    [("erledigt {n}", False), ("streiche {n}", False), ("verschiebe {n} auf 25.1.", False), ("Jonas {n}", True)],
)
def test_what_ends_the_waiting(live: Live, command: str, stays: bool) -> None:
    number = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{number} {CRAFT} 22.1.")
    if say(live.w, command.format(n=number)).endswith("?"):
        say(live.w, "ja")
    assert (number in keep.waits(live.w.conn, M1)) is stays
    asks = "sollte bis Fr 22.01. ruhen"
    assert asks not in told(live, "01-22 06:45")
    assert (asks in "\n".join(text for who, _, text in live.sent if who == M2)) is stays


def test_who_is_asked(live: Live) -> None:
    both, mine = one(live.w, "Fliesen", "01-20", owner="both"), one(live.w, "Farbe", "01-20", **MINE)
    left = one(live.w, "Regal", "01-20", **YOURS)
    for number in (both, mine):
        say(live.w, f"{number} {CRAFT} 22.1.")
    say(live.w, f"{left} {CRAFT} 23.1.")
    live.go("01-22 06:45")
    asked = {who: text for who, _, text in live.sent}
    assert [f"“ ({n}) sollte" in asked[M1] for n in (both, mine)] == [True, True]
    assert [f"“ ({n}) sollte" in asked[M2] for n in (both, mine)] == [True, False]
    live.w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert question(left, "Regal", "Sa 23.01.") in told(live, "01-23 06:45")


def test_a_full_day_leaves_out_what_waits_longer(w: World) -> None:
    longer, until, plain = (one(w, text, "01-15", **MINE) for text in ("Fliesen", "Regal", "Farbe"))
    say(w, f"{longer} {CRAFT} 17.1.")
    say(w, f"{until} {CRAFT} 16.1.")
    fixed = one(w, "Antrag", "01-15", due_fixed=True, **MINE)
    begun = one(w, "Zelt", "01-15", "01-15", title="Lager", end_on=d("01-18"), **MINE)
    say(w, f"{fixed} {CRAFT} 22.1.")
    say(w, f"{begun} {CRAFT} 16.1.")
    said = say(w, "Land unter")
    assert "Fliesen" not in said and f"Antrag, Fest, heute, du ({fixed})\n" in said
    assert f"Zelt, Lager, morgen, du, weil „Lager“ heute beginnt ({begun})\n" in said
    assert f"Farbe, heute, dann Fr 22.01. ({plain})" in said and f"Regal, morgen, dann Sa 23.01. ({until})" in said
    say(w, "ja")
    assert keep.waits(w.conn, M1)[until].until == stored(w, until).due_on == d("01-23")
    assert keep.waits(w.conn, M1)[longer].until == d("01-17") and stored(w, longer).due_on == d("01-15")


def test_a_journey_takes_the_waiting_along(live: Live) -> None:
    w = live.w
    inside, longer, plain = (one(w, text, "01-14", **MINE) for text in ("Fliesen", "Regal", "Farbe"))
    say(w, f"{inside} {CRAFT} 20.1.")
    say(w, f"{longer} {CRAFT} 23.1.")
    late, later = one(w, "Kuchen", "01-14", "01-21", **MINE), one(w, "Kabel", "01-27", **MINE)
    for number in (late, later):
        say(w, f"{number} {CRAFT} 20.1.")
    said = say(w, "Ich bin Dienstag bis Donnerstag weg")
    assert f"auf Fr 22.01.: Fliesen, Fest ({inside})\n" in said and END in said
    assert not any(text in said for text in ("Regal", "Farbe", "Kabel"))
    assert f"nach deiner Reise ist es zu spät: Kuchen, Fest, Mi 20.01. ({late})\n" in said
    away(w)
    assert set(keep.offers(w.conn, M2, d("01-15"))) == {late}
    assert (stored(w, inside).due_on, stored(w, plain).due_on) == (d("01-22"), d("01-14"))
    assert "Fliesen" not in told(live, "01-19 06:45", "01-20 06:45", "01-21 06:45")
    assert "ruht bis" in say(w, f"{late} {CRAFT} 26.1.")
    assert keep.offers(w.conn, M2, d("01-15")) == {}  # what waits for somebody is offered no longer
    assert question(inside, "Fliesen", "Fr 22.01.") in told(live, "01-22 06:45")


@pytest.mark.parametrize("ask", ["Land unter", "Ich bin heute bis Donnerstag weg"])
def test_a_yes_moves_no_waiting_that_has_changed_since_the_question(w: World, ask: str) -> None:
    changed, begun, ended, same = (one(w, text, "01-15", **MINE) for text in ("Fliesen", "Farbe", "Regal", "Kabel"))
    for number in (changed, ended, same):
        say(w, f"{number} {CRAFT} 16.1.")
    listed = say(w, ask)
    assert all(f"({n})" in listed for n in (changed, begun, ended, same))
    for number, day in ((changed, "19.1."), (begun, "18.1.")):  # Jonas, before the yes
        assert "ruht bis" in say(w, f"{number} {CRAFT} {day}", member=M2)
    assert "wieder offen" in say(w, f"{ended} wartet nicht mehr", member=M2)
    say(w, "ja")
    waits = keep.waits(w.conn, M1)
    assert (waits[changed].until, waits[begun].until) == (d("01-19"), d("01-18"))
    assert [stored(w, n).due_on for n in (changed, begun, ended)] == [d("01-15")] * 3
    assert waits[same].until == stored(w, same).due_on > d("01-16")  # null control


def test_waiting_does_not_count_as_moved(w: World) -> None:
    waits, moves = one(w, "Fliesen", "01-20", **MINE), one(w, "Farbe", "01-20", title="Bad", **MINE)
    say(w, f"{waits} {CRAFT} 22.1.")
    say(w, f"verschiebe {moves} auf 22.1.")
    for number in (waits, moves):
        say(w, f"erledigt {number}")
    found = {step.id: step.moved for occasion in last_time.occasions(w.conn) for step in occasion.steps}
    assert found == {waits: 0, moves: 1}


# ---- what is due on the Monday after the week --------------------------------------------------------------------


def test_the_week_names_what_is_due_on_the_monday_after_it(live: Live) -> None:
    sunday, monday = one(live.w, "Kuchen", "01-24", **MINE), one(live.w, "Turnbeutel packen", "01-25", **MINE)
    one(live.w, "Dienstagsding", "01-26", **MINE)
    said = told(live, "01-17 18:00")
    ends = f"Schon für Montag, 25.01.\n• Turnbeutel packen, Fest, du ({monday})"
    assert f"Sonntag, 24.01.\n• Kuchen, Fest, du ({sunday})\n\n{ends}\n" in said
    assert (said.count("Kuchen"), said.count("Turnbeutel"), said.count("Dienstagsding")) == (1, 1, 0)


def test_an_order_for_monday_and_a_step_that_nobody_has(live: Live) -> None:
    add(live.w, stock("Katzenfutter", amount=1000, counted_on=d("01-15"), per_day=50, lead_days=5, buffer_days=5))
    mine, free = one(live.w, "Turnbeutel", "01-25", **MINE), one(live.w, "Brotdose", "01-25")
    said = told(live, "01-17 18:00")
    assert under(said, "Schon für Montag, 25.01.") == [f"Turnbeutel, Fest, du ({mine})", "Katzenfutter bestellen"]
    asks = f"Wer übernimmt {free}? Zum Beispiel: ich {free} oder Jonas {free}"
    assert under(said, "Das braucht euch noch") == [f"Brotdose, Fest, bis Mo 25.01. ({free})", asks]
    assert said.count("Brotdose") == 1


def test_the_monday_of_a_week_told_late_and_over_the_new_year(live: Live) -> None:
    near, far = one(live.w, "Turnbeutel", "01-25", **MINE), one(live.w, "Schuhe", "02-01", **MINE)
    memory.set_marker(live.w.conn, f"weekly-{M1}", "2027-01-10")
    said = told(live, "01-18 18:00")
    assert under(said, "Schon für Montag, 25.01.") == lines(said, near) != [] and lines(said, far) == []
    one(live.w, "Ranzen", "2028-01-03", "2028-02-01", **MINE)
    assert under(told(live, "12-26 18:00"), "Schon für Montag, 03.01.")[0].startswith("Ranzen, ")
