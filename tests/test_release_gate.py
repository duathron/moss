"""Part 1e-2, rows F2, F3 and F6: the release check with the live source, requests and judge and the model of the door.

`moss.access` calls `moss.release.check` at the start (`test_access.py`). All data is synthetic (family
Muster).
"""

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest
from release_world import MODEL, PROMPT_HASH, valid_artifact
from test_release import REFUSALS

from moss import brain, claude, release

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"


def live(raw: bytes) -> bytes:
    """A refusal artifact of the R1 table with its two placeholder hashes put to the live prompt and source."""
    return raw.replace(b"a" * 64, PROMPT_HASH.encode()).replace(b"b" * 64, release.src_sha256().encode())


def reason_of(raw: bytes) -> str:
    """What `check` says about the bytes for the live model, prompt and source."""
    got = release.check(raw, MODEL, PROMPT_HASH, release.src_sha256())
    assert isinstance(got, release.Refused), got
    return got.reason


# ---- the literals of the test world are the real ones ----------------------------------------------------------------


def test_f3_the_model_of_the_test_world_is_the_one_the_door_asks() -> None:
    assert MODEL == claude.MODEL


def test_f3_the_valid_artifact_of_the_world_is_released_by_the_check() -> None:
    import json

    raw = json.dumps(valid_artifact(prompt_hash=brain.request_hash())).encode()
    got = release.check(raw, claude.MODEL, brain.request_hash(), release.src_sha256())
    assert isinstance(got, release.Release)
    assert got.set_kind == "synthetic"


# --- F2: every refusal has its own reason -----------------------------------------------------------------------------


def test_f2_the_refusals_are_refused_for_their_own_reason_not_for_a_placeholder_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = release.src_sha256()  # of the same files for every row
    monkeypatch.setattr(release, "src_sha256", lambda: source)
    reasons = {name: reason_of(live(raw)) for name, raw in REFUSALS.items()}
    assert reasons["wrong model"] == "model"
    assert reasons["wrong prompt hash"] == "prompt"
    assert reasons["wrong source hash"] == "source"
    assert reasons["wrong judge hash"] == "judge"
    assert reasons["another set"] == "set"
    assert reasons["verdict forged"] == "verdict"
    assert reasons["code only"] == "verdict"
    others = {n: r for n, r in reasons.items() if n not in ("wrong prompt hash", "wrong source hash")}
    assert "prompt" not in others.values()
    assert "source" not in others.values()
    assert set(reasons.values()) <= set(release.REASONS)


# --- F6: the judge is bound -------------------------------------------------------------------------------------------


def load_runner() -> ModuleType:
    def load(name: str, as_name: str) -> ModuleType:
        spec = importlib.util.spec_from_file_location(as_name, SCRIPTS / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[as_name] = module
        spec.loader.exec_module(module)
        return module

    if "eval_core" not in sys.modules:
        load("eval_core", "eval_core")
    if "eval_git" not in sys.modules:
        load("eval_git", "eval_git")
    return load("eval_llm", "eval_llm_f6")


def test_f6_the_constant_is_the_live_judge_hash_of_the_eval_scripts() -> None:
    runner = load_runner()
    assert release.JUDGE_SHA256 == runner.judge_sha256()
    assert len(release.JUDGE_SHA256) == 64 and set(release.JUDGE_SHA256) <= set("0123456789abcdef")


def test_f6_an_artifact_of_another_judge_is_refused_with_its_own_reason() -> None:
    import json

    src = release.src_sha256()
    good = valid_artifact()
    assert isinstance(release.check(json.dumps(good).encode(), MODEL, PROMPT_HASH, src), release.Release)
    for other in ("0" * 64, "f" * 64, release.JUDGE_SHA256[:-1] + ("0" if release.JUDGE_SHA256[-1] != "0" else "1")):
        got = release.check(json.dumps(valid_artifact(judge_sha256=other)).encode(), MODEL, PROMPT_HASH, src)
        assert got == release.Refused("judge")


def test_f6_the_judge_compare_comes_after_model_prompt_and_source() -> None:
    import json

    src = release.src_sha256()
    assert release.check(
        json.dumps(valid_artifact(judge_sha256="f" * 64, model="other:1b")).encode(), MODEL, PROMPT_HASH, src
    ) == release.Refused("model")
    assert release.check(
        json.dumps(valid_artifact(judge_sha256="f" * 64, src_sha256="f" * 64)).encode(), MODEL, PROMPT_HASH, src
    ) == release.Refused("source")
    assert release.check(
        json.dumps(valid_artifact(judge_sha256="f" * 64, set_sha256="f" * 64)).encode(), MODEL, PROMPT_HASH, src
    ) == release.Refused("judge")


def test_f6_the_check_compares_the_field_to_the_constant_and_needs_no_script() -> None:
    source = (ROOT / "src" / "moss" / "release.py").read_text()
    assert "JUDGE_SHA256" in source and "eval_llm" not in source and "scripts" not in source


# --- the hash of the source in the image layout -----------------------------------------------------------------------


def test_f3_the_source_hash_is_the_same_for_a_copy_of_only_the_files_of_the_image(tmp_path: Path) -> None:
    """The hash reads `src/moss/**/*.py` and `src/moss/wordlists/*.txt`, wherever they lie, and nothing else."""
    copy = tmp_path / "site-packages" / "moss"
    package = Path(release.__file__).parent
    for path in (*package.rglob("*.py"), *package.glob("wordlists/*.txt")):
        target = copy / path.relative_to(package)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    assert release.src_sha256(copy) == release.src_sha256()
