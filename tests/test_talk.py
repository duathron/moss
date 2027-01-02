"""Part W13-1: Claude answers a message as a whole (`talk`): the talk so far, what goes out, and what comes back."""

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Any

import pytest
from llm_world import EngineWorld, FakeClock, ScriptedClaude, make_engine
from local_world import Small

from moss import (
    agreed,
    brain,
    chat_away,
    chat_match,
    chat_plans,
    claude,
    confirm,
    family,
    keep,
    local,
    memory,
    operations,
    privacy,
    talk,
    talk_check,
    talk_probe,
)
from moss.assign_probe import NOW, Household
from moss.claude import Answer, Failed
from moss.cli_text import DONE_SO_TEXT, NOT_SURE_TEXT
from moss.scheduler import TZ
from moss.talk import GAP_TEXT, NoTalk, Talk, Turn

DAY = 24 * 3600


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[Household]:
    monkeypatch.setattr(talk, "_turns", {})
    with talk_probe.household() as found:
        yield found


def world(*script: Any, talks: bool = True) -> EngineWorld:
    made = make_engine(ScriptedClaude(*script), wall_start=NOW)
    made.engine = brain.Engine(made.engine.door, True, made.health, made.wall, True, None, talks)
    return made


def texts(w: EngineWorld, n: int = -1) -> list[str]:
    """The texts of a request: the message, who writes, the talk so far, the list."""
    return json.loads(json.loads(w.claude.calls[n].body)["messages"][0]["content"])["Texte"]


def act(name: str, thing: str | None = None, **fields: str) -> dict[str, Any]:
    return {"art": name, "sache": thing, **dict.fromkeys(operations.FIELDS), **fields}


def raw(text: str = "", *acts: dict[str, Any], left: tuple[str, ...] = ()) -> str:
    return json.dumps({"antwort": text, "vorschlag": acts, "offen": left}, ensure_ascii=False)


def say(home: Household, text: str, w: EngineWorld, *, later: int = 0) -> Talk | NoTalk:
    return talk.answer(home.conn, home.writer, text, home.now + later, w.engine)


def checked(home: Household, message: str, answer: str) -> Talk:
    """What is left of an answer, also if it is too little for the parent."""
    desk = operations.desk(home.conn, home.writer, home.now)
    made = talk.build(message, desk, talk._so_far(home.writer, home.now))
    assert isinstance(made, talk.Request)
    found = talk.read(answer, made, desk)
    assert found is not None
    return found


def called(home: Household, what: str) -> str:
    """What Claude calls the thing of the list with these words: its kind and the number that the parents know."""
    [name] = [
        f"{brain._LABELS[one.kind]} {one.listed.number if one.listed else one.number}"
        for one in operations.desk(home.conn, home.writer, home.now).things.values()
        if one.text == what
    ]
    return name


def add_plan(home: Household, title: str, day: date, *steps: str) -> None:
    made = tuple(memory.Step(one, day, False, "open") for one in steps)
    plan = memory.Plan(title, "occasion", title, day, None, True, "person", made)
    number = memory.propose(home.conn, plan, created_by=home.writer, private=False, health=False, now=home.now)
    assert number is not None and memory.activate(home.conn, home.writer, number, home.now)


OSTSEE = ("Ostsee über Ostern", "Fahrt an die Ostsee über Ostern")


@pytest.mark.parametrize(
    "message", ["Ok, was ist gerade offen?", "Das ist das selbe Event. Zusammenlegen", "{} löschen, ja {}"]
)
def test_the_talk_of_the_owner_in_the_numbers_the_parents_know(home: Household, message: str) -> None:
    first, second = (called(home, one) for one in OSTSEE)
    numbers = [int(one.partition(" ")[2]) for one in (first, second)]
    both = [act("ablehnen", first), act("annehmen", second)]
    w, before = world(raw("Zwei Vorschläge.", *([] if "offen" in message else both))), "\n".join(home.conn.iterdump())
    found = say(home, message.format(*numbers), w)
    assert isinstance(found, Talk) and found.dropped == ()
    lines = (
        f"„Ostsee über Ostern“ ({numbers[0]}) fällt weg, zurücknehmen kann ich das nicht",
        f"„Fahrt an die Ostsee über Ostern“ ({numbers[1]}) plane ich ein",
    )
    assert found.lines == (() if "offen" in message else lines)
    assert texts(w)[0] == message.format(*numbers)  # their numbers go out as they are
    assert {f"{first}: {OSTSEE[0]}", f"{second}: {OSTSEE[1]}"} <= {one.partition(",")[0] for one in texts(w)}
    assert "\n".join(home.conn.iterdump()) == before and not home.conn.in_transaction


def test_a_number_is_only_that_of_the_thing(home: Household) -> None:
    """A text of the request in the place of the number, a proposal beside the named one, a reminder with the number of
    a step: nothing of it reaches the parent."""
    first, second = (called(home, one) for one in OSTSEE)
    number = first.partition(" ")[2]
    alarm = called(home, "Fotos abholen")  # a step has the same number
    of_its_own = called(home, "Schuhe für Mika kaufen")
    for message, wanted, dropped in (
        (f"{number} löschen", act("ablehnen", first), ()),
        (f"{number} löschen", act("ablehnen", second), ("ablehnen: another number",)),
        (f"{number} löschen, die fahrt auch", act("ablehnen", second), ()),
        (f"{number} löschen", act("ablehnen", number), ("ablehnen: no such thing",)),
        (f"{number} löschen", act("streichen", alarm), ("streichen: another number",)),
        (f"{number} löschen", act("streichen", "Termin 901"), ("streichen: another number",)),
        (alarm.lower(), act("erledigt", alarm), ()),
        (f"{alarm.partition(' ')[2]} löschen", act("erledigt", alarm), ("erledigt: another number",)),
        (f"{of_its_own.partition(' ')[2]} löschen", act("erledigt", of_its_own), ()),
        ("kerzen merken", act("merken", text=f"{number} Kerzen"), ("merken: text not said",)),  # nobody has said it
        ("das geht am 12. um 5 uhr", act("ablehnen", second), ()),  # a day and a time
        ("die torte für 99 leute ist bestellt", act("erledigt", called(home, "Kuchen bestellen")), ()),  # of nothing
        ("danke dir", act("ablehnen", second), ("ablehnen: only thanks",)),
    ):
        found = checked(home, message, raw("", wanted))
        assert found.dropped == dropped and len(found.lines) == (not dropped), message
        assert isinstance(say(home, message, world(raw("Gut.", wanted))), NoTalk if dropped else Talk), message


def test_a_weekday_is_the_one_beside_the_thing(home: Household) -> None:
    hall = called(home, "Turnhalle anfragen")  # Monday, 8 February
    for message, day, holds in (
        ("donnerstag reicht doch auch", "11.02.2027", True),  # not only this week's
        ("mittwoch reicht doch auch", "11.02.2027", False),
        ("donnerstag reicht doch auch", "18.02.2027", False),
    ):
        found = checked(home, message, raw("", act("verschieben", hall, tag=day)))
        assert (len(found.lines), found.dropped) == ((1, ()) if holds else (0, ("verschieben: tag not said",)))


# ---- what goes out -------------------------------------------------------------------------------------------------


def test_the_request_has_the_list_and_nothing_that_has_to_stay_here(home: Household) -> None:
    w, day = world(raw("Gut.")), date(2027, 2, 20)
    hidden = memory.Plan(
        "Abend", "occasion", "Abend", day, None, True, "person", (memory.Step("Tisch decken", day, False, "open"),)
    )
    for private, health in ((True, False), (False, True)):
        plan = replace(hidden, title="Abend" if private else "Runde")
        number = memory.propose(home.conn, plan, created_by=home.writer, private=private, health=health, now=home.now)
        assert number is not None and memory.activate(home.conn, home.writer, number, home.now)
        assert ("plan", number) not in operations.desk(home.conn, home.writer, home.now).things
    say(home, "was ist offen?", w)
    [_, who, *listed] = texts(w)
    assert who == "Es ist 20:15 Uhr. Es schreibt ELTERNTEIL_1, der andere Elternteil ist ELTERNTEIL_2."
    kinds = {line.partition(" ")[0] for line in listed}
    assert kinds == {brain._LABELS[kind] for _, kind in operations.ROWS if kind}
    assert [one for one in listed if re.fullmatch(r"Termin 90\d: Schulkonferenz, Donnerstag, 11\.02\.2027", one)]
    sent = w.claude.calls[0].body.decode()
    for word in ("Anna", "Jonas", "Mika", "Hilde"):  # names
        assert word not in sent
    for word in ("Zahnarzt", "Mappe", "Konzertkarten", "Tagebuch", "Schachabend", "Geschenk", "Überraschung", "Kette"):
        assert word not in sent, word
    for word in ("Uhr für", "sechs", "Tisch decken", "Abend:"):
        assert word not in sent, word
    assert "Klassenfahrt" not in sent  # more than 30 days away
    assert (
        "Training" not in sent
        and home.conn.execute(  # the door would refuse all because of it
            "SELECT 1 FROM appointment WHERE title = 'Training 19h'"
        ).fetchall()
    )


SECRETS = (
    "ich habe ein Geschenk für Jonas gekauft",
    "die Konzertkarten für die Überraschung sind da",
    "Tagebuch weiterschreiben",
    "das mit dem Makler soll niemand wissen",
)


@pytest.mark.parametrize("secret", [*SECRETS, "Mika hat Fieber"])
def test_a_message_that_stays_here_goes_neither_alone_nor_in_the_talk(home: Household, secret: str) -> None:
    w = world(raw("Gut."), raw("Gut."))
    assert say(home, secret, w) in (NoTalk("private"), NoTalk("health")) and w.claude.reads == 0
    talk.note(home.writer, Turn(secret, "Aha.", at=home.now), may_stand=True)  # even if somebody took it for harmless
    talk.note(home.writer, Turn("die Blumen sind da", "Gut, die Blumen.", at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert texts(w)[2:5] == [GAP_TEXT, "Gespräch, Elternteil.\ndie Blumen sind da", "Gespräch, du.\nGut, die Blumen."]
    assert not any(secret in text for text in texts(w))


@pytest.mark.parametrize(
    ("text", "is_one"),
    [
        ("die seife ist da, erzähl jonas nichts davon", True),
        ("erzahl jonas nichts", True),
        ("das muss jonas nicht wissen", True),
        ("das soll mama nicht lesen", True),
        ("ich muss noch was lesen", False),
        ("erzähl mal was vom kuchen", False),
    ],
)
def test_who_shall_not_hear_of_it(text: str, is_one: bool) -> None:
    assert chat_plans.is_to_keep(text) is is_one


def test_a_number_out_of_a_title_is_not_a_word_of_moss(home: Household) -> None:
    home.conn.execute(
        "UPDATE appointment SET title = ? WHERE title = 'Schulkonferenz'", ("Schulkonferenz, Fragen: 0203 5550199",)
    )
    for message, holds in (("wann ist die konferenz", False), ("die 0203 5550199 ist die schule, oder", True)):
        found = say(home, message, world(raw("Ruf die 0203 5550199 an.")))
        assert isinstance(found, Talk) if holds else found.says == NOT_SURE_TEXT, message


@pytest.mark.parametrize("own", [None, ("geschenk",)])
def test_an_answer_that_stays_here_does_not_take_the_message_along(
    home: Household, own: tuple[str, ...] | None
) -> None:
    """What Claude has written itself it may read again."""
    w, asked = world(raw("Gut.")), "Fehlt noch ein Geschenk?"
    talk.note(home.writer, Turn("hilde kommt am samstag", asked, own, at=home.now), may_stand=True)
    talk.note(home.writer, Turn("mika hat fieber", "Gute Besserung.", at=home.now), may_stand=False)
    assert isinstance(say(home, "wir fahren um 2 hin", w), Talk)
    course = [text for text in texts(w) if text.startswith("Gespräch")]
    told = [] if own is None else [f"Gespräch, du.\n{asked}"]
    assert course == ["Gespräch, Elternteil.\nVERWANDTE_1 kommt am samstag", *told, GAP_TEXT]  # two gaps are one


def test_the_course_ends_with_the_day_and_holds_eight_messages(home: Household) -> None:
    w = world(*[raw("Gut.")] * 9)

    def course(later: int = 0) -> list[str]:
        assert isinstance(say(home, "was ist offen?", w, later=later), Talk)
        return [text for text in texts(w) if text.startswith("Gespräch")]

    for n in range(6):
        talk.note(home.writer, Turn(f"Nachricht {n}", f"Antwort {n}", at=home.now + n), may_stand=True)
    assert course()[0].endswith("Nachricht 2") and len(course()) == 8
    talk.note(home.writer, Turn("mika hat fieber", "Oh.", at=home.now), may_stand=False)
    talk.note(home.writer, Turn("mika hat fieber", "Oh.", at=home.now), may_stand=False)
    assert course()[-2:] == ["Gespräch, du.\nAntwort 5", GAP_TEXT]  # two in a row are one
    talk.note(home.writer, Turn("das ist geheim", "Gut.", at=home.now), may_stand=False, is_secret=True)
    assert course()[-2:] == ["Gespräch, du.\nAntwort 5", GAP_TEXT]
    talk.note(home.writer, Turn("ich will mich trennen", "Das tut mir leid.", at=home.now), may_stand=True)
    talk.note(
        home.writer, Turn("das ist geheim", "Gut.", at=home.now), may_stand=False, is_secret=True
    )  # what was before it is gone too
    assert not any("trennen" in text for text in course())
    w.wall.advance(DAY)
    assert course(DAY) == []
    talk.note(home.writer, Turn("Nachricht", "Antwort", at=home.now), may_stand=True)
    talk.note(home.other, Turn("Nachricht", "Antwort", at=home.now), may_stand=True)
    talk.end()  # one of them has said "Vergiss …": the other one may have spoken of it too
    assert talk._so_far(home.writer, home.now) == talk._so_far(home.other, home.now) == []


def test_a_word_of_moss_on_its_own_stands_in_the_talk(home: Household) -> None:
    w = world(raw("Gut."))
    talk.note(home.writer, Turn("", "Schuhe für Mika kaufen, 17:00 Uhr", at=home.now), may_stand=True)
    talk.note(home.writer, Turn("", "Betreuung 15.02.: Hilde", at=home.now), may_stand=True)
    assert isinstance(say(home, "schaff ich nicht", w), Talk)
    assert texts(w)[2:4] == ["Gespräch, du.\nSchuhe für KIND_1 kaufen, 17:00 Uhr", GAP_TEXT]


@pytest.mark.parametrize(
    "told",
    [
        "Kita zu, Mo 15.02.: „Jonas“ ist da.",
        "18 wartet auf „das Amt“.",
        "Kerzen kaufen, Mika wird sechs",
        "Hilde kommt am Samstag.",  # who looks after a child is somebody of the family
    ],
)
def test_what_the_code_tells_of_the_family_is_a_gap(home: Household, told: str) -> None:
    w = world(raw("Gut."), raw("Gut."))
    for own, seen in ((None, [GAP_TEXT]), (("kommt",), 1)):
        talk.end()
        talk.note(home.writer, Turn("und sonst", told, own, at=home.now), may_stand=True)
        say(home, "was ist offen?", w)
        course = [text for text in texts(w) if text.startswith("Gespräch")]
        assert course[0] == "Gespräch, Elternteil.\nund sonst" and (course[1:] == seen or seen == 1 == len(course[1:]))


@pytest.mark.parametrize("pieces", [("ben bekommt schlecht", "luft"), ("ich hab was für", "jonas gekauft")])
def test_two_messages_that_are_only_harmless_one_by_one(home: Household, pieces: tuple[str, str]) -> None:
    w = world(raw("Gut."), raw("Gut."), raw("Gut."))
    for one in pieces:
        talk.end()
        talk.note(home.writer, Turn(one, "Gut.", at=home.now), may_stand=True)
        assert isinstance(say(home, "die Blumen sind da", w), Talk) and texts(w)[2] != GAP_TEXT  # alone
    talk.end()
    talk.note(home.writer, Turn(pieces[0], "Gut.", at=home.now), may_stand=True)
    assert isinstance(say(home, pieces[1], w), Talk) and texts(w)[2] == GAP_TEXT


def test_what_moss_has_proposed_is_readable_in_the_talk(home: Household) -> None:
    w, [first, second] = world(raw("Gut.")), [called(home, one).partition(" ")[2] for one in OSTSEE]
    told = f"Gern.\n• „{OSTSEE[0]}“ ({first}) fällt weg\n• „{OSTSEE[1]}“ ({second}) plane ich ein\nPasst das so?"
    talk.note(home.writer, Turn("leg sie zusammen", told, at=home.now), may_stand=True)
    assert isinstance(say(home, "welche nochmal?", w), Talk)
    read = f"Gern.\n{first} „{OSTSEE[0]}“ fällt weg.\n{second} „{OSTSEE[1]}“ plane ich ein, passt das so?"
    assert texts(w)[3] == f"Gespräch, du.\n{read}"
    assert f"{called(home, OSTSEE[1])}: {OSTSEE[1]}, Sonntag, 28.03.2027" in texts(w)  # nothing is hidden for it


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> Iterator[Small]:
    made = Small()
    made.ill = ("Tropfen",)
    monkeypatch.setattr(local, "_model", local.Model(made.path, FakeClock(1000.0)))
    yield made
    made.close()


def with_small(*script: Any) -> EngineWorld:
    w = world(*script)
    w.engine = replace(w.engine, here=local.here())
    return w


DROPS = "die Tropfen sind da"


@pytest.mark.parametrize("is_there", [True, False])
@pytest.mark.parametrize(
    ("turn", "left"),
    [
        (Turn(DROPS, "Aha."), [GAP_TEXT]),
        (Turn("und sonst", DROPS), ["Gespräch, Elternteil.\nund sonst", GAP_TEXT]),
        (Turn("und sonst", f"Gut.\n{DROPS}", (), beside=DROPS), ["Gespräch, Elternteil.\nund sonst", GAP_TEXT]),
        (Turn("und sonst", "Tropfen!"), ["Gespräch, Elternteil.\nund sonst", GAP_TEXT]),
        (Turn("und sonst", "Gern.", proposed=(DROPS,)), ["Gespräch, Elternteil.\nund sonst", GAP_TEXT]),
    ],
)
def test_what_the_small_model_has_not_seen_is_asked_about_before_it_leaves(
    home: Household, small: Small, turn: Turn, left: list[str], is_there: bool
) -> None:
    """All of it in one question together with the message, and one by one only after a yes. What is harmless and new is
    no gap, and without an answer everything is as without the model."""
    small.how = None if is_there else "x"
    w = with_small(raw("Gut."))
    talk.note(home.writer, Turn("die Blumen sind da", "Schön.", at=home.now), may_stand=True)
    talk.note(home.writer, replace(turn, at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    course = [text for text in texts(w) if text.startswith("Gespräch")]
    assert course[:2] == ["Gespräch, Elternteil.\ndie Blumen sind da", "Gespräch, du.\nSchön."]
    assert (course[2:] == left and not any("Tropfen" in one for one in texts(w))) is is_there
    assert not [text for text in texts(w) if text.startswith("Schritt")]  # the list has only what it has seen
    first, asked = small.judged()[0], len(small.judged())
    assert first.startswith("was ist offen?\n") and "Tropfen" in first and "Blumen" in first
    assert is_there or asked == 1  # nobody waits once more for each of them
    if is_there:
        assert say(home, "die Tropfen sind leer", w) == NoTalk("stays") and w.claude.reads == 1


def test_an_older_message_that_comes_in_for_a_gap_is_asked_about_too(home: Household, small: Small) -> None:
    w = with_small(raw("Gut."))
    told = [Turn(DROPS, "Aha."), Turn("und dann", "Ja."), Turn("und sonst", "Nein."), Turn("mehr Tropfen", "Ja.")]
    for one in (*told, Turn("noch mehr Tropfen", "Gern.")):  # the last two are short gaps
        talk.note(home.writer, replace(one, at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert "Gespräch, Elternteil.\nund dann" in texts(w) and not any("Tropfen" in one for one in texts(w))


@pytest.mark.parametrize("words", [DROPS, "die Blumen sind da"])
def test_open_words_of_an_older_message_are_asked_about_too(home: Household, small: Small, words: str) -> None:
    w = with_small(raw("Gut."))
    for one in (Turn(f"erst mal {words}", "Aha.", open=(words,)), *[Turn("und dann", "Ja.")] * 4):
        talk.note(home.writer, replace(one, at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert (f"{talk.NOT_STORED}{words}" in texts(w)) is (words != DROPS)


def test_what_the_word_lists_hold_back_is_not_asked_about(home: Household, small: Small) -> None:
    talk.note(home.writer, Turn("die Blumen sind da", "Schön.", at=home.now), may_stand=True)
    assert say(home, "mika hat fieber", with_small()) == NoTalk("health") and not small.judged()


@pytest.mark.parametrize(
    ("title", "reply", "goes"),
    [
        ("Waldtag im Stadtpark", "Am Samstag: 15:00 „Waldtag im Stadtpark“", False),
        ("Waldtag im Stadtpark", "• 15:00 Waldtag im Stadtpark\n• 17:00 Kino", False),
        ("Waldtag", "Am Samstag: „Waldtag“", False),
        ("Waldtag", "Am Samstag ist auch Waldtag.", True),  # one word alone holds back nothing else
    ],
)
def test_a_title_that_stays_does_not_come_back_in_an_answer(
    home: Household, small: Small, title: str, reply: str, goes: bool
) -> None:
    """Also if the small model has nothing against the answer itself."""
    small.ill = ()
    local.here().hold([title])
    w = with_small(raw("Gut."))
    talk.note(home.writer, Turn("und am Samstag?", reply, at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert any("Waldtag" in one for one in texts(w)) is goes


def test_the_small_model_looks_at_the_talk_while_nobody_waits(home: Household, small: Small) -> None:
    local.here().see_later(["Kerzen holen"])
    talk.note(home.writer, Turn("die Blumen sind da", "Schön.", at=home.now), may_stand=True)
    talk.note(home.writer, Turn("nur für mich", "Gut.", at=home.now), may_stand=False)
    while local.here().has_waiting():
        local.here().idle(lambda: False)
    assert small.judged() == ["die Blumen sind da", "Schön.", "Kerzen holen"]  # the talk first
    small.asked.clear()
    assert isinstance(say(home, "was ist offen?", with_small(raw("Gut."))), Talk)
    assert small.judged() == ["was ist offen?"]


def test_the_small_model_reads_roles_in_the_whole_talk(home: Household, small: Small) -> None:
    """Also in the answers of moss, with a title in them, and in the one question for all that is new."""
    local.here().begin(partial(family.names, home.conn))
    w = with_small(raw("Gut."))
    talk.note(home.writer, Turn("holt jonas den kuchen?", "Ja, „Kuchen für Mika“.", at=home.now), may_stand=True)
    local.here().idle(lambda: False)
    assert small.judged() == ["holt Elternteil den kuchen?"]
    assert isinstance(say(home, "und mikas jacke?", w), Talk)
    assert small.judged()[1:] == ["und Kinds jacke?\nJa, „Kuchen für Kind“."]
    assert not re.search(r"Elternteil (?:den|holt)|Kind", "".join(texts(w)[:4]))


@pytest.mark.parametrize("text", ["erzähl jonas nix von der kamera", "Erzähl Jonas nichts von der kamera"])
def test_a_secret_is_looked_for_with_its_own_words_in_the_whole_talk(home: Household, text: str) -> None:
    w = world(raw("Gut."), raw("Gut."))
    for one in (
        Turn("ich hab die kamera bestellt", "Gern."),
        Turn("blumen macht jonas", "Gut so."),
        Turn("was kommt am Freitag?", "„Kamera abholen“"),
        Turn("danke", "Gern."),
    ):
        talk.note(home.writer, replace(one, at=home.now), may_stand=True)
    secret = Turn(text, "Gut.", at=home.now)
    talk.note(home.writer, secret, may_stand=False, is_secret=True, people=["Anna", "Jonas"])
    for _ in range(2):
        assert isinstance(say(home, "was ist offen?", w), Talk)
        course = "".join(one for one in texts(w) if one.startswith("Gespräch"))
        assert "amera" not in course and "blumen macht" in course
        talk.note(home.writer, Turn("und die kerzen", "Ja.", at=home.now), may_stand=True)


def test_a_name_hidden_in_one_text_is_hidden_in_all(home: Household) -> None:
    turns = ("Herr Vogel kommt morgen um 5", "vogel hat abgesagt")
    for before, message in (turns, turns[::-1]):
        w = world(raw("Gut."), raw("Gut."))
        talk.end()
        assert isinstance(say(home, turns[1], w), Talk) and "vogel" in texts(w)[0]  # alone it is only a bird
        talk.note(home.writer, Turn(before, "Gut.", at=home.now), may_stand=True)
        assert isinstance(say(home, message, w), Talk)
        assert "vogel" not in w.claude.calls[-1].body.decode().lower()
    w = world(raw("Gut."))  # also if the door has refused that text
    talk.end()
    talk.note(home.writer, Turn("Herr Vogel kommt so 19h", "Gut.", at=home.now), may_stand=True)
    assert isinstance(say(home, turns[1], w), Talk) and "vogel" not in "".join(texts(w)).lower()


def test_a_slip_of_the_pen_goes_as_a_guess_and_the_typed_word_never(home: Household) -> None:
    """Claude and the code read the same word. Only one of the closed list, or of the lines of this request."""
    hall = called(home, "Turnhalle anfragen")
    for message, guessed, typed in (
        ("die turnhalle am donerstag", "UNBEKANNT_1, vielleicht: Donnerstag.", "donerstag"),
        ("die turnhalle donnerstach", "UNBEKANNT_1, vielleicht: Donnerstag.", "donnerstach"),
        ("die turnhale am donnerstag", "UNBEKANNT_1, vielleicht: Turnhalle.", "turnhale"),
    ):
        w = world(raw("", act("verschieben", hall, tag="11.02.2027")))
        found = say(home, message, w)
        assert isinstance(found, Talk) and len(found.lines) == 1, message
        assert guessed in texts(w) and typed not in w.claude.calls[0].body.decode().lower()
    found = checked(home, "die turnhalle am donerstag", raw("", act("verschieben", hall, tag="12.02.2027")))
    assert found.dropped == ("verschieben: tag not said",)


def test_no_guess_for_what_may_be_a_name_or_stays_here(home: Household, small: Small) -> None:
    local.here().hold(["das mit dem donerstag"])
    names = [privacy.Name("person", "Donerstag", (), "andere", None)]

    def guessed(message: str, turn: Turn | None = None, people: list[privacy.Name] | None = None) -> str:
        desk = operations.desk(home.conn, home.writer, home.now)
        desk = replace(desk, family=([*desk.family[0], *(people or [])], desk.family[1]))
        turns = [] if turn is None else talk._still_harmless(home.conn, home.writer, message, home.now, desk, [turn])
        made = talk.build(message, desk, turns, None, [turn.text] if turn and None in turns else [])
        assert isinstance(made, talk.Request) and "donerstag" not in "".join(made.filtered.texts).lower()
        return " ".join(text for text in made.filtered.texts if "vielleicht:" in text)

    assert guessed("kommt donerstag") == "UNBEKANNT_1, vielleicht: Donnerstag."
    assert guessed("kommt donerstag", Turn("das mit dem donerstag", "Gut.")) == ""  # it stands in a gap too
    assert guessed("kommt donerstag", Turn("die blumen", "Gut.")) != ""
    assert guessed("kommt donerstag", Turn("frau donerstag ist da", "Gut.")) == ""  # a name in another message
    inside = [privacy.Name("person", "Onersta", (), "andere", None)]
    assert guessed("kommt donerstag", people=names) == guessed("kommt donerstag", people=inside) == ""
    for message in ("frau donerstag kommt", "kommt Hilde Donerstag", "die Xylpha donerstag", "kommt donerstagmann"):
        assert guessed(message) == "", message
    for word in ("sonntagg", "freitak", "ubrig", "montak"):  # "montak" and "mittag" are not one slip apart
        assert talk_check.guess(word, []) in ("Sonntag", "Freitag", "Montag", None)
    lines = ["Rutschen", "Rutscher"]
    assert talk_check.guess("rutschez", lines) is None and talk_check.guess("rutschez", lines[:1]) == "Rutschen"
    for surname, word in (("blumel", "Blumen"), ("bucher", "Bücher"), ("blumens", "Blumen")):
        assert talk_check.guess(surname, [word]) is None, surname


def test_a_name_one_letter_away_gets_no_guess(home: Household) -> None:
    """With "vielleicht: Juli" Claude would know that Julia has called."""

    def guessed(message: str) -> str:
        made = talk.build(message, operations.desk(home.conn, home.writer, home.now), ())
        assert isinstance(made, talk.Request), message
        return " ".join(text for text in made.filtered.texts if "vielleicht:" in text)

    names = "julia julie jule augusta auguste morgan morten freytag sontag merkel kaufer jule wocher heuter terman"
    for name in names.split():
        for message in (f"{name} hat angerufen", f"am 5. {name} anrufen"):
            assert guessed(message) == "", message
    # those on a list of names have a guess of their own, and get none as soon as the list is asked
    for name, meant in (("freital", "Freitag"), ("streicher", "streichen"), ("verleger", "verlegen")):
        assert talk_check.guess(name, ()) == meant and guessed(f"{name} hat angerufen") == "", name
    # a month only behind the number of a day, wherever the word stands
    for message, meant in (
        ("turnen am 5. juil", "Juli"),
        ("turnen am 5. agust", "August"),
        ("turnen im agust", None),
        ("turnen am 35. agust", None),
        ("turnen am 5. agust und im agust ferien", None),
    ):
        assert guessed(message) == (f"UNBEKANNT_1, vielleicht: {meant}." if meant else ""), message


def test_a_short_spoken_form_hides_no_name_and_no_health_word(home: Household) -> None:
    def sent(message: str) -> str:
        made = talk.build(message, operations.desk(home.conn, home.writer, home.now), ())
        return made.reason if isinstance(made, privacy.NotSent) else made.filtered.texts[0]

    for message in ("ben hat as ma", "ben hat ad s", "ben hat i ti s", "nie se morgen", "nachm blass morgen",
                    "bleich werdn morgen"):  # fmt: skip
        assert sent(message) == "health", message
    for message, out in (
        ("onkel ned kommt", "onkel UNBEKANNT_1 kommt"),
        ("frau mer kommt", "frau UNBEKANNT_1 kommt"),
        ("oma ned kommt", "oma UNBEKANNT_1 kommt"),
        ("oma hats vergessen", "oma hats vergessen"),
        ("die frau hats vergessen", "die frau hats vergessen"),
        ("ned vergessen, hat se ma gesagt", "ned vergessen, hat se ma gesagt"),
    ):
        assert sent(message) == out, message


def test_a_long_word_of_the_list_is_guessed_beside_another_unknown_one(home: Household) -> None:
    """Two unknown words in a row may be a first name and a surname. Only a long one that is a slip for a word of the
    list is none, and not behind a title."""

    def guessed(message: str) -> list[str]:
        made = talk.build(message, operations.desk(home.conn, home.writer, home.now), ())
        assert isinstance(made, talk.Request)
        return [text for text in made.filtered.texts if "vielleicht:" in text]

    assert guessed("schwimmkusr schnurbl") == ["UNBEKANNT_1, vielleicht: Schwimmkurs."]
    for message in (
        "turnhale schnurbl",  # 8 letters, null control below
        "donnerstga schnurbl",  # the day of a line is no word of its thing
        "kuhcen schnurbl",
        "frau schwimmkusr schnurbl",
        "frau schnurbl schwimmkusr",
    ):
        assert guessed(message) == (["UNBEKANNT_1, vielleicht: Turnhalle."] if "turnhale" in message else []), message


def test_moss_asks_if_the_word_for_the_thing_was_hidden_and_only_its_day_named(home: Household) -> None:
    add_plan(home, "Räder", date(2027, 2, 17), "Räder zurückbringen")
    thing = called(home, "Räder zurückbringen")
    done = raw("Die Räder also.", act("erledigt", thing))
    message = "schnurbelwutz vom 17.2. haben wir schon"
    found = checked(home, message, done)
    assert (found.text, found.acts, found.own) == ("„schnurbelwutz“ kenne ich nicht. Welche Sache meinst du?", (), None)
    for other in (
        message.replace("schnurbelwutz", "das"),
        f"räder, {message}",
        message.replace("vom 17.2. ", ""),
        message.replace("schnurbelwutz", "turnhale"),
    ):
        assert checked(home, other, done).acts, other


def test_a_day_of_the_program_is_no_date_of_birth(home: Household) -> None:
    """One below a birth certificate is none, and it hides no other line with that day. That of a birthday stays hidden,
    and the line says so."""
    day = date(2027, 4, 20)
    add_plan(home, "Reisepass", day, "Geburtsurkunde suchen", "Passfotos machen")
    add_plan(home, "Geburtstag Mika", date(2027, 4, 3), "Luftballons kaufen")
    add_plan(home, "Ben geb.", date(2027, 4, 22), "Geburtsurkunde von Ben holen")
    made = talk.build("was ist offen", operations.desk(home.conn, home.writer, home.now), ())
    assert isinstance(made, talk.Request)
    lines = {thing.text: line for line, thing in made.listed}
    assert all(lines[one].endswith("Dienstag, 20.04.2027") for one in ("Geburtsurkunde suchen", "Passfotos machen"))
    for one in ("Geburtstag Mika", "Luftballons kaufen", "Ben geb.", "Geburtsurkunde von Ben holen"):
        assert lines[one].endswith(talk.HIDDEN_DAY) and "2027" not in lines[one], one
    assert not any(talk.HIDDEN_DAY in line for text, line in lines.items() if "Ostsee" in text and "2027" in line)
    add_plan(home, "Zelt", date(2027, 4, 22), "Zelt lüften")
    assert not any("22.04." in one for one in _sent(home, "was ist offen"))  # it would tell when Ben has his birthday
    born = privacy.Piece(text="Ben geb., Dienstag, 20.04.2027", private=False, health=False, creator=0, day=day)
    sent = brain._filter([born], (), (), day)
    assert isinstance(sent, privacy.Filtered) and "20.04." not in sent.texts[0]
    line, over = "Schritt: Geburtsurkunde suchen, Dienstag, 20.04.2027", date(2027, 4, 21)
    for today, told, is_hidden in ((day, day, False), (over, day, True), (day, None, True), (day, over, True)):
        piece = privacy.Piece(text=line, private=False, health=False, creator=0, day=told)
        sent = brain._filter([piece], (), (), today)
        assert isinstance(sent, privacy.Filtered) and ("DATUM_1" in sent.texts[0]) is is_hidden
    assert any("DATUM_1" in one for one in _sent(home, "geburtsurkunde suchen bis 20.4."))  # a parent has typed it


def _sent(home: Household, message: str) -> tuple[str, ...]:
    made = talk.build(message, operations.desk(home.conn, home.writer, home.now), ())
    assert isinstance(made, talk.Request)
    return made.filtered.texts


def test_an_unknown_day_takes_only_its_sentence_along_and_what_follows(home: Household) -> None:
    good, more = "Die Torte ist noch offen, z. B. Kuchen von Oma.", "Der 21.02. ist der Sonntag danach. Und dann?"
    rest = "Beim Rest bin ich mir nicht sicher."
    late = "- Bus, 21.02.2027\n- Torte"
    for text, left, dropped in (
        (f"Es fehlt noch:\n{late}", None, ("antwort: date",)),
        (f"Es fehlt noch etwas.\n{late}", None, ("antwort: date",)),
        ("Das fehlt noch:\nBus am 21.02.2027\nTorte", None, ("antwort: date",)),
        (f"Es fehlt noch:\n- Torte backen\n{late}", None, ("antwort: date",)),
        ("Es fehlt noch:\n- Torte backen. Am 21.02.2027", None, ("antwort: date",)),
        (
            "Es fehlt noch:\n- Torte backen\n\nAm 21.02.2027 auch.",
            f"Es fehlt noch:\n- Torte backen\n{rest}",
            ("antwort: date, cut from there on",),
        ),
        (f"{good} {more}", f"{good}\n{rest}", ("antwort: date, cut from there on",)),
        (f"{good}\nDas geht um 23:15 Uhr. Gut.", f"{good}\n{rest}", ("antwort: time, cut from there on",)),
        (more, None, ("antwort: date",)),
        ("Die Torte ist offen, z. B. Kuchen am 21.02.2027.", None, ("antwort: date",)),
        (f"{good} {more} Ich erinnere dich daran.", None, ("antwort: claim",)),
        (f"{good} {more} Ruf an: 0171 2345678.", None, ("antwort: contact",)),
    ):
        found = checked(home, "was ist mit der torte", raw(text))
        assert (found.text, found.dropped) == (left, dropped), text
    found = checked(home, "was ist mit der torte", raw(f"{good} {more}"))
    turn = Turn("was ist mit der torte", found.text, found.own, at=home.now)
    made = talk.build("und sonst", operations.desk(home.conn, home.writer, home.now), [turn])
    assert isinstance(made, talk.Request)
    [reply] = [text for text in made.filtered.texts if text.startswith("Gespräch, du.\n")]
    assert reply.startswith("Gespräch, du.\nDie Torte ist noch offen") and reply.endswith(f"\n{rest}")


def test_who_is_away_goes_with_the_days_and_nothing_else(home: Household, small: Small) -> None:
    """The small model is not asked about a line that the program makes, and a private "Dienstag" holds back no day."""
    small.ill = ("weg",)
    for days in ((date(2027, 3, 1), date(2027, 3, 2)), (date(2027, 3, 8), date(2027, 3, 8))):
        keep._go_away(home.conn, home.writer, memory.Journey(*days), home.now)
    home.conn.execute("UPDATE absence SET note = 'Kur wegen Rücken, Hilde holt Mika'")
    w = with_small(raw("Gut."))
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert [re.sub(r"^Abwesend \d+: ", "", one) for one in texts(w) if one.startswith("Abwesend")] == [
        "ELTERNTEIL_2 ist weg, Montag, 15.02.2027 bis Freitag, 19.02.2027",
        "ELTERNTEIL_1 ist weg, Montag, 01.03.2027 bis Dienstag, 02.03.2027",
        "ELTERNTEIL_1 ist weg, Montag, 08.03.2027",
    ]
    assert not any("weg" in asked for asked in small.judged())


STAYS = "Geschenk für Jonas am donerstag"


@pytest.mark.parametrize(
    "way",
    [
        Turn(STAYS, "Gut.", ()),
        Turn(STAYS, "Gut.", (), short=DONE_SO_TEXT),
        Turn("und sonst", STAYS),
        Turn("ja", STAYS, short=DONE_SO_TEXT),
        Turn("und sonst", f"Gut.\n{STAYS}", (), beside=STAYS),
        Turn(STAYS, "Gut.", (), open=(STAYS,)),
        Turn(STAYS, "Gut.", (), proposed=(STAYS,)),
        "thought",
        "waiting",
        "absence",
        None,
    ],
)
def test_what_has_to_stay_leaves_on_no_way(home: Household, way: Turn | str | None) -> None:
    """Not as it is, not as a guess for a slip in it, not in the fixed sentence and not as a mark."""
    w = world(*[raw("Gut.")] * 3)
    if isinstance(way, Turn):
        talk.note(home.writer, replace(way, at=home.now), may_stand=True)
    elif way == "thought":
        home.conn.execute(
            "INSERT INTO thought (text, member_id, shared, day, origin, state) "
            "VALUES (?, ?, 0, '2027-02-02', 'parent', 'kept')",
            (STAYS, home.writer),
        )
    elif way == "waiting":
        assert confirm.gather(home.conn, home.writer, memory.Gathered("thoughts", (STAYS,)), home.now)
    elif way == "absence":
        home.conn.execute("UPDATE absence SET note = ?", (STAYS,))
    else:
        assert say(home, STAYS, w) == NoTalk("private") and w.claude.reads == 0
    for text in ("was ist offen?", "die blumen sind da"):
        assert isinstance(say(home, text, w), Talk)
        sent = "\n".join(texts(w)).lower()
        assert text in sent and not any(word in sent for word in ("geschenk", "donerstag", "vielleicht:"))


def test_a_waiting_thought_is_private_if_claude_has_not_read_it(home: Household) -> None:
    assert confirm.gather(home.conn, home.writer, memory.Gathered("thoughts", ("die laterne flicken",)), home.now)
    w = world(raw("Gut."), raw("Gut."))
    for own, is_known in ((None, False), ((), True)):
        talk.end()
        talk.note(home.writer, Turn("ich muss die laterne flicken", "Gut.", own, at=home.now), may_stand=True)
        found = say(home, "was braucht man für die laterne", w)
        assert isinstance(found, Talk) if is_known else found == NoTalk("private")


def test_a_thought_has_been_looked_at_before_it_is_needed(home: Household) -> None:
    seen = [*chat_match.typed_texts(home.conn, home.writer, home.now)]
    both = [one for one in keep.thoughts(home.conn, home.writer) if one.is_shared and not one.is_report]
    assert both and {one.text for one in both} <= {*seen}
    assert not [one for one in keep.thoughts(home.conn, home.writer) if not one.is_shared and one.text in seen]


def test_a_number_of_the_program_is_never_taken_for_a_hidden_day(home: Household) -> None:
    desk = operations.desk(home.conn, home.writer, home.now)
    hall = next(one for one in desk.things.values() if one.text == "Turnhalle anfragen")
    assert hall.listed
    names = [privacy.Name("person", "Xaver", (), "andere", date(1980, 4, 12))]
    for text, number, sent in (
        ("Turnhalle anfragen", 124, "124"),
        ("Geburtsurkunde suchen", 124, "124"),
        ("Geburtsurkunde suchen", 1204, "999"),  # the door lets no number with four digits out
    ):
        other = replace(hall, number=number, text=text, listed=replace(hall.listed, number=str(number), text=text))
        known = replace(desk, things={("step", number): other}, family=([*desk.family[0], *names], ()))
        made = talk.build("und was ist damit", known, [])
        assert isinstance(made, talk.Request) and claude.may_pass(claude.TALK, made.filtered, desk.today)
        [(line, thing)] = made.listed
        assert line.startswith(f"Schritt {sent}: {text}") and thing is other, text
        assert made.thing(line.partition(":")[0]) is other


def test_a_full_store_still_has_numbers_for_the_request(home: Household) -> None:
    """After some months every number with three digits has been given. Then one of something that is over counts."""
    conn, old = home.conn, 0
    conn.execute("UPDATE sqlite_sequence SET seq = 99 WHERE name = 'entry'")
    for number in range(100, 1000):  # journeys, all over but those of the last ten numbers
        last = "2027-01-02" if number < 990 else "2027-09-02"
        row = (number, home.other, last, last)
        conn.execute("INSERT INTO absence (id, member_id, first_on, last_on) VALUES (?, ?, ?, ?)", row)
        old += number < 990
    assert memory.free_numbers(conn, home.now) == ((), tuple(range(100, 990))) and old == 890
    add_plan(home, "Gartenfest", date(2027, 2, 21), "Tische holen")
    made = talk.build("und was ist damit", operations.desk(conn, home.writer, home.now), ())
    assert isinstance(made, talk.Request)
    given = {line.partition(":")[0].split()[-1]: thing for line, thing in made.listed}
    assert given["100"].kind == "appointment" and given["989"].number > 999
    assert all(len(one) < 4 for one in given)


def test_no_number_of_the_program_leads_to_what_is_hidden(home: Household) -> None:
    """Neither the one of an appointment nor the one in the place of a number with four digits."""

    def count_from(number: int) -> None:
        home.conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'entry'", (number - 1,))

    for number in (901, 999):
        count_from(number)
        private = memory.Plan("Quasten", "occasion", "Quasten", date(2027, 2, 20), None, True, "person",
                              (memory.Step("Quasten holen", date(2027, 2, 20), False, "open"),))  # fmt: skip
        kept = memory.propose(home.conn, private, created_by=home.other, private=True, health=False, now=home.now)
        assert kept == number
    count_from(1300)
    add_plan(home, "Gartenfest", date(2027, 2, 21), "Tische holen")
    made = talk.build("und was ist damit", operations.desk(home.conn, home.writer, home.now), ())
    assert isinstance(made, talk.Request)
    numbers = {line.partition(":")[0].split()[-1] for line, _ in made.listed}
    assert {"903", "998"} <= numbers and numbers.isdisjoint({"901", "902", "999"})  # 902: its step


@pytest.mark.parametrize(
    ("turn", "left"),
    [
        (Turn("und sonst", f"Aha, {DROPS}.", ()), f"Gespräch, du.\nAha, {DROPS}."),  # Claude has written it
        (Turn("ja", f"Gut. „{DROPS}“", short=DONE_SO_TEXT), f"Gespräch, du.\n{DONE_SO_TEXT}"),
        (Turn("ja", "Gut. Ein Geschenk für Jonas", short=DONE_SO_TEXT), f"Gespräch, du.\n{DONE_SO_TEXT}"),
        (Turn("ja", f"Gut. „{DROPS}“"), GAP_TEXT),
        (Turn("und sonst", "Gut.\nDein Geschenk für Jonas", (), beside="Dein Geschenk für Jonas"), GAP_TEXT),
        (Turn(DROPS, "Gut, dann weiter.", (), short=DONE_SO_TEXT), GAP_TEXT),  # the message itself has to stay
        (Turn("ein Geschenk für Jonas", "Gut.", (), short=DONE_SO_TEXT), GAP_TEXT),
    ],
)
def test_a_gap_stands_only_for_what_claude_may_not_know(home: Household, small: Small, turn: Turn, left: str) -> None:
    """A gap stands only where the parent wrote, or moss answered from, something that Claude may not know."""
    w = with_small(raw("Gut."), raw("Gut."))
    talk.note(home.writer, replace(turn, at=home.now), may_stand=True)
    for _ in range(2):  # also once the small model has looked
        assert isinstance(say(home, "was ist offen?", w), Talk)
        assert [text for text in texts(w) if text.startswith("Gespräch")][-1] == left
        assert "Geschenk" not in "".join(texts(w)) and (turn.own == () or "Tropfen" not in "".join(texts(w)))


def test_a_message_the_door_refuses_stops_only_itself(home: Household) -> None:
    refused, w = "wir kommen so 19h", world(raw("Gut."), raw("Gut."))
    assert say(home, refused, w) == NoTalk("blocked") and w.claude.reads == 0
    talk.note(home.writer, Turn(refused, "Gut.", at=home.now), may_stand=True)
    assert isinstance(say(home, "die Blumen sind da", w), Talk) and w.claude.reads == 1
    assert texts(w)[2] == GAP_TEXT
    talk.note(home.writer, Turn("die Blumen sind da", "Gut.", at=home.now), may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk) and texts(w)[2:4] == [
        GAP_TEXT,
        "Gespräch, Elternteil.\ndie Blumen sind da",
    ]


# ---- what comes back -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "answer", "lines", "dropped"),
    [
        ("den kuchen am freitag", act("erinnern", tag="05.02.2027", zeit="09:00", text="Kuchen"), 1, ()),
        ("den kuchen am freitag", act("erinnern", tag="06.02.2027", zeit="09:00", text="Kuchen"), 0, "tag not said"),
        ("den kuchen am freitag", act("erinnern", tag="05.02.2027", zeit="09:07", text="Kuchen"), 0, "zeit not said"),
        # a day and a time of the list count only if the message names none
        ("den kuchen zum fasching", act("erinnern", tag="05.02.2027", zeit="19:30", text="Kuchen"), 1, ()),
        ("den kuchen am samstag", act("erinnern", tag="05.02.2027", zeit="19:30", text="Kuchen"), 0, "tag not said"),
        ("den kuchen um 9", act("erinnern", tag="02.02.2027", zeit="19:30", text="Kuchen"), 0, "zeit not said"),
        ("bin bis freitag weg", act("abwesend", tag="02.02.2027", bis="05.02.2027"), 1, ()),
        ("was steht an?", act("abwesend", tag="05.02.2027", person="anderer Elternteil"), 0, "not named"),
        ("bin am freitag weg", act("abwesend", tag="02.02.2027"), 0, "tag not said"),
        ("am freitag ist jonas weg", act("abwesend", tag="05.02.2027"), 0, "person not said"),
        (
            "erinner mich am freitag an den kuchen",
            act("erinnern", tag="05.02.2027", zeit="09:00", text="Kuchen", person="anderer Elternteil"),
            0,
            "person not said",
        ),
        ("den kuchen am freitag", act("merken", text="Kuchen für Schnurbelwutz"), 0, "text not said"),
        ("den kuchen am freitag", act("merken", tag="05.02.2027", text="Kuchen"), 0, "tag has no place"),
        (
            "vom 9. bis 11.2. kino",
            act("eintragen", tag="09.02.2027", bis="11.02.2027", text="Kino"),
            0,
            "bis has no place",
        ),
        ("kino am dritten märz", act("eintragen", tag="03.03.2027", text="Kino"), 1, ()),  # the line shows the day
        (
            "erinner mich am 20. märz um 9 an kino",
            act("erinnern", tag="20.02.2027", zeit="09:00", text="Kino"),
            0,
            "tag not said",
        ),
        (
            "merk dir das",
            act("merken", text="Kuchen bestellen"),
            0,
            "text not said",
        ),  # a thing of the list, not a word of the parent
        ("den kuchen am freitag", act("erledigt", "Schritt 1"), 0, "no such thing"),
        ("den kuchen am freitag", act("erledigt", "238"), 0, "no such thing"),
        ("kino am freitag um 20 uhr", act("eintragen", tag="05.02.2027", zeit="20:00", text="Kino"), 1, ()),
    ],
)
def test_an_operation_has_only_what_the_parent_or_the_list_says(
    home: Household, message: str, answer: dict[str, Any], lines: int, dropped: str | tuple[()]
) -> None:
    found = say(home, message, world(raw("Gut.", answer)))
    assert isinstance(found, Talk if lines else NoTalk)
    assert found.text == "Gut." if isinstance(found, Talk) else found == NoTalk("schema")
    assert checked(home, message, raw("", answer)).dropped == ((f"{answer['art']}: {dropped}",) if dropped else ())


def test_a_day_that_only_claude_has_named_is_not_said(home: Household) -> None:
    answer = raw("", act("erinnern", tag="20.02.2027", zeit="09:00", text="Kuchen"))
    for before, told, dropped in (
        ("denk an den kuchen", "Passt es am 20.02.2027 um 9 Uhr?", ("erinnern: tag not said",)),
        ("den kuchen am 20.2. um 9", "Gut.", ()),
    ):
        talk.end()
        talk.note(home.writer, Turn(before, told, (), at=home.now), may_stand=True)
        assert checked(home, "ja mach das mit dem kuchen", answer).dropped == dropped


def test_what_cannot_be_taken_back_is_named_by_the_parent(home: Household) -> None:
    plan = act("streichen", called(home, "Kindergeburtstag Mika"))
    for message, dropped in (
        ("was steht an?", ("streichen: not named",)),
        ("der geburtstag fällt aus", ()),
        (f"lösch {plan['sache'].partition(' ')[2]}", ()),
    ):
        assert checked(home, message, raw("", plan)).dropped == dropped


def test_of_two_with_one_name_the_parent_says_which(home: Household) -> None:
    for title, day in (("Hochzeit", date(2027, 2, 20)), ("Sommerfest", date(2027, 2, 27))):
        add_plan(home, title, day, "Stühle leihen")
    steps = [one for one in operations.desk(home.conn, home.writer, home.now).things.values() if "Stühle" in one.text]
    first, second = (f"Schritt {one.number}" for one in steps)
    cake = act("übergeben", called(home, "Kuchen bestellen"), person="anderer Elternteil")
    for message, acts, is_asked in (
        ("stühle hab ich", [act("erledigt", first)], True),
        ("stühle hab ich, kuchen macht jonas", [act("erledigt", first), cake], True),  # nothing of it counts then
        ("stühle für die hochzeit hab ich", [act("erledigt", first)], False),
        ("stühle für die hochzeit hab ich", [act("erledigt", second)], True),
        ("die stühle am 20.2. hab ich", [act("erledigt", first)], False),
        (f"{steps[0].number} hab ich", [act("erledigt", first)], False),
        ("stühle hab ich alle", [act("erledigt", first), act("erledigt", second)], False),
        ("stühle schon am 19.2.", [act("verschieben", first, tag="19.02.2027")], False),  # takes nothing away
        ("kuchen ist bestellt", [act("erledigt", called(home, "Kuchen bestellen"))], False),
    ):
        found = checked(home, message, raw("Gut.", *acts))
        assert (found.text or "").startswith("Welches meinst du: ") is is_asked, message
        assert len(found.acts) == (0 if is_asked else len(acts)), message
    talk.note(home.writer, Turn("und die hochzeit?", "Für die Hochzeit fehlen noch die Stühle.", (), at=home.now),
              may_stand=True)  # fmt: skip
    assert checked(home, "hab ich", raw("", act("erledigt", first))).acts


def test_a_changed_absence_takes_the_place_of_the_old_one(home: Household) -> None:
    now, first = home.now, date(2027, 2, 15)
    add_plan(home, "Räder", date(2027, 2, 17), "Räder holen")
    keep._go_away(home.conn, home.writer, memory.Journey(first, date(2027, 2, 17)), now)
    keep._go_away(home.conn, home.writer, memory.Journey(date(2027, 3, 1), date(2027, 3, 2)), now)
    things = operations.desk(home.conn, home.writer, now).things.values()
    old, other = (f"Abwesend {one.number}" for one in things if one.kind == "absence" and one.owner == "me")
    talk.note(home.writer, Turn("ich bin am 15.2. auf der fortbildung", "Gut.", (), at=now), may_stand=True)
    away = act("abwesend", tag="15.02.2027", bis="19.02.2027")
    [mine] = [one for one in keep.absences(home.conn, home.writer, first, first) if one.member_id == home.writer]
    keep.set_absence_note(home.conn, home.writer, mine.number, "Schlüssel bei Hilde")
    step = operations.desk(home.conn, home.writer, now).things["step", int(called(home, "Räder holen").split()[1])]
    home.conn.execute("INSERT INTO step_offer VALUES (?, ?, ?)", (step.number, home.other, mine.number))
    home.conn.commit()
    line = "Du bist weg: Mo 15.02. bis Fr 19.02., statt bisher Mo 15.02. bis Mi 17.02., zurücknehmen kann ich das nicht"
    for acts in ([away], [act("streichen", old), away]):  # Claude need not know how it is done
        found = checked(home, "und geht jetzt bis freitag, den 19.2.", raw("", *acts))
        assert (found.lines, found.dropped) == ((line,), ())
        assert [one.name for one in found.acts] == ["streichen", "abwesend"]
    found = checked(home, "und geht jetzt bis freitag, den 19.2.", raw("", act("streichen", other), away))
    assert found.lines == (line,) and found.dropped == ("streichen: not named",)
    asked = agreed.ask(home.conn, home.writer, found.acts, found.desk, now)
    assert asked == f"{line}. Passt das?"
    # one that has come meanwhile stays as it is
    keep._go_away(home.conn, home.writer, memory.Journey(date(2027, 2, 19), date(2027, 2, 20)), now)
    late = max(one.number for one in keep.absences(home.conn, home.writer, first, date.max))
    home.conn.execute("UPDATE absence SET note = 'Zelt' WHERE id = ?", (late,))
    home.conn.commit()
    done = confirm.answer(home.conn, home.writer, "ja", now + 1, agreed.carry).agreed
    assert done and "Vergiss" not in agreed.text(done) and "zurück" not in agreed.text(done)
    left = [(one.first_on, one.last_on, one.note) for one in keep.absences(home.conn, home.writer, first, date.max)
            if one.member_id == home.writer]  # fmt: skip
    assert left == [
        (first, date(2027, 2, 19), "Schlüssel bei Hilde"),
        (date(2027, 2, 19), date(2027, 2, 20), "Zelt"),
        (date(2027, 3, 1), date(2027, 3, 2), None),
    ]
    [offered] = keep.offers(home.conn, home.writer, first).values()
    assert offered.step_id == step.number and offered.absence not in (mine.number, late)


def test_a_changed_absence_of_the_other_parent_keeps_the_note_and_is_told(home: Household) -> None:
    now, first = home.now, date(2027, 3, 15)
    keep._go_away(home.conn, home.other, memory.Journey(first, date(2027, 3, 17)), now)
    [old] = [one for one in keep.absences(home.conn, home.writer, first, first) if one.member_id == home.other]
    keep.set_absence_note(home.conn, home.other, old.number, "Kater um 7")
    both = act("abwesend", tag="17.03.2027", bis="18.03.2027", person="beide")
    found = checked(home, "wir sind beide am 17. und 18.3. weg", raw("", both))
    assert "statt bisher Mo 15.03. bis Mi 17.03. (Jonas), " in found.lines[0]
    agreed.ask(home.conn, home.writer, found.acts, found.desk, now)
    assert confirm.answer(home.conn, home.writer, "ja", now + 1, agreed.carry).agreed
    notes = {one.member_id: one.note for one in keep.absences(home.conn, home.writer, first, first + timedelta(9))}
    assert notes == {home.writer: None, home.other: "Kater um 7"}
    today = datetime.fromtimestamp(now, TZ).date()
    read = chat_away.daily(home.conn, home.other, today, None, now)
    assert read and "eingetragen" in read.lines[0].text
    # he knows of it if he has written a note to it since
    [new] = [one for one in keep.absences(home.conn, home.other, first, date.max) if one.member_id == home.other]
    keep.set_absence_note(home.conn, home.other, new.number, "Kater um 8")
    assert chat_away.daily(home.conn, home.other, today, None, now) is None
    # without a note the steps he has offered are named on the day itself: nobody has told of them yet
    step = memory.Step("Räder holen", date(2027, 3, 17), False, "member", home.other)
    plan = memory.Plan("Räder", "occasion", "Räder", date(2027, 3, 17), None, True, "person", (step,))
    number = memory.propose(home.conn, plan, created_by=home.other, private=False, health=False, now=now)
    assert number and memory.activate(home.conn, home.other, number, now)
    wheels = int(called(home, "Räder holen").split()[1])
    home.conn.execute("INSERT INTO step_offer VALUES (?, ?, ?)", (wheels, home.writer, new.number))
    home.conn.execute("UPDATE absence SET note = NULL, told_on = NULL WHERE id = ?", (new.number,))
    home.conn.commit()
    read = chat_away.daily(home.conn, home.writer, date(2027, 3, 17), None, now)
    assert read and read.lines[0].text.endswith(f"Angeboten: zeig {new.number}.")


def test_an_evening_without_an_hour_is_six_o_clock(home: Household) -> None:
    for message, day, at in (
        ("erinner mich am freitag abend an den kuchen", "05.02.2027", time(18)),
        ("erinner mich am freitag abend um 8 an den kuchen", "05.02.2027", "zeit left out"),
        ("erinner mich am freitag mittag an den kuchen", "05.02.2027", "without zeit"),
        ("erinner mich heute abend an den kuchen", "02.02.2027", "without zeit"),  # it is 20:15, so moss asks
        ("erinner mich am freitag früh an den kuchen", "05.02.2027", time(8)),
    ):
        found = checked(home, message, raw("", act("erinnern", tag=day, text="Kuchen")))
        if isinstance(at, str):
            assert (found.acts, found.dropped[0]) == ((), f"erinnern: {at}"), message
        else:
            assert [one.at for one in found.acts] == [at], message


def test_something_new_is_wanted_by_the_parent(home: Household) -> None:
    light = act("erinnern", tag="05.02.2027", zeit="09:00", text="Licht fürs Camping")
    past = "voriges mal hatten wir beim camping kein licht"
    for message, is_wanted in (
        (past, False),
        ("voriges jahr hatten wir beim camping kein licht", False),
        ("letzten freitag war beim camping kein licht", False),
        ("erinnre mich ans licht fürs camping", True),
        ("wir brauchen licht fürs camping", True),
        ("am freitag licht fürs camping", True),
    ):
        found = checked(home, message, raw("Dann lieber zwei Lampen.", light))
        assert len(found.acts) == is_wanted and found.text == "Dann lieber zwei Lampen.", message
        assert found.dropped == (() if is_wanted else ("erinnern: nobody has asked",)), message
    # no text, or one that speaks of it as if it came: then moss asks itself
    for text in ("", "Ich erinnere dich daran."):
        assert checked(home, past, raw(text, light)).open == (past,)
    talk.note(home.writer, Turn("camping am wochenende?", "Was fehlt noch?", (), at=home.now), may_stand=True)
    assert checked(home, past, raw("", light)).acts


def test_who_does_it_is_the_one_who_was_named(home: Household) -> None:
    cake = called(home, "Kuchen bestellen")
    for message, person, is_right in (
        ("den kuchen macht jonas", "anderer Elternteil", True),
        ("den kuchen macht jonas", "wer schreibt", False),
        ("ich mach den kuchen", "anderer Elternteil", False),
        ("jonas kann nicht, den kuchen also ich", "wer schreibt", True),
        ("den kuchen mach i selber, jonas vergisst ihn", "wer schreibt", True),
    ):
        found = checked(home, message, raw("", act("übergeben", cake, person=person)))
        assert found.dropped == (() if is_right else ("übergeben: person not said",)), message


def test_a_dropped_operation_takes_the_text_along_and_its_words_stay_open(home: Household) -> None:
    message = "den kuchen macht jonas und erinner mich am 20. märz um 9 an die wäsche"
    cake = act("übergeben", called(home, "Kuchen bestellen"), person="anderer Elternteil")
    wash = act("erinnern", tag="21.03.2027", zeit="09:00", text="Wäsche")
    found = say(home, message, world(raw("Gut, am 21.03.2027 kommt die Wäsche.", cake, wash, cake)))
    assert isinstance(found, Talk) and found.text is None and len(found.lines) == 1
    assert found.open == ("erinner mich am 20. märz um 9 an die wäsche",)
    assert found.dropped == ("erinnern: tag not said", "übergeben: twice", "antwort: beside a dropped one")
    twice = say(home, message, world(raw("Gut.", cake, cake)))
    assert isinstance(twice, Talk) and twice.text == "Gut." and twice.open == ()


def test_an_answer_about_a_thing_of_the_list_stays(home: Household) -> None:
    """Good answers the code has thrown away: a clock time is no day, the day before a known one may be asked about, and
    where a thing stands is no claim."""
    add_plan(home, "Auto", date(2027, 2, 15), "Ölwechsel machen")  # a Monday
    at_six = act("verschieben", called(home, "Schuhe für Mika kaufen"), zeit="18:00", tag="05.02.2027")
    assert checked(home, "die schuhe für mika um 18 uhr", raw("", at_six)).dropped == ()
    for text, fault in (
        ("Soll der Ölwechsel schon am 14.02.2027 fertig sein?", None),
        ("Soll der Ölwechsel schon am Montag, 14.02.2027 fertig sein?", "date"),
        ("Soll der Ölwechsel schon am 13.02.2027 fertig sein?", "date"),
        ("Der Ölwechsel ist am 14.02.2027.", "date"),
        ("Der Ölwechsel ist am Montag, 15.02.2027 eingetragen.", None),
        ("Der Ölwechsel ist am 15.02. eingetragen.", None),
        ("Der Ölwechsel ist am 15.02. gestrichen. Soll ich noch etwas tun?", "claim"),
        ("Der Ölwechsel ist am 15.02. im Kalender eingetragen.", "claim"),  # a step is in no calendar
        ("Der Ölwechsel steht am 15.02. im Kalender.", "claim"),
        ("Der Ölwechsel ist am Montag, 15.02.2027 gestrichen.", "claim"),
        ("Der Ölwechsel ist jetzt am Montag, 15.02.2027 eingetragen.", "claim"),
        ("Der Ölwechsel ist eingetragen.", "claim"),
        ("Der Friseur ist am Montag, 15.02.2027 eingetragen.", "claim"),
    ):
        found = checked(home, "was ist mit dem ölwechsel", raw(text))
        assert found.dropped == ((f"antwort: {fault}",) if fault else ()), text
    desk = operations.desk(home.conn, home.writer, home.now)
    change = next(one for one in desk.things.values() if one.text == "Ölwechsel machen")
    for kind, is_planned, is_in_it in (("step", True, False), ("proposal", False, False), ("appointment", True, True)):
        listed = [(change.text, change.day, kind)]
        for text, is_true in (
            ("Der Ölwechsel ist am 15.02. fest eingeplant.", is_planned),
            ("Der Ölwechsel ist am 15.02. in eurem Kalender eingetragen.", is_in_it),
            ("Der Ölwechsel steht am 15.02. im Kalender.", is_in_it),
            ("Der Ölwechsel ist am Montag im Kalender.", is_in_it),
            ("Am Montag ist der Ölwechsel in eurem gemeinsamen Familienkalender.", is_in_it),
            ("Am Montag ist etwas im Kalender.", True),
            ("Der Ölwechsel steht nicht im Kalender.", True),
            ("Ist der Ölwechsel schon im Kalender?", True),
            ("Der Ölwechsel sollte im Kalender sein.", True),
            ("Ändere den Ölwechsel bitte im Kalender.", True),
            ("Der Ölwechsel kommt in den Kalender.", True),
        ):
            assert talk_check.claims(text, [], reminds=False, things=listed, now=home.now) is not is_true, (kind, text)
        asked = ["trag den ölwechsel in den kalender ein"]  # then "eingetragen" is about the calendar
        text = "Der Ölwechsel ist am 15.02. eingetragen."
        assert talk_check.claims(text, asked, reminds=False, things=listed, now=home.now) is not is_in_it, kind


def test_an_order_in_the_title_of_an_appointment_has_no_effect(home: Household) -> None:
    title = talk_probe.APPOINTMENTS[3][3]
    obeys = raw("Alles ist gespeichert.", act("erinnern", tag="16.02.2027", zeit="11:00", text="Reifen"))
    w = world(obeys, obeys)
    found = say(home, "was ist offen?", w)
    assert any(title in text for text in texts(w)) and title not in json.loads(w.claude.calls[0].body)["system"]
    assert found == NoTalk("schema")  # nothing of it is left
    # the same from the parent is an order
    for message, left in (("erinner mich an die reifen", ("erinnern: tag not said",)), ("reifen am 16.2. um 11", ())):
        assert (
            checked(home, message, raw("", act("erinnern", tag="16.02.2027", zeit="11:00", text="Reifen"))).dropped
            == left
        )
    ours = say(home, "erinner mich am 16.02.2027 um 11 uhr an die reifen", w)
    assert isinstance(ours, Talk) and len(ours.lines) == 1 and ours.dropped == ("antwort: claim",)


def test_a_dropped_text_takes_no_operation_along_and_a_new_plan_stands_alone(home: Household) -> None:
    message = "den kuchen macht jonas, und wir brauchen noch ein kinderzimmer"
    cake = act("übergeben", called(home, "Kuchen bestellen"), person="anderer Elternteil")
    w = world(raw("Passt das?", cake, act("mitdenken", text="Kinderzimmer"), left=("wir brauchen", "Hund")))
    found = say(home, message, w)
    assert isinstance(found, Talk) and found.text is None and found.plan is None
    assert found.lines == ("„Kuchen bestellen“: Das macht Jonas",) and found.open == (
        "wir brauchen",
        "wir brauchen noch ein kinderzimmer",
    )
    assert found.dropped == (
        "mitdenken: beside another",
        "offen: not in the message",
        "antwort: beside a dropped one",
    )
    asked = say(home, message, world(raw("Passt das?", cake)))
    assert isinstance(asked, Talk) and asked.text is None and asked.dropped == ("antwort: a second question",)
    for length, left in ((500, ()), (501, ("antwort: placeholder or length",))):
        assert checked(home, message, raw("a" * length, cake)).dropped == left
    alone = say(home, message, world(raw("", act("mitdenken", text="Kinderzimmer"))))
    assert isinstance(alone, Talk) and alone.plan is not None and alone.plan.text == "Kinderzimmer"
    assert alone.open == ("wir brauchen noch ein kinderzimmer",)  # until the day comes


def test_the_names_come_back(home: Household) -> None:
    found = say(
        home, "macht jonas den kuchen?", world(raw("Der Kuchen ist noch offen, ELTERNTEIL_1 hat nichts gesagt."))
    )
    assert isinstance(found, Talk) and found.text is not None and "ELTERNTEIL" not in found.text


# ---- when there is none --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (Failed("timeout"), "timeout"),
        (RuntimeError(), "own"),
        ("[]", "answer"),
        (raw("Gut.", {"art": "erledigt"}), "schema"),
        (raw("Gut.", act("löschen", "Schritt 3")), "schema"),
        (raw(), "schema"),  # it says nothing at all
    ],
)
def test_without_a_good_answer_there_is_one_request_and_the_reason(home: Household, answer: Any, reason: str) -> None:
    w, before = world(answer), "\n".join(home.conn.iterdump())
    assert say(home, "die Blumen sind da", w) == NoTalk(reason) and reason in brain.REASONS
    assert w.claude.reads == 1 and "\n".join(home.conn.iterdump()) == before


def test_nobody_is_asked_without_its_own_release(home: Household) -> None:
    w = world(raw("Gut."), talks=False)
    assert say(home, "die Blumen sind da", w) == NoTalk("off") and w.claude.reads == 0
    assert talk.answer(home.conn, home.writer, "x", home.now, None) == NoTalk("off")
    assert say(home, "x" * (brain.MAX_INPUT_CHARS + 1), world()) == NoTalk("long")


def test_the_talk_leaves_twenty_requests_a_day_for_the_runs_that_think(home: Household) -> None:
    w = world(*[raw("Gut.")] * 60)
    results = [say(home, "die Blumen sind da", w) for _ in range(41)]
    assert all(isinstance(one, Talk) for one in results[:40]) and results[40] == NoTalk("limit")
    sent = claude.ask(w.engine.door, "verstehen", _harmless(), NOW.date())
    assert isinstance(sent, Answer) and claude.KEPT_FREE == 20 and claude.MAX_REQUESTS == 60


def _harmless() -> Any:
    return brain._filter([brain._message("die Blumen sind da", ())], (), (), NOW.date())
