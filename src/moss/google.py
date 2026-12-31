"""The one way to Google (part V11, task 2; Drive since W10; entering since W12): the login, the key of the hour, two
calls that only read calendars, two for what moss enters in one of them, and `drive_call` for the Drive.

`calendar.py` and `drive.py` are the only callers, `drive_call` belongs to `drive.py`. The chat process never has access
to Google.

- Two hosts, both constants: `AUTH_HOST` gives keys, `API_HOST` gives calendars and the Drive. An address that Google
  names for an upload counts only if it is on `API_HOST` too.
- Three logins, each a `Grant` with its scope and a key file of its own: `CALENDAR` can only read, `ENTER` can write in
  the calendars that the moss account owns, `DRIVE` reaches only files that moss has made itself. If Google grants more
  or less, nothing is stored and nothing is read.
- With `ENTER` moss does two things: `enter` puts one new event in, `is_entered` looks whether an event with this id is
  there. Google would allow more with it; here is no call that changes or deletes an event.
- On the device lie only the long-lived keys of the moss account. The key of the hour stays in memory.
- Of an event Google is asked for exactly the fields in `EVENT_FIELDS`. Of the guests that is one entry at most, without
  a name or an address: only whether it is this calendar and what it answered.
- What Google says in an error is never read, only the status. Every error is a fixed sentence: no address, no key.

The connection is built like the one of `claude.py`: certificates from the store compiled into OpenSSL, no variable of
the environment, no redirect, limits for time and size (only the name lookup has no limit of its own). It is written
again here because `claude.py` belongs to the files a release was measured with, and because its scans count every use
of a socket in it.
"""

import base64
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import ssl
import stat
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from datetime import time as clock
from pathlib import Path
from typing import Any, Final, Literal, NamedTuple

from moss.leakcheck import _no_follow
from moss.parse import TZ

AUTH_HOST: Final = "oauth2.googleapis.com"
API_HOST: Final = "www.googleapis.com"
CONSENT: Final = "https://accounts.google.com/o/oauth2/v2/auth"  # only printed, for the browser of the owner
SCOPE: Final = "https://www.googleapis.com/auth/calendar.readonly"
ENTER_SCOPE: Final = "https://www.googleapis.com/auth/calendar.events.owned"
DRIVE_SCOPE: Final = "https://www.googleapis.com/auth/drive.file"  # only what was made with this very login
UPLOAD_PATH: Final = "/upload/drive/v3/files"
FOLDER: Final = "~/.config/moss"
CLIENT_FILE: Final = "google-client.json"  # as the Google console gives it for a desktop program
KEY_FILE: Final = "google-token.json"
ENTER_KEY_FILE: Final = "google-events-token.json"
DRIVE_KEY_FILE: Final = "google-drive-token.json"

SECONDS: Final = 20.0  # for one call
MAX_ANSWER: Final = 8 * 1024 * 1024  # all pages of one answer together
MAX_KEY_ANSWER: Final = 65536
MAX_PAGES: Final = 20
LOGIN_SECONDS: Final = 600.0
BROWSER_SECONDS: Final = 2.0  # browsers open connections in advance and send nothing on them
MAX_LINE: Final = 8192

READERS: Final = ("reader", "writerWithoutPrivateAccess", "writer", "owner")  # who sees more than "busy"
KINDS: Final = ("default",)  # birthdays of Google are private there and stay out; moss keeps its own
LIST_FIELDS: Final = "kind,nextPageToken,items(id,summary,summaryOverride,accessRole)"
EVENT_FIELDS: Final = (
    "kind,nextPageToken,accessRole,items(status,summary,start(date,dateTime),end(date,dateTime),visibility,eventType,"
    "guestsCanModify,organizer(self),attendees(self,responseStatus))"
)

NOT_REACHED: Final = "Google ist nicht erreichbar."
USELESS: Final = "Die Antwort von Google ist unbrauchbar."
REFUSED: Final = "Google nimmt die Anmeldung nicht an. Bitte neu anmelden mit --login."
_VISIBLE: Final = re.compile(r"[\x21-\x7e]{1,4096}")

Problem = Literal["login", "unreadable"]


class Grant(NamedTuple):
    """One login: what moss may do with it, where its long-lived key lies, and what to say if Google grants another."""

    scope: str
    key_file: str
    wrong: str
    option: str = "--login"  # what the operator types for it


CALENDAR: Final = Grant(
    SCOPE, KEY_FILE, "Google hat andere Rechte gegeben als nur Kalender lesen. Es wurde nichts gespeichert."
)
ENTER: Final = Grant(
    ENTER_SCOPE,
    ENTER_KEY_FILE,
    "Google hat andere Rechte gegeben als nur Termine in eigenen Kalendern. Es wurde nichts gespeichert.",
    "--login-write",
)
DRIVE: Final = Grant(
    DRIVE_SCOPE,
    DRIVE_KEY_FILE,
    "Google hat andere Rechte gegeben als nur für die eigenen Dateien von moss. Es wurde nichts gespeichert.",
)


class Answer(NamedTuple):
    status: int
    body: bytes  # only of a 200
    place: str | None  # where Google wants the bytes of an upload: a path on `API_HOST`, else None


class GoogleError(Exception):
    """str(exc) is always a fixed sentence, with a status code at most: never a name, an address, a key or a title.

    `problem` is what is noted for the parents. None: this error does not say whether the login still holds.
    """

    def __init__(self, text: str, problem: Problem | None = "unreadable") -> None:
        super().__init__(text)
        self.problem = problem


CalendarError = GoogleError  # what `calendar.py` calls it, also for its own errors


# ---- one call ----------------------------------------------------------------------------------------------------


def _tls_context() -> ssl.SSLContext:
    """`ssl.create_default_context()` would read `SSL_CERT_FILE` and `SSLKEYLOGFILE`. Here nothing does."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # verifies the certificate and the host name
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN | ssl.VERIFY_X509_STRICT
    paths = ssl.get_default_verify_paths()  # the `openssl_` fields are the compiled ones
    cafile = paths.openssl_cafile if os.path.isfile(paths.openssl_cafile) else None
    context.load_verify_locations(cafile, paths.openssl_capath)
    return context


def _dial(address: tuple[str, int], timeout: float, source_address: None = None) -> socket.socket:
    """Connect to the first address that answers, all of them within `timeout`; the rest is for the handshake."""
    end = time.monotonic() + timeout
    found = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    failure = OSError("no address")
    for left in range(len(found), 0, -1):
        rest = end - time.monotonic()
        if rest <= 0:
            raise TimeoutError
        try:
            sock = socket.create_connection(found[-left][4][:2], rest / (left + 1))
        except OSError as error:
            failure = error
            continue
        sock.settimeout(max(end - time.monotonic(), 0.001))
        return sock
    raise failure


def _https(host: str, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
    conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=context)
    conn._create_connection = _dial  # type: ignore[attr-defined]
    conn.auto_open = 0  # a lost connection is an error, never silently a second one
    return conn


class _Watchdog:
    """Ends a call at its deadline, however slowly the other side drips. It shuts down the kernel socket only: the
    `shutdown` of the TLS socket would drop the encryption under a send that still runs."""

    def __init__(self, sock: socket.socket, delay: float) -> None:
        self.fired = False
        self._sock = sock
        self._timer = threading.Timer(delay, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        self.fired = True
        with contextlib.suppress(OSError):
            socket.socket.shutdown(self._sock, socket.SHUT_RDWR)

    def stop(self) -> None:
        self._timer.cancel()
        self._timer.join()


def _on_api_host(location: str | None) -> str | None:
    """The path of an address for an upload, or None if it leads anywhere else. Only the path is ever used."""
    start = f"https://{API_HOST}"
    if location is None or not _VISIBLE.fullmatch(location) or not location.startswith(f"{start}{UPLOAD_PATH}?"):
        return None
    return location.removeprefix(start)


def _exchange(
    method: str, host: str, path: str, body: bytes | None, headers: dict[str, str], most: int, seconds: float
) -> Answer:
    end = time.monotonic() + seconds
    conn = _https(host, _tls_context(), seconds)
    try:
        conn.connect()
        watch = _Watchdog(conn.sock, max(end - time.monotonic(), 0.001))
        try:
            conn.request(method, path, body=body, headers={"Accept-Encoding": "identity"} | headers)
            response = conn.getresponse()
            if response.status != 200:  # also a redirect: nobody follows it
                return Answer(response.status, b"", None)
            if response.getheader("Content-Encoding") is not None:
                raise ValueError
            place = _on_api_host(response.getheader("Location"))
            raw = response.read(most + 1)
        finally:
            watch.stop()
        if watch.fired:
            raise TimeoutError
        return Answer(200, raw, place)
    finally:
        with contextlib.suppress(Exception):
            conn.close()


def _call(
    method: str, host: str, path: str, body: bytes | None, headers: dict[str, str], most: int, seconds: float = SECONDS
) -> Answer:
    """The body of a 200, or the other status. The text of an exception is never kept: it can hold an address."""
    try:
        answer = _exchange(method, host, path, body, headers, most, seconds)
    except ssl.SSLCertVerificationError:
        raise GoogleError("Das Zertifikat von Google ist nicht gültig. Stimmt die Uhr des Geräts?") from None
    except Exception:
        raise GoogleError(NOT_REACHED) from None
    if len(answer.body) > most:
        raise GoogleError("Die Antwort von Google ist zu groß.")
    return answer


def object_in(raw: bytes) -> dict[str, Any]:
    try:
        found = json.loads(raw)
    except ValueError, RecursionError:
        found = None
    if not isinstance(found, dict):
        raise GoogleError(USELESS)
    return found


# ---- the files ---------------------------------------------------------------------------------------------------


def _folder() -> Path:
    folder = Path(FOLDER).expanduser()
    try:
        info = os.lstat(folder)
    except OSError:
        raise GoogleError(f"Der Ordner {FOLDER} fehlt.", "login") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise GoogleError(f"Der Ordner {FOLDER} muss dir gehören und für andere zu sein (chmod 700).", "login")
    return folder


def _private(name: str, missing: str) -> dict[str, Any]:
    """A JSON file that only its owner can read. Otherwise it is not read at all."""
    path = _folder() / name
    try:
        with open(path, "rb", opener=_no_follow) as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise GoogleError(f"{name} muss dir gehören und für andere zu sein (chmod 600).", "login")
            raw = file.read(MAX_KEY_ANSWER)
    except FileNotFoundError:
        raise GoogleError(missing, "login") from None
    except OSError:
        raise GoogleError(f"{name} lässt sich nicht lesen.", "login") from None
    try:
        return object_in(raw)
    except GoogleError:
        raise GoogleError(f"{name} ist unbrauchbar.", "login") from None


def _client() -> dict[str, str]:
    """Who moss is for Google. The addresses in this file are not used."""
    found = _private(CLIENT_FILE, f"{CLIENT_FILE} fehlt in {FOLDER}.").get("installed")
    form = {name: found.get(name) for name in ("client_id", "client_secret")} if isinstance(found, dict) else {}
    if not form or not all(isinstance(value, str) and _VISIBLE.fullmatch(value) for value in form.values()):
        raise GoogleError(f"{CLIENT_FILE} ist nicht die Datei für eine Desktop-App.", "login")
    return {name: str(value) for name, value in form.items()}


def _save(name: str, refresh: str) -> None:
    """In one step: a crash leaves the old file or the new one."""
    folder = _folder()
    new = folder / f"{name}.new"
    try:
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as file:
            file.write(json.dumps({"refresh_token": refresh}).encode())
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, folder / name)
    except OSError:
        with contextlib.suppress(OSError):
            new.unlink(missing_ok=True)
        raise GoogleError("Der Schlüssel ließ sich nicht speichern.") from None


# ---- the keys ----------------------------------------------------------------------------------------------------


def _keys(grant: Grant, form: dict[str, str]) -> dict[str, Any]:
    """Ask for keys. What comes back is good for exactly this grant and for nothing else."""
    body = urllib.parse.urlencode(form).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        status, raw, _ = _call("POST", AUTH_HOST, "/token", body, headers, MAX_KEY_ANSWER)
        if status == 200:
            found = object_in(raw)
    except GoogleError as exc:
        raise GoogleError(str(exc), None) from None
    if status != 200:
        if status in (400, 401):  # revoked, expired, or a client that is gone
            raise GoogleError(REFUSED.replace("--login", grant.option), "login")
        raise GoogleError(f"Google antwortet bei der Anmeldung mit Status {status}.", None)
    scope, access = found.get("scope"), found.get("access_token")
    if not isinstance(scope, str) or set(scope.split()) != {grant.scope}:
        raise GoogleError(grant.wrong, "login")
    if not isinstance(access, str) or not _VISIBLE.fullmatch(access):
        raise GoogleError(USELESS, None)
    return found


def access(grant: Grant = CALENDAR) -> str:
    """The key of the hour."""
    client = _client()
    refresh = _private(grant.key_file, f"moss ist nicht bei Google angemeldet. Bitte {grant.option}.").get(
        "refresh_token"
    )
    if not isinstance(refresh, str) or not _VISIBLE.fullmatch(refresh):
        raise GoogleError(f"{grant.key_file} ist unbrauchbar.", "login")
    return str(_keys(grant, client | {"grant_type": "refresh_token", "refresh_token": refresh})["access_token"])


# ---- reading -----------------------------------------------------------------------------------------------------


def _pages(key: str, path: str, query: list[tuple[str, str]], kind: str) -> Iterator[dict[str, Any]]:
    """The pages, at most `MAX_PAGES`. If the last one names another, `calendar._items` refuses the whole answer."""
    left, more = MAX_ANSWER, query
    for _ in range(MAX_PAGES):
        target = f"/calendar/v3/{path}?{urllib.parse.urlencode(more)}"
        status, raw, _ = _call("GET", API_HOST, target, None, {"Authorization": f"Bearer {key}"}, left)
        if status != 200:
            raise GoogleError(*((REFUSED, "login") if status == 401 else (f"Google antwortet mit Status {status}.",)))
        left -= len(raw)
        page = object_in(raw)
        if page.get("kind") != kind:
            raise GoogleError(USELESS)
        yield {"items": []} | page  # an empty list may be left out
        mark = page.get("nextPageToken")
        if mark is None:
            return
        if not isinstance(mark, str) or not _VISIBLE.fullmatch(mark):
            raise GoogleError(USELESS)
        more = [*query, ("pageToken", mark)]


def calendars(key: str) -> Iterator[dict[str, Any]]:
    """Everything that is shared with the account, but what shows only "busy"."""
    query = [("minAccessRole", "reader"), ("maxResults", "250"), ("fields", LIST_FIELDS)]
    return _pages(key, "users/me/calendarList", query, "calendar#calendarList")


def _events_of(source_id: str) -> str:
    return f"calendars/{urllib.parse.quote(source_id, safe='')}/events"


def events(key: str, source_id: str, first: date, last: date) -> Iterator[dict[str, Any]]:
    """The events of these days, each date of a series for itself."""
    query = [
        ("singleEvents", "true"),
        ("timeMin", datetime.combine(first, clock(), TZ).isoformat()),
        ("timeMax", datetime.combine(last + timedelta(days=1), clock(), TZ).isoformat()),
        ("maxAttendees", "1"),  # with more guests Google names only the calendar itself
        ("maxResults", "2500"),
        *(("eventTypes", kind) for kind in KINDS),
        ("fields", EVENT_FIELDS),
    ]
    for page in _pages(key, _events_of(source_id), query, "calendar#events"):
        if page.get("accessRole") not in READERS:  # only "busy" is shared now: that is no empty calendar
            raise GoogleError("Der Kalender ist nicht mehr zum Lesen geteilt.")
        yield page


# ---- entering ----------------------------------------------------------------------------------------------------


def is_entered(key: str, source_id: str, event_id: str) -> bool:
    """Is there an event with this id? Also one that a parent has deleted since: it was entered."""
    target = f"/calendar/v3/{_events_of(source_id)}/{event_id}?fields=id"
    answer = _call("GET", API_HOST, target, None, {"Authorization": f"Bearer {key}"}, MAX_KEY_ANSWER)
    if answer.status in (404, 410):
        return answer.status == 410
    return _is_that_event(answer, event_id)


def enter(key: str, source_id: str, event: dict[str, Any]) -> None:
    """One new event. If the answer gets lost, only `is_entered` can say whether it is there."""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = json.dumps(event).encode()
    answer = _call("POST", API_HOST, f"/calendar/v3/{_events_of(source_id)}?fields=id", body, headers, MAX_KEY_ANSWER)
    if not _is_that_event(answer, event["id"]):
        raise GoogleError(USELESS)


def _is_that_event(answer: Answer, event_id: str) -> bool:
    if answer.status != 200:
        text = f"Google antwortet beim Eintragen mit Status {answer.status}."
        raise GoogleError(text, "login" if answer.status == 401 else "unreadable")
    return object_in(answer.body).get("id") == event_id


def drive_call(
    key: str, method: str, path: str, body: bytes | None = None, kind: str = "", seconds: float = SECONDS
) -> Answer:
    """One call of `drive.py`. Anything but a 200 is an answer too: that module knows what it means."""
    headers = {"Authorization": f"Bearer {key}"} | ({"Content-Type": kind} if kind else {})
    return _call(method, API_HOST, path, body, headers, MAX_ANSWER, seconds)


# ---- the login ---------------------------------------------------------------------------------------------------

_PAGE: Final = (
    "HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nConnection: close\r\n"
    "Content-Length: {length}\r\n\r\n"
)


def _request(sock: socket.socket) -> str:
    """The target of one GET, "" if it is anything else. Nothing of it is ever printed."""
    with sock.makefile("rb") as file:
        words = file.readline(MAX_LINE).decode("latin-1").split()
        for _ in range(100):  # read the rest, or the browser sees a broken connection instead of the page
            if file.readline(MAX_LINE) in (b"\r\n", b"\n", b""):
                break
    return words[1] if len(words) == 3 and words[0] == "GET" else ""


def _reply(sock: socket.socket, status: str, text: str) -> None:
    page = f'<!doctype html><html lang="de"><title>moss</title><p>{text}</p></html>'.encode()
    sock.sendall(_PAGE.format(status=status, length=len(page)).encode() + page)


def _wait_for_code(server: socket.socket, state: str) -> str:
    """The code Google sends through the browser. What does not carry `state` is not from this login and changes
    nothing: any page in the browser could open this address."""
    end = time.monotonic() + LOGIN_SECONDS
    while (rest := end - time.monotonic()) > 0:
        server.settimeout(rest)
        try:
            sock, _ = server.accept()
        except TimeoutError:
            break
        code = None
        with sock, contextlib.suppress(OSError):
            sock.settimeout(BROWSER_SECONDS)
            _, _, query = _request(sock).partition("?")
            found = dict(urllib.parse.parse_qsl(query))
            if not secrets.compare_digest(found.get("state", "").encode(), state.encode()):
                _reply(sock, "400 Bad Request", "Das gehört nicht zu dieser Anmeldung.")
                continue
            code = found.get("code", "")
            _reply(sock, "200 OK", "Fertig. Weiter geht es im Terminal, dieses Fenster kann zu.")
        if code is not None:
            if not code:
                raise GoogleError("Die Anmeldung wurde im Browser abgelehnt. Es wurde nichts gespeichert.")
            return code
    raise GoogleError("Es kam keine Antwort aus dem Browser. Es wurde nichts gespeichert.")


def login(port: int, tell: Callable[[str], None], grant: Grant = CALENDAR) -> int | None:
    """Get the long-lived key and store it. `port` 0: any free one. Returns how many days it lasts, if Google tells."""
    client = _client()
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        try:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("127.0.0.1", port))
            server.listen()
        except OSError:
            raise GoogleError("Dieser Port ist belegt. Bitte einen anderen nehmen.") from None
        back = f"http://127.0.0.1:{server.getsockname()[1]}"
        query = {
            "client_id": client["client_id"],
            "redirect_uri": back,
            "response_type": "code",
            "scope": grant.scope,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent select_account",
        }
        tell(f"{CONSENT}?{urllib.parse.urlencode(query)}")
        code = _wait_for_code(server, state)
    form = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "redirect_uri": back}
    found = _keys(grant, client | form)
    refresh, seconds = found.get("refresh_token"), found.get("refresh_token_expires_in")
    if not isinstance(refresh, str) or not _VISIBLE.fullmatch(refresh):
        raise GoogleError("Google hat keinen dauerhaften Schlüssel gegeben. Es wurde nichts gespeichert.")
    _save(grant.key_file, refresh)
    return round(seconds / 86400) if type(seconds) is int and seconds > 0 else None
