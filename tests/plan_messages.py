"""What parents may type about plans, and the wanted reading (part V8, rows T4, T5, T10, T30 and T32). All invented.

Each row: the message, the reading without a talk, and the reading while moss waits for answers to proposal 14 (left out
if it is the same). The proposal has the questions a, b and c. Active is a plan with the open steps 31 "Ort buchen",
32 "Einladungen verteilen", 41 "Kostüm in der Kita abgeben" and 45 "Kita-Beitrag überweisen".

    erledigt 37            a command, in the form in which moss itself writes it
    ?unsure erledigt 37    ask back, with the commands moss can offer (`|` between them)
    ?number streiche       ask back: this is missing for this command
    ?ja  ?nein             a bare yes or no: ask for the number
    = text   =b text       an answer, without or with the letter of its question (`|` between several)
    ~32                    sounds like this open step: name both ways
    -                      neither: the message goes on
"""

FREE = "-"

ROWS: tuple[tuple[str, ...], ...] = (
    # plane
    ("plane Geburtstag Mika am 14.3.", "plane Geburtstag Mika am 14.3."),
    ("Hallo moss, plane Sommerfest", "plane Sommerfest"),
    ("plane privat Geschenk für Anna zum 2.5.", "plane privat Geschenk für Anna zum 2.5."),
    ("plane Fest\nKuchen bis 1.3.\nTisch bis 2.3.", "plane Fest\nKuchen bis 1.3.\nTisch bis 2.3."),
    ("plane das", "plane das"),
    ("plane", "?text plane"),
    # zeig
    ("zeig", "zeig"),
    ("zeige alles", "zeig"),
    ("zeig 14 oder 15", "?unsure zeig 14 | zeig 15"),
    # antwort
    ("antwort 14: Oma backt den Kuchen", "antwort 14: Oma backt den Kuchen"),
    ("antwort 14:8 kinder", "antwort 14: 8 kinder"),
    ("antwort 14 8 kinder", "?unsure antwort 14: 8 kinder"),
    ("antwort 14:", "?text antwort 14"),
    ("antwort 14, 15: ja", "?unsure"),
    ("Antwort kam gestern", FREE, "= Antwort kam gestern"),
    # fertig, zurück
    ("fertig", "fertig"),
    ("bin fertig", FREE, "?unsure fertig"),
    ("fertig?", FREE),
    ("zurück", "zurück"),
    # denk
    ("denk nochmal über 14 nach", "denk 14"),
    ("denk", "?number denk"),
    # erledigt
    ("ERLEDIGT 37", "erledigt 37"),
    ("\u200eerledigt 37", "erledigt 37"),
    ("erledigt Schritt 37", "erledigt 37"),
    ("erledigt 37,38", "?unsure"),  # as 38,5: no number of a step
    ("erledigt 37, 38 und 41", "erledigt 37 38 41"),
    ("erledigt 037", "?unsure erledigt 37"),
    ("erledigt ３７", "?unsure erledigt 37"),
    ("erledigt 37 oder 38", "?unsure erledigt 37 | erledigt 38"),
    ("erledigt 37 nicht", "?unsure"),
    ("37 und 38 erledigt", "?unsure erledigt 37 38"),
    ("erledigt", FREE),
    # verschiebe
    ("verschiebe 37 auf Freitag", "verschiebe 37 auf Freitag"),
    ("verschieb 37 auf freitag", "verschiebe 37 auf freitag"),
    ("verschiebe 37 14.3.", "verschiebe 37 auf 14.3."),
    ("verschiebe 37 auf", "?day verschiebe 37"),
    ("verschiebe", "?number verschiebe"),
    ("37 verschieben auf 12.3.", "?unsure verschiebe 37 auf 12.3."),
    # streiche
    ("streich 37", "streiche 37"),
    ("streiche 37 und 38", "?unsure streiche 37 | streiche 38"),
    ("streiche", "?number streiche"),
    # who does it
    ("ich 31 32", "ich 31 32"),
    ("beide 33", "beide 33"),
    ("der andere 34", "der andere 34"),
    ("Jonas 34", "jonas 34"),
    ("ich 31 Minuten", FREE, "= ich 31 Minuten"),
    # dazu
    ("dazu 14: Kostüm abgeben bis 20.2.", "dazu 14: Kostüm abgeben bis 20.2."),
    ("dazu 14 kostüm abgeben", "?unsure dazu 14: kostüm abgeben"),
    # vorbereiten
    ("Vorbereiten 14 einladungstext", "vorbereiten 14: einladungstext"),
    ("vorbereiten einladungstext", "?number vorbereiten"),
    # notiz
    ("notiz 14: Ort früher buchen", "notiz 14: Ort früher buchen"),
    ("Notiz: Ort früher buchen", "notiz Ort früher buchen"),
    ("notiz", "?text notiz"),
    # folgetermin
    ("folgetermin 12.5.", "folgetermin 12.5."),
    ("folgetermin", "?day folgetermin"),
    # gemeinsam
    ("gemeinsam 17", "gemeinsam 17"),
    ("gemeinsam 17 Uhr essen", FREE, "= gemeinsam 17 Uhr essen"),
    # yes and no: only `ja 14` counts, and `confirm` has read it before
    ("ok 14", "?unsure ja 14"),
    ("ja nein 14", "?unsure"),
    ("ja 14 aber ohne Kuchen", FREE, "= ja 14 aber ohne Kuchen"),
    ("ja", "?ja"),
    ("nein", "?nein"),
    ("ok", FREE, "?ja"),
    # answers with the letter of the question; without a talk moss does not know which proposal
    ("b: 8 Kinder", "?number antwort", "=b 8 Kinder"),
    ("a: Halle\nB: 8", "?number antwort", "=a Halle | =b 8"),
    ("b:", "?number antwort", "?text antwort"),
    ("d: 8", "?number antwort", "= d: 8"),
    # answers without a letter, only in the talk
    ("8 Kinder und Oma", FREE, "= 8 Kinder und Oma"),
    # never an answer
    ("wie viele kinder?", FREE),
    ("Erinnere mich morgen um 15 Uhr an das Paket", FREE),
    ("8 Kinder\nund Oma", FREE),
    # sounds like an open step
    ("Das mit der Kita ist erledigt", FREE, "~41 45"),
    # found while trying the first version
    ("„erledigt 37“", "erledigt 37"),
    # `plane`: only words without content mean the message before
    ("plane das nur für mich", "plane das privat"),
    ("plane geheim", "plane das privat"),
    ("plane das am 14.3.", "?unsure plane das"),
    # with a word of content it is a wish
    ("plane Sommerfest am 3.7., keine Nüsse", "plane Sommerfest am 3.7., keine Nüsse"),
    # only whole numbers are numbers of steps
    # particles between the parts of a command
    ("erledigt 37 und auch 38", "?unsure"),  # a word between two numbers: it may take the first one back
    # a question is no yes; two who do it
    ("ok?", FREE),
    ("streiche 1 2 3 4 5 6", "?unsure"),
    ("fertig 37", "?unsure fertig | erledigt 37"),
    ("zuruck", "?unsure zurück"),
    ("streiche 37", "streiche 37"),
    ("dazu 3 Stück Kuchen", FREE, "= dazu 3 Stück Kuchen"),
    ("erledigt 37 ❌", "?unsure"),
    ("37 ✅", "?unsure erledigt 37"),
    ("33 beide", "?unsure beide 33"),
    ("noch nicht fertig", FREE),
    ("plane ich später", FREE, "= plane ich später"),
    ("verschiebe doch mal die 37 auf morgen mal bitte", "verschiebe 37 auf morgen"),
    ("denke 14", "denk 14"),
    ("schiebe 37 auf 12.3.", "verschiebe 37 auf 12.3."),
    ("dazu: Kostüm abgeben", "?number dazu"),
    ("a: Plan B: Zoo", "?number antwort", "=a Plan B: Zoo"),
    ("notiz für 14: Ort früher buchen", "?unsure notiz 14: Ort früher buchen"),
    ("plane das privat nicht", FREE, "= plane das privat nicht"),
    ("schieb 37 mal auf morgen", "verschiebe 37 auf morgen"),
)
