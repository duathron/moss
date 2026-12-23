"""Measure how well moss understands a message with Claude, and write the artifact a release is checked by.

    uv run --locked python -I scripts/eval_llm.py --key KEYFILE --out ARTIFACT [--set PATH] [--show-text]
    uv run --locked python -I scripts/eval_llm.py --code-only --out ARTIFACT [--set PATH] [--show-text]

With `--key` every sentence the code does not understand alone goes through the filter and the door to Claude, for the
invented family of `filter_case.py`. The door allows 60 requests per start: the run stops with "abort limit", and the
same command goes on where it stopped. An aborted request counts as wrong and is not asked again. `--code-only` asks
nobody. OPEN: the door sends only for its own day, the set has a fixed one; on any other day the run stops with
"abort date" before the key is read.

Without `--set` the set is `evals/synthetic.jsonl`, read once through the set lock (it must equal `HEAD` and
`origin/main`). With `--set` the set counts as private; only the invented set named in `release.py` releases, any other
is evidence beside it. Everything printed or written is a count, a hash or a short
word; a sentence is printed only for the synthetic set and only with `--show-text`.
"""

import argparse
import hashlib
import importlib.util
import json
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NoReturn

from moss import release
from moss.brain import request_hash
from moss.claude import MODEL, Door
from moss.scheduler import TZ

HERE: Final = Path(__file__).resolve().parent
REPO: Final = HERE.parent
MAX_ROW_LINES: Final = 200
NO_PROMPT: Final = "0" * 64  # of a run that asks nobody


def _sibling(name: str) -> ModuleType:
    """A helper module of this folder, loaded by path (`python -I` keeps the script folder off the import path)."""
    path = HERE / f"{name}.py"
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


core = _sibling("eval_core")
eg = _sibling("eval_git")
fc = _sibling("filter_case")
# The hash of the source that was just imported, taken before any file read, git call or set parse: the artifact binds
# to the code that runs, and an edit later in the run is caught by the comparison at its end.
IMPORTED_SRC: Final = release.src_sha256()


@dataclass(frozen=True)
class Deps:
    """Everything the run takes from outside, so that a test can put a fake in its place."""

    open_door: Callable[[str], Any]
    locked_set: Callable[[Path], bytes]
    head_commit: Callable[[Path], str]
    src_hash: Callable[[], str]
    src_at_import: str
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


def judge_sha256() -> str:
    """The hash of what judges (core, git reader, this file, the family): a changed judge starts a new ledger."""
    digest = hashlib.sha256()
    for name in ("eval_core", "eval_git", "eval_llm", "filter_case"):
        digest.update((HERE / f"{name}.py").read_bytes() + b"\0")
    return digest.hexdigest()


def report(
    es: Any, results: Sequence[Any], art: dict[str, Any], kind: str, show_text: bool, resumed: int
) -> list[tuple[str, str]]:
    """The closed output: (stream, line) pairs. A sentence only for the synthetic set and only with `show_text`."""
    lines = [
        ("out", f"eval: set kind={kind} n={art['n']} distinct={art['n_distinct']}"),
        ("out", f"eval: resumed {resumed} of {art['n']}"),
        ("out", "eval: judgments " + " ".join(f"{k}={v}" for k, v in art["judgments"].items())),
        ("out", "eval: routes " + " ".join(f"{k}={v}" for k, v in art["routes"].items())),
        (
            "out",
            f"eval: claude n={art['n_claude']} richtig={art['claude_richtig']} gain={art['gain']} loss={art['loss']}"
            f" code_richtig={art['code_richtig']} aborted_richtig={art['aborted_richtig']}",
        ),
        ("out", f"eval: time p50_ms={art['p50_ms']} p95_ms={art['p95_ms']} max_ms={art['max_ms']}"),
        ("out", f"eval: verdict {art['verdict']} failed={','.join(release.rule_failures(art)) or 'none'}"),
    ]
    shown = 0
    for row, result in zip(es.rows, results, strict=True):
        judgment = core.judge_line(core.expect_token(row.expect), result)
        if judgment == "richtig" or shown >= MAX_ROW_LINES:
            continue
        shown += 1
        tail = f" {ascii(row.text)}" if show_text and kind == "synthetic" else ""
        lines.append(("out", f"row {row.number}: {result.got} {result.route} {judgment}{tail}"))
    return lines


def _read_set(ns: argparse.Namespace, d: Deps) -> tuple[bytes, str]:
    if ns.set_path is not None:
        return eg.read_file_once(Path(ns.set_path)), "private"
    return d.locked_set(d.repo), "synthetic"


def _run(argv: Sequence[str] | None, d: Deps) -> int:
    ns = build_parser().parse_args(argv)
    out = core.check_out(Path(ns.out), d.repo, d.home)
    core.check_target(out)  # before the first request: a target that would be refused at the end
    ledger_path = out.with_name(out.name + ".ledger")
    if ns.set_path is not None:
        core.check_not_set(ns.set_path, out, ledger_path)
    raw, kind = _read_set(ns, d)
    es = core.parse_set(raw)
    src_before = d.src_at_import
    if not ns.code_only and d.today() != es.now.date():
        raise core.EvalAbort("date")  # the door would refuse every sentence, and each would count as aborted
    door = None if ns.code_only else d.open_door(ns.key)
    judge_hash = judge_sha256()
    prompt_hash = NO_PROMPT if ns.code_only else request_hash()
    bind = core.ledger_bind(
        set_sha256=es.sha256,
        prompt_hash=prompt_hash,
        src_sha256=src_before,
        judge_sha256=judge_hash,
        code_only=ns.code_only,
        model=MODEL,
    )
    ledger = core.Ledger.open(ledger_path, bind)  # first: a folder others can enter is refused before any request
    resumed = len(ledger.done)
    try:
        results = core.run_set(es, core.Evaluator(door, es.now, d.clock, family), ledger)
    except core.EvalAbort:
        print(f"eval: kept {len(ledger.done)} of {len(es.rows)}", file=sys.stderr)
        raise
    finally:
        ledger.close()
    if d.src_hash() != src_before:
        raise core.EvalAbort("source_changed")
    art = core.build_artifact(
        es,
        results,
        commit=d.head_commit(d.repo),
        model=MODEL,
        prompt_hash=prompt_hash,
        src_sha256=src_before,
        judge_sha256=judge_hash,
        set_kind=kind,
        code_only=ns.code_only,
    )
    # From here on no complete ledger outlives the measurement. A failure before this line (source_changed, head_commit,
    # build_artifact) or a failed retire leaves the complete ledger: the next run resumes the same bound measurement.
    core.Ledger.retire(ledger_path)
    core.write_new(out, json.dumps(art, indent=2).encode("ascii") + b"\n")
    for stream, line in report(es, results, art, kind, ns.show_text, resumed):
        print(line, file=sys.stderr if stream == "err" else sys.stdout)
    if es.sha256 != release.SET_SHA256:  # `release.check` refuses it, however good its verdict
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
