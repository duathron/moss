"""Part V1a, D3: the script that finds the names in the word list again. Invented rows only."""

import importlib.util
from functools import cache
from pathlib import Path
from types import ModuleType

import pytest

from moss import words

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "wordlist_candidates.py"
FIRST = "Jahrgang,Vorname,SexLang,AnzBestWir\n"
LAST = "StichtagDatJahr,Nachname,KreisSort,KreisLang,QuarSort,QuarLang,AnzBestWir\n"


@cache
def load() -> ModuleType:
    """The script, with the folded spellings of the whole list made once for all tests here."""
    spec = importlib.util.spec_from_file_location("wordlist_candidates", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    vocabulary, real = words.load(), module.spellings
    kept = real(vocabulary)
    module.__dict__["spellings"] = lambda asked: kept if asked is vocabulary else real(asked)
    return module


def files(tmp_path: Path, first: str, last: str) -> list[str]:
    paths = [tmp_path / "vornamen.csv", tmp_path / "nachnamen.csv"]
    for path, header, names in zip(paths, (FIRST, LAST), (first, last), strict=True):
        cells = "1990,{},x,1\n" if header == FIRST else "2025,{},1,x,1,x,1\n"
        path.write_text("\ufeff" + header + "".join(cells.format(name) for name in names.split()), encoding="utf-8")
    return [str(path) for path in paths]


def test_counts_per_group(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Laura: blocked. Frank: "frank" stays. Till: only small in the list. Nur: a word. Andi: only "andin". Xqzt: none.
    # Kiel: a city, blocked too. Laura twice is one name.
    args = files(tmp_path, "Laura Laura Frank Till Nur Andi Xqzt", "Huber Koch Kiel Xqztmann")
    assert load().main(args) == 0
    assert capsys.readouterr().out == (
        "Vorname: names=6 candidates=5 blocked=2 blocked-with-allowed-forms=1 allowed=1 allowed-only-with-ending=1\n"
        "Nachname: names=4 candidates=3 blocked=2 blocked-with-allowed-forms=0 allowed=1 allowed-only-with-ending=0\n"
    )


def test_compounds_counts_both_sides_and_the_letters_between() -> None:
    parts = "keller tuer wein treppe loch garten gartens kellertreppe kellertuer weinkeller gartenkeller".split()
    made = [*parts, "kellersloch", "kellerxyz", "kellerei"]
    count = load().compounds({"keller", "loch", "flake"}, dict.fromkeys(made))
    assert count == {"keller": 5, "loch": 1}  # not "kellerxyz": the rest is no word


def test_show_prints_one_group(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = files(tmp_path, "Laura Frank Nur", "Koch Huber")
    assert load().main([*args, "--show", "allowed"]) == 0
    assert capsys.readouterr().out.splitlines()[1::2] == ["Nur", "Koch"]


def test_show_prints_invisible_characters_as_escapes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = files(tmp_path, "Lau\u200bra Lau\u202era Lau\x07ra", "Koch")
    assert load().main([*args, "--show", "blocked"]) == 0
    out = capsys.readouterr().out
    assert "Lau\\u200bra" in out and "Lau\\u202era" in out
    assert all(c.isprintable() or c == "\n" for c in out)


@pytest.mark.parametrize(
    "content",
    [
        b"Name\nLaura\n",
        b"Jahrgang,Vorname\n1990\n",
        b"Vorname\n\xff\xfe\n",
        b"Vorname\n" + b"a" * 140_000 + b"\n",
        None,
    ],
    ids=["no column", "short row", "not UTF-8", "huge field", "no file"],
)
def test_a_broken_file_ends_with_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None
) -> None:
    first, last = files(tmp_path, "Laura", "Koch")
    if content is None:
        first = str(tmp_path / "gone.csv")
    else:
        Path(first).write_bytes(content)
    assert load().main([first, last]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"{Path(first).name}: not readable (") and captured.err.count("\n") == 1
