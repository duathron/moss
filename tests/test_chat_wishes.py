"""Part W9-7: what parents write beside their plans finds its place: a wish, a need for a plan, news, a day far ahead.

All through `chat.respond` with a scripted Claude, so no request leaves the machine. Every table has nearly equal
sentences beside it that must end the other way. The family is made up.
"""

from datetime import date, datetime
from typing import Any

from test_chat_assign import Talk, home, parts  # noqa: F401
from test_chat_load import calendar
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
        ("karten für samstag besorgen", "karten besorgen", day(2, 6), day(2, 5), False),
        ("buch zum 20.3. besorgen", "buch besorgen", day(3, 20), day(2, 20), False),
        ("buch bis zum 20.3. besorgen", "buch besorgen", day(3, 20), day(3, 20), False),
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
        "oma könnte karten besorgen",
        "toll dass wir das planen",
        "hab keine lust zu putzen, kuchen kaufen",
        "gestern karten besorgen, heute zoo",
        "schatz, kannst du karten besorgen",
        "schatz, karten besorgen",
        "jonas brot holen, ich bleib da",
    ):
        h = home()
        hears(h, text)
        assert proposals(h) == [], text


def test_a_plan_with_two_days_is_over_after_the_last_one(home: Any) -> None:  # noqa: F811
    for title, work, asked in (
        ("Schließtag am 8. März und Flohmarkt am 13. März", "Kuchen backen", 14),
        ("Elternabend", "Bus für den Ausflug am 11. März bestellen", 12),
        ("Schließtag am 8. März", "Kuchen für 13 Kinder backen", 9),
        ("Fest", "Pfand bis 1.9. zurückbringen", 9),
        ("Fest", "Lina hat am 11. März Geburtstag", 9),
        ("Fest", "Halle unter 0203 11.3. anrufen", 9),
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
            "Torte verzieren",
            "Kekse backen und mitbringen",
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
    for text in ("jacke ist bestellt", "jacke ist da", "torte ist da", "kekse sind bestellt"):
        said, changed = Talk(boots()).heard(text)
        assert said.startswith("Gut. ") and said.endswith("bleibt offen.") and changed == [], (text, said)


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
    said, changed = Talk(evening()).heard("müll vergessen, mach ich heute noch")
    assert f"{bin_} bleibt offen" in said and "noch einmal" not in said and changed == []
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
    def after_yes(h: Home) -> list[str]:
        """What the other parent then reads of the one proposal, and before the yes nothing."""
        [made] = proposals(h)
        assert proposals(h, JONAS) == [] and made.private
        assert "Eingeplant" in Talk(h).say(f"ja {made.id}")
        plans = [one.content for one in memory.entries(h.conn, JONAS, "plan", "active") if one.id > made.id]
        return [one.text for plan in plans if isinstance(plan, Plan) for one in plan.steps]

    def two() -> Home:
        h = home()
        for title, on in (
            ("Geburtstag von Jonas", 28), ("Grillfest", 14), ("Party zum 40.", 19), ("Ausflug mit der Kita", 12)
        ):  # fmt: skip
            h.plan(title, day(3, on), step("Ort klären", day(3, 10)))
        return h

    for text, need in (
        (
            "wir brauchen noch luftballons und girlanden für mikas geburtstag",
            "wir brauchen noch luftballons und girlanden",
        ),
        ("girlanden für mikas geburtstag besorgen", "girlanden besorgen"),
        ("wir brauchen für mikas geburtstag noch pokemonkarten", "wir brauchen noch pokemonkarten"),
        (
            "wir brauchen für mikas geburtstag noch saft für alle, 8 kinder, sie kommen hungrig",
            "wir brauchen noch saft für alle, 8 kinder, sie kommen hungrig",
        ),
        ("wir brauchen noch ein geschenk für mikas geburtstag", "wir brauchen noch ein geschenk für mikas geburtstag"),
    ):
        h = two()
        assert "Noch siehst nur du das. Nach deinem Ja seht ihr es beide." in hears(h, text), text
        assert proposals(h)[0].content.title == f"Ergänzung: {PARTY}"  # type: ignore[union-attr]
        assert proposals(h)[0].content.steps[0].due_on < day(3, 13)  # type: ignore[union-attr]
        assert after_yes(h) == [need], text
    assert hears(h := two(), text := "geschenk für mika besorgen") and after_yes(h) == [text]
    h = two()  # a place is no plan
    assert "Ergänzung" not in hears(h, text := "ben braucht neue hausschuhe für die kita") and after_yes(h) == [text]
    said = hears(h := two(), "wir brauchen für mikas geburtstag nächstes jahr eine halle")
    assert "Tag konnte ich nicht lesen" in said and len(proposals(h)) == 1  # no error
    for text in (
        "nur für mich: ich brauche kerzen für mikas geburtstag",
        "wir brauchen noch wein für jonas geburtstag",
        "ich brauche für mikas geburtstag noch ein geschenk für ihn",
        "wir brauchen kerzen für mikas geburtstag, bleibt unter uns",
        "ich brauche eine kette für ihn für das grillfest",
        "ich brauche noch eine kette für die party",
        "wir brauchen noch eine torte für das grillfest, das ist ja auch sein geburtstag",
        "wir brauchen noch eine torte für das grillfest, er hat ja geburtstag",
        # the other parent without a name
        "wir brauchen für mikas geburtstag noch blumen für annchen",
        "wir brauchen für mikas geburtstag noch blumen für meine süße",
        "wir brauchen für mikas geburtstag noch blumen für die königin",
        "wir brauchen für mikas geburtstag noch einen ring, ich mache ihr einen antrag",
        "wir brauchen für mikas geburtstag noch eine kette, sie liebt silber",
        "wir brauchen für mikas geburtstag noch sekt, und sie bringen wir zum staunen",
        "wir brauchen für mikas geburtstag noch sekt, wir kommen sie holen",
        "wir brauchen für mikas geburtstag noch eine kette, schnecki liebt silber",
        "wir brauchen noch ein geschenk für mika, sie bekommt eine kette",
    ):
        h = two()
        hears(h, text)
        assert after_yes(h) == [], text
    h = two()  # a step for somebody else is no answer
    h.plan("Geburtstag von Lina", day(3, 21), step("Geschenk für Lina", day(3, 18)))
    for text in ("ich brauche noch ein geschenk für jonas geburtstag", "geschenk für jonas ist da"):
        assert "Lina" not in hears(h, text), text
    assert "Lina" in hears(h, "geschenk für lina ist da") and "Lina" not in hears(h, "geschenk für mika ist da")
    h = home()
    h.plan("Kitafest", day(3, 21), step("Geschenk besorgen", day(3, 18)))
    assert "besorgen" in hears(h, "geschenk ist da") and "besorgen" not in hears(h, "geschenk für jonas ist da")
    h = two()
    h.plan("Geburtstag von Mika bei Oma", day(3, 14), step("Fahrt klären", day(3, 10)))
    said = hears(h, "wir brauchen kerzen für mikas geburtstag")
    assert said.startswith("Wozu gehört das?") and PARTY in said and "bei Oma" in said and proposals(h) == []

    for title, text, is_noted in (
        (PARTY, "geschenk fehlt noch", True),
        ("Geburtstag von Oma", "mika ist eingeladen. geschenk fehlt noch", True),
        ("Geburtstag von Bärchen", "geschenk fehlt noch", False),
        ("Geburtstag von Lina", "mika ist eingeladen, ben bleibt daheim. geschenk fehlt noch", True),
        ("Geburtstag von Bärchen", "oma ist eingeladen. geschenk fehlt noch", False),
        ("Geburtstag von Bärchen", "mika ist nicht eingeladen. geschenk fehlt noch", False),
        ("Geburtstag von Bärchen", "mika ist woanders eingeladen. geschenk fehlt noch", False),
        ("Geburtstag von Jonas", "mika ist eingeladen. geschenk fehlt noch", False),
        ("Geburtstag von Oma und Vatertag", "geschenk fehlt noch", False),
        ("Geburtstag von Jonas", "geschenk fehlt noch", False),
        ("Geburtstag", "geschenk fehlt noch", False),
        ("Geburtstag von Lina", "geschenk für jonas fehlt noch", False),
        ("Geburtstag von Lina", "geschenk für ihn fehlt noch", False),
        (PARTY, "geschenk für mika ist da, 8 kinder, sie kommen um 15 uhr", True),
        (PARTY, "überraschung für annchen: kette", False),
        (PARTY, "meine süße kriegt auch ein geschenk", False),
        (PARTY, "geschenk für die beste ist eine kette", False),
        (PARTY, "geschenk für annchen ist eine kette", False),
        (PARTY, "sie kriegt auch ein geschenk", False),
    ):
        h = home()
        said = Talk(h).say(f"antwort {h.plan(title, day(3, 21), step('Karte schreiben', day(3, 18)))}: {text}")
        assert (said.startswith("Notiert für")) is is_noted and ("Geht es um ein Geschenk" in said) is not is_noted, (
            text
        )
    h = home()  # asked once for each plan, but always for "ihn"
    number = h.plan("Geburtstag von Lina", day(3, 21), step("Karte schreiben", day(3, 18)))
    for text, is_noted in (
        ("geschenk fehlt noch", False),
        ("geschenk fehlt noch", True),
        ("geschenk ist jetzt ein buch", True),
        ("geschenk für ihn fehlt noch", False),
        ("geschenk fehlt noch, eine uhr für papa", False),
        ("geschenk ist da, soll keiner wissen", False),
        ("gutschein kriegt er auch", False),
    ):
        assert Talk(h).say(f"antwort {number}: {text}").startswith("Notiert für") is is_noted, text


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
        ("paul kommt doch nicht, sind jetzt 7 kinder", (other,), True),  # a feast comes before the zoo
        ("oma hilde kommt am 27. auch", (), False),
        ("das paket kommt doch nicht", (), False),
        ("unsere 2 kinder schlafen endlich", (), False),
        ("ich bin am computer von 8 bis 12 uhr", (), False),
        ("die kita hat nur von 8 bis 12 uhr auf", (), False),
        ("mika kann nicht einschlafen", (), False),
        ("ben kommt nicht aus dem bett", (), False),
        ("paul kann nicht schwimmen", (), False),
        ("paul kann leider nicht", (), True),
        ("bei uns", (), False),
        ("der wasserhahn im bad tropft", (), False),
    ):
        said = hears(h := party(*more), text)
        assert (where in said) is is_asked and chat_plans._answers(h.conn, ANNA) == {}, (text, said)
        if is_asked:
            assert "Notiert für „Feier von Mika“" in Talk(h).say("ja"), text

    def feasts(*titles: str, first: int = 20) -> Home:
        steps = (step("Ort klären", day(2, 10)),)
        return party(*(Plan(title, "occasion", "Feier", day(2, first + n), None, True, "person", steps,
                            questions=("Wer kommt?",)) for n, title in enumerate(titles, 1)))  # fmt: skip

    news = "paul kommt doch nicht, sind jetzt 7 kinder"
    for answer, noted in (
        ("1", "„Feier von Mika“"), ("die zweite", "„Kitafest“"), ("2.", "„Kitafest“"),
        ("keins", None), ("nein", None), ("ja", "which"), ("1 und 2", "which"), ("3", "which"),
    ):  # fmt: skip
        t = Talk(h := feasts("Kitafest", "Zoo"), UNCLEAR, new)
        said, changed = t.heard(news)
        assert said.endswith("Wozu gehört das?\n1 „Feier von Mika“, Sa 20.02.\n2 „Kitafest“, So 21.02.\n"
                             "Antworte zum Beispiel 1 oder keins.") and changed == [], said  # fmt: skip
        said = t.say(answer)
        if noted == "which":
            assert said == chat_plans.WHICH_ONE_TEXT and chat_plans._answers(h.conn, ANNA) == {}, (answer, said)
            said, noted = t.say("2"), "„Kitafest“"
        if noted is None:
            assert "Gut, dann nicht." in said and chat_plans._answers(h.conn, ANNA) == {}, (answer, said)
        else:
            assert (
                said.startswith(f"Notiert für {noted}: „{news[:30]}") and len(chat_plans._answers(h.conn, ANNA)) == 1
            ), said
    t = Talk(feasts("Kitafest"), UNCLEAR, new)  # only the very next message answers it
    assert "Wozu" in t.say(news) and t.say("danke") and "Notiert" not in t.say("1")
    four = ("Kitafest", "Grillparty", "Omas Geburtstag")
    assert "4 „Omas Geburtstag“" in hears(feasts(*four), news)
    assert "Wozu" not in hears(h := feasts(*four, "Taufe"), news) and chat_plans._answers(h.conn, ANNA) == {}
    # what may be a surprise is not among them
    assert where in hears(feasts("Party zum 40."), news)
    (h := party(hidden=True)).put(other)  # no feast that both read: then the others
    assert "„Zoo“? Antworte ja oder nein." in hears(h, news)
    round_one = Plan("Party zum 40.", "occasion", "Party", day(2, 20), None, True, "person",
                     (step("Ort klären", day(2, 10)),), questions=("Wie viele kommen?",))  # fmt: skip
    (h := home()).put(round_one)  # after the yes both would read what may be a surprise
    assert "Party" not in hears(h, "es kommen jetzt 8 gäste, bei uns daheim")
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
    for text in ("war vor 6 monaten beim zahnarzt", "in 3 wochen kein zahnarzt", "ben hat seit 3 wochen husten",
                 "mika hatte in 3 wochen zweimal fieber", "in 2 wochen schon dreimal beim arzt gewesen",
                 "in 3 tagen ist die wunde verheilt"):  # fmt: skip
        h = home()
        assert Talk(h).say(text) and proposals(h) == [], text


# ---- part W9-9 ----


def test_a_reminder_without_a_time_takes_the_one_day_and_the_one_time_of_its_sentence(home: Any) -> None:  # noqa: F811
    for text, thing, when in (
        ("ich muss morgen die werkstatt anrufen wegen der reifen, sag um 9 bescheid",
         "die werkstatt anrufen wegen der reifen", "Mi, 03.02.2027 um 09:00"),
        ("am freitag abend müssen 2 kisten raus, meld dich um halb 8", "2 kisten raus", "Fr, 05.02.2027 um 19:30"),
        ("ich muss morgen die werkstatt anrufen, sag um 9 oder um 10 bescheid", "die werkstatt anrufen", None),
        ("ich muss morgen oder am freitag die werkstatt anrufen, sag um 9 bescheid", "die werkstatt anrufen", None),
        ("ich muss die werkstatt anrufen, sag um 9 bescheid", "die werkstatt anrufen", None),
        ("ich muss morgen die werkstatt anrufen, sag bescheid", "die werkstatt anrufen", None),
        ("morgen früh um 7 brotdosen machen, stups mich an", "brotdosen machen", "Mi, 03.02.2027 um 07:00"),
        # the time is another one than that to be told at, or it is for the other parent
        ("morgen um 14 uhr elterngespräch, sag mir vorher bescheid", "elterngespräch", None),
        ("morgen 14 uhr elterngespräch, erinner mich rechtzeitig", "elterngespräch", None),
        ("zug geht freitag 6:12, erinner mich früh genug", "zug", None),
        ("der laden macht morgen um 18 uhr zu, erinner mich ans abholen", "abholen", None),
        ("morgen um 9 hat jonas frei, erinner mich an brot", "brot", None),
        ("sag jonas morgen um 9 bescheid dass die tonne raus muss", "die tonne raus", None),
    ):  # fmt: skip
        said = Talk(home(), Reading("erinnerung", None, thing)).say(text)
        assert thing in said and ("Richtig?" in said) is (when is not None), said
        assert when in said if when else said.startswith("Wann soll ich"), said


def test_what_still_has_to_be_done_becomes_a_small_plan(home: Any) -> None:  # noqa: F811
    for text, is_offered, hidden in (
        ("geschenk ist da, muss noch eingepackt werden", True, True),
        ("regal steht, die schrauben fehlen noch", True, False),
        ("geschenk ist da, ist auch schon eingepackt", False, False),
        ("jonas muss noch tanken", False, False),
        ("ich muss noch die wäsche aufhängen", False, False),
        ("muss noch was eingepackt werden?", False, False),
        ("karte fehlt noch", True, False),
        ("muss noch arbeiten, komme später", False, False),
        ("sorry muss noch kurz weg", False, False),
        ("muss noch bezahlen", False, False),
        ("ben muss noch ins bett", False, False),
        ("muss noch nichts gemacht werden", False, False),
    ):
        h = home()
        said = hears(h, text)
        assert [one.content.title for one in proposals(h)] == [text] * is_offered, said
        assert proposals(h, JONAS) == []
        if is_offered:
            Talk(h).say(f"ja {proposals(h)[0].id}")
            assert (text in Talk(h).say("zeig alle", JONAS)) is not hidden, text
    h = home()  # the second look splits it
    text = "geschenk ist da, muss noch eingepackt werden"
    split = parts(("neu", None, [], "geschenk ist da", None, None), ("neu", None, [], text[17:], None, None))
    Talk(h, UNCLEAR, split).say(text)
    assert [one.content.title for one in proposals(h)] == [text]
    h = home()  # Claude does not take it for new
    Talk(h, UNCLEAR, parts(("unklar", None, [], text, None, None))).say(text)
    assert proposals(h) == []


def test_an_appointment_that_falls_away_still_stands_in_the_calendar(home: Any) -> None:  # noqa: F811
    stays = "„Flohmarkt in der Kita“ am Sa 13.02. steht weiter im Kalender. Fällt er ganz aus, nimm ihn dort bitte "
    stays += "selbst heraus."
    for text, is_said in (
        ("flohmarkt fällt aus wegen regen", True),
        ("der flohmarkt findet leider nicht statt, die kita hat geschrieben", True),
        ("die kita schreibt der flohmarkt findet nicht statt", False),
        ("der kuchen für den flohmarkt fällt weg", False),
        ("oma hat für den flohmarkt abgesagt", False),
        ("turnen fällt aus wegen regen", False),  # on two days
        ("turnen am 17.2. fällt aus wegen regen", False),  # said by another part, or not at all
        ("flohmarkt fällt nicht aus wegen regen", False),
        ("fällt der flohmarkt aus wegen regen?", False),
        ("vielleicht fällt der flohmarkt aus", False),
        ("schwimmen fällt aus wegen regen", False),
        ("den flohmarkt find ich super", False),
    ):
        h = home()
        days = (("02-10", None, "16:00", "Turnen Mika"), ("02-17", None, "16:00", "Turnen Mika"))
        calendar(h.w, ("02-13", None, "10:00", "Flohmarkt in der Kita"), *days)
        h.plan("Schließtag und Flohmarkt", day(2, 8), step("Kuchen für den Flohmarkt backen", day(2, 12)))
        t = Talk(h, Reading("streichen", None, None))
        t.claude.script.append(t.answer("streichen", "Kuchen für den Flohmarkt"))
        said = t.say(text)
        assert (stays in said) is is_said and said.count("im Kalender") == is_said, (text, said)
    h = home()  # what only one parent has in the calendar is not told to the other
    calendar(h.w, ("02-13", None, "10:00", "Flohmarkt in der Kita"), member=ANNA)
    for who in (ANNA, JONAS):
        said = Talk(h, Reading("streichen", None, None), new).say("flohmarkt fällt aus wegen regen", who)
        assert ("im Kalender" in said) is (who == ANNA), said
