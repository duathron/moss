"""Helpers for the leakcheck tests: throw-away git repos with their own HOME, synthetic terms, a test-only key."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from moss.leakcheck import digest, normalize_term

KEY = "ab" * 32
KEY_BYTES = bytes.fromhex(KEY)
TERM = "erika musterfrau"
PHONE = "+49 151 000-0000"
TERMS = (TERM, PHONE)
HASHES = sorted(digest(KEY_BYTES, normalize_term(t)) for t in TERMS)
WORDS = ["erika", "musterfrau", "1510000000"]
FORBIDDEN = [*WORDS, *HASHES, KEY]
SECRET_ENV = {"MOSS_LEAK_KEY": KEY, "MOSS_LEAK_HASHES": " ".join(HASHES)}
PY = [sys.executable, "-m", "moss.leakcheck"]


def base_env(home: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "author@example.invalid",
        "GIT_COMMITTER_NAME": "Test Committer",
        "GIT_COMMITTER_EMAIL": "committer@example.invalid",
    }
    if "PYTHONPATH" in os.environ:  # the mutation sweep points the subprocesses at its mutated copy
        env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return env


class Repo:
    def __init__(self, root: Path, object_format: str = "sha1", like: Path | None = None) -> None:
        """A new repository, or a copy of the one that another `Repo` has made at `like`."""
        self.root = root / "repo"
        self.home = root / "home"
        self.home.mkdir()
        self.env = base_env(self.home)
        if like is not None:
            shutil.copytree(like / "repo", self.root)
            return
        self.root.mkdir()
        self.git("init", "-q", "-b", "main", f"--object-format={object_format}")

    def git(self, *args: str, data: bytes | None = None, env: dict[str, str] | None = None) -> str:
        done = subprocess.run(  # noqa: S603 - argv list
            ["git", *args],  # noqa: S607
            cwd=self.root,
            env={**self.env, **(env or {})},
            input=data,
            capture_output=True,
            timeout=30,
            check=True,
        )
        return done.stdout.decode()

    def write(self, files: dict[str, str | bytes]) -> None:
        for name, content in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode() if isinstance(content, str) else content)

    def commit(self, files: dict[str, str | bytes], message: str = "msg", env: dict[str, str] | None = None) -> str:
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, env=env)
        return self.rev("HEAD")

    def rev(self, name: str) -> str:
        return self.git("rev-parse", name).strip()

    def run(
        self,
        *args: str,
        env: dict[str, str] | None = None,
        secrets: bool = True,
        data: bytes = b"",
        cwd: Path | None = None,
        outputs_digests: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        full = {**self.env, **(SECRET_ENV if secrets else {}), **(env or {})}
        done = subprocess.run(  # noqa: S603 - argv list of our own interpreter
            [*PY, *args],
            cwd=cwd or self.root,
            env=full,
            input=data,
            capture_output=True,
            timeout=30,
            check=False,
        )
        result = subprocess.CompletedProcess(
            done.args, done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
        )
        forbidden = [*WORDS, KEY] if outputs_digests else FORBIDDEN  # L19: no term, digest or key in any output
        for text in (result.stdout, result.stderr):
            assert not any(word in text.lower() for word in forbidden), text
        return result


def extra_hashes(*terms: str) -> dict[str, str]:
    """The standard test hashes plus the hashes of more (synthetic) terms."""
    more = [digest(KEY_BYTES, normalize_term(t)) for t in terms]
    return {"MOSS_LEAK_HASHES": " ".join([*HASHES, *more])}


def short(sha: str) -> str:
    assert re.fullmatch(r"[0-9a-f]{40,64}", sha)
    return sha[:12]


def fake_git(bin_dir: Path, subcommand: str, script: str) -> dict[str, str]:
    """A `git` that behaves like the real one except for one subcommand, whose behaviour `script` replaces."""
    real = shutil.which("git")
    assert real is not None
    bin_dir.mkdir()
    wrapper = bin_dir / "git"
    wrapper.write_text(f'#!/bin/sh\nif [ "$1" = {subcommand} ]; then\n{script}\nfi\nexec {real} "$@"\n')
    wrapper.chmod(0o755)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def tweak_raw_log(bin_dir: Path, append: bytes = b"", replace: tuple[bytes, bytes] | None = None) -> dict[str, str]:
    """A `git` whose `log --raw` prints the real output with one change: the first `replace` and an `append`."""
    real = shutil.which("git")
    assert real is not None
    pipe = f'{real} "$@" | {sys.executable} {bin_dir}/tweak.py; exit 0'
    env = fake_git(bin_dir, "log", f'case "$*" in *--raw*) {pipe} ;; esac')
    old, new = replace or (b"", b"")
    code = (
        "import sys\n"
        "d = sys.stdin.buffer.read()\n"
        f"d = d.replace({old!r}, {new!r}, 1) if {old!r} else d\n"
        f"sys.stdout.buffer.write(d + {append!r})\n"
    )
    (bin_dir / "tweak.py").write_text(code)
    return env
