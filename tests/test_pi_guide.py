"""`sudo mossd setup`, the guide through set-up, repair and catching up, in a folder (`pi_world`). What needs the real
systemd and the real programs is in `tests/pi_system.py`, for CI only."""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import termios
import time

import pi_system
import pytest
from pi_bridge import GOOD_KEY
from pi_terminal import KEY, PROMPT, THROWN_AWAY, Shell, states
from pi_world import GIT, PI, ROOT, Pi
from signal_world import JONAS, MIKA, text
from test_pi_mossd import key  # noqa: F401 - a fixture

from moss import store

ACCOUNT = "0123456789abcdef" * 2
FROM_THE_MAC = "/dev/shm/moss-setup.Muster"  # noqa: S108 - moved into the folder of the test


def empty(folder) -> Pi:
    """As `setup.sh` leaves it: nothing of the family is there yet."""
    pi = Pi(folder)
    pi.with_versions()
    pi.set_up_done()
    pi.with_sshd()
    pi.with_homebrew()
    pi.controllers.write_text("cpuset cpu io memory pids\n")
    (pi.folder / "user").touch()
    (pi.folder / "proc/uptime").write_text("1000.00 1000.00\n")
    (pi.folder / "journal").write_text("Der Chat über Signal läuft.\n")
    shutil.copy(ROOT / "scripts/calendar_muster.json", pi.folder / "google")
    done = pi.set_up()
    assert done.returncode == 0, done.stderr
    bridge = pi.data / "bruecke/signal-cli"
    bridge.mkdir()
    for name, (word, who) in {"inbox": ("rote laterne 7", MIKA), "later": ("blaue laterne 8", JONAS)}.items():
        (bridge / f"{name}.jsonl").write_text(json.dumps(text(word, who)) + "\n")
    return pi


def from_the_mac(pi, public: bytes) -> str:
    folder = pi.folder / FROM_THE_MAC[1:]
    folder.mkdir(parents=True)
    (folder / "backup-key.asc").write_bytes(public)
    (folder / "google-client.json").write_text('{"installed": {"client_id": "muster", "client_secret": "kunstwort"}}')
    (folder / "claude-release.json").write_text("{}")
    (folder / "fetch-key.pub").write_text(f"ssh-ed25519 {'A' * 68} muster\n")
    return str(folder)


def guide(pi, *answers: str, folder: str = "") -> str:
    """What the operator sees: questions, results and reasons in their order. The guide itself never fails.
    The last answer is a no to the small model, wherever the guide gets that far."""
    command = f"{pi.deploy}/mossd setup {folder} 2>&1"
    done = pi._run(["/bin/bash", "-c", command], "".join(f"{one}\n" for one in (*answers, "nein")))
    assert "Keine Antwort" not in done.stdout, done.stdout
    assert done.returncode == 0, done.stdout
    return done.stdout


def headings(said: str) -> list[str]:
    return [line[3:] for line in said.splitlines() if line.startswith("== ")]


def part(said: str, title: str) -> str:
    return said.split(f"\n== {title}\n")[1].split("\n== ")[0].split("\nSo steht es:")[0]


def files(pi) -> dict[str, tuple[int, int]]:
    """Every file of the device, with its time and size. Not what every reader of SQLite touches: `-shm` is its
    lock, and an empty `-wal` holds nothing."""
    own = [pi.folder / name for name in ("var", "etc", "opt", "usr")]
    paths = [path for one in own for path in one.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    seen = {str(one): (one.stat().st_mtime_ns, one.stat().st_size) for one in paths if one.suffix != ".db-shm"}
    return {name: of for name, of in seen.items() if of[1] or not name.endswith("-wal")}


STEPS = {
    "Schlüssel für die Sicherung": "offen",
    "Signal-Konto": "offen",
    "Benutzername": "nicht zu sehen",
    "Eltern": "offen",
    "Schlüssel für Claude": "offen",
    "Claude-Freigabe": "offen",
    "Datei von Google": "offen",
    "Anmeldung beim Kalender": "offen",
    "Kalender": "offen",
    "Termine eintragen": "freiwillig",
    "moss": "offen",
    "Sicherung": "offen",
    "Google Drive": "freiwillig",
    "Abholen durch den Mac": "freiwillig",
    "Sprachmodell": "freiwillig",
}
BEFORE = {"Datenbereich": "fertig", "Abgebrochenes": "fertig", "Einrichtung": "fertig"}


FAMILY = ("Signal-Konto", "Benutzername", "Eltern")
DONE = dict.fromkeys(BEFORE | STEPS, "fertig")


def with_family(pi) -> None:
    """The account is here, and both parents are entered."""
    account_file(pi, json.dumps({"registered": True, "username": "moss_muster.42"}))
    with contextlib.closing(store.open_store(pi.data / "daten/moss.db")) as conn, conn:
        for who in (MIKA, JONAS):
            conn.execute("INSERT INTO member (channel, address, role) VALUES ('signal', ?, 'parent')", (who,))


def laid_down(pi, service: str, *names: str) -> None:
    for name in names:
        path = pi.data / service / ".config/moss" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")


def all_done(pi) -> None:
    with_family(pi)
    (pi.folder / "etc/moss/sicherung.asc").write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\nMuster\n")
    laid_down(pi, "chat", "claude.env", "claude-release.json")
    laid_down(pi, "drive", "google-drive-token.json")
    laid_down(pi, "kalender", "google-client.json", "google-token.json", "google-events-token.json")
    calendar(pi, "INSERT INTO calendar (id, source_id, read_at) VALUES (1, 'familie-muster', 1)")
    calendar(pi, "INSERT INTO calendar_target (one, calendar_id) VALUES (1, 1)")
    (pi.outbox / time.strftime("moss-%Y%m%dT%H%M%SZ.db.gpg", time.gmtime())).touch()
    for name in ("moss-stand/upload/gut", "moss-abholen/angekommen"):
        path = pi.folder / "var/lib" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    path = pi.folder / "opt/moss/modell/gemma-4-E2B-it.litertlm"
    path.parent.mkdir()
    path.touch()
    (pi.folder / "model").write_text("bereit")
    (pi.data / "leben/moss").write_text(str(int(time.time())))
    (pi.folder / "runs").write_text(str((pi.folder / "opt/moss/aktuell").readlink()))


def calendar(pi, change: str) -> None:
    with contextlib.closing(sqlite3.connect(pi.data / "daten/moss.db")) as conn, conn:
        conn.execute(change)


@pytest.fixture
def pi(tmp_path):
    return empty(tmp_path)


def test_an_empty_pi_goes_through_all_in_order(pi):
    folder = from_the_mac(pi, b"x")
    answers = (
        *("nein",),  # backup key
        *("ja", ACCOUNT, GOOD_KEY),
        *("ja", "moss_muster", "ja"),
        *("ja", "ja", "rote laterne 7", "ja", MIKA, "ja", "blaue laterne 8", "ja", JONAS),
    )
    said = guide(pi, *answers, *["nein"] * 5, folder=folder)
    assert states(said) == [BEFORE | STEPS, BEFORE | STEPS | dict.fromkeys(FAMILY, "fertig")]
    assert headings(said) == list(STEPS)
    for secret in (ACCOUNT, GOOD_KEY):
        assert secret not in said + (pi.folder / "calls.jsonl").read_text()


def test_what_comes_from_the_mac_and_the_key_for_claude_are_laid_down(pi, key):  # noqa: F811
    with_family(pi)
    folder = from_the_mac(pi, key[0].read_bytes())
    said = guide(pi, "ja", "ja", "sk-ant-kunstwort-kunstwort", "ja", "ja", "nein", *["ja"] * 4, folder=folder)
    left = {"Abholen durch den Mac": "nicht zu sehen", "Sprachmodell": "freiwillig"}  # it has not fetched yet
    left |= {name: STEPS[name] for name in ("Anmeldung beim Kalender", "Kalender", "Termine eintragen")}
    assert states(said)[1] == DONE | left
    assert "Nicht alles war zu sehen: Abholen durch den Mac." in said
    assert headings(said) == [one for one in STEPS if one not in FAMILY]
    assert "sk-ant-kunstwort" not in said + (pi.folder / "calls.jsonl").read_text()


def test_and_a_step_that_fails_does_not_end_it(pi):
    all_done(pi)
    kept = pi.data / "kalender/.config/moss"
    for path in (kept / "google-token.json", kept / "google-events-token.json", pi.data / "leben/moss"):
        path.rename(pi.folder / f"was-{path.name}")
    (pi.folder / "runs").rename(pi.folder / "ran")
    calendar(pi, "DELETE FROM calendar_target")
    calendar(pi, "DELETE FROM calendar")
    (pi.folder / "login-fails").touch()
    answers = (
        *("ja", "ja"),  # the login fails once
        *("ja", "ja", "1", "ja", "ja", "3", "nein", "1", "ja", ""),  # one for both, one for the first parent
        *("nein", "ja"),  # to enter appointments, start
    )
    said = guide(pi, *answers, folder=from_the_mac(pi, b"x"))
    steps = ["Anmeldung beim Kalender", "Kalender", "Termine eintragen", "moss"]
    assert [[one[step] for step in steps[:2] + steps[3:]] for one in states(said)] == [["offen"] * 3, ["fertig"] * 3]
    assert states(said)[1] == DONE | {"Termine eintragen": "freiwillig"}
    assert headings(said) == steps
    assert "Google hat nicht geantwortet" in part(said, "Anmeldung beim Kalender")
    assert "8765:127.0.0.1:8765" not in said  # the tunnel is open


def test_entering_appointments_needs_a_login_and_a_calendar_of_moss(pi):
    all_done(pi)
    token = pi.data / "kalender/.config/moss/google-events-token.json"
    token.rename(pi.folder / "gone")
    calendar(pi, "DELETE FROM calendar_target")
    said = guide(pi, "ja", "ja", "2", "", "ja", "1", "ja")  # 2 is not of moss: refused, the world has read a line
    assert [one["Termine eintragen"] for one in states(said)] == ["freiwillig", "fertig"]
    assert "der dem moss-Konto gehört" in part(said, "Termine eintragen") and token.exists()


def test_where_all_is_done_it_asks_and_changes_nothing(pi):
    all_done(pi)
    before, calls = files(pi), len((pi.folder / "calls.jsonl").read_text().splitlines())
    said = guide(pi)
    assert (states(said), headings(said)) == ([DONE], [])
    assert "(ja/nein)" not in said
    assert "Mehr ist nicht zu tun." in said
    assert "sudo mossd restore" in said  # what only a human can check
    assert files(pi) == before
    asked = [json.loads(line) for line in (pi.folder / "calls.jsonl").read_text().splitlines()[calls:]]
    told = [call[1:3] for call in asked if call[0] == "systemctl" and call[1] not in ("show", "is-enabled")]
    assert [(what, unit.split("-")[:2]) for what, unit in told] == [("stop", ["moss", "step"])]  # its own, at the end
    assert {call[0] for call in asked} <= {"id", "mountpoint", "systemctl", "systemd-run", "journalctl", "dpkg-query"}
    assert {os.path.basename(call[call.index("--") + 4]) for call in asked if call[0] == "systemd-run"} == {"look.py"}


def test_what_cannot_be_seen_leads_to_no_backup_and_is_not_nothing(pi):
    all_done(pi)
    (pi.deploy / "look.py").write_text("raise SystemExit(1)\n")
    said = guide(pi)
    hidden = {*FAMILY, "Anmeldung beim Kalender", "Kalender", "Termine eintragen"}
    assert states(said)[0] == DONE | dict.fromkeys(hidden, "nicht zu sehen")
    assert "mossd restore" not in said.split("Das kann nur ein Mensch")[0]
    assert "mossd reset" not in said
    assert said.count("noch einmal: sudo mossd setup") == 5  # `status` does not show these parts
    assert "Mehr ist nicht zu tun" not in said
    assert (
        "Nicht alles war zu sehen: Signal-Konto, Eltern, Anmeldung beim Kalender, Kalender, Termine eintragen." in said
    )


@pytest.mark.parametrize(
    ("title", "why"),
    [("Einrichtung", "setup.sh nicht starten"), ("Eltern", "sudo mossd restore, dann sudo mossd swap")],
)
def test_what_needs_a_human_is_named_and_not_asked(pi, title, why):
    all_done(pi)
    if title == "Eltern":
        (pi.data / "daten/moss.db").rename(pi.folder / "gone")  # the backup is still there
    else:  # somebody has pulled in the clone
        command = [*GIT, "-C", pi.folder / "opt/moss/repo", "commit", "-q", "--allow-empty", "-m", "x"]
        subprocess.run(command, check=True, timeout=20)
    said = guide(pi, *["nein"] * 4)
    assert states(said)[0][title] == "kaputt"
    assert why in part(said, title)
    assert "(ja/nein)" not in part(said, title)


def test_what_would_replace_something_is_named_line_by_line(pi):
    all_done(pi)
    (pi.folder / "journal").write_text("gültige Freigabe fehlt\nDer Chat über Signal läuft.\n")
    calendar(pi, "UPDATE calendar SET problem = 'login'")
    folder = from_the_mac(pi, b"x")
    before = files(pi)
    said = guide(pi, folder=folder)
    there = f"{pi.folder}/dev/shm/claude-release.json"
    release = part(said, "Claude-Freigabe").splitlines()
    assert f"    scp DATEI NAME@moss.local:{there}" in release
    assert f"    sudo mossd set claude-release {there}" in release
    login = part(said, "Anmeldung beim Kalender")
    assert "\n    ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 NAME@moss.local\n" in login
    assert "sudo mossd calendar login" in login
    assert files(pi) == before


def test_no_step_of_the_system_while_an_update_runs(pi):
    settings = pi.folder / "etc/apt/apt.conf.d/52moss"
    settings.write_text("old\n")
    (pi.folder / "locked").touch()
    said = guide(pi, "ja", "nein", "nein", "nein")
    assert "In einem anderen Fenster läuft gerade ein Update" in part(said, "Einrichtung")
    assert settings.read_text() == "old\n"


def test_a_step_of_the_system_that_is_done_by_now_is_not_done_again(pi):
    (pi.folder / "etc/apt/apt.conf.d/52moss").write_text("old\n")
    new = f"[ $1 = --look ] || touch {pi.folder}/ran"  # an update has come between the question and the lock
    pi._program(pi.folder / "bin/flock", f"#!/bin/sh\necho '{new}' >{pi.deploy}/setup.sh\n")
    said = guide(pi, "ja", "nein", "nein")
    assert [one["Einrichtung"] for one in states(said)] == ["offen", "fertig"]
    assert not (pi.folder / "ran").exists()


def test_no_leaves_a_step_out_and_what_hangs_on_it_waits(pi):
    before = files(pi)
    said = guide(pi, *["nein"] * 6, folder=from_the_mac(pi, b"x"))
    assert headings(said) == list(STEPS)
    assert "Zuerst muss fertig sein: Signal-Konto" in part(said, "Eltern")
    assert "Zuerst muss fertig sein: Datei von Google" in part(said, "Anmeldung beim Kalender")
    assert files(pi) == before


def test_without_the_files_of_the_mac_it_says_how_they_come(pi):
    said = guide(pi, "nein", "nein")
    for title, step in {
        "Schlüssel für die Sicherung": "docs/backup.md, Schritt 1",
        "Datei von Google": "docs/calendar.md, Schritt 2",
        "Abholen durch den Mac": "sh deploy/mac/setup.sh",
    }.items():
        assert step in part(said, title)
        assert "sh deploy/mac/pi.sh NAME@moss.local" in part(said, title)
    assert pi.run("setup", "/etc").returncode == 1


def test_a_takeover_that_was_never_sent_is_offered_again(pi):
    said = guide(pi, "ja", ACCOUNT, "zu kurz", "nein", "nein")
    assert "Noch einmal versuchen?" in part(said, "Signal-Konto")
    assert not [call for call in pi.calls("systemd-run") if "jsonRpc" in call]


@pytest.mark.parametrize("state", ["kaputt", "offen"])
def test_one_that_was_sent_is_not(pi, state):
    if state == "offen":  # it ended without a trace, so nobody knows how
        pi._program(pi.folder / "opt/moss/signal-cli", "#!/bin/sh\nexit 1\n")
    said = guide(pi, "ja", ACCOUNT, "W" * 64, "nein", "nein")
    assert "Noch einmal versuchen?" not in part(said, "Signal-Konto")
    assert states(said)[1]["Signal-Konto"] == state


def account_file(pi, text: str) -> None:
    folder = pi.data / "bruecke/signal-cli/data"
    folder.mkdir()
    (folder / "100000").write_text(text)


def test_nor_one_that_cannot_be_read(pi):
    account_file(pi, '{"regis')
    said = guide(pi, "nein", "nein")
    assert states(said)[0]["Signal-Konto"] == "nicht zu sehen"
    assert "Signal-Konto" not in headings(said)


def test_an_account_id_is_no_user_name(pi):
    account_file(pi, json.dumps({"registered": True, "username": None}))
    said = guide(pi, "ja", "abcdef0123456789" * 2, "nein", "nein", "nein")  # one with a digit first is no name anyway
    assert "So geht der Name nicht." in part(said, "Benutzername")


def test_and_not_in_a_later_run(pi):
    account_file(pi, json.dumps({"registered": False, "username": None}))
    said = guide(pi, "nein")
    assert states(said)[0]["Signal-Konto"] == "kaputt"
    assert "(ja/nein)" not in part(said, "Signal-Konto")
    assert "sudo mossd find id" in part(said, "Signal-Konto")


@pytest.mark.parametrize("answers", [("ja", "ja"), ("nein",)])  # `mossd swap` asks too
def test_what_was_cut_off_comes_first(pi, answers):
    with_family(pi)
    db = pi.data / "daten/moss.db"
    waiting = db.with_name("zurueckgeholt.db")
    os.link(db, waiting)  # the power went in the middle of `mossd swap`
    said = guide(pi, *answers, "nein", "nein")
    assert headings(said)[0] == "Abgebrochenes"
    is_done = answers[0] == "ja"
    assert waiting.exists() != is_done
    assert states(said)[1]["Abgebrochenes"] == ("fertig" if is_done else "kaputt")
    assert is_done or "Zuerst muss fertig sein: Abgebrochenes" in part(said, "moss")


def test_a_shut_area_is_opened_first_and_nothing_in_it_counts_as_done(pi):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    pi.image.write_text("luks laterne-7\nfile system")
    said = guide(pi, "ja", "laterne-7", "nein", "nein")
    assert headings(said)[0] == "Datenbereich"
    assert "Zuerst\n" not in said  # the list leaves the command out, and nothing of it may be left over
    outside = ("Schlüssel für die Sicherung", "Sicherung", "Abholen durch den Mac")
    assert {states(said)[0][one] for one in STEPS if one not in outside} == {"nicht zu sehen"}
    assert states(said)[1]["Datenbereich"] == "fertig"


def test_the_missing_step_of_the_system_is_done(pi):
    (pi.folder / "etc/apt/apt.conf.d/52moss").write_text("old\n")
    assert "52moss: sudo mossd setup" in pi.run("status").stdout
    said = guide(pi, "ja", "nein", "nein")
    assert headings(said)[0] == "Einrichtung"
    assert states(said)[1]["Einrichtung"] == "fertig"


IN_THE_BACKGROUND = """import signal, subprocess, sys
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
if sys.argv[2:]:
    sys.path.insert(0, sys.argv[2])
    import conftest
subprocess.run([sys.executable, "-c", sys.argv[1]], check=True)
"""
HEARS = """import signal
print(signal.getsignal(signal.SIGINT) != signal.SIG_IGN and not signal.pthread_sigmask(signal.SIG_BLOCK, ()))
"""


@pytest.mark.parametrize(("path", "hears"), [((), "False"), ((str(ROOT / "tests"),), "True")])
def test_ctrl_c_reaches_every_child_of_a_test_also_in_the_background(path, hears):
    """`conftest.py` sees to it, for all test files. The first row is the null control: a child without it."""
    command = [sys.executable, "-c", IN_THE_BACKGROUND, HEARS, *path]
    done = subprocess.run(command, capture_output=True, text=True, timeout=20)
    assert done.stdout.strip() == hears, done.stderr


def test_what_the_job_pi_replaces_stands_there_once():
    """`pi_system.py` runs in CI only. A line it no longer finds turns up there late."""
    quotes = [("deploy/pi/mossd", THROWN_AWAY), *(("deploy/pi/mossd", new) for new, _ in pi_system.KEY_IN_RUN)]
    quotes += [(name, old) for name, old, _ in (*pi_system.QUICK, pi_system.LATER)]
    for name, old in quotes:
        assert (ROOT / name).read_text(encoding="utf-8").count(old) == 1, (name, old)


def test_every_step_of_the_set_up_can_look():
    for path in (PI / "setup.d").glob("*.sh"):
        assert "= --look ]" in path.read_text(encoding="utf-8"), path


class Guide(Shell):
    def __init__(self, pi) -> None:
        super().__init__(pi.folder / "run")
        self.wait(PROMPT)
        self.type(f"{pi.deploy}/mossd setup\n")

    def leave(self) -> str:
        """After the guide: does the terminal show again what is typed? Returns all that anybody could read."""
        self.wait(PROMPT, 2)
        self.type("echo can-be-seen\n")
        self.wait("echo can-be-seen")
        self.type("exit\n")
        while self.look(0.2):
            pass
        os.waitpid(self.pid, 0)
        os.close(self.end)
        return self.screen + self.history.read_text()


def test_a_paste_that_is_too_long_reaches_neither_a_question_nor_the_shell(pi):
    shell = Guide(pi)
    shell.wait("Jetzt machen?")
    shell.type("ja\n")
    shell.wait("Account ID:")
    shell.type(KEY)
    shell.wait("Noch einmal versuchen?")
    shell.type(KEY)  # a second one, when a question already waits
    shell.wait("Noch einmal versuchen?", 2)
    end = time.monotonic() + 1
    while time.monotonic() < end:
        shell.look(0.1)
    assert shell.screen.count("Bitte ja oder nein.") == 1  # thrown away as a whole, not line by line
    shell.type("\x03")
    said = shell.leave()
    assert "Jetzt machen? (ja/nein) ja" in said  # what is typed there can be seen
    assert "kunstwort" not in said
    assert not [call for call in pi.calls("systemd-run") if "jsonRpc" in call]


@pytest.mark.parametrize("is_done", [False, True])
def test_a_paste_before_the_first_question_is_not_seen(pi, is_done):
    if is_done:
        all_done(pi)
    shell = Guide(pi)
    shell.wait("mossd setup\r\n")
    end = time.monotonic() + 10
    while termios.tcgetattr(shell.end)[6][termios.VQUIT] == b"\x1c":  # until Bash has started, nobody can hide it
        assert time.monotonic() < end, "the guide does not take the terminal"
        shell.look(0.01)
    assert "Abholen durch den Mac" not in shell.screen  # the list still builds up
    shell.type(KEY)
    if not is_done:
        shell.wait("Bitte ja oder nein.")
        shell.type("\x03")
    assert "kunstwort" not in shell.leave()


PASSWORD_TWICE = r"""#!PYTHON
import os, pathlib, termios, time
old = termios.tcgetattr(0)
new = termios.tcgetattr(0)
new[3] &= ~termios.ECHO
termios.tcsetattr(0, termios.TCSAFLUSH, new)
print("Enter passphrase: ", end="", flush=True)
word = os.read(0, 512)  # once, like cryptsetup: so the terminal must hand over whole lines
termios.tcsetattr(0, termios.TCSANOW, old)
print("works" if word == b"kunstwort\n" else "wrong", flush=True)
time.sleep(1)
pathlib.Path("WORLD/dev/moss").touch()
"""


def test_the_password_of_the_area_pasted_twice_is_not_seen(pi):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    pi.image.touch()
    program = PASSWORD_TWICE.replace("PYTHON", sys.executable).replace("WORLD", str(pi.folder))
    pi._program(pi.folder / "bin/cryptsetup", program)
    shell = Guide(pi)
    shell.wait("Jetzt machen?")
    shell.type("ja\n")
    for _ in range(20):  # too early: `mossd unlock` is still starting
        shell.type("kunstwort\n")
        time.sleep(0.02)
    shell.wait("Enter passphrase:")
    shell.type("kunstwort\n")
    shell.wait("works")
    shell.type("kunstwort\n")
    shell.wait("Jetzt machen?", 2)
    shell.type("\x03")
    assert "kunstwort" not in shell.leave()


def test_every_command_that_asks_for_a_secret_stays_dark_from_its_start():
    """`mossd` and the guide both ask `ist_geheim`. `restore` reads in its own way."""
    script = (PI / "mossd").read_text(encoding="utf-8")
    function = script.split("\nist_geheim() {")[1].split("\n}\n")[0]
    [listed] = re.findall(r"^ +(.+)\) return 0 ;;$", function, re.MULTILINE)
    names = {name.strip(' "').replace("-", " ") for name in listed.split("|")}
    bodies = re.findall(r"^([a-z_]+)\(\) \{(.*?)^\}", script, re.MULTILINE | re.DOTALL)
    asking = {name.replace("_", " ") for name, body in bodies if "frag_geheim " in body or "cryptsetup open" in body}
    assert names == asking | {"restore"}
    for path in (PI / "commands").glob("*.sh"):
        assert not re.search("frag_geheim|cryptsetup", path.read_text(encoding="utf-8")), path
