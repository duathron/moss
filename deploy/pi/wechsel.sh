# shellcheck shell=bash
# What `update`, `zurueck` and `monat` (befehle/) have in common. Read by them inside moss-dienst, uses its functions.
#
# Everything about the version before NEW carries the name of NEW: the link /opt/moss/vor-NEW, the copy of the database
# daten/moss.db.vor-NEW and the old release beside the present one. So they can be made while the old version still
# counts. Before the first change of the program $UNFERTIG is written: OLD, NEW and whether the copy goes back in. As
# long as it lies there `moss-dienst` does not start moss, and every command ends with the sentence how to go on.

REPO=/opt/moss/repo
# shellcheck disable=SC2034  # for the commands
FREIGABE=$DATEN/chat/.config/moss/claude-release.json
GEDULD=300 # seconds for the sign of life; moss gives it after two to three minutes

allein() { # a second one at the same time would copy a database that the first one has already rebuilt
    exec 9>/run/moss-dienst.lock
    flock -n 9 || halt "In einem anderen Fenster läuft gerade ein Update oder Monatslauf. Nichts geändert."
    umask 022 # from here on: `moss` must be able to read the program, but not to take the lock
    # What a power cut in the middle of git leaves would stop every later git.
    find "$REPO/.git" -name '*.lock' -type f -delete || true
}
laufend() { # the commit that runs
    local ziel
    ziel=$(readlink /opt/moss/aktuell) || true
    [[ ${ziel##*/} =~ ^[0-9a-f]{40}$ ]] || halt "Ich erkenne nicht, welche Version hier läuft. Nichts geändert."
    sag "${ziel##*/}"
}
tag_von() { git -C "$REPO" show -s --format=%cd --date=format:%d.%m.%Y "$1"; }

gesichert() { # a backup, or a yes to one that moss cannot read as a whole: else one bad entry would forbid its own repair
    local davor
    davor=$(neueste)
    ! sichern || return 0
    [[ $(neueste) != "$davor" ]] || return 1
    ja "Die Sicherung ist geschrieben, aber mit ihr stimmt etwas nicht, siehe die Zeile darüber. Trotzdem weitermachen?"
}
stillstand() { # `pausiere` notes that moss ran, `anhalten` also ends what runs without the target
    sag "moss hält an. Das kann bis zu 100 Sekunden dauern."
    pausiere moss.target
    anhalten
}
verweise() { # verweise LINK TARGET: at every moment there is the old link or the new one
    ln -sfn "$2" "$1.neu" && mv -T "$1.neu" "$1"
}
merke() { # merke OLD NEW ja|nein
    printf '%s %s %s\n' "$@" >"$UNFERTIG.neu" && sync && mv -f "$UNFERTIG.neu" "$UNFERTIG" && sync
}
programm() { # programm TO FROM: the link, the files of the services and the clone. Can be repeated at any time.
    local nach=/opt/moss/$1/deploy/pi/units von=/opt/moss/$2/deploy/pi/units
    verweise /opt/moss/aktuell "/opt/moss/$1" &&
        (cd "$von" && find . -type f) | while read -r name; do # what only the other version has would go on working
            [[ -e $nach/$name ]] || rm -f "/etc/systemd/system/$name" || exit 1
        done &&
        cp -R "$nach/." /etc/systemd/system/ && systemctl daemon-reload || return 1
    git -C "$REPO" checkout -qf --detach "$1" || # moss does not run from there
        sag "Der Ordner $REPO ließ sich nicht umstellen. moss läuft trotzdem. Vor dem nächsten einrichten.sh bitte nachfragen." >&2
    sync
}
starte_und_warte() { # true once moss has given a new sign of life. Only that counts, not that the service runs.
    local ende=$((SECONDS + GEDULD))
    : >/run/moss-start
    systemctl start --no-block moss.target || return 1
    sag "moss startet. Ich warte auf ein Lebenszeichen, das dauert zwei bis fünf Minuten."
    while ((SECONDS < ende)); do
        [[ ! $DATEN/leben/moss -nt /run/moss-start ]] || return 0
        sleep 1
    done
    return 1
}
