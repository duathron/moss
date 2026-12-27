"""Part W6-0: sentences that somebody took before wave 6 are still taken by the same one.

Every part of the wave that takes a new sentence adds one here that looks like it and is none of its own.
"""

from pathlib import Path

from confirm_world import M1, NOW, SENTENCE, World

from moss import chat_facts, chat_plans, more

ORDER = {"first": more.first, "plans": chat_plans.claim, "facts": chat_facts.claim, "last": more.last}
CLAUDE = "parser or Claude"
TAKEN_BY = {
    # looks like something for `more.first`
    "In der Küche ist Land unter": CLAUDE,
    "Ich bin Anna": "facts",
    "Ich bin dann mal weg": CLAUDE,
    "Ich bin am Freitag nicht da, erinnere mich am Donnerstag an den Müll": CLAUDE,
    "Ich bin morgen um 15 Uhr weg": CLAUDE,
    "Bin weg": CLAUDE,
    "Bin gleich weg": CLAUDE,
    "Bin Dienstag wieder da": CLAUDE,
    "Bin am Dienstag dran": CLAUDE,
    "Betreuung: 40 Dosen, 2 am Tag": "facts",
    "Betreuung gesucht: Oma": CLAUDE,
    "Kita zu teuer": CLAUDE,
    "Schließtage nachfragen": CLAUDE,
    "Kita: Sonnenschein": CLAUDE,
    "Lücken": CLAUDE,
    "Merke dir: Wir fahren immer Rad": "facts",
    "Fragen": "facts",
    "Fragen zu Mika": CLAUDE,
    "Keine Fragen": CLAUDE,
    "Keine Fragen zu 99 und 98": CLAUDE,
    "zeig 99": "plans",
    "gemeinsam 99": "plans",
    "streiche 99": "plans",
    "erledigt 99": "plans",
    "plane 99": "plans",
    "Notiz 99: Kuchen mitbringen": "plans",
    "verschiebe 99 auf Freitag": "plans",
    "behalte 99": CLAUDE,
    "behalte 3 Eier übrig": CLAUDE,
    "plane 3 Tage Ostsee am 3.7.": "plans",
    # looks like something for `more.last`
    "Was weißt du?": "facts",
    "Was weißt du über Mia?": "facts",
    "Vergiss 99": "facts",
    "Vorschläge": CLAUDE,
    # looks like a rule for `chat_rules.claim`
    "Regel": CLAUDE,
    "Die Regel: Schuhe aus": CLAUDE,
    "Merke dir: Regel ist Regel": "facts",
    "Was weißt du über Regeln?": "facts",
    "Was brauchen wir für Samstag?": CLAUDE,
    "Wer holt Mika ab?": CLAUDE,
    # neither
    "Unser Hund heißt Filou": "facts",
    "Wir wohnen in Musterstadt": "facts",
    "Papiermüll jeden Mittwoch": "facts",
    "Katzenfutter: 40 Dosen, 2 am Tag": "facts",
    SENTENCE: CLAUDE,
}


def taker(world: World, text: str) -> str:
    return next((name for name, claim in ORDER.items() if claim(world.conn, M1, text, NOW, None, None)), CLAUDE)


def test_every_sentence_is_taken_by_the_same_one_as_before(tmp_path: Path) -> None:
    found = {}
    for n, text in enumerate(TAKEN_BY):
        (tmp_path / str(n)).mkdir()
        world = World(tmp_path / str(n))  # what is asked after one sentence must not change the next one
        found[text] = taker(world, text)
        world.close()
    assert found == TAKEN_BY
