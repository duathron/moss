"""Part W7-1: a step that waits for somebody, and what is due on the Monday after the week.

Today is Friday, 15 January 2027, 09:00. 17, 24 and 31 January are Sundays. Everything is read where a parent reads it:
in a reply or in a briefing that went out.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from llm_world import ScriptedClaude, make_engine
from memory_world import stock
from test_agenda import MINE, YOURS, add, at, d
from test_chat_away import END, away
from test_chat_load import one, parents, say, stored
from test_notify import Live

from moss import chat, keep, last_time, memory
from moss.channel import Inbound, NotSent
from moss.channels.cli import CLI_LOCAL

CRAFT = "wartet auf den Handwerker, bis"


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
    """All that this parent reads at these times."""
    live.sent.clear()
    live.go(*times)
    return "\n".join(text for who, _, text in live.sent if who == member)


def lines(text: str, number: int) -> list[str]:
    found = [line.removeprefix("Guten Morgen. ") for line in text.splitlines()]
    return [line for line in found if f"{number} „" in line]


def question(number: int, text: str, until: str, end: str = "Sonst steht es ab morgen wieder bei den offenen.") -> str:
    return (
        f"{number} „{text}“ sollte bis {until} ruhen, wartet auf „den Handwerker“. "
        f"Fertig: erledigt {number}. Weiter warten: {number} wartet bis … {end}"
    ).rstrip()


# ---- a suggestion rests ------------------------------------------------------------------------------------------


def test_it_rests_until_its_day_then_one_question_and_then_it_is_open(live: Live) -> None:
    tiles, beside = one(live.w, "Fliesen", "01-20", **MINE), one(live.w, "Farbe", "01-20", **MINE)
    assert say(live.w, f"{tiles} {CRAFT} 22.1.") == (
        f"{tiles} „Fliesen“ ruht bis Fr 22.01., wartet auf „den Handwerker“. Dann frage ich einmal nach. "
        "Das lest ihr beide."
    )
    for when in ("01-17 18:00", "01-20 06:45", "01-20 18:00"):  # the week, the morning, the question at six
        said = told(live, when)
        assert "Fliesen" not in said and "Farbe" in said, when
    said = told(live, "01-22 06:45")
    assert lines(said, tiles) == [question(tiles, "Fliesen", "Fr 22.01.")]
    assert lines(said, beside) == [f"Überfällig: {beside} „Farbe“ („Fest“), seit Mi 20.01., du"]
    assert "Fliesen" not in told(live, "01-22 18:00")
    for when in ("01-23 06:45", "01-24 06:45"):
        assert lines(told(live, when), tiles) == [f"Überfällig: {tiles} „Fliesen“ („Fest“), seit Mi 20.01., du"]
    assert f"Noch offen:\n{tiles} „Fliesen“" in told(live, "01-24 18:00")


def test_the_question_alone_is_worth_a_briefing(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-15", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert told(live, "01-21 06:45") == ""
    assert told(live, "01-22 06:45") == f"Guten Morgen. {question(tiles, 'Fliesen', 'Fr 22.01.')}"


def test_a_step_long_overdue_comes_back_in_the_morning(live: Live) -> None:
    old, plain = one(live.w, "Fliesen", "01-10", **MINE), one(live.w, "Farbe", "01-10", **MINE)
    say(live.w, f"{old} {CRAFT} 22.1.")
    told(live, "01-21 06:45", "01-22 06:45")
    found = [told(live, f"01-{day} 06:45") for day in (23, 26, 27)]
    assert [bool(lines(said, old)) for said in found] == [True, True, False]
    assert not any(lines(said, plain) for said in found)  # null control: counted from the old day


def test_a_sunday_brings_it_back_in_the_evening_among_the_open_ones(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 24.1.")
    assert question(tiles, "Fliesen", "So 24.01.") in told(live, "01-24 06:45")
    week = told(live, "01-24 18:00")
    assert "Noch offen:\n" + "\n".join(lines(week, tiles)) in week and len(lines(week, tiles)) == 1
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
    assert ("Überfällig: " + str(tiles) in said) is is_out
    assert f"Überfällig: {tiles} „Fliesen“" in told(live, "01-24 06:45")


def test_on_the_day_it_is_due_the_question_stands_for_the_one_at_six(live: Live) -> None:
    tiles, beside = one(live.w, "Fliesen", "01-22", **MINE), one(live.w, "Farbe", "01-22", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert question(tiles, "Fliesen", "Fr 22.01.") in told(live, "01-22 06:45")
    said = told(live, "01-22 18:00")
    assert f"Heute noch offen: {beside} " in said and "Fliesen" not in said


def test_a_question_that_comes_a_week_late_counts_from_its_morning(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 22.1.")
    assert question(tiles, "Fliesen", "Fr 22.01.") in told(live, "01-29 06:45")
    assert f"Überfällig: {tiles} „Fliesen“" in told(live, "01-30 06:45")


def test_a_step_due_later_says_when_it_is_its_turn(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-27", **MINE)
    assert "nach. Dran ist er am Mi 27.01. Das lest" in say(live.w, f"{tiles} {CRAFT} 22.1.")
    end = "Sonst ist es am Mi 27.01. dran."
    assert question(tiles, "Fliesen", "Fr 22.01.", end) in told(live, "01-22 06:45")
    assert told(live, "01-23 06:45") == ""
    assert f"Fällig: {tiles}" in told(live, "01-24 06:45", "01-25 06:45", "01-26 06:45", "01-27 06:45")


def test_nobody_is_asked_to_take_a_step_that_rests(live: Live) -> None:
    rests, free = one(live.w, "Fliesen", "01-26"), one(live.w, "Farbe", "01-26")
    say(live.w, f"{rests} {CRAFT} 22.1.")
    fixed = one(live.w, "Antrag", "01-26", due_fixed=True)
    say(live.w, f"{fixed} wartet bis 22.1.")
    week = told(live, "01-17 18:00")
    ends = f"{fixed} „Antrag“ („Fest“), bis Di 26.01., wartet bis Fr 22.01."
    assert f"Wer übernimmt das?\n{free} „Farbe“ („Fest“), bis Di 26.01.\n{ends}\n" in week and "Fliesen" not in week


# ---- a real deadline is told all the same ------------------------------------------------------------------------


def test_a_deadline_is_told_with_whom_it_waits_for(live: Live) -> None:
    due, rests = one(live.w, "Antrag", "01-20", due_fixed=True, **MINE), one(live.w, "Fliesen", "01-20", **MINE)
    assert "nach. Die Frist am Mi 20.01. melde ich trotzdem. Das lest" in say(live.w, f"{due} {CRAFT} 22.1.")
    say(live.w, f"{rests} {CRAFT} 22.1.")
    ends = ", wartet auf „den Handwerker“ bis Fr 22.01."
    assert f"Diese Woche:\nMi 20.01. {due} „Antrag“ („Fest“), du{ends}" in told(live, "01-17 18:00")
    said = told(live, "01-20 06:45")
    assert f"Fällig: {due} „Antrag“ („Fest“), du{ends}" in said and "Fliesen" not in said
    assert f"Heute noch offen: {due} „Antrag“ („Fest“){ends} Antworte" in told(live, "01-20 18:00")
    assert f"Überfällig: {due} „Antrag“ („Fest“), seit Mi 20.01., du{ends}" in told(live, "01-21 06:45")
    said = told(live, "01-22 06:45")
    assert lines(said, due) == [
        question(due, "Antrag", "Fr 22.01.", "").replace("Fertig:", "Frist war am Mi 20.01. Fertig:")
    ]
    assert lines(told(live, "01-23 06:45"), due) == [f"Überfällig: {due} „Antrag“ („Fest“), seit Mi 20.01., du"]


def test_a_deadline_on_the_day_of_the_question_stands_there_once(live: Live) -> None:
    due = one(live.w, "Antrag", "01-22", due_fixed=True, **YOURS)
    said = say(live.w, f"{due} {CRAFT} 22.1.")
    assert "Dann frage ich einmal bei „Jonas“ nach." in said
    live.go("01-22 06:45")
    [mine] = [text for who, _, text in live.sent if who == M1]
    [his] = [text for who, _, text in live.sent if who == M2]
    assert len(lines(his, due)) == 1 and "ruhen, wartet auf „den Handwerker“. Frist heute. Fertig" in his
    assert (
        mine.splitlines()[1] == f"Fällig: {due} „Antrag“ („Fest“), „Jonas“, wartet auf „den Handwerker“ bis Fr 22.01."
    )


# ---- what a parent types -----------------------------------------------------------------------------------------


def test_a_new_day_keeps_the_reason_and_a_new_reason_takes_its_place(live: Live) -> None:
    tiles = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{tiles} {CRAFT} 18.1.")
    told(live, "01-18 06:45")
    monday = say(live.w, f"{tiles} wartet bis Montag", when=at("01-18 09:00"))
    assert "Meinst du in einer Woche?" in monday and monday.endswith(f"Schreib: {tiles} wartet bis 25.01.")
    said = say(live.w, f"{tiles} wartet bis 25.01.", when=at("01-18 09:00"))
    assert said == f"{tiles} „Fliesen“ ruht bis Mo 25.01., wartet auf „den Handwerker“. Dann frage ich einmal nach."
    assert "sollte bis Mo 25.01. ruhen" in told(live, "01-25 06:45")  # it asks again
    said = say(live.w, f"{tiles} wartet bis Mittwoch auf die Lieferung", when=at("01-25 09:00"))
    assert "ruht bis Mi 27.01., wartet auf „die Lieferung“." in said


def test_a_present_is_no_reason_that_both_may_read(w: World) -> None:
    shared, own = one(w, "Schrank", "01-20"), one(w, "Kiste", "01-20", private=True)
    reason = "wartet auf das Geschenk für Jonas, bis Dienstag"
    said = say(w, f"{shared} {reason}")
    assert said.startswith("Das klingt nach einem Geschenk") and said.endswith(f"{shared} wartet bis 19.01.")
    assert "nur für mich" not in (said := say(w, f"{shared} wartet auf Post nur für mich, bis Dienstag"))
    assert "nichts gespeichert" in said and keep.waits(w.conn, M1) == {}
    said = say(w, f"{own} {reason}")
    assert "wartet auf „das Geschenk für Jonas“" in said and "beide" not in said
    assert own not in keep.waits(w.conn, M2)


def test_when_moss_is_not_sure_about_a_present_the_same_words_again_count(w: World) -> None:
    number = one(w, "Schrank", "01-20")
    text = f"{number} wartet auf das Geschenk von Paul, bis Dienstag"
    for other in (text.replace("Dienstag", "Mittwoch"), text):  # only the very same words
        assert say(w, other).startswith("Geht es um ein Geschenk") and keep.waits(w.conn, M1) == {}
    assert say(w, text).endswith("Das lest ihr beide.")


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("", "Bis wann? Schreib: {n} wartet auf …, bis …"),
        ("auf den Handwerker", "Bis wann? Schreib: {n} wartet auf den Handwerker, bis …"),
        ("auf Post, bis irgendwann", "Bis wann? Der Tag muss nach heute liegen. Schreib: {n} wartet auf Post, bis …"),
        ("auf Post, bis 14.1.", "Bis wann? Der Tag muss nach heute liegen. Schreib: {n} wartet auf Post, bis …"),
        ("bis heute", "Bis wann? Der Tag muss nach heute liegen. Schreib: {n} wartet bis …"),
        (
            "auf Post, bis Freitag",
            "Der Tag muss nach heute liegen. Meinst du in einer Woche? Schreib: {n} wartet auf Post, bis 22.01.",
        ),
        ("auf " + "x" * 61 + ", bis Dienstag", "Bitte kürzer, höchstens 60 Zeichen. Es hat sich nichts geändert."),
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
    assert isinstance(plan.content, memory.Plan) and f"Vorschlag {plan.id}" in said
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


# ---- together with the other commands ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "stays"),
    [("erledigt {n}", False), ("streiche {n}", False), ("verschiebe {n} auf 25.1.", False), ("Jonas {n}", True)],
)
def test_what_ends_the_waiting(live: Live, command: str, stays: bool) -> None:
    number = one(live.w, "Fliesen", "01-20", **MINE)
    say(live.w, f"{number} {CRAFT} 22.1.")
    if say(live.w, command.format(n=number)).endswith("Antworte ja oder nein."):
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
    assert [f"{n} „" in asked[M1] for n in (both, mine)] == [True, True]
    assert [f"{n} „" in asked[M2] for n in (both, mine)] == [True, False]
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
    assert "Fliesen" not in said and f"{fixed} „Antrag“ („Fest“), heute, du\n" in said
    assert f"{begun} „Zelt“ („Lager“), morgen, du, weil „Lager“ heute beginnt\n" in said
    assert f"{plain} „Farbe“, heute, dann Fr 22.01." in said and f"{until} „Regal“, morgen, dann Sa 23.01." in said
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
    assert f"auf Fr 22.01.: {inside} „Fliesen“ („Fest“)\n" in said and END in said
    assert not any(text in said for text in ("Regal", "Farbe", "Kabel"))
    assert f"nach deiner Reise ist es zu spät: {late} „Kuchen“ („Fest“), Mi 20.01.\n" in said
    away(w)
    assert set(keep.offers(w.conn, M2, d("01-15"))) == {late}
    assert (stored(w, inside).due_on, stored(w, plain).due_on) == (d("01-22"), d("01-14"))
    assert "Fliesen" not in told(live, "01-19 06:45", "01-20 06:45", "01-21 06:45")
    assert question(inside, "Fliesen", "Fr 22.01.") in told(live, "01-22 06:45")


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
    ends = f"Schon für Montag, 25.01.: {monday} „Turnbeutel packen“ („Fest“), du"
    assert f"Diese Woche:\nSo 24.01. {sunday} „Kuchen“ („Fest“), du\n\n{ends}\n" in said
    assert (said.count("Kuchen"), said.count("Turnbeutel"), said.count("Dienstagsding")) == (1, 1, 0)


def test_an_order_for_monday_and_a_step_that_nobody_has(live: Live) -> None:
    add(live.w, stock("Katzenfutter", amount=1000, counted_on=d("01-15"), per_day=50, lead_days=5, buffer_days=5))
    mine, free = one(live.w, "Turnbeutel", "01-25", **MINE), one(live.w, "Brotdose", "01-25")
    said = told(live, "01-17 18:00")
    assert f"Schon für Montag, 25.01.:\n{mine} „Turnbeutel“ („Fest“), du\n„Katzenfutter“ bestellen\n\n" in said
    assert f"Wer übernimmt das?\n{free} „Brotdose“ („Fest“), bis Mo 25.01." in said and said.count("Brotdose") == 1


def test_the_monday_of_a_week_told_late_and_over_the_new_year(live: Live) -> None:
    near, far = one(live.w, "Turnbeutel", "01-25", **MINE), one(live.w, "Schuhe", "02-01", **MINE)
    memory.set_marker(live.w.conn, f"weekly-{M1}", "2027-01-10")
    said = told(live, "01-18 18:00")
    assert f"Schon für Montag, 25.01.: {near} " in said and str(far) not in said
    late = one(live.w, "Ranzen", "2028-01-03", "2028-02-01", **MINE)
    assert f"Schon für Montag, 03.01.: {late} „Ranzen“" in told(live, "12-26 18:00")
