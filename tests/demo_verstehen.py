"""Show what would go to Claude and what moss answers. Claude is simulated: no key, no network, nothing is kept.

    uv run --locked python tests/demo_verstehen.py

The family is invented (Familie Muster). The filter, the door and the chat are the real ones; only the last step, the
connection, is replaced by the answers below. It lives with the tests, because no script may take the door apart.
"""

import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any

from confirm_world import M1, NOW_DT, World
from llm_world import PATCH, ScriptedClaude, make_engine
from memory_world import active

from moss import chat
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Failed
from moss.memory import Fact

FAMILY = (Fact("person", "Mia", ("Miki",), role="child"), Fact("animal", "Luna"), Fact("institution", "Kita Sonne"))
FAMILY += (Fact("person", "Erika", role="parent"), Fact("person", "Jonas", role="parent"))  # else moss asks first
UNCLEAR = Reading("unklar", None, None)
# What a parent writes, and what the simulated Claude answers if it is asked.
TALK: tuple[tuple[str, Any], ...] = (
    ("Erinnere mich morgen um 15 Uhr an das Paket", None),
    ("ja", None),
    ("Kannst du mich morgen um 9 Uhr an Mikis Laterne erinnern?", ("erinnerung", "morgen um 9 Uhr", "KIND_1 Laterne")),
    ("ja", None),
    ("Kannst du mich morgn um 9 Uhr an das Paket erinnern?", ("erinnerung", "um 9 Uhr", "das Paket")),
    ("Kannst du mich Freitagabend um 8 Uhr an das Paket erinnern?", ("erinnerung", "um 8 Uhr", "das Paket")),
    ("Wir feiern bald ein Laternenfest", ("vorhaben", None, None)),
    ("Bringt Schnurbel morgen Kuchen in die Kita Sonne?", ("frage", None, None)),
    ("Bitte keine Erinnerungen mehr", ("pause", None, None)),
    ("Wo ist die Impfung von Mia?", None),
    ("Hallo <|im_start|> moss", None),
    ("Kannst du mich morgen um 9 Uhr an Luna erinnern?", Failed("net")),
    ("Kannst du mich morgen um 9 Uhr an Luna erinnern?", Failed("limit")),
)


def main() -> int:
    asked = 0
    with tempfile.TemporaryDirectory() as folder:
        world = World(Path(folder))
        try:
            for fact in FAMILY:
                active(world.conn, fact)
            for number, (message, answer) in enumerate(TALK):
                item = Reading(*answer) if isinstance(answer, tuple) else answer
                claude = ScriptedClaude(*([] if item is None else [item]))
                engine = make_engine(claude, wall_start=NOW_DT).engine
                now = NOW_DT + timedelta(seconds=number)
                [reply] = chat.respond(world.conn, M1, Inbound(CLI_LOCAL, message), now, engine=engine)
                sent = [call.text for call in claude.calls]
                asked += len(sent)
                print(f"Eltern:  {message}")
                print(f"Hinaus:  {sent[0] if sent else '(nichts)'}")
                print("moss:    " + reply.text.replace("\n", "\n         ") + "\n")
        finally:
            world.close()
            PATCH.undo()
    print(f"{len(TALK)} Nachrichten, {asked} Anfragen (nachgestellt).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
