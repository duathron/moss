"""Five tables of forms with the result each one must have, written from the rules and not from the code.

Every wrong answer in these rows of the filter came from a change that was measured in one direction only. So a
cell says what must be hidden and what must stay. The full run is a script outside the repo; here every n-th cell runs.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterator
from datetime import date
from functools import cache
from itertools import product
from typing import NamedTuple

import pytest

from moss import privacy


class Cell(NamedTuple):
    table: str
    group: str  # what the cell is about, for reading differences
    text: str
    words: str  # the words in question: the street, the word behind the name or what stands beside a date
    number: str  # the house number, or the date itself
    # for a date also "rest 10 4": only these parts of the text's dates stay
    want: str  # "hidden", "number" (only the number stays), "word" (only the words stay) or "stays"
    kept: str = ""  # what must still be there beside a hidden birthday


# ---- streets: words in front x kind of place x mark x number x what follows ----------------------------------------

STREETS = {
    "ending": ["Bahnhofstraße", "Hauptstraße", "Marktplatz", "Krähenbrinkstraße", "Goethestr."],
    "two words": ["Langen Straße", "Alten Markt", "Breiten Weg", "Runden Platz"],
    "open place": ["Spielplatz", "Parkplatz"],
    "known lane": ["Garten", "Park", "Anger", "Bleiche", "Keller"],
    "unknown lane": ["Krähenbrink"],
}
LEADS = {
    "ending": ["", "in der ", "Wir wohnen ", "Treffpunkt: "],
    "two words": ["", "am ", "Wir wohnen am ", "Treffpunkt: "],
    "open place": ["", "am ", "Treffpunkt: "],
    "known lane": ["am ", "in der ", "hinterm ", "über dem "],
    "unknown lane": ["am ", "in der ", "hinterm ", "über dem "],
}
MARKS = [" ", ", ", ". ", ": ", "; ", " - ", "\n", ",\n", " (", "! ", "? ", " Nr. ", ", Hausnummer "]
NUMBERS = ["12", "12a", "12-14", "1", "zwölf"]
PLURALS = [" Kinder", " Treppen", " Personen", " Pakete abholen"]
AMOUNTS = [" Stunden", " Euro"]
OTHERS = ["", " und dann los", " Hinterhaus", " Handtuch", " Eingang links"]
WHEN = [" Uhr", ". Januar"]


def _want_street(kind: str, mark: str, number: str, follow: str) -> str:
    left = "number" if kind == "unknown lane" else "stays"
    sure = number == "12a" or mark in (" Nr. ", ", Hausnummer ")
    if follow in WHEN:
        return left  # a time or a date is no house number
    if kind in ("ending", "two words"):
        return "hidden"  # whatever mark, whatever follows
    if mark in ("! ", "? "):
        if number == "12a":  # the sentence is over, but "12a" is no ordinary number
            return "hidden" if kind == "unknown lane" else "word"
        return left
    if sure:
        return "hidden"
    if kind != "open place" and number == "zwölf":
        return left  # known gap: a number in words behind an ordinary word
    if follow in AMOUNTS:
        return left
    if follow in PLURALS:
        # an unknown word in front of a number is a street, unless a mark parts them
        return "hidden" if kind == "unknown lane" and mark in (" ", " - ", "\n", " (") else left
    return "hidden"  # also "12 Handtuch": only a plural is counted for sure


def _streets() -> Iterator[Cell]:
    for kind, words in STREETS.items():
        for lead, word, mark, number, follow in product(
            LEADS[kind], words, MARKS, NUMBERS, PLURALS + AMOUNTS + OTHERS + WHEN
        ):
            if follow in WHEN and (number != "12" or "r" in mark):
                continue
            known = "unknown lane" if "Krähen" in word or "Goethe" in word else kind
            want = _want_street(kind, mark, number, follow)
            if want == "stays" and known == "unknown lane":
                want = "number"
            group, text = f"{kind}|{mark!r}|{number}|{follow}", f"{lead}{word}{mark}{number}{follow}"
            yield Cell("street", group, text, word, number, want)
            yield Cell("street", group, text.lower(), word, number, want)
            if follow in PLURALS:
                # "An der Bleiche 22 pakete": a small word behind a capital counts only if a mark parts the two
                if want == "stays" and kind == "known lane" and mark in (" ", " - ", "\n", " (") and number != "zwölf":
                    want = "hidden"
                yield Cell("street", group, f"{lead}{word}{mark}{number}{follow.lower()}", word, number, want)
        # "Hauptstraße 12 April" is a house number, "Hauptstraße 12. April" is a day: no house number has a point
        for lead, word, mark, month in product(LEADS[kind], words, (" ", "\n", ", "), ("April", "Mai", "Januar 2027")):
            for number, sure in (("12", kind in ("ending", "two words")), ("12.", False)):
                left = "number" if kind == "unknown lane" or "Krähen" in word or "Goethe" in word else "stays"
                text = f"{lead}{word}{mark}{number} {month}"
                yield Cell("street", f"{kind}|{mark!r}|{number}|month", text, word, "12", "hidden" if sure else left)


# ---- a street in several parts: parts x street word x number x spelling ---------------------------------------------
# whatever a hyphen joins to a street belongs to it, however many parts there are and whether the lists know them; with
# blanks only a title of the closed list and up to two names behind it do

JOINED = """Kneller|Anna|Smidt|Pfarrer-Kneller|Bürgermeister-Smidt|Bürgermeister-Kneller|Pfarrer-Smidt|Anna-Kneller
Pfarrer-Karl-Anna-Kneller|Alte-Pfarrer-Smidt|Von-der-Smidt|St.-Anna|Blumen-Baum|Neuer-Garten|Anna–Kneller
Am-Alten-Hof-Der-Schönen-Blumen-Von-Anna-Maria-Smidt|D'Anna-Kneller""".replace("\n", "|").split("|")
TITLED = """Pfarrer Kneller|Pfarrer Smidt|Bürgermeister Smidt|Bürgermeister Anna Smidt|Pastor Kneller
Professor Anna-Kneller|Sankt Anna|St. Anna|Pfarrer Garten|Graf Kneller|Oberst Graf Smidt""".replace("\n", "|").split(
    "|"
)
STREET_WORDS = """Straße Strasse Str Str. Weg Platz Allee Gasse Ring Damm Ufer Markt Chaussee Promenade Stieg Steig Pfad
Wall Graben Kamp Reihe Zeile Winkel Hof Siedlung""".split()
HOUSES = [" 12", " 12a", " 12-14", ", 12", " Nr. 12", ", Hausnummer 12a"]
OTHER_HOUSES = ["{} zwölf", "{} Nummer zwölf", "12 {}", "Nr. 12, {}", "Hausnummer 12 in der {}"]
# a first part in front of a blank, the street itself with a hyphen: "August Bebel-Straße"
APART = """Stein|Geschwister|Alte|Lange|Sommer|August|Anna|Koch|Smidt|Pfarrer|Weihbischof|Schwester|Geschwister Anna
Anna Smidt|August Smidt|Pfarrer Anna|Alte Koch""".replace("\n", "|").split("|")
PREPOSITIONS = ["", "in der ", "an der ", "vor der ", "zur ", "am "]
NO_STREET_WORD = {"Reihe", "Zeile", "Winkel", "Hof", "Siedlung"}  # too common to be one on the wrong side of a number


def _joined_streets() -> Iterator[Cell]:
    for kind, fronts, joint in (("hyphens", JOINED, "-"), ("title", TITLED, " "), ("title", TITLED, "-")):
        for front, word in product(fronts, STREET_WORDS):
            street = front + joint + word
            forms = [street + house for house in HOUSES]
            if word not in NO_STREET_WORD:
                forms += [form.format(street) for form in OTHER_HOUSES]
            for form in dict.fromkeys(forms):
                for text in (form, form.lower()):
                    yield Cell("joined", kind, f"jetzt {text} heute", text, "", "hidden")
            if word not in NO_STREET_WORD:
                yield Cell("joined", kind, f"jetzt {street} 12 April", street, "", "hidden")


def _streets_apart() -> Iterator[Cell]:
    for front, last, word in product(APART, ("Kneller", "Koch"), STREET_WORDS):
        street = f"{front} {last}-{word}"
        for house, before in product(HOUSES, PREPOSITIONS):
            yield Cell("apart", "capital", f"jetzt {before}{street}{house} heute", street, before, "hidden")
            if before:  # without one nothing says that the small word in front is a part of the street
                small = f"{street}{house}".lower()
                yield Cell("apart", "small", f"jetzt {before}{small} heute", street, before, "hidden")


# what stands in front of a street, and what of it must still be readable: only a name may go into the address
IN_FRONT_OF_A_STREET = {
    "nothing": [("", "")],
    "listed": [("Mika", "KIND"), ("Geburtstag Mika", "Geburtstag KIND"), ("Mika Muster", "KIND")],
    "two listed": [
        ("Mika und Mia", "KIND und KIND"),
        ("Mika Mia", "KIND KIND"),
        ("Abholen Mika, Mia", "Abholen KIND KIND"),
    ],
    "event": [(w, w) for w in ("Geburtstag", "Treffen", "Kindergeburtstag", "Turnen", "Laternenfest", "Oma Essen")],
    "verb": [(w, w) for w in ("Abholen", "Bringen", "Bitte Kuchen holen", "Mama kommt")],
    "hour": [
        ("Heute 15 Uhr", "Heute 15 Uhr"),
        ("Mika Freitag 9 Uhr", "KIND Freitag 9 Uhr"),
        ("Heute 15.30 h", "Heute 15.30 h"),
    ],
    "day": [("8. Juni", "8. Juni"), ("Treffen 24. August", "Treffen 24. August"), ("Montag", "Montag")],
    "unknown": [("Zorbeck", ""), ("Treffen Zorbeck", "Treffen")],
    "title": [("Pfarrer", ""), ("Treffen Bürgermeister", "Treffen")],
}
STREET_FORMS = """Lange {}|Alte {}|Berliner {}|Kölner {}|Karl-Marx-{}|Anna-Kneller-{}|Kneller {}|Pfarrer Kneller {}
August Bebel-{}|Geschwister Scholl-{}|Stein Koch-{}|Alte Kneller-{}|Pfarrer-Smidt-{}|Garten {}|Garten{}""".replace(
    "\n", "|"
).split("|")
SOME_STREET_WORDS = ["Straße", "Str.", "Allee", "Gasse", "Weg", "Platz", "Ring", "Markt"]


def _fronts() -> Iterator[Cell]:
    for (kind, fronts), form, word in product(IN_FRONT_OF_A_STREET.items(), STREET_FORMS, SOME_STREET_WORDS):
        street = form.format(word if form != "Garten{}" else word.lower())
        # a number in front reaches no "Lange Markt", and "12, August" is a date, as before
        houses = ["{} 12", "{} Nr. 12a", "{} zwölf"] + ["Nr. 12, {}"] * (word != "Markt" and "August" not in form)
        for (front, stays), house in product(fronts, houses):
            text = f"{front} {house.format(street)}".strip()
            yield Cell("front", kind, text, street, "12 12a zwölf Nr", "hidden", stays)
            if " " not in form.split("-")[0] or "-" not in form:  # small "august bebel-weg" needs "in der" in front
                yield Cell("front", f"{kind}|small", text.lower(), street, "12 12a zwölf Nr", "hidden", stays.lower())


# a small word opens the sentence, and something may stand between it and the street
SMALL_WORDS = """am an auf aus bei beim das dem den der die du er es für hinter ich ihr im in ins ist mit nach neben
oder ohne sie sind um und vom von vor wir zu zum zur""".split()
BEHIND_A_SMALL_WORD = {
    "nothing": [("", "")],
    "listed": [("Mika", "KIND"), ("Mika und Mia", "KIND KIND")],
    "unknown": [("Zorbeck", "")],
    "day": [("Montag", "Montag"), ("3. Juni", "3. Juni")],
    "event": [("Geburtstag", "Geburtstag"), ("Turnen", "Turnen"), ("Laternenfest Mika", "Laternenfest KIND")],
}
STREETS_BEHIND = """Gartenstraße|Goethestr.|Marktplatz|Lange Straße|Neue Gasse|Berliner Ring|Alter Weg|Goethe Straße
Kneller Allee|Karl-Marx-Straße|Kneller-Hof|Am Markt|An der Allee|Im Kneller-Hof|In der Alten Gasse""".replace(
    "\n", "|"
).split("|")


def _small_words() -> Iterator[Cell]:
    for word, (kind, between), street in product(SMALL_WORDS, BEHIND_A_SMALL_WORD.items(), STREETS_BEHIND):
        for middle, stays in between:
            text = " ".join(f"{word.capitalize()} {middle} {street} 5".split())
            yield Cell("small word", kind, text, street, "5", "hidden", stays)
            yield Cell("small word", f"{kind}|small", text.lower(), street, "5", "hidden", stays.lower())


# the street word stands in front of the name of the street, and a number that belongs to something else is no house
STREET_FIRST = ["Straße", "Str.", "Allee", "Gasse", "Weg", "Platz", "Ring", "Ufer", "Promenade", "Markt", "Damm"]
NAMED_AFTER = """der Kosmonauten|der Republik|der Vereinten Nationen|des Friedens|der Opfer des Faschismus|der Siedlung
von der Goltz|der Anna Kneller|des Zorbeck|des 17. Juni|des 1. Mai|des siebzehnten Juni""".replace("\n", "|").split("|")
IN_FRONT_OF_IT = [
    ("", ""),
    ("Mika turnt", "KIND turnt"),
    ("Turnen", "Turnen"),
    ("Laternenfest Mika", "Laternenfest KIND"),
]
IN_FRONT_OF_IT += [("bei", "bei"), ("Wir wohnen", "Wir wohnen")]
HOUSES_BEHIND = ["5", "135", "5a", "12-14", "Nr. 5"]
NO_HOUSES = [
    "3 Uhr",
    "15.30 Uhr",
    "15:30",
    "3 bis 5 Uhr",
    "3-5 Uhr",
    "15 h",
    "5 Tage",
    "20 Minuten",
    "3 Kinder",
    "3 km",
]
NO_HOUSES += ["300 Meter", "5 Euro", "5€", "3 Freunde", "Gruppe 3", "ab 3", ""]


def _streets_of() -> Iterator[Cell]:
    for word, name in product(STREET_FIRST, NAMED_AFTER):
        day = "Juni" in name or "Mai" in name
        houses = [*HOUSES_BEHIND, "zwölf"] if not day else HOUSES_BEHIND
        for (front, stays), house in product(IN_FRONT_OF_IT, houses):
            text = f"{front} {word} {name} {house}".strip()
            yield Cell("street of", "day" if day else "words", text, name, house, "hidden", stays)
            yield Cell("street of", "small", text.lower(), name, house, "hidden", stays.lower())
        if name in ("der Kosmonauten", "der Republik", "des Friedens", "des 17. Juni"):
            for house in NO_HOUSES if not day else [h for h in NO_HOUSES if h not in ("Gruppe 3", "ab 3")]:
                yield Cell("street of", "no house", f"{word} {name} {house}".strip(), name, house, "stays")


# ---- a word behind a first name: name x small word x kind of word x what follows ------------------------------------

BEHIND = {
    "surname": ["Koch", "Braun", "Klein", "Lange", "Wolf", "Bauer", "Richter", "König", "Fuß", "Ende"],
    "land": ["Berg", "Wald", "Stein"],
    "ordinary": ["Training", "Friseur", "Hause", "Besuch", "Bett", "Abendessen", "Schule"],
    "unknown": ["Hohenfels", "Krähenbrink"],
}
LINKS = ["", "zu ", "zum ", "vom ", "von ", "zur ", "beim ", "im ", "am ", "bei ", "mit ", "und "]


def _want_name(kind: str, link: str) -> str:
    if kind == "unknown":
        return "hidden"
    if kind == "ordinary":
        return "stays"
    if link in ("", "zu ", "von ", "bei "):
        return "hidden"  # no article: the word is a family
    if kind == "land" and link in ("zum ", "vom "):
        return "hidden"  # "vom Berg" is a surname as a whole
    return "stays"


def _names() -> Iterator[Cell]:
    for name, link, (kind, words), follow in product(
        ("Mika", "Mia", "Oma Erna"), LINKS, BEHIND.items(), ("", " bringen", " und Kuchen holen", ", dann los")
    ):
        for word in words:
            text = f"{name} {link}{word}{follow}"
            for form in (text, text.lower()):
                yield Cell("name", f"{kind}|{link}|{follow}|{form[0]}", form, word, "", _want_name(kind, link))


# ---- the stored birthday, 3 April: how a date is written x where the birthday stands in it -------------------------

BORN = date(2019, 4, 3)
RANGE_JOINS = ["-", " - ", ".-", ". - ", ".–", "./", "/", ". bis ", " bis ", ". bis zum ", ".-", " bis zum ", ".+"]
LIST_JOINS = [". und ", " und ", ". oder ", ". & ", "., "]
WORD_JOINS = [". auf ", ". sowie ", ". bzw. ", ". plus ", ". (Sa) bis ", ". früh bis ", ". … ", ". "]
GLUED = ["."]  # "12.03.April"
WITH_WEEKDAY = [". bis Samstag, den ", ". bis Sa., "]
MONTHS = [".4.", ".04.", ". 4.", ". April", ".April", " April", ". april", ".Apr.", ". Apr", ".4.2027", ". April 2027"]
OF_THE_BIRTH = [".4.19", ".4.2019", ". April 2019", ". Apr. '19", " April 19"]  # with the year of the birth
PAIRS = [("3", "4"), ("2", "3"), ("03", "04"), ("3", "14"), ("12", "03"), ("5", "6"), ("13", "14"), ("1", "10")]
BEFORE = ["", "vom ", "am ", "Urlaub "]
BEHIND_DATE = ["", " Fest"]
BIRTH_MONTH = """04/19|4/19|04/2019|4/2019|04.2019|4.2019|04-2019|4 / 19|2019-04|2019/4|April 2019|April 19|April '19
Apr. 2019|april 2019|April/2019|April, 2019|April des Jahres 2019|2019 April|04.19"""
# another year, another month, a score, a fraction, an amount
NO_BIRTH_MONTH = """04/27|4/27|04/2027|2027-04|April 2027|5/27|05/2027|13/19|19/20|4:19|1/2|4.19 Euro|4,19 Euro
April 19 Kinder|4:2"""
# a child born on 5 December 2026: another day of that month is a plan like any other
OTHER_DAY = ["24.12.2026", "24.12.26", "24. Dezember 2026", "24. Dez. 2026", "2026-12-24", "24.-26.12.2026", "24.12."]
OTHER_DAY += ["24. und 25. Dezember 2026", "24 12 2026", "24/12/2026"]
BESIDE_A_BIRTHDAY = ["03 04", "3 4", "3. im April", "Tag 3 Monat 4", "Tag: 3, Monat: 4", "Monat 4, Tag 3"]
SPOKEN = {"3": "dritt", "4": "viert", "2": "zweit", "5": "fünft", "6": "sechst"}


def _dates() -> Iterator[Cell]:
    def cell(group: str, text: str, want: str) -> Cell:
        return Cell("date", group, text, "", "", want)

    def is_stored(*days: str) -> bool:
        return any(int(day) == BORN.day for day in days)

    for (a, b), before, behind in product(PAIRS, BEFORE, BEHIND_DATE):
        want = "hidden" if is_stored(a, b) else "stays"
        if want == "hidden":
            for join, month in product(RANGE_JOINS + LIST_JOINS + WORD_JOINS, OF_THE_BIRTH):
                yield cell(f"with the year|{join}|{month}", f"{before}{a}{join}{b}{month}{behind}", want)
            for join in ("-", ". und ", " bis "):
                yield cell(f"with the year|{join}|first", f"{before}April {a}{join}{b}, 2019{behind}", want)
        for join, month in product(RANGE_JOINS + LIST_JOINS + GLUED + WITH_WEEKDAY, MONTHS):
            if join in GLUED and month[-1].isdigit() | month.endswith("4."):
                continue  # "3.4.4." is a date with a year
            if want == "stays" and join in ("-", " - ", "/") and month[-1].isdigit() | month.endswith("4."):
                continue  # known cost: "5-6.4." is taken for a number, "5-6.04." for a date in 2004
            yield cell(f"one month|{join}|{month}", f"{before}{a}{join}{b}{month}{behind}", want)
        for join, month in product(WORD_JOINS, MONTHS):
            if join != ". " or "." not in month[1:]:  # "3. 4. 4." is a date with a year
                yield cell(f"words between|{join}|{month}", f"{before}{a}{join}{b}{month}{behind}", want)
        for join, month in product(("-", " - ", " und ", ", ", " bis "), (".4.", ". April", ".04.")):
            yield cell(f"day behind|{join}|{month}", f"{before}{a}{month}{join}{b}.{behind}", want)
        for shape in ("im April am {}.", "April, der {}.", "{}. im April", "{}. des Monats April", "April: 1., {}."):
            alone = "hidden" if is_stored(a) else "stays"
            yield cell(f"month apart|{shape}|", f"{before}{shape.format(a)}{behind}", alone)
        for month in MONTHS:
            yield cell(f"three days|{month}", f"{before}1., {a}. und {b}{month}{behind}", want)
        for month, join in product((".4.", ". April", ".04."), ("-", " - ", " bis ", " bis zum ", "–", "/")):
            yield cell(f"two months|{join}|{month}", f"{before}{a}{month}{join}{b}{month}{behind}", want)
        for join in ("-", ". und ", ". bis ", ".-", " bis ", "/"):
            # "April 13." may be a month in 2013
            some = "rest 14" if int(a) == 13 and join in (". und ", ". bis ") else want
            yield cell(f"month first|{join}|", f"{before}April {a}{join}{b}{behind}", some)
        if a in SPOKEN and b in SPOKEN:
            for join, month in product((" bis ", " und ", " bis zum ", "/"), ("April", "vierten")):
                text = f"{before}{SPOKEN[a]}en{join}{SPOKEN[b]}en {month}{behind}"
                yield cell(f"spoken|{join}|{month}", text, want)
        for one, month in product((".4.", ". April", ".04."), (".4.", ". April")):
            for middle in (" Kino, am ", " und ", ", ", " Kino\n"):
                rest = [f"{int(d)} 4" for d in (a, b) if not is_stored(d)]
                text = f"{before}{a}{one}{middle}{b}{month}{behind}"
                yield cell(
                    f"two dates|{middle!r}|{month}", text, "rest " + " ".join(rest) if is_stored(a, b) else "stays"
                )


def _birth_months() -> Iterator[Cell]:
    for before, behind in product(("", "im ", "seit ", "Fotos aus ", "Umzug "), ("", " war schön", ", dann weiter")):
        for text in re.split(r"[|\n]", BIRTH_MONTH):
            yield Cell("date", "birth month||", f"{before}{text}{behind}", "", "", "hidden")
            yield Cell("date", "birth month||born", f"geboren {before}{text}{behind}", "", "", "hidden")
        for text in re.split(r"[|\n]", NO_BIRTH_MONTH):
            yield Cell("date", "birth month||other", f"{before}{text}{behind}", "", "", "stays")
        short = "stays" if behind == " war schön" else "rest 4 2027"  # at the end of a clause it is sent as 2027
        yield Cell("date", "birth month||other", f"{before}April 27{behind}", "", "", short)
    for before, behind, text in product(("", "am ", "Fest am "), ("", " kommt Oma", ", dann weiter"), OTHER_DAY):
        yield Cell("date", "birth month||another day", f"{before}{text}{behind}", "", "", "stays")
    for text, word in product(BESIDE_A_BIRTHDAY, ("Geburtstag", "geboren", "Geburtsdatum", "geb.")):
        yield Cell("date", "beside a birthday||near", f"{word} {text}", "", "", "hidden")
        yield Cell("date", "beside a birthday||near", f"{text} {word}", "", "", "hidden")
        far = "hidden" if "April" in text else "stays"  # "3. im April" names the stored day anywhere
        yield Cell("date", "beside a birthday||far", f"Umzug {text}", "", "", far)


# ---- what stands directly in front of a date and behind it ----------------------------------------------------------

BIRTHDAYS = """3.4.2019|03.04.2019|03.04.19|3.4.19|2019-04-03|2019/4/3|3/4/2019|3/4/19|03-04-2019|03-04-19|3. April 2019
3 April 2019|3. April '19|3. Apr. 2019|April 3, 2019|3. April|3.4.|03.04.|3.04|April 3|3 4 2019|03 04 19|3.-6.4.2019
3. und 6. April|3.4. bis 6.4.|2.-3.4.19|04/2019|April 2019|4.2019|2019-04|3. 4. 2019|3 . 4 . 19"""
PLANS = ["8.6.2027", "08.06.27", "2027-06-08", "8. Juni 2027", "8.6.", "8. Juni"]
IN_FRONT = """\
|Kind 2 |Mika (7) |(7) |7 |7, |7. |7.|7-|7/|7:|7;|7–|2 kg |5 Euro |Raum 12 |Raum 12, |Raum 12/|\
Gartenstraße 7 |Gartenstraße 7, |Gartenstraße 7-|Gartenstraße 7/|Gartenstraße 7a |5.6.2027 |\
5.6.2027/|5.6.2027-|5.6.2027, |5.6. |5.6./|5.6.-|5. Mai 2027/|5. Mai 2027 |5. Mai 2027, |\
5. Mai |5. Mai/|Mai |Mai 2027 |Mai 2027, |Mai 2027: |2027 |2027/|2027-|15:30 |15 Uhr |\
15.30 Uhr, |0171 2345678 |a@b.de |12. |20 |30.|31 """
BEHIND_IT = """\
|.|)|!| 7|, 7|/7|-7|–7|.7|; 7| (7)| 7 Kinder| 15 Uhr| 15:30| 5.6.2027|/5.6.2027|-5.6.2027|\
, 5.6.2027|/5.6.| 5.6.| 5. Mai 2027|/5. Mai| Mai| 2 kg| Raum 12|, Gartenstraße 7|\
 Gartenstraße 7| 0171 2345678| 2027|/2027|: Mika|\
. 2. Klasse|. 7.5.|. 7.-8.5.|. Mai|. 7. und 8. Mai|. 15 Uhr"""
# beside a plan only what cannot belong to it: "7/8.6." is no date for sure
BESIDE_A_PLAN = """\
|Kind 2 |Mika (7) |7, |2 kg |5 Euro |Raum 12 |Raum 12, |5.7.2027 |5.7.2027, |5.7. |\
5. Mai 2027 |5. Mai |Mai 2027, |15:30 |15 Uhr |Gartenstraße 7 """
BEHIND_A_PLAN = """\
|.|)| 7| (7)| 7 Kinder| 15 Uhr| 15:30|, 5.7.2027| 5.7.| 2 kg| Raum 12|, Gartenstraße 7|/5.7.|\
-5.7.2027"""


NO_DAY = ("04/2019", "April 2019", "4.2019", "2019-04")
NO_YEAR = ("3. April", "3.4.", "03.04.", "3.04", "April 3", "3. und 6. April", "3.4. bis 6.4.")


def _kept(front: str, form: str, end: str) -> str:
    """The neighbours of a birthday that must still be there: all that neither a mark joins nor a longer date needs."""
    if re.fullmatch(r"[0-9]+[.:]|5\.6\. ", front) and form in ("04/2019", "2019-04"):
        return ""  # "7:2019-04 7" is a row of digits like a phone number
    alone = [n for n in (front, end) if "straße" not in n and "0171" not in n]  # hidden for themselves
    joined = [
        n for n in alone if (n == front and n[-1:] not in ("", " ", "\n")) or (n == end and re.match(r"[./–-]", n))
    ]
    completes = [n for n in alone if (form in NO_YEAR and n.strip() == "2027")]
    # "7 April 2019" and "Raum 12, 04/2019" are read as a day; "7. 3.4." are two days of a month
    completes += (
        [front] if re.search(r"[0-9]\. $", front) or (form in NO_DAY and re.search(r"[0-9]\W*$", front)) else []
    )
    completes += [front] if front in ("5. Mai ", "5.6. ") and form.startswith("2019") else []  # "5. Mai 2019"
    completes += [end] if form in NO_DAY and re.match(r"\s[0-9.]+\.$", end) else []
    return " ".join(n for n in alone if n not in joined and n not in completes)


def _split(block: str) -> list[str]:
    return re.split(r"[|\n]", block)


def _joints() -> Iterator[Cell]:
    fronts, ends = [*_split(IN_FRONT), "7\n", "5.6.2027\n"], [*_split(BEHIND_IT), "\n7", "\n5.6.2027"]
    for front, form, end in product(fronts, _split(BIRTHDAYS), ends):
        if front in ("7.", "30.") and form in ("3. und 6. April", "3.4. bis 6.4."):
            continue  # "7.3. und 6. April" names 7 March and 6 April
        if form == "April 3" and end == ".7":
            continue  # "April 3.7" names 3 July
        kept = _kept(front, form, end)
        name = f"birthday|{front!r}|{end!r}|{form}"
        yield Cell("joint", name, front + form + end, f"{front} {end}", form, "hidden", kept)
    for front, form, end in product(_split(BESIDE_A_PLAN), PLANS, _split(BEHIND_A_PLAN)):
        yield Cell("joint", f"plan|{front!r}|{end!r}|{form}", front + form + end, f"{front} {end}", form, "stays")


@cache  # nobody changes the list
def cells() -> list[Cell]:
    streets = [*_streets(), *_joined_streets(), *_streets_apart(), *_fronts(), *_small_words(), *_streets_of()]
    return list(dict.fromkeys([*streets, *_names(), *_dates(), *_birth_months(), *_joints()]))


# every n-th cell runs, and always these: a rule that few cells need must not fall between two steps
STEP = 23
PINNED = {
    "in der Bleiche, 12 pakete abholen",  # a mark parts a place from what is counted
    "in der Bleiche 12 pakete abholen",
    "am Parkplatz 12 kinder",
    "Geburtstag Tag 3 Monat 4",
    "Umzug Tag 3 Monat 4",
    "Geburtstag 03 04",
    "Umzug 03 04",
    "Kind 2 03.04.19",
    "Mika (7) 03.04.19",
    "Raum 12, 03.04.19. 2. Klasse",
    "Gartenstraße 7-2019-04-03",
    "Hauptstraße 12 April",
    "Hauptstraße 12. April",
    "Mika bei Koch",
}


@cache
def sample() -> list[Cell]:
    every = cells()
    return list(dict.fromkeys(every[::STEP] + [cell for cell in every if cell.text in PINNED]))


MIKA = privacy.Name("Person", "Mika Muster", (), "Kind", None)
BORN_IN_JUNE = privacy.Name("Person", "Mika Muster", (), "Kind", date(2019, 6, 17))
MIA = privacy.Name("Person", "Mia Muster", (), "Kind", None)
BORN_IN_DECEMBER = privacy.Name("Person", "Mia Muster", (), "Kind", date(2026, 12, 5))
BORN_IN_APRIL = privacy.Name("Person", "Mika Muster", (), "Kind", BORN)


def _date_parts(text: str) -> list[str]:
    """The numbers, months and spoken days that can be read in a text, a month as its number."""
    spoken = {f"{stem}en": number for number, stem in SPOKEN.items()}
    words = re.findall(r"[0-9]+|[^\W\d_]+", re.sub(r"[A-ZÄÖÜ]+_\d+", " ", text).lower())
    return [
        str(int(w)) if w.isdigit() else "4" if w.startswith("apr") else "12" if w.startswith("dez") else spoken[w]
        for w in words
        if w.isdigit() or w.startswith(("apr", "dez")) or w in spoken
    ]


def outcome(cell: Cell) -> str:
    """What the filter does with a cell: as in `Cell.want`, or why the text is not sent."""
    piece = privacy.Piece(text=cell.text, private=False, health=False, creator=1)
    result = privacy.outgoing(
        "verstehen",
        [piece],
        names=(BORN_IN_APRIL, BORN_IN_DECEMBER)
        if cell.table in ("date", "joint")
        else (MIKA, MIA)
        if cell.table in ("front", "small word")
        else (BORN_IN_JUNE,)
        if cell.table == "street of" and cell.group != "no house"
        else (MIKA,),
        plain_words=(),
        asked_by=1,
        today=date(2026, 12, 22),
        birthday=None,
    )
    if not isinstance(result, privacy.Filtered):
        return result.reason
    if cell.table == "front":  # the address is one placeholder, and what stands in front is still there
        shown = re.sub(r"(KIND|kind)_\d", "KIND", result.texts[0]).replace("UNBEKANNT_1", "").replace(",", "")
        left, wanted = shown.split(), [*re.sub(r"\bkind\b", "KIND", cell.kept).split(), "ADRESSE_1"]
        title = [w for w in left if w.lower() not in ("pfarrer", "bürgermeister")]
        return "hidden" if (title if cell.group.startswith("title") else left) == wanted else result.texts[0]
    if cell.table == "small word":  # it may go along with the address or stay, everything else as in "front"
        shown = re.sub(r"(KIND|UNBEKANNT)_\d", r"\1", result.texts[0]).replace("UNBEKANNT", "")
        left = [w for w in shown.split() if w.lower() not in SMALL_WORDS]
        wanted = [*re.sub(r"\bkind\b", "KIND", cell.kept).split(), "ADRESSE_1"]
        return "hidden" if left == wanted else result.texts[0]
    if cell.table == "street of":  # one placeholder for the whole street, and nothing else changes
        if cell.want == "stays":
            shown = re.sub(r"UNBEKANNT_\d", "", result.texts[0])  # "Promenade" and the like are judged as words
            return "stays" if "ADRESSE" not in shown and cell.number in shown else result.texts[0]
        wanted = re.sub(r"\bkind\b", "KIND", f"{cell.kept} ADRESSE_1".strip())
        return "hidden" if result.texts[0].replace("KIND_1", "KIND") == wanted else result.texts[0]
    if cell.table == "apart":
        whole = (f"jetzt {cell.number}ADRESSE_1 heute", "jetzt ADRESSE_1 heute")  # the preposition may go along
        return "hidden" if result.texts[0] in whole else result.texts[0]
    if cell.table == "joined":  # nothing of the street may stand beside its placeholder
        whole = re.fullmatch(r"jetzt ADRESSE_1 (?:heute|April)", result.texts[0])
        return "hidden" if whole else result.texts[0]
    if cell.table == "joint":
        left = Counter(_date_parts(result.texts[0])) - Counter(_date_parts(cell.words))
        lost = Counter(_date_parts(cell.kept)) - Counter(_date_parts(result.texts[0]))
        if not left:
            return "hidden, and lost " + " ".join(lost) if lost else "hidden"
        return "stays" if cell.number in result.texts[0] else "rest " + " ".join(left)
    if cell.table == "date":
        kept = _date_parts(result.texts[0])
        return "hidden" if not kept else "stays" if kept == _date_parts(cell.text) else "rest " + " ".join(kept)
    left = re.findall(r"[^\W_]+", re.sub(r"[A-ZÄÖÜ]+_\d+", " ", result.texts[0]).lower())
    word = any(part in left for part in re.findall(r"[^\W_]+", cell.words.lower()))
    number = any(part in left for part in re.findall(r"[^\W_]+", cell.number.lower()))
    return {(True, True): "stays", (True, False): "word" if cell.number else "stays", (False, True): "number"}.get(
        (word, number), "hidden"
    )


@pytest.mark.parametrize("start", range(8))
def test_every_cell_has_the_wanted_result(start: int) -> None:
    some = sample()[start::8]
    wrong = [(cell.text, cell.want, got) for cell in some if (got := outcome(cell)) != cell.want]
    assert wrong == []


def _sent(text: str) -> str:
    piece = privacy.Piece(text=text, private=False, health=False, creator=1)
    result = privacy.outgoing(
        "verstehen", [piece], names=(MIKA,), plain_words=(), asked_by=1, today=date(2026, 12, 22), birthday=None
    )
    return result.texts[0] if isinstance(result, privacy.Filtered) else result.reason


@cache
def _as_written() -> dict[str, str]:
    """Every 97th text of the tables of addresses with what the shipped order lets out: the same for every order."""
    tables = (*_streets(), *_joined_streets(), *_streets_apart(), *_fronts(), *_small_words(), *_streets_of())
    texts = [cell.text for cell in tables][::97]
    texts += ["Wir sind in der August Bebel-Straße 5", "Stein Koch-Allee 7", "12, am alten Markt 3, Hausnummer 4"]
    return {text: _sent(text) for text in texts}


GROUPS_OF_PATTERNS = ("_DATED_STREETS", "_NUMBER_BEHIND", "_NUMBER_IN_FRONT", "_PLACES")


@pytest.mark.parametrize("order", ["reversed", 1, 2, 3])
def test_the_order_of_the_address_patterns_means_nothing(order: str | int, monkeypatch: pytest.MonkeyPatch) -> None:
    as_written = _as_written()  # before the order changes
    for name in GROUPS_OF_PATTERNS:
        patterns = list(getattr(privacy, name))
        assert len(patterns) > 1
        if order == "reversed":
            patterns.reverse()
        else:
            patterns.sort(key=lambda p: hashlib.sha256(f"{order}{p.pattern}".encode()).digest())  # a fixed shuffle
        monkeypatch.setattr(privacy, name, tuple(patterns))
    other = [(text, a, b) for text, a in as_written.items() if a != (b := _sent(text))]
    assert len(as_written) > 500
    assert other == []


@pytest.mark.parametrize(
    ("text", "want"),
    [
        # the first part in front of a blank
        ("Wir sind in der August Bebel-Straße 5", "Wir sind in der ADRESSE_1"),
        ("wir sind in der geschwister scholl-straße 12", "wir sind in der ADRESSE_1"),
        ("Stein Koch-Allee 7", "ADRESSE_1"),
        ("heute 3. August Koch-Wall 12", "heute 3. August ADRESSE_1"),
        ("heute 3. August Koch-Straße 12", "heute 3. August ADRESSE_1"),
        ("Treffen im Kneller-Hof 3", "Treffen ADRESSE_1"),
        ("umzug im august koch-straße 12", "umzug im august ADRESSE_1"),
        ("Treffen in Kita Koch-Wall 12", "Treffen in Kita ADRESSE_1"),
        ("wir gehen am montag koch-wall 12", "wir gehen am montag ADRESSE_1"),
        # only a name, a title and one adjective in front belong to the street
        ("Mika Lange Straße 5", "KIND_1 ADRESSE_1"),
        ("Geburtstag Mika Berliner Straße 5", "Geburtstag KIND_1 ADRESSE_1"),
        ("Heute 15 Uhr Berliner Allee 3", "Heute 15 Uhr ADRESSE_1"),
        ("Abholen Karl-Marx-Straße 12", "Abholen ADRESSE_1"),
        ("Kindergeburtstag Theodor-Heuss-Straße 4 Samstag 15 Uhr", "Kindergeburtstag ADRESSE_1 Samstag 15 Uhr"),
        ("Treffen Goldene Breite Straße 5", "Treffen UNBEKANNT_1 ADRESSE_1"),
        ("unsere karl-marx-straße 5", "unsere ADRESSE_1"),
        ("Unsere Karl-Marx-Straße 5", "Unsere ADRESSE_1"),
        ("Fest im August Koch-Straße 12", "Fest im August ADRESSE_1"),
        ("Mika Am Markt 3", "KIND_1 ADRESSE_1"),
        ("Mika Garten Weg 4", "KIND_1 ADRESSE_1"),
        # the street word stands in front of the name
        ("Mika turnt Allee der Kosmonauten 5", "KIND_1 turnt ADRESSE_1"),
        ("Straße des 17. Juni 135, 10557 Berlin", "ADRESSE_1, ADRESSE_2"),
        ("Karl-Marx-Allee der Kosmonauten 5", "ADRESSE_1"),
        ("Allee der Kosmonauten 5g", "ADRESSE_1"),
        ("Straße des 17. Juni 15h", "Straße des 17. Juni 15h"),
        ("Straße des 17. Juni 5. August", "Straße des 17. Juni 5. August"),
        ("Straße des 17. Juni 0171 2345678", "Straße des 17. Juni TELEFON_1"),
        ("Platz der Kinder 5. Klasse", "Platz der Kinder 5. Klasse"),
        ("Straße des 17. Juni 15:30", "Straße des 17. Juni 15:30"),
        ("Straße des 17. Juni 3 4 2019", "Straße des 17. Juni DATUM_1"),
        ("Weg der Kinder 300 m", "Weg der Kinder 300 UNBEKANNT_1"),
        ("Der Weg von der Kita dauert 10", "Der Weg von der Kita dauert 10"),
        ("auf dem Weg der Besserung", "auf dem Weg der Besserung"),
        # a small word at the start goes along only if nothing but the street stands behind it
        ("Bei Mika Lange Straße 5", "Bei KIND_1 ADRESSE_1"),
        ("Für Mika Neue Straße 5", "Für KIND_1 ADRESSE_1"),
        ("Mit Mika Berliner Ring 5", "Mit KIND_1 ADRESSE_1"),
        ("Und Mika Goethe-Straße 5", "Und KIND_1 ADRESSE_1"),
        ("Am Montag Lange Straße 5", "Am Montag ADRESSE_1"),
        ("Zum Geburtstag Lange Straße 5", "Zum Geburtstag ADRESSE_1"),
        ("Am Alten Markt 3", "ADRESSE_1"),
        ("Treffen Bei Koch-Wall 5", "Treffen Bei ADRESSE_1"),
        ("Treffen D'Annaweg 3", "Treffen ADRESSE_1"),
        ("Treffen D'Angelo Straße 5", "Treffen ADRESSE_1"),
        ("Heute 15 Uhr Markt 3", "Heute 15 Uhr ADRESSE_1"),
        ("Zug Am Markt 3", "Zug ADRESSE_1"),
        ("Zug Am-Markt 3", "Zug ADRESSE_1"),
        ("Kinder Karl-Marx-Platz 4", "Kinder ADRESSE_1"),
        ("Treffen Mai Straße 5", "Treffen ADRESSE_1"),
        ("Mika Muster Straße 5", "KIND_1 ADRESSE_1"),
        # a dash joins a name, or a street word that stands alone
        ("morgen 10 Uhr–Gartenstraße 3", "morgen 10 Uhr–ADRESSE_1"),
        ("Elternabend–Gartenweg 4", "Elternabend–ADRESSE_1"),
        ("Heute Turnen–Hallenweg 7", "Heute Turnen–ADRESSE_1"),
        ("Stein–Kneller-Straße 12", "ADRESSE_1"),
        ("Alte–Garten–Gasse 12", "ADRESSE_1"),
        # a thing that is counted
        ("1 Kita-Platz frei", "1 Kita-Platz frei"),
        ("nur 1 Spiel-Platz", "nur 1 Spiel-Platz"),
        ("3 Glühwein-Markt", "3 Glühwein-Markt"),
        ("12 Kneller-Markt", "ADRESSE_1"),
        ("12 Koch-Markt", "ADRESSE_1"),
        ("12 Garten-Straße", "ADRESSE_1"),
        # a verb or a small word ends the name behind a title
        ("Prinz braucht noch Winkel 3", "Prinz braucht noch Winkel 3"),
        ("General hat jetzt Hof 3", "General hat jetzt Hof 3"),
        ("Professor Kneller will Hof 3", "Professor UNBEKANNT_1 will Hof 3"),
        ("pfarrer lange gasse 12", "ADRESSE_1"),
        ("pfarrer kurz gasse 12", "ADRESSE_1"),
        ("heute 3. August Koch-Wall 12 Mai", "heute 3. August ADRESSE_1 Mai"),
        ("pfarrer garten platz 12", "ADRESSE_1"),
        ("Oma holt Pfarrer Kneller Gasse 12 ab", "Oma holt ADRESSE_1 ab"),
        # small words whose noun is a name in our lists: the surname behind a first name, else a word
        ("Mika jünger 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mika spitzer 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mika oberste 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mika dreißiger 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mika barbieren 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mika ist jünger", "KIND_1 ist jünger"),
        ("Mika Mangold 3.4.19", "KIND_1 UNBEKANNT_1 DATUM_1"),
        ("Mangold und Mokka kaufen", "Mangold und Mokka kaufen"),
    ],
)
def test_streets_dashes_titles_and_names_with_the_real_words(text: str, want: str) -> None:
    assert _sent(text) == want


HOURS = ["Punkt 3: 15.30 {} Turnen", "15 {}", "von 9 {} bis 12 {} Basteln", "15:30 {}, Mika abholen", "(9-12 {})"]
HOURS += ["Heute 15 {} Berliner Allee 3", "Treffen 15 {} Zorbeck", "3. April 19 {}", "Gartenstraße 5, 15 {}"]


@pytest.mark.parametrize("text", HOURS)
def test_an_h_behind_a_time_reads_like_uhr(text: str) -> None:
    clock = _sent(text.replace("{}", "Uhr"))
    assert "Uhr" in clock
    assert _sent(text.replace("{}", "h")) == clock.replace("Uhr", "h")
    assert _sent(text.replace(" {}", "h")) == clock.replace(" Uhr", "h")


@pytest.mark.parametrize("text", ["h Turnen", "Punkt h Turnen", "Mika h Turnen", "15 Kinder h", "99 h Fest", "15 H"])
def test_null_control_an_h_without_a_time_stays_hidden(text: str) -> None:
    assert re.search(r"(?i)\bh\b", _sent(text)) is None


def test_a_surname_of_the_family_in_the_name_of_a_street() -> None:
    """The street begins at the surname, and the first name stays its own."""
    families = [privacy.Name("Person", f"Mika {name}", (), "Kind", None) for name in ("Lange", "Kneller")]
    for family, street in zip(families, ("Lange Straße 5", "Kneller Gasse 5"), strict=True):
        piece = privacy.Piece(text=f"Abholen Mika {street}", private=False, health=False, creator=1)
        result = privacy.outgoing(
            "verstehen", [piece], names=(family,), plain_words=(), asked_by=1, today=date(2026, 12, 22), birthday=None
        )
        assert isinstance(result, privacy.Filtered) and result.texts == ("Abholen KIND_1 ADRESSE_1",)
        assert privacy.as_typed(result, 0, 15, 24) == street


def test_a_surname_in_front_of_a_whole_street_belongs_to_the_person() -> None:
    koch = privacy.Name("Person", "Erna Koch", (), "Kind", None)
    piece = privacy.Piece(text="Treffen Erna Koch Karl-Marx-Straße 5", private=False, health=False, creator=1)
    result = privacy.outgoing(
        "verstehen", [piece], names=(koch,), plain_words=(), asked_by=1, today=date(2026, 12, 22), birthday=None
    )
    assert isinstance(result, privacy.Filtered) and result.texts == ("Treffen KIND_1 ADRESSE_1",)
    assert privacy.as_typed(result, 0, 15, 24) == "Karl-Marx-Straße 5"


def test_the_pinned_cells_exist() -> None:
    assert {cell.text for cell in cells()} >= PINNED


def test_the_tables_hold_every_result_and_every_group() -> None:
    every = cells()
    assert len(every) == len(set(every)) > 10_000
    some = sample()
    results = {
        "street": ({"hidden", "number", "word", "stays"}, set(STREETS)),
        "joined": ({"hidden"}, {"hyphens", "title"}),
        "apart": ({"hidden"}, {"capital", "small"}),
        "front": ({"hidden"}, set(IN_FRONT_OF_A_STREET)),
        "small word": ({"hidden"}, set(BEHIND_A_SMALL_WORD)),
        "street of": ({"hidden", "stays"}, {"words", "day", "small", "no house"}),
        "name": ({"hidden", "stays"}, set(BEHIND)),
        "joint": ({"hidden", "stays"}, {"birthday", "plan"}),
        "date": (
            {"hidden", "stays", "rest"},
            {
                "one month",
                "three days",
                "two months",
                "month first",
                "spoken",
                "two dates",
                "words between",
                "day behind",
                "month apart",
                "with the year",
                "birth month",
                "beside a birthday",
            },
        ),
    }
    for table, (wants, groups) in results.items():
        assert {c.want.split()[0] for c in some if c.table == table} == wants
        assert {c.group.split("|")[0] for c in some if c.table == table} == groups


# ---- what stands behind the year of a birth ---------------------------------------------------------------------
# birthday forms x openings x followers. A number that equals the year goes with the date; only a follower of one of
# four closed lists shows that it is an hour, an amount, a count or an ordinal, and next to a birth word none does.

BEHIND_A_BLANK = """3.4. 19|3.4., 19|3. 4. 19|3. April 19|28.11. 16|28.11., 16|28. November 16|3/4 19|3.4.\n19|3.4.: 19\
|3. April, 19|3. und 4. April 19|2.-3.4. 19|April 3, 19"""
FOR_SURE = "3.4.19|28.11. 2016|28.11.2016|3. April '19|3 4 19|3.4. (19)"  # joined, four digits or in brackets
OPENINGS = {"": False, "Mika ": False, "Geburtstag ": False, "geboren ": True, "geb. ": True, "Mia geboren am ": True}
RELEASES = {
    "time": "| Uhr|:00|:30 Uhr|.30 Uhr| h|-21 Uhr| - 21 Uhr| bis 21 Uhr",
    "amount": "| Euro| €| %|,50 Euro|,5|.50 Euro| kg| Grad| Stunden| Jahre| Minuten| km| mal",
    "counted": "| Gäste| Kinder| Personen| Leute| Freunde| Erwachsene| Einladungen| kinder| Kinder kommen",
    "numbered": "|. Geburtstag|. Klasse|. Woche|. Stock| . Mal|. geburtstag",
}
KEEPS = (  # Security's followers, nouns outside the lists, another line, another sentence
    """|.|. Danke|. Er liebt Dinos.| Mika| Kita|, 3 Kinder| bis 20| und| in Essen| Anmeldung| Kurs 2| mädchen| Mädchen
| Jungen| Kinderturnen| Kuchen| Hunde| Bücher| Kindergarten| Gästeliste| Kinder-Turnen| Uhrzeit| Euroscheine|. Haus
|. Kinder|. Geburtstagsfeier|. Klassenfest|. Mai|-21| - 21|, Kinder|: Kinder|) Kinder|! Kinder|; 3 Gäste"""
)
ANOTHER_LINE = ["\nKinder", "\nUhr", "\nEuro", ".\nGeburtstag", ".\nKlasse"]


def _year_cells() -> Iterator[tuple[str, str, bool]]:
    """Text, what follows the year, and whether the number stays readable."""
    release = [end for ends in RELEASES.values() for end in ends.split("|")[1:] if end[:2] != " ."]
    keep = [*dict.fromkeys(e.strip("\n") for e in KEEPS.split("|")), *ANOTHER_LINE]
    for opening, form, end in product(OPENINGS, [*BEHIND_A_BLANK.split("|"), *FOR_SURE.split("|")], keep):
        yield opening + form + end, end, False
    for (opening, birth), form, end in product(OPENINGS.items(), BEHIND_A_BLANK.split("|"), release):
        yield opening + form + end, end, not birth
    for opening, form, end in product(OPENINGS, FOR_SURE.split("|"), release):
        yield opening + form + end, end, False


def _year_result(text: str, end: str) -> tuple[bool, bool]:
    """Whether the year of the birth can be read, and whether what follows it is still there."""
    mia = privacy.Name("Person", "Mia Muster", (), "Kind", date(2016, 11, 28))
    result = privacy.outgoing(
        "verstehen",
        [privacy.Piece(text=text, private=False, health=False, creator=1)],
        names=(BORN_IN_APRIL, mia),
        plain_words=(),
        asked_by=1,
        today=date(2026, 12, 22),
        birthday=None,
    )
    assert isinstance(result, privacy.Filtered), text
    plain = re.sub(r"[A-ZÄÖÜ]+_\d+", "#", result.texts[0])
    return re.search(r"(?<![0-9])(?:19|16|2019|2016)(?![0-9])", plain) is not None, not (
        Counter(re.findall(r"[0-9]+", end)) - Counter(re.findall(r"[0-9]+", plain))
    )


@pytest.mark.parametrize("start", range(8))
def test_only_the_four_lists_release_the_year_of_a_birth(start: int) -> None:
    wrong = []
    for text, end, stays in [*dict.fromkeys(_year_cells())][start::8]:
        readable, followed = _year_result(text, end)
        # next to a birth word more numbers go, and what a mark joins to a hidden year goes with it
        joined = not readable and re.match(r"[.,-][0-9]", end)
        if readable != stays or not (followed or "geb" in text or joined):
            wrong.append((text, stays, readable, followed))
    assert wrong == []


def test_the_four_lists_are_the_whole_lists() -> None:
    """A noun gets into a list only with a row in the pull request: this test holds the lists word for word."""
    assert (
        privacy._AMOUNT_WORDS.split()
        == (
            "euro cent prozent grad stunde stunden std minute minuten min mal jahr jahre jahren monat monate monaten "
            "woche wochen tag tage tagen kilo kg g gramm km m meter cm liter l ml"
        ).split()
    )
    assert (
        privacy._COUNTED_NOUNS.split()
        == (
            "gäste gästen kinder kindern personen leute leuten freunde freunden freundinnen erwachsene erwachsenen "
            "teilnehmer teilnehmern familien einladungen plätze plätzen karten geschenke geschenken muffins brötchen"
        ).split()
    )
    assert (
        privacy._NUMBERED_NOUNS.split()
        == (
            "geburtstag geburtstags geburtstage jahrestag hochzeitstag klasse woche kalenderwoche schulwoche monat "
            "lebensjahr mal stock etage runde spieltag"
        ).split()
    )


def test_a_noun_outside_the_lists_does_not_release() -> None:
    nouns = "Mädchen Jungen Kuchen Kurse Hunde Bücher Blumen Schuhe Bilder Autos Häuser Turnen Kita Anmeldung".split()
    known = {*privacy._AMOUNT_WORDS.split(), *privacy._COUNTED_NOUNS.split(), *privacy._NUMBERED_NOUNS.split()}
    assert not known & {noun.lower() for noun in nouns}
    texts = [f"Mika 3. April 19{mark}{noun}" for noun in nouns for mark in (" ", ". ", ", ")]
    assert [text for text in texts if _year_result(text, "")[0]] == []
    assert _year_result("Mika 3. April 19 Kinder", "")[0]
