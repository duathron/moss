"""Exit status 0 only if the Signal bridge answers and has no account at all (`moss-wache.service`)."""

import sys
from functools import partial
from pathlib import Path

from moss.channels.signal import ANSWER_SECONDS, BridgeError, SignalChannel, SignalError, open_bridge

SOCKET = Path("/var/lib/moss/chat/.config/moss/signal/socket")


def is_without_account(socket: Path) -> bool:
    bridge = SignalChannel(partial(open_bridge, socket), print)
    try:
        return bridge._ask("listAccounts", {}, ANSWER_SECONDS).get("result") == []
    except BridgeError, SignalError:
        return False


if __name__ == "__main__":
    sys.exit(0 if is_without_account(SOCKET) else 1)
