"""Shared world of the release gate tests: a valid eval artifact and the literals it is bound to, without the model.

This file imports nothing of `moss.claude`, `moss.brain` or `llm_world`. The model is a literal; a test in
`test_release_gate.py` binds it to the model of the door. The hash of the requests is any hash: the test that needs the
real one puts it in.
"""

from typing import Any

from moss.release import JUDGE_SHA256, SET_SHA256, src_sha256

MODEL = "claude-sonnet-5-6"
PROMPT_HASH = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"


def valid_artifact(src: str | None = None, **over: Any) -> dict[str, Any]:
    """The artifact of a synthetic run that passes every rule, bound to this model, `PROMPT_HASH` and this source."""
    art: dict[str, Any] = {
        "schema_version": 2,
        "commit": "c" * 40,
        "model": MODEL,
        "prompt_hash": PROMPT_HASH,
        "src_sha256": src_sha256() if src is None else src,
        "judge_sha256": JUDGE_SHA256,
        "set_sha256": SET_SHA256,
        "set_kind": "synthetic",
        "code_only": False,
        "n": 142,
        "n_distinct": 142,
        "n_claude": 94,
        "claude_richtig": 90,
        "judgments": {"richtig": 138, "sicher_falsch": 3, "gefaehrlich_falsch": 0, "fehler": 1},
        "routes": {"code": 32, "filter": 16, "asked": 93, "aborted": 1},
        "code_richtig": 91,
        "gain": 47,
        "loss": 0,
        "aborted_richtig": 0,
        "p50_ms": 2000,
        "p95_ms": 12000,
        "max_ms": 20001,
        "verdict": "pass",
    }
    art.update(over)
    return art
