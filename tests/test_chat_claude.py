"""Part W13-2: a talk with Claude in the chat: who answers, the one yes, and what happens if Claude does not answer."""

import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from time import monotonic
from typing import Any

import pytest
from llm_world import EngineWorld, FakeClock
from local_world import Small
from test_talk import OSTSEE, act, add_plan, called, raw, texts, world

from moss import (
    agreed,
    chat,
    chat_facts,
    chat_over,
    chat_plans,
    confirm,
    keep,
    local,
    memory,
    more,
    operations,
    protocol,
    protocol_file,
    receipt,
    store,
    switch,
    talk,
    talk_probe,
)
from moss.__main__ import looks_ahead
from moss.assign_probe import Household
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Failed
from moss.cli_text import (
    BACK_HINT,
    BEFORE_QUESTION_TEXT,
    CLAUDE_NOTICE,
    DOWN_TEXT,
    ENTRY_FAILED_TEXT,
    HELP_ALL_TEXT,
    NOT_AGREED_TEXT,
    NOT_CHANGED_TEXT,
    NOT_NOTED_TEXT,
    NOT_SURE_TEXT,
    RELEASE_HINT,
    RELEASE_KEPT_TEXT,
    RELEASE_OVER_TEXT,
    RELEASE_TEXT,
    STAYS_STORED_TEXT,
    UNDONE_TEXTS,
    WHAT_HOUR_TEXT,
    WITH_YOU_TEXT,
)
from moss.late import Knew, Spoken
from moss.scheduler import TZ
from moss.talk import GAP_TEXT

MINUTE = 60


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Household]:
    with talk_probe.household() as made:
        made.conn.execute("VACUUM INTO ?", (str(tmp_path / "moss.sqlite3"),))
    (tmp_path / "moss.sqlite3").chmod(0o600)
    with closing(store.open_store(tmp_path / "moss.sqlite3")) as conn:
        found = replace(made, conn=conn)
        conn.execute("UPDATE reminder SET done_at = done_at - 999999 WHERE outcome = 'sent'")  # no reminder rings
        restart()
        for member in (found.writer, found.other):
            for text in ("Hallo", *["Überspringen"] * 6):  # the questions about the family
                say(found, text, None, -20, who=member)
            assert not chat_facts.asked_at(conn, member, found.now)
        restart()
        yield found
        restart()


def restart() -> None:
    """All that moss has in memory only."""
    for memory_only in (talk._turns, receipt._texts, chat_plans._states, protocol._left_out, confirm._held):
        memory_only.clear()


def say(
    home: Household,
    text: str,
    w: EngineWorld | None,
    minute: int = 0,
    *,
    who: int | None = None,
    knew: Knew | None = None,
) -> str:
    at = datetime.fromtimestamp(home.now + minute * MINUTE, TZ)
    engine, member = None if w is None else w.engine, home.writer if who is None else who
    out = chat.respond(home.conn, member, Inbound(CLI_LOCAL, text), at, engine=engine, knew=knew)
    return "\n\n".join(one.text for one in out)


def stored(home: Household) -> str:
    """All of the store but the question that waits."""
    lines = (line for line in home.conn.iterdump() if not re.match(r'INSERT INTO "(?:question|gathered|meta)"', line))
    return "\n".join(lines)


def cake(home: Household) -> dict[str, Any]:
    return act("übergeben", called(home, "Kuchen bestellen"), person="anderer Elternteil")


REMIND = act("erinnern", tag="05.02.2027", zeit="09:00", text="Bücherei")
BOOKS = "erinner mich am freitag um 9 an die bücherei und den kuchen bestellt jonas"

# ---- who answers -------------------------------------------------------------------------------------------------

# What the help of moss says, each line once. A new line of the help without an example here turns the test red.
EXAMPLES = (
    *("ja", "nein", "plane Sommerfest am 5. Juli", "zeig 14", "antwort 14: 8 Kinder", "erledigt 37"),
    *("verschiebe 37 auf Freitag", "ich 37", "37 wartet", "vorbereiten 14: Einladung", "erledigt", "später"),
    *("Erinnere mich morgen um 15 Uhr an das Paket", "Papiermüll jeden Mittwoch", "Regel: freitags Pizza"),
    *("Kopf leeren: Turnbeutel, Geschenk", "Beim nächsten Schwimmen: Badekappe einpacken", "Was ist am Samstag?"),
    *("Wie lange reicht das Futter?", "Was weißt du?", "Vergiss 14", "Fragen", "Land unter", "Pause", "Weiter"),
    *("Ich bin Dienstag bis Donnerstag weg", "Kita zu: 7.5., 2.8. bis 20.8.", "Einspielen", "Protokoll an"),
    *("Feedback: Termin wird nicht erkannt", "Hilfe alles", "zurück", "Was ist offen?", "frag Claude"),
)


def test_every_command_of_the_help_is_for_the_code(home: Household) -> None:
    assert set(switch.FORMS) == set(more._FRONT)
    w = world()
    for line in HELP_ALL_TEXT.splitlines()[1:]:
        if re.search(r"[:?,]", line):
            assert any(one in line or one.partition(":")[0].partition(" 14")[0] in line for one in EXAMPLES), line
    for n, text in enumerate(EXAMPLES):
        if text in ("ja", "nein", "erledigt", "später"):  # only while something waits: below
            continue
        restart()
        say(home, text, w, 20 * n)
        assert w.claude.reads == 0, text


@pytest.mark.parametrize(
    "text",
    [
        *("wann machen wir eigentlich pause im garten, und was ist am samstag?", "das mit 37 wartet noch oder"),
        *("ich dachte das land unter lied singen die am freitag", "er hat erledigt gesagt aber stimmt das auch"),
        *("hilfe ich hab den turnbeutel vergessen was nun", "vielleicht plane ich das sommerfest doch nicht"),
        *("ja aber erst am freitag", "ja", "nein", "ok", "danke"),
    ],
)
def test_the_same_words_in_a_sentence_are_for_claude(home: Household, text: str) -> None:
    w = world(raw("Das sehe ich auch so."))
    assert say(home, text, w).startswith("Das sehe ich auch so.") and w.claude.reads == 1
    assert texts(w)[0] == text


@pytest.mark.parametrize(
    "text",
    [
        *("Kopf leren: Seife, Steuer", "Kopf leeren: Seife, Steuer", "Feedback: Seife fehlt", "Protokoll aus"),
        *("das ist privat: Seife besorgen", "die Seife für Jonas, erzähl jonas nichts davon"),
        *("Geschenk für Jonas: Seife", "Mika hat Fieber, Seife kaufen", "Betreuung 7.5.: Seife"),
        *("18 wartet auf Seife, bis 20.2.", "die flötenstunde macht jonas", "die Seife steht für jonas im keller"),
    ],
)
def test_what_stays_here_goes_nowhere_also_not_with_the_next_message(home: Household, text: str) -> None:
    w = world(raw("Gut."))
    say(home, text, w)
    assert w.claude.reads == 0
    say(home, "gut, dann reicht das für heute erst mal", w, 20)
    assert w.claude.reads == 1
    for word in ("Seife", "Steuer", "Fieber"):
        assert word not in w.claude.calls[0].body.decode()


# ---- the yes -----------------------------------------------------------------------------------------------------


def test_one_yes_carries_out_all_of_it_and_nothing_before(home: Household) -> None:
    w, before = world(raw("Gern.", REMIND, cake(home))), stored(home)
    asked = say(home, BOOKS, w)
    lines = ("Ich erinnere dich am Fr 05.02. um 09:00 Uhr: „Bücherei“", "„Kuchen bestellen“: Das macht Jonas")
    assert asked.startswith("Gern.") and all(f"• {line}" in asked for line in lines)
    assert asked.endswith(agreed.ALL_FIT_TEXT) and stored(home) == before
    restart()  # the question is in the store
    done = say(home, "ja", w, 1)
    assert not any(line in done for line in lines) and "Jonas liest es im nächsten Briefing." in done
    assert BACK_HINT in done and "„Bücherei“ (Vergiss Erinnerung" in done
    after = stored(home)
    assert after.count("Bücherei") > before.count("Bücherei") and after != before
    assert "für dich" in say(home, "was ist offen?", None, 2, who=home.other)
    say(home, "zurück", w, 3)  # the step, not the reminder: that is what the reply has said
    assert stored(home).count("Bücherei") == after.count("Bücherei")
    assert w.claude.reads == 1


@pytest.mark.parametrize(("answer", "minute"), [("nein", 1), ("ja", 11), ("Was ist offen?", 1)])
def test_without_a_yes_in_time_nothing_is_done(home: Household, answer: str, minute: int) -> None:
    w, before = world(raw("", cake(home)), raw("Worauf bezieht sich das?")), stored(home)
    say(home, "den kuchen bestellt jonas", w)
    told = say(home, answer, w, minute)
    if answer == "Was ist offen?":
        assert NOT_AGREED_TEXT in told
    if minute == 11:
        assert UNDONE_TEXTS["talk"] in told
    assert say(home, "ja", w, minute + 1).startswith("Worauf")  # and a later yes finds nothing
    assert stored(home) == before


def test_what_the_other_parent_did_meanwhile_stops_all_of_it(home: Household) -> None:
    w = world(raw("", REMIND, cake(home)))
    say(home, BOOKS, w)
    number = called(home, "Kuchen bestellen").partition(" ")[2]
    say(home, f"ich {number}", None, 1, who=home.other)
    before = stored(home)
    told = say(home, "ja", w, 2)
    assert told.startswith("„Kuchen bestellen“: Das macht inzwischen Jonas.") and NOT_CHANGED_TEXT in told
    assert stored(home) == before


@pytest.mark.parametrize("is_loud", [True, False])
def test_a_fault_in_the_middle_leaves_nothing_behind(
    home: Household, monkeypatch: pytest.MonkeyPatch, is_loud: bool
) -> None:
    w = world(raw("", REMIND, cake(home)))
    say(home, BOOKS, w)
    before = stored(home)
    last = [call for call in _calls(home) if call.is_needed][-1].store
    assert last != "scheduler.add_reminder"  # something is done before it
    monkeypatch.setitem(agreed._CALLED, last, _fails if is_loud else lambda *_, **__: None)
    if not is_loud:
        monkeypatch.setitem(operations._WORKED, last, bool)
    assert say(home, "ja", w, 1).startswith(ENTRY_FAILED_TEXT)
    assert stored(home) == before


def _fails(*_: object, **__: object) -> None:
    raise memory.EntryError


def _calls(home: Household) -> tuple[operations.Call, ...]:
    waiting = confirm.asks_about_a_talk(home.conn, home.writer)
    assert waiting is not None
    found = operations.calls(operations.unpack(waiting.acts), operations.desk(home.conn, home.writer, home.now))
    assert not isinstance(found, str)
    return tuple(found)


def test_only_the_yes_calls_the_functions_of_the_table() -> None:
    assert set(agreed._CALLED) == {name for row in operations.TABLE for name in row.store}
    files = {path.name: path.read_text("utf-8") for path in Path(agreed.__file__).parent.glob("*.py")}
    assert not [name for name, source in files.items() if "agreed._CALLED" in source or "agreed import" in source]
    assert files["agreed.py"].count("_CALLED[") == 1 and files["agreed.py"].count("_carried(") == 2
    users = {name: len(re.findall(r"\bagreed\.carry\b|\bcarry\b.*import", source)) for name, source in files.items()}
    assert {name: n for name, n in users.items() if n and name != "operations.py"} == {"chat.py": 1, "confirm.py": 1}
    assert "answered = confirm.answer(conn, member_id, typed, now_ts, agreed.carry)" in files["chat.py"]


def test_the_reply_says_what_cannot_be_taken_back(home: Household) -> None:
    first, second = (called(home, one) for one in OSTSEE)
    w = world(raw("", act("ablehnen", first), act("annehmen", second)), raw("", REMIND))
    assert "fällt weg, zurücknehmen kann ich das nicht" in say(home, "nimm die fahrt, die andere ostsee kann weg", w)
    told = say(home, "ja", w, 1)
    assert "Schreib: Vergiss" in told and BACK_HINT not in told and "Wer kümmert sich um" in told
    before = stored(home)
    say(home, "zurück", w, 2)
    assert stored(home) == before  # and nothing older is taken back instead
    say(home, "erinner mich am freitag um 9 an die bücherei, und zwar", w, 3)
    assert "Doch nicht? Schreib: Vergiss Erinnerung" in say(home, "ja", w, 4)
    assert "Vergiss Erinnerung" in say(home, "zurück", w, 5)


def test_a_new_appointment_goes_to_the_calendar(home: Household) -> None:
    w = world(raw("", act("eintragen", tag="18.02.2027", zeit="15:30", text="Friseur")))
    assert "ihr seht es beide" in say(home, "am 18.2. um halb vier friseur", w)
    told = say(home, "ja mach", w, 1)
    assert "Doch nicht" not in told and "Google" in say(home, "zurück", None, 1)
    assert "In Google steht es in etwa zwei Minuten" in told and told.count("Gut") == 1
    assert "Friseur" in say(home, "Was ist am 18.2.?", None, 2, who=home.other)


def test_something_new_without_a_day_is_found_again_when_the_day_comes(home: Household) -> None:
    told, asks = "Räume sind oft früh vergeben.", "An welchem Tag ist das?"
    new = act("mitdenken", text="Runder Tisch im Garten")
    w = world(raw(told, new), raw("", {**new, "tag": "05.03.2027"}))
    said = say(home, "im garten wollen wir einen runden tisch machen", w)
    assert said.startswith(f"{told}\n") and asks in said and "Schreib: plane" not in said
    said = say(home, "am 5.3.", w, 1)
    assert f"{talk.NOT_STORED}im garten wollen wir einen runden tisch machen" in texts(w)
    assert said.startswith("„Runder Tisch im Garten“, ") and said.endswith("Soll ich da mitdenken?")
    restart()
    w = world(raw("Wann soll das sein?", new))
    assert say(home, "im garten wollen wir einen runden tisch machen", w, 2) == "Wann soll das sein?"


def test_something_deleted_for_good_needs_a_plain_yes_and_ends_the_talk(home: Household) -> None:
    thing = called(home, "Schwimmkurs für den Sommer suchen")
    w = world(raw("", act("streichen", thing)))
    before = stored(home)
    assert say(home, "den schwimmkurs brauchen wir nicht mehr", w) == (
        "Soll ich den Gedanken „Schwimmkurs für den Sommer suchen“ löschen? Zurück geht das nicht. "
        "Sag ja, wenn es weg soll."
    )
    for unclear in ("ok", "lösch das"):
        assert "sag ja" in say(home, unclear, w, 1)
    assert stored(home) == before and talk._turns
    assert "gelöscht" in say(home, "ja", w, 2)
    assert "Schwimmkurs" not in stored(home) and not talk._turns.get(home.writer)


# ---- nothing gets lost -------------------------------------------------------------------------------------------


def test_what_was_open_is_read_by_claude_and_asked_once_after_the_yes(home: Household) -> None:
    w = world(raw("", REMIND, left=("hundefutter fehlt auch",)), raw("Am Donnerstag."), raw("", REMIND))
    say(home, "erinner mich am freitag um 9 an die bücherei, hundefutter fehlt auch", w)
    say(home, "und was meinst du zum donnerstag", w, 1)
    head = json.dumps(texts(w), ensure_ascii=False)
    assert (
        f"{talk.NOT_STORED}hundefutter fehlt auch" in head
        and f"{talk.NOT_STORED}Ich erinnere dich am Fr 05.02. um 09:00 Uhr: „Bücherei“" in head
    )
    say(home, "ach so, dann die bücherei doch", w, 2)
    told = say(home, "ja", w, 3)
    assert told.count("hundefutter fehlt auch") == 1 and told.count("Bücherei") == 1
    say(home, "ja", w, 4)
    assert "hundefutter" in say(home, "zeig gedanken", w, 5)
    assert "hundefutter" not in say(home, "zeig gedanken", None, 5, who=home.other)
    assert w.claude.reads == 3


MAKLER = "ich treff mich am freitag um 9 mit dem makler"


@pytest.mark.parametrize(
    ("end", "who", "minute"),
    [
        *((None, 0, 1), ("und was gibt es heute abend", 0, 4 * 60), ("erzähl jonas nichts davon", 0, 1)),
        *(("das ist nicht für jonas", 0, 1), ("Vergiss Schwimmkurs für den Sommer suchen", 1, 1)),
    ],
)
def test_what_is_not_stored_goes_with_its_turn(home: Household, end: str | None, who: int, minute: int) -> None:
    """The next day, a secret said afterwards, something deleted by the other parent. Nothing: the null control."""
    w = world(raw("", act("eintragen", tag="05.02.2027", zeit="09:00", text="Makler")), *[raw("Gut.")] * 3)
    say(home, MAKLER, w)
    w.wall.advance(minute * MINUTE)
    if end is not None:
        say(home, end, w, minute, who=(home.writer, home.other)[who])
        say(home, "ja", w, minute, who=(home.writer, home.other)[who])
    say(home, "was meinst du, reicht das so für die garage", w, minute + 1)
    rows = str([tuple(row) for row in home.conn.execute("SELECT * FROM gathered")])
    left = [one for one in texts(w) if "akler" in one]
    assert len(left) == (3 if end is None else 0)  # what the parent said, the question, and that it is not stored
    assert end is None or "Makler" not in rows or minute > 1  # on another day it is not valid
    before = stored(home)
    say(home, "ja", w, minute + 2)
    assert stored(home) == before


@pytest.mark.parametrize(("start", "forgets"), [(0, False), (0, True), (219, False)])
def test_a_proposal_waits_until_midnight_or_until_somebody_forgets(home: Household, start: int, forgets: bool) -> None:
    """A yes right after it. The first row is the null control, the last one begins at 23:56."""
    w = world(raw("", act("eintragen", tag="05.02.2027", zeit="09:00", text="Makler")), *[raw("Gut.")] * 2)
    w.wall.advance(start * MINUTE)
    assert "Makler" in say(home, MAKLER, w, start)
    if forgets:
        say(home, "Vergiss Schwimmkurs für den Sommer suchen", w, start + 1, who=home.other)
        say(home, "ja", w, start + 2, who=home.other)
    w.wall.advance(6 * MINUTE)
    say(home, "ja", w, start + 6)
    assert ("Makler" in stored(home)) == (start == 0 and not forgets)


def test_two_messages_that_are_no_secret_one_by_one_take_their_proposal_along(home: Household) -> None:
    w = world(raw("", act("merken", text="ben bekommt schlecht"), left=("ben bekommt schlecht",)), raw("Gut."))
    say(home, "ben bekommt schlecht", w)
    say(home, "luft", w, 1)
    assert "schlecht" not in str(texts(w))


def test_what_was_refused_is_never_offered_as_a_note(home: Household) -> None:
    w = world(
        raw("", cake(home)), raw("Alles klar."), raw("", REMIND, left=("blumen brauch ich auch noch",)), raw("Gut.")
    )
    say(home, "den kuchen bestellt jonas", w)
    say(home, "nee lass mal, das mach ich lieber selbst irgendwann", w, 1)
    say(home, "erinner mich am freitag um 9 an die bücherei, blumen brauch ich auch noch", w, 2)
    told = say(home, "ja", w, 3)
    assert "blumen brauch ich auch noch" in told and "Kuchen" not in told
    say(home, "nein", w, 4)
    say(home, "was meinst du, reicht das so für die garage", w, 5)
    assert "\nBisher nicht gespeichert: „blumen" in "\n\n".join(texts(w))  # the filter takes no word of moss for a name


def test_a_reminder_ends_the_question_and_not_what_claude_knows_of_it(home: Household) -> None:
    w, before = world(raw("", cake(home)), raw("Meinst du den Kuchen?")), stored(home)
    say(home, "den kuchen bestellt jonas", w)
    confirm.drop_question(home.conn, home.writer)  # what the clock does before it sends
    say(home, "ja machen wir so wie du gesagt hast", w, 1)
    assert f"{talk.NOT_STORED}„Kuchen bestellen“: Das macht ELTERNTEIL_2" in texts(w) and stored(home) == before


def test_an_answer_that_did_not_get_out_was_read_by_nobody(home: Household) -> None:
    w = world(raw("Der Kuchen passt zu Jonas.", cake(home)), raw("Gut."))
    late = Spoken(home.conn, home.now - 60)
    late.begin(home.writer, 1, home.now, home.now)
    say(home, "den kuchen bestellt jonas", w)
    late.lost(home.writer, home.now, home.now + 1)
    say(home, "hallo, hast du das gelesen", w, 1)
    assert not [one for one in texts(w) if "passt zu" in one or talk.NOT_STORED in one]


@pytest.mark.parametrize("no", ["vergiss das", "vergiss es bitte", "zurück", "doch nicht"])
def test_letting_it_go_is_a_no_and_the_talk_goes_on(home: Household, no: str) -> None:
    w, before = world(raw("", cake(home)), raw("Mach das.")), stored(home)
    say(home, "den kuchen bestellt jonas", w)
    assert say(home, no, w, 1) == "Gut, dann nicht. Gespeichert ist nichts." and stored(home) == before
    assert say(home, "ich muss das kostüm noch fertig nähen", w, 3) == "Mach das."
    assert talk.NOT_STORED not in str(texts(w))


def test_what_stays_here_leaves_in_no_other_form_while_a_question_is_open(home: Household) -> None:
    w = world()
    say(home, "Papiermüll jeden Mittwoch", w)
    say(home, "die uhr für jonas abholen", w, 1)
    say(home, "die kita hat am monatg zu", w, 20)
    assert w.claude.reads == 0


def test_a_correction_of_something_private_and_the_day_after_a_visit_stay_here(home: Household) -> None:
    w = world()
    for minute, text in enumerate(("erinnere mich privat an das konto", "am donnerstag um 9", "doch lieber um 10")):
        say(home, text, w, minute)
    restart()
    at = home.now + 20 * MINUTE
    chat_plans._state(home.writer).visits = chat_plans.Visits(at - 60, date(2027, 2, 1))
    say(home, "am 20.2.", w, 20)
    assert w.claude.reads == 0


TIME = "erinnere mich privat an das konto"
ENTER = "trag Konto in den Kalender ein, nur für mich"
THING = "erinnere mich privat morgen um 9"


@pytest.mark.parametrize(
    ("asks", "then"),
    [
        (TIME, "am donnerstag um 9"),
        (TIME, "9"),
        (TIME, "wenn jonas aus dem haus ist"),  # an answer that no rule can read as one
        (ENTER, "am freitag"),
        (ENTER, "sobald die unterschrift da ist"),
        (THING, "an das konto"),
        (THING, "egal, hauptsache jonas merkt nichts"),
    ],
)
def test_whatever_comes_after_a_question_about_something_private_stays(home: Household, asks: str, then: str) -> None:
    w = world(raw("Gut."), raw("Gut."))
    assert "?" in say(home, asks, w) and w.claude.reads == 0
    said = say(home, then, w, 1)
    assert w.claude.reads == 0
    assert "“ erinnern?" not in said or "Nur für dich." in said  # what comes of the answer is private too
    restart()
    assert say(home, "jonas hat den kuchen schon bestellt", w, 15).endswith("Gut.") and w.claude.reads == 1


def test_an_answer_with_a_bare_hour_leads_to_the_next_private_question(home: Household) -> None:
    w = world(raw("Gut."))
    for minute, text in enumerate((TIME, "9", "an den ring beim juwelier")):
        say(home, text, w, minute)
    assert w.claude.reads == 0


def test_a_short_answer_is_for_whom_it_answers(home: Household) -> None:
    w = world(raw("Soll Jonas den Kuchen bestellen?"), raw("Gut, dann so."))
    say(home, "ich schaff das mit dem kuchen nicht", w)
    assert say(home, "👍", w, 1) == "Gut, dann so." and texts(w)[0] == "ja"
    receipt.note_text(home.writer, receipt.LastText("rhythm", home.now + 5 * MINUTE, 14))
    assert "Papiertonne" in say(home, "erledigt", w, 6) and w.claude.reads == 2
    w = world(raw("", act("annehmen", called(home, OSTSEE[1]))))
    say(home, "die fahrt an die ostsee machen wir", w, 7)
    say(home, "ja", w, 8)
    assert "Jonas übernimmt" in say(home, "jonas", w, 9) and w.claude.reads == 1


def test_the_reason_is_what_the_other_parent_did(home: Household) -> None:
    name = called(home, OSTSEE[1])
    w = world(raw("", act("annehmen", name)))
    say(home, "die fahrt an die ostsee machen wir", w)
    say(home, f"ja {name.partition(' ')[2]}", None, 1, who=home.other)
    assert f"„{OSTSEE[1]}“ ist inzwischen schon angenommen." in say(home, "ja", w, 2)


def test_a_step_moved_and_handed_over_leaves_no_report_when_taken_back(home: Household) -> None:
    w = world(raw("", act("verschieben", called(home, "Kuchen bestellen"), tag="05.03.2027"), cake(home)))
    say(home, "den kuchen bestellt jonas, und zwar am 5.3.", w)
    say(home, "ja", w, 1)
    assert len(keep.reports(home.conn, home.other)) == 1
    assert "wieder" in say(home, "zurück", w, 2)
    assert not keep.reports(home.conn, home.other)


def test_after_a_no_or_a_thank_you_the_rest_is_still_there(home: Household) -> None:
    for answer, reads in (("nein", 1), ("danke dir", 2)):
        restart()
        w = world(raw("", REMIND, left=("hundefutter fehlt auch",)), raw("Gern."), raw("Gut."))
        say(home, "erinner mich am freitag um 9 an die bücherei, hundefutter fehlt auch", w)
        say(home, answer, w, 1)
        assert w.claude.reads == reads
        say(home, "und was meinst du zum donnerstag", w, 2)
        unsaved = [one.removeprefix(talk.NOT_STORED) for one in texts(w) if one.startswith(talk.NOT_STORED)]
        assert unsaved == ["hundefutter fehlt auch"] if answer == "nein" else len(unsaved) == 2


def test_a_question_goes_to_claude_if_the_code_finds_nothing(home: Household) -> None:
    for question, reads in (("Wann ist die Schulkonferenz?", 0), ("Wann ist das Fußballspiel?", 1)):
        w = world(raw("Dazu weiß ich nichts."))
        say(home, question, w)
        assert w.claude.reads == reads, question


# ---- a right answer gets through, the wrong one beside it does not -------------------------------------------------

SUNDAY, NIGHT = 4 * 24 * 60 + 15 * 60, 24 * 60 + 5 * 60  # in minutes from Tuesday, 20:15: Sunday 11:15, Thursday 01:15


@pytest.mark.parametrize("is_right", [True, False])
@pytest.mark.parametrize(
    ("message", "what", "right", "line", "wrong", "minute"),
    [
        # the day of the thing itself, also if the message names another one
        (
            "die flötenstunde fängt erst um 18 uhr an, freitag ist ja frei",
            "Flötenstunde Mika",
            act("verschieben", tag="04.02.2027", zeit="18:00"),
            "am Do 04.02. ist jetzt um 18:00 Uhr",
            {"tag": "11.02.2027"},
            0,
        ),
        (
            "die flötenstunde fängt erst um 18 uhr an",
            "Flötenstunde Mika",
            act("verschieben", zeit="18:00"),
            "am Do 04.02. ist jetzt um 18:00 Uhr",
            {"zeit": None},
            0,
        ),
        (
            "papier steht draußen, freitag bin ich unterwegs",
            "Papiertonne rausstellen",
            act("erledigt"),
            "ist erledigt, Mi 03.02.",
            {"tag": "17.02.2027"},
            0,
        ),
        (
            "den kuchen lieber am samstag",
            "Kuchen bestellen",
            act("verschieben", tag="06.02.2027"),
            "am Sa 06.02. dran",
            {"tag": "08.03.2027"},  # its own day is no other one
            0,
        ),
        (
            "den kuchen lieber am samstag",
            "Kuchen bestellen",
            act("verschieben", tag="06.02.2027"),
            "am Sa 06.02. dran",
            {"tag": "20.02.2027"},  # a Saturday, but far from both days
            0,
        ),
        (
            "die flötenstunde am donnerstag fängt erst um 18 uhr an",
            "Flötenstunde Mika",
            act("verschieben", tag="04.02.2027", zeit="18:00"),
            "am Do 04.02. ist jetzt um 18:00 Uhr",
            {"zeit": None},  # nothing would change
            0,
        ),
        (
            "die flötenstunde ist schon morgen, um 18 uhr kommt oma",
            "Flötenstunde Mika",
            act("verschieben", tag="03.02.2027", zeit="17:00"),
            "ist jetzt am Mi 03.02. um 17:00 Uhr",
            {"zeit": "19:00"},
            0,
        ),
        # Jonas is away from Monday the 15th to Friday the 19th
        (
            "jonas kommt erst samstag heim",
            None,
            act("abwesend", tag="15.02.2027", bis="20.02.2027", person="anderer Elternteil"),
            "Jonas ist weg: Mo 15.02. bis Sa 20.02.",
            {"bis": "21.02.2027"},
            0,
        ),
        # the words for it
        (
            "schulkonfernz nicht vergessen, mittwoch um 9",
            None,
            act("erinnern", tag="03.02.2027", zeit="09:00", text="Schulkonferenz"),
            "„Schulkonferenz“",
            {"text": "Turnhalle"},
            0,
        ),
        (
            "fürs lager müssen wir noch etwas basteln",
            None,
            act("merken", text="Etwas basteln"),
            "„Etwas basteln“",
            {"text": "Etwas nähen"},
            0,
        ),
        (
            "meine frau bestellt den kuchen",
            "Kuchen bestellen",
            act("übergeben", person="anderer Elternteil"),
            "Das macht Jonas",
            {"person": "wer schreibt"},
            0,
        ),
        # "next week" on a Sunday, and "tomorrow" in the night
        (
            "den kuchen in der kommenden woche",
            "Kuchen bestellen",
            act("verschieben", tag="17.02.2027"),
            "am Mi 17.02. dran",
            {"tag": "24.02.2027"},
            SUNDAY,
        ),
        (
            "denk morgen um 9 an die blumen",
            None,
            act("erinnern", tag="04.02.2027", zeit="09:00", text="Blumen"),
            "am Do 04.02. um 09:00 Uhr",
            {"tag": "06.02.2027"},
            NIGHT,
        ),
    ],
)
def test_a_right_answer_gets_through_and_the_wrong_one_does_not(
    home: Household,
    message: str,
    what: str | None,
    right: dict[str, Any],
    line: str,
    wrong: dict[str, str | None],
    minute: int,
    is_right: bool,
) -> None:
    named = right if what is None else {**right, "sache": called(home, what)}
    w = world(raw("", named if is_right else {**named, **wrong}))
    w.wall.advance(minute * MINUTE)
    told = say(home, message, w, minute)
    assert (line in told, told.endswith(agreed.FITS_TEXT), w.claude.reads) == (is_right, is_right, 1)


@pytest.mark.parametrize(("above", "fits"), [("Die Turnhalle ist noch frei.", True), ("Der Kuchen fehlt noch.", False)])
def test_da_is_what_moss_has_named_right_above_it(home: Household, above: str, fits: bool) -> None:
    remind = act("erinnern", tag="03.02.2027", zeit="09:00", text="Turnhalle anfragen")
    w = world(raw(above), *[raw("", remind)] * 2)
    say(home, "und was noch?", w)
    assert ("„Turnhalle anfragen“" in say(home, "gib mir da morgen um 9 bescheid", w, 1)) is fits
    assert "Turnhalle" not in say(home, "gib mir morgen um 9 wegen der kerzen bescheid", w, 2)  # that is something else


def test_who_is_away_names_the_absence(home: Household) -> None:
    mine = memory.Gathered("away", memory.Journey(date(2027, 2, 10), date(2027, 2, 12)))
    keep.carry_out(home.conn, home.writer, mine, home.now)
    w = world(*[raw("", act("streichen", called(home, "Anna ist weg")))] * 3)
    for message, is_it in (
        ("ich hab brot geholt", False),
        ("jonas ist nicht weg", False),
        ("ich fahr nicht weg", True),
    ):
        assert ("„Anna ist weg“" in say(home, message, w)) is is_it, message
        restart()


@pytest.mark.parametrize(
    ("message", "day", "told"),
    [
        ("denk samstag an die blumen", "06.02.2027", "am Sa 06.02. um 08:00 Uhr: „Blumen“. Passt das?"),
        ("denk heute an die blumen", "02.02.2027", WHAT_HOUR_TEXT),  # it is evening
        ("denk morgen abend an die blumen", "03.02.2027", "am Mi 03.02. um 18:00 Uhr: „Blumen“. Passt das?"),
        ("denk morgen mittag an die blumen", "03.02.2027", WHAT_HOUR_TEXT),
    ],
)
def test_a_reminder_without_a_time_comes_at_eight(home: Household, message: str, day: str, told: str) -> None:
    w = world(raw("", act("erinnern", tag=day, text="Blumen")))
    assert say(home, message, w).endswith(told)


@pytest.mark.parametrize("has_kino", [True, False])
def test_a_time_that_the_parent_has_said_is_not_replaced(home: Household, has_kino: bool) -> None:
    kino = act("eintragen", tag="05.02.2027", zeit="20:00", text="Kino")
    flowers = act("erinnern", tag="06.02.2027", text="Blumen")
    w = world(raw("", *([kino] if has_kino else []), flowers))
    told = say(home, "freitag um 20 uhr kino, und denk samstag an die blumen", w)
    assert ("08:00" in told) is has_kino and w.claude.reads == 1


@pytest.mark.parametrize(
    ("before", "asked", "zeit", "told"),
    [
        ("denkst du um 18 uhr mit an den kuchen", "An welchem Tag?", None, WHAT_HOUR_TEXT),
        ("denkst du mittags mit an den kuchen", "An welchem Tag?", None, WHAT_HOUR_TEXT),
        ("denkst du abends mit an den kuchen", "An welchem Tag?", None, "um 18:00 Uhr: „Kuchen“. Passt das?"),
        ("denkst du um 18 uhr mit an den kuchen", "An welchem Tag?", "18:00", "um 18:00 Uhr: „Kuchen“. Passt das?"),
        ("denkst du morgens mit an den kuchen", "An welchem Tag?", None, "um 08:00 Uhr: „Kuchen“. Passt das?"),
        ("um 18 uhr hab ich den kuchen gegessen", "Lecker.", None, "um 08:00 Uhr: „Kuchen“. Passt das?"),  # it is over
    ],
)
def test_a_time_said_before_moss_asked_back_is_not_replaced(
    home: Household, before: str, asked: str, zeit: str | None, told: str
) -> None:
    fields = {"tag": "05.02.2027", "text": "Kuchen"} | ({} if zeit is None else {"zeit": zeit})
    w = world(raw(asked), raw("", act("erinnern", **fields)))
    assert say(home, before, w) == asked
    assert say(home, "am freitag dann, der kuchen", w, 1).endswith(told) and w.claude.reads == 2


@pytest.mark.parametrize(("day", "holds"), [("10.02.2027", False), ("12.02.2027", True)])
def test_the_last_day_of_a_thing_is_no_day_to_move_it_to(home: Household, day: str, holds: bool) -> None:
    w = world(raw("", act("verschieben", called(home, "Handwerker im Bad"), tag=day)))
    assert ("Passt das?" in say(home, "die handwerker kommen erst am freitag", w)) is holds


@pytest.mark.parametrize(
    ("text", "is_refused"),
    [
        ("nee, und das mit den tapeten lassen wir auch", True),
        ("nee, lieber erst die kerzen", False),
        ("das mit den tapeten eilt", False),
    ],
)
def test_words_refused_in_words_are_not_asked_about_again(home: Household, text: str, is_refused: bool) -> None:
    w = world(raw("Schön.", left=("tapeten wollte ich noch aussuchen",)), raw("Gut."), raw("", REMIND))
    say(home, "tapeten wollte ich noch aussuchen", w)
    say(home, text, w, 1)
    assert "Passt das?" in say(home, "sag mir freitag um 9 bescheid wegen der bücherei", w, 2)
    assert ("tapeten" in say(home, "ja", w, 3)) is not is_refused


@pytest.mark.parametrize(("minute", "told"), [(6, "Inzwischen hat ein neuer Tag begonnen."), (11, "mehr als 10 Min")])
def test_after_midnight_moss_says_why_a_yes_came_too_late(home: Household, minute: int, told: str) -> None:
    w, start = world(raw("", cake(home))), 23 * 60 + 56 - (20 * 60 + 15)
    w.wall.advance(start * MINUTE)
    assert say(home, "den kuchen bestellt jonas", w, start).endswith("Passt das?")
    before = stored(home)
    w.wall.advance(minute * MINUTE)
    assert told in say(home, "ja", w, start + minute) and stored(home) == before


def test_the_first_sentence_has_to_be_read_before_a_part_takes_the_message(home: Household) -> None:
    w = world(raw("Gut."), raw("Gut."))
    assert say(home, "milch ist alle. die jacke hab ich umgetauscht", w) == "Gut." and w.claude.reads == 1
    say(home, "Unser Hund heißt Bello. die jacke hab ich umgetauscht", w, 1)  # this one is read
    assert w.claude.reads == 1


@pytest.mark.parametrize(
    ("message", "stays"),
    [
        ("besorg jonas noch ein zelt zum geburtstag", True),
        ("davon soll jonas nix mitbekommen", True),
        ("jonas besorgt noch ein zelt zum geburtstag von mika", False),
        ("jonas hat nix mitgebracht", False),
    ],
)
def test_a_present_without_a_word_for_it_stays_here(home: Household, message: str, stays: bool) -> None:
    w = world(raw("Gut."))
    say(home, message, w)
    assert w.claude.reads == (not stays)


def test_a_step_with_a_way_in_it_is_no_address(home: Household) -> None:
    party = next(one for one in operations.desk(home.conn, home.writer, home.now).things.values() if one.kind == "plan")
    memory.add_step(home.conn, home.writer, party.number, "Platz im Garten schaffen", home.now)
    w = world(raw("Gut."))
    say(home, "wir treffen uns 12 Gartenstraße", w)
    listed = [text for text in texts(w) if "im Garten schaffen" in text]
    assert len(listed) == 1 and re.match(r"Schritt \d+: Platz im Garten", listed[0])
    assert "Gartenstraße" not in texts(w)[0]


def test_what_shall_not_be_told_stays_with_the_parent(home: Household) -> None:
    w, secret = world(raw("Gut."), raw("", cake(home))), "verrat jonas nichts"
    home.conn.execute("DELETE FROM undo")  # what this household was made of
    say(home, "der grill ist bestellt", w)
    assert say(home, secret, w, 1) == WITH_YOU_TEXT
    say(home, "den kuchen bestellt jonas", w, 2)
    say(home, "ja", w, 3)
    assert say(home, secret, w, 4) == f"{WITH_YOU_TEXT} {STAYS_STORED_TEXT}"  # Jonas will read of the cake


# ---- without an answer of Claude ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "lost", [Failed("net"), Failed("timeout"), Failed("refusal"), "kein json", raw("Ist notiert.")]
)
def test_a_lost_request_leaves_the_old_answer_and_sends_nothing_more(home: Household, lost: Any) -> None:
    text, before = "was meinst du, reicht das so für die garage", stored(home)
    w = world(lost)
    told = say(home, text, w)
    assert w.claude.reads == 1 and stored(home) == before and told.strip()
    if lost == raw("Ist notiert."):  # Claude has thought, only what it said does not hold
        assert told == NOT_SURE_TEXT
    else:
        assert told.startswith(("Nachdenken kann ich gerade nicht.", "Da komme ich nicht mit."))


def test_which_of_two_with_one_name_is_asked_and_then_done(home: Household) -> None:
    """The whole way: the question of moss, the answer of the parent, the yes."""
    for title, day in (("Hochzeit", date(2027, 2, 20)), ("Sommerfest", date(2027, 2, 27))):
        add_plan(home, title, day, "Stühle leihen")

    def chairs() -> list[int]:  # those for the wedding come first
        things = operations.desk(home.conn, home.writer, home.now).things.values()
        return [one.number for one in things if one.text == "Stühle leihen"]

    wedding, feast = chairs()
    done = raw("Gut, dann sind die da.", act("erledigt", f"Schritt {wedding}"))
    w, before = world(done, done), stored(home)
    asked = say(home, "stühle hab ich", w)
    assert asked.startswith("Welches meinst du: „Stühle leihen“ (Hochzeit, ") and "(Sommerfest, " in asked
    assert stored(home) == before
    assert "Stühle leihen“ (Hochzeit" in say(home, "na die ersten", w, 1)  # an answer is not asked about once more
    say(home, "ja", w, 2)
    assert chairs() == [feast]


def test_words_that_moss_asks_about_make_no_gap(home: Household) -> None:
    """A thought that waits for its yes is no secret before Claude, which has read those very words. Once it is kept
    for the parent alone it is one."""
    message = "und den tee dafür besorg ich"
    w = world(raw("", left=(message,)), raw("Gut."), raw("Gut."))
    assert "„und den tee dafür besorg ich“" in say(home, message, w)
    say(home, "die blumen sind da", w, 1)
    assert f"Gespräch, Elternteil.\n{message}" in texts(w) and GAP_TEXT not in texts(w)
    home.conn.execute(
        "INSERT INTO thought (text, member_id, shared, day, origin, state) "
        "VALUES (?, ?, 0, '2027-02-02', 'parent', 'kept')",
        (message, home.writer),
    )
    say(home, "und sonst?", w, 2)
    assert not any("tee" in text for text in texts(w)) and GAP_TEXT in texts(w)


def test_what_moss_adds_to_an_answer_of_claude_is_told_apart(home: Household) -> None:
    reply = "Gern.\n\nEin Geschenk für Jonas?"
    for own, beside in (((), "Ein Geschenk für Jonas?"), (None, "")):
        turn = chat._Turn(None, reply=reply, free="Gern.", own=own, talks=True)
        chat._go_on_with_the_talk(home.conn, home.writer, "und sonst", home.now, turn, may_stand=True)
        found = talk._turns[home.writer][1][-1]
        assert found is not None and found.beside == beside


def test_after_the_yes_claude_knows_that_it_is_done(home: Household, small: Small) -> None:
    small.ill = ()
    step = called(home, "Turnhalle anfragen")
    w = world(raw("", act("erledigt", step)), raw("Gut."))
    say(home, "turnhalle ist gemacht", w)
    small.ill = ("anfragen“ ist",)
    w.engine = replace(w.engine, here=local.here())
    assert "Turnhalle anfragen" in say(home, "ja", w, 1)
    say(home, "danke, und sonst?", w, 2)
    course = [text for text in texts(w) if text.startswith("Gespräch")]
    assert course[-2:] == ["Gespräch, Elternteil.\nja", "Gespräch, du.\nGut, mache ich so."]


def test_forget_it_is_about_the_talk_and_forget_a_name_is_the_command(home: Household) -> None:
    w = world(*[raw("Gut, dann lassen wir das.")] * 3)
    for n, text in enumerate(("vergiss es, hat sich erledigt", "vergiss das", "ach vergiss es einfach")):
        assert say(home, text, w, n) == "Gut, dann lassen wir das."
    say(home, "Vergiss Filou", w, 4)
    assert w.claude.reads == 3


def test_without_the_release_nothing_goes_out(home: Household) -> None:
    w = world(talks=True)
    w.engine = chat.brain.Engine(w.engine.door, False, w.engine.health, w.engine.wall, True, None, False)
    assert say(home, "was meinst du, reicht das so für die garage", w) and w.claude.reads == 0


# ---- two quick messages ------------------------------------------------------------------------------------------


def test_a_free_sentence_that_crossed_goes_on_with_the_talk(home: Household) -> None:
    w = world(raw("", REMIND), raw("", REMIND | {"zeit": "10:00"}))
    say(home, "erinner mich am freitag um 9 an die bücherei, und zwar", w)
    late = Knew(home.now - 5, lambda at: at, lambda number: None)
    told = say(home, "nee besser um 10", w, knew=late)
    assert "10:00 Uhr" in told and BEFORE_QUESTION_TEXT not in told
    before = stored(home)
    assert BEFORE_QUESTION_TEXT in say(home, "ja", w, knew=late)  # nobody knows what it was for
    assert stored(home) == before
    w = world(raw("Soll Jonas den Kuchen bestellen?"))
    say(home, "und der kuchen, den schaff ich nicht", w, 20)
    late = Knew(home.now + 20 * MINUTE - 5, lambda at: at, lambda number: None)
    assert BEFORE_QUESTION_TEXT in say(home, "ja", w, 20, knew=late) and w.claude.reads == 1


# ---- what is written down ----------------------------------------------------------------------------------------


def test_the_notice_is_true_while_claude_is_there(home: Household) -> None:
    assert CLAUDE_NOTICE in say(home, "Hilfe", world()) and CLAUDE_NOTICE not in say(home, "Hilfe", None)


def test_the_protocol_has_the_kinds_and_not_the_words(home: Household, tmp_path: Path) -> None:
    w = world(raw("Der Kuchen ist Jonas sicher recht.", cake(home)), raw("Gut."))
    say(home, "Protokoll an", w)
    say(home, "den kuchen bestellt jonas", w, 1)
    with closing(sqlite3.connect(protocol_file.path_of(tmp_path / "moss.sqlite3"))) as file:
        [(by, reply)] = file.execute("SELECT by, reply FROM note").fetchall()
    assert (by, reply) == ("claude", protocol.free_answer(["übergeben"])) and "Kuchen" not in reply
    assert talk._turns[home.writer]
    say(home, "Protokoll aus", w, 2)
    assert not talk._turns.get(home.writer)  # nobody writes down, so nothing stays for Claude either


def test_a_receipt_is_for_the_reminder_unless_claude_has_asked(home: Household) -> None:
    [number] = home.conn.execute("SELECT id FROM reminder WHERE outcome = 'sent'").fetchone()
    home.conn.execute("UPDATE reminder SET done_at = ? WHERE id = ?", (home.now - 60, number))
    w = world(raw("Soll Jonas den Kuchen bestellen?"), raw("", cake(home)))
    say(home, "ich schaff das mit dem kuchen nicht", w)
    assert agreed.FITS_TEXT in say(home, "ja", w, 1) and w.claude.reads == 2
    say(home, "nein", w, 2)
    assert "Schuhe" in say(home, "erledigt", w, 3) and w.claude.reads == 2


def test_a_private_thing_that_is_called_like_a_free_answer_makes_no_gap(home: Household) -> None:
    """ "(freie Antwort)" stands in the protocol for what Claude says: that is no word about the "Freibad"."""
    say(home, "merke dir privat: freibad", None, 1)
    say(home, "ja", None, 2)
    w = world(raw("Gut."), raw("Gut."))
    say(home, "die laterne macht mir sorgen", w, 3)
    say(home, "und dann die tapeten", w, 4)
    assert "Gespräch, Elternteil.\ndie laterne macht mir sorgen" in texts(w)


# ---- what only the small model keeps here ------------------------------------------------------------------------

PIG = "das ferkel macht mir sorgen"
PIG_REMINDER = "erinner mich am freitag um 9 an ferkel, bitte ja und danke auch"  # the code reads it on the device


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> Iterator[Small]:
    made = Small()
    made.ill = ("ferkel",)
    monkeypatch.setattr(local, "_model", local.Model(made.path, FakeClock(1000.0)))
    yield made
    made.close()


def guarded(*script: Any) -> EngineWorld:
    w = world(*(script or [raw("Gut.") for _ in range(6)]))
    w.engine = replace(w.engine, here=local.here())
    return w


@pytest.mark.parametrize("release", ["ja", "ok", "👍", "frag Claude", "Ja, frag Claude!"])
def test_a_parent_releases_what_only_the_small_model_has_held(home: Household, small: Small, release: str) -> None:
    """Exactly this message goes, with the time at which it was written, and it is no gap in the next request. Nothing
    of it is in the store or in the protocol."""
    assert "Protokoll" in say(home, "Protokoll an", None)
    before, w = stored(home), guarded()
    assert say(home, PIG, w, 1) == RELEASE_TEXT and w.claude.reads == 0
    assert say(home, release, w, 8) == "Gut."
    first = texts(w)
    assert first[0] == PIG and GAP_TEXT not in first and not any("trotzdem" in one for one in first)
    assert f"{datetime.fromtimestamp(home.now + MINUTE, TZ):%H:%M} Uhr" in first[1]
    say(home, "und dann die tapeten", w, 9)
    assert (
        f"Gespräch, Elternteil.\n{PIG}" in texts(w) and "Gespräch, du.\nGut." in texts(w) and GAP_TEXT not in texts(w)
    )
    say(home, PIG, w, 10)  # the very same text once more needs no second yes
    assert w.claude.reads == 3 and stored(home) == before
    with protocol_file.opened(protocol_file.path_beside(home.conn)) as file:
        entries = protocol_file.entries(file, home.writer)
    assert len(entries) == 4 and not any("ferkel" in f"{one.text}{one.reply}".lower() for one in entries)


@pytest.mark.parametrize(
    "text",
    [
        "mika hat fieber und ferkel",
        "das ferkel ist ein geschenk für jonas",
        "das ist privat: ferkel kaufen",
        "sag jonas nichts von dem ferkel",
        "Betreuung 15.2.: Oma Hilde mit ferkel",
        "kopf leeren: ferkel, steuer",
        "gefehlt hat: das ferkel",
        "die ferkel gmbh hat 19h geschrieben",
    ],
)
def test_no_yes_releases_what_a_rule_of_the_code_keeps_here(home: Household, small: Small, text: str) -> None:
    """Neither is it asked about, nor does a yes help if a rule has come to say so only after the question."""
    for order in ("ja", "frag Claude"):
        restart()
        w = guarded()
        assert RELEASE_TEXT not in say(home, text, w, 1) and confirm.held(home.writer) is None
        say(home, order, w, 2)
        assert not any("ferkel" in one for n in range(w.claude.reads) for one in texts(w, n))
        restart()
        w = guarded()
        confirm.hold(home.writer, confirm.Held(text, home.now + 3 * MINUTE, by_yes=True))
        said = say(home, order, w, 4)
        assert w.claude.reads == 0 and ("nicht" in said), said
        assert not talk.is_released(home.writer, text, home.now + 4 * MINUTE)


def test_null_control_a_message_held_without_a_rule_is_released(home: Household, small: Small) -> None:
    confirm.hold(home.writer, confirm.Held(PIG, home.now + 3 * MINUTE, by_yes=True))
    assert say(home, "ja", w := guarded(), 4) == "Gut." and texts(w)[0] == PIG


def test_a_yes_to_an_offer_of_the_device_releases_nothing(home: Household, small: Small) -> None:
    w = guarded()
    said = say(home, PIG_REMINDER, w, 1)
    assert RELEASE_HINT in said and RELEASE_TEXT not in said and said.endswith("erinnern?")
    before = stored(home)
    say(home, "ja", w, 2)
    assert w.claude.reads == 0 and stored(home) != before and "ferkel" in stored(home)
    restart()
    say(home, PIG_REMINDER, w, 3)
    before = stored(home)
    assert say(home, "frag Claude", w, 4) == "Gut." and texts(w)[0] == PIG_REMINDER
    assert confirm.offered(home.conn, home.writer, home.now + 4 * MINUTE) is None
    say(home, "ja", w, 5)
    assert stored(home).count("ferkel") == before.count("ferkel") - 1  # the offer is gone, and nothing came of it


@pytest.mark.parametrize("case", ["late", "midnight", "other", "message", "no", "unasked", "lost", "unread"])
def test_a_yes_that_is_not_for_this_question_releases_nothing(home: Household, small: Small, case: str) -> None:
    for order in ("ja", "frag Claude"):
        restart()
        w, at = guarded(), 1
        if case == "midnight":
            night = datetime.fromtimestamp(home.now, TZ).replace(hour=23, minute=57)
            at = (int(night.timestamp()) - home.now) // MINUTE
        assert say(home, PIG, w, at) == RELEASE_TEXT
        who, knew = home.writer, None
        if case == "other":
            who = home.other
        elif case == "message":
            say(home, "und dann die tapeten", w, at + 1)
        elif case == "no":
            assert RELEASE_KEPT_TEXT in say(home, "nein", w, at + 1)
            say(home, "nein", w, at + 1)  # nor shall moss keep it as a thought
        elif case == "unasked":
            confirm.drop_question(home.conn, home.writer)
        elif case == "lost":
            confirm.drop_since(home.conn, home.writer, home.now + at * MINUTE)
        elif case == "unread":
            knew = Knew(home.now, lambda made: made + 1, lambda number: None)
        say(home, order, w, at + {"late": 11, "midnight": 4}.get(case, 2), who=who, knew=knew)
        assert not any(PIG in one for n in range(w.claude.reads) for one in texts(w, n))


@pytest.mark.parametrize("text", [PIG, "erinner mich mal ans ferkel"])
def test_an_answer_from_before_the_question_lets_it_wait(home: Household, small: Small, text: str) -> None:
    """Its writer has not read which message it would release. Beside "Wann ...?" only the command could."""
    w = guarded()
    say(home, text, w, 1)
    knew = Knew(home.now, lambda made: made + 1, lambda number: None)
    order = "ja" if text == PIG else "frag Claude"
    assert "vor meiner Frage" in say(home, order, w, 2, knew=knew)
    assert w.claude.reads == 0 and confirm.held(home.writer) is not None
    assert say(home, order, w, 3) == "Gut." and texts(w)[0] == text


def test_what_is_released_holds_no_later_message_back(home: Household, small: Small) -> None:
    small.ill = ("sorgen",)
    w = guarded()
    say(home, PIG, w, 1)
    say(home, "ja", w, 2)
    assert say(home, "das ferkel ist um 5 dran", w, 3) == "Gut." and w.claude.reads == 2


def test_each_of_two_held_messages_needs_its_own_yes(home: Household, small: Small) -> None:
    """Also if the second one is held only because it names what the first one was about."""
    for second in ("das ferkel ist um 5 dran", "der ferkel um 5"):
        restart()
        small.ill = ("sorgen",) if second.startswith("das") else ("ferkel",)
        w = guarded()
        say(home, PIG, w, 1)
        assert say(home, second, w, 2) == RELEASE_TEXT and w.claude.reads == 0
        assert say(home, "ja", w, 3) == "Gut." and texts(w)[0] == second and GAP_TEXT in texts(w)
        say(home, "und dann die tapeten", w, 4)
        assert f"Gespräch, Elternteil.\n{second}" in texts(w) and not any(PIG in one for one in texts(w))


@pytest.mark.parametrize("end", ["zurück", "Vergiss 999", "vergiss das", "lösch das", "midnight", "other", "similar"])
def test_what_ends_a_release_and_what_it_does_not_cover(home: Household, small: Small, end: str) -> None:
    w = guarded()
    say(home, PIG, w, 1)
    say(home, "ja", w, 2)
    assert w.claude.reads == 1
    if end == "other":
        assert say(home, PIG, w, 3, who=home.other) == RELEASE_TEXT and w.claude.reads == 1
        return
    if end == "similar":
        assert say(home, f"{PIG} sehr", w, 3) == RELEASE_TEXT and w.claude.reads == 1
        return
    if end == "midnight":
        w.wall.now += timedelta(days=1)
    else:
        assert RELEASE_OVER_TEXT in say(home, end, w, 3)
        assert RELEASE_OVER_TEXT not in say(home, end, w, 4)  # nothing is released any more
    later = 24 * 60 if end == "midnight" else 16  # moss may have asked what it shall forget: that waits ten minutes
    say(home, "und dann die tapeten", w, later)
    assert w.claude.reads > 1 and not any(PIG in one for one in texts(w))
    assert say(home, PIG, w, later + 1) == RELEASE_TEXT


def test_after_a_no_moss_offers_to_keep_it_and_that_yes_is_only_for_this(home: Household, small: Small) -> None:
    w = guarded()
    assert say(home, "und das ferkel?", w, -9) == RELEASE_TEXT  # nothing that moss would keep
    assert say(home, "nein", w, -8) == f"{RELEASE_KEPT_TEXT} {NOT_NOTED_TEXT}"
    assert "Notiert ist noch nichts." in say(home, PIG, w, 1)
    assert say(home, "nein", w, 2) == f"{RELEASE_KEPT_TEXT}\n{chat_over.KEEP_TEXT}" and PIG not in stored(home)
    say(home, "ja", w, 3)
    assert PIG in stored(home) and w.claude.reads == 0
    say(home, "und dann die tapeten", w, 4)
    assert w.claude.reads == 1 and "Gedanken" not in str(texts(w))  # the offer is about what stays here


def test_silence_or_another_message_keeps_nothing(home: Household, small: Small) -> None:
    w, before = guarded(), stored(home)
    say(home, PIG, w, 40)
    say(home, "und dann die tapeten", w, 41)
    say(home, "ja", w, 42)
    assert stored(home) == before and not any("ferkel" in one for n in range(w.claude.reads) for one in texts(w, n))


def test_no_sentence_denies_what_claude_has_read(home: Household, small: Small) -> None:
    small.ill = ("ferkel", "Ferkel")
    denies = "nicht an Claude"
    w = guarded(raw("", act("mitdenken", text="Ferkel", tag="05.03.2027")))
    assert denies in say(home, f"{PIG} am 5.3.", w, 1)
    assert "mitdenken?" in say(home, "ja", w, 2)
    said = say(home, "ja", w, 3)
    assert "Dazu frage ich Claude jetzt nicht." in said and denies not in said and w.claude.reads == 1
    restart()
    assert denies in say(home, "plane ferkel am 5.3.", w, 20)  # null control: nothing is released


@pytest.mark.parametrize("before", ["nothing", "late", "crossed"])
def test_an_order_with_nothing_to_release_is_not_in_the_talk(home: Household, small: Small, before: str) -> None:
    w, at, knew = guarded(), 1, None
    say(home, "und dann die tapeten", w, at)
    if before != "nothing":
        say(home, PIG, w, 2)
        at = 15 if before == "late" else 3
    if before == "crossed":
        knew = Knew(home.now, lambda made: made + 1, lambda number: None)
    assert say(home, "frag Claude", w, at + 1, knew=knew) != "Gut." and w.claude.reads == 1
    say(home, "und der teppich", w, at + 2)
    assert w.claude.reads == 2 and "und dann die tapeten" in str(texts(w))
    assert not re.search(r"\bfrag\b|zeigen könnte|noch einmal", "\n".join(texts(w)))  # "Turnhalle anfragen" is listed
    assert (GAP_TEXT in texts(w)) == (before != "nothing")


def test_a_release_that_claude_has_not_answered_still_counts(home: Household, small: Small) -> None:
    w = guarded(Failed("net"), raw("Gut."))
    say(home, PIG, w, 1)
    assert say(home, "ja", w, 2) == DOWN_TEXT
    assert say(home, PIG, w, 3) == "Gut." and texts(w)[0] == PIG


def test_what_the_device_has_done_is_not_asked_about(home: Household, small: Small) -> None:
    small.ill = ("kuchen", "Kuchen")
    said = say(home, "kuchen ist bestellt", w := guarded(), 1)
    assert "erledigt" in said and RELEASE_TEXT not in said and RELEASE_HINT not in said and w.claude.reads == 0


# ---- what the small model has not seen yet ------------------------------------------------------------------------


@pytest.fixture
def started(home: Household, small: Small, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], local.Model]]:
    """A start of moss: nothing is known of what the small model has said. Its clock is the real one."""
    monkeypatch.setattr("moss.__main__.wall_clock", lambda: datetime.fromtimestamp(home.now, TZ))
    monkeypatch.setattr(chat, "ON_THE_SPOT", 1.0)
    small.ill = ()

    def start(clock: Callable[[], float] = monotonic, kept: Path | None = None) -> local.Model:
        small.asked.clear()
        local.use(model := local.Model(small.path, clock, kept))
        return model

    start()
    yield start


def listed(home: Household, *members: int) -> set[str]:
    desks = [operations.desk(home.conn, member, home.now) for member in members or (home.writer, home.other)]
    return {text for desk in desks for _, texts in chat.things_to_see(desk) for text in texts if text}


def trips(home: Household) -> list[str]:
    return [called(home, one) for one in OSTSEE]


def test_what_a_message_names_goes_along_right_after_a_start(
    home: Household, small: Small, started: Callable[..., local.Model], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Though the model is too slow for the rest of the list, and that costs the message and its guard nothing."""
    monkeypatch.setattr(chat, "ON_THE_SPOT", 3.0)
    small.silent = lambda text: text in listed_then - {*OSTSEE}
    listed_then = listed(home)
    numbers = [one.partition(" ")[2] for one in trips(home)]
    message = f"{numbers[0]} und {numbers[1]} zusammenlegen"
    w = guarded(raw("Gern."))
    assert say(home, message, w).startswith("Gern.")
    sent = "\n".join(texts(w))
    assert all(f"{one}: " in sent for one in trips(home)) and "Windeln" not in sent
    assert small.judged()[:4] == [message, *OSTSEE, "Windeln"]  # then the proposals
    assert local.here()._fails == 0 and local.here()._spent < 3


def test_moss_says_that_it_still_looks_and_nothing_else_happens(
    home: Household, small: Small, started: Callable[..., local.Model]
) -> None:
    number, before, unseen = trips(home)[0].partition(" ")[2], stored(home), listed(home)
    small.silent = unseen.__contains__
    w = guarded()
    for n, message in enumerate((f"{number} ist doch dasselbe", "die ostsee ist doch dasselbe")):
        assert say(home, message, w, n) == chat.STILL_LOOKING_TEXT
    assert w.claude.reads == 0 and stored(home) == before
    assert not confirm.waiting(home.conn, home.writer) and not talk.open_words(home.writer, home.now)
    assert say(home, "was meinst du zum zauberwald", w, 2).startswith("Gut.")  # it names nothing
    small.silent = lambda text: False
    assert say(home, f"{number} ist doch dasselbe", w, 3).startswith("Gut.")
    assert "Ostsee" in "\n".join(texts(w))


def test_what_is_held_or_not_for_this_parent_gives_no_hint(
    home: Household, small: Small, started: Callable[..., local.Model]
) -> None:
    number, theirs = trips(home)[0].partition(" ")[2], listed(home, home.other)
    assert "Schachabend" not in theirs
    small.ill, small.silent = (OSTSEE[0],), (theirs - {*OSTSEE}).__contains__
    replies = []
    for n, message in enumerate((f"{number} ist doch dasselbe", "der schachabend ist doch dasselbe")):
        w = guarded()
        replies.append(say(home, message, w, n, who=home.other))
        sent = "\n".join(texts(w))
        assert w.claude.reads == 1 and f"Vorschlag {number}: " not in sent and "Schachabend" not in sent
    assert replies[0] == replies[1] == "Gut."
    w = guarded()
    small.silent = theirs.__contains__
    started()
    told = say(home, f"Mika hat Fieber, was ist mit {number}", w, 3, who=home.other)
    assert w.claude.reads == 0 and chat.STILL_LOOKING_TEXT not in told


def test_a_released_message_waits_for_the_list_too(
    home: Household, small: Small, started: Callable[..., local.Model]
) -> None:
    w, message = guarded(), "das ferkel macht mir sorgen wegen der ostsee"
    small.ill, small.silent = ("ferkel",), listed(home).__contains__
    assert RELEASE_TEXT in say(home, message, w, 1)
    assert say(home, "ja", w, 2) == chat.STILL_LOOKING_TEXT and w.claude.reads == 0
    small.silent = lambda text: False
    assert RELEASE_TEXT in say(home, message, w, 4)  # that yes is over
    assert say(home, "ja", w, 5).startswith("Gut.") and texts(w)[0] == message


def test_while_nobody_writes_all_of_the_list_is_seen_the_proposals_first(
    home: Household, small: Small, started: Callable[..., local.Model], capsys: pytest.CaptureFixture[str]
) -> None:
    stock = memory.Stock("Backpapier", 20, date(2027, 2, 1), 400, 3, 3)
    number = memory.propose(home.conn, stock, created_by=home.other, private=False, health=False, now=home.now)
    memory.set_marker(home.conn, f"shown-{home.other}-{number}", "2027-02-01")  # only the other one has read it
    everything = listed(home)
    assert "Backpapier" in everything - listed(home, home.writer)
    looks = looks_ahead(home.conn)
    looks(lambda: len(small.judged()) == 4)
    assert {*small.judged()} == {*OSTSEE, "Windeln", "Backpapier"} and not capsys.readouterr().err
    while local.here().has_waiting():
        looks(lambda: False)
    assert everything <= {*small.judged()}
    looks(lambda: False)
    said = capsys.readouterr().err
    assert re.fullmatch(rf"moss: [\w ]+\. Texte: {len(everything)}, Sekunden: \d+\.\n", said)  # once


def test_a_slow_text_does_not_stop_the_others(
    home: Household,
    small: Small,
    started: Callable[..., local.Model],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(local, "HEALTH", 0.3)
    everything, clock = listed(home), FakeClock(0.0)
    model = started(clock)
    small.silent = lambda text: text == OSTSEE[1]
    looks = looks_ahead(home.conn)
    looks(lambda: everything <= {*small.judged()})
    assert everything <= {*small.judged()}
    assert small.judged().count(OSTSEE[1]) == 1 and not capsys.readouterr().err  # and it is not complete
    small.silent = lambda text: False
    clock.now += local.BACK_OFF
    while model.has_waiting():
        looks(lambda: False)
    assert small.judged().count(OSTSEE[1]) == 2 and "Texte: " in capsys.readouterr().err
    model = started(clock)  # nobody answers at all: then it is not asked about one text after the other
    small.how = "x"
    looks = looks_ahead(home.conn)
    for seconds, asked in ((0, 2), (local.PAUSE - 1, 2), (1, 3)):
        clock.now += seconds
        looks(lambda: False)
        assert len(small.judged()) == asked


def test_a_start_does_not_begin_from_nothing(
    home: Household, small: Small, started: Callable[..., local.Model], tmp_path: Path
) -> None:
    """Only a clear no is kept, of what is stored now, for the same version, and no text can be read there."""
    kept = tmp_path / "moss.sqlite3.gesehen"

    def start(version: str = "1") -> list[str]:
        """What it is asked about until all is seen."""
        small.version = version
        model = started(kept=kept)
        looks = looks_ahead(home.conn)
        looks(lambda: False)
        while model.has_waiting():
            looks(lambda: False)
        return small.judged()

    small.ill = ("Windeln",)
    assert listed(home) <= {*start()}
    assert kept.stat().st_mode & 0o777 == 0o600
    assert re.fullmatch(r"(?:[0-9a-f]{64}\n)+", kept.read_text())
    assert start() == ["Windeln"]
    assert listed(home) <= {*start("2")} and start("2") == ["Windeln"]
    lines = len(kept.read_text().splitlines())
    home.conn.execute("DELETE FROM appointment WHERE title = 'Schulkonferenz'")
    assert start("2") == ["Windeln"] and len(kept.read_text().splitlines()) == lines - 1
    kept.chmod(0o644)  # somebody else could have written it
    assert listed(home) <= {*start("2")}
    started(kept=kept)  # and the first message after a start, before any pass
    assert say(home, "die ostsee ist doch dasselbe", guarded()).startswith("Gut.")
    assert not {*OSTSEE} & {*small.judged()}
