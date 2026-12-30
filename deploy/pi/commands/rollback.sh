# shellcheck shell=bash
# sudo mossd rollback: the version before the last update, also after an update that was cut off (docs/pi.md).
nur_offen
# shellcheck source=deploy/pi/switch.sh
. "$HIER/switch.sh"
allein
tausch=nein
if unfertig; then
    read -r alt neu tausch <"$UNFERTIG"
else
    neu=$(laufend)
    alt=$(readlink "/opt/moss/vor-$neu") || halt "Vor dieser Version gibt es hier keine andere. Nichts geändert."
    alt=${alt##*/}
fi
[[ $alt =~ ^[0-9a-f]{40}$ && -d /opt/moss/$alt/src ]] ||
    halt "Die alte Version liegt nicht mehr da. Nichts geändert, bitte nachfragen."

sag "Jetzt: $(version "$(laufend)")"
sag "Zurück auf: $(version "$alt")"

kopie=$DB.vor-$neu
lesbar() { # `passt` or `neuer`, judged by the old version alone: its helper fits its own code, a newer one may not
    als backup -- /usr/bin/env "PYTHONPATH=/opt/moss/$alt/src" \
        "$PYTHON" -P -s "/opt/moss/$alt/deploy/pi/db_copy.py" passt "$DB" </dev/null
}
# The yes was for a copy that is gone, and it is not in its place either: ask anew.
if [[ $tausch == ja && ! -e $kopie && $(lesbar) == neuer ]]; then tausch=nein; fi
if [[ $tausch != ja ]]; then # else the yes has been given, and the power went after it
    case $(lesbar || true) in
        passt)
            ja "Zurück auf $(version "$alt")? Alle Einträge bleiben." || halt "Nichts geändert."
            ;;
        neuer)
            if [[ ! -e $kopie ]]; then
                # The new version has rebuilt the database, so it was all there. A way back may have begun to replace it.
                [[ $(laufend) == "$neu" ]] || programm "$neu" "$alt" || exit 1
                rm -f "$UNFERTIG"
                halt "Das Update hat die Datenbank umgebaut, und die Kopie von davor gibt es nicht mehr (moss löscht sie nach 7 Tagen).
Nichts geändert, es bleibt bei der neuen Version. Steht moss, dann: sudo mossd start
Ist die Datenbank kaputt, hilft eine Sicherung: sudo mossd restore"
            fi
            sag "Das Update hat die Datenbank umgebaut. Zurück geht es nur mit der Kopie von davor.
Sie ist vom $(date -r "$kopie" '+%d.%m.%Y, %H:%M') Uhr. ALLES SEITDEM FEHLT DANN, neue Einträge und Änderungen. Was moss seitdem
vergessen sollte, ist wieder da, und eine Erinnerung kann noch einmal kommen. Die jetzige Datenbank bleibt liegen."
            ja "Zurück auf $(version "$alt")?" || halt "Nichts geändert."
            tausch=ja
            ;;
        *) halt "Die Datenbank lässt sich nicht lesen. Nichts geändert.
Eine Sicherung einsetzen: sudo mossd restore, dann sudo mossd swap" ;;
    esac
fi

stillstand
if [[ $tausch != ja && $(lesbar) != passt ]]; then
    halt "Die Datenbank wurde gerade eben umgebaut. Nichts geändert. Bitte noch einmal: sudo mossd rollback"
fi
merke "$alt" "$neu" "$tausch" || halt "Das ließ sich nicht vorbereiten. Ist die Karte voll? Nichts geändert."
programm "$alt" "$neu" || exit 1 # `aufraeumen` says which command to type
# shellcheck disable=SC2016  # the inner shell gets the values as $1 and $2
als chat -- /bin/sh -c 'test ! -e "$1.vor-$2" || { cp -p "$1.vor-$2" "$1.neu" && mv -f "$1.neu" "$1"; }' \
    sh "$FREIGABE" "$neu" || exit 1
if [[ $tausch == ja ]]; then
    einsetzen "$kopie" || exit 1
    [[ $(lesbar) == passt ]] || halt "Die Datenbank passt noch nicht zur alten Version."
fi
sync
rm -f "$UNFERTIG"
anhalten # another window could have started the new version again
starte_und_warte || halt "Die alte Version ist wieder eingesetzt, hat sich aber noch nicht gemeldet. Ist das Internet da?
Nachsehen: sudo mossd status"
sag "Fertig. Zurückgestellt von $(version "$neu") auf $(version "$alt")."
