"""Exit status 0 only if the Signal bridge answers and has no account at all (`moss-wache.service`).

With `mit`: only if it answers and has one (`moss-dienst monat`)."""

import sys
from functools import partial
from pathlib import Path

from moss.channels.signal import ANSWER_SECONDS, BridgeError, SignalChannel, SignalError, open_bridge

SOCKET = Path("/var/lib/moss/chat/.config/moss/signal/socket")


def accounts(socket: Path) -> object:
    bridge = SignalChannel(partial(open_bridge, socket), print)
    try:
        return bridge._ask("listAccounts", {}, ANSWER_SECONDS).get("result")
    except BridgeError, SignalError:
        return None


if __name__ == "__main__":
    found = accounts(SOCKET)
    is_good = isinstance(found, list) and bool(found) == (sys.argv[1:] == ["mit"])
    sys.exit(0 if is_good else 1)
