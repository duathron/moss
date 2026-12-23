"""Part V2b: `moss/prompts/`, one file per run and constants only (plan D11, layer 2; D13 for the schema rules)."""

import ast
import json
from pathlib import Path
from typing import Any

import pytest

import moss
from moss import claude
from moss.privacy import RUNS

FOLDER = Path(moss.__file__).parent / "prompts"
FILES = sorted(p for p in FOLDER.rglob("*") if p.is_file() and p.suffix != ".pyc")


def constant_problems(source: str) -> list[str]:
    """Everything in a prompt file but a docstring, the import of `Final` and one literal each for SYSTEM and SCHEMA."""
    bad, seen = [], []
    body = ast.parse(source).body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    for node in body:
        if ast.unparse(node) == "from typing import Final":
            continue
        if not (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None):
            bad.append(f"line {node.lineno}: no constant")
            continue
        seen.append(node.target.id)
        try:
            value = ast.literal_eval(node.value)
        except ValueError:
            bad.append(f"line {node.lineno}: not a literal")
            continue
        if type(value) is not {"SYSTEM": str, "SCHEMA": dict}.get(node.target.id):
            bad.append(f"line {node.lineno}: another constant")
    return bad if sorted(seen) == ["SCHEMA", "SYSTEM"] else [*bad, f"constants: {seen}"]


def schema_problems(schema: Any) -> list[str]:
    """Rules of plan D13: closed objects, every field required, no keyword the API refuses or ignores."""
    bad: list[str] = []
    if isinstance(schema, list):
        return [p for item in schema for p in schema_problems(item)]
    if not isinstance(schema, dict):
        return bad
    known = {"type", "properties", "required", "additionalProperties", "items", "enum", "description", "anyOf"}
    bad += [f"keyword {word}" for word in sorted(set(schema) - known)]
    if "properties" in schema:
        if schema.get("additionalProperties") is not False:
            bad.append("open object")
        if schema.get("required") != list(schema["properties"]):
            bad.append("a field that is not required")
        bad += [p for field in schema["properties"].values() for p in schema_problems(field)]
    return bad + schema_problems(schema.get("items")) + schema_problems(schema.get("anyOf"))


def test_there_is_one_file_per_run_and_nothing_else() -> None:
    names = [p.relative_to(FOLDER).as_posix() for p in FILES]
    assert names == sorted(["__init__.py", *(f"{run}.py" for run in claude.RUN_SETTINGS)])
    assert set(claude.RUN_SETTINGS) == {*RUNS, "probe"}
    assert ast.unparse(ast.parse((FOLDER / "__init__.py").read_text())).count("\n") == 0  # only its docstring


@pytest.mark.parametrize("run", list(claude.RUN_SETTINGS))
def test_t22_a_prompt_file_holds_constants_only_and_the_door_uses_them(run: str) -> None:
    source = (FOLDER / f"{run}.py").read_text()
    assert constant_problems(source) == []
    values = {
        n.target.id: ast.literal_eval(n.value)
        for n in ast.parse(source).body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None
    }
    settings = claude.RUN_SETTINGS[run]
    assert (values["SYSTEM"], values["SCHEMA"]) == (settings.system, json.loads(settings.schema))
    assert schema_problems(json.loads(settings.schema)) == [] and settings.system


@pytest.mark.parametrize(
    "plant",
    [
        "NAME: Final = 'x'\n",
        "SYSTEM: Final = f'{NAME} hilft.'\n",
        "SYSTEM: Final = 'Hilf ' + NAME\n",
        "SYSTEM = 'x'\n",
        "SYSTEM += 'x'\n",
        "from moss import store\n",
        "import os\n",
        "SCHEMA['x'] = 1\n",
        "def system(name: str) -> str:\n    return name\n",
        "if True:\n    pass\n",
    ],
)
def test_w5_w6_null_control_anything_that_could_carry_a_name_is_found(plant: str) -> None:
    assert constant_problems((FOLDER / "probe.py").read_text() + "\n" + plant) != []


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "object", "properties": {}, "required": []},
        {"type": "object", "properties": {"a": {"type": "string"}}, "required": [], "additionalProperties": False},
        {"type": "array", "maxItems": 3},
        {"type": "array", "items": {"type": "integer", "minimum": 1}},
        {"type": "string", "nullable": True},
        {"anyOf": [{"type": "string", "maxLength": 3}]},
    ],
)
def test_d13_null_control_a_schema_against_the_rules_is_found(bad: dict[str, Any]) -> None:
    assert schema_problems(bad) != []
