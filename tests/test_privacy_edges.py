"""Part V1b, fix round 1: the classes that the two close gates found open, each with its null control.

Most tests run with a vocabulary that knows every word: what is hidden here is hidden by a rule, not by luck.
"""

import re
import time
from collections.abc import Iterator
from datetime import date

import pytest
from privacy_world import FAMILY, MIKA, out, person, piece, plain_part, reason, send, thing, visible
from privacy_world import install as install_words

from moss import privacy
from moss.privacy import Filtered, NotSent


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
Hinweis: KIND_1 kommt|(KIND_1). Dann Kuchen|Erzieher:innen und KIND_1|am 12.03.2027|KIND_1/Kuchen|usw. und so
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
    monkeypatch.setattr(privacy, "_ADDRESSES", ())
    monkeypatch.setattr(privacy, "_PLACES", ())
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
RUNS += ["0171 ", "geb 1 ", "Mai ", "am Hof ", "ab 1 ", "Straße ", "wohnt ", "Frau ", "KIND_1 ", "0:", "1,", "//", "a:"]


@pytest.mark.parametrize("unit", RUNS)
def test_a_long_run_of_any_kind_takes_linear_time(unit: str) -> None:
    text = "a" + (unit * 40_000)[:40_000] + "a"
    start = time.perf_counter()
    result = send(text)
    assert isinstance(result, Filtered) or result.reason in ("health", "empty")
    small = send("Mika")
    assert isinstance(small, Filtered)
    privacy.restore(small, [(text, 100_000)])
    assert time.perf_counter() - start < 8


def test_many_different_unknown_words_take_linear_time(monkeypatch: pytest.MonkeyPatch) -> None:
    install_words(monkeypatch, lambda word, start: False)
    words = ["".join(chr(97 + int(d)) for d in str(n)) for n in range(10_000, 30_000)]
    start = time.perf_counter()
    result = send(" ".join(words))
    assert isinstance(result, Filtered) and len(result.unknown_words) == 20_000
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
Mika sommer schön|mika sommer Fest"""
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
def test_a_small_form_of_a_listed_name_is_the_name(word: str) -> None:
    result = out(f"mit {word} singen", names=(*FAMILY, person("Hans"), person("Lena")))
    assert re.fullmatch(r"mit [A-Z]+_1 singen", result)


@pytest.mark.parametrize("word", ["Kuchen", "suchen", "Mädchen", "Fräulein", "allein", "machen", "Drachen", "klein"])
def test_an_ordinary_word_is_no_small_form(word: str) -> None:
    assert out(f"mit {word}", names=(*FAMILY, person("Sue"), person("Mia"))) == f"mit {word}"


def test_null_control_without_the_small_endings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "DIMINUTIVES", ())
    assert out("mit Röschen") == "mit Röschen"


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
    for text in ("ca. Nur", "ja\nNur", "ja: Nur", "am 3. Nur", "x. Nur"):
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
