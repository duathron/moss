"""The set-up of the Pi for the Mac that fetches the backups, in a folder (`pi_world`). `sshd` is a stand-in that reads
the files as the real one does, as far as this set-up asks. What the real one allows is in `tests/pi_system.py`."""

import subprocess
import sys

import pytest
from pi_world import PI, Pi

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


@pytest.fixture
def pi(tmp_path):
    pi = Pi(tmp_path)
    pi.set_up_done()
    (tmp_path / "etc/ssh/sshd_config.d").mkdir(parents=True)
    (tmp_path / "included").touch()
    pi._program(tmp_path / "bin/sshd", SSHD.replace("PYTHON", sys.executable).replace("WORLD", str(tmp_path)))
    pi._program(tmp_path / "bin/chgrp", "#!/bin/sh\n")
    # `moss` may enter only what everybody may; GNU find ends with an error when it cannot go back
    pi._program(tmp_path / "bin/runuser", '#!/bin/sh\n[ "$(pwd)" = / ] || exit 1\nshift 3\nexec "$@"\n')
    script = pi.deploy / "einrichten.d/20-abholen.sh"
    script.write_text(script.read_text().replace("/usr/sbin/sshd", f"{tmp_path}/bin/sshd"))
    pi.conf = tmp_path / "etc/ssh/sshd_config.d/00-moss-abholen.conf"
    pi.keys = tmp_path / "etc/ssh/moss-abholen.keys"
    return pi


def step(pi) -> subprocess.CompletedProcess[str]:
    return pi._run(["/bin/sh", str(pi.deploy / "einrichten.d/20-abholen.sh")], "")


def reloads(pi):
    return [call for call in pi.calls("systemctl") if call == ["try-reload-or-restart", "ssh.service"]]


def test_the_step_and_a_second_run_changes_nothing(pi):
    backup = pi.outbox / "moss-20270101T023000Z.db.gpg"
    backup.write_bytes(b"sealed")
    backup.chmod(0o600)
    done = step(pi)
    assert done.returncode == 0, done.stderr
    assert "Match User moss-abholen" in pi.conf.read_text()
    assert pi.outbox.stat().st_mode & 0o7777 == 0o2750
    assert backup.stat().st_mode & 0o777 == 0o640
    [user] = pi.calls("useradd")
    assert user[-1] == "moss-abholen"
    first = pi.conf.stat()
    assert step(pi).returncode == 0
    assert pi.conf.stat().st_mtime_ns == first.st_mtime_ns
    assert len(reloads(pi)) == 2  # also when nothing is new: the first run may have broken off before it
    assert [path.name for path in pi.conf.parent.iterdir()] == [pi.conf.name]


@pytest.mark.parametrize(
    ("line", "is_told"),
    [("", False), ("AllowUsers mika\n", True), ("AllowUsers mika\nAllowUsers moss-abholen\n", False)],
)
def test_an_ssh_for_chosen_users_only_is_named(pi, line, is_told):
    pi.conf.with_name("50-owner.conf").write_text(line)
    done = step(pi)
    assert done.returncode == 0, done.stderr
    assert ("muss dort auch moss-abholen stehen" in done.stdout) == is_told


def test_the_check_comes_before_the_reload(pi):
    assert step(pi).returncode == 0
    calls = [
        line for line in (pi.folder / "calls.jsonl").read_text().splitlines() if '"-t"' in line or "reload" in line
    ]
    assert '"-t"' in calls[0]
    assert "reload" in calls[1]


@pytest.mark.parametrize("old", ["", "# an older version\n"])
def test_lines_that_sshd_refuses_are_taken_back(pi, old):
    if old:
        pi.conf.write_text(old)
    (pi.deploy / "sshd-moss.conf").write_text("Broken yes\n")
    done = step(pi)
    assert done.returncode == 1
    assert "Für alle anderen gilt weiter, was vorher galt" in done.stderr
    assert (pi.conf.read_text() if old else pi.conf.exists()) == (old or False)


def test_lines_that_change_the_way_in_of_others_are_taken_back(pi):
    text = (pi.deploy / "sshd-moss.conf").read_text()
    (pi.deploy / "sshd-moss.conf").write_text(f"Port 2222\n{text}")
    assert step(pi).returncode == 1
    assert not pi.conf.exists()


def test_a_folder_that_sshd_does_not_read_is_noticed(pi):
    (pi.folder / "included").rename(pi.folder / "not-included")
    assert step(pi).returncode == 1
    assert not pi.conf.exists()


def test_an_ssh_that_was_already_broken_is_left_alone(pi):
    other = pi.conf.with_name("50-owner.conf")
    other.write_text("Broken yes\n")
    done = step(pi)
    assert done.returncode == 1
    assert "schon jetzt" in done.stderr
    assert not pi.conf.exists()
    assert not reloads(pi)


def test_a_link_in_the_outbox_leads_root_nowhere(pi):
    secret = pi.folder / "secret"
    secret.write_text("x")
    secret.chmod(0o600)
    (pi.outbox / "moss-20270101T023000Z.db.gpg").symlink_to(secret)
    assert step(pi).returncode == 0
    assert secret.stat().st_mode & 0o777 == 0o600


# ---- the key of the Mac

BODY = "AAAAC3NzaC1lZDI1NTE5AAAAI" + "M" * 43
LINE = 'restrict,command="/bin/sh {}/opt/moss/aktuell/deploy/pi/abholen.sh" ssh-ed25519 ' + BODY + " moss-abholen\n"


def test_the_key_gets_one_command_and_nothing_else(pi):
    path = pi.folder / "moss-abholen.pub"
    path.write_text(f"ssh-ed25519 {BODY} somebody@mac\n")
    done = pi.run("abholen-schluessel", str(path))
    assert done.returncode == 0, done.stderr
    assert pi.keys.read_text() == LINE.format(pi.folder)
    assert pi.keys.stat().st_mode & 0o777 == 0o644
    shipped = (PI / "befehle/abholen-schluessel.sh").read_text()
    assert "/opt/moss/aktuell/deploy/pi/abholen.sh" in shipped


@pytest.mark.parametrize(
    "text",
    [
        "-----BEGIN OPENSSH PRIVATE KEY-----\nx\n",
        f"ssh-ed25519 {BODY} a\nssh-ed25519 {BODY} b\n",
        f'command="sh" ssh-ed25519 {BODY}\n',
        f"ssh-ed25519 {BODY[:-1]}\n",
        "hello\n",
    ],
)
def test_no_other_line_becomes_a_key(pi, text):
    pi.keys.write_text("the old one\n")
    path = pi.folder / "brought"
    path.write_text(text)
    assert pi.run("abholen-schluessel", str(path)).returncode == 1
    assert pi.keys.read_text() == "the old one\n"
