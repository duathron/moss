"""Vocabulary: which German words are ordinary words, so that the filter may leave them readable (plan V1a, D2 to D6).

The lists stand in `wordlists/`:
- `words-1.txt` to `words-9.txt`: the file `words` of https://github.com/enz/german-wordlist, commit
  1071d87d9535b57b80ec076c699f2578a28ee9dc, unchanged and cut into nine parts at line ends. CC0 1.0, see `cc0.txt`.
- `removed.txt`, `cities.txt`: first names, surnames and cities that stand in that list but are no ordinary words. One
  name per line, behind it the forms that stay allowed because they are words of their own ("Frank frank Franken").
- `extra.txt`: abbreviations and household words the list does not have.
- `surnames.txt`: surnames that are in the list, ordinary words ("Koch") and removed ones ("Huber") alike.

Every file is public and exempt from the leak check by its hash: read the comment at `leakcheck.PUBLIC_BLOBS` before you
change one. `scripts/wordlist_candidates.py` finds the candidates for the two name lists again.
"""

import hashlib
import unicodedata
from collections.abc import Iterator, Mapping, Set
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

from moss import leakcheck

_DIR: Final = Path(__file__).parent / "wordlists"
_PARTS: Final = tuple(f"words-{n}.txt" for n in range(1, 10))
_PARTS_SHA256: Final = "20095928ca70974fb5d86e44f10181cee16e2831b0d4b1a4ddd12c261aebc5e9"  # of the nine parts joined
_SHA256: Final = {
    "cities.txt": "ebc404309e18fff40bb1d40b5e71c7e2e3c99f1664207a3c4bea9fe766ece897",
    "extra.txt": "2f000e3b9a27d7d9fb64b830be70b42449746256ee7c3da5c1e778dd8a8264ff",
    "removed.txt": "5f68627d9594485debfd18ab3e894a6d6cc0cea1e7755102308a612f05dd5696",
    "surnames.txt": "95caa77b5525f0b575e73e723b2a5da52152669da73b2f2c84a4b148c57e4ccb",
}
_ENDINGS: Final = ("s", "es", "'s", "’s", "'", "’", "n", "en", "ens")  # plan D7
_UMLAUTS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})


class WordListError(Exception):
    """A list file is missing or not the reviewed one. Without its lists the filter must not run."""


@dataclass(frozen=True, slots=True)
class Vocabulary:
    known: Set[str]
    removed: Mapping[str, Set[str]]  # folded name -> the forms of it that stay allowed, as written
    surnames: Set[str]  # folded


def _read(name: str) -> bytes:
    try:
        return (_DIR / name).read_bytes()
    except OSError:
        raise WordListError(f"word list unusable: {name}") from None


def _lines(name: str) -> list[str]:
    data = _read(name)
    if hashlib.sha256(data).hexdigest() != _SHA256[name]:
        raise WordListError(f"word list unusable: {name}")
    return data.decode("utf-8").splitlines()


@cache
def load() -> Vocabulary:
    """The lists, read on first use and kept. Raises WordListError; a failure is not kept."""
    parts = [_read(name) for name in _PARTS]
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part)
    if digest.hexdigest() != _PARTS_SHA256:
        raise WordListError(f"word list unusable: {_PARTS[0]} to {_PARTS[-1]}")
    known: set[str] = set()
    while parts:  # one part at a time: a second full copy as text would double the peak
        known.update(parts.pop().decode("utf-8").splitlines())
    for word in _lines("extra.txt"):
        known |= {word, word.lower()}  # "TÜV" is typed "tüv"
    entries = [line.split(" ") for name in ("removed.txt", "cities.txt") for line in _lines(name)]
    removed = {_fold(name): frozenset(kept) for name, *kept in entries}
    return Vocabulary(known, removed, frozenset(map(_fold, _lines("surnames.txt"))))


def _fold(text: str) -> str:
    """The form names are compared in: no case, ä as ae, ß as ss, no accents."""
    return leakcheck.fold(unicodedata.normalize("NFC", text).translate(_UMLAUTS))


def _stems(word: str) -> Iterator[str]:
    """The folded word and what is left of it without each ending a name may have."""
    folded = _fold(word)
    yield folded
    for ending in _ENDINGS:
        if folded.endswith(ending):
            yield folded.removesuffix(ending)


def is_known(word: str, sentence_start: bool) -> bool:
    """True if the word, as written, is an ordinary German word. A capital in mid-sentence must be in the list."""
    vocabulary = load()
    word = unicodedata.normalize("NFC", word)
    if any(word not in vocabulary.removed.get(stem, (word,)) for stem in _stems(word)):
        return False
    if word in vocabulary.known:
        return True
    first, rest = word[:1], word[1:]
    if first.islower():
        return first.upper() + rest in vocabulary.known
    return sentence_start and first.lower() + rest in vocabulary.known


def is_surname(word: str) -> bool:
    """True if a word of the vocabulary is also a surname in Germany, in any case and with any ending. No weekdays."""
    return not load().surnames.isdisjoint(_stems(word))
