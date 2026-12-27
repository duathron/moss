"""Part W9-7: what parents write beside their plans finds its place: a wish, a need for a plan, news, a day far ahead.

All through `chat.respond` with a scripted Claude, so no request leaves the machine. Every table has nearly equal
sentences beside it that must end the other way. The family is made up.
"""

from datetime import date, datetime
from typing import Any

from test_chat_assign import Talk, home, parts  # noqa: F401
from test_chat_match import ANNA, JONAS, Home, day

from moss import chat_match, chat_over, chat_plans, memory
from moss.brain import Reading
from moss.memory import Plan, Step
from moss.scheduler import TZ

UNCLEAR = Reading("unklar", None, None)
PARTY = "Kindergeburtstag Mika"
ONLY_ME = "Das bleibt auch nach deinem Ja nur für dich."


def proposals(h: Any, who: int = ANNA) -> list[memory.Entry]:
    return list(memory.entries(h.conn, who, "plan", "proposed"))


def new(text: str) -> str:
    """Claude takes the whole message for something new."""
    return parts(("neu", None, [], text, None, None))


def hears(h: Any, text: str, who: int = ANNA) -> str:
    return Talk(h, UNCLEAR, new).say(text, who)


def step(text: str, on: date) -> Step:
    return Step(text, on, False, "open")


# 2 February 2027 is a Tuesday, "Fasching in der Kita" is on the 5th, the party of Mika on 13 March.
def test_what_names_something_to_get_or_do_becomes_a_small_plan(home: Any) -> None:  # noqa: F811
    for text, title, target, due, hidden in (
        ("nur für mich: jonas wird am 19.3. 39, karten fürs planetarium besorgen",
         "jonas wird 39: karten fürs planetarium besorgen", day(3, 19), day(2, 19), True),
        ("privat: am 26.2. ist unser hochzeitstag, gutschein fürs thermalbad für jonas besorgen",
         "unser hochzeitstag: gutschein fürs thermalbad für jonas besorgen", day(2, 26), day(2, 9), True),
        ("nordsee im juli wär schön, da müsst ich mal was suchen",
         "nordsee im juli wär schön, da müsst ich mal was suchen", day(2, 9), day(2, 9), False),
        ("theaterkarten für den 4.2. besorgen", "theaterkarten besorgen", day(2, 4), day(2, 3), False),
        ("am samstag reifen wechseln", "reifen wechseln", day(2, 6), day(2, 6), False),
    ):  # fmt: skip
        h = home()
        said = hears(h, text)
        [made] = proposals(h)
        assert isinstance(made.content, Plan) and (made.content.title, made.content.target_on) == (title, target), said
        assert [one.due_on for one in made.content.steps] == [due], text
        assert (ONLY_ME in said) is hidden and made.private and proposals(h, JONAS) == [], text
        assert "Eingeplant" in Talk(h).say(f"ja {made.id}")
        seen = "\n".join(
            Talk(h).say(one, JONAS) for one in ("zeig alle", "was steht nächste Woche an", f"zeig {made.id}")
        )
        assert not any(word in seen for word in ("planetarium", "thermalbad")), seen
        assert (title in seen) is not hidden, text
    for text in (
        "ich hab um 11 mein meeting, jonas muss ben nehmen",
        "ben ist wieder fit und geht in die kita",
        "zum elternabend geh ich, jonas bleibt bei den kindern",
        "wir gehen gleich noch brot holen",
        "schwimmbrille hab ich gekauft",
        "kannst du karten besorgen?",
        "jonas muss noch karten besorgen",
    ):
        h = home()
        hears(h, text)
        assert proposals(h) == [], text


def test_a_plan_with_two_days_is_over_after_the_last_one(home: Any) -> None:  # noqa: F811
    for title, work, asked in (
        ("Schließtag am 8. März und Flohmarkt am 13. März", "Kuchen backen", 14),
        ("Elternabend", "Bus für den Ausflug am 11. März bestellen", 12),
        ("Schließtag am 8. März", "Kuchen für 13 Kinder backen", 9),
    ):
        h = home()
        number = h.plan(title, day(3, 8), step(work, day(3, 8)))
        told = []
        for n in range(9, 16):
            h.now = datetime(2027, 3, n, 6, 45, tzinfo=TZ)
            part = chat_over.daily(h.conn, ANNA, day(3, n), int(h.now.timestamp()))
            told += [n for line in (part.lines if part else ()) if f"„{title}“ war gestern" in line.text]
        assert told == [asked], (title, number)
    h = home()  # "is done" means all of it only when all of it is over
    h.plan("Schließtag am 8. März und Flohmarkt am 13. März", day(3, 8), step("Kuchen backen", day(3, 12)))
    for n, is_over in ((9, False), (14, True)):
        h.now = datetime(2027, 3, n, 12, tzinfo=TZ)
        assert ("Kuchen backen" in Talk(h, UNCLEAR, new).say("Schließtag ist erledigt")) is is_over, n


def test_ordered_or_there_is_nothing_for_a_step_that_does_more_with_it(home: Any) -> None:  # noqa: F811
    def boots() -> Home:
        h = home()
        work = (
            "Gummistiefel mit dem Namen von Ben beschriften und in die Kita mitgeben",
            "Sandalen besorgen",
            "Turnbeutel waschen",
            "Jacke kaufen und waschen",
        )
        h.plan("Ausflug", day(2, 20), *(step(one, day(2, 18)) for one in work))
        return h

    for text in ("gummistiefel sind bestellt", "die gummistiefel sind da", "gummistiefel sind angekommen"):
        said, changed = Talk(h := boots()).heard(text)
        assert "?" not in said and "ja oder nein" not in said and "beschriften" in said and changed == [], (text, said)
        assert Talk(h, UNCLEAR, new).heard("ja")[1] == [], text
    # what Claude says about it is not asked either
    t = Talk(boots(), UNCLEAR)
    t.claude.script.append(t.answer("bestellt", "mit dem Namen"))
    assert "ja oder nein" not in t.say("die stiefel für den matsch sind bestellt") and t.claude.reads == 2
    for text, news in (
        ("sandalen sind bestellt", "Sandalen: "),
        ("sandalen sind da", "Sandalen: done"),
        ("turnbeutel ist gewaschen", "Turnbeutel: done"),
    ):
        said, changed = Talk(boots()).heard(text)
        assert len(changed) == 1 and changed[0].startswith(news), (text, said, changed)
    jacket = "19 „Jacke kaufen und waschen“"
    assert f"Ist {jacket} bestellt?" in Talk(boots()).say("jacke ist bestellt")
    assert Talk(boots()).say("jacke ist da") == f"Gut. {jacket} bleibt offen."


def test_the_bin_is_meant_and_today_is_today(home: Any) -> None:  # noqa: F811
    def evening(at: str = "03 19:05") -> Home:  # Wednesday the 3rd, on which it has to be out
        h = home()
        h.now = datetime.fromisoformat(f"2027-02-{at}").replace(tzinfo=TZ)
        return h

    bin_, tomorrow = "„Papiertonne rausstellen“", "Soll ich dich am Do 04.02. um 08:00 Uhr an "
    assert f"{tomorrow}{bin_} erinnern?" in Talk(evening()).say("müll vergessen, mach ich morgen früh")
    h = evening()
    assert chat_match.asks_again(Talk(h).say("müll vergessen, morgen um 9 ist friseur"))
    assert f"{tomorrow}{bin_} erinnern?" in Talk(h).say("mach ich morgen früh")
    h = evening()  # about nothing that was said before
    assert bin_ not in hears(h, "mach ich morgen früh")

    for at, text, when in (
        ("02 12:00", "müll macht heut anna", "heute um 17:00"),
        ("03 07:00", "müll muss heut anna machen, bin ja weg", "heute um 17:00"),
        ("03 19:05", "müll muss heut anna machen, bin ja weg", "heute um 19:15"),
        ("03 19:05", "müll muss anna machen", "heute um 19:15"),
        ("03 19:05", "müll macht anna morgen", "am Do 04.02. um 17:00"),
    ):
        t = Talk(evening(at))
        assert f"Soll ich Anna {when} Uhr an {bin_} erinnern?" in t.say(text, JONAS), (at, text)
        assert t.heard("ja", JONAS)[1] == [f"Papiertonne: new Anna 02-{'04' if 'Do' in when else at[:2]} {when[-5:]}"]
    said, changed = Talk(evening()).heard("müll muss ich heute machen", JONAS)
    assert "Soll ich" not in said and changed == []


def test_a_need_and_a_present_go_where_they_belong(home: Any) -> None:  # noqa: F811
    def seen(h: Home) -> list[str]:
        return [f"{one.content.title}: {one.content.steps[0].text}" for one in proposals(h, JONAS)]  # type: ignore[union-attr]

    def two() -> Home:
        h = home()
        h.plan("Geburtstag von Jonas", day(3, 28), step("Tisch reservieren", day(3, 20)))
        return h

    for text, need in (
        (
            "wir brauchen noch luftballons und girlanden für mikas geburtstag",
            "wir brauchen noch luftballons und girlanden",
        ),
        ("girlanden für mikas geburtstag besorgen", "girlanden besorgen"),
    ):
        h = two()
        assert "ja " in hears(h, text)
        assert seen(h) == [f"Ergänzung: {PARTY}: {need}"], text
        assert proposals(h)[0].content.steps[0].due_on < day(3, 13)  # type: ignore[union-attr]
    for text in (
        "nur für mich: ich brauche kerzen für mikas geburtstag",
        "wir brauchen noch wein für jonas geburtstag",
        "ich brauche für mikas geburtstag noch ein geschenk für ihn",
        "wir brauchen kerzen für pauls geburtstag",
    ):
        h = two()
        hears(h, text)
        assert len(proposals(h)) == 1 and seen(h) == [], text
    h = two()
    h.plan("Geburtstag von Mika bei Oma", day(3, 14), step("Fahrt klären", day(3, 10)))
    said = hears(h, "wir brauchen kerzen für mikas geburtstag")
    assert said.startswith("Wozu gehört das?") and PARTY in said and "bei Oma" in said and proposals(h) == []

    for title, text, is_noted in (
        ("Geburtstag von Lina", "geschenk fehlt noch", True),
        ("Linas Geburtstag", "mika ist eingeladen. geschenk fehlt noch", True),
        ("Geburtstag von Jonas", "geschenk fehlt noch", False),
        ("Geburtstag", "geschenk fehlt noch", False),
        ("Geburtstag von Lina", "geschenk für jonas fehlt noch", False),
        ("Geburtstag von Lina", "geschenk für ihn fehlt noch", False),
    ):
        h = home()
        said = Talk(h).say(f"antwort {h.plan(title, day(3, 21), step('Karte schreiben', day(3, 18)))}: {text}")
        assert (said.startswith("Notiert für")) is is_noted and ("Geht es um ein Geschenk" in said) is not is_noted, (
            text
        )


def test_news_for_a_plan_and_a_day_far_ahead(home: Any) -> None:  # noqa: F811
    def party(*more: Plan, hidden: bool = False) -> Home:
        h = home()
        asks = {"questions": ("Wie viele Kinder kommen?",)}
        h.put(Plan("Feier von Mika", "occasion", "Feier", day(2, 20), None, True, "person",
                   (step("Ort und Uhrzeit festlegen", day(2, 10)),), **asks), private=hidden)  # fmt: skip
        for one in more:
            h.put(one)
        return h

    where = "„Feier von Mika“? Antworte ja oder nein."
    other = Plan("Zoo", "occasion", "Zoo", day(2, 21), None, True, "person",
                 (step("Karten kaufen", day(2, 18)),), questions=("Wer kommt mit?",))  # fmt: skip
    for text, more, is_asked in (
        ("paul kommt doch nicht, sind jetzt 7 kinder", (), True),
        ("oma hilde kommt am 20. auch", (other,), True),
        ("8 kinder, bei uns daheim, 15 bis 18 uhr", (), True),
        ("paul kommt doch nicht, sind jetzt 7 kinder", (other,), False),  # it may be the zoo
        ("oma hilde kommt am 27. auch", (), False),
        ("das paket kommt doch nicht", (), False),
        ("unsere 2 kinder schlafen endlich", (), False),
        ("ich bin am computer von 8 bis 12 uhr", (), False),
        ("der wasserhahn im bad tropft", (), False),
    ):
        said = hears(h := party(*more), text)
        assert (where in said) is is_asked and chat_plans._answers(ANNA) == {}, (text, said)
        if is_asked:
            assert "Notiert für „Feier von Mika“" in Talk(h).say("ja"), text
    for who in (ANNA, JONAS):
        assert "Feier" not in hears(party(hidden=True), "es sind jetzt 7 kinder", who), who
    t = Talk(party(), UNCLEAR)  # Claude takes it for the step that is done
    t.claude.script.append(t.answer("erledigt", "Uhrzeit"))
    assert where in t.say("8 kinder, bei uns daheim, 15 bis 18 uhr") and t.claude.reads == 2
    h = party()  # right after a proposal, which waits for its number
    assert ONLY_ME in Talk(h).say("nächster zahnarzt in 6 monaten")
    assert where in hears(h, "paul kommt doch nicht, sind jetzt 7 kinder")
    assert "Notiert für „Feier von Mika“" in Talk(h).say("ja") and len(proposals(h)) == 1
    h = party()  # and the yes is never for the question before it
    assert "ja oder nein" in Talk(h).say("Erinnere mich morgen um 15 Uhr an das Paket")
    assert "nichts gespeichert" in (said := hears(h, "paul kommt doch nicht, sind jetzt 7 kinder")) and where in said
    said, changed = Talk(h).heard("ja")
    assert "Notiert für „Feier von Mika“" in said and changed == []

    for text, title, on, due in (
        ("nächster zahnarzt in 6 monaten, merk dir das", "nächster zahnarzt", day(8, 2), day(7, 5)),
        ("in einem halben jahr wieder zum zahnarzt", "wieder zum zahnarzt", day(8, 2), day(7, 5)),
        ("kontrolle beim kinderarzt in 3 wochen", "kontrolle beim kinderarzt", day(2, 23), day(2, 23)),
    ):
        h = home()
        t = Talk(h)
        said = t.say(text)
        [made] = proposals(h)
        assert isinstance(made.content, Plan) and (made.content.title, made.content.target_on) == (title, on), said
        assert made.content.steps[0].due_on == due and made.health and ONLY_ME in said and proposals(h, JONAS) == [], (
            text
        )
        assert "Eingeplant" in t.say(f"ja {made.id}") and title not in t.say("zeig alle", JONAS), text
        assert t.claude.calls == [], text
    t = Talk(home(), UNCLEAR, new)  # the double does see what goes out
    assert t.say("der wasserhahn im bad tropft") and t.claude.reads == 2
    for text in ("war vor 6 monaten beim zahnarzt", "in 3 wochen kein zahnarzt", "ben hat seit 3 wochen husten"):
        h = home()
        assert Talk(h).say(text) and proposals(h) == [], text
