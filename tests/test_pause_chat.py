"""Part 1c-3: Pause, Stopp, Weiter and the first-contact notice through `chat.respond` (rows P7-P10d)."""

import sqlite3
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from confirm_world import DUE, M1, M2, NOW, NOW_DT, SENTENCE, TEXT, World, proposal

from moss import brain, chat, confirm, state
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_AGAIN_TEXT, UNKNOWN_TEXT
from moss.scheduler import Tick, tick

WHEN = "Sa, 16.01.2027 um 15:00 Uhr"
ASK = f"Soll ich dich am {WHEN} an „{TEXT}“ erinnern?"
SAVED = f"Gut, ich erinnere dich am {WHEN}: „{TEXT}“."
DROPPED = "Das war kein ja und kein nein, darum ist nichts gespeichert.\n"
FIRST = (
    "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch.\n\n"
    "Ich denke für euch voraus und erinnere euch. Ich bestelle nichts und schreibe nur euch beiden.\n\n"
    "• Stimmt etwas nicht, schreib: zurück\n"
    "• Willst du zwei Stunden Ruhe, schreib: Pause\n"
    "• Was dich an mir stört, schreib so: Feedback: …\n\n"
    "Neues gilt erst nach deinem Ja. Was alles geht, zeigt: Hilfe. Damit ich euch kennenlerne, schreib: Fragen\n"
)
RESUMED = "Da bin ich wieder. Was gewartet hat, kommt gleich."
NOT_PAUSED = "Gerade ist keine Pause."


def paused(until: str) -> str:
    return f"Gut, bis {until} Uhr ist Ruhe, auch keine Erinnerungen. Früher weiter geht es mit: Weiter"


def note(until: str) -> str:
    return f"Du hast Pause bis {until} Uhr, die Erinnerung kommt erst dann."


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path, greeted=False)
    yield world
    world.close()


def say(w: World, text: str, delay: int = 0, member: int = M1) -> str:
    out = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert {one.recipient for one in out} == {CLI_LOCAL}
    return "\n".join(one.text for one in out)  # the first hello is a message of its own


def offer(w: World, due: int = DUE, member: int = M1, at: int = NOW) -> None:
    confirm.offer(w.conn, member, proposal(due), at)


# P1: the command words through the real reply path


@pytest.mark.parametrize("text", ["stopp", "Stop"])
def test_p1_pause_words_start_the_pause(w: World, text: str) -> None:
    assert say(w, text) == paused("11:00")
    assert w.state() == (NOW, 0)
    assert w.pending() == []
    assert w.reminders() == []


def test_p1_the_end_time_does_not_depend_on_the_process_timezone(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        assert say(w, "Pause") == paused("11:00")
        offer(w, NOW + 3600, at=NOW + 5)
        assert say(w, "ja", delay=10).endswith(note("11:00"))
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("text", ["Pause machen", "bitte Pause"])
def test_p1b_not_a_command_runs_the_old_path(w: World, text: str) -> None:
    assert say(w, text) == UNKNOWN_TEXT
    assert w.state() == (None, 0)


def test_p1b_a_sentence_with_pause_inside_is_proposed(w: World) -> None:
    assert say(w, "Erinnere mich morgen um 15 Uhr an die Pause") == (
        f"Soll ich dich am {WHEN} an „die Pause“ erinnern?"
    )
    assert w.state() == (None, 0)


# P4


def test_p4_weiter_while_paused(w: World) -> None:
    say(w, "Pause")
    assert say(w, "Weiter", delay=60) == RESUMED
    assert w.state() == (None, 0)


def test_p4_weiter_without_pause(w: World) -> None:
    assert say(w, "Weiter") == NOT_PAUSED
    assert w.state() == (None, 0)


def test_p4_weiter_after_the_pause_ran_out(w: World) -> None:
    say(w, "Pause")
    assert say(w, "Weiter", delay=7200) == NOT_PAUSED
    assert w.state() == (None, 0)


def test_p4_weiter_with_a_start_one_second_ahead(w: World) -> None:
    say(w, "Pause", delay=1)
    assert say(w, "Weiter") == NOT_PAUSED
    assert w.state() == (None, 0)


def test_p5_a_repeated_pause_renews(w: World) -> None:
    say(w, "Pause")
    assert say(w, "Pause", delay=3600) == paused("12:00")
    assert w.state() == (NOW + 3600, 0)


# P7: a pending offer answered with Stopp / Pause / Weiter


@pytest.mark.parametrize("text", ["Stopp"])
def test_p7_stopp_discards_the_offer_and_pauses(w: World, text: str) -> None:
    assert say(w, SENTENCE) == ASK
    assert say(w, text, delay=30) == DROPPED + paused("11:00")
    assert w.pending() == []
    assert w.reminders() == []
    assert w.state() == (NOW + 30, 0)


def test_p7_the_discarded_offer_cannot_be_saved_later(w: World) -> None:
    say(w, SENTENCE)
    say(w, "Stopp", delay=30)
    assert say(w, "ja", delay=40) == UNKNOWN_TEXT
    assert w.reminders() == []


def test_p7c_weiter_discards_the_offer_while_paused(w: World) -> None:
    say(w, "Pause")
    say(w, SENTENCE, delay=1)
    assert say(w, "Weiter", delay=2) == DROPPED + RESUMED
    assert w.pending() == []
    assert w.reminders() == []
    assert w.state() == (None, 0)


# P7b: a saved reminder that falls inside the pause gets a note


@pytest.mark.parametrize(
    ("due_offset", "when", "noted"),
    [(7199, "10:59", True), (7200, "11:00", False)],
)
def test_p7b_save_during_a_pause_notes_only_a_reminder_inside_it(
    w: World, due_offset: int, when: str, noted: bool
) -> None:
    say(w, "Pause")  # paused at NOW, ends NOW + 7200
    offer(w, NOW + due_offset, at=NOW + 10)
    saved = f"Gut, ich erinnere dich am Fr, 15.01.2027 um {when} Uhr: „{TEXT}“."
    assert say(w, "ja", delay=20) == (saved + "\n" + note("11:00") if noted else saved)
    assert w.reminders() == [(M1, TEXT, NOW + due_offset)]


def test_p7b_no_note_after_the_pause_ran_out(w: World) -> None:
    say(w, "Pause")
    offer(w, DUE, at=NOW + 7300)
    assert say(w, "ja", delay=7310) == SAVED


def test_p7b_the_note_follows_another_members_pause_not(w: World) -> None:
    say(w, "Pause", member=M2)
    say(w, SENTENCE)
    assert say(w, "ja", delay=60) == SAVED


def test_p7b_the_note_time_is_the_end_of_the_pause_not_the_due_time(w: World) -> None:
    say(w, "Pause", delay=600)  # ends 11:10
    offer(w, NOW + 3600, at=NOW + 700)
    assert say(w, "ja", delay=710) == f"Gut, ich erinnere dich am Fr, 15.01.2027 um 10:00 Uhr: „{TEXT}“.\n" + note(
        "11:10"
    )


# P8


def test_p8_a_paused_member_can_still_propose_and_save_and_the_new_row_is_held(w: World) -> None:
    say(w, "Pause")
    assert say(w, "Erinnere mich heute um 10 Uhr an den Zahnarzt", delay=1) == (
        "Soll ich dich am Fr, 15.01.2027 um 10:00 Uhr an „den Zahnarzt“ erinnern?"
    )
    assert say(w, "ja", delay=2) == (
        f"Gut, ich erinnere dich am Fr, 15.01.2027 um 10:00 Uhr: „{TEXT}“.\n" + note("11:00")
    )
    assert w.reminders() == [(M1, TEXT, NOW + 3600)]
    sent: list[Outbound] = []
    assert tick(w.conn, NOW + 3600, "cli", None, sent.append) == Tick(0, 0)
    assert tick(w.conn, NOW + 7200, "cli", None, sent.append) == Tick(1, 0)
    assert len(sent) == 1


# P9: the first-contact notice


@pytest.mark.parametrize(
    ("first", "want"),
    [(SENTENCE, ASK), ("ja", UNKNOWN_TEXT)],
)
def test_p9_first_message_gets_the_notice_in_front(fresh: World, first: str, want: str) -> None:
    assert fresh.state() is None
    assert say(fresh, first) == FIRST + want
    assert fresh.state() is not None
    assert fresh.state()[1] == NOW


def test_p9a_hilfe_is_the_notice_itself(fresh: World) -> None:
    assert say(fresh, "Hilfe") == HELP_TEXT
    assert fresh.state() == (None, NOW)


def test_p9b_the_second_message_has_no_notice(fresh: World) -> None:
    assert say(fresh, SENTENCE) == FIRST + ASK
    assert say(fresh, "ja", delay=60) == SAVED
    assert fresh.state() == (None, NOW)


def test_p9c_a_second_member_is_greeted_once_on_their_own(fresh: World) -> None:
    say(fresh, "xyz", member=M1)
    assert say(fresh, "xyz", delay=5, member=M2) == FIRST + UNKNOWN_TEXT
    assert say(fresh, "xyz", delay=9, member=M2) == UNKNOWN_AGAIN_TEXT
    assert fresh.state(M1) == (None, NOW)
    assert fresh.state(M2) == (None, NOW + 5)


def test_p9_the_greeting_survives_a_pause_row(fresh: World) -> None:
    assert say(fresh, "Pause") == FIRST + paused("11:00")
    say(fresh, "Weiter", delay=5)
    assert say(fresh, "xyz", delay=6) == UNKNOWN_TEXT
    assert fresh.state() == (None, NOW)


# P9d: the notice goes in front of the early-outcome texts too


def test_p9d_ja_saves_with_the_notice(fresh: World) -> None:
    offer(fresh)
    assert say(fresh, "ja", delay=60) == FIRST + SAVED
    assert fresh.reminders() == [(M1, TEXT, DUE)]


def test_p9d_dropped_gets_the_dropped_prefix_inside_the_notice(fresh: World) -> None:
    offer(fresh)
    assert say(fresh, "xyz", delay=1) == FIRST + DROPPED + UNKNOWN_TEXT


def test_p9e_hilfe_with_a_pending_offer_is_not_greeted_twice(fresh: World) -> None:
    offer(fresh)
    assert say(fresh, "Hilfe", delay=1) == f"{DROPPED}\n{HELP_TEXT}"
    assert fresh.state() == (None, NOW + 1)


# P10: a failure before `answer` decides nothing


@pytest.mark.parametrize("name", ["first_contact", "paused_until"])
def test_p10_a_pre_read_failure_leaves_the_offer_pending(w: World, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    say(w, SENTENCE)

    def boom(*_args: object) -> object:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(state, name, boom)
        with pytest.raises(sqlite3.OperationalError):
            say(w, "ja", delay=60)
    assert w.reminders() == []
    assert w.pending() == [(M1, TEXT, DUE, NOW)]
    assert say(w, "ja", delay=61) == SAVED
    assert w.reminders() == [(M1, TEXT, DUE)]


def test_p10b_a_failing_pause_propagates(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object) -> int:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(state, "pause", boom)
    with pytest.raises(sqlite3.OperationalError):
        say(w, "Pause")


def test_p10d_a_failing_answer_keeps_the_offer_and_the_greeting_is_lost_once(
    fresh: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    offer(fresh)

    def boom(*_args: object) -> object:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(confirm, "answer", boom)
        with pytest.raises(sqlite3.OperationalError):
            say(fresh, "ja", delay=60)
    assert fresh.pending() == [(M1, TEXT, DUE, NOW)]
    assert fresh.state() == (None, NOW + 60)  # marked before the failure: the notice is lost at most once
    assert say(fresh, "ja", delay=61) == SAVED


# P10c: order pin


def spy(w: World, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    log: list[str] = []
    w.conn.set_trace_callback(lambda sql: log.append("SQL " + sql))
    for mod, name in (
        (state, "first_contact"),
        (state, "paused_until"),
        (state, "pause"),
        (state, "resume"),
        (confirm, "answer"),
        (confirm, "offer"),
    ):
        real = getattr(mod, name)

        def wrapped(*a: object, _real: object = real, _name: str = name, **k: object) -> object:
            log.append(f"CALL {_name}")
            result = _real(*a, **k)  # type: ignore[operator]
            log.append(f"DONE {_name}")
            return result

        monkeypatch.setattr(mod, name, wrapped)
    return log


def calls(log: list[str]) -> list[str]:
    return [e[5:] for e in log if e.startswith("CALL ")]


def after_answer(log: list[str]) -> list[str]:
    return log[log.index("DONE answer") + 1 :]


@pytest.mark.parametrize(
    ("setup", "text", "delay"),
    [
        ("offer", "ja", 60),  # saved
        ("offer", "ja", 601),  # expired
    ],
)
def test_p10c_nothing_is_written_after_answer_on_an_early_outcome(
    w: World, monkeypatch: pytest.MonkeyPatch, setup: str, text: str, delay: int
) -> None:
    if setup == "offer":
        offer(w)
    elif setup == "soon":
        offer(w, NOW + 30)
    else:
        w.conn.execute(
            "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?)", (M1, " x", DUE, NOW)
        )
    log = spy(w, monkeypatch)
    say(w, text, delay=delay)
    assert calls(log) == ["first_contact", "paused_until", "answer"]
    assert writes(log) == []


def writes(log: list[str]) -> list[str]:
    """The statements after `answer` that write or open/close a transaction."""
    verbs = ("INSERT", "UPDATE", "DELETE", "REPLACE", "BEGIN", "COMMIT", "ROLLBACK")
    return [e[4:] for e in after_answer(log) if e.startswith("SQL ") and e[4:].split(None, 1)[0].upper() in verbs]


def test_p10c_after_answer_pause_is_the_only_write(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    log = spy(w, monkeypatch)
    say(w, "Pause")
    assert calls(log) == ["first_contact", "paused_until", "answer", "pause"]
    assert len(writes(log)) == 1
    assert writes(log)[0].startswith("INSERT INTO member_state")


def test_p10c_after_answer_resume_is_the_only_write(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    say(w, "Pause")
    log = spy(w, monkeypatch)
    say(w, "Weiter", delay=1)
    assert calls(log) == ["first_contact", "paused_until", "answer", "resume"]
    assert [x.split(None, 1)[0] for x in writes(log)] == ["BEGIN", "UPDATE", "COMMIT"]
    assert writes(log)[1].startswith("UPDATE member_state SET paused_at = NULL")


def test_p10c_a_command_does_not_run_the_parser(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real_parse = brain.parse

    def spy_parse(text: str, now: object) -> object:
        seen.append(text)
        return real_parse(text, now)  # type: ignore[arg-type]

    monkeypatch.setattr(brain, "parse", spy_parse)
    say(w, "Pause")
    say(w, "Weiter", delay=1)
    assert seen == []
    say(w, "xyz", delay=2)
    assert seen == ["xyz"] * 2  # `chat_facts.sentence` (a reminder is none of its sentences) and `brain.understand`
