"""`deploy/pi/einrichten.sh` in a folder, with stand-ins for the system (`pi_world`). No data is ever overwritten."""

import pytest
from pi_world import DAMAGED, Pi

PASSWORD = "laterne-7\n"


@pytest.fixture
def pi(tmp_path):
    pi = Pi(tmp_path)
    pi.before_set_up()
    return pi


def formatted(pi):
    return [args[-1] for args in pi.calls("cryptsetup") if args[0] == "luksFormat"]


def test_the_memory_limits_need_one_line_and_a_restart(pi):
    pi.controllers.write_text("cpuset cpu io pids\n")
    done = pi.set_up()
    assert done.returncode == 0, done.stderr
    assert "sudo reboot" in done.stdout
    assert pi.cmdline.read_text() == "console=tty1 root=PARTUUID=1-2 quiet cgroup_enable=memory\n"
    assert not formatted(pi)  # the rest waits for the second run
    again = pi.set_up()  # started twice without a restart
    assert again.returncode == 0
    assert pi.cmdline.read_text() == "console=tty1 root=PARTUUID=1-2 quiet cgroup_enable=memory\n"
    assert (pi.folder / "boot/firmware/cmdline.txt.vor-moss").read_text() == "console=tty1 root=PARTUUID=1-2 quiet\n"


def test_the_wait_for_the_clock_comes_with_its_package(pi):
    assert pi.set_up(PASSWORD * 2).returncode == 0
    assert ["enable", "systemd-time-wait-sync.service"] in pi.calls("systemctl")
    install = next(args for args in pi.calls("apt-get") if "install" in args)
    assert "systemd-timesyncd" in install  # not every system has it: Ubuntu 26.04 comes with chrony


def test_a_strange_boot_file_is_left_alone(pi):
    pi.controllers.write_text("cpu\n")
    pi.cmdline.write_text("one\ntwo\n")
    assert pi.set_up().returncode == 1
    assert pi.cmdline.read_text() == "one\ntwo\n"


def test_the_whole_set_up_and_a_second_run_changes_nothing(pi):
    done = pi.set_up(PASSWORD * 2)
    assert done.returncode == 0, done.stderr
    first = pi.image.read_text()
    assert first == "luks laterne-7\nnew file system"
    assert (pi.data / "chat/.config/moss/signal").is_dir()
    assert (pi.folder / "etc/systemd/system/moss.target").is_file()
    assert (pi.folder / "opt/moss/aktuell/deploy/pi/moss-dienst").is_file()
    assert "laterne" not in (pi.folder / "calls.jsonl").read_text()
    again = pi.set_up()  # asks for nothing: the area is open
    assert again.returncode == 0, again.stderr
    assert pi.image.read_text() == first
    assert len(formatted(pi)) == 1


def test_after_a_restart_the_area_is_opened_and_not_made_anew(pi):
    assert pi.set_up(PASSWORD * 2).returncode == 0
    first = pi.image.read_text()
    pi.data.rename(pi.folder / "inside")  # what a restart leaves: the area is shut, the folder is empty
    pi.data.mkdir()
    (pi.folder / "mounted").rename(pi.folder / "was-mounted")
    (pi.folder / "dev/moss-neu").rename(pi.folder / "dev/gone")
    assert pi.set_up("falsch\n").returncode != 0
    assert not list(pi.data.iterdir())  # nothing is written into the empty folder
    (pi.folder / "fsck").write_text("4")
    done = pi.set_up(PASSWORD)
    assert (done.returncode, done.stderr) == (1, DAMAGED.format(4))
    assert not (pi.folder / "dev/moss").exists()
    assert not list(pi.data.iterdir())
    (pi.folder / "fsck").write_text("1")  # repaired
    done = pi.set_up(PASSWORD)
    assert done.returncode == 0, done.stderr
    assert pi.image.read_text() == first
    assert len(formatted(pi)) == 1


def test_a_set_up_that_broke_off_starts_again_and_never_formats_the_real_file(pi):
    (pi.folder / "break-mkfs").touch()
    assert pi.set_up(PASSWORD * 2).returncode != 0
    assert not pi.image.exists()  # this name says that it is whole
    (pi.folder / "break-mkfs").rename(pi.folder / "mended")
    done = pi.set_up(PASSWORD * 2)
    assert done.returncode == 0, done.stderr
    assert pi.image.read_text() == "luks laterne-7\nnew file system"
    assert set(formatted(pi)) == {f"{pi.image}.neu"}


def test_data_beside_a_shut_area_stops_the_set_up(pi):
    (pi.data / "daten").mkdir(parents=True)
    (pi.data / "daten/moss.db").write_text("alt")
    done = pi.set_up(PASSWORD * 2)
    assert done.returncode == 1
    assert "Ich ändere nichts" in done.stderr
    assert not formatted(pi)
    assert (pi.data / "daten/moss.db").read_text() == "alt"
