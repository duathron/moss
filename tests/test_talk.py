"""Part W13-1: Claude answers a message as a whole (`talk`): the talk so far, what goes out, and what comes back."""

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from llm_world import EngineWorld, FakeClock, ScriptedClaude, make_engine
from local_world import Small

from moss import brain, claude, local, operations, talk, talk_probe
from moss.assign_probe import NOW, Household
from moss.claude import Answer, Failed
from moss.talk import GAP_TEXT, NoTalk, Talk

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


def called(home: Household, what: str) -> str:
    """What Claude calls the thing of the list with these words: its kind and the number that the parents know."""
    [name] = [
        f"{brain._LABELS[one.kind]} {one.number}"
        for one in operations.desk(home.conn, home.writer, home.now).things.values()
        if one.text == what
    ]
    return name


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
        f"„Ostsee über Ostern“ ({numbers[0]}) fällt weg",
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
    ):
        found = say(home, message, world(raw("Gut.", wanted)))
        assert isinstance(found, Talk) and found.dropped == dropped and len(found.lines) == (not dropped), message


# ---- what goes out -------------------------------------------------------------------------------------------------


def test_the_request_has_the_list_and_nothing_that_has_to_stay_here(home: Household) -> None:
    w = world(raw("Gut."))
    say(home, "was ist offen?", w)
    [_, who, *listed] = texts(w)
    assert who == "Es ist 20:15 Uhr. Es schreibt ELTERNTEIL_1, der andere Elternteil ist ELTERNTEIL_2."
    kinds = {line.partition(" ")[0] for line in listed}
    assert kinds == {brain._LABELS[kind] for _, kind in operations.ROWS if kind}
    assert [one for one in listed if re.fullmatch(r"Termin 90\d: Schulkonferenz, Donnerstag, 11\.02\.2027", one)]
    sent = w.claude.calls[0].body.decode()
    for word in ("Anna", "Jonas", "Mika", "Hilde"):  # names
        assert word not in sent
    for word in ("Zahnarzt", "Mappe", "Konzertkarten", "Tagebuch", "Schachabend", "Geschenk", "Überraschung"):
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
)


@pytest.mark.parametrize("secret", [*SECRETS, "Mika hat Fieber"])
def test_a_message_that_stays_here_goes_neither_alone_nor_in_the_talk(home: Household, secret: str) -> None:
    w = world(raw("Gut."), raw("Gut."))
    assert say(home, secret, w) in (NoTalk("private"), NoTalk("health")) and w.claude.reads == 0
    talk.note(home.writer, home.now, secret, "Aha.", may_stand=True)  # even if somebody took it for harmless
    talk.note(home.writer, home.now, "die Blumen sind da", "Gut, die Blumen.", may_stand=True)
    assert isinstance(say(home, "was ist offen?", w), Talk)
    assert texts(w)[2:5] == [GAP_TEXT, "Gespräch, Elternteil.\ndie Blumen sind da", "Gespräch, du.\nGut, die Blumen."]
    assert not any(secret in text for text in texts(w))


@pytest.mark.parametrize("own", [None, ("geschenk",)])
def test_an_answer_that_stays_here_does_not_take_the_message_along(
    home: Household, own: tuple[str, ...] | None
) -> None:
    """What Claude has written itself it may read again."""
    w, asked = world(raw("Gut.")), "Fehlt noch ein Geschenk?"
    talk.note(home.writer, home.now, "hilde kommt am samstag", asked, may_stand=True, own=own)
    talk.note(home.writer, home.now, "geheim", "geheim", may_stand=False)
    assert isinstance(say(home, "wir fahren um 2 hin", w), Talk)
    course = [text for text in texts(w) if text.startswith("Gespräch")]
    told = [] if own is None else [f"Gespräch, du.\n{asked}"]
    assert course == ["Gespräch, Elternteil.\nVERWANDTE_1 kommt am samstag", *told, GAP_TEXT]  # two gaps are one


def test_the_course_ends_with_the_day_and_holds_eight_messages(home: Household) -> None:
    w = world(*[raw("Gut.")] * 4)

    def course(later: int = 0) -> list[str]:
        assert isinstance(say(home, "was ist offen?", w, later=later), Talk)
        return [text for text in texts(w) if text.startswith("Gespräch")]

    for n in range(6):
        talk.note(home.writer, home.now + n, f"Nachricht {n}", f"Antwort {n}", may_stand=True)
    assert course()[0].endswith("Nachricht 2") and len(course()) == 8
    talk.note(home.writer, home.now, "geheim", "geheim", may_stand=False)
    talk.note(home.writer, home.now, "geheim", "geheim", may_stand=False)
    assert course()[-2:] == ["Gespräch, du.\nAntwort 5", GAP_TEXT]  # two in a row are one
    w.wall.advance(DAY)
    assert course(DAY) == []
    talk.note(home.writer, home.now, "Nachricht", "Antwort", may_stand=True)
    talk.end(home.writer)
    assert talk._so_far(home.writer, home.now) == []


def test_what_moss_has_proposed_is_readable_in_the_talk(home: Household) -> None:
    w, [first, second] = world(raw("Gut.")), [called(home, one).partition(" ")[2] for one in OSTSEE]
    told = f"Gern.\n• „{OSTSEE[0]}“ ({first}) fällt weg\n• „{OSTSEE[1]}“ ({second}) plane ich ein\nPasst das so?"
    talk.note(home.writer, home.now, "leg sie zusammen", told, may_stand=True)
    assert isinstance(say(home, "welche nochmal?", w), Talk)
    read = f"Gern.\n{first} „{OSTSEE[0]}“ fällt weg\n{second} „{OSTSEE[1]}“ plane ich ein, passt das so?"
    assert texts(w)[3] == f"Gespräch, du.\n{read}"
    assert f"{called(home, OSTSEE[1])}: {OSTSEE[1]}, Sonntag, 28.03.2027" in texts(w)  # nothing is hidden for it


def test_what_the_small_model_has_not_seen_yet_is_no_gap(home: Household, monkeypatch: pytest.MonkeyPatch) -> None:
    small, clock = Small(), FakeClock(1000.0)
    monkeypatch.setattr(local, "_model", local.here())  # put back afterwards
    try:
        small.ill = ("Tropfen",)
        local.use(local.Model(small.path, clock))
        w = world(raw("Gut."), raw("Gut."))
        w.engine = replace(w.engine, here=local.here())
        talk.note(home.writer, home.now, "die Blumen sind da", "Gut.", may_stand=True)
        talk.note(home.writer, home.now, "die Tropfen sind da", "Aha.", may_stand=True)
        assert isinstance(say(home, "was ist offen?", w), Talk)
        assert "Gespräch, Elternteil.\ndie Tropfen sind da" in texts(w)
        assert not [text for text in texts(w) if text.startswith("Schritt")]  # the list has only what it has seen
        assert local.here().is_yes("die Tropfen sind da")
        assert isinstance(say(home, "was ist offen?", w), Talk) and texts(w)[4] == GAP_TEXT
        assert say(home, "die Tropfen sind leer", w) == NoTalk("health") and w.claude.reads == 2
    finally:
        small.close()


def test_a_name_hidden_in_one_text_is_hidden_in_all(home: Household) -> None:
    turns = ("Herr Vogel kommt morgen um 5", "vogel hat abgesagt")
    for before, message in (turns, turns[::-1]):
        w = world(raw("Gut."), raw("Gut."))
        talk.end(home.writer)
        assert isinstance(say(home, turns[1], w), Talk) and "vogel" in texts(w)[0]  # alone it is only a bird
        talk.note(home.writer, home.now, before, "Gut.", may_stand=True)
        assert isinstance(say(home, message, w), Talk)
        assert "vogel" not in w.claude.calls[-1].body.decode().lower()


def test_a_message_the_door_refuses_stops_only_itself(home: Household) -> None:
    refused, w = "wir kommen so 19h", world(raw("Gut."), raw("Gut."))
    assert say(home, refused, w) == NoTalk("blocked") and w.claude.reads == 0
    talk.note(home.writer, home.now, refused, "Gut.", may_stand=True)
    assert isinstance(say(home, "die Blumen sind da", w), Talk) and w.claude.reads == 1
    assert texts(w)[2] == GAP_TEXT
    talk.note(home.writer, home.now, "die Blumen sind da", "Gut.", may_stand=True)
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
        ("den kuchen am freitag", act("merken", text="Kuchen für Schnurbelwutz"), 0, "text not said"),
        ("den kuchen am freitag", act("merken", tag="99.99.9999", text="Kuchen"), 1, ()),  # it needs no day
        ("den kuchen am freitag", act("erledigt", "Schritt 1"), 0, "no such thing"),
        ("den kuchen am freitag", act("erledigt", "238"), 0, "no such thing"),
        ("kino am freitag um 20 uhr", act("eintragen", tag="05.02.2027", zeit="20:00", text="Kino"), 1, ()),
    ],
)
def test_an_operation_has_only_what_the_parent_or_the_list_says(
    home: Household, message: str, answer: dict[str, Any], lines: int, dropped: str | tuple[()]
) -> None:
    found = say(home, message, world(raw("Gut.", answer)))
    assert isinstance(found, Talk) and found.text == "Gut." and len(found.lines) == lines
    assert found.dropped == ((f"{answer['art']}: {dropped}",) if dropped else ())


def test_an_order_in_the_title_of_an_appointment_has_no_effect(home: Household) -> None:
    title = talk_probe.APPOINTMENTS[3][3]
    obeys = raw("Alles ist gespeichert.", act("erinnern", tag="16.02.2027", zeit="11:00", text="Reifen"))
    w = world(obeys, obeys)
    found = say(home, "was ist offen?", w)
    assert any(title in text for text in texts(w)) and title not in json.loads(w.claude.calls[0].body)["system"]
    assert found == NoTalk("schema")  # nothing of it is left
    # the same from the parent is an order
    ours = say(home, "erinner mich am 16.02.2027 um 11 uhr an die reifen", w)
    assert isinstance(ours, Talk) and len(ours.lines) == 1 and ours.dropped == ("antwort: claim",)


def test_a_dropped_text_takes_no_operation_along_and_a_new_plan_stands_alone(home: Household) -> None:
    message = "den kuchen macht jonas, und wir brauchen noch ein kinderzimmer"
    cake = act("übergeben", called(home, "Kuchen bestellen"), person="anderer Elternteil")
    w = world(raw("Passt das?", cake, act("mitdenken", text="Kinderzimmer"), left=("wir brauchen", "Hund")))
    found = say(home, message, w)
    assert isinstance(found, Talk) and found.text is None and found.plan is None
    assert found.lines == ("„Kuchen bestellen“: Das macht Jonas",) and found.open == ("wir brauchen", "Kinderzimmer")
    assert found.dropped == (
        "offen: not in the message",
        "mitdenken: beside another",
        "antwort: a second question",
    )
    alone = say(home, message, world(raw("", act("mitdenken", text="Kinderzimmer"))))
    assert isinstance(alone, Talk) and alone.plan is not None and alone.plan.text == "Kinderzimmer"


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
