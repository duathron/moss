"""`deploy/mac/pi.sh`, the one command on the Mac, with an empty HOME. `ssh`, `scp` and `nc` are stand-ins: they do on a
folder what the real ones would do on the Pi, and nothing reaches the network."""

import os
import signal
import subprocess
import sys
import time

import pytest
from pi_world import ROOT
from test_pi_fetch import Mac

SSH = r"""#!/bin/sh
printf '%s\n' "$*" >>WORLD/ssh-calls
[ ! -e WORLD/no-pi ] || { echo "ssh: connect to host moss.local: No route to host" >&2; exit 255; }
case " $* " in
*" -M "* | *" -O exit "*) exit 0 ;;
*" sudo mossd setup "*)
    ls -l WORLD/shm/moss-setup.* >WORLD/there
    [ ! -e WORLD/hangs ] || { touch WORLD/waits-now; exec /bin/sleep 20; }
    exit 0
    ;;
*" rm -rf "*) [ ! -e WORLD/gone ] || exit 255 ;;
esac
for last; do :; done
eval "$(printf '%s\n' "$last" | sed 's|/dev/shm|WORLD/shm|g')" | sed 's|WORLD/shm|/dev/shm|g'
"""
SCP = r"""#!/bin/sh
printf '%s\n' "$*" >>WORLD/scp-calls
shift 3
for last; do :; done
for one; do [ "$one" = "$last" ] || cp "$one" "WORLD/shm/${last##*/dev/shm/}"; done
"""
FILES = {
    "moss-backup-public.asc": "-----BEGIN PGP PUBLIC KEY BLOCK-----\nMuster\n",
    ".config/moss/google-client.json": '{"installed": {"client_secret": "kunstwort"}}\n',
    ".ssh/moss-abholen.pub": "ssh-ed25519 AAAA muster\n",
}
# A run in the background can start with SIGINT ignored or blocked. Its children inherit both, and then no trap of `sh`
# ever runs.
AT_A_TERMINAL = """import os, signal, sys
signal.signal(signal.SIGINT, signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_SETMASK, ())
os.execv(sys.argv[1], sys.argv[1:])"""


class Start(Mac):
    def __init__(self, folder) -> None:
        super().__init__(folder)
        (folder / "shm").mkdir()
        for tool, text in {"ssh": SSH, "scp": SCP, "nc": "#!/bin/sh\n[ -e WORLD/taken ]\n"}.items():
            self.program(tool, text.replace("WORLD", str(folder)))
        for path in ("/usr/bin/basename", "/bin/ln"):
            (self.bin / os.path.basename(path)).symlink_to(path)
        text = (ROOT / "deploy/mac/pi.sh").read_text(encoding="utf-8")
        text = text.replace("-d /tmp/", f"-d {folder}/tmp/")  # noqa: S108
        self.script = folder / "pi.sh"
        self.script.write_text(self.only_ours(text, "PATH=/usr/bin:/bin:/usr/sbin:/sbin\n"), encoding="utf-8")

    def with_files(self) -> None:
        for name, text in FILES.items():
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def left(self) -> list[str]:
        """What the script has forgotten, here and on the Pi."""
        return os.listdir(self.folder / "shm") + os.listdir(self.folder / "tmp")

    def calls(self, tool: str) -> str:
        path = self.folder / f"{tool}-calls"
        return path.read_text() if path.exists() else ""


@pytest.fixture
def start(tmp_path):
    return Start(tmp_path)


def test_it_brings_the_files_opens_the_tunnel_and_leaves_nothing(start):
    start.with_files()
    release = start.folder / "eine freigabe.json"
    release.write_text("{}\n")
    done = start.start(start.script, "anna@moss.local", str(release))
    assert done.returncode == 0, done.stderr
    there = (start.folder / "there").read_text()
    names = {line.split()[-1] for line in there.splitlines() if line.startswith("-")}
    assert names == {"backup-key.asc", "google-client.json", "fetch-key.pub", "claude-release.json"}
    assert "fehlt" not in done.stdout.split("Was fehlt")[0]
    calls = start.calls("ssh").splitlines()
    assert "-o ExitOnForwardFailure=yes" in calls[0]
    assert "-L 127.0.0.1:8765:127.0.0.1:8765 anna@moss.local" in calls[0]
    assert "umask 077" in calls[1]
    assert " -t anna@moss.local sudo mossd setup /dev/shm/moss-setup." in calls[2]
    assert "-O exit" in calls[-1]
    assert not start.left()


def test_it_names_what_is_missing_and_the_step_that_makes_it(start):
    done = start.start(start.script, "anna@moss.local")
    assert done.returncode == 0, done.stderr
    for step in ("docs/backup.md, Schritt 1", "docs/calendar.md, Schritt 2", "sh deploy/mac/setup.sh", "Freigabe"):
        assert step in done.stdout
    assert not start.calls("scp")


@pytest.mark.parametrize("name", FILES)
def test_a_private_key_stays_here(start, name):
    start.with_files()
    with (start.home / name).open("a") as file:
        file.write("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    done = start.start(start.script, "anna@moss.local")
    assert (done.returncode, "PRIVATER Schlüssel" in done.stderr) == (1, True)
    assert not start.calls("ssh") + start.calls("scp")
    assert not start.left()


def test_after_an_abort_nothing_is_left_on_the_pi(start):
    start.with_files()
    (start.folder / "hangs").touch()
    env = {"HOME": str(start.home), "TMPDIR": str(start.folder / "tmp")}
    process = subprocess.Popen(  # noqa: S603 - argv list
        [sys.executable, "-c", AT_A_TERMINAL, "/bin/sh", str(start.script), "anna@moss.local"],
        env=env,
        start_new_session=True,
    )
    end = time.monotonic() + 15
    while not (start.folder / "waits-now").exists():
        assert time.monotonic() < end
        time.sleep(0.05)
    assert os.listdir(start.folder / "shm")
    os.killpg(process.pid, signal.SIGINT)  # Ctrl-C reaches both, the script and `ssh`
    assert process.wait(timeout=15) == 130
    assert not start.left()


def test_a_pi_that_is_gone_is_told_with_the_way_to_clean_up(start):
    start.with_files()
    (start.folder / "gone").touch()
    done = start.start(start.script, "anna@moss.local")
    assert "ssh anna@moss.local rm -r /dev/shm/moss-setup." in done.stderr


def test_a_taken_port_no_pi_and_a_wrong_address_are_told(start):
    for address in ("", "moss.local", "-oProxyCommand=x@y", "a@-b", "a@b;c", "a@b@c", "a b@c"):
        done = start.start(start.script, address)
        assert (done.returncode, "NAME@moss.local" in done.stderr) == (1, True), address
    (start.folder / "taken").touch()
    done = start.start(start.script, "anna@moss.local")
    assert (done.returncode, "8765 ist auf diesem Mac belegt" in done.stderr) == (1, True)
    assert not start.calls("ssh")
    (start.folder / "taken").rename(start.folder / "free")
    (start.folder / "no-pi").touch()
    done = start.start(start.script, "anna@moss.local")
    assert (done.returncode, "Die Verbindung klappt nicht" in done.stderr) == (1, True)
    assert not start.left()
