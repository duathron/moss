"""Part W6-4: the steps of the last time, for Claude and for the parents (plan rows 4-1 to 4-7). Every answer of
Claude is written by hand: whether it really leaves things out or puts them earlier only a real run can show."""

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from feasts import feast
from memory_world import active, add
from test_chat_plans_think import Chat, open_plans
from thinking_store import DOOR, Fake, answer, content, family_store, link, plan, put_in_place, tag
from thinking_world import step

from moss import chat_plans, keep, memory, thinking
from moss.memory import Fact, Plan, Step
from moss.thinking import Event, Order

FEAST = date(2027, 2, 20)
OLD = {"Einladungen": "move 8, move 6, done 5", "Deko": "drop", "Kuchen backen": "done 0"}
TOLD = [
    "Beim letzten Mal: „Einladungen“, zweimal verschoben, erledigt 5 Tage vor dem Fest",
    "Beim letzten Mal: „Deko“, gestrichen",
    "Beim letzten Mal: „Kuchen backen“, erledigt am Tag des Festes",
]
THEN = "(„Geburtstag Mika“, 04.11.2026)"
GONE = f"Beim letzten Mal {THEN} gestrichen, darum nicht dabei: "
SOONER = f"Früher als beim letzten Mal {THEN}, weil ihr es verschoben habt: "


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    chat_plans._states.clear()
    for c in family_store(tmp_path):
        link(c, "Erika Muster", "Jonas Muster")
        yield c
    chat_plans._states.clear()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


def birthday(*steps: dict[str, Any], **more: Any) -> dict[str, Any]:
    return answer(*steps, **({"titel": "Geburtstag Feier", "anlass": "Geburtstag"} | more))


def think(conn: sqlite3.Connection, fake: Fake, *, private: bool = False, by: int = M1) -> list[str]:
    fake.answers.append(birthday())
    got = thinking.think(conn, DOOR, Order("Geburtstag feiern", "person", FEAST, private), (), asked_by=by, now=NOW)
    assert got.cause is None
    return told(fake)


def refine(conn: sqlite3.Connection, fake: Fake) -> list[str]:
    number = add(conn, plan("Fest im Garten", occasion="Geburtstag"))
    fake.answers.append(birthday())
    assert thinking.refine(conn, DOOR, number, ("Zehn Kinder.",), (), asked_by=M1, now=NOW).cause is None
    return told(fake)


def think_pick(conn: sqlite3.Connection, fake: Fake) -> list[str]:
    fake.answers.append(birthday())
    assert thinking.think_pick(conn, DOOR, Event(FEAST, None, "Geburtstag im Garten"), (), NOW).cause is None
    return told(fake)


def told(fake: Fake) -> list[str]:
    return [text for text in fake.sent[-1].texts if text.startswith(thinking.LAST_TIME)]


# ---- 4-1: what goes along ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("run", [think, refine, think_pick])
def test_4_1_every_run_gets_the_steps_of_the_last_time(
    conn: sqlite3.Connection, fake: Fake, run: Callable[[sqlite3.Connection, Fake], list[str]]
) -> None:
    feast(conn, {"Altes": "done 2"}, on=date(2026, 6, 1))
    old = feast(conn, OLD)
    assert run(conn, fake) == TOLD
    assert memory.marker(conn, f"learned-{open_plans(conn)[-1]}") == str(old)


def test_4_1_null_the_first_time_sends_what_it_sent_before(conn: sqlite3.Connection, fake: Fake) -> None:
    feast(conn, OLD, title="Umzug", occasion="Umzug")
    feast(conn, {"Torte": "drop", "Deko": "drop"})  # called off: that teaches nothing
    assert think(conn, fake) == []


def test_4_1_the_last_time_is_the_last_feast_and_the_one_of_this_child(conn: sqlite3.Connection, fake: Fake) -> None:
    """One old step of Mika is ticked off long after the feast of Ben."""
    active(conn, Fact("person", "Ben Muster", role="child"))
    feast(conn, {"Schatzsuche": "done -200"}, on=date(2026, 2, 20), title="Mikas Geburtstag")
    feast(conn, {"Zauberer": "done 1"}, on=date(2026, 8, 5), title="Geburtstag Ben")
    for text, there in (
        ("Geburtstag", "Zauberer"),
        ("Mikis Geburtstag", "Schatzsuche"),
        ("Bens Geburtstag", "Zauberer"),
    ):
        fake.answers.append(birthday())
        thinking.think(conn, DOOR, Order(f"{text} feiern", "person", FEAST, False), (), asked_by=M1, now=NOW)
        [line] = told(fake)
        assert there in line


def test_4_1_a_day_in_a_step_goes_without_the_distance_to_the_feast(conn: sqlite3.Connection, fake: Fake) -> None:
    """Both together would be the day of the birthday, and that one is hidden."""
    feast(conn, {"Am 3.11. Kuchen backen": "done 1", "Torte": "done 1"})
    first, second = think(conn, fake)
    assert first.endswith("“, erledigt") and second.endswith("“, erledigt 1 Tag vor dem Fest")


@pytest.mark.parametrize(("rest", "there"), [("done 3", True), ("", False)])
def test_4_1_an_occasion_is_over_with_all_that_extends_it(
    conn: sqlite3.Connection, fake: Fake, rest: str, there: bool
) -> None:
    first = feast(conn, {"Deko": "drop", "Torte": "done 1"})
    feast(conn, {"Musik": rest}, title="Ergänzung: Geburtstag Mika", extends=first)
    found = [line.split("„")[1].split("“")[0] for line in think(conn, fake)]
    assert found == (["Deko", "Torte", "Musik"] if there else [])


def test_4_1_at_most_twenty_steps_and_none_older_than_a_year(conn: sqlite3.Connection, fake: Fake) -> None:
    feast(conn, OLD, on=date(2025, 12, 1))
    assert think(conn, fake) == []
    first = feast(conn, {f"Sache {n}": "done 5" for n in range(15)})
    feast(conn, {f"Ding {n}": "done 5" for n in range(15)}, title="Ergänzung: Geburtstag", extends=first)
    assert len(think(conn, fake)) == 20


def test_4_1_a_plan_is_not_its_own_last_time(conn: sqlite3.Connection, fake: Fake) -> None:
    """Everything of the feast is done before its day, and a parent goes on with what extends it."""
    first = feast(conn, {"Deko": "done 5"}, on=FEAST - timedelta(days=30))
    conn.execute("UPDATE plan SET target_on = ? WHERE entry_id = ?", (FEAST.isoformat(), first))
    more = add(conn, plan("Ergänzung: Geburtstag", occasion="Geburtstag"))
    memory.set_marker(conn, f"extends-{more}", str(first))
    fake.answers.append(birthday())
    thinking.refine(conn, DOOR, more, ("Zehn Kinder.",), (), asked_by=M1, now=NOW)
    assert len(fake.sent) == 1 and told(fake) == []


# ---- 4-2, 4-3: private and health --------------------------------------------------------------------------------


def test_4_2_the_steps_of_a_private_plan_never_leave(conn: sqlite3.Connection, fake: Fake) -> None:
    feast(conn, OLD, by=M1, private=True, note="Mehr Saft kaufen.")
    assert think(conn, fake) == [] and "Mehr Saft" not in fake.text and "Erledigt" not in fake.text
    assert think(conn, fake, private=True) == []  # not for the same person either
    assert "Mehr Saft kaufen." in fake.text and "Erledigt: Geburtstag" in fake.text  # both as before
    assert think(conn, fake, private=True, by=M2) == [] and "Mehr Saft" not in fake.text
    feast(conn, OLD)  # null control: a shared one goes along, also in the private order
    assert think(conn, fake, private=True) == TOLD


def test_4_2_the_shared_time_before_counts_and_nothing_tells_of_the_private_one(
    conn: sqlite3.Connection, fake: Fake
) -> None:
    feast(conn, OLD, on=date(2026, 6, 1))
    first = think(conn, fake)
    feast(conn, {"Kette kaufen": "drop"}, by=M1, private=True)
    assert think(conn, fake, by=M2) == first == TOLD


@pytest.mark.parametrize(
    ("steps", "health"),
    [
        (OLD, True),
        ({"Impfpass suchen": "drop", "Zahnarzt anrufen": "done 5"}, False),
    ],
)
def test_4_2_nothing_about_health_leaves_or_is_told(
    conn: sqlite3.Connection, fake: Fake, steps: dict[str, str], health: bool
) -> None:
    feast(conn, steps, health=health)
    assert think(conn, fake) == []
    assert GONE not in Chat(conn)(f"zeig {open_plans(conn)[-1]}")


def test_4_2_a_title_about_health_keeps_all_its_steps_here(conn: sqlite3.Connection, fake: Fake) -> None:
    feast(conn, OLD, title="Geburtstag nach der Impfung")
    assert think(conn, fake) == []


@pytest.mark.parametrize("ill", ["Fiebersaft einpacken", "Bei Dr. Huber anrufen"])
def test_4_3_one_step_about_health_falls_away_and_the_rest_goes(conn: sqlite3.Connection, fake: Fake, ill: str) -> None:
    feast(conn, {ill: "drop", **OLD})
    assert think(conn, fake) == TOLD and "Huber" not in fake.text and "saft" not in fake.text


# ---- 4-4: what the parents read ----------------------------------------------------------------------------------


@pytest.fixture
def say(conn: sqlite3.Connection, fake: Fake) -> Chat:
    return Chat(conn)


def test_4_4_the_reply_and_the_message_of_sunday_say_what_the_last_time_changed(say: Chat, fake: Fake) -> None:
    feast(say.conn, OLD | {"Mitgebsel": "drop"})
    fake.answers.append(birthday(step("Einladungen verschicken", "2027-02-01"), step("Kuchen backen", "2027-02-19")))
    assert "letzten Mal" not in say("plane Geburtstag am 20.2.")  # not in the first answer, it is short
    reply = say("alles")
    expected = [
        f"{GONE}„Deko“, „Mitgebsel“.",
        f"{SOONER}„Einladungen verschicken“.",
    ]
    assert [line for line in reply.splitlines() if "letzten Mal" in line] == expected
    [number] = open_plans(say.conn)
    for member in (M1, M2):
        assert "\n".join(expected) in (chat_plans.plan_text(say.conn, member, number, NOW) or "")


def test_4_4_what_claude_proposes_all_the_same_is_not_called_left_out(say: Chat, fake: Fake) -> None:
    first = feast(say.conn, OLD | {"Mitgebsel": "drop", "Musik": "drop"})
    feast(say.conn, {"Musik": "done 1"}, title="Ergänzung: Geburtstag", extends=first)  # done in the end
    fake.answers.append(birthday(step("Dekoration besorgen", "2027-02-10"), step("Einladungen", "2027-02-17")))
    say("plane Geburtstag am 20.2.")
    reply = say("alles")
    assert f"{GONE}„Mitgebsel“.\n" in reply and SOONER not in reply  # three days before is later than five


def test_4_4_five_titles_in_a_line(say: Chat, fake: Fake) -> None:
    dropped = "Luftballons Girlande Musik Zauberer Clown Piñata Feuerwerk".split()
    feast(say.conn, dict.fromkeys(dropped, "drop") | {"Torte": "done 1"})
    fake.answers.append(birthday(step("Kuchen backen", "2027-02-10")))
    say("plane Geburtstag am 20.2.")
    assert "„Clown“ und 2 weitere." in say("alles")


def test_4_4_the_lines_speak_of_what_claude_was_told_and_of_nothing_else(say: Chat, fake: Fake) -> None:
    old = feast(say.conn, OLD)
    fake.answers.append(birthday(step("Torte", "2027-02-19")))
    assert "letzten Mal" not in say("plane Mikas Party am 20.2.") and told(fake) == []
    fake.answers.append(birthday(step("Torte", "2027-02-19"), titel="Party im Garten", anlass="Kinderfest"))
    say("plane Geburtstag am 20.2.")
    assert f"{GONE}„Deko“." in say("alles") and told(fake) == TOLD
    number = open_plans(say.conn)[-1]
    feast(say.conn, {"Zauberer": "drop", "Torte": "done 1"}, on=date(2026, 12, 20))
    shown = say(f"zeig {number}")
    assert f"{GONE}„Deko“." in shown and "Zauberer" not in shown
    say(f"dazu {number}: Musik aussuchen")  # the proposal gets a new number, and the note goes with it
    before, number = number, open_plans(say.conn)[-1]
    assert number != before and f"{GONE}„Deko“." in say(f"zeig {number}")
    fake.answers.append(birthday(step("Torte", "2027-02-18"), titel="Party im Garten", anlass="Kinderfest"))
    say(f"antwort {number}: a) Zehn Kinder")
    say("fertig")  # this run has no last time: "Kinderfest" was never there
    number = open_plans(say.conn)[-1]
    assert told(fake) == [] and "letzten Mal" not in say(f"zeig {number}")
    memory.set_marker(say.conn, f"learned-{number}", str(old))
    memory.forget(say.conn, M1, entry_id=old)
    assert "letzten Mal" not in say(f"zeig {number}")
    assert memory.marker(say.conn, f"learned-{number}") is None
    say.engine = None
    assert "letzten Mal" not in say("plane Geburtstag am 21.2.")  # moss has only noted it


def test_4_4_a_private_last_time_is_in_no_line(say: Chat, fake: Fake) -> None:
    feast(say.conn, OLD, by=M1, private=True)
    fake.answers.append(birthday(step("Kuchen backen", "2027-02-10")))
    assert "letzten Mal" not in say("plane privat Geburtstag am 20.2.") and len(fake.sent) == 1


# ---- 4-5: put off is not moved -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("did", "said"),
    [
        ("move 6, done 5", "einmal verschoben, erledigt"),
        ("off 6, done 5", "erledigt"),
        ("move 14, done 5", "erledigt"),  # to an earlier day: nothing was late
    ],
)
def test_4_5_only_a_later_day_that_a_parent_has_named_counts(
    conn: sqlite3.Connection, fake: Fake, did: str, said: str
) -> None:
    old = feast(conn, {"Einladungen": did})
    assert think(conn, fake) == [f"Beim letzten Mal: „Einladungen“, {said} 5 Tage vor dem Fest"]
    new = add(
        conn, plan("Geburtstag", steps=(Step("Einladungen", date(2027, 2, 1), False, "open"),), questions=("Wo?",))
    )
    memory.set_marker(conn, f"learned-{new}", str(old))
    assert (SOONER in (chat_plans.plan_text(conn, M1, new, NOW) or "")) is ("verschoben" in said)


# ---- 4-6: names and days -----------------------------------------------------------------------------------------


def test_4_6_the_names_of_the_last_time_are_placeholders(conn: sqlite3.Connection, fake: Fake) -> None:
    feast(conn, {"Mika und Oma Erna abholen, Tel. 0203 123456": "done 1"})
    [line] = think(conn, fake)
    sent = fake.sent[-1]
    assert tag(sent, "Mika Muster") in line and tag(sent, "Oma Erna") in line
    assert not any(word in line for word in ("Mika", "Erna", "0203"))


@pytest.mark.parametrize("marked", [True, False])
def test_4_6b_what_was_hidden_then_stays_hidden(conn: sqlite3.Connection, fake: Fake, marked: bool) -> None:
    """A name that is an ordinary word and was forgotten since, and the day of that birthday."""
    rose = active(conn, Fact("person", "Sonne", role="child", born_on=date(2020, 11, 3)))

    def reply(sent: Any) -> dict[str, Any]:
        return birthday(step(f"Torte für {tag(sent, 'Sonne')} am {tag(sent, '3.11.')} holen", "2027-02-10"))

    fake.answers.append(reply)
    order = Order("Geburtstag von Sonne feiern, sie wird am 3.11. sieben", "person", FEAST, False)
    number = thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW).number
    [only] = [s for s in content(conn, number).steps if "Torte" in s.text]
    assert "Sonne" in only.text and "3.11." in only.text and number is not None and only.id is not None
    conn.execute("UPDATE entry SET status = 'active', decided_by = ?, decided_at = ? WHERE id = ?", (M1, NOW, number))
    for one in content(conn, number).steps:
        assert one.id is not None
        memory.change_step(conn, M1, one.id, "done", NOW)
    first = feast(conn, {"Saal": "done 9"})  # what hides them is the note of the extension, not of the plan itself
    memory.set_marker(conn, f"extends-{number}", str(first))
    memory.forget(conn, M1, entry_id=rose)
    if not marked:  # null control: it is the note of that plan that hides them
        conn.execute("DELETE FROM hidden_value")
    [line] = [line for line in think(conn, fake) if "Saal" not in line]
    assert "Torte" in line
    assert ("Sonne" in line or "3.11." in line) is not marked


# ---- 4-7: before moss kept what happened -------------------------------------------------------------------------


def test_4_7_old_plans_know_only_done_and_dropped(conn: sqlite3.Connection, fake: Fake) -> None:
    number = feast(conn, OLD)
    conn.execute("DELETE FROM step_event")
    assert keep.history(conn, M1, number) == ()
    assert think(conn, fake) == [
        "Beim letzten Mal: „Einladungen“, erledigt",
        "Beim letzten Mal: „Deko“, gestrichen",
        "Beim letzten Mal: „Kuchen backen“, erledigt",
    ]


def test_a_damaged_row_stops_the_run_and_tells_nothing(conn: sqlite3.Connection, fake: Fake) -> None:
    old = feast(conn, OLD)
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute("UPDATE step_event SET day = 'x' WHERE kind = 'done'")
    got = thinking.think(conn, DOOR, Order("Geburtstag feiern", "person", FEAST, False), (), asked_by=M1, now=NOW)
    assert got.cause == "memory" and fake.sent == []
    new = add(conn, plan("Geburtstag", questions=("Wo?",)))
    memory.set_marker(conn, f"learned-{new}", str(old))
    assert "Wo?" in (shown := chat_plans.plan_text(conn, M1, new, NOW) or "") and "letzten Mal" not in shown


def test_a_feast_of_several_days(conn: sqlite3.Connection, fake: Fake) -> None:
    number = feast(conn, {"Müll wegbringen": "done -3", "Zelt aufbauen": "done -1"})
    conn.execute("UPDATE plan SET end_on = '2026-11-06' WHERE entry_id = ?", (number,))
    found = memory.entry(conn, M1, number)
    assert found is not None and isinstance(found.content, Plan) and replace(found.content).end_on is not None
    assert [line.rpartition(", ")[2] for line in think(conn, fake)] == [
        "erledigt 1 Tag nach dem Fest",
        "erledigt am Tag des Festes",
    ]
