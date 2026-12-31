"""Part W8-4: no sentence is lost, and what is over is asked about once.

Every case looks at the whole store, and has beside it a nearly equal one that must change nothing. The replies come
from `chat.respond`, what moss says by itself from whole rounds. 2027: 14 February is a Sunday. All names are made up.
"""

import re
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from llm_world import ScriptedClaude, make_engine
from memory_world import active, dump, plan, step
from test_agenda import YOURS, at, d
from test_chat_load import calendar
from test_notify import Live

from moss import chat, chat_over, chat_plans, confirm, keep, memory, state, store
from moss.brain import Reading
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.chat_over import KEEP_TEXT
from moss.claude import Failed
from moss.cli_text import CLAUDE_NOTICE
from moss.memory import Gathered

UNCLEAR = Reading("unklar", None, None)
KEPT, LAPSED, PARTY = "Notiert", "„das Bastelgeld“", "„Fasching in der Kita“ war"


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    made = Live(World(tmp_path))
    yield made
    made.w.close()


def say(live: Live, text: str, when: str = "02-10 12:00", member: int = M1, claude: Any = None) -> str:
    now = at(when)
    engine = None if claude is None else make_engine(claude, wall_start=now).engine
    [out] = chat.respond(live.w.conn, member, Inbound(CLI_LOCAL, text), now, engine=engine)
    return out.text


def thoughts(live: Live, member: int) -> list[str]:
    return [one.text for one in keep.thoughts(live.w.conn, member)]


# ---- a sentence that nobody understood ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "answers", "hint", "not_this"),
    [
        ("Turnbeutel flicken", None, "", "ok danke|haha|wie schön"),
        ("Zeckenimpfung für Mika", (), "", "ist die Zeckenimpfung für Mika"),  # health: Claude is not asked
        ("der Kühlschrank macht komische Geräusche", (Failed("limit"),), "", "der Kühlschrank und die"),
        ("meine Schwester heiratet im Juni", (UNCLEAR,), "plane Hochzeit am …\n", "meine Schwester hat geheiratet"),
    ],
    ids=["no_claude", "health", "limit", "occasion"],
)
def test_what_nobody_understood_becomes_a_thought_of_its_writer(
    live: Live, text: str, answers: tuple[Any, ...] | None, hint: str, not_this: str
) -> None:
    def claude() -> ScriptedClaude | None:
        return None if answers is None else ScriptedClaude(*answers)

    before = dump(live.w.conn)
    for other in not_this.split("|"):
        assert KEEP_TEXT not in say(live, other, claude=claude())
    assert dump(live.w.conn) == before

    asked = claude()
    assert say(live, text, claude=asked).endswith(hint + KEEP_TEXT)
    assert asked is None or asked.reads == len(answers or ())
    assert thoughts(live, M1) == []  # nothing before the yes
    assert say(live, "ja", "02-10 12:01").startswith(KEPT)
    assert (thoughts(live, M1), thoughts(live, M2)) == ([text], [])

    live.go("02-14 18:00")
    [mine] = [sent for who, _, sent in live.sent if who == M1]
    assert "1 Gedanke wartet, ansehen: zeig Gedanken" in mine and text in say(live, "zeig Gedanken", "02-14 18:01")
    assert not any(text in sent or "Gedanke" in sent for who, _, sent in live.sent if who == M2)


def test_no_offer_while_something_else_waits(live: Live) -> None:
    say(live, "plane Laternenfest am 28.02.")
    before = dump(live.w.conn)
    assert KEEP_TEXT not in say(live, "Turnbeutel flicken", "02-10 12:01")
    assert dump(live.w.conn) == before
    assert KEEP_TEXT in say(live, "Turnbeutel flicken", "02-10 18:00")  # nobody waits for the plan now


# ---- an offer without its yes ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "rounds", "told", "words"),
    [
        ("02-09 12:00", ("02-09 12:10", "02-09 12:11", "02-09 12:12"), "02-09 12:11", "(morgen 08:00 Uhr)"),
        ("02-09 22:55", ("02-09 23:10", "02-10 06:10", "02-10 06:45", "02-10 06:46"), "02-10 06:45", "(heute 08:00"),
        ("02-09 12:00", ("02-10 09:00", "02-10 09:01"), "02-10 09:00", "Der Zeitpunkt ist inzwischen vorbei."),
    ],
    ids=["by_day", "quiet_hours", "too_late"],
)
def test_a_lapsed_offer_is_told_once(live: Live, asked: str, rounds: tuple[str, ...], told: str, words: str) -> None:
    live.go("02-09 06:45")
    say(live, "Erinnere mich morgen um 8 Uhr an das Bastelgeld", asked)
    for when in rounds:
        live.restart()
        live.go(when)
    found = [(who, when, text) for who, when, text in live.sent if LAPSED in text]
    assert [(who, when) for who, when, _ in found] == [(M1, told)]
    assert words in found[0][2] and "dein Ja fehlte" in found[0][2] and "ja oder nein" not in found[0][2]
    assert confirm.lapsed(live.w.conn, M1, live.now) is None

    before = dump(live.w.conn)
    assert KEPT not in say(live, "ja", rounds[-1])  # an old yes stores nothing
    assert dump(live.w.conn) == before


def test_an_ok_that_comes_too_late_has_had_its_answer(live: Live) -> None:
    live.go("02-09 06:45")
    say(live, "Erinnere mich am Freitag um 8 Uhr an das Bastelgeld", "02-09 12:00")
    assert "Gut, ich erinnere" not in say(live, "ok", "02-09 12:11")
    live.go("02-09 12:12", "02-10 06:45")
    assert not any("Bastelgeld" in text for _, _, text in live.sent) and live.w.reminders() == []

    say(live, "Erinnere mich am Freitag um 8 Uhr an das Bastelgeld", "02-10 12:00")  # nobody has answered this one
    live.go("02-10 12:11")
    assert live.to(M1, LAPSED) == ["02-10 12:11"]


def test_a_lapsed_offer_waits_for_a_pause_and_for_another_question(live: Live) -> None:
    live.go("02-09 06:45")
    say(live, "Pause", "02-09 12:00")  # two hours
    say(live, "Erinnere mich am Freitag um 8 Uhr an das Bastelgeld", "02-09 12:01")
    live.go("02-09 12:12", "02-09 13:59")
    assert not live.to(M1, LAPSED)
    asked = int(at("02-09 13:55").timestamp())
    assert confirm.gather(live.w.conn, M1, Gathered("thoughts", ("Turnbeutel flicken",)), asked)
    live.go("02-09 14:01")
    assert not live.to(M1, LAPSED) and confirm.gathers(live.w.conn, M1)  # its question still waits
    live.go("02-09 14:06", "02-09 14:07")
    assert live.to(M1, LAPSED) == ["02-09 14:06"]


# ---- the morning after -------------------------------------------------------------------------------------------


def test_what_is_open_after_the_day_of_a_plan_is_told_once_to_each_parent(live: Live) -> None:
    conn = live.w.conn
    steps = (
        step("Bastelgeld mitgeben", due_on=d("02-08")),
        step("Kostüm nähen", due_on=d("02-08")),
        step("Fotos bestellen", due_on=d("02-20")),
    )
    number = active(conn, plan("Fasching in der Kita", target_on=d("02-09"), steps=steps))
    active(conn, plan("Umzug im Dorf", target_on=d("02-10"), steps=steps))  # its day is not over
    conn.execute("UPDATE step SET status = 'done' WHERE entry_id = ? AND text = 'Kostüm nähen'", (number,))
    secret = plan("Abend zu zweit", target_on=d("02-07"), steps=(step("Tisch bestellen", due_on=d("02-07")),))
    active(conn, secret, private=True)
    guessed = plan("Sommerfest im Garten", target_on=d("02-09"), target_fixed=False, steps=steps)
    active(conn, guessed)
    for when in ("02-09 06:45", "02-10 06:45", "02-10 06:46"):
        live.go(when)
        live.restart()
    first = conn_step(live, number)
    said = (
        f"{PARTY} gestern. Offen ist noch: „Bastelgeld mitgeben“ ({first}). Ist alles erledigt, schreib: Fasching ist"
    )
    for member in (M1, M2):
        [text] = [text for who, _, text in live.sent if who == member and PARTY in text]
        assert said in text and f"Nicht mehr nötig: streiche {first}" in text
        assert "Umzug im Dorf“ war" not in text and "Sommerfest im Garten“ war" not in text
    # its first morning is the one of the 9th, and only its own parent hears of it
    found = [(who, when, text) for who, when, text in live.sent if "Tisch bestellen" in text and "war am" in text]
    assert [(who, when) for who, when, _ in found] == [(M1, "02-09 06:45")]
    assert "„Abend zu zweit“ war am So 07.02. Offen ist noch: " in found[0][2]
    live.go("02-11 06:45")
    assert [when for _, when, text in live.sent if PARTY in text] == ["02-10 06:45"] * 2


def test_a_step_of_that_plan_stands_once_in_the_morning_and_the_named_sentence_offers_all(live: Live) -> None:
    conn = live.w.conn
    steps = (
        step("Kuchen für Fasching backen", due_on=d("02-08")),  # the sentence names this one too
        step("Bastelgeld mitgeben", due_on=d("02-09"), **YOURS),
        step("Fotos bestellen", due_on=d("02-20")),
    )
    active(conn, plan("Fasching in der Kita", target_on=d("02-09"), steps=steps))
    active(
        conn,
        plan("Umzug im Dorf", target_on=d("02-14"), steps=(step("Laterne holen", due_on=d("02-08"), owner="both"),)),
    )
    assert "Bastelgeld" not in say(live, "Fasching ist erledigt", "02-08 12:00")  # the day is still ahead
    live.go("02-09 06:45", "02-10 06:45")
    for member in (M1, M2):
        *_, text = [text for who, _, text in live.sent if who == member]
        assert text.count("Kuchen für Fasching backen") == 1 and text.count("Bastelgeld mitgeben") == 1
        assert "\nNoch offen\n" in text and text.count("Laterne holen") == 1  # its day is not over
    asked = say(live, "Fasching ist erledigt", "02-10 07:00")
    assert all(one.text in asked for one in steps) and "Laterne" not in asked
    assert not conn.execute("SELECT 1 FROM step WHERE status = 'done'").fetchall()
    live.go("02-11 06:45")
    # asked only once: what a parent has taken stands there as ever, a suggestion for a day that is over does not
    text = live.sent[-1][2]
    assert "\nNoch offen\n" in text and "Bastelgeld mitgeben" in text and "Kuchen für Fasching backen" not in text


def test_a_plan_that_was_called_off_is_not_asked_about_and_the_named_sentence_works(live: Live) -> None:
    conn, day = live.w.conn, d("02-09")
    for title, kind in (("Geburtstag Mika", "backen"), ("Geburtstag Oma", "holen"), ("Mika", "essen")):
        number = active(conn, plan(title, target_on=day, steps=(step(f"Torte {kind}", due_on=day),)))
    calendar(live.w, ("02-09", None, None, "Geburtstag Mika"), ("02-09", None, None, "Geburtstag Oma"))
    say(live, "Geburtstag Oma fällt aus", "02-08 12:00")
    say(live, "keins", "02-08 12:01")
    live.go("02-09 06:45")
    [familie] = store.calendars(conn)
    store.replace_appointments(conn, familie, [], int(at("02-10 05:00").timestamp()))  # it reads from today on
    live.go("02-10 06:45")
    *_, text = [text for who, _, text in live.sent if who == M1]
    assert "„Geburtstag Mika“ war gestern" in text and "„Geburtstag Oma“ war" not in text
    [last] = [one.id for one in memory.entry(conn, M1, number).content.steps]  # type: ignore[union-attr]
    named = re.findall(r"Ist alles erledigt, schreib: (.+?)\.", text)
    assert named == ["Geburtstag Mika ist erledigt", f"erledigt {last}"]
    for one in named:
        assert "komme ich nicht mit" not in say(live, one, "02-10 07:00"), one


def test_what_is_only_about_today_is_no_thought(live: Live) -> None:
    before = dump(live.w.conn)
    for text in (
        *("wir essen heute Pizza", "heute kommt der Schornsteinfeger", "gestern gab es Nudeln mit Soße"),
        *("der Zug hat Verspätung", "Mika geht heute schwimmen"),
    ):
        assert KEEP_TEXT not in say(live, text), text
    assert dump(live.w.conn) == before
    for text in (
        *(
            "wir backen heute und am Freitag Kuchen",
            "heute Schornsteinfeger anrufen",
        ),
        *("Milch, Brot, Butter", "im Mai heiratet meine Schwester"),
        "heute hat Mika die Mütze in der Kita vergessen",
        "Elternbeitrag wird im März teurer",  # a noun of `extra.txt`
    ):
        assert say(live, text).endswith(KEEP_TEXT), text
        say(live, "nein")


def conn_step(live: Live, number: int) -> int:
    [(first,)] = live.w.conn.execute(
        "SELECT id FROM step WHERE entry_id = ? AND text = 'Bastelgeld mitgeben'", (number,)
    ).fetchall()
    return int(first)


# ---- the parent who has never written ----------------------------------------------------------------------------


def test_the_other_parent_is_greeted_once_and_again_after_a_failed_send(live: Live) -> None:
    live.w.conn.execute("DELETE FROM member_state WHERE member_id = ?", (M2,))
    is_down = [True]

    def fail(msg: Outbound) -> None:
        if is_down[0] and msg.recipient.id == "other":
            raise OSError
        Live.send(live, msg)

    live.round._send = fail
    live.go("02-10 06:45")
    assert not state.is_greeted(live.w.conn, M2) and live.to(M2) == []
    is_down[0] = False
    live.go(*(f"02-10 {(at('02-10 06:45') + timedelta(minutes=n)):%H:%M}" for n in range(1, 60)))
    live.restart()
    live.go("02-10 08:00", "02-11 06:45", "02-12 06:45")
    assert len(live.to(M2, "Hallo!")) == 1 and live.to(M1, "Hallo!") == []
    assert [text for who, _, text in live.sent if who == M2][0] == f"{chat_over.GREETING_TEXT}\n\n{CLAUDE_NOTICE}"
    assert not chat_plans.has_asked(M2)
