"""Part V3: the ways to a yes, through the real chat path (rows T3 to T9, T11 to T16, T24, T26, T34, T35)."""

import dataclasses
import logging
import sqlite3
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, SENTENCE, World, put_row
from memory_world import DAY, TODAY, active, add, dump, person, plan, rhythm, seen, set_status, shoes, step, stock

from moss import audit, chat, chat_plans, cli_text, confirm, memory, scheduler
from moss.app import run
from moss.auth import Member
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import DROPPED_PREFIX, NOT_OPEN_TEXT, UNKNOWN_TEXT
from moss.memory import EntryError, Word
from moss.visible import is_visible


@pytest.fixture
def w(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    # the question who does what, below the yes to a plan, has its own tests (`test_chat_plans_yes.py`)
    monkeypatch.setattr(chat_plans, "_who_does_it", lambda *_: None)
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, delay: int = 0, member: int = M1) -> str:
    out = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert len(out) == 1
    assert w.conn.in_transaction is False
    return out[0].text


def ask(w: World, action: Any, member: int = M1, **target: Any) -> None:
    assert confirm.ask(w.conn, member, action, NOW, **target) is True


def status(w: World, number: int) -> str | None:
    row = w.reader.execute("SELECT status FROM entry WHERE id = ?", (number,)).fetchone()
    return None if row is None else row[0]


def questions(w: World) -> int:
    return w.reader.execute("SELECT count(*) FROM question").fetchone()[0]


# T3, T4: a bare `ja` never reaches a proposal nobody asked about


def test_t3_a_bare_ja_activates_nothing_even_with_one_open_proposal(w: World) -> None:
    number = add(w.conn, plan())
    assert say(w, "ja") == UNKNOWN_TEXT
    assert say(w, "nein") == UNKNOWN_TEXT
    assert status(w, number) == "proposed"
    seen(w.conn, number)
    assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“."  # positive control: it could have been activated


def test_t4_a_ja_to_a_reminder_leaves_the_old_proposal_alone(w: World) -> None:
    number = add(w.conn, plan(), now=NOW - 3 * DAY)
    say(w, SENTENCE)
    assert say(w, "ja", delay=5).startswith("Gespeichert: ")
    assert len(w.reminders()) == 1
    assert status(w, number) == "proposed"


# T5: how long the short question holds


@pytest.mark.parametrize(("delay", "ok"), [(0, True), (600, True), (601, False), (-1, False)])
def test_t5_the_short_question_holds_ten_minutes_both_ways(w: World, delay: int, ok: bool) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    ask(w, "activate", entry_id=number)
    reply = say(w, "ja", delay=delay)
    expired = "Das ist mehr als 10 Minuten her. Der Vorschlag bleibt offen."
    assert reply == ("Eingeplant: „Laternenfest“." if ok else expired)
    assert status(w, number) == ("active" if ok else "proposed")
    assert questions(w) == 0
    if ok:
        decided = w.reader.execute("SELECT decided_by, decided_at FROM entry").fetchone()
        assert decided == (M1, NOW + delay)


def test_t5_only_the_very_next_message_counts(w: World) -> None:
    number = add(w.conn, plan())
    ask(w, "activate", entry_id=number)
    assert say(w, "Danke") == "Der Vorschlag bleibt offen.\n" + UNKNOWN_TEXT
    assert say(w, "ja", delay=1) == UNKNOWN_TEXT
    assert status(w, number) == "proposed"


@pytest.mark.parametrize(("delay", "left"), [(600, "rejected"), (601, "proposed")])
def test_t5_a_late_nein_leaves_the_proposal_open(w: World, delay: int, left: str) -> None:
    number = add(w.conn, plan())
    ask(w, "activate", entry_id=number)
    say(w, "nein", delay=delay)
    assert status(w, number) == left


# T5b: moss sends something on its own


@pytest.mark.parametrize("nudge", [False, True])
def test_t5b_a_message_from_moss_ends_the_question(w: World, nudge: bool) -> None:
    number = active(w.conn, person("Oma Muster"))
    put_row(w.conn, 1, NOW - 1900 if nudge else None)
    ask(w, "forget", entry_id=number)
    ask(w, "forget", member=M2, entry_id=number)
    sent: list[Outbound] = []
    scheduler.tick(w.conn, NOW + 60, "cli", None, sent.append)
    assert [o.text.split(" ")[0] for o in sent] == ["Noch" if nudge else "Erinnerung"]
    assert say(w, "ja", delay=61) == UNKNOWN_TEXT
    assert status(w, number) == "active"
    assert questions(w) == 1  # the question to the other parent, who got nothing
    assert say(w, "ja", delay=62, member=M2) == "Vergessen. Der Eintrag ist gelöscht."


def test_t5b_the_question_is_gone_before_the_message_leaves(w: World) -> None:
    put_row(w.conn, 1, None)
    ask(w, "forget", reminder_id=1)
    seen: list[int] = []
    scheduler.tick(w.conn, NOW, "cli", None, lambda out: seen.append(questions(w)))
    assert seen == [0]


@pytest.mark.parametrize("nudge", [False, True])
def test_t5b_a_failed_drop_costs_no_message(w: World, monkeypatch: pytest.MonkeyPatch, nudge: bool) -> None:
    put_row(w.conn, 1, NOW - 1900 if nudge else None)

    def locked(conn: sqlite3.Connection, member_id: int) -> None:
        raise sqlite3.OperationalError("database is locked")

    sent: list[Outbound] = []
    with monkeypatch.context() as m:
        m.setattr(confirm, "drop_question", locked)
        with pytest.raises(sqlite3.OperationalError):
            scheduler.tick(w.conn, NOW, "cli", None, sent.append)
    assert sent == []
    scheduler.tick(w.conn, NOW + 1, "cli", None, sent.append)
    assert len(sent) == 1


def test_t5b_a_tick_that_sends_nothing_leaves_the_question(w: World) -> None:
    number = active(w.conn, person())
    ask(w, "forget", entry_id=number)
    scheduler.tick(w.conn, NOW + 60, "cli", None, lambda out: pytest.fail("sent"))
    assert questions(w) == 1


# T5c: something else after a question is still understood

QUESTIONS: dict[str, tuple[dict[str, Any], str]] = {
    "activate": ({"entry_id": 4}, "Der Vorschlag bleibt offen.\n"),
    "forget": ({"entry_id": 1}, "Nichts vergessen.\n"),
    "done": ({"step_id": 2}, "Nichts geändert.\n"),
    "move": ({"step_id": 2, "due_on": TODAY}, "Nichts geändert.\n"),
    "drop": ({"step_id": 2}, "Nichts geändert.\n"),
    "assign": ({"step_id": 2, "owner": "both"}, "Nichts geändert.\n"),
}


@pytest.mark.parametrize("action", list(QUESTIONS))
@pytest.mark.parametrize(
    ("text", "starts"),
    [
        ("Pause", "Pause bis 11:00 Uhr."),
        (SENTENCE, "Erinnerung am Sa, 16.01.2027 um 15:00 Uhr"),
        ("später", "Gut, ich erinnere dich am Fr, 15.01.2027 um 09:30 Uhr noch einmal"),
        ("ok", UNKNOWN_TEXT),
        ("erledigt", UNKNOWN_TEXT),
    ],
)
def test_t5c_another_message_is_processed_and_nothing_else_happens(
    w: World, action: str, text: str, starts: str
) -> None:
    first, second = active(w.conn, plan()), add(w.conn, plan("Zweites"))
    put_row(w.conn, 1, NOW - 60)  # a sent reminder that `ok` and `erledigt` must not settle
    before = [memory.entry(w.conn, M1, n) for n in (first, second)]
    target, prefix = QUESTIONS[action]
    ask(w, action, **target)
    reply = say(w, text)
    assert reply.startswith(prefix + starts)
    assert [memory.entry(w.conn, M1, n) for n in (first, second)] == before
    assert questions(w) == 0
    kinds = [r[0] for r in w.reader.execute("SELECT kind FROM receipt")]
    assert kinds == (["later"] if text == "später" else [])
    assert len(w.pending()) == (1 if text == SENTENCE else 0)
    assert (w.state() or (None,))[0] == (NOW if text == "Pause" else None)


# T6


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("ja", "Das konnte ich nicht speichern."),
        ("nein", "Verworfen. Es wurde nichts gespeichert."),
        ("Danke", DROPPED_PREFIX + UNKNOWN_TEXT),
    ],
)
def test_t6_two_questions_at_once_answer_neither(w: World, text: str, reply: str) -> None:
    number = add(w.conn, plan())
    say(w, SENTENCE)
    ask(w, "activate", entry_id=number)
    assert say(w, text) == reply
    assert (w.reminders(), w.pending(), questions(w), status(w, number)) == ([], [], 0, "proposed")


# T7: the exact spelling of a numbered answer


def fourteen(w: World) -> int:
    """An open proposal with the number 14."""
    for _ in range(13):
        memory.forget(w.conn, M1, entry_id=add(w.conn, rhythm()))
    number = seen(w.conn, add(w.conn, plan()))
    assert number == 14
    return number


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("ja 14", "active"),
        ("Ja 14.", "active"),
        ("JA 14!", "active"),
        (" ja 14\n", "active"),
        (" nein 14 ", "rejected"),
        ("Nein 14.", "rejected"),
        ("NEIN 14!", "rejected"),
    ],
)
def test_t7_the_accepted_spellings(w: World, text: str, left: str) -> None:
    fourteen(w)
    say(w, text, delay=60 * DAY if left == "rejected" else 5 * DAY)
    assert status(w, 14) == left


UNSURE = "Das ist mir nicht eindeutig. Es hat sich nichts geändert. Schreib bitte nur das Wort und die Nummer."
EVERYTHING_ELSE = {  # without a readable number, with two answers, or with numbers that are not open
    "14": UNKNOWN_TEXT,
    "ja 1 4": f"{NOT_OPEN_TEXT} Es hat sich nichts geändert.",
    **dict.fromkeys(("ja 014", "ja nein 14", "ja 0", "ja 1400000000", "ja 0000000014"), UNSURE),
}


@pytest.mark.parametrize(
    "text",
    [
        "ja14",
        "ja 014",
        "ja １４",
        "ja -14",
        "ja +14",
        "ja 14 15",
        "ja 14 bitte",
        "ok 14",
        "ja  14",
        "ja\t14",
        "ja\u00a014",
        "ja 14.!",
        "ja 14?",
        "ja. 14",
        "jA 14",
        "14",
        "14 ja",
        "ja nein 14",
        "ja 14,",
        "ja 1 4",
        "ja 0",
        "ja 1400000000",
        "ja 0000000014",
        "nein14",
    ],
)
def test_t7_everything_else_is_no_numbered_answer(w: World, text: str) -> None:
    fourteen(w)
    reply = say(w, text)
    asks = "Es hat sich nichts geändert. Meinst du „Laternenfest“? Dann schreib: "  # part V8 asks what was meant
    assert reply == EVERYTHING_ELSE.get(text, asks + ("nein 14" if text.startswith("nein") else "ja 14"))
    assert status(w, 14) == "proposed"


def test_t7_nine_digits_are_a_number_and_ten_are_not(w: World) -> None:
    assert say(w, "ja 999999999") == NOT_OPEN_TEXT
    assert say(w, "ja 9999999999").startswith("Das ist mir nicht eindeutig. Es hat sich nichts geändert.")


# T7b: a numbered answer while an offer or another question waits


@pytest.mark.parametrize(
    ("text", "result", "left"),
    [
        ("ja 1", "Eingeplant: „Laternenfest“.", "active"),
        ("nein 1", "Gut, „Laternenfest“ plane ich nicht ein.", "rejected"),
        ("ja 99", NOT_OPEN_TEXT, "proposed"),
    ],
)
def test_t7b_the_reply_names_both_the_proposal_and_the_lost_reminder(
    w: World, text: str, result: str, left: str
) -> None:
    seen(w.conn, add(w.conn, plan()))
    say(w, SENTENCE)
    assert say(w, text) == "Die Erinnerung von eben habe ich nicht gespeichert.\n" + result
    assert (w.pending(), w.reminders(), status(w, 1)) == ([], [], left)


def test_a_numbered_answer_drops_another_short_question_and_says_so(w: World) -> None:
    oma, fest = active(w.conn, person("Oma Muster")), seen(w.conn, add(w.conn, plan()))
    ask(w, "forget", entry_id=oma)
    assert say(w, f"ja {fest}") == "Nichts vergessen.\nEingeplant: „Laternenfest“."
    assert say(w, "ja") == UNKNOWN_TEXT
    assert status(w, oma) == "active"


def test_a_numbered_answer_to_the_very_question_has_no_prefix(w: World) -> None:
    fest = seen(w.conn, add(w.conn, plan()))
    ask(w, "activate", entry_id=fest)
    assert say(w, f"ja {fest}") == "Eingeplant: „Laternenfest“."


# T8


def test_t8_a_change_has_a_new_number_and_the_old_one_is_gone(w: World) -> None:
    old = seen(w.conn, add(w.conn, plan()))
    ask(w, "activate", entry_id=old)
    changed = plan(steps=(step("Laterne kaufen"),))
    new = memory.propose_change(w.conn, M2, old, changed, health=False, now=NOW)
    assert say(w, "ja") == UNKNOWN_TEXT  # the question about the old content is gone too
    assert say(w, f"ja {old}") == NOT_OPEN_TEXT
    seen(w.conn, new)
    assert say(w, f"ja {new}") == "Eingeplant: „Laternenfest“."
    got = memory.entry(w.conn, M1, new)
    assert got is not None and got.status == "active"
    assert [s.text for s in got.content.steps] == ["Laterne kaufen"]


# T9: a number of the other parent's private entry reads like one that never existed


@pytest.mark.parametrize("text", ["ja {}", "nein {}", "erledigt {}", "ja {}!"])
def test_t9_a_foreign_private_number_and_an_unknown_one_get_the_same_reply(w: World, text: str) -> None:
    secret = add(w.conn, plan("Geschenk"), private=True)
    before = dump(w.conn)
    replies = [say(w, text.format(n), member=M2).replace(str(n), "N") for n in (secret, 999)]
    assert replies[0] == replies[1]
    assert confirm.answer(w.conn, M2, text.format(secret), NOW) == confirm.answer(w.conn, M2, text.format(999), NOW)
    assert dump(w.conn) == before


def test_t9_no_short_question_about_a_foreign_private_entry(w: World) -> None:
    secret = add(w.conn, plan("Geschenk"), private=True)
    for action in ("activate", "forget"):
        assert confirm.ask(w.conn, M2, action, NOW, entry_id=secret) is False
        assert confirm.ask(w.conn, M2, action, NOW, entry_id=999) is False
        assert confirm.ask(w.conn, M1, action, NOW, entry_id=secret) is True
    assert say(w, "ja", member=M2) == UNKNOWN_TEXT
    assert status(w, secret) == "proposed"


# T10 through the chat (the edges of `is_open` are in test_memory.py)


def test_t10_an_expired_proposal_cannot_be_answered(w: World) -> None:
    number = seen(w.conn, add(w.conn, plan(target_on=TODAY + timedelta(days=90))))
    memory.mark_asked_again(w.conn, M1, number, NOW)
    for text in ("ja", "nein"):
        assert say(w, f"{text} {number}", delay=7 * DAY) == NOT_OPEN_TEXT
    assert status(w, number) == "proposed"
    say(w, f"ja {number}", delay=7 * DAY - 1)
    assert status(w, number) == "active"


# T11


def test_t11_the_first_answer_decides_for_both(w: World) -> None:
    yes, no = seen(w.conn, add(w.conn, plan())), add(w.conn, plan("Zweites"))
    say(w, f"ja {yes}")
    assert say(w, f"ja {yes}", member=M2, delay=9) == NOT_OPEN_TEXT
    assert say(w, f"nein {yes}", member=M2, delay=9) == NOT_OPEN_TEXT
    say(w, f"nein {no}")
    assert say(w, f"ja {no}", member=M2, delay=9) == NOT_OPEN_TEXT
    got = w.reader.execute("SELECT status, decided_by, decided_at FROM entry ORDER BY id").fetchall()
    assert got == [("active", M1, NOW), ("rejected", M1, NOW)]


ROSE_IS_A_NAME = (
    "Gut, „Rose“ behandle ich als Namen.\nWenn du magst, sag mir, wer das ist, zum Beispiel: Unser Tier heißt Rose"
)


@pytest.mark.parametrize(
    ("content", "reply", "kept"),
    [
        (plan(), "Gut, „Laternenfest“ plane ich nicht ein.", True),
        (
            Word("Rose"),
            ROSE_IS_A_NAME,
            True,
        ),
        (person(), "Gut, „Lena“ merke ich mir nicht.", False),
        (rhythm(), "Gut, „Papiertonne“ merke ich mir nicht.", False),
        (stock(), "Gut, „Katzenfutter“ merke ich mir nicht.", False),
    ],
)
def test_d9_after_a_no_only_plans_and_words_are_kept(w: World, content: Any, reply: str, kept: bool) -> None:
    number = add(w.conn, content)
    assert say(w, f"nein {number}") == reply
    assert status(w, number) == ("rejected" if kept else None)


@pytest.mark.parametrize(
    ("content", "reply"),
    [
        (person(), "Gemerkt: „Lena“."),
        (rhythm(), "Gemerkt: „Papiertonne“."),
        (stock(), "Gemerkt: „Katzenfutter“."),
        (Word("Laterne"), "Gut, „Laterne“ ist für mich ein normales Wort."),
    ],
)
def test_the_reply_to_a_ja_per_kind(w: World, content: Any, reply: str) -> None:
    number = add(w.conn, content)
    assert say(w, f"ja {number}") == reply
    assert status(w, number) == "active"


# T12, T12b: replacing


def test_t12_a_new_shoe_size_counts_from_the_ja_on(w: World) -> None:
    old = active(w.conn, shoes(26))
    about = add(w.conn, plan("Winterschuhe", about=old))
    word = add(w.conn, Word("Klett", source_entry=old))
    lost = memory.propose_change(w.conn, M1, old, shoes(28), health=False, now=NOW)
    add(w.conn, Word("Schnalle", source_entry=lost))
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)

    def sizes() -> list[int]:
        return [e.content.shoe_size for e in memory.entries(w.conn, M1, "fact", "active")]

    assert sizes() == [26]
    assert say(w, f"ja {new}") == "Gemerkt: „Lena“."
    assert sizes() == [27]
    assert (status(w, old), status(w, lost)) == (None, None)
    for number, field in ((about, "about"), (word, "source_entry")):
        got = memory.entry(w.conn, M1, number)
        assert got is not None and getattr(got.content, field) == new
    assert say(w, f"ja {lost}") == NOT_OPEN_TEXT  # of two replacements only one can win
    assert [e.content.word for e in memory.entries(w.conn, M1, "word", "proposed")] == ["Klett"]
    now = memory.entry(w.conn, M1, new)
    assert now is not None and now.replaces is None
    assert memory.forget(w.conn, M1, entry_id=new) is True


def test_t12_a_nein_keeps_the_old_one(w: World) -> None:
    old = active(w.conn, shoes(26))
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    say(w, f"nein {new}")
    assert (status(w, old), status(w, new)) == ("active", None)


def test_t12_forgetting_the_original_takes_the_replacement_along(w: World) -> None:
    old = active(w.conn, shoes(26))
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    ask(w, "forget", entry_id=old)
    say(w, "ja")
    assert say(w, f"ja {new}") == NOT_OPEN_TEXT
    assert w.reader.execute("SELECT count(*) FROM entry").fetchone() == (0,)


@pytest.mark.parametrize("change", ["done", "other kind", "running plan"])
def test_t12b_the_target_is_checked_again_at_the_ja(w: World, change: str) -> None:
    old, other = active(w.conn, shoes(26)), active(w.conn, rhythm())
    running = active(w.conn, plan())
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    if change == "done":
        w.conn.execute("UPDATE entry SET status = 'done', finished_at = 5 WHERE id = ?", (old,))
    elif change == "other kind":
        w.conn.execute("UPDATE entry SET replaces = ? WHERE id = ?", (other, new))
    else:
        new = seen(w.conn, add(w.conn, plan("Neu")))
        w.conn.execute("UPDATE entry SET replaces = ? WHERE id = ?", (running, new))
    before = dump(w.conn)
    assert say(w, f"ja {new}") == "Das konnte ich nicht übernehmen. Es hat sich nichts geändert."
    assert dump(w.conn) == before


# T13


@pytest.mark.parametrize("text", ["ja", "nein", "ja 1", "nein 1"])
@pytest.mark.parametrize("enabled", [False, True])
def test_t13_a_disabled_member_decides_nothing(w: World, enabled: bool, text: str) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    ask(w, "activate", entry_id=number)
    w.conn.execute("UPDATE member SET active = ? WHERE id = ?", (enabled, M1))
    outcome = confirm.answer(w.conn, M1, text, NOW).outcome
    decided = "active" if text.startswith("ja") else "rejected"
    assert status(w, number) == (decided if enabled else "proposed")
    assert (outcome == "entry_failed") is not enabled


def test_t13_a_disabled_member_forgets_and_changes_nothing(w: World) -> None:
    number = active(w.conn, plan())
    ask(w, "forget", entry_id=number)
    ask(w, "done", member=M2, step_id=2)
    w.conn.execute("UPDATE member SET active = 0")
    before = [line for line in dump(w.conn) if 'INTO "question"' not in line]
    for member in (M1, M2):
        assert confirm.answer(w.conn, member, "ja", NOW).outcome == "entry_failed"
    assert dump(w.conn) == before


# T14


@pytest.mark.parametrize(
    ("target", "end", "ok"),
    [(-1, None, False), (0, None, True), (1, None, True), (-9, -1, False), (-9, 0, True), (-9, 1, True)],
)
def test_t14_a_plan_whose_day_is_over_is_not_activated(w: World, target: int, end: int | None, ok: bool) -> None:
    until = None if end is None else TODAY + timedelta(days=end)
    number = add(w.conn, plan(target_on=TODAY + timedelta(days=target), end_on=until))
    if ok:  # without the mark: a day that is over is said first
        seen(w.conn, number)
    past = "Der Termin ist schon vorbei. Ich habe nichts eingeplant."
    assert say(w, f"ja {number}") == ("Eingeplant: „Laternenfest“." if ok else past)
    assert status(w, number) == ("active" if ok else "proposed")


def test_t14_the_day_is_the_one_in_berlin(w: World) -> None:
    number = seen(w.conn, add(w.conn, plan(target_on=TODAY)))
    late = 14 * 3600 + 3599  # 23:59:59 in Berlin on the same day, 22:59:59 in UTC
    assert say(w, f"ja {number}", delay=late + 1).startswith("Der Termin ist schon vorbei.")
    assert say(w, f"ja {number}", delay=late).startswith("Eingeplant")


# T15


def test_t15_a_failure_after_the_status_change_undoes_everything(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    old = active(w.conn, shoes(26))
    new = memory.propose_change(w.conn, M1, old, shoes(27), health=False, now=NOW)
    ask(w, "activate", entry_id=new)
    before = dump(w.conn)
    seen: list[str | None] = []

    def boom(conn: sqlite3.Connection, *numbers: int) -> None:
        seen.append(conn.execute("SELECT status FROM entry WHERE id = ?", (new,)).fetchone()[0])
        raise RuntimeError("boom")

    monkeypatch.setattr(memory, "_supersede", boom)
    with pytest.raises(RuntimeError, match="boom"):
        confirm.answer(w.conn, M1, "ja", NOW)
    assert seen == ["active"]  # the failure really came after the change
    assert dump(w.conn) == before
    assert w.conn.in_transaction is False
    monkeypatch.undo()
    assert say(w, "ja") == "Gemerkt: „Lena“."


def test_t15_a_busy_database_raises_and_keeps_the_question(w: World) -> None:
    number = add(w.conn, plan())
    ask(w, "activate", entry_id=number)
    w.conn.execute("PRAGMA busy_timeout = 0")
    w.reader.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        confirm.answer(w.conn, M1, "ja", NOW)
    w.reader.execute("ROLLBACK")
    assert (questions(w), status(w, number)) == (1, "proposed")


# T16


def test_t16_the_ja_of_the_other_parent_does_not_count(w: World) -> None:
    number = seen(w.conn, add(w.conn, plan()), M1)
    ask(w, "activate", entry_id=number)
    assert say(w, "ja", member=M2) == UNKNOWN_TEXT
    assert (questions(w), status(w, number)) == (1, "proposed")
    say(w, "ja")
    assert (questions(w), status(w, number)) == (0, "active")


# T18, T21 through the short question


def test_a_ja_changes_the_step_and_a_nein_does_not(w: World) -> None:
    number = active(w.conn, plan(steps=(step("A"), step("B"), step("C"), step("D"))))
    ask(w, "done", step_id=2)
    assert say(w, "nein") == "Nichts geändert."
    replies = []
    for action, target in (
        ("move", {"step_id": 2, "due_on": TODAY}),
        ("assign", {"step_id": 2, "owner": "member", "assignee": M2}),
        ("done", {"step_id": 2}),
        ("drop", {"step_id": 3}),
        ("done", {"step_id": 4}),
        ("done", {"step_id": 5}),
    ):
        ask(w, action, **target)
        replies.append(say(w, "ja"))
    assert replies == [
        "Verschoben: „A“.",
        "Übergeben: „A“.",
        "Erledigt: „A“.",
        "Gestrichen: „B“.",
        "Erledigt: „C“.",
        "Erledigt: „D“. Damit ist „Laternenfest“ fertig.\nWas wollt ihr euch zu „Laternenfest“ fürs nächste "
        f"Jahr merken? Wenn nichts, schreib einfach nichts. Sonst: notiz {number}: …",
    ]
    got = memory.entry(w.conn, M1, number)
    assert got is not None and got.status == "done"
    first = got.content.steps[0]
    assert (first.due_on, first.due_fixed, first.owner, first.member_id) == (TODAY, True, "member", M2)


def test_a_ja_to_a_step_the_other_parent_closed_meanwhile_changes_nothing(w: World) -> None:
    active(w.conn, plan())
    ask(w, "move", step_id=2, due_on=TODAY)
    memory.change_step(w.conn, M2, 2, "done", NOW)
    before = w.reader.execute("SELECT * FROM step").fetchall()
    assert say(w, "ja") == "Das konnte ich nicht übernehmen. Es hat sich nichts geändert."
    assert w.reader.execute("SELECT * FROM step").fetchall() == before


# T24: a word is asked about once


@pytest.mark.parametrize("answer", ["ja", "nein"])
def test_t24_after_an_answer_the_word_is_never_asked_again(w: World, answer: str) -> None:
    number = add(w.conn, Word("Fackel"), by=None)
    say(w, f"{answer} {number}")
    got = memory.propose(w.conn, Word("fackel"), created_by=None, private=False, health=False, now=NOW)
    assert got is None
    assert memory.plain_words(w.conn, memory.SHARED) == (("Fackel",) if answer == "ja" else ())


# T34: forgetting needs the ja


@pytest.mark.parametrize("what", ["entry_id", "reminder_id"])
@pytest.mark.parametrize(
    ("text", "delay", "gone", "reply"),
    [
        ("ja", 600, True, "Vergessen. Der Eintrag ist gelöscht."),
        ("nein", 5, False, "Nichts vergessen."),
        ("Danke", 5, False, "Nichts vergessen.\n" + UNKNOWN_TEXT),
        ("ja", 601, False, "Das ist mehr als 10 Minuten her. Nichts vergessen."),
    ],
)
def test_t34_only_a_ja_in_time_forgets(w: World, what: str, text: str, delay: int, gone: bool, reply: str) -> None:
    active(w.conn, person("Geheimwort"))
    put_row(w.conn, 1, None, text="Geheimwort")
    ask(w, "forget", **{what: 1})
    assert say(w, text, delay=delay) == reply
    left = (w.reader.execute("SELECT count(*) FROM entry").fetchone()[0], len(w.reminders()))
    assert left == ((0, 1) if gone and what == "entry_id" else (1, 0) if gone else (1, 1))
    due = w.reader.execute("SELECT count(*) FROM app_meta WHERE key != 'reminder-last'").fetchone()[0]
    assert due == 0  # `answer` has scrubbed the file, and the mark is gone


def test_t34_answer_scrubs_after_its_transaction_and_only_then(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(memory, "scrub", lambda conn: calls.append(conn.in_transaction))
    number, other = active(w.conn, person()), add(w.conn, plan())
    ask(w, "forget", entry_id=number)
    say(w, "nein")
    say(w, f"ja {other}")
    assert calls == []
    ask(w, "forget", entry_id=number)
    say(w, "ja")
    assert calls == [False]


# T26, T35: no content in an error, a repr, a log line or the audit

MARK = "Geheimwort"


def secret_plan(**changes: Any) -> memory.Plan:
    base = plan(MARK, occasion=MARK, steps=(step(MARK), step(MARK)), questions=(MARK,), note=MARK)
    return dataclasses.replace(base, **changes)


SAMPLES = [
    secret_plan(),
    rhythm(MARK),
    stock(MARK),
    person(MARK, nicknames=(MARK,)),
    memory.Fact("circumstance", MARK),
    Word(MARK),
]


def test_t26_no_repr_shows_a_content(w: World) -> None:
    seen: list[object] = []
    for content in SAMPLES:
        number = add(w.conn, content)
        got = memory.entry(w.conn, M1, number)
        assert got is not None
        seen += [content, got, got.content, memory.activate(w.conn, M1, number, NOW)]
    put_row(w.conn, 1, None, text=MARK)
    seen += [*memory.names(w.conn), *memory.own_reminders(w.conn, M1), secret_plan().steps[0]]
    seen += [memory.change_step(w.conn, M1, 1, "done", NOW), memory.Question("move", NOW, step_id=1, due_on=TODAY)]
    ask(w, "drop", step_id=2)
    seen.append(confirm.answer(w.conn, M1, "ja", NOW))
    assert MARK not in repr(seen) + str(seen)
    covered = {type(x) for x in seen}
    classes = {c for c in vars(memory).values() if dataclasses.is_dataclass(c)} | {confirm.Answer}
    assert covered >= classes  # a new type must be added here
    assert all("2027" not in repr(x) for x in seen)


def test_t26_no_error_shows_a_content(w: World) -> None:
    bad: list[Any] = [
        secret_plan(kind=MARK),
        secret_plan(target_on=MARK),
        secret_plan(note=MARK * 100),
        secret_plan(steps=(step(MARK, owner=MARK),)),
        rhythm(MARK, unit=MARK),
        rhythm(MARK, at=MARK),
        stock(MARK, amount=-1),
        person(MARK, role=MARK),
        Word(MARK, source_entry=999),
    ]
    for content in bad:
        with pytest.raises(EntryError) as info:
            add(w.conn, content)
        assert (str(info.value), info.value.__cause__, info.value.__suppress_context__) == ("entry invalid", None, True)


class Chan:
    """One message per `receive`; what moss sends is kept."""

    def __init__(self, texts: list[str]) -> None:
        self.texts = texts
        self.sent: list[str] = []

    def receive(self) -> Iterator[Inbound]:
        for text in self.texts:
            yield Inbound(CLI_LOCAL, text)

    def send(self, msg: Outbound) -> None:
        self.sent.append(msg.text)


def test_t35_a_whole_run_leaves_no_content_in_the_audit_the_notes_or_the_log(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    numbers = [add(w.conn, content) for content in SAMPLES]
    w.reader.execute("BEGIN")  # a reader keeps the scrub from finishing: its log line is part of the run
    w.reader.execute("SELECT count(*) FROM entry").fetchone()
    w.conn.execute("PRAGMA busy_timeout = 0")
    texts = [f"{'nein' if i % 2 else 'ja'} {n}" for i, n in enumerate(numbers)]
    texts += [f"Erinnere mich morgen um 15 Uhr an {MARK}", "ja", "FRAGE", "ja", "Hilfe", f"ja 99 {MARK}"]
    chan = Chan(texts)

    def respond(member: Member, msg: Inbound) -> list[Outbound]:
        if msg.text == "FRAGE":
            ask(w, "forget", entry_id=numbers[0])
            return []
        if msg.text == "Hilfe":
            raise RuntimeError(MARK)
        return chat.respond(w.conn, member.id, msg, NOW_DT)

    run(
        chan,
        member_for=lambda sender: Member(M1, "parent"),
        audit=lambda event, member: audit.record(w.conn, event, member),
        tick=lambda: None,
        interval=60,
        respond=respond,
    )
    memory.claim_notice(w.conn, M1, "followup", 7, TODAY, counts=True, now=NOW)
    memory.set_marker(w.conn, "outlook", "2027-01-15")
    w.reader.execute("ROLLBACK")
    assert "Vergessen. Der Eintrag ist gelöscht." in chan.sent
    assert sum(MARK in text for text in chan.sent) >= 6  # positive control: the content was all over the run
    rows = {
        "audit": w.reader.execute("SELECT * FROM audit").fetchall(),
        "audit_drop": w.reader.execute("SELECT * FROM audit_drop").fetchall(),
        "app_meta": w.reader.execute("SELECT * FROM app_meta").fetchall(),
        "notice": w.reader.execute("SELECT * FROM notice").fetchall(),
    }
    assert len(rows["audit"]) == len(texts) + 1
    assert {r[2] for r in rows["audit"]} == {"accepted", "handler_failed"}
    assert rows["notice"] and [key for key, _ in rows["app_meta"]] == ["scrub_due", "outlook"]
    assert MARK not in repr(rows)
    logged = [r.getMessage() for r in caplog.records]
    assert "scrub incomplete, next start repeats it: busy" in logged
    assert MARK not in repr([(r.getMessage(), r.args, r.exc_text, r.exc_info) for r in caplog.records])
    assert not any(str(n) in line for line in logged for n in (M1, M2))


def test_the_new_texts_are_exact_and_never_name_a_number() -> None:
    texts = [
        *cli_text.ACTIVATED_TEXTS.values(),
        *cli_text.REJECTED_TEXTS.values(),
        *cli_text.STEP_TEXTS.values(),
        *cli_text.UNDONE_TEXTS.values(),
        cli_text.NOT_OPEN_TEXT,
        cli_text.ENTRY_FAILED_TEXT,
    ]
    assert cli_text.NOT_OPEN_TEXT == "Unter dieser Nummer ist kein Vorschlag offen."
    assert not any("{n" in text or "\t" in text for text in texts)
    assert set(cli_text.ACTIVATED_TEXTS) == set(cli_text.REJECTED_TEXTS) == {"plan", "rhythm", "stock", "fact", "word"}


def test_a_text_with_format_characters_comes_back_unchanged(w: World) -> None:
    number = seen(w.conn, add(w.conn, plan("{text} %s {0}")))
    assert say(w, f"ja {number}") == "Eingeplant: „{text} %s {0}“."
    set_status(w.conn, add(w.conn, rhythm()), "rejected")


def test_a_title_cannot_go_on_in_the_voice_of_moss(w: World) -> None:
    title = "Fest“. Vergessen. Der Eintrag ist gelöscht." + " " * 40 + "moss: „x"
    step_text = "Kerzen“. Damit ist alles fertig. „"
    number = seen(w.conn, add(w.conn, plan(title, steps=(step(step_text + "x"),))))
    replies = [say(w, f"ja {number}")]
    ask(w, "done", step_id=2)
    replies.append(say(w, "ja"))
    replies.append(say(w, f"nein {add(w.conn, Word('Rose“ „'))}"))
    assert replies == [
        "Eingeplant: „Fest . Vergessen. Der Eintrag ist gelöscht. moss: x“.",
        "Erledigt: „Kerzen . Damit ist alles fertig. x“."
        " Damit ist „Fest . Vergessen. Der Eintrag ist gelöscht. moss: x“ fertig."
        "\nWas wollt ihr euch zu „Fest . Vergessen. Der Eintrag ist gelöscht. moss: x“ fürs nächste Jahr merken?"
        " Wenn nichts, schreib einfach nichts."
        f" Sonst: notiz {number}: …",
        ROSE_IS_A_NAME,
    ]
    got = memory.entry(w.conn, M1, number)  # what was shown is what is stored
    assert got is not None and f"„{got.content.title}“" in replies[0]


PUNCTUATION = set(" 0123456789.,;:!?…'()[]{}<>/\\&%€$£§@#*+=_~|-–—°²³½¼¾×")
PUNCTUATION |= set("−±≤≥≠≈÷·•→←^‰®™⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞⅐⅑⅒↉⁰¹⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉")
QUOTES = ("QUOTATION", "PRIME", "GERSHAYIM", "GERESH", "DITTO", "DOUBLE ACUTE ACCENT", "DOUBLE COMMA", "SALTILLO")


def allowed(c: str) -> bool:
    """The rule once more, by name instead of by block. An independent second opinion on `visible.plain`."""
    name, category = unicodedata.name(c, ""), unicodedata.category(c)
    letter = category in ("Lu", "Ll", "Lt") and name.startswith(("LATIN ", "GREEK ", "COPTIC ", "CYRILLIC "))
    picture = category in ("So", "Sk") and (
        c in "⌚⌛⏰⏱⏲⏳⬅⬆⬇⭐⭕" or 0x2600 <= ord(c) < 0x27C0 or 0x1F1E6 <= ord(c) < 0x1FB00
    )
    return c in PUNCTUATION or c == "\u00b5" or letter or picture  # the micro sign is a letter to Unicode


def stored(text: str) -> str | None:
    try:
        return memory._text(text, 100)
    except EntryError:
        return None


def test_every_character_of_unicode_in_a_title_leaves_only_harmless_ones_in_the_reply(w: World) -> None:
    w.conn.execute("PRAGMA synchronous = OFF")  # speed only
    got: set[str] = set()
    visible = [c for c in map(chr, range(sys.maxunicode + 1)) if is_visible(c)]
    assert len(visible) > 100_000
    shown = [c for c in visible if stored(f"x{c}x") is not None]  # the others refuse a text: see the next test
    assert len(shown) > 5_000
    for start in range(0, len(shown), 45):
        number = add(w.conn, plan("x" + "x".join(shown[start : start + 45]) + "x"))
        seen(w.conn, number)
        reply = say(w, f"ja {number}")
        assert reply.startswith("Eingeplant: „x") and reply.endswith("x“.")
        got |= set(reply.removeprefix("Eingeplant: „").removesuffix("“."))
    assert [f"U+{ord(c):04X}" for c in sorted(got) if not allowed(c)] == []
    assert PUNCTUATION <= got  # positive control: what German text needs came through
    assert set("abcxyzABCXYZäöüÄÖÜßéèçñłøşğžš🎂👍⏰⏳⌚⭐🟢") <= got
    for c in got:
        assert unicodedata.category(c) not in ("Pi", "Pf", "Lm", "Lo", "Mn", "Me", "Mc")
        assert not any(word in unicodedata.name(c) for word in QUOTES)


def test_no_character_of_unicode_joins_two_numbers_or_vanishes_with_a_value() -> None:
    wrong: list[str] = []
    count: Counter[str] = Counter()
    for c in map(chr, range(sys.maxunicode + 1)):
        if not is_visible(c):  # `_text` asks `text_ok` first; `test_visible.py` W1 holds that it refuses each of these
            count["invisible"] += 1
            continue
        between, before, category = stored(f"1{c}5"), stored(f"{c}5"), unicodedata.category(c)
        same = unicodedata.normalize("NFC", c)
        if category[0] == "M":  # a mark on the 1, no character of its own
            fate, right = "mark", between == "15" and before == "5"
        elif between is None:
            fate, right = "refused", (before is None or c in "′″‴⁗") and c not in PUNCTUATION
        elif between == "1 5":  # nothing that is a number or a sign may end here
            value = category[0] in "LN" or category in ("Sm", "Sc") or unicodedata.numeric(c, None) is not None
            fate, right = "space", c == " " or (before == "5" and not value and c not in PUNCTUATION)
        else:
            dash = {same, "-"} if category == "Pd" else {same, "'"} if c == "’" else {same}
            fate, right = "kept", between[1:-1] in dash and before == between[1:]
        count[fate] += 1
        if not right:
            wrong.append(f"U+{ord(c):04X} {between!r} {before!r}")
    assert wrong == []
    assert count.total() == 0x110000
    assert [stored(f"1{c}5") for c in "\u200b\u202e\n\0\ud800\ue000\u0378\u3164"] == [None] * 8
    assert all(count[fate] > 500 for fate in ("invisible", "mark", "refused", "space", "kept"))


def test_no_two_marks_side_by_side_make_a_double_one() -> None:
    marks = sorted(c for c in PUNCTUATION if not unicodedata.category(c).startswith("N"))
    pairs = {memory._text(f"x{a}{b}x", 100) for a in marks for b in marks}
    assert not any(double in text for text in pairs for double in ("''", ",,", "<<", ">>", "··", "••", "^^", "  "))


def test_a_step_is_not_moved_to_a_day_that_is_over_by_the_ja(w: World) -> None:
    active(w.conn, plan())
    before = w.reader.execute("SELECT * FROM step").fetchall()
    late = 14 * 3600 + 3590  # 23:59:50 in Berlin
    assert confirm.ask(w.conn, M1, "move", NOW + late, step_id=2, due_on=TODAY)
    assert say(w, "ja", delay=late + 10) == "Der Tag ist schon vorbei. Ich habe nichts verschoben."
    assert w.reader.execute("SELECT * FROM step").fetchall() == before


@pytest.mark.parametrize("nudge", [False, True])
def test_a_reminder_forgotten_between_claim_and_read_is_skipped(w: World, nudge: bool) -> None:
    for rid, text in ((1, "Erste"), (2, "Zweite")):
        put_row(w.conn, rid, NOW - 1900 if nudge else None, text=text, member=M1 if rid == 1 else M2)
    fired: list[str] = []

    def hook(sql: str) -> None:
        if sql.startswith("SELECT r.text, r.due_at, m.channel") and not fired:
            fired.append(sql.rsplit(" = ", 1)[1])  # the number the scheduler is about to read
            memory.forget(w.reader, M1 if fired == ["1"] else M2, reminder_id=int(fired[0]))

    w.conn.set_trace_callback(hook)
    sent: list[Outbound] = []
    result = scheduler.tick(w.conn, NOW, "cli", None, sent.append)
    w.conn.set_trace_callback(None)
    assert len(fired) == 1
    assert len(sent) == 1 and ("Zweite" if fired == ["1"] else "Erste") in sent[0].text
    assert result == (0 if nudge else 1, 0)


# V8: every result says what it was about, with the numbers


def about(w: World, text: str, delay: int = 0, member: int = M1) -> tuple[Any, ...]:
    got = confirm.answer(w.conn, member, text, NOW + delay)
    return got.outcome, got.about, got.entry_id, got.step_id


LATE = 601
FEST, OMA, ROSE = 1, 4, 5  # the numbers of `family`


def family(w: World) -> None:
    """A running plan whose steps have the numbers 2 and 3, a person, and a word that nobody has answered."""
    found = [active(w.conn, plan()), active(w.conn, person("Oma Muster")), add(w.conn, Word("Rose"))]
    assert found == [FEST, OMA, ROSE]
    put_row(w.conn, 7, None)


TARGETS: dict[str, tuple[str, dict[str, Any], tuple[Any, ...], str, str]] = {
    "word": ("activate", {"entry_id": ROSE}, ("word", ROSE, None), "activated", "rejected"),
    "forget a person": ("forget", {"entry_id": OMA}, ("entry", OMA, None), "forgotten", "kept"),
    "forget a word": ("forget", {"entry_id": ROSE}, ("word", ROSE, None), "forgotten", "kept"),
    "forget a reminder": ("forget", {"reminder_id": 7}, ("alarm", None, None), "forgotten", "kept"),
    "step": ("drop", {"step_id": 3}, ("step", FEST, 3), "step_changed", "kept"),
}


@pytest.mark.parametrize("name", list(TARGETS))
@pytest.mark.parametrize("text", ["ja", "nein", "Danke", "late ja", "late nein", "disabled"])
def test_v8_every_answer_to_a_question_has_its_kind_and_numbers(w: World, name: str, text: str) -> None:
    family(w)
    action, target, expected, yes, no = TARGETS[name]
    ask(w, action, **target)
    if text == "disabled":
        w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    outcome = {"ja": yes, "nein": no, "Danke": "dropped", "disabled": "entry_failed"}.get(text, "entry_expired")
    word = "ja" if text == "disabled" else text.removeprefix("late ")
    assert about(w, word, delay=LATE if text.startswith("late") else 0) == (outcome, *expected)


# action -> the target, the table and entry to break, and what is still known without the entry
BROKEN: dict[str, tuple[dict[str, int], str, int, tuple[Any, ...]]] = {
    "forget": ({"entry_id": OMA}, "fact", OMA, ("entry", OMA, None)),
    "drop": ({"step_id": 3}, "plan", FEST, ("step", None, 3)),
    "activate": ({"entry_id": 6}, "plan", 6, ("entry", 6, None)),
}
DAMAGE = {
    "gone": "DELETE FROM {table} WHERE entry_id = {number}",
    "no day": "UPDATE {table} SET {day} = 'gestern' WHERE entry_id = {number}",
    "no text": "UPDATE {table} SET {text} = CAST(x'ff' AS TEXT) WHERE entry_id = {number}",
}


def asked_about_a_damaged_entry(w: World, action: str, how: str) -> None:
    family(w)
    assert add(w.conn, plan()) == 6
    target, table, number, _ = BROKEN[action]
    ask(w, action, **target)
    day, text = ("born_on", "name") if table == "fact" else ("target_on", "title")
    w.conn.execute("PRAGMA ignore_check_constraints = ON")
    w.conn.execute("PRAGMA foreign_keys = OFF")  # the steps stay behind
    w.conn.execute(DAMAGE[how].format(table=table, number=number, day=day, text=text))
    w.conn.execute("PRAGMA foreign_keys = ON")


def reply(w: World, text: str) -> confirm.Answer:
    """`late ja` comes too late, `disabled ja` from a member who is no longer active."""
    if text.startswith("disabled"):
        w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    return confirm.answer(w.conn, M1, text.split(" ")[-1], NOW + (LATE if text.startswith("late") else 0))


OTHERS = {"Danke": "dropped", "Pause": "dropped", "late ja": "entry_expired", "late nein": "entry_expired"}
OTHERS |= {"late Hallo": "dropped", "disabled ja": "entry_failed", "disabled nein": "entry_failed"}
FREE = [(a, t, o) for a in BROKEN for t, o in OTHERS.items()] + [("forget", "nein", "kept"), ("drop", "nein", "kept")]


@pytest.mark.parametrize("how", list(DAMAGE))
@pytest.mark.parametrize(("action", "text", "outcome"), FREE)
def test_v8_a_damaged_entry_locks_nobody_out(w: World, how: str, action: str, text: str, outcome: str) -> None:
    asked_about_a_damaged_entry(w, action, how)
    assert reply(w, text).outcome == outcome
    assert (questions(w), w.conn.in_transaction) == (0, False)
    assert confirm.answer(w.conn, M1, "Danke", NOW).outcome == "none"


@pytest.mark.parametrize("how", list(DAMAGE))
@pytest.mark.parametrize(
    ("action", "text"), [("forget", "ja"), ("drop", "ja"), ("activate", "ja"), ("activate", "nein")]
)
def test_v8_only_the_act_itself_fails_on_a_damaged_entry(w: World, how: str, action: str, text: str) -> None:
    asked_about_a_damaged_entry(w, action, how)
    before = w.reader.execute("SELECT id, status FROM entry").fetchall()
    with pytest.raises((TypeError, ValueError, sqlite3.OperationalError)):
        reply(w, text)
    assert w.reader.execute("SELECT id, status FROM entry").fetchall() == before
    assert (questions(w), w.conn.in_transaction) == (1, False)
    assert confirm.answer(w.conn, M1, "Danke", NOW).outcome == "dropped"
    assert questions(w) == 0


@pytest.mark.parametrize("how", list(DAMAGE))
@pytest.mark.parametrize(("action", "text", "outcome"), FREE)
def test_v8_a_damaged_entry_leaves_what_the_question_knew(
    w: World, how: str, action: str, text: str, outcome: str
) -> None:
    asked_about_a_damaged_entry(w, action, how)
    got = reply(w, text)
    assert (got.about, got.entry_id, got.step_id) == BROKEN[action][3]


def test_v8_nothing_is_done_after_an_error_that_ended_the_transaction(
    w: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = active(w.conn, person())
    ask(w, "forget", entry_id=number)
    real = memory.entry

    def full(conn: sqlite3.Connection, viewer: int, entry_id: int) -> memory.Entry | None:
        monkeypatch.setattr(memory, "entry", real)  # only the first read fails
        conn.execute("ROLLBACK")  # what SQLite does by itself after some errors
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(memory, "entry", full)
    with pytest.raises(sqlite3.OperationalError):
        confirm.answer(w.conn, M1, "ja", NOW)
    assert (status(w, number), questions(w)) == ("active", 1)


def test_v8_the_other_results_of_a_step(w: World) -> None:
    number = active(w.conn, plan(steps=(step("A"), step("B"))))
    ask(w, "move", step_id=2, due_on=TODAY)
    assert about(w, "ja", delay=0) == ("step_changed", "step", number, 2)
    ask(w, "move", step_id=2, due_on=TODAY)
    w.conn.execute("UPDATE question SET new_due = '2027-01-14'")
    assert about(w, "ja") == ("step_past", "step", number, 2)
    ask(w, "done", step_id=2)
    memory.change_step(w.conn, M2, 2, "done", NOW)
    assert about(w, "ja") == ("entry_failed", "step", number, 2)
    ask(w, "done", step_id=3)
    assert about(w, "ja") == ("step_finished", "step", number, 3)


def test_v8_a_numbered_answer_has_its_number_whatever_comes_out(w: World) -> None:
    yes, no, past, word = (add(w.conn, c) for c in (plan(), plan(), plan(target_on=TODAY - timedelta(1)), Word("Rose")))
    ask(w, "forget", entry_id=yes)  # the lost question does not take the place of the answered number
    got = confirm.answer(w.conn, M1, f"ja {no}", NOW)
    assert (got.lost, got.about, got.entry_id) == ("forget", "entry", no)
    assert about(w, f"nein {yes}") == ("rejected", "entry", yes, None)
    assert about(w, f"ja {yes}") == ("not_open", "entry", yes, None)
    assert about(w, f"ja {past}") == ("entry_past", "entry", past, None)
    assert about(w, f"nein {word}") == ("rejected", "word", word, None)
    assert about(w, f"ja {word}") == ("not_open", "word", word, None)
    assert about(w, "ja 999") == ("not_open", "entry", 999, None)


@pytest.mark.parametrize("content", [plan("Geschenk"), Word("Halskette")])
@pytest.mark.parametrize("word", ["ja", "nein"])
def test_v8_a_foreign_private_number_gives_nothing_away_in_any_field(w: World, content: Any, word: str) -> None:
    secret = add(w.conn, content, private=True)
    replies = [dataclasses.asdict(confirm.answer(w.conn, M2, f"{word} {n}", NOW)) for n in (secret, 999)]
    assert [r.pop("entry_id") for r in replies] == [secret, 999]  # only what the person has typed
    assert replies[0] == replies[1]


@pytest.mark.parametrize(
    ("text", "delay", "outcome"),
    [
        ("ja", 1, "saved"),
        ("nein", 1, "discarded"),
        ("Danke", 1, "dropped"),
        ("ja", LATE, "expired"),
        ("two questions", 1, "failed"),
    ],
)
def test_v8_an_answer_to_an_offer_is_about_a_reminder(w: World, text: str, delay: int, outcome: str) -> None:
    say(w, SENTENCE)
    if text == "two questions":
        ask(w, "activate", entry_id=add(w.conn, plan()))
    assert about(w, "ja" if outcome == "failed" else text, delay=delay) == (outcome, "alarm", None, None)


def test_v8_a_saved_answer_has_the_text_of_the_stored_row_and_the_others_have_none(w: World) -> None:
    say(w, SENTENCE)
    got = confirm.answer(w.conn, M1, "ja", NOW + 1)
    ((_, text, due_at),) = w.reminders()
    assert (got.outcome, got.text, got.due_at) == ("saved", text, due_at)
    assert "Zahnarzt" in text and "Zahnarzt" not in repr(got)
    for reply, delay in (("nein", 1), ("Danke", 1), ("ja", LATE)):
        say(w, SENTENCE)
        assert confirm.answer(w.conn, M1, reply, NOW + delay).text is None


def test_v8_an_offer_whose_time_is_over_is_about_a_reminder(w: World) -> None:
    say(w, SENTENCE)
    w.conn.execute("UPDATE pending SET due_at = ?", (NOW,))
    assert about(w, "ja", delay=1) == ("past", "alarm", None, None)


def test_v8_a_message_that_answers_nothing_is_about_nothing(w: World) -> None:
    add(w.conn, plan())
    assert about(w, "ja") == about(w, "Danke") == ("none", None, None, None)


def test_v8_no_number_shows_in_the_repr(w: World) -> None:
    family(w)
    ask(w, "drop", step_id=3)
    got = confirm.answer(w.conn, M1, "ja", NOW)
    assert "entry_id" not in repr(got) and "step_id" not in repr(got)


def test_v8_a_yes_to_an_unseen_plan_is_about_that_plan(w: World) -> None:
    number = add(w.conn, plan())
    assert about(w, f"ja {number}") == ("unseen", "entry", number, None)
    assert status(w, number) == "proposed"
