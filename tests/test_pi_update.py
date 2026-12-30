"""`mossd update`, `mossd rollback` and `mossd monthly` in a folder (`pi_world`): real git, real gpg and the real moss
in several versions; systemd, apt and Homebrew are stand-ins. No network: the versions come from a folder beside it."""

import contextlib
import copy
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import date
from pathlib import Path

import pytest
from pi_terminal import paste
from pi_world import GIT, Pi
from release_world import valid_artifact
from signal_world import JONAS, MIKA

from moss import release, store

GPG = shutil.which("gpg")
NEW_SCHEMA = {
    "src/moss/store.py": ("\n)\n\n\nHARDENING", '\n    ("CREATE TABLE later (x TEXT) STRICT",),\n)\n\n\nHARDENING')
}
NEW_WORDS = {"src/moss/parse.py": ("", "\n# another rule\n")}
NOW = len(store.MIGRATIONS)


@pytest.fixture(scope="module")
def public_key():
    if GPG is None:
        pytest.skip("no gpg")
    home = Path(tempfile.mkdtemp(prefix="pi-", dir="/tmp"))
    env = {"GNUPGHOME": str(home), "PATH": os.environ["PATH"]}
    command = [GPG, "--batch", "--passphrase", "", "--quick-generate-key", "moss-backup", "default", "default", "never"]
    subprocess.run(command, env=env, check=True, capture_output=True, timeout=25)
    command = [GPG, "--batch", "--armor", "--export", "moss-backup"]
    yield subprocess.run(command, env=env, check=True, capture_output=True, timeout=25).stdout
    subprocess.run(["gpgconf", "--kill", "all"], env=env, check=False, timeout=20)
    shutil.rmtree(home)


def a_pi(folder, public_key):
    pi = Pi(folder)
    pi.set_up_done()
    pi.first = pi.with_versions()
    (pi.folder / "etc/moss/sicherung.asc").write_bytes(public_key)
    conn = store.open_store(pi.data / "daten/moss.db")
    conn.execute("INSERT INTO member (channel, address, role) VALUES ('signal', ?, 'parent')", (MIKA,))
    conn.close()
    (pi.folder / "runs").write_text(pi.first)
    return pi


@pytest.fixture(scope="module")
def made(tmp_path_factory, public_key):
    """Each state of the device is made once and copied for each test, always to the same place: the scripts hold it."""
    root = tmp_path_factory.mktemp("made")
    place, kept = root / "pi", {}

    def put_in_place(name, change=None):
        if place.exists():
            place.rename(root / f"used-{len(list(root.iterdir()))}")
        if name not in kept:
            pi = put_in_place("first") if change else a_pi(place, public_key)
            if change:
                pi.new = change(pi)
            shutil.copytree(place, root / name, symlinks=True)
            kept[name] = pi
        else:
            shutil.copytree(root / name, place, symlinks=True)
        return copy.copy(kept[name])

    return put_in_place


@pytest.fixture
def pi(made):
    return made("first")


@pytest.fixture
def broken(made):
    """After an update to a version that gives no sign of life."""
    return made("broken", after_a_broken_version)


@pytest.fixture
def rebuilt(made):
    """After an update that has rebuilt the database, and with an entry that came later."""
    return made("rebuilt", after_a_new_schema)


def after_a_broken_version(pi):
    new = pi.publish("kaputt", {"broken": ("", "x")})
    assert pi.run("update", typed="ja\n").returncode == 1
    return new


def good(done):
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def asked(pi, name, question):
    with contextlib.closing(sqlite3.connect(pi.data / "daten" / name)) as conn:
        return conn.execute(question).fetchall()


def people(pi, name="moss.db"):
    return [address for (address,) in asked(pi, name, "SELECT address FROM member ORDER BY id")]


def schema(pi, name="moss.db"):
    return asked(pi, name, "PRAGMA user_version")[0][0]


def is_whole(pi, commit):
    """This version runs, and every part of it is the one of this version."""
    folder = pi.folder / "opt/moss" / commit
    units = {path.relative_to(folder / "deploy/pi/units") for path in (folder / "deploy/pi/units").rglob("*.*")}
    system = pi.folder / "etc/systemd/system"
    assert (pi.folder / "opt/moss/aktuell").readlink() == folder
    assert {path.relative_to(system) for path in system.rglob("*.*")} == units
    assert all((system / one).is_dir() or same(system / one, folder / "deploy/pi/units" / one) for one in units)
    head = subprocess.run(
        ["git", "-C", pi.folder / "opt/moss/repo", "rev-parse", "HEAD"], capture_output=True, timeout=9
    )
    assert head.stdout.decode().strip() == commit
    assert not (pi.folder / "opt/moss/unfertig").exists()
    assert pi.running() == commit
    return True


def same(one, two):
    return one.read_bytes() == two.read_bytes()


def stops(pi):
    return [call for call in pi.calls("systemctl") if call[0] == "stop" and "moss.target" in call]


# ---- update


def test_an_update_shows_what_is_new_and_asks(pi):
    pi.publish("Erinnerungen \x1b[2K\x9b2K\u202ekommen pünktlicher", {"README": ("", "neu")})
    pi.publish("Noch etwas")
    done = pi.run("update", typed="nein\n")
    assert done.returncode == 1
    assert "Erinnerungen [2K2Kkommen pünktlicher" in done.stdout  # nothing can hide a line on the screen
    assert "Noch etwas" in done.stdout
    assert is_whole(pi, pi.first)
    assert not stops(pi)
    assert not list(pi.outbox.iterdir())


def test_every_command_names_the_versions_in_the_same_way(pi):
    def name(commit):
        day = subprocess.run([*GIT, "-C", up, "show", "-s", "--format=%cs", commit], capture_output=True, timeout=9)
        return f"{commit[:7]} vom {date.fromisoformat(day.stdout.decode().strip()):%d.%m.%Y}"

    up = pi.folder / "upstream"
    new, old = name(pi.publish("neu")), name(pi.first)
    done = pi.run("update", typed="ja\n")
    said = good(done)
    assert f"\nJetzt: {old}\nNeu: {new}\n" in said
    assert f"Jetzt umstellen auf {new}?" in done.stderr
    assert f"Fertig. Umgestellt von {old} auf {new}." in said
    assert f"neueste Version: {new}." in good(pi.run("update"))
    assert f"\nVersion:          {new}\n" in pi.run("status").stdout
    done = pi.run("rollback", typed="ja\n")
    said = good(done)
    assert said.startswith(f"Jetzt: {new}\nZurück auf: {old}\n")
    assert f"Zurück auf {old}?" in done.stderr
    assert f"Fertig. Zurückgestellt von {new} auf {old}." in said
    assert is_whole(pi, pi.first)


def test_no_pager_holds_up_an_update_at_a_terminal(pi):
    """The one of the Pi waits for a key when it does not know the terminal."""
    for name in ("less", "pager"):  # the default of git on the Mac and on Debian
        (pi.folder / "bin" / name).write_text("#!/bin/sh\necho 'Press RETURN to continue'\nexec cat\n")
        (pi.folder / "bin" / name).chmod(0o755)
    pi.publish("Noch etwas", {"README": ("", "neu")})
    home = pi.folder / "home"
    home.mkdir()
    screen, _ = paste(home, f"{pi.deploy}/mossd update", ["nein\n"], "Jetzt umstellen auf")
    assert "1 file changed" in screen
    assert "Press RETURN" not in screen


def test_nothing_of_the_new_version_runs_before_the_yes(pi):
    trap = 'raise SystemExit("ran")\n'
    pi.publish("x", {"src/moss/__init__.py": ("", trap), "deploy/pi/db_copy.py": ("", trap)})
    assert "ran" not in "".join(run_twice(pi, "nein\n"))
    assert is_whole(pi, pi.first)


def run_twice(pi, typed):
    for _ in range(2):
        done = pi.run("update", typed=typed)
        yield done.stdout + done.stderr


def test_a_rewritten_main_is_refused(pi):
    up = pi.folder / "upstream"
    subprocess.run([*GIT, "-C", up, "checkout", "-q", "--orphan", "other"], check=True, timeout=20)
    subprocess.run([*GIT, "-C", up, "commit", "-q", "-m", "umgeschrieben"], check=True, timeout=20)
    subprocess.run([*GIT, "-C", up, "branch", "-q", "-M", "main"], check=True, timeout=20)
    done = pi.run("update", typed="ja\nja\nja\n")
    assert done.returncode == 1
    assert "baut nicht auf der auf" in done.stderr
    assert is_whole(pi, pi.first)


def test_without_the_net_nothing_changes(pi):
    (pi.folder / "upstream").rename(pi.folder / "away")
    done = pi.run("update", typed="ja\n")
    assert done.returncode == 1
    assert "Nichts geändert, moss läuft weiter" in done.stderr
    assert is_whole(pi, pi.first)


def artifact(folder, **over):
    return json.dumps(valid_artifact(release.src_sha256(folder / "src/moss"), **over))


def has_release(pi):
    path = pi.data / "chat/.config/moss/claude-release.json"
    path.write_text(artifact(pi.folder / "upstream"))
    path.chmod(0o600)
    return path


RULES = {"src/moss/release.py": ('"correct_pct": 90', '"correct_pct": 91')}


@pytest.mark.parametrize("files", [RULES])
def test_a_release_that_no_longer_counts_is_said_before_the_yes(pi, files):
    has_release(pi)
    pi.publish("andere Worte", files)
    done = pi.run("update", typed="nein\n")
    assert done.returncode == 1
    assert "Danach hilft Claude beim Verstehen erst wieder mit einer neuen Freigabe" in done.stdout
    assert not stops(pi)
    assert is_whole(pi, pi.first)


def test_the_old_release_comes_with_the_way_back(pi):
    file = has_release(pi)
    old = file.read_text()
    new = pi.publish("andere Worte", NEW_WORDS)
    brought = pi.folder / "brought.json"
    brought.write_text(artifact(pi.folder / "upstream"))
    good(pi.run("update", typed="ja\n"))
    good(pi.run("set", "claude-release", str(brought)))
    assert is_whole(pi, new)
    assert file.read_text() == brought.read_text() != old
    good(pi.run("rollback", typed="ja\n"))
    assert is_whole(pi, pi.first)
    assert file.read_text() == old
    assert file.stat().st_mode & 0o777 == 0o600


def spoil(pi):
    """An entry that moss cannot read: its head without its content."""
    with contextlib.closing(sqlite3.connect(pi.data / "daten/moss.db")) as conn:
        conn.execute(
            "INSERT INTO entry (kind, status, created_by, private, health, created_at)"
            " VALUES ('plan', 'proposed', 1, 0, 0, 1798000000)"
        )
        conn.commit()


@pytest.mark.parametrize("answer", ["nein", "ja"])
def test_one_bad_entry_does_not_forbid_its_own_repair(pi, answer):
    spoil(pi)
    new = pi.publish("Reparatur")
    done = pi.run("update", typed=f"ja\n{answer}\n")
    assert "Die Sicherung ist geschrieben, aber mit ihr stimmt etwas nicht" in done.stderr
    assert len(list(pi.outbox.iterdir())) == 1
    assert is_whole(pi, new if answer == "ja" else pi.first)
    assert bool(stops(pi)) == (answer == "ja")


STEP = """if [ "${1:-}" = --look ]; then
    [ -e /etc/moss/neu ] || { echo "neuer Schritt"; exit 1; }
    exit 0
fi
[ ! -e /etc/moss/kaputt ] || exit 1
touch /etc/moss/neu
"""


@pytest.mark.parametrize("answers", ["ja", "nein", "", "fails"])
def test_the_step_that_belongs_to_a_version_is_offered_at_the_end(pi, answers):
    pi.with_homebrew()
    pi.with_sshd()
    pi.controllers.write_text("cpuset cpu io memory pids\n")
    (pi.folder / "user").touch()
    good(pi.set_up())
    new = pi.publish("neu", {"deploy/pi/setup.d/30-neu.sh": ("", pi.moved(STEP))})
    if answers == "fails":
        (pi.folder / "etc/moss/kaputt").touch()
    done = pi.run("update", typed=f"ja\n{answers.replace('fails', 'ja')}\n")
    assert is_whole(pi, new)  # whatever comes of the step: the update has worked
    assert (done.returncode, (pi.folder / "etc/moss/neu").exists()) == (int(answers == "fails"), answers == "ja")
    assert ("sudo mossd setup" in done.stdout + done.stderr) == (answers != "ja")
    assert ("neuer Schritt: sudo mossd setup" in pi.run("status").stdout) == (answers != "ja")
    assert "Sprachmodell" not in done.stdout  # that one is voluntary: only the guide offers it


def test_after_a_failed_update_the_guide_leads_back(broken):
    done = broken.run("setup", typed="ja\nja\n")
    assert "sudo mossd rollback" in done.stdout
    assert "== Abgebrochenes" in done.stdout
    assert is_whole(broken, broken.first)
    assert "Mach mit ihr weiter: sudo mossd setup" in done.stderr  # the rest belongs to the other version


def test_another_window_that_starts_the_old_version_does_not_count(pi):
    new = pi.publish("neu")
    (pi.folder / "second-window").touch()
    good(pi.run("update", typed="ja\n"))
    assert is_whole(pi, new)


def test_a_window_that_is_gone_does_not_hold_the_lock_for_ever(pi):
    pi.publish("neu")
    script = pi.deploy / "mossd"
    script.write_text(script.read_text().replace("\nFRIST=900 ", "\nFRIST=1 "))
    env = {"HOME": str(pi.folder / "run"), "PATH": os.environ["PATH"], "LC_ALL": "C.UTF-8"}
    left = subprocess.Popen([script, "update"], env=env, stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    left.stdin.write("j")  # typed, but never sent with Enter
    left.stdin.flush()
    assert left.wait(timeout=20) == 1
    assert "Keine Antwort" in left.stderr.read()
    assert is_whole(pi, pi.first)


def test_what_other_commands_stopped_runs_again_in_spite_of_the_marker(broken):
    done = broken.run("find", "id", typed="")
    assert "mossd rollback" in done.stderr
    assert ["start", "--no-block", "moss-bridge.service"] in broken.calls("systemctl")
    assert broken.calls("systemctl")[-1] != ["start", "--no-block", "moss.target"]


def test_a_swap_that_was_cut_off_comes_first(pi):
    folder = pi.data / "daten"
    (folder / "moss.db").rename(folder / "moss.db.alt-20261224T000000Z")
    for command in (["update"], ["add", "parent"]):
        done = pi.run(*command, typed=f"{JONAS}\n")
        assert (done.returncode, "Zuerst: sudo mossd swap" in done.stderr) == (1, True)
    assert not (folder / "moss.db").exists()


def test_a_failed_backup_means_no_update(pi):
    pi.publish("neu")
    (pi.folder / "etc/moss/sicherung.asc").rename(pi.folder / "key")
    done = pi.run("update", typed="ja\n")
    assert done.returncode == 1
    assert "darum kein Update" in done.stderr
    assert not stops(pi)
    assert is_whole(pi, pi.first)


def test_a_failed_copy_means_no_update_and_the_old_version_starts_again(pi):
    new = pi.publish("neu")
    (pi.data / f"daten/moss.db.vor-{new}").mkdir()  # as good as a full disk
    done = pi.run("update", typed="ja\n")
    assert done.returncode == 1
    assert "darum kein Update" in done.stderr
    assert stops(pi)
    assert is_whole(pi, pi.first)


def test_a_new_version_that_does_not_live_names_the_way_back(broken):
    assert broken.running() == broken.new
    for command in ("start", "update", "monthly"):  # none of them hides what has happened
        done = broken.run(command)
        assert (done.returncode, done.stderr.count("mossd rollback")) == (1, 1)


def test_a_late_sign_of_life_ends_the_update(broken):
    """The internet was away. The new version needs no way back."""
    (broken.data / "leben/moss").write_text("1800000000")
    assert "rollback" not in broken.run("status").stderr
    assert is_whole(broken, broken.new)


# ---- and back


def test_locks_that_git_has_left_do_not_block_the_way_back(broken):
    pi = broken
    git = pi.folder / "opt/moss/repo/.git"
    for name in ("index.lock", "HEAD.lock", "refs/moss/main.lock"):
        (git / name).touch()
    good(pi.run("rollback", typed="ja\n"))
    assert is_whole(pi, pi.first)
    (git / "refs/moss/main.lock").touch()
    assert "kaputt" in pi.run("update", typed="nein\n").stdout
    assert (pi.folder / "opt/moss" / pi.new).is_dir()


def test_a_broken_clone_does_not_block_the_way_back(broken):
    (broken.folder / "opt/moss/repo/.git/HEAD").write_text("nothing")
    done = broken.run("rollback", typed="ja\n")
    assert f"auf {broken.first[:7]} (Tag nicht zu sehen)." in good(done)
    assert "ließ sich nicht umstellen" in done.stderr
    assert broken.running() == broken.first


def test_the_way_back_asks_the_old_version_with_its_own_helper(pi):
    up = pi.folder / "upstream"
    for path in (*(up / "src/moss").rglob("*.py"), up / "deploy/pi/db_copy.py"):
        path.write_text(path.read_text().replace("_open_file", "_open_checked"))
    pi.publish("umbenannt")
    good(pi.run("update", typed="ja\n"))
    good(pi.run("rollback", typed="ja\n"))
    assert is_whole(pi, pi.first)


def test_a_copy_that_is_gone_after_the_yes_ends_with_the_new_version(rebuilt):
    pi, new = rebuilt, rebuilt.new
    assert power_goes(pi, "rollback", "swap.sh")
    (pi.data / f"daten/moss.db.vor-{new}").rename(pi.folder / "gone")
    done = pi.run("rollback")
    assert "es bleibt bei der neuen Version" in done.stderr
    good(pi.run("start"))
    assert is_whole(pi, new)
    assert people(pi) == [MIKA, JONAS]


def test_what_came_after_the_update_stays_on_the_way_back(pi):
    pi.publish("neu", {"deploy/pi/units/moss-neu.timer": ("", "[Timer]\n")})
    good(pi.run("update", typed="ja\n"))
    good(pi.run("add", "parent", typed=f"{JONAS}\n"))
    assert "Vor dieser Version" not in (said := good(pi.run("rollback", typed="ja\n")))
    assert "FEHLT" not in said
    assert is_whole(pi, pi.first)  # also the file that only the new version had is gone
    assert people(pi) == [MIKA, JONAS]
    done = pi.run("rollback", typed="ja\n")
    assert "gibt es hier keine andere" in done.stderr


def after_a_new_schema(pi):
    new = pi.publish("andere Datenbank", NEW_SCHEMA)
    good(pi.run("update", typed="ja\n"))
    assert schema(pi) == NOW + 1
    good(pi.run("add", "parent", typed=f"{JONAS}\n"))
    return new


def test_without_the_copy_a_rebuilt_database_stays(rebuilt):
    pi, new = rebuilt, rebuilt.new
    (pi.data / f"daten/moss.db.vor-{new}").rename(pi.folder / "gone")
    done = pi.run("rollback", typed="ja\n")
    assert done.returncode == 1
    assert "sudo mossd restore" in done.stderr
    assert is_whole(pi, new)
    assert people(pi) == [MIKA, JONAS]


def test_old_copies_go_after_seven_days_and_nothing_else(pi):
    line = next(line for line in (pi.deploy / "units/moss-backup.service").read_text().splitlines() if "/find " in line)
    folder = pi.data / "daten"
    names = {"moss.db.vor-a": 8, "moss.db.vor-b.part": 8, "moss.db.vor-c": 6, "moss.db.alt-20260101T000000Z": 99}
    for name, days in names.items():
        (folder / name).touch()
        at = (folder / name).stat().st_mtime - days * 86400
        os.utime(folder / name, (at, at))
    os.utime(folder / "moss.db", (0, 0))
    subprocess.run(line.split("=", 1)[1].split(), check=True, timeout=20)
    assert {path.name for path in folder.glob("moss.db*")} >= {
        "moss.db",
        "moss.db.vor-c",
        "moss.db.alt-20260101T000000Z",
    }
    assert not (folder / "moss.db.vor-a").exists()
    assert not (folder / "moss.db.vor-b.part").exists()


# ---- the power goes in the middle


def power_goes(pi, command, spot):
    """`command` with the yes given, cut off before its call with `spot` to the system. Then the power is back."""
    (pi.folder / "cut").write_text(spot)
    pi.run(command, typed="ja\n")
    was_cut = (pi.folder / "cut").read_text() == "gone"
    (pi.folder / "cut").rename(pi.folder / "was-cut")
    if (pi.folder / "runs").exists():
        (pi.folder / "runs").rename(pi.folder / "ran")
    return was_cut


def get_up(pi):
    """What the owner does: open, and then only what the sentence says."""
    done = pi.run("unlock")
    if done.returncode == 0:
        return "unlock"
    [command] = re.findall(r"Tippe: sudo mossd (\w+)", done.stderr)
    good(pi.run(command, typed="ja\n"))
    return command


@pytest.mark.parametrize(
    "spot",
    [
        "unfertig.neu",
        "daemon-reload",
    ],
)
def test_an_update_that_is_cut_off_loses_nothing(pi, spot):
    new = pi.publish("andere Datenbank", NEW_SCHEMA)
    assert power_goes(pi, "update", spot)
    command = get_up(pi)
    assert is_whole(pi, pi.first if command == "rollback" else pi.running())
    assert people(pi) == [MIKA]
    assert schema(pi) == (NOW if pi.running() == pi.first else NOW + 1)
    assert pi.running() in (pi.first, new)


@pytest.mark.parametrize(
    "spot",
    [
        "aktuell.neu",
        "swap.sh",
    ],
)
def test_a_way_back_that_is_cut_off_loses_nothing(rebuilt, spot):
    pi, new = rebuilt, rebuilt.new
    assert power_goes(pi, "rollback", spot)
    get_up(pi)
    assert is_whole(pi, pi.running())
    if pi.running() == new:
        assert people(pi) == [MIKA, JONAS]
    else:
        assert (people(pi), schema(pi)) == ([MIKA], NOW)
        [aside] = [path.name for path in (pi.data / "daten").glob("moss.db.alt-*Z")]
        assert people(pi, aside) == [MIKA, JONAS]


@pytest.mark.parametrize("state", ["two names", "gone", "gone, wal moved", "in place"])
def test_a_swap_that_was_cut_off_is_finished_by_the_same_command(pi, state):
    """The states of docs/backup.md, step 4, each with the newest entries of the old database in its `-wal`."""
    folder = pi.data / "daten"
    db, new, old = folder / "moss.db", folder / "zurueckgeholt.db", folder / "moss.db.alt-20261224T000000Z"
    shutil.copy(db, new)
    wal, old_wal = folder / "moss.db-wal", folder / f"{old.name}-wal"
    wal.write_bytes(b"the last entries")
    os.link(db, old)
    if state != "two names":
        db.unlink()
    if state in ("gone, wal moved", "in place"):
        wal.rename(old_wal)
    if state == "in place":
        os.link(new, db)
    assert "jetzt fertig" in good(pi.run("swap", typed="ja\n"))
    assert not new.exists()
    assert db.stat().st_nlink == old.stat().st_nlink == 1
    assert not same_inode(db, old)
    assert old_wal.read_bytes() == b"the last entries"  # never beside the new one
    assert people(pi) == [MIKA]
    assert is_whole(pi, pi.first)


def same_inode(one, two):
    return one.stat().st_ino == two.stat().st_ino


# ---- once a month


BREW = """#!/bin/sh
echo "$HOMEBREW_NO_INSTALL_CLEANUP $*" >>"WORLD/brew.txt"
here=WORLD/home/linuxbrew/.linuxbrew
case $1 in
    update) test ! -e WORLD/no-brew ;;
    upgrade)
        test ! -e WORLD/no-upgrade || exit 1
        mkdir -p "$here/Cellar/signal-cli/2/bin"
        cp WORLD/new-bridge "$here/Cellar/signal-cli/2/bin/signal-cli"
        ln -sfn ../Cellar/signal-cli/2/bin/signal-cli "$here/bin/signal-cli" ;;
    cleanup) mv "$here/Cellar/signal-cli/1" "$here/cleaned" ;;
esac
"""


@pytest.fixture
def month(pi):
    """Homebrew with the bridge in version 1; an upgrade brings version 2, which answers or not."""
    brew = pi.folder / "home/linuxbrew/.linuxbrew"
    old = brew / "Cellar/signal-cli/1/bin/signal-cli"
    old.parent.mkdir(parents=True)
    (brew / "bin").mkdir()
    (pi.folder / "opt/moss/signal-cli").rename(old)
    old.write_text(old.read_text() + "# answers\n")
    (pi.folder / "opt/moss/signal-cli").symlink_to(old)
    (brew / "bin/signal-cli").symlink_to("../Cellar/signal-cli/1/bin/signal-cli")
    (brew / "bin/brew").write_text(BREW.replace("WORLD", str(pi.folder)))
    (brew / "bin/brew").chmod(0o755)
    (pi.folder / "new-bridge").write_text("#!/bin/sh\n# answers\n")
    (pi.folder / "new-bridge").chmod(0o755)
    pi.old, pi.new = old, brew / "Cellar/signal-cli/2/bin/signal-cli"
    pi.done = pi.folder / "etc/moss/monat"
    return pi


def bridge(pi):
    return (pi.folder / "opt/moss/signal-cli").readlink()


def test_the_month_renews_all_and_cleans_up_last(month):
    assert "Fertig" in good(month.run("monthly", typed="ja\nnein\n"))
    assert bridge(month) == month.new
    assert month.done.exists()
    said = [line.split()[1:] for line in (month.folder / "brew.txt").read_text().splitlines()]
    assert said == [
        ["update"],
        ["unpin", "signal-cli"],
        ["upgrade", "signal-cli", "python@3.14"],
        ["pin", "signal-cli"],
        ["cleanup", "signal-cli", "python@3.14"],
    ]
    assert month.running() == month.first
    assert not (month.folder / "opt/moss/signal-cli.vorher").is_symlink()
    assert not [call for call in month.calls("systemctl") if call[0] == "reboot"]


@pytest.mark.parametrize("missing", ["no-net", "no-brew"])
def test_without_the_net_the_month_changes_nothing(month, missing):
    (month.folder / missing).touch()
    done = month.run("monthly", typed="ja\n")
    assert done.returncode == 1
    assert "Nichts geändert, moss läuft weiter" in done.stderr
    assert not stops(month)


def test_the_new_bridge_stays_when_the_old_one_does_not_answer_either(month):
    """No internet just then. The new one has rebuilt the data of the account, the old one can never read them again."""
    (month.folder / "new-bridge").write_text("#!/bin/sh\n# answers, rebuilds\n")
    (month.folder / "no-signal").touch()
    done = month.run("monthly", typed="ja\n")
    assert done.returncode == 1
    assert "antwortet nicht mit eurem Konto" in done.stderr
    assert bridge(month) == month.new


def test_a_python_that_does_not_start_is_not_blamed_on_signal(month):
    (month.folder / "no-python").touch()
    done = month.run("monthly", typed="ja\n")
    assert done.returncode == 1
    assert "Das neue Python startet nicht" in done.stderr
    assert "reset account" not in done.stderr


def test_a_half_month_does_not_count(month):
    (month.folder / "no-upgrade").touch()
    done = month.run("monthly", typed="ja\n")
    assert done.returncode == 1
    assert "nicht alles ließ sich erneuern" in done.stderr
    assert bridge(month) == month.old
    assert month.running() == month.first
    assert not month.done.exists()


def test_a_bridge_from_somewhere_else_is_not_taken(month):
    """The owner of Homebrew can point that link anywhere."""
    (month.folder / "no-upgrade").touch()
    link = month.folder / "home/linuxbrew/.linuxbrew/bin/signal-cli"
    link.unlink()
    (month.folder / "elsewhere").write_text("#!/bin/sh\n# answers\n")
    link.symlink_to(month.folder / "elsewhere")
    assert month.run("monthly", typed="ja\n").returncode == 1
    assert bridge(month) == month.old


def test_a_month_that_is_cut_off_remembers_the_old_bridge(month):
    (month.folder / "new-bridge").write_text("#!/bin/sh\n")
    assert power_goes(month, "monthly", "systemctl start")
    assert bridge(month) == month.new
    assert "Tippe: sudo mossd monthly" in month.run("unlock").stderr
    done = month.run("monthly", typed="ja\n")
    assert "läuft wieder die alte" in done.stderr
    assert bridge(month) == month.old
