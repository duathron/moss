# shellcheck shell=bash
# sudo mossd check: does the wall hold? Looks from inside each service whether it can read its own secrets and no others.
# It only asks "can this be read", never prints a content and changes nothing. CI runs it too, but with another systemd.
nur_offen
FEHLER=0

GEHEIM=(bruecke/signal-cli chat/.config/moss/claude.env chat/.config/moss/claude-release.json daten/moss.db leben/moss
    kalender/.config/moss/google-client.json kalender/.config/moss/google-token.json
    kalender/.config/moss/google-events-token.json
    drive/.config/moss/google-client.json drive/.config/moss/google-drive-token.json modell)

darf() { # what a service may read
    case $1 in
        bridge) sag bruecke/signal-cli ;;
        chat) sag chat/.config/moss/claude.env chat/.config/moss/claude-release.json daten/moss.db leben/moss ;;
        calendar) sag kalender/.config/moss/google-client.json kalender/.config/moss/google-token.json \
            kalender/.config/moss/google-events-token.json daten/moss.db ;;
        backup) sag daten/moss.db ;;
        upload) sag drive/.config/moss/google-client.json drive/.config/moss/google-drive-token.json ;;
        model) sag modell ;; # the folder of its socket. The chat sees it too, at another place
        watch) ;;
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
for p in / /etc /opt/moss /opt/moss/aktuell/src /opt/moss/modell /var/lib /var/lib/moss /var/lib/moss-ausgang /usr/bin /home/linuxbrew/.linuxbrew /root; do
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
    [[ $dienst != backup ]] || { schreibt="$AUSGANG " soll+="ausgang "; }
    [[ $dienst != upload ]] || soll+="ausgang "
    bild=$("$@" /bin/sh -c "$BLICK" sh ${da[@]+"${da[@]}"} </dev/null) || bild="kein Blick hinein"
    urteil "$name" "$bild" "$soll|"$'\n'"$prozesse|"$'\n'"$schreibt|"$'\n'"linuxbrew"
}

for dienst in bridge chat calendar backup upload watch model; do
    [[ $dienst != model || -d $DATEN/modell ]] || continue # the last lines name it
    pruefe "$dienst" "$dienst" "" als "$dienst" --
    [[ $dienst != backup && $dienst != model ]] ||
        urteil "$dienst hat kein Netz" "$(als "$dienst" -- /bin/sh -c 'grep -c : /proc/net/dev' </dev/null)" 1
done

# A step that takes 300 MB: over the limit of the watch it must end, with a higher limit it must not.
frisst() { als watch -p MemorySwapMax=0 "$@" -- "$PYTHON" -c 'b"x" * (300 << 20)' </dev/null >/dev/null 2>&1; }
if frisst; then ende="läuft weiter"; else ende="wird beendet"; fi
urteil "wer über seiner Speichergrenze liegt" "$ende" "wird beendet"
if frisst -p MemoryMax=600M; then ende="läuft weiter"; else ende="wird beendet"; fi
urteil "wer unter seiner Speichergrenze liegt" "$ende" "läuft weiter"

# the running services themselves, not only a step in their place
for dienst in bridge chat model; do
    pid=$(systemctl show -p MainPID --value "moss-$dienst.service")
    if [[ $pid == 0 ]]; then
        [[ $dienst != model || -f /opt/moss/modell/gemma-4-E2B-it.litertlm ]] || continue # nobody wants it here
        sag "–       $dienst läuft nicht, nur nachgestellt geprüft"
        continue
    fi
    prozess=$(tr -d '\n' <"/proc/$pid/comm")
    pruefe "$dienst, der laufende Dienst" "$dienst" "$prozess " \
        nsenter --target "$pid" --mount --pid --setuid "$(id -u moss)" --setgid "$(id -g moss)" --
    [[ $dienst != model ]] || urteil "model, läuft ohne Netz" "$(grep -c : "/proc/$pid/net/dev")" 1
done

for p in "${GEHEIM[@]}"; do
    [[ -e $DATEN/$p ]] || sag "–       $p gibt es noch nicht: danach noch einmal prüfen"
done
[[ $FEHLER == 0 ]] || halt "Die Wand hält nicht. Bitte moss anhalten (sudo mossd stop) und nachfragen."
sag "Die Wand hält."
