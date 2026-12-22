"""Two tables of forms with the result each one must have, written from the rules and not from the code.

Every wrong answer in these two rows of the filter came from a change that was measured in one direction only. So a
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


def cells() -> list[Cell]:
    return [*_streets(), *_names()]


MIKA = privacy.Name("Person", "Mika Muster", (), "Kind", None)


def outcome(cell: Cell) -> str:
    """What the filter does with a cell: as in `Cell.want`, or why the text is not sent."""
    piece = privacy.Piece(text=cell.text, private=False, health=False, creator=1)
    result = privacy.outgoing(
        "verstehen", [piece], names=(MIKA,), plain_words=(), asked_by=1, today=date(2026, 12, 22), birthday=None
    )
    if not isinstance(result, privacy.Filtered):
        return result.reason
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
    for table, wants in (("street", {"hidden", "number", "word", "stays"}), ("name", {"hidden", "stays"})):
        assert {c.want for c in some if c.table == table} == wants
        assert {c.group.split("|")[0] for c in some if c.table == table} == set(
            STREETS if table == "street" else BEHIND
        )
