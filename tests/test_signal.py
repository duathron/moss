"""Part V12, task A1: the echo over Signal (plan rows 1 to 11, 12 as far as the echo goes), through the entry point."""

import logging
import os
import socket
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from netguard import NetworkBlocked
from signal_world import BUSY, JONAS, MIKA, NUMBER, OWN, STRANGER, Bridge, Done, attachment, data, item, text
from test_smoke import env, run_moss

from moss import __main__ as entry
from moss.auth import add_member, disable_member
from moss.channel import Outbound, Sender
from moss.channels import signal
from moss.channels.signal import BridgeError, SignalChannel, SignalError, open_bridge
from moss.store import open_store

SECRETS = (MIKA, JONAS, STRANGER, OWN, NUMBER, "Mika", "Laterne", "geheim")


@dataclass
class Echo:
    db: Path
    monkeypatch: pytest.MonkeyPatch
    capsys: pytest.CaptureFixture[str]
    caplog: pytest.LogCaptureFixture

    def run(self, bridge: Bridge) -> list[tuple[list[str], str]]:
        """Start `--channel signal --echo` and let it run to the end of the script. What was sent."""
        self.monkeypatch.setattr(entry, "open_bridge", lambda path: bridge.connect())
        self.monkeypatch.setattr(entry, "SignalChannel", partial(SignalChannel, sleep=bridge.sleep))
        with pytest.raises(Done):
            entry.main()
        assert all(asked == {"timeout": 60, "maxMessages": 1} for asked in bridge.asked)
        return bridge.sent

    def printed(self) -> str:
        """Everything moss wrote, checked for what must never be there."""
        out = self.capsys.readouterr()
        seen = out.out + out.err + "".join(r.getMessage() + repr(r.args) + str(r.exc_info) for r in self.caplog.records)
        assert not [secret for secret in SECRETS if secret in seen]
        return out.err

    def rows(self, sql: str) -> list[Any]:
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()


@pytest.fixture
def echo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> Echo:
    folder = tmp_path / "d"
    folder.mkdir(mode=0o700)
    conn = open_store(folder / "m.db")
    add_member(conn, "signal", MIKA, "parent")
    add_member(conn, "signal", JONAS, "parent")
    conn.close()
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--echo", "--db", str(folder / "m.db")])
    caplog.set_level(logging.DEBUG)
    return Echo(folder / "m.db", monkeypatch, capsys, caplog)


def test_1_and_12_each_parent_gets_the_own_text_once_and_only_there(echo: Echo) -> None:
    sent = echo.run(Bridge(text("Hallo Mika Muster"), text("Grüße 🎈\nzweite Zeile", JONAS)))
    assert sent == [([MIKA], "Hallo Mika Muster"), ([JONAS], "Grüße 🎈\nzweite Zeile")]
    assert echo.rows("SELECT event, member_id FROM audit") == [("accepted", 1), ("accepted", 2)]
    assert echo.rows("SELECT count(*) FROM reminder") == [(0,)]
    echo.printed()


def test_2_a_stranger_with_the_name_of_a_parent_gets_nothing(echo: Echo) -> None:
    photo = item(STRANGER, dataMessage=data(None, attachments=[attachment("image/jpeg", 9)]))
    unreadable = item(STRANGER, exception="ProtocolInvalidMessageException")
    nobody = item(None, dataMessage=data("Laterne"))
    assert echo.run(Bridge(text("Laterne", STRANGER), photo, unreadable, nobody)) == []
    assert echo.rows("SELECT event, sum(n) FROM audit_drop") == [("dropped_unlisted", 3)]
    assert echo.rows("SELECT count(*) FROM audit") == [(0,)]
    echo.printed()


def test_2_a_disabled_parent_is_a_stranger(echo: Echo) -> None:
    conn = open_store(echo.db)
    disable_member(conn, 1)
    conn.close()
    assert echo.run(Bridge(text("Laterne"))) == []


@pytest.mark.parametrize(
    "content",
    [
        {"dataMessage": data("Laterne", groupInfo={"groupId": "Z3J1cHBl", "groupName": "Familie", "type": "DELIVER"})},
        {"dataMessage": data(None, groupInfo={"groupId": "Z"}, attachments=[attachment("image/jpeg", 9)])},
        {"editMessage": {"targetSentTimestamp": 1, "dataMessage": data("Laterne", groupInfo={"groupId": "Z"})}},
    ],
)
def test_3_a_group_gets_nothing_not_even_a_sentence(echo: Echo, content: dict[str, Any]) -> None:
    assert echo.run(Bridge(item(**content))) == []
    assert echo.rows("SELECT count(*) FROM audit") == [(0,)]


def test_3_nothing_can_be_sent_to_a_group_a_number_or_another_channel() -> None:
    bridge = Bridge()
    channel = SignalChannel(bridge.connect, print)
    for to in (Sender("signal", "Z3J1cHBl"), Sender("signal", NUMBER), Sender("cli", MIKA)):
        with pytest.raises(BridgeError) as info:
            channel.send(Outbound(to, "x"))
        assert str(info.value) == signal.NOT_ONE_PERSON
    assert bridge.sent == []


LONG = "ä" * 3000
CUT = "ä" * 1000


@pytest.mark.parametrize(
    ("content", "answer"),
    [
        # row 4: the text beside a file is not read
        ({"dataMessage": data("Laterne", attachments=[attachment("image/jpeg", 9)])}, signal.ONLY_TEXT),
        ({"dataMessage": data(None, attachments=[attachment("audio/aac", 9)])}, signal.ONLY_TEXT),
        ({"dataMessage": data(None, sticker={"packId": "a", "stickerId": 1})}, signal.ONLY_TEXT),
        ({"dataMessage": data(None, contacts=[{"name": {"display": "Mika"}}])}, signal.ONLY_TEXT),
        ({"dataMessage": data("Laterne", viewOnce=True)}, signal.ONLY_TEXT),
        ({"dataMessage": data(None, pollCreate={"question": "Laterne?", "options": ["a", "b"]})}, signal.ONLY_TEXT),
        # row 5: the rest of a long message is no file
        ({"dataMessage": data(LONG, attachments=[attachment("text/x-signal-plain", 6000)])}, LONG),
        # row 6
        ({"dataMessage": data("x" * 4096)}, "x" * 4096),
        ({"dataMessage": data("x" * 4097)}, signal.TOO_LONG),
        ({"dataMessage": data(CUT, attachments=[attachment("text/x-signal-plain", 6000)])}, signal.TOO_LONG),
        # row 7
        ({"editMessage": {"targetSentTimestamp": 1, "dataMessage": data("Laterne")}}, signal.EDITED),
        ({"exception": "ProtocolInvalidMessageException"}, signal.UNREADABLE),
        ({"exception": "ProtocolDuplicateMessageException"}, None),
        ({"dataMessage": data("❤️", reaction={"emoji": "❤️", "targetSentTimestamp": 1, "isRemove": False})}, None),
        ({"receiptMessage": {"when": 1, "isRead": True, "timestamps": [1]}}, None),
        ({"typingMessage": {"action": "STARTED", "timestamp": 1}}, None),
        ({"callMessage": {"offerMessage": {"id": 1}}}, None),
        ({"syncMessage": {"sentMessage": data("Laterne")}}, None),
    ],
)
def test_4_to_7_what_a_message_gets_back(echo: Echo, content: dict[str, Any], answer: str | None) -> None:
    assert echo.run(Bridge(item(**content))) == ([] if answer is None else [([MIKA], answer)])
    echo.printed()


def test_8_a_lost_connection_does_not_end_moss(echo: Echo) -> None:
    bridge = Bridge(text("eins"), None, None, None, text("zwei"), None, text("drei"))
    assert [message for _, message in echo.run(bridge)] == ["eins", "zwei", "drei"]
    assert bridge.slept[:4] == [1, 2, 4, 1]
    said = echo.printed().splitlines()
    assert said[1:5] == [f"moss: {line}" for line in (signal.NO_BRIDGE, signal.BACK) * 2]


def test_8_the_pause_grows_to_a_minute_and_no_error_of_the_connection_gets_out() -> None:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 8:
            raise Done

    def broken() -> socket.socket:
        ours, theirs = socket.socketpair()
        theirs.close()  # writing into it is a BrokenPipeError, which would end moss
        return ours

    channel = SignalChannel(broken, lambda line: None, sleep=sleep)
    with pytest.raises(Done):
        next(channel.receive())
    assert slept == [1, 2, 4, 8, 16, 32, 60, 60]
    with pytest.raises(BridgeError):
        channel.send(Outbound(Sender("signal", MIKA), "x"))


def test_8_moss_waits_for_a_message_without_a_limit_and_for_all_else_with_one(echo: Echo) -> None:
    """A request for a message that moss gives up goes on in the bridge and takes the next message with it."""
    bridge = Bridge(text("eins"))
    echo.run(bridge)
    assert bridge.limits == {("version", 30), ("receive", None), ("send", 120)}


def test_8_an_answer_that_is_not_sent_does_not_end_moss(echo: Echo) -> None:
    bridge = Bridge(text("Laterne"), text("Laterne"))
    bridge.refuse = {"code": -5, "message": f"Rate limit failure for {MIKA}", "data": None}
    assert echo.run(bridge) == []
    assert echo.rows("SELECT event FROM audit") == [("accepted",), ("handler_failed",)] * 2
    echo.printed()


def test_9_nothing_is_fetched_while_moss_thinks(echo: Echo) -> None:
    bridge = Bridge(text("eins"), text("zwei"), text("drei"))
    asked: list[int] = []

    def think(member: object, msg: object) -> list[Outbound]:
        time.sleep(0.2)
        asked.append(len(bridge.asked))
        return []

    echo.monkeypatch.setattr(entry, "echo_back", think)
    echo.run(bridge)
    assert asked == [1, 2, 3]


@pytest.mark.parametrize(
    "broken",
    [
        b"{geheim\n",
        b"\xff\xfe\n",
        b"[]\n",
        b'"geheim"\n',
        b"[" * 100_000 + b"\n",
        text("geheim" * 200_000),
        [{"envelope": "geheim"}, 7, None, {}],
        [item(dataMessage={"message": 7}), item(dataMessage=data("geheim", attachments=["geheim"]))],
    ],
    ids=["no-json", "no-utf8", "list", "string", "deep", "huge", "items", "fields"],
)
def test_10_a_broken_or_huge_line_is_dropped_and_moss_goes_on(echo: Echo, broken: Any) -> None:
    assert echo.run(Bridge(broken, text("Hallo"))) == [([MIKA], "Hallo")]
    echo.printed()


def test_10_oversized_messages_of_a_stranger_do_not_slow_the_parents(echo: Echo) -> None:
    bridge = Bridge(*[text("geheim" * 200_000, STRANGER)] * 10, text("Hallo"))
    assert echo.run(bridge) == [([MIKA], "Hallo")]
    assert bridge.slept[:10] == [1] * 10


def test_a_new_safety_number_is_said_without_a_name(echo: Echo) -> None:
    assert echo.run(Bridge(item(exception="UntrustedIdentityException"))) == []
    assert f"moss: {signal.NEW_KEY}\n" in echo.printed()


def test_more_than_one_kept_message_are_all_answered(echo: Echo) -> None:
    assert len(echo.run(Bridge([text("eins"), text("zwei"), text("drei", JONAS)]))) == 3


def test_a_second_moss_ends_after_90_seconds_and_a_short_wait_does_not() -> None:
    def receive(*script: Any) -> tuple[str, list[str], float]:
        now = [0.0]
        said: list[str] = []

        def sleep(seconds: float) -> None:
            now[0] += seconds

        channel = SignalChannel(Bridge(*script).connect, said.append, sleep=sleep, clock=lambda: now[0])
        try:
            return next(channel.receive()).text, said, now[0]
        except SignalError as exc:
            return str(exc), said, now[0]

    assert receive(*[BUSY] * 40) == (signal.TWICE, [signal.WAITING], 95)
    assert receive(*[BUSY] * 13, text("da")) == ("da", [signal.WAITING, signal.BACK], 65)


def test_a_bridge_without_an_account_is_said(echo: Echo) -> None:
    echo.run(Bridge({"code": -32602, "message": "Method requires valid account parameter", "data": None}, text("x")))
    said = echo.printed()
    assert f"moss: {signal.ACCOUNT_MISSING}\n" in said
    assert "abgemeldet" in said and "Starte sie neu" not in said  # after a lost login a restart does not help


def test_a_busy_bridge_names_the_network_too() -> None:
    assert "Netz" in signal.TWICE


@pytest.mark.parametrize(
    ("version", "said"),
    [
        ("0.14.10", signal.TOO_OLD),
        ("0.13.99", signal.TOO_OLD),
        ("unknown", signal.TOO_OLD),
        ("0.14.11", None),
        ("0.15.0", signal.NEWER),
    ],
)
def test_11_the_version_of_the_bridge(version: str, said: str | None) -> None:
    lines: list[str] = []
    channel = SignalChannel(Bridge(version=version).connect, lines.append)
    if said == signal.TOO_OLD:
        with pytest.raises(SignalError) as info:
            channel.start()
        lines.append(str(info.value))
    else:
        channel.start()
    assert lines == ([] if said is None else [said])


# ---- the socket file -------------------------------------------------------------------------------------------------


@pytest.fixture
def home() -> Iterator[Path]:
    """A home with a short path: a socket file has no room for the long one of pytest."""
    with tempfile.TemporaryDirectory(prefix="moss-", dir=os.sep + "tmp") as name:
        (Path(name) / ".config" / "moss" / "signal").mkdir(parents=True, mode=0o700)
        yield Path(name)


def listen(path: Path) -> socket.socket:
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    path.chmod(0o600)
    server.listen()
    return server


def refused(path: Path) -> str:
    with pytest.raises((SignalError, BridgeError)) as info:
        open_bridge(path)
    assert str(path) not in str(info.value)
    return str(info.value)


def test_11_folder_and_socket_must_be_closed_to_others(home: Path) -> None:
    folder = home / ".config" / "moss" / "signal"
    path = folder / "socket"
    assert refused(folder / "none" / "socket") == signal.NO_FOLDER
    assert refused(path) == signal.NO_BRIDGE
    with listen(path):
        with pytest.raises(NetworkBlocked):  # every check is passed, only the guard of the tests stops it
            open_bridge(path)
        for mode in (0o750, 0o705, 0o701, 0o770):
            folder.chmod(mode)
            assert refused(path) == signal.FOLDER_OPEN
        folder.chmod(0o700)
        for mode in (0o755, 0o620, 0o602):
            path.chmod(mode)
            assert refused(path) == signal.SOCKET_OPEN
        path.chmod(0o600)
        (home / "link").symlink_to(folder)
        assert refused(home / "link" / "socket") == signal.FOLDER_OPEN
    (folder / "file").touch(mode=0o600)
    assert refused(folder / "file") == signal.SOCKET_OPEN


@pytest.mark.parametrize(("name", "said"), [("signal", signal.FOLDER_OPEN), ("socket", signal.SOCKET_OPEN)])
def test_11_folder_and_socket_of_somebody_else(
    home: Path, monkeypatch: pytest.MonkeyPatch, name: str, said: str
) -> None:
    real = Path.lstat

    def lstat(path: Path) -> os.stat_result:
        found = list(real(path))
        if path.name == name:
            found[stat.ST_UID] += 1
        return os.stat_result(found)

    path = home / ".config" / "moss" / "signal" / "socket"
    with listen(path):
        monkeypatch.setattr(Path, "lstat", lstat)
        assert refused(path) == said


def test_11_the_path_of_the_socket_fits_on_both_systems(home: Path) -> None:
    start = f"{home}/.config/moss/signal/ä"
    longest = Path(start + "x" * (103 - len(start.encode())))
    with listen(longest), pytest.raises(NetworkBlocked):  # the system takes it, and all checks are passed
        open_bridge(longest)
    assert refused(Path(f"{longest}x")) == signal.PATH_TOO_LONG


def test_the_real_start_over_a_real_socket_file(home: Path, echo: Echo) -> None:
    """moss in its own process with nothing of the channel replaced. Opening the folder to others ends it."""
    folder = home / ".config" / "moss" / "signal"
    bridge = Bridge(text("Hallo Mika Muster"), text("Laterne", STRANGER))
    bridge.at_the_end = lambda: folder.chmod(0o755)
    with listen(folder / "socket") as server:

        def accept() -> None:
            while len(bridge.asked) < 3:
                bridge.serve(server.accept()[0])

        threading.Thread(target=accept, daemon=True).start()
        done = run_moss(["--channel", "signal", "--echo", "--db", str(echo.db)], HOME=str(home))
    assert bridge.sent == [([MIKA], "Hallo Mika Muster")]
    said = ("Das Echo läuft. Strg-C beendet es.", signal.NO_BRIDGE, signal.FOLDER_OPEN)
    assert (done.returncode, done.stdout) == (3, b"")
    assert done.stderr.decode() == "".join(f"moss: {line}\n" for line in said)


# ---- the start -------------------------------------------------------------------------------------------------------


def test_without_echo_signal_is_not_built_yet(echo: Echo) -> None:
    done = run_moss(["--channel", "signal", "--db", str(echo.db)])
    assert (done.returncode, done.stdout, done.stderr.decode()) == (2, b"", f"{entry.ONLY_ECHO}\n")


@pytest.mark.parametrize("args", [["--channel", "cli"], ["--channel", "signal", "--llm", "claude"]])
def test_echo_goes_only_with_signal_and_without_claude(args: list[str]) -> None:
    done = run_moss([*args, "--echo", "--db", "x.db"])
    assert done.returncode == 2 and b"--echo goes with --channel signal and without --llm" in done.stderr


def test_the_echo_needs_a_folder_and_a_store(echo: Echo) -> None:
    start = ["--channel", "signal", "--echo", "--db"]
    # the empty home of the tests lies in TMPDIR, which can be too long itself
    path = Path(env()["HOME"]) / signal.SOCKET.removeprefix("~/")
    why = signal.PATH_TOO_LONG if len(os.fsencode(path)) > 103 else signal.NO_FOLDER
    done = run_moss([*start, str(echo.db)])
    assert (done.returncode, done.stderr.decode()) == (3, f"moss: {why}\n")
    done = run_moss([*start, str(echo.db.parent / "none.db")])
    assert (done.returncode, done.stderr) == (3, b"moss: database missing\n")


def test_ctrl_c_ends_the_echo_without_a_traceback(echo: Echo) -> None:
    def stop(*args: object, **more: object) -> int:
        raise KeyboardInterrupt

    echo.monkeypatch.setattr(entry, "open_bridge", lambda path: Bridge().connect())
    echo.monkeypatch.setattr(entry, "run", stop)
    assert entry.main() == 0
