#!/bin/sh
# Sets moss up on the Pi, or repairs it, in this one window (docs/pi.md, step 4). In your own account, without sudo:
#     sh deploy/mac/pi.sh NAME@moss.local [RELEASE]
#
# It brings over what lies on this Mac and is needed there, into the memory of the Pi and into a folder that only NAME
# can read, opens the tunnel for the logins at Google and starts `sudo mossd setup`. At the end, also after Ctrl-C, it
# removes that folder. It may run again at any time. It never takes a private key along.
set -eu
umask 077
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH

PORT=8765 # `mossd calendar login` waits there

sag() { printf '%s\n' "$*"; }
halt() {
    printf 'Angehalten: %s\n' "$*" >&2
    exit 1
}

[ "$(id -u)" != 0 ] || halt "Bitte ohne sudo starten, in deinem eigenen Konto."
ziel=${1:-}
case $ziel in
-* | @* | *@ | *@[.-]* | *@*@* | *[!A-Za-z0-9@._-]*) ziel="" ;;
*@*) ;;
*) ziel="" ;;
esac
[ -n "$ziel" ] || halt "So geht es: sh deploy/mac/pi.sh NAME@moss.local, mit deinem Benutzer auf dem Pi."

hier=$(mktemp -d /tmp/moss-pi.XXXXXX) # short: the path of a socket may have about 100 characters
mkdir "$hier/dateien"
ordner=""
offen=""
pi() { ssh -o "ControlPath=$hier/weg" "$@"; } # through the one connection, so ssh asks only once
aufraeumen() {
    rc=$?
    trap '' INT TERM HUP
    set +e
    if [ -n "$ordner" ] && ! pi -o ConnectTimeout=10 "$ziel" "rm -rf $ordner" </dev/null 2>/dev/null; then
        sag "Der Pi antwortet nicht mehr. Dort liegen noch Dateien von diesem Mac, nur für dich lesbar. Ein Neustart des Pi
löscht sie, oder: ssh $ziel rm -r $ordner" >&2
    fi
    [ -z "$offen" ] || pi -O exit "$ziel" 2>/dev/null
    rm -rf "$hier"
    exit "$rc"
}
trap aufraeumen EXIT
trap 'exit 130' INT TERM HUP

# ---- what is there? Looked at before anything leaves this Mac

nimm() { # nimm FILE NAME PATTERN MISSING: goes over under NAME if it is there and looks right
    if [ ! -f "$1" ]; then
        sag "  fehlt  $4"
        return
    fi
    [ -r "$1" ] || halt "Diese Datei lässt sich nicht lesen: $1"
    ! grep -q 'PRIVATE KEY' "$1" || halt "In $1 steht ein PRIVATER Schlüssel. Er bleibt hier, kopiert ist nichts."
    grep -qE -e "$3" "$1" || halt "Das ist nicht die richtige Datei: $1. Kopiert ist nichts."
    ln -s "$1" "$hier/dateien/$2"
    sag "  dabei  $1"
}
sag "Von diesem Mac:"
nimm "$HOME/moss-backup-public.asc" backup-key.asc '^-----BEGIN PGP PUBLIC KEY BLOCK-----' \
    "der öffentliche Schlüssel für die Sicherung: docs/backup.md, Schritt 1"
nimm "$HOME/.config/moss/google-client.json" google-client.json '"client_secret"' \
    "die Datei von Google: docs/calendar.md, Schritt 2"
nimm "$HOME/.ssh/moss-abholen.pub" fetch-key.pub '^ssh-ed25519 ' \
    "der Schlüssel zum Abholen der Sicherungen (freiwillig): sh deploy/mac/setup.sh"
if [ -z "${2:-}" ]; then
    sag "  fehlt  die Freigabe für Claude. Hast du eine, nenne die Datei hinter der Adresse"
else
    [ -f "$2" ] || halt "Diese Datei finde ich nicht: $2"
    ! grep -q client_secret "$2" || halt "Das ist die Datei von Google, nicht die Freigabe: $2"
    nimm "$(cd "$(dirname "$2")" && pwd)/$(basename "$2")" claude-release.json '^[[:space:]]*\{' ""
fi

! nc -z -w 2 127.0.0.1 "$PORT" >/dev/null 2>&1 ||
    halt "Der Anschluss $PORT ist auf diesem Mac belegt, vielleicht von einem anderen Fenster mit dem Pi. Schließ es, dann
noch einmal. Wer ihn hat, zeigt: lsof -nP -iTCP:$PORT -sTCP:LISTEN"

# ---- over there

sag "Ich verbinde mich mit dem Pi."
pi -M -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L "127.0.0.1:$PORT:127.0.0.1:$PORT" "$ziel" ||
    halt "Die Verbindung klappt nicht. Warum, steht darüber. Ist der Pi an, und stimmt die Adresse?"
offen=ja
neu=$(pi "$ziel" 'umask 077 && mktemp -d /dev/shm/moss-setup.XXXXXX' </dev/null) || halt "Auf dem Pi ließ sich nichts ablegen."
printf '%s\n' "$neu" | grep -qxE '/dev/shm/moss-setup\.[A-Za-z0-9]{6}' || halt "Der Pi hat etwas Unerwartetes geantwortet."
ordner=$neu
set -- "$hier"/dateien/*
if [ -e "$1" ]; then
    scp -q -o "ControlPath=$hier/weg" "$@" "$ziel:$ordner/" || halt "Das Kopieren hat nicht geklappt."
fi
pi -t "$ziel" "sudo mossd setup $ordner" || # the guide has said why; without it there: docs/pi.md, step 3
    sag "Das ist nicht bis zum Ende gekommen. Steht darüber \"command not found\", fehlt auf dem Pi noch Schritt 3 in
docs/pi.md. Sonst einfach noch einmal starten."
