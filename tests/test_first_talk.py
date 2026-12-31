"""Part W10-1: the first real talk about a child's birthday, and what a parent types while a plan asks something.

Everything goes through `chat.respond`, with an empty list and with the entered family. Every answer of Claude is
written by hand, nothing leaves the house.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import FakeClock
from thinking_store import DOOR, Fake, answer, content, family_store, link, put_in_place, stored
from thinking_world import question, step

from moss import brain, chat, chat_plans, keep, late, memory, receipt
from moss.brain import Engine, Health, Understanding, Wish
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Fact
from moss.privacy import Filtered

FIRST = "Mika Muster wird am 20. Februar 6, wir wollen mit ein paar Kindern feiern."
SECOND = """Mika Muster ist meine Tochter. 
Feier am 20.02. Ab 14 Uhr am Spielplatz „Sandkiste“. Motto ist „Wüste“.
Muss nicht extra angefragt werden als Location.
Es kommen 5 befreundete Kinder aus der Kita (Emil, Paul, Frieda, Clara und Ida)

Einladungen müssen noch erstellt werden.
5. Ja
6. Ja zusammen mit 5
7 ja

F muffins am Geburtstag mitbringen( falls Wochenende, dann am Montag)
G, fällt dieses Jahr aus
H mehrere Veganer in der Gruppe

Noch Fragen offen?"""  # noqa: W291 - as it was typed
THIRD = "Alle ja, a. 20.02. Geburtstag\nB. Mehrere Veganer in der Gruppe"
SECRET_WORDS = ("Geschenk für einen von euch", "nur für dich", "Nur für dich")

QUESTIONS = (
    "Wollt ihr zu Hause, draußen oder an einem gebuchten Ort feiern?",
    "Feiert ihr mit den Kindern am Geburtstag selbst oder an einem anderen Tag?",
    "Wie viele Kinder sollen eingeladen werden?",
    "Was wünscht sich das Geburtstagskind für die Feier?",
    "Wer ist bei der Feier dabei und hilft mit?",
    "Wird auch in der Kita gefeiert, sodass ihr dafür etwas mitbringen müsst?",
    "Soll es zusätzlich eine Feier mit Verwandten geben?",
    "Gibt es etwas, das ein Kind nicht essen darf?",
)


def party(*steps: str, fragen: Any = QUESTIONS, titel: str = "Geburtstag", **more: Any) -> dict[str, Any]:
    texts = steps or (
        "Ort und Uhrzeit festlegen",
        "Gästeliste besprechen",
        "Einladungen verteilen",
        "Spiele planen",
        "Deko besorgen",
        "Kuchen backen",
        "Geschenk besorgen und einpacken",
    )
    made = [
        step(text, f"2027-02-{n:02}", geschenk_fuer="jemand anderes" if "Geschenk" in text else "kein Geschenk")
        for n, text in enumerate(texts, 1)
    ]
    return answer(*made, titel=titel, anlass=titel, fragen=[question(text) for text in fragen], **more)


def planned_again(sent: Filtered) -> dict[str, Any]:
    """Claude takes the first five questions for answered by the text, and asks about the food once more."""
    return party(
        "Einladungen erstellen",
        "Einladungen verteilen",
        "Muffins ohne Ei und Milch backen",
        fragen=(QUESTIONS[7], "An welchem Tag ist der Geburtstag selbst?", "Was essen die Kinder nicht?"),
        geklaert=[sent.texts.index(text) + 1 for text in QUESTIONS[:5]],
    )


class Talk:
    """The real way of a message. Claude takes for a plan what `plans` names, and for what `intents` says; every message
    it is asked is kept. It takes `takes` seconds to understand, and `rings`: a reminder goes out in that time."""

    def __init__(self, conn: sqlite3.Connection, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
        self.conn, self.claude, self.asked, self.at_once = conn, claude, list[str](), list[str]()
        self.plans, self.intents = {FIRST, SECOND, THIRD}, dict[str, Any]()
        self.takes, self.rings = 0, False
        self.engine = Engine(DOOR, True, Health(FakeClock(0.0), print), lambda: NOW_DT)

        def understand(text: str, now: datetime, engine: Any, family: Any, here: Any = None) -> Understanding:
            self.asked.append(text)
            code, late = brain.by_code(text, now), now + timedelta(seconds=self.takes)
            if self.rings:
                rung = int(now.timestamp()) + self.takes // 2
                receipt.note_text(M1, receipt.LastText("reminder", rung))
            intent = "vorhaben" if text in self.plans else self.intents.get(text)
            if intent is not None:
                return Understanding(Wish(intent, None, text), late, "asked", intent=intent)
            return Understanding(code, late, "code" if brain.route(code) == "code" else "asked")

        monkeypatch.setattr(brain, "understand", understand)

    def __call__(self, text: str, *, me: int = M1, after: int = 0) -> str:
        now = NOW_DT + timedelta(minutes=after)
        [out] = chat.respond(
            self.conn, me, Inbound(CLI_LOCAL, text), now, engine=self.engine, send_now=self.at_once.append
        )
        return out.text

    def open(self, me: int = M1) -> list[int]:
        return [entry.id for entry in memory.entries(self.conn, me, "plan", "proposed")]

    def running(self, me: int = M1) -> list[int]:
        return [entry.id for entry in memory.entries(self.conn, me, "plan", "active")]

    def noted(self, me: int = M1) -> list[str]:
        return [note.text for some in memory.notes(self.conn, me).values() for note in some]


def _family(kind: str, tmp_path: Path) -> Iterator[sqlite3.Connection]:
    if kind == "empty":
        world = World(tmp_path)
        yield world.conn
        world.close()
        return
    for conn in family_store(tmp_path):
        link(conn, "Erika Muster", "Jonas Muster")
        yield conn


def _talk(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    chat_plans._states.clear()
    chat_plans._newer.clear()
    receipt.begin(0)  # the texts of another test
    for conn in _family(kind, tmp_path):
        yield Talk(conn, put_in_place(monkeypatch), monkeypatch)


@pytest.fixture
def talk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    yield from _talk("family", tmp_path, monkeypatch)


@pytest.fixture
def empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    yield from _talk("empty", tmp_path, monkeypatch)


def meet(talk: Talk) -> str:
    """The two questions about the parents, each with its yes. The last reply."""
    if is_listed(talk):
        return ""
    for text in ("Erika Muster", "ja", "Jonas Muster"):
        talk(text)
    return talk("ja")


def started(talk: Talk, **more: Any) -> int:
    talk.claude.answers.append(party(**more))
    talk(FIRST)
    meet(talk)
    [number] = talk.open()
    return number


def is_listed(talk: Talk) -> bool:
    return any(
        isinstance(e.content, Fact) and e.content.role == "parent"
        for e in memory.entries(talk.conn, M1, "fact", "active")
    )


# ---- the talk as it was, word for word ----


@pytest.mark.parametrize("kind", ["empty", "talk"])
def test_the_first_real_talk_works_word_for_word(kind: str, request: pytest.FixtureRequest) -> None:
    talk: Talk = request.getfixturevalue(kind)
    is_empty = not is_listed(talk)
    supplement = party("Muffins mitgeben", fragen=())
    talk.claude.answers = [party(), planned_again, supplement]
    first = talk(FIRST)
    if is_empty:
        assert "Vorher eine Frage: Wie heißt du?" in first and talk.claude.sent == [] and talk.open() == []
        first = meet(talk)
    [one] = talk.open()
    assert not any(word in first for word in SECRET_WORDS) and "Geschenk besorgen" in first
    assert not stored(talk.conn, one).private and talk.open(M2) == [one]

    second = talk(SECOND, after=9)
    [two] = talk.open()  # the same feast, no second proposal
    assert two != one and talk.asked == [FIRST]
    assert second.startswith("Notiert für „Geburtstag“: ") and "Einladungen erstellen" in second
    assert " weitere Antworten" in second and not any(word in second for word in SECRET_WORDS)
    assert "fällt dieses Jahr aus" in talk("alles", after=9)
    assert QUESTIONS[7] not in second  # answered with "H", so not asked again
    assert "An welchem Tag ist der Geburtstag selbst?" in second
    sent = talk.claude.text
    assert "Veganer" in sent and "Mika" not in sent and "Noch Fragen offen" not in sent
    assert ("Passt das so?" in second) is is_empty  # who Mika is, if moss does not know it yet

    third = talk(THIRD, after=40)
    assert "Gut, eingeplant." in third and "Brief" not in third
    assert talk.running() == [two] == talk.running(M2) and "Schreib fertig" not in third
    [more] = talk.open()  # the answers that came with the yes are thought through at once
    assert content(talk.conn, more).title.startswith("Ergänzung") and "Muffins mitgeben" in third
    assert talk.noted() == [] and len(talk.claude.sent) == 3
    people = [e.content for e in memory.entries(talk.conn, M1, "fact", "active") if isinstance(e.content, Fact)]
    assert [p.role for p in people if p.name == "Mika Muster"] == ["child"]


# ---- A: first who the parents are, then a plan ----


def test_the_order_waits_for_the_names_through_something_else_and_a_restart(empty: Talk) -> None:
    empty.claude.answers = [party()]
    empty(FIRST)
    said = empty("Milch ist alle", after=1)
    assert "plane ich, sobald ich deinen Namen kenne. Schreib: Ich heiße …" in said
    assert "sobald ich" not in empty("Brot ist alle", after=2)  # once is enough
    chat_plans._states.clear()
    empty("Ich heiße Erika Muster", after=30)
    assert "Wie heißt der andere Elternteil?" in empty("ja", after=30)
    empty("Mein Partner heißt Jonas Muster", after=50)
    assert empty.claude.sent == [] and empty.open(M2) == []
    assert "Geschenk besorgen und einpacken" in empty("ja", after=50)
    [number] = empty.open(M2)
    assert not stored(empty.conn, number).private
    empty.plans.add("Am 6.3. ist Sommerfest")  # the other parent is asked for nothing that is known
    empty.claude.answers = [party("Salat machen", titel="Sommerfest", zieltag="2027-03-06")]
    assert "• Salat machen" in empty("Am 6.3. ist Sommerfest", me=M2, after=60)


def test_the_day_after_a_bare_name_still_answers_the_question_the_order_waits_for(empty: Talk) -> None:
    empty(FIRST)
    empty("Ich heiße Erika Muster")
    assert "Wie heißt der andere Elternteil?" in empty("ja")
    chat_plans._states.clear()
    assert "Jonas Muster ist" in empty("Jonas Muster", after=20 * 60)
    empty("ja", after=20 * 60)
    people = [e.content for e in memory.entries(empty.conn, M1, "fact", "active") if isinstance(e.content, Fact)]
    assert [p.role for p in people if p.name == "Jonas Muster"] == ["parent"]


def test_an_order_of_yesterday_is_not_planned_by_itself(empty: Talk) -> None:
    empty(FIRST)
    empty("Erika Muster")
    empty("ja")
    empty("Mein Partner heißt Jonas Muster", after=24 * 60)
    assert "Schick es mir bitte noch einmal" in empty("ja", after=24 * 60) and empty.claude.sent == []


@pytest.mark.parametrize(
    ("text", "between", "is_gone"),
    [
        ("zurück", False, True),
        ("Nein", False, True),
        ("streich das", False, True),
        ("vergiss das", True, True),
        ("Vergiss Geburtstag", True, True),
        ("Danke!", False, False),
        ("nein", True, False),  # to the other question
    ],
)
def test_an_order_that_waits_can_be_taken_back(empty: Talk, text: str, between: bool, is_gone: bool) -> None:
    assert "Doch nicht? Schreib: zurück" in empty("Plane Geburtstag von Mika am 20.2.")
    if between:
        assert "Doch nicht? Schreib: Vergiss das" in empty("Milch ist alle", after=1)
    empty(text, after=2)
    assert (keep.waiting_order(empty.conn, M1) is None) is is_gone
    assert ("Geburtstag von Mika" in empty("Was weißt du?", after=3)) is not is_gone
    assert "Geburtstag" not in empty("Was weißt du?", me=M2, after=3)


def test_a_private_letter_stays_private_while_it_waits(empty: Talk) -> None:
    empty.claude.answers = [party()]
    empty("B Jugend trainiert\nin der Halle\nmit neuen Bällen\nund Trikots am 20.2.\nBitte anmelden.")
    empty("plane das privat", after=1)
    meet(empty)
    assert len(empty.open()) == 1 and empty.open(M2) == []


@pytest.mark.parametrize("order", ["Plane ein Kinderfest am 20.2.", FIRST])
@pytest.mark.parametrize("wish", ["plane das privat", "nur für mich", "Danke!"])
def test_an_order_that_waits_can_become_private(empty: Talk, order: str, wish: str) -> None:
    empty.claude.answers = [party()]
    empty(order)
    assert ("plane ich nur für dich" in empty(wish, after=1)) is (wish != "Danke!")
    meet(empty)
    assert len(empty.open()) == 1 and len(empty.open(M2)) == (wish == "Danke!")


@pytest.mark.parametrize("writers", [1, 2])
def test_without_another_parent_an_unknown_name_is_none(empty: Talk, writers: int) -> None:
    if writers == 1:
        empty.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    empty.claude.answers = [party("Geschenk für Ida besorgen", "Kuchen backen")]
    empty(FIRST)
    empty("Erika Muster")
    empty("ja")
    # with a second writer somebody else reads too, and moss stays careful
    assert ("Geschenk für Ida" in empty("keiner")) is (writers == 1)


@pytest.mark.parametrize(
    "text",
    [
        "Jonas wird am 20.2. 40, Geschenk besorgen",
        "Geburtstag von Jonas am 20.2.",
        "Jonas und Ida feiern am 20.2., Ida wird 6, Geschenk für Jonas besorgen",
    ],
)
def test_a_present_that_can_be_for_a_parent_stays_private(empty: Talk, text: str) -> None:
    empty.plans.add(text)
    empty.claude.answers = [party("Geschenk für Jonas besorgen", "Kuchen backen", titel="Geburtstag von Jonas")]
    empty(text)
    said = meet(empty)
    assert empty.open() and "Geschenk" in said
    for number in empty.open(M2):  # what both may know has no word of the present
        assert "Geschenk" not in repr([s.text for s in content(empty.conn, number, M2).steps])
    assert "Geschenk" not in empty("zeig", me=M2)


# ---- C: answers ----


@pytest.mark.parametrize(
    ("text", "noted"),
    [
        ("a. Im Garten\nB) acht\nD: Wüste", ["Im Garten", "acht", "Wüste"]),
        ("A) Im Garten, B) am Tag selbst", ["Im Garten", "am Tag selbst"]),
        ("G, fällt aus\nH mehrere", ["fällt aus", "mehrere"]),
        ("a: Im Garten", ["Im Garten"]),
        ("c. 8 Kinder", ["8 Kinder"]),
        ("Ab 14 Uhr am Spielplatz", ["Ab 14 Uhr am Spielplatz"]),
        ("G, fällt aus\nK mehrere Veganer", ["fällt aus", "mehrere Veganer"]),  # there is no question k
        ("a und b: Im Garten", ["Im Garten", "Im Garten"]),
    ],
)
def test_an_answer_is_read_as_it_is_typed(talk: Talk, text: str, noted: list[str]) -> None:
    number = started(talk)
    talk.engine = None  # type: ignore[assignment]  # nothing is thought through, so the notes can be read
    said = talk(text, after=5)
    assert talk.noted() == noted and said.startswith("Notiert für „Geburtstag“")
    assert talk.open() == [number] and talk.asked == [FIRST]


def test_numbers_of_steps_stand_there_as_their_texts(talk: Talk) -> None:
    number = started(talk)
    talk.engine = None  # type: ignore[assignment]
    one, two, three, *_ = (s.id for s in content(talk.conn, number).steps)
    talk(f"{one}. Ja\n{two}. Ja zusammen mit {one}\n{three} nein", after=1)
    assert talk.noted() == [
        "Gästeliste besprechen: Ja zusammen mit Ort und Uhrzeit festlegen",
        "Einladungen verteilen: nein",
    ]
    assert "Gut, das bleibt so" in talk(f"{one}. Ja\n{two} ja", after=2)
    assert "Gut, das bleibt so" in talk(f"{one}. Ja", after=3)
    assert f"{one} ist ein Schritt." in talk(f"ja {one}", after=4)


@pytest.mark.parametrize("after", [5, 300])
@pytest.mark.parametrize(
    "text",
    ["Milch ist alle", "erinnere mich morgen um 9 an den Müll", "Oma Erna wird am 5.3. 70", "Emil hat Geburtstag"],
)
def test_something_else_stays_something_else(talk: Talk, text: str, after: int) -> None:
    started(talk)
    assert "Notiert für" not in talk(text, after=after)
    assert talk.noted() == []


@pytest.mark.parametrize(
    "text",
    [
        "a: Im Garten\nb: eine silberne Kette\nc: Geschenk für Jonas",
        "Alle ja, a. Garten\nd. eine Uhr mit Gravur\ne. ist mein Geschenk für Jonas",
        "Feier am 20.02. im Garten\nich habe einen Zauberer gebucht\nJonas soll davon nichts wissen",
        "a: Garten\n\nMika nimmt morgens 5 ml\nvon dem Antibiotikum",  # health
        "Feier am 20.02. im Garten\nvorher bei Dr. Huber\num 10 Uhr",  # only together
        "a. im Garten\n\nErinnere mich morgen um 9 Uhr an den Müll",  # an order of its own
        "a. im Garten\nMilch ist alle",
    ],
)
def test_a_message_is_judged_as_a_whole_and_nothing_of_it_goes_out(talk: Talk, text: str) -> None:
    number = started(talk)
    said = talk(text, after=1)
    if "Gehört das zu" in said:
        said = talk("ja", after=2)
    assert any(why in said for why in ("Geschenk", "Gesundheit", "zwei Sachen"))
    assert talk.noted() == [] and len(talk.claude.sent) == 1 and talk.open(M2) == [number]
    assert "Das weiß ich schon" not in talk(f"zeig {number}", me=M2, after=3)


def test_what_one_parent_has_answered_in_private_stays_asked_for_the_other(talk: Talk) -> None:
    started(talk)
    ring = step("Gravur abholen", "2027-02-10", geschenk_fuer="unklar")
    talk.claude.answers = [answer(ring, titel="Geburtstag", anlass="Geburtstag", fragen=[question(QUESTIONS[1])])]
    said = talk("a: Im Garten\nd: Kette mit Gravur", after=1)
    [number] = talk.open(M2)
    assert "siehst nur du" in said and QUESTIONS[0] not in said.partition("b) ")[2]
    theirs = talk(f"zeig {number}", me=M2, after=2)
    assert f"„{QUESTIONS[0]}“" in theirs and "Kette" not in theirs and "Im Garten" not in theirs


def test_older_notes_wait_for_fertig_and_zurueck_takes_the_whole_message(talk: Talk) -> None:
    started(talk)
    assert "Nach fertig lest ihr das beide" in talk("Ring beim Juwelier abholen", after=1)
    talk("a: Im Garten\nc: acht", after=2)
    assert talk.noted() == ["Ring beim Juwelier abholen", "Im Garten", "acht"] and len(talk.claude.sent) == 1
    assert "Gestrichen: „Im Garten“, „acht“. Es bleiben: „Ring" in talk("zurück", after=3)
    assert talk.noted() == ["Ring beim Juwelier abholen"]


@pytest.mark.parametrize("present", ["never", "after", "before"])
def test_what_stands_beside_a_refused_present_is_not_shared(talk: Talk, present: str) -> None:
    number, chain = started(talk), "eine silberne Kette"
    talk.claude.answers = [party(), party()]

    def theirs() -> list[str]:
        return [one.text for some in keep.answers(talk.conn, M2).values() for one in some]

    if present == "before":
        talk("das ist mein Geschenk für Jonas", after=1)
        chat_plans._states.clear()  # a restart changes nothing
    said = talk(f"antwort {number}: {chain}", after=2)
    if present == "after":
        said = talk("das ist mein Geschenk für Jonas", after=3)
    assert (f"„{chain}“ habe ich nur für dich notiert." in said) is (present != "never")
    talk("fertig", after=4)
    assert theirs() == ([chain] if present == "never" else []) and _kept(talk) == [chain]
    if present != "never":
        assert "Kette" not in talk("zeig", me=M2, after=5)
        for minute in (6, 7):  # moss names the command, and only then it counts
            talk(f"antwort {number}: {chain}", after=minute)
        assert theirs() == [chain]
        talk(f"antwort {number}: acht Kinder", after=8)
        assert talk.noted() == ["acht Kinder"]  # as before the present


def test_answers_thought_through_at_once_say_who_reads_them_and_how_to_undo(talk: Talk) -> None:
    started(talk)
    talk.claude.answers = [party()]
    assert "Das lest ihr beide." in talk("a: Im Garten\nc: acht", after=1)
    [number] = talk.open()
    assert f"nein {number}" in talk("zurück", after=2)


def test_what_was_answered_before_is_not_asked_again(talk: Talk) -> None:
    started(talk)
    talk.claude.answers = [party(fragen=("Wer kommt mit?",)), party(fragen=(QUESTIONS[2], "Wer kommt mit?"))]
    talk("a. Im Garten\nc. acht", after=1)
    talk("a. Oma Erna", after=2)
    said = talk("fertig", after=3)
    [number] = talk.open()
    assert f"Vorschlag {number}" in said and content(talk.conn, number).questions.count(QUESTIONS[2]) == 0


# ---- D: "alle ja" ----


@pytest.mark.parametrize(
    "text", ["Alle ja", "passt, alles ja", "Ja zu allem", "passt alles", "Alles ja 👍", "ja mach so", "ok einplanen"]
)
def test_all_yes_accepts_the_one_open_proposal(talk: Talk, text: str) -> None:
    number = started(talk)
    assert "Gut, „Geburtstag“ ist eingeplant" in talk(text, after=40)
    assert talk.running() == [number]


def test_all_yes_with_a_but_accepts_nothing(talk: Talk) -> None:
    number = started(talk)
    assert "Noch nicht eingeplant" in talk("Alles ja, aber ohne Deko", after=1)
    assert talk.open() == [number] and talk.running() == []


@pytest.mark.parametrize("between", ["reminder", "answer", "restart"])
def test_all_yes_counts_only_for_what_moss_has_said_last(talk: Talk, between: str) -> None:
    number = started(talk)
    if between == "restart":
        chat_plans._states.clear()
        receipt.begin(0)
    elif between == "answer":
        talk("Danke!", after=1)
    else:
        receipt.note_text(M1, receipt.LastText("reminder", int(NOW_DT.timestamp()) + 60))  # it has rung
    said = talk("Passt alles, danke", after=2)
    assert f"Meinst du Vorschlag {number} „Geburtstag“? Dann schreib: ja {number}" in said and talk.open() == [number]


def test_all_yes_to_a_plan_that_the_other_parent_has_changed_shows_it_anew(talk: Talk) -> None:
    number = started(talk)
    first = content(talk.conn, number).steps[0]
    talk(f"zeig {number}", me=M2)
    talk(f"streiche {first.id}", me=M2, after=1)
    said = talk("Alle ja", after=2)
    [new] = talk.open()
    assert (
        "inzwischen geändert" in said
        and f"Vorschlag für euch beide: „Geburtstag“, Sa 20.02. ({new})" in said
        and talk.running() == []
    )
    talk("Alle ja", after=3)
    assert talk.running() == [new]


def test_all_yes_with_two_open_plans_asks_which_and_a_letter_says_it(talk: Talk) -> None:
    one = started(talk)
    talk.plans.add("Am 6.3. ist Sommerfest")
    talk.claude.answers = [party("Salat machen", titel="Sommerfest", zieltag="2027-03-06", fragen=("Wer kommt mit?",))]
    talk("Am 6.3. ist Sommerfest", after=1)
    two = max(talk.open())
    talk.engine = None  # type: ignore[assignment]
    asked = talk("Alle ja", after=2)
    assert f"ja {one}" in asked and f"ja {two}" in asked and talk.running() == []
    talk(f"zeig {two}", after=3)
    assert "Gut, „Sommerfest“ ist eingeplant" in talk("Alle ja, a. wir alle", after=4)
    assert talk.running() == [two] and talk.open() == [one]


def test_nobody_accepts_what_they_have_not_read(talk: Talk) -> None:
    number = started(talk)
    talk("Alle ja", me=M2, after=1)
    assert talk.running() == [] and talk.open() == [number]


def test_all_yes_written_before_the_plan_was_out_accepts_nothing(talk: Talk) -> None:
    number = started(talk)
    at = int(NOW_DT.timestamp())
    crossed = late.Knew(at + 5, lambda made: made + 60, lambda plan: at + 60)
    chat.respond(talk.conn, M1, Inbound(CLI_LOCAL, "Alle ja"), NOW_DT + timedelta(minutes=2), knew=crossed)
    assert talk.running() == [] and talk.open() == [number]


def test_all_yes_to_a_private_plan_tells_the_other_parent_nothing(empty: Talk) -> None:
    text = "Jonas wird am 20.2. 40, Geschenk besorgen"
    empty.plans.add(text)
    empty.claude.answers = [party("Geschenk für Jonas", titel="Geschenk für Jonas", fragen=("Was mag er?",))]
    empty(text)
    meet(empty)
    [number] = empty.open()
    empty.engine = None  # type: ignore[assignment]
    empty("Alle ja, a. eine Kette", after=1)
    assert empty.running() == [number] and empty.running(M2) == []
    assert empty.noted() == ["eine Kette"] and empty.noted(M2) == []
    assert "Jonas" not in empty("zeig", me=M2, after=2)


# ---- E and F: the time, a restart, and not understood ----


def test_something_else_ends_the_answers_without_a_letter(talk: Talk) -> None:
    started(talk)
    talk("erinnere mich morgen um 9 Uhr an den Müll", after=11)
    talk("ja", after=12)
    assert "Gehört das zu" not in talk("Am Spielplatz", after=13)
    assert talk.noted() == []
    talk("a. Am Spielplatz", after=14)
    assert talk.noted() == ["Am Spielplatz"]


def test_after_a_restart_a_letter_finds_the_plan_and_moss_never_says_letter(talk: Talk) -> None:
    number = started(talk)
    talk.engine = None  # type: ignore[assignment]
    chat_plans._states.clear()
    said = talk("Alles klar soweit\nund sonst sehen wir mal", after=20)
    assert "Brief" not in said and f"ja {number}" in said and f"antwort {number}: …" in said
    chat_plans._states.clear()
    talk("a. Am Spielplatz\nB. ja, am Tag selbst", after=21)
    assert talk.noted() == ["Am Spielplatz", "ja, am Tag selbst"]


def test_what_is_not_understood_names_no_private_plan_to_the_other_parent(empty: Talk) -> None:
    text = "Jonas wird am 20.2. 40, Geschenk besorgen"
    empty.plans.add(text)
    empty.claude.answers = [party("Geschenk für Jonas besorgen", titel="Geburtstag von Jonas")]
    empty(text)
    meet(empty)
    assert "Offen ist noch" in empty("Blubb blubb\nblubb", after=1500)
    assert "Offen ist noch" not in empty("Blubb blubb\nblubb", me=M2, after=1500)


# ---- a message that nobody understood, and a Claude that is late ----


@pytest.mark.parametrize(
    ("text", "after"),
    [
        ("bis 17 uhr\noma und opa helfen", 15),
        ("Am Spielplatz", 15),
        ("Am Spielplatz", 23 * 60),
        ("Feier am 20.02. ab 14 Uhr\nEs kommen 5 Kinder", 1),
        ("Die Kita bleibt am 20.02. geschlossen.\nBitte bringen Sie Matschhosen mit.", 60),
        ("Infos der Kita:\na) Am 3.2. ist Fotograf\nb) Bitte 12 Euro mitgeben", 60),
        ("B. Weber hat angerufen", 5 * 24 * 60),
        ("C Jugend spielt morgen", 1),
        ("10. Geburtstag von Paul ist auch bald", 60),
        ("Ja, wir feiern im Garten", 60),  # Claude takes it for something new to plan
    ],
)
def test_in_doubt_moss_asks_whether_it_belongs_to_the_plan(talk: Talk, text: str, after: int) -> None:
    number = started(talk)
    talk.plans.add("Ja, wir feiern im Garten")
    if text.startswith("10"):
        text = text.replace("10", str(content(talk.conn, number).steps[0].id), 1)
    ask = "Gehört das zu „Geburtstag“? Dann lest ihr es beide."
    assert ask in talk(text, after=after)
    assert talk.noted() == [] and "Gut, dann nicht." in talk("nein", after=after)
    assert talk.open() == [number] and len(talk.claude.sent) == 1


def test_a_yes_makes_it_an_answer_and_numbers_can_mean_letters(talk: Talk) -> None:
    started(talk)
    talk("bis 17 uhr\noma und opa helfen", after=15)
    talk.claude.answers = [party(), party()]
    assert "Notiert für „Geburtstag“" in talk("ja", after=16) and "helfen" in talk.claude.text
    assert "Meinst du mit 1 bis 2 die Fragen a) bis b)?" in talk("1. garten\n2. am 20.", after=17)
    talk("ja", after=18)
    assert f"{QUESTIONS[1]}\nAntwort der Eltern:\nam 20." in talk.claude.text


def _asks_about_an_answer(talk: Talk, kind: str) -> None:
    """At minute 15. `older` is the question of `chat_plans.ask_where_it_belongs`."""
    number, at = started(talk), int((NOW_DT + timedelta(minutes=15)).timestamp())
    if kind == "notes":
        talk("a: Im Garten", after=1)
        receipt.note_text(M1, receipt.LastText("briefing", at))
        chat_plans.ask_about_notes(talk.conn, M1, number, at)
    elif kind == "older":
        chat_plans._asks_where(M1, (number,), "8 Kinder, bei uns daheim", at)
        receipt.note_text(M1, receipt.LastText("plan", at))
    else:
        text = "bis 17 uhr\noma und opa helfen" if kind == "text" else "1. garten\n2. am 20."
        assert ("Meinst du mit 1 bis 2" if kind == "numbers" else "Gehört das zu") in talk(text, after=15)


def _kept(talk: Talk) -> list[str]:
    return [*talk.noted(), *(one.text for some in keep.answers(talk.conn, M1).values() for one in some)]


@pytest.mark.parametrize("between", ["nothing", "reminder", "briefing", "zeig"])
@pytest.mark.parametrize("kind", ["text", "numbers", "notes", "older"])
def test_a_yes_belongs_only_to_the_last_thing_moss_has_said(talk: Talk, kind: str, between: str) -> None:
    _asks_about_an_answer(talk, kind)
    before = _kept(talk)
    talk.claude.answers = [party()]
    if between == "zeig":
        talk("zeig", after=16)
    elif between != "nothing":
        at = int((NOW_DT + timedelta(minutes=16)).timestamp())
        receipt.note_text(M1, receipt.LastText(cast("receipt.Unasked", between), at))
    talk("ja", after=17)
    has_counted = len(talk.claude.sent) > 1 or _kept(talk) != before
    assert has_counted is (between == "nothing")


def test_the_question_whether_it_belongs_is_over_after_a_day(talk: Talk) -> None:
    _asks_about_an_answer(talk, "text")
    talk("ja", after=15 + 24 * 60 + 1)
    assert _kept(talk) == [] and len(talk.claude.sent) == 1


def test_a_number_inside_an_answer_is_no_step(talk: Talk) -> None:
    number = started(talk)
    talk.engine = None  # type: ignore[assignment]
    one, two, *_ = (s.id for s in content(talk.conn, number).steps)
    talk(f"{one}. nein, wir feiern mit {two} Kindern\n{two}. später, nach {one} Uhr", after=1)
    assert [note.partition(": ")[2] for note in talk.noted()] == [
        f"nein, wir feiern mit {two} Kindern",
        f"später, nach {one} Uhr",
    ]


@pytest.mark.parametrize(("answers", "calls"), [(["timeout", party()], 3), (["timeout"] * 3, 3), (["net"], 2)])
def test_a_late_answer_is_asked_for_exactly_once_more(talk: Talk, answers: list[Any], calls: int) -> None:
    started(talk)
    talk.claude.answers = list(answers)
    said = talk("a. Im Garten\nc. acht", after=1)
    assert len(talk.claude.sent) == calls and talk.at_once.count(chat_plans.ONCE_MORE) == calls - 2
    is_planned = "Notiert für" in said and "mit: fertig" not in said
    assert is_planned is (answers[-1] not in ("timeout", "net"))
    assert talk.noted() == ([] if is_planned else ["Im Garten", "acht"]) and (is_planned or "mit: fertig" in said)


# ---- B: the family ----


def test_who_somebody_is_waits_for_its_own_yes(empty: Talk) -> None:
    number = started(empty)
    empty.engine = None  # type: ignore[assignment]
    said = empty("Mika Muster ist meine Tochter.\na. Im Garten\nc. acht", after=1)
    assert said.endswith("Passt das so?") and empty.noted() == ["Im Garten", "acht"]
    known = {one.id for one in memory.entries(empty.conn, M1, "fact", "active")}  # the parents
    said = empty("ja", after=2)
    [mika] = [one for one in memory.entries(empty.conn, M1, "fact", "active") if one.id not in known]
    assert isinstance(mika.content, Fact) and mika.content.role == "child"
    assert f"Einplanen: ja {number}" in said and empty.open() == [number]
