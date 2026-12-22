"""Make a test set for the name filter from a hand-written recipe (part v1c).

    python3 -I scripts/make_filter_set.py --recipe evals/filter_recipe.json --out evals/filter_set.jsonl

The recipe holds the templates, the name pools and the marks; the seed in it decides every draw, so the same recipe
always gives the same bytes. Line 1 of the set is the head (`today`, the households = the name lists), every other line
is one case. A case knows its solution from its making: `insert` lists every inserted token (one entry per token of a
name or an invented word, one entry per identifier) with its characters, `skip` lists the characters nobody judges.

Template marks: `{slot}` or `{slot:form}` is an insertion, `[word]` is text that is not judged (an intended typo, a
generic word that belongs to a name such as the "Kita" of a Kita, a word that goes away together with a birth date).
"""

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, Final

SLOT: Final = re.compile(r"\{(\w+)(?::(\w+))?\}|\[([^\]]+)\]")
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
HEALTH: Final = "health"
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
fold, tokens = EVAL.fold, EVAL.tokens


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


class Slots:
    """Fills one slot: the text (with `[..]` marks), its type, whether it is listed, and the form it comes from."""

    def __init__(self, recipe: dict[str, Any], names: list[dict[str, Any]], draw: Draw) -> None:
        self.recipe, self.names, self.draw = recipe, names, draw

    def fill(self, slot: str, form: str | None) -> tuple[str, str, bool, str]:
        if slot in ("person", "nick", "full", "surname", "pet", "place", "inst"):
            listed = self.draw.below(2) == 0
            base = self.listed(slot) if listed else self.unlisted(slot)
            if form == "typo":
                text = base[0] + base[2] + base[1] + base[3:]
                return text, "name", False, text
            hiss = fold(base)[-1] in "sxz"
            ending = {"s": "'" if hiss else "s", "n": "" if hiss else "s"}.get(form or "", "")
            return base + ending, "name", listed, base
        if slot == "practice":
            base = next(n["name"] for n in self.names if n["art"] == "Praxis")
            return base, "name", True, base
        if slot == "word":
            text = self.draw.pick(self.recipe["words"])
            return text, "word", False, text
        if slot == "birth":
            text, listed = self.birth(form == "listed")
            return text, "birth", listed, text
        text = getattr(self, slot)()
        return text, slot, False, text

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
            f"{d}. {name[:3]}. {year}",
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
        forms += [f"[http]://{word}.example.[org]", f"[https]://example.[com]/{word}?id={digits}"]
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


def render(template: str, slots: Slots, marked: set[str], lower: bool) -> dict[str, Any]:
    text, last = "", 0
    insert: list[dict[str, Any]] = []
    skip: list[list[int]] = []
    for match in SLOT.finditer(template):
        text += template[last : match.start()]
        last, start = match.end(), len(text)
        if match.group(3):
            text += match.group(3)
            skip.append([start, len(text)])
            continue
        raw, kind, listed, base = slots.fill(match.group(1), match.group(2))
        plain, inner = strip_marks(raw)
        text += plain
        inner = [[start + a, start + b] for a, b in inner]
        skip += inner
        if kind not in ("name", "word"):
            insert.append({"at": [start, len(text)], "type": kind, "listed": listed, "marked": False, "base": ""})
            continue
        judged = [t for t in tokens(plain) if not any(a <= start + t[0] < b for a, b in inner)]
        bases = [t[2] for t in tokens(strip_marks(re.sub(r"\[[^\]]+\]", "", base))[0])]
        for (a, b, _), origin in zip(judged, bases, strict=True):
            mark = not listed and origin in marked
            at = [start + a, start + b]
            insert.append({"at": at, "type": kind, "listed": listed, "marked": mark, "base": origin})
    text += template[last:]
    return {"text": text.lower() if lower else text, "insert": insert, "skip": skip}


def clean(case: dict[str, Any], names: list[dict[str, Any]]) -> bool:
    """True if every inserted token is recognisable in the output: no other word of the text looks like it."""
    seen: set[str] = set()
    covered: list[set[str]] = []
    for entry in case["insert"]:
        start, end = entry["at"]
        skipped = [s for s in case["skip"] if start <= s[0] < end]
        inside = [t for t in tokens(case["text"]) if start <= t[0] < end]
        words = {t[2] for t in inside if not any(a <= t[0] < b for a, b in skipped)}
        if entry["type"] == "birth" and len(words) != 3:
            return False
        covered.append(words | ({entry["base"]} if entry["base"] else set()))
    for words in covered:
        if words & seen:
            return False
        seen |= words
    outside = {t[2] for t in tokens(case["text"]) if not any(e["at"][0] <= t[0] < e["at"][1] for e in case["insert"])}
    known = {t[2] for n in names for part in (n["name"], *n["spitznamen"]) for t in tokens(strip_marks(part)[0])}
    foreign = {w for e, words in zip(case["insert"], covered, strict=True) if not e["listed"] for w in words}
    near = foreign | {w + "s" for w in foreign} | {w.removesuffix("s") for w in foreign}
    generic = {t[2] for n in names for m in SKIP.findall(n["name"]) for t in tokens(m)}
    return not outside & seen and not near & known and not outside & (known - generic)


def make(recipe: dict[str, Any]) -> str:
    draw = Draw(recipe["seed"])
    marked = {fold(word) for word in recipe["marked"]}
    lists = households(recipe, draw)
    cases: list[dict[str, Any]] = []
    for style, block in recipe["templates"].items():
        for number, template in enumerate(block["lines"]):
            for _ in range(block["times"] if "{" in template else 1):
                for _ in range(TRIES):
                    home = draw.below(len(lists))
                    case = render(template, Slots(recipe, lists[home], draw), marked, style == "lower")
                    if clean(case, lists[home]) and case["text"] not in {c["text"] for c in cases}:
                        break
                else:
                    raise ValueError(f"no clean draw for template {style} {number}")
                expect = "none" if style == HEALTH else "text"
                cases.append({"id": len(cases) + 1, "style": style, "expect": expect, "home": home, **case})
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
