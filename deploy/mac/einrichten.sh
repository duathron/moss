#!/bin/sh
# Lets this Mac fetch the backups of moss from the Pi every hour (docs/backup.md, step 5). In your own account, without
# sudo:  sh deploy/mac/einrichten.sh [ADRESSE]      (without an address: the one from last time, else moss.local)
#
# It may run again at any time: a key that is there stays.
set -eu
umask 077
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH

HIER=$(dirname "$0")
EIGEN="$HOME/Library/Application Support/moss" # a copy lies here, so another version in the repo changes nothing by itself
AUFTRAG=$HOME/Library/LaunchAgents/de.moss.holen.plist
KEY=$HOME/.ssh/moss-abholen

halt() {
    printf 'Angehalten: %s\n' "$*" >&2
    exit 1
}

wer=$(id -u)
[ "$wer" != 0 ] || halt "Bitte ohne sudo starten, in deinem eigenen Konto."
pi=${1:-$(cat "$EIGEN/pi" 2>/dev/null || echo moss.local)}
case $pi in
'' | -* | *[!A-Za-z0-9.:-]*) halt "Das ist keine Adresse: $pi" ;;
esac
[ -d "$HOME/Library/Mobile Documents/com~apple~CloudDocs" ] ||
    halt "iCloud Drive ist auf diesem Mac nicht eingeschaltet (Systemeinstellungen, dein Name, iCloud)."
ssh-keygen -F "$pi" -f "$HOME/.ssh/known_hosts" >/dev/null 2>&1 ||
    halt "Dieser Mac kennt den Pi noch nicht. Melde dich zuerst einmal an: ssh NAME@$pi"

[ -e "$KEY" ] || ssh-keygen -q -t ed25519 -N '' -C moss-abholen -f "$KEY"

mkdir -p "$EIGEN" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
printf '%s\n' "$pi" >"$EIGEN/pi"
cp "$HIER/holen.sh" "$EIGEN/holen.sh.neu"
mv -f "$EIGEN/holen.sh.neu" "$EIGEN/holen.sh" # a run that is under way keeps reading the old one
if ! cmp -s "$HIER/de.moss.holen.plist" "$AUFTRAG" || ! launchctl print "gui/$wer/de.moss.holen" >/dev/null 2>&1; then
    launchctl bootout "gui/$wer/de.moss.holen" 2>/dev/null || true
    cp "$HIER/de.moss.holen.plist" "$AUFTRAG"
    launchctl bootstrap "gui/$wer" "$AUFTRAG" ||
        halt "Der stündliche Auftrag ließ sich nicht einschalten. Bitte nach einem Neustart noch einmal."
fi

printf '%s\n' "Der stündliche Auftrag ist eingeschaltet. Der Pi muss diesen Mac noch kennen. Hier:" \
    "    scp ~/.ssh/moss-abholen.pub NAME@$pi:" \
    "Dann auf dem Pi:" \
    "    sudo moss-dienst abholen-schluessel moss-abholen.pub"
