"""Part W12-2: `Feedback: …`, for both parents. Each case was seen red once with its fault built in.

Anna is M1, Jonas is M2. 2027: 2 February is a Tuesday. Looked at are the answers, what the owner reads and the bytes
of the file.
"""

import logging
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, World
from llm_world import ScriptedClaude
from local_world import Small
from memory_world import person
from test_agenda import add, at
from test_protocol import DAY
from test_settling import Claude, Home
from test_signal_chat import Chat, chat  # noqa: F401 - the fixture

from moss import admin, cli_text, feedback, local, protocol, protocol_file, receipt, scheduler
from moss.brain import Reading
from moss.claude import Failed

FIRST = feedback.NOTED_TEXT + feedback.WHO_READS_TEXT
ASKS = "Soll ich deine Nachricht davor dazulegen?"
# Nobody understands it without Claude: moss offers to keep it as a thought, and that question has to be over first.
ODD = "Mika braucht irgendwas mit Turnschuhen glaub ich"
ODD_THERE = "KIND_1 braucht irgendwas mit Turnschuhen glaub ich"


class Room(Home):
    @property
    def path(self) -> Path:
        return protocol_file.feedback_path_of(self.w.path)

    @property
    def bytes(self) -> str:
        return self.path.read_bytes().decode("utf-8", errors="ignore")

    def later(self, text: str, minutes: int = 1, member: int = M1, claude: ScriptedClaude | None = None) -> str:
        self.now += minutes * 60
        return self.say(text, member=member, claude=claude)

    def odd(self, minutes: int = 20, member: int = M1) -> None:
        """Nobody has understood this, and nothing waits any more."""
        assert "Soll ich es mir als Gedanken merken?" in self.later(ODD, minutes, member)
        self.later("nein", member=member)

    def owner(self, *args: str) -> str:
        """What the program behind `mossd reports` and `mossd status` prints."""
        parsed = admin.build_parser().parse_args(["--db", str(self.w.path), *args])
        return admin._run(parsed)


def in_time(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner's program has the clock of this world."""
    real = protocol_file.datetime

    class Clock(real):  # type: ignore[misc, valid-type]
        @classmethod
        def now(cls, tz: object = None) -> object:
            return real.fromtimestamp(room.now, tz)  # type: ignore[arg-type]

    monkeypatch.setattr(protocol_file, "datetime", Clock)


@pytest.fixture
def room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Room]:
    w = World(tmp_path)
    room = Room(w)
    protocol._left_out.clear()
    feedback._last.clear()
    feedback._offered.clear()
    for name, role in (("Anna Muster", "parent"), ("Jonas Muster", "parent"), ("Mika", "child")):
        add(w, person(name, nicknames=(), role=role, born_on=None))
    room.now = int(at("02-02 09:12:34").timestamp())
    in_time(room, monkeypatch)
    yield room
    w.close()


def test_which_sentence_is_feedback(room: Room) -> None:
    for text, kept in (
        ("Feedback: Termin wird nicht richtig erkannt", "Termin wird nicht richtig erkannt"),
        ("feedback termin wird nicht richtig erkannt", "termin wird nicht richtig erkannt"),
        ("Rückmeldung: am Freitag um 9 kam nichts", "am Freitag um 9 kam nichts"),
        ("Fedback:zu viele Fragen", "zu viele Fragen"),
        ("Feedback zum Wochenbriefing, viel zu lang", "zum Wochenbriefing, viel zu lang"),
        ("Feedbak zu viele Fragen", "zu viele Fragen"),
        ("Feedback\nDas Briefing ist lang\nund kam zweimal", "Das Briefing ist lang\nund kam zweimal"),
    ):
        assert (found := feedback.meant(text, room.now)) is not None and (found.kind, found.text) == ("say", kept), text
    for text in (
        "Feedback vom Elterngespräch am Freitag um 9 abholen",
        "Feedback an die Lehrerin schicken",
        "Feedback zu Mikas Referat war gut",
        "Feedback Elternabend ausfüllen",
        "Feedback Kita morgen",
        "Feedback von Jonas zur Einladung war gut",
        "Feedback Elternbeirat trifft sich Montag",
        "Rückmeldung Klassenfahrt abgeben",
        "Rückbildung: Kurs bezahlen",
        "Erinnere mich morgen um 9 an das Feedback",
        "Kopf leeren: Feedback, Turnbeutel",
    ):
        assert feedback.meant(text, room.now) is None, text
    assert room.say("Feedback:") == room.say("Feedback: …") == feedback.WHAT_TEXT and not room.path.exists()
    long = room.say("Feedback: " + "zu lang " * 200)
    assert "1000 Zeichen, deins hat 1599" in long and not room.path.exists()


def test_both_parents_and_nobody_learns_of_the_other(room: Room) -> None:
    assert room.say("Feedback") == feedback.NOTHING_TEXT
    assert room.say("Feedback: Termin von Mika wird nicht erkannt") == FIRST
    assert room.later("Feedback: Briefing zu lang") == feedback.NOTED_TEXT
    assert room.say("Feedback", member=M2) == feedback.NOTHING_TEXT
    assert room.later("Feedback: zu viele Fragen", member=M2) == FIRST
    jonas = room.say("Feedback", member=M2)
    assert "Nummer 1, Di, 02.02. 09:14: „zu viele Fragen“" in jonas and "Briefing" not in jonas
    assert room.later("Feedback: Antwort zu lang") == feedback.NOTED_TEXT
    anna = room.say("Feedback")
    assert "Nummer 3" in anna and "„Termin von KIND_1 wird nicht erkannt“" in anna and "Fragen" not in anna
    assert room.path.stat().st_mode & 0o777 == 0o600 and "Mika" not in room.bytes
    # to delete: only the own one
    assert room.say("Feedback löschen 3", member=M2) == feedback.NO_SUCH_TEXT.format(n=3)
    assert room.say("Feedback löschen 1", member=M2) == feedback.DELETED_TEXT.format(n=1)
    assert "zu viele Fragen" not in room.bytes and room.say("Feedback") == anna
    assert room.later("Feedback: noch eins", member=M2) == feedback.NOTED_TEXT  # who reads it is said once
    # the protocol goes without it, and says so only if there is some
    assert room.say("Protokoll aus") == protocol.OFF_TEXT + protocol.FEEDBACK_STAYS_TEXT
    room.say("Feedback löschen 1", member=M2)
    assert room.say("Protokoll aus", member=M2) == protocol.OFF_TEXT
    assert room.say("Feedback") == anna


def test_an_open_question_stays_open_and_a_yes_is_for_it(room: Room) -> None:
    asked = room.say("Erinnere mich morgen um 15 Uhr an das Paket")
    assert asked.startswith("Soll ich dich")
    assert room.later("Feedback: du fragst zu viel") == FIRST  # and no question of its own
    assert room.later("ja").startswith("Gut, ich erinnere dich") and "Paket" not in room.bytes
    room.later(ODD, 20)
    assert ASKS not in room.later("Feedback: das meine ich")
    assert "als Gedanken" not in room.later("nein") and "Turnschuhe" not in room.bytes
    # nothing is open: then a yes is for the question about the feedback, if it comes at once
    room.odd()
    assert ASKS in room.later("Feedback: verstehst du nicht")
    room.later("Erinnere mich morgen um 16 Uhr an den Kuchen")
    assert room.later("ja").startswith("Gut, ich erinnere dich") and "Turnschuhe" not in room.bytes
    # one of ten minutes ago is over
    room.odd()
    assert ASKS in room.later("Feedback: verstehst du nicht")
    assert room.later("ja", 11) not in (feedback.BESIDE_TEXT, feedback.NOT_BESIDE_TEXT)
    assert "Turnschuhe" not in room.bytes
    # and after a reminder it is for nothing of moss's own
    room.odd()
    assert ASKS in room.later("Feedback: verstehst du nicht")
    scheduler.add_reminder(room.conn, M1, "Brot", datetime.fromtimestamp(room.now + 60, scheduler.TZ))
    room.round.run(room.now + 60)
    assert "Brot" in room.sent[-1][2] and room.later("ja", 2) != feedback.BESIDE_TEXT
    assert "Turnschuhe" not in room.bytes
    # in a pause too, and it goes on
    room.later("Pause", 20)
    assert room.later("Feedback: gut so").startswith(feedback.NOTED_TEXT)
    assert room.later("Weiter") == cli_text.RESUMED_TEXT


def test_the_message_before_is_laid_beside_only_after_a_yes(room: Room) -> None:
    for answer, said, is_there in (
        ("nein", feedback.NOT_BESIDE_TEXT, False),
        ("später", feedback.NOT_BESIDE_TEXT, False),
        ("ja", feedback.BESIDE_TEXT, True),
    ):
        room.odd()
        assert room.later("Feedback: das meine ich").endswith(feedback.MAY_I_TEXT.format(text=ODD_THERE))
        assert room.later(answer) == said
        assert (ODD_THERE in room.bytes) == is_there
        assert ASKS not in room.later("Feedback: und noch etwas")  # once for each message
    assert "„das meine ich“, mit der Nachricht davor" in room.say("Feedback")
    # older than half an hour it is none any more, and neither is one that the other parent has written
    room.odd()
    assert ASKS not in room.later("Feedback: viel später", 31)
    room.odd(member=M2)
    assert ASKS not in room.later("Feedback: das war Jonas")


def test_nothing_goes_to_claude(room: Room) -> None:
    claude = ScriptedClaude(Reading("erinnerung", "morgen um 9 Uhr", "die Turnschuhe"))
    room.say(ODD, claude=claude)
    assert claude.reads == 1  # the door is open, so silence below means something
    room.later("nein")
    silent = ScriptedClaude()
    for text in ("Feedback: Mika fehlt", "ja", "Feedback", "Feedback:", "Feedback löschen 1", "Rückmeldung: hm"):
        room.later(text, claude=silent)
    assert silent.reads == 0
    down = ScriptedClaude(Failed("net"))
    room.later("Mika braucht noch irgendwas glaub ich", 20, claude=down)
    assert room.later("Feedback: heute geht nichts", claude=down).startswith(feedback.NOTED_TEXT)
    assert "nicht verstanden, Claude war nicht erreichbar" in room.owner("reported")
    # and it is no thought, no plan and no entry of the protocol
    room.say("Protokoll an")
    room.later("Feedback: Girlande")
    assert "Girlande" not in protocol_file.path_of(room.w.path).read_bytes().decode("utf-8", errors="ignore")
    assert "Girlande" not in room.w.path.read_bytes().decode("utf-8", errors="ignore")
    assert "Girlande" not in room.say("Was weißt du?")


def test_what_is_nobodys_business_is_neither_asked_about_nor_hinted_at(room: Room) -> None:
    """The line of the owner is the same as if there had been no message at all."""
    room.say("Feedback: ohne etwas davor")
    small = Small()
    small.ill = ("schreit",)
    local.use(local.Model(small.path))
    for text in (
        "Mika hat morgen um 9 einen Termin beim Kinderarzt",
        "Mika schreit seit Tagen jede Nacht stundenlang",
        "Merk dir privat: Zelten buchen",
        "Geschenk für Jonas besorgen",
    ):
        room.later(text, 20)
        room.later("nein")
        assert ASKS not in room.later("Feedback: so nicht"), text
    small.close()
    said = room.owner("reported")
    assert said.count("Nachricht davor: nichts bekannt") == 5 and said.count("Nachricht davor") == 5
    for word in ("Kinderarzt", "schreit", "Zelten", "Geschenk", "Arzt"):
        assert word not in room.bytes
    room.odd()
    assert ASKS in room.later("Feedback: so nicht")  # it does ask


def test_the_owner_reads_it_without_names_and_shares_only_what_may_go(room: Room) -> None:
    assert room.owner("feedback") == "" and room.owner("reported") == "Nichts gemeldet.\n"
    room.odd(0)
    room.now -= 60
    room.later("Feedback: Mika wird nicht erkannt")
    room.later("ja")
    room.later("Feedback: der Kinderarzt von Mika wird nicht eingetragen", member=M2)
    room.later("Feedback: das Geschenk für Jonas steht im Briefing", 20)
    for text in ("Protokoll an", "Erinnere mich morgen um 9 an das Paket", "melden", "ja"):
        room.later(text)
    assert room.owner("feedback").startswith("3 in den letzten acht Wochen, 3 neu.")
    whole = room.owner("reported")
    parts = whole.split("\n\n")
    assert [part.split(",")[0] for part in parts[1:4]] == ["Nummer 3", "Nummer 2", "Nummer 1"]
    assert [protocol_file.CONFIDENTIAL in part for part in parts[1:4]] == [True, True, False]
    assert "„der Kinderarzt von KIND_1 wird nicht eingetragen“" in parts[2]
    assert parts[3].startswith("Nummer 1, Di, 02.02. 09:13, Version 0.0.0\n„KIND_1 wird nicht erkannt“\n")
    assert "von niemandem verstanden, eine Frage gestellt. Antwort: „Da komme ich nicht mit." in parts[3]
    assert f"Sie lautete: „{ODD_THERE}“" in parts[3]
    assert parts[4] == protocol_file.REPORTED_HEAD and "Paket" in parts[5]
    assert not any(name in whole for name in ("Mika", "Jonas", "Anna"))
    shared = room.owner("reported", "--share")
    assert "Kinderarzt" not in shared and "Geschenk" not in shared and "Paket" in shared
    assert "Nummer 1," in shared and "Vertraulich und hier ausgelassen: 2" in shared
    assert ", nichts neu." in room.owner("feedback")
    room.later("Feedback: eins noch")
    assert room.owner("feedback").startswith("4 in den letzten acht Wochen, 1 neu.")


def test_after_eight_weeks_it_is_gone_and_the_file_of_the_protocol_is_as_before(room: Room) -> None:
    room.say("Protokoll an")
    schema = "SELECT sql FROM sqlite_master"
    with sqlite3.connect(protocol_file.path_of(room.w.path)) as file:
        before = file.execute(schema).fetchall()
    room.say("Feedback: Girlande")
    start = room.now
    room.round.run(start + 56 * DAY - 60)
    assert "Girlande" in room.bytes
    room.round.run(start + 56 * DAY + 60)
    assert "Girlande" not in room.bytes and room.path.exists()
    # the version before this part empties a protocol in which it finds a table that it does not know
    assert file.execute(schema).fetchall() == before and "feedback" not in str(before)
    file.close()
    assert room.say("Protokoll") == protocol.EMPTY_TEXT
    # damaged: nobody could delete anything in it any more
    room.path.write_bytes(b"Girlande" * 999)
    assert room.say("Feedback: hm") == feedback.FAILED_TEXT
    assert room.say("Feedback") == feedback.UNREADABLE_TEXT
    room.round.run(room.now)
    assert room.path.read_bytes() == b"" and room.say("Feedback: hm") == FIRST


def test_an_error_is_said_and_costs_nothing_else(
    room: Room, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("Fehler bei Girlande")

    ask = "Erinnere mich morgen um 9 an die Girlande"
    with monkeypatch.context() as patch:
        patch.setattr(protocol_file, "_opened_feedback", broken)
        assert room.say("Feedback: Girlande") == feedback.FAILED_TEXT
        assert room.say(ask).startswith("Soll ich dich")
    with monkeypatch.context() as patch:  # who cannot tell whether it is confidential says that it is
        patch.setattr(protocol, "is_confidential", broken)
        assert room.say("Feedback: Girlande") == FIRST
    assert protocol_file.CONFIDENTIAL in room.owner("reported")
    assert "feedback not written: RuntimeError" in caplog.text and "Girlande" not in caplog.text
    [one] = protocol_file.feedback_of(room.conn, M1, room.now)
    meant = feedback.meant("Feedback: Girlande", room.now)
    room.later("Kuchen backen vielleicht irgendwann", 20)
    assert "Girlande" not in f"{one!r}{meant!r}" and "Kuchen" not in repr(feedback._last)


def test_without_any_name_of_the_family_it_works_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    room = Room(World(tmp_path))
    room.now = int(at("02-02 09:12:34").timestamp())
    in_time(room, monkeypatch)
    room.say("irgendwas mit Turnschuhen glaub ich", claude=Claude())
    room.later("nein")
    said = room.later("Feedback: der Anruf unter 0170 1234567 wird nicht erkannt")
    assert said.startswith(FIRST) and ASKS in said and "1234567" not in room.bytes
    assert room.later("ja") == feedback.BESIDE_TEXT
    assert "Turnschuhen" in room.owner("reported")
    room.w.close()


def test_the_small_model_is_named(room: Room) -> None:
    text = "denk dran die Bücherei wartet morgen um 9 Uhr auf mich"
    small = Small()
    small.read = {text: ("erinnerung", "morgen um 9 Uhr", "die Bücherei")}
    local.use(local.Model(small.path))
    assert room.say(text).startswith("Soll ich dich")
    room.say("Feedback: gut")
    small.close()
    assert "vom kleinen Sprachmodell verstanden, eine Frage gestellt. Antwort: „Soll ich dich am …" in (
        room.owner("reported")
    )


def test_one_of_yesterday_is_taken_over_signal(chat: Chat) -> None:  # noqa: F811
    assert "Danke, ist notiert." in chat.say("01-16 08:00", "Feedback: Briefing zu lang", sent="01-15 22:00")
    assert "Soll ich dich" not in chat.say("01-16 08:01", "Erinnere mich morgen um 9 an Brot", sent="01-15 22:01")


def test_parents_learn_of_it_where_they_look(room: Room) -> None:
    assert f"Klappt etwas nicht: {feedback.EXAMPLE}\n" in room.say("Hilfe")
    assert "Feedback: …" in cli_text.WELCOME_TEXT
    room.later(ODD)
    assert "Feedback: …" in room.later(ODD)
    assert receipt.last_reply(M1) is not None
