"""Row L15 (real hooks in a temp repo) and the static shape of the CI step, the hooks and the docs."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from leak_world import HASHES, KEY, Repo

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ("pre-commit", "commit-msg")


def uv_cache_dir() -> str:
    given = os.environ.get("UV_CACHE_DIR")
    if given:
        return given
    done = subprocess.run(  # noqa: S603 - argv list
        ["uv", "cache", "dir"],  # noqa: S607
        capture_output=True,
        timeout=30,
        check=True,
    )
    return done.stdout.decode().strip()


@pytest.fixture
def hooked(tmp_path: Path) -> Repo:
    repo = Repo(tmp_path)
    hooks = tmp_path / "hooks"
    shutil.copytree(ROOT / ".githooks", hooks)
    env_file = tmp_path / "leak.env"
    env_file.write_text(f"MOSS_LEAK_KEY={KEY}\nMOSS_LEAK_HASHES={' '.join(HASHES)}\n")
    env_file.chmod(0o600)
    repo.env.update({"MOSS_LEAK_ENV": str(env_file), "UV_PROJECT": str(ROOT), "UV_CACHE_DIR": uv_cache_dir()})
    repo.git("config", "core.hooksPath", str(hooks))
    return repo


def try_commit(repo: Repo, message: str) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(  # noqa: S603 - argv list
        ["git", "commit", "-q", "-m", message],  # noqa: S607
        cwd=repo.root,
        env=repo.env,
        capture_output=True,
        timeout=90,
        check=False,
    )
    return subprocess.CompletedProcess(done.args, done.returncode, done.stdout.decode(), done.stderr.decode())


@pytest.mark.timeout(240)
def test_real_hooks(hooked: Repo) -> None:
    hooked.write({"a.txt": "clean\n"})
    hooked.git("add", "-A")
    clean = try_commit(hooked, "clean commit")
    assert clean.returncode == 0, clean.stderr
    head = hooked.rev("HEAD")

    hooked.write({"b.txt": "x\nErika Musterfrau\n"})
    hooked.git("add", "-A")
    refused = try_commit(hooked, "adds a file")
    assert refused.returncode != 0
    assert "leak: b.txt:2" in refused.stderr
    assert hooked.rev("HEAD") == head

    hooked.git("reset", "-q")
    hooked.write({"c.txt": "clean too\n"})
    hooked.git("add", "c.txt")
    refused = try_commit(hooked, "about Erika Musterfrau")
    assert refused.returncode != 0
    assert "leak: commit message" in refused.stderr
    assert hooked.rev("HEAD") == head

    created = try_commit(hooked, "clean again")
    assert created.returncode == 0, created.stderr
    assert hooked.rev("HEAD") != head


@pytest.mark.timeout(120)
def test_hooks_fail_closed_without_the_env_file(hooked: Repo, tmp_path: Path) -> None:
    hooked.env["MOSS_LEAK_ENV"] = str(tmp_path / "missing.env")
    hooked.write({"a.txt": "clean\n"})
    hooked.git("add", "-A")
    refused = try_commit(hooked, "clean commit")
    assert refused.returncode != 0
    assert "leak list unavailable" in refused.stderr
    assert hooked.git("branch", "--list") == ""  # still no commit


def test_hook_files() -> None:
    env_arg = '--env-file "${MOSS_LEAK_ENV:-$HOME/.config/moss/leakcheck.env}"'
    expected = {
        "pre-commit": f"exec uv run --frozen python -m moss.leakcheck staged {env_arg}",
        "commit-msg": f'exec uv run --frozen python -m moss.leakcheck msg {env_arg} "$1"',
    }
    for name, command in expected.items():
        path = ROOT / ".githooks" / name
        assert os.access(path, os.X_OK)
        assert path.read_text().splitlines() == ["#!/bin/sh", command]
    listing = subprocess.run(  # noqa: S603 - argv list
        ["git", "ls-files", "-s", ".githooks"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        timeout=30,
        check=False,
    ).stdout.decode()
    assert all(line.startswith("100755") for line in listing.splitlines())


def test_ci_step() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "types: [opened, synchronize, reopened, edited]" in text
    assert "          fetch-depth: 0\n          persist-credentials: false\n" in text
    assert "pull_request_target" not in text
    assert "set -x" not in text
    assert '  schedule:\n    - cron: "17 4 * * *"\n' in text  # daily: leakcheck runs with an empty PR title there
    step = text[text.index("      - run: sh scripts/check.sh\n") : text.index("\n\n  # The services of the Pi") + 1]
    assert step == (
        "      - run: sh scripts/check.sh\n"
        "      - name: leakcheck\n"
        "        env:\n"
        "          MOSS_LEAK_KEY: ${{ secrets.MOSS_LEAK_KEY }}\n"
        "          MOSS_LEAK_HASHES: ${{ secrets.MOSS_LEAK_HASHES }}\n"
        "          MOSS_PR_TITLE: ${{ github.event.pull_request.title }}\n"
        "        run: uv run --frozen python -m moss.leakcheck ci\n"
    )


def test_docs_and_rules() -> None:
    docs = (ROOT / "docs/leakcheck.md").read_text()
    assert len(docs.splitlines()) <= 30
    for word in ("0600", "hash", "new-key", "core.hooksPath", "--app dependabot", "stdin"):
        assert word in docs
    assert "leak-check hooks" in (ROOT / "AGENTS.md").read_text()
    assert "leak-check hooks" in (ROOT / "CONTRIBUTING.md").read_text()
