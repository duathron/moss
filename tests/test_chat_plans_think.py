"""Part V8: planning with Claude in the chat. Every answer of Claude is written by hand, nothing leaves the house."""

import ast
import logging
import sqlite3
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, put_row
from llm_world import FakeClock
from memory_world import active, add, dump
from test_chat_plans_printed import printed
from test_notify import OFF
from thinking_store import DOOR, TODAY, Fake, answer, content, family_store, link, plan, put_in_place, stored, tag
from thinking_world import question, step

from moss import chat, chat_facts, chat_plans, confirm, memory, receipt, thinking
from moss.brain import Engine, Health, Wish
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Step
from moss.notify import Round
from moss.scheduler import TZ

GAP = "…"
HEALTHY = "Mika hat Fieber und braucht Fiebersaft"
LETTER = "Liebe Eltern,\nam 20.2. gehen wir ins Theater. Bitte Brot mitgeben."


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    chat_plans._states.clear()
    for c in family_store(tmp_path):
        link(c, "Erika Muster", "Jonas Muster")
        yield c
    chat_plans._states.clear()


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


class Chat:
    """The real way of a message through `chat.respond`. `waits` are the messages sent before an answer."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn, self.waits, self.on_wait = conn, list[str](), lambda: None
        self.engine: Engine | None = Engine(DOOR, False, Health(FakeClock(0.0), print), lambda: NOW_DT)

    def __call__(self, text: str, *, me: int = M1, delay: int = 0) -> str:
        def send(out: Any) -> None:
            self.waits.append(out if isinstance(out, str) else out.text)
            self.on_wait()

        now = NOW_DT + timedelta(seconds=delay)
        [out] = chat.respond(self.conn, me, Inbound(CLI_LOCAL, text), now, engine=self.engine, send_now=send)
        return out.text


@pytest.fixture
def say(conn: sqlite3.Connection, claude: Fake) -> Chat:
    return Chat(conn)


def open_plans(conn: sqlite3.Connection, me: int = M1, status: Any = "proposed") -> list[int]:
    return [e.id for e in memory.entries(conn, me, "plan", status)]


def started(say: Chat, claude: Fake, **more: Any) -> int:
    """The proposal of one order, with two questions."""
    questions = [question("Wo?"), question("Wie viele kommen?")]
    claude.answers.append(answer(**({"fragen": questions} | more)))
    say("plane Theater am 20.2.")
    [number] = open_plans(say.conn)
    return number


# ---- a new plan ----


def test_an_order_is_announced_sent_once_and_shown_in_full(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(step(tag="2027-02-01"), fragen=[question("Wo?")]))
    reply = say("plane Theater am 20.2.")
    [number] = open_plans(say.conn)
    assert say.waits == [chat_plans.WAITING] and len(claude.sent) == 1
    assert "Theater am 20.2." in claude.text and "plane" not in claude.text
    assert reply == (
        "Bis dahin sind es gut fünf Wochen. Die Karten sind oft früh weg. Das schlage ich vor:\n"
        "• Karten kaufen, bis 1. Februar\nWo?\nMit „passt“ plane ich es ein. Lesen könnt ihr es beide."
    )
    reply = say("alles")
    assert reply == (
        f"{chat_plans.plan_text(say.conn, M1, number, NOW)}\n"
        "Antworten kannst du bis morgen einfach so. "
        "Das lest ihr dann beide."
    )
    assert "a) „Wo?“" in reply
    assert content(say.conn, number).target_on == date(2027, 2, 20)
    assert say(f"ja {number}").startswith("Gut, „Theater“ ist eingeplant")  # it was read in full


def test_t41_without_the_release_only_a_command_goes_to_claude(say: Chat, claude: Fake) -> None:
    say("Wir gehen am 20.2. ins Theater")
    assert claude.sent == []
    started(say, claude)
    assert len(claude.sent) == 1


def test_without_access_the_code_makes_the_plan_and_nothing_is_announced(say: Chat, claude: Fake) -> None:
    say.engine = None
    assert chat_plans.BY_MYSELF in say("plane Theater am 20.2.: Karten kaufen bis 1.2.")
    assert claude.sent == [] and say.waits == []


@pytest.mark.parametrize(
    ("reason", "first"),
    [
        ("net", "Nachdenken kann ich gerade nicht."),
        ("budget", "Mein Kontingent für Claude ist gerade aufgebraucht."),
        ("answer", "Dazu ist mir nichts Brauchbares eingefallen."),
        ("filter", "Den Text kann ich so nicht an Claude schicken."),
    ],
)
def test_a_failed_run_keeps_what_the_parent_wrote(
    say: Chat, monkeypatch: pytest.MonkeyPatch, reason: Any, first: str
) -> None:
    monkeypatch.setattr(thinking, "think", lambda *_, **__: thinking.Result(reason))
    reply = say("plane Theater am 20.2.: Karten kaufen bis 1.2.")
    [number] = open_plans(say.conn)
    assert reply.startswith(f"{first} So merke ich es mir schon mal:\n")
    assert reply.endswith(f"\nMeine Ideen dazu später mit: denk {number}")
    assert [s.text for s in content(say.conn, number).steps] == ["Karten kaufen"]


def test_every_cause_has_a_sentence() -> None:
    assert set(chat_plans._WHY_NOT) == set(
        get_args(thinking.Cause.__value__ if hasattr(thinking.Cause, "__value__") else thinking.Cause)
    )


def test_a_failed_run_without_a_day_asks_for_the_day(say: Chat, claude: Fake) -> None:
    claude.answers.append("off")
    reply = say("plane Theater")
    assert reply.startswith("Nachdenken kann ich gerade nicht. ") and "?" in reply
    assert open_plans(say.conn) == []


def test_t17_health_never_leaves(say: Chat, claude: Fake) -> None:
    for text in (f"plane {HEALTHY} am 20.2.", "plane Theater am 20.2.: Fiebersaft für Mika kaufen"):
        reply = say(text)
        assert reply.startswith("Das klingt nach Gesundheit, das schicke ich nicht an Claude."), reply
        assert "denk" not in reply
    assert claude.sent == [] and say.waits == []


def test_a_regular_thing_and_a_day_with_two_meanings_are_asked_before(say: Chat, claude: Fake) -> None:
    before = dump(say.conn)
    assert "?" in say("plane Theater am Freitag")
    say("plane jeden Montag Turnen")
    assert claude.sent == [] and say.waits == [] and dump(say.conn) == before


def test_a_private_order_is_shown_only_to_the_one_who_asked(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(fragen=[]))
    reply = say("plane privat Theater am 20.2.")
    [number] = open_plans(say.conn)
    assert stored(say.conn, number, M1).private and f"Vorschlag {number}, nur für dich" in reply
    assert open_plans(say.conn, M2) == []


@pytest.mark.parametrize(
    ("text", "guessed"), [("plane privat Theater am 20.2.", False), ("plane Theater für Papa heimlich am 20.2.", True)]
)
def test_moss_says_only_what_it_has_guessed(say: Chat, claude: Fake, text: str, guessed: bool) -> None:
    claude.answers.append(answer(fragen=[]))
    reply = say(text)
    [number] = open_plans(say.conn)
    assert stored(say.conn, number, M1).private
    assert (f"gemeinsam {number}" in reply) is ("nach einem Geschenk" in reply) is guessed


def test_a_present_for_the_other_parent_becomes_private(say: Chat, claude: Fake) -> None:
    claude.answers.append(
        lambda sent: answer(step("Ring holen", "2027-02-01", geschenk_fuer=tag(sent, "Jonas Muster")), fragen=[])
    )
    say("plane Theater am 20.2. mit Papa")
    mine, yours = open_plans(say.conn, M1), open_plans(say.conn, M2)
    texts = [s.text for n in yours for s in content(say.conn, n, M2).steps]
    assert "Ring holen" not in texts and any(stored(say.conn, n, M1).private for n in mine)


@pytest.mark.parametrize(
    ("text", "is_private"),
    [
        ("plane Laufschuhe für Papa zum Geburtstag am 20.2.", True),
        ("plane Laufschuhe für Mika zum Geburtstag am 20.2.", False),
        ("plane Geburtstag von Papa am 20.2.", False),
    ],
)
def test_something_for_the_day_of_a_parent_is_a_present_whatever_claude_says(
    say: Chat, claude: Fake, text: str, is_private: bool
) -> None:
    claude.answers.append(answer(titel="Laufschuhe", anlass="Geburtstag", fragen=[]))
    reply = say(text)
    [number] = open_plans(say.conn)
    assert (open_plans(say.conn, M2) == []) is is_private
    assert (f"gemeinsam {number}" in reply) is is_private


PRESENTS = ("Ich schenke Papa ein Fahrrad", "Das Geschenk für Papa ist ein Fahrrad", "Wir schenken ihm ein Fahrrad")


@pytest.mark.parametrize(("text", "way"), list(zip(PRESENTS, ("antwort {}: {}", "b: {1}", "{1}"), strict=True)))
def test_an_answer_about_a_present_never_comes_to_a_plan_for_both(say: Chat, claude: Fake, text: str, way: str) -> None:
    """Also if Claude forgets the mark: the words never reach it."""
    claude.answers.append(
        answer(titel="Geburtstag Papa", anlass="Geburtstag", fragen=[question("Wo?"), question("Wer kommt?")])
    )
    say("plane Geburtstag von Papa am 20.2.")
    [number] = open_plans(say.conn, M2)
    sent = len(claude.sent)
    reply = say(way.format(number, text))
    assert "Geschenk" in reply and "könnt ihr beide lesen" in reply and "Ist notiert" not in reply
    assert chat_plans._answers(say.conn, M1) == {}
    assert say("fertig").startswith("Du hast noch nichts geantwortet.") and len(claude.sent) == sent


def test_an_answer_that_only_may_be_about_a_present_is_noted_the_second_time(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    again = f"antwort {number}: Wir schenken ihm ein Fahrrad"
    assert say("Wir schenken ihm ein Fahrrad").endswith(f"Soll es trotzdem hinein, schreib: {again}")
    say("Hilfe")
    assert "Ist notiert" not in say(again)  # only right after the question
    assert say(again).startswith("Ist notiert für „Theater“")


@pytest.mark.parametrize("text", ["8 Kinder", "Papa holt den Kuchen", "Das Geschenk für Mika ist ein Roller"])
def test_an_everyday_answer_is_noted_at_once(say: Chat, claude: Fake, text: str) -> None:
    number = started(say, claude)
    assert say(f"antwort {number}: {text}").startswith("Ist notiert für „Theater“")


def test_an_answer_to_a_private_plan_may_be_about_a_present(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(fragen=[]))
    say("plane privat Theater am 20.2.")
    [number] = open_plans(say.conn)
    assert say(f"antwort {number}: {PRESENTS[0]}").startswith("Ist notiert für „Theater“")


def test_answers_to_a_private_plan_do_not_go_along_when_it_is_shared(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(fragen=[]))
    say("plane Theater für Papa heimlich am 20.2.")
    [number] = open_plans(say.conn)
    say(f"antwort {number}: Er soll es nicht vorher erfahren")
    sent = len(claude.sent)
    reply = say(f"gemeinsam {number}")
    assert "Was du dazu geantwortet hast, war nur für dich, das habe ich gestrichen." in reply
    assert chat_plans._answers(say.conn, M1) == {} and say("fertig").startswith("Du hast noch nichts geantwortet.")
    assert len(claude.sent) == sent


def test_what_is_only_for_the_other_parent_is_not_mentioned(say: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    number = add(say.conn, plan("Frumselfest"), by=M2, private=True)
    result = thinking.Result(
        None, private=((M2, number),), dropped_gifts=1, dropped_steps=2, missing=(date(2027, 2, 3),), is_secret=True
    )
    monkeypatch.setattr(thinking, "think", lambda *_, **__: result)
    said = say("plane Theater")
    monkeypatch.setattr(thinking, "think", lambda *_, **__: thinking.Result("answer"))
    assert said == say("plane Theater")
    assert "Frumsel" not in said and str(number) not in said


@pytest.mark.parametrize("result", [thinking.Result("whom"), thinking.Result(None, dropped_gifts=1)])
def test_the_sentence_about_a_present_that_was_dropped(
    say: Chat, monkeypatch: pytest.MonkeyPatch, result: thinking.Result
) -> None:
    monkeypatch.setattr(thinking, "think", lambda *_, **__: result)
    before = dump(say.conn)
    assert chat_plans.ABOUT_A_PRESENT in say("plane Theater am 20.2.")
    assert dump(say.conn) == before


def test_what_did_not_get_in_is_said(say: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    running = active(say.conn, plan())
    [first, *_] = content(say.conn, running).steps
    new = add(say.conn, plan("Ergänzung: Theater", questions=("Was ist am 3.2.?",)))
    kept = content(say.conn, new).steps[0]
    result = thinking.Result(
        None,
        new,
        dropped_steps=1,
        missing=(date(2027, 2, 3), date(2027, 2, 4)),
        moved=((first, date(2027, 2, 8)),),
        kept=(kept,),
    )
    monkeypatch.setattr(thinking, "refine", lambda *_, **__: result)
    lines = say(f"denk {running}").split("\n")
    assert lines[:4] == [
        "Diese Tage sind noch nicht eingeplant: Do 04.02.",
        "Ein Schritt passte nicht hinein.",
        "„Karten kaufen“ (Mo 01.02.) läuft schon. "
        f"Soll er auf Mo 08.02., dann schreib: verschiebe {first.id} auf 08.02.",
        "Die Frist „Karten kaufen“ (Mo 01.02.) habe ich stehen lassen. "
        f"Gilt sie nicht mehr, schreib: streiche {kept.id}",
    ]


# ---- a long text ----

LONG = "Liebe Eltern, " + "wir freuen uns sehr auf den Abend mit allen Kindern und bitten um etwas Geduld. " * 12


@pytest.mark.parametrize(
    "text",
    [
        LONG,
        f"{LONG}\nAm 20.2. ist Theater.",
    ],
)
def test_a_long_letter_goes_to_claude_and_not_to_the_limit_of_the_code(say: Chat, claude: Fake, text: str) -> None:
    claude.answers.append(answer(fragen=[]))
    assert say(f"plane {text}").startswith("„Theater“ ist am 20. Februar.")
    [number] = open_plans(say.conn)
    assert len(claude.sent) == 1 and content(say.conn, number).origin == "text"


def test_a_long_letter_without_claude_is_refused_as_before(say: Chat, claude: Fake) -> None:
    say.engine = None
    before = dump(say.conn)
    assert say(f"plane {LONG}").startswith("Das ist als Titel zu lang") and dump(say.conn) == before


def test_a_long_letter_that_fails_says_how_to_go_on(say: Chat, claude: Fake) -> None:
    before = dump(say.conn)
    claude.answers.append("net")
    assert say(f"plane {LONG}") == (
        "Nachdenken kann ich gerade nicht. Versuch es später noch einmal mit demselben Text.\n"
        "Eilt ein Tag, dann schreib: plane … am …"
    )
    assert dump(say.conn) == before


def test_a_long_list_of_steps_is_not_lost_when_claude_fails(say: Chat, claude: Fake) -> None:
    steps = "\n".join(f"Frumsel Nummer {word} besorgen bis 1.2." for word in "abcdefghij")
    claude.answers.append("net")
    say(f"plane Theater am 20.2.:\n{steps}")
    [number] = open_plans(say.conn)
    assert len(content(say.conn, number).steps) == 10


def test_a_private_regular_order_is_asked_before_claude(say: Chat, claude: Fake) -> None:
    assert "Nur für dich geht es nicht." in say("plane privat jeden Montag Turnen") and claude.sent == []


# ---- after the Skeptic: a time of several days, one word, a letter that waits ----

SPAN = "plane Urlaub an der Ostsee vom 7.8. bis 21.8."


@pytest.mark.parametrize("reason", ["off", "budget"])
def test_a_time_of_several_days_is_kept_without_claude(say: Chat, monkeypatch: pytest.MonkeyPatch, reason: Any) -> None:
    monkeypatch.setattr(thinking, "think", lambda *_, **__: thinking.Result(reason))
    for text in (SPAN, "plane Zelten vom 7. bis 21.8.: Zelt holen bis 1.8.", "plane Zirkus 7.8. - 21. August"):
        say(text)
        found = content(say.conn, max(open_plans(say.conn)))
        assert (found.target_on, found.end_on) == (date(2027, 8, 7), date(2027, 8, 21)), text
        assert found.title in ("Urlaub an der Ostsee", "Zelten", "Zirkus")


def test_the_command_moss_writes_for_several_days_has_the_last_one(say: Chat) -> None:
    say.engine = None
    reply = say("plane Urlaub vom 7.8. bis 21.8. Koffer packen")
    way = "plane Urlaub am 07.08. bis 21.08.: Koffer packen"
    assert way in reply
    say(way)
    [number] = open_plans(say.conn)
    assert content(say.conn, number).end_on == date(2027, 8, 21)
    assert "Welcher Tag?" in say("plane Elternabend")


def test_the_end_of_a_time_is_no_missed_deadline(say: Chat, claude: Fake) -> None:
    claude.answers += [answer(zieltag="2027-08-07", fragen=[])] * 2
    reply = say(SPAN)
    found = content(say.conn, open_plans(say.conn)[-1])
    assert (found.target_on, found.end_on, found.questions) == (date(2027, 8, 7), date(2027, 8, 21), ())
    assert "Frist" not in reply and "bis zum 21. August" in reply
    reply = say("plane Zelten vom 7.8. bis 21.8., Anmeldung bis 3.6.")  # null control: another day is still named
    assert "03.06." in reply and "Das kann eine Frist sein" in reply


def test_the_end_of_a_time_in_a_letter_is_asked_about(say: Chat, claude: Fake) -> None:
    """The last day of a registration is a deadline. What a parent has typed as a time is none, see above."""
    say("die Anmeldung zur Ferienbetreuung ist vom 1.3. bis 12.3. offen")
    claude.answers += [answer(zieltag="2027-03-01", fragen=[])] * 2
    reply = say("plane das")
    [number] = open_plans(say.conn)
    found = content(say.conn, number)
    assert (found.target_on, found.end_on) == (date(2027, 3, 1), date(2027, 3, 12))
    assert "Frist" in reply and [q for q in found.questions if "12.03.2027" in q] == list(found.questions) != []
    say(f"denk {number}")  # the plan has that day as its end now, and still nobody has said what to do on it
    assert content(say.conn, open_plans(say.conn)[-1]).questions == found.questions


def test_one_word_and_a_name_find_the_stored_birthday(say: Chat, claude: Fake) -> None:
    claude.answers += [answer(fragen=[]), answer(fragen=[])]
    say("plane Mikas Geburtstag")
    say("plane Geburtstag Mika")
    assert claude.sent[0].birthday is not None and claude.sent[1].birthday == claude.sent[0].birthday


def test_a_letter_waits_until_it_is_planned(say: Chat, claude: Fake) -> None:
    say(LETTER)
    assert "später noch einmal mit: plane das" in say("plane das")  # Claude is away: no answer is prepared
    say("Hilfe")
    say("Danke dir")
    claude.answers.append(answer(fragen=[]))
    assert "„Karten kaufen“" in say("plane das") and "gehen wir ins Theater" in claude.text
    say("Hilfe")
    assert say("plane das").startswith("Welchen Text meinst du?")


def test_a_new_long_text_takes_the_place_of_the_letter(say: Chat, claude: Fake) -> None:
    say(LETTER)
    say("plane das")
    say("Liebe Eltern,\nam 5.3. ist Flohmarkt in der Turnhalle.")
    say("Danke dir")
    sent = len(claude.sent)
    say("plane das")
    assert "Theater" not in "".join(t for one in claude.sent[sent:] for t in one.texts)


def test_after_another_question_of_moss_nothing_is_an_answer_to_the_plan(say: Chat, claude: Fake) -> None:
    started(say, claude)
    assert say("im Garten").startswith("Ist notiert")
    chat_plans.end_talk(M1)
    assert not chat_plans.in_talk(M1, NOW) and "Ist notiert" not in say("mit acht Kindern")


# ---- `plane das` ----


def test_t37_the_message_before_is_planned_as_a_letter(say: Chat, claude: Fake) -> None:
    say(LETTER)
    assert claude.sent == []
    claude.answers.append(answer())
    assert "„Karten kaufen“" in say("plane das")
    [number] = open_plans(say.conn)
    assert content(say.conn, number).origin == "text" and "Brot" in claude.text


@pytest.mark.parametrize("between", [None, "zeig", "Rex ist unser Hund"])
def test_t37_a_command_before_is_no_letter(say: Chat, claude: Fake, between: str | None) -> None:
    if between is not None:
        say(LETTER)
        say(between)
    assert say("plane das").startswith("Welchen Text meinst du?")
    assert claude.sent == [] and open_plans(say.conn) == []


def test_t37_the_text_of_the_other_parent_is_never_taken(say: Chat, claude: Fake) -> None:
    say(LETTER, me=M2)
    assert say("plane das").startswith("Welchen Text meinst du?") and claude.sent == []


def test_t37_a_letter_about_health_stays_here(say: Chat, claude: Fake) -> None:
    before = dump(say.conn)
    say(f"Liebe Eltern,\n{HEALTHY}. Am 20.2. ist Theater.")
    assert say("plane das").startswith("Da geht es auch um Gesundheit, darum schicke ich den Text nicht an Claude.")
    assert claude.sent == [] and say.waits == [] and dump(say.conn) == before


def test_a_failed_letter_can_be_tried_again_and_a_planned_one_not_twice(say: Chat, claude: Fake) -> None:
    say(LETTER)
    claude.answers += ["off", "net", answer()]
    for _ in range(2):
        assert say("plane das").startswith(
            "Nachdenken kann ich gerade nicht. Versuch es später noch einmal mit: plane das"
        )
    assert "„Karten kaufen“" in say("plane das")
    assert say("plane das").startswith("Welchen Text meinst du?") and len(claude.sent) == 3


# ---- answers ----


def test_t32_answers_by_letter_go_with_their_question(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    assert say("b: 8") == (
        "Ist notiert für „Theater“: „8“. Mit fertig denke ich neu nach, mit zurück fällt die letzte Antwort weg. "
        "Nach fertig lest ihr das beide."
    )
    assert "„8“, „im Garten“" in say("A) im Garten")
    assert len(claude.sent) == 1  # nothing has left yet
    claude.answers.append(answer(step("Stühle leihen", "2027-02-03"), fragen=[]))
    reply = say("fertig")
    assert claude.text.index("Wie viele kommen?") < claude.text.index("8") and "im Garten" in claude.text
    [new] = open_plans(say.conn)
    assert new != number and reply == (
        "Neu dazu:\n• Stühle leihen, bis 3. Februar\nFällt weg: „Karten kaufen“.\n"
        "Mit „passt“ plane ich es ein, „alles“ zeigt den Rest."
    )
    assert say("fertig").startswith("Du hast noch nichts geantwortet.")


@pytest.mark.parametrize(
    ("text", "noted"),
    [
        ("a: im Garten b: 8", "„im Garten“, „8“"),
        ("B) 8", "„8“"),
        ("Zu Hause, mit 8 Kindern", "„Zu Hause, mit 8 Kindern“"),
    ],
)
def test_t32_forms_of_an_answer(say: Chat, claude: Fake, text: str, noted: str) -> None:
    started(say, claude)
    before = dump(say.conn)
    assert say(text).startswith(f"Ist notiert für „Theater“: {noted}.")
    left = [line for line in dump(say.conn) if not line.startswith('INSERT INTO "plan_note"')]
    assert left == before and len(claude.sent) == 1


def test_t32_a_letter_without_a_question_is_part_of_the_answer(say: Chat, claude: Fake) -> None:
    started(say, claude)
    assert say("z: 8").startswith("Ist notiert für „Theater“: „z: 8“.")
    assert chat_plans._answers(say.conn, M1).popitem()[1] == ["z: 8"]


def test_t27_a_bare_word_decides_nothing(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    reply = say("nein")
    assert reply == f"Soll ich das ganz weglassen? Dann schreib: nein {number}. Sonst sag mir, was nicht passt."
    say("alles")
    assert say("nein") == reply
    assert len(open_plans(say.conn)) == 1 and open_plans(say.conn, status="active") == []


def test_zurueck_takes_the_last_answer_away(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: im Garten")
    say("b: 8", delay=1)
    assert say("zurück") == "Gestrichen: „8“. Es bleiben: „im Garten“."
    assert say("zurück") == "Gestrichen: „im Garten“. Jetzt ist keine Antwort mehr notiert."
    assert say("zurück").startswith("Du hast noch nichts geantwortet.")


@pytest.mark.parametrize(("delay", "is_answer"), [(9 * 60, True), (24 * 3600 + 1, False)])
def test_t30_free_answers_end_after_a_day(say: Chat, claude: Fake, delay: int, is_answer: bool) -> None:
    number = started(say, claude)
    assert say("Zu Hause mit acht Kindern", delay=delay).startswith("Ist notiert für") is is_answer
    if not is_answer:
        say("nein", delay=delay)  # to the thought that is offered now
    assert say(f"antwort {number}: Zu Hause", delay=delay).startswith("Ist notiert für")
    assert say("b: 8", delay=delay).startswith("Ist notiert für")


@pytest.mark.parametrize(
    "text",
    [
        "Erinnere mich an den Zahnarzt",
        "Wann ist das Theater?",
        "Zu Hause\nund mit Kuchen",
        "x" * 201,
        "Das Brot ist besorgt",
    ],
)
def test_t30_another_message_is_no_answer(say: Chat, claude: Fake, text: str) -> None:
    brought = memory.Step("Brot besorgen", date(2027, 2, 1), False, "open")
    active(say.conn, plan("Frumselfest", steps=(brought,)))
    started(say, claude)
    assert "Ist notiert für" not in say(text)
    assert chat_plans._answers(say.conn, M1) == {}


@pytest.mark.parametrize("text", ["ja {}", "nein {}"])
def test_t30_after_the_decision_nothing_is_an_answer(say: Chat, claude: Fake, text: str) -> None:
    number = started(say, claude)
    say(text.format(number))
    assert "Ist notiert für" not in say("Zu Hause mit acht Kindern")


def test_t30_after_a_running_plan_was_shown(say: Chat, claude: Fake) -> None:
    running = active(say.conn, plan("Frumselfest"))
    started(say, claude)
    say(f"zeig {running}")
    assert "Ist notiert für" not in say("Zu Hause mit acht Kindern")


def test_t31_answers_stay_when_the_run_fails(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: im Garten")
    claude.answers += ["net", answer(fragen=[])]
    assert say("fertig") == (
        "Nachdenken kann ich gerade nicht. Was du geantwortet hast, habe ich noch. "
        "Versuch es später noch einmal mit: fertig"
    )
    say("fertig")
    assert "im Garten" in claude.text


def test_t31_a_yes_with_open_answers_says_that_they_are_missing(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say("a: im Garten")
    say("b: 8")
    reply = say(f"ja {number}")
    assert reply.startswith("Gut, „Theater“ ist eingeplant")
    assert "Deine 2 Antworten sind noch nicht drin. Schreib fertig, dann denke ich damit weiter." in reply
    claude.answers.append(answer(step("Stühle leihen", "2027-02-02"), titel="Theater", fragen=[]))
    say("fertig")
    assert open_plans(say.conn, status="active") == [number] and "im Garten" in claude.text


def test_t31_answers_follow_a_proposal_that_the_other_parent_changes(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say("a: im Garten")
    say(f"zeig {number}", me=M2)
    first = content(say.conn, number).steps[0].id
    say(f"ich {first}", me=M2)
    claude.answers.append(answer(fragen=[]))
    say("fertig")
    assert "im Garten" in claude.text


def test_t31_no_dropped_plan_keeps_answers(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say("a: im Garten")
    say(f"nein {number}")
    assert say("fertig").startswith("Du hast noch nichts geantwortet.") and len(claude.sent) == 1


def test_t17_an_answer_about_health_is_not_noted(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: im Garten")
    assert say(f"b: {HEALTHY}") == (
        "Das klingt nach Gesundheit, das nehme ich nicht mit. Deine anderen Antworten bleiben."
    )
    assert chat_plans._answers(say.conn, M1).popitem()[1] == [("Wo?", "im Garten")]


def test_an_answer_that_should_stay_private_is_not_noted_for_a_shared_plan(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    assert say(f"antwort {number}: privat im Garten").startswith("Du willst es für dich behalten")
    assert chat_plans._answers(say.conn, M1) == {}


def test_the_number_of_answers_has_an_end(say: Chat, claude: Fake) -> None:
    started(say, claude)
    for _ in range(chat_plans.MAX_ANSWERS):
        assert say("b: 8").startswith("Ist notiert")
    assert say("b: 9").startswith("Mehr als 20 Antworten")
    assert len(chat_plans._answers(say.conn, M1).popitem()[1]) == chat_plans.MAX_ANSWERS


def test_t34_a_rejected_proposal_takes_no_answer(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say(f"nein {number}")
    for text in (f"antwort {number}: im Garten", f"denk {number}"):
        assert say(text) == "Der Vorschlag ist nicht mehr offen. Neu geht es mit: plane …"


# ---- `denk` ----


def test_t34_denk_on_a_running_plan_makes_an_addition(say: Chat, claude: Fake) -> None:
    number = active(say.conn, plan())
    claude.answers.append(answer(step("Brot kaufen", "2027-02-03"), fragen=[]))
    assert "Dazu käme noch:\n• Brot kaufen" in say(f"denk {number}")
    assert len(say.waits) == len(claude.sent) == 1


def test_denk_on_a_plan_about_health(say: Chat, claude: Fake) -> None:
    number = active(say.conn, plan("U9 für Mika"), health=True)
    for text in (f"denk {number}", f"antwort {number}: im Garten"):
        assert say(text) == (
            "„U9 für Mika“ hat mit Gesundheit zu tun, das schicke ich nicht an Claude. "
            f"Eigene Schritte gehen so: dazu {number}: …"
        )
    assert claude.sent == [] and say.waits == []


def test_a_proposal_about_health_offers_no_way_to_claude(say: Chat, claude: Fake) -> None:
    number = add(say.conn, plan("U9", questions=("Wo?",)), health=True)
    reply = say(f"zeig {number}")
    assert "a) „Wo?“" in reply and "antwort" not in reply.casefold() and f"Eigene Schritte: dazu {number}: …" in reply
    assert not chat_plans.in_talk(M1, NOW)
    for text in ("a: im Garten", f"antwort {number}", f"antwort {number}:", f"vorbereiten {number}", f"denk {number}"):
        assert "Ist notiert" not in say(text) and f"antwort {number}" not in say(text), text
    assert claude.sent == [] and chat_plans._answers(say.conn, M1) == {}


@pytest.mark.parametrize("word", ["antwort {}: im Garten", "denk {}", "vorbereiten {}: Text"])
def test_a_plan_that_has_begun_is_refused_before_anything_is_noted(say: Chat, claude: Fake, word: str) -> None:
    begun = plan("Ferien", target_on=date(2027, 1, 11), end_on=date(2027, 1, 20), steps=(memory.Step(
        "Koffer packen", date(2027, 1, 11), False, "open"),))  # fmt: skip
    number = active(say.conn, begun)
    assert say(word.format(number)) == ("„Ferien“ ist schon vorbei oder läuft gerade. Dazu denke ich nicht mehr nach.")
    assert claude.sent == [] and chat_plans._answers(say.conn, M1) == {}


def test_answers_that_lead_nowhere_do_not_stand_before_others(say: Chat, claude: Fake) -> None:
    other = active(say.conn, plan("Frumselfest"))
    number = started(say, claude)
    say(f"antwort {other}: mit Musik")
    say("a: im Garten")
    say(f"antwort {number}: im Garten")
    say.conn.execute("UPDATE entry SET health = 1 WHERE id = ?", (number,))
    assert "Gesundheit" in say("fertig")
    claude.answers.append(answer(fragen=[]))
    say("fertig")
    assert "mit Musik" in claude.text


def test_after_the_no_the_closed_proposal_is_not_named(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say(f"nein {number}")
    assert f"antwort {number}" not in say("fertig") and f"denk {number}" not in say("zurück")


def test_a_plan_that_changes_while_claude_thinks_is_not_overwritten(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say.on_wait = lambda: confirm.answer(say.conn, M2, f"nein {number}", NOW) and None
    say(f"zeig {number}", me=M2)
    claude.answers.append(answer(fragen=[]))
    say(f"denk {number}")
    assert open_plans(say.conn) == []


# ---- `vorbereiten` ----


def test_t35_a_draft_is_only_shown(say: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    number = active(say.conn, plan())
    monkeypatch.setattr(
        thinking, "prepare", lambda *_, **__: thinking.Prepared(None, "Komm zum „Theater“!", ("Uhrzeit",))
    )
    before = dump(say.conn)
    assert say(f"vorbereiten {number}: Einladung").split("\n") == [
        "Entwurf: „Komm zum 'Theater'!“",
        "Hier fehlt noch: „Uhrzeit“.",
        "Gespeichert oder verschickt habe ich nichts.",
    ]
    assert dump(say.conn) == before


def test_t35_private_and_health_send_nothing(say: Chat, claude: Fake) -> None:
    private = active(say.conn, plan("Frumselfest"), by=M1, private=True)
    healthy = active(say.conn, plan("U9"), health=True)
    shared = active(say.conn, plan())
    assert say(f"vorbereiten {private}: Einladung") == (
        "Für private Pläne schreibe ich keine Texte. "
        f"Einen eigenen Schritt zu „Frumselfest“ merke ich mir so: dazu {private}: …"
    )
    assert "Gesundheit" in say(f"vorbereiten {healthy}: Einladung")
    assert say(f"vorbereiten {shared}: {HEALTHY}") == chat_plans.HEALTH_STAYS
    assert claude.sent == [] and say.waits == []


# ---- what Claude has understood ----


def understood(say: Chat, intent: Any, text: str, me: int = M1) -> str:
    chat_plans.heard(me, text)
    send, wish = say.waits.append, Wish(intent, None, None)
    return chat_plans.handle(say.conn, me, text, NOW, say.engine, send, wish)


def test_t9_an_understood_plan_is_only_a_proposal(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer())
    reply = understood(say, "vorhaben", "Wir gehen am 20.2. ins Theater")
    [number] = open_plans(say.conn)
    assert "• Karten kaufen" in reply and "Lesen könnt ihr es beide." in reply and len(claude.sent) == 1
    assert [number] != [] == open_plans(say.conn, status="active")


@pytest.mark.parametrize(
    "reason",
    [
        "off",
        "budget",
        "answer",
    ],
)
def test_t9_an_understood_plan_that_fails_stores_nothing(say: Chat, claude: Fake, reason: str) -> None:
    before = dump(say.conn)
    claude.answers.append(reason)
    reply = understood(say, "vorhaben", "Wir gehen am 20.2. ins Theater")
    assert "plane … am …" in reply and dump(say.conn) == before
    assert ("plane das" in reply) is (reason != "answer")


def test_t9_health_and_regular_things_are_not_sent(say: Chat, claude: Fake) -> None:
    before = dump(say.conn)
    assert "um Gesundheit" in understood(say, "vorhaben", f"{HEALTHY} am 20.2.")
    assert "Regelmäßigem" in understood(say, "vorhaben", "Jeden Montag ist Turnen")
    assert claude.sent == [] and say.waits == [] and dump(say.conn) == before


def test_t35_an_understood_draft_needs_exactly_one_plan(say: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[int] = []

    def prepare(_c: Any, _d: Any, number: int, _o: str, **_: Any) -> thinking.Prepared:
        asked.append(number)
        return thinking.Prepared(None, "Komm!")

    monkeypatch.setattr(thinking, "prepare", prepare)
    text = "Schreib eine Einladung für das Theater"
    active(say.conn, plan("Frumselfest"), by=M2, private=True)
    assert understood(say, "vorbereiten", text).startswith("Zu welchem Plan?") and asked == []
    one = active(say.conn, plan())
    assert understood(say, "vorbereiten", text).startswith("Entwurf: „Komm!“") and asked == [one]
    two = active(say.conn, plan("Theaterkurs"))
    reply = understood(say, "vorbereiten", text)
    assert asked == [one] and f"vorbereiten {one}: … „Theater“" in reply and f"vorbereiten {two}: …" in reply
    assert "Frumsel" not in reply
    for more in ({"health": True}, {"private": True, "by": M1}):  # what would be refused is not offered
        number = active(say.conn, plan("Theaterfest"), **more)
        assert f"vorbereiten {number}" not in understood(say, "vorbereiten", text)


def test_t36_the_chat_reaches_claude_only_through_thinking() -> None:
    source = Path(chat_plans.__file__).read_text(encoding="utf-8")
    names = {a.name for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Import | ast.ImportFrom) for a in n.names}
    used = {n.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)}
    assert "thinking" in names and not names & {"claude", "moss.claude", "request_bytes", "door_for", "Door"}
    assert "door" in used and not used & {"claude", "request_bytes", "_ask_claude"}


# ---- what the other parent may not see ----


@pytest.mark.parametrize("text", ["antwort {}: im Garten", "denk {}", "vorbereiten {}: Einladung", "antwort {}:"])
def test_t21_a_private_number_of_the_other_looks_like_no_number(say: Chat, claude: Fake, text: str) -> None:
    number = add(say.conn, plan("Frumselfest", questions=("Wo?",)), by=M2, private=True)
    before = dump(say.conn)
    foreign, unknown = say(text.format(number)), say(text.format(999))
    assert foreign.replace(str(number), "999") == unknown and "Frumsel" not in foreign
    assert claude.sent == [] and say.waits == [] and dump(say.conn) == before


# ---- errors and the time of a run ----


def test_t38_an_error_gives_a_text_and_logs_only_its_type(
    say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    number = started(say, claude)
    say("a: im Garten")

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("Frumsel")

    for name in ("think", "refine", "prepare"):
        monkeypatch.setattr(thinking, name, broken)
    before = dump(say.conn)
    with caplog.at_level(logging.DEBUG):
        for text in ("fertig", f"denk {number}", f"vorbereiten {number}: Einladung"):
            assert say(text).startswith("Nachdenken kann ich gerade nicht.")
        assert dump(say.conn) == before
        assert "Frumselfest" in say("plane Frumselfest am 20.2.")  # the question before
        [word] = [e.id for e in memory.entries(say.conn, M1, "word", "proposed")]
        assert "Nachdenken kann ich gerade nicht." in say(f"ja {word}")
    assert "Frumsel" not in caplog.text and "RuntimeError" in caplog.text and "im Garten" not in caplog.text


def test_a_waiting_message_that_fails_stops_nothing(say: Chat, claude: Fake) -> None:
    def broken() -> None:
        raise OSError("Frumsel")

    say.on_wait = broken
    started(say, claude)
    assert len(claude.sent) == 1


def test_t38_another_connection_can_write_while_claude_thinks(say: Chat, claude: Fake, tmp_path: Path) -> None:
    path = next(row[2] for row in say.conn.execute("PRAGMA database_list") if row[1] == "main")
    done = []

    def write() -> None:
        other = sqlite3.connect(path, timeout=0, autocommit=True)
        put_row(other, 77, None)
        other.close()
        done.append(say.conn.in_transaction)

    say.on_wait = write
    started(say, claude)
    assert done == [False]


def test_t40_what_waits_in_memory_shows_nothing(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: Frumsel")
    assert "Frumsel" not in repr(chat_plans._states) and "Wo?" not in repr(chat_plans._states)


# ---- what part V9 wants to know first ----


@pytest.mark.parametrize(
    "text",
    [
        "plane Lena am 20.2.",
        "antwort {}: Lena",
        "a: Lena",
        "Lena und Tom",
        "vorbereiten {}: Lena",
        "dazu {}: Lena fragen bis 1.2.",
        "notiz {}: Lena",
        "folgetermin {}: 20.2.",
    ],
)
def test_the_hold_stops_a_message_before_it_leaves_or_is_stored(
    say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    number = started(say, claude)
    asked: list[str] = []

    def hold(conn: sqlite3.Connection, member: int, said: str, now: int) -> str | None:
        asked.append(said)
        return "Wer ist das?"

    monkeypatch.setattr(chat_facts, "hold", hold)
    before, sent = dump(say.conn), len(claude.sent)
    assert say(text.format(number)) == "Wer ist das?"
    assert len(asked) == 1 and len(claude.sent) == sent and len(say.waits) == 1
    assert dump(say.conn) == before and chat_plans._answers(say.conn, M1) == {}


def test_an_answer_passes_the_hold_again_before_it_is_sent(
    say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Since it was noted, moss may have asked for a name, or a name was forgotten."""
    number = started(say, claude)
    say("a: im Garten")
    say(f"antwort {number}: Wolke kommt auch")
    before, sent = dump(say.conn), len(claude.sent)
    with monkeypatch.context() as m:
        m.setattr(chat_facts, "hold", lambda _c, _m, said, _n: "Wer ist das?" if said == "Wolke kommt auch" else None)
        assert say("fertig") == ("Wer ist das?\nDeine Antworten zu „Theater“ bleiben notiert. Danach: fertig")
        assert len(claude.sent) == sent and dump(say.conn) == before
    claude.answers.append(answer(fragen=[]))
    say("fertig")
    assert len(claude.sent) == sent + 1 and "Garten" in claude.text and "Wolke kommt auch" in claude.text


REMINDER = "Erinnere mich morgen um 8 Uhr an Wolke"  # the code reads it, and as a message of its own it stays here


@pytest.mark.parametrize(
    "texts", [["antwort {}: " + REMINDER, "fertig"], ["plane " + REMINDER], ["vorbereiten {}: " + REMINDER]]
)
def test_the_real_hold_lets_no_reminder_pass_on_its_way_to_claude(say: Chat, claude: Fake, texts: list[str]) -> None:
    number = started(say, claude)
    sent = len(claude.sent)
    say("Filou ist unser Hund")
    first, *others = [say(text.format(number)) for text in texts]
    assert "nichts davon gespeichert" in first and len(claude.sent) == sent
    assert not chat_plans._answers(say.conn, M1) and "Wolke" not in "".join([*others, *dump(say.conn)])
    assert say(REMINDER).startswith("Ich erinnere dich am ")


def test_the_real_hold_ends_by_itself_after_a_name_got_its_yes(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say("Unser Kind heißt Greta")
    say("ja")
    for delay in (60, 300, 590):
        reply = say(f"antwort {number}: 8 Kinder", delay=delay)
        assert "nichts davon gespeichert" in reply and "heißt" not in reply and "Ich warte" not in reply
    say(f"antwort {number}: 8 Kinder", delay=661)
    assert chat_plans._answers(say.conn, M1) == {number: ["8 Kinder"]}


def test_the_hold_sees_a_letter(say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    say(LETTER)
    monkeypatch.setattr(chat_facts, "hold", lambda _c, _m, said, _n: "Wer ist das?" if "Brot" in said else None)
    assert say("plane das") == "Wer ist das?" and claude.sent == [] and say.waits == []


# ---- printed commands ----


def test_every_printed_command_of_a_run_is_understood(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    seen = printed(say(f"zeig {number}"))
    assert f"nein {number}" in seen and f"ja {number}" in seen
    claude.answers.append("off")
    seen = printed(say(f"denk {number}"))
    assert seen == [f"denk {number}"]
    assert all(chat_plans.command(one, ()) is not None for one in seen)


def test_guessed_steps_that_come_too_late_are_spread_from_tomorrow_on(say: Chat, claude: Fake) -> None:
    """Friday, 15 January. Claude does not know how near the day is, and must not: it is a birthday of the family."""

    def days(order: str, target: str, *steps: tuple[str, str]) -> dict[str, str]:
        claude.answers.append(answer(*(step(text, day) for text, day in steps), zieltag=target, fragen=[]))
        before = set(open_plans(say.conn))
        say(order)
        new = min(set(open_plans(say.conn)) - before)  # a present is a plan of its own, behind it
        return {one.text: f"{one.due_on:%m-%d}" for one in content(say.conn, new).steps}

    ahead = [("Ort", 42), ("Raum", 40), ("Gäste", 21), ("Hilfe", 14), ("Spiele", 10), ("Kuchen", 1)]
    counted = [(text, f"Zieltag minus {n}") for text, n in ahead]
    found = days("plane Mikas Geburtstag am 29.1.", "2027-01-29", *counted)
    assert found == {
        **{"Ort": "01-16", "Raum": "01-16", "Gäste": "01-17", "Hilfe": "01-18"},
        **{"Spiele": "01-19", "Kuchen": "01-28"},
    }
    assert "Geburtstag am DATUM_1" in claude.text
    assert not any(told in claude.text for told in ("29.1", "01-29", "29. Januar", "Wochen", "14"))
    # a named day stays, also as the first one that still fits; without one it is a week at most
    order, named = "plane Theater am 20.2., Karten bis 18.1.", ("Karten", "2027-01-18")
    late = [(f"Schritt {n}", f"Zieltag minus {60 - n}") for n in range(4)]
    assert list(days(order, "2027-02-20", *late, named).values()) == ["01-16", "01-16", "01-17", "01-17", "01-18"]
    assert list(days("plane Zoo am 20.2.", "2027-02-20", *late).values()) == ["01-16", "01-17", "01-19", "01-21"]
    # the other parent could read a present from a gap: it takes no day from the steps for both
    present = ("Geschenk für Jonas kaufen", "Zieltag minus 34")  # Sunday, 17 January
    assert list(days("plane Kino am 20.2.", "2027-02-20", *late, present).values()) == [
        *("01-16", "01-17", "01-19", "01-21")
    ]
    # nothing guessed is put behind a deadline of today
    due = ("Karten", "2027-01-15")
    assert set(days("plane Zirkus am 20.2., Karten bis heute 15.1.", "2027-02-20", *late, due).values()) == {"01-15"}
    # no room: what should be done before tomorrow is for today
    assert set(days("plane Oper am 16.1.", "2027-01-16", *late).values()) == {"01-15"}


# ---- what a parent has noted (part W9-9) ----


def test_a_draft_has_a_drawn_gap_and_what_its_reader_has_noted(say: Chat, claude: Fake) -> None:
    [number, other] = [active(say.conn, plan(name)) for name in ("Theater mit Mika", "Zoo")]
    assert memory.keep_answers(say.conn, M2, number, [("Wer kommt?", "Oma Erna kommt mit")], NOW)
    say(f"antwort {number}: 8 Kinder, bei uns daheim")
    say(f"antwort {number}: 9 Brote für alle", me=M2)
    say(f"antwort {other}: 7 Affen")
    claude.answers += [
        {"text": "Kommt! Bitte sagt bis ______ Bescheid (Tel. ____).", "luecken": ["Tag ___"]},
        *({"text": f"Kommt ___, {bad}", "luecken": []} for bad in ("KIND___1", "____KIND_1", "KIND_", "_1")),
        {"text": "Name:______ und __ Kinder", "luecken": []},
    ]
    said = say(f"vorbereiten {number}: Einladung")
    assert "Bitte sagt bis … Bescheid (Tel. …)." in said and "„Tag …“" in said
    assert claude.sent[-1].texts[-8:] == (
        "Bisherige Frage:",
        "Wer kommt?",
        "Antwort der Eltern:",
        "VERWANDTE_1 kommt mit",
        "Antwort der Eltern:",
        "8 Kinder, bei uns daheim",
        "Auftrag der Eltern:",
        "Einladung",
    )
    assert not any(word in claude.text for word in ("Brote", "Affen", "Erna"))
    for _ in range(4):
        assert say(f"vorbereiten {number}: Einladung").startswith("Dazu ist mir nichts Brauchbares eingefallen.")
    assert "Name: … und … Kinder" in say(f"vorbereiten {number}: Einladung") and claude.answers == []
    with pytest.MonkeyPatch.context() as patch:  # every note is asked for names once more, whatever plan it is for
        patch.setattr(chat_facts, "hold", lambda _conn, _me, text, _now: "HELD" if "Affen" in text else None)
        assert say(f"vorbereiten {number}: Einladung") == "HELD"
    for text, is_taken in (("Kekse bis ___ holen", False), ("Kekse holen", True)):  # only a draft has gaps
        claude.answers += [answer(step(text, "2027-01-20"))]
        assert ("Kekse" in say(f"denk {number}")) is is_taken and claude.answers == []


def test_in_the_evening_moss_asks_once_about_notes_that_wait(say: Chat, claude: Fake) -> None:
    number = active(say.conn, plan())
    work = (Step(f"Karte {n} holen", TODAY + timedelta(days=n), True, "member", M1) for n in range(5))
    active(say.conn, plan("Zoo", steps=tuple(work)))
    active(say.conn, plan("Kino", steps=(Step("Plätze holen", TODAY, True, "member", M2),)))
    asks = "Zu „Theater“ hast du mir 2 Antworten gegeben, die noch nicht eingeplant sind."

    def evening(days: int) -> dict[int, str]:
        sent: list[Outbound] = []
        moss = Round(say.conn, "cli", None, sent.append, chat_plans.end_talk, OFF)
        moss.run(int((datetime.combine(TODAY, time(18, 5), TZ) + timedelta(days=days)).timestamp()))
        return {{"local": M1, "other": M2}[out.recipient.id]: out.text for out in sent if "Heute noch" in out.text}

    def at(clock: int) -> int:
        return int((datetime.combine(TODAY, time(clock), TZ) - NOW_DT).total_seconds())

    say(f"antwort {number}: 8 Kinder")
    say(f"antwort {number}: bei uns daheim")
    closed = active(say.conn, plan("Oper"))  # noted last, but over by the evening
    say(f"antwort {closed}: 3 Karten")
    say.conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (NOW, closed))
    first = evening(0)
    ask = f"\n{asks} Soll ich damit neu nachdenken? Danach lest ihr das beide."
    assert first[M1].endswith(ask)
    wish, asked_at = "Erinnere mich morgen um 9 Uhr an Brot", int(NOW_DT.timestamp()) + at(19)
    assert "Passt das so?" in say(wish, delay=at(19)) and "Gut, ich erinnere" in say(
        "ja", delay=at(19)
    )  # another question
    assert "nachdenken" not in say("ja", delay=at(19)) and claude.sent == []
    chat_plans.ask_about_notes(say.conn, M1, number, asked_at)
    chat_plans.end_visits_after(M1, "Welcher Tag?")  # any reply that asks something
    assert "nachdenken" not in say("ja", delay=at(19)) and claude.sent == []
    say(wish, delay=at(19))
    chat_plans.ask_about_notes(say.conn, M1, number, asked_at)
    assert "Gut, ich erinnere" in say("ja", delay=at(19)) and claude.sent == []
    chat_plans.ask_about_notes(say.conn, M1, number, asked_at)
    assert "nachdenken" not in say("ja", delay=at(8) + 86400) and claude.sent == []  # another day
    receipt.begin(0)  # back to the evening
    chat_plans.ask_about_notes(say.conn, M1, number, asked_at)
    assert "Schreib: zurück" in say("programm ist gelesen", delay=at(19) + 60)
    assert "nachdenken" not in say("ja", delay=at(19) + 120) and claude.sent == []  # not the last thing any more
    asked_at += 180
    receipt.note_text(M1, receipt.LastText("briefing", asked_at))
    chat_plans.ask_about_notes(say.conn, M1, number, asked_at)
    assert M2 in first and "Theater" not in first[M2]
    claude.answers += ["net", {"schritte": [], "fragen": []}]
    assert say("ok", delay=at(19) + 180) and claude.sent == []  # it may mean the step above
    assert "Nachdenken" in say("ja", delay=at(19) + 180) and "8 Kinder" in claude.text
    assert "Deine Antworten" not in evening(1)[M1]  # nobody is asked twice
    say(f"antwort {number}: um 15 Uhr", delay=at(20))
    assert "3 Antworten" in evening(3)[M1]
    assert say("nein", delay=at(19) + 3 * 86400).startswith("Gut, es bleibt notiert.")
    assert "nachdenken" not in evening(4)[M1] and len(claude.sent) == 1
