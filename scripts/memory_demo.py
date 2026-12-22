"""Put the invented Muster family into a store as open proposals, to try `ja 1` and `nein 1` by hand.

    uv run python scripts/memory_demo.py --db DB --member N

Nothing becomes active here: this only proposes, a parent answers through `python -m moss`.
"""

import argparse
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from moss import memory
from moss.memory import Content, EntryError, Fact, Plan, Rhythm, Step, Stock, Word
from moss.scheduler import TZ
from moss.store import StoreError, open_store


def muster(today: date) -> tuple[Content, ...]:
    def day(days: int) -> date:
        return today + timedelta(days=days)

    lantern = Plan(
        title="Laternenfest",
        kind="occasion",
        occasion="Laterne",
        target_on=day(27),
        end_on=None,
        target_fixed=True,
        origin="person",
        steps=(
            Step("Laterne basteln", day(17), due_fixed=False, owner="open"),
            Step("Kerzen kaufen", day(20), due_fixed=False, owner="both"),
        ),
        questions=("Bringt jede Familie etwas zu essen mit?",),
    )
    return (
        lantern,
        Rhythm("Papiertonne", day(3), 2, "week", 1, at=None),
        Stock("Katzenfutter", 1000, today, 150, 3, 7),
        Fact("person", "Lena Muster", ("Leni",), "child"),
        Word("Halskette"),
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="memory_demo")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--member", type=int, required=True)
    args = parser.parse_args()
    now = int(time.time())
    try:
        conn = open_store(args.db, create=False)
    except StoreError as exc:
        print(f"memory_demo: {exc}", file=sys.stderr)
        return 3
    try:
        for content in muster(datetime.fromtimestamp(now, TZ).date()):
            number = memory.propose(conn, content, created_by=args.member, private=False, health=False, now=now)
            if number is not None:  # None: the word is known already
                print(f"{number} {type(content).__name__} {memory.label(content)}")
    except EntryError:
        print("memory_demo: no such active member", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
