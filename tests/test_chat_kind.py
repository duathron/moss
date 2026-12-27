"""Part W9-8: questions with a name moss does not know, four questions of a tired parent, and a kind word back.

All through `chat.respond`; `Family.say` is red for one request to Claude more or less than the script has. The clock
stands at Friday, 15.01.2027, 09:00. Anna asks (M1), Jonas is the other parent (M2).
"""

import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from llm_world import NO_MATCH
from memory_world import active, add, dump, person, plan, rhythm, set_status, step
from test_chat_ask import MORE, STATE, UNCLEAR, Family

from moss import chat_ask, chat_family, chat_kind, chat_plans, cli_text, confirm, keep, settling, store
from moss.brain import Reading
from moss.memory import Fact, Step
from moss.scheduler import TZ

type Make = Callable[..., Family]
PARTY = "„Kindergeburtstag bei Emil“: morgen, Sa 16.01., 15:00 Uhr"
PRESENT = "5 „Geschenk besorgen“ („Kindergeburtstag bei Emil“), bis Sa 16.01., offen, niemand hat es übernommen"
CARD = "6 „Karte schreiben“ („Kindergeburtstag bei Emil“), offen seit Do 14.01., für „Jonas“"
CAKE = "7 „Kuchen backen“ („Kindergeburtstag bei Emil“), offen seit Do 14.01., für dich"
FORM = "9 „Zettel abgeben“ („Elternabend Kita“), bis Mi 20.01., offen, für dich"


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Make]:
    """A new family for each sentence: what moss has asked after one must not change the next."""
    made: list[Family] = []

    def one(*, has_plans: bool = True) -> Family:
        path = tmp_path / str(len(made))
        path.mkdir()
        family = Family(path)
        made.append(family)
        conn = family.conn
        active(conn, person("Mika"))
        for member, name in ((M1, "Anna Muster"), (M2, "Jonas Muster")):
            number = add(conn, Fact("person", name, role="parent"))
            assert store.link_person(conn, member, number)
            set_status(conn, number, "active")
        party = (
            step("Geschenk besorgen", due_on=date(2027, 1, 16)),
            step("Karte schreiben", due_on=date(2027, 1, 14), owner="member", member_id=M2),
            step("Kuchen backen", due_on=date(2027, 1, 14), owner="member", member_id=M1),
        )
        if has_plans:
            active(conn, plan("Kindergeburtstag bei Emil", target_on=date(2027, 1, 16), steps=party))
        form = step("Zettel abgeben", due_on=date(2027, 1, 20), due_fixed=True, owner="member", member_id=M1)
        if has_plans:
            active(conn, plan("Elternabend Kita", target_on=date(2027, 2, 3), steps=(form,)))
        family.calendar(
            [
                ("2027-01-16", None, "15:00", "Kindergeburtstag bei Emil"),
                ("2027-02-03", None, "19:30", "Elternabend Kita"),
                ("2027-03-21", None, "15:00", "Geburtstag von Lina"),
            ]
        )
        return family

    yield one
    for family in made:
        family.w.close()


def hide(family: Family) -> None:
    """What Jonas keeps for himself, all of it about names that Anna asks about."""
    present = (step("Ohrringe für Lina abholen", due_on=date(2027, 1, 15), due_fixed=True),)
    active(
        family.conn,
        plan("Überraschung für Lina und Paul", target_on=date(2027, 1, 16), steps=present),
        by=M2,
        private=True,
    )
    family.calendar([("2027-01-17", None, "11:00", "Brunch mit Paul")], M2)


def test_46_a_name_nobody_has_entered_is_looked_for_on_the_device(make: Make) -> None:
    nothing_ready = "„Geburtstag von Lina“: So 21.03., 15:00 Uhr\nVorbereitet ist dafür bei mir noch nichts."
    table = {
        "haben wir schon was für emil am samstag?": f"{PARTY}\n{CARD}\n{CAKE}\n{PRESENT}",
        "ist für emil schon was geplant": f"{PARTY}\n{CARD}\n{CAKE}\n{PRESENT}",
        "brauchen wir noch was für emil": f"{PARTY}\n{CARD}\n{CAKE}\n{PRESENT}",
        "ist der geburtstag von lina schon geplant?": nothing_ready,
        "ist das geschenk für emil da?": "Noch offen: 5 „Geschenk besorgen“, frei, bis Sa 16.01.",
        "ist der ballon für emil da?": f"{PARTY}\n{CARD}\n{CAKE}\n{PRESENT}\nZu „ballon“ steht dabei bei mir nichts.",
        "wann hat lina geburtstag und haben wir da schon was": nothing_ready,
        "haben wir was für den geburtstag von lina": nothing_ready,
        "wann ist elternabend und was fehlt noch?": f"„Elternabend Kita“: Mi 03.02., 19:30 Uhr\n{FORM}",
        "haben wir schon was für paul?": "Zu „paul“ steht bei mir nichts.",
        "haben wir was zum abendessen": "Zu „abendessen“ steht bei mir nichts.",
        "wann hat paul geburtstag und haben wir da was": f"Zu „paul geburtstag“ steht bei mir nichts.\n{STATE}",
        "haben wir am sonntag was für emil": f"Am So 17.01. steht dazu nichts.\n{PARTY}\n{CARD}\n{CAKE}\n{PRESENT}",
    }
    for has_secrets in (False, True):
        for text, answer in table.items():
            family = make()
            if has_secrets:
                hide(family)
            before = dump(family.conn)
            assert family.say(text) == answer
            assert dump(family.conn) == before  # no question whether the name is an ordinary word either
    family = make()
    hide(family)  # null control: Jonas himself reads what he has hidden
    assert "Brunch mit Paul" in family.say("haben wir schon was für paul?", me=M2)
    told, sentence = make(), "4 Ich merke mir: „Geschenk für Lina liegt im Schrank“. Das hilft mir beim Planen."
    told.say("Merk dir: Geschenk für Lina liegt im Schrank")
    told.say("ja")
    offered = make()
    idea = plan("Geburtstag von Lina", target_on=date(2027, 3, 21), steps=(step("Geschenk für Lina kaufen"),))
    look = f"Ansehen: zeig {add(offered.conn, idea)}"
    alone = make()
    add(alone.conn, idea, by=M2, private=True)  # of a private one the other parent reads nothing, not even that
    for text, nothing in (
        ("haben wir schon was für lina", "Vorbereitet ist dafür bei mir noch nichts."),
        ("ist das geschenk für lina da?", "Zu „geschenk“ steht dabei bei mir nichts."),
    ):
        assert told.say(text).partition(" ")[2] != sentence and told.say(text).endswith(sentence.partition(" ")[2])
        assert nothing not in told.say(text)
        assert offered.say(text).endswith(look) and nothing not in offered.say(text)
        assert alone.say(text) == make().say(text) and alone.say(text).endswith(nothing)
    keep_done = make()
    keep_done.say("erledigt 5")
    assert "erledigt am Fr 15.01." in keep_done.say("haben wir schon was für emil?")
    keep_done.at += timedelta(days=300)  # the present of last time is not the one of the next birthday
    assert "Geschenk" not in keep_done.say("haben wir schon was für emil?")


def test_50_four_questions_are_answered_without_claude(make: Make) -> None:
    first = f"Das drängt jetzt am meisten:\n„Papiertonne“: heute, Fr 15.01.\n{CAKE}\n{PARTY}"
    today = f"Fr 15.01.: „Papiertonne“\n{MORE}"
    missed = f"Seit gestern noch offen:\n{CAKE}\nErinnerung „Paket“: Do 14.01., 18:00 Uhr\n{today}"
    free = f"Das hat noch niemand übernommen:\n{PRESENT.removesuffix(', niemand hat es übernommen')}\nÜbernehmen: ich 5"
    shared = (
        "Wer was gemacht hat, zähle ich nicht. Ab jetzt ist es so verteilt:\n"
        "Du: 7 „Kuchen backen“, 9 „Zettel abgeben“\nJonas: 6 „Karte schreiben“\nNoch niemand: 5 „Geschenk besorgen“\n"
        "Anders verteilen: ich 6 oder beide 6"
    )
    table = {
        "das ist ganz schön viel. was davon ist am wichtigsten": first,
        "was ist am wichtigsten?": first,
        "gestern nix geschafft. was hab ich verpasst": missed,
        "Was habe ich verpasst?": missed,
        "gestern nichts geschafft": missed,
        "was haben wir verpasst": missed.replace(CAKE, f"{CARD}\n{CAKE}"),
        "kann ich was abnehmen?": free,
        "kann ich von hier aus was abnehmen?": free,
        "kann ich jonas was abnehmen?": free,
        "wie kann ich euch heute helfen": free,
        "wer hat diese woche eigentlich was gemacht": shared,
        "wer macht hier eigentlich mehr": shared,
    }
    for has_secrets in (False, True):
        for text, answer in table.items():
            family = make()
            active(family.conn, rhythm(first_on=date(2027, 1, 15)))
            yesterday = int(datetime(2027, 1, 14, 18, tzinfo=TZ).timestamp())
            family.conn.execute(
                "INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Paket', ?)",
                (M1, yesterday),
            )
            if has_secrets:
                hide(family)
            before = dump(family.conn)
            assert family.say(text) == answer
            assert dump(family.conn) == before
            family.at += timedelta(days=2)  # nobody needs the present once the party is over
            assert "Geschenk besorgen" not in family.say("kann ich was abnehmen?")
    family = make()
    late = step("Zelt leihen", due_on=date(2027, 1, 28), owner="member", member_id=M1)
    active(family.conn, plan("Sommerfest", target_on=date(2027, 1, 30), steps=(late,)))
    assert "\nDu: 7 „Kuchen backen“, 9 „Zettel abgeben“ und 1 weitere\n" in family.say("wer macht mehr")


def test_w9_8_what_is_due_today_comes_first(make: Make) -> None:
    """Own steps, a suggestion and appointments of the next days: the limit never hides what is due today."""

    def ask(text: str, *steps: Step, me: int = M1) -> list[str]:
        family = make(has_plans=False)
        family.calendar([(f"2027-01-{day}", None, "10:00", name) for day, name in ((19, "Turnen"), (20, "Chor"))])
        active(family.conn, plan("Fasching", target_on=date(2027, 1, 30), steps=steps))
        return [re.sub(r"^\d+ ", "", line).partition("“")[0] for line in family.say(text, me=me).splitlines()]

    def due(text: str, day: int, owner: Any = "open", *, fixed: bool = False) -> Step:
        who = {"me": M1, "other": M2}.get(owner)
        return step(text, due_on=date(2027, 1, day), due_fixed=fixed, owner="member" if who else owner, member_id=who)

    coming = ["„Kindergeburtstag bei Emil", "„Turnen", "„Chor"]
    mine, idea, old = due("Kostüm", 15, "me"), due("Schminke", 15), due("Zettel", 11, fixed=True)
    for steps, first in (
        ((mine,), ["„Kostüm"]),
        ((idea, mine), ["„Kostüm", "„Schminke"]),
        ((idea, old, mine), ["„Kostüm", "„Zettel", "„Schminke"]),
        ((due("Hut", 18, "me"), due("Bart", 12)), []),  # null controls: neither due nor a deadline
        ((due("Kostüm", 15, "other"),), []),
    ):
        for text in ("was ist am wichtigsten", "was muss ich heute zuerst machen"):
            assert ask(text, *steps)[1:] == [*first, *coming][:3]
    many = ask("was ist am wichtigsten", idea, old, mine, due("Hut", 15, "me"), due("Bart", 15, "both"))
    assert len(many) == 5 and many[-1].startswith("weitere Sachen sind heute dran oder überfällig, alles zeigt: Was ")
    assert "Schminke" in "".join(ask("Was ist heute?", idea, old, mine, due("Hut", 15), due("Bart", 15)))


def test_w9_8_nothing_is_left_only_if_it_is_true(make: Make) -> None:
    for owner, alone, both in (
        (M1, True, True),
        (M2, False, True),
        (None, True, True),  # nobody has taken it
    ):
        family = make(has_plans=False)
        one = step("Karte", due_on=date(2027, 1, 14), owner="member" if owner else "open", member_id=owner)
        active(family.conn, plan("Party", target_on=date(2027, 1, 20), steps=(one,)))
        assert ("Karte" in family.say("was hab ich verpasst")) == alone
        assert ("Von gestern ist für dich nichts offen geblieben." in family.say("was hab ich verpasst")) != alone
        assert ("Karte" in family.say("was haben wir verpasst")) == both
    family = make(has_plans=False)
    content = plan("Ring", target_on=date(2027, 1, 20), steps=(step("Ring holen", due_on=date(2027, 1, 14)),))
    active(family.conn, content, by=M2, private=True)
    for text, whom in (("was hab ich verpasst", "dich"), ("was haben wir verpasst", "euch beide")):
        assert family.say(text).startswith(f"Von gestern ist für {whom} nichts offen geblieben.")


def test_49_a_kind_word_gets_a_kind_word(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    table = {
        "hi": chat_kind.HELLO_TEXT,
        "hallo": chat_kind.HELLO_TEXT,
        "Guten Morgen moss!": "Guten Morgen! Schreib mir einfach, was ansteht.",
        "gute nacht": chat_kind.NIGHT_TEXT,
        "danke das hilft mir echt": chat_kind.THANKS_TEXT,
        "Vielen lieben Dank!": chat_kind.THANKS_TEXT,
        "bin wieder da": chat_kind.BACK_TEXT,
        "und was machst du jetzt so den ganzen tag": chat_kind.WHAT_I_DO_TEXT,
        "was kannst du?": chat_kind.WHAT_I_DO_TEXT,
    }
    new = make()
    assert new.say("hi") == make().say("Hallo")  # the first questions are still open
    assert "Schreib nur den Namen" in new.say("was kannst du")  # null control: this one is read as an answer
    for text in ("danke", "schönen tag noch", "gute nacht"):  # no school is called so, and the question stays
        assert new.say(text).endswith(f" {cli_text.STILL_ASKED_TEXT}")
    assert "Eure Einrichtung: „Kita Sonnenschein“" in new.say("Kita Sonnenschein")
    assert new.say("danke").startswith(f"{chat_kind.THANKS_TEXT}\nAntworte bitte mit ja oder nein: Eure Einrichtung")
    assert "Gemerkt: „Kita Sonnenschein“" in new.say("ja")
    monkeypatch.setattr(chat_family, "BASE", ())
    for text, answer in table.items():
        family = make()
        before = dump(family.conn)
        assert family.say(text) == answer
        assert dump(family.conn) == before
        # what waits for a yes is not stored, and no kind word may sound like it
        for told in ("Merk dir: Schrauben im Keller", "Die Papiertonne ist alle 2 Wochen mittwochs"):
            if text == "hallo":
                continue  # this one says by itself that nothing counts without a yes
            family.say(told)
            assert family.say(text).startswith(f"Der Vorschlag bleibt offen.\n{answer}")
        family.at += timedelta(hours=1)
        number, now = add(family.conn, plan("Laternenfest", target_on=date(2027, 1, 30))), int(family.at.timestamp())
        assert confirm.ask(family.conn, M1, "activate", now, entry_id=number)
        assert family.say(text) == f"Der Vorschlag bleibt offen.\n{answer}"
        # the question of the first Sunday is told to be open, and it is
        settling._put(family.conn, M1, "lead", int(family.at.timestamp()))
        question = settling.AGAIN_TEXT.format(question=settling.SUNDAY_TEXTS["lead"])
        assert family.say(text) == f"{answer}\n{question}"
        assert family.say("zu früh").startswith("Gut, neue Schritte")
    away = make()
    away.say("Ich bin Donnerstag bis Samstag weg")  # from next Thursday on
    away.say("ja")
    away.at += timedelta(days=7)
    assert away.say("bin wieder da", me=M2) == chat_kind.BACK_TEXT  # Jonas was not the one who was away
    asked = away.say("bin wieder da")
    assert asked.startswith(
        f"{chat_kind.BACK_TEXT} Soll ich deine Abwesenheit vom 21.01.2027 bis 23.01.2027 vergessen?"
    )
    today = away.at.date()
    assert len(keep.absences(away.conn, M1, today, today)) == 1  # nothing without the yes
    away.say("ja")
    assert keep.absences(away.conn, M1, today, today) == ()


def test_w9_8_a_running_plan_keeps_no_kind_word_and_no_question_as_an_answer(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the first questions are open: a greeting does not begin them now
    for text in ("danke das hilft mir echt", "bin wieder da", "hi", "gestern nix geschafft", "8 Kinder"):
        family = make()
        content = plan("Laternenfest", target_on=date(2027, 1, 30), questions=("Wie viele Kinder kommen?",))
        number = add(family.conn, content)
        family.say(f"zeig {number}")
        assert chat_plans.in_talk(M1, int(family.at.timestamp()))
        assert ("Notiert" in family.say(text)) == (text == "8 Kinder")  # null control: an answer is one
        assert family.say("Zu Hause").startswith("Notiert für „Laternenfest“")  # and the talk goes on


def test_51_a_name_both_can_read_is_not_asked_about(make: Make) -> None:
    family = make()
    for who in (M1, M2):
        assert "kenne ich nicht" not in family.say("spielt emil gern halma?", UNCLEAR, NO_MATCH, me=who)
    told = []  # and whether the other parent has privately called it a name makes no difference
    for is_called in (True, False):
        family = make()
        if is_called:
            family.say("spielt quimbel gern halma?", UNCLEAR, NO_MATCH)
            assert "behandle ich als Namen" in family.say("nein")
        active(family.conn, plan("Ausflug mit Quimbel", target_on=date(2027, 1, 30)))
        told.append(family.say("spielt quimbel gern halma?", UNCLEAR, NO_MATCH, me=M2))
    assert told[0] == told[1] and "kenne ich nicht" not in told[0]
    family = make()
    family.say("spielt quimbel gern halma?", UNCLEAR, NO_MATCH)
    said = family.say("nein")
    assert "Unsere Freundin heißt …" in said and said.endswith("Unser Tier heißt quimbel")
    # null controls: a word that only Anna's calendar has, and one that nobody can read anywhere, are asked about
    for word in ("schnurbel", "quimbel", "wuppdi", "zwackel"):
        family = make()
        family.calendar([("2027-01-17", None, "11:00", "Brunch mit Schnurbel")], M1)
        # what the asking parent keeps private is not read by both either
        active(family.conn, plan("Fest für Wuppdi", target_on=date(2027, 1, 30)), by=M2, private=True)
        family.say("Kopf leeren: Zwackel anrufen", me=M2)
        family.say("ja", me=M2)
        family.say(f"spielt {word} gern halma?", UNCLEAR, NO_MATCH)
        family.say("nein")
        assert f"„{word}“ kenne ich nicht" in family.say(f"spielt {word} gern halma?", UNCLEAR, NO_MATCH, me=M2)


def test_w9_8_what_has_something_else_in_it_goes_on(make: Make) -> None:
    bag = Reading("erinnerung", "morgen um 7", "turnbeutel")
    for text in ("danke, und denk an den turnbeutel morgen um 7", "hi, denk an den turnbeutel morgen um 7"):
        assert "turnbeutel" in make().say(text, bag) and "Sa, 16.01.2027 um 07:00" in make().say(text, bag)
    said = make().say("kuchen ist fertig. was ist am wichtigsten")
    assert said.startswith("Ist 7 „Kuchen backen“ erledigt? ja oder nein")
    for text in (
        "danke hab ich gemacht",
        "das hilft mir nicht",
        "bin dienstag wieder da",
        "was machst du am samstag",
        "gestern nichts geschafft, nur den kuchen",
        "was hab ich diese woche verpasst",
        "kann ich oma was mitbringen",
        "wer hat den kuchen gemacht",
        "ist oma für mika da",
        "ist die Kita für Mika zu",
        "ist der termin für mika bestätigt",
        "wie kann ich mika helfen",
        "womit kann ich oma helfen",
        "kann ich mika was abnehmen",
        "ist das normal für mika",
        "ist das zu spät für mika",
        "ist es zu kalt für mika",
        "ist die Jacke zu klein für mika",
        "haben wir was für emil und wer holt mika",
    ):
        # both requests have to go out: the double at the door is red without them
        assert cli_text.UNKNOWN_TEXT in make().say(text, UNCLEAR, NO_MATCH)
    for text in (
        "danke, mika hat fieber",
        "hi, mika hat kopfschmerzen",
        "wer hat was gegen kopfschmerzen gemacht",
        "haben wir tabletten für mika",
        "ist das rezept für mika da",
    ):
        assert "Gesundheit" in make().say(text)  # nothing goes out
    assert chat_ask.at_once(make().conn, M1, "was ist am wichtigsten " * 20, 0) is None
