"""The small model on the Pi: its service `deploy/pi/model.py`, with a stand-in for the package (`pi_litert`), and
`sudo mossd model`, with a folder instead of the network (`pi_world`). No model is loaded, no address is reached."""

import hashlib
import importlib.util
import json
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pytest
from pi_world import PI, ROOT, Pi

CALLER = """import socket, sys, time
caller = socket.socket(socket.AF_UNIX)
caller.settimeout(12)
for _ in range(500):
    try:
        caller.connect(sys.argv[1])
        break
    except OSError:  # not there yet
        time.sleep(0.02)
caller.sendall(sys.stdin.buffer.read())
sys.stdout.buffer.write(caller.makefile("rb").read())  # up to the end: the service closes the connection
"""


# ---- the service


class Service:
    """The real program as a process of its own, in a folder with a short name: the path of a socket has little room."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.place, self.program = folder, folder / "socket", PI / "model.py"
        (folder / "package").mkdir()
        shutil.copy(ROOT / "tests/pi_litert.py", folder / "package/litert_lm.py")
        self.place.touch()  # what a crash has left

    def start(self) -> None:
        command = [
            sys.executable,
            "-P",
            "-s",
            self.program,
            self.place,
            "none",
            self.folder,
            self.folder / "package",
        ]
        env = {"PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        self.log = (self.folder / "log").open("w+")
        self.process = subprocess.Popen(command, env=env, stdout=self.log, stderr=self.log)

    def send(self, line: bytes) -> subprocess.Popen[bytes]:
        """A caller, as a process of its own: `netguard` lets no test connect to anything by itself."""
        caller = subprocess.Popen(
            [sys.executable, "-I", "-c", CALLER, self.place], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        caller.stdin.write(line)
        caller.stdin.close()
        return caller

    def ask(self, line: bytes | None = None, **question: object) -> object:
        with self.send(line or json.dumps(question).encode() + b"\n") as caller:
            said = caller.stdout.read()
        assert said.count(b"\n") == 1
        return json.loads(said)

    def is_ready(self) -> bool:
        for _ in range(500):
            if self.ask(was="bereit") == {"bereit": True}:
                return True
            time.sleep(0.02)
        return False

    def wait_for_questions(self, number: int) -> None:
        """Until the model works on this one. The first four are its own."""
        while (self.folder / "events").read_text().count("asked") < number:
            time.sleep(0.02)

    def end(self) -> int:
        self.process.send_signal(signal.SIGINT)
        return self.process.wait(10)

    def said(self) -> str:
        return (self.folder / "log").read_text()


@pytest.fixture
def service():
    with tempfile.TemporaryDirectory(prefix="pi-", dir="/tmp") as folder:
        service = Service(Path(folder))
        yield service
        service.process.kill()
        service.process.wait(10)
        service.log.close()


def test_each_question_has_its_answer_and_no_text_is_in_the_log(service):
    (service.folder / "wait").touch()
    service.start()
    for question in ({"was": "bereit"}, {"was": "gesundheit", "text": "Mika hat Fieber"}):
        assert service.ask(**question) == {"fehler": "startet"}
    (service.folder / "wait").rename(service.folder / "waited")
    assert service.is_ready()
    today = "Mittwoch, 30.12.2026"
    for question, answer in (
        ({"was": "gesundheit", "text": "Mika hat Fieber"}, {"ja": True}),
        ({"was": "gesundheit", "text": "Der Kuchen ist fertig"}, {"ja": False}),  # nothing is left of the one before
        ({"was": "gesundheit", "text": "Mika hat Fieber"}, {"ja": True}),  # the same as the first one
        (
            {"was": "gesundheit", "text": "Alle da. Mika hat Fieber. ".join(["Der Kuchen ist fertig. " * 200] * 2)},
            {"ja": True},
        ),
        ({"was": "gesundheit", "text": "kaputt, Mika"}, {"fehler": "modell"}),
        ({"was": "gesundheit", "text": "\ud800"}, {"ja": False}),
        ({"was": "verstehen", "text": "x" * 401, "heute": today}, {"fehler": "zu lang"}),
        ({"was": "verstehen", "text": "Hallo"}, {"fehler": "frage"}),
        ({"was": "version", "text": "Hallo"}, {"fehler": "frage"}),
        ({"was": "gesundheit", "text": 7}, {"fehler": "frage"}),
        ({"was": "gesundheit", "text": "a", "mehr": "b"}, {"fehler": "frage"}),
        ({"was": "rechnen", "text": "a"}, {"fehler": "frage"}),
        ({"was": "gesundheit", "text": "a" * 40_000}, {"fehler": "zu lang"}),
    ):
        assert service.ask(**question) == answer, question
    for line in (b"\n", b"[1]\n", b"\xff\n", b"[" * 30_000 + b"\n"):
        assert service.ask(line) == {"fehler": "frage"}, line[:9]
    with service.send(b"") as silent:
        assert silent.wait(10) == 0  # nobody waits for him
    said = service.ask(was="verstehen", text="Hallo Mika", heute=today)
    assert json.loads(said["antwort"]) == {"absicht": "unklar", "zeit": None, "text": today}
    assert re.fullmatch("[0-9a-f]{64}", service.ask(was="version")["version"])
    assert service.end() == 0
    assert service.said().splitlines() == [
        "Das Modell wird geladen.",
        "Das Modell ist bereit.",
        "Eine Frage ist gescheitert: RuntimeError",
    ]


def test_the_work_for_a_caller_who_left_ends_and_the_next_one_has_his_answer(service):
    service.start()
    assert service.is_ready()
    with service.send(b'{"was": "gesundheit", "text": "lange"}\n') as first:
        service.wait_for_questions(5)
        began = time.monotonic()
        with service.send(b'{"was": "gesundheit", "text": "Mika hat Fieber"}\n') as second:
            time.sleep(0.5)
            assert second.poll() is None  # one after the other
            first.kill()
            assert json.loads(second.stdout.read()) == {"ja": True}
    assert time.monotonic() - began < 10  # by itself the first one takes 20 seconds
    assert "gescheitert" not in service.said()


def test_a_model_that_hangs_ends_the_service_once_the_caller_has_left(service):
    service.program = service.folder / "model.py"
    text = (PI / "model.py").read_text(encoding="utf-8")
    assert "\nGONE = 60.0 " in text
    service.program.write_text(text.replace("\nGONE = 60.0 ", "\nGONE = 1.0 "), encoding="utf-8")
    service.start()
    assert service.is_ready()
    with service.send(json.dumps({"was": "gesundheit", "text": "hängt"}).encode() + b"\n") as caller:
        time.sleep(2)
        assert service.process.poll() is None  # as long as he waits it goes on
        caller.kill()
    time.sleep(0.4)
    assert service.process.poll() is None  # the time counts from here
    assert service.process.wait(10) == 1
    assert service.said().splitlines()[-1] == "Das Modell hängt. Der Dienst endet und beginnt neu."


@pytest.mark.parametrize("state", ["loading", "idle", "at work"])
def test_its_end_closes_the_conversations_before_the_engine(service, state):
    """The stand-in crashes otherwise, as the real package does."""
    if state == "loading":
        (service.folder / "wait").touch()
    service.start()
    if state == "loading":
        assert service.ask(was="bereit") == {"fehler": "startet"}
        service.process.send_signal(signal.SIGINT)
        (service.folder / "wait").rename(service.folder / "waited")
    else:
        assert service.is_ready()
    if state == "at work":
        with service.send(b'{"was": "gesundheit", "text": "lange"}\n'):
            service.wait_for_questions(5)
            assert service.end() == 0
    elif state == "idle":
        assert service.end() == 0
    assert service.process.wait(10) == 0
    assert (service.folder / "events").read_text().splitlines()[-1] == "closed"


def test_a_model_that_does_not_load_ends_the_service(service):
    (service.folder / "broken").touch()
    service.start()
    assert service.process.wait(10) == 1
    assert service.said().splitlines() == ["Das Modell wird geladen.", "Das Modell läuft nicht: RuntimeError"]


def loaded():
    spec = importlib.util.spec_from_file_location("model", PI / "model.py")
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    return model


def test_its_version_is_another_one_when_it_could_answer_otherwise(tmp_path, monkeypatch):
    """moss keeps what it has said no to only for the same version."""
    model, package = loaded(), tmp_path / "paket/litert_lm"
    package.mkdir(parents=True)
    (package.parent / "litert_lm_api-1.dist-info").mkdir()
    (weights := tmp_path / "weights").write_bytes(b"1")
    seen = [model.version(weights, package), model.version(weights, package)]
    weights.write_bytes(b"12")
    seen.append(model.version(weights, package))
    (package.parent / "litert_lm_api-1.dist-info").rename(package.parent / "litert_lm_api-2.dist-info")
    seen.append(model.version(weights, package))
    monkeypatch.setattr(model.gesundheit, "SYSTEM", "anders")
    seen.append(model.version(weights, package))
    assert seen[0] == seen[1] and len({*seen}) == 4


def test_a_long_text_is_cut_where_a_sentence_ends_and_nothing_is_lost():
    model = loaded()
    letter = (
        "Liebe Eltern, am 3. Mai um 9.30 Uhr feiern wir.\nBringt Kuchen mit! " * 12 + "ohne Punkt " * 60 + "x" * 700
    )
    parts = model.pieces(letter)
    assert "".join("".join(parts).split()) == "".join(letter.split())
    assert max(map(len, parts)) <= model.LONG + model.SHORT
    assert "Liebe Eltern, am 3. Mai um 9.30 Uhr feiern wir." in parts[0]
    assert model.pieces(" \n") == []


# ---- sudo mossd model


@pytest.fixture
def pi(tmp_path):
    """A Pi with moss running, and small files instead of the real ones, with their size and checksum in the script."""
    pi = Pi(tmp_path)
    pi.set_up_done()
    (pi.folder / "runs").touch()
    (pi.folder / "model").write_text("bereit")
    (pi.folder / "free").write_text(str(5 * 1000**2))
    net = pi.folder / "net"
    net.mkdir()
    script = pi.deploy / "commands/model.sh"
    text = script.read_text(encoding="utf-8")
    names = [line.split("$ORT/")[1] for line in text.splitlines() if line.startswith(("MODELL=", "PAKET="))]
    (net / names[0]).write_bytes(b"weights " * 1000)
    with zipfile.ZipFile(net / names[1], "w") as wheel:
        wheel.writestr("litert_lm/__init__.py", "raise SystemExit('root has run it')\n")
    for name, what in zip(names, ("MODELL", "PAKET"), strict=True):
        body = (net / name).read_bytes()
        for key, value in (("BYTES", len(body)), ("SUMME", hashlib.sha256(body).hexdigest())):
            [old] = [line for line in text.splitlines() if line.startswith(f"{what}_{key}=")]
            text = text.replace(old, f"{what}_{key}={value}")
    assert text.count("sleep 5\n") == 1
    text = text.replace("sleep 5\n", "sleep 0\n")
    script.write_text(text, encoding="utf-8")
    pi.net, pi.place, pi.names = net, pi.folder / "opt/moss/modell", names
    return pi


def lies(pi) -> set[str]:
    return {path.name for path in pi.place.iterdir()} if pi.place.exists() else set()


def line_of(pi) -> str:
    [line] = [line for line in pi.run("status").stdout.splitlines() if line.startswith("Sprachmodell:")]
    return line.split(None, 1)[1]


def test_a_yes_loads_it_and_remove_takes_all_of_it_away(pi):
    assert line_of(pi) == "nicht eingerichtet: sudo mossd model"
    done = pi.run("model", typed="nein\n")
    assert (done.returncode, lies(pi), pi.calls("curl")) == (1, set(), [])
    assert "3,4 GB" in done.stdout  # said before
    done = pi.run("model", typed="ja\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert lies(pi) == {*pi.names, "paket"}
    assert (pi.place / "paket/litert_lm/__init__.py").stat().st_mode & 0o044 == 0o044  # `moss` can read it
    for call in pi.calls("curl"):
        assert call[-1].startswith("https://") and call[call.index("--proto-redir") + 1] == "=https"
    order = [call[:2] for call in pi.calls("systemctl") if call[0] in ("start", "try-restart")]
    assert order == [["start", "moss-model.service"], ["try-restart", "moss-chat.service"]]
    assert line_of(pi) == "läuft"
    script = pi.deploy / "mossd"
    script.write_text(script.read_text().replace("\nFRIST=900 ", "\nFRIST=1 "))
    (pi.folder / "model").write_text("")
    done = pi.run("model")
    assert done.returncode == 1 and "Es läuft noch nicht" in done.stderr  # what the chat cannot reach is not done
    (pi.folder / "model").write_text("bereit")
    for name in pi.names:
        (pi.place / name).write_bytes(b"broken")  # the same command repairs it
    prepared = pi.folder / "var/cache/moss-modell/half"
    prepared.parent.mkdir(parents=True)
    prepared.touch()
    done = pi.run("model", typed="ja\n")
    assert done.stdout.count("ist beschädigt und wird neu geladen") == 2 and not prepared.exists()
    assert (pi.place / pi.names[0]).read_bytes() == (pi.net / pi.names[0]).read_bytes()
    prepared.parent.mkdir(exist_ok=True)
    (pi.data / "modell/socket").touch()  # with it there the chat would wait for a model
    before = len(pi.calls("systemctl"))
    assert pi.run("model", "remove", typed="ja\n").returncode == 0
    assert not pi.place.exists() and not prepared.parent.exists() and not (pi.data / "modell/socket").exists()
    assert ["stop", "moss-model.service"] in pi.calls("systemctl")[before:]


def test_a_download_that_broke_off_goes_on_where_it_stopped(pi):
    (pi.net / pi.names[1]).rename(pi.folder / "wheel")
    pi.place.mkdir()
    shutil.copy(pi.folder / "wheel", pi.place / pi.names[1])
    (pi.folder / "cut-net").write_text("6")
    done = pi.run("model", typed="ja\n")
    assert (
        pi.place / f"{pi.names[0]}.teil"
    ).stat().st_size == 7750  # five times it went on, each time half of the rest
    assert (done.returncode, lies(pi)) == (1, {pi.names[1], f"{pi.names[0]}.teil"})
    assert "es geht dort weiter: sudo mossd model" in done.stderr
    assert line_of(pi) == "nicht fertig geladen: sudo mossd model"
    done = pi._run(["/bin/bash", "-c", f"MOSSD_GUIDE=ja {pi.deploy}/mossd model"], "")  # `setup` has asked already
    assert done.returncode == 0, done.stderr
    assert (pi.place / pi.names[0]).read_bytes() == b"weights " * 1000


def test_a_file_with_another_checksum_is_never_used(pi):
    (pi.net / pi.names[1]).write_bytes(b"x" * (pi.net / pi.names[1]).stat().st_size)
    done = pi.run("model", typed="ja\n")
    assert done.returncode == 1
    assert "nicht die Datei, die moss erwartet" in done.stderr
    assert lies(pi) == set()
    assert not [call for call in pi.calls("systemctl") if call[0] == "start"]


def test_without_room_nothing_is_loaded_and_nobody_is_asked(pi):
    (pi.folder / "free").write_text(str(1000**2))
    done = pi.run("model")
    assert (done.returncode, lies(pi)) == (1, set())
    assert "fehlt der Platz" in done.stderr and "(ja/nein)" not in done.stderr
    (pi.folder / "locked").touch()
    assert "In einem anderen Fenster läuft das gerade schon" in pi.run("model").stderr


@pytest.mark.parametrize(
    ("model", "state", "words"),
    [
        ("startet", "active", "wird gerade geladen"),
        ("arbeitet", "active", "läuft und hat gerade zu tun"),
        ("", "active", "der Chat erreicht es nicht. Noch einmal: sudo mossd model"),
        ("bereit", "inactive", "steht: sudo mossd start"),
        ("bereit", "activating", "kommt nicht hoch (activating): journalctl -u moss-model"),
    ],
)
def test_the_overview_says_whether_it_works(pi, model, state, words):
    pi.place.mkdir()
    (pi.place / pi.names[0]).touch()
    (pi.folder / "model").write_text(model)
    (pi.folder / "units.json").write_text(json.dumps({"moss-model.service": {"ActiveState": state}}))
    assert words in line_of(pi)
