#!/bin/bash
# Does the wall hold? Looks from inside each service whether it can read its own secrets and no others:
#   sudo bash /opt/moss/aktuell/deploy/pi/pruefen.sh
# It only asks "can this be read", never prints a content and changes nothing. CI runs it too, but with another systemd.
set -euo pipefail
# shellcheck source=deploy/pi/moss-dienst
. "$(dirname "$0")/moss-dienst"

[[ $(id -u) == 0 ]] || halt "Bitte mit sudo."
nur_offen
FEHLER=0

GEHEIM=(bruecke/signal-cli chat/.config/moss/claude.env chat/.config/moss/claude-release.json daten/moss.db leben/moss
    kalender/.config/moss/google-client.json kalender/.config/moss/google-token.json)

darf() { # what a service may read
    case $1 in
        bruecke) sag bruecke/signal-cli ;;
        chat) sag chat/.config/moss/claude.env chat/.config/moss/claude-release.json daten/moss.db leben/moss ;;
        kalender) sag kalender/.config/moss/google-client.json kalender/.config/moss/google-token.json daten/moss.db ;;
        sicherung) sag daten/moss.db ;;
        wache) ;;
    esac
}

urteil() { # urteil NAME IST SOLL
    if [[ $2 == "$3" ]]; then
        sag "gut     $1"
    else
        sag "FEHLER  $1: ist '$2', soll '$3'"
        FEHLER=1
    fi
}

# Runs inside the wall. First what can be read, then: which process is number 1, what can be written, what is in /home.
# shellcheck disable=SC2016
BLICK='cd / || exit 1
for p; do [ ! -r "/var/lib/moss/$p" ] || printf "%s " "$p"; done
[ ! -r /var/lib/moss-ausgang ] || printf "ausgang "
echo "|"
for f in /proc/[0-9]*/comm; do read -r c <"$f" 2>/dev/null && case $c in systemd*|signal-cli*|python*) printf "%s " "$c";; esac; done
echo "|"
for p in / /etc /opt/moss /opt/moss/aktuell/src /var/lib /var/lib/moss /var/lib/moss-ausgang /usr/bin /home/linuxbrew/.linuxbrew /root; do
    [ ! -w "$p" ] || printf "%s " "$p"; done
echo "|"
ls -A /home'

pruefe() { # pruefe NAME DIENST PROZESSE KOMMANDO ...
    local name=$1 dienst=$2 prozesse=$3 da=() soll="" schreibt="" p bild
    shift 3
    for p in "${GEHEIM[@]}"; do
        [[ ! -e $DATEN/$p ]] || da+=("$p")
    done
    for p in ${da[@]+"${da[@]}"}; do
        [[ " $(darf "$dienst") " != *" $p "* ]] || soll+="$p "
    done
    [[ $dienst != sicherung ]] || { schreibt="$AUSGANG " soll+="ausgang "; }
    bild=$("$@" /bin/sh -c "$BLICK" sh ${da[@]+"${da[@]}"} </dev/null) || bild="kein Blick hinein"
    urteil "$name" "$bild" "$soll|"$'\n'"$prozesse|"$'\n'"$schreibt|"$'\n'"linuxbrew"
}

for dienst in bruecke chat kalender sicherung wache; do
    pruefe "$dienst" "$dienst" "" als "$dienst" --
done
# shellcheck disable=SC2016
urteil "sicherung hat kein Netz" "$(als sicherung -- /bin/sh -c 'grep -c : /proc/net/dev' </dev/null)" 1

# A step that takes 300 MB: over the limit of the watch it must end, with a higher limit it must not.
frisst() { als wache -p MemorySwapMax=0 "$@" -- "$PYTHON" -c 'b"x" * (300 << 20)' </dev/null >/dev/null 2>&1; }
if frisst; then ende="läuft weiter"; else ende="wird beendet"; fi
urteil "wer über seiner Speichergrenze liegt" "$ende" "wird beendet"
if frisst -p MemoryMax=600M; then ende="läuft weiter"; else ende="wird beendet"; fi
urteil "wer unter seiner Speichergrenze liegt" "$ende" "läuft weiter"

# the running services themselves, not only a step in their place
for dienst in bruecke chat; do
    pid=$(systemctl show -p MainPID --value "moss-$dienst.service")
    if [[ $pid == 0 ]]; then
        sag "–       $dienst läuft nicht, nur nachgestellt geprüft"
        continue
    fi
    prozess=$(tr -d '\n' <"/proc/$pid/comm")
    pruefe "$dienst, der laufende Dienst" "$dienst" "$prozess " \
        nsenter --target "$pid" --mount --pid --setuid "$(id -u moss)" --setgid "$(id -g moss)" --
done

for p in "${GEHEIM[@]}"; do
    [[ -e $DATEN/$p ]] || sag "–       $p gibt es noch nicht: danach noch einmal prüfen"
done
[[ $FEHLER == 0 ]] || halt "Die Wand hält nicht. Bitte moss anhalten (sudo moss-dienst stopp) und nachfragen."
sag "Die Wand hält."
