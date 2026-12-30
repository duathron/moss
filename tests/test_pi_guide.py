"""`sudo mossd setup`, the guide through set-up, repair and catching up, in a folder (`pi_world`). What needs the real
systemd and the real programs is in `tests/pi_system.py`, for CI only."""

import json
import os
import shutil
import time

import pytest
from pi_bridge import GOOD_KEY
from pi_terminal import KEY, PROMPT, Shell, states
from pi_world import PI, ROOT, Pi
from signal_world import JONAS, MIKA, text
from test_pi_mossd import key  # noqa: F401 - a fixture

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


ANSWERS = (
    *("ja",),  # backup key
    *("ja", ACCOUNT, GOOD_KEY),
    *("ja", "moss_muster", "ja"),
    *("ja", "ja", "rote laterne 7", "ja", MIKA, "ja", "blaue laterne 8", "ja", JONAS),
    *("ja", "sk-ant-kunstwort-kunstwort"),
    *("ja",),  # release
    *("ja",),  # file of Google
    *("ja", "ja"),  # the login fails once
    *("ja", "ja", "1", "ja", "ja", "3", "nein", "1", "ja", ""),  # calendars: one for both, one for the first parent
    *("ja",),  # start
    *("ja",),  # backup
    *("ja",),  # Drive
    *("ja",),  # the Mac that fetches
)


def guide(pi, *answers: str, folder: str = "") -> str:
    """What the operator sees: questions, results and reasons in their order. The guide itself never fails."""
    command = f"{pi.deploy}/mossd setup {folder} 2>&1"
    done = pi._run(["/bin/bash", "-c", command], "".join(f"{one}\n" for one in answers))
    assert "Keine Antwort" not in done.stdout, done.stdout
    assert done.returncode == 0, done.stdout
    return done.stdout


def headings(said: str) -> list[str]:
    return [line[3:] for line in said.splitlines() if line.startswith("== ")]


def part(said: str, title: str) -> str:
    return said.split(f"\n== {title}\n")[1].split("\n== ")[0].split("\nSo steht es:")[0]


def files(pi) -> dict[str, tuple[int, int]]:
    """Every file of the device, with its time and size. `-shm` is the lock of SQLite: every reader touches it."""
    own = [pi.folder / name for name in ("var", "etc", "opt", "usr")]
    paths = [path for one in own for path in one.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    return {str(one): (one.stat().st_mtime_ns, one.stat().st_size) for one in paths if one.suffix != ".db-shm"}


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
    "moss": "offen",
    "Sicherung": "offen",
    "Google Drive": "freiwillig",
    "Abholen durch den Mac": "freiwillig",
}
BEFORE = {"Datenbereich": "fertig", "Abgebrochenes": "fertig", "Einrichtung": "fertig"}


def test_an_empty_pi_goes_through_all_and_the_second_run_asks_and_changes_nothing(tmp_path, key):  # noqa: F811
    pi = empty(tmp_path)
    folder = from_the_mac(pi, key[0].read_bytes())
    (pi.folder / "login-fails").touch()
    said = guide(pi, *ANSWERS, folder=folder)
    # The Mac has not fetched yet: that is no `done`.
    done = dict.fromkeys(BEFORE | STEPS, "fertig") | {"Abholen durch den Mac": "nicht zu sehen"}
    assert states(said) == [BEFORE | STEPS, done]
    assert headings(said) == list(STEPS)
    assert "Google hat nicht geantwortet" in part(said, "Anmeldung beim Kalender")
    assert "8765:127.0.0.1:8765" not in said  # the tunnel is open
    for secret in (ACCOUNT, GOOD_KEY, "sk-ant-kunstwort"):
        assert secret not in said + (pi.folder / "calls.jsonl").read_text()

    before, calls = files(pi), len((pi.folder / "calls.jsonl").read_text().splitlines())
    said = guide(pi)
    assert (states(said), headings(said)) == ([done], [])
    assert "(ja/nein)" not in said
    assert "sudo mossd restore" in said  # what only a human can check
    assert files(pi) == before
    asked = [json.loads(line) for line in (pi.folder / "calls.jsonl").read_text().splitlines()[calls:]]
    told = [call[1:] for call in asked if call[0] == "systemctl" and call[1] not in ("show", "is-enabled")]
    assert [(call[0], call[1].split("-")[:2]) for call in told] == [
        ("stop", ["moss", "step"])
    ]  # its own steps, at the end
    assert {call[0] for call in asked} <= {"id", "mountpoint", "systemctl", "systemd-run", "journalctl", "dpkg-query"}
    assert {os.path.basename(call[call.index("--") + 4]) for call in asked if call[0] == "systemd-run"} == {"look.py"}


@pytest.fixture
def pi(tmp_path):
    return empty(tmp_path)


def test_no_leaves_a_step_out_and_what_hangs_on_it_waits(pi):
    before = files(pi)
    said = guide(pi, *["nein"] * 6, folder=from_the_mac(pi, b"x"))
    assert headings(said) == list(STEPS)
    assert "Davor fehlt: Signal-Konto" in part(said, "Eltern")
    assert "Davor fehlt: Datei von Google" in part(said, "Anmeldung beim Kalender")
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


def test_only_a_takeover_that_was_never_sent_is_offered_again(pi):
    folder = from_the_mac(pi, b"x")
    said = guide(pi, "nein", "ja", ACCOUNT, "zu kurz", "nein", *["nein"] * 4, folder=folder)
    assert "Noch einmal versuchen?" in part(said, "Signal-Konto")
    assert not [call for call in pi.calls("systemd-run") if "jsonRpc" in call]
    said = guide(pi, "nein", "ja", ACCOUNT, "W" * 64, *["nein"] * 4, folder=folder)  # sent, and it did not work
    assert "Noch einmal versuchen?" not in part(said, "Signal-Konto")
    said = guide(pi, *["nein"] * 5, folder=folder)
    assert states(said)[0]["Signal-Konto"] == "kaputt"
    assert "(ja/nein)" not in part(said, "Signal-Konto")
    assert "sudo mossd find id" in part(said, "Signal-Konto")
    assert len([call for call in pi.calls("systemd-run") if "jsonRpc" in call]) == 1


def test_what_was_cut_off_comes_first(pi):
    assert pi.run("add", "parent", typed=f"{MIKA}\n").returncode == 0
    db = pi.data / "daten/moss.db"
    waiting = db.with_name("zurueckgeholt.db")
    os.link(db, waiting)  # the power went in the middle of `mossd swap`
    said = guide(pi, "nein", "nein")
    assert headings(said)[0] == "Abgebrochenes"
    assert "Davor fehlt: Abgebrochenes" in part(said, "Signal-Konto")
    assert "Davor fehlt: Abgebrochenes" in part(said, "moss")
    said = guide(pi, "ja", "ja", "nein", "nein")  # the second one is the question of `mossd swap`
    assert states(said)[1]["Abgebrochenes"] == "fertig"
    assert not waiting.exists()


def test_a_shut_area_is_opened_first_and_nothing_in_it_counts_as_done(pi):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    pi.image.write_text("luks laterne-7\nfile system")
    said = guide(pi, "nein")
    assert headings(said)[0] == "Datenbereich"
    outside = ("Schlüssel für die Sicherung", "Sicherung", "Abholen durch den Mac")
    assert {states(said)[0][one] for one in STEPS if one not in outside} == {"nicht zu sehen"}
    said = guide(pi, "ja", "laterne-7", "nein", "nein")
    assert states(said)[1]["Datenbereich"] == "fertig"


def test_the_missing_step_of_the_system_is_done(pi):
    (pi.folder / "etc/apt/apt.conf.d/52moss").write_text("old\n")
    assert "52moss: sudo mossd setup" in pi.run("status").stdout
    said = guide(pi, "ja", "nein", "nein")
    assert headings(said)[0] == "Einrichtung"
    assert states(said)[1]["Einrichtung"] == "fertig"


def test_every_step_of_the_set_up_can_look():
    for path in (PI / "setup.d").glob("*.sh"):
        assert "= --look ]" in path.read_text(encoding="utf-8"), path


def test_a_paste_that_is_too_long_reaches_neither_a_question_nor_the_shell(pi):
    home = pi.folder / "run"
    shell = Shell(home)
    shell.wait(PROMPT)
    shell.type(f"{pi.deploy}/mossd setup\n")
    shell.wait("Jetzt machen?")
    shell.type("ja\n")
    shell.wait("Account ID:")
    shell.type(KEY)
    shell.wait("Noch einmal versuchen?")
    shell.type(KEY)  # a second one, when a question already waits
    shell.wait("Noch einmal versuchen?", 2)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        shell.look(0.2)
    assert shell.screen.count("Bitte ja oder nein.") == 1  # thrown away as a whole, not line by line
    shell.type("nein\n")
    shell.wait("== Schlüssel für Claude")
    shell.wait("Jetzt machen?", 2)
    shell.type("nein\n")
    shell.wait("sudo mossd unlock")
    shell.wait(PROMPT, 2)
    shell.type("exit\n")
    while shell.look(0.2):
        pass
    os.waitpid(shell.pid, 0)
    os.close(shell.end)
    assert "Jetzt machen? (ja/nein) ja" in shell.screen  # what is typed there can be seen
    assert "kunstwort" not in shell.screen + shell.history.read_text()
    assert not [call for call in pi.calls("systemd-run") if "jsonRpc" in call]
