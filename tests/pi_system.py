"""The services of the Pi on a real systemd, with a real encrypted data area. Only for the CI job `pi`: it changes the
whole machine. As root: python3.14 tests/pi_system.py --ci

`signal-cli` itself runs here without an account and without a network; everything after that talks to the stand-in
`pi_bridge.py`. All names, keys and texts are invented. One row after the other, each with its null control where the
wall or a setting is what makes it green; a row that fails does not stop the next one.
"""

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REPO = Path("/opt/moss/repo")
PI = Path("/opt/moss/aktuell/deploy/pi")
DATA = Path("/var/lib/moss")
IMAGE = Path("/var/lib/moss-tresor.img")
SIGNAL_DATA = DATA / "bruecke/signal-cli"
SOCKET = DATA / "chat/.config/moss/signal/socket"
SYSTEMD = Path("/etc/systemd/system")

MIKA = "0a1b2c3d-0000-4000-8000-00000000000a"
JONAS = "0a1b2c3d-0000-4000-8000-00000000000b"
PASSWORD = "tresor-kunstwort"
ACCOUNT = "0a1b2c3d000040008000000000000001"
RECOVERY = "K" * 64
CLAUDE = "sk-ant-kunstwort-0123456789"
DIGITS = "1234567890" * 6
SECRETS = {PASSWORD, ACCOUNT, RECOVERY, CLAUDE, "code-kunstwort", "google-kunstwort"}

failed: list[str] = []
begun = time.monotonic()


def say(line: str) -> None:
    print(f"[{time.monotonic() - begun:5.0f}s] {line}", flush=True)


def check(name: str, is_good: bool, detail: object = "") -> None:
    say(f"{'good  ' if is_good else 'FAILED'} {name}")
    if not is_good:
        failed.append(name)
        print(str(detail)[-3000:], flush=True)


def run(*command: str | Path, typed: str = "", seconds: float = 150) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [str(one) for one in command], input=typed, capture_output=True, text=True, check=False, timeout=seconds
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(command, 124, "", f"no end after {seconds} seconds: {exc.cmd}")


def out(*command: str | Path) -> str:
    return run(*command).stdout.strip()


def moss(*words: str, typed: str = "") -> subprocess.CompletedProcess[str]:
    return run("/usr/local/sbin/moss-dienst", *words, typed=typed)


def moss_good(name: str, *words: str, typed: str = "", says: str = "") -> str:
    done = moss(*words, typed=typed)
    check(name, done.returncode == 0 and says in done.stdout, f"{done.returncode}\n{done.stdout}\n{done.stderr}")
    return done.stdout


def show(unit: str, what: str) -> str:
    return out("systemctl", "show", "-p", what, "--value", unit)


def journal(*units: str) -> str:
    return out("journalctl", "-n", "60", "-o", "short", *(f"--unit={unit}" for unit in units))


def wait(what: Callable[[], object], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        with contextlib.suppress(OSError, ValueError):
            if what():
                return True
        time.sleep(0.5)
    return False


def ask(method: str) -> object:
    """The bridge, asked by root over its socket."""
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(10)
        connection.connect(str(SOCKET))
        connection.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}).encode() + b"\n")
        for line in connection.makefile("rb"):
            if "id" in (answer := json.loads(line)):
                return answer.get("result")
    return None


def is_up() -> bool:
    return bool(ask("version")) and show("moss-chat", "ActiveState") == "active" and "läuft" in journal("moss-chat")


@contextlib.contextmanager
def changed(unit: str, text: str) -> Iterator[None]:
    """A null control: this line against the shipped ones, for a moment."""
    path = SYSTEMD / f"{unit}.d/zzz-null.conf"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    run("systemctl", "daemon-reload")
    try:
        yield
    finally:
        path.unlink()
        run("systemctl", "daemon-reload")


class Watch(threading.Thread):
    """Looks through the command and the environment of every process for one of the invented secrets."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.seen: set[str] = set()

    def run(self) -> None:
        words = [secret.encode() for secret in SECRETS]
        while True:
            for folder in Path("/proc").glob("[0-9]*"):
                for name in ("cmdline", "environ"):
                    with contextlib.suppress(OSError):
                        text = (folder / name).read_bytes()
                        self.seen |= {f"{name}: {word.decode()}" for word in words if word in text}
            time.sleep(0.01)


# ---- the rows ----------------------------------------------------------------------------------------------------


def set_up() -> None:
    shutil.copytree(HERE, REPO, symlinks=True)
    run("chown", "-R", "root:root", REPO)
    script = REPO / "deploy/pi/einrichten.sh"
    text = script.read_text()
    assert text.count("\nGROESSE=8G\n") == 1
    script.write_text(text.replace("\nGROESSE=8G\n", "\nGROESSE=256M\n"))  # the runner has little room
    # Before anything can start: nothing of moss gets a network here.
    for prefix in ("moss-", "moss-befehl-"):
        folder = SYSTEMD / f"{prefix}.service.d"
        folder.mkdir()
        (folder / "zz-ci.conf").write_text("[Service]\nPrivateNetwork=yes\n")
    done = run("sh", script, typed=f"{PASSWORD}\n{PASSWORD}\n", seconds=300)
    check("the set-up runs through", done.returncode == 0, done.stdout + done.stderr)
    if done.returncode != 0:
        sys.exit(1)
    check("the area is open, without devices and set-uid", "nosuid" in out("findmnt", "-no", "OPTIONS", str(DATA)))
    before = out("cryptsetup", "luksUUID", str(IMAGE))
    (DATA / "daten/stays").touch()
    done = run("sh", script)
    is_same = out("cryptsetup", "luksUUID", str(IMAGE)) == before and (DATA / "daten/stays").exists()
    check("a second set-up leaves the area alone", done.returncode == 0 and is_same, done.stdout + done.stderr)
    (DATA / "daten/stays").unlink()
    check("moss does not start at boot", out("systemctl", "is-enabled", "moss.target") == "static")
    verified = run("systemd-analyze", "verify", *(path for path in SYSTEMD.glob("moss*.*") if path.is_file()))
    lines = [line for line in verified.stderr.splitlines() if "moss" in line]
    check("systemd knows every line of the units", not lines, "\n".join(lines))


def real_signal_cli() -> None:
    """The one row with the real program: no account, no network, the whole wall."""
    done = moss("konto-uebernehmen", typed=f"{ACCOUNT}\n{RECOVERY}\n")
    say(f"signal-cli without a network: {done.returncode} {done.stdout.strip()} {done.stderr.strip()[-600:]}")
    found = sorted(str(path.relative_to(DATA)) for path in SIGNAL_DATA.rglob("*"))
    say(f"it has written: {found}")
    check("signal-cli keeps its data in `bruecke`", SIGNAL_DATA.is_dir())
    others = [path for path in DATA.rglob("*signal-cli*") if not path.is_relative_to(DATA / "bruecke")]
    others += [path for home in ("/root", "/home") for path in Path(home).glob("**/.local/share/signal-cli")]
    check("and nowhere else", not others, others)
    SIGNAL_DATA.rename(DATA / "bruecke/first")
    env = "\n".join(line for line in (PI / "units/moss-bruecke.service").read_text().splitlines() if "XDG" not in line)
    unit = PI / "units/moss-bruecke.service"
    shipped = unit.read_text()
    unit.write_text(env + "\n")
    moss("konto-uebernehmen", typed=f"{ACCOUNT}\n{RECOVERY}\n")
    check("null: without XDG_DATA_HOME nothing lands there", not SIGNAL_DATA.exists())
    unit.write_text(shipped)

    run("systemctl", "start", "moss-bruecke")
    check("signal-cli answers behind the wall", wait(lambda: ask("version"), 60), journal("moss-bruecke"))
    with contextlib.suppress(OSError):
        say(f"its accounts: {ask('listAccounts')}, memory {show('moss-bruecke', 'MemoryPeak')}")
    condition = run("systemctl", "start", "moss-wache")
    check(
        "the watch understands its answer and restarts it",
        condition.returncode == 0 and "Stopp" in journal("moss-bruecke"),
        journal("moss-bruecke", "moss-wache"),
    )
    run("systemctl", "stop", "moss-bruecke")


def stand_in() -> None:
    link = Path("/opt/moss/signal-cli")
    program = Path("/opt/moss/attrappe")
    program.write_text(f'#!/bin/sh\nexec {sys.executable} {REPO}/tests/pi_bridge.py "$@"\n')
    program.chmod(0o755)
    link.unlink()
    link.symlink_to(program)


def commands(keys: Path) -> None:
    moss_good(
        "konto-neu", "konto-neu", typed=f"{'ja' + chr(10) if SIGNAL_DATA.exists() else ''}{ACCOUNT}\n{RECOVERY}\n"
    )
    envelope = {"envelope": {"sourceUuid": MIKA, "dataMessage": {"message": "code-kunstwort"}}}
    (SIGNAL_DATA / "inbox.jsonl").write_text(json.dumps(envelope))
    (SIGNAL_DATA / "inbox.jsonl").chmod(0o644)
    moss_good("kennung", "kennung", typed="code-kunstwort\n", says=MIKA)
    moss_good("eltern dazu", "eltern", "dazu", typed=f"{MIKA}\n", says="member 1")
    moss_good("eltern dazu, the second", "eltern", "dazu", typed=f"{JONAS}\n", says="member 2")
    moss_good("eltern umziehen", "eltern", "umziehen", "1", "2", says="swapped")
    moss_good("eltern umziehen, back", "eltern", "umziehen", "1", "2", says="swapped")
    moss_good("eltern aus", "eltern", "aus", "2", says="disabled")
    moss_good("claude-schluessel", "claude-schluessel", typed=f"{CLAUDE}\n")
    brought = keys / "brought.json"
    brought.write_text('{"installed": {"client_id": "x", "client_secret": "google-kunstwort"}}')
    moss_good("claude-freigabe", "claude-freigabe", str(brought))
    moss_good("google-datei", "google-datei", str(brought))
    for path in ("chat/.config/moss/claude.env", "kalender/.config/moss/google-client.json"):
        info = (DATA / path).stat()
        check(
            f"{path} is private", (info.st_mode & 0o777, info.st_uid) == (0o600, DATA.joinpath("daten").stat().st_uid)
        )
    moss_good("kalender lesen", "kalender", "lesen", says="Noch ist kein Kalender erlaubt.")
    done = moss("kalender", "zeigen")
    check("kalender zeigen", "nicht bei Google angemeldet" in done.stderr, done.stderr)


def backup(keys: Path) -> str:
    """While moss stands still. Returns the private key."""
    env = {"GNUPGHOME": str(keys), "PATH": os.environ["PATH"]}

    def gpg(*args: str) -> str:
        command = ["gpg", "--batch", *args]
        return subprocess.run(command, env=env, check=True, capture_output=True, text=True, timeout=60).stdout

    gpg("--passphrase", "", "--quick-generate-key", "moss-backup", "default", "default", "never")
    (keys / "public.asc").write_text(gpg("--armor", "--export", "moss-backup"))
    private = gpg("--armor", "--export-secret-keys", "moss-backup")
    SECRETS.add(private.splitlines()[5])
    moss_good("sicherung-schluessel", "sicherung-schluessel", str(keys / "public.asc"))
    done = run("systemctl", "start", "moss-sicherung")
    check("a backup while moss stands still", done.returncode == 0, journal("moss-sicherung"))
    read_only = f"[Service]\nBindPaths=\nBindPaths=/var/lib/moss-ausgang\nBindReadOnlyPaths={DATA}/daten\n"
    with changed("moss-sicherung.service", read_only):
        check("null: with `daten` read-only it fails", run("systemctl", "start", "moss-sicherung").returncode != 0)
    run("systemctl", "reset-failed", "moss-sicherung")
    time.sleep(1)  # each backup has its second as a name
    moss_good("sichern", "sichern", says="Gesichert")
    return private


def start() -> None:
    moss_good("start", "start", says="moss startet")
    check("bridge and chat are there", wait(is_up, 60), journal("moss-bruecke", "moss-chat"))
    check("the limit for memory", show("moss-chat", "MemoryMax") == str(512 << 20))
    print(moss_good("stand", "stand", says="offen"))


def wall() -> None:
    look = ("bash", PI / "pruefen.sh")
    done = run(*look)
    print(done.stdout)
    check("the wall holds", done.returncode == 0, done.stderr)
    for line in ("TemporaryFileSystem=", "PrivatePIDs=no", "ProtectSystem=no", "ProtectHome=no"):
        with changed("moss-.service", f"[Service]\n{line}\n"):
            red = run(*look)
        check(f"null: {line} is seen", red.returncode != 0 and "FEHLER" in red.stdout, red.stdout + red.stderr)
    with changed("moss-chat.service", f"[Service]\nBindPaths={DATA}/kalender\n"):
        run("systemctl", "restart", "moss-chat")
        wait(is_up, 40)
        red = run(*look)
    check("null: a foreign folder in the running chat is seen", "FEHLER  chat, der laufende" in red.stdout, red.stdout)
    run("systemctl", "restart", "moss-chat")


def crash() -> None:
    old = show("moss-bruecke", "MainPID"), show("moss-chat", "MainPID")
    run("systemctl", "kill", "--signal=KILL", "moss-bruecke", "moss-chat")
    check("the old socket is still there", SOCKET.exists())

    def is_back() -> bool:
        new = show("moss-bruecke", "MainPID"), show("moss-chat", "MainPID")
        return "0" not in new and not set(new) & set(old) and is_up()

    check("both are back after a hard end", wait(is_back, 100), journal("moss-bruecke", "moss-chat"))
    with changed("moss-bruecke.service", "[Service]\nExecStartPre=\nRestartSec=1\n"):
        run("systemctl", "kill", "--signal=KILL", "moss-bruecke")
        time.sleep(3)
        check("null: with the old socket left there it does not come up", not wait(lambda: ask("version"), 8))
    run("systemctl", "restart", "moss-bruecke")
    check("and with the shipped unit it does", wait(lambda: ask("version"), 20))


def account_watch() -> None:
    fast = "[Timer]\nOnCalendar=\nOnCalendar=*:*:0/10\nAccuracySec=1s\n"
    (SIGNAL_DATA / "no-net").touch()
    run("systemctl", "stop", "moss-wache.timer")
    run("systemctl", "restart", "moss-bruecke")
    wait(lambda: ask("version"), 20)
    (SIGNAL_DATA / "no-net").unlink()
    time.sleep(12)
    check("null: without the watch the account stays away", ask("listAccounts") == [])
    with changed("moss-wache.timer", fast):
        run("systemctl", "start", "moss-wache.timer")
        check("with it the account is back", wait(lambda: ask("listAccounts"), 40), journal("moss-wache"))
        pid = show("moss-bruecke", "MainPID")
        time.sleep(22)
        check("a bridge with an account is left alone", show("moss-bruecke", "MainPID") == pid)
        with changed("moss-wache.service", "[Service]\nExecCondition=\nExecCondition=/usr/bin/true\n"):
            check("null: a watch that always acts", wait(lambda: show("moss-bruecke", "MainPID") != pid, 30))
        run("systemctl", "stop", "moss-wache.timer")
    run("systemctl", "restart", "moss-wache.timer")
    wait(lambda: ask("version"), 40)


def safety_number() -> None:
    path = SIGNAL_DATA / "identities.json"
    path.write_text(json.dumps({MIKA: ["UNTRUSTED", DIGITS]}))
    shutil.chown(path, "moss", "moss")
    done = moss("sicherheitsnummer", typed=f"ja\n\n{DIGITS.replace('7', '8', 1)}\n")
    is_off = show("moss-bruecke", "ActiveState") == "inactive"
    is_open = "UNTRUSTED" in path.read_text()
    check("one wrong digit: nothing accepted, bridge off", done.returncode == 1 and is_off and is_open, done.stderr)
    moss_good("start again", "start")
    check("`start` brings the bridge back", wait(lambda: ask("version"), 40), journal("moss-bruecke"))
    moss_good("sicherheitsnummer", "sicherheitsnummer", typed=f"ja\n\n{DIGITS}\n", says="Angenommen")
    check("the bridge runs again by itself", wait(lambda: ask("version"), 40), journal("moss-bruecke"))


def restore(private: str) -> None:
    moss_good("zurueckholen", "zurueckholen", typed=private + "\n", says="2 Mitglieder")
    check("the private key is gone", not Path("/run/moss-schluessel").exists())
    moss_good("tauschen", "tauschen", typed="ja\n", says="Getauscht")
    check("moss runs again after the swap", wait(is_up, 60), journal("moss-chat"))


def stop() -> None:
    fifo = DATA / "kalender/fifo"
    os.mkfifo(fifo)
    fifo.chmod(0o644)
    python = "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14 -P -s"
    hangs = (
        f"[Service]\nExecStart=\nExecStart={python} -m moss.calendar --db {DATA}/daten/moss.db --file {fifo} --show\n"
    )
    timers = ("moss-kalender.timer", "moss-sicherung.timer", "moss-wache.timer")
    for more, name in (("", "a hanging run of the calendar stops at once"), ("KillSignal=SIGTERM\n", "null: SIGTERM")):
        with changed("moss-kalender.service", hangs + more):
            run("systemctl", "reset-failed", "moss-kalender")
            run("systemctl", "start", "--no-block", "moss-kalender")
            wait(lambda: show("moss-kalender", "ActiveState") == "activating", 10)
            time.sleep(2)
            run("systemctl", "stop", "moss-kalender")
            result = show("moss-kalender", "Result")
        check(f"{name} ({result})", (result == "success") != bool(more), journal("moss-kalender"))
    run("systemctl", "reset-failed", "moss-kalender")

    with changed("moss-kalender.service", hangs):
        run("systemctl", "start", "--no-block", "moss-kalender")
        time.sleep(2)
        at = time.monotonic()
        moss_good("stopp", "stopp", says="moss steht.")
        took = time.monotonic() - at
        check(f"stopp ends in time ({took:.0f} s)", took < 100)
    units = ("moss-bruecke", "moss-chat", "moss-kalender", *timers)
    states = {unit: show(unit, "ActiveState") for unit in units}
    check("everything stands still, the timers too", set(states.values()) <= {"inactive", "failed"}, states)
    for unit in timers[:2]:
        run("systemctl", "start", "moss.target")
        if unit == timers[1]:  # the null control: this one no longer belongs to the target
            path = SYSTEMD / unit
            path.write_text(path.read_text().replace("PartOf=moss.target\n", ""))
            run("systemctl", "daemon-reload")
        run("systemctl", "stop", "moss.target")
        time.sleep(2)
        state = show(unit, "ActiveState")
        label = "the target takes its timers with it" if unit == timers[0] else "null: without PartOf a timer goes on"
        check(label, state == ("inactive" if unit == timers[0] else "active"), state)
    shutil.copy(PI / "units" / timers[1], SYSTEMD / timers[1])
    run("systemctl", "daemon-reload")
    moss("stopp")


def power_cut() -> None:
    """What a restart leaves: nothing runs, the area is shut."""
    done = run("umount", str(DATA))
    for name in ("moss-neu", "moss"):
        if Path("/dev/mapper", name).exists():
            run("cryptsetup", "close", name)
    check("the area can be shut", done.returncode == 0 and not any(DATA.iterdir()), done.stderr)
    done = moss("start")
    check("start refuses", done.returncode == 1 and "oeffnen" in done.stderr, done.stderr)
    done = run("systemctl", "start", "moss-chat")
    check("so does the service itself", done.returncode != 0 and show("moss-chat", "AssertResult") == "no", done.stderr)
    done = moss("oeffnen", typed="falsch\n")
    sentence = "Das Passwort stimmt nicht. Nichts wurde gestartet."
    check("a wrong password", done.returncode == 1 and sentence in done.stderr, done.stderr)
    check(
        "nothing runs and nothing is written",
        show("moss.target", "ActiveState") != "active" and not any(DATA.iterdir()),
    )
    moss_good("oeffnen", "oeffnen", typed=f"{PASSWORD}\n", says="moss startet")
    check("everything is back", wait(is_up, 60), journal("moss-bruecke", "moss-chat"))


def sign_of_life() -> None:
    path = DATA / "leben/moss"
    old = path.read_text() if path.exists() else "0"
    is_new = wait(lambda: path.exists() and int(path.read_text()) > int(old), 240)
    check("moss gives a sign of life", is_new, journal("moss-chat"))
    check("`stand` shows it", bool(re.search("letztes Zeichen: +vor [0-3] Minuten", moss("stand").stdout)))


def secrets(watch: Watch) -> None:
    check("no secret in a command or an environment", not watch.seen, watch.seen)
    log = run("journalctl", "-o", "cat").stdout
    check("no secret and no identifier in the log", not [word for word in {*SECRETS, MIKA, JONAS} if word in log])
    check("the log has something of moss", "Der Chat über Signal läuft" in log)
    planted = subprocess.Popen(["sleep", "3"], env={"PLANTED": CLAUDE})
    check("null: a planted secret is seen", wait(lambda: watch.seen, 3))
    planted.wait()


def main() -> int:
    if sys.argv[1:] != ["--ci"]:
        sys.exit("This changes the whole machine. Only for CI.")
    set_up()
    watch = Watch()
    watch.start()
    keys = Path(tempfile.mkdtemp(prefix="pi-", dir="/dev/shm"))
    real_signal_cli()
    stand_in()
    commands(keys)
    private = backup(keys)
    start()
    wall()
    crash()
    account_watch()
    safety_number()
    restore(private)
    stop()
    power_cut()
    sign_of_life()
    secrets(watch)
    say(f"{len(failed)} failed: {failed}" if failed else "all good")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
