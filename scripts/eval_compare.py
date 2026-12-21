"""Compare the local model with Claude on the synthetic set (part 1e-3). Run by the owner, in his own terminal.

    MOSS_CLAUDE_KEY=... uv run --locked python -I scripts/eval_compare.py \\
        --url http://IPv4:PORT --out COMPARE.json 2>ERR

The set is only `evals/synthetic.jsonl`, read once through the set lock of part 1e-1 (it must equal `HEAD` and
`origin/main`); the very bytes it returns are asked, and only the sentences in those bytes may leave the machine.
Four entries: the local model, Claude Haiku, Claude Sonnet and the code alone, judged by the unchanged code of part
1e-1. Everything printed or written is a count, a hash or a short word. The key comes from `MOSS_CLAUDE_KEY` only and
is taken out of the environment as it is read; there is no option for it.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import time
from collections.abc import Callable, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NoReturn

import moss.__main__ as entry
from moss import release
from moss.brain import LABELS, MODEL
from moss.llm import Llm, OllamaLlm, prompt_hash

HERE: Final = Path(__file__).resolve().parent
REPO: Final = HERE.parent
KEY_ENV: Final = "MOSS_CLAUDE_KEY"
SCHEMA_VERSION: Final = 1
MAX_FAILED_IN_ROW: Final = 5
CLAUDE: Final = (("haiku", "claude-haiku-5-5"), ("sonnet", "claude-sonnet-5-5"))
ENTRY_FROM_ARTIFACT: Final = (
    "judgments",
    "routes",
    "n_llm",
    "code_richtig",
    "gain",
    "loss",
    "p50_ms",
    "p95_ms",
    "max_ms",
    "verdict",
)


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


llm_run = _sibling("eval_llm")
core = _sibling("eval_core")
eg = _sibling("eval_git")
ct = _sibling("claude_transport")
IMPORTED_SRC: Final = release.src_sha256()


@dataclass(frozen=True)
class Deps:
    """Everything the run takes from outside, so that a test can put a fake in its place."""

    adapter_factory: Callable[[str, Callable[[], float]], Llm] | None
    connection_factory: Callable[..., Any] | None
    locked_set: Callable[[Path], bytes]
    src_hash: Callable[[], str]
    src_at_import: str
    prompt_hash: Callable[[Any], str]
    clock: Callable[[], float]
    repo: Path
    home: Path
    environ: MutableMapping[str, str]


def default_deps() -> Deps:
    return Deps(
        adapter_factory=None,
        connection_factory=None,
        locked_set=eg.locked_set,
        src_hash=release.src_sha256,
        src_at_import=IMPORTED_SRC,
        prompt_hash=prompt_hash,
        clock=time.monotonic,
        repo=REPO,
        home=Path.home(),
        environ=os.environ,
    )


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print("compare: bad arguments", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="eval_compare", add_help=False)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True)
    return parser


def load_key(environ: MutableMapping[str, str]) -> str:
    """The key of `MOSS_CLAUDE_KEY`, taken out of the environment; a value of the wrong shape is a fixed stop."""
    value = environ.pop(KEY_ENV, None)
    if value is None or ct.KEY_PATTERN.fullmatch(value) is None:
        raise core.EvalAbort("key")
    return value


def compare_sha256() -> str:
    """The hash of the code that judges and asks: the judge of part 1e-1, the transport and this file."""
    digest = hashlib.sha256(llm_run.judge_sha256().encode("ascii"))
    for name in ("claude_transport", "eval_compare"):
        digest.update((HERE / f"{name}.py").read_bytes() + b"\0")
    return digest.hexdigest()


class ClaudeEvaluator(core.Evaluator):
    """The evaluator of the eval for a Claude line: a failed line is a line, a stop of the transport is a stop.

    The breaker of the brain is kept shut (a comparison measures each line, it does not skip any). A long run of failed
    lines stops the model instead: that is a broken connection, not a measurement.
    """

    def __init__(self, adapter: Llm, now: Any, clock: Callable[[], float], transport: Any) -> None:
        super().__init__(adapter, now, clock)
        self._transport = transport
        self._failed_in_row = 0

    def line(self, row: Any) -> Any:
        result = super().line(row)
        self.health.fails = 0
        if self._transport.fatal is not None:
            raise core.EvalAbort(self._transport.fatal)
        self._failed_in_row = self._failed_in_row + 1 if result.route in ("failed", "fallback") else 0
        if self._failed_in_row >= MAX_FAILED_IN_ROW:
            raise core.EvalAbort("breaker")
        return result


def _entry(es: Any, results: Sequence[Any], model: str, ph: str, src: str, judge: str, api: Any) -> dict[str, Any]:
    art = core.build_artifact(
        es,
        results,
        commit="unknown",
        model=model,
        prompt_hash=ph,
        src_sha256=src,
        judge_sha256=judge,
        set_kind="synthetic",
        code_only=model == "code",
        warmup_tries=0,
    )
    return {"model": model, **{key: art[key] for key in ENTRY_FROM_ARTIFACT}, "api": api}


def _run_ledgered(
    es: Any, evaluator: Any, ledger_path: Path, ph: str, src: str, judge: str, model: str, url: str
) -> tuple[list[Any], Any]:
    bind = core.ledger_bind(
        set_sha256=es.sha256, prompt_hash=ph, src_sha256=src, judge_sha256=judge, code_only=False, model=model, url=url
    )
    ledger = core.Ledger.open(ledger_path, bind)
    try:
        return core.run_set(es, evaluator, ledger), ledger
    finally:
        ledger.close()


def report(body: dict[str, Any], firsts: dict[str, dict[str, Any]]) -> list[str]:
    """The closed output: counts and words only."""
    lines = [f"compare: set n={body['n']} distinct={body['n_distinct']}"]
    for label, item in body["models"].items():
        lines.append(f"compare: {label} judgments " + " ".join(f"{k}={v}" for k, v in item["judgments"].items()))
        lines.append(f"compare: {label} routes " + " ".join(f"{k}={v}" for k, v in item["routes"].items()))
        lines.append(
            f"compare: {label} model n_llm={item['n_llm']} gain={item['gain']} loss={item['loss']}"
            f" code_richtig={item['code_richtig']} verdict={item['verdict']}"
        )
        lines.append(f"compare: {label} time p50_ms={item['p50_ms']} p95_ms={item['p95_ms']} max_ms={item['max_ms']}")
        api = item["api"]
        if api is not None:
            lines.append(
                f"compare: {label} api calls={api['calls']} input_tokens={api['input_tokens']}"
                f" output_tokens={api['output_tokens']}"
            )
            lines.append(
                f"compare: {label} stop_reasons " + " ".join(f"{k}={v}" for k, v in api["stop_reasons"].items())
            )
        first = firsts.get(label)
        if first is not None:
            lines.append(
                f"compare: first {label} stop_reason={first['stop_reason']} input_tokens={first['input_tokens']}"
                f" output_tokens={first['output_tokens']}"
            )
    return lines


def _run(argv: Sequence[str] | None, d: Deps) -> int:
    ns = build_parser().parse_args(argv)
    out = core.check_out(Path(ns.out), d.repo, d.home)
    core.check_target(out)
    raw = d.locked_set(d.repo)  # the one read of the set; refused before the key is looked at and before any call
    es = core.parse_set(raw)
    key = load_key(d.environ)
    src = d.src_at_import
    judge = compare_sha256()
    allowed = frozenset(row.text for row in es.rows)
    local = (d.adapter_factory or entry.build_adapter)(ns.url, d.clock)
    claude: list[tuple[str, str, Any, Llm]] = []
    for label, model in CLAUDE:
        transport = ct.ClaudeTransport(model, key, allowed, len(es.rows), d.connection_factory, d.clock)
        claude.append((label, model, transport, OllamaLlm(transport, d.clock, model=model, options=LABELS)))
    del key
    models: dict[str, dict[str, Any]] = {}
    firsts: dict[str, dict[str, Any]] = {}
    ledgers: list[Path] = []
    ledger_path = out.with_name(out.name + ".local.ledger")
    llm_run.warmup(local, d.clock)
    ph = d.prompt_hash(local)
    results, _ = _run_ledgered(es, core.Evaluator(local, es.now, d.clock), ledger_path, ph, src, judge, MODEL, ns.url)
    ledgers.append(ledger_path)
    models["local"] = _entry(es, results, MODEL, ph, src, judge, None)
    for label, model, transport, adapter in claude:
        ledger_path = out.with_name(out.name + f".{label}.ledger")
        ph = d.prompt_hash(adapter)
        evaluator = ClaudeEvaluator(adapter, es.now, d.clock, transport)
        results, _ = _run_ledgered(es, evaluator, ledger_path, ph, src, judge, model, ct.HOST)
        ledgers.append(ledger_path)
        stats = transport.stats()
        firsts_item = stats.pop("first")
        if firsts_item is not None:
            firsts[label] = firsts_item
        models[label] = _entry(es, results, model, ph, src, judge, stats)
    code = core.Evaluator(None, es.now, d.clock)
    models["code"] = _entry(es, [code.line(row) for row in es.rows], "code", "0" * 64, src, judge, None)
    if d.src_hash() != src:
        raise core.EvalAbort("source_changed")
    body = {
        "schema_version": SCHEMA_VERSION,
        "set_sha256": es.sha256,
        "n": len(es.rows),
        "n_distinct": es.distinct,
        "models": models,
    }
    core.write_new(out, json.dumps(body, indent=2).encode("ascii") + b"\n")
    for path in ledgers:
        core.Ledger.retire(path)  # a finished run's ledgers stay as evidence, never deleted
    for line in report(body, firsts):
        print(line)
    return 0


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """0 for a finished run, 2 for a refusal or an abort, 1 for anything else. Every message is fixed."""
    d = deps if deps is not None else default_deps()
    try:
        return _run(argv, d)
    except SystemExit:
        return 2
    except core.EvalAbort as stop:
        print(f"compare: abort {stop.reason}", file=sys.stderr)
        return 2
    except eg.SetLockError as refusal:
        print(f"compare: lock {refusal.reason}", file=sys.stderr)
        return 2
    except core.SetError as bad:
        print(f"compare: set line {bad.line} {bad.reason}", file=sys.stderr)
        return 2
    except core.OutError, release.ArtifactError:
        print("compare: output refused", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"compare: error {type(error).__name__}", file=sys.stderr)
        return 1


def install_excepthook() -> None:
    """A traceback can carry a text: print the type of the exception and nothing else."""

    def hook(kind: type[BaseException], value: BaseException, tb: object) -> None:
        print(f"compare: error {kind.__name__}", file=sys.stderr)

    sys.excepthook = hook


if __name__ == "__main__":
    install_excepthook()
    sys.exit(main())
