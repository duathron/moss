"""The question about an unknown word of a title before the first call to Claude (way c of the word filter)."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from memory_world import DAY, active, add, dump
from test_chat_plans_think import Chat, open_plans
from thinking_store import Fake, answer, content, family_store, link, put_in_place, stored

from moss import chat_plans, memory
from moss.memory import Fact, Word

DATED = "plane Theaterfest am 20.2."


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


def test_the_question_comes_before_anything_leaves(say: Chat, claude: Fake) -> None:
    reply, plan, word = asked(say)
    assert reply == (
        "Bevor ich nachdenke: Ist das ein normales Wort oder ein Name?\n"
        f"„Theaterfest“ (normales Wort: ja {word}, Name: nein {word})\n"
        "Danach denke ich von allein weiter.\n"
        f"Bis dahin ist es Vorschlag {plan}. Ansehen: zeig {plan}"
    )
    assert claude.sent == [] and say.waits == []


def test_after_the_yes_the_plan_goes_on_with_the_word(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    claude.answers.append(answer(titel="Theaterfest", fragen=[]))
    reply = say(f"ja {word}")
    assert reply.startswith("Gut, „Theaterfest“ ist für mich ein normales Wort.\nVorschlag ")
    assert "Theaterfest am 20.2." in claude.text and "UNBEKANNT" not in claude.text and len(claude.sent) == 1
    assert "Vorgeschlagen" not in claude.text  # Claude does not hear of the plan of the code
    [new] = open_plans(say.conn)
    assert new != plan and f"Vorschlag {new} ersetzt {plan}." in reply
    assert say(f"ja {new}").startswith("Eingeplant: „Theaterfest“")


def test_after_the_no_the_plan_goes_on_with_the_placeholder(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    claude.answers.append(answer(fragen=[]))
    reply = say(f"nein {word}")
    assert reply.startswith("Gut, „Theaterfest“ behandle ich als Namen.\nVorschlag ")
    assert len(claude.sent) == 1 and "Theaterfest" not in claude.text
    assert len(open_plans(say.conn)) == 1


@pytest.mark.parametrize("text", ["ja", "ok", "nein", "normales Wort"])
def test_an_answer_without_the_number_answers_nothing(say: Chat, claude: Fake, text: str) -> None:
    _, plan, word = asked(say)
    say(text)
    assert claude.sent == [] and open_plans(say.conn) == [plan] and words(say.conn) == {"Theaterfest": word}


def test_another_message_loses_nothing(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say("Erinnere mich morgen um 15 Uhr an Milch")
    say("ja", delay=30)
    assert claude.sent == [] and "Theaterfest" in say(f"zeig {plan}", delay=3000)
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}", delay=4000)
    assert "Theaterfest am 20.2." in claude.text


def test_after_a_restart_the_proposal_is_still_there(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    chat_plans._states.clear()
    assert say(f"ja {word}") == "Gut, „Theaterfest“ ist für mich ein normales Wort."
    assert open_plans(say.conn) == [plan] and claude.sent == []


def test_without_a_day_the_order_waits_too(say: Chat, claude: Fake) -> None:
    reply = say("plane Theaterfest")
    assert "Vorschlag" not in reply and open_plans(say.conn) == []
    [word] = words(say.conn).values()
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Theaterfest" in claude.text and len(open_plans(say.conn)) == 1


def test_on_another_day_the_stored_day_counts(say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "morgen" typed yesterday is today."""
    _, plan, word = asked(say, "plane Theaterfest morgen")
    day, seen = content(say.conn, plan).target_on, list[Any]()
    monkeypatch.setattr(
        chat_plans.thinking, "refine", lambda *a, **_: seen.append(a[2]) or chat_plans.thinking.Result("net")
    )
    say(f"ja {word}", delay=DAY)
    assert seen == [plan] and content(say.conn, plan).target_on == day and claude.sent == []


def test_a_plan_that_was_changed_meanwhile_keeps_the_change(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    say(f"dazu {plan}: Karten kaufen bis 1.2.")
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Karten kaufen" in claude.text and "Theaterfest" in claude.text and len(open_plans(say.conn)) == 1


@pytest.mark.parametrize("decision", ["ja", "nein"])
def test_a_decided_plan_is_not_thought_through_again(say: Chat, claude: Fake, decision: str) -> None:
    _, plan, word = asked(say)
    say(f"zeig {plan}")
    say(f"{decision} {plan}")
    say(f"ja {word}")
    assert claude.sent == [] and open_plans(say.conn) == []


def test_the_same_order_again_goes_on_with_the_placeholder(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    claude.answers.append(answer(fragen=[]))
    say(DATED)
    assert len(claude.sent) == 1 and "Theaterfest" not in claude.text and len(open_plans(say.conn)) == 1
    say(f"ja {word}")
    assert len(claude.sent) == 1


def test_a_failed_run_after_the_answer_keeps_the_proposal(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    claude.answers.append("net")
    assert say(f"ja {word}").endswith(f"\nMeine Ideen dazu später mit: denk {plan}")
    assert open_plans(say.conn) == [plan]


def test_several_words_are_one_message_and_all_are_waited_for(say: Chat, claude: Fake) -> None:
    reply = say("plane Theaterfest mit Kinderdisco am 20.2.")
    numbers = words(say.conn)
    assert list(numbers) == ["Theaterfest", "Kinderdisco"] and all(f"ja {n}, Name" in reply for n in numbers.values())
    first = say(f"ja {numbers['Theaterfest']}")
    assert claude.sent == [] and f"ja {numbers['Kinderdisco']}" in first
    claude.answers.append(answer(fragen=[]))
    say(f"nein {numbers['Kinderdisco']}")
    assert "Theaterfest mit UNBEKANNT" not in claude.text and "Theaterfest" in claude.text
    assert "Kinderdisco" not in claude.text


@pytest.mark.parametrize(
    "text",
    [
        "plane Mikafest am 20.2.",  # a listed name inside a word
        "plane Mikafest mit Kinderdisco am 20.2.",
        "plane Theater am 20.2.",
        "plane Theater am 20.2.: Kinderdisco vorbereiten",  # not in the title
        "plane Konzertkarten für Jonas am 20.2.",  # only Claude can tell that it is a present
        "plane Geschenk Theaterfest am 20.2.",
    ],
)
def test_no_question(say: Chat, claude: Fake, text: str) -> None:
    claude.answers.append(answer(fragen=[]))
    assert "Bevor ich nachdenke" not in say(text)
    assert len(claude.sent) == 1


def test_no_question_about_health(say: Chat, claude: Fake) -> None:
    assert "Bevor ich nachdenke" not in say("plane Theaterfest mit Fiebersaft am 20.2.")
    assert claude.sent == [] and words(say.conn) == {}


@pytest.mark.parametrize("decision", ["ja", "nein", None])
def test_no_second_question_about_a_word(say: Chat, claude: Fake, decision: str | None) -> None:
    _, _, word = asked(say)
    claude.answers += [answer(fragen=[]), answer(fragen=[])]
    if decision is not None:
        say(f"{decision} {word}")
    assert "Bevor ich nachdenke" not in say("plane Theaterfest am 21.2.")
    assert ("Theaterfest am 21.2." in claude.text) is (decision == "ja")


def test_a_private_plan_and_its_question_are_seen_by_the_writer_only(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say, "plane privat Theaterfest am 20.2.")
    assert stored(say.conn, plan, M1).private and stored(say.conn, word, M1).private
    assert memory.entry(say.conn, M2, plan) is None and memory.entry(say.conn, M2, word) is None
    before = dump(say.conn)
    assert say(f"ja {word}", me=M2) == "Unter dieser Nummer ist kein Vorschlag offen."
    assert dump(say.conn) == before
    claude.answers += [answer(fragen=[]), answer(fragen=[])]
    say(f"ja {word}")
    assert "Theaterfest" in claude.text
    assert "Bevor ich nachdenke" in say("plane Theaterfest am 21.2.", me=M2)  # the yes counts for the writer only


def test_a_yes_of_the_other_parent_counts_and_the_plan_goes_on(say: Chat, claude: Fake) -> None:
    _, _, word = asked(say)
    say(f"ja {word}", me=M2)
    assert claude.sent == []
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert "Theaterfest am 20.2." in claude.text


def test_a_name_only_the_other_parent_knows_does_not_show(say: Chat, claude: Fake) -> None:
    number = add(say.conn, Word("Theaterfest"), by=M2, private=True)
    memory.reject(say.conn, M2, number, 0)
    [word] = [n for n in (asked(say)[2],)]
    claude.answers.append(answer(fragen=[]))
    say(f"ja {word}")
    assert len(claude.sent) == 1 and "Theaterfest" not in claude.text


def test_a_plan_that_claude_calls_a_present_is_gone_for_the_other_parent(say: Chat, claude: Fake) -> None:
    _, plan, word = asked(say)
    claude.answers.append(answer(titel="Theaterfest", geschenk_fuer="unklar", fragen=[]))
    say(f"ja {word}")
    assert open_plans(say.conn, M2) == [] and len(open_plans(say.conn)) == 1


def test_without_claude_nothing_is_asked(say: Chat, claude: Fake) -> None:
    say.engine = None
    assert chat_plans.BY_MYSELF in say(DATED) and words(say.conn) == {}


def test_forgetting_the_plan_takes_the_question_along(say: Chat, claude: Fake) -> None:
    active(say.conn, Fact("animal", "Filou"))
    _, plan, word = asked(say)
    memory.forget(say.conn, M1, entry_id=plan)
    say(f"ja {word}")
    assert claude.sent == [] and words(say.conn) == {}


def test_a_question_of_the_other_part_in_between_loses_nothing(
    say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, word = asked(say)
    with monkeypatch.context() as m:
        m.setattr(chat_plans.chat_facts, "hold", lambda *_, **__: "Erst der Name.")
        assert say(f"ja {word}").endswith("\nErst der Name.") and claude.sent == []
    claude.answers.append(answer(fragen=[]))
    say(DATED)
    assert "Theaterfest" in claude.text and len(open_plans(say.conn)) == 1


def test_no_question_after_a_private_yes_that_does_not_count_for_both(say: Chat, claude: Fake) -> None:
    active(say.conn, Word("Theaterfest"), by=M1, private=True)
    claude.answers.append(answer(fragen=[]))
    assert "Bevor ich nachdenke" not in say(DATED) and "Theaterfest" not in claude.text
