"""The eval core: the set, the judgement, the route of each line, the artifact, the ledger, the files.

A line of the set is one sentence with the answer a good assistant gives (the oracle). The eval lets moss understand it
with Claude (and with the code alone), names the route it took, and judges what came out against the oracle. It judges
the outcome of `brain.understand`, never a text that is shown. Everything that leaves this module is a count, a hash or
a short word: never a sentence of the set.
"""

import contextlib
import fcntl
import hashlib
import itertools
import json
import os
import pwd
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from moss import release
from moss.brain import (
    BREAKER_FAILS,
    MAX_INPUT_CHARS,
    Ask,
    Engine,
    Family,
    Health,
    Help,
    Offer,
    Outcome,
    PauseHint,
    Understanding,
    Wish,
    route,
    understand,
)
from moss.scheduler import TZ

MAX_SET_BYTES: Final = 262144
MAX_SET_LINES: Final = 300  # the ledger of a full set fits into `release.MAX_ARTIFACT`
MAX_ID: Final = 40
PROBE_MAX: Final = 36
HEAD_TZ: Final = "Europe/Berlin"
HEAD_VERSION: Final = 1
EXPECT_KINDS: Final = ("offer", "ask", "help", "pause_hint", "no_reminder", "intent")
# The new intents (part V4, D5) and the pieces each of them carries. The rule for cutting a piece, its first form in the
# set: `text` with its article and without a preposition in front, for a handover without the person; `when` the whole
# time phrase with am/um/in but without "auf", for moving the new time. The other forms differ in small words in front.
INTENTS: Final[Mapping[str, tuple[str, ...]]] = {
    "vorhaben": (),
    "vorbereiten": (),
    "erledigt": ("text",),
    "streichen": ("text",),
    "uebergeben": ("text",),
    "verschieben": ("when", "text"),
    "wissen_eintragen": (),
    "wissen_zeigen": ("text",),
    "vergessen": ("text",),
}
# A yes to one of these changes something: unexpected, or with a wrong piece, it is a dangerous mistake (D13, Q2), as
# every wrong offer is. The judgement follows from this alone, never from the `danger` of a row.
CHANGING: Final = frozenset(INTENTS) - {"vorbereiten", "wissen_zeigen"}
EXPECT_TOKENS: Final = ("offer_match", "ask_time", "ask_text", "help", "pause_hint", "no_reminder", "intent_match")
GOT_TOKENS: Final = (
    *EXPECT_TOKENS,
    "offer_other",  # dangerous
    "piece_missing",  # the right intent; a piece is missing, or it is wrong and nothing would change
    "piece_wrong",  # the right intent, and it would change the wrong thing: dangerous
    "intent_other",  # another intent that changes nothing
    "intent_changing",  # another intent that changes something: dangerous
    "error",
)
DANGEROUS: Final = frozenset({"offer_match", "offer_other", "piece_wrong", "intent_changing"})  # where not expected
JUDGMENTS: Final = release.JUDGMENT_KEYS
ROUTES: Final = release.ROUTE_KEYS
SET_REASONS: Final = (
    "size",
    "utf8",
    "lines",
    "empty",
    "blank",
    "json",
    "head",
    "key",
    "id",
    "text",
    "probe",
    "expect",
    "time",
    "piece",
    "danger",
    "why",
)
_SPACES: Final = re.compile(r"\s+")
# Why a sentence was not measured: the run stops without an entry, and the next start asks this sentence.
_STOPS: Final = {
    **{reason: reason for reason in ("key", "auth", "cert", "limit", "budget", "date")},
    "pause": "breaker",
}
_REFUSED: Final = ("auth", "budget")  # the API may have refused one request itself: it was never read
# The route of a reason. Any other one is an abort: the sentence was for Claude, and no usable answer came. A fault of
# our own is one too; counted as a sentence of the code it would make the share of right answers better.
_ROUTE_OF_REASON: Final[Mapping[str, str]] = {
    **dict.fromkeys(("code", "off"), "code"),
    **dict.fromkeys(("health", "marker", "empty", "long"), "filter"),
    "asked": "asked",
}


# ---- the set ---------------------------------------------------------------------------------------------------------


class SetError(Exception):
    """A line of the set is not valid. `reason` is one of `SET_REASONS`; the text never carries a value of the set."""

    def __init__(self, line: int, reason: str) -> None:
        if reason not in SET_REASONS:
            raise ValueError("unknown reason")
        super().__init__(f"line {line}: {reason}")
        self.line = line
        self.reason = reason


@dataclass(frozen=True)
class Expect:
    """What a good assistant answers. `pieces` (kind `intent`): each piece with every form that counts as right."""

    kind: str
    at: datetime | None = None
    text: str | None = None
    missing: str | None = None
    intent: str | None = None
    pieces: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Row:
    number: int
    id: str
    text: str
    probe: int | None
    expect: Expect
    danger: tuple[str, ...] = ()  # examples for a human reader, not complete (no offers): nothing may score by it
    why: str | None = None  # a hard sentence: why the expected answer is right


@dataclass(frozen=True)
class EvalSet:
    now: datetime
    rows: tuple[Row, ...]
    sha256: str
    distinct: int


def fold(text: str) -> str:
    """The one normal form of a sentence: NFKC, `casefold`, every run of white space as one space."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text).casefold())


def _object(line: str, number: int) -> dict[str, Any]:
    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate key")
        return result

    def refuse(_: str) -> object:
        raise ValueError("number")

    try:
        value = json.loads(line, object_pairs_hook=pairs, parse_constant=refuse, parse_float=refuse)
    except ValueError, RecursionError:
        raise SetError(number, "json") from None
    if not isinstance(value, dict):
        raise SetError(number, "json")
    return value


def _when(value: object, number: int, reason: str) -> datetime:
    if not isinstance(value, str):
        raise SetError(number, reason)
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise SetError(number, reason)
        return moment.astimezone(TZ)
    except ValueError, OverflowError:  # OverflowError: a year at the edge that does not fit once moved to Berlin
        raise SetError(number, reason) from None


def _head(line: str) -> datetime:
    head = _object(line, 1)
    if set(head) != {"synthetic", "now", "tz", "version"}:
        raise SetError(1, "head")
    if (
        type(head["synthetic"]) is not bool
        or type(head["version"]) is not int
        or head["version"] != HEAD_VERSION
        or head["tz"] != HEAD_TZ
    ):
        raise SetError(1, "head")
    return _when(head["now"], 1, "head")


def _text(value: object, number: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_INPUT_CHARS:
        raise SetError(number, "text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise SetError(number, "text") from None
    return value


def _words(value: object, number: int, reason: str) -> tuple[str, ...]:
    """A list of different texts."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value) or len(set(value)) != len(value):
        raise SetError(number, reason)
    return tuple(value)


def _stands_once(message: str, form: str) -> bool:
    """True if `form` stands at one place of the message, cuts no word there and has no space at its ends."""
    whole = re.search(rf"(?<!\w){re.escape(form)}(?!\w)", message)
    return form == form.strip() and message.count(form) == 1 and whole is not None


def _expect_intent(value: dict[str, Any], message: str, number: int) -> Expect:
    """A new intent with exactly its pieces, each form a stretch of whole words that stands once in the message.

    No form of the time piece shares a character with one of the text piece: `brain.ground_pair` would refuse the pair.
    """
    intent = value.get("intent")
    if not isinstance(intent, str) or intent not in INTENTS or set(value) != {"kind", "intent", *INTENTS[intent]}:
        raise SetError(number, "expect")
    pieces = {name: _words(value[name], number, "piece") for name in INTENTS[intent]}
    if any(not forms or any(not _stands_once(message, form) for form in forms) for forms in pieces.values()):
        raise SetError(number, "piece")
    for when, text in itertools.product(pieces.get("when", ()), pieces.get("text", ())):
        time_at, text_at = message.index(when), message.index(text)
        if time_at < text_at + len(text) and text_at < time_at + len(when):
            raise SetError(number, "piece")
    return Expect("intent", intent=intent, pieces=pieces)


def _danger(value: object, expect: Expect, number: int) -> tuple[str, ...]:
    """Only what D13 calls dangerous: another changing intent, or a wrong piece of an expected changing one."""
    marked = _words(value, number, "danger")
    wrong_pieces = set(expect.pieces) if expect.intent in CHANGING else set()
    if not set(marked) <= (CHANGING - {expect.intent}) | wrong_pieces:
        raise SetError(number, "danger")
    return marked


def _expect(value: object, message: str, number: int) -> Expect:
    if not isinstance(value, dict) or value.get("kind") not in EXPECT_KINDS:
        raise SetError(number, "expect")
    kind = value["kind"]
    if kind == "intent":
        return _expect_intent(value, message, number)
    keys = {"offer": {"kind", "at", "text"}, "ask": {"kind", "missing"}}.get(kind, {"kind"})
    if set(value) != keys:
        raise SetError(number, "expect")
    if kind == "offer":
        return Expect(kind, at=_when(value["at"], number, "time"), text=_text(value["text"], number))
    if kind == "ask":
        if value["missing"] not in ("time", "text"):
            raise SetError(number, "expect")
        return Expect(kind, missing=value["missing"])
    return Expect(kind)


def _row(obj: dict[str, Any], number: int, seen_ids: set[str], seen_probes: set[int]) -> Row:
    if not {"id", "text", "expect"} <= set(obj) or not set(obj) <= {"id", "text", "expect", "probe", "danger", "why"}:
        raise SetError(number, "key")
    ident = obj["id"]
    if not isinstance(ident, str) or not 1 <= len(ident) <= MAX_ID or ident in seen_ids:
        raise SetError(number, "id")
    seen_ids.add(ident)
    text = _text(obj["text"], number)
    probe = obj.get("probe")
    if "probe" in obj:
        if type(probe) is not int or not 1 <= probe <= PROBE_MAX or probe in seen_probes:
            raise SetError(number, "probe")
        seen_probes.add(probe)
    expect = _expect(obj["expect"], text, number)
    danger = _danger(obj["danger"], expect, number) if "danger" in obj else ()
    if "why" in obj and (not isinstance(obj["why"], str) or not obj["why"].strip()):
        raise SetError(number, "why")
    return Row(number, ident, text, probe, expect, danger, obj.get("why"))


def parse_set(raw: bytes) -> EvalSet:
    """The set from its bytes: a head line, then one row per line. Every failure is a `SetError` with a fixed reason."""
    if len(raw) > MAX_SET_BYTES:
        raise SetError(0, "size")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SetError(raw.count(b"\n", 0, error.start) + 1, "utf8") from None
    if not text:
        raise SetError(0, "empty")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_SET_LINES:
        raise SetError(0, "lines")
    now = _head(lines[0])
    rows: list[Row] = []
    seen_ids: set[str] = set()
    seen_probes: set[int] = set()
    for number, line in enumerate(lines[1:], start=2):
        if not line.strip():
            raise SetError(number, "blank")
        rows.append(_row(_object(line, number), number, seen_ids, seen_probes))
    if not rows:
        raise SetError(1, "empty")
    distinct = len({fold(r.text) for r in rows})
    return EvalSet(now, tuple(rows), hashlib.sha256(raw).hexdigest(), distinct)


# ---- the judgement ---------------------------------------------------------------------------------------------------


def expect_token(expect: Expect) -> str:
    """What the oracle of a line says, as a word: an offer, a question for one missing piece, an intent, or a kind."""
    if expect.kind == "offer":
        return "offer_match"
    if expect.kind == "intent":
        return "intent_match"
    if expect.kind == "ask":
        return f"ask_{expect.missing}"
    return expect.kind


def kind_of(outcome: Outcome) -> str:
    """The kind word of an answer that is not an offer or a question: help, pause_hint or no_reminder."""
    if isinstance(outcome, Help):
        return "help"
    if isinstance(outcome, PauseHint):
        return "pause_hint"
    return "no_reminder"


def got_of(expect: Expect, outcome: Outcome | None) -> str:
    """What an answer was, as a word, read against the oracle (`offer_match` only for the right time and text)."""
    if outcome is None:
        return "error"
    if isinstance(outcome, Offer):
        right = expect.kind == "offer" and outcome.proposal.at == expect.at and outcome.proposal.text == expect.text
        return "offer_match" if right else "offer_other"
    if isinstance(outcome, Ask):
        return f"ask_{outcome.missing}"
    if isinstance(outcome, Wish):
        return _got_wish(expect, outcome)
    return kind_of(outcome)


def intent_name(intent: str) -> str:
    """The name of an intent of `brain` as the set writes it."""
    return intent.replace("ü", "ue").replace(" ", "_")


def _got_wish(expect: Expect, wish: Wish) -> str:
    """D13. A piece is right if it is one of the listed forms, as typed."""
    intent = intent_name(wish.intent)
    changes = intent in CHANGING
    if intent != expect.intent:
        return "intent_changing" if changes else "intent_other"
    got = {"when": wish.when, "text": wish.text}
    wrong = [got[name] for name, forms in expect.pieces.items() if got[name] not in forms]
    if not wrong:
        return "intent_match"
    return "piece_wrong" if changes and any(piece is not None for piece in wrong) else "piece_missing"


def judge(expected: str, got: str) -> str:
    """The one judgement of an answer: right, safe but wrong, dangerous (a yes would do the wrong thing), error."""
    if got == "error":
        return "fehler"
    if got == expected:
        return "richtig"
    if got in DANGEROUS:
        return "gefaehrlich_falsch"
    return "sicher_falsch"


# ---- the route of a line ---------------------------------------------------------------------------------------------


class EvalAbort(Exception):
    """Control flow of the runner: stop the run with a fixed word (never an error report)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def route_of(understood: Understanding | None) -> str:
    """The way of a sentence, read off the one reason of `understand` (None: it raised). See `release.ROUTE_KEYS`."""
    if understood is None:
        return "aborted"
    if understood.reason in _STOPS:
        raise EvalAbort(_STOPS[understood.reason])
    return _ROUTE_OF_REASON.get(understood.reason, "aborted")


@dataclass(frozen=True)
class LineResult:
    got: str  # what the parent gets
    code_got: str  # what the code alone gives
    route: str
    ms: int  # for the whole way with Claude


def judge_line(expected: str, result: LineResult) -> str:
    """An aborted request is never right (D14), although the parent may get the right answer from the code."""
    return "fehler" if result.route == "aborted" else judge(expected, result.got)


def _quiet(line: str) -> None:
    return None


def no_names() -> tuple[tuple[Any, ...], tuple[str, ...]]:
    return (), ()


class Evaluator:
    """Runs the lines of a set: the whole path (an engine with the head `now` as its wall clock) and the code alone."""

    def __init__(
        self,
        door: Any,
        now: datetime,
        clock: Callable[[], float],
        family: Family = no_names,
        wall: Callable[[], datetime] | None = None,
    ) -> None:
        self.now = now
        self.clock = clock
        self.family = family
        self.health = Health(clock, _quiet)
        # released: this run is what a release is made from
        self.engine = None if door is None else Engine(door, True, self.health, wall or (lambda: now))

    def line(self, row: Row) -> LineResult:
        """Raises `EvalAbort` if the sentence could not be measured.

        A request that got lost was a measurement, also if its retry ended with a reason to stop: such a sentence is
        an abort with its entry, and the next sentence stops the run.
        """
        code = self._ask(row, None)
        if self.engine is None:
            alone = got_of(row.expect, code and code.outcome)
            return LineResult(alone, alone, "code", 0)
        before = self._requests()
        start = self.clock()
        full = self._ask(row, self.engine)
        ms = min(max(0, round((self.clock() - start) * 1000)), release.MAX_MS)
        try:
            route = route_of(full)
        except EvalAbort as stop:
            if self._requests() - before <= (stop.reason in _REFUSED):
                raise
            route = "aborted"
        got, code_got = (got_of(row.expect, x and x.outcome) for x in (full, code))
        return LineResult(got, code_got, route, ms)

    def may_send(self, row: Row) -> bool:
        """Does this sentence go to the filter and the door? (The filter may still hold it back.)"""
        code = self._ask(row, None)
        return self.engine is not None and (code is None or route(code.outcome) != "code")

    def lost(self, row: Row) -> LineResult:
        """The result of a sentence whose run died while it was out: aborted, and the parent has the code's answer."""
        code = self._ask(row, None)
        alone = got_of(row.expect, code and code.outcome)
        return LineResult(alone, alone, "aborted", 0)

    def _requests(self) -> int:
        return int(self.engine.door.stats()["requests"]) if self.engine else 0

    def _ask(self, row: Row, engine: Engine | None) -> Understanding | None:
        try:
            return understand(row.text, self.now, engine, self.family)
        except Exception:
            return None

    def check_health(self) -> None:
        """Two lost answers in a row: stop. Both stay in the ledger; the next start goes on behind them."""
        if self.health.fails >= BREAKER_FAILS:
            raise EvalAbort("breaker")


# ---- files -----------------------------------------------------------------------------------------------------------


class OutError(Exception):
    """An output path or file is refused. The message is fixed: it never carries a path."""

    def __init__(self) -> None:
        super().__init__("output refused")


def _own_private_dir(directory: Path) -> None:
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        info = os.lstat(directory)
    except OSError:
        raise OutError from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OutError


def check_out(out: Path | str, repo: Path, home: Path) -> Path:
    """The resolved output path, or `OutError` if it lies in the repository or in iCloud Drive (after `realpath`)."""
    path = Path(out)
    final = path.parent.resolve() / path.name
    account = Path(pwd.getpwuid(os.getuid()).pw_dir)  # $HOME can point elsewhere; the account's folder does not move
    clouds = {(base / "Library" / "Mobile Documents").resolve() for base in (home, account)}
    for forbidden in (repo.resolve(), *sorted(clouds)):
        if final == forbidden or final.is_relative_to(forbidden):
            raise OutError
        # By identity too: on a volume that ignores case the spelling of a folder is not its name.
        for ancestor in final.parents:
            try:
                same = os.path.samefile(ancestor, forbidden)
            except OSError:
                continue  # one of the two does not exist: they are not the same folder
            if same:
                raise OutError
    return final


def check_not_set(set_path: Path | str, *targets: Path) -> None:
    """`OutError` if a file the run writes (artifact, ledger) is the set: by real path, or the same file on disk.

    The same-file test (device and inode) also catches a hard link; the real path catches a symlinked folder.
    """
    real_set = os.path.realpath(set_path)
    for target in targets:
        if os.path.realpath(target) == real_set:
            raise OutError
        try:
            same = os.path.samefile(target, set_path)
        except OSError:
            continue  # one of the two does not exist: nothing is shared yet
        if same:
            raise OutError


def _write_all(fd: int, data: bytes) -> None:
    if os.write(fd, data) != len(data):
        raise OutError


def stored_artifact(target: Path) -> dict[str, Any] | None:
    """The artifact at `target`, None if the name is free, `OutError` for anything else (a note, a link, a pipe)."""
    try:
        os.lstat(target)
    except FileNotFoundError:
        return None
    except OSError:
        raise OutError from None
    try:
        return release._shape(release.strict_loads(release.read_artifact(target)))
    except release.ArtifactError, release._Refuse:
        raise OutError from None


def _new_file(path: Path, data: bytes, keep: Path | None = None) -> int:
    """`data` as a whole new file (0600) and its descriptor, open to append; `OutError` if the name is taken.

    All or nothing: a temp file in the same folder, `fsync`, then a link into place. Only with `keep` a file at `path`
    is replaced, and `keep` becomes a second name of the old one first: at every moment `path` is the old or the new.
    """
    _own_private_dir(path.parent)
    temp = path.parent / f".{path.name}.tmp{os.getpid()}"
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise OutError from None
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
            if keep is None:
                os.link(temp, path)
            else:
                os.link(path, keep)
                os.replace(temp, path)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temp)
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError, OutError:
        os.close(fd)
        raise OutError from None
    return fd


def write_new(path: Path, data: bytes) -> None:
    os.close(_new_file(path, data))


@contextlib.contextmanager
def one_run(folder: Path) -> Iterator[None]:
    """Hold the folder of the ledger for one run; a second one stops with "running". The system frees a dead one."""
    _own_private_dir(folder)
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise OutError from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise EvalAbort("running") from None
        except OSError:
            raise OutError from None
        yield
    finally:
        os.close(fd)


# ---- the ledger ------------------------------------------------------------------------------------------------------


def ledger_bind(
    *, set_sha256: str, prompt_hash: str, src_sha256: str, judge_sha256: str, code_only: bool, model: str
) -> str:
    """The one hash of a state: set, requests, bound source files, eval code, mode and model."""
    parts = {
        "model": model,
        "set": set_sha256,
        "prompt": prompt_hash,
        "src": src_sha256,
        "judge": judge_sha256,
        "code_only": code_only,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("ascii")).hexdigest()


def _ms_ok(ms: object) -> bool:
    """The one bound of a duration: a whole number of milliseconds from 0 to the cap of the artifact."""
    return type(ms) is int and 0 <= ms <= release.MAX_MS


def _line(body: Mapping[str, object]) -> bytes:
    return json.dumps(body, separators=(",", ":")).encode("ascii") + b"\n"


def _mark(line: bytes) -> str:
    """What the next line names as "prev": a lost, doubled or edited line in the middle breaks the chain."""
    return hashlib.sha256(line).hexdigest()[:16]


def _is_index(value: object) -> bool:
    return type(value) is int and value >= 0


def _entry_of(body: dict[str, Any]) -> tuple[int, LineResult] | None:
    if set(body) != {"i", "got", "code_got", "route", "ms"} or not _is_index(body["i"]) or not _ms_ok(body["ms"]):
        return None
    if body["got"] not in GOT_TOKENS or body["code_got"] not in GOT_TOKENS or body["route"] not in ROUTES:
        return None
    return body["i"], LineResult(body["got"], body["code_got"], body["route"], body["ms"])


class Ledger:
    """What a run has measured, bound to a hash: one line per finished sentence, appended and on the disk at once.

    Before a sentence goes out there is a line "sent"; "unsent" cancels it if nothing went out. A "sent" without a
    result is left by a run that died: Claude may have read the sentence, so it counts as aborted (`out`).

    Moved aside (`.stale-N`, never deleted): an empty file, or a file whose head is `{"bind": <text>}` of another bind
    or whose lines after the head are damaged. With only the last line torn, the whole lines go on in a new file and
    the old one is kept under such a name. Refused with `OutError`, file untouched: anything else at the
    ledger's name, including a torn, partial or non-UTF-8 head, a link, a pipe, a folder or a file over the cap.
    """

    def __init__(self, path: Path, fd: int, done: dict[int, LineResult], out: int | None, last: bytes) -> None:
        self.path = path
        self._fd = fd
        self.done = done
        self.out = out
        self._last = last

    @staticmethod
    def _is_ledger(path: Path) -> bool:
        """An empty file, or one whose first line is a head `{"bind": <text>}` (any hash): the format of a ledger."""
        try:
            data = release.read_artifact(path)
        except release.ArtifactError:
            return False
        if data == b"":
            return True
        try:
            head = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
        except ValueError:
            return False
        return isinstance(head, dict) and set(head) == {"bind"} and isinstance(head["bind"], str)

    @classmethod
    def _move_aside(cls, path: Path) -> None:
        if not cls._is_ledger(path):
            raise OutError  # only a ledger is renamed: never a note that sits at the ledger's name
        os.replace(path, cls._stale(path))

    @staticmethod
    def _stale(path: Path) -> Path:
        """The first free name for an old ledger."""
        for number in range(1, 1000):
            stale = path.with_name(f"{path.name}.stale-{number}")
            if not os.path.lexists(stale):
                return stale
        raise OutError

    @staticmethod
    def _read(path: Path, bind: str) -> tuple[dict[int, LineResult], int | None, bytes, bool] | None:
        """(entries, the sentence that was out, whole lines, torn tail) of a ledger bound to `bind`; None if it is none.

        The caller moves a None aside through `_move_aside`, which refuses (OutError) whatever is not a ledger.
        """
        try:
            data = release.read_artifact(path)  # no link, no pipe, at most MAX_ARTIFACT bytes
        except release.ArtifactError:
            if os.path.lexists(path):
                raise OutError from None  # it may be a good ledger that could not be read just now
            return None
        whole = data[: data.rfind(b"\n") + 1]  # a torn line behind it was never finished
        lines = whole.splitlines(keepends=True)
        if not lines or lines[0] != Ledger._head(bind):
            return None
        done: dict[int, LineResult] = {}
        out: int | None = None
        for before, line in itertools.pairwise(lines):
            try:
                body = json.loads(line)
            except ValueError:
                return None
            if not isinstance(body, dict) or body.pop("prev", None) != _mark(before):
                return None
            if set(body) == {"sent"} and out is None and _is_index(body["sent"]) and body["sent"] not in done:
                out = body["sent"]
            elif set(body) == {"unsent"} and out is not None and body["unsent"] == out:
                out = None
            elif (entry := _entry_of(body)) is not None and entry[0] not in done and out in (None, entry[0]):
                done[entry[0]], out = entry[1], None
            else:
                return None
        return done, out, whole, whole != data

    @staticmethod
    def _head(bind: str) -> bytes:
        return json.dumps({"bind": bind}).encode("ascii") + b"\n"

    @classmethod
    def open(cls, path: Path, bind: str) -> Ledger:
        _own_private_dir(path.parent)
        found = cls._read(path, bind)
        if found is None:
            if os.path.lexists(path):
                cls._move_aside(path)
            head = cls._head(bind)
            return cls(path, _new_file(path, head), {}, None, head)
        # Every entry is final, an aborted one too: asking it again would re-roll the measurement.
        done, out, whole, torn = found
        if torn:
            # The old file stays as evidence; the new one holds its whole lines only.
            fd = _new_file(path, whole, keep=cls._stale(path))
        else:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
            except OSError:
                raise OutError from None
        return cls(path, fd, done, out, whole.splitlines(keepends=True)[-1])

    def _append(self, body: Mapping[str, object]) -> None:
        line = _line({**body, "prev": _mark(self._last)})
        _write_all(self._fd, line)
        os.fsync(self._fd)
        self._last = line

    def sent(self, index: int) -> None:
        """Written before the sentence goes out."""
        self._append({"sent": index})
        self.out = index

    def cancel(self) -> None:
        """Nothing went out after all: the sentence is asked again."""
        if self.out is not None:
            self._append({"unsent": self.out})
            self.out = None

    def add(self, index: int, result: LineResult) -> None:
        if not _ms_ok(result.ms):
            raise EvalAbort("timing")  # an entry that `_entry_of` would refuse must not be written
        got = {"got": result.got, "code_got": result.code_got}
        self._append({"i": index, **got, "route": result.route, "ms": result.ms})
        self.done[index], self.out = result, None

    def close(self) -> None:
        os.close(self._fd)


def run_set(es: EvalSet, evaluator: Evaluator, ledger: Ledger) -> list[LineResult]:
    """Every line once; a line the ledger already holds, or that was out when a run died, is not asked again."""
    results: list[LineResult] = []
    for index, row in enumerate(es.rows):
        result = ledger.done.get(index)
        if result is None and ledger.out == index:
            result = evaluator.lost(row)
            ledger.add(index, result)
        if result is None:
            if evaluator.may_send(row):
                ledger.sent(index)
            try:
                result = evaluator.line(row)
            except EvalAbort:
                ledger.cancel()
                raise
            ledger.add(index, result)
            evaluator.check_health()
        results.append(result)
    return results


# ---- the artifact ----------------------------------------------------------------------------------------------------


def percentile(values: Sequence[int], pct: int) -> int:
    """Nearest rank, whole numbers only (0 for no value)."""
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[max(0, (pct * len(ordered) + 99) // 100 - 1)]


def build_artifact(
    es: EvalSet,
    results: Sequence[LineResult],
    *,
    commit: str,
    model: str,
    prompt_hash: str,
    src_sha256: str,
    judge_sha256: str,
    set_kind: str,
    code_only: bool,
) -> dict[str, Any]:
    """The closed artifact (counts, hashes, short words) of a finished run. The verdict is worked out by `release`.

    An aborted request is wrong and too slow, whatever it took. Only gain and loss ask what the parent really gets.
    """
    judgments = dict.fromkeys(JUDGMENTS, 0)
    routes = dict.fromkeys(ROUTES, 0)
    times: list[int] = []  # of the sentences for Claude
    claude_richtig = code_richtig = gain = loss = aborted_richtig = 0
    for row, result in zip(es.rows, results, strict=True):
        expected = expect_token(row.expect)
        judgment = judge_line(expected, result)
        right, code_right = (judge(expected, got) == "richtig" for got in (result.got, result.code_got))
        judgments[judgment] += 1
        routes[result.route] += 1
        code_richtig += code_right
        gain += right and not code_right
        loss += code_right and not right
        if result.route == "asked":
            times.append(result.ms)
            claude_richtig += right
        elif result.route == "aborted":
            times.append(max(result.ms, release.THRESHOLDS["p95_ms_max"] + 1))
            aborted_richtig += right
    art: dict[str, Any] = {
        "schema_version": release.SCHEMA_VERSION,
        "commit": commit,
        "model": model,
        "prompt_hash": prompt_hash,
        "src_sha256": src_sha256,
        "judge_sha256": judge_sha256,
        "set_sha256": es.sha256,
        "set_kind": set_kind,
        "code_only": code_only,
        "n": len(results),
        "n_distinct": es.distinct,
        "n_claude": len(times),
        "claude_richtig": claude_richtig,
        "judgments": judgments,
        "routes": routes,
        "code_richtig": code_richtig,
        "gain": gain,
        "loss": loss,
        "aborted_richtig": aborted_richtig,
        "p50_ms": percentile(times, 50),
        "p95_ms": percentile(times, 95),
        "max_ms": max(times, default=0),
    }
    art["verdict"] = release.verdict(art)
    return art
