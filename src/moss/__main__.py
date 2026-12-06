"""Entry point: python -m moss --channel cli"""

import argparse
import os
import sys
from pathlib import Path

from moss.app import run
from moss.channels.cli import CliChannel, cli_allowed
from moss.store import StoreError, open_store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli"], required=True)
    parser.add_argument("--db")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    conn = None
    if args.db is not None:
        try:
            conn = open_store(Path(args.db))
        except StoreError as exc:
            print(f"moss: {exc}", file=sys.stderr)
            return 3
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        rc = run(CliChannel(), is_allowed=cli_allowed)
    finally:
        if conn is not None:
            conn.close()
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
