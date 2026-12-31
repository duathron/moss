"""Part V12, task A2: a message that crosses a text of moss was written without knowing that text.

`say(when, typed, sent=...)`: moss reads it at `when`, Signal had it at `sent`. The clock stands still unless a test
moves it, so a text of moss is out in the minute in which moss has read the message before it.
"""

import sqlite3
import sys
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from memory_world import add, plan, set_status
from signal_world import JONAS, MIKA, Bridge, Done
from test_agenda import at, d, idea
from test_signal_chat import RECEIPTS, SAVED, SAVED_ROWS, SENTENCE, Chat, J, M
from test_signal_chat import chat as chat  # a fixture
from test_smoke import enrolled, run_admin
from thinking_store import DOOR, answer, put_in_place

from moss import __main__ as entry
from moss import chat_plans, keep, memory, store
from moss.auth import add_member
from moss.brain import Engine, Health
from moss.channels.signal import SignalChannel
from moss.chat_over import GREETING_TEXT
from moss.cli_text import BEFORE_ALARM_TEXT, BEFORE_ANSWER_TEXT, BEFORE_QUESTION_TEXT, NOTHING_OPEN_TEXT
from moss.memory import Fact
from moss.store import open_store

GIFT = "Wir schenken ihm ein Fahrrad"
CROSSED = "kam noch vor meiner Frage. Beantworte bitte erst die, dann schick es noch einmal."
UNREAD = "kam noch vor meiner letzten Nachricht. Lies sie bitte erst, dann schick es noch einmal."


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_plans, "_states", {})
    monkeypatch.setattr(chat_plans, "_newer", {})


def parents(chat: Chat) -> None:
    for member, name in ((M, "Erika Muster"), (J, "Jonas Muster")):
        number = add(chat.conn, Fact("person", name, role="parent"), by=M)
        set_status(chat.conn, number, "active", by=M)
        chat.conn.execute("DELETE FROM person_member WHERE member_id = ?", (member,))
        chat.conn.execute("INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", (number, member))


def proposed(chat: Chat, title: str = "Fest", **more: Any) -> int:
    now = int(at("01-15 08:00").timestamp())
    values = {"created_by": None, "private": False, "health": False, "now": now, **more}
    number = memory.propose(chat.conn, idea(title, "04-20"), **values)
    assert number is not None
    return number


def status(chat: Chat, number: int) -> str:
    found = memory.entry(chat.conn, M, number)
    assert found is not None
    return found.status


def slow(chat: Chat, seconds: int) -> None:
    """From now on each text of moss needs this long until it is out."""
    real = chat.channel.send

    def send(msg: Any) -> None:
        real(msg)
        chat.clock += timedelta(seconds=seconds)

    chat.channel.send = send  # type: ignore[method-assign]
    chat.tick, chat.respond = entry.connect(chat.conn, chat.channel, None, "signal", None)


def restart(chat: Chat, when: str) -> None:
    chat_plans._states.clear()
    chat.clock = at(when)
    chat.tick, chat.respond = entry.connect(chat.conn, chat.channel, None, "signal", None)


def moved_plan(chat: Chat) -> int:
    """A running plan whose date is on another day in the calendar of both."""
    number = add(chat.conn, plan("Fest", target_on=d("04-20")), by=M)
    set_status(chat.conn, number, "active", by=M)
    chat.conn.execute("INSERT INTO calendar VALUES (1, 'familie', NULL, 5, NULL, NULL)")
    keep.set_moved(chat.conn, number, 1, keep.Moved(d("04-20"), "moved", d("04-27")))
    return number


def test_a_plan_is_not_taken_along_to_a_day_its_writer_had_not_read(chat: Chat) -> None:
    number = moved_plan(chat)
    chat.say("01-15 09:00", f"zeig {number}")
    keep.set_moved(chat.conn, number, 1, keep.Moved(d("04-20"), "moved", d("04-28")))
    chat.say("01-15 09:10", f"zeig {number}")
    assert UNREAD in chat.say("01-15 09:12", f"nimm {number} mit", sent="01-15 09:09")
    assert UNREAD not in chat.say("01-15 09:13", f"nimm {number} mit auf 28.4.", sent="01-15 09:09")
    assert UNREAD not in chat.say("01-15 09:14", f"nimm {number} mit", sent="01-15 09:14")


# ---- the same message twice, both written before the answer to the first one -------------------------------------


@pytest.mark.parametrize(
    "sent",
    [
        "09:10",
    ],
)  # 09:10 is the minute in which the warning went out
def test_a_note_written_twice_is_no_answer_to_the_warning(chat: Chat, sent: str) -> None:
    parents(chat)
    number = add(chat.conn, plan("Fest", target_on=d("02-20")), by=M)
    set_status(chat.conn, number, "active", by=M)
    typed = f"notiz {number}: {GIFT}"
    assert "Ist das ein Geschenk" in chat.say("01-15 09:10", typed, sent="01-15 09:09")
    second = chat.say("01-15 09:12", typed, sent=f"01-15 {sent}")
    counts = sent == "09:11"
    assert ("Notiert" in second) is counts and ("Ist das ein Geschenk" in second) is not counts
    assert ("Fahrrad" in chat.say("01-15 09:13", f"zeig {number}", JONAS)) is counts


@pytest.mark.parametrize(
    "sent",
    [
        "09:10",
    ],
)
def test_an_answer_written_twice_is_no_answer_to_the_warning(chat: Chat, sent: str) -> None:
    parents(chat)
    typed = f"antwort {proposed(chat)}: {GIFT}"
    assert "Ist das ein Geschenk" in chat.say("01-15 09:10", typed, sent="01-15 09:09")
    second = chat.say("01-15 09:12", typed, sent=f"01-15 {sent}")
    assert ("Notiert" in second) is (sent == "09:11")


@pytest.mark.parametrize("sent", ["09:10", "09:11"])
def test_a_yes_written_twice_activates_no_plan_that_nobody_has_read(chat: Chat, sent: str) -> None:
    number = proposed(chat)
    assert "kennst du noch nicht ganz" in chat.say("01-15 09:10", f"ja {number}", sent="01-15 09:09")
    second = chat.say("01-15 09:12", f"ja {number}", sent=f"01-15 {sent}")
    counts = sent == "09:11"
    assert status(chat, number) == ("active" if counts else "proposed")
    assert counts or second == f"„ja {number}“ {UNREAD}"
    assert counts or "ist eingeplant" in chat.say("01-15 09:13", f"ja {number}")


@pytest.mark.parametrize("sent", ["09:10", "09:11"])
def test_a_plan_is_not_shared_by_a_message_from_before_it_was_read(chat: Chat, sent: str) -> None:
    number = proposed(chat, created_by=M, private=True)
    memory.set_marker(chat.conn, f"guessed-{number}", "1")
    chat.say("01-15 09:10", f"gemeinsam {number}", sent="01-15 09:09")
    second = chat.say("01-15 09:12", f"gemeinsam {number}", sent=f"01-15 {sent}")
    counts = sent == "09:11"
    assert ("Ihr könnt ihn beide lesen" in second) is counts
    assert counts or second == f"„gemeinsam {number}“ {UNREAD}"
    assert ("Fest" in chat.say("01-15 09:13", "zeig", JONAS)) is counts


@pytest.mark.parametrize("sent", ["09:12", "09:13"])
def test_a_receipt_written_twice_settles_one_reminder(chat: Chat, sent: str) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10")
    assert "„Kerzen“" in chat.say("01-15 09:12", "erledigt", sent="01-15 09:11")
    second = chat.say("01-15 09:14", "erledigt", sent=f"01-15 {sent}")
    counts = sent == "09:13"
    assert counts or second == BEFORE_ANSWER_TEXT.format(text="„Laterne“")
    assert chat.rows(RECEIPTS) == [("Kerzen", "done")]
    assert not counts or second == "Ist „Laterne“ erledigt?"


def test_a_plan_that_a_briefing_only_names_is_shown_before_a_yes_counts(chat: Chat) -> None:
    number = proposed(chat, now=int(at("02-01 12:00").timestamp()))
    chat.go("02-07 18:00", "02-07 18:01")
    assert f"\n• Vorschlag: „Fest“, Di 20.04. ({number})" in chat.to(MIKA)[-1]
    assert "Laterne basteln" in chat.say("02-07 18:02", f"ja {number}")
    assert chat.say("02-07 18:04", f"ja {number}", sent="02-07 18:01") == f"„ja {number}“ {UNREAD}"
    assert "ist eingeplant" in chat.say("02-07 18:05", f"ja {number}")


# ---- answers to the questions of a plan --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "typed"),
    [("09:00", "Bei der Bank war ich heute schon"), ("09:01", "a) Bei der Bank war ich heute schon")],
)
def test_what_is_written_while_moss_thinks_is_no_answer_to_the_plan(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, sent: str, typed: str
) -> None:
    parents(chat)
    fake = put_in_place(monkeypatch)
    fake.answers.append(answer())
    engine = Engine(DOOR, False, Health(lambda: 0.0, print), lambda: chat.clock)
    chat.tick, chat.respond = entry.connect(chat.conn, chat.channel, engine, "signal", None)
    assert "Karten kaufen" in chat.get("01-15 09:00", text_of("plane Theater am 20.2."))[-1]
    second = chat.say("01-15 09:02", typed, sent=f"01-15 {sent}")
    assert ("Notiert für „Theater“" in second) is (sent == "09:01")
    if sent == "09:01":  # a second answer, written before moss has noted the first one, still knows the question
        assert "Notiert für „Theater“" in chat.say("01-15 09:02", "Wir sind zu acht", sent="01-15 09:01")


def text_of(typed: str) -> dict[str, Any]:
    from signal_world import text

    return text(typed)


# ---- a question that is still open -------------------------------------------------------------------------------


def wish(about: str) -> str:
    return f"Erinnere mich morgen um 9 Uhr an {about}"


def test_three_wishes_written_while_moss_was_off(chat: Chat) -> None:
    assert "“ erinnern?" in chat.say("01-15 09:30", wish("Milch"), sent="01-15 09:00")
    for sent, about in (("09:01", "Brot"), ("09:02", "Kuchen")):
        said = chat.say("01-15 09:30", wish(about), sent=f"01-15 {sent}")
        assert said == f"Zu deiner Nachricht von {sent}:\n„{wish(about)}“ {CROSSED}"
    assert "„Milch“" in chat.say("01-15 09:31", "ja")
    assert chat.rows(SAVED_ROWS) == [(M, "Milch")]
    assert "“ erinnern?" in chat.say("01-15 09:32", wish("Brot"))
    assert "„Brot“" in chat.say("01-15 09:33", "ja")


@pytest.mark.parametrize(
    "typed",
    [
        "Hilfe",
        "ja 3",
        "Pause",
        "plane Zoo am 3.4.",
    ],
)
def test_nothing_that_crosses_a_question_throws_it_away(chat: Chat, typed: str) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert chat.say("01-15 09:02", typed, sent="01-15 09:00") == f"„{typed}“ {CROSSED}"
    assert SAVED in chat.say("01-15 09:03", "ja")


def test_a_long_message_is_named_by_its_beginning(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    said = chat.say("01-15 09:02", "Wort\n" * 100, sent="01-15 09:00")
    assert said.startswith("„Wort Wort") and said.endswith(f"…“ {CROSSED}") and len(said) < 160


def test_a_message_that_knows_the_question_still_lets_it_go(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert chat.say("01-15 09:03", "Hilfe", sent="01-15 09:02").startswith("Das war kein ja und kein nein")
    assert SAVED not in chat.say("01-15 09:04", "ja")


def test_a_yes_that_knows_the_question_counts_although_another_text_has_crossed_it(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert CROSSED in chat.say("01-15 09:04", "Hilfe", sent="01-15 09:00")
    assert SAVED in chat.say("01-15 09:04", "ja", sent="01-15 09:02")


def test_a_question_that_has_run_out_holds_nothing_back(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert CROSSED not in chat.say("01-15 09:12", "Hilfe", sent="01-15 09:00")


@pytest.mark.parametrize(
    "typed",
    [
        "Hilfe",
    ],
)
def test_without_an_open_question_a_crossing_message_is_answered_as_ever(chat: Chat, typed: str) -> None:
    chat.say("01-15 09:01", "Hilfe")
    assert "kam noch vor" not in chat.say("01-15 09:02", typed, sent="01-15 09:00")


@pytest.mark.parametrize(
    "sent",
    [
        "09:01",
    ],
)
def test_a_question_about_the_family_waits_too(chat: Chat, sent: str) -> None:
    assert "Wie heißt du?" in chat.say("01-15 09:01", "Fragen")
    before = chat.rows("SELECT * FROM asking")
    said = chat.say("01-15 09:03", "Laterne", sent=f"01-15 {sent}")
    assert (said == f"„Laterne“ {CROSSED}") is (sent == "09:01")
    assert (chat.rows("SELECT * FROM asking") == before) is (sent == "09:01")


@pytest.mark.parametrize(
    "word",
    [
        "erledigt",
    ],
)
def test_a_wish_followed_at_once_by_a_receipt(chat: Chat, word: str) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00")
    chat.say("01-15 09:02", SENTENCE, sent="01-15 09:01")
    said = chat.say("01-15 09:02", word, sent="01-15 09:01")
    assert "„Laterne“" in said and said.endswith("\nMeine Frage ist noch offen.")
    assert [text for text, _ in chat.rows(RECEIPTS)] == ["Laterne"]
    assert SAVED in chat.say("01-15 09:03", "ja")


# ---- the time counts when the text is out ------------------------------------------------------------------------


@pytest.mark.parametrize("sent", ["09:01", "09:02"])
def test_a_yes_from_before_the_question_had_arrived_does_nothing(chat: Chat, sent: str) -> None:
    slow(chat, 90)
    chat.say("01-15 09:00", SENTENCE)
    said = chat.say("01-15 09:03", "ja", sent=f"01-15 {sent}")
    assert (said == BEFORE_QUESTION_TEXT) is (sent == "09:01")
    assert (chat.rows(SAVED_ROWS) == []) is (sent == "09:01")


@pytest.mark.parametrize("sent", ["09:11", "09:12"])
def test_a_receipt_from_before_the_reminder_had_arrived_does_nothing(chat: Chat, sent: str) -> None:
    slow(chat, 90)
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10")
    said = chat.say("01-15 09:13", "erledigt", sent=f"01-15 {sent}")
    assert (said == BEFORE_ALARM_TEXT.format(text="„Kerzen“")) is (sent == "09:11")
    assert (chat.rows(RECEIPTS) == []) is (sent == "09:11")


def test_after_a_restart_the_safe_side_counts(chat: Chat) -> None:
    """moss does not know any more when the question was out, so it allows the two minutes that sending can take."""
    chat.say("01-15 09:01", SENTENCE)
    restart(chat, "01-15 09:05")
    assert chat.say("01-15 09:06", "ja", sent="01-15 09:03") == BEFORE_QUESTION_TEXT
    assert SAVED in chat.say("01-15 09:06", "ja", sent="01-15 09:04")


def test_a_clock_that_is_set_back_does_not_refuse_what_is_new(chat: Chat) -> None:
    restart(chat, "01-15 12:00")
    chat.say("01-15 09:01", SENTENCE)
    assert SAVED in chat.say("01-15 09:03", "ja", sent="01-15 09:02")


def test_after_a_quick_restart_a_message_from_after_the_start_counts(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    restart(chat, "01-15 09:02")
    assert SAVED in chat.say("01-15 09:03", "ja", sent="01-15 09:03")


@pytest.mark.parametrize(("shown", "counts"), [("01-14", True), ("01-15", False)])
def test_after_a_restart_a_plan_counts_as_read_from_the_next_day_on(chat: Chat, shown: str, counts: bool) -> None:
    number = proposed(chat)
    memory.set_marker(chat.conn, f"shown-{M}-{number}", f"2027-{shown}")
    restart(chat, "01-15 09:05")
    said = chat.say("01-15 09:06", f"ja {number}", sent="01-15 09:04")
    assert ("ist eingeplant" in said) is counts
    assert counts or "ist eingeplant" in chat.say("01-15 09:07", f"ja {number}")


# ---- which reminder is meant -------------------------------------------------------------------------------------


def two_reminders(chat: Chat) -> None:
    chat.reminder(M, "Herd aus", "01-15 09:00")
    chat.reminder(M, "Tabletten", "01-15 09:05")
    chat.go("01-15 09:00", "01-15 09:05")


@pytest.mark.parametrize(
    "word",
    [
        "erledigt",
    ],
)
def test_a_receipt_settles_the_last_reminder_its_writer_could_know(chat: Chat, word: str) -> None:
    two_reminders(chat)
    assert "„Herd aus“" in chat.say("01-15 09:06", word, sent="01-15 09:04")
    assert [text for text, _ in chat.rows(RECEIPTS)] == ["Herd aus"]
    assert chat.say("01-15 09:07", "erledigt") == "Ist „Tabletten“ erledigt?"
    assert chat.say("01-15 09:08", "ja").startswith("Danke, „Tabletten“ ist erledigt.")


def test_a_receipt_from_the_second_of_the_newer_reminder_settles_nothing(chat: Chat) -> None:
    two_reminders(chat)
    assert chat.say("01-15 09:06", "erledigt", sent="01-15 09:05") == BEFORE_ALARM_TEXT.format(text="„Tabletten“")
    assert chat.rows(RECEIPTS) == []


def test_a_receipt_settles_the_right_reminder_after_a_restart_too(chat: Chat) -> None:
    chat.reminder(M, "Herd aus", "01-15 09:00")
    chat.reminder(M, "Tabletten", "01-15 09:05")
    chat.go("01-15 09:00")
    restart(chat, "01-15 09:10")
    chat.go("01-15 09:10")
    assert "Danke, „Herd aus“ ist erledigt" in chat.say("01-15 09:11", "erledigt", sent="01-15 09:04")


def test_a_receipt_after_the_nudge_means_the_reminder_that_was_nudged(chat: Chat) -> None:
    """Laterne is older, but its nudge was the last thing moss has asked."""
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:20")
    chat.go("01-15 09:00", "01-15 09:20", "01-15 09:31")
    assert "Noch offen: Laterne" in chat.to(MIKA)[-1]
    assert "Danke, „Laterne“ ist erledigt" in chat.say("01-15 09:33", "erledigt", sent="01-15 09:32")


def test_a_receipt_from_before_the_nudge_means_the_newer_reminder(chat: Chat) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:20")
    chat.go("01-15 09:00", "01-15 09:20", "01-15 09:31")
    assert "Danke, „Kerzen“ ist erledigt" in chat.say("01-15 09:33", "erledigt", sent="01-15 09:30")
    assert chat.rows(RECEIPTS) == [("Kerzen", "done")]


# ---- midnight ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("word", "saved"), [("ja", 1), ("nein", 0)])
def test_a_yes_or_no_of_the_last_five_minutes_counts_across_midnight(chat: Chat, word: str, saved: int) -> None:
    chat.say("01-15 23:57", SENTENCE)
    said = chat.say("01-16 00:00", word, sent="01-15 23:58")
    assert "kam erst jetzt an" not in said and len(chat.rows(SAVED_ROWS)) == saved
    assert chat.rows("SELECT * FROM pending") == []


@pytest.mark.parametrize(("word", "when", "counts"), [("erledigt", "00:03", True), ("ok", "00:04", False)])
def test_a_receipt_of_the_last_five_minutes_counts_across_midnight(
    chat: Chat, word: str, when: str, counts: bool
) -> None:
    chat.reminder(M, "Laterne", "01-15 23:50")
    chat.go("01-15 23:50")
    said = chat.say(f"01-16 {when}", word, sent="01-15 23:58")
    assert ("kam erst jetzt an" in said) is not counts
    assert len(chat.rows(RECEIPTS)) == counts


@pytest.mark.parametrize(
    "typed",
    [
        "Hilfe",
        "später 20 Minuten",
    ],
)
def test_everything_else_of_another_day_is_only_reported(chat: Chat, typed: str) -> None:
    assert "kam erst jetzt an" in chat.say("01-16 00:00", typed, sent="01-15 23:59")


# ---- the question after an appointment ------------------------------------------------------------------------------


def test_a_message_that_crossed_the_question_after_a_doctor_keeps_its_meaning(chat: Chat) -> None:
    store.allow_calendar(chat.conn, 1, "familie", None)
    [calendar] = store.calendars(chat.conn)
    store.replace_appointments(chat.conn, calendar, [("2027-01-14", None, "09:00", "Kinderarzt")], 1800000000)
    chat.say("01-15 06:43", SENTENCE)
    chat.go("01-15 06:45")
    assert all("Gestern war „Kinderarzt“" in chat.to(who)[-1] for who in (MIKA, JONAS))
    assert SAVED in chat.say("01-15 06:47", "ja", sent="01-15 06:44")  # to the offer, which its writer had read
    chat.say("01-15 06:48", "ja")  # to the question: no yes that stores anything
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")] and chat.rows("SELECT id FROM entry") == []
    offered = chat.say("01-15 06:49", "plane Folgetermin am 12.3.", JONAS)
    assert offered.startswith("Vorschlag für euch beide: „Folgetermin“, Fr 12.03. (1)")


def test_an_answer_that_crossed_the_question_after_a_doctor_is_none_to_it(chat: Chat) -> None:
    store.allow_calendar(chat.conn, 1, "familie", None)
    [calendar] = store.calendars(chat.conn)
    store.replace_appointments(chat.conn, calendar, [("2027-01-14", None, "09:00", "Kinderarzt")], 1800000000)
    chat.say("01-15 06:43", "Hilfe")
    chat.go("01-15 06:45")
    for typed in ("nein", "12.3."):
        assert "Folgetermin" not in (said := chat.say("01-15 06:47", typed, sent="01-15 06:44")) and "Gut." not in said
    assert chat.say("01-15 06:48", "12.3.") == "Dann schreib: plane Folgetermin Kinderarzt am 12.03."
    chat.say("01-15 06:49", "nein", JONAS)
    chat.reminder(M, "Laterne", "01-15 07:00")
    chat.go("01-15 07:00")
    assert chat.say("01-15 07:01", "nein") != "Gut."  # something came after it


def test_no_to_the_question_after_a_doctor(chat: Chat) -> None:
    store.allow_calendar(chat.conn, 1, "familie", None)
    [calendar] = store.calendars(chat.conn)
    store.replace_appointments(chat.conn, calendar, [("2027-01-14", None, "09:00", "Kinderarzt")], 1800000000)
    chat.say("01-15 06:43", "Hilfe")
    chat.go("01-15 06:45")
    assert chat.say("01-15 06:48", "nein") == "Gut."


# ---- the start ---------------------------------------------------------------------------------------------------


def test_12_the_real_start_reaches_both_parents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, bridge = enrolled(tmp_path), Bridge()
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    conn: sqlite3.Connection = open_store(Path(path))
    add_member(conn, "signal", JONAS, "parent")
    conn.close()
    for member in ("1", "2"):
        due = ["add-reminder", "--member", member, "--at", "2027-01-15T10:00:00+01:00"]
        assert run_admin(["--db", path, *due], b"Laterne\n").returncode == 0
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--db", path])
    monkeypatch.setattr(entry, "wall_clock", lambda: at("01-15 10:00"))
    monkeypatch.setattr(entry, "open_bridge", lambda path: bridge.connect())
    monkeypatch.setattr(entry, "SignalChannel", partial(SignalChannel, sleep=bridge.sleep))
    with pytest.raises(Done):
        entry.main()
    said = ("Erinnerung: Laterne", GREETING_TEXT)  # neither of them has ever written
    assert sorted(bridge.sent) == sorted(([who], text) for who in (MIKA, JONAS) for text in said)


def test_nothing_is_open_after_all_receipts(chat: Chat) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00")
    chat.say("01-15 09:02", "erledigt", sent="01-15 09:01")
    assert chat.say("01-15 09:03", "erledigt", sent="01-15 09:01") == NOTHING_OPEN_TEXT
