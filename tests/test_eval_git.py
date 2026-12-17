"""Part 1e-1, rows E6 and E11: the set lock and the git calls of the eval (a real `git`, no model stack imported).

The lock says a set file is "synthetic" only if its bytes are exactly the bytes of `HEAD` and of `origin/main`.
"""

import ast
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


def test_e11_one_changed_byte_is_refused(eg: ModuleType, repo: Path) -> None:
    (repo / REL).write_bytes(BODY.replace(b"Hallo", b"Hallp"))
    refused(eg, repo, "dirty")


def test_e11_a_crlf_copy_is_refused(eg: ModuleType, repo: Path) -> None:
    (repo / REL).write_bytes(BODY.replace(b"\n", b"\r\n"))
    refused(eg, repo, "dirty")


def test_e11_a_fifo_is_refused_and_does_not_hang(eg: ModuleType, repo: Path) -> None:
    (repo / REL).unlink()
    os.mkfifo(repo / REL)
    refused(eg, repo, "not_regular")


def test_e11_a_missing_file_and_a_directory_are_refused(eg: ModuleType, repo: Path) -> None:
    (repo / REL).unlink()
    refused(eg, repo, "unreadable")
    (repo / REL).mkdir()
    refused(eg, repo, "not_regular")


def test_e11_an_untracked_file_is_refused(eg: ModuleType, repo: Path) -> None:
    git(repo, "rm", "-q", "--cached", REL)
    git(repo, "commit", "-q", "-m", "untrack")
    (repo / REL).write_bytes(BODY)
    refused(eg, repo, "untracked")


def test_e11_staged_but_not_committed_is_refused(eg: ModuleType, repo: Path) -> None:
    (repo / REL).write_bytes(BODY + b'{"id": "b", "text": "Hi"}\n')
    git(repo, "add", REL)
    refused(eg, repo, "dirty")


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


def test_e11_the_bytes_returned_are_the_bytes_read_once_not_a_second_read(eg: ModuleType, repo: Path) -> None:
    """Null control of the mutant "reads twice": the file changes while git runs; the answer is still the first read."""
    calls: list[Sequence[str]] = []

    def runner(args: Sequence[str]) -> bytes:
        calls.append(args)
        (repo / REL).write_bytes(b"changed after the first read\n")
        return BODY

    assert eg.locked_set(repo, git=runner) == BODY
    assert len(calls) == 2  # HEAD and origin/main, each once


def test_e11_git_is_asked_for_exactly_the_two_blobs(eg: ModuleType, repo: Path) -> None:
    seen: list[Sequence[str]] = []

    def runner(args: Sequence[str]) -> bytes:
        seen.append(tuple(args))
        return BODY

    eg.locked_set(repo, git=runner)
    assert seen == [
        ("cat-file", "blob", f"HEAD:{REL}"),
        ("cat-file", "blob", f"refs/remotes/origin/main:{REL}"),
    ]


def test_e11_a_failing_git_is_a_fixed_refusal(eg: ModuleType, repo: Path) -> None:
    def boom(args: Sequence[str]) -> bytes:
        raise eg.SetLockError("git_failed")

    refused(eg, repo, "git_failed", git=boom)


def test_e11_the_reasons_are_closed(eg: ModuleType) -> None:
    assert set(eg.REASONS) == {
        "unreadable",
        "not_regular",
        "too_big",
        "untracked",
        "dirty",
        "not_on_main",
        "git_failed",
    }
    with pytest.raises(ValueError):
        eg.SetLockError("something else")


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


def test_e6_a_dirty_tree_is_reported_as_a_hint_only(eg: ModuleType, repo: Path) -> None:
    assert eg.tree_dirty(repo) is False
    (repo / "new.txt").write_text("x")
    assert eg.tree_dirty(repo) is True
    assert eg.tree_dirty(repo, git=lambda args: b"") is False
    assert eg.tree_dirty(repo, git=lambda args: b"?? x\0") is True


def test_e6_the_status_call_is_the_porcelain_one_with_all_untracked_files(eg: ModuleType, repo: Path) -> None:
    seen: list[Sequence[str]] = []

    def runner(args: Sequence[str]) -> bytes:
        seen.append(tuple(args))
        return b""

    eg.tree_dirty(repo, git=runner)
    assert seen == [("status", "--porcelain=v1", "-z", "--untracked-files=all")]


def test_e6_head_commit_is_a_hex_word_or_unknown(eg: ModuleType, repo: Path) -> None:
    got = eg.head_commit(repo)
    assert len(got) == 40 and set(got) <= set("0123456789abcdef")
    assert eg.head_commit(repo, git=lambda args: b"nonsense") == "unknown"


def test_the_module_never_imports_the_model_stack() -> None:
    tree = ast.parse((SCRIPTS / "eval_git.py").read_text())
    roots = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    roots |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert "moss" not in roots
