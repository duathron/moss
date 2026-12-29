"""Part W10-3: moss thinks everything through and says it in small portions.

Everything goes through `chat.respond` and the briefings, as in `test_first_talk`. Every answer of Claude is written by
hand, nothing leaves the house.
"""

import re
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW_DT, World
from memory_world import active, add
from test_first_talk import FIRST, Talk, _talk
from test_settling import Home, at
from thinking_store import answer, content, plan
from thinking_world import question, step

from moss import chat_plans, chat_talk, keep, memory, receipt
from moss.memory import Step
from moss.privacy import Filtered


@pytest.fixture
def talk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Talk]:
    yield from _talk("family", tmp_path, monkeypatch)


def ask(text: str, schritt: int | None = None, annahme: str | None = None) -> dict[str, Any]:
    return question(text) | {"schritt": schritt, "annahme": annahme}


STEPS = (
    ("Ort und Uhrzeit festlegen", "2027-01-20"),
    ("Gästeliste schreiben", "2027-01-25"),
    ("Einladungen verteilen", "2027-01-30"),
    ("Spiele aussuchen", "2027-02-06"),
    ("Geschenk für Mika kaufen", "2027-02-10"),
    ("Deko besorgen", "2027-02-12"),
    ("Zutaten einkaufen", "2027-02-18"),
    ("Kuchen backen", "2027-02-19"),
)
ASKS = (
    ask("Wo wollt ihr feiern?", 1, "zu Hause"),
    ask("Wie viele Kinder kommen ungefähr?", 2, "etwa acht Kindern"),
    ask("Gibt es etwas, das ein Kind nicht essen darf?", 7, "keinen Allergien"),
    ask("Soll es ein Motto geben?", 4, "keinem Motto"),
)
PLAN_B = ask("Im Februar kann es nass werden: Habt ihr einen Plan B?", 6, "einem Zelt")


def feast(count: int = 8, asks: Any = ASKS, **more: Any) -> dict[str, Any]:
    for_mika = {"geschenk_fuer": "jemand anderes"}
    steps = [step(text, day, **(for_mika if "Geschenk" in text else {})) for text, day in STEPS[:count]]
    head = {"titel": "Kindergeburtstag", "anlass": "Kindergeburtstag", "warum_jetzt": "Eilig ist nur der Ort."}
    return answer(*steps, **(head | {"fragen": [*asks]} | more))


def settles(*asked: str, **more: Any) -> Callable[[Filtered], dict[str, Any]]:
    """Claude takes these questions for answered and finds nothing new but `more`."""
    return lambda sent: feast(0, (), geklaert=[sent.texts.index(text) + 1 for text in asked]) | {"schritte": []} | more


# ---- the first answer ----


def test_the_talk_as_the_family_wants_it(talk: Talk) -> None:
    answered = [one["text"] for one in (ASKS[0], ASKS[1], ASKS[3])]
    talk.claude.answers = [feast(), settles(*answered, fragen=[PLAN_B])]
    assert talk(FIRST) == (
        "Schön! Bis dahin sind es gut fünf Wochen. Eilig ist nur der Ort. "
        "Dafür habe ich acht Schritte im Kopf, los geht es mit:\n"
        "• Ort und Uhrzeit festlegen, bis 20. Januar\n• Gästeliste schreiben, bis 25. Januar\n"
        "Wo wollt ihr feiern? Wie viele Kinder kommen ungefähr?\n"
        "(„passt“ plant es ein, „alles“ zeigt alle Schritte. Ihr könnt es beide lesen.)"
    )
    [number] = talk.open()
    said = talk("Spielplatz ab 14 Uhr, 5 Kinder, Motto Wüste. passt", after=3)
    assert said == (
        "Eingeplant.\n„alles“ zeigt dir alle acht Schritte.\n"
        "Im Februar kann es nass werden: Habt ihr einen Plan B? Sonst frage ich Ende Januar noch einmal."
    )
    assert talk.running() == [number] == talk.running(M2) and talk.noted() == []


@pytest.mark.parametrize("count", [1, 2, 3, 8])
def test_the_first_answer_is_never_more_than_two_steps_and_two_questions(talk: Talk, count: int) -> None:
    long = [ask(f"{one['text'][:-1]}, und was muss ich dazu sonst noch von euch beiden wissen?") for one in ASKS]
    talk.claude.answers = [feast(count, long)]
    said = talk(FIRST)
    assert said.count("•") == min(count, 2) and 1 <= said.count("?") <= 2 and len(said) < 560
    assert (f"{ {3: 'drei', 8: 'acht'}.get(count) } Schritte" in said) is (count > 2)
    assert all(text in talk("alles", after=1) for text, _ in STEPS[:count])  # and nothing is lost
    asked = talk("frag mich alles", after=2)
    assert all(one["text"] in asked for one in long)


LETTER = "Liebe Eltern,\nam 20. Februar gehen wir ins Theater.\nBitte denkt an die Anmeldung am 3. Februar."


@pytest.mark.parametrize("fixed", [0, 1, 3])
def test_a_deadline_of_a_letter_is_never_left_out(talk: Talk, fixed: int) -> None:
    text = "\n".join([LETTER, *(f"Zettel {n} bis {day}. Februar" for n, day in enumerate((8, 9, 10)[:fixed], 1))])
    steps = [step(f"Zettel {n} abgeben", f"2027-02-{day:02}") for n, day in enumerate((8, 9, 10)[:fixed], 1)]
    early = [step("Rucksack suchen", "2027-01-20"), step("Regenjacke suchen", "2027-01-22")]
    talk.claude.answers = [answer(*early, *steps, titel="Theater", anlass="Theater", fragen=[ask("Wer fährt?")])]
    talk(text)
    said = talk("plane das", after=1)
    assert "03.02." in said and "kann eine Frist sein" in said  # nobody has a step for it
    assert all(f"„Zettel {n} abgeben“" in said for n in range(1, fixed + 1))


@pytest.mark.parametrize("kind", ["private", "present", "health"])
def test_what_nobody_may_miss_is_shown_in_full_and_passt_accepts_nothing(talk: Talk, kind: str) -> None:
    text = {"private": "plane privat Kinderfest am 20.2.", "present": "plane Kinderfest am 20.2."}.get(kind, FIRST)
    talk.claude.answers = [feast()]
    if kind == "present":
        for_both = step("Uhr für Jonas aussuchen", "2027-02-15", geschenk_fuer="unklar")
        talk.claude.answers = [feast(schritte=[*feast()["schritte"], for_both])]
    said = talk(text)
    [*_, number] = talk.open()
    if kind == "health":
        talk.conn.execute("UPDATE entry SET health = 1 WHERE id = ?", (number,))
        said = talk(f"zeig {number}", after=1)
    assert all(text in said for text, _ in STEPS) and "passt" not in said
    assert "Eingeplant" not in talk("passt", after=2) and talk.running() == []


@pytest.mark.parametrize("between", ["reminder", "answer", "restart", "other", "ja", "but", "behind"])
def test_passt_counts_only_for_the_plan_moss_has_spoken_of_last(talk: Talk, between: str) -> None:
    talk.claude.answers = [feast()]
    talk(FIRST)
    [number] = talk.open()
    if between == "restart":
        chat_plans._states.clear()
        receipt.begin(0)
    elif between == "answer":
        talk("Danke!", after=1)
    elif between == "other":  # the other parent has changed it since
        talk(f"zeig {number}", me=M2, after=1)
        talk(f"streiche {content(talk.conn, number).steps[-1].id}", me=M2, after=1)
    elif between == "reminder":
        receipt.note_text(M1, receipt.LastText("reminder", int(NOW_DT.timestamp()) + 60))
    if between == "ja":  # can be the answer to a question
        talk.conn.execute("UPDATE plan_question SET question = 'Feiert ihr drinnen?' WHERE step LIKE 'Ort%'")
        assert "Dann schreib: passt" in talk("ja", after=2)
    else:
        talk({"but": "Ohne Kuchen. passt", "behind": "passt, aber ohne Kuchen"}.get(between, "passt"), after=2)
    assert talk.running() == [] and len(talk.open()) == 1
    if between == "ja":
        assert talk("passt", after=3).startswith("Eingeplant.")


def test_passt_names_what_no_briefing_would_say_in_time_and_the_guesses(talk: Talk) -> None:
    steps = [step(text, day) for text, day in (("Eins holen", "2027-01-16"), ("Zwei holen", "2027-01-16"))]
    steps += [step("Drei holen", "2027-01-17"), step("Vier holen", "2027-01-18")]  # a Sunday and the Monday after it
    talk.claude.answers = [feast(schritte=steps, fragen=[ask("Wo wollt ihr feiern?", None, "zu Hause")])]
    assert "Drei holen" not in talk(FIRST)
    said = talk("passt", after=1)
    assert "Bis Sonntag steht auch noch an:\n• Drei holen, bis 17. Januar\n" in said and "Vier holen" not in said
    assert "Ich plane mit: zu Hause. Stimmt das nicht, schreib es mir." in said
    talk.claude.answers = [settles("Wo wollt ihr feiern?")]
    assert "Danke, das passt zu dem, was wir schon haben." in talk("Nein, im Garten", after=3)
    assert "zu Hause" not in talk.claude.text  # no parent has said it


def test_a_guess_stands_beside_its_question_as_a_guess(talk: Talk) -> None:
    talk.claude.answers = [feast(fragen=[ASKS[0]])]
    talk(FIRST)
    assert "ich nehme an" not in talk("alles", after=1)  # moss has not said it yet
    talk("passt", after=2)
    assert "„Wo wollt ihr feiern?“, ich nehme an: „zu Hause“" in talk("alles", after=3)


# ---- after an answer ----


def test_after_an_answer_moss_says_only_what_has_changed(talk: Talk) -> None:
    def goes_on(sent: Filtered) -> dict[str, Any]:
        kept = feast(7)["schritte"]
        new = step("Regenplane leihen", "2027-02-11")
        return feast(schritte=[*kept, new], fragen=[], geklaert=[sent.texts.index("Wo wollt ihr feiern?") + 1])

    talk.claude.answers = [feast(), goes_on]
    talk(FIRST)
    said = talk("Auf dem Spielplatz", after=1)
    assert said.startswith("Verstanden: „Auf dem Spielplatz“. Das lest ihr beide.\nNeu dazu:\n• Regenplane leihen")
    assert "Ort und Uhrzeit" not in said and "Fällt weg: „Kuchen backen“" in said and said.count("?") <= 1
    [number] = talk.open()
    assert talk("passt", after=2).startswith("Eingeplant.") and talk.running() == [number]


def test_an_old_question_goes_when_a_new_one_asks_the_same(talk: Talk) -> None:
    same = [ask("An welchem Tag wollt ihr mit den Kindern feiern?")]
    talk.claude.answers = [feast(asks=[ask("Feiert ihr mit den Kindern am Tag selbst oder später?"), ASKS[1]])]
    talk.claude.answers.append(feast(asks=same))
    talk(FIRST)
    talk("Auf dem Spielplatz", after=1)
    [number] = talk.open()
    assert content(talk.conn, number).questions == ("Wie viele Kinder kommen ungefähr?", same[0]["text"])


# ---- the questions that come later ----


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    chat_plans._states.clear()
    receipt.begin(0)
    w = World(tmp_path)
    w.conn.execute("DELETE FROM settling")
    yield Home(w)
    w.close()


def runs(
    home: Home,
    title: str,
    *steps: tuple[str, str, int | None],
    by: int = M1,
    target: str = "2027-02-26",
    is_new: bool = False,
    **more: Any,
) -> int:
    """A plan that runs. Each step has one question, which carries its name, and what moss assumes."""
    made = tuple(
        Step(text, date.fromisoformat(day), False, "open" if who is None else "member", who) for text, day, who in steps
    )
    asked = tuple(f"Was ist mit {text}?" for text, _, _ in steps)
    goal = date.fromisoformat(target)
    store = add if is_new else active
    number = store(home.conn, plan(title, target_on=goal, steps=made, questions=asked), by=by, **more)
    hints = {q: keep.Hint(text, f"{text} wie immer") for q, (text, _, _) in zip(asked, steps, strict=True)}
    keep.note_hints(home.conn, by, number, hints)
    return number


def test_one_question_a_day_in_its_time_for_the_right_parent(home: Home) -> None:
    runs(home, "Fasching", ("Kostüm", "2027-02-10", M2), ("Schminke", "2027-02-10", None))
    runs(home, "Flohmarkt", ("Tisch", "2027-02-10", None), ("Kisten", "2027-02-17", None))
    secret = runs(home, "Ausflug", ("Ring", "2027-02-12", None), by=M2, private=True)
    done = runs(home, "Kinotag", ("Karten", "2027-02-11", None), ("Popcorn", "2027-02-12", None))
    [karten, popcorn] = [s.id for s in content(home.conn, done).steps]
    home.conn.execute("UPDATE step SET status = 'done' WHERE id = ?", (karten,))
    home.conn.execute("UPDATE step SET status = 'dropped' WHERE id = ?", (popcorn,))
    asked: dict[str, tuple[int, date]] = {}
    for day in range(1, 25):
        before = len(home.sent)
        home.go(f"02-{day:02} 06:45")
        for member in (M1, M2):
            text = "\n".join(text for who, _, text in home.sent[before:] if who == member)
            found = re.findall(r"Was ist mit (\w+)\?", text)
            assert len(found) <= 1, text
            assert not found or found[0] not in asked  # once
            asked |= {name: (member, date(2027, 2, day)) for name in found}
    assert {name: who for name, (who, _) in asked.items()} == {
        "Kostüm": M2, "Schminke": M1, "Tisch": M1, "Kisten": M1, "Ring": M2,
    }  # fmt: skip
    for name, last in (("Kostüm", 10), ("Schminke", 10), ("Tisch", 10), ("Kisten", 17), ("Ring", 12)):
        assert last - 7 <= asked[name][1].day < last, name
    assert not any("Ring" in text or "Ausflug" in text for who, _, text in home.sent if who == M1) and secret


def test_a_question_nobody_answers_becomes_one_guess(home: Home) -> None:
    number = runs(home, "Fasching", ("Schminke", "2027-02-04", None), ("Kisten", "2027-02-25", None))
    guess = "Für „Fasching“ plane ich mit: Schminke wie immer. Stimmt das nicht, schreib es mir."
    assert "Zu „Fasching“: Was ist mit Schminke?" in home.morning("02-02")
    assert guess in home.morning("02-03") and guess not in home.morning("02-04")
    assert "ich nehme an: „Schminke wie immer“" in home.say(f"zeig {number}")
    asked = keep.plan_questions(home.conn, M1)
    assert [one.asked_on for (_, q), one in asked.items() if "Kisten" in q] == [None]


@pytest.mark.parametrize("is_restarted", [False, True])
def test_an_answer_at_noon_belongs_to_the_question_of_the_morning(home: Home, is_restarted: bool) -> None:
    number = runs(home, "Fasching", ("Schminke", "2027-02-04", None))
    assert "Was ist mit Schminke?" in home.morning("02-02")
    if is_restarted:
        chat_plans._states.clear()
        receipt.begin(int(at("02-02 11:00").timestamp()))
        assert "Gehört das zu „Fasching“?" in home.say("Oma bringt welche", "02-02 12:10")
        home.say("ja")
    else:
        assert "Notiert für „Fasching“: „Oma bringt welche“" in home.say("Oma bringt welche", "02-02 12:10")
    assert [note.text for note in memory.notes(home.conn, M1)[number]] == ["Oma bringt welche"]
    assert "plane ich mit" not in home.morning("02-03")


def test_a_question_about_another_thing_is_the_one_of_the_day(home: Home) -> None:
    runs(home, "Fasching", ("Schminke", "2027-02-05", None))
    home.past_the_first_day(M1)  # so moss has a question about the family for the next morning
    first, *others = (home.morning(f"02-0{day}") for day in (2, 3, 4))
    assert [text.count("?") for text in (first, *others)] == [1, 0, 1]  # a guess of moss is no question
    assert "Was ist mit Schminke?" in first


@pytest.mark.parametrize("about", [None, "a plan", "the family"])
def test_the_evening_asks_nothing_after_a_question_in_the_morning(home: Home, about: str | None) -> None:
    number = runs(home, "Fasching", ("Tisch", "2027-02-02", None), ("Kisten", "2027-02-25", None))
    if about == "a plan":
        runs(home, "Flohmarkt", ("Schminke", "2027-02-05", None))
    elif about == "the family":
        home.past_the_first_day(M1)
    assert ("?" in home.morning("02-02")) is (about is not None)
    home.say(f"antwort {number}: Oma bringt welche", "02-02 12:00")
    evening = home.morning("02-02", clock="18:00")
    assert "Tisch" in evening and ("neu nachdenken?" in evening) is (about is None)


def test_every_step_is_told_before_its_day_is_over(home: Home) -> None:
    steps = [(f"Sache{n}", f"2027-02-{day:02}", None) for n, day in enumerate((3, 4, 6, 7, 8, 10, 13, 16))]
    number = runs(home, "Fasching", *steps, is_new=True)
    entry = memory.entry(home.conn, M1, number)
    assert entry is not None and home.say("Hallo", "02-02 12:00")
    now = int(at("02-02 12:01").timestamp())
    home.said = [chat_plans._show_first(home.conn, M1, number, now, "", adds=False)]
    chat_talk.note_said(M1, home.said[0], now)
    receipt.note_text(M1, receipt.LastText("plan", now))
    home.said.append(home.say("passt", "02-02 12:02"))
    assert home.said[1].startswith("Eingeplant.")
    told = {text: 2 for text, _, _ in steps if any(text in one for one in home.said)}
    for day in range(2, 18):
        for clock in ("06:45", "18:05"):
            said = home.morning(f"02-{day:02}", clock=clock) if day > 2 else ""
            for text in (text for text, _, _ in steps if text in said):
                told.setdefault(text, day)
    assert all(told[text] <= int(day[-2:]) for text, day, _ in steps), told
    assert {f"Sache{n}" for n in range(4)} <= {text for text, day in told.items() if day == 2}  # none waits for Sunday


@pytest.mark.parametrize("typed", ["alles ja, {} mache ich", "passt, {} mache ich"])
def test_who_does_a_step_is_read_beside_the_yes(talk: Talk, typed: str) -> None:
    talk.claude.answers = [feast()]
    talk(FIRST)
    talk("alles", after=1)  # here the steps have numbers
    [number] = talk.open()
    guests = content(talk.conn, number).steps[1].id
    assert "Du machst: „Gästeliste schreiben“" in talk(typed.format(guests), after=2)
    assert talk.running() == [number]
    assert [step.member_id for step in content(talk.conn, number).steps][:3] == [None, M1, None]
