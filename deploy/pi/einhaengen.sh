#!/bin/sh
# Checks the file system in the opened data area, then mounts it. For `moss-dienst oeffnen` and for einrichten.sh.
# `-f` looks at everything, not only at what the kernel has noticed. `-p` repairs what is safe to repair and stops where
# it would have to ask. 0: nothing found, 1: repaired; with everything else the area is closed again.
set -eu

echo "Ich sehe den Datenbereich durch. Das kann eine Minute dauern."
rc=0
fsck.ext4 -f -p /dev/mapper/moss >/dev/null 2>&1 || rc=$?
if [ "$rc" -ge 2 ]; then
    cryptsetup close moss || true
    echo "Der Datenbereich ist beschädigt oder lässt sich nicht prüfen, deshalb bleibt er zu und moss aus." \
        'Was hilft: docs/pi.md, "The data area is damaged".' >&2
    exit 1
fi
mount -o nodev,nosuid /dev/mapper/moss /var/lib/moss || {
    echo "Der Datenbereich ließ sich nicht einhängen. Nichts wurde gestartet." >&2
    exit 1
}
