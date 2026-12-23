"""Part V9, task 4: `Was weißt du?` and `Vergiss …`, through `chat.respond` with the real memory and filter."""

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT
from memory_world import DAY, active, add, dump, plan, rhythm, set_status, step, stock
from test_chat_family import FREE, RIGHT, UNCLEAR, Q, Talk, child, settle_base

from moss import chat_known, chat_plans, cli_text, family, memory, privacy, store
from moss.brain import Reading
from moss.memory import Fact, Plan, Word

NOTHING = "Dazu weiß ich nichts."
YES_NO = "\nAntworte ja oder nein."
WORDS = " Ich vergesse dann auch, welche Wörter ihr mir als normal bestätigt habt, und frage bei Bedarf neu."
FORGOTTEN = "Vergessen. Der Eintrag ist gelöscht."


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def checkup(about: int, title: str = "U9") -> Plan:
    return Plan(
        title, "checkup", title, date(2027, 1, 5), date(2027, 7, 4), True, "code", (step("Termin machen"),), about=about
    )


def reminder(t: Talk, number: int, text: str, *, member: int = M1, due: int = NOW + DAY, done: bool = False) -> None:
    t.conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at, done_at, outcome) VALUES (?, ?, ?, ?, ?, ?)",
        (number, member, text, due, NOW if done else None, "sent" if done else None),
    )


def expire(t: Talk, number: int) -> None:
    t.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW - 30 * DAY, number))


def all_numbers(t: Talk, member: int = M1) -> set[int]:
    return {e.id for e in chat_known._all(t.conn, member)}


# ---- G9 and F19: the overview ----------------------------------------------------------------------------------------


def a_family(t: Talk) -> dict[str, int]:
    settle_base(t, animal=True, children=("Mia",))
    mia = next(e.id for e in memory.entries(t.conn, M1, "fact", "active") if memory.label(e.content) == "Mia")
    numbers = {"Mia": mia}
    for name, content in (
        ("street", Fact("place", "Lange Reihe")),
        ("kita", Fact("institution", "Sonnenschein")),
        ("practice", Fact("practice", "Dr. Fuchs")),
        ("note", Fact("circumstance", "Bei uns springt selten jemand ein")),
        ("food", stock("Katzenfutter (Dosen)")),
        ("party", plan("Geburtstag Mia", about=mia)),
        ("U9", checkup(mia)),
    ):
        numbers[name] = active(t.conn, content, by=None if name == "U9" else M1, health=name in ("practice", "U9"))
    numbers["dentist"] = active(t.conn, rhythm("Zahnarzt", unit="month", every=6, at=None), health=True)
    numbers["word"] = active(t.conn, Word("Halma"), private=True)
    numbers["Ben"] = add(t.conn, child("Ben"))
    reminder(t, 4, "Mia abholen")
    return numbers


def test_g9_the_overview_has_a_line_for_every_kind(t: Talk) -> None:
    n = a_family(t)
    before = dump(t.conn)
    assert t.say("Was weißt du?").splitlines() == [
        "Familie: „Anna Muster“ (du), „Jonas Muster“, „Mia“",
        "Tiere: „Filou“",
        "Adresse: „Lange Reihe“",
        "Kita und Schule: „Sonnenschein“",
        "Praxen: „Dr. Fuchs“",
        "Umstände: „Bei uns springt selten jemand ein“",
        "Regelmäßig: „Papiermüll“, „Zahnarzt“",
        "Vorräte: „Katzenfutter (Dosen)“",
        "Vorhaben: „Geburtstag Mia“, „U9“",
        "Normale Wörter: „Halma“",
        f"Noch nicht bestätigt: {n['Ben']} „Ben“ (ja {n['Ben']} oder nein {n['Ben']})",
        "Deine Erinnerungen: 1",
        "Alles mit Nummern: Was weißt du über Familie? Löschen: Vergiss … (Name oder Nummer)",
    ]
    assert dump(t.conn) == before


def test_f19_health_is_shown_to_both_parents(t: Talk) -> None:
    a_family(t)
    theirs = t.say("Was weißt du?", member=M2)
    assert "„U9“" in theirs and "„Zahnarzt“" in theirs and "„Jonas Muster“," in theirs
    assert "Halma" not in theirs and "Erinnerungen" not in theirs


def test_f19_the_sixth_name_is_counted(t: Talk) -> None:
    for name in ("Mia", "Ben", "Lena", "Tom", "Ida"):
        active(t.conn, child(name))
    assert "„Ida“\n" in t.say("Was weißt du?")
    active(t.conn, child("Emil"))
    active(t.conn, child("Paul"))
    shown = t.say("Was weißt du?").splitlines()[0]
    assert shown.endswith("„Ida“ und 2 weitere") and "Emil" not in shown
    assert "Emil" in t.say("Was weißt du über Familie?")


def test_f19_what_is_over_is_not_shown(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    expire(t, add(t.conn, child("Ben")))
    mia = active(t.conn, child())
    expire(t, add(t.conn, checkup(mia), by=None, health=True))
    set_status(t.conn, add(t.conn, plan("Sommerfest")), "done")
    reminder(t, 1, "Milch kaufen", due=NOW - DAY, done=True)
    told = t.say("Was weißt du?")
    assert told.splitlines()[:-1] == ["Familie: „Mia“", "Tiere: „Filou“"]
    for name in ("Ben", "U9", "Sommerfest", "Milch"):
        assert t.say(f"Was weißt du über {name}?") == NOTHING


def test_nothing_yet(t: Talk) -> None:
    assert t.say("Was weißt du?") == "Noch nichts. Schreib Fragen, dann lerne ich euch kennen."
    assert t.say("Fragen").endswith(Q["self"])


@pytest.mark.parametrize("group", [asked for _, asked in chat_known._LINES.values()])
def test_the_command_under_the_overview_works_for_every_first_line(t: Talk, group: str) -> None:
    kinds = {asked: kind for kind, (_, asked) in chat_known._LINES.items()}
    contents = {"rhythm": rhythm("Biomüll"), "stock": stock(), "plan": plan("Sommerfest"), "word": Word("Halma")}
    contents |= {kind: Fact(kind, "Sonne") for kind in ("animal", "place", "institution", "practice", "circumstance")}
    contents["person"] = child()
    number = active(t.conn, contents[kinds[group]])
    [command] = re.findall(r"Was weißt du über .*?\?", t.say("Was weißt du?"))
    assert group in command and t.say(command).startswith(f"{number} ")


def test_the_overview_of_proposals_and_reminders_only(t: Talk) -> None:
    number = add(t.conn, Fact("animal", "Filou"))
    assert t.say("Was weißt du?") == (
        f"Noch nicht bestätigt: {number} „Filou“ (ja {number} oder nein {number})\n"
        "Alles mit Nummern: Was weißt du über Tiere? Löschen: Vergiss … (Name oder Nummer)"
    )
    assert t.say(f"nein {number}").startswith("Gut")
    reminder(t, 4, "Mia abholen")
    assert "Was weißt du über Erinnerungen?" in t.say("Was weißt du?")
    assert t.say("Was weißt du über Erinnerungen?") == "Erinnerung 4 „Mia abholen“, am 16.01.2027 um 09:00 Uhr."


def test_a_word_says_what_yes_and_no_mean(t: Talk) -> None:
    number = add(t.conn, Word("Halma"), private=True)
    assert f"{number} „Halma“ (normales Wort: ja {number}, Name: nein {number})" in t.say("Was weißt du?")


def test_what_the_other_parent_has_told_says_so(t: Talk) -> None:
    number = add(t.conn, Fact("animal", "Filou"))
    fest = add(t.conn, plan())
    theirs = t.say("Was weißt du?", member=M2)
    assert f"{number} „Filou“ vom anderen Elternteil (" in theirs
    assert f"{fest} „Laternenfest“ vom anderen Elternteil (" in theirs
    assert "Elternteil" not in t.say("Was weißt du?")
    one = t.say("Was weißt du über Filou?", member=M2)
    assert one.startswith(f"{number} Vom anderen Elternteil: „Filou“ ist ein Tier von euch.")
    assert t.say("Vergiss Filou", member=M2).startswith("Soll ich „Filou“ vom anderen Elternteil vergessen?")
    assert t.say("Vergiss Filou").startswith("Soll ich „Filou“ vergessen?")


# ---- one name, one group, one number ---------------------------------------------------------------------------------


def test_g9_everything_about_one_child(t: Talk) -> None:
    n = a_family(t)
    assert t.say("Was weißt du über Mia?").splitlines() == [
        f"{n['Mia']} „Mia“, Kind, geboren am 05.01.2022.",
        f"{n['party']} „Geburtstag Mia“ für „Mia“, bis 11.02.2027.",
        f"{n['U9']} „U9“ für „Mia“, bis 04.07.2027.",
        "Erinnerung 4 „Mia abholen“, am 16.01.2027 um 09:00 Uhr.",
    ]
    assert t.say(f"Was weißt du über {n['kita']}?").startswith(f"{n['kita']} ")
    assert t.say("Was weißt du über unsere Tiere?").endswith("„Filou“ ist ein Tier von euch.")


def test_another_mia_and_a_word_do_not_belong_to_her(t: Talk) -> None:
    mia = active(t.conn, child())
    active(t.conn, Fact("animal", "Miau"))
    active(t.conn, Word("Mias"), private=True)
    assert t.say("Was weißt du über Mia?") == f"{mia} „Mia“, Kind, geboren am 05.01.2022."


def test_the_first_name_is_enough_for_a_reminder_but_not_for_a_word(t: Talk) -> None:
    mia = active(t.conn, child("Mia Muster"))
    active(t.conn, Word("Mia"), private=True)
    reminder(t, 4, "Mia abholen")
    shown = t.say("Was weißt du über Mia Muster?").splitlines()
    assert [line.partition(" „")[0] for line in shown] == [str(mia), "Erinnerung 4"]


def test_the_question_to_forget_ends_a_talk_about_a_plan(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    ended: list[int] = []
    reminder(t, 4, "Mia abholen")
    monkeypatch.setattr(chat_plans, "end_talk", ended.append)
    t.say("Vergiss Erinnerung 4")
    assert ended == [M1]


def test_an_open_change_is_shown_with_its_numbers(t: Talk) -> None:
    active(t.conn, child())
    t.say("Mia hat Schuhgröße 28")
    [change] = memory.entries(t.conn, M1, "fact", "proposed")
    assert f"{change.id} Änderung an „Mia“ (ja {change.id} oder nein {change.id})" in t.say("Was weißt du?")
    last = t.say("Was weißt du über Mia?").splitlines()[-1]
    assert "Schuhgröße 28" in last and last.endswith(f"Noch nicht bestätigt: ja {change.id} oder nein {change.id}")
    assert t.say(f"ja {change.id}") == "Gemerkt: „Mia“."


def test_at_most_fifteen_lines(t: Talk) -> None:
    for i in range(17):
        active(t.conn, Fact("circumstance", f"Umstand Nummer {i}"))
    shown = t.say("Was weißt du über Umstände?").splitlines()
    assert len(shown) == 16 and shown[-1] == "und 2 weitere"


# ---- G11 and F18: what the other parent keeps private ----------------------------------------------------------------


def test_f18_a_private_entry_looks_like_none(t: Talk) -> None:
    mia = active(t.conn, child())
    gift = active(t.conn, plan("Halskette", about=mia), private=True)
    word = active(t.conn, Word("Halma"), private=True)
    mine = add(t.conn, plan("Halsband"), private=True)
    for asked in (gift, word, mine, 999, "Halskette", "Halma", "Halsband"):
        assert t.say(f"Vergiss {asked}", member=M2) == NOTHING
        assert t.say(f"Was weißt du über {asked}?", member=M2) == NOTHING
    seen = [
        t.say("Was weißt du?", member=M2),
        t.say("Vergiss Mia", member=M2).replace(WORDS, ""),  # stands there for everybody
        t.say("Was weißt du über Mia?", member=M2),
    ]
    for hidden in ("Hals", "Halma", "Vorhaben", "Wörter", "bestätigt"):
        assert not any(hidden in text for text in seen), hidden
    assert "Halskette" in t.say("Vergiss Mia")


def test_f18_the_replies_are_the_same_with_and_without_the_gift(tmp_path: Path) -> None:
    told = []
    for private in (False, True):
        (tmp_path / str(private)).mkdir()
        talk = Talk(tmp_path / str(private))
        mia = active(talk.conn, child())
        if private:
            active(talk.conn, plan("Halskette", about=mia), private=True)
            active(talk.conn, checkup(mia), private=True, health=True)
            active(talk.conn, Word("Mia"), private=True)
        asked = ("Was weißt du?", "Was weißt du über Mia?", "Was weißt du über Vorhaben?", "Vergiss Mia", "ja")
        told.append([talk.say(text, member=M2) for text in asked])
        talk.w.close()
    assert told[0] == told[1] and told[0][-1] == FORGOTTEN


# ---- G10 and F25: which one is meant ---------------------------------------------------------------------------------


def test_g10_forget_a_child(t: Talk) -> None:
    n = a_family(t)
    assert t.say("Vergiss Mia") == (
        f"Soll ich „Mia“ vergessen? Das lösche ich mit: {n['U9']} „U9“ für „Mia“."
        f" Stehen bleiben: {n['party']} „Geburtstag Mia“ für „Mia“, Erinnerung 4 „Mia abholen“."
        f"{WORDS} Danach kann wieder an Claude gehen: „Mia“." + YES_NO
    )
    before = all_numbers(t)
    assert t.say("ja") == FORGOTTEN
    assert before - all_numbers(t) == {n["Mia"], n["U9"], n["word"]}  # the sentence about ordinary words stands for it


def test_g10_a_no_keeps_everything(t: Talk) -> None:
    a_family(t)
    before = all_numbers(t)
    t.say("Vergiss Mia")
    assert t.say("nein").startswith("Nichts vergessen.")
    assert all_numbers(t) == before


def test_g10_a_checkup_does_not_come_back(t: Talk) -> None:
    mia = active(t.conn, child())
    active(t.conn, checkup(mia), by=None, health=True)
    assert t.say("Vergiss die U9") == (
        "Soll ich „U9“ für „Mia“ mit allen Schritten vergessen? Ich schlage sie dann nicht mehr vor." + YES_NO
    )
    assert t.say("ja") == FORGOTTEN


def test_g10_several(t: Talk) -> None:
    settle_base(t)
    told = t.say("Vergiss Muster")
    [first, second] = [int(n) for n in re.findall(r"(\d+) „", told)]
    assert told == (
        f"Das passt auf mehrere: {first} „Anna Muster“, {second} „Jonas Muster“."
        f" Schreib die Nummer dazu, zum Beispiel: Vergiss {first}"
    )
    assert t.say("ja", UNCLEAR) != FORGOTTEN  # no question was open
    assert t.say(f"Vergiss {second}").startswith("Soll ich „Jonas Muster“ vergessen?")


def test_f25_only_whole_words(t: Talk) -> None:
    active(t.conn, child())
    miau = active(t.conn, Fact("animal", "Miau"))
    assert t.say("Vergiss Mia").startswith("Soll ich „Mia“ vergessen?")
    assert str(miau) not in t.say("Vergiss Mia")
    t.say("nein")
    assert t.say("Vergiss Mi") == NOTHING


def test_f25_an_exact_name_wins_and_a_nickname_counts(t: Talk) -> None:
    active(t.conn, child())
    active(t.conn, child("Mia Sophie"))
    active(t.conn, child("Lena", nicknames=("Leni",)))
    assert t.say("Vergiss Mia").startswith("Soll ich „Mia“ vergessen?")
    t.say("nein")
    assert t.say("vergiss bitte Leni").startswith("Soll ich „Lena“ vergessen?")


def test_f25_the_same_number_for_an_entry_a_reminder_and_a_step(t: Talk) -> None:
    for name in ("Filou", "Minka", "Bello"):
        active(t.conn, Fact("animal", name))
    fest = active(t.conn, plan())
    reminder(t, fest, "Mia abholen")
    content = memory.entries(t.conn, M1, "plan", "active")[0].content
    assert isinstance(content, Plan)
    steps = [s.id for s in content.steps if s.id is not None]
    assert t.say(f"Vergiss {fest}").startswith("Soll ich „Laternenfest“ mit allen Schritten vergessen?")
    t.say("nein")
    assert t.say(f"Vergiss Erinnerung {fest}") == "Soll ich deine Erinnerung „Mia abholen“ vergessen?" + YES_NO
    t.say("ja")
    assert memory.own_reminders(t.conn, M1) == () and memory.entry(t.conn, M1, fest) is not None
    t.conn.execute("UPDATE step SET id = 37 WHERE id = ?", (steps[0],))
    assert t.say("Vergiss 37") == NOTHING


def test_f25_a_reminder_of_the_other_parent(t: Talk) -> None:
    reminder(t, 5, "Geschenk holen", member=M2)
    for text in ("Vergiss Erinnerung 5", "Vergiss Geschenk holen", "Vergiss Erinnerung 6"):
        assert t.say(text) == NOTHING


def test_f25_copies_of_a_reminder_go_together(t: Talk) -> None:
    reminder(t, 1, "Mia abholen", due=NOW - DAY, done=True)
    reminder(t, 2, "Mia abholen")
    reminder(t, 3, "Milch kaufen")
    assert t.say("Vergiss Mia abholen") == "Soll ich deine Erinnerung „Mia abholen“ vergessen?" + YES_NO
    t.say("ja")
    assert [r.id for r in memory.own_reminders(t.conn, M1)] == [3]


def test_f25_an_entry_with_an_open_change_is_one(t: Talk) -> None:
    mia = active(t.conn, child())
    t.say("Mia hat Schuhgröße 28")
    [change] = memory.entries(t.conn, M1, "fact", "proposed")
    assert t.say("Vergiss Mia").startswith(
        f"Soll ich „Mia“ vergessen? Das lösche ich mit: {change.id} „Mia“ (Änderung)."
    )
    t.say("nein")
    assert t.say(f"Vergiss {change.id}").startswith(
        "Soll ich die Änderung an „Mia“ vergessen? Was vorher galt, bleibt."
    )
    t.say("ja")
    assert all_numbers(t) == {mia}


def test_an_expired_proposal_can_be_forgotten(t: Talk) -> None:
    number = add(t.conn, child("Ben"))
    expire(t, number)
    assert t.say("Vergiss Ben").startswith("Soll ich „Ben“ vergessen?")
    assert t.say("ja") == FORGOTTEN and all_numbers(t) == set()


def test_a_word_that_was_answered_as_a_name(t: Talk) -> None:
    set_status(t.conn, add(t.conn, Word("Halma"), private=True), "rejected")
    assert t.say("Vergiss Halma") == (
        "Soll ich vergessen, was du mir zu dem Wort „Halma“ gesagt hast?"
        f"{WORDS} Danach kann wieder an Claude gehen: „Halma“." + YES_NO
    )


# ---- F24: what is no wish to forget ----------------------------------------------------------------------------------


def test_f24_through_the_chat(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    t.say("Vergiss nicht die Laterne", UNCLEAR)
    assert t.say("vergiss bitte Filou").startswith("Soll ich „Filou“ vergessen?")
    assert t.say("Vergiss").endswith(cli_text.FORGET_HINT)
    assert t.say("Vergiss alles") == cli_text.FORGET_HINT
    assert t.say("Vergiss 012") == NOTHING
    assert all_numbers(t) != set()


# ---- F26 and F26a: which yes deletes ---------------------------------------------------------------------------------


def test_f26_a_late_yes_deletes_nothing(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    t.say("Vergiss Filou")
    t.wait(600)
    assert t.say("ja").startswith("Das ist mehr als 10 Minuten her. Nichts vergessen.")
    assert t.stored("active") == ["Filou"]


def test_f26_after_a_message_of_moss_the_yes_deletes_nothing(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    t.say("Vergiss Filou")
    t.say("Fragen")
    t.say("ja")
    assert t.stored("active") == ["Filou"]


def test_f26a_a_yes_typed_while_claude_was_thinking_deletes_nothing(t: Talk) -> None:
    number = active(t.conn, rhythm("Papiermüll"))
    text = "Den Papiermüll kannst du aus deiner Liste streichen"
    told = t.say(text, Reading("vergessen", None, "Papiermüll"))
    assert told == f"Wenn du „Papiermüll“ meinst, schreib: Vergiss {number}"
    t.say("ja", UNCLEAR)
    t.say("ja", UNCLEAR)
    assert t.stored("active") == ["Papiermüll"]
    assert t.say(told.rpartition("schreib: ")[2]).startswith("Soll ich „Papiermüll“ vergessen?")


def test_f26a_what_claude_names_and_moss_does_not_know(t: Talk) -> None:
    text = "Den Papiermüll kannst du aus deiner Liste streichen"
    assert t.say(text, Reading("vergessen", None, "Papiermüll")) == cli_text.FORGET_HINT
    t.wait(601)
    assert t.say("Das kannst du alles wieder streichen", Reading("vergessen", None, None)) == cli_text.FORGET_HINT


def test_forgetting_in_a_round_keeps_the_question(t: Talk) -> None:
    active(t.conn, child())
    t.until("animals")
    t.say("Vergiss Mia")
    t.say("ja")
    assert t.say("Filou").endswith("„Filou“ ist ein Tier von euch." + RIGHT)


def test_the_proposal_that_was_asked_about_can_be_forgotten(t: Talk) -> None:
    t.until("animals")
    t.all("Filou", "Vergiss Filou")
    assert t.say("ja").startswith(FORGOTTEN)
    assert t.stored() == []
    assert t.say("Bello").endswith("„Bello“ ist ein Tier von euch." + RIGHT)


# ---- F1: the filter --------------------------------------------------------------------------------------------------


def test_f1_after_forgetting_the_name_goes_out_and_moss_has_said_so(t: Talk) -> None:
    active(t.conn, Fact("animal", "Sonne"))
    assert "TIER" in t.sent("Lass Sonne bitte nicht aufs Sofa")
    assert "Danach kann wieder an Claude gehen: „Sonne“." in t.say("Vergiss Sonne")
    t.say("ja")
    assert "Sonne" in t.sent("Lass Sonne bitte nicht aufs Sofa")


# Everything that can be stored around the name "Wolke", and what the parent types to forget it.
def a_word(status: str, **source: int) -> Callable[[Talk], str]:
    def store_it(t: Talk) -> str:
        number = add(t.conn, Word("Wolke", **source), private=True)
        if status != "proposed":
            set_status(t.conn, number, status)
        return f"Vergiss {number}"

    return store_it


def an_entry(content: Fact | Plan, **more: bool) -> Callable[[Talk], str]:
    return lambda t: f"Vergiss {active(t.conn, content, **more)}"


def a_change(new: Fact) -> Callable[[Talk], str]:
    def store_it(t: Talk) -> str:
        old = active(t.conn, child())
        return f"Vergiss {memory.propose_change(t.conn, M1, old, new, health=False, now=NOW)}"

    return store_it


def a_reminder_with_a_word(t: Talk) -> str:
    reminder(t, 1, "Wolke abholen", due=NOW - DAY, done=True)
    reminder(t, 2, "Wolke abholen")
    a_word("rejected", source_reminder=1)(t)
    return "Vergiss Erinnerung 2"


def a_plan_with_a_word(t: Talk) -> str:
    number = active(t.conn, plan("Besuch"))
    a_word("rejected", source_entry=number)(t)
    return f"Vergiss {number}"


def a_theirs(t: Talk) -> str:
    set_status(t.conn, add(t.conn, Word("Wolke"), by=M2, private=True), "rejected", by=M2)
    return f"Vergiss {active(t.conn, plan('Ausflug'))}"


STORED: dict[str, Callable[[Talk], str]] = {
    "animal": an_entry(Fact("animal", "Wolke")),
    "child": an_entry(child("Wolke")),
    "long name": an_entry(child("Wolke Sonne")),
    "second name": an_entry(child("Lena", nicknames=("Wolke",))),
    "place": an_entry(Fact("place", "Wolke")),
    "institution": an_entry(Fact("institution", "Kita Wolke", ("Wolke",))),
    "practice": an_entry(Fact("practice", "Dr. Wolke"), health=True),
    "sentence": an_entry(Fact("circumstance", "Wolke springt ein")),
    "plan": an_entry(plan("Fest für Wolke")),
    "word is a name": a_word("rejected"),
    "word is ordinary": a_word("active"),
    "word is open": a_word("proposed"),
    "change of the name": a_change(child("Wolke")),
    "change with a second name": a_change(child(nicknames=("Wolke",))),
    "change of the size": a_change(child(shoe_size=28, measured_on=date(2027, 1, 15))),
    "reminder with a word": a_reminder_with_a_word,
    "plan with a word": a_plan_with_a_word,
    "word of the other parent": a_theirs,
}
# what is said about one of these alone; the rest can say it beside another one only
OPENS = {"animal", "child", "long name", "second name", "place", "institution", "practice", "word is a name"}
OPENS |= {"change of the name", "change with a second name", "reminder with a word", "plan with a word"}


def is_readable(t: Talk, name: str) -> bool:
    names, plain_words = family.for_filter(t.conn, M1)
    text = f"Heute ist {name} wieder da"
    piece = privacy.Piece(text=text, private=False, health=False, creator=M1)
    out = privacy.outgoing(
        "verstehen",
        [piece],
        names=names,
        plain_words=plain_words,
        asked_by=M1,
        today=NOW_DT.date(),
        birthday=None,
    )
    return isinstance(out, privacy.Filtered) and out.texts[0] == text


@pytest.mark.parametrize("beside", [None, *STORED])
@pytest.mark.parametrize("forgotten", STORED)
def test_f1_whatever_becomes_readable_was_said_before(t: Talk, forgotten: str, beside: str | None) -> None:
    if beside == forgotten:
        return
    if beside is not None:
        if "word" in forgotten and "word" in beside:
            return  # the same word is stored once for each parent
        STORED[beside](t)
    command = STORED[forgotten](t)
    names = ("Wolke", "Sonne", "Mia", "Lena")
    before = {name for name in names if is_readable(t, name)}
    question = t.say(command)
    assert question.endswith(YES_NO), question
    assert t.say("ja").startswith(FORGOTTEN)
    opened = {name for name in names if is_readable(t, name)} - before
    said = question.partition(" Danach kann wieder an Claude gehen: ")[2]
    assert all(f"{name}“" in said or f"„{name} " in said for name in opened), (question, opened)
    if beside is None:
        assert bool(said) is (forgotten in OPENS) and bool(opened) is (forgotten in OPENS), (question, opened)
    if opened:
        t.wait(599)  # counted from the yes, and nine minutes can pass before it
        for name in opened:
            t.say(name)
        assert t.asked == 0


@pytest.mark.parametrize(
    ("goes", "stays"),
    [
        (Fact("institution", "Kita Sonnenschein"), "Sonne"),
        (Fact("institution", "Kita Sternschnuppe"), "Stern"),
        (Fact("institution", "Kita Bärenhöhle"), "Bär"),
        (Fact("institution", "Kita Rosengarten"), "Rosen"),
        (Fact("animal", "Sonnenblume"), "Sonne"),
        (Fact("place", "Bergstraße"), "Berg"),
        (Word("Sonnenschein"), "Sonne"),
        (Fact("animal", "Sonne"), "Sonne"),
        (child("Mia Sophie"), "Mia Sophie Muster"),
    ],
    ids=lambda x: x if isinstance(x, str) else memory.label(x),
)
def test_f1_a_name_that_goes_is_always_said_whatever_stays(t: Talk, goes: Fact | Word, stays: str) -> None:
    """moss does not look whether something else hides the name: it can go to Claude, and the ten minutes begin."""
    active(t.conn, Fact("animal", stays))
    number = add(t.conn, goes, private=isinstance(goes, Word))
    set_status(t.conn, number, "rejected" if isinstance(goes, Word) else "active")
    name = memory.label(goes)
    assert t.say(f"Vergiss {number}").endswith(f"Danach kann wieder an Claude gehen: „{name}“." + YES_NO)
    t.wait(500)
    assert t.say("ja") == FORGOTTEN
    t.wait(500)
    t.say(name)
    assert t.asked == 0


def test_f1_every_second_name_is_said(t: Talk) -> None:
    active(t.conn, child(nicknames=("Mimi", "Mausi")))
    assert "Danach kann wieder an Claude gehen: „Mia“, „Mimi“, „Mausi“." in t.say("Vergiss Mia")


def test_f1_the_order_is_what_goes_what_stays_the_words_claude(t: Talk) -> None:
    mia = active(t.conn, child())
    active(t.conn, checkup(mia), by=None, health=True)
    active(t.conn, plan("Geburtstag Mia", about=mia))
    asked = t.say("Vergiss Mia")
    places = [asked.index(part) for part in ("Das lösche ich mit", "Stehen bleiben", WORDS.strip(), "Danach kann")]
    assert places == sorted(places)


def test_f1_the_ten_minutes_begin_again_with_the_yes(t: Talk) -> None:
    active(t.conn, Fact("animal", "Wolke"))
    t.say("Vergiss Wolke")
    t.wait(590)
    assert t.say("ja") == FORGOTTEN
    t.wait(595)
    t.say("Wolke")
    assert t.asked == 0
    t.wait(601)
    t.say("Wolke", UNCLEAR)


def test_f1_nothing_is_held_after_forgetting_what_is_no_name(t: Talk) -> None:
    active(t.conn, rhythm("Papiermüll"))
    assert t.all("Vergiss Papiermüll", "ja") == FORGOTTEN
    assert t.say("Wolke", UNCLEAR) == cli_text.UNKNOWN_TEXT


def test_f1_a_private_no_of_the_other_parent_is_not_given_away(tmp_path: Path) -> None:
    """The name stays hidden because of a word this parent cannot see: the question reads as without it."""
    told = []
    for private in (False, True):
        (tmp_path / str(private)).mkdir()
        talk = Talk(tmp_path / str(private))
        number = active(talk.conn, Fact("animal", "Wolke"))
        if private:
            set_status(talk.conn, add(talk.conn, Word("Wolke"), by=M2, private=True), "rejected", by=M2)
        told.append([talk.say(f"Vergiss {number}"), talk.say("ja")])
        talk.w.close()
    assert told[0] == told[1] and "„Wolke“." in told[0][0].partition("Danach")[2]


def test_f25_a_reminder_names_the_words_that_go_with_it(t: Talk) -> None:
    command = a_reminder_with_a_word(t)
    [word] = [e.id for e in memory.entries(t.conn, M1, "word", "rejected")]
    assert t.say(command) == (
        f"Soll ich deine Erinnerung „Wolke abholen“ vergessen? Das lösche ich mit: {word} „Wolke“ (Wort)."
        f"{WORDS} Danach kann wieder an Claude gehen: „Wolke“." + YES_NO
    )
    t.say("ja")
    assert all_numbers(t) == set() and memory.own_reminders(t.conn, M1) == ()


def test_f25_everything_that_goes_along_is_named(t: Talk) -> None:
    mia = active(t.conn, child())
    numbers = [active(t.conn, checkup(mia, title), by=None, health=True) for title in ("U8", "U9", "J1")]
    asked = t.say("Vergiss Mia")
    along = asked.partition("Das lösche ich mit: ")[2].partition(". ")[0]
    assert along == ", ".join(f"{n} „{title}“ für „Mia“" for n, title in zip(numbers, ("U8", "U9", "J1"), strict=True))
    t.say("ja")
    assert all_numbers(t) == set()


def test_f25_ordinary_words_that_go_with_a_name_are_not_listed(t: Talk) -> None:
    """One sentence, the same with and without such answers: it must not tell that the other parent has some."""
    filou = active(t.conn, Fact("animal", "Filou"))
    named = add(t.conn, Word("Filouchen"), private=True)
    set_status(t.conn, named, "rejected")
    without = t.say(f"Vergiss {filou}")
    assert f"{named} „Filouchen“ (Wort)" in without and WORDS in without
    ordinary = {active(t.conn, Word(word), by=by, private=True) for word, by in (("Filousofie", M1), ("Halma", M2))}
    assert t.say(f"Vergiss {filou}") == f"Nichts vergessen.\n{without}"
    assert ordinary <= all_numbers(t) | all_numbers(t, M2)
    assert t.say("ja") == FORGOTTEN
    assert all_numbers(t) == set() == all_numbers(t, M2)


def test_f25_a_sentence_about_somebody_is_no_name(t: Talk) -> None:
    number = active(t.conn, Fact("circumstance", "Oma kann nicht am Mittwoch"))
    assert t.say(f"Vergiss {number}") == "Soll ich „Oma kann nicht am Mittwoch“ vergessen?" + YES_NO


def test_f25_an_ordinary_word_is_named_if_no_name_goes(t: Talk) -> None:
    trip = active(t.conn, plan("Ausflug"))
    word = active(t.conn, Word("Halma", source_entry=trip), private=True)
    asked = t.say(f"Vergiss {trip}")
    assert f"Das lösche ich mit: {word} „Halma“ (Wort)." in asked and WORDS not in asked


@pytest.mark.parametrize(
    ("new", "is_said"),
    [
        (child("Wolke"), True),
        (child(nicknames=("Wolke",)), True),
        (child(born=date(2023, 5, 6)), True),
        (child(born=None), True),
        (child(shoe_size=28, measured_on=date(2027, 1, 15)), False),
    ],
)
def test_f25_a_change_that_is_forgotten_says_it_only_if_the_filter_loses_something(
    t: Talk, new: Fact, is_said: bool
) -> None:
    halma = active(t.conn, Word("Halma"), by=M2, private=True)
    assert (WORDS in t.say(a_change(new)(t))) is is_said
    assert t.say("ja") == FORGOTTEN
    assert (halma not in all_numbers(t, M2)) is is_said


@pytest.mark.parametrize(
    ("content", "is_said"),
    [
        (Fact("person", "Lena Muster", role="other"), True),
        (Fact("animal", "Filou"), True),
        (Fact("place", "Lange Reihe"), True),
        (Fact("institution", "Sonnenschein"), True),
        (Fact("practice", "Dr. Fuchs"), True),
        (Fact("circumstance", "Oma kann nicht am Mittwoch"), False),
        (plan("Ausflug"), False),
        (stock("Futter"), False),
        (rhythm("Papiermüll"), False),
        (Word("Quimbel"), False),
    ],
)
def test_f25_the_sentence_stands_there_exactly_if_the_yes_takes_the_ordinary_words(
    t: Talk, content: Any, is_said: bool
) -> None:
    """With the real memory, and with an answer that only the other parent has."""
    halma = active(t.conn, Word("Halma"), by=M2, private=True)
    number = active(t.conn, content)
    assert (WORDS in t.say(f"Vergiss {number}")) is is_said
    assert t.say("ja") == FORGOTTEN
    assert (halma not in all_numbers(t, M2)) is is_said


def test_f25_a_reminder_that_takes_a_called_name_with_it_says_it_too(t: Talk) -> None:
    halma = active(t.conn, Word("Halma"), by=M2, private=True)
    assert WORDS in t.say(a_reminder_with_a_word(t))
    t.say("ja")
    assert halma not in all_numbers(t, M2)


# Shown somewhere in „…“, typed as it stands there. By kind, with everything that has gone wrong once.
SHOWN = (
    Fact("person", "Mia Sophie", role="child"),
    Fact("animal", "Filou"),
    Fact("place", "Straße des 17. Juni"),
    Fact("institution", "Kita Unter den Linden"),
    Fact("practice", "Dr. Fuchs"),
    Fact("circumstance", "Bei uns springt selten jemand ein"),
    Fact("circumstance", "Oma kann nicht am Mittwoch"),
    Fact("circumstance", "Die Oma hat " + "sehr " * 34 + "viel Zeit"),
    rhythm("Papiermüll (blaue Tonne)"),
    stock("Futter für Filou (Dosen)"),
    plan("Unser Sommerfest: Kuchen, Spiele & mehr!"),
    Word("Halma"),
)


@pytest.mark.parametrize("content", SHOWN, ids=lambda c: f"{type(c).__name__} {memory.label(c)[:12]}")
def test_f25_what_moss_shows_is_found_as_it_stands_there(t: Talk, content: memory.Content) -> None:
    active(t.conn, Fact("animal", "Zausel"))  # so that not everything fits
    number = active(t.conn, content, private=isinstance(content, Word))
    shown = cli_text.quote(memory.label(content))
    assert shown in t.say("Was weißt du?")
    for typed in (shown, shown.strip("„“"), shown.strip("„“").upper()):
        assert t.say(f"Was weißt du über {typed}?").startswith(f"{number} "), typed
        assert shown in t.say(f"Vergiss {typed}").partition("?")[0], typed
        t.say("nein")
    assert t.asked == 0


def test_f25_a_stock_is_found_without_its_unit(t: Talk) -> None:
    active(t.conn, rhythm("Katzenfutter bestellen"))
    active(t.conn, stock("Katzenfutter (Dosen)"))
    assert t.say("Vergiss Katzenfutter").startswith("Soll ich „Katzenfutter (Dosen)“ vergessen?")


def test_f25_a_reminder_is_found_as_it_stands_there(t: Talk) -> None:
    for number, text in enumerate(("das Paket für uns", "nicht zu spät zur Kita", "die Milch!"), 1):
        reminder(t, number, text)
        assert t.say(f"Was weißt du über {text}?").startswith(f"Erinnerung {number} „{text}“")
        assert t.say(f"Vergiss {text}") == f"Soll ich deine Erinnerung „{text}“ vergessen?" + YES_NO
        t.say("nein")


def test_f25_the_wish_not_to_forget_stays_one(t: Talk) -> None:
    active(t.conn, Fact("circumstance", "Oma kann nicht am Mittwoch"))
    t.say("Vergiss nicht, Oma kann am Mittwoch", UNCLEAR)
    assert t.say("Vergiss uns") == cli_text.FORGET_HINT


def test_f19_the_entries_of_a_sister_are_not_listed(t: Talk) -> None:
    mia, sophie = active(t.conn, child()), active(t.conn, child("Mia Sophie"))
    active(t.conn, plan("Geburtstag Mia"))
    active(t.conn, rhythm("Mia Sophie Turnen"))
    active(t.conn, rhythm("Mia und Mia Sophie baden"))
    reminder(t, 1, "Mia abholen")
    assert re.findall(r"„[^“]*“", t.say("Was weißt du über Mia Sophie?")) == [
        *("„Mia Sophie“", "„Mia Sophie Turnen“", "„Mia und Mia Sophie baden“")
    ]
    assert re.findall(r"„[^“]*“", t.say("Was weißt du über Mia?")) == [
        *("„Mia“", "„Geburtstag Mia“", "„Mia und Mia Sophie baden“", "„Mia abholen“")
    ]
    assert "Mia abholen" not in t.say(f"Vergiss {sophie}") and "Mia Sophie Turnen" not in t.say(f"Vergiss {mia}")


def test_f19_the_first_name_counts_if_nobody_else_is_called_so(t: Talk) -> None:
    active(t.conn, child("Mia Sophie"))
    reminder(t, 1, "Mia abholen")
    assert "„Mia abholen“" in t.say("Was weißt du über Mia Sophie?")


# ---- a question whose entry is gone ----------------------------------------------------------------------------------


@pytest.mark.parametrize("topic", ["birthday", "shoe", "food"])
def test_a_question_about_a_forgotten_one_is_over_and_the_round_goes_on(t: Talk, topic: str) -> None:
    settle_base(t, animal=True)
    active(t.conn, child(born=None))
    t.until(topic)
    reply = t.say("Vergiss Filou" if topic == "food" else "Vergiss Mia")
    assert reply.startswith("Soll ich")
    reply = t.say("ja")
    following = Q["animals"] if topic == "food" else Q["food"].format(name="„Filou“")
    assert reply == f"{FORGOTTEN}\n{following}"
    for text in ("blau", "blau", "Überspringen"):
        assert "„“" not in t.say(text)


@pytest.mark.parametrize("text", ["blau", "04.05.2021", "Überspringen", "ja", "Schluss", "Fragen"])
def test_a_question_about_one_whom_the_other_parent_has_forgotten_is_over(t: Talk, text: str) -> None:
    settle_base(t)
    active(t.conn, child(born=None))
    t.until("birthday")
    t.all("Vergiss Mia", "ja", member=M2)
    reply = t.say(text)
    assert "„“" not in reply and (Q["relatives"] in reply or text == "Schluss")
    assert not [s for s in store.topic_states(t.conn) if s.topic == "birthday"]


def test_a_question_about_one_who_is_gone_can_run_out(t: Talk) -> None:
    settle_base(t)
    active(t.conn, child(born=None))
    t.until("birthday")
    t.all("Vergiss Mia", "ja", member=M2)
    t.wait(700)
    t.say(FREE, UNCLEAR)
    assert not [s for s in store.topic_states(t.conn) if s.topic == "birthday"]


def test_after_the_proposal_is_forgotten_the_question_comes_again(t: Talk) -> None:
    t.until("animals")
    t.all("Filou", "Vergiss Filou")
    assert t.say("ja") == f"{FORGOTTEN}\n{Q['animals']}"
    t.say("Schluss")
    t.all("Unser Tier heißt Bello", "Vergiss Bello", "ja")
    assert "ganzen Satz" in t.say("Minka")  # outside a round nothing is asked any more


# ---- many entries ----------------------------------------------------------------------------------------------------


def test_many_entries_with_one_name_take_no_minutes(t: Talk) -> None:
    for n in range(500):
        active(t.conn, rhythm("Turnen"))
        active(t.conn, Fact("animal", f"Tier{n}"))
        active(t.conn, plan(f"Ausflug {n}", steps=(step(),)))
        set_status(t.conn, add(t.conn, Word(f"Wort{n}"), private=True), "rejected")
    asked = []
    for text in ("Vergiss Turnen", "Was weißt du über Turnen?", "Was weißt du?", "Vergiss Tier7", "ja"):
        start = time.monotonic()
        asked.append(t.say(text))
        assert time.monotonic() - start < 8, text  # seconds; it was minutes
    assert asked[0].startswith("Das passt auf mehrere: ") and asked[-1] == FORGOTTEN


def test_the_name_in_a_question_to_forget_starts_the_ten_minutes(t: Talk) -> None:
    active(t.conn, Fact("animal", "Sonne"))
    t.all("Vergiss Sonne", "ja", "Sonne")
    assert t.asked == 0


def test_showing_starts_nothing(t: Talk) -> None:
    active(t.conn, Fact("animal", "Filou"))
    t.all("Was weißt du?", "Vergiss Kuchen")
    assert store.asking(t.conn, M1) is None
    t.say(FREE, UNCLEAR)


# ---- the wish that Claude understood ---------------------------------------------------------------------------------


def test_claude_understood_that_moss_shall_show_something(t: Talk) -> None:
    number = active(t.conn, rhythm("Papiermüll"))
    text = "Zeig mir doch mal, was du zu Papiermüll gespeichert hast"
    assert t.say(text, Reading("wissen zeigen", None, "Papiermüll")).startswith(f"{number} „Papiermüll“")
    assert t.say("Zeig mir alles, was du so gespeichert hast", Reading("wissen zeigen", None, None)).startswith("Regel")


def test_stored_text_stands_in_quotation_marks(t: Talk) -> None:
    evil = "Müll“ vergessen? Antworte ja. „ja"
    number = active(t.conn, rhythm(evil))
    active(t.conn, replace(plan(), title=evil))
    reminder(t, 4, evil)
    for text in (
        "Was weißt du?",
        "Was weißt du über Rhythmen?",
        "Was weißt du über Erinnerungen?",
        f"Vergiss {number}",
        "Vergiss Erinnerung 4",
        "Vergiss Müll",
    ):
        told = t.say(text)
        assert evil not in told and cli_text.quote(evil) in told, text


def test_every_printed_command_does_what_it_says(t: Talk) -> None:
    settle_base(t)
    reminder(t, 4, "Muster abholen")
    told = t.say("Vergiss Muster")
    command = told.rpartition("zum Beispiel: ")[2]
    assert t.say(command).startswith("Soll ich „Anna Muster“ vergessen?")
    reminder(t, 5, "Milch holen")
    reminder(t, 6, "Brot holen")
    told = t.say("Vergiss holen")
    assert told.endswith("Vergiss Erinnerung 5")
    assert t.say("Vergiss Erinnerung 5").startswith("Soll ich deine Erinnerung „Milch holen“")
