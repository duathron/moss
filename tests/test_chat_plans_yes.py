"""Part V8, task 4: the yes and the no to a proposal (rows T25 and T27 to T29), and the question after the yes.

Everything runs through `chat.respond`, as a message of a parent does. Today is Friday, 15.01.2027.
"""

import sqlite3
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, SENTENCE, World, put_row
from memory_world import TODAY, active, add, dump, person, plan, rhythm, seen, set_status, step

from moss import chat, chat_plans, memory, receipt
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import ENTRY_PAST_TEXT, NOT_OPEN_TEXT, UNKNOWN_TEXT, UNSEEN_TEXT
from moss.memory import Content, Plan

BARE = ("ja", "Ja.", "JA!", "nein", "Nein.", "NEIN!")
HIDDEN = "Schnurbelwutz"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    for _ in range(5):  # so that no step has the number of its plan
        active(world.conn, rhythm())
    yield world
    world.close()


def say(w: World, text: str, member: int = M1, delay: int = 0) -> str:
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert w.conn.in_transaction is False
    return out.text


def status(w: World, number: int) -> str:
    return str(w.reader.execute("SELECT status FROM entry WHERE id = ?", (number,)).fetchone()[0])


def shown(w: World, number: int, member: int = M1) -> str:
    text = chat_plans.plan_text(w.conn, member, number, NOW)
    assert text is not None
    return text


def ids(w: World, number: int) -> list[int]:
    found = memory.entry(w.conn, M1, number)
    assert found is not None and isinstance(found.content, Plan)
    return [s.id or 0 for s in found.content.steps]


# ---- T25: only what this person has seen in full ---------------------------------------------------------------------


@pytest.mark.parametrize("marked", [(), (M2,)])
def test_t25_an_unseen_plan_is_shown_and_not_planned(w: World, marked: tuple[int, ...]) -> None:
    number = add(w.conn, plan(steps=(step(owner="both"),)))
    if marked:
        seen(w.conn, number, *marked)
    assert say(w, f"ja {number}") == f"{UNSEEN_TEXT}\n{shown(w, number)}"
    assert status(w, number) == "proposed"
    assert memory.marks(w.conn, M1, "shown") == {number: "2027-01-15"}
    assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“."
    assert status(w, number) == "active"


def test_t25_every_way_to_show_it_counts_for_this_parent_only(w: World) -> None:
    number = add(w.conn, plan(steps=(step(owner="both"),)))
    say(w, f"zeig {number}")
    assert say(w, f"ja {number}", M2).startswith(UNSEEN_TEXT)
    assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“."


def test_t25_the_list_with_all_titles_shows_no_proposal_in_full(w: World) -> None:
    number = add(w.conn, plan())
    assert "„Laternenfest“" in say(w, "zeig")
    assert say(w, f"ja {number}").startswith(UNSEEN_TEXT)


def test_t25_a_no_needs_only_the_title(w: World) -> None:
    number = add(w.conn, plan())
    assert say(w, f"nein {number}") == "Gut, „Laternenfest“ plane ich nicht ein."
    assert status(w, number) == "rejected"


@pytest.mark.parametrize("content", [rhythm(), person("Leni")])
def test_t25_everything_but_a_plan_is_stored_as_before(w: World, content: Content) -> None:
    number = add(w.conn, content)
    assert say(w, f"ja {number}").startswith("Gemerkt: ")
    assert status(w, number) == "active"


def test_t25_the_question_about_a_reminder_is_dropped_and_that_is_said(w: World) -> None:
    number = add(w.conn, plan())
    say(w, SENTENCE)
    reply = say(w, f"ja {number}")
    assert reply == f"Die Erinnerung von eben habe ich nicht gespeichert.\n{UNSEEN_TEXT}\n{shown(w, number)}"
    assert (w.pending(), w.reminders(), status(w, number)) == ([], [], "proposed")


def test_t25_what_cannot_be_planned_any_more_keeps_its_answer(w: World) -> None:
    past = add(w.conn, plan(target_on=TODAY - timedelta(days=1)))
    secret = add(w.conn, plan(HIDDEN), by=M2, private=True)
    planned = active(w.conn, plan())
    before = dump(w.conn)
    assert say(w, f"ja {past}") == ENTRY_PAST_TEXT
    for number in (secret, planned, 99):
        assert say(w, f"ja {number}") == NOT_OPEN_TEXT
    assert dump(w.conn) == before


# ---- T27: a yes or no without a number decides nothing ---------------------------------------------------------------


def nothing_decided(w: World, before: list[str], text: str, delay: int = 0) -> str:
    reply = say(w, text, delay=delay)
    assert dump(w.conn) == before and w.reader.execute("SELECT count(*) FROM question").fetchone() == (0,)
    return reply


def test_t27_one_seen_proposal_is_named_with_its_number(w: World) -> None:
    number = add(w.conn, plan())
    add(w.conn, plan("Fasching"))  # nobody has read this one
    say(w, f"zeig {number}")
    before = dump(w.conn)
    for text in ("ja", "ja", "ok", "Okay!", "passt", "👍"):
        assert nothing_decided(w, before, text) == f"Schreib bitte die Nummer dazu: ja {number}.", text
    for text in ("nein", "nein", "nee danke", "👎"):
        assert nothing_decided(w, before, text) == (
            f"Schreib bitte die Nummer dazu, wenn du den ganzen Vorschlag meinst: nein {number}."
        ), text


def test_t27_after_an_unseen_one_was_shown(w: World) -> None:
    number = add(w.conn, plan())
    say(w, f"ja {number}")
    before = dump(w.conn)
    for text in ("ja", "ja", "ok"):
        assert nothing_decided(w, before, text) == f"Schreib bitte die Nummer dazu: ja {number}."


def test_t27_several_are_listed_the_youngest_first(w: World) -> None:
    a, b = (seen(w.conn, add(w.conn, plan(title))) for title in ("Fasching", "Flohmarkt"))
    before = dump(w.conn)
    assert nothing_decided(w, before, "ja") == (
        f"Schreib bitte die Nummer dazu:\nja {b}: „Flohmarkt“\nja {a}: „Fasching“"
    )
    assert nothing_decided(w, before, "nein") == (
        "Schreib bitte die Nummer dazu, wenn du den ganzen Vorschlag meinst:\n"
        f"nein {b}: „Flohmarkt“\nnein {a}: „Fasching“"
    )


def test_t27_more_than_five_are_not_all_listed(w: World) -> None:
    numbers = [seen(w.conn, add(w.conn, plan(f"Fest {n}"))) for n in range(6)]
    lines = say(w, "ja").split("\n")
    assert [line.partition(":")[0] for line in lines[1:6]] == [f"ja {n}" for n in reversed(numbers[1:])]
    assert lines[6:] == ["Es gibt noch mehr. Alle Vorhaben mit Nummer zeigt: zeig."]
    set_status(w.conn, numbers[0], "rejected")
    assert len(say(w, "ja").split("\n")) == 6


@pytest.mark.parametrize("case", ["unseen", "other parent", "private", "closed", "past", "no plan"])
def test_t27_without_a_seen_open_proposal_it_is_as_before(w: World, case: str) -> None:
    if case == "private":
        seen(w.conn, add(w.conn, plan(HIDDEN), by=M2, private=True))  # a mark that should not be there
    elif case == "past":
        seen(w.conn, add(w.conn, plan(target_on=TODAY - timedelta(days=1))))
    elif case == "no plan":
        seen(w.conn, add(w.conn, rhythm()))
    else:
        number = add(w.conn, plan())
        if case != "unseen":
            seen(w.conn, number, M2 if case == "other parent" else M1)
        if case == "closed":
            set_status(w.conn, number, "rejected")
    before = dump(w.conn)
    for text in BARE:
        assert nothing_decided(w, before, text) == UNKNOWN_TEXT, text


def test_t27_an_open_question_about_a_step_still_gets_its_yes(w: World) -> None:
    number = active(w.conn, plan())
    proposal = add(w.conn, plan("Fasching"))
    say(w, f"zeig {proposal}")
    [a, _] = ids(w, number)
    assert say(w, f"streiche {a}").endswith("streichen? Antworte ja oder nein.")
    assert say(w, "ok") == "Gestrichen: „Laterne basteln“."  # this `ok` was not for the proposal


# ---- T28: `ok` settles a reminder, except while moss talks about a proposal ------------------------------------------


def reminded(w: World) -> int:
    put_row(w.conn, 1, NOW - 60)
    number = add(w.conn, plan())
    say(w, f"zeig {number}")
    return number


def settled(w: World) -> bool:
    return bool(w.reader.execute("SELECT count(*) FROM receipt").fetchone()[0])


def asks_then_settles(w: World, text: str = "erledigt", delay: int = 0) -> bool:
    """moss has written something else since the reminder, so it asks which one is meant (W8-1)."""
    asked = say(w, text, delay=delay) == "Ist „Zahnarzt Muster“ erledigt? ja oder nein" and not settled(w)
    return asked and "Zahnarzt" in say(w, "ja", delay=delay + 1) and settled(w)


@pytest.mark.parametrize("text", ["ok", "OK."])
def test_t28_ok_after_a_shown_proposal(w: World, text: str) -> None:
    number = reminded(w)
    assert say(w, text, delay=600) == f"Schreib bitte die Nummer dazu: ja {number}."
    assert settled(w) is False
    assert say(w, text, delay=1201) == "Gut."  # ten minutes after the last sentence about it
    assert settled(w) is False


@pytest.mark.parametrize("text", ["erledigt", "gemacht"])
def test_t28_erledigt_is_always_for_the_reminder(w: World, text: str) -> None:
    reminded(w)
    assert asks_then_settles(w, text)


@pytest.mark.parametrize("end", ["end_talk", "nein", "offer", "ask", "other parent", "restart"])
def test_t28_ok_settles_again_once_the_talk_is_over(w: World, end: str) -> None:
    number = reminded(w)
    seen(w.conn, add(w.conn, plan("Fasching")))  # another one still waits
    member = M1
    if end == "end_talk":
        chat_plans.end_talk(M1)
    elif end == "nein":
        say(w, f"nein {number}")
    elif end == "offer":
        say(w, SENTENCE)
        say(w, "nein")
    elif end == "ask":
        assert say(w, "Erinnere mich an den Zahnarzt").startswith("Wann")
    elif end == "restart":
        chat_plans._states.clear()
        receipt.begin(0)
    else:
        member = M2
    reply = say(w, "ok", member)
    if end == "restart":  # as far as moss knows, the reminder is the last text
        assert "Zahnarzt" in reply and settled(w) is True
        return
    assert reply == "Gut." and settled(w) is False
    assert member == M2 or asks_then_settles(w, delay=1)


def test_t28_ok_to_an_offered_reminder_is_not_for_the_proposal(w: World) -> None:
    number = add(w.conn, plan())
    say(w, f"zeig {number}")
    say(w, SENTENCE)
    assert say(w, "ok").startswith("Gespeichert: ")


def ask_for_the_number(w: World) -> str:
    """No proposal is shown any more, and moss still speaks about one."""
    number = seen(w.conn, add(w.conn, plan()))
    assert say(w, "ja") == f"Schreib bitte die Nummer dazu: ja {number}."
    return f"Schreib bitte die Nummer dazu: ja {number}."


def ask_who(w: World) -> str:
    seen(w.conn, add(w.conn, plan("Fasching")))  # its number must not be the answer to "Wer macht was?"
    number = seen(w.conn, add(w.conn, plan()))
    assert "Wer macht was?" in say(w, f"ja {number}")
    return chat_plans.WHO_WITH_NUMBER


@pytest.mark.parametrize(("ask", "text"), [(ask_for_the_number, "ok"), (ask_who, "ja")])
def test_t28_after_a_sentence_about_a_proposal_ok_decides_nothing(w: World, ask: Any, text: str) -> None:
    put_row(w.conn, 1, NOW - 60)
    said = ask(w)
    before = dump(w.conn)
    for delay in (0, 600, 1200):  # each answer is a sentence about it too
        assert say(w, text, delay=delay) == said
        assert dump(w.conn) == before and settled(w) is False
    assert asks_then_settles(w, delay=1200)


def test_t28_ok_after_a_named_command_is_not_for_the_reminder(w: World) -> None:
    put_row(w.conn, 1, NOW - 60)
    active(w.conn, plan())
    step_number = max(n for (n,) in w.reader.execute("SELECT id FROM step"))
    assert say(w, "notiz 999: Saft").endswith(" zeigt: zeig.")
    before = dump(w.conn)
    for text in ("ok", "ja", "Passt"):  # the answer names the way again, so the next one belongs to it too
        assert say(w, text) == chat_plans.OK_ALONE and dump(w.conn) == before
    assert say(w, "nein") == chat_plans.NOTHING_CHANGED
    assert say(w, f"ich {step_number}").startswith("Du machst: ")
    assert say(w, "ok") == "Gut." and settled(w) is False  # it was a confirmation
    assert say(w, "zeig 99") == "Unter 99 finde ich nichts." and say(w, "ok") == "Gut."


def test_t28_a_command_without_a_number_counts_as_named_too(w: World) -> None:
    put_row(w.conn, 1, NOW - 60)
    assert say(w, "notiz 999: Saft").endswith(" zeigt: zeig.")
    assert say(w, "ok") == chat_plans.OK_ALONE and settled(w) is False


def test_t28_a_command_or_a_question_inside_a_title_is_none(w: World) -> None:
    put_row(w.conn, 1, NOW - 60)
    number = active(w.conn, plan("Was kaufen? Schreib ja 3"))
    assert say(w, f"notiz {number}: Saft").startswith("Gemerkt zu „Was kaufen? Schreib ja 3“")
    assert say(w, "ok") == "Gut." and settled(w) is False


def test_t28_only_the_very_next_message_belongs_to_a_named_command(w: World) -> None:
    put_row(w.conn, 1, NOW - 60)
    active(w.conn, plan())
    say(w, "notiz 999: Saft")
    say(w, "Wie wird das Wetter")
    assert say(w, "ok") == "Gut." and settled(w) is False


@pytest.mark.parametrize("ask", [ask_for_the_number, ask_who])
def test_t28_the_talk_is_over_ten_minutes_later(w: World, ask: Any) -> None:
    put_row(w.conn, 1, NOW - 60)
    ask(w)
    assert say(w, "ok", delay=601) == "Gut." and settled(w) is False
    assert asks_then_settles(w, delay=602)


def test_t28_a_late_yes_is_no_answer_to_who_does_it(w: World) -> None:
    ask_who(w)
    assert say(w, "ja", delay=601).startswith("Schreib bitte die Nummer dazu: ja ")  # „Fasching“ still waits


def test_t28_a_proposal_shown_after_the_question_is_the_talk(w: World) -> None:
    ask_who(w)
    number = add(w.conn, plan("Ostern"))
    say(w, f"zeig {number}")
    assert f"ja {number}" in say(w, "ok")


def test_t28_ok_without_an_open_proposal_settles_nothing(w: World) -> None:
    set_status(w.conn, reminded(w), "rejected", by=M2)
    assert say(w, "ok") == "Gut." and settled(w) is False
    assert asks_then_settles(w, delay=1)


# ---- T29: the old number after a change ------------------------------------------------------------------------------


def latest(w: World) -> int:
    return int(w.reader.execute("SELECT max(id) FROM entry").fetchone()[0])


def changed(w: World, private: bool = False) -> tuple[int, int]:
    old = add(w.conn, plan(), private=private)
    assert say(w, f"ich {ids(w, old)[0]}").startswith("Du machst")
    return old, latest(w)


@pytest.mark.parametrize(("member", "word"), [(M1, "ja"), (M2, "nein")])
def test_t29_the_old_number_decides_nothing_and_names_the_new_one(w: World, member: int, word: str) -> None:
    old, new = changed(w)
    before = dump(w.conn)
    newer = f"Der geänderte Vorschlag hat die Nummer {new}. Ansehen: zeig {new}."
    assert say(w, f"{word} {old}", member) == f"{NOT_OPEN_TEXT}\n{newer}"
    assert say(w, f"zeig {old}", member) == f"Unter {old} finde ich nichts. {newer}"
    assert dump(w.conn) == before and status(w, new) == "proposed"
    assert say(w, f"ja {new}", M2).startswith(UNSEEN_TEXT)  # only the one who changed it has read it


def test_t29_the_latest_number_is_named(w: World) -> None:
    old, new = changed(w)
    say(w, f"beide {ids(w, new)[1]}")
    for number in (old, new):
        assert say(w, f"ja {number}").endswith(f"Ansehen: zeig {latest(w)}.")
    set_status(w.conn, latest(w), "rejected")
    assert say(w, f"ja {old}") == NOT_OPEN_TEXT


def test_t29_nobody_learns_of_a_private_proposal(w: World) -> None:
    old, new = changed(w, private=True)
    for word in ("ja {}", "nein {}", "zeig {}"):
        assert say(w, word.format(old), M2) == say(w, word.format(99), M2).replace("99", str(old))
    assert say(w, f"ja {old}").endswith(f"zeig {new}.")


def test_t29_after_a_restart_nothing_is_said_and_nothing_counts(w: World) -> None:
    old, new = changed(w)
    chat_plans._states.clear()
    chat_plans._newer.clear()
    assert say(w, f"ja {old}") == NOT_OPEN_TEXT
    assert status(w, new) == "proposed"


def test_t29_a_refused_command_renumbers_nothing(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = add(w.conn, plan()), add(w.conn, plan("Fasching"))
    real, calls = memory.propose_change, []

    def second_fails(conn: sqlite3.Connection, *args: Any, **kinds: Any) -> int:
        calls.append(args)
        if len(calls) == 2:
            raise memory.EntryError
        return real(conn, *args, **kinds)

    monkeypatch.setattr(memory, "propose_change", second_fails)
    before = dump(w.conn)
    assert (
        say(w, f"ich {ids(w, a)[0]} {ids(w, b)[0]}") == "Das konnte ich nicht übernehmen. Es hat sich nichts geändert."
    )
    assert len(calls) == 2 and dump(w.conn) == before
    say(w, "zeig")
    assert chat_plans._newer == {}


# ---- G2: who does what, asked after the yes --------------------------------------------------------------------------


def planned(w: World, content: Plan, *, private: bool = False) -> tuple[int, str]:
    number = seen(w.conn, add(w.conn, content, private=private))
    return number, say(w, f"ja {number}")


def test_g2_the_open_steps_are_named_after_the_yes(w: World) -> None:
    steps = (step("Ort buchen"), step("Saft kaufen", owner="both"), step("Musik"), step("Kuchen backen"))
    number, reply = planned(w, plan(steps=steps))
    a, _, c, d = ids(w, number)
    assert reply == (
        f"Eingeplant: „Laternenfest“.\nNoch hat niemand {a}, {c} und {d}. Wer macht was? Schreib ich, beide oder der "
        "andere und dahinter die Nummern. Ohne Antwort erinnere ich euch beide."
    )
    for who in ("ich", "beide", "der andere"):  # each of the named words works with these numbers
        assert say(w, f"{who} {a} {c} {d}").startswith(("Du machst", "Für euch beide", "Übergeben an"))


def test_g2_one_open_step(w: World) -> None:
    number, reply = planned(w, plan(steps=(step(),)))
    assert reply.endswith(
        f"Noch hat niemand {ids(w, number)[0]}. Wer macht das? Schreib ich, beide oder der andere und dahinter die "
        "Nummer. Ohne Antwort erinnere ich euch beide."
    )


@pytest.mark.parametrize("case", ["taken", "private", "alone"])
def test_g2_no_question_where_nobody_can_choose(w: World, case: str) -> None:
    if case == "alone":
        w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    steps = (step(owner="both"), step(owner="member", member_id=M1)) if case == "taken" else (step(), step())
    assert planned(w, plan(steps=steps), private=case == "private")[1] == "Eingeplant: „Laternenfest“."


# ---- the no to a change ----------------------------------------------------------------------------------------------


def test_a_no_to_a_change_leaves_the_entry_and_says_so(w: World) -> None:
    old = active(w.conn, person("Mia"))
    new = memory.propose_change(w.conn, M1, old, person("Mia Sofie"), health=False, now=NOW)
    assert say(w, f"nein {new}") == "„Mia“ bleibt, wie es war."
    found = memory.entry(w.conn, M1, old)
    assert found is not None and (found.status, memory.label(found.content)) == ("active", "Mia")
    assert memory.entry(w.conn, M1, new) is None


def test_a_no_to_something_new_or_to_a_change_of_what_is_gone(w: World) -> None:
    assert say(w, f"nein {add(w.conn, person('Mia'))}") == "Gut, „Mia“ merke ich mir nicht."
    old = active(w.conn, person("Mia"))
    new = memory.propose_change(w.conn, M1, old, person("Mia Sofie"), health=False, now=NOW)
    w.conn.execute("UPDATE entry SET status = 'done', finished_at = 5 WHERE id = ?", (old,))
    assert say(w, f"nein {new}") == "Gut, „Mia Sofie“ merke ich mir nicht."
