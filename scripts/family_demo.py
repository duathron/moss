"""Show what Claude would get of a sentence, with the names this store knows now. Nothing is sent, nothing is stored.

    uv run python scripts/family_demo.py --db DB --member N ["Lass Filou bitte nicht aufs Sofa"]

Run it beside `python -m moss --channel cli --db DB`: once before moss knows the animal and once after the yes.
"""

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from moss import family, memory
from moss.privacy import NotSent, Piece, outgoing
from moss.scheduler import TZ
from moss.store import StoreError, open_store

SENTENCE = "Lass Filou bitte nicht aufs Sofa"


def main() -> int:
    parser = argparse.ArgumentParser(prog="family_demo")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--member", type=int, required=True)
    parser.add_argument("text", nargs="?", default=SENTENCE)
    args = parser.parse_args()
    try:
        conn = open_store(args.db, create=False)
    except StoreError as exc:
        print(f"family_demo: {exc}", file=sys.stderr)
        return 3
    try:
        if not memory.is_active_member(conn, args.member):
            print("family_demo: no such active member", file=sys.stderr)
            return 2
        names, plain_words = family.for_filter(conn, args.member)
    finally:
        conn.close()
    today = datetime.fromtimestamp(time.time(), TZ).date()
    # as `brain` does it for a message of a parent
    piece = Piece(text=args.text, private=False, health=False, creator=0)
    result = outgoing(
        "verstehen", [piece], names=names, plain_words=plain_words, asked_by=None, today=today, birthday=None
    )
    print(f"Du schreibst:   {args.text}")
    if isinstance(result, NotSent):
        print(f"Claude bekäme:  nichts ({result.reason})")
    else:
        print(f"Claude bekäme:  {result.texts[0]}")
    print("Gesendet wurde nichts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
