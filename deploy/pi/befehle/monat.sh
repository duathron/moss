# shellcheck shell=bash
# sudo moss-dienst monat: a new Signal bridge, Python and system, once a month (docs/pi.md).
#
# $VORHER names the bridge from before until the new one has answered. If it is there at the
# beginning, the last run was cut off, and the bridge that is there now has not proven itself.
BREW=/home/linuxbrew/.linuxbrew

nur_offen
! unfertig || exit 1
# shellcheck source=deploy/pi/wechsel.sh
. "$HIER/wechsel.sh"
allein

wer=$(stat -c %U "$BREW")
[[ $(id -u "$wer") != 0 ]] || halt "Homebrew gehört root, so darf ich es nicht starten. Nichts geändert."
brew() { # As its owner, who can change every file of it: without the keyboard of root, without a way to sudo.
    systemd-run --quiet --collect --wait --pipe --service-type=exec --unit="homebrew-$$-$RANDOM" \
        -p "User=$wer" -p "WorkingDirectory=$BREW" -p NoNewPrivileges=yes -p Environment=HOMEBREW_NO_INSTALL_CLEANUP=1 \
        -p Environment=HOMEBREW_NO_AUTO_UPDATE=1 -p Environment=NONINTERACTIVE=1 -- "$BREW/bin/brew" "$@" </dev/null
}
apt() { # Files of the system that somebody has changed by hand stay as they are, and nobody is asked.
    DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 apt-get -q -y -o DPkg::Lock::Timeout=300 -o Dpkg::Use-Pty=0 \
        -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@" </dev/null
}
mit_konto() { # Does the bridge answer, and has it the account? It gets three minutes.
    local ende=$((SECONDS + GEDULD * 3 / 5))
    while ((SECONDS < ende)); do
        ! als wache -- "$PYTHON" -P -s "$HIER/hat_konto.py" mit </dev/null || return 0
        sleep 2
    done
    return 1
}

sag "Ich erneuere das System, die Signal-Brücke und Python. Das dauert 10 bis 30 Minuten, und moss schweigt die meiste Zeit.
Lass das Fenster offen."
ja "Jetzt anfangen?" || halt "Nichts geändert, moss läuft weiter."
{ apt update && brew update; } ||
    halt "Das Nachsehen hat nicht geklappt. Nichts geändert, moss läuft weiter. Ist das Internet da? Dann noch einmal."
gesichert || halt "Die Sicherung hat nicht geklappt, darum kein Monatslauf. moss läuft weiter."
stillstand
if [[ ! -L $VORHER ]]; then
    { verweise "$VORHER" "$(readlink "$SIGNAL_CLI")" && sync; } || halt "Ist die Karte voll? Nichts geändert, moss startet wieder."
fi
alt=$(readlink "$VORHER")

fehler=""
dpkg --force-confdef --force-confold --configure -a </dev/null || fehler=ja # what a power cut has left
apt full-upgrade || fehler=ja
brew unpin signal-cli || true
brew upgrade signal-cli python@3.14 || fehler=ja # the old versions stay for now
brew pin signal-cli || true
neu=$(readlink -f "$BREW/bin/signal-cli") || true
if [[ $neu != "$BREW"/Cellar/signal-cli/*/bin/signal-cli ]]; then
    neu=$alt
    fehler=ja
fi

verweise "$SIGNAL_CLI" "$neu"
sync
systemctl start --no-block moss.target
als wache -- "$PYTHON" -c '' </dev/null ||
    halt "Das neue Python startet nicht, darum läuft moss nicht. An Signal liegt es nicht. Verloren ist nichts.
Bleibt es nach einem zweiten Versuch so: bitte nachfragen."
sag "Ich prüfe, ob die Signal-Brücke mit eurem Konto antwortet. Das dauert bis zu drei Minuten."
if ! mit_konto; then
    if [[ $neu != "$alt" ]]; then
        verweise "$SIGNAL_CLI" "$alt"
        sync
        systemctl restart moss-bruecke.service
        if mit_konto; then
            rm -f "$VORHER"
            halt "Die neue Signal-Brücke antwortet nicht, darum läuft wieder die alte. Probier es in ein paar Tagen noch einmal."
        fi
        # So it is not the new one alone. It may have rebuilt the data of the account already, and then the old one can
        # never read them again. $VORHER stays: the next run judges the new one once more.
        verweise "$SIGNAL_CLI" "$neu"
        sync
        systemctl restart moss-bruecke.service
    else
        rm -f "$VORHER"
    fi
    halt "Die Signal-Brücke antwortet nicht mit eurem Konto. Ist das Internet weg, holt moss sich das Konto von selbst,
höchstens 15 Minuten nachdem es wieder da ist. Danach noch einmal: sudo moss-dienst monat
Ist das Internet da und es bleibt so: sudo moss-dienst konto-neu"
fi
starte_und_warte || halt "Die Signal-Brücke läuft, aber moss hat sich nicht gemeldet. Nachsehen: sudo moss-dienst stand"
rm -f "$VORHER"
[[ -z $fehler ]] || halt "moss läuft, aber nicht alles ließ sich erneuern. Was, steht weiter oben. Später noch einmal:
sudo moss-dienst monat"
brew cleanup signal-cli python@3.14 || sag "Die alten Fassungen ließen sich nicht löschen. Das macht nichts."
touch /etc/moss/monat
sag "Fertig. moss läuft mit allem, was es Neues gab."
if ja "Den Pi jetzt neu starten? Empfohlen. Danach anmelden und: sudo moss-dienst oeffnen"; then systemctl reboot; fi
