"""A Raspberry Pi in a folder: the scripts of `deploy/pi` with their fixed paths moved there, and stand-ins for the
programs of the system. What needs the real systemd and cryptsetup is in `tests/pi_system.py`, for CI only."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PI = ROOT / "deploy" / "pi"
BREW_PYTHON = "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14"
OUR_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"
DAMAGED = (
    "Der Datenbereich ist beschädigt (Code {}), deshalb bleibt er zu und moss aus. "
    'Was hilft: docs/pi.md, "The data area stays shut".\n'
)
UNCHECKED = DAMAGED.replace("ist beschädigt", "ließ sich nicht prüfen")
MAIN = "https://github.com/duathron/moss.git"
GIT = "git -c user.name=Muster -c user.email=muster@example.invalid -c core.hooksPath=/dev/null".split()
# After a commit git may pack the loose objects in the background, and their folders go while a test copies them.
STILL = ("gc.auto=0", "maintenance.auto=false")

# One program for all stand-ins: it notes its call and plays the part its name says.
STAND_IN = r"""#!PYTHON -I
import json, os, pathlib, shutil, subprocess, sys, tempfile, time
world = pathlib.Path("WORLD")
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(world / "calls.jsonl", "a") as log:
    log.write(json.dumps([name, *args]) + "\n")
is_there = lambda what: (world / what).exists()
if is_there("cut"):  # the power goes before the call with this word or number: from then on nothing works any more
    spot = (world / "cut").read_text()
    if spot.isdigit() and spot != "0":
        (world / "cut").write_text(str(int(spot) - 1))
    elif spot == "gone" or spot == "0" or spot in " ".join([name, *args]):
        (world / "cut").write_text("gone")
        sys.exit(1)
moss = world / "opt/moss/aktuell"


def start_moss():
    # What a start of moss leaves: the database in the schema of this version, and a sign of life, if it runs.
    if is_there("runs"):  # systemd starts nothing twice, and the one that runs goes on giving signs
        time.sleep(1.01)
        (world / "var/lib/moss/leben/moss").write_text(str(int(time.time())))
        return
    env = {"PYTHONPATH": str(moss / "src"), "PATH": "/usr/bin:/bin"}
    code = "import pathlib, sys; from moss import store; store.open_store(pathlib.Path(sys.argv[1]), create=False)"
    done = subprocess.run([sys.executable, "-c", code, world / "var/lib/moss/daten/moss.db"], env=env)
    (world / "runs").write_text(os.readlink(moss))
    if done.returncode == 0 and not (moss / "broken").exists():
        time.sleep(1.01)  # the bash of the Mac compares times in whole seconds
        (world / "var/lib/moss/leben/moss").write_text(str(int(time.time())))


if name == "id":
    if args[0] == "-u":
        print(0 if args[1:] in ([], ["root"]) else 1000)
    sys.exit(0 if args[0] == "-u" or is_there("user") else 1)
elif name == "useradd":
    (world / "user").touch()
elif name == "mountpoint":
    sys.exit(0 if is_there("mounted") else 1)
elif name == "mount":
    (world / "mounted").touch()
elif name == "cryptsetup":
    image = next((a for a in args if ".img" in a), None)
    if args[0] == "close":
        os.rename(world / "dev" / args[1], world / "dev" / "closed")
    else:
        word = ""
        while (letter := os.read(0, 1).decode()) not in ("", "\n"):  # no more than its line, like the real one
            word += letter
        if args[0] == "luksFormat":
            pathlib.Path(image).write_text("luks " + word)
        elif pathlib.Path(image).read_text().split("\n")[0] != "luks " + word:
            sys.exit(2)
        else:
            (world / "dev" / args[-1]).write_text(image)
elif name == "fsck.ext4":
    print("moss: UNEXPECTED INCONSISTENCY")
    sys.exit(int((world / "fsck").read_text()) if is_there("fsck") else 0)
elif name == "logger":
    (world / "logged").write_text(" ".join(args) + "\n" + sys.stdin.read())
elif name == "mkfs.ext4":
    if is_there("break-mkfs"):
        sys.exit(1)
    with open(pathlib.Path(args[-1]).read_text(), "a") as image:
        image.write("\nnew file system")
elif name == "fallocate":
    pathlib.Path(args[-1]).touch()
elif name == "install":
    keep, skip = [], False
    for one in args:
        if skip or one in ("-o", "-g"):
            skip = not skip
        else:
            keep.append(one)
    sys.exit(subprocess.call(["/usr/bin/install", *keep]))
elif name == "runuser":
    sys.exit(subprocess.call(args[args.index("--") + 1:]))
elif name == "timedatectl":
    print("no" if is_there("no-clock") else "yes")
elif name == "journalctl":
    if is_there("journal"):
        print((world / "journal").read_text())
elif name == "systemctl" and args[0] == "show":
    what = args[args.index("-p") + 1]
    told = json.loads((world / "units.json").read_text()) if is_there("units.json") else {}
    state = "inactive" if moss.is_symlink() and not is_there("runs") else "active"
    usual = {"ActiveState": state, "Result": "success", "ActiveEnterTimestampMonotonic": "900000000"}  # of 1000 seconds
    usual["InvocationID"] = "muster" if is_there("runs") else ""
    print(told.get(args[-1], {}).get(what) or usual.get(what, ""))
elif name == "systemctl" and args[0] == "daemon-reload" and is_there("second-window"):  # starts what ran before
    os.rename(world / "ran", world / "runs")
elif name == "systemctl" and moss.is_symlink() and "moss.target" in args:
    if args[0] == "start":
        start_moss()
    elif is_there("runs"):
        os.rename(world / "runs", world / "ran")
elif name == "mv" and args[0] == "-T":  # the Mac has no such option
    os.replace(args[1], args[2])
elif name == "mv":
    sys.exit(subprocess.call(["/bin/mv", *args]))
elif name == "stat":
    print("anna")
elif name == "flock":
    sys.exit(1 if is_there("locked") else 0)
elif name == "apt-get":
    sys.exit(1 if is_there("no-net") else 0)
elif name == "dpkg-query":
    print("not-installed" if is_there("no-package") else "installed")
elif name == "systemctl" and args[:2] == ["start", "moss-upload.service"]:
    if not is_there("google"):
        sys.exit(1)
    (world / "var/lib/moss-stand/upload").mkdir(parents=True, exist_ok=True)
    (world / "var/lib/moss-stand/upload/gut").touch()
elif name == "systemctl" and args[0] == "is-active":
    sys.exit(0 if is_there("runs") else 3)
elif name == "curl":  # the folder `net` instead of it; `cut-net`: so often the line breaks in the middle
    source = world / "net" / args[-1].rsplit("/", 1)[-1]
    target = pathlib.Path(args[args.index("--output") + 1])
    there = target.stat().st_size if target.exists() and "--continue-at" in args else 0
    rest = source.read_bytes()[there:]
    cuts = int((world / "cut-net").read_text()) if is_there("cut-net") else 0
    if cuts:
        (world / "cut-net").write_text(str(cuts - 1))
        rest = rest[: len(rest) // 2]
    with open(target, "ab" if there else "wb") as file:
        file.write(rest)
    sys.exit(18 if cuts else 0)
elif name == "df" and is_there("free"):
    print("Filesystem 1024-blocks Used Available Capacity Mounted on")
    print("/dev/muster 1 1", (world / "free").read_text(), "1% /")
elif name == "df":
    sys.exit(subprocess.call(["/bin/df", *args]))
elif name == "systemd-run" and args[-1] == "modell":  # the path of its socket would be too long here
    if not is_there("model"):
        sys.exit(1)
    print((world / "model").read_text())
elif name == "systemd-run":
    at = args.index("--")
    if is_there("google") and {"moss.calendar", "moss.drive"} & set(args):  # Google: a file instead of the network
        if "--login" in args or "--login-write" in args:
            home = next(one for one in args if one.startswith("Environment=HOME=")).split("=", 2)[2]
            token = "google-drive-token.json" if "moss.drive" in args else "google-token.json"
            token = "google-events-token.json" if "--login-write" in args else token
            if is_there("login-fails"):  # once
                os.rename(world / "login-fails", world / "login-failed")
                sys.exit("moss-calendar: Google hat nicht geantwortet. Bitte noch einmal.")
            print("Öffne diese Adresse im Browser, wähle das moss-Konto und erlaube nur das Lesen der Kalender.")
            print("Ich warte zehn Minuten, Strg-C bricht ab.\n\nhttps://accounts.example/muster\n\nAngemeldet.")
            (pathlib.Path(home) / ".config/moss").mkdir(parents=True, exist_ok=True)
            (pathlib.Path(home) / ".config/moss" / token).write_text("{}")
            sys.exit(0)
        args += ["--file", str(world / "google")]
    if any(one.endswith("/has_account.py") for one in args):  # the path of the socket would be too long here
        bridge = (world / "opt/moss/signal-cli").read_text()
        if "rebuilds" in bridge:  # the data of the account: an older bridge never reads them again
            (world / "rebuilt").touch()
        elif is_there("rebuilt"):
            sys.exit(1)
        sys.exit(0 if "answers" in bridge and not is_there("no-signal") else 1)
    if args[-2:] == ["-c", ""] and is_there("no-python"):
        sys.exit(1)
    given = [args[i + 1] for i, one in enumerate(args[:at]) if one == "-p"]
    wall = (world / "opt/moss/aktuell/deploy/pi/units/moss-.service.d/wall.conf").read_text().splitlines()
    env = dict(line.split("=", 1)[1].split("=", 1) for line in [*wall, *given] if line.startswith("Environment="))
    env["PATH"] = "/usr/bin:/bin:/opt/homebrew/bin"
    folder = env["TMPDIR"] = tempfile.mkdtemp(prefix="pi-", dir="/tmp")  # PrivateTmp
    line = b""
    # Python would take all that is in a pipe, not only its line as at a terminal.
    if {"--allow", "--write"} & set(args) and not os.isatty(0):
        while not line.endswith(b"\n") and (letter := os.read(0, 1)):
            line += letter
    status = subprocess.run(args[at + 1:], env=env, **({"input": line} if line else {})).returncode
    for home in pathlib.Path(folder).glob("*/private-keys-v1.d"):
        subprocess.call(["gpgconf", "--homedir", str(home.parent), "--kill", "all"], env=env)
    shutil.rmtree(folder)
    sys.exit(status)
"""
SSHD = r"""#!PYTHON -I
import json, pathlib, re, sys
world = pathlib.Path("WORLD")
with open(world / "calls.jsonl", "a") as log:
    log.write(json.dumps(["sshd", *sys.argv[1:]]) + "\n")
text = "\n".join(path.read_text() for path in sorted((world / "etc/ssh/sshd_config.d").glob("*.conf")))
if "Broken" in text:
    sys.exit(255)
if "-T" in sys.argv:
    user = re.search("user=([^,]*)", sys.argv[-1])[1]
    ours = (world / "included").exists() and user == "moss-abholen"
    found = re.search("AuthorizedKeysFile (.*)", text) if ours else None
    print("passwordauthentication no")
    print("\n".join(re.findall("AllowUsers .*", text)).lower())
    print("port 2222" if "Port 2222" in text else "port 22")
    print("authorizedkeysfile", found[1] if found else ".ssh/authorized_keys")
"""
NAMES = (
    "id useradd mountpoint mount cryptsetup mkfs.ext4 fallocate install runuser timedatectl systemctl systemd-run"
    " apt-get journalctl free mv sync stat flock dpkg dpkg-query fsck.ext4 logger curl df"
).split()


class Pi:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.data = folder / "var/lib/moss"
        self.outbox = folder / "var/lib/moss-ausgang"
        self.image = folder / "var/lib/moss-tresor.img"
        self.cmdline = folder / "boot/firmware/cmdline.txt"
        self.controllers = folder / "sys/fs/cgroup/cgroup.controllers"
        for name in ("bin", "dev", "var/lib", "opt/moss", "etc/apt/apt.conf.d", "etc/systemd/system", "run", "proc"):
            (folder / name).mkdir(parents=True)
        for name in ("usr/local/sbin", "boot/firmware", "sys/fs/cgroup", "etc/moss"):
            (folder / name).mkdir(parents=True)
        stand_in = STAND_IN.replace("#!PYTHON", f"#!{sys.executable}").replace("WORLD", str(folder))
        for name in NAMES:
            self._program(folder / "bin" / name, stand_in)
        self._program(
            folder / "opt/moss/signal-cli", f'#!/bin/sh\nexec {sys.executable} {ROOT}/tests/pi_bridge.py "$@"\n'
        )
        self.deploy = folder / "opt/moss/aktuell/deploy/pi"
        self.src = f"{ROOT}/src"
        for path in PI.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                target = self.deploy / path.relative_to(PI)
                target.parent.mkdir(parents=True, exist_ok=True)
                self._program(target, self.moved(path.read_text(encoding="utf-8")))

    def _program(self, path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def moved(self, text: str) -> str:
        """The same script with every fixed path below this folder."""
        text = text.replace(OUR_PATH, f"PATH={self.folder}/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/homebrew/bin")
        text = text.replace(BREW_PYTHON, sys.executable).replace("/opt/moss/aktuell/src", self.src)
        text = text.replace(MAIN, f"{self.folder}/upstream").replace("\nGEDULD=300 ", "\nGEDULD=3 ")
        text = text.replace("/dev/mapper/", f"{self.folder}/dev/")
        text = text.replace("/usr/sbin/sshd", f"{self.folder}/bin/sshd")
        moved = "/dev/shm/ /var/lib/ /var/cache/ /opt/moss /etc/ /run/ /boot/ /sys/ /proc/ /usr/local/".split()  # noqa: S108
        for path in (*moved, "/home/linuxbrew"):
            text = text.replace(path, f"{self.folder}{path}")
        return text

    def set_up_done(self) -> None:
        """As `setup.sh` leaves it, with the data area open."""
        for name in "daten bruecke signal chat/.config/moss/signal kalender/.config/moss leben modell".split():
            (self.data / name).mkdir(parents=True)
        self.outbox.mkdir()
        for path in (self.data, self.outbox):
            for one in (path, *(p for p in path.rglob("*") if p.is_dir())):
                one.chmod(0o700)
        (self.folder / "mounted").touch()

    def with_sshd(self) -> None:
        """What `setup.d/20-fetch.sh` needs. The file `included` there: sshd reads our lines."""
        (self.folder / "etc/ssh/sshd_config.d").mkdir(parents=True)
        (self.folder / "included").touch()
        self._program(
            self.folder / "bin/sshd", SSHD.replace("PYTHON", sys.executable).replace("WORLD", str(self.folder))
        )
        self._program(self.folder / "bin/chgrp", "#!/bin/sh\n")

    def with_homebrew(self) -> None:
        for name in ("bin/signal-cli", "opt/python@3.14/bin/python3.14"):
            path = self.folder / "home/linuxbrew/.linuxbrew" / name
            path.parent.mkdir(parents=True)
            self._program(path, "#!/bin/sh\n")

    def before_set_up(self) -> None:
        """As the owner has it before `setup.sh`: Homebrew, and moss as a clone in /opt/moss/repo."""
        self.deploy = (self.folder / "opt/moss/aktuell").rename(self.folder / "script") / "deploy/pi"
        self.with_homebrew()
        repo = self.folder / "opt/moss/repo"
        for name in ("deploy/pi/units/moss.target", "deploy/pi/mossd"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes((ROOT / name).read_bytes())
        who = ["-c", "user.name=Muster", "-c", "user.email=muster@example.invalid", "-c", "core.hooksPath=/dev/null"]
        for command in (["init", "-q"], ["add", "."], [*who, "commit", "-q", "-m", "first"]):
            subprocess.run(["git", "-C", str(repo), *command], check=True, timeout=20)
        (self.folder / "proc/cmdline").write_text("quiet\n")
        self.cmdline.write_text("console=tty1 root=PARTUUID=1-2 quiet\n")
        self.controllers.write_text("cpuset cpu io memory pids\n")

    def with_versions(self) -> str:
        """As after a set-up from the clone: programs in folders of their own, one of them runs. Returns its commit.

        `upstream` stands for GitHub. In it lie the scripts with their paths moved, and the real source of moss.
        """
        up = self.folder / "upstream"
        self.src = "/opt/moss/aktuell/src"  # moved like every other path
        for path in PI.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                target = up / "deploy/pi" / path.relative_to(PI)
                target.parent.mkdir(parents=True, exist_ok=True)
                self._program(target, self.moved(path.read_text(encoding="utf-8")))
        shutil.copytree(ROOT / "src", up / "src", ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run(["git", "init", "-q", "-b", "main", up], check=True, timeout=20)
        for name, value in (one.split("=") for one in STILL):
            subprocess.run(["git", "-C", up, "config", name, value], check=True, timeout=20)
        first = self.publish("erste Version")
        (self.folder / "opt/moss/aktuell").rename(self.folder / "script")
        repo = self.folder / "opt/moss/repo"
        subprocess.run(["git", "clone", "-q", *(f"--config={one}" for one in STILL), up, repo], check=True, timeout=20)
        shutil.copytree(repo, self.folder / "opt/moss" / first, ignore=shutil.ignore_patterns(".git"))
        (self.folder / "opt/moss/aktuell").symlink_to(self.folder / "opt/moss" / first)
        shutil.copytree(up / "deploy/pi/units", self.folder / "etc/systemd/system", dirs_exist_ok=True)
        return first

    def publish(self, title: str, files: dict[str, tuple[str, str]] | None = None) -> str:
        """A new version on `main`. `files`: name: (old text, new text); without an old text the new one comes last."""
        up = self.folder / "upstream"
        for name, (old, new) in (files or {}).items():
            path = up / name
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            assert not old or text.count(old) == 1, (name, old)
            path.write_text(text.replace(old, new) if old else text + new, encoding="utf-8")
        for command in (["add", "-A"], ["commit", "-q", "--allow-empty", "-m", title]):
            subprocess.run([*GIT, "-C", up, *command], check=True, timeout=20)
        head = subprocess.run([*GIT, "-C", up, "rev-parse", "HEAD"], check=True, timeout=20, capture_output=True)
        return head.stdout.decode().strip()

    def running(self) -> str | None:
        """The commit of the moss that runs."""
        path = self.folder / "runs"
        return path.read_text().rsplit("/", 1)[-1] if path.exists() else None

    def run(self, *args: str, typed: str = "") -> subprocess.CompletedProcess[str]:
        return self._run([str(self.deploy / "mossd"), *args], typed)

    def set_up(self, typed: str = "") -> subprocess.CompletedProcess[str]:
        return self._run(["/bin/sh", str(self.deploy / "setup.sh")], typed)

    def _run(self, command: list[str], typed: str) -> subprocess.CompletedProcess[str]:
        env = {"HOME": str(self.folder / "run"), "PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"}
        return subprocess.run(
            command, input=typed, env=env, capture_output=True, text=True, check=False, timeout=25, cwd=self.folder
        )

    def calls(self, name: str) -> list[list[str]]:
        """What the scripts have asked this program of the system for."""
        path = self.folder / "calls.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [call[1:] for call in map(json.loads, lines) if call[0] == name]
