"""Part 1d-2, task 2: source scans of `brain.py` (rows S2, S6)."""

import ast
import sys
from pathlib import Path

import pytest

import moss
from moss import app, parse, scheduler, visible

SRC = Path(moss.__file__).parent
BRAIN = SRC / "brain.py"
MODEL_LITERAL = "qwen3.8:27b"

# What `brain.py` may import: module -> allowed names (None = any name).
ALLOWED_MOSS = {
    "moss.parse": None,
    "moss.llm": {"Llm", "Reading", "Failure", "Reason"},
    "moss.visible": {"is_help", "is_mark", "is_visible"},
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
    assert ("moss.visible", ("is_help", "is_mark", "is_visible")) in imported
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
    "from moss.app import is_help\n",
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
    [
        "from moss.llm import Llm\n",
        "from moss.visible import is_help\n",
        "import re\n",
        "from moss.parse import parse\n",
    ],
)
def test_s2_null_control_allowed_forms_stay_green(fine: str) -> None:
    assert problems(fine) == []


# ---- D11 (part V4a): what `brain.py` rests on, followed through every import, also those inside functions ----------

RESTS_ON = {"__init__.py", "brain.py", "llm.py", "parse.py", "state.py", "visible.py"}


def rests_on(files: dict[str, str], start: str = "brain.py") -> set[str]:
    """The files of moss that `start` imports, directly or through others. A package counts with its `__init__.py`."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        modules: set[str] = set()
        for node in ast.walk(ast.parse(files[name])):
            if isinstance(node, ast.Import):
                modules |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                assert not node.level, f"relative import in {name}"
                modules |= {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
        for module in modules:
            parts = module.split(".")
            if parts[0] == "moss":
                paths = ["/".join(parts[1:i]) for i in range(1, len(parts) + 1)]
                candidates = [c for p in paths for c in (f"{p}.py", f"{p}/__init__.py".lstrip("/"))]
                todo += [c for c in candidates if c in files]
    return seen


def test_d11_brain_rests_on_few_files_and_not_on_the_scheduler_or_the_store() -> None:
    assert rests_on(real_sources()) == RESTS_ON


@pytest.mark.parametrize(
    ("name", "plant", "added"),
    [
        ("parse.py", "from moss.scheduler import TZ\n", "scheduler.py"),
        ("parse.py", "def late():\n    from moss import scheduler\n", "scheduler.py"),
        ("state.py", "import moss.store\n", "store.py"),
        ("visible.py", "from moss.channels.cli import sanitize\n", "channels/__init__.py"),
    ],
)
def test_d11_null_control_a_planted_import_is_followed(name: str, plant: str, added: str) -> None:
    files = real_sources()
    files[name] += "\n" + plant
    assert added in rests_on(files) - RESTS_ON


def test_d11_the_old_names_are_the_moved_ones() -> None:
    assert app.is_help is visible.is_help
    assert scheduler.text_ok is visible.text_ok
    moved = {scheduler: ("TZ", "SNOOZE_DEFAULT_SECONDS", "SNOOZE_MIN_SECONDS", "SNOOZE_MAX_SECONDS")}
    for old, names in moved.items():
        for name in names:
            assert getattr(old, name) is getattr(parse, name), name
    assert scheduler.MAX_TEXT is visible.MAX_TEXT


def test_d11_each_moved_name_is_defined_once() -> None:
    names = {"is_help", "text_ok", "TZ", "SNOOZE_DEFAULT_SECONDS", "SNOOZE_MIN_SECONDS", "SNOOZE_MAX_SECONDS"}
    found: list[tuple[str, str]] = []
    for name, source in real_sources().items():
        for node in ast.parse(source).body:
            if isinstance(node, ast.FunctionDef) and node.name in names:
                found.append((node.name, name))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in names:
                found.append((node.target.id, name))
    text = {("is_help", "visible.py"), ("text_ok", "visible.py")}
    assert sorted(found) == sorted(text | {(n, "parse.py") for n in names - {"is_help", "text_ok"}})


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


# ---- S3 (task 4): who calls the parser, the model and the sentence path ------------------------------------------


def _func_of(tree: ast.Module, target: ast.AST) -> str:
    """Name of the innermost function around `target` (or `<module>`)."""
    best = "<module>"
    for func in ast.walk(tree):
        if isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef) and any(n is target for n in ast.walk(func)):
            best = func.name
    return best


def _receiver_names(node: ast.expr) -> set[str]:
    """The names an expression reads through: `llm` -> {llm}; `engine.llm` -> {engine, llm}."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr} | _receiver_names(node.value)
    return set()


def call_sites(files: dict[str, str]) -> dict[str, set[tuple[str, str]]]:
    """For each watched call: the set of (file, enclosing function) where it is called."""
    found: dict[str, set[tuple[str, str]]] = {
        k: set() for k in ("parse", "parse_when", "text_ok", "read", "understand")
    }
    for name, source in files.items():
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            callee = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if callee in ("parse", "parse_when", "text_ok", "understand"):
                found[callee].add((name, _func_of(tree, node)))
            elif callee == "read" and isinstance(func, ast.Attribute):
                if _receiver_names(func.value) & {"llm", "engine"}:
                    found["read"].add((name, _func_of(tree, node)))
    return found


S3_HOMES: dict[str, set[tuple[str, str]]] = {
    "parse": {("brain.py", "by_code")},
    "parse_when": {("brain.py", "from_reading"), ("parse.py", "parse"), ("chat_plans.py", "_date")},
    "text_ok": {("parse.py", "proposal_of"), ("scheduler.py", "add_reminder"), ("memory.py", "_text")},
    "read": {("brain.py", "understand")},
    "understand": {("chat.py", "respond")},
}


def s3_problems(files: dict[str, str]) -> list[str]:
    sites = call_sites(files)
    bad = []
    for key, homes in S3_HOMES.items():
        for site in sorted(sites[key]):
            # `parse.py` itself may call its own helpers; nothing else may
            if site not in homes and not (site[0] == "parse.py" and key in ("parse", "parse_when", "text_ok")):
                bad.append(f"{key}( at {site[0]}:{site[1]}")
    return bad


def test_s3_the_real_tree_calls_each_only_at_home() -> None:
    assert s3_problems(real_sources()) == []


def test_s3_chat_has_no_parse_call() -> None:
    assert not any(site[0] == "chat.py" for site in call_sites(real_sources())["parse"])


def test_s3_positive_control_the_scan_sees_the_real_calls() -> None:
    sites = call_sites(real_sources())
    assert ("brain.py", "by_code") in sites["parse"]
    assert ("brain.py", "from_reading") in sites["parse_when"]
    assert ("brain.py", "understand") in sites["read"]
    assert ("chat.py", "respond") in sites["understand"]
    assert sites["text_ok"] >= {("scheduler.py", "add_reminder"), ("memory.py", "_text")}


@pytest.mark.parametrize(
    ("name", "plant", "word"),
    [
        ("brain.py", "def understand_x(t, n):\n    return parse(t, n)\n", "parse("),
        ("chat.py", "def respond_x(t, n):\n    return parse(t, n)\n", "parse("),
        ("app.py", "def h(t, n):\n    return parse(t, n)\n", "parse("),
        ("brain.py", "def span_short_x(m):\n    return parse_when(m, None)\n", "parse_when("),
        ("chat.py", "def respond_x(m):\n    return parse_when(m, None)\n", "parse_when("),
        ("chat_plans.py", "def read_x(m):\n    return parse.parse_when(m, None)\n", "parse_when("),
        ("brain.py", "def combine_x(m):\n    return text_ok(m)\n", "text_ok("),
        ("confirm.py", "def offer_x(m):\n    return text_ok(m)\n", "text_ok("),
        ("memory.py", "def _text_x(m):\n    return text_ok(m)\n", "text_ok("),
        ("brain.py", "def by_code_x(t):\n    return llm.read(t, 1.0)\n", "read("),
        ("chat.py", "def respond_x(t, engine):\n    return engine.llm.read(t, 1.0)\n", "read("),
        ("app.py", "def run_x(t, engine):\n    return engine.llm.read(t, 1.0)\n", "read("),
        ("confirm.py", "def offer_x(t, llm):\n    return llm.read(t, 1.0)\n", "read("),
        ("app.py", "def run_x(t, e):\n    return understand(t, None, e)\n", "understand("),
        ("brain.py", "def by_code_x(t, e):\n    return understand(t, None, e)\n", "understand("),
        ("chat.py", "def other(t, e):\n    return understand(t, None, e)\n", "understand("),
    ],
)
def test_s3_null_control_a_plant_is_found(name: str, plant: str, word: str) -> None:
    files = real_sources()
    files[name] += "\n" + plant
    assert any(problem.startswith(word) for problem in s3_problems(files))


def test_s3_null_control_another_reader_stays_green() -> None:
    files = real_sources()
    files["leakcheck.py"] += "\n\ndef _x(handle):\n    return handle.read(4)\n"
    assert s3_problems(files) == []
