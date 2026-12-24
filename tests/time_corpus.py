"""Phrases and sentences for the span rule (rows G16 and V3). Not a test module.

Every phrase is kept only if the real `parse_when` reads it (the oracle is the parser, not a word list of the rule).
All names and sentences are synthetic (family Muster).
"""

from collections.abc import Iterator
from datetime import datetime
from functools import cache
from itertools import product

from moss.parse import Unclear, parse_when
from moss.scheduler import TZ

NOW_MORNING = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)  # a Friday
NOW_EVENING = datetime(2027, 1, 15, 21, 0, tzinfo=TZ)
NOWS = (NOW_MORNING, NOW_EVENING)

DAYS = ("heute", "morgen", "übermorgen", "Freitag", "am Samstag", "Montag", "16.01.2027", "am 16.01.", "17.01.")
CLOCKS = ("um 15 Uhr", "15 Uhr", "um 15:30 Uhr", "um 15:30", "15:30", "um 8", "um 7 Uhr", "um 22 Uhr")
RELATIVE = ("in 2 Stunden", "in einer Stunde", "in 3 Tagen", "in 30 Minuten", "in 1 Minute")
SEPARATORS = (", ", " - ", ": ", "; ", " – ")  # beside the plain space
PUNCTUATION = ("", ".", "!", "?", ",", ")")
POSITIONS = ("start", "middle", "end", "question")
# phrases with the time-of-day words, `halb` and month names (part 1f-a); kept only when the parser reads them
PART_PHRASES = (
    "morgen früh",
    "heute Abend",
    "morgen früh um 7 Uhr",
    "morgen Abend um 8",
    "heute um 8 abends",
    "abends um 8 Uhr",
    "um halb acht",
    "halb 8",
    "morgen halb acht abends",
    "morgen nachmittags um 3 Uhr",
    "20. Januar um 9 Uhr",
    "am 20. Jan. um 9",
)

SINGLE_FILLERS = ("früh", "abends", "Abend", "morgens", "vormittags", "Nachmittag", "nachts")
MULTI_FILLERS = ("gegen Abend", "am späten Nachmittag")
FILL_DAYS = ("heute", "morgen", "übermorgen", "Freitag", "am Samstag")
FILL_CLOCKS = ("um 7 Uhr", "um 15 Uhr", "um 8", "um 6 Uhr")


@cache  # the same part of a phrase comes back in every sentence around it
def reads(text: str, now: datetime) -> datetime | None:
    got = parse_when(text, now)
    return None if isinstance(got, Unclear) else got


def full_phrases(now: datetime) -> list[str]:
    """Every day x clock phrase (both orders), every clock alone, every relative phrase, in three spellings,
    that the real parser reads at `now`."""
    base = [f"{d} {c}" for d, c in product(DAYS, CLOCKS)] + [f"{c} {d}" for d, c in product(DAYS, CLOCKS)]
    base += list(CLOCKS) + list(RELATIVE) + list(PART_PHRASES)
    out: list[str] = []
    for phrase in base:
        for spelled in (phrase, phrase.lower(), phrase.upper()):
            if reads(spelled, now) is not None and spelled not in out:
                out.append(spelled)
    return out


def spaced_variants(phrase: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """(phrase with separators, its words): every gap alone with every separator, and all gaps with each separator."""
    words = tuple(phrase.split(" "))
    gaps = len(words) - 1
    yield " ".join(words), words
    if gaps == 0:
        return
    for sep in SEPARATORS:
        for gap in range(gaps):
            parts = [words[0]]
            for k in range(1, len(words)):
                parts.append(sep if k - 1 == gap else " ")
                parts.append(words[k])
            yield "".join(parts), words
        parts = [words[0]]
        for k in range(1, len(words)):
            parts += [sep, words[k]]
        yield "".join(parts), words


def sentence(position: str, phrase_text: str, punct: str) -> tuple[str, int]:
    """The sentence and the start index of the phrase in it."""
    templates = {
        "start": ("", f"{punct} erinnere mich an die Sitzung"),
        "middle": ("Erinnere mich ", f"{punct} an den Zahnarzt"),
        "end": ("Erinnere mich an den Zahnarzt ", punct),
        "question": ("Kannst du mich ", f"{punct} an den Zahnarzt erinnern?"),
    }
    head, tail = templates[position]
    return head + phrase_text + tail, len(head)


def word_spans(phrase_text: str, words: tuple[str, ...]) -> list[tuple[int, int]]:
    """Start and end index of each word of the phrase inside `phrase_text`."""
    spans = []
    at = 0
    for w in words:
        i = phrase_text.index(w, at)
        spans.append((i, i + len(w)))
        at = i + len(w)
    return spans


def fill_cases() -> Iterator[tuple[str, int, int]]:
    """(sentence, i, j) for the time part with 0 to 2 filler words between the day word and the time, both orders."""
    fills: list[str] = [""]
    fills += list(SINGLE_FILLERS) + list(MULTI_FILLERS)
    fills += [f"{a} {b}" for a, b in product(SINGLE_FILLERS, SINGLE_FILLERS)]
    for day, clock, fill in product(FILL_DAYS, FILL_CLOCKS, fills):
        middle = f" {fill}" if fill else ""
        s = f"Erinnere mich {day}{middle} {clock} an den Zahnarzt"
        i = s.index(clock)
        yield s, i, i + len(clock)
        t = f"Erinnere mich {clock}{middle} {day} an den Zahnarzt"
        k = t.index(clock)
        yield t, k, k + len(clock)


# A combination the rule does not catch: the day word stands more than `TIME_NEAR` words away, and no word between
# is a time word (`Nachmittag` is one since part 1f-a, so the gap of part 1d-2 with it is closed).
KNOWN_GAP = ("Erinnere mich um 7 Uhr gegen kurz vor Ende am Samstag an den Zahnarzt", "um 7 Uhr")
