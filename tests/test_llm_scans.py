"""Source scans for the LLM adapter (plan rows S1-S6): one network point, unreachable from the entry, never writes."""

import ast
import re
from pathlib import Path

import pytest
from test_chat import scan as c14_scan

import moss

SRC = Path(moss.__file__).parent
LLM = SRC / "llm.py"
CLAUDE = SRC / "claude.py"
SCRIPTS = SRC.parent.parent / "scripts"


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


def touches(source: str, package: tuple[str, ...], name: str) -> bool:
    """Does the source import `moss.<name>`, in any form?"""
    for module, names in resolved_imports(source, package):
        if module == f"moss.{name}" or module.startswith(f"moss.{name}."):
            return True
        if module == "moss" and name in names:
            return True
    return False


def touches_llm(source: str, package: tuple[str, ...]) -> bool:
    return touches(source, package, "llm")


def source_files() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if p != LLM)


# S1 (1d-2): the adapter has its importers, each for its own names. `brain.py` reads (the types), `__main__.py`
# builds (the adapter, the transport, the endpoint parser and its error), `claude.py` takes the strict JSON reader.
ALLOWED_IMPORTERS = {
    "brain.py": frozenset({"Llm", "Reading", "Failure", "Reason"}),
    "__main__.py": frozenset({"OllamaLlm", "SocketTransport", "parse_url", "LlmConfigError", "prompt_hash"}),
    "claude.py": frozenset({"_Abort", "_strict_loads"}),
}


def imports_adapter_only_as_allowed(rel: str, source: str, package: tuple[str, ...]) -> bool:
    """True if the file does not touch `moss.llm`, or touches it only as `from moss.llm import <its own names>`."""
    allowed = ALLOWED_IMPORTERS.get(rel)
    for module, names in resolved_imports(source, package):
        touches = module == "moss.llm" or module.startswith("moss.llm.") or (module == "moss" and "llm" in names)
        if touches and (allowed is None or module != "moss.llm" or not names or not set(names) <= allowed):
            return False
    return True


def test_s3_the_real_tree_imports_the_adapter_only_where_allowed() -> None:
    offenders = [
        p.relative_to(SRC).as_posix()
        for p in source_files()
        if not imports_adapter_only_as_allowed(p.relative_to(SRC).as_posix(), p.read_text(), package_of(p))
    ]
    assert offenders == []


def test_s1_positive_control_the_scan_sees_the_real_import_in_brain() -> None:
    brain = SRC / "brain.py"
    found = [names for module, names in resolved_imports(brain.read_text(), package_of(brain)) if module == "moss.llm"]
    assert found, "brain.py must import from moss.llm"
    assert all(set(names) <= ALLOWED_IMPORTERS["brain.py"] for names in found)
    assert touches_llm(brain.read_text(), package_of(brain))


def test_s7_positive_control_the_scan_sees_the_real_imports_in_main() -> None:
    main = SRC / "__main__.py"
    found: set[str] = set()
    for module, names in resolved_imports(main.read_text(), package_of(main)):
        if module == "moss.llm":
            found |= set(names)
    assert found == ALLOWED_IMPORTERS["__main__.py"]
    assert touches_llm(main.read_text(), package_of(main))


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        ("brain.py", "from moss.llm import SocketTransport\n"),
        ("brain.py", "from moss.llm import OllamaLlm\n"),
        ("brain.py", "from moss.llm import Llm, parse_url\n"),
        ("brain.py", "from moss import llm\n"),
        ("brain.py", "import moss.llm\n"),
        ("__main__.py", "from moss.llm import Llm\n"),
        ("__main__.py", "from moss.llm import Reading\n"),
        ("chat.py", "from moss.llm import Llm\n"),
        ("chat.py", "from moss.llm import OllamaLlm\n"),
        ("app.py", "from moss.llm import Reason\n"),
        ("channels/cli.py", "from moss.llm import Llm\n"),
        ("claude.py", "from moss.llm import SocketTransport\n"),
        ("claude.py", "from moss import llm\n"),
    ],
)
def test_s1_null_control_an_import_that_is_not_allowed_is_found(rel: str, plant: str) -> None:
    package = ("moss", "channels") if rel.startswith("channels/") else ("moss",)
    assert imports_adapter_only_as_allowed(rel, plant, package) is False


@pytest.mark.parametrize(
    ("rel", "form"),
    [
        ("brain.py", "from moss.llm import Llm\n"),
        ("brain.py", "from moss.llm import Llm, Reading, Failure, Reason\n"),
        ("__main__.py", "from moss.llm import OllamaLlm, SocketTransport, parse_url, LlmConfigError\n"),
        ("chat.py", "import moss.llmx\n"),
    ],
)
def test_s1_null_control_the_allowed_forms_stay_green(rel: str, form: str) -> None:
    assert imports_adapter_only_as_allowed(rel, form, ("moss",)) is True


def test_s3_positive_control_the_scan_sees_real_imports() -> None:
    main = SRC / "__main__.py"
    assert ("moss", ("chat", "release", "scheduler")) in resolved_imports(main.read_text(), package_of(main))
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
        rel = path.relative_to(SRC).as_posix()
        forms = list(ABSOLUTE) + (LEVEL1 if len(pkg) == 1 else LEVEL2 if len(pkg) == 2 else [])
        assert len(pkg) in (1, 2), path
        real = path.read_text()
        assert imports_adapter_only_as_allowed(rel, real, pkg)
        for form in forms:
            plants += 1
            assert not imports_adapter_only_as_allowed(rel, real + "\n" + form, pkg), (path, form)
            assert touches_llm(real + "\n" + form, pkg), (path, form)
    print(f"S3 plants: {plants}")
    assert plants == sum(
        len(ABSOLUTE) + (len(LEVEL1) if len(package_of(p)) == 1 else len(LEVEL2)) for p in source_files()
    )
    assert plants >= 100


def names_as_text(source: str, name: str) -> bool:
    """A string constant that names the module (`importlib.import_module("moss.llm")`, `sys.modules["moss.llm"]`)."""
    return any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.split(".")[:2] == ["moss", name]
        for n in ast.walk(ast.parse(source))
    )


def names_llm_as_text(source: str) -> bool:
    return names_as_text(source, "llm")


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


# S1 / W8, W9: the network points are llm.py (until V4) and claude.py, nothing reaches around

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
# the path of a file below its root -> what it may use; everything else is forbidden
NET_ALLOWED = {"llm.py": {"socket"}, "claude.py": {"http", "ssl"}}
SUBPROCESS_ALLOWED = {"leakcheck.py"}


def imported_roots(source: str) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def reaches_around(source: str, rel: str) -> list[str]:
    bad: list[str] = []
    roots = imported_roots(source)
    for mod in NET_MODULES:
        if mod in roots and mod not in NET_ALLOWED.get(rel, set()):
            bad.append(f"network module {mod}")
    if "subprocess" in roots and rel not in SUBPROCESS_ALLOWED:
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
    rels = {p.relative_to(SRC).as_posix(): p.read_text() for p in SRC.rglob("*.py")}
    offenders = {rel: reaches_around(text, rel) for rel, text in rels.items()}
    assert {k: v for k, v in offenders.items() if v} == {}


def test_s1_positive_control() -> None:
    assert "socket" in imported_roots(LLM.read_text())
    assert {"http", "ssl"} <= imported_roots(CLAUDE.read_text())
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
        rel = path.relative_to(SRC).as_posix()
        assert reaches_around(real, rel) == []
        may = {"llm.py": {"socket"}, "claude.py": {"http", "ssl"}, "leakcheck.py": {"subprocess"}}.get(rel, set())
        for plant in S1_PLANTS:
            allowed = plant.split()[0] in ("import", "from") and plant.split()[1].split(".")[0] in may
            found = reaches_around(real + "\n" + plant, rel)
            cases += 1
            assert (found == []) is allowed, (rel, plant)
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


# V2a (plan rows W7 to W9, W16, T24): the Claude transport has no caller yet, and nothing else reaches the API


def script_files() -> list[Path]:
    return sorted(SCRIPTS.glob("*.py"))


def callers(name: str, files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """The files that import `moss.<name>` or name it as text."""
    return sorted(
        rel for rel, (text, package) in files.items() if touches(text, package, name) or names_as_text(text, name)
    )


def shipped() -> dict[str, tuple[str, tuple[str, ...]]]:
    """Every python file of `src` and `scripts` but `claude.py` itself: path -> (text, package)."""
    files = {p.relative_to(SRC).as_posix(): (p.read_text(), package_of(p)) for p in SRC.rglob("*.py") if p != CLAUDE}
    return files | {f"scripts/{p.name}": (p.read_text(), ()) for p in script_files()}


def test_t24_the_claude_transport_has_no_caller_yet() -> None:
    files = shipped()
    assert {"chat.py", "__main__.py", "channels/cli.py", "scripts/eval_llm.py"} <= set(files)
    assert callers("claude", files) == []


def test_t24_positive_control_the_caller_scan_sees_the_real_callers_of_llm() -> None:
    assert callers("llm", shipped()) == [
        "__main__.py",
        "brain.py",
        "scripts/eval_core.py",
        "scripts/eval_llm.py",
    ]


@pytest.mark.parametrize("rel", ["brain.py", "channels/cli.py", "scripts/eval_llm.py"])
@pytest.mark.parametrize(
    "plant",
    [
        "import moss.claude\n",
        "from moss import claude\n",
        "from moss import chat, claude as c\n",
        "from moss.claude import _Transport\n",
        "x = 'moss.claude'\n",
    ],
)
def test_t24_null_control_a_planted_caller_is_found(rel: str, plant: str) -> None:
    files = shipped()
    text, package = files[rel]
    files[rel] = (text + "\n" + plant, package)
    assert callers("claude", files) == [rel]


def test_t24_null_control_a_relative_import_is_found() -> None:
    assert touches("from .claude import x\n", ("moss",), "claude")
    assert touches("from .. import claude\n", ("moss", "channels"), "claude")
    assert not touches("import moss.claudette\n", ("moss",), "claude")


# scripts may start git (`tier.py`, `eval_git.py`) and load their sibling files; none may open a connection
SCRIPT_MAY = {
    "tier.py": {"subprocess"},
    "eval_git.py": {"subprocess"},
    "eval_llm.py": {"module importlib", "sys.modules"},
}


def script_problems(rel: str, source: str) -> list[str]:
    return [p for p in reaches_around(source, f"scripts/{rel}") if p not in SCRIPT_MAY.get(rel, set())]


def test_w16_no_script_opens_a_connection_of_its_own() -> None:
    assert {p.name: found for p in script_files() if (found := script_problems(p.name, p.read_text()))} == {}


@pytest.mark.parametrize(
    "plant",
    [
        "import http.client\n",
        "import urllib.request\n",
        "import socket\n",
        "import ssl\n",
        "import os\nos.system('x')\n",
    ],
)
def test_w16_null_control_a_script_with_its_own_call_is_found(plant: str) -> None:
    for path in script_files():
        assert script_problems(path.name, path.read_text() + "\n" + plant) != [], path.name
    assert script_problems("eval_core.py", "import subprocess\n") != []


def names_the_host(files: dict[str, str]) -> list[str]:
    return sorted(rel for rel, text in files.items() if "anthropic.com" in text.lower())


def test_t24_the_address_of_the_api_stands_only_in_the_transport() -> None:
    files = {p.relative_to(SRC).as_posix(): p.read_text() for p in SRC.rglob("*.py")}
    files |= {f"scripts/{p.name}": p.read_text() for p in SCRIPTS.iterdir() if p.is_file()}
    assert "scripts/check.sh" in files
    assert names_the_host(files) == ["claude.py"]
    assert names_the_host(files | {"scripts/x.sh": "curl https://API.anthropic.com/v1"}) == [
        "claude.py",
        "scripts/x.sh",
    ]


def public_names(source: str) -> list[str]:
    """The public functions and classes at the top of a module."""
    kinds = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    return sorted(n.name for n in ast.parse(source).body if isinstance(n, kinds) and not n.name.startswith("_"))


def test_t24_the_transport_has_no_public_door_yet() -> None:
    """Only the two results and the error are public; the one door comes with V2b."""
    assert public_names(CLAUDE.read_text()) == ["Answer", "Failed", "KeyRefusedError"]
    assert "ask" in public_names(CLAUDE.read_text() + "\n\ndef ask(text):\n    return text\n")


CLAUDE_IMPORTS = {
    "contextlib",
    "http.client",
    "json",
    "math",
    "os",
    "re",
    "ssl",
    "threading",
    "time",
    "collections.abc",
    "dataclasses",
    "typing",
    "moss.leakcheck",
    "moss.llm",
}


def transport_problems(source: str) -> list[str]:
    """What the transport must not do: another module (a log, a store), a weaker certificate check, output, writes."""
    bad = [f"import {name}" for name in sorted(llm_imports(source) - CLAUDE_IMPORTS)] + writes(source)
    for node in ast.walk(ast.parse(source)):
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""
        if name in ("_create_unverified_context", "_create_default_https_context", "CERT_NONE", "CERT_OPTIONAL"):
            bad.append(name)
        if name in ("print", "open", "set_tunnel", "getenv"):
            bad.append(name)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            if node.attr in ("check_hostname", "verify_mode", "keylog_filename"):
                bad.append(f"assign {node.attr}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "set_debuglevel":
            if not (node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == 0):
                bad.append("debuglevel")
    return bad


def test_the_transport_file_does_none_of_the_forbidden_things() -> None:
    assert transport_problems(CLAUDE.read_text()) == []


@pytest.mark.parametrize(
    "plant",
    [
        "import logging\n",
        "import http.server\n",
        "import urllib.request\n",
        "from moss import store\n",
        "Q = 'INSERT INTO t VALUES (1)'\n",
        "ctx.verify_mode = other\n",
        "ctx.check_hostname = False\n",
        "ctx.keylog_filename = 'x'\n",
        "x = ssl.CERT_NONE\n",
        "x = ssl._create_unverified_context()\n",
        "conn.set_debuglevel(1)\n",
        "conn.set_tunnel('x')\n",
        "print('x')\n",
        "x = os.getenv('ANTHROPIC_BASE_URL')\n",
    ],
)
def test_the_transport_null_control_each_planted_line_is_found(plant: str) -> None:
    assert transport_problems(CLAUDE.read_text() + "\n" + plant) != []
