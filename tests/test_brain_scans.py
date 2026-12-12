"""Part 1d-2, task 2: source scans of `brain.py` (rows S2, S6)."""

import ast
import sys
from pathlib import Path

import pytest

import moss

SRC = Path(moss.__file__).parent
BRAIN = SRC / "brain.py"
MODEL_LITERAL = "qwen3.8:27b"

# What `brain.py` may import: module -> allowed names (None = any name).
ALLOWED_MOSS = {
    "moss.parse": None,
    "moss.llm": {"Llm", "Reading", "Failure", "Reason"},
    "moss.app": {"is_help"},
    "moss.visible": {"is_mark", "is_visible"},
}
# Standard-library modules that `brain.py` must not use: no clock, no thread, no log, no database, no network.
FORBIDDEN_STDLIB = {"logging", "threading", "time", "sqlite3", "subprocess", "socket", "os", "sys", "io", "pathlib"}
FORBIDDEN_MOSS = ("confirm", "store", "state", "audit", "admin", "receipt", "scheduler")
FORBIDDEN_CALLS = {"open", "print"}


def problems(source: str) -> list[str]:
    bad: list[str] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bad.extend(module_problems(alias.name, ()))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                bad.append("relative import")
                continue
            names = tuple(a.name for a in node.names)
            bad.extend(module_problems(node.module or "", names))
            if node.module == "moss":
                for name in names:
                    bad.extend(module_problems("moss." + name, ()))
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_CALLS:
                bad.append(f"call {func.id}")
            if isinstance(func, ast.Attribute) and func.attr == "sleep":
                bad.append("call sleep")
    return [str(b) for b in bad]


def module_problems(module: str, names: tuple[str, ...]) -> list[str]:
    root = module.split(".")[0]
    if root == "moss":
        if module == "moss":
            return []  # the names are judged one by one by the caller
        if module not in ALLOWED_MOSS:
            return [f"import {module}"]
        allowed = ALLOWED_MOSS[module]
        if allowed is not None and (not names or not set(names) <= allowed):
            return [f"import {module} {names}"]
        return []
    if root in FORBIDDEN_STDLIB:
        return [f"import {root}"]
    if root not in sys.stdlib_module_names:
        return [f"import {root}"]
    return []


def test_s2_brain_imports_only_the_allowed_set() -> None:
    assert problems(BRAIN.read_text(encoding="utf-8")) == []


def test_s2_positive_control_the_scan_sees_the_real_imports() -> None:
    imported = {
        (n.module, tuple(a.name for a in n.names))
        for n in ast.walk(ast.parse(BRAIN.read_text(encoding="utf-8")))
        if isinstance(n, ast.ImportFrom)
    }
    parse_names = {name for module, names in imported if module == "moss.parse" for name in names}
    assert {"DAY_WORDS", "parse", "parse_when", "proposal_of"} <= parse_names
    assert ("moss.app", ("is_help",)) in imported
    assert ("moss.visible", ("is_mark", "is_visible")) in imported
    assert any(m == "moss.llm" and set(names) <= ALLOWED_MOSS["moss.llm"] for m, names in imported)  # type: ignore[arg-type]


PLANTS = [
    "import logging\n",
    "import threading\n",
    "import time\n",
    "from time import sleep\n",
    "import sqlite3\n",
    "import socket\n",
    "import os\n",
    "from moss import store\n",
    "from moss import confirm\n",
    "from moss.confirm import offer\n",
    "from moss.store import connect\n",
    "from moss.state import normalize\n",
    "from moss.audit import record\n",
    "from moss.admin import main\n",
    "from moss.receipt import settle\n",
    "from moss.scheduler import add_reminder\n",
    "from moss.llm import SocketTransport\n",
    "from moss.llm import OllamaLlm\n",
    "from moss.llm import *\n",
    "import moss.llm\n",
    "from moss import llm\n",
    "from moss.chat import respond\n",
    "from moss.app import run\n",
    "from moss.visible import has_base\n",
    "from . import parse\n",
    "import requests\n",
    "x = open('f')\n",
    "print('x')\n",
    "import time as t\nt.sleep(1)\n",
]


@pytest.mark.parametrize("plant", PLANTS)
def test_s2_null_control_each_plant_is_found(plant: str) -> None:
    assert problems(BRAIN.read_text(encoding="utf-8") + "\n" + plant) != []


@pytest.mark.parametrize(
    "fine",
    ["from moss.llm import Llm\n", "from moss.app import is_help\n", "import re\n", "from moss.parse import parse\n"],
)
def test_s2_null_control_allowed_forms_stay_green(fine: str) -> None:
    assert problems(fine) == []


# ---- S6 ----------------------------------------------------------------------------------------------------------


def files_with_the_model_literal(texts: dict[str, str]) -> list[str]:
    return sorted(name for name, text in texts.items() if MODEL_LITERAL in text)


def test_s6_the_model_literal_stands_only_in_brain() -> None:
    texts = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    assert files_with_the_model_literal(texts) == ["brain.py"]
    assert "llm.py" in texts and MODEL_LITERAL not in texts["llm.py"]


@pytest.mark.parametrize("name", ["chat.py", "__main__.py", "app.py", "llm.py", "channels/cli.py"])
def test_s6_null_control_a_plant_in_another_file_is_found(name: str) -> None:
    texts = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    texts[name] += f'\nM = "{MODEL_LITERAL}"\n'
    assert files_with_the_model_literal(texts) == sorted({"brain.py", name})


# ---- S8: where the outcome cases are built -----------------------------------------------------------------------

OUTCOMES = {"Offer", "Ask", "Help", "PauseHint", "NoReminder"}
OUTCOME_HOMES = {("brain.py", "by_code"), ("brain.py", "combine"), ("brain.py", "understand")}


def outcome_calls(files: dict[str, str]) -> set[tuple[str, str]]:
    """(file, enclosing function) of every call that builds an outcome case."""
    found: set[tuple[str, str]] = set()
    for name, source in files.items():
        tree = ast.parse(source)
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(func):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in OUTCOMES:
                    found.add((name, func.name))
        for node in ast.walk(tree):  # a call outside every function
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in OUTCOMES:
                inside = any(
                    isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef) and any(n is node for n in ast.walk(f))
                    for f in ast.walk(tree)
                )
                if not inside:
                    found.add((name, "<module>"))
    return found


def real_sources() -> dict[str, str]:
    return {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}


def test_s8_outcome_cases_are_built_only_in_by_code_combine_and_understand() -> None:
    assert outcome_calls(real_sources()) <= OUTCOME_HOMES


def test_s8_positive_control_the_scan_sees_the_real_calls_in_all_three() -> None:
    assert outcome_calls(real_sources()) == OUTCOME_HOMES


@pytest.mark.parametrize(
    ("name", "plant"),
    [
        ("brain.py", "def from_reading_x():\n    return Offer(None)\n"),
        ("brain.py", "def span_short_x():\n    return NoReminder()\n"),
        ("chat.py", "def respond_x():\n    return Offer(None)\n"),
        ("chat.py", "X = Help()\n"),
        ("app.py", "def h():\n    return Ask('time')\n"),
        ("brain.py", "def special_token_x():\n    return PauseHint()\n"),
    ],
)
def test_s8_null_control_a_plant_outside_the_homes_is_found(name: str, plant: str) -> None:
    files = real_sources()
    files[name] += "\n" + plant
    assert not outcome_calls(files) <= OUTCOME_HOMES
