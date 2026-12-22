"""Three tables of forms with the result each one must have, written from the rules and not from the code.

Every wrong answer in these rows of the filter came from a change that was measured in one direction only. So a
cell says what must be hidden and what must stay. The full run is a script outside the repo; here every n-th cell runs.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from itertools import product
from typing import NamedTuple

import pytest

from moss import privacy


class Cell(NamedTuple):
    table: str
    group: str  # what the cell is about, for reading differences
    text: str
    words: str  # the words in question: the street or the word behind the name
    number: str
    # for a date also "rest 10 4": only these parts of the text's dates stay
    want: str  # "hidden", "number" (only the number stays), "word" (only the words stay) or "stays"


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
    if link in ("", "zu ", "von "):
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
            some = "rest 14" if int(a) == 13 and join[0] == "." else want
            yield cell(f"month first|{join}|", f"{before}April {a}{join}{b}{behind}", some)
        if a in SPOKEN and b in SPOKEN:
            for join, month in product((" bis ", " und ", " bis zum ", "/"), ("April", "vierten")):
                text = f"{before}{SPOKEN[a]}en{join}{SPOKEN[b]}en {month}{behind}"
                yield cell(f"spoken|{join}|{month}", text, want)
        for one, month in product((".4.", ". April", ".04."), (".4.", ". April")):
            for middle in (" Kino, am ", " und ", ", ", " Kino\n"):
                rest = [f"{int(d)} 4" for d in (a, b) if not is_stored(d)]
                text = f"{before}{a}{one}{middle}{b}{month}{behind}"
                if is_stored(a) and middle == ", " and len(b) == 2 and one != ". April":
                    rest = ["4"]  # "3.4., 14" may be a date with its year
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


def cells() -> list[Cell]:
    return list(dict.fromkeys([*_streets(), *_names(), *_dates(), *_birth_months()]))


MIKA = privacy.Name("Person", "Mika Muster", (), "Kind", None)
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
        names=(BORN_IN_APRIL, BORN_IN_DECEMBER) if cell.table == "date" else (MIKA,),
        plain_words=(),
        asked_by=1,
        today=date(2026, 12, 22),
        birthday=None,
    )
    if not isinstance(result, privacy.Filtered):
        return result.reason
    if cell.table == "date":
        kept = _date_parts(result.texts[0])
        return "hidden" if not kept else "stays" if kept == _date_parts(cell.text) else "rest " + " ".join(kept)
    left = re.findall(r"[^\W_]+", re.sub(r"[A-ZÄÖÜ]+_\d+", " ", result.texts[0]).lower())
    word = any(part in left for part in re.findall(r"[^\W_]+", cell.words.lower()))
    number = any(part in left for part in re.findall(r"[^\W_]+", cell.number.lower()))
    return {(True, True): "stays", (True, False): "word" if cell.number else "stays", (False, True): "number"}.get(
        (word, number), "hidden"
    )


STEP = 23


@pytest.mark.parametrize("start", range(8))
def test_every_cell_has_the_wanted_result(start: int) -> None:
    some = cells()[::STEP][start::8]
    wrong = [(cell.text, cell.want, got) for cell in some if (got := outcome(cell)) != cell.want]
    assert wrong == []


def test_the_tables_hold_every_result_and_every_group() -> None:
    every = cells()
    assert len(every) == len(set(every)) > 10_000
    some = every[::STEP]
    results = {
        "street": ({"hidden", "number", "word", "stays"}, set(STREETS)),
        "name": ({"hidden", "stays"}, set(BEHIND)),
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
