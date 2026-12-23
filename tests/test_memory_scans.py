"""Part V3, row T2: who may call what, read from the source. Every rule has plants that must be found."""

import ast
import re
from pathlib import Path

import pytest

import moss

SRC = Path(moss.__file__).parent

# name -> the only places that may refer to it, as (file, function)
HOMES: dict[str, set[tuple[str, str]]] = {
    "activate": {("confirm.py", "answer")},
    "reject": {("confirm.py", "answer")},
    "forget": {("confirm.py", "answer")},
    "put_question": {("confirm.py", "ask"), ("confirm.py", "_replace")},
    "take_question": {
        ("confirm.py", "answer"),
        ("confirm.py", "drop_question"),
        ("confirm.py", "_replace"),
    },
    "waiting_question": {("confirm.py", "_open")},
    "drop_question": {("scheduler.py", "_drop_question")},
}
CHAT_MODULES = {"chat.py", "chat_plans.py", "chat_family.py", "chat_known.py"}  # may ask the short question
TABLES = ("entry", "plan", "step", "rhythm", "stock", "fact", "word", "question", "notice", "app_meta")
TABLES += ("person_member", "asking", "asked_topic")
SQL = re.compile(rf"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+[\"\[`]?(?:{'|'.join(TABLES)})\b")
SQL_HOMES = {"store.py", "memory.py"}
PERSON = {"viewer", "actor", "member_id", "created_by"}
# No person: lists for the filter, facts about moss itself, and the cleaning of the file.
WITHOUT_PERSON = {"names", "called_names", "lists_intact", "marker", "set_marker", "checkup_marks"}


def real_sources() -> dict[str, str]:
    return {p.relative_to(SRC).as_posix(): p.read_text(encoding="utf-8") for p in SRC.rglob("*.py")}


def references(tree: ast.Module) -> list[tuple[str, str]]:
    """Every (name, innermost function) that is used, called or not: an alias is a way around a scan for calls."""
    found: list[tuple[str, str]] = []

    def walk(node: ast.AST, where: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            where = node.name
        if isinstance(node, ast.Attribute):
            found.append((node.attr, where))
        elif isinstance(node, ast.Name):
            found.append((node.id, where))
        elif isinstance(node, ast.ImportFrom):
            found.extend((alias.name, where) for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in HOMES:
            found.append((f"'{node.value}'", where))
        for child in ast.iter_child_nodes(node):
            walk(child, where)

    walk(tree, "")
    return found


def call_problems(files: dict[str, str]) -> list[str]:
    out = []
    for name, source in files.items():
        tree = ast.parse(source)
        for ref, where in references(tree):
            if ref in HOMES and (name, where) not in HOMES[ref]:
                out.append(f"{name}: {ref} in {where}")
        for node in ast.walk(tree):
            asks = (isinstance(node, ast.Attribute) and node.attr == "ask") or (
                isinstance(node, ast.ImportFrom)
                and any(a.name == "ask" for a in node.names)
                and not (name == "brain.py" and node.module == "moss.claude")  # the question to Claude, not to a parent
            )
            if asks and name not in CHAT_MODULES:
                out.append(f"{name}: ask")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
                if any(isinstance(a, ast.Constant) and a.value in {*HOMES, "ask"} for a in node.args):
                    out.append(f"{name}: getattr")
    return out


def sql_problems(files: dict[str, str]) -> list[str]:
    return [
        f"{name}: {node.value[:40]}"
        for name, source in files.items()
        if name not in SQL_HOMES
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL.search(node.value)
    ]


def person_problems(source: str) -> list[str]:
    """Public functions of `memory` that take the connection but no person, or a person with a default."""
    out = []
    for func in ast.parse(source).body:
        if not isinstance(func, ast.FunctionDef) or func.name.startswith("_") or func.name in WITHOUT_PERSON:
            continue
        args = func.args
        plain = [*args.posonlyargs, *args.args]
        required = plain[: len(plain) - len(args.defaults)]
        required += [a for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
        if plain and plain[0].arg == "conn" and not PERSON & {a.arg for a in required}:
            out.append(func.name)
    return out


def test_t2_the_real_tree_is_clean() -> None:
    files = real_sources()
    assert call_problems(files) == []
    assert sql_problems(files) == []
    assert person_problems(files["memory.py"]) == []


def test_t2_positive_control_the_scan_sees_the_real_places() -> None:
    files = real_sources()
    seen = {
        (ref, name, where)
        for name, source in files.items()
        for ref, where in references(ast.parse(source))
        if ref in HOMES
    }
    assert seen == {(ref, *home) for ref, homes in HOMES.items() for home in homes}
    assert SQL.search(files["memory.py"]) and SQL.search(files["store.py"])
    assert person_problems(files["memory.py"].replace("viewer: Viewer", "who: Viewer")) != []


@pytest.mark.parametrize(
    ("name", "plant"),
    [
        ("app.py", "def f(c):\n    memory.activate(c, 1, 1, 0)\n"),
        ("chat.py", "def f(c):\n    memory.forget(c, 1, entry_id=1)\n"),
        ("chat.py", "from moss.memory import reject as r\n"),
        ("chat.py", "go = memory.activate\n"),
        ("chat.py", "def f(c):\n    return getattr(memory, 'forget')(c, 1)\n"),
        ("confirm.py", "def offer_x(c):\n    memory.activate(c, 1, 1, 0)\n"),
        ("memory.py", "def tidy(conn, member_id):\n    forget(conn, member_id, entry_id=1)\n"),
        ("scheduler.py", "def f(c):\n    confirm.ask(c, 1, 'forget', 0, entry_id=1)\n"),
        ("scheduler.py", "from moss.confirm import ask\n"),
        ("scheduler.py", "from moss.claude import ask\n"),
        ("brain.py", "from moss.confirm import ask\n"),
        ("chat.py", "def f(c, q):\n    memory.put_question(c, 1, q)\n"),
        ("app.py", "def f(c):\n    memory.take_question(c, 1)\n"),
        # part V9 (F30): its files may ask, and `chat_facts` not even that
        ("chat_facts.py", "def f(c):\n    memory.activate(c, 1, 1, 0)\n"),
        ("chat_facts.py", "def f(c):\n    memory.forget(c, 1, entry_id=1)\n"),
        ("chat_facts.py", "def f(c):\n    confirm.ask(c, 1, 'forget', 0, entry_id=1)\n"),
        ("chat_family.py", "def f(c):\n    memory.activate(c, 1, 1, 0)\n"),
        ("chat_known.py", "def f(c):\n    memory.forget(c, 1, entry_id=1)\n"),
    ],
)
def test_t2_null_control_a_planted_call_is_found(name: str, plant: str) -> None:
    files = real_sources()
    files[name] += "\n\n" + plant
    assert len(call_problems(files)) >= 1


@pytest.mark.parametrize(
    "plant",
    [
        "def f(c):\n    c.execute(\"UPDATE entry SET status = 'active'\")\n",
        'def f(c):\n    c.execute("SELECT name FROM fact")\n',
        'def f(c):\n    c.execute("INSERT INTO app_meta VALUES (1, 2)")\n',
        'def f(c, x):\n    c.execute(f"SELECT {x} FROM  plan")\n',
        'def f(c):\n    c.execute("DELETE FROM asked_topic")\n',
    ],
)
def test_t2_null_control_planted_sql_is_found(plant: str) -> None:
    for name in ("chat.py", "chat_facts.py", "chat_family.py", "chat_known.py"):
        files = real_sources()
        files[name] += "\n\n" + plant
        assert len(sql_problems(files)) == 1, name


@pytest.mark.parametrize(
    "plant",
    [
        "def all_plans(conn):\n    return ()\n",
        "def all_plans(conn, viewer=None):\n    return ()\n",
        "def all_plans(conn, *, viewer='shared'):\n    return ()\n",
    ],
)
def test_t2_null_control_a_function_without_a_person_is_found(plant: str) -> None:
    assert person_problems(real_sources()["memory.py"] + "\n\n" + plant) == ["all_plans"]


def test_t2_a_function_with_a_person_is_fine() -> None:
    plant = "def all_plans(conn, *, viewer):\n    return ()\n"
    assert person_problems(real_sources()["memory.py"] + "\n\n" + plant) == []


# ---- only `chat.respond` answers ----

CALLED_BY_CHAT = (
    "chat_plans.py",
    "chat_facts.py",
    "chat_family.py",
    "chat_known.py",
)  # `chat.py` calls them inside `confirm.undone_on_error`


def answer_problems(source: str) -> list[int]:
    """Where a source gets at `confirm.answer`: by the module, by an import or by its name in a string."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if (isinstance(node, ast.Attribute) and node.attr == "answer")
        or (isinstance(node, ast.ImportFrom) and any(a.name in ("answer", "*") for a in node.names))
        or (isinstance(node, ast.Constant) and node.value == "answer")
    ]


@pytest.mark.parametrize("name", CALLED_BY_CHAT)
def test_a_file_the_chat_calls_never_answers(name: str) -> None:
    """If such a call failed after a yes, the offer would come back and a second yes would save it twice."""
    source = real_sources()[name]
    assert answer_problems(source) == []
    for plant in (
        "def f(c):\n    confirm.answer(c, 1, 'ja', 0)\n",
        "go = confirm.answer\n",
        "from moss.confirm import answer as a\n",
        "from moss.confirm import *\n",
        "def f(c):\n    getattr(confirm, 'answer')(c, 1, 'ja', 0)\n",
    ):
        assert len(answer_problems(source + "\n\n" + plant)) == 1, plant
