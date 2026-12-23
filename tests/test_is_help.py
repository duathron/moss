"""Part 1d-2, task 2, row H1: `is_help` is the one decision "this message is the help word" and `handle` asks it."""

import ast
import json
from pathlib import Path

import pytest

from moss import app, visible
from moss.app import handle, is_help
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT

GOLDEN = Path(__file__).parent / "data" / "golden_help.json"
APP_SOURCE = Path(app.__file__).read_text(encoding="utf-8")
VISIBLE_SOURCE = Path(visible.__file__).read_text(encoding="utf-8")


def golden() -> dict[str, object]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.mark.parametrize("text", ["Hilfe", "hilfe", " HILFE ", "ｈｉｌｆｅ", "Ｈｉｌｆｅ", "\tHilfe\n", "hiLFe"])
def test_h1_is_help_true(text: str) -> None:
    assert is_help(text) is True


@pytest.mark.parametrize(
    "text", ["Hilfe!", "Hilfe?", "?", "hilfe.", "", "   ", "Hilf", "Hilfe bitte", "ja", "Hi­lfe", "HİLFE"]
)
def test_h1_is_help_false(text: str) -> None:
    assert is_help(text) is False


def test_h1_handle_equals_the_base_on_the_golden_inputs() -> None:
    data = golden()
    cases = data["cases"]
    assert data["base_sha"] and len(cases) >= 15  # type: ignore[arg-type]
    seen_help = seen_other = 0
    for text, replies in cases:  # type: ignore[misc]
        got = [o.text for o in handle(Inbound(CLI_LOCAL, text))]
        assert got == replies, text
        assert is_help(text) is (got == [HELP_TEXT])
        seen_help += got == [HELP_TEXT]
        seen_other += got != [HELP_TEXT]
    assert seen_help > 3 and seen_other > 3


def test_h1_handle_asks_is_help_and_has_no_second_comparison() -> None:
    tree = ast.parse(APP_SOURCE)
    handle_def = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "handle")
    calls = [n.func.id for n in ast.walk(handle_def) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert "is_help" in calls
    assert not any(isinstance(n, ast.Attribute) and n.attr == "casefold" for n in ast.walk(tree))
    home = ast.parse(VISIBLE_SOURCE)
    casefolds = [n for n in ast.walk(home) if isinstance(n, ast.Attribute) and n.attr == "casefold"]
    assert len(casefolds) == 1
    help_def = next(n for n in home.body if isinstance(n, ast.FunctionDef) and n.name == "is_help")
    assert casefolds[0] in list(ast.walk(help_def))
