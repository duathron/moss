"""Measure how well moss understands a message with Claude, and write the artifact a release is checked by.

    uv run --locked python -I scripts/eval_llm.py --key KEYFILE --out ARTIFACT [--set PATH] [--show-text]
    uv run --locked python -I scripts/eval_llm.py --code-only --out ARTIFACT [--set PATH] [--show-text]

With `--key` every sentence the code does not understand alone goes through the filter and the door to Claude, for the
invented family of `filter_case.py`. Only the set named in `release.py` is sent: the filter does not know the names in
another one ("abort set"). The door allows 60 requests per start: the run stops with "abort limit", and the same command
goes on where it stopped. An aborted request counts as wrong and is not asked again, also after Ctrl-C or a crash.
`--code-only` asks nobody. OPEN: the door sends only for its own day, the set has a fixed one; on any other day the run
stops with "abort date" before the key is read.

A finished run is final: the same command shows its result again and asks nobody. After a change of the code, the set
or the judge it stops with "abort other_state"; a new measurement takes another ARTIFACT, and no artifact is ever
replaced. "abort running": another run works in the same folder.

Without `--set` the set is `evals/synthetic.jsonl`, read once through the set lock (it must equal `HEAD` and
`origin/main`). A set that is not the one in `release.py` counts as private with `--set`, and it releases nothing.
Everything printed or written is a count, a hash or a short word; a sentence is printed only for the synthetic set and
only with `--show-text`.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NoReturn

if __name__ == "__main__":
    # Python would take an old cache file whose source has the same size and second. No file can lie below this name, so
    # everything of moss is compiled from the source that is hashed.
    sys.pycache_prefix = os.devnull
    sys.dont_write_bytecode = True

HERE: Final = Path(__file__).resolve().parent
REPO: Final = HERE.parent
MAX_ROW_LINES: Final = 200
NO_PROMPT: Final = "0" * 64  # of a run that asks nobody


def _load(name: str, folder: Path = HERE) -> ModuleType:
    """A module by its path (`python -I` keeps the script folder off the import path)."""
    path = folder / f"{name}.py"
    existing = sys.modules.get(name)
    if existing is not None and Path(getattr(existing, "__file__", "")).resolve() == path:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def judge_sha256() -> str:
    """The hash of what judges: the core, the git reader, this file and the family."""
    digest = hashlib.sha256()
    for name in ("eval_core", "eval_git", "eval_llm", "filter_case"):
        digest.update((HERE / f"{name}.py").read_bytes() + b"\0")
    return digest.hexdigest()


# Both hashes are older than every import of what they cover, and the run compares them with the files again at its end:
# the artifact names the code that ran. (`release.py`, loaded here by its path, imports nothing of moss.)
IMPORTED_SRC: Final = _load("release", REPO / "src" / "moss").src_sha256()
IMPORTED_JUDGE: Final = judge_sha256()

from moss import release
from moss.brain import request_hash
from moss.claude import MODEL, Door
from moss.scheduler import TZ

core = _load("eval_core")
eg = _load("eval_git")
fc = _load("filter_case")


@dataclass(frozen=True)
class Deps:
    """Everything the run takes from outside, so that a test can put a fake in its place."""

    open_door: Callable[[str], Any]
    locked_set: Callable[[Path], bytes]
    head_commit: Callable[[Path], str]
    src_hash: Callable[[], str]
    src_at_import: str
    judge_hash: Callable[[], str]
    judge_at_import: str
    set_sha256: str  # the only set that is sent
    clock: Callable[[], float]
    today: Callable[[], date]
    repo: Path
    home: Path


def _log(line: str) -> None:
    """The lines of the door: fixed words and numbers, one per request."""
    print(f"eval: {line}", file=sys.stderr, flush=True)


def family() -> tuple[tuple[Any, ...], tuple[str, ...]]:
    """The invented family of the measuring scripts, for every sentence the same."""
    return tuple(fc._name(entry) for entry in fc.MUSTER), ()


def default_deps() -> Deps:
    return Deps(
        open_door=lambda key_file: Door(key_file, _log),
        locked_set=eg.locked_set,
        head_commit=eg.head_commit,
        src_hash=release.src_sha256,
        src_at_import=IMPORTED_SRC,
        judge_hash=judge_sha256,
        judge_at_import=IMPORTED_JUDGE,
        set_sha256=release.SET_SHA256,
        clock=time.monotonic,
        today=lambda: datetime.now(TZ).date(),
        repo=REPO,
        home=Path.home(),
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print("eval: bad arguments", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="eval_llm", add_help=False)
    parser.add_argument("--out", required=True)
    parser.add_argument("--set", dest="set_path")
    way = parser.add_mutually_exclusive_group(required=True)
    way.add_argument("--key")
    way.add_argument("--code-only", action="store_true")
    parser.add_argument("--show-text", action="store_true")
    return parser


def summary(art: dict[str, Any]) -> list[str]:
    """The counts of an artifact as lines."""
    return [
        f"eval: set kind={art['set_kind']} n={art['n']} distinct={art['n_distinct']}",
        "eval: judgments " + " ".join(f"{k}={v}" for k, v in art["judgments"].items()),
        "eval: routes " + " ".join(f"{k}={v}" for k, v in art["routes"].items()),
        f"eval: claude n={art['n_claude']} richtig={art['claude_richtig']} gain={art['gain']} loss={art['loss']}"
        f" code_richtig={art['code_richtig']} aborted_richtig={art['aborted_richtig']}",
        f"eval: time p50_ms={art['p50_ms']} p95_ms={art['p95_ms']} max_ms={art['max_ms']}",
        f"eval: verdict {art['verdict']} failed={','.join(release.rule_failures(art)) or 'none'}",
    ]


def wrong_rows(es: Any, results: Sequence[Any], show_text: bool) -> list[str]:
    """One line per sentence that is not right, with its text only if `show_text`."""
    lines: list[str] = []
    for row, result in zip(es.rows, results, strict=True):
        judgment = core.judge_line(core.expect_token(row.expect), result)
        if judgment != "richtig" and len(lines) < MAX_ROW_LINES:
            tail = f" {ascii(row.text)}" if show_text else ""
            lines.append(f"row {row.number}: {result.got} {result.route} {judgment}{tail}")
    return lines


def _run(argv: Sequence[str] | None, d: Deps) -> int:
    ns = build_parser().parse_args(argv)
    out = core.check_out(Path(ns.out), d.repo, d.home)
    ledger_path = out.with_name(out.name + ".ledger")
    if ns.set_path is not None:
        core.check_not_set(ns.set_path, out, ledger_path)
    stored = core.stored_artifact(out)
    es = core.parse_set(d.locked_set(d.repo) if ns.set_path is None else eg.read_file_once(Path(ns.set_path)))
    shipped = es.sha256 == d.set_sha256
    if not ns.code_only and not shipped:
        raise core.EvalAbort("set")  # it may hold real sentences: neither the key is read nor the door opened
    state = {
        "set_sha256": es.sha256,
        "prompt_hash": NO_PROMPT if ns.code_only else request_hash(),
        "src_sha256": d.src_at_import,
        "judge_sha256": d.judge_at_import,
        "code_only": ns.code_only,
        "model": MODEL,
    }
    if stored is not None:
        if any(stored[name] != value for name, value in state.items()):
            raise core.EvalAbort("other_state")
        print("\n".join([*summary(stored), "eval: finished before, nobody was asked"]))
        return 0
    if not ns.code_only and d.today() != es.now.date():
        raise core.EvalAbort("date")  # the door would refuse every sentence, and each would count as aborted
    with core.one_run(out.parent):
        ledger = core.Ledger.open(ledger_path, core.ledger_bind(**state))
        resumed = len(ledger.done)
        try:
            door = None if ns.code_only else d.open_door(ns.key)
            results = core.run_set(es, core.Evaluator(door, es.now, d.clock, family), ledger)
        except core.EvalAbort:
            print(f"eval: kept {len(ledger.done)} of {len(es.rows)}", file=sys.stderr)
            raise
        finally:
            ledger.close()
        if (d.src_hash(), d.judge_hash()) != (d.src_at_import, d.judge_at_import):
            raise core.EvalAbort("source_changed")
        kind = "synthetic" if shipped or ns.set_path is None else "private"
        rest = {name: value for name, value in state.items() if name != "set_sha256"}
        art = core.build_artifact(es, results, commit=d.head_commit(d.repo), set_kind=kind, **rest)
        # The complete ledger stays: if the artifact cannot be written, the next start writes it and asks nobody.
        core.write_new(out, json.dumps(art, indent=2).encode("ascii") + b"\n")
    lines = [*summary(art), f"eval: resumed {resumed} of {art['n']}"]
    lines += wrong_rows(es, results, ns.show_text and kind == "synthetic")
    print("\n".join(lines))
    if not shipped:  # `release.check` refuses it, however good its verdict
        print("eval: this set releases nothing")
    return 0


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """0 for a finished run (the verdict is in the artifact), 2 for a refusal or an abort, 1 for anything else."""
    d = deps if deps is not None else default_deps()
    try:
        return _run(argv, d)
    except SystemExit:
        return 2
    except core.EvalAbort as stop:
        print(f"eval: abort {stop.reason}", file=sys.stderr)
        return 2
    except eg.SetLockError as refusal:
        print(f"eval: lock {refusal.reason}", file=sys.stderr)
        return 2
    except core.SetError as bad:
        print(f"eval: set line {bad.line} {bad.reason}", file=sys.stderr)
        return 2
    except core.OutError, release.ArtifactError:
        print("eval: output refused", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"eval: error {type(error).__name__}", file=sys.stderr)
        return 1


def install_excepthook() -> None:
    """A traceback can carry a sentence of a private set: print the type of the exception and nothing else."""

    def hook(kind: type[BaseException], value: BaseException, tb: object) -> None:
        print(f"eval: error {kind.__name__}", file=sys.stderr)

    sys.excepthook = hook


if __name__ == "__main__":
    install_excepthook()
    sys.exit(main())
