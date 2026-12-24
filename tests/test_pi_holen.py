"""The Mac fetches the backups: `deploy/mac/holen.sh` and its set-up, in an empty HOME. `ssh`, `launchctl` and `sync`
are stand-ins, and the scripts find no other program than the ones linked here: nothing reaches the network,
`launchd` or the real iCloud Drive. The packet of the Pi comes from the real `deploy/pi/abholen.sh`, or is built to do
harm."""

import io
import os
import plistlib
import shutil
import subprocess
import tarfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pi_world import PI, ROOT

MAC = ROOT / "deploy/mac"
TOOLS = (
    "awk cat chmod cmp cp cut date dd dirname find grep head id ls mkdir mktemp mv rm sed sh sort ssh-keygen tar touch"
    " tr wc perl"
).split()
SSH = r"""#!/bin/sh
printf '%s\n' "$*" >>WORLD/ssh-calls
[ ! -e WORLD/ssh-says ] || { cat WORLD/ssh-says >&2; exit 255; }
for last; do :; done
case $last in moss-abholen@*) last="" ;; esac
[ ! -e WORLD/slow ] || exec /bin/sleep 15
if [ -z "$last" ] && [ -e WORLD/packet ]; then cat WORLD/packet && touch WORLD/all-taken; exit 0; fi
SSH_ORIGINAL_COMMAND=$last exec /bin/sh WORLD/abholen.sh
"""


def name(age: timedelta) -> str:
    return f"moss-{datetime.now(UTC) - age:%Y%m%dT%H%M%SZ}.db.gpg"


HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


class Mac:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.home = folder / "home"
        self.icloud = self.home / "Library/Mobile Documents/com~apple~CloudDocs"
        self.target = self.icloud / "moss-sicherung"
        self.own = self.home / "Library/Application Support/moss"
        self.outbox = folder / "var/lib/moss-ausgang"
        self.told = folder / "var/lib/moss-abholen/angekommen"
        self.bin = folder / "bin"
        for path in (self.icloud, self.outbox, self.told.parent, self.bin, self.home / ".ssh", folder / "tmp"):
            path.mkdir(parents=True)
        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.program("ssh", SSH.replace("WORLD", str(folder)))
        self.program("sync", "#!/bin/sh\n")
        # Nobody waits here. A Mac that has just woken up has its network after the wait.
        self.program(
            "sleep",
            f'#!/bin/sh\necho "$1" >>{folder}/waits\n[ ! -e {folder}/wakes ] || mv {folder}/ssh-says {folder}/said\n',
        )
        self.program(
            "launchctl",
            f'#!/bin/sh\necho "$*" >>{folder}/launchctl-calls\n[ "$1" != print ] || [ -e {folder}/loaded ]\n'
            f"[ $1 != bootstrap ] || touch {folder}/loaded\n",
        )
        text = (PI / "abholen.sh").read_text().replace("/var/lib/", f"{folder}/var/lib/")
        (folder / "abholen.sh").write_text(self.only_ours(text, "PATH=/usr/bin:/bin\n"))

    def program(self, tool: str, text: str) -> None:
        (self.bin / tool).write_text(text)
        (self.bin / tool).chmod(0o755)

    def only_ours(self, text: str, line: str) -> str:
        assert text.count(f"\n{line}") == 1
        return text.replace(f"\n{line}", f"\nPATH={self.bin}\n")

    def ready(self) -> Mac:
        self.own.mkdir(parents=True)
        (self.own / "pi").write_text("moss.local\n")
        return self

    def fetch(self, change: tuple[str, str] = ("", "")) -> subprocess.CompletedProcess[str]:
        text = (MAC / "holen.sh").read_text()
        assert not change[0] or text.count(change[0]) == 1
        script = self.folder / "holen.sh"
        script.write_text(self.only_ours(text.replace(*change) if change[0] else text, "PATH=/usr/bin:/bin\n"))
        return self.start(script)

    def start(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {"HOME": str(self.home), "TMPDIR": str(self.folder / "tmp")}
        return subprocess.run(
            ["/bin/sh", str(script), *args], env=env, capture_output=True, text=True, check=False, timeout=25
        )

    def on_the_pi(self, *ages: timedelta) -> list[str]:
        names = [name(age) for age in ages]
        for number, one in enumerate(names):
            (self.outbox / one).write_bytes(b"sealed" * (200 + number))
        return names

    def in_icloud(self) -> list[str]:
        return sorted(os.listdir(self.target)) if self.target.exists() else []


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path).ready()


def refused(done, *words):
    """One sentence, no raw message of a program beside it."""
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stderr == ""
    assert len(done.stdout.splitlines()) == 1
    for word in words:
        assert word in done.stdout


# ---- the good way


def test_what_the_pi_has_arrives_whole_and_the_pi_hears_it(mac):
    names = mac.on_the_pi(HOUR, DAY, 5 * DAY)
    done = mac.fetch()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Neu geholt: 3" in done.stdout
    assert mac.in_icloud() == sorted(names)
    for one in names:
        assert (mac.target / one).read_bytes() == (mac.outbox / one).read_bytes()
        assert (mac.target / one).stat().st_mode & 0o077 == 0
    assert mac.told.exists()
    assert not list((mac.folder / "tmp").iterdir())
    again = mac.fetch()
    assert again.returncode == 0
    assert "Neu geholt: 0" in again.stdout


def test_ssh_trusts_only_the_known_pi_and_takes_nothing_from_it(mac):
    mac.on_the_pi(HOUR)
    mac.fetch()
    calls = (mac.folder / "ssh-calls").read_text().splitlines()
    assert len(calls) == 2
    for call in calls:
        for word in ("-F /dev/null", "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "BatchMode=yes", " -T "):
            assert word in call
    assert calls[1].endswith("moss-abholen@moss.local angekommen")


# ---- a packet that wants to do harm

GOOD = name(2 * HOUR)
OTHER = name(3 * HOUR)


def packet(*files, form=tarfile.USTAR_FORMAT):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=form) as tar:
        for path, content, kind in files:
            info = tarfile.TarInfo(path)
            info.type = kind
            info.size = len(content) if kind == tarfile.REGTYPE else 0
            info.linkname = "" if kind == tarfile.REGTYPE else "/etc/passwd"
            tar.addfile(info, io.BytesIO(content))
    return out.getvalue()


def with_size(raw, size):
    """The same packet, but its first file claims another size."""
    return raw[:124] + b"%011o\0" % size + raw[136:]


FILE = (GOOD, b"x" * 3000, tarfile.REGTYPE)
WHOLE = packet(FILE, (OTHER, b"y" * 700, tarfile.REGTYPE))
HARM = {
    "a link": packet(FILE, (OTHER, b"", tarfile.SYMTYPE)),
    "a hard link": packet(FILE, (OTHER, b"", tarfile.LNKTYPE)),
    "a way out": packet(FILE, (f"../{OTHER}", b"y", tarfile.REGTYPE)),
    "an absolute path": packet(FILE, (f"/{OTHER}", b"y", tarfile.REGTYPE)),
    "a wrong name": packet(FILE, ("notes.txt", b"y", tarfile.REGTYPE)),
    "a name that goes on": packet(FILE, (f"{OTHER}.app", b"y", tarfile.REGTYPE)),
    "a second line in the name": packet(FILE, (f"{OTHER}\n../x", b"y", tarfile.REGTYPE)),
    "a day that does not exist": packet(FILE, ("moss-20261399T000000Z.db.gpg", b"y", tarfile.REGTYPE)),
    "a folder": packet(FILE, (OTHER, b"", tarfile.DIRTYPE)),
    "an empty file": packet(FILE, (OTHER, b"", tarfile.REGTYPE)),
    "a link with bytes behind it": WHOLE[:156] + tarfile.SYMTYPE + WHOLE[157:],
    "a size that is not true": with_size(WHOLE, 200_000_001),
    "a size below nothing": WHOLE[:124] + b"\xff" * 12 + WHOLE[136:],
    "cut off in a file": WHOLE[:2000],
    "cut off between two files": WHOLE[: 512 + 3072],
    "no packet at all": b"hello\n" * 200,
    "nothing": b"",
    "more than a hundred": packet(*[(GOOD, b"x", tarfile.REGTYPE)] * 101),
}


def test_the_built_packet_is_good_without_the_harm(mac):
    (mac.folder / "packet").write_bytes(WHOLE)
    assert mac.fetch().returncode == 0
    assert mac.in_icloud() == sorted([GOOD, OTHER])


@pytest.mark.parametrize("harm", HARM)
def test_a_packet_with_harm_leaves_nothing_in_icloud(mac, harm):
    (mac.folder / "packet").write_bytes(HARM[harm])
    before = sorted(str(path) for path in mac.home.rglob("*"))
    refused(mac.fetch(), "Ich habe nichts davon genommen")
    assert mac.in_icloud() == []
    assert not mac.told.exists()
    mac.target.rmdir()
    assert sorted(str(path) for path in mac.home.rglob("*")) == before


def test_a_packet_without_end_is_cut_and_refused(mac):
    (mac.folder / "packet").write_bytes(WHOLE + b"\0" * 1_000_000)
    refused(mac.fetch(("MAX_ALLES=2000000000", "MAX_ALLES=50000")), "zu groß")
    assert mac.in_icloud() == []
    assert not (mac.folder / "all-taken").exists()  # the transfer has ended at the limit, not only the check


def test_a_file_over_the_limit_is_refused(mac):
    (mac.folder / "packet").write_bytes(WHOLE)
    assert "MAX_DATEI=200000000 " in (MAC / "holen.sh").read_text()
    refused(mac.fetch(("MAX_DATEI=200000000", "MAX_DATEI=2999")), "zu groß")
    assert mac.in_icloud() == []


def test_a_full_folder_takes_nothing_more(mac):
    """A Pi that sends new names every hour must not fill iCloud."""
    names = mac.on_the_pi(HOUR, 2 * HOUR, 3 * HOUR)
    assert mac.fetch(("MAX_ZAHL=100 ", "MAX_ZAHL=3 ")).returncode == 0
    mac.on_the_pi(HOUR / 2)
    (mac.outbox / names[2]).rename(mac.folder / "gone")
    refused(mac.fetch(("MAX_ZAHL=100 ", "MAX_ZAHL=3 ")), "liegt zu viel")
    assert mac.in_icloud() == sorted(names)


def test_a_good_backup_is_never_written_over(mac):
    [one] = mac.on_the_pi(HOUR)
    mac.target.mkdir()
    (mac.target / one).write_bytes(b"the good one")
    refused(mac.fetch(), "Ich überschreibe nichts")
    assert (mac.target / one).read_bytes() == b"the good one"
    assert not mac.told.exists()


def test_a_damaged_older_backup_is_named_and_nothing_goes(mac):
    names = mac.on_the_pi(HOUR, DAY, 2 * DAY)
    old = [name(age * DAY) for age in (20, 21, 22)]
    mac.target.mkdir()
    for one in (*names[1:], *old):
        (mac.target / one).write_bytes(b"x")
    (mac.target / names[2]).write_bytes((mac.outbox / names[2]).read_bytes())
    done = mac.fetch()
    refused(done, "anderer Größe", names[1])
    assert names[2] not in done.stdout
    assert "Alles da" not in done.stdout
    assert mac.in_icloud() == sorted(names + old)
    assert (mac.target / names[1]).read_bytes() == b"x"
    assert mac.told.exists()  # the fresh one is whole
    (mac.target / names[1]).rename(mac.folder / "aside")
    assert "Alles da" in mac.fetch().stdout
    assert (mac.target / names[1]).read_bytes() == (mac.outbox / names[1]).read_bytes()


def test_a_day_in_the_future_beside_a_fresh_one_is_named(mac):
    names = mac.on_the_pi(HOUR, -3 * DAY)
    refused(mac.fetch(), "Die frische ist da", names[1])
    assert mac.in_icloud() == names[:1]
    assert mac.told.exists()


def test_a_false_day_in_the_future_is_not_taken_and_pushes_nothing_out(mac):
    mac.target.mkdir()
    old = [name(age * DAY) for age in (20, 21, 22)]
    for one in old:
        (mac.target / one).write_bytes(b"good")
    mac.on_the_pi(-2 * DAY, -3 * DAY, -4 * DAY)
    refused(mac.fetch(), "keine frische Sicherung", "Tag in der Zukunft")
    assert mac.in_icloud() == sorted(old)


# ---- `angekommen` only when it is true


def test_an_old_backup_is_fetched_but_not_reported(mac):
    names = mac.on_the_pi(27 * HOUR)
    refused(mac.fetch(), "älter als 26 Stunden")
    assert mac.in_icloud() == names
    assert not mac.told.exists()


def test_a_backup_of_25_hours_is_reported(mac):
    mac.on_the_pi(25 * HOUR)
    assert mac.fetch().returncode == 0
    assert mac.told.exists()


@pytest.mark.parametrize("day", ["2027-01-01 00:30", "2028-02-29 12:00", "2028-03-01 03:40", "2028-12-31 23:59"])
def test_the_age_is_right_on_every_day(mac, day):
    now = datetime.fromisoformat(f"{day}+00:00")
    mac.bin.joinpath("date").rename(mac.folder / "real-date")
    mac.program("date", f'#!/bin/sh\n[ "$1" != +%s ] || echo {now.timestamp():.0f}\n')
    for minutes, is_reported in ((26 * 60 + 1, False), (26 * 60 - 1, True)):
        one = f"moss-{now - timedelta(minutes=minutes):%Y%m%dT%H%M%SZ}.db.gpg"
        (mac.outbox / one).write_bytes(b"sealed")
        mac.fetch()
        assert mac.told.exists() == is_reported


def test_a_copy_that_breaks_off_leaves_no_backup_and_no_report(mac):
    mac.on_the_pi(HOUR)
    real = shutil.which("head")
    # the disk is full: of the file only a part arrives. The two limits of the transfer stay as they are.
    mac.bin.joinpath("head").rename(mac.folder / "real-head")
    mac.program("head", f'#!/bin/sh\n[ "$2" != 1200 ] || exec {real} -c 100\nexec {real} "$@"\n')
    refused(mac.fetch(), "nicht ganz ablegen")
    assert mac.in_icloud() == []
    assert not mac.told.exists()


# ---- five days away, and what may go


def test_after_five_days_all_is_fetched(mac):
    mac.target.mkdir()
    before = [name(age * DAY + HOUR) for age in (6, 7)]
    for one in before:
        (mac.target / one).write_bytes(b"good")
    names = mac.on_the_pi(*(age * DAY + HOUR for age in range(6)))
    assert "Neu geholt: 6" in mac.fetch().stdout
    assert mac.in_icloud() == sorted(before + names)


def test_only_own_old_files_go_and_never_the_last_three(mac):
    mac.target.mkdir()
    old = [name(age * DAY) for age in range(20, 40)]
    foreign = ["notes.txt", f"{name(50 * DAY)}.txt", f"copy of {name(50 * DAY)}", "moss-20200101.db.gpg"]
    for one in old + foreign:
        (mac.target / one).write_bytes(b"x")
    (mac.target / name(60 * DAY)).mkdir()
    folder = name(60 * DAY)
    new = mac.on_the_pi(HOUR)
    assert mac.fetch().returncode == 0
    assert set(mac.in_icloud()) == {*new, *old[:2], *foreign, folder}


def test_nothing_goes_when_a_day_lies_in_the_future(mac):
    mac.target.mkdir()
    there = [name(age * DAY) for age in (-3, 20, 21, 22, 23, 24)]
    for one in there:
        (mac.target / one).write_bytes(b"x")
    new = mac.on_the_pi(HOUR)
    assert mac.fetch().returncode == 0
    assert mac.in_icloud() == sorted(there + new)


# ---- nobody there


@pytest.mark.parametrize(
    ("ssh_says", "sentence"),
    [
        ("ssh: Could not resolve hostname moss.local\n", "Der Pi antwortet nicht"),
        ("ssh: connect to host moss.local port 22: Operation timed out\n", "Der Pi antwortet nicht"),
        (
            "@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.\n",
            "weist sich anders aus",
        ),
        ("moss-abholen@moss.local: Permission denied (publickey).\n", "Sein Schlüssel fehlt dort"),
        ("\x1b[2Jevil\n" * 5000, "Der Pi antwortet nicht"),
    ],
)
def test_no_way_to_the_pi_is_one_sentence_and_harms_nothing(mac, ssh_says, sentence):
    mac.target.mkdir()
    old = [name(age * DAY) for age in range(20, 26)]
    for one in old:
        (mac.target / one).write_bytes(b"x")
    (mac.folder / "ssh-says").write_text(ssh_says)
    done = mac.fetch()
    refused(done, sentence)
    assert "evil" not in done.stdout
    assert (mac.folder / "waits").exists() == (sentence == "Der Pi antwortet nicht")  # a known reason does not go away
    assert mac.in_icloud() == sorted(old)


def test_a_mac_that_has_just_woken_up_tries_once_more(mac):
    names = mac.on_the_pi(HOUR)
    (mac.folder / "ssh-says").write_text("ssh: connect to host moss.local port 22: No route to host\n")
    (mac.folder / "wakes").touch()
    assert "Alles da" in mac.fetch().stdout
    assert (mac.folder / "waits").read_text() == "60\n"
    assert mac.in_icloud() == names


def test_the_time_limit_holds_for_both_tries_together(mac):
    now = int(time.time())
    (mac.folder / "ssh-says").write_text("ssh: connect to host moss.local port 22: Operation timed out\n")
    mac.bin.joinpath("date").rename(mac.folder / "real-date")
    late = f"[ -e {mac.folder}/waits ] && echo {now + 100} || echo {now}"
    mac.program("date", f'#!/bin/sh\n[ "$1" != +%s ] || {{ {late}; }}\n')
    mac.bin.joinpath("perl").rename(mac.folder / "real-perl")
    mac.program("perl", f'#!/bin/sh\necho "$3" >>{mac.folder}/limits\nexec {mac.folder}/real-perl "$@"\n')
    mac.fetch()
    assert (mac.folder / "limits").read_text() == "1800\n1700\n"


def test_a_full_disk_of_the_mac_is_not_blamed_on_the_pi(mac):
    mac.on_the_pi(HOUR)
    real = mac.folder / "real-head"
    mac.bin.joinpath("head").rename(real)
    full = "echo head: No space left on device >&2; exit 1"
    mac.program("head", f'#!/bin/sh\ncase $2 in 2000000000 | 1000000) {full} ;; esac\nexec {real} "$@"\n')
    refused(mac.fetch(), "Die Platte dieses Mac ist voll")
    assert mac.in_icloud() == []


def test_a_pi_that_sends_without_end_is_left_after_a_time(mac):
    (mac.folder / "slow").touch()
    at = time.monotonic()
    refused(mac.fetch(("MAX_ZEIT=1800 ", "MAX_ZEIT=1 ")), "viel zu langsam")
    assert time.monotonic() - at < 10


def test_no_backup_on_the_pi_yet(mac):
    refused(mac.fetch(), "noch keine Sicherung")


def test_without_icloud_the_pi_is_not_even_asked(mac):
    mac.icloud.rename(mac.folder / "gone")
    refused(mac.fetch(), "iCloud Drive ist auf diesem Mac nicht da")
    assert not mac.icloud.exists()
    assert not (mac.folder / "ssh-calls").exists()


# ---- what the Pi gives away (deploy/pi/abholen.sh)


def test_the_pi_gives_only_its_backups(mac):
    names = mac.on_the_pi(HOUR)
    (mac.outbox / "moss-secret.txt").write_text("x")
    (mac.outbox / "moss-2026122\x1bT023000Z.db.gpg").write_text("x")  # the Mac would refuse the whole packet
    (mac.outbox / name(2 * HOUR)).symlink_to("/etc/passwd")
    done = subprocess.run(["/bin/sh", mac.folder / "abholen.sh"], capture_output=True, env={}, check=True, timeout=20)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        assert tar.getnames() == names


def test_the_pi_gives_the_newest_thirty(mac):
    """More than 100 nights without a deletion on the Pi: the Mac would take none of them."""
    names = mac.on_the_pi(*(HOUR + age * DAY for age in range(101)))
    assert "Alles da" in mac.fetch().stdout
    done = subprocess.run(["/bin/sh", mac.folder / "abholen.sh"], capture_output=True, env={}, check=True, timeout=20)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        assert tar.getnames() == sorted(names)[-30:]


@pytest.mark.parametrize("wish", ["sh", "angekommen; id", "angekommen ", " ", "/usr/lib/openssh/sftp-server", "$(id)"])
def test_the_pi_refuses_every_other_wish(mac, wish):
    mac.on_the_pi(HOUR)
    env = {"SSH_ORIGINAL_COMMAND": wish}
    done = subprocess.run(["/bin/sh", mac.folder / "abholen.sh"], capture_output=True, env=env, check=False, timeout=20)
    assert done.returncode == 1
    assert done.stdout == b""
    assert not mac.told.exists()


# ---- the set-up on the Mac


@pytest.fixture
def new_mac(tmp_path):
    mac = Mac(tmp_path)
    folder = tmp_path / "repo"
    folder.mkdir()
    for path in MAC.iterdir():
        text = path.read_text()
        if path.name == "einrichten.sh":
            text = mac.only_ours(text, "PATH=/usr/bin:/bin:/usr/sbin:/sbin\n")
        (folder / path.name).write_text(text)
    mac.script = folder / "einrichten.sh"
    return mac


def know_the_pi(mac, host="moss.local"):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", mac.folder / "host"], check=True, timeout=20)
    words = (mac.folder / "host.pub").read_text().split()
    (mac.home / ".ssh/known_hosts").write_text(f"{host} {words[0]} {words[1]}\n")


def snapshot(mac):
    return {
        path.relative_to(mac.home).as_posix(): (path.read_bytes(), path.stat().st_mode)
        for path in mac.home.rglob("*")
        if path.is_file()
    }


def test_the_set_up_and_a_second_run_changes_nothing(new_mac):
    know_the_pi(new_mac)
    done = new_mac.start(new_mac.script)
    assert done.returncode == 0, done.stderr
    assert (new_mac.own / "pi").read_text() == "moss.local\n"
    assert (new_mac.own / "holen.sh").read_bytes() == (MAC / "holen.sh").read_bytes()
    assert (new_mac.home / ".ssh/moss-abholen").stat().st_mode & 0o777 == 0o600
    first = snapshot(new_mac)
    assert new_mac.start(new_mac.script).returncode == 0
    assert snapshot(new_mac) == first
    calls = (new_mac.folder / "launchctl-calls").read_text()
    assert calls.count("bootstrap") == 1


def test_the_set_up_keeps_another_address(new_mac):
    know_the_pi(new_mac, "192.0.2.7")
    assert new_mac.start(new_mac.script, "192.0.2.7").returncode == 0
    assert new_mac.start(new_mac.script).returncode == 0
    assert (new_mac.own / "pi").read_text() == "192.0.2.7\n"


@pytest.mark.parametrize("address", ["-oProxyCommand=x", "a b", "x;id", "$(id)"])
def test_a_strange_address_is_refused(new_mac, address):
    know_the_pi(new_mac)
    assert new_mac.start(new_mac.script, address).returncode == 1
    assert not (new_mac.folder / "launchctl-calls").exists()


def test_an_unknown_pi_stops_the_set_up(new_mac):
    done = new_mac.start(new_mac.script)
    assert done.returncode == 1
    assert "kennt den Pi noch nicht" in done.stderr
    assert not (new_mac.home / ".ssh/moss-abholen").exists()


def test_the_job_runs_the_copy_every_hour_and_writes_a_log(new_mac):
    job = plistlib.loads((MAC / "de.moss.holen.plist").read_bytes())
    assert job["StartCalendarInterval"] == {"Minute": 17}  # not `StartInterval`: that one misses the time asleep
    assert set(job) == {"Label", "ProgramArguments", "StartCalendarInterval"}
    know_the_pi(new_mac)
    assert new_mac.start(new_mac.script).returncode == 0
    (new_mac.own / "holen.sh").write_text('echo "it ran in $HOME"\n')
    subprocess.run(job["ProgramArguments"], env={"HOME": str(new_mac.home)}, check=True, timeout=20)
    assert (new_mac.home / "Library/Logs/moss-holen.log").read_text() == f"it ran in {new_mac.home}\n"


def test_nothing_real_can_be_reached(mac):
    """The null control of this file: `launchctl` and `ssh` of the system are not on the path of the scripts."""
    path = {"PATH": str(mac.bin)}
    found = subprocess.run(
        ["/bin/sh", "-c", "command -v ssh launchctl"], env=path, capture_output=True, text=True, check=False, timeout=20
    ).stdout.split()
    assert found
    assert all(one.startswith(str(mac.bin)) for one in found)
