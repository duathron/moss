"""A stand-in for the program `signal-cli` in the place of the service on the Pi. Everything in it is invented.

What it knows lies in `$XDG_DATA_HOME/signal-cli`, as with the real one: `data/<number>` for each try to take the
account over, with the two fields of the real file that `look.py` reads, `identities.json` {who: [state, digits]},
`inbox.jsonl` for `receive`: whoever reads it first uses it up, the daemon or the program, and then `later.jsonl` takes
its place. A file `no-net` there means that the network is gone; a daemon started then has no account for good.
"""

import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

from signal_world import OWN, Bridge, text

HOME = Path(os.environ.get("XDG_DATA_HOME", "/nonexistent")) / "signal-cli"
GOOD_KEY = "K" * 64


def accounts() -> list[str]:
    return sorted(path.name for path in (HOME / "data").glob("[0-9]*") if json.loads(path.read_text())["registered"])


def has_net() -> bool:
    return not (HOME / "no-net").exists()


def take_inbox() -> list[str]:
    path = HOME / "inbox.jsonl"
    lines = path.read_text().splitlines() if path.exists() else []
    if lines:
        path.write_text("")
        if (later := HOME / "later.jsonl").exists():  # what comes after that
            later.rename(path)
    return lines


class Daemon(Bridge):
    def __init__(self) -> None:
        super().__init__()
        self.accounts = accounts() if has_net() else []

    def _listaccounts(self, params: dict[str, Any]) -> bytes:
        return self._line(result=[{"number": None, "aci": OWN} for _ in self.accounts])

    def _receive(self, params: dict[str, Any]) -> bytes:
        end = time.monotonic() + params["timeout"]
        while not (lines := take_inbox()) and time.monotonic() < end:
            time.sleep(0.2)
        found = [json.loads(line)["envelope"] for line in lines]
        return self._line(result=[text(one["dataMessage"]["message"], one["sourceUuid"]) for one in found])


def daemon(path: str) -> None:
    HOME.mkdir(exist_ok=True)
    bridge = Daemon()
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind(path)  # fails if a file is there, like the real one
        listening.listen()
        while True:
            connection, _ = listening.accept()
            threading.Thread(target=bridge.serve, args=(connection,), daemon=True).start()


def json_rpc() -> None:
    params = json.loads(sys.stdin.readline())["params"]
    (HOME / "data").mkdir(parents=True, exist_ok=True)
    is_good = params["recoveryKey"] == GOOD_KEY
    entry = HOME / "data" / str(100000 + len(list((HOME / "data").iterdir())))
    entry.write_text(json.dumps({"registered": is_good, "username": None}))
    answer = (
        {"result": {}} if is_good else {"error": {"code": -1, "message": "Account key or recovery key is incorrect"}}
    )
    print(json.dumps({"jsonrpc": "2.0", "id": 1, **answer}))


def identities() -> dict[str, list[str]]:
    return json.loads((HOME / "identities.json").read_text())


def main(args: list[str]) -> int:
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    if "daemon" in args:
        daemon(args[args.index("--socket") + 1])
    elif "jsonRpc" in args:
        json_rpc()
    elif "receive" in args:
        sys.stdout.writelines(f"{line}\n" for line in take_inbox())
    elif "listIdentities" in args:
        for who, (state, digits) in identities().items():
            print(f"{who}: {state} Added: 2026-12-24 Fingerprint: 05 Safety Number: {digits}")
    elif "updateAccount" in args:
        name = args[args.index("--username") + 1]
        if name == "taken":
            print("Failed to set username: not available", file=sys.stderr)
            return 1
        name = name if "." in name else f"{name}.42"
        for entry in accounts():
            (HOME / "data" / entry).write_text(json.dumps({"registered": True, "username": name}))
        print(f"Your new username: {name} (https://signal.example/x)")
    elif "trust" in args:
        known, who = identities(), args[-1]
        if args[args.index("--verified-safety-number") + 1] != known[who][1]:
            print("Failed to set the trust for this number", file=sys.stderr)
            return 1
        known[who][0] = "TRUSTED_VERIFIED"
        (HOME / "identities.json").write_text(json.dumps(known))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
