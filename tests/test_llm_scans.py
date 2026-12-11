"""Source scans for the LLM adapter (plan rows S1-S6): one network point, unreachable from the entry, never writes."""

import ast
import re
from pathlib import Path

import pytest
from test_chat import scan as c14_scan

import moss

SRC = Path(moss.__file__).parent
LLM = SRC / "llm.py"


def package_of(path: Path) -> tuple[str, ...]:
    """The package a source file lives in: src/moss/chat.py -> ('moss',), channels/cli.py -> ('moss', 'channels')."""
    rel = path.relative_to(SRC.parent).parent
    return rel.parts


def resolved_imports(source: str, package: tuple[str, ...]) -> list[tuple[str, tuple[str, ...]]]:
    """(absolute module, imported names) per import statement; relative levels come from the file path."""
    found: list[tuple[str, tuple[str, ...]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((a.name, ()) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names = tuple(a.name for a in node.names)
            if node.level == 0:
                found.append((node.module or "", names))
                continue
            keep = len(package) - (node.level - 1)
            if keep < 1:
                continue  # leaves the project; cannot be moss.llm
            base = ".".join(package[:keep])
            found.append((f"{base}.{node.module}" if node.module else base, names))
    return found


def touches_llm(source: str, package: tuple[str, ...]) -> bool:
    for module, names in resolved_imports(source, package):
        if module == "moss.llm" or module.startswith("moss.llm."):
            return True
        if module == "moss" and "llm" in names:
            return True
    return False


def source_files() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if p != LLM)


def test_s3_the_real_tree_never_imports_the_adapter() -> None:
    offenders = [p.relative_to(SRC).as_posix() for p in source_files() if touches_llm(p.read_text(), package_of(p))]
    assert offenders == []


def test_s3_positive_control_the_scan_sees_real_imports() -> None:
    main = SRC / "__main__.py"
    assert ("moss", ("chat", "scheduler")) in resolved_imports(main.read_text(), package_of(main))
    cli = SRC / "channels" / "cli.py"
    assert package_of(cli) == ("moss", "channels")
    assert resolved_imports("from . import x\nfrom .. import y\nfrom ..z import w\n", ("moss", "channels")) == [
        ("moss.channels", ("x",)),
        ("moss", ("y",)),
        ("moss.z", ("w",)),
    ]
    assert resolved_imports("from . import x\nfrom .a import b\n", ("moss",)) == [("moss", ("x",)), ("moss.a", ("b",))]


ABSOLUTE = [
    "import moss.llm\n",
    "import moss.llm as x\n",
    "import moss.llm.submodule\n",
    "from moss import llm\n",
    "from moss import llm as x\n",
    "from moss import chat, llm\n",
    "from moss.llm import X\n",
    "from moss.llm import *\n",
    "from moss.llm.sub import Y\n",
]
LEVEL1 = ["from .llm import X\n", "from . import llm\n", "from . import chat, llm as z\n"]
LEVEL2 = ["from ..llm import X\n", "from .. import llm\n", "from ..llm.sub import Y\n"]


def test_s3_null_control_every_form_in_every_file_is_found() -> None:
    plants = 0
    for path in source_files():
        pkg = package_of(path)
        forms = list(ABSOLUTE) + (LEVEL1 if len(pkg) == 1 else LEVEL2 if len(pkg) == 2 else [])
        assert len(pkg) in (1, 2), path
        real = path.read_text()
        assert not touches_llm(real, pkg)
        for form in forms:
            plants += 1
            assert touches_llm(real + "\n" + form, pkg), (path, form)
    print(f"S3 plants: {plants}")
    assert plants == sum(
        len(ABSOLUTE) + (len(LEVEL1) if len(package_of(p)) == 1 else len(LEVEL2)) for p in source_files()
    )
    assert plants >= 100


def names_llm_as_text(source: str) -> bool:
    """A string constant that names the module (`importlib.import_module("moss.llm")`, `sys.modules["moss.llm"]`)."""
    return any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.split(".")[:2] == ["moss", "llm"]
        for n in ast.walk(ast.parse(source))
    )


def test_s3_no_source_file_names_the_adapter_module_as_text() -> None:
    assert [p.name for p in source_files() if names_llm_as_text(p.read_text())] == []


@pytest.mark.parametrize(
    "plant",
    ['import_module("moss.llm")\n', 'x = "moss.llm.OllamaLlm"\n', 'import sys\nsys.modules["moss.llm"]\n'],
)
def test_s3_null_control_text_names_are_found(plant: str) -> None:
    assert names_llm_as_text(plant)
    assert not names_llm_as_text('x = "moss.llmx"\ny = "moss"\n')


def test_s3_a_level_that_leaves_the_project_is_ignored() -> None:
    assert not touches_llm("from ...llm import X\n", ("moss",))
    assert not touches_llm("import moss.llmx\nfrom moss import llmx\nfrom moss.llmx import y\n", ("moss",))


# S4: the adapter never writes

FORBIDDEN_IMPORTS = (
    "sqlite3",
    "moss.store",
    "moss.confirm",
    "moss.scheduler",
    "moss.state",
    "moss.audit",
    "moss.admin",
)
_SQL = re.compile(r"\b(INSERT|UPDATE|DELETE)\b")


def writes(source: str, package: tuple[str, ...] = ("moss",)) -> list[str]:
    bad: list[str] = []
    for module, names in resolved_imports(source, package):
        for forbidden in FORBIDDEN_IMPORTS:
            if module == forbidden or module.startswith(forbidden + "."):
                bad.append(f"import {module}")
            if module == forbidden.rpartition(".")[0] and forbidden.rpartition(".")[2] in names:
                bad.append(f"import {module}.{names}")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL.search(node.value):
            bad.append(f"sql string at {node.lineno}")
    return bad


def test_s4_the_adapter_does_not_write() -> None:
    assert writes(LLM.read_text()) == []


@pytest.mark.parametrize(
    "plant",
    [
        "import sqlite3\n",
        "import moss.store\n",
        "from moss import confirm\n",
        "from moss.scheduler import add_reminder\n",
        "from . import state\n",
        "from .audit import record\n",
        "from moss import admin\n",
        "Q = 'INSERT INTO t VALUES (1)'\n",
        "Q = 'UPDATE t SET a = 1'\n",
        "Q = 'DELETE FROM t'\n",
    ],
)
def test_s4_null_control(plant: str) -> None:
    assert writes(LLM.read_text() + "\n" + plant) != []


# S5: the C14 scan from test_chat stays green on the tree with llm.py


def test_s5_c14_is_green_with_the_adapter_in_the_tree() -> None:
    assert LLM.is_file()
    assert c14_scan(SRC) == []


# S6: no model names in the adapter

_MODEL = re.compile(r"qwen|pplx|decider", re.IGNORECASE)


def test_s6_no_model_name_literals() -> None:
    assert _MODEL.findall(LLM.read_text()) == []


@pytest.mark.parametrize("plant", ['M = "qwen3.8:27b"\n', "M = 'pplx-decider-flash'\n", "# decider\n", 'M = "QWEN"\n'])
def test_s6_null_control(plant: str) -> None:
    assert _MODEL.findall(LLM.read_text() + plant) != []


# S1: the network point is llm.py, nothing reaches around

NET_MODULES = (
    "socket",
    "http",
    "urllib",
    "ssl",
    "ftplib",
    "smtplib",
    "xmlrpc",
    "requests",
    "httpx",
    "asyncio",
    "selectors",
    "select",
    "telnetlib",
    "_socket",
    "socketserver",
    "imaplib",
    "poplib",
    "nntplib",
    "webbrowser",
    "multiprocessing",
)
# importing by a string name hides a module from the import scan, so nobody in src may use importlib at all
DYNAMIC_MODULES = ("importlib",)
DYNAMIC_ATTRS = {("importlib", "import_module"), ("os", "system"), ("os", "popen"), ("sys", "modules")}
DYNAMIC_NAMES = {"__import__", "eval", "exec", "ctypes"}


def imported_roots(source: str) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def reaches_around(source: str, filename: str) -> list[str]:
    bad: list[str] = []
    roots = imported_roots(source)
    for mod in NET_MODULES:
        if mod in roots and filename != "llm.py":
            bad.append(f"network module {mod}")
    if "subprocess" in roots and filename != "leakcheck.py":
        bad.append("subprocess")
    if "ctypes" in roots:
        bad.append("ctypes")
    bad.extend(f"module {mod}" for mod in DYNAMIC_MODULES if mod in roots)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
            bad.append(f"name {node.id}")
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            bad.extend(f"{node.module}.{a.name}" for a in node.names if (node.module, a.name) in DYNAMIC_ATTRS)
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and (node.value.id, node.attr) in DYNAMIC_ATTRS
        ):
            bad.append(f"{node.value.id}.{node.attr}")
    return bad


def test_s1_the_real_tree() -> None:
    offenders = {p.name: reaches_around(p.read_text(), p.name) for p in SRC.rglob("*.py")}
    assert {k: v for k, v in offenders.items() if v} == {}


def test_s1_positive_control() -> None:
    assert "socket" in imported_roots(LLM.read_text())
    assert "subprocess" in imported_roots((SRC / "leakcheck.py").read_text())


S1_PLANTS = (
    [f"import {m}\n" for m in NET_MODULES]
    + [f"from {m} import x\n" for m in NET_MODULES]
    + ["import urllib.request\n", "import xmlrpc.client\n", "from http.client import HTTPConnection\n"]
    + ["import subprocess\n", "from subprocess import run\n"]
    + ["import multiprocessing.connection\n", "from multiprocessing.connection import Client\n"]
    # spelled out, so that dropping a module from NET_MODULES (which also builds the plants above) turns this red
    + ["import _socket\n", "import socketserver\n", "import imaplib\n", "import webbrowser\n", "import poplib\n"]
    + ["x = __import__('socket')\n", "import importlib\nimportlib.import_module('socket')\n"]
    + ["from importlib import import_module\nimport_module('socket')\n", "import importlib\n"]
    + ["import sys\nsys.modules['socket']\n", "from sys import modules\n"]
    + ["import os\nos.system('x')\n", "import os\nos.popen('x')\n", "import ctypes\n", "eval('1')\n", "exec('1')\n"]
)


def test_s1_null_control_every_plant_in_every_file() -> None:
    cases = 0
    for path in sorted(SRC.rglob("*.py")):
        real = path.read_text()
        assert reaches_around(real, path.name) == []
        for plant in S1_PLANTS:
            allowed = (
                path.name == "llm.py"
                and plant.split()[0] in ("import", "from")
                and plant.split()[1].split(".")[0] in NET_MODULES
            ) or (path.name == "leakcheck.py" and "subprocess" in plant)
            found = reaches_around(real + "\n" + plant, path.name)
            cases += 1
            if not allowed:
                assert found != [], (path.name, plant)
    print(f"S1 cases: {cases}")
    assert cases == len(S1_PLANTS) * len(list(SRC.rglob("*.py")))


# S2: the imports of llm.py are a subset of the plan's list

ALLOWED_IMPORTS = {"socket", "ipaddress", "json", "hashlib", "math", "time", "dataclasses", "typing", "collections.abc"}


def llm_imports(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    return found


def test_s2_llm_imports_are_a_subset() -> None:
    assert llm_imports(LLM.read_text()) <= ALLOWED_IMPORTS
    assert "socket" in llm_imports(LLM.read_text())


@pytest.mark.parametrize(
    "plant",
    [
        "import logging\n",
        "import urllib.request\n",
        "import re\n",
        "from moss import store\n",
        "from . import state\n",
        "import os\n",
    ],
)
def test_s2_null_control(plant: str) -> None:
    assert not llm_imports(LLM.read_text() + "\n" + plant) <= ALLOWED_IMPORTS
