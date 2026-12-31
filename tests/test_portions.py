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
from test_first_talk import FIRST, Talk, _talk, party, started
from test_settling import Home, at
from thinking_store import answer, content, plan
from thinking_world import question, step

from moss import chat_facts, chat_plans, chat_talk, family, keep, memory, portions, receipt, thinking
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
        "Ich habe acht Schritte im Kopf, los geht es mit:\n\n"
        "• Ort und Uhrzeit festlegen, bis 20. Januar\n• Gästeliste schreiben, bis 25. Januar\n\n"
        "Wo wollt ihr feiern? Wie viele Kinder kommen ungefähr? Lesen könnt ihr es beide.\n\n"
        "Mit „passt“ plane ich es ein, „alles“ zeigt den Rest"
    )
    [number] = talk.open()
    said = talk("Spielplatz ab 14 Uhr, 5 Kinder, Motto Wüste. passt", after=3)
    assert said == (
        "Gut, eingeplant.\nAlle acht Schritte zeigt: alles\n"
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
    assert all(f"• Zettel {n} abgeben," in said for n in range(1, fixed + 1))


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
    if kind == "private":  # also without a word for a present in it
        entry = memory.entry(talk.conn, M1, number)
        assert entry is not None and not portions.may_be_short(talk.conn, M1, entry, plan("Kinderfest"))
    assert "eingeplant" not in talk("passt", after=2) and talk.running() == []


A_YES_OR_NO = ("Wollt ihr drinnen feiern?", "Feiert ihr am Wochenende?", "Gibt es etwas, was ein Kind nicht mag?")


@pytest.mark.parametrize("asked", A_YES_OR_NO)
def test_a_ja_to_a_question_accepts_no_plan(talk: Talk, asked: str) -> None:
    old = (asked, ASKS[1]["text"])
    talk.claude.answers = [feast(asks=[ask(asked), ASKS[1]])]
    talk.claude.answers.append(lambda sent: feast(asks=[PLAN_B], geklaert=[sent.texts.index(q) + 1 for q in old]))
    talk(FIRST)
    assert talk("ja", after=1) == chat_talk.ASK_ALL_OF_IT and talk.running() == []
    assert "Habt ihr einen Plan B? Sonst frage ich" in talk("Ein Kind mag keine Nüsse", after=2)
    assert talk("ja", after=3) == chat_talk.ASK_ALL_OF_IT and talk.running() == []  # it was only mentioned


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
        said = talk({"but": "Ohne Kuchen. passt", "behind": "passt, aber ohne Kuchen"}.get(between, "passt"), after=2)
        assert (f"Dann schreib: ja {number}" in said) is (between in ("reminder", "answer"))
    assert talk.running() == [] and len(talk.open()) == 1
    if between == "ja":
        assert talk("passt", after=3).startswith("Gut, eingeplant.")


def test_two_guesses_stay_apart_and_a_day_at_the_end_has_one_full_stop(talk: Talk) -> None:
    asked = [ask("Wo feiert ihr?", None, "ihr feiert zu Hause, drinnen"), ask("Wie lange?", None, "Besuch bis 22.2.")]
    talk.claude.answers = [feast(schritte=[step("Eins holen.", "2027-02-16")], fragen=asked)]
    assert "• Eins holen, bis" in talk(FIRST)
    said = talk("passt", after=1)
    assert "Ich plane erst mal so: ihr feiert zu Hause, drinnen; Besuch bis 22.2. Passt was" in said


def test_passt_names_what_no_briefing_would_say_in_time_and_the_guesses(talk: Talk) -> None:
    steps = [step(text, day) for text, day in (("Eins holen", "2027-01-16"), ("Zwei holen", "2027-01-16"))]
    steps += [step("Drei holen", "2027-01-17"), step("Vier holen", "2027-01-18")]  # a Sunday and the Monday after it
    talk.claude.answers = [feast(schritte=steps, fragen=[ask("Wo wollt ihr feiern?", None, "zu Hause")])]
    assert "Drei holen" not in talk(FIRST)
    said = talk("passt", after=1)
    assert "\n\nBis Sonntag steht noch an\n• Drei holen, bis 17. Januar\n\n" in said and "Vier holen" not in said
    assert "Ich plane erst mal so: zu Hause. Passt was nicht, sag Bescheid." in said
    talk.claude.answers = [settles("Wo wollt ihr feiern?")]
    assert "Danke, das passt zu dem, was wir schon haben." in talk("Nein, im Garten", after=3)
    assert "zu Hause" not in talk.claude.text  # no parent has said it


def test_a_ja_after_a_restart_names_what_nobody_has_read(talk: Talk) -> None:
    days = (("Eins", "2027-01-16"), ("Zwei", "2027-01-16"), ("Drei", "2027-01-17"), ("Vier", "2027-01-25"))
    talk.claude.answers = [feast(schritte=[step(f"{name} holen", day) for name, day in days])]
    talk(FIRST)
    chat_plans._states.clear()
    receipt.begin(0)
    said = talk(f"ja {talk.open()[0]}", after=1)
    assert "Alle vier Schritte zeigt: alles\n\nBis Sonntag steht noch an\n• Drei holen" in said
    assert "Vier holen" in talk("alles", after=2)


def test_no_guess_stands_against_what_a_parent_has_said(talk: Talk) -> None:
    talk.claude.answers = [feast(), feast()]  # Claude leaves the answered question open
    talk(FIRST)
    talk("Auf dem Spielplatz, 5 Kinder", after=1)
    said = talk("passt", after=2)
    assert said.startswith("Gut, eingeplant.") and "Ich plane erst mal" not in said


@pytest.mark.parametrize(
    ("text", "is_short"), [("Etwas Schönes für Papa besorgen", False), ("Kaffee für die Eltern", True)]
)
def test_a_thing_for_a_parent_is_never_left_out(talk: Talk, text: str, is_short: bool) -> None:
    talk.claude.answers = [feast(schritte=[*feast()["schritte"], step(text, "2027-02-19")])]
    assert ("Mit „passt“ plane ich es ein" in talk(FIRST)) is is_short


EGG = "Kleine Osterüberraschung für Mika Muster besorgen, die sich gut heimlich mitnehmen lässt"


@pytest.mark.parametrize(
    ("texts", "is_short"),
    [
        ((EGG,), True),
        (("Überraschung für die Kinder besorgen",), True),
        (("Heimlich etwas besorgen",), False),
        (("Überraschung besorgen",), False),
        (("Überraschung für Kimberlyn besorgen",), False),
        (("Überraschung für Mika und Kimberlyn besorgen",), False),
        (("Für Mika heimlich etwas besorgen",), False),  # no word for a present
        (("Überraschung für Mika und Papa besorgen",), False),
        (("Überraschung für die Kinder und Papa besorgen",), False),
        (("Überraschung für Mika besorgen, Jonas weiß nichts davon",), False),
        (("Mit Mika ein Geschenk für Papa basteln",), False),
        (("Geschenke besorgen: eins für Mika, eins für Mama",), False),
        (("Überraschung besorgen", "Eins für Mika aussuchen"), False),
        ((EGG, "Mama bekommt auch eins"), False),
        ((EGG, "Überraschung für Mika zum Geburtstag von Papa"), False),
    ],
)
def test_a_present_whose_text_says_it_is_for_a_child_hides_nothing(
    talk: Talk, texts: tuple[str, ...], is_short: bool
) -> None:
    more = [step(one, "2027-02-19", geschenk_fuer="jemand anderes") for one in texts]
    beds = [step("Unterkunft buchen", "2027-01-20"), step("Fahrkarten kaufen", "2027-01-25")]
    talk.claude.answers = [feast(schritte=[*beds, *more], titel="Fahrt an die Ostsee", anlass="Ostseereise")]
    names, _ = family.for_filter(talk.conn, M1)
    head = ("Fahrt an die Ostsee", "Ostseereise")
    assert thinking.may_be_for_a_parent(head, (*head, "Unterkunft buchen", *texts), names) is not is_short
    said = talk(FIRST)
    if "darum ist es nicht gespeichert" in said:  # the plan that both read has nothing of it any more
        assert not is_short and all(one not in talk("alles", after=1) for one in texts if one != EGG)
        return
    assert ("Mit „passt“ plane ich es ein" in said) is is_short
    talk("passt", after=1)
    assert bool(talk.running()) is is_short


@pytest.mark.parametrize("claim", ["unklar", "beide"])
def test_a_present_that_claude_doubts_never_gets_into_the_plan_for_both(talk: Talk, claim: str) -> None:
    beds = [step("Unterkunft buchen", "2027-01-20"), step("Fahrkarten kaufen", "2027-01-25")]
    egg = step(EGG, "2027-02-19", geschenk_fuer=claim)
    talk.claude.answers = [feast(schritte=[*beds, egg], titel="Fahrt an die Ostsee", anlass="Ostseereise")]
    assert "darum ist es nicht gespeichert" in talk(FIRST)
    assert "Unterkunft" in (shown := talk("alles", after=1)) and "Osterüberraschung" not in shown


@pytest.mark.parametrize("wrong", [{"schritt": True}, {"schritt": "1"}, {"annahme": "siehe www.example.com"}])
def test_a_wrong_help_costs_only_itself(talk: Talk, wrong: dict[str, Any]) -> None:
    talk.claude.answers = [feast(asks=[ASKS[0] | wrong])]
    assert "acht Schritte" in talk(FIRST)
    [hint] = keep.plan_questions(talk.conn, M1).values()
    assert (hint.step is None, hint.assumption is None) == ("schritt" in wrong, "annahme" in wrong)


@pytest.mark.parametrize(
    "text", ["Familie", "Unsere Familie", "Ben gehört auch dazu", "Oma Hilde gehört auch dazu", "Noch ein Kind: Ben"]
)
def test_who_comes_is_an_answer_and_no_word_about_the_family(talk: Talk, text: str) -> None:
    talk.claude.answers = [feast(asks=[ask("Wen wollt ihr einladen?")]), feast(asks=[])]
    talk(FIRST)
    assert talk(text, after=1).startswith(f"Alles klar: „{text}“")
    for order in ("Ben gehört auch zur Familie", "Neues Familienmitglied: Ben", "Füge Ben als Kind hinzu"):
        assert chat_facts.is_command(order, is_asked=True)


# ---- the day that Claude does not know ----


@pytest.mark.parametrize("title", ["Geburtstag von Mika Muster mit Kinderfeier", "Kindergeburtstag"])
def test_the_second_request_knows_as_much_as_the_first(talk: Talk, title: str) -> None:
    """The birthday itself never leaves, only that the family knows the day."""
    born = "UPDATE fact SET born_on = '2021-02-20' WHERE name = 'Mika Muster'"
    talk.conn.execute(born)
    asks_for_it = ask("An welchem Tag hat Mika Muster Geburtstag?")
    guessed = [step("Thermoskannen bereitlegen", "2027-01-29"), step("Becher holen", "Zieltag minus 2")]
    supplement = feast(titel=title, zieltag="DATUM_1", schritte=guessed, fragen=[asks_for_it])
    talk.claude.answers = [feast(titel=title), supplement]
    talk(FIRST)
    said = talk("Spielplatz ab 14 Uhr, 5 Kinder. passt", after=1)
    first, second = talk.claude.sent
    assert "wird am DATUM_1 6" in "\n".join(first.texts) and second.texts[0].endswith(", DATUM_1")
    for sent in (first, second):
        assert sent.birthday is None
        assert not re.search(r"20\.|0?2\.20|februar|samstag|2021|2027-02", "\n".join(sent.texts), re.IGNORECASE)
    assert "An welchem Tag" not in said
    [days] = [{s.text: s.due_on for s in content(talk.conn, n).steps} for n in talk.open()]
    assert days["Becher holen"] == date(2027, 2, 18)
    assert date(2027, 1, 30) < days["Thermoskannen bereitlegen"] < date(2027, 2, 20)  # no day of a guess


def test_the_order_of_the_steps_is_all_that_a_guessed_day_tells(talk: Talk) -> None:
    guessed = [step(text, day) for text, day in (("Eins holen", "2027-01-17"), ("Zwei holen", "2027-01-19"))]
    talk.claude.answers = [feast(zieltag="DATUM_1", schritte=guessed)]
    talk(FIRST)
    days = [one.due_on for n in talk.open() for one in content(talk.conn, n).steps]
    assert date(2027, 1, 20) < days[0] < days[1] < date(2027, 2, 20)


def test_a_supplement_says_that_the_plan_runs_already(talk: Talk) -> None:
    more = [step("Thermoskannen bereitlegen", "Zieltag minus 1")]
    talk.claude.answers = [feast(), settles(ASKS[0]["text"], schritte=more)]
    talk(FIRST)
    said = talk("Auf dem Spielplatz. passt", after=1)
    assert said.startswith("Gut, eingeplant.") and "\nDazu käme noch:\n" in said


# ---- a sentence with a day that nobody has understood ----

SEA = "Am 27.3. fahren wir an die Ostsee"


def test_moss_offers_to_think_along(talk: Talk) -> None:
    assert talk(SEA) == "Am 27. März: Soll ich da mitdenken?"
    assert talk.claude.sent == [] and talk.open() == []
    talk.claude.answers = [answer(step("Unterkunft buchen", "2027-02-01"), titel="Ostsee", anlass="Ostsee")]
    assert "Unterkunft buchen" in talk("ja", after=1)
    assert [content(talk.conn, n).target_on for n in talk.open()] == [date(2027, 3, 27)]


@pytest.mark.parametrize("reply", ["nein", "Danke!", "a reminder"])
def test_without_a_yes_nothing_is_stored_or_sent(talk: Talk, reply: str) -> None:
    talk(SEA)
    if reply == "a reminder":
        receipt.note_text(M1, receipt.LastText("reminder", int(NOW_DT.timestamp()) + 60))
        reply = "ja"
    assert "Gedanken" not in talk(reply, after=2)
    talk("ja", after=3)
    assert talk.claude.sent == [] and talk.open() == [] and not keep.thoughts(talk.conn, M1)


@pytest.mark.parametrize(
    "text",
    [
        "Am 3.1. waren wir an der Ostsee",
        "Am 3.1. Ostsee",
        "Wir fahren an die Ostsee",
        "Am 27.3. fahren wir nicht an die Ostsee",
        "bin am 27.3. wieder da",
        "morgen um 15 Uhr",
        "Am 27.3. oder am 3.4. fahren wir an die Ostsee",
        "Fahren wir am 27.3. an die Ostsee?",
        "Heute um 15 Uhr sind wir an der Ostsee",
        "Am 27.3. hat Mika eine Operation",
    ],
)
def test_without_one_day_ahead_moss_offers_nothing(talk: Talk, text: str) -> None:
    assert "mitdenken" not in talk(text)


@pytest.mark.parametrize("intent", ["wissen eintragen", "streichen", "verschieben", "übergeben", "erledigt"])
def test_moss_offers_it_too_where_it_can_do_nothing_else(talk: Talk, intent: str) -> None:
    talk.intents = {SEA: intent}
    assert talk(SEA) == "Am 27. März: Soll ich da mitdenken?"
    assert "Gut, dann nicht." in talk("nein", after=1)
    assert talk.claude.sent == [] and talk.open() == [] and not keep.thoughts(talk.conn, M1)


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        (SEA, "vergessen"),
        (SEA, "wissen zeigen"),
        (SEA, "vorbereiten"),
        ("Der Ausflug am 27.3. ist gebucht", "erledigt"),
        ("Den Ausflug am 27.3. können wir streichen", "streichen"),
        ("Das Waschmittel wird knapp, am 27.3. ist Elternabend", "wissen eintragen"),
        ("Am 27.3. hat Mika eine Operation", "wissen eintragen"),
        (f"{SEA}, nur für mich", "wissen eintragen"),
    ],
)
def test_it_offers_nothing_where_something_else_is_meant(talk: Talk, text: str, intent: str) -> None:
    talk.intents = {text: intent}
    assert "mitdenken" not in talk(text) and talk.claude.sent == []


# ---- a bare yes, and a Claude that takes its time ----


def _a_question(talk: Talk, kind: str) -> tuple[str, str]:
    """moss asks something at minute 60 that a bare yes answers. The yes, and what then stands in the reply."""
    talk.claude.answers = [feast(asks=ASKS[:3]), feast(asks=ASKS[:3])]
    asks, text, yes, told = {
        "think": ("Soll ich da mitdenken?", SEA, "ja", "Schritte im Kopf"),
        "belongs": ("Gehört das zu", "Am Spielplatz", "ja", "Notiert für"),
        "second": ("Gehört das zu", "Ja, wir feiern im Garten", "ja", "Notiert für"),
        "plan": ("Mit „passt“ plane ich es ein", FIRST, "passt", "Gut, eingeplant."),
        "ja": ("Mit „passt“ plane ich es ein", FIRST, "ja", "Gut, eingeplant."),
        "thought": ("als Gedanken merken?", "Das mit dem Keller und dem Dings", "ja", "Notiert"),
    }[kind]
    if kind in ("belongs", "second"):
        takes, rings, talk.takes, talk.rings, talk.claude.answers = talk.takes, talk.rings, 0, False, []
        started(talk)
        talk.takes, talk.rings, talk.claude.answers = takes, rings, [party()]
    if kind == "second":
        talk.plans.add(text)
    if kind == "ja":
        talk.claude.answers = [feast(asks=[])]
    assert asks in talk(text, after=60)
    return yes, told


KINDS = ("think", "belongs", "second", "plan", "ja", "thought")


@pytest.mark.parametrize("takes", [0, 2, 20])
@pytest.mark.parametrize("kind", KINDS)
def test_a_bare_yes_counts_however_long_claude_has_taken(talk: Talk, kind: str, takes: int) -> None:
    talk.takes = takes
    yes, told = _a_question(talk, kind)
    assert told in talk(yes, after=61)


@pytest.mark.parametrize("takes", [2, 20])
@pytest.mark.parametrize("kind", [one for one in KINDS if one != "thought"])  # that one has a rule of its own
def test_a_bare_yes_accepts_nothing_if_a_reminder_came_while_claude_thought(talk: Talk, kind: str, takes: int) -> None:
    talk.takes, talk.rings = takes, True
    yes, told = _a_question(talk, kind)
    talk.rings, before = False, talk.open()
    assert told not in talk(yes, after=61)
    assert talk.open() == before and talk.running() == [] and talk.noted() == []


def test_the_names_come_first_here_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for talk in _talk("empty", tmp_path, monkeypatch):
        talk(SEA, after=1)
        assert "Vorher eine Frage: Wie heißt du?" in talk("ja", after=2) and talk.claude.sent == []


def test_a_guess_stands_beside_its_question_as_a_guess(talk: Talk) -> None:
    talk.claude.answers = [feast(fragen=[ASKS[0]])]
    talk(FIRST)
    assert "ich plane erst mal so" not in talk("alles", after=1)  # moss has not said it yet
    talk("passt", after=2)
    assert "„Wo wollt ihr feiern?“, ich plane erst mal so: „zu Hause“" in talk("alles", after=3)


# ---- after an answer ----


def test_after_an_answer_moss_says_only_what_has_changed(talk: Talk) -> None:
    def goes_on(sent: Filtered) -> dict[str, Any]:
        kept = feast(7)["schritte"]
        new = step("Regenplane leihen", "2027-02-11")
        return feast(schritte=[*kept, new], fragen=[], geklaert=[sent.texts.index("Wo wollt ihr feiern?") + 1])

    talk.claude.answers = [feast(), goes_on]
    talk(FIRST)
    said = talk("Auf dem Spielplatz", after=1)
    assert said.startswith("Alles klar: „Auf dem Spielplatz“. Das lest ihr beide.\n\nNeu dazu\n• Regenplane leihen")
    assert "Ort und Uhrzeit" not in said and "\n\nFällt weg\n• „Kuchen backen“\n" in said and said.count("?") <= 1
    [number] = talk.open()
    assert talk("passt", after=2).startswith("Gut, eingeplant.") and talk.running() == [number]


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
    quiet = runs(home, "Zoo", ("Eintritt", "2027-02-10", None), private=True)
    memory.set_marker(home.conn, f"quiet-{M1}-{quiet}", "1")  # "Keine Fragen zu 14"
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
    guess = "Bei „Fasching“ plane ich erst mal so: Schminke wie immer. Passt was nicht, sag Bescheid."
    assert "Zu „Fasching“: Was ist mit Schminke?" in home.morning("02-02")
    assert guess in home.morning("02-03") and guess not in home.morning("02-04")
    assert "ich plane erst mal so: „Schminke wie immer“" in home.say(f"zeig {number}")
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
    assert "plane ich erst mal so" not in home.morning("02-03")


@pytest.mark.parametrize("text", ["ja", "nein", "mache ich"])
def test_a_short_answer_belongs_to_the_question_of_the_morning(home: Home, text: str) -> None:
    number = runs(home, "Fasching", ("Schminke", "2027-02-04", None))
    home.morning("02-02")
    home.say(text, "02-02 12:10")
    assert [(one.question, one.text) for one in memory.notes(home.conn, M1)[number]] == [
        ("Was ist mit Schminke?", text)
    ]


def test_a_nein_to_a_guess_is_no_answer_to_its_question(home: Home) -> None:
    runs(home, "Fasching", ("Schminke", "2027-02-04", None))
    home.morning("02-02")
    assert "plane ich erst mal so" in home.morning("02-03")
    home.say("nein", "02-03 12:10")
    assert not memory.notes(home.conn, M1)


def test_a_step_goes_on_its_day_after_a_yes(home: Home) -> None:
    number = runs(home, "Fasching", ("Schminke", "2027-02-04", None), ("Kisten", "2027-02-20", None))
    home.morning("02-04")
    assert "„Schminke“" in home.say("brauchen wir nicht", "02-04 12:10")
    home.say("ja", "02-04 12:11")
    assert [one.status for one in content(home.conn, number).steps] == ["dropped", "open"]


def test_a_clock_that_was_ahead_stops_no_question(home: Home) -> None:
    runs(home, "Fasching", ("Schminke", "2027-02-04", None))
    portions.has_asked(home.conn, M1, date(2036, 1, 1))
    assert "Was ist mit Schminke?" in home.morning("02-02")


def test_the_week_does_not_count_what_moss_has_guessed(home: Home) -> None:
    runs(home, "Fasching", ("Schminke", "2027-02-04", None), ("Kisten", "2027-02-25", None))
    home.morning("02-02")
    assert "habe ich noch 1 Frage" not in home.morning("02-02", clock="18:00")
    home.morning("02-03")
    assert "Zu Fasching habe ich noch 1 Frage: " in home.morning("02-07", clock="18:00")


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
    # who does it is asked every morning and is no question of its own
    said = home.morning("02-02").replace("• Wer übernimmt 2?", "")
    assert ("?" in said) is (about is not None)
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
    assert home.said[1].startswith("Gut, eingeplant.")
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
    assert "Gut, du machst „Gästeliste schreiben“" in talk(typed.format(guests), after=2)
    assert talk.running() == [number]
    assert [step.member_id for step in content(talk.conn, number).steps][:3] == [None, M1, None]
