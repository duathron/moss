"""Part V4c, task C4 (D15, row F46): the one place that opens the door. The real starts: `test_access_start.py`."""

import json
from pathlib import Path
from typing import Any

import pytest
from release_world import valid_artifact

from moss import access, brain, claude, release


def engine_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[brain.Engine | None, list[str]]:
    monkeypatch.setattr(claude, "_open_door", None)
    monkeypatch.setenv("HOME", str(tmp_path))
    said: list[str] = []
    return access.open_engine(said.append, lambda: None), said  # type: ignore[arg-type, return-value]


def test_f46_the_access_is_there_for_thinking_without_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and type(engine.door) is claude.Door and engine.released is False
    assert said == ["moss: claude off until restart: key", access.NO_RELEASE]


@pytest.mark.parametrize("part", ["src_sha256", "check", "read_artifact"])
def test_an_error_in_the_check_is_no_release_and_no_failed_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("geheim")

    monkeypatch.setattr(access, "_runs_from_source", lambda: True)
    if part != "read_artifact":
        monkeypatch.setattr(access.release, "read_artifact", lambda path, private: b"")
    monkeypatch.setattr(access.release, part, broken)
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and engine.released is False and "geheim" not in " ".join(said)


def test_a_door_that_cannot_be_opened_does_not_stop_moss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any) -> Any:
        raise OSError("geheim")

    monkeypatch.setattr(access, "Door", broken)
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is None
    assert said == [access.NO_DOOR]


def test_the_release_counts_only_for_code_that_was_loaded_without_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".config" / "moss" / "claude-release.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(valid_artifact(prompt_hash=brain.request_hash())))
    path.chmod(0o600)
    for module in (brain, release):
        monkeypatch.setattr(module.__spec__, "cached", "/dev/null/moss/x.pyc")
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and engine.released is True and said == ["moss: claude off until restart: key"]
    for cached in (None, "/moss/__pycache__/x.pyc", "/dev/nullx/x.pyc"):
        for module in (brain, release):
            with monkeypatch.context() as patch:
                patch.setattr(module.__spec__, "cached", cached)
                engine, _ = engine_of(tmp_path, patch)
                assert engine is not None and engine.released is False


def test_the_fixed_lines_carry_nothing_but_words() -> None:
    for line in (access.NO_RELEASE, access.NO_DOOR):
        assert line.startswith("moss: Claude ") and not set(line[5:]) & set("0123456789/_~{}:")
