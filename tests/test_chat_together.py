"""The plans (part V8) and the facts about the family (part V9) in one chat, both real.

The last question of moss counts, and a name that the filter does not know yet reaches neither Claude nor a plan.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW, put_row
from memory_world import DAY, active, add, dump, plan, seen
from test_chat_family import RIGHT, UNCLEAR, Q, Talk, child

from moss import chat_plans, cli_text, memory, store
from moss.brain import Reading
from moss.claude import Failed
from moss.memory import Fact


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def shown(t: Talk) -> int:
    """A proposal that this parent has just read in full."""
    number = add(t.conn, plan())
    assert t.say(f"zeig {number}").startswith(f"Vorschlag {number}")
    return number


# ---- the last question of moss counts --------------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["ja", "nein", "Nein."])
def test_f36_a_yes_or_no_after_a_question_about_the_family_is_not_for_the_plan(t: Talk, word: str) -> None:
    number = shown(t)
    t.until("animals")
    assert t.say(word) == cli_text.ANSWER_HINTS["animals"]
    t.wait(601)  # nobody waits for an animal any more
    assert t.say(word).endswith(f": {'ja' if word == 'ja' else 'nein'} {number}.")


def test_f36_a_plan_that_is_shown_ends_the_round(t: Talk) -> None:
    t.until("animals")
    number = shown(t)
    asking = store.asking(t.conn, M1)
    assert asking is not None and asking.mode == "stopped"
    assert t.say("ja") == f"Schreib bitte die Nummer dazu: ja {number}."


def test_f36_a_question_that_ran_out_before_a_plan_was_shown_counts_as_put(t: Talk) -> None:
    number = add(t.conn, plan())
    for _ in range(2):
        t.say("Fragen")
        t.wait(DAY)
        t.say(f"zeig {number}")
    assert Q["self"] not in t.say("Fragen")


@pytest.mark.parametrize("message", ["Fragen", "Hallo", "Filou ist unser Hund", "Nein, Minka"])
def test_f36_whatever_the_facts_ask_ends_the_talk_about_a_plan(t: Talk, message: str) -> None:
    if message.startswith("Nein"):
        t.say("Filou ist unser Hund")
        t.say("nein")
    number = seen(t.conn, add(t.conn, plan()))
    assert "Wer macht was?" in t.say(f"ja {number}")
    t.say(message)
    assert M1 not in chat_plans._states or chat_plans._asked(M1, NOW + t.now) is None
    assert "Mal" not in t.say("ich")  # no step was taken over
    entry = memory.entry(t.conn, M1, number)
    assert entry is not None and {step.owner for step in entry.content.steps} == {"open"}


def test_f36_a_yes_to_a_fact_after_a_plan_was_shown(t: Talk) -> None:
    """The short question of the facts is the last one, so a bare yes is for it."""
    number = shown(t)
    assert t.say("Filou ist unser Hund").endswith(RIGHT)
    assert t.say("ja") == "Gemerkt: „Filou“."
    assert memory.entry(t.conn, M1, number).status == "proposed"


@pytest.mark.parametrize("first", ["Filou ist unser Hund", "Fragen"])
def test_t28_ok_after_a_question_about_the_family_is_not_for_the_plan(t: Talk, first: str) -> None:
    put_row(t.conn, 1, NOW - 60)
    shown(t)
    t.say(first)
    assert "Schreib bitte die Nummer dazu" not in t.say("ok")


def test_t12_the_answer_to_a_question_about_shoes_is_no_step(t: Talk) -> None:
    number = active(t.conn, plan())
    entry = memory.entry(t.conn, M1, number)
    assert entry is not None
    step = entry.content.steps[0].id
    active(t.conn, child())
    store.set_asking(t.conn, M1, store.Asking("round", "shoe", None, None, NOW + t.now, 0))
    assert not t.say(f"Mia {step}").startswith("Übergeben kann ich nur")


# ---- a name on its way into a plan -----------------------------------------------------------------------------------

TEXTS = ("plane Fest mit Filou am 5. Februar", "dazu {}: Filou baden", "notiz {}: Filou mochte es")


@pytest.mark.parametrize(
    "text", [*TEXTS, "folgetermin {}: 12.2. mit Filou", "antwort {}: Filou kommt", "vorbereiten {}: Text für Filou"]
)
def test_hold_stands_before_every_text_that_a_plan_keeps(t: Talk, text: str) -> None:
    """Claude can get it now, or later out of the plan, and then no hold would stop it. `say` allows no request."""
    number = seen(t.conn, active(t.conn, plan()))
    t.until("animals")
    before = memory.entry(t.conn, M1, number)
    entries = t.conn.execute("SELECT COUNT(*) FROM entry").fetchone()
    reply = t.say(text.format(number))
    assert cli_text.EXAMPLE_SENTENCES["animals"] in reply
    assert memory.entry(t.conn, M1, number) == before
    assert t.conn.execute("SELECT COUNT(*) FROM entry").fetchone() == entries
    assert "Filou" not in "".join(dump(t.conn)) and not chat_plans._answers(M1)


@pytest.mark.parametrize("text", TEXTS)
def test_hold_lets_a_plan_have_its_text_once_the_name_is_known(t: Talk, text: str) -> None:
    number = seen(t.conn, active(t.conn, plan()))
    t.until("animals")
    t.all("Filou", "ja", "Schluss")
    t.wait(601)
    t.say(text.format(number), *([Failed("net")] if text.startswith("plane") else []))
    assert "Filou" in "".join(
        row for row in dump(t.conn) if "INTO plan" in row or 'INTO "' in row or "INTO step" in row
    )


def test_hold_leaves_the_commands_without_a_text_alone(t: Talk) -> None:
    number = active(t.conn, plan())
    entry = memory.entry(t.conn, M1, number)
    assert entry is not None
    t.until("animals")
    assert t.say(f"erledigt {entry.content.steps[0].id}").startswith("„Laterne basteln“ („Laternenfest“) ist erst am")


# ---- replies -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("told", ["Mia hat Schuhgröße 28", "Unser Kind heißt Mia Sophie"])
def test_a_no_to_a_change_says_that_the_entry_stays(t: Talk, told: str) -> None:
    number = active(t.conn, child())
    assert "Bisher: " in t.say(told)
    reply = t.say("nein")
    assert reply.startswith("„Mia“ bleibt, wie es war.") and "nicht" not in reply.partition("\n")[0]
    assert memory.entry(t.conn, M1, number).content == child()


def test_a_no_to_something_new_says_that_it_is_not_kept(t: Talk) -> None:
    t.say("Filou ist unser Hund")
    assert t.say("nein").startswith("Gut, „Filou“ merke ich mir nicht.")


def test_the_yes_to_a_plan_and_to_a_fact_each_go_on_with_their_own_part(t: Talk) -> None:
    number = seen(t.conn, add(t.conn, plan()))
    t.until("animals")
    t.say("Filou")
    assert t.say("ja").startswith("Gemerkt: „Filou“.\n")
    assert "Wer macht was?" in t.say(f"ja {number}")
    assert memory.entry(t.conn, M2, number).status == "active"


def test_what_was_shown_of_the_facts_is_no_plan_to_say_yes_to(t: Talk) -> None:
    """Both parts set the same marker, and a bare yes names only plans."""
    t.say("Filou ist unser Hund")
    t.all("Schluss")
    assert memory.marks(t.conn, M1, "shown") != {}
    assert "Schreib bitte die Nummer dazu" not in t.say("ja")
    assert Fact("animal", "Filou") in [e.content for e in memory.entries(t.conn, M1, "fact", "proposed")]


def test_a_word_is_asked_about_although_a_plan_was_shown_before(t: Talk) -> None:
    shown(t)
    assert "Eine Frage noch: „Schnurbel“" in t.say("Schnurbel ist heute wieder dran", UNCLEAR)


def test_no_question_about_a_word_below_an_answer_that_names_a_command(t: Talk) -> None:
    """It would end what the plans remember of this answer. Alone, or below any other answer, the question comes."""
    active(t.conn, plan())
    text = "Können wir das mit den Kerzen wegen Schnurbel verschieben?"
    reply = t.say(text, Reading("verschieben", None, "Kerzen kaufen"))
    assert "verschiebe" in reply and "Eine Frage noch" not in reply
    assert "Eine Frage noch: „Schnurbel“" in t.say("Schnurbel ist heute wieder dran", UNCLEAR)
