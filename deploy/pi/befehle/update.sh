# shellcheck shell=bash
# sudo moss-dienst update: a new version of moss, only after a yes (docs/pi.md). Until then nothing of it is run.
QUELLE=https://github.com/duathron/moss.git

nur_offen
! unfertig || exit 1
# shellcheck source=deploy/pi/wechsel.sh
. "$HIER/wechsel.sh"
allein
alt=$(laufend)
[[ -e $DB ]] || halt "moss hat noch keine Daten, da geht es einfacher:
sudo git -C $REPO pull
sudo sh $REPO/deploy/pi/einrichten.sh"

sag "Ich sehe nach, ob es etwas Neues gibt."
GIT_TERMINAL_PROMPT=0 git -C "$REPO" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60 \
    fetch -q --no-tags "$QUELLE" +refs/heads/main:refs/moss/main ||
    halt "Das Holen hat nicht geklappt. Nichts geändert, moss läuft weiter. Ist das Internet da? Dann noch einmal."
neu=$(git -C "$REPO" rev-parse --verify refs/moss/main)
if [[ $neu == "$alt" ]]; then
    sag "Du hast schon die neueste Version, vom $(tag_von "$alt")."
    return 0
fi
git -C "$REPO" merge-base --is-ancestor "$alt" "$neu" ||
    halt "Die Version auf GitHub baut nicht auf der auf, die hier läuft. Das darf nicht sein. Nichts geändert, bitte nachfragen."

sag ""
sag "Neu seit dem $(tag_von "$alt"):"
# A title could carry signs that hide other lines on the screen.
git -C "$REPO" log --first-parent --format='  %cd  %s' --date=format:%d.%m.%Y "$alt..$neu" |
    LC_ALL=C tr -d '\000-\010\013-\037\177'
git -C "$REPO" diff --shortstat "$alt" "$neu"
sag "Jede Zeile davon (q beendet): sudo git -C $REPO diff ${alt:0:12} ${neu:0:12}"
sag ""

if [[ ! -d /opt/moss/$neu ]]; then
    ordner=$(mktemp -d /opt/moss/neu.XXXXXX) || halt "Kein Platz auf der Karte. Nichts geändert, moss läuft weiter."
    # The folder gets its name only when every file of it is on the card.
    { git -C "$REPO" --work-tree="$ordner" checkout -q "$neu" -- . && chmod 0755 "$ordner" && sync &&
        mv "$ordner" "/opt/moss/$neu"; } ||
        halt "Die neue Version ließ sich nicht ablegen. Ist die Karte voll? Nichts geändert, moss läuft weiter."
fi

passt() { # judged by the code that runs now
    als chat -- "$PYTHON" -P -s "$HIER/freigabe_passt.py" "/opt/moss/$neu/src/moss" "$1" || sag "passt nicht"
}
freigabe=""
case $(passt "$FREIGABE" </dev/null) in
    passt) sag "Die Claude-Freigabe passt auch zur neuen Version." ;;
    fehlt) sag "Es liegt keine Claude-Freigabe da. Claude hilft auch weiter nicht beim Verstehen." ;;
    *)
        sag "ACHTUNG: Die Claude-Freigabe passt nicht zur neuen Version. Ohne eine neue hilft Claude danach nicht mehr beim
Verstehen; alles andere läuft. Eine neue entsteht am Mac und kommt mit scp hierher."
        frag freigabe "Name der neuen Datei (keine: einfach Enter):"
        if [[ -n $freigabe ]]; then
            datei "$freigabe"
            if [[ $(passt - <"$freigabe") != passt ]]; then
                sag "Auch diese passt nicht zur neuen Version. Ich nehme sie nicht."
                freigabe=""
            fi
        fi
        if [[ -n $freigabe ]]; then
            sag "Diese passt."
        else
            ja "Ohne Claude beim Verstehen weitermachen?" || halt "Nichts geändert, moss läuft weiter."
        fi
        ;;
esac
ja "Jetzt umstellen? moss schweigt dabei ein paar Minuten." || halt "Nichts geändert, moss läuft weiter."

# ---- after the yes. Until `merke` a failure leaves the old version as it was, and `aufraeumen` starts it again.

sichern || halt "Die Sicherung hat nicht geklappt, darum kein Update. moss läuft weiter mit der alten Version."
stillstand
als sicherung -- "$PYTHON" -P -s "$HIER/kopie.py" machen "$DB" "$DB.vor-$neu" ||
    halt "Die Kopie der Datenbank hat nicht geklappt, darum kein Update. Die alte Version startet wieder."
# shellcheck disable=SC2016  # the inner shell gets the values as $1 and $2
{ als chat -- /bin/sh -c 'rm -f "$1.vor-$2" && { test ! -e "$1" || cp -p "$1" "$1.vor-$2"; }' sh "$FREIGABE" "$neu" &&
    verweise "/opt/moss/vor-$neu" "/opt/moss/$alt" && merke "$alt" "$neu" nein; } ||
    halt "Das Update ließ sich nicht vorbereiten. Ist die Karte voll? Die alte Version startet wieder."

programm "$neu" "$alt" || exit 1 # `aufraeumen` says which command to type
if [[ -n $freigabe ]]; then ablegen chat "$FREIGABE" <"$freigabe" || exit 1; fi
starte_und_warte || halt "Die neue Version hat sich nicht gemeldet. Ist das Internet weg, kommt das Zeichen erst, wenn es
wieder da ist. Nachsehen: sudo moss-dienst stand"
rm -f "$UNFERTIG"
sag "Fertig. moss läuft mit der Version vom $(tag_von "$neu"). Stimmt etwas nicht: sudo moss-dienst zurueck"
git -C "$REPO" diff --quiet "$alt" "$neu" -- deploy/pi/einrichten.sh deploy/pi/einrichten.d ||
    sag "Zu dieser Version gehört noch ein Schritt: sudo sh $REPO/deploy/pi/einrichten.sh"
