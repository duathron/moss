"""The plans (part V8) and the facts about the family (part V9) in one chat, both real.

The last question of moss counts, and a name that the filter does not know yet reaches neither Claude nor a plan.
"""

import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, put_row
from llm_world import NO_MATCH
from memory_world import DAY, active, add, dump, parents, plan, seen, set_status
from test_chat_family import RIGHT, UNCLEAR, Q, Talk, child

from moss import chat_plans, cli_text, memory, store
from moss.brain import Reading
from moss.claude import Failed
from moss.memory import Fact, Word


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def shown(t: Talk) -> int:
    """A proposal that this parent has just read in full."""
    number = add(t.conn, plan())
    assert t.say(f"zeig {number}").startswith("Vorschlag für euch beide: ")
    return number


# ---- the last question of moss counts --------------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["ja", "nein"])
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


@pytest.mark.parametrize("message", ["Hallo", "Filou ist unser Hund"])
def test_f36_whatever_the_facts_ask_ends_the_talk_about_a_plan(t: Talk, message: str) -> None:
    if message.startswith("Nein"):
        t.say("Filou ist unser Hund")
        t.say("nein")
    number = seen(t.conn, add(t.conn, plan()))
    assert "Wer kümmert sich um" in t.say(f"ja {number}")
    t.say(message)
    assert M1 not in chat_plans._states or chat_plans._asked(M1, NOW + t.now) is None
    assert "Mal" not in t.say("ich")  # no step was taken over
    entry = memory.entry(t.conn, M1, number)
    assert entry is not None and {step.owner for step in entry.content.steps} == {"open"}


def test_f36_a_yes_to_a_fact_after_a_plan_was_shown(t: Talk) -> None:
    """The short question of the facts is the last one, so a bare yes is for it."""
    number = shown(t)
    assert t.say("Filou ist unser Hund").endswith(RIGHT)
    assert t.say("ja") == "Notiert: „Filou“."
    assert memory.entry(t.conn, M1, number).status == "proposed"


@pytest.mark.parametrize("first", ["Fragen"])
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
    assert not t.say(f"Mia {step}").startswith("Abgeben geht nur an")


# ---- a name on its way into a plan -----------------------------------------------------------------------------------

TEXTS = (
    "plane Fest mit Filou am 5. Februar",
    "dazu {}: Filou baden",
)
# the code reads what stands behind the command by itself, and as a message of its own it would stay on the device
SENTENCES = tuple(
    f"{command}Erinnere mich morgen um 16 Uhr an Filou" for command in ("plane ", "dazu {}: ", "notiz {}: ")
)


@pytest.mark.parametrize(
    "text",
    [
        TEXTS[1],
        SENTENCES[0],
        "folgetermin {}: 12.2. mit Filou",
        "antwort {}: Filou kommt",
        "vorbereiten {}: Text für Filou",
    ],
)
def test_hold_stands_before_every_text_that_a_plan_keeps(t: Talk, text: str) -> None:
    """Claude can get it now, or later out of the plan, and then no hold would stop it. `say` allows no request."""
    number = seen(t.conn, active(t.conn, plan()))
    t.until("animals")
    before = memory.entry(t.conn, M1, number)
    entries = t.conn.execute("SELECT COUNT(*) FROM entry").fetchone()
    reply = t.say(text.format(number))
    assert (
        reply.startswith("Das habe ich nicht gemacht und nichts davon gespeichert.")
        and "die Namen eurer Haustiere" in reply
    )
    assert memory.entry(t.conn, M1, number) == before
    assert t.conn.execute("SELECT COUNT(*) FROM entry").fetchone() == entries
    assert "Filou" not in "".join(dump(t.conn)) and not chat_plans._answers(t.conn, M1)


@pytest.mark.parametrize("text", TEXTS)
def test_hold_lets_a_plan_have_its_text_once_the_name_is_known(t: Talk, text: str) -> None:
    parents(t.conn)
    number = seen(t.conn, active(t.conn, plan()))
    t.until("animals")
    t.all("Filou", "ja", "Schluss")
    t.wait(601)
    t.say(text.format(number), *([Failed("net")] if text.startswith("plane") else []))
    assert "Filou" in "".join(
        row for row in dump(t.conn) if "INTO plan" in row or 'INTO "' in row or "INTO step" in row
    )


def test_hold_a_reminder_still_takes_its_own_way(t: Talk) -> None:
    t.until("animals")
    assert t.say("Erinnere mich morgen um 16 Uhr an Filou").startswith("Soll ich dich am ")


def refused_until(reply: str) -> str:
    [until] = re.findall(r"Ab (\d\d:\d\d) Uhr geht es", reply)
    return until


def clock(t: Talk) -> str:
    return (NOW_DT + timedelta(seconds=t.now)).strftime("%H:%M")


@pytest.mark.parametrize("how", ["question", "proposal", "over"])
def test_hold_the_refusal_says_what_moss_waits_for_and_when_it_works(t: Talk, how: str) -> None:
    number = seen(t.conn, active(t.conn, plan()))
    if how == "question":
        t.until("animals")
    elif how == "confirmed":
        t.all("Unser Kind heißt Mika", "ja")
    elif how == "forgotten":
        active(t.conn, child())
        t.all("Vergiss Mia", "ja")
    else:
        t.say("Filou ist unser Hund")
        if how == "over":
            t.say("nein")
    t.wait(100)
    reply = t.say(f"notiz {number}: Halle war kalt")
    assert (
        reply.startswith("Das habe ich nicht gemacht und nichts davon gespeichert.") and "Frage von eben" not in reply
    )
    waits = {"question": "die Namen eurer Haustiere"}
    for filou in memory.entries(t.conn, M1, "fact", "proposed"):
        waits["proposal"] = f"dein Ja oder Nein zu „Filou“ (ja {filou.id} oder nein {filou.id})"
    assert (how == "proposal") is ("proposal" in waits)
    assert (waits[how] in reply) if how in waits else ("Ich warte" not in reply)
    before = t.now
    t.wait(300)
    assert t.say(f"notiz {number}: Halle war kalt") == reply
    while clock(t) != refused_until(reply):
        t.wait(1)
    assert t.now - before <= 600 - 100 + 60  # trying again does not make the time longer
    assert t.say(f"notiz {number}: Halle war kalt").startswith("Notiert zu „Laternenfest“")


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
    assert reply.startswith("Gut, „Mia“ bleibt, wie es war.") and "nicht" not in reply.partition("\n")[0]
    assert memory.entry(t.conn, M1, number).content == child()


def test_a_no_to_something_new_says_that_it_is_not_kept(t: Talk) -> None:
    t.say("Filou ist unser Hund")
    assert t.say("nein").startswith("Gut, „Filou“ lasse ich weg.")


def test_the_yes_to_a_plan_and_to_a_fact_each_go_on_with_their_own_part(t: Talk) -> None:
    number = seen(t.conn, add(t.conn, plan()))
    t.until("animals")
    t.say("Filou")
    assert t.say("ja").startswith("Notiert: „Filou“.\n")
    assert "Wer kümmert sich um" in t.say(f"ja {number}")
    assert memory.entry(t.conn, M2, number).status == "active"


def test_what_was_shown_of_the_facts_is_no_plan_to_say_yes_to(t: Talk) -> None:
    """Both parts set the same marker, and a bare yes names only plans."""
    t.say("Filou ist unser Hund")
    t.all("Schluss")
    assert memory.marks(t.conn, M1, "shown") != {}
    assert "Schreib bitte die Nummer dazu" not in t.say("ja", UNCLEAR)
    assert Fact("animal", "Filou") in [e.content for e in memory.entries(t.conn, M1, "fact", "proposed")]


def test_a_word_is_asked_about_although_a_plan_was_shown_before(t: Talk) -> None:
    shown(t)
    assert "Eine Frage noch: „Schnurbel“" in t.say("Schnurbel ist heute wieder dran", UNCLEAR)


def test_no_question_about_a_word_below_an_answer_that_names_a_command(t: Talk) -> None:
    """It would end what the plans remember of this answer. Alone, or below any other answer, the question comes."""
    active(t.conn, plan())
    text = "Können wir das mit den Kerzen wegen Schnurbel verschieben?"
    reply = t.say(text, Reading("verschieben", None, "Kerzen kaufen"), NO_MATCH)
    assert "verschiebe" in reply and "Eine Frage noch" not in reply
    assert "Eine Frage noch: „Schnurbel“" in t.say("Schnurbel ist heute wieder dran", UNCLEAR, NO_MATCH)


def test_a_finished_plan_is_known_by_its_name_and_its_number(t: Talk) -> None:
    number = add(t.conn, plan())
    set_status(t.conn, number, "done")
    line = f"„Laternenfest“, bis 11.02.2027 ({number}). Schon fertig, nachlesen: zeig {number}"
    for about in ("Laternenfest", str(number)):
        assert t.say(f"Was weißt du über {about}?") == line
    assert t.say(f"zeig {number}").startswith("Plan für euch beide: „Laternenfest“") and f"({number})\n" in t.say(
        f"zeig {number}"
    )
    assert t.say("Was weißt du?") == cli_text.NOTHING_YET_TEXT
    again = active(t.conn, plan())
    assert t.say("Was weißt du über Laternenfest?") == f"„Laternenfest“, bis 11.02.2027 ({again})."


def test_a_finished_plan_of_the_other_parent_alone_stays_unknown(t: Talk) -> None:
    set_status(t.conn, add(t.conn, plan(), by=M2, private=True), "done")
    assert t.say("Was weißt du über Laternenfest?") == cli_text.NOTHING_KNOWN_TEXT


def test_zeig_names_what_else_waits_for_a_yes(t: Talk) -> None:
    empty = "Gerade ist nichts geplant, und offen ist auch nichts."
    assert t.say("zeig") == empty
    add(t.conn, Word("Struppi"), by=M2, private=True)
    assert t.say("zeig") == empty
    t.say("Filou ist unser Hund")
    assert t.say("zeig") == "Gerade ist nichts geplant. Noch nicht bestätigt: „Filou“ (ja 2 oder nein 2)."
    assert t.say("ja 2") == "Notiert: „Filou“."
    assert t.say("zeig") == empty
