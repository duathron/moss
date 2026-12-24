"""Part V1b: source scans around `privacy.py` (T18: no other vocabulary; T21: one builder of the filtered value)."""

import ast
from functools import cache
from pathlib import Path

import pytest

import moss

SRC = Path(moss.__file__).parent
SCRIPTS = Path(__file__).parent.parent / "scripts"


def sources() -> dict[str, str]:
    files = {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}
    return files | {f"scripts/{p.name}": p.read_text(encoding="utf-8") for p in SCRIPTS.glob("*.py")}


@cache
def parsed(source: str) -> ast.Module:
    """A plant changes one file; the others are parsed once. Nobody changes a tree."""
    return ast.parse(source)


def _defined(node: ast.AST) -> set[str]:
    """The names a node gives a new meaning to: a definition, an assignment, an import alias, a parameter."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return {node.name}
    if isinstance(node, ast.Name | ast.Attribute) and not isinstance(node.ctx, ast.Load):
        return {node.id if isinstance(node, ast.Name) else node.attr}
    if isinstance(node, ast.alias) and node.asname:
        return {node.asname}
    if isinstance(node, ast.arg):
        return {node.arg}
    return set()


# ---- T18: the vocabulary has one home and one reader ------------------------------------------------------------

SEAMS = {
    "_known": "is_known",
    "_surname": "is_surname",
    "_name_form": "is_name_form",
    "_on_a_list": "is_listed",
    "_word_stems": "name_stems",
    "_is_verb": "is_verb",
    "_everyday_endings": "everyday_endings",
}
HOMES = dict.fromkeys(SEAMS.values(), "words.py") | dict.fromkeys(SEAMS, "privacy.py")


def vocabulary_problems(files: dict[str, str]) -> list[str]:
    bad: list[str] = []
    for name, source in files.items():
        for node in ast.walk(parsed(source)):
            for word in _defined(node) & HOMES.keys():
                if HOMES[word] != name or not isinstance(node, ast.FunctionDef):
                    bad.append(f"{name}: {word} is replaced")
            if isinstance(node, ast.keyword) and node.arg in HOMES:
                bad.append(f"{name}: a vocabulary is passed")
            if isinstance(node, ast.Constant) and node.value in (*HOMES, "moss.words"):
                bad.append(f"{name}: the vocabulary by its name as text")
    tree = parsed(files["privacy.py"])
    for seam, question in SEAMS.items():
        seams = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == seam]
        asks = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == question]
        if len(seams) != 1 or len(asks) != 1 or not any(n is asks[0] for n in ast.walk(seams[0])):
            bad.append("privacy.py: the vocabulary is asked outside its seam")
    return bad


def test_t18_nobody_brings_another_vocabulary() -> None:
    assert vocabulary_problems(sources()) == []


@pytest.mark.parametrize(
    ("name", "plant"),
    [
        ("chat.py", "from moss import words\nwords.is_known = lambda w, s: True\n"),
        ("chat.py", "from moss import privacy\nprivacy._known = lambda w, s: True\n"),
        ("chat.py", "from moss import words\nsetattr(words, 'is_known', print)\n"),
        ("brain.py", "import sys\nsys.modules['moss.words'] = None\n"),
        ("brain.py", "def x(f):\n    return f('a', known=1, _known=print)\n"),
        ("privacy.py", "def is_known(word, start):\n    return True\n"),
        ("privacy.py", "_known = print\n"),
        ("privacy.py", "def x(w):\n    from moss import words\n    return words.is_known(w, True)\n"),
        ("privacy.py", "def x(text, is_known):\n    return is_known(text)\n"),
        ("scripts/filter_case.py", "from moss import privacy\nprivacy._known = print\n"),
        ("chat.py", "from moss import words\nwords.is_surname = lambda w: False\n"),
        ("chat.py", "from moss import privacy\nprivacy._surname = lambda w: False\n"),
        ("privacy.py", "def x(w):\n    from moss import words\n    return words.is_surname(w)\n"),
        ("privacy.py", "def x(text, is_surname):\n    return is_surname(text)\n"),
    ],
)
def test_t18_null_control_each_plant_is_found(name: str, plant: str) -> None:
    files = sources()
    files[name] += "\n" + plant
    assert vocabulary_problems(files) != []


def test_t18_the_real_home_is_allowed() -> None:
    home = "def is_known(word: str, sentence_start: bool) -> bool:\n    return False\n"
    files = sources() | {
        "words.py": home
        + "".join(
            f"def {name}(word: str) -> bool:\n    return False\n"
            for name in ("is_surname", "is_name_form", "is_listed", "name_stems")
        )
    }
    assert vocabulary_problems(files) == []


# ---- T21: only the filter builds the value, and only it reads the mapping ---------------------------------------


def seal_problems(files: dict[str, str]) -> list[str]:
    bad: list[str] = []
    for name, source in files.items():
        tree = parsed(source)
        builders = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _called(n.func) == "Filtered"]
        if name == "privacy.py":
            if len(builders) != 1:
                bad.append(f"{name}: {len(builders)} places build the value")
            continue
        if builders:
            bad.append(f"{name}: builds the value")
        for node in ast.walk(tree):
            word = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
            words = {word} | ({a.name for a in node.names} if isinstance(node, ast.ImportFrom) else set())
            if isinstance(node, ast.Constant):
                words = {node.value}
            bad += [f"{name}: {w}" for w in sorted(words & {"_SEAL", "_back", "_outgoing", "_typed"}, key=str)]
    return bad


def _called(func: ast.expr) -> str:
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def test_t21_one_place_builds_the_filtered_value() -> None:
    assert seal_problems(sources()) == []


@pytest.mark.parametrize(
    ("name", "plant"),
    [
        ("chat.py", "from moss.privacy import Filtered\nX = Filtered(None)\n"),
        ("chat.py", "from moss import privacy\nX = privacy.Filtered(privacy._SEAL)\n"),
        ("brain.py", "from moss.privacy import _SEAL\n"),
        ("brain.py", "def x(value):\n    return value._back\n"),
        ("brain.py", "def x(value):\n    return getattr(value, '_back')\n"),
        ("brain.py", "def x(value):\n    return value._typed\n"),
        ("privacy.py", "def x():\n    return Filtered(_SEAL)\n"),
        ("scripts/filter_case.py", "from moss.privacy import _outgoing\n"),
    ],
)
def test_t21_null_control_each_plant_is_found(name: str, plant: str) -> None:
    files = sources()
    files[name] += "\n" + plant
    assert seal_problems(files) != []


# ---- the filter is pure: no clock, log, store, network or output -------------------------------------------------

ALLOWED_IMPORTS = {
    "re",
    "unicodedata",
    "bisect",
    "collections",
    "collections.abc",
    "dataclasses",
    "datetime",
    "functools",
    "pathlib",
    "typing",
    "moss",
    "moss.parse",
    "moss.visible",
}
FORBIDDEN_CALLS = {"print", "open", "today", "now", "write_text", "write_bytes"}


def purity_problems(source: str) -> list[str]:
    bad: list[str] = []
    for node in ast.walk(parsed(source)):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name not in ALLOWED_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in ALLOWED_IMPORTS:
                bad.append(f"{node.level} {node.module}")
            elif node.module == "moss":
                bad += [a.name for a in node.names if a.name not in ("leakcheck", "words")]
        elif isinstance(node, ast.Call) and _called(node.func) in FORBIDDEN_CALLS:
            bad.append(_called(node.func))
    return bad


def test_l1_the_filter_has_no_way_out() -> None:
    assert purity_problems((SRC / "privacy.py").read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "plant",
    [
        "import logging\n",
        "import socket\n",
        "from moss import store\n",
        "from moss.llm import Llm\n",
        "from . import store\n",
        "print('x')\n",
        "HEALTH_FILE.write_text('x')\n",
        "date.today()\n",
    ],
)
def test_l1_null_control_each_plant_is_found(plant: str) -> None:
    assert purity_problems((SRC / "privacy.py").read_text(encoding="utf-8") + "\n" + plant) != []


# ---- the health list --------------------------------------------------------------------------------------------


def test_the_health_list_is_plain_text_without_doubles() -> None:
    text = (SRC / "wordlists" / "gesundheit.txt").read_text(encoding="utf-8")
    entries = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert len(entries) == len(set(entries)) > 250
    assert all(e.strip("*").removeprefix("!").replace(" ", "").isalnum() and e == e.lower().strip() for e in entries)
