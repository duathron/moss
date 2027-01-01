"""Part V5, task 5: `prepare`, and what holds for every run. Every answer of Claude is written by hand."""

import sqlite3
import traceback
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from memory_world import active, add, dump, set_status, step
from test_llm_scans import CLAUDE_CALLERS
from test_memory_scans import call_problems, real_sources
from thinking_store import DOOR, Fake, answer, family_store, plan, put_in_place
from thinking_world import idea, outlook_answer

from moss import thinking
from moss.privacy import Filtered
from moss.thinking import Block, CalendarEntry, Event, Order, Prepared

ERNAS_DAY = date(2027, 2, 13)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    yield from family_store(tmp_path)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


def prepare(conn: sqlite3.Connection, number: int, order: str = "Schreib die Einladung", by: int = M1) -> Prepared:
    return thinking.prepare(conn, DOOR, number, order, asked_by=by, now=NOW)


def written(text: str = "Kommt vorbei!", *gaps: str) -> dict[str, Any]:
    return {"text": text, "luecken": list(gaps)}


# ---- F40


@pytest.mark.parametrize("title", ["Geburtstag von Oma Erna", "Geburtstag von Oma Hilde", "Weihnachten"])
def test_f40_a_hidden_day_leaves_as_a_placeholder_and_stands_in_the_text(
    conn: sqlite3.Connection, fake: Fake, title: str
) -> None:
    number = active(conn, plan(title, target_on=ERNAS_DAY))

    def invite(sent: Filtered) -> dict[str, Any]:
        assert sent.birthday is None and "13.02" not in fake.text and "Samstag" not in fake.text
        (day,) = [key for key in sent._back if key.startswith("DATUM")]
        return written(f"Hallo!\nWir feiern am {day}.", "Uhrzeit", "")

    fake.answers = [invite]
    before = dump(conn)
    assert prepare(conn, number) == Prepared(None, "Hallo!\nWir feiern am 13.02.2027.", ("Uhrzeit",))
    assert dump(conn) == before


def test_f40_title_day_steps_and_order_leave_and_nothing_else(conn: sqlite3.Connection, fake: Fake) -> None:
    steps = tuple(step(text, status="open") for text in ("Karten kaufen", "Programm lesen", "Taxi rufen"))
    number = active(
        conn, plan("Theater mit Mika", steps=steps, questions=("Wer geht mit?",), note="Karten waren teuer")
    )
    conn.execute("UPDATE step SET status = 'done' WHERE text = 'Karten kaufen'")
    conn.execute("UPDATE step SET status = 'dropped' WHERE text = 'Programm lesen'")
    fake.answers = [written()]
    assert prepare(conn, number).text == "Kommt vorbei!"
    assert fake.sent[-1].texts == (
        "Das Vorhaben: Theater mit KIND_1, Samstag, 20.02.2027",
        "Schritt: Karten kaufen, erledigt",
        "Schritt: Taxi rufen, offen",
        "Auftrag der Eltern:",
        "Schreib die Einladung",
    )


def test_a_draft_has_only_the_newest_number_of_guests(conn: sqlite3.Connection, fake: Fake) -> None:
    number = active(conn, plan("Kindergeburtstag", questions=("Wie viele Kinder kommen?",)))
    first, asked = "8 Kinder, bei uns daheim, 15 bis 18 Uhr", ("Wie viele Kinder kommen?", "8")
    for waits, left in (
        ([first, "Paul kommt doch nicht, sind jetzt 7 Kinder"],
         ["bei uns daheim, 15 bis 18 Uhr", "UNBEKANNT_1 kommt doch nicht, sind jetzt 7 Kinder"]),
        (["8 Kinder und 3 Erwachsene", "nur noch 7 Kinder"], ["3 Erwachsene", "nur noch 7 Kinder"]),
        ([asked, "sind jetzt 7 Kinder"], ["sind jetzt 7 Kinder"]),
        ([first], [first]),
        # part of them, or somebody else
        ([first, "2 Kinder sind Vegetarier"], [first, "2 Kinder sind Vegetarier"]),
        ([first, "2 Kinder kommen später"], [first, "2 Kinder kommen später"]),
        ([first, "noch 2 Kinder"], [first, "noch 2 Kinder"]),
        ([first, "3 Erwachsene"], [first, "3 Erwachsene"]),
        ([first, "2 Kinder, vegetarisch"], [first, "2 Kinder, vegetarisch"]),
        ([asked, ("Wie viele Kinder essen kein Fleisch?", "2 Kinder")], ["8", "2 Kinder"]),
    ):  # fmt: skip
        fake.answers = [written()]
        assert thinking.prepare(conn, DOOR, number, "Schreib", asked_by=M1, now=NOW, waiting={number: waits}).text
        sent = fake.sent[-1].texts
        assert [sent[n + 1] for n, one in enumerate(sent) if one == thinking.ANSWER + ":"] == left, waits


@pytest.mark.parametrize(
    ("back", "cause"),
    [
        (written("x" * 2000), None),
        (written("x" * 2001), "answer"),
        (written(""), "answer"),
        (written("Kommt", "x" * 1000, "y" * 999), None),
        (written("Kommt", "x" * 1000, "y" * 1000), "answer"),
        (written("Hallo", "Adresse von KIND_7"), "answer"),
        (written("Mehr auf www.example.org"), "answer"),
        ({"text": "Hallo"}, "answer"),
    ],
)
def test_f40_only_a_whole_and_short_answer_is_shown(
    conn: sqlite3.Connection, fake: Fake, back: dict[str, Any], cause: str | None
) -> None:
    number = active(conn, plan())
    fake.answers = [back]
    result = prepare(conn, number)
    assert result.cause == cause and bool(result.text) is (cause is None)


def test_f40_a_private_plan_a_check_up_and_health_send_nothing(conn: sqlite3.Connection, fake: Fake) -> None:
    private = active(conn, plan(), private=True)
    shared = active(conn, plan())
    rejected = add(conn, plan())
    set_status(conn, rejected, "rejected")
    assert prepare(conn, private) == Prepared("private")
    assert prepare(conn, private, by=M2) == Prepared("unknown")  # not even that it exists
    assert prepare(conn, active(conn, plan("Radtour"), health=True)) == Prepared("stays")
    assert prepare(conn, active(conn, plan("Kur"), health=True)) == Prepared("health")
    assert prepare(conn, active(conn, plan("U9", kind="checkup"), health=True)) == Prepared("health")
    assert prepare(conn, shared, "Schreib die Entschuldigung, Mika hat Fieber") == Prepared("health")
    assert prepare(conn, shared, "Text für den Anruf bei Dr. Huber") == Prepared("health")
    assert prepare(conn, rejected) == Prepared("over")
    assert prepare(conn, 99_999) == Prepared("unknown")
    assert fake.sent == []


def test_f27_a_text_that_fails_has_the_cause(conn: sqlite3.Connection, fake: Fake) -> None:
    number = active(conn, plan())
    fake.answers = ["timeout", "budget", "auth"]
    assert [prepare(conn, number).cause for _ in range(3)] == ["timeout", "budget", "off"]
    assert thinking.prepare(conn, None, number, "Liste", asked_by=M1, now=NOW) == Prepared("off")
    assert len(fake.sent) == 3
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute("UPDATE fact SET name = '' WHERE name = 'Oma Erna'")
    assert prepare(conn, number) == Prepared("memory") and len(fake.sent) == 3


@pytest.mark.parametrize("reason", ["blocked", "answer", "budget", "net"])
def test_f27_every_reason_of_the_door_costs_one_call_per_run_and_stores_nothing(
    conn: sqlite3.Connection, fake: Fake, reason: str
) -> None:
    number = active(conn, plan())
    event = Event(date(2027, 2, 1), None, "Turnfest")
    before = dump(conn)
    fake.answers = [reason] * 5
    causes = [
        thinking.think(conn, DOOR, Order("Theater", "person", None, False), (), asked_by=M1, now=NOW).cause,
        thinking.refine(conn, DOOR, number, ("Ja.",), (), asked_by=M1, now=NOW).cause,
        thinking.judge(conn, DOOR, Block((event,), True), (), NOW).cause,
        thinking.think_pick(conn, DOOR, event, (), NOW).cause,
        prepare(conn, number).cause,
    ]
    assert len(fake.sent) == 5 and dump(conn) == before
    assert None not in causes and len(set(causes)) == 1


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE step SET due_on = 'Zwirbel'",
        "UPDATE plan SET target_on = 'Zwirbel'",
        "DELETE FROM plan",
    ],
)
def test_f27_a_damaged_plan_sends_nothing_and_has_a_cause(
    conn: sqlite3.Connection, fake: Fake, capsys: Any, damage: str
) -> None:
    number = active(conn, plan())
    event = Event(date(2027, 2, 1), None, "Turnfest")
    calendar = [CalendarEntry(event.day, None, "Turnfest")]
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute(damage)
    week = thinking.outlook(conn, calendar, NOW)
    judged = thinking.judge(conn, DOOR, Block((event,), True), (), NOW)
    picked = thinking.think_pick(conn, DOOR, event, (), NOW)
    results = [
        week,
        thinking.think(conn, DOOR, Order("Theater", "person", None, False), (), asked_by=M1, now=NOW),
        thinking.refine(conn, DOOR, number, (), (), asked_by=M1, now=NOW),
        judged,
        picked,
        prepare(conn, number),
    ]
    assert [r.cause for r in results] == ["memory"] * 6 and fake.sent == []  # type: ignore[attr-defined]
    assert picked.leftover is not None
    for rest in (week.rest, judged.rest, (picked.leftover,), thinking.choose(conn, week, []).rest):
        assert [(left.title, left.reason) for left in rest] == [("Turnfest", "unjudged")]
    assert "Zwirbel" not in repr(results) + "".join(capsys.readouterr())


def test_f27_a_damaged_row_never_shows_its_value(conn: sqlite3.Connection) -> None:
    number = active(conn, plan())
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute("UPDATE plan SET target_on = 'Zwirbel'")
    for read in (lambda: thinking._entry(conn, M1, number), lambda: thinking._entries(conn, M1, "plan", "active")):
        with pytest.raises(thinking._DamagedError) as error:
            read()
        assert "Zwirbel" not in "".join(traceback.format_exception(error.value))


# ---- F28: nothing becomes active


@pytest.mark.parametrize(
    "plant",
    [
        "memory.activate(conn, 1, 2, 3)\n",
        "x = memory.activate\n",
        "from moss.memory import activate\n",
        "from moss import confirm\nconfirm.ask(conn, 1, 'forget', 0, entry_id=1)\n",
    ],
)
def test_f28_a_run_that_makes_something_active_is_found(plant: str) -> None:
    source = real_sources()["thinking.py"]
    assert call_problems({"thinking.py": source}) == []
    assert call_problems({"thinking.py": source + "\n" + plant}) != []


def in_place(files: dict[str, str]) -> list[str]:
    """The files of `src` that name the place where tests and the measuring script put stored answers."""
    return [
        n for n, source in files.items() if "_ask_claude" in source and (n == "thinking.py" or "thinking" in source)
    ]


def test_f28_only_the_module_itself_names_the_place_of_the_call() -> None:
    files = real_sources()
    assert in_place(files) == ["thinking.py"] and "ask" in CLAUDE_CALLERS["thinking.py"]
    assert files["thinking.py"].count("_ask_claude") == 2 and files["thinking.py"].count("claude.ask(") == 1
    assert "brain.py" in in_place(files | {"brain.py": files["brain.py"] + "\nthinking._ask_claude = None\n"})


def test_f35_the_question_about_a_day_begins_at_one_place() -> None:
    files = real_sources()
    assert [name for name, source in files.items() if thinking.NOT_PLANNED.strip() in source] == ["thinking.py"]
    assert files["thinking.py"].count(thinking.NOT_PLANNED) == 1 and "NOT_PLANNED" in files["chat_plans.py"]


def test_f28_after_every_run_nothing_new_is_active(conn: sqlite3.Connection, fake: Fake) -> None:
    def states() -> list[tuple[str, int]]:
        return conn.execute("SELECT status, count(*) FROM entry WHERE status != 'proposed' GROUP BY status").fetchall()

    before = states()
    event = Event(date(2027, 2, 1), None, "Turnfest")
    fake.answers = [answer(), answer(), outlook_answer(idea(zieltag="2027-02-20")), answer(), written()]
    number = thinking.think(conn, DOOR, Order("Theater", "person", None, False), (), asked_by=M1, now=NOW).number
    assert number is not None
    number = thinking.refine(conn, DOOR, number, ("Ja.",), (), asked_by=M1, now=NOW).number
    assert thinking.judge(conn, DOOR, Block((event,), True), (), NOW).cause is None
    assert thinking.think_pick(conn, DOOR, event, (), NOW).number is not None
    assert number is not None and prepare(conn, number).cause is None
    assert states() == before and fake.answers == []


# ---- F29: no content in a log, an error or a `repr`

CANARY = "Knuffelwurz"


@pytest.mark.parametrize("failure", [None, "answer", "blocked", "budget", "key", "net", "timeout", "canary"])
def test_f29_no_run_shows_what_it_is_about(
    conn: sqlite3.Connection, fake: Fake, capsys: Any, caplog: Any, failure: str | None
) -> None:
    number = active(conn, plan(f"{CANARY} feiern"))
    event = Event(date(2027, 2, 1), None, CANARY)
    calendar = [CalendarEntry(event.day, None, CANARY)]
    order = Order(CANARY, "person", None, False)
    text = [{"text": CANARY, "tag": "2027-02-01", "ersetzt": None, "geschenk_fuer": "kein Geschenk"}]
    good = [
        answer(schritte=text, titel=CANARY, anlass=CANARY, warum_jetzt=CANARY),
        answer(schritte=text, titel=CANARY),
        outlook_answer(idea(CANARY, zieltag="2027-03-20")),
        answer(schritte=text, titel=CANARY),
        written(CANARY, CANARY),
    ]
    if failure == "canary":  # a field too many, a foreign placeholder, a link
        good = [one | {CANARY: CANARY} for one in good]
    fake.answers = [failure] * 5 if failure not in (None, "canary") else good  # type: ignore[list-item]
    week = thinking.outlook(conn, calendar, NOW)
    results = [
        week,
        thinking.think(conn, DOOR, order, calendar, asked_by=M1, now=NOW),
        thinking.refine(conn, DOOR, number, (CANARY,), calendar, asked_by=M1, now=NOW),
        judged := thinking.judge(conn, DOOR, week.blocks[0], calendar, NOW),
        thinking.choose(conn, week, [judged]),
        thinking.think_pick(conn, DOOR, event, calendar, NOW),
        prepare(conn, number, CANARY),
    ]
    out = capsys.readouterr()
    assert CANARY not in "".join([*map(repr, [*results, order, *calendar]), out.out, out.err, caplog.text])
