#!/bin/sh
# Called by setup.sh: the user, the rights and the lines for sshd with which the Mac fetches the encrypted backups
# (docs/backup.md, step 5). It may run again at any time. Without the key of the Mac nobody can log in as this user.
# With `--look` it changes nothing and says whether a run is missing.
set -eu
umask 022
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH

HIER=$(cd "$(dirname "$0")/.." && pwd)
cd / # `find` as `moss` goes back at its end to where it began, and `moss` may not enter the owner's folder
AUSGANG=/var/lib/moss-ausgang
SSHD=/usr/sbin/sshd
CONF=/etc/ssh/sshd_config.d/00-moss-abholen.conf # first: for sshd the first line that fits wins

halt() {
    printf 'Angehalten: %s\n' "$*" >&2
    exit 1
}

if [ "${1:-}" = --look ]; then
    if id moss-abholen >/dev/null 2>&1 && [ -d /var/lib/moss-abholen ] && [ -g "$AUSGANG" ] &&
        cmp -s "$HIER/sshd-moss.conf" "$CONF"; then
        exit 0
    fi
    echo "Abholen der Sicherung"
    exit 1
fi

printf '== Abholen der Sicherung\n'
id moss-abholen >/dev/null 2>&1 ||
    useradd --system --user-group --home-dir /var/lib/moss-abholen --no-create-home --shell /bin/sh moss-abholen
install -d -o moss-abholen -g moss-abholen -m 0755 /var/lib/moss-abholen

# New backups get the group from the folder. For those already there: never follow a link that `moss` could have put here.
install -d -o moss -g moss-abholen -m 2750 "$AUSGANG"
find "$AUSGANG" -maxdepth 1 -type f -name 'moss-*.db.gpg' -exec chgrp -h moss-abholen {} +
runuser -u moss -- find "$AUSGANG" -maxdepth 1 -type f -name 'moss-*.db.gpg' -exec chmod 0640 {} +

# ---- sshd: the owner's own way in must stay exactly as it is

fuer() { "$SSHD" -T -C "user=$1,host=moss,addr=127.0.0.1"; } # what holds for this user
passt() {
    "$SSHD" -t && [ "$(fuer root)" = "$vorher" ] &&
        fuer moss-abholen | grep -qix 'authorizedkeysfile /etc/ssh/moss-abholen.keys'
}

mkdir -p /run/sshd # sshd wants it even for a check, and it is there only while sshd runs
vorher=$(fuer root) || halt "ssh hat schon jetzt fehlerhafte Einstellungen. Ich ändere dort nichts. Bitte nachfragen."
if ! cmp -s "$HIER/sshd-moss.conf" "$CONF"; then
    [ ! -e "$CONF" ] || cp -p "$CONF" "$CONF.alt"
    install -m 0644 "$HIER/sshd-moss.conf" "$CONF.neu"
    mv -f "$CONF.neu" "$CONF"
fi
# The reload every time: a run that broke off just before it would else never be finished. It cuts nobody off.
if ! passt || ! systemctl try-reload-or-restart ssh.service; then
    if [ -e "$CONF.alt" ]; then mv -f "$CONF.alt" "$CONF"; else rm -f "$CONF"; fi
    systemctl try-reload-or-restart ssh.service || true
    halt "ssh nimmt die Zeilen für das Abholen nicht an. Für alle anderen gilt weiter, was vorher galt. Bitte nachfragen."
fi
rm -f "$CONF.alt"
case $(fuer moss-abholen | grep -iE '^allow(users|groups) ' || true) in
'' | *moss-abholen*) ;;
*)
    printf '%s\n' "Achtung: ssh lässt hier nur ausgewählte Benutzer herein (AllowUsers oder AllowGroups). Damit der Mac die" \
        "Sicherungen holen kann, muss dort auch moss-abholen stehen."
    ;;
esac
