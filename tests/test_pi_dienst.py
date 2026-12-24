"""Every command of `moss-dienst`, in a folder and with stand-ins for the system and for the Signal bridge (`pi_world`).
moss itself, `gpg` and the shell are real. No secret may show up in a call or in what is printed."""

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from pi_bridge import GOOD_KEY
from pi_world import PI, ROOT, Pi
from signal_world import JONAS, MIKA, OWN, Bridge, text

ACCOUNT = OWN.replace("-", "")
DIGITS = "12345 67890 " * 6
GPG = shutil.which("gpg")


@pytest.fixture
def pi(tmp_path):
    pi = Pi(tmp_path)
    pi.set_up_done()
    return pi


def good(done):
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def bridge_folder(pi, **files):
    folder = pi.data / "bruecke/signal-cli"
    folder.mkdir(exist_ok=True)
    for name, content in files.items():
        (folder / name.replace("_", ".")).write_text(content)
    return folder


# ---- open, start, stop


def test_the_right_password_opens_and_starts(pi):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    pi.image.write_text("luks laterne-7\nfile system")
    assert "moss startet" in good(pi.run("oeffnen", typed="laterne-7\n"))
    assert ["-o", "nodev,nosuid", f"{pi.folder}/dev/moss", str(pi.data)] in pi.calls("mount")
    assert ["start", "--no-block", "moss.target"] in pi.calls("systemctl")
    assert "laterne" not in (pi.folder / "calls.jsonl").read_text()


def test_a_wrong_password_is_one_sentence_and_starts_nothing(pi):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    pi.image.write_text("luks laterne-7\nfile system")
    done = pi.run("oeffnen", typed="falsch\n")
    assert done.returncode == 1
    assert done.stderr == "Das Passwort stimmt nicht. Nichts wurde gestartet.\n"
    assert not pi.calls("mount")
    assert not [call for call in pi.calls("systemctl") if call[0] == "start"]


NEED_THE_AREA = (
    "start konto-uebernehmen konto-neu kennung eltern sicherheitsnummer claude-schluessel claude-freigabe google-datei"
    " kalender sichern zurueckholen tauschen update zurueck monat"
).split()


@pytest.mark.parametrize("command", NEED_THE_AREA)
def test_nothing_runs_while_the_area_is_shut(pi, command):
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    done = pi.run(command, "dazu", typed="x\n" * 5)
    assert done.returncode == 1
    assert "Zuerst: sudo moss-dienst oeffnen" in done.stderr
    assert not pi.calls("systemd-run")
    assert not [call for call in pi.calls("systemctl") if call[0] == "start"]


def test_every_command_of_the_help_exists(pi):
    text = good(pi.run())
    names = set(re.findall(r"^  ([a-z-]+)", text, re.MULTILINE)) | {"stopp", "stand", "konto-neu"}
    assert names == {*NEED_THE_AREA, "stopp", "stand", "oeffnen", "sicherung-schluessel"}
    done = pi.run("quatsch")
    assert (done.returncode, done.stderr) == (1, text)


def test_stop_waits_for_the_services_too(pi):
    good(pi.run("stopp"))
    [stop] = [call for call in pi.calls("systemctl") if call[1] == "moss.target"]
    assert stop == ["stop", "moss.target", "moss-*.timer", "moss-*.service"]


def test_the_overview(pi):
    (pi.data / "leben/moss").write_text("1800000000\n")
    (pi.data / "daten/moss.db.alt-20261224T000000Z").touch()
    (pi.outbox / "moss-20261223T023000Z.db.gpg").touch()
    (pi.outbox / "moss-20261224T023000Z.db.gpg").touch()
    said = good(pi.run("stand"))
    assert "moss-20261224T023000Z.db.gpg, vor 0 Minuten" in said
    assert "Claude-Freigabe:  fehlt" in said
    assert "moss.db.alt-20261224T000000Z" in said
    assert re.search("letztes Zeichen:  (vor|in der Zukunft)", said)


def test_the_overview_shows_no_foreign_file(pi):
    (pi.data / "leben/moss").symlink_to(pi.folder / "secret")
    (pi.folder / "secret").write_text("1800000000")
    assert "letztes Zeichen:  noch keins" in good(pi.run("stand"))


# ---- a step stands behind the wall of its service


def test_a_step_has_name_folders_and_environment_of_its_service(pi):
    good(pi.run("eltern", "dazu", typed=MIKA))
    [call] = pi.calls("systemd-run")
    assert any(re.fullmatch("--unit=moss-befehl-[0-9]+-[0-9]+", one) for one in call)
    assert "--description=moss-dienst" in call  # else systemd writes the whole command into the log
    given = {call[at + 1] for at, one in enumerate(call) if one == "-p"}
    data = pi.data
    folders = {f"BindPaths={data}/{name}" for name in ("daten", "chat", "leben")}
    assert given == {*folders, f"Environment=HOME={data}/chat", "MemoryMax=512M"}


def test_every_program_of_moss_and_signal_runs_through_a_step():
    lines = (PI / "moss-dienst").read_text(encoding="utf-8").splitlines()
    uses = [line for line in lines if re.search(r"\$(PYTHON|SIGNAL_CLI)\b", line)]
    assert len(uses) >= 5
    assert [line for line in uses if not re.search(r"\bals (\w+|\"\$dienst\") --", line)] == [
        '        "$PYTHON" -P -s -m moss.backup restore --from "$quelle" --to "$ZURUECK" || halt "Nichts zurückgeholt."'
    ]  # the end of a longer command that begins with `als`


def test_no_here_string_and_no_eval():
    """bash can put a here string into a file on the disk."""
    source = (PI / "moss-dienst").read_text(encoding="utf-8")
    assert "<<" not in source
    assert "eval" not in source


# ---- Signal


def test_taking_over_the_account(pi):
    typed = f"{OWN}\n{' '.join([GOOD_KEY[:32], GOOD_KEY[32:]])}\n"
    done = pi.run("konto-uebernehmen", typed=typed)
    assert "Das Konto ist da" in good(done)
    assert [path.name for path in (pi.data / "bruecke").iterdir()] == ["signal-cli"]
    everything = done.stdout + done.stderr + (pi.folder / "calls.jsonl").read_text()
    assert GOOD_KEY not in everything
    assert ACCOUNT not in everything
    stop, start = [call for call in pi.calls("systemctl") if call[0] in ("stop", "start") and "befehl" not in call[1]]
    assert (stop, start) == (["stop", "moss-bruecke.service"], ["start", "--no-block", "moss-bruecke.service"])
    again = pi.run("konto-uebernehmen", typed=typed)
    assert again.returncode == 1
    assert "Hier liegt schon ein Konto" in again.stderr


def test_a_wrong_key_and_starting_afresh(pi):
    done = pi.run("konto-uebernehmen", typed=f"{ACCOUNT}\n{'x' * 64}\n")
    assert done.returncode == 1
    assert "Ein Wert stimmt nicht, nichts ist umgezogen" in done.stderr
    assert "Beiseitegelegt" in good(pi.run("konto-neu", typed=f"ja\n{ACCOUNT}\n{GOOD_KEY}\n"))
    assert len(list((pi.data / "bruecke").glob("signal-cli-alt-*"))) == 1  # nothing is deleted


def test_swapped_values_are_not_sent(pi):
    done = pi.run("konto-uebernehmen", typed=f"{GOOD_KEY}\n{ACCOUNT}\n")
    assert "Nichts wurde geschickt" in done.stderr
    assert not pi.calls("systemd-run")


def test_the_own_identifier(pi):
    lines = [json.dumps(one) for one in (text("rote laterne 7"), text("anderes", JONAS))]
    bridge_folder(pi, inbox_jsonl="\n".join(lines))
    done = pi.run("kennung", typed="rote laterne 7\n")
    assert MIKA in good(done)
    assert JONAS not in done.stdout
    assert "laterne" not in (pi.folder / "calls.jsonl").read_text()
    assert "Niemand hat dieses Wort geschickt." in good(pi.run("kennung", typed="blaue laterne\n"))


def test_parents(pi):
    assert "member 1" in good(pi.run("eltern", "dazu", typed=f"{MIKA}\n"))
    assert "member 2" in good(pi.run("eltern", "dazu", typed=f"{JONAS}\n"))
    good(pi.run("eltern", "umziehen", "1", "2"))
    good(pi.run("eltern", "aus", "2"))
    good(pi.run("eltern", "umziehen", "1", typed=f"{OWN}\n"))
    with sqlite3.connect(pi.data / "daten/moss.db") as conn:
        assert conn.execute("SELECT id, address, active FROM member").fetchall() == [(1, OWN, 1), (2, MIKA, 0)]
    assert MIKA not in (pi.folder / "calls.jsonl").read_text()
    assert pi.run("eltern", "aus", "1; x").returncode == 1


def identities(pi):
    return json.loads((pi.data / "bruecke/signal-cli/identities.json").read_text())


def new_phone(pi):
    digits = "".join(DIGITS.split())
    known = {MIKA: ["UNTRUSTED", digits], JONAS: ["TRUSTED_UNVERIFIED", digits], OWN: ["TRUSTED_VERIFIED", digits]}
    bridge_folder(pi, identities_json=json.dumps(known))


def test_a_new_safety_number_is_accepted_after_comparing(pi):
    new_phone(pi)
    done = pi.run("sicherheitsnummer", typed=f"ja\n\n{DIGITS}\n")
    assert "Angenommen" in good(done)
    assert [state for state, _ in identities(pi).values()] == [
        "TRUSTED_VERIFIED",
        "TRUSTED_UNVERIFIED",
        "TRUSTED_VERIFIED",
    ]
    assert OWN not in done.stdout + done.stderr  # the Account ID opens the account
    assert "12345" not in done.stdout + done.stderr  # so nobody can copy the digits from here
    assert ["start", "--no-block", "moss-bruecke.service"] in pi.calls("systemctl")


@pytest.mark.parametrize("typed", [DIGITS.replace("7", "8", 1), "", "12345"])
def test_one_wrong_digit_accepts_nothing_and_leaves_the_bridge_off(pi, typed):
    new_phone(pi)
    done = pi.run("sicherheitsnummer", typed=f"ja\n\n{typed}\n")
    assert done.returncode == 1
    assert "nichts angenommen" in done.stderr
    assert identities(pi)[MIKA][0] == "UNTRUSTED"
    assert not [call for call in pi.calls("systemctl") if call[0] == "start"]


def test_without_a_new_phone_nothing_is_accepted(pi):
    new_phone(pi)
    assert pi.run("sicherheitsnummer", typed="nein\n").returncode == 1
    assert identities(pi)[MIKA][0] == "UNTRUSTED"
    assert not pi.calls("systemd-run")


# ---- the watch over the account


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"result": []}, (0, 1)),
        ({"result": [{"number": None, "aci": OWN}]}, (1, 0)),
        ({"error": {"code": -1, "message": "geheim"}}, (1, 1)),
        (None, (1, 1)),
    ],
    ids=["no account", "an account", "an error", "hangs up"],
)
def test_the_watch_acts_only_on_a_bridge_without_an_account(answer, status):
    """With a socket path of its own: the one of the Pi is fixed."""

    class Asked(Bridge):
        def _listaccounts(self, params):
            return None if answer is None else self._line(**answer)

    with tempfile.TemporaryDirectory(prefix="pi-", dir="/tmp") as folder, socket.socket(socket.AF_UNIX) as listening:
        path = Path(folder) / "socket"
        listening.bind(str(path))
        path.chmod(0o600)
        listening.listen()

        def serve():
            for _ in range(2):
                Asked().serve(listening.accept()[0])

        threading.Thread(target=serve, daemon=True).start()
        assert (ask_watch(path), ask_watch(path, "mit")) == status  # `monat` asks for the opposite


def test_the_watch_does_nothing_without_a_bridge(tmp_path):
    assert ask_watch(tmp_path / "socket") == 1


def ask_watch(path, *words):
    source = (PI / "hat_konto.py").read_text(encoding="utf-8")
    fixed = "/var/lib/moss/chat/.config/moss/signal/socket"
    assert source.count(fixed) == 1
    env = {"PYTHONPATH": f"{ROOT}/src", "PATH": os.environ["PATH"]}
    command = [sys.executable, "-P", "-s", "-c", source.replace(fixed, str(path)), *words]
    return subprocess.run(command, env=env, check=False, timeout=20).returncode


# ---- Claude and Google


def test_the_key_for_claude(pi):
    secret = "sk-ant-kunstwort-0123456789"
    done = pi.run("claude-schluessel", typed=f"{secret}\n")
    good(done)
    file = pi.data / "chat/.config/moss/claude.env"
    assert file.read_text() == f"MOSS_CLAUDE_KEY={secret}\n"
    assert file.stat().st_mode & 0o777 == 0o600
    assert "kunstwort" not in done.stdout + done.stderr + (pi.folder / "calls.jsonl").read_text()
    assert pi.run("claude-schluessel", typed="zu kurz\n").returncode == 1
    assert secret in file.read_text()


@pytest.mark.parametrize(
    ("command", "place"),
    [
        ("claude-freigabe", "chat/.config/moss/claude-release.json"),
        ("google-datei", "kalender/.config/moss/google-client.json"),
    ],
)
def test_a_file_from_the_mac(pi, command, place):
    brought = pi.folder / "from the mac.json"
    brought.write_text('{"kunstwort": 1}')
    good(pi.run(command, str(brought)))
    assert (pi.data / place).read_text() == '{"kunstwort": 1}'
    assert (pi.data / place).stat().st_mode & 0o777 == 0o600
    assert "kunstwort" not in (pi.folder / "calls.jsonl").read_text()
    assert pi.run(command, str(pi.folder / "none")).returncode == 1
    assert (pi.data / place).read_text() == '{"kunstwort": 1}'


def test_the_calendar(pi):
    good(pi.run("eltern", "dazu", typed=f"{MIKA}\n"))
    assert "Noch ist kein Kalender erlaubt." in good(pi.run("kalender", "lesen"))
    wanted = {
        ("zeigen",): ["--show"],
        ("anmelden",): ["--login", "--port", "8765"],
        ("erlauben", "1", "both"): ["--allow", "1", "--for", "both"],
        ("erlauben", "1", "2"): ["--allow", "1", "--for", "2"],
        ("vergessen", "1"): ["--forget", "1"],
    }
    for words, options in wanted.items():
        done = pi.run("kalender", *words)  # there is no login and no network: moss itself says so
        assert done.stderr.startswith("moss-calendar: "), done.stderr
        assert pi.calls("systemd-run")[-1][-len(options) :] == options
    assert pi.run("kalender", "erlauben", "1", "alle").returncode == 1


# ---- backup


@pytest.fixture
def key(tmp_path):
    if GPG is None:
        pytest.skip("no gpg")
    home = Path(tempfile.mkdtemp(prefix="pi-", dir="/tmp"))
    env = {"GNUPGHOME": str(home), "PATH": os.environ["PATH"]}

    def gpg(*args):
        return subprocess.run([GPG, "--batch", *args], env=env, check=True, capture_output=True, timeout=25).stdout

    gpg("--passphrase", "", "--quick-generate-key", "moss-backup", "default", "default", "never")
    public = tmp_path / "public.asc"
    public.write_bytes(gpg("--armor", "--export", "moss-backup"))
    yield public, gpg("--armor", "--export-secret-keys", "moss-backup").decode()
    subprocess.run(["gpgconf", "--kill", "all"], env=env, check=False, timeout=20)
    shutil.rmtree(home)


def test_back_up_get_back_and_swap(pi, key):
    public, private = key
    good(pi.run("eltern", "dazu", typed=f"{MIKA}\n"))
    good(pi.run("sicherung-schluessel", str(public)))
    assert "1 Mitglieder" in good(pi.run("sichern"))
    good(pi.run("eltern", "dazu", typed=f"{JONAS}\n"))
    done = pi.run("zurueckholen", typed=private + "\n")
    assert "1 Mitglieder" in good(done)
    assert "PRIVATE" not in (pi.folder / "calls.jsonl").read_text()
    assert private.splitlines()[5] not in done.stdout + done.stderr
    [left] = [path for path in (pi.data / "daten").iterdir() if path.name not in ("moss.db", "moss.db.lock")]
    assert left.name == "zurueckgeholt.db"
    assert "Es liegt noch eine" in pi.run("zurueckholen", typed=private).stderr  # never over an old one
    assert "Getauscht" in good(pi.run("tauschen", typed="ja\n"))
    calls = [call for call in pi.calls("systemctl") if "moss.target" in call]
    assert [call[0] for call in calls if call[0] in ("stop", "start")] == ["stop", "start"]
    with sqlite3.connect(pi.data / "daten/moss.db") as conn:
        assert conn.execute("SELECT count(*) FROM member").fetchone() == (1,)
    assert len(list((pi.data / "daten").glob("moss.db.alt-*Z"))) == 1


def test_a_backup_from_the_mac_on_a_new_device(pi, key):
    public, private = key
    good(pi.run("eltern", "dazu", typed=f"{MIKA}\n"))
    good(pi.run("sicherung-schluessel", str(public)))
    good(pi.run("sichern"))
    [sealed] = pi.outbox.iterdir()
    brought = sealed.rename(pi.folder / sealed.name)
    (pi.data / "daten").rename(pi.folder / "old device")
    (pi.data / "daten").mkdir(mode=0o700)
    good(pi.run("zurueckholen", str(brought), typed=private + "\n"))
    assert not (pi.folder / "run/moss-holen").exists()
    assert "Eingesetzt" in good(pi.run("tauschen"))
    with sqlite3.connect(pi.data / "daten/moss.db") as conn:
        assert conn.execute("SELECT address FROM member").fetchall() == [(MIKA,)]


def test_a_note_that_is_no_key_brings_nothing_back(pi):
    (pi.outbox / "moss-20261224T023000Z.db.gpg").write_text("x")
    done = pi.run("zurueckholen", typed="irgendwas\n")
    assert done.returncode == 1
    assert "Das war nicht der private Schlüssel." in done.stderr
    assert not (pi.data / "daten/zurueckgeholt.db").exists()


def test_the_private_key_is_refused_as_the_public_one(pi):
    wrong = pi.folder / "wrong.asc"
    wrong.write_text("-----BEGIN PGP PRIVATE KEY BLOCK-----\n")
    assert "Das ist der PRIVATE Schlüssel" in pi.run("sicherung-schluessel", str(wrong)).stderr
    assert not (pi.folder / "etc/moss/sicherung.asc").exists()


# ---- for the parts that come later


def test_a_later_part_adds_a_command_and_a_line_of_the_overview(pi):
    folder = pi.deploy / "befehle"
    (folder / "adressen.sh").write_text('sag "drei Adressen"\n')
    (folder / "stand-zeichen.sh").write_text('sag "Zeichen: gut"\n')
    assert good(pi.run("adressen")) == "drei Adressen\n"
    assert "Zeichen: gut" in good(pi.run("stand"))
    assert pi.run("../befehle/adressen").returncode == 1
