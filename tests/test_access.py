"""Part V4c, task C4 (D15, row F46): the one place that opens the door. The real starts: `test_access_start.py`."""

import json
from copy import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from local_world import Small
from release_world import assign_part, talk_part, valid_artifact

from moss import access, assign_probe, brain, chat_family, chat_plans, claude, local, protocol, release, talk_probe

LIVE = release.src_sha256()


def engine_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, early: str | None = LIVE
) -> tuple[brain.Engine | None, list[str]]:
    monkeypatch.setattr(claude, "_open_door", None)
    monkeypatch.setenv("HOME", str(tmp_path))
    said: list[str] = []
    return access.open_engine(said.append, lambda: None, early), said  # type: ignore[arg-type, return-value]


def test_f46_the_access_is_there_for_thinking_without_a_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and type(engine.door) is claude.Door and engine.released is False
    assert engine.here is local.here()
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


def modules(**over: Any) -> SimpleNamespace:
    """`sys` with some modules of moss, all loaded without the cache; `None` in `over` is a module without a spec."""
    cached = {"moss": "/moss/__pycache__/x.pyc", "moss.brain": "/dev/null/x.pyc", "moss.parse": "/dev/null/y.pyc"}
    specs = {name: SimpleNamespace(cached=path) for name, path in cached.items()} | {"json": None} | over
    return SimpleNamespace(modules={name: SimpleNamespace(__spec__=spec) for name, spec in specs.items()})


def test_the_release_counts_only_for_modules_that_were_loaded_without_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".config" / "moss" / "claude-release.json"
    path.parent.mkdir(parents=True)
    good = valid_artifact(prompt_hash=brain.request_hash(), zuordnen=assign_part(household=assign_probe.request_hash()))
    path.write_text(json.dumps(good))
    path.chmod(0o600)
    monkeypatch.setattr(access, "sys", modules())
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and engine.released is True and said == ["moss: claude off until restart: key"]
    assert engine.assigns is True
    old = [SimpleNamespace(cached=cached) for cached in (None, "/moss/__pycache__/x.pyc", "/dev/nullx/x.pyc")]
    for spec in (None, *old):
        monkeypatch.setattr(access, "sys", modules(**{"moss.parse": spec}))
        engine, _ = engine_of(tmp_path, monkeypatch)
        assert engine is not None and engine.released is False


@pytest.mark.parametrize("early", [None, "", "e" * 64])
def test_without_the_same_hash_from_before_the_loading_there_is_no_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, early: str | None
) -> None:
    monkeypatch.setattr(access, "sys", modules())
    monkeypatch.setattr(release, "read_artifact", lambda path, private: b"")
    monkeypatch.setattr(release, "check", lambda *a: release.Release("m", "p", "s", "synthetic", 142))
    assert engine_of(tmp_path, monkeypatch)[0].released is True  # type: ignore[union-attr]
    assert engine_of(tmp_path, monkeypatch, early)[0].released is False  # type: ignore[union-attr]


def test_only_a_measured_second_look_with_this_very_list_is_switched_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> str:
        raise ValueError("geheim")

    monkeypatch.setattr(access, "sys", modules())
    monkeypatch.setattr(release, "read_artifact", lambda path, private: b"")
    for measured, now, assigns in ((None, "h", False), ("old", "h", False), ("h", broken, False), ("h", "h", True)):
        found = release.Release("m", "p", "s", "synthetic", 142, measured)
        monkeypatch.setattr(release, "check", lambda *a, found=found: found)
        monkeypatch.setattr(assign_probe, "request_hash", now if callable(now) else lambda now=now: now)
        engine, said = engine_of(tmp_path, monkeypatch)
        assert engine is not None and (engine.released, engine.assigns) == (True, assigns)
        assert (access.NO_ASSIGNING in said) is not assigns and "geheim" not in " ".join(said)


def test_only_measured_answers_with_these_very_requests_are_switched_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = talk_probe.request_hash()
    assert now == talk_probe.request_hash()
    monkeypatch.setattr(access, "sys", modules())
    monkeypatch.setattr(release, "read_artifact", lambda path, private: b"")
    for measured, talks, says in ((None, False, False), ("old", False, True), (now, True, False)):
        found = release.Release("m", "p", "s", "synthetic", 142, None, measured)
        monkeypatch.setattr(release, "check", lambda *a, found=found: found)
        engine, said = engine_of(tmp_path, monkeypatch)
        assert engine is not None and (engine.released, engine.assigns, engine.talks) == (True, False, talks)
        assert (access.NO_TALK in said) is says  # a release from before this part says nothing new
    # what changes the request, the check or a file of it changes the hash
    for change in (
        lambda m: m.setattr(talk_probe.talk, "GAP_TEXT", "Gespräch: Lücke."),
        lambda m: m.setattr(protocol, "only_for_one", lambda *a, **k: lambda text: False),
        lambda m: m.setattr(chat_family, "hold", lambda *a, **k: None),
        lambda m: m.setattr(chat_plans, "read_day", lambda text, now: chat_plans.DayAsk()),
        lambda m: m.setattr(release, "TALK_FILES", release.TALK_FILES[1:]),
    ):
        with monkeypatch.context() as m:
            change(m)
            assert talk_probe.request_hash() != now


def test_the_check_of_the_release_does_not_ask_the_small_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """The release was measured without one. On the Pi it is there first, and a yes of it changes a request."""
    path = tmp_path / ".config" / "moss" / "claude-release.json"
    path.parent.mkdir(parents=True)
    second, whole = assign_part(household=assign_probe.request_hash()), talk_part(household=talk_probe.request_hash())
    path.write_text(json.dumps(valid_artifact(prompt_hash=brain.request_hash(), zuordnen=second, gespraech=whole)))
    path.chmod(0o600)
    small = Small()
    request.addfinalizer(small.close)
    small.ill = lambda text: True
    model = local.Model(small.path)
    model.hold(["Mappe abgeben"])
    model.see_later(["Kerzen holen"])
    local.use(model)
    before = {name: copy(value) for name, value in vars(model).items()}
    monkeypatch.setattr(access, "sys", modules())
    engine, said = engine_of(tmp_path, monkeypatch)
    assert engine is not None and (engine.released, engine.assigns, engine.talks) == (True, True, True)
    assert said == ["moss: claude off until restart: key"]
    assert small.asked == [] and vars(model) == before
    assert engine.here is local.here() is model
    assert model.is_yes("Mika wird sechs.") and small.judged() == ["Mika wird sechs."]  # it would have said so

    def broken(*args: Any) -> Any:
        raise RuntimeError

    monkeypatch.setattr(access, "_release", broken)
    assert engine_of(tmp_path, monkeypatch) == (None, ["moss: claude off until restart: key", access.NO_DOOR])
    assert local.here() is model


def test_the_fixed_lines_carry_nothing_but_words() -> None:
    for line in (access.NO_RELEASE, access.NO_ASSIGNING, access.NO_TALK, access.NO_DOOR):
        assert line.startswith("moss: Claude ") and not set(line[5:]) & set("0123456789/_~{}:")
