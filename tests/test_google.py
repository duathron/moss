"""Part V11, task 2: the same calendars from Google. Rows 19 to 22 of the plan (row 23 is in `test_llm_scans.py`).

Google is a made-up connection in place of `google._https`: no test opens one to the outside. The browser of the login
is a thread that opens 127.0.0.1. Keys, addresses and names are invented.
"""

import base64
import hashlib
import io
import json
import logging
import os
import re
import socket
import ssl
import stat
import sys
import threading
import urllib.parse
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from test_calendar import MADE_UP, Family, on

from moss import calendar, google, store

CLIENT = {
    "installed": {"client_id": "1-x.apps.example", "client_secret": "client-geheim", "token_uri": "https://x.org"}
}
REFRESH, HOUR, CODE = "1//refresh-geheim", "ya29.stunde-geheim", "4/code-geheim"
ADDRESS = "familie.muster@example.org"  # the id of a calendar is often an e-mail address
KEYS = {"access_token": HOUR, "expires_in": 3599, "scope": google.SCOPE, "token_type": "Bearer"}
SECRETS = (REFRESH, HOUR, CODE, "client-geheim", ADDRESS, urllib.parse.quote(ADDRESS), MADE_UP)
EMPTY = "Guten Morgen. Den Kalender konnte ich seit So 21.02. nicht lesen, Termine können fehlen. "
EMPTY += "Schau bitte selbst hinein."
LOGIN_TEXT = " Google verlangt eine neue Anmeldung am moss-Gerät."

Asked = tuple[str, str, str, dict[str, list[str]], dict[str, str]]  # method, host, path, query or form, headers


class Reply:
    def __init__(self, status: int, body: object = None, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = headers or {}

    def getheader(self, name: str) -> str | None:
        return self.headers.get(name)

    def read(self, most: int) -> bytes:
        return self.body[:most]


class Google(Family):
    """`family` with Google in place of the file. `keys` and `api` may be replaced by a reply or an error."""

    keys: Any = Reply(200, KEYS)
    api: Any = None

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        super().__init__(tmp_path, monkeypatch, capsys)
        self.is_read_often = False
        self.asked: list[Asked] = []
        self.folder = tmp_path / "config"
        self.folder.mkdir(mode=0o700)
        self.put(google.CLIENT_FILE, CLIENT)
        self.put(google.KEY_FILE, {"refresh_token": REFRESH})
        monkeypatch.setattr(google, "FOLDER", str(self.folder))
        monkeypatch.setattr(google, "BROWSER_SECONDS", 0.2)
        monkeypatch.setattr(google, "_https", lambda host, context, timeout: Connection(self, host))

    def put(self, name: str, content: object, mode: int = 0o600) -> None:
        path = self.folder / name
        path.write_text(json.dumps(content))
        path.chmod(mode)

    def run(self, *args: str, say: str = "ja\n") -> tuple[int, str]:
        with self._patch.context() as m:
            m.setattr(sys, "argv", ["moss-calendar", "--db", str(self.w.path), *args])
            m.setattr(sys, "stdin", io.StringIO(say))
            code = calendar.main()
        seen = self._capsys.readouterr()
        return code, seen.out + seen.err

    def reply(self, host: str, path: str) -> Reply:
        found = self.keys if host == google.AUTH_HOST else self.api
        if isinstance(found, Exception):
            raise found
        if found is not None:
            return found
        if path.endswith("/calendarList"):
            listed = [{"id": one, "summary": f"Name {n}"} for n, one in enumerate(self.events)]
            return Reply(200, {"kind": "calendar#calendarList", "items": listed})
        source_id = urllib.parse.unquote(path.split("/")[4])
        return Reply(200, {"kind": "calendar#events", "accessRole": "reader", "items": self.events[source_id]})


class Connection:
    sock = None

    def __init__(self, world: Google, host: str) -> None:
        self._world, self._host = world, host

    def connect(self) -> None:
        pass

    def request(self, method: str, target: str, body: bytes | None, headers: dict[str, str]) -> None:
        path, _, query = target.partition("?")
        form = urllib.parse.parse_qs(query if body is None else body.decode())
        self._world.asked.append((method, self._host, path, form, headers))
        self._path = path

    def getresponse(self) -> Reply:
        return self._world.reply(self._host, self._path)

    def close(self) -> None:
        pass


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Google]:
    made = Google(tmp_path, monkeypatch, capsys)
    yield made
    made.w.close()


def have(world: Google) -> None:
    world.events = {ADDRESS: [on("Elterngespräch", "2027-02-24")]}
    assert world.run("--allow", "1", "--for", "both")[0] == 0
    assert world.run("--read") == (0, "Kalender 1: 1 Termine\n")


def problems(world: Google) -> list[str | None]:
    return [one.problem for one in store.calendars(world.conn)]


# ---- reading -----------------------------------------------------------------------------------------------------


def test_the_calendar_from_google_stands_in_the_briefing(world: Google) -> None:
    world.events = {ADDRESS: [on("Elterngespräch", "2027-02-22"), on(MADE_UP, "2027-02-22", organizer={})], "b": []}
    assert world.run("--show")[1].startswith("1 „Name 0“: wird nicht gelesen\n2 „Name 1“")
    assert world.run("--allow", "1", "--for", "both")[0] == 0
    world.asked.clear()
    assert world.run("--read") == (0, "Kalender 1: 1 Termine, Einladungen weggelassen: 1\n")
    assert world.briefing("2027-02-22 06:45")[M2].endswith("Termin: 15:30 „Elterngespräch“")
    keys, events = world.asked
    assert keys[:3] == ("POST", "oauth2.googleapis.com", "/token")
    client = {"client_id": ["1-x.apps.example"], "client_secret": ["client-geheim"]}
    assert keys[3] == client | {"grant_type": ["refresh_token"], "refresh_token": [REFRESH]}
    path = "/calendar/v3/calendars/familie.muster%40example.org/events"
    assert events[:3] == ("GET", "www.googleapis.com", path)
    assert events[4]["Authorization"] == f"Bearer {HOUR}"
    # exactly this is asked for: no description, no place, no name or address of a guest
    assert events[3].pop("fields") == [
        "kind,nextPageToken,accessRole,items(status,summary,start(date,dateTime),end(date,dateTime),visibility,"
        "eventType,guestsCanModify,organizer(self),attendees(self,responseStatus))"
    ]
    assert events[3] == {
        "singleEvents": ["true"],
        "timeMin": ["2026-08-22T00:00:00+02:00"],
        "timeMax": ["2027-04-19T00:00:00+02:00"],
        "maxAttendees": ["1"],
        "maxResults": ["2500"],
        "eventTypes": ["default"],
    }


def test_the_list_and_every_request_have_the_whole_form(world: Google) -> None:
    world.events = {ADDRESS: []}
    assert world.run("--show")[0] == 0
    keys, listed = world.asked
    assert keys[4] == {"Accept-Encoding": "identity", "Content-Type": "application/x-www-form-urlencoded"}
    assert listed == (
        "GET",
        "www.googleapis.com",
        "/calendar/v3/users/me/calendarList",
        {
            "minAccessRole": ["reader"],
            "maxResults": ["250"],
            "fields": ["kind,nextPageToken,items(id,summary,summaryOverride)"],
        },
        {"Accept-Encoding": "identity", "Authorization": f"Bearer {HOUR}"},
    )


def test_17_the_limit_is_for_all_pages_together(world: Google, monkeypatch: pytest.MonkeyPatch) -> None:
    have(world)
    pages = [page("A", nextPageToken="zwei"), page("B")]
    size = sum(len(one.body) for one in pages)
    for limit, code in ((size - 1, 4), (size, 0)):
        replies = [Reply(200, KEYS), *pages]
        monkeypatch.setattr(world, "reply", lambda host, path, replies=replies: replies.pop(0))
        monkeypatch.setattr(google, "MAX_ANSWER", limit)
        assert world.run("--read")[0] == code
        assert world.titles() == (["Elterngespräch"] if code else ["A", "B"])


def page(titles: str, **more: Any) -> Reply:
    items = [on(title, "2027-02-24") for title in titles]
    return Reply(200, {"kind": "calendar#events", "accessRole": "reader", "items": items} | more)


def test_17_all_pages_or_nothing(world: Google, monkeypatch: pytest.MonkeyPatch) -> None:
    have(world)
    replies: list[Reply] = []
    monkeypatch.setattr(
        world, "reply", lambda host, path: Reply(200, KEYS) if host == google.AUTH_HOST else replies.pop(0)
    )
    replies[:] = [page("A", nextPageToken="zwei"), Reply(500)]
    assert world.run("--read")[0] == 4 and world.titles() == ["Elterngespräch"]
    replies[:] = [page("A", nextPageToken="zwei")] * google.MAX_PAGES
    assert world.run("--read")[0] == 4 and (world.titles(), replies) == (["Elterngespräch"], [])
    replies[:] = [page("A", nextPageToken="zwei"), page("B")]  # null control
    assert world.run("--read")[0] == 0 and world.titles() == ["A", "B"]
    assert world.asked[-1][3]["pageToken"] == ["zwei"] and "pageToken" not in world.asked[-2][3]


BIG = page("A").body


@pytest.mark.parametrize(
    "reply",
    [
        Reply(200, b"<html>"),
        Reply(200, b"[" * 100_000),
        Reply(200, []),
        page("A", kind="calendar#calendarList"),
        page("A", accessRole="freeBusyReader"),
        page("A", nextPageToken=5),
        Reply(302, BIG, {"Location": "https://example.org"}),
        Reply(200, BIG, {"Content-Encoding": "gzip"}),
        Reply(200, BIG.ljust(google.MAX_ANSWER + 1)),
    ],
)
def test_17_an_answer_that_is_no_calendar_leaves_what_was_there(world: Google, reply: Reply) -> None:
    have(world)
    world.api = reply
    before = len(world.asked)
    assert world.run("--read")[0] == 4
    assert (world.titles(), problems(world)) == (["Elterngespräch"], ["unreadable"])
    assert len(world.asked) == before + 2  # a redirect is not followed
    for good in (
        Reply(200, BIG.ljust(google.MAX_ANSWER)),
        Reply(200, {"kind": "calendar#events", "accessRole": "owner"}),
    ):
        world.api = good  # null control; an empty calendar may come without its list
        assert world.run("--read")[0] == 0
    assert world.titles() == []


def test_a_call_that_drips_ends(world: Google, monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole call has one limit, and the socket is shut down at it."""
    ours, theirs = socket.socketpair()
    monkeypatch.setattr(google, "SECONDS", 0.2)
    monkeypatch.setattr(Connection, "sock", ours)
    monkeypatch.setattr(Reply, "read", lambda self, most: ours.recv(1) or self.body)
    with ours, theirs, pytest.raises(google.CalendarError, match="nicht erreichbar"):
        google.access()


# ---- what the parents are told ------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401])
def test_19_a_refused_login_is_told_the_next_morning(world: Google, status: int) -> None:
    have(world)
    assert world.briefing("2027-02-22 06:45") == {M1: "", M2: ""}  # null control
    world.conn.execute("DELETE FROM app_meta WHERE key LIKE '%daily%'")
    world.keys = Reply(status, {"error": "invalid_grant"})
    code, out = world.run("--read")
    assert (code, problems(world)) == (4, ["login"]) and "neu anmelden mit --login" in out
    assert world.titles() == ["Elterngespräch"]
    text = EMPTY + LOGIN_TEXT
    assert world.briefing("2027-02-22 06:45") == {M1: text, M2: text}
    assert world.briefing("2027-02-23 06:45")[M1] == text  # every morning
    with_date = world.briefing("2027-02-24 06:45")[M1]
    assert with_date.startswith("Guten Morgen. Heute, Mi 24.02.:\nTermin: 15:30 „Elterngespräch“\nDen Kalender ")
    world.keys = OSError()  # without a network nobody knows that the login is good again
    assert world.run("--read")[0] == 4 and problems(world) == ["login"]
    world.keys, world.api = Reply(200, KEYS), Reply(404)  # but now it is
    assert world.run("--read")[0] == 4 and problems(world) == ["unreadable"]
    world.api = None
    assert world.run("--read")[0] == 0 and problems(world) == [None]


def test_19_no_login_at_all_and_a_key_google_no_longer_takes(world: Google) -> None:
    have(world)
    world.api = Reply(401)
    assert world.run("--read")[0] == 4 and problems(world) == ["login"]
    world.api = None
    assert world.run("--read")[0] == 0
    (world.folder / google.KEY_FILE).rename(world.folder / "away")
    code, out = world.run("--read")
    assert (code, problems(world)) == (4, ["login"]) and "nicht bei Google angemeldet" in out


@pytest.mark.parametrize(("hours", "is_told"), [(1, False), (24, False), (25, True)])
def test_20_a_day_without_a_network(world: Google, hours: int, is_told: bool) -> None:
    have(world)
    world.keys = OSError()
    assert world.run("--read")[0] == 4 and problems(world) == ["unreadable"]
    # Sunday 17:00 was the last good run; the morning is `hours` after a run that is moved there
    morning = "2027-02-22 07:00"
    [read_at] = world.conn.execute("SELECT read_at FROM calendar").fetchone()
    moved = read_at + int(timedelta(hours=14 - hours).total_seconds())
    world.conn.execute("UPDATE calendar SET read_at = ?", (moved,))
    assert world.briefing(morning) == dict.fromkeys((M1, M2), EMPTY if is_told else "")
    assert world.titles() == ["Elterngespräch"]


def test_20_a_service_that_no_longer_runs_is_told_too(world: Google) -> None:
    have(world)
    assert problems(world) == [None]
    assert world.briefing("2027-02-23 06:45")[M1] == EMPTY


def test_the_week_says_it_too_and_does_not_say_that_nothing_is_on(world: Google) -> None:
    world.events = {ADDRESS: []}
    assert world.run("--allow", "1", "--for", "both")[0] == 0
    text = world.briefing("2027-02-21 18:00")[M1]
    said = "Den Kalender konnte ich noch nicht lesen, Termine können fehlen. Schau bitte selbst hinein."
    assert text.startswith(f"Eure Woche, Mo 22.02. bis So 28.02.\n\n{said}\n\n") and "steht nichts an" not in text


def test_only_who_may_see_the_calendar_is_told(world: Google) -> None:
    world.events = {ADDRESS: []}
    assert world.run("--allow", "1", "--for", str(M1))[0] == 0
    world.keys = Reply(400)
    assert world.run("--read")[0] == 4
    told = world.briefing("2027-02-22 06:45")
    assert "Kalender" in told[M1] and told[M2] == ""


# ---- the login ---------------------------------------------------------------------------------------------------


def visit(address: str, query: str) -> str:
    """What the browser shows."""
    host, port = address.removeprefix("http://").split(":")
    with socket.create_connection((host, int(port)), timeout=5) as sock:
        sock.sendall(f"GET /?{query} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
        with sock.makefile("rb") as file:
            return file.read().decode()


def browser(answer: Callable[[str, str], list[str]], pages: list[str]) -> tuple[Callable[[str], None], list[str]]:
    """In place of the owner: gets the printed address and opens what `answer` makes of the way back and the state."""
    told: list[str] = []

    def tell(address: str) -> None:
        told.append(address)
        query = dict(urllib.parse.parse_qsl(address.partition("?")[2]))
        back = query["redirect_uri"]

        def go() -> None:
            with socket.create_connection(
                ("127.0.0.1", int(back.rsplit(":", 1)[1]))
            ):  # opened in advance, says nothing
                pages.extend(visit(back, one) for one in answer(back, query["state"]))

        threading.Thread(target=go, daemon=True).start()

    return tell, told


GRANTED = KEYS | {"refresh_token": "1//neu-geheim"}


def stored(world: Google) -> object:
    return json.loads((world.folder / google.KEY_FILE).read_text())["refresh_token"]


def test_21_the_login_stores_only_the_long_key(world: Google) -> None:
    world.keys = Reply(200, GRANTED | {"refresh_token_expires_in": 604799})
    (world.folder / f"{google.KEY_FILE}.new").write_text("left by a crash")
    pages: list[str] = []
    tell, told = browser(lambda back, state: ["state=falsch&code=x", "code=x", f"state={state}&code={CODE}"], pages)
    assert google.login(0, tell) == 7
    path = world.folder / google.KEY_FILE
    assert json.loads(path.read_text()) == {"refresh_token": "1//neu-geheim"}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert sorted(p.name for p in world.folder.iterdir()) == [google.CLIENT_FILE, google.KEY_FILE]
    query = dict(urllib.parse.parse_qsl(told[0].partition("?")[2]))
    assert told[0].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    back, state = query["redirect_uri"], query["state"]
    assert re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", back) and len(state) >= 43
    assert query == {
        "client_id": "1-x.apps.example",
        "redirect_uri": back,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/calendar.readonly",
        "code_challenge": query["code_challenge"],
        "code_challenge_method": "S256",
        "state": state,
        "access_type": "offline",
        "prompt": "consent select_account",
    }
    [(method, host, target, form, _)] = world.asked  # what had the wrong state was never sent to Google
    assert (method, host, target) == ("POST", google.AUTH_HOST, "/token")
    assert form == {
        "client_id": ["1-x.apps.example"],
        "client_secret": ["client-geheim"],
        "grant_type": ["authorization_code"],
        "code": [CODE],
        "code_verifier": form["code_verifier"],
        "redirect_uri": [back],
    }

    digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
    assert base64.urlsafe_b64encode(digest).decode() == query["code_challenge"] + "="
    assert not any(secret in told[0] for secret in (*SECRETS, form["code_verifier"][0]))


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_a_save_that_fails_leaves_the_old_key_and_no_copy(
    world: Google, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    def full(*args: object) -> None:
        raise OSError

    monkeypatch.setattr(google.os, step, full)
    with pytest.raises(google.CalendarError, match="nicht speichern"):
        google._save("1//neu-geheim")
    assert stored(world) == REFRESH
    assert sorted(p.name for p in world.folder.iterdir()) == [google.CLIENT_FILE, google.KEY_FILE]


@pytest.mark.parametrize(
    "granted",
    [
        GRANTED | {"scope": f"{google.SCOPE} https://www.googleapis.com/auth/calendar"},
        GRANTED | {"scope": "https://www.googleapis.com/auth/calendar"},
        GRANTED | {"scope": ""},
        {key: value for key, value in GRANTED.items() if key != "scope"},
        KEYS,  # no long-lived key
    ],
)
def test_21_more_or_less_than_reading_stores_nothing(world: Google, granted: dict[str, Any]) -> None:
    world.keys = Reply(200, granted)
    tell, _ = browser(lambda back, state: [f"state={state}&code={CODE}"], [])
    with pytest.raises(google.CalendarError, match="nichts gespeichert"):
        google.login(0, tell)
    assert stored(world) == REFRESH


@pytest.mark.parametrize("is_right", [False, True])
def test_21_a_wrong_state_stores_nothing(world: Google, monkeypatch: pytest.MonkeyPatch, is_right: bool) -> None:
    monkeypatch.setattr(google, "LOGIN_SECONDS", 1.0)
    world.keys = Reply(200, GRANTED)
    tell, _ = browser(lambda back, state: [f"state={state if is_right else state[:-1]}&code={CODE}"], [])
    if is_right:  # null control
        google.login(0, tell)
        assert stored(world) == "1//neu-geheim"
        return
    with pytest.raises(google.CalendarError, match="keine Antwort"):
        google.login(0, tell)
    assert stored(world) == REFRESH and world.asked == []


def test_21_a_no_in_the_browser_ends_the_login(world: Google) -> None:
    tell, _ = browser(lambda back, state: [f"state={state}&error=access_denied"], [])
    with pytest.raises(google.CalendarError, match="abgelehnt"):
        google.login(0, tell)
    assert stored(world) == REFRESH and world.asked == []


def test_the_login_through_the_command_with_a_fixed_port(world: Google, monkeypatch: pytest.MonkeyPatch) -> None:
    """The port is chosen beforehand, so that a browser on another computer reaches it through a tunnel."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        assert world.run("--login", "--port", str(port)) == (
            4,
            "moss-calendar: Dieser Port ist belegt. Bitte einen anderen nehmen.\n",
        )
    world.keys = Reply(200, GRANTED | {"refresh_token_expires_in": 604799})
    monkeypatch.setattr(google, "_wait_for_code", lambda server, state: CODE)
    code, out = world.run("--login", "--port", str(port))
    assert code == 0 and f"redirect_uri=http%3A%2F%2F127.0.0.1%3A{port}&" in out
    assert out.endswith(
        "Angemeldet, nur zum Lesen.\nGoogle beendet diese Anmeldung nach 7 Tagen. Siehe docs/calendar.md.\n"
        "Prüfe mit --show: Stehen dort deine eigenen Kalender, war es das falsche Konto. Dann bei Google den Zugriff "
        "entfernen (myaccount.google.com/connections), ~/.config/moss/google-token.json löschen und neu anmelden.\n"
    )
    assert stored(world) == "1//neu-geheim" and not any(one in out for one in (*SECRETS, "neu-geheim"))


@pytest.mark.parametrize("name", [google.CLIENT_FILE, google.KEY_FILE, "."])
def test_a_key_others_could_read_is_not_used(world: Google, name: str) -> None:
    have(world)
    path = world.folder / name
    good = 0o700 if name == "." else 0o600
    world.asked.clear()
    path.chmod(good | 0o040)
    code, out = world.run("--read")
    assert code == 4 and f"chmod {good:o}" in out and world.asked == []
    path.chmod(good)  # null control
    assert world.run("--read")[0] == 0


def test_a_link_in_place_of_the_key_is_not_followed(world: Google) -> None:
    path = world.folder / google.KEY_FILE
    path.rename(world.folder / "other")
    path.symlink_to(world.folder / "other")
    with pytest.raises(google.CalendarError, match="lässt sich nicht lesen"):
        google.access()
    assert world.asked == []


# ---- nothing private in what is said -----------------------------------------------------------------------------

TOLD = " ".join(SECRETS)


@pytest.mark.parametrize(
    ("keys", "api", "said"),
    [
        (None, Reply(404, {"error": TOLD}), "Status 404"),
        (None, Reply(403, {"error": TOLD}), "Status 403"),
        (Reply(503, {"error": TOLD}), None, "Status 503"),
        (Reply(400, {"error": TOLD}), None, "neu anmelden"),
        (OSError(TOLD), None, "nicht erreichbar"),
        (None, ValueError(TOLD), "nicht erreichbar"),
        (None, ssl.SSLCertVerificationError(1, TOLD), "Stimmt die Uhr"),
        (None, Reply(200, {"kind": TOLD}), "unbrauchbar"),
        (Reply(200, KEYS | {"scope": TOLD}), None, "andere Rechte"),
    ],
)
def test_22_errors_hold_no_key_and_no_address(
    world: Google, caplog: pytest.LogCaptureFixture, keys: Any, api: Any, said: str
) -> None:
    caplog.set_level(logging.DEBUG)
    have(world)
    world.keys, world.api = keys or world.keys, api
    for command in ("--read", "--show"):
        code, out = world.run(command)
        assert code == 4 and said in out
        assert not any(secret in out + caplog.text for secret in SECRETS)


def test_no_variable_of_the_environment_changes_the_connection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE", "HTTPS_PROXY"):
        monkeypatch.setenv(name, str(tmp_path / "x"))
    context = google._tls_context()
    conn = google._https(google.API_HOST, context, 1.0)
    assert (conn.host, conn.port, conn._create_connection) == ("www.googleapis.com", 443, google._dial)  # type: ignore[attr-defined]
    assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
    assert not context.keylog_filename and os.listdir(tmp_path) == []
