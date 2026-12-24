#!/bin/sh
# Fetches the encrypted backups of moss from the Raspberry Pi into iCloud Drive (docs/backup.md, step 5). launchd starts
# it every hour in the account of the owner; einrichten.sh beside it puts it there. It holds no secret.
#
# The Pi could be taken over one day. So the packet is not given to `tar`: this script reads it itself, takes nothing
# from it but names of exactly one form and the bytes behind them, and looks at all of it before it writes anything into
# iCloud. What lies there is never written over.
set -eu
umask 077
PATH=/usr/bin:/bin
LC_ALL=C
export PATH LC_ALL

EIGEN="$HOME/Library/Application Support/moss"
ICLOUD="$HOME/Library/Mobile Documents/com~apple~CloudDocs"
ZIEL=$ICLOUD/moss-sicherung
NAME='moss-20[0-9]{2}(0[1-9]|1[0-2])([0-2][0-9]|3[01])T([01][0-9]|2[0-3])[0-5][0-9][0-5][0-9]Z\.db\.gpg'
MAX_DATEI=200000000   # bytes, as in moss.backup: `restore` takes no larger one
MAX_ALLES=2000000000  # bytes, for one packet and for all backups in iCloud
MAX_ZAHL=100          # files, for both
MAX_ZEIT=1800        # seconds, for all calls to the Pi together: the next hour must find the way free
FRISCH=$((26 * 3600)) # seconds: last night's backup
BEHALTEN=$((14 * 86400))
VORAUS=-3600 # the two clocks may differ by an hour; what is dated later is wrong or false

sag() { printf '%s  %s\n' "$(date '+%d.%m.%Y %H:%M')" "$*"; }
halt() {
    sag "$*"
    exit 1
}

pi=$(cat "$EIGEN/pi") || halt "Die Adresse des Pi fehlt. Bitte deploy/mac/einrichten.sh noch einmal starten."
[ -d "$ICLOUD" ] || halt "iCloud Drive ist auf diesem Mac nicht da. Ist es eingeschaltet?"
{ mkdir -p "$ZIEL" && ls "$ZIEL"; } >/dev/null 2>&1 ||
    halt "Dieser Mac lässt mich nicht an iCloud Drive (Systemeinstellungen, Datenschutz & Sicherheit)."

neu=$(mktemp -d "${TMPDIR:-/tmp}/moss-holen.XXXXXX" 2>/dev/null) || halt "Auf diesem Mac kann ich nichts ablegen. Ist die Platte voll?"
trap 'rm -rf "$neu"' EXIT
trap 'exit 130' INT TERM HUP
jetzt=$(date +%s)

# ---- fetch

schlecht() { halt "Vom Pi kam etwas, das keine Sicherung von moss ist ($*). Ich habe nichts davon genommen. Bitte nachfragen."; }
zum_pi() { # nothing of the owner's own ssh settings counts, and the Pi can add nothing to them
    rest=$((jetzt + MAX_ZEIT - $(date +%s)))
    [ "$rest" -gt 0 ] || rest=1 # 0 would be no limit
    perl -e 'alarm shift; exec @ARGV or exit 127' "$rest" \
        ssh -F /dev/null -n -T -i "$HOME/.ssh/moss-abholen" -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes \
        -o StrictHostKeyChecking=yes -o UserKnownHostsFile="\"$HOME/.ssh/known_hosts\"" -o UpdateHostKeys=no \
        -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "moss-abholen@$pi" "$@"
}
# Both streams end at a limit: what comes from there must not fill the disk.
hole() {
    {
        {
            rc=0
            zum_pi 2>&3 3>&- || rc=$?
            echo "$rc" 2>/dev/null >"$neu/rc"
        } | head -c "$MAX_ALLES" 2>/dev/null >"$neu/paket" 3>&-
    } 3>&1 | head -c 10000 2>/dev/null >"$neu/meldung" || true
    read -r rc <"$neu/rc" || rc=255
}
meldet() { grep -q "$1" "$neu/meldung"; }
hole
if [ "$rc" = 255 ] && ! meldet 'Host key verification failed' && ! meldet 'Permission denied'; then
    # The Mac has just woken up and has no network yet, or macOS is asking whether `sh` may use it: it shows that
    # question only while the job goes on.
    sleep 60
    hole
fi
head -c 1000000 /dev/zero 2>/dev/null >"$neu/probe" ||
    halt "Die Platte dieses Mac ist voll. Bitte Platz schaffen, dann hole ich die Sicherung in der nächsten Stunde."
if [ "$(wc -c <"$neu/paket")" -ge "$MAX_ALLES" ]; then
    schlecht "zu groß"
elif [ "$rc" = 142 ]; then # ended by the alarm clock
    halt "Der Pi schickt viel zu langsam, ich habe abgebrochen. In einer Stunde versuche ich es wieder."
elif [ "$rc" = 3 ]; then
    halt "Auf dem Pi liegt noch keine Sicherung, die ich holen kann. Morgen früh sollte eine da sein."
elif [ "$rc" = 255 ] && meldet 'Host key verification failed'; then
    halt "Der Pi weist sich anders aus als bisher. Nur wenn du ihn neu eingerichtet hast: docs/pi.md, \"A new device\". Sonst nachfragen."
elif [ "$rc" = 255 ] && meldet 'Permission denied'; then
    halt "Der Pi lässt diesen Mac nicht herein. Sein Schlüssel fehlt dort (docs/backup.md, Schritt 5)."
elif [ "$rc" = 255 ]; then
    halt "Der Pi antwortet nicht. Ist er an, und ist dieser Mac zu Hause im Netz? In einer Stunde versuche ich es wieder."
elif [ "$rc" != 0 ]; then
    halt "Der Pi hat die Übertragung abgebrochen. In einer Stunde versuche ich es wieder."
fi

# ---- look at the whole packet: blocks of 512 bytes, before each file one that names it, at the end an empty one

bloecke=$(($(wc -c <"$neu/paket") / 512))
block() { dd if="$neu/paket" bs=512 skip="$1" count="$2" 2>/dev/null; }
: >"$neu/liste"
stelle=0
zahl=0
while :; do
    [ "$stelle" -lt "$bloecke" ] || schlecht "abgeschnitten"
    [ "$(block "$stelle" 1 | tr -d '\0' | wc -c)" -ne 0 ] || break
    # Every byte that no name of ours has becomes a `?`. Then: name, size in octal, and a 0 for "normal file".
    kopf=$(block "$stelle" 1 | tr -c 'A-Za-z0-9._-' '?' |
        sed -nE "s/^($NAME)\\?{72}.{24}([0-7]{11})\\?.{20}0.*\$/\\1 \\5/p")
    [ -n "$kopf" ] || schlecht "falscher Name oder keine normale Datei"
    groesse=$((0${kopf#* }))
    [ "$groesse" -gt 0 ] && [ "$groesse" -le "$MAX_DATEI" ] || schlecht "leer oder zu groß"
    zahl=$((zahl + 1))
    [ "$zahl" -le "$MAX_ZAHL" ] || schlecht "zu viele Dateien"
    echo "${kopf% *} $groesse $((stelle + 1))" >>"$neu/liste"
    stelle=$((stelle + 1 + (groesse + 511) / 512))
done

# ---- into iCloud

eigene() { # the backups that lie there. Everything else in the folder is not ours.
    for datei in "$ZIEL"/moss-*.db.gpg; do
        [ ! -f "$datei" ] || [ -L "$datei" ] || printf '%s\n' "${datei##*/}"
    done | grep -xE "$NAME" || true
}
mit_alter() { # names, newest first, each with its age in seconds. The day comes from the name.
    sort -ru | awk -v jetzt="$jetzt" '{
        y = substr($1, 6, 4) + 0; m = substr($1, 10, 2) + 0; d = substr($1, 12, 2) + 0
        if (m < 3) { y--; m += 12 }
        tage = 365 * y + int(y / 4) - int(y / 100) + int(y / 400) + int((153 * (m - 3) + 2) / 5) + d - 719469
        printf "%s %d\n", $1, jetzt - (tage * 86400 + substr($1, 15, 2) * 3600 + substr($1, 17, 2) * 60 + substr($1, 19, 2))
    }'
}
groesse_von() { wc -c <"$ZIEL/$1" | tr -d ' '; } # reads the size only: iCloud may hold the content elsewhere
ist_ganz() { [ -f "$ZIEL/$1" ] && [ "$(groesse_von "$1")" = "$2" ]; }

# Taken is what would also stay: at most 14 days old, or one of the last three.
{
    eigene
    cut -d ' ' -f 1 "$neu/liste"
} | mit_alter | awk -v v=$VORAUS -v b=$BEHALTEN '$2 >= v && (++n <= 3 || $2 <= b) { print $1 }' >"$neu/gewollt"

belegt=0
zahl=0
for name in $(eigene); do
    belegt=$((belegt + $(groesse_von "$name")))
    zahl=$((zahl + 1))
done
geholt=0
anders=""
while read -r name groesse stelle; do
    if [ -e "$ZIEL/$name" ] || [ -L "$ZIEL/$name" ]; then
        ist_ganz "$name" "$groesse" || anders="$anders $name"
        continue
    fi
    grep -qxF "$name" "$neu/gewollt" || continue
    belegt=$((belegt + groesse))
    zahl=$((zahl + 1))
    if [ "$belegt" -gt "$MAX_ALLES" ] || [ "$zahl" -gt "$MAX_ZAHL" ]; then
        halt "Im Ordner moss-sicherung in iCloud liegt zu viel. Ich lege nichts mehr dazu. Bitte nachsehen."
    fi
    # The file gets its name only when it is whole.
    halb=$(mktemp "$ZIEL/.moss-holen.XXXXXX" 2>/dev/null) || halt "In iCloud Drive kann ich nichts ablegen. Ist der Speicher voll?"
    block "$stelle" $(((groesse + 511) / 512)) | head -c "$groesse" 2>/dev/null >"$halb" || true
    if [ "$(wc -c <"$halb")" -ne "$groesse" ]; then
        rm -f "$halb"
        halt "In iCloud Drive ließ sich die Sicherung nicht ganz ablegen. Ist der Speicher voll?"
    fi
    mv -n "$halb" "$ZIEL/$name" || true
    [ ! -e "$halb" ] || rm -f "$halb" # somebody else was faster: that one stays
    geholt=$((geholt + 1))
done <"$neu/liste"
sync

# ---- tell the Pi, and only what is true

frisch=$(cut -d ' ' -f 1 "$neu/liste" | mit_alter |
    awk -v v=$VORAUS -v f=$FRISCH '$2 >= v && $2 <= f { print $1; exit }')
zukunft=$(cut -d ' ' -f 1 "$neu/liste" | mit_alter | awk -v v=$VORAUS '$2 < v { print $1; exit }')
[ -z "$zukunft" ] ||
    zukunft="Auf dem Pi trägt eine Sicherung einen Tag in der Zukunft: $zukunft. Ich nehme sie nicht. Stimmt dort die Uhr?"
[ -n "$frisch" ] || [ -z "$zukunft" ] || halt "Es gibt keine frische Sicherung. $zukunft"
[ -n "$frisch" ] ||
    halt "Die neueste Sicherung auf dem Pi ist älter als 26 Stunden. Läuft moss? Auf dem Pi: sudo moss-dienst stand"
soll=$(awk -v n="$frisch" '$1 == n { print $2; exit }' "$neu/liste")
falsch="In iCloud mit anderer Größe als auf dem Pi:${anders:- $frisch}. Ich überschreibe nichts. Leg sie woanders hin, dann hole ich sie neu."
ist_ganz "$frisch" "$soll" || halt "$falsch"
zum_pi angekommen >/dev/null 2>&1 ||
    halt "Die Sicherung liegt in iCloud, aber der Pi hat es nicht gehört. In einer Stunde sage ich es ihm wieder."

[ -z "$anders" ] || halt "$falsch" # and nothing goes: a damaged one may be one of the last three

# ---- old ones: as moss.backup does it. One dated in the future means a wrong clock, and then no age counts.

eigene | mit_alter | awk -v v=$VORAUS -v b=$BEHALTEN '$2 < v { exit } ++n > 3 && $2 > b { print $1 }' >"$neu/alt"
while read -r name; do
    rm -f "$ZIEL/$name" || halt "Alte Sicherungen in iCloud lassen sich nicht löschen. Die neue ist da."
done <"$neu/alt"
find "$ZIEL" -maxdepth 1 -type f -name '.moss-holen.??????' -mtime +0 -exec rm -f {} + # left by a run that was killed

[ -z "$zukunft" ] || halt "Die frische ist da. $zukunft"
sag "Alles da. Neu geholt: $geholt. Die neueste: $frisch"
