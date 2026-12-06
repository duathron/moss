"""Entry point: python -m moss --channel cli"""

import argparse
import os
import sys

from moss.app import run
from moss.channels.cli import CliChannel, cli_allowed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli"], required=True)
    return parser


def main() -> int:
    build_parser().parse_args()
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    rc = run(CliChannel(), is_allowed=cli_allowed)
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
