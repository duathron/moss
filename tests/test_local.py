"""The small model on the device (part W11-2): the guard in front of Claude, and understanding without Claude. The model
is a stand-in behind a real Unix socket, Claude's door is the real one with a transport that keeps what would leave."""

import json
import logging
import time
from collections.abc import Iterator
from datetime import date, datetime
from functools import partial
from pathlib import Path

import pytest
from confirm_world import M2
from local_world import Home, Small
from memory_world import active, plan, step
from test_smoke import enrolled, run_moss
from thinking_store import family_store, link
from thinking_world import outlook_answer

from moss import chat_match, local, notify, release, store, thinking
from moss.__main__ import ahead, looks_ahead
from moss.claude import Answer
from moss.scheduler import TZ

CRIES = "Mika schreit seit Tagen jede Nacht stundenlang"
VISIT = "plane Treffen mit Frau Schulz am 20.2.: Schlaftagebuch mitnehmen bis 19.2., Kuchen kaufen"
FEAST = "plane Sommerfest am 27.2.: Salat machen, Decke suchen"
LANTERN = "Morgen um 9 will ich an die Laterne denken"
CAKE = "Der Kuchen fürs Fest liegt schon im Schrank"
SUNDAY = datetime(2027, 1, 17, 17, 0, tzinfo=TZ)


@pytest.fixture
def small() -> Iterator[Small]:
    made = Small()
    yield made
    made.close()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Home]:
    for conn in family_store(tmp_path):
        link(conn, "Erika Muster", "Jonas Muster")
        made = Home(conn)
        monkeypatch.setattr("moss.__main__.wall_clock", partial(getattr, made, "now"))
        yield made


def events(home: Home, *titles: str) -> None:
    store.allow_calendar(home.conn, 1, "family", None)
    [one] = store.calendars(home.conn)
    rows = [(f"2027-01-{26 + n}", None, None, title) for n, title in enumerate(titles)]
    store.replace_appointments(home.conn, one, rows, home.ts)


def sunday(home: Home, minutes: tuple[int, ...] = (*range(20), 60)) -> str:
    """The rounds of a Sunday from 17:00 on. The briefing is at 18:00."""
    home.clock.now += (SUNDAY - home.now).total_seconds()
    home.now = SUNDAY
    home.conn.execute("UPDATE calendar SET read_at = ? WHERE read_at IS NOT NULL", (home.ts + 3500,))
    told: list[str] = []
    round_ = notify.Round(
        home.conn, "cli", None, lambda out: told.append(out.text), lambda member: None, ahead(home.engine)
    )
    for minute in minutes:
        round_.run(home.ts + 60 * minute)
    return "\n".join(told)


# ---- the guard ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("is_on", [True, False])
def test_what_the_model_takes_for_health_never_goes_to_claude(home: Home, small: Small, is_on: bool) -> None:
    """Not the message, not an order, and not after a restart, when the model finds nothing in the single parts. Without
    the model all of it leaves: the door of these tests works."""
    small.ill = ("schreit", "Schlaftagebuch", "Schreibaby")
    events(home, "Schreibaby Treff", "Waldtag")
    home.start(small if is_on else None)
    said = home(CRIES)
    assert ("klingt nach Gesundheit" in said) is is_on
    assert ("klingt nach Gesundheit" in home(VISIT)) is is_on
    assert "eingeplant" in home("ja 8")
    small.ill = ("Schreibaby",)
    home.start(small if is_on else None)  # what it has said is forgotten
    assert ("hat mit Gesundheit zu tun" in home("denk 8")) is is_on
    home(FEAST)
    looks = looks_ahead(home.conn)
    home.see_all(looks)
    told = sunday(home)
    assert home.out.has("Sommerfest") and home.out.has("Waldtag") and "Schreibaby Treff" in told
    for word in ("schreit", "mitnehmen", "Treffen mit Frau", "Treff,"):
        assert home.out.has(word) is not is_on, word


def test_an_order_written_again_marks_the_plan_that_is_there(home: Home, small: Small) -> None:
    home(VISIT)
    small.ill = ("Schlaftagebuch mitnehmen bis",)  # only the whole order, no single step
    home.start(small)
    assert "gibt es schon genau so" in home(VISIT)
    home.start(small)
    before = len(home.out.sent)
    assert "hat mit Gesundheit zu tun" in home("denk 8") and len(home.out.sent) == before


def test_a_yes_for_a_plan_from_before_the_model_stays(home: Home, small: Small) -> None:
    home(VISIT)
    small.ill = ("Schlaftagebuch",)
    home.start(small)
    before = len(home.out.sent)
    assert "hat mit Gesundheit zu tun" in home("denk 8")
    small.ill = ()
    home.start(small)
    assert "hat mit Gesundheit zu tun" in home("denk 8") and len(home.out.sent) == before


def test_a_message_held_back_leads_to_no_offer_to_think(home: Home, small: Small) -> None:
    text = "Morgen um 9 will ich an die Milchpumpe denken"
    assert "Soll ich da mitdenken?" in home(text)
    home("nein")
    small.ill = ("Milchpumpe",)
    home.start(small)
    before = len(home.out.sent)
    assert "mitdenken" not in home(text)
    home("ja")
    assert not [one for one in home.out.sent[before:] if "Milchpumpe" in one]


def test_of_several_answers_only_the_one_about_health_stays(home: Home, small: Small) -> None:
    asked = ("Wer kommt?", "Wann geht es los?", "Was fehlt noch?")
    active(home.conn, plan("Sommerfest", target_on=date(2027, 2, 20), steps=(step("Salat machen"),), questions=asked))
    small.ill = ("schläft",)
    home.start(small)
    home("zeig 8")
    said = home("antwort 8: a) Oma und Opa b) Um drei, wenn Papa schläft c) Teller")
    assert "Gesundheit" in said and "Teller" in said
    home("fertig")
    assert "Teller" in home.out.sent[-1] and "Oma und Opa" in home.out.sent[-1] and not home.out.has("schläft")


def test_on_sunday_the_model_sees_the_appointments_on_the_spot(
    home: Home, small: Small, monkeypatch: pytest.MonkeyPatch
) -> None:
    small.ill = ("Schreibaby",)
    events(home, "Schreibaby Treff", "Waldtag")
    home.start(small)
    said = sunday(home)
    assert home.out.has("Waldtag") and not home.out.has("Treff,") and "„Schreibaby Treff“" in said
    home.start(small)
    calendar = thinking.shared_calendar(home.conn, home.now.date())
    [block] = thinking.outlook(home.conn, calendar, home.ts).blocks
    monkeypatch.setattr(thinking, "_ask_claude", lambda *_: Answer(json.dumps(outlook_answer()), 1, 1))
    done = thinking.judge(home.conn, None if home.engine is None else home.engine.door, block, calendar, home.ts)
    assert [(one.title, one.reason) for one in done.rest] == [("Schreibaby Treff", "health")]


def test_a_message_held_back_is_read_here_and_leaves_no_way_out(
    home: Home, small: Small, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing behind the message asks Claude either: no second look at what is meant, no plan, and no yes later."""
    home(FEAST)
    home("ja 8")
    before = len(home.out.sent)
    small.ill = ("Still", "Kuchen")
    small.read = {
        CAKE: ("erledigt", None, "Der Kuchen fürs Fest"),
        "Das mit dem Stilltreff rückt näher": ("vorhaben", None, "dem Stilltreff"),
    }
    home.start(small)
    looked: list[str] = []
    monkeypatch.setattr(chat_match, "look_again", lambda conn, member, text, *_: looked.append(text))
    for text in (CAKE, "ja", "Das mit dem Stilltreff rückt näher", "ja", "Lag am Stillen, wie immer"):
        assert "eingeplant" not in home(text)
    assert not {CAKE, "Lag am Stillen, wie immer"} & {*looked}
    assert not [one for one in home.out.sent[before:] if "Kuchen" in one or "Still" in one]
    home.start(None)
    home(CAKE)
    assert home.out.has("Kuchen")


def test_an_answer_about_health_stays_and_the_others_go(home: Home, small: Small) -> None:
    """Also one that was noted while nobody could say so."""
    home(FEAST)
    home("antwort 8: Oma schläft schlecht")
    home("antwort 8: Decke hat Tante Ute")
    small.ill = ("schläft",)
    home.start(small)
    said = home("fertig")
    assert "„Oma schläft schlecht“ klingt nach Gesundheit, das nehme ich nicht mit." in said
    assert home.out.has("Decke hat") and not home.out.has("schläft")
    assert "klingt nach Gesundheit" in home("antwort 8: Papa schläft auch nicht")
    home("fertig")
    assert not home.out.has("schläft")


def test_the_word_lists_come_first_and_a_no_changes_nothing(home: Home, small: Small) -> None:
    home.start(small)
    said = home("Mika hat seit gestern Fieber")
    assert "klingt nach Gesundheit" in said and not small.judged() and not home.out.sent
    home(CRIES)
    assert small.judged() == [CRIES] and len(home.out.sent) == 1
    home(CRIES)
    assert small.judged() == [CRIES]  # not a second time
    home.out.read = {LANTERN: ("erinnerung", "Morgen um 9", "die Laterne")}
    small.asked.clear()
    assert "09:00 Uhr an „die Laterne“ erinnern?" in home(LANTERN)
    assert small.asked == [("gesundheit", LANTERN)]  # Claude has read it


def test_beside_something_else_only_goes_what_the_model_has_seen(home: Home, small: Small) -> None:
    """Not yet seen is left out, then it goes along. A model that says yes to everything leaves nothing of a parent."""
    home(FEAST)
    home("ja 8")
    order = "plane Flohmarkt am 6.3.: Tisch leihen"
    home.start(small)
    home(order)
    assert home.out.has("Flohmarkt") and not any("Sommerfest" in one and "Flohmarkt" in one for one in home.out.sent)
    looks = looks_ahead(home.conn)
    looks(lambda: False)
    assert len(small.judged()) == 2  # one text each time
    home.see_all(looks)
    home("plane Radtour am 13.3.: Route suchen")
    assert "Radtour" in home.out.sent[-1] and "Sommerfest" in home.out.sent[-1]
    small.ill = ("",)
    home.start(small)
    home.see_all(looks_ahead(home.conn))
    before = len(home.out.sent)
    for text in ("denk 8", "plane Zirkus am 20.3.: Karten holen", CRIES, CAKE):
        home(text)
    sunday(home)
    typed = ("Sommerfest", "Salat", "Radtour", "Zirkus", "Flohmarkt", "Betreuung", "Kuchen", "schreit")
    assert not [one for one in home.out.sent[before:] if any(word in one for word in typed)]


def test_the_list_of_the_second_look_has_only_what_the_model_has_seen(home: Home, small: Small) -> None:
    home(FEAST)
    home("ja 8")
    text = "Das Grünzeug wäre dann fertig"
    home.out.read = {text: ("erledigt", None, "Das Grünzeug")}
    home.start(small)
    home(text)
    assert home.out.sent[-1].count("Texte") == 1 and "Salat" not in home.out.sent[-1]
    home.see_all(looks_ahead(home.conn))
    home(text)
    assert "Salat machen" in home.out.sent[-1]


# ---- without an answer -------------------------------------------------------------------------------------------

TALK = (CRIES, VISIT, "ja 8", LANTERN, "nein", "denk 8", CAKE, "Läuft alles?")


@pytest.mark.parametrize(
    "how",
    ["gone", "stumm", " ", "{}", '{"ja": 1}', '{"ja": true, "x": 1}', '{"fehler": "modell"}'],
)
def test_without_a_usable_answer_all_is_as_without_the_model(
    tmp_path: Path, small: Small, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    for name in ("HEALTH", "FURTHER", "READING"):
        monkeypatch.setattr(local, name, 0.1)
    small.how = how
    if how == "gone":
        small.close()
    seen = []
    for there in (None, small):
        (folder := tmp_path / f"{len(seen)}").mkdir()
        for conn in family_store(folder):
            home = Home(conn)
            home.start(there)
            begun = time.monotonic()
            seen.append(([home(text) for text in TALK], home.out.sent))
            assert time.monotonic() - begun < 5
    assert seen[0] == seen[1] and len(seen[0][1]) >= 4


def test_a_long_letter_gets_more_time_and_a_message_ends_work_in_the_background(
    small: Small, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter(range(1000))
    model = local.Model(small.path, lambda: next(clock))
    limits = []
    real = local.Model._exchange

    def exchange(self: local.Model, question: dict[str, str], limit: float, stop: object) -> bytes:
        limits.append(limit)
        return real(self, question, limit, stop)  # type: ignore[arg-type]

    monkeypatch.setattr(local.Model, "_exchange", exchange)
    model.health("Laterne")
    model.health("Die Laterne hängt am Tor im Hof. " * 8)  # many sentences, few characters
    model.health("Laterne am Tor. " * 256)
    assert limits == [6.0, 22.0, 90.0]
    small.how = "stumm"
    model.see_later(["Kerzen", "Decke"])
    begun = time.monotonic()
    for _ in range(3):
        model.idle(lambda: time.monotonic() > begun + 0.2)
    assert time.monotonic() - begun < 1.5 and model.has_waiting()
    small.how = "x"
    for _ in range(3):
        model.idle(lambda: False)
        model._idle_from = 0.0
    small.how = None
    small.ill = ("Kerzen",)
    assert model.health("Kerzen")  # no pause has begun


def test_what_nobody_asked_for_waits_for_a_model_that_is_loading(home: Home, small: Small) -> None:
    events(home, "Waldtag")
    small.how = '{"fehler": "startet"}'
    home.start(small)
    sunday(home, (0, 1, 2))
    assert not home.out.sent
    small.how = None
    home.see_all(looks_ahead(home.conn))
    sunday(home, (0, 1, 2))
    assert home.out.has("Waldtag")


def test_a_model_that_is_gone_for_an_hour_is_named(home: Home, small: Small) -> None:
    home.start(small)
    small.how = '{"fehler": "modell"}'
    before = home("Läuft alles?")
    assert "Sprachmodell" not in before
    assert "Sprachmodell auf dem Raspberry Pi antwortet seit über einer Stunde nicht" in home("Läuft alles?", after=61)
    small.how = None
    assert "Sprachmodell" not in home("Läuft alles?")


# ---- reading without Claude --------------------------------------------------------------------------------------


def test_the_model_reads_what_claude_does_not(home: Home, small: Small) -> None:
    home(FEAST, engine=False)
    home("ja 8", engine=False)
    small.read = {
        LANTERN: ("erinnerung", "Morgen um 9", "die Laterne"),
        "Am Freitag um 15 Uhr muss ich an Mikas Laterne denken": (
            "erinnerung",
            "Am Freitag um 15 Uhr",
            "Mikas Laterne",
        ),
        "Übermorgen um 8 will ich an die Kerzen denken": ("erinnerung", "Übermorgen um 8", "die Trompete"),
        "Ich soll morgn an die Laterne denken um 9 Uhr": ("erinnerung", "um 9 Uhr", "die Laterne"),
        "Die Decke liegt schon im Auto": ("erledigt", None, "Die Decke"),
        "Ruhe jetzt bitte mal für eine Weile": ("pause", None, None),
        "Demnächst steht wieder ein Fest an": ("vorhaben", None, "ein Fest"),
    }
    without = home("Demnächst steht wieder ein Fest an", engine=False)
    home.start(small)

    def say(text: str) -> str:
        return home(text, engine=False)

    assert say(LANTERN) == "Soll ich dich am Sa, 16.01.2027 um 09:00 Uhr an „die Laterne“ erinnern?"
    assert "Gespeichert ist nichts" in say("nein")
    assert "15:00 Uhr an „Mikas Laterne“ erinnern?" in say("Am Freitag um 15 Uhr muss ich an Mikas Laterne denken")
    say("nein")
    assert "Trompete" not in say("Übermorgen um 8 will ich an die Kerzen denken")
    said = say("Ich soll morgn an die Laterne denken um 9 Uhr")
    assert "Wann" in said and "15.01." not in said
    say("nein")
    assert "Meinst du 10 „Decke suchen“?" in say("Die Decke liegt schon im Auto")
    say("nein")
    assert "Pause" in say("Ruhe jetzt bitte mal für eine Weile")
    assert say("Demnächst steht wieder ein Fest an") == without
    assert not home.out.has("Laterne")


def test_the_program_finds_the_model_in_its_home(tmp_path: Path, small: Small) -> None:
    small.read = {LANTERN: ("erinnerung", "Morgen um 9", "die Laterne")}
    args = ["--channel", "cli", "--db", enrolled(tmp_path)]
    done = run_moss(args, f"{LANTERN}\n".encode(), HOME=small.folder.name)
    assert "09:00 Uhr an „die Laterne“ erinnern?" in done.stdout.decode() and done.returncode == 0


# ---- what it knows stays here ------------------------------------------------------------------------------------


def test_no_text_and_no_verdict_is_told(home: Home, small: Small, caplog: pytest.LogCaptureFixture) -> None:
    small.ill = ("schreit",)
    home.start(small)
    with caplog.at_level(logging.DEBUG):
        home(CRIES)
        small.how = "x"
        home(LANTERN)
    assert "schreit" not in caplog.text + repr(local.here()) + repr(home.engine) + "".join(home.out.lines)
    assert "klingt" not in home("Hallo", me=M2)


def test_a_change_of_this_module_keeps_the_release() -> None:
    bound = release.bound_files(Path(local.__file__).parent)
    assert "brain.py" in bound and "local.py" not in bound
