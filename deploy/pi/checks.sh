# shellcheck shell=bash
# How far is moss on this device? One check for each part, for `mossd status`, `mossd setup` and `mossd update`. Read by
# them inside mossd, uses its functions. A check looks at what is there now, changes nothing and sets
#
#   ZUSTAND  fertig, offen, kaputt, frei (not set up, and moss does without) or unsichtbar (cannot be seen from here)
#   WAS      the same for a human. If something is wrong it names the command that repairs it.
#   WARTEN   ja: it is on its way, or it waits for another part: here nothing has to be done
#   HAND     ja: that command replaces something or needs somebody to think, so `setup` only names it
# shellcheck disable=SC2034  # for the commands
REPO=/opt/moss/repo
GOOGLE=$DATEN/kalender/.config/moss
ALT=172800 # seconds: with an older backup or upload moss itself complains too (src/moss/copies.py)

ist() { ZUSTAND=$1 WAS=$2 HAND=${3:-} WARTEN=""; }
zu() { # the area is shut: nothing in it can be seen
    ! offen || return 1
    ist unsichtbar "der Datenbereich ist zu"
    WARTEN=ja
}
blick() { # blick DIENST WHAT: deploy/pi/look.py in the place of a service
    als "$1" -- "$PYTHON" -P -s "$HIER/look.py" "$2" </dev/null 2>/dev/null
}
dienst() { systemctl show -p "$2" --value "moss-$1.service"; }
alter() { sag "$(($(date +%s) - $(date -r "$1" +%s)))"; } # of a file, in seconds

pruefe_bereich() {
    if offen; then
        ist fertig "ist offen"
    elif [[ -e $TRESOR ]]; then
        ist offen "ist ZU: sudo mossd unlock"
    else
        ist kaputt "gibt es noch nicht. Zuerst: sudo sh $REPO/deploy/pi/setup.sh" ja
    fi
}
pruefe_abgebrochen() { # BEFEHL: the command that brings it to its end
    BEFEHL=""
    ! zu || return 0
    if unfertig; then
        BEFEHL=rollback
        ist kaputt "das letzte Update. Verloren ist nichts: sudo mossd rollback"
    elif halber_tausch || [[ -e $ZURUECK && (! -e $DB || $DB -ef $ZURUECK || -n $(find "$DB" -links +1)) ]]; then
        BEFEHL=swap
        ist kaputt "eine zurückgeholte Datenbank ist noch nicht eingesetzt: sudo mossd swap"
    elif [[ -L $VORHER ]]; then
        BEFEHL=monthly
        ist kaputt "der Monatslauf. Verloren ist nichts: sudo mossd monthly"
    else
        ist fertig "nichts"
    fi
}
halb() { # something was cut off: until that is finished the database may be the old one, the new one or none
    pruefe_abgebrochen
    [[ $ZUSTAND == kaputt ]] || return 1
    ist unsichtbar "erst, wenn das Abgebrochene fertig ist"
    WARTEN=ja
}
pruefe_einrichtung() { # Has setup.sh of this version been here? It looks itself, so there is no second list.
    local geholt laeuft fehlt
    geholt=$(git -C "$REPO" rev-parse --verify -q HEAD 2>/dev/null) || true
    laeuft=$(readlink /opt/moss/aktuell) || true
    if [[ -z $geholt || ${laeuft##*/} != "$geholt" ]] && [[ -e $DB ]]; then
        # setup.sh takes what lies in $REPO. With data there, only `mossd update` may change the version.
        ist kaputt "der Ordner $REPO passt nicht zu der Version, die läuft. setup.sh nicht starten, bitte nachfragen" ja
    elif ! grep -q -e '--look' "$HIER/setup.sh"; then # an older one would not look but do
        ist unsichtbar "diese Version kann nicht nachsehen"
    elif fehlt=$(sh "$HIER/setup.sh" --look 2>/dev/null); then
        ist fertig "passt zu dieser Version"
    else
        ist offen "es fehlt noch ${fehlt//$'\n'/, }: sudo mossd setup"
    fi
}
einrichten() { MOSSD_GUIDE=ja sh "$HIER/setup.sh" </dev/null; } # with the area open it asks for nothing
pruefe_schluessel() {
    if [[ ! -e $SCHLUESSEL ]]; then
        ist offen "fehlt: sudo mossd set backup-key FILE"
    elif grep -q '^-----BEGIN PGP PUBLIC KEY BLOCK-----' "$SCHLUESSEL"; then
        ist fertig "liegt da"
    else
        ist kaputt "das ist keiner: sudo mossd set backup-key FILE" ja
    fi
}
pruefe_konto() { # NAME: the user name, as far as the bridge knows it
    local gesehen
    NAME=""
    ! zu || return 0
    gesehen=$(blick bridge konto) || gesehen=""
    case $gesehen in
        leer) ist offen "noch keins auf diesem Gerät: sudo mossd add account" ;;
        da*)
            ist fertig "ist auf diesem Gerät"
            [[ ! $gesehen =~ ^da\ ([A-Za-z0-9_.]{3,48})$ ]] || NAME=${BASH_REMATCH[1]}
            ;;
        rest) # The takeover can have worked all the same. Doing it again can lock the account.
            ist kaputt "ein Versuch hat hier kein gültiges Konto hinterlassen, oder Signal hat es abgemeldet. Nicht wiederholen, es kann trotzdem umgezogen sein. Nachsehen: sudo mossd find id. Was es bedeutet: docs/signal.md, Schritt 3. Von vorn nur mit: sudo mossd reset account" ja ;;
        *) ist unsichtbar "die Dateien der Signal-Brücke ließen sich gerade nicht lesen. In ein paar Minuten noch einmal: sudo mossd setup. Bleibt es so, bitte nachfragen und das Konto nicht noch einmal übernehmen" ;;
    esac
}
pruefe_name() { # signal-cli has no command that shows the own name, so this is what stands in its file
    pruefe_konto
    if [[ $ZUSTAND != fertig ]]; then
        ist unsichtbar "erst mit dem Signal-Konto"
        WARTEN=ja
    elif [[ -n $NAME ]]; then
        ist fertig "$NAME"
    else
        ist unsichtbar "die Signal-Brücke kennt keinen. Festlegen: sudo mossd set username NAME"
    fi
}
zaehle() { # ELTERN, KALENDER (allowed), GELESEN (read, without a problem), ABGEMELDET (Google refuses the login)
    local gesehen
    ELTERN=0 KALENDER=0 GELESEN=0 ABGEMELDET=0
    [[ -e $DB ]] || return 0
    gesehen=$(blick backup daten) && [[ $gesehen =~ ^[0-9]+\ [0-9]+\ [0-9]+\ [0-9]+$ ]] || return 1
    read -r ELTERN KALENDER GELESEN ABGEMELDET < <(sag "$gesehen")
}
# A look can fail for many reasons, and most of them do not lie in the database. So this must not lead to a backup.
NICHT_GELESEN="die Datenbank ließ sich gerade nicht lesen. In ein paar Minuten noch einmal: sudo mossd setup. Bleibt es so, bitte nachfragen"
pruefe_eltern() {
    ! zu && ! halb || return 0
    if [[ ! -e $DB && -n $(compgen -G "$DB-*") ]]; then
        ist kaputt "die Datenbank fehlt, aber ein Teil von ihr liegt noch da. Nichts löschen, bitte nachfragen" ja
    elif [[ ! -e $DB && -n $(neueste) ]]; then
        ist kaputt "die Datenbank fehlt, aber es gibt eine Sicherung: sudo mossd restore, dann sudo mossd swap" ja
    elif ! zaehle; then
        ist unsichtbar "$NICHT_GELESEN"
    elif ((ELTERN >= 2)); then
        ist fertig "beide eingetragen"
    else
        ist offen "$ELTERN von 2 eingetragen: sudo mossd find id, dann sudo mossd add parent"
    fi
}
pruefe_jemand() {
    pruefe_eltern
    [[ $ZUSTAND != offen || $ELTERN == 0 ]] || ist fertig "eingetragen"
}
pruefe_claude() {
    ! zu || return 0
    if [[ -s $DATEN/chat/.config/moss/claude.env ]]; then
        ist fertig "abgelegt"
    else
        ist offen "fehlt: sudo mossd set claude-key"
    fi
}
pruefe_freigabe() { # moss says at its start when the release does not fit; only the present run counts.
    local lauf log nicht=""
    ! zu || return 0
    lauf=$(dienst chat InvocationID)
    if [[ ! -e $DATEN/chat/.config/moss/claude-release.json ]]; then
        ist offen "fehlt: sudo mossd set claude-release FILE"
    elif [[ ! -e $DATEN/chat/.config/moss/claude.env ]]; then
        ist unsichtbar "abgelegt, aber der Schlüssel fehlt: sudo mossd set claude-key"
    elif [[ -z $lauf ]]; then
        ist unsichtbar "abgelegt, der Chat läuft nicht"
    else
        log=$(journalctl -q -o cat "_SYSTEMD_INVOCATION_ID=$lauf") || true
        [[ $log != *'Claude ordnet gerade keine Sätze zu'* ]] || nicht="ordnet keine Sätze zu"
        [[ $log != *'Claude führt gerade keine Gespräche'* ]] || nicht="${nicht:+$nicht und }führt keine Gespräche"
        case $log in
            *'gültige Freigabe fehlt'*)
                ist kaputt "passt nicht zu dieser Version, Claude hilft nicht beim Verstehen. Eine neue entsteht am Mac: sudo mossd set claude-release FILE" ja ;;
            *'Claude lässt sich nicht einrichten'* | *'claude off until restart'*)
                ist kaputt "abgelegt, aber Claude ist AUS: journalctl -u moss-chat, oft ist es der Schlüssel: sudo mossd set claude-key" ja ;;
            *'Claude ordnet gerade keine Sätze zu'* | *'Claude führt gerade keine Gespräche'*)
                ist kaputt "passt nur zum Teil zu dieser Version: Claude $nicht. Eine neue entsteht am Mac: sudo mossd set claude-release FILE" ja ;;
            *'Der Chat über Signal läuft'*) ist fertig "abgelegt, nichts beanstandet" ;;
            *) ist unsichtbar "abgelegt. Ob sie passt, steht nicht im Log: sudo mossd stop, dann sudo mossd start" ;;
        esac
    fi
}
pruefe_google() {
    ! zu || return 0
    if [[ -s $GOOGLE/google-client.json ]]; then
        ist fertig "abgelegt"
    else
        ist offen "fehlt: sudo mossd set google-client FILE"
    fi
}
pruefe_anmeldung() {
    ! zu || return 0
    if [[ ! -s $GOOGLE/google-token.json ]]; then
        ist offen "fehlt: sudo mossd calendar login"
    elif ! zaehle; then
        ist unsichtbar "ist da. Ob Google sie noch annimmt: $NICHT_GELESEN"
    elif ((ABGEMELDET > 0)); then
        ist kaputt "Google verlangt eine neue: sudo mossd calendar login, danach sudo mossd calendar read" ja
    else
        ist fertig "ist da"
    fi
}
pruefe_kalender() {
    ! zu && ! halb || return 0
    if ! zaehle; then
        ist unsichtbar "$NICHT_GELESEN"
    elif ((KALENDER == 0)); then
        ist offen "noch keiner erlaubt: sudo mossd calendar show"
    elif ((GELESEN < KALENDER)); then
        ist kaputt "nur $GELESEN von $KALENDER gelesen: sudo mossd calendar read"
    else
        ist fertig "$KALENDER erlaubt und gelesen"
    fi
}
pruefe_eintragen() { # moss enters appointments only if somebody wants it: a login of its own, and one calendar for it
    local gesehen wie warten
    ! zu && ! halb || return 0
    if [[ ! -s $GOOGLE/google-events-token.json ]]; then
        ist frei "nicht eingerichtet: sudo mossd calendar login-write"
        return
    fi
    gesehen=$(blick backup eintragen) && [[ $gesehen =~ ^(aus|gut|login|refused|unreadable)\ [0-9]+$ ]] || {
        ist unsichtbar "$NICHT_GELESEN"
        return
    }
    read -r wie warten < <(sag "$gesehen")
    if [[ $warten == 0 ]]; then warten="nichts wartet"; else warten="$warten warten auf Google"; fi
    case $wie in
        aus) ist offen "noch kein Kalender dafür, $warten: sudo mossd calendar show, dann sudo mossd calendar write N" ;;
        gut) ist fertig "geht, $warten" ;;
        login) ist kaputt "$warten. Google verlangt eine neue Anmeldung: sudo mossd calendar login-write" ja ;;
        refused) ist kaputt "$warten. Der Kalender muss dem moss-Konto gehören und für beide erlaubt sein: sudo mossd calendar show" ja ;;
        *) ist kaputt "$warten. moss versucht es jede halbe Stunde. Jetzt gleich: sudo mossd calendar read" ;;
    esac
}
pruefe_zeichen() {
    local wert=""
    ! zu || return 0
    [[ ! -f $DATEN/leben/moss || -L $DATEN/leben/moss ]] || read -r -n 12 wert <"$DATEN/leben/moss" || true
    if [[ ! $wert =~ ^[1-9][0-9]{0,11}$ ]]; then
        ist offen "noch keins"
    elif (($(date +%s) - wert < 1200)); then
        ist fertig "$(vor "$wert")"
    else
        ist kaputt "$(vor "$wert"): moss arbeitet NICHT. Eben erst gestartet? Dann in 5 Minuten noch einmal. Sonst: sudo mossd setup"
    fi
}
pruefe_moss() {
    local name wert jetzt=0
    ! zu || return 0
    for name in bridge chat; do
        wert=$(dienst "$name" ActiveState)
        case $wert in
            active) ;;
            inactive)
                ist offen "steht: sudo mossd start"
                return
                ;;
            *)
                ist kaputt "$name kommt nicht hoch ($wert): journalctl -u moss-$name -n 20"
                return
                ;;
        esac
    done
    pruefe_zeichen
    if [[ $ZUSTAND == fertig ]]; then
        ist fertig "läuft, letztes Zeichen $WAS"
        return
    fi
    # The sign from before a restart is old. moss gives a new one after two to three minutes.
    wert=$(dienst chat ActiveEnterTimestampMonotonic)
    [[ ! -r /proc/uptime ]] || read -r jetzt _ </proc/uptime
    if [[ $wert =~ ^[0-9]+$ ]] && ((${jetzt%.*} - wert / 1000000 < 300)); then
        ist offen "eben gestartet, noch ohne Lebenszeichen"
        WARTEN=ja
    else
        ist kaputt "läuft, aber ohne Lebenszeichen: journalctl -u moss-chat -n 20"
    fi
}
pruefe_sicherung() {
    local name
    name=$(neueste)
    if [[ -z $name ]]; then
        ist offen "noch keine: sudo mossd backup"
    elif (($(alter "$AUSGANG/$name") > ALT)); then
        ist kaputt "$name, $(vor_datei "$AUSGANG/$name"). Das ist zu alt: sudo mossd backup"
    else
        ist fertig "$name, $(vor_datei "$AUSGANG/$name")"
    fi
}
pruefe_drive() {
    local gut=$STAND/upload/gut
    ! zu || return 0
    if [[ ! -f $DATEN/drive/.config/moss/google-drive-token.json ]]; then
        ist frei "nicht eingerichtet: sudo mossd drive login"
    elif [[ -e $STAND/upload/anmelden ]]; then
        ist kaputt "$(vor_datei "$gut"). Google verlangt eine neue Anmeldung: sudo mossd drive login" ja
    elif [[ ! -f $gut ]] || (($(alter "$gut") > ALT)); then
        ist kaputt "$(vor_datei "$gut"). Noch einmal: sudo systemctl start moss-upload"
    else
        ist fertig "$(vor_datei "$gut")"
    fi
}
sieht_durch() { # moss says in its log when the model has seen all that is open. Until then Claude does not know it all.
    local lauf log
    lauf=$(dienst chat InvocationID)
    [[ -n $lauf ]] || return 0
    log=$(journalctl -q -o cat "_SYSTEMD_INVOCATION_ID=$lauf") || true
    # Without the start of this run in the log the other line may be gone too, and nobody knows.
    [[ $log == *'Der Chat über Signal läuft'* && $log != *'hat die offene Liste durchgesehen'* ]] || return 0
    sag ". moss sieht noch durch, was offen ist, das dauert ein paar Minuten"
}
pruefe_modell() { # the chat asks it, so the chat must reach it
    local ort=/opt/moss/modell wert
    ! zu || return 0
    if [[ ! -f $ort/gemma-4-E2B-it.litertlm ]]; then
        if [[ -n $(compgen -G "$ort/*.teil") ]]; then
            ist frei "nicht fertig geladen: sudo mossd model"
        else
            ist frei "nicht eingerichtet: sudo mossd model"
        fi
        return
    fi
    wert=$(dienst model ActiveState)
    if [[ $wert == inactive ]]; then
        ist offen "steht: sudo mossd start"
    elif [[ $wert != active ]]; then
        ist kaputt "kommt nicht hoch ($wert): journalctl -u moss-model -n 20, dann noch einmal: sudo mossd model"
    else
        case $(blick chat modell) in
            bereit) ist fertig "läuft$(sieht_durch)" ;;
            arbeitet) ist fertig "läuft und hat gerade zu tun$(sieht_durch)" ;;
            startet)
                ist unsichtbar "wird gerade geladen, das dauert höchstens ein paar Minuten"
                WARTEN=ja
                ;;
            *) ist kaputt "läuft, aber der Chat erreicht es nicht. Noch einmal: sudo mossd model" ;;
        esac
    fi
}
pruefe_mac() {
    local da=/var/lib/moss-abholen/angekommen
    if [[ -f $da ]] && (($(alter "$da") > 604800)); then
        ist kaputt "$(vor_datei "$da"). Am Mac nachsehen: tail -n 3 ~/Library/Logs/moss-fetch.log" ja
    elif [[ -f $da ]]; then
        ist fertig "$(vor_datei "$da")"
    elif [[ -e /etc/ssh/moss-abholen.keys ]]; then
        ist unsichtbar "noch nie. Am Mac nachsehen: tail -n 3 ~/Library/Logs/moss-fetch.log"
    else
        ist frei "nicht eingerichtet: am Mac sh deploy/mac/setup.sh"
    fi
}
