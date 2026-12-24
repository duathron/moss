#!/bin/sh
# einsetzen.sh NEW DATABASE COMMAND ...: puts NEW in the place of DATABASE with COMMAND (`moss.backup swap`).
# After a power cut in the middle of an earlier one it finishes that instead, from every state it can have left: the
# block of docs/backup.md, step 4. Runs as `moss` behind the wall, while moss stands still.
set -eu
new=$1
db=$2
shift 2

# shellcheck disable=SC2012  # moss gives these names
old=$(ls -d "$db".alt-*Z 2>/dev/null | tail -n 1)
if test "$db" -ef "$new"; then
    rm "$new"
elif test -e "$old" && test -e "$new" && { test ! -e "$db" || test "$db" -ef "$old"; }; then
    for s in "" -wal -shm -journal; do
        test ! -e "$db$s" || test -e "$old$s" || ln "$db$s" "$old$s"
        test ! "$db$s" -ef "$old$s" || rm "$db$s"
    done
    ln "$new" "$db"
    rm "$new"
fi
if test ! -e "$new" && test -e "$db"; then
    echo "Der Tausch von vorhin ist jetzt fertig."
    exit 0
fi
exec "$@"
