"""Leak check: stops a commit or PR that contains a listed personal term (python -m moss.leakcheck).

Only keyed hashes (HMAC-SHA256) of normalised terms are compared. The list of terms never enters the repo, a log or an
output; a term or digest is never printed. Content is read from git objects, never from the working tree.
Exit codes: 0 clean, 1 leak, 2 configuration / usage / git failure / any unexpected error (fail closed).
"""

import argparse
import contextlib
import hmac
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import unicodedata
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Final, Self

MAX_BLOB: Final = 1024 * 1024
MAX_RUN: Final = 4096
MAX_ENV_FILE: Final = 65536
GIT_TIMEOUT: Final = 600
CONFIG_MESSAGE: Final = "leak list unavailable"

_TOKEN: Final = re.compile(r"[^\W_]+")
_RUN: Final = re.compile(r"\d(?:[^\w]{0,3}\d)*")
_PHONE_TERM: Final = re.compile(r"[+\d][\d \-/().]*")
_HEX64: Final = re.compile(r"[0-9a-fA-F]{64}")
_OID: Final = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_RAW: Final = re.compile(r":(\d{6}) (\d{6}) ([0-9a-f]{40,64}) ([0-9a-f]{40,64}) ([A-Z])\d*")


class ConfigError(Exception):
    """The key or the hash list is missing or malformed. The message is a constant: no value ever enters it."""


class GitError(Exception):
    """git failed or printed something we cannot parse."""


# ---------------------------------------------------------------- folding, terms, candidates


def _fold_char(char: str) -> str:
    out: list[str] = []
    for part in unicodedata.normalize("NFKD", char):
        category = unicodedata.category(part)
        if category in ("Cf", "Mn"):
            continue
        if category == "Cc":
            out.append(" ")
        elif category == "Nd":
            out.append(str(unicodedata.digit(part)))
        else:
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
    return _fold_lines(text)[0]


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


def _read_env_file(path: str) -> dict[str, str]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ConfigError(CONFIG_MESSAGE) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ConfigError(CONFIG_MESSAGE)
        data = os.read(fd, MAX_ENV_FILE + 1)
    except OSError:
        raise ConfigError(CONFIG_MESSAGE) from None
    finally:
        os.close(fd)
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
        check=False,
    )
    if done.returncode != 0:
        raise GitError("git failed")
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
        self._timer = threading.Timer(GIT_TIMEOUT, self._proc.kill)
        self._timer.daemon = True
        self._timer.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._timer.cancel()
        if exc_type is not None:
            self._proc.kill()
        assert self._proc.stdin is not None  # noqa: S101
        with contextlib.suppress(OSError):
            self._proc.stdin.close()
        self._proc.wait()
        if exc_type is None and self._proc.returncode != 0:
            raise GitError("cat-file failed")

    def get(self, oid: str) -> tuple[str, bytes | None]:
        """(type, content). The content is None for an object over MAX_BLOB bytes (skipped, not kept)."""
        stdin, stdout = self._proc.stdin, self._proc.stdout
        assert stdin is not None and stdout is not None  # noqa: S101
        stdin.write(oid.encode() + b"\n")
        stdin.flush()
        parts = stdout.readline().split()
        if len(parts) != 3 or parts[0].decode("ascii", "replace") != oid or not parts[2].isdigit():
            raise GitError("cat-file failed")
        kind, size = parts[1].decode("ascii", "replace"), int(parts[2])
        data: bytes | None = None
        if size > MAX_BLOB:
            left = size + 1
            while left:
                chunk = stdout.read(min(left, 65536))
                if not chunk:
                    raise GitError("cat-file failed")
                left -= len(chunk)
        else:
            data = stdout.read(size)
            if len(data) != size or stdout.read(1) != b"\n":
                raise GitError("cat-file failed")
        return kind, data


def _raw_entries(data: bytes) -> list[tuple[str, str, str]]:
    """Parse `--raw -z --no-abbrev`: (mode, object id, path). Renames and copies yield both paths."""
    tokens = data.decode("utf-8", "replace").split("\0")
    entries: list[tuple[str, str, str]] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token:
            continue
        meta = _RAW.fullmatch(token)
        if meta is None:
            raise GitError("unparsable git output")
        old_mode, new_mode, old_oid, new_oid, status = meta.groups()
        paths = tokens[i : i + (2 if status in "RC" else 1)]
        i += len(paths)
        if len(paths) != (2 if status in "RC" else 1):
            raise GitError("unparsable git output")
        if status in "RC":
            entries.append((old_mode, old_oid, paths[0]))  # the source keeps its own object
        mode, oid = (old_mode, old_oid) if status == "D" else (new_mode, new_oid)
        entries.append((mode, oid, paths[-1]))
    return entries


# ---------------------------------------------------------------- scanning


def _safe(text: str) -> str:
    return "".join(c if c.isprintable() and c != "\\" else ascii(c)[1:-1] for c in text)


class _Scan:
    def __init__(self, key: bytes, hashes: frozenset[str]) -> None:
        self.key = key
        self.hashes = hashes
        self.hits: set[str] = set()
        self._paths: dict[str, bool] = {}

    def text(self, label: str, text: str) -> None:
        lines, long_run = _hit_lines(text, self.key, self.hashes)
        if lines:
            self.hits.add(f"leak: {label}")
        if long_run:
            self.hits.add(f"leak: {label} digit run too long")

    def path_hit(self, path: str) -> bool:
        if path not in self._paths:
            self._paths[path] = match(path, self.key, self.hashes)
        return self._paths[path]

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
        else:
            lines, long_run = _hit_lines(data.decode("utf-8", "replace"), self.key, self.hashes)
            self.hits.update(f"leak: {label}:{n}" for n in lines)
            if long_run:
                self.hits.add(f"leak: {label} digit run too long")


def _blobs(scan: _Scan, oids: list[str], names: dict[str, str]) -> None:
    with _Objects() as objects:
        for oid in oids:
            kind, data = objects.get(oid)
            if kind == "blob":
                scan.blob(scan.label(names[oid], oid) if oid in names else f"blob {oid[:12]}", data)


def _names(entries: list[tuple[str, str, str]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for _, oid, path in sorted(entries, key=lambda e: e[2]):
        names.setdefault(oid, path)
    return names


def scan_ci(key: bytes, hashes: frozenset[str], title: str) -> set[str]:
    scan = _Scan(key, hashes)
    # --raw instead of --name-only: it carries the blob id (for `path of <id>`) and the mode (gitlinks).
    raw = _git(["log", "-z", "--no-renames", "-m", "--root", "--raw", "--no-abbrev", "--format=", "HEAD"])
    entries = _raw_entries(raw)
    for mode, oid, path in entries:
        scan.entry(mode, oid, path)
    # --no-object-names: one object id per line, so a path with a newline cannot break the parse.
    listing = _git(["rev-list", "--objects", "--no-object-names", "HEAD"]).decode("ascii", "replace").split("\n")
    oids = [line for line in listing if line]
    if not all(_OID.fullmatch(oid) for oid in oids):
        raise GitError("unparsable git output")
    _blobs(scan, oids, _names(entries))
    fields = "%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B"
    for record in _git(["log", "-z", f"--format={fields}", "HEAD"]).decode("utf-8", "replace").split("\0"):
        if not record:
            continue
        parts = record.split("\x1f", 5)
        if len(parts) != 6 or not _OID.fullmatch(parts[0]):
            raise GitError("unparsable git output")
        sha, author, author_mail, committer, committer_mail, message = parts
        scan.text(f"commit {sha[:12]} message", message)
        scan.text(f"commit {sha[:12]} author", author)
        scan.text(f"commit {sha[:12]} author", author_mail)
        scan.text(f"commit {sha[:12]} committer", committer)
        scan.text(f"commit {sha[:12]} committer", committer_mail)
    refs = _git(["for-each-ref", "refs/tags", "--format=%(objectname)%00%(contents)%00"])
    tokens = refs.decode("utf-8", "replace").split("\0")
    if len(tokens) % 2 != 1:
        raise GitError("unparsable git output")
    for i in range(0, len(tokens) - 1, 2):
        sha = tokens[i].strip()
        if not _OID.fullmatch(sha):
            raise GitError("unparsable git output")
        scan.text(f"tag {sha[:12]}", tokens[i + 1])
    if title:
        scan.text("pr title", title)
    return scan.hits


def scan_staged(key: bytes, hashes: frozenset[str]) -> set[str]:
    scan = _Scan(key, hashes)
    entries = _raw_entries(_git(["diff", "--cached", "--raw", "-z", "--no-abbrev", "--diff-filter=ACMR"]))
    for mode, oid, path in entries:
        scan.entry(mode, oid, path)
    oids = sorted({oid for mode, oid, _ in entries if mode != "160000"})
    _blobs(scan, oids, _names(entries))
    return scan.hits


def scan_message(key: bytes, hashes: frozenset[str], message: bytes) -> set[str]:
    scan = _Scan(key, hashes)
    scan.text("commit message", message.decode("utf-8", "replace"))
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
        line = line.removesuffix("\r")
        if not line:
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
