"""Part V4c, task C2, rows F22 to F24, F43 and F44: the files a release is bound to are derived.

The set starts at `brain.py` and follows every import inside moss; the word lists belong to it too. One rule is written
by hand: below `prompts/` only the instruction for understanding counts.
"""

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from test_release import tree

import moss
from moss import release

SRC = Path(moss.__file__).parent
MODULES = {
    "__init__.py",
    "brain.py",
    "claude.py",
    "leakcheck.py",
    "parse.py",
    "privacy.py",
    "prompts/__init__.py",
    "prompts/verstehen.py",
    "state.py",
    "visible.py",
    "words.py",
}
WORD_LISTS = {p.relative_to(SRC).as_posix() for p in (SRC / "wordlists").iterdir()}
FREE = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if p.relative_to(SRC).as_posix() not in MODULES)


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of the real package. A test puts back what it changes."""
    copy = tmp_path_factory.mktemp("package") / "moss"
    shutil.copytree(SRC, copy, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


@pytest.fixture(scope="module")
def as_shipped(package: Path) -> str:
    assert release.src_sha256(package) == release.src_sha256()
    return release.src_sha256()


def changed(root: Path, name: str, change: Callable[[bytes], bytes] = lambda data: data + b"\n") -> str:
    """The hash with one file changed. The file is put back."""
    path = root / name
    before = path.read_bytes()
    path.write_bytes(change(before))
    try:
        return release.src_sha256(root)
    finally:
        path.write_bytes(before)


def plus(line: str) -> Callable[[bytes], bytes]:
    return lambda data: data + f"\n\n{line}\n".encode()


# ---- which files belong to it ----------------------------------------------------------------------------------------


def test_the_set_of_today() -> None:
    assert set(release.bound_files()) == MODULES | WORD_LISTS
    assert len(WORD_LISTS) == 15


@pytest.mark.parametrize("name", sorted(MODULES | WORD_LISTS))
def test_f22_one_byte_in_any_bound_file_changes_the_hash(package: Path, as_shipped: str, name: str) -> None:
    assert changed(package, name) != as_shipped


@pytest.mark.parametrize("name", FREE)
def test_f24_one_byte_in_any_other_file_changes_nothing(package: Path, as_shipped: str, name: str) -> None:
    """Among them every part that is still being built: a merge there must not switch understanding off."""
    assert changed(package, name) == as_shipped


def test_f24_the_files_of_the_other_parts_are_among_them() -> None:
    assert {"scheduler.py", "cli_text.py", "store.py", "memory.py", "confirm.py", "family.py", "chat.py"} <= set(FREE)


@pytest.mark.parametrize(
    ("where", "line", "comes_in"),
    [
        ("parse.py", "from moss.scheduler import TZ as _TZ", "scheduler.py"),
        ("brain.py", "from moss import family", "family.py"),
        ("parse.py", "def later():\n    from moss import receipt\n    return receipt", "receipt.py"),
        ("parse.py", "class A:\n    def b(self):\n        import moss.audit", "audit.py"),
        ("visible.py", "from . import audit", "audit.py"),
        ("visible.py", "from .audit import x", "audit.py"),
        ("words.py", "import moss.channels.cli as cli", "channels/cli.py"),
        ("words.py", "import moss.channels.cli as cli", "channels/__init__.py"),
        ("words.py", "from moss.channels import cli", "channels/cli.py"),
        ("prompts/verstehen.py", "from ..audit import x", "audit.py"),
        ("prompts/verstehen.py", "from .. import audit", "audit.py"),
        ("prompts/__init__.py", "from moss import audit", "audit.py"),
    ],
)
def test_f23_a_new_import_anywhere_in_a_bound_file_brings_its_module_in(
    package: Path, where: str, line: str, comes_in: str
) -> None:
    path = package / where
    before = path.read_bytes()
    assert comes_in not in release.bound_files(package)
    path.write_bytes(plus(line)(before))
    try:
        assert comes_in in release.bound_files(package)
        assert changed(package, comes_in) != release.src_sha256(package)
    finally:
        path.write_bytes(before)


def test_f23_the_imports_of_a_module_that_came_in_are_followed_too(package: Path) -> None:
    path = package / "parse.py"
    before = path.read_bytes()
    path.write_bytes(plus("from moss import family")(before))
    try:
        assert {"family.py", "memory.py"} <= set(release.bound_files(package))  # `family.py` imports `memory.py`
    finally:
        path.write_bytes(before)


@pytest.mark.parametrize(
    "line", ["from moss.visible import text_ok", "import json", "from mossy import x", "import re"]
)
def test_f23_null_control_a_name_or_a_foreign_module_brings_nothing_in(package: Path, line: str) -> None:
    path = package / "parse.py"
    before = path.read_bytes()
    path.write_bytes(plus(line)(before))
    try:
        assert set(release.bound_files(package)) == MODULES | WORD_LISTS
    finally:
        path.write_bytes(before)


# ---- the one rule by hand --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["durchdenken", "wochenausblick", "vorbereiten", "probe"])
def test_f43_an_instruction_of_another_run_is_free_although_the_door_imports_it(
    package: Path, as_shipped: str, name: str
) -> None:
    assert f"prompts/{name}.py" in FREE
    assert changed(package, f"prompts/{name}.py") == as_shipped


@pytest.mark.parametrize("name", ["verstehen", "__init__"])
def test_f43_the_instruction_for_understanding_is_bound(package: Path, as_shipped: str, name: str) -> None:
    assert changed(package, f"prompts/{name}.py") != as_shipped


# ---- what stops the hash ---------------------------------------------------------------------------------------------


def refused(root: Path) -> bool:
    try:
        release.src_sha256(root)
    except release.ArtifactError:
        return True
    return False


@pytest.mark.parametrize("folder", [".", "sub", "wordlists"])
@pytest.mark.parametrize("name", ["brain.pyc", "brain.cpython-314-darwin.so", "moss.pth"])
def test_f44_a_file_python_could_take_instead_stops_the_hash(tmp_path: Path, folder: str, name: str) -> None:
    root = tree(tmp_path / "moss")
    assert not refused(root)
    if name.endswith(".so"):
        name = "brain" + release.NOT_SOURCE_SUFFIXES[0]
    (root / folder / name).write_bytes(b"\0")
    assert refused(root)


@pytest.mark.parametrize("name", ["brain.py", "a.py", "sub/b.py", "other.py", "wordlists/words.txt", "wordlists/x.txt"])
def test_f44_a_link_stops_the_hash(tmp_path: Path, name: str) -> None:
    root = tree(tmp_path / "moss")
    path = root / name
    if path.exists():
        path.rename(tmp_path / "outside")
    else:
        (tmp_path / "outside").write_text("x")
    path.symlink_to(tmp_path / "outside")
    assert refused(root)


def test_f44_a_folder_of_the_same_name_that_python_would_take_first_stops_the_hash(tmp_path: Path) -> None:
    root = tree(tmp_path / "moss")
    (root / "a").mkdir()
    assert not refused(root)  # without an `__init__.py` Python takes `a.py`
    (root / "a" / "__init__.py").write_text("")
    assert refused(root)


@pytest.mark.parametrize(
    "line",
    [
        "from moss.nowhere import x",
        "import moss.sub.nowhere",
        "from moss.sub import *",
        "from .. import a",
        "import moss",  # `moss.a.x` after it names a module that no import shows
        "import json, moss as m",
        "x = (",
        "x = '\0'",
    ],
)
def test_f23_an_import_that_cannot_be_followed_stops_the_hash(tmp_path: Path, line: str) -> None:
    root = tree(tmp_path / "moss")
    (root / "a.py").write_text(f"{line}\n")
    assert refused(root)
    (root / "a.py").write_text("x = 1\n")
    (root / "other.py").write_text(f"{line}\n")  # null control: this file is not read
    assert not refused(root)


def test_f23_a_package_without_its_first_file_stops_the_hash(tmp_path: Path) -> None:
    root = tree(tmp_path / "moss")
    (root / "sub" / "__init__.py").unlink()
    assert refused(root)


def test_f22_a_tree_without_brain_has_no_hash(tmp_path: Path) -> None:
    root = tree(tmp_path / "moss")
    (root / "brain.py").unlink()
    assert refused(root)


@pytest.mark.parametrize("name", ["notes.md", ".DS_Store", "more/words.txt", "extra.py"])
def test_f22_the_word_lists_hold_text_files_only(tmp_path: Path, name: str) -> None:
    """The image takes only `*.txt` along: any other file would give another hash there, and nobody would know why."""
    root = tree(tmp_path / "moss")
    (root / "wordlists" / name).parent.mkdir(exist_ok=True)
    (root / "wordlists" / name).write_text("x")
    assert refused(root)


# ---- E12: the hash itself --------------------------------------------------------------------------------------------


def test_e12_the_hash_covers_name_length_and_bytes_of_every_bound_file_sorted(tmp_path: Path) -> None:
    root = tree(tmp_path / "moss")
    digest = hashlib.sha256()
    names = ["__init__.py", "a.py", "brain.py", "sub/__init__.py", "sub/b.py", "wordlists/words.txt"]
    for name in names:
        data = (root / name).read_bytes()
        digest.update(name.encode() + b"\0" + str(len(data)).encode() + b"\0" + data)
    assert list(release.bound_files(root)) == names
    assert release.src_sha256(root) == digest.hexdigest()


def test_e12_the_real_hash_is_64_hex_and_stable() -> None:
    first = release.src_sha256()
    assert len(first) == 64 and set(first) <= set("0123456789abcdef")
    assert release.src_sha256() == first == release.src_sha256(SRC)
