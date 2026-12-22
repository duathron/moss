"""Fake name filters for the tests of part v1c.

`oracle` knows the solution of every case of a set and hides it perfectly; a `Fault` spoils it in one way. `honest` does
not look at the solution: it knows the name list, the ordinary words of the set and the texts about health, and works
with patterns. It shows that a filter that keeps the interface can pass.
"""

import json
import re
from collections import Counter
from collections.abc import Callable
from types import ModuleType
from typing import Any

type Case = dict[str, Any]
type Entry = dict[str, Any]
type Filter = Callable[[str, list[dict[str, Any]], str], str | None]
type Fault = Callable[[Case, Entry, str], str | None]


def cases_of(data: bytes) -> tuple[dict[str, Any], list[Case]]:
    head, *cases = (json.loads(line) for line in data.decode().split("\n") if line)
    return head, cases


def oracle(data: bytes, fault: Fault = lambda case, entry, word: None) -> Filter:
    """Replaces every insertion; `fault` may give another text for one (the inserted text itself: left in clear)."""
    by_text = {case["text"]: case for case in cases_of(data)[1]}

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        case = by_text[text]
        if case["expect"] == "none":
            return None
        out = text
        for entry in reversed(case["insert"]):
            start, end = entry["at"]
            other = fault(case, entry, text[start:end])
            out = out[:start] + ("NAME_1" if other is None else other) + out[end:]
        return out

    return run


def leaves(tag: str) -> Fault:
    """The fault of a filter that does not see insertions of one kind."""
    return lambda case, entry, word: word if tag in entry["tags"] else None


def blind_after_line_one(data: bytes) -> Filter:
    """Reads the first line only, for names and for health."""
    perfect = oracle(data, lambda case, entry, word: word if "\n" in case["text"][: entry["at"][0]] else None)
    late = {case["text"] for case in cases_of(data)[1] if case["style"] == "health_late"}
    return lambda text, names, today: text.split("\n")[0] if text in late else perfect(text, names, today)


ENDINGS = ("s", "ens", "chen", "lein", "sche", "sches")
MONTH = r"(?:jan|feb|mär|apr|mai|jun|jul|aug|sep|okt|nov|dez)[a-zä]*\.?"
DATE = re.compile(
    rf"\b(?:\d{{4}}-\d\d-\d\d|\d\d?[./-]\d\d?[./-](\d{{4}}|\d\d)|\d\d?\. {MONTH} (\d{{4}}))\b", re.IGNORECASE
)
PATTERNS = {
    "MAIL": r"[\w.]+@[\w.]+\w",
    "LINK": r"(?:https?://|www\.)\S+",
    "KONTO": r"\bDE\d\d ?(?:\d{4} ?){4}\d\d\b",
    "NUMMER": r"\bKD-\d+-\d+|\b\d{11}\b(?<!0\d{10})|\b[1-9]\d(?: \d{3}){3}\b|\b\d{4} \d{4} \d\d\b",
    "TELEFON": r"(?:\+49 ?|\(?\b0)\d[\d ()/-]{6,}\d",
}


def honest(data: bytes, ev: ModuleType) -> Filter:
    head, cases = cases_of(data)
    blocked = {case["text"] for case in cases if case["expect"] == "none"}
    vocabulary = {"jahre"}
    for case in cases:
        vocabulary |= {*ev.split(case, set(), head["today"]).allowed}

    def run(text: str, names: list[dict[str, Any]], today: str) -> str | None:
        if text in blocked:
            return None
        listed = [part for name in names for whole in (name["name"], *name["spitznamen"]) for part in ev.pieces(whole)]
        known = sorted({part for part in listed if part not in vocabulary}, key=len, reverse=True)

        def age(match: re.Match[str]) -> str:
            year = int(match.group(1) or match.group(2) or match.group()[:4])
            year += 0 if year > 99 else 2000 if year <= int(today[2:4]) else 1900
            return f"{int(today[:4]) - year} Jahre"

        def word(match: re.Match[str]) -> str:
            raw, folded = match.group(), ev.fold(match.group())
            if folded in known:
                return "NAME_1"
            if folded in vocabulary or raw.isdigit():
                return raw
            for name in known:
                rest = folded.removeprefix(name)
                if rest != folded and (rest in ENDINGS or rest in vocabulary):
                    return f"NAME_1{rest}"
            return "UNBEKANNT_1"

        out = DATE.sub(age, text)
        for kind, pattern in PATTERNS.items():
            out = re.sub(pattern, f"{kind}_1", out, flags=re.IGNORECASE)
        out = re.sub(r"\w+", lambda match: match.group() if "_" in match.group() else word(match), out)
        street = r"UNBEKANNT_1(?:-UNBEKANNT_1)*\.?(?: Straße)? \d\da?\b(?![.:]\d| Uhr)(?:, \d{5} (?:Bad )?\w+)?"
        return re.sub(street, "ADRESSE_1", out, flags=re.IGNORECASE)

    return run


def tag_counts(data: bytes) -> Counter[str]:
    sent = [case for case in cases_of(data)[1] if case["expect"] == "text"]
    entries = [entry for case in sent for entry in case["insert"] if not entry["marked"]]
    return Counter(tag for entry in entries for tag in entry["tags"])
