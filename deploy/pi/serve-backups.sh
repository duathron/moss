#!/bin/sh
# All that the key of the Mac can start on the Pi (docs/backup.md, step 5): sshd runs this file instead of what was
# asked for, as the user `moss-abholen`. No wish: one `tar` with the encrypted backups. The word `angekommen`: note the
# time. Anything else: refused. What was asked for is compared and never run.
set -eu
PATH=/usr/bin:/bin
LC_ALL=C
export PATH LC_ALL

case ${SSH_ORIGINAL_COMMAND-} in
'') ;;
angekommen)
    touch /var/lib/moss-abholen/angekommen
    exit 0
    ;;
*)
    echo "Das darf dieser Schlüssel nicht." >&2
    exit 1
    ;;
esac

cd /var/lib/moss-ausgang
set --
for name in moss-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.db.gpg; do
    # One made by hand (`mossd backup`) can be read only after the next night: it must not stop the others.
    if [ -f "$name" ] && [ ! -L "$name" ] && [ -r "$name" ]; then set -- "$@" "$name"; fi
done
# The names are in the order of their days. The Mac takes no more than 100, and there can be more: `moss.backup` deletes
# nothing while it cannot read an entry, or while one backup is dated in the future.
while [ $# -gt 30 ]; do shift; done
[ $# != 0 ] || exit 3 # the Mac knows this number: no backup yet
exec tar -c --format=ustar -f - "$@"
