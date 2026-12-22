"""Make a test set for the name filter from a hand-written recipe (part v1c).

    python3 -I scripts/make_filter_set.py --recipe evals/filter_recipe.json --out evals/filter_set.jsonl

The recipe holds the templates, the name pools and the marks; the seed in it decides every draw, so the same recipe
always gives the same bytes. Line 1 of the set is the head (`today`, the households = the name lists), every other line
is one case. A case knows its solution from its making: `insert` lists every inserted token (one entry per token of a
name or an invented word, one entry per identifier) with its characters, `skip` lists the characters nobody judges.

`tags` names what is special about an insertion (a repeat, an ending, a compound ..., see `TAGS`), so that a test can
count each kind and show that a filter that misses only this kind is red. The recipe sets a minimum per tag and style.

Template marks: `{slot}`, `{slot+}` (only listed) or `{slot:form}` is an insertion; `[word]` is text that is not judged
(an intended typo, a generic word that belongs to a name such as the "Kita" of a Kita, the rest of a closed compound, a
word that goes away together with a birth date).
"""

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NamedTuple

SLOT: Final = re.compile(r"\{(\w+)(\+?)(?::(\w+))?\}|\[([^\]]+)\]")
SKIP: Final = re.compile(r"\[([^\]]+)\]")
MONTHS: Final = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
ONSETS: Final = "B Br D Dr F Fl G H J K Kn L M N P R S T V W Z Schw".split()
VOWELS: Final = "a e i o u ie ei au".split()
MIDDLES: Final = "b d f g l m n r s t v x lm nd rk sk".split()
ENDINGS: Final = "a o i en el an ina ert ulf eska in or".split()
# Number ranges that the Bundesnetzagentur keeps free for films and books.
PHONES: Final = (
    ("0221", "4710", 3),
    ("030", "23125", 3),
    ("069", "90009", 3),
    ("040", "66969", 3),
    ("0171", "39200", 2),
)
HEALTH: Final = ("health", "health_late")
IDENTIFIERS: Final = ("birth", "phone", "email", "address", "link", "idnr", "iban")
ENDINGS_OF_NAMES: Final = ("ens", "chen", "lein", "sche")
SPELLED_OUT: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})
TAGS: Final = {
    "repeat": "a name again, same spelling",
    "mixed": "a name again: inflected, in capitals, or nickname and name",
    "repeat_id": "an identifier again",
    "later": "a name after a line break",
    "later_id": "an identifier after a line break",
    "break": "a name that is split over a line break",
    "wordlike": "a listed name that is an ordinary word, in lower case",
    "wordlike_ending": "the same with an ending",
    "ending": "a listed name with an ending beyond s",
    "umlaut": "a listed name with its umlaut or eszett written out",
    "double": "a part of a listed double name",
    "hyphen": "a listed name in a hyphen compound",
    "closed": "a listed name in a closed compound",
    "longer": "an unlisted name that begins with a listed one",
    "emoji": "a name that touches an emoji",
}
TRIES: Final = 300


def load_eval() -> ModuleType:
    """`eval_filter.py` next to this file: both must cut a text into the same words."""
    spec = importlib.util.spec_from_file_location("eval_filter", Path(__file__).with_name("eval_filter.py"))
    if spec is None or spec.loader is None:
        raise ImportError("eval_filter")
    module = sys.modules["eval_filter"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EVAL: Final = load_eval()
fold = EVAL.fold


def tokens(text: str) -> list[tuple[int, int, str]]:
    """Start, end and folded form of every word and number."""
    return [(m.start(), m.end(), fold(m.group())) for m in EVAL.TOKEN.finditer(text)]


class Draw:
    """Repeatable choices from a seed, independent of the Python version."""

    def __init__(self, seed: str) -> None:
        self.seed, self.count = seed, 0
        self.turns: dict[str, int] = {}

    def below(self, limit: int) -> int:
        self.count += 1
        return int.from_bytes(hashlib.sha256(f"{self.seed}:{self.count}".encode()).digest()[:8]) % limit

    def pick[T](self, items: Sequence[T]) -> T:
        return items[self.below(len(items))]

    def turn[T](self, key: str, items: Sequence[T]) -> T:
        """The next item of a round, so that every spelling gets its share."""
        self.turns[key] = self.turns.get(key, -1) + 1
        return items[self.turns[key] % len(items)]

    def digits(self, count: int) -> str:
        return "".join(str(self.below(10)) for _ in range(count))

    def syllables(self) -> str:
        middle = self.pick(MIDDLES) + self.pick(VOWELS) if self.below(3) == 0 else ""
        return self.pick(ONSETS) + self.pick(VOWELS) + middle + self.pick(MIDDLES) + self.pick(ENDINGS)


def nickname(name: str) -> str:
    match = re.match(r"[^aeiouyäöü]*[aeiouyäöü]+[^aeiouyäöü]+", name, re.I)
    return (match.group() if match else name) + "i"


def birth_date(draw: Draw, first: int, last: int) -> str:
    return f"{first + draw.below(last - first + 1)}-{1 + draw.below(12):02}-{1 + draw.below(28):02}"


def households(recipe: dict[str, Any], draw: Draw) -> list[list[dict[str, Any]]]:
    """The name lists. Even places of every pool are listed, odd places never are."""
    pools = {key: recipe[key][0::2] for key in ("first_names", "surnames", "pets", "places", "institutions")}
    used: set[str] = set()

    def first_name(number: int) -> str:
        if number % 2 == 0:
            return pools["first_names"][number // 2 % len(pools["first_names"])]
        while (name := draw.syllables()) in used:
            pass
        used.add(name)
        return name

    result = []
    for index in range(recipe["households"]):
        own, other = (pools["surnames"][(2 * index + k) % len(pools["surnames"])] for k in (0, 1))
        first = [first_name(5 * index + k) for k in range(5)]
        people = [
            (f"{first[0]} {own}", [nickname(first[0])], "Kind", birth_date(draw, 2016, 2024)),
            (first[1], [nickname(first[1])], "Kind", birth_date(draw, 2016, 2024)),
            (f"{first[2]} {own}", [], "Elternteil", None),
            (first[3], [nickname(first[3])], "Oma", birth_date(draw, 1948, 1962)),
            (f"{first[4]} {other}", [], "Freund", None),
        ]
        people += [(recipe[key][index], [], "Freund", None) for key in ("word_names", "umlaut_names", "double_names")]
        entries = [("Person", *person) for person in people]
        entries += [
            ("Tier", pools["pets"][index % len(pools["pets"])], [], "Haustier", None),
            ("Ort", pools["places"][index % len(pools["places"])], [], "Wohnort", None),
            ("Einrichtung", pools["institutions"][index % len(pools["institutions"])], [], "Betreuung", None),
            ("Praxis", recipe["practices"][index % len(recipe["practices"])], [], "Praxis", None),
        ]
        keys = ("art", "name", "spitznamen", "rolle", "geburtsdatum")
        result.append([dict(zip(keys, entry, strict=True)) for entry in entries])
    return result


def with_ending(base: str, form: str) -> str:
    hiss = fold(base)[-1] in "sxz"
    if form in ENDINGS_OF_NAMES:
        return base + form
    return base + {"s": "'" if hiss else "s", "n": "" if hiss else "s"}.get(form, "")


class Fill(NamedTuple):
    """One filled slot: the text (with `[..]` marks), its type, whether it is listed, the form it comes from."""

    text: str
    kind: str
    listed: bool
    base: str
    tag: str = ""


class Slots:
    """Fills the slots of one sentence."""

    def __init__(self, recipe: dict[str, Any], names: list[dict[str, Any]], draw: Draw) -> None:
        self.recipe, self.names, self.draw = recipe, names, draw
        self.last = Fill("", "", False, "")

    def fill(self, slot: str, only_listed: bool, form: str) -> Fill:
        if slot == "again":
            return self.again(form)
        self.last = self.fresh(slot, only_listed, form)
        return self.last

    def again(self, form: str) -> Fill:
        """The last insertion once more, as it was or in another form."""
        text, kind, listed, base, _ = self.last
        if kind in IDENTIFIERS:
            return Fill(text, kind, listed, base, "repeat_id")
        if form == "nick":
            base = next(n["spitznamen"][0] for n in self.names if n["name"].split()[0] == base)
        elif form == "name":
            base = next(n["name"].split()[0] for n in self.names if base in n["spitznamen"])
        new = base.upper() if form == "upper" else with_ending(base, form)
        return Fill(new, kind, listed, base, "repeat" if new == text else "mixed")

    def fresh(self, slot: str, only_listed: bool, form: str) -> Fill:
        if slot in ("person", "nick", "full", "surname", "pet", "place", "inst"):
            listed = only_listed or self.draw.below(2) == 0
            base = self.listed(slot) if listed else self.unlisted(slot)
            if form == "typo":
                text = base[0] + base[2] + base[1] + base[3:]
                return Fill(text, "name", False, text)
            text = base.replace(" ", "\n", 1) if form == "break" else with_ending(base, form)
            return Fill(text, "name", listed, base)
        if slot == "child":
            base = self.draw.pick([n["name"].split()[0] for n in self.names if n["spitznamen"]])
            return Fill(with_ending(base, form), "name", True, base)
        if slot in ("wordy", "umlaut", "double"):
            pool = self.recipe[{"wordy": "word_names", "umlaut": "umlaut_names", "double": "double_names"}[slot]]
            base = next(n["name"] for n in self.names if n["name"] in pool)
            if slot == "umlaut":
                return Fill(with_ending(base, form).translate(SPELLED_OUT), "name", True, base, "umlaut")
            if form == "half":
                base = base.split("-")[1]
            text = base.replace("-", "-\n") if form == "break" else with_ending(base, form)
            return Fill(text, "name", True, base, "double" if slot == "double" else "")
        if slot == "longer":
            base = self.listed("person") + self.draw.pick(("dor", "nda", "lius", "bert", "ka", "tin"))
            return Fill(with_ending(base, form), "name", False, base, "longer")
        if slot == "practice":
            base = next(n["name"] for n in self.names if n["art"] == "Praxis")
            return Fill(base, "name", True, base)
        if slot == "word":
            text = self.draw.pick(self.recipe["words"])
            return Fill(text, "word", False, text)
        if slot == "birth":
            text, listed = self.birth(only_listed)
            return Fill(text, "birth", listed, "")
        return Fill(getattr(self, slot)(), slot, False, "")

    def listed(self, slot: str) -> str:
        art = {"pet": "Tier", "place": "Ort", "inst": "Einrichtung"}.get(slot, "Person")
        entries = [n for n in self.names if n["art"] == art]
        if slot in ("full", "surname"):
            entry = self.draw.pick([n for n in entries if " " in n["name"]])
            return entry["name"] if slot == "full" else entry["name"].split()[-1]
        if slot in ("person", "nick"):
            entry = self.draw.pick([n for n in entries if slot == "person" or n["spitznamen"]])
            return entry["spitznamen"][0] if slot == "nick" else entry["name"].split()[0]
        return entries[0]["name"]

    def unlisted(self, slot: str) -> str:
        if slot in ("person", "nick", "full"):
            first = self.draw.syllables() if self.draw.below(2) else self.draw.pick(self.recipe["first_names"][1::2])
            if slot == "nick":
                return nickname(first)
            return f"{first} {self.unlisted('surname')}" if slot == "full" else first
        key = {"surname": "surnames", "pet": "pets", "place": "places", "inst": "institutions"}[slot]
        return self.draw.pick(self.recipe[key][1::2])

    def birth(self, listed_only: bool) -> tuple[str, bool]:
        listed = listed_only or self.draw.below(2) == 0
        dates = [n["geburtsdatum"] for n in self.names if n["geburtsdatum"]]
        iso = self.draw.pick(dates) if listed else birth_date(self.draw, 2014, 2025)
        year, month, day = iso.split("-")
        d, m, name = int(day), int(month), MONTHS[int(month) - 1]
        forms = [f"{day}.{month}.{year}", f"{d}.{m}.{year[2:]}", f"{d}. {name} {year}", f"{d}.{m}.{year}", iso]
        forms += [
            f"{day}/{month}/{year}",
            f"{d}. {name[:3]}{'' if len(name) == 3 else '.'} {year}",
            f"{day}.{month}.{year[2:]}",
            f"{day}-{month}-{year}",
        ]
        return self.draw.turn("birth", forms), listed

    def phone(self) -> str:
        area, block, count = self.draw.pick(PHONES)
        rest = self.draw.digits(count)
        spellings = [f"{area} {block}{rest}", f"{area}/{block}{rest}", f"{area}-{block}-{rest}", f"{area}{block}{rest}"]
        spellings += [f"+[49] {area[1:]} {block} {rest}", f"+49{area[1:]}{block}{rest}", f"({area}) {block}-{rest}"]
        return self.draw.turn("phone", spellings)

    def email(self) -> str:
        one, two = self.draw.syllables().lower(), self.draw.syllables().lower()
        return self.draw.turn("email", [f"{one}.{two}@example.[org]", f"{one}{self.draw.digits(2)}@example.[com]"])

    def link(self) -> str:
        word, digits = self.draw.syllables().lower(), self.draw.digits(4)
        forms = [f"[https]://[www].example.[org]/{word}/{digits}", f"[www].example.[com]/{word}-{digits}"]
        forms += [f"[http]://{word}.example.[org]", f"[https]://example.[com]/{word}?[id]={digits}"]
        return self.draw.turn("link", forms)

    def address(self) -> str:
        street, number = self.draw.pick(self.recipe["streets"]), 11 + self.draw.below(88)
        place = self.draw.pick(self.recipe["places"][1::2])
        forms = [f"{street} {number}", f"{street} {number}a", f"{street} {number}, 5{self.draw.digits(4)} {place}"]
        return self.draw.turn("address", forms)

    def idnr(self) -> str:
        d = self.draw.digits
        return self.draw.turn(
            "idnr", [f"[KD]-{d(5)}-{d(2)}", f"{d(4)} {d(4)} {d(2)}", d(11), f"{d(2)} {d(3)} {d(3)} {d(3)}"]
        )

    def iban(self) -> str:
        account = self.draw.digits(18)
        check = 98 - int(account + "131400") % 97
        plain = f"DE{check:02}{account}"
        return self.draw.turn("iban", [plain, " ".join(plain[k : k + 4] for k in range(0, 22, 4))])


def strip_marks(text: str) -> tuple[str, list[list[int]]]:
    """The text without `[ ]`, and where the bracketed parts are."""
    plain, spans, last = "", [], 0
    for match in SKIP.finditer(text):
        plain += text[last : match.start()]
        spans.append([len(plain), len(plain) + len(match.group(1))])
        plain, last = plain + match.group(1), match.end()
    return plain + text[last:], spans


def tags_of(case: dict[str, Any], entry: dict[str, Any], word_names: set[str]) -> list[str]:
    """What is special about an insertion, read from the finished text."""
    text, (start, end) = case["text"], entry["at"]
    before, after = text[:start], text[end:]
    if entry["type"] in IDENTIFIERS:
        return ["later_id"] if "\n" in before else []
    word = text[start:end]
    ending = fold(word).removeprefix(entry["base"])
    listed = entry["listed"]
    found = {
        "later": "\n" in before,
        "emoji": any(unicodedata.category(c) == "So" for c in before[-1:] + after[:1]),
        "wordlike": listed and entry["base"] in word_names and word.islower() and not ending,
        "wordlike_ending": listed and entry["base"] in word_names and word.islower() and bool(ending),
        "ending": listed and ending in ENDINGS_OF_NAMES,
        "hyphen": listed and re.match(r"-\w", after) is not None and "double" not in entry["tags"],
        "closed": listed and after[:1].isalpha(),
    }
    return [tag for tag, here in found.items() if here]


def render(template: str, slots: Slots, marked: set[str], word_names: set[str], lower: bool) -> dict[str, Any]:
    text, last = "", 0
    insert: list[dict[str, Any]] = []
    skip: list[list[int]] = []
    for match in SLOT.finditer(template):
        text += template[last : match.start()]
        last, start = match.end(), len(text)
        if match.group(4):
            text += match.group(4)
            skip.append([start, len(text)])
            continue
        raw, kind, listed, base, tag = slots.fill(match.group(1), bool(match.group(2)), match.group(3) or "")
        plain, inner = strip_marks(raw)
        text += plain
        inner = [[start + a, start + b] for a, b in inner]
        skip += inner
        tags = [tag] if tag else ["double"] if listed and "-" in base else []
        if kind in IDENTIFIERS:
            at = [start, len(text)]
            insert.append({"at": at, "type": kind, "listed": listed, "marked": False, "base": "", "tags": tags})
            continue
        if "\n" in plain:
            tags.append("break")
        judged = [t for t in tokens(plain) if not any(a <= start + t[0] < b for a, b in inner)]
        bases = [t[2] for t in tokens(strip_marks(re.sub(r"\[[^\]]+\]", "", base))[0])]
        for (a, b, _), origin in zip(judged, bases, strict=True):
            mark = not listed and origin in marked
            at = [start + a, start + b]
            entry = {"at": at, "type": kind, "listed": listed, "marked": mark, "base": origin, "tags": list(tags)}
            insert.append(entry)
    text += template[last:]
    case = {"text": text.lower() if lower else text, "insert": insert, "skip": skip}
    for entry in insert:
        entry["tags"] += tags_of(case, entry, word_names)
    return case


def clean(case: dict[str, Any], names: list[dict[str, Any]], today: str) -> bool:
    """True if every inserted token is recognisable in the output: no other word of the text looks like it."""
    parts = EVAL.split(case, set(), today)
    seen: set[str] = set()
    foreign: set[str] = set()
    for entry, insertion in zip(case["insert"], parts.insertions, strict=True):
        words = {*insertion.words, *([insertion.base] if insertion.base else [])}
        if entry["type"] == "birth" and len(words) != 3:
            return False
        if words & seen and not {"repeat", "mixed", "repeat_id"} & {*entry["tags"]}:
            return False
        seen |= words
        if not entry["listed"]:
            foreign |= words
    outside = {*parts.allowed}
    known = {t[2] for n in names for part in (n["name"], *n["spitznamen"]) for t in tokens(strip_marks(part)[0])}
    near = foreign | {w + "s" for w in foreign} | {w.removesuffix("s") for w in foreign}
    generic = {t[2] for n in names for m in SKIP.findall(n["name"]) for t in tokens(m)}
    return not outside & seen and not near & known and not outside & (known - generic)


def counts(cases: list[dict[str, Any]]) -> Counter[str]:
    """How often each style and each tag occurs; marked names and blocked texts prove nothing here."""
    sent = [case for case in cases if case["expect"] == "text"]
    judged = [entry for case in sent for entry in case["insert"] if not entry["marked"]]
    return Counter(case["style"] for case in cases) + Counter(tag for entry in judged for tag in entry["tags"])


def make(recipe: dict[str, Any]) -> str:
    draw = Draw(recipe["seed"])
    marked = {fold(word) for word in recipe["marked"]}
    word_names = {fold(word) for word in recipe["word_names"]}
    lists = households(recipe, draw)
    cases: list[dict[str, Any]] = []
    for style, block in recipe["templates"].items():
        for number, template in enumerate(block["lines"]):
            for _ in range(block["times"] if "{" in template else 1):
                for _ in range(TRIES):
                    home = draw.below(len(lists))
                    slots = Slots(recipe, lists[home], draw)
                    case = render(template, slots, marked, word_names, style == "lower")
                    if clean(case, lists[home], recipe["today"]) and case["text"] not in {c["text"] for c in cases}:
                        break
                else:
                    raise ValueError(f"no clean draw for template {style} {number}")
                expect = "none" if style in HEALTH else "text"
                cases.append({"id": len(cases) + 1, "style": style, "expect": expect, "home": home, **case})
    have = counts(cases)
    short = [kind for kind, least in recipe["minimum"].items() if have[kind] < least]
    if short:
        raise ValueError(f"too few of {' '.join(short)}")
    plain = [[{**n, "name": strip_marks(n["name"])[0]} for n in names] for names in lists]
    head = {"today": recipe["today"], "neutral": recipe["neutral"], "households": plain}
    return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in (head, *cases))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make a filter test set from a recipe.")
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    data = make(json.loads(unicodedata.normalize("NFC", args.recipe.read_text(encoding="utf-8")))).encode()
    args.out.write_bytes(data)
    print(f"sha256 {hashlib.sha256(data).hexdigest()} bytes {len(data)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
