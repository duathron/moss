"""Part W12-4: whoever answers what is open or due tells of the proposals that wait for this parent, and never says that
there is nothing while one waits. All through `chat.respond` or the briefing, without Claude; the null control beside
each is the same question without a proposal."""

from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from memory_world import active, add, person, plan, seen, step

from moss import briefing, chat, memory
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.scheduler import TZ

EASTER = date(2027, 3, 27)
BOOK = date(2027, 2, 20)
NO_CALENDAR = "Einen Kalender lese ich noch nicht."
REMEMBER = "Was ich mir merken soll, zeigt: Was weißt du?"
WEEK = 7 * 24 * 3600


def how(number: int) -> str:
    return f"Mehr dazu: zeig {number}. Nicht mehr nötig: nein {number}"


class Room:
    def __init__(self, path: Path) -> None:
        self.w = World(path)
        self.conn = self.w.conn

    def say(self, text: str, me: int = M1) -> str:
        [*_, out] = chat.respond(self.conn, me, Inbound(CLI_LOCAL, text), NOW_DT)
        return out.text

    def propose(self, title: str, first: str = "Unterkunft buchen", *, by: int = M1, private: bool = False) -> int:
        steps = (step(first, due_on=BOOK),)
        return add(self.conn, plan(title, target_on=EASTER, steps=steps), by=by, private=private)

    def asked_again(self, number: int, at: int) -> None:
        self.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (at, number))


@pytest.fixture
def room(tmp_path: Path) -> Iterator[Room]:
    made = Room(tmp_path)
    yield made
    made.w.close()


# Questions, and what they say if there is nothing at all. Every one of them has to tell of a proposal.
NOTHING = {
    "Was ist offen?": "Bei mir ist gerade nichts offen.",
    "Was muss ich noch machen?": "Bei mir ist gerade nichts offen.",
    "Was ist überfällig?": "Bei mir ist nichts überfällig.",
    "Was steht an?": f"Von Fr 15.01. bis Sa 16.01. steht bei mir nichts.\n{NO_CALENDAR}",
    "Was ist heute?": f"Am Fr 15.01. steht bei mir nichts.\n{NO_CALENDAR}",
    "Was ist am 20.2.?": f"Am Sa 20.02. steht bei mir nichts.\n{NO_CALENDAR}",  # the day of its step
    "Was ist am wichtigsten?": f"Gerade ist bei mir nichts dringend.\n{NO_CALENDAR}",
    "Kann ich dir was abnehmen?": "Gerade ist bei mir nichts frei.",
    "Wer macht mehr?": "Wer was gemacht hat, zähle ich nicht. Zu verteilen ist gerade nichts.",
    "Wer macht die Unterkunft?": "Zu „Unterkunft“ ist bei mir nichts offen.",
    "Wann ist die Unterkunft?": f"Zu „Unterkunft“ steht bei mir nichts.\n{NO_CALENDAR}",
    "Haben wir schon was für die Unterkunft?": "Zu „Unterkunft“ steht bei mir nichts.",
    "Was fehlt für die Unterkunft?": "Da komme ich nicht mit.",  # nothing here is about that
    "Land unter": "Heute und morgen steht bei mir kein Schritt und kein Termin.",
    "erledigt": "Gerade wartet nichts auf dich.",
}


@pytest.mark.parametrize("question", NOTHING)
def test_no_answer_says_nothing_while_a_proposal_waits(room: Room, question: str) -> None:
    assert room.say(question).startswith(NOTHING[question])  # without a proposal
    number = room.propose("Ostsee über Ostern")
    hidden = [room.say(question, me) for me in (M1, M2)]  # nobody has been shown it: neither named nor hinted at
    seen(room.conn, number, M1)
    line = f"Ein Vorschlag wartet noch auf deine Antwort: Ostsee über Ostern ({number}).\n{how(number)}"
    said = room.say(question)
    assert said.endswith(line) and "nichts" not in said, said
    hidden.append(room.say(question, M2))  # the other parent still has not
    assert all(one.startswith(NOTHING[question]) and "Ostsee" not in one and "wartet noch" not in one for one in hidden)


def test_two_proposals_have_a_part_of_their_own_and_one_hint(room: Room) -> None:
    """The case of the owner, and `nein 38`, `ja 55` afterwards."""
    a, b = room.propose("Ostsee über Ostern"), room.propose("Fahrt an die Ostsee über Ostern")
    seen(room.conn, a)
    seen(room.conn, b)
    part = "Diese Vorschläge warten noch auf deine Antwort\n• "
    both = f"{part}Ostsee über Ostern ({a})\n• Fahrt an die Ostsee über Ostern ({b})\n\n{how(a)}"
    assert room.say("Was ist offen?") == room.say("Was ist offen?", M2) == both
    assert room.say(f"nein {a}", M2)  # decided meanwhile by the other parent
    left = f"Ein Vorschlag wartet noch auf deine Antwort: Fahrt an die Ostsee über Ostern ({b}).\n{how(b)}"
    assert room.say("Was ist offen?") == left
    room.say(f"ja {b}")
    said = room.say("Was ist offen?")
    assert "Unterkunft buchen" in said and "wartet" not in said


def test_a_private_proposal_is_told_only_to_its_parent(room: Room) -> None:
    number = seen(room.conn, room.propose("Überraschung am See", by=M2, private=True), M1, M2)
    assert room.say("Was ist offen?") == NOTHING["Was ist offen?"]
    assert f"({number})" in room.say("Was ist offen?", M2)


def test_one_that_a_week_has_named_waits_too_and_so_does_something_to_remember(room: Room) -> None:
    number, name = room.propose("Ostsee über Ostern"), add(room.conn, person("Emil", role="relative"))
    memory.set_marker(room.conn, f"announced-{M1}-{number}", "-")  # taken back
    assert room.say("Was ist offen?") == NOTHING["Was ist offen?"]
    memory.set_marker(room.conn, f"announced-{M1}-{number}", "2027-01-10")
    assert f"Ostsee über Ostern ({number})" in room.say("Was ist offen?")
    seen(room.conn, name, M1)
    listed = f"• Ostsee über Ostern ({number})\n• Emil ({name})\n\n{how(number)}. {REMEMBER}"
    assert room.say("Was ist offen?").endswith(listed)
    room.say(f"nein {number}")
    assert room.say("Was ist offen?").endswith(f"„Emil“ ({name}).\n{REMEMBER}")


def test_a_proposal_that_stands_on_the_day_is_not_told_twice(room: Room) -> None:
    number = add(room.conn, plan("Laternenfest", target_on=date(2027, 1, 16)))
    seen(room.conn, number)
    assert room.say("Was steht an?").count("Laternenfest") == 1


def test_an_empty_week_tells_of_it(room: Room) -> None:
    sunday = date(2027, 1, 17)
    empty = "Eure Woche, 18. bis 24. Januar"
    assert briefing.weekly_text(room.conn, M1, (), sunday).text == f"{empty}: Es steht nichts an."
    number = seen(room.conn, room.propose("Ostsee über Ostern"), M1)
    line = f"Ein Vorschlag wartet noch auf deine Antwort: Ostsee über Ostern ({number}).\n{how(number)}"
    week = briefing.weekly_text(room.conn, M1, (), sunday).text
    assert week == f"{empty}\n\nKein Termin und kein Schritt steht an.\n\n{line}"
    assert briefing.weekly_text(room.conn, M2, (), sunday).text == f"{empty}: Es steht nichts an."
    assert datetime.fromtimestamp(NOW, TZ).date() < sunday


def test_a_week_does_not_tell_of_one_that_lapses_this_evening(room: Room) -> None:
    """It lapses a week after the round that asked for the last time, seconds after 18:00."""
    sunday = date(2027, 1, 17)
    number = seen(room.conn, room.propose("Ostsee über Ostern"), M1)
    six = int(datetime(2027, 1, 17, 18, tzinfo=TZ).timestamp())
    for lapses, is_told in ((six + 24 * 3600, True), (six + 17, False)):
        room.asked_again(number, lapses - WEEK)
        assert ("Ostsee" in briefing.weekly_text(room.conn, M1, (), sunday).text) is is_told


@pytest.mark.parametrize("kind", ["plan", "fact"])
def test_one_that_has_lapsed_waits_no_more(room: Room, kind: str) -> None:
    number = room.propose("Ostsee über Ostern") if kind == "plan" else add(room.conn, person("Emil", role="relative"))
    seen(room.conn, number, M1)
    room.asked_again(number, NOW - WEEK + 60)
    assert f"({number})" in room.say("Was ist offen?")
    room.asked_again(number, NOW - WEEK)
    assert room.say("Was ist offen?") == NOTHING["Was ist offen?"]


def test_a_question_about_something_else_does_not_name_it(room: Room) -> None:
    number = seen(room.conn, room.propose("Ostsee über Ostern"), M1)
    active(room.conn, plan("Sommerfest", target_on=EASTER))
    for question in ("Wer macht den Kuchen?", "Wann ist das Sommerfest?", "Was fehlt für das Sommerfest?"):
        assert "Ostsee" not in room.say(question), question
    assert f"({number})" in room.say("Wer macht die Unterkunft?")


@pytest.mark.parametrize("entries", [1, 2])
def test_it_stands_below_a_day_that_has_entries(room: Room, entries: int) -> None:
    cakes = tuple(step(text, due_on=date(2027, 1, 15)) for text in ("Kuchen backen", "Salat machen")[:entries])
    active(room.conn, plan("Sommerfest", target_on=date(2027, 2, 6), steps=cakes))
    before = room.say("Was ist heute?")
    number = seen(room.conn, room.propose("Ostsee über Ostern"), M1)
    said = room.say("Was ist heute?")
    assert "Kuchen backen" in before and "Mehr weiß ich dazu nicht." in before and "Ostsee" not in before
    assert said.endswith(f"Ostsee über Ostern ({number}).\n{how(number)}")
    assert "Kuchen backen" in said and "Mehr weiß ich dazu nicht." not in said


@pytest.mark.parametrize("count", [1, 2])
def test_a_bare_answer_a_quote_or_a_copy_of_the_hint_decides_nothing(room: Room, count: int) -> None:
    numbers = [seen(room.conn, room.propose(f"Ausflug {n}"), M1) for n in range(count)]
    for typed in ("nein", "ja", "ok", "weg", None):
        for quotes in (None, how(numbers[0]), ""):
            said = room.say("Was ist offen?")
            quoted = said if quotes == "" else quotes
            chat.respond(room.conn, M1, Inbound(CLI_LOCAL, typed or how(numbers[0]), quoted=quoted), NOW_DT)
            assert {e.id for e in memory.entries(room.conn, M1, "plan", "proposed")} == {*numbers}, (typed, quotes)
    room.say(f"nein {numbers[0]}")  # null control: what the hint says does it
    assert len(memory.entries(room.conn, M1, "plan", "proposed")) == count - 1
