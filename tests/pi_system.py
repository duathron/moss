"""The services of the Pi on a real systemd, with a real encrypted data area. Only for the CI job `pi`: it changes the
whole machine. As root: python3.14 tests/pi_system.py --ci

`signal-cli` itself runs here without an account and without a network; everything after that talks to the stand-in
`pi_bridge.py`. All names, keys and texts are invented. One row after the other, each with its null control where the
wall or a setting is what makes it green. A row that fails does not stop the next one, unless that one needs it; each
failure comes with the journal of moss since its row began, and all of them are listed at the end.
"""

import contextlib
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REPO = Path("/opt/moss/repo")
PI = Path("/opt/moss/aktuell/deploy/pi")
DATA = Path("/var/lib/moss")
IMAGE = Path("/var/lib/moss-tresor.img")
SIGNAL_DATA = DATA / "bruecke/signal-cli"
SOCKET = DATA / "signal/socket"
SYSTEMD = Path("/etc/systemd/system")

MIKA = "0a1b2c3d-0000-4000-8000-00000000000a"
JONAS = "0a1b2c3d-0000-4000-8000-00000000000b"
STRANGER = "0a1b2c3d-0000-4000-8000-0000000000ff"
PASSWORD = "tresor-kunstwort"
ACCOUNT = "0a1b2c3d000040008000000000000001"
RECOVERY = "K" * 64
CLAUDE = "sk-ant-kunstwort-0123456789"
DIGITS = "1234567890" * 6
SECRETS = {PASSWORD, ACCOUNT, RECOVERY, CLAUDE, "code-kunstwort", "google-kunstwort"}

ROWS_END = 640  # seconds; the job has 15 minutes, and the list at the end must still come

failed: list[str] = []
skipped: list[str] = []
begun = time.monotonic()
row_begun = time.time()


def say(line: str) -> None:
    print(f"[{time.monotonic() - begun:5.0f}s] {line}", flush=True)


def check(name: str, is_good: bool, detail: object = "") -> None:
    say(f"{'good  ' if is_good else 'FAILED'} {name}")
    if not is_good:
        failed.append(name)
        print(str(detail)[-6000:], flush=True)
        since = f"--since=@{int(row_begun)}"
        print("--- journal of moss\n" + out("journalctl", "-q", "-n", "40", since, "--unit=moss*"), flush=True)
        denied = out("journalctl", "-q", "-k", "-n", "10", since, "--grep=apparmor=.DENIED")
        print(f"--- AppArmor\n{denied}\n---" if denied else "---", flush=True)


def attempt[T](row: Callable[..., T], *args: object, is_possible: bool = True) -> T | None:
    """One row. What goes wrong in it ends this row, not the run."""
    global row_begun
    row_begun = time.time()
    if not is_possible or time.monotonic() - begun > ROWS_END:
        say(f"SKIPPED {row.__name__}: {'no time left' if is_possible else 'it needs a row that failed'}")
        skipped.append(row.__name__)
        return None
    say(f"== {row.__name__}")
    try:
        return row(*args)
    except Exception:
        check(f"{row.__name__} comes to its end", False, traceback.format_exc())
        return None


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


def step(service: str, shell: str) -> subprocess.CompletedProcess[str]:
    """A shell in the place of this service, behind its wall, as `moss-dienst` starts its steps."""
    return run("bash", "-c", '. "$1"; als "$2" -- /bin/sh -c "$3"', "x", PI / "moss-dienst", service, shell)


def inside(service: str, *command: str) -> str:
    """What the running service itself sees."""
    user = pwd.getpwnam("moss")
    ids = (f"--setuid={user.pw_uid}", f"--setgid={user.pw_gid}")
    return out("nsenter", f"--target={show(service, 'MainPID')}", "--mount", "--pid", *ids, "--", *command)


def says(who: str, message: str) -> None:
    """A message lies at Signal. Whoever asks first gets it."""
    path = SIGNAL_DATA / "inbox.jsonl"
    path.write_text(json.dumps({"envelope": {"sourceUuid": who, "dataMessage": {"message": message}}}))
    shutil.chown(path, "moss", "moss")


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
    """The bridge answers, and the chat that runs now has said so itself: `active` it is before its first line."""
    if show("moss-chat", "ActiveState") != "active":
        return False
    said = out("journalctl", "-q", "-o", "cat", f"_SYSTEMD_INVOCATION_ID={show('moss-chat', 'InvocationID')}")
    return "Der Chat über Signal läuft" in said and bool(ask("version"))


def comes_up() -> bool:
    """For the rows that need a running moss, whatever the row before has left."""
    if not wait(is_up, 5):
        moss("start")
    return wait(is_up, 45)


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
        while True:
            words = [secret.encode() for secret in list(SECRETS)]  # the private key comes later
            for folder in Path("/proc").glob("[0-9]*"):
                for name in ("cmdline", "environ"):
                    with contextlib.suppress(OSError):
                        text = (folder / name).read_bytes()
                        self.seen |= {f"{name}: {word.decode()}" for word in words if word in text}
            time.sleep(0.01)


# ---- the rows ----------------------------------------------------------------------------------------------------


def quiet_machine() -> None:
    """What the runner has and the Pi has not: it would get in the way of apt."""
    os.environ["NEEDRESTART_SUSPEND"] = "1"  # else it restarts services of the runner after each package
    run("systemctl", "stop", "apt-daily.timer", "apt-daily-upgrade.timer", "apt-daily.service")
    if not Path("/usr/sbin/sshd").exists():  # on the Pi it is there from the start
        run("apt-get", "-q", "-y", "install", "openssh-server")
    for name in ("systemd", "cryptsetup-bin", "chrony", "needrestart", "openssh-server"):
        say(f"{name}: {out('dpkg-query', '-W', '-f=${Version} ${db:Status-Status}', name) or 'not there'}")
    say(f"kernel: {out('uname', '-r')}, /proc/cmdline: {Path('/proc/cmdline').read_text().strip()}")
    say(f"controllers: {Path('/sys/fs/cgroup/cgroup.controllers').read_text().strip()}")
    say(f"apt.conf.d: {sorted(os.listdir('/etc/apt/apt.conf.d'))}")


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
    if done.returncode != 0:  # once more, past the step that failed: what else would have?
        script.write_text(script.read_text().replace("\nset -eu\n", "\nset -u\n"))
        done = run("sh", script, typed=f"{PASSWORD}\n{PASSWORD}\n", seconds=300)
        print(f"--- once more without `set -e`: {done.returncode}\n{(done.stdout + done.stderr)[-6000:]}", flush=True)
    if not (os.path.ismount(DATA) and (PI / "moss-dienst").exists()):
        return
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


def system() -> None:
    config = out("apt-config", "dump")
    for line in (
        'APT::Periodic::Unattended-Upgrade "1";',
        'Unattended-Upgrade::Automatic-Reboot "false";',
        'Unattended-Upgrade::Origins-Pattern:: "origin=Raspberry Pi Foundation,codename=${distro_codename}";',
    ):
        check(f"apt has {line}", line in config, "\n".join(one for one in config.splitlines() if "nattended" in one))


def clock() -> None:
    """The services wait for `time-sync.target`, and that waits for this unit. At boot on the Pi; here by hand."""
    unit = "systemd-time-wait-sync"
    check("the wait for the clock is switched on", out("systemctl", "is-enabled", unit) == "enabled")
    check(
        "timesyncd sets the clock", show("systemd-timesyncd", "ActiveState") == "active", journal("systemd-timesyncd")
    )
    run("systemctl", "start", "--no-block", unit)
    is_set = wait(lambda: show(unit, "ActiveState") == "active", 20)
    say(f"set by the network of the runner: {is_set}")
    if not is_set:  # the runner may let no NTP through. This file is how timesyncd says that the clock is set.
        flag = Path("/run/systemd/timesync/synchronized")
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        is_set = wait(lambda: show(unit, "ActiveState") == "active", 20)
    check("the wait ends when the clock is set", is_set, journal(unit, "systemd-timesyncd"))
    if not is_set:
        run("systemctl", "stop", unit)  # else every later start hangs on it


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
    look = run("bash", PI / "pruefen.sh")
    check("the wall holds with the real program", look.returncode == 0, look.stdout + look.stderr)
    if SIGNAL_DATA.exists():
        SIGNAL_DATA.rename(DATA / "bruecke/first")
    # Without the variable it asks the system for the home of the user, not HOME. Behind the wall nobody can write
    # there, so the null control opens that place: else "nothing in `bruecke`" could mean that it did nothing at all.
    elsewhere = DATA / "bruecke/elsewhere"
    elsewhere.mkdir()
    shutil.chown(elsewhere, "moss", "moss")
    unit = PI / "units/moss-bruecke.service"
    shipped = unit.read_text()
    assert shipped.count(f"Environment=XDG_DATA_HOME={DATA}/bruecke\n") == 1
    unit.write_text(
        shipped.replace(f"Environment=XDG_DATA_HOME={DATA}/bruecke\n", f"BindPaths={elsewhere}:{DATA}/.local\n")
    )
    done = moss("konto-uebernehmen", typed=f"{ACCOUNT}\n{RECOVERY}\n")
    unit.write_text(shipped)
    found = sorted(str(path.relative_to(DATA)) for path in (DATA / "bruecke").rglob("*signal-cli*"))
    is_elsewhere = (elsewhere / "share/signal-cli").is_dir() and not SIGNAL_DATA.exists()
    check("null: without XDG_DATA_HOME it lies elsewhere", is_elsewhere, f"{found}\n{done.stderr[:3000]}")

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
    wait(lambda: ask("version"), 60)  # stopped in its first second it does not hear the stop and takes all 90
    at = time.monotonic()
    run("systemctl", "stop", "moss-bruecke")
    say(f"signal-cli without an account stops in {time.monotonic() - at:.0f} s")


def overview(name: str) -> str:
    lines = moss("stand").stdout.splitlines()
    return next((line for line in lines if line.startswith(f"{name}:")), "\n".join(lines))


def stand_in() -> None:
    link = Path("/opt/moss/signal-cli")
    program = Path("/opt/moss/attrappe")
    program.write_text(f'#!/bin/sh\nexec {sys.executable} {REPO}/tests/pi_bridge.py "$@"\n')
    program.chmod(0o755)
    link.unlink()
    link.symlink_to(program)


def account() -> None:
    moss_good(
        "konto-neu", "konto-neu", typed=f"{'ja' + chr(10) if SIGNAL_DATA.exists() else ''}{ACCOUNT}\n{RECOVERY}\n"
    )
    says(MIKA, "code-kunstwort")
    moss_good("kennung", "kennung", typed="code-kunstwort\n", says=MIKA)


def commands(keys: Path) -> None:
    moss_good("eltern dazu", "eltern", "dazu", typed=f"{MIKA}\n", says="member 1")
    moss_good("eltern dazu, the second", "eltern", "dazu", typed=f"{JONAS}\n", says="member 2")
    moss_good("eltern umziehen", "eltern", "umziehen", "1", "2", says="swapped")
    moss_good("eltern umziehen, back", "eltern", "umziehen", "1", "2", says="swapped")
    moss_good("eltern aus", "eltern", "aus", "2", says="disabled")
    moss_good("claude-schluessel", "claude-schluessel", typed=f"{CLAUDE}\n")
    brought = keys / "brought.json"
    brought.write_text('{"installed": {"client_id": "x", "client_secret": "google-kunstwort"}}')
    release = keys / "release.json"
    release.write_text("{}")
    moss_good("claude-freigabe", "claude-freigabe", str(release))
    moss_good("google-datei", "google-datei", str(brought))
    for path in ("chat/.config/moss/claude.env", "kalender/.config/moss/google-client.json"):
        info = (DATA / path).stat()
        check(
            f"{path} is private", (info.st_mode & 0o777, info.st_uid) == (0o600, DATA.joinpath("daten").stat().st_uid)
        )
    moss_good("kalender lesen", "kalender", "lesen", says="Noch ist kein Kalender erlaubt.")
    done = moss("kalender", "zeigen")
    check("kalender zeigen", "nicht bei Google angemeldet" in done.stderr, done.stderr)


# An empty `BindPaths=` takes the lines with `BindReadOnlyPaths` along: without this one no program is there any more.
BREW = "BindReadOnlyPaths=/home/linuxbrew/.linuxbrew\n"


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
    # The null control first: a backup leaves the side files of SQLite there, and with them the next one could read.
    read_only = f"[Service]\nBindPaths=\n{BREW}BindPaths=/var/lib/moss-ausgang\nBindReadOnlyPaths={DATA}/daten\n"
    with changed("moss-sicherung.service", read_only):
        done = run("systemctl", "start", "moss-sicherung")
        said = journal("moss-sicherung")
        is_reason = done.returncode != 0 and "Die Datenbank ist nicht in Ordnung" in said
        check("null: with `daten` read-only it fails", is_reason, f"{os.listdir(DATA / 'daten')}\n{said}")
    run("systemctl", "reset-failed", "moss-sicherung")
    done = run("systemctl", "start", "moss-sicherung")
    check("a backup while moss stands still", done.returncode == 0, journal("moss-sicherung"))
    time.sleep(1)  # each backup has its second as a name
    moss_good("sichern", "sichern", says="Gesichert")
    return private


def fetch() -> None:
    """The Mac fetches the backups: a real sshd, and the script of the Mac as it is, in a home of its own."""
    home = Path(tempfile.mkdtemp(prefix="mac-", dir="/tmp"))
    icloud = home / "Library/Mobile Documents/com~apple~CloudDocs"
    own = home / "Library/Application Support/moss"
    for folder in (icloud, own, home / ".ssh"):
        folder.mkdir(parents=True)
    key = home / ".ssh/moss-abholen"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    run("systemctl", "start", "ssh.service")
    moss_good("abholen-schluessel", "abholen-schluessel", f"{key}.pub", says="Abgelegt")

    def ssh(*words: str) -> subprocess.CompletedProcess[str]:
        known = ("-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={home}/.ssh/known_hosts")
        options = ("-F", "/dev/null", "-i", key, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", *known)
        return run("ssh", *options, *words, seconds=20)

    host = "moss-abholen@127.0.0.1"

    def ways_in() -> dict[str, bool]:
        """What the key must not be able to do, and whether it can."""
        return {
            "a command": "uid=" in ssh(host, "id").stdout,
            "a file outside": "root:" in ssh(host, "cat /etc/passwd").stdout,
            "sftp": "Connected" in run("sftp", "-F", "/dev/null", "-i", key, "-o", "BatchMode=yes", "-o",
                f"UserKnownHostsFile={home}/.ssh/known_hosts", host, typed="bye\n", seconds=20).stderr,
            "a terminal": "/dev/" in ssh("-tt", host, "tty").stdout,
            "forwarding": "SSH-2.0" in ssh("-W", "127.0.0.1:22", host).stdout,
        }  # fmt: skip

    ways = ways_in()
    check("the key opens nothing", not any(ways.values()), ways)
    owner = ssh("root@127.0.0.1", "id")
    check("nobody else is let in with it", owner.returncode == 255 and "uid=" not in owner.stdout, owner.stdout)
    path = Path("/etc/ssh/moss-abholen.keys")
    line = path.read_text()
    path.write_text(line[line.index("ssh-ed25519") :])
    ways = ways_in()
    check("null: without `restrict` and `command` it opens all of it", all(ways.values()), ways)
    path.write_text(line)

    def sees() -> str:
        return out("runuser", "-u", "moss-abholen", "--", "find", str(DATA), "-mindepth", "2")

    check("its user sees nothing of the data", not sees(), sees())
    (DATA / "daten").chmod(0o755)
    check("null: with 0755 it does", "moss.db" in sees())
    (DATA / "daten").chmod(0o700)

    outbox = Path("/var/lib/moss-ausgang")
    modes = {path.name: oct(path.stat().st_mode & 0o7777) for path in (outbox, *outbox.iterdir())}
    check(
        "the timer's backup can be handed over", modes["moss-ausgang"] == "0o2750" and "0o640" in modes.values(), modes
    )
    shutil.copy(HERE / "deploy/mac/holen.sh", own / "holen.sh")
    (own / "pi").write_text("127.0.0.1\n")
    mac = ("env", "-i", f"HOME={home}", "/bin/sh", own / "holen.sh")
    done = run(*mac)
    there = {path.name: path.read_bytes() for path in (icloud / "moss-sicherung").glob("*")}
    is_same = bool(there) and all((outbox / name).read_bytes() == data for name, data in there.items())
    check("the Mac has fetched it", done.returncode == 0 and is_same, done.stdout + done.stderr)
    check("the Pi has heard it", "am Mac angekommen: vor 0 Minuten" in moss("stand").stdout, moss("stand").stdout)
    known = home / ".ssh/known_hosts"
    pinned = known.read_text()
    other = Path(f"{key}.pub").read_text().split()  # any other key: the Pi was set up anew, or it is not the Pi
    for text in (f"127.0.0.1 {other[0]} {other[1]}\n", ""):
        known.write_text(text)
        done = run(*mac)
        is_refused = done.returncode == 1 and "weist sich anders aus" in done.stdout and known.read_text() == text
        check("another key of the Pi: one sentence, not accepted", is_refused, done.stdout + done.stderr)
    known.write_text(pinned)
    script = own / "holen.sh"
    script.write_text(script.read_text().replace("MAX_ZEIT=1800 ", "MAX_ZEIT=4 "))
    gives = (PI / "abholen.sh").read_text()
    (PI / "abholen.sh").write_text("while printf x; do sleep 1; done\n")
    done = run(*mac, seconds=30)
    (PI / "abholen.sh").write_text(gives)
    check("a Pi that never ends is left", "viel zu langsam" in done.stdout, done.stdout + done.stderr)
    path.write_text(line.replace("ssh-ed25519 ", "ssh-ed25519 AAAA"))
    done = run(*mac)
    check("without its key: one sentence", "Sein Schlüssel fehlt dort" in done.stdout, done.stdout + done.stderr)
    path.write_text(line)

    config = Path("/etc/ssh/sshd_config.d/00-moss-abholen.conf")
    shipped = PI / "sshd-moss.conf"
    good = shipped.read_text()
    shipped.write_text(good + "    NoSuchWord yes\n")
    done = run("sh", PI / "einrichten.d/20-abholen.sh")
    shipped.write_text(good)
    is_kept = config.read_text() == good and run("/usr/sbin/sshd", "-t").returncode == 0
    check("lines that sshd refuses: the old ones stay", done.returncode == 1 and is_kept, done.stdout + done.stderr)
    check("and sshd still answers", run(*mac).returncode == 0, journal("ssh"))

    script = PI / "einrichten.d/20-abholen.sh"
    shut = home / "shut"  # as the owner's home folder can be: `moss` may not enter it
    shut.mkdir(mode=0o700)
    shutil.chown(shut, "nobody")
    done = run("sh", "-c", 'cd "$1" && sh "$2"', "x", shut, script)
    check("the set-up step runs from a folder that is shut", done.returncode == 0, done.stdout + done.stderr)
    text = script.read_text()
    assert text.count("\ncd / #") == 1
    script.write_text(text.replace("\ncd / #", "\n#"))
    done = run("sh", "-c", 'cd "$1" && sh "$2"', "x", shut, script)
    script.write_text(text)
    check("null: without `cd /` it stops half way", done.returncode != 0, done.stdout + done.stderr)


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
        is_seen = red.returncode != 0 and "FEHLER" in red.stdout and "kein Blick" not in red.stdout
        check(f"null: {line} is seen", is_seen, red.stdout + red.stderr)
    for line, name in ((f"BindPaths={DATA}/kalender", "a foreign folder"), ("InaccessiblePaths=", "the backups")):
        with changed("moss-chat.service", f"[Service]\n{line}\n"):
            run("systemctl", "restart", "moss-chat")
            wait(is_up, 40)
            red = run(*look)
        check(f"null: {name} in the running chat is seen", "FEHLER  chat, der laufende" in red.stdout, red.stdout)
    run("systemctl", "restart", "moss-chat")
    wait(is_up, 40)


def socket_folder() -> None:
    """A chat that somebody has taken over puts a link to the folder of the calendar where the socket folder was.
    The chat itself runs on: started anew it would fail at its own link."""
    place = DATA / "chat/.config/moss/signal"
    place.rename(place.with_name("was"))
    place.symlink_to(DATA / "kalender/.config/moss")
    old = f"[Service]\nBindPaths=\n{BREW}BindPaths={DATA}/bruecke\nBindPaths={place}\n"
    try:
        run("systemctl", "restart", "moss-bruecke")
        check("the bridge runs all the same", wait(lambda: ask("version"), 20), journal("moss-bruecke"))
        seen = inside("moss-bruecke", "ls", str(place))
        check("the bridge does not follow a link of the chat", "socket" in seen and "google" not in seen, seen)
        with changed("moss-bruecke.service", old):
            run("systemctl", "restart", "moss-bruecke")
            is_there = wait(lambda: "google-client.json" in inside("moss-bruecke", "ls", str(place)), 10)
            check("null: with the folder inside `chat` it does", is_there, journal("moss-bruecke"))
    finally:
        place.unlink()
        place.with_name("was").rename(place)
        (DATA / "kalender/.config/moss/socket").unlink(missing_ok=True)
        run("systemctl", "restart", "moss-bruecke")
        wait(lambda: ask("version"), 20)


def who_am_i() -> None:
    """`kennung` while moss runs: the chat always waits for messages and would take the word."""
    inbox = SIGNAL_DATA / "inbox.jsonl"
    says(STRANGER, "code-kunstwort")
    check("null: a running moss takes the word", wait(lambda: not inbox.read_text(), 60))
    command = ["/usr/local/sbin/moss-dienst", "kennung"]
    asked = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    is_off = wait(lambda: show("moss-bruecke", "ActiveState") == "inactive", 30)
    check("the bridge stands before the word is asked for", is_off, journal("moss-bruecke"))
    says(STRANGER, "code-kunstwort")
    said, _ = asked.communicate("code-kunstwort\n", timeout=90)
    check("kennung while moss runs", STRANGER in said, said)
    check("the bridge is back after it", wait(lambda: ask("version"), 40), journal("moss-bruecke"))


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
    # A chat without its bridge ends and waits 30 seconds for its next start. That start comes whatever `Restart` says
    # by then, so the chat must really run before the null control.
    check("the chat is back too", wait(is_up, 50), journal("moss-chat"))
    with changed("moss-chat.service", "[Service]\nRestart=no\nRestartSec=1\n"):
        run("systemctl", "kill", "--signal=KILL", "moss-chat")
        time.sleep(5)
        state = show("moss-chat", "ActiveState")
        check("null: without Restart the chat stays dead", state == "failed", state)
    run("systemctl", "start", "moss-chat")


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
        has_acted = wait(lambda: "hat die Brücke neu gestartet" in overview("wache"), 5)
        check("`stand` says that the watch has acted", has_acted, overview("wache"))
        pid = show("moss-bruecke", "MainPID")
        time.sleep(22)
        check("a bridge with an account is left alone", show("moss-bruecke", "MainPID") == pid)
        is_calm = wait(lambda: "nichts zu tun" in overview("wache"), 5)  # not in the moment of a look
        check("`stand` is calm about a healthy bridge", is_calm, overview("wache"))
        with changed("moss-wache.service", "[Service]\nExecCondition=\nExecCondition=/usr/bin/true\n"):
            check("null: a watch that always acts", wait(lambda: show("moss-bruecke", "MainPID") != pid, 30))
        run("systemctl", "stop", "moss-wache.timer")
    run("systemctl", "restart", "moss-wache.timer")
    wait(lambda: ask("version"), 40)


def safety_number() -> None:
    path = SIGNAL_DATA / "identities.json"
    path.write_text(json.dumps({STRANGER: ["UNTRUSTED", "9" * 60], MIKA: ["UNTRUSTED", DIGITS]}))
    shutil.chown(path, "moss", "moss")
    done = moss("sicherheitsnummer", typed=f"ja\n\n{DIGITS.replace('7', '8', 1)}\n")
    is_off = show("moss-bruecke", "ActiveState") == "inactive"
    is_open = path.read_text().count("UNTRUSTED") == 2
    check("one wrong digit: nothing accepted, bridge off", done.returncode == 1 and is_off and is_open, done.stderr)
    moss_good("start again", "start")
    check("`start` brings the bridge back", wait(lambda: ask("version"), 40), journal("moss-bruecke"))
    moss_good("sicherheitsnummer", "sicherheitsnummer", typed=f"ja\n\n{DIGITS}\n", says=f"Angenommen: {MIKA}")
    check("the stranger before the parent stays shut out", json.loads(path.read_text())[STRANGER][0] == "UNTRUSTED")
    check("the bridge runs again by itself", wait(lambda: ask("version"), 40), journal("moss-bruecke"))


# Looks for the folder of `gpg` with the private key wherever another process could have it, for ten seconds.
LOOK = """end=$(($(date +%s) + 10))
while [ "$(date +%s)" -lt "$end" ]; do
    for p in /run/*/private-keys-v1.d /tmp/*/private-keys-v1.d /var/tmp/*/private-keys-v1.d \\
        /dev/shm/*/private-keys-v1.d /proc/[0-9]*/root/tmp/*/private-keys-v1.d; do
        [ ! -r "$p" ] || { echo "$p"; exit; }
    done
done"""


def seen_during(program: Path, private: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """`zurueckholen` while a step in the place of each other service looks for the key."""
    found: dict[str, str] = {}

    def look(service: str) -> None:
        done = step(service, LOOK)
        found[service] = done.stdout.strip() if done.returncode == 0 else f"no look: {done.stderr}"

    looking = [threading.Thread(target=look, args=(name,)) for name in ("bruecke", "chat", "kalender", "wache")]
    for one in looking:
        one.start()
    time.sleep(2)
    done = run(program, "zurueckholen", typed=private + "\n")
    for one in looking:
        one.join()
    return done, found


def restore(private: str) -> None:
    source = (PI / "moss-dienst").read_text()
    for new, old in (
        (
            "| als sicherung -- \\\n",
            "| als sicherung -p RuntimeDirectory=moss-alt -p RuntimeDirectoryMode=0700 -- \\\n",
        ),
        ('GNUPGHOME=$(mktemp -d "${TMPDIR:-/tmp}/XXXXXX") || exit 1\n', "GNUPGHOME=$RUNTIME_DIRECTORY\n"),
    ):
        assert source.count(new) == 1, new
        source = source.replace(new, old)
    before = Path("/opt/moss/moss-dienst-alt")
    before.write_text(source)
    before.chmod(0o755)
    done, found = seen_during(before, private)
    is_seen = all(path.startswith("/run/moss-alt/") for path in found.values())
    check("null: with the key in /run every service finds it", done.returncode == 0 and is_seen, (found, done.stderr))
    (DATA / "daten/zurueckgeholt.db").unlink(missing_ok=True)
    done, found = seen_during(Path("/usr/local/sbin/moss-dienst"), private)
    good = done.returncode == 0 and "2 Mitglieder" in done.stdout
    check("zurueckholen", good, f"{done.returncode}\n{done.stdout}\n{done.stderr}")
    check("no other service finds the private key meanwhile", set(found.values()) == {""}, found)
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
    # The worst case: neither hears the stop. As the first process of its PID space `sleep` ignores both signals.
    deaf = "[Service]\nExecStart=\nExecStart=/usr/bin/sleep 1000\n"
    with changed("moss-bruecke.service", deaf), changed("moss-chat.service", deaf):
        run("systemctl", "start", "moss-bruecke", "moss-chat")
        time.sleep(1)
        at = time.monotonic()
        moss_good("stopp, bridge and chat take their time", "stopp", says="moss steht.")
        took = time.monotonic() - at
        check(f"stopp ends within 100 seconds all the same ({took:.1f} s)", 90 < took < 100)
    run("systemctl", "reset-failed", "moss-bruecke", "moss-chat")
    units = ("moss-bruecke", "moss-chat", "moss-kalender", *timers)
    states = {unit: show(unit, "ActiveState") for unit in units}
    check("everything stands still, the timers too", set(states.values()) <= {"inactive", "failed"}, states)
    for unit in timers[:2]:
        run("systemctl", "start", "moss.target")
        wait(is_up, 40)  # in its first second the bridge does not hear a stop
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
    is_shut = done.returncode == 0 and not any(DATA.iterdir())
    check(
        "the area can be shut",
        is_shut,
        done.stderr + out("systemctl", "list-units", "--no-pager", "moss*", "var-lib-moss*"),
    )
    if not is_shut:
        return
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
    attempt(quiet_machine)
    attempt(set_up)
    attempt(system)
    attempt(clock)
    if os.path.ismount(DATA) and (PI / "moss-dienst").exists():
        services()
    else:
        skipped.append("every row that needs the program and the open area")
    for title, names in (("failed", failed), ("skipped", skipped)):
        say(f"{len(names)} {title}" + "".join(f"\n    {name}" for name in names))
    return 1 if failed or skipped else 0


def services() -> None:
    watch = Watch()
    watch.start()
    keys = Path(tempfile.mkdtemp(prefix="pi-", dir="/dev/shm"))
    attempt(real_signal_cli)
    attempt(stand_in)
    attempt(account)
    attempt(commands, keys)
    private = attempt(backup, keys)
    attempt(fetch, is_possible=bool(private))
    attempt(start)
    attempt(wall)
    for row in (socket_folder, who_am_i, crash, account_watch, safety_number):
        attempt(row, is_possible=comes_up())
    attempt(restore, private, is_possible=bool(private))
    attempt(stop)
    attempt(power_cut)
    attempt(sign_of_life, is_possible=comes_up())
    attempt(secrets, watch)


if __name__ == "__main__":
    sys.exit(main())
