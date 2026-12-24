"""Part V12, task A3: when something goes wrong (plan rows 20 to 25), the reply to one certain message, and one moss for
each database.

The bridge of `signal_world`: `away` it does not run, `unreachable` it says that it has not sent, `unclear` the text
arrives but moss does not hear of it.
"""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from signal_world import JONAS, MIKA, Bridge, data, item, text
from test_agenda import at
from test_signal import home as home  # a fixture
from test_signal_chat import RECEIPTS, SAVED, SAVED_ROWS, SENTENCE, Chat, J, M
from test_signal_chat import chat as chat  # a fixture
from test_signal_crossed import GIFT, parents, proposed, restart, status
from test_signal_crossed import fresh as fresh  # a fixture
from test_smoke import enrolled

from moss import backup, memory, notify
from moss.channel import NotSent
from moss.channels.signal import BridgeError
from moss.cli_text import QUOTED_GONE_TEXT
from moss.store import InUse, StoreError, only_moss, open_store

AGAIN = "Meine Antwort auf deine Nachricht von {} kam nicht durch. Schick sie bitte noch einmal."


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
    assert "noch nicht ganz gesehen" in chat.say("01-15 09:01", f"ja {number}")
    assert status(chat, number) == "proposed"
    minutes(chat, "01-15 09:02", "01-15 12:00")
    assert chat.to(MIKA)[1:] == [AGAIN.format("09:00")]
    assert "Eingeplant" in chat.say("01-15 12:01", f"ja {number}")


def test_23_a_plan_read_before_stays_read(chat: Chat, home: Path) -> None:
    number = proposed(chat)
    chat.say("01-15 09:00", f"zeig {number}")
    fails(chat, "01-15 09:05", f"zeig {number}", home)
    chat.bridge.away = None
    assert "Eingeplant" in chat.say("01-15 09:06", f"ja {number}")


@pytest.mark.parametrize("question", [SENTENCE, "Vergiss Laterne", "Fragen"])
def test_23_a_question_that_did_not_get_out_gets_no_answer(chat: Chat, home: Path, question: str) -> None:
    chat.reminder(M, "Laterne", "02-01 12:00")
    fails(chat, "01-15 09:00", question, home)
    chat.bridge.away = None
    # it is gone: the parent is not told of a question that nobody has seen
    assert "vor meiner Frage" not in chat.say("01-15 09:01", "Erika" if question == "Fragen" else "ja")
    assert chat.rows(SAVED_ROWS) == [(M, "Laterne")] and chat.rows("SELECT * FROM entry") == []
    chat.go("01-15 09:01")
    assert chat.to(MIKA)[1:] == [AGAIN.format("09:00")]


def test_23_a_question_from_before_stays_open(chat: Chat, home: Path) -> None:
    chat.say("01-15 09:01", SENTENCE)
    fails(chat, "01-15 09:02", "Hilfe", home, sent="01-15 09:00")
    chat.bridge.away = None
    assert SAVED in chat.say("01-15 09:03", "ja")


def test_23_a_warning_that_did_not_get_out_is_not_answered(chat: Chat, home: Path) -> None:
    parents(chat)
    typed = f"antwort {proposed(chat)}: {GIFT}"
    fails(chat, "01-15 09:00", typed, home)
    chat.bridge.away = None
    assert "Geht es um ein Geschenk" in chat.say("01-15 09:01", typed)


@pytest.mark.parametrize(("word", "said"), [("erledigt", "Erledigt: „Kerzen“"), ("später", "auf später verschoben")])
@pytest.mark.parametrize("crash", [False, True])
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
    assert chat.to(MIKA)[2:] == [AGAIN.format("09:12")]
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


def test_23_an_error_inside_moss_is_told_too(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as broken:
        broken.setattr("moss.chat.respond", lambda *_, **__: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            chat.say("01-15 09:00", "Hilfe")
    chat.go("01-15 09:01")
    assert chat.to(MIKA) == [AGAIN.format("09:00")]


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
    again(chat, "01-15 09:02", yes)
    assert chat.rows(SAVED_ROWS) == [(M, "den Zahnarzt")]
    minutes(chat, "01-15 09:03", "01-15 10:00")
    assert chat.to(MIKA)[1:] == [AGAIN.format("09:01")]


def test_24_what_was_asked_or_shown_before_the_crash_was_not_read(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    number = proposed(chat)
    crashes(chat, monkeypatch, "01-15 09:00", text(f"zeig {number}"))
    restart(chat, "01-15 09:01")
    assert "noch nicht ganz gesehen" in chat.say("01-15 09:02", f"ja {number}")
    crashes(chat, monkeypatch, "01-15 09:03", text(SENTENCE))
    restart(chat, "01-15 09:04")
    chat.say("01-15 09:05", "ja")
    assert chat.rows(SAVED_ROWS) == [] and status(chat, number) == "proposed"


def test_24_the_store_knows_only_the_times_of_a_message(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    crashes(chat, monkeypatch, "01-15 09:00", text("Quastenflosser"))
    found = dict(chat.rows("SELECT key, value FROM app_meta WHERE key GLOB 'last-*' OR key GLOB 'owed-*'"))
    begun = int(at("01-15 09:00").timestamp())
    assert found == {"last-1": f"{begun * 1000 + chat.stamp}", "owed-1": f"{begun}-{begun}-1"}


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
            assert "Richtig?" in chat.say("02-07 12:30", SENTENCE)
            assert SAVED in chat.say("02-07 12:30", "ja", sent="02-07 12:31")
        chat.clock = at(f"02-07 {now}") + timedelta(minutes=1)
    for who, name in ((MIKA, "Mika"), (JONAS, "Jonas")):
        got = chat.to(who)
        for when in due:  # each reminder once, and to the right one
            [said] = [m for m in got if m.startswith("Erinnerung") and m.endswith(f"{name} {when}")]
            assert ("verspätet" in said) is (when in ("07:00", "09:30", "19:00"))  # 19:00: in the last hour of waiting
        assert len([m for m in got if m.startswith("Eure Woche")]) == 1
        assert len([m for m in got if m == AGAIN.format("09:28")]) == (who == MIKA)
        assert not any(("Jonas" if name == "Mika" else "Mika") in m for m in got)
    assert chat.rows("SELECT count(*) FROM reminder WHERE done_at IS NULL AND due_at < 1801980000") == [(0,)]


# ---- the reply to one certain message ----------------------------------------------------------------------------


def reply(typed: str, quote: str | None) -> dict[str, Any]:
    quoted = {"id": 1800000000300, "author": MIKA, "authorNumber": None, "authorUuid": MIKA, "text": quote}
    return item(dataMessage=data(typed, quote={**quoted, "attachments": []}))


@pytest.mark.parametrize("word", ["erledigt", "ok", "später 20 Minuten"])
@pytest.mark.parametrize(("place", "about"), [(0, "Laterne"), (1, "Kerzen"), (2, "Laterne")])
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


@pytest.mark.parametrize("quote", ["Guten Morgen", None])
def test_a_reply_to_something_else_counts_like_no_reply(chat: Chat, quote: str | None) -> None:
    chat.reminder(M, "Laterne", "01-15 09:00")
    chat.go("01-15 09:00")
    assert "Erledigt: „Laterne“" in chat.get("01-15 09:01", reply("erledigt", quote))[0]


# ---- what the adapter says about a failed send -------------------------------------------------------------------


@pytest.mark.parametrize(("code", "surely"), [(-1, False), (-3, False), (-4, True), (-5, True), (-32602, True)])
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
