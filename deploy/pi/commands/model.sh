# shellcheck shell=bash
# sudo mossd model [remove]: loads the small language model and the package that runs it (docs/pi.md, "The small model"),
# or takes both away again. Both are named here with their checksum, and nothing with another one is ever used. root only
# downloads, compares and unpacks: they run as `moss-model.service`, behind the wall and without a network.
ORT=/opt/moss/modell
VORRAT=/var/cache/moss-modell # what the package makes of the model file at its first start
MODELL=$ORT/gemma-4-E2B-it.litertlm
MODELL_VON=https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm/resolve/c6a1202a829ddd234650c1adaebfa7215c935c8b/gemma-4-E2B-it.litertlm
MODELL_BYTES=2481831936
MODELL_SUMME=3bbd6af6e175fec302cf1a0ebbbf13a0dd15a446215e20abec980042d9f27415
PAKET=$ORT/litert_lm_api-0.21.0-py3-none-manylinux_2_27_aarch64.whl
PAKET_VON=https://files.pythonhosted.org/packages/02/ed/fcc1b32cbfb9b87378b2347ce5264960ff3317fdb6a3ef3822bb55c41d34/litert_lm_api-0.21.0-py3-none-manylinux_2_27_aarch64.whl
PAKET_BYTES=28658867
PAKET_SUMME=6d8a4fae92bbdd2cbb6dfcd9134201c4f1db1fda20e6b370babbae66637f612e
DAZU=900000000 # bytes: the unpacked package and $VORRAT

nur_offen
! unfertig || exit 1
[[ -z ${1:-} || $1 == remove ]] || halt "Das kenne ich nicht: $1. Laden: sudo mossd model. Entfernen: sudo mossd model remove"
exec 8>/run/mossd-modell.lock
flock -n 8 || halt "In einem anderen Fenster läuft das gerade schon. Nichts geändert."
umask 022 # `moss` must be able to read it

if [[ ${1:-} == remove ]]; then
    [[ -e $ORT || -e $VORRAT ]] || halt "Hier liegt kein Sprachmodell. Es gibt nichts zu tun."
    ja "Das kleine Sprachmodell entfernen? moss läuft ohne es weiter." || halt "Nichts geändert."
    systemctl stop moss-model.service
    rm -rf "$ORT" "$VORRAT" "$DATEN/modell/socket" # with the socket there the chat would take the model for broken
    sag "Entfernt. Wieder holen: sudo mossd model"
    return 0
fi

# shellcheck source=deploy/pi/checks.sh
. "$HIER/checks.sh"

bytes() { if [[ -f $1 ]]; then wc -c <"$1" | tr -d ' '; else sag 0; fi; }
stimmt() { [[ $(sha256sum "$1" | cut -d' ' -f1) == "$2" ]]; } # stimmt DATEI SUMME
gb() { LC_ALL=C awk -v b="$1" 'BEGIN { printf "%.1f\n", b / 1e9 }' | tr . ,; }
pruefe_da() { # pruefe_da ZIEL SUMME: what lies there and does not fit goes, so that it is loaded anew
    [[ -f $1 ]] && ! stimmt "$1" "$2" || return 0
    sag "${1##*/} ist beschädigt und wird neu geladen."
    rm -f "$1"
}
rest() { # rest ZIEL BYTES: what is still to be loaded
    local da
    da=$(bytes "$1.teil")
    if [[ -f $1 ]] || ((da >= $2)); then sag 0; else sag "$(($2 - da))"; fi
}
hole() { # hole ZIEL VON BYTES SUMME: goes on where it stopped, and gives the name only to what fits
    local versuch
    [[ ! -f $1 ]] || return 0
    for versuch in 1 2 3 4 5; do # not `--retry` of curl: that begins again where this command began
        if (($(bytes "$1.teil") >= $3)) ||
            curl --fail --location --proto '=https' --proto-redir '=https' --connect-timeout 30 --speed-limit 1000 \
                --speed-time 60 --max-filesize "$3" --progress-bar --continue-at - --output "$1.teil" "$2"; then
            break
        fi
        ((versuch < 5)) ||
            halt "Das Laden hat aufgehört. Was da ist, bleibt, und es geht dort weiter: sudo mossd model"
        sag "Das Laden stockt. Ich versuche es gleich weiter."
        sleep 5
    done
    if ! stimmt "$1.teil" "$4"; then
        rm -f "$1.teil"
        halt "${1##*/} ist nicht die Datei, die moss erwartet. Ich habe sie nicht benutzt und wieder gelöscht.
moss läuft ohne sie weiter. Versuch es noch einmal: sudo mossd model. Kommt das wieder, bitte nachfragen."
    fi
    sync
    mv -f "$1.teil" "$1"
}

if [[ -e $MODELL ]]; then sag "Ich prüfe, was schon da ist. Das kann eine Minute dauern."; fi
pruefe_da "$MODELL" "$MODELL_SUMME"
pruefe_da "$PAKET" "$PAKET_SUMME"
if [[ ! -f $MODELL || ! -f $PAKET ]]; then
    laden=$(($(rest "$MODELL" "$MODELL_BYTES") + $(rest "$PAKET" "$PAKET_BYTES")))
    brauche=$((laden + DAZU))
    frei=$(($(df -Pk /opt/moss | awk 'NR == 2 { print $4 }') * 1024))
    ((frei > brauche + 500000000)) || halt "Dafür fehlt der Platz: Es braucht noch $(gb "$brauche") GB und etwas Luft, frei sind $(gb "$frei") GB. Nichts geladen."
    sag "Das Sprachmodell ist von Google und läuft nur hier auf dem Pi, ohne Internet. Zu laden sind noch $(gb "$laden") GB.
Auf der Karte belegt es am Ende etwa 3,4 GB, frei sind $(gb "$frei") GB."
    [[ -n ${MOSSD_GUIDE:-} ]] || ja "Jetzt laden? moss läuft dabei weiter." || halt "Nichts geladen. moss läuft auch ohne."
    mkdir -p "$ORT"
    hole "$PAKET" "$PAKET_VON" "$PAKET_BYTES" "$PAKET_SUMME"
    hole "$MODELL" "$MODELL_VON" "$MODELL_BYTES" "$MODELL_SUMME"
fi

systemctl stop moss-model.service
rm -rf "$ORT/paket" "$VORRAT" # made anew, for a half one has no checksum that would show it
# The Python of the system, as root: a wheel is a ZIP file, and nothing that lies in it is run here.
python3 -I -m zipfile -e "$PAKET" "$ORT/paket" ||
    halt "Das Paket ließ sich nicht auspacken. Ist die Karte voll? moss läuft ohne das Modell weiter."
# The place inside the folder of the chat first, and as `moss`: systemd would make it for root.
(umask 077 && runuser -u moss -- mkdir -p "$DATEN/chat/.config/moss/modell")
install -d -o moss -g moss -m 0700 "$DATEN/modell"
sync
if ! systemctl is-active --quiet moss.target; then
    sag "Alles da. Das Modell startet zusammen mit moss: sudo mossd start"
    return 0
fi
systemctl start moss-model.service
systemctl try-restart moss-chat.service # a folder that was missing at its start does not appear in it later
sag "Alles da. Das Modell startet jetzt. Das dauert ein paar Minuten."
ende=$((SECONDS + FRIST))
while pruefe_modell && [[ $ZUSTAND != fertig ]] && ((SECONDS < ende)); do sleep 2; done
[[ $ZUSTAND == fertig ]] || halt "Es läuft noch nicht: $WAS"
sag "Fertig. Das Sprachmodell läuft."
