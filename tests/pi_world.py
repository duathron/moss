"""A Raspberry Pi in a folder: the scripts of `deploy/pi` with their fixed paths moved there, and stand-ins for the
programs of the system. What needs the real systemd and cryptsetup is in `tests/pi_system.py`, for CI only."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PI = ROOT / "deploy" / "pi"
BREW_PYTHON = "/home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14"
OUR_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin"

# One program for all stand-ins: it notes its call and plays the part its name says.
STAND_IN = r"""#!PYTHON -I
import json, os, pathlib, shutil, subprocess, sys, tempfile
world = pathlib.Path("WORLD")
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(world / "calls.jsonl", "a") as log:
    log.write(json.dumps([name, *args]) + "\n")
is_there = lambda what: (world / what).exists()

if name == "id":
    if args[0] == "-u":
        print(0)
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
    print(told.get(args[-1], {}).get(what) or {"ActiveState": "active", "Result": "success"}.get(what, ""))
elif name == "systemd-run":
    at = args.index("--")
    given = [args[i + 1] for i, one in enumerate(args[:at]) if one == "-p"]
    wall = (world / "opt/moss/aktuell/deploy/pi/units/moss-.service.d/wand.conf").read_text().splitlines()
    env = dict(line.split("=", 1)[1].split("=", 1) for line in [*wall, *given] if line.startswith("Environment="))
    env["PATH"] = "/usr/bin:/bin:/opt/homebrew/bin"
    folder = env["TMPDIR"] = tempfile.mkdtemp(prefix="pi-", dir="/tmp")  # PrivateTmp
    status = subprocess.call(args[at + 1:], env=env)
    for home in pathlib.Path(folder).glob("*/private-keys-v1.d"):
        subprocess.call(["gpgconf", "--homedir", str(home.parent), "--kill", "all"], env=env)
    shutil.rmtree(folder)
    sys.exit(status)
"""
NAMES = (
    "id useradd mountpoint mount cryptsetup mkfs.ext4 fallocate install runuser timedatectl systemctl systemd-run"
    " apt-get journalctl free"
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
        stand_in = STAND_IN.replace("PYTHON", sys.executable).replace("WORLD", str(folder))
        for name in NAMES:
            self._program(folder / "bin" / name, stand_in)
        self._program(
            folder / "opt/moss/signal-cli", f'#!/bin/sh\nexec {sys.executable} {ROOT}/tests/pi_bridge.py "$@"\n'
        )
        self.deploy = folder / "opt/moss/aktuell/deploy/pi"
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
        text = text.replace(BREW_PYTHON, sys.executable).replace("/opt/moss/aktuell/src", f"{ROOT}/src")
        text = text.replace("/dev/mapper/", f"{self.folder}/dev/")
        moved = ("/var/lib/", "/opt/moss", "/etc/", "/run/", "/boot/", "/sys/", "/proc/", "/usr/local/")
        for path in (*moved, "/home/linuxbrew"):
            text = text.replace(path, f"{self.folder}{path}")
        return text

    def set_up_done(self) -> None:
        """As `einrichten.sh` leaves it, with the data area open."""
        for name in ("daten", "bruecke", "signal", "chat/.config/moss/signal", "kalender/.config/moss", "leben"):
            (self.data / name).mkdir(parents=True)
        self.outbox.mkdir()
        for path in (self.data, self.outbox):
            for one in (path, *(p for p in path.rglob("*") if p.is_dir())):
                one.chmod(0o700)
        (self.folder / "mounted").touch()

    def before_set_up(self) -> None:
        """As the owner has it before `einrichten.sh`: Homebrew, and moss as a clone in /opt/moss/repo."""
        self.deploy = (self.folder / "opt/moss/aktuell").rename(self.folder / "script") / "deploy/pi"
        for name in ("bin/signal-cli", "opt/python@3.14/bin/python3.14"):
            path = self.folder / "home/linuxbrew/.linuxbrew" / name
            path.parent.mkdir(parents=True)
            self._program(path, "#!/bin/sh\n")
        repo = self.folder / "opt/moss/repo"
        for name in ("deploy/pi/units/moss.target", "deploy/pi/moss-dienst"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes((ROOT / name).read_bytes())
        who = ["-c", "user.name=Muster", "-c", "user.email=muster@example.invalid", "-c", "core.hooksPath=/dev/null"]
        for command in (["init", "-q"], ["add", "."], [*who, "commit", "-q", "-m", "first"]):
            subprocess.run(["git", "-C", str(repo), *command], check=True, timeout=20)
        (self.folder / "proc/cmdline").write_text("quiet\n")
        self.cmdline.write_text("console=tty1 root=PARTUUID=1-2 quiet\n")
        self.controllers.write_text("cpuset cpu io memory pids\n")

    def run(self, *args: str, typed: str = "") -> subprocess.CompletedProcess[str]:
        return self._run([str(self.deploy / "moss-dienst"), *args], typed)

    def set_up(self, typed: str = "") -> subprocess.CompletedProcess[str]:
        return self._run(["/bin/sh", str(self.deploy / "einrichten.sh")], typed)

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
