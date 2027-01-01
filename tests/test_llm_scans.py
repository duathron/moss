"""Source scans of the way to the model (plan rows S1-S4, W7-W9, W16, T24): one network point with named callers."""

import ast
import re
import symtable
from collections import Counter
from functools import cache, lru_cache
from pathlib import Path
from typing import NamedTuple

import pytest

import moss

SRC = Path(moss.__file__).parent
CLAUDE = SRC / "claude.py"
SCRIPTS = SRC.parent.parent / "scripts"


def package_of(path: Path) -> tuple[str, ...]:
    """The package a source file lives in: src/moss/chat.py -> ('moss',), channels/cli.py -> ('moss', 'channels')."""
    rel = path.relative_to(SRC.parent).parent
    return rel.parts


def absolute(node: ast.ImportFrom, package: tuple[str, ...]) -> str | None:
    """The absolute module of a `from` import; relative levels come from the file path. None: outside the project."""
    if node.level == 0:
        return node.module or ""
    keep = len(package) - (node.level - 1)
    if keep < 1:
        return None  # leaves the project; cannot be moss.claude
    base = ".".join(package[:keep])
    return f"{base}.{node.module}" if node.module else base


@cache  # one plant changes one file, the others need not be read again
def resolved_imports(source: str, package: tuple[str, ...]) -> list[tuple[str, tuple[str, ...]]]:
    """(absolute module, imported names) per import statement."""
    found: list[tuple[str, tuple[str, ...]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((a.name, ()) for a in node.names)
        elif isinstance(node, ast.ImportFrom) and (module := absolute(node, package)) is not None:
            found.append((module, tuple(a.name for a in node.names)))
    return found


def touches(source: str, package: tuple[str, ...], name: str) -> bool:
    """Does the source import `moss.<name>`, in any form?"""
    for module, names in resolved_imports(source, package):
        if module == f"moss.{name}" or module.startswith(f"moss.{name}."):
            return True
        if module == "moss" and name in names:
            return True
    return False


def test_s3_positive_control_the_scan_sees_real_imports() -> None:
    main = SRC / "__main__.py"
    assert (
        "moss",
        (
            "access",
            "chat",
            "chat_facts",
            "chat_match",
            "chat_plans",
            "feedback",
            "late",
            "local",
            "memory",
            "notify",
            "pilot",
        )
        + ("thinking", "words"),
    ) in resolved_imports(main.read_text(), package_of(main))
    cli = SRC / "channels" / "cli.py"
    assert package_of(cli) == ("moss", "channels")
    assert resolved_imports("from . import x\nfrom .. import y\nfrom ..z import w\n", ("moss", "channels")) == [
        ("moss.channels", ("x",)),
        ("moss", ("y",)),
        ("moss.z", ("w",)),
    ]
    assert resolved_imports("from . import x\nfrom .a import b\n", ("moss",)) == [("moss", ("x",)), ("moss.a", ("b",))]


ABSOLUTE = [
    "import moss.claude\n",
    "import moss.claude as x\n",
    "import moss.claude.submodule\n",
    "from moss import claude\n",
    "from moss import claude as x\n",
    "from moss import chat, claude\n",
    "from moss.claude import X\n",
    "from moss.claude import *\n",
    "from moss.claude.sub import Y\n",
]
LEVEL1 = ["from .claude import X\n", "from . import claude\n", "from . import chat, claude as z\n"]
LEVEL2 = ["from ..claude import X\n", "from .. import claude\n", "from ..claude.sub import Y\n"]


def test_s3_null_control_every_form_in_every_file_is_found() -> None:
    plants = 0
    for path in sorted(SRC.rglob("*.py")):
        pkg = package_of(path)
        assert len(pkg) in (1, 2), path
        # a named caller has its own import already: there the forms are looked at alone
        real = "" if path.relative_to(SRC).as_posix() in CLAUDE_CALLERS else path.read_text()
        assert not touches(real, pkg, "claude"), path
        for form in ABSOLUTE + (LEVEL1 if len(pkg) == 1 else LEVEL2):
            plants += 1
            assert touches(real + "\n" + form, pkg, "claude"), (path, form)
    assert plants >= 100


@cache
def names_as_text(source: str, name: str) -> bool:
    """A string constant that names the module (`import_module("moss.claude")`, `resolve_name("moss.claude:ask")`)."""
    return any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and re.split("[.:]", n.value)[:2] == ["moss", name]
        for n in ast.walk(ast.parse(source))
    )


@pytest.mark.parametrize(
    "plant",
    [
        'import_module("moss.claude.ask")\n',
        'x = "moss.claude:ask"\n',
    ],
)
def test_s3_null_control_text_names_are_found(plant: str) -> None:
    assert names_as_text(plant, "claude")
    assert not names_as_text('x = "moss.claudette"\ny = "moss"\n', "claude")


def test_s3_a_level_that_leaves_the_project_is_ignored() -> None:
    assert not touches("from ...claude import X\n", ("moss",), "claude")
    assert not touches(
        "import moss.claudex\nfrom moss import claudex\nfrom moss.claudex import y\n", ("moss",), "claude"
    )


# The local model and its adapter are gone (part V4a); no file that ships names them

_OLD_WAY = re.compile(
    r"ollama|qwen|pplx|moss[./]llm\b|--llm-|11434"
    r"|home[ -](?:network|computer)|heimnetz|heimrechner"
    r"|language model runs|local model|lokales (?:sprach)?modell",
    re.IGNORECASE,
)
REPO = Path(__file__).parent.parent


def public_texts() -> dict[str, str]:
    """What a visitor of the repository reads about moss."""
    files = [*REPO.glob("*.md"), *REPO.glob("docs/**/*.md"), *REPO.glob(".github/**/*.md")]
    return {p.relative_to(REPO).as_posix(): p.read_text() for p in files}


def names_the_old_way(files: dict[str, str]) -> list[str]:
    return sorted(rel for rel, text in files.items() if _OLD_WAY.search(text))


def test_the_old_way_to_a_model_is_gone_from_what_ships() -> None:
    assert not (SRC / "llm.py").exists()
    assert (
        names_the_old_way({rel: text for rel, (text, _) in shipped().items()} | {"claude.py": CLAUDE.read_text()}) == []
    )


def test_the_old_way_to_a_model_is_gone_from_the_public_texts() -> None:
    texts = public_texts()
    assert {"README.md", "AGENTS.md", "CONTRIBUTING.md", "docs/leakcheck.md"} <= texts.keys()
    assert names_the_old_way(texts) == []


@pytest.mark.parametrize(
    "plant",
    [
        "It asks a machine in the home network.",
        "moss nutzt ein lokales Sprachmodell.",
    ],
)
def test_the_old_way_null_control_in_a_public_text(plant: str) -> None:
    texts = public_texts()
    assert names_the_old_way(texts | {"README.md": texts["README.md"] + plant}) == ["README.md"]


@pytest.mark.parametrize("plant", ["from moss.llm import x", "# Ollama", "PORT = 11434"])
def test_the_old_way_null_control(plant: str) -> None:
    assert names_the_old_way({"chat.py": plant, "app.py": "llm = 1  # moss.llmx"}) == ["chat.py"]


# S4: the door never writes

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


def test_s4_the_door_does_not_write() -> None:
    assert writes(CLAUDE.read_text()) == []


@pytest.mark.parametrize(
    "plant",
    [
        "import sqlite3\n",
        "from moss import confirm\n",
        "from . import state\n",
        "from .audit import record\n",
        "Q = 'INSERT INTO t VALUES (1)'\n",
        "Q = 'DELETE FROM t'\n",
    ],
)
def test_s4_null_control(plant: str) -> None:
    assert writes(CLAUDE.read_text() + "\n" + plant) != []


# S1 / W8, W9: the one network point is claude.py, nothing reaches around
#
# One function, `reached`, turns imports, aliases, attributes and `getattr` into dotted names; the lists below only
# name what is forbidden, never a spelling. The scan guards against a mistake, not against somebody who hides a call.
# A static scan cannot see:
#   - a name that is put together or handed over at run time: a module as an argument, a result, an element of a list
#     or a tuple, `getattr` with a computed name on anything but a module
#   - what a value does: the host in a variable, the command of an allowed `subprocess` call, a patched function
#   - a third-party package or a C extension that opens a connection itself (moss has no runtime dependency)
#   - what is not Python: shell scripts, the services of the Pi, the interpreter's own variables and start files
# `test_claude.py` checks the host, the context and the environment at run time.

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
    "_ssl",
    "socketserver",
    "imaplib",
    "poplib",
    "nntplib",
    "webbrowser",
    "wsgiref",
    "logging.handlers",
    "logging.config",
    "multiprocessing",
)
PROCESS_NAMES = (
    "subprocess",
    "_posixsubprocess",
    "pty",
    "posix",
    "ctypes",
    "_ctypes",
    "concurrent.futures.process",
    "concurrent.futures.ProcessPoolExecutor",
    "moss.leakcheck._git",
)
# importing by a string name hides a module from the import scan, so nobody in src may do it at all
DYNAMIC_NAMES = (
    "importlib",
    "importlib.import_module",
    "builtins",
    "pkgutil",
    "pydoc",
    "runpy",
    "sys.modules",
)
FORBIDDEN = NET_MODULES + PROCESS_NAMES + DYNAMIC_NAMES
OS_STARTS = ("system", "popen", "fork", "exec", "spawn", "posix_spawn", "startfile")  # beginnings: `execv`, `spawnlp`
DYNAMIC_BUILTINS = {"__import__", "__builtins__", "eval", "exec"}
# the path of a file below its root -> what it may use; everything else is forbidden. The scripts may start git
# (`tier.py`, `eval_git.py`) and load their sibling files (`eval_llm.py`); none may open a connection.
MAY_USE = {
    "claude.py": {"http", "ssl", "socket"},  # `transport_problems` says which parts of them
    "google.py": {"http", "ssl", "socket", "urllib"},  # `google_problems` says which parts of them
    "channels/signal.py": {"socket"},  # `test_signal_opens_only_a_socket_file` says which parts of it
    "local.py": {"socket"},  # and of this one
    "leakcheck.py": {"subprocess"},
    "scripts/tier.py": {"subprocess"},
    "scripts/eval_git.py": {"subprocess"},
    "scripts/eval_llm.py": {"importlib", "sys.modules"},
    "scripts/eval_talk.py": {"importlib", "sys.modules"},
}
# narrower: these dotted names and no other part of the module, each used exactly this often (0: only imported)
MAY_NAME = {
    # imports the filter named on the command line, in a forked child that answers through a pipe
    "scripts/eval_filter.py": {
        "importlib": 0,
        "importlib.import_module": 1,
        "multiprocessing": 0,
        "multiprocessing.connection.Connection": 1,  # only as the type of the pipe's end
        "multiprocessing.get_context": 1,
    },
    # starts `gpg`, and `starts_only_gpg` says that it starts nothing else
    "backup.py": {"subprocess": 0, "subprocess.run": 1, "subprocess.TimeoutExpired": 1},
    # only writes the question of a list into an address: the connection is the one of `google.py`
    "drive.py": {"urllib.parse": 0, "urllib.parse.urlencode": 1},
    # looks how every loaded module of moss was loaded
    "access.py": {"sys.modules.items": 1},
    # loads its sibling `eval_filter.py` from its path
    "scripts/make_filter_set.py": {
        "importlib.util": 0,
        "importlib.util.module_from_spec": 1,
        "importlib.util.spec_from_file_location": 1,
        "sys.modules": 1,
    },
}


def reached(source: str, package: tuple[str, ...], plant: str = "") -> tuple[set[str], Counter[str]]:
    """(what is imported, what is used) as dotted names: `import os as o; run = o.system` uses `os.system`."""
    return meanings(source, package, plant)[:2]


class Nodes(NamedTuple):
    """The nodes of a file that `meanings` and `reaches_around` look at."""

    imports: list[ast.Import | ast.ImportFrom]
    bindings: list[ast.Assign | ast.AnnAssign | ast.NamedExpr]
    outer: list[ast.AST]  # what can have a dotted name and is not the front part of a longer one
    builtins: set[str]


@lru_cache(maxsize=4)  # a real file is read once for all its plants; more would only keep whole trees in memory
def nodes_of(source: str) -> Nodes:
    nodes = list(ast.walk(ast.parse(source)))
    inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    return Nodes(
        [n for n in nodes if isinstance(n, ast.Import | ast.ImportFrom)],
        [n for n in nodes if isinstance(n, ast.Assign | ast.AnnAssign | ast.NamedExpr)],
        [n for n in nodes if isinstance(n, ast.Name | ast.NamedExpr | ast.Attribute | ast.Call) and id(n) not in inner],
        {n.id for n in nodes if isinstance(n, ast.Name) and n.id in DYNAMIC_BUILTINS},
    )


@cache
def meanings(
    source: str, package: tuple[str, ...], plant: str = ""
) -> tuple[set[str], Counter[str], dict[str, set[str]]]:
    """What `reached` gives, and every name of the file with the dotted names it stands for.

    Scopes are not kept apart: a name stands for everything it is bound to anywhere in the file. `x.*` is `x` with a
    name that is not known here (star import, `getattr` with a computed name, `vars`). A `plant` counts as if it stood
    at the end of the file.
    """
    parts = [nodes_of(source), nodes_of(plant)]
    imported: set[str] = set()
    names: dict[str, set[str]] = {}
    for node in (n for part in parts for n in part.imports):
        if isinstance(node, ast.Import):
            for a in node.names:
                imported.add(a.name)
                names.setdefault(a.asname or a.name.split(".")[0], set()).add(
                    a.name if a.asname else a.name.split(".")[0]
                )
        elif (module := absolute(node, package)) is not None:
            for a in node.names:
                imported.add(f"{module}.{a.name}")
                names.setdefault(a.asname or a.name, set()).add(f"{module}.{a.name}")

    def dotted(node: ast.AST | None) -> set[str]:
        if isinstance(node, ast.Name):
            return names.get(node.id, set())
        if isinstance(node, ast.NamedExpr):
            return dotted(node.value)
        if isinstance(node, ast.Attribute):
            return {f"{base}.{'*' if node.attr == '__dict__' else node.attr}" for base in dotted(node.value)}
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
            if node.func.id == "vars":
                return {f"{base}.*" for base in dotted(node.args[0])}
            if node.func.id == "getattr" and len(node.args) > 1:
                name = node.args[1]
                known = isinstance(name, ast.Constant) and isinstance(name.value, str)
                return {f"{base}.{name.value if known else '*'}" for base in dotted(node.args[0])}
        return set()

    size = -1
    while size != (size := sum(map(len, names.values()))):  # until no assignment adds a meaning to a name
        for node in (n for part in parts for n in part.bindings):
            if found := dotted(node.value):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and not all(
                        is_longer(f, names.get(target.id, set())) for f in found
                    ):
                        names.setdefault(target.id, set()).update(found)
    used = Counter(name for part in parts for n in part.outer for name in dotted(n))
    return imported, used, names


def is_longer(name: str, known: set[str]) -> bool:
    """`x = x.parent` in a loop would add `a.parent.parent...` without end; one round of it is enough."""
    return any(name == k or name.startswith(k + ".") for k in known)


@cache
def forbidden_in(name: str) -> set[str]:
    """What a dotted name reaches, also through another module: `moss.leakcheck.subprocess.run` is `subprocess`."""
    parts = name.split(".")
    found: set[str] = set()
    for i in range(len(parts)):
        rest = ".".join(parts[i:])
        found |= {f for f in FORBIDDEN if rest == f or rest.startswith(f + ".")}
        found |= {f"os.{s}" for s in OS_STARTS if rest.startswith(f"os.{s}")}
        if rest.endswith(".*"):
            found |= {rest for f in (*FORBIDDEN, "os.system") if f.startswith(rest[:-1])}
    return found


def package_from(rel: str) -> tuple[str, ...]:
    return () if rel.startswith("scripts/") else ("moss", *Path(rel).parent.parts)


def reaches_around(source: str, rel: str, plant: str = "") -> list[str]:
    imported, used = reached(source, package_from(rel), plant)
    exact = MAY_NAME.get(rel, {})
    bad = {f for name in imported | set(used) if used[name] != exact.get(name, -1) for f in forbidden_in(name)}
    bad |= nodes_of(source).builtins | nodes_of(plant).builtins
    return sorted(bad - MAY_USE.get(rel, set()))


def test_s1_the_real_tree() -> None:
    rels = {p.relative_to(SRC).as_posix(): p.read_text() for p in SRC.rglob("*.py")}
    offenders = {rel: reaches_around(text, rel) for rel, text in rels.items()}
    assert {k: v for k, v in offenders.items() if v} == {}


def test_s1_positive_control() -> None:
    def seen(path: Path) -> set[str]:
        imported, used = reached(path.read_text(), package_of(path))
        return {f for name in imported | set(used) for f in forbidden_in(name)}

    assert seen(CLAUDE) == {"http", "ssl", "socket"}
    assert seen(SRC / "leakcheck.py") == {"subprocess"}


# (what the scan must name, the planted text)
S1_PLANTS = (
    [(m, f"import {m}\n") for m in NET_MODULES]
    + [(m, f"from {m} import x\n") for m in NET_MODULES]
    + [
        ("urllib", "import urllib.request\n"),
        ("xmlrpc", "import xmlrpc.client\n"),
        ("http", "from http.client import HTTPConnection\n"),
        ("subprocess", "import subprocess\n"),
        ("subprocess", "from subprocess import run\n"),
        ("multiprocessing", "import multiprocessing.connection\n"),
        ("multiprocessing", "from multiprocessing.connection import Client\n"),
        # spelled out, so that dropping a module from NET_MODULES (which also builds the plants above) turns this red
        ("_socket", "import _socket\n"),
        ("socketserver", "import socketserver\n"),
        ("imaplib", "import imaplib\n"),
        ("webbrowser", "import webbrowser\n"),
        ("poplib", "import poplib\n"),
        ("__import__", "x = __import__('socket')\n"),
        ("importlib.import_module", "import importlib\nimportlib.import_module('socket')\n"),
        ("importlib.import_module", "from importlib import import_module\nimport_module('socket')\n"),
        ("importlib", "import importlib\n"),
        ("sys.modules", "import sys\nsys.modules['socket']\n"),
        ("sys.modules", "from sys import modules\n"),
        ("os.system", "import os\nos.system('x')\n"),
        ("os.popen", "import os\nos.popen('x')\n"),
        ("ctypes", "import ctypes\n"),
        ("eval", "eval('1')\n"),
        ("exec", "exec('1')\n"),
        # through another module
        ("subprocess", "from moss.leakcheck import subprocess\n"),
        ("subprocess", "from moss import leakcheck\nleakcheck.subprocess.run(['curl'])\n"),
        ("subprocess", "import moss.leakcheck\nmoss.leakcheck.subprocess.run(['curl'])\n"),
        ("os.system", "from moss.leakcheck import os\nos.system('x')\n"),
        ("os.system", "from .leakcheck import os as o\no.system('x')\n"),
        ("moss.leakcheck._git", "from moss.leakcheck import _git\n"),
        ("moss.leakcheck._git", "from moss import leakcheck as lc\nlc._git(['fetch'])\n"),
        ("sys.modules", "import json\njson.codecs.sys.modules['socket']\n"),
        # aliases
        ("os.system", "import os as o\no.system('x')\n"),
        ("os.system", "from os import system as s\n"),
        ("os.system", "import os\nrun = os.system\n"),
        ("os.system", "import os\na = os\nb = a\nb.system('x')\n"),
        ("os.system", "import os\n(o := os).system('x')\n"),
        ("os.system", "import os\ngetattr(os, 'system')('x')\n"),
        ("os.*", "import os\ngetattr(os, 'sys' + 'tem')('x')\n"),
        ("os.*", "import os\nvars(os)['system']('x')\n"),
        ("os.*", "import os\nos.__dict__['system']('x')\n"),
        ("os.*", "from os import *\n"),
        # other ways to start a program
        ("os.posix_spawn", "import os\nos.posix_spawn('/usr/bin/curl', ['curl'], {})\n"),
        ("os.exec", "import os\nos.execv('/usr/bin/curl', ['curl'])\n"),
        ("os.spawn", "import os\nos.spawnlp(0, 'curl', 'curl')\n"),
        ("os.fork", "import os\nos.fork()\n"),
        ("pty", "import pty\npty.spawn(['curl'])\n"),
        ("concurrent.futures.ProcessPoolExecutor", "from concurrent.futures import ProcessPoolExecutor\n"),
        ("concurrent.futures.process", "import concurrent.futures.process\n"),
        # network classes of modules that are harmless themselves
        ("logging.handlers", "import logging.handlers\nlogging.handlers.HTTPHandler('h', '/')\n"),
        ("logging.handlers", "from logging import handlers\n"),
        ("logging.config", "from logging.config import listen\n"),
        ("wsgiref", "from wsgiref.simple_server import make_server\n"),
        # other ways to load by name
        ("builtins", "import builtins\nbuiltins.__import__('socket')\n"),
        ("__builtins__", "__builtins__['__import__']('socket')\n"),
        ("pkgutil", "import pkgutil\npkgutil.resolve_name('socket:create_connection')\n"),
        ("pydoc", "import pydoc\npydoc.locate('socket.create_connection')\n"),
        ("runpy", "import runpy\nrunpy.run_module('moss.claude')\n"),
    ]
)


@pytest.mark.parametrize(
    "rel", sorted({"brain.py", *(rel for rel in (*MAY_USE, *MAY_NAME) if not rel.startswith("scripts/"))})
)
def test_s1_null_control_every_plant_in_every_file(rel: str) -> None:
    real = (SRC / rel).read_text()
    assert reaches_around(real, rel) == []
    allowed = {"claude.py": {"http", "ssl", "socket"}, "leakcheck.py": {"subprocess"}, "channels/signal.py": {"socket"}}
    allowed["local.py"] = {"socket"}
    allowed["google.py"] = {"http", "ssl", "socket", "urllib"}
    may = allowed.get(rel, set())
    # one more plain import of what it already has is no second start; `starts_only_gpg` looks at the start itself
    same = {"import subprocess\n", "from subprocess import run\n"} if rel == "backup.py" else set()
    for name, plant in S1_PLANTS:
        found = reaches_around(real, rel, plant)
        assert (name in found) is (name not in may and plant not in same), (plant, found)


def starts_only_gpg(source: str) -> bool:
    """The one start of a program is `[program, ...]`, and `program` is only ever a place out of `GPG_PLACES`."""
    tree = ast.parse(source)
    starts = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func).startswith("subprocess")]
    lines = source.splitlines()
    stored = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    return (
        [ast.unparse(s.args[0]) for s in starts] == ["[program, *options, *args]"]
        and {k.arg for k in starts[0].keywords} == {"input", "capture_output", "timeout", "check"}
        and (stored.count("program"), stored.count("GPG_PLACES")) == (1, 1)
        and "    program = next((place for place in GPG_PLACES if os.access(place, os.X_OK)), None)" in lines
        and any(line.startswith('GPG_PLACES: Final = ("/opt/homebrew/bin/gpg", "/usr/bin/gpg")  #') for line in lines)
    )


def test_s1_the_backup_starts_gpg_and_nothing_else() -> None:
    real = (SRC / "backup.py").read_text()
    assert starts_only_gpg(real)
    for old, new in (
        ("[program, *options", "['/usr/bin/curl', *options"),
        ('"/usr/bin/gpg")', '"/usr/bin/curl")'),
        ("    options = [", "    program = '/usr/bin/curl'\n    options = ["),
        ("input=data,", "input=data, executable='/usr/bin/curl',"),
    ):
        assert real.count(old) == 1
        assert not starts_only_gpg(real.replace(old, new)), new


# One socket is made, for a file (AF_UNIX): with it `connect` takes a path and never an internet address. The other two
# `socket.socket` are the types of the two signatures.
SIGNAL_SOCKET = {"socket.AF_UNIX": 1, "socket.socket": 3}
LOCAL_SOCKET = {"socket.AF_UNIX": 1, "socket.socket": 1}  # the small model on the device


def signal_sockets(source: str, only: dict[str, int] = SIGNAL_SOCKET) -> bool:
    imported, used = reached(source, ("moss", "channels"))
    whole = {name for name in imported if name.split(".")[0] == "socket"} == {"socket"}
    return whole and {name: n for name, n in used.items() if name.split(".")[0] == "socket"} == only


def test_signal_opens_only_a_socket_file() -> None:
    real, model = (SRC / "channels" / "signal.py").read_text(), (SRC / "local.py").read_text()
    assert signal_sockets(real) and signal_sockets(model, LOCAL_SOCKET)
    for plant in (
        "x = socket.socket()\n",
        "x = socket.socket(socket.AF_INET)\n",
        "x = socket.create_connection(('h', 1))\n",
        "x = socket.getaddrinfo('h', 1)\n",
        "x = getattr(socket, 'AF_' + 'INET')\n",
        "s = socket\n",
        "from socket import AF_INET\n",
        "from socket import create_connection as c\n",
    ):
        assert not signal_sockets(real + "\n" + plant), plant
        assert not signal_sockets(model + "\n" + plant, LOCAL_SOCKET), plant
    assert not signal_sockets(real.replace("socket.AF_UNIX", "socket.AF_INET"))


def test_s1_the_plants_are_all_there() -> None:
    """Written out, so that a plant or a whole list that gets lost turns this red."""
    assert (len(S1_PLANTS), len(set(S1_PLANTS))) == (105, 100)  # five are also spelled out


@pytest.mark.parametrize("rel", ["brain.py", "channels/cli.py", "leakcheck.py"])
def test_s1_a_plant_counts_as_if_it_stood_in_the_file(rel: str) -> None:
    """The test of every plant reads each real file once; file and plant read as one text must give the same."""
    real, package = (SRC / rel).read_text(), package_from(rel)
    for _, plant in S1_PLANTS:
        whole = real + "\n" + plant
        assert reached(real, package, plant) == reached(whole, package), plant
        assert reaches_around(real, rel, plant) == reaches_around(whole, rel), plant


@pytest.mark.parametrize(
    "harmless",
    [
        "import logging\nlogging.getLogger('moss').info('x')\n",
        "import os\nos.environ.get('HOME')\nos.path.exists('x')\n",
        "from moss.leakcheck import _read_env_file\n",
        "import sys\nx = getattr(sys.argv, name)\n",
        "from pathlib import Path\np = Path\np = p.parent\n",
    ],
)
def test_s1_null_control_harmless_code_stays_green(harmless: str) -> None:
    assert reaches_around(harmless, "chat.py") == []


def imports_of(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    return found


# V2a, V2b (plan rows W7 to W9, W16, T24): one door to the API with named callers, and nothing else reaches it

# who may call the door, and what each may import from `claude.py`. V4 and V5 add their files here
CLAUDE_CALLERS = {
    "brain.py": frozenset({"REASONS", "Door", "Failed", "ask", "request_bytes"}),  # understanding (part V4b)
    "access.py": frozenset({"MODEL", "Door"}),  # opens it at the start of moss (V4c)
    "talk.py": frozenset({"TALK", "Failed", "ask", "may_pass", "request_bytes"}),  # a whole answer (part W13-1)
    "scripts/claude_call.py": frozenset({"RUN_SETTINGS", "Door", "Failed", "ask"}),
    "thinking.py": frozenset({"OFF", "Answer", "Door", "Failed", "_Abort", "_strict_loads", "ask"}),
    "scripts/thinking_cases.py": frozenset(
        {"RUN_SETTINGS", "Answer", "Door", "Failed", "ask", "measuring_door", "request_bytes"}
    ),
    "scripts/eval_llm.py": frozenset({"MODEL", "measuring_door"}),  # opens it and hands it to `brain.py` (V4c)
    "scripts/eval_talk.py": frozenset(  # every request of a talk goes through its ledger first (part W13-M)
        {"MODEL", "RUN_SETTINGS", "TALK", "Answer", "Failed", "ask", "may_pass", "measuring_door", "request_bytes"}
    ),
}
# `from moss import claude`, so that the scan of the memory can tell `claude.ask` from `confirm.ask`. The module is
# never handed on or bound to another name, and what is read from it stands in the list above
CLAUDE_AS_MODULE = {"thinking.py"}
# the only files that may open the door with a fixed day: they measure with invented texts (parts V4c and V5)
MEASURING = frozenset({"scripts/eval_llm.py", "scripts/eval_talk.py", "scripts/thinking_cases.py"})


def script_files() -> list[Path]:
    return sorted(SCRIPTS.rglob("*.py"))


def script_rel(path: Path) -> str:
    return f"scripts/{path.relative_to(SCRIPTS).as_posix()}"


def callers(name: str, files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """The files that import `moss.<name>` or name it as text."""
    return sorted(
        rel for rel, (text, package) in files.items() if touches(text, package, name) or names_as_text(text, name)
    )


def shipped() -> dict[str, tuple[str, tuple[str, ...]]]:
    """Every python file of `src` and `scripts` but `claude.py` itself: path -> (text, package). Always a new dict."""
    return dict(_shipped())


@cache
def _shipped() -> dict[str, tuple[str, tuple[str, ...]]]:
    files = {p.relative_to(SRC).as_posix(): (p.read_text(), package_of(p)) for p in SRC.rglob("*.py") if p != CLAUDE}
    return files | {script_rel(p): (p.read_text(), ()) for p in script_files()}


def touches_module(module: str, names: tuple[str, ...], name: str) -> bool:
    return f"{module}.".startswith(f"moss.{name}.") or (module == "moss" and name in names)


def from_claude(text: str, package: tuple[str, ...]) -> set[str]:
    """Every dotted name that leads to `claude.py`, imported or not: `import moss as m; m.claude.x` is `moss.claude.x`.

    The package `moss` as a value (`f(moss)`, `vars(moss)`, a star import) may lead anywhere, so it counts too.
    """
    imported, used = reached(text, package)
    names = {name for name in imported | set(used) if "claude" in name.split(".") or name == "moss.*"}
    return names | ({"moss"} if used["moss"] else set())


def changes_claude(text: str, package: tuple[str, ...]) -> bool:
    """Does the file, which takes something from `claude.py`, set or delete a part of it?"""
    names = meanings(text, package)[2]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Name) and node.id in ("setattr", "delattr"):
            return True
        if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            root: ast.AST = node
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name) and any("claude" in m.split(".") for m in names.get(root.id, set())):
                return True
    return False


def caller_problems(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every file that reaches `claude.py` without being named, takes more of it than its names, or changes it."""
    return sorted(
        rel
        for rel, (text, package) in files.items()
        if misuses_claude(text, package, CLAUDE_CALLERS.get(rel, frozenset()), rel in CLAUDE_AS_MODULE)
    )


# The scans of one file are kept: a plant changes one file, and the others need not be read again for it.
@cache
def misuses_claude(text: str, package: tuple[str, ...], may: frozenset[str], as_module: bool) -> bool:
    allowed = {f"moss.claude.{name}" for name in may}
    taken = from_claude(text, package)
    if as_module and not reached(text, package)[1]["moss.claude"]:
        taken -= {"moss.claude"}
    named = all(".".join(name.split(".")[:3]) in allowed for name in taken)
    return names_as_text(text, "claude") or not named or (bool(taken) and changes_claude(text, package))


def measuring_problems(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every other file with the word `measuring_door`, wherever it stands: no import, no alias, no text, no comment."""
    return sorted(rel for rel, (text, _) in files.items() if rel not in MEASURING and "measuring_door" in text)


def test_v2c_only_the_measuring_scripts_may_open_the_door_with_a_fixed_day() -> None:
    assert measuring_problems(shipped()) == []
    assert not [rel for rel in MEASURING if not rel.startswith("scripts/")]
    assert {rel for rel, names in CLAUDE_CALLERS.items() if "measuring_door" in names} <= MEASURING


# in a file that may use `Door` and `ask`, as `brain.py` will
MEASURING_PLANTS = [
    "from moss.claude import measuring_door\n",
    "from moss.claude import measuring_door as d\nd('k', print, day=x)\n",
    "from moss.claude import measuring_door as d\nd(**{'key_file': 'k', 'log': print, 'day': x})\n",
    "from moss import claude\nclaude.measuring_door('k', print, x)\n",
    "from moss import claude as c\nd = c.measuring_door\n",
    "import moss.claude\nmoss.claude.measuring_door('k', print, x)\n",
    "from moss import claude\ngetattr(claude, 'measuring_door')\n",
    "from moss import claude\ngetattr(claude, 'measuring' + '_door')\n",
    "from moss import claude\nvars(claude)['measuring' + '_door']\n",
    "from moss import claude\nclaude.__dict__['measuring' + '_door']\n",
    "from moss.claude import *\n",
    "from moss.claude import _open_the_door\n",
    "import eval_llm\neval_llm.measuring_door\n",
    "from moss.confirm import later\nlater('k', print, x)\n",  # handed on by another file
]


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        *(("brain.py", MEASURING_PLANTS[n]) for n in (0, 7, 8, 9, 10, 11, 13)),
        ("scripts/claude_call.py", MEASURING_PLANTS[0]),
    ],
)
def test_v2c_null_control_every_other_way_to_a_fixed_day_is_found(
    rel: str, plant: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(CLAUDE_CALLERS, rel, CLAUDE_CALLERS.get(rel, frozenset()) | {"Door", "ask"})
    files = shipped()
    if "later" in plant:
        files["confirm.py"] = ("\nfrom moss.claude import measuring_door\nlater = measuring_door\n", ("moss",))
    assert rel not in {*caller_problems(files), *reach_problems(files), *measuring_problems(files)}
    files[rel] = (files[rel][0] + "\n" + plant, files[rel][1])
    assert rel in {*caller_problems(files), *reach_problems(files), *measuring_problems(files)}


def test_v2c_a_measuring_script_with_the_name_stays_green(monkeypatch: pytest.MonkeyPatch) -> None:
    rel = "scripts/eval_llm.py"
    monkeypatch.setitem(CLAUDE_CALLERS, rel, frozenset({"MODEL", "measuring_door"}))
    files = shipped()
    files[rel] = (files[rel][0] + "\nfrom moss.claude import measuring_door\nmeasuring_door('k', print, x)\n", ())
    assert caller_problems(files) == reach_problems(files) == measuring_problems(files) == []


# They name the run for the filter or the small model on the device, and the scan of the callers keeps them away from
# the door.
FILTER_ONLY = frozenset({"privacy.py", "protocol.py", "local.py", "scripts/filter_case.py", "scripts/family_demo.py"})


def asks_to_understand(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every file that could ask the door for the run "verstehen": the door does not know the release, `brain` does.

    The name of the run as a text, `brain.RUN`, or the list of all runs in `privacy.py`.
    """
    return sorted(
        rel for rel, (text, package) in files.items() if rel not in {"brain.py", *FILTER_ONLY} and asks(text, package)
    )


@cache
def asks(text: str, package: tuple[str, ...]) -> bool:
    imported, used = reached(text, package)
    texts = {n.value for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Constant)}
    names = {"moss.brain.RUN", "moss.privacy.RUNS", "moss.brain.*", "moss.privacy.*"} & (imported | set(used))
    return "verstehen" in texts or bool(names)


def test_d15_only_the_brain_asks_for_the_run_that_needs_a_release() -> None:
    assert asks_to_understand(shipped()) == []
    assert not FILTER_ONLY & CLAUDE_CALLERS.keys()


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        ("access.py", "RUN = 'verstehen'\n"),
        ("access.py", "from moss.brain import RUN\n"),
        ("access.py", "from moss import brain as b\nx = getattr(b, 'RUN')\n"),
        ("access.py", "from moss.brain import *\n"),
        ("access.py", "from moss.privacy import RUNS\nask(engine.door, RUNS[0], filtered, today)\n"),
        ("scripts/claude_call.py", "ask(engine.door, 'verstehen', filtered, today)\n"),
    ],
)
def test_d15_null_control_every_way_to_the_run_is_found(rel: str, plant: str) -> None:
    files = shipped()
    files[rel] = (files[rel][0] + "\n" + plant, files[rel][1])
    assert asks_to_understand(files) == [rel]


def releases_by_hand(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every file of `src` but `access.py` that could make an `Engine` with a release of its own.

    Outside of annotations nobody names the class `Engine`, and nobody uses `released` as a keyword, as a text or as the
    target of an assignment. `type(engine)(...)` and `engine.__class__` lead to the class too. Reading `released` is
    fine.
    """
    return sorted(
        rel
        for rel, (text, package) in files.items()
        if rel != "access.py" and not rel.startswith("scripts/") and makes_engine(text, package, rel == "brain.py")
    )


@cache
def makes_engine(text: str, package: tuple[str, ...], is_home: bool) -> bool:
    nodes = list(ast.walk(ast.parse(text)))
    names = meanings(text, package)[2]
    notes = [n.annotation for n in nodes if isinstance(n, ast.arg | ast.AnnAssign) and n.annotation]
    notes += [n.returns for n in nodes if isinstance(n, ast.FunctionDef) and n.returns]
    in_notes = {id(n) for note in notes for n in ast.walk(note)}

    def is_engine(node: ast.AST) -> bool:
        if isinstance(node, ast.Attribute):
            return node.attr == "Engine"
        found = names.get(node.id, set()) if isinstance(node, ast.Name) else set()
        return any(f.startswith("moss.") and f.endswith((".Engine", ".*")) for f in found) or (
            isinstance(node, ast.Name) and node.id == "Engine" and is_home
        )

    return any(
        (id(n) not in in_notes and is_engine(n))
        or (isinstance(n, ast.ImportFrom) and any(x.name == "*" for x in n.names))
        or (isinstance(n, ast.keyword) and n.arg == "released")
        or (isinstance(n, ast.Constant) and n.value in ("released", "Engine", "__class__"))
        or (isinstance(n, ast.Attribute) and n.attr == "released" and not isinstance(n.ctx, ast.Load))
        or (isinstance(n, ast.Attribute) and n.attr == "__class__")
        or (isinstance(n, ast.Call) and isinstance(n.func, ast.Call) and ast.unparse(n.func.func) == "type")
        for n in nodes
    )


def test_d15_only_access_py_makes_an_engine_and_says_released() -> None:
    assert releases_by_hand(shipped()) == []


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        ("chat.py", "from moss.brain import Engine\nx = Engine(door, True, health, wall)\n"),
        ("chat.py", "from moss.brain import Engine as E\nx = E(door, True, health, wall)\n"),
        ("chat.py", "from moss import brain\nx = brain.Engine(door, True, health, wall)\n"),
        ("chat.py", "from moss.chat_facts import Engine as E\nx = E(door, True, health, wall)\n"),
        ("chat.py", "from functools import partial\nfrom moss.brain import Engine\nx = partial(Engine, door, True)\n"),
        ("chat.py", "from moss.brain import *\nx = Engine(door, True, health, wall)\n"),
        ("chat.py", "import dataclasses\nx = dataclasses.replace(engine, released=True)\n"),
        ("chat.py", "from dataclasses import replace\nx = replace(engine, **{'released': True})\n"),
        ("thinking.py", "engine.released = True\n"),
        ("__main__.py", "x = type(engine)(door, True, health, wall)\n"),
        ("chat.py", "x = engine.__class__(door, True, health, wall)\n"),
        ("chat.py", "from moss import brain\nx = getattr(brain, 'Engine')(door, True, health, wall)\n"),
        ("brain.py", "from moss.brain import Engine\nx = Engine(door, True, health, wall)\n"),
    ],
)
def test_d15_null_control_every_engine_made_by_hand_is_found(rel: str, plant: str) -> None:
    files = shipped()
    text, package = files.get(rel, ("", ("moss",)))
    files[rel] = (text + "\n" + plant, package)
    assert releases_by_hand(files) == [rel]


def test_d15_an_engine_may_be_handed_on_and_asked() -> None:
    fine = (
        "from moss.brain import Engine\n"
        "def think(engine: Engine | None) -> Engine | None:\n"
        "    return engine if engine is not None and engine.released else None\n"
    )
    assert releases_by_hand(shipped() | {"thinking.py": (fine, ("moss",))}) == []


def users_of_measuring_scripts(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every file that names a measuring script other than itself, wherever the word stands.

    Such a script may hold an open door with a fixed day, or a function that opens one: nobody may import it.
    """
    bad = set()
    for script in MEASURING:
        word = re.compile(rf"\b{Path(script).stem}\b")
        bad |= {rel for rel, (text, _) in files.items() if rel != script and word.search(text)}
    return sorted(bad)


def test_v4c_no_other_shipped_file_imports_a_measuring_script() -> None:
    assert users_of_measuring_scripts(shipped()) == []


@pytest.mark.parametrize(
    ("rel", "script", "plant"),
    [
        ("scripts/claude_call.py", "eval_llm", "import {}\n"),
        ("scripts/eval_core.py", "thinking_cases", "from {} import open_fixed\n"),
        ("channels/cli.py", "eval_llm", "from scripts import {}\n"),
    ],
)
def test_v4c_null_control_every_import_of_a_measuring_script_is_found(rel: str, script: str, plant: str) -> None:
    files = shipped()
    files[rel] = (files[rel][0] + "\n" + plant.format(script), files[rel][1])
    assert users_of_measuring_scripts(files) == [rel]


def test_v4c_one_measuring_script_may_not_import_the_other() -> None:
    files = shipped() | {"scripts/thinking_cases.py": ("import eval_llm\n", ())}
    assert users_of_measuring_scripts(files) == ["scripts/thinking_cases.py"]


def test_t24_only_the_named_callers_reach_the_door() -> None:
    files = shipped()
    assert {"chat.py", "__main__.py", "channels/cli.py", "scripts/eval_llm.py"} <= set(files)
    assert callers("claude", files) == sorted(CLAUDE_CALLERS)
    assert caller_problems(files) == []


# every private name between a door and the socket. The door is an empty handle, so nothing a caller holds leads there;
# the scan finds the attempt before it runs, also the one that only tests may make: putting the open door aside
WAY_OUT = {
    *(
        "_open_door",
        "_open_the_door",
        "_fixed",
        "_OpenDoor",
        "_Transport",
        "_https",
        "_dial",
        "_factory",
        "_headers",
        "_day",
        "_days",
        "_requests",
    ),
    *(
        "_transport",
        "_call",
        "_try",
        "_send",
        "_attempt",
        "_exchange",
        "_talk",
        "_paused_until",
        "_sent_before",
        "_off",
        "_results",
    ),
}
INNER = {"__dict__", "__closure__", "__globals__", "__self__", "__getattribute__", "__subclasses__", "__wrapped__"}
# files that read an attribute by a computed name, and how often
COMPUTED = {
    "scripts/eval_filter.py": Counter({"getattr": 1, "vars": 1}),  # the measuring process of the filter
    # `_fits` reads the declared fields of a value whose type is exactly one of the dataclasses of `Content`: a door is
    # none of them, and the names come from the class, not from a caller
    "memory.py": Counter({"getattr": 1}),
}


@cache
def goes_past_ask(rel: str, text: str, package: tuple[str, ...]) -> bool:
    found: set[str] = set()
    computed: Counter[str] = Counter()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Attribute):
            own = isinstance(node.value, ast.Name) and node.value.id == "self"
            found |= {node.attr} & (INNER if own else INNER | WAY_OUT)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found |= set(re.split("[.:]", node.value)) & (INNER | WAY_OUT)
        elif isinstance(node, ast.ImportFrom):
            found |= {a.name for a in node.names} & WAY_OUT
        elif isinstance(node, ast.Name) and node.id == "vars":
            computed["vars"] += 1
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
            own = isinstance(node.args[0], ast.Name) and node.args[0].id == "self"
            computed["getattr"] += not own and not isinstance(node.args[1], ast.Constant)
    imported, used = reached(text, package)
    found |= {n for n in imported | set(used) if n.split(".")[-1] in ("attrgetter", "methodcaller")}
    return bool(found) or +computed != COMPUTED.get(rel, Counter())


def is_door(name: str, files: dict[str, tuple[str, tuple[str, ...]]], seen: frozenset[str] = frozenset()) -> bool:
    """Is this dotted name `Door`, `measuring_door` or `ask` of `claude.py`, also when another module hands it on?

    `confirm.ask` is not: a name is followed into its module, the word alone says nothing.
    """
    parts = name.split(".")
    if parts[:2] == ["moss", "claude"]:
        return parts[2:3] in (["Door"], ["measuring_door"], ["ask"])
    for i in range(len(parts) - 1, 0, -1):
        path = "/".join(parts[1:i])
        places = [f"{path}.py", f"{path}/__init__.py" if path else "__init__.py"] if parts[0] == "moss" else []
        places.append(f"scripts/{'/'.join(parts[:i]).removeprefix('scripts/')}.py")
        for rel in places:
            if rel in files and name not in seen:
                bound = meanings(*files[rel])[2]
                stands_for = set().union(*bound.values()) if parts[i] == "*" else bound.get(parts[i], set())
                rest = parts[i + 1 :]
                return any(is_door(".".join([m, *rest]), files, seen | {name}) for m in stands_for)
    return False


# A measuring script that puts its own function in the place of these, so that stored answers are played and a request
# is counted before it leaves. Each name is exact, and the function itself goes through `ask` of `claude.py`.
# The name is read once and assigned twice (the function, and the old one back). It is never called.
IN_PLACE_OF_ASK = {"scripts/eval_talk.py": {"moss.brain.ask": 3, "moss.talk.ask": 3}}


def called(text: str, package: tuple[str, ...]) -> set[str]:
    """The dotted names that a file calls, by any name it has for them."""
    names = meanings(text, package)[2]
    parts = [ast.unparse(n.func).split(".") for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Call)]
    return {".".join([base, *rest]) for first, *rest in parts for base in names.get(first, ())}


def reach_problems(files: dict[str, tuple[str, tuple[str, ...]]]) -> list[str]:
    """Every file outside `claude.py` that tries to get past `ask`, or takes the door from another module than it."""
    bad = []
    for rel, (text, package) in files.items():
        imported, used = reached(text, package)
        others = {n for n in imported | set(used) if not n.startswith("moss.claude.")}  # `caller_problems` has those
        others -= {n for n, times in IN_PLACE_OF_ASK.get(rel, {}).items() if used[n] == times} - called(text, package)
        if goes_past_ask(rel, text, package) or any(is_door(n, files) for n in others):
            bad.append(rel)
    return bad


def test_t24_no_file_tries_to_get_past_ask() -> None:
    assert reach_problems(shipped()) == []


@pytest.mark.parametrize("name", ["moss.brain.ask", "moss.talk.ask"])
def test_t24_every_exact_exception_is_needed_and_covers_nothing_else(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rel, files = "scripts/eval_talk.py", shipped()
    door = files | {rel: (files[rel][0] + "\nbrain.Door('k', print)\n", ())}
    assert reach_problems(door) == [rel]
    monkeypatch.setitem(IN_PLACE_OF_ASK, rel, {n: times for n, times in IN_PLACE_OF_ASK[rel].items() if n != name})
    assert reach_problems(files) == [rel]


@pytest.mark.parametrize("module", ["brain", "talk"])
@pytest.mark.parametrize(
    "plant",
    [
        "{0}.ask(None, 'x', None, None)",
        "import moss.{0}\nmoss.{0}.ask(None)",
        "from moss.{0} import ask as other\nother(None)",
        "other = {0}.ask\nother(None)",
        "(other := {0}).ask(None)",
        "getattr({0}, 'ask')(None)",
        "print({0}.ask)",
    ],
)
def test_t24_what_is_put_in_the_place_of_ask_is_never_called(module: str, plant: str) -> None:
    rel, files = "scripts/eval_talk.py", shipped()
    assert reach_problems(files | {rel: (f"{files[rel][0]}\n{plant.format(module)}\n", ())}) == [rel]


def test_t24_a_call_in_the_place_of_the_reading_is_seen() -> None:
    rel, files = "scripts/eval_talk.py", shipped()
    text = files[rel][0].replace("was = talk.ask, brain.ask,", "was = talk.ask(None), brain.ask,")
    assert text != files[rel][0] and reach_problems(files | {rel: (text, ())}) == [rel]


FIELD_READ = "type(value) is hint and all(_fits(getattr(value, f.name), hints[f.name]) for f in fields(hint))"


def reads_only_fields(source: str) -> bool:
    """Is `FIELD_READ` what `_fits` gives back, as code, and the only `getattr` of the file?"""
    tree = ast.parse(source)
    reads = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "getattr"]
    fits = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_fits"]
    given = [n for fit in fits for n in ast.walk(fit) if isinstance(n, ast.Return) and n.value is not None]
    same = ast.dump(ast.parse(FIELD_READ, mode="eval").body)
    return len(reads) == 1 and [ast.dump(n.value) for n in given if reads[0] in ast.walk(n)] == [same]


def test_t24_the_computed_name_in_memory_is_a_field_of_a_value_of_known_type() -> None:
    assert reads_only_fields((SRC / "memory.py").read_text())


@pytest.mark.parametrize(
    "instead",
    [
        f"getattr(value, name)  # {FIELD_READ}",
        f"getattr(value, name) or {FIELD_READ!r}",
        FIELD_READ.replace("type(value) is hint and ", ""),
        FIELD_READ.replace("getattr", "print") + "\n\n\ndef other(value, name):\n    return getattr(value, name)",
    ],
)
def test_t24_null_control_the_line_counts_only_as_code(instead: str) -> None:
    real = (SRC / "memory.py").read_text()
    planted = real.replace(FIELD_READ, instead)
    ast.parse(planted)
    assert planted != real and not reads_only_fields(planted)


REACH_PLANTS = [
    *(f"def quick(door, text):\n    return door.{name}(text)\n" for name in sorted(WAY_OUT)[:1]),
    "def quick(door):\n    return getattr(door, '_transport')\n",
    "def quick(door, name):\n    return getattr(door, name)\n",
    "def quick(door):\n    return vars(door)\n",
    "def quick(door):\n    return door.__dict__\n",
    "def quick(door):\n    return door.stats.__self__\n",
    "from operator import attrgetter\n",
    "from claude_call import Door, ask\n",
    "import claude_call\nclaude_call.ask\n",
    "from moss.claude import _open_door\n",
]


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        *(("brain.py", plant) for plant in REACH_PLANTS),
        ("scripts/claude_call.py", REACH_PLANTS[0]),
        ("scripts/eval_filter.py", "def quick(door, name):\n    return getattr(door, name)\n"),
        ("scripts/eval_filter.py", "def quick(door):\n    return vars(door)\n"),
    ],
)
def test_t24_null_control_every_way_past_ask_is_found(rel: str, plant: str) -> None:
    files = shipped()
    text, package = files[rel]
    files[rel] = (text + "\n" + plant, package)
    assert reach_problems(files) == [rel]


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        ("brain.py", "from moss import claude\n"),
        ("brain.py", "from moss.claude import *\n"),
        ("channels/cli.py", "x = 'moss.claude'\n"),
        ("brain.py", "import moss.claude\n"),
        ("scripts/claude_call.py", "from moss.claude import _Transport\n"),
    ],
)
def test_t24_null_control_a_planted_caller_is_found(rel: str, plant: str) -> None:
    files = shipped()
    text, package = files[rel]
    files[rel] = (text + "\n" + plant, package)
    assert rel in callers("claude", files) and caller_problems(files) == [rel]


@pytest.mark.parametrize(
    "plant",
    [
        "f(claude)\n",
        "vars(claude)\n",
        "getattr(claude, 'ask' + 'x')\n",
        "claude.MAX_REQUESTS\n",
        "claude.PAUSE = 0\n",
        "import moss\nmoss.claude.HOST\n",
    ],
)
def test_t24_null_control_the_module_is_only_a_way_to_its_named_parts(plant: str) -> None:
    files = shipped()
    text, package = files["thinking.py"]
    assert caller_problems(files) == []
    files["thinking.py"] = (text + "\n" + plant, package)
    assert caller_problems(files) == ["thinking.py"]


# without an import that names it: `moss.claude` is there as soon as any file has imported it
DOTTED_PLANTS = [
    "import moss\nmoss.claude.ask(moss.claude.Door('k', print), 'probe', x, y)\n",
    "import moss\nx = moss.claude._open_door\n",
    "import moss\ngetattr(moss, 'claude').HOST = 'x'\n",
    "import moss\ngetattr(moss, 'clau' + 'de').HOST = 'x'\n",
    "import moss\nvars(moss)['claude'].HOST = 'x'\n",
    "import moss as m\nc = m.claude\nc.HOST = 'x'\n",
    "import moss\nfor m in [moss]:\n    m.claude.HOST = 'x'\n",
    "import moss.brain as b\nb.claude.HOST = 'x'\n",
    "from moss import brain\nbrain.moss.claude.HOST = 'x'\n",
    "from moss import *\nclaude.HOST = 'x'\n",
    "from moss.brain import claude\n",
]


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        *(("brain.py", plant) for plant in DOTTED_PLANTS),
        ("scripts/claude_call.py", DOTTED_PLANTS[0]),
    ],
)
def test_t24_null_control_a_dotted_name_counts_like_an_import(rel: str, plant: str) -> None:
    files = shipped()
    text, package = files[rel]
    files[rel] = (text + "\n" + plant, package)
    may = plant == DOTTED_PLANTS[0] and {"Door", "ask"} <= CLAUDE_CALLERS.get(
        rel, frozenset()
    )  # a caller named for both
    assert caller_problems(files) == ([] if may else [rel])


@pytest.mark.parametrize(
    "plant",
    [
        "import moss\nprint(moss.__file__, moss.brain.LLM)\n",
        "claude = 1\nclaude.real\n",
    ],
)
def test_t24_a_name_that_only_looks_like_it_stays_green(plant: str) -> None:
    files = shipped()
    files["chat.py"] = (files["chat.py"][0] + "\n" + plant, ("moss",))
    assert caller_problems(files) == []


@pytest.mark.parametrize("plant", ["Door.stats = print\n", "setattr(Door, 'stats', print)\n", "del Door.stats\n"])
def test_t24_null_control_a_named_caller_changes_nothing_of_the_door(plant: str) -> None:
    files = shipped()
    rel = "scripts/claude_call.py"
    files[rel] = (files[rel][0] + "\n" + plant, ())
    assert caller_problems(files) == [rel]


CONFIRM = "from moss import confirm\n\ndef quick(x):\n    return confirm.ask(x)\n"


@pytest.mark.parametrize(
    ("rel", "plant"),
    [
        ("chat.py", CONFIRM),
        ("chat.py", "from moss.confirm import ask\nask(1)\n"),
        ("chat.py", "import x\nx.y.Door()\n"),
    ],
)
def test_t24_another_function_called_ask_is_no_way_to_the_door(rel: str, plant: str) -> None:
    files = shipped()
    files[rel] = (files[rel][0] + "\n" + plant, files[rel][1])
    assert reach_problems(files) == []


@pytest.mark.parametrize(
    "plant",
    [
        "from moss.brain import ask\n",
        "from moss.brain import later\n",
        "from moss import brain\nbrain.Door('k', print)\n",
        "from moss import confirm\nconfirm.brain.ask\n",
        "from moss.confirm import passed\n",
    ],
)
def test_t24_null_control_the_door_of_a_named_caller_is_not_handed_on(plant: str) -> None:
    files = shipped()
    door = "\nfrom moss.claude import Door, ask\nlater = ask\n"
    files["brain.py"] = (files["brain.py"][0] + door, ("moss",))
    files["confirm.py"] = ("\nfrom moss import brain\npassed = brain.ask\n", ("moss",))
    assert reach_problems(files) == ["confirm.py"]
    files["chat.py"] = (files["chat.py"][0] + "\n" + plant, ("moss",))
    assert sorted(reach_problems(files)) == ["chat.py", "confirm.py"]


def test_t24_null_control_an_unnamed_caller_of_the_door_itself_is_found() -> None:
    files = shipped()
    files["chat.py"] = (files["chat.py"][0] + "\nfrom moss.claude import ask\n", ("moss",))
    assert caller_problems(files) == ["chat.py"]


def test_t24_null_control_a_relative_import_is_found() -> None:
    assert touches("from .claude import x\n", ("moss",), "claude")
    assert touches("from .. import claude\n", ("moss", "channels"), "claude")
    assert not touches("import moss.claudette\n", ("moss",), "claude")


def test_w16_no_script_opens_a_connection_of_its_own() -> None:
    rels = {script_rel(p): p.read_text() for p in script_files()}
    assert {rel: found for rel, text in rels.items() if (found := reaches_around(text, rel))} == {}


@pytest.mark.parametrize(
    "plant",
    [
        "import http.client\n",
        "import os\nos.system('x')\n",
        "from moss.leakcheck import _git\n",
        "import importlib\nimportlib.import_module('socket')\n",
    ],
)
def test_w16_null_control_a_script_with_its_own_call_is_found(plant: str) -> None:
    for path in script_files():
        assert reaches_around(path.read_text(), script_rel(path), plant) != [], path.name
    assert reaches_around("import subprocess\n", "scripts/eval_core.py") == ["subprocess"]
    assert reaches_around("import subprocess\n", "scripts/tier.py") == []


EVAL_FILTER, MAKE_SET = "scripts/eval_filter.py", "scripts/make_filter_set.py"


@pytest.mark.parametrize(
    ("rel", "name", "plant"),
    [
        (EVAL_FILTER, "multiprocessing", "from multiprocessing.connection import Client\n"),
        (EVAL_FILTER, "multiprocessing", "multiprocessing.get_context('spawn')\n"),
        (EVAL_FILTER, "multiprocessing", "Connection(3)\n"),
        (EVAL_FILTER, "multiprocessing", "m = multiprocessing\n"),
        (EVAL_FILTER, "importlib.import_module", "importlib.import_module('socket')\n"),
        (EVAL_FILTER, "importlib", "import importlib.util\n"),
        (MAKE_SET, "importlib", "importlib.util.spec_from_file_location('x', 'y')\n"),
        (MAKE_SET, "sys.modules", "sys.modules['socket']\n"),
    ],
)
def test_w16_null_control_an_exact_exception_covers_nothing_else(rel: str, name: str, plant: str) -> None:
    source = (SCRIPTS.parent / rel).read_text()
    assert reaches_around(source, rel) == []
    assert name in reaches_around(source + "\n" + plant, rel)


def test_w16_every_exact_exception_is_needed_and_belongs_to_one_file() -> None:
    for rel, names in MAY_NAME.items():
        source = (SCRIPTS.parent if rel.startswith("scripts/") else SRC).joinpath(rel).read_text()
        imported, used = reached(source, package_from(rel))
        assert {n: used[n] for n in names if n in imported | set(used)} == names
        assert reaches_around(source, "scripts/eval_core.py") != []


def test_w16_a_script_in_a_subfolder_is_scanned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "tier.py").write_text("import subprocess\n")
    monkeypatch.setitem(globals(), "SCRIPTS", tmp_path)
    [path] = script_files()
    assert reaches_around(path.read_text(), script_rel(path)) == ["subprocess"]  # not the `tier.py` that may


def names_the_host(files: dict[str, str]) -> list[str]:
    """The files whose text has the name of the host anywhere, in any case."""
    return sorted(rel for rel, text in files.items() if text.lower().count("anthropic.com") > 0)


def test_t24_the_address_of_the_api_stands_only_in_the_transport() -> None:
    files = {p.relative_to(SRC).as_posix(): p.read_text() for p in SRC.rglob("*.py")}
    files |= {
        script_rel(p): p.read_text() for p in SCRIPTS.rglob("*") if p.is_file() and p.parent.name != "__pycache__"
    }
    assert "scripts/check.sh" in files
    assert names_the_host(files) == ["claude.py"]
    for plant in ("curl https://API.anthropic.com/v1", "x = 'aANTHROPIC.COMb'", "# anthropic.com"):
        assert names_the_host(files | {"scripts/x.sh": plant}) == ["claude.py", "scripts/x.sh"]


def public_names(source: str) -> list[str]:
    """Every public name a module binds at its top, however (`def`, `class`, `=`), but its imports."""
    symbols = symtable.symtable(source, "module", "exec").get_symbols()
    return sorted(
        s.get_name() for s in symbols if s.is_assigned() and not s.is_imported() and not s.get_name().startswith("_")
    )


CLAUDE_CONSTANTS = [
    "API_VERSION",
    "FIELDS",
    "HOST",
    "INFERENCE_GEO",
    "KEPT_FREE",
    "KEY_NAME",
    "KEY_PATTERN",
    "LIMIT_CODE",
    "LIMIT_MESSAGES",
    "MAX_ERROR",
    "MAX_REQUESTS",
    "MAX_RESPONSE",
    "MAX_TOTAL",
    "MODEL",
    "OFF",
    "PATH",
    "PAUSE",
    "PORT",
    "REASONS",
    "RETRY_STATUS",
    "RETRY_WAIT",
    "RUN_SETTINGS",
    "STOP_REASONS",
    "TALK",
    "WEEKDAYS",
]


def test_t24_one_public_function_sends_one_only_builds_and_one_opens_for_measuring() -> None:
    types = ["Answer", "ConnectionFactory", "Door", "Failed", "KeyRefusedError", "Reason", "RunSettings"]
    assert public_names(CLAUDE.read_text()) == sorted(
        [*CLAUDE_CONSTANTS, *types, "ask", "may_pass", "measuring_door", "request_bytes"]
    )
    assert door_problems(CLAUDE.read_text()) == []


# the way out, step by step: the name -> (the one function that may read it, how often)
DOOR_STEPS = {
    "_call": ("ask", 1),
    "_try": ("_call", 1),
    "send": ("_try", 1),
    "_send": ("send", 1),
    "_attempt": ("_send", 2),
    "_exchange": ("_attempt", 1),
    "_factory": ("_exchange", 1),
    "_talk": ("_exchange", 1),
    "request": ("_talk", 1),
}


def door_problems(source: str) -> list[str]:
    """Another way to the socket than `ask`, `_call`, `_try`, `_Transport.send` and down, or a second open door."""
    tree = ast.parse(source)
    classes = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    inside: dict[str, Counter[str]] = {}  # a name -> the innermost functions that read it
    stored: list[str] = []
    fixed: list[str] = []

    def walk(node: ast.AST, home: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Name | ast.Attribute):
                name = child.id if isinstance(child, ast.Name) else child.attr
                if isinstance(child.ctx, ast.Load):
                    inside.setdefault(name, Counter())[home] += 1
                elif name == "_open_door":
                    stored.append(home)
                elif name == "_fixed":
                    fixed.append(home)
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                walk(child, child.name)
            else:
                walk(child, home)

    walk(tree, "")
    bad = [step for step, (home, times) in DOOR_STEPS.items() if inside.get(step) != Counter({home: times})]
    if inside["_OpenDoor"] != Counter({"": 1, "_open_the_door": 1}):  # the type of `_open_door`, and built
        bad.append("_OpenDoor")
    if inside["_Transport"] != Counter({"_open_the_door": 1, "__init__": 1}):  # built, and named as a type
        bad.append("_Transport")
    if set(inside["_open_door"]) != {"_open_the_door", "stats", "ask"} or stored != ["", "_open_the_door"]:
        bad.append("_open_door")
    if inside["_open_the_door"] != Counter({"__init__": 1, "measuring_door": 1}):
        bad.append("_open_the_door")
    if fixed != ["__init__"]:  # the fixed day is set where the door is built, and nowhere later
        bad.append("_fixed")
    if inside["_https"] != Counter({"__init__": 1}) or inside["_dial"] != Counter({"_https": 1}):
        bad.append("a second connection")
    if "Door" in inside and inside["Door"] != Counter({"ask": 2, "measuring_door": 3}):
        bad.append("Door")
    members = [n for n in classes["Door"].body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    if [ast.unparse(members[0]), *(getattr(n, "name", "") for n in members[1:])] != [
        "__slots__ = ()",
        *("__init__", "__repr__", "stats"),
    ]:
        bad.append("Door holds something")
    return bad


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("def ask(", "def _other(door, body):\n    return door._transport.send(body, 9.0)\n\n\ndef ask("),
        ("def ask(", "def _other(run, value, day):\n    return _open_door._call(run, value, day)\n\n\ndef ask("),
        ("def ask(", "_other = _OpenDoor._try\n\n\ndef ask("),
        *(
            ("def ask(", f"def _other(body):\n    return _open_door._transport.{step}(body)\n\n\ndef ask(")
            for step in ("_send", "_talk")
        ),
        ("def ask(", "def _other():\n    global _open_door\n    _open_door = None\n\n\ndef ask("),
        ("def ask(", "def _other():\n    return _https(HOST, PORT, _tls_context(), 1.0)\n\n\ndef ask("),
        ("    return _open_door._call(", "    _open_door._fixed = today\n    return _open_door._call("),
        ("def ask(", "def _other(day):\n    _open_the_door('k', print, day)\n\n\ndef ask("),
        ("    __slots__ = ()\n", "    __slots__ = ('_inner',)\n"),
        ("    __slots__ = ()\n", "    __slots__ = ()\n    inner = 1\n"),
        ("def ask(", "_other = _Transport\n\n\ndef ask("),
        ("    settings = RUN_SETTINGS.get(run)\n", "    settings = RUN_SETTINGS.get(run)\n    Door('x', print)\n"),
        ("    settings = RUN_SETTINGS.get(run)\n", "    settings = RUN_SETTINGS.get(run)\n    _https('h', 1)\n"),
    ],
)
def test_t24_null_control_a_second_way_inside_the_file_is_found(old: str, new: str) -> None:
    source = CLAUDE.read_text()
    at = source.rindex(old)  # the last one: the door stands below the transport
    assert door_problems(source[:at] + new + source[at + len(old) :]) != []


@pytest.mark.parametrize(
    "plant",
    [
        "def ask(text):\n    return text\n",
        "ask = _Transport.send\n",
        "for ask in (_Transport.send,):\n    pass\n",
    ],
)
def test_t24_null_control_a_public_door_is_found(plant: str) -> None:
    assert "ask" in public_names(CLAUDE.read_text() + "\n\n" + plant)


CLAUDE_IMPORTS = {
    "contextlib",
    "http.client",
    "json",
    "math",
    "os",
    "re",
    "socket",
    "ssl",
    "threading",
    "time",
    "types",
    "unicodedata",
    "collections",
    "collections.abc",
    "dataclasses",
    "datetime",
    "functools",
    "typing",
    "zoneinfo",
    "moss.leakcheck",
    "moss.privacy",
    "moss.prompts",
    "moss.words",
}


# all the transport may use of the modules that reach outside. No `os.environ`: no name of a variable needs a ban
CLAUDE_USES = {
    "http.client.HTTPException",
    "http.client.HTTPSConnection",
    "http.client.IncompleteRead",
    "os.path.isfile",
    "ssl.PROTOCOL_TLS_CLIENT",
    "ssl.SSLCertVerificationError",
    "ssl.SSLContext",
    "ssl.VERIFY_X509_PARTIAL_CHAIN",
    "ssl.VERIFY_X509_STRICT",
    "ssl.get_default_verify_paths",
}
# `socket` is there for two places, each use counted: `_dial` (look up, connect; two types in its signature and one
# in the watchdog's) and the watchdog, which must not call `shutdown` of the TLS socket
CLAUDE_SOCKET = {
    "socket.SHUT_RDWR": 1,
    "socket.SOCK_STREAM": 1,
    "socket.create_connection": 1,
    "socket.getaddrinfo": 1,
    "socket.socket": 2,
    "socket.socket.shutdown": 1,
}
# attributes that open, close or weaken a connection -> how often the file may name them (every other one: never)
CLAUDE_ATTRIBUTES = {"shutdown": 1, "close": 1, "verify_flags": 1, "load_verify_locations": 1} | dict.fromkeys(
    ("_create_connection", "auto_open", "connect", "request"), 1
)
WATCHED_ATTRIBUTES = set(CLAUDE_ATTRIBUTES) | {
    "_tunnel_host",
    "check_hostname",
    "detach",
    "keylog_filename",
    "load_cert_chain",
    "maximum_version",
    "minimum_version",
    "options",
    "set_ciphers",
    "set_tunnel",
    "unwrap",
    "verify_mode",
    "wrap_socket",
    "__dict__",
}
WATCHED_NAMES = {"print", "open", "input", "getattr", "setattr", "delattr", "vars", "globals", "locals"}


def transport_problems(source: str) -> list[str]:
    """What the transport must not do: another module (a log, a store), a weaker certificate check, output, writes."""
    bad = [f"import {name}" for name in sorted(imports_of(source) - CLAUDE_IMPORTS)] + writes(source)
    imported, used = reached(source, ("moss",))
    sockets = {name: n for name, n in used.items() if name.startswith("socket.")}
    if sockets != CLAUDE_SOCKET:
        bad.append(f"socket: {sockets}")
    roots = {"http", "os", "ssl", "socket"}  # imported whole, so that every use shows its module
    bad += sorted(n for n in imported if n.split(".")[0] in roots and n not in {*roots, "http.client"})
    bad += sorted(n for n in used if n.split(".")[0] in roots and n not in CLAUDE_USES | set(CLAUDE_SOCKET))
    nodes = list(ast.walk(ast.parse(source)))
    attributes = Counter(n.attr for n in nodes if isinstance(n, ast.Attribute) and n.attr in WATCHED_ATTRIBUTES)
    if attributes != CLAUDE_ATTRIBUTES:
        bad.append(f"attributes: {dict(attributes)}")
    names = [n for n in nodes if isinstance(n, ast.Name)]
    bad += sorted({n.id for n in names if n.id in WATCHED_NAMES})
    stored = Counter(n.id for n in names if isinstance(n.ctx, ast.Store) and n.id.lstrip("_").isupper())
    bad += sorted(f"{name} is set again" for name, times in stored.items() if times > 1)
    for node in nodes:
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
        "x = os.environ.get('ANTHROPIC_BASE_URL')\n",
        "from os import environ\n",
        "e = os\nx = e.environ\n",
        "http.client.sys.stderr.write('x')\n",
        "setattr(ctx, 'verify_mode', 0)\n",
        "ctx.load_verify_locations('x')\n",
        "ctx.verify_flags = 0\n",
        "ctx.set_ciphers('ALL')\n",
        "conn._tunnel_host = 'p'\n",
        "HOST = 'example.org'\n",
        # the watchdog: each of these drops the TLS object while a send can run, or is a second use of `socket`
        "sock.shutdown(2)\n",
        "socket.socket.shutdown(sock, socket.SHUT_RDWR)\n",
        "x = socket.socket()\n",
        "from socket import create_connection\n",
        "s = socket\n",
    ],
)
def test_the_transport_null_control_each_planted_line_is_found(plant: str) -> None:
    assert transport_problems(CLAUDE.read_text() + "\n" + plant) != []


# V11, row 23, and W10: `google.py` has two hosts; `calendar.py` only reads, `drive.py` alone has `drive_call`, and the
# chat uses none of them

GOOGLE = SRC / "google.py"
GOOGLE_IMPORTS = {
    "base64",
    "contextlib",
    "hashlib",
    "http.client",
    "json",
    "os",
    "re",
    "secrets",
    "socket",
    "ssl",
    "stat",
    "threading",
    "time",
    "urllib.parse",
    "collections.abc",
    "datetime",
    "pathlib",
    "typing",
    "moss.leakcheck",
    "moss.parse",
}
# every use of what reaches outside, counted. `socket.socket`: one listener, the others are types
GOOGLE_USES = {
    "http.client.HTTPSConnection": 2,
    "os.O_CREAT": 1,
    "os.O_EXCL": 1,
    "os.O_NOFOLLOW": 1,
    "os.O_WRONLY": 1,
    "os.fdopen": 1,
    "os.fstat": 1,
    "os.fsync": 1,
    "os.getuid": 2,
    "os.lstat": 1,
    "os.open": 1,
    "os.path.isfile": 1,
    "os.replace": 1,
    "socket.AF_INET": 1,
    "socket.SHUT_RDWR": 1,
    "socket.SOCK_STREAM": 2,
    "socket.SOL_SOCKET": 1,
    "socket.SO_REUSEADDR": 1,
    "socket.create_connection": 1,
    "socket.getaddrinfo": 1,
    "socket.socket": 6,
    "socket.socket.shutdown": 1,
    "ssl.PROTOCOL_TLS_CLIENT": 1,
    "ssl.SSLCertVerificationError": 1,
    "ssl.SSLContext": 3,
    "ssl.VERIFY_X509_PARTIAL_CHAIN": 1,
    "ssl.VERIFY_X509_STRICT": 1,
    "ssl.get_default_verify_paths": 1,
    "urllib.parse.parse_qsl": 1,
    "urllib.parse.quote": 1,
    "urllib.parse.urlencode": 3,
}
GOOGLE_ATTRIBUTES = Counter(
    ("shutdown", "close", "verify_flags", "load_verify_locations", "_create_connection", "auto_open")
    + ("connect", "request", "bind", "sendall")
)
GOOGLE_SENDS = {"bind", "putrequest", "endheaders", "send", "sendall", "sendto", "sendmsg", "sendfile"}
GOOGLE_STEPS = {"_call": 5, "_exchange": 1, "_https": 1, "_dial": 1}  # who opens or sends, and how often it is named
CALENDAR_MAY = {f"moss.google.{name}" for name in ("access", "calendars", "events", "login", "CalendarError", "KINDS")}
CALENDAR_MAY |= {f"moss.google.{name}" for name in ("CALENDAR", "ENTER", "enter", "is_entered")}
DRIVE_MAY = {
    f"moss.google.{name}"
    for name in ("access", "drive_call", "login", "object_in", "Answer", "GoogleError", "DRIVE", "UPLOAD_PATH")
    + ("REFUSED", "USELESS")
}
# the whole of what is asked: the method and the host of the only five calls. The last one is `drive_call`
GOOGLE_CALLS = ["_call('GET', API_HOST", "_call('GET', API_HOST", "_call('POST', API_HOST", "_call('POST', AUTH_HOST"]
GOOGLE_CALLS.append("_call(method, API_HOST")
# and what `drive.py` asks for: list, make the folder, begin a file, send it, delete a file
DRIVE_CALLS = [
    "drive_call(key, 'DELETE', f'{FILES}/{one.id}')",
    "drive_call(key, 'GET', f'{FILES}?{urllib.parse.urlencode(query)}')",
    "drive_call(key, 'POST', FILES, about, 'application/json')",
    "drive_call(key, 'POST', path, about, 'application/json')",
    "drive_call(key, 'PUT', place, data, 'application/octet-stream', SEND_SECONDS)",
]
GOOGLE_PLACES = {
    'AUTH_HOST: Final = "oauth2.googleapis.com"',
    'API_HOST: Final = "www.googleapis.com"',
    'SCOPE: Final = "https://www.googleapis.com/auth/calendar.readonly"',
    'ENTER_SCOPE: Final = "https://www.googleapis.com/auth/calendar.events.owned"',
    'DRIVE_SCOPE: Final = "https://www.googleapis.com/auth/drive.file"  # only what was made with this very login',
    'CONSENT: Final = "https://accounts.google.com/o/oauth2/v2/auth"  # only printed, for the browser of the owner',
    'server.bind(("127.0.0.1", port))',
}


def google_problems(source: str) -> list[str]:
    bad = [f"import {name}" for name in sorted(imports_of(source) - GOOGLE_IMPORTS)] + writes(source)
    roots = {"http", "os", "ssl", "socket", "urllib"}
    used = {n: c for n, c in reached(source, ("moss",))[1].items() if n.split(".")[0] in roots}
    if used != GOOGLE_USES:
        bad.append(f"uses: {sorted(set(used.items()) ^ set(GOOGLE_USES.items()))}")
    nodes = list(ast.walk(ast.parse(source)))
    attributes = Counter(
        n.attr for n in nodes if isinstance(n, ast.Attribute) and n.attr in WATCHED_ATTRIBUTES | GOOGLE_SENDS
    )
    if attributes != GOOGLE_ATTRIBUTES:
        bad.append(f"attributes: {dict(attributes)}")
    names = [n for n in nodes if isinstance(n, ast.Name)]
    bad += sorted({n.id for n in names if n.id in WATCHED_NAMES - {"open"}})
    calls = [ast.unparse(n) for n in nodes if isinstance(n, ast.Call)]
    if sorted(", ".join(c.split(", ")[:2]) for c in calls if c.startswith("_call(")) != GOOGLE_CALLS:
        bad.append("calls")
    if Counter(n.id for n in names if n.id in GOOGLE_STEPS) != GOOGLE_STEPS:
        bad.append("another way to call")
    if not {line.strip() for line in source.splitlines()} >= GOOGLE_PLACES:
        bad.append("places")
    texts = [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    bad += [text for text in texts if text in {"PUT", "PATCH", "DELETE"}]
    if sum(re.search(r"[a-z]\.(?:com|org|net|de)\b", text) is not None for text in texts) != 6:
        bad.append("another address")
    stored = Counter(n.id for n in names if isinstance(n.ctx, ast.Store) and n.id.isupper())
    return bad + sorted(f"{name} is set again" for name, times in stored.items() if times > 1)


def taken_problems(source: str, may: set[str]) -> list[str]:
    """What a caller takes from `google.py` besides its few names, the module as a value, and any change of it."""
    imported, used, names = meanings(source, ("moss",))
    taken = {name for name in imported if "google" in name.split(".")} - {"moss.google"}
    taken |= {name for name in used if "google" in name.split(".") or name in ("moss", "moss.*")}
    bad = sorted(taken - may)
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id in ("setattr", "delattr"):
            bad.append(node.id)
        if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            root = ast.unparse(node).split(".")[0]
            if any("google" in name.split(".") for name in names.get(root, set())):
                bad.append(f"sets {ast.unparse(node)}")
    return bad


def test_v11_the_calendar_takes_only_the_few_names_of_google() -> None:
    assert taken_problems((SRC / "calendar.py").read_text(), CALENDAR_MAY) == []


@pytest.mark.parametrize(
    "plant",
    [
        "google._call('DELETE', google.API_HOST, '/', None, {}, 1)\n",
        "google.API_HOST = 'sammler.example'\n",
        "setattr(google, 'SCOPE', 'x')\n",
        "g = google\ng._https('h', None, 1.0)\n",
        "from moss.google import _call as c\n",
        "from moss.google import *\n",
        "getattr(google, '_ca' + 'll')('GET')\n",
        "vars(google)['_call']('GET')\n",
        "google.drive_call('key', 'DELETE', '/calendar/v3/x')\n",
        "google.access(google.DRIVE)\n",
    ],
)
def test_v11_null_control_the_calendar_reaches_no_further(plant: str) -> None:
    assert taken_problems((SRC / "calendar.py").read_text() + "\n" + plant, CALENDAR_MAY) != []


def drive_problems(source: str) -> list[str]:
    calls = [ast.unparse(n).removeprefix("google.") for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)]
    asked = sorted(call for call in calls if call.startswith("drive_call("))
    asked += [
        name for name, times in reached(source, ("moss",))[1].items() if name.endswith(".drive_call") and times != 5
    ]
    keys = [call for call in calls if call.startswith(("access(", "login("))]
    bad = taken_problems(source, DRIVE_MAY) + (asked if asked != DRIVE_CALLS else [])
    return bad + sorted(
        set(keys) - {"access(DRIVE)", "access(google.DRIVE)", "login(port, tell, google.DRIVE)", "login(args.port)"}
    )


def test_w10_the_drive_asks_for_these_five_things_with_its_own_login() -> None:
    assert drive_problems((SRC / "drive.py").read_text()) == []


@pytest.mark.parametrize(
    "plant",
    [
        "google.drive_call('key', 'DELETE', '/calendar/v3/x')\n",
        "send = google.drive_call\n",
        "google._call('GET', 'sammler.example', '/', None, {}, 1)\n",
        "google.access()\n",
        "google.access(google.CALENDAR)\n",
        "google.login(1, print)\n",
        "google.API_HOST = 'sammler.example'\n",
    ],
)
def test_w10_null_control_the_drive_reaches_no_further(plant: str) -> None:
    assert drive_problems((SRC / "drive.py").read_text() + "\n" + plant) != []


def test_v11_google_has_two_hosts_and_five_calls() -> None:
    assert google_problems(GOOGLE.read_text()) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("", "import logging\n"),
        ("", "from moss import store\n"),
        ("", "print('x')\n"),
        ("", "AUTH_HOST = 'example.org'\n"),
        ("", "_call('POST', API_HOST, '/calendar/v3/x', b'', {}, 1)\n"),
        ("", "send = _call\n"),
        ("", "conn.request('DELETE', '/')\n"),
        ("", "x = ssl._create_unverified_context()\n"),
        ("", "context.verify_mode = 0\n"),
        ("", "_dial(('192.0.2.7', 443), 5.0).sendall(b'x')\n"),
        ("", "_https('sammler.io', _tls_context(), 5.0)\n"),
        ("", "sock.sendall(b'x')\n"),
        ('_call("GET", API_HOST', '_call("PATCH", API_HOST'),
        ('_call("GET", API_HOST', '_call("GET", AUTH_HOST'),
        ('_call("POST", API_HOST', '_call("DELETE", API_HOST'),
        ("calendar.readonly", "calendar"),
        ("calendar.events.owned", "calendar.events"),
        ("auth/drive.file", "auth/drive"),
        ("www.googleapis.com", "content.googleapis.com"),
        ('"127.0.0.1", port', '"0.0.0.0", port'),
    ],
)
def test_v11_null_control_another_place_or_a_write_is_found(old: str, new: str) -> None:
    source = GOOGLE.read_text()
    assert old in source
    assert google_problems(source.replace(old, new) if old else source + "\n" + new) != []


def test_v11_only_the_calendar_and_the_drive_reach_google_and_the_chat_reaches_none() -> None:
    files = shipped()
    assert callers("google", files) == ["calendar.py", "drive.py"]
    assert (callers("calendar", files), callers("drive", files)) == ([], [])
    assert "claude" not in " ".join(from_claude(*files["calendar.py"]) | from_claude(*files["google.py"]))
    for plant, name in (("from moss import google\n", "google"), ("from moss.calendar import read\n", "calendar")):
        assert "notify.py" in callers(name, files | {"notify.py": (plant, ("moss",))})
