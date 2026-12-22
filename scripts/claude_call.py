"""One real call to the Claude API with a fixed, invented text. The owner starts it; it costs a fraction of a cent.

    uv run --locked python -I scripts/claude_call.py PATH_OF_THE_KEY_FILE

It goes the way every request goes: filter, door, transport. It shows the log line of the door, the result as a fixed
word, duration, tokens and cost, and nothing of the text or the answer. It does not start if the call could cost more
than `CAP`. The key file holds one line `MOSS_CLAUDE_KEY=...` and belongs to its owner alone (0600).
"""

import argparse
import sys
import time
from datetime import date
from typing import Final

from moss.claude import RUN_SETTINGS, Door, Failed, ask
from moss.privacy import Name, NotSent, Piece, outgoing

CAP: Final = 0.50  # USD
# USD per million tokens of Claude Sonnet 5.6, and 10 % on top for `inference_geo: us` (model overview and data
# residency pages of the API reference, read on 2026-12-22)
PRICE_IN: Final = 2.0
PRICE_OUT: Final = 10.0
US_ONLY: Final = 1.1
MOST_IN: Final = 5000  # tokens of instruction, schema and this text, far above what they are
REQUESTS: Final = 2  # the call and its one retry
RUN: Final = "probe"

FAMILY: Final = (Name("Person", "Mika Muster", ("Miki",), "Kind", date(2019, 4, 3)),)
TEXT: Final = "Mika ist am 3.4.2019 geboren und geht am Samstag um 15 Uhr mit Laura schwimmen."


def cost(tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * PRICE_IN + tokens_out * PRICE_OUT) * US_ONLY / 1_000_000


def most_it_can_cost() -> float:
    return REQUESTS * cost(MOST_IN, RUN_SETTINGS[RUN].max_tokens)


def german(number: float, digits: int) -> str:
    return f"{number:.{digits}f}".replace(".", ",")


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="claude_call.py")
    parser.add_argument("key_file")
    key_file = parser.parse_args(arguments).key_file
    if most_it_can_cost() > CAP:
        print(f"Nicht gestartet: der Aufruf könnte mehr als {german(CAP, 2)} USD kosten.")
        return 2
    today = date.today()
    piece = Piece(text=TEXT, private=False, health=False, creator=0)
    filtered = outgoing(
        RUN_SETTINGS[RUN].filtered_as,
        [piece],
        names=FAMILY,
        plain_words=(),
        asked_by=None,
        today=today,
        birthday=None,
    )
    if isinstance(filtered, NotSent):
        print("Nicht gestartet: der Filter ist nicht einsatzbereit.")
        return 2
    door = Door(key_file, print)
    start = time.monotonic()
    result = ask(door, RUN, filtered, today, names=FAMILY)
    seconds, used = time.monotonic() - start, door.stats()
    word = result.reason if isinstance(result, Failed) else "ok"
    print(f"Ergebnis: {word}")
    print(f"Dauer: {german(seconds, 1)} s")
    print(f"Tokens: {used['input_tokens']} hinein, {used['output_tokens']} heraus")
    print(f"Kosten: {german(cost(used['input_tokens'], used['output_tokens']), 4)} USD (nach den gemeldeten Tokens)")
    return 0 if word == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
