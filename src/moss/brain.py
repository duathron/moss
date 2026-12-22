"""The language-model path (part 1d-2, tasks 2 and 3).

The model only reads: it names a label and two pieces of the message. Everything here checks the model against the
message itself: `ground` finds a candidate piece in the message, `span_short` says whether a time piece is too short
to stand alone, `special_token` keeps control marks away from the model, `Health` and `route` are the circuit
breaker. `understand` is the one entry point of the sentence path: it asks the model once, lets the code parser
witness, and `combine` decides. Nothing in this module writes, logs, sleeps or opens a connection to a store.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, Protocol, get_args

from moss.parse import DAY_WORDS, Missing, Proposal, Unclear, parse, parse_when, proposal_of
from moss.visible import is_help, is_mark, is_visible

MODEL: Final = "qwen3.8:27b"
LABELS: Final[Mapping[str, str]] = {
    "erinnerung": "The sender wants to be reminded of something, usually at a time.",
    "hilfe": "The sender asks how this assistant works or what it can do.",
    "pause": "The sender wants to receive no reminders for a while.",
    "frage": "The sender asks a question that does not create a reminder.",
    "unklar": "Anything else: small talk, or the message cannot be read.",
}
MAX_INPUT_CHARS: Final = 4096  # a longer message never reaches a model
TOTAL_BUDGET: Final = 30.0  # one call per message; pinned equal to `llm.CALL_TIMEOUT` (test B1)
MAX_MODEL_TEXT: Final = 275  # the model's text limit; pinned equal to `llm.MAX_TEXT` (test G15)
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

Reason = Literal["net", "timeout", "http", "chunked", "size", "json", "schema", "internal"]
REASONS: Final = get_args(Reason)


@dataclass(frozen=True)
class Failure:
    """A failed call, as a value (never raised). Carries a reason and no text."""

    reason: Reason

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown failure reason")


@dataclass(frozen=True)
class Reading:
    """What the model read from one message. Values are exactly as delivered (no normalisation)."""

    intent: str
    when: str
    text: str


class Llm(Protocol):
    def read(self, text: str, deadline: float) -> Reading | Failure: ...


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
        started = False  # the `cur_*` names are set by the first atom, before anything reads them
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
    ends. A candidate never splits a letter from the combining mark that makes one character with it. A span that
    starts right after, or ends right before, a letter or a digit of the message cuts a word and is not grounded.
    """
    span = view.find(candidate)
    if span is None:
        return None
    message = view.message
    if span[0] > 0 and message[span[0] - 1].isalnum():
        return None
    if span[1] < len(message) and message[span[1]].isalnum():
        return None
    return span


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
    """True if the message carries a control mark of the model or a character nobody can see (never sent on).

    Of all white space only the plain space U+0020 passes: a line break or an exotic space is not a character the
    sender sees as a mark, but it can carry role text, so such a message is read by the code alone.
    """
    message = view.message
    folded = message.casefold()
    for marker in SPECIAL_MARKERS:
        if marker in folded or marker in view.norm:
            return True
    return any(c != " " and (c.isspace() or not is_visible(c)) for c in message)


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
    # the grammar reads a dotless or dotted capital I as an i (re.IGNORECASE): so must the neighbour check
    folded = unicodedata.normalize("NFKC", word).casefold().replace("ı", "i").replace("i̇", "i")
    return folded in DAY_WORDS or not _ASCII_DIGITS.isdisjoint(folded)


def span_short(message: str, i: int, j: int) -> bool:
    """True if the time span `message[i:j]` is too short: a day word, a weekday or a number stands next to it.

    Within `TIME_NEAR` words on each side (no wrap at the ends of the message). Words that touch the span belong to
    it, whole, and never count as neighbours (`ground` refuses a span that cuts a word, so no word is half inside).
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


# ---- what the sentence path returns -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Offer:
    proposal: Proposal


@dataclass(frozen=True)
class Ask:
    missing: Missing


@dataclass(frozen=True)
class Help:
    pass


@dataclass(frozen=True)
class PauseHint:
    pass


@dataclass(frozen=True)
class NoReminder:
    pass


Outcome = Offer | Ask | Help | PauseHint | NoReminder


@dataclass(frozen=True)
class Understanding:
    """The outcome and the time it was worked out against."""

    outcome: Outcome
    now: datetime


# ---- what the model side says ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LlmFailed:
    """No answer from the model (a failure, a timeout, the breaker)."""


@dataclass(frozen=True)
class LlmLabel:
    """The model named a label other than `erinnerung`."""

    label: str


@dataclass(frozen=True)
class LlmProposal:
    """A reminder proposal built from two grounded pieces of the message."""

    proposal: Proposal


@dataclass(frozen=True)
class Ungrounded:
    """`erinnerung`, but no valid proposal (a piece not in the message, unreadable, unseen, too short, too long)."""


LlmResult = LlmFailed | LlmLabel | LlmProposal | Ungrounded


def by_code(text: str, now: datetime) -> Outcome:
    """What the code parser makes of the message (the only caller of `parse`)."""
    parsed = parse(text, now)
    if isinstance(parsed, Proposal):
        return Offer(parsed)
    if isinstance(parsed, Unclear):
        return Ask(parsed.missing)
    return NoReminder()


def from_reading(result: Reading | Failure, view: _View, now: datetime) -> LlmResult:
    """The model's answer as a result the code can weigh (the only caller of `parse_when`).

    The pieces shown and saved are pieces of the message (never the model's string); the time is worked out by the
    code from the grounded piece.
    """
    if isinstance(result, Failure):
        return LlmFailed()
    if result.intent != "erinnerung":
        return LlmLabel(result.intent)
    if len(result.text) > MAX_MODEL_TEXT:
        return Ungrounded()
    pair = ground_pair(view, result.when, result.text)
    if pair is None:
        return Ungrounded()
    (when_start, when_end), (text_start, text_end) = pair
    message = view.message
    if span_short(message, when_start, when_end):
        return Ungrounded()
    at = parse_when(message[when_start:when_end], now, default_clock=False)
    if isinstance(at, Unclear):
        return Ungrounded()
    proposal = proposal_of(at, message[text_start:text_end])
    if isinstance(proposal, Unclear):
        return Ungrounded()
    return LlmProposal(proposal)


def read_result(text: str, result: Reading | Failure, now: datetime) -> LlmResult:
    """`from_reading` for a caller that holds the message, not its view (the eval of part 1e names each line's path)."""
    return from_reading(result, _View(text), now)


def pieces_grounded(text: str, when: str, piece: str) -> bool:
    """True if the non-empty fields of a reply are grounded in the message the way `from_reading` grounds them.

    Both fields set: `ground_pair` (each is one place of the message, and the two share no character). One field
    set: `ground`. The time piece must not be `span_short` either. An empty field is not checked (its caller decides
    whether the reply may leave it empty). For a caller that holds the message and the fields (the eval of part 1e
    names which replies fit the contract of the model).
    """
    view = _View(text)
    if when and piece:
        pair = ground_pair(view, when, piece)
        return pair is not None and not span_short(text, *pair[0])
    if when:
        span = ground(view, when)
        return span is not None and not span_short(text, *span)
    return not piece or ground(view, piece) is not None


def llm_class(code: Outcome, result: LlmResult) -> str:
    """The column of the matrix: F failure, N other label, G ungrounded, and for a proposal P (same time and text as
    the code offer, or no code offer to compare), T (other time) or X (same time, other text)."""
    if isinstance(result, LlmFailed):
        return "F"
    if isinstance(result, LlmLabel):
        return "N"
    if isinstance(result, Ungrounded):
        return "G"
    if isinstance(code, Offer):
        if result.proposal.at != code.proposal.at:
            return "T"
        if _fold(result.proposal.text).strip() != _fold(code.proposal.text).strip():
            return "X"
    return "P"


def combine(code: Outcome, result: LlmResult) -> Outcome:
    """Weigh the code's result against the model's (rules R1 to R3 of the plan)."""
    if isinstance(result, LlmLabel):
        if not isinstance(code, NoReminder):
            return code
        if result.label == "hilfe":
            return Help()
        if result.label == "pause":
            return PauseHint()
        return NoReminder()
    if isinstance(result, LlmProposal):
        if isinstance(code, Ask) and code.missing == "text":
            return code
        if isinstance(code, Offer):
            return Ask("time") if llm_class(code, result) == "T" else code
        return Offer(result.proposal)
    return code


@dataclass(frozen=True)
class Engine:
    """What the model path needs: the model, its health, both clocks and the two callbacks."""

    llm: Llm
    health: Health
    wall: Callable[[], datetime]
    mono: Callable[[], float]
    on_breaker: Callable[[str, int], None]
    on_first: Callable[[str], None]

    def __post_init__(self) -> None:
        if not isinstance(self.health, Health):
            raise TypeError("health must be a Health")


def _notify(callback: Callable[..., None], *args: Any) -> bool:
    """Run a callback; False if it raised (a callback must never break the answer)."""
    try:
        callback(*args)
    except Exception:
        return False
    return True


def _wall_or(engine: Engine, now: datetime) -> datetime:
    """The wall clock of the engine, or `now` (the time `understand` got) if reading the clock fails."""
    try:
        return engine.wall()
    except Exception:
        return now


def understand(text: str, now: datetime, engine: Engine | None) -> Understanding:
    """The one entry point of the sentence path: one model call at most, the code as witness and as fallback."""
    if is_help(text):
        return Understanding(Help(), now)
    if engine is None:
        return Understanding(by_code(text, now), now)
    if route(engine.health, engine.mono()) == "code":
        engine.health.note("skipped")
        return Understanding(by_code(text, now), now)
    try:
        view = _View(text)
        if special_token(view):
            if engine.health.note("special"):
                _notify(engine.on_first, "special")
            return Understanding(by_code(text, now), now)
        reading = engine.llm.read(text, engine.mono() + TOTAL_BUDGET)
        event = engine.health.record(reading)
        if event is not None and not _notify(engine.on_breaker, event, engine.health.fails):
            fresh = engine.wall()
            return Understanding(by_code(text, fresh), fresh)
        fresh = engine.wall()
        code = by_code(text, fresh)
        return Understanding(combine(code, from_reading(reading, view, fresh)), fresh)
    except Exception:
        first = engine.health.note("fallback")
        fresh = _wall_or(engine, now)
        if first:
            _notify(engine.on_first, "fallback")
        return Understanding(by_code(text, fresh), fresh)
