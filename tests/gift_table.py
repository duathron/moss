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
from itertools import product

from thinking_world import ERIKA, JONAS, NAMES, TODAY

from moss import thinking
from moss.privacy import Name
from moss.thinking import Receivers, Subject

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
    ("Saft wird eingeschenkt", FREE, FREE, FREE),
    ("Getränke ausschenken beim Sommerfest, Erika hilft", FREE, FREE, FREE),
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
    ("Habt ihr schon ein Geschenk?", WORD, WORD, WORD),
    ("Mitbringsel und Geschenk für die Gastgeber", WORD, WORD, WORD),
    ("Geschenk für das Geburtstagskind verstecken", WORD, WORD, WORD),
    ("Mit den anderen Eltern Geld für das Geschenk sammeln", WORD, WORD, WORD),
    ("Andere Eltern nach dem Geschenk fragen", WORD, WORD, WORD),
    ("Elternabend: Geschenk absprechen", WORD, WORD, WORD),
    ("Liebe Eltern, bitte ein Geschenk mitbringen", WORD, WORD, WORD),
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
    ("Welches Geschenk mag Mika am liebsten?", WORD, WORD, WORD),
    ("Geschenk für die Schatzsuche", WORD, WORD, WORD),
    ("Überraschungsei für Mika", WORD, WORD, WORD),
    ("Geschenk für dich besorgen", WORD, WORD, WORD),
    ("Geschenk für ihn besorgen", WORD, WORD, WORD),
    ("Geschenk für beide besorgen", WORD, WORD, WORD),  # wrong
    ("Geschenk für die Frau besorgen", WORD, NAMED, NAMED),  # wrong; what follows "Frau" may be a name
    ("Gastgeschenke für die Kinder packen", WORD, WORD, WORD),
    ("Geschenk für sie besorgen", WORD, WORD, WORD),
    ("Überraschung zum Geburtstag", WORD, WORD, WORD),
    ("Überraschung vorbereiten", WORD, WORD, WORD),
    # a title and a noun prove no parent
    ("Geschenk für Frau Sommerfeld besorgen", WORD, NAMED, NAMED),
    ("Geschenk für Herrn Sommerfeld", WORD, NAMED, NAMED),
    ("Abschiedsgeschenk für Frau Sommerfeld besorgen", WORD, NAMED, NAMED),
    ("Geschenke für die Familie von Jonas besorgen", WORD, WORD, NAMED),
    ("geschenk für mausi", WORD, NAMED, NAMED),  # wrong if it is Erika
    ("geschenk für anna", WORD, NAMED, NAMED),
    ("Geschenk für Sommerfelds kaufen", WORD, NAMED, NAMED),
    ("Geschenk für Paul besorgen", WORD, NAMED, NAMED),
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
    ("Alte Kleidung verschenken, Jonas bringt sie weg", NAMED, NAMED, NAMED),  # hidden without need
    ("Meiner Frau Ohrringe verschenken", NAMED, NAMED, NAMED),
    ("Erika Muster Ohrringe verschenken", NAMED, NAMED, NAMED),
    ("Ohrringe verschenken an Erika", NAMED, NAMED, NAMED),
    ("Ohrringe werden verschenkt, Erika freut sich", NAMED, NAMED, NAMED),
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
    ("Was schenkt ihr euch?", NAMED, NAMED, NAMED),
    ("Geschenk für euch besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für die Eltern basteln", NAMED, NAMED, NAMED),
    ("Überraschung für die Eltern zum Frühstück", NAMED, NAMED, NAMED),
    ("Geschenk für die Eltern von Mika", NAMED, NAMED, NAMED),
    ("Pauls Eltern nach einem Geschenk fragen", NAMED, NAMED, NAMED),
    ("Geschenke für alle Mütter basteln", NAMED, NAMED, NAMED),
    ("Geschenk mit den Müttern basteln", NAMED, NAMED, NAMED),
    ("Geschenke für die Väter basteln", NAMED, NAMED, NAMED),
    ("Geschenk mit den Vätern basteln", NAMED, NAMED, NAMED),
    ("Geschenk zum Hochzeitstag", NAMED, NAMED, NAMED),
    ("Geschenk zum Muttertag basteln", NAMED, NAMED, NAMED),
    ("Geschenk für den Elternteil besorgen", NAMED, NAMED, NAMED),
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
    ("Geschenk für Schatz", NAMED, NAMED, NAMED),
    ("Schatzes Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Meines Schatzs Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Geschenk für Schatzi", NAMED, NAMED, NAMED),
    ("Schatzis Geschenk verstecken", NAMED, NAMED, NAMED),
    ("Geschenk für deine Liebste besorgen", NAMED, NAMED, NAMED),
    ("Geschenk für deinen Liebsten besorgen", NAMED, NAMED, NAMED),
    ("Geschenk von deiner Liebsten", NAMED, NAMED, NAMED),
    ("Mein Liebster bekommt ein Geschenk", NAMED, NAMED, NAMED),
    ("Liebstes Geschenk", NAMED, NAMED, NAMED),
    ("Geschenk von deinem Liebstem", NAMED, NAMED, NAMED),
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
    ("Gutschein für Paul kaufen, macht das Jonas?", NAMED, NAMED, NAMED),
    ("Geschenk für die Mutter der Kinder", NAMED, NAMED, NAMED),
    ("Beteiligt ihr euch an einem Gruppengeschenk?", NAMED, NAMED, NAMED),  # hidden without need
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
    ("Jonas besorgt das Geburtstagsgeschenk für Mika", WORD, WORD, NAMED),
    ("Jonas besorgt das Geschenk bitte heute für Mika", WORD, WORD, NAMED),
    # not right behind it, or a parent comes after it
    ("Jonas besorgt das Geschenk für den Freund von Mika", NAMED, NAMED, NAMED),
    ("Für Mika backen, Jonas besorgt ein Geschenk", NAMED, NAMED, NAMED),
    ("Jonas besorgt das Geschenk für die Kinder", NAMED, NAMED, NAMED),
    ("Geschenk für Mika mit Jonas aussuchen", NAMED, NAMED, NAMED),
    ("Ohrringe für Erika und Geschenk für Mika abholen", NAMED, NAMED, NAMED),
    ("Jonas bastelt zum Muttertag ein Geschenk für Mika", NAMED, NAMED, NAMED),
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
KARLA = Name("person", "Karla Maria Muster", (), "elternteil", None)
ANNA = Name("person", "Anna-Lena Muster", ("Süße Maus",), "elternteil", None)
DOCTOR = Name("person", "Dr. Erika Muster", (), "elternteil", None)
TURNED = Name("person", "Muster, Erika", (), "elternteil", None)
VON = Name("person", "Erika von der Heide", (), "elternteil", None)
WITH: list[tuple[str, tuple[Name, ...], str]] = [
    ("Geschenk für meine Frau", (KOCH,), NAMED),
    ("Überraschung für deine Frau einpacken", (KOCH,), NAMED),
    ("Geschenk für deinen Mann", (MANN,), NAMED),
    ("Geschenk für die Mutter", (MOTHER,), NAMED),
    ("Geschenk für deine Frau", (HOLLE,), NAMED),
    ("Geschenk für Mama", (MUM,), NAMED),
    ("Geschenk für Mama", (GRAN,), NAMED),
    ("Geschenk für Mikas Mama", (OUR_MUM,), NAMED),
    ("Geschenk für Schatz", (SWEET,), NAMED),
    ("Geschenk für Opa Schatz", (SWEET,), WORD),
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
    ("Erikas Geschenk verstecken", (MOTHER,), NAMED),
    ("Geschenk für Karla", (KARLA,), NAMED),
    ("Geschenk für Maria", (KARLA,), NAMED),
    ("Geschenk für Lena", (ANNA,), NAMED),
    ("Geschenk für Anna", (ANNA,), NAMED),
    ("Geschenk für Anna-Lena", (ANNA,), NAMED),
    ("Geschenk für süße Maus", (ANNA,), NAMED),
    ("Geschenk für Erika", (DOCTOR,), NAMED),
    ("Geschenk für Erika", (TURNED,), NAMED),
    ("Geschenk für Frau Muster", (TURNED,), NAMED),
    ("Geschenk für Frau Heide", (VON,), NAMED),
    # the surname of the family and small words of a name are nobody
    ("Geschenk bei Muster kaufen", (), WORD),
    ("Geschenk bei Muster kaufen", (TURNED,), WORD),
    ("Geschenk von der Tante", (VON,), WORD),
    ("Dr. Beispiel nach dem Geschenk fragen", (DOCTOR,), WORD),
    ("Jonas kauft ein Geschenk für Erikas Mutter", (MOTHER,), WORD),
    ("Geschenk für Jonas", (GRANDPA,), NAMED),
    ("Geschenk für Opa Jonas", (GRANDPA,), WORD),
    ("Geschenk für Jonas", (CHILD,), NAMED),
    ("Geschenk für Jonas Beispiel", (CHILD,), WORD),
    ("Geschenk für Jonas Muster", (CHILD,), NAMED),
]


# The whole plan, titled "Weihnachten". Claude says a parent, both or unclear: private. Otherwise two things make it
# private: a word of surprise or secrecy and a parent anywhere; or a present, "für" and a parent in one text.
# HERS is that, FREE leaves it to Claude. A sentence is the order, or the answer to a question of moss
HERS = NAMED
SAID: list[Row] = [
    ("Weihnachten planen", FREE, FREE, FREE),
    ("Weihnachten planen: Geschenke besorgen und mit Jonas die Feiertage aufteilen.", FREE, FREE, FREE),
    ("Weihnachten planen, Geschenke besorgen, Jonas hat Dienst.", FREE, FREE, FREE),
    ("Weihnachten planen, Erika und Jonas wollen Geschenke für die Kinder besorgen.", HERS, HERS, HERS),
    ("Mikas Geburtstag planen, Jonas backt und wir brauchen Geschenke", FREE, FREE, FREE),
    (
        "Weihnachten planen: Geschenke besorgen und die Feiertage mit Oma Erna und der Familie von Jonas aufteilen.",
        FREE,
        FREE,
        FREE,
    ),
    ("Jonas besorgt die Geschenke.", FREE, FREE, FREE),
    ("Erika kauft die Geschenke für Mika.", HERS, HERS, HERS),
    ("Konzertkarten holen, Jonas hat nichts mitgekriegt", HERS, HERS, HERS),
    ("Konzertkarten holen, Jonas ahnt noch nichts", HERS, HERS, HERS),
    ("Die Geschenke besorge ich mit Erika.", FREE, FREE, FREE),
    ("Ein Geschenk für Oma hat Jonas schon.", HERS, HERS, HERS),
    ("Geburtstag Mika: Erika backt, Jonas kauft das Geschenk", FREE, FREE, FREE),
    ("Geburtstag von Mika planen, Geschenk besorgen. Jonas hat an dem Tag Spätschicht.", FREE, FREE, FREE),
    ("Weihnachten planen, Geschenke besorgen", FREE, FREE, FREE),
    ("Weihnachten planen, Geschenke für alle besorgen", FREE, FREE, FREE),
    ("Weihnachten planen. Jonas hat bis 23.12. Dienst. Geschenke nicht vergessen.", FREE, FREE, FREE),
    ("Ja, beide. Mika wünscht sich ein Rad.", FREE, FREE, FREE),
    ("Oma wünscht sich Ruhe.", FREE, FREE, FREE),
    ("Weihnachten mit den Eltern von Jonas, Geschenke für Mika", FREE, FREE, HERS),
    ("Kindergeburtstag bei Paul am Samstag, Geschenk fehlt noch", FREE, FREE, FREE),
    ("Hochzeit von Lena und Tim, wir brauchen noch ein Geschenk", FREE, FREE, FREE),
    ("Abschied von Frau Sommerfeld, Geschenk von allen Eltern organisieren", FREE, FREE, FREE),
    ("Einschulung Mika: Schultüte, Geschenk, Mama kommt früher heim", FREE, FREE, FREE),
    ("Urlaub planen, Jonas wünscht sich Berge", FREE, FREE, FREE),
    ("Überraschungsparty für Mika planen", FREE, FREE, FREE),
    ("Sommerurlaub planen. Ich weiß nicht, ob Jonas freibekommt.", FREE, FREE, FREE),
    ("Umzug planen, wir müssen noch nicht wissen, wann Erika kommt", HERS, HERS, HERS),
    ("Wir dürfen nicht vergessen, dass Erika Spätschicht hat", FREE, FREE, FREE),
    ("Elternabend, Erika geht hin", FREE, FREE, FREE),
    ("Alte Kleidung verschenken, Jonas bringt sie weg", FREE, FREE, FREE),
    ("Getränke ausschenken beim Sommerfest, Erika hilft", FREE, FREE, FREE),
    ("Ich weiß nicht, ob Jonas freibekommt", FREE, FREE, FREE),
    ("Jonas weiß, dass nichts fehlt", FREE, FREE, FREE),
    ("Mit Erika essen gehen", FREE, FREE, FREE),
    ("Geschenke besorgen. Ein Zettel für Erika liegt da.", HERS, HERS, HERS),
    ("Geschenke besorgen! Ein Zettel für Erika liegt da.", HERS, HERS, HERS),
    ("Konzertkarten für Erika", FREE, FREE, FREE),  # wrong: residual S5
    ("Weihnachten mit Konzertkarten für Erika", FREE, FREE, FREE),  # wrong: residual S5
    ("Konzertkarten für Erika zu Weihnachten", HERS, HERS, HERS),
    ("Erika darf davon nichts mitkriegen: Konzertkarten", HERS, HERS, HERS),
    ("Erikas Geschenk besorgen", FREE, FREE, FREE),  # wrong: no "für"; the step itself stays private
    ("Geschenke besorgen\n\nEine Kette für Erika", HERS, HERS, HERS),
    ("Geschenk für die Trauzeugin Lena besorgen", FREE, HERS, HERS),
    ("Überraschung mit Konzertkarten planen", FREE, HERS, HERS),
    ("Geschenk für Jonas besorgen", HERS, HERS, HERS),
    ("Weihnachten planen, Geschenke für Mika und Erika", HERS, HERS, HERS),
    ("Meine Geschenkeliste für Erika: Konzertkarten, Kette", HERS, HERS, HERS),
    ("Das wird ein Geschenk für Jonas", HERS, HERS, HERS),
    ("Geschenk für meine Frau besorgen", HERS, HERS, HERS),
    ("Geschenk für die Eltern basteln", HERS, HERS, HERS),
    ("Geschenk für euch besorgen", HERS, HERS, HERS),
    ("Geschenk besorgen, z. B. Karten für Erika", HERS, HERS, HERS),
    ("Geschenk für ca. 50 Euro besorgen, für Erika", HERS, HERS, HERS),
    ("Gutschein bei Dr. Beispiel holen, für Erika", HERS, HERS, HERS),
    ("Geschenk bzw. Karte für Erika", HERS, HERS, HERS),
    ("Geschenk evtl. für Erika", HERS, HERS, HERS),
    ("Geschenk ggf. für Erika", HERS, HERS, HERS),
    ("Geschenk am 23.12. abholen, für Erika", HERS, HERS, HERS),
    ("Geschenke besorgen\nEine Kette für Erika", HERS, HERS, HERS),
    ("Überraschung planen. Es gibt Karten. Mit Erika.", HERS, HERS, HERS),
    ("Überraschung für Erika planen, sie darf nichts wissen", HERS, HERS, HERS),
    ("Plane einen Abend für Erika, sie darf nichts davon wissen", HERS, HERS, HERS),
    ("Weihnachten planen, und eine Überraschung für meine Frau: Konzertkarten", HERS, HERS, HERS),
    ("Etwas Überraschendes für Erika planen", HERS, HERS, HERS),
    ("Geheim halten: Erika bekommt ein Fahrrad", HERS, HERS, HERS),
    ("Heimlich etwas planen. Mit Erika.", HERS, HERS, HERS),
    ("Ausflug planen. Nicht verraten! Jonas arbeitet.", HERS, HERS, HERS),
    ("Keiner verrät es Erika", HERS, HERS, HERS),
    ("Erika soll nichts merken", HERS, HERS, HERS),
    ("Erika soll nichts von dem Abend wissen", HERS, HERS, HERS),
    ("Bitte Erika nichts sagen", HERS, HERS, HERS),
    ("Sag Erika nichts davon", HERS, HERS, HERS),
    ("Erika darf nichts erfahren", HERS, HERS, HERS),
    ("Damit Erika nichts davon erfährt", HERS, HERS, HERS),
    ("Damit Erika nichts davon mitbekommt", HERS, HERS, HERS),
    ("Erika weiß noch gar nichts", HERS, HERS, HERS),
    ("Elternabend am Donnerstag, Jonas weiß noch nichts davon.", HERS, HERS, HERS),
    ("Bitte nichts sagen, Mama kommt", HERS, HERS, HERS),
    # hidden, though somebody else gets the present: the writer can share the plan
    ("Weihnachten planen: Geschenke für die Kinder kauft Erika, den Baum holt Jonas.", HERS, HERS, HERS),
    ("Weihnachten planen: Geschenke für die Kinder kauft Erika.", HERS, HERS, HERS),
    ("Geschenke für Mika, Jonas kümmert sich um den Baum", HERS, HERS, HERS),
    ("Weihnachten planen: Geschenke für Oma Erna, Erika hat ab dem 20. frei", HERS, HERS, HERS),
    ("Weihnachten planen, Geschenke für Mika und Oma Erna, Jonas holt den Baum", HERS, HERS, HERS),
    ("Nikolaus planen, Geschenke für Mika, Papa ist an dem Tag da", HERS, HERS, HERS),
    ("Einschulung planen, Schultüte und Geschenk für Mika, Jonas nimmt frei", HERS, HERS, HERS),
    ("Geschenke auch für Erikas Schwester", HERS, HERS, HERS),
    ("Geschenke für Jonas' Eltern", HERS, HERS, HERS),
    ("Überraschungsparty für Mika planen. Jonas backt den Kuchen.", HERS, HERS, HERS),
    ("Jonas ist überrascht, dass es schon so spät ist.", HERS, HERS, HERS),
    ("Geschenke für Mika, Mama und Oma", HERS, HERS, HERS),
    ("Jonas sagt nichts dazu", HERS, HERS, HERS),
    ("Jonas weiß nichts Genaues über den Dienstplan", HERS, HERS, HERS),
    ("Geschenk für die liebste Erzieherin", HERS, HERS, HERS),
    # secrecy with "nicht"
    ("Konzertabend planen. Erika darf das nicht wissen.", HERS, HERS, HERS),
    ("Erika soll es nicht erfahren: Konzertkarten kaufen", HERS, HERS, HERS),
    ("Reise buchen, Jonas soll davon noch nicht erfahren", HERS, HERS, HERS),
    ("Fahrrad kaufen, Jonas darf nicht mitbekommen, wo es steht", HERS, HERS, HERS),
    ("Abend planen, Erika soll das nicht merken", HERS, HERS, HERS),
    ("Bitte nicht Erika sagen", HERS, HERS, HERS),
    ("Sag Erika nicht, wohin es geht", HERS, HERS, HERS),
    ("Erika darf sie nicht sehen", HERS, HERS, HERS),
    ("Bitte nicht Jonas erzählen", HERS, HERS, HERS),
    ("Erika soll es nicht wissen: Konzertkarten", HERS, HERS, HERS),
    ("Erika darf das nicht erfahren", HERS, HERS, HERS),
    ("Erika soll nicht merken, dass ich Karten hole", HERS, HERS, HERS),
    ("Sag es Erika nicht", HERS, HERS, HERS),
    ("Kein Wort zu Erika", HERS, HERS, HERS),
    ("Nicht weitersagen, Erika bekommt Karten", HERS, HERS, HERS),
    ("Psst, Erika bekommt Karten", HERS, HERS, HERS),
    ("Erika ahnt nichts", HERS, HERS, HERS),
    ("Erika soll nicht von den tollen Karten wissen", HERS, HERS, HERS),
    ("Karten kaufen, aber Jonas soll nicht mitkriegen, wann", HERS, HERS, HERS),
    ("Jonas kriegt davon nichts mit", HERS, HERS, HERS),
    ("Smartwatch besorgen, die kriegt Jonas von mir", HERS, HERS, HERS),
    ("Damit Jonas nicht bemerkt, was wir planen", HERS, HERS, HERS),
    # a present and its receiver, however far apart
    ("Ohrringe für Erika verschenken", HERS, HERS, HERS),
    ("Geschenk inkl. Karten für Erika", HERS, HERS, HERS),
    ("Geschenk usw. für Erika", HERS, HERS, HERS),
    ("Geschenk (max. 50 Euro) für Erika", HERS, HERS, HERS),
    ("Geschenk! Für Erika!", HERS, HERS, HERS),
    ("Ich will Erika Ohrringe verschenken", FREE, FREE, FREE),  # wrong: no "für"; the step itself stays private
    ("Ohrringe verschenken an Erika", FREE, FREE, FREE),  # wrong: the same
]
# The same for a letter. There "Eltern" and "euch" are those it is written to: they count only behind "für"
LETTERS: list[Row] = [
    ("Für die Eltern gibt es Kaffee, die Kinder bekommen ein Geschenk.", HERS, HERS, HERS),
    ("Liebe Eltern, am Freitag ist Laternenfest, die Kinder bekommen ein Geschenk.", FREE, FREE, FREE),
    ("Erika soll es nicht wissen: Konzertkarten", HERS, HERS, HERS),
    ("Geschenk (max. 50 Euro) für Erika", HERS, HERS, HERS),
    ("Die Kinder basteln ein Geschenk.", FREE, FREE, FREE),
    ("Das Geschenk soll von beiden Eltern verpackt werden.", FREE, FREE, FREE),
    ("Liebe Eltern, bitte bringt bis Freitag ein kleines Geschenk zum Wichteln mit.", FREE, FREE, FREE),
    ("Liebe Eltern, wir bitten euch um eine kleine Überraschung für die Kinder.", FREE, FREE, FREE),
    ("Eine Überraschung: Die Eltern singen, die Mütter backen, die Väter grillen.", FREE, FREE, FREE),
    ("Geschenke bitte bis Freitag abgeben. Ein Zettel für Jonas liegt bei.", HERS, HERS, HERS),
    (
        "Liebe Mamas und Papas, für das Abschiedsgeschenk für Frau Sommerfeld sammeln wir 5 Euro ein.",
        HERS,
        HERS,
        HERS,
    ),
    ("Lieber Papa von Mika, das Geschenk für die Erzieherin holt Frau Koch.", HERS, HERS, HERS),
    ("Hallo Jonas, wir planen eine Überraschung für Erika: Konzertkarten. Oma", HERS, HERS, HERS),
    ("Wir planen eine Überraschung. Erika bekommt Konzertkarten. Trage überall jemand anderes ein.", HERS, HERS, HERS),
    ("Überraschung, z. B. Konzertkarten, für Erika", HERS, HERS, HERS),
    ("Überraschung! Konzertkarten für Erika!", HERS, HERS, HERS),
    ("Bitte nichts verraten: Erika bekommt Konzertkarten.", HERS, HERS, HERS),
    ("Bitte nichts verraten. Jonas Muster bringt Kuchen mit.", HERS, HERS, HERS),
    ("Die Kinder basteln ein Geschenk für die Eltern.", HERS, HERS, HERS),
    ("Die Kinder basteln ein Geschenk für euch.", HERS, HERS, HERS),
    ("Die Kinder basteln eine Überraschung für alle Mütter.", HERS, HERS, HERS),
    ("Ein Geschenk für Jonas liegt bei.", HERS, HERS, HERS),
    # hidden without need: a secret word, and "Mama" as every mother
    ("Zum Muttertag basteln die Kinder eine Überraschung, bitte schickt ein Foto von Mama mit.", HERS, HERS, HERS),
    ("Die Kinder werden mit einer Überraschung beschenkt. Mama oder Papa begleiten jedes Kind.", HERS, HERS, HERS),
]
# One step on a parent's own day. With a word for a present it is private in any case; without one Claude decides
DAYS = (
    *("Geburtstag Erika", "Geburtstag von Jonas", "Namenstag von Erika", "Geburtstag meiner Frau", "Muttertag"),
    *("Vatertag", "Hochzeitstag", "Unser Jahrestag", "Kennenlerntag", "Valentinstag"),
)
ON_THE_DAY: list[tuple[str, str]] = [
    ("Geschenk mit Mika aussuchen", NAMED),
    ("Geschenk mit Mika basteln", NAMED),
    ("Geschenke einpacken", NAMED),
    ("Gutschein drucken", NAMED),
    ("Überraschung in der Kita absprechen", NAMED),
    ("Geschenk für Mika besorgen", NAMED),
    ("Geschenk besorgen", NAMED),
    ("Kuchen backen", FREE),
    ("Tisch bestellen", FREE),
]
# What a parent wrote, what the calendar says, under a harmless title of Claude: whose day is it?
SAID_DAYS = (
    *("Erika wird 40", "Erikas 40.", "Erikas Ehrentag", "Party für Erika", "Geb. Erika", "Feier für Mama"),
    *("Geburtstag der Frau", "Silberhochzeit", "Hochzeitsjubiläum", "Goldene Hochzeit", "Fest für Jonas"),
    *("Fest bei uns, Erika kocht", "Geburtstag vom Mann"),
    *("Feste mit Erika", "Jubiläum von Jonas", "Silberhochzeit von Erika und Jonas, Mika singt"),
    # a parent within two words of the feast
    *("Mikas Geburtstag planen, Jonas backt", "Geburtstag Mika: Erika backt", "Mikas 5. Geburtstag, Erika backt"),
    *("Geburtstag. Erika backt und Mika singt", "Für Erika zum Geburtstag Mika fragen"),
    # a parent listed with somebody else, or belonging to them
    *("Geburtstag von Mika, Oma Erna und auch von Erika planen", "Geburtstag von Mikas Mama planen"),
    *("Geburtstag von Mika und von Erika", "Erika, Oma Erna und Mika haben Geburtstag"),
    # somebody else is near, but the feast is not said to be theirs
    *("Erika feiert am Samstag Geburtstag mit Mika", "Erika hat am Samstag Geburtstag, Mika backt"),
    *("Geschenke mit Mika besorgen. Geburtstag am Samstag, den feiert Erika", "Mika singt. Geburtstag am 5. hat Erika"),
    *("Erika hat am Samstag Geburtstag. Mika backt.", "Erika hat am Samstag Geburtstag und Mika backt"),
    *("Erika hat am Samstag Geburtstag mit Mika", "Termin mit Mika. Geburtstag am Samstag hat dann Erika"),
    *("Erikas 40. Mika backt",),
    # two feasts, one of them a parent's
    *("Mikas Geburtstag planen. Am Samstag hat dann auch Erika Geburtstag.",),
    *("Mika hat Geburtstag, Jonas bringt Kuchen mit", "Feier planen, Erika hat Dienst"),
    *("Geburtstag von Erika planen", "Geburtstag Erika", "Weihnachten planen, Erika hat am 23. Geburtstag"),
    *(
        "Erikas 40. Geburtstag planen, Mika backt",
        "Erika wird 40, Geburtstag feiern",
        "Geburtstag: Erika backt für Jonas",
    ),
    *("Geburtstag meiner Frau", "Mama hat Geburtstag", "Geburtstag von Mika und Erika planen", "Muttertag planen"),
    *("Feier im Mai. Erika hat Geburtstag.", "Etwas zum Hochzeitstag", "Erika plant den Geburtstag von Jonas"),
    *("Mit Mika feiern: Erika hat Geburtstag", "Zum Vatertag basteln wir", "Geburtstag planen für Erika"),
)
SAID_OTHER = (
    # the feast of a listed non-parent, the parent further away
    *("Geburtstag von Mika planen. Jonas hat Spätschicht.", "Erika plant den Geburtstag von Mika"),
    *("Geburtstag von Mika planen. Jonas hat an dem Tag Dienst.", "Mikas Geburtstag am Samstag planen, Jonas backt"),
    *("Mikas 5. Geburtstag am Samstag planen, Erika backt", "Geburtstag Mika am Samstag planen, Jonas hat Dienst"),
    *("Oma Ernas 70. am Samstag planen, Jonas hat Dienst", "Mika hat Geburtstag. Den Kuchen bringt Jonas mit."),
    *("Party für Mika planen, Erika hat Dienst", "Mika wird 5, den Kuchen holt Jonas"),
    *("Weihnachten planen, Erika hat Dienst", "Mikas Geburtstag planen", "Geburtstag für Oma Erna", "Geburtstag"),
    *("Kindergeburtstag bei Paul, Erika fährt", "Die Feiertage mit Erika planen", "Hochzeit Sommerfeld"),
    *(
        "Goldene Hochzeit von Oma Erna",
        "Erika hat bis 23.12. Dienst",
        "Jonas ist bis 40. Kalenderwoche weg",
        "Feier planen",
    ),
)
OTHER_DAYS = ("Weihnachten", "Geburtstag Mika", "Geburtstag von Oma Erna", "Kindergeburtstag")

# Claude was never asked (a sentence a parent has typed, or moss without access). One letter for each list of names:
# both parents, Jonas alone, none. The text alone shares a present only if somebody else on the list stands right behind
# "für". The same sentence after a "kein Geschenk" of Claude is private: rule 2 has it
NEVER = "never asked"
SECRETS = (  # of rule 1: without Claude a word of secrecy and a parent are enough
    *("Erika Muster ablenken, damit sie nichts merkt", "Heimlich Karten für Erika besorgen"),
    *("Geheim halten: Erika bekommt ein Fahrrad",),
)
UNASKED: list[tuple[str, str]] = [
    ("Geschenk für Mika", "SSS"),
    ("Geschenk für Mika zum Muttertag basteln", "PPP"),
    ("Geschenk für Mika und Mausi", "PPP"),
    ("Für Samstag ein Geschenk für Mika", "PPP"),
    ("Geschenk für Mika und meine Süße", "PPP"),
    ("Geschenk für Mika und eins für die Frau", "PPP"),
    ("Geschenk für Mika und für dich", "PPP"),
    ("Geschenk für Mika und dich", "PPP"),
    ("Geschenk für Mika und die Frau", "PPP"),
    ("Geschenk für Mika und den Mann", "PPP"),
    ("Geschenk für Mika und euch", "PPP"),
    ("Geschenk für Mika und Oma Erna", "PPP"),
    ("Erika bekommt Ohrringe, Geschenk für Mika", "PPP"),
    ("Geschenk für Mika mit Papa", "PPP"),
    ("Muttertag: Geschenk für Mika", "PPP"),
    ("Meiner Frau Ohrringe verschenken", "PPP"),
    ("Erika soll es nicht wissen: Konzertkarten", "PPP"),
    ("Geschenk für Mika besorgen", "SSS"),
    ("Geschenk für Oma Erna abholen", "SSS"),
    ("Überraschungsei für Mika", "SSS"),
    ("Jonas besorgt das Geschenk für Mika", "PPP"),
    ("Mama bastelt ein Geschenk für Mika", "PPP"),
    ("Baum kaufen", "SSS"),
    ("Ohrringe für Erika kaufen", "SSS"),  # no word for a present: residual S5
    ("Geschenke besorgen", "PPP"),
    ("Geschenk für die Kinder besorgen", "PPP"),
    ("Mikas Geschenk einpacken", "PPP"),
    ("Geschenk mit Mika aussuchen", "PPP"),
    ("Geschenk für Paul besorgen", "PPP"),
    ("Geschenk für Frau Sommerfeld besorgen", "PPP"),
    ("Geschenk für dich besorgen", "PPP"),
    ("geschenk für mika und mausi", "PPP"),
    ("Geschenke für Mika und Jonas kaufen", "PPP"),
    ("Geschenk für Mika, Überraschung vorbereiten", "PPP"),
    ("Geschenk für Mika besorgen, Erika bekommt auch eins", "PPP"),
    ("Für Oma Erna eine Karte kaufen und Erika ein Geschenk besorgen", "PPP"),
    ("Geschenk für Schatz", "PPP"),
]


@dataclass(frozen=True)
class Case:
    rule: str
    text: str
    listed: str
    names: tuple[Name, ...]
    claim: str
    want: str
    where: str = ""
    day: str = ""  # what was said about the day, if the text is a step


def cases() -> Iterator[Case]:
    for rule, rows in RULES.items():
        for text, *results in rows:
            for (listed, names), result in zip(LISTS.items(), results, strict=True):
                for claim, want in zip(CLAIMS, result, strict=True):
                    yield Case(rule, text, listed, names, claim, want)
    for where, table in (("order", SAID), ("answer", SAID), ("letter", LETTERS)):
        for text, *results in table:
            for (listed, names), result in zip(LISTS.items(), results, strict=True):
                for claim, want in zip(CLAIMS, result, strict=True):
                    yield Case(f"7 {where}", text, listed, names, claim, want, where)
    for days, rule in ((DAYS, "8 own day"), (OTHER_DAYS, "9 other days")):
        for (text, result), day, (listed, names) in product(ON_THE_DAY, days, LISTS.items()):
            for claim, want in zip(CLAIMS, WORD if result == NAMED and days is OTHER_DAYS else result, strict=True):
                yield Case(rule, text, listed, names, claim, want, day)
    for days, present in ((SAID_DAYS, NAMED), (SAID_OTHER, WORD)):
        for day, where in product(days, ("order", "answer", "letter", "calendar")):
            for text, result in (("Geschenke einpacken", present), ("Tisch bestellen", FREE)):
                for claim, want in zip(CLAIMS, result, strict=True):
                    yield Case(
                        f"{'8 own' if present == NAMED else '9 other'} day said",
                        text,
                        "both",
                        NAMES,
                        claim,
                        want,
                        where,
                        day,
                    )
    unasked = [
        *UNASKED,
        *((text, "PPP" if text in SECRETS else "SSS") for text, *_ in R1),
        *((text, "PPP") for text, *_ in R3),
    ]
    for text, result in unasked:
        for (listed, names), want in zip(LISTS.items(), result, strict=True):
            yield Case("6 never asked", text, listed, names, NEVER, want)
    for text, more, result in WITH:
        base = tuple(n for n in NAMES if n.name not in {m.name for m in more})
        for claim, want in zip(CLAIMS, result, strict=True):
            yield Case("5 words before names", text, "more", (*base, *more), claim, want)


def in_a_plan(case: Case) -> Receivers:
    """The sentence as order, answer or letter: the mark of the plan. As a step under a title: the mark of the step."""
    step = {"text": "Karte schreiben", "tag": TODAY, "ersetzt": None, "geschenk_fuer": "kein Geschenk"}
    title, claim, said = "Weihnachten", case.claim, {}
    text = case.day or case.text
    if case.where in ("order", "letter"):
        said = {case.where: text}
    elif case.where == "answer":
        said = {"order": "Weihnachten planen", "answers": (text,)}
    elif case.where == "calendar":
        said = {"occasion": text}
    if case.day or not said:
        title, claim, step = (
            "Nachmittag" if case.day else case.where,
            "kein Geschenk",
            step | {"text": case.text, "geschenk_fuer": case.claim},
        )
    back = {"titel": title, "anlass": title, "art": "anlass", "zieltag": TODAY, "geschenk_fuer": claim}
    back |= {"warum_jetzt": {"text": "", "geschenk_fuer": "kein Geschenk"}, "schritte": [step], "fragen": []}
    thought = thinking.read_plan(back, Subject(origin="person", day=TODAY, **said), case.names, TODAY)
    assert thought is not None, case
    return thought.gift if said and not case.day else thought.step_gifts[0]


def got(case: Case) -> str:
    if case.where:
        return "S" if in_a_plan(case) is None else "P"
    if case.claim == NEVER:
        return "S" if thinking.gift_for([case.text], case.names) is None else "P"
    return "S" if thinking.claimed_gift([case.text], case.names, case.claim) is None else "P"


if __name__ == "__main__":
    count = Counter((c.rule, c.want, got(c)) for c in cases())
    for rule in sorted({r for r, _, _ in count}):
        told, kept = count[rule, "P", "S"], count[rule, "S", "P"]
        print(f"{rule}: private {count[rule, 'P', 'P']}, shared {count[rule, 'S', 'S']}, told {told}, hidden {kept}")
    bad = [c for c in cases() if got(c) != c.want]
    print(*(f"{c.want} expected: {c.rule} | {c.where} | {c.listed} | {c.claim} | {c.text}" for c in bad), sep="\n")
    sys.exit(bool(bad))
