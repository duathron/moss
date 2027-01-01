"""Part W9-3: the voluntary protocol. Each case was seen red once with its fault built in.

Anna is M1 and has it on, Jonas is M2. 2027: 2 February is a Tuesday. Looked at are the answers and the bytes of the
file.
"""

import json
import logging
import re
import sqlite3
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from llm_world import ScriptedClaude
from local_world import Small
from memory_world import person, plan, rhythm, step, stock
from test_agenda import add, at, d, propose
from test_settling import Claude, Home
from test_sundays import ask as ask_only
from test_sundays import begin

from moss import (
    admin,
    backup,
    chat_ask,
    chat_kind,
    chat_match,
    chat_over,
    chat_plans,
    cli_text,
    confirm,
    keep,
    late,
    local,
    memory,
    protocol,
    protocol_file,
    receipt,
    settling,
    store,
    sundays,
)
from moss.brain import Proposal, Reading
from moss.claude import Failed
from moss.memory import Gathered

DAY = 86400


class Desk(Home):
    @property
    def path(self) -> Path:
        return protocol_file.path_of(self.w.path)

    @property
    def bytes(self) -> str:
        return self.path.read_bytes().decode("utf-8", errors="ignore")

    def notes(self, member: int = M1) -> list[tuple[Any, ...]]:
        """(who has understood, asked back, message, answer), the oldest first."""
        with sqlite3.connect(self.path) as file:
            sql = "SELECT by, asked, text, reply FROM note WHERE member_id = ? ORDER BY number"
            found = file.execute(sql, (member,)).fetchall()
        file.close()
        return found

    def noted(self, text: str, **more: Any) -> tuple[Any, ...]:
        """The entry of this message. A minute later than the last one: no question of another case waits."""
        self.now += 3600
        return self.noted_at_once(text, **more)

    def noted_at_once(self, text: str, **more: Any) -> tuple[Any, ...]:
        before = len(self.notes())
        self.say(text, **more)
        notes = self.notes()
        assert len(notes) == before + 1, text
        return notes[-1]


LEFT_OUT = ("", 0, None, None)


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[Desk]:
    w = World(tmp_path)
    home = Desk(w)
    protocol._left_out.clear()
    for name, role in (("Anna Muster", "parent"), ("Jonas Muster", "parent"), ("Mika", "child")):
        add(w, person(name, nicknames=(), role=role, born_on=None))
    home.now = int(at("02-02 09:12:34").timestamp())
    yield home
    w.close()


@pytest.fixture
def on(desk: Desk) -> Desk:
    assert desk.say("Protokoll an") == protocol.ON_TEXT
    return desk


def test_it_is_off_until_a_parent_wants_it_and_only_for_that_parent(desk: Desk) -> None:
    desk.say("Quark und Pfannkuchen")
    assert desk.say("Protokoll").startswith(protocol.IS_OFF_TEXT)
    assert desk.say("melden").startswith(protocol.REPORT_OFF_TEXT) and desk.say("nein")
    assert desk.say("Protokoll aus") == protocol.OFF_TEXT and not desk.path.exists()
    said = desk.say("protokoll an, bitte!")
    for word in (
        "Uhrzeit",
        "Antwort",
        "7 Tage",
        "Gesundheit, Privates, Geschenke für einen von euch und was dir gefehlt hat",
        "technisch lesen",
        "Umschriebene Gesundheit und Geschenke",
    ):
        assert word.casefold() in said.casefold()
    assert desk.path.stat().st_mode & 0o777 == 0o600
    assert desk.say("Protokoll") == protocol.EMPTY_TEXT
    desk.say("Erinnere mich morgen um 9 an das Paket", member=M2)
    desk.say("Erinnere mich morgen um 9 an die Post")
    assert (len(desk.notes(M1)), desk.notes(M2)) == (1, []) and "Paket" not in desk.bytes
    # nothing tells Jonas that Anna has one, and his numbers begin at 1
    assert desk.say("Protokoll", member=M2).endswith(protocol.IS_OFF_TEXT)
    desk.say("Protokoll an", member=M2)
    desk.say("Erinnere mich morgen um 9 an das Paket", member=M2)
    assert "Nummer 1," in desk.say("Protokoll", member=M2) and "Post" not in desk.say("Protokoll", member=M2)
    number = add(desk.w, plan("Sommerfest", steps=(step("Girlande suchen"), step("Salat machen"))))
    for n, command, back in ((1, "Protokoll an", "Protokoll aus"), (2, "Protokoll aus", "Protokoll an")):
        assert "erledigt" in desk.say(f"erledigt {number + n}")
        desk.say(command)
        assert desk.say("zurück").endswith(f"so: {back}")  # not the step from before
    desk.say("Protokoll an")
    path = desk.path
    path.rename(path.with_name("weg"))
    assert desk.say("Protokoll").endswith(protocol.IS_OFF_TEXT)  # who has it on stands only there


def test_what_the_small_model_takes_for_health_is_left_out(on: Desk) -> None:
    text = "Mika schreit seit Tagen jede Nacht stundenlang"
    assert on.noted(text) != LEFT_OUT
    small = Small()
    small.ill = ("schreit",)
    local.use(local.Model(small.path))
    assert local.here().health(text) and on.noted(text) == LEFT_OUT
    small.close()


def test_an_entry_says_who_has_understood_and_has_placeholders(on: Desk) -> None:
    offered = on.noted("Erinnere mich morgen um 9 an den Kuchen für Mika")
    assert offered[:3] == ("code", 0, "Erinnere mich morgen um 9 an den Kuchen für KIND_1")
    assert "den Kuchen für KIND_1" in offered[3]
    assert on.noted("Erinnere mich an die Bücherei")[:2] == ("code", 1)
    odd = "Mika braucht irgendwas mit Turnschuhen glaub ich"
    assert on.noted(odd)[:3] == ("nobody", 0, "KIND_1 braucht irgendwas mit Turnschuhen glaub ich")
    claude = ScriptedClaude(Reading("erinnerung", "morgen um 9 Uhr", "die Turnschuhe"))
    assert on.noted(odd, claude=claude)[0] == "claude"
    assert claude.reads == 1  # the door is open, so silence below means something
    asleep = ScriptedClaude(Failed("net"))
    assert on.noted(odd, claude=asleep)[0] == "down"
    on.noted("Erinnere mich morgen um 9 an " + "die sehr lange Liste und " * 60)
    assert all(len(text) <= 1000 and len(reply) <= 300 for _, _, text, reply in on.notes())
    with sqlite3.connect(on.path) as file:
        assert {at % 60 for (at,) in file.execute("SELECT at FROM note")} == {0}
    file.close()
    silent = ScriptedClaude()
    for text in ("Protokoll", "melden 3", "ja", "melden"):
        on.say(text, claude=silent)
    assert silent.reads == 0 and len(on.notes()) == 6  # what is about the protocol goes nowhere, not into it either
    assert "Mika" not in on.bytes and "Turnschuhen" in on.bytes
    # only the answer is about health: the filter blocks it, and the harmless question goes with it
    put_row(on.conn, 99, None, text="Zahnarzt Muster")
    on.conn.execute("UPDATE reminder SET due_at = ? WHERE id = 99", (on.now + 9 * DAY,))
    assert "Zahnarzt" in on.say("Was weißt du über Erinnerungen?") and on.notes()[-1] == LEFT_OUT


def test_nothing_private_gets_in_on_any_way(on: Desk) -> None:
    """Every way on which something private stands in a message or an answer, and beside it one that is not private."""
    w = on.w
    days = {"target_on": d("02-20"), "steps": (step("Segelschuhe bestellen", due_on=d("02-04")),)}
    secret = add(w, plan("Segelkurs", occasion="Segelkurs", note="Hafen anrufen", **days), private=True)
    add(w, plan("Sommerfest", occasion="Sommerfest", steps=(step("Girlande suchen", due_on=d("02-05")),)))
    w.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'own', ?, ?)", (M1, on.now))
    w.conn.execute("INSERT INTO appointment (calendar_id, day, at, title) VALUES (1, '2027-02-06', '10:00', 'Töpfern')")
    ways = [
        "Mika hat Fieber und Husten",
        "Geschenk für Jonas besorgen",
        "Kopf leeren: Streit mit der Chefin, Rückengymnastik mit Jonas",
        "ja",
        "plane geheim Ballonfahrt am 3. März",
        "Erinnere mich morgen um 9 heimlich an die Ballonfahrt",
        "Merk dir privat: Zelten buchen",
        "Was weißt du?",
        "Was weißt du über Vorhaben?",
        "zeig",
        f"zeig {secret}",
        "zeig Gedanken",
        "Was ist am Samstag?",
        "Was ist diese Woche?",
        "Was ist mit dem Streit?",
        "Was weißt du über Segelkurs?",
        "Segelschuhe sind bestellt",
        "Vergiss Segelkurs",
        "Land unter",
        "Ich bin Donnerstag bis Freitag weg",
        "Erinnere mich morgen um 9 an die Segelschuhe",
        "ruf morgen im Hafen an",
    ]
    seen = 0
    for text in ways:
        on.now += 60
        reply = on.say(text)
        words = ("Segel", "Hafen", "Töpfern", "Streit", "gymnastik", "Ballon", "Zelten", "Fieber", "Geschenk")
        is_private = any(word in f"{text}\n{reply}" for word in words) or text in ("ja", "Was weißt du?")
        seen += is_private
        assert not is_private or on.notes()[-1] == LEFT_OUT, (text, reply)
    assert seen >= 18  # else the ways do not lead there any more
    for word in ("Segel", "Hafen", "Töpfern", "Streit", "gymnastik", "Ballon", "Zelten", "Fieber", "Geschenk", "Jonas"):
        assert word not in on.bytes, word
    assert "ausgelassen" in on.say("Protokoll") and "ausgelassen" in on.say("melden 1")
    # not taken up, because moss had asked meanwhile: then no thought is stored, and the message is private all the same
    crossed = {"knew": late.Knew(on.now - 5, lambda at: at, lambda number: None)}
    on.say("Erinnere mich morgen um 9 an das Paket")
    assert "Fernweh" in on.say("Kopf leeren: Fernweh", **crossed) and on.notes()[-1] == LEFT_OUT
    # said again without the word that made it private; a name in common tells nothing
    assert on.noted("Was weißt du über das Zelten?") == LEFT_OUT
    named = on.noted("Erinnere mich morgen um 9 an den Ausweis von Jonas")
    assert named[2] is not None and "Ausweis" in named[2]
    # beside all that an ordinary message is still written down
    assert on.noted("Erinnere mich morgen um 9 an das Paket")[2] == "Erinnere mich morgen um 9 an das Paket"


def test_what_becomes_a_thought_later_is_taken_out_again(on: Desk) -> None:
    on.say("Das mit dem Dings und dem Regal")
    assert on.notes()[-1][0] == "nobody"
    on.say("nein")
    assert [bool(note[2]) for note in on.notes()] == [True, True]
    on.say("Irgendwas mit dem Keller und dem Schimmel")
    assert "Schimmel" in on.bytes
    on.say("melden")
    on.say("Irgendwas mit dem Keller und dem Schimmel")
    on.say("ja")
    assert "Schimmel" not in on.bytes and "Regal" in on.bytes
    assert on.notes()[-1] == LEFT_OUT and on.notes()[-2] == ("nobody", 0, None, None)  # it counts, without its text


def test_a_name_that_only_the_other_parent_has_given_leaves_no_placeholder(on: Desk) -> None:
    text = "Erinnere mich morgen um 9 an die Laterne"
    assert "Laterne" in on.noted(text)[2]
    number = memory.propose(on.conn, memory.Word("Laterne"), created_by=M2, private=True, health=False, now=on.now)
    assert number is not None
    memory.reject(on.conn, M2, number, on.now)
    assert on.noted(text) == LEFT_OUT
    assert on.noted("Erinnere mich morgen um 9 an die Kinderlaterne")[2] is not None  # not inside a word


def test_after_seven_days_it_is_gone_also_if_nobody_writes(on: Desk) -> None:
    on.say("Erinnere mich morgen um 9 an die Girlande")
    on.say("Erinnere mich morgen um 9 an das Paket")
    on.say("melden")
    assert on.say("ja") == protocol.REPORTED_TEXT.format(n=2)
    start = on.now
    on.round.run(start + 7 * DAY - 60)
    assert "Girlande" in on.bytes
    on.round.run(start + 7 * DAY + 60)
    assert "Girlande" not in on.bytes and "Paket" in on.bytes
    on.round.run(start + 56 * DAY - 60)
    assert "Paket" in on.bytes
    on.round.run(start + 56 * DAY + 60)
    assert "Paket" not in on.bytes
    # the clock was wrong: it is two days earlier in truth
    on.now = start + 60 * DAY
    on.say("Erinnere mich morgen um 9 an die Girlande")
    on.round.run(on.now - 2 * DAY)
    assert "Girlande" not in on.bytes and on.say("Protokoll") == protocol.EMPTY_TEXT


def test_off_deletes_the_own_entries_and_reports_at_once(on: Desk) -> None:
    on.say("Protokoll an", member=M2)
    on.say("Erinnere mich morgen um 9 an das Paket", member=M2)
    for thing in ("die Girlande", "den Quark"):
        on.say(f"Erinnere mich morgen um 9 an {thing}")
        on.say("melden")
        on.say("ja") if thing == "die Girlande" else None
    assert "Girlande" in on.bytes and "Quark" in on.bytes
    assert on.say("Protokoll aus") == protocol.OFF_TEXT
    assert "Girlande" not in on.bytes and "Quark" not in on.bytes and "Paket" in on.bytes
    assert on.say("Protokoll") == protocol.IS_OFF_TEXT and len(on.notes(M2)) == 1


def test_only_a_yes_to_this_very_question_reports(on: Desk) -> None:
    def reported() -> int:
        return protocol_file.reported_text(on.w.path, datetime.fromtimestamp(on.now, UTC)).count("Nachricht:")

    ask = "Erinnere mich morgen um 9 an das Paket"
    on.say("Protokoll an", member=M2)
    on.say("Erinnere mich morgen um 9 an die Post", member=M2)  # number 1 of the other parent
    on.say("nein", member=M2)
    on.say(ask)
    # the open question about the reminder is over, and the yes does not save it
    shown = on.say("melden")
    assert f"Nachricht: „{ask}“" in shown and shown.endswith("Soll ich Nummer 1 melden?")
    assert reported() == 0
    assert on.say("nein") == protocol.NOT_REPORTED_TEXT and reported() == 0
    on.say("melden 1")
    assert on.say("Ja!") == protocol.REPORTED_TEXT.format(n=1)
    assert reported() == 1 and on.w.reminders() == [] and on.w.pending() == []
    assert on.say("melden 1") == protocol.ALREADY_TEXT.format(n=1)
    assert on.say("melden 77") == protocol.NO_ENTRY_TEXT.format(n=77)
    # a yes to another question reports nothing, also if that came after the preview
    on.say("Die Post ist da")
    on.say("melden 2")
    on.say(ask)
    on.say("ja")
    assert reported() == 1 and len(on.w.reminders()) == 1
    # moss has written by itself in between, or has started anew, or the yes was written before the question
    on.say("melden 2")
    receipt.note_text(M1, receipt.LastText("daily", on.now + 1, 2))  # also with a number
    on.now += 2
    on.say("ja")
    on.say("melden 2")
    receipt.begin(on.now)
    on.say("ja")
    on.now += 60
    on.say("melden 2")
    on.say("ja", knew=late.Knew(on.now - 5, lambda at: at, lambda number: None))
    on.say("melden 2")
    on.now += 601
    on.say("ja")
    assert reported() == 1


def test_the_reported_cases_on_the_device_do_not_say_who(
    on: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    on.say("Protokoll an", member=M2)
    now = int(datetime.now(UTC).timestamp())
    receipt.begin(now - 60)  # the clock of the program is the real one
    for member, thing in ((M1, "die Girlande"), (M2, "das Paket")):
        on.now = now - 60
        on.say(f"Erinnere mich morgen um 9 an {thing}", member=member)
        on.say("melden", member=member)
        on.say("ja", member=member)
        on.say("Erinnere mich morgen um 9 an den Quark", member=member)

    def read() -> str:
        monkeypatch.setattr(sys, "argv", ["moss-admin", "--db", str(on.w.path), "reported"])
        assert admin.main() == 0
        return capsys.readouterr().out

    said = read()
    assert "Girlande" in said and "Paket" in said and "Quark" not in said
    for hint in (str(M1), str(M2), "Anna", "Jonas", "Nummer"):
        assert hint not in said
    on.say("Protokoll aus")
    on.say("Protokoll aus", member=M2)
    assert read() == f"{protocol_file.NOTHING_REPORTED_TEXT}\n"


def test_a_fault_costs_no_answer_and_logs_no_text(
    on: Desk, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    ask = "Erinnere mich morgen um 9 an die Girlande"
    good = on.say(ask)
    on.path.chmod(0o644)
    assert on.say(ask).endswith(good) and on.say("Protokoll aus").endswith(protocol.FAILED_TEXT)
    assert on.say("Protokoll") == protocol.UNREADABLE_TEXT
    on.path.chmod(0o600)

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError(f"Fehler bei {ask}")

    for place, name in ((protocol.thinking, "gift_for"), (protocol.only_own, "of")):
        with monkeypatch.context() as patch:
            patch.setattr(place, name, broken)
            assert on.say(ask).endswith(good)
    on.path.write_bytes(b"Girlande" * 999)
    assert on.say(ask).endswith(good)
    on.round.run(on.now)  # nobody could delete anything in it any more
    assert on.path.read_bytes() == b"" and on.say("Protokoll").endswith(protocol.IS_OFF_TEXT)
    assert "protocol not written: RuntimeError" in caplog.text and "Girlande" not in caplog.text


def test_the_database_the_backup_and_the_sums_know_nothing_of_it(desk: Desk) -> None:
    on = desk
    spoken = late.Spoken(on.conn, on.now)
    before = spoken._everything(M1)
    ask = "Schreibst du das mit dem Dings"
    for n, text in enumerate(
        ("Protokoll an", ask, "nein", "Protokoll", "melden 1", "ja", "Protokoll aus", "Protokoll an")
    ):
        on.now += 1
        assert spoken.begin(M1, n + 1, on.now, on.now)
        on.say(text)
    assert spoken._everything(M1) == before
    on.say(ask)
    with sqlite3.connect(on.path) as file:
        assert file.execute("SELECT count(*) FROM note").fetchone() == (1,)
    file.close()
    dump = "\n".join(on.conn.iterdump())
    image = backup.image_of(on.w.path).decode("utf-8", errors="ignore")
    for word in ("Dings", "Protokoll", "taking_part"):
        assert word not in image and word not in dump.replace(json.dumps(ask), "")
    assert {row[1] for row in on.conn.execute("PRAGMA table_info(pilot_count)")} == {"week", "what", "n"}


def test_only_the_commands_are_taken(on: Desk) -> None:
    for text in ("Protokoll vom Elternabend abheften", "Mika in der Kita krank melden", "bei der Post melden um 9"):
        said = on.say(text)
        assert "Protokoll ist" not in said and "Nummer" not in said, text
    on.say("Die Post ist da")
    for text in ("Protokoll", "zeig mir mein Protokoll", "Protokoll zeigen", "Protokoll an?"):
        assert on.say(text).startswith("Dein Protokoll\n\nNamen sind ersetzt."), text
    for text in ("melden", "Melde das bitte", "melden Nr. 4"):
        assert "Soll ich Nummer 4 melden?" in on.say(text), text
    assert on.say("Hilfe").endswith(cli_text.HELP_TEXT) and "Protokoll an" in cli_text.HELP_ALL_TEXT
    assert on.say("Protokoll löschen") == protocol.OFF_TEXT


def appointment(on: Desk, title: str, day: str = "2027-03-20") -> None:
    """In the own calendar of Anna."""
    on.conn.execute(
        "INSERT OR IGNORE INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'own', ?, ?)", (M1, on.now)
    )
    on.conn.execute("INSERT INTO appointment (calendar_id, day, at, title) VALUES (1, ?, '10:00', ?)", (day, title))


def waiting(on: Desk, text: str) -> None:
    """A reminder of Anna that comes in nine days."""
    put_row(on.conn, 99, None, text=text)
    on.conn.execute("UPDATE reminder SET due_at = ? WHERE id = 99", (on.now + 9 * DAY,))


def test_a_present_without_a_word_for_it(on: Desk) -> None:
    for text in (
        "die Armbanduhr für Jonas zum Geburtstag",
        "Konzertkarten für Papa",
        "die Karten für Mika und Jonas",
        "Mikas Geschenk",
    ):
        assert on.noted(f"Erinnere mich morgen um 9 an {text}") == LEFT_OUT, text
    assert on.noted("Erinnere mich morgen um 9 an die Armbanduhr") == LEFT_OUT
    # only the answer tells it
    waiting(on, "Blumen für Jonas")
    assert "Blumen" in on.say("Was weißt du über Erinnerungen?") and on.notes()[-1] == LEFT_OUT
    # what moss offers to both parents is no present
    assert "für euch beide" in on.noted("plane Sommerfest am 5. Juli")[3]


def test_a_private_word_in_a_sentence_of_moss_locks_nothing(on: Desk) -> None:
    for title in ("Nachhilfe", "Übersicht Finanzen", "Antwort Vermieter", "Sprechstunde", "Merkblatt Steuer"):
        appointment(on, title)
    for text in (
        "Mika braucht irgendwas mit Turnschuhen glaub ich",
        "Der Bus kommt jetzt 10 Minuten früher",
        "Die Regenjacke muss ich noch umtauschen",
        "Wer bringt morgen Mika?",
    ):
        noted = on.noted(text)
        assert noted[0] == "nobody" and cli_text.UNKNOWN_TEXT in noted[3], text
    assert on.noted("Erinnere mich morgen um 9 an das Paket")[3].endswith("“ erinnern?")
    # the word of the parent counts, and so does what moss quotes
    assert on.noted("Erinnere mich morgen um 9 an die Nachhilfe") == LEFT_OUT
    protocol._left_out.clear()
    waiting(on, "Schreibe Hilfe für eine Übersicht.")
    assert "Schreibe Hilfe" in on.say("Was weißt du über Erinnerungen?") and on.notes()[-1] == LEFT_OUT


def test_an_answer_with_the_number_and_a_later_mean_the_report(on: Desk) -> None:
    def ask(word: str) -> str:
        on.now += 3600
        on.say("Wer bringt morgen Mika?")
        number = len(on.notes())
        assert f"Soll ich Nummer {number} melden?" in on.say("melden")
        return on.say(word.format(n=number, other=number + 1)).replace(f"Nummer {number}", "Nummer N")

    put_row(on.conn, 99, on.now + 3000, text="die Mülltonne")
    assert ask("später") == protocol.NO_YES_OR_NO_TEXT and on.conn.execute("SELECT * FROM receipt").fetchall() == []
    assert ask("nein {n}") == protocol.NOT_REPORTED_TEXT
    assert ask("ja {n}") == protocol.REPORTED_TEXT.format(n="N")
    assert ask("ja {other}") == f"{protocol.PASSED_TEXT}\n{cli_text.NOT_OPEN_TEXT}"


def test_the_offer_to_keep_a_thought_comes_back(on: Desk) -> None:
    odd = "Irgendwas mit dem Keller und dem Regal"
    once_more = protocol.ONCE_MORE_TEXT.format(thoughts=f"„{odd}“")
    for word, said in (
        ("nein", protocol.NOT_REPORTED_TEXT),
        ("später", protocol.NO_YES_OR_NO_TEXT),
        ("ja", protocol.REPORTED_TEXT.format(n=3)),
    ):
        assert "als Gedanken merken?" in on.say(odd)
        for command in ("melden", "melden 1", "melden"):  # looked at another one in between
            assert "Soll ich Nummer" in on.say(command)
        assert on.say(word) == f"{said}\n{once_more}"
        assert keep.thoughts(on.conn, M1) == ()
    on.say("ja")
    assert [one.text for one in keep.thoughts(on.conn, M1)] == [odd]
    assert on.say("melden 3") == protocol.ALREADY_TEXT.format(n=3)  # an old offer does not come up again


def test_what_was_forgotten_or_becomes_private_later(on: Desk) -> None:
    secret = add(on.w, plan("Segelkurs", steps=(step("Segelschuhe bestellen"),)), private=True)
    on.say(f"Vergiss {secret}")
    assert "ergessen" in on.say("ja")
    assert on.noted("Erinnere mich morgen um 9 an die Segelschuhe") == LEFT_OUT
    for text in ("das ist vertraulich", "das bleibt unter uns"):
        assert on.noted(f"Erinnere mich morgen um 9 an die Bohrmaschine, {text}") == LEFT_OUT
        protocol._left_out.clear()
    for thing in ("Töpfern", "Paket"):
        on.say(f"Erinnere mich morgen um 9 an das {thing}")
    on.say("melden")
    on.say("ja")
    on.say("Wer bringt morgen Mika?")
    assert "Töpfern" in on.bytes
    appointment(on, "Nachhilfe")  # moss offers help in its answer, that is no reason
    appointment(on, "Töpfern")
    appointment(on, "Paket")
    on.say("Danke")
    assert on.notes()[-2][2] == "Wer bringt morgen KIND_1?"
    assert "Töpfern" not in on.bytes and "Paket" in on.bytes  # reported: the parent has said yes to exactly that


def test_a_private_reminder_is_nowhere_in_it_whenever_it_became_private(on: Desk) -> None:
    def go(*texts: str) -> None:
        for text in texts:
            on.now += 60
            on.say(text)

    def is_in(word: str) -> bool:
        """In the file, and still a day later: does a new message about it get in?"""
        there, on.now = word in on.bytes, on.now + 2 * DAY
        protocol._left_out.clear()
        return there or on.noted(f"Was weißt du über {word}?") != LEFT_OUT

    on.say("Protokoll an", member=M2)
    on.say("Was ist mit den Blumen?", member=M2)
    # reported, saved, and only then private. The one beside it is not
    for thing in ("das Paket", "die Blumen"):
        go(f"Erinnere mich am 20.3. um 9 an {thing}", "melden", "ja")
    for thing in ("das Paket", "die Blumen"):
        go(f"Erinnere mich am 20.3. um 9 an {thing}", "ja")
    assert "Blumen" in protocol_file.reported_text(on.w.path, datetime.fromtimestamp(on.now, UTC))
    go("das ist privat")
    reported = protocol_file.reported_text(on.w.path, datetime.fromtimestamp(on.now, UTC))
    assert "Paket" in reported and "Blumen" not in reported
    with sqlite3.connect(on.path) as file:  # what is left of it goes after seven days, not after eight weeks
        assert file.execute("SELECT count(*) FROM note WHERE reported_at IS NOT NULL").fetchone() == (1,)
    file.close()
    assert not any("Blumen" in f"{note[2:]}" for note in on.notes()) and "Blumen" in on.notes(M2)[0][2]
    assert is_in("Paket")
    on.conn.execute("UPDATE reminder SET done_at = ?, outcome = 'sent' WHERE text = 'die Blumen'", (on.now,))
    on.say("Protokoll aus", member=M2)
    assert not is_in("Blumen")
    # it was offered only, or it is for the other parent
    go("Erinnere mich am 20.3. um 9 an die Kette")
    assert "Kette" in on.bytes
    go("das ist privat")
    assert "Kette" not in on.bytes
    go("nein")
    [jonas] = [one.id for one in memory.entries(on.conn, M1, "fact", "active") if "Jonas" in memory.label(one.content)]
    on.conn.execute("INSERT INTO person_member VALUES (?, ?)", (jonas, M2))
    go("Erinnere Jonas am 20.3. um 9 an die Trommel, das bleibt unter uns", "ja")
    assert on.conn.execute("SELECT member_id FROM reminder WHERE private AND from_member = ?", (M1,)).fetchall() == [
        (M2,)
    ]
    assert not is_in("Trommel")
    # moss was started anew, an old line is still there, and the next message forgets the reminder
    [number] = [one.id for one in memory.own_reminders(on.conn, M1) if one.private]
    go(f"Vergiss Erinnerung {number}")
    protocol._compared.clear()
    with sqlite3.connect(on.path) as file:
        file.execute(
            "UPDATE note SET text = 'Wo sind die Blumen?', reply = '' WHERE member_id = ?1 "
            "AND (number = 1 OR number = (SELECT max(number) FROM note WHERE member_id = ?1))",
            (M1,),
        )
    file.close()
    go("ja")
    assert memory.private_reminders(on.conn, M1) == {"die Trommel, das bleibt unter uns"} and "Blumen" not in on.bytes


def test_a_reported_entry_goes_only_with_the_saved_reminder_that_it_is_about(on: Desk) -> None:
    def reported(member: int = M1) -> list[str]:
        with sqlite3.connect(on.path) as file:
            sql = "SELECT text FROM note WHERE member_id = ? AND reported_at IS NOT NULL ORDER BY number"
            found = [text for (text,) in file.execute(sql, (member,))]
        file.close()
        return found

    def go(*texts: str, member: int = M1) -> None:
        for text in texts:
            on.now += 60
            on.say(text, member=member)

    on.say("Protokoll an", member=M2)
    school, flowers, lamp, clock = (
        "Bis wann ist die Kita am Montag zu?",
        "Wo sind die Blumen?",
        "Wo ist die Lampe?",
        "Hast du die Uhr?",
    )
    for text in (school, flowers, lamp, clock):
        for member in (M1, M2):
            go(text, "melden", "ja", member=member)
    go("Wo ist die Kita?")
    everything = [school, flowers, lamp, clock]
    assert reported() == reported(M2) == everything and on.notes()[-1][2] == "Wo ist die Kita?"
    private = "Erinnere mich am 20.3. um 9 an {}, nur für mich"
    # one word in common, only offered and then saved: the ordinary entry goes, the reported one stays
    go(private.format("das Gespräch in der Kita"), "nein")
    assert reported() == everything and "Wo ist die Kita?" not in [note[2] for note in on.notes()]
    go(private.format("das Gespräch in der Kita"), "ja", private.format("die Uhr an der Lampe"), "ja")
    assert reported() == [school, flowers, clock]  # "Uhr" is no topic beside "Lampe"
    # about exactly this: not for an offer, but for its yes, though the text was known before
    go(private.format("die Blumen"))
    assert reported() == [school, flowers, clock]
    go("nein", private.format("die Blumen"), "ja")
    assert reported() == [school, clock]
    for thing in ("den Termin mit der Uhr", "das Abholen"):  # not all of it, and nothing that it could be about
        go(private.format(thing), "ja")
        assert reported() == [school, clock], thing
    go(private.format("heimlich die Uhr"), "ja")
    assert reported() == [school] and reported(M2) == everything


def test_what_goes_for_one_parent_stays_for_the_other_and_a_busy_file_is_not_emptied(on: Desk) -> None:
    on.say("Protokoll an", member=M2)
    for member in (M1, M2):  # the same numbers for both
        for text in ("Wann ist der Termin?", "Wo ist der Bohrer?"):
            on.now += 60
            on.say(text, member=member)
    # the whole of what is private counts, also if each word of it is an everyday one
    add(on.w, plan("Termin", steps=(step("3 Uhr"),)), private=True)
    on.say("Danke")
    assert [note[2] for note in on.notes()[:2]] == [None, "Wo ist der Bohrer?"]
    assert [note[2] for note in on.notes(M2)] == ["Wann ist der Termin?", "Wo ist der Bohrer?"]
    for text in ("Was ist mit dem Termin?", "Passt 3 Uhr?"):
        assert on.noted(text) == LEFT_OUT, text
    # somebody else writes in it: that is no damage
    kept = on.notes(), on.notes(M2)
    busy = sqlite3.connect(on.path, autocommit=True)
    busy.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError):
        protocol_file.forget_old(on.conn, on.now)
    busy.execute("ROLLBACK")
    busy.close()
    assert (on.notes(), on.notes(M2)) == kept


def test_the_file_after_a_wrong_clock_a_wrong_value_and_a_wrong_hand(on: Desk) -> None:
    on.say("Erinnere mich morgen um 9 an die Girlande")
    on.say("melden")
    on.say("ja")
    on.round.run(on.now - DAY + 60)
    device = protocol_file.reported_text(on.w.path, datetime.fromtimestamp(on.now - 60, UTC))
    assert "Girlande" in on.bytes and "Girlande" in device

    def change(statement: str) -> None:
        with sqlite3.connect(on.path) as file:
            file.execute(statement)
        file.close()

    change("UPDATE note SET by = 'x'")
    assert "unbekannt" in on.say("Protokoll")
    change("UPDATE note SET at = 99999999999999999")
    assert on.say("Protokoll") == protocol.UNREADABLE_TEXT
    on.path.chmod(0o640)
    on.round.run(on.now)
    assert on.path.stat().st_mode & 0o777 == 0o600 and "Girlande" in on.bytes
    change("CREATE TABLE more (x)")
    on.round.run(on.now)
    assert on.path.read_bytes() == b"" and on.say("Protokoll") == protocol.IS_OFF_TEXT


def test_what_only_hints_at_something_private_is_left_out(on: Desk) -> None:
    def entry(text: str, reply: str, is_unread: bool = False) -> tuple[Any, ...]:
        was = protocol.before(on.conn, M1, on.now)
        protocol.note(on.conn, M1, on.now, was, protocol.Heard(text, reply, "code", False, is_unread, False, False))
        return on.notes()[-1]

    listed, counted, asked = "Kuchen\nSalat\nLampions\nBecher", "Zu 3 Vorhaben steht etwas da.", "Wo ist der Schimmel?"
    assert LEFT_OUT not in (entry("Was weißt du?", "Deine Erinnerungen: 2"), entry("Wo ist die Uhr?", "Nichts."))
    assert LEFT_OUT not in (entry("Was fehlt?", listed), entry("Was fehlt?", counted), entry(asked, "Nichts."))
    confirm.gather(on.conn, M1, Gathered("thoughts", ("Schimmel im Keller",)), on.now)
    assert entry(asked, "Nichts.") == LEFT_OUT != entry(asked, "Nichts.", is_unread=True)
    secret = add(on.w, plan("Segelkurs", steps=(step("Boot putzen"),)), private=True)
    assert entry("Was fehlt?", listed) == entry("Was fehlt?", counted) == LEFT_OUT != entry("Was fehlt?", "Nichts.")
    assert "Neopren" in entry("Das Neopren", "Nichts.")[2]
    word = memory.Word("Neopren", source_entry=secret)
    assert memory.propose(on.conn, word, created_by=M1, private=True, health=False, now=on.now) is not None
    assert entry("Das Neopren", "Nichts.") == LEFT_OUT
    # what was answered about a private plan, and what is stored as health
    assert "Anfänger" in entry("Anfänger", "Nichts.")[2] and "Sandalen" in entry("Die Sandalen", "Nichts.")[2]
    said = (("Welche Stufe?", "Anfänger"),)
    assert memory.keep_answers(on.conn, M1, secret, said, on.now)
    health = plan("Sandalen abholen")
    assert memory.propose(on.conn, health, created_by=M1, private=False, health=True, now=on.now) is not None
    assert entry("Anfänger", "Nichts.") == entry("Die Sandalen", "Nichts.") == LEFT_OUT
    # why a step of it waits, what is noted for it, and an own appointment that was moved and has left the calendar
    shared = add(on.w, plan("Sommerfest", steps=(step("Girlande suchen"),)))
    for word in ("Schreiner", "Töpfern", "Schwimmweste"):
        assert word in entry(f"Wo ist {word}?", "Nichts.")[2]
    for number, reason in ((secret, "der Schreiner"), (shared, "der Klempner")):
        assert keep.set_wait(on.conn, M1, number + 1, d("02-10"), reason, on.now), (number, reason)
    appointment(on, "Töpfern", "2027-02-02")
    assert keep.say_date(on.conn, M1, "Töpfern", d("02-02"), on.now, new_on=d("02-04"))
    on.conn.execute("DELETE FROM appointment")
    memory.add_notes(on.conn, M1, secret, [(None, "Schwimmweste leihen")], on.now)
    for word in ("Schreiner", "Töpfern", "Schwimmweste"):
        assert entry(f"Wo ist {word}?", "Nichts.") == LEFT_OUT, word
    assert "Klempner" in entry("Wo ist der Klempner?", "Nichts.")[2]
    assert entry("Was weißt du?", "Deine Erinnerungen: 2") == LEFT_OUT != entry("Wann?", "Termine: 14 Uhr")
    # what both read stays: a note for a plan of both, a moved date that both had, and one that both still have
    memory.add_notes(on.conn, M1, shared, [(None, "Luftballons leihen")], on.now)
    on.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (77, 'familie', NULL, 5)")
    for title in ("Zirkus", "Turnier"):
        on.conn.execute("INSERT INTO appointment VALUES (77, '2027-02-02', NULL, '15:30', ?)", (title,))
    assert keep.say_date(on.conn, M1, "Zirkus", d("02-02"), on.now, new_on=d("02-04"))
    on.conn.execute("DELETE FROM appointment WHERE title = 'Zirkus'")
    [own] = [one.id for one in store.calendars(on.conn) if one.member_id == M1]
    said_own = "INSERT INTO said_date (calendar_id, title, old_on, state, member_id) VALUES (?, 'Turnier', ?, 'off', ?)"
    on.conn.execute(said_own, (own, "2027-02-02", M1))
    for word in ("Luftballons", "Zirkus", "Turnier"):
        assert word in entry(f"Wo ist {word}?", "Nichts.")[2], word
    # a private reminder with nothing but an everyday word is looked for by that, but not in every clock time
    for text in ("die Uhr abholen", "beim Abholen", "sag der Oma nichts", "die Monatskarte, das bleibt unter uns"):
        sql = "INSERT INTO reminder (member_id, text, due_at, private) VALUES (?, ?, 5000000000, 1)"
        on.conn.execute(sql, (M1, text))
    assert entry("Wo ist die Uhr?", "Nichts.") == LEFT_OUT
    for text in ("Kommst du um 14 Uhr?", "Was ist diesen Monat?", "Bist du beim Bäcker?", "Wer bleibt da?", "Sag was"):
        assert entry(text, "Nichts.")[2] == text
    on.conn.execute(sql, (M1, "Lampe suchen und anrufen"))
    assert entry("Ich muss anrufen", "Nichts.") != LEFT_OUT == entry("Wo ist die Lampe?", "Nichts.")
    # what a message itself offers and what is private, before anything knows of it
    for is_private in (False, True):
        was = protocol.before(on.conn, M1, on.now)
        confirm.offer(on.conn, M1, Proposal(at("02-10 09:00"), "Dudelsack"), on.now, private=is_private)
        heard = protocol.Heard("Der Dudelsack", "Nichts.", "code", False, False, False, False)
        protocol.note(on.conn, M1, on.now, was, heard)
        assert (on.notes()[-1] == LEFT_OUT) is is_private
    # a message about health: the next one can be about the same without a word for it
    assert "Zwieback" in entry("Zwieback kaufen", "Nichts.")[2]
    entry("Mika hat Fieber, Zwieback kaufen", "Nichts.")
    assert entry("Zwieback kaufen", "Nichts.") == LEFT_OUT


def test_the_report_and_a_question_of_the_first_weeks(on: Desk) -> None:
    """Every answer belongs to its question, and what was open before stays open."""
    begin(on, "02-01")
    on.say("Was ist am Samstag?")

    def still(topic: settling.Topic) -> str:
        return settling.AGAIN_TEXT.format(question=settling._text(on.conn, M1, topic, on.now))

    def shown(topic: settling.Topic, *said: str) -> list[str]:
        on.now += 3600
        ask_only(on, topic)
        assert "Samstag" in on.say("Protokoll") and "Soll ich Nummer 1 melden?" in on.say("melden 1")
        return [on.say(one) for one in said]

    assert shown("amount", "nein", "zu viel")[0] == f"{protocol.NOT_REPORTED_TEXT}\n{still('amount')}"
    assert on.states()["amount"][1:] == ["answered", "less"]
    later, again = shown("lead", "später", "später")
    assert later == f"{protocol.NO_YES_OR_NO_TEXT}\n{still('lead')}" and again.startswith(settling.NEXT_SUNDAY_TEXT)
    passed, yes = shown("amount", "passt", "ja")
    assert passed.startswith(f"{protocol.PASSED_TEXT}\nGut. Ab dem nächsten Wochenbriefing") and "gemeldet" not in yes
    assert shown("missing", "passt")[0].startswith(f"{protocol.PASSED_TEXT}\n{sundays.NOTHING_MISSING_TEXT}")
    overview, right = shown("lead", "Einspielen", "passt")
    assert overview.startswith(f"{protocol.PASSED_TEXT}\n\nSo habe ich euch verstanden")
    assert right.startswith("Gut, neue Schritte") and on.states()["lead"][1:] == ["answered", "right"]
    # a yes to the report is none to the counting, also a second one and one that comes too late
    on.now += 3600
    on.conn.execute("DELETE FROM settling")
    begin(on, "02-01")
    on.conn.execute("DELETE FROM settling_question WHERE topic = 'counts'")
    settling._put(on.conn, M1, "counts", on.now)
    assert settling.before(on.conn, M1, on.now).topic == "counts"
    on.say("melden 1")
    on.now += 700
    on.say("ja")
    on.say("melden 1")
    assert on.say("ja 1") == protocol.REPORTED_TEXT.format(n=1)
    on.say("ja")
    assert on.conn.execute("SELECT * FROM settling WHERE agreed_at IS NOT NULL").fetchall() == []


def test_what_was_missing_is_only_for_its_writer(on: Desk) -> None:
    door = Claude()

    def is_out(text: str) -> bool:
        """Alone, not only because the message before it was left out."""
        protocol._left_out.clear()
        on.say(text, claude=door)
        return on.notes()[-1] == LEFT_OUT

    begin(on, "02-01")
    # of the overview the filter would stop the present in "Geburtstage und Geschenke" anyway
    assert sundays.is_only_for_the_writer("Einspielen", "Kita: beide", settling.Before(), by_code=True)
    ask_only(on, "amount")
    for text in ("Einspielen", "Bitte zeig mir Einspielen", f"Gefehlt: {'Laterne ' * 80}", "Gefhelt: nichts"):
        assert is_out(text), text
    assert is_out("Die Vorschläge zu Drachen waren unnötig")  # moss asks for the amount once more
    assert settling.AGAIN_TEXT.format(question="") in on.say("Die Vorschläge zu Drachen waren unnötig")
    ask_only(on, "missing")
    assert is_out("Was ist mit den Gummistiefeln?") and is_out("Hinweise auf den Elternabend")
    # right after it: what the code understands is something else, everything else may belong to it
    assert not is_out("Erinnere mich morgen um 9 an das Paket") and not is_out("nein") and is_out("hm, na ja")
    assert is_out("Ein Flohmarkt in der Turnhalle") and door.calls == []
    assert on.say("Gefehlt: ein Regenschirm") and on.noted("Ein Flohmarkt in der Turnhalle", claude=door) == LEFT_OUT
    # it is private as long as it is kept, and for a day after it
    on.say("Gefehlt: Hinweise auf den Wandertag")
    on.now += 2 * DAY
    for thing in ("Regenschirm", "Wandertag"):
        assert (on.noted(f"Erinnere mich morgen um 9 an den {thing}") == LEFT_OUT) == (thing == "Wandertag")
    for word in ("Laterne", "Drachen", "Gummistiefel", "Elternabend", "Flohmarkt", "Wandertag"):
        assert word not in on.bytes, word


def test_a_short_answer_of_the_sunday_may_stand_in_it(on: Desk) -> None:
    begin(on, "02-01")
    appointment(on, "Vorschlag Briefing Vermieter")  # words of the fixed sentences
    for topic, text in (("amount", "zu viel"), ("amount", "passt"), ("lead", "zu früh")):
        ask_only(on, topic)
        by, _, message, reply = on.noted(text)
        assert (by, message) == ("code", text) and "UNBEKANNT" not in reply, reply


def test_the_help_is_named_and_a_list_stands_in_it_without_names(on: Desk) -> None:
    for text in ("Hilfe", "Hilfe alles"):
        for claude in (None, ScriptedClaude()):  # with Claude a notice stands below it
            assert on.noted(text, claude=claude)[3] == "(die Hilfe)"
    _, _, _, reply = on.noted("Was weißt du?")
    assert "„KIND_1“\n\nMit Nummern: Was weißt du über Familie?" in reply
    shown = on.say("Protokoll")
    assert "• Antwort: „(die Hilfe)“\n" in shown and "Mika" not in shown


def test_the_fixed_answers_to_something_unknown_tell_nothing() -> None:
    """Every text of these files that has no gap, but not a bare word and what is only for one of them."""
    # heads of a list, and parts of a line
    parts = {"SIMILAR_TEXT", "FIRST_TEXT", "MISSED_TEXT", "FREE_TEXT", "SHARED_OUT_TEXT", "NOBODY_TEXT"}
    for module, private in (
        (chat_match, {"OK_TEXT"}),
        (chat_over, {"GREETING_TEXT"}),
        (chat_plans, {"STAYS_TEXT", "KNOWN_TEXT"}),
        (chat_kind, set[str]()),
        (chat_ask, parts | {"UNKNOWN_DAY_TEXT"}),
    ):
        texts = {name: text for name, text in vars(module).items() if name.endswith("_TEXT") and isinstance(text, str)}
        told = {name for name, text in texts.items() if "{" not in text and protocol._own_words(text).strip()}
        assert told == private, module.__name__


# ---- what was misunderstood stays, without its text (corrections of wave 9) --------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Das mit dem Keller und dem Dings",
        "Wir bräuchten mal so ein Gestell",
        "Irgendwas ist mit dem Zaun hinten",
        "Der Schuppen quietscht schon wieder",
    ],
)
def test_a_misunderstood_sentence_that_becomes_a_thought_still_counts(on: Desk, text: str) -> None:
    on.say("Erinnere mich morgen um 9 an das Paket")
    on.say(text)
    assert on.notes()[-1][0] == "nobody" and text in on.bytes
    on.say("ja")
    assert [one.text for one in keep.thoughts(on.conn, M1)] == [text]
    first, second, _ = on.notes()
    assert second == ("nobody", 0, None, None) and first[2] is not None and text not in on.bytes
    shown = on.say("Protokoll")
    assert "nicht verstanden, ohne Text" in shown and text not in shown
    number = re.search(r"Nummer (\d+), [^\n]*nicht verstanden, ohne Text", shown)
    assert number is not None
    said = on.say(f"melden {number[1]}")
    assert said == protocol.NO_TEXT_LEFT_TEXT.format(n=number[1])


def test_a_title_without_marks_never_stands_there_in_clear(on: Desk) -> None:
    """In lists and short answers titles have no quotation marks: a word like "Familie" in one is not moss speaking."""
    title = "bei Familie Koch, Alte Straße 5, Code 4711"
    in_clear = re.compile("Koch|Alte Straße|4711")
    today = d("02-02")
    on.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'all', NULL, ?)", (on.now,))
    for days, clock, word in ((0, "12:00", "Essen"), (0, None, "Umzug"), (1, "10:00", "Kaffee"), (1, None, "Besuch")):
        row = (str(today + timedelta(days)), clock, f"{word} {title}")
        on.conn.execute("INSERT INTO appointment (calendar_id, day, at, title) VALUES (1, ?, ?, ?)", row)
    steps = [
        step(f"{word} {title}", due_on=today + timedelta(days), due_fixed=True, owner=owner)
        for word, days, owner in (
            ("Zelt", -1, "both"),
            ("Blumen", 0, "both"),
            ("Karte", 0, "open"),
            ("Obst", 2, "open"),
        )
    ]
    feast = plan(f"Feier {title}", target_on=today + timedelta(9), steps=tuple(steps))
    number = add(on.w, feast)
    offered = propose(on.w, plan(f"Fest {title}", target_on=today + timedelta(20)), by=None)
    add(on.w, stock(f"Futter {title}", counted_on=today))
    add(on.w, rhythm(f"Tonne {title}", first_on=today))
    first = memory.entry(on.conn, M1, number).content.steps[0].id  # type: ignore[union-attr]
    lists = "Was ist heute?|Was ist morgen?|Was steht diese Woche an?|Was ist offen?|Was ist überfällig?"
    lists += "|Was ist am wichtigsten?|Was kann ich dir abnehmen?|Was weißt du?|Was weißt du über Vorhaben?"
    lists += f"|Was weißt du über Vorräte?|zeig|zeig {number}|zeig {offered}|Land unter|Wer macht mehr?"
    lists += f"|Was habe ich verpasst?|Was ist mit den Blumen?|Wann ist das Essen?|ich {first + 2}|erledigt {first}"
    lists += f"|Kita zu: {today:%d.%m.}|Was ist offen?"  # once more, now with the proposal
    for text in lists.split("|"):
        before = len(on.notes())
        assert in_clear.search(on.say(text)), text  # null control: moss itself says it
        assert len(on.notes()) == before + 1 and on.notes()[-1][3], text
        on.say("melden")
        on.say("ja")
    assert "Familie UNBEKANNT" in on.bytes and not in_clear.search(on.bytes)
    shared = protocol_file.reported_text(on.w.path, datetime.fromtimestamp(on.now, UTC), is_to_share=True)
    assert "Blumen" in shared and not in_clear.search(shared)


def test_the_hint_below_a_proposal_that_waits_is_kept(on: Desk) -> None:
    """The filter takes no word of it for a name."""
    number = propose(on.w, plan("Ostsee über Ostern", target_on=d("04-28")), by=M1)
    memory.set_marker(on.conn, f"shown-{M1}-{number}", "2027-02-02")
    on.say("Was ist offen?")
    assert f"Mehr dazu: zeig {number}. Nicht mehr nötig: nein {number}" in str(on.notes()[-1][3])


def test_the_words_of_moss_stay_and_names_go(on: Desk) -> None:
    """The filter knows no word that moss begins a sentence with; a name is a name in every sentence."""
    says = (
        "Wer macht was?",
        "Zurücknehmen: zurück",
        "Danke, das passt.",
        "Weglassen geht auch.",
        "Dein Morgenbriefing kommt um 07:00 Uhr.",
        "Überspringen geht auch.",
        "Gedanken zeigt: zeig Gedanken",
    )
    for text in says:
        parts = protocol._own_and_others(text, frozenset({"mika", "jonas"}))
        assert not re.search("[A-ZÄÖÜ]", "".join(part for part, is_own in parts if not is_own)), text
    for text, name in (
        ("Wer macht was? Mika, Jonas oder du?", "Mika"),
        ("Gut, „Danke“ ist eingeplant.", "Danke"),  # in quotes it is a word of the parent
        ("Dattelpalme kenne ich noch nicht.", "Dattelpalme"),
        ("Mikas Morgenbriefing", "Mikas"),
        ("Zoo mit Erna", "Erna"),
        ("Am Sonntag kommt das Wochenbriefing.", "Sonntag"),  # here a name of the family is a word of moss too
    ):
        parts = protocol._own_and_others(text, frozenset({"mika", "mikas", "jonas", "sonntag"}))
        assert any(name in part for part, is_own in parts if not is_own), text
    for text in ("Briefing um 7", "zeig", "zurück", "Was ist offen?", "Überspringen", "Kuchen und Wasser irgendwie"):
        assert "UNBEKANNT" not in on.noted(text)[3], text
    note = on.noted("Kuchen für Mika backen am 20.2. und Dattelpalme gießen")
    assert "Mika" not in f"{note[2]}{note[3]}"


@pytest.mark.parametrize(
    "word",
    ["Schick", "Kind", "Mensch", "Gut", "Morgen", "Voller", "Kurzes", "Rückgängig", "Papiermüll", "Sonntag"],
)
def test_a_word_of_moss_that_a_parent_calls_a_name_is_one_in_the_file(on: Desk, word: str) -> None:
    number = memory.propose(on.conn, memory.Word(word), created_by=None, private=False, health=False, now=on.now)
    said = on.say(f"nein {number}")
    assert f"Unser Tier heißt {word}" in said  # null control: moss itself says it
    reply = on.notes()[-1][3]
    assert reply is not None and "Unser Tier heißt PERSON_" in reply and word not in reply


@pytest.mark.parametrize("place", ["An der Alten Post 3", "Unter den Linden 7", "Frau Morgen", "Herrn Sonntag"])
def test_a_place_in_a_message_is_not_cut_at_a_word_of_moss_in_the_answer(on: Desk, place: str) -> None:
    said = on.say(f"Erinnere mich morgen um 10 Uhr an Paket {place} und um 17:15 Uhr Ben abholen")
    assert place in said  # moss itself says it
    note = on.notes()[-1]
    assert place not in f"{note[2]}{note[3]}"


def test_a_sentence_for_both_is_private_until_the_yes(on: Desk) -> None:
    for text, answer in (("Holz ist bestellt", "ja"), ("Wolle ist da", "nein"), ("Farbe ist gekauft", None)):
        done, thing = ScriptedClaude(Reading("erledigt", None, text.split()[0])), text.split()[0]
        said = on.noted(text, claude=done)
        assert (said, len(done.calls)) == (LEFT_OUT, 1) and thing not in on.bytes, text
        if answer is not None:
            on.noted_at_once(answer)
            assert (text in str(on.notes()[-1])) is (answer == "ja") is (thing in on.bytes), answer
    for thing, is_private in (("die Wolle", True), ("die Farbe", True), ("das Holz", False)):
        assert (on.noted_at_once(f"Wo ist {thing}?") == LEFT_OUT) is is_private, thing
