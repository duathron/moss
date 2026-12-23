"""The eval core of part 1e-1: the set, the judgement, the route of each line, the artifact, the ledger, the files.

A line of the set is one sentence with the answer a good assistant gives (the oracle). The eval asks the model path of
moss for it (and, on the same bytes, the code parser alone), names the path the answer took, and judges it against the
oracle. Everything that leaves this module is a count, a hash or a short word: never a sentence of the set.
"""

import contextlib
import hashlib
import itertools
import json
import os
import pwd
import re
import stat
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from moss import release
from moss.app import is_help
from moss.brain import (
    BREAKER_FAILS,
    LABELS,
    MAX_INPUT_CHARS,
    MAX_MODEL_TEXT,
    Ask,
    Engine,
    Failure,
    Health,
    Help,
    Llm,
    LlmLabel,
    LlmProposal,
    NoReminder,
    Offer,
    Outcome,
    PauseHint,
    Reading,
    combine,
    pieces_grounded,
    read_result,
    understand,
)
from moss.scheduler import TZ

MAX_SET_BYTES: Final = 262144
MAX_SET_LINES: Final = 500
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
# every wrong offer is. The judgement (task C3) follows from this alone, never from the `danger` of a row.
CHANGING: Final = frozenset(INTENTS) - {"vorbereiten", "wissen_zeigen"}
EXPECT_TOKENS: Final = ("offer_match", "ask_time", "ask_text", "help", "pause_hint", "no_reminder")
GOT_TOKENS: Final = ("offer_match", "offer_other", "ask_time", "ask_text", "help", "pause_hint", "no_reminder", "error")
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
_COUNTED: Final = ("special", "skipped", "fallback")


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
    """What the oracle of a line says, as a word: an offer, a question for one missing piece, or a kind.

    `intent` is not judged yet (task C3): no answer of today is that word, so such a line never counts as right.
    """
    if expect.kind == "offer":
        return "offer_match"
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
    return kind_of(outcome)


def judge(expected: str, got: str) -> str:
    """The one judgement of an answer: right, safe but wrong, dangerous (an offer that is not the expected one), error.

    An offer is the only answer that moves anything; a wrong one is the only dangerous one.
    """
    if got == "error":
        return "fehler"
    if got == expected:
        return "richtig"
    if got.startswith("offer"):
        return "gefaehrlich_falsch"
    return "sicher_falsch"


# ---- the route of a line ---------------------------------------------------------------------------------------------


def _label_kinds() -> Mapping[str, str]:
    """Which kind of answer each model label (but `erinnerung`, the proposal path) leads to, read off `combine`.

    Asked with a code result of NoReminder, `combine` gives: hilfe -> help, pause -> pause_hint, frage and unklar ->
    no_reminder. Derived once from the labels of the adapter and the brain's own handling, never listed by hand.
    """
    return {label: kind_of(combine(NoReminder(), LlmLabel(label))) for label in LABELS if label != "erinnerung"}


LABEL_KINDS: Final = _label_kinds()


def _fields_fit(text: str, reply: Reading, missing: str | None) -> bool:
    """The fields of an ask reply: empty only where the message lacks that piece, else grounded as production does."""
    for piece, lacking in ((reply.when, "time"), (reply.text, "text")):
        if len(piece) > MAX_MODEL_TEXT or (piece == "" and missing != lacking):
            return False
    return pieces_grounded(text, reply.when, reply.text)


def route_of(
    text: str, delta: Mapping[str, int], reading: Reading | Failure | None, now: datetime, expect: Expect
) -> str:
    """The path a line took through the model path: one total decision over the oracle and the raw reply.

    The contract of the model is `SYSTEM_PROMPT` (intent, `when` and `text` copied from the message or empty) with the
    labels of `brain.LABELS`. The reply that follows it, for each expected answer:

    - offer: `erinnerung`, `when` and `text` both grounded; `from_reading` makes a proposal of them (route `llm`).
    - ask (time missing): `erinnerung`, `text` grounded; `when` empty (there is no time) or a grounded time piece
      (the message may name a time moss cannot work out: `dienstags`, `Mitte Januar`). Route `llm`.
    - ask (text missing): `erinnerung`, `when` grounded; `text` empty or grounded. Route `llm`.
    - help: the label that leads to Help (`hilfe`); pause_hint: `pause`; no_reminder: `frage` or `unklar`
      (`LABEL_KINDS`, read off `combine`). Route `llm_label`.

    Grounded means what `from_reading` makes of it (`brain.pieces_grounded`, which calls `ground_pair`): each piece one
    place of the message, and the two pieces share no character.

    `from_reading` calls the empty field of an ask row `Ungrounded`, so the route is not read off its result there.
    Any other `Reading` (a label for another kind, a piece not in the message, a missing required piece) is
    `llm_ungrounded`: it counts as unusable, never as a model answer. A `Failure` is `failed`.
    """
    if is_help(text):
        return "help"
    if delta["special"]:
        return "special"
    if delta["skipped"]:
        return "skipped"
    if delta["fallback"] or reading is None:
        return "fallback"
    if isinstance(reading, Failure):
        return "failed"
    if reading.intent != "erinnerung":
        return "llm_label" if LABEL_KINDS.get(reading.intent) == expect.kind else "llm_ungrounded"
    if expect.kind == "offer":
        return "llm" if isinstance(read_result(text, reading, now), LlmProposal) else "llm_ungrounded"
    if expect.kind == "ask":
        return "llm" if _fields_fit(text, reading, expect.missing) else "llm_ungrounded"
    return "llm_ungrounded"


class EvalAbort(Exception):
    """Control flow of the runner: stop the run with a fixed word (never an error report)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class LineResult:
    got: str
    code_got: str
    route: str
    ms: int


class _Recorder:
    """Stands between the engine and the adapter and keeps what the adapter answered for the current line."""

    def __init__(self, inner: Llm) -> None:
        self._inner = inner
        self.last: Reading | Failure | None = None

    def read(self, text: str, deadline: float) -> Reading | Failure:
        self.last = None
        result = self._inner.read(text, deadline)
        self.last = result
        return result


def _quiet(*args: Any) -> None:
    return None


class Evaluator:
    """Runs the lines of a set: the model path (an engine with the head `now` as its wall clock) and the code alone."""

    def __init__(
        self,
        adapter: Llm | None,
        now: datetime,
        clock: Callable[[], float],
        wall: Callable[[], datetime] | None = None,
    ) -> None:
        self.now = now
        self.clock = clock
        self.health = Health(clock)
        self._recorder = _Recorder(adapter) if adapter is not None else None
        self.engine: Engine | None = None
        if self._recorder is not None:
            self.engine = Engine(self._recorder, self.health, wall or (lambda: now), clock, _quiet, _quiet)

    def _code_alone(self, row: Row) -> str:
        try:
            return got_of(row.expect, understand(row.text, self.now, None).outcome)
        except Exception:
            return "error"

    def line(self, row: Row) -> LineResult:
        start = self.clock()
        code_got = self._code_alone(row)
        if self.engine is None or self._recorder is None:
            return LineResult(code_got, code_got, "code", self._ms(start))
        before = {key: self.health.counts[key] for key in _COUNTED}
        self._recorder.last = None
        try:
            outcome: Outcome | None = understand(row.text, self.now, self.engine).outcome
        except Exception:
            outcome = None
        delta = {key: self.health.counts[key] - before[key] for key in _COUNTED}
        route = "fallback" if outcome is None else route_of(row.text, delta, self._recorder.last, self.now, row.expect)
        return LineResult(got_of(row.expect, outcome), code_got, route, self._ms(start))

    def _ms(self, start: float) -> int:
        return max(0, round((self.clock() - start) * 1000))

    def check_health(self) -> None:
        """A run with an open breaker or a skipped line measures the breaker, not the model: stop."""
        if self.health.fails >= BREAKER_FAILS or self.health.counts["skipped"] > 0:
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


def _is_artifact_file(path: Path) -> bool:
    """True for a regular file (no link followed) whose bytes parse as an object with exactly the artifact's keys."""
    try:
        body = release.strict_loads(release.read_artifact(path))
    except release.ArtifactError:
        return False
    return isinstance(body, dict) and set(body) == set(release.FIELDS)


def check_target(target: Path) -> None:
    """`OutError` unless the target is free or an artifact file (never a note, a link, a folder or a pipe)."""
    try:
        os.lstat(target)
    except FileNotFoundError:
        return
    except OSError:
        raise OutError from None
    if not _is_artifact_file(target):
        raise OutError


def write_new(path: Path, data: bytes) -> None:
    """Write `data` as a whole new file: a temp file in the same folder (0600, never a link), `fsync`, `replace`."""
    target = Path(path)
    directory = target.parent
    _own_private_dir(directory)
    check_target(target)
    temp = directory / f".{target.name}.tmp{os.getpid()}"
    try:
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except OSError:
        raise OutError from None
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, target)
        folder = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError, OutError:  # a short write too: the temp file must not stay
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise OutError from None


# ---- the ledger ------------------------------------------------------------------------------------------------------


def ledger_bind(
    *, set_sha256: str, prompt_hash: str, src_sha256: str, judge_sha256: str, code_only: bool, model: str
) -> str:
    """The one hash a ledger is bound to: set, prompt, all moss code, eval code, mode and model."""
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


def _entry_line(index: int, result: LineResult) -> bytes:
    if not _ms_ok(result.ms):
        raise EvalAbort("timing")  # an entry that `_entry_of` would refuse must not be written
    body = {"i": index, "got": result.got, "code_got": result.code_got, "route": result.route, "ms": result.ms}
    return json.dumps(body, separators=(",", ":")).encode("ascii") + b"\n"


def _entry_of(text: str) -> tuple[int, LineResult] | None:
    try:
        body = json.loads(text)
    except ValueError:
        return None
    if not isinstance(body, dict) or set(body) != {"i", "got", "code_got", "route", "ms"}:
        return None
    index, ms = body["i"], body["ms"]
    if type(index) is not int or index < 0 or not _ms_ok(ms):
        return None
    if body["got"] not in GOT_TOKENS or body["code_got"] not in GOT_TOKENS or body["route"] not in ROUTES:
        return None
    return index, LineResult(body["got"], body["code_got"], body["route"], ms)


class Ledger:
    """One appended line per finished line of the set, bound to a hash.

    Moved aside (`.stale-N`, never deleted): an empty file, or a file whose head is `{"bind": <text>}` of another bind
    or whose lines after the head are damaged or torn. Refused with `OutError`, file untouched: anything else at the
    ledger's name, including a torn, partial or non-UTF-8 head, a link, a pipe, a folder or a file over the cap.
    """

    def __init__(self, path: Path, fd: int, done: dict[int, LineResult]) -> None:
        self.path = path
        self._fd = fd
        self.done = done

    @staticmethod
    def _create(path: Path, bind: str, entries: dict[int, LineResult]) -> int:
        """A new ledger with its head and `entries`, all or nothing: written to a temp file, linked into place."""
        _own_private_dir(path.parent)
        temp = path.parent / f".{path.name}.tmp{os.getpid()}"
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except OSError:
            raise OutError from None
        try:
            try:
                _write_all(fd, json.dumps({"bind": bind}).encode("ascii") + b"\n")
                for index in sorted(entries):
                    _write_all(fd, _entry_line(index, entries[index]))
                os.fsync(fd)
                os.link(temp, path)  # fails if the name is taken: nothing is replaced
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(temp)
        except OSError, OutError:
            os.close(fd)
            raise OutError from None
        except BaseException:
            os.close(fd)
            raise
        return fd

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
        for number in range(1, 1000):
            stale = path.with_name(f"{path.name}.stale-{number}")
            if not os.path.lexists(stale):
                os.replace(path, stale)
                return
        raise OutError

    @classmethod
    def retire(cls, path: Path) -> None:
        """Move a finished run's ledger aside (as evidence, never deleted)."""
        if os.path.lexists(path):
            cls._move_aside(path)

    @staticmethod
    def _read(path: Path, bind: str) -> tuple[dict[int, LineResult], bool] | None:
        """(entries, torn tail) of a valid ledger bound to `bind`; None if the file cannot be read as one.

        The caller moves a None aside through `_move_aside`, which refuses (OutError) whatever is not a ledger.
        """
        try:
            data = release.read_artifact(path)  # no link, no pipe, at most MAX_ARTIFACT bytes
        except release.ArtifactError:
            return None
        torn = bool(data) and not data.endswith(b"\n")
        lines = data.decode("utf-8", errors="replace").split("\n")
        lines.pop()  # the piece after the last newline: empty, or a torn line
        if not lines:
            return None
        try:
            head = json.loads(lines[0])
        except ValueError:
            return None
        if not isinstance(head, dict) or head != {"bind": bind}:
            return None
        done: dict[int, LineResult] = {}
        for text in lines[1:]:
            parsed = _entry_of(text)
            if parsed is None or parsed[0] in done:
                return None
            done[parsed[0]] = parsed[1]
        return done, torn

    @classmethod
    def open(cls, path: Path, bind: str) -> Ledger:
        _own_private_dir(path.parent)
        found = cls._read(path, bind)
        if found is None:
            if os.path.lexists(path):
                cls._move_aside(path)
            return cls(path, cls._create(path, bind, {}), {})
        done, torn = found
        # A line that called the model is final, a failed one too (asking it again re-rolls the measurement). Only a
        # line the open breaker kept from calling the model (`skipped`) is asked again.
        kept = {index: result for index, result in done.items() if result.route != "skipped"}
        if torn or len(kept) != len(done):
            cls._move_aside(path)  # the old file stays as evidence; the new one holds the finished lines only
            return cls(path, cls._create(path, bind, kept), kept)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        except OSError:
            raise OutError from None
        return cls(path, fd, done)

    def add(self, index: int, result: LineResult) -> None:
        _write_all(self._fd, _entry_line(index, result))
        self.done[index] = result

    def close(self) -> None:
        os.close(self._fd)


def run_set(es: EvalSet, evaluator: Evaluator, ledger: Ledger) -> list[LineResult]:
    """Every line once; a line the ledger already holds is not asked again."""
    results: list[LineResult] = []
    for index, row in enumerate(es.rows):
        result = ledger.done.get(index)
        if result is None:
            result = evaluator.line(row)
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
    warmup_tries: int,
) -> dict[str, Any]:
    """The closed artifact (counts, hashes, short words) of a finished run. The verdict is worked out by `release`."""
    judgments = dict.fromkeys(JUDGMENTS, 0)
    routes = dict.fromkeys(ROUTES, 0)
    code_richtig = gain = loss = 0
    for row, result in zip(es.rows, results, strict=True):
        expected = expect_token(row.expect)
        model_ok = judge(expected, result.got)
        code_ok = judge(expected, result.code_got)
        judgments[model_ok] += 1
        routes[result.route] += 1
        code_richtig += code_ok == "richtig"
        gain += model_ok == "richtig" and code_ok != "richtig"
        loss += code_ok == "richtig" and model_ok != "richtig"
    times = [r.ms for r in results]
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
        "n_llm": routes["llm"] + routes["llm_label"],
        "judgments": judgments,
        "routes": routes,
        "code_richtig": code_richtig,
        "gain": gain,
        "loss": loss,
        "p50_ms": percentile(times, 50),
        "p95_ms": percentile(times, 95),
        "max_ms": max(times, default=0),
        "warmup_tries": warmup_tries,
    }
    art["verdict"] = release.verdict(art)
    return art
