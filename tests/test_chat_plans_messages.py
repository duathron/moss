"""Part V8, task 5: 65 messages for a new plan as parents may type them, and what each of them means.

A reading that is wrong must not happen: moss asks instead. The command it prints then has to bring back the same title
and the same steps as soon as the days stand in it. Today is Friday, 15.01.2027.
"""

import itertools
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, NOW, NOW_DT, World
from memory_world import active, dump, rhythm

from moss import chat, chat_facts, chat_plans, memory
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Plan

Steps = tuple[tuple[str, str | None], ...]
NONE: Steps = ()
# message, title, day, steps with their days; `None` as the day: the message does not say it
READ: list[tuple[str, str, str, Steps]] = [
    ("plane Skiurlaub vom 6.2. bis 13.2.", "Skiurlaub", "2027-02-06", NONE),
    ("plane Flohmarkt am 8.5. von 9 bis 12 Uhr", "Flohmarkt", "2027-05-08", NONE),
    ("plane Umzug in zwei Wochen", "Umzug", "2027-01-29", NONE),
    ("plane Schwimmen am 5.3., Badehose suchen, Karten kaufen bis 1.3.", "Schwimmen", "2027-03-05",
     (("Badehose suchen", "2027-03-01"), ("Karten kaufen", "2027-03-01"))),
    ("plane Schwimmen am 5.3. (Badehose suchen bis 1.3.)", "Schwimmen", "2027-03-05",
     (("Badehose suchen", "2027-03-01"),)),
    ("plane Wandern am 10.4.: Milch, Eier und Mehl kaufen bis 9.4.", "Wandern", "2027-04-10",
     (("Milch", "2027-04-09"), ("Eier und Mehl kaufen", "2027-04-09"))),
    ("plane Wandern am 10.4.:\n- Schuhe prüfen\n- Karte drucken", "Wandern", "2027-04-10",
     (("Schuhe prüfen", None), ("Karte drucken", None))),
    ("plane 50. Geburtstag von Inge am 6.3.", "50. Geburtstag von Inge", "2027-03-06", NONE),
    ("plane Bastelnachmittag (3.2.)", "Bastelnachmittag", "2027-02-03", NONE),
]  # fmt: skip
ASKED: list[tuple[str, str, Steps]] = [
    ("plane Einschulung", "Einschulung", NONE),
    ("plane Einschulung am 32.8.", "Einschulung", NONE),
    ("plane Kinderfest am 6.3. 3 Kuchen backen", "Kinderfest", (("3 Kuchen backen", None),)),
    ("plane Kinderfest am 6.3.: Zelt, Saft bis 1.3., Brot, Käse bis 5.3.", "Kinderfest", (("Zelt", "2027-02-20"),
     ("Saft", "2027-03-01"), ("Brot", "2027-02-20"), ("Käse", "2027-03-05"))),
]  # fmt: skip
REGULAR = (
    "plane Turnen jeden Dienstag",
    "plane Turnen dienstags",
    "plane Tabletten täglich",
    "plane Fest am 6.3.: Blumen gießen jeden Tag",
    "plane Chor jeden zweiten Mittwoch",
)
MORE_REGULAR = ("plane Heizung ablesen jeden 1. im Monat", )  # fmt: skip
DAY = "20.02."


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    for _ in range(5):
        active(world.conn, rhythm())
    yield world
    world.close()


def say(w: World, text: str) -> str:
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT)
    return out.text


def stored(w: World) -> Plan | None:
    found = memory.entries(w.conn, M1, "plan", "proposed")
    assert len(found) < 2
    return found[0].content if found and isinstance(found[0].content, Plan) else None


def check(w: World, title: str, day: date, steps: Steps) -> None:
    content = stored(w)
    assert content is not None and (content.title, content.target_on, content.target_fixed) == (title, day, True)
    if not steps:
        assert [s.text for s in content.steps] == [f"Vorbereiten: {title}"]
        return
    want = [(text, date.fromisoformat(due) if due else day, due is not None) for text, due in steps]
    assert [(s.text, s.due_on, s.due_fixed) for s in content.steps] == want


@pytest.mark.parametrize(("text", "title", "day", "steps"), READ)
def test_a_message_that_is_read(w: World, text: str, title: str, day: str, steps: Steps) -> None:
    say(w, text)
    check(w, title, date.fromisoformat(day), steps)


@pytest.mark.parametrize(("text", "title", "steps"), ASKED)
def test_a_question_whose_command_brings_everything_back(w: World, text: str, title: str, steps: Steps) -> None:
    before = dump(w.conn)
    reply = say(w, text)
    assert dump(w.conn) == before and stored(w) is None
    command = next(line for line in re.split(r"\n|: (?=plane )", reply) if line.startswith("plane "))
    filled = command.replace("…", DAY)
    say(w, filled)
    named = re.search(r"am (\d\d)\.(\d\d)\.", filled)
    assert named is not None
    check(w, title, date(2027, int(named[2]), int(named[1])), steps)


@pytest.mark.parametrize("text", [*REGULAR, *MORE_REGULAR])
def test_something_regular_is_no_plan(w: World, text: str) -> None:
    before = dump(w.conn)
    reply = say(w, text)
    assert reply.startswith(
        "Das klingt nach etwas Regelmäßigem, und ein Plan ist für einmal. Geändert habe ich nichts."
    )
    assert dump(w.conn) == before
    assert ("schreib nur: Turnen" in reply) is ("Turnen" in text)  # part V9 reads this one


# Found with 250 more messages: each of these was read wrongly once, or its command had garbage in it
MORE: list[tuple[str, str, str, Steps]] = [
    ("plane Besuch: 5.4., Bett beziehen", "Besuch", "2027-04-05", (("Bett beziehen", None),)),
    ("plane Besuch am 5.4.: Bett beziehen (bis 1.4.), Saft", "Besuch", "2027-04-05",
     (("Bett beziehen", "2027-04-01"), ("Saft", None))),
    ("plane Besuch am 5.4.: 1. Bett beziehen 2. Saft kaufen", "Besuch", "2027-04-05",
     (("Bett beziehen", None), ("Saft kaufen", None))),
    ("plane Besuch 2027-04-05", "Besuch", "2027-04-05", NONE),
    ("plane Besuch 11.-13.6.", "Besuch", "2027-06-11", NONE),
    # a year that is not the one of the day: only with the year at the day itself it is clear
    ("plane Besuch am 5.4., mit Leo", "Besuch mit Leo", "2027-04-05", NONE),
    ("plane Besuch bis spätestens 5.4.", "Besuch", "2027-04-05", NONE),
    ("plane Fest am 14.3.: Rechnung von 2.2. bezahlen bis 1.3. und Torte bis 10.3.", "Fest", "2027-03-14",
     (("Rechnung von 2.2. bezahlen", "2027-03-01"), ("Torte", "2027-03-10"))),
]  # fmt: skip
MORE_ASKED: list[tuple[str, str, Steps]] = [
    *((f"plane Besuch {day}", "Besuch", NONE) for day in (
        "am 11. oder 12.6.", "am 5.4. / 6.4.", "vor dem 5.4.", "ca. 5.4.", "am zweiten Samstag im Juni",
        "in 6-8 Wochen", "04/2027", "nicht am 5.4., sondern am 6.4.")),
    ("plane Zelt 7 am 1.1.2020", "Zelt 7", NONE),
    ("plane Besuch am 5.4.: Bett beziehen am Tag vorher", "Besuch", (("Bett beziehen", "2027-02-20"),)),
    # nothing is taken out of the middle of a step
    *((f"plane Fest am 14.3.: {step}", "Fest", ((step, "2027-02-20"),)) for step in (
        "Karten für den 1.3. kaufen", "Essen am 1.3. holen am 5.3. bringen", "Einladungen am 1.3. Torte bis 10.3.")),
]  # fmt: skip


@pytest.mark.parametrize(("text", "title", "day", "steps"), MORE)
def test_more_that_is_read(w: World, text: str, title: str, day: str, steps: Steps) -> None:
    test_a_message_that_is_read(w, text, title, day, steps)


@pytest.mark.parametrize(("text", "title", "steps"), MORE_ASKED)
def test_more_that_is_asked(w: World, text: str, title: str, steps: Steps) -> None:
    test_a_question_whose_command_brings_everything_back(w, text, title, steps)


@pytest.mark.parametrize(
    ("text", "way"),
    [
        ("plane Skiurlaub 2028 am 5.2.", "plane Skiurlaub 2028 am …"),
        ("plane Fest am 14.3.: Fotos 2008 suchen bis 1.3.", "plane Fest am 14.03.: Fotos 2008 suchen bis …"),
    ],
)
def test_a_year_that_does_not_fit_the_day_is_asked(w: World, text: str, way: str) -> None:
    before = dump(w.conn)
    assert say(w, text).endswith(f": {way}")
    assert dump(w.conn) == before and stored(w) is None


def test_a_command_beside_a_year_has_the_year_at_its_day(w: World) -> None:
    """Else moss would ask again about the command it has printed itself."""
    reply = say(w, "plane Abitur 2008 am Freitag")
    ways = [line for line in reply.splitlines() if line.startswith("plane ")]
    assert ways == ["plane Abitur 2008 am 15.01.2027", "plane Abitur 2008 am 22.01.2027"]
    say(w, ways[1])
    check(w, "Abitur 2008", date(2027, 1, 22), NONE)


def test_a_command_with_two_days_has_the_year_at_its_day_too(w: World) -> None:
    [offer] = re.findall(r"plane .*", say(w, "plane Treffen 2008 am 14.3.2027 Fotos suchen bis 1.3."))
    say(w, offer)
    check(w, "Treffen 2008", date(2027, 3, 14), (("Fotos suchen", "2027-03-01"),))


@pytest.mark.parametrize(
    ("text", "way"),
    [
        (
            "plane Abitur 2008 am 14.3.2027: Fotos 2008 suchen bis 1.3.2027; Saft bis nächste Woche",
            "plane Abitur 2008 am 14.03.2027: Fotos 2008 suchen bis 01.03.2027; Saft bis …",
        ),
        (
            "plane Fest am 14.3.: Karten für den 1.3. kaufen",
            "plane Fest am 14.03.: Karten für den 1.3. kaufen bis …",
        ),
    ],
)
def test_a_printed_command_sent_as_it_stands_comes_back(w: World, text: str, way: str) -> None:
    assert say(w, text).endswith(f": {way}")
    assert say(w, way).endswith(f": {way}")


def test_a_step_for_a_plan_keeps_its_words_too(w: World) -> None:
    say(w, "plane Fest am 14.3.: Saft")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    for text in ("Karten für den 1.3. kaufen", "Rechnung vom 1.2. oder 2.2. bezahlen"):
        [offer] = re.findall(r"dazu \d+: .*", say(w, f"dazu {number}: {text}"))
        assert offer == f"dazu {number}: {text} bis …"
        say(w, offer.replace("…", DAY))
        found = memory.entries(w.conn, M1, "plan", "proposed")[-1]
        assert isinstance(found.content, Plan)
        number = found.id
        assert (text, date(2027, 2, 20)) in [(s.text, s.due_on) for s in found.content.steps]


def test_a_day_that_was_taken_for_the_whole_list_is_said(w: World) -> None:
    said = "Fr 05.03. habe ich für alle 2 Schritte genommen."
    assert said in say(w, "plane Fest am 6.3.: Brot, Käse kaufen bis 5.3.")
    assert "habe ich für alle" not in say(w, "plane Markt am 6.3.: Brot bis 5.3., Käse kaufen bis 5.3.")


@pytest.mark.parametrize(
    ("text", "way"),
    [
        ("plane Fest am 6.3.: Zelt; Saft, Brot bis 1.3.", "plane Fest am 06.03.: Zelt; Saft bis …; Brot bis 01.03."),
        ("plane Fest am 6.3.: Oma holen um 6 Uhr", "plane Fest am 06.03.: Oma holen bis …"),
        ("plane Zoo am 3.7. Kino am 10.7.", "plane Zoo Kino am …"),  # the second is no day before the first
    ],
)
def test_what_is_not_sure_is_asked(w: World, text: str, way: str) -> None:
    before = dump(w.conn)
    assert say(w, text).endswith(f": {way}")
    assert dump(w.conn) == before


# The time of the reading may grow with a message only as the message does. Counted are the characters that are looked
# through for a day, not seconds, so a busy machine changes nothing.
HOSTILE = (
    "1.2., ",
    "in 3 - 5 ",
    "a bis 1.2., ",
    "a und b ",
)


def work(w: World, monkeypatch: pytest.MonkeyPatch, text: str) -> int:
    looked, real = [0], chat_plans._cut_day

    def counting(some: str, now: int) -> Any:
        looked[0] += len(some)
        return real(some, now)

    with monkeypatch.context() as patch:
        patch.setattr(chat_plans, "_cut_day", counting)
        say(w, text)
    return looked[0]


@pytest.mark.parametrize(
    ("start", "piece"),
    list(
        zip(
            itertools.cycle(("plane ", "plane Fest am 14.3. ", "plane Fest am 14.3.: ", "plane Fest\n", "dazu 6: ")),
            HOSTILE,
        )
    ),
)
def test_a_long_message_is_not_read_again_and_again(
    w: World, monkeypatch: pytest.MonkeyPatch, start: str, piece: str
) -> None:
    say(w, "plane Zoo am 12.2.")
    whole = (start + piece * 4096)[:4096]
    assert work(w, monkeypatch, whole) <= 12 * len(whole)


@pytest.mark.parametrize("piece", HOSTILE)
def test_the_longest_head_that_is_read(w: World, monkeypatch: pytest.MonkeyPatch, piece: str) -> None:
    text = ("Fest am 14.3. " + piece * 300)[: chat_plans._MAX_HEAD]
    assert work(w, monkeypatch, f"plane {text}") <= 200 * len(text)


def test_a_head_that_is_too_long_is_asked_like_a_long_title(w: World) -> None:
    before, most = dump(w.conn), chat_plans._MAX_HEAD
    reply = say(w, f"plane {'x' * 101} am 12.2.")
    assert reply.startswith("Das ist als Titel zu lang")
    for text in ("Zoo am 12.2. " + "1.2. " * 99, "x" * (most + 1), f"Zoo: {'1.2. ' * 99}, Brot"):
        assert say(w, f"plane {text}") == reply
    assert dump(w.conn) == before


# ---- something regular that a parent wants to keep ----

WISHES = (
    "privat jeden Montag Therapie",
    "geheim: jeden Montag Therapie",
    "nur für mich jeden Montag Therapie",
    "jeden Montag Therapie privat",
    "jeden Montag Therapie, geheim",
    "jeden Montag Therapie nur für mich",
)


@pytest.mark.parametrize(("command", "text"), [*(("plane ", wish) for wish in WISHES), ("dazu {}: ", WISHES[0])])
def test_something_regular_that_is_private_gets_no_command(
    w: World, monkeypatch: pytest.MonkeyPatch, command: str, text: str
) -> None:
    regular = memory.Rhythm("Therapie", date(2027, 1, 18), 1, "week", 1, None)
    monkeypatch.setattr(chat_facts, "sentence", lambda *_: chat_facts.Found((regular,)))
    say(w, "plane Zoo am 12.2.")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    before = dump(w.conn)
    assert say(w, command.format(number) + text) == (
        "Das klingt nach etwas Regelmäßigem, und das könnt ihr immer beide lesen. Geändert habe ich nichts. "
        "Nur für dich geht es nicht. Was geht, ist eine Erinnerung für einen Tag: Erinnere mich am Montag um 9 Uhr "
        "an …, nur für mich"
    )
    assert dump(w.conn) == before
    assert "schreib nur: jeden Montag Therapie" in say(w, "plane jeden Montag Therapie")  # null control


def test_a_step_for_a_private_plan_that_is_regular_gets_no_command(w: World) -> None:
    say(w, "plane privat Kur am 12.2.")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    assert "Nur für dich geht es nicht." in say(w, f"dazu {number}: jeden Montag Therapie")


# ---- a private step in a plan that moss itself has made private ----


@pytest.mark.parametrize("wish", ["privat Ring holen", "Ring holen, nur für mich", "geheim: Ring holen"])
def test_a_wish_for_a_step_holds_for_the_whole_guessed_plan(w: World, wish: str) -> None:
    assert "gemeinsam " in say(w, "plane Geschenk für Jonas am 12.2.")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    reply = say(w, f"dazu {number}: {wish}")
    [found] = memory.entries(w.conn, M1, "plan", "proposed")
    assert found.private and "gemeinsam" not in reply and "Ring holen" in reply
    before = dump(w.conn)
    assert "sollte nur für dich sein" in say(w, f"gemeinsam {found.id}")
    assert dump(w.conn) == before
    with pytest.raises(memory.EntryError):
        memory.share(w.conn, M1, found.id, NOW)
    assert "gemeinsam" not in say(w, f"dazu {found.id}: Karte schreiben")  # and it stays so


def test_null_control_without_the_wish_it_can_be_shared(w: World) -> None:
    say(w, "plane Geschenk für Jonas am 12.2.")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    assert "gemeinsam" in say(w, f"dazu {number}: Ring holen")


def test_a_step_far_too_long_is_said_with_its_length(w: World) -> None:
    long = "a" * (chat_plans._MAX_RAW_STEP + 1)
    said = "Ein Schritt ist zu lang, 401 Zeichen, höchstens 200 gehen."
    assert say(w, f"plane Fest am 14.3.: {long}, Brot").startswith(said)
    say(w, "plane Zoo am 12.2.")
    number = memory.entries(w.conn, M1, "plan", "proposed")[-1].id
    assert say(w, f"dazu {number}: {long}").startswith(said)
    days = "Ort " + "1.2. " * 99  # the days are cut out, but the length is asked before that
    for text in (f"plane Fest am 14.3.: {days}", f"dazu {number}: {days}"):
        assert say(w, text).startswith("Ein Schritt ist zu lang, 498 Zeichen")
