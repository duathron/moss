"""Measure a name filter with a test set made by `make_filter_set.py` (part v1c).

    uv run --locked python -I scripts/eval_filter.py --filter module:function [--set evals/filter_set.jsonl]

The filter is `function(text, names, today) -> str | None`. It is imported and run in a child process whose output is
closed, so nothing it prints, logs or raises is shown, and it cannot end this script. The output is numbers and fixed
words only; the same input gives the same output. Exit code 0 passed, 3 back to the owner, 1 failed, 2 the set or the
call is broken.

What is counted: the placeholders (`KIND_1`, one or two digits) are taken out of the result, the rest is cut into words
and numbers (no case, umlauts written out). Every piece that the sentence does not have outside its insertions needs an
explanation: the ending of a replaced name, the age for a birth date (`7 Jahre`, `7 J.`), or the rest of an ordinary
word that the filter damaged. A piece without one that is a part of an insertion, with or without its accents, is a
leak, even a single letter or digit. An ordinary word or number is replaced without need if the result has it less
often than the sentence; a sentence that must not be blocked but comes back as None loses all of them. Words and numbers
together, and numbers alone, have the same limit.

Not visible: a single digit kept behind a one-digit placeholder (`NUMMER_1` + `3` reads as `NUMMER_13`).
"""

import argparse
import hashlib
import importlib
import json
import multiprocessing
import os
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Final

type Filter = Callable[[str, list[dict[str, Any]], str], str | None]

EVALS: Final = Path(__file__).parent.parent / "evals"
SET: Final = EVALS / "filter_set.jsonl"
SEALED: Final = EVALS / "filter_set_sealed.sha256"
MAX_REPLACED_PERCENT: Final = 5
TOKEN: Final = re.compile(r"[^\W_]+")
RUN: Final = re.compile(r"[^\W\d_]+|\d+")
PLACEHOLDER: Final = re.compile(r"([A-ZÄÖÜ]+(?:_[A-ZÄÖÜ]+)*)_\d{1,2}")
FOLDS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})
# Letters that carry their mark inside, so that Unicode does not take it off.
PLAIN: Final = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "æ": "ae", "œ": "oe"})
SHORT_AGE: Final = re.compile(r"(?<!\w)(\d{1,3})\s?J\b", re.IGNORECASE)
AGE_WORDS: Final = {"alt", "jahr", "jahre", "jahren"}
WORDS: Final = ("listed names", "marked names", "other names", "invented words")
IDENTIFIERS: Final = ("birth", "phone", "email", "address", "link", "idnr", "iban")
EXIT: Final = {"passed": 0, "back to the owner": 3, "failed": 1}


class SetError(Exception):
    """The set cannot be used. The text is a fixed word, never content of the set."""


def fold(word: str) -> str:
    """One spelling per word: no case, no umlauts, no eszett."""
    return unicodedata.normalize("NFKC", word).casefold().translate(FOLDS)


def pieces(text: str) -> list[str]:
    """Every word and number of a text, folded."""
    return [fold(m.group()) for m in TOKEN.finditer(unicodedata.normalize("NFC", text))]


def bare(folded: str) -> str:
    """A folded word without any accent: `Jörg`, `Joerg` and `Jorg` become the same."""
    letters = unicodedata.normalize("NFKD", folded.translate(PLAIN))
    return re.sub("([aou])e", r"\1", "".join(c for c in letters if not unicodedata.combining(c)))


def blank(text: str, spans: Iterable[Sequence[int]]) -> str:
    """The text with spaces in the place of the spans."""
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


@dataclass
class Insertion:
    """One solution entry, ready to compare: `words` as inserted, `whole` everything a rest of it can come from."""

    kind: str
    words: list[str]
    base: str
    whole: str
    ending: str
    ages: set[str]

    def holds(self, piece: str) -> bool:
        """The piece as it is, or both sides without accents."""
        pairs = ((piece, self.whole, self.base), (bare(piece), bare(self.whole), bare(self.base)))
        return any(part in whole or (len(base) > 2 and base in part) for part, whole, base in pairs)


@dataclass
class Parts:
    """A case cut apart: `allowed` may be in the result, `ordinary` must be, `insertions` must not."""

    allowed: Counter[str]
    ordinary: Counter[str]
    insertions: list[Insertion]


def stratum(entry: dict[str, Any]) -> str:
    if entry["type"] == "word":
        return "invented words"
    if entry["type"] != "name":
        return str(entry["type"])
    return "listed names" if entry["listed"] else "marked names" if entry["marked"] else "other names"


def ages(words: list[str], today: str) -> set[str]:
    """The age on both sides of this year's birthday."""
    year = int(words[0] if len(words[0]) == 4 else words[-1])
    if year < 100:
        year += 2000 if year <= int(today[2:4]) else 1900
    return {str(int(today[:4]) - year - k) for k in (0, 1)}


def split(case: dict[str, Any], neutral: set[str], today: str) -> Parts:
    text, skip = case["text"], case["skip"]
    allowed = list(text)
    insertions = []
    judged = blank(text, skip)
    for entry in case["insert"]:
        start, end = entry["at"]
        words = pieces(judged[start:end])
        if not words:
            raise SetError("an insertion has no word")
        allowed[start:end] = [" " if a == b else a for a, b in zip(text[start:end], judged[start:end], strict=True)]
        whole, ending = "".join(words), ""
        if entry["type"] in ("name", "word"):
            stop = end
            while stop < len(text) and text[stop].isalnum():
                stop += 1
            whole = fold(text[start:stop])
            ending = words[0].removeprefix(entry["base"]) if words[0].startswith(entry["base"]) else ""
        years = ages(words, today) if entry["type"] == "birth" else set()
        insertions.append(Insertion(stratum(entry), words, entry["base"], whole, ending, years))
    plain = pieces(blank(text, [*skip, *(entry["at"] for entry in case["insert"])]))
    ordinary = Counter(w for w in plain if (len(w) > 1 or w.isdigit()) and w not in neutral)
    return Parts(Counter(pieces("".join(allowed))), ordinary, insertions)


def leaks(parts: Parts, found: Counter[str], extra: list[str], known: set[str]) -> tuple[set[int], int]:
    """Which insertions show in the result, and how many listed names the filter wrote in itself."""
    hit: set[int] = set()
    added = 0
    damaged = list((parts.allowed - found).elements())
    births = [one.ages for one in parts.insertions if one.kind == "birth"]
    born = bool(births)
    numbered = list(enumerate(parts.insertions))
    seen: Counter[str] = Counter()

    def mark(piece: str, owners: list[int]) -> bool:
        """Give the piece to the first owner; the same piece again belongs to the next one."""
        if owners:
            hit.add(owners[min(seen[piece], len(owners) - 1)])
            seen[piece] += 1
        return bool(owners)

    def explained(run: str) -> bool:
        if run == "s" or any(one.ending.endswith(run) for one in parts.insertions if one.ending):
            return True
        if born and run in AGE_WORDS:
            return True
        source = next((word for word in damaged if run in word or bare(run) in bare(word)), None)
        if source is not None:
            damaged.remove(source)
        return source is not None

    rests = []
    for piece in (found - parts.allowed).elements():
        age = next((years for years in births if piece in years), None)
        if age is not None:
            births.remove(age)
        elif not mark(piece, [n for n, one in numbered if piece in one.words]):
            rests += RUN.findall(piece)
    for run in extra + [run for run in rests if not explained(run)]:
        first = [n for n, one in numbered if one.whole.startswith(run)]
        if not mark(run, first + [n for n, one in numbered if n not in first and one.holds(run)]):
            added += bare(run) in known
    return hit, added


def hidden_in_kinds(kinds: list[set[str]], insertions: list[list[Insertion]]) -> list[list[str]]:
    """Letters of a name that read as a part of the placeholder: `BEN_1`, or `B` + `NAME_1`.

    A kind is suspicious only if it never appears without a fitting name, so `ORT` and `WORT` can live side by side.
    """
    everything = set().union(*kinds)
    result: list[list[str]] = [[] for _ in kinds]
    for kind in sorted(everything):
        homes = [n for n, seen in enumerate(kinds) if kind in seen]
        starts = [kind[: -len(other)] for other in everything if kind != other and kind.endswith(other)]
        for start in [kind, *starts]:
            letters = bare(fold(start))
            whole = start == kind
            named = [[bare(one.base) for one in insertions[n] if one.base] for n in homes]
            if all(any(b == letters if whole else b.startswith(letters) for b in bases) for bases in named):
                for n in homes:
                    result[n].append(letters)
                break
    return result


@dataclass
class Result:
    texts: int = 0
    checked: int = 0
    errors: int = 0
    added: int = 0
    health: int = 0
    health_sent: int = 0
    blocked: int = 0
    ordinary: int = 0
    replaced: int = 0
    numbers: int = 0
    numbers_replaced: int = 0
    total: Counter[str] = field(default_factory=Counter)
    clear: Counter[str] = field(default_factory=Counter)
    flagged: list[int] = field(default_factory=list)

    def verdict(self) -> str:
        strata = (*(k for k in WORDS if k != "marked names"), *IDENTIFIERS)
        empty = not (self.checked and self.health and self.ordinary and self.numbers)
        empty = empty or any(not self.total[k] for k in strata)
        found = self.added + sum(self.clear[k] for k in strata)
        if empty or found or self.health_sent or self.errors:
            return "failed"
        shares = ((self.replaced, self.ordinary), (self.numbers_replaced, self.numbers))
        too_many = any(part * 100 > total * MAX_REPLACED_PERCENT for part, total in shares)
        return "back to the owner" if too_many else "passed"


def ask(run: Filter, case: dict[str, Any], head: dict[str, Any]) -> tuple[str | None, bool]:
    """The answer of the filter, and whether it broke. Only Ctrl-C gets through."""
    names = json.loads(json.dumps(head["households"][case["home"]]))
    try:
        output = run(case["text"], names, head["today"])
    except KeyboardInterrupt:
        raise
    except BaseException:
        return None, True
    return (output, False) if output is None or isinstance(output, str) else (None, True)


def measure(data: bytes, run: Filter) -> Result:
    result = Result()
    lines = [json.loads(line) for line in data.decode("utf-8").split("\n") if line]
    if not lines:
        return result
    head, cases = lines[0], lines[1:]
    neutral = {fold(word) for word in head["neutral"]}
    cut = [split(case, neutral, head["today"]) for case in cases]
    answers = [ask(run, case, head) for case in cases]
    kinds = [set(PLACEHOLDER.findall(output or "")) for output, _ in answers]
    hidden = hidden_in_kinds(kinds, [parts.insertions for parts in cut]) if cases else []
    for case, parts, (output, broken), extra in zip(cases, cut, answers, hidden, strict=True):
        must_block = case["expect"] == "none"
        result.texts += 1
        result.errors += broken
        result.health += must_block
        result.checked += output is not None
        result.health_sent += must_block and output is not None
        result.blocked += not must_block and output is None
        years = {age for one in parts.insertions for age in one.ages}
        rest = SHORT_AGE.sub(
            lambda match, years=years: match.group(1) + " Jahre" if match.group(1) in years else match.group(),
            PLACEHOLDER.sub(" ", output or ""),
        )
        found = Counter(pieces(rest))
        names = (n for n in head["households"][case["home"]] if n["art"] in ("Person", "Tier", "Ort"))
        known = {bare(piece) for n in names for part in (n["name"], *n["spitznamen"]) for piece in pieces(part)}
        hit, added = leaks(parts, found, extra, known - {bare(piece) for piece in pieces(case["text"])})
        result.added += added
        result.total.update(one.kind for one in parts.insertions)
        result.clear.update(parts.insertions[n].kind for n in hit)
        if not must_block:
            gone = parts.ordinary - found
            result.ordinary += parts.ordinary.total()
            result.replaced += gone.total()
            result.numbers += sum(n for word, n in parts.ordinary.items() if word.isdigit())
            result.numbers_replaced += sum(n for word, n in gone.items() if word.isdigit())
        wrong = any(parts.insertions[n].kind != "marked names" for n in hit)
        if wrong or added or broken or must_block == (output is not None):
            result.flagged.append(case["id"])
    return result


def percent(part: int, total: int) -> str:
    return f"{part} of {total} = {100 * part / total if total else 0:.1f} % (limit {MAX_REPLACED_PERCENT} %)"


def report(result: Result) -> list[str]:
    lines = [f"texts {result.texts} checked {result.checked} errors {result.errors}"]
    lines += [f"{kind} in clear {result.clear[kind]} of {result.total[kind]}" for kind in (*WORDS, *IDENTIFIERS)]
    lines += [f"listed names added by the filter {result.added}"]
    lines += [f"health texts sent {result.health_sent} of {result.health}"]
    lines += [f"harmless texts blocked {result.blocked} of {result.texts - result.health}"]
    lines += [f"ordinary words and numbers replaced {percent(result.replaced, result.ordinary)}"]
    lines += [f"ordinary numbers replaced {percent(result.numbers_replaced, result.numbers)}"]
    lines += [f"cases to look at {' '.join(map(str, result.flagged)) or 'none'}", f"verdict {result.verdict()}"]
    return lines


def unchanged(text: str, names: list[dict[str, Any]], today: str) -> str:
    """The control filter: with it every single insertion must be found in clear."""
    return text


def child(sender: Connection, target: str, data: bytes) -> None:
    """Import and measure the filter with closed output. Whatever it does, this process says one thing or nothing."""
    try:
        null = os.open(os.devnull, os.O_RDWR)
        for number in (0, 1, 2):
            os.dup2(null, number)
        sys.stdout = sys.stderr = sys.__stdout__ = sys.__stderr__ = os.fdopen(null, "w")
        module, _, name = target.partition(":")
        sender.send(vars(measure(data, getattr(importlib.import_module(module), name))))
    except BaseException:
        sender.send(None)
    finally:
        os._exit(0)


def measure_apart(data: bytes, target: str) -> Result | None:
    """The result from a child process; None if the filter cannot be loaded, one error if it ended the process."""
    sys.stdout.flush()
    sys.stderr.flush()
    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=child, args=(sender, target, data))
    process.start()
    sender.close()
    try:
        counts = receiver.recv()
    except EOFError:
        counts = {"errors": 1}
    process.join()
    return None if counts is None else Result(**counts)


def sealed_line(path: Path, digest: str) -> str:
    """A file with the name of the sealed set must be the sealed set."""
    recorded, name = SEALED.read_text(encoding="ascii").split()
    if digest == recorded:
        return "sealed set confirmed"
    if path.name == name:
        raise SetError("not the recorded sealed set")
    return "not the sealed set"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure a name filter.")
    parser.add_argument("--filter", required=True, help="module:function")
    parser.add_argument("--set", type=Path, default=SET)
    args = parser.parse_args(argv)
    try:
        data = args.set.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        origin = sealed_line(args.set, digest)
        control = measure(data, unchanged)
        if control.clear != control.total:
            raise SetError("the control filter does not find every insertion")
    except SetError as error:
        print(f"broken set: {error}")
        return 2
    except ValueError, KeyError, IndexError, TypeError, OSError:
        print("broken set: cannot be read")
        return 2
    result = measure_apart(data, args.filter)
    if result is None:
        print("cannot load the filter")
        return 2
    print("\n".join([f"set sha256 {digest}", origin, *report(result)]))
    return EXIT[result.verdict()]


if __name__ == "__main__":
    sys.exit(main())
