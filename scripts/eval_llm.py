"""Run the eval of the language model path (part 1e-1).

    uv run --locked python -I scripts/eval_llm.py --url http://127.0.0.1:11434 --out ARTIFACT [--set PATH]
        [--code-only] [--show-text]

Without `--set` the set is `evals/synthetic.jsonl`, read once through the set lock (it must equal `HEAD` and
`origin/main`). With `--set` the set counts as private. Everything printed or written is a count, a hash or a short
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
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NoReturn

import moss.__main__ as entry
from moss import release
from moss.brain import MODEL
from moss.llm import Llm, Reading, prompt_hash

HERE: Final = Path(__file__).resolve().parent
REPO: Final = HERE.parent
WARMUP_TEXT: Final = "Erinnere mich morgen um 15 Uhr an den Zahnarzt von Familie Muster"
WARMUP_TRIES: Final = 3
WARMUP_SECONDS: Final = 30.0
MAX_ROW_LINES: Final = 200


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
# The hash of the source that was just imported, taken before any file read, git call or set parse: the artifact binds
# to the code that runs, and an edit later in the run is caught by the comparison at its end.
IMPORTED_SRC: Final = release.src_sha256()


@dataclass(frozen=True)
class Deps:
    """Everything the run takes from outside, so that a test can put a fake in its place."""

    adapter_factory: Callable[[str, Callable[[], float]], Llm] | None
    locked_set: Callable[[Path], bytes]
    tree_dirty: Callable[[Path], bool]
    head_commit: Callable[[Path], str]
    src_hash: Callable[[], str]
    src_at_import: str
    prompt_hash: Callable[[Any], str]
    clock: Callable[[], float]
    repo: Path
    home: Path


def default_deps() -> Deps:
    return Deps(
        adapter_factory=None,
        locked_set=eg.locked_set,
        tree_dirty=eg.tree_dirty,
        head_commit=eg.head_commit,
        src_hash=release.src_sha256,
        src_at_import=IMPORTED_SRC,
        prompt_hash=prompt_hash,
        clock=time.monotonic,
        repo=REPO,
        home=Path.home(),
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print("eval: bad arguments", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="eval_llm", add_help=False)
    parser.add_argument("--url")
    parser.add_argument("--out", required=True)
    parser.add_argument("--set", dest="set_path")
    parser.add_argument("--code-only", action="store_true")
    parser.add_argument("--show-text", action="store_true")
    return parser


def warmup(adapter: Llm, clock: Callable[[], float]) -> int:
    """Ask once per try until the model answers; the number of tries, or an abort after `WARMUP_TRIES`."""
    for tries in range(1, WARMUP_TRIES + 1):
        if isinstance(adapter.read(WARMUP_TEXT, clock() + WARMUP_SECONDS), Reading):
            return tries
    raise core.EvalAbort("warmup")


def judge_sha256() -> str:
    """The hash of the eval code that judges (core, git reader, this file): a changed judge starts a new ledger."""
    digest = hashlib.sha256()
    for name in ("eval_core", "eval_git", "eval_llm"):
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
            f"eval: model n_llm={art['n_llm']} gain={art['gain']} loss={art['loss']} code_richtig={art['code_richtig']}"
            f" warmup_tries={art['warmup_tries']}",
        ),
        ("out", f"eval: time p50_ms={art['p50_ms']} p95_ms={art['p95_ms']} max_ms={art['max_ms']}"),
        ("out", f"eval: verdict {art['verdict']} failed={','.join(release.rule_failures(art)) or 'none'}"),
    ]
    shown = 0
    for row, result in zip(es.rows, results, strict=True):
        judgment = core.judge(core.expect_token(row.expect), result.got)
        if judgment == "richtig" or shown >= MAX_ROW_LINES:
            continue
        shown += 1
        tail = f" {row.text}" if show_text and kind == "synthetic" else ""
        lines.append(("out", f"row {row.number}: {result.got} {result.route} {judgment}{tail}"))
    return lines


def _read_set(ns: argparse.Namespace, d: Deps) -> tuple[bytes, str]:
    if ns.set_path is not None:
        return eg.read_file_once(Path(ns.set_path)), "private"
    return d.locked_set(d.repo), "synthetic"


def _run(argv: Sequence[str] | None, d: Deps) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    if ns.url is None and not ns.code_only:
        parser.error("url")
    out = core.check_out(Path(ns.out), d.repo, d.home)
    core.check_target(out)  # before the warmup and the first model call: a target that would be refused at the end
    ledger_path = out.with_name(out.name + ".ledger")
    if ns.set_path is not None:
        core.check_not_set(ns.set_path, out, ledger_path)
    raw, kind = _read_set(ns, d)
    try:
        if d.tree_dirty(d.repo):
            print("eval: hint tree_not_clean", file=sys.stderr)
    except eg.SetLockError:
        print("eval: hint tree_unknown", file=sys.stderr)
    es = core.parse_set(raw)
    src_before = d.src_at_import
    adapter = None
    ph = "0" * 64
    if not ns.code_only:
        adapter = (d.adapter_factory or entry.build_adapter)(ns.url, d.clock)
        ph = d.prompt_hash(adapter)
    judge_hash = judge_sha256()
    bind = core.ledger_bind(
        set_sha256=es.sha256,
        prompt_hash=ph,
        src_sha256=src_before,
        judge_sha256=judge_hash,
        code_only=ns.code_only,
        model=MODEL,
        url=ns.url or "",
    )
    ledger = core.Ledger.open(ledger_path, bind)  # first: a folder others can enter is refused before any model call
    resumed = len(ledger.done)
    try:
        tries = 0 if adapter is None else warmup(adapter, d.clock)
        results = core.run_set(es, core.Evaluator(adapter, es.now, d.clock), ledger)
    finally:
        ledger.close()
    if d.src_hash() != src_before:
        raise core.EvalAbort("source_changed")
    art = core.build_artifact(
        es,
        results,
        commit=d.head_commit(d.repo),
        model=MODEL,
        prompt_hash=ph,
        src_sha256=src_before,
        judge_sha256=judge_hash,
        set_kind=kind,
        code_only=ns.code_only,
        warmup_tries=tries,
    )
    # From here on no complete ledger outlives the measurement. A failure before this line (source_changed, head_commit,
    # build_artifact) or a failed retire leaves the complete ledger: the next run resumes the same bound measurement.
    core.Ledger.retire(ledger_path)
    core.write_new(out, json.dumps(art, indent=2).encode("ascii") + b"\n")
    for stream, line in report(es, results, art, kind, ns.show_text, resumed):
        print(line, file=sys.stderr if stream == "err" else sys.stdout)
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
