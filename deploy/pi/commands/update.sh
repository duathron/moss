# shellcheck shell=bash
# sudo mossd update: a new version of moss, only after a yes (docs/pi.md). Until then nothing of it is run.
QUELLE=https://github.com/duathron/moss.git

nur_offen
! unfertig || exit 1
# shellcheck source=deploy/pi/switch.sh
. "$HIER/switch.sh"
# shellcheck source=deploy/pi/checks.sh
. "$HIER/checks.sh"
allein
alt=$(laufend)
! halber_tausch || halt "Ein Tausch der Datenbank ist abgebrochen. Zuerst: sudo mossd swap"
[[ -e $DB ]] || halt "moss hat noch keine Daten, da geht es einfacher:
sudo git -C $REPO pull
sudo sh $REPO/deploy/pi/setup.sh"

sag "Ich sehe nach, ob es etwas Neues gibt."
GIT_TERMINAL_PROMPT=0 git -C "$REPO" -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=60 \
    fetch -q --no-tags "$QUELLE" +refs/heads/main:refs/moss/main ||
    halt "Das Holen hat nicht geklappt. Nichts geändert, moss läuft weiter. Ist das Internet da? Dann noch einmal."
neu=$(git -C "$REPO" rev-parse --verify refs/moss/main)
if [[ $neu == "$alt" ]]; then
    sag "Du hast schon die neueste Version: $(version "$alt")."
    return 0
fi
git -C "$REPO" merge-base --is-ancestor "$alt" "$neu" ||
    halt "Die Version auf GitHub baut nicht auf der auf, die hier läuft. Das darf nicht sein. Nichts geändert, bitte nachfragen."

sag ""
sag "Jetzt: $(version "$alt")"
sag "Neu: $(version "$neu")"
sag ""
sag "Das ist neu:"
# A title could carry signs that hide other lines on the screen.
git -C "$REPO" log --first-parent --format='  %cd  %s' --date=format:%d.%m.%Y "$alt..$neu" |
    perl -CS -pe 's/[^\P{C}\n]//g'
git -C "$REPO" diff --shortstat "$alt" "$neu"
sag "Jede Zeile davon (q beendet): sudo git -C $REPO diff ${alt:0:12} ${neu:0:12}"
sag ""

rm -rf /opt/moss/neu.?????? # of tries that broke off
if [[ ! -d /opt/moss/$neu ]]; then
    ordner=$(mktemp -d /opt/moss/neu.XXXXXX) || halt "Kein Platz auf der Karte. Nichts geändert, moss läuft weiter."
    # The folder gets its name only when every file of it is on the card.
    { git -C "$REPO" --work-tree="$ordner" checkout -q "$neu" -- . && chmod 0755 "$ordner" && sync &&
        mv "$ordner" "/opt/moss/$neu"; } ||
        halt "Die neue Version ließ sich nicht ablegen. Ist die Karte voll? Nichts geändert, moss läuft weiter."
fi

# Has a file changed that the release is bound to, or the rules for it? The old code reads the new files, it runs none.
if [[ -e $FREIGABE ]] && ! als chat -- "$PYTHON" -P -s -c '
import sys
from pathlib import Path
from moss import release
old, new = ((release.src_sha256(one), (one / "release.py").read_bytes()) for one in map(Path, sys.argv[1:]))
sys.exit(old != new)' "/opt/moss/$alt/src/moss" "/opt/moss/$neu/src/moss" </dev/null 2>/dev/null; then
    sag "ACHTUNG: Danach hilft Claude beim Verstehen erst wieder mit einer neuen Freigabe. Sie entsteht am Mac. Ablegen, wenn
das Update fertig ist: sudo mossd set claude-release FILE. Alles andere läuft auch ohne sie."
fi
ja "Jetzt umstellen auf $(version "$neu")? moss schweigt dabei ein paar Minuten." || halt "Nichts geändert, moss läuft weiter."

# ---- after the yes. Until `merke` a failure leaves the old version as it was, and `aufraeumen` starts it again.

gesichert || halt "Die Sicherung hat nicht geklappt, darum kein Update. moss läuft weiter mit der alten Version."
stillstand
als backup -- "$PYTHON" -P -s "$HIER/db_copy.py" machen "$DB" "$DB.vor-$neu" ||
    halt "Die Kopie der Datenbank hat nicht geklappt, darum kein Update. Die alte Version startet wieder."
# shellcheck disable=SC2016  # the inner shell gets the values as $1 and $2
{ als chat -- /bin/sh -c 'rm -f "$1.vor-$2" && { test ! -e "$1" || cp -p "$1" "$1.vor-$2"; }' sh "$FREIGABE" "$neu" &&
    verweise "/opt/moss/vor-$neu" "/opt/moss/$alt" && merke "$alt" "$neu" nein; } ||
    halt "Das Update ließ sich nicht vorbereiten. Ist die Karte voll? Die alte Version startet wieder."

programm "$neu" "$alt" || exit 1 # `aufraeumen` says which command to type
anhalten && touch "$UNFERTIG" # another window could have started the old version again, and that gives signs too
starte_und_warte || halt "Die neue Version hat sich nicht gemeldet. Ist das Internet weg, kommt das Zeichen erst, wenn es
wieder da ist. Nachsehen: sudo mossd status"
rm -f "$UNFERTIG"
sag "Fertig. Umgestellt von $(version "$alt") auf $(version "$neu").
Stimmt etwas nicht: sudo mossd rollback"

pruefe_einrichtung
if [[ $ZUSTAND == offen ]]; then
    # In a shell of its own: no answer is a no, the update has worked.
    if (ja "Zu dieser Version gehört noch ein Schritt am System. Jetzt gleich? moss läuft dabei weiter."); then
        einrichten || halt "Dieser Schritt hat nicht geklappt. moss läuft trotzdem. Noch einmal: sudo mossd setup"
        sag "Auch dieser Schritt ist fertig."
    else
        sag "Dann später: sudo mossd setup"
    fi
elif [[ $ZUSTAND == kaputt ]]; then
    sag "Einrichtung: $WAS"
fi
