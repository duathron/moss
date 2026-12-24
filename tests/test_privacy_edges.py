"""Part V1b, fix round 1: the classes that the two close gates found open, each with its null control.

Most tests run with a vocabulary that knows every word: what is hidden here is hidden by a rule, not by luck.
"""

import re
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date
from hashlib import sha256
from itertools import count, pairwise, product
from typing import Any

import pytest
from privacy_world import FAMILY, MIKA, out, person, piece, plain_part, reason, send, thing, visible
from privacy_world import install as install_words

from moss import privacy, words
from moss.privacy import Filtered, Name, NotSent


@pytest.fixture(autouse=True)
def _every_word_is_known(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    install_words(monkeypatch, lambda word, start: True)
    yield


def digits(text: str) -> list[str]:
    return re.findall(r"[0-9]+", plain_part(text))


# ---- 1: exceptions of the health list ---------------------------------------------------------------------------


def list_lines() -> tuple[list[str], list[str]]:
    lines = [e for e in privacy.HEALTH_FILE.read_text(encoding="utf-8").splitlines() if e and e[0] != "#"]
    return [e[1:] for e in lines if e[0] == "!"], [e for e in lines if e[0] != "!"]


ROOT = re.compile(r"(?:aus|be|ge|ausge)?(?:schwarz|harz|quarz|schimpf|glimpf|maerz|satt|glatt)(?P<rest>[a-z]*)")


# signed by the coordinator: here the health word starts or ends the word, and the whole word is harmless all the same
ACCEPTED = {"medizinball", "medizinballs", "medizinbaelle", "medizinbaellen", "reisefieber", "lampenfieber"}
# verb forms and the figures of December, where the health word only arises between stem and ending ("hattest")
ACCEPTED |= set(
    """hattest vorhattest anhattest mithattest dahattest chattest
    gestattest erstattest aufhoertest zuhoertest unterbrechen unterbrochen
    nikolaeuse nikolaeusen schokonikolaeuse schokonikolaeusen
    schokoladennikolaeuse schokoladennikolaeusen merkur
    graffitis schlafanzug schlafanzuege verschieben verschiebung schultuete schultueten schnitzeljagd beratungstermin
    beratungstermine beschimpfung rueckenteil rueckenteile""".split()  # also for what is close to them (part filter-3)
)
# toys, food and craft: all of the word is known and harmless
ACCEPTED |= set(
    """arztkoffer arztkoffers arztkostuem arztkostueme tierarztkoffer blutorange blutorangen blutwurst blutbuche
    kunstblut gipsabdruck gipsabdruecke spuelmaschinentabletten geschirrspueltabletten""".split()
)


def unsound(normal: list[str], entries: list[str]) -> list[str]:
    """The normal words that are no harmless root with a harmless rest: a health word would be swallowed."""
    found = []
    for word in map(privacy._fold, normal):
        if word in ACCEPTED:
            continue
        shape = ROOT.fullmatch(word)
        cores = [privacy._fold(e.strip("*")) for e in entries]
        alone = any(word.startswith(c) or word.endswith(c) for c in cores)
        if shape is None or alone or any(c in shape["rest"] for c in cores):
            found.append(word)
    return found


def test_no_normal_word_of_the_list_is_or_holds_a_health_word_of_its_own() -> None:
    normal, entries = list_lines()
    assert normal and all(word.isalpha() for word in normal)
    assert unsound(normal, entries) == []


def test_null_control_a_wrong_normal_word_is_seen() -> None:
    _, entries = list_lines()
    wrong = ["facharzt", "auffrischimpfung", "praxisattest", "altersvorsorge", "harzarzt", "schwarzarztbesuch"]
    assert unsound(wrong, entries) == wrong


def test_a_normal_word_never_swallows_a_neighbour() -> None:
    normal, entries = list_lines()
    for word in normal:
        assert not privacy.is_health(word, ())
        assert privacy.is_health(f"{word} Arzt", ()) and privacy.is_health(f"{word}arzt", ())
        assert privacy.is_health(f"Impf-{word}", ()) and privacy.is_health(f"impf{word}", ())
    for entry in entries:
        assert privacy.is_health(entry.strip("*"), ()), entry


SWALLOWED = ["Facharzt", "Facharzttermin", "Facharztbesuch", "Auffrischimpfung", "Allergenausweis", "Praxisattest"]
SWALLOWED += ["Schwimmattest", "Teamärztin", "Augenfacharzt", "Fach-\narzt"]


@pytest.mark.parametrize("text", SWALLOWED)
def test_a_health_word_that_holds_a_normal_word_is_health(text: str) -> None:
    assert reason(send(f"{text} am Montag")) == "health"


@pytest.mark.parametrize("word", ["Medizinball", "Medizinbälle", "Reisefieber", "Lampenfieber"])
def test_an_accepted_word_is_sent_but_not_its_neighbours(word: str) -> None:
    assert isinstance(send(f"{word} am Montag"), Filtered)
    for text in (f"{word} und Fieber", f"{word}arzt", f"{word}medizin", "Medizin", "Fieber", "Medizinballfieber"):
        assert reason(send(text)) == "health"


@pytest.mark.parametrize(
    "text",
    ["Du hattest doch gesagt, dass es passt", "was du vorhattest", "Chattest du noch", "Bitte nicht unterbrechen"]
    + ["Schokonikoläuse kaufen", "wenn du zuhörtest"],
)
def test_a_verb_form_that_only_looks_like_a_health_word_is_sent(text: str) -> None:
    assert isinstance(send(text), Filtered)


@pytest.mark.parametrize(
    "text",
    ["Attest", "Attests", "Atteste", "Krankenattest", "Praxisattest", "du hattest das Attest", "Hattest-Attest"]
    + ["Hörtest", "Gehörtest", "Läuse", "Kopfläuse", "Erbrechen", "Zahn zerbrochen", "Kur", "Wurmkur"],
)
def test_the_health_word_itself_stays_health(text: str) -> None:
    assert reason(send(text)) == "health"


def test_null_control_exceptions_inside_words_lose_them(monkeypatch: pytest.MonkeyPatch) -> None:
    real = privacy._fold
    monkeypatch.setattr(privacy, "_fold", lambda t: re.sub("harzt|schimpf", "#", real(t)))
    assert not privacy.is_health("Facharzt", ()) and not privacy.is_health("Auffrischimpfung", ())


# ---- 2: compounds and missing health words ----------------------------------------------------------------------

HEALTH = """Platzwunde|Schürfwunde|offene Wunden|Blinddarm|Folgerezept|Zinksalbe|Wundsalbe|Lesebrille|Brille|Gipsarm
gespuckt|er spuckt|Würmer|Epipen|Mandeln raus|HNO|Ergo|Logo Dienstag|Zahnklammer|SPZ|Frühförderung|Ben-u-ron|Benuron
Otriven
Fäden ziehen|Dr. Huber Dienstag 10 Uhr|Doktor Montag|Dr. Huber am 12.03.|Termin beim Doc|Rehasport|Nasenbluten
Bluterguss
Leistenbruch|Kinderpraxis|Check-up|Antibabypille|Hautausschlag|Brustkrebs|Kontaktlinsen|Hörsturz
Gehirnerschütterung"""
HARMLESS = """Schwarztee|bitte nicht schimpfen|Harztour|der Schrank|Kuchenrezept|Uhr 7|Herr Dr. Sommer kommt
Mika sucht Schuhe
Sonnenbrille|Reisefieber|Schwimmbrille|Salbei|Tambourin|Wunder|Stunden|verschwunden|Darmstadt|Magenta|Käserezept
schwarze Schuhe
Mandeln kaufen|Haarspange|trotz Regen|Gesicht|Montag 10 Uhr"""


@pytest.mark.parametrize("text", re.split(r"[|\n]", HEALTH))
def test_health_groups_are_never_sent(text: str) -> None:
    assert reason(send(text)) == "health"


@pytest.mark.parametrize("text", re.split(r"[|\n]", HARMLESS))
def test_normal_words_near_the_groups_are_sent(text: str) -> None:
    assert isinstance(send(text), Filtered)


def test_null_control_whole_words_only_lose_the_compounds(monkeypatch: pytest.MonkeyPatch) -> None:
    normal, health = privacy._health_list()
    monkeypatch.setattr(privacy, "_health_list", lambda: (normal, tuple(f" {h.strip()} " for h in health)))
    assert all(not privacy.is_health(t, ()) for t in ("Platzwunde", "Zinksalbe", "Kinderpraxis"))
    monkeypatch.setattr(privacy, "_doctor_visit", lambda words: False)
    assert not privacy.is_health("Dr. Huber Dienstag 10 Uhr", ())


# ---- 3: the way back --------------------------------------------------------------------------------------------


def back(reply: str, text: str = "Mika Muster kommt") -> tuple[str, ...] | None:
    result = send(text, names=(person("Mika Muster"),))
    assert isinstance(result, Filtered)
    return privacy.restore(result, [(reply, 500)])


LINKS = """https://KIND_1.evil.example|http://KIND_1|KIND_1.evil.com|www.KIND_1|https://KIND_1-x.evil.com/a|KIND_1.de
mailto:KIND_1|192.168.0.1/KIND_1|evil.Shop/x|evil.рф/x|evil.xn--p1ai|tel:+49 171 2345678|tel:0171|signal.me
evil.KIND_1
KIND_1:KIND_1|javascript:alert|geo:-51.1|evil。com|evil．com|ｈｔｔｐｓ://x|//KIND_1|KIND_1.KIND_1|WWW.KIND_1|1.de
sms:KIND_1"""
NEAR = """KIND: 1|KIND(1)|KIND.1|KIND #1|KIND_1ß|KIND_1ä|KIND 1|KIND-1|KIND1|Kind1|kind-1|KIND\u00a01|KIND ١|KIND_1_
ÄKIND_1"""
FINE = """Die Kita 8 Uhr|In der Schule 8 Uhr|in die Schule 2027|ein Kind 7 Jahre|Person 2 Gläser|um 10:30 Uhr
z.B. um 8 Uhr
Hinweis: KIND_1 kommt|(KIND_1). Dann Kuchen|Erzieher:innen und KIND_1|am 12.03.2027|KIND_1-Kuchen|usw. und so
1.250,00 Euro"""


@pytest.mark.parametrize("reply", re.split(r"[|\n]", LINKS))
def test_a_reply_never_holds_a_link_or_an_address(reply: str) -> None:
    assert back(reply) is None
    assert back(f"siehe {reply} bitte") is None


@pytest.mark.parametrize("reply", re.split(r"[|\n]", NEAR))
def test_a_near_form_of_a_placeholder_is_invalid(reply: str) -> None:
    assert back(f"mit {reply} bitte") is None


@pytest.mark.parametrize("reply", re.split(r"[|\n]", FINE))
def test_ordinary_german_comes_back(reply: str) -> None:
    assert back(reply) == (reply.replace("KIND_1", "Mika Muster"),)


def test_odd_spaces_come_back_as_spaces() -> None:
    assert back("5\u00a0€ und 5\u202f€\tfür KIND_1\r\nja") == ("5 € und 5 € für Mika Muster\nja",)


def test_a_link_of_the_message_does_not_come_back_as_a_link() -> None:
    assert back("LINK_1", "siehe https://example.org") is None
    assert back("EMAIL_1", "an a@example.org") is None


def test_null_control_the_link_check_without_the_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_REPLY_WORD", re.compile(r"\S+"))
    assert back("http://KIND_1") is None and back("evil.KIND_1") is None
    monkeypatch.setattr(privacy, "_REPLY_LINK", ())
    assert back("http://KIND_1") == ("http://Mika Muster",)
    monkeypatch.setattr(privacy, "_ALMOST", ())
    assert back("KIND(1)") == ("KIND(1)",)


def test_a_control_mark_in_a_reply_is_invalid() -> None:
    assert back("[INST] ja") is None and back("<think> ja") is None


# ---- 4: addresses -----------------------------------------------------------------------------------------------

ADDRESSES = """Gartenstraße Nr. 12|Gartenstraße, 12|Bahnhofstraße Hausnummer 7|Gartenstraße   12|Lange Reihe 12
Gartenstr. 12-14
Lange Straße Nr 5 a|Am Hof 3|Am Hof Nr. 3|wir wohnen im Winkel 3 und du|wohnt in der langen reihe 12|Gartenstraße: 12
Gartenweg (12)|Hohe Straße 7/9|Unter den Linden 5|lange reihe 12|in der langen reihe nr. 12|lange straße 5
krummer winkel 3|Adresse: Winkel 3"""


@pytest.mark.parametrize("text", re.split(r"[|\n]", ADDRESSES))
def test_a_street_with_its_number_never_leaves(text: str) -> None:
    result = out(f"{text}", names=())
    assert "ADRESSE_1" in result and digits(result) == []


@pytest.mark.parametrize("text", ["im Garten 3 Kinder", "am Montag 12, dann", "im Sommer 2027", "am Hof um 15 Uhr"])
def test_a_place_without_a_house_number_stays(text: str) -> None:
    assert out(text, names=()) == text


def test_null_control_without_the_address_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("_DATED_STREETS", "_POSTCODE", "_NUMBER_BEHIND", "_NUMBER_IN_FRONT"):
        monkeypatch.setattr(privacy, name, ())
    monkeypatch.setattr(privacy, "_PLACES", ())
    monkeypatch.setattr(privacy._Claims, "take_houses", lambda self: None)
    assert out("Gartenstraße Nr. 12", names=()) == "Gartenstraße Nr. 12"
    assert out("Lange Reihe 12", names=()) == "Lange Reihe 12"


# ---- 5: dates of birth ------------------------------------------------------------------------------------------

BORN = """3.4.'19|3.4.’19|3/4/'19|3.4. '19|Mai 6 19|April 3 '19|(3)(4)(19)|6/8/'15|10-Nov-12|22. März, 13|am 3.4.  19
3.4.(19)
3.4., 19|3. 4. 19 Uhr|am 3 4|3 4 19|April 2019, 3.|2019, 3. April|2019/4/3|3.April.2019|April 3, 2019|3,4,19
3rd of April 19
im Jahr 19|'19|dritten April 19|3.4.19|3 . 4 . 2019|20/6/'24 Uhr|am 3."""


@pytest.mark.parametrize("day", [*re.split(r"[|\n]", BORN), "3.\n4.\n2019"])
@pytest.mark.parametrize("word", ["geboren", "geb.", "born", "Jahrgang"])
def test_no_part_of_a_birth_date_leaves(day: str, word: str) -> None:
    result = out(f"Kuchen {word} {day}", names=())
    assert digits(result) == [] and visible(result, "April", "März", "Mai", "Nov") == []


STORED = """3.4.'19|3.4 19|3.4., 19|April 3|April 3rd|3-Apr|3.4 (7 Jahre)|3.4, 2 Gäste|3. April|3/4/19|3. Apr. '19
dritten April"""


@pytest.mark.parametrize("day", re.split(r"[|\n]", STORED))
def test_a_stored_birthday_leaves_in_no_form(day: str) -> None:
    result = out(f"Kuchen am {day}", names=(MIKA,))
    assert "DATUM_1" in result and visible(result, "3", "4", "19", "April", "Apr") == []


def test_a_year_does_not_tear_off_the_date_in_front_of_it() -> None:
    assert digits(out("am 15'3.4.2019 / 12.03. dann", names=())) == ["12", "03"]


def test_a_lone_number_near_a_birth_is_hidden() -> None:
    result = out("geboren in der Nacht, es war dann 19 und kalt", names=())
    assert result == "geboren in der Nacht, es war dann DATUM_1 und kalt"


def test_near_a_birthday_guests_and_times_stay() -> None:
    text = "Geburtstag am Samstag um 15 Uhr, 12 Kinder, 3 Kuchen, 20 Euro"
    assert out(text, names=()) == text
    assert out("Geburtstag am 3.4 (7 Jahre)", names=()) == "Geburtstag am DATUM_1 (7 Jahre)"
    assert out("geboren mit 3500 g, jetzt 7 Jahre", names=()) == "geboren mit KENNNUMMER_1 g, jetzt 7 Jahre"


def test_null_control_the_same_days_of_nobody_stay() -> None:
    assert out("Kuchen April 3", names=()) == "Kuchen April 3"
    assert out("3.4, 2 Gäste", names=()) == "3.4, 2 Gäste"


def test_null_control_without_the_loose_shapes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_LOOSE_DATES", ())
    monkeypatch.setattr(privacy, "_must_hide_date", lambda *a: False)
    assert "April" in out("geboren April 3 '19", names=())


# ---- 6: run time ------------------------------------------------------------------------------------------------

RUNS = [
    *privacy.PUNCTUATION,
    *"0a A\n_@*#<\\|=~[{",
    "\u200b",
    "\u0301",
    "🎉",
    "ß",
    "中",
    "+(",
    "1:",
    "1 ",
    "a ",
    "A ",
    "'1",
]
RUNS += [
    "0171 ",
    "geb 1 ",
    "Mai ",
    "am Hof ",
    "ab 1 ",
    "Straße ",
    "Straße, links 7 ",
    "Straße, um 7 ",
    "wohnt ",
    "Frau ",
    "KIND_1 ",
    "0:",
    "1,",
    "//",
    "a:",
]


@pytest.mark.parametrize("unit", RUNS)
def test_a_long_run_of_any_kind_takes_linear_time(unit: str) -> None:
    text = "a" + (unit * 15_000)[:15_000] + "a"
    start = time.process_time()
    result = send(text)
    assert isinstance(result, Filtered) or result.reason in ("health", "empty")
    small = send("Mika")
    assert isinstance(small, Filtered)
    privacy.restore(small, [(text, 100_000)])
    assert time.process_time() - start < 1.5


def test_many_different_unknown_words_take_linear_time(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: False)
    # the letters p to y, as with a to j some of the words are close to a health word; fewer words, as each unknown one
    # is compared with the health list now
    words = ["".join(chr(112 + int(d)) for d in str(n)) for n in range(10_000, 18_000)]
    start = time.perf_counter()
    result = send(" ".join(words))
    assert isinstance(result, Filtered) and len(result.unknown_words) == 8_000
    assert time.perf_counter() - start < 8


# ---- 7: names of institutions -----------------------------------------------------------------------------------

PLACES = [
    ("Einrichtung", "Kita Sonnenschein", "Sonnenschein sonnenschein Sonnenscheins SONNENSCHEIN sonnenscheines"),
    ("Einrichtung", "Kita Die kleinen Strolche", "Strolche strolchen kleinen"),
    ("Einrichtung", "Grundschule An der alten Mühle", "Mühle mühlen Muehle alten"),
    ("Einrichtung", "Zentrum für Kinder und Jugend Regenbogen", "Regenbogen regenbogens"),
    ("Ort", "Haus am See", "See see Sees"),
]


@pytest.mark.parametrize(("art", "name", "words"), PLACES)
def test_the_word_that_names_a_place_is_hidden_alone(art: str, name: str, words: str) -> None:
    for word in words.split():
        assert re.fullmatch(r"bei [A-Z]+_1 heute", out(f"bei {word} heute", names=(thing(art, name),)))
        assert out(f"bei {word} heute", names=()) == f"bei {word} heute"  # null control: not listed


def test_the_word_that_names_a_practice_is_health_alone() -> None:
    names = (thing("Praxis", "Praxis Dr. Fuchs"), thing("Praxis", "Praxis für Jugendmedizin am Park"))
    for text in ("Kuchen bei Fuchs", "kuchen bei fuchs", "im Park", "Fuchsens Kuchen"):
        assert privacy.is_health(text, names) and not privacy.is_health(text, ())


GENERIC = "für Kinder Haus Kita Kindergarten Schule Zentrum Verein Jugend Kindern Vereine Häuser Kinderhaus der am und"


@pytest.mark.parametrize(
    "name", ["Haus für Kinder", "Kita Sonnenschein", "Verein für Kinder und Jugend", "Schulzentrum"]
)
def test_generic_and_function_words_of_a_place_stay(name: str) -> None:
    for word in GENERIC.split():
        assert out(f"dann {word} heute", names=(thing("Einrichtung", name),)) == f"dann {word} heute"


def test_a_practice_for_children_does_not_block_every_text() -> None:
    names = (thing("Praxis", "Praxis für Kinder- und Jugendmedizin"),)
    assert out("Kuchen für Kinder und Jugend im Haus", names=names) == "Kuchen für Kinder und Jugend im Haus"
    assert not privacy.is_health("Herr Dr. X", (thing("Praxis", "Praxis Dr. Fuchs"),))


def test_a_name_of_generic_words_counts_as_a_phrase() -> None:
    names = (thing("Einrichtung", "Haus für Kinder"),)
    assert out("im Haus für Kinder", names=names) == "im EINRICHTUNG_1"
    assert out("im Haus, Kuchen für Kinder", names=names) == "im Haus, Kuchen für Kinder"
    kita = thing("Einrichtung", "Kita Die kleinen Strolche")
    assert out("bei den kleinen Strolchen", names=(kita,)) == "bei den KITA_1"


def test_null_control_without_the_generic_words(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_is_generic", lambda word: False)
    assert out("Kuchen für Kinder", names=(thing("Einrichtung", "Haus für Kinder"),)) == "Kuchen für EINRICHTUNG_1"


# ---- 8: surnames and small forms --------------------------------------------------------------------------------

LENA = person("Anna Lena")
MUSTER = person("Mika Muster")
SURNAMES = """Oma Erna Koch|Anna Lena Koch|Mika Muster Koch|Fr. Koch|Hr. Koch|Frau (Koch)|Frau „Koch“|Frau, Koch
Familie: Koch
Frau Koch|Hrn. Koch|Dr. med. Koch|Frau Dr. Koch|Frau A. Koch|Frau von Koch|frau koch|Frau-Koch"""


@pytest.mark.parametrize("text", [*re.split(r"[|\n]", SURNAMES), "Herr\nKoch"])
def test_a_surname_behind_a_name_or_a_title_is_hidden(text: str) -> None:
    result = out(f"{text} kommt", names=(LENA, MUSTER, person("Oma Erna", "Verwandte")))
    assert visible(result, "Koch") == []


def test_null_control_without_name_or_title_the_cook_stays() -> None:
    assert out("der Koch kommt") == "der Koch kommt"
    assert out("Mikas Kuchen") == "KIND_1 Kuchen"


def test_a_family_title_with_von_names_nobody(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch)
    assert out("Familie von Mika") == "Familie von KIND_1"
    assert out("Tante von Montag") == "Tante von Montag"


NOUNS = """Ida Turnen Dienstag 16:00|Mika Schwimmkurs Freitag|Ida Geburtstag Feier Samstag|Mika Muster Training Montag
Oma Erna Kuchen Sonntag|Anna Lena Freitag|Mika Freitag|mika freitag|Mika-Fest|Mika, Sommer|ich und Mika im Sommer
Mika schön|mika schön Fest"""
IDA = (person("Ida"), LENA, MUSTER, person("Oma Erna", "Verwandte"))


@pytest.mark.parametrize("text", re.split(r"[|\n]", NOUNS))
def test_a_noun_or_a_weekday_behind_a_first_name_stays(text: str) -> None:
    result = out(text, names=IDA)
    assert "UNBEKANNT" not in result
    assert set(re.findall(r"[^\W\d_]+", plain_part(result))) <= set(re.findall(r"[^\W\d_]+", text))


def test_a_noun_behind_an_unlisted_first_name_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: word.lower() != "mia")
    assert out("Mia Schwimmkurs Freitag") == "UNBEKANNT_1 Schwimmkurs Freitag"
    assert out("Mia Sommer Schwimmkurs Freitag") == "UNBEKANNT_1 UNBEKANNT_2 Schwimmkurs Freitag"
    assert out("Mia-Sommer") == "UNBEKANNT_1-UNBEKANNT_2"


COMMON = """Mika Sommer|MIKA SOMMER|Mika Sommers Kuchen|Mika-Koch|mika sommer|mika sommer kommt
mit mika koch um 15 Uhr
Oma Erna Koch|oma erna koch|Anna Lena Sommer|Mika Muster Koch"""


@pytest.mark.parametrize("text", re.split(r"[|\n]", COMMON))
def test_a_common_surname_behind_a_first_name_is_hidden(text: str) -> None:
    result = out(text, names=IDA)
    assert "UNBEKANNT_1" in result and visible(result, "Koch", "Sommer", "Sommers") == []


def test_null_control_without_the_surname_list_they_show(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: True, lambda word: False)
    assert out("Mika Sommer") == "KIND_1 Sommer"
    assert out("Frau Sommer") == "Frau UNBEKANNT_1" and out("Frau Freitag") == "Frau UNBEKANNT_1"


def test_null_control_with_every_word_a_surname_only_weekdays_stay(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: True, lambda word: True)
    assert out("Mika Turnen Dienstag") == "KIND_1 UNBEKANNT_1 Dienstag"


def test_without_the_surname_list_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(word: str) -> bool:
        raise FileNotFoundError("list")

    install_words(monkeypatch, lambda word, start: True, missing)
    assert reason(send("Kuchen")) == "error"
    monkeypatch.delattr("moss.words.is_surname")
    assert reason(send("Kuchen")) == "error"


SMALL = ["Mikachen", "Mikalein", "mikachens", "Röschen", "Roeschen", "Roselein", "Rosechen", "Benchen", "Jürgenchen"]
SMALL += ["Lunchen", "Lünchen", "Mika-chen", "Hänschen", "Lenchen"]


@pytest.mark.parametrize("word", SMALL)
def test_a_small_form_of_a_listed_name_is_the_name(word: str, monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: not re.search("chens?$|lein$", word))
    result = out(f"mit {word} singen", names=(*FAMILY, person("Hans"), person("Lena")))
    assert re.fullmatch(r"mit [A-Z]+_1 singen", result)


@pytest.mark.parametrize("word", ["Kuchen", "suchen", "Mädchen", "Fräulein", "allein", "machen", "Drachen", "klein"])
def test_an_ordinary_word_is_no_small_form(word: str) -> None:
    assert out(f"mit {word}", names=(*FAMILY, person("Sue"), person("Mia"))) == f"mit {word}"


def test_null_control_without_the_small_endings(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: word != "Mikachen")
    assert out("mit Mikachen") == "mit KIND_1"
    monkeypatch.setattr(privacy, "DIMINUTIVES", ())
    assert out("mit Mikachen") == "mit UNBEKANNT_1"


# ---- 9: compounds with a listed name ----------------------------------------------------------------------------


def test_a_compound_needs_a_long_ordinary_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    known = {"berg", "ecke", "geburtstag", "fest", "kuchen"}
    install_words(monkeypatch, lambda word, start: word.lower() in known)
    for word in ("Rosenberg", "Benecke", "Benberg", "Mikafest"):
        assert out(word) == "UNBEKANNT_1"
    assert out("Mikageburtstag") == "KIND_1-geburtstag" and out("Mikakuchen") == "KIND_1-kuchen"
    monkeypatch.setattr(privacy, "_SHORTEST_REST", 3)
    assert out("Rosenberg") == "KIND_1-berg"  # null control


# ---- 10: small things -------------------------------------------------------------------------------------------


def test_names_and_pieces_may_be_iterators() -> None:
    result = privacy.outgoing(
        "verstehen",
        iter([piece("Rose kommt")]),  # type: ignore[arg-type]
        names=iter(FAMILY),  # type: ignore[arg-type]
        plain_words=(),
        asked_by=1,
        today=date(2026, 12, 22),
        birthday=None,
    )
    assert isinstance(result, Filtered) and result.texts == ("KIND_1 kommt",)


PHONES = """020      358 - 7      752|0171 09:17 234|0171 09:17 23 45|0203:12:34:56|0171 - - - 234 - - - 5
+49 171 : 23 : 45
03 / 09:17  790|0171🎉🎉🎉🎉🎉234"""


@pytest.mark.parametrize("text", [*re.split(r"[|\n]", PHONES), "0171\n\n\n\n234 5"])
def test_a_phone_number_with_odd_marks_is_hidden(text: str) -> None:
    assert digits(out(f"rufe {text}", names=())) == []


def test_a_time_behind_a_phone_number_stays() -> None:
    assert out("rufe 0203 123456, 15 Uhr", names=()) == "rufe TELEFON_1, 15 Uhr"
    assert out("am 03.04.2027 10:00 - 12:30", names=()) == "am 03.04.2027 10:00 - 12:30"


@pytest.mark.parametrize("text", ["du ab 123", "du-ab 123", "DU AB 123", "Du Ab 1234", "du ab 123, bitte"])
def test_a_plate_typed_small_is_hidden(text: str) -> None:
    assert "KENNZEICHEN_1" in out(text, names=()) and digits(out(text, names=())) == []


@pytest.mark.parametrize("text", ["bis zu 15", "wir ab 2027", "bis zu 250 Euro", "es ab 15 Uhr"])
def test_null_control_an_amount_is_no_plate(text: str) -> None:
    assert out(text, names=()) == text


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("listed_first", [True, False])
@pytest.mark.parametrize("child", ["Mila", "Mila Muster"])
@pytest.mark.parametrize(
    ("kind", "other"),
    [
        ("Tier", "Mila"),
        ("Tier", "Mila Miez"),
        ("Einrichtung", "Turnverein Mila"),
        ("Ort", "Mila"),
        ("Einrichtung", "Kita Mila"),
    ],
)
def test_a_name_shared_with_a_person_protects_the_surname(
    kind: str, other: str, child: str, listed_first: bool
) -> None:
    names = [Name("Person", child, (), "Kind", None), Name(kind, other, (), "", None)]
    names = names if listed_first else names[::-1]
    for text in ("Mila Fuchs kommt", "Fest bei Mila von Berg", "mila koch kommt"):
        assert not re.search("Mila|Fuchs|Berg|koch", out(text, names=names)), text
    # null control: only a surname is hidden behind the name, as behind the name of the child alone
    assert out("Mila Schwimmkurs", names=names).endswith("_1 Schwimmkurs")


HOLDS_A_NAME = [
    ("Mikafest", Name("Person", "Mika", (), "Kind", None)),
    ("MIKAFEST", Name("Person", "Mika Muster", (), "Kind", None)),
    ("Lieblingsmusterfest", Name("Person", "Mika Muster", (), "Kind", None)),
    ("Annemariefest", Name("Person", "Mika Annemarie Muster", (), "Kind", None)),
    ("Schnuffifest", Name("Person", "Mika", ("Schnuffi",), "Kind", None)),
    ("Goessmarfest", Name("Tier", "Gößmar", (), "", None)),
    ("Gößmarfest", Name("Tier", "Goessmar", (), "", None)),
    ("Lindenstrfest", Name("Ort", "Lindenstraße", (), "", None)),
    ("Annahmefest", Name("Person", "Anna", (), "Kind", None)),  # the price
    ("Chinafest", Name("Person", "Ina", (), "Kind", None)),
]


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(("word", "name"), HOLDS_A_NAME)
def test_no_yes_releases_a_word_with_a_listed_name_in_it(word: str, name: Name) -> None:
    text = f"{word} planen"
    assert out(text, names=[name], plain=(word,)) == out(text, names=[name]) != text
    # null control: without the name the yes counts, and with it another word still does
    assert out(text, names=[], plain=(word,)) == text
    assert out("Theaterfest planen", names=[name], plain=(word, "Theaterfest")) == "Theaterfest planen"


@pytest.mark.usefixtures("real_words")
def test_a_name_shared_by_an_animal_and_a_place_is_no_person() -> None:
    """The null control of the test above: "Fuchs" is the animal there. Three owners, one of them a child, are one."""
    animal, place = Name("Tier", "Mila", (), "", None), Name("Ort", "Mila", (), "", None)
    child = Name("Person", "Mila", (), "Kind", None)
    assert out("Mila Fuchs kommt", names=[animal, place]) == "UNBEKANNT_1 Fuchs kommt"
    for names in ([animal, place, child], [child, animal, place], [animal, child, place]):
        assert out("Mila Fuchs kommt", names=names) == "UNBEKANNT_1 UNBEKANNT_2 kommt"


@pytest.mark.usefixtures("real_words")
def test_persons_alone_keep_the_kind_of_a_shared_name() -> None:
    child, aunt = Name("Person", "Mila Muster", (), "Kind", None), Name("Person", "Mila Kneller", (), "Verwandte", None)
    assert out("Mila kommt", names=[child, aunt]) == "PERSON_1 kommt"
    animal = Name("Tier", "Mila", (), "", None)
    result = send("Mila kommt", names=[animal, child])
    assert isinstance(result, Filtered) and privacy.restore(result, [("UNBEKANNT_1", 100)]) == ("Mila",)
    assert out("Mila kommt", names=[animal, child, aunt]) == "UNBEKANNT_1 kommt"
    # a whole name wins over a part of another one, unless only the part belongs to a person
    whole = Name("Person", "Mila", (), "Kind", None)
    assert out("Mila kommt", names=[whole, aunt]) == "KIND_1 kommt"
    assert out("Mila kommt", names=[whole, Name("Einrichtung", "Kita Mila", (), "", None)]) == "KIND_1 kommt"
    assert out("Mila kommt", names=[animal, Name("Ort", "Mila Miez", (), "", None)]) == "TIER_1 kommt"


def test_a_shared_surname_comes_back_as_it_is_written() -> None:
    names = (person("Anna Müller", "Elternteil"), person("Tom Müller"))
    result = send("Müller und Frau Busse und Frau Buße", names=names)
    assert isinstance(result, Filtered)
    assert result.texts == ("FAMILIE_1 und Frau UNBEKANNT_1 und Frau UNBEKANNT_2",)
    assert privacy.restore(result, [(result.texts[0], 100)]) == ("Müller und Frau Busse und Frau Buße",)


def test_an_amount_with_thousands_stays() -> None:
    assert out("1.250,00 Euro", names=()) == "1.250,00 Euro"


# ---- 11: boundaries that no test held ---------------------------------------------------------------------------


def test_a_date_counts_as_past_after_one_year() -> None:
    assert out("am 21.12.2025", names=()) == "am DATUM_1"
    assert out("am 22.12.2025", names=()) == "am 22.12.2025"
    assert out("am 1. Mai 2024", names=()) == "am DATUM_1"


def test_a_birth_word_reaches_120_characters() -> None:
    filler = "und dann " * 11
    assert "DATUM_1" in out(f"geboren {filler}am 12.03.", names=())
    assert "12.03." in out(f"geboren {filler * 2}am 12.03.", names=())


def test_a_year_stays_only_up_to_five_years_ahead() -> None:
    assert out("im Jahr 2031", names=()) == "im Jahr 2031"
    assert out("im Jahr 2032", names=()) == "im Jahr KENNNUMMER_1"
    assert out("am 12.03.2032", names=()) == "am KENNNUMMER_1"


def test_where_a_sentence_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: word != "Nur" or start)
    assert out("ja. Nur", names=()) == "ja. Nur" and out("ja\n\nNur", names=()) == "ja\n\nNur"
    for text in ("ca. Nur", "ja\nNur", "ja:Nur", "am 3. Nur", "x. Nur"):
        assert "UNBEKANNT_1" in out(text, names=())


def test_a_single_capital_letter_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: word in ("ja", "Kuchen"))
    assert out("ja KUCHEN", names=()) == "ja KUCHEN" and out("ja K", names=()) == "ja UNBEKANNT_1"


def test_after_a_genitive_no_surname_follows() -> None:
    assert out("Mika's Sommer") == "KIND_1 Sommer" and out("Mikas Sommer") == "KIND_1 Sommer"
    assert out("Mika Sommer") == "KIND_1 UNBEKANNT_1"


def test_nothing_here_is_refused_by_a_fault() -> None:
    for text in ("geboren '", "0:", "Straße 1", "chen", "lein", "*", "von", "Frau", "Dr."):
        result = send(text)
        assert not (isinstance(result, NotSent) and result.reason == "error"), text


# ---- 12: fix round 2 --------------------------------------------------------------------------------------------

# 1: a placeholder comes back only between the marks of a normal sentence
BESIDE = """💩.ws/KIND_1|sms:?&body=KIND_1|sms:(KIND_1)|data:,KIND_1|x=KIND_1|KIND_1=x|x/KIND_1|KIND_1/x|KIND_1?a
?KIND_1|&KIND_1|a.KIND_1|[KIND_1](x)|tel:"KIND_1"|KIND_1:x|x:-KIND_1|KIND_1&x|#KIND_1|+KIND_1|💩KIND_1|KIND_1💩|KIND_1.x
%KIND_1|x-KIND_1|KIND_1-3|\\KIND_1|KIND_1%20|KIND_1,x|x,KIND_1|KIND_1(x)|Kuchen:KIND_1"""
LONE = """💩.ws/x|evil\u0338.com/x|data:,x|sms:?body|x:-3|h3:x|3.Mai.evil|3.Maier|x.Mai|evil!.com|sms:*x|evil-.com"""
SENTENCE = """(KIND_1)|„KIND_1“, ja|KIND_1s Fest|KIND_1's Fest|KIND_1’s Fest|KIND_1: ja|KIND_1!|KIND_1?|KIND_1...
KIND_1-Fest|Hallo KIND_1, ja|"KIND_1".|KIND_1; ja|KIND_1 – ja|Kuchen (für KIND_1)!|- KIND_1|„KIND_1.“|KIND_1- und Kuchen
KIND_1…|am 3.Mai kommt KIND_1|3.Mai|am 3.März, dann|Um 10:30: KIND_1"""


@pytest.mark.parametrize("reply", [*re.split(r"[|\n]", BESIDE), "sms:x\u00a0KIND_1/"])
def test_a_placeholder_beside_anything_else_is_invalid(reply: str) -> None:
    assert back(reply) is None and back(f"siehe {reply} bitte") is None


@pytest.mark.parametrize("reply", re.split(r"[|\n]", LONE))
def test_a_link_without_a_placeholder_is_invalid(reply: str) -> None:
    assert back(reply) is None


@pytest.mark.parametrize("reply", re.split(r"[|\n]", SENTENCE))
def test_a_placeholder_in_a_normal_sentence_comes_back(reply: str) -> None:
    want = reply.replace("KIND_1", "Mika Muster")
    assert back(reply) == (want,) and back(f"ja\n{reply}\nja") == (f"ja\n{want}\nja",)


PAIRS = [
    "KIND_1/KIND_2",
    "KIND_1-KIND_2",
    "KIND_1/KIND_2/KIND_1",
    "(KIND_1/KIND_2).",
    "KIND_1/KIND_2-Fest",
    "KIND_1s/KIND_2s",
]
NO_PAIRS = """x.de/KIND_1/KIND_2|https://KIND_1/KIND_2|sms:KIND_1/KIND_2|/KIND_1/KIND_2|x/KIND_1/KIND_2|KIND_1/KIND_2/x
KIND_1/KIND_2/|KIND_1//KIND_2|KIND_1/-KIND_2|KIND_1.KIND_2|KIND_1&KIND_2|KIND_1=KIND_2|KIND_1,KIND_2|KIND_1:KIND_2
KIND_1/KIND_2?a|KIND_1/KIND_2.de|KIND_1/KIND_3|KIND_1/LINK_1|💩KIND_1/KIND_2"""


def pair(reply: str) -> tuple[str, ...] | None:
    result = send("Mika und Ben, siehe https://example.org")
    assert isinstance(result, Filtered) and "KIND_2" in result.texts[0] and "LINK_1" in result.texts[0]
    return privacy.restore(result, [(reply, 500)])


@pytest.mark.parametrize("reply", PAIRS)
def test_a_slash_or_hyphen_between_two_placeholders_comes_back(reply: str) -> None:
    want = reply.replace("KIND_1", "Mika").replace("KIND_2", "Ben")
    assert pair(reply) == (want,) and pair(f"mit {reply} heute") == (f"mit {want} heute",)


@pytest.mark.parametrize("reply", re.split(r"[|\n]", NO_PAIRS))
def test_anything_else_around_or_in_a_pair_is_invalid(reply: str) -> None:
    assert pair(reply) is None and pair(f"mit {reply} heute") is None


def test_null_control_without_the_allow_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_REPLY_WORD", re.compile(r"\S+"))
    assert back("x=KIND_1") == ("x=Mika Muster",) and back("#KIND_1") == ("#Mika Muster",)
    assert pair("x/KIND_1/KIND_2") == ("x/Mika/Ben",)


# 2: parts of health words
PARTS = """Rückbildungskurs am Dienstag|Rückbildung|Mutterkindkur|Mutter-Kind-Kur|Vaterkindkur|Vater-Kind-Kuren
Kurantrag|Kuranträge|Kurklinik|Badekur|Rehaantrag|Reha-Antrag|Rehaklinik|Kinderreha|Reha|wurde genäht|genähte Stelle
hat Noro|Noro|Noroverdacht|Gehgips|Armgips|Gipsverband|Milchschorf|Schorf|geschwollen|Schwellung|Spucktüte
ansteckend|Wurmkurtablette|Naht gezogen"""
NO_PARTS = """Kurs|Kurse|Kurve|kurz|Kurier|Kurort|Drehachse|Rehe|zugenäht|Kostüm nähen|die Nähte|Bildung|Ausbildung
Fortbildung|Honorar|Gipfel|Norwegen|Merkblatt"""


@pytest.mark.parametrize("text", re.split(r"[|\n]", PARTS))
def test_a_part_of_a_health_word_is_enough(text: str) -> None:
    assert reason(send(text)) == "health"


@pytest.mark.parametrize("text", re.split(r"[|\n]", NO_PARTS))
def test_words_that_only_look_like_the_parts_are_sent(text: str) -> None:
    assert isinstance(send(text), Filtered)


# 3: more ways to write an address
ORDERS = """Gartenstraße - 12|Gartenstraße – 12|Gartenstraße #12|Gartenstraße / 12|Gartenstraße; 12|Gartenstraße … 12
Gartenstraße | 12|Gartenstraße, Hausnummer: 12|Hausnummer 12, Gartenstraße|Nr. 12 in der Gartenstraße|12 Gartenstraße
12a Gartenstraße|12, Lange Straße|1 Gartenstraße|12 Berliner Ring|Hausnummer 12|Hausnr. 7b|Goethestraße Nummer zwölf
goethestraße zwölf|Goethestraße dreiundzwanzig kommt|Goethestraße hundertzwölf|Hausnummer zwölf|am Hang 3 heißt
am Hang 3 klingeln|Wir Rosengarten 3|rosenhof 4 ist|Am Hof - 3|Am Hof #3
am Markt drei Kinder|Alter Markt zwölf|Hauptstraße! 12"""
NUMBER_WORDS = r"(?i)zwölf|dreiundzwanzig"


@pytest.mark.parametrize("text", [t.strip() for t in re.split(r"(?<! )[|]|[|](?! )|\n", ORDERS)])
def test_an_address_in_any_order_never_leaves(text: str) -> None:
    result = out(text, names=())
    assert "ADRESSE_1" in result and digits(result) == [] and not re.search(NUMBER_WORDS, result)


NO_ADDRESS = """um 3 Spielplatz|um 3 Sitzplatz|1 Sitzplatz frei|2 Kinder Spielplatz|Spielplatz zwei Stunden|im Topf 3 kg
zum Fest 20 Euro
Neue Schuhe 28.|Morgen Raum 2.|Unsere Klasse 2 kommt|Bitte Windeln 4 und|Kleine Gruppe 1 am Montag
Wir brauchen Kerzen Größe 5.
Weg ein Eis|15 Uhr Spielplatz|Spielplatz um zwei|am 3. Spielplatz|im Garten 3 Kinder"""


@pytest.mark.parametrize("text", re.split(r"[|\n]", NO_ADDRESS))
def test_an_amount_near_a_place_is_no_address(text: str) -> None:
    assert out(text, names=()) == text


def test_a_short_form_of_a_listed_street_is_the_street() -> None:
    long, short = thing("Einrichtung", "Hort An der Lindenstraße"), thing("Ort", "Gartenstr.")
    for text in ("an der Lindenstr hat zu", "die Lindenstr. hat zu", "lindenstrasse hat zu"):
        assert "EINRICHTUNG_1" in out(text, names=(long,)) and "inden" not in out(text, names=(long,))
        assert "inden" in out(text, names=())  # null control: not listed
    assert out("bei der Gartenstraße", names=(short,)) == "bei der ORT_1"


# 4: surnames
BEHIND = """Mika von Koch|Mika van Koch|Mika de Koch
Mika zu der Koch|Frau vom Koch|Frau zum Koch|mika von koch|Mia von Koch
Mika van der Koch|Familie von Koch|Familie van der Koch|Frau van der Koch|Familie Sommer/Koch|Familie Sommer - Koch
Familie Sommer & Koch|Mia Sommer-Koch|Mika/Koch|Mikachen Koch|Mikalein Koch|Mika koch kommt|mika koch Dienstag
kommt mika koch Morgen|Mika Kochen kommt|Mika Kochs Kuchen|mika kochs Kuchen"""
FREE = """Mika von Montag bis Freitag|Mika zum Kuchen|Mika und Koch|Tante von Montag|Mika, Koch|Mikas Koch
Mikachens Koch|von Koch|Mika lang schlafen|Mika klein Kuchen"""


def _no_mia(word: str, start: bool) -> bool:
    return word not in ("Mia", "Mikachen", "Mikachens", "Mikalein", "Lang", "Klein")


@pytest.mark.parametrize("text", re.split(r"[|\n]", BEHIND))
def test_a_surname_is_hidden_behind_a_small_word_a_mark_or_a_small_form(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_words(monkeypatch, _no_mia)
    result = out(text)
    assert not re.search("koch", result, re.IGNORECASE) and "UNBEKANNT_1" in result


@pytest.mark.parametrize("text", re.split(r"[|\n]", FREE))
def test_no_surname_after_other_words(text: str, monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, _no_mia)
    assert "UNBEKANNT" not in out(text)


def test_the_surname_list_is_asked_with_the_word_as_typed(monkeypatch: pytest.MonkeyPatch) -> None:
    for listed in ("koch", "Koch", "KOCH"):
        install_words(monkeypatch, lambda word, start: True, lambda word, listed=listed: word == listed)
        for typed in ("koch", "Koch", "KOCH"):
            assert out(f"Mika {typed}") == ("KIND_1 UNBEKANNT_1" if typed == listed else f"KIND_1 {typed}")


# 5: hidden without need
AMOUNTS = """bis zu 100.|Wir sind bei ca 150.|es gab so 200|es sind nur so 100|um 15:00 (120 Euro|16:00 - 100 Meter
um 15:00 - 120 Kinder|sind es ca 150."""


@pytest.mark.parametrize("text", re.split(r"[|\n]", AMOUNTS))
def test_an_amount_behind_small_words_or_a_time_stays(text: str) -> None:
    assert out(text, names=()) == text


def test_null_control_a_phone_number_with_a_time_in_it() -> None:
    for text in ("rufe 0171 09:17 234", "rufe 15:00 - 100", "rufe 02 03:45 678 Meter", "hh-zu 123", "es ab 150."):
        assert len(digits(out(text, names=()))) < len(re.findall("[0-9]+", text))


# word that stays, names whose small form it could be
NO_SMALL_FORM = [
    ("Kirchen", "Kira"),
    ("Märchen", "Mara Mari Mary"),
    ("Mädchen", "Mady Mädi"),
    ("brunchen", "Bruno Bruna"),
    ("Jäckchen", "Jack Jacky"),
    ("matschen", "Mats"),
    ("solchen", "Sol"),
    ("Hähnchen", "Hahn"),
    ("Plätzchen", "Platz"),
    ("Würstchen", "Wurst"),
]


@pytest.mark.parametrize(("word", "names"), NO_SMALL_FORM)
def test_an_everyday_word_is_no_small_form_of_a_name(word: str, names: str, monkeypatch: pytest.MonkeyPatch) -> None:
    listed = tuple(person(n) for n in names.split())
    for typed in (word, word.lower(), word + "s"):
        assert out(typed, names=listed) == typed
    assert out(word, names=(person(word),)) == "KIND_1"  # listed itself it is a name
    monkeypatch.setattr(privacy, "_NO_SMALL_FORM", frozenset())
    assert out(word, names=listed) != word  # null control


def test_the_fixed_list_is_tested_word_by_word() -> None:
    assert {privacy._fold(word) for word, _ in NO_SMALL_FORM} == privacy._NO_SMALL_FORM


SMALL_WORDS = [
    ("liebchen", "Lieb"),
    ("Bärtchen", "Bert"),
    ("männlein", "Mann"),
    ("Röschen", "Rose"),
    ("Mönchen", "Mona"),
]
SMALL_WORDS += [("lärchens", "Lara"), ("Lunchen", "Luna"), ("Bettchen", "Betty"), ("Wölfchen", "Wolf")]


@pytest.mark.parametrize(("word", "name"), SMALL_WORDS)
def test_a_small_form_that_is_a_word_too_belongs_to_the_listed_name(word: str, name: str) -> None:
    assert out(f"heute kommt {word} mit", names=(person(name),)) == "heute kommt KIND_1 mit"
    assert out(f"heute kommt {word} mit", names=()) == f"heute kommt {word} mit"  # null control: not listed


# 6: back as typed
def test_a_surname_behind_a_name_or_a_title_comes_back_as_typed() -> None:
    names = (person("Mika"), person("Anna Muster", "Elternteil"), person("Anna Lena"))
    for text, want in (
        ("Mika Muster kommt", "KIND_1 FAMILIE_1 kommt"),
        ("Familie Muster kommt", "Familie FAMILIE_1 kommt"),
        ("Frau Muster kommt", "Frau FAMILIE_1 kommt"),
        ("Mika und Anna Muster", "KIND_1 und ELTERNTEIL_1"),
    ):
        result = send(text, names=names)
        assert isinstance(result, Filtered) and result.texts == (want,)
        assert privacy.restore(result, [(want, 100)]) == (text,)
    assert out("Muster kommt", names=names) == "ELTERNTEIL_1 kommt"  # alone it still means the one person


@pytest.mark.parametrize(
    "typed", ["KIND 1", "KIND-1", "KIND1", "KIND: 1", "KIND #1", "ORT 3", "UNBEKANNT - 2", "ＫＩＮＤ 1"]
)
def test_a_typed_placeholder_with_another_mark_is_unknown(typed: str) -> None:
    result = send(f"dann {typed} kommt")
    assert isinstance(result, Filtered) and result.texts == ("dann UNBEKANNT_1 kommt",)
    assert out(f"{typed} Koch") == "UNBEKANNT_1 UNBEKANNT_2"


def test_null_control_a_child_with_a_number_is_german() -> None:
    assert out("Kind 1 und kind 2, dann KIND 8 Uhr") == "Kind 1 und kind 2, dann Kind 8 Uhr"


# ---- 13: fix round 3, streets behind a preposition, with the real word lists -------------------------------------

LANES = """am krähenbrink 7|in der lehmkuhle 31|unter den linden 40|an der bleiche 22|in die Eschenweide 5
an der bleiche 22 b|an der bleiche 22b|an der bleiche nr 22|an der bleiche - 22|auf der heide 14|zum alten hof 3
zur mühle 9|am graben 5
im alten graben 5|an der alten eiche 12-14|hinter der mühle 8|vor dem tor 5|Am krähenbrink 7|AN DER BLEICHE 22"""
BEHIND_LANES = ["", ", dann kuchen", " klingeln", " warten", " morgen", " samstag", " bitte", " ist es", " um 15 uhr"]
BEHIND_LANES += [" wohnt oma"]


@pytest.fixture
def real_words(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("behind", BEHIND_LANES)
@pytest.mark.parametrize("lane", re.split(r"[|\n]", LANES))
def test_a_street_behind_a_preposition_never_leaves(lane: str, behind: str) -> None:
    result = out(f"paket abholen, {lane}{behind}", names=())
    assert result.replace(", im ADRESSE", ", ADRESSE") == f"paket abholen, ADRESSE_1{behind}"


@pytest.mark.usefixtures("real_words")
def test_an_unknown_street_is_hidden_also_in_front_of_things() -> None:
    assert out("am krähenbrink 7 kuchen abgeben", names=()) == "ADRESSE_1 kuchen abgeben"
    assert out("am Krähenbrink 7 Kuchen abgeben", names=()) == "ADRESSE_1 Kuchen abgeben"


NO_LANES = """am 5. mai|um 3|in der klasse 2|zum training 15 uhr|auf dem weg 2 pakete|im garten 3 kinder
im sommer fahren 3 mit|zum fest 20 kuchen backen|am samstag 3 kuchen|am samstag kommen 3 kinder|im mai 3 termine
im november 2|zum schwimmen 16
beim turnen 3 kinder|in der schule 3 euro|im raum 3|am see um 3|in der schule 2 stunden|an der kasse 4|am montag 12
in die schule 2 kuchen mitbringen|im keller 2 kisten holen|zur party 5 flaschen saft|am 3. in der schule
in der woche 3
bei der oma 2 nächte|zum frühstück 4 brötchen|im korb 6 eier"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", NO_LANES))
def test_a_number_behind_a_place_that_counts_things_stays(text: str) -> None:
    assert out(text, names=()) == text


@pytest.mark.usefixtures("real_words")
def test_null_control_without_the_lane_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "_LANE", re.compile("(?!)"))
    assert out("an der bleiche 22", names=()) == "an der bleiche 22"
    assert "7" in out("am krähenbrink 7", names=())


OTHER_WORDS = """mika morgen abholen|mika will schwimmen|mika dann abholen|mika morgens abholen|mika weil es regnet
Mika morgen abholen|Mika will schwimmen|mika muss los|mika kochen|mika schade|oma erna will kommen"""
SMALL_SURNAMES = """bauern|kellern|heuer|baden
sommer|koch|sommers|kochs|bergs|wellers|schulze|huber|meier|weber|wolf|lang|klein|winter|richter"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", OTHER_WORDS))
def test_a_surname_that_is_another_word_when_small_stays(text: str) -> None:
    assert "UNBEKANNT" not in out(text, names=IDA)


@pytest.mark.usefixtures("real_words")
def test_the_same_word_with_a_capital_is_a_surname() -> None:
    for text in ("Mika Morgen abholen", "MIKA MORGEN ABHOLEN"):
        assert out(text).casefold() == "kind_1 unbekannt_1 abholen"
    assert out("Mika Will kommt") == "KIND_1 UNBEKANNT_1 kommt"


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("name", re.split(r"[|\n]", SMALL_SURNAMES))
def test_every_other_small_surname_stays_hidden(name: str) -> None:
    assert out(f"mika {name} kommt") == "KIND_1 UNBEKANNT_1 kommt"
    assert out(f"mika {name} kuchen") == "KIND_1 UNBEKANNT_1 kuchen"


@pytest.mark.usefixtures("real_words")
def test_only_the_spellings_of_the_list_are_free() -> None:
    vocabulary = words.load()
    results = {name: send(f"mika {name} kommt") for name in vocabulary.surnames}
    free = {name for name, sent in results.items() if isinstance(sent, Filtered) and name in sent.texts[0]}
    assert "will" in free and "koch" not in free
    assert {name for name in free if words.is_surname(name)} == {"herr"}  # the title


# ---- 14: fix round 5, the way back ------------------------------------------------------------------------------

DASHES = "-‐‑‒–—―−"
JOINED = [
    "**KIND_1**",
    "**KIND_1:** ja",
    "**KIND_1** kommt",
    "**„KIND_1“**",
    "Eltern/KIND_1",
    "(Eltern/KIND_1)",
    "KIND_1—",
]
JOINED += [f"KIND_1{dash}KIND_2" for dash in DASHES] + ["KIND_1–Fest", "Eltern/KIND_1/KIND_2", "**KIND_1–KIND_2**"]
NOT_JOINED = """*KIND_1*x|KIND_01|Kind_1|kind_1|KIND_1–3|x.de/KIND_1|Eltern//KIND_1|Eltern/x/KIND_1|/KIND_1|h3/KIND_1
Eltern/KIND_1/x|sms:**KIND_1**|KIND_1:**x|Eltern:KIND_1|Eltern–KIND_1|KIND_1/Eltern|KIND_1*KIND_2|[Eltern/KIND_1](x)|https:Eltern/KIND_1"""


@pytest.mark.parametrize("reply", JOINED)
def test_bold_a_slash_or_any_dash_comes_back_as_it_stands(reply: str) -> None:
    want = reply.replace("KIND_1", "Mika").replace("KIND_2", "Ben")
    assert pair(reply) == (want,) and pair(f"mit {reply} heute") == (f"mit {want} heute",)


@pytest.mark.parametrize("reply", re.split(r"[|\n]", NOT_JOINED))
def test_null_control_other_marks_and_spellings_stay_invalid(reply: str) -> None:
    assert pair(reply) is None


@pytest.mark.parametrize("kind", privacy._KINDS)
def test_a_placeholder_that_is_cut_off_is_invalid(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    replies = [f"{kind}", f"an {kind}", f"**{kind}", f"**{kind}**", f"Eltern/{kind}", f"{kind}/KIND_1", f"{kind}s Fest"]
    replies += [f"KIND_1–{kind}", f"({kind})", f"{kind}-Fest", f"{kind}_", f"{kind}: ja"]
    for reply in replies:
        assert pair(reply) is None, reply
    for reply in (kind.capitalize(), kind.lower(), f"an {kind.capitalize()}", f"{kind.capitalize()}ergarten"):
        assert pair(reply) == (reply,)  # ordinary German
    monkeypatch.setattr(privacy, "_ALMOST", privacy._ALMOST[:1])
    assert pair(f"an {kind}") == (f"an {kind}",)  # null control


def test_a_number_without_its_placeholder_is_invalid() -> None:
    assert [pair(reply) for reply in ("_1", "an _1", "**_1**", "Eltern/_1", "KIND_1 und _2")] == [None] * 5


@pytest.mark.parametrize("kind", privacy._KINDS)
def test_the_filter_never_sends_a_kind_in_capitals_without_a_number(kind: str) -> None:
    result = send(f"heute {kind}", names=(MIKA,))
    assert isinstance(result, Filtered) and result.texts == (f"heute {kind.capitalize()}",)
    assert privacy.restore(result, [(result.texts[0], 100)]) is not None
    assert as_typed(f"heute {kind}", kind.capitalize(), names=(MIKA,)) == kind


MIA = person("Mia Muster", "Kind", "Miki")


def as_typed(text: str, piece_: str, names: tuple[privacy.Name, ...] = (MIA,), run: str = "verstehen") -> str | None:
    result = send(text, names=names, run=run)
    assert isinstance(result, Filtered) and result.texts[0].count(piece_) == 1, (result, piece_)
    start = result.texts[0].index(piece_)
    return privacy.as_typed(result, 0, start, start + len(piece_))


@pytest.mark.parametrize(
    ("text", "sent", "want"),
    [
        ("an Mia's Laterne denken", "an KIND_1 Laterne", "an Mia's Laterne"),
        ("morgen mikis  Kuchen\u200b holen", "KIND_1 Kuchen", "mikis Kuchen"),
        ("Miki und Mia und Mia Muster", "KIND_1 und KIND_1 und KIND_1", "Miki und Mia und Mia Muster"),
        ("(Mia) Kuchen, 15 Uhr", "(KIND_1) Kuchen, 15", "(Mia) Kuchen, 15"),
        ("Kuchen am 3. Jan", "3. Januar", "3. Jan"),
        ("ja 🎉 Mia\n\n\n\nKuchen", "KIND_1\n\nKuchen", "Mia\n\n\n\nKuchen"),
        ("Kuchen Gartenstraße 5 morgen", "ADRESSE_1", "Gartenstraße 5"),
        ("Kuchen holen", "Kuchen", "Kuchen"),
    ],
)
def test_a_message_comes_back_as_typed(text: str, sent: str, want: str) -> None:
    assert as_typed(text, sent) == want


@pytest.mark.usefixtures("real_words")
def test_a_word_made_from_a_name_comes_back_as_typed() -> None:
    assert as_typed("die Miakuchen holen", "KIND_1-kuchen holen") == "Miakuchen holen"


def test_every_other_run_keeps_the_name_of_the_list() -> None:
    for run in privacy.RUNS:
        result = send("an Mikis Laterne", names=(MIA,), run=run)
        assert isinstance(result, Filtered) and result.texts == ("an KIND_1 Laterne",)
        assert privacy.restore(result, [("an KIND_1 Laterne", 100)]) == ("an Mia Muster Laterne",)
        if run == "verstehen":
            assert privacy.as_typed(result, 0, 0, 17) == "an Mikis Laterne"
            continue
        with pytest.raises(ValueError, match="^only a message comes back as typed$"):
            privacy.as_typed(result, 0, 0, 17)
        assert result._typed == ()  # type: ignore[attr-defined]


def test_a_piece_that_cuts_a_placeholder_or_is_none_is_refused() -> None:
    result = send("an Mia Laterne", names=(MIA,))
    assert isinstance(result, Filtered) and result.texts == ("an KIND_1 Laterne",)
    assert [privacy.as_typed(result, 0, *cut) for cut in ((0, 6), (5, 17), (3, 8), (2, 3), (4, 4))] == [None] * 5
    assert privacy.as_typed(result, 0, 2, 10) == "Mia"  # null control: the spaces around it do not matter
    for cut in ((-1, 3), (3, 2), (0, 18)):
        with pytest.raises(ValueError, match="^no piece of this text$"):
            privacy.as_typed(result, 0, *cut)
    for index in (-1, len(result.texts), "0", None, True):
        with pytest.raises(ValueError, match="^no such text$"):
            privacy.as_typed(result, index, 0, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="^no such text$"):
        privacy.as_typed(result, 0, "0", 1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        privacy.as_typed("KIND_1", 0, 0, 6)  # type: ignore[arg-type]


def test_the_value_carries_its_names_and_plain_words_as_copies() -> None:
    names, plain = [MIA], ["Laterne", "GEHEIMWORT"]
    result = privacy.outgoing(
        "wochenausblick", [piece("Mia Kuchen")], names=names, plain_words=plain, asked_by=1, today=date(2026, 12, 22),
        birthday=None,
    )  # fmt: skip
    assert isinstance(result, Filtered)
    names.clear()
    plain.append("Kuchen")
    assert result.names == (MIA,) and result.plain_words == ("Laterne", "GEHEIMWORT")
    assert type(result.names) is tuple and type(result.plain_words) is tuple
    for field in ("names", "plain_words", "_names", "_plain", "_typed"):
        with pytest.raises(AttributeError):
            setattr(result, field, ())
    shown = repr(result) + str(result) + f"{result}" + repr([result]) + str(result.counts)
    assert "GEHEIMWORT" not in shown and "Mia" not in shown
    assert "GEHEIMWORT" in repr(result.plain_words)  # null control: the word would be seen
    empty = send("Kuchen", names=())
    assert isinstance(empty, Filtered) and (empty.names, empty.plain_words) == ((), ())


# ---- 15: fix round 5, what the message says, with the real word lists --------------------------------------------


@pytest.mark.usefixtures("real_words")
def test_a_colon_starts_a_sentence_but_a_surname_behind_it_is_a_name() -> None:
    for text in ("Offene Frage: Wer geht mit?", "Frage:\nWer kommt", "um 10:30: Wer kommt", 'Frage: "Wer kommt"'):
        assert out(text) == text
    for text in ("Kontakt: Stark", "Trainer: Groß", "Kontakt: Rosa", "Frage:Wer"):
        assert "UNBEKANNT_1" in out(text)


ON_THE_WAY = """Mika zum Ball|Mika zu Hause|Mika zu Besuch holen|Mika zu Bett|bring Mika zum Zug
mika zum ball|Mika vom Zug abholen|Mika zum Kind
Mika zum Koch|Mika zu Abend essen|Tante zum Zug bringen"""
FROM_A_PLACE = """Mia vom Berg|Mia zum Berg|mia vom berg|Mia zu Hohenfels|Mika vom Krähenbrink|Mika zum Winkel
Mia vom Stein|Frau zum Ball|Familie vom Berg|Mika von Koch|Mika von der Heide"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", ON_THE_WAY))
def test_a_noun_on_the_way_of_a_child_stays(text: str) -> None:
    result = out(text, names=(person("Mika"),))
    assert result == re.sub("mika", "KIND_1", text, flags=re.IGNORECASE)


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("word", ["Koch", "Braun", "Lange", "Klein", "Fuß", "Mittag", "Ende"])
def test_a_common_surname_behind_bare_zu_is_the_family(word: str) -> None:
    mika = (person("Mika"),)
    assert out(f"Mika zu {word} bringen", names=mika) == "KIND_1 zu UNBEKANNT_1 bringen"
    assert out(f"Mia zu {word}", names=mika) == "UNBEKANNT_1 zu UNBEKANNT_2"
    assert out(f"Mika zum {word} bringen", names=mika) == f"KIND_1 zum {word} bringen"  # null control: an article


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", FROM_A_PLACE))
def test_a_surname_that_names_a_place_is_hidden_behind_a_small_word(text: str) -> None:
    last = text.split()[-1]
    result = out(text, names=(person("Mika"),))
    assert "UNBEKANNT" in result and last not in result


# ---- 16: fix round 5, one decision for every street, with the real word lists ------------------------------------

PREPOSITIONS = (
    """am im ans ins zum zur vom beim aufm aufs hinterm hinters unterm unters überm übers ueberm vorm vors""".split()
)
PREPOSITIONS += [
    word + " der"
    for word in """an auf in hinter unter über ueber vor bei neben zu von aus durch gegenüber gegenueber nahe entlang
    zwischen oberhalb unterhalb""".split()
]
STREETS = ["krähenbrink", "alten krähenbrink", "bleiche", "Anger", "hohen alten Eiche", "alten\nmarkt", "Gartenstraße"]
SEPARATORS = [" ", "\n", " \n", "\n ", " \n ", " - ", ", ", ". ", ": ", " Nr. ", ", Hausnummer "]
NUMBERS = ["7", "120", "22b", "22 b", "12-14", "05"]
FOLLOWS = ["", ".", " Eingang links", " Hinterhaus", " dritter Stock", " 3. Stock", " klingeln", " Klingeln bei uns"]
FOLLOWS += [
    " Parkplatz ist da",
    " Bescheid sagen",
    " c/o Büro",
    " Samstag",
    " um 15 Uhr",
    " und dann Kuchen",
    " Tor 3",
    ", 45131 Essen",
]


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("street", STREETS)
def test_the_grid_of_streets_leaves_nothing_readable(street: str) -> None:
    """Every value of each side with every separator or every follower; the whole product is a script of its own."""
    rows = [(p, s, "7", "") for p in PREPOSITIONS for s in SEPARATORS]
    rows += [("an der", s, n, f) for s in SEPARATORS for n in NUMBERS for f in FOLLOWS]
    for preposition, separator, number, follows in rows:
        text = f"{preposition} {street}{separator}{number}{follows}"
        result = out(text, names=())
        assert re.match(r"(?:\w+ (?:der )?)?ADRESSE_1", result), (text, result)
        assert digits(result) == digits(follows.replace("45131", "")), (text, result)


ADDITIONS = """eingang hintereingang einfahrt hofeinfahrt zufahrt aufgang treppe treppenhaus hinterhaus vorderhaus
seitenhaus gartenhaus haus gebäude nebengebäude seitenflügel flügel anbau halle hinterhof innenhof hof stock stockwerk
etage geschoss erdgeschoss obergeschoss dachgeschoss untergeschoss souterrain parterre keller eg og ug dg links rechts
mitte oben unten hinten vorne innen ecke rückseite tor hoftor tür haustür block wohnung apartment app zimmer büro laden
klingel klingeln klingelschild briefkasten parkplatz spielplatz tiefgarage garage bescheid abholen treffen treffpunkt
warten parken läuten klopfen anrufen melden geburtstag training party grillen termin oma vater fest feier
mika müller samstag morgen dritter zweite nachmittags angeln turnen
ausladen eislaufen"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("word", ADDITIONS.split())
def test_what_is_no_plural_counts_nothing(word: str) -> None:
    for text in (f"am anger 7 {word}", f"am Anger 7 {word.capitalize()}", f"Rosengarten 3 {word.capitalize()}"):
        assert out(text, names=()).startswith("ADRESSE_1"), text
    assert out(f"Goethestraße zwölf {word.capitalize()}", names=()).startswith("ADRESSE_1")


COUNTED = """im Garten 3 Kinder|im garten 3 kinder|Im Keller 3 Decken holen|zum Fest 20 Muffins|vom Keller 2 Kisten
in der Schule. 3 Kinder kommen|am Parkplatz, 3 Stunden|Am Spielplatz: 4 Kinder|am Spielplatz. 3 kinder|am Parkplatz, 5 €
über der Tür 3 Haken|vom Schwimmen 16"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", COUNTED))
def test_a_counted_thing_behind_a_place_stays(text: str) -> None:
    assert out(text, names=()) == text


@pytest.mark.usefixtures("real_words")
def test_a_mark_ends_the_street_only_in_front_of_a_counted_thing() -> None:
    for text in ("Am Spielplatz, 3", "Am Spielplatz. 3 klingeln", "Goethestr. 3 Kinder", "Am Spielplatz, Nr. 3 Kinder"):
        assert "ADRESSE_1" in out(text, names=()), text


PHONES = """unter der Nummer 017 12 34|beim Hausmeister 021 34 56|bei der Oma 030 45 67
im Büro 030 45 67|im Hort 021 34 56
beim Hausmeister 0171 23456 Bescheid geben|am Anger 021/34-56|Am Spielplatz 030 45 67"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", PHONES))
def test_a_street_never_takes_the_front_of_a_phone_number(text: str) -> None:
    result = out(text, names=())
    assert "TELEFON_1" in result and "ADRESSE" not in result and digits(result) == []


@pytest.mark.usefixtures("real_words")
def test_a_long_number_behind_a_street_is_hidden_as_a_whole() -> None:
    assert out("beim Hausmeister 345 67 89 melden", names=()) == "ADRESSE_1 melden"
    assert out("am Anger 7, 0171 2345678", names=()) == "ADRESSE_1, TELEFON_1"
    assert out("am Anger 7 0171 2345678", names=()) == "ADRESSE_1 TELEFON_1"
    assert out("Am Spielplatz 5 45131 Essen", names=()) == "Am ADRESSE_1 ADRESSE_2"
    assert out("Tel. 030 456, 45131 Essen", names=()) == "Tel. TELEFON_1, ADRESSE_1"
    assert out("Tel. 030 4567890 45131 Essen", names=()) == "Tel. TELEFON_1 ADRESSE_1"
    assert out("Tel. 030 4567890, 45131 Essen", names=()) == "Tel. TELEFON_1, ADRESSE_1"


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("gap", ["\n", " \n", "\n ", " \n "])
def test_a_line_break_inside_a_street_changes_nothing(gap: str) -> None:
    for text in (f"unterhalb{gap}der{gap}hohen{gap}alten{gap}mühle{gap}5", f"an{gap}der{gap}Bleiche{gap}22"):
        assert out(text, names=()) == "ADRESSE_1", text
    for text in (f"Hohe{gap}Straße 5", f"hohe{gap}straße zwölf", f"Hohe{gap}Straße Nr. zwölf"):
        assert out(text, names=()) == "ADRESSE_1", text


@pytest.mark.usefixtures("real_words")
def test_small_things_behind_a_street_with_a_capital_do_not_count() -> None:
    assert out("An der Bleiche 22 pakete abholen", names=()) == "ADRESSE_1 pakete abholen"
    assert out("Über der Bleiche 22 pakete abholen", names=()) == "ADRESSE_1 pakete abholen"
    assert out("an der bleiche 22 fragen", names=()) == "ADRESSE_1 fragen"
    assert out("an der bleiche 45 november", names=()) == "ADRESSE_1 november"
    assert out("An der Bleiche 22 Pakete abholen", names=()) == "An der Bleiche 22 Pakete abholen"  # known gap


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("number", ["22b", "22 B", "Nr. 22", "Hausnummer 22", "12-14a"])
def test_white_space_behind_an_adjective_is_one_separator(number: str) -> None:
    for gap in ("\n", " \n", "\n ", " \n ", "-"):
        assert out(f"an der alten{gap}bleiche {number}", names=()) == "ADRESSE_1"


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("number", ["22b", "22 B", "Nr. 22", "Hausnummer 22", "12-14a"])
def test_a_sure_house_number_counts_nothing(number: str) -> None:
    for place in ("An der Bleiche", "an der bleiche", "Am Spielplatz,"):
        result = out(f"{place} {number} Pakete abholen", names=())
        assert "ADRESSE_1" in result and digits(result) == [], result
    assert out("An der Bleiche 12-14 Pakete abholen", names=()) == "An der Bleiche 12-14 Pakete abholen"  # null control
    assert out("in der Schule 5 kg Obst", names=()) == "in der Schule 5 kg Obst"


PLURALS = """Kinder Kuchen Pakete Muffins Eier Decken Kisten Flaschen Brötchen Freunde Gäste Stühle Tüten Personen Leute
Erwachsene Teller Löffel Bücher Karten Fotos Autos Bälle Schuhe Socken Jacken Kerzen Laternen Gläser Äpfel Windeln Hefte
Eltern Mädchen Betten Handtücher Blumen Fahrräder Termine Kekse Salate Säfte Stück Paar Punkte Tore Euro"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("word", PLURALS.split())
def test_a_plural_behind_a_known_place_is_counted(word: str) -> None:
    for text in (
        f"im Garten 3 {word}",
        f"Im Garten, 3 {word}",
        f"am Spielplatz. 3 {word}",
        f"am Spielplatz drei {word}",
    ):
        assert out(text, names=()) == text


@pytest.mark.usefixtures("real_words")
def test_a_place_with_a_capital_hides_small_things_and_sure_numbers() -> None:
    assert out("Rosengarten 3 kinder", names=()) == "ADRESSE_1 kinder"
    assert out("Rosengarten 3b Kinder", names=()) == "ADRESSE_1 Kinder"
    assert out("Obstgarten 3 Kinder", names=()) == "Obstgarten 3 Kinder"  # null control


STREET_AND_COUNT = """Bahnhofstraße, 12 Treppen|Wir wohnen Bahnhofstraße, 12 Treppen hoch|Hauptstraße. 12 Kinder kommen
Adresse: Bahnhofstraße: 5 Stufen|Treffpunkt: Hauptstraße, 12 Personen|am alten Markt, 12 Kinder|am alten weg; 12 kinder
Hauptstraße 12 Euro|Hauptstraße? zwölf Kinder|in der langen straße! 12 stunden|Neuer Weg 12 Kinder|am markt 12 pakete"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", STREET_AND_COUNT))
def test_a_street_word_keeps_its_number_in_front_of_things(text: str) -> None:
    result = out(text, names=())
    assert "ADRESSE_1" in result and digits(result) == [] and not re.search("zwölf|traße|arkt|[Ww]eg", result), result


@pytest.mark.usefixtures("real_words")
def test_a_way_without_a_name_is_no_street() -> None:
    for text in ("auf dem weg 2 pakete holen", "auf dem weg, 10 minuten", "Bin auf dem Weg! 10 Minuten"):
        assert out(text, names=()) == text
    assert out("auf dem neuen weg 10", names=()) == "auf dem ADRESSE_1"  # null control


# ---- a house number further behind its street (part V1d) ------------------------------------------------------------

HOUSE_FURTHER_ON = """Hauptstraße Eingang 7|Hauptstraße HNr. 7|Straße, 17. Juni 7|Straße des großen 17. Juni 7
Hauptstraße, das Haus Nr. 7|Hauptstraße, im Haus mit der Nummer 7|Hauptstraße Haus No 7|Hauptstraße Haus-Nr. 7
Hauptstraße Hsnr. 7|Hauptstraße Hs. 7|Hauptstraße, linkes Haus, die 7|Hauptstraße, die Hausnummer ist die 7
Hauptstraße, die Hausnummer ist 7
Hauptstraße, Haus sieben|Hauptstraße, Eingang sieben|Hauptstraße, Aufgang 7 b|Hauptstraße, Block 7-9
Hauptstraße, Tor 7 Kinder warten|Hauptstraße (Eingang 7)|Hauptstraße – Eingang 7|Hauptstraße, Hinterhaus, 7b
Hauptstraße, neben der 7|Hauptstraße, gegenüber von 7|Hauptstraße, rechts, 7|Hauptstraße, geg. Kirche, 7
Hauptstraße§Eingang 7|Hauptstraße, links 7§Kinder abholen|Hauptstraße, links 7 liebe Grüße
Hauptstraße, das gelbe Haus an der Ecke bei der Kirche ist die 7|Lindenallee, das gelbe Haus mit der 7
hauptstraße, eingang 7|HAUPTSTRASSE, EINGANG 7|Goethestr., Eingang 7|Alter Markt, Eingang 7|Berliner Ring, Aufgang 7
August Bebel-Straße, Eingang 7|Hauptstraße, dort 2 Kinder klingeln, Eingang 7
Hauptstraße, dort ganz hinten Nr. 7|Hauptstraße, das ist die Nummer 7|Hauptstraße, die Nummer ist 7
Hauptstraße, bei Familie Kneller 7|Hauptstraße bei Familie Kneller Nr. 7|Hauptstraße, bei Mika Muster 7
Hauptstraße, Familie Rose Kneller 7|hauptstraße bei familie kneller 7|Hauptstraße, Adresse 7|Hauptstraße, Anschrift 7
Hauptstraße, die sieben|Hauptstraße, die 7. bitte klingeln|Hauptstraße, die 7. danke|Hauptstraße, Häuser 7
Hauptstraße, Hausnummern 7|Hauptstraße, und zwar in der 7|Hauptstraße, und zwar die 7|Haupt Straße, die 7
Hauptstraße, gleich links bei Rose Kneller 7|hauptstraße, gleich links bei kneller 7
Hauptstraße, gleich hinten links, Haus sieben|Hauptstraße, hinten rechts, Familie Kneller 7
Hauptstraße, dort ganz hinten, Adresse 7|Hauptstraße, dort ganz hinten, Anschrift 7
Hauptstraße, dort ganz hinten, Hausnummern 7|Hauptstraße, dort ganz hinten, Häuser 7
Schillerplatz, Eingang 7|Platz der Republik, Haus 7|Karl-Marx-Platz, die 7|Platz der Republik, die 7
Kneller Weg, die 7|Alter Markt, die 7
Karl-Marx-Platz, links 7|Alter Markt, links 7|Platz der Republik, links 7"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", HOUSE_FURTHER_ON))
def test_a_house_number_further_behind_its_street_is_hidden_with_it(text: str) -> None:
    text = text.replace("§", "\n")
    result = out(text, names=())
    assert result.startswith("ADRESSE_1") and digits(result) == [], result
    assert not re.search("Haupt|traße|allee|sieben|Markt|Ring|Bebel|latz|Weg|Kneller|kneller", result), result


@pytest.mark.usefixtures("real_words")
def test_the_second_number_stays_without_its_street() -> None:
    assert out("Hauptstraße, Hausnummern 7 und 9", names=()) == "ADRESSE_1 und 9"


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Die 7 in der Hauptstraße", "Die ADRESSE_1"),
        ("Wir sind die 7a in der Hauptstraße", "Wir sind die ADRESSE_1"),
        ("Paket an die 7 am Alten Markt", "Paket an die ADRESSE_1"),
        ("Haus sieben in der Hauptstraße", "ADRESSE_1"),
        ("Die sieben in der Hauptstraße", "Die ADRESSE_1"),
        ("Hausnummern 7 und 9 in der Hauptstraße", "Hausnummern ADRESSE_1"),
        ("Klingel 7 in der Hauptstraße", "Klingel ADRESSE_1"),
        ("Anbau 7 im Kirchweg", "Anbau ADRESSE_1"),
        ("Die 7 ist in der Hauptstraße", "Die ADRESSE_1"),
        ("Die Nummer 7 liegt an der Hauptstraße", "Die Nummer ADRESSE_1"),
        ("Unsere 7 in der Hauptstraße", "Unsere ADRESSE_1"),
        ("Neben eurer 7 in der Hauptstraße", "Neben eurer ADRESSE_1"),
        ("Die 7 im Heimweg", "Die ADRESSE_1"),
        # null control: without the small word in front it may be a time or a count
        ("Treffen um 7 in der Hauptstraße", "Treffen um 7 in der Hauptstraße"),
        ("Treffen 7 in der Hauptstraße", "Treffen 7 in der Hauptstraße"),
        ("Mika ist 7 in der Hauptstraße", "KIND_1 ist 7 in der Hauptstraße"),
        ("Die 7 Kinder in der Hauptstraße", "Die 7 Kinder in der Hauptstraße"),
    ],
)
def test_a_house_number_in_front_of_its_street(text: str, want: str) -> None:
    assert out(text) == want


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Kurs im Gartenweg ab 12. Januar um 9 Uhr, Haus 7", "Kurs im ADRESSE_1 ab 12. Januar um 9 Uhr, ADRESSE_2"),
        ("Fest in der Gartenstraße, Samstag um 15:30, Haus 7", "Fest in der ADRESSE_1, Samstag um 15:30, ADRESSE_2"),
        # a street word alone may have the date in its name
        ("Straße, 17. Juni, Haus 7", "ADRESSE_1"),
    ],
)
def test_a_date_or_time_between_street_and_house_stays_readable(text: str, want: str) -> None:
    assert out(text, names=()) == want


NAMES_IN_WORDS = [  # (kind, as listed, as typed)
    *[("Ort", n, n) for n in ("Hauptstraße 7", "Bergstraße 12", "Zehn Morgen 7", "Zehn Morgen", "Straße des 17. Juni")],
    *[("Ort", n, n) for n in ("Omas Garten", "Haus 3", "Am Alten Markt 5", "Hof der Tanten", "Wohnung am Ring 4")],
    ("Ort", "Hauptstraße 7", "Haupt Straße"),
    ("Ort", "Hauptstraße 7", "haupt straße"),
    ("Ort", "Bergstraße 12", "Berg Straße"),
    ("Ort", "Zehn Morgen 7", "zehn morgen"),
    *[("Einrichtung", n, n) for n in ("Haus für Kinder am Markt", "Kita am Park 3", "Grundschule Alter Weg")],
    *[("Einrichtung", n, n) for n in ("Verein von 1904", "Station 3 b", "Kita Sonnenschein", "Schule im Hof")],
    *[("Praxis", n, n) for n in ("Praxis Dr. Fuchs am Wall", "Praxis am Ufer")],
    *[("Person", n, n) for n in ("Mika Muster", "Rose Marie Koch", "Erna von der Heide")],
]
SHAPES = """a@b.de|www.muster.de|0171 2345678|+49 171 2345678|DE89 3704 0044 0532 0130 00|DU-AB 123|47051 Duisburg
123456789|3.4.2019|3.4.|3. April|3. April 2027|April 2019|17. Juni|geboren 3.4.2019|7 Uhr|15:30|um 15.30 Uhr|7 h|7|7a|12
die 7|Nr. 7|Haus 7|Eingang 7|die sieben|Straße 7|Markt 7|Weg 7|Gasse, Haus 7|Hauptstraße 7|Hauptstraße, Eingang 7
Koch-Straße 5|Lange Straße 5|und zwar in der 7|Die 7 in der|Haus 7,|Nr. 7 am|3 Kinder|5 Euro"""


def _rest_of_the_name(shown: str, text: str, typed: str) -> list[str]:
    """The words of a typed name that can be read more often than the text without the name has them."""
    beside = text.replace(typed, " ", 1)
    found = [(w, rf"(?<![^\W\d_]){w}(?![^\W\d_])") for w in re.findall(r"[^\W\d_]{3,}", typed)]
    return [w for w, shape in found if len(re.findall(shape, plain_part(shown))) > len(re.findall(shape, beside))]


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("joint", [" ", ", ", "-", "/", "\n", ""])
def test_no_pattern_cuts_a_listed_name(joint: str) -> None:
    """Every listed name of several words with every pattern in front and behind: no word of the name is left over."""
    left, sent = [], 0
    for (kind, listed, typed), shape in product(NAMES_IN_WORDS, re.split(r"[|\n]", SHAPES)):
        for text in (typed + joint + shape, shape + joint + typed, f"{shape}{joint}{typed}{joint}{shape}"):
            if joint == "" and (re.search(r"[^\W\d_]", shape) or typed[-1].isdigit()):
                continue  # letters joined to letters make another word, digits to digits another number
            result = send(text, names=(Name(kind, listed, (), "", None),))
            if isinstance(result, Filtered):  # a practice next to some words is a matter of health
                sent += 1
                if rest := _rest_of_the_name(result.texts[0], text, typed):
                    left.append((listed, text, result.texts[0], rest))
    assert left == []
    assert sent > (1000 if joint else 300)


SHARED = [  # (one name, another that begins with its last word, both typed as one)
    (("Einrichtung", "Kita Sonne"), ("Einrichtung", "Sonne für Kinder am Markt"), "Kita Sonne für Kinder am Markt"),
    (("Ort", "Omas Garten"), ("Ort", "Garten der Tanten"), "Omas Garten der Tanten"),
    (("Ort", "Haus 3"), ("Einrichtung", "3 Zwerge vom Berg"), "Haus 3 Zwerge vom Berg"),
    (("Ort", "Insel am Ufer"), ("Ort", "Ufer der Enten"), "Insel am Ufer der Enten"),
]
CUTS_IN_FRONT = ["47051 ", "www.muster.de/", "https://muster.de/", "x@"]
CUTS_BEHIND = ["-Straße 5", "@muster.de", ".de", "-Platz, Haus 7", ""]


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(("one", "other", "typed"), SHARED)
def test_two_listed_names_that_share_a_word_are_not_cut(
    one: tuple[str, str], other: tuple[str, str], typed: str
) -> None:
    """Where a pattern cuts one of them, nothing of either is left, from whatever side the pattern comes."""
    names = [Name(kind, name, (), "", None) for kind, name in (one, other)]
    left = []
    for front, behind in product(["", *CUTS_IN_FRONT], CUTS_BEHIND):
        text = f"{front}{typed}{behind}"
        if rest := (front or behind) and _rest_of_the_name(out(text, names=names), text, typed):
            left.append((text, rest))
    assert left == []


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("name", ["Mika Muster", "Jo Li"])
def test_a_name_repeated_over_the_whole_text_stays_fast(name: str) -> None:
    """A person is known the other way round too, so the text is one long chain of names that share a word."""
    text = (name + " ") * (4096 // (len(name) + 1))
    start = time.perf_counter()
    result = send(text, names=(Name("Person", name, (), "Kind", None),))
    assert time.perf_counter() - start < 2
    assert isinstance(result, Filtered) and set(result.texts[0].split()) == {"KIND_1"}


@pytest.mark.usefixtures("real_words")
def test_a_chain_that_is_remembered_changes_no_result(monkeypatch: pytest.MonkeyPatch) -> None:
    fronts = ["", "47051 ", "www.muster.de/", "um 9 Uhr ", "am 3. April ", "Hauptstraße, "]
    ends = ["", "-Straße 5", "@muster.de", " Uhr", ". April", ", Eingang 7", " 7"]
    cases = [([Name(kind, name, (), "", None) for kind, name in (one, other)], typed) for one, other, typed in SHARED]
    person = [Name("Person", "Mika Muster", (), "Kind", None)]
    cases += [(person, "Mika Muster Mika Muster Mika"), (person, "Muster Mika 3.4. Mika Muster")]
    dated = [Name("Ort", "Haus 14.12.", (), "", None), Name("Ort", "12 Haus", (), "", None)]
    cases += [(dated, "Haus 14.12. Haus 14.12"), (dated, "Haus 14.12 Haus 3 Haus 14.12")]
    texts = [(names, f + t + m + t + e) for names, t in cases for f, m, e in product(fronts, [" ", ", 7 Uhr "], ends)]

    def results() -> list[tuple[str, ...] | str]:
        found = [send(text, names=names) for names, text in texts]
        return [tuple(r.texts) if isinstance(r, Filtered) else r.reason for r in found]

    fast = results()
    monkeypatch.setattr(privacy._Claims, "_is_free", lambda *_: False)
    assert fast == results()


def _run_of_names(shapes: tuple[str, ...], turn: int) -> tuple[list[Name], str]:
    """Listed entries, each beginning with the last word of the one before, and the run of them as typed."""
    heads = iter("Turnverein Ahorn Falken Krähen Distel".split())
    ways = iter("Birkenweg Lindenstraße Heuweg Schillerplatz".split())
    kinds = ["Ort", "Einrichtung", "Person", "Einrichtung", "Ort"]
    typed, names = next(heads), []
    for i, shape in enumerate(shapes):
        shared, way = typed.split()[-1], next(ways)
        head = next(heads)
        more = {"name": head, "long": f"{head} am {way}", "address": f"{way} {7 + i}", "way": way}[shape]
        names.append(Name(kinds[(turn + i) % 5], f"{shared} {more}", (), "", None))
        typed += " " + more
    return names[:: -1 if turn % 2 else 1], typed


@pytest.mark.usefixtures("real_words")
def test_a_run_of_listed_names_comes_back_whole() -> None:
    """The placeholder of a run means all of its words, not only the first entry; where one is cut, none is readable."""
    lost, left, turn = [], [], 0
    runs = [shapes for n in (2, 3, 4) for shapes in product(["name", "long", "address", "way"], repeat=n)]
    for shapes, front, end in product(runs, ["", "47051 ", "www.muster.de/"], ["", " am Montag", " 7", ", Haus 7"]):
        turn += 1
        names, typed = _run_of_names(shapes, turn)
        text = front + typed + end
        result = send(text, names=names)
        assert isinstance(result, Filtered), text
        if "LINK" in result.texts[0]:  # a reply never brings a link back: its meaning is looked at itself
            back = " ".join(result._back.values()) + end  # type: ignore[attr-defined]
        else:
            [back] = privacy.restore(result, [(result.texts[0], 1000)]) or ("",)
        if Counter(re.findall(r"\w+", text)) - Counter(re.findall(r"\w+", back)):
            lost.append((text, result.texts[0], back))
        if front and (rest := _rest_of_the_name(result.texts[0], text, typed)):
            left.append((text, result.texts[0], rest))
    assert lost == []
    assert left == []


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("order", [1, -1])
def test_an_institution_and_an_address_that_share_a_word(order: int) -> None:
    names = [Name("Einrichtung", "Turnverein Ahorn", (), "", None), Name("Ort", "Ahorn Birkenweg 5", (), "", None)]
    result = send("Fest im Turnverein Ahorn Birkenweg 5", names=names[::order])
    assert isinstance(result, Filtered) and result.texts[0] == "Fest im ADRESSE_1"
    assert privacy.restore(result, [("ADRESSE_1", 100)]) == ("Turnverein Ahorn Birkenweg 5",)


NAMES_WITH_A_NUMBER = """Haus 14.12.|Haus 14.12|Haus 3|Verein 3. April|Verein 3.4.2019|Verein von 1904|Halle 24.12.
Fest am 1. Mai|Zimmer 15.30|Haus 7/9|Gruppe 3-5|Hof 7a|Station 3 b"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("name", re.split(r"[|\n]", NAMES_WITH_A_NUMBER))
def test_no_number_of_a_listed_name_is_torn(name: str) -> None:
    """The numbers of the name are hidden, or all of them stay in a time or a date that goes on behind the name."""
    left = []
    for shape, joint in product(["", *re.split(r"[|\n]", SHAPES), "Uhr", "2027", "und 15.12."], [" ", ", ", "\n"]):
        text = f"{name}{joint}{shape}"
        result = send(text, names=(Name("Ort", name, (), "", None),))
        if isinstance(result, Filtered):
            shown = result.texts[0]
            if re.match(r"[A-Z]+_[0-9]+[^\w\s]{0,2}[0-9]", shown):
                left.append((text, shown))
    assert left == []


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("kind", "listed", "text", "want"),
    [
        ("Ort", "Haus 14.12.", "Haus 14.12., die 7", "ORT_1., die 7"),
        ("Ort", "Haus 14.12.", "Haus 14.12.", "ORT_1."),
        ("Ort", "Hauptstraße 7", "Wir sind Haupt Straße, die 7", "Wir sind ADRESSE_1"),
        ("Ort", "Hauptstraße 7", "wir sind in der haupt straße, eingang 7", "wir sind in der ADRESSE_1"),
        ("Ort", "Bergstraße 12", "Berg Straße, die 12", "ADRESSE_1"),
        ("Einrichtung", "Haus für Kinder am Markt", "Fest im Haus für Kinder am Markt, Eingang 7", "Fest im ADRESSE_1"),
        ("Einrichtung", "Haus für Kinder am Markt", "Fest im Haus für Kinder am Markt 7", "Fest im ADRESSE_1"),
        ("Einrichtung", "Haus für Kinder am Markt", "Haus für Kinder am Markt 7 Uhr", "EINRICHTUNG_1 7 Uhr"),
        ("Ort", "Zehn Morgen 7", "Zehn Morgen, Eingang 7", "ADRESSE_1"),
        ("Ort", "Zehn Morgen 7", "Zehn Morgen 7", "ORT_1"),
        # a time or a date stays behind the words of a name that ends in a number
        ("Ort", "Haus 3", "Haus 3 Uhr", "ORT_1 3 Uhr"),
        ("Ort", "Haus 3", "Haus 3. April", "ORT_1 3. April"),
        ("Ort", "Straße des 17. Juni", "Straße des 17. Juni", "ORT_1"),
        # the words of a person are listed for themselves
        ("Person", "Mika Muster", "Mika Muster Straße 5", "KIND_1 ADRESSE_1"),
    ],
)
def test_a_pattern_that_touches_a_listed_name(kind: str, listed: str, text: str, want: str) -> None:
    assert out(text, names=(Name(kind, listed, (), "Kind" if kind == "Person" else "", None),)) == want


SOMETHING_ELSE = """Hauptstraße, dort 3 Kinder abholen|Hauptstraße, dort 3 neue Kinder abholen|Hauptstraße, Kuchen für 8
Hauptstraße, offen ab 9|Hauptstraße, offen bis 9|Hauptstraße, Treffen um 9|Hauptstraße, offen von 9 bis 12
Hauptstraße, Treffen 9 Uhr|Hauptstraße, Treffen 9:30|Hauptstraße, Eingang um 7|Hauptstraße, Montag 9
Hauptstraße, Markt am 9. Juni|Hauptstraße, Eintritt 5 Euro|Hauptstraße, Eintritt 5,50|Hauptstraße, Eintritt € 5
Hauptstraße, noch 300 m|Hauptstraße, noch etwa 5 km|Hauptstraße, dann Bus 7|Hauptstraße, dann Linie 7
Hauptstraße, Mika wird 7|Hauptstraße, Mika ist 7|Hauptstraße, Mika ist 7 Jahre alt|Hauptstraße, Mika ist jetzt 7
Hauptstraße, fertig 2027|Hauptstraße, Seife 2x|Hauptstraße, Wohnung 3. Stock|Hauptstraße, Brot 500 g
Hauptstraße, Zimmer 7|Hauptstraße, Tempo 30|Hauptstraße, linkes Tor, 3 Kinder warten|auf dem Weg, bin in 10 da
Hauptstraße! Dort 7|Hauptstraße, warten. Dort 7|Hauptstraße, warten§Dort 7
Hauptstraße, dort warten Oma und Opa heute auf 7|Hauptstraße, die sieben Zwerge
am Spielplatz, dort 7|am Waldspielplatz, dort 7|in der Schule, dort 7
Hauptstraße, Heft 2 kaufen|Hauptstraße, Preis 25|Hauptstraße, Preis: 25
Hauptstraße: Eier 6|Hauptstraße, dann die 2. rechts
Hauptstraße, dort 5 €|Hauptstraße, dort 5€|Hauptstraße, dort 20 %|Hauptstraße, dort 2x|Hauptstraße, morgen 9
Hauptstraße, zwischen 8 und 12|Hauptstraße, Lied 5 und 6"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", SOMETHING_ELSE))
def test_a_number_that_the_text_explains_stays_behind_a_street(text: str) -> None:
    text = text.replace("§", "\n")
    result = out(text, names=(MIKA,))
    assert "ADRESSE" not in result and digits(result) == digits(text), result


@pytest.mark.usefixtures("real_words")
def test_only_two_words_may_stand_between_unless_a_house_is_named() -> None:
    assert out("Hauptstraße, ganz hinten 7", names=()) == "ADRESSE_1"
    assert out("Hauptstraße, dort ganz hinten 7", names=()) == "Hauptstraße, dort ganz hinten 7"
    assert out("Hauptstraße, dort ganz hinten Eingang 7", names=()) == "ADRESSE_1"


@pytest.mark.usefixtures("real_words")
def test_a_phone_number_behind_a_street_is_hidden_as_one() -> None:
    assert out("Hauptstraße, Oma 0171 2345678", names=()) == "Hauptstraße, Oma TELEFON_1"
    assert out("Hauptstraße, Eingang 7 0171 2345678", names=()) == "Hauptstraße, Eingang KENNNUMMER_1"
    assert out("Hauptstraße, Oma 0171 2345678, Eingang 7", names=()) == "ADRESSE_1"
    # behind something hidden only a word like "Eingang" still speaks of the street
    assert out("Hauptstraße, Oma 0171 2345678, die 7", names=()) == "Hauptstraße, Oma TELEFON_1, die 7"


@pytest.mark.usefixtures("real_words")
def test_a_house_number_is_not_taken_out_of_a_row_of_numbers() -> None:
    """The rest of a torn row is too short for the number rule and would leave."""
    for text in (
        "Hauptstraße, Heft 1 2 3 4 5",
        "Hauptstraße, Haus 1 2 3 4 5",
        "Hauptstraße, die 12 12 7",
        "Weg, die 7-9 7-9",
    ):
        assert digits(out(text, names=())) == [], text


PARTS_OF_A_HOUSE = """Hinterhaus|Nebengebäude|Anbau|Neubau|Block|Villa|Bungalow|Turm|Garage|Grundstück|Wohnung|Apartment
Appartement|Studio|Erdgeschoss|Obergeschoss|Stockwerk|Stock|Etage|EG|Keller|Seitenflügel|Trakt|Rückseite|Ecke|Eingang
Seiteneingang|Aufgang|Zugang|Tor|Hoftor|Tür|Haustür|Pforte|Treppe|Aufzug|Einfahrt|Garten|Klingel|Türklingel|Glocke
Sprechanlage|Schild|Briefkasten|Postkasten|Familie|Kneller|Koch"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("noun", re.split(r"[|\n]", PARTS_OF_A_HOUSE))
@pytest.mark.parametrize("mark", ["", ":"])
def test_a_part_of_a_house_or_a_name_does_not_explain_the_number(noun: str, mark: str) -> None:
    result = out(f"Hauptstraße, {noun}{mark} 7", names=())
    assert result == "ADRESSE_1"
    # null control: another noun does
    assert out(f"Hauptstraße, Heft{mark} 7", names=()) == f"Hauptstraße, Heft{mark} 7"


NO_STREET = """bring mir 2 vom Bäcker|Bring mir 2 vom Bäcker|spring rein, sind 2|bin weg, brauche 2|Weg damit, sind 2
Platz für uns, sind 2|Kein Platz frei, sind 2|Der Ring passt, 2|Ehering, dort 7|Hering, dort 7|Arbeitsplatz, dort 7
Verkäufer, dort 7|Arbeitsmarkt, dort 7|Supermarkt, dort 7|Heimweg, dort 7|Abstieg, dort 7|Bahnsteig, dort 7
Wortschwall, dort 7|Orchestergraben, dort 7|Bagasse, dort 7"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", NO_STREET))
def test_a_word_that_is_no_way_by_itself_is_no_street(text: str) -> None:
    assert out(text, names=()) == text


DOUBTFUL_STREETS = """Heimweg|Umweg|Rückweg|Weihnachtsmarkt|Bahnsteig|Arbeitsplatz|Markt|Graben|Garten Weg|garten weg
Schul Weg|Markt Platz|Stadt Ring|Heu Markt|Wiesen Weg|Hafen Damm|Käufer"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("street", re.split(r"[|\n]", DOUBTFUL_STREETS))
@pytest.mark.parametrize("tail", ["das Haus Nr. 7", "Eingang 7", "dort ganz hinten Nummer 7", "die 7", "in der 7"])
def test_a_named_house_makes_every_such_word_a_street(street: str, tail: str) -> None:
    """ "Arbeitsplatz, dort 7" stays, see above; a house or "die 7" behind it says that it is a street."""
    assert out(f"{street}, {tail}", names=()) == "ADRESSE_1"


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", ["bring es zu Haus 7", "Arbeitsplatz, die 7 Kinder"])
def test_a_verb_or_a_counted_thing_stays_none_with_a_named_house(text: str) -> None:
    assert not out(text, names=()).startswith("ADRESSE"), text


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    "street",
    """Feldweg Schulweg Kirchplatz Marktplatz Sportplatz Heumarkt Fischmarkt Stadtring Hafendamm Rheinufer Wallgraben
    Königswall Hasenpfad Bahnhofstraße Sackgasse Lindenallee Uferpromenade Krähenring Schillerplatz
    Mühlensteig Planetenring Saturnring Schmitzring Diamantring Brandplatz Ehrenplatz Kolbenweg Kabelweg Tummelplatz
    Trödelmarkt Herbstmarkt""".split(),
)
def test_a_known_way_and_an_unknown_word_are_streets(street: str) -> None:
    """The null control of the table: what may be the name of a street stays one, known or not."""
    for text in (f"{street}, dort 7", f"{street.lower()}, dort 7"):
        assert digits(out(text, names=())) == [], text


def test_every_known_word_with_the_ending_of_a_street_is_decided() -> None:
    """Verbs aside, the table and the ways make up the whole vocabulary: a new word has to be looked at."""
    ends = "|".join([*privacy._NO_WAY, "stieg", "kamp"])
    known = {privacy._fold(w) for w in words.load().known if w[0].isupper() and re.search(rf"(?:{ends})\Z", w)}
    none = {w for w in known if w in privacy._NO_WAYS or w.endswith("aeufer")}
    assert privacy._NO_WAYS <= known
    assert (len(none), len(known - none)) == (412, 307)


@pytest.mark.usefixtures("real_words")
def test_a_noun_in_front_of_a_street_stays() -> None:
    assert out("Turnhalle Hauptstraße, die 7", names=()) == "Turnhalle ADRESSE_1"


@pytest.mark.usefixtures("real_words")
def test_the_word_in_front_of_a_street_is_not_torn_out_of_a_code() -> None:
    assert digits(out("Weg zur Mühle12Lange Straße, die 7", names=())) == []


ZEHN_MORGEN = Name("Ort", "Zehn Morgen", ("Omas Garten",), "", None)


@pytest.mark.usefixtures("real_words")
def test_a_listed_place_is_a_street_without_a_street_word() -> None:
    for text in ("Zehn Morgen 7", "Zehn Morgen, Eingang 7", "zehn morgen haus 7", "Omas Garten, die 7"):
        assert out(text, names=(ZEHN_MORGEN,)) == "ADRESSE_1", text
    anger = Name("Ort", "Am Anger", (), "", None)
    assert out("Paket zum Anger, Eingang 7", names=(anger,)) == "Paket zum ADRESSE_1"
    assert out("Zehn Morgen, 3 Kinder", names=(ZEHN_MORGEN,)) == "ORT_1, 3 Kinder"
    # one word of the place is not the place
    assert digits(out("Kommt morgen, Raum hat 7", names=(ZEHN_MORGEN,))) == ["7"]
    # null control: nobody has listed it, and two capital words are no street (residual)
    assert out("Zehn Morgen 7", names=()) == "Zehn Morgen 7"
    assert out("Zehn Morgen 7", names=(Name("Person", "Zehn Morgen", (), "Freund", None),)) == "PERSON_1 7"


@pytest.mark.usefixtures("real_words")
def test_the_words_between_street_and_number_come_back() -> None:
    result = send("Paket zur Hauptstraße, im Haus mit der Nummer 7, abgeben", names=())
    assert isinstance(result, Filtered) and result.texts == ("Paket zur ADRESSE_1, abgeben",)
    back = privacy.restore(result, [("ADRESSE_1", 100)])
    assert back == ("Hauptstraße, im Haus mit der Nummer 7",)


@pytest.mark.parametrize(
    "unit", ["Straße, links 7 ", "Straße, um 7 ", "Straße Haus ", "Zehn Morgen, um 7 ", "Straße, 3.4. "]
)
def test_4096_hostile_characters_take_little_time(unit: str) -> None:
    start = time.perf_counter()
    out((unit * 4096)[:4096], names=(MIKA, ZEHN_MORGEN))
    assert time.perf_counter() - start < 2


SEVERAL_DAYS = """12.03.April|am 3.-4.4. Fest|3./4.4.|3. und 4. April|vom 3. bis 5.4.|2.-3.4.|2., 3. und 4. April
vom Freitag, den 3. bis Samstag, den 4. April|April 2-3|dritten bis vierten April|3.4. bis 5.4.|30.3.-3.4.2027
3. sowie 4. April|im April am 3.|der 3. des Monats April|2.4. - 3.|1., 2., 3., 4., 5., 6., 7., 8. und 9. April"""


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", re.split(r"[|\n]", SEVERAL_DAYS))
def test_a_range_with_the_stored_birthday_leaves_as_one_date(text: str) -> None:
    result = out(text, names=(MIKA,))
    assert result.count("DATUM") == 1 and digits(result) == [] and not re.search("April|dritt|viert", result), result
    assert "DATUM" not in out(text, names=())  # null control: the birthday of nobody


@pytest.mark.usefixtures("real_words")
def test_several_days_next_to_a_birth_are_hidden() -> None:
    assert out("geboren 5. und 6. Mai", names=()) == "geboren DATUM_1"
    assert out("Lager 5. und 6. Mai", names=()) == "Lager 5. und 6. Mai"  # null control


@pytest.mark.parametrize(
    "unit",
    ["3. und ", "3.-", "3, ", "3.4.-", "April 3-", "dritten bis ", "3. bis Sa., den ", "3. so ", "April so "]
    + ["3.4.2019 4 ", "3.4.19-4", "11.10.16-4 ", "/4", "Weg 7/4 "],
)
def test_several_days_take_linear_time(unit: str) -> None:
    started = time.process_time()
    out(unit * (7_500 // len(unit)), names=(MIKA,))
    assert time.process_time() - started < 0.8


@pytest.mark.usefixtures("real_words")
def test_words_between_dates_stay_next_to_a_birthday_of_nobody() -> None:
    assert out("Geburtstag: 5. Klasse, 6. April", names=()) == "Geburtstag: 5. Klasse, DATUM_1"
    assert out("am 3. holt Oma ab, 6. April", names=(MIKA,)) == "am DATUM_1"  # the price: the words between go too


@pytest.mark.usefixtures("real_words")
def test_the_first_number_is_no_month() -> None:
    assert out("4.5.-3.6.", names=(MIKA,)) == "4.5.-3.6."
    assert out("4.-3.4.", names=(MIKA,)) == "DATUM_1"  # null control


@pytest.mark.usefixtures("real_words")
def test_the_month_of_a_birth_with_its_year_is_hidden() -> None:
    for text in ("04/19", "04/2019", "April 2019", "geboren im April 19", "2019-04"):
        result = out(f"Fotos {text}", names=(MIKA,))
        assert result.endswith("DATUM_1") and digits(result) == [] and "April" not in result
    assert out("Fotos 04/19", names=()) == "Fotos 04/19"  # null control: the birthday of nobody
    assert out("Fotos 05/19 und 5/19", names=(MIKA,)) == "Fotos 05/19 und 5/19"
    assert out("3. April, 14.4. Fest", names=(MIKA,)) == "DATUM_1, 14.4. Fest"  # "14" is a day here, no year
    assert out("Fotos 04/2027", names=(MIKA,)) == "Fotos 04/2027"
    assert out("April 19 Kinder, 4.19 Euro, 4:19", names=(MIKA,)) == "April 19 Kinder, 4.19 Euro, 4:19"
    for number in ("04/2027 5512", "55 04/2027", "geboren 04/2027"):  # no month of a plan
        assert digits(out(number, names=())) in ([], ["55"])


@pytest.mark.usefixtures("real_words")
def test_a_day_in_the_month_of_a_birth_is_judged_as_a_day() -> None:
    assert out("am 10. April 2027 und am 12.4.2027", names=(MIKA,)) == "am 10. April 2027 und am 12.4.2027"


@pytest.mark.usefixtures("real_words")
def test_a_pair_of_numbers_is_the_stored_day_only_next_to_a_birthday() -> None:
    for text in ("03 04", "Tag 3 Monat 4", "Monat 4, Tag 3"):
        assert out(f"Geburtstag {text}", names=(MIKA,)) == "Geburtstag DATUM_1"
        assert out(f"Umzug {text}", names=(MIKA,)) == f"Umzug {text}"  # null control


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", ["April. 2019\n3.4.2019", "April 2019, 3.4.2019", "April 3.4.2019", "4/2019 3.4.2019"])
def test_two_dates_in_a_row_leave_no_year(text: str) -> None:
    result = out(text, names=(MIKA,))
    assert digits(result) == [], result


@pytest.mark.usefixtures("real_words")
def test_no_two_patterns_take_the_same_letters() -> None:
    dates = ["April", "3.", "3.4.2019", "April 2019", "04/19", "2019", "3. und 4. April", "15 Uhr", "Hauptstraße 3"]
    for first, second, third in product(dates, repeat=3):
        for text in (f"{first} {second} {third}", f"{first}, {second}\n{third}"):
            items = privacy._patterns(text, privacy._Index((MIKA,)), [date(2019, 4, 3)], date(2026, 12, 22))
            assert all(a.end <= b.start for a, b in pairwise(items)), text


@pytest.mark.usefixtures("real_words")
def test_no_hidden_stretch_ends_inside_a_row_of_numbers() -> None:
    dates = ["3.4.2019", "03.04.19", "2019-04-03", "3. April '19", "3.4.", "11.10.16", "2-3.4.", "4/2019"]
    beside = ["7", "Raum 12", "Gartenstraße 7", "2027", "5.6.2027", "0171 2345678", "Mai", "15 Uhr", "7a"]
    row = re.compile(r"[./–-][0-9]")
    for given, other, mark in product(dates, beside, (" ", "-", "/", ", ", "\n", ": ", " (")):
        for text in (f"{given}{mark}{other}", f"{other}{mark}{given}", f"{other}{mark}{given} {other}"):
            items = privacy._patterns(text, privacy._Index((MIKA,)), [date(2019, 4, 3)], date(2026, 12, 22))
            taken = {n for item in items for n in range(item.start, item.end)}
            for item in items:
                if item.kind is not None and row.match(text, item.end):
                    assert item.end + 1 in taken, (text, items)
            assert all(a.end <= b.start for a, b in pairwise(items)), text


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Mika (7) 03.04.19", "KIND_1 (7) DATUM_1"),
        ("Kind 2 05.06.19", "Kind 2 DATUM_1"),  # nobody's birthday, but long ago
        ("Kind 2 05.06.27", "Kind 2 05.06.27"),
        ("Gartenstraße 7-2019-04-03", "ADRESSE_1-DATUM_1"),
        ("April 2019: 3.4.19", "DATUM_1: DATUM_2"),
        ("Schuljahr 2026 3.4.19", "Schuljahr 2026 DATUM_1"),
        ("am 5. Mai 2027/3. und 4. April", "am 5. Mai 2027/DATUM_1"),
        ("3.4., 14.4. Fest", "DATUM_1, 14.4. Fest"),
        ("14.\n3.4.", "14.\nDATUM_1"),
        ("2.5. bis 6.5./3. April", "DATUM_1"),
        ("5.4.2027 und 3.", "DATUM_1"),  # the month belongs to both days
        ("11.10.2016 - 7.-8.5.", "DATUM_1 - 7.-8.5."),
        ("7-3/4/2019", "DATUM_1"),  # what is glued to a hidden date goes with it
        ("3.4.2019 3 Kinder", "DATUM_1 3 Kinder"),  # the 3 counts something
        ("30.3.4., 7", "DATUM_1, 7"),
        ("5.6. 2019-04-03", "5.6. DATUM_1"),
        ("04/19: Mika", "DATUM_1: KIND_1"),
        ("geboren 15:30, 4 kg", "geboren 15:30, 4 kg"),
        ("0203-12-10-27", "TELEFON_1"),  # no plan for October
    ],
)
def test_a_neighbour_does_not_cut_a_date(text: str, want: str) -> None:
    assert out(text, names=(MIKA,)) == want


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Bahnhofstraße 12 April", "ADRESSE_1 April"),
        ("Umzug Hauptstraße 12 Januar 2027", "Umzug ADRESSE_1 Januar 2027"),
        ("hauptstraße 12 april", "ADRESSE_1 april"),
        ("Hauptstraße 12. April", "Hauptstraße 12. April"),
        ("Hauptstraße 12 Uhr", "Hauptstraße 12 Uhr"),
        ("Spielplatz 12 April", "Spielplatz 12 April"),
        ("Hauptstraße 3 April 2019", "ADRESSE_1 DATUM_1"),
    ],
)
def test_a_month_behind_a_house_number(text: str, want: str) -> None:
    assert out(text, names=(MIKA,)) == want


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Mika bei Koch abholen", "KIND_1 bei UNBEKANNT_1 abholen"),
        ("Mika bei Kochs", "KIND_1 bei UNBEKANNT_1"),
        ("Mika bei den Kochs", "KIND_1 bei den UNBEKANNT_1"),
        ("mika bei koch", "KIND_1 bei UNBEKANNT_1"),
        ("Mika bei Oma", "KIND_1 bei Oma"),
        ("Mika bei der Arbeit", "KIND_1 bei der Arbeit"),
        ("Mika bei Regen abholen", "KIND_1 bei Regen abholen"),
        ("Frau bei Regen", "Frau bei Regen"),
        ("Hilfe bei Koch", "Hilfe bei Koch"),  # no first name in front
        ("Mika beim Koch", "KIND_1 beim Koch"),
    ],
)
def test_bei_names_a_family(text: str, want: str) -> None:
    assert out(text, names=(MIKA,)) == want


# ---- fix round 6: what stands beside a birthday stays ------------------------------------------------------------

BORN_2016 = person("Mia", "Kind", born=date(2016, 11, 28))


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        # an age, a time, an amount
        ("3.4. (4. Geburtstag)", "DATUM_1 (4. Geburtstag)"),
        ("3.4. 4. Geburtstag feiern", "DATUM_1 4. Geburtstag feiern"),
        ("Mika wird am 3.4. 4", "KIND_1 wird am DATUM_1 4"),
        ("Mika, 3.4., 4", "KIND_1, DATUM_1, 4"),
        ("Feier 3.4. 9-12", "Feier DATUM_1 9-12"),
        ("Feier 3.4. 19-21", "Feier DATUM_1"),
        ("Geschenk 3.4. 22,50 Euro", "Geschenk DATUM_1 22,50 Euro"),
        ("3.4. 19,50 Euro", "DATUM_1 19,50 Euro"),
        ("Feier 3.4. 18-21", "Feier DATUM_1 18-21"),
        ("Feier 3.4. 19-21 Uhr", "Feier DATUM_1 19-21 Uhr"),
        ("Geburtstag 3. April 19 - 21 Uhr", "Geburtstag DATUM_1 19 - 21 Uhr"),
        ("3.4. 19. Geburtstag", "DATUM_1 19. Geburtstag"),
        ("3.4., 19. Geburtstag", "DATUM_1, 19. Geburtstag"),
        ("3.-4.4. Klasse 3", "DATUM_1 Klasse 3"),
        ("April 3, 5. Klasse", "DATUM_1, 5. Klasse"),
        ("3. und 4. April 9-12", "DATUM_1 9-12"),
        ("dritter April 10-12", "DATUM_1 10-12"),
        ("3.4. 19 €", "DATUM_1 19 €"),
        ("3.4., 31", "DATUM_1, 31"),
        ("im April: 19. Woche", "im April: 19. Woche"),
        ("April 2019 3 Kinder", "DATUM_1 3 Kinder"),
        ("April 2019/5.6.", "DATUM_1."),
        ("7/April 2019/5.6.2027", "DATUM_1/5.6.2027"),
        ("April 2019 3.4. bis 6.4.", "DATUM_1 DATUM_2"),
        ("5. Mai 2019-04", "5. DATUM_1"),
        ("5. Mai 2027-30-3. April", "5. Mai 2027-DATUM_1"),
        ("2027-30-3. April", "DATUM_1"),
        ("11. Oktober 2016/1/2", "DATUM_1"),
        ("5. Mai 2027-06-08", "5. Mai 2027-06-08"),
        ("3.4. bis 6.4.+03.04.", "DATUM_1+DATUM_2"),
        ("7;April 2019. Mai", "7;DATUM_1. Mai"),
        ("April 2019 7 Kinder", "DATUM_1 7 Kinder"),
        ("2019-04 (7)", "DATUM_1 (7)"),
        ("Raum 7, 3. April 2019", "Raum 7, DATUM_1"),
        ("5.6. 3. April 2019 7 Kinder", "5.6. DATUM_1 7 Kinder"),
        ("3.-6.4.2019 2027", "DATUM_1 2027"),
        ("15:30 April 2019", "15:30 DATUM_1"),
        ("3. 4. 20 Hunde", "DATUM_1 20 Hunde"),
        ("3. 4. 20 €", "DATUM_1 20 €"),
        ("3. 4. 20,50", "DATUM_1 20,50"),
        # the year of the birth
        ("3.4. 19", "DATUM_1"),
        ("3.4., 2019", "DATUM_1"),
        ("3. April (19)", "DATUM_1)"),
        ("3. und 4. April 19", "DATUM_1"),
        ("April 2019 3", "DATUM_1"),
        ("03 04 19 und 15 Uhr", "DATUM_1 und 15 Uhr"),  # nothing else would hide the 03 04
        # joined by a mark without a blank
        ("3.4.7", "DATUM_1"),
        ("3.4./7", "DATUM_1"),
        # the name of the month
        ("Raum 3/4. 3. April", "Raum DATUM_1"),
        ("Raum 3/4. 3. Mai", "Raum DATUM_1 Mai"),
        # a day in front of a time
        ("Party am 03.04 - 15 Uhr", "Party am DATUM_1 - 15 Uhr"),
        ("Feier 3.04-18 Uhr", "Feier DATUM_1-18 Uhr"),
        ("Geburtstag 3.04 - 17 Uhr", "Geburtstag DATUM_1 - 17 Uhr"),
        ("Party April 3 - 15 Uhr", "Party DATUM_1 - 15 Uhr"),
        ("Party am 5.06 - 15 Uhr", "Party am 5.06 - 15 Uhr"),
        ("bis 3.04 Uhr", "bis 3.04 Uhr"),
    ],
)
def test_a_birthday_takes_only_its_own_year(text: str, want: str) -> None:
    assert out(text, names=(MIKA,)) == want


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Wir feiern am 28.11., 16 Uhr", "Wir feiern am DATUM_1, 16 Uhr"),
        ("am 28.11., 16:00", "am DATUM_1, 16:00"),
        ("am 28.11., 16-18 Uhr", "am DATUM_1, 16-18 Uhr"),
        ("am 28.11. 16.30 Uhr", "am DATUM_1 16.30 Uhr"),
        ("28. November 16 Uhr", "DATUM_1 16 Uhr"),
        ("28 November 16 Uhr", "DATUM_1 16 Uhr"),
        ("28 November 16", "DATUM_1"),
        ("am 28.11., 16 Gäste", "am DATUM_1, 16 Gäste"),
        ("am 28.11., 16 Personen", "am DATUM_1, 16 Personen"),
        ("28.11., 2016", "DATUM_1"),
        ("28.11., 16", "DATUM_1"),
        ("28.11.16", "DATUM_1"),
        ("28.11.16 Uhr", "DATUM_1 Uhr"),
        ("28 11 16 Uhr", "DATUM_1 Uhr"),
        ("28 . 11 . 16 Uhr", "DATUM_1 Uhr"),
        ("1/2/28 11 16", "DATUM_1"),
        ("28.11.2016, 16 Uhr", "DATUM_1, 16 Uhr"),
        ("geboren 28.11. 16", "geboren DATUM_1"),
        ("geboren 28.11. 16 Uhr", "geboren DATUM_1 Uhr"),  # next to a birth word the reading that hides more
    ],
)
def test_the_hour_of_a_party_is_no_birth_year(text: str, want: str) -> None:
    assert out(text, names=(BORN_2016,)) == want


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("text", ["3.4. (4. Geburtstag)", "3.4. 4. Geburtstag", "3.4. 22,50 Euro", "3.4., 19 Uhr"])
def test_a_placeholder_gives_back_the_date_alone(text: str) -> None:
    result = send(text, names=(MIKA,))
    assert isinstance(result, Filtered)
    assert privacy.restore(result, [("Feier am DATUM_1 planen", 100)]) == ("Feier am 3.4. planen",)
    assert privacy.restore(result, [(result.texts[0], 100)]) == (text,)


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Mika ist am 3. April 19. Er ist lieb.", "KIND_1 ist am DATUM_1. Er ist lieb."),
        ("Mika hat am 3. April 19. Bitte Kuchen mitbringen.", "KIND_1 hat am DATUM_1. Bitte Kuchen mitbringen."),
        ("Mika 3.4. 19 Kurs 2", "KIND_1 DATUM_1 Kurs 2"),
        ("Mika, 3. April 19 Kinderturnen Anmeldung", "KIND_1, DATUM_1 Kinderturnen Anmeldung"),
        ("Mika geboren am 3. April 19 Kinder", "KIND_1 geboren am DATUM_1 Kinder"),
        ("geboren 6. 7. 15 Kuchen", "geboren DATUM_1 Kuchen"),  # nobody's birthday, but a birth
        ("3.4. 20 Kurs", "DATUM_1 20 Kurs"),  # not the year of the birth
        ("im April 19 Kurs 2", "im DATUM_1 Kurs 2"),
        ("im April 19 Kinder", "im April 19 Kinder"),
        ("April 2019 3 Kurse", "DATUM_1 Kurse"),
        # the name of the month
        ("3.4. April", "DATUM_1"),
        ("3. April\nApril", "DATUM_1\nApril"),
        ("im April\n3.4. Fest", "im April\nDATUM_1 Fest"),
        ("11.10.2016, April wird voll", "DATUM_1, April wird voll"),
        ("11.10.16, April wird voll", "DATUM_1, April wird voll"),
        ("April 11.10.2016", "April DATUM_1"),
        ("April 2019-12-14", "DATUM_1"),
    ],
)
def test_the_year_of_the_birth_goes_with_the_date(text: str, want: str) -> None:
    assert out(text, names=(MIKA,)) == want


# ---- streets in several parts and rare names (sealed set 2) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Treffen im Kneller-Hof 3", "Treffen ADRESSE_1"),
        ("1.-Mai-Straße 5", "ADRESSE_1"),
        ("D'Anna-Kneller-Weg 3", "ADRESSE_1"),
        ("Joh.-Kneller-Weg 3", "ADRESSE_1"),
        ("D'Kneller-Weg 3", "ADRESSE_1"),
        ("Kneller-Gasse zwölf-Smidt-Gasse dreizehn", "ADRESSE_1-ADRESSE_2"),  # never into the one in front
        ("3. April-Kneller-Gasse 12 Mai", "DATUM_1-ADRESSE_1 Mai"),  # a month belongs to its day
        ("7: 3. April-Hauptstraße 12 Mai", "7: DATUM_1-ADRESSE_1 Mai"),
        ("3. und 6. April-Hauptstraße 12 Mai", "DATUM_1-ADRESSE_1 Mai"),
        ("3. april-kneller-gasse 12 mai", "DATUM_1-ADRESSE_1 mai"),
        ("3. April Smidt-Wall 12 Mai", "DATUM_1 ADRESSE_1 Mai"),
        ("12 St.-Anna-Gartenstraße", "ADRESSE_1"),
        ("haus april-kneller-gasse 12", "haus ADRESSE_1"),
        ("Haus April-Kneller-Gasse 12", "Haus ADRESSE_1"),
        ("'Kneller-Gasse 5'", "'ADRESSE_1'"),  # the quote is no part of it
        ("Mika-Pfarrer-Kneller-Weg 3", "ADRESSE_1"),  # also in front of a listed name
        # with blanks only a title goes along, and only with a street word that stands alone
        ("der Pfarrer kommt zum Platz 5", "der Pfarrer kommt zum ADRESSE_1"),
        ("Pfarrer Muster, Gasse 12", "Pfarrer KIND_1, ADRESSE_1"),
        ("Pfarrer Muster Gartenstraße 5", "Pfarrer KIND_1 ADRESSE_1"),
        ("der Bruder wohnt Gartenstraße 5", "der Bruder wohnt ADRESSE_1"),
    ],
)
def test_what_belongs_to_a_street_in_several_parts(text: str, want: str) -> None:
    result = privacy.outgoing(
        "verstehen",
        [privacy.Piece(text=text, private=False, health=False, creator=1)],
        names=(privacy.Name("Person", "Mika Muster", (), "Kind", date(2019, 4, 3)),),
        plain_words=(),
        asked_by=1,
        today=date(2026, 12, 22),
        birthday=None,
    )
    assert isinstance(result, privacy.Filtered) and result.texts == (want,)


# ---- the order of the list -------------------------------------------------------------------------------------------

OVERLAPPING = (
    *(person(n) for n in ("Terhorst", "Ter Horst", "Te Rhorst", "Te R Horst", "Tequimbel", "Te Quimbel", "J Quimbel")),
    *(
        person(n)
        for n in ("Rosemarie", "Rose Marie", "Marie Rose", "Mika Koch", "Koch Mika", "Lena van Bert", "Vanbert")
    ),
    *(person(n, "Kind", *nick) for n, *nick in (("Emil", "Rose Marie", "Koch"), ("Mika", "Terhorst", "Ter Horst"))),
    *(
        thing("Ort", n)
        for n in ("Rosemarie", "Haus Sonne", "Haussonne", "Am Anger", "Amanger", "Zehn Morgen 7", "Koch")
    ),
    *(thing(art, n) for art, n in (("Tier", "Koch"), ("Praxis", "Ter Horst"), ("Einrichtung", "Kitaquimbel"))),
    *(thing("Einrichtung", n) for n in ("Kita Quimbel", "Hort Quimbel", "Hortquimbel")),
)


@pytest.mark.usefixtures("real_words")
@pytest.mark.parametrize("seed", range(40))
def test_the_order_of_the_names_never_changes_what_is_hidden(seed: int) -> None:
    """`memory` lists the names by number, and a new shoe size gives a new one."""
    throws = count()

    def some(options: Sequence[Any], number: int) -> list[Any]:
        """That many different ones in random order, the same with every run."""
        turn = next(throws)
        return sorted(options, key=lambda o: sha256(f"{seed} {turn} {options.index(o)}".encode()).digest())[:number]

    def pick(*options: Any) -> Any:
        return some(options, 1)[0]

    births = (None, date(2022, 4, 3), date(2021, 3, 14))
    names = [replace(name, geburtsdatum=pick(*births)) for name in some(OVERLAPPING, pick(2, 3, 4, 5))]
    plain_words = some("Ter Te Van J Hort Rose Marie Zorbel Stark Bert".split(), 6)
    around = [*plain_words, *"Kuchen für bei Frau Tante von Haus Hauptstraße 7 12 3.4. 2022 kommt".split()]
    texts = []
    for _ in range(25):
        text = ""
        for _ in range(3):
            name = pick(*names)
            spelling = pick(name.name, *name.spitznamen)
            for word in (*pick(spelling, spelling, spelling.lower()).split(), pick(*around)):
                text += word + pick(" ", "  ", "\n", ", ", "/", "-", ". ")
        texts.append(text)
    seen = set()
    for order in (names, names[::-1], *(some(names, len(names)) for _ in range(4))):
        result = privacy.outgoing(
            "wochenausblick",  # leaves out a text about a practice and sends the others
            [privacy.Piece(text=text, private=False, health=False, creator=1) for text in texts],
            names=order,
            plain_words=plain_words,
            asked_by=None,
            today=date(2026, 12, 22),
            birthday=None,
        )
        assert isinstance(result, Filtered) and "#" not in "".join(result.texts)
        # which placeholder it is may differ, not where one stands
        seen.add((result.kept, re.sub(r"[A-Z]+_[0-9]+", "#", "|".join(result.texts))))
    assert len(seen) == 1
