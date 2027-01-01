"""Understanding one message (part V4b): the code first, then Claude, and the code checks what Claude says.

`understand` is the one entry point. `by_code` reads the message; `route` says whether that is enough. If not, the
message goes through the filter (`privacy`) and the door (`claude`), and only that way. Claude names an intent and
copies two pieces out of the filtered text. `read_answer` checks the form of the answer, `ground` finds the pieces in
what was sent, and from the place found `privacy.as_typed` gives the parent's own words. The code works out the time
from those; no word of Claude is ever shown, saved or handed on.

`assign` is the second look at a message that named nothing the code could find (part W8-5): Claude gets it once more,
beside the filtered list of what is open for this parent, and says which entry is meant. The caller asks the parent.

With a small model on the device (`Here`) a message that the filter lets out is held back too if that model says
that it has to stay here. And a message without a reading of Claude is read by it, from the same instruction and with
the same checks, but more easily in doubt about the time.

Nothing in this module writes to a store, logs or sleeps. `Health` says fixed words and numbers to the line it is given.
"""

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import partial
from typing import Final, Literal, Protocol

from moss.claude import REASONS as DOOR_REASONS
from moss.claude import Door, Failed, ask, request_bytes
from moss.parse import (
    MAX_WHEN,
    TZ,
    Missing,
    Proposal,
    Unclear,
    holds_time,
    is_ordinal,
    is_time_word,
    names_day,
    names_time,
    parse,
    parse_when,
    proposal_of,
    shifts_time,
    short_days,
)
from moss.privacy import REASONS as FILTER_REASONS
from moss.privacy import Filtered, Hidden, Name, NotSent, Piece, as_typed, mended, outgoing
from moss.visible import is_help, is_mark, is_visible
from moss.words import is_known, name_stems

RUN: Final = "verstehen"
MAX_INPUT_CHARS: Final = 4096  # a longer message is not sent
MAX_PIECE: Final = 275  # characters of the text Claude names
BREAKER_FAILS: Final = 2
BREAKER_OPEN_SECONDS: Final = 60
TIME_NEAR: Final = 4

# What Claude may want (the schema of the run says the same, a test compares them), and which pieces belong to it.
NO_PIECES: Final = ("hilfe", "pause", "frage", "unklar", "vorhaben", "vorbereiten", "wissen eintragen")
ONLY_TEXT: Final = ("erledigt", "streichen", "übergeben", "wissen zeigen", "vergessen")
TIME_AND_TEXT: Final = ("erinnerung", "verschieben")
INTENTS: Final = (*NO_PIECES, *ONLY_TEXT, *TIME_AND_TEXT)

# Why the outcome is what it is: exactly one per message. "code": the code was enough, nobody was asked.
REASONS: Final = (
    *("code", "asked"),
    "off",  # no access to Claude, or no valid release for understanding
    "long",  # above `MAX_INPUT_CHARS`
    "pause",  # after `BREAKER_FAILS` lost answers
    "family",  # the family list is damaged: nothing is sent until its rows are right
    "own",  # an exception in this path
    "stays",  # the small model on the device has said that it has to stay here
    *FILTER_REASONS,
    *DOOR_REASONS,
)
LOST: Final = ("net", "timeout", "http", "size", "internal")  # no answer came: these alone lead to the pause
_ANSWERED: Final = ("asked", "refusal", "answer", "schema", "length")  # one came, usable or not
_FAULTS: Final = ("family", "own", "error")  # something is broken here: said once on the line, when it first happens

# The placeholders of what is on the family's list. Any other one may hide a time ("morgn" is UNBEKANNT_1).
NAME_KINDS: Final = frozenset(
    ("KIND", "ELTERNTEIL", "VERWANDTE", "PERSON", "FAMILIE", "TIER", "ORT", "KITA", "SCHULE", "EINRICHTUNG")
)
_PLACEHOLDER: Final = re.compile(r"([A-Z]+)_[0-9]+\w*")

Span = tuple[int, int]
Route = Literal["code", "claude"]
# Names and ordinary words, as they are now. Raises `Damaged` if somebody has to repair the memory.
Family = Callable[[], tuple[Sequence[Name], Sequence[str]]]

_SPACES: Final = re.compile(r"\s+")


# Two invented messages for `request_hash`: a name, a time, a birthday and an unknown word go through the filter.
PROBES: Final = (
    "Kannst du mich morgen um 15 Uhr an Mikas Laterne erinnern?",
    "Mika hat am 3.4. Geburtstag, Laura kommt auch",
)
PROBE_NAMES: Final = (Name("Person", "Mika Muster", (), "Kind", date(2019, 4, 3)),)
PROBE_DAY: Final = date(2027, 1, 15)  # never the day of the clock: the hash would change every night


class Damaged(Exception):
    """The names of the family cannot be read until somebody repairs the memory."""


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
    starts right after, or ends right before, a letter, a digit or a `_` of the message cuts a word or a placeholder
    (`KIND` of `KIND_1`) and is not grounded.
    """
    span = view.find(candidate)
    if span is None:
        return None
    message = view.message
    if span[0] > 0 and _joins(message[span[0] - 1]):
        return None
    if span[1] < len(message) and _joins(message[span[1]]):
        return None
    return span


def _joins(c: str) -> bool:
    return c.isalnum() or c == "_"


def ground_pair(view: _View, when: str | None, text: str | None) -> tuple[Span | None, Span | None]:
    """The place of each piece, None for one that has none. Two that share a character: neither (adjacent is fine)."""
    when_span = ground(view, when) if when else None
    text_span = ground(view, text) if text else None
    if when_span and text_span and when_span[0] < text_span[1] and text_span[0] < when_span[1]:
        return None, None
    return when_span, text_span


def _is_word_char(c: str) -> bool:
    return c.isalnum() or is_mark(c)


def _words(message: str) -> list[tuple[int, int]]:
    """Runs of letters, digits and combining marks; every other character separates (no list of separators),
    but for the `_` of a placeholder, which is one word."""
    words: list[tuple[int, int]] = []
    start = -1
    for k, c in enumerate(message):
        if _is_word_char(c) or (c == "_" and start >= 0 and _in_placeholder(message, start, k)):
            if start < 0:
                start = k
        elif start >= 0:
            words.append((start, k))
            start = -1
    if start >= 0:
        words.append((start, len(message)))
    return words


def _in_placeholder(message: str, start: int, k: int) -> bool:
    found = _PLACEHOLDER.match(message, start)
    return found is not None and found.end(1) == k


Typed = Callable[[int, int], str | None]  # the parent's words behind a place of the filtered text


def span_short(message: str, i: int, j: int, typed: Typed = lambda i, j: None, text: Span | None = None) -> bool:
    """True if the time span `message[i:j]` is too short: a word of time or a number stands next to it.

    Within `TIME_NEAR` words on each side (no wrap at the ends of the message). Words that touch the span belong to
    it, whole, and never count as neighbours (`ground` refuses a span that cuts a word, so no word is half inside).

    A placeholder is one word. It may hide a time, so it counts, unless it stands for a name of the family; and then
    too if the name is a time word itself ("Mai", "Sonntag"). `typed` gives the parent's words behind a place.

    Outside the `text` of the reminder every word with a time in it counts ("Freitagabend", "nächste", "Ferien"), and so
    does a noun right before the span that nobody has accounted for ("zur Kirmes um 9 Uhr"). Inside the text only whole
    words of time do: "das Abendessen" is a thing. A wrong alarm costs one question. Without a text there is no offer,
    so nothing more is asked of the words around.
    """
    words = _words(message)
    inside = [k for k, (start, end) in enumerate(words) if start < j and end > i]
    if inside:
        left_end, right_start = inside[0], inside[-1] + 1
    else:
        left_end = sum(1 for _, end in words if end <= i)
        right_start = left_end
    near = words[max(0, left_end - TIME_NEAR) : left_end] + words[right_start : right_start + TIME_NEAR]
    if any(_may_be_time(message, word, typed, text) for word in near):
        return True
    if text is None or left_end == 0 or _within(words[left_end - 1], text):
        return False
    start, end = words[left_end - 1]
    return shifts_time(message[start:end]) or _is_loose_noun(message, start, end)


def day_elsewhere(message: str, i: int, j: int, typed: Typed, text: Span | None) -> bool:
    """For a bare clock time: does a word of time stand anywhere else in the message, however far away?

    A number alone does not count here ("wir sind 4 Personen"), nor does an unknown word in the text of the reminder.
    A day in digits or as an abbreviation counts everywhere: "am 20.", "Sa".
    """
    if any(start >= j or end <= i for start, end in short_days(message)):
        return True
    for start, end in _words(message):
        if (start < j and end > i) or message[start:end].isdigit():
            continue
        if _within((start, end), text) and _PLACEHOLDER.fullmatch(message[start:end]):
            if _holds_time_word(typed(start, end) or ""):
                return True
        elif _may_be_time(message, (start, end), typed, text):
            return True
    return False


def _within(word: Span, text: Span | None) -> bool:
    return text is not None and word[0] < text[1] and word[1] > text[0]


def _is_loose_noun(message: str, start: int, end: int) -> bool:
    """A word with a capital that does not begin a sentence, is no name of the family and not the request itself."""
    word, before = message[start:end], message[:start].rstrip()
    if not word.istitle() or _PLACEHOLDER.fullmatch(word) or word.startswith("Erinner"):
        return False
    return bool(before) and before[-1] not in ".!?:"


def _may_be_time(message: str, word: Span, typed: Typed, text: Span | None) -> bool:
    start, end = word
    piece = message[start:end]
    placeholder = _PLACEHOLDER.fullmatch(piece)
    if placeholder is None:
        if is_time_word(piece) or names_time(piece):
            return True
        if text is None:
            return False
        if _within(word, text):
            return is_ordinal(piece) and message[:start].casefold().split()[-1:] in (["am"], ["zum"])
        return holds_time(piece)
    own = typed(start, end)
    if placeholder[1] not in NAME_KINDS or own is None:
        return True
    return _holds_time_word(own)


def _holds_time_word(own: str) -> bool:
    return any(is_time_word(own[a:b]) or names_time(own[a:b]) for a, b in _words(own))


_NO_DAY: Final = re.compile(
    r"\w*(?:geburts|ehren)tag\w*", re.IGNORECASE
)  # the day it is on is hidden, and it does not say it
_SEASON: Final = re.compile(r"(?:frühling|sommer|herbst|winter)s?(?:anfang|beginn|ende)", re.IGNORECASE)


def _tells_a_day(own: str) -> bool:
    """May this text tell the day it is about? More than `_holds_time_word`: "am vierzehnten", "für Sa", "am Vortag"."""
    text = _NO_DAY.sub(" ", own)
    words = [text[a:b] for a, b in _words(text)]
    return any(is_time_word(w) or holds_time(w) or _SEASON.search(w) for w in words) or bool(short_days(text))


# ---- what the sentence path returns -----------------------------------------------------------------------------
# The parent's words are in no `repr`.


@dataclass(frozen=True)
class Offer:
    proposal: Proposal = field(repr=False)


@dataclass(frozen=True)
class Ask:
    """A question for the missing piece. `text`: what the parent wants to be reminded of, if that was understood."""

    missing: Missing
    text: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Help:
    pass


@dataclass(frozen=True)
class PauseHint:
    pass


@dataclass(frozen=True)
class Wish:
    """Another intent, for the files that own it: one of `INTENTS` and the parent's words for its pieces, or None.

    Nothing is worked out from `when` here. No wish changes anything by itself.
    """

    intent: str
    when: str | None = field(repr=False)
    text: str | None = field(repr=False)


@dataclass(frozen=True)
class NoReminder:
    pass


class Here(Protocol):
    """The small model on this device. It never raises; without an answer it has read nothing."""

    def stays(self, text: str) -> bool: ...

    def which_stay(self, texts: Iterable[str]) -> frozenset[str]: ...

    def tells(self, text: str) -> bool: ...

    def may_go(self, *texts: str) -> bool: ...

    def read(self, text: str, today: str) -> str | None: ...


Outcome = Offer | Ask | Help | PauseHint | Wish | NoReminder


@dataclass(frozen=True)
class Understanding:
    """The outcome, the time it was worked out against, and the one reason (of `REASONS`).

    `unknown`: the words the filter did not know, as typed, each once; None if the message did not get past the filter.
    `intent`: what Claude has said, one of `INTENTS`: the outcome is the same for "frage" and for "unklar". `began`:
    when the request went out, by the clock of `Health`. `is_here`: the outcome was read on the device; `reason` still
    says why Claude has not read it, and `intent` stays empty, so nothing goes to Claude because of it.
    """

    outcome: Outcome
    now: datetime
    reason: str
    unknown: tuple[str, ...] | None = field(default=None, repr=False)
    intent: str | None = field(default=None, compare=False)
    began: float = field(default=0.0, compare=False)
    is_here: bool = False

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown reason")


# ---- the code ----------------------------------------------------------------------------------------------------


def by_code(text: str, now: datetime) -> Outcome:
    """What the code makes of the message (the only caller of `parse`)."""
    if is_help(text):
        return Help()
    parsed = parse(text, now)
    if isinstance(parsed, Proposal):
        return Offer(parsed)
    if isinstance(parsed, Unclear):
        return Ask(parsed.missing)
    return NoReminder()


_ME: Final = re.compile(r"\bmich\b")


def with_time(when: str, message: str, thing: str | None, now: datetime) -> str | None:
    """The message that had no time, with this one in it, if `when` is nothing but a time and the code reads the
    sentence then. `thing`: what it wants to be reminded of, if that was understood."""
    when = when.strip(" .!,")
    if len(when) > MAX_WHEN or isinstance(parse_when(when, now), Unclear):
        return None
    # right behind "mich": further back `parse` does not read it
    tries = [_ME.sub(lambda me: f"{me[0]} {when}", message, count=1)]
    if thing is not None:
        tries.append(f"Erinnere mich {when} an {thing}")
    return next((one for one in tries if isinstance(by_code(one, now), Offer)), None)


def route(code: Outcome) -> Route:
    """The one decision whether a message leaves the house: only if the code found nothing, or not the time."""
    return "claude" if code in (NoReminder(), Ask("time")) else "code"


# ---- Claude ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Reading:
    """What Claude read from one message, in the words of the filtered text. A piece it did not name is None."""

    intent: str
    when: str | None = field(repr=False)
    text: str | None = field(repr=False)


def read_answer(answer: str) -> Reading | None:
    """The answer in its closed form; None if it has another one: no object, other keys, unknown intent, wrong type.

    A piece that is too long or carries an invisible character counts as not named: the intent stays, and the question
    for the missing piece says more than "not understood". The door has read the JSON strictly before.
    """
    try:
        data = json.loads(answer)
    except ValueError, RecursionError:
        return None
    if not isinstance(data, dict) or set(data) != {"absicht", "zeit", "text"} or data["absicht"] not in INTENTS:
        return None
    when, text = data["zeit"], data["text"]
    if not all(piece is None or isinstance(piece, str) for piece in (when, text)):
        return None
    return Reading(data["absicht"], _clean(when, MAX_WHEN), _clean(text, MAX_PIECE))


def _clean(piece: str | None, limit: int) -> str | None:
    if piece is None or len(piece) > limit or not all(map(is_visible, piece)):
        return None
    return piece


def outcome_of(code: Outcome, reading: Reading, filtered: Filtered, now: datetime) -> Outcome:
    """Weigh Claude's answer."""
    return _outcome(code, reading, filtered.texts[0], partial(as_typed, filtered, 0), now)


def reminder_of(reading: Reading, filtered: Filtered, now: datetime) -> Offer | Ask:
    """An offer, or the question for the piece that is missing, not in the message or of no use."""
    return _reminder(reading, filtered.texts[0], partial(as_typed, filtered, 0), now)


def _outcome(code: Outcome, reading: Reading, message: str, typed: Typed, now: datetime) -> Outcome:
    """If the code already asks for the time, only a reminder may change that. `typed` gives the parent's words behind
    a place of the `message` that was read."""
    if reading.intent == "erinnerung":
        return _reminder(reading, message, typed, now)
    if code == Ask("time") or reading.intent in ("frage", "unklar"):
        return code
    if reading.intent == "hilfe":
        return Help()
    if reading.intent == "pause":
        return PauseHint()
    # `span_short` is not asked for a new time: it would drop a right one, and no step moves on Claude's word
    when, text = ground_pair(
        _View(message),
        reading.when if reading.intent in TIME_AND_TEXT else None,
        reading.text if reading.intent not in NO_PIECES else None,
    )
    return Wish(reading.intent, when and typed(*when), _shaped(text and typed(*text), now))


def _reminder(reading: Reading, message: str, typed: Typed, now: datetime) -> Offer | Ask:
    when_span, text_span = ground_pair(_View(message), reading.when, reading.text)
    text = _shaped(text_span and typed(*text_span), now)
    text = text and _shaped(re.sub(r"\Aan\s+", "", text, flags=re.IGNORECASE), now)  # "an" belongs to "erinnere mich"
    at = _time(message, typed, when_span, text_span, now)
    if at is None:
        return Ask("time", text)
    return Ask("text") if text is None else Offer(Proposal(at, text))


def _own_words(filtered: Filtered, span: Span | None) -> str | None:
    """The parent's own words behind a place of the filtered text."""
    return None if span is None else as_typed(filtered, 0, *span)


def _shaped(text: str | None, now: datetime) -> str | None:
    """The text as a reminder would store it, on one line; None if it could not."""
    proposal = None if text is None else proposal_of(now, " ".join(text.split()))
    return proposal.text if isinstance(proposal, Proposal) else None


def _time(message: str, typed: Typed, span: Span | None, text: Span | None, now: datetime) -> datetime | None:
    """The time in the parent's words, worked out by the code (only `with_time` calls `parse_when` too)."""
    when = None if span is None else typed(*span)
    if span is None or when is None:
        return None
    if span_short(message, *span, typed, text):
        return None
    if not names_day(when) and day_elsewhere(message, *span, typed, text):
        return None
    at = parse_when(when, now, default_clock=False)
    return None if isinstance(at, Unclear) else at


class Health:
    """Counts the reasons and keeps the pause after lost answers. `clock` is a monotonic clock.

    `say` gets a line when the pause begins or ends and when a fault first happens: fixed words and numbers, no
    content. It must never cost the answer, so an error in it is dropped.
    """

    def __init__(self, clock: Callable[[], float], say: Callable[[str], None]) -> None:
        self._clock = clock
        self._say = say
        self.fails = 0
        self.last_fail = 0.0
        self.looks = 0  # lost second looks in a row
        self.last_look = 0.0
        self.look = ""  # how the last second look ended, for a measurement: "asked", "late" or one of `REASONS`
        self.counts: dict[str, int] = dict.fromkeys(REASONS, 0)

    def clock(self) -> float:
        return self._clock()

    def paused(self) -> bool:
        """True after `BREAKER_FAILS` lost answers in a row, until the last one is `BREAKER_OPEN_SECONDS` old."""
        return self.fails >= BREAKER_FAILS and self._clock() < self.last_fail + BREAKER_OPEN_SECONDS

    def heard(self, reason: str) -> None:
        """Move the pause by what came back from the door. A reason that says nothing about the line moves nothing."""
        if reason in LOST:
            self.fails += 1
            self.last_fail = self._clock()
            if self.fails >= BREAKER_FAILS:
                self._tell(f"breaker open fails={self.fails}")
        elif reason in _ANSWERED:
            if self.fails >= BREAKER_FAILS:
                self._tell("breaker closed")
            self.fails = 0

    def looks_paused(self) -> bool:
        """The same for the second look alone: the first one gets its answer each time, so it would never pause."""
        return self.looks >= BREAKER_FAILS and self._clock() < self.last_look + BREAKER_OPEN_SECONDS

    def looked(self, reason: str) -> None:
        """What became of a second look. A lost one says nothing about the first."""
        self.look = reason
        if reason in LOST:
            self.looks += 1
            self.last_look = self._clock()
            if self.looks >= BREAKER_FAILS:
                self._tell(f"second look off fails={self.looks}")
        elif reason in _ANSWERED:
            if self.looks >= BREAKER_FAILS:
                self._tell("second look on")
            self.looks = 0

    def count(self, reason: str) -> None:
        self.counts[reason] += 1
        if reason in _FAULTS and self.counts[reason] == 1:
            self._tell(f"{reason} first")

    def summary(self) -> str:
        """One fixed line with counters only."""
        return "moss: claude " + " ".join(f"{key}={value}" for key, value in self.counts.items())

    def _tell(self, words: str) -> None:
        try:
            self._say(f"moss: claude {words}")
        except Exception:
            return


@dataclass(frozen=True)
class Engine:
    """The access to Claude. `released`: did a measured run allow understanding, with the code as it is now?

    Without the release `understand` stays with the code. The door itself stays open to the other runs. `assigns`: was
    the second look (`assign`) measured too? A release for the first one says nothing about it. `talks`: the same for a
    whole answer (`talk.answer`). `here`: the small model
    on this device. This module does not import it, so that a change of it leaves the release as it is.
    """

    door: Door
    released: bool
    health: Health
    wall: Callable[[], datetime]
    assigns: bool = False
    here: Here | None = None
    talks: bool = False

    def __post_init__(self) -> None:
        if any(
            type(one) is not bool for one in (self.released, self.assigns, self.talks)
        ):  # a `Refused` would count as true
            raise TypeError("released must be a bool")
        if not isinstance(self.health, Health):
            raise TypeError("health must be a Health")


def understand(
    text: str, now: datetime, engine: Engine | None, family: Family, here: Here | None = None
) -> Understanding:
    """The one entry point of the sentence path: one request at most, and the answer of the code if none helps.

    `family` is read only when something is about to be sent, and for every message anew. `here` reads the message
    without an `engine`, which else has its own.
    """
    code = by_code(text, now)
    if route(code) == "code":
        if engine is not None:
            engine.health.count("code")
        return Understanding(code, now, "code")
    if engine is None:
        return _or_here(text, code, Understanding(code, now, "off"), here, family)
    try:
        got = _ask_claude(text, now, code, engine, family)
    except Exception:
        got = Understanding(code, now, "own")
    engine.health.count(got.reason)
    return _or_here(text, code, got, engine.here, family)


def _ask_claude(text: str, now: datetime, code: Outcome, engine: Engine, family: Family) -> Understanding:
    if not engine.released:
        return Understanding(code, now, "off")
    if len(text) > MAX_INPUT_CHARS:
        return Understanding(code, now, "long")
    if engine.health.paused():
        return Understanding(code, now, "pause")
    try:
        names, plain_words = family()
    except Damaged:  # asking again would not help. Any other error of the list is "own": it may pass by itself
        return Understanding(code, now, "family")
    today = now.astimezone(TZ).date()
    filtered = _filter([_message(text)], names, plain_words, today)
    if isinstance(filtered, NotSent):
        return Understanding(code, now, filtered.reason)
    if engine.here is not None and engine.here.stays(text):
        return Understanding(code, engine.wall(), "stays")
    began = engine.health.clock()  # behind the question above: `assign` counts its time from here
    unknown = tuple(word for _, word in filtered.unknown_words)
    result = ask(engine.door, RUN, filtered, today)
    reading = None if isinstance(result, Failed) else read_answer(result.text)
    reason = result.reason if isinstance(result, Failed) else "schema" if reading is None else "asked"
    engine.health.heard(reason)
    fresh = engine.wall()  # the wait may have been long: a time is worked out against the clock after it
    if reading is None:
        return Understanding(code, fresh, reason, unknown)
    return Understanding(
        outcome_of(code, reading, filtered, fresh), fresh, reason, unknown, intent=reading.intent, began=began
    )


# What the small model is not taken for: it says nothing with the first two, and the others need Claude afterwards.
_NOT_HERE: Final = ("frage", "unklar", "vorhaben", "vorbereiten")


def _or_here(text: str, code: Outcome, got: Understanding, here: Here | None, family: Family) -> Understanding:
    """What Claude has said, or if it has read nothing, what the small model makes of the message."""
    if here is None or got.intent is not None or got.reason in ("long", "marker", "empty"):
        return got
    try:
        answer = here.read(text, _day_text(got.now.astimezone(TZ).date()))
        reading = None if answer is None else read_answer(answer)
        if reading is None or reading.intent in _NOT_HERE:
            return got
        outcome = _outcome(code, reading, text, lambda i, j: text[i:j], got.now)
        if isinstance(outcome, Offer) and _is_doubtful(text, reading, family):
            outcome = Ask("time", outcome.proposal.text)
    except Exception:
        return got
    return got if outcome == code else replace(got, outcome=outcome, is_here=True)


def _is_doubtful(message: str, reading: Reading, family: Family) -> bool:
    """May a word that nobody knows belong to the time ("morgn um 9 Uhr")? In front of Claude the filter has put a
    placeholder there, and `_may_be_time` sees it. Here the word itself is looked at: near the time, and without a day
    in it anywhere outside the text of the reminder."""
    span, text = ground_pair(_View(message), reading.when, reading.text)
    if span is None:
        return True
    try:
        named = {stem for name in family()[0] for part in _called(name) for stem in name_stems(part)}
    except Damaged:
        named = set()
    words = _words(message)
    left = sum(end <= span[0] for _, end in words)
    right = len(words) - sum(start >= span[1] for start, _ in words)
    is_dated = names_day(message[slice(*span)])
    for place, (start, end) in enumerate(words):
        is_near = left - TIME_NEAR <= place < left or right <= place < right + TIME_NEAR
        if left <= place < right or not (is_near or not (is_dated or _within((start, end), text))):
            continue
        word, before = message[start:end], message[:start].rstrip()
        if word.isalpha() and not is_known(word, not before or before[-1] in ".!?:"):
            if named.isdisjoint(name_stems(word)):
                return True
    return False


def _called(name: Name) -> list[str]:
    """The single words of a name and its nicknames."""
    return [one[a:b] for one in (name.name, *name.spitznamen) for a, b in _words(one)]


def _message(text: str, hidden: tuple[Hidden, ...] = ()) -> Piece:
    return Piece(text=text, private=False, health=False, creator=0, hidden=hidden)  # nobody has called it private yet


def _filter(
    pieces: Sequence[Piece], names: Sequence[Name], plain_words: Sequence[str], today: date
) -> Filtered | NotSent:
    return outgoing(RUN, pieces, names=names, plain_words=plain_words, asked_by=None, today=today, birthday=None)


# ---- which stored thing is meant (part W8-5) ---------------------------------------------------------------------

MATCH_RUN: Final = "zuordnen"
TOGETHER: Final = 20.0  # seconds for both looks at a message: as long as the first one alone may take
SHORTEST: Final = 3.0  # with less time left no answer comes
MOST_LISTED: Final = 30
MOST_PARTS: Final = 6
LOOK_AGAIN: Final = ("erledigt", "streichen", "übergeben", "verschieben", "unklar")

Kind = Literal["step", "alarm", "stock", "rhythm"]
ListedKind = Kind | Literal["plan", "proposal", "thought", "absence", "appointment"]  # the others: only for a talk
_ANY: Final = frozenset[Kind](("step", "alarm", "stock", "rhythm"))
# What Claude may say of a part (the schema of the run says the same), and of which kinds of things.
ARTS: Final[dict[str, frozenset[Kind]]] = {
    "erledigt": _ANY,
    "bestellt": frozenset(("step", "alarm", "stock")),
    "aufgefüllt": frozenset(("alarm", "stock")),
    "aufgebraucht": frozenset(("stock",)),
    "später": _ANY,
    "übernehmen": _ANY,
    "abgeben": _ANY,
    "wartet": frozenset(("step", "alarm")),
    "fällt weg": _ANY,
    "andere zeit": _ANY,
    "fällt aus": frozenset(("rhythm",)),
    "abwesend": frozenset(),
    "neu": frozenset(),
    "nichts": frozenset(),
    "unklar": frozenset(),
}
WHO: Final = ("ich", "anderer Elternteil", "jemand anderes")
_LABELS: Final[dict[ListedKind, str]] = {
    "step": "Schritt",
    "alarm": "Erinnerung",
    "stock": "Vorrat",
    "rhythm": "Regelmäßig",
    "plan": "Vorhaben",
    "proposal": "Vorschlag",
    "thought": "Gedanke",
    "absence": "Abwesend",
    "appointment": "Termin",
}
_WEEKDAYS: Final = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


@dataclass(frozen=True, repr=False)
class Listed:
    """One open thing for the list. `title` and `span` are those of its plan, `state` is "offen", "überfällig" or
    "wartet". `named`: when moss has named it last. `who`: who has taken it, never for a present. `number`: the one
    parents call it by, only in a talk. The caller leaves out what tells an age."""

    kind: ListedKind
    text: str
    day: date | None = None
    title: str = ""
    span: tuple[date, date] | None = None
    state: str = ""
    named: str = ""
    who: str = ""
    private: bool = False
    health: bool = False
    number: str = ""


@dataclass(frozen=True, repr=False)
class Part:
    """One matter of a message. `places`: the entries of the list it may be about. `text` and `when` are the parent's
    own words. A part that is of no use is "unklar", and its `text` is empty if not even that stands in the message."""

    art: str
    places: tuple[int, ...]
    text: str
    when: str | None
    who: str | None


@dataclass(frozen=True, repr=False)
class Assigned:
    parts: tuple[Part, ...]
    now: datetime


def may_assign(understood: Understanding, engine: Engine | None) -> bool:
    """Is a second look allowed? Only right after an answer of Claude that leaves room for one."""
    if engine is None or not (engine.released and engine.assigns) or engine.health.looks_paused():
        return False
    return understood.intent in LOOK_AGAIN  # None without an answer


def assign(
    text: str,
    things: Sequence[Listed],
    hidden: tuple[Hidden, ...],
    understood: Understanding,
    engine: Engine,
    family: Family,
) -> Assigned | None:
    """Which of these things does the message mean? One request at most; None if there is no answer the code can use.

    `hidden`: what the filter hid when the plans of this parent were made, and the day of every birthday. It stays
    hidden in the whole request. Nothing is changed here, and nothing may be changed for it without a yes of the parent.
    """
    if not may_assign(understood, engine):
        return None
    try:
        return _ask_which(text, things, hidden, understood, engine, family)
    except Exception:
        engine.health.count("own")
        engine.health.looked("own")
        return None


def _ask_which(
    text: str,
    things: Sequence[Listed],
    hidden: tuple[Hidden, ...],
    understood: Understanding,
    engine: Engine,
    family: Family,
) -> Assigned | None:
    try:
        names, plain_words = family()
    except Damaged:
        engine.health.looked("family")
        return None
    if engine.here is not None:
        if engine.here.stays(text):
            engine.health.looked("stays")
            return None
        things = [one if engine.here.may_go(one.text, one.title) else replace(one, health=True) for one in things]
    today = understood.now.astimezone(TZ).date()
    made = _with_list(text, things, hidden, names, plain_words, today)
    left = TOGETHER - (engine.health.clock() - understood.began)
    if made is None or left < SHORTEST:
        engine.health.looked("empty" if made is None else "late")
        return None
    filtered, places = made
    result = ask(engine.door, MATCH_RUN, filtered, today, left)
    parts = None if isinstance(result, Failed) else read_parts(result.text, filtered, [things[n].kind for n in places])
    engine.health.looked(result.reason if isinstance(result, Failed) else "schema" if parts is None else "asked")
    if parts is None:
        return None
    return Assigned(tuple(replace(p, places=tuple(places[n] for n in p.places)) for p in parts), engine.wall())


def _with_list(
    text: str,
    things: Sequence[Listed],
    hidden: tuple[Hidden, ...],
    names: Sequence[Name],
    plain_words: Sequence[str],
    today: date,
) -> tuple[Filtered, tuple[int, ...]] | None:
    """The request, and which thing each entry of its list is. None if the message may not leave or nothing is listed.

    Every thing goes through the filter on its own, so one that has to stay here is missing and the rest goes. Those
    without a day come first, by their filtered words: no place in the list tells anything of a day that is hidden.
    """

    def entry(line: str, one: Listed) -> Piece:
        return Piece(text=line, private=one.private, health=one.health, creator=0, hidden=hidden)

    def seen(line: str, one: Listed) -> str | None:
        sent = _filter([entry(line, one)], names, plain_words, today)
        return None if isinstance(sent, NotSent) else sent.texts[0]

    found: list[tuple[date, str, int, Piece]] = []
    for place, one in enumerate(things):
        line = _line(one, seen)
        shown = None if line is None else seen(line, one)
        if line is None or shown is None:
            continue
        is_dated = one.day is not None and shown.endswith(_day_text(one.day))
        found.append((one.day if is_dated and one.day else date.min, shown, place, entry(line, one)))
    if not found:
        return None
    listed = sorted(found, key=lambda one: one[:3])[:MOST_LISTED]
    sent = _filter([_message(text, hidden), *(piece for *_, piece in listed)], names, plain_words, today)
    if isinstance(sent, NotSent) or len(sent.texts) != len(listed) + 1:
        return None
    return mended(sent), tuple(place for _, _, place, _ in listed)


def _line(one: Listed, seen: Callable[[str, Listed], str | None]) -> str | None:
    """What the list says of one thing; None if it cannot stand there.

    If the filter hides its day or that of its plan, nothing that tells a day goes along: not when moss has named it,
    and no word of time or number in its texts.
    """
    title = one.title
    if one.day is not None:
        day = _day_text(one.day)
        full = _joined(one, title, one.named, day)
        if _shows_its_day(one, seen) and (seen(full, one) or "").endswith(day):
            return full
        if _tells_a_day(one.text):
            return None
        title = "" if _tells_a_day(title) else title
    return _joined(one, title, "" if one.day is not None else one.named, "")


def _joined(one: Listed, title: str, named: str, day: str) -> str:
    about = f"{_LABELS[one.kind]} {one.number}".rstrip() + f": {one.text}" + (f" ({title})" if title else "")
    return ", ".join(filter(None, (about, one.state, one.who, named, day)))


def _shows_its_day(one: Listed, seen: Callable[[str, Listed], str | None]) -> bool:
    """May the day of its plan be seen? The filter hides that of a birthday, and then no step may tell it either."""
    if one.span is None:
        return True
    first, last = one.span
    days = _day_text(first) if first == last else f"{_day_text(first)} bis {_day_text(last)}"
    return (seen(f"{one.title}, {days}", one) or "").endswith(days)


def _day_text(day: date) -> str:
    return f"{_WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}"


def read_parts(answer: str, filtered: Filtered, kinds: Sequence[Kind]) -> tuple[Part, ...] | None:
    """The parts Claude has named; None if none of them is of use.

    An entry has to be one of the list and of a kind that fits, and every piece has to stand in the message. A part
    that breaks this is "unklar" and takes nothing else along: the caller names it to the parent. `places` count from
    0. That more than one may be meant is for the caller to find out too.
    """
    try:
        data = json.loads(answer)
    except ValueError, RecursionError:
        return None
    if not isinstance(data, dict) or set(data) != {"teile"} or not isinstance(data["teile"], list):
        return None
    if not 1 <= len(data["teile"]) <= MOST_PARTS:
        return None
    view = _View(filtered.texts[0])
    parts = [_part(one, filtered, view, kinds) for one in data["teile"]]
    if not any(parts):
        return None
    return tuple(part or _unread(one, filtered, view) for part, one in zip(parts, data["teile"], strict=True))


def _unread(data: object, filtered: Filtered, view: _View) -> Part:
    text = _copied(data.get("stelle"), filtered, view) if isinstance(data, dict) else None
    return Part("unklar", (), text or "", None, None)


def _part(data: object, filtered: Filtered, view: _View, kinds: Sequence[Kind]) -> Part | None:
    if not isinstance(data, dict) or set(data) != {"art", "ziel", "auswahl", "stelle", "zeit", "wer"}:
        return None
    art, aim, choice, who = data["art"], data["ziel"], data["auswahl"], data["wer"]
    if not isinstance(art, str) or art not in ARTS or not isinstance(choice, list) or who not in (*WHO, None):
        return None
    numbers = choice if aim is None else [aim, *choice]
    if any(type(n) is not int or not 2 <= n < len(kinds) + 2 or kinds[n - 2] not in ARTS[art] for n in numbers):
        return None
    if bool(numbers) != bool(ARTS[art]):
        return None
    if (art, who) in (("übernehmen", WHO[1]), ("abgeben", WHO[0])):
        return None
    text, when = _copied(data["stelle"], filtered, view), _copied(data["zeit"], filtered, view)
    if text is None or (when is None and data["zeit"] is not None):
        return None
    return Part(art, tuple(dict.fromkeys(n - 2 for n in numbers)), text, when, who)


def _copied(piece: object, filtered: Filtered, view: _View) -> str | None:
    """The parent's own words for a piece Claude has copied; None if it does not stand in the message once and whole."""
    if not isinstance(piece, str) or _clean(piece, MAX_INPUT_CHARS) is None:
        return None
    return _own_words(filtered, ground(view, piece))


def match_bytes(
    text: str, things: Sequence[Listed], hidden: tuple[Hidden, ...], names: Sequence[Name], today: date
) -> bytes:
    """The finished request of `assign` for this message and this list. Nothing is sent (`assign_probe`)."""
    made = _with_list(text, things, hidden, names, (), today)
    if made is None:
        raise RuntimeError("a probe was held back")
    return request_bytes(MATCH_RUN, made[0], today)


PROBE_THINGS: Final = (
    Listed(
        "step", "Laterne basteln", date(2027, 1, 20), "Lichterfest", (date(2027, 1, 22), date(2027, 1, 22)), "offen"
    ),
    Listed("alarm", "Kerzen für Mika kaufen", date(2027, 4, 3)),
    Listed("stock", "Katzenfutter"),
)


def request_hash() -> str:
    """SHA-256 over the finished requests for `PROBES`, and for one of them with a list.

    Model, instruction, schema, effort and limits are in them.

    A release is bound to it (`release.check`). Nothing is sent.
    """
    digest = hashlib.sha256()
    made: list[tuple[str, Filtered | NotSent]] = [
        (RUN, _filter([_message(text)], PROBE_NAMES, (), PROBE_DAY)) for text in PROBES
    ]
    listed = _with_list(PROBES[0], PROBE_THINGS, (), PROBE_NAMES, (), PROBE_DAY)
    made.append((MATCH_RUN, NotSent("empty") if listed is None else listed[0]))
    for run, filtered in made:
        if isinstance(filtered, NotSent):
            raise RuntimeError("a probe was held back")
        body = request_bytes(run, filtered, PROBE_DAY)
        digest.update(str(len(body)).encode("ascii") + b"\0" + body)
    return digest.hexdigest()
