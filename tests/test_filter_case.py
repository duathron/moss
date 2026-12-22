"""Part V1b: the adapter for the measuring script and the display command."""

import importlib.util
import io
import sys
from pathlib import Path
from types import ModuleType

import pytest
from privacy_world import install

SCRIPT = Path(__file__).parent.parent / "scripts" / "filter_case.py"
NAMES = [
    {"art": "Person", "name": "Mika", "spitznamen": ["Miki"], "rolle": "Kind", "geburtsdatum": "2019-04-03"},
    {"art": "Tier", "name": "Luna", "spitznamen": [], "rolle": None, "geburtsdatum": None},
]


@pytest.fixture
def fc(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    install(monkeypatch)
    spec = importlib.util.spec_from_file_location("filter_case", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fixed_shape(fc: ModuleType) -> None:
    assert fc.filter_case("Miki und Luna am 3.4. bei Laura", NAMES, "2026-12-22") == (
        "KIND_1 und TIER_1 am DATUM_1 bei UNBEKANNT_1"
    )
    assert fc.filter_case("Mika ist krank", NAMES, "2026-12-22") is None
    assert fc.filter_case("Kuchen", [], "2026-12-22") == "Kuchen"


def test_a_fault_is_not_a_refusal(fc: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(word: str, start: bool) -> bool:
        raise ImportError(word)

    install(monkeypatch, broken)
    with pytest.raises(RuntimeError, match="^filter failed$"):
        fc.filter_case("Kuchen", NAMES, "2026-12-22")


@pytest.mark.parametrize(
    ("text", "want"),
    [("Miki kommt heute", "KIND_1 kommt heute\n"), ("Mika ist krank", "Es würde nichts gesendet.\n")],
)
def test_the_display_command(
    fc: ModuleType, text: str, want: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert fc.main() == 0
    assert capsys.readouterr() == (want, "")


def test_the_display_command_without_a_vocabulary(
    fc: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install(monkeypatch, None)
    monkeypatch.setattr(sys, "stdin", io.StringIO("Mika kommt"))
    assert fc.main() == 2
    printed = capsys.readouterr()
    assert printed.out == "" and "Mika" not in printed.err
