"""The service files of the Pi against the table of the plan (part V14). Whether systemd does what they say shows only
`tests/pi_system.py`."""

from collections import defaultdict
from pathlib import Path

import pytest
from pi_world import BREW_PYTHON, PI

from moss import chat_enter, google

UNITS = PI / "units"
WALL = UNITS / "moss-.service.d/wall.conf"
FETCH = UNITS / "moss-backup.service.d/fetch.conf"
DATA = "/var/lib/moss"
DB = f"{DATA}/daten/moss.db"
SOCKET = f"{DATA}/chat/.config/moss/signal/socket"
SIGNAL = f"{DATA}/signal:{DATA}/chat/.config/moss/signal"  # the first one is in no folder that a service can change
MODEL = "/opt/moss/modell/gemma-4-E2B-it.litertlm"
IGNORE = "--ignore-attachments --ignore-stories --ignore-avatars --ignore-stickers"


def read(path: Path) -> dict[str, list[str]]:
    """Every setting with all its values, in order. The sections do not matter: no setting is in two of them."""
    found = defaultdict(list)
    for line in path.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
        if line and line[0] not in "#[":
            name, _, value = line.partition("=")
            found[name].append(" ".join(value.split()))
    return dict(found)


# service: (command, environment, folders it sees, memory, more)
TABLE = {
    "bridge": (
        f"/opt/moss/signal-cli --scrub-log daemon --socket {SOCKET} --receive-mode manual --no-receive-stdout {IGNORE}",
        [f"HOME={DATA}/bruecke", f"XDG_DATA_HOME={DATA}/bruecke"],
        [f"{DATA}/bruecke", SIGNAL],
        "1G",
        {"Restart": ["always"], "RestartSec": ["30"], "TimeoutStopSec": ["88"]},
    ),
    "chat": (
        f"{BREW_PYTHON} -P -s -m moss --channel signal --db {DB} --llm claude --alive {DATA}/leben/moss"
        " --copies /var/lib",
        [f"HOME={DATA}/chat"],
        # `-`: right after an update the folder of the model is not there yet, and the chat must start all the same
        [f"{DATA}/daten", f"{DATA}/chat", f"{DATA}/leben", SIGNAL, f"-{DATA}/modell:{DATA}/chat/.config/moss/modell"],
        "512M",
        {
            "Restart": ["always"],
            "RestartSec": ["30"],
            "KillSignal": ["SIGINT"],
            "StateDirectory": ["moss-stand/chat"],
        },
    ),
    "calendar": (
        f"{BREW_PYTHON} -P -s -m moss.calendar --db {DB} --read",
        [f"HOME={DATA}/kalender"],
        [f"{DATA}/daten", f"{DATA}/kalender"],
        "256M",
        {"Type": ["oneshot"], "KillSignal": ["SIGINT"], "TimeoutStartSec": ["10min"]},  # a oneshot has none by itself
    ),
    "backup": (
        f"{BREW_PYTHON} -P -s -m moss.backup make --db {DB} --to /var/lib/moss-ausgang --key /etc/moss/sicherung.asc",
        ["HOME=/tmp"],
        [f"{DATA}/daten", "/var/lib/moss-ausgang"],
        "256M",
        {
            "Type": ["oneshot"],
            "KillSignal": ["SIGINT"],
            "PrivateNetwork": ["yes"],
            "StateDirectory": ["moss-stand/backup"],
            "ExecStartPost": [
                "/usr/bin/touch /var/lib/moss-stand/backup/gut",
                f"/usr/bin/find {DATA}/daten -maxdepth 1 -type f -name moss.db.vor-* -mtime +6 -delete",
            ],
        },
    ),
    "upload": (
        f"{BREW_PYTHON} -P -s -m moss.drive --upload --from /var/lib/moss-ausgang --state /var/lib/moss-stand/upload",
        [f"HOME={DATA}/drive"],
        [f"-{DATA}/drive"],  # before the login there is no such folder
        "512M",
        {
            "Type": ["oneshot"],
            "KillSignal": ["SIGINT"],
            "TimeoutStartSec": ["2h"],
            "StateDirectory": ["moss-stand/upload"],
            "ConditionPathExists": [f"{DATA}/drive/.config/moss/google-drive-token.json"],
        },
    ),
    "model": (
        f"{BREW_PYTHON} -P -s /opt/moss/aktuell/deploy/pi/model.py {DATA}/modell/socket {MODEL} /var/cache/moss-modell"
        " /opt/moss/modell/paket",
        ["HOME=/tmp"],
        [f"{DATA}/modell"],
        "2300M",
        {
            "PrivateNetwork": ["yes"],
            "ConditionPathExists": [MODEL],  # not loaded is no failure
            "CacheDirectory": ["moss-modell"],
            "OOMScoreAdjust": ["1000"],  # when memory gets tight it goes first
            "CPUWeight": ["20"],
            "Restart": ["always"],
            "RestartSteps": ["5"],  # both together, or systemd ignores them
            "RestartMaxDelaySec": ["1h"],
            "KillSignal": ["SIGINT"],
        },
    ),
    "watch": (
        "+/usr/bin/systemctl try-restart moss-bridge.service",
        [],
        [SIGNAL],
        "128M",
        {"ExecCondition": [f"{BREW_PYTHON} -P -s /opt/moss/aktuell/deploy/pi/has_account.py"]},
    ),
}


def test_every_service_is_in_the_table():
    assert {path.stem for path in UNITS.glob("*.service")} == {f"moss-{name}" for name in TABLE}


@pytest.mark.parametrize("name", TABLE)
def test_a_service_is_what_the_table_says(name):
    command, env, folders, memory, more = TABLE[name]
    unit = read(UNITS / f"moss-{name}.service")
    assert unit["ExecStart"] == [command]
    assert unit.get("Environment", []) == env
    assert unit["BindPaths"] == folders
    assert unit["MemoryMax"] == [memory]
    assert "time-sync.target" in unit["After"][0].split()
    # The upload reads the outbox. It can change nothing there: `ProtectSystem=strict`, and no `BindPaths` names it.
    shut = [] if name in ("backup", "upload") else ["/var/lib/moss-ausgang"]
    assert unit.get("InaccessiblePaths", []) == shut  # one day somebody has the key, but not the backups too
    assert {key: unit.get(key) for key in more} == more
    assert not set(unit) & set(read(WALL)) - {"Environment"}  # it does not touch the wall


def test_the_old_socket_goes_before_the_bridge_starts():
    assert read(UNITS / "moss-bridge.service")["ExecStartPre"] == [f"/usr/bin/rm -f {SOCKET}"]


def test_chat_and_bridge_together_stop_within_100_seconds():
    chat, bridge = (read(UNITS / f"moss-{name}.service") for name in ("chat", "bridge"))
    assert "moss-bridge.service" in chat["After"][0].split()  # so they stop one after the other
    assert int(chat["TimeoutStopSec"][0]) + int(bridge["TimeoutStopSec"][0]) <= 97


def test_moss_does_not_wait_for_the_model():
    for path in UNITS.glob("*.*"):
        unit = read(path) if path.is_file() else {}
        waits = [
            name for name in ("After", "Before", "Requires", "BindsTo") if "moss-model" in " ".join(unit.get(name, []))
        ]
        assert not waits, path.name
    assert not {"Before", "Requires"} & set(read(UNITS / "moss-model.service"))


def test_the_wall_has_every_line_of_the_plan():
    yes = (
        "NoNewPrivileges PrivateDevices PrivatePIDs ProtectKernelTunables ProtectKernelModules"
        " ProtectKernelLogs ProtectControlGroups ProtectClock RestrictSUIDSGID RestrictNamespaces"
    ).split()
    assert read(WALL) == {
        "AssertPathIsMountPoint": [DATA],
        "RequiresMountsFor": [DATA],
        "PartOf": ["moss.target"],
        "StartLimitIntervalSec": ["0"],
        "User": ["moss"],
        "UMask": ["0077"],
        "Environment": ["PYTHONPATH=/opt/moss/aktuell/src", "PYTHONDONTWRITEBYTECODE=1"],
        "PrivateTmp": ["disconnected"],
        "LimitCORE": ["0"],
        "TemporaryFileSystem": [f"{DATA}:ro"],
        "ProtectHome": ["tmpfs"],
        "BindReadOnlyPaths": ["/home/linuxbrew/.linuxbrew"],
        "ProtectSystem": ["strict"],
        "CapabilityBoundingSet": [""],
        "RestrictAddressFamilies": ["AF_UNIX AF_INET AF_INET6 AF_NETLINK"],
        "SystemCallArchitectures": ["native"],
        **{name: ["yes"] for name in yes},
    }


def test_nobody_leaves_the_wall():
    """One command does: the `+systemctl` of the watch. systemd gives it no wall and no PID space of its own."""
    assert set(UNITS.rglob("*.conf")) == {WALL, FETCH}  # what FETCH says is in the next test
    lines = [line for path in UNITS.glob("*.service") for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line for line in lines if line.startswith("Exec") and "=+" in line] == [
        "ExecStart=+/usr/bin/systemctl try-restart moss-bridge.service"
    ]


def test_the_backups_and_only_they_are_opened_for_the_one_that_hands_them_to_the_mac():
    # `ExecStopPost` runs also after a backup that ended with an error
    assert read(FETCH) == {"ExecStopPost": ["/bin/sh -c 'chmod 0640 /var/lib/moss-ausgang/moss-*.db.gpg'"]}


def test_the_target_starts_all_and_never_by_itself():
    target = read(UNITS / "moss.target")
    assert set(" ".join(target["Wants"]).split()) == {
        "time-sync.target",
        "moss-bridge.service",
        "moss-chat.service",
        "moss-model.service",
        "moss-calendar.path",
        *(path.name for path in UNITS.glob("*.timer")),
    }
    assert target["AssertPathIsMountPoint"] == [DATA]
    for path in UNITS.rglob("*"):
        assert not path.is_file() or "[Install]" not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.parametrize(
    ("name", "more"),
    [
        ("calendar", {"OnCalendar": ["*:07,37"]}),
        ("backup", {"OnCalendar": ["03:30"], "Persistent": ["yes"]}),
        ("upload", {"OnCalendar": ["04,10,16,22:00"], "Persistent": ["yes"]}),
        ("watch", {"OnCalendar": ["*:0/15"]}),
    ],
)
def test_a_timer_is_what_the_table_says_and_stops_with_the_target(name, more):
    unit = read(UNITS / f"moss-{name}.timer")
    assert unit.pop("Description")
    assert unit == {"PartOf": ["moss.target"], **more}


def test_the_chat_wakes_the_calendar_by_a_file_it_may_write():
    unit = read(UNITS / "moss-calendar.path")
    assert unit.pop("Description")
    assert unit == {"PartOf": ["moss.target"], "PathChanged": [f"{DATA}/daten/{chat_enter.FLAG}"]}
    assert f"{DATA}/daten" in read(UNITS / "moss-chat.service")["BindPaths"]


def test_the_check_looks_at_every_file_of_google():
    text = (PI / "commands/check.sh").read_text()
    for folder, name in (
        ("kalender", google.KEY_FILE),
        ("kalender", google.ENTER_KEY_FILE),
        ("drive", google.DRIVE_KEY_FILE),
    ):
        for one in (google.CLIENT_FILE, name):
            assert text.count(f"{folder}/.config/moss/{one}") == 2, one  # who may read it, and that nobody else can
