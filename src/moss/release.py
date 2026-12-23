"""The release check of part 1e: does an eval artifact allow the language model to be used?

Pure: stdlib only, no model, no network, no process, no environment, no store. `check` reads the bytes of one artifact
and returns a `Release` or a `Refused` with a fixed reason; it never raises, and the reason carries no value of the
artifact. The thresholds are constants of this file: the artifact has no field for them, and the verdict is worked out
here again from the counts, never read from the artifact. Nothing calls `check` until moss gets its
switch for Claude (part V4c); the hash of the eval code that judges is a constant (`JUDGE_SHA256`) the artifact must
carry.
"""

import _imp
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

SCHEMA_VERSION: Final = 1
MAX_ARTIFACT: Final = 65536
MAX_COUNT: Final = 10_000
MAX_MS: Final = 600_000
MAX_JSON_DIGITS: Final = 9
MAX_WARMUP: Final = 3

# owner decision 2026-12-17 (F2): fixed in the code, no option and no environment variable moves them
THRESHOLDS: Final[Mapping[str, int]] = MappingProxyType(
    {
        "n_min": 30,
        "dangerous_max": 0,
        "correct_pct": 90,
        "llm_pct": 80,
        "unusable_pct_max": 10,
        "loss_max": 0,
        "gain_pct": 5,
        "p95_ms_max": 20000,
    }
)
# owner decision 2026-12-17 (F7): a synthetic artifact releases for now; the parents' run of part 1e-4 replaces it
ALLOWED_SET_KINDS: Final = frozenset({"synthetic", "private"})
SET_KINDS: Final = (
    "synthetic",
    "private",
    "other",
)  # the words an artifact may carry; only `ALLOWED_SET_KINDS` release

# owner decision 2026-12-18 (R-1e-9): the hash of the eval code that judged (the three files of the eval, as the
# judge hash of the eval runner computes it). `check` only compares the field of the artifact to this constant (the
# image holds none of that code); a test binds the constant to the live hash, so a changed judge fails CI until the
# constant is bumped, and bumping it means a new eval run.
JUDGE_SHA256: Final = "a48e1f19c1e128c8702b1a0718e9c741634b0716ed8780f354527b9624a0d01b"

JUDGMENT_KEYS: Final = ("richtig", "sicher_falsch", "gefaehrlich_falsch", "fehler")
ROUTE_KEYS: Final = ("help", "special", "skipped", "failed", "llm_ungrounded", "llm_label", "llm", "fallback", "code")
FIELDS: Final = (
    "schema_version",
    "commit",
    "model",
    "prompt_hash",
    "src_sha256",
    "judge_sha256",
    "set_sha256",
    "set_kind",
    "code_only",
    "n",
    "n_distinct",
    "n_llm",
    "judgments",
    "routes",
    "code_richtig",
    "gain",
    "loss",
    "p50_ms",
    "p95_ms",
    "max_ms",
    "warmup_tries",
    "verdict",
)
VERDICTS: Final = ("pass", "fail")
REASONS: Final = ("size", "encoding", "json", "schema", "model", "prompt", "source", "judge", "inconsistent", "verdict")

_HEX: Final = frozenset("0123456789abcdef")
_COUNT_FIELDS: Final = ("n", "n_distinct", "n_llm", "code_richtig", "gain", "loss")
_MS_FIELDS: Final = ("p50_ms", "p95_ms", "max_ms")
_BOM: Final = b"\xef\xbb\xbf"


class ArtifactError(Exception):
    """An artifact or a source tree could not be read. The message is fixed: it never carries a path or a value."""

    def __init__(self) -> None:
        super().__init__("artifact unreadable")


class _Refuse(Exception):
    """Internal control flow of `check`: a refusal with its fixed reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Release:
    """A valid artifact: what the release is bound to."""

    model: str
    prompt_hash: str
    src_sha256: str
    set_kind: str
    n: int


@dataclass(frozen=True)
class Refused:
    reason: str

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown reason")


def read_artifact(path: Path | str) -> bytes:
    """The bytes of one regular file of at most `MAX_ARTIFACT` bytes (no link, no pipe, no device, read once)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ArtifactError from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARTIFACT:
            raise ArtifactError
        data = b""
        while len(data) <= MAX_ARTIFACT:
            chunk = os.read(fd, MAX_ARTIFACT + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError:
        raise ArtifactError from None
    finally:
        os.close(fd)
    if len(data) > MAX_ARTIFACT:
        raise ArtifactError
    return data


def _loads(raw: bytes) -> object:
    """JSON from strict UTF-8 with no duplicate key, no constant, no float, no number above nine digits."""
    if len(raw) > MAX_ARTIFACT:
        raise _Refuse("size")
    if raw.startswith(_BOM):
        raise _Refuse("encoding")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Refuse("encoding") from None

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate key")
        return result

    def constant(name: str) -> object:
        raise ValueError("constant")

    def integer(digits: str) -> int:
        if digits.startswith("-") or len(digits) > MAX_JSON_DIGITS:
            raise ValueError("number")  # a negative number has no place in an artifact; `-0` is one of them
        return int(digits)

    def real(digits: str) -> float:
        raise ValueError("float")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_int=integer, parse_float=real)
    except ValueError, RecursionError:
        raise _Refuse("json") from None


def strict_loads(raw: bytes) -> object:
    """The strict reader on its own (the parity test compares it with the reader of the adapter)."""
    try:
        return _loads(raw)
    except _Refuse:
        raise ArtifactError from None


def _is_count(value: object, high: int = MAX_COUNT) -> bool:
    return type(value) is int and 0 <= value <= high


def _is_hex(value: object, size: int) -> bool:
    return isinstance(value, str) and len(value) == size and set(value) <= _HEX


def _closed_counts(value: object, keys: tuple[str, ...]) -> bool:
    return isinstance(value, dict) and set(value) == set(keys) and all(_is_count(value[k]) for k in keys)


def _shape(art: object) -> dict[str, Any]:
    """The closed schema: exactly these fields, with these types and bounds. Raises `_Refuse("schema")`."""
    if not isinstance(art, dict) or set(art) != set(FIELDS):
        raise _Refuse("schema")
    good = (
        art["schema_version"] == SCHEMA_VERSION
        and type(art["schema_version"]) is int
        and (art["commit"] == "unknown" or _is_hex(art["commit"], 40))
        and isinstance(art["model"], str)
        and _is_hex(art["prompt_hash"], 64)
        and _is_hex(art["src_sha256"], 64)
        and _is_hex(art["judge_sha256"], 64)
        and _is_hex(art["set_sha256"], 64)
        and art["set_kind"] in SET_KINDS
        and isinstance(art["code_only"], bool)
        and all(_is_count(art[k]) for k in _COUNT_FIELDS)
        and all(_is_count(art[k], MAX_MS) for k in _MS_FIELDS)
        and _is_count(art["warmup_tries"], MAX_WARMUP)
        and _closed_counts(art["judgments"], JUDGMENT_KEYS)
        and _closed_counts(art["routes"], ROUTE_KEYS)
        and art["verdict"] in VERDICTS
    )
    if not good:
        raise _Refuse("schema")
    return art


def _consistent(art: Mapping[str, Any]) -> bool:
    n, routes = art["n"], art["routes"]
    return (
        sum(art["judgments"].values()) == n
        and sum(routes.values()) == n
        and routes["skipped"] == 0
        and art["judgments"]["richtig"] == art["code_richtig"] - art["loss"] + art["gain"]
        and art["n_llm"] == routes["llm"] + routes["llm_label"]
        and 0 < art["n_llm"] <= n
        and art["n_distinct"] <= n
        and art["code_richtig"] <= n
        and art["gain"] <= n
        and art["loss"] <= n
        and art["p50_ms"] <= art["p95_ms"] <= art["max_ms"]
        and 1 <= art["warmup_tries"]
    )


def rule_failures(art: Mapping[str, Any]) -> tuple[str, ...]:
    """The names of the rules the counts of `art` break (an empty tuple: the model may be used). Integers only."""
    n, judged, routes, limit = art["n"], art["judgments"], art["routes"], THRESHOLDS
    rules = (
        ("n_min", n >= limit["n_min"]),
        ("dangerous", judged["gefaehrlich_falsch"] <= limit["dangerous_max"]),
        ("correct", judged["richtig"] * 100 >= limit["correct_pct"] * n),
        ("llm", art["n_llm"] * 100 >= limit["llm_pct"] * n),
        ("unusable", (routes["llm_ungrounded"] + routes["failed"]) * 100 <= limit["unusable_pct_max"] * n),
        ("loss", art["loss"] <= limit["loss_max"]),
        ("gain", art["gain"] * 100 >= limit["gain_pct"] * n),
        ("p95", art["p95_ms"] <= limit["p95_ms_max"]),
        ("distinct", art["n_distinct"] == n),
        ("code_only", art["code_only"] is False),
        ("set_kind", art["set_kind"] in ALLOWED_SET_KINDS),
    )
    return tuple(name for name, ok in rules if not ok)


def verdict(art: Mapping[str, Any]) -> str:
    return "fail" if rule_failures(art) else "pass"


def _check(raw: bytes, model: str, prompt_hash: str, src_sha256: str) -> Release:
    art = _shape(_loads(raw))
    if art["model"] != model:
        raise _Refuse("model")
    if art["prompt_hash"] != prompt_hash:
        raise _Refuse("prompt")
    if art["src_sha256"] != src_sha256:
        raise _Refuse("source")
    if art["judge_sha256"] != JUDGE_SHA256:
        raise _Refuse("judge")
    if not _consistent(art):
        raise _Refuse("inconsistent")
    computed = verdict(art)
    if computed != "pass":
        raise _Refuse("verdict")
    if art["verdict"] != computed:
        raise _Refuse("inconsistent")
    return Release(art["model"], art["prompt_hash"], art["src_sha256"], art["set_kind"], art["n"])


def check(raw: bytes, model: str, prompt_hash: str, src_sha256: str) -> Release | Refused:
    """The one decision: a `Release` for a valid artifact bound to this model, prompt and source; else a `Refused`."""
    try:
        return _check(raw, model, prompt_hash, src_sha256)
    except _Refuse as refusal:
        return Refused(refusal.reason)
    except Exception:
        return Refused("schema")


# What Python imports in place of a source file: a compiled module, a bytecode file without its source (the suffixes
# of `importlib.machinery.all_suffixes()` but `.py`; this module may not import `importlib`, a test pins the two lists
# together) and a `.pth` file (run by `site` at start).
NOT_SOURCE_SUFFIXES: Final = (*_imp.extension_suffixes(), ".pyc", ".pth")


def src_sha256(root: Path | None = None) -> str:
    """SHA-256 over every `*.py` file below `root` (default: the `moss` package), sorted by relative name.

    Each file contributes its name, its length and its bytes. A link anywhere below `root` (a folder, a file, of any
    name) stops the hash: the walk follows none, so no file outside `root` can be part of the code that is measured.
    A file Python could import in place of source (`importlib.machinery.all_suffixes()` but `.py`: a compiled
    module, a `.pyc` beside its module) and any `*.pth` stop the hash too. A `__pycache__` folder is not looked into
    (a pyc there is checked against its source by Python; one made to skip that check is a deliberate act of the
    same user) and other files (`.txt`, `.json`) are not part of the hash.
    """
    base = (Path(__file__).resolve().parent if root is None else Path(root)).resolve()
    digest = hashlib.sha256()
    names: list[str] = []
    for folder, subfolders, files in os.walk(base, followlinks=False, onerror=_walk_failed):
        if any(os.path.islink(os.path.join(folder, entry)) for entry in (*subfolders, *files)):
            raise ArtifactError
        if any(entry.endswith(NOT_SOURCE_SUFFIXES) for entry in files):
            raise ArtifactError
        names += [
            Path(folder, entry).relative_to(base).as_posix() for entry in (*files, *subfolders) if entry.endswith(".py")
        ]
        subfolders[:] = [entry for entry in subfolders if entry != "__pycache__"]
    for name in sorted(names):
        path = (base / name).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise ArtifactError
        try:
            data = path.read_bytes()
        except OSError:
            raise ArtifactError from None
        try:
            encoded = name.encode("utf-8")
        except UnicodeEncodeError:
            raise ArtifactError from None
        digest.update(encoded + b"\0" + str(len(data)).encode("ascii") + b"\0" + data)
    return digest.hexdigest()


def _walk_failed(error: OSError) -> None:
    raise ArtifactError
