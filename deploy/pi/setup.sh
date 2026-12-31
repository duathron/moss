#!/bin/sh
# Sets up the Raspberry Pi for moss (docs/pi.md): sudo sh /opt/moss/repo/deploy/pi/setup.sh
#
# It may run again at any time: what is there stays. An encrypted data area that exists is never formatted and never
# deleted. The first run changes the system and asks for a restart, the second one does the rest.
#
# With `--look` it changes nothing and names what a run would still have to do; 0: nothing. `mossd` asks it that way.
# So whatever is added below must be looked for in `nachsehen` too, and every script in setup.d must know `--look`.
set -eu
umask 022
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH

REPO=/opt/moss/repo
PROGRAMM=/opt/moss/aktuell
BREW=/home/linuxbrew/.linuxbrew
DATEN=/var/lib/moss
AUSGANG=/var/lib/moss-ausgang
TRESOR=/var/lib/moss-tresor.img
GROESSE=8G
CMDLINE=/boot/firmware/cmdline.txt
# systemd-timesyncd brings the wait for the clock (below). It takes the place of chrony, if that is there.
PAKETE="gnupg git curl cryptsetup unattended-upgrades systemd-timesyncd"
UHR=systemd-time-wait-sync.service
ORDNER="daten bruecke chat signal kalender leben modell"

sag() { printf '%s\n' "$*"; }
halt() {
    printf 'Angehalten: %s\n' "$*" >&2
    exit 1
}

# ---- the settings of the system

NUR_SEHEN=""
OFFEN=0
fehlt() {
    sag "$1"
    OFFEN=1
}
lege() { # lege FILE: what comes in becomes this file. In a look: does it say exactly that already?
    if [ -n "$NUR_SEHEN" ]; then
        cmp -s - "$1" || fehlt "$1"
    else
        mkdir -p "$(dirname "$1")"
        cat >"$1"
    fi
}
einstellungen() {
    # Security updates by themselves, without a restart. The kernel comes from Raspberry Pi, not from Debian.
    lege /etc/apt/apt.conf.d/52moss <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Origins-Pattern { "origin=Debian,codename=${distro_codename}-security,label=Debian-Security"; };
Unattended-Upgrade::Origins-Pattern { "origin=Raspberry Pi Foundation,codename=${distro_codename}"; };
Unattended-Upgrade::Automatic-Reboot "false";
EOF
    # Logs survive a restart and stay small. The number puts this after the file of Raspberry Pi OS that says `volatile`.
    lege /etc/systemd/journald.conf.d/50-moss.conf <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=100M
EOF
    # Swap in memory only: nothing of the family gets from there onto the card.
    lege /etc/rpi/swap.conf.d/50-moss.conf <<'EOF'
[Main]
Mechanism=zram
EOF
}

# ---- only look

nachsehen() {
    for paket in $PAKETE; do
        [ "$(dpkg-query -W -f='${db:Status-Status}' "$paket" 2>/dev/null)" = installed ] || fehlt "$paket"
    done
    systemctl is-enabled --quiet "$UHR" || fehlt "$UHR"
    einstellungen
    grep -qw memory /sys/fs/cgroup/cgroup.controllers || fehlt "Speichergrenzen"
    id moss >/dev/null 2>&1 || fehlt "Benutzer moss"
    [ -x /opt/moss/signal-cli ] || fehlt /opt/moss/signal-cli
    [ /usr/local/sbin/mossd -ef "$PROGRAMM/deploy/pi/mossd" ] || fehlt /usr/local/sbin/mossd
    anders=$(cd "$PROGRAMM/deploy/pi/units" && find . -type f | while read -r name; do
        cmp -s "$name" "/etc/systemd/system/$name" || echo "$name"
    done)
    [ -z "$anders" ] || fehlt "Dienste"
    for ordner in $ORDNER; do
        [ -d "$DATEN/$ordner" ] || ! mountpoint -q "$DATEN" || fehlt "$DATEN/$ordner"
    done
    for schritt in "$PROGRAMM"/deploy/pi/setup.d/*.sh; do
        [ ! -f "$schritt" ] || sh "$schritt" --look || OFFEN=1
    done
}
if [ "${1:-}" = --look ]; then
    NUR_SEHEN=ja
    nachsehen
    exit "$OFFEN"
fi

# ---- before anything is changed

[ "$(id -u)" = 0 ] || halt "Bitte mit sudo starten."
[ -d "$REPO/.git" ] || halt "moss liegt nicht in $REPO (docs/pi.md, Schritt 3)."
for programm in "$BREW/bin/signal-cli" "$BREW/opt/python@3.14/bin/python3.14"; do
    [ -x "$programm" ] || halt "$programm fehlt (docs/pi.md, Schritt 2)."
done

# ---- the system

sag "== Pakete"
export DEBIAN_FRONTEND=noninteractive
# The automatic updates may be at work: wait for them. Without a terminal of its own dpkg shows no progress in lines.
still() { apt-get -q -y -o DPkg::Lock::Timeout=300 -o Dpkg::Use-Pty=0 "$@" </dev/null; }
still update
# shellcheck disable=SC2086  # one word for each package
still install $PAKETE

sag "== Einstellungen des Systems"
# moss starts only when the clock has been set by the network.
systemctl enable "$UHR"
einstellungen
systemctl restart systemd-journald.service

# The Pi 5 starts with memory limits turned off. The file must stay one line.
if ! grep -qw memory /sys/fs/cgroup/cgroup.controllers; then
    if grep -qw 'cgroup_enable=memory' /proc/cmdline; then
        halt "Die Speichergrenzen sind trotz Neustart aus. Bitte nachfragen."
    fi
    [ "$(grep -c '' "$CMDLINE")" = 1 ] || halt "$CMDLINE hat nicht genau eine Zeile. Ich ändere sie nicht."
    if ! grep -qw 'cgroup_enable=memory' "$CMDLINE"; then
        cp "$CMDLINE" "$CMDLINE.vor-moss"
        sed 's/[[:space:]]*$/ cgroup_enable=memory/' "$CMDLINE" >"$CMDLINE.neu"
        sync
        mv "$CMDLINE.neu" "$CMDLINE"
    fi
    sag ""
    sag "Der erste Teil ist fertig. Jetzt neu starten:  sudo reboot"
    sag "Danach wieder anmelden und denselben Befehl noch einmal eingeben."
    exit 0
fi

# ---- the program

sag "== Programm"
id moss >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir "$DATEN" --no-create-home --shell /usr/sbin/nologin moss

commit=$(git -C "$REPO" rev-parse --verify HEAD)
if [ ! -d "/opt/moss/$commit" ]; then
    neu=$(mktemp -d /opt/moss/neu.XXXXXX)
    git -C "$REPO" --work-tree="$neu" checkout -q "$commit" -- .
    chmod 0755 "$neu"
    sync # else a power cut could leave empty files under the final name
    mv "$neu" "/opt/moss/$commit"
fi
ln -sfn "/opt/moss/$commit" "$PROGRAMM"
# Later only `mossd monthly` changes the bridge: it keeps the old one until the new one has answered.
[ -x /opt/moss/signal-cli ] || ln -sfn "$(readlink -f "$BREW/bin/signal-cli")" /opt/moss/signal-cli
ln -sfn "$PROGRAMM/deploy/pi/mossd" /usr/local/sbin/mossd
cp -R "$PROGRAMM/deploy/pi/units/." /etc/systemd/system/
systemctl daemon-reload

# ---- the encrypted data area

sag "== Datenbereich"
mkdir -p "$DATEN" /etc/moss
if mountpoint -q "$DATEN"; then
    sag "Er ist schon offen und bleibt, wie er ist."
elif [ -n "$(ls -A "$DATEN")" ]; then
    halt "In $DATEN liegt schon etwas, aber der Datenbereich ist nicht offen. Ich ändere nichts."
elif [ -e "$TRESOR" ]; then
    sag "Es gibt ihn schon. Er bleibt, wie er ist, und wird nur geöffnet. Sein Passwort:"
    [ ! -e /dev/mapper/moss-neu ] || cryptsetup close moss-neu # a first run that broke off just before the end
    [ -e /dev/mapper/moss ] || cryptsetup open "$TRESOR" moss
    sh "$(dirname "$0")/mount.sh"
else
    # Built under another name, renamed when it is whole. So a file called $TRESOR.neu has never held any data, and
    # only that one is ever formatted.
    [ ! -e /dev/mapper/moss-neu ] || cryptsetup close moss-neu
    (umask 077 && fallocate -l "$GROESSE" "$TRESOR.neu") || halt "Für den Datenbereich ($GROESSE) fehlt der Platz."
    sag "Denk dir ein neues Passwort aus und leg es ZUERST in den Passwortmanager. Ohne es sind die Daten verloren."
    sag "Du gibst es dreimal ein: zweimal zum Festlegen, einmal zur Probe. Beim Tippen siehst du nichts."
    cryptsetup luksFormat --type luks2 --batch-mode --verify-passphrase "$TRESOR.neu"
    cryptsetup open "$TRESOR.neu" moss-neu
    mkfs.ext4 -q /dev/mapper/moss-neu </dev/null
    sync
    mv -n "$TRESOR.neu" "$TRESOR"
    mount -o nodev,nosuid /dev/mapper/moss-neu "$DATEN"
fi

# root makes only the folders whose parent belongs to root. What lies deeper is made as moss: a link planted there
# would otherwise lead root to a foreign file.
for ordner in $ORDNER; do
    install -d -o moss -g moss -m 0700 "$DATEN/$ordner"
done
install -d -o moss -g moss -m 0700 "$AUSGANG"
(
    umask 077
    runuser -u moss -- mkdir -p "$DATEN/chat/.config/moss/signal" "$DATEN/chat/.config/moss/modell" "$DATEN/kalender/.config/moss"
)

# ---- later parts of moss bring their own steps

for schritt in "$PROGRAMM"/deploy/pi/setup.d/*.sh; do
    [ ! -f "$schritt" ] || sh "$schritt"
done

sag ""
sag "Fertig."
[ -n "${MOSSD_GUIDE:-}" ] || sag "Weiter: sudo mossd setup"
