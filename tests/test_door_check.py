"""Part V2b: the last check on the finished bytes (`claude._is_safe`), on its own and against the filter.

The check must stop what the filter should never have let through, and must let everything through that a whole filter
builds. The second half is the drift test: both keep their own lists.
"""

import json
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from privacy_world import FAMILY, TODAY, person, send, thing
from test_privacy import GLUE, MIX, T6B, T8B

from moss import claude, privacy, words
from moss.claude import request_bytes
from moss.parse import _MONTH_NUMBER
from moss.privacy import Filtered, Name

RUN = "durchdenken"


def body(user: Any, run: str = RUN) -> bytes:
    """The finished bytes around a user text; a list of texts is numbered as the door does it."""
    if isinstance(user, dict) and isinstance(user.get("Texte"), list):
        user = user | {"Texte": {str(n): text for n, text in enumerate(user["Texte"], 1)}}
    if isinstance(user, dict):
        user = {"Heute": "Dienstag, 22.12.2026"} | user
    text = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False, separators=(",", ":"))
    head, tail = claude._FRAMES[run]
    return head + json.dumps(text, ensure_ascii=False).encode() + tail


def is_safe(raw: bytes, names: Any = FAMILY, plain: Any = (), run: str = RUN) -> bool:
    return claude._is_safe(raw, run, names, plain, TODAY)


def safe(text: str, names: Any = FAMILY, plain: Any = ()) -> bool:
    return is_safe(body({"Texte": ["Kuchen", text]}), names, plain)


GOOD = [
    *T6B,
    *T8B,
    "KIND_1-geburtstag und KIND_2",
    "KIND_1 2 kommt",
    "„Kuchen“ (bitte) & 3 % für 1.250,00 €",
    "Nur noch heute.\nNur Kuchen",
    "Oma und die Familie",
    "am 12.03.27 oder am 12/03/2027 um 15:30-16:45",
    "UNBEKANNT_1 UNBEKANNT_2",
    " ".join(f"KIND_{n}" for n in range(1, 13)),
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


@pytest.mark.parametrize(
    ("word", "name"),
    [
        ("Wutzelfest", person("Wutzel")),
        ("WUTZELFEST", person("Mika Wutzel")),
        ("Lieblingswutzel", thing("Tier", "Wutzel")),
        ("Goessmarfest", person("Gößmar")),
        ("Gößmarfest", person("Goessmar")),
        ("Schnuffifest", person("Mika", "Kind", "Schnuffi")),
        ("Röschenfest", person("Rose")),
        ("Annahmefest", person("Anna")),  # the price
    ],
)
def test_no_yes_opens_the_door_for_a_word_with_a_listed_name_in_it(word: str, name: Name) -> None:
    confirmed = claude._confirmed((word, "Theaterfest"), (name,))
    assert confirmed == {"theaterfest"}
    assert claude._confirmed((word, "Theaterfest"), ()) == {claude._plain(word), "theaterfest"}  # null control


def test_the_door_lets_the_yes_through_that_the_filter_lets_through() -> None:
    """Else one confirmed word would stop every request it stands in."""
    kira, house = person("Kira"), thing("Einrichtung", "Kita Haus am Wutzel")
    words = ("Kirchenfest", "Hausputzaktion", "Amselfest")
    assert claude._confirmed(words, (kira, house)) == {claude._plain(word) for word in words}


def test_the_door_asks_for_the_names_in_the_confirmed_words() -> None:
    """Through the finished bytes: the word alone is no listed name, only the rule about its inside stops it."""
    assert safe("das Wutzelfest", (), plain=("Wutzelfest",))
    assert not safe("das Wutzelfest", (person("Wutzel"),), plain=("Wutzelfest",))


SHAPES: dict[str, Any] = {
    "no json": "KIND_1 kommt",
    "a list": ["Kuchen"],
    "one more field": {"Texte": ["Kuchen"], "Name": "Kuchen"},
    "no texts": {"Alter": {"KIND_1": 7}},
    "a text for the texts": {"Texte": "am"},
    "no text in the list": {"Texte": [7]},
    "a name with an age": {"Texte": ["Kuchen"], "Alter": {"Mika": 7}},
    "a year of birth as the age": {"Texte": ["KIND_1"], "Alter": {"KIND_1": 2019}},
    "a text as the age": {"Texte": ["KIND_1"], "Alter": {"KIND_1": "3.4.2019"}},
    "true as the age": {"Texte": ["KIND_1"], "Alter": {"KIND_1": True}},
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
    assert not is_safe(body(SHAPES[name]))


def test_t27_the_two_fields_of_the_door_are_known_to_the_check() -> None:
    user = {"Texte": ["KIND_1 und TIER_1"], "Alter": {"KIND_1": 7, "TIER_1": 0}, "Geburtstag": "03.04."}
    assert is_safe(body(user))
    assert not is_safe(body(user | {"Texte": ["TIER_1"]}))  # an age of nobody in the texts
    for run in ("verstehen", "wochenausblick", "vorbereiten", "probe"):  # only one run may know a birthday
        assert not is_safe(body(user, run), run=run)
        assert is_safe(body({k: v for k, v in user.items() if k != "Geburtstag"}, run), run=run)


def test_t27_every_byte_around_the_user_text_is_fixed() -> None:
    good = body({"Texte": ["Kuchen"]})
    assert is_safe(good)
    head, tail = (len(part) for part in claude._FRAMES[RUN])
    fixed = [*range(head), *range(len(good) - tail, len(good))]
    assert [i for i in fixed if is_safe(good[:i] + bytes([good[i] ^ 1]) + good[i + 1 :])] == []
    assert not any(is_safe(raw) for raw in (b"", b"\xff", good[:-1], good + b" ", good[1:]))
    assert not is_safe(good, run="vorbereiten") and not is_safe(good, run="other")


def test_t27_the_user_text_has_one_spelling_in_the_bytes() -> None:
    """The outer half: the same text, written with an escape or a space, is another request."""
    good = body({"Texte": ["Kuchen für Oma"]})
    assert is_safe(good)
    for old, new in (("ü", "\\u00fc"), ("K", "\\u004b")):
        other = good.replace(old.encode(), new.encode(), 1)
        assert json.loads(other) == json.loads(good) and other != good
        assert not is_safe(other)
    head = len(claude._FRAMES[RUN][0])
    assert not is_safe(good[:head] + b" " + good[head:])


@pytest.mark.parametrize(
    "text",
    [
        '{"Heute":"Dienstag, 22.12.2026","Texte":{"1":"Mika"},"Texte":{"1":"Kuchen"}}',  # the parser keeps the last one
        '{"Heute":"Dienstag, 22.12.2026","Texte":{"1":"Mika","1":"Kuchen"}}',
        '{"Heute":"Dienstag, 22.12.2026", "Texte":{"1":"Kuchen"}}',
        '{"Heute":"Dienstag, 22.12.2026","Texte":{"1":"Ku\\u0063hen"}}',
    ],
)
def test_t27_nothing_hides_beside_the_parsed_values(text: str) -> None:
    assert not is_safe(body(text))


# ---- a stored date of birth, whatever the filter does ----------------------------------------------------------------

MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober"]
MONTH_NAMES += ["November", "Dezember"]


ORDINAL = {3: "dritt", 30: "dreißigst", 29: "neunundzwanzigst", 7: "siebt", 1: "erst"}
ORDINAL |= {4: "viert", 11: "elft", 2: "zweit", 10: "zehnt", 5: "fünft"}


def spellings(born: date) -> list[str]:
    """One date of birth in the ways a parent may type it, written out apart from the code."""
    d, m, y, name = born.day, born.month, born.year, MONTH_NAMES[born.month - 1]
    short = f"{y % 100:02}"
    numbers = [f"{d}.{m}.{y}", f"{d:02}.{m:02}.{y}", f"{d}.{m}.{short}", f"{d}. {m}. {y}", f"{d} {m} {y}"]
    numbers += [f"{d:02} {m:02} {short}", f"{d}/{m}/{y}", f"{d}/{m}", f"{d}-{m}-{y}", f"{d}-{m}", f"{d}.{m}."]
    numbers += [f"{d}.{m}", f"{d} . {m} .", f"{y}-{m:02}-{d:02}", f"{y}.{m}.{d}", f"{y} {m} {d}", f"{m}/{d}/{y}"]
    numbers += [
        f"{y}-{d:02}-{m:02}",
        f"{y + 5} {m} {d}",
        f"{m} {d} {y}",
        f"{d}.{m}.{y + 5}",
        f"{d}, {m}, {y}",
        f"{m:02}.{y}",
        f"{m}/{y}",
        f"{y}-{m:02}",
    ]
    words = [f"{d}. {name}", f"{d}.{name} {y}", f"{d} {name} {short}", f"{d}. {name[:3]}. {y}", f"{name} {d}"]
    words += [
        f"{name} {y}",
        f"{name} ’{short}",
        f"{name} {short}",
        f"{y} {name}",
        f"{y}, {d}. {name}",
        f"{name} {y}, {d}",
    ]
    words += [f"am {ORDINAL[d]}en {m}.", f"{d}. {ORDINAL[m]}en", f"{ORDINAL[d]}er {ORDINAL[m]}er"]
    return [*numbers, *words, *(w.upper() for w in words)]


BORN = [date(2019, 4, 3), date(2020, 11, 30), date(2021, 4, 3), date(2024, 2, 29), date(2025, 10, 7), date(2026, 5, 1)]


@pytest.mark.parametrize("born", BORN, ids=str)
def test_t27_a_stored_date_of_birth_is_stopped_in_every_spelling(born: date) -> None:
    child, other = (person("Mika", born=born),), (person("Mika", born=date(2018, 8, 18)),)
    texts = [t for form in spellings(born) for t in (form, f"Kuchen am {form}", f"Kuchen ({form}) bitte")]
    births = claude._births([born])
    assert [t for t in texts if safe(t, child)] == []
    assert [
        t for t in texts if not claude._tells_birth(claude._plain(t), births)
    ] == []  # this rule alone, not another one
    assert not safe("Kuchen am ersten ersten", (person("Mika", born=date(2019, 1, 1)),))
    assert safe(f"Kuchen am {born.day}.{born.month}.", other)  # null control: only the list stops it


def test_t27_the_date_of_birth_of_every_child_is_stopped() -> None:
    first, second = person("Mika", born=date(2019, 4, 3)), person("Ben", born=date(2022, 9, 17))
    for names in ((first, second), (second, first)):
        for form in ("3.4.", "4/2019", "17.9.", "9/2022"):
            assert not safe(f"Kuchen am {form}", names), form
    assert safe("Kuchen am 17.9.", (first,)) and safe("Kuchen am 3.4.", (second,))


BABY = (person("Mika", born=date(2026, 12, 5)),)  # born in the month of `TODAY`


@pytest.mark.parametrize(
    "text",
    [
        "am 24.12.2026 kommt Oma",
        "vom 23.12.2026 bis 6.1.2027",
        "Montag, 7. Dezember 2026",
        "vom 23. bis 27. Dezember 2026",
        "am 24.12.26",
        "am 24/12/2026",
        "am 24/12/26",
        "am 24 12 2026",
        "am 24. Dez. 2026",
        "am 24. Dezember 26.",
        "2026-12-24",
        "am 1.12.2026 und am 31.12.2026",
        "am dritten Dezember 2026",
        "am dritten zwölften 2026",
    ],
)
def test_t27_a_full_date_in_the_month_of_a_birth_may_leave(text: str) -> None:
    assert safe(text, BABY)


@pytest.mark.parametrize(
    "text",
    [
        "seit Dezember 2026",
        "seit 12.2026",
        "seit 12/2026",
        "seit 12/26",
        "seit 2026-12",
        "2026, Dezember",
        "seit Dezember 26.",
        "am 24.12.2026 und seit Dezember 2026",
        "am 24.12.2026, seit 12.2026",
        "am 5.12.2026",
        "am 5.12.",
        "am 24.12.2026 und am 5. Dezember",
        "2026-12-05",
    ],
)
def test_t27_a_month_of_birth_alone_and_the_day_itself_are_stopped(text: str) -> None:
    assert not safe(text, BABY)
    assert safe(text, (person("Mika", born=date(2018, 8, 18)),))  # null control: only the list stops it


def test_a_child_born_this_month_does_not_silence_the_family() -> None:
    rng = random.Random(20261222)  # noqa: S311 - a fixed seed for a reproducible test, no secret
    dates = ["24.12.2026", "am 23.12.2026", "7. Dezember 2026", "31.12.26", "2026-12-24", "vom 1.12. bis 24.12.2026"]
    sent, stopped = 0, []
    for _ in range(1500):
        text = " kommt Oma ".join(rng.sample(dates, 2)) + rng.choice(["", ". Kuchen", ", Park", " um 15 Uhr"])
        value = send(text, names=BABY)
        assert isinstance(value, Filtered), text
        sent += 1
        if not is_safe(request_bytes("verstehen", value, TODAY), BABY, run="verstehen"):
            stopped.append((text, value.texts))
    assert sent == 1500 and stopped[:3] == []


@pytest.mark.parametrize("day", [date(2024, 1, 1) + timedelta(days=n) for n in range(0, 366, 5)], ids=str)
def test_t27_the_spoken_date_of_birth_is_stopped(day: date) -> None:
    [ordinal] = [w for w, n in privacy._ORDINALS.items() if n == day.day and w.isascii()][:1] or [
        next(w for w, n in privacy._ORDINALS.items() if n == day.day)
    ]
    births = claude._births([day])
    for text in (f"am {ordinal}en {MONTH_NAMES[day.month - 1]}", f"{ordinal}er {MONTH_NAMES[day.month - 1]}"):
        assert claude._tells_birth(claude._plain(text), births), text


def test_the_check_knows_every_month_and_ordinal_of_the_filter() -> None:
    for name, number in _MONTH_NUMBER.items():
        assert re.fullmatch(claude._MONTHS[number - 1], claude._plain(name)), name
    for word, number in privacy._ORDINALS.items():
        assert claude._ORDINALS[number - 1] == claude._plain(word), word


@pytest.mark.parametrize(
    "text",
    [
        "von 3-4 Uhr",
        "um 3.04 Uhr",
        "um 15:03",
        "3, 4 Kinder",
        "3 oder 4 Kinder",
        "am 13.4.",
        "am 3.5.",
        "am 23. April",
        "3,40 €",
        "im April",
        "April und Mai",
        "am 4. Mai 2027",
    ],
)
def test_t27_what_is_no_stored_date_of_birth_may_leave(text: str) -> None:
    assert safe(text)


@pytest.mark.parametrize("text", ["12.5.2021", "12.5.21", "2021-05-12", "12 05 2024", "2024", "12.5.35", "5.2024"])
def test_t27_an_old_date_is_stopped_for_a_child_that_is_on_no_list(text: str) -> None:
    assert not safe(f"Kuchen am {text}", ())
    assert safe("Kuchen am 12.5.2027 oder 12.5.27", ())


@pytest.mark.parametrize("text", ["KIND_2", "KIND_1 KIND_3", "TELEFON_1712345678", "KIND_1 KENNNUMMER_2"])
def test_t27_a_placeholder_has_no_number_of_its_own(text: str) -> None:
    assert not safe(text) and safe("KIND_1 KIND_2 TELEFON_1")


# ---- the check and the filter agree: nothing a whole filter builds is stopped ----------------------------------------

MORE = [
    *("Mai", "April", "MÄRZ", "2027", "27", "am 5. Mai 2027", "12.03.2027", "um 8:30", "15-17 Uhr", "125,00", "€"),
    *("Kita", "Sonnenschein", "Park", "Haus", "für", "Kinder", "Blume", "Blumen", "Blümchen", "Röschen", "von", "der"),
    *("Mikageburtstag", "Rosenkohl", "nur", "Nur", "KUCHEN", "Straße", "12", "4", "z. B.", "Sommer", "von", "Oma Erna"),
    *("3.4.", "3.4", "3.4.2019", "03.04.27", "3-4 Kinder", "3-4 Uhr", "3.4 Uhr", "3, 4", "3", "am dritten"),
    *("April 2019", "dritten vierten", "3. April", "4/3", "2026", "1.12.2025", "21.12.2025", "31.12.2031", "2019"),
]
NAMES: list[tuple[Name, ...]] = [
    FAMILY,
    (HOUSE, thing("Praxis", "Zahnpraxis Mond"), thing("Ort", "Spielplatz am Park"), thing("Tier", "Blume")),
    (person("Anna von der Heide", "Elternteil"), person("Mai", "Kind"), thing("Einrichtung", "Haus für Kinder")),
    (person("Kira Sommer"), person("Mats"), person("Sol"), person("Jaan"), person("Rosemarie", "Kind", "Rosi")),
]


@pytest.mark.parametrize("part", range(4))  # 8000 texts, a quarter in each case for the time limit
def test_nothing_that_a_whole_filter_builds_is_stopped(part: int) -> None:
    rng = random.Random(20261222)  # noqa: S311 - a fixed seed for a reproducible test, no secret
    sent, stopped, glued = 0, [], 0
    chain = re.compile(r"[0-9]+(?:[^\w#]{1,8}[0-9]+){3}")  # two dates with no word between them
    for n in range(8000):
        names, run = NAMES[n % 4], ("verstehen", "durchdenken")[n % 8 > 3]
        text = "".join(rng.choice(MIX + MORE) + rng.choice(GLUE) for _ in range(rng.randrange(1, 10)))
        if n // 2000 != part:
            continue
        value = send(text, "Kuchen", names=names, run=run, plain=("Wutzel",), birthday=(3, 4) if n % 8 > 5 else None)
        if isinstance(value, Filtered):
            sent += 1
            if not is_safe(request_bytes(run, value, TODAY), names, ("Wutzel",), run):
                rest = [claude._TIME.sub("#", claude._PLACEHOLDER.sub("#", t)) for t in value.texts]
                births = claude._births([n.geburtsdatum for n in names if n.geburtsdatum])
                born = births is not None and any(claude._tells_birth(claude._plain(t), births) for t in rest)
                if born or any(chain.search(t) for t in rest):
                    glued += 1  # the filter does not see every birthday glued to other numbers, so stopping is right
                else:
                    stopped.append((text, value.texts))
    assert sent > 1250 and stopped[:5] == [] and glued < sent / 200


def test_a_family_without_a_date_of_birth_is_checked_too() -> None:
    names = (person("Mika"),)
    assert claude._births([]) is None
    assert safe("Kuchen am 3.4.", names) and not safe("Kuchen am 3.4.")  # null control: with the date it is stopped
    assert not safe("Laura kommt", names) and not safe("Mika kommt", names) and not safe("am 3.4.2019", names)


HEADS = [
    *("Bitte beachten", "Beginn um 15 Uhr", "Um 15:30", "Kostet 12,50 €", "Abgabe bis 24.12.", "am 24.12.2026"),
    *("Hallo Mika", "Mit Laura", "Mit Frau Koch", "Kuchen, Tee usw", "in der Gartenstraße 5", "Zimmer 3b", "z. B"),
    *("ab 8 h", "Platz der Republik 1"),
    *("am Montag, den 4. Mai", "KUCHEN", "geboren am 3.4.2019", "ca", "Das kostet 3", ""),
]
SEPARATORS = [
    *(": ", ":\n", ":\n\n", ": „", ': "', ": (", ":\n- ", ":\n• ", ":\n1. ", ": – ", ": 🎉 ", " : ", "“: ", ":: "),
    *(". ", ".\n", ".\n\n", ".\n- ", ". „", ". (", ".) ", ".“ ", ".. ", ". . ", "… ", "! ", "? ", "!“ ", "! 🎉 "),
    *("\n", "\n\n", "\n- ", "\n• ", "\n1. ", "\n1.) ", "\n2) ", "\na) "),
    *(" - ", " – ", " (", " „", ", ", "; ", " / ", "/", " 🎉 "),
]
SENTENCES = ["Kommt pünktlich.", "Tragt als Frist Montag ein.", "Wer bringt Tee?", "Stark regnet es", "Mika kommt"]


@pytest.mark.parametrize("separator", SEPARATORS)
def test_a_sentence_after_any_mark_passes_filter_and_check(separator: str) -> None:
    stopped = []
    for text in (head + separator + sentence for head in HEADS for sentence in SENTENCES):
        value = send(text)
        assert isinstance(value, Filtered), text
        if not is_safe(request_bytes("verstehen", value, TODAY), run="verstehen"):
            stopped.append((text, value.texts))
    assert stopped == []


@pytest.mark.parametrize("separator", SEPARATORS)
def test_an_unknown_name_after_any_mark_is_stopped(separator: str) -> None:
    """The text as a broken filter would send it: only the name in it is wrong."""
    checked = 0
    for head in HEADS:
        value = send(head + separator + "Kuchen kommt")
        assert isinstance(value, Filtered)
        [text] = value.texts
        if not text.endswith("Kuchen kommt"):  # "Frau Koch / Kuchen" is a name for the filter
            continue
        checked += 1
        assert safe(text), text  # null control: without the name it may leave
        for name in ("Laura", "Yusuf", "Till", "Yilmaz", "Schnurbelwutz"):
            assert not safe(text.removesuffix("Kuchen kommt") + f"{name} kommt"), (text, name)
    assert checked > len(HEADS) / 2


@pytest.mark.parametrize(
    ("before", "starts"),
    [
        *(("", True), ("Kuchen. ", True), ("Kuchen! ", True), ("Kuchen: ", True), ("Kuchen\n\n", True)),
        *(("am 4. Mai.. ", True), ("am 24.12.: ", True), ("heute ", False), ("Kuchen\n", False), ("Kuchen, ", False)),
        *(("usw. ", False), ("am 24.12. ", False), ("um 15. ", False), ("Kuchen:\n\n1. ", False), ("Kuchen (", False)),
        ("Kuchen:", False),
    ],
)
def test_where_a_sentence_starts_is_one_rule(before: str, starts: bool) -> None:
    names = (person("Mai"),)  # with this name the filter writes "4. Mai" as "4.5."
    value = send(before + "Kommt pünktlich", names=names)
    assert isinstance(value, Filtered)
    [text] = value.texts
    assert ("Kommt" in text, safe(text.replace("UNBEKANNT_1", "Kommt"), names)) == (starts, starts)


def test_after_a_colon_no_name_of_the_lists_passes_that_the_filter_hides() -> None:
    """A surname that is a small word too ("Stark") counts there as the name, as in the filter."""
    folder = Path(words.__file__).parent / "wordlists"
    lists = [(folder / name).read_text(encoding="utf-8").split() for name in ("removed.txt", "surnames.txt")]
    names = sorted({word.capitalize() for found in lists for word in found if word.isalpha()})
    unknown = [name for name in names if not words.is_known(name, False)]
    assert len(unknown) > 1000 and "Stark" in unknown
    passed = [n for n in unknown if claude._is_safe_text(f"Hinweis: {n} kommt", None, None, frozenset(), TODAY)]
    for name in passed:  # "Gern", "Raus": the lists count them as ordinary words
        value = send(f"Hinweis: {name} kommt")
        assert isinstance(value, Filtered) and name in value.texts[0], name
    assert "Gern" in passed and len(passed) < 10


def test_a_wrong_shared_rule_opens_no_surname_in_mid_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check takes the rule from the filter, but believes a start only where it sees a mark itself."""
    lines = (Path(words.__file__).parent / "wordlists" / "surnames.txt").read_text(encoding="utf-8").split()
    names = sorted({w.capitalize() for w in lines if w.isalpha()})
    both = [n for n in names if words.is_known(n, True) and not words.is_known(n, False)]  # small words too
    assert len(both) > 500 and "Stark" in both
    for module in (privacy, claude):
        monkeypatch.setattr(module, "_starts_sentence", lambda *a: True)
    shown = 0
    for name in both[::10] + ["Stark"]:
        value = send(f"heute kommt {name}")
        shown += isinstance(value, Filtered) and name in value.texts[0]
        for text in ("heute kommt {}", "Kuchen mit {}", "Termin bei {} um 15 Uhr", "Kuchen, {} kommt", "Kuchen ({})"):
            assert not safe(text.format(name)), (text, name)
    assert shown > 50  # null control: the filter does show them now
    assert safe("Kuchen. Stark regnet es") and safe("Stark regnet es")


def test_the_look_back_for_a_date_is_short(monkeypatch: pytest.MonkeyPatch) -> None:
    looks: list[int] = []
    real = claude._DATE_BEFORE

    class Counted:
        def search(self, text: str, start: int = 0, end: int = sys.maxsize) -> object:
            looks.append(min(end, len(text)) - start)
            return real.search(text, start, end)

    monkeypatch.setattr(claude, "_DATE_BEFORE", Counted())
    text = "1.1. " * 800
    claude._is_safe_text(text, None, None, frozenset(), TODAY)
    assert 0 < len(looks) <= 1600 and max(looks) <= 6


@pytest.mark.parametrize(
    "text",
    [
        *("Turnen um 15.30 h", "ab 8 h. Kommt pünktlich", "um 8h: Kommt pünktlich", "von 15 bis 17 h, dann Kuchen"),
        *("Punkt 3: 15.30 h Turnen", "1.) 15.30 h Turnen\n2.) 16.30 h Kuchen", "von 15-17 h", "um 8:15 h!"),
    ],
)
def test_the_h_of_a_time_passes_filter_and_check(text: str) -> None:
    value = send(text)
    assert isinstance(value, Filtered) and value.texts == (text,)
    assert is_safe(request_bytes("verstehen", value, TODAY), run="verstehen")


@pytest.mark.parametrize(
    "text",
    [
        *("h kommt", "um 99 h", "Kuchen 123 h", "Kuchen h 8", "8 Kinder h", "um 15.30 H", "um 8 x", "um 8 h Laura"),
        *("um 8 h. h", "um 8 h Kommt"),
    ],
)
def test_a_letter_that_is_no_hour_is_stopped(text: str) -> None:
    assert not safe(text)


HOUSES = [
    *("Wir wohnen Lange Straße 7h", "Hauptstraße 7h", "Hauptstr. 7h", "Schillerweg 12h", "Lindenallee 7h, 2. Stock"),
    *("Hauptstraße, 7h", "Hauptstraße\n7h", "Hauptstraße: 7h", "hauptstraße 7h", "lange strasse 7h", "hauptstr 7h"),
    *("Hauptstraße Nr. 7h", "Hauptstraße, Hausnummer 7h", "Hauptstraße 7-9h", "um 15h Hauptstraße 7h"),
    # every form of a street that the filter knows
    *(
        f"{street} {number}"
        for number in ("7h", "7 h")
        for street in (
            *(
                "Gartenstraße",
                "Berliner Ring",
                "Alter Markt",
                "breiter weg",
                "Alte Allee",
                "Lange Reihe",
                "Lange Zeile",
            ),
            *("Prinz Heinrich Straße", "König Ludwig Allee", "Pfarrer Kneller Gasse", "Sankt Peter Weg"),
            *("Garten-Weg", "Rosen-Tal-Straße", "Glühwein-Markt", "Anna-Zeile", "Kneller–Gasse"),
            *("Straße der Jugend", "Allee der Kosmonauten", "Platz der Republik", "Platz der Deutschen Einheit"),
            *(
                "platz der republik",
                "Weg von der Wiese",
                "Straße der Jugend,",
                "Straße der Jugend\n",
                "Hof der Schule Nr.",
            ),
            *("Straße des 17. Juni", "Straße des dritten Oktober", "Lange Straße Haus", "Hausnummer"),
        )
    ),
    *(
        "7h Lange Straße",
        "7 h Lange Straße",
        "Nr. 7h, Lange Straße",
        "Haus 7 h, Lange Straße",
        "Nr. 7h in der Alten Gasse",
    ),
    *("7h Garten-Weg", "7 h, Prinz Heinrich Straße"),
    # found by a gate; and streets without a street word
    *(
        "Hauptstraße Hausnr. 7h",
        "Hauptstraße, Hausnr. 7 h",
        "Hauptstraße No. 7h",
        "Weg zur Mühle 7h",
        "Straße am Wald 7h",
    ),
    *("Platz der Republik 7 bis 9h", "Platz der Republik 7h bis 9h", "von der Hauptstraße 7 bis 9h"),
    *("Am Anger 7h", "Im Winkel 7 h", "An der Linde 7h", "Auf dem Sand 7h", "Zum Kreuz 7h", "am anger 7 h"),
    *(
        "Unter den Linden 7h",
        "Lange Straße, im Haus 7h",
        "Am Langen Morgen 7h",
        "am langen morgen 7h",
        "Zum Langen Morgen 7 h",
    ),
    *(
        "Straße 17. Juni 7h",
        "Str. d. 17. Juni 7h",
        "Platz vom 17. Juni 7 h",
        "Weg der Nacht 7h",
        *("Wir wohnen Zehn Morgen 7h", "Wir wohnen Sieben Morgen 7h", "Wir wohnen Lange Morgen 7h"),
        *("Adresse: Im Morgen 7h", "Adresse: In den Morgen 7h", "Adresse: Am alten langen Morgen 7h"),
        *("Wir wohnen Alter Sonntag 7h", "Wir wohnen Straße am Abend 7h", "Langer Morgen 7h", "Hauptstraße, heute 7h"),
        *("Am Anger ca. 7h", "Hauptstraße etwa 7h"),
    ),
    *("Lange Straße 7 h", "Hauptstraße, Nr. 7 h", "hauptstraße 7 h", "Hauptstraße\n7 h", "Schulhof 7 h"),
]


@pytest.mark.parametrize("text", HOUSES)
def test_a_house_number_with_the_letter_h_is_no_hour(text: str) -> None:
    """The text may be sent only with the street hidden, and the filter does not hide it: so it is not sent at all."""
    assert not safe(text)
    value = send(text)
    assert isinstance(value, Filtered)
    assert not is_safe(request_bytes("verstehen", value, TODAY), run="verstehen")
    other = send(re.sub(r"7h bis 9h|(?:7-9|7 bis 9|7|12) ?h", "15.30 h", text))
    assert isinstance(other, Filtered)  # null control: a time with minutes there may leave
    assert is_safe(request_bytes("verstehen", other, TODAY), run="verstehen")


@pytest.mark.parametrize(
    "text",
    [
        *(
            "Turnen 15.30 h",
            "Hauptstraße 15.30h",
            "15.30 h Lange Straße",
            "Straße des 17. Juni 15.30 h",
            "15:30h Turnen",
        ),
        *("Turnen 15.30 bis 17h", "Turnen 15.30-17 h", "Turnen 15 Uhr bis 17h", "Kuchen, 15.30-17.30h"),
        *("am Freitag 15.30h", "Turnen morgen 15.30 h"),
        *("um 15h Lange Straße", "Hauptstraße um 15h", "Am Anger um 7h", "Hof der Schule um 15 h", "Um 15h Turnen"),
        *("Platz der Republik ab 15 h", "Turnen bis 17h", "Kommt gegen 15h", "offen seit 9 h", "ab 15h bis 17h"),
        *("von 15 bis 17h", "von 15h bis 17h", "Turnen von 15-17 h", "zwischen 15 und 17h", "um 15 oder 16h"),
        *("am Freitag um 15h Turnen", "Turnen morgen ab 15h"),
        *(
            "Wir sind um ca. 15h da",
            "um ca 15 h",
            "ab etwa 19h",
            "gegen circa 18h",
            "bis ungefähr 17h",
            "Am Anger um ca. 7h",
        ),
        # a day at the start of the text, of a sentence, or of a line behind a finished one
        *("Montag 15h", "montag 15 h", "Freitag 15h Turnen", "Fr, 15h", "Mo. 15h Turnen", "Mo 15h", "Montag 10-12h"),
        *("Montags 15h", "Samstagabend 18h", "Ostermontag 11h", "Morgen 15h Turnen", "heute 15h", "übermorgen 15h"),
        *(
            "Abends 19h",
            "Heiligabend 15h",
            "24. Dezember 15h",
            "24.12. 15 h",
            "24.12.2026 15h",
            "24.12. 10-12h Flohmarkt",
        ),
        # a run of days and parts of the day
        *("heute Abend 19h", "morgen früh 7h", "Freitag Abend 19h", "Freitag, morgens 8h", "Mo Abend 19 h"),
        *("Wir feiern! Morgen Nachmittag 15h", "heute, Freitag, abends 19h", "Termine:\nMontag früh 8-10h"),
        *("Wir feiern! Montag 15h", "Kommt Mama? Morgen 15h", "Wir backen Kuchen. Freitag 15h Turnen"),
        *(
            "Wir feiern!\nMontag 15h",
            "Termine:\nMontag 15h Turnen",
            "Turnen\n\nMontag 15h",
            "Wir backen Kuchen.\nFr 15h",
        ),
    ],
)
def test_an_h_is_an_hour_where_the_text_says_so(text: str) -> None:
    value = send(text, names=(HOUSE,))
    assert isinstance(value, Filtered) and value.texts == (text,)
    assert is_safe(request_bytes("verstehen", value, TODAY), (HOUSE,), run="verstehen")


def test_a_hidden_date_is_a_day_too() -> None:
    value = send("3.4. 15h Turnen. Kuchen!")
    assert isinstance(value, Filtered) and value.texts[0].startswith("DATUM_1 15h")
    assert is_safe(request_bytes("verstehen", value, TODAY), run="verstehen")
    assert safe("Kuchen für KIND_1. Montag 15h")  # a name may end a sentence
    for text in (
        "KIND_1 15h",
        "am DATUM_1 15h",
        "Straße des DATUM_1 7h",
        "Straße DATUM_1 7h",
        "UNBEKANNT_1. Montag 7h",
    ):
        assert not safe(text), text


DAYS = [
    *("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonnabend", "Sonntag", "Sonntagabend"),
    *("Morgen", "Vormittag", "Mittag", "Nachmittag", "Abend", "Heiligabend", "Silvester", "Wochenende", "Feiertag"),
    *("heute", "gestern", "morgen", "übermorgen", "früh", "morgens", "mittags", "nachmittags", "abends", "nachts"),
    *("Mo", "Mo.", "Di", "Fr", "So", "17. Juni", "17.6.", "17.6.2027"),
]
FRONTS = [
    *("am {}", "Am {}", "im {}", "zum {}", "der {}", "in der {}", "des {}", "in den {}", "am alten langen {}"),
    *("alter {}", "lange {}", "Wir wohnen Alter {}", "zehn {}", "Wir wohnen sieben {}", "Straße {}", "Straße am {}"),
    *("Turnen {}", "Turnen am {}", "Kuchen, {}", "Adresse: {}", "Kuchen: am {}", "- {}", "1. {}", "Kuchen ({}"),
    *(
        "Str. {}",
        "Kuchen usw. {}",
        "Kuchen inkl. {}",
        "Nr. {}",
        "ca. {}",
        "z. B. {}",
        "Lange Straße. {}",
        "Zimmer 3. {}",
        "Alter Sonntag {}",
        "Am Abend {}",
        "Montag und {}",
        "Montag - {}",
        "Montag Dienstag Mittwoch {}",
        "3.7. {}",
        "Kuchen... {}",
    ),
    # the end of a line that goes on
    *("Straße des\n{}", "Wir wohnen zehn\n{}", "Am langen\n{}", "Straße\n{}", "Str.\n{}", "Straße,\n{}"),
]


@pytest.mark.parametrize("front", FRONTS)
def test_a_day_in_the_middle_makes_no_hour(front: str) -> None:
    for day in DAYS:
        text = f"{front.format(day)} 7h"
        assert not safe(text), text
        value = send(text)
        assert isinstance(value, Filtered)
        assert not is_safe(request_bytes("verstehen", value, TODAY), run="verstehen"), text
    value = send(f"{front.format('Montag')} 7.30 h")  # null control: only the bare "h" is the reason
    assert isinstance(value, Filtered)
    assert is_safe(request_bytes("verstehen", value, TODAY), run="verstehen")


@pytest.mark.parametrize(
    "text",
    [
        *("Turnen 15h", "Turnen 15 h", "Schulhof 15h", "Bahnhof 15 h", "Kita 15h", "15h Spielplatz", "Kuchen, 15-17h"),
        *(
            "Turnen 15 bis 17h",
            "8h Turnen",
            "von 15h",
            "Turnen 15 bis 17.30h",
            "zwischen 15h",
            "Turnen und 17h",
            "Turnen 15 und 17.30h",
        ),
        *(
            "um 15h Turnen 16h",
            "Montag Turnen 15h",
            "Turnen Freitag 15h",
            "am Freitag 15h",
            "am Freitag Abend 19h",
            "Turnen morgen Abend 19h",
            "Freitag Turnen abends 19h",
            "Freitag 3.7. 15h",
            "Freitag, den 3.7. 15h",
            "Turnen morgen 15h",
            "Turnen ca. 15h",
            "Turnen 7 bis ca. 9h",
            "Montag ca. 15h",
            "Elternabend 19h",
            "Turnen Montag\n15h",
            "Turnen 3, bis 17h",
            "am Montag 3 Kinder 15h",
        ),
    ],
)
def test_a_bare_h_without_a_sign_of_time_is_stopped(text: str) -> None:
    assert not safe(text)
    assert safe(re.sub(r"\s?h\b", " Uhr", text))  # null control: only the "h" is the reason


@pytest.mark.parametrize("house", ["Haus Nr. {}", "Haus-Nr. {}", "Haus No. {}", "Haus, Nummer {}", "Haus Hausnr. {}"])
@pytest.mark.parametrize("street", ["Hauptstraße", "Lange Straße", "alte gasse", "Berliner Ring,", "Alter Markt"])
def test_a_street_and_a_word_for_a_house_and_a_number_are_an_address(street: str, house: str) -> None:
    text = f"{street} {house.format(7)}"
    assert not safe(text)
    value = send(text)
    assert isinstance(value, Filtered)
    # either the filter hides it or the door stops it
    hidden = "ADRESSE_1" in value.texts[0]
    assert hidden or not is_safe(request_bytes("verstehen", value, TODAY), run="verstehen")


def test_a_word_for_a_house_without_a_street_or_a_number_may_leave() -> None:
    for text in (
        *("Haus Nr. 7", "Lange Straße, Treffen im Haus", "Haus Nummer 3 basteln", "Lange Straße Haus um 15 Uhr"),
        *("Spielplatz Haus 15 Uhr", "Lange Straße Haus Tee 7", "Schulhof: Haus aus Holz, 3 Kinder"),
    ):
        assert safe(text), text


def test_ordinary_texts_with_the_words_of_a_street_pass_filter_and_check() -> None:
    texts = [
        *("Treffen Platz der Republik 1. Kommt pünktlich.", "Straße des 17. Juni 135: Bringt Kuchen mit"),
        *("Weg der Besserung 5 Tage", "Platz der Kinder 3 Uhr", "Hof der Schule, 3 Kinder", "1 Kita-Platz"),
        *("Bei Mika Lange Straße 5", "3 Glühwein-Markt", "10 Uhr–Gartenstraße 3", "Alte Gasse 4, 15.30 h Turnen"),
    ]
    stopped = []
    for text in texts:
        value = send(text)
        assert isinstance(value, Filtered), text
        if not is_safe(request_bytes("verstehen", value, TODAY), run="verstehen"):
            stopped.append((text, value.texts))
    assert stopped == []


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
        assert is_safe(request_bytes("verstehen", value, TODAY), (*FAMILY, HOUSE), run="verstehen")
