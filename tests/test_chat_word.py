"""Part V9, task 5: the question about an unknown word, `nützlich`, the help and the first hello, through `chat.respond`
with the real memory and filter."""

import logging
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from llm_world import NO_MATCH
from memory_world import DAY, active, add, dump, parents, plan, set_status
from test_chat_family import FREE, UNCLEAR, Q, Talk, child, skipped
from test_chat_known import reminder

from moss import chat_facts, chat_plans, cli_text, confirm, memory
from moss.brain import Reading
from moss.chat_over import KEEP_TEXT
from moss.claude import Failed
from moss.memory import Fact, Word

PLAY = "Können wir am Samstag Halma bei Struppi spielen?"
BOTH = "Können wir am Samstag Halma bei Struppi und Schnurbel spielen?"
ASKED = "Eine Frage noch: „{}“ kenne ich nicht. Ist das ein normales Wort? Bei einem Namen sag nein."
WHO = cli_text.WHO_IS_IT_TEXT.format(sentence="Unser Tier heißt Struppi")
NAMED = "Gut, „Struppi“ behandle ich als Namen."


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def words(t: Talk, member: int = M1) -> list[tuple[int, str, str]]:
    statuses = ("active", "proposed", "rejected")
    found = [e for status in statuses for e in memory.entries(t.conn, member, "word", status)]
    return sorted((e.id, memory.label(e.content), e.status) for e in found)


# ---- F27: each word once ---------------------------------------------------------------------------------------------


def test_g12_an_unknown_word_and_a_no(t: Talk) -> None:
    assert t.say(PLAY, UNCLEAR) == f"{cli_text.UNKNOWN_TEXT}\n{ASKED.format('Struppi')}"
    assert t.say("nein") == f"{NAMED}\n{WHO}"
    assert "Struppi" not in t.sent(PLAY)
    assert t.say("Unser Tier heißt Struppi").startswith("„Struppi“ ist ein Tier von euch.")


def test_g12_a_yes_makes_it_an_ordinary_word(t: Talk) -> None:
    assert "Struppi" not in t.sent(PLAY)
    t.say(PLAY, UNCLEAR)
    assert t.say("ja") == "Gut, „Struppi“ ist für mich ein normales Wort."
    assert t.sent(PLAY) == PLAY
    assert t.say(PLAY, UNCLEAR) == cli_text.UNKNOWN_TEXT


def test_f27_the_word_belongs_to_the_parent_who_wrote_it(t: Talk) -> None:
    t.say(PLAY, UNCLEAR)
    [(number, word, status)] = words(t)
    entry = memory.entry(t.conn, M1, number)
    assert entry is not None and (word, status, entry.private, entry.created_by) == ("Struppi", "proposed", True, M1)
    assert words(t, M2) == []
    assert memory.marks(t.conn, M1, "asked") == {number: "2027-01-15"}
    assert memory.marks(t.conn, M1, "shown") == {}  # that is for proposals in the briefings
    assert memory.marks(t.conn, M2, "asked") == {}


def test_f27_a_word_that_was_collected_from_a_text_is_asked_once(t: Talk) -> None:
    number = add(t.conn, Word("struppi"), by=M1, private=True)
    assert t.say(PLAY, UNCLEAR).endswith(ASKED.format("struppi"))
    assert t.say(PLAY, UNCLEAR) == cli_text.UNKNOWN_AGAIN_TEXT
    assert [n for n, *_ in words(t)] == [number]


def test_f27_a_shared_word_is_asked_once_for_each_parent(t: Talk) -> None:
    number = add(t.conn, Word("Struppi"), by=None)
    for member in (M1, M2):
        assert t.say(PLAY, UNCLEAR, member=member).endswith(ASKED.format("Struppi"))
        assert t.say(PLAY, UNCLEAR, member=member) == cli_text.UNKNOWN_AGAIN_TEXT
    assert [n for n, *_ in words(t)] == [number]


@pytest.mark.parametrize("how", ["chat", "sunday", "active", "rejected", "closed"])
def test_f27_a_word_with_an_answer_or_a_question_is_never_asked_again(t: Talk, how: str) -> None:
    # the filter can report a word that has its answer: a stored name stands inside it ("China" beside a child Ina)
    if how == "chat":
        t.say(PLAY, UNCLEAR)
    else:
        number = add(t.conn, Word("Struppi"), by=M1, private=True)
        if how == "sunday":
            memory.set_marker(t.conn, f"asked-{M1}-{number}", "2027-01-10")
        elif how == "closed":
            t.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW - 30 * DAY, number))
        else:
            set_status(t.conn, number, how)
    before = words(t)
    t.wait(DAY)
    for word in ("Struppi", "STRUPPI", "struppi"):
        assert chat_facts.ask_word(t.conn, M1, (word,), False, NOW + t.now) is None
    assert words(t) == before
    # null control: another word is asked about
    assert chat_facts.ask_word(t.conn, M1, ("Struppi", "Schnurbel"), False, NOW + t.now) == ASKED.format("Schnurbel")


def test_f27_two_words_one_question_and_only_that_one_is_stored(t: Talk) -> None:
    reply = t.say(BOTH, UNCLEAR)
    assert reply.count("kenne ich nicht") == 1 and reply.endswith(ASKED.format("Struppi"))
    assert [word for _, word, _ in words(t)] == ["Struppi"]
    t.say("ja")
    assert t.say(BOTH, UNCLEAR).endswith(ASKED.format("Schnurbel"))
    t.say("ja")
    assert t.say(BOTH, UNCLEAR) == cli_text.UNKNOWN_TEXT


def test_f27_answers_that_went_with_a_name_are_asked_again_when_a_word_is_in_the_way(t: Talk) -> None:
    """Forgetting a name takes the ordinary words along. moss asks again, one word at a time, if it is there."""
    for _ in range(2):
        t.say(BOTH, UNCLEAR)
        t.say("ja")
    assert [status for *_, status in words(t)] == ["active", "active"]
    for number, *_ in words(t):
        assert memory.forget(t.conn, M1, entry_id=number)  # as forgetting a name does
    t.wait(DAY)
    assert t.say(FREE, UNCLEAR) == cli_text.UNKNOWN_TEXT
    assert t.say(BOTH, UNCLEAR).endswith(ASKED.format("Struppi"))
    assert t.say("ja").endswith("normales Wort.")
    assert t.say(FREE, UNCLEAR) == cli_text.UNKNOWN_TEXT
    assert t.say(BOTH, UNCLEAR).endswith(ASKED.format("Schnurbel"))


@pytest.mark.parametrize("word", ["Ä", "stark"])
def test_f27_no_question_about_a_letter_or_a_word_moss_knows(t: Talk, word: str) -> None:
    """The filter can hold back "Am" in "Am Anger 7h". It stays blocked: "kenne ich nicht" would be wrong."""
    assert chat_facts.ask_word(t.conn, M1, (word,), False, NOW) is None
    assert words(t) == []
    assert chat_facts.ask_word(t.conn, M1, (word, "Struppi"), False, NOW) == ASKED.format("Struppi")


def test_f27_not_while_an_offer_or_a_question_waits(t: Talk) -> None:
    text = "Kannst du mich morgen um 15 Uhr an das Paket erinnern? Struppi holt es."
    offered = t.say(text, Reading("erinnerung", "morgen um 15 Uhr", "das Paket"))
    assert offered.startswith("Soll ich dich am ") and offered.endswith("“ erinnern?")
    assert t.w.pending() and words(t) == []
    t.say("nein")
    asked = t.say("Erinnere mich bald an Struppi", UNCLEAR)
    assert asked.startswith("Wann soll ich dich") and words(t) == []
    assert chat_facts.ask_word(t.conn, M1, ("Struppi",), True, NOW) is None
    assert words(t) == []


def test_f27_not_while_a_talk_of_v8_is_running(t: Talk) -> None:
    number = add(t.conn, plan(questions=("Wer kommt?",)))
    assert chat_plans.ANSWER_FREELY in t.say(f"zeig {number}")
    assert f"Antworten: antwort {number}: …" in t.say(PLAY, UNCLEAR)
    assert words(t) == []
    chat_plans.end_talk(M1)
    chat_plans._talk_about(M1, NOW + t.now)
    assert t.say(PLAY, UNCLEAR).endswith(ASKED.format("Struppi"))
    assert chat_plans._states[M1].asked is None


def test_f27_not_beside_a_reply_that_asks_for_a_name(t: Talk) -> None:
    reply = t.say("Übrigens kommt Struppi jetzt in die Schule", Reading("wissen eintragen", None, None))
    assert reply == cli_text.HOW_TO_TELL_TEXT and words(t) == []


def test_f27_not_right_after_a_question_about_the_rubbish(t: Talk) -> None:
    """The parent writes something else instead of a yes to the rhythm: moss does not start a second subject."""
    t.say("Papiermüll jeden Mittwoch")
    assert t.say(PLAY, UNCLEAR).endswith(cli_text.UNKNOWN_TEXT)
    assert words(t) == []
    t.wait(601)
    assert t.say(PLAY, UNCLEAR).endswith(ASKED.format("Struppi"))


def test_f27_the_word_and_the_return_never_come_together(t: Talk) -> None:
    skipped(t)
    t.now = 15 * DAY
    reply = t.say(PLAY, UNCLEAR)
    assert reply.endswith(ASKED.format("Struppi")) and "Übrigens" not in reply
    t.say("ja")
    assert t.say(FREE, UNCLEAR).endswith(cli_text.RETURN_TEXTS["animals"])


@pytest.mark.parametrize("answer", ["vielleicht"])
def test_f27_another_answer_leaves_the_word_blocked(t: Talk, answer: str) -> None:
    t.say(PLAY, UNCLEAR)
    assert "Vorschlag" not in t.say(answer, UNCLEAR)
    assert [status for *_, status in words(t)] == ["proposed"]
    assert "Struppi" not in t.sent(PLAY)


def test_f27_a_late_yes_decides_nothing_and_moss_says_how(t: Talk) -> None:
    t.say(PLAY, UNCLEAR)
    [(number, *_)] = words(t)
    t.wait(700)
    late = t.say("ja")
    assert late.endswith(f"\n„Struppi“ (normales Wort: ja {number}, Name: nein {number})")
    assert "Struppi" not in t.sent(PLAY)
    assert t.say(f"nein {number}") == f"{NAMED}\n{WHO}"


def test_f27_the_ten_minutes_do_not_begin_with_the_word_but_with_who_is_it(t: Talk) -> None:
    t.say(PLAY, UNCLEAR)
    assert t.say("Und am Sonntag?", UNCLEAR) == cli_text.UNKNOWN_AGAIN_TEXT  # it may go to Claude
    [(number, *_)] = words(t)
    t.say(f"nein {number}")
    assert "ganzen Satz" in t.say("Der von Wolke")  # moss has asked who it is: that can be a name
    t.wait(601)
    t.say("Der von Wolke", UNCLEAR)


def test_f27_no_second_question_after_a_no_in_the_middle_of_a_round(t: Talk) -> None:
    number = add(t.conn, Word("Struppi"), by=M1, private=True)
    t.until("animals")
    assert t.say(f"nein {number}") == NAMED
    assert t.say("Filou").startswith("„Filou“ ist ein Tier von euch.")


def test_f27_the_example_is_left_out_if_it_cannot_be_read(t: Talk) -> None:
    for word in ("struppi", "x1", "Struppi's-Dings-Bums-3"):
        number = add(t.conn, Word(word), by=M1, private=True)
        reply = t.say(f"nein {number}")
        tail = reply.partition("zum Beispiel: ")[2].rpartition(" · ")[2]
        read = chat_facts.sentence(tail, date(2027, 1, 15)) if tail else None
        assert not tail or isinstance(read, chat_facts.Found)
        t.wait(700)


def test_f27_a_word_that_cannot_be_stored_costs_nothing(t: Talk, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        got = chat_facts.ask_word(t.conn, M1, ("X" * 101, "Struppi"), False, NOW)
    assert got == ASKED.format("Struppi")
    assert "XXX" not in caplog.text


@pytest.mark.parametrize("word", ["MIKAFEST", "Schnurbelfest", "Struppifest"])
def test_a_word_with_a_name_in_it_gets_no_question_and_no_yes(t: Talk, word: str) -> None:
    active(t.conn, child("Mika"))
    active(t.conn, Fact("animal", "Schnurbel"))
    set_status(t.conn, add(t.conn, Word("Struppi"), private=True), "rejected")
    text = f"Wir planen das {word}"
    before = words(t)
    assert t.say(text, UNCLEAR) == cli_text.UNKNOWN_TEXT + "\n" + KEEP_TEXT and words(t) == before
    active(t.conn, Word(word))  # a yes from before, or by a number
    assert word not in t.sent(text)
    # null control: another word is asked about, and its yes counts
    assert t.say("Ist heute das Halmafest", UNCLEAR).endswith(ASKED.format("Halmafest"))
    t.say("ja")
    assert t.sent("Wir planen das Halmafest") == "Wir planen das Halmafest"


def test_a_name_added_later_beats_the_yes_and_forgetting_it_takes_the_yes_along(t: Talk) -> None:
    text = "Ist heute das Struppifest"
    t.say(text, UNCLEAR)
    t.say("ja")
    assert t.sent(text) == text
    number = active(t.conn, Fact("animal", "Struppi"))
    assert "Struppifest" not in t.sent(text)
    assert [status for *_, status in words(t)] == ["active"]
    assert memory.forget(t.conn, M1, entry_id=number)
    assert words(t) == [] and "Struppifest" not in t.sent(text)
    t.wait(DAY)
    assert t.say(text, UNCLEAR).endswith(ASKED.format("Struppifest"))  # nothing is in the way of a new yes
    t.say("ja")
    assert t.sent(text) == text


def test_f27_the_words_of_the_other_parent_are_not_given_away(t: Talk) -> None:
    add(t.conn, Word("Struppi"), by=M2, private=True)
    assert t.say(PLAY, UNCLEAR).endswith(ASKED.format("Struppi"))  # as if nobody had written it
    assert len(words(t)) == 1


@pytest.mark.parametrize("text", ["Hat Struppi Schnurbel", "Ina?"])
def test_f27_a_private_name_of_the_other_parent_is_asked_about_as_any_word(tmp_path: Path, text: str) -> None:
    """The filter knows the word and does not report it. Without the question M1 could tell what M2 has answered."""
    told = []
    for private in (False, True):
        (tmp_path / str(private)).mkdir()
        talk = Talk(tmp_path / str(private))
        for word in ("Struppi", "Ina") if private else ():
            set_status(talk.conn, add(talk.conn, Word(word), by=M2, private=True), "rejected", by=M2)
        replies = [talk.say(text, UNCLEAR), talk.say("ja"), talk.say(text, UNCLEAR), talk.say("Was weißt du?")]
        told.append([re.sub(r"\d+", "N", reply) for reply in replies])  # all entries share one row of numbers
        if private:
            assert "Struppi" not in talk.sent(PLAY)  # the name wins, whatever M1 answers
        talk.w.close()
    assert told[0] == told[1] and "kenne ich nicht" in told[0][0]


def test_f27_a_word_this_parent_has_called_a_name_gets_no_question_in_another_form(t: Talk) -> None:
    set_status(t.conn, add(t.conn, Word("Struppi"), private=True), "rejected")
    assert t.say("Ist Struppis Napf leer", UNCLEAR) == cli_text.UNKNOWN_TEXT


@pytest.mark.parametrize("text", ["Die Marinade ist fertig", "Mia Struppi kommt", "Kommt Mia mit?"])
def test_f27_a_private_name_of_the_other_parent_adds_no_question(tmp_path: Path, text: str) -> None:
    """A known word around the name, and a name both parents know, get no question with it or without it."""
    told = []
    for private in (False, True):
        (tmp_path / str(private)).mkdir()
        talk = Talk(tmp_path / str(private))
        active(talk.conn, child())
        active(talk.conn, Fact("animal", "Struppi"))
        for word in ("Struppi", "Marina", "Mia") if private else ():
            set_status(talk.conn, add(talk.conn, Word(word), by=M2, private=True), "rejected", by=M2)
        told.append(talk.say(text, UNCLEAR))
        talk.w.close()
    assert told == [cli_text.UNKNOWN_TEXT] * 2


@pytest.mark.parametrize("text", ["gemacht"])
def test_f27_done_goes_to_the_reminder_and_not_to_the_word(t: Talk, text: str) -> None:
    reminder(t, 1, "Milch", due=NOW - 60, done=True)  # it rang a minute ago
    assert "kenne ich nicht" in t.say(PLAY, UNCLEAR, NO_MATCH)
    assert t.say(text).startswith("Danke, ")
    assert [status for *_, status in words(t)] == ["proposed"]


def test_f27_ok_belongs_to_the_last_thing_moss_asked(t: Talk) -> None:
    reminder(t, 1, "Milch", due=NOW - 60, done=True)  # it rang a minute ago
    t.say(PLAY, UNCLEAR, NO_MATCH)
    assert not t.say("ok").startswith("Danke, ")


def test_f31_the_marker_holds_no_word_and_an_error_logs_none(
    t: Talk, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fails(*_: Any, **__: Any) -> None:
        raise RuntimeError("Struppi")

    with monkeypatch.context() as m, caplog.at_level(logging.DEBUG):
        m.setattr(memory, "set_marker", fails)
        assert t.say(PLAY, UNCLEAR) == cli_text.UNKNOWN_TEXT
    assert "RuntimeError" in caplog.text and "Struppi" not in caplog.text
    assert not confirm.waiting(t.conn, M1)
    assert t.say(PLAY, UNCLEAR).endswith(ASKED.format("Struppi"))  # it was not shown, so it is asked now
    rows = [line for line in dump(t.conn) if 'INTO "app_meta"' in line]
    assert rows and all("truppi" not in row for row in rows)


# ---- F30: `nützlich` and `nichts dabei` ------------------------------------------------------------------------------

THANKS = "Danke, das merke ich mir."


@pytest.mark.parametrize(
    ("day", "said", "value"),
    [
        ("2027-01-10", ["nützlich", "nichts dabei"], "1"),
        ("2027-01-11", ["Nützlich!"], "1"),  # caught up on Monday: the week of the Sunday before
    ],
)
def test_f30_the_answer_counts_for_the_week_of_the_briefing(t: Talk, day: str, said: list[str], value: str) -> None:
    memory.set_marker(t.conn, f"weekly-{M1}", day)
    before = dump(t.conn)
    for text in said:
        assert t.say(text) == THANKS
    new = [line for line in dump(t.conn) if line not in before]
    assert len(new) == 1 and "'success-2027-01'" in new[0] and f"'{value}'" in new[0]


def test_f30_on_monday_morning_it_is_still_the_week_of_sunday(t: Talk) -> None:
    memory.set_marker(t.conn, f"weekly-{M1}", "2027-01-17")
    t.now = 3 * DAY - 2 * 3600  # Monday, 07:00
    assert t.say("nützlich") == THANKS
    assert memory.marker(t.conn, "success-2027-02") == "1"
    assert memory.marker(t.conn, "success-2027-03") is None


def test_f30_the_year_is_the_one_of_the_week(t: Talk) -> None:
    memory.set_marker(t.conn, f"weekly-{M1}", "2027-01-03")
    t.say("nichts dabei")
    assert memory.marker(t.conn, "success-2026-53") == "0"


def test_f30_one_yes_of_two_parents_wins(t: Talk) -> None:
    for member in (M1, M2):
        memory.set_marker(t.conn, f"weekly-{member}", "2027-01-10")
    t.say("nützlich", member=M2)
    assert t.say("nichts dabei") == THANKS
    assert memory.marker(t.conn, "success-2027-01") == "1"


@pytest.mark.parametrize("text", ["nützlich"])
def test_f30_without_a_briefing_nothing_is_stored(t: Talk, text: str) -> None:
    memory.set_marker(t.conn, f"weekly-{M2}", "2027-01-10")
    before = dump(t.conn)
    assert t.say(text) == "Danke. Einen Wochenbrief gab es noch nicht, darum merke ich mir nichts."
    assert dump(t.conn) == before


# ---- F32: the help ---------------------------------------------------------------------------------------------------


def test_f32_the_help_fits_on_one_screen() -> None:
    lines, everything = (list(filter(None, text.split("\n"))) for text in (cli_text.HELP_TEXT, cli_text.HELP_ALL_TEXT))
    assert len(lines) <= 17 and max(map(len, lines + everything)) <= 72
    for word in ("Eintrag", "aktiv", "Filter", "API", "Vorschlag", "Modell"):
        assert word not in cli_text.HELP_TEXT + cli_text.HELP_ALL_TEXT


# every command that `Hilfe alles` names, in its order, and how the reply begins
COMMANDS = {
    "plane Sommerfest am 5. Juli": "Nachdenken kann ich gerade nicht. So merke ich es mir schon mal:",
    "zeig 14": "Unter 14 finde ich nichts.",
    "antwort 14: 8 Kinder": "Unter 14 finde ich keinen offenen Plan.",
    "erledigt 37": "Unter 37 finde ich keinen offenen Schritt.",
    "verschiebe 37 auf Freitag": "Unter 37 finde ich keinen offenen Schritt.",
    "ich 37": "Unter 37 finde ich keinen offenen Schritt.",
    "37 wartet": "Unter 37 finde ich keinen offenen Schritt.",
    "vorbereiten 14: Einladung": "Unter 14 finde ich keinen offenen Plan.",
    "Erinnere mich morgen um 15 Uhr an das Paket": "Soll ich dich am Sa, 16.01.2027 um 15:00 Uhr an „das Paket“ ",
    "erledigt": cli_text.NO_ALARM_OPEN_TEXT,  # the proposal of the first line still waits
    "später": cli_text.NO_ALARM_OPEN_TEXT,
    "Papiermüll jeden Mittwoch": "„Papiermüll“, jeden Mittwoch",
    "Regel: …": "Wie heißt eure Regel?",
    "Kopf leeren: Turnbeutel, Geschenk": "Das ist alles neu für mich:",
    "Beim nächsten Schwimmen: Badekappe einpacken": "Notiert, nur für dich: ",
    "Was ist am Samstag?": "Am Sa 16.01. steht bei mir nichts.",
    "Wie lange reicht das Futter?": "Zu „Futter“ steht bei mir nichts.",
    "Was weißt du?": "Das weiß ich\n• Familie: „Erika Muster“, „Jonas Muster“\n• ",
    "Vergiss …": cli_text.FORGET_HINT,
    "Fragen": Q["self"],
    "frag Claude": cli_text.RELEASE_NOTHING_TEXT,
    "Land unter": "Heute und morgen steht bei mir kein Schritt und kein Termin.",
    "Ich bin Dienstag bis Donnerstag weg": "Du bist weg von Di 19.01. bis Do 21.01.",
    "Kita zu: 7.5., 2.8. bis 20.8.": "Kita zu, 16 Tage\n",
    "Pause": "Gut, bis 11:00 Uhr ist Ruhe",
    "Weiter": "Da bin ich wieder.",
    "Einspielen": "So habe ich euch verstanden\n\n",
    "Protokoll an": "Dein Protokoll ist an\n\n",
    "Feedback: Termin wird nicht erkannt": "Danke, dein Feedback ist notiert.",
}


def test_f32_every_command_of_the_help_does_something(t: Talk) -> None:
    parents(t.conn)
    assert "Bestätigen: ja oder nein" in (rest := cli_text.HELP_ALL_TEXT)
    for command, begins in COMMANDS.items():
        assert command in rest, command
        rest = rest.partition(command)[2]
        reply = t.say(command, *([Failed("net")] if command.startswith("plane") else []))
        assert reply.startswith(begins), (command, reply)
        if "?" in reply:  # else the next command would only end this question
            t.say("nein")


def test_the_short_help_has_commands_of_the_long_one_and_the_way_to_it(t: Talk) -> None:
    lines = [line.partition(": ")[2] for line in cli_text.HELP_TEXT.split("\n") if line.startswith("• ")]
    assert len(lines) == 10 and {*lines} - {*COMMANDS} == {"zeig", "erledigt oder später"}
    assert cli_text.HELP_TEXT.endswith("\nAlles, was geht: Hilfe alles")
    for typed in ("Hilfe", "?", "Hilfe!", "Was kann ich dir sagen?"):
        assert t.say(typed) == f"{cli_text.HELP_TEXT}\n\n{cli_text.CLAUDE_NOTICE}", typed
    for typed in ("Hilfe alles", "hilfe alle.", "Alle Befehle"):
        assert t.say(typed) == f"{cli_text.HELP_ALL_TEXT}\n\n{cli_text.CLAUDE_NOTICE}", typed


def test_f32_the_help_names_nothing_else() -> None:
    """What stands between the commands is no command: a new one in the help needs its row above."""
    rest: str = cli_text.HELP_ALL_TEXT
    for command in COMMANDS:
        rest = rest.replace(command, "", 1)
    assert rest == (
        "Alles, was mit moss geht\n\n"
        "Bestätigen: ja oder nein. Neues gilt erst nach deinem Ja.\n\n"
        "Planen\n"
        "• Vorausdenken: \n"
        "• Ansehen, antworten: , \n"
        "• Schritte: , , \n"
        "• Ihr wartet auf jemanden, der Schritt ruht so lange: \n"
        "• Text schreiben, zum Beispiel: \n\n"
        "Erinnern und merken\n"
        "• Erinnern: \n"
        "• Antwort darauf: , oder  (nach 30 Minuten noch einmal)\n"
        "• Merken: \n"
        "• Was bei euch immer gilt, merke ich mir mit: \n"
        "• Alles loswerden, zum Beispiel: \n"
        "• Nächstes Mal, so: \n\n"
        "Nachfragen\n"
        "• Frag mich:  \n"
        "• Wissen: , , \n"
        "• Bleibt etwas hier, das Claude lesen darf: \n\n"
        "Wenn es eng wird\n"
        "• Voller Tag: \n"
        "• Verreist: \n"
        "• Schließtage, zum Beispiel: \n"
        "• Ruhe:  (2 Stunden),  beendet sie\n\n"
        "Wenn etwas nicht passt\n"
        "• Wie ich euch verstanden habe, auch zum Ändern: \n"
        "• Missverstanden: \n"
        "• Klappt etwas nicht, schreib: "
    )


# ---- G1: the first hello ---------------------------------------------------------------------------------------------


@pytest.fixture
def new(tmp_path: Path) -> Iterator[Talk]:
    """A family moss has never spoken to."""
    talk = Talk(tmp_path)
    talk.conn.execute("DELETE FROM member_state")
    yield talk
    talk.w.close()


def test_g1_another_first_message_gets_its_answer_and_no_question(new: Talk) -> None:
    reply = new.say(PLAY, UNCLEAR)
    assert reply == f"{cli_text.FIRST_CONTACT_TEXT}\n\n{cli_text.CLAUDE_NOTICE}\n{cli_text.UNKNOWN_TEXT}"
    assert words(new) == []
    assert new.say(PLAY, UNCLEAR) == f"{cli_text.UNKNOWN_AGAIN_TEXT}\n{ASKED.format('Struppi')}"


def test_g1_the_example_of_the_first_message_is_a_command() -> None:
    assert "schreib: Fragen" in cli_text.FIRST_CONTACT_TEXT
    assert chat_facts.command("Fragen") == "questions"
