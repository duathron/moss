import argparse
import os
import signal
import subprocess
import sys

import pytest

from moss.__main__ import build_parser
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT

USAGE = b"usage: moss [-h] --channel {cli}\n"


def env(**extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    base["PYTHONIOENCODING"] = "utf-8"
    base.update(extra)
    return base


def run_moss(args: list[str], data: bytes = b"", **extra: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "moss", *args],
        input=data,
        capture_output=True,
        timeout=30,
        env=env(**extra),
        check=False,
    )


HELP = HELP_TEXT.encode() + b"\n"
UNKNOWN = UNKNOWN_TEXT.encode() + b"\n"


def test_h5_invalid_utf8_input() -> None:
    p = run_moss(["--channel", "cli"], b"\xff\n")
    assert (p.returncode, p.stdout, p.stderr) == (0, UNKNOWN, b"")


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ([], b"moss: error: the following arguments are required: --channel\n"),
        (
            ["--channel", "telegram"],
            b"moss: error: argument --channel: invalid choice: 'telegram' (choose from 'cli')\n",
        ),
        (["--channel", "x"], b"moss: error: argument --channel: invalid choice: 'x' (choose from 'cli')\n"),
        (["--channel", "cli", "extra"], b"moss: error: unrecognized arguments: extra\n"),
    ],
)
def test_h10_bad_args(args: list[str], error: bytes) -> None:
    p = run_moss(args)
    assert (p.returncode, p.stdout, p.stderr) == (2, b"", USAGE + error)


def test_h11_channel_choices_pinned() -> None:
    actions = [a for a in build_parser()._actions if a.dest == "channel"]
    assert len(actions) == 1
    assert list(actions[0].choices) == ["cli"]
    assert actions[0].required is True
    assert isinstance(actions[0], argparse._StoreAction)


@pytest.mark.parametrize(
    ("data", "out"),
    [
        (b"Hilfe\n", HELP),
        (b"xyz\n", UNKNOWN),
        (b"Hilfe\nxyz\n", HELP + UNKNOWN),
        (b"", b""),
    ],
)
def test_h13_end_to_end(data: bytes, out: bytes) -> None:
    p = run_moss(["--channel", "cli"], data)
    assert (p.returncode, p.stdout, p.stderr) == (0, out, b"")


def test_h15_ascii_stdout_replaced() -> None:
    p = run_moss(["--channel", "cli"], b"Hilfe\n", PYTHONIOENCODING="ascii")
    assert (p.returncode, p.stdout, p.stderr) == (0, HELP_TEXT.encode("ascii", errors="replace") + b"\n", b"")
    assert b"?" in p.stdout


def test_h14_broken_pipe() -> None:
    p = subprocess.Popen(
        [sys.executable, "-m", "moss", "--channel", "cli"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env(),
        start_new_session=True,
    )
    try:
        assert p.stdout is not None
        p.stdout.close()
        p.stdout = None
        _, err = p.communicate(b"Hilfe\n" * 5, timeout=30)
        assert (p.returncode, err) == (1, b"")
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait(timeout=10)
