"""Part V2b: the last check on the finished bytes (`claude._is_safe`), on its own and against the filter.

The check must stop what the filter should never have let through, and must let everything through that a whole filter
builds. The second half is the drift test: both keep their own lists.
"""

import json
import random
from typing import Any

import pytest
from privacy_world import FAMILY, TODAY, person, send, thing
from test_privacy import GLUE, MIX, T6B, T8B

from moss import claude, privacy
from moss.claude import request_bytes
from moss.privacy import Filtered, Name

FRAME = json.loads(claude._request_body("x", "y", {}, effort="low", max_tokens=1))


def body(user: Any) -> bytes:
    """The finished bytes around a user text; a list of texts is numbered as the door does it."""
    if isinstance(user, dict) and isinstance(user.get("Texte"), list):
        user = user | {"Texte": {str(n): text for n, text in enumerate(user["Texte"], 1)}}
    if isinstance(user, dict):
        user = {"Heute": "Dienstag, 22.12.2026"} | user
    text = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False)
    return json.dumps(FRAME | {"messages": [{"role": "user", "content": text}]}).encode()


def safe(text: str, names: Any = FAMILY, plain: Any = ()) -> bool:
    return claude._is_safe(body({"Texte": ["Kuchen", text]}), names, plain)


GOOD = [
    *T6B,
    *T8B,
    "KIND_1-geburtstag und KIND_12",
    "KIND_1 2 kommt",
    "„Kuchen“ (bitte) & 3 % für 1.250,00 €",
    "Nur noch heute.\nNur Kuchen",
    "Oma und die Familie",
    "am 12.03.27 oder am 12/03/2027 um 15:30-16:45",
    "UNBEKANNT_1 UNBEKANNT_2",
]


@pytest.mark.parametrize("text", GOOD)
def test_t27_what_the_filter_may_send_is_safe(text: str) -> None:
    assert safe(text)


BAD = [
    # an unknown word, a listed name in every form, a mark, a number, a placeholder that is none
    "Laura kommt",
    "heute kommt Schnurbelwutz",
    "heute kommt Till",
    "Мика kommt",
    "Mika",
    "MIKAS Fest",
    "die Rose blüht",
    "Roses Fest",
    "Luna",
    "Kuchen_Garten",
    "KIND_0",
    "KIND_01",
    "KIND_1x",
    "xKIND_1",
    "Kind_1",
    "FREMD_1",
    "Kuchen @ Garten",
    "Kuchen # Garten",
    "Kuchen\tGarten",
    "Ku\u200bchen",
    "Ku\u0301chen",
    "🎉",
    "٣ Kuchen",
    "Nummer 12345",
    "Nummer 0171 2345678",
    "Nummer 0203 12 34 56",
    "Nummer 0203/12-34-56",
    "Nummer 1234",
    "Nummer 12 34 5",
    "Nummer 0171 2030 2031",
    "am 3.4.2019",
    "am 3. April 2019",
    "2019",
    "1.234.567,00",
]


@pytest.mark.parametrize("text", BAD)
def test_t27_what_the_filter_never_sends_is_stopped(text: str) -> None:
    assert not safe(text)


HOUSE, FRIEND = thing("Einrichtung", "Kita Sonnenschein"), person("Ina Garten", "Verwandte", "Oma")


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("der Sonnenschein", (HOUSE,)),
        ("die Kita Sonnenschein", (HOUSE,)),
        ("im Garten", (FRIEND,)),
        ("die Gärten", (person("Gärten"),)),
        ("mit Oma", (FRIEND,)),  # a nickname counts as a whole, also an ordinary word
        ("das Haus für Kinder", (thing("Einrichtung", "Haus für Kinder"),)),
        ("das Haus, für\nKinder", (thing("Einrichtung", "Haus für Kinder"),)),
        ("das Röschen", (person("Rose"),)),
        ("die Blumen", (thing("Tier", "Blume"),)),
        ("das Blümchen", (thing("Tier", "Blume"),)),
        ("KIND_1-garten", (FRIEND,)),
    ],
)
def test_t27_a_listed_name_that_is_an_ordinary_word_is_stopped(text: str, names: tuple[Name, ...]) -> None:
    assert not safe(text, names)
    assert safe(text.replace("Röschen", "Kleid"), ())  # null control: only the list stops it


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("die Kita im Garten", (HOUSE,)),
        ("Oma und die Familie", (person("Oma Erna", "Verwandte"), person("Familie Muster"))),
        ("ein Haus und Kinder", (thing("Einrichtung", "Haus für Kinder"),)),
        ("matschen in Kirchen mit solchen Schuhen", (person("Mats"), person("Kira"), person("Sol"))),
        ("mit der Bahn", (person("Anna von der Heide"),)),
    ],
)
def test_t27_the_harmless_part_of_a_name_may_leave(text: str, names: tuple[Name, ...]) -> None:
    assert safe(text, names)


def test_t18_a_confirmed_word_is_known_and_does_not_beat_a_listed_name() -> None:
    assert not safe("der Wutzel singt") and safe("der Wutzel singt", plain=("wutzel",))
    assert not safe("mit Mika", plain=("Mika",))


SHAPES: dict[str, Any] = {
    "no json": "KIND_1 kommt",
    "a list": ["Kuchen"],
    "one more field": {"Texte": ["Kuchen"], "Name": "Kuchen"},
    "no texts": {"Alter": {"KIND_1": 7}},
    "a text for the texts": {"Texte": "am"},
    "no text in the list": {"Texte": [7]},
    "a name with an age": {"Texte": ["Kuchen"], "Alter": {"Mika": 7}},
    "a year of birth as the age": {"Texte": ["Kuchen"], "Alter": {"KIND_1": 2019}},
    "a text as the age": {"Texte": ["Kuchen"], "Alter": {"KIND_1": "3.4.2019"}},
    "true as the age": {"Texte": ["Kuchen"], "Alter": {"KIND_1": True}},
    "a birthday with its year": {"Texte": ["Kuchen"], "Geburtstag": "03.04.2019"},
    "a gap in the numbers": {"Texte": {"1": "Kuchen", "3": "Laterne"}},
    "a name as the number": {"Texte": {"Mika": "Kuchen"}},
    "no day": {"Heute": None, "Texte": ["Kuchen"]},
    "the wrong weekday": {"Heute": "Montag, 22.12.2026", "Texte": ["Kuchen"]},
    "no real day": {"Heute": "Dienstag, 31.02.2027", "Texte": ["Kuchen"]},
    "a word behind the day": {"Heute": "Dienstag, 22.12.2026 Mika", "Texte": ["Kuchen"]},
    "a day of birth": {"Heute": "Mittwoch, 03.04.2019", "Texte": ["Kuchen"]},
    "a birthday in words": {"Texte": ["Kuchen"], "Geburtstag": "von Mika"},
}


@pytest.mark.parametrize("name", sorted(SHAPES))
def test_t27_any_other_shape_is_stopped(name: str) -> None:
    assert not claude._is_safe(body(SHAPES[name]), FAMILY, ())


def test_t27_the_two_fields_of_the_door_are_known_to_the_check() -> None:
    user = {"Texte": ["Kuchen"], "Alter": {"KIND_1": 7, "TIER_1": 0}, "Geburtstag": "03.04."}
    assert claude._is_safe(body(user), FAMILY, ())


def test_t27_a_second_message_or_no_message_is_stopped() -> None:
    one = json.loads(body({"Texte": ["Kuchen"]}))["messages"][0]
    assert claude._is_safe(json.dumps({"messages": [one]}).encode(), (), ())
    for messages in ([], [one, one], [one, {"role": "assistant", "content": "x"}]):
        assert not claude._is_safe(json.dumps({"messages": messages}).encode(), (), ())
    assert not claude._is_safe(b"", (), ()) and not claude._is_safe(b"\xff", (), ())


# ---- the check and the filter agree: nothing a whole filter builds is stopped ----------------------------------------

MORE = [
    *("Mai", "April", "MÄRZ", "2027", "27", "am 5. Mai 2027", "12.03.2027", "um 8:30", "15-17 Uhr", "125,00", "€"),
    *("Kita", "Sonnenschein", "Park", "Haus", "für", "Kinder", "Blume", "Blumen", "Blümchen", "Röschen", "von", "der"),
    *("Mikageburtstag", "Rosenkohl", "nur", "Nur", "KUCHEN", "Straße", "12", "4", "z. B.", "Sommer", "von", "Oma Erna"),
]
NAMES: list[tuple[Name, ...]] = [
    FAMILY,
    (HOUSE, thing("Praxis", "Zahnpraxis Mond"), thing("Ort", "Spielplatz am Park"), thing("Tier", "Blume")),
    (person("Anna von der Heide", "Elternteil"), person("Mai", "Kind"), thing("Einrichtung", "Haus für Kinder")),
    (person("Kira Sommer"), person("Mats"), person("Sol"), person("Jaan"), person("Rosemarie", "Kind", "Rosi")),
]


def test_nothing_that_a_whole_filter_builds_is_stopped() -> None:
    rng = random.Random(20261222)  # noqa: S311 - a fixed seed for a reproducible test, no secret
    sent, stopped = 0, []
    for n in range(8000):
        names, run = NAMES[n % 4], ("verstehen", "durchdenken")[n % 8 > 3]
        text = "".join(rng.choice(MIX + MORE) + rng.choice(GLUE) for _ in range(rng.randrange(1, 10)))
        value = send(text, "Kuchen", names=names, run=run, plain=("Wutzel",), birthday=(3, 4) if n % 8 > 5 else None)
        if isinstance(value, Filtered):
            sent += 1
            if not claude._is_safe(request_bytes(run, value, TODAY), names, ("Wutzel",)):
                stopped.append((text, value.texts))
    assert sent > 5000 and stopped[:5] == []


def exempt(word: str, art: str) -> bool:
    """Does the check let this part of a listed name leave alone?"""
    pattern = claude._name_forms([Name(art, f"Xaverius {word}", (), "", None)])
    return pattern is not None and pattern.fullmatch(word) is None


def test_the_check_lets_every_part_go_that_the_filter_lets_go() -> None:
    for word in sorted(privacy._PARTICLES | privacy._TITLES):
        assert exempt(word, "Person") and exempt(word, "Ort"), word
    assert all(exempt(word, "Person") for word in privacy._KIN)
    assert all(exempt(word, "Einrichtung") for word in privacy._GENERIC)
    compounds = ["kinderhaus", "jugendzentrum", "vereinsheim", "kindermedizin", "schulkind", "praxen", "vereinen"]
    assert [w for w in compounds if exempt(w, "Ort") != privacy._is_generic(w)] == []


def test_the_check_exempts_nothing_the_filter_does_not() -> None:
    """The lists of the check are not longer either, so a name part that the filter hides is a name for the check."""
    assert claude._NO_NAME == privacy._PARTICLES | privacy._TITLES
    assert claude._KIN == privacy._KIN
    small = {w for w in privacy._NO_SMALL_FORM if claude._NO_SMALL_NAME.fullmatch(w)}
    assert small == privacy._NO_SMALL_FORM


def test_ordinary_family_texts_pass_filter_and_check() -> None:
    texts = [
        "Mika braucht bis Freitag neue Gummistiefel in 28, bitte bei Rose nachfragen",
        "Laternenumzug am 11.11.2027 um 17:30 Uhr, jeder bringt eine Laterne mit.",
        "Elternabend: Bitte 12,50 € mitbringen und bis 15.01. bei Frau Koch abgeben!",
    ]
    for text in texts:
        value = send(text, names=(*FAMILY, HOUSE), today=TODAY)
        assert isinstance(value, Filtered)
        assert claude._is_safe(request_bytes("verstehen", value, TODAY), (*FAMILY, HOUSE), ())
