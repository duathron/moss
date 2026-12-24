"""Part V2b: a damaged word list refuses the start (plan row T16), seen through the real entry point."""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from test_smoke import run_moss

import moss

PACKAGE = Path(moss.__file__).parent


def start(tmp_path: Path, damage: Callable[[Path], object]) -> tuple[int, bytes, bytes]:
    """`python -m moss` from a copy of the package whose word lists were damaged; there is no database."""
    shutil.copytree(PACKAGE, tmp_path / "moss", ignore=shutil.ignore_patterns("__pycache__"))
    damage(tmp_path / "moss" / "wordlists")
    done = run_moss(["--channel", "cli", "--db", str(tmp_path / "none" / "m.db")], PYTHONPATH=str(tmp_path))
    return done.returncode, done.stdout, done.stderr


def one_byte(name: str) -> Callable[[Path], object]:
    def change(folder: Path) -> None:
        raw = bytearray((folder / name).read_bytes())
        raw[len(raw) // 2] ^= 1
        (folder / name).write_bytes(raw)

    return change


@pytest.mark.parametrize(
    ("name", "damage"),
    [
        ("words-3.txt", one_byte("words-3.txt")),
        ("removed.txt", one_byte("removed.txt")),
        ("surnames.txt", lambda folder: (folder / "surnames.txt").rename(folder / "elsewhere.txt")),
        ("gesundheit.txt", one_byte("gesundheit.txt")),
        ("gesundheit-paare.txt", one_byte("gesundheit-paare.txt")),
        ("gesundheit.txt", lambda folder: (folder / "gesundheit.txt").rename(folder / "elsewhere.txt")),
    ],
)
def test_t16_a_damaged_list_refuses_the_start_with_one_line(
    tmp_path: Path, name: str, damage: Callable[[Path], object]
) -> None:
    assert start(tmp_path, damage) == (3, b"", f"moss: word list unusable: {name}\n".encode())


def test_t16_positive_control_with_good_lists_the_start_goes_on(tmp_path: Path) -> None:
    assert start(tmp_path, lambda folder: None) == (3, b"", b"moss: database directory missing\n")
