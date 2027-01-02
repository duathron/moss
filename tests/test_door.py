"""Part V2b: the one door to the Claude API (`claude.ask`), measured at the bytes a loopback server receives.

Row ids (W1, T20, L1 ...) are those of the plan. No socket to the internet, no real key, only the made-up family Muster.
The filter and the word lists are the real ones. The last check has its own file, `test_door_check.py`.
"""

import copy
import hashlib
import inspect
import json
import logging
import re
import ssl
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from door_world import TRANSPORT, new_process, open_door
from privacy_world import FAMILY, ME, OTHER, TODAY, person, piece, plain_part, thing, visible
from privacy_world import send as filtered
from test_claude import KEY, MARK, Clock, Conn, Factory, Resp, Server, error, http_ok, key_file, make, message, ok
from test_privacy import MARKED, STEPS, T1_FORMS, T6B, T6C, T7, T8B, T10_HITS, boom

from moss import claude, privacy
from moss.claude import Answer, Door, Failed, ask, request_bytes
from moss.privacy import RUNS, Filtered, Name, NotSent
from moss.words import is_known

HEUTE = {"Heute": "Dienstag, 22.12.2026"}


class World:
    """A door whose connections go to `factory`, on a clock and a calendar of its own."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path, fixed: date | None = None) -> None:
        self.lines: list[str] = []
        self.factory = Factory()
        self.clock = Clock()
        self.day = TODAY
        self.transport = make(self.factory, self.clock)
        self.door = open_door(monkeypatch, folder, self.transport, self.lines.append, lambda: self.day, fixed)
        self.fixed = fixed

    def ask(self, text: str = "Mika hat morgen Schwimmen", run: str = "verstehen", **more: Any) -> Any:
        today = self.fixed or self.day
        value = filtered(text, today=today, run=claude.RUN_SETTINGS[run].filtered_as, **more)
        return ask(self.door, run, value, today)  # type: ignore[arg-type]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    return World(monkeypatch, tmp_path)


def received(folder: Path, value: Any, run: str) -> tuple[bytes, dict[str, Any]]:
    """(the body as it arrived, the user text in it) of one request over a real socket."""
    server = Server([(part, 0) for part in http_ok()])
    transport = TRANSPORT(KEY, connection_factory=server.factory)
    with pytest.MonkeyPatch.context() as patch:
        assert isinstance(ask(open_door(patch, folder, transport), run, value, TODAY), Answer)
    [raw] = server.seen
    body = raw.partition(b"\r\n\r\n")[2]
    return body, json.loads(json.loads(body)["messages"][0]["content"])


def arrived(folder: Path, text: str, names: Any = FAMILY, run: str = "verstehen", **more: Any) -> tuple[str, str]:
    """(the body in small letters, the one text) that the server got for one message."""
    body, user = received(folder, filtered(text, names=names, run=run, **more), run)
    return body.decode().lower(), user["Texte"]["1"]


# ---- W1, W2, W12 to W15: T1 to T14 once more, on the bytes that arrive -----------------------------------------------

ANNA, TOM = person("Anna Muster", "Elternteil"), person("Tom Muster", "Kind")
KITA, PRAXIS = thing("Einrichtung", "Kita Sonnenschein"), thing("Praxis", "Praxis am Park")
HIDDEN: list[tuple[str, str, tuple[str, ...], tuple[Name, ...]]] = [
    # (row, text, what must not arrive, the listed names)
    *[("T1", f"heute kommt {form} dazu", ("mika", "miki", form.lower()), FAMILY) for form in T1_FORMS[:2]],
    ("T1", "Jürgen und Juergen kommen", ("jürgen", "juergen"), FAMILY),
    ("T3", "die Rose blüht", ("rose",), FAMILY),
    ("T4", "Mikageburtstag und Rosegeburtstag", ("mika", "rose"), FAMILY),
    ("T4", "Oma-Erna-Fest", ("erna",), FAMILY),
    ("T4", "MikaMeier und Lieblingsmika", ("mika", "meier"), FAMILY),
    ("T5", "Muster, Anna und Tom", ("anna", "muster", "tom"), (ANNA, TOM)),
    ("T5", "Familie Muster feiert", ("muster",), (ANNA, TOM)),
    ("T5", "Rose Marie kommt", ("rose", "marie"), (person("Rosemarie"),)),
    ("T5b", "Kita Sonnenschein hat zu", ("sonnenschein",), (KITA, PRAXIS)),
    ("T6", "rufe +49 (0)171 / 23-45-678 an", ("171", "678"), FAMILY),
    ("T6", "an erika.muster@example.org bitte", ("erika", "example"), FAMILY),
    ("T6", "auf https://example.org/a?b=Rose steht", ("example", "rose"), FAMILY),
    ("T6", "auf DE12 3456 7890 1234 5678 90 bitte", ("3456",), FAMILY),
    ("T6", "wohnt Bahnhofstraße 12", ("bahnhof", "12"), FAMILY),
    ("T6", "wohnt in 12345 Sommer", ("12345", "sommer"), FAMILY),
    *[("T6c", f"Nummer {number} bitte", (number.lower(),), FAMILY) for number in T6C[:2]],
    *[("T7", f"geboren am {day}", ("2019", "19", "april"), FAMILY) for day in T7[:2]],
    ("T7a", "am 3.4. und am dritten April", ("3.4", "dritten", "april"), FAMILY),
    ("T8", "Laura und till kommen", ("laura",), FAMILY),
    ("T8", "Frau Koch und Mia Sommer", ("koch", "mia", "sommer"), FAMILY),
    ("T8", "Herr Dr. Sommer kommt", ("sommer",), FAMILY),
    ("T9", "der Schnurbelwutz singt mit Мика", ("schnurbelwutz", "мика"), FAMILY),
    ("T13", "KIND_7 und kind_8 und Mika", ("kind_7", "kind_8"), FAMILY),
]


@pytest.mark.parametrize(("row", "text", "secrets", "names"), HIDDEN, ids=[f"{r[0]}-{n}" for n, r in enumerate(HIDDEN)])
def test_t1_to_t13_no_secret_is_in_the_bytes_that_arrive(
    row: str, text: str, secrets: tuple[str, ...], names: tuple[Name, ...], tmp_path: Path
) -> None:
    _, shown = arrived(tmp_path, text, names)
    assert [s for s in secrets if s in shown.lower()] == []
    assert re.search(r"[A-Z]+_1", shown), "nothing was hidden at all"
    assert all(is_known(w, True) for w in re.findall(r"[^\W\d_]+", plain_part(shown)))


@pytest.mark.parametrize(
    "text",
    ["Benzin und Rosenkohl kaufen", "der Brief von Oma", "ja, an uns", *T6B[:4], *T8B[:2], "3 Kuchen für 125,00 €"],
)
def test_t2_t6b_t8b_ordinary_text_arrives_as_it_was(text: str, tmp_path: Path) -> None:
    assert arrived(tmp_path, text)[1] == text


def test_w1_null_control_a_filter_that_does_nothing_never_reaches_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(privacy, "_items", lambda s, *a: [privacy._Item(0, len(s), None, "", s)])
    assert world.ask("Mika und Laura") == Failed("blocked")
    assert world.factory.requests == []
    # and without the last check the names would arrive: the check is what stops them
    monkeypatch.setattr(claude, "_is_safe", lambda *a: True)
    assert isinstance(world.ask("Mika und Laura"), Answer)
    assert visible(world.factory.requests[0][2].decode(), "Mika", "Laura") == ["Mika", "Laura"]


def test_t7_ages_and_the_birthday_go_under_their_labels_and_no_year_of_birth_ever(tmp_path: Path) -> None:
    value = filtered("Geburtstag von Mika am 3.4.2019 mit Rose", run="durchdenken", birthday=(3, 4))
    body, user = received(tmp_path, value, "durchdenken")
    assert user == HEUTE | {
        "Texte": {"1": "Geburtstag von KIND_1 am DATUM_1 mit KIND_2"},
        "Alter": {"KIND_1": 7},
        "Geburtstag": "03.04.",
    }
    assert b"2019" not in body and '\\"KIND_1\\":7' in body.decode()


def test_t7_without_ages_or_a_birthday_there_is_no_empty_label(tmp_path: Path) -> None:
    for run in ("verstehen", "durchdenken"):
        body, user = received(tmp_path, filtered("Rose bringt Kuchen", run=run), run)
        assert user == HEUTE | {"Texte": {"1": "KIND_1 bringt Kuchen"}}
        assert b"Alter" not in body and b"Geburtstag" not in body
    assert received(tmp_path, filtered("Mika", run="wochenausblick"), "wochenausblick")[1]["Alter"] == {"KIND_1": 7}


def test_t7_the_labels_are_ordinary_words() -> None:
    assert claude.FIELDS == ("Heute", "Texte", "Alter", "Geburtstag")
    assert all(is_known(word, False) for word in claude.FIELDS + claude.WEEKDAYS)


@pytest.mark.parametrize(
    ("day", "want"), [(date(2027, 4, 3), "Samstag, 03.04.2027"), (date(2028, 2, 29), "Dienstag, 29.02.2028")]
)
def test_today_is_written_by_the_door_also_on_a_stored_birthday(day: date, want: str, world: World) -> None:
    world.day = day
    value = filtered("am 3.4. kommt Mika", today=day)
    ask(world.door, "verstehen", value, day)  # type: ignore[arg-type]
    user = json.loads(json.loads(world.factory.requests[0][2])["messages"][0]["content"])
    assert user == {"Heute": want, "Texte": {"1": "am DATUM_1 kommt KIND_1"}}


@pytest.mark.parametrize("today", [None, "22.12.2026", datetime(2026, 12, 22, 8, 0), (2026, 12, 22)])
def test_today_is_a_date_and_nothing_else(today: Any, world: World) -> None:
    with pytest.raises(TypeError, match="^today must be a date$"):
        ask(world.door, "verstehen", filtered("Mika"), today)  # type: ignore[arg-type]
    assert world.factory.conns == []


WRONG_DAYS = [
    date(2019, 4, 3),  # a birthday
    date(2026, 4, 3),
    TODAY - timedelta(days=2),
    TODAY + timedelta(days=1),
    date(2099, 1, 1),
]


@pytest.mark.parametrize("day", WRONG_DAYS)
def test_today_is_the_day_of_the_doors_own_clock(day: date, world: World) -> None:
    for _ in range(70):
        assert ask(world.door, "verstehen", filtered("Mika"), day) == Failed("date")  # type: ignore[arg-type]
    assert world.factory.conns == []
    assert isinstance(world.ask(), Answer)  # the wrong days cost nothing


def test_a_message_from_before_midnight_may_be_asked_about_after_it(world: World) -> None:
    value = filtered("Mika")
    world.day = TODAY + timedelta(days=1)
    assert isinstance(ask(world.door, "verstehen", value, TODAY), Answer)  # type: ignore[arg-type]
    assert "Dienstag, 22.12.2026" in world.factory.requests[0][2].decode()


def test_the_day_of_the_door_is_the_one_in_berlin(monkeypatch: pytest.MonkeyPatch) -> None:
    class Late(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Any:
            return datetime(2026, 12, 21, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(claude, "datetime", Late)
    monkeypatch.setenv("TZ", "UTC")  # a device whose clock is not set to Berlin
    time.tzset()
    try:
        assert claude._berlin_today() == date(2026, 12, 22)
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("text", T10_HITS[:2])
def test_t10_health_never_reaches_the_server(text: str, world: World) -> None:
    with pytest.raises(TypeError, match="^only a filtered value$"):
        world.ask(text)
    assert world.factory.conns == []


def test_t10_the_weekly_run_sends_the_rest_without_a_trace_of_the_entry(tmp_path: Path) -> None:
    value = filtered("Kuchen", "Zahnarzt am Montag", "Laterne", run="wochenausblick")
    body, user = received(tmp_path, value, "wochenausblick")
    assert user == HEUTE | {"Texte": {"1": "Kuchen", "2": "Laterne"}}  # no gap that would tell of it
    assert b"Zahn" not in body and b"Montag" not in body
    assert isinstance(value, Filtered) and value.kept == (0, 2)  # the way back: text n is piece `kept[n - 1]`


def test_t11_private_arrives_only_for_its_creator_and_only_in_that_run(world: World, tmp_path: Path) -> None:
    mine = piece("Kuchen für Rose", private=True, creator=ME)
    assert received(tmp_path, filtered(mine, run="durchdenken", asked_by=ME), "durchdenken")[1] == HEUTE | {
        "Texte": {"1": "Kuchen für KIND_1"}
    }
    refused = [filtered(mine, run="durchdenken", asked_by=OTHER)]
    refused += [filtered(mine, run=run, asked_by=ME) for run in RUNS if run != "durchdenken"]
    for value in refused:
        with pytest.raises(TypeError):
            ask(world.door, "durchdenken", value, TODAY)  # type: ignore[arg-type]
    week = filtered("Laterne", mine, run="wochenausblick", asked_by=ME)
    assert received(tmp_path, week, "wochenausblick")[1] == HEUTE | {"Texte": {"1": "Laterne"}}


@pytest.mark.parametrize("run", [r for r in claude.RUN_SETTINGS if r != "durchdenken"])
def test_t11_a_text_filtered_for_one_run_goes_out_in_no_other(run: str, world: World) -> None:
    value = filtered(piece("Kuchen für Rose", private=True), run="durchdenken")
    with pytest.raises(ValueError, match="^unknown run, or filtered for another one$"):
        ask(world.door, run, value, TODAY)  # type: ignore[arg-type]
    assert world.factory.conns == []


def test_t12_every_piece_is_filtered_with_one_numbering(tmp_path: Path) -> None:
    value = filtered("Mika und Rose", "Rose", "Rose und Mika", run="wochenausblick")
    body, user = received(tmp_path, value, "wochenausblick")
    assert user["Texte"] == {"1": "KIND_1 und KIND_2", "2": "KIND_2", "3": "KIND_2 und KIND_1"}
    assert "rose" not in body.decode().lower()


def test_t14_the_names_come_back_only_after_the_door(world: World) -> None:
    said = json.dumps({"thema": "Schwimmen von KIND_1"})
    world.factory.replies = (ok(message([{"type": "text", "text": said}])),)
    value = filtered("Mika hat morgen Schwimmen")
    answer = ask(world.door, "verstehen", value, TODAY)  # type: ignore[arg-type]
    assert isinstance(answer, Answer) and answer.text == said and isinstance(value, Filtered)
    assert privacy.restore(value, [(json.loads(answer.text)["thema"], 100)]) == ("Schwimmen von Mika",)


def test_t18_a_confirmed_word_passes_filter_and_last_check(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def text() -> object:
        return json.loads(json.loads(world.factory.requests[-1][2])["messages"][0]["content"])["Texte"]["1"]

    assert isinstance(world.ask("der Wutzel singt"), Answer) and text() == "der UNBEKANNT_1 singt"
    assert isinstance(world.ask("der Wutzel singt", plain=("wutzel",)), Answer) and text() == "der Wutzel singt"
    # the same text from a filter that lets it through without the confirmation stops at the last check
    monkeypatch.setattr(privacy, "_known", lambda word, start: True)
    assert world.ask("der Wutzel singt") == Failed("blocked")


def test_t18_a_listed_name_does_not_leave_even_if_it_is_confirmed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert isinstance(world.ask("die Rose blüht mit Mika", plain=("Rose", "Mika")), Answer)
    assert visible(world.factory.requests[0][2].decode(), "Rose", "Mika") == []
    world.factory.requests.clear()
    monkeypatch.setattr(privacy, "_match_name", nothing_listed)
    assert isinstance(world.ask("die Rose blüht mit Mika", plain=("Rose", "Mika")), Answer)
    assert visible(world.factory.requests[0][2].decode(), "Rose", "Mika") == []  # the filter does not count the yes
    world.factory.requests.clear()
    monkeypatch.setattr(privacy._Index, "is_inside", lambda *_: False)  # now the confirmation wins in the filter
    for name in ("Rose", "Mika"):
        assert world.ask(f"mit {name}", plain=(name,)) == Failed("blocked")
    assert world.factory.requests == []


# ---- W3: T20, the door takes one type --------------------------------------------------------------------------------


class LookAlike:
    """Has everything a filtered value has, but the filter did not build it."""

    run, texts, kept, birthday, ages = "verstehen", ("Mika",), (0,), None, ()
    unknown_words, counts = (), {"KIND": 1}
    __class__ = Filtered  # type: ignore[assignment]


WRONG: dict[str, Any] = {
    "str": "Mika",
    "bytes": b"Mika",
    "none": None,
    "look-alike": LookAlike(),
    "not sent": NotSent("health"),
    "a list of one": [filtered("Mika")],
    "its texts": ("KIND_1",),
    "the class": Filtered,
}


@pytest.mark.parametrize("name", sorted(WRONG))
def test_t20_anything_but_a_filtered_value_is_an_error_and_no_request(name: str, world: World) -> None:
    for call in (
        lambda: ask(world.door, "verstehen", WRONG[name], TODAY),
        lambda: request_bytes("verstehen", WRONG[name], TODAY),
    ):
        with pytest.raises(TypeError, match="^only a filtered value$"):
            call()
    assert world.factory.conns == [] and world.door.stats()["results"] == {}


def test_t20_there_is_no_subclass_to_try() -> None:
    assert isinstance(LookAlike(), Filtered)  # `isinstance` would believe it, `type(...) is` does not
    with pytest.raises(TypeError, match="^no subclass$"):
        type("Fake", (Filtered,), {})


@pytest.mark.parametrize("run", ["", "Verstehen", "prompts.verstehen", "x", None])
def test_t20_an_unknown_run_is_an_error_without_its_name(run: Any, world: World) -> None:
    with pytest.raises(ValueError, match="^unknown run, or filtered for another one$"):
        ask(world.door, run, filtered("Mika"), TODAY)  # type: ignore[arg-type]
    assert world.factory.conns == []


def test_t20_the_caller_hands_in_no_name_no_word_and_no_text(world: World) -> None:
    assert list(inspect.signature(ask).parameters) == ["door", "run", "filtered", "today", "within"]
    assert list(inspect.signature(request_bytes).parameters) == ["run", "filtered", "today"]
    with pytest.raises(TypeError, match="^a door is needed$"):
        ask(world.transport, "verstehen", filtered("Mika"), TODAY)  # type: ignore[arg-type]
    assert world.factory.conns == []


# ---- W5 to W7: T22, T23, the finished request ------------------------------------------------------------------------


def frame(body: bytes) -> bytes:
    """The request without its user text."""
    payload = json.loads(body)
    payload["messages"][0]["content"] = ""
    return json.dumps(payload, ensure_ascii=False).encode()


@pytest.mark.parametrize("run", list(claude.RUN_SETTINGS))
def test_t22_instruction_and_schema_are_the_same_whatever_the_input_and_the_names(run: str, world: World) -> None:
    source = claude.RUN_SETTINGS[run].filtered_as
    values = [
        filtered("Mika hat morgen Schwimmen", run=source),
        filtered("Laura bringt Kuchen", "und Benzin", run=source, names=()),
        filtered("Familie Muster feiert", run=source, names=(ANNA, TOM), plain=("Wutzel",)),
    ]
    bodies = [request_bytes(run, v, TODAY) for v in values]  # type: ignore[arg-type]
    assert len(set(bodies)) == 3 and len({frame(b) for b in bodies}) == 1


def changed_schema(run: str) -> dict[str, Any]:
    schema = json.loads(claude.RUN_SETTINGS[run].schema)
    schema["properties"]["person"] = {"type": "string", "enum": ["Mika Muster", "3.4.2019"]}
    return dict(claude.RUN_SETTINGS) | {run: claude.RUN_SETTINGS[run]._replace(schema=json.dumps(schema))}


@pytest.mark.parametrize("run", list(claude.RUN_SETTINGS))
def test_t22_nothing_of_a_run_can_be_changed_while_moss_runs(run: str, world: World) -> None:
    settings: Any = claude.RUN_SETTINGS
    assert all(type(value) in (str, int, float) for value in settings[run])  # nothing in it has a part to change
    with pytest.raises(TypeError):
        settings[run] = settings[run]
    with pytest.raises(AttributeError):
        settings[run].schema = "{}"
    prompt = getattr(claude, run)
    before = request_bytes(run, filtered("Mika", run=settings[run].filtered_as), TODAY)  # type: ignore[arg-type]
    kept = copy.deepcopy(prompt.SCHEMA)
    prompt.SCHEMA["properties"]["person"] = {"enum": ["Mika Muster"]}  # the dict of the prompt file itself
    try:
        after = request_bytes(run, filtered("Mika", run=settings[run].filtered_as), TODAY)  # type: ignore[arg-type]
    finally:
        prompt.SCHEMA.clear()
        prompt.SCHEMA.update(kept)
    assert after == before


@pytest.mark.parametrize("part", ["schema", "system", "effort", "max_tokens", "model"])
def test_t27_a_changed_fixed_part_is_stopped_by_the_last_check(
    part: str, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = claude.RUN_SETTINGS["verstehen"]
    other = {"system": settings.system + " Mika", "effort": "medium", "max_tokens": 4097}
    if part == "model":
        monkeypatch.setattr(claude, "MODEL", "claude-x")
    elif part == "schema":
        monkeypatch.setattr(claude, "RUN_SETTINGS", changed_schema("verstehen"))
    else:
        new = settings._replace(**{part: other[part]})
        monkeypatch.setattr(claude, "RUN_SETTINGS", dict(claude.RUN_SETTINGS) | {"verstehen": new})
    assert world.ask() == Failed("blocked") and world.factory.conns == []


GOLD = {
    "verstehen": ("low", 4096),
    "zuordnen": ("low", 4096),
    "gespraech": ("low", 4096),
    "durchdenken": ("medium", 16000),
    "wochenausblick": ("medium", 16000),
    "vorbereiten": ("medium", 16000),
    "weitblick": ("high", 16000),
    "probe": ("low", 4096),
}


GOLD_TEXT = '{"Heute":"Dienstag, 22.12.2026","Texte":{"1":"KIND_1 hat morgen Schwimmen"}}'
GOLD_TALK = '{"Heute":"Dienstag, 22.12.2026","Texte":["KIND_1 hat morgen Schwimmen"]}'  # no numbers there


def test_t23_the_whole_request_of_every_run(world: World) -> None:
    assert list(claude.RUN_SETTINGS) == list(GOLD)
    for run, (effort, tokens) in GOLD.items():
        world.factory.requests.clear()
        assert isinstance(world.ask("Rose hat morgen Schwimmen", run), Answer)
        [(method, path, body, headers)] = world.factory.requests
        settings = claude.RUN_SETTINGS[run]
        assert (method, path) == ("POST", "/v1/messages")
        assert headers == {
            "content-type": "application/json",
            "accept": "application/json",
            "accept-encoding": "identity",
            "anthropic-version": "2026-10-21",
            "x-api-key": KEY,
        }
        assert json.loads(body) == {
            "model": "claude-sonnet-5-6",
            "max_tokens": tokens,
            "inference_geo": "us",
            "system": settings.system,
            "messages": [{"role": "user", "content": GOLD_TALK if run == claude.TALK else GOLD_TEXT}],
            "output_config": {
                "effort": effort,
                "format": {"type": "json_schema", "schema": json.loads(settings.schema)},
            },
        }


def test_the_deadlines_are_those_of_the_plan(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    assert {run: s.seconds for run, s in claude.RUN_SETTINGS.items()} == {
        "verstehen": 20.0,
        "zuordnen": 20.0,
        "gespraech": 20.0,
        "durchdenken": 30.0,
        "wochenausblick": 30.0,
        "vorbereiten": 30.0,
        "weitblick": 30.0,
        "probe": 20.0,
    }
    limits: list[float] = []
    monkeypatch.setattr(world.transport, "send", lambda body, end, most: limits.append(end) or Failed("net"))
    now = world.clock.t
    world.ask(run="verstehen")
    world.ask(run="vorbereiten")
    assert [round(end - now) for end in limits] == [20, 30]


def test_the_request_is_built_without_sending_and_is_the_one_that_is_sent(world: World) -> None:
    value = filtered("Mika hat morgen Schwimmen")
    built = request_bytes("verstehen", value, TODAY)  # type: ignore[arg-type]
    assert world.factory.conns == []
    ask(world.door, "verstehen", value, TODAY)  # type: ignore[arg-type]
    assert [r[2] for r in world.factory.requests] == [built]


def test_a_changed_text_in_one_run_leaves_the_other_runs_as_they_are(monkeypatch: pytest.MonkeyPatch) -> None:
    def hashes() -> dict[str, str]:
        found = {}
        for run, settings in claude.RUN_SETTINGS.items():
            value = filtered("Mika hat morgen Schwimmen", run=settings.filtered_as)
            found[run] = hashlib.sha256(request_bytes(run, value, TODAY)).hexdigest()  # type: ignore[arg-type]
        return found

    before = hashes()
    changed = claude.RUN_SETTINGS["verstehen"]._replace(system="Etwas anderes.")
    monkeypatch.setattr(claude, "RUN_SETTINGS", dict(claude.RUN_SETTINGS) | {"verstehen": changed})
    after = hashes()
    assert len(set(before.values())) == 8 and [run for run in before if before[run] != after[run]] == ["verstehen"]


# ---- W10: the retry sends the same filtered bytes --------------------------------------------------------------------


def test_t25_the_retry_sends_the_same_bytes(world: World) -> None:
    world.factory.replies = (error(529), ok())
    assert isinstance(world.ask(), Answer)
    first, second = world.factory.requests
    assert first == second


# ---- W17: T27, a fault inside the filter -----------------------------------------------------------------------------


@pytest.mark.parametrize("step", STEPS)
def test_t27_a_fault_in_any_step_of_the_filter_means_no_request(
    step: str, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(privacy, step, boom)
    with pytest.raises(TypeError, match="^only a filtered value$"):
        world.ask(MARKED)
    assert world.factory.conns == []


def nothing_listed(*args: object) -> None:
    return None


BROKEN: dict[str, tuple[str, Any, str]] = {
    # what is broken in the filter: (its part, what stands there instead, a text that then shows something)
    "nothing is filtered": ("_items", lambda s, *a: [privacy._Item(0, len(s), None, "", s)], "Laura kommt"),
    "listed names are not found": ("_match_name", nothing_listed, "der Sonnenschein hat zu"),
    "every word is known": ("_known", lambda word, start: True, "heute kommt Laura"),
    "every number is an amount": ("_is_plain_run", lambda *a: True, "Nummer 123456 bitte"),
    # every rule for dates at once: a full date of birth is hidden by more than one
    "no date is hidden": ("_patterns", lambda *a: [], "geboren am 3.4.2019"),
    "no short date is hidden": ("_must_hide_date", lambda *a: False, "geboren am 3.4.27"),
    "no birthday is hidden": ("_must_hide_date", lambda *a: False, "Kuchen am 3. April"),
    "a placeholder has another number": ("_Numbers.placeholder", lambda self, item: "KIND_3042019", "Mika kommt"),
    "every mark stays": ("PUNCTUATION", privacy.PUNCTUATION + "@", "Kuchen @ Garten"),
    # the two rules that the last check shares with the filter
    "every word starts a sentence": ("_starts_sentence", lambda *a: True, "heute kommt Stark"),
    "a comma ends a sentence": (
        "_starts_sentence",
        lambda s, before, start, end: s[start - 2] == ",",
        "Tee, Stark kommt",
    ),
    "every word stands after a colon": ("_AFTER_COLON", re.compile(r"[\s\S]*"), "heute Kommt Oma"),
}


def plant(monkeypatch: pytest.MonkeyPatch, part: str, instead: Any) -> None:
    """A fault in the source of the filter: a name that `moss.claude` imports from there is wrong there too."""
    monkeypatch.setattr(f"moss.privacy.{part}", instead)
    if hasattr(claude, part):
        monkeypatch.setattr(claude, part, instead)


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_t27_what_a_broken_filter_lets_through_stops_at_the_last_check(
    name: str, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    part, instead, text = BROKEN[name]
    names = (*FAMILY, KITA)
    assert isinstance(world.ask(text, names=names), Answer)  # the whole filter: something harmless is sent
    world.factory.requests.clear()
    plant(monkeypatch, part, instead)
    assert world.ask(text, names=names) == Failed("blocked")
    assert world.factory.requests == [] and world.door.stats()["results"] == {"ok": 1, "blocked": 1}


# ---- D14: the calls of a day, the pause, the switch ------------------------------------------------------------------


def test_t29_sixty_requests_a_day_and_a_new_count_on_the_next(world: World) -> None:
    assert claude.MAX_REQUESTS == 60
    assert all(isinstance(world.ask(), Answer) for _ in range(60))
    assert world.ask() == Failed("limit") and len(world.factory.requests) == 60
    world.day -= timedelta(days=1)  # a clock that is set back opens no second day
    assert world.ask() == Failed("limit")
    world.day = TODAY + timedelta(days=1)
    assert all(isinstance(world.ask(), Answer) for _ in range(60))
    assert world.ask() == Failed("limit") and len(world.factory.requests) == 120


def test_t29_a_retry_counts_and_the_last_request_of_a_day_has_none(world: World) -> None:
    world.factory.replies = (ok(message(stop="schema_enforcement_failed")),)  # billed each time
    assert [world.ask() for _ in range(29)] == [Failed("schema")] * 29 and len(world.factory.requests) == 58
    world.factory.replies = (ok(),)
    assert isinstance(world.ask(), Answer)
    world.factory.replies = (error(529),)
    assert world.ask() == Failed("http") and len(world.factory.requests) == 60
    assert world.ask() == Failed("limit") and len(world.factory.requests) == 60


def test_t29_what_never_reached_the_server_does_not_count(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as m:
        m.setattr(claude, "_is_safe", lambda *a: False)
        assert [world.ask() for _ in range(70)] == [Failed("blocked")] * 70
    with monkeypatch.context() as m:
        m.setattr(Conn, "connect", boom)
        assert [world.ask() for _ in range(70)] == [Failed("internal")] * 70
    assert [type(world.ask()) for _ in range(61)] == [Answer] * 60 + [Failed]


def test_t29_a_calendar_that_ran_ahead_does_not_lock_claude_out(world: World) -> None:
    world.day = date(2099, 1, 1)
    assert isinstance(world.ask(), Answer)
    world.day = TODAY  # set right: the count goes on, and the next midnight opens a new one
    assert [type(world.ask()) for _ in range(60)] == [Answer] * 59 + [Failed]
    world.day = TODAY + timedelta(days=1)
    assert isinstance(world.ask(), Answer)


@pytest.mark.parametrize("ahead", [1, 2, 400])
def test_t29_a_calendar_that_jumps_to_and_fro_opens_no_new_count(ahead: int, world: World) -> None:
    for _ in range(5):
        world.day = TODAY + timedelta(days=ahead)
        while isinstance(world.ask(), Answer):
            pass
        for back in (0, 1, 30):  # days before today, seen or not
            world.day = TODAY - timedelta(days=back)
            assert world.ask() == Failed("limit")
    assert len(world.factory.requests) == 60


def test_t29_a_request_that_is_broken_off_counts(world: World) -> None:
    class BrokenOff(BaseException):
        """Like Ctrl-C, which would end the whole test run if the count failed."""

    world.factory.replies = (BrokenOff(),)
    for _ in range(60):
        with pytest.raises(BrokenOff):
            world.ask()
    assert world.ask() == Failed("limit") and len(world.factory.requests) == 60


def test_t29_a_door_without_a_key_is_the_one_door_too(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    new_process(monkeypatch)
    Door(str(tmp_path / "none"), lambda line: None)
    with pytest.raises(RuntimeError, match="^one door per process$"):
        Door(key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n"), lambda line: None)


def test_t29_there_is_one_door_per_process(world: World, tmp_path: Path) -> None:
    for path in (key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n"), str(tmp_path / "none")):
        with pytest.raises(RuntimeError, match="^one door per process$"):
            Door(path, lambda line: None)
    world.factory.replies = (error(402), ok())
    assert world.ask() == Failed("budget")
    with pytest.raises(RuntimeError):
        Door(key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}\n"), lambda line: None)
    assert world.ask() == Failed("budget") and len(world.factory.requests) == 1


def test_w3_nothing_a_caller_holds_leads_to_the_transport(world: World) -> None:
    answer = world.ask()
    for held in (world.door, answer, Failed("net"), claude.RUN_SETTINGS["verstehen"]):
        own = {name for name in dir(held) if not name.startswith("__")}
        values = [getattr(held, name) for name in own]
        assert not any(getattr(value, "__self__", value) is world.transport for value in values)
    assert [name for name in dir(world.door) if not name.startswith("__")] == ["stats"]
    assert not hasattr(world.door, "__dict__")
    with pytest.raises(AttributeError):
        world.door.transport = 1  # type: ignore[attr-defined]


LIMITS = {
    "402": error(402),
    "400 organisation": error(400, "You have reached your specified API usage limits. x"),
    "400 workspace": error(400, "You have reached your specified workspace API usage limits. x"),
    "429 with the code": error(429, code="enforced_spend_limit_reached"),
}


@pytest.mark.parametrize("name", sorted(LIMITS))
def test_t25b_a_spend_limit_is_a_pause_of_24_hours(name: str, world: World) -> None:
    world.factory.replies = (LIMITS[name], ok())
    assert world.ask() == Failed("budget") and len(world.factory.requests) == 1
    world.clock.t += 24 * 3600 - 10
    assert world.ask() == Failed("budget") and len(world.factory.requests) == 1
    world.clock.t += 11
    assert isinstance(world.ask(), Answer) and len(world.factory.requests) == 2


def test_t25b_an_ordinary_error_is_no_pause(world: World) -> None:
    world.factory.replies = (error(400), ok())
    assert world.ask() == Failed("http")
    assert isinstance(world.ask(), Answer)


@pytest.mark.parametrize(
    ("reply", "reason"),
    [(error(401), "auth"), (error(403), "auth"), (ssl.SSLCertVerificationError(1, MARK), "cert")],
)
def test_t25_claude_is_off_until_the_next_start_with_one_notice(reply: Any, reason: str, world: World) -> None:
    world.factory.replies = (reply, ok())
    for _ in range(70):  # more than a day may have: the reason stays the true one
        assert world.ask() == Failed(reason)
    world.day += timedelta(days=3)
    world.clock.t += 3 * 86400
    assert world.ask() == Failed(reason)
    value = filtered("Mika")
    assert ask(world.door, "verstehen", value, TODAY) == Failed(reason)  # type: ignore[arg-type]  # also on a wrong day
    assert len(world.factory.conns) == 1 and reason in claude.OFF
    assert [line for line in world.lines if "off" in line] == [f"claude off until restart: {reason}"]


def test_t33_without_a_good_key_claude_is_off_from_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    for path in (str(tmp_path / "none"), key_file(tmp_path, f"MOSS_CLAUDE_KEY={KEY}€\n")):
        new_process(monkeypatch)
        door = Door(path, lines.append)
        answer = ask(door, "verstehen", filtered("Mika"), TODAY)  # type: ignore[arg-type]
        assert answer == Failed("key") and "key" in claude.OFF
        assert door.stats() == {
            "results": {"key": 1},
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "statuses": {},
        }
    assert len(lines) == 4 and "sk-ant" not in str(lines) and str(tmp_path) not in str(lines)


def test_the_caller_can_tell_the_four_kinds_of_failure_apart() -> None:
    assert set(claude.OFF) < set(claude.REASONS)
    others = set(claude.REASONS) - set(claude.OFF) - {"limit", "budget"}
    assert others == {
        *("net", "timeout", "http", "size", "answer", "schema", "refusal", "length", "internal", "blocked", "date")
    }


# ---- N3: the answer after it was read --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        r'{"thema":"a\u0000b"}',
        r'{"thema":"a \ud800"}',
        r'{"a\u0000":1}',
        r'{"liste":[{"x":["\udc00"]}]}',
        '{"thema":"x"} und mehr',
        '{"thema":"x","thema":"y"}',
        '{"zahl":NaN}',
        '["x"]',
        "null",
        "kein json",
        "[" * 100_000,
        '{"a":' * 5000 + "1" + "}" * 5000,
    ],
)
def test_n3_an_answer_that_cannot_be_stored_or_read_is_no_answer(text: str, world: World) -> None:
    world.factory.replies = (ok(message([{"type": "text", "text": text}])),)
    assert world.ask() == Failed("answer") and len(world.factory.requests) == 1


def test_n3_null_control_good_escapes_are_read(world: World) -> None:
    said = r'{"thema":"\ud83c\udf82 Kuchen\n\u00fc","liste":[null,1.5,true]}'
    world.factory.replies = (ok(message([{"type": "text", "text": said}])),)
    assert world.ask() == Answer(said, 400, 30)


# ---- D15, L1 to L5, L8: what the log and every representation may show -----------------------------------------------

LINE = re.compile(
    r"claude (?:measuring )?(?:" + "|".join(claude.RUN_SETTINGS) + r") (?:ok|" + "|".join(claude.REASONS) + r") "
    r"status=(?:-|\d{3}(?:,\d{3})?) ms=\d+ in=\d+ out=\d+(?: [A-Z]+=\d+)*"
    r"|claude (?:measuring )?off until restart: (?:" + "|".join(claude.OFF) + ")"
)


def test_d15_one_line_per_call_with_fixed_words_and_numbers(world: World) -> None:
    world.factory.replies = (error(529), ok(message(stop="refusal")), ok())
    world.ask("Mika und Rose und Laura am 3.4.2019")
    world.ask("Rose", run="vorbereiten")
    kinds = "DATUM=1 KIND=2 UNBEKANNT=1"
    first, second = (re.sub(r"ms=\d+", "ms=N", line) for line in world.lines)
    assert first == f"claude verstehen refusal status=529,200 ms=N in=400 out=30 {kinds}"
    assert second == "claude vorbereiten ok status=200 ms=N in=400 out=30 KIND=1"


LEAKS: dict[str, Any] = {
    "good answer": ok(message([{"type": "text", "text": json.dumps({"thema": MARK})}])),
    "no json": ok(message([{"type": "text", "text": MARK}])),
    "error 400": error(400),
    "limit": error(400, "You have reached your specified API usage limits" + MARK),
    "error 401": error(401),
    "error 529": error(529),
    "no message": Resp(200, MARK.encode()),
    "any exception": RuntimeError(MARK + KEY),
}


@pytest.mark.parametrize("name", sorted(LEAKS))
def test_l1_to_l8_nothing_but_numbers_and_fixed_words_is_shown(
    name: str, world: World, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    world.factory.replies = (LEAKS[name],)
    result = world.ask("Mika trägt GEHEIMWORT am Montag")
    assert world.lines and all(LINE.fullmatch(line) for line in world.lines), world.lines
    shown = [repr(result), str(result), repr(world.door), str(world.door), json.dumps(world.door.stats())]
    shown += [repr(vars(claude._open_door)), *world.lines, caplog.text, *capfd.readouterr()]
    for text in shown:
        for secret in (MARK, "GEHEIMWORT", "Mika", "Montag", "KIND_1", "sk-ant", "req_", "msg_"):
            assert secret not in text, (secret, text)


def test_l2_a_check_that_fails_itself_stops_and_shows_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude, "is_known", boom)
    assert world.ask() == Failed("blocked") and world.factory.conns == []
    assert "GEHEIMWORT" not in str(world.lines)


def test_l1_a_log_that_is_gone_does_not_cost_the_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    door = open_door(monkeypatch, tmp_path, make(Factory()), boom)
    assert isinstance(ask(door, "verstehen", filtered("Mika"), TODAY), Answer)  # type: ignore[arg-type]


def test_l1_the_counters_are_copies(world: World) -> None:
    world.ask()
    before = copy.deepcopy(world.door.stats())
    world.door.stats()["results"]["ok"] = 99
    world.door.stats()["statuses"][200] = 99
    assert (
        world.door.stats()
        == before
        == {
            "results": {"ok": 1},
            "requests": 1,
            "input_tokens": 400,
            "output_tokens": 30,
            "statuses": {200: 1},
        }
    )


def test_the_door_reads_the_real_clock_and_calendar() -> None:
    assert claude._monotonic is time.monotonic
    assert claude._berlin_today() == datetime.now(ZoneInfo("Europe/Berlin")).date()


# ---- V2c: the measuring door, opened with a fixed day for invented texts ---------------------------------------------

FIXED = date(2030, 6, 5)  # so far from `TODAY` that no date rule of the one day fits the other


@pytest.fixture
def measuring(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    return World(monkeypatch, tmp_path, FIXED)


@pytest.mark.parametrize(
    ("run", "day"),
    [
        *((run, FIXED) for run in sorted(claude.RUN_SETTINGS)),
        *(("verstehen", day) for day in (date(2027, 1, 15), date(2026, 9, 14), date(2028, 2, 29), TODAY)),
    ],
)
def test_v2c_the_bytes_are_those_of_the_normal_door_on_that_day(run: str, day: date, tmp_path: Path) -> None:
    text = "Mika hat morgen um 15:30 Uhr Schwimmen, Laura kommt am 3.4. dazu"
    sent = []
    for real, fixed in ((day, None), (TODAY, day)):
        with pytest.MonkeyPatch.context() as patch:
            world = World(patch, tmp_path, fixed)
            world.day = real
            assert isinstance(world.ask(text, run), Answer)
            sent += [r[2] for r in world.factory.requests]
    value = filtered(text, today=day, run=claude.RUN_SETTINGS[run].filtered_as)
    built = request_bytes(run, value, day)  # type: ignore[arg-type]
    assert sent == [built, built]


def test_v2c_only_the_fixed_day_is_today(measuring: World) -> None:
    others = [TODAY, TODAY - timedelta(days=1), FIXED - timedelta(days=1), FIXED + timedelta(days=1)]
    for real in (TODAY, TODAY + timedelta(days=1), FIXED, FIXED + timedelta(days=1)):
        measuring.day = real
        for day in {*others, real} - {FIXED}:
            assert ask(measuring.door, "verstehen", filtered("Mika"), day) == Failed("date")  # type: ignore[arg-type]
    assert measuring.factory.conns == []
    assert isinstance(measuring.ask(), Answer)


def test_v2c_the_requests_are_counted_by_the_real_day(measuring: World) -> None:
    assert [type(measuring.ask()) for _ in range(61)] == [Answer] * 60 + [Failed]
    measuring.day = TODAY - timedelta(days=1)
    assert measuring.ask() == Failed("limit")
    measuring.day = TODAY + timedelta(days=1)
    assert [type(measuring.ask()) for _ in range(61)] == [Answer] * 60 + [Failed]
    assert measuring.ask() == Failed("limit") and len(measuring.factory.requests) == 120


def test_v2c_the_last_check_judges_dates_from_the_fixed_day(measuring: World) -> None:
    near = filtered("Kuchen am 12.5.2032", today=FIXED)
    body = request_bytes("verstehen", near, FIXED)  # type: ignore[arg-type]
    near_today = claude._is_safe_text("Kuchen am 12.5.2032", None, None, frozenset(), TODAY, privacy._Index(()))
    assert not near_today  # the year alone is too far from the real day
    assert isinstance(ask(measuring.door, "verstehen", near, FIXED), Answer)  # type: ignore[arg-type]
    past = filtered("Kuchen am 12.5.2027", today=TODAY)  # good on the real day, long past on the fixed one
    assert ask(measuring.door, "verstehen", past, FIXED) == Failed("blocked")  # type: ignore[arg-type]
    assert [r[2] for r in measuring.factory.requests] == [body]


@pytest.mark.parametrize("name", sorted(BROKEN))
def test_v2c_what_a_broken_filter_lets_through_stops_here_too(
    name: str, measuring: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    part, instead, text = BROKEN[name]
    plant(monkeypatch, part, instead)
    assert measuring.ask(text, names=(*FAMILY, KITA)) == Failed("blocked")
    assert measuring.factory.requests == []


def test_v2c_every_line_says_that_it_is_a_measuring_door(measuring: World) -> None:
    measuring.factory.replies = (ok(), error(401))
    measuring.ask("Rose")
    assert ask(measuring.door, "verstehen", filtered("Mika"), TODAY) == Failed("date")  # type: ignore[arg-type]
    measuring.ask("Rose")
    assert [re.sub(r"ms=\d+", "ms=N", line) for line in measuring.lines] == [
        "claude measuring verstehen ok status=200 ms=N in=400 out=30 KIND=1",
        "claude measuring verstehen date status=- ms=N in=0 out=0 KIND=1",
        "claude measuring verstehen auth status=401 ms=N in=0 out=0 KIND=1",
        "claude measuring off until restart: auth",
    ]
    assert all(LINE.fullmatch(line) for line in measuring.lines)


def test_v2c_a_spend_limit_is_a_pause_here_too(measuring: World) -> None:
    measuring.factory.replies = (LIMITS["402"], ok())
    assert [measuring.ask(), measuring.ask()] == [Failed("budget")] * 2 and len(measuring.factory.requests) == 1


@pytest.mark.parametrize("day", [None, "2027-01-15", datetime(2027, 1, 15, 8, 0), 20270115])
def test_v2c_without_a_true_day_no_door_opens(day: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    new_process(monkeypatch)
    lines: list[str] = []
    with pytest.raises(TypeError, match="^a measuring door needs a date$"):
        claude.measuring_door(str(tmp_path / "none"), lines.append, day)
    assert claude._open_door is None and lines == []


def test_v2c_the_measuring_door_is_the_one_door_of_its_process(measuring: World, tmp_path: Path) -> None:
    path, other = str(tmp_path / "none"), FIXED + timedelta(days=1)
    for again in (lambda: Door(path, print), lambda: claude.measuring_door(path, print, other)):
        with pytest.raises(RuntimeError, match="^one door per process$"):
            again()
    assert isinstance(measuring.ask(), Answer)  # still open, still on its day


def test_v2c_an_open_normal_door_gets_no_fixed_day(world: World, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="^one door per process$"):
        claude.measuring_door(str(tmp_path / "none"), print, FIXED)
    assert ask(world.door, "verstehen", filtered("Mika"), FIXED) == Failed("date")  # type: ignore[arg-type]
    assert isinstance(world.ask(), Answer) and "measuring" not in str(world.lines)


def test_v2c_the_day_is_given_once_and_only_to_the_measuring_door(measuring: World) -> None:
    assert list(inspect.signature(Door).parameters) == ["key_file", "log"]
    assert list(inspect.signature(claude.measuring_door).parameters) == ["key_file", "log", "day"]
    assert type(measuring.door) is Door and not hasattr(measuring.door, "__dict__")
    assert [name for name in dir(measuring.door) if not name.startswith("__")] == ["stats"]
