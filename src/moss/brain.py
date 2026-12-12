"""Building blocks of the language-model path (part 1d-2, task 2).

The model only reads: it names a label and two pieces of the message. Everything here is pure and checks the model
against the message itself: `ground` finds a candidate piece in the message, `span_short` says whether a time piece
is too short to stand alone, `special_token` keeps control marks away from the model, `Health` and `route` are the
circuit breaker. Nothing in this module writes, logs, sleeps or opens a connection.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from typing import Final, Literal, get_args

from moss.llm import Failure, Reading, Reason
from moss.parse import DAY_WORDS
from moss.visible import is_mark, is_visible

MODEL: Final = "qwen3.8:27b"
LABELS: Final[Mapping[str, str]] = {
    "erinnerung": "The sender wants to be reminded of something, usually at a time.",
    "hilfe": "The sender asks how this assistant works or what it can do.",
    "pause": "The sender wants to receive no reminders for a while.",
    "frage": "The sender asks a question that does not create a reminder.",
    "unklar": "Anything else: small talk, or the message cannot be read.",
}
TOTAL_BUDGET: Final = 30.0  # one call per message; pinned equal to `llm.CALL_TIMEOUT` (test B1)
BREAKER_FAILS: Final = 2
BREAKER_OPEN_SECONDS: Final = 60
TIME_NEAR: Final = 4
SPECIAL_MARKERS: Final = (
    "<|",
    "<think>",
    "</think>",
    "<tool_call>",
    "</tool_call>",
    "<tool_response>",
    "</tool_response>",
)

Span = tuple[int, int]
Route = Literal["llm", "code"]

_SPACES: Final = re.compile(r"\s+")
_ASCII_DIGITS: Final = frozenset("0123456789")
_COUNTED: Final = ("skipped", "special", "fallback")


def _fold(text: str) -> str:
    """The one normal form: NFKC, `casefold`, every run of white space as one space."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text).casefold())


class _View:
    """The normal form of one message and, for every character of it, the piece of the message it came from.

    The message is cut into pieces at the places where cutting changes nothing (the normal forms of the two halves
    joined are the normal form of the whole). A piece that is cut in the middle by a candidate (a letter from its
    combining mark, one letter of a ligature or of `ß`) is not a match. Built once per message.
    """

    __slots__ = ("_ends", "_first", "_last", "_starts", "message", "norm")

    def __init__(self, message: str) -> None:
        self.message = message
        pieces: list[tuple[int, int, str]] = []
        cur_start = cur_end = 0
        cur_fold = ""
        started = False
        for start, end in _atoms(message):
            text = message[start:end]
            if not started:
                cur_start, cur_end, cur_fold, started = start, end, _fold(text), True
                continue
            piece_fold = _fold(text)
            if text.isascii() and message[cur_start:cur_end].isascii():
                cut = True  # plain ASCII neither joins nor changes its neighbour
            else:
                cut = cur_fold + piece_fold == _fold(message[cur_start:end])
            if cut:
                pieces.append((cur_start, cur_end, cur_fold))
                cur_start, cur_end, cur_fold = start, end, piece_fold
            else:
                cur_end, cur_fold = end, _fold(message[cur_start:end])
        if started:
            pieces.append((cur_start, cur_end, cur_fold))
        starts: list[int] = []
        ends: list[int] = []
        first: list[bool] = []
        last: list[bool] = []
        for start, end, text in pieces:
            size = len(text)
            starts.extend([start] * size)
            ends.extend([end] * size)
            first.extend([True] + [False] * (size - 1) if size else [])
            last.extend([False] * (size - 1) + [True] if size else [])
        self.norm = "".join(text for _, _, text in pieces)
        self._starts, self._ends, self._first, self._last = starts, ends, first, last

    def find(self, candidate: str) -> Span | None:
        """The one place of the message that reads as `candidate`, or None (none, or more than one)."""
        wanted = _fold(candidate).strip()
        if not wanted:
            return None
        found: Span | None = None
        at = self.norm.find(wanted)
        while at != -1:
            end = at + len(wanted) - 1
            if self._first[at] and self._last[end]:
                if found is not None:
                    return None
                found = (self._starts[at], self._ends[end])
            at = self.norm.find(wanted, at + 1)
        return found


def _atoms(message: str) -> list[tuple[int, int]]:
    """Single characters; a run of white space is one atom (it folds to one space whatever its length)."""
    atoms: list[tuple[int, int]] = []
    i, n = 0, len(message)
    while i < n:
        j = i + 1
        if message[i].isspace():
            while j < n and message[j].isspace():
                j += 1
        atoms.append((i, j))
        i = j
    return atoms


def ground(view: _View, candidate: str) -> Span | None:
    """The span `(i, j)` of the message that reads as `candidate`; None unless there is exactly one such place.

    Overlapping places count. The span is a piece of the message (its own spelling), without white space at the
    ends. A candidate never splits a letter from the combining mark that makes one character with it.
    """
    return view.find(candidate)


def ground_pair(view: _View, when: str, text: str) -> tuple[Span, Span] | None:
    """Both pieces, or None when one is not grounded or the two share a character (adjacent is fine)."""
    when_span = ground(view, when)
    text_span = ground(view, text)
    if when_span is None or text_span is None:
        return None
    if when_span[0] < text_span[1] and text_span[0] < when_span[1]:
        return None
    return when_span, text_span


def special_token(view: _View) -> bool:
    """True if the message carries a control mark of the model or a character nobody can see (never sent on)."""
    message = view.message
    folded = message.casefold()
    for marker in SPECIAL_MARKERS:
        if marker in folded or marker in view.norm:
            return True
    return any(not (c.isspace() or is_visible(c)) for c in message)


def _is_word_char(c: str) -> bool:
    return c.isalnum() or is_mark(c)


def _words(message: str) -> list[tuple[int, int]]:
    """Runs of letters, digits and combining marks; every other character separates (no list of separators)."""
    words: list[tuple[int, int]] = []
    start = -1
    for k, c in enumerate(message):
        if _is_word_char(c):
            if start < 0:
                start = k
        elif start >= 0:
            words.append((start, k))
            start = -1
    if start >= 0:
        words.append((start, len(message)))
    return words


def _is_day_word(word: str) -> bool:
    folded = unicodedata.normalize("NFKC", word).casefold()
    return folded in DAY_WORDS or not _ASCII_DIGITS.isdisjoint(folded)


def span_short(message: str, i: int, j: int) -> bool:
    """True if the time span `message[i:j]` is too short: a day word, a weekday or a number stands next to it.

    Within `TIME_NEAR` words on each side (no wrap at the ends of the message). Words that touch the span belong to
    it, whole, and never count as neighbours.
    """
    words = _words(message)
    inside = [k for k, (start, end) in enumerate(words) if start < j and end > i]
    if inside:
        left_end, right_start = inside[0], inside[-1] + 1
    else:
        left_end = sum(1 for _, end in words if end <= i)
        right_start = left_end
    near = words[max(0, left_end - TIME_NEAR) : left_end] + words[right_start : right_start + TIME_NEAR]
    return any(_is_day_word(message[start:end]) for start, end in near)


class Health:
    """Counts what the model path did and keeps the circuit breaker's state. `clock` is a monotonic clock."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self.fails = 0
        self.last_fail = 0.0
        self.counts: dict[str, int] = dict.fromkeys(("ok", *get_args(Reason), *_COUNTED), 0)

    def record(self, outcome: Reading | Failure) -> Literal["open", "closed"] | None:
        """Count one answer of the model path. Returns the change of the breaker: "open", "closed" or None."""
        was_open = self.fails >= BREAKER_FAILS
        if isinstance(outcome, Reading):
            self.counts["ok"] += 1
        else:
            self.counts[outcome.reason] += 1
        if isinstance(outcome, Failure) and outcome.reason not in ("json", "schema"):
            self.fails += 1
            self.last_fail = self._clock()
            return "open" if self.fails >= BREAKER_FAILS else None
        self.fails = 0
        return "closed" if was_open else None

    def note(self, key: str) -> bool:
        """Count a case that never reached the model. True the first time for this key. Never moves the breaker."""
        if key not in _COUNTED:
            raise ValueError("unknown counter")
        first = self.counts[key] == 0
        self.counts[key] += 1
        return first

    def summary(self) -> str:
        """One fixed line with counters only."""
        return "moss: llm " + " ".join(f"{key}={value}" for key, value in self.counts.items())


def route(health: Health, now_mono: float) -> Route:
    """ "code" while the breaker is open (two answers lost in a row, the last one less than a minute ago)."""
    if health.fails >= BREAKER_FAILS and now_mono < health.last_fail + BREAKER_OPEN_SECONDS:
        return "code"
    return "llm"
