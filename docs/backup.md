# Backup and the way back (operator)

`moss.backup` writes the running database into one encrypted file. The device holds only the public key and can only
lock. Opening a backup takes the private key, which lies in your password manager and nowhere else: without it every
backup is worthless. Both the Mac and the Pi need GnuPG (`brew install gnupg`, `sudo apt install gnupg`).

Not in a backup: the key of the API, other files of `~/.config/moss`, logs. All commands run in the folder of the
repo. The three names used below; the example is the invented family of the README:

```sh
D=~/moss-probe
B=~/moss-backup
K=~/moss-backup-public.asc
mkdir -p -m 700 "$B"
```

## 1. Make the key pair, once

On the computer with your password manager, not on the Pi. The last command shows the private key, about 15 lines:

```sh
export GNUPGHOME="$(mktemp -d /tmp/moss-key.XXXXXX)"
gpg --batch --passphrase '' --quick-generate-key moss-backup default default never
gpg --armor --export moss-backup > "$K"
chmod 600 "$K"
gpg --armor --export-secret-keys moss-backup
```

Save all of it, with the lines `BEGIN` and `END`, as a note in the password manager. Then remove it from the computer:

```sh
gpgconf --kill all
rm -r "$GNUPGHOME"
unset GNUPGHOME
```

Copy the file `$K` to the device that runs moss. It is not secret, but nobody else may change it. Then do steps 2 and 3
once before moss gets real data: only that shows that the note in the password manager is right.

## 2. Back up

moss may go on running:

```sh
uv run python -m moss.backup make --db "$D/moss.db" --to "$B" --key "$K"
```

After each good backup, backups older than 14 days are deleted, but never the last three. So something you had moss
forget is in no new backup, but stays in the older ones for 14 days, or longer when no new ones are made.

## 3. Get a backup back

This writes a new file and never over an old one. After `gpg --import` paste the note, then press Return and Ctrl-D.
On the Pi write `/dev/shm` instead of `/tmp`: that is memory, not the card.

```sh
export GNUPGHOME="$(mktemp -d /tmp/moss-key.XXXXXX)"
gpg --import
```

```sh
uv run python -m moss.backup restore --from "$(ls "$B"/moss-*.db.gpg | tail -n 1)" --to "$D/restored.db"
gpgconf --kill all
rm -r "$GNUPGHOME"
unset GNUPGHOME
```

It takes the newest backup and says how many members, entries and reminders are in it. The new file is not encrypted.
If this was only a test, delete it: `rm "$D/restored.db"`. If there is no database at all, as on a new device, restore
right to `"$D/moss.db"`; then you are done.

## 4. Swap it in

Stop moss first, and start it only when the command is done:

```sh
uv run python -m moss.backup swap --new "$D/restored.db" --db "$D/moss.db"
```

It refuses while moss has the database open, but it cannot yet keep moss from starting at that very moment. The old
database stays beside the new one as `moss.db.alt-…`, not encrypted; delete it when you no longer need it. Everything
since the backup is missing, what you had moss forget since then is back, and a reminder may come a second time.
