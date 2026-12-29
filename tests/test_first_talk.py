"""Part W10-1: the first real talk about a child's birthday, and what a parent types while a plan asks something.

Everything goes through `chat.respond`, with an empty list and with the entered family. Every answer of Claude is
written by hand, nothing leaves the house.
"""

import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import FakeClock
from thinking_store import DOOR, Fake, answer, content, family_store, link, put_in_place, stored
from thinking_world import question, step

from moss import brain, chat, chat_plans, late, memory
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
    """The real way of a message. Claude takes for a plan what `plans` names; every message it is asked is kept."""

    def __init__(self, conn: sqlite3.Connection, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
        self.conn, self.claude, self.asked = conn, claude, list[str]()
        self.plans = {FIRST, SECOND, THIRD}
        self.engine = Engine(DOOR, True, Health(FakeClock(0.0), print), lambda: NOW_DT)

        def understand(text: str, now: datetime, engine: Any, family: Any) -> Understanding:
            self.asked.append(text)
            code = brain.by_code(text, now)
            if text in self.plans:
                return Understanding(Wish("vorhaben", None, text), now, "asked", intent="vorhaben")
            return Understanding(code, now, "code" if brain.route(code) == "code" else "asked")

        monkeypatch.setattr(brain, "understand", understand)

    def __call__(self, text: str, *, me: int = M1, after: int = 0) -> str:
        now = NOW_DT + timedelta(minutes=after)
        [out] = chat.respond(self.conn, me, Inbound(CLI_LOCAL, text), now, engine=self.engine, send_now=lambda _: None)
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


@pytest.fixture(params=["empty", "family"])
def talk(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    chat_plans._states.clear()
    for conn in _family(request.param, tmp_path):
        yield Talk(conn, put_in_place(monkeypatch), monkeypatch)
    chat_plans._states.clear()


@pytest.fixture
def empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    chat_plans._states.clear()
    for conn in _family("empty", tmp_path):
        yield Talk(conn, put_in_place(monkeypatch), monkeypatch)


def started(talk: Talk, **more: Any) -> int:
    talk.claude.answers.append(party(**more))
    talk(FIRST)
    [number] = talk.open()
    return number


def is_listed(talk: Talk) -> bool:
    return any(
        isinstance(e.content, Fact) and e.content.role == "parent"
        for e in memory.entries(talk.conn, M1, "fact", "active")
    )


# ---- the talk as it was, word for word ----


def test_the_first_real_talk_works_word_for_word(talk: Talk) -> None:
    is_empty = not is_listed(talk)
    talk.claude.answers = [party(), planned_again]
    first = talk(FIRST)
    [one] = talk.open()
    assert not any(word in first for word in SECRET_WORDS) and "Geschenk besorgen" in first
    assert not stored(talk.conn, one).private and talk.open(M2) == [one]
    assert ("mitdenken kann, schreib: Fragen" in first) is is_empty

    second = talk(SECOND, after=9)
    [two] = talk.open()  # the same feast, no second proposal
    assert two != one and talk.asked == [FIRST]
    assert second.startswith("Verstanden für „Geburtstag“: ") and "Vorschlag" in second
    assert "fällt dieses Jahr aus" in second and not any(word in second for word in SECRET_WORDS)
    assert QUESTIONS[7] not in second.partition("Es hilft mir aber:")[2]  # answered with "H", so not asked again
    assert "a) „An welchem Tag ist der Geburtstag selbst?“" in second
    sent = talk.claude.text
    assert "Veganer" in sent and "Mika" not in sent and "Noch Fragen offen" not in sent
    assert ("Richtig? Antworte ja oder nein." in second) is is_empty  # who Mika is, if moss does not know it yet

    third = talk(THIRD, after=40)
    assert "Eingeplant: „Geburtstag“" in third and "Brief" not in third
    assert talk.running() == [two] == talk.running(M2) and talk.open() == []
    assert talk.noted() == ["20.02. Geburtstag", "Mehrere Veganer in der Gruppe"]
    people = [e.content for e in memory.entries(talk.conn, M1, "fact", "active") if isinstance(e.content, Fact)]
    assert [p.role for p in people if p.name == "Mika Muster"] == ["child"]


# ---- A: the birthday of a child ----


@pytest.mark.parametrize(
    "text",
    [
        "Ida wird am 20.2. sechs, Geschenk besorgen",
        "Idas 6. Geburtstag am 20.2.",
        "Kindergeburtstag für Ida am 20.2.",
        "Unsere Tochter Ida hat am 20.2. Geburtstag",
    ],
)
def test_the_birthday_of_a_child_is_for_both_parents(empty: Talk, text: str) -> None:
    empty.plans.add(text)
    empty.claude.answers = [party("Geschenk für Ida besorgen", "Kuchen backen", titel="Geburtstag von Ida")]
    empty(text)
    [number] = empty.open(M2)
    assert not stored(empty.conn, number).private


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
    said = empty(text)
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
        ("Feier am 20.02. ab 14 Uhr\nEs kommen 5 Kinder", ["Feier am 20.02. ab 14 Uhr", "Es kommen 5 Kinder"]),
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


def test_a_present_among_the_answers_is_left_out_and_the_other_parent_hears_nothing(empty: Talk) -> None:
    number = started(empty)
    empty.engine = None  # type: ignore[assignment]
    said = empty("a: Im Garten\nc: acht\nd: Eine Kette für Jonas als Geschenk, er wird 40", after=1)
    assert empty.noted() == ["Im Garten", "acht"] and "klingt nach einem Geschenk" in said
    assert "Kette" not in empty(f"zeig {number}", me=M2) and "Kette" not in empty("zeig", me=M2)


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
    "text", ["Alle ja", "alles ja!", "Ja zu allem", "passt alles", "Alles ja 👍", "Alle ja, danke"]
)
def test_all_yes_accepts_the_one_open_proposal(talk: Talk, text: str) -> None:
    number = started(talk)
    assert "Eingeplant: „Geburtstag“" in talk(text, after=40)
    assert talk.running() == [number]


def test_all_yes_with_a_but_accepts_nothing(talk: Talk) -> None:
    number = started(talk)
    assert "Noch nicht eingeplant" in talk("Alles ja, aber ohne Deko", after=1)
    assert talk.open() == [number] and talk.running() == []


def test_all_yes_with_two_open_plans_asks_which_and_a_letter_says_it(talk: Talk) -> None:
    one = started(talk)
    talk.plans.add("Am 6.3. ist Sommerfest")
    talk.claude.answers = [party("Salat machen", titel="Sommerfest", zieltag="2027-03-06", fragen=("Wer kommt mit?",))]
    talk("Am 6.3. ist Sommerfest", after=1)
    two = max(talk.open())
    asked = talk("Alle ja", after=2)
    assert f"ja {one}" in asked and f"ja {two}" in asked and talk.running() == []
    assert "Eingeplant: „Sommerfest“" in talk("Alle ja, a. wir alle", after=3)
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
    [number] = empty.open()
    empty("Alle ja, a. eine Kette", after=1)
    assert empty.running() == [number] and empty.running(M2) == []
    assert empty.noted() == ["eine Kette"] and empty.noted(M2) == []
    assert "Jonas" not in empty("zeig", me=M2, after=2)


# ---- E and F: the time, a restart, and not understood ----


@pytest.mark.parametrize(("after", "counts"), [(11, True), (23 * 60, True), (24 * 60 + 1, False)])
def test_an_answer_counts_for_a_day(talk: Talk, after: int, counts: bool) -> None:
    started(talk)
    talk("Ab 14 Uhr am Spielplatz", after=after)
    assert bool(talk.noted()) is counts


def test_something_else_ends_the_answers_without_a_letter(talk: Talk) -> None:
    started(talk)
    talk("erinnere mich morgen um 9 Uhr an den Müll", after=11)
    talk("ja", after=12)
    talk("Am Spielplatz", after=13)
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
    assert "Offen ist noch" in empty("Blubb blubb\nblubb", after=1500)
    assert "Offen ist noch" not in empty("Blubb blubb\nblubb", me=M2, after=1500)


# ---- B: the family ----


def test_the_family_is_asked_for_once(empty: Talk) -> None:
    empty.claude.answers = [party(), party("Salat machen", titel="Sommerfest", zieltag="2027-03-06")]
    assert empty(FIRST).count("mitdenken kann, schreib: Fragen") == 1
    empty.plans.add("Am 6.3. ist Sommerfest")
    assert "mitdenken kann, schreib: Fragen" not in empty("Am 6.3. ist Sommerfest", after=1)


def test_who_somebody_is_waits_for_its_own_yes(empty: Talk) -> None:
    number = started(empty)
    empty.engine = None  # type: ignore[assignment]
    said = empty("Mika Muster ist meine Tochter.\na. Im Garten\nc. acht", after=1)
    assert said.endswith("Richtig? Antworte ja oder nein.") and empty.noted() == ["Im Garten", "acht"]
    assert not memory.entries(empty.conn, M1, "fact", "active")
    said = empty("ja", after=2)
    [mika] = memory.entries(empty.conn, M1, "fact", "active")
    assert isinstance(mika.content, Fact) and mika.content.role == "child"
    assert f"Einplanen: ja {number}" in said and empty.open() == [number]
