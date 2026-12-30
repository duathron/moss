"""Part V12, task A2: moss in the chat over Signal (plan rows 12 to 19), over the counterpart of `signal_world`.

2027: 15 January is a Friday, 7 and 14 February are Sundays. Both parents are invented.
"""

import sqlite3
import sys
import threading
from collections.abc import Iterator
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from memory_world import plan
from signal_world import JONAS, MIKA, STRANGER, Bridge, Done, attachment, data, item, text
from test_agenda import at, d, idea
from test_signal import home as home  # a fixture
from test_signal import listen
from test_smoke import enrolled, run_admin, run_moss

from moss import __main__ as entry
from moss import memory, scheduler
from moss.auth import add_member, member_for
from moss.channels import signal
from moss.channels.signal import SignalChannel
from moss.cli_text import BEFORE_ALARM_TEXT, BEFORE_QUESTION_TEXT, NOTHING_OPEN_TEXT
from moss.store import open_store

M, J = 1, 2
SENTENCE = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
SAVED = ": „den Zahnarzt“."


class Chat:
    """What `main` connects, one step at a time and with a clock of its own."""

    def __init__(self, path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.conn = open_store(path)
        add_member(self.conn, "signal", MIKA, "parent")
        add_member(self.conn, "signal", JONAS, "parent")
        self.conn.execute("INSERT INTO member_state (member_id, greeted_at) VALUES (1, 0), (2, 0)")
        self.clock = at("01-15 09:00")
        monkeypatch.setattr(entry, "wall_clock", lambda: self.clock)
        self.stamp = 0
        self.bridge = Bridge()
        self.channel = SignalChannel(self.bridge.connect, print, sleep=self.bridge.sleep)
        self.tick, self.respond = entry.connect(self.conn, self.channel, None, "signal", None)

    def get(self, when: str, received: dict[str, Any], sent: str | None = None) -> list[str]:
        """moss gets this at `when`; Signal had it at `sent`. What the sender reads, and nobody else reads anything."""
        self.clock = at(when)
        self.stamp = (self.stamp + 1) % 1000  # no two messages have the same one, also not in the same minute
        received["envelope"]["serverReceivedTimestamp"] = int(at(sent or when).timestamp() * 1000) + self.stamp
        self.bridge.script = [received]
        before = len(self.bridge.sent)
        msg = next(self.channel.receive())
        member = member_for(self.conn, msg.sender)
        assert member is not None
        for reply in self.respond(member, msg):
            self.channel.send(reply)
        answers = self.bridge.sent[before:]
        assert all(to == [received["envelope"]["sourceUuid"]] for to, _ in answers)
        return [answer for _, answer in answers]

    def say(self, when: str, typed: str, who: str = MIKA, sent: str | None = None) -> str:
        [answer] = self.get(when, text(typed, who), sent)
        return answer

    def go(self, *times: str) -> None:
        for when in times:
            self.clock = at(when)
            self.tick()

    def to(self, who: str) -> list[str]:
        return [message for to, message in self.bridge.sent if to == [who]]

    def reminder(self, member: int, about: str, due: str) -> None:
        scheduler.add_reminder(self.conn, member, about, at(due))

    def rows(self, sql: str) -> list[Any]:
        return self.conn.execute(sql).fetchall()


@pytest.fixture
def chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Chat]:
    folder = tmp_path / "d"
    folder.mkdir(mode=0o700)
    made = Chat(folder / "m.db", monkeypatch)
    yield made
    made.conn.close()


SAVED_ROWS = "SELECT member_id, text FROM reminder"
RECEIPTS = "SELECT r.text, x.kind FROM receipt x JOIN reminder r ON r.id = x.reminder_id ORDER BY x.at, r.id"


# ---- row 12: each parent in the own chat -------------------------------------------------------------------------


def private_plan(chat: Chat, member: int, title: str) -> int:
    now = int(at("02-01 12:00").timestamp())
    number = memory.propose(chat.conn, idea(title, "02-20"), created_by=member, private=True, health=False, now=now)
    assert number is not None
    return number


def test_12_what_is_private_and_every_message_of_moss_goes_only_to_its_parent(chat: Chat) -> None:
    ring, watch = private_plan(chat, J, "Ohrring"), private_plan(chat, M, "Armbanduhr")
    chat.reminder(J, "Quittung verstecken", "02-07 12:00")
    chat.reminder(M, "Schleife kaufen", "02-07 12:00")
    chat.go("02-07 12:00", "02-07 12:31", "02-07 18:00", "02-07 18:01")
    for who, own, other in (
        (JONAS, ("Ohrring", "Quittung"), ("Armbanduhr", "Schleife")),
        (MIKA, ("Armbanduhr", "Schleife"), ("Ohrring", "Quittung")),
    ):
        got = chat.to(who)
        # the reminder, its nudge, the briefing of the week with the title of the proposal
        assert [m.split()[0] for m in got] == ["Erinnerung:", "Noch", "Eure"]
        assert all(any(word in m for m in got) for word in own)
        assert not any(word in m for m in got for word in other)
    assert all(len(to) == 1 for to, _ in chat.bridge.sent)
    assert "kennst du noch nicht ganz" in chat.say("02-07 18:04", f"ja {ring}", JONAS)
    assert "Gut, „Ohrring“ ist eingeplant." in chat.say("02-07 18:05", f"ja {ring}", JONAS)
    assert "Ohrring" not in chat.say("02-07 18:06", f"zeig {ring}", MIKA)
    assert "Ohrring" not in chat.say("02-07 18:07", f"ja {ring}", MIKA)
    assert "Armbanduhr" not in chat.say("02-07 18:08", f"zeig {watch}", JONAS)
    todays = len(chat.to(MIKA))
    chat.go("02-08 06:45", "02-08 18:00")
    assert not any("Ohrring" in m for m in chat.to(MIKA)[todays:])


def test_12_a_yes_answers_only_the_question_of_this_parent(chat: Chat) -> None:
    chat.say("01-15 09:00", SENTENCE, JONAS)
    assert SAVED not in chat.say("01-15 09:01", "ja", MIKA)
    assert chat.rows(SAVED_ROWS) == []
    assert SAVED in chat.say("01-15 09:02", "ja", JONAS)
    assert chat.rows(SAVED_ROWS) == [(J, "den Zahnarzt")]


def test_12_an_error_with_one_parent_does_not_stop_the_other(chat: Chat) -> None:
    chat.bridge.unreachable = MIKA
    for member in (M, J):
        chat.reminder(member, "Laterne abgeben", "02-07 12:00")
    chat.go("02-07 12:00", "02-07 18:00")
    assert [m.split()[0] for m in chat.to(JONAS)] == ["Erinnerung:", "Noch", "Eure"]
    assert chat.to(MIKA) == []


# ---- rows 13 and 14: one parent, one channel ---------------------------------------------------------------------


def test_13_and_14_after_the_move_all_is_there_and_the_terminal_does_not_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = enrolled(tmp_path)
    conn = open_store(Path(path))
    number = memory.propose(
        conn, plan("Ohrring", target_on=d("02-20")), created_by=1, private=True, health=False, now=0
    )
    memory.set_marker(conn, f"shown-1-{number}", "2027-01-15")
    conn.close()
    run_admin(["--db", path, "add-reminder", "--member", "1", "--at", "2027-01-15T10:00:00+01:00"], b"Laterne\n")
    assert run_moss(["--channel", "cli", "--db", path]).returncode == 0
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0

    done = run_moss(["--channel", "cli", "--db", path], b"Hilfe\n")
    assert (done.returncode, done.stdout, done.stderr.decode()) == (3, b"", f"{entry.ON_SIGNAL}\n")

    conn = open_store(Path(path))
    found = memory.entry(conn, 1, number or 0)
    assert found is not None and found.private and found.created_by == 1
    assert conn.execute("SELECT member_id, text FROM reminder").fetchall() == [(1, "Laterne")]
    assert [m.id for m in [member_for(conn, signal.Sender("signal", MIKA))] if m] == [1]
    conn.close()


def test_14_signal_does_not_start_without_a_parent_there(tmp_path: Path) -> None:
    done = run_moss(["--channel", "signal", "--db", enrolled(tmp_path)])
    assert (done.returncode, done.stdout, done.stderr.decode()) == (3, b"", f"{entry.NOT_ON_SIGNAL}\n")


# ---- row 15: a parent this channel does not reach ----------------------------------------------------------------


def test_15_a_proposal_does_not_wait_for_a_parent_who_cannot_be_asked(chat: Chat) -> None:
    chat.conn.execute("UPDATE member SET channel = 'cli', address = 'local' WHERE id = 2")
    now = int(at("02-01 12:00").timestamp())
    number = memory.propose(chat.conn, idea("Zoo", "04-20"), created_by=None, private=False, health=False, now=now)
    chat.go("02-07 18:00", "02-07 18:01", "02-14 18:00", "02-14 18:01")
    found = memory.entry(chat.conn, M, number or 0)
    assert found is not None and found.asked_again_at == int(at("02-14 18:00").timestamp())
    assert not memory.is_open(found, int(at("02-21 18:01").timestamp()))
    assert {to for [to], _ in chat.bridge.sent} == {MIKA}


def test_15_no_outlook_is_begun_for_a_week_that_reaches_nobody_here(chat: Chat) -> None:
    chat.go("02-07 18:00")
    chat.conn.execute("UPDATE member SET channel = 'cli', address = 'local' WHERE id = 2")
    memory.set_marker(chat.conn, "weekly-2", "2027-01-31")  # only the parent at the terminal is still due
    chat.go("02-08 17:00")
    assert memory.marker(chat.conn, "outlook") is None


# ---- rows 16 and 17: late ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("sent", "above"), [("08:55", ""), ("08:54", "Zu deiner Nachricht von 08:54:\n")])
def test_16_a_late_answer_names_the_time_of_the_server(chat: Chat, sent: str, above: str) -> None:
    got = text(SENTENCE)
    phone = int(at("01-14 07:00").timestamp() * 1000)  # its clock is wrong
    got["envelope"]["timestamp"] = got["envelope"]["dataMessage"]["timestamp"] = phone
    [answer] = chat.get("01-15 09:00", got, f"01-15 {sent}")
    assert answer.startswith(above) and ("Zu deiner Nachricht" in answer) is bool(above)
    assert "Ich erinnere dich am Sa, 16.01.2027 um 15:00" in answer
    assert SAVED in chat.say("01-15 09:01", "ja")


def test_16_both_parts_of_an_answer_name_the_time(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    def two_parts(conn: object, member: int, msg: signal.Inbound, *_: object, send_now: Any, **__: object) -> list[Any]:
        send_now("Moment.")
        return [signal.Outbound(msg.sender, "Fertig.")]

    monkeypatch.setattr(entry.chat, "respond", two_parts)
    above = "Zu deiner Nachricht von 08:40:\n"
    assert chat.get("01-15 09:00", text("Hallo"), "01-15 08:40") == [f"{above}Moment.", f"{above}Fertig."]


@pytest.mark.parametrize(
    ("sent", "when"),
    [
        ("01-14 23:59", "von gestern, 23:59"),
        ("01-12 08:05", "vom 12.01., 08:05"),
    ],
)
def test_17_a_message_of_another_day_is_only_reported(chat: Chat, sent: str, when: str) -> None:
    said = f"Deine Nachricht {when} kam erst jetzt an. Gilt sie noch, schick sie bitte neu."
    chat.say("01-15 00:00", SENTENCE)
    assert chat.say("01-15 00:01", "Erinnere mich morgen um 9 Uhr an die Laterne", sent=sent) == said
    is_near = sent == "01-14 23:59"  # a bare yes of the last five minutes; it came before the question
    assert chat.say("01-15 00:01", "ja", sent=sent) == (BEFORE_QUESTION_TEXT if is_near else said)
    assert chat.say("01-15 00:01", "Pause", sent=sent) == said
    assert chat.rows(SAVED_ROWS) == [] and len(chat.rows("SELECT * FROM pending")) == 1
    assert SAVED in chat.say("01-15 00:02", "ja")  # the question stayed open
    assert chat.rows("SELECT paused_at FROM member_state WHERE member_id = 1") == [(None,)]


def test_17_what_moss_cannot_read_keeps_its_sentence_and_the_open_question(chat: Chat) -> None:
    photo = item(dataMessage=data("ja", attachments=[attachment("image/jpeg", 9)]))
    chat.say("01-15 09:00", SENTENCE)
    assert chat.get("01-15 09:01", photo) == [signal.ONLY_TEXT]
    assert chat.get("01-15 09:01", photo, "01-14 20:00") == [
        f"Zu deiner Nachricht von gestern, 20:00:\n{signal.ONLY_TEXT}"
    ]
    assert SAVED in chat.say("01-15 09:02", "ja")


def test_an_unreadable_message_does_not_ask_for_a_second_one_at_once() -> None:
    """The bridge asks the phone for it again by itself: two would be two reminders."""
    assert "von selbst" in signal.UNREADABLE and "Kommt in fünf Minuten nichts" in signal.UNREADABLE
    assert "Schick" not in signal.UNREADABLE


# ---- rows 18 and 19: an answer from before the question ----------------------------------------------------------


@pytest.mark.parametrize(
    ("word", "sent"),
    [("ja", "09:01"), ("nein", "09:00")],  # 09:01 is the second of the question itself
)
def test_18_a_yes_from_before_the_question_does_nothing(chat: Chat, word: str, sent: str) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert chat.say("01-15 09:02", word, sent=f"01-15 {sent}") == BEFORE_QUESTION_TEXT
    assert chat.rows(SAVED_ROWS) == []
    assert SAVED in chat.say("01-15 09:03", "ja")


def test_18_it_holds_for_the_short_question_too(chat: Chat) -> None:
    chat.reminder(M, "Laterne", "02-01 12:00")
    assert "vergessen?" in chat.say("01-15 09:01", "Vergiss Laterne")
    assert chat.say("01-15 09:02", "ja", sent="01-15 09:00") == BEFORE_QUESTION_TEXT
    assert len(chat.rows(SAVED_ROWS)) == 1
    chat.say("01-15 09:03", "ja")
    assert chat.rows(SAVED_ROWS) == []


def test_19_a_yes_after_the_question_saves(chat: Chat) -> None:
    chat.say("01-15 09:01", SENTENCE)
    assert SAVED in chat.say("01-15 09:04", "ja", sent="01-15 09:02")
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")]


@pytest.mark.parametrize("word", ["erledigt", "ok", "später 20 Minuten"])
def test_18_a_receipt_from_the_second_of_the_newest_reminder_does_nothing(chat: Chat, word: str) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.reminder(M, "Kerzen", "01-15 09:10")
    chat.go("01-15 09:00", "01-15 09:10")
    assert chat.say("01-15 09:11", word, sent="01-15 09:10") == BEFORE_ALARM_TEXT.format(text="„Kerzen“")
    assert chat.rows(RECEIPTS) == []
    assert chat.say("01-15 09:12", "erledigt").startswith("Danke, „Kerzen“ ist erledigt.")
    assert chat.say("01-15 09:13", "erledigt") == "Ist „Laterne“ erledigt?"
    assert chat.say("01-15 09:14", "ja").startswith("Danke, „Laterne“ ist erledigt.")
    assert chat.say("01-15 09:15", "erledigt") == NOTHING_OPEN_TEXT


def test_18_a_receipt_from_before_the_only_reminder_does_nothing(chat: Chat) -> None:
    chat.reminder(M, "Laterne", "01-15 09:10")
    chat.go("01-15 09:10")
    assert chat.say("01-15 09:11", "erledigt", sent="01-15 09:08") == BEFORE_ALARM_TEXT.format(text="„Laterne“")


def test_19_a_receipt_that_crosses_the_nudge_of_the_same_reminder_counts(chat: Chat) -> None:
    """The network was away: the nudge goes out first, then the answer to the reminder comes in."""
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00", "01-15 09:40")
    assert "Noch offen: Laterne" in chat.to(MIKA)[-1]
    late = "Zu deiner Nachricht von 09:20:\nDanke, „Laterne“ ist erledigt."
    assert chat.say("01-15 09:41", "erledigt", sent="01-15 09:20").startswith(late)


# ---- the start ---------------------------------------------------------------------------------------------------


def test_signal_with_claude_gets_the_engine_like_the_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path, bridge, engine, seen = enrolled(tmp_path), Bridge(text("Hallo"), text("Hallo", STRANGER)), object(), []
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--llm", "claude", "--db", path])
    monkeypatch.setattr(entry, "wall_clock", lambda: datetime.fromtimestamp(1_800_000_000, scheduler.TZ))
    monkeypatch.setattr(entry, "open_bridge", lambda path: bridge.connect())
    monkeypatch.setattr(entry, "SignalChannel", partial(SignalChannel, sleep=bridge.sleep))
    monkeypatch.setattr(entry.access, "open_engine", lambda *_: engine)
    monkeypatch.setattr(entry, "ahead", lambda given: seen.append(given))
    monkeypatch.setattr(entry.chat, "respond", lambda *_, engine, **__: seen.append(engine) or [])
    with pytest.raises(Done):
        entry.main()
    assert seen == [engine, engine]
    assert capsys.readouterr().err.startswith(f"{entry.RUNNING}\n")


def test_ctrl_c_ends_the_chat_without_a_traceback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(*_: object, **__: object) -> int:
        raise KeyboardInterrupt

    path = enrolled(tmp_path)
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--db", path])
    monkeypatch.setattr(entry, "open_bridge", lambda path: Bridge().connect())
    monkeypatch.setattr(entry, "run", stop)
    assert entry.main() == 0


def test_the_real_start_a_reminder_from_the_sentence_to_the_receipt(home: Path, tmp_path: Path) -> None:
    """moss in its own process over a real socket file, stopped and started again before the reminder is due."""
    path = enrolled(tmp_path)
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    folder = home / ".config" / "moss" / "signal"

    def chat(when: str, *script: tuple[str, str, int]) -> list[tuple[list[str], str]]:
        """`script`: who, what, and how many seconds after the start Signal had it."""
        start = int(at(when).timestamp())
        items = [
            item(who, dataMessage=data(typed), serverReceivedTimestamp=(start + later) * 1000)
            for who, typed, later in script
        ]
        bridge = Bridge(*items)
        bridge.at_the_end = lambda: folder.chmod(0o755)  # ends moss
        with listen(folder / "socket") as server:

            def accept() -> None:
                while len(bridge.asked) <= len(items):
                    bridge.serve(server.accept()[0])

            threading.Thread(target=accept, daemon=True).start()
            done = run_moss(["--channel", "signal", "--db", path], at=f"2027-{when}", HOME=str(home))
        folder.chmod(0o700)
        (folder / "socket").unlink()
        said = (entry.RUNNING, f"moss: {signal.NO_BRIDGE}", f"moss: {signal.FOLDER_OPEN}")
        assert (done.returncode, done.stdout, done.stderr.decode()) == (3, b"", "".join(f"{s}\n" for s in said))
        return bridge.sent

    first = chat("02-02 12:00", (STRANGER, SENTENCE, 1), (MIKA, SENTENCE, 1), (MIKA, "ja", 60))
    assert [to for to, _ in first] == [[MIKA]] * 3
    assert first[0][1].startswith("Hallo!") and "Passt das so?" in first[1][1]
    assert SAVED in first[2][1]
    conn = sqlite3.connect(path)
    conn.execute("UPDATE app_meta SET value = '2027-02-03' WHERE key = 'daily-1'")  # the briefing of that day is out
    conn.commit()
    conn.close()
    second = chat("02-03 15:00", (MIKA, "erledigt", 60))
    receipt = "Danke, „den Zahnarzt“ ist erledigt.\nDoch nicht? Schreib: zurück"
    assert second == [([MIKA], "Erinnerung: den Zahnarzt"), ([MIKA], receipt)]
    conn = sqlite3.connect(path)
    assert conn.execute(RECEIPTS).fetchall() == [("den Zahnarzt", "done")]
    conn.close()
