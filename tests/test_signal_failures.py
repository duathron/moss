"""Part V12, task A3: when something goes wrong (plan rows 20 to 25), the reply to one certain message, and one moss for
each database.

The bridge of `signal_world`: `away` it does not run, `unreachable` it says that it has not sent, `unclear` the text
arrives but moss does not hear of it.
"""

from dataclasses import replace
from datetime import timedelta
from itertools import chain, repeat
from pathlib import Path
from typing import Any

import pytest
from memory_world import add, plan, set_status, step
from signal_world import JONAS, MIKA, Bridge, data, item, text
from test_agenda import at, d
from test_signal import home as home  # a fixture
from test_signal_chat import RECEIPTS, SAVED, SAVED_ROWS, SENTENCE, Chat, J, M
from test_signal_chat import chat as chat  # a fixture
from test_signal_crossed import GIFT, moved_plan, parents, proposed, restart, status
from test_signal_crossed import fresh as fresh  # a fixture
from test_smoke import enrolled

from moss import auth, backup, memory, notify, receipt, scheduler
from moss.channel import NotSent
from moss.channels.signal import BridgeError
from moss.cli_text import FIRST_CONTACT_TEXT, QUOTED_GONE_TEXT, QUOTED_SEVERAL_TEXT
from moss.store import InUse, StoreError, only_moss, open_store

LOST = "Meine Antwort auf deine Nachricht von {} kam nicht durch. "
AGAIN = LOST + "Schick sie bitte noch einmal."
LOOK = LOST + (
    "Vielleicht ist es trotzdem schon gemacht. Schau bitte erst nach, bevor du es noch einmal schickst: "
    "Pläne zeigt dir „zeig“, Erinnerungen zeigt dir „Was weißt du über Erinnerungen?“."
)


class Crash(BaseException):
    """The process is gone: nothing in moss catches this."""


def off(chat: Chat, home: Path) -> None:
    chat.bridge.away = home / ".config" / "moss" / "signal" / "socket"


def minutes(chat: Chat, first: str, last: str) -> None:
    chat.clock = at(first)
    while chat.clock <= at(last):
        chat.tick()
        chat.clock += timedelta(minutes=1)


def fails(chat: Chat, when: str, typed: str, home: Path | None = None, sent: str | None = None) -> None:
    """moss gets this, and its answer does not get out. `home`: because the bridge goes away in between."""
    if home is not None:
        chat.bridge.leaves = home / ".config" / "moss" / "signal" / "socket"
    with pytest.raises(BridgeError):
        chat.say(when, typed, sent=sent)


def then(chat: Chat, when: str, typed: str, told: str, sent: str | None = None) -> str:
    """The next message after a lost answer: first the parent is told of that one."""
    [first, answer] = chat.get(when, text(typed), sent)
    assert first == told
    return answer


def poll(chat: Chat) -> None:
    """What the reader does beside the rounds: one `receive` that brings nothing."""
    chat.bridge.script = [[], []]
    assert chat.channel._fetch() == []


def tries(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """When moss tried to send, and the first word of it."""
    seen: list[tuple[str, str]] = []
    real = chat.channel.send

    def send(msg: Any) -> None:
        seen.append((f"{chat.clock:%H:%M}", msg.text.split()[0]))
        real(msg)

    monkeypatch.setattr(chat.channel, "send", send)
    chat.tick, chat.respond = notify_again(chat)
    return seen


def notify_again(chat: Chat) -> Any:
    restart(chat, f"{chat.clock:%m-%d %H:%M}")
    return chat.tick, chat.respond


# ---- row 20: certainly not sent ----------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["away", "limit"])
def test_20_a_reminder_waits_for_the_bridge_and_comes_once(
    chat: Chat, home: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    seen = tries(chat, monkeypatch)
    chat.reminder(M, "Laterne", "01-15 09:00")
    if how == "away":
        off(chat, home)
    else:
        chat.bridge.refuse = {"code": -5, "message": "Failed to send message due to rate limiting", "data": None}
    minutes(chat, "01-15 09:00", "01-15 13:30")
    assert chat.to(MIKA) == []
    chat.bridge.away = chat.bridge.refuse = None
    minutes(chat, "01-15 13:31", "01-15 14:12")
    assert [when for when, _ in seen] == ["09:00", "09:02", "09:12", "10:12", "11:12", "12:12", "13:12", "14:12"]
    assert chat.to(MIKA) == ["Erinnerung (verspätet, fällig 15.01. 09:00): Laterne"]


def test_20_as_soon_as_the_parent_writes_it_comes_at_once(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    off(chat, home)
    minutes(chat, "01-15 09:00", "01-15 12:20")
    chat.bridge.away = None
    chat.say("01-15 12:21", "Hilfe")
    chat.go("01-15 12:21")
    assert chat.to(MIKA)[1:] == ["Erinnerung (verspätet, fällig 15.01. 09:00): Laterne"]


def test_20_waiting_keeps_the_open_question(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "02-01 12:00")
    chat.reminder(M, "Kerzen", "01-15 09:00")
    off(chat, home)
    chat.go("01-15 09:00", "01-15 09:02")
    chat.bridge.away = None
    assert "vergessen?" in chat.say("01-15 09:03", "Vergiss Laterne")
    off(chat, home)
    chat.go("01-15 09:04")
    chat.bridge.away = None
    chat.go("01-15 09:05")  # not tried now
    assert not any("Kerzen" in said for said in chat.to(MIKA))


# ---- one message that can never be sent --------------------------------------------------------------------------

STUCK = (
    "Eine Nachricht an dich von {} kam vielleicht nicht an, andere schon. Schau bitte selbst nach: "
    "Pläne zeigt dir „zeig“, Erinnerungen zeigt dir „Was weißt du über Erinnerungen?“."
)
DUE = ("09:01", "09:03", "09:04", "09:20", "09:21", "10:05", "11:40", "13:30")


def test_one_message_that_never_goes_out_holds_up_no_other(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.stuck = "Kaputt"
    chat.reminder(M, "Kaputt", "01-15 09:00")
    for when in DUE:
        chat.reminder(M, f"Laterne {when}", f"01-15 {when}")
    came: dict[str, str] = {}
    chat.clock = at("01-15 09:00")
    while chat.clock <= at("01-15 14:00"):
        chat.tick()
        for said in chat.to(MIKA):
            came.setdefault(said, f"{chat.clock:%H:%M}")
        chat.clock += timedelta(minutes=1)
    # only after its second failure may another one try; from then on each comes in its minute
    assert [came[f"Erinnerung: Laterne {when}"] for when in DUE] == ["09:03", *DUE[1:]]
    assert chat.to(MIKA).count(STUCK.format("09:00")) == 1 and came[STUCK.format("09:00")] < "09:30"
    assert len(chat.to(MIKA)) == len(DUE) + 1 + 3  # and the nudges, three a day
    assert len(seen) - len(chat.to(MIKA)) < 10  # it is tried on, but not all the time
    chat.bridge.stuck = None
    minutes(chat, "01-15 14:01", "01-15 15:01")
    assert "Erinnerung (verspätet, fällig 15.01. 09:00): Kaputt" in chat.to(MIKA)


@pytest.mark.parametrize(
    ("code", "other"),
    [(-32603, "09:03"), (-1, "15:00")],  # while it is still tried, and long after
)
def test_a_stuck_message_that_may_have_arrived_is_told_once_after_its_tries(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, code: int, other: str
) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.stuck, chat.bridge.stuck_code = "Kaputt", code
    chat.reminder(M, "Kaputt", "01-15 09:00")
    chat.reminder(M, "Laterne", f"01-15 {other}")
    minutes(chat, "01-15 09:00", "01-15 10:50")
    assert STUCK.format("09:00") not in chat.to(MIKA)  # four tries: it can still come
    minutes(chat, "01-15 10:51", "01-16 12:00")
    assert chat.to(MIKA).count(STUCK.format("09:00")) == 1
    assert len([1 for _, word in seen if word.startswith("Erinnerung")]) == 6 + 1
    assert chat.rows("SELECT text FROM reminder WHERE done_at IS NULL") == [("Kaputt",)]


def test_a_message_that_fails_now_certainly_and_now_unclearly_is_told_too(chat: Chat) -> None:
    chat.bridge.stuck, chat.bridge.stuck_code = "Kaputt", -1
    chat.reminder(M, "Kaputt", "01-15 09:00")
    chat.reminder(M, "Laterne", "01-15 09:03")
    minutes(chat, "01-15 09:00", "01-15 09:01")
    chat.bridge.stuck_code = -32602
    minutes(chat, "01-15 09:02", "01-15 13:00")
    assert chat.to(MIKA).count(STUCK.format("09:00")) == 1


def test_the_nudge_is_not_spent_on_an_outage(chat: Chat) -> None:
    """It has only one try: it goes neither before its time nor in place of what has failed."""
    chat.reminder(M, "Laterne", "01-15 09:00")
    nudge = at("01-15 09:00") + timedelta(seconds=scheduler.NUDGE_AFTER_SECONDS)
    chat.go("01-15 09:00")
    chat.reminder(M, "Kerzen", f"{nudge - timedelta(minutes=3):%m-%d %H:%M}")
    chat.bridge.unreachable = MIKA
    minutes(chat, f"{nudge - timedelta(minutes=3):%m-%d %H:%M}", f"{nudge + timedelta(minutes=20):%m-%d %H:%M}")
    chat.bridge.unreachable = None
    minutes(chat, f"{nudge + timedelta(minutes=21):%m-%d %H:%M}", f"{nudge + timedelta(minutes=80):%m-%d %H:%M}")
    assert any(said.startswith("Noch offen") and "Laterne" in said for said in chat.to(MIKA))


def test_when_the_parent_writes_the_stuck_one_is_tried_at_once(chat: Chat) -> None:
    chat.bridge.stuck = "Kaputt"
    chat.reminder(M, "Kaputt", "01-15 09:00")
    chat.reminder(M, "Laterne", "01-15 09:03")
    minutes(chat, "01-15 09:00", "01-15 09:30")  # its next try would be after ten
    chat.bridge.stuck = None
    chat.say("01-15 09:31", "Hilfe")
    chat.go("01-15 09:31")
    assert "Erinnerung (verspätet, fällig 15.01. 09:00): Kaputt" in chat.to(MIKA)


def test_one_success_in_an_outage_does_not_bring_a_try_for_each_message(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.stuck = "Kerzen"  # all of these have failed once when something gets through
    for number in range(6):
        chat.reminder(M, f"Kerzen {number}", "01-15 09:00")
    minutes(chat, "01-15 09:00", "01-15 14:30")
    chat.reminder(M, "Laterne", "01-15 14:31")
    minutes(chat, "01-15 14:31", "01-15 15:15")
    assert "Laterne" in chat.to(MIKA)[0]
    after = [when for when, _ in seen if when > "15:03"]
    assert after == ["15:04", "15:04", "15:06"]  # one alone, and from the second on all of them wait


def test_a_briefing_that_never_goes_out_holds_up_no_reminder(chat: Chat) -> None:
    chat.bridge.stuck = "Guten Morgen"
    memory.set_marker(chat.conn, "daily-2", "2027-01-15")
    chat.conn.execute("INSERT INTO calendar (id, source_id, read_at) VALUES (1, 'x', 0)")  # so there is one
    for when in ("06:50", "07:30", "08:20"):
        chat.reminder(M, f"Laterne {when}", f"01-15 {when}")
    minutes(chat, "01-15 06:45", "01-15 08:20")
    got = [said for said in chat.to(MIKA) if not said.startswith("Noch offen")]
    assert got == [
        *(f"Erinnerung: Laterne {when}" for when in ("06:50",)),
        STUCK.format("06:45"),
        *(f"Erinnerung: Laterne {when}" for when in ("07:30", "08:20")),
    ]


def test_after_an_outage_that_nobody_saw_end_the_stuck_one_does_not_stand_in_front(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat.bridge.unreachable = MIKA
    for about in ("Kaputt 1", "Kaputt 2", "Laterne", "Kerzen"):
        chat.reminder(M, about, "01-15 09:00")
    minutes(chat, "01-15 09:00", "01-15 12:30")
    chat.bridge.unreachable, chat.bridge.stuck = None, "Kaputt"
    minutes(chat, "01-15 12:31", "01-15 13:40")
    late = "Erinnerung (verspätet, fällig 15.01. 09:00): "
    assert {f"{late}Laterne", f"{late}Kerzen"} <= set(chat.to(MIKA))


def test_a_new_reminder_does_not_inherit_the_tries_of_a_forgotten_one(chat: Chat) -> None:
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Kerzen", "01-15 09:00")
    minutes(chat, "01-15 09:00", "01-15 11:20")  # five tries: now it waits for a sign
    chat.bridge.unclear = None
    [(old,)] = chat.rows("SELECT id FROM reminder")
    assert memory.forget(chat.conn, M, reminder_id=old)
    before = len(chat.to(MIKA))
    chat.reminder(M, "Laterne", "01-15 12:20")
    chat.go("01-15 12:20")
    assert chat.to(MIKA)[before:] == ["Erinnerung: Laterne"]


# ---- row 21: it may have arrived ---------------------------------------------------------------------------------


def test_21_five_tries_then_quiet_and_a_last_one_when_the_parent_writes(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Laterne", "01-15 09:00")
    minutes(chat, "01-15 09:00", "01-15 16:00")
    assert [when for when, _ in seen] == ["09:00", "09:02", "09:12", "10:12", "11:12"]
    for when, until in (("01-15 16:01", "01-15 22:00"), ("01-15 22:01", "01-16 08:00")):
        fails(chat, when, "Hilfe")
        minutes(chat, when, until)  # first the five tries to say that the answer did not get out
    assert len([1 for when, word in seen if word.startswith("Erinnerung")]) == 6  # one last, not one for each message


def test_21_what_else_reaches_the_parent_gives_it_the_last_try_too(chat: Chat) -> None:
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 14:00")
    minutes(chat, "01-15 09:00", "01-15 13:00")
    chat.bridge.unclear = None
    minutes(chat, "01-15 13:01", "01-15 13:59")
    assert len(chat.to(MIKA)) == 5
    minutes(chat, "01-15 14:00", "01-15 14:10")
    assert [said.split(": ")[1] for said in chat.to(MIKA)[5:]] == ["Kerzen", "Laterne"]


def test_21_after_the_last_try_a_reminder_claims_nothing_and_keeps_the_open_question(chat: Chat) -> None:
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Laterne", "02-01 12:00")
    chat.reminder(M, "Kerzen", "01-15 09:00")
    minutes(chat, "01-15 09:00", "01-15 11:20")
    chat.conn.execute("INSERT INTO nudge (reminder_id, at) VALUES (1, 0)")
    with pytest.raises(BridgeError):
        chat.say("01-15 11:21", "Hilfe")
    minutes(chat, "01-15 11:22", "01-15 22:00")  # the sixth try and those of the sentence
    chat.bridge.unclear = None
    before = chat.rows("SELECT claimed_at FROM reminder ORDER BY id")
    assert "vergessen?" in chat.get("01-16 09:00", text("Vergiss Laterne"))[-1]
    chat.go("01-16 09:01")
    assert chat.rows("SELECT claimed_at FROM reminder ORDER BY id") == before
    chat.say("01-16 09:02", "ja")
    assert chat.rows(SAVED_ROWS) == [(M, "Kerzen")]


# ---- the connection was gone and is back -------------------------------------------------------------------------


def test_after_hours_without_a_network_a_reminder_comes_at_once(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    """The bridge runs all the time, and each `receive` comes back empty: that alone proves nothing."""
    seen = tries(chat, monkeypatch)
    for number in (M, J):
        chat.reminder(number, "Kind abholen", "01-15 09:00")
    chat.clock = at("01-15 09:00")
    while chat.clock <= at("01-15 13:10"):
        chat.bridge.has_net = chat.clock > at("01-15 13:00")
        poll(chat)
        chat.tick()
        chat.clock += timedelta(minutes=1)
    late = "Erinnerung (verspätet, fällig 15.01. 09:00): Kind abholen"
    assert (chat.to(MIKA), chat.to(JONAS)) == ([late], [late])
    assert [when for when, _ in seen] == [
        w for w in ("09:00", "09:02", "09:12", "10:12", "11:12", "13:01") for _ in "ab"
    ]


@pytest.mark.parametrize("how", ["send only", "hung", "bridge"])
def test_only_a_connection_that_was_gone_ends_a_wait(chat: Chat, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.refuse = {"code": -3, "message": "geheim", "data": None}
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00", "01-15 09:02")
    if how == "hung":
        times = chain((0.0,), repeat(95.0))
        monkeypatch.setattr(chat.channel, "_clock", lambda: next(times))
    if how == "bridge":
        chat.bridge.script = [None, [], []]
        assert chat.channel._fetch() == []
    else:
        poll(chat)
    chat.go("01-15 09:04")
    assert [when for when, _ in seen] == ["09:00", "09:02", *([] if how == "send only" else ["09:04"])]


def test_a_connection_that_comes_and_goes_gives_no_more_than_six_unclear_tries(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.clock = at("01-15 09:00")
    while chat.clock <= at("01-15 12:00"):
        chat.bridge.has_net = False
        poll(chat)
        chat.bridge.has_net = True
        poll(chat)
        chat.tick()
        chat.clock += timedelta(minutes=1)
    assert len(seen) == 6


# ---- row 22: the other parent ------------------------------------------------------------------------------------


def test_22_an_error_with_one_parent_makes_nobody_else_wait(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    real = chat.channel.send

    def send(msg: Any) -> None:
        order.append(f"{chat.clock:%H:%M} {'Mika' if msg.recipient.id == MIKA else 'Jonas'}")
        real(msg)

    monkeypatch.setattr(chat.channel, "send", send)
    chat.tick, chat.respond = notify_again(chat)
    chat.bridge.unreachable = MIKA
    for member in (M, J):
        for when in ("09:00", "09:01", "09:02"):
            chat.reminder(member, f"Laterne {when}", f"01-15 {when}")
    minutes(chat, "01-15 09:00", "01-15 09:02")
    assert [said[-5:] for said in chat.to(JONAS)] == ["09:00", "09:01", "09:02"]
    # one try, however much is due; and from the second one on it comes last, because a send can hang for two minutes
    assert order == ["09:00 Mika", "09:00 Jonas", "09:01 Jonas", "09:02 Jonas", "09:02 Mika"]


# ---- row 23: an answer that did not get out ----------------------------------------------------------------------


def test_23_a_plan_whose_text_did_not_get_out_is_not_read(chat: Chat, home: Path) -> None:
    number = proposed(chat)
    fails(chat, "01-15 09:00", f"zeig {number}", home)
    chat.bridge.away = None
    assert "kennst du noch nicht ganz" in then(chat, "01-15 09:01", f"ja {number}", AGAIN.format("09:00"))
    assert status(chat, number) == "proposed"
    minutes(chat, "01-15 09:02", "01-15 12:00")
    assert len(chat.to(MIKA)) == 2  # it is told once
    assert "ist eingeplant" in chat.say("01-15 12:01", f"ja {number}")


def test_23_a_plan_read_before_stays_read(chat: Chat, home: Path) -> None:
    number = proposed(chat)
    chat.say("01-15 09:00", f"zeig {number}")
    fails(chat, "01-15 09:05", f"zeig {number}", home)
    chat.bridge.away = None
    assert "ist eingeplant" in then(chat, "01-15 09:06", f"ja {number}", AGAIN.format("09:05"))


def test_23_a_new_day_whose_text_did_not_get_out_is_not_read(chat: Chat, home: Path) -> None:
    number = moved_plan(chat)
    fails(chat, "01-15 09:00", f"zeig {number}", home)
    assert memory.marks(chat.conn, M, "moved") == {}
    chat.bridge.away = None
    then(chat, "01-15 09:01", f"zeig {number}", AGAIN.format("09:00"))
    assert memory.marks(chat.conn, M, "moved") == {number: "2027-04-27"}


@pytest.mark.parametrize("question", [SENTENCE, "Vergiss Laterne", "Fragen"])
def test_23_a_question_that_did_not_get_out_gets_no_answer(chat: Chat, home: Path, question: str) -> None:
    chat.reminder(M, "Laterne", "02-01 12:00")
    fails(chat, "01-15 09:00", question, home)
    chat.bridge.away = None
    told = LOOK if question == "Fragen" else AGAIN  # which topic it was about stays noted
    # it is gone: the parent is not told of a question that nobody has seen
    answer = then(chat, "01-15 09:01", "Erika" if question == "Fragen" else "ja", told.format("09:00"))
    assert "vor meiner Frage" not in answer
    assert chat.rows(SAVED_ROWS) == [(M, "Laterne")] and chat.rows("SELECT * FROM entry") == []


def test_23_a_question_from_before_stays_open(chat: Chat, home: Path) -> None:
    chat.say("01-15 09:01", SENTENCE)
    fails(chat, "01-15 09:02", "Hilfe", home, sent="01-15 09:00")
    chat.bridge.away = None
    assert SAVED in then(chat, "01-15 09:03", "ja", AGAIN.format("09:00"))


def test_23_a_warning_that_did_not_get_out_is_not_answered(chat: Chat, home: Path) -> None:
    parents(chat)
    typed = f"antwort {proposed(chat)}: {GIFT}"
    fails(chat, "01-15 09:00", typed, home)
    chat.bridge.away = None
    assert "Ist das ein Geschenk" in then(chat, "01-15 09:01", typed, AGAIN.format("09:00"))


@pytest.mark.parametrize(
    ("word", "said", "crash"),
    [("erledigt", "Danke, „Kerzen“ ist erledigt", True), ("später", "schon verschoben, am", False)],
)
def test_23_a_receipt_sent_again_settles_no_other_reminder(
    chat: Chat, home: Path, monkeypatch: pytest.MonkeyPatch, word: str, said: str, crash: bool
) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10")
    if crash:
        crashes(chat, monkeypatch, "01-15 09:12", text(word))
        restart(chat, "01-15 09:13")
    else:
        fails(chat, "01-15 09:12", word, home)
        chat.bridge.away = None
    chat.go("01-15 09:14")
    assert chat.to(MIKA)[2:] == [LOOK.format("09:12")]
    assert said in chat.say("01-15 09:15", word)
    assert [about for about, _ in chat.rows(RECEIPTS)] == ["Kerzen"]
    assert "Laterne" in chat.say("01-15 09:16", word)  # the answer to that one has arrived: now the next one is meant


def test_23_several_answers_are_one_sentence_also_at_night_and_in_a_pause(chat: Chat, home: Path) -> None:
    chat.say("01-15 22:49", "Pause")
    fails(chat, "01-15 22:50", "Hilfe", home)
    chat.bridge.away = None
    fails(chat, "01-15 22:51", "zeig", home)
    chat.bridge.away = None
    minutes(chat, "01-15 22:52", "01-15 23:59")
    assert chat.to(MIKA)[1:] == [
        "Meine Antworten auf 2 Nachrichten von dir kamen nicht durch, die erste von 22:50. "
        "Schick sie bitte noch einmal."
    ]


@pytest.mark.parametrize(
    ("before", "typed", "is_safe", "crash"),
    [
        (None, "zeig", True, False),
        (None, "zeig", True, True),
        (None, SENTENCE, True, False),  # it has only led to a question, and that is dropped
        (None, "erledigt", False, False),  # sent again, it could meet a newer reminder
        (SENTENCE, "ja", False, False),
        (SENTENCE, "Hilfe", False, False),  # it has dropped the question
    ],
)
def test_23_only_what_has_surely_changed_nothing_is_asked_for_again(
    chat: Chat, home: Path, monkeypatch: pytest.MonkeyPatch, before: str | None, typed: str, is_safe: bool, crash: bool
) -> None:
    if before is not None:
        chat.say("01-15 08:59", before)
    if crash:  # nobody knows how far moss came
        crashes(chat, monkeypatch, "01-15 09:00", text(typed))
        restart(chat, "01-15 09:01")
    else:
        fails(chat, "01-15 09:00", typed, home)
        chat.bridge.away = None
    chat.go("01-15 09:03")
    assert chat.to(MIKA)[-1] == (AGAIN if is_safe and not crash else LOOK).format("09:00")


def test_23_a_yes_after_the_sentence_reaches_no_older_question(chat: Chat, home: Path) -> None:
    chat.say("01-15 09:01", SENTENCE)
    fails(chat, "01-15 09:02", "Hilfe", home, sent="01-15 09:00")
    chat.bridge.away = None
    chat.go("01-15 09:04")
    assert chat.to(MIKA)[1:] == [AGAIN.format("09:00")]
    chat.say("01-15 09:05", "ja")
    assert chat.rows(SAVED_ROWS) == []


def test_23_the_sentence_comes_before_the_next_question_and_not_after_it(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "02-01 12:00")
    chat.say("01-15 09:00", SENTENCE)
    fails(chat, "01-15 09:01", "ja", home)
    chat.bridge.away = None
    assert "vergessen?" in then(chat, "01-15 09:02", "Vergiss Laterne", LOOK.format("09:01"))
    chat.go("01-15 09:02")
    chat.say("01-15 09:03", "ja")
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")] and len(chat.to(MIKA)) == 4


@pytest.mark.parametrize("change", ["disabled", "swapped"])
def test_23_the_sentence_goes_to_whom_it_belongs_to_now(
    chat: Chat, home: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    for who in (MIKA, JONAS):
        chat.bridge.leaves = home / ".config" / "moss" / "signal" / "socket"
        with pytest.raises(BridgeError):
            chat.say("01-15 09:00" if who == MIKA else "01-15 08:59", "Hilfe", who)
        chat.bridge.away = None
    real, hung = chat.channel.send, []

    def send(msg: Any) -> None:
        if not hung:  # the operator changes it while this one hangs
            hung.append(1)
            if change == "disabled":
                auth.disable_member(chat.conn, J)
            else:
                auth.swap_members(chat.conn, M, J)
        real(msg)

    monkeypatch.setattr(chat.channel, "send", send)
    restart(chat, "01-15 09:05")
    chat.go("01-15 09:05")
    # after the swap parent 2 is reached where parent 1 was
    second = [] if change == "disabled" else [([MIKA], AGAIN.format("08:59"))]
    assert chat.bridge.sent == [([MIKA], AGAIN.format("09:00")), *second]


def test_23_a_disabled_parent_is_not_told(chat: Chat, home: Path) -> None:
    fails(chat, "01-15 09:00", "Hilfe", home)
    chat.bridge.away = None
    auth.disable_member(chat.conn, M)
    minutes(chat, "01-15 09:01", "01-15 09:10")
    assert chat.bridge.sent == []


def test_23_after_a_failed_answer_nothing_is_tried_for_two_minutes(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = tries(chat, monkeypatch)
    chat.bridge.unreachable = MIKA
    fails(chat, "01-15 09:00", "Hilfe")
    minutes(chat, "01-15 09:00", "01-15 09:03")
    assert [when for when, _ in seen] == ["09:00", "09:02"]


def test_23_the_first_greeting_comes_again(chat: Chat, home: Path) -> None:
    chat.conn.execute("DELETE FROM member_state")
    fails(chat, "01-15 09:00", "zeig", home)
    chat.bridge.away = None
    chat.go("01-15 09:03")
    assert chat.to(MIKA) == [AGAIN.format("09:00")]
    assert chat.get("01-15 09:04", text("zeig"))[0] == FIRST_CONTACT_TEXT.strip()
    assert FIRST_CONTACT_TEXT not in chat.say("01-15 09:05", "zeig")


@pytest.mark.parametrize(
    "gap",
    [
        0,
    ],
)
def test_23_a_receipt_stays_lost_also_if_the_next_answer_is_of_the_same_second(
    chat: Chat, monkeypatch: pytest.MonkeyPatch, gap: int
) -> None:
    chat.reminder(M, "Laterne", "01-15 08:50")
    chat.reminder(M, "Kerzen", "01-15 09:00")
    chat.go("01-15 08:50", "01-15 09:00")
    with monkeypatch.context() as broken:

        def hangs(msg: Any) -> None:
            chat.clock += timedelta(seconds=120)
            raise BridgeError("x")

        broken.setattr(chat.channel, "send", hangs)
        with pytest.raises(BridgeError):
            chat.say("01-15 09:05", "erledigt")
    received = text("Hilfe")
    received["envelope"]["serverReceivedTimestamp"] = int(at("01-15 09:06").timestamp() * 1000) + 7
    chat.clock += timedelta(seconds=gap)
    chat.bridge.script = [received]
    chat.respond(member(M), next(chat.channel.receive()))
    assert "„Kerzen“" in chat.say("01-15 09:09", "erledigt")
    assert [about for about, _ in chat.rows(RECEIPTS)] == ["Kerzen"]


def test_23_a_reply_with_a_receipt_sent_again_gets_the_same_receipt(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00")
    [quote] = chat.to(MIKA)
    chat.bridge.leaves = home / ".config" / "moss" / "signal" / "socket"
    with pytest.raises(BridgeError):
        chat.get("01-15 09:05", reply("erledigt", quote))
    chat.bridge.away = None
    chat.go("01-15 09:08")
    assert chat.get("01-15 09:09", reply("erledigt", quote)) == ["Danke, „Laterne“ ist erledigt."]
    assert chat.get("01-15 09:10", reply("erledigt", quote)) == [QUOTED_GONE_TEXT]


def test_23_a_later_sent_again_with_another_time_names_the_one_that_stands(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Kerzen", "01-15 09:30")
    chat.go("01-15 09:30")
    fails(chat, "01-15 09:31", "später 20 Minuten", home)
    chat.bridge.away = None
    chat.go("01-15 09:34")
    said = chat.say("01-15 09:35", "später 2 Stunden")
    assert "„Kerzen“ habe ich schon verschoben" in said and "09:51" in said
    assert len(chat.rows(SAVED_ROWS)) == 2


def test_23_an_error_inside_moss_is_told_too(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as broken:
        broken.setattr("moss.chat.respond", lambda *_, **__: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            chat.say("01-15 09:00", "Hilfe")
    chat.go("01-15 09:01")
    assert chat.to(MIKA) == [AGAIN.format("09:00")]


@pytest.mark.parametrize("due", ["09:30", None])
def test_after_a_failed_send_no_nudge_is_used_up(chat: Chat, home: Path, due: str | None) -> None:
    """Two open reminders and a gap at the moment of a nudge: `erledigt` means the one that was read last."""
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    if due is not None:
        chat.reminder(M, "Müll", f"01-15 {due}")
    chat.go("01-15 09:00", "01-15 09:10")
    off(chat, home)
    minutes(chat, "01-15 09:30", "01-15 09:31")
    assert chat.rows("SELECT count(*) FROM nudge") == [(0 if due else 1,)]  # it had its one try if nothing was due
    chat.bridge.away = None
    assert "„Kerzen“" in chat.say("01-15 09:31", "erledigt")
    minutes(chat, "01-15 09:32", "01-15 12:00")
    assert sum("Noch offen: Laterne" in said for said in chat.to(MIKA)) == (1 if due else 0)


def test_a_gap_costs_a_nudge_beside_a_due_reminder_nothing(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Müll", "01-15 09:30")
    chat.go("01-15 09:00")
    off(chat, home)
    chat.go("01-15 09:30")
    chat.bridge.away = None
    minutes(chat, "01-15 09:31", "01-15 12:00")
    assert sorted(said.split("\n")[0] for said in chat.to(MIKA)[1:]) == [
        "Erinnerung: Müll",
        "Noch offen: Laterne",
        "Noch offen: Müll",
    ]


def test_after_an_unclear_nudge_moss_asks_which_one_is_meant(chat: Chat) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:15")
    chat.go("01-15 09:00", "01-15 09:15")
    chat.bridge.unclear = MIKA
    chat.go("01-15 09:31")
    chat.bridge.unclear = None
    assert chat.to(MIKA)[2].startswith("Noch offen: Laterne")
    said = chat.say("01-15 09:32", "erledigt")
    assert "ob meine Erinnerung „Laterne“ schon bei dir war" in said and chat.rows(RECEIPTS) == []
    assert "Danke, „Laterne“ ist erledigt" in chat.say("01-15 09:33", "erledigt")


@pytest.mark.parametrize("older", [True, False])
def test_an_unclear_reminder_ticks_off_no_older_one(chat: Chat, older: bool) -> None:
    if older:
        chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00")
    chat.bridge.unclear = MIKA
    chat.go("01-15 09:10")
    chat.bridge.unclear = None
    assert "ob meine Erinnerung „Kerzen“ schon bei dir war" in chat.say("01-15 09:11", "erledigt")
    chat.go("01-15 09:12")
    assert "Danke, „Kerzen“ ist erledigt" in chat.say("01-15 09:13", "erledigt")
    minutes(chat, "01-15 09:14", "01-15 09:18")
    assert [about for about, _ in chat.rows(RECEIPTS)] == ["Kerzen"]
    assert sum("Erinnerung: Kerzen" in said for said in chat.to(MIKA)) == 1


def test_the_number_of_a_forgotten_unclear_reminder_means_no_new_one(chat: Chat) -> None:
    chat.bridge.unclear = MIKA
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:10")
    chat.bridge.unclear = None
    chat.conn.execute("DELETE FROM reminder")
    chat.reminder(M, "Laterne", "01-15 15:00")
    assert "Laterne" not in chat.say("01-15 09:11", "erledigt")
    chat.go("01-15 15:00")
    assert chat.to(MIKA)[-1] == "Erinnerung: Laterne"


def test_an_unclear_reminder_after_a_lost_receipt_is_asked_about(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Kerzen", "01-15 09:00")
    chat.reminder(M, "Müll", "01-15 09:10")
    chat.go("01-15 09:00")
    fails(chat, "01-15 09:05", "erledigt", home)
    chat.bridge.away = None
    chat.go("01-15 09:07")
    chat.bridge.unclear = MIKA
    chat.go("01-15 09:10")
    chat.bridge.unclear = None
    assert "ob meine Erinnerung „Müll“ schon bei dir war" in chat.say("01-15 09:11", "erledigt")


@pytest.mark.parametrize("word", ["später 20 Minuten"])
def test_a_reply_to_an_unclear_reminder_settles_it(chat: Chat, word: str) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00")
    chat.bridge.unclear = MIKA
    chat.go("01-15 09:10")
    chat.bridge.unclear = None
    assert "„Kerzen“" in chat.get("01-15 09:11", reply(word, "Erinnerung: Kerzen"))[0]
    minutes(chat, "01-15 09:11", "01-15 09:18")
    assert [about for about, _ in chat.rows(RECEIPTS)] == ["Kerzen"]
    assert sum("Erinnerung: Kerzen" in said for said in chat.to(MIKA)) == 1


def test_a_nudge_that_did_not_get_out_is_not_what_a_receipt_means(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10")
    off(chat, home)
    chat.go("01-15 09:31")
    chat.bridge.away = None
    assert "„Kerzen“" in chat.say("01-15 09:32", "erledigt")
    minutes(chat, "01-15 09:33", "01-15 12:00")
    assert len(chat.to(MIKA)) == 3  # it had its one try


# ---- rows 24 and 25: a crash, and the same message twice ---------------------------------------------------------


def crashes(chat: Chat, monkeypatch: pytest.MonkeyPatch, when: str, received: dict[str, Any]) -> None:
    """moss is gone after it has done what this message says, and before the answer is out."""

    def gone(msg: Any) -> None:
        raise Crash

    with monkeypatch.context() as broken:
        broken.setattr(chat.channel, "send", gone)
        with pytest.raises(Crash):
            chat.get(when, received)


def again(chat: Chat, when: str, received: dict[str, Any]) -> None:
    """The bridge hands out the very same message once more: moss does nothing with it."""
    chat.clock = at(when)
    chat.bridge.script = [received]
    before = len(chat.bridge.sent)
    msg = next(chat.channel.receive())
    assert msg.sender.id == MIKA
    chat.respond(member(M), msg)
    assert len(chat.bridge.sent) == before


def member(number: int) -> Any:
    from moss.auth import Member

    return Member(number, "parent")


def test_24_after_a_crash_a_message_is_not_carried_out_again(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    chat.say("01-15 09:00", SENTENCE)
    yes = text("ja")
    crashes(chat, monkeypatch, "01-15 09:01", yes)
    restart(chat, "01-15 09:02")
    chat.go("01-15 09:02")
    again(chat, "01-15 09:02", yes)
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")]
    minutes(chat, "01-15 09:03", "01-15 10:00")
    assert chat.to(MIKA)[1:] == [LOOK.format("09:01")]


def test_24_what_was_asked_or_shown_before_the_crash_was_not_read(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    number = proposed(chat)
    crashes(chat, monkeypatch, "01-15 09:00", text(f"zeig {number}"))
    restart(chat, "01-15 09:01")
    assert "kennst du noch nicht ganz" in then(chat, "01-15 09:02", f"ja {number}", LOOK.format("09:00"))
    crashes(chat, monkeypatch, "01-15 09:03", text(SENTENCE))
    restart(chat, "01-15 09:04")
    then(chat, "01-15 09:05", "ja", LOOK.format("09:03"))
    assert chat.rows(SAVED_ROWS) == [] and status(chat, number) == "proposed"


def test_24_the_store_knows_only_the_times_of_a_message(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    crashes(chat, monkeypatch, "01-15 09:00", text("Quastenflosser"))
    found = dict(chat.rows("SELECT key, value FROM app_meta WHERE key GLOB 'last-*' OR key GLOB 'owed-*'"))
    begun = int(at("01-15 09:00").timestamp())
    assert found == {"last-1": f"{begun * 1000 + chat.stamp}", "owed-1": f"{begun}-{begun}-1-1"}


def test_24_a_time_that_does_not_exist_is_not_stored(chat: Chat) -> None:
    received = text("Hilfe")
    chat.bridge.script = [received]
    msg = replace(next(chat.channel.receive()), sent_at=10**14)
    with pytest.raises((ValueError, OverflowError, OSError)):
        chat.respond(member(M), msg)
    assert chat.rows("SELECT key FROM app_meta WHERE key GLOB 'last-*' OR key GLOB 'owed-*'") == []


def test_25_the_same_message_twice_has_one_effect_and_one_answer(chat: Chat) -> None:
    chat.say("01-15 09:00", SENTENCE)
    yes = text("ja")
    assert SAVED in chat.get("01-15 09:01", yes)[0]
    again(chat, "01-15 09:01", yes)
    restart(chat, "01-15 09:02")
    again(chat, "01-15 09:02", yes)
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")]
    chat.go("01-15 09:03")
    assert len(chat.to(MIKA)) == 2


def test_25_the_same_words_a_second_time_are_a_new_message(chat: Chat) -> None:
    assert chat.say("01-15 09:00", "Hilfe") == chat.say("01-15 09:00", "Hilfe")


# ---- a whole day -------------------------------------------------------------------------------------------------


def test_a_day_on_which_the_bridge_goes_and_comes_back(chat: Chat, home: Path) -> None:
    gaps = (("06:40", "07:10"), ("09:29", "11:40"), ("15:00", "15:03"), ("17:58", "18:30"), ("20:00", "20:01"))
    due = ("07:00", "09:30", "12:00", "15:01", "19:00", "20:00")
    for number, name in ((M, "Mika"), (J, "Jonas")):
        for when in due:
            chat.reminder(number, f"{name} {when}", f"02-07 {when}")
    chat.clock = at("02-07 06:30")
    while chat.clock <= at("02-07 22:00"):
        now = f"{chat.clock:%H:%M}"
        off(chat, home)
        if not any(first <= now < last for first, last in gaps):
            chat.bridge.away = None
        chat.tick()
        if now == "09:28":  # the bridge goes away between a message and its answer
            fails(chat, "02-07 09:28", SENTENCE, home)
        elif now == "12:30":
            assert "“ erinnern?" in chat.say("02-07 12:30", SENTENCE)
            assert SAVED in chat.say("02-07 12:30", "ja", sent="02-07 12:31")
        chat.clock = at(f"02-07 {now}") + timedelta(minutes=1)
    for who, name in ((MIKA, "Mika"), (JONAS, "Jonas")):
        got = chat.to(who)
        for when in due:  # each reminder once, and to the right one
            [said] = [m for m in got if m.startswith("Erinnerung") and m.endswith(f"{name} {when}")]
            assert ("verspätet" in said) is (when in ("07:00", "09:30"))
        assert len([m for m in got if m.startswith("Eure Woche")]) == 1
        assert len([m for m in got if m == AGAIN.format("09:28")]) == (who == MIKA)
        assert not any(("Jonas" if name == "Mika" else "Mika") in m for m in got)
    assert chat.rows("SELECT count(*) FROM reminder WHERE done_at IS NULL AND due_at < 1801980000") == [(0,)]


# ---- the reply to one certain message ----------------------------------------------------------------------------


def reply(typed: str, quote: Any) -> dict[str, Any]:
    quoted = {"id": 1800000000300, "author": MIKA, "authorNumber": None, "authorUuid": MIKA, "text": quote}
    return item(dataMessage=data(typed, quote={**quoted, "attachments": []}))


@pytest.mark.parametrize(("word", "place", "about"), [("erledigt", 0, "Laterne"), ("später 20 Minuten", 2, "Laterne")])
def test_a_reply_to_a_reminder_settles_that_one(chat: Chat, word: str, place: int, about: str) -> None:
    chat.reminder(M, "Laterne", "01-15 08:50")  # late
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10", "01-15 09:35")  # the last one is the nudge of the first
    quote = chat.to(MIKA)[place]
    chat.say("01-15 09:36", SENTENCE)
    [said] = chat.get("01-15 09:37", reply(word, quote))
    assert f"„{about}“" in said and said.endswith("Meine Frage ist noch offen.")
    assert [text for text, _ in chat.rows(RECEIPTS)] == [about]
    assert chat.get("01-15 09:38", reply(word, quote)) == [QUOTED_GONE_TEXT]
    assert len(chat.rows(RECEIPTS)) == 1
    assert SAVED in chat.say("01-15 09:39", "ja")


@pytest.mark.parametrize("quote", ["Guten Morgen", ["Erinnerung: Laterne"]])
def test_a_reply_to_something_else_counts_like_no_reply(chat: Chat, quote: Any) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00")
    assert "Danke, „Laterne“ ist erledigt" in chat.get("01-15 09:01", reply("erledigt", quote))[0]


def two_steps(chat: Chat) -> tuple[int, int]:
    """One step for today and one for next month. Their numbers."""
    today, later = step("Ort buchen", due_on=d("01-15")), step("Kuchen backen", due_on=d("02-19"))
    number = add(chat.conn, plan("Fest", target_on=d("02-20"), steps=(today, later)), by=M)
    set_status(chat.conn, number, "active", by=M)
    first, second = memory.entry(chat.conn, M, number).content.steps  # type: ignore[union-attr]
    return first.id, second.id


def is_done(chat: Chat, *numbers: int) -> list[bool]:
    return [memory.find_step(chat.conn, M, n)[-1].status == "done" for n in numbers]  # type: ignore[index]


@pytest.mark.parametrize(
    ("line", "counts"),
    [
        ("{0} „Ort buchen“ („Fest“), bis Fr 15.01., macht noch niemand", True),  # as moss wrote until W12
        ("• Ort buchen, Fest, bis Fr 15.01. ({0})", True),
        ("• 09:30 „Zahnarzt ({0})“", False),  # what somebody else has written is no number of moss
        ("Fr 15.01.: 09:{0:02} „Zahnarzt“", False),  # and the minutes are none
        ("• 09:30 „Zahnarzt ({0})", False),  # nor if the quote ends inside the title
        ("Eure Woche\n\n• Ort buchen, Fest, bis Fr 15.01. ({0})\n\nHeute", False),  # the rest may be cut away
        ("Das ist jetzt dran\n• Ort buchen, Fest ({0})\n• Kuchen ba…", False),
    ],
)
def test_a_reply_to_one_line_settles_its_step_in_the_old_form_and_in_the_new(
    chat: Chat, line: str, counts: bool
) -> None:
    now, later = two_steps(chat)
    chat.get("01-15 09:00", reply("erledigt", line.format(now)))
    assert is_done(chat, now, later) == [counts, False]


@pytest.mark.parametrize("word", ["ok", "👍"])
def test_an_ok_to_a_quote_settles_only_what_moss_has_spoken_of(chat: Chat, word: str) -> None:
    now, later = two_steps(chat)
    chat.go("01-15 18:00")
    [evening] = [said for said in chat.to(MIKA) if "Heute noch offen" in said]
    for quote in (evening, f"• Ort buchen, Fest, bis Fr 15.01. ({now})"):  # both only say that it is open
        chat.get("01-15 18:05", reply(word, quote))
        assert is_done(chat, now, later) == [False, False], quote
    chat.get("01-15 18:06", reply(word, f"Ist „Ort buchen“ ({now}) erledigt?"))
    assert is_done(chat, now, later) == [True, False]


def test_who_takes_it_is_answered_with_a_bare_word(chat: Chat) -> None:
    """Only after that very question: quoted, or the last message of moss."""
    now, later = two_steps(chat)
    third, _ = two_steps(chat)

    def owners() -> list[str]:
        return [memory.find_step(chat.conn, M, n)[-1].owner for n in (now, later, third)]  # type: ignore[index]

    chat.get("01-15 06:30", text("ich"))
    chat.go("01-15 06:45")
    morning = chat.to(MIKA)[-1]
    assert f"• Wer übernimmt {now} und {third}? Zum Beispiel: ich {now} oder der andere {third}" in morning
    noted = receipt._texts[M][-1]
    assert noted.asks_who and "Ort buchen" not in noted.asks_who  # the question, and no title of the message
    assert "übernimmt" not in repr(noted)
    [asked] = chat.get("01-15 06:57", text("ich"))
    assert asked.startswith("Da sind noch 2 frei. Welche meinst du: ") and owners() == ["open"] * 3
    chat.get("01-15 06:58", text("beide"))  # both steps for the one who was named, not both parents
    assert owners() == ["member", "open", "member"]
    chat.get("01-15 06:59", text("zurück"))
    assert owners() == ["open"] * 3
    chat.get("01-15 07:01", reply(f"{now} ich, {later} beide", morning))  # the second one was not asked for
    assert owners() == ["open"] * 3
    chat.get("01-15 07:02", reply(f"{now} ich, {third} beide", morning))
    assert owners() == ["member", "open", "both"]
    chat.get("01-15 07:03", text("zurück"))
    assert owners() == ["open"] * 3
    [said] = chat.get("01-15 07:03", reply("ich", f"{morning}\n\nWer kommt mit?"))  # it may mean the other question
    assert "Da sind noch" not in said and owners() == ["open"] * 3
    chat.get("01-15 07:04", text("alle ich"))  # null control: `zurück` was answered last
    assert owners() == ["open"] * 3
    chat.get("01-15 07:05", reply("alle ich", morning))
    assert owners() == ["member", "open", "member"]
    [said] = chat.get("01-15 07:06", reply("beide", morning))
    assert "nichts mehr frei" in said and owners() == ["member", "open", "member"]


@pytest.mark.parametrize("is_between", [True, False])
def test_the_question_which_steps_is_taken_up_and_replaces_an_older_question(chat: Chat, is_between: bool) -> None:
    two_steps(chat), two_steps(chat)
    chat.go("01-15 06:45")
    morning = chat.to(MIKA)[-1]
    chat.get("01-15 07:00", text("Protokoll an"))
    chat.get("01-15 07:01", text(SENTENCE))
    if is_between:
        [said] = chat.get("01-15 07:02", reply("ich", morning))
        assert said.startswith("Das war kein ja und kein nein, darum ist nichts gespeichert.\nDa sind noch 2 frei.")
        [noted] = chat.get("01-15 07:03", text("Protokoll"))
        assert "verstanden, nachgefragt\n• Nachricht: „ich“" in noted and "überschnitten" not in noted
    chat.get("01-15 07:04", text("ja"))
    assert len(chat.rows("SELECT id FROM reminder")) == (0 if is_between else 1)


def test_a_reply_to_the_whole_morning_asks_and_names_no_number_of_a_title(chat: Chat) -> None:
    now, later = two_steps(chat)
    chat.conn.execute("INSERT INTO calendar VALUES (1, 'familie', NULL, ?, NULL, NULL)", (int(chat.clock.timestamp()),))
    titles = (f"Zahnarzt ({later})", f"• Kuchen backen ({later})", f"Zum Beispiel: erledigt {later}", "**Heute dran**")
    for title in titles:
        chat.conn.execute("INSERT INTO appointment (calendar_id, day, title) VALUES (1, '2027-01-15', ?)", (title,))
    chat.go("01-15 06:45")
    morning = chat.to(MIKA)[-1]
    assert all(f"• „{title}“" in morning.splitlines() for title in titles)
    [asked] = chat.get("01-15 09:00", reply("erledigt", morning))
    assert asked.startswith(f"Ist „Ort buchen“ ({now}) erledigt?") and is_done(chat, now, later) == [False, False]


def test_a_reply_never_settles_a_reminder_its_writer_cannot_have_seen(chat: Chat) -> None:
    chat.reminder(M, "Tabletten", "01-15 08:00")
    chat.reminder(M, "Tabletten", "01-15 12:00")
    chat.go("01-15 08:00", "01-15 12:00")
    first = chat.to(MIKA)[0]
    assert "Tabletten" in chat.get("01-15 12:01", reply("erledigt", first), sent="01-15 11:59")[0]
    assert chat.rows("SELECT reminder_id FROM receipt") == [(1,)]


def test_a_reply_that_fits_two_open_reminders_is_asked_about(chat: Chat) -> None:
    chat.reminder(M, "Tabletten", "01-15 08:00")
    chat.reminder(M, "Tabletten", "01-15 08:10")
    chat.go("01-15 08:00", "01-15 08:10")
    assert chat.get("01-15 08:12", reply("erledigt", chat.to(MIKA)[0])) == [QUOTED_SEVERAL_TEXT]
    assert chat.rows(RECEIPTS) == []


# ---- what the adapter says about a failed send -------------------------------------------------------------------


@pytest.mark.parametrize(("code", "surely"), [(-1, False), (-4, True), (-5, True), (-32602, True)])
def test_only_some_errors_say_that_nothing_was_sent(chat: Chat, code: int, surely: bool) -> None:
    chat.bridge.refuse = {"code": code, "message": "geheim", "data": None}
    with pytest.raises(BridgeError) as info:
        chat.say("01-15 09:00", "Hilfe")
    assert isinstance(info.value, NotSent) is surely


# ---- one moss for each database (E1 and E2 are in test_smoke) -----------------------------------------------------


def test_the_lock_file_is_closed_to_others_and_no_link(tmp_path: Path) -> None:
    path = Path(enrolled(tmp_path))
    lock = path.with_name("m.db.lock")
    lock.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(StoreError), only_moss(path):
        pass
    assert not (tmp_path / "elsewhere").exists()
    lock.unlink()
    with only_moss(path):
        assert lock.stat().st_mode & 0o777 == 0o600 and lock.read_bytes() == b""


def test_the_lock_is_not_made_in_a_folder_that_others_can_open(tmp_path: Path) -> None:
    path = Path(enrolled(tmp_path))
    path.parent.chmod(0o755)
    with pytest.raises(StoreError), only_moss(path):
        pass
    assert not path.with_name("m.db.lock").exists()


def test_swap_and_moss_keep_each_other_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = Path(enrolled(tmp_path))
    new = path.with_name("neu.db")
    backup._write_new(new, backup.image_of(path), backup._move)
    with only_moss(path), pytest.raises(backup.BackupError, match="moss läuft noch"):  # before it opens the database
        backup.swap(new, path, at("01-15 09:00"))
    real, seen = backup._move, []

    def move(old: Path, place: Path) -> None:
        with pytest.raises(InUse if path.exists() else StoreError), only_moss(path):  # it is there, or it is missing
            pass
        seen.append(old.name)
        real(old, place)

    monkeypatch.setattr(backup, "_move", move)
    backup.swap(new, path, at("01-15 09:00"))
    assert seen[0] == "m.db" and seen[-1] == "neu.db"
    open_store(path, create=False).close()


def test_the_wait_of_a_parent_is_not_for_ever_if_the_clock_was_wrong(chat: Chat, home: Path) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    off(chat, home)
    chat.go("01-16 09:00")
    chat.bridge.away = None
    chat.go("01-15 09:01")
    assert chat.to(MIKA) == ["Erinnerung: Laterne"] and max(notify.WAITS) == 3600
    assert isinstance(chat.bridge, Bridge) and memory.marker(chat.conn, "owed-1") is None
