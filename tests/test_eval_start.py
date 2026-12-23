"""Part V4c: the eval runs the source it names in the artifact (the real command, on a copy of the tree, code only)."""

import os
import py_compile
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
# `python -I` finds moss through the installed package: here the copy comes first
START = "import runpy, sys; del sys.argv[0]; sys.path.insert(0, sys.argv.pop(0)); "
RUN = START + "runpy.run_path(sys.argv[0], run_name='__main__')"
BOUND, JUDGE = "src/moss/brain.py", "scripts/eval_core.py"


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    for folder in ("scripts", "src/moss", "evals"):
        shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def python(root: Path, code: str, *argv: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-I", "-c", code, str(root / "src"), *argv]
    return subprocess.run(command, capture_output=True, text=True, timeout=25)


def run_eval(root: Path) -> subprocess.CompletedProcess[str]:
    out = root.parent / "out" / "artifact.json"
    argv = ("--code-only", "--set", str(root / "evals" / "synthetic.jsonl"), "--out", str(out))
    return python(root, RUN, str(root / "scripts" / "eval_llm.py"), *argv)


def test_the_command_runs_on_a_copy_and_leaves_no_byte_code(copy: Path) -> None:
    done = run_eval(copy)
    assert (done.returncode, done.stderr) == (0, "") and "eval: judgments richtig=92 " in done.stdout
    assert not list(copy.rglob("__pycache__"))


@pytest.mark.parametrize("name", [BOUND, JUDGE])
def test_stale_byte_code_does_not_run(copy: Path, name: str) -> None:
    """Python takes a cache file for current if the size and the second of its source fit."""
    path = copy / name
    source, pad = path.read_bytes(), 40
    path.write_bytes(source + b"raise SystemExit(7)".ljust(pad) + b"\n")
    os.utime(path, (1_700_000_000, 1_700_000_000))
    py_compile.compile(str(path), doraise=True)
    path.write_bytes(source + b"#" * pad + b"\n")
    os.utime(path, (1_700_000_000, 1_700_000_000))
    module = "moss.brain" if name == BOUND else "eval_core"
    stale = python(copy, f"{START}sys.path.insert(0, sys.argv[0]); import {module}", str(copy / "scripts"))
    assert stale.returncode == 7  # null control: without the rule of the script the old code runs
    done = run_eval(copy)
    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize(
    ("loaded", "edited"),
    [("src/moss/__init__.py", BOUND), ("src/moss/__init__.py", "src/moss/wordlists/"), (JUDGE, "scripts/eval_git.py")],
)
def test_a_file_that_changes_while_the_code_is_loaded_stops_the_run(copy: Path, loaded: str, edited: str) -> None:
    """The first file that is loaded edits another one: the hashes must be older than that."""
    target = copy / edited
    target = min(target.iterdir()) if target.is_dir() else target
    before = target.read_bytes()
    with (copy / loaded).open("a") as handle:
        handle.write(f"\nwith open({str(target)!r}, 'ab') as _edit:\n    _edit.write(b'# later\\n')\n")
    done = run_eval(copy)
    assert target.read_bytes() != before
    assert (done.returncode, done.stderr) == (2, "eval: abort source_changed\n")
    assert not (copy.parent / "out" / "artifact.json").exists()
