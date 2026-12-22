"""Part 1e-2, rows F1 to F6: the release gate of the entry point and the notice of the language model.

`--llm ollama` starts only with `--llm-release PATH` (an eval artifact that `moss.release.check` accepts for this
model, this prompt, this source and this judge). The check runs in `main()` before the store is opened. The subprocess
cases of the same rows live in `test_smoke.py` (this file imports the model stack, so no `subprocess` here, rule N9).
All data is synthetic (family Muster).
"""

import importlib.util
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from confirm_world import M1, NOW_DT, World
from llm_world import ScriptedLlm, make_engine
from release_world import MODEL, PROMPT_HASH, valid_artifact, write_artifact
from test_release import REFUSALS

from moss import __main__ as entry
from moss import chat, cli_text, release
from moss.brain import MODEL as BRAIN_MODEL
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.llm import prompt_hash

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "scripts"
URL = "http://127.0.0.1:18999"
SENTINEL = "Sentinel-1e2-Zebrastreifen"
UNREADABLE = "unreadable"
NOTICE = (
    "Ich verstehe deine Sätze mit einem Sprachmodell auf unserem Heimrechner. "
    "Gespeichert wird nur, was du mit ja bestätigst."
)


def live(raw: bytes) -> bytes:
    """A refusal artifact of the R1 table with its two placeholder hashes put to the live prompt and source."""
    return raw.replace(b"a" * 64, PROMPT_HASH.encode()).replace(b"b" * 64, release.src_sha256().encode())


def argv_for(db: str, *extra: str) -> list[str]:
    return ["moss", "--channel", "cli", "--db", db, *extra]


def exit_of(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", argv)
    try:
        return entry.main()
    except SystemExit as stop:
        assert isinstance(stop.code, int)
        return stop.code


class OpenSpy:
    """Wraps the real `open_store`: records every call, lets the real one run (a missing database: `StoreError`)."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def __call__(self, *args: Any, **kw: Any) -> Any:
        self.calls.append(args)
        return entry_open(*args, **kw)


entry_open = entry.open_store


def reason_of(raw: bytes) -> str:
    """What `check` says about the bytes for the live model, prompt and source."""
    got = release.check(raw, BRAIN_MODEL, PROMPT_HASH, release.src_sha256())
    assert isinstance(got, release.Refused), got
    return got.reason


# ---- the literals of the test world are the real ones ----------------------------------------------------------------


def test_f3_the_literals_of_the_stackless_world_are_the_real_model_and_prompt() -> None:
    adapter = entry.build_adapter(URL, time.monotonic)
    assert MODEL == BRAIN_MODEL
    assert prompt_hash(adapter) == PROMPT_HASH


def test_f3_the_valid_artifact_of_the_world_is_released_by_the_check() -> None:
    import json

    got = release.check(json.dumps(valid_artifact()).encode(), MODEL, PROMPT_HASH, release.src_sha256())
    assert isinstance(got, release.Release)
    assert got.set_kind == "synthetic"


# --- F1: the option goes with `--llm ollama`, both ways ---------------------------------------------------------------


def test_f1_ollama_without_a_release_stops_at_the_parser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    assert exit_of(monkeypatch, argv_for(str(tmp_path / "x.db"), "--llm", "ollama", "--llm-url", URL)) == 2
    assert capsys.readouterr().err.endswith("moss: error: --llm ollama needs --llm-release\n")
    assert spy.calls == []


@pytest.mark.parametrize("llm", [[], ["--llm", "off"]])
def test_f1_a_release_without_ollama_stops_at_the_parser_and_names_no_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, llm: list[str]
) -> None:
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    path = write_artifact(tmp_path, name=f"{SENTINEL}-path.json")
    assert exit_of(monkeypatch, argv_for(str(tmp_path / "x.db"), *llm, "--llm-release", str(path))) == 2
    err = capsys.readouterr().err
    assert err.endswith("moss: error: --llm-release only goes with --llm ollama\n")
    assert SENTINEL not in err
    assert spy.calls == []


def test_f1_the_url_errors_come_before_the_release_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-release", "r.json")) == 2
    assert capsys.readouterr().err.endswith("moss: error: --llm ollama needs --llm-url\n")
    assert exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", "http://8.8.8.8:1")) == 2
    assert "needs --llm-release" not in capsys.readouterr().err


def test_f1_the_path_and_the_content_of_a_refused_artifact_stay_out_of_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    art = valid_artifact(model=f"{SENTINEL}-content")
    import json

    path = write_artifact(tmp_path, json.dumps(art).encode(), name=f"{SENTINEL}-path.json")
    assert exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path))) == 2
    err = capsys.readouterr().err
    assert err.endswith("moss: error: --llm-release: refused: model\n")
    assert SENTINEL not in err
    missing = tmp_path / f"{SENTINEL}-missing.json"
    assert (
        exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", URL, "--llm-release", str(missing))) == 2
    )
    err = capsys.readouterr().err
    assert err.endswith(f"moss: error: --llm-release: refused: {UNREADABLE}\n")
    assert SENTINEL not in err


# --- F2: every refusal artifact stops before the store ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_f2_each_refusal_artifact_exits_2_before_open_store_even_with_a_missing_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, name: str
) -> None:
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    raw = live(REFUSALS[name])
    path = write_artifact(tmp_path, raw)
    missing_db = str(tmp_path / "nowhere" / "m.db")  # a check after `open_store` would answer 3 here
    rc = exit_of(monkeypatch, argv_for(missing_db, "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)))
    assert rc == 2
    assert spy.calls == []
    err = capsys.readouterr().err
    # a file above the size cap is refused by the reader of the file (`unreadable`) before `check` sees its bytes
    reason = UNREADABLE if len(raw) > release.MAX_ARTIFACT else reason_of(raw)
    assert err.endswith(f"moss: error: --llm-release: refused: {reason}\n"), name
    assert "nowhere" not in err


def test_f2_the_refusals_are_refused_for_their_own_reason_not_for_a_placeholder_hash() -> None:
    reasons = {name: reason_of(live(raw)) for name, raw in REFUSALS.items()}
    assert reasons["wrong model"] == "model"
    assert reasons["wrong prompt hash"] == "prompt"
    assert reasons["wrong source hash"] == "source"
    assert reasons["wrong judge hash"] == "judge"
    assert reasons["verdict forged"] == "verdict"
    assert reasons["code only"] == "verdict"
    others = {n: r for n, r in reasons.items() if n not in ("wrong prompt hash", "wrong source hash")}
    assert "prompt" not in others.values()
    assert "source" not in others.values()
    assert set(reasons.values()) <= set(release.REASONS)


def test_f2_the_valid_artifact_goes_on_to_the_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    path = write_artifact(tmp_path)
    missing_db = str(tmp_path / "nowhere" / "m.db")
    rc = exit_of(monkeypatch, argv_for(missing_db, "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)))
    assert rc == 3  # null control: the check passed, the missing database is now what stops it
    assert len(spy.calls) == 1
    assert "refused" not in capsys.readouterr().err


def unreadable_paths(tmp_path: Path) -> dict[str, Path]:
    real = write_artifact(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    fifo = tmp_path / "pipe.json"
    os.mkfifo(fifo)
    folder = tmp_path / "folder.json"
    folder.mkdir()
    return {"missing": tmp_path / "none.json", "symlink": link, "fifo": fifo, "folder": folder}


@pytest.mark.parametrize("kind", ["missing", "symlink", "fifo", "folder"])
def test_f2_an_artifact_that_cannot_be_read_stops_at_the_parser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, kind: str
) -> None:
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    path = unreadable_paths(tmp_path)[kind]
    rc = exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)))
    assert rc == 2
    assert spy.calls == []
    assert capsys.readouterr().err.endswith(f"moss: error: --llm-release: refused: {UNREADABLE}\n")


def test_f2_a_source_tree_that_cannot_be_hashed_stops_at_the_parser(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def broken(root: Path | None = None) -> str:
        raise release.ArtifactError

    monkeypatch.setattr(release, "src_sha256", broken)
    path = write_artifact(tmp_path)
    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    rc = exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)))
    assert rc == 2
    assert spy.calls == []
    assert capsys.readouterr().err.endswith(f"moss: error: --llm-release: refused: {UNREADABLE}\n")


# --- F3: a valid artifact builds the engine; the order is adapter, check, store, engine -------------------------------


class Conn:
    def close(self) -> None:
        pass


def test_f3_a_valid_artifact_builds_the_engine_in_the_order_adapter_check_store_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events: list[str] = []
    seen: dict[str, Any] = {}
    real_adapter, real_check, real_engine = entry.build_adapter, release.check, entry.build_engine

    def adapter(url: str, clock: Callable[[], float]) -> Any:
        events.append("adapter")
        seen["adapter"] = real_adapter(url, clock)
        return seen["adapter"]

    def check(raw: bytes, model: str, ph: str, src: str) -> Any:
        events.append("check")
        seen["bound"] = (model, ph, src)
        got = real_check(raw, model, ph, src)
        seen["release"] = got
        return got

    def store(*args: Any, **kw: Any) -> Conn:
        events.append("store")
        return Conn()

    def engine(adapter_: Any, release_: Any) -> Any:
        events.append("engine")
        seen["engine_args"] = (adapter_, release_)
        return real_engine(adapter_, release_)

    monkeypatch.setattr(entry, "build_adapter", adapter)
    monkeypatch.setattr(release, "check", check)
    monkeypatch.setattr(entry, "open_store", store)
    monkeypatch.setattr(entry, "build_engine", engine)
    monkeypatch.setattr(entry, "run", lambda ch, **k: 0)
    monkeypatch.setattr(sys.stdin, "reconfigure", lambda **k: None, raising=False)
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    path = write_artifact(tmp_path)
    rc = exit_of(monkeypatch, argv_for("x.db", "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)))
    assert rc == 0
    assert events == ["adapter", "check", "store", "engine"]
    assert seen["bound"] == (BRAIN_MODEL, prompt_hash(seen["adapter"]), release.src_sha256())
    assert seen["engine_args"] == (seen["adapter"], seen["release"])
    assert isinstance(seen["release"], release.Release)
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and err.startswith("moss: llm ok=0 ")  # the summary line only: no new stderr line


def test_f3_without_the_ollama_option_no_artifact_is_read_and_no_engine_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    monkeypatch.setattr(entry, "build_engine", lambda *a: called.append("engine"))
    monkeypatch.setattr(release, "check", lambda *a: called.append("check"))
    monkeypatch.setattr(entry, "open_store", lambda *a, **k: Conn())
    monkeypatch.setattr(entry, "run", lambda ch, **k: 0)
    monkeypatch.setattr(sys.stdin, "reconfigure", lambda **k: None, raising=False)
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **k: None, raising=False)
    assert exit_of(monkeypatch, argv_for("x.db")) == 0
    assert called == []


# --- F5: no engine without the release value --------------------------------------------------------------------------


def a_release() -> release.Release:
    return release.Release(MODEL, PROMPT_HASH, "b" * 64, "synthetic", 100)


def test_f5_build_engine_without_a_release_is_a_type_error() -> None:
    adapter = entry.build_adapter(URL, time.monotonic)
    with pytest.raises(TypeError):
        entry.build_engine(adapter)  # type: ignore[call-arg]
    for not_a_release in (None, True, "synthetic", {"n": 100}, object()):
        with pytest.raises(TypeError):
            entry.build_engine(adapter, not_a_release)  # type: ignore[arg-type]
    assert entry.build_engine(adapter, a_release()).llm is adapter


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


def test_f6_an_artifact_of_another_judge_stops_the_real_entry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    import json

    spy = OpenSpy()
    monkeypatch.setattr(entry, "open_store", spy)
    path = write_artifact(tmp_path, json.dumps(valid_artifact(judge_sha256="f" * 64)).encode())
    rc = exit_of(
        monkeypatch,
        argv_for(str(tmp_path / "x" / "m.db"), "--llm", "ollama", "--llm-url", URL, "--llm-release", str(path)),
    )
    assert rc == 2
    assert spy.calls == []
    assert capsys.readouterr().err.endswith("moss: error: --llm-release: refused: judge\n")


def test_f6_the_check_compares_the_field_to_the_constant_and_needs_no_script() -> None:
    source = (ROOT / "src" / "moss" / "release.py").read_text()
    assert "JUDGE_SHA256" in source and "eval_llm" not in source and "scripts" not in source


# --- the hash of the source in the image layout -----------------------------------------------------------------------


def test_f3_the_source_hash_is_the_same_for_a_copy_of_only_the_py_files_of_the_image(tmp_path: Path) -> None:
    """The image holds `src/moss/**/*.py` and nothing else of the repo (`Dockerfile`: `COPY src ./src`)."""
    copy = tmp_path / "site-packages" / "moss"
    package = Path(release.__file__).parent
    for path in package.rglob("*.py"):
        target = copy / path.relative_to(package)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    assert release.src_sha256(copy) == release.src_sha256()


# --- F4: the notice of the language model, four cells -----------------------------------------------------------------


@pytest.fixture
def world_of(tmp_path: Path) -> Iterator[Callable[[bool], World]]:
    made: list[World] = []

    def make(greeted: bool) -> World:
        folder = tmp_path / f"w{len(made)}"
        folder.mkdir()
        world = World(folder, greeted=greeted)
        made.append(world)
        return world

    yield make
    for world in made:
        world.close()


def reply(world: World, text: str, llm_on: bool, read: Reading | None = None) -> str:
    engine = None
    if llm_on:
        engine = make_engine(ScriptedLlm(read or Reading("unklar", "", "")), wall_start=NOW_DT).engine
    out = chat.respond(world.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT, engine=engine)
    assert len(out) == 1
    return out[0].text


HELP_OFF = cli_text.HELP_TEXT
HELP_ON = cli_text.HELP_TEXT + "\n" + NOTICE
FIRST_OFF = "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch. Ich speichere nichts ohne deine Bestätigung.\n"
FIRST_ON = FIRST_OFF + NOTICE + "\n"


def test_f4_the_texts_are_the_signed_words() -> None:
    assert cli_text.KI_NOTICE_TEXT == NOTICE
    assert cli_text.HELP_TEXT_LLM == HELP_ON
    assert cli_text.FIRST_CONTACT_TEXT_LLM == FIRST_ON
    assert cli_text.FIRST_CONTACT_TEXT == FIRST_OFF
    assert "\t" not in NOTICE


@pytest.mark.parametrize(
    ("llm_on", "greeted", "want"),
    [
        (False, False, HELP_OFF),  # first contact, Hilfe: the help text carries the notice, no greeting before it
        (False, True, HELP_OFF),
        (True, False, HELP_ON),
        (True, True, HELP_ON),
    ],
)
def test_f4_the_four_cells_of_the_help_answer(
    world_of: Callable[[bool], World], llm_on: bool, greeted: bool, want: str
) -> None:
    assert reply(world_of(greeted), "Hilfe", llm_on) == want


@pytest.mark.parametrize(
    ("llm_on", "greeted", "want"),
    [
        (False, False, FIRST_OFF + cli_text.UNKNOWN_TEXT),
        (False, True, cli_text.UNKNOWN_TEXT),
        (True, False, FIRST_ON + cli_text.UNKNOWN_TEXT),
        (True, True, cli_text.UNKNOWN_TEXT),
    ],
)
def test_f4_the_four_cells_of_an_answer_that_is_not_the_help(
    world_of: Callable[[bool], World], llm_on: bool, greeted: bool, want: str
) -> None:
    assert reply(world_of(greeted), "xyz", llm_on) == want


def test_f4_the_help_with_the_model_is_never_greeted_twice(world_of: Callable[[bool], World]) -> None:
    text = reply(world_of(False), "Hilfe", True)
    assert text.count(NOTICE) == 1
    assert "Hallo!" not in text


def test_f4_a_help_label_of_the_model_gets_the_same_text_as_the_word(world_of: Callable[[bool], World]) -> None:
    text = reply(world_of(False), "Ich brauche mal einen Überblick", True, Reading("hilfe", "", ""))
    assert text == HELP_ON


def test_f4_the_notice_is_only_with_the_model(world_of: Callable[[bool], World]) -> None:
    for text in ("Hilfe", "xyz", "Pause", "ja"):
        assert "Sprachmodell" not in reply(world_of(False), text, False)


def test_f4_the_notice_is_in_one_place() -> None:
    sources = "".join(p.read_text() for p in Path(cli_text.__file__).parent.rglob("*.py"))
    assert sources.count("Sprachmodell auf unserem Heimrechner") == 1
