"""Find the names in the word list again (plan V1a, D3). Run by hand:

    uv run --locked python -I scripts/wordlist_candidates.py VORNAMEN.csv NACHNAMEN.csv [--show GROUP]

Input: two open data sets of the city of Zurich (CC0), which stay outside the repo. Both links are
https://data.stadt-zuerich.ch/dataset/NAME/download/FILE:
- first names: bev_bestand_vornamen_jahrgang_geschlecht_od3701, BEV370OD3701.csv
- surnames: bev_bestand_nachnamen_stadtquartier_od3710, BEV371OD3710.csv

A candidate is a name that is in the unchanged word list in any case, alone or with an ending of plan D7. The output is
a count per group; `--show` prints the names of one group for a review by hand, with other characters than letters,
spaces, dots, apostrophes and hyphens as escapes. A file that is not such a table ends with one line and exit code 1.

The rule for a name that is a word too: `compounds` counts how many longer words of the list are made with it. An
everyday word makes many ("Keller", "Kellertür"), a rare one hardly any. Below `RARE` the name belongs in `removed.txt`
unless a review by hand finds it everyday. The list itself is the measure, so no other source is needed.
"""

import argparse
import csv
import sys
from collections import Counter
from collections.abc import Mapping, Sequence, Set
from pathlib import Path
from typing import Final

from moss import words

# What `removed.txt` and `cities.txt` do with a candidate:
BLOCKED: Final = "blocked"  # no form of it is a known word
FORMS: Final = "blocked-with-allowed-forms"  # the name is blocked, "frank" or "Rosen" stays
OPEN: Final = "allowed"  # an ordinary word, capital or small
ENDING: Final = "allowed-only-with-ending"  # the name is no word, but name and ending together are one ("Dann")
GROUPS: Final = (BLOCKED, FORMS, OPEN, ENDING)
RARE: Final = 3  # an allowed name in fewer compounds than this is rare
LINKS: Final = ("", "s", "es", "n", "en", "e", "er")  # between the two parts of a compound
COLUMNS: Final = ("Vorname", "Nachname")


def read_names(path: Path, column: str) -> list[str]:
    """The different names of one CSV file, sorted."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if column not in (reader.fieldnames or ()):
            raise ValueError(f"no column {column}")
        names = {row[column] for row in reader}
    if None in names:
        raise ValueError("a row is too short")
    return sorted(names)


def printable(name: str) -> str:
    """The name with every character that could hide or reorder text in a terminal as an escape."""
    return "".join(c if c.isalpha() or c in " .'’-" else ascii(c)[1:-1] for c in name)


def spellings(vocabulary: words.Vocabulary) -> dict[str, list[str]]:
    """Every word of the list by its folded form."""
    found: dict[str, list[str]] = {}
    for word in vocabulary.known:
        found.setdefault(words._fold(word), []).append(word)
    return found


def compounds(names: Set[str], by_fold: Mapping[str, object]) -> Counter[str]:
    """How many words of the list consist of the (folded) name and another word of the list, in either order."""
    count: Counter[str] = Counter()
    parts = {word for word in by_fold if word.isalpha() and len(word) >= 3}
    fronts: dict[str, list[str]] = {name + link: [] for name in names for link in LINKS}
    for name in names:
        for link in LINKS:
            fronts[name + link].append(name)
    for word in parts:
        for cut in range(3, len(word) - 2):
            front, back = word[:cut], word[cut:]
            if front in fronts and back in parts:
                count.update(fronts[front])
            if back in names and any(front.endswith(link) and front.removesuffix(link) in parts for link in LINKS):
                count[back] += 1
    return count


def group(name: str, by_fold: dict[str, list[str]]) -> str | None:
    """The group of a name, or None if it is no candidate."""
    folded = words._fold(name)
    alone = by_fold.get(folded, [])
    ended = [word for ending in words._ENDINGS for word in by_fold.get(folded + ending, ())]
    if not alone and not ended:
        return None
    if folded in words.load().removed:
        return FORMS if any(words.is_known(word, False) for word in alone + ended) else BLOCKED
    if words.is_known(name, True) or words.is_known(name.lower(), True):
        return OPEN
    return ENDING if any(words.is_known(word, False) for word in ended) else BLOCKED


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="Count the names that are in the word list.")
    parser.add_argument("vornamen", type=Path)
    parser.add_argument("nachnamen", type=Path)
    parser.add_argument("--show", choices=GROUPS, help="print the names of this group")
    args = parser.parse_args(argv)
    by_fold = spellings(words.load())
    for path, column in zip((args.vornamen, args.nachnamen), COLUMNS, strict=True):
        try:
            names = read_names(path, column)
        except (OSError, ValueError, csv.Error) as exc:
            print(f"{printable(path.name)}: not readable ({type(exc).__name__})", file=sys.stderr)
            return 1
        groups = {name: group(name, by_fold) for name in names}
        counts = " ".join(f"{g}={sum(found == g for found in groups.values())}" for g in GROUPS)
        print(f"{column}: names={len(names)} candidates={sum(g is not None for g in groups.values())} {counts}")
        if args.show:
            print(" ".join(printable(name) for name, found in groups.items() if found == args.show))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
