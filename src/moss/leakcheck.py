"""Leak check: stops a commit or PR that contains a listed personal term (python -m moss.leakcheck).

Only keyed hashes (HMAC-SHA256) of normalised terms are compared. The list of terms never enters the repo, a log or an
output; a term or digest is never printed. Content is read from git objects, never from the working tree.
Exit codes: 0 clean, 1 leak, 2 configuration / usage / git failure / any unexpected error (fail closed).
"""

import argparse
import contextlib
import hashlib
import hmac
import itertools
import os
import re
import secrets
import stat
import subprocess
import sys
import unicodedata
from collections.abc import Iterator, Mapping
from functools import lru_cache
from pathlib import Path
from typing import IO, Final, Self, cast

MAX_BLOB: Final = 1024 * 1024
MAX_RUN: Final = 4096
MAX_ENV_FILE: Final = 65536
GIT_TIMEOUT: Final = 600
CONFIG_MESSAGE: Final = "leak list unavailable"

# SHA-256 of the exact content of public word lists. Their content is not searched: a hit prints a line number in the
# public CI log, and in a public list the line number is the word. Never a path: one changed byte and it is searched.
# The size and binary checks stay; the digit-run limit belongs to the search and does not apply.
# - Only lists from public sources and general knowledge, never from family data.
# - Add the hash (`shasum -a 256 FILE`, LF line ends) with the file name as a comment before the file is first staged.
# - Never remove or replace a hash, not even within a branch: CI reads all history. A test checks every earlier version.
# - A hit in such a file means its hash is missing or wrong: fix the hash, do not look for the word. If the hit is
#   already in a public CI log, see docs/leakcheck.md.
PUBLIC_BLOBS: Final[tuple[str, ...]] = (
    "fe9b932e37240fd67e66f40f5303df688d3a2a2b5abe317a45a43b8b9d895751",  # evals/filter_recipe.json
    "b9e1c97a2fcd55a501703fc4dbefb0a7e1a0c096d7ea19d44cbffeb2ec6d203f",  # evals/filter_set.jsonl
    "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499",  # src/moss/wordlists/cc0.txt
    "fcacc1d522ee529fc771dfb47bec59e9232888fbf53cb49b5728f7b48feeb0f3",  # src/moss/wordlists/cities.txt
    "13e20f263da3150b5c806e7913300f73ec109775930a80ff2d8bd3e7c4c2447d",  # src/moss/wordlists/extra.txt
    "6c6d1b39c21be2407b83425fda39bba9d4300e2c47ab9b04288448b1d4213297",  # src/moss/wordlists/removed.txt
    "95caa77b5525f0b575e73e723b2a5da52152669da73b2f2c84a4b148c57e4ccb",  # src/moss/wordlists/surnames.txt
    "b3f14095222463063f160bb3be570220595baefbae2f846f8f8e1538120ea04b",  # src/moss/wordlists/words-1.txt
    "d30a8c246c9ea18eff5099be886fe784d936f90f20957b03ff599b82685ac38a",  # src/moss/wordlists/words-2.txt
    "d16ccedf119354ac456e26a57cb2c91355f178b743a51b209379b37e9cacc0b5",  # src/moss/wordlists/words-3.txt
    "92eaa07f116130ce896c4f83c1208236dd8feb7d096ede73ebe51ee38772b89f",  # src/moss/wordlists/words-4.txt
    "3f402a76138479b7fe93b5963f018d8fba86fb71447081c717be9ddb7df3d86d",  # src/moss/wordlists/words-5.txt
    "6f5d775f58fca4323d34f287e2a58114d7c2c36f36e264318bab99c68d610089",  # src/moss/wordlists/words-6.txt
    "f62839d4caf3ff2a88943efb1ac4a81725d73a6ce72b99a829b33e8ff82bfe1f",  # src/moss/wordlists/words-7.txt
    "3830104714aa23f04821b1ec19ed853029d8e802f9057e53d5dc06f722fe8d51",  # src/moss/wordlists/words-8.txt
    "fa91078852868a3f0858e814d9a740c3bdbdcf692155d6be8a7f255566917cc5",  # src/moss/wordlists/words-9.txt
    "ebc404309e18fff40bb1d40b5e71c7e2e3c99f1664207a3c4bea9fe766ece897",  # src/moss/wordlists/cities.txt
    "2f000e3b9a27d7d9fb64b830be70b42449746256ee7c3da5c1e778dd8a8264ff",  # src/moss/wordlists/extra.txt
    "5f68627d9594485debfd18ab3e894a6d6cc0cea1e7755102308a612f05dd5696",  # src/moss/wordlists/removed.txt
    "458e183589a1fb29ef0a078e0c161d84418a01d1db691533542b3dbfdf1e9dac",  # src/moss/wordlists/cities.txt
    "5f7845900019d7e556c9f81b746290a4e9d3080d8e2964c2a12a99c61abd3564",  # src/moss/wordlists/extra.txt
    "7835c5d2ee2b3a527f40f13158dd5247f168842d5cf3fb710ba56bc5d2f0fcb8",  # src/moss/wordlists/removed.txt
    "ca4d8f542b9bb84720d2502b90353dfcfbd7e3ff165d465b346174e4ce9c9efe",  # src/moss/wordlists/surnames.txt
    "299a0be1280f64332bc8600ba675e09fd6a5cb94ad4a741b60d5d115e380405c",  # src/moss/wordlists/removed.txt
    "e74ad41b14c07371872e9d484050c27091b10093322857537e13feb9bdad17a0",  # src/moss/wordlists/extra.txt
    "9e3607465c953581c01e94d76e7fec22da96e88ffceb556057d216d91587bbca",  # src/moss/wordlists/surnames.txt
    "c51598c278babfa50d6e714f693aab9609e2c45ae693ad205cd1c54d5b4c64aa",  # src/moss/wordlists/extra.txt
    "c342158579590d3dcc04d889bf3a2a25dac002313f839b941f9fa5398f08b446",  # src/moss/wordlists/surnames.txt
    "22de88679fd5e034e68ff3ce60c5620af7f2f4d36b0f909d8f8adf5317ad99d6",  # src/moss/wordlists/extra.txt
    "02e0c4e6804aa86d803edb63ddfc16656343f52861c796272d275c3892edd94d",  # src/moss/wordlists/cities.txt
    "ddf80899eb5464d84f449590cf5e720ce378376bcbc31b912967bb0d2e41e2a0",  # src/moss/wordlists/removed.txt
    "622e5c860f163c97392b75282ea2e9ed492da369ae946cfd294f8adcc2ba5b26",  # src/moss/wordlists/surnames.txt
    "d530429cc2aae48cde8de66f5bd4d1aa36a4fb7edf3edfad3118887b6094fba1",  # src/moss/wordlists/cities.txt
    "b305ede23773ae212867476a7f69e6808f2123a01841b718b3d3136e83fa9a37",  # src/moss/wordlists/removed.txt
    "97f2ec714702cc3e36f2424b76f9c3568354bb13b654d7732e12d11bc26e044a",  # src/moss/wordlists/surnames.txt
    "b04af93238b448b56a7e9c46a7618b44b879fc0bf8f04dd7b5526b3bd2860b4f",  # src/moss/wordlists/gesundheit.txt
    "a7cf75237c52a8fae3f16bc4ff2d864194365e410e92df50e45a2b64954c75a4",  # src/moss/wordlists/gesundheit.txt
    "2a1410288c80f0553cd8cb03630e202e31ddd82399a62bbee76d8966416e6d13",  # src/moss/wordlists/gesundheit.txt
    "83e1278e4f91350cbc04ba9ee5520fef0a93196b8c788b09c19d77e72b19f796",  # src/moss/wordlists/gesundheit.txt
    "17b444538d234840389d2f2ecf46c7e9448539d1efe43e7df68342e0a14106b6",  # src/moss/wordlists/removed.txt
    "2fc9224511f77131a02cbf447df1dd8dfbe05e4946223016dc90cb5a1f81f03d",  # src/moss/wordlists/surnames.txt
    "7e63a1903f5c45793acad049beffb3e8d9a66c5a7d0ca42d28e7e99ab065b18c",  # src/moss/wordlists/removed.txt
    "92bb29d02684d2a2c15dfe25bc9724e8af35fe5c533f5877dc8c86c9d14fccc5",  # src/moss/wordlists/gesundheit.txt
    "04f8972b58248d2bf2d3ea381d8c06a0e3ae53a1648031458f2fde2fe5d485f8",  # src/moss/wordlists/gesundheit.txt
    "699b2edf9d437a65d750eb0745e22d1195dfe3dbe8b4cc5bbc326874c474e67e",  # src/moss/wordlists/gesundheit.txt
    "8760d34fcdf0fe346a6f0a0ee588c4d52d42cdf73924ba4551341357f20813b2",  # src/moss/wordlists/gesundheit-paare.txt
    "b740e6ec5097cff2ac413ce4808aac1e449744a21a3e8dd5dec8a51dd07317ad",  # src/moss/wordlists/gesundheit.txt
    "f265cac468df6ae8a03e4fc122c8b4e8d9f5fc780621a5e1fe82b64c69b25284",  # src/moss/wordlists/gesundheit-paare.txt
    "2d4fae2920ea7a3364b6c0d4b381d3e0380765eec2821e5a03054c07b3fcbd47",  # src/moss/wordlists/gesundheit.txt
    "ba6d44932d1f47a9b95abc989dc8cb32ec138515d7fbeb0eb6962f5a259be53b",  # src/moss/wordlists/gesundheit-paare.txt
    "763d2b925da197f7c3f5473f9d9e59fce7311b3f958eb9e8ec59f4958a9ea3fc",  # src/moss/wordlists/gesundheit.txt
    "9eb8fd5c92186495a59afd9a77ce40a6466b3395661107e3997fcffc1c481874",  # src/moss/wordlists/gesundheit-paare.txt
    "648ab6383eb68a2760e87c1cbbf02d6f03486a2d21842cf32c29fd7685755b87",  # src/moss/wordlists/gesundheit-paare.txt
    "cbcd848af5198bb48697dfda3bc8b05bb258449e8697372cd5dfd30bee00476b",  # src/moss/wordlists/extra.txt
    "cf62e6ca44048afa26d787f7df6f20334fdbf8586fef61891daac49e4c2a53d4",  # src/moss/wordlists/extra.txt
    "b6c47b79ca9d17379cd6cce0235257fc5eac040ab387ec3c249d9c8982c5790d",  # src/moss/wordlists/extra.txt
    "bbaf147c3c6b7af893a7a474e07a283af64d1a4c77613024f0163a9d7cdc5f68",  # src/moss/wordlists/extra.txt
)

_TOKEN: Final = re.compile(r"[^\W_]+")
_RUN: Final = re.compile(r"\d(?:[^\w]{0,3}\d)*")
_PHONE_TERM: Final = re.compile(r"[+\d][\d \-/().]*")
_HEX64: Final = re.compile(r"[0-9a-fA-F]{64}")
_OID_PATTERN: Final = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_OID: Final = re.compile(_OID_PATTERN)
_RAW: Final = re.compile(rf":(\d{{6}}) (\d{{6}}) ({_OID_PATTERN}) ({_OID_PATTERN}) ([A-Z])\d*")


class ConfigError(Exception):
    """The key or the hash list is missing or malformed. The message is a constant: no value ever enters it."""


class GitError(Exception):
    """git failed or printed something we cannot parse. Carries no message: main prints a constant."""


def _text(data: bytes) -> str:
    """Bytes as text. Invalid UTF-8 becomes U+FFFD (R-0g-4: other encodings are not caught)."""
    return data.decode("utf-8", "replace")


# ---------------------------------------------------------------- folding, terms, candidates


@lru_cache(maxsize=4096)  # only single characters are kept, no text
def _fold_char(char: str) -> str:
    out: list[str] = []
    for part in unicodedata.normalize("NFKD", char):
        category = unicodedata.category(part)
        if category == "Cc":
            out.append(" ")
        elif category == "Nd":
            out.append(str(unicodedata.digit(part)))
        elif category not in ("Cf", "Mn"):
            out.append(part.casefold())
    return "".join(out)


def _fold_lines(text: str) -> tuple[str, list[int]]:
    """Folded text and, for every folded character, the 1-based line of the original character."""
    folded: list[str] = []
    lines: list[int] = []
    line = 1
    for char in text:
        part = _fold_char(char)
        folded.append(part)
        lines.extend([line] * len(part))
        if char == "\n":
            line += 1
    return "".join(folded), lines


def fold(text: str) -> str:
    return "".join(map(_fold_char, text))


def normalize_term(term: str) -> str:
    folded = fold(term)
    digits = re.sub(r"\D", "", folded)
    if _PHONE_TERM.fullmatch(folded) and len(digits) >= 7:
        digits = digits.lstrip("0")
        if digits.startswith("49"):
            digits = digits[2:].lstrip("0")
        if 7 <= len(digits) <= 15:
            return digits
        raise ValueError("term invalid")
    tokens = _TOKEN.findall(folded)
    if 1 <= len(tokens) <= 3:
        return " ".join(tokens)
    raise ValueError("term invalid")


def _runs(text: str) -> Iterator[tuple[str, list[int]]]:
    """Digit runs: any digits joined by 1-3 non-word characters. Yields the digit string and its positions."""
    for run in _RUN.finditer(text):
        where = [run.start() + m.start() for m in re.finditer(r"\d", run.group())]
        yield "".join(text[i] for i in where), where


def has_long_run(text: str) -> bool:
    """True if a digit run is too long to expand (see candidates)."""
    return any(len(digits) > MAX_RUN for digits, _ in _runs(text))


def _positions(text: str) -> Iterator[tuple[int, str]]:
    tokens = list(_TOKEN.finditer(text))
    for i, token in enumerate(tokens):
        for size in (1, 2, 3):
            window = tokens[i : i + size]
            if len(window) == size:
                yield token.start(), " ".join(t.group() for t in window)
    for digits, where in _runs(text):
        if len(digits) > MAX_RUN:
            continue
        for size in range(7, 16):
            for start in range(len(digits) - size + 1):
                yield where[start], digits[start : start + size]


def candidates(text: str) -> Iterator[str]:
    """Lazy candidates of already folded text: 1-3 token windows and 7-15 digit substrings of each digit run."""
    return (candidate for _, candidate in _positions(text))


def digest(key: bytes, s: str) -> str:
    return hmac.new(key, s.encode(), "sha256").hexdigest()


def match(text: str, key: bytes, hashes: frozenset[str]) -> bool:
    return any(digest(key, c) in hashes for c in candidates(fold(text)))


def _hit_lines(text: str, key: bytes, hashes: frozenset[str]) -> tuple[set[int], bool]:
    folded, lines = _fold_lines(text)
    hits = {lines[pos] for pos, c in _positions(folded) if digest(key, c) in hashes}
    return hits, has_long_run(folded)


# ---------------------------------------------------------------- configuration


def _no_follow(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


def _read_env_file(path: str) -> dict[str, str]:
    try:
        with open(path, "rb", opener=_no_follow) as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ConfigError(CONFIG_MESSAGE)
            data = handle.read(MAX_ENV_FILE + 1)
    except OSError:
        raise ConfigError(CONFIG_MESSAGE) from None
    if len(data) > MAX_ENV_FILE:
        raise ConfigError(CONFIG_MESSAGE)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigError(CONFIG_MESSAGE) from None
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or name in values:
            raise ConfigError(CONFIG_MESSAGE)
        values[name] = value.strip()
    return values


def _values(env: Mapping[str, str], env_file: str | None) -> Mapping[str, str]:
    return env if env_file is None else _read_env_file(env_file)


def _key(values: Mapping[str, str]) -> bytes:
    value = values.get("MOSS_LEAK_KEY")
    if value is None or not _HEX64.fullmatch(value):
        raise ConfigError(CONFIG_MESSAGE)
    return bytes.fromhex(value)


def load_key(env: Mapping[str, str], env_file: str | None = None) -> bytes:
    return _key(_values(env, env_file))


def load_config(env: Mapping[str, str], env_file: str | None = None) -> tuple[bytes, frozenset[str]]:
    values = _values(env, env_file)
    key = _key(values)
    raw = values.get("MOSS_LEAK_HASHES")
    parts = [p for p in re.split(r"[\s,]+", raw) if p] if raw is not None else []
    if not parts or not all(_HEX64.fullmatch(p) for p in parts):
        raise ConfigError(CONFIG_MESSAGE)
    return key, frozenset(p.lower() for p in parts)


# ---------------------------------------------------------------- git reading


def _git(args: list[str]) -> bytes:
    done = subprocess.run(  # noqa: S603 - argv list, fixed git subcommands
        ["git", *args],  # noqa: S607 - git from PATH is the documented dependency
        capture_output=True,
        timeout=GIT_TIMEOUT,
    )
    if done.returncode != 0:
        raise GitError()
    return done.stdout


class _Objects:
    """One `git cat-file --batch` process, asked one object at a time (request and answer in lock step)."""

    def __enter__(self) -> Self:
        self._proc = subprocess.Popen(  # noqa: S603 - argv list, fixed git subcommand
            ["git", "cat-file", "--batch"],  # noqa: S607 - git from PATH is the documented dependency
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._stdin = cast(IO[bytes], self._proc.stdin)
        self._stdout = cast(IO[bytes], self._proc.stdout)
        return self

    def __exit__(self, *exc: object) -> None:
        with contextlib.suppress(OSError):
            self._stdin.close()
        self._proc.wait()
        if self._proc.returncode != 0:
            raise GitError()

    def get(self, oid: str) -> tuple[bytes, bytes | None]:
        """(type, content). The content is None for an object over MAX_BLOB bytes."""
        self._stdin.write(oid.encode() + b"\n")
        self._stdin.flush()
        name, kind, size = self._stdout.readline().split()  # a `missing` answer has two words: ValueError
        if name != oid.encode():
            raise GitError()
        data = self._stdout.read(int(size))
        if self._stdout.read(1) != b"\n":  # also catches a short read: it only happens at end of output
            raise GitError()
        return kind, (None if len(data) > MAX_BLOB else data)


def _raw_entries(data: bytes) -> list[tuple[str, str, str]]:
    """Parse `--raw -z --no-abbrev`: (mode, object id, path). Renames and copies yield both paths."""
    text = _text(data).removesuffix("\0")
    tokens = iter(text.split("\0") if text else [])
    entries: list[tuple[str, str, str]] = []
    for token in tokens:
        meta = _RAW.fullmatch(token)
        if meta is None:
            raise GitError()
        old_mode, new_mode, old_oid, new_oid, status = meta.groups()
        count = 2 if status in "RC" else 1
        paths = list(itertools.islice(tokens, count))
        if len(paths) != count:
            raise GitError()
        if count == 2:
            entries.append((old_mode, old_oid, paths[0]))  # the source keeps its own object
        mode, oid = (old_mode, old_oid) if status == "D" else (new_mode, new_oid)
        entries.append((mode, oid, paths[-1]))
    return entries


# ---------------------------------------------------------------- scanning


def _safe(text: str) -> str:
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


class _Scan:
    def __init__(self, key: bytes, hashes: frozenset[str]) -> None:
        self.key = key
        self.hashes = hashes
        self.hits: set[str] = set()

    def text(self, label: str, text: str) -> None:
        lines, long_run = _hit_lines(text, self.key, self.hashes)
        if lines:
            self.hits.add(f"leak: {label}")
        if long_run:
            self.hits.add(f"leak: {label} digit run too long")

    def path_hit(self, path: str) -> bool:
        return match(path, self.key, self.hashes)

    def label(self, path: str, oid: str) -> str:
        """The path, or `path of <id>` when the path itself holds a term (the path is then never printed)."""
        return f"path of {oid[:12]}" if self.path_hit(path) else _safe(path)

    def entry(self, mode: str, oid: str, path: str) -> None:
        label = self.label(path, oid)
        if self.path_hit(path):
            self.hits.add(f"leak: {label}")
        if mode == "160000":
            self.hits.add(f"leak: {label} submodule")

    def blob(self, label: str, data: bytes | None) -> None:
        if data is None:
            self.hits.add(f"leak: {label} too large")
        elif b"\0" in data:
            self.hits.add(f"leak: {label} binary")
        elif hashlib.sha256(data).hexdigest() not in PUBLIC_BLOBS:
            lines, long_run = _hit_lines(_text(data), self.key, self.hashes)
            self.hits.update(f"leak: {label}:{n}" for n in lines)
            if long_run:
                self.hits.add(f"leak: {label} digit run too long")


def _blobs(scan: _Scan, oids: list[str], names: dict[str, str]) -> None:
    with _Objects() as objects:
        for oid in oids:
            kind, data = objects.get(oid)
            if kind == b"blob":
                scan.blob(scan.label(names[oid], oid), data)  # a blob without a path in the log: KeyError, rc 2


def _names(entries: list[tuple[str, str, str]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for _, oid, path in sorted(entries, key=lambda e: e[2]):
        names.setdefault(oid, path)
    return names


def scan_ci(key: bytes, hashes: frozenset[str], title: str) -> set[str]:
    scan = _Scan(key, hashes)
    # --raw instead of --name-only: it carries the blob id (for `path of <id>`) and the mode (gitlinks).
    raw = _git(["log", "-z", "-m", "--root", "--raw", "--no-abbrev", "--format=", "HEAD"])
    entries = _raw_entries(raw)
    for mode, oid, path in entries:
        scan.entry(mode, oid, path)
    # --no-object-names: one object id per line, so a path with a newline cannot break the parse.
    oids = _text(_git(["rev-list", "--objects", "--no-object-names", "HEAD"])).split()
    _blobs(scan, oids, _names(entries))
    fields = "%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B"
    log = _text(_git(["log", "-z", f"--format={fields}", "HEAD"])).removesuffix("\0")
    for record in log.split("\0"):
        sha, author, author_mail, committer, committer_mail, message = record.split("\x1f", 5)
        scan.text(f"commit {sha[:12]} message", message)
        for who in (author, author_mail):
            scan.text(f"commit {sha[:12]} author", who)
        for who in (committer, committer_mail):
            scan.text(f"commit {sha[:12]} committer", who)
    refs = _git(["for-each-ref", "refs/tags", "--format=%(objectname)%00%(contents)%00"])
    tokens = _text(refs).split("\0")
    for sha, contents in zip(tokens[0::2], tokens[1::2], strict=False):
        sha = sha.strip()
        if not _OID.fullmatch(sha):
            raise GitError()
        scan.text(f"tag {sha[:12]}", contents)
    scan.text("pr title", title)
    return scan.hits


def scan_staged(key: bytes, hashes: frozenset[str]) -> set[str]:
    scan = _Scan(key, hashes)
    entries = _raw_entries(_git(["diff", "--cached", "--raw", "-z", "--no-abbrev", "--diff-filter=ACMRT"]))
    for mode, oid, path in entries:
        scan.entry(mode, oid, path)
    oids = list({oid for mode, oid, _ in entries if mode != "160000"})
    _blobs(scan, oids, _names(entries))
    return scan.hits


def scan_message(key: bytes, hashes: frozenset[str], message: bytes) -> set[str]:
    scan = _Scan(key, hashes)
    scan.text("commit message", _text(message))
    return scan.hits


# ---------------------------------------------------------------- command line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-leakcheck")
    sub = parser.add_subparsers(dest="command", required=True)
    env_file = argparse.ArgumentParser(add_help=False)
    env_file.add_argument("--env-file")
    sub.add_parser("ci", parents=[env_file])
    sub.add_parser("staged", parents=[env_file])
    sub.add_parser("msg", parents=[env_file]).add_argument("file")
    sub.add_parser("hash", parents=[env_file])
    sub.add_parser("new-key")
    return parser


def _hash_terms(key: bytes, data: bytes) -> int:
    digests: set[str] = set()
    for number, line in enumerate(data.decode("utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            digests.add(digest(key, normalize_term(line)))
        except ValueError:
            print(f"moss-leakcheck: term invalid on line {number}", file=sys.stderr)
            return 2
    sys.stdout.write("".join(f"{d}\n" for d in sorted(digests)))
    return 0


def _run(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    if args.command == "new-key":
        print(secrets.token_hex(32))
        return 0
    if args.command == "hash":
        return _hash_terms(load_key(env, args.env_file), sys.stdin.buffer.read())
    key, hashes = load_config(env, args.env_file)
    if args.command == "ci":
        hits = scan_ci(key, hashes, env.get("MOSS_PR_TITLE", ""))
    elif args.command == "staged":
        hits = scan_staged(key, hashes)
    else:
        hits = scan_message(key, hashes, Path(args.file).read_bytes())
    for hit in sorted(hits):
        print(hit, file=sys.stderr)
    return 1 if hits else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _run(args, os.environ)
    except ConfigError:
        print(f"moss-leakcheck: {CONFIG_MESSAGE}", file=sys.stderr)
        return 2
    except Exception:
        print("moss-leakcheck: check failed", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
