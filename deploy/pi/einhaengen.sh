#!/bin/sh
# Checks the file system in the opened data area, then mounts it. For `moss-dienst oeffnen` and for einrichten.sh.
# `-f` looks at everything, not only at what the kernel has noticed. `-p` repairs what is safe to repair and stops where
# it would have to ask. 0: nothing found, 1: repaired, 4 to 7: damaged; everything else: it could not be checked, and
# docs/pi.md says what that can be. What `fsck` said is in the log: journalctl -t moss-fsck
set -eu

echo "Ich sehe den Datenbereich durch. Das kann eine Minute dauern."
rc=0
gesagt=$(fsck.ext4 -f -p /dev/mapper/moss 2>&1) || rc=$?
[ "$rc" = 0 ] || printf '%s\nCode %s\n' "$gesagt" "$rc" | tail -n 50 | logger -t moss-fsck || true
if [ "$rc" -ge 2 ]; then
    cryptsetup close moss 2>/dev/null || true # another window may be using it
    was="ließ sich nicht prüfen"
    if [ "$rc" -ge 4 ] && [ "$rc" -le 7 ]; then was="ist beschädigt"; fi
    echo "Der Datenbereich $was (Code $rc), deshalb bleibt er zu und moss aus." \
        'Was hilft: docs/pi.md, "The data area stays shut".' >&2
    exit 1
fi
mount -o nodev,nosuid /dev/mapper/moss /var/lib/moss || {
    echo "Der Datenbereich ließ sich nicht einhängen. Nichts wurde gestartet." >&2
    exit 1
}
[ -z "$(ls -A /var/lib/moss/lost+found 2>/dev/null)" ] ||
    echo "Eine Reparatur hat Dateien ohne Namen gefunden (lost+found). Fehlt etwas: nichts löschen, nachfragen."
