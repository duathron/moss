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
    if [ -n "$ordner" ] && ! pi -o ConnectTimeout=10 "$ziel" "rm -rf -- '$ordner'" </dev/null >/dev/null 2>&1; then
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
    # OpenSSH, OpenSSL and PGP; PuTTY; a JWK; a login at Google
    ! grep -qiE 'private[ _]key|secret key|private-lines|"d"[[:space:]]*:|(access|refresh)_token' "$1" ||
        halt "In $1 steht ein PRIVATER Schlüssel oder eine Anmeldung. Das bleibt hier, kopiert ist nichts."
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
    case $2 in
    /*) freigabe=$2 ;;
    *) freigabe=$PWD/$2 ;; # so a name that begins with `-` is no option
    esac
    [ -f "$freigabe" ] || halt "Diese Datei finde ich nicht: $2"
    ! grep -q client_secret "$freigabe" || halt "Das ist die Datei von Google, nicht die Freigabe: $2"
    nimm "$freigabe" claude-release.json '"src_sha256"' ""
fi

! nc -z -w 2 127.0.0.1 "$PORT" >/dev/null 2>&1 ||
    halt "Der Anschluss $PORT ist auf diesem Mac belegt, vielleicht von einem anderen Fenster mit dem Pi. Schließ es, dann
noch einmal. Wer ihn hat, zeigt: lsof -nP -iTCP:$PORT -sTCP:LISTEN"

# ---- over there

sag "Ich verbinde mich mit dem Pi."
pi -M -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -L "127.0.0.1:$PORT:127.0.0.1:$PORT" "$ziel" ||
    halt "Die Verbindung klappt nicht. Warum, steht darüber. Ist der Pi an, und stimmt die Adresse?"
offen=ja
antwort=$(pi "$ziel" 'umask 077 && mktemp -d /dev/shm/moss-setup.XXXXXX' </dev/null) ||
    halt "Auf dem Pi ließ sich nichts ablegen."
# The shell there may print lines of its own (.bashrc). Only the one line that is such a folder and nothing else counts:
# its value goes into commands on the Pi, also into the one that removes it.
neu=$(printf '%s\n' "$antwort" | grep -xE '/dev/shm/moss-setup\.[A-Za-z0-9]{6}') || neu=""
case $neu in
'' | *[!A-Za-z0-9/.-]*) # none, or more than one: a line end is such a sign too
    halt "Der Pi hat nicht mit genau einem Ordner geantwortet, deshalb habe ich nichts kopiert und dort nichts gelöscht.
Schreibt dort eine Datei wie .bashrc beim Anmelden etwas auf den Bildschirm? Dann nimm das heraus und starte noch einmal.
Auf dem Pi kann in /dev/shm ein leerer Ordner moss-setup.… liegen bleiben. Ein Neustart löscht ihn." ;;
esac
ordner=$neu
for datei in "$hier"/dateien/*; do # not with scp: lines of that shell would break its protocol
    [ ! -e "$datei" ] || pi "$ziel" "umask 077 && cat >'$ordner/${datei##*/}'" <"$datei" >/dev/null ||
        halt "Das Kopieren hat nicht geklappt."
done
pi -t "$ziel" "sudo mossd setup $ordner" || # the guide has said why; without it there: docs/pi.md, step 3
    sag "Das ist nicht bis zum Ende gekommen. Steht darüber \"command not found\", fehlt auf dem Pi noch Schritt 3 in
docs/pi.md. Sonst einfach noch einmal starten."
