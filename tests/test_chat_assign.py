"""Part W8-5: a sentence the code cannot assign goes to Claude once more, with the filtered list of what is open.

Everything goes through `chat.respond` with a scripted Claude, so no request leaves the machine. Each case has its
counter-example beside it: something nearly the same that must end the other way.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from llm_world import EngineWorld, ScriptedClaude, make_engine
from privacy_world import person, thing
from test_chat_match import ANNA, BACK, EVENING, JONAS, UNKNOWN, WHO, Home, day, ts
from test_notify import Live

from moss import (
    assign_probe,
    brain,
    chat,
    chat_match,
    chat_over,
    chat_plans,
    claude,
    keep,
    memory,
    only_own,
    privacy,
    protocol_file,
    receipt,
    scheduler,
    store,
    words,
)
from moss.__main__ import ahead
from moss.brain import Reading
from moss.channel import Inbound
from moss.claude import Failed
from moss.memory import Plan, Rhythm, Step
from moss.privacy import Filtered, Name
from moss.prompts import zuordnen

FOOD = "die Dosen sind besorgt"
FED = Reading("erledigt", None, "die Dosen")


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Callable[[], Home]]:
    made: list[Home] = []

    def make() -> Home:
        receipt.begin(0)
        made.append(Home(tmp_path / f"h{len(made)}"))
        return made[-1]

    yield make
    for one in made:
        one.w.close()


class Talk:
    """A home with a scripted Claude. `cost`: seconds of the clock for each request."""

    def __init__(self, h: Home, *script: Any, cost: float = 0.0, released: bool = True) -> None:
        self.h = h
        self.claude = ScriptedClaude(*script)
        self.world: EngineWorld = make_engine(self.claude, released=released, wall_start=h.now)
        self.claude.mono, self.claude.cost = self.world.mono, cost
        self.limits: list[tuple[float, int]] = []
        real = self.claude.send

        def send(body: bytes, deadline: float, most: int = 2) -> Any:
            self.limits.append((deadline - self.world.mono(), most))
            return real(body, deadline, most)

        self.claude.send = send  # type: ignore[method-assign]

    def say(self, text: str, who: int = ANNA) -> str:
        self.h.now += timedelta(seconds=5)
        self.world.wall.now = self.h.now
        said = chat.respond(self.h.conn, who, Inbound(WHO[who], text), self.h.now, engine=self.world.engine)
        return "\n".join(one.text for one in said)

    def heard(self, text: str, who: int = ANNA) -> tuple[str, list[str]]:
        return self.h.changed_by(lambda: self.say(text, who))

    @property
    def texts(self) -> list[str]:
        """The texts of the last request: the message and its list."""
        content = json.loads(json.loads(self.claude.calls[-1].body)["messages"][0]["content"])
        return list(content["Texte"].values())

    @property
    def runs(self) -> list[str]:
        systems = {s.system: run for run, s in claude.RUN_SETTINGS.items()}
        return [systems[json.loads(call.body)["system"]] for call in self.claude.calls]

    def answer(self, art: str, *words: str, piece: str | None = None, when: str | None = None, who: Any = None) -> Any:
        """What Claude says about the entries with these words. `piece`: the whole message if none is given."""

        def made(text: str) -> str:
            numbers = [n for word in words for n, one in enumerate(self.texts, 1) if n > 1 and word in one]
            assert len(numbers) == len(words), (words, self.texts)
            aim = numbers[0] if len(numbers) == 1 else None
            return parts((art, aim, [] if aim else numbers, text if piece is None else piece, when, who))

        return made


def parts(*rows: tuple[Any, ...]) -> str:
    names = ("art", "ziel", "auswahl", "stelle", "zeit", "wer")
    return json.dumps({"teile": [dict(zip(names, row, strict=True)) for row in rows]}, ensure_ascii=False)


def talk(h: Home, first: Any, *answer: Any, **options: Any) -> Talk:
    """`answer`: the arguments of `Talk.answer`, or one raw answer."""
    t = Talk(h, first, **options)
    more = answer[-1] if answer and isinstance(answer[-1], dict) else {}
    if answer:
        words = answer[:-1] if more else answer
        is_raw = len(words) == 1 and (not isinstance(words[0], str) or words[0].startswith("{"))
        t.claude.script.append(words[0] if is_raw else t.answer(*words, **more))
    return t


def today(h: Home, first: Reading, text: str) -> str:
    """What moss says without the second look."""
    t = Talk(h, first, Failed("net"))
    said, changed = t.heard(text)
    assert changed == []
    return said


# ---- what the parent sees ----------------------------------------------------------------------------------------


def test_a_word_the_code_does_not_know_becomes_a_question_and_only_a_yes_changes_something(home: Any) -> None:
    t = talk(home(), FED, "bestellt", "Katzenfutter")
    said, changed = t.heard(FOOD)
    assert changed == [] and "Katzenfutter" in said and said.endswith("ja oder nein"), said
    assert t.runs == ["verstehen", "zuordnen"]
    said, changed = t.heard("ja")
    assert changed == ["stock: 1-02-02"], said
    refused = talk(home(), FED, "bestellt", "Katzenfutter")
    refused.say(FOOD)
    assert refused.heard("nein")[1] == []


def test_what_the_code_finds_itself_is_not_asked_again(home: Any) -> None:
    found = Talk(home(), Reading("erledigt", None, "dem Kostüm"))
    said, changed = found.heard("das mit dem Kostüm hätten wir")
    assert "Kostüm für Mika besorgen" in said and changed == [] and found.claude.reads <= 1
    assert "Meinst du" not in today(home(), FED, FOOD)


# art, words of the entry, message, wer, what the question says, what a yes changes
KINDS: dict[str, tuple[Any, ...]] = {
    "there": ("aufgefüllt", "Vorrat: Katzenfutter", "die Dosen stehen im Keller", None, "", ["stock: 2-02-02"]),
    "used": (
        "aufgebraucht",
        "Vorrat: Katzenfutter",
        "die Dosen gehen zur Neige",
        None,
        "aufgebraucht?",
        ["stock: 3-02-02"],
    ),
    "later": ("später", "Kostüm", "das Outfit wird Donnerstag was", "ich", "Do 04.02.", ["Kostüm: 02-04"]),
    "take": ("übernehmen", "Turnhalle", "um den Raum kümmere ich mich", "ich", "", ["Turnhalle: -> Anna"]),
    "ordered, a step": (
        "bestellt",
        "Kostüm",
        "das Outfit kommt mit der Post",
        None,
        "bestellt? Dann frage ich erst am",
        ["Kostüm: 02-04", "Kostüm: 02-04"],
    ),
    "over, a stock": (
        "fällt weg",
        "Vorrat: Katzenfutter",
        "die Dosen brauchen wir nie mehr",
        None,
        "ganz vergessen? Zurückholen kann ich ihn dann nicht.",
        ["stock: gone"],
    ),
    # what Claude may say of more kinds of things than before
    "another time, a rhythm": ("andere zeit", "Papiertonne", "das Altpapier erst Donnerstag", None, "Do 04.02.", []),
    "waits, a reminder": ("wartet", "Elternbeitrag", "beim Geld hängt es bis Freitag", None, "Fr 05.02.", []),
    "there, a reminder": ("aufgefüllt", "Handschuhe", "für die Finger ist was da", None, "", ["Handschuhe: done"]),
    "to the other, no first name": ("abgeben", "Kostüm", "das Outfit macht Papa", "anderer Elternteil", "Jonas", []),
}
WHEN = {"later": "Donnerstag", "another time, a rhythm": "Donnerstag", "waits, a reminder": "Freitag"}


@pytest.mark.parametrize("name", KINDS)
def test_each_kind_is_a_question_and_a_yes_does_it(home: Any, name: str) -> None:
    art, words, message, who, part, wanted = KINDS[name]
    first = Reading("erledigt", None, message.split()[1])
    t = talk(home(), first, art, words, {"when": WHEN.get(name), "who": who})
    said, changed = t.heard(message)
    assert t.runs == ["verstehen", "zuordnen"]
    assert changed == [] and part in said and BACK not in said, said
    assert said.rstrip().endswith("ja oder nein"), said
    said, changed = t.heard("ja")
    assert set(wanted) <= set(changed), (said, changed)


def test_no_answer_does_anything_without_a_yes(home: Any) -> None:
    """Every kind Claude can name, for every kind of thing it may be said of."""
    entries = {"step": "Kostüm", "alarm": "Elternbeitrag", "stock": "Vorrat: ", "rhythm": "Papiertonne"}
    for art, kinds in brain.ARTS.items():
        for kind in sorted(kinds):
            t = talk(home(), FED, art, entries[kind], {"who": "anderer Elternteil" if art == "abgeben" else None})
            said, changed = t.heard(FOOD)
            assert changed == [] and len(t.runs) == 2, (art, kind, said)


def test_handing_over_to_somebody_else_is_not_for_moss(home: Any) -> None:
    first = Reading("übergeben", None, "das Outfit")
    for who, is_asked in (("anderer Elternteil", True), ("jemand anderes", False)):
        text = "um das Outfit kümmert sich jemand"
        t = talk(home(), first, "abgeben", "Kostüm", {"who": who})
        said, changed = t.heard(text)
        assert changed == [] and ("Kostüm für Mika besorgen" in said) is is_asked, said


def test_several_that_fit_are_a_numbered_list(home: Any) -> None:
    first = Reading("erledigt", None, "das Süße")
    t = talk(home(), first, "erledigt", "Kuchen für das Buffet backen", "Kuchen bestellen")
    said, changed = t.heard("das Süße ist geregelt")
    assert changed == [] and "1 „Kuchen für das Buffet backen“" in said and "2 „Kuchen bestellen“" in said, said
    assert t.heard("2")[1] == ["Kuchen: done"]
    one = talk(home(), first, "erledigt", "Kuchen bestellen")
    assert "Buffet" not in one.say("das Süße ist geregelt")


def test_whether_only_one_fits_is_counted_by_the_code(home: Any) -> None:
    for text, is_list in (("Kostüm für Mika besorgen", True), ("Krone für Mika besorgen", False)):
        h = home()
        h.plan("Karneval im Verein", day(2, 9), Step(text, day(2, 8), False, "member", ANNA))
        t = Talk(h, Reading("erledigt", None, "das Outfit"))
        t.claude.script.append(
            lambda _, t=t: parts(  # type: ignore[misc]
                (
                    "erledigt",
                    next(n for n, one in enumerate(t.texts, 1) if "Kostüm" in one),
                    [],
                    "Outfit",
                    None,
                    None,
                )
            )
        )
        said, changed = t.heard("das Outfit hängt im Schrank")
        assert changed == [] and ("\n2 „" in said) is is_list, said


def test_the_second_matter_of_a_message_is_named(home: Any) -> None:
    text = "das Outfit hängt im Schrank und der Raum ist angefragt"
    t = Talk(home(), Reading("erledigt", None, "das Outfit"))

    def both(_: str) -> str:
        at = {word: n for n, one in enumerate(t.texts, 1) for word in ("Kostüm", "Turnhalle") if word in one}
        return parts(
            ("erledigt", at["Kostüm"], [], "das Outfit hängt im Schrank", None, None),
            ("erledigt", at["Turnhalle"], [], "der Raum ist angefragt", None, None),
        )

    t.claude.script.append(both)
    said, changed = t.heard(text)
    assert changed == [] and "Kostüm" in said
    assert said.endswith("ja oder nein\nDas schreib mir bitte danach noch einmal allein: „der Raum ist angefragt“"), (
        said
    )


def test_a_part_that_is_of_no_use_takes_nothing_else_along(home: Any) -> None:
    good, last = "das Outfit hängt im Schrank", "der Raum ist angefragt"
    once_more = f"danach noch einmal allein: „{last}“"
    for text, piece, named in (
        (f"{good} und {last}", last, once_more),
        (f"{good} und {last}", "etwas anderes", once_more),  # Claude has not copied it, but it stands in the message
        (good, "etwas anderes", chat_match.NOT_READ_TEXT),
    ):
        t = Talk(home(), Reading("erledigt", None, "das Outfit"))

        def answer(_: str, t: Talk = t, piece: str = piece) -> str:
            [at] = [n for n, one in enumerate(t.texts, 1) if "Kostüm für" in one]
            return parts(("erledigt", at, [], good, None, None), ("bestellt", 99, [], piece, None, None))

        t.claude.script.append(answer)
        said, changed = t.heard(text)
        assert changed == [] and "Kostüm für Mika besorgen“ erledigt? ja oder nein\n" in said, said
        assert said.endswith(named) and said.count("noch einmal allein") == 1, said
        assert t.heard("ja")[1] == ["Kostüm: done"]


def test_what_was_done_while_claude_was_reading_is_not_asked(home: Any) -> None:
    t = Talk(home(), Reading("erledigt", None, "das Outfit"))

    def answer(text: str) -> str:
        said = t.answer("erledigt", "Kostüm")(text)
        assert "Erledigt" in t.h.say("Kostüm für Mika ist besorgt", JONAS)
        return str(said)

    t.claude.script.append(answer)
    said = t.say("das Outfit hängt im Schrank")
    assert said.endswith("„Kostüm für Mika besorgen“ ist schon erledigt.") and "ja oder nein" not in said


def test_a_day_is_counted_from_the_time_after_the_answer(home: Any) -> None:
    for seconds, shown in ((5, "Do 04.02."), (20, "Fr 05.02.")):
        h = home()
        h.now = h.now.replace(day=2, hour=23, minute=59, second=45)
        t = Talk(h, Reading("verschieben", None, "das Geld"))

        def answer(text: str, t: Talk = t, seconds: int = seconds) -> str:
            t.world.wall.now += timedelta(seconds=seconds)
            return str(t.answer("später", "Elternbeitrag", when="übermorgen")(text))

        t.claude.script.append(answer)
        assert shown in t.say("das Geld für die Kita schicke ich übermorgen")


def test_a_step_and_a_reminder_about_the_same_are_one_matter(home: Any) -> None:
    for entry, art, changes in (
        ("Erinnerung: Kostüm", "erledigt", ["Kostüm: done", "Kostüm: done"]),
        ("Schritt: Kostüm", "erledigt", ["Kostüm: done", "Kostüm: done"]),
        ("Erinnerung: Kostüm", "fällt weg", ["Kostüm: done"]),
    ):
        h = home()
        h.alarm(9, ANNA, "Kostüm für Mika besorgen", ts(day(2, 6), 9))
        t = talk(h, Reading("erledigt", None, "das Outfit"), art, entry)
        said, changed = t.heard("das Outfit hängt im Schrank")
        assert changed == [] and "\n2 „" not in said, said
        said, changed = t.heard("ja")
        assert changed == changes, (entry, art, said)


# ---- an answer that is of no use ---------------------------------------------------------------------------------

BAD: dict[str, str] = {
    "a number that is not in the list": parts(("erledigt", 99, [], FOOD, None, None)),
    "a number as a text": parts(("erledigt", "2", [], FOOD, None, None)),
    "true as a number": parts(("erledigt", True, [], FOOD, None, None)),
    "no number": parts(("erledigt", None, [], FOOD, None, None)),
    "an art that is not in the table": parts(("gelöscht", 2, [], FOOD, None, None)),
    "a piece that is not in the message": parts(("erledigt", 2, [], "das Futter ist da", None, None)),
    "a time that is not in the message": parts(("erledigt", 2, [], FOOD, "morgen", None)),
    "a taker who contradicts": parts(("übernehmen", 2, [], FOOD, None, "anderer Elternteil")),
    "a giver who contradicts": parts(("abgeben", 2, [], FOOD, None, "ich")),
    "too many parts": parts(*[("erledigt", 2, [], FOOD, None, None)] * 7),
    "somebody who is not in the table": parts(("erledigt", 2, [], FOOD, None, "Jonas")),
    "no part": '{"teile": []}',
    "two bad parts": parts(("erledigt", 98, [], "die Dosen", None, None), ("erledigt", 99, [], "besorgt", None, None)),
    "another field": parts(("erledigt", 2, [], FOOD, None, None))[:-1] + ', "sql": "x"}',
    "no JSON": "das Katzenfutter",
}


def test_an_answer_of_no_use_is_refused() -> None:
    sent = request(FOOD, "Katzenfutter")
    for good in (("erledigt", 2, [], FOOD, None, None), ("abgeben", 2, [], FOOD, None, "anderer Elternteil")):
        assert brain.read_parts(parts(*[good] * brain.MOST_PARTS), sent, ["alarm"]) is not None
    for name, answer in BAD.items():
        assert brain.read_parts(answer, sent, ["alarm"]) is None, name


def test_a_kind_of_thing_that_does_not_fit_is_not_understood(home: Any) -> None:
    for art, entry, is_used in (
        ("aufgefüllt", "Kostüm", False),
        ("aufgebraucht", "Papiertonne", False),
        ("fällt aus", "Kostüm", False),
        ("fällt aus", "Papiertonne", True),
    ):
        t = talk(home(), FED, art, entry)
        assert (t.say(FOOD) != today(home(), FED, FOOD)) is is_used, (art, entry)


def test_nothing_that_fits_leaves_the_answer_of_today(home: Any) -> None:
    """So that the offer to keep it as a thought can still follow."""
    unclear, text = Reading("unklar", None, None), "die Dosen stehen im Keller"
    for answer in ("neu", "unklar", BAD["a number that is not in the list"]):
        t = talk(home(), unclear, answer)
        said, changed = t.heard(text)
        assert (said, changed) == (today(home(), unclear, text), []) and UNKNOWN in said and len(t.runs) == 2
        assert t.world.health.counts["own"] == 0  # refused, not failed


# ---- one request more, and no longer than today ------------------------------------------------------------------


def test_the_second_request_has_the_time_the_first_one_left(home: Any) -> None:
    for cost, wanted in ((8.0, [(20.0, 2), (12.0, 1)]), (17.5, [(20.0, 2)])):
        t = talk(home(), FED, "bestellt", "Katzenfutter", cost=cost)
        said = t.say(FOOD)
        assert t.limits == wanted, cost
        assert ("Katzenfutter" in said) is (len(wanted) == 2)


def test_it_counts_towards_the_requests_of_a_day(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for most, runs in ((2, 2), (1, 1)):
        monkeypatch.setattr(claude, "MAX_REQUESTS", most)
        t = talk(home(), FED, "bestellt", "Katzenfutter")
        said = t.say(FOOD)
        assert len(t.runs) == runs and ("Katzenfutter" in said) is (runs == 2)


def test_a_silent_claude_leaves_the_answer_of_today_and_is_not_asked_a_third_time(home: Any) -> None:
    for silent in (Failed("net"), Failed("limit"), RuntimeError("x")):
        t = Talk(home(), FED, silent)
        said, changed = t.heard(FOOD)
        assert (said, changed) == (today(home(), FED, FOOD), []) and t.claude.reads == 2


def test_after_two_lost_second_looks_only_the_first_one_goes_on(home: Any) -> None:
    lost, more = Failed("net"), (FED, FED)
    t = Talk(home(), FED, lost, FED, "kein JSON", FED, lost, FED, lost, *more, "kein JSON", FED, "kein JSON")
    for _ in range(4):
        t.say(FOOD)
    assert t.runs == ["verstehen", "zuordnen"] * 4 and t.world.said[-1] == "moss: claude second look off fails=2"
    assert t.world.health.fails == 0
    t.say(FOOD)
    t.world.mono.advance(59)
    assert t.world.health.looks_paused() and t.runs[8:] == ["verstehen"]
    t.world.mono.advance(2)
    t.say(FOOD)
    assert t.runs[8:] == ["verstehen"] * 2 + ["zuordnen"] and t.world.said[-1] == "moss: claude second look on"


def test_a_damaged_list_is_not_sent(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    for is_intact, runs in ((True, 2), (False, 1)):
        t = Talk(home(), FED, Failed("net"))
        seen: list[int] = []  # damaged only after the first look: else not even that goes out

        def lists_intact(_: Any, t: Talk = t, is_intact: bool = is_intact, seen: list[int] = seen) -> bool:
            seen.append(len(t.runs))
            return is_intact or not t.runs

        monkeypatch.setattr(memory, "lists_intact", lists_intact)
        t.say(FOOD)
        assert len(t.runs) == runs and 1 in seen


def test_a_bare_number_and_a_letter_are_not_sent_again(home: Any) -> None:
    letter = "die Dosen sind besorgt\nder Schrank wackelt"
    for text, runs in (("die 2", 1), ("2", 1), ("die 2 Dosen sind besorgt", 2), (letter, 1)):
        t = Talk(home(), Reading("unklar", None, None), Failed("net"))
        t.say(text)
        assert len(t.runs) == runs, text


INTENTS: tuple[Any, ...] = ("erledigt", "streichen", "übergeben", "verschieben", "unklar", "frage", "hilfe", "pause")


def test_only_five_intents_are_looked_at_again_and_nothing_without_the_release(home: Any) -> None:
    t = Talk(home(), released=False)
    assert UNKNOWN in t.say(FOOD) and t.claude.reads == 0
    first_fails = Talk(home(), Failed("net"))
    first_fails.say(FOOD)
    good = brain.Understanding(brain.NoReminder(), EVENING, "asked", intent="unklar", began=100.0)
    for released, assigns in ((True, True), (True, False), (False, True)):  # one release does not stand for the other
        engine = make_engine(ScriptedClaude(), released=released, assigns=assigns).engine
        both = released and assigns
        assert brain.may_assign(good, engine) is both
        again = [i for i in (*INTENTS, None) if brain.may_assign(replace(good, intent=i), engine)]
        assert again == (["erledigt", "streichen", "übergeben", "verschieben", "unklar"] if both else [])
    assert first_fails.claude.reads == 1  # no list after a first look without an answer


# ---- beside the other parts of wave 8 -----------------------------------------------------------------------------


def test_the_half_the_code_could_not_read_is_looked_at_when_it_comes_alone(home: Any) -> None:
    t = talk(home(), FED, "bestellt", "Katzenfutter")
    said, changed = t.heard(f"Kostüm ist fertig und {FOOD}")
    assert changed == ["Kostüm: done"] and f"noch einmal allein: „{FOOD}“" in said and t.claude.reads == 0
    said, changed = t.heard(FOOD)
    assert changed == [] and "Katzenfutter" in said and t.claude.reads == 2


def test_the_offer_to_keep_a_thought_comes_only_after_a_second_look_without_a_find(home: Any) -> None:
    unclear, text = Reading("unklar", None, None), "der Wasserhahn im Bad tropft"
    for answer, is_offered in ((("neu",), True), (("erledigt", "Papiertonne"), False)):
        t = talk(home(), unclear, *answer)
        said = t.say(text)
        assert ("als Gedanken merken" in said, "Papiertonne" in said) == (is_offered, not is_offered)
        assert t.claude.reads == 2
        assert ("Festgehalten" in t.say("ja")) is is_offered


def test_what_claude_leaves_out_is_not_lost(home: Any) -> None:
    for text, is_named in (
        ("Turnen fällt am 4.2. aus", True),
        ("Turnen fällt aus", True),
        ("morgen um 9 ist Friseur", True),
        ("bin morgen weg", True),
        ("der Friseur hat Freitag zu", True),
        ("danke dir", False),
    ):
        for whole in (f"{FOOD} und {text}", f"{text} und {FOOD}"):
            greeting = ("nichts", None, [], text, None, None)
            # not named at all, taken for a greeting, or copied with the rest as one part
            for piece, more in ((FOOD, ()), (FOOD, (greeting,)), (whole, ())):
                h = home()
                store.allow_calendar(h.conn, 1, "calendar-1", None)
                h.conn.execute(
                    "INSERT INTO appointment (calendar_id, day, title) VALUES (1, '2027-02-04', 'Turnen Mika')"
                )
                t = Talk(h, FED)

                def answer(_: str, t: Talk = t, piece: str = piece, more: Any = more) -> str:
                    [at] = [n for n, one in enumerate(t.texts, 1) if "Katzenfutter" in one]
                    return parts(("bestellt", at, [], piece, None, None), *more)

                t.claude.script.append(answer)
                said, changed = t.heard(whole)
                assert changed == [] and "Katzenfutter" in said, (whole, said)
                named = f"\nDas schreib mir bitte danach noch einmal allein: „{text}“"
                assert (named in said) is is_named, (whole, piece, said)
    # the first look of Claude was enough
    for text, when, end in (
        ("Kostüm hängt endlich im Schrank und morgen um 9 ist Friseur", None, "allein: „morgen um 9 ist Friseur“"),
        ("Kostüm hängt endlich im Schrank, sagen wir Donnerstag", "Donnerstag", "verschieben? ja oder nein"),
    ):
        t = Talk(home(), Reading("verschieben" if when else "erledigt", when, "Kostüm"))
        said, changed = t.heard(text)
        assert changed == [] and "Kostüm für Mika" in said and said.endswith(end), said


def test_what_claude_has_read_is_not_named_once_more(home: Any) -> None:
    """Its day behind a comma, and the first of two things with one verb. What nothing is stored about is named."""
    for text, piece, when, rest in (
        ("das Outfit wird noch nichts, sagen wir Donnerstag", "das Outfit wird noch nichts", "Donnerstag", ""),
        ("Outfit und Hut hängen im Schrank", "Outfit und Hut hängen im Schrank", None, "Hut hängen im Schrank"),
        ("das ist endlich da und bin morgen weg", "das ist endlich da", None, "bin morgen weg"),
        (
            "das Outfit hängt im Schrank und morgen um 9 ist Friseur",
            "das Outfit hängt im Schrank und morgen um 9 ist Friseur",
            None,
            "morgen um 9 ist Friseur",
        ),
    ):
        first = Reading("erledigt", None, piece.split()[0])
        t = talk(home(), first, "später" if when else "erledigt", "Kostüm", {"piece": piece, "when": when})
        said, changed = t.heard(text)
        assert changed == [] and "Kostüm für Mika besorgen" in said, said
        assert said.partition("noch einmal allein: ")[2] == (f"„{rest}“" if rest else ""), said


def test_the_rules_for_a_question_hold_for_what_claude_has_found(home: Any) -> None:
    """The questions are those of the code: whether it is done, on which day, and who will read a present."""
    text = "das ist endlich da"
    first = Reading("erledigt", None, "das")
    h = home()
    h.alarm(20, ANNA, "Paket abholen", ts(day(2, 5), 9))
    said, changed = talk(h, first, "erledigt", "Paket", {"piece": text}).heard(text)
    assert (said, changed) == ("Ist „Paket abholen“ erledigt? ja oder nein", [])
    assert h.changed_by(lambda: h.say("hab ich"))[1] == ["Paket: done"]

    h = home()
    h.alarm(20, ANNA, "Paket abholen", ts(day(2, 5), 9))
    said, changed = talk(h, first, "später", "Paket", {"piece": text}).heard(text)
    assert changed == [] and said.endswith("Auf wann? Schreib zum Beispiel: verschieb Paket abholen auf Freitag"), said

    h = home()
    h.alarm(20, ANNA, "Gutschein kaufen", ts(day(2, 5), 9))
    said, changed = talk(h, first, "abgeben", "Gutschein", {"piece": text, "who": brain.WHO[1]}).heard(text)
    assert changed == [] and "Jonas liest dann diesen Text. ja oder nein" in said, said
    assert h.changed_by(lambda: h.say("ok"))[1] == [] and h.changed_by(lambda: h.say("ja"))[1] != []

    h = home()
    for n, thing_ in enumerate(("Gutschein kaufen", "Überraschung einpacken")):
        h.alarm(20 + n, ANNA, thing_, ts(day(2, 5), 9))
    said = talk(h, first, "abgeben", "Gutschein", "Überraschung", {"piece": text, "who": brain.WHO[1]}).say(text)
    assert said.startswith("Jonas liest dann diesen Text.\n") and "\n2 „" in said, said

    more = {"piece": "der Raum erst am 17.3.", "when": "17.3."}
    said = talk(home(), Reading("erledigt", None, "der Raum"), "später", "Turnhalle", more).say(more["piece"])
    assert "verschieben? Das ist nach „Kindergeburtstag Mika“" in said and said.endswith("ja oder nein"), said


def test_the_run_of_the_week_and_a_sentence_share_the_limit_of_a_day(home: Any, monkeypatch: Any) -> None:
    for most, is_found in ((3, True), (2, False)):
        monkeypatch.setattr(claude, "MAX_REQUESTS", most)
        t = Talk(home(), '{"urteile": [], "zusammenhaenge": [], "ideen": []}', FED)
        t.claude.script.append(t.answer("bestellt", "Katzenfutter"))
        now, week = int(t.h.now.timestamp()), ahead(t.world.engine)
        judged = week.judge(t.h.conn, week.outlook(t.h.conn, (), now).blocks[0], (), now)
        assert judged.cause is None
        said, changed = t.heard(FOOD)
        assert changed == [] and t.runs == ["wochenausblick", "verstehen", "zuordnen"][:most]
        assert said == today(home(), FED, FOOD) if not is_found else "Katzenfutter" in said


# ---- what is in the list, and what never is ----------------------------------------------------------------------


def listing(*things: brain.Listed, names: tuple[Name, ...] = ()) -> list[str]:
    """The filtered list of these things, without a home."""
    made = brain._with_list(FOOD, things, (), names, (), EVENING.date())
    return [] if made is None else list(made[0].texts[1:])


def listed(h: Home, who: int = ANNA, text: str = FOOD) -> list[str]:
    """The list as it leaves for this parent."""
    t = Talk(h, FED, parts(("unklar", None, [], text, None, None)))
    t.say(text, who)
    assert t.runs == ["verstehen", "zuordnen"]
    return t.texts[1:]


HERS = """
Erinnerung: Fotos abholen
Erinnerung: Zeitung abbestellen
Schritt: Blumen bestellen (Geburtstag von VERWANDTE_1), offen, von niemandem übernommen
Schritt: Einladungen verteilen (Kindergeburtstag KIND_1), offen, übernommen von dir
Schritt: Kuchen bestellen (Kindergeburtstag KIND_1), offen, von niemandem übernommen
Schritt: Turnhalle anfragen (Kindergeburtstag KIND_1), offen, übernommen von ELTERNTEIL_1
Vorrat: Katzenfutter
Schritt: Bücher zurückgeben (Ausflug in die Bücherei), überfällig, von beiden Eltern übernommen, Montag, 01.02.2027
Erinnerung: Schuhe für KIND_1 kaufen, zuletzt genannt um 17:00 Uhr, Dienstag, 02.02.2027
Regelmäßig: Papiertonne rausstellen, zuletzt genannt, Mittwoch, 03.02.2027
Schritt: Kostüm für KIND_1 besorgen (Fasching in der Kita), offen, übernommen von dir, Mittwoch, 03.02.2027
Erinnerung: Elternbeitrag überweisen, Donnerstag, 04.02.2027
Erinnerung: Handschuhe für KIND_2 kaufen, Donnerstag, 04.02.2027
Schritt: Kuchen für das Buffet backen (Fasching in der Kita), offen, von niemandem übernommen, Donnerstag, 04.02.2027
Schritt: Reisepass beantragen (Urlaub am Meer), wartet, von niemandem übernommen, Donnerstag, 25.02.2027
Schritt: Geschenk für Oma kaufen (Besuch bei Oma), offen, Montag, 22.03.2027
Schritt: UNBEKANNT_1 planen (Ausflug an den See), offen, von niemandem übernommen, Donnerstag, 08.04.2027
Schritt: Tischdecke waschen, offen, von niemandem übernommen, Montag, 03.05.2027
"""
HIS = """
Schritt: Kostüm für KIND_1 besorgen (Fasching in der Kita), offen, übernommen von ELTERNTEIL_1, Mittwoch, 03.02.2027
Schritt: Turnhalle anfragen (Kindergeburtstag KIND_1), offen, übernommen von dir
"""


def test_what_claude_reads_of_the_household_of_the_release() -> None:
    """Line by line: nothing private, about health or with an age, and no day that is hidden, not even the second day of
    a birthday. The release is bound to this."""
    with assign_probe.household() as made:
        sent = []
        for member in (made.writer, made.other):
            _, (names, _), some, hidden = chat_match.for_claude(made.conn, member, made.now)
            body = brain.match_bytes(assign_probe.MESSAGE, some, hidden, names, assign_probe.NOW.date())
            sent.append(list(json.loads(json.loads(body)["messages"][0]["content"])["Texte"].values()))
    assert sent[0] == ["das UNBEKANNT_1 für KIND_1 sitzt und Katzenfutter ist da", *HERS.strip().splitlines()]
    assert set(HIS.strip().splitlines()) <= {*sent[1]} and not any("Elternbeitrag" in one for one in sent[1])


def test_the_hash_of_the_release_follows_the_rules_of_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    before = assign_probe.request_hash()
    assert assign_probe.request_hash() == before
    real = chat_match._listed
    for where, name, other in (
        (chat_match, "_listed", lambda *a: [(one, replace(told, health=False)) for one, told in real(*a)]),
        (chat_match, "_listed", lambda *a: [(one, replace(told, private=False)) for one, told in real(*a)]),
        (chat_match, "_tells_an_age", lambda text: False),
        (chat_match, "_who_has", lambda desk, step: ""),
        (chat_match, "_hidden", lambda *a: ()),
        (chat_match.thinking, "birthday_days", lambda *a: []),
        (chat_match.thinking, "is_about_a_present", lambda read: False),
        (brain, "MOST_LISTED", 5),
        (brain, "mended", lambda sent: sent),
    ):
        with monkeypatch.context() as m:
            m.setattr(where, name, other)
            assert assign_probe.request_hash() != before, name


def test_the_reminders_of_the_other_parent_are_not_in_it(home: Any) -> None:
    assert any("Elternbeitrag" in one for one in listed(home()))
    assert not any("TÜV" in one or "Auto" in one for one in listed(home()))
    his = listed(home(), JONAS)
    assert any(one.startswith("Erinnerung: ") for one in his) and not any("Elternbeitrag" in one for one in his)


def test_nothing_private_is_in_it_not_even_for_its_owner(home: Any) -> None:
    for private in (True, False):
        h = home()
        h.plan("Ausflug an den See", day(4, 2), Step("Picknick planen", day(3, 2), False, "open"), private=private)
        assert any("Picknick" in one for one in listed(h)) is not private


def test_health_is_missing_and_the_rest_goes(home: Any) -> None:
    h = home()
    before = listed(home())
    h.alarm(9, ANNA, "Impfung für Mika absprechen", ts(day(2, 6), 9))
    h.plan("Ausflug an die See", day(4, 2), Step("Koffer packen", day(3, 2), False, "open"), health=True)
    assert listed(h) == before
    h.alarm(10, ANNA, "Koffer packen", ts(day(2, 6), 9))
    assert len(listed(h)) == len(before) + 1


def test_who_has_a_step_is_told_but_not_for_a_present(home: Any) -> None:
    for text, is_told in (("Geschenk für Oma kaufen", False), ("Karten für die Bahn kaufen", True)):
        h = home()
        h.plan("Besuch am See", day(4, 2), Step(text, day(3, 2), False, "member", JONAS))
        [line] = [one for one in listed(h) if text.split()[-1] in one and "Besuch" in one]
        assert ("übernommen" in line) is is_told, line
        assert "Jonas" not in line


def test_amounts_reasons_and_ages_stay_here(home: Any) -> None:
    h = home()
    h.say("bei der Turnhalle warte ich auf Frau Sommer")
    h.say("ja")
    h.alarm(9, ANNA, "Kerzen kaufen, Mika wird sechs", ts(day(2, 6), 9))
    sent = "\n".join(listed(h))
    assert "Vorrat: Katzenfutter" in sent and "Sommer" not in sent and "PERSON" not in sent
    for word in ("2000", "100", "sechs", "Kerzen"):
        assert word not in sent, word


def test_a_reminder_that_is_left_out_moves_no_number(home: Any) -> None:
    """The places of the list and the things of moss are counted apart: one left out may not shift the others."""
    for text in ("Kerzen kaufen, Mika wird sechs", "Kerzen kaufen"):
        h = home()
        h.alarm(0, ANNA, text, ts(day(2, 3), 9))
        t = talk(h, FED, "aufgefüllt", "Vorrat: Katzenfutter")
        assert "Katzenfutter" in t.say(FOOD)
        assert t.heard("ja")[1] == ["stock: 2-02-02"]


def test_an_age_stands_neither_in_a_text_nor_in_a_title(home: Any) -> None:
    in_a_word = "Mikas sechster Geburtstag"  # with a number the filter would keep it out as well
    ages = ("Oma wird siebzig", "Feier für 6 Jahre", "Mika ist sechs geworden", "Mikas 6. Geburtstag", in_a_word)
    ages += ("Kurs für 5-jährige", "Mika ist jetzt fünf", "Zum 6. von Mika singen")
    for text in (*ages, "Oma wird abgeholt", "6 Kisten holen", "Es sind 5 Kisten"):
        h = home()
        h.alarm(9, ANNA, text, ts(day(2, 11), 9))
        h.plan(text, day(2, 12), Step("Girlande aufhängen", day(2, 11), False, "open"))
        sent, last = listed(h), text.split()[-1]
        assert sum("Girlande" in one for one in sent) == 1
        assert sum(last in one for one in sent) == (0 if text in ages else 2), sent


def test_the_day_of_a_birthday_is_told_by_nothing_else_on_that_day(home: Any) -> None:
    """The same rule as for the runs that think: in the calendar, a plan, a step or a reminder."""
    on = day(3, 20)
    for text, is_shown in (("Ida wird sieben", False), ("Ida wird abgeholt", True)):
        for place in ("calendar", "plan", "step", "reminder"):
            h = home()
            h.alarm(9, ANNA, "Blumen holen", ts(on, 9))
            h.plan("Ausflug", on, Step("Picknick planen", on, False, "open"))
            if place == "calendar":
                store.allow_calendar(h.conn, 1, "calendar-1", None)
                h.conn.execute("INSERT INTO appointment (calendar_id, day, title) VALUES (1, ?, ?)", (str(on), text))
            elif place == "plan":
                h.plan(text, on, Step("Tisch decken", day(3, 10), False, "open"))
            elif place == "step":
                h.plan("Besuch", day(3, 27), Step(text, on, False, "open"))
            else:
                h.alarm(10, ANNA, text, ts(on, 10))
            lines = [one for one in listed(h) if "Blumen" in one or "Picknick" in one]
            assert [one.endswith("Samstag, 20.03.2027") for one in lines] == [is_shown] * 2, (place, lines)
            assert is_shown or not any("Samstag" in one for one in lines)


def test_the_day_of_a_birthday_that_comes_again_is_hidden_yesterday_too(home: Any) -> None:
    for text, is_shown in (("Geburtstag von Oma Hilde", False), ("Papier rausstellen", True)):
        for on in (day(2, 1), day(2, 2), day(3, 1)):
            h = home()
            h.put(Rhythm(text, day(2, on.day), 1, "week", 1, time(19)))  # a date of next year would hide it as well
            h.plan("Ausflug", day(4, 9), Step("Tisch decken", on, False, "open"))
            lines = [one for one in listed(h) if "Tisch" in one]
            assert [f"{on:%d.%m.%Y}" in one for one in lines] == [is_shown], (text, on, lines)


def with_birthday(h: Home, on: date, due: date) -> Home:
    h.plan("Geburtstag Mika", on, Step("Girlande aufhängen", due, False, "open"))
    return h


def test_a_hidden_day_is_not_told_by_weekday_distance_or_place(home: Any) -> None:
    """The whole request is the same, whatever the hidden day is. A plan with a day of its own shows it."""
    sent = [listed(with_birthday(home(), day(3, n), day(3, n - 1))) for n in (14, 20, 27)]
    assert sent[0] == sent[1] == sent[2]
    [line] = [one for one in sent[0] if "Girlande" in one]
    assert not any(c.isdigit() for c in line.replace("KIND_1", "")) and "tag," not in line
    other = home()
    other.plan("Sommerfest", day(4, 10), Step("Girlande aufhängen", day(4, 9), False, "open"))
    [line] = [one for one in listed(other) if "Girlande" in one]
    assert line.endswith("Freitag, 09.04.2027")


def test_a_word_for_a_day_in_a_step_with_a_hidden_day_keeps_it_out(home: Any) -> None:
    telling = ("Samstag", "Am vierzehnten", "Am Vortag", "Für Sa", "Zum Sommeranfang")
    harmless = ("Bunte", "Zum Geburtstag", "Zum Ehrentag")  # the word for the feast tells no day
    for one in (*telling, *harmless):
        text, is_there = f"{one} Girlande aufhängen", one in harmless
        h = home()
        h.plan("Geburtstag Mika", day(3, 14), Step(text, day(3, 13), False, "open"))
        assert any("Girlande" in one for one in listed(h)) is is_there


def test_a_reminder_about_a_birthday_shows_no_day(home: Any) -> None:
    for text, is_shown in (("Kuchen zum Geburtstag von Oma holen", False), ("Kuchen zum Sommerfest holen", True)):
        h = home()
        h.alarm(9, ANNA, text, ts(day(2, 11), 9))
        [line] = [one for one in listed(h) if "Kuchen zum" in one]
        assert ("11.02." in line) is is_shown and ("Donnerstag" in line) is is_shown, line


def test_what_was_hidden_when_a_plan_was_made_stays_hidden(home: Any) -> None:
    for is_marked in (True, False):
        h = home()
        number = h.plan("Ausflug", day(4, 9), Step("Picknick im Garten planen", day(4, 8), False, "open"))
        if is_marked:
            h.conn.execute(
                "INSERT INTO hidden_value (entry_id, kind, value) VALUES (?, 'UNBEKANNT', 'Picknick')", (number,)
            )
        sent = listed(h, text="das Picknick sitzt schon")
        assert any("Picknick" in one for one in sent) is not is_marked
        t = Talk(h, FED, parts(("unklar", None, [], "sitzt schon", None, None)))
        t.say("das Picknick sitzt schon")
        assert ("Picknick" in t.texts[0]) is not is_marked  # nor in the message


BORN = person("Mika", "Kind", born=date(2021, 3, 14))
SHOWN_DAY, BIRTHDAY = day(3, 10), day(3, 14)


def step(text: str, on: date, title: str, plan_on: date, **more: Any) -> brain.Listed:
    return brain.Listed("step", text, on, title, (plan_on, plan_on), "offen", **more)


def test_a_hidden_day_of_a_step_or_its_plan_takes_everything_about_it_along() -> None:
    """The day is the birthday of a child, and no title says so."""
    shown, named = "Mittwoch, 10.03.2027", "zuletzt genannt um 07:00 Uhr"
    for on, title, plan_on, wanted in (
        (SHOWN_DAY, "Fest", day(3, 13), f"(Fest), offen, {named}, {shown}"),
        (SHOWN_DAY, "Fest", BIRTHDAY, "(Fest), offen"),
        (BIRTHDAY, "Fest", day(3, 20), "(Fest), offen"),
        (SHOWN_DAY, "Fest am Samstag", day(3, 13), f"(Fest am Samstag), offen, {named}, {shown}"),
        (SHOWN_DAY, "Fest am Samstag", BIRTHDAY, "offen"),
    ):
        [line] = listing(step("Kuchen holen", on, title, plan_on, named=named), names=(BORN,))
        assert line.removeprefix("Schritt: Kuchen holen").lstrip(", ") == wanted


def test_the_place_in_the_list_tells_nothing_of_a_hidden_day() -> None:
    for title, is_same in (("Geburtstag Mika", True), ("Fest", False)):
        one, two = (step(text, SHOWN_DAY, title, day(3, 13)) for text in ("Kuchen holen", "Ballons holen"))
        later = replace(two, day=day(3, 12))
        assert (listing(one, two, names=(BORN,)) == listing(one, later, names=(BORN,))) is is_same
        assert listing(one, two, names=(BORN,)) == listing(two, one, names=(BORN,))


def test_what_moss_has_named_last_is_marked(home: Any) -> None:
    lines = listed(home())
    assert [one[:20] for one in lines if "zuletzt genannt um 17:00 Uhr" in one] == ["Erinnerung: Schuhe f"]
    assert not any("zuletzt" in one for one in lines if "Elternbeitrag" in one or "Kuchen" in one)
    h = home()
    h.conn.execute("DELETE FROM receipt")
    h.conn.execute("DELETE FROM reminder WHERE id = 1")
    assert not any("Uhr" in one for one in listed(h))


def test_the_time_of_a_text_is_told_only_on_its_day(home: Any) -> None:
    for minutes, is_told in ((5, True), (20, False)):
        h = home()
        h.now = h.now.replace(hour=23, minute=45)
        h.last("reminder", 1)
        h.now += timedelta(minutes=minutes)
        [line] = [one for one in listed(h) if "Schuhe" in one]
        assert "zuletzt genannt" in line and ("Uhr" in line) is is_told, line


def test_the_list_ends_after_thirty(home: Any) -> None:
    h = home()
    few = len(listed(home()))
    for n in range(40):
        h.alarm(100 + n, ANNA, "Kiste packen", ts(day(2, 6) + timedelta(days=n), 9))
    assert few < brain.MOST_LISTED == len(listed(h))
    assert any("Kostüm" in one for one in listed(h))  # the nearest are kept


# ---- the slip of the pen -----------------------------------------------------------------------------------------


KIND_OF = brain._LABELS


def _piece(text: str) -> privacy.Piece:
    return privacy.Piece(text=text, private=False, health=False, creator=0)


def request(message: str, *things: str, names: tuple[Name, ...] = ()) -> Filtered:
    made = brain._with_list(message, [brain.Listed("stock", one) for one in things], (), names, (), EVENING.date())
    assert made is not None
    return made[0]


LISTED = (person("Lena", "Kind"), person("Ben", "Kind"))
SLIPS: dict[str, tuple[str, str, str]] = {
    "one letter missing": ("Katzenfuter ist da", "Katzenfutter", "Katzenfutter ist da"),
    "one letter wrong": ("Papiertomne ist raus", "Papiertonne", "Papiertonne ist raus"),
    "one letter too much": ("Laternne ist fertig", "Laterne", "Laterne ist fertig"),
}
# message, entry, and the words that may not be seen
NO_SLIPS: dict[str, tuple[str, str, str]] = {
    "a surname": ("Torsten Winter kommt", "Torten", "Torsten Winter"),
    "a first name alone": ("Karsten ist fertig", "Kasten", "Karsten"),
    "a word with a name of the family in it": ("Bennzin ist da", "Benzin", "Bennzin"),
    "behind a salutation": ("Frau Laternne kommt", "Laterne", "Laternne"),
    "behind a salutation with von": ("Frau von Laternne kommt", "Laterne", "Laternne"),
    "behind a name": ("Lena Laternne kommt", "Laterne", "Laternne"),
    "before a name": ("Laternne Lena kommt", "Laterne", "Laternne"),
    "beside another unknown word": ("Laternne Quaxofix kommt", "Laterne", "Laternne Quaxofix"),
    "glued to a sign": ("Laternne-7 ist fertig", "Laterne", "Laternne"),
    "twice in the message": ("Laternne ist fertig und Laternne ist da", "Laterne", "Laternne"),
    "two letters": ("Laterxxe ist fertig", "Laterne", "Laterxxe"),
    "a short word": ("Topg ist da", "Topf", "Topg"),
    "two words with a slip": ("Laternne ist fertig und Kastem ist da", "Laterne Kasten", "Laternne Kastem"),
    "two that fit": ("Laternem ist fertig", "Laterne und Laternen", "Laternem"),
}


def test_a_slip_is_mended_for_claude_and_the_typed_word_is_kept() -> None:
    for typed, entry, wanted in SLIPS.values():
        sent = request(typed, entry, names=LISTED)
        assert sent.texts[0] == wanted
        assert privacy.as_typed(sent, 0, 0, len(entry)) == typed.split()[0]
        assert isinstance(claude.request_bytes("zuordnen", sent, EVENING.date()), bytes)


def test_what_may_be_a_name_is_never_mended() -> None:
    for name, (typed, entry, hidden) in NO_SLIPS.items():
        sent = request(typed, entry, names=LISTED)
        assert entry in sent.texts[1] and "UNBEKANNT_1" in sent.texts[0], (name, sent.texts)
        assert not {*hidden.split(), *entry.split()} & {*sent.texts[0].split()}, (name, sent.texts)


def test_a_word_that_is_unknown_in_the_list_too_stays_one_placeholder() -> None:
    sent = request("Laternne ist fertig", "Laterne", "Laternne")
    assert sent.texts[0] == "UNBEKANNT_1 ist fertig" and "Vorrat: UNBEKANNT_1" in sent.texts


def test_only_the_run_with_the_list_mends(home: Any) -> None:
    t = talk(home(), Reading("unklar", None, None), "erledigt", "Papiertonne")
    t.say("Papiertomne steht")
    first = json.loads(json.loads(t.claude.calls[0].body)["messages"][0]["content"])["Texte"]["1"]
    assert (first, t.texts[0]) == ("UNBEKANNT_1 steht", "Papiertonne steht")
    source = Path(privacy.__file__).parent
    users = {p.name for p in source.rglob("*.py") if "mended(" in p.read_text(encoding="utf-8")}
    assert users == {"privacy.py", "brain.py"}


def test_after_a_mended_word_the_others_are_numbered_without_a_gap() -> None:
    sent = request("Laternne ist fertig und Quaxofix ist da", "Laterne")
    assert sent.texts[0] == "Laterne ist fertig und UNBEKANNT_1 ist da"
    assert privacy.as_typed(sent, 0, 23, 34) == "Quaxofix"
    assert privacy.restore(sent, [("UNBEKANNT_1", 100)]) == ("Quaxofix",)


def test_the_parent_reads_what_was_typed(home: Any) -> None:
    t = talk(home(), Reading("erledigt", None, None), "erledigt", "Kostüm")
    text = "das Kostühm hängt im Schrank"
    said, changed = t.heard(text)
    assert changed == [] and "Kostühm" not in t.texts[0] and "Kostüm für Mika besorgen" in said


# ---- filter and door judge the same words alike ------------------------------------------------------------------

ALIKE: tuple[tuple[Name, str, bool], ...] = (
    (thing("Tier", "Laterne"), "Laternenbasteln", False),
    (thing("Tier", "Korb"), "Picknickkorb", False),
    (person("Ben", "Kind"), "Grillabend", True),
    (person("Ben", "Kind"), "Laternenbasteln", True),
)


def test_filter_and_door_judge_a_word_with_a_name_in_it_alike() -> None:
    for name, word, is_readable in ALIKE:
        day_ = EVENING.date()
        sent = request("das ist fertig", word, "Kerzen", names=(name,))
        assert any(word in text for text in sent.texts) is is_readable
        # the same text filtered without the name: the door has to stop it
        free = request("das ist fertig", word, "Kerzen")
        body = claude.request_bytes("zuordnen", free, day_)
        assert claude._is_safe(body, "zuordnen", (name,), (), day_) is is_readable
        shouted = request("das ist fertig", word.upper(), "Kerzen")
        body = claude.request_bytes("zuordnen", shouted, day_)
        assert any(word.upper() in text for text in shouted.texts)
        assert claude._is_safe(body, "zuordnen", (name,), (), day_) is is_readable
        sure = privacy.outgoing(  # a word the family has called ordinary passes both
            "verstehen", [_piece(word)], names=(), plain_words=(word,), asked_by=None, today=day_, birthday=None
        )
        assert isinstance(sure, Filtered) and sure.texts == (word,)


# ---- the instruction ---------------------------------------------------------------------------------------------


def test_the_instruction_the_schema_and_the_code_name_the_same() -> None:
    row = zuordnen.SCHEMA["properties"]["teile"]["items"]["properties"]  # type: ignore[index]
    assert set(row["art"]["enum"]) == set(brain.ARTS) == set(re.findall(r"^- ([^:\n]+): ", zuordnen.SYSTEM, re.M))
    assert row["wer"] == {"anyOf": [{"type": "string", "enum": [*brain.WHO]}, {"type": "null"}]}
    assert len(brain.ARTS) == 15


def test_the_instruction_names_the_things_a_word_does_not_fit() -> None:
    labels = {"Schritt": "step", "Erinnerung": "alarm", "Vorrat": "stock", "Regelmäßig": "rhythm"}
    [sentence] = re.findall(r"^Einige gibt es nicht bei jeder Sache: (.+)\.$", zuordnen.SYSTEM, re.M)
    told = {
        art.strip(): {kind for label, kind in labels.items() if label in things}
        for art, things in re.findall(r"([\w ]+?) nur bei (.+?)(?=, [\w ]+ nur bei |$)", sentence)
    }
    assert told == {art: set(kinds) for art, kinds in brain.ARTS.items() if kinds and len(kinds) < 4}


def test_every_example_is_an_answer_the_code_can_use() -> None:
    system = zuordnen.SYSTEM
    kinds = [kind for n in re.findall(r"^[2-9] ist (\w+): ", system, re.M) for kind in KIND_OF if KIND_OF[kind] == n]
    pairs = re.findall(r"^Nachricht: (.+)\nAntwort: (.+)$", system, re.M)
    assert len(kinds) == 5 and len(pairs) == system.count("Nachricht: ") == 6
    names = (person("Lena", "Kind"), person("Anna", "Elternteil"), person("Jonas", "Elternteil"), thing("Tier", "Mia"))
    back = {"KIND_1": "Lena", "TIER_1": "Mia", "ELTERNTEIL_2": "Jonas"}
    for message, answer in pairs:
        typed = re.sub("|".join(back), lambda m: back[m[0]], message)
        sent = brain._filter([brain._message(typed)], names, (), EVENING.date())
        assert isinstance(sent, Filtered)
        answer = answer.replace("ELTERNTEIL_2", "ELTERNTEIL_1")
        assert brain.read_parts(answer, sent, kinds) is not None, message
        assert brain.read_parts(answer.replace('"stelle": "', '"stelle": "x'), sent, kinds) is None


def test_the_instruction_holds_ordinary_words_and_placeholders_only() -> None:
    from test_prompts import MEASURED, PLACEHOLDER, TECHNICAL

    text = PLACEHOLDER.sub(" ", zuordnen.SYSTEM)
    odd = {w for w in re.findall(r"[^\W\d_]+", text) if not words.is_known(w, True)} - TECHNICAL
    assert odd <= {"art", "ziel", "auswahl", "stelle", "zeit", "wer", "teile"} | {"Texte"}, odd
    measured = {json.loads(line).get("text", "").casefold() for line in MEASURED.read_text().splitlines()}
    shown = re.findall(r"^Nachricht: (.+)$", zuordnen.SYSTEM, re.M)
    assert len(measured) > 100 and not {one.casefold() for one in shown} & measured


# ---- after Claude has answered, nobody guesses ----------------------------------------------------------------------

UNCLEAR = Reading("unklar", None, None)
NUMBER = re.compile(r"\b\d+\b")


def quoted(*arts: str) -> Any:
    """Claude takes each sentence of the message for one of `arts`, in the words it was sent."""
    return lambda text: parts(
        *[(art, None, [], one, None, None) for art, one in zip(arts, text.split(". "), strict=False)]
    )


def hears(h: Any, text: str, *arts: str, first: Reading = UNCLEAR, who: int = ANNA) -> str:
    said, changed = Talk(h, first, quoted(*arts)).heard(text, who)
    assert changed == [], text
    return str(said)


def proposed(h: Any, who: int = ANNA) -> list[memory.Entry]:
    return list(memory.entries(h.conn, who, "plan", "proposed"))


def test_something_done_that_moss_does_not_know_gets_an_honest_answer(home: Any) -> None:
    question = chat_over.FOR_BOTH_TEXT.format(what="deinen Satz", name="Jonas")
    for text in ("Wolle ist bestellt", "die Reifen sind gewechselt", "Geschenk für Ben hab ich bestellt"):
        for art in ("neu", "unklar"):
            for first in (FED, UNCLEAR):
                assert hears(home(), text, art, first=first) == question, text
    # an outage leaves the search by the words
    assert "erledigt" in Talk(home(), FED, Failed("net")).say("Wolle ist bestellt")
    for text in ("ist die Wolle bestellt?", "Wolle ist noch nicht bestellt"):
        assert chat_match.NOTHING_TEXT not in hears(home(), text, "neu", first=FED), text
    said = Talk(home(), FED, quoted("neu", "neu")).say("Wolle ist bestellt. der Wasserhahn im Bad tropft")
    assert said.startswith(chat_over.FOR_BOTH_TEXT.format(what="„Wolle ist bestellt“", name="Jonas")), said
    assert said.endswith("noch einmal allein: „der Wasserhahn im Bad tropft“")
    h = home()  # nothing is open, so no number is made up
    h.conn.execute("UPDATE entry SET status = 'done', finished_at = 1 WHERE kind = 'plan'")
    assert Talk(h, FED, Failed("net")).say("Wolle ist bestellt") == chat_match.NOTHING_TEXT


def test_only_an_own_thought_is_asked_about_and_goes_after_a_yes(home: Any) -> None:
    text = "Stifte sind gekauft"
    for writer, is_asked in ((ANNA, True), (JONAS, False)):
        h = home()
        Talk(h).say("Kopf leeren: Mika braucht neue Stifte", writer)
        Talk(h).say("ja", writer)
        t = Talk(h, FED, quoted("neu"))
        said = t.say(text)
        assert ("dein Gedanke" in said) is is_asked and ("für euch beide" in said) is not is_asked
        assert not any("neue Stifte" in sent for sent in t.texts)  # Claude never sees a thought
        assert len(keep.thoughts(h.conn, writer)) == 1
        Talk(h, UNCLEAR, quoted("neu")).say("ja")
        assert len([one for one in keep.thoughts(h.conn, writer) if one.is_own]) == (0 if is_asked else 1)
    for thought, text, is_asked in (
        ("Sofa verkaufen", "Sofa ist geliefert", False),
        ("Milch und Brot", "Milch ist gekauft", False),
        ("Regal aufbauen", "Regal ist aufgebaut", True),
    ):
        h = home()
        Talk(h).say(f"Kopf leeren: {thought}")
        Talk(h).say("ja")
        said = Talk(h, FED, quoted("neu")).say(text)
        assert (chat_match.GONE_TEXT in said) is is_asked and f"„{thought}“" in said, thought


def test_a_time_and_a_person_of_its_own_are_not_the_step_named_last(home: Any) -> None:
    take = Reading("übergeben", None, None)
    for text, when, is_step in (
        ("ok ich nehm Ben ab halb 11", "ab halb 11", False),
        ("ich übernehm den Elternabend um 19 Uhr", "um 19 Uhr", False),
        ("ok, mach ich um 5", "um 5", True),
        ("ich kümmere mich morgen um 9 drum", "morgen um 9", True),
    ):
        t = talk(home(), take, "übernehmen", "Turnhalle", {"when": when, "who": "ich"})
        said, changed = t.heard(text)
        assert ("Turnhalle anfragen" in said) is is_step and changed == [], text


def test_the_right_step_is_among_the_choices_and_an_amount_never_searches(home: Any) -> None:
    list_ = "Entscheiden, ob ihr einen Flohmarkttisch wollt, und euch dann in die Liste der Kita eintragen"
    sort = "Falls ihr einen Tisch habt: mit den Kindern aussortieren, was verkauft werden darf"
    for text in ("tisch hab ich eingetragen", "den Tisch haben wir eingetragen"):
        h = home()
        steps = [Step(one, day(3, n), False, "open") for n, one in enumerate((list_, sort), 5)]
        h.plan("Flohmarkt", day(3, 13), *steps)
        said = hears(h, text)
        assert list_ in said and sort in said and said.endswith("beide oder keins."), text
        assert Talk(h).heard("keins")[1] == []

    def packing() -> Any:
        h = home()
        h.plan("Ausflug", day(3, 13), Step("Sportzeug, Brotdosen und Wäsche einpacken", day(3, 12), False, "open"))
        return h

    for text in ("Katzenfutter ist angekommen, 48 dosen", "Katzenfutter ist da, 3 kg"):
        said = hears(packing(), text)
        assert "Katzenfutter" in said and "Brotdosen" not in said and "noch einmal allein" not in said, text
    assert "Brotdosen" in hears(packing(), "Brotdosen sind eingepackt")


def test_the_number_of_a_step_leads_to_its_plan_but_not_for_a_private_one(home: Any) -> None:
    h = home()
    step = h.step("Kostüm für Mika besorgen")
    [plan] = [one.id for one in memory.entries(h.conn, ANNA, "plan", "active") if one.content.title.startswith("Fasch")]
    assert f"vorbereiten {plan}: " in Talk(h).say(f"vorbereiten {step}")
    for command in ("zeig {}", "antwort {}: ja", "notiz {}: Hut", "dazu {}: Hut kaufen"):
        assert f"hat die Nummer {plan}." in Talk(h).say(command.format(step)), command
    secret = Plan("Feier", "occasion", "x", day(3, 9), None, True, "person", (Step("Torte", day(3, 1), False, "open"),))
    number = memory.propose(h.conn, secret, created_by=ANNA, private=True, health=False, now=int(h.now.timestamp()))
    [one] = memory.entry(h.conn, ANNA, number).content.steps
    for command in ("zeig {}", "vorbereiten {}", "antwort {}: ja"):
        hidden, missing = (Talk(h).say(command.format(n), JONAS) for n in (one.id, 999))
        assert NUMBER.sub("", hidden) == NUMBER.sub("", missing) and "Feier" not in hidden, command


def test_a_bare_time_after_the_question_is_never_misunderstood(home: Any) -> None:
    remind = Reading("erinnerung", None, None)
    for text, known in (("morgen um 9", "Richtig?"), ("9", "Richtig?"), ("gegen 9", "Richtig?")):
        for asked, wanted in (("erinner mich an Restmüll", known), ("nicht vergessen Restmüll", "Woran")):
            h = home()
            assert "Wann" in Talk(h, remind).say(asked)
            assert wanted in Talk(h, UNCLEAR).say(text), (asked, text)
    for text in ("freitag", "abends"):
        h = home()
        Talk(h, remind).say("erinner mich an Restmüll")
        assert "Um wie viel Uhr?" in Talk(h, UNCLEAR).say(text), text
        assert "„Restmüll“" in (said := Talk(h, UNCLEAR).say("9")) and (text != "freitag" or "05.02." in said)
    for answers, at in (
        (("abends", "7"), "Mi, 03.02.2027 um 19:00"),
        (("freitag abend", "um 7"), "Fr, 05.02.2027 um 19:00"),
        (("abends", "freitag", "7 uhr"), "Fr, 05.02.2027 um 19:00"),
        (("nachmittags", "3"), "Mi, 03.02.2027 um 15:00"),
        (("morgens", "7"), "Mi, 03.02.2027 um 07:00"),
    ):
        h = home()
        Talk(h, remind).say("erinner mich an Restmüll")
        assert at in [Talk(h, UNCLEAR).say(answer) for answer in answers][-1], answers
    assert UNKNOWN in Talk(home(), UNCLEAR).say("9")  # nobody has asked


def test_hab_ich_is_the_one_reminder_that_was_the_last_message(home: Any) -> None:
    for text in ("hab ich", "haben wir", "ja, hab ich"):
        h = home()
        h.last("reminder", 1)
        said, changed = Talk(h).heard(text)
        assert "Erledigt: „Schuhe für Mika kaufen“" in said and len(changed) == 1, text
        assert "wieder offen" in Talk(h).say("zurück")
    for text in ("hab ich?", "hab ich vergessen"):
        h = home()
        h.last("reminder", 1)
        assert UNKNOWN in hears(h, text, "unklar"), text
    for late in (0, 3600):  # two came at once, also if moss was off when they were due
        h = home()
        at = int(h.now.timestamp())
        scheduler.tick(h.conn, at - 600, "cli", None, lambda _: None)  # the nudge for the shoes
        h.alarm(21, ANNA, "Wäsche", at - 60 - late)
        h.alarm(22, ANNA, "Müll", at - 60)
        scheduler.tick(h.conn, at, "cli", None, lambda _: None)
        said, changed = Talk(h, UNCLEAR, quoted("unklar")).heard("hab ich")
        assert "„Wäsche“" in said and "„Müll“" in said and "Schuhe" not in said and not changed, late
    h = home()  # due at the same time, but the first one came a round earlier
    at = int(h.now.timestamp())
    for number, text in ((21, "Wäsche"), (22, "Müll")):
        h.alarm(number, ANNA, text, at - 60)
        scheduler.tick(h.conn, at - 30 + number, "cli", None, lambda _: None)
    assert "Erledigt: „Müll“" in Talk(h).say("hab ich")


def test_hab_ich_is_never_about_what_the_last_message_has_not_named(home: Any) -> None:
    """Claude would name the cake: it is asked about nothing here, so no tired yes can tick it."""
    for kind in ("info", "changed"):
        h = home()
        h.last(kind)
        talk = Talk(h, UNCLEAR, quoted("erledigt"))
        assert talk.say("hab ich") == chat_match.NOT_SURE_TEXT, kind
    for kind, is_named in (("daily", True), ("followup", True), ("info", False)):
        h = home()
        h.plan("Turnfest", day(2, 9), Step("Halle schmücken", day(2, 2), False, "member", ANNA))
        h.last(kind)
        said = hears(h, "hab ich", "erledigt")
        assert ("„Halle schmücken“" in said) is is_named and "Kuchen" not in said, kind
        assert h.changed_by(lambda h=h: h.say("ja"))[1][:1] == (["Halle: done"] if is_named else []), kind


def test_two_times_in_one_sentence_are_no_single_reminder(home: Any) -> None:
    remind = Reading("erinnerung", None, None)
    for text, lines in (
        ("erinner mich um 21 uhr an die Schwimmsachen und um 21:15 Ben abholen", ("21:00", "21:15")),
        ("erinnere mich morgen um 9 an den Müll und um 10 an die Post", ("09:00", "10:00")),
    ):
        h = home()
        first, *each = Talk(h, remind).say(text).split("\n")
        assert first.startswith("Das sind zwei") and len(each) == 2, text
        for line, at in zip(each, lines, strict=True):
            assert f"{at} Uhr" in line and "Richtig?" in Talk(home()).say(line)
        assert Talk(h, UNCLEAR, quoted("unklar")).heard("ja")[1] == []  # there is nothing to say yes to
    for text in ("an den Termin um 17 Uhr", "an Müll und Post", "an den See und um die Ecke zu Oma"):
        assert "Richtig?" in Talk(home(), remind).say(f"erinner mich morgen um 9 {text}"), text


def test_no_question_about_a_word_below_a_request_to_write_it_again(home: Any, monkeypatch: Any) -> None:
    shift, text = Reading("verschieben", None, None), "heute wars echt anstrengend"
    said = Talk(home(), shift, quoted("unklar")).say(text)
    assert said == chat_match.NOT_SURE_TEXT
    for answer, is_asked in (("Gut.", True), (chat_match.ONCE_MORE_TEXT.format(pieces="„heute“"), False)):
        monkeypatch.setattr(chat_match, "handle", lambda *_, answer=answer: answer)
        assert ("Eine Frage noch" in Talk(home(), shift).say(text)) is is_asked


# ---- a need, and an answer of the other parent ----------------------------------------------------------------------


def test_a_need_becomes_a_small_plan_or_a_reminder(home: Any) -> None:
    week, friday, saturday = day(2, 9), day(2, 5), day(2, 6)
    for text, step, due in (
        ("Mika braucht bis Freitag neue Hausschuhe", "Mika braucht neue Hausschuhe", friday),
        ("Ben braucht für Samstag eine Mütze", "Ben braucht eine Mütze", saturday),
        ("Ben braucht nächste Woche eine Matschhose", "Ben braucht nächste Woche eine Matschhose", None),
        ("Schwimmen war gut. Mika braucht ne neue Schwimmbrille", "Mika braucht ne neue Schwimmbrille", None),
        ("ich muss noch ein Heft für Mika besorgen", "ich muss noch ein Heft für Mika besorgen", None),
        ("Ben hat keine Windeln mehr", "Ben hat keine Windeln mehr", None),
        ("Mikas Jacke ist zu klein", "Mikas Jacke ist zu klein", None),
        ("der Drucker ist kaputt", "der Drucker ist kaputt", None),
    ):
        h = home()
        said = Talk(h, UNCLEAR, quoted(*(("nichts", "neu") if ". " in text else ("neu",)))).say(text)
        [entry] = proposed(h)
        [one] = entry.content.steps
        assert (one.text, one.due_on, one.due_fixed) == (step, due or week, due is not None), text
        assert f"ja {entry.id}" in said and (chat_plans.UNREAD_DAY_TEXT in said) is ("nächste" in text), text
    h = home()
    assert "Richtig?" in Talk(h, UNCLEAR, quoted("neu")).say("Mika braucht morgen um 8 Turnschuhe") and not proposed(h)
    for beside in ("der Wasserhahn im Bad tropft", "Ben hat keine Windeln mehr", "wann ist der Elternabend?"):
        for arts in (("neu", "neu"), ("neu", "unklar")):
            said = Talk(home(), UNCLEAR, quoted(*arts)).say(f"Mika braucht neue Stifte. {beside}")
            assert "Einplanen" in said and said.endswith(f"noch einmal allein: „{beside}“"), beside

    def halves(text: str) -> str:  # one sentence, and Claude is sure of the first half only
        first, second = text.split(" und ")
        return str(parts(("neu", None, [], first, None, None), ("unklar", None, [], second, None, None)))

    said = Talk(home(), UNCLEAR, halves).say("Mika braucht neue Stifte und Ben hat keine Windeln mehr")
    assert said.endswith("noch einmal allein: „Ben hat keine Windeln mehr“")
    for text in (
        *("wir brauchen keine Milch", "ich brauche Urlaub", "brauchen wir noch Brot?", "Ben hat Windeln gebraucht"),
        *("Mika braucht neue Tropfen vom Arzt", "vielleicht braucht Ben Schuhe", "Ben braucht Mittagsschlaf"),
        *("das Paket braucht drei Tage", "der Kuchen braucht noch eine Stunde im Ofen", "die Kinder sind alle"),
        *("wir müssen los, der Bus kommt", "wir müssen über das Geld reden", "ich muss noch die Wäsche aufhängen"),
        *("ich hab um 11 mein Meeting, Jonas muss Ben nehmen", "Jonas muss noch Brot kaufen"),
        *("Mika braucht jeden Mittwoch Turnschuhe", "Mika braucht morgen um 8 Turnschuhe und Ben um 9 seine Mütze"),
    ):
        h = home()
        said = Talk(h, UNCLEAR, quoted("neu")).say(text)
        assert proposed(h) == [] and "Richtig?" not in said, text


def test_a_supply_comes_before_a_project(home: Any) -> None:
    """Whoever has read the message. What else it says is named."""
    new, more = "habe ich noch nicht als Vorrat", "Das schreib mir bitte noch einmal allein: „{}“"
    readers = {
        "unclear": (UNCLEAR, quoted("neu")),
        "to remember": (Reading("wissen eintragen", None, None),),
        "down": (Failed("net"),),
    }
    for text, name, rest in (
        ("windeln sind alle", "Windeln", ""),  # read by the code
        ("klopapier wird knapp, der Wasserhahn tropft", "Klopapier", "der Wasserhahn tropft"),
        ("Klopapier wird knapp, ok danke", "Klopapier", ""),
        ("Klopapier wird knapp und Mika braucht neue Hausschuhe", "Klopapier", "Mika braucht neue Hausschuhe"),
        ("Mika braucht neue Stifte. Windeln sind alle, noch 2 Stück", "Windeln", "Mika braucht neue Stifte"),
    ):
        for reader, script in readers.items():
            h = home()
            said = Talk(h, *script).say(text)
            assert said.startswith(f"„{name}“ {new}") and proposed(h) == [], (reader, text)
            assert said.endswith(more.format(rest)) if rest else "noch einmal allein" not in said, (reader, text)
    for text in (
        *("die Kinder sind alle, ok danke", "Mikas Jacke ist zu klein", "die Kartoffeln sind alle faul"),
        "der Parkplatz wird knapp",
    ):
        assert "Vorrat" not in Talk(home(), UNCLEAR, quoted("neu")).say(text), text
    for reader, script in readers.items():  # what moss counts already is a supply, whatever it is
        for is_counted in (True, False):
            h = home()
            if is_counted:
                stock = memory.Stock("Murmeln", 4000, h.now.date(), 200, 5, 3)
                number = memory.propose(
                    h.conn, stock, created_by=ANNA, private=False, health=False, now=int(h.now.timestamp())
                )
                memory.activate(h.conn, ANNA, number, int(h.now.timestamp()))
            said = Talk(h, *script).say("Murmeln werden knapp, ok danke")
            assert ("Wie viel Murmeln ist noch da" in said) is is_counted, reader


QUIET = (
    *("bitte vertraulich", "bitte diskret", "nur unter uns", "nur ich", "pssst", "pscht", "das soll keiner wissen"),
    *("das soll niemand sehen", "das muss nicht jeder wissen", "behalte es bitte für dich", "sag es keinem weiter"),
)


def test_the_other_parent_sees_a_need_after_the_yes_and_a_present_never(home: Any) -> None:
    def seen(h: Any) -> set[str]:
        return {
            one.content.title
            for status in ("proposed", "active")
            for one in memory.entries(h.conn, JONAS, "plan", status)
        }

    for text, is_shared in (
        ("Mika braucht neue Stifte", True),
        ("Jonas braucht neue Laufschuhe", False),
        ("ich brauche noch eine Torte für meinen Mann", False),
        ("Mika braucht ein Heft zum Geburtstag", False),
        ("wir brauchen noch Kerzen zu Weihnachten", False),
        ("ich brauche noch ein Geschenk für Emil", False),
        ("ich brauche einen Anwalt. sag Jonas nichts", False),
        ("nur für mich. ich brauche Karten fürs Planetarium", False),
        *((f"ich brauche ein Trikot. {quiet}", False) for quiet in QUIET),
        ("ich brauche einen Ring unter vier Augen", False),
        ("ich brauche ein Buch für ihn", False),
        ("ich brauche ein Trikot, das wünscht er sich", False),
        ("ich brauche eine Kiste Sekt zum 40.", False),
        ("Ben braucht neue Stifte und ein Buch für ihn", True),
        ("Ben liest gern. ich brauche ein Buch für ihn", True),
        ("ich brauche für das Baby Windeln, die sind gut für sie", True),
        ("ich brauche 40 Kerzen zum 20.", True),
    ):
        h = home()
        before = seen(h)
        said = Talk(h, UNCLEAR, quoted(*["neu"] * (text.count(". ") + 1))).say(text)
        [entry] = proposed(h)
        assert seen(h) == before and ("Nach deinem Ja seht ihr es beide." in said) is is_shared, text
        assert ("nach deinem Ja" in said) is not is_shared, text
        assert "Eingeplant" in Talk(h).say(f"ja {entry.id}")
        assert seen(h) - before == ({entry.content.title} if is_shared else set()), text
    for more, is_shared in (("Heft kaufen", True), ("Armband für Jonas kaufen", False), ("privat Heft kaufen", False)):
        h = home()  # what is added later counts too
        before = seen(h)
        Talk(h, UNCLEAR, quoted("neu")).say("Mika braucht neue Stifte")
        assert "Neu dabei" in Talk(h).say(f"dazu {proposed(h)[0].id}: {more}")
        Talk(h).say(f"ja {proposed(h)[0].id}")
        assert (seen(h) != before) is is_shared, more
    h = home()  # an answer was only for its writer, and it is still open
    before = seen(h)
    Talk(h, UNCLEAR, quoted("neu")).say("Mika braucht neue Stifte")
    Talk(h).say(f"antwort {proposed(h)[0].id}: ein Etui dazu")
    assert keep.answers(h.conn, ANNA) or chat_plans._answers(h.conn, ANNA)
    Talk(h).say(f"ja {proposed(h)[0].id}")
    assert seen(h) == before
    h = home()
    Talk(h, UNCLEAR, quoted("neu")).say("Jonas braucht neue Laufschuhe")
    Talk(h).say(f"gemeinsam {proposed(h)[0].id}")
    assert "Jonas braucht neue Laufschuhe" in seen(h)


def test_a_report_finds_the_step_of_a_need(home: Any) -> None:
    h = home()
    Talk(h, UNCLEAR, quoted("neu")).say("Mika braucht bis Freitag neue Stifte für die Schule")
    [entry] = proposed(h)
    Talk(h).say(f"ja {entry.id}")
    [step] = [
        one for e in memory.entries(h.conn, ANNA, "plan", "active") for one in e.content.steps if "Stifte" in one.text
    ]
    assert f"{step.id} „Mika braucht neue Stifte" in Talk(h).say("stifte sind gekauft")


def test_an_answer_of_the_other_parent_is_asked_about(home: Any) -> None:
    text = "8 Kinder, bei uns daheim, 15 bis 18 uhr"

    def party(h: Any, *, private: bool = False) -> int:
        steps = (Step("Einladung basteln", day(4, 20), False, "open"),)
        plan = Plan(
            "Kinderfest", "occasion", "x", day(5, 4), None, True, "person", steps, questions=("Wie viele?", "Wo?")
        )
        number = memory.propose(
            h.conn, plan, created_by=ANNA, private=private, health=False, now=int(h.now.timestamp())
        )
        for parent in (ANNA,) if private else (ANNA, JONAS):
            memory.set_marker(h.conn, f"shown-{parent}-{number}", h.now.date().isoformat())
        return int(number)

    for answer in ("ja", "nein"):
        h = home()
        number = party(h)
        assert hears(h, text, "neu", who=JONAS) == f"Gehört das zu {number} „Kinderfest“? Antworte ja oder nein."
        said = Talk(h, UNCLEAR, quoted("neu")).say(answer, JONAS)
        assert (said.startswith("Notiert für „Kinderfest“")) is (answer == "ja"), said
    for case in ("two", "private", "yesterday", "need", "report", "mine", "present"):
        h = home()
        party(h, private=case == "private")
        if case == "two":
            party(h)
        h.now += timedelta(days=case == "yesterday")
        words = {
            "need": "Ben braucht Windeln",
            "report": "Wolle ist bestellt",
            "mine": "nur für mich: 2 Karten fürs Planetarium",
            "present": "Jonas bekommt 2 Karten zum Geburtstag",
        }.get(case, text)
        assert "Gehört das" not in Talk(h, UNCLEAR, quoted("neu")).say(words, JONAS), case
        assert "Notiert" not in Talk(h, UNCLEAR, quoted("nichts")).say("ja", JONAS), case
    for case, answer in (("late", "ja"), ("rang", "ok")):  # after the time limit, and right after a reminder
        h = home()
        party(h)
        assert "Gehört das" in hears(h, text, "neu")
        h.now += timedelta(seconds=chat_plans.TALK_SECONDS + 1 if case == "late" else 60)
        if case == "rang":
            h.last("reminder", 1)
        said = Talk(h, UNCLEAR, quoted("nichts")).say(answer)
        assert "Notiert" not in said and ("Erledigt: „Schuhe" in said) is (case == "rang"), case


# ---- something done that moss does not know, for both parents (part W9-14b) --------------------------------------

EMIL, ASKS = "geschenk für emil hab ich bestellt, kommt morgen", "ist das geschenk für emil da?"
LOOKS = (ASKS, "zeig Gedanken", "Was weißt du?", "Was weißt du über Emil?", "zeig")
BOTH = ((JONAS, ANNA, "Jonas", "Anna"), (ANNA, JONAS, "Anna", "Jonas"))


def tells(h: Home, text: str, who: int, *arts: str, first: Any = FED) -> str:
    """This parent says that something is done, and Claude finds it nowhere."""
    return Talk(h, first, quoted(*(arts or ("neu", "neu")))).say(text, who)


def keeps(h: Home, text: str, who: int) -> int:
    assert tells(h, text, who).endswith("Antworte ja oder nein."), text
    before = {one.number for one in keep.thoughts(h.conn, who)}
    h.say("ja", who)
    [number] = {one.number for one in keep.thoughts(h.conn, who)} - before
    return number


def nothing_open(h: Home) -> None:
    h.conn.execute("DELETE FROM reminder")
    h.conn.execute("UPDATE entry SET status = 'done', finished_at = 1 WHERE kind IN ('plan', 'stock', 'rhythm')")


def seen(h: Home, who: int) -> list[str]:
    return [h.say(look, who) for look in LOOKS]


def test_the_other_parent_reads_what_is_done_only_after_a_yes(home: Any) -> None:
    for me, other, my_name, their_name in BOTH:
        for answer in ("nein", "zeig", "ja"):
            h, never = home(), home()
            nothing = seen(never, other)
            said = tells(h, EMIL, me)
            assert said == chat_over.FOR_BOTH_TEXT.format(what="deinen Satz", name=their_name)
            assert keep.thoughts(h.conn, me) == () and seen(h, other) == nothing
            h.say(answer, me)
            if answer != "ja":
                assert seen(h, other) == nothing == seen(h, other), answer
                assert keep.thoughts(h.conn, me) == (), answer
                continue
            [kept] = keep.thoughts(h.conn, other)
            line = f"{kept.number} „{EMIL}“ (von {{who}}, Di 02.02.2027)."
            assert h.say(ASKS, other) == line.format(who=my_name) and h.say(ASKS, me) == line.format(who="dir")
            assert h.say("wann kommt das geschenk für emil?", other) == line.format(who=my_name)
            assert h.say("ist das geschenk da?", other) == line.format(who=my_name)
            assert "geschenk" not in h.say("ist die Wolle da?", other)
            h.now += timedelta(days=1)
            keeps(h, "Luftballons für Emil sind auch da", other)
            assert h.say(ASKS, me).startswith(line.format(who="dir"))  # the balloons are not the present
            newest, oldest = h.say("Was ist mit Emil?", me).splitlines()[:2]
            assert "Luftballons" in newest and f"von {their_name}, Mi 03.02." in newest and "geschenk" in oldest


def test_a_surprise_health_and_small_talk_get_no_question_for_both(home: Any) -> None:
    for me, _, _, their_name in BOTH:
        for text in (
            f"Geschenk für {their_name} ist bestellt",
            f"Geschenk für Emil und {their_name} ist bestellt",
            f"Geschenk für Emil und {their_name}chen ist bestellt",  # it can mean the other parent
            f"Schokolade ist gekauft. Geschenk für {their_name} ist auch da",
            "Geschenk für meine Süße ist bestellt",
            "Geschenk für sie ist bestellt",
            "Geschenk ist bestellt",
            "Überraschung für Emil ist bestellt",
            "Hotel für unseren Hochzeitstag ist gebucht",
            f"Geschenk für Emil ist da, sag {their_name} nichts",
            "Geschenk für Emil ist da, bleibt unter uns",
            "Tabletten für Emil sind bestellt",
            "essen war lecker",
            "bin fertig",
            "Tisch für zwei ist reserviert",
            "Geschenk für Emil ist da, deins auch",
            "Geschenk für Emil hab ich bestellt " + "und die Karte ist auch schon da " * 7,
        ):
            h = home()
            said = tells(h, text, me)
            assert "für euch beide" not in said and "auch " + their_name not in said, (text, said)
            h.say("ja", me)
            assert not any(one.is_shared for one in keep.thoughts(h.conn, me)), text
        for text in ("Geschenk für Ben ist da", "Tisch für zwei Gäste ist da", "Geschenk für Emil ist da"):
            assert "für euch beide" in tells(home(), text, me), text
        h = home()  # another question waits
        number = keeps(h, "Geschenk für Emil ist da", me)
        assert "Einplanen: ja" in h.say(f"plane {number} am Freitag", me)
        assert "für euch beide" not in tells(h, "Wolle ist bestellt", me)
        h, found = home(), chat_match.Unfound("report", True)
        for text, is_asked in (("Hustensaft ist gekauft", False), ("Apfelsaft ist gekauft", True)):
            asked = chat_over.ask_for_both(h.conn, me, text, int(h.now.timestamp()), found)  # health never comes so far
            assert (asked is not None) is is_asked, text


def test_the_other_parent_reads_it_once_in_the_morning(home: Any) -> None:
    for me, other, my_name, _ in BOTH:
        h = home()
        nothing_open(h)
        tells(h, "Wolle ist bestellt", me)  # waits, and is over unanswered
        live = Live(h.w)
        h.conn = h.w.conn
        live.go("02-03 06:45")
        assert not any("Wolle" in text for _, _, text in live.sent)
        h.now = datetime(2027, 2, 3, 12, tzinfo=scheduler.TZ)
        receipt.begin(0)
        numbers = [keeps(h, EMIL, me), keeps(h, "Wolle ist bestellt", me)]
        live.sent.clear()
        live.go("02-04 06:45", "02-05 06:45", "02-07 17:00", "02-07 19:00", "02-08 06:45")
        [said] = [text for who, _, text in live.sent if who == other and "Wolle" in text]
        assert said.index(f"{my_name} hat am Mi 03.02. geschrieben: „{EMIL}“") < said.index("„Wolle ist bestellt“")
        assert live.sent[0][:2] == (other, "02-04 06:45")
        assert not any("Wolle" in text or "Gedanke" in text for who, _, text in live.sent if who == me)
        assert not any("Gedanke" in text for _, _, text in live.sent)  # it does not count as one that waits
        assert [one.number for one in keep.thoughts(h.conn, other)] == numbers


def test_the_next_sentence_about_the_same_present_belongs_to_it(home: Any) -> None:
    text = "geschenk ist da, muss noch eingepackt werden"
    for me, other, my_name, their_name in BOTH:
        for writer, is_empty in ((me, False), (other, False), (me, True)):
            h = home()
            if is_empty:  # nothing is open, so Claude gets no second look
                nothing_open(h)
            first = keeps(h, EMIL, me)
            h.now += timedelta(days=1)
            said = tells(h, text, writer)
            assert f"gehört wohl zu {first} „{EMIL}“" in said, said
            command = re.search(r"plane \d+ am Freitag", h.say("ja", writer))
            assert command is not None
            newest, oldest = h.say(ASKS, other).splitlines()
            assert text in newest and "Mi 03.02.2027" in newest and EMIL in oldest and my_name in oldest
            assert "eingepackt werden" in h.say(command[0], writer) and "Fr 05.02." in h.say("zeig", writer)
        h = home()  # two presents: moss does not guess, and does not show it to the other one
        keeps(h, EMIL, me)
        keeps(h, "Geschenk für Lina ist bestellt", me)
        assert "für euch beide" not in tells(h, "geschenk ist da", me), their_name
        for days, sentence, belongs in (
            (30, "geschenk ist da", True),
            (31, "geschenk ist da", False),
            (1, "das andere geschenk ist auch da", False),
            (1, "das zweite geschenk ist da", False),
            (1, "noch ein geschenk ist da", False),
        ):
            h = home()
            keeps(h, EMIL, me)
            h.now += timedelta(days=days)
            assert ("für euch beide" in tells(h, sentence, me)) is belongs, (days, sentence)


def test_what_only_the_writer_may_read_comes_before_the_question_for_both(home: Any) -> None:
    for me, other, _, their_name in BOTH:
        for first, art in ((FED, "neu"), (FED, "unklar"), (UNCLEAR, "neu"), (UNCLEAR, "unklar")):
            h = home()
            keeps(h, EMIL, me)
            h.say(f"Kopf leeren: Geschenk für {their_name} abholen", me)
            h.say("ja", me)
            said = tells(h, "geschenk ist abgeholt", me, art, first=first)
            assert "Ist damit dein Gedanke" in said and "für euch beide" not in said, (art, said)
            assert "gehört wohl zu" in tells(h, "geschenk ist abgeholt", other, art, first=first)  # and no hint
        h = home()  # nothing is open, so Claude gets no second look
        nothing_open(h)
        keeps(h, EMIL, me)
        h.say("Erinnere mich morgen um 9 an Hotel buchen, nur für mich", me)
        h.say("ja", me)
        assert "Erledigt" in tells(h, "Hotel ist gebucht", me)
        assert "für euch beide" not in tells(h, "Hotel ist bezahlt", me)
        assert "für euch beide" in tells(h, "Hotel ist bezahlt", other)
        h.say("nein", other)
        h.say(f"Kopf leeren: Geschenk für {their_name} abholen", me)
        h.say("ja", me)
        said = tells(h, "geschenk ist da, muss noch eingepackt werden", me)
        assert "dein Gedanke" in said and "für euch beide" not in said, said
        h = home()  # both steps are done, and the plan still runs
        keeps(h, EMIL, me)
        steps = (
            Step(f"Geschenk für {their_name} bestellen", day(2, 3), False, "member", me),
            Step("Hotel buchen", day(2, 3), False, "member", me),
            Step("Karte schreiben", day(2, 10), False, "member", me),
        )
        title = f"Geburtstag von {their_name}"
        h.put(Plan(title, "occasion", "Geburtstag", day(2, 14), None, True, "person", steps), private=True, by=me)
        h.conn.execute("UPDATE step SET status = 'done' WHERE text = ? OR text = ?", (steps[0].text, steps[1].text))
        for text in ("geschenk ist da", "Hotel ist bezahlt"):
            assert "für euch beide" not in tells(h, text, me), text
        h.say("Kopf leeren: Regal bestellen", me)
        h.say("ja", me)
        assert "für euch beide" in tells(h, "Laterne ist bestellt", me)  # one word for doing is no topic


def test_a_need_that_was_for_both_after_the_yes_is_no_secret(home: Any) -> None:
    def need(h: Home, text: str, who: int, end: str) -> int:
        said = Talk(h, UNCLEAR, quoted("neu")).say(text, who)
        assert ("Nach deinem Ja seht ihr es beide." in said) is ("Mika" in text), said
        [entry] = [one for one in memory.entries(h.conn, who, "plan", "proposed") if one.private]
        if end:
            h.say(f"{end} {entry.id}", who)
        return entry.id

    def blocks(h: Home, who: int, what: str) -> tuple[bool, bool]:
        """For the protocol, and for the question whether to keep something for both."""
        found = (only_own.of(h.conn, who, h.now.date(), with_what_both_would_see=both) for both in (True, False))
        in_protocol, in_question = (any(what in one for one in private.kept) for private in found)
        return in_protocol, in_question

    for me, other, _, their_name in BOTH:
        for what, done in (("Schwimmbrille", "schwimmbrille hab ich gekauft"), ("Laterne", "laterne ist besorgt")):
            for end in ("", "nein"):
                h, never = home(), home()
                for one in (h, never):
                    nothing_open(one)
                need(h, f"Mika braucht eine neue {what}", me, end)
                assert blocks(h, me, what) == (True, False) and seen(h, other) == seen(never, other)
                said = tells(h, done, me)
                if not end:  # its own proposal still waits, so moss names that
                    assert "gehört zu einem Vorschlag" in said and "für euch beide" not in said, said
                    continue
                assert said == chat_over.FOR_BOTH_TEXT.format(what="deinen Satz", name=their_name)
                assert seen(h, other) == seen(never, other)  # nothing before the yes
                h.say("ja", me)
                assert what.lower() in h.say("zeig Gedanken", other).lower()
            for end in ("", "nein", "ja"):  # this one stays with its writer
                h = home()
                nothing_open(h)
                need(h, f"{their_name} braucht eine neue {what}", me, end)
                assert blocks(h, me, what) == (True, True), end
                assert "für euch beide" not in tells(h, done, me), (what, end)
        h = home()  # an answer was only for the writer, also after the no
        nothing_open(h)
        number = need(h, "Mika braucht eine neue Schwimmbrille", me, "")
        h.say(f"antwort {number}: die blaue aus dem Sportladen", me)
        h.say(f"nein {number}", me)
        assert "für euch beide" not in tells(h, "schwimmbrille hab ich gekauft", me)


def test_the_protocol_leaves_out_a_declined_need_that_both_would_have_seen(home: Any) -> None:
    for me in (ANNA, JONAS):
        for what in ("Schwimmbrille", "Laterne"):
            h = home()
            nothing_open(h)
            h.say("Protokoll an", me)
            Talk(h, UNCLEAR, quoted("neu")).say(f"Mika braucht eine neue {what}", me)
            [entry] = [one for one in memory.entries(h.conn, me, "plan", "proposed") if one.private]
            for text in (f"nein {entry.id}", "Was ist heute?"):
                assert what in h.say(text, me) or "heute" in text
            with sqlite3.connect(protocol_file.path_of(h.w.path)) as file:
                notes = file.execute(
                    "SELECT text, reply FROM note WHERE member_id = ? ORDER BY number", (me,)
                ).fetchall()
            file.close()
            assert notes[-1][0] == "Was ist heute?" and what.lower() not in str(notes).lower(), notes


def test_a_second_report_says_that_the_first_one_was_not_kept(home: Any) -> None:
    for me, _, _, _ in BOTH:
        h = home()
        assert chat_over.NOT_KEPT_TEXT not in tells(h, EMIL, me)
        assert tells(h, "Wolle ist bestellt", me).startswith(f"{chat_over.NOT_KEPT_TEXT}\n")
        assert chat_over.NOT_KEPT_TEXT not in tells(h, "Wolle ist bestellt", me)  # the same one once more
        h.say("ja", me)
        assert [one.text for one in keep.thoughts(h.conn, me)] == ["Wolle ist bestellt"]


def test_what_is_kept_for_both_can_be_shown_and_forgotten_and_is_no_task(home: Any) -> None:
    for me, other, my_name, _ in BOTH:
        h = home()
        number, second = keeps(h, EMIL, me), keeps(h, "Wolle ist bestellt", me)
        assert h.say("zeig Gedanken", other).count(f"(von {my_name}, Di 02.02.2027)") == 2
        shown = h.say(f"zeig {number}", other)
        assert f"(von {my_name}, Di 02.02.2027)" in shown and "behalte" not in shown
        assert "schon für euch beide" in h.say(f"behalte {number}", me)
        assert "schon für euch beide" in tells(h, "Wolle ist bestellt", me) and len(keep.thoughts(h.conn, me)) == 2
        assert "Gedanke" not in tells(h, "Wolle ist da", other)  # nothing that waits, so nothing to let go of
        h.say("nein", other)
        h.say(re.search(r"Vergiss \d+", shown)[0], other)  # type: ignore[index]
        h.say("ja", other)
        assert [one.number for one in keep.thoughts(h.conn, me)] == [second]
        assert memory.marker(h.conn, f"reported-{number}") is None


def test_what_is_kept_for_both_never_goes_to_claude(home: Any) -> None:
    for me, other, _, _ in BOTH:
        h = home()
        for text in (EMIL, "Wolle ist bestellt"):
            keeps(h, text, me)
        for who in (me, other):
            for text in ("die Dosen sind besorgt", "denk 9", "Kaugummi und Tapete"):
                t = Talk(h, FED, quoted("neu"), Failed("net"), Failed("net"))
                t.say(text, who)
                sent = "".join(json.dumps(json.loads(call.body), ensure_ascii=False) for call in t.claude.calls)
                assert "emil" not in sent.casefold() and "Wolle ist bestellt" not in sent, text
                assert text != "die Dosen sind besorgt" or "Dosen" in sent and "Katzenfutter" in sent


@pytest.mark.parametrize("intent", ["erledigt", "streichen", "verschieben", "übergeben"])
def test_something_new_with_a_day_ahead_is_an_offer_to_think_along(home: Any, intent: str) -> None:
    text, first = "Am 27.3. fahren wir an die Ostsee", Reading(intent, None, "die Ostsee")
    assert "Soll ich dafür mitdenken?" in Talk(home(), first, quoted("neu")).say(text)
    if intent != "erledigt":  # Claude does not know what is meant: it may stand there already
        assert "mitdenken" not in Talk(home(), first, quoted("unklar")).say(text)
