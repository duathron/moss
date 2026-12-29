"""W10: the encrypted backups in the Google Drive, and what the parents are told when backups fail. Familie Muster.

Google is a made-up connection in place of `google._https`. It keeps what it is sent and works out size and checksum
from that, so what moss sends wrong shows up there. The files are really encrypted, with a key made for these tests.
"""

import hashlib
import io
import json
import logging
import os
import re
import sys
import urllib.parse
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from test_backup import Keys, keys, needs_gpg
from test_calendar import Family, never
from test_google import CLIENT, CODE, HOUR, REFRESH, Reply, browser
from test_smoke import enrolled

from moss import __main__ as entry
from moss import backup, copies, drive, google, memory, notify, thinking
from moss import calendar as calendar_module
from moss.lookahead import Thinking
from moss.scheduler import TZ

__all__ = ["keys"]  # the fixture

KEYS = {"access_token": HOUR, "expires_in": 3599, "scope": google.DRIVE_SCOPE, "token_type": "Bearer"}
NOW = datetime(2027, 2, 22, 3, 0, tzinfo=UTC)
SESSION = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=sitzung-geheim"
LEAK = "wort-von-google"
SECRETS = (REFRESH, HOUR, CODE, "client-geheim", "sitzung-geheim", LEAK)


def name_of(days: float) -> str:
    """A backup made so many days ago."""
    return f"moss-{(NOW - timedelta(days=days)).strftime(backup.STAMP)}.db.gpg"


class Drive:
    """The Drive of the account. `lies` changes how a file is described, `replies` stand in for single answers."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.outbox, self.state, self.home = (tmp_path / name for name in ("out", "state", "home"))
        for folder in (self.outbox, self.state, self.home):
            folder.mkdir(mode=0o700)
        self.put(google.CLIENT_FILE, CLIENT)
        self.put(google.DRIVE_KEY_FILE, {"refresh_token": REFRESH})
        self.files: dict[str, dict[str, Any]] = {}
        self.asked: list[tuple[str, str]] = []  # method and path
        self.keys: Any = Reply(200, KEYS)
        self.lies: dict[str, object] = {}
        self.replies: dict[str, Reply] = {}  # by method
        self.location: str | None = SESSION
        self.unseen = 0  # so many lists do not show the newest files yet
        self._patch, self._capsys = monkeypatch, capsys
        monkeypatch.setattr(google, "FOLDER", str(self.home))
        monkeypatch.setattr(google, "BROWSER_SECONDS", 0.2)
        monkeypatch.setattr(google, "_https", lambda host, context, timeout: Connection(self, host))
        monkeypatch.setattr(drive, "datetime", type("Clock", (), {"now": staticmethod(lambda zone: NOW)}))

    def put(self, name: str, content: object) -> None:
        (self.home / name).write_text(json.dumps(content))
        (self.home / name).chmod(0o600)

    def add(self, name: str, data: bytes, folder: str = "f1") -> str:
        number = f"id{len(self.files) + 1}"
        self.files[number] = {"id": number, "name": name, "data": data, "parents": [folder]}
        return number

    def names(self) -> list[str]:
        return sorted(one["name"] for one in self.files.values() if "data" in one)

    def run(self, *args: str) -> tuple[int, str]:
        words = args or ("--upload", "--from", str(self.outbox), "--state", str(self.state))
        with self._patch.context() as m:
            m.setattr(sys, "argv", ["moss-drive", *words])
            code = drive.main()
        seen = self._capsys.readouterr()
        return code, seen.out + seen.err

    def answer(self, method: str, target: str, body: bytes | None, headers: dict[str, str]) -> Reply:
        path, _, query = target.partition("?")
        self.asked.append((method, path))
        assert headers["Authorization"] == f"Bearer {HOUR}"
        if method in self.replies:
            return self.replies[method]
        if method == "GET":
            wish = dict(urllib.parse.parse_qsl(query))
            assert "trashed = false" in wish["q"] and wish["spaces"] == "drive"
            found = [one for one in self.files.values() if fits(one, wish["q"])]
            if self.unseen and [one for one in found if one.get("is_sent")]:
                self.unseen -= 1
                found = [one for one in found if not one.get("is_sent")]
            return Reply(200, {"files": [self._shown(one) for one in found]})
        if method == "DELETE":
            del self.files[path.rsplit("/", 1)[1]]
            return Reply(204)
        if method == "PUT":
            assert f"https://www.googleapis.com{target}" == SESSION and body is not None
            number = self.add(self.waiting["name"], body, self.waiting["parents"][0])
            self.files[number]["is_sent"] = True
            return Reply(200, {"id": number})
        about = json.loads(body or b"")
        if path == "/upload/drive/v3/files":
            self.waiting = about
            return Reply(200, b"", {} if self.location is None else {"Location": self.location})
        number = f"f{len(self.files) + 1}"
        self.files[number] = {"id": number, **about}
        return Reply(200, {"id": number})

    def _shown(self, one: dict[str, Any]) -> dict[str, object]:
        if "data" not in one:
            return {"id": one["id"], "name": one["name"]}
        data = one["data"]
        about = {"size": str(len(data)), "sha256Checksum": hashlib.sha256(data).hexdigest()} | self.lies
        there = {"id": one["id"], "name": one["name"], "parents": one["parents"]}
        return there | {key: value for key, value in about.items() if value}


def fits(one: dict[str, Any], wish: str) -> bool:
    if parent := re.search(r"'(\w+)' in parents", wish):
        return parent[1] in one.get("parents", []) or bool(one.get("is_stray"))
    return f"name = '{one['name']}'" in wish and f"mimeType = '{one.get('mimeType')}'" in wish


class Connection:
    sock = None

    def __init__(self, world: Drive, host: str) -> None:
        self._world, self._host = world, host

    def connect(self) -> None:
        pass

    def request(self, method: str, target: str, body: bytes | None, headers: dict[str, str]) -> None:
        if self._host == google.AUTH_HOST:
            self._reply = self._world.keys
        else:
            assert self._host == google.API_HOST
            self._reply = self._world.answer(method, target, body, headers)

    def getresponse(self) -> Reply:
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply

    def close(self) -> None:
        pass


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Drive:
    return Drive(tmp_path, monkeypatch, capsys)


@pytest.fixture(scope="session")
def sealed(keys: Keys) -> bytes:
    return backup.seal(b"Familie Muster" * 100, keys.public)


def fill(world: Drive, sealed: bytes, *days: float) -> None:
    for one in days:
        (world.outbox / name_of(one)).write_bytes(sealed)


# ---- the upload --------------------------------------------------------------------------------------------------


@needs_gpg
def test_only_encrypted_backups_leave_the_device(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1, 2)
    for name, data in (
        ("notizen.txt", sealed),
        (f"{name_of(3)}.part", sealed),
        (name_of(4), b"SQLite format 3\0" * 99),
    ):
        (world.outbox / name).write_bytes(data)
    (world.outbox / name_of(5)).symlink_to(world.outbox / "notizen.txt")
    code, out = world.run()
    assert (code, world.names()) == (4, [name_of(2), name_of(1)]) and "Nicht verschlüsselt" in out
    assert not (world.state / "gut").exists()  # something is wrong, and it must not look well
    (world.outbox / name_of(4)).rename(world.outbox / "weg")
    assert world.run() == (0, "Im Drive angekommen: 2 Sicherungen, davon neu: 0. Alte dort gelöscht: 0.\n")
    assert (world.state / "gut").exists()
    [folder] = [one for one in world.files.values() if "data" not in one]
    assert folder["name"] == "moss-Sicherungen"  # one folder, also after the second run


@needs_gpg
def test_encrypted_is_what_our_gpg_writes_and_nothing_else(sealed: bytes, keys: Keys, tmp_path: Path) -> None:
    assert backup.is_sealed(sealed)
    public = tmp_path / "public.gpg"
    packed = backup._gpg(["--store"], os.urandom(900))[1]  # a file of gpg that everybody can read
    armored = keys.public.read_bytes()
    public.write_bytes(packed)
    assert len(packed) > 100
    for other in (packed, armored, b"", sealed[:3], b"SQLite format 3\0" * 9, b"\x84" * 200, sealed[100:]):
        assert not backup.is_sealed(other)


@needs_gpg
@pytest.mark.parametrize("lie", [{"sha256Checksum": "0" * 64}, {"size": "7"}, {"sha256Checksum": None}, {"size": None}])
def test_a_file_that_google_describes_otherwise_is_not_there(world: Drive, sealed: bytes, lie: dict[str, Any]) -> None:
    fill(world, sealed, 1, 2)
    world.add(name_of(40), sealed)
    world.lies = lie
    code, out = world.run()
    assert code == 4 and "andere Größe oder Prüfsumme" in out and not (world.state / "gut").exists()
    assert [method for method, _ in world.asked].count("PUT") == 1  # no pile of them
    assert not [method for method, _ in world.asked if method == "DELETE"]
    world.lies = {}  # null control: the same files, told as they are
    assert world.run()[0] == 0 and (world.state / "gut").exists()


@needs_gpg
def test_retention_keeps_the_last_three_and_every_other_file(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1)
    folder = "f1"
    world.files[folder] = {"id": folder, "name": drive.FOLDER, "mimeType": drive.FOLDER_KIND}
    for days in (20, 30, 40, 50):
        world.add(name_of(days), sealed)
    world.add("Urlaub.pdf", b"x")
    world.add(f"{name_of(60)}.txt", b"x")
    world.add(name_of(1), b"broken off")
    world.add(name_of(70), sealed, "elsewhere")
    assert world.run() == (0, "Im Drive angekommen: 1 Sicherungen, davon neu: 1. Alte dort gelöscht: 3.\n")
    kept = [name_of(1), name_of(20), name_of(30), name_of(70), "Urlaub.pdf", f"{name_of(60)}.txt"]
    assert world.names() == sorted(kept)


@needs_gpg
def test_only_files_in_our_folder_are_ever_deleted(world: Drive, sealed: bytes) -> None:
    """Even if Google lists others, because it reads the question or the scope in another way."""
    fill(world, sealed, 1, 2, 3)
    assert world.run()[0] == 0
    for days in (40, 1):
        world.files[world.add(name_of(days), b"of somebody else", "elsewhere")]["is_stray"] = True
    world.add(name_of(50), sealed)
    assert world.run()[1].endswith("Alte dort gelöscht: 1.\n")
    assert world.names() == sorted([name_of(1), name_of(1), name_of(2), name_of(3), name_of(40)])


@needs_gpg
def test_when_only_the_clearing_fails_the_backups_have_arrived(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1, 2, 3)
    world.replies = {"PUT": Reply(500)}
    assert world.run()[0] == 4 and not (world.state / "gut").exists()  # null control: here they have not
    world.replies = {}
    assert world.run()[0] == 0
    (world.state / "gut").rename(world.state / "weg")
    world.add(name_of(40), sealed)
    world.replies = {"DELETE": Reply(500)}
    assert world.run()[0] == 4 and (world.state / "gut").exists() and name_of(40) in world.names()


@needs_gpg
@pytest.mark.parametrize(("unseen", "is_there"), [(0, True), (3, True), (4, False)])
def test_a_list_that_is_late_does_not_stop_the_others(world: Drive, sealed: bytes, unseen: int, is_there: bool) -> None:
    fill(world, sealed, 1, 2, 3)
    assert world.files == {}
    world.unseen = unseen
    code, out = world.run()
    assert len(world.names()) == 3  # each was sent, and only once
    assert (code == 0) == (world.state / "gut").exists() == is_there and ("noch nicht alles" in out) != is_there
    assert world.run() == (0, "Im Drive angekommen: 3 Sicherungen, davon neu: 0. Alte dort gelöscht: 0.\n")


@needs_gpg
def test_what_is_outdated_here_does_not_go_up(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1, 2, 3, 40)
    assert world.run() == (0, "Im Drive angekommen: 3 Sicherungen, davon neu: 3. Alte dort gelöscht: 0.\n")


@needs_gpg
def test_with_a_file_from_the_future_nothing_is_deleted(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1, 2, 3)
    world.files["f1"] = {"id": "f1", "name": drive.FOLDER, "mimeType": drive.FOLDER_KIND}
    world.add(name_of(40), sealed)
    world.add(name_of(-3), sealed)
    assert world.run()[0] == 0 and name_of(40) in world.names()


@needs_gpg
@pytest.mark.parametrize(
    "location",
    [
        "https://sammler.example/upload/drive/v3/files?upload_id=1",
        "https://www.googleapis.com@sammler.example/upload/drive/v3/files?upload_id=1",
        "https://www.googleapis.com.sammler.example/upload/drive/v3/files?upload_id=1",
        "http://www.googleapis.com/upload/drive/v3/files?upload_id=1",
        "https://www.googleapis.com/calendar/v3/x?upload_id=1",
        "https://www.googleapis.com/upload/drive/v3/files?a\r\nX: y",
        None,
    ],
)
def test_the_bytes_go_only_to_the_host_of_google(world: Drive, sealed: bytes, location: str | None) -> None:
    fill(world, sealed, 1)
    world.location = location
    code, out = world.run()
    assert code == 4 and "nicht geschickt" in out and not world.names()
    assert "PUT" not in [method for method, _ in world.asked]


@needs_gpg
@pytest.mark.parametrize("method", ["GET", "POST", "PUT"])
def test_a_redirect_is_an_error_and_says_nothing_of_google(
    world: Drive, sealed: bytes, caplog: pytest.LogCaptureFixture, method: str
) -> None:
    caplog.set_level(logging.DEBUG)
    fill(world, sealed, 1)
    for status in (302, 403, 500):
        world.replies = {method: Reply(status, {"error": LEAK}, {"Location": f"https://sammler.example/{LEAK}"})}
        code, out = world.run()
        assert code == 4 and f"Status {status}" in out
        assert not any(secret in out + caplog.text for secret in SECRETS)
    assert not world.names() and not (world.state / "gut").exists()


def test_an_answer_that_is_no_list_is_refused(world: Drive) -> None:
    (world.outbox / name_of(1)).touch()
    part = [{"files": [], "nextPageToken": "x"}, {"files": [], "incompleteSearch": True}]
    for body in ({"files": 5}, {"files": [{"id": f"../{LEAK}", "name": "x"}]}, *part, []):
        world.replies = {"GET": Reply(200, body)}
        code, out = world.run()
        assert code == 4 and "unbrauchbar" in out and LEAK not in out
    assert {method for method, _ in world.asked} == {"GET"}


# ---- the login ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "is_right"),
    [
        (google.DRIVE_SCOPE, True),
        (f"{google.DRIVE_SCOPE} {google.SCOPE}", False),
        ("https://www.googleapis.com/auth/drive", False),
        (google.SCOPE, False),
        ("", False),
    ],
)
def test_more_or_less_than_the_own_files_stores_nothing(world: Drive, scope: str, is_right: bool) -> None:
    world.put(google.KEY_FILE, {"refresh_token": "calendar"})
    world.keys = Reply(200, KEYS | {"scope": scope, "refresh_token": "1//neu-geheim"})
    tell, told = browser(lambda back, state: [f"state={state}&code={CODE}"], [])
    if is_right:
        google.login(0, tell, google.DRIVE)
    else:
        with pytest.raises(google.GoogleError, match="eigenen Dateien von moss. Es wurde nichts gespeichert"):
            google.login(0, tell, google.DRIVE)
    asked = dict(urllib.parse.parse_qsl(told[0].partition("?")[2]))
    assert asked["scope"] == "https://www.googleapis.com/auth/drive.file"
    stored = json.loads((world.home / google.DRIVE_KEY_FILE).read_text())["refresh_token"]
    assert stored == ("1//neu-geheim" if is_right else REFRESH)
    assert json.loads((world.home / google.KEY_FILE).read_text()) == {"refresh_token": "calendar"}


def test_the_login_through_the_command(world: Drive, monkeypatch: pytest.MonkeyPatch) -> None:
    world.keys = Reply(200, KEYS | {"refresh_token": "1//neu-geheim"})
    monkeypatch.setattr(google, "_wait_for_code", lambda server, state: CODE)
    code, out = world.run("--login")
    assert code == 0 and out.endswith("Angemeldet, nur für Dateien, die moss selbst anlegt.\n")
    assert not any(one in out for one in (*SECRETS, "neu-geheim"))


@needs_gpg
def test_a_login_that_ended_is_noted_until_it_works_again(world: Drive, sealed: bytes) -> None:
    fill(world, sealed, 1)
    note = world.state / "anmelden"
    world.keys = Reply(400, {"error": LEAK})
    assert world.run()[0] == 4 and note.exists()
    world.keys = OSError()  # without a network nobody knows that it is good again
    assert world.run()[0] == 4 and note.exists()
    world.keys = Reply(200, KEYS)
    assert world.run()[0] == 0 and not note.exists()
    world.replies = {"GET": Reply(401)}
    assert world.run()[0] == 4 and note.exists()


# ---- what the parents are told -----------------------------------------------------------------------------------

HOURS = 3600
LOOK = " Schau am Pi nach: sudo mossd status"
NO_BACKUP = f"Seit Fr 19.02. klappt die Sicherung nicht.{LOOK}"
NO_UPLOAD = f"Seit Fr 19.02. kommt keine Sicherung im Google Drive an.{LOOK}"
NO_LOGIN = "Seit Fr 19.02. kommt keine Sicherung im Google Drive an. Google will eine neue Anmeldung, "
NO_LOGIN += "am Pi: sudo mossd drive login"
NO_MAC = "Der Mac hat seit Di 09.02. keine Sicherung geholt. Mach ihn zu Hause im WLAN mal an."


class Told(Family):
    """Two parents, and the folder with the times. `ago` sets how old a file is at the briefing of `day`, in hours."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(tmp_path, monkeypatch, capsys)
        self.lib = tmp_path / "lib"
        self.day = 22  # of February, a Monday
        self.runs = 48 * HOURS  # seconds that moss has been running
        self.watch = copies.Watch(self.lib, lambda: 0)
        self.watch._clock = lambda: self.runs

    def ago(self, name: str, hours: float) -> None:
        path = self.lib / name
        if path.name in ("chat", "upload"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        at = self.now_at() - hours * HOURS
        os.utime(path, (at, at))

    def now_at(self) -> int:
        return int((datetime(2027, 2, 1, 6, 45, tzinfo=TZ) + timedelta(days=self.day - 1)).timestamp())

    def morning(self) -> list[str]:
        """What the briefing of this day says to each parent. Then it is the next day."""
        sent = {"local": "", "other": ""}

        def send(msg: Any) -> None:
            sent[msg.recipient.id] += msg.text

        thinks = Thinking(thinking.outlook, never, thinking.choose, never, is_on=False)
        round_ = notify.Round(self.conn, "cli", None, send, lambda member: None, thinks, self.watch.wrong)
        round_.run(self.now_at())
        self.day += 1
        return [sent["local"], sent["other"]]

    def all_is_well(self) -> None:
        for name, hours in (("moss-stand/chat", 999), ("moss-stand/backup/gut", 3), ("moss-abholen/angekommen", 9)):
            self.ago(name, hours)
        self.ago("moss-stand/upload/gut", 2)


@pytest.fixture
def told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Told]:
    made = Told(tmp_path, monkeypatch, capsys)
    made.all_is_well()
    yield made
    made.w.close()


@pytest.mark.parametrize(
    ("files", "line"),
    [
        ({"moss-stand/backup/gut": 99}, NO_BACKUP),
        ({"moss-stand/upload/gut": 99}, NO_UPLOAD),
        ({"moss-stand/upload/gut": 99, "moss-stand/upload/anmelden": 99}, NO_LOGIN),
        ({"moss-abholen/angekommen": 14 * 24}, NO_MAC),
        # without a backup there is nothing new to bring or to fetch: one line, not three
        (dict.fromkeys(("moss-stand/backup/gut", "moss-stand/upload/gut", "moss-abholen/angekommen"), 99), NO_BACKUP),
    ],
)
def test_a_trouble_is_told_to_both_not_every_day_and_at_once_if_it_comes_back(
    told: Told, files: dict[str, float], line: str
) -> None:
    assert told.morning() == ["", ""]  # null control: all is well
    for more, said in ((0, f"Guten Morgen. {line}"), (24, "")):  # the next day it is still so
        told.all_is_well()
        for name, hours in files.items():
            told.ago(name, hours + more)
        assert told.morning() == [said] * 2
    told.all_is_well()
    for path in told.lib.rglob("anmelden"):
        path.unlink()
    assert told.morning() == ["", ""]
    for name, hours in files.items():
        told.ago(name, hours)
    [mine, other] = told.morning()
    assert mine == other != ""


@pytest.mark.parametrize(
    ("name", "limit", "word"),
    [
        ("moss-stand/backup/gut", 48, "klappt"),
        ("moss-stand/upload/gut", 48, "Google"),
        ("moss-abholen/angekommen", 7 * 24, "Mac"),
    ],
)
def test_the_limits(told: Told, name: str, limit: int, word: str) -> None:
    told.ago(name, limit)
    assert told.morning() == ["", ""]
    told.all_is_well()
    told.ago(name, limit + 1)
    assert word in told.morning()[0]


def test_a_trouble_that_lasts_is_told_again_every_week(told: Told) -> None:
    told.ago("moss-stand/backup/gut", 75)
    line = f"Guten Morgen. {NO_BACKUP}"
    assert [told.morning() for _ in range(7)] == [[line] * 2] + [["", ""]] * 6
    told.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))  # no briefing on the day it is due
    assert told.morning() == [line, ""]
    told.conn.execute("UPDATE member SET active = 1 WHERE id = ?", (M2,))
    assert told.morning() == ["", line]
    assert [told.morning() for _ in range(6)] == [["", ""]] * 5 + [[line, ""]]


def test_a_briefing_that_was_given_up_told_nobody(told: Told) -> None:
    told.ago("moss-stand/backup/gut", 75)
    memory.set_marker(told.conn, "sending", f"2027-02-22-{M1}-{notify._KINDS.index('daily')}-0-2")  # tried twice
    line = f"Guten Morgen. {NO_BACKUP}"
    assert told.morning() == ["", line]
    assert told.morning() == [line, ""]


def test_each_parent_is_told_for_themselves(told: Told) -> None:
    told.day += 1
    told.ago("moss-stand/backup/gut", 99)
    told.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert told.morning() == [f"Guten Morgen. {NO_BACKUP}", ""]
    told.conn.execute("UPDATE member SET active = 1 WHERE id = ?", (M2,))
    assert told.morning() == ["", f"Guten Morgen. {NO_BACKUP}"]


def test_a_missing_or_broken_file_is_told_but_not_on_a_new_device(told: Told) -> None:
    missing = f"Guten Morgen. Mir fehlt eine Sicherung.{LOOK}"
    (told.lib / "moss-stand/backup/gut").rename(told.lib / "weg")
    told.ago("moss-stand/chat", 30)  # moss is new here
    assert told.morning() == ["", ""]
    assert told.morning() == [missing] * 2  # now 54 hours
    told.all_is_well()
    assert told.morning() == ["", ""]
    told.ago("moss-stand/backup/gut", -999)  # from the future: nobody knows when it was
    assert told.morning() == [missing] * 2
    told.all_is_well()
    assert told.morning() == ["", ""]
    (told.lib / "moss-stand").rename(told.lib / "auch weg")
    assert told.morning() == [missing] * 2


def test_a_time_that_cannot_be_read_is_not_a_new_device(told: Told) -> None:
    told.ago("moss-stand/chat", 30)
    (told.lib / "moss-stand/backup").rename(told.lib / "weg")
    (told.lib / "moss-stand/backup").touch()  # a file where the folder should be
    assert told.morning() == [f"Guten Morgen. Mir fehlt eine Sicherung.{LOOK}"] * 2


def test_an_upload_that_never_worked_and_one_that_was_never_set_up(told: Told) -> None:
    folder = told.lib / "moss-stand/upload"
    (folder / "gut").rename(told.lib / "weg")
    told.ago("moss-stand/upload", 30)
    assert told.morning() == ["", ""]
    assert told.morning() == [f"Guten Morgen. Bisher kam keine Sicherung im Google Drive an.{LOOK}"] * 2
    folder.rename(told.lib / "nie")
    told.ago("moss-stand/backup/gut", 1)
    told.conn.execute("DELETE FROM app_meta WHERE key LIKE 'stale-%'")
    assert told.morning() == ["", ""]


@pytest.mark.parametrize(
    ("hours", "backup_at", "upload_at", "said"),
    [
        (7, 55, 55, ""),  # on again in the night, and nothing has caught up yet
        (9, 8.9, 5, ""),  # on again in the evening: the backup ran at once, the upload had its second chance
        (9, 57, 57, "klappt die Sicherung nicht"),  # null control: they had their chance and did not work
        (9, 8.9, 57, "kommt keine Sicherung im Google Drive an"),
    ],
)
def test_after_two_days_without_power_the_services_come_first(
    told: Told, hours: float, backup_at: float, upload_at: float, said: str
) -> None:
    told.runs = int(hours * HOURS)
    told.ago("moss-stand/backup/gut", backup_at)
    told.ago("moss-stand/upload/gut", upload_at)
    told.ago("moss-abholen/angekommen", 57)
    assert [said in text and bool(text) == bool(said) for text in told.morning()] == [True, True]


@pytest.mark.parametrize("is_given", [True, False])
def test_the_running_moss_says_it_only_with_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], is_given: bool
) -> None:
    """Without it, as on the Mac, nobody looks for a backup."""
    more = ["--copies", str(tmp_path / "nothing there")] if is_given else []
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", enrolled(tmp_path), *more])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO()))
    monkeypatch.setattr(copies, "SETTLED", 0)
    monkeypatch.setattr(entry, "wall_clock", lambda: datetime(2027, 2, 22, 6, 45, tzinfo=TZ))
    monkeypatch.setattr(entry, "run", lambda channel, *, tick, **_: tick() or 0)
    assert entry.main() == 0
    assert ("Mir fehlt eine Sicherung." in capsys.readouterr().out) == is_given


def test_the_calendar_never_asks_for_the_drive() -> None:
    assert google.access.__defaults__ == (google.CALENDAR,) and google.CALENDAR.key_file != google.DRIVE.key_file
    assert not hasattr(calendar_module, "drive")
