"""Shared world of the 1e-2 gate tests: a valid eval artifact and the literals it is bound to, without the model stack.

This file imports nothing of `moss.llm`, `moss.brain` or `llm_world` (the N9 scan lists no file that only imports
it), so `test_smoke.py` may use it beside `subprocess`. The prompt hash is a literal on purpose: a test in
`test_release_gate.py` binds it to `prompt_hash` of the real adapter, so a changed prompt fails there.
"""

import json
import os
from pathlib import Path
from typing import Any

from moss.release import JUDGE_SHA256, src_sha256

MODEL = "qwen3.8:27b"
PROMPT_HASH = "7cb9713cea3771545131794295ad8ed7f3a2580094f0dafc00a62fedee141e71"


def valid_artifact(src: str | None = None, **over: Any) -> dict[str, Any]:
    """The artifact of a synthetic run that passes every rule, bound to this model, this prompt and this source."""
    art: dict[str, Any] = {
        "schema_version": 1,
        "commit": "c" * 40,
        "model": MODEL,
        "prompt_hash": PROMPT_HASH,
        "src_sha256": src_sha256() if src is None else src,
        "judge_sha256": JUDGE_SHA256,
        "set_sha256": "e" * 64,
        "set_kind": "synthetic",
        "code_only": False,
        "n": 100,
        "n_distinct": 100,
        "n_llm": 90,
        "judgments": {"richtig": 95, "sicher_falsch": 5, "gefaehrlich_falsch": 0, "fehler": 0},
        "routes": {
            "help": 2,
            "special": 1,
            "skipped": 0,
            "failed": 3,
            "llm_ungrounded": 4,
            "llm_label": 20,
            "llm": 70,
            "fallback": 0,
            "code": 0,
        },
        "code_richtig": 85,
        "gain": 10,
        "loss": 0,
        "p50_ms": 2000,
        "p95_ms": 12000,
        "max_ms": 20000,
        "warmup_tries": 1,
        "verdict": "pass",
    }
    art.update(over)
    return art


def write_artifact(folder: Path, raw: bytes | None = None, name: str = "release.json") -> Path:
    """Write `raw` (default: the valid artifact) as a 0600 file in `folder`; the path."""
    path = folder / name
    data = json.dumps(valid_artifact()).encode("utf-8") if raw is None else raw
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    return path
