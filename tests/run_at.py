"""Start moss as if it were another time, for tests and to see a morning or a Sunday without waiting for it.

    uv run python tests/run_at.py "2027-02-07 17:59" --channel cli --db DB

The clock begins there, in the time of Berlin, and goes on. Only the one function that tells moss the time is replaced;
in `src/` there is no switch for it. The door to Claude has its own clock and refuses every other day.
"""

import sys
import time
from datetime import datetime

from moss import __main__ as entry
from moss.scheduler import TZ


def main() -> int:
    began, real = datetime.fromisoformat(sys.argv[1]).replace(tzinfo=TZ).timestamp(), time.monotonic()
    entry.wall_clock = lambda: datetime.fromtimestamp(began + time.monotonic() - real, TZ)
    sys.argv[1:] = sys.argv[2:]
    return entry.main()


if __name__ == "__main__":
    sys.exit(main())
