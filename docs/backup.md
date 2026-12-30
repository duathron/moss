# Backup and the way back (operator)

`moss.backup` writes the running database into one encrypted file. The device holds only the public key and can only
lock. Opening a backup takes the private key, which lies in your password manager and nowhere else: without it every
backup is worthless.

Not in a backup: the key of the API, other files of `~/.config/moss`, logs. All commands run in the folder of the
repo. The names used below; the example is the invented family of the README. Type this block in every new window:

```sh
D=~/moss-probe
B=~/moss-backup
K=~/moss-backup-public.asc
mkdir -p -m 700 "$D" "$B"
```

**For steps 1 and 3 open a terminal window of its own**, never one in which an AI agent runs: it would see the private
key. Both need GnuPG. If this prints no version, install it first (`brew install gnupg`, `sudo apt install gnupg`):

```sh
gpg --version
```

## 1. Make the key pair, once

On the Mac with your password manager, not on the Pi. The private key goes to the clipboard and is never shown. From
then on **copy nothing else** before the key lies in the password manager: whoever copies a command has replaced it.

```sh
pbcopy < /dev/null
K=~/moss-backup-public.asc
GNUPGHOME="$(mktemp -d /tmp/moss-key.XXXXXX)" && export GNUPGHOME &&
gpg --batch --passphrase '' --quick-generate-key moss-backup default default never &&
gpg --armor --export moss-backup > "$K" && chmod 600 "$K" &&
gpg --armor --export-secret-keys moss-backup | pbcopy
pbpaste | grep -c 'PRIVATE KEY BLOCK'
```

It must end with `2`. If not, do **Remove the key** below and begin step 1 again.

Paste it into the password manager as a **note with several lines**, about 15 with the lines `BEGIN` and `END`. Not into
the field for a password: that one makes a single line of it, and `gpg` refuses such a key.

**Now look whether it is right in there, before you remove the key here.** Put this line into the terminal first and
press Enter; it waits. Only then copy the note out of the password manager, come back and press Enter once more:

```sh
printf 'Copy the note, then press Enter here. '; read -r x; pbpaste | gpg --show-keys; gpg --show-keys "$K"
```

**Good:** two keys. The first begins with `sec`, the second with `pub`, and the long line of letters and digits below is
the same in both. If it says `no valid OpenPGP data found`, the note is broken or something else was in the clipboard.
The key still lies here: `gpg --armor --export-secret-keys moss-backup | pbcopy` puts it into the clipboard again.

Then do **Remove the key** below. Do steps 2 and 3 once before moss gets real data: only that shows that a backup can
be opened with it.

**Never paste the key at the prompt of the shell**, only after a program has asked for it. If it happened, its lines
stand in the history of the shell. In that window:

```sh
unset HISTFILE
grep -rls 'PGP PRIVATE KEY' ~/.zsh_history ~/.zsh_sessions
```

Open each file it names, for example with `nano ~/.zsh_history`, delete everything from the line with `BEGIN` to the line
with `END`, and save. Close the window, open a new one and type the second line again: it must name no file.

If it happened **on the Pi**, in that window there:

```sh
unset HISTFILE
grep -n 'PRIVATE KEY BLOCK' ~/.bash_history
```

If it shows nothing, the key is not in the file: close the window, and that was all. Else each line begins with its
number. Delete from the line with `BEGIN` to the next one with `END`, here with 210 and 224 as an example; if both stand
in one line, write its number twice. Look again after each time, for the numbers change:

```sh
sed -i '210,224d' ~/.bash_history
grep -n 'PRIVATE KEY BLOCK' ~/.bash_history
```

When nothing is shown any more, close the window.

The public key is now in `~/moss-backup-public.asc`. It is not secret, but nobody else may change it. If moss runs on
the Pi, bring it there as in step 4 of `docs/pi.md`: copy it into your home folder, and the command there puts it in its
place. It does not belong in `~/.gnupg`. If moss runs on this Mac, leave it where it is.

### Remove the key

After step 1 and after every restore. Leave out the first line on the Pi:

```sh
pbcopy < /dev/null
```

```sh
case "$GNUPGHOME" in */moss-key.*) gpgconf --kill all && rm -r "$GNUPGHOME" ;; esac
unset GNUPGHOME
gpg -K moss-backup
ls -A /tmp /dev/shm | grep moss-key
```

The last two must find nothing: `No secret key` (`Kein geheimer Schlüssel`), and no line with `moss-key`. That
`/dev/shm` does not exist on the Mac is fine. If `gpg -K` shows a key, it went into your normal
keyring: `gpg --delete-secret-keys moss-backup`. Every folder that is shown is from an earlier try and holds a private
key. Delete each one, with its name instead of the dots: `rm -r /tmp/moss-key.…`, on the Pi `rm -r /dev/shm/moss-key.…`.
Then close the window.

## 2. Back up

moss may go on running:

```sh
uv run python -m moss.backup make --db "$D/moss.db" --to "$B" --key "$K"
```

It says how many members, entries and reminders are in the backup. After a good one, backups older than 14 days are
deleted, but never the last three. So something you had moss forget is in no new backup, but stays in the older ones
for 14 days, or longer when no new ones are made. Nothing is deleted when moss cannot read all entries, or when a file
in the folder is dated in the future; set the clock right or move that file away.

## 3. Get a backup back

This writes a new file and never over an old one. Type the block with the names from the top first, also in this window.
Then the private key. **On the Mac** start this first; it waits. Then copy the note, come back and press Enter:

```sh
GNUPGHOME="$(mktemp -d /tmp/moss-key.XXXXXX)" && export GNUPGHOME &&
printf 'Copy the note, then press Enter here. ' && read -r x && pbpaste | gpg --import
```

**On the Pi** paste the note only after `Paste now` appears in a line of its own, then press Return and Ctrl-D. You see
nothing of it. `/dev/shm` is memory, not the card. If that line does not come, do not paste.
Do not press Ctrl-C while you paste, or the rest of the key ends up in the history of the shell:

```sh
GNUPGHOME="$(mktemp -d /dev/shm/moss-key.XXXXXX)" && export GNUPGHOME && stty -echo &&
echo 'Paste now' && cat > "$GNUPGHOME/note" && gpg --import "$GNUPGHOME/note"; stty echo
```

Then, on both, the newest backup (for another one write its name instead of the `$(…)`):

```sh
uv run python -m moss.backup restore --from "$(ls "$B"/moss-*.db.gpg | tail -n 1)" --to "$D/restored.db"
```

Now **Remove the key** (step 1), also when it failed. **Compare the day and the numbers it printed with what you
expect.** A backup is not signed: whoever can write to the folder and has the public key could put a false one there.
If the day is missing or wrong, or the numbers do not fit, do not go on.

The new file is not encrypted. If this was only a test, delete it: `rm "$D/restored.db"`. If the command was killed, a
part of the database may lie there as `restored.db.part`, not encrypted, and the next try says that the target exists:
`rm "$D/restored.db.part"`. If there is no database at all, as on a new device, restore right to `"$D/moss.db"`; then
you are done.

## 4. Swap it in

On the Pi with `mossd` neither this nor step 3 by hand: `docs/pi.md`, "Every day". `sudo mossd restore` also takes a key
that the password manager has made one line of, and `sudo mossd swap` also finishes a broken swap.

Stop moss first, and start it only when the command is done:

```sh
uv run python -m moss.backup swap --new "$D/restored.db" --db "$D/moss.db"
```

It refuses while moss runs with this database, and moss does not start while it works. The old
database stays beside the new one as `moss.db.alt-…`, not encrypted. When you no longer need it, delete it with the
files that belong to it: `rm "$D"/moss.db.alt-*`. Everything since the backup is missing, what you had moss forget
since then is back, and a reminder may come a second time.

Going back to a version of moss before schema 15 works only with a backup from before it: an older version does not open
a newer database. Once the restored database runs, delete the old one as above: it also holds what moss itself would have
deleted by now.

### If the swap was interrupted

After a power cut in that moment moss says `database missing` or `database file unusable`, or `restored.db` is still
there beside a new `moss.db.alt-…`. Nothing is lost. Do not start moss, do not rename or delete anything by hand:

- `moss.db.alt-…` is the old database, `restored.db` the new one. Early on, one file can have two names.
- `moss.db-wal` belongs to the **old** database and can hold its newest entries. It must lie beside it under the same
  name: `moss.db.alt-…-wal`. Beside the new database it would do harm.

This finishes the swap from every such state and does nothing when there was none:

```sh
OLD="$(ls -d "$D"/moss.db.alt-*Z | tail -n 1)"
if test "$D/moss.db" -ef "$D/restored.db"; then
  rm "$D/restored.db"
elif test -e "$OLD" && test -e "$D/restored.db" && { test ! -e "$D/moss.db" || test "$D/moss.db" -ef "$OLD"; }; then
  for s in "" -wal -shm -journal; do
    test ! -e "$D/moss.db$s" || test -e "$OLD$s" || ln "$D/moss.db$s" "$OLD$s"
    test ! "$D/moss.db$s" -ef "$OLD$s" || rm "$D/moss.db$s"
  done
  ln "$D/restored.db" "$D/moss.db" && rm "$D/restored.db"
fi
```

If you want the old database back, now or after any swap, swap once more: `--new "$OLD"` instead of the restored file.

## 5. From the Raspberry Pi into iCloud Drive

Every hour, when it is awake and at home, your Mac fetches the encrypted backups from the Pi and puts them into the folder
`moss-sicherung` in iCloud Drive. Nobody can read them there without the private key, not Apple either. It keeps 14 days
and always at least the last three, and deletes nothing in that folder that is not a backup of moss. If the Mac is off,
the Pi goes on collecting and the Mac fetches the rest later.

**Done once** (29 December 2026): the Mac has fetched from a real Pi, and `mossd status` there said `am Mac angekommen`.
**Not tried yet:** getting a backup back from iCloud, and the deleting after 14 days.

You need: moss on the Pi (`docs/pi.md`, up to step 6), iCloud Drive turned on, and the repo on the Mac. `NAME` is your user
on the Pi. No `sudo` on the Mac.

**On the Mac**, in the folder of the repo:

```sh
sh deploy/mac/setup.sh
```

**Good:** `Der stündliche Auftrag ist eingeschaltet.` If you reach the Pi by another address than `moss.local`, write it
behind the command. Then bring the public half of the new key to the Pi. The other half stays on the Mac; it opens nothing
but these encrypted files:

```sh
scp ~/.ssh/moss-abholen.pub NAME@moss.local:
```

**On the Pi:**

```sh
sudo mossd set fetch-key moss-abholen.pub
sudo systemctl start moss-backup
```

**Good:** `Abgelegt.` The second line makes a fresh backup, so that there is something to fetch.

**On the Mac again.** Let the hourly job itself run now, wait two minutes and look at what it says. Do not start the script
by hand instead: macOS asks for its permissions only when the job runs, and what works by hand may still fail every hour.

```sh
launchctl kickstart "gui/$(id -u)/de.moss.fetch"
sleep 120
tail -n 3 ~/Library/Logs/moss-fetch.log
```

**Good:** `Alles da. Neu geholt: …`. macOS may ask whether `sh` may use iCloud Drive, or whether it may find devices in
the **local network**: allow both and start the job once more. If the log says something else, look into the table
below. **Do not rely on it before the log has shown `Alles da` again the next morning**, after a night with a locked
screen. On the Pi `sudo mossd status` then shows `am Mac angekommen`.

**Now the real test, before moss gets real data:** bring a backup back *from iCloud*, not the copy that still lies on this
Mac. In the Finder open the folder `moss-sicherung` in iCloud Drive, right-click the newest file, "Remove Download"
("Download entfernen"). If the Finder does not offer that, the file is not in iCloud yet: wait, or look whether iCloud is
full. When the little cloud stands beside the file, do step 3 in a new window, but type this line right after the
block with the names. The Mac then gets the file from iCloud:

```sh
B="$HOME/Library/Mobile Documents/com~apple~CloudDocs/moss-sicherung"
```

The Mac tells the Pi `angekommen` when a backup of the last 26 hours lies in that folder in its full size. Whether macOS has
sent it on to iCloud, only the Finder shows.

### What the log says

| It says | What to do |
|---|---|
| `Der Pi antwortet nicht` | Nothing, if you are not at home. Else: is the light of the Pi on? If the Pi can be reached with `ssh NAME@moss.local` and this stands there every hour, macOS keeps the job off your network: System Settings, "Privacy & Security", "Local Network", allow `sh` or `ssh`. If neither stands there, stop and ask |
| `Der Pi lässt diesen Mac nicht herein` | The two steps above with `moss-abholen.pub` once more. If you let only some users in on the Pi (`AllowUsers` in the settings of sshd), add `moss-abholen` there |
| `Der Pi weist sich anders aus als bisher` | Expected only when you have set the Pi up anew: `docs/pi.md`, "A new device". It never accepts the new one by itself. Otherwise stop and ask |
| `viel zu langsam` | Nothing the first time. Every hour: is the Pi all right? `sudo mossd status` |
| `älter als 26 Stunden` | On the Pi: `sudo mossd status`. After a power cut first `sudo mossd unlock` |
| `iCloud Drive ist auf diesem Mac nicht da`, `lässt mich nicht an iCloud Drive` | System Settings: iCloud Drive on; under "Privacy & Security", "Files and Folders", allow `sh` |
| `das keine Sicherung von moss ist` | Nothing of it was taken. Do not start anything on the Pi, ask |
| `mit anderer Größe` | That file in iCloud is damaged, or somebody changed it. Move it to another folder; the next hour fetches it anew. Until then no old backup is deleted |
| `einen Tag in der Zukunft` | The clock of the Pi was wrong once. Ask before you delete anything there |
| `Die Platte dieses Mac ist voll` | Make room |
| `liegt zu viel` | Nothing was written over. Look into the folder and move aside what does not belong there |

After an error the next hour tries again by itself. What you had moss forget stays in the older backups for these 14 days,
and what is deleted may lie in iCloud under "Recently Deleted" for some weeks more.

To end it: on the Mac `launchctl bootout "gui/$(id -u)/de.moss.fetch"`, then delete
`~/Library/LaunchAgents/de.moss.fetch.plist`; on the Pi
`sudo rm /etc/ssh/moss-abholen.keys /var/lib/moss-abholen/angekommen`. Without the second file moss forgets that a Mac
ever fetched, and stops saying every week that it does not come.

After a new version of moss in the repo, run `sh deploy/mac/setup.sh` again: the job uses a copy of its own.

## 6. From the Raspberry Pi into Google Drive

The Pi can also bring the encrypted backups into the Google Drive of the moss account by itself, whether your Mac is on
or not. The other copies stay, and the Mac goes on fetching.

**Done once on a real Pi with the real Google** (29 December 2026): the login and the first upload, both at the first
try. **Read, not tried:** getting a backup back from the Drive, and the deleting after 14 days. These two were tested
with a made-up Google only, and what Google does stands here as its documentation says it. If something is different, the
upload stops, nothing is deleted, and moss tells you.

What moss can do there: make files, and see and delete the ones it has made itself. It sees nothing else in that Drive.
Only files leave the Pi that have the name of a backup and are encrypted; Google cannot read them. They lie in the folder
`moss-Sicherungen`, for 14 days and always the last three. One counts as there only when Google names the same size and
the same checksum. What you had moss forget stays in the older ones for these 14 days, as everywhere.

1. **Switch on the Drive API, once.** In the browser at `console.cloud.google.com`, in the project that the calendar
   uses: "APIs & Services", "Library", search for "Google Drive API", "Enable". The app must stand on "In production", as
   for the calendar (`docs/calendar.md`, 2.3), or this login too ends after seven days.
2. **Log in.** As for the calendar the browser runs on the Mac, and a tunnel leads the answer to the Pi. On the Mac:

   ```sh
   ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 NAME@moss.local
   ```

   In that window:

   ```sh
   sudo mossd drive login
   ```

   Open the printed address in the browser on the Mac, choose **the account of moss**, and allow what it asks for. Show
   the address to nobody while it waits. **Good:** `Angemeldet, nur für Dateien, die moss selbst anlegt.`
3. **Look, after some minutes.** `sudo mossd status` says `in Google Drive: vor … Minuten`. And at `drive.google.com`,
   as the moss account, there is the folder `moss-Sicherungen` with the backups in it.

If the folder is not there although `status` is content, you chose the wrong account. Signed in as that one, delete the
folder, remove the access of moss at `myaccount.google.com/connections`, and do step 2 again. If you remove the access
of the **moss** account there, the login for the calendar ends too: then do both again.

The Pi looks at 4, 10, 16 and 22 o'clock and brings up what is new. If nothing has arrived for two days, moss says so
in the briefing, and again every week. `journalctl -u moss-upload -n 20` says why:

| It says | What to do |
|---|---|
| `Google nimmt die Anmeldung nicht an`, `nicht bei Google angemeldet` | `sudo mossd drive login` |
| `Status 403` | Is the Google Drive API switched on (1)? Is the Drive full? |
| `Google ist nicht erreichbar` | Is the internet there? The next run tries again |
| `zeigt noch nicht alles` | Nothing, the next run looks again. Stands there for days: ask |
| `andere Größe oder Prüfsumme`, `Nicht verschlüsselt`, `keinen Ort bei sich` | Stop and ask. Nothing was deleted |

**Get one back from there.** In the browser on the Mac, as the moss account, download the newest file from the folder.
Do not rename it: moss reads the day from its name. Then bring it to the Pi, here with an invented name:

```sh
scp ~/Downloads/moss-20270101T023000Z.db.gpg NAME@moss.local:
```

On the Pi, and then on as in `docs/pi.md`, "Every day":

```sh
sudo mossd restore moss-20270101T023000Z.db.gpg
```

To end it: remove the access as above, then on the Pi delete the two folders `/var/lib/moss/drive` and
`/var/lib/moss-stand/upload`. The files stay in the Drive until you delete them there.
