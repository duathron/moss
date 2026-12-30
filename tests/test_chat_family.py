"""Part V9, task 3: the questions about the family and what the parents tell, through `chat.respond` with the real
memory, the real filter and a Claude that fails the test when it is asked unexpectedly."""

import importlib
import itertools
import logging
import re
import sys
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from zlib import crc32

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import DAY, active, add, dump, plan, seen, set_status

from moss import (
    agenda,
    chat,
    chat_facts,
    chat_family,
    chat_over,
    chat_plans,
    cli_text,
    family,
    keep,
    memory,
    privacy,
    receipt,
    store,
)
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Fact, Rhythm, Word

UNCLEAR = Reading("unklar", None, None)
RIGHT = " Passt das so?"
DAY_LONG = timedelta(days=1)
Q = cli_text.QUESTION_TEXTS
FREE = "Wo ist eigentlich der Elternabend in der Schule?"


class Talk:
    """One family and one clock. Every message is one second after the one before, unless `at` or `wait` moves it."""

    def __init__(self, path: Path) -> None:
        self.w = World(path)
        self.conn = self.w.conn
        self.now = 0
        self.asked = 0  # requests to Claude so far

    def say(self, text: str, *script: Any, member: int = M1) -> str:
        self.now += 1
        claude = ScriptedClaude(*script)
        at = NOW_DT + timedelta(seconds=self.now)
        engine = make_engine(claude, wall_start=at).engine
        out = chat.respond(self.conn, member, Inbound(CLI_LOCAL, text), at, engine=engine)
        assert self.conn.in_transaction is False
        self.asked += claude.reads
        assert claude.reads == len(script), f"{claude.reads} requests for {text!r}"
        return "\n".join(one.text for one in out)  # the first hello is a message of its own

    def all(self, *texts: str, member: int = M1) -> str:
        """Several messages; the reply to the last one."""
        return [self.say(text, member=member) for text in texts][-1]

    def wait(self, seconds: int) -> None:
        self.now += seconds

    def stored(self, status: str = "proposed") -> list[str]:
        return [
            memory.label(e.content)
            for kind in ("fact", "rhythm", "stock")
            for e in memory.entries(self.conn, M1, kind, status)
        ]

    def names(self) -> set[str]:
        return {n.name for n in memory.names(self.conn)}

    def sent(self, text: str) -> str:
        """What the real filter would send for a text of the first parent."""
        names, words = family.for_filter(self.conn, M1)
        piece = privacy.Piece(text=text, private=False, health=False, creator=M1)
        options: dict[str, Any] = {"asked_by": M1, "today": NOW_DT.date(), "birthday": None}
        out = privacy.outgoing("verstehen", [piece], names=names, plain_words=words, **options)
        assert isinstance(out, privacy.Filtered)
        return out.texts[0]

    def until(self, topic: str, member: int = M1) -> str:
        """A round in which everything before `topic` is left out."""
        reply = self.say("Fragen", member=member)
        for _ in range(12):
            if Q[topic].partition("{name}")[0] in reply:
                return reply
            reply = self.say("Überspringen", member=member)
        raise AssertionError(topic)


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def child(name: str = "Mia", born: date | None = date(2022, 1, 5), **more: Any) -> Fact:
    return Fact("person", name, role="child", born_on=born, **more)


def settle_base(t: Talk, *, animal: bool = False, children: tuple[str, ...] = ()) -> None:
    """All seven base questions have an answer."""
    anna = active(t.conn, Fact("person", "Anna Muster", role="parent"))
    active(t.conn, Fact("person", "Jonas Muster", role="parent"))
    t.conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (anna, M1))
    for name in children:
        active(t.conn, child(name))
    for topic, there in (("children", children), ("animals", animal), ("institutions", ()), ("address", ())):
        if not there:
            store.set_topic_state(t.conn, store.TopicState(topic, None, None, "none", 1, NOW, None))
    if animal:
        active(t.conn, Fact("animal", "Filou"))
    active(t.conn, Rhythm("Papiermüll", date(2027, 1, 20), 1, "week", 1, None))


# ---- the dialogues of the plan ---------------------------------------------------------------------------------------


def test_g1_g2_g5_a_whole_round(t: Talk) -> None:
    hello = t.say("Hallo")
    assert hello == f"{cli_text.HELLO_TEXT}\n{Q['self']}"
    assert t.say("Anna Muster") == "Du heißt Anna Muster." + RIGHT
    assert t.say("ja") == f"Ist notiert: „Anna Muster“.\n{Q['partner']}"
    assert t.say("Jonas Muster") == "Jonas Muster ist der andere Elternteil." + RIGHT
    assert t.say("ja") == f"Ist notiert: „Jonas Muster“.\n{Q['children']}"
    assert t.say("Mia 5.1.2022 und Ben 12.8.2024") == "Mia ist euer Kind, geboren am 05.01.2022." + RIGHT
    assert t.say("ja") == "Ist notiert: „Mia“.\nBen ist euer Kind, geboren am 12.08.2024." + RIGHT
    assert t.say("ja") == f"Ist notiert: „Ben“.\n{Q['institutions']}"
    assert t.say("Kita Sonnenschein").endswith("„Kita Sonnenschein“ ist eure Kita oder Schule." + RIGHT)
    assert t.say("ja").endswith(Q["animals"])
    assert t.say("Filou") == "„Filou“ ist ein Tier von euch." + RIGHT
    assert t.say("ja").endswith(Q["address"])
    assert t.say("Lange Reihe 12, 12345 Musterstadt") == "„Lange Reihe“ gehört zu eurer Adresse." + RIGHT
    assert t.say("ja") == "Ist notiert: „Lange Reihe“.\n„Musterstadt“ gehört zu eurer Adresse." + RIGHT
    assert t.say("ja").endswith(Q["paper"])
    asked = t.say("mittwochs")
    assert asked.startswith(
        "„Papiermüll“, jeden Mittwoch, zuerst am 20.01.2027. Ich melde mich am Dienstag um 19:00 Uhr."
    )
    # two shoe sizes, food, relatives, circumstances
    assert t.say("ja") == (
        "Ist notiert: „Papiermüll“.\nDas Wichtigste weiß ich jetzt. Ich hätte noch 5 Fragen, zum Beispiel "
        "zu Schuhgrößen. Wenn du magst, schreib: Fragen"
    )
    assert t.stored() == [] and t.asked == 0
    assert store.person_of(t.conn, M1) == 1
    assert t.say("ok") == "Gut."
    t.say(FREE)  # the round is over, the ten minutes are not
    t.wait(601)
    t.say(FREE, UNCLEAR)


def test_g5_the_other_questions_come_with_fragen_only(t: Talk) -> None:
    settle_base(t, animal=True, children=("Mia",))
    assert t.say("Fragen") == Q["shoe"].format(name="„Mia“")
    assert t.say("27") == (
        "Mia ist euer Kind, geboren am 05.01.2022, Schuhgröße 27 (gemessen am 15.01.2027). "
        "Bisher: Mia ist euer Kind, geboren am 05.01.2022." + RIGHT
    )
    assert t.say("ja") == f"Ist notiert: „Mia“.\n{Q['food'].format(name='„Filou“')}"
    assert t.say("Katzenfutter: 40 Dosen, 2 am Tag").startswith("„Katzenfutter (Dosen)“: heute 40, 2 am Tag.")
    assert t.say("ja").endswith(Q["relatives"])
    assert t.say("Oma Erna 13.02.1955") == "Erna, Oma, geboren am 13.02.1955." + RIGHT
    assert t.say("ja").endswith(Q["circumstances"])
    assert t.say("Bei uns springt selten jemand ein").startswith(
        "„Bei uns springt selten jemand ein“, daran denke ich beim Planen."
    )
    assert t.say("ja").endswith(cli_text.NO_MORE_TEXT)
    assert t.say("Fragen") == cli_text.NO_MORE_TEXT
    assert t.stored() == []


def test_g3_a_name_corrected_and_refused(t: Talk) -> None:
    t.until("animals")
    t.say("Filu")
    assert t.say("Soso") == (
        "Kurz ja oder nein: „Filu“ ist ein Tier von euch. Passt das so? Heißt es anders, schreib: Nein, …"
    )
    assert t.say("Nein, Filou") == "„Filou“ ist ein Tier von euch." + RIGHT
    assert t.stored() == ["Filou"]
    assert t.say("nein") == f"Gut, „Filou“ lasse ich weg.\n{cli_text.AGAIN_TEXTS['animals']}"
    t.say("Minka")
    second = t.say("nein")
    assert second.endswith(f"{cli_text.GAP_TEXTS['animals']}\n{Q['address']}")
    assert t.stored() == []


def test_g4_left_out_with_the_reason(t: Talk) -> None:
    t.until("address")
    assert t.say("Überspringen") == f"Gut. {cli_text.GAP_TEXTS['address']}\n{Q['paper']}"


def test_g6_the_answer_does_not_fit(t: Talk) -> None:
    t.until("address")
    assert t.say("sind gerade umgezogen") == cli_text.ANSWER_HINTS["address"]
    assert t.say("ach egal") == f"Gut, eure Straße lasse ich aus. {cli_text.GAP_TEXTS['address']}\n{Q['paper']}"


def test_g7_late_answers(t: Talk) -> None:
    t.until("animals")
    t.wait(3 * DAY)
    assert t.say("Filou ist unser Kater") == "„Filou“ ist ein Tier von euch." + RIGHT
    t.wait(660)
    assert t.say("ja") == (
        "Das ist mehr als 10 Minuten her. Der Vorschlag bleibt offen.\n„Filou“ ist ein Tier von euch." + RIGHT
    )
    assert t.stored() == ["Filou"]
    assert t.say("ja") == "Ist notiert: „Filou“."


@pytest.mark.parametrize(
    ("topic", "answer", "then"),
    [("animals", "Filou", Q["address"])],
)
def test_g7_a_late_yes_in_a_round_goes_on_with_it(t: Talk, topic: str, answer: str, then: str) -> None:
    t.until(topic)
    t.say(answer)
    t.wait(660)
    t.say("ja")
    assert then in t.say("ja")


def test_g7_a_bare_name_after_ten_minutes_is_a_message_like_any_other(t: Talk) -> None:
    t.until("animals")
    t.wait(601)
    t.say("Filou", UNCLEAR)
    assert t.stored() == []


@pytest.mark.parametrize(
    ("message", "reply"),
    [("Ich heiße Anna Muster", "Du heißt Anna Muster.")],
)
def test_g8_f15_a_sentence_is_only_proposed(t: Talk, message: str, reply: str) -> None:
    said = t.say(message)
    assert said.startswith(reply)
    assert t.stored("active") == []
    assert len(t.stored()) == said.endswith(RIGHT)
    assert t.asked == 0


# ---- F1: the name reaches the filter ---------------------------------------------------------------------------------

SOFA = "Lass Filou bitte nicht aufs Sofa"


def test_f1_a_name_is_hidden_from_the_moment_it_is_shown(t: Talk) -> None:
    t.until("institutions")
    kita = "Das Sommerfest der Sonnenschein ist am Freitag"
    place = "Stadtfest in Musterstadt"
    assert t.sent(SOFA) == SOFA and "KITA_1" not in t.sent(kita) and "ORT_1" not in t.sent(place)
    t.say("Kita Sonnenschein")
    assert t.sent(kita) == "Das Sommerfest der KITA_1 ist am Freitag"
    t.say("ja")
    assert t.sent(kita) == "Das Sommerfest der KITA_1 ist am Freitag"
    t.say("Filou")
    assert t.sent(SOFA) == "Lass TIER_1 bitte nicht aufs Sofa"
    t.say("ja")
    assert t.sent(SOFA) == "Lass TIER_1 bitte nicht aufs Sofa"
    t.say("Im Winkel, Musterstadt")
    assert t.sent(place) == "Stadtfest in ORT_1"  # the second one too, before moss has asked about it
    t.say("ja")
    assert "Winkel" not in t.sent("Wir treffen uns Im Winkel")
    t.say("ja")
    assert t.sent(place) == "Stadtfest in ORT_1"


def test_f1_no_name_no_protection_and_moss_has_said_so(t: Talk) -> None:
    t.until("animals")
    t.all("Filou", "nein", "Filou")
    assert cli_text.GAP_TEXTS["animals"] in t.say("nein")
    assert t.sent(SOFA) == SOFA


# ---- F3: nothing short goes to Claude --------------------------------------------------------------------------------

TOPICS = ["self", "partner", "children", "institutions", "animals", "address", "paper"]
TOPICS += ["shoe", "food", "relatives", "circumstances", "birthday"]


def ask_about(t: Talk, topic: str) -> None:
    if topic in chat_family.BASE:
        t.until(topic)
        return
    settle_base(t, animal=True, children=("Mia",))
    if topic == "birthday":
        active(t.conn, child("Ben", None))
    t.until(topic)


@pytest.mark.parametrize(
    ("topic", "text"),
    [
        ("self", "sind gerade umgezogen"),
        ("address", "sind gerade umgezogen"),
        ("animals", "x" * 200),
        ("animals", "ja"),
    ],
)
def test_f3_no_short_answer_goes_out(t: Talk, topic: str, text: str) -> None:
    ask_about(t, topic)
    t.wait(9 * 60)
    t.say(text)  # `say` fails if Claude is asked
    t.say(text)
    assert t.asked == 0 and t.stored("active") == t.stored("active")


@pytest.mark.parametrize("topic", ["animals", "birthday"])
def test_f3_a_long_message_and_a_late_one_take_the_normal_way(t: Talk, topic: str) -> None:
    ask_about(t, topic)
    before = t.stored()
    t.say(("Wir haben heute lange geredet. " * 9)[:201], UNCLEAR)
    t.wait(601)
    t.say("Wo kommt der Bus?", UNCLEAR)
    assert t.stored() == before


@pytest.mark.parametrize("seconds", [599, 600])
def test_f3_ten_minutes_are_ten_minutes(t: Talk, seconds: int) -> None:
    t.until("animals")
    t.wait(seconds)  # and one more for the message
    t.say("Wo kommt der Bus?", *([UNCLEAR] if seconds == 600 else []))


@pytest.mark.parametrize(
    ("message", "text"),
    [("Unsere Kita heißt Sonnenschein", "Filou?")],
)
def test_f3_the_short_question_after_a_sentence_with_a_name_too(t: Talk, message: str, text: str) -> None:
    t.say(message)
    t.say(text)
    t.say(text)
    t.say("Wo kommt der Bus?")
    assert t.asked == 0


@pytest.mark.parametrize("message", ["Papiermüll jeden Mittwoch"])
def test_f3_not_after_a_rhythm_or_a_stock(t: Talk, message: str) -> None:
    t.say(message)
    assert t.say("Wo kommt der Bus?", UNCLEAR).startswith(cli_text.UNDONE_TEXTS["activate"])


def test_f3_a_rhythm_does_not_open_the_way_for_the_name_asked_before(t: Talk) -> None:
    t.until("animals")
    chat_facts.stop_asking(t.conn, M1, NOW + t.now)
    t.say("Papiermüll jeden Mittwoch")
    t.say("Filou")
    assert t.asked == 0


@pytest.mark.parametrize("text", ["Filou"])
def test_f3_right_after_the_questions_were_stopped(t: Talk, text: str) -> None:
    t.until("animals")
    chat_facts.stop_asking(t.conn, M1, NOW + t.now)
    assert t.say(text) == cli_text.STOPPED_TEXT.format(sentence="Unser Tier heißt …")
    assert t.stored() == []
    assert t.say("Filou ist unser Hund").endswith(RIGHT)
    assert t.asked == 0


def test_f3_a_reminder_without_its_time_is_asked_back_by_the_code(t: Talk) -> None:
    t.until("animals")
    assert t.say("Erinnere mich an Filou") == cli_text.NO_TIME_TEXT
    assert t.say("Filou").endswith(RIGHT)


def test_f3_the_other_parent_is_not_held_back(t: Talk) -> None:
    t.until("animals")
    t.say("Wo kommt der Bus?", UNCLEAR, member=M2)


def test_f3_an_answered_name_lets_a_question_go(t: Talk) -> None:
    t.all("Filou ist unser Hund. Papiermüll jeden Mittwoch.", "ja", "ja")
    t.say("Wo kommt der Bus?", UNCLEAR)


# ---- the ten minutes: whatever ends a question, and whatever way a message takes ------------------------------------


@pytest.mark.parametrize(
    "ends",
    [
        ["Unser Hund heißt Sonne", "nein"],
        ["Unser Hund heißt Sonne", "Schluss"],
        ["Unser Hund heißt Sonne", "genau", "vielleicht"],
        ["Unser Hund heißt Sonne", "Papiermüll jeden Mittwoch", "ja"],
        ["address?", "na Lange Reihe eben", "nochmal Lange Reihe"],
        ["animals?", "keine"],
    ],
)
@pytest.mark.parametrize("text", ["ach doch, dann eben Wolke"])
def test_hold_however_the_question_ended(t: Talk, ends: list[str], text: str) -> None:
    active(t.conn, Rhythm("Papiermüll", date(2027, 1, 20), 1, "week", 1, None))  # the address is the last question
    for message in ends:
        t.until(message[:-1]) if message.endswith("?") else t.say(message)
    t.say(text)  # `say` fails if Claude is asked
    t.wait(500)
    t.say(text)
    assert t.asked == 0
    t.wait(700)
    asked = store.asking(t.conn, M1)
    assert asked is not None
    if asked.mode == "stopped":
        t.say(text, UNCLEAR)


def test_hold_after_the_question_that_came_back(t: Talk) -> None:
    store.set_topic_state(t.conn, store.TopicState("animals", None, None, "skipped", 1, NOW - 15 * DAY, None))
    assert t.say(FREE, UNCLEAR).endswith(cli_text.RETURN_TEXTS["animals"])
    t.all("Überspringen", "Sonne", "dann also doch die Sonne")
    assert t.asked == 1


@pytest.mark.parametrize("in_round", [True, False])
def test_hold_after_the_yes_only_a_few_words(t: Talk, in_round: bool) -> None:
    if in_round:
        active(t.conn, Rhythm("Papiermüll", date(2027, 1, 20), 1, "week", 1, None))
        t.until("address")
        t.all("Lange Reihe, Musterstadt", "ja")
    else:
        t.say("Unser Hund heißt Sonne")
    t.say("ja")
    t.say("Wo kommt der Bus?", UNCLEAR)
    t.say("Papiermüll alle 2 Wochen mittwochs")
    t.say("Wo kommt der Bus?", UNCLEAR)
    t.all("und noch Wolke", "und Wolke")
    t.say("Wo kommt der Bus?")  # moss has just asked for a whole sentence with the name
    t.wait(601)
    t.say("und Wolke", UNCLEAR)


def test_hold_the_yes_to_a_rhythm_is_no_yes_to_the_name(t: Talk) -> None:
    t.all("Unser Hund heißt Sonne", "nein", "Papiermüll jeden Mittwoch", "ja", "dann eben die liebe Wolke")
    assert t.asked == 0


@pytest.mark.parametrize(("back", "stopped"), [(1, False), (40 * DAY, True)])
def test_hold_when_the_clock_goes_back(t: Talk, back: int, stopped: bool) -> None:
    t.now = 50 * DAY
    t.until("animals")
    if stopped:
        t.say("Schluss")
    t.wait(-back)
    t.say("ach ja, die Sonne vielleicht")
    asked = store.asking(t.conn, M1)
    assert asked is not None and asked.asked_at <= NOW + t.now
    t.wait(1300)
    t.say("ach ja, die Sonne vielleicht", UNCLEAR)


@pytest.mark.parametrize("back", [40 * DAY])
def test_hold_when_the_clock_goes_back_and_another_message_comes_first(t: Talk, back: int) -> None:
    t.now = 50 * DAY
    t.until("animals")
    t.wait(-back)
    t.say("Hilfe")  # asks for no name and starts nothing: the ten minutes count from here
    t.wait(1300)
    t.say("ach ja, die Sonne vielleicht", UNCLEAR)


def test_hold_a_rhythm_starts_nothing(t: Talk) -> None:
    t.all("Papiermüll jeden Mittwoch", "ja")
    t.say(FREE, UNCLEAR)


def test_hold_a_rhythm_after_the_last_name_holds_only_what_is_short(t: Talk) -> None:
    t.all("Unser Hund heißt Filou", "ja", "Papiermüll jeden Mittwoch", "ja", "und Wolke")
    t.wait(601)
    t.all("Unser Hund heißt Bello", "ja", "Biomüll jeden Montag", "ja")
    t.say(FREE, UNCLEAR)


def test_hold_a_hint_about_a_rhythm_starts_nothing(t: Talk) -> None:
    hint = chat_family._tell(t.conn, M1, chat_facts.Hint("Schreib den Tag dazu.", "paper"), NOW)
    assert hint == "Schreib den Tag dazu." and store.asking(t.conn, M1) is None


def test_hold_a_hint_leaves_the_question_open(t: Talk) -> None:
    t.until("animals")
    assert not t.say("Unsere Schule heißt Grundschule").endswith(RIGHT)
    assert t.say("Filou").endswith("„Filou“ ist ein Tier von euch." + RIGHT)


HINTS_FOR_A_NAME = ["Unser Hund heißt Sonne aber manchmal auch Mond", "Sonne hat Schuhgröße 28"]


@pytest.mark.parametrize("message", HINTS_FOR_A_NAME)
def test_hold_after_a_hint_that_asks_for_a_name(t: Talk, message: str) -> None:
    t.all("Ich heiße Jonas Muster", "ja", member=M2)
    assert not t.say(message).endswith(RIGHT)
    t.all("Sonne", "dann halt doch die Sonne")
    assert t.asked == 0


def test_hold_after_claude_understood_that_there_is_something_to_remember(t: Talk) -> None:
    told = t.say("Übrigens kommt Mia jetzt in die Schule", Reading("wissen eintragen", None, None))
    assert told == cli_text.HOW_TO_TELL_TEXT
    t.all("Sonne", "dann halt doch die Sonne")
    assert t.asked == 1


def test_hold_after_a_list_of_what_is_still_possible(t: Talk) -> None:
    settle_base(t)
    for topic in ("relatives", "circumstances"):
        store.set_topic_state(t.conn, store.TopicState(topic, None, None, "skipped", 1, NOW, None))
    store.set_topic_state(t.conn, store.TopicState("animals", None, None, "skipped", 1, NOW, None))
    assert t.say("Fragen").endswith("Unser Tier heißt …")
    t.say("dann halt doch die Sonne")
    assert t.asked == 0


NAMES_ON_EVERY_WAY = [
    "Sonne",
    "später Sonne",
    "ok Sonne",
    "erledigt Sonne",
    "ja Sonne",
    "Pause Sonne",
    "Denk nach über Sonne",
]


@pytest.mark.parametrize(
    ("before", "text", "claims"),
    [
        *(("", text, True) for text in NAMES_ON_EVERY_WAY),
        ("Papiermüll jeden Mittwoch", "Sonne", True),
        ("", "Sonne", False),
    ],
)
def test_hold_stands_before_claude_whatever_the_way(
    t: Talk, monkeypatch: pytest.MonkeyPatch, before: str, text: str, claims: bool
) -> None:
    t.until("animals")
    if before:
        t.say(before)
    if not claims:  # nobody before it has to help
        monkeypatch.setattr(chat_facts, "claim", lambda *a: None)
        monkeypatch.setattr(chat_plans, "claim", lambda *a: None)
    t.say(text)
    t.say(text)
    assert t.asked == 0


# ---- the yes stores nothing that the question does not show ----------------------------------------------------------


def test_m5_the_birthday_of_an_animal_is_shown(t: Talk) -> None:
    first = "„Filou“ ist ein Tier von euch, geboren am 03.04.2020."
    assert t.say("Filou ist unser Hund, geboren am 3.4.2020") == first + RIGHT
    t.say("ja")
    second = t.say("Filou ist unser Hund, geboren am 5.6.2021")
    assert (
        second
        == f"„Filou“ ist ein Tier von euch, geboren am 05.06.2021. Bisher: {first} {cli_text.WORDS_AGAIN_TEXT}{RIGHT}"
    )


def test_n2_a_known_animal_is_not_unknown(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    assert t.say("Filou hat am 3.4.2020 Geburtstag").startswith("„Filou“ ist ein Tier von euch, geboren am 03.04.2020.")
    assert t.say("ja") == "Ist notiert: „Filou“."
    assert t.say("Filou hat Schuhgröße 28") == (
        "Das kann ich mir dazu nicht merken. Ich weiß: „Filou“ ist ein Tier von euch, geboren am 03.04.2020."
    )


def test_one_parent_as_the_other_is_shown(t: Talk) -> None:
    active(t.conn, Fact("person", "Jonas Muster", role="parent"))
    t.all("Ich heiße Anna Muster", "ja")
    asked = "Du heißt Jonas Muster. Bisher: Anna Muster."
    assert t.say("Ich heiße Jonas Muster") == asked + RIGHT
    assert asked in t.say("Danke")


# ---- two parents ---------------------------------------------------------------------------------------------------


def test_two_parents_a_no_never_reaches_what_the_other_one_told(t: Talk) -> None:
    t.say("Unser Hund heißt Bello")
    t.say("Unser Hund heißt Struppi", member=M2)
    t.say("Danke")
    assert t.say("nein") == "Gut, „Bello“ lasse ich weg."
    assert t.stored() == ["Struppi"]
    assert t.say("ja", member=M2) == "Ist notiert: „Struppi“."


def test_two_parents_the_row_of_one_message_survives_a_no(t: Talk) -> None:
    t.say("Unser Hund heißt Bello. Unser Hund heißt Minka. Papiermüll jeden Mittwoch.")
    t.say("Unser Hund heißt Struppi", member=M2)
    t.conn.close()
    t.conn = t.w.conn = store.open_store(t.w.path)
    t.say("Danke")
    assert "„Minka“ ist ein Tier von euch." in t.say("nein")
    assert "„Papiermüll“" in t.say("nein")
    assert "Struppi" not in t.say("nein")
    assert t.stored() == ["Struppi"]


@pytest.mark.parametrize(
    ("first", "second"),
    [("Unser Hund heißt Mia Sophie", "Unser Kind heißt Mia"), ("Unser Hund heißt Bello", "Unser Hund heißt Minka")],
)
def test_two_parents_the_other_one_confirms_the_next_name_first(t: Talk, first: str, second: str) -> None:
    t.until("animals")
    t.say(f"{first}. {second}")
    [one, two] = memory.entries(t.conn, M1, "fact", "proposed")
    assert t.say(f"ja {two.id}", member=M2).startswith("Ist notiert")
    left = t.say("nein")
    assert left.startswith(f"Gut, „{memory.label(one.content)}“ lasse ich weg.\n")
    assert "noch jemand" not in left and any(ask in left for ask in ASKS)
    assert t.stored() == []


@pytest.mark.parametrize(("answer", "theirs"), [("ja", "nein"), ("nein", "ja")])
def test_two_parents_the_other_one_answers_the_first_name(t: Talk, answer: str, theirs: str) -> None:
    t.say("Unser Hund heißt Filou. Unser Hund heißt Minka.")
    [one, _] = memory.entries(t.conn, M1, "fact", "proposed")
    t.say(f"{theirs} {one.id}", member=M2)
    assert t.say(answer).endswith("„Minka“ ist ein Tier von euch." + RIGHT)
    assert t.stored() == ["Minka"]


def test_two_parents_the_other_one_confirms_the_only_name_of_the_round(t: Talk) -> None:
    t.until("animals")
    t.say("Filou")
    [entry] = memory.entries(t.conn, M1, "fact", "proposed")
    t.say(f"ja {entry.id}", member=M2)
    assert t.say("ja").endswith(Q["address"])


def test_two_parents_in_the_same_second(t: Talk) -> None:
    t.say("Unser Hund heißt Bello")
    t.wait(-1)
    t.say("Unser Hund heißt Struppi", member=M2)
    assert t.say("nein") == "Gut, „Bello“ lasse ich weg."


def test_two_messages_are_no_row(t: Talk) -> None:
    t.all("Unser Hund heißt Bello", "Unser Hund heißt Minka", "Unser Hund heißt Bello")
    assert t.say("nein") == "Gut, „Bello“ lasse ich weg."
    assert t.stored() == ["Minka"]


def test_two_parents_moss_says_whose_proposal_it_is(t: Talk) -> None:
    t.say("Unser Hund heißt Struppi", member=M2)
    for topic in ("partner", "children", "institutions"):
        store.set_topic_state(t.conn, store.TopicState(topic, None, None, "none", 0, NOW, None))
    t.say("Fragen")
    assert t.say("Überspringen").endswith("Vom anderen Elternteil: „Struppi“ ist ein Tier von euch." + RIGHT)


def test_two_parents_a_yes_does_not_lead_to_what_the_other_one_told(t: Talk) -> None:
    active(t.conn, child())
    t.say("Unser Hund heißt Bello")
    t.now -= 1  # in the same second
    t.say("Unser Hund heißt Struppi", member=M2)
    assert t.say("ja") == "Ist notiert: „Bello“."
    t.wait(700)
    t.say("Unser Hund heißt Filou")
    t.say("Mia hat Schuhgröße 28", member=M2)  # a change: only the time tells that it is another message
    assert t.say("ja") == "Ist notiert: „Filou“."


@pytest.mark.parametrize(
    ("first", "adds", "name", "one", "two"),
    [
        ("Unser Kind heißt Ida", "Ida ist am 3.2.2020 geboren", "Ida", M1, M2),
        ("Unser Kind heißt Mia", "Unser Kind heißt Mia Beispiel", "Mia Beispiel", M2, M1),
    ],
)
def test_two_parents_who_wrote_the_version_that_is_open(
    t: Talk, first: str, adds: str, name: str, one: int, two: int
) -> None:
    t.say(first, member=one)
    told = t.say(adds, member=two)
    assert told.startswith(f"{name} ist euer Kind") and "Elternteil" not in told  # these are the words of `two`
    assert "Elternteil" not in t.say(f"Was weißt du über {name}?", member=two)
    assert f"„{name}“ vom anderen Elternteil" in t.say("Was weißt du?", member=one)
    assert t.say("Was weißt du?", member=two).count("Elternteil") == 0
    assert t.say("Nein, Ina", member=two).startswith("Ina ist euer Kind")  # `two` may correct it
    assert t.say("Ina ist unser Kind", member=one).startswith("Vom anderen Elternteil: Ina ist euer Kind")
    assert "Heißt es anders" not in t.say("Nein, Eva", member=one)  # `one` may not
    assert t.stored() == ["Ina"]


@pytest.mark.parametrize(("answer", "who"), [("ja", M1), ("nein", M2)])
def test_two_parents_each_answers_the_changed_proposal(t: Talk, answer: str, who: int) -> None:
    t.say("Unser Kind heißt Ida")
    t.say("Ida ist am 3.2.2020 geboren", member=M2)
    if who == M1:
        assert t.say("Ida ist unser Kind").startswith(
            "Vom anderen Elternteil: Ida ist euer Kind, geboren am 03.02.2020."
        )
    t.say(answer, member=who)
    assert t.stored("active") == (["Ida"] if answer == "ja" else []) and t.stored() == []


def test_two_parents_the_first_one_writes_again(t: Talk) -> None:
    t.say("Unser Kind heißt Ida")
    t.say("Ida ist am 3.2.2020 geboren", member=M2)
    assert "Elternteil" not in t.say("Ida hat Schuhgröße 28")
    assert t.say("Ida ist unser Kind", member=M2).startswith("Vom anderen Elternteil: Ida")
    [entry] = memory.entries(t.conn, M1, "fact", "proposed")
    assert entry.created_by == M1


def test_two_parents_who_only_says_the_same_again_has_not_written_it(t: Talk) -> None:
    t.say("Unser Kind heißt Ida")
    assert t.say("Unser Kind heißt Ida", member=M2).startswith("Vom anderen Elternteil: Ida")
    assert "Vom anderen Elternteil: Ida ist" in t.say("Ida ist unser Kind. Unser Hund heißt Filou.", member=M2)


def test_two_parents_no_other_name_for_what_the_other_one_told(t: Talk) -> None:
    t.say("Unser Hund heißt Struppi", member=M2)
    t.say("Unser Hund heißt Struppi")
    asked = "Kurz ja oder nein: Vom anderen Elternteil: „Struppi“ ist ein Tier von euch. Passt das so?"
    assert t.say("Nein, Bello") == asked
    assert t.stored() == ["Struppi"]


def test_two_parents_a_question_open_with_one_is_not_left_out_by_the_other(t: Talk) -> None:
    for member in (M1, M2):
        reply = t.say("Fragen", member=member)
        while Q["children"] not in reply:
            reply = t.say("Überspringen", member=member)
    assert "lasse ich aus" not in t.all("blaue Autos fahren schnell", "ach was weiß ich", member=M2)
    assert [s.closed for s in store.topic_states(t.conn) if s.topic == "children"] == [None]
    assert t.say("Mia 5.1.2022").startswith("Mia ist euer Kind")


def test_two_parents_a_round_of_the_other_one_does_not_count(t: Talk) -> None:
    for _ in range(4):
        for member in (M1, M2):
            t.until("address", member=member)
            t.say("Schluss", member=member)
    assert t.until("address").endswith(Q["address"])


@pytest.mark.parametrize("word", ["Fragen"])
def test_f9_asking_for_the_question_does_not_count(t: Talk, word: str) -> None:
    assert {t.say(word).splitlines()[-1] for _ in range(6)} == {Q["self"]}


def test_f9_something_in_between_never_counts(t: Talk) -> None:
    t.until("animals")
    t.all("Erna ist unsere Oma", "nein", "Emma ist unsere Oma", "nein", "Berta ist unsere Oma", "Soso")
    assert t.say("Soso").endswith(Q["animals"])


@pytest.mark.parametrize("text", ["keine Kinder"])
def test_none_of_something_else_is_no_answer(t: Talk, text: str) -> None:
    t.until("animals")
    assert t.say(text) == cli_text.ANSWER_HINTS["animals"]
    assert [s.closed for s in store.topic_states(t.conn) if s.topic == "animals"] == [None]


@pytest.mark.parametrize(
    ("topic", "text"),
    [("paper", "kein Papiermüll")],
)
def test_none_with_the_noun_of_the_question(t: Talk, topic: str, text: str) -> None:
    t.until(topic)
    t.say(text)
    assert "none" in [s.closed for s in store.topic_states(t.conn) if s.topic == topic]


@pytest.mark.parametrize("how", ["Schluss", "silence"])
def test_f16_what_the_end_cut_off_comes_back_too(t: Talk, how: str) -> None:
    t.say("Hallo")
    if how == "Schluss":
        t.say(how)
    start = t.now
    t.now = start + 14 * DAY - 700
    assert "Übrigens" not in t.say(FREE, UNCLEAR)
    replies = []
    t.now = start + 14 * DAY + 60
    for _ in range(6):
        replies.append(t.say(FREE, UNCLEAR))
        t.wait(14 * DAY)
    for topic, reply in zip(chat_family.FOR_FILTER, replies[:3], strict=True):
        assert cli_text.RETURN_TEXTS[topic] in reply
    assert not any("Übrigens" in reply for reply in replies[3:])


# ---- a longer name ---------------------------------------------------------------------------------------------------


def test_a_second_child_with_a_longer_name(t: Talk) -> None:
    active(t.conn, child())
    assert "Bisher: Mia." in t.say("Unser Kind heißt Mia Sophie")
    assert (
        t.say("nein") == "Gut, „Mia“ bleibt, wie es war.\nOder ist das noch jemand? Mia Sophie ist euer Kind." + RIGHT
    )
    assert t.say("ja") == "Ist notiert: „Mia Sophie“."
    assert sorted(t.stored("active")) == ["Mia", "Mia Sophie"]


@pytest.mark.parametrize(
    ("new", "is_said"),
    [
        (Fact("person", "Mia Sophie", role="child"), True),
        (Fact("person", "Mia", ("Mimi",), role="child"), True),
        (Fact("person", "Mia", role="child", born_on=date(2022, 1, 5)), True),
        (Fact("person", "Mia", role="child", shoe_size=28, measured_on=date(2027, 1, 15)), False),
    ],
)
def test_a_change_of_what_the_filter_hides_says_that_words_are_asked_again(t: Talk, new: Fact, is_said: bool) -> None:
    for old, change in ((Fact("person", "Mia", role="child"), new), (new, Fact("person", "Mia", role="child"))):
        number = active(t.conn, old)
        proposal = memory.propose_change(t.conn, M1, number, change, health=False, now=NOW)
        entry = memory.entry(t.conn, M1, proposal)
        assert entry is not None
        assert (cli_text.WORDS_AGAIN_TEXT in chat_family._question_text(t.conn, M1, entry, NOW)) is is_said


LONG = "Lass Mia bitte nicht mehr so lange aufs Sofa"


@pytest.mark.parametrize("how", ["asked", "number", "number of the other parent"])
def test_a_change_that_takes_a_name_out_says_so_and_the_ten_minutes_begin_with_the_yes(t: Talk, how: str) -> None:
    active(t.conn, child())
    asked = t.say("Unser Kind heißt Mia Sophie")
    opened = cli_text.OPENED_TEXT.format(names="„Mia“")
    assert asked.endswith(f" {cli_text.WORDS_AGAIN_TEXT} {opened}{RIGHT}")
    member = M2 if how == "number of the other parent" else M1
    if how == "asked":
        t.wait(500)
        assert t.say("ja") == "Ist notiert: „Mia Sophie“."
    else:
        t.wait(DAY)
        [entry] = memory.entries(t.conn, M1, "fact", "proposed")
        said = t.say(f"ja {entry.id}", member=member)
        assert said == f"Ist notiert: „Mia Sophie“.\n{cli_text.OLD_NAME_TEXT}"
    t.wait(500)
    for text in ("Mia", LONG):
        t.say(text, member=member)
    assert t.asked == 0


def test_a_change_that_takes_no_name_out_lets_long_messages_go_after_the_yes(t: Talk) -> None:
    active(t.conn, child())
    assert "Danach kann" not in t.say("Mia hat Schuhgröße 28")
    t.say("ja")
    t.say(LONG, UNCLEAR)
    assert "Danach kann" not in t.say("Mia hat am 6.2.2022 Geburtstag")
    t.say("ja")
    t.say(LONG, UNCLEAR)


def test_a_change_that_is_corrected_before_the_yes_still_takes_the_old_name_out(t: Talk) -> None:
    active(t.conn, child())
    t.say("Unser Kind heißt Mia Sophie")
    assert cli_text.OPENED_TEXT.format(names="„Mia“") in t.say("Nein, Mia Lena")
    t.say("ja")
    t.say(LONG)
    assert t.asked == 0


def test_a_change_of_the_own_entry_names_what_it_takes_out_of_that_entry(t: Talk) -> None:
    """The yes also makes this parent somebody else, and "Bisher" shows who that was."""
    anna = active(t.conn, Fact("person", "Anna Muster", role="parent"))
    jo = active(t.conn, Fact("person", "Jo", role="parent"))
    t.conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (anna, M1))
    entry = memory.entry(t.conn, M1, jo)
    assert entry is not None
    number = chat_family._change(t.conn, M1, entry, Fact("person", "Jo Muster", role="parent"), "", NOW)
    changed = memory.entry(t.conn, M1, number)
    assert changed is not None
    store.link_person(t.conn, M1, number)
    text = chat_family._question_text(t.conn, M1, changed, NOW)
    assert "Bisher: Anna Muster." in text and text.endswith("Claude gehen: „Jo“.")


def test_a_change_that_is_corrected_back_takes_no_name_out(t: Talk) -> None:
    active(t.conn, child())
    number = active(t.conn, child("Lena"))
    for content in (child("Lena Sophie"), child("Lena", shoe_size=28, measured_on=date(2027, 1, 15))):
        entry = memory.entry(t.conn, M1, number)
        assert entry is not None
        number = chat_family._change(t.conn, M1, entry, content, "", NOW)
    assert t.say(f"ja {number}") == "Ist notiert: „Lena“."
    t.say(LONG, UNCLEAR)


@pytest.mark.parametrize("message", ["Filou ist unser Hund"])
def test_a_proposal_that_moss_shows_is_marked_as_shown_for_this_parent_only(t: Talk, message: str) -> None:
    """By this marker the briefings (part V10) tell what is new for a parent. A new version is new again."""

    def shown(member: int, number: int) -> str | None:
        return memory.marker(t.conn, f"shown-{member}-{number}")

    today = NOW_DT.date().isoformat()
    t.say(message)
    [first] = [e.id for kind in ("fact", "rhythm") for e in memory.entries(t.conn, M1, kind, "proposed")]
    assert (shown(M1, first), shown(M2, first)) == (today, None)
    assert t.say(message, member=M2).startswith("Vom anderen Elternteil: ")
    assert shown(M2, first) == today
    entry = memory.entry(t.conn, M1, first)
    assert entry is not None
    second = chat_family._change(t.conn, M1, entry, entry.content, "", NOW)
    assert (shown(M1, second), shown(M2, second)) == (None, None)


def test_an_entry_that_names_a_listed_practice_is_health(t: Talk) -> None:
    content, typed = Fact("circumstance", "Bei Quimbel dauert es lange"), "Merke dir: Bei Quimbel dauert es lange"
    assert not chat_family._is_health(t.conn, content, typed)
    active(t.conn, Fact("practice", "Dr. Quimbel"), health=True)
    assert chat_family._is_health(t.conn, content, typed)


def test_a_name_that_was_taken_out_is_told_once(t: Talk) -> None:
    active(t.conn, child())
    t.all("Unser Kind heißt Mia Sophie", "ja", "Mia Sophie hat Schuhgröße 28", "ja")
    t.say(LONG, UNCLEAR)


def test_a_change_of_a_name_says_that_ordinary_words_are_asked_again(t: Talk) -> None:
    words = " Welche Wörter für euch normal sind, vergesse ich dann auch und frage bei Bedarf neu."
    active(t.conn, child())
    asked = t.say("Unser Kind heißt Mia Sophie")
    assert words in asked
    assert words in t.say("blaue Autos fahren schnell")
    t.all("ja")
    assert words not in t.say("Mia Sophie hat Schuhgröße 28")
    assert words not in t.say("Unser Hund heißt Filou")


def test_a_parent_with_a_longer_name_is_nobody_else(t: Talk) -> None:
    anna = active(t.conn, Fact("person", "Anna", role="parent"))
    t.conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (anna, M1))
    assert t.say("Ich heiße Anna Muster").startswith("Du heißt Anna Muster.")
    assert "noch jemand" not in t.say("nein")
    assert t.stored() == []


def test_a_second_child_is_offered_once(t: Talk) -> None:
    active(t.conn, child())
    t.all("Unser Kind heißt Mia Sophie", "nein")
    assert t.say("nein") == "Gut, „Mia Sophie“ lasse ich weg."
    assert t.stored("active") == ["Mia"] and t.stored() == []


def test_a_second_child_with_its_own_birthday(t: Talk) -> None:
    active(t.conn, child())
    assert (
        t.say("Unser Kind heißt Mia Sophie, geboren am 3.4.2024")
        == "Mia Sophie ist euer Kind, geboren am 03.04.2024." + RIGHT
    )
    assert t.stored("active") == ["Mia"]


def test_nein_with_the_name_of_another_entry_changes_nothing(t: Talk) -> None:
    active(t.conn, Fact("animal", "Minka"))
    t.say("Unser Hund heißt Filou")
    assert t.say("Nein, Minka").startswith("Kurz ja oder nein: „Filou“")
    assert t.stored() == ["Filou"] and t.stored("active") == ["Minka"]


def test_the_example_for_food_works_for_the_second_animal(t: Talk) -> None:
    settle_base(t, animal=True)
    active(t.conn, Fact("animal", "Minka"))
    t.until("food")
    example = Q["food"].partition("Zum Beispiel: ")[2]
    assert example == "40 Dosen, 2 am Tag"
    t.all(example, "ja")
    assert t.say(example).startswith("„Futter für Minka (Dosen)“")


# ---- whole evenings of two parents -----------------------------------------------------------------------------------

EVENING = [
    "Hallo",
    "Fragen",
    "Fragen",
    "Schluss",
    "Überspringen",
    "keine",
    "keine Kita",
    "ja",
    "ja",
    "ja",
    "nein",
    "nein",
]
EVENING += ["genau", "blaue Autos fahren schnell", "Wolke", "und Wolke", "später Wolke", "ach nimm halt Sonne dafür"]
EVENING += ["Unser Hund heißt {n}", "{n}", "{n}", "Unser Hund heißt {n}. Unser Hund heißt {m}.", "Unser Kind heißt {n}"]
EVENING += ["Nein, {n}", "Papiermüll jeden Mittwoch", "Unser Hund heißt {n} aber manchmal {m}", "Ich heiße {n} Muster"]
EVENING += ["Erinnere mich morgen um 16 Uhr an Milch", "Lange Reihe, Musterstadt", "mittwochs", "restart"]
EVENING += ["Vergiss {n}", "Vergiss {n}", "Was weißt du?", "Was weißt du über {n}?"]
# whoever writes this has not refused the question and has not answered it wrongly
NO_ANSWER = (
    "Hallo",
    "Fragen",
    "Schluss",
    "ja",
    "Erinnere",
    "Papiermüll",
    "Unser",
    "Ich heiße",
    "später",
    "Vergiss",
    "Was weißt",
)
DOGS = ["Bello", "Struppi", "Minka", "Zausel", "Mia", "Ben", "Rosa", "Filou"]
ASKS = [text.partition("{name}")[0] or text for text in Q.values()]
ASKS += [*cli_text.AGAIN_TEXTS.values(), *cli_text.ANSWER_HINTS.values(), *cli_text.RETURN_TEXTS.values()]
ASKS += ["heißt …", "Ich heiße …", "schreib", "Danach kann wieder", f"Bedarf neu.{RIGHT}"]
ASKS += [
    f"{end}{RIGHT}"
    for end in (
        " ist ein Tier von euch.",
        " ist euer Kind.",
        "Du heißt Anna Muster.",
        "Elternteil.",
        "zu eurer Adresse.",
    )
]


def proposed(t: Talk) -> list[Any]:
    """What is open and new. Not the changes of an active entry: who proposed them is not stored."""
    found = [e for kind in ("fact", "rhythm") for e in memory.entries(t.conn, M1, kind, "proposed")]
    return [e.content for e in found if e.replaces is None]


# Two parents at once: (who, text, seconds since the message before). {n} is another name each time.
TOGETHER = [
    [(M1, "Unser Hund heißt {n}", 5), (M2, "Unser Hund heißt {n}", 0), (M1, "nein", 1), (M2, "ja", 1)],
    [(M2, "Unser Hund heißt {n}", 5), (M1, "Unser Hund heißt {n}. Unser Hund heißt {n}.", 0), (M2, "ja", 0)],
    [
        (M1, "Fragen", 5),
        (M2, "Fragen", 1),
        (M2, "blaue Autos fahren schnell", 1),
        (M2, "blaue Autos fahren schnell", 1),
    ],
    [(M1, "Überspringen", 5), (M2, "Fragen", 1), (M2, "Überspringen", 1), (M1, "Fragen", 1), (M2, "{n}?!", 1)],
    [
        (M1, "{n} ist unser Kind", 5),
        (M2, "SAME ist am 3.2.2020 geboren", 1),
        (M2, "Nein, {n}", 1),
        (M1, "SAME ist unser Kind", 1),
    ],
]


@pytest.mark.parametrize("seed", [1, 4, 9, 10])
def test_evenings_of_two_parents(tmp_path: Path, seed: int) -> None:
    t, rolls = Talk(tmp_path), itertools.count()

    def pick[X](options: list[X]) -> X:  # the same evening for the same seed
        return options[crc32(f"{seed} {next(rolls)}".encode()) % len(options)]

    last_name: dict[int, int] = {}  # when moss last asked this parent for a name or showed one
    let_go: dict[int, bool] = {M1: False, M2: False}
    before: dict[int, str] = {M1: "", M2: ""}  # the last reply to each
    failed: dict[tuple[str, int | None, int | None], int] = {}
    counted: set[tuple[int, int]] = set()
    said: list[str] = []
    wrote: dict[Any, int] = {}  # content that is open: who wrote exactly this
    script: list[tuple[int, str, int]] = []
    same = ""
    for _ in range(60):
        if not script and pick(range(6)) == 0:
            script = list(pick(TOGETHER))
        seconds = pick([1, 1, 1, 1, 1, 5, 60, 400, 700, 2 * DAY, 15 * DAY, -30, -3000])
        member, text = pick([M1, M1, M2]), pick(EVENING)
        if script:
            member, text, seconds = script.pop(0)
        text = text.replace("SAME", same)
        while "{" in text:
            same = pick(DOGS)
            text = text.replace("{n}" if "{n}" in text else "{m}", same, 1)
        t.now += seconds
        if text == "restart":
            t.conn.close()
            t.conn = t.w.conn = store.open_store(t.w.path)
            continue
        was = {(wrote[c], memory.label(c)) for c in proposed(t)}
        asking = {who: store.asking(t.conn, who) for who in (M1, M2)}
        a = asking[member]
        shown = None if a is None or a.proposal is None else memory.entry(t.conn, member, a.proposal)
        is_own = shown is not None and a is not None and a.mode == "single" and wrote.get(shown.content) == member
        closed = {(s.topic, s.about, s.member_id): s.closed for s in store.topic_states(t.conn)}
        for who in (M1, M2):  # what happened to the open questions, seen from outside
            a = store.asking(t.conn, who)
            if a is None or a.mode == "stopped" or (a.mode == "single" and a.proposal is not None):
                continue
            about = a.about if a.topic in ("birthday", "shoe", "food") else None
            key = (a.topic, about, who if a.topic == "self" else None)
            if NOW + t.now - a.asked_at > 600 and (who, a.asked_at) not in counted:
                counted.add((who, a.asked_at))
                failed[key] = failed.get(key, 0) + 1
            elif who == member and not text.startswith(NO_ANSWER):
                failed[key] = failed.get(key, 0) + 1
        claude = ScriptedClaude(UNCLEAR)
        at = NOW_DT + timedelta(seconds=t.now)
        [out] = chat.respond(
            t.conn, member, Inbound(CLI_LOCAL, text), at, engine=make_engine(claude, wall_start=at).engine
        )
        said.append(f"{t.now} {member} {text!r} -> {out.text!r}")
        story = "\n".join(said)
        assert "„“" not in out.text, story
        # nothing short goes past the hold
        if member in last_name:
            last_name[member] = min(last_name[member], t.now)  # a clock that was set back: from now on
        if t.now - last_name.get(member, t.now) > 600:
            del last_name[member]
        if claude.reads and member in last_name:
            assert let_go[member] and len(text.split()) > 3, story
        # nobody deletes or confirms what only the other one has told, without having read whose it is
        wrote = {c: wrote.get(c, member) for c in proposed(t)}
        left = {(author, memory.label(c)) for c, author in wrote.items()}
        for author, name in was - left:
            if author != member and not text.startswith((name, "Ich heiße", "Unser", "Nein,")):
                whose = f"Vom anderen Elternteil: .*{re.escape(name)}|„{name}“ vom anderen Elternteil"
                assert re.search(whose, before[member]), story
        # moss says of nobody's own words that the other one has told them, and says it of the others'
        for author, name in left:
            theirs = f"Vom anderen Elternteil: „{name}“|„{name}“ vom anderen Elternteil"
            if [n for _, n in left].count(name) == 1:
                assert not (author == member and re.search(theirs, out.text)), story
                assert author == member or f"\n{name} ist euer Kind" not in f"\n{out.text}" or "Bisher" in out.text, (
                    story
                )
        # after an answer outside a round only what the same message brought comes next
        if is_own and text in ("ja", "nein") and out.text.startswith(("Gemerkt", "Gut")):
            assert "Vom anderen" not in out.text, story
        # no question is left out that this family has not left unanswered twice
        for s in store.topic_states(t.conn):
            key = (s.topic, s.about, s.member_id)
            if s.closed == "skipped" and closed.get(key) is None:
                assert text == "Überspringen" or failed.get(key, 0) >= 2, story
                o = asking[M1 if member == M2 else M2]
                about = None if o is None or o.topic not in ("birthday", "shoe", "food") else o.about
                is_open = o is not None and o.mode == "round" and 0 <= NOW + t.now - o.asked_at <= 600
                assert not (o and is_open and text != "Überspringen" and key == (o.topic, about, None)), story
        if any(ask in out.text for ask in ASKS) or (
            out.text.startswith("Ist vergessen und gelöscht.") and member in last_name
        ):
            last_name[member], let_go[member] = t.now, False
        elif text == "ja" and "Gemerkt" in out.text and "Papiermüll" not in out.text:
            let_go[member] = True
            if "Danach kann wieder" in before[member]:
                last_name[member], let_go[member] = t.now, False
        before[member] = out.text
    t.w.close()


@pytest.mark.parametrize("between", [True, False])
def test_an_answer_to_a_proposal_that_is_gone_does_not_count_for_the_question(t: Talk, between: bool) -> None:
    """The other parent has refused the proposal meanwhile. moss has the question of the round once more."""
    t.until("animals")
    t.say("Papiermüll jeden Mittwoch" if between else "Filou")
    if not between:
        t.say("Soso")  # no answer to the proposal: it does not count for the question behind it
    [number] = [e.id for kind in ("fact", "rhythm") for e in memory.entries(t.conn, M1, kind, "proposed")]
    t.say(f"nein {number}", member=M2)
    assert "lasse ich aus" not in t.say("Soso")
    assert "lasse ich aus" in t.say("Soso")


# ---- F4: another message is no answer --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "reply"),
    [("Papiermüll jeden Mittwoch", "„Papiermüll“, jeden Mittwoch")],
)
def test_f4_a_message_moss_knows_runs_and_the_question_stays(t: Talk, message: str, reply: str) -> None:
    t.until("animals")
    assert t.say(message).startswith(reply)
    assert not any(e.content.kind == "animal" for e in memory.entries(t.conn, M1, "fact", "proposed"))
    assert t.say("Filou").endswith("„Filou“ ist ein Tier von euch." + RIGHT)


def test_f4_the_yes_to_a_rhythm_does_not_go_on(t: Talk) -> None:
    t.until("animals")
    t.say("Papiermüll jeden Mittwoch")
    assert t.say("ja") == "Ist notiert: „Papiermüll“."
    assert t.say("Filou").startswith("„Filou“ ist ein Tier von euch.")


def test_f4_a_command_about_a_plan_goes_to_its_owner(t: Talk) -> None:
    t.until("animals")
    assert t.say("erledigt 14").startswith("Unter 14 finde ich keinen offenen Schritt.")
    assert t.say("Filou").endswith(RIGHT)


def test_f4_another_name_in_the_round_comes_back_to_the_question(t: Talk) -> None:
    t.until("animals")
    assert t.say("Erna ist unsere Oma") == "Erna, Oma." + RIGHT
    assert t.say("Soso").startswith("Kurz ja oder nein: Erna, Oma.")
    assert t.say("ja") == f"Ist notiert: „Erna“.\n{Q['animals']}"


@pytest.mark.parametrize("word", ["ja"])
def test_f4_a_bare_yes_or_no_shows_the_example_and_is_no_answer(t: Talk, word: str) -> None:
    t.until("animals")
    t.all("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "ok")
    for _ in range(3):
        assert t.say(word) == cli_text.ANSWER_HINTS["animals"]


def test_f4_a_letter_of_the_kita_takes_the_normal_way(t: Talk) -> None:
    t.until("animals")
    t.say("Liebe Eltern, am Freitag basteln wir Laternen. " * 6, UNCLEAR)
    assert t.stored() == []


# ---- F9: every question twice at most --------------------------------------------------------------------------------


def questions_of(replies: list[str]) -> list[str]:
    heads = {topic: text.partition("{name}")[0] or text for topic, text in Q.items()}
    return [topic for reply in replies for topic, head in heads.items() if head in reply]


@pytest.mark.parametrize("word", ["Überspringen"])
def test_f9_a_round_ends_after_the_seventh_question(t: Talk, word: str) -> None:
    replies = [t.say("Fragen")]
    while cli_text.ALL_ASKED_TEXT not in replies[-1]:
        replies.append(t.say("Überspringen" if "Wie heißt du?" in replies[-1] else word))
        assert len(replies) < 12
    assert questions_of(replies) == list(chat_family.BASE)
    more = [t.say("Fragen")]
    while cli_text.NO_MORE_TEXT not in more[-1]:
        more.append(t.say("Überspringen"))
        assert len(more) < 6
    assert questions_of(more) == ["relatives", "circumstances"]
    assert t.say("Fragen").startswith(cli_text.NO_MORE_TEXT)


def test_f9_silence_counts_as_left_out_after_the_second_time(t: Talk) -> None:
    seen = []
    for _ in range(20):
        t.wait(DAY)
        seen += questions_of([t.say("Fragen")])
    assert {topic: seen.count(topic) for topic in seen} == dict.fromkeys([*chat_family.BASE, *seen], 2)
    assert set(seen) == {*chat_family.BASE, "relatives", "circumstances"}


def test_f9_what_is_known_is_never_asked(t: Talk) -> None:
    active(t.conn, Fact("person", "Jonas Muster", role="parent"))
    active(t.conn, child())
    active(t.conn, Fact("institution", "Kita Sonnenschein"))
    active(t.conn, Rhythm("Altpapier", date(2027, 1, 20), 1, "week", 1, None))
    replies = [t.say("Fragen"), t.say("Überspringen"), t.say("Überspringen"), t.say("Überspringen")]
    assert questions_of(replies) == ["self", "animals", "address"]


def test_f9_the_second_parent_gets_only_the_first_question_and_the_gaps(t: Talk) -> None:
    settle_base(t)
    assert t.say("Fragen", member=M2) == Q["self"]
    assert t.say("Jonas Muster", member=M2) == "Du heißt Jonas Muster." + RIGHT
    assert t.say("ja", member=M2).startswith("Ist notiert: „Jonas Muster“.\nDas Wichtigste weiß ich jetzt.")
    assert t.stored("active").count("Jonas Muster") == 1
    assert store.person_of(t.conn, M2) is not None


def test_f9_a_replaced_child_keeps_its_state(t: Talk) -> None:
    settle_base(t, children=("Mia",))
    t.until("shoe")
    t.say("Überspringen")
    t.all("Mia ist unser Kind, geboren am 06.01.2022", "ja")
    assert Q["shoe"].format(name="„Mia“") not in t.say("Fragen")


def test_f9_none_is_an_answer(t: Talk) -> None:
    t.until("animals")
    assert t.say("keine") == f"Gut.\n{Q['address']}"
    assert [s.closed for s in store.topic_states(t.conn) if s.topic == "animals"] == ["none"]


def test_f9_food_is_asked_for_each_animal(t: Talk) -> None:
    settle_base(t, animal=True)
    active(t.conn, Fact("animal", "Minka"))
    t.until("food")
    assert t.say("40 Dosen, 2 am Tag").startswith("„Futter für Filou (Dosen)“: heute 40")
    assert t.say("ja").endswith(Q["food"].format(name="„Minka“"))
    assert t.say("60 Dosen, 2 am Tag").startswith("„Futter für Minka (Dosen)“: heute 60")
    assert t.say("ja").endswith(Q["relatives"])


# ---- F16: the one return ---------------------------------------------------------------------------------------------


def skipped(t: Talk, topic: str = "animals") -> None:
    t.until(topic)
    t.all("Überspringen", "Schluss")
    t.now = 0


def test_f16_at_most_one_in_fourteen_days(t: Talk) -> None:
    skipped(t, "paper")  # all three are left out
    t.now = 15 * DAY
    assert t.say(FREE, UNCLEAR).endswith(cli_text.RETURN_TEXTS["animals"])
    t.wait(13 * DAY)
    assert "Übrigens" not in t.say(FREE, UNCLEAR)
    t.wait(DAY)
    assert t.say(FREE, UNCLEAR).endswith(cli_text.RETURN_TEXTS["address"])


def test_f16_never_beside_another_question_or_for_a_message_of_the_code(t: Talk) -> None:
    skipped(t)
    t.now = 15 * DAY
    parcel = Reading("erinnerung", "morgen um 15 Uhr", "das Paket")
    assert "Übrigens" not in t.say("Kannst du mich morgen um 15 Uhr an das Paket erinnern?", parcel)
    assert "Übrigens" not in t.say("nein")
    assert "Übrigens" not in t.say("Hilfe")
    assert "Übrigens" in t.say(FREE, UNCLEAR)


def test_f16_not_during_a_talk_about_a_plan(t: Talk) -> None:
    skipped(t)
    t.now = 15 * DAY
    number = add(t.conn, plan(questions=("Wer kommt?",)))
    assert chat_plans.ANSWER_FREELY in t.say(f"zeig {number}")
    assert "Übrigens" not in t.say(FREE, UNCLEAR)
    t.wait(601)
    assert "Übrigens" in t.say(FREE, UNCLEAR)


def test_f16_the_paper_never_comes_back(t: Talk) -> None:
    t.until("paper")
    t.say("Überspringen")
    for topic in ("animals", "address", "institutions"):
        store.set_topic_state(t.conn, store.TopicState(topic, None, None, "none", 1, NOW, None))
    t.now = 15 * DAY
    before = store.topic_states(t.conn)
    assert "Übrigens" not in t.say(FREE, UNCLEAR)
    assert store.topic_states(t.conn) == before


def test_f16_the_answer_to_the_return_ends_there(t: Talk) -> None:
    skipped(t)
    t.now = 15 * DAY
    t.say(FREE, UNCLEAR)
    assert t.say("Filou") == "„Filou“ ist ein Tier von euch." + RIGHT
    assert t.say("ja") == "Ist notiert: „Filou“."
    t.say(FREE, UNCLEAR)


@pytest.mark.parametrize("word", ["keine"])
def test_f16_the_return_can_be_left_out(t: Talk, word: str) -> None:
    skipped(t)
    t.now = 15 * DAY
    t.say(FREE, UNCLEAR)
    assert t.say(word).startswith("Gut.")
    t.wait(30 * DAY)
    assert cli_text.RETURN_TEXTS["animals"] not in t.say(FREE, UNCLEAR)


# ---- F20: no second entry --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "again", "shown", "confirmed"),
    [
        ("Papiermüll jeden Mittwoch", "Papiermuell jeden Donnerstag", "Bisher: jeden Mittwoch", True),
        (
            "Katzenfutter: 40 Dosen, 2 am Tag",
            "Katzenfutter: 60 Dosen, 2 am Tag",
            "Bisher: 40 vom 15.01.2027, 2 am Tag",
            False,
        ),
    ],
)
def test_f20_the_same_again_changes_the_entry(t: Talk, first: str, again: str, shown: str, confirmed: bool) -> None:
    t.say(first)
    if confirmed:
        t.say("ja")
    reply = t.say(again)
    assert shown in reply and reply.endswith(RIGHT)
    t.say("ja")
    assert t.stored() == [] and len(t.stored("active")) == 1


@pytest.mark.parametrize(
    "message",
    ["Filou ist unser Hund"],
)
def test_f20_nothing_new_is_known_already(t: Talk, message: str) -> None:
    question = t.say(message)
    assert t.say(message).endswith(question)  # still open: asked again, no second proposal
    assert len(t.stored()) == 1
    t.say("ja")
    assert t.say(message).startswith("Das weiß ich schon: ")
    assert t.stored() == [] and len(t.stored("active")) == 1


def test_f20_what_is_not_named_stays(t: Talk) -> None:
    t.all("Papiermüll jeden Mittwoch, Meldung um 18 Uhr", "ja", "Papiermüll jeden Donnerstag", "ja")
    [rhythm] = memory.entries(t.conn, M1, "rhythm", "active")
    assert (rhythm.content.at.hour, rhythm.content.first_on.weekday()) == (18, 3)
    t.all("Mia ist unser Kind, geboren am 05.01.2022", "ja", "Mia hat Schuhgröße 28", "ja")
    [mia] = memory.entries(t.conn, M1, "fact", "active")
    assert (mia.content.born_on, mia.content.shoe_size) == (date(2022, 1, 5), 28)


def test_f20_a_longer_name_keeps_the_other_names(t: Talk) -> None:
    active(t.conn, child(nicknames=("Mimi",)))
    t.say("Mia Muster ist unser Kind")
    [changed] = memory.entries(t.conn, M1, "fact", "proposed")
    assert "Mimi" in changed.content.nicknames and changed.content.name == "Mia Muster"
    assert changed.content.born_on == date(2022, 1, 5)


@pytest.mark.parametrize(("measured", "length"), [(date(2027, 1, 15), 171), (date(2026, 7, 2), None)])
def test_f20_a_new_shoe_size_drops_what_was_measured_on_another_day(
    t: Talk, measured: date, length: int | None
) -> None:
    active(t.conn, child(shoe_size=28, foot_length_mm=171, measured_on=measured))
    t.say("Mia hat Schuhgröße 29")
    [changed] = memory.entries(t.conn, M1, "fact", "proposed")
    assert (changed.content.shoe_size, changed.content.foot_length_mm) == (29, length)
    assert changed.content.measured_on == date(2027, 1, 15)


def test_f20_health_stays(t: Talk) -> None:
    number = add(t.conn, Rhythm("Kontrolle", date(2027, 1, 20), 1, "week", 1, None), health=True)
    set_status(t.conn, number, "active")
    t.say("Kontrolle jeden Donnerstag")
    [changed] = memory.entries(t.conn, M1, "rhythm", "proposed")
    assert changed.health is True


@pytest.mark.parametrize(
    ("message", "health"),
    [("Zahnarzt alle 6 Monate ab 01.03.2027", True), ("Papiermüll jeden Mittwoch", False)],
)
def test_health_is_decided_for_every_entry(t: Talk, message: str, health: bool) -> None:
    assert (cli_text.NEVER_SENT_NOTE in t.say(message)) is health
    [entry] = memory.entries(t.conn, M1, "rhythm", "proposed")
    assert entry.health is health


def test_f20_two_that_fit_are_a_list(t: Talk) -> None:
    active(t.conn, child("Mia Muster"))
    active(t.conn, Fact("person", "Mia Beispiel", role="relative"))
    assert t.say("Mia hat Schuhgröße 28") == cli_text.SEVERAL_TEXT.format(names="„Mia Muster“, „Mia Beispiel“")
    assert t.stored() == []


def test_f20_a_child_is_not_its_parent(t: Talk) -> None:
    active(t.conn, Fact("person", "Jonas Muster", role="parent"))
    assert t.say("Unser Kind heißt Jonas") == "Jonas ist euer Kind." + RIGHT
    assert len(t.stored()) == 1 and len(t.stored("active")) == 1


def test_f20_a_detail_about_nobody(t: Talk) -> None:
    assert t.say("Mia hat Schuhgröße 28") == cli_text.NOBODY_TEXT.format(name="„Mia“", typed="Mia")
    assert t.stored() == []


def test_the_person_of_the_other_parent_is_refused(t: Talk) -> None:
    t.all("Ich heiße Anna Muster", "ja")
    reply = t.say("Ich heiße Anna Muster", member=M2)
    assert reply.startswith("„Anna Muster“ ist schon der andere Elternteil.")
    assert t.stored() == [] and store.member_of(t.conn, 1) == M1


def test_a_new_name_of_oneself_replaces_the_old_person(t: Talk) -> None:
    t.all("Ich heiße Ana Muster", "ja", "Ich heiße Anna Muster")
    assert t.say("ja") == "Ist notiert: „Anna Muster“."
    assert t.stored("active") == ["Anna Muster"]
    assert store.member_of(t.conn, store.person_of(t.conn, M1) or 0) == M1


# ---- F11 in the chat: several names ----------------------------------------------------------------------------------


def test_f11_a_correction_keeps_the_others(t: Talk) -> None:
    t.until("animals")
    t.all("Filu, Minka, Struppi", "Nein, Filou")
    assert t.say("ja").endswith("„Minka“ ist ein Tier von euch." + RIGHT)
    assert t.say("ja").endswith("„Struppi“ ist ein Tier von euch." + RIGHT)
    assert t.say("ja").endswith(Q["address"])
    assert t.stored("active") == ["Filou", "Minka", "Struppi"]


# ---- F33: a wrong answer keeps the name ------------------------------------------------------------------------------

KEEPS = ["Danke", "ach so", "ja aber", "Filou", "Nein, Falsch"]


@pytest.mark.parametrize(
    ("text", "in_round"),
    [("Soso", False), ("Filou", False), ("Soso", True), ("ach so", False)],
)
def test_f33_the_name_stays_protected(t: Talk, text: str, in_round: bool) -> None:
    if in_round:
        t.until("animals")
        t.say("Filou")
    else:
        t.say("Filou ist unser Hund")
    first = t.say(text)
    assert first.startswith("Kurz ja oder nein: „Filou“ ist ein Tier von euch.")
    second = t.say(text)
    assert "„Filou“ ist noch nicht bestätigt. Das geht auch später: ja 1" in second
    assert (Q["address"] in second) is in_round
    assert cli_text.UNDONE_TEXTS["activate"] not in first + second
    assert t.stored() == ["Filou"] and t.names() == {"Filou"} and t.asked == 0
    assert t.say("ja 1").startswith("Ist notiert: „Filou“.")


@pytest.mark.parametrize(
    ("message", "correction", "now"),
    [
        ("Filou ist unser Hund", "nein: Minka", "Minka"),
        ("Ich heiße Ana Muster", "Nein, Anna Muster", "Anna Muster"),
        ("Unsere Straße heißt Lange Reihe", "Nein, Kurze Reihe", "Kurze Reihe"),
    ],
)
def test_f33_only_no_and_a_name_replaces_it(t: Talk, message: str, correction: str, now: str) -> None:
    t.say(message)
    [before] = memory.entries(t.conn, M1, "fact", "proposed")
    assert now in t.say(correction)
    [after] = memory.entries(t.conn, M1, "fact", "proposed")
    was, is_ = before.content, after.content
    assert is_.name == now
    assert (was.kind, was.role, was.born_on) == (is_.kind, is_.role, is_.born_on)
    assert store.member_of(t.conn, before.id) is None
    assert t.say("ja") == f"Ist notiert: „{now}“."
    assert (store.person_of(t.conn, M1) is not None) is message.startswith("Ich")


def test_f33_a_bare_yes_never_hits_a_proposal_that_was_let_go(t: Talk) -> None:
    t.until("animals")
    t.all("Filou", "Hilfe")
    assert t.say("ja") == "„Filou“ ist ein Tier von euch." + RIGHT
    assert t.stored() == ["Filou"]
    assert t.say("ja").startswith("Ist notiert: „Filou“.")


@pytest.mark.parametrize(
    ("told", "said", "stays", "sentence"),
    [("Filou ist unser Hund", "Nein, Halt!", "Filou", "Unser Tier heißt Halt")],
)
def test_f33_an_everyday_word_is_no_correction(t: Talk, told: str, said: str, stays: str, sentence: str) -> None:
    t.say(told)
    reply = t.say(said)
    assert reply.startswith("Kurz ja oder nein: ") and reply.endswith(f"schreib danach: {sentence}")
    assert len(t.stored()) == 1 and stays in t.stored()[0]
    # what moss says there works as it stands
    t.say("nein")
    assert t.stored() == []
    assert t.say(sentence).endswith(RIGHT) and t.stored()[0].endswith(sentence.rpartition(" ")[2])


# ---- F35: no question without a round --------------------------------------------------------------------------------


def test_f35_a_yes_without_a_round(t: Talk) -> None:
    t.say("Katzenfutter: 40 Dosen, 2 am Tag")
    assert t.say("ja") == "Ist notiert: „Katzenfutter (Dosen)“."


def test_f35_a_yes_after_the_end(t: Talk) -> None:
    t.until("animals")
    t.say("Filou")
    [filou] = memory.entries(t.conn, M1, "fact", "proposed")
    assert t.say("Schluss").endswith(cli_text.ENDED_TEXT)
    assert t.say(f"ja {filou.id}") == "Ist notiert: „Filou“."


def test_f35_a_yes_to_something_else_in_a_round(t: Talk) -> None:
    older = add(t.conn, Fact("animal", "Struppi"), now=NOW - DAY)
    festival = seen(t.conn, add(t.conn, plan()))
    t.until("address")
    assert t.say(f"ja {festival}").startswith("Gut, „Laternenfest“ ist eingeplant.\nWer kümmert sich um „")
    assert t.say(f"ja {older}") == "Ist notiert: „Struppi“."


# ---- F36: one talk at a time -----------------------------------------------------------------------------------------


def test_f36_every_question_ends_a_talk_about_a_plan(t: Talk) -> None:
    for message in ("Hallo", "Anna Muster", "Nein, Anna Beispiel", "ja", "Jonas", "genau", "Filou ist unser Hund"):
        chat_plans._talk_about(M1, NOW + t.now)
        t.say(message)
        assert chat_plans._states[M1].asked is None, message


def test_f36_stopping_does_not_count_as_asked(t: Talk) -> None:
    for _ in range(5):
        t.until("self")
        chat_facts.stop_asking(t.conn, M1, NOW + t.now)
    assert t.say("Fragen") == Q["self"]


def test_f36_an_old_question_was_put_when_a_talk_begins(t: Talk) -> None:
    for _ in range(2):
        t.say("Fragen")
        t.wait(DAY)
        chat_facts.stop_asking(t.conn, M1, NOW + t.now)
    assert Q["self"] not in t.say("Fragen")


def test_f36_stopping_without_a_question_changes_nothing(t: Talk) -> None:
    before = dump(t.conn)
    chat_facts.stop_asking(t.conn, M1, NOW + t.now)
    assert dump(t.conn) == before


@pytest.mark.parametrize("name", ["chat_family", "chat"])
def test_f36_each_file_can_be_imported_first(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for loaded in [m for m in sys.modules if m.partition(".")[0] == "moss"]:
        monkeypatch.delitem(sys.modules, loaded)
    fresh = importlib.import_module(f"moss.{name}")
    assert fresh is not {"chat": chat, "chat_facts": chat_facts}.get(name)
    assert sys.modules["moss.chat_facts"].chat_family is sys.modules["moss.chat_family"]
    assert sys.modules["moss.chat_facts"].chat_plans is sys.modules["moss.chat_plans"]


# ---- F37: a question for the filter never ends in silence ------------------------------------------------------------


def test_f37_an_expired_question_is_put_once_more(t: Talk) -> None:
    t.until("animals")
    t.say("Filou")
    t.wait(DAY)
    assert t.say("Fragen") == "„Filou“ ist ein Tier von euch." + RIGHT  # moss knows what it is about
    t.wait(DAY)
    reply = t.say("Fragen")
    assert reply.endswith(Q["address"]) and "Filou" in t.names()


def test_f37_two_silences_say_what_the_gap_means(t: Talk) -> None:
    t.until("animals")
    t.wait(DAY)
    assert t.say("Fragen") == Q["animals"]
    t.wait(DAY)
    assert t.say("Fragen") == f"Gut, die Haustiere lasse ich aus. {cli_text.GAP_TEXTS['animals']}\n{Q['address']}"


def test_f37_the_end_of_a_round_leaves_the_return(t: Talk) -> None:
    t.until("animals")
    assert t.say("Schluss") == cli_text.ENDED_TEXT
    t.now = 15 * DAY
    # the Kita was left out in `until`, and comes after the animals
    assert t.say(FREE, UNCLEAR).endswith(cli_text.RETURN_TEXTS["animals"])


def test_left_out_beside_an_open_name_says_that_it_stays(t: Talk) -> None:
    t.until("animals")
    t.say("Filou")
    reply = t.say("Überspringen")
    assert "„Filou“ ist noch nicht bestätigt" in reply and cli_text.GAP_TEXTS["animals"] not in reply


@pytest.mark.parametrize("word", ["Überspringen"])
def test_nothing_to_leave_out(t: Talk, word: str) -> None:
    assert t.say(word) == cli_text.NO_QUESTION_TEXT


# ---- F29, errors and what is not built yet ---------------------------------------------------------------------------


def test_f29_an_error_after_the_yes_does_not_hide_it(
    t: Talk, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    t.until("animals")
    t.say("Filou")

    def fails(*_: Any, **__: Any) -> None:
        raise RuntimeError("Filou 7351")

    monkeypatch.setattr(chat_family, "_go_on", fails)
    with caplog.at_level(logging.DEBUG):
        assert t.say("ja") == "Ist notiert: „Filou“."
    assert t.stored("active") == ["Filou"]
    assert "RuntimeError" in caplog.text and "Filou" not in caplog.text


def test_an_error_while_storing_leaves_nothing_behind(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    t.until("animals")
    before = dump(t.conn)
    real = memory.propose

    def second_fails(conn: Any, content: Any, **options: Any) -> int | None:
        if content.name == "Minka":
            raise RuntimeError("x")
        return real(conn, content, **options)

    monkeypatch.setattr(memory, "propose", second_fails)
    with pytest.raises(RuntimeError):
        t.say("Filou und Minka")
    assert dump(t.conn) == before


def test_f15_the_intent_alone_stores_nothing(t: Talk) -> None:
    before = dump(t.conn)
    reply = t.say("Übrigens kommt Mia jetzt in die Schule", Reading("wissen eintragen", None, None))
    assert reply == cli_text.HOW_TO_TELL_TEXT
    # only that moss has asked for a name just now
    assert [line for line in dump(t.conn) if 'INTO "asking"' not in line] == before


def test_nothing_changes_for_a_family_that_was_never_asked(t: Talk) -> None:
    before = dump(t.conn)
    t.say("Wo kommt der Bus?", UNCLEAR)
    t.say("ja", UNCLEAR)
    t.say("Das geht so", UNCLEAR)
    assert dump(t.conn) == before


def test_a_private_word_of_the_other_parent_is_never_asked_or_named(t: Talk) -> None:
    add(t.conn, Word("Quimbel"), by=M2, private=True)
    replies = [t.say("Fragen")] + [t.say("Überspringen") for _ in range(7)]
    assert all("Quimbel" not in reply for reply in replies)


def test_every_question_has_its_texts() -> None:
    assert set(cli_text.EXAMPLE_SENTENCES) == set(Q) == set(cli_text.ANSWER_HINTS)


# ---- sentences from the trial week (part W9-5) -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("katzenfutter wird knapp, noch 6 dosen. krümel frisst 2 am tag", "„Katzenfutter (Dosen)“: heute 6, 2 am Tag."),
        ("die windeln werden langsam knapp, nur noch 20, wir brauchen sechs am tag", "„Windeln“: heute 20, 6 am Tag."),
        ("nur noch 3 rollen klopapier und am tag geht 1 weg", "„Klopapier (Rollen)“: heute 3, 1 am Tag."),
        ("nur noch 3 dosen linsen, 1 am tag", "„Linsen (Dosen)“: heute 3, 1 am Tag."),
        ("nur noch 3 dosen linsen", "Wie viel davon braucht ihr am Tag?"),
        ("kinder shampoo wird knapp, noch 2 flaschen, 1 am tag", "„Kinder shampoo (Flaschen)“: heute 2, 1 am Tag."),
        ("katzenfutter wird knapp, noch 6 dosen", "Wie viel davon braucht ihr am Tag?"),
        ("klopapier ist alle", "„Klopapier“ steht noch nicht bei euren Vorräten."),
        ("nur noch 3 rollen klopapier", "Wie viel davon braucht ihr am Tag?"),
        ("katzenfutter ist fast alle, krümel frisst 2 am tag", "Wie viel ist noch da?"),
    ],
)
def test_a_supply_in_everyday_words_never_leaves_the_house(t: Talk, text: str, said: str) -> None:
    assert t.say(text).startswith(said)
    assert (len(t.stored()), t.stored("active")) == ("heute" in said, [])
    if "heute" in said:
        t.say("ja")
        assert len(t.stored("active")) == 1


def test_what_is_not_wholly_a_supply_goes_on_as_before(t: Talk) -> None:
    for text in (
        "katzenfutter wird knapp, noch 6 dosen. schwimmen war gut",
        "die zeit wird knapp, noch 6 tage",
        "nur noch 3 tage schule",
        "katzenfutter wird knapp, noch 6 dosen, braucht krümel 2 am tag?",
        "wir haben noch 2 kisten bier",
        "nur noch 2 kisten packen",
        "nur noch 2 flaschen wegbringen",
    ):
        t.say(text, UNCLEAR)
    assert t.stored() == []
    # Claude has understood that there is something to remember: about the thing, not about pets and children
    reading = Reading("wissen eintragen", None, None)
    assert t.say("das klopapier wird knapp", reading).startswith("„Klopapier“ steht noch nicht bei euren Vorräten.")
    assert "Klopapier: 6 Stück, 2 am Tag" in t.say("klopapier wird knapp, oh je", reading)
    assert t.say("Übrigens geht Mia jetzt zur Schule", reading) == cli_text.HOW_TO_TELL_TEXT


@pytest.mark.parametrize(
    ("first", "answer"),
    [
        ("katzenfutter wird knapp, noch 6 dosen", "2 am tag"),
        ("katzenfutter wird knapp, noch 6 dosen", "2"),
        ("katzenfutter wird knapp, noch 6 dosen", "krümel frisst zwei am tag"),
        ("katzenfutter ist fast alle, krümel frisst 2 am tag", "noch 6 dosen"),
    ],
)
def test_the_answer_completes_the_supply(t: Talk, first: str, answer: str) -> None:
    t.say(first)
    asked = t.say(answer)
    assert asked.startswith("„Katzenfutter (Dosen)“: heute 6, 2 am Tag.") and asked.endswith(RIGHT)
    assert t.stored("active") == []
    t.say("ja")
    assert t.stored("active") == ["Katzenfutter (Dosen)"]


def test_only_the_next_message_is_that_answer(t: Talk) -> None:
    low = "katzenfutter wird knapp, noch 6 dosen"
    t.all(low, "Hilfe")
    assert "Katzenfutter" not in t.say("2", UNCLEAR)
    t.say(low)
    t.wait(2 * 24 * 3600)
    assert "Katzenfutter" not in t.say("2", UNCLEAR)
    t.say(low)
    assert "Katzenfutter" not in t.say("2", UNCLEAR, member=M2)  # asked was the other one
    t.say(low)
    t.now += 1
    receipt.note_text(M1, receipt.LastText("daily", NOW + t.now))
    assert "Katzenfutter" not in t.say("2", UNCLEAR)  # moss has written something else since
    t.say(low)
    kept = t.say("weiß nicht")
    assert kept.startswith("Gut, „Katzenfutter“ rechne ich nicht mit.\n") and chat_over.KEEP_TEXT in kept
    t.say("ja")
    assert [one.text for one in keep.thoughts(t.conn, M1)] == [low]
    assert t.stored() == t.stored("active") == []


def test_the_use_per_day_that_is_stored_is_taken(t: Talk) -> None:
    t.all("Katzenfutter: 40 Dosen, 2 am Tag", "ja")
    for text in ("katzenfutter wird knapp, noch 6 dosen", "nur noch 6 dosen katzenfutter"):
        assert t.say(text).startswith("„Katzenfutter (Dosen)“: heute 6, 2 am Tag.")
        t.say("nein")
    # counted in something else: nobody knows how many of those are eaten
    assert t.say("katzenfutter wird knapp, noch 6 beutel").startswith("Wie viel davon braucht ihr am Tag?")
    t.all("Windeln: 40, 6 am Tag", "ja")
    assert t.say("windeln werden knapp, noch 2 packungen").startswith("Wie viel davon braucht ihr am Tag?")


def test_somebody_is_no_supply(t: Talk) -> None:
    active(t.conn, Fact("person", "Mia", role="child"))
    assert "Vorrat" not in t.say("mia ist alle", UNCLEAR)


def test_a_rhythm_of_the_evening_is_told_in_that_evening(t: Talk) -> None:
    wednesday = date(2027, 1, 20)
    for text, title, evening in (
        ("restmüll muss immer mittwoch abend raus, sag mir da bescheid", "Restmüll", True),
        ("wir müssen jeden mittwochabend den gelben sack rausstellen", "Gelben sack", True),
        ("Altglas jeden Mittwoch", "Altglas", False),
        ("biotonne wird jeden mittwoch abend geleert", "Biotonne", False),  # it must stand outside before
        ("yoga jeden mittwoch abend um 20 uhr", "Yoga abend um 20 uhr", False),  # nothing to put out
    ):
        day = "Mittwoch" if evening else "Dienstag"
        asked = t.say(text)
        assert asked.startswith(
            f"„{title}“, jeden Mittwoch, zuerst am 20.01.2027. Ich melde mich am {day} um 19:00 Uhr."
        )
        t.say("ja")
        found = {on: [i.text for i in agenda.singles(t.conn, M1, on)] for on in (wednesday - DAY_LONG, wednesday)}
        assert [title in found[on] for on in found] == [not evening, evening]
    # the same thing told again: its evening changes only if it is said
    assert "am Mittwoch um 19:00" in t.say("altglas muss immer mittwoch abend raus")
    # and never told in the evening of the day on which it is fetched
    assert "am 21.01.2027. Ich melde mich am Mittwoch um" in t.say("restmüll wird jeden donnerstag geholt")
    t.say("nein")
    assert "Ich melde mich am Dienstag um" in t.say("restmüll jeden mittwoch")
    t.say("nein")
    assert "Ich melde mich" not in t.say("yoga immer mittwoch abend", UNCLEAR)
    # told on a Friday morning: the first one is this evening, unless its time is over
    assert "zuerst am 15.01.2027" in t.say("blaue tonne muss immer freitag abend raus")
    t.say("nein")
    t.wait(11 * 3600)
    assert "zuerst am 22.01.2027" in t.say("blaue tonne muss immer freitag abend raus")
    for text in (
        "muss der restmüll immer mittwoch abend raus",
        "restmüll muss mittwoch abend raus",
        "wir müssen immer mittwoch abend raus",
        "restmüll muss nicht mehr immer mittwoch abend raus",
    ):
        assert "Ich melde mich" not in t.say(text, UNCLEAR)
