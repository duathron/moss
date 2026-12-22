"""Part V1a, D3: the script that finds the names in the word list again. Invented rows only."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "wordlist_candidates.py"
FIRST = "Jahrgang,Vorname,SexLang,AnzBestWir\n"
LAST = "StichtagDatJahr,Nachname,KreisSort,KreisLang,QuarSort,QuarLang,AnzBestWir\n"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("wordlist_candidates", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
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


def test_show_prints_one_group(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = files(tmp_path, "Laura Frank Nur", "Koch Huber")
    assert load().main([*args, "--show", "allowed"]) == 0
    assert capsys.readouterr().out.splitlines()[1::2] == ["Nur", "Koch"]


def test_a_file_without_the_column_is_refused(tmp_path: Path) -> None:
    first, last = files(tmp_path, "Laura", "Koch")
    with pytest.raises(ValueError, match=r"no column Vorname in nachnamen\.csv"):
        load().main([last, first])
