"""Part V4b, task B3: who gets a message, in which order, and what stands below the reply (plan V4 D6, plan V8 S4)."""

import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, SENTENCE, World, put_row
from llm_world import ScriptedClaude, make_engine
from memory_world import DAY, add, dump, person, plan, seen, step

from moss import brain, chat, chat_facts, chat_plans, cli_text, confirm, memory
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Failed
from moss.cli_text import DROPPED_PREFIX, NOT_YET_TEXT, NOTHING_YET_TEXT, UNDONE_TEXTS, UNKNOWN_TEXT
from moss.memory import Word

UNCLEAR = Reading("unklar", None, None)
OPEN = "Kannst du mich morgen um 15 Uhr an das Paket erinnern?"
PARCEL = Reading("erinnerung", "morgen um 15 Uhr", "das Paket")
INSIDE = "Schnurbelwutz 7351"
STAYS_OPEN = UNDONE_TEXTS["activate"]


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, *script: Any, delay: int = 0, member: int = M1, **options: Any) -> str:
    claude = ScriptedClaude(*script)
    engine = options.pop("engine", None) or make_engine(claude, wall_start=NOW_DT).engine
    now = NOW_DT + timedelta(seconds=delay)
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), now, engine=engine, **options)
    assert w.conn.in_transaction is False
    assert claude.reads >= 0  # loud if Claude was asked although the script says nothing
    return out.text


class Seams:
    """Stand-ins for the empty functions of both files: they note every call and answer what a test sets."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.answers: dict[str, Any] = {}
        self.effects: dict[str, Any] = {}  # functions that run in place of an answer
        for owner, names in (
            (chat_plans, ("claim", "handle", "after", "in_talk", "show_unseen")),
            (chat_facts, ("claim", "handle", "after", "ask_word")),
        ):
            for name in names:
                monkeypatch.setattr(owner, name, self._stand_in(f"{owner.__name__[5:]}.{name}"))

    def _stand_in(self, name: str) -> Any:
        def stand_in(*args: Any) -> Any:
            self.calls.append((name, args))
            if name in self.effects:
                return self.effects[name](*args)
            answer = self.answers.get(name)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return stand_in

    def called(self, *names: str) -> list[str]:
        """The calls so far, in order (only those of `names`, if any), and a fresh start."""
        found = [name for name, _ in self.calls if not names or name in names]
        self.calls.clear()
        return found


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> Seams:
    return Seams(monkeypatch)


PLANS, FACTS = "chat_plans.claim", "chat_facts.claim"


# ---- the saved reminder names its text ------------------------------------------------------------------------------


def test_saved_names_text_day_and_time_as_stored(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "ja", delay=1) == "Gespeichert: „den Zahnarzt“. Ich erinnere dich am Sa, 16.01.2027 um 15:00 Uhr."
    [(_, text, _)] = w.reminders()
    assert text == "den Zahnarzt"


def test_saved_a_yes_typed_while_claude_was_asked_shows_what_it_stored(w: World) -> None:
    """The approved residual: both messages wait in the queue, so the parent has not read the offer when `ja` counts."""
    say(w, OPEN, PARCEL)
    reply = say(w, "ja", delay=1)
    assert reply == "Gespeichert: „das Paket“. Ich erinnere dich am Sa, 16.01.2027 um 15:00 Uhr."
    assert [row[1] for row in w.reminders()] == ["das Paket"]


@pytest.mark.parametrize("text", ["{} und {when}", "%s", "a“ um 9 Uhr: „b"])
def test_saved_the_text_is_put_in_once(w: World, text: str) -> None:
    say(w, f"Erinnere mich morgen um 15 Uhr an {text}")
    assert say(w, "ja", delay=1).startswith(f"Gespeichert: „{text}“. Ich")


# ---- F13: every intent has one owner --------------------------------------------------------------------------------


def test_f13_every_other_intent_has_exactly_one_owner() -> None:
    reading = {intent: Reading(intent, None, None) for intent in brain.INTENTS}
    sent: Any = SimpleNamespace(texts=("x",))
    wishes = [i for i in brain.INTENTS if i != "erinnerung"]
    wishes = [
        i for i in wishes if isinstance(brain.outcome_of(brain.NoReminder(), reading[i], sent, NOW_DT), brain.Wish)
    ]
    owned = [*chat_plans.INTENTS, *chat_facts.INTENTS]
    assert sorted(owned) == sorted(wishes) and len(set(owned)) == len(owned) == 9
    assert set(chat.OWNERS) == set(owned)


@pytest.mark.parametrize("intent", sorted(chat.OWNERS))
def test_f13_f30_the_owner_gets_the_whole_message_and_the_pieces_as_typed(w: World, seams: Seams, intent: str) -> None:
    message = "Das Basteln machen wir am Freitag um 16 Uhr.\n" + "Bitte bringt Kuchen mit. " * 40
    owner = "chat_plans.handle" if intent in chat_plans.INTENTS else "chat_facts.handle"
    seams.answers[owner] = "Antwort"
    assert say(w, message, Reading(intent, "am Freitag um 16 Uhr", "Das Basteln")) == "Antwort"
    [args] = [args for name, args in seams.calls if name.endswith("handle")]
    conn, member, text, now, engine, send_now, wish = args
    assert (conn, member, text, now, send_now) == (w.conn, M1, message, NOW, None)
    assert isinstance(engine, brain.Engine) and wish.intent == intent
    assert wish.text == (None if intent in brain.NO_PIECES else "Das Basteln")
    assert seams.called(PLANS, FACTS, "chat_plans.handle", "chat_facts.handle") == [PLANS, FACTS, owner]


# ---- F12: nothing Claude says changes anything ----------------------------------------------------------------------


@pytest.mark.parametrize("intent", brain.INTENTS)
@pytest.mark.parametrize("text", ["das Basteln", "ja", "ja 1"])
def test_f12_no_intent_changes_anything_without_a_yes(w: World, intent: str, text: str) -> None:
    number = add(w.conn, plan())
    assert number == 1
    # "asking" only says that moss has asked for a name just now
    tables = ('INTO "pending"', "INTO pending", 'INTO "asking"')
    before = [line for line in dump(w.conn) if not any(table in line for table in tables)]
    say(w, f"Mach bitte am Freitag um 16 Uhr {text} fertig", Reading(intent, "am Freitag um 16 Uhr", text))
    after = [line for line in dump(w.conn) if not any(table in line for table in tables)]
    assert after == before
    assert (len(w.pending()) == 1) == (intent == "erinnerung" and text != "ja 1")  # a number near the time: a question


# ---- F36: who is asked, in which order ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "asked"),
    [
        (OPEN, [PLANS, FACTS]),
        (SENTENCE, [PLANS, FACTS]),
        ("Hilfe", [PLANS, FACTS]),
        ("Vergiss das Laternenfest", [PLANS, FACTS]),
        ("erledigt 37", [PLANS, FACTS]),
        ("ja", [PLANS, FACTS]),  # moss may have asked for a name: then it does not go to Claude (plan V9, D4)
        ("Nein!", [PLANS, FACTS]),
        ("ok", [PLANS]),
        ("Okay.", [PLANS]),
        *((word, []) for word in ("erledigt", "gemacht", "Pause", "stopp", "Weiter", "später", "später 2 Stunden")),
    ],
)
def test_f36_each_file_gets_every_message_that_is_not_answered(
    w: World, seams: Seams, message: str, asked: list[str]
) -> None:
    say(w, message, UNCLEAR)
    assert seams.called(PLANS, FACTS) == asked


def test_f36_a_yes_to_an_offer_or_a_numbered_yes_is_nobody_elses(w: World, seams: Seams) -> None:
    number = add(w.conn, plan())
    say(w, SENTENCE)
    seams.called()
    say(w, "ja", delay=1)
    say(w, f"ja {number}", delay=2)
    say(w, "ja 99", delay=3)
    assert seams.called(PLANS, FACTS) == []


@pytest.mark.parametrize("owner", [PLANS, FACTS])
def test_f36_a_message_that_is_taken_goes_no_further(w: World, seams: Seams, owner: str) -> None:
    seams.answers[owner] = "Übernommen."
    assert say(w, OPEN) == "Übernommen."  # no script: Claude is not asked
    assert seams.called() == ([PLANS] if owner == PLANS else [PLANS, FACTS])
    assert w.pending() == []


@pytest.mark.parametrize("owner", [PLANS, FACTS])
def test_f36_an_empty_answer_is_an_answer(w: World, seams: Seams, owner: str) -> None:
    seams.answers[owner] = ""
    assert say(w, OPEN) == ""


@pytest.mark.parametrize("word", ["ok", "okay"])
def test_f36_ok_goes_to_the_plans_first_and_settles_a_reminder_only_if_they_leave_it(
    w: World, seams: Seams, word: str
) -> None:
    put_row(w.conn, 1, NOW - 10)
    seams.answers[PLANS] = "Welche Nummer?"
    assert say(w, word) == "Welche Nummer?"
    assert w.reader.execute("SELECT count(*) FROM receipt").fetchone() == (0,)
    seams.answers[PLANS] = None
    assert say(w, word, delay=1).startswith("Erledigt: ")
    assert w.reader.execute("SELECT count(*) FROM receipt").fetchone() == (1,)


@pytest.mark.parametrize("word", ["erledigt", "gemacht"])
def test_f36_done_settles_a_reminder_at_once(w: World, seams: Seams, word: str) -> None:
    put_row(w.conn, 1, NOW - 10)
    seams.answers[PLANS] = seams.answers[FACTS] = "Übernommen."
    assert say(w, word).startswith("Erledigt: ")
    assert seams.called() == []


@pytest.mark.parametrize(
    ("message", "asked"),
    # `ok` and `erledigt` can be the reply to "Ist das richtig?" about a name (plan V9, F33)
    [("ok", [PLANS, FACTS]), ("erledigt", [FACTS]), ("später", []), ("Weiter", []), (OPEN, [PLANS, FACTS])],
)
def test_f36_after_a_dropped_offer_nothing_is_settled(w: World, seams: Seams, message: str, asked: list[str]) -> None:
    put_row(w.conn, 1, NOW - 10)
    say(w, SENTENCE)
    seams.called()
    assert say(w, message, UNCLEAR, delay=1).startswith(DROPPED_PREFIX)
    assert seams.called(PLANS, FACTS) == asked
    assert w.reader.execute("SELECT count(*) FROM receipt").fetchone() == (0,)


def test_f36_a_dropped_offer_is_told_also_if_the_message_is_taken(w: World, seams: Seams) -> None:
    say(w, SENTENCE)
    seams.answers[PLANS] = "Übernommen."
    assert say(w, "denk 14", delay=1) == DROPPED_PREFIX + "Übernommen."


@pytest.mark.parametrize("name", [PLANS, FACTS])
def test_f36_an_error_in_a_claim_goes_to_the_app(w: World, seams: Seams, name: str) -> None:
    seams.answers[name] = RuntimeError(INSIDE)
    with pytest.raises(RuntimeError):
        say(w, OPEN)


# ---- F46: the access ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("released", [False, True])
def test_f46_both_files_get_the_access_with_or_without_a_release_and_the_function_that_sends(
    w: World, seams: Seams, released: bool
) -> None:
    engine = make_engine(ScriptedClaude(UNCLEAR), released=released, wall_start=NOW_DT).engine
    sent: list[str] = []
    say(w, OPEN, engine=engine, send_now=sent.append)
    for _, args in [call for call in seams.calls if call[0] in (PLANS, FACTS)]:
        assert args[:4] == (w.conn, M1, OPEN, NOW) and args[4] is engine
        args[5]("Moment")
    assert sent == ["Moment", "Moment"]


def test_the_owner_gets_the_time_after_the_wait_and_the_function_that_sends(w: World, seams: Seams) -> None:
    claude = ScriptedClaude(Reading("vorhaben", None, None), wall_cost=20.0)
    world = make_engine(claude, wall_start=NOW_DT)
    claude.wall = world.wall
    sent: list[str] = []
    seams.answers["chat_plans.handle"] = "Antwort"
    assert say(w, OPEN, engine=world.engine, send_now=sent.append) == "Antwort"
    [args] = [args for name, args in seams.calls if name == "chat_plans.handle"]
    assert args[3] == NOW + 20
    args[5]("Moment")
    assert sent == ["Moment"]


@pytest.mark.parametrize("owner", [PLANS, FACTS])
def test_a_claim_gets_the_message_in_one_spelling(w: World, seams: Seams, owner: str) -> None:
    say(w, "Vergiss Mia\u2019s Pa\u0308ckchen", UNCLEAR)
    [args] = [args for name, args in seams.calls if name == owner]
    assert args[2] == "Vergiss Mia's P\u00e4ckchen"


def test_f46_without_an_access_there_is_none(w: World, seams: Seams) -> None:
    chat.respond(w.conn, M1, Inbound(CLI_LOCAL, OPEN), NOW_DT)
    assert [args[4:] for name, args in seams.calls if name in (PLANS, FACTS)] == [(None, None)] * 2


# ---- "Der Vorschlag bleibt offen." ----------------------------------------------------------------------------------


def asked_about(w: World, content: Any) -> int:
    number = add(w.conn, content)
    assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    return number


def test_open_the_line_stands_if_nobody_takes_the_message(w: World, seams: Seams) -> None:
    asked_about(w, plan())
    assert say(w, "Wie geht es dir?", UNCLEAR, delay=1) == f"{STAYS_OPEN}\n{UNKNOWN_TEXT}"


@pytest.mark.parametrize("owner", [PLANS, FACTS])
def test_open_the_line_goes_if_somebody_takes_the_message(w: World, seams: Seams, owner: str) -> None:
    asked_about(w, plan())
    seams.answers[owner] = "Übernommen."
    assert say(w, "nur bis Freitag", delay=1) == "Übernommen."


def test_open_a_word_is_no_proposal(w: World) -> None:
    asked_about(w, Word("Quimbel"))
    assert say(w, "Wie geht es dir?", UNCLEAR, delay=1) == UNKNOWN_TEXT


def test_open_another_lost_question_is_told_also_if_the_message_is_taken(w: World, seams: Seams) -> None:
    number = add(w.conn, plan())
    memory.activate(w.conn, M1, number, NOW)
    assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=number)
    seams.answers[PLANS] = "Übernommen."
    assert say(w, "plan 1", delay=1) == "Nichts vergessen.\nÜbernommen."


def test_open_a_numbered_yes_to_a_word_does_not_hide_another_open_proposal(w: World) -> None:
    word = add(w.conn, Word("Quimbel"))
    asked_about(w, plan())
    assert say(w, f"ja {word}", delay=1).startswith(f"{STAYS_OPEN}\n")


# ---- the fourth place: one addition below a yes or no ----------------------------------------------------------------


def test_after_both_are_asked_and_at_most_one_adds(w: World, seams: Seams) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“."
    [plans, facts] = seams.calls
    assert (plans[0], facts[0]) == ("chat_plans.after", "chat_facts.after") and plans[1] == facts[1]
    conn, member, answered, now = plans[1]
    assert (conn, member, now) == (w.conn, M1, NOW)
    assert (answered.outcome, answered.entry_id) == ("activated", number)
    seams.called()
    seams.answers["chat_facts.after"] = "Zusatz V9."
    assert say(w, f"nein {add(w.conn, plan('Fasching'))}").endswith("“ plane ich nicht ein.\nZusatz V9.")
    seams.called()
    seams.answers["chat_plans.after"] = "Zusatz V8."
    assert say(w, f"ja {seen(w.conn, add(w.conn, plan('Ausflug')))}") == "Eingeplant: „Ausflug“.\nZusatz V8."
    assert seams.called() == ["chat_plans.after"]


@pytest.mark.parametrize("case", ["expired", "forgotten", "step", "word", "past"])
def test_after_comes_with_every_kind_of_answer_about_an_entry(w: World, seams: Seams, case: str) -> None:
    seams.answers["chat_plans.after"] = "Zusatz."
    number = add(w.conn, Word("Quimbel") if case == "word" else plan())
    if case in ("forgotten", "step"):
        memory.activate(w.conn, M1, number, NOW)
    if case == "forgotten":
        confirm.ask(w.conn, M1, "forget", NOW, entry_id=number)
    elif case == "step":
        found = memory.entry(w.conn, M1, number)
        assert found is not None
        confirm.ask(w.conn, M1, "done", NOW, step_id=found.content.steps[0].id)  # type: ignore[union-attr]
    elif case == "expired":
        confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    message = f"ja {number}" if case == "past" else "ja"
    if case == "word":
        confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
    delay = {"expired": 700, "past": 60 * DAY}.get(case, 1)
    assert say(w, message, delay=delay).endswith("\nZusatz.")


@pytest.mark.parametrize("plans_too", [False, True])
def test_after_an_error_of_the_second_file_does_not_hide_the_stored_yes(
    w: World, seams: Seams, plans_too: bool, caplog: pytest.LogCaptureFixture
) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    seams.answers["chat_facts.after"] = RuntimeError(INSIDE)
    if plans_too:
        seams.answers["chat_plans.after"] = RuntimeError(INSIDE)
    with caplog.at_level(logging.DEBUG):
        assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“."
    assert w.reader.execute("SELECT status FROM entry WHERE id = ?", (number,)).fetchone() == ("active",)
    assert "RuntimeError" in caplog.text and INSIDE not in caplog.text


def test_after_is_not_for_a_reminder_unless_it_is_forgotten(w: World, seams: Seams) -> None:
    """With a reminder goes a word that was called a name, so `chat_facts` has to hear of it (part V9)."""
    seams.answers["chat_plans.after"] = "Zusatz."
    put_row(w.conn, 1, None)
    confirm.ask(w.conn, M1, "forget", NOW, reminder_id=1)
    assert say(w, "ja", delay=1) == cli_text.FORGOTTEN_TEXT
    assert "chat_facts.after" in seams.called() and "chat_plans.after" not in seams.called()
    seams.answers["chat_facts.after"] = "Zusatz."
    say(w, SENTENCE, delay=2)
    assert "Zusatz" not in say(w, "ja", delay=3)
    say(w, SENTENCE, delay=4)
    assert "Zusatz" not in say(w, "nein", delay=5)


def test_after_forgetting_both_are_asked_whatever_the_plans_say(w: World, seams: Seams) -> None:
    seams.answers["chat_plans.after"] = "Zusatz V8."
    for facts, reply in ((None, "Zusatz V8."), ("Zusatz V9.", "Zusatz V9.")):
        seams.answers["chat_facts.after"] = facts
        confirm.ask(w.conn, M1, "forget", NOW, entry_id=add(w.conn, plan()))
        seams.calls.clear()
        assert say(w, "ja", delay=1) == f"{cli_text.FORGOTTEN_TEXT}\n{reply}"
        assert seams.called().count("chat_facts.after") == 1


def test_after_the_yes_to_a_fact_both_are_asked_whatever_the_plans_say(w: World, seams: Seams) -> None:
    """A change can take a name out, and then the ten minutes of `chat_facts` begin (part V9)."""
    seams.answers["chat_plans.after"] = "Zusatz V8."
    for facts, reply in ((None, "Zusatz V8."), ("Zusatz V9.", "Zusatz V9.")):
        seams.answers["chat_facts.after"] = facts
        number = add(w.conn, person())
        seams.calls.clear()
        assert say(w, f"ja {number}", delay=1).endswith(f"\n{reply}")
        assert seams.called().count("chat_facts.after") == 1


def test_after_an_error_never_hides_the_stored_yes_and_logs_only_its_type(
    w: World, seams: Seams, caplog: pytest.LogCaptureFixture
) -> None:
    number = seen(w.conn, add(w.conn, plan()))
    seams.answers["chat_plans.after"] = RuntimeError(INSIDE)
    seams.answers["chat_facts.after"] = "Zusatz V9."
    with caplog.at_level(logging.DEBUG):
        assert say(w, f"ja {number}") == "Eingeplant: „Laternenfest“.\nZusatz V9."
    assert w.reader.execute("SELECT status FROM entry WHERE id = ?", (number,)).fetchone() == ("active",)
    assert "RuntimeError" in caplog.text and INSIDE not in caplog.text


# ---- a yes to a proposal nobody has seen in full ---------------------------------------------------------------------


def unseen(monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    answer = confirm.Answer("unseen", None, "activate", about="entry", entry_id=number)
    monkeypatch.setattr(confirm, "answer", lambda *_: answer)


def test_unseen_the_whole_proposal_is_shown(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    number = add(w.conn, plan())
    unseen(monkeypatch, number)
    shown = chat_plans.plan_text(w.conn, M1, number, NOW)
    assert shown is not None
    assert say(w, f"ja {number}") == f"{cli_text.UNSEEN_TEXT}\n{shown}"


def test_unseen_nothing_left_to_show_and_an_error(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    number = add(w.conn, plan(target_on=NOW_DT.date() - timedelta(days=1), steps=(step(due_on=NOW_DT.date()),)))
    unseen(monkeypatch, number)
    assert chat_plans.plan_text(w.conn, M1, number, NOW) is None
    assert say(w, f"ja {number}") == cli_text.ENTRY_PAST_TEXT

    def fails(*_: Any) -> Any:
        raise RuntimeError(INSIDE)

    monkeypatch.setattr(chat_plans, "plan_text", fails)
    with caplog.at_level(logging.DEBUG):
        assert say(w, f"ja {number}") == cli_text.ENTRY_FAILED_TEXT
    assert "RuntimeError" in caplog.text and INSIDE not in caplog.text


def test_a_numbered_yes_to_a_plan_whose_day_is_over_says_so(w: World) -> None:
    number = add(w.conn, plan())
    assert say(w, f"ja {number}", delay=60 * DAY) in (cli_text.ENTRY_PAST_TEXT, cli_text.NOT_OPEN_TEXT)
    late = add(w.conn, plan("Fasching"), now=NOW + 28 * DAY)
    assert chat_plans.plan_text(w.conn, M1, late, NOW + 28 * DAY) is None
    assert say(w, f"ja {late}", delay=28 * DAY) == cli_text.ENTRY_PAST_TEXT


# ---- the question about an unknown word ------------------------------------------------------------------------------

UNKNOWN_WORDS = "Bringt Schnurbel morgen Kuchen mit, oder Quimbel? Schnurbel!"


@pytest.mark.parametrize(
    ("message", "script", "words", "question_open"),
    [
        (UNKNOWN_WORDS, UNCLEAR, ("Schnurbel", "Quimbel"), False),
        (UNKNOWN_WORDS, Failed("net"), ("Schnurbel", "Quimbel"), False),
        (UNKNOWN_WORDS, "no JSON", ("Schnurbel", "Quimbel"), False),
        (UNKNOWN_WORDS, Reading("vorhaben", None, None), ("Schnurbel", "Quimbel"), False),
        (OPEN, PARCEL, (), True),
        (OPEN, Reading("vorhaben", None, None), (), False),
        ("Erinnere mich bald an Schnurbel", UNCLEAR, ("Schnurbel",), True),
    ],
)
def test_word_the_unknown_words_come_once_as_typed_and_whether_a_question_is_open(
    w: World, seams: Seams, message: str, script: Any, words: tuple[str, ...], question_open: bool
) -> None:
    seams.answers["chat_facts.ask_word"] = "Ist das ein Name?"
    seams.answers["chat_plans.handle"] = NOT_YET_TEXT
    assert say(w, message, script).endswith("\nIst das ein Name?")
    [args] = [args for name, args in seams.calls if name == "chat_facts.ask_word"]
    assert args == (w.conn, M1, words, question_open, NOW, message)


@pytest.mark.parametrize("message", [SENTENCE, "Hilfe", "Wann ist die Impfung von Mia?", "erledigt", "ja", "👍"])
def test_word_nobody_is_asked_about_a_message_that_did_not_pass_the_filter(
    w: World, seams: Seams, message: str
) -> None:
    say(w, message, UNCLEAR)
    assert ("chat_facts.ask_word" in seams.called()) == (message == "ja")  # a bare `ja` goes to Claude as before


def test_word_not_while_a_talk_is_running_and_not_if_the_message_was_taken(w: World, seams: Seams) -> None:
    seams.answers["chat_plans.in_talk"] = True
    say(w, UNKNOWN_WORDS, UNCLEAR)
    assert "chat_facts.ask_word" not in seams.called()
    seams.answers["chat_plans.in_talk"] = False
    say(w, UNKNOWN_WORDS, UNCLEAR)
    assert "chat_facts.ask_word" in seams.called()
    seams.answers[PLANS] = "Übernommen."
    say(w, UNKNOWN_WORDS)
    assert "chat_facts.ask_word" not in seams.called()


@pytest.mark.parametrize("name", ["chat_plans.in_talk", "chat_facts.ask_word"])
def test_word_an_error_costs_only_the_question(
    w: World, seams: Seams, name: str, caplog: pytest.LogCaptureFixture
) -> None:
    seams.answers[name] = RuntimeError(INSIDE)
    with caplog.at_level(logging.DEBUG):
        assert say(w, OPEN, PARCEL).endswith("Richtig? Antworte ja oder nein.")
    assert len(w.pending()) == 1
    assert "RuntimeError" in caplog.text and INSIDE not in caplog.text


def test_word_the_unknown_words_are_in_no_repr(w: World) -> None:
    engine = make_engine(ScriptedClaude(UNCLEAR), wall_start=NOW_DT).engine
    got = brain.understand(UNKNOWN_WORDS, NOW_DT, engine, lambda: ((), ()))
    assert got.unknown == ("Schnurbel", "Quimbel") and "Schnurbel" not in repr(got)


def test_word_a_question_the_owner_of_a_wish_has_asked_counts_as_open(w: World, seams: Seams) -> None:
    """Else `ja` would answer the word and not the wish (Security, round 2)."""
    number = add(w.conn, plan())
    memory.activate(w.conn, M1, number, NOW)

    def asks(*_: Any) -> str:
        assert confirm.ask(w.conn, M1, "forget", NOW, entry_id=number)
        return "Soll ich „Laternenfest“ vergessen?"

    seams.effects["chat_facts.handle"] = asks
    say(w, OPEN, Reading("vergessen", None, "das Paket"))
    [args] = [args for name, args in seams.calls if name == "chat_facts.ask_word"]
    assert args[3] is True
    assert say(w, "ja", delay=1) == cli_text.FORGOTTEN_TEXT


def test_word_a_question_of_the_other_parent_does_not_count(w: World, seams: Seams) -> None:
    assert confirm.ask(w.conn, M2, "activate", NOW, entry_id=add(w.conn, plan()))
    say(w, OPEN, UNCLEAR)
    [args] = [args for name, args in seams.calls if name == "chat_facts.ask_word"]
    assert args[3] is False


# ---- a call that fails leaves nothing behind -------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize(
    "name",
    [
        *(PLANS, FACTS, "chat_plans.handle", "chat_facts.handle", "chat_plans.after", "chat_facts.after"),
        *("chat_facts.ask_word", "chat_plans.show_unseen"),
    ],
)
def test_a_call_that_fails_leaves_no_question_and_no_transaction(
    w: World, seams: Seams, monkeypatch: pytest.MonkeyPatch, name: str, raw: bool
) -> None:
    first, second = (seen(w.conn, add(w.conn, plan(title))) for title in ("Laternenfest", "Fasching"))

    def fails(*_: Any) -> Any:
        assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=second)
        if raw:
            w.conn.execute("BEGIN IMMEDIATE")
        raise RuntimeError(INSIDE)

    seams.effects[name] = fails
    message, script = OPEN, UNCLEAR
    if name.endswith("handle"):
        script = Reading("vorhaben" if name == "chat_plans.handle" else "vergessen", None, None)
    if name.endswith("after"):
        message = f"ja {first}"
    if name.endswith("show_unseen"):
        message = f"ja {first}"
        with monkeypatch.context() as m:
            unseen(m, first)
            assert say(w, message) == cli_text.ENTRY_FAILED_TEXT
    elif name in (PLANS, FACTS) or name.endswith("handle"):
        with pytest.raises(RuntimeError, match=INSIDE):
            say(w, message, script)
    else:
        say(w, message, script)
    assert name in seams.called()
    assert w.conn.in_transaction is False
    assert w.reader.execute("SELECT count(*) FROM question").fetchone() == (0,)
    seams.effects.clear()
    say(w, "ja", UNCLEAR, delay=1)
    assert w.reader.execute("SELECT status FROM entry WHERE id = ?", (second,)).fetchone() == ("proposed",)


@pytest.mark.parametrize("text", ["xyz", "Erinnere mich an den Zahnarzt"])
def test_a_locked_database_costs_no_reply_that_stores_nothing(
    w: World, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    """Another process begins to write right after `answer`: whether something waits is only read."""
    [free] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT)
    real = confirm.answer

    def then_locked(*args: Any) -> confirm.Answer:
        answered = real(*args)
        w.reader.execute("BEGIN IMMEDIATE")
        return answered

    monkeypatch.setattr(confirm, "answer", then_locked)
    w.conn.execute("PRAGMA busy_timeout = 0")
    [locked] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT)
    assert w.reader.in_transaction is True
    w.reader.execute("ROLLBACK")
    assert locked == free and free.text


def test_an_offer_stays_if_the_question_about_a_word_fails(w: World, seams: Seams) -> None:
    number = add(w.conn, plan())

    def fails(*_: Any) -> Any:
        assert confirm.ask(w.conn, M1, "activate", NOW, entry_id=number)
        raise RuntimeError(INSIDE)

    seams.effects["chat_facts.ask_word"] = fails
    say(w, OPEN, PARCEL)
    assert say(w, "ja", delay=1).startswith("Gespeichert: „das Paket“.")


# ---- the empty files ------------------------------------------------------------------------------------------------


def test_empty_nobody_claims_adds_or_asks_and_every_place_exists(w: World) -> None:
    before = dump(w.conn)
    for owner in (chat_plans, chat_facts):
        assert owner.claim(w.conn, M2, "plan", NOW, None, None) is None
        assert owner.after(w.conn, M2, confirm.Answer("activated", None), NOW) is None
    assert chat_plans.handle(w.conn, M2, "x", NOW, None, None, brain.Wish("vorhaben", None, None)) == NOT_YET_TEXT
    nothing = chat_facts.handle(w.conn, M2, "x", NOW, None, None, brain.Wish("wissen zeigen", None, None))
    assert nothing == NOTHING_YET_TEXT
    assert chat_plans.in_talk(M2, NOW) is False
    assert chat_plans.end_talk(M2) is chat_facts.stop_asking(w.conn, M2) is None
    assert chat_facts.ask_word(w.conn, M2, (), False, NOW) is None
    assert dump(w.conn) == before
