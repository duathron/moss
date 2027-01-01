# shellcheck shell=bash
# sudo mossd setup [FOLDER]: leads through the set-up, repairs what broke off and catches up (docs/pi.md, step 4).
#
# It remembers nothing: before and after each step the checks of checks.sh look at what is there. Every step is one of
# the single commands of `mossd`, run as a program of its own. So a `halt` ends that step and not the guide, and each
# one cleans up behind itself. Nothing that is there is deleted or replaced here: for that the single command is named.
# FOLDER is where deploy/mac/pi.sh has put the files of the Mac, in memory. It also stands for the open tunnel.
# shellcheck source=deploy/pi/switch.sh
. "$HIER/switch.sh"
# shellcheck source=deploy/pi/checks.sh
. "$HIER/checks.sh"

KOMMT=${1:-}
[[ -z $KOMMT || ($KOMMT =~ ^/dev/shm/moss-setup\.[A-Za-z0-9]{6}$ && -d $KOMMT && ! -L $KOMMT) ]] ||
    halt "Diesen Ordner kenne ich nicht. Hier auf dem Pi reicht: sudo mossd setup"
WER=${SUDO_USER:-NAME}
[[ $WER =~ ^[a-z_][a-z0-9_-]*$ ]] || WER=NAME
SCHRITTE=(bereich abgebrochen einrichtung schluessel konto name eltern claude freigabe google anmeldung kalender eintragen moss
    sicherung drive mac modell)

schritt() { # TITEL; WOZU: one sentence; DAVOR: what must be done first; DATEI: what the Mac brings, and WOHER it has it
    DAVOR="" DATEI="" WOHER=""
    case $1 in
        bereich) TITEL="Datenbereich" WOZU="Hier liegt alles, was der Familie gehört, verschlüsselt." ;;
        abgebrochen)
            TITEL="Abgebrochenes" DAVOR="bereich"
            WOZU="Das bringt zu Ende, was mittendrin aufgehört hat. Danach geht es normal weiter."
            ;;
        einrichtung)
            TITEL="Einrichtung" DAVOR="bereich abgebrochen"
            WOZU="Damit passt das System zu dieser Version von moss. Das dauert ein paar Minuten."
            ;;
        schluessel)
            TITEL="Schlüssel für die Sicherung" DATEI=backup-key.asc
            WOZU="Damit verschließt moss jede Sicherung. Öffnen kann sie nur, wer den privaten Schlüssel hat."
            WOHER="Er entsteht am Mac: docs/backup.md, Schritt 1."
            ;;
        konto)
            TITEL="Signal-Konto" DAVOR="bereich abgebrochen"
            WOZU="Über dieses Konto schreibt ihr mit moss. Das alte Gerät ist danach abgemeldet.
Halte Account ID und Recovery Key aus dem Passwortmanager bereit."
            ;;
        name)
            TITEL="Benutzername" DAVOR="konto"
            WOZU="Unter diesem Namen findet ihr moss bei Signal."
            ;;
        eltern)
            TITEL="Eltern" DAVOR="konto"
            WOZU="moss antwortet nur euch beiden, wenn ihr hier eingetragen seid. Dafür brauchst du das Handy."
            ;;
        jemand) TITEL="ein Elternteil" ;;
        claude)
            TITEL="Schlüssel für Claude" DAVOR="bereich abgebrochen"
            WOZU="Mit Claude versteht moss auch freie Sätze. Es geht ohne, aber schlechter."
            ;;
        freigabe)
            TITEL="Claude-Freigabe" DAVOR="bereich abgebrochen" DATEI=claude-release.json
            WOZU="Erst mit ihr fragt moss Claude. Sie gehört zu genau einer Version."
            WOHER="Sie entsteht am Mac bei der Messung. Nenne sie dort hinter der Adresse: sh deploy/mac/pi.sh NAME@moss.local DATEI"
            ;;
        google)
            TITEL="Datei von Google" DAVOR="bereich abgebrochen" DATEI=google-client.json
            WOZU="Damit darf sich moss bei Google anmelden."
            WOHER="Woher du sie bekommst: docs/calendar.md, Schritt 2."
            ;;
        anmeldung)
            TITEL="Anmeldung beim Kalender" DAVOR="google jemand"
            WOZU="Mit dieser Anmeldung liest moss eure Termine, ändern kann es damit nichts. Nimm im Browser das Konto von moss, nicht dein eigenes."
            ;;
        kalender)
            TITEL="Kalender" DAVOR="anmeldung"
            WOZU="moss liest nur Kalender, die du hier erlaubst."
            ;;
        eintragen)
            TITEL="Termine eintragen" DAVOR="kalender"
            WOZU="moss trägt dann Termine in euren gemeinsamen Kalender ein, immer erst nach eurem Ja. Ändern und löschen
wird es dort nichts. Der Kalender muss dem moss-Konto gehören: docs/calendar.md, Schritt 7. Es geht auch ohne."
            ;;
        moss)
            TITEL="moss" DAVOR="abgebrochen konto jemand"
            WOZU="Jetzt startet moss. Das erste Lebenszeichen kommt nach zwei bis fünf Minuten."
            ;;
        sicherung)
            TITEL="Sicherung" DAVOR="schluessel jemand"
            WOZU="Eine Sicherung jetzt gleich, danach jede Nacht von selbst."
            ;;
        drive)
            TITEL="Google Drive" DAVOR="google sicherung"
            WOZU="Die verschlüsselten Sicherungen liegen dann auch im Drive des moss-Kontos, falls der Pi kaputtgeht."
            ;;
        mac)
            TITEL="Abholen durch den Mac" DATEI=fetch-key.pub
            WOZU="Dein Mac holt dann jede Stunde die verschlüsselten Sicherungen, sonst nichts."
            WOHER="Er entsteht am Mac mit: sh deploy/mac/setup.sh"
            ;;
        modell)
            TITEL="Sprachmodell" DAVOR="bereich abgebrochen einrichtung"
            WOZU="Ein kleines Sprachmodell nur für diesen Pi. Es achtet mit darauf, dass nichts über Gesundheit oder
die Betreuung eines Kindes an Claude geht, und liest mit, wenn Claude nicht da ist. Dafür lädt es 2,5 GB und belegt etwa 3,4 GB. Es geht auch ohne."
            ;;
    esac
}

# ---- tools

mach() { # mach WORDS ...: one command of mossd. Ctrl-C ends it, and here goes on what comes next.
    local rc=0
    trap : INT
    [[ -z $TASTEN ]] || ist_geheim "$*" || stty echo
    MOSSD_GUIDE=ja "$HIER/mossd" "$@" || rc=$?
    [[ -z $TASTEN ]] || sperre
    trap 'exit 130' INT
    return "$rc"
}
frag_sichtbar() { # like `frag`, after what is left of a paste is gone
    if [[ -n $TASTEN ]]; then
        verwirf
        sperre
        stty echo
    fi
    frag "$1" "$2"
    [[ -z $TASTEN ]] || sperre
}
TUNNEL="    ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 $WER@moss.local"
tunnel() {
    if [[ -n $KOMMT ]]; then
        sag "Der Weg vom Mac hierher ist offen. Kopiere gleich die Adresse in den Browser am Mac."
        return
    fi
    sag "Der Browser läuft am Mac. Öffne dort zuerst ein zweites Fenster und lass es offen:
$TUNNEL
Kopiere dann die Adresse, die gleich erscheint, in den Browser am Mac."
}
von_hand() { # von_hand STEP: how to replace what is there, line by line. This guide does not do it.
    local befehl="sudo mossd set backup-key"
    case $1 in
        schluessel | freigabe)
            [[ $1 == schluessel ]] || befehl="sudo mossd set claude-release"
            sag "Willst du eine neue Datei einsetzen, dann am Mac, mit ihrem Namen statt DATEI:
    scp DATEI $WER@moss.local:/dev/shm/$DATEI
und danach hier:
    $befehl /dev/shm/$DATEI" ;;
        anmeldung | drive)
            sag "Wenn dieser Durchgang zu Ende ist, am Mac in einem zweiten Fenster, und lass es offen:
$TUNNEL
In diesem Fenster dann den Befehl von oben, und die Adresse, die er zeigt, in den Browser am Mac." ;;
    esac
}
kurz() { # what is open the guide does itself, without the command. A repair by hand must be named.
    [[ $ZUSTAND != offen && $ZUSTAND != frei ]] || WAS=${WAS%%: *}
}
liste() { # also says whether something is left to do
    local name wort
    NOCH="" FREIWILLIG="" UNKLAR=""
    sag ""
    sag "So steht es:"
    for name in "${SCHRITTE[@]}"; do
        schritt "$name"
        "pruefe_$name"
        case $ZUSTAND in
            unsichtbar)
                wort="nicht zu sehen"
                [[ -n $WARTEN ]] || UNKLAR+="${UNKLAR:+, }$TITEL"
                ;;
            frei) wort=freiwillig FREIWILLIG=ja ;;
            *) wort=$ZUSTAND ;;
        esac
        [[ $ZUSTAND != offen && $ZUSTAND != kaputt ]] || NOCH=ja
        kurz
        printf '  %-15s %s: %s\n' "$wort" "$TITEL" "$WAS"
    done
}

# ---- the steps. 0: done as far as the command knows, 5: left out by the operator, everything else: failed.

tu_bereich() { mach unlock; }
tu_abgebrochen() {
    local davor rc=0
    davor=$(readlink /opt/moss/aktuell) || true
    mach "$BEFEHL" || rc=$?
    [[ $(readlink /opt/moss/aktuell) == "$davor" ]] || # the rest of this guide belongs to the other version
        halt "Jetzt läuft eine andere Version. Mach mit ihr weiter: sudo mossd setup"
    return "$rc"
}
tu_einrichtung() {
    local rc=0
    trap : INT
    # In a shell of its own, so that the lock is free again after it. An update in another window changes the same links.
    # What was seen before the question can be old by now.
    (
        allein
        pruefe_einrichtung
        [[ $ZUSTAND != offen ]] || einrichten
    ) || rc=$?
    trap 'exit 130' INT
    return "$rc"
}
tu_schluessel() { mach set backup-key "$KOMMT/$DATEI"; }
tu_konto() { mach add account; }
tu_name() {
    local neu
    sag "Hat das Konto schon einen Namen, zum Beispiel aus der App, dann lass das Feld leer: Ein neuer würde ihn ersetzen.
Sonst: 3 bis 32 Zeichen, a bis z, Ziffern und _. Nimm nicht euren Familiennamen."
    frag_sichtbar neu "Neuer Name:"
    [[ -n $neu ]] || return 5
    # An Account ID that was pasted too late would fit as a name, and names are public.
    if ! ist_name "$neu" || [[ $neu =~ ^[0-9A-Fa-f]{32}$ ]]; then
        sag "So geht der Name nicht."
        return 1
    fi
    ja "moss heißt dann \"$neu\", mit einer Zahl dahinter. Passt das so?" || return 5
    mach set username "$neu"
}
tu_eltern() {
    if [[ ! -e $DB ]] && ! ja "Fangt ihr mit moss neu an? Bei einem Umzug von einem anderen Gerät: nein."; then
        sag "Dann zuerst eure Sicherung zurückholen: docs/pi.md, \"A new device\", Schritt 3."
        return 5
    fi
    pruefe_name
    sag "Such auf dem Handy in Signal nach moss: ${NAME:-der Benutzername mit der Zahl am Ende}."
    while pruefe_eltern && [[ $ZUSTAND == offen ]]; do
        [[ $ELTERN == 0 ]] || ja "Auch den zweiten Elternteil eintragen, mit dessen Handy?" || return 5
        mach find id || return 1
        if ! ja "Steht darüber genau eine Kennung, 36 Zeichen lang?"; then
            sag "Dann nimm keine davon. Beim nächsten Versuch bitte ein neues Codewort."
            return 1
        fi
        sag "Kopiere sie und füge sie hier ein. Du siehst sie dabei nicht."
        mach add parent || return 1
    done
}
tu_claude() { mach set claude-key; }
tu_freigabe() { mach set claude-release "$KOMMT/$DATEI"; }
tu_google() { mach set google-client "$KOMMT/$DATEI"; }
tu_anmeldung() {
    tunnel
    mach calendar login
}
tu_kalender() {
    local nummer wer
    if [[ $KALENDER == 0 ]]; then
        mach calendar show || return 1
        if ! ja "Sind das genau die Kalender, die ihr mit moss geteilt habt?"; then
            sag "Fehlt einer, teile ihn bei Google mit dem Konto von moss, dann noch einmal. Sind es ganz andere, war es bei der
Anmeldung das falsche Konto: docs/calendar.md, Schritt 3."
            return 1
        fi
        while :; do
            frag_sichtbar nummer "Welche Nummer soll moss lesen? (leer = fertig)"
            [[ -n $nummer ]] || break
            wer=both
            ja "Für euch beide? Bei nein sieht ihn nur einer von euch." || frag_sichtbar wer "Für wen, 1 oder 2?"
            mach calendar allow "$nummer" "$wer" || true # it has said why
        done
        pruefe_kalender
        [[ $KALENDER != 0 ]] || return 5
    fi
    mach calendar read
}
tu_eintragen() {
    local nummer
    if [[ $ZUSTAND == frei ]]; then
        tunnel
        mach calendar login-write || return 1
        pruefe_eintragen
    fi
    if [[ $ZUSTAND == offen ]]; then
        mach calendar show || return 1
        frag_sichtbar nummer "In welchen davon soll moss eintragen? Die Nummer (leer = später)"
        [[ -n $nummer ]] || return 5
        mach calendar write "$nummer"
        return
    fi
    [[ $ZUSTAND == fertig ]] || mach calendar read
}
tu_moss() {
    local ende=$((SECONDS + GEDULD)) # after that the reason is not the start
    if [[ $ZUSTAND == kaputt ]]; then mach stop || return 1; fi
    [[ -n $WARTEN ]] || mach start || return 1
    [[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || return 1 # `start` has said that moss waits for it
    sag "Ich warte auf das Lebenszeichen, höchstens fünf Minuten."
    while ((SECONDS < ende)); do
        pruefe_moss
        [[ $ZUSTAND != fertig ]] || return 0
        sleep 2
    done
    return 1
}
tu_sicherung() { mach backup; }
tu_drive() {
    if [[ $ZUSTAND == frei ]]; then
        sag "Einmal vorher: Schalte im Browser bei Google die Drive API ein (docs/backup.md, Schritt 6)."
        tunnel
        mach drive login || return 1
    fi
    systemctl start moss-upload.service
}
tu_modell() { mach model; }
tu_mac() { mach set fetch-key "$KOMMT/$DATEI"; }

# ---- one step from its question to its result

fehlt_davor() { # the title of the first step in DAVOR that is not done; 1: none is missing
    local name
    for name in $DAVOR; do
        if ! ("pruefe_$name" && [[ $ZUSTAND == fertig ]]); then
            (schritt "$name" && sag "$TITEL")
            return 0
        fi
    done
    return 1
}
gehe() {
    local rc erst versuch
    schritt "$1"
    "pruefe_$1"
    case $ZUSTAND in
        fertig) return 0 ;;
        frei) [[ -n $FREIWILLIG ]] || return 0 ;;
        # Cannot be seen, so nobody is asked. But without a name the first parent does not find moss.
        unsichtbar) [[ $1 == name ]] && ! (pruefe_eltern && [[ $ZUSTAND == fertig ]]) || return 0 ;;
    esac
    sag ""
    sag "== $TITEL"
    if [[ -n $HAND ]]; then
        sag "Das mache ich nicht von selbst: $WAS"
        von_hand "$1"
        return 0
    fi
    if erst=$(fehlt_davor); then
        sag "Kommt später. Zuerst muss fertig sein: $erst."
        return 0
    fi
    sag "$WOZU"
    [[ $ZUSTAND != kaputt ]] || sag "Jetzt: $WAS"
    if [[ -n $DATEI && ! -f $KOMMT/$DATEI ]]; then
        sag "Dafür fehlt eine Datei vom Mac. $WOHER"
        [[ -n $KOMMT ]] || sag "Hierher bringt sie, am Mac im Ordner von moss: sh deploy/mac/pi.sh NAME@moss.local"
        return 0
    fi
    [[ -n $WARTEN ]] || ja "Jetzt machen?" || return 0
    for versuch in 1 2; do
        rc=0
        "tu_$1" || rc=$?
        [[ $rc != 5 ]] || return 0
        "pruefe_$1"
        [[ $ZUSTAND != fertig && ! ($ZUSTAND == unsichtbar && $rc == 0) ]] || return 0
        kurz
        sag "Das hat noch nicht geklappt. So steht es jetzt: $WAS"
        # The takeover of the account: only after `nothing was sent`, and only while there is no trace of a try.
        [[ $1 != konto || ($rc == 4 && $ZUSTAND == offen) ]] || break
        [[ -z $HAND && $versuch == 1 ]] || break
        ja "Noch einmal versuchen?" || break
        "pruefe_$1"
    done
    sag "Ich mache mit dem weiter, was auch so geht."
}

# ---- the guide

liste
if [[ -z $NOCH && -n $FREIWILLIG ]]; then
    sag ""
    ja "Alles Nötige ist fertig. Jetzt noch das Freiwillige ansehen?" || FREIWILLIG=""
fi
if [[ -n $NOCH$FREIWILLIG ]]; then
    for name in "${SCHRITTE[@]}"; do
        gehe "$name"
    done
    liste
    [[ -z $NOCH$FREIWILLIG ]] || sag "
Was offen ist, holst du jederzeit nach: sudo mossd setup"
elif [[ -z $UNKLAR ]]; then
    sag ""
    sag "Mehr ist nicht zu tun."
fi
[[ -z $UNKLAR ]] || sag "
Nicht alles war zu sehen: $UNKLAR. Was du dort tun kannst, steht in der Liste."
sag "
Das kann nur ein Mensch prüfen, einmal, bevor echte Daten hineinkommen:
  Hol eine Sicherung zurück, mit dem Schlüssel aus dem Passwortmanager: sudo mossd restore
  Zieh einmal den Stecker, warte kurz, und dann: sudo mossd unlock"
