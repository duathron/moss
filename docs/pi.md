# moss on the Raspberry Pi (operator)

**Done once on a real Pi 5** (29 December 2026, invented data): steps 1 to 4, in step 5 Signal, the login at Google and a
test calendar, and in step 6 the start, `Hilfe`, `mossd check` (`Die Wand hält.`), a backup and the way back from it.
After that one `mossd update`, the Mac that fetches the backups, and the login and first upload to Google Drive. Then a
power cut: the plug was out for a few minutes, and once the data area was unlocked, everything was `active` again. For
everything else there is no report from a Pi yet: the scripts run in CI on another Linux, with a stand-in for Signal.
What is still open is at the end.

What you get: moss runs by itself, starts again after a crash and backs itself up every night. Everything of the family
lies in one encrypted file. The price: **after every power cut moss is silent until you type a password** ("After a power
cut" below).

You need a Raspberry Pi 5 with 4 GB, a card or better an SSD, a cable to the router, your Mac, your password manager, and
about an hour. `NAME` is always your user on the Pi. Use invented data only until all conditions for real family data are
met.

Three rules for the whole hour:

- Type secrets only yourself, in a window without an AI agent. You never see them while you type; that is on purpose.
- Do the steps in order. If a step does not print what stands under **Good**, stop there.
- Every script may be started again. None of them overwrites or deletes data.

## 1. The system (10 minutes, on the Mac)

In the Raspberry Pi Imager choose "Raspberry Pi 5" and "Raspberry Pi OS Lite (64-bit)". In the settings:

- name of the device: `moss`; time zone: `Europe/Berlin`
- your own user with a password of its own (this is not the password of moss's data)
- SSH: only with a key, and paste your public one (`cat ~/.ssh/id_ed25519.pub`; if there is none, first `ssh-keygen`)

Write it, put it in, connect the cable, turn the Pi on, wait three minutes. Then on the Mac:

```sh
ssh NAME@moss.local
```

**Good:** a line that ends with `$`. From here on everything runs in this window unless it says "on the Mac".
If the name is not found: look up the address of the Pi in your router and use it instead of `moss.local`. With an SSD
that does not start: `sudo raspi-config`, "Advanced Options", "Boot Order".

If a program on the Pi says `terminal is not fully functional` or `Error opening terminal`, the Pi does not know the
window of your Mac. Type `export TERM=xterm-256color` and start it again; this holds until you log out.

## 2. Homebrew (15 minutes, mostly waiting)

```sh
sudo apt-get update
sudo apt-get install -y build-essential procps curl file git
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

```sh
echo 'eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"' >> ~/.bashrc
eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"
brew install signal-cli python@3.14
brew pin signal-cli
signal-cli --version
```

**Good:** `signal-cli 0.14.11` or newer. If it prints an error instead, the reason may be the larger memory pages of the
Pi 5. Add the line `kernel=kernel8.img` at the end of `/boot/firmware/config.txt` (`sudo nano /boot/firmware/config.txt`),
`sudo reboot`, log in and try the last line again. If it still fails, stop and keep the message.

## 3. moss and its encrypted area (10 minutes)

```sh
sudo mkdir -p /opt/moss
sudo git clone https://github.com/duathron/moss.git /opt/moss/repo
```

The next script runs as root. Read it first, and `mossd` with it (`:n` goes to the second file, `q` ends):

```sh
less /opt/moss/repo/deploy/pi/setup.sh /opt/moss/repo/deploy/pi/mossd
```

**The script has to run twice, with a restart in between.** Only the second run makes the data area and the command
`mossd`.

**First run:**

```sh
sudo sh /opt/moss/repo/deploy/pi/setup.sh
```

**Good:** `Der erste Teil ist fertig. Jetzt neu starten`. If it asks for a new password instead, make one in the
password manager, save it, and type it three times. Then skip the restart and the second run: it must end with the
`Fertig` line below.

```sh
sudo reboot
```

Wait a minute and log in again. Make a long new password for the data area in the password manager and save it there
*before* you go on.

**Second run, the same line again:**

```sh
sudo sh /opt/moss/repo/deploy/pi/setup.sh
```

It asks for this password three times. If the data area is already there, it asks only for its password, or for nothing
when it is open.

**Good:** `Fertig. Weiter in docs/pi.md mit Schritt 4.` Without this line step 3 is not done.

| It says | What to do |
|---|---|
| `Device or resource busy`, `No key available`, or it just ends after the password | The passwords were not the same. Run the line again |
| `fehlt der Platz` | It needs 8 GB. Take a larger card |
| `In /var/lib/moss liegt schon etwas` | Stop and ask. Nothing was changed |
| `Die Speichergrenzen sind trotz Neustart aus` | Stop and ask |

Without this password only a backup helps. Nobody can reset it.

## 4. The key for the backups (5 minutes)

On the Mac do step 1 of `docs/backup.md`: it puts the private key into your password manager and leaves the public one in
`~/moss-backup-public.asc`. Then, on the Mac:

```sh
scp ~/moss-backup-public.asc NAME@moss.local:
```

On the Pi:

```sh
sudo mossd set backup-key moss-backup-public.asc
```

**Good:** `Abgelegt.` (The backup itself works only after step 5.) If it says `mossd: command not found`, the second
run of step 3 is missing.

## 5. Accounts (15 minutes)

**Signal.** Account ID and Recovery Key are in your password manager (`docs/signal.md`, step 1 says what they look like).
This logs the other device out:

```sh
sudo mossd add account
```

**Good:** `Das Konto ist da.` Above it can stand `Fatal error: java.lang.InterruptedException: null`: harmless, the
account works all the same. If it says anything else, do what it says and do not simply repeat it.

From here on nearly every command prints `INFO AccountHelper - The Signal protocol expects that incoming messages are
regularly received.` That is harmless too: moss fetches them as soon as it runs.

**The user name.** Without one nobody can write to moss first. If the account has none, for example because the app did
not let you set it, choose one without your family name (3 to 32 characters: letters without umlauts, digits, `_`, no
digit first):

```sh
sudo mossd set username USERNAME
```

**Good:** `Your new username: …`, the name with a dot and a number at its end. **The number belongs to the name.** Both
of you type all of it into the search of Signal to find moss. Keep it to yourselves.

**You.** Think of a code word nobody can guess. The command waits for you to send it to moss from your phone. While it
runs moss does not listen: what anybody else writes to it then is lost.

```sh
sudo mossd find id
```

It prints your identifier, 36 characters. If it prints two, somebody else knows the word: take neither, and do it
again with a new word. Copy it and paste it into the next one (it stays invisible):

```sh
sudo mossd add parent
```

**Good:** `member 1`. For the second parent do both once more, with their phone: `member 2`. A wrong one:
`sudo mossd move parent 1` asks for the right identifier.

**Claude.** First your key, then the release that a measured run has written on the Mac. On the Pi:

```sh
sudo mossd set claude-key
```

On the Mac. The release is the file that the `--assign` run of `scripts/eval_llm.py` wrote to its `--out`, here
`freigabe.json` in a folder named after the measured `COMMIT`:

```sh
scp ~/moss-eval/COMMIT/freigabe.json NAME@moss.local:/dev/shm/claude-release.json
scp ~/.config/moss/google-client.json NAME@moss.local:/dev/shm/
```

(`/dev/shm` is memory: the secret in the file of Google never gets onto the unencrypted card.
Keep the window on the Pi open meanwhile: the system may clear that place when you log out.)

On the Pi:

```sh
sudo mossd set claude-release /dev/shm/claude-release.json
sudo mossd set google-client /dev/shm/google-client.json
rm /dev/shm/claude-release.json /dev/shm/google-client.json
```

**Google.** The app must stand on "In production", or the login ends after seven days (`docs/calendar.md`, 2.3). The
browser runs on the Mac, so open a **second window on the Mac** for a tunnel and leave it open:

```sh
ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 NAME@moss.local
```

In that window:

```sh
sudo mossd calendar login
```

Open the printed address in the browser on the Mac, choose **the account of moss**, allow reading. **Good:**
`Angemeldet, nur zum Lesen.` Show the address to nobody while it waits.

```sh
sudo mossd calendar show
sudo mossd calendar allow 1 both
sudo mossd calendar read
```

If `calendar show` lists your own calendars, it was the wrong account: `docs/calendar.md`, step 3. Instead of `both` the
number of one parent makes a calendar private to them.

## 6. Start and try it (10 minutes)

```sh
sudo mossd start
```

Wait three minutes, then:

```sh
sudo mossd status
```

**Good:** `bridge:` and `chat:` are `active`, and `letztes Zeichen` is a few minutes old at most. If not, look at
`journalctl -u moss-chat -n 20`; the table "What moss says" in `docs/signal.md` explains the lines.

1. Write `Hilfe` to moss from your phone. The answer comes.
2. The wall between the services, and that a service over its memory limit is ended. It must end with `Die Wand hält.`;
   if not, `sudo mossd stop` and ask:

   ```sh
   sudo mossd check
   ```

3. A backup, and the way back. Only this shows that the key in your password manager is right:

   ```sh
   sudo mossd backup
   sudo mossd restore
   ```

   The second one asks for the **private** key. **Copy the note only after it has asked**, then paste it here and press
   Enter: whoever copies a command after the key has lost the key from the clipboard. The numbers of both must be the
   same. If it says `Das war nicht der private Schlüssel`, do it again in this order. Ctrl-C ends it, also in the middle of the key: what still comes is thrown away.
   This was a test, so remove what it brought back, with the line it prints.
4. Pull the plug once, on purpose, and do the next section. Better now than on the first evening it happens.
5. Does moss wait for the clock? Do "After a power cut" once more with the cable to the internet pulled out of the
   **router** (the Mac must still reach the Pi). `sudo mossd unlock` says
   `Die Uhr ist noch nicht aus dem Netz gestellt`, `sudo mossd status` shows `bridge: inactive`. Plug the cable in
   again: within some minutes it shows `active`, without you.

## After a power cut

The Pi starts, moss does not. At home, on the Mac:

```sh
ssh NAME@moss.local
sudo mossd unlock
```

It asks first for the password of your user, if at all, then for the password of the data area. **Good:** `moss startet.`
What moss had to say comes within a few minutes; messages of the family wait at Signal.

| It says | What to do |
|---|---|
| `Das Passwort stimmt nicht` | Copy it from the password manager. You can try as often as you like |
| `Die Uhr ist noch nicht aus dem Netz gestellt` | Nothing. moss starts as soon as the internet is there |
| `ließ sich nicht öffnen`, `ließ sich nicht einhängen` | `sudo reboot` and once more. If it stays, "A new device" below |
| `ist beschädigt (Code …)`, `ließ sich nicht prüfen (Code …)` | "The data area stays shut" below |
| the Mac does not find `moss.local` | Is the light of the Pi on? Else the address from the router |

This does not work from outside your home, and not from a phone.

## What a second parent needs

To write with moss: nothing but the entry in step 5. To wake it after a power cut while you are away: a computer at home,
a login of their own on the Pi, and the password of the data area in **their** password manager. The login, with their
public key instead of `ssh-ed25519 ...`:

```sh
sudo adduser anna
sudo usermod -aG sudo anna
sudo install -d -m 700 -o anna -g anna /home/anna/.ssh
echo 'ssh-ed25519 ...' | sudo tee /home/anna/.ssh/authorized_keys
```

Let them do "After a power cut" once with you beside them. Whoever has both can read everything on the Pi, also what is
private to one parent.

## Every day

| You want | Command (always with `sudo` before it) |
|---|---|
| see how it is | `mossd status` |
| stop it, start it | `mossd stop` (up to 100 seconds), `mossd start` |
| a parent has a new phone, moss is silent for them | `mossd verify parent`. Ask them in person or call them yourself, **never within Signal**: a stranger may answer there. The 60 digits come **from the phone**, never from a message |
| a parent has a new Signal account | `mossd find id`, then `mossd move parent N` |
| the two parents were entered the wrong way round | `mossd move parent 1 2` |
| remove a parent | `mossd remove parent N` |
| moss shall have another user name | `mossd set username USERNAME` |
| a calendar less | `mossd calendar show`, `mossd calendar forget N` |
| moss says it cannot read the calendar | `mossd calendar read`, then the table in `docs/calendar.md`, 6; a new login is `mossd calendar login` |
| the backups shall go into Google Drive too | `mossd drive login`: `docs/backup.md`, step 6 |
| moss says that backups fail or do not arrive | `mossd status` shows which: the backup, the Drive or the Mac. Then the tables in `docs/backup.md`, steps 5 and 6 |
| the database is broken, or you want an older day back | `mossd restore`, compare the numbers, `mossd swap`. Everything since that backup is missing |
| a new version of moss, the one before it, the updates of the month | `mossd update`, `mossd rollback`, `mossd monthly`: next section |
| read what a parent has reported as misunderstood | `mossd reports`: see below |
| do the services still see only their own secrets | `mossd check` |
| all commands | `mossd` alone |

If the power went or you pressed Ctrl-C during `mossd swap`, both databases are still there. Delete and rename nothing.
Open the area with `sudo mossd unlock` if it is shut, then `sudo mossd swap` once more: it finishes the swap from
wherever it stopped (`Der Tausch von vorhin ist jetzt fertig.`). It does by itself what `docs/backup.md`, step 4, does
by hand; do not type that block on the Pi, its paths are those of the Mac. Does it say that nothing has been fetched
(`Es ist nichts zurückgeholt`)? Then the swap was already done: `sudo mossd start`. If it says that the database is
missing but a part of it still lies there: start nothing, and ask.

**`mossd reports`.** Each parent can write `Protokoll an`. moss then notes their messages and the beginning of its
answers for 7 days, with names replaced and without anything it recognises as health, private or a present for one of
you, and without what a parent has missed in moss (`Gefehlt: …`) and the overview (`Einspielen`). With `melden` a parent
sees one entry, says `ja`, and only then it stands in `mossd reports`, for eight weeks and without their name. A message
that moss did not understand and that then became private, a thought for example, stays in the parent's own `Protokoll`
as `nicht verstanden, ohne Text`: without its words it cannot be reported, so it never stands in `mossd reports`. What
was reported before keeps its text there for the eight weeks. `Protokoll aus` deletes all of it. The protocol is in no
backup and never leaves the Pi by itself. Whoever has `sudo` could also read what was not reported: please do not. If
you ever begin with a new database, delete `moss.db.protokoll` beside it too: it knows the parents only by their number,
and another one could have that number then.

**`mossd status` is good** when bridge and chat are `active`, no line says `FEHLER`, `NICHT`, `AUS` or `FÄLLIG`, and the
watch has `nichts zu tun`.

`mossd status` also names what still lies there and can go: databases laid aside (`moss.db.alt-…`), and after
`mossd reset account` the old Signal folder with the Recovery Key in it. moss deletes neither. When all is well:
`sudo rm -r` and the path it names.

The backups lie on the Pi, in `/var/lib/moss-ausgang`, encrypted, for 14 days. **As long as nothing fetches them, a
broken card takes them along.** So let your Mac fetch them into iCloud Drive every hour: `docs/backup.md`, step 5, ten
minutes, once. The Pi can also bring them into the Google Drive of the moss account by itself, without the Mac: step 6
there. When for two days no backup has worked or none has arrived in the Drive, or when the Mac has fetched none for
seven days, moss says so to both parents in the briefing, and again every week until it works. After each start it waits
8 hours with that. No Mac any more: the end of step 5 there. A backup you make by hand with `mossd backup` travels only
after the next night. If one has to leave the Pi now:

```sh
sudo systemctl start moss-backup
```

and then on the Mac:

```sh
sh "$HOME/Library/Application Support/moss/fetch.sh"
```

Security updates of the system come by themselves, but **some of them work only after a restart, and nobody restarts the
Pi for you**. When `mossd status` says `Neustart: FÄLLIG`: `sudo reboot`, then `sudo mossd unlock`. `signal-cli` and
Python come from Homebrew and get updates **only when you type `sudo mossd monthly`**. Once a month; an old `signal-cli`
stops working one day.

## Neues einspielen: `mossd update`, `mossd rollback`, `mossd monthly`

moss erneuert sich nie von selbst. Diesen Abschnitt gibt es auf Deutsch, damit ihn auch der andere Elternteil abends
allein schafft. Zuerst am Mac: `ssh NAME@moss.local`. Dann:

| Du willst | Befehl | Dauer |
|---|---|---|
| eine neue Version von moss | `sudo mossd update` | 5 bis 10 Minuten |
| wieder die Version von davor | `sudo mossd rollback` | 5 Minuten |
| einmal im Monat: Signal-Brücke, Python, System | `sudo mossd monthly` | 10 bis 30 Minuten |

Lass das Fenster offen, bis `Fertig` dasteht. moss schweigt solange. Was ihr in der Zeit schreibt, wartet bei Signal.

**`sudo mossd update`** zeigt dir, was neu ist, und fragt dann. Bei `nein` bleibt alles, wie es ist. Bei `ja` sichert
moss zuerst, stellt um und wartet auf ein Lebenszeichen der neuen Version. Steht vor der Frage `ACHTUNG: Danach hilft
Claude beim Verstehen erst wieder mit einer neuen Freigabe`: Ohne sie läuft moss weiter, versteht aber weniger. Du
kannst `nein` sagen und das Update später machen, oder die Datei danach mit `sudo mossd set claude-release FILE`
ablegen. Steht da `Zu dieser Version gehört noch ein Schritt`: Warte auf `Fertig`, dann tippe die genannte Zeile ab.

**`sudo mossd rollback`** bringt die Version vor dem letzten Update wieder. Meist bleibt jeder Eintrag. Hat das Update
die Datenbank umgebaut, geht es nur mit der Kopie von davor: moss nennt dir Tag und Uhrzeit und fragt. **Alles seit
diesem Tag fehlt dann.** Die Datenbank von jetzt bleibt daneben liegen (`sudo mossd status` nennt sie). Die Kopie gibt
es 7 Tage lang.

**`sudo mossd monthly`** fragt zuerst, ob es anfangen soll. Es prüft am Ende, ob die neue Signal-Brücke mit eurem Konto
antwortet. Tut sie es nicht, läuft wieder die alte. Danach fragt es nach einem Neustart: `ja`, und dann wie nach einem
Stromausfall `sudo mossd unlock`.

Ist etwas abgebrochen (Strom weg, Fenster zu, Strg-C), ist nichts verloren. Anmelden, `sudo mossd unlock`, und tun,
was dasteht:

| Es steht da | Was tun |
|---|---|
| `Das letzte Update ist nicht fertig geworden` | `sudo mossd rollback`. Danach läuft die alte Version, und du kannst `sudo mossd update` noch einmal versuchen |
| `Der Monatslauf ist nicht fertig geworden` | `sudo mossd monthly` |
| `Ein Tausch der Datenbank ist abgebrochen` | `sudo mossd swap` |
| `Die alte Version ist wieder eingesetzt, hat sich aber noch nicht gemeldet` | Ist das Internet weg? Dann warten. Sonst nach 10 Minuten `sudo mossd status`; steht dort `arbeitet NICHT`, nachfragen |
| `Die Signal-Brücke antwortet nicht mit eurem Konto` | Ist das Internet weg? Warten, bis es wieder da ist, und `sudo mossd monthly` noch einmal. Erst wenn das nicht hilft: `sudo mossd reset account` |
| `Das neue Python startet nicht` | `sudo mossd monthly` noch einmal. Bleibt es so: nachfragen |
| `Die Sicherung ist geschrieben, aber mit ihr stimmt etwas nicht` | Ein Eintrag lässt sich nicht lesen. Ist das Update dafür gedacht, ihn zu reparieren: `ja`. Sonst `nein` und nachfragen |
| `Ist die Karte voll?` | `sudo mossd status` nennt unter `liegt noch da`, was weg darf. Dann noch einmal |
| `Die neue Version hat sich nicht gemeldet` | Ist das Internet weg? Dann warten, bis es wieder da ist, und `sudo mossd status`. Sonst `sudo mossd rollback` |
| `Die Version auf GitHub baut nicht auf der auf, die hier läuft` | Nichts tun und nachfragen. moss läuft weiter |
| `In einem anderen Fenster läuft gerade` | Dort warten, bis `Fertig` dasteht. Gibt es das Fenster nicht mehr: 15 Minuten warten, oder `sudo reboot` und dann `sudo mossd unlock` |
| nur `moss startet.` | Nichts. Alles ist gut |

Before there is any data (the steps above are not done yet) a new version comes without these commands:
`sudo git -C /opt/moss/repo pull`, then `sudo sh /opt/moss/repo/deploy/pi/setup.sh`.

## The data area stays shut

`mossd unlock` checks the file system first and repairs what is safe to repair. Otherwise it stops and names a code.
Never use `fsck -y`: it can throw data away.

1. Close every other window, `sudo reboot`, then `sudo mossd unlock` in one window. No such sentence: all is well.
2. The same sentence again? Look at the code:

   | Code | What to do |
   |---|---|
   | 4 to 7 | The area is damaged. Go on with 3 |
   | 8 to 15 | Now most likely the beginning of the area is damaged. Go on with 3 |
   | any other | It is the check that does not run, not the area. **Stop and ask**, lay nothing aside |

   For whoever helps: `sudo journalctl -t moss-fsck`.
3. Lay the area aside and make a new one, with a new password. Keep the old password too.

   ```sh
   sudo mv -n /var/lib/moss-tresor.img /var/lib/moss-tresor.img.kaputt
   sudo sh /opt/moss/repo/deploy/pi/setup.sh
   ```

   At its end the script sends you to step 4 of the set-up. **Not this time: go on here, and do not start moss yet.**
   If it says `fehlt der Platz`: make no room, take a new card and follow "A new device".
4. `sudo mossd restore` takes the newest backup on this Pi. Only if there is none or it fails, take the one from the Mac
   ("A new device", step 3). Then `sudo mossd swap`. What came after that backup is missing.
5. Step 4 of "A new device": the accounts, then start.
6. Is an entry missing? It may still be readable in the old area: ask **before** you delete that. When nothing has been
   missing for some days: `sudo rm /var/lib/moss-tresor.img.kaputt`.

A card that breaks once often does it again. Think of an SSD.

## A new device, or a dead one

1. If the old one still runs, stop moss **first**, so that nothing is written after the last backup, then make one:

   ```sh
   sudo mossd stop
   sudo systemctl start moss-backup
   ```

   On the Mac fetch it, and go on only after `Alles da`:

   ```sh
   sh "$HOME/Library/Application Support/moss/fetch.sh"
   ```

   Then turn the old one off (`sudo poweroff`) and leave it off: two devices with the name `moss` get in each other's way.
   On the Mac: `ssh-keygen -R moss.local`. Else ssh refuses the new one: `REMOTE HOST IDENTIFICATION HAS CHANGED`.
   The hourly job of the Mac now reports an error until step 3 here is done, first `Der Pi weist sich anders aus als
   bisher`. That is right: it never accepts a new device by itself. The backups in iCloud stay as they are.
2. On the new one steps 1 to 4 (step 4 only the copying, the key stays the same). Your first login in step 1 asks
   whether you trust the new device; after your `yes` the hourly job trusts it too. **Do not start moss before step 3
   here is done:** an empty moss makes empty backups, and three of them can push the good ones out of iCloud. If a
   command says `Der Datenbereich ist noch zu` because the Pi was restarted: `sudo mossd unlock`, and `sudo mossd stop`
   right after it.
3. Bring the newest backup to it and put it in place, before anything of step 5. On the Mac:

   ```sh
   cd "$HOME/Library/Mobile Documents/com~apple~CloudDocs/moss-sicherung"
   scp "$(ls moss-*.db.gpg | tail -n 1)" ~/.ssh/moss-abholen.pub NAME@moss.local:
   ```

   On the Pi, with the name of that file. The last line lets the Mac fetch from the new device:

   ```sh
   sudo mossd restore moss-20270101T023000Z.db.gpg
   sudo mossd swap
   sudo mossd set fetch-key moss-abholen.pub
   ```

   Do not rename the file: moss reads the day from its name.
4. Step 5 without `mossd set username`, `mossd find id` and `mossd add parent`, then step 6. If the backups went into
   Google Drive, log in there anew too: `sudo mossd drive login`. The Signal account always
   comes with the Recovery Key, never as a copy of a folder. Your phone will say that the safety number of moss has
   changed; this one time that is expected.
5. When all works, wipe the old one: write a new system on its card.

## Where things are

| Place | What |
|---|---|
| `/var/lib/moss-tresor.img` | the encrypted area; open it is `/var/lib/moss` |
| `/var/lib/moss-ausgang` | the encrypted backups |
| `/var/lib/moss-stand` | when a backup and an upload have worked last, nothing else |
| `/opt/moss/aktuell` | the program; older versions lie beside it, `/opt/moss/vor-…` names the one before |
| `/var/lib/moss/daten/moss.db.protokoll` | the voluntary protocol of the parents, if one of them has switched it on |
| `/var/lib/moss/daten/moss.db.vor-…` | the database from before an update, for 7 days |
| `/etc/moss/monat` | its date is the last `mossd monthly` that came to its end |
| `/etc/moss/sicherung.asc` | the public key, not secret |
| `journalctl -u 'moss-*'` | the log, without any text of the family |

Not known yet on a real Pi: how much memory `signal-cli` needs in the long run, `mossd rollback` and `mossd monthly`,
a backup brought back from iCloud or from Google Drive, and the deleting there after 14 days.
