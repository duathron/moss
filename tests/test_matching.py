"""Which stored thing a sentence means (part W8-0m). Each row has a sentence that is nearly the same and must not match
the same way: that is its null control."""

import pytest

from moss.matching import Candidate, doing_of, look, pick, read

PEOPLE = (("Anna",), ("Jonas",), ("Mika",), ("Ben",), ("Oma Hilde", "Hilde", "Oma"))
FASCHING, PARTY = "Fasching in der Kita", "Kindergeburtstag Mika"
KUCHEN = (("Kuchen für das Buffet backen", FASCHING), ("Kuchen bestellen", PARTY))
FUTTER = ("Katzenfutter", "Hundefutter", "Katzenfutter bestellen")
SCHUHE = ("Schuhe für Mika kaufen",)
TONNEN = ("Papiertonne rausstellen", "Gelber Sack rausstellen")


def found(sentence: str, candidates: tuple[str | tuple[str, str], ...]) -> str:
    """The first word of each hit. `?`: loose. `+`: something of the sentence is left over."""
    known = [Candidate(c) if isinstance(c, str) else Candidate(*c) for c in candidates]
    said = []
    for hit in pick(look(read(sentence, PEOPLE), known)):
        mark = "" if hit.is_clean else "+" if hit.exact else "?"
        said.append(f"{hit.place}{mark}")
    return " ".join(said)


@pytest.mark.parametrize(
    ("candidates", "sentence", "hits", "nearly", "instead"),
    [
        # the shorter word, a typing mistake in the word that reports; "bestelle" is none
        pytest.param(FUTTER, "futter is bestelt", "0 1 2", "Trockenfutter is bestelt", "", id="short word"),
        pytest.param(SCHUHE, "Schuhe hab ich", "0", "Handschuhe hab ich", "0?", id="longer word"),
        pytest.param(("Handschuhe kaufen",), "Handschuhe gekauft", "0", "Schuhe gekauft", "0?", id="no shoes"),
        pytest.param(KUCHEN, "Kuchen ist bestellt", "1", "Kuchen ist fertig", "0 1", id="activity decides"),
        pytest.param(
            KUCHEN, "Kuchen für das Buffet ist fertig", "0", "Das Buffet ist fertig", "0?", id="what it is for"
        ),
        pytest.param(TONNEN, "Müll ist draußen", "0 1", "Biomüll ist draußen", "0? 1?", id="every bin"),
        pytest.param(
            ("5 Euro Bastelgeld mitgeben",), "Bastelgeld ist mitgegeben", "0", "Geld ist überwiesen", "0?", id="money"
        ),
        pytest.param(
            (*SCHUHE, "Schuhe für Ben kaufen"),
            "Oma hat die Schuhe für Ben gekauft",
            "1",
            "Schuhe für Oma gekauft",
            "",
            id="for whom, not by whom",
        ),
        pytest.param(("Hose und Jacke kaufen",), "Jacke und Hose hab ich", "0", "Hose gekauft", "0?", id="only a part"),
        pytest.param(
            ("Oma anrufen", "Klempner anrufen"), "hab Oma angerufen", "0", "Oma hat angerufen", "0? 1?", id="who called"
        ),
        pytest.param(
            ("Mika abholen", "Paket abholen"),
            "Jonas hat Mika abgeholt",
            "0",
            "Mika hat Jonas abgeholt",
            "0? 1?",
            id="who was fetched",
        ),
        pytest.param(
            (*SCHUHE, "Schuhe für Ben kaufen"),
            "Die Schuhe von Ben sind gekauft",
            "1",
            "Oma hat Mika Schuhe gekauft",
            "0",
            id="whose",
        ),
        pytest.param(
            ("Schuhe für Mika besorgen", "Schuhe für Ben kaufen"),
            "Schuhe sind gekauft",
            "0 1",
            "Schuhe sind geputzt",
            "0? 1?",
            id="another word for the same",
        ),
        pytest.param(
            ("Badehose kaufen", "Hose und Jacke kaufen"),
            "Hose ist gekauft",
            "0 1?",
            "Badehose ist gekauft",
            "0",
            id="the word as it is stands in something looser",
        ),
        pytest.param(("Buttermilch", "Milch"), "Milch ist da", "1", "Buttermilch ist da", "0", id="the word as it is"),
        pytest.param(
            ("2. Rate überweisen", "3. Rate überweisen"),
            "2. Rate ist überwiesen",
            "0",
            "4. Rate ist überwiesen",
            "0? 1?",
            id="number",
        ),
        pytest.param(
            ("Kompost rausbringen", "Ausflug bezahlen"),
            "Kompost ist raus",
            "0",
            "Post ist raus, Flug ist bezahlt",
            "",
            id="another word inside",
        ),
        pytest.param(
            ("Geschenk für Marina besorgen",),
            "Geschenk für Marina ist da",
            "0",
            "Geschenk für Karina ist da",
            "0?",
            id="another name is no typing mistake",
        ),
        pytest.param(
            ("Kita-Beitrag überweisen",),
            "Kitabeitrag ist überwiesen",
            "0",
            "Elternbeitrag ist überwiesen",
            "0?",
            id="with a hyphen",
        ),
        pytest.param(
            ("Hundefutter", "Katzenfutter", "Zelt leihen", "Zelt aufbauen"),
            "Futter für die Katze ist da",
            "1",
            "Zelt ist geliehen",
            "2",
            id="in two words",
        ),
    ],
)
def test_a_sentence_finds_its_thing(
    candidates: tuple[str | tuple[str, str], ...], sentence: str, hits: str, nearly: str, instead: str
) -> None:
    assert found(sentence, candidates) == hits
    assert found(nearly, candidates) == instead


def test_only_a_real_typing_mistake_is_read_as_one() -> None:
    slip = doing_of("bestelt")
    assert slip is not None and slip.slip and (slip.kind, slip.verb) == ("participle", "bestellen")
    now = doing_of("bestelle")
    assert now is not None and now.kind == "present" and not now.slip
    assert doing_of("erledige") is None and doing_of("halle") is None
    assert found("Kostühm ist da", ("Kostüm nähen",)) == "0" and found("Sorte ist da", ("Torte backen",)) == "0?"
