"""Part W9-3: the voluntary protocol. Each case was seen red once with its fault built in.

Anna is M1 and has it on, Jonas is M2. 2027: 2 February is a Tuesday. Looked at are the answers and the bytes of the
file.
"""

import json
import logging
import sqlite3
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from llm_world import ScriptedClaude
from memory_world import person, plan, step
from test_agenda import add, at, d
from test_settling import Home

from moss import admin, backup, cli_text, late, memory, protocol, protocol_file, receipt
from moss.brain import Reading
from moss.claude import Failed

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
    assert desk.say("Protokoll").endswith(protocol.IS_OFF_TEXT) and desk.say("melden") == protocol.REPORT_OFF_TEXT
    assert desk.say("Protokoll aus") == protocol.OFF_TEXT and not desk.path.exists()
    said = desk.say("protokoll an, bitte!")
    for word in (
        "Uhrzeit",
        "Antwort",
        "7 Tage",
        "Gesundheit, Privates und Geschenke",
        "technisch lesen",
        "umschrieben",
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
    desk.say("Protokoll an")
    assert "Protokoll aus" in desk.say("zurück")
    path = desk.path
    path.rename(path.with_name("weg"))
    assert desk.say("Protokoll").endswith(protocol.IS_OFF_TEXT)  # who has it on stands only there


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
    assert on.notes()[-1] == on.notes()[-2] == LEFT_OUT


def test_a_name_that_only_the_other_parent_has_given_leaves_no_placeholder(on: Desk) -> None:
    text = "Erinnere mich morgen um 9 an die Laterne"
    assert "Laterne" in on.noted(text)[2]
    number = memory.propose(on.conn, memory.Word("Laterne"), created_by=M2, private=True, health=False, now=on.now)
    assert number is not None
    memory.reject(on.conn, M2, number, on.now)
    assert on.noted(text) == LEFT_OUT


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
    on.say(ask)
    # the open question about the reminder is over, and the yes does not save it
    shown = on.say("melden")
    assert f"Nachricht: „{ask}“" in shown and shown.endswith("Soll ich Nummer 1 melden? Antworte ja oder nein.")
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
    receipt.note_text(M1, receipt.LastText("daily", on.now + 1))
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

    with monkeypatch.context() as patch:
        patch.setattr(protocol.thinking, "gift_for", broken)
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
        assert on.say(text).startswith("Dein Protokoll. Namen sind ersetzt."), text
    for text in ("melden", "Melde das bitte", "melden Nr. 4"):
        assert "Soll ich Nummer 4 melden?" in on.say(text), text
    assert on.say("Hilfe").endswith(cli_text.HELP_TEXT) and "Protokoll an" in cli_text.HELP_TEXT
    assert on.say("Protokoll löschen") == protocol.OFF_TEXT
