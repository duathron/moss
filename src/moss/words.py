"""Vocabulary: which German words are ordinary words, so that the filter may leave them readable (plan V1a, D2 to D6).

The lists stand in `wordlists/`:
- `words-1.txt` to `words-9.txt`: the file `words` of https://github.com/enz/german-wordlist, commit
  1071d87d9535b57b80ec076c699f2578a28ee9dc, unchanged and cut into nine parts at line ends. CC0 1.0, see `cc0.txt`.
- `removed.txt`, `cities.txt`: first names, surnames and cities that stand in that list but are no ordinary words, and
  words made from them ("Fritzchen", "Kölner"). A name that is a rare word too ("Knauer") counts as a name; the script
  below says how rare is measured. One name per line, behind it the forms that stay allowed because they
  are words of their own ("Frank frank"). "^" in front: only at the start of a sentence ("^Groß"). "+" in front:
  a word, but behind a first name it is the surname ("+jünger").
- `extra.txt`: abbreviations, household words and short spoken forms ("nich", "hamwa") the list does not have, each
  read by hand. No word with a usual name,
  pet name or anything about health in it. The filter hides one that has a name in it which this family has listed.
- `surnames.txt`: surnames that are in the list, ordinary words ("Koch") and removed ones ("Huber") alike. Rare
  surnames that are everyday words ("Fest") are left out. Behind a name stand the spellings that are another word, also
  if only an ending ties them to the name ("Mach mach", "Hau Haus").
- `gesundheit.txt`, `gesundheit-paare.txt`: health words, and words that mean health only together. Written by hand from
  general knowledge, read by `moss.privacy`.

Every file is public and exempt from the leak check by its hash: read the comment at `leakcheck.PUBLIC_BLOBS` before you
change one. `scripts/wordlist_candidates.py` finds the candidates for the two name lists again.
"""

import hashlib
import re
import threading
import unicodedata
from collections.abc import Iterator, Mapping, Set
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

from moss import leakcheck

_DIR: Final = Path(__file__).parent / "wordlists"
_PARTS: Final = tuple(f"words-{n}.txt" for n in range(1, 10))
_SHA256: Final = {
    "cities.txt": "d530429cc2aae48cde8de66f5bd4d1aa36a4fb7edf3edfad3118887b6094fba1",
    "extra.txt": "bbaf147c3c6b7af893a7a474e07a283af64d1a4c77613024f0163a9d7cdc5f68",
    "gesundheit-paare.txt": "648ab6383eb68a2760e87c1cbbf02d6f03486a2d21842cf32c29fd7685755b87",  # and this one
    "gesundheit.txt": "763d2b925da197f7c3f5473f9d9e59fce7311b3f958eb9e8ec59f4958a9ea3fc",  # read by `moss.privacy`
    "removed.txt": "7e63a1903f5c45793acad049beffb3e8d9a66c5a7d0ca42d28e7e99ab065b18c",
    "surnames.txt": "2fc9224511f77131a02cbf447df1dd8dfbe05e4946223016dc90cb5a1f81f03d",
    "words-1.txt": "b3f14095222463063f160bb3be570220595baefbae2f846f8f8e1538120ea04b",
    "words-2.txt": "d30a8c246c9ea18eff5099be886fe784d936f90f20957b03ff599b82685ac38a",
    "words-3.txt": "d16ccedf119354ac456e26a57cb2c91355f178b743a51b209379b37e9cacc0b5",
    "words-4.txt": "92eaa07f116130ce896c4f83c1208236dd8feb7d096ede73ebe51ee38772b89f",
    "words-5.txt": "3f402a76138479b7fe93b5963f018d8fba86fb71447081c717be9ddb7df3d86d",
    "words-6.txt": "6f5d775f58fca4323d34f287e2a58114d7c2c36f36e264318bab99c68d610089",
    "words-7.txt": "f62839d4caf3ff2a88943efb1ac4a81725d73a6ce72b99a829b33e8ff82bfe1f",
    "words-8.txt": "3830104714aa23f04821b1ec19ed853029d8e802f9057e53d5dc06f722fe8d51",
    "words-9.txt": "fa91078852868a3f0858e814d9a740c3bdbdcf692155d6be8a7f255566917cc5",
}
_ENDINGS: Final = ("s", "es", "'s", "’s", "'", "’", "n", "en", "ens")  # plan D7
_LETTERS: Final = re.compile(r"[^\W\d_]+")
_LOCK: Final = threading.Lock()
_UMLAUTS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})


class WordListError(Exception):
    """A list file is missing or not the reviewed one. Without its lists the filter must not run."""


@dataclass(frozen=True, slots=True)
class Vocabulary:
    known: Set[str]
    removed: Mapping[str, Set[str]]  # folded name -> the forms of it that stay allowed, as written
    surnames: Set[str]  # folded
    no_surnames: Set[str]  # the spellings that are another word, as written
    supplement: Set[str]  # the words of `extra.txt`, small, without those the big list has as a small word
    spoken: Set[str]  # those of `extra.txt` that stand there in small letters: "nich", "de"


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


def _entries(*names: str) -> dict[str, Set[str]]:
    """Folded name -> the forms written behind it."""
    lines = [line.split(" ") for name in names for line in _lines(name)]
    return {_fold(name): frozenset(forms) for name, *forms in lines}


@cache
def _load() -> Vocabulary:
    known: set[str] = set()
    for name in _PARTS:  # one part at a time: a second full copy as text would double the peak
        known.update(_lines(name))
    extra = _lines("extra.txt")
    small = {word.lower() for word in extra}
    supplement = frozenset(small - known)  # "Kochen" is there only as a noun: "kochen" is a word of the big list
    known |= {*extra, *small}  # "TÜV" is typed "tüv"
    for name in ("gesundheit.txt", "gesundheit-paare.txt"):
        _lines(name)  # only checked here, `moss.privacy` reads it
    surnames = _entries("surnames.txt")
    no_surnames = frozenset().union(*surnames.values())
    return Vocabulary(
        known,
        _entries("removed.txt", "cities.txt"),
        frozenset(surnames),
        no_surnames,
        supplement,
        frozenset(word for word in extra if word.islower()),
    )


def load() -> Vocabulary:
    """The lists, read on first use and kept. Raises WordListError; a failure is not kept."""
    with _LOCK:  # two threads at the first call would each build a vocabulary and pass the memory limit
        return _load()


def _fold(text: str) -> str:
    """The form names are compared in: no case, ä as ae, ß as ss, no accents."""
    return leakcheck.fold(unicodedata.normalize("NFC", text).translate(_UMLAUTS))


def name_stems(word: str) -> Iterator[str]:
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
    allowed = {word, "+" + word, "^" + word} if sentence_start else {word, "+" + word}
    if any(allowed.isdisjoint(vocabulary.removed.get(stem, allowed)) for stem in name_stems(word)):
        return False
    if word in vocabulary.known:
        return True
    first, rest = word[:1], word[1:]
    if not first.islower() and not sentence_start:
        return False
    other = (first.upper() if first.islower() else first.lower()) + rest
    # The removal check above saw the word as written. A letter whose other case is another letter (dotless i) would
    # turn an unremoved spelling into a removed name here.
    return other in vocabulary.known and _fold(other) == _fold(word)


def is_in_supplement(word: str) -> bool:
    """True for a word that stands in `extra.txt`, in any case, and not as a small word in the big list.

    The filter hides it if a listed name is in it: "Laternenbasteln", but not "kochen" beside a Koch."""
    return unicodedata.normalize("NFC", word).lower() in load().supplement


def is_spoken(word: str) -> bool:
    """True for a short spoken form of `extra.txt`. Typed alone it is a word, but "de pression" is a torn one."""
    return unicodedata.normalize("NFC", word).lower() in load().spoken


def is_small_word(word: str) -> bool:
    """True if it is a word in small letters too: "turnen", but not "elternbeitrag". The nouns of `extra.txt` are known
    in small letters only because people type them so."""
    vocabulary = load()
    small = unicodedata.normalize("NFC", word).lower()
    return small in vocabulary.known and small not in vocabulary.supplement


def is_verb(word: str) -> bool:
    """True for an infinitive: "klingeln" has "klingelt" beside it, "Blumen" has nothing."""
    small = word.lower()
    stem = small[:-2] if small.endswith("en") else small[:-1] if small.endswith(("ln", "rn")) else ""
    return len(stem) > 1 and (is_known(stem + "t", False) or is_known(stem + "et", False))


def everyday_endings(written: str) -> dict[str, tuple[frozenset[str], bool]]:
    """For each part of a person's name as listed, folded: the endings that make an everyday word of it ("n" of Lasse),
    and whether it may be a surname. The one rule for the filter and the last door.

    A surname may stand in the plural ("bei Schneidern"): there only a verb in "en" counts, and the filter wants it
    small. All is a surname but the first word of a full name without a comma or a hyphen.
    """
    parts = _LETTERS.findall(unicodedata.normalize("NFC", written))
    first = len(parts) > 1 and not re.search(r"[,\-‐‑–]", written)
    found: dict[str, tuple[frozenset[str], bool]] = {}
    for number, part in enumerate(parts):
        surname = number > 0 or not (first or (len(parts) == 1 and not is_surname(part)))
        endings = frozenset(
            ending
            for ending in ("n", "en")
            if is_known(word := part.lower() + ending, False)
            and (not surname or (word.endswith("en") and is_verb(word)))
        )
        before = found.get(_fold(part), (endings, False))
        found[_fold(part)] = (endings & before[0], surname or before[1])
    return found


def is_name_form(word: str) -> bool:
    """True for a small word with the mark "+" in `removed.txt`: its noun is a rare word and counts as a name."""
    removed = load().removed
    word = unicodedata.normalize("NFC", word)
    return any("+" + word in removed.get(stem, ()) for stem in name_stems(word))


def is_surname(word: str) -> bool:
    """True if a word of the vocabulary is also a surname in Germany, alone or with an ending. No weekdays.

    A spelling that is mainly another word does not count: "will", "Haus", "kochen". `surnames.txt` holds them all."""
    vocabulary = load()
    word = unicodedata.normalize("NFC", word)
    if word in vocabulary.no_surnames:
        return False
    return any(stem in vocabulary.surnames for stem in name_stems(word))


def is_listed(word: str) -> bool:
    """True if a word stands on one of the lists of names, alone or with an ending: surnames, cities, removed words.

    In any spelling, also one that is another word: `is_known` and `is_surname` know those exceptions, this does not."""
    vocabulary = load()
    word = unicodedata.normalize("NFC", word)
    return any(stem in vocabulary.surnames or stem in vocabulary.removed for stem in name_stems(word))
