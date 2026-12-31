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

from pi_terminal import PASTES, THROWN_AWAY, paste, states

HERE = Path(__file__).resolve().parent.parent
REPO = Path("/opt/moss/repo")
UPSTREAM = Path("/opt/moss-upstream")
PI = Path("/opt/moss/aktuell/deploy/pi")
DATA = Path("/var/lib/moss")
STAND = Path("/var/lib/moss-stand")
IMAGE = Path("/var/lib/moss-tresor.img")
SIGNAL_DATA = DATA / "bruecke/signal-cli"
SOCKET = DATA / "signal/socket"
SYSTEMD = Path("/etc/systemd/system")

MIKA = "0a1b2c3d-0000-4000-8000-00000000000a"
JONAS = "0a1b2c3d-0000-4000-8000-00000000000b"
STRANGER = "0a1b2c3d-0000-4000-8000-0000000000ff"
LATE = "0a1b2c3d-0000-4000-8000-0000000000ee"
PASSWORD = "tresor-kunstwort"
ACCOUNT = "0a1b2c3d000040008000000000000001"
RECOVERY = "K" * 64
CLAUDE = "sk-ant-kunstwort-0123456789"
DIGITS = "1234567890" * 6
SECRETS = {PASSWORD, ACCOUNT, RECOVERY, CLAUDE, "code-kunstwort", "google-kunstwort"}

ROWS_END = 900  # seconds; the job has 20 minutes, and the list at the end must still come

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
    return run("/usr/local/sbin/mossd", *words, typed=typed)


def moss_good(name: str, *words: str, typed: str = "", says: str = "") -> str:
    done = moss(*words, typed=typed)
    check(name, done.returncode == 0 and says in done.stdout, f"{done.returncode}\n{done.stdout}\n{done.stderr}")
    return done.stdout


def step(service: str, shell: str) -> subprocess.CompletedProcess[str]:
    """A shell in the place of this service, behind its wall, as `mossd` starts its steps."""
    return run("bash", "-c", '. "$1"; als "$2" -- /bin/sh -c "$3"', "x", PI / "mossd", service, shell)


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
    script = REPO / "deploy/pi/setup.sh"
    text = script.read_text()
    assert text.count("\nGROESSE=8G\n") == 1
    script.write_text(text.replace("\nGROESSE=8G\n", "\nGROESSE=256M\n"))  # the runner has little room
    # Before anything can start: nothing of moss gets a network here.
    for prefix in ("moss-", "moss-step-"):
        folder = SYSTEMD / f"{prefix}.service.d"
        folder.mkdir()
        (folder / "zz-ci.conf").write_text("[Service]\nPrivateNetwork=yes\n")
    done = run("sh", script, typed=f"{PASSWORD}\n{PASSWORD}\n", seconds=300)
    check("the set-up runs through", done.returncode == 0, done.stdout + done.stderr)
    if done.returncode != 0:  # once more, past the step that failed: what else would have?
        script.write_text(script.read_text().replace("\nset -eu\n", "\nset -u\n"))
        done = run("sh", script, typed=f"{PASSWORD}\n{PASSWORD}\n", seconds=300)
        print(f"--- once more without `set -e`: {done.returncode}\n{(done.stdout + done.stderr)[-6000:]}", flush=True)
    if not (os.path.ismount(DATA) and (PI / "mossd").exists()):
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
    done = moss("add", "account", typed=f"{ACCOUNT}\n{RECOVERY}\n")
    say(f"signal-cli without a network: {done.returncode} {done.stdout.strip()} {done.stderr.strip()[-600:]}")
    found = sorted(str(path.relative_to(DATA)) for path in SIGNAL_DATA.rglob("*"))
    say(f"it has written: {found}")
    check("signal-cli keeps its data in `bruecke`", SIGNAL_DATA.is_dir())
    others = [path for path in DATA.rglob("*signal-cli*") if not path.is_relative_to(DATA / "bruecke")]
    others += [path for home in ("/root", "/home") for path in Path(home).glob("**/.local/share/signal-cli")]
    check("and nowhere else", not others, others)
    # What it leaves is what `look.py` must understand: a try without an account is never offered again.
    tried = [path for path in (SIGNAL_DATA / "data").glob("*") if not path.name.startswith("accounts.json")]
    shown = states(moss("setup", typed="nein\n" * 12).stdout)
    is_right = bool(shown) and shown[0]["Signal-Konto"] == ("kaputt" if tried else "offen")
    check("`setup` understands what the real program leaves", is_right, (tried, shown))
    look = moss("check")
    check("the wall holds with the real program", look.returncode == 0, look.stdout + look.stderr)
    if SIGNAL_DATA.exists():
        SIGNAL_DATA.rename(DATA / "bruecke/first")
    # Without the variable it asks the system for the home of the user, not HOME. Behind the wall nobody can write
    # there, so the null control opens that place: else "nothing in `bruecke`" could mean that it did nothing at all.
    elsewhere = DATA / "bruecke/elsewhere"
    elsewhere.mkdir()
    shutil.chown(elsewhere, "moss", "moss")
    unit = PI / "units/moss-bridge.service"
    shipped = unit.read_text()
    assert shipped.count(f"Environment=XDG_DATA_HOME={DATA}/bruecke\n") == 1
    unit.write_text(
        shipped.replace(f"Environment=XDG_DATA_HOME={DATA}/bruecke\n", f"BindPaths={elsewhere}:{DATA}/.local\n")
    )
    done = moss("add", "account", typed=f"{ACCOUNT}\n{RECOVERY}\n")
    unit.write_text(shipped)
    found = sorted(str(path.relative_to(DATA)) for path in (DATA / "bruecke").rglob("*signal-cli*"))
    is_elsewhere = (elsewhere / "share/signal-cli").is_dir() and not SIGNAL_DATA.exists()
    check("null: without XDG_DATA_HOME it lies elsewhere", is_elsewhere, f"{found}\n{done.stderr[:3000]}")

    run("systemctl", "start", "moss-bridge")
    check("signal-cli answers behind the wall", wait(lambda: ask("version"), 60), journal("moss-bridge"))
    with contextlib.suppress(OSError):
        say(f"its accounts: {ask('listAccounts')}, memory {show('moss-bridge', 'MemoryPeak')}")
    condition = run("systemctl", "start", "moss-watch")
    check(
        "the watch understands its answer and restarts it",
        condition.returncode == 0 and "Stopp" in journal("moss-bridge"),
        journal("moss-bridge", "moss-watch"),
    )
    wait(lambda: ask("version"), 60)  # stopped in its first second it does not hear the stop and takes all 90
    at = time.monotonic()
    run("systemctl", "stop", "moss-bridge")
    say(f"signal-cli without an account stops in {time.monotonic() - at:.0f} s")


def overview(name: str) -> str:
    lines = moss("status").stdout.splitlines()
    return next((line for line in lines if line.startswith(f"{name}:")), "\n".join(lines))


def stand_in() -> None:
    link = Path("/opt/moss/signal-cli")
    program = Path("/opt/moss/attrappe")
    program.write_text(f'#!/bin/sh\nexec {sys.executable} {REPO}/tests/pi_bridge.py "$@"\n')
    program.chmod(0o755)
    link.unlink()
    link.symlink_to(program)


def account() -> None:
    yes = "ja\n" if SIGNAL_DATA.exists() else ""
    moss_good("reset account", "reset", "account", typed=f"{yes}{ACCOUNT}\n{RECOVERY}\n")
    moss_good("set username", "set", "username", "moss_muster", says="Die Zahl am Ende gehört dazu")
    says(MIKA, "code-kunstwort")
    moss_good("find id", "find", "id", typed="code-kunstwort\n", says=MIKA)


def commands(keys: Path) -> None:
    moss_good("add parent", "add", "parent", typed=f"{MIKA}\n", says="member 1")
    moss_good("add parent, the second", "add", "parent", typed=f"{JONAS}\n", says="member 2")
    moss_good("move parent", "move", "parent", "1", "2", says="swapped")
    moss_good("move parent, back", "move", "parent", "1", "2", says="swapped")
    moss_good("remove parent", "remove", "parent", "2", says="disabled")
    moss_good("set claude-key", "set", "claude-key", typed=f"{CLAUDE}\n")
    brought = keys / "brought.json"
    brought.write_text('{"installed": {"client_id": "x", "client_secret": "google-kunstwort"}}')
    release = keys / "release.json"
    release.write_text("{}")
    moss_good("set claude-release", "set", "claude-release", str(release))
    moss_good("set google-client", "set", "google-client", str(brought))
    for path in ("chat/.config/moss/claude.env", "kalender/.config/moss/google-client.json"):
        info = (DATA / path).stat()
        check(
            f"{path} is private", (info.st_mode & 0o777, info.st_uid) == (0o600, DATA.joinpath("daten").stat().st_uid)
        )
    moss_good("calendar read", "calendar", "read", says="Noch ist kein Kalender erlaubt.")
    done = moss("calendar", "show")
    check("calendar show", "nicht bei Google angemeldet" in done.stderr, done.stderr)


# An empty `BindPaths=` takes the lines with `BindReadOnlyPaths` along: without this one no program is there any more.
BREW_PLACE = "BindReadOnlyPaths=/home/linuxbrew/.linuxbrew\n"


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
    moss_good("set backup-key", "set", "backup-key", str(keys / "public.asc"))
    # The null control first: a backup leaves the side files of SQLite there, and with them the next one could read.
    read_only = f"[Service]\nBindPaths=\n{BREW_PLACE}BindPaths=/var/lib/moss-ausgang\nBindReadOnlyPaths={DATA}/daten\n"
    with changed("moss-backup.service", read_only):
        done = run("systemctl", "start", "moss-backup")
        said = journal("moss-backup")
        is_reason = done.returncode != 0 and "Die Datenbank ist nicht in Ordnung" in said
        check("null: with `daten` read-only it fails", is_reason, f"{os.listdir(DATA / 'daten')}\n{said}")
    check("a backup that failed leaves no good time", not (STAND / "backup/gut").exists())
    run("systemctl", "reset-failed", "moss-backup")
    done = run("systemctl", "start", "moss-backup")
    check("a backup while moss stands still", done.returncode == 0, journal("moss-backup"))
    check("and it leaves its time for the chat", (STAND / "backup/gut").exists(), journal("moss-backup"))
    time.sleep(1)  # each backup has its second as a name
    moss_good("backup", "backup", says="Gesichert")
    return private


def upload() -> None:
    """The service that brings the backups into the Drive, without a network: nothing here may reach Google."""
    more = SYSTEMD / "moss-upload.service.d"
    more.mkdir()
    (more / "ci.conf").write_text("[Service]\nPrivateNetwork=yes\n")  # for all rows: its timer runs too
    run("systemctl", "daemon-reload")
    done = run("systemctl", "start", "moss-upload")
    is_idle = done.returncode == 0 and not show("moss-upload", "ExecMainStartTimestamp")
    check("without a login the upload does nothing", is_idle and not (STAND / "upload").exists(), done.stderr)
    own = DATA / "drive/.config/moss"
    for folder in (DATA / "drive", own.parent, own):
        folder.mkdir(mode=0o700)
    (own / "google-client.json").write_text('{"installed": {"client_id": "x", "client_secret": "google-kunstwort"}}')
    (own / "google-drive-token.json").write_text('{"refresh_token": "google-kunstwort"}')
    for path in (DATA / "drive", *(DATA / "drive").rglob("*")):
        shutil.chown(path, "moss", "moss")
        path.chmod(0o700 if path.is_dir() else 0o600)
    done = run("systemctl", "start", "moss-upload")
    said = journal("moss-upload")
    check("with one it runs behind the wall", done.returncode != 0 and "Google ist nicht erreichbar" in said, said)
    left = sorted(path.name for path in (STAND / "upload").iterdir())
    check("and a run that failed leaves no good time", left == [], left)
    run("systemctl", "reset-failed", "moss-upload")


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
    moss_good("set fetch-key", "set", "fetch-key", f"{key}.pub", says="Abgelegt")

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
    shutil.copy(HERE / "deploy/mac/fetch.sh", own / "fetch.sh")
    (own / "pi").write_text("127.0.0.1\n")
    mac = ("env", "-i", f"HOME={home}", "/bin/sh", own / "fetch.sh")
    done = run(*mac)
    there = {path.name: path.read_bytes() for path in (icloud / "moss-sicherung").glob("*")}
    is_same = bool(there) and all((outbox / name).read_bytes() == data for name, data in there.items())
    check("the Mac has fetched it", done.returncode == 0 and is_same, done.stdout + done.stderr)
    check("the Pi has heard it", "am Mac angekommen: vor 0 Minuten" in moss("status").stdout, moss("status").stdout)
    known = home / ".ssh/known_hosts"
    pinned = known.read_text()
    other = Path(f"{key}.pub").read_text().split()  # any other key: the Pi was set up anew, or it is not the Pi
    for text in (f"127.0.0.1 {other[0]} {other[1]}\n", ""):
        known.write_text(text)
        done = run(*mac)
        is_refused = done.returncode == 1 and "weist sich anders aus" in done.stdout and known.read_text() == text
        check("another key of the Pi: one sentence, not accepted", is_refused, done.stdout + done.stderr)
    known.write_text(pinned)
    script = own / "fetch.sh"
    script.write_text(script.read_text().replace("MAX_ZEIT=1800 ", "MAX_ZEIT=4 "))
    gives = (PI / "serve-backups.sh").read_text()
    (PI / "serve-backups.sh").write_text("while printf x; do sleep 1; done\n")
    done = run(*mac, seconds=30)
    (PI / "serve-backups.sh").write_text(gives)
    check("a Pi that never ends is left", "viel zu langsam" in done.stdout, done.stdout + done.stderr)
    path.write_text(line.replace("ssh-ed25519 ", "ssh-ed25519 AAAA"))
    done = run(*mac)
    check("without its key: one sentence", "Sein Schlüssel fehlt dort" in done.stdout, done.stdout + done.stderr)
    path.write_text(line)

    config = Path("/etc/ssh/sshd_config.d/00-moss-abholen.conf")
    shipped = PI / "sshd-moss.conf"
    good = shipped.read_text()
    shipped.write_text(good + "    NoSuchWord yes\n")
    done = run("sh", PI / "setup.d/20-fetch.sh")
    shipped.write_text(good)
    is_kept = config.read_text() == good and run("/usr/sbin/sshd", "-t").returncode == 0
    check("lines that sshd refuses: the old ones stay", done.returncode == 1 and is_kept, done.stdout + done.stderr)
    check("and sshd still answers", run(*mac).returncode == 0, journal("ssh"))

    script = PI / "setup.d/20-fetch.sh"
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
    check("bridge and chat are there", wait(is_up, 60), journal("moss-bridge", "moss-chat"))
    check("the limit for memory", show("moss-chat", "MemoryMax") == str(512 << 20))
    look = "stat -c %n /var/lib/moss-stand/backup/gut /var/lib/moss-stand/chat; touch /var/lib/moss-stand/backup/gut"
    seen = inside("moss-chat", "/bin/sh", "-c", f"{look} 2>/dev/null || echo closed").split()
    names = [Path(one).name for one in seen]
    check("the chat sees the times and cannot change them", names == ["gut", "chat", "closed"], seen)
    print(moss_good("status", "status", says="offen"))


def guide() -> None:
    """`mossd setup` on a device that is nearly done. It changes nothing without a yes."""
    began = show("moss-chat", "InvocationID")
    said = moss_good("setup", "setup", typed="nein\n" * 12, says="Das kann nur ein Mensch prüfen")
    [first, last] = states(said)
    good = (
        "Datenbereich",
        "Abgebrochenes",
        "Einrichtung",
        "Schlüssel für die Sicherung",
        "Signal-Konto",
        "Benutzername",
    )
    good += ("Schlüssel für Claude", "Datei von Google", "Sicherung")
    check("it sees what is done", {first[one] for one in good} == {"fertig"}, said)
    check("and what is not", (first["Eltern"], first["Anmeldung beim Kalender"]) == ("offen", "offen"), said)
    # moss has just been started, and the guide waits for its first sign of life. That comes without a yes.
    came, now = first.pop("moss"), last.pop("moss")
    check("the sign of life has come", came in ("offen", "fertig") and now == "fertig", said)
    is_same = first == last and show("moss-chat", "InvocationID") == began
    check("a no changes nothing", is_same, (said, began, show("moss-chat", "InvocationID")))
    settings = Path("/etc/apt/apt.conf.d/52moss")
    shipped = settings.read_text()
    settings.write_text("// old\n")
    said = moss_good("setup, a step of setup.sh", "setup", typed="ja\n" + "nein\n" * 12)
    shown = [one["Einrichtung"] for one in states(said)]
    check("it makes up for a step of setup.sh", (shown, settings.read_text()) == (["offen", "fertig"], shipped), said)
    check("moss went on running", show("moss-chat", "InvocationID") == began)


def wall() -> None:
    done = moss("check")
    print(done.stdout)
    check("the wall holds", done.returncode == 0, done.stderr)
    for line in ("TemporaryFileSystem=", "PrivatePIDs=no", "ProtectSystem=no", "ProtectHome=no"):
        with changed("moss-.service", f"[Service]\n{line}\n"):
            red = moss("check")
        is_seen = red.returncode != 0 and "FEHLER" in red.stdout and "kein Blick" not in red.stdout
        check(f"null: {line} is seen", is_seen, red.stdout + red.stderr)
    for line, name in ((f"BindPaths={DATA}/kalender", "a foreign folder"), ("InaccessiblePaths=", "the backups")):
        with changed("moss-chat.service", f"[Service]\n{line}\n"):
            run("systemctl", "restart", "moss-chat")
            wait(is_up, 40)
            red = moss("check")
        check(f"null: {name} in the running chat is seen", "FEHLER  chat, der laufende" in red.stdout, red.stdout)
    run("systemctl", "restart", "moss-chat")
    wait(is_up, 40)


ASKS = """import socket, sys
with socket.socket(socket.AF_UNIX) as connection:
    connection.connect(sys.argv[1])
    connection.sendall(b'{"was": "gesundheit", "text": "Mika hat Fieber"}\\n')
    print(connection.recv(99).decode())
"""


def small_model() -> None:
    """The service of the small model, with a stand-in for its package: nothing is downloaded and no model is loaded."""

    def runs() -> bool:
        return bool(re.search("Sprachmodell: +läuft$", moss("status").stdout, re.MULTILINE))

    folder, away = DATA / "modell", DATA / "modell-away"
    # The shipped lines once more, without the `-`. Added to them a second line for the same place changes nothing, so
    # the list has to be emptied first, and with it goes the line of the wall.
    shipped = (PI / "units/moss-chat.service").read_text().splitlines()
    binds = "\n".join(line for line in shipped if line.startswith("Bind"))
    assert binds.count(f"BindPaths=-{folder}:") == 1
    strict = f"[Service]\nBindPaths=\n{BREW_PLACE}{binds.replace(f'=-{folder}:', f'={folder}:')}\n"
    folder.rename(away)  # so it is right after an update to the first version with a model
    try:
        run("systemctl", "restart", "moss-chat")
        check("without the folder of the model the chat starts", wait(is_up, 45), journal("moss-chat"))
        with changed("moss-chat.service", strict):
            run("systemctl", "restart", "moss-chat")
            is_running, status = wait(is_up, 10), show("moss-chat", "ExecMainStatus")
            said = journal("moss-chat")
        why = re.search("namespacing: .*/modell: No such file", said)
        check(
            "null: without the `-` it does not, for want of that folder", not is_running and bool(why), (status, said)
        )
    finally:
        away.rename(folder)
    with changed("moss-chat.service", strict):
        run("systemctl", "restart", "moss-chat")
        check("null: with the folder there the same lines are enough", wait(is_up, 45), journal("moss-chat"))
    run("systemctl", "restart", "moss-chat")
    check("and with it again", wait(is_up, 45), journal("moss-chat"))
    unit, place, cache = "moss-model", Path("/opt/moss/modell"), Path("/var/cache/moss-modell")
    is_calm = (show(unit, "ActiveState"), show(unit, "Result")) == ("inactive", "success")
    check("without its files the model does nothing", is_calm and not cache.exists(), journal(unit))
    (place / "paket").mkdir(parents=True)
    shutil.copy(HERE / "tests/pi_litert.py", place / "paket/litert_lm.py")
    (place / "gemma-4-E2B-it.litertlm").touch()
    run("systemctl", "start", unit)
    check("with them it runs, and `status` says so", wait(runs, 40), journal(unit))
    socket_there = DATA / "chat/.config/moss/modell/socket"
    python = "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14"
    said = inside("moss-chat", python, "-I", "-c", ASKS, str(socket_there))
    check("the running chat has its answer", said == '{"ja": true}', said)
    score = Path(f"/proc/{show(unit, 'MainPID')}/oom_score_adj").read_text().strip()
    check("the kernel ends it first", score == "1000", score)
    done = moss("check")
    is_seen = "gut     model, der laufende Dienst" in done.stdout
    check("the wall holds around it", done.returncode == 0 and is_seen, done.stdout + done.stderr)
    for line, name in ((f"BindPaths={DATA}/daten", "der laufende Dienst"), ("PrivateNetwork=no", "läuft ohne Netz")):
        with changed("moss-model.service", f"[Service]\n{line}\n"):
            run("systemctl", "restart", unit)
            wait(runs, 40)
            red = moss("check")
        check(f"null: {line} around the model is seen", f"FEHLER  model, {name}" in red.stdout, red.stdout)
    moss_good("the model goes again", "model", "remove", typed="ja\n", says="Entfernt")
    check("and leaves nothing", not place.exists() and not cache.exists() and show(unit, "MainPID") == "0")


def socket_folder() -> None:
    """A chat that somebody has taken over puts a link to the folder of the calendar where the socket folder was.
    The chat itself runs on: started anew it would fail at its own link."""
    place = DATA / "chat/.config/moss/signal"
    place.rename(place.with_name("was"))
    place.symlink_to(DATA / "kalender/.config/moss")
    old = f"[Service]\nBindPaths=\n{BREW_PLACE}BindPaths={DATA}/bruecke\nBindPaths={place}\n"
    try:
        run("systemctl", "restart", "moss-bridge")
        check("the bridge runs all the same", wait(lambda: ask("version"), 20), journal("moss-bridge"))
        seen = inside("moss-bridge", "ls", str(place))
        check("the bridge does not follow a link of the chat", "socket" in seen and "google" not in seen, seen)
        with changed("moss-bridge.service", old):
            run("systemctl", "restart", "moss-bridge")
            is_there = wait(lambda: "google-client.json" in inside("moss-bridge", "ls", str(place)), 10)
            check("null: with the folder inside `chat` it does", is_there, journal("moss-bridge"))
    finally:
        place.unlink()
        place.with_name("was").rename(place)
        (DATA / "kalender/.config/moss/socket").unlink(missing_ok=True)
        run("systemctl", "restart", "moss-bridge")
        wait(lambda: ask("version"), 20)


def who_am_i() -> None:
    """`find id` while moss runs: the chat always waits for messages and would take the word."""
    inbox = SIGNAL_DATA / "inbox.jsonl"
    says(STRANGER, "code-kunstwort")
    check("null: a running moss takes the word", wait(lambda: not inbox.read_text(), 60))
    command = ["/usr/local/sbin/mossd", "find", "id"]
    asked = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    is_off = wait(lambda: show("moss-bridge", "ActiveState") == "inactive", 30)
    check("the bridge stands before the word is asked for", is_off, journal("moss-bridge"))
    says(STRANGER, "code-kunstwort")
    said, _ = asked.communicate("code-kunstwort\n", timeout=90)
    check("find id while moss runs", STRANGER in said, said)
    check("the bridge is back after it", wait(lambda: ask("version"), 40), journal("moss-bridge"))


def crash() -> None:
    old = show("moss-bridge", "MainPID"), show("moss-chat", "MainPID")
    run("systemctl", "kill", "--signal=KILL", "moss-bridge", "moss-chat")
    check("the old socket is still there", SOCKET.exists())

    def is_back() -> bool:
        new = show("moss-bridge", "MainPID"), show("moss-chat", "MainPID")
        return "0" not in new and not set(new) & set(old) and is_up()

    check("both are back after a hard end", wait(is_back, 100), journal("moss-bridge", "moss-chat"))
    with changed("moss-bridge.service", "[Service]\nExecStartPre=\nRestartSec=1\n"):
        run("systemctl", "kill", "--signal=KILL", "moss-bridge")
        time.sleep(3)
        check("null: with the old socket left there it does not come up", not wait(lambda: ask("version"), 8))
    run("systemctl", "restart", "moss-bridge")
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


def lose_account() -> None:
    """A bridge that started while the network was away: it has no account for good."""
    (SIGNAL_DATA / "no-net").touch()
    run("systemctl", "restart", "moss-bridge")
    wait(lambda: ask("version"), 20)
    (SIGNAL_DATA / "no-net").unlink()


def account_watch() -> None:
    fast = "[Timer]\nOnCalendar=\nOnCalendar=*:*:0/10\nAccuracySec=1s\n"
    run("systemctl", "stop", "moss-watch.timer")
    # One look by hand after the other: with the timer the next one could already have changed what `status` says.
    lose_account()
    run("systemctl", "start", "moss-watch")
    check(
        "`status` says that the watch has acted", "hat die Brücke neu gestartet" in overview("watch"), overview("watch")
    )
    wait(lambda: ask("listAccounts"), 20)
    run("systemctl", "start", "moss-watch")
    check("`status` is calm about a healthy bridge", "nichts zu tun" in overview("watch"), overview("watch"))
    lose_account()
    time.sleep(12)
    check("null: without the watch the account stays away", ask("listAccounts") == [])
    with changed("moss-watch.timer", fast):
        run("systemctl", "start", "moss-watch.timer")
        check("with it the account is back", wait(lambda: ask("listAccounts"), 40), journal("moss-watch"))
        pid = show("moss-bridge", "MainPID")
        time.sleep(22)
        check("a bridge with an account is left alone", show("moss-bridge", "MainPID") == pid)
        with changed("moss-watch.service", "[Service]\nExecCondition=\nExecCondition=/usr/bin/true\n"):
            check("null: a watch that always acts", wait(lambda: show("moss-bridge", "MainPID") != pid, 30))
        run("systemctl", "stop", "moss-watch.timer")
    run("systemctl", "restart", "moss-watch.timer")
    wait(lambda: ask("version"), 40)


def safety_number() -> None:
    path = SIGNAL_DATA / "identities.json"
    path.write_text(json.dumps({STRANGER: ["UNTRUSTED", "9" * 60], MIKA: ["UNTRUSTED", DIGITS]}))
    shutil.chown(path, "moss", "moss")
    done = moss("verify", "parent", typed=f"ja\n\n{DIGITS.replace('7', '8', 1)}\n")
    is_off = show("moss-bridge", "ActiveState") == "inactive"
    is_open = path.read_text().count("UNTRUSTED") == 2
    check("one wrong digit: nothing accepted, bridge off", done.returncode == 1 and is_off and is_open, done.stderr)
    moss_good("start again", "start")
    check("`start` brings the bridge back", wait(lambda: ask("version"), 40), journal("moss-bridge"))
    moss_good("verify parent", "verify", "parent", typed=f"ja\n\n{DIGITS}\n", says=f"Angenommen: {MIKA}")
    check("the stranger before the parent stays shut out", json.loads(path.read_text())[STRANGER][0] == "UNTRUSTED")
    check("the bridge runs again by itself", wait(lambda: ask("version"), 40), journal("moss-bridge"))


# Looks for the folder of `gpg` with the private key wherever another process could have it, for ten seconds.
LOOK = """end=$(($(date +%s) + 10))
while [ "$(date +%s)" -lt "$end" ]; do
    for p in /run/*/private-keys-v1.d /tmp/*/private-keys-v1.d /var/tmp/*/private-keys-v1.d \\
        /dev/shm/*/private-keys-v1.d /proc/[0-9]*/root/tmp/*/private-keys-v1.d; do
        [ ! -r "$p" ] || { echo "$p"; exit; }
    done
done"""


def seen_during(program: Path, private: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """`restore` while a step in the place of each other service looks for the key."""
    found: dict[str, str] = {}

    def look(service: str) -> None:
        done = step(service, LOOK)
        found[service] = done.stdout.strip() if done.returncode == 0 else f"no look: {done.stderr}"

    looking = [
        threading.Thread(target=look, args=(name,)) for name in ("bridge", "chat", "calendar", "upload", "watch")
    ]
    for one in looking:
        one.start()
    time.sleep(2)
    done = run(program, "restore", typed=private + "\n")
    for one in looking:
        one.join()
    return done, found


KEY_IN_RUN = (  # (line of `mossd`, the one of before)
    ("| als backup -- \\\n", "| als backup -p RuntimeDirectory=moss-alt -p RuntimeDirectoryMode=0700 -- \\\n"),
    ('GNUPGHOME=$(mktemp -d "${TMPDIR:-/tmp}/XXXXXX") || exit 1\n', "GNUPGHOME=$RUNTIME_DIRECTORY\n"),
)


def restore(private: str) -> None:
    source = (PI / "mossd").read_text()
    for new, old in KEY_IN_RUN:
        assert source.count(new) == 1, new
        source = source.replace(new, old)
    before = Path("/opt/moss/mossd-alt")
    before.write_text(source)
    before.chmod(0o755)
    done, found = seen_during(before, private)
    is_seen = all(path.startswith("/run/moss-alt/") for path in found.values())
    check("null: with the key in /run every service finds it", done.returncode == 0 and is_seen, (found, done.stderr))
    (DATA / "daten/zurueckgeholt.db").unlink(missing_ok=True)
    done, found = seen_during(Path("/usr/local/sbin/mossd"), private)
    good = done.returncode == 0 and "2 Mitglieder" in done.stdout
    check("restore", good, f"{done.returncode}\n{done.stdout}\n{done.stderr}")
    check("no other service finds the private key meanwhile", set(found.values()) == {""}, found)
    moss_good("swap", "swap", typed="ja\n", says="Getauscht")
    check("moss runs again after the swap", wait(is_up, 60), journal("moss-chat"))


def pasted_key() -> None:
    """The private key is pasted at a real terminal, through the real `sudo` with its own terminal between the two."""

    def at_shell(program: str | Path, how: str) -> tuple[str, str]:
        home = Path(tempfile.mkdtemp(prefix="shell-", dir="/tmp"))
        return paste(home, f"sudo {program} restore", PASTES[how][1])

    for how in ("Ctrl-C", "pasted twice", "a lost window"):
        screen, history = at_shell("/usr/local/sbin/mossd", how)
        is_clean = "restore" in history and "kunstwort0" not in screen + history
        check(f"{how}: nothing of the key reaches the shell", is_clean, (screen, history))
        found = out("sh", "-c", f"grep -rlsI kunstwort00kunstwort00 /tmp /var/tmp /dev/shm /root {DATA}")
        check(f"{how}: nor any file", not found, found)
        is_over = wait(lambda: not out("pgrep", "-f", "mossd restore"), 15)
        check(f"{how}: the command has ended", is_over, out("ps", "-ef"))
    check("nor the log", "kunstwort00kunstwort00" not in run("journalctl", "-o", "cat").stdout)
    check("nothing was brought back", not (DATA / "daten/zurueckgeholt.db").exists())
    source = (PI / "mossd").read_text()
    assert source.count(THROWN_AWAY) == 1
    without = Path("/opt/moss/mossd-ohne")
    without.write_text(source.replace(THROWN_AWAY, "\n"))
    without.chmod(0o755)
    screen, history = at_shell(without, "Ctrl-C")
    check("null: without the throwing away it does", "kunstwort" in history, (screen, history))


def hanging_calendar() -> None:
    """A run that hangs while it reads. The time is short here; that the shipped one is 10 minutes, systemd says."""
    unit, db = "moss-calendar", DATA / "daten/moss.db"
    check(
        "a run of the calendar has a limit", show(unit, "TimeoutStartUSec") == "10min", show(unit, "TimeoutStartUSec")
    )
    answer, python = DATA / "kalender/answer.json", "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14 -P -s"
    command = f"{python} -m moss.calendar --db {db} --file {answer}"

    def give(*titles: str) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
        after = time.strftime("%Y-%m-%d", time.localtime(time.time() + 2 * 86400))
        own = {"status": "confirmed", "organizer": {"self": True}, "start": {"date": day}, "end": {"date": after}}
        events = [own | {"summary": title} for title in titles]
        new = answer.with_name("answer.new")
        listed = [{"items": [{"id": "familie", "summary": "Familie Muster"}]}]
        new.write_text(json.dumps({"calendarList": listed, "events": {"familie": [{"items": events}]}}))
        new.chmod(0o644)
        new.replace(answer)

    def stored() -> str:
        code = "for row in sqlite3.connect(sys.argv[1]).execute('SELECT title FROM appointment ORDER BY title'):"
        return " ".join(as_moss(f"{code}\n    print(row[0])", db).split())

    give("Waldtag")
    done = step("calendar", f"echo ja | {command} --allow 1 --for both && {command} --read")
    check("the calendar is read once", done.returncode == 0 and stored() == "Waldtag", (done, stored()))
    os.mkfifo(answer.with_name("fifo"), 0o644)
    answer.with_name("fifo").replace(answer)
    hangs = f"[Service]\nExecStart=\nExecStart={command} --read\nTimeoutStartSec="
    with changed(f"{unit}.service", hangs + "infinity\n"):
        run("systemctl", "start", "--no-block", unit)
        time.sleep(5)
        check("null: without a limit it hangs on", show(unit, "ActiveState") == "activating", show(unit, "ActiveState"))
        run("systemctl", "stop", unit)
    fast = "[Timer]\nOnCalendar=\nOnCalendar=*:*:0/6\nAccuracySec=100ms\n"
    with changed(f"{unit}.service", hangs + "2\n"), changed(f"{unit}.timer", fast):
        run("systemctl", "restart", f"{unit}.timer")
        is_failed = wait(lambda: show(unit, "Result") == "timeout" and show(unit, "ActiveState") == "failed", 25)
        check("a run that hangs ends by itself and counts as failed", is_failed, journal(unit))
        check("`status` says so", "FEHLER (timeout)" in overview("calendar"), overview("calendar"))
        check("what was read before is still there, whole", stored() == "Waldtag", stored())
        give("Kino", "Zoo")
        check("the next time reads it again, by itself", wait(lambda: stored() == "Kino Zoo", 20), journal(unit))
        run("systemctl", "stop", f"{unit}.timer", unit)
    with changed(f"{unit}.service", hangs + "10min\n"):  # only the sign of the chat starts it now
        give("Museum")
        run("systemctl", "restart", f"{unit}.path")
        time.sleep(3)
        check("null: without the sign nothing is read", stored() == "Kino Zoo", stored())
        for title in ("Museum", "Theater"):  # the file stays, so the second time it is there already
            give(title)
            step("chat", f"touch {DATA}/daten/eintragen")
            check("the sign of the chat starts the calendar", wait(lambda t=title: stored() == t, 20), journal(unit))
            wait(lambda: show(unit, "ActiveState") == "inactive", 10)
    done = step("calendar", f"{command} --forget 1")
    check("the calendar of this row is gone again", done.returncode == 0, done.stderr)
    run("systemctl", "reset-failed", unit)
    run("systemctl", "restart", f"{unit}.timer")


def stop() -> None:
    fifo = DATA / "kalender/fifo"
    os.mkfifo(fifo)
    fifo.chmod(0o644)
    python = "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14 -P -s"
    hangs = (
        f"[Service]\nExecStart=\nExecStart={python} -m moss.calendar --db {DATA}/daten/moss.db --file {fifo} --show\n"
    )
    timers = ("moss-calendar.timer", "moss-backup.timer", "moss-watch.timer", "moss-upload.timer")
    for more, name in (("", "a hanging run of the calendar stops at once"), ("KillSignal=SIGTERM\n", "null: SIGTERM")):
        with changed("moss-calendar.service", hangs + more):
            run("systemctl", "reset-failed", "moss-calendar")
            run("systemctl", "start", "--no-block", "moss-calendar")
            wait(lambda: show("moss-calendar", "ActiveState") == "activating", 10)
            time.sleep(2)
            run("systemctl", "stop", "moss-calendar")
            result = show("moss-calendar", "Result")
        check(f"{name} ({result})", (result == "success") != bool(more), journal("moss-calendar"))
    run("systemctl", "reset-failed", "moss-calendar")

    with changed("moss-calendar.service", hangs):
        run("systemctl", "start", "--no-block", "moss-calendar")
        time.sleep(2)
        at = time.monotonic()
        moss_good("stop", "stop", says="moss steht.")
        took = time.monotonic() - at
        check(f"stop ends in time ({took:.0f} s)", took < 100)
    # The worst case: neither hears the stop. As the first process of its PID space `sleep` ignores both signals.
    deaf = "[Service]\nExecStart=\nExecStart=/usr/bin/sleep 1000\n"
    with changed("moss-bridge.service", deaf), changed("moss-chat.service", deaf):
        run("systemctl", "start", "moss-bridge", "moss-chat")
        time.sleep(1)
        at = time.monotonic()
        moss_good("stop, bridge and chat take their time", "stop", says="moss steht.")
        took = time.monotonic() - at
        check(f"stop ends within 100 seconds all the same ({took:.1f} s)", 90 < took < 100)
    run("systemctl", "reset-failed", "moss-bridge", "moss-chat")
    units = ("moss-bridge", "moss-chat", "moss-calendar", "moss-calendar.path", *timers)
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
    moss("stop")


def by_hand(*command: str | Path) -> None:
    done = run(*command, typed=f"{PASSWORD}\n")
    assert done.returncode == 0, (command, done.stdout, done.stderr)


def damaged_area() -> None:
    """The folder of the database is broken, on a copy. The area is shut before and after."""
    whole, device = IMAGE.with_name("whole.img"), Path("/dev/mapper/moss")
    IMAGE.replace(whole)
    by_hand("cp", "--sparse=always", whole, IMAGE)
    try:
        by_hand("cryptsetup", "open", "--tries", "1", IMAGE, "moss")
        zapped = run("debugfs", "-w", "-R", "zap_block -f /daten -p 0x5a 0", device)
        looked = run("fsck.ext4", "-p", device)
        check("null: without `-f` the check misses it", looked.returncode == 0, (zapped, looked))
        by_hand("cryptsetup", "close", "moss")
        done = moss("unlock", typed=f"{PASSWORD}\n")
        is_said = (
            done.returncode == 1 and "ist beschädigt (Code 4)" in done.stderr and len(done.stderr.splitlines()) == 1
        )
        check("a damaged area is refused with one sentence", is_said, done)
        log = ("journalctl", "-q", "-o", "cat", "-t", "moss-fsck")
        check("what `fsck` said is in the log", wait(lambda: "UNEXPECTED INCONSISTENCY" in out(*log), 5), out(*log))
        is_shut = not device.exists() and not os.path.ismount(DATA) and not any(DATA.iterdir())
        check("and it is shut again, nothing runs", is_shut and show("moss.target", "ActiveState") != "active")
        by_hand("cryptsetup", "open", "--tries", "1", IMAGE, "moss")
        looked = run("fsck.ext4", "-f", "-n", device)
        check(
            "nothing was forced: the damage is still there", bool(looked.returncode & 4), looked.stdout + looked.stderr
        )
        mounted = run("mount", "-o", "nodev,nosuid", device, DATA)
        check("null: the mount alone takes it", mounted.returncode == 0, mounted.stderr)
    finally:
        run("umount", str(DATA))
        run("cryptsetup", "close", "moss")
        whole.replace(IMAGE)


LAST = "the last one"


def opened(image: Path, clock: str | None) -> str:
    """What a copy of this image holds: after the check with this clock, or with "none" after the mount alone."""
    copy, device = image.with_name("probe.img"), Path("/dev/mapper/moss-probe")
    place = Path(tempfile.mkdtemp(prefix="probe-"))
    by_hand("cp", "--sparse=always", image, copy)
    by_hand("cryptsetup", "open", "--tries", "1", copy, device.name)
    said = "no check"
    try:
        if clock != "none":
            looked = run("env", *([f"E2FSCK_TIME={clock}"] if clock else []), "fsck.ext4", "-f", "-p", device)
            said = f"fsck {looked.returncode}: {looked.stdout} {looked.stderr}"
        mounted = run("mount", "-o", "nodev,nosuid", device, place)
        path = place / "daten/last"
        return f"{said}\nmount {mounted.returncode} {mounted.stderr}\n{seen(path)}"
    finally:
        run("umount", place)
        run("cryptsetup", "close", device.name)


def seen(path: Path) -> str:
    return f"{path.name}: {path.read_text()!r}" if path.exists() else f"{path.name}: not there"


def power_cut() -> None:
    """What a restart leaves: nothing runs, the area is shut."""
    last, unflushed = DATA / "daten/last", DATA / "daten/unflushed"
    with unflushed.open("w") as file:  # its text is still in Python when `fsync` runs: nobody promises to keep it
        file.write(LAST)
        os.fsync(file.fileno())
    with last.open("w") as file:  # the image as it is at this moment is what a real power cut leaves
        file.write(LAST)
        file.flush()
        os.fsync(file.fileno())
        check("the text is with the kernel at the `fsync`", last.stat().st_size == len(LAST))
    cut = IMAGE.with_name("cut.img")
    copied = run("cp", "--sparse=always", IMAGE, cut)
    check("the image as after a power cut", copied.returncode == 0, copied.stderr)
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
    check("start refuses", done.returncode == 1 and "mossd unlock" in done.stderr, done.stderr)
    done = run("systemctl", "start", "moss-chat")
    check("so does the service itself", done.returncode != 0 and show("moss-chat", "AssertResult") == "no", done.stderr)
    done = moss("unlock", typed="falsch\n")
    sentence = "Das Passwort stimmt nicht. Nichts wurde gestartet."
    check("a wrong password", done.returncode == 1 and sentence in done.stderr, done.stderr)
    check(
        "nothing runs and nothing is written",
        show("moss.target", "ActiveState") != "active" and not any(DATA.iterdir()),
    )
    damaged_area()
    by_hand("cp", "--sparse=always", cut, IMAGE)
    by_hand("cryptsetup", "open", "--tries", "1", IMAGE, "moss")
    features = out("dumpe2fs", "-h", "/dev/mapper/moss")
    check("the file system was not shut in an orderly way", "needs_recovery" in features, features)
    by_hand("cryptsetup", "close", "moss")
    behind = str(int(time.time()) - 30 * 86400)  # after a power cut the clock can be behind
    os.environ["E2FSCK_TIME"] = behind
    moss_good("unlock", "unlock", typed=f"{PASSWORD}\n", says="moss startet")
    del os.environ["E2FSCK_TIME"]
    say(f"not promised: {seen(unflushed)}")
    is_there = last.exists() and last.read_text() == LAST
    detail = seen(last)
    if not is_there:  # who has lost it: the copy (then all three), the check, or only the wrong clock?
        for name, clock in (("the mount alone", "none"), ("the right clock", None), ("the clock behind", behind)):
            detail += f"\n--- {name}: {opened(cut, clock)}"
    check("what was written last is there", is_there, detail)
    for path in (last, unflushed, cut):
        path.unlink(missing_ok=True)
    check("everything is back", wait(is_up, 60), journal("moss-bridge", "moss-chat"))


def sign_of_life() -> None:
    path = DATA / "leben/moss"
    old = path.read_text() if path.exists() else "0"
    is_new = wait(lambda: path.exists() and int(path.read_text()) > int(old), 240)
    check("moss gives a sign of life", is_new, journal("moss-chat"))
    check("`status` shows it", bool(re.search("letztes Zeichen: +vor [0-3] Minuten", moss("status").stdout)))


# Versions of moss on a `main` beside it: no network, and short waits, so that a sign of life takes seconds. A change is
# (path, old text, new text); an empty old text adds at the end.
QUICK = (
    ("src/moss/alive.py", "SETTLED_SECONDS: Final = 120", "SETTLED_SECONDS: Final = 3"),
    ("src/moss/scheduler.py", "TICK_SECONDS: Final = 30", "TICK_SECONDS: Final = 2"),
    ("src/moss/channels/signal.py", "RECEIVE_SECONDS: Final = 60", "RECEIVE_SECONDS: Final = 3"),
    ("deploy/pi/switch.sh", "GEDULD=300", "GEDULD=30"),
)
LATER = ("src/moss/store.py", "\n)\n\n\nHARDENING", '\n    ("CREATE TABLE later (x TEXT) STRICT",),\n)\n\n\nHARDENING')
RELEASE = DATA / "chat/.config/moss/claude-release.json"
MARKER = Path("/opt/moss/unfertig")


def publish(title: str, *changes: tuple[str, str, str]) -> str:
    """One more commit on that `main`. Returns it."""
    if not UPSTREAM.exists():
        shutil.copytree(REPO, UPSTREAM, symlinks=True)
        out("git", "-C", UPSTREAM, "checkout", "-q", "-f", "-B", "main")
        run("git", "config", "--system", f"url.{UPSTREAM}.insteadOf", "https://github.com/duathron/moss.git")
    for name, old, new in changes:
        path = UPSTREAM / name
        text = path.read_text()
        assert not old or text.count(old) == 1, (name, old)
        path.write_text(text.replace(old, new) if old else text + new)
    git = ("git", "-C", UPSTREAM, "-c", "user.name=x", "-c", "user.email=x@example.org")
    done = run(*git, "commit", "-q", "--allow-empty", "-a", "-m", title)
    assert done.returncode == 0, done.stderr
    return out("git", "-C", UPSTREAM, "rev-parse", "HEAD")


def version() -> str:
    return os.path.basename(os.readlink("/opt/moss/aktuell"))


def as_moss(code: str, *args: str | Path) -> str:
    """Python as the user `moss`, so that no file beside the database belongs to root."""
    done = run("runuser", "-u", "moss", "--", sys.executable, "-I", "-c", f"import sqlite3, sys\n{code}", *args)
    return done.stdout.strip() or done.stderr


def first_parent(db: Path) -> str:
    """The identifier of entry 1."""
    code = "print(sqlite3.connect(sys.argv[1]).execute('SELECT address FROM member WHERE id = 1').fetchone()[0])"
    return as_moss(code, db)


def update_asks_first() -> None:
    new = publish("Kürzer warten", *QUICK, ("src/moss/parse.py", "", "\n# another rule\n"))
    old, pid = version(), show("moss-chat", "MainPID")
    command = ["/usr/local/sbin/mossd", "update"]
    shown = Path(tempfile.mkdtemp(prefix="pi-")) / "shown"
    with shown.open("w") as screen:
        first = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=screen, text=True)
    wait(lambda: "Kürzer warten" in shown.read_text(), 20)
    for word in ("update", "rollback", "monthly"):
        done = moss(word, typed="nein\n")
        is_refused = done.returncode == 1 and "In einem anderen Fenster" in done.stderr
        check(f"{word} beside an open update is refused", is_refused, done)
    mode = Path("/run/mossd.lock").stat().st_mode & 0o777
    check("moss itself cannot take the lock", mode == 0o600, oct(mode))
    first.communicate("nein\n", timeout=60)
    said = shown.read_text()
    is_said = "Danach hilft Claude beim Verstehen erst wieder" in said and "Kürzer warten" in said
    check("the update shows what is new and what no longer counts", first.returncode == 1 and is_said, (said, new))
    done = moss("monthly", typed="nein\n")
    check("null: with that window gone nothing is refused", "Nichts geändert, moss läuft weiter" in done.stderr, done)
    is_same = (version(), show("moss-chat", "MainPID")) == (old, pid)
    check("and a no leaves moss running as it was", is_same)
    at = time.monotonic()
    moss_good("update", "update", typed="ja\n", says="Fertig")
    say(f"the update took {time.monotonic() - at:.0f} s")
    check("the new version runs", version() == new and wait(is_up, 20) and not MARKER.exists(), journal("moss-chat"))
    copy = DATA / f"daten/moss.db.vor-{new}"
    info = copy.stat()
    is_private = (info.st_mode & 0o777, info.st_uid) == (0o600, pwd.getpwnam("moss").pw_uid)
    check("the copy is private and belongs to moss", is_private, info)


def update_after_a_kill_and_back() -> None:
    """The last entry before a hard end is in the copy, and an entry after the update stays on the way back."""
    sys.path.insert(0, str(HERE / "src"))
    from release_world import valid_artifact

    from moss.release import src_sha256

    brought = DATA / "kalender/release.json"
    brought.write_text(json.dumps(valid_artifact(src_sha256(Path("/opt/moss", version(), "src/moss")))))
    moss_good("a release for this version", "set", "claude-release", str(brought))
    old, new = version(), publish("Nur ein Text", ("README.md", "", "\nneu\n"))
    db = DATA / "daten/moss.db"
    check("moss runs, so an entry stays in the `-wal`", wait(is_up, 40))
    code = "UPDATE member SET address = ? WHERE id = 1"
    as_moss("c = sqlite3.connect(sys.argv[1]); c.execute(*sys.argv[2:3], sys.argv[3:]); c.commit()", db, code, STRANGER)
    alone = DATA / "kalender/alone.db"  # what a copy of the one file would have
    shutil.copy(db, alone)
    shutil.chown(alone, "moss", "moss")
    run("systemctl", "kill", "--signal=KILL", "moss-chat")
    said = moss_good("update, same words", "update", typed="ja\n", says="Fertig")
    check("null: a release that still counts is no warning", "ACHTUNG" not in said, said)
    copy = DATA / f"daten/moss.db.vor-{new}"
    check("the last entry is in the copy", first_parent(copy) == STRANGER, first_parent(copy))
    check("null: in the file without its `-wal` it is not", first_parent(alone) != STRANGER, first_parent(alone))
    moss_good("an entry after the update", "move", "parent", "1", typed=f"{LATE}\n", says="moved")
    moss_good("rollback", "rollback", typed="ja\n", says="Fertig")
    check("the old version runs", version() == old and wait(is_up, 20), journal("moss-chat"))
    check("the entry after the update is still there", first_parent(db) == LATE, first_parent(db))
    check("null: with the copy it would be gone", first_parent(copy) == STRANGER)


def new_schema_and_back() -> None:
    RELEASE.unlink(missing_ok=True)
    old, new = version(), publish("Andere Datenbank", LATER)
    db = DATA / "daten/moss.db"
    before = first_parent(db)
    moss_good("update, new schema", "update", typed="ja\n", says="Fertig")
    moss_good("an entry after it", "move", "parent", "1", typed=f"{STRANGER}\n", says="moved")
    wait(is_up, 40)
    pid = show("moss-chat", "MainPID")
    done = moss("rollback", typed="nein\n")
    day = time.strftime("%d.%m.%Y")
    is_said = done.returncode == 1 and f"Sie ist vom {day}" in done.stdout and "ALLES SEITDEM FEHLT DANN" in done.stdout
    check("the way back names the day of the copy", is_said, done)
    is_same = version() == new and show("moss-chat", "MainPID") == pid and first_parent(db) == STRANGER
    check("and a no changes nothing", is_same)
    moss_good("rollback, new schema", "rollback", typed="ja\n", says="Fertig")
    is_back = version() == old and first_parent(db) == before
    check("version and database of before", is_back and wait(is_up, 20), journal("moss-chat"))
    aside = max((DATA / "daten").glob("moss.db.alt-*Z"))
    check("the present database lies there", first_parent(aside) == STRANGER, aside)


def broken_version() -> None:
    old = version()
    new = publish("Kaputt", ("src/moss/alive.py", "", '\nraise SystemExit("broken")\n'))
    done = moss("update", typed="ja\n")
    is_said = done.stderr.rstrip().endswith("Tippe: sudo mossd rollback")
    check("a version that does not live names the way back", done.returncode == 1 and is_said, done)
    done = moss("start")
    is_refused = done.returncode == 1 and "mossd rollback" in done.stderr
    check("until then `start` refuses", version() == new and MARKER.exists() and is_refused, done)
    moss_good("rollback from a broken version", "rollback", typed="ja\n", says="Fertig")
    check("the old version lives again", version() == old and not MARKER.exists() and wait(is_up, 20))


BREW = """#!/bin/sh
{ id -un; echo "$*"; sudo -n true 2>/dev/null && echo "became root"; } >>/opt/moss-brew/log
here=/home/linuxbrew/.linuxbrew
if [ "$1" = upgrade ]; then
    mkdir -p $here/Cellar/signal-cli/VERSION/bin
    cp /opt/moss-brew/VERSION $here/Cellar/signal-cli/VERSION/bin/signal-cli
    ln -sfn ../Cellar/signal-cli/VERSION/bin/signal-cli $here/bin/signal-cli
fi
"""


def once_a_month() -> None:
    """Homebrew, apt and dpkg are stand-ins; what is real is who runs them, and a bridge that answers or does not."""
    brew = Path("/home/linuxbrew/.linuxbrew/bin/brew")
    owner = brew.parent.parent.owner()
    log = Path("/opt/moss-brew/log")
    log.parent.mkdir()
    for path in (log.parent, brew.parent, brew.parent.parent / "Cellar/signal-cli"):
        shutil.chown(path, owner)  # on the runner another user may have installed it
    for name in ("apt-get", "dpkg"):  # before the real ones in the PATH of `mossd`
        Path("/usr/sbin", name).write_text("#!/bin/sh\nexit 0\n")
        Path("/usr/sbin", name).chmod(0o755)
    bridge = Path("/opt/moss/signal-cli")
    first = os.readlink(bridge)
    brew.rename(brew.with_name("brew-real"))
    for number, text in (("98", "#!/bin/sh\nexit 1\n"), ("99", Path("/opt/moss/attrappe").read_text())):
        program = log.with_name(number)
        program.write_text(text)
        program.chmod(0o755)
        brew.unlink(missing_ok=True)
        brew.write_text(BREW.replace("VERSION", number))
        brew.chmod(0o755)
        log.unlink(missing_ok=True)
        done = moss("monthly", typed="ja\nnein\n")
        said = log.read_text().splitlines()
        if number == "98":
            is_back = done.returncode == 1 and "läuft wieder die alte" in done.stderr and os.readlink(bridge) == first
            check("a new bridge that does not answer makes room for the old one", is_back, (done, said))
            check("and the old one runs", wait(is_up, 40), journal("moss-bridge", "moss-chat"))
            check("nothing is cleaned up before the check", not any("cleanup" in line for line in said), said)
            check("the month does not count", not Path("/etc/moss/monat").exists())
    is_new = done.returncode == 0 and "/Cellar/signal-cli/99/" in os.readlink(bridge)
    check("a new bridge that answers stays", is_new and wait(is_up, 20), (done, journal("moss-bridge")))
    check("then the old one is cleaned up", "cleanup signal-cli python@3.14" in said, said)
    check("and the month counts", Path("/etc/moss/monat").exists())
    check("Homebrew runs as its owner", owner != "root" and owner in said and "root" not in said, said)
    check("and cannot become root", "became root" not in said, said)
    if run("runuser", "-u", owner, "--", "sudo", "-n", "true").returncode != 0:
        say(f"null not possible: {owner} has no way to sudo here at all")
        return
    run("runuser", "-u", owner, "--", brew, "null")
    check("null: started without the wall it can", "became root" in log.read_text(), log.read_text())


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
    if os.path.ismount(DATA) and (PI / "mossd").exists():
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
    attempt(upload)
    attempt(fetch, is_possible=bool(private))
    attempt(start)
    attempt(guide, is_possible=comes_up())
    attempt(wall)
    attempt(small_model, is_possible=comes_up())
    for row in (socket_folder, who_am_i, crash, account_watch, safety_number):
        attempt(row, is_possible=comes_up())
    attempt(restore, private, is_possible=bool(private))
    attempt(pasted_key, is_possible=bool(private))
    attempt(hanging_calendar)
    attempt(stop)
    attempt(power_cut)
    attempt(sign_of_life, is_possible=comes_up())
    for row in (update_asks_first, update_after_a_kill_and_back, new_schema_and_back, broken_version, once_a_month):
        attempt(row, is_possible=comes_up())
    attempt(secrets, watch)


if __name__ == "__main__":
    sys.exit(main())
