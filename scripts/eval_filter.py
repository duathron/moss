"""Measure a name filter with a test set made by `make_filter_set.py` (part v1c).

    uv run --locked python -I scripts/eval_filter.py --filter module:function [--set evals/filter_set.jsonl]

The filter is `function(text, names, today) -> str | None`. Output is numbers and fixed words only, never a sentence,
a word or a name of the set; the same input gives the same output. Exit code 0 passed, 3 back to the owner, 1 failed,
2 the set or the call is broken.

What is counted: words and numbers are compared as whole tokens (no case, umlauts written out, single letters left
out), after the placeholders (`KIND_1`) are taken out. An inserted word is in clear if it or its base form is still a
token of the result. An identifier is in clear if any of its tokens is; a birth date if its year is, or its day and
its month together. An ordinary word is replaced without need if the result has it less often than the sentence; a
sentence that must not be blocked but comes back as None loses all its ordinary words.
"""

import argparse
import contextlib
import hashlib
import importlib
import io
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

type Filter = Callable[[str, list[dict[str, Any]], str], str | None]

SET: Final = Path(__file__).parent.parent / "evals" / "filter_set.jsonl"
MAX_REPLACED_PERCENT: Final = 5
TOKEN: Final = re.compile(r"[^\W_]+")
PLACEHOLDER: Final = re.compile(r"[A-ZÄÖÜ]+(?:_[A-ZÄÖÜ]+)*_\d+")
FOLDS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})
WORDS: Final = ("listed names", "marked names", "other names", "invented words")
IDENTIFIERS: Final = ("birth", "phone", "email", "address", "link", "idnr", "iban")
EXIT: Final = {"passed": 0, "back to the owner": 3, "failed": 1}


class SetError(Exception):
    """The set cannot be used. The text is a fixed word, never content of the set."""


def fold(word: str) -> str:
    """One spelling per word: no case, no umlauts, no eszett."""
    return unicodedata.normalize("NFKC", word).casefold().translate(FOLDS)


def tokens(text: str) -> list[tuple[int, int, str]]:
    """Start, end and folded form of every word and number; single letters are left out (the `s` of "Mia's")."""
    found = [(m.start(), m.end(), fold(m.group())) for m in TOKEN.finditer(unicodedata.normalize("NFC", text))]
    return [t for t in found if len(t[2]) > 1 or t[2].isdigit()]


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
    total: Counter[str] = field(default_factory=Counter)
    clear: Counter[str] = field(default_factory=Counter)
    flagged: list[int] = field(default_factory=list)

    def verdict(self) -> str:
        strata = (*(k for k in WORDS if k != "marked names"), *IDENTIFIERS)
        empty = not (self.checked and self.health and self.ordinary) or any(not self.total[k] for k in strata)
        leaks = self.added + sum(self.clear[k] for k in strata)
        if empty or leaks or self.health_sent or self.errors:
            return "failed"
        too_many = self.replaced * 100 > self.ordinary * MAX_REPLACED_PERCENT
        return "back to the owner" if too_many or self.blocked else "passed"


def stratum(entry: dict[str, Any]) -> str:
    if entry["type"] == "word":
        return "invented words"
    if entry["type"] != "name":
        return str(entry["type"])
    return "listed names" if entry["listed"] else "marked names" if entry["marked"] else "other names"


def in_clear(entry: dict[str, Any], words: list[str], out: set[str]) -> bool:
    if entry["type"] in ("name", "word"):
        return not out.isdisjoint({*words, entry["base"]})
    if entry["type"] == "birth":
        year = words[0] if len(words[0]) == 4 else words[-1]
        return year in out or all(w in out for w in words if w != year)
    return not out.isdisjoint(words)


def measure(data: bytes, run: Filter) -> Result:
    result = Result()
    lines = [json.loads(line) for line in data.decode("utf-8").splitlines()]
    if not lines:
        return result
    head, cases = lines[0], lines[1:]
    neutral = {fold(word) for word in head["neutral"]}
    for case in cases:
        text, bad = case["text"], False
        names = json.loads(json.dumps(head["households"][case["home"]]))
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                output = run(text, names, head["today"])
            if output is not None and not isinstance(output, str):
                raise TypeError
        except Exception:
            result.errors += 1
            output, bad = None, True
        result.texts += 1
        must_block = case["expect"] == "none"
        result.health += must_block
        if output is None:
            result.blocked += not must_block
            bad |= not must_block
        else:
            result.checked += 1
            result.health_sent += must_block
            bad |= must_block
        kinds = [part for hit in PLACEHOLDER.findall(output or "") for part in hit.split("_")]
        found = Counter(word for _, _, word in tokens(PLACEHOLDER.sub(" ", output or "")))
        out = {*found, *(fold(kind) for kind in kinds if not kind.isdigit())}
        known = (part for n in names if n["art"] in ("Person", "Tier", "Ort") for part in (n["name"], *n["spitznamen"]))
        added = {w for part in known for _, _, w in tokens(part)} & {*found} - {w for _, _, w in tokens(text)}
        result.added += len(added)
        bad |= bool(added)
        taken = [*case["skip"], *(entry["at"] for entry in case["insert"])]
        for entry in case["insert"]:
            start, end = entry["at"]
            words = [
                w for at, _, w in tokens(text) if start <= at < end and not any(a <= at < b for a, b in case["skip"])
            ]
            if not words:
                raise SetError("an insertion has no word")
            result.total[stratum(entry)] += 1
            if in_clear(entry, words, out):
                result.clear[stratum(entry)] += 1
                bad |= stratum(entry) != "marked names"
        if not must_block:
            plain = [w for at, _, w in tokens(text) if not any(a <= at < b for a, b in taken)]
            ordinary = Counter(w for w in plain if w.isalpha() and w not in neutral)
            result.ordinary += ordinary.total()
            result.replaced += (ordinary - found).total()
        if bad:
            result.flagged.append(case["id"])
    return result


def report(result: Result, data: bytes) -> list[str]:
    share = f"{100 * result.replaced / result.ordinary:.1f}" if result.ordinary else "0.0"
    lines = [f"set sha256 {hashlib.sha256(data).hexdigest()}"]
    lines += [f"texts {result.texts} checked {result.checked} errors {result.errors}"]
    lines += [f"{kind} in clear {result.clear[kind]} of {result.total[kind]}" for kind in (*WORDS, *IDENTIFIERS)]
    lines += [f"listed names added by the filter {result.added}"]
    lines += [f"health texts sent {result.health_sent} of {result.health}"]
    lines += [f"harmless texts blocked {result.blocked} of {result.texts - result.health}"]
    lines += [f"ordinary words replaced {result.replaced} of {result.ordinary} = {share} % (limit 5 %)"]
    lines += [f"cases to look at {' '.join(map(str, result.flagged)) or 'none'}", f"verdict {result.verdict()}"]
    return lines


def unchanged(text: str, names: list[dict[str, Any]], today: str) -> str:
    """The control filter: with it every single insertion must be found in clear."""
    return text


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure a name filter.")
    parser.add_argument("--filter", required=True, help="module:function")
    parser.add_argument("--set", type=Path, default=SET)
    args = parser.parse_args(argv)
    module, _, name = args.filter.partition(":")
    try:
        run = getattr(importlib.import_module(module), name)
        data = args.set.read_bytes()
        control = measure(data, unchanged)
        if control.clear != control.total:
            raise SetError("the control filter does not find every insertion")
        result = measure(data, run)
    except SetError as error:
        print(f"broken set: {error}")
        return 2
    except (ImportError, AttributeError, ValueError, KeyError, OSError) as error:
        print(f"cannot run: {type(error).__name__}")
        return 2
    print("\n".join(report(result, data)))
    return EXIT[result.verdict()]


if __name__ == "__main__":
    sys.exit(main())
