"""The set lock and the git calls of the eval (part 1e-1). Stdlib only; it imports nothing of moss.

A set file counts as the synthetic set only if its bytes are exactly the bytes of `HEAD` and of `origin/main`. The file
is read once; those same bytes are compared and returned. Every refusal is a fixed word, never a path or a value.
"""

import os
import stat
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

GIT: Final = "/usr/bin/git"
SET_RELPATH: Final = "evals/synthetic.jsonl"
MAX_SET_BYTES: Final = 262144
MAX_GIT_OUTPUT: Final = 2 * MAX_SET_BYTES
GIT_TIMEOUT: Final = 60
REASONS: Final = ("unreadable", "not_regular", "too_big", "untracked", "dirty", "not_on_main", "git_failed")

GitRunner = Callable[[Sequence[str]], bytes]


class SetLockError(Exception):
    """The set cannot be trusted. `reason` is one of `REASONS`; the text never carries a path or a value."""

    def __init__(self, reason: str) -> None:
        if reason not in REASONS:
            raise ValueError("unknown reason")
        super().__init__(reason)
        self.reason = reason


class GitExit(SetLockError):
    """Git ran and exited non-zero (for a blob: the object does not exist)."""

    def __init__(self) -> None:
        super().__init__("git_failed")


def read_file_once(path: Path, cap: int = MAX_SET_BYTES) -> bytes:
    """The bytes of one regular file, read once: no link followed, no pipe waited for, at most `cap` bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise SetLockError("unreadable") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise SetLockError("not_regular")
        if info.st_size > cap:
            raise SetLockError("too_big")
        data = b""
        while len(data) <= cap:
            chunk = os.read(fd, cap + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError:
        raise SetLockError("unreadable") from None
    finally:
        os.close(fd)
    if len(data) > cap:
        raise SetLockError("too_big")
    return data


def run_git(repo: Path, args: Sequence[str]) -> bytes:
    """One git call: fixed argv, no shell, the repository as working directory, an explicit environment.

    Git still reads the repository's own `.git/config` and runs what it names (a `filter.*.clean` command, say): the
    repository is trusted as the same user's own. The system config is off, `core.fsmonitor` is forced off.
    """
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": os.environ.get("HOME", "/"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    try:
        done = subprocess.run(
            [GIT, "-c", "core.fsmonitor=false", *args],
            cwd=repo,
            env=env,
            shell=False,
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        raise SetLockError("git_failed") from None
    if done.returncode != 0:
        raise GitExit
    if len(done.stdout) > MAX_GIT_OUTPUT:
        raise SetLockError("git_failed")
    return done.stdout


def _blob(git: GitRunner, ref: str, missing: str) -> bytes:
    """The blob of the set at `ref`; git answering "no such object" (a non-zero exit) is `missing`."""
    try:
        return git(["cat-file", "blob", f"{ref}:{SET_RELPATH}"])
    except GitExit:
        raise SetLockError(missing) from None


def locked_set(repo: Path, git: GitRunner | None = None) -> bytes:
    """The bytes of `evals/synthetic.jsonl` if they equal `HEAD` and `origin/main`; else a `SetLockError`."""
    runner: GitRunner = git if git is not None else (lambda args: run_git(repo, args))
    raw = read_file_once(repo / SET_RELPATH)
    if _blob(runner, "HEAD", "untracked") != raw:
        raise SetLockError("dirty")
    if _blob(runner, "refs/remotes/origin/main", "not_on_main") != raw:
        raise SetLockError("not_on_main")
    return raw


def tree_dirty(repo: Path, git: GitRunner | None = None) -> bool:
    """Information only (an assume-unchanged file hides a change): does git see a change in the working tree?

    Like every call of `run_git`, it runs the repo-local config (`filter.*.clean` and the like): same-user trust.
    """
    runner: GitRunner = git if git is not None else (lambda args: run_git(repo, args))
    return bool(runner(["status", "--porcelain=v1", "-z", "--untracked-files=all"]))


def head_commit(repo: Path, git: GitRunner | None = None) -> str:
    """The 40 hex characters of `HEAD`, or "unknown" (information only: a squash merge makes it unreachable)."""
    runner: GitRunner = git if git is not None else (lambda args: run_git(repo, args))
    try:
        text = runner(["rev-parse", "HEAD"]).decode("ascii").strip()
    except SetLockError, UnicodeDecodeError:
        return "unknown"
    return text if len(text) == 40 and set(text) <= set("0123456789abcdef") else "unknown"
