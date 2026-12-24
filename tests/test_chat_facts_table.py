"""What parents type on a phone, and what moss makes of it (part V9): the wanted reading of every line.

The table was written before the reader was changed, and grew by what a look around it showed.
It holds the sentences of both gates of tasks 1 and 2. All invented.

`@topic` starts the answers to one question, `@sentence` the messages without one. Behind `=>` stands what is wanted:
entries, `none` (there is nothing of that kind), `hint` (moss shows an example, the text stays on the device) or `-`
(not for this part, the message goes on to the understanding). `/` in a message is a line break. `~` marks an accepted
misreading: before it stands what moss does, behind it what the parent means. The forms are frozen, so these stay.
"""

from datetime import date
from typing import get_args

import pytest

from moss.chat_facts import Detail, Found, Hint, answer_to, is_command, sentence
from moss.memory import Fact, Rhythm, Stock
from moss.store import Topic

TODAY = date(2027, 1, 15)  # a Friday

TABLE = """
@self
ich bin der papa jonas => ich Jonas
Ich bin die Mama => hint
Ich bin die Letzte => hint
Ich bin 31 => hint
nö => hint
@partner
der Papa heißt Jonas => anderer Jonas
alleinerziehend => none
ich bin anna => hint
verstorben => hint
@children
noch eins unterwegs => hint
Rosa => hint ~ kind Rosa
Mia (5.1.2022), Ben (12.8.2024) => kind Mia 2022-01-05; kind Ben 2024-08-12
@institutions
Unsere Kita ist die Kita Sonnenschein => kita Kita Sonnenschein
gibt es nicht => none
@animals
Hund => hint
@address
Musterstadt, Musterweg => strasse Musterweg; ort Musterstadt
@paper
mittwochs 14 tägl. => hint
jede 2. Woche mittwochs => takt Papiermüll 2w Mi
alle zwei Wochen dienstags, nächstes Mal am 26.1. => takt Papiermüll 2w Di 2027-01-26
mittwochs gerade Woche => hint
@birthday
Mia ist am 5.1.2022 geboren => geboren Mia 2022-01-05
Mia 5.1.2022, Ben 12.8.2024 => hint
@shoe
ca. 27 => schuh 27
fuss 16,8 cm => fuss 168
@food
3 Säcke, 150 g am Tag => hint
@relatives
Oma Erna 13.2.1955 und Opa Karl 1.3.1950 => verwandt Erna 1955-02-13; verwandt Karl 1950-03-01
@circumstances
bin grad am kochen => umstand bin grad am kochen ~ hint
@sentence
Unser Hund Welpe => -
Wir haben einen Hund, der heißt Filou => tier Filou
Wir haben jetzt eine Katze: Minka => tier Minka
Die Kita heißt uns willkommen => -
Oma ist unsere Rettung => -
Unser Kind ist Linkshänder => hint
Unsere Straße ist laut => -
Unsere Straße ist die Lange Reihe => strasse Lange Reihe
Unser Kinderarzt ist Dr. Fuchs => praxis Dr. Fuchs
Lena ist unsere Babysitterin => andere Lena
Der Papiermüll wird jeden Mittwoch abgeholt => takt Papiermüll 1w Mi
Miete jeden Monat am 32. => hint
Papiermüll jeden Mittwoch, Meldung abends => hint
Mia geht in die Kita und bleibt bis drei => -
Oma kommt freitags => -
Sommerfest: 20 Gäste, 2 am Tag => -
Unser Hund heißt Filou, 3 Jahre => hint
Mia geht in die Kita Die kleinen Strolche => kita Kita Die kleinen Strolche
Ich heiße Jonas. Unser Hund heißt Filou => ich Jonas; tier Filou
Gelber Sack 14 tägig montags => takt Gelber Sack 2w Mo
Papiermüll alle 10 Tage => hint
Stopp Papiermüll jeden Mittwoch => -
dazu 14: 8 Flaschen, 2 am Tag => -
"""


def rows() -> list[tuple[str, str, str]]:
    found, topic = [], ""
    for line in TABLE.strip().splitlines():
        if line.startswith("@"):
            topic = line[1:]
            continue
        text, _, want = line.partition(" => ")
        want, _, meant = want.partition(" ~ ")
        assert topic and want and want != meant, line
        found.append((topic, text, want))
    return found


WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def shown(read: Found, content: object) -> str:
    """One entry in the short form of the table."""
    if isinstance(content, Rhythm):
        cadence = f"takt {content.text} {content.every}{content.unit[0]}"
        if content.unit == "month":
            return f"{cadence} {content.first_on}"
        first = content.first_on
        late = "" if (first - TODAY).days <= 7 else f" {first}"
        return f"{cadence} {WEEKDAYS[first.weekday()]}{late}"
    if isinstance(content, Stock):
        return f"vorrat {content.label} {content.amount // 100} {content.per_day // 100}"
    if isinstance(content, Detail):
        name = f"{content.name} " if content.name else ""
        if content.born_on:
            return f"geboren {name}{content.born_on}"
        return f"schuh {name}{content.shoe_size}" if content.shoe_size else f"fuss {name}{content.foot_length_mm}"
    assert isinstance(content, Fact)
    kind = {"animal": "tier", "institution": "kita", "practice": "praxis", "circumstance": "umstand"}.get(content.kind)
    if content.kind == "place":
        kind = "strasse" if content is read.street else "ort"
    if content.kind == "person":
        roles = {"child": "kind", "relative": "verwandt", "other": "andere", "parent": "anderer"}
        kind = "ich" if content is read.own else roles[content.role or "other"]
    return f"{kind} {content.name}" + (f" {content.born_on}" if content.born_on else "")


@pytest.mark.parametrize(("topic", "text", "want"), rows())
def test_the_wanted_reading(topic: str, text: str, want: str) -> None:
    typed = text.replace("/", "\n")
    if topic == "sentence":
        read = sentence(typed, TODAY)
        assert is_command(typed) is (want != "-")
    else:
        read = answer_to(topic, typed, TODAY)
    got = "-" if read is None else "hint" if isinstance(read, Hint) else read
    if isinstance(read, Found):
        got = "; ".join(shown(read, content) for content in read.contents)
        assert read.own is None or read.own in read.contents
    assert got == want


def test_the_table_is_large_and_asks_every_question() -> None:
    table = rows()
    assert len(table) >= 30 and len({(topic, text) for topic, text, _ in table}) == len(table)
    assert {topic for topic, _, _ in table} == {*get_args(Topic.__value__), "sentence"}
