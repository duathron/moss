"""T13: importing `moss.leakcheck` loads no LIGHT module (import time only).

This pins the import graph of the leak-check module; it does not isolate the leak-check CI step from the workspace.
The LIGHT module `cli_text.py` is held to constant text by a separate test (T12b in tests/test_tier.py).
"""

import contextlib
import os
import signal
import subprocess
import sys

LIGHT_MODULES = ("moss.cli_text",)


def loaded_after_import(module: str) -> list[str]:
    code = f"import sys\nimport {module}\nprint(','.join(m for m in {LIGHT_MODULES!r} if m in sys.modules))\n"
    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("PYTHON")},
    )
    try:
        out, err = proc.communicate(timeout=30)
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
    assert proc.returncode == 0, err
    return [m for m in out.strip().split(",") if m]


def test_leakcheck_import_loads_no_light_module() -> None:
    assert loaded_after_import("moss.leakcheck") == []


def test_null_control_chat_import_loads_the_light_module() -> None:
    assert sorted(loaded_after_import("moss.chat")) == sorted(LIGHT_MODULES)
