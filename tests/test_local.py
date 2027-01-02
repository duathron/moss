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
from confirm_world import M1, M2
from llm_world import FakeClock
from local_world import Home, Small
from memory_world import active, plan, step
from test_keep import three_occasions
from test_smoke import enrolled, run_moss
from thinking_store import family_store, link
from thinking_world import outlook_answer

from moss import brain, chat, chat_match, chat_plans, cli_text, keep, local, memory, notify, release, store, thinking
from moss.__main__ import ahead, looks_ahead
from moss.claude import Answer
from moss.privacy import Name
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
def test_what_the_model_keeps_here_never_goes_to_claude(home: Home, small: Small, is_on: bool) -> None:
    """Not the message, not an order, and not after a restart, when the model finds nothing in the single parts. Without
    the model all of it leaves: the door of these tests works."""
    small.ill = ("schreit", "Schlaftagebuch", "Schreibaby")
    events(home, "Schreibaby Treff", "Waldtag")
    home.start(small if is_on else None)
    said = home(CRIES)
    assert ("bleibt hier auf dem Gerät" in said) is is_on and "Gesundheit" not in said
    assert ("bleibt hier auf dem Gerät" in home(VISIT)) is is_on
    assert "eingeplant" in home("ja 8")
    small.ill = ("Schreibaby",)
    home.start(small if is_on else None)  # what it has said is forgotten
    assert ("bleibt hier auf dem Gerät" in home("denk 8")) is is_on
    home(FEAST)
    looks = looks_ahead(home.conn)
    home.see_all(looks)
    told = sunday(home)
    assert home.out.has("Sommerfest") and home.out.has("Waldtag") and "Schreibaby Treff" in told
    for word in ("schreit", "mitnehmen", "Treffen mit Frau", "Treff,"):
        assert home.out.has(word) is not is_on, word


@pytest.mark.parametrize("is_ill", [False, True])
def test_a_yes_of_the_model_is_no_word_about_health(home: Home, small: Small, is_ill: bool) -> None:
    """It stays here, and that is all: no briefing, no list and no question calls it health, for neither parent. The
    other way round, what the word lists find has its words as before."""
    small.ill = ("Opa",)
    title, event = ("Kinderarzt Mika", "Zahnarzt Lina") if is_ill else ("Mika bei Opa", "Lina bei Opa")
    events(home, event, "Waldtag")
    home.start(small)
    home.see_all(looks_ahead(home.conn))
    said = [home(f"Morgen früh ist {title}, das wird etwas hektisch"), home(f"plane {title} am 22.1.: Tasche packen")]
    [(number, step_id)] = home.conn.execute("SELECT entry_id, id FROM step ORDER BY id DESC LIMIT 1").fetchall()
    said += [home(f"ja {number}"), home(f"denk {number}"), home(f"zeig {number}", me=M2), sunday(home)]
    assert event in said[-1] and "Waldtag" in said[-1] and title not in "".join(home.out.sent)
    said.append(home(f"erledigt {step_id}", me=M2))
    assert any("Gesundheit" in one for one in said) is is_ill
    assert ("Folgetermin" in said[-1]) is is_ill and ("fürs nächste Jahr merken" in said[-1]) is not is_ill
    assert memory.entry(home.conn, M1, number).health  # type: ignore[union-attr]
    assert not home.out.has(event, title)


@pytest.mark.parametrize("is_long", [False, True])
def test_the_word_lists_say_why_and_the_model_does_not(home: Home, small: Small, is_long: bool) -> None:
    small.ill = ("Opa",)
    home.start(small)
    more = "\nBitte denkt an die Decke." if is_long else ""
    said = home(f"Lina ist heute irgendwie bei Opa{more}")
    assert said == (cli_text.STAYS_HERE_LONG_TEXT if is_long else cli_text.STAYS_HERE_TEXT)
    said = home(f"Opa hat irgendwie Fieber{more}")
    assert said.startswith(cli_text.HEALTH_LONG_TEXT if is_long else cli_text.HEALTH_TEXT)
    assert not home.out.sent


def test_an_order_written_again_marks_the_plan_that_is_there(home: Home, small: Small) -> None:
    home(VISIT)
    small.ill = ("Schlaftagebuch mitnehmen bis",)  # only the whole order, no single step
    home.start(small)
    assert "gibt es schon genau so" in home(VISIT)
    home.start(small)
    before = len(home.out.sent)
    assert "bleibt hier auf dem Gerät" in home("denk 8") and len(home.out.sent) == before


def test_a_yes_for_a_plan_from_before_the_model_stays(home: Home, small: Small) -> None:
    home(VISIT)
    small.ill = ("Schlaftagebuch",)
    home.start(small)
    before = len(home.out.sent)
    assert "bleibt hier auf dem Gerät" in home("denk 8")
    small.ill = ()
    home.start(small)
    assert "bleibt hier auf dem Gerät" in home("denk 8") and len(home.out.sent) == before


def test_a_yes_counts_for_the_very_same_text(home: Home, small: Small) -> None:
    """Something harmless on its own is free after a letter that was held back, but no part of the letter goes out by
    the way of the letter. An appointment with a name marks nothing else that has the name in it."""
    small.ill = lambda text: text == "Mika" or "kratzen" in text
    events(home, "Mika")
    home(FEAST)
    home("ja 8")
    home.start(small)
    home.see_all(looks_ahead(home.conn))
    letter = "Liebe Eltern,\nam 20.2. ist Laternenfest. Bitte Kuchen mitbringen.\nMehrere Kinder kratzen sich am Kopf."
    home(letter)
    home("plane das")
    home("plane Laternenfest am 20.2.: Kuchen mitbringen, Kopf kratzen")
    assert not home.out.has("Laternenfest", "Kuchen")
    [(marked,)] = home.conn.execute("SELECT health FROM entry WHERE kind = 'plan' AND id > 9").fetchall()
    assert marked
    for text in ("antwort 8: Bitte Kuchen mitbringen", "fertig", "Merk dir: Kuchen mitbringen", "ja"):
        home(text)
    assert "Kuchen mitbringen" in home.out.sent[-1]
    home("plane Geburtstag Mika am 6.3.: Gäste einladen")
    assert home.out.has("Gäste einladen")
    new = home.conn.execute("SELECT health FROM entry ORDER BY id DESC LIMIT 2").fetchall()
    assert new == [(0,), (0,)]


def test_a_part_of_something_held_back_stays_if_no_answer_comes(home: Home, small: Small) -> None:
    small.ill = ("Schlaftagebuch",)
    home.start(small)
    home(VISIT)
    small.how = "x"
    home("Kuchen kaufen")
    assert not home.out.has("Kuchen")
    home("plane Basar am 6.3.: Lampen kaufen")  # everything else is as without the model
    assert home.out.has("Lampen")
    home("Merk dir: Kuchen kaufen")
    home("ja")
    [new] = home.conn.execute("SELECT kind, health FROM entry ORDER BY id DESC LIMIT 1").fetchall()
    assert new == ("fact", 0)  # held for now, but nobody has said that it has to stay


@pytest.mark.parametrize("kind", ["routine", "answer", "title"])
@pytest.mark.parametrize("is_on", [True, False])
def test_what_was_stored_before_the_model_came_waits_for_it(home: Home, small: Small, kind: str, is_on: bool) -> None:
    text = "Das Grünzeug wäre dann fertig"
    home.out.read = {text: ("erledigt", None, "Das Grünzeug")}
    home(FEAST)
    home("ja 8")
    act = "plane Radtour am 27.2.: Route suchen"
    if kind == "routine":
        home("Milchpumpe reinigen jeden Samstag")
        home("ja")
    elif kind == "answer":
        memory.keep_answers(home.conn, M1, 8, [(None, "Milchpumpe nicht vergessen")], home.ts)
        act = "vorbereiten 8: Einladung"
    else:
        home("plane Milchpumpe Treffen am 28.2.: Teller holen")
        home("ja 11")
        act = text
    small.ill = ("Milchpumpe",)
    home.start(small if is_on else None)
    home(text)
    home.see_all(looks_ahead(home.conn))  # now it has seen the steps, and knows the title only if it was asked
    before = len(home.out.sent)
    home(act)
    assert len(home.out.sent) > before
    assert any("Milchpumpe" in one for one in home.out.sent[before:]) is not is_on


def test_a_yes_for_a_rule_or_a_fact_is_stored_with_it(home: Home, small: Small) -> None:
    small.ill = ("Milchpumpe",)
    home.start(small)
    home("Merk dir: Die Milchpumpe steht im Keller")
    home("ja")
    newest = "SELECT health FROM entry WHERE kind = 'fact' ORDER BY id DESC LIMIT 1"
    assert home.conn.execute(newest).fetchall() == [(1,)]
    keep.offer_rule(home.conn, three_occasions(home.conn)[1], "Die Milchpumpe kommt immer mit", home.ts)
    assert home.conn.execute(newest).fetchall() == [(1,)]
    assert home.conn.execute("SELECT count(*) FROM entry WHERE health = 1").fetchall() == [(2,)]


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


def test_of_several_answers_only_the_one_held_back_stays(home: Home, small: Small) -> None:
    asked = ("Wer kommt?", "Wann geht es los?", "Was fehlt noch?")
    active(home.conn, plan("Sommerfest", target_on=date(2027, 2, 20), steps=(step("Salat machen"),), questions=asked))
    small.ill = ("schläft",)
    home.start(small)
    home("zeig 8")
    said = home("antwort 8: a) Oma und Opa b) Um drei, wenn Papa schläft c) Teller")
    assert "Das bleibt hier auf dem Gerät, das nehme ich nicht mit." in said and "Teller" in said
    home("fertig")
    assert "Teller" in home.out.sent[-1] and "Oma und Opa" in home.out.sent[-1] and not home.out.has("schläft")


def test_on_sunday_the_model_sees_the_appointments_on_the_spot(
    home: Home, small: Small, monkeypatch: pytest.MonkeyPatch
) -> None:
    small.ill = ("Schreibaby",)
    events(home, "Schreibaby Treff", "Waldtag")
    home.start(small)
    local.here()._spent = local.LONGEST  # what the message before it took does not count
    said = sunday(home)
    assert home.out.has("Waldtag") and not home.out.has("Treff,") and "• Di 26.01. Schreibaby Treff\n" in said
    home.start(small)
    calendar = thinking.shared_calendar(home.conn, home.now.date())
    [block] = thinking.outlook(home.conn, calendar, home.ts).blocks
    monkeypatch.setattr(thinking, "_ask_claude", lambda *_: Answer(json.dumps(outlook_answer()), 1, 1))
    done = thinking.judge(home.conn, None if home.engine is None else home.engine.door, block, calendar, home.ts)
    assert [(one.title, one.reason) for one in done.rest] == [("Schreibaby Treff", "unjudged")]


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


def test_an_answer_held_back_stays_and_the_others_go(home: Home, small: Small) -> None:
    """Also one that was noted while nobody could say so."""
    home(FEAST)
    home("antwort 8: Oma schläft schlecht")
    home("antwort 8: Decke hat Tante Ute")
    small.ill = ("schläft",)
    home.start(small)
    said = home("fertig")
    assert "„Oma schläft schlecht“ bleibt hier auf dem Gerät, das nehme ich nicht mit." in said
    assert home.out.has("Decke hat") and not home.out.has("schläft")
    assert "bleibt hier auf dem Gerät" in home("antwort 8: Papa schläft auch nicht")
    home("fertig")
    assert not home.out.has("schläft")


def test_an_answer_nobody_could_judge_stays_with_the_message_held_back(home: Home, small: Small) -> None:
    def breaks(text: str) -> bool:
        if "a)" not in text:
            small.how = "x"  # from the next question on
        return True

    asked = ("Wer kommt?", "Was fehlt noch?", "Wann?")
    active(home.conn, plan("Sommerfest", target_on=date(2027, 2, 20), steps=(step("Salat machen"),), questions=asked))
    small.ill = breaks
    home.start(small)
    home("zeig 8")
    assert "bleibt hier auf dem Gerät" in home("antwort 8: a) Oma schläft b) Teller c) Becher")
    assert not memory.notes(home.conn, M1)
    home("fertig")
    assert not home.out.has("Teller", "Becher")


def test_the_word_lists_come_first_and_a_no_changes_nothing(home: Home, small: Small) -> None:
    cries = CRIES.replace("Mika", "Kind")
    home.start(small)
    said = home("Mika hat seit gestern Fieber")
    assert "klingt nach Gesundheit" in said and not small.judged() and not home.out.sent
    local.here()._spent = local.LONGEST  # what an older message took does not count
    home(CRIES)
    assert small.judged() == [cries] and len(home.out.sent) == 1
    home(CRIES)
    assert small.judged() == [cries]  # not a second time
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
    looks(lambda: len(small.judged()) == 2)  # a message ends it
    assert len(small.judged()) == 2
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
    model.stays("Laterne")
    model.stays("Die Laterne hängt am Tor im Hof. " * 8)  # many sentences, few characters
    assert limits == [6.0, 22.0]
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
    assert not model.may_go("Decke")  # and what it has not seen still waits
    small.how = None
    small.ill = ("Kerzen",)
    assert model.stays("Kerzen")  # no pause has begun


def test_nobody_waits_longer_than_half_a_minute_for_one_message(small: Small, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock(0.0)

    def exchange(self: local.Model, question: dict[str, str], limit: float, stop: object) -> bytes:
        clock.now += min(4.0, limit)
        if limit <= 4:
            raise TimeoutError
        return json.dumps({"ja": "kratzt" in question["text"]}).encode()

    monkeypatch.setattr(local.Model, "_exchange", exchange)
    model = local.Model(small.path, clock)
    letter = " ".join(f"Die Laterne hängt am Tor im Hof {n}." for n in range(100)) + " "
    assert not model.stays(letter + "Mika kratzt sich.") and clock.now == 30
    assert not model.any_stays(["Kerzen", "Decke"]) and clock.now == 30
    assert not model.may_go("Kerzen")
    model.begin(tuple)
    assert not model.stays(letter + "Mika kratzt sich.") and clock.now == 36  # it goes on where it has ended
    model.begin(tuple)
    assert model.stays("Mika kratzt sich. " + letter) and clock.now == 40  # a yes in time counts
    model.begin(tuple)
    assert model.any_stays(["Kerzen", "Mika kratzt", "Decke", "Teller"]) and clock.now == 52  # up to the first yes


def test_a_model_that_is_silent_or_always_loading_is_left_alone(small: Small, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local, "HEALTH", 0.1)
    clock = FakeClock(0.0)
    model = local.Model(small.path, clock)
    small.how = "stumm"
    for text in ("Lampen", "Becher"):
        model._spent = local.LONGEST - 0.05
        model.stays(text)
    assert not model.may_go("Salat")  # they had no time of their own, that says nothing about the model
    model.begin(tuple)
    small.asked.clear()
    for text in ("Kerzen", "Decke", "Teller"):
        assert not model.stays(text)
    assert small.judged() == ["Kerzen", "Decke"]  # then a pause
    clock.now += 60
    small.how = '{"fehler": "startet"}'
    model = local.Model(small.path, clock)
    model.stays("Kerzen")
    assert not model.may_go("Decke")
    clock.now += 601
    model.stays("Kerzen")
    assert model.may_go("Decke")


def test_moss_says_that_it_thinks_before_the_model_is_asked(home: Home, small: Small) -> None:
    home.start(small)
    seen: list[list[str]] = []
    home.wait = lambda text: seen.append(small.judged())
    home(VISIT)
    assert seen == [[]] and small.judged()
    home.start(None)
    home(FEAST)
    home.start(small)
    small.asked.clear()
    seen.clear()
    home("denk 11")
    assert seen == [[]] and small.judged()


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
    names = partial(chat._family, home.conn, M1)
    for text, is_here in (("Demnächst steht wieder ein Fest an", False), ("Die Decke liegt schon im Auto", True)):
        assert brain.understand(text, home.now, None, names, local.here()).is_here is is_here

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
    assert "Meinst du „Decke suchen“ (10)?" in say("Die Decke liegt schon im Auto")
    say("nein")
    assert "Pause" in say("Ruhe jetzt bitte mal für eine Weile")
    assert say("Demnächst steht wieder ein Fest an") == without
    assert not home.out.has("Laterne")


def test_a_reading_that_leads_to_nothing_leaves_nothing_behind(home: Home, small: Small) -> None:
    """Else moss would wait ten minutes for a name nobody was asked for, and a plan would lose its `ok`."""
    text = "Lass das mit der Trompete einfach"
    small.read = {text: ("vergessen", None, "der Trompete")}
    home(FEAST, engine=False)
    said, seen = [], []
    for there in (None, small):
        home.start(there)
        said.append([home(one, engine=False) for one in ("zeig 8", text, "nein", "Der Kuchen ist da", "nein")])
        seen.append(home.conn.execute("SELECT * FROM asking").fetchall())
    assert said[0] == said[1] and seen == [[], []]
    chat_plans._state(M1).belongs = belongs = chat_plans.Belongs(home.ts, None, "x")
    wish = brain.Wish("vergessen", None, "der Trompete")
    assert chat._read_here(home.conn, M1, text, home.ts, wish) is None
    assert chat_plans._state(M1).belongs is belongs


def test_the_program_finds_the_model_in_its_home(tmp_path: Path, small: Small) -> None:
    small.read = {LANTERN: ("erinnerung", "Morgen um 9", "die Laterne")}
    args = ["--channel", "cli", "--db", enrolled(tmp_path)]
    done = run_moss(args, f"{LANTERN}\n".encode(), HOME=small.folder.name)
    assert "09:00 Uhr an „die Laterne“ erinnern?" in done.stdout.decode() and done.returncode == 0


# ---- roles instead of names --------------------------------------------------------------------------------------


def test_of_the_talk_it_reads_roles_and_claude_reads_what_it_always_has(
    home: Home, small: Small, caplog: pytest.LogCaptureFixture
) -> None:
    said = "Jonas holt morgen Kuchen für Mika"
    with caplog.at_level(logging.DEBUG):
        home(said)  # without the model
        home.start(small)
        home(said)
    assert small.judged() == ["Elternteil holt morgen Kuchen für Kind"]
    assert len(home.out.sent) == 2 and home.out.sent[0] == home.out.sent[1]
    assert not any(word in "".join((*home.out.sent, *home.out.lines, caplog.text)) for word in ("Elternteil", "Kind "))


def test_a_title_it_reads_as_it_stands_and_that_says_nothing_of_a_message(home: Home, small: Small) -> None:
    title, child = "Mika Training fällt aus", "Kind Training fällt aus"
    events(home, title, "Laterne")
    home.start(small)
    home("Hallo")  # from here on the names are known
    home.see_all(looks_ahead(home.conn))
    assert title in small.judged() and child not in small.judged()
    small.asked.clear()
    model = local.here()
    assert not model.is_yes("Laterne") and small.judged() == []  # without a name it is the same question
    assert not model.is_yes(title) and small.judged() == [child]
    small.asked.clear()
    home.start(small)
    home("Hallo")
    model = local.here()
    model.judge([title], 60)
    assert not model.any_stays([title, "Kerzen"]) and not model.is_yes(f"{title}, oder?")
    assert small.judged() == [title, "Kerzen", f"{child}, oder?"]
    assert not model.any_stays(["Mika Fußball", "Mika Schach"]) and small.judged()[-1] == "Mika Fußball\nMika Schach"
    assert not model.is_yes("Mika malt") and model.may_go("Mika malt")  # said and then stored: not asked about again


def test_with_another_list_of_names_only_a_no_to_roles_is_forgotten(small: Small) -> None:
    def name(role: str, called: str) -> Name:
        return Name("person", called, (), role, None)

    model, mika, ute = local.Model(small.path, FakeClock(1000.0)), name("kind", "Mika"), name("verwandte", "Ute")
    small.ill = ("schläft",)
    texts = ["Mika schläft nicht", "Mika malt mit Ute", "Kerzen für Ute", "Kerzen"]
    found = {}
    for names in ([mika], [mika], [mika, ute], [ute, mika]):
        model.begin(lambda names=names: names)
        assert [model.is_yes(text) for text in texts] == [True, False, False, False]
        found[len(found)] = small.judged()
        small.asked.clear()
    assert found == {
        0: ["Kind schläft nicht", "Kind malt mit Ute", "Kerzen für Ute"],  # "Kerzen" is a part of that
        1: [],
        2: ["Kind malt mit jemand", "Kerzen für jemand"],
        3: [],
    }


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
