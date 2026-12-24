# shellcheck shell=bash
# sudo moss-dienst abholen-schluessel DATEI: the public key of the Mac that fetches the backups (docs/backup.md, step 5).
# There is one such Mac: a new key takes the place of the old one.
datei "${1:-}"
! grep -q 'PRIVATE KEY' "$1" || halt "Das ist der PRIVATE Schlüssel. Er bleibt auf dem Mac. Nimm die Datei mit .pub am Ende."
abholen_zeile=$(<"$1")
[[ $abholen_zeile =~ ^ssh-ed25519\ ([A-Za-z0-9+/]{68})(\ [^[:cntrl:]]*)?$ ]] ||
    halt "Das ist nicht der öffentliche Schlüssel, den deploy/mac/einrichten.sh gemacht hat. Nichts geändert."
# `restrict` forbids terminal and forwarding, `command` everything but this one script.
printf 'restrict,command="/bin/sh /opt/moss/aktuell/deploy/pi/abholen.sh" ssh-ed25519 %s moss-abholen\n' \
    "${BASH_REMATCH[1]}" >/etc/ssh/moss-abholen.keys.neu
chmod 0644 /etc/ssh/moss-abholen.keys.neu
mv -f /etc/ssh/moss-abholen.keys.neu /etc/ssh/moss-abholen.keys
sag "Abgelegt. Dieser Mac darf jetzt die verschlüsselten Sicherungen holen, sonst nichts."
