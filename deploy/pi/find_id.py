"""Who has sent the code word to moss? Prints the identifiers. The word comes from stdin (docs/signal.md, step 4)."""

import json
import re
import subprocess
import sys

SIGNAL_CLI = "/opt/moss/signal-cli"
NOBODY = "Niemand hat dieses Wort geschickt."


def senders(lines: list[str], word: str) -> list[str]:
    found = set()
    for line in lines:
        envelope = json.loads(line).get("envelope") or {}
        text = (envelope.get("dataMessage") or {}).get("message") or ""
        who = str(envelope.get("sourceUuid"))
        if text.strip() == word and re.fullmatch("[0-9a-f-]{36}", who):
            found.add(who)
    return sorted(found)


def main() -> int:
    word = sys.stdin.readline().strip()
    if not word:
        return 1
    ignore = [f"--ignore-{what}" for what in ("attachments", "stories", "avatars", "stickers")]
    command = [SIGNAL_CLI, "--scrub-log", "-o", "json", "receive", "--timeout", "20", *ignore]
    done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, check=False)
    if done.returncode != 0:
        return 1  # it has said why itself
    print("\n".join(senders(done.stdout.splitlines(), word)) or NOBODY)
    return 0


if __name__ == "__main__":
    sys.exit(main())
