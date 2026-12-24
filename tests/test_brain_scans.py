"""Part 1d-2, task 2: source scans of `brain.py` (rows S2, S6)."""

import ast
import sys
from functools import cache
from pathlib import Path

import pytest

import moss
from moss import app, parse, scheduler, visible

SRC = Path(moss.__file__).parent
BRAIN = SRC / "brain.py"
MODEL_LITERAL = "claude-sonnet-5-6"

# What `brain.py` may import: module -> allowed names (None = any name).
ALLOWED_MOSS = {
    "moss.parse": None,
    "moss.visible": {"is_help", "is_mark", "is_visible"},
    # the filter and the door by their public entries only
    "moss.privacy": {"REASONS", "Filtered", "Name", "NotSent", "Piece", "as_typed", "outgoing"},
    "moss.claude": {"REASONS", "Door", "Failed", "ask", "request_bytes"},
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
    assert {"is_time_word", "parse", "parse_when", "proposal_of"} <= parse_names
    assert ("moss.visible", ("is_help", "is_mark", "is_visible")) in imported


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
    "from moss.claude import _Transport\n",
    "from moss.claude import RUN_SETTINGS\n",
    "from moss.privacy import _outgoing\n",
    "from moss.privacy import restore\n",
    "from moss import privacy\n",
    "from moss.words import WORDS\n",
    "from moss.release import check\n",
    "from moss import claude\n",
    "from moss.family import for_filter\n",
    "from moss import memory\n",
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
        "from moss.visible import is_help\n",
        "import re\n",
        "from moss.parse import parse\n",
    ],
)
def test_s2_null_control_allowed_forms_stay_green(fine: str) -> None:
    assert problems(fine) == []


# ---- D11 (part V4a): what `brain.py` rests on, followed through every import, also those inside functions ------------

RESTS_ON = {"__init__.py", "brain.py", "parse.py", "state.py", "visible.py"}
RESTS_ON |= {"privacy.py", "words.py", "leakcheck.py", "claude.py"}  # the filter and the door
# the door imports every instruction; for the release only the one of this run will count (plan V4, D11)
RESTS_ON |= {f"prompts/{p.name}" for p in (SRC / "prompts").glob("*.py")}


@cache
def imports(name: str, source: str) -> frozenset[str]:
    """Every module and every name in it that this file imports. Each scan here reads a file with this text once."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert not node.level, f"relative import in {name}"
            modules |= {node.module or ""} | {f"{node.module}.{a.name}" for a in node.names}
    return frozenset(modules)


def rests_on(files: dict[str, str], start: str = "brain.py") -> set[str]:
    """The files of moss that `start` imports, directly or through others. A package counts with its `__init__.py`."""
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for module in imports(name, files[name]):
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
        ("brain.py", "from moss import family\n", "family.py"),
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


# ---- S6 --------------------------------------------------------------------------------------------------------------


def files_with_the_model_literal(texts: dict[str, str]) -> list[str]:
    return sorted(name for name, text in texts.items() if MODEL_LITERAL in text)


def test_s6_the_model_literal_stands_only_in_the_door() -> None:
    texts = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    assert files_with_the_model_literal(texts) == ["claude.py"]


@pytest.mark.parametrize("name", ["chat.py", "__main__.py", "app.py", "brain.py", "channels/cli.py"])
def test_s6_null_control_a_plant_in_another_file_is_found(name: str) -> None:
    texts = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    texts[name] += f'\nM = "{MODEL_LITERAL}"\n'
    assert files_with_the_model_literal(texts) == sorted({"claude.py", name})


# ---- S8: where the outcome cases are built ---------------------------------------------------------------------------

OUTCOMES = {"Offer", "Ask", "Help", "PauseHint", "Wish", "NoReminder"}
OUTCOME_HOMES = {("brain.py", "by_code"), ("brain.py", "outcome_of"), ("brain.py", "reminder_of")}
OUTCOME_HOMES |= {("brain.py", "route")}  # it only compares with them


def outcome_calls(files: dict[str, str]) -> set[tuple[str, str]]:
    """(file, enclosing function) of every call that builds an outcome case."""
    return {(name, where) for name, source in files.items() for where in outcomes_in(source)}


@cache
def outcomes_in(source: str) -> frozenset[str]:
    found: set[str] = set()
    tree = ast.parse(source)
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(func):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in OUTCOMES:
                found.add(func.name)
    for node in ast.walk(tree):  # a call outside every function
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in OUTCOMES:
            inside = any(
                isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef) and any(n is node for n in ast.walk(f))
                for f in ast.walk(tree)
            )
            if not inside:
                found.add("<module>")
    return frozenset(found)


def real_sources() -> dict[str, str]:
    return {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}


def test_s8_outcome_cases_are_built_only_by_the_code_and_where_an_answer_is_weighed() -> None:
    assert outcome_calls(real_sources()) <= OUTCOME_HOMES


def test_s8_positive_control_the_scan_sees_the_real_calls_in_all_of_them() -> None:
    assert outcome_calls(real_sources()) == OUTCOME_HOMES


@pytest.mark.parametrize(
    ("name", "plant"),
    [
        ("chat.py", "def respond_x():\n    return Wish('vergessen', None, None)\n"),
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


# ---- S3 (task 4): who calls the parser, the model and the sentence path ----------------------------------------------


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
    found: dict[str, set[tuple[str, str]]] = {watched: set() for watched in WATCHED}
    for name, source in files.items():
        for callee, where in calls_in(source):
            found[callee].add((name, where))
    return found


WATCHED = ("parse", "parse_when", "text_ok", "outgoing", "ask", "understand")


@cache
def calls_in(source: str) -> frozenset[tuple[str, str]]:
    """(watched call, enclosing function) in one file."""
    found: set[tuple[str, str]] = set()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        callee = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if callee == "ask" and isinstance(func, ast.Attribute) and "claude" not in _receiver_names(func.value):
            continue  # `confirm.ask` is the question to the parent
        if callee == "parse" and isinstance(func, ast.Attribute) and _receiver_names(func.value) == {"ast"}:
            continue  # `release.py` reads source files, not messages
        if callee in WATCHED:
            found.add((callee, _func_of(tree, node)))
    return frozenset(found)


S3_HOMES: dict[str, set[tuple[str, str]]] = {
    "parse": {("brain.py", "by_code")},
    "parse_when": {("brain.py", "_time"), ("parse.py", "parse"), ("chat_plans.py", "_date")},
    "text_ok": {("parse.py", "proposal_of"), ("scheduler.py", "add_reminder"), ("memory.py", "_text")},
    # those of `family` send nothing
    "outgoing": {("brain.py", "_filter"), ("family.py", "_still_ordinary"), ("family.py", "_unknown")},
    "ask": {("brain.py", "_ask_claude"), ("thinking.py", "_ask_claude")},
    "understand": {("chat.py", "_understood_text")},
}
S3_HOMES["outgoing"] |= {("thinking.py", "_filtered")}  # the thinking runs (part V5)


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
    assert ("brain.py", "_time") in sites["parse_when"]
    assert sites["ask"] == S3_HOMES["ask"] and sites["outgoing"] == S3_HOMES["outgoing"]
    assert ("chat.py", "_understood_text") in sites["understand"]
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
        ("brain.py", "def by_code_x(d, f):\n    return ask(d, 'verstehen', f, None)\n", "ask("),
        ("chat.py", "def respond_x(d, f):\n    return claude.ask(d, 'verstehen', f, None)\n", "ask("),
        ("app.py", "def run_x(d, f):\n    return moss.claude.ask(d, 'verstehen', f, None)\n", "ask("),
        ("chat.py", "def respond_x(p):\n    return privacy.outgoing('verstehen', p)\n", "outgoing("),
        ("brain.py", "def by_code_x(p):\n    return outgoing('verstehen', p)\n", "outgoing("),
        ("app.py", "def run_x(t, e):\n    return understand(t, None, e)\n", "understand("),
        ("brain.py", "def by_code_x(t, e):\n    return understand(t, None, e)\n", "understand("),
        ("chat.py", "def other(t, e):\n    return understand(t, None, e)\n", "understand("),
    ],
)
def test_s3_null_control_a_plant_is_found(name: str, plant: str, word: str) -> None:
    files = real_sources()
    files[name] += "\n" + plant
    assert any(problem.startswith(word) for problem in s3_problems(files))


def test_s3_null_control_the_question_to_the_parent_stays_green() -> None:
    files = real_sources()
    files["chat.py"] += "\n\ndef _x(conn):\n    return confirm.ask(conn, 1)\n"
    assert s3_problems(files) == []


# ---- the ten minutes after a name (V9): no way to Claude past `chat_facts.hold` ----------------------------------

SENDERS = ("brain", "claude", "thinking")  # these files are the way to Claude: whoever calls them has to ask first
# (file, function): why it needs no `hold`. Only for a call that takes no text a parent has just written.
# Deliberate tricks (`getattr`, a star import, a second name for a module by assignment) are not looked for.
WITHOUT_HOLD: dict[tuple[str, str], str] = {
    (
        "__main__.py",
        "ahead",
    ): "the outlook of the week reads the calendar and stored entries; what may be stored has passed "
    "the hold, but a name moss does not know yet can stand in a note that is a minute old (V9-R8)",
}


def ways_to_claude(files: dict[str, str]) -> set[tuple[str, str]]:
    """(module, name): every public function of the senders that takes the door or the engine, or a parameter without a
    type, which can be one. And every class with such a method: whoever makes one of it can send."""
    found = set()
    for module in SENDERS:
        for node in ast.parse(files.get(f"{module}.py", "")).body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                is_way = _can_send(node)
            elif isinstance(node, ast.ClassDef):
                is_way = any(_can_send(f) for f in node.body if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef))
            else:
                continue
            if is_way and not node.name.startswith("_"):
                found.add((module, node.name))
    return found


def _can_send(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    spec = node.args
    named = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, *filter(None, (spec.vararg, spec.kwarg))]
    kinds = [None if a.annotation is None else ast.unparse(a.annotation) for a in named if a.arg not in ("self", "cls")]
    return any(kind is None or "Door" in kind or "Engine" in kind for kind in kinds)


def _held(first: ast.stmt, then: ast.stmt) -> str | None:
    """The text of `held = chat_facts.hold(conn, member, text, now)` with `if held is not None: return ...` after it."""
    if not (isinstance(first, ast.Assign) and isinstance(first.value, ast.Call) and isinstance(then, ast.If)):
        return None
    call, is_set = first.value, f"{ast.unparse(first.targets[0])} is not None"
    asks = ast.unparse(call.func) == "chat_facts.hold" and ast.unparse(then.test) == is_set and len(call.args) == 4
    return ast.unparse(call.args[2]) if asks and isinstance(then.body[-1], ast.Return) else None


def _each_held(loop: ast.stmt) -> str | None:
    """`replies` of `for reply in replies:` with the hold for each `reply`, or a text of it, and nothing else in it."""
    if not (isinstance(loop, ast.For) and len(loop.body) == 2 and not loop.orelse):
        return None
    text = _held(loop.body[0], loop.body[1])
    names = {n.id for n in ast.walk(ast.parse(text or "", mode="exec")) if isinstance(n, ast.Name)}
    return ast.unparse(loop.iter) if ast.unparse(loop.target) in names else None


def _changes(node: ast.AST, text: str) -> bool:
    """Is `text` (a name or `got.text`) or what it hangs on set again in here?"""
    parts = {text, text.partition(".")[0]}
    return any(isinstance(getattr(n, "ctx", None), ast.Store) and ast.unparse(n) in parts for n in ast.walk(node))


def calls_past_the_hold(files: dict[str, str]) -> set[tuple[str, str]]:
    """(file, function) of every use of a way to Claude without the hold before it, called or only passed on.

    The text that was asked about has to be in the same call, and nothing may set it again in between.
    """
    ways = frozenset(ways_to_claude(files))
    others = {name: source for name, source in files.items() if name.removesuffix(".py") not in SENDERS}
    return {(name, where) for name, source in others.items() for where in past_the_hold(source, ways)}


@cache
def past_the_hold(source: str, ways: frozenset[tuple[str, str]]) -> frozenset[str]:
    """The functions of one file, or `import`."""
    found: set[str] = set()

    def walk(node: ast.AST, where: str, held: str | None, given: set[str]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            where, held = node.name, None
        if isinstance(node, ast.Call):
            values = [*node.args, *(k.value for k in node.keywords)]
            given = {ast.unparse(n) for value in values for n in ast.walk(value) if isinstance(n, ast.expr)}
        if isinstance(node, ast.Attribute) and (ast.unparse(node.value).rpartition(".")[2], node.attr) in ways:
            if held is None or held not in given:
                found.add(where)
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").rpartition(".")[2]
            hidden = any((module, a.name) in ways for a in node.names)  # by its bare name no scan would find it
            renamed = any(a.asname and a.name in SENDERS for a in node.names)
            if hidden or renamed:
                found.add("import")
        elif isinstance(node, ast.Import) and any(a.asname and a.name.endswith(SENDERS) for a in node.names):
            found.add("import")
        for _, value in ast.iter_fields(node):
            items = value if isinstance(value, list) else [value]
            now = held
            for i, item in enumerate(items):
                if i > 1 and isinstance(item, ast.stmt):
                    now = _held(items[i - 2], items[i - 1]) or now
                if i > 0 and isinstance(item, ast.stmt):
                    now = _each_held(items[i - 1]) or now
                if now is not None and isinstance(item, ast.AST) and _changes(item, now):
                    now = None
                if isinstance(item, ast.AST):
                    walk(item, where, now, given)

    walk(ast.parse(source), "<module>", None, set())
    return frozenset(found)


def test_hold_stands_before_every_way_to_claude() -> None:
    files = real_sources()
    assert ("brain", "understand") in ways_to_claude(files) and ("claude", "ask") in ways_to_claude(files)
    assert calls_past_the_hold(files) == set(WITHOUT_HOLD)


HOLD = "held = chat_facts.hold(c, m, text, now)\n    if held is not None:\n        return held\n    "
IN_A_BRANCH = HOLD.replace("\n", "\n    ")
EACH = f"for text in texts:\n        {IN_A_BRANCH.rstrip()}\n    "


@pytest.mark.parametrize(
    ("plant", "is_found"),
    [
        ("def f(c):\n    return brain.understand(c)\n", True),
        ("def f(c):\n    return claude.ask(c)\n", True),
        ("def f(c):\n    return moss.brain.understand(c)\n", True),
        ("def f(c):\n    return partial(brain.understand, c)\n", True),
        ("def f(c):\n    return thinking.plan(c)\n", True),
        ("def f(c):\n    return thinking.words(c)\n", False),
        ("def f(c):\n    return confirm.ask(c)\n", False),
        ("from moss.brain import understand\n", True),
        ("from moss import brain as b\n", True),
        ("import moss.claude as b\n", True),
        (f"def f(c):\n    {HOLD}return brain.understand(text)\n", False),
        (f"def f(c):\n    {HOLD}if c:\n        return brain.understand(text)\n", False),
        (f"def f(c):\n    {HOLD}return partial(brain.understand, Piece(text=text))\n", False),
        (f"def f(c):\n    {HOLD}return brain.understand(c)\n", True),
        (f"def f(c):\n    {HOLD}return brain.understand(other, c)\n", True),
        (f"def f(c):\n    {HOLD}text = c\n    return brain.understand(text)\n", True),
        (f"def f(c):\n    {HOLD}for text in c:\n        brain.understand(text)\n", True),
        (f"def f(c):\n    {HOLD}go = brain.understand\n    return go(text)\n", True),
        ("def f(c):\n    return thinking.untyped(c)\n", True),
        ("def f(c):\n    return thinking.waits(c)\n", True),
        ("def f(c):\n    return thinking.Planner(c).go()\n", True),
        ("def f(c):\n    return thinking.Note(c)\n", False),
        (f"def f(c):\n    {HOLD}def g():\n        return brain.understand(text)\n    return g\n", True),
        (f"def f(c):\n    x = brain.understand(text)\n    {HOLD}return x\n", True),
        ("def f(c):\n    chat_facts.hold(c)\n    pass\n    return brain.understand(text)\n", True),
        (f"def f(c):\n    {EACH}return brain.understand(texts)\n", False),
        (f"def f(c):\n    {EACH}return brain.understand(others)\n", True),
        (f"def f(c):\n    {EACH}texts = c\n    return brain.understand(texts)\n", True),
        (f"def f(c):\n    {EACH.replace('for text', 'for one')}return brain.understand(texts)\n", True),
        (f"def f(c):\n    {EACH.replace('return held', 'break')}return brain.understand(texts)\n", True),
        (f"def f(c):\n    if c:\n        {IN_A_BRANCH}pass\n    return brain.understand(text)\n", True),
    ],
)
def test_hold_null_control_a_way_past_it_is_found(plant: str, is_found: bool) -> None:
    files = real_sources()
    files["thinking.py"] = (
        files.get("thinking.py", "") + "\ndef plan(door: claude.Door | None): ...\ndef words(text: str): ...\n"
        "def untyped(text, door): ...\nasync def waits(door: claude.Door): ...\n"
        "class Planner:\n    def __init__(self, engine: Engine): ...\n"
        "class Note:\n    def __init__(self, text: str): ...\n"
    )
    before = calls_past_the_hold(files)
    files["chat_plans.py"] += "\n" + plant
    assert (calls_past_the_hold(files) != before) is is_found


def test_hold_null_control_the_real_check_is_removed() -> None:
    files = real_sources()
    changed = files["chat.py"].replace("held = chat_facts.hold(", "held = chat_facts.claim(")
    assert changed != files["chat.py"]
    assert calls_past_the_hold(files | {"chat.py": changed}) == {*WITHOUT_HOLD, ("chat.py", "_understood_text")}
