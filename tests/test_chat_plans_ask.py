"""The question about an unknown word of a title before the first call to Claude (way c of the word filter)."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from memory_world import DAY, active, add, dump
from test_chat_plans_think import Chat, open_plans
from thinking_store import Fake, answer, content, family_store, link, put_in_place, stored
from thinking_world import step

from moss import chat_plans, confirm, memory
from moss.memory import Fact, Plan, Word

DATED = "plane Theaterkrempel am 20.2."
PRESENT = {"geschenk_fuer": "unklar"}


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


@pytest.fixture
def say(tmp_path: Path, claude: Fake) -> Iterator[Chat]:
    chat_plans._states.clear()
    for conn in family_store(tmp_path):
        link(conn, "Erika Muster", "Jonas Muster")
        yield Chat(conn)
    chat_plans._states.clear()


def words(conn: sqlite3.Connection, me: int = M1, status: Any = "proposed") -> dict[str, int]:
    return {memory.label(e.content): e.id for e in memory.entries(conn, me, "word", status)}


def asked(say: Chat, text: str = DATED, me: int = M1) -> tuple[str, int, int]:
    """The reply, the proposal that is kept and the number of the word."""
    reply = say(text, me=me)
    [plan], [word] = open_plans(say.conn, me), words(say.conn, me).values()
    return reply, plan, word


def other_sees(say: Chat) -> str:
    """All that the other parent can find of plans and words."""
    found = [
        e
        for kind in ("plan", "word")
        for status in ("proposed", "active", "done", "rejected")
        for e in memory.entries(say.conn, M2, kind, status)
    ]
    rows = [f"{e.status}:{memory.label(e.content)}" for e in found]
    rows += [step.text for e in found if isinstance(e.content, Plan) for step in e.content.steps]
    return "\n".join([*rows, say("zeig", me=M2), say("Was weißt du?", me=M2)])


def test_the_question_comes_before_anything_leaves(say: Chat, claude: Fake) -> None:
    reply, plan, word = asked(say)
    assert reply == (
        "Bevor ich nachdenke: Ist das ein normales Wort oder ein Name?\n"
        f"„Theaterkrempel“ (normales Wort: ja {word}, Name: nein {word})\n"
        "Danach denke ich von allein weiter.\n"
        f"Bis dahin ist es Vorschlag {plan}. Ansehen: zeig {plan}"
    )
    assert claude.sent == [] and say.waits == []


def test_after_the_yes_the_plan_goes_on_with_the_word(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    claude.answers.append(answer(titel="Theaterkrempel", fragen=[]))
    reply = say(f"ja {word}")
    assert reply.startswith(
        "Gut, „Theaterkrempel“ ist für mich ein normales Wort.\n„Theaterkrempel“ ist am 20. Februar."
    )
    assert "Theaterkrempel am 20.2." in claude.text and "UNBEKANNT" not in claude.text and len(claude.sent) == 1
    assert "Vorgeschlagen" not in claude.text  # Claude does not hear of the plan of the code
    [new] = open_plans(say.conn)
    assert new != plan
    assert say(f"ja {new}").startswith("Eingeplant: „Theaterkrempel“")


def test_after_the_no_the_plan_goes_on_with_the_placeholder(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    claude.answers.append(answer(fragen=[]))
    reply = say(f"nein {word}")
    assert reply.startswith("Gut, „Theaterkrempel“ behandle ich als Namen.\n„Theater“ ist am 20. Februar.")
    assert len(claude.sent) == 1 and "Theaterkrempel" not in claude.text
    assert len(open_plans(say.conn)) == 1


def test_another_message_loses_nothing(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say("Erinnere mich morgen um 15 Uhr an Milch")
    say("ja", delay=30)
    assert claude.sent == [] and "Theaterkrempel" in say(f"zeig {plan}", delay=3000)
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}", delay=4000)
    assert "Theaterkrempel am 20.2." in claude.text


def test_after_a_restart_moss_says_how_to_go_on(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    chat_plans._states.clear()
    reply = say(f"ja {word}")
    assert reply.startswith("Gut, „Theaterkrempel“ ist für mich ein normales Wort.\n")
    assert reply.endswith(f"denk {plan}") and claude.sent == []
    claude.answers.append(answer(fragen=[]))
    say(f"denk {plan}")
    assert "Theaterkrempel" in claude.text and "Theaterkrempel" in other_sees(say)


def test_after_a_restart_an_order_without_a_day_is_asked_for_again(say: Chat, claude: Fake) -> None:
    say("plane Theaterkrempel")
    [word] = words(say.conn).values()
    chat_plans._states.clear()
    assert say(f"ja {word}").endswith("noch einmal: plane …") and claude.sent == []
    claude.answers.append(answer(fragen=[]))
    say("plane Theaterkrempel")
    assert len(claude.sent) == 1 and "Theaterkrempel" in claude.text  # the answer still counts
    assert "Normale Wörter: „Theaterkrempel“" in other_sees(say)


def test_on_another_day_the_stored_day_counts(say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "morgen" typed yesterday is today."""
    _, plan, word = asked(say, "plane Theaterkrempel morgen")
    day, seen = content(say.conn, plan, M1).target_on, list[Any]()
    monkeypatch.setattr(
        chat_plans.thinking, "refine", lambda *a, **_: seen.append(a[2]) or chat_plans.thinking.Result("net")
    )
    say(f"ja {word}", delay=DAY)
    assert seen == [plan] and content(say.conn, plan, M1).target_on == day and claude.sent == []


def test_a_plan_that_was_changed_meanwhile_keeps_the_change(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"dazu {plan}: Karten kaufen bis 1.2.")
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Karten kaufen" in claude.text and "Theaterkrempel" in claude.text and len(open_plans(say.conn)) == 1


@pytest.mark.parametrize(("decision", "way"), [("ja", "denk {}"), ("nein", "plane …")])
def test_after_the_plan_was_decided_moss_says_how_to_go_on(say: Chat, claude: Fake, decision: str, way: str) -> None:
    _, plan, word = asked(say)
    say(f"zeig {plan}")
    say(f"{decision} {plan}")
    assert say(f"ja {word}").endswith(way.format(plan))
    assert claude.sent == [] and open_plans(say.conn) == []


def test_without_a_day_the_order_does_not_outlive_its_day(say: Chat, claude: Fake) -> None:
    """ "nächste Woche" would be another week."""
    say("plane Theaterkrempel nächste Woche")
    [word] = words(say.conn).values()
    assert say(f"ja {word}", delay=DAY).endswith("plane …") and claude.sent == []


def test_a_plan_whose_day_has_passed_is_said_to_be_over(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say, "plane Theaterkrempel morgen")
    reply = say(f"ja {word}", delay=3 * DAY)
    assert reply.count("\n") >= 1 and claude.sent == [] and "denk" not in reply


@pytest.mark.parametrize(
    ("again", "restart"),
    [(DATED, False), (DATED[:-1], False), ("plane Theaterkrempel am 21.2.", True), ("plane Theaterkrempel", False)],
)
def test_a_corrected_order_takes_the_place_of_the_waiting_one(
    say: Chat, claude: Fake, again: str, restart: bool
) -> None:
    _, _, word = asked(say)
    if restart:
        chat_plans._states.clear()
    reply, plan, same = asked(say, again)
    assert same == word and reply.startswith("Bevor ich nachdenke") and f"Vorschlag {plan}." in reply
    assert claude.sent == [] and content(say.conn, plan, M1).target_on.day == (21 if "21." in again else 20)
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert len(claude.sent) == 1 and "Theaterkrempel" in claude.text and len(open_plans(say.conn)) == 1
    assert "nicht" not in say(f"ja {open_plans(say.conn)[0]}") and len(claude.sent) == 1


def test_privat_in_the_correction_counts(say: Chat, claude: Fake) -> None:
    asked(say)
    _, _, word = asked(say, "plane privat Theaterkrempel am 20.2.")
    claude.answers.append(answer(fragen=[]))
    reply = say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and "Theaterkrempel" not in other_sees(say) and "gemeinsam" not in reply


def test_a_failed_run_after_the_answer_keeps_the_proposal(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    claude.answers.append("net")
    assert say(f"ja {word}").endswith(f"\nMeine Ideen dazu später mit: denk {plan}")
    assert open_plans(say.conn) == [plan] and "Theaterkrempel" not in other_sees(say)
    say(f"ja {word}")
    assert len(claude.sent) == 1  # no second call for a second yes
    claude.answers.append(answer(fragen=[]))
    say(f"denk {plan}")
    assert "Theaterkrempel" in claude.text and other_sees(say).count("Theaterkrempel") >= 2
    assert len(open_plans(say.conn)) == 1 and open_plans(say.conn, M2) == open_plans(say.conn)


def test_a_failed_run_of_a_changed_plan_is_not_paid_twice(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"dazu {plan}: Karten kaufen bis 1.2.")
    claude.answers.append("net")
    assert "denk" in say(f"ja {word}")
    say(f"ja {word}")
    [new] = open_plans(say.conn)
    memory.forget(say.conn, M1, entry_id=new)
    say(f"ja {word}")
    assert len(claude.sent) == 1


@pytest.mark.parametrize("change", ["denk", "dazu"])
@pytest.mark.parametrize("present", [False, True])
def test_a_plan_thought_through_again_is_shared_if_it_is_no_present(
    say: Chat, claude: Fake, change: str, present: bool
) -> None:
    _, plan, word = asked(say)
    if change == "denk":
        claude.answers.append("net")
        say(f"ja {word}")
        text = f"denk {plan}"
    else:
        say(f"dazu {plan}: Kekse backen bis 1.2.")
        text = f"ja {word}"
    assert "Theaterkrempel" not in other_sees(say)
    claude.answers.append(answer(titel="Theaterkrempel", fragen=[], **(PRESENT if present else {})))
    reply = say(text)
    assert "Theaterkrempel" in claude.text and len(open_plans(say.conn)) == 1
    assert ("Kekse backen" in reply) is (change == "dazu")
    assert ("Theaterkrempel" in other_sees(say)) is not present and ("Nur für dich, weil" in reply) is present


def test_a_present_added_meanwhile_stays_private(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"dazu {plan}: Geschenk für Jonas kaufen bis 1.2.")
    claude.answers.append(answer(titel="Theaterkrempel", fragen=[]))
    say(f"ja {word}")
    assert "Geschenk" not in other_sees(say) and "Geschenk" in say(f"zeig {open_plans(say.conn)[0]}")


def test_several_words_are_one_message_and_all_are_waited_for(say: Chat, claude: Fake) -> None:
    reply = say("plane Theaterkrempel mit Kinderdisco am 20.2.")
    numbers = words(say.conn)
    assert list(numbers) == ["Theaterkrempel", "Kinderdisco"] and all(
        f"ja {n}, Name" in reply for n in numbers.values()
    )
    first = say(f"ja {numbers['Theaterkrempel']}")
    assert claude.sent == [] and f"ja {numbers['Kinderdisco']}" in first
    claude.answers.append(answer(fragen=[]))
    say(f"nein {numbers['Kinderdisco']}")
    assert "Theaterkrempel mit UNBEKANNT" not in claude.text and "Theaterkrempel" in claude.text
    assert "Kinderdisco" not in claude.text


@pytest.mark.parametrize(
    "text",
    [
        "plane Mikafest am 20.2.",  # a listed name inside a word
        "plane Theater am 20.2.",
        "plane Theater am 20.2.: Kinderdisco vorbereiten",  # not in the title
        f"plane {'Q' * 101} am 20.2.",  # no word that can be stored
    ],
)
def test_no_question(say: Chat, claude: Fake, text: str) -> None:
    claude.answers.append(answer(fragen=[]))
    assert "Bevor ich nachdenke" not in say(text)
    assert len(claude.sent) == 1


def test_no_question_about_health(say: Chat, claude: Fake) -> None:
    assert "Bevor ich nachdenke" not in say("plane Theaterkrempel mit Fiebersaft am 20.2.")
    assert claude.sent == [] and words(say.conn) == {}


@pytest.mark.parametrize("decision", ["ja", "nein"])
def test_no_second_question_about_a_word(say: Chat, claude: Fake, decision: str) -> None:
    _, _, word = asked(say)
    claude.answers += [answer(fragen=[]), answer(fragen=[])]
    say(f"{decision} {word}")
    assert "Bevor ich nachdenke" not in say("plane Theaterkrempel am 21.2.")
    assert ("Theaterkrempel am 21.2." in claude.text) is (decision == "ja")


def test_a_question_that_is_closed_is_not_shown_again(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    memory.mark_asked_again(say.conn, M1, word, NOW - 8 * DAY)
    claude.answers.append(answer(fragen=[]))
    assert "Bevor ich nachdenke" not in say("plane Theaterkrempel am 21.2.") and "Theaterkrempel" not in claude.text


def test_a_private_plan_and_its_question_are_seen_by_the_writer_only(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say, "plane privat Theaterkrempel am 20.2.")
    assert stored(say.conn, plan, M1).private and stored(say.conn, word, M1).private
    assert memory.entry(say.conn, M2, plan) is None and memory.entry(say.conn, M2, word) is None
    before = dump(say.conn)
    assert say(f"ja {word}", me=M2) == "Unter dieser Nummer ist kein Vorschlag offen."
    assert dump(say.conn) == before
    claude.answers += [answer(fragen=[]), answer(fragen=[])]
    say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and "Vorgeschlagen" not in claude.text
    assert "Bevor ich nachdenke" in say("plane Theaterkrempel am 21.2.", me=M2)  # the yes counts for the writer only


@pytest.mark.parametrize(
    ("text", "decision", "present"),
    [
        (DATED, "ja", False),
        (DATED, "ja", True),
        (DATED, "nein", False),
        (DATED, "nein", True),
        ("plane Theaterkrempel", "ja", False),
        ("plane Theaterkrempel für Jonas am 20.2.", "ja", True),
    ],
)
def test_the_other_parent_learns_nothing_before_claude_has_judged(
    say: Chat, claude: Fake, text: str, decision: str, present: bool
) -> None:
    say(text)
    [word] = words(say.conn).values()
    assert "Theaterkrempel" not in other_sees(say)
    assert say(f"{decision} {word}", me=M2) == "Unter dieser Nummer ist kein Vorschlag offen."
    claude.answers.append(answer(titel="Theaterkrempel", fragen=[], **(PRESENT if present else {})))
    reply = say(f"{decision} {word}")
    seen = other_sees(say)
    assert len(claude.sent) == 1 and ("Theaterkrempel" in claude.text) is (decision == "ja")
    assert ("Nur für dich, weil es nach einem Geschenk klingt." in reply) is present
    label = "Normale Wörter: „Theaterkrempel“" if decision == "ja" else "rejected:Theaterkrempel"
    assert ("Theaterkrempel" in seen) is not present and (label in seen) is not present
    assert open_plans(say.conn, M2) == ([] if present else open_plans(say.conn))


def test_the_writer_can_share_before_claude_has_judged(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    shown = say(f"zeig {plan}")
    assert "Geschenk" not in shown and f"gemeinsam {plan}" in shown
    say(f"gemeinsam {plan}")
    assert open_plans(say.conn, M2) == open_plans(say.conn)
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and len(open_plans(say.conn, M2)) == 1


def test_a_name_only_the_other_parent_knows_does_not_show(say: Chat, claude: Fake) -> None:
    number = add(say.conn, Word("Theaterkrempel"), by=M2, private=True)
    memory.reject(say.conn, M2, number, 0)
    [word] = [n for n in (asked(say)[2],)]
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert len(claude.sent) == 1 and "Theaterkrempel" not in claude.text


def test_the_yes_to_a_present_opens_the_word_in_no_shared_run(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    claude.answers += [answer(titel="Theaterkrempel", geschenk_fuer="unklar", fragen=[]), answer(fragen=[])]
    say(f"ja {word}")
    say("plane Theaterkrempel am 21.2.")
    assert len(claude.sent) == 2 and "Theaterkrempel" not in claude.text


def test_only_a_part_is_a_present(say: Chat, claude: Fake) -> None:
    """The plan is for both, as ever. The word stays with the writer: it may belong to the private part."""
    _, _, word = asked(say)
    present = step("Kette kaufen", tag="2027-02-01", **PRESENT)
    claude.answers.append(answer(step(tag="2027-02-01"), present, titel="Theater", fragen=[]))
    say(f"ja {word}")
    assert len(open_plans(say.conn, M2)) == 1 and "Theaterkrempel" not in other_sees(say)


def test_a_private_step_added_meanwhile_keeps_the_plan_private(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"dazu {plan}: privat Karten kaufen bis 1.2.")
    claude.answers.append(answer(titel="Theaterkrempel", fragen=[]))
    say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and "Theaterkrempel" not in other_sees(say)


def test_a_plan_decided_while_claude_thinks_stays(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"zeig {plan}")
    say.on_wait = lambda: confirm.answer(say.conn, M1, f"ja {plan}", NOW) and None
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert stored(say.conn, plan, M1).status == "active" and len(open_plans(say.conn)) == 1


def test_after_the_question_a_free_sentence_is_no_answer_to_an_older_plan(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer())
    say("plane Theater am 20.2.")
    assert chat_plans.in_talk(M1, NOW)
    say("plane Kinderdisco am 21.2.")
    assert not chat_plans.in_talk(M1, NOW)


def test_the_other_parent_has_answered_a_word_both_see(say: Chat, claude: Fake) -> None:
    number = add(say.conn, Word("Theaterkrempel"), by=M2)
    assert asked(say)[2] == number
    say(f"ja {number}", me=M2)
    assert claude.sent == []
    claude.answers.append(answer(fragen=[]))
    assert say(f"ja {number}").startswith("„Theater“ ist am") and "Theaterkrempel" in claude.text


def test_the_weekly_list_of_words_is_empty_for_the_other_parent(say: Chat, claude: Fake) -> None:
    asked(say)
    assert memory.entries(say.conn, M2, "word", "proposed") == ()


def test_without_claude_nothing_is_asked(say: Chat, claude: Fake) -> None:
    say.engine = None
    assert chat_plans.BY_MYSELF in say(DATED) and words(say.conn) == {}


def test_forgetting_the_plan_takes_the_question_along(say: Chat, claude: Fake) -> None:
    active(say.conn, Fact("animal", "Filou"))
    _, plan, word = asked(say)
    memory.forget(say.conn, M1, entry_id=plan)
    assert words(say.conn) == {} and memory.entry(say.conn, M1, word) is None
    assert say(f"ja {word}").endswith("plane …") and claude.sent == []


@pytest.mark.parametrize(("text", "way"), [(DATED, "denk {}"), ("plane Theaterkrempel mit Mika", "plane …")])
@pytest.mark.parametrize("change", ["forget", "rename"])
def test_a_name_that_goes_takes_the_waiting_order_along(
    say: Chat, claude: Fake, text: str, way: str, change: str
) -> None:
    """The typed text may hold a name that the filter does not know any more."""
    say(text)
    [word] = words(say.conn).values()
    [mika] = [e for e in memory.entries(say.conn, M1, "fact", "active") if memory.label(e.content) == "Mika Muster"]
    if change == "forget":
        memory.forget(say.conn, M1, entry_id=mika.id)
    else:
        assert isinstance(mika.content, Fact)
        mio = replace(mika.content, name="Mio Muster", nicknames=())
        number = memory.propose_change(say.conn, M1, mika.id, mio, health=False, now=0)
        memory.activate(say.conn, M1, number, 0)
    plans = open_plans(say.conn)
    assert say(f"ja {word}").endswith(way.format(*plans)) and claude.sent == []


def test_no_denk_where_it_would_be_refused(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say, "plane Theaterkrempel Regenbogen am 20.2.")
    active(say.conn, Fact("practice", "Regenbogen"))
    reply = say(f"ja {word}")
    assert claude.sent == [] and "denk" not in reply and "Gesundheit" in reply


BARE = [
    "ja",
    "Ja!",
    "nein",
    "normales Wort",
    "Name",
]


@pytest.mark.parametrize("text", [*BARE, "ja {0} normales Wort", "{0} ja", "ja {0}, ja {0}"])
def test_an_answer_that_does_not_count_is_told_how(say: Chat, claude: Fake, text: str) -> None:
    _, plan, word = asked(say)
    reply = say(text.format(word))
    assert reply == f"Schreib bitte die Nummer dazu:\n„Theaterkrempel“ (normales Wort: ja {word}, Name: nein {word})"
    assert claude.sent == [] and open_plans(say.conn) == [plan] and words(say.conn) == {"Theaterkrempel": word}


def test_a_bare_answer_is_not_taken_from_the_others(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"zeig {plan}")
    assert say("ja") == f"Schreib bitte die Nummer dazu: ja {plan}."
    say("Was weißt du?")
    say("Was weißt du?")
    assert "normales Wort: ja" not in say("ok", delay=700)  # ticks off a reminder, long after the question
    assert words(say.conn) == {"Theaterkrempel": word}


def test_a_question_of_the_other_part_in_between_loses_nothing(
    say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, word = asked(say)
    with monkeypatch.context() as m:
        m.setattr(chat_plans.chat_facts, "hold", lambda *_, **__: "Erst der Name.")
        assert say(f"ja {word}").endswith("\nErst der Name.") and claude.sent == []
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and len(open_plans(say.conn)) == 1


def test_no_question_after_a_private_yes_that_does_not_count_for_both(say: Chat, claude: Fake) -> None:
    active(say.conn, Word("Theaterkrempel"), by=M1, private=True)
    claude.answers.append(answer(fragen=[]))
    assert "Bevor ich nachdenke" not in say(DATED) and "Theaterkrempel" not in claude.text


def test_without_a_day_the_order_waits_too(say: Chat, claude: Fake) -> None:
    reply = say("plane Theaterkrempel")
    assert "Vorschlag" not in reply and open_plans(say.conn) == []
    [word] = words(say.conn).values()
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Theaterkrempel" in claude.text and len(open_plans(say.conn)) == 1


def test_a_day_that_comes_with_the_correction(say: Chat, claude: Fake) -> None:
    say("plane Theaterkrempel")
    _, plan, word = asked(say)
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert len(claude.sent) == 1 and len(open_plans(say.conn)) == 1 and memory.entry(say.conn, M1, plan) is None
