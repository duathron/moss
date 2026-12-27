"""Part W9-8: questions with a name moss does not know, four questions of a tired parent, and a kind word back.

All through `chat.respond`; `Family.say` is red for one request to Claude more or less than the script has. The clock
stands at Friday, 15.01.2027, 09:00. Anna asks (M1), Jonas is the other parent (M2).
"""

from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from confirm_world import M1, M2
from llm_world import NO_MATCH
from memory_world import active, add, dump, person, plan, rhythm, set_status, step
from test_chat_ask import MORE, STATE, UNCLEAR, Family

from moss import chat_ask, chat_family, chat_kind, chat_plans, cli_text, keep, store
from moss.brain import Reading
from moss.memory import Fact
from moss.scheduler import TZ

type Make = Callable[[], Family]
PARTY = "„Kindergeburtstag bei Emil“: morgen, Sa 16.01., 15:00 Uhr"
PRESENT = "5 „Geschenk besorgen“ („Kindergeburtstag bei Emil“), bis Sa 16.01., offen, niemand hat es übernommen"
CARD = "6 „Karte schreiben“ („Kindergeburtstag bei Emil“), offen seit Do 14.01., für „Jonas“"
CAKE = "7 „Kuchen backen“ („Kindergeburtstag bei Emil“), offen seit Do 14.01., für dich"
FORM = "9 „Zettel abgeben“ („Elternabend Kita“), bis Mi 20.01., offen, für dich"


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Make]:
    """A new family for each sentence: what moss has asked after one must not change the next."""
    made: list[Family] = []

    def one() -> Family:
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
        active(conn, plan("Kindergeburtstag bei Emil", target_on=date(2027, 1, 16), steps=party))
        form = step("Zettel abgeben", due_on=date(2027, 1, 20), due_fixed=True, owner="member", member_id=M1)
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
        "haben wir schon was für paul?": f"Zu „paul“ steht bei mir nichts.\n{STATE}",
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
    keep_done = make()
    keep_done.say("erledigt 5")
    assert "erledigt am Fr 15.01." in keep_done.say("haben wir schon was für emil?")
    keep_done.at += timedelta(days=300)  # the present of last time is not the one of the next birthday
    assert "Geschenk" not in keep_done.say("haben wir schon was für emil?")


def test_50_four_questions_are_answered_without_claude(make: Make) -> None:
    first = f"Das drängt jetzt am meisten:\n{PARTY}\n{FORM}\n{CAKE}"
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
        "kann ich was abnehmen?": free,
        "kann ich von hier aus was abnehmen?": free,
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
    assert "Kita" in new.say("danke")  # and an open question stays
    monkeypatch.setattr(chat_family, "BASE", ())
    for text, answer in table.items():
        family = make()
        before = dump(family.conn)
        assert family.say(text) == answer
        assert dump(family.conn) == before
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
    monkeypatch.setattr(chat_family, "BASE", ())
    for text in ("danke das hilft mir echt", "bin wieder da", "hi", "gestern nix geschafft", "8 Kinder"):
        family = make()
        content = plan("Laternenfest", target_on=date(2027, 1, 30), questions=("Wie viele Kinder kommen?",))
        number = add(family.conn, content)
        family.say(f"zeig {number}")
        assert chat_plans.in_talk(M1, int(family.at.timestamp()))
        assert ("Notiert" in family.say(text)) == (text == "8 Kinder")  # null control: an answer is one
        assert family.say("Zu Hause").startswith("Notiert für „Laternenfest“")  # and the talk goes on


def test_51_a_name_both_can_read_is_not_asked_about_twice(make: Make) -> None:
    family = make()
    family.say("spielt emil gern halma?", UNCLEAR, NO_MATCH)
    said = family.say("nein")
    assert "Unsere Freundin heißt …" in said and said.endswith("Unser Tier heißt emil")
    assert "kenne ich nicht" not in family.say("spielt emil gern halma?", UNCLEAR, NO_MATCH, me=M2)
    # null controls: a word that only Anna's calendar has, and one that nobody can read anywhere, are asked about
    for word in ("schnurbel", "quimbel"):
        family = make()
        family.calendar([("2027-01-17", None, "11:00", "Brunch mit Schnurbel")], M1)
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
        "ist die kita für mika zu",
        "ist der termin für mika bestätigt",
        "haben wir was für emil und wer holt mika",
    ):
        # both requests have to go out: the double at the door is red without them
        assert cli_text.UNKNOWN_TEXT in make().say(text, UNCLEAR, NO_MATCH)
    for text in ("danke, mika hat fieber", "hi, mika hat kopfschmerzen", "wer hat was gegen kopfschmerzen gemacht"):
        assert "Gesundheit" in make().say(text)  # nothing goes out
    assert chat_ask.at_once(make().conn, M1, "was ist am wichtigsten " * 20, 0) is None
