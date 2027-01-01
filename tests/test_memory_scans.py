"""Part V3, row T2: who may call what, read from the source. Every rule has plants that must be found."""

import ast
import re
from functools import cache
from pathlib import Path

import pytest
from test_llm_scans import CLAUDE_CALLERS

import moss

SRC = Path(moss.__file__).parent

# name -> the only places that may refer to it, as (file, function)
HOMES: dict[str, set[tuple[str, str]]] = {
    "activate": {("confirm.py", "answer")},
    "reject": {("confirm.py", "answer")},
    "forget": {
        ("confirm.py", "answer"),
        ("keep.py", "_carry_out_option"),
        ("keep.py", "_reminder_option"),
    },
    "carry_out": {("confirm.py", "answer")},
    "carry_out_options": {("confirm.py", "choose")},
    "put_question": {
        ("confirm.py", "ask"),
        ("confirm.py", "ask_choice"),
        ("confirm.py", "gather"),
        ("confirm.py", "_replace"),
    },
    "take_question": {
        ("confirm.py", "answer"),
        ("confirm.py", "choose"),
        ("confirm.py", "_drop_old"),
        ("confirm.py", "drop_question"),
        ("confirm.py", "drop_since"),
        ("confirm.py", "_replace"),
    },
    "waiting_question": {("confirm.py", "_open")},
    "drop_question": {
        ("scheduler.py", "_drop_question"),
        ("notify.py", "deliver"),
        ("feedback.py", "_may_i"),  # only the offer to keep the last message as a thought; it comes back afterwards
    },
}
# what the yes to a proposal of Claude calls, by the names of the table of operations: `agreed.carry` alone uses it, and
# only `confirm.answer` calls that (`test_chat_claude`)
for _name in ("activate", "reject", "carry_out", "carry_out_options"):
    HOMES[_name].add(("agreed.py", ""))
CHAT_MODULES = {"chat.py", "chat_plans.py", "chat_family.py", "chat_known.py"}  # may ask the short question
CHAT_MODULES |= {"chat_match.py", "chat_dates.py"}
TABLES = ("entry", "plan", "step", "rhythm", "stock", "fact", "word", "question", "notice", "app_meta")
TABLES += ("person_member", "asking", "asked_topic", "calendar", "appointment", "own_text", "hidden_value")
TABLES += ("step_event", "past_value", "settled_question", "thought", "thought_told", "absence", "step_offer")
TABLES += ("closure", "cover", "rule_offer", "gathered", "step_wait", "plan_answer", "plan_moved", "plan_note")
TABLES += ("who_goes", "calendar_target", "entered")
TABLES += ("undo", "choice", "said_date", "report", "waiting_order", "plan_question")
SQL = re.compile(rf"\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+[\"\[`]?(?:{'|'.join(TABLES)})\b")
SQL_HOMES = {"store.py", "memory.py", "keep.py"}
PERSON = {"viewer", "actor", "member_id", "created_by"}
# No person: lists for the filter, facts about moss itself, and the cleaning of the file.
WITHOUT_PERSON = {
    "names",
    "called_names",
    "lists_intact",
    "marker",
    "is_waiting",
    "set_marker",
    "clear_marker",
    "checkup_marks",
    "clear_gathered",
    "clear_passing",
    "drop_talks",  # of both parents: the other one can have spoken of the same thing
    "numbers_in_use",  # only numbers, so that moss gives Claude none of something hidden; no text and no owner
}
# The same in `keep.py`: what moss offers to both parents.
KEEP_WITHOUT_PERSON = {"offer_points", "drop_offered", "rule_offers", "offer_rule"}
# and what the run that reads the calendars writes down
KEEP_WITHOUT_PERSON |= {"moved_in", "set_moved", "drop_moved"}
# and how early both want new steps: one answer for the family, it says nothing of a parent
KEEP_WITHOUT_PERSON |= {"lead"}
# and the end of a week: it takes the old lines of both away and tells nothing
KEEP_WITHOUT_PERSON |= {"end_later"}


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


def asks_claude(tree: ast.Module) -> set[ast.AST]:
    """Every `claude.ask` that is the door: `from moss import claude`, and the name is nothing else in the file."""
    bound = [node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)]
    doors = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom | ast.Import):
            for alias in node.names:
                door = isinstance(node, ast.ImportFrom) and (node.module, node.level) == ("moss", 0)
                if door and (alias.name, alias.asname) == ("claude", None):
                    doors += 1
                else:
                    bound.append(alias.asname or alias.name)
        if isinstance(node, ast.alias):
            continue
        # an argument, a function, a class, an exception, a capture of `match`, and `global`
        bound += [getattr(node, field) for field in ("arg", "name", "rest") if isinstance(getattr(node, field, 0), str)]
        bound += node.names if isinstance(node, ast.Global | ast.Nonlocal) else []
    if not doors or "claude" in bound or "*" in bound:
        return set()
    return {
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr == "ask"
        and isinstance(node.ctx, ast.Load)
        and isinstance(node.value, ast.Name)
        and node.value.id == "claude"
    }


def call_problems(files: dict[str, str]) -> list[str]:
    return [
        problem
        for name, source in files.items()
        for problem in problems_in(name, source, "ask" in CLAUDE_CALLERS.get(name, ()))
    ]


@cache
def problems_in(name: str, source: str, may_ask_claude: bool) -> tuple[str, ...]:
    """A file with this text is read once in the whole run."""
    out = []
    tree = ast.parse(source)
    for ref, where in references(tree):
        if ref in HOMES and (name, where) not in HOMES[ref]:
            out.append(f"{name}: {ref} in {where}")
    door = asks_claude(tree) if may_ask_claude else set()
    for node in ast.walk(tree):
        asks = (isinstance(node, ast.Attribute) and node.attr == "ask") or (
            isinstance(node, ast.ImportFrom)
            and any(a.name == "ask" for a in node.names)
            and not (
                name in ("brain.py", "talk.py") and node.module == "moss.claude"
            )  # the question to Claude, not to a parent
        )
        if asks and node not in door and name not in CHAT_MODULES:
            out.append(f"{name}: ask")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
            if any(isinstance(a, ast.Constant) and a.value in {*HOMES, "ask"} for a in node.args):
                out.append(f"{name}: getattr")
    return tuple(out)


def sql_problems(files: dict[str, str]) -> list[str]:
    return [
        f"{name}: {text[:40]}"
        for name, source in files.items()
        if name not in SQL_HOMES
        for text in strings_in(source)
        if SQL.search(text)
    ]


@cache
def strings_in(source: str) -> tuple[str, ...]:
    nodes = ast.walk(ast.parse(source))
    return tuple(node.value for node in nodes if isinstance(node, ast.Constant) and isinstance(node.value, str))


def person_problems(source: str) -> list[str]:
    """Public functions of `memory` that take the connection but no person, or a person with a default."""
    out = []
    for func in ast.parse(source).body:
        known = WITHOUT_PERSON | KEEP_WITHOUT_PERSON
        if not isinstance(func, ast.FunctionDef) or func.name.startswith("_") or func.name in known:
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
    assert person_problems(files["memory.py"]) == person_problems(files["keep.py"]) == []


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
        ("chat.py", "from moss.memory import reject as r\n"),
        ("chat.py", "go = memory.activate\n"),
        ("chat.py", "def f(c):\n    return getattr(memory, 'forget')(c, 1)\n"),
        ("confirm.py", "def offer_x(c):\n    memory.activate(c, 1, 1, 0)\n"),
        ("memory.py", "def tidy(conn, member_id):\n    forget(conn, member_id, entry_id=1)\n"),
        ("scheduler.py", "def f(c):\n    confirm.ask(c, 1, 'forget', 0, entry_id=1)\n"),
        ("scheduler.py", "from moss.claude import ask\n"),
        ("chat.py", "def f(c, q):\n    memory.put_question(c, 1, q)\n"),
        # part V9 (F30): its files may ask, and `chat_facts` not even that
        ("chat_facts.py", "def f(c):\n    memory.forget(c, 1, entry_id=1)\n"),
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
        'def f(c, x):\n    c.execute(f"SELECT {x} FROM  plan")\n',
        'def f(c):\n    c.execute("DELETE FROM own_text")\n',
    ],
)
def test_t2_null_control_planted_sql_is_found(plant: str) -> None:
    for name in ("chat.py", "chat_facts.py", "chat_family.py", "chat_known.py"):
        files = real_sources()
        files[name] += "\n\n" + plant
        assert len(sql_problems(files)) == 1, name


@pytest.mark.parametrize(
    "plant",
    ["def all_plans(conn):\n    return ()\n", "def all_plans(conn, viewer=None):\n    return ()\n"],
)
def test_t2_null_control_a_function_without_a_person_is_found(plant: str) -> None:
    assert person_problems(real_sources()["memory.py"] + "\n\n" + plant) == ["all_plans"]


def test_t2_a_function_with_a_person_is_fine() -> None:
    plant = "def all_plans(conn, *, viewer):\n    return ()\n"
    assert person_problems(real_sources()["memory.py"] + "\n\n" + plant) == []


CALLER = "from moss import claude, confirm\n\n\ndef f(d, t):\n    return claude.ask(d, 'durchdenken', t, 0)\n"


@pytest.fixture
def thinking_may_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CLAUDE_CALLERS, "thinking.py", frozenset({"ask"}))


@pytest.mark.usefixtures("thinking_may_ask")
def test_a_named_caller_may_ask_claude() -> None:
    assert call_problems({"thinking.py": CALLER}) == []


@pytest.mark.usefixtures("thinking_may_ask")
@pytest.mark.parametrize(
    "plant",
    [
        "confirm.ask(c, 1, 'forget', 0, entry_id=1)\n",
        "from moss.claude import ask\n",
        "claude = confirm\n",
        "from moss import confirm as claude\n",
        "from moss.other import *\n",
        "from moss import claude as c\nc.ask(1)\n",
        "import moss.claude\nmoss.claude.ask(1)\n",
        "def g(claude):\n    claude.ask(1)\n",
        "for claude in (confirm,):\n    claude.ask(1)\n",
        "def g():\n    global claude\n",
        "claude.ask = confirm.put\n",
        "getattr(claude, 'ask')(1)\n",
    ],
)
def test_null_control_every_other_ask_is_found(plant: str) -> None:
    assert len(call_problems({"thinking.py": CALLER + "\n\n" + plant})) >= 1


@pytest.mark.usefixtures("thinking_may_ask")
def test_null_control_a_file_outside_the_list_may_not_ask_claude() -> None:
    assert call_problems({"scheduler.py": CALLER}) == ["scheduler.py: ask"]
    assert call_problems({"thinking.py": CALLER.replace("claude, ", "")}) == ["thinking.py: ask"]  # not imported


def test_null_control_a_caller_named_for_something_else_may_not_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CLAUDE_CALLERS, "thinking.py", frozenset({"MODEL"}))
    assert call_problems({"thinking.py": CALLER}) == ["thinking.py: ask"]


# ---- only `chat.respond` answers ----

CALLED_BY_CHAT = (
    "chat_plans.py",
    "chat_facts.py",
    "chat_family.py",
    "chat_known.py",
    "more.py",  # and all it calls, part W6-0
    "chat_head.py",
    "chat_load.py",
    "chat_away.py",
    "chat_ask.py",
    "chat_rules.py",
    "chat_care.py",
    "chat_open.py",
    "chat_forms.py",
    "chat_wait.py",
    "chat_moved.py",
    "chat_next.py",
    "chat_dates.py",
    "chat_match.py",
    "chat_back.py",
    "chat_choice.py",
    "chat_over.py",
    "matching.py",
)  # `chat.py` calls them inside `confirm.undone_on_error`


def answer_problems(source: str) -> list[int]:
    """Where a source gets at `confirm.answer`: by the module, by an import or by its name in a string."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if (isinstance(node, ast.Attribute) and node.attr == "answer")  # `chat_match.answer` is only defined there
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
