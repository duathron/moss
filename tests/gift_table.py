"""The table of F22: sentence x what Claude says x how many parents are listed, with the result written by hand.

    uv run python tests/gift_table.py     # counts by rule, and every row that differs

A result has five letters, one for each thing Claude may say: a parent, both, somebody else, unclear, no present.
P = private, S = both parents may read it. The letters come from the rules of the owner's coordinator (2026-12-23), not
from the code. Claude says a parent, both or unclear: always P, so only the third and the fifth letter differ:

    FREE   no word for a present in the part: Claude alone decides
    WORD   a word for a present and no parent named: shared only if Claude says "somebody else"
    NAMED  a word for a present and a parent, or an unknown word while a parent is missing on the list: always private

Rows marked "wrong" in a comment are sentences of the gate reports for which one of these answers would be a lie.
"""

import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from thinking_world import ERIKA, JONAS, NAMES

from moss import thinking
from moss.privacy import Name

FREE, WORD, NAMED = "PPSPS", "PPSPP", "PPPPP"
CLAIMS = (JONAS.name, "beide", "jemand anderes", "unklar", "kein Geschenk")
ONE = tuple(n for n in NAMES if n is not ERIKA)
NONE = tuple(n for n in NAMES if n.rolle != "elternteil")
LISTS = {"both": NAMES, "one": ONE, "none": NONE}

Row = tuple[str, str, str, str]  # sentence, result with both parents listed, with Jonas alone, with none

# rule 1: no word for a present; Claude's word alone
R1: list[Row] = [
    ("Baum kaufen", FREE, FREE, FREE),
    ("Mit Erika den Baum aussuchen", FREE, FREE, FREE),
    ("Torte mit dem Namen abholen", FREE, FREE, FREE),
    ("Torte mit Erikas Namen abholen", FREE, FREE, FREE),
    ("Torte mit dem Namen von Erika Muster abholen", FREE, FREE, FREE),
    ("Erika Muster ablenken, damit sie nichts merkt", FREE, FREE, FREE),
    ("Kette beim Juwelier abholen", FREE, FREE, FREE),
    ("Konzertkarten abholen", FREE, FREE, FREE),
    ("Restaurant buchen", FREE, FREE, FREE),
    ("Tisch bestellen", FREE, FREE, FREE),
    ("Ohrringe für Erika kaufen", FREE, FREE, FREE),
    ("Halskette für Anna", FREE, FREE, FREE),
    ("Heimlich Karten für Erika besorgen", FREE, FREE, FREE),
    ("Geheim halten: Erika bekommt ein Fahrrad", FREE, FREE, FREE),
    ("Karten für Anna kaufen", FREE, FREE, FREE),
    ("Etwas Schönes besorgen", FREE, FREE, FREE),
    ("Kochkurs für Jonas", FREE, FREE, FREE),
    ("Für Jonas", FREE, FREE, FREE),
    ("Mausi hat auch einen Wunsch", FREE, FREE, FREE),
    ("Hochzeit Sommerfeld", FREE, FREE, FREE),
    ("Abend zu zweit", FREE, FREE, FREE),
    # a wish is no present, and neither is a thigh
    ("Was wünscht sich Jonas?", FREE, FREE, FREE),
    ("Oma wünscht sich Ruhe", FREE, FREE, FREE),
    ("Habt ihr Wünsche für das Essen?", FREE, FREE, FREE),
    ("Wunschtermin mit Jonas abstimmen", FREE, FREE, FREE),
    ("Pauls Mama nach dem Wunsch fragen", FREE, FREE, FREE),
    ("Glückwunschkarte schreiben: Erika", FREE, FREE, FREE),
    ("Glückwunschkarte für Erika schreiben", FREE, FREE, FREE),
    ("Verband am Oberschenkel, Erika hilft", FREE, FREE, FREE),
    ("Verband am Unterschenkel, Erika hilft", FREE, FREE, FREE),
    ("Verband an den Schenkeln, Erika hilft", FREE, FREE, FREE),
    ("Ergebnis mit Jonas präsentieren", FREE, FREE, FREE),
    ("Schenkel vom Huhn für Erika kaufen", FREE, FREE, FREE),
    ("Präsentation mit Jonas vorbereiten", FREE, FREE, FREE),
    ("", FREE, FREE, FREE),
]

# rule 2: a word for a present and no parent named; "somebody else" is Claude's word for it
R2: list[Row] = [
    ("Geschenke besorgen", WORD, WORD, WORD),
    ("Geschenke einpacken", WORD, WORD, WORD),
    ("Geschenkpapier kaufen", WORD, WORD, WORD),
    ("Geschenke rechtzeitig bestellen", WORD, WORD, WORD),
    ("Vorschlag: Geschenke bis Anfang Dezember bestellen", WORD, WORD, WORD),
    ("Wer besorgt welche Geschenke?", WORD, WORD, WORD),
    ("Welche Geschenke wünscht sich Mika?", WORD, WORD, WORD),
    ("Was schenkt ihr Oma Erna?", WORD, WORD, WORD),
    ("Was schenkt ihr euch?", WORD, WORD, WORD),
    ("Habt ihr schon ein Geschenk?", WORD, WORD, WORD),
    ("Mitbringsel und Geschenk für die Gastgeber", WORD, WORD, WORD),
    ("Geschenk für das Geburtstagskind verstecken", WORD, WORD, WORD),
    ("Mit den anderen Eltern Geld für das Geschenk sammeln", WORD, WORD, WORD),
    ("Geschenk für Mika besorgen", WORD, WORD, WORD),
    ("Geschenke für Mika und Oma Erna besorgen", WORD, WORD, WORD),
    ("Mikas Geschenk einpacken", WORD, WORD, WORD),
    ("Geschenk mit Mika aussuchen", WORD, WORD, WORD),  # wrong at Erika's birthday
    ("Geschenk mit den Kindern aussuchen", WORD, WORD, WORD),
    ("Geschenk mit Oma Erna aussuchen", WORD, WORD, WORD),
    ("Mit Mika ein Geschenk basteln", WORD, WORD, WORD),
    ("Geschenk in der Kita basteln", WORD, WORD, WORD),
    ("Überraschungsabend", WORD, WORD, WORD),
    ("Geschenk in der Partnerstadt kaufen", WORD, WORD, WORD),
    ("Geschenk für deine Liebste besorgen", WORD, WORD, WORD),  # wrong
    ("Überraschungsei für Mika", WORD, WORD, WORD),
    ("Geschenk für dich besorgen", WORD, WORD, WORD),
    ("Geschenk für ihn besorgen", WORD, WORD, WORD),
    ("Geschenk für sie besorgen", WORD, WORD, WORD),
    ("Überraschung zum Geburtstag", WORD, WORD, WORD),
    ("Überraschung vorbereiten", WORD, WORD, WORD),
    ("Saft wird eingeschenkt", WORD, WORD, WORD),
    # a title and a noun prove no parent
    ("Geschenk für Frau Sommerfeld besorgen", WORD, NAMED, NAMED),
    ("Geschenk für Herrn Sommerfeld", WORD, NAMED, NAMED),
    ("Abschiedsgeschenk für Frau Sommerfeld besorgen", WORD, NAMED, NAMED),
    ("Geschenke für die Familie von Jonas besorgen", WORD, WORD, NAMED),
    ("geschenk für mausi", WORD, NAMED, NAMED),  # wrong if it is Erika
    ("geschenk für anna", WORD, NAMED, NAMED),
    ("Geschenk für Sommerfelds kaufen", WORD, NAMED, NAMED),
    ("Geschenk für Paul besorgen", WORD, NAMED, NAMED),
    ("Pauls Eltern nach einem Geschenk fragen", WORD, NAMED, NAMED),
    ("Überraschung für Frau Mausi", WORD, NAMED, NAMED),  # wrong if it is Erika
    ("geschenk für mika und mausi", WORD, NAMED, NAMED),  # wrong if it is Erika
    ("geschenk für mika und meine süße", WORD, WORD, WORD),  # wrong
    ("geschenk für mika und den göttergatten", WORD, WORD, WORD),  # wrong
    ("Geschenk für die Familie von Jonas", WORD, WORD, NAMED),
    ("Geschenk für die Eltern von Jonas", WORD, WORD, NAMED),
    ("Geschenk für Anna", WORD, NAMED, NAMED),
    ("geschenk für mika und anna", WORD, NAMED, NAMED),
    ("Geschenk für Mika, Anna bekommt auch ein Geschenk", WORD, NAMED, NAMED),
    ("Annas Geschenk für Mika einpacken", WORD, NAMED, NAMED),
    ("Etwas Schönes besorgen. Geschenk für Mika Muster und Anna", WORD, NAMED, NAMED),
    # words the word list of moss does not know may be the missing parent too
    ("Reisegutschein einlösen", WORD, WORD, WORD),
    ("Geschenk und Konzertkarten besorgen", WORD, NAMED, NAMED),
    ("Vorschlag: Kleine Geschenke zum Mitgeben für die Kinder", WORD, NAMED, NAMED),
]

# rule 3: a word for a present and a parent in the same part: private, whatever Claude says
R3: list[Row] = [
    ("Geschenk für Jonas besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für Jonas Muster besorgen", NAMED, NAMED, NAMED),
    ("Geschenke für Mika und Jonas kaufen", NAMED, NAMED, NAMED),
    ("Erikas Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Erika’s Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Überraschungsparty für Erika Muster vorbereiten", NAMED, NAMED, NAMED),
    ("Überraschung für Erika planen, sie darf nichts wissen", NAMED, NAMED, NAMED),
    ("Geschenk für Papa besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für Mama besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für Mikas Mama", NAMED, NAMED, NAMED),
    ("Geschenk für Mikas Papa", NAMED, NAMED, NAMED),
    ("Geschenk für die Mutter von Jonas", NAMED, NAMED, NAMED),
    ("Geschenk für Frau Muster", NAMED, NAMED, NAMED),
    ("Geschenk für meine Frau", NAMED, NAMED, NAMED),
    ("Geschenk für deine Frau", NAMED, NAMED, NAMED),
    ("Geschenk für eure Frau", NAMED, NAMED, NAMED),
    ("Geschenk für deine liebe Frau", NAMED, NAMED, NAMED),
    ("Geschenk für deinen Mann", NAMED, NAMED, NAMED),
    ("Geschenk für seinen Mann", NAMED, NAMED, NAMED),
    ("Geschenk für die Ehefrau besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für den Ehemann besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für deinen Partner", NAMED, NAMED, NAMED),
    ("Geschenk für euch beide", NAMED, NAMED, NAMED),
    ("Geschenk für beide Eltern", NAMED, NAMED, NAMED),
    ("Geschenke füreinander besorgen", NAMED, NAMED, NAMED),
    ("Papageschenk mit Mika basteln", NAMED, NAMED, NAMED),
    ("Geschenk für deine Frau Kette abholen", NAMED, NAMED, NAMED),
    ("Überraschung für deine Frau Wellness buchen", NAMED, NAMED, NAMED),
    ("Überraschung für deine Frau einpacken", NAMED, NAMED, NAMED),
    ("Präsent für Erika", NAMED, NAMED, NAMED),
    ("Gutschein für Erika", NAMED, NAMED, NAMED),
    ("Mein Mann bekommt ein Geschenk", NAMED, NAMED, NAMED),
    ("Euer Mann bekommt ein Geschenk", NAMED, NAMED, NAMED),
    ("Geschenk für unsere Frau", NAMED, NAMED, NAMED),
    ("Geschenk für ihren Mann", NAMED, NAMED, NAMED),
    ("Geschenk für meinen lieben Mann", NAMED, NAMED, NAMED),
    ("Geschenk von deiner lieben Frau", NAMED, NAMED, NAMED),
    ("Geschenk für die Partnerin", NAMED, NAMED, NAMED),
    ("Geschenk für Mutti", NAMED, NAMED, NAMED),
    ("Geschenk für Mami", NAMED, NAMED, NAMED),
    ("Geschenk für Muttern besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für Vati", NAMED, NAMED, NAMED),
    ("Geschenk für Papi", NAMED, NAMED, NAMED),
    ("Geschenk für den Vater", NAMED, NAMED, NAMED),
    ("Vaters Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Des Ehemanns Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Geschenk für uns beide", NAMED, NAMED, NAMED),
    ("Geschenk von euch beiden", NAMED, NAMED, NAMED),
    ("Schenkt ihr beide Mika etwas?", NAMED, NAMED, NAMED),
    ("Geschenk für beide Elternteile", NAMED, NAMED, NAMED),
    ("Geschenk von beiden Eltern", NAMED, NAMED, NAMED),
    ("Geschenke gegenseitig verstecken", NAMED, NAMED, NAMED),
    ("Mamageschenk mit Mika basteln", NAMED, NAMED, NAMED),
    ("Partnergeschenk besorgen", NAMED, NAMED, NAMED),
    ("Geschenk von Herrn Muster", NAMED, NAMED, NAMED),
    ("Geschenk von Herr Muster", NAMED, NAMED, NAMED),
    # the thigh and other words that once hid the present
    ("Geschenkeliste für Erika schreiben", NAMED, NAMED, NAMED),
    ("Im Geschenkeladen etwas für Erika abholen", NAMED, NAMED, NAMED),
    ("Geschenkelager für Mama räumen", NAMED, NAMED, NAMED),
    ("Etwas Überraschendes für Erika planen", NAMED, NAMED, NAMED),
    ("Glückwunschgeschenk für Erika", NAMED, NAMED, NAMED),
    ("Nachgeschenk für Erika", NAMED, NAMED, NAMED),
    ("Gesche\u0332nk für Erika besorgen", NAMED, NAMED, NAMED),
    ("Pauls Mama nach dem Geschenkwunsch fragen", NAMED, NAMED, NAMED),
    # the first round of the gates
    ("Für Oma Erna eine Karte kaufen und Erika ein Geschenk besorgen", NAMED, NAMED, NAMED),
    ("Für die Kinder ist alles da, nun Erikas Geschenk besorgen", NAMED, NAMED, NAMED),
    ("Für die Kita Kuchen backen und Jonas mit Konzertkarten überraschen", NAMED, NAMED, NAMED),
    ("Für Mika ist alles da, das Geschenk von Erika fehlt noch: Jonas besorgen", NAMED, NAMED, NAMED),
    ("Erikas Geschenk für Mikas Feier und Jonas sein Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Für Mika ist alles besorgt, das Geschenk für den Tag von Erika noch nicht.", NAMED, NAMED, NAMED),
    ("Geschenk für Mika besorgen, Erika bekommt auch eins", NAMED, NAMED, NAMED),
    ("Geschenke für Mika, dann Erika", NAMED, NAMED, NAMED),
    ("Geschenk für Mika kaufen, Gutschein Erika", NAMED, NAMED, NAMED),
    ("Geschenk für Oma Erna und natürlich auch noch Erika", NAMED, NAMED, NAMED),
    ("Etwas Schönes besorgen. Geschenk für Mika Muster und Mama", NAMED, NAMED, NAMED),
    ("Geschenk für Mika besorgen, nichts der Mama verraten", NAMED, NAMED, NAMED),
    ("Mika bastelt Jonas ein Geschenk", NAMED, NAMED, NAMED),
    # a parent takes part, and nobody else stands behind "für"
    ("Erika packt ihr Geschenk aus", NAMED, NAMED, NAMED),
    ("Erika sucht sich ein Geschenk aus", NAMED, NAMED, NAMED),
    ("Jonas holt sein Geschenk ab", NAMED, NAMED, NAMED),
    ("Jonas holt das Geschenk ab", NAMED, NAMED, NAMED),
    ("Geschenk mit Jonas kaufen", NAMED, NAMED, NAMED),
    ("Wer kauft das Geschenk, Erika oder Jonas?", NAMED, NAMED, NAMED),
    ("Wer besorgt das Geschenk, Erika oder Jonas?", NAMED, NAMED, NAMED),
    ("Überraschungsei für Mika, Papa kauft", NAMED, NAMED, NAMED),
    ("Jonas besorgt das Geschenk für Anna", NAMED, NAMED, NAMED),
    ("Jonas besorgt das Geschenk für Erika", NAMED, NAMED, NAMED),
]

# the exception of rule 3: Claude says "somebody else", and somebody else on the list stands right behind "für"
R4: list[Row] = [
    ("Jonas besorgt das Geschenk für Mika", WORD, WORD, NAMED),
    ("Jonas besorgt das Geschenk für Mika Muster", WORD, WORD, NAMED),
    ("Erika holt das Geschenk für Oma Erna ab", WORD, NAMED, NAMED),
    ("Mama bastelt ein Geschenk für Mika", WORD, WORD, WORD),
    ("Jonas besorgt das Geschenk bitte heute für Mika", WORD, WORD, NAMED),
    # not right behind it, or a parent comes after it
    ("Jonas besorgt das Geschenk für den Freund von Mika", NAMED, NAMED, NAMED),
    ("Für Mika backen, Jonas besorgt ein Geschenk", NAMED, NAMED, NAMED),
    ("Jonas besorgt das Geschenk für die Kinder", NAMED, NAMED, NAMED),
    ("Geschenk für Mika mit Jonas aussuchen", NAMED, NAMED, NAMED),
    ("Jonas besorgt Geschenke für Mika und Mama", NAMED, NAMED, NAMED),
]

RULES = {"1 Claude alone": R1, "2 word, no parent": R2, "3 word and parent": R3, "4 the exception": R4}

# more names on the list; both parents stand there too. Words for a parent count before every listed name
KOCH = Name("person", "Frau Koch", (), "andere", None)
MANN = Name("person", "Thomas Mann", (), "andere", None)
MOTHER = Name("person", "Erikas Mutter", (), "verwandte", None)
SWEET = Name("person", "Opa Schatz", (), "verwandte", None)
HOLLE = Name("einrichtung", "Kita Frau Holle", (), "", None)
MUM = Name("person", "Mama von Jonas", (), "verwandte", None)
GRAN = Name("person", "Oma Hilde", ("Mama",), "verwandte", None)
OUR_MUM = Name("person", "Erika Muster", ("Unsere Mama",), "elternteil", None)
GRANDPA = Name("person", "Opa Jonas", (), "verwandte", None)
BLUM = Name("person", "Herr Blum", (), "andere", None)
BLUMS = Name("person", "Familie Blum", (), "andere", None)
LENA = Name("person", "Anna-Lena", (), "verwandte", None)
NAMELESS = Name("person", "Tante Rosa", ("",), "verwandte", None)
CHILD = Name("person", "Jonas Beispiel", (), "kind", None)
WITH: list[tuple[str, tuple[Name, ...], str]] = [
    ("Geschenk für meine Frau", (KOCH,), NAMED),
    ("Überraschung für deine Frau einpacken", (KOCH,), NAMED),
    ("Geschenk für deinen Mann", (MANN,), NAMED),
    ("Geschenk für die Mutter", (MOTHER,), NAMED),
    ("Geschenk für deine Frau", (HOLLE,), NAMED),
    ("Geschenk für Mama", (MUM,), NAMED),
    ("Geschenk für Mama", (GRAN,), NAMED),
    ("Geschenk für Mikas Mama", (OUR_MUM,), NAMED),
    ("Geschenk für Schatz", (SWEET,), WORD),  # wrong: a pet name nobody has listed
    ("Geschenk für Frau Koch", (KOCH,), WORD),
    # the title of one name is no name: this exception is only for people on the list
    ("Jonas kauft ein Geschenk für Frau Sommerfeld", (KOCH,), NAMED),
    ("Jonas kauft ein Geschenk für Herr Sommerfeld", (BLUM,), NAMED),
    ("Jonas kauft ein Geschenk für Familie Sommerfeld", (BLUMS,), NAMED),
    ("Jonas kauft ein Geschenk für Herr Blum", (BLUM,), WORD),
    ("Jonas kauft ein Geschenk für Anna-Lena", (LENA,), WORD),
    ("Jonas kauft ein Geschenk für Tante", (NAMELESS,), WORD),
    ("Geschenk für unsere Nachbarin", (OUR_MUM,), WORD),
    ("Geschenk für Thomas Mann", (MANN,), WORD),
    ("Geschenk für Erikas Mutter", (MOTHER,), WORD),
    ("Jonas kauft ein Geschenk für Erikas Mutter", (MOTHER,), WORD),
    ("Geschenk für Jonas", (GRANDPA,), NAMED),
    ("Geschenk für Opa Jonas", (GRANDPA,), WORD),
    ("Geschenk für Jonas", (CHILD,), NAMED),
    ("Geschenk für Jonas Beispiel", (CHILD,), WORD),
    ("Geschenk für Jonas Muster", (CHILD,), NAMED),
]


@dataclass(frozen=True)
class Case:
    rule: str
    text: str
    listed: str
    names: tuple[Name, ...]
    claim: str
    want: str


def cases() -> Iterator[Case]:
    for rule, rows in RULES.items():
        for text, *results in rows:
            for (listed, names), result in zip(LISTS.items(), results, strict=True):
                for claim, want in zip(CLAIMS, result, strict=True):
                    yield Case(rule, text, listed, names, claim, want)
    for text, more, result in WITH:
        base = tuple(n for n in NAMES if n.name not in {m.name for m in more})
        for claim, want in zip(CLAIMS, result, strict=True):
            yield Case("5 words before names", text, "more", (*base, *more), claim, want)


def got(case: Case) -> str:
    return "S" if thinking.gift_for([case.text], case.names, case.claim) is None else "P"


if __name__ == "__main__":
    count = Counter((c.rule, c.want, got(c)) for c in cases())
    for rule in sorted({r for r, _, _ in count}):
        told, kept = count[rule, "P", "S"], count[rule, "S", "P"]
        print(f"{rule}: private {count[rule, 'P', 'P']}, shared {count[rule, 'S', 'S']}, told {told}, hidden {kept}")
    bad = [c for c in cases() if got(c) != c.want]
    print(*(f"{c.want} expected: {c.listed} | {c.claim} | {c.text}" for c in bad), sep="\n")
    sys.exit(bool(bad))
