"""Part 1e-1, rows E6 and E11: the set lock and the git calls of the eval (a real `git`, no model stack imported).

The lock says a set file is "synthetic" only if its bytes are exactly the bytes of `HEAD` and of `origin/main`.
"""

import importlib.util
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"
REL = "evals/synthetic.jsonl"
BODY = b'{"synthetic": true}\n{"id": "a", "text": "Hallo"}\n'


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def eg() -> ModuleType:
    return load("eval_git")


def git(repo: Path, *args: str) -> None:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(repo),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    subprocess.run(["/usr/bin/git", *args], cwd=repo, env=env, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "evals").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / REL).write_bytes(BODY)
    git(root, "add", REL)
    git(root, "commit", "-q", "-m", "set")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def refused(eg: ModuleType, repo: Path, reason: str, **kw: object) -> None:
    with pytest.raises(eg.SetLockError) as info:
        eg.locked_set(repo, **kw)
    assert info.value.reason == reason
    assert str(repo) not in str(info.value) and "Hallo" not in str(info.value)


def test_e11_a_committed_set_equal_to_origin_main_is_read_and_returned_byte_for_byte(
    eg: ModuleType, repo: Path
) -> None:
    assert eg.locked_set(repo) == BODY


def test_e11_a_symlink_is_refused(eg: ModuleType, repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other.jsonl"
    other.write_bytes(BODY)
    (repo / REL).unlink()
    (repo / REL).symlink_to(other)
    refused(eg, repo, "unreadable")


def test_e11_a_fifo_is_refused_and_does_not_hang(eg: ModuleType, repo: Path) -> None:
    (repo / REL).unlink()
    os.mkfifo(repo / REL)
    refused(eg, repo, "not_regular")


def test_e11_an_untracked_file_is_refused(eg: ModuleType, repo: Path) -> None:
    git(repo, "rm", "-q", "--cached", REL)
    git(repo, "commit", "-q", "-m", "untrack")
    (repo / REL).write_bytes(BODY)
    refused(eg, repo, "untracked")


def test_e11_a_set_that_differs_from_origin_main_is_refused(eg: ModuleType, repo: Path) -> None:
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / REL).write_bytes(BODY + b'{"id": "b", "text": "Hi"}\n')
    git(repo, "add", REL)
    git(repo, "commit", "-q", "-m", "more")
    refused(eg, repo, "not_on_main")


def test_e11_no_origin_main_at_all_is_refused(eg: ModuleType, repo: Path) -> None:
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    refused(eg, repo, "not_on_main")


def test_e11_a_set_over_the_cap_is_refused(eg: ModuleType, repo: Path) -> None:
    (repo / REL).write_bytes(b"x" * (eg.MAX_SET_BYTES + 1))
    refused(eg, repo, "too_big")


def test_e11_a_failing_git_is_a_fixed_refusal(eg: ModuleType, repo: Path) -> None:
    def boom(args: Sequence[str]) -> bytes:
        raise eg.SetLockError("git_failed")

    refused(eg, repo, "git_failed", git=boom)


# ---- the git call itself ---------------------------------------------------------------------------------------------


def test_e6_run_git_runs_a_fixed_argv_without_a_shell_in_the_repo_with_an_explicit_env(
    eg: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    monkeypatch.setenv("GIT_WORK_TREE", "/nonexistent")
    seen: dict[str, object] = {}
    real = subprocess.run

    def spy(argv: list[str], **kw: object) -> object:
        seen["argv"], seen["kw"] = argv, kw
        return real(argv, **kw)  # type: ignore[call-overload]

    monkeypatch.setattr(eg.subprocess, "run", spy)
    assert eg.run_git(repo, ["cat-file", "blob", f"HEAD:{REL}"]) == BODY
    argv = seen["argv"]
    kw = seen["kw"]
    assert argv[:3] == [eg.GIT, "-c", "core.fsmonitor=false"]  # type: ignore[index]
    assert kw["shell"] is False and kw["cwd"] == repo and kw["timeout"] == 60  # type: ignore[index]
    env = kw["env"]  # type: ignore[index]
    assert {"GIT_CONFIG_NOSYSTEM", "GIT_OPTIONAL_LOCKS", "PATH", "HOME"} <= set(env)  # type: ignore[arg-type]
    assert not {k for k in env if k.startswith("GIT_")} - {"GIT_CONFIG_NOSYSTEM", "GIT_OPTIONAL_LOCKS"}  # type: ignore[union-attr]


def test_e6_run_git_failure_is_a_fixed_refusal(eg: ModuleType, repo: Path) -> None:
    with pytest.raises(eg.SetLockError) as info:
        eg.run_git(repo, ["cat-file", "blob", "HEAD:nothing/here"])
    assert info.value.reason == "git_failed"
