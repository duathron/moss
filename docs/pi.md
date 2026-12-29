# moss on the Raspberry Pi (operator)

**Read, not tried.** Nobody has done these steps on a Pi yet. The scripts run in CI on another Linux, with a stand-in for
Signal. What only the device can show is at the end.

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

The next script runs as root. Read it first, and `moss-dienst` beside it (`q` ends):

```sh
less /opt/moss/repo/deploy/pi/einrichten.sh
```

**The script has to run twice, with a restart in between.** Only the second run makes the data area and the command
`moss-dienst`.

**First run:**

```sh
sudo sh /opt/moss/repo/deploy/pi/einrichten.sh
```

**Good:** `Der erste Teil ist fertig. Jetzt neu starten`. If it asks for a new password instead, no restart is needed:
go on with the password below.

```sh
sudo reboot
```

Wait a minute and log in again. Make a long new password for the data area in the password manager and save it there
*before* you go on.

**Second run, the same line again:**

```sh
sudo sh /opt/moss/repo/deploy/pi/einrichten.sh
```

It asks for this password three times.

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
sudo moss-dienst sicherung-schluessel moss-backup-public.asc
```

**Good:** `Abgelegt.` (The backup itself works only after step 5.) If it says `moss-dienst: command not found`, the second
run of step 3 is missing.

## 5. Accounts (15 minutes)

**Signal.** Account ID and Recovery Key are in your password manager (`docs/signal.md`, step 1 says what they look like).
This logs the other device out:

```sh
sudo moss-dienst konto-uebernehmen
```

**Good:** `Das Konto ist da.` If it says anything else, do what it says and do not simply repeat it.

**You.** Think of a code word nobody can guess. The command waits for you to send it to moss from your phone. While it
runs moss does not listen: what anybody else writes to it then is lost.

```sh
sudo moss-dienst kennung
```

It prints your identifier, 36 characters. Copy it and paste it into the next one (it stays invisible):

```sh
sudo moss-dienst eltern dazu
```

**Good:** `member 1`. For the second parent do both once more, with their phone: `member 2`. A wrong one:
`sudo moss-dienst eltern umziehen 1` asks for the right identifier.

**Claude.** First your key, then the release that a measured run has written on the Mac. On the Pi:

```sh
sudo moss-dienst claude-schluessel
```

On the Mac:

```sh
scp ~/.config/moss/claude-release.json ~/.config/moss/google-client.json NAME@moss.local:/dev/shm/
```

(`/dev/shm` is memory: the secret in the file of Google never gets onto the unencrypted card.
Keep the window on the Pi open meanwhile: the system may clear that place when you log out.)

On the Pi:

```sh
sudo moss-dienst claude-freigabe /dev/shm/claude-release.json
sudo moss-dienst google-datei /dev/shm/google-client.json
rm /dev/shm/claude-release.json /dev/shm/google-client.json
```

**Google.** The app must stand on "In production", or the login ends after seven days (`docs/calendar.md`, 2.3). The
browser runs on the Mac, so open a **second window on the Mac** for a tunnel and leave it open:

```sh
ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 NAME@moss.local
```

In that window:

```sh
sudo moss-dienst kalender anmelden
```

Open the printed address in the browser on the Mac, choose **the account of moss**, allow reading. **Good:**
`Angemeldet, nur zum Lesen.` Show the address to nobody while it waits.

```sh
sudo moss-dienst kalender zeigen
sudo moss-dienst kalender erlauben 1 both
sudo moss-dienst kalender lesen
```

If `zeigen` lists your own calendars, it was the wrong account: `docs/calendar.md`, step 3. Instead of `both` the number of
one parent makes a calendar private to them.

## 6. Start and try it (10 minutes)

```sh
sudo moss-dienst start
```

Wait three minutes, then:

```sh
sudo moss-dienst stand
```

**Good:** `bruecke:` and `chat:` are `active`, and `letztes Zeichen` is a few minutes old at most. If not, look at
`journalctl -u moss-chat -n 20`; the table "What moss says" in `docs/signal.md` explains the lines.

1. Write `Hilfe` to moss from your phone. The answer comes.
2. The wall between the services, and that a service over its memory limit is ended. It must end with `Die Wand hält.`; if
   not, `sudo moss-dienst stopp` and ask:

   ```sh
   sudo bash /opt/moss/aktuell/deploy/pi/pruefen.sh
   ```

3. A backup, and the way back. Only this shows that the key in your password manager is right:

   ```sh
   sudo moss-dienst sichern
   sudo moss-dienst zurueckholen
   ```

   The second one asks for the **private** key: copy the whole note and paste it. The numbers of both must be the same.
   Paste only after it has asked. Ctrl-C ends it, also in the middle of the key: what still comes is thrown away.
   This was a test, so remove what it brought back, with the line it prints.
4. Pull the plug once, on purpose, and do the next section. Better now than on the first evening it happens.
5. Does moss wait for the clock? Do "After a power cut" once more with the cable to the internet pulled out of the
   **router** (the Mac must still reach the Pi). `oeffnen` says `Die Uhr ist noch nicht aus dem Netz gestellt`, `stand`
   shows `bruecke: inactive`. Plug the cable in again: within some minutes `stand` shows `active`, without you.

## After a power cut

The Pi starts, moss does not. At home, on the Mac:

```sh
ssh NAME@moss.local
sudo moss-dienst oeffnen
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

| You want | Command (always with `sudo moss-dienst`) |
|---|---|
| see how it is | `stand` |
| stop it, start it | `stopp` (up to 100 seconds), `start` |
| a parent has a new phone, moss is silent for them | `sicherheitsnummer`. Ask them in person or call them yourself, **never within Signal**: a stranger may answer there. The 60 digits come **from the phone**, never from a message |
| a parent has a new Signal account | `kennung`, then `eltern umziehen N` |
| the two parents were entered the wrong way round | `eltern umziehen 1 2` |
| remove a parent | `eltern aus N` |
| a calendar less | `kalender zeigen`, `kalender vergessen N` |
| moss says it cannot read the calendar | `kalender lesen`, then the table in `docs/calendar.md`, 6; a new login is `kalender anmelden` |
| the database is broken, or you want an older day back | `zurueckholen`, compare the numbers, `tauschen`. Everything since that backup is missing |
| a new version of moss, the one before it, the updates of the month | `update`, `zurueck`, `monat`: next section |
| read what a parent has reported as misunderstood | `meldungen`: see below |
| all commands | nothing behind it |

If the power went or you pressed Ctrl-C during `tauschen`, both databases are still there. Delete and rename nothing. Open
the area with `oeffnen` if it is shut, then `sudo moss-dienst tauschen` once more: it finishes the swap from wherever it
stopped (`Der Tausch von vorhin ist jetzt fertig.`). It does by itself what `docs/backup.md`, step 4, does by hand; do not
type that block on the Pi, its paths are those of the Mac. Says `tauschen` that nothing has been fetched
(`Es ist nichts zurückgeholt`), the swap was already done: `sudo moss-dienst start`. If it says that the database is missing
but a part of it still lies there: start nothing, and ask.

**`meldungen`.** Each parent can write `Protokoll an`. moss then notes their messages and the beginning of its answers for
7 days, with names replaced and without anything it recognises as health, private or a present for one of you, and
without what a parent has missed in moss (`Gefehlt: …`) and the overview (`Einspielen`). With `melden` a parent sees one
entry, says `ja`, and only then it stands in `meldungen`, for eight weeks and without their name. A message that moss did
not understand and that then became private, a thought for example, stays in the parent's own `Protokoll` as
`nicht verstanden, ohne Text`: without its words it cannot be reported, so it never stands in `meldungen`. What was
reported before keeps its text there for the eight weeks. `Protokoll aus` deletes all of it. The protocol is in no backup and never leaves the Pi by itself. Whoever has `sudo` could also read what was
not reported: please do not. If you ever begin with a new database, delete `moss.db.protokoll` beside it too: it knows
the parents only by their number, and another one could have that number then.

**`stand` is good** when bridge and chat are `active`, no line says `FEHLER`, `NICHT`, `AUS` or `FÄLLIG`, and the watch has
`nichts zu tun`.

`stand` also names what still lies there and can go: databases laid aside (`moss.db.alt-…`), and after `konto-neu` the old
Signal folder with the Recovery Key in it. moss deletes neither. When all is well: `sudo rm -r` and the path it names.

The backups lie on the Pi, in `/var/lib/moss-ausgang`, encrypted, for 14 days. **As long as nothing fetches them, a broken
card takes them along.** So let your Mac fetch them into iCloud Drive every hour: `docs/backup.md`, step 5, ten minutes,
once. A backup you make by hand with `sichern` travels only after the next night. If one has to leave the Pi now:

```sh
sudo systemctl start moss-sicherung
```

and then on the Mac:

```sh
sh "$HOME/Library/Application Support/moss/holen.sh"
```

Security updates of the system come by themselves, but **some of them work only after a restart, and nobody restarts the Pi
for you**. When `stand` says `Neustart: FÄLLIG`: `sudo reboot`, then `oeffnen`. `signal-cli` and Python come from Homebrew
and get updates **only when you type `monat`**. Once a month; an old `signal-cli` stops working one day.

## Neues einspielen: `update`, `zurueck`, `monat`

moss erneuert sich nie von selbst. Diesen Abschnitt gibt es auf Deutsch, damit ihn auch der andere Elternteil abends
allein schafft. Zuerst am Mac: `ssh NAME@moss.local`. Dann:

| Du willst | Befehl | Dauer |
|---|---|---|
| eine neue Version von moss | `sudo moss-dienst update` | 5 bis 10 Minuten |
| wieder die Version von davor | `sudo moss-dienst zurueck` | 5 Minuten |
| einmal im Monat: Signal-Brücke, Python, System | `sudo moss-dienst monat` | 10 bis 30 Minuten |

Lass das Fenster offen, bis `Fertig` dasteht. moss schweigt solange. Was ihr in der Zeit schreibt, wartet bei Signal.

**`update`** zeigt dir, was neu ist, und fragt dann. Bei `nein` bleibt alles, wie es ist. Bei `ja` sichert moss zuerst,
stellt um und wartet auf ein Lebenszeichen der neuen Version. Steht vor der Frage `ACHTUNG: Danach hilft Claude beim
Verstehen erst wieder mit einer neuen Freigabe`: Ohne sie läuft moss weiter, versteht aber weniger. Du kannst `nein` sagen
und das Update später machen, oder die Datei danach mit `claude-freigabe` ablegen. Steht da `Zu dieser Version gehört noch
ein Schritt`: Warte auf `Fertig`, dann tippe die genannte Zeile ab.

**`zurueck`** bringt die Version vor dem letzten Update wieder. Meist bleibt jeder Eintrag. Hat das Update die Datenbank
umgebaut, geht es nur mit der Kopie von davor: moss nennt dir Tag und Uhrzeit und fragt. **Alles seit diesem Tag fehlt
dann.** Die Datenbank von jetzt bleibt daneben liegen (`stand` nennt sie). Die Kopie gibt es 7 Tage lang.

**`monat`** fragt zuerst, ob es anfangen soll. Es prüft am Ende, ob die neue Signal-Brücke mit eurem Konto antwortet. Tut
sie es nicht, läuft wieder die alte.
Danach fragt es nach einem Neustart: `ja`, und dann wie nach einem Stromausfall `oeffnen`.

Ist etwas abgebrochen (Strom weg, Fenster zu, Strg-C), ist nichts verloren. Anmelden, `sudo moss-dienst oeffnen`, und tun,
was dasteht:

| Es steht da | Was tun |
|---|---|
| `Das letzte Update ist nicht fertig geworden` | `sudo moss-dienst zurueck`. Danach läuft die alte Version, und du kannst `update` noch einmal versuchen |
| `Der Monatslauf ist nicht fertig geworden` | `sudo moss-dienst monat` |
| `Ein Tausch der Datenbank ist abgebrochen` | `sudo moss-dienst tauschen` |
| `Die alte Version ist wieder eingesetzt, hat sich aber noch nicht gemeldet` | Ist das Internet weg? Dann warten. Sonst nach 10 Minuten `stand`; steht dort `arbeitet NICHT`, nachfragen |
| `Die Signal-Brücke antwortet nicht mit eurem Konto` | Ist das Internet weg? Warten, bis es wieder da ist, und `monat` noch einmal. Erst wenn das nicht hilft: `konto-neu` |
| `Das neue Python startet nicht` | `monat` noch einmal. Bleibt es so: nachfragen |
| `Die Sicherung ist geschrieben, aber mit ihr stimmt etwas nicht` | Ein Eintrag lässt sich nicht lesen. Ist das Update dafür gedacht, ihn zu reparieren: `ja`. Sonst `nein` und nachfragen |
| `Ist die Karte voll?` | `stand` nennt unter `liegt noch da`, was weg darf. Dann noch einmal |
| `Die neue Version hat sich nicht gemeldet` | Ist das Internet weg? Dann warten, bis es wieder da ist, und `stand`. Sonst `zurueck` |
| `Die Version auf GitHub baut nicht auf der auf, die hier läuft` | Nichts tun und nachfragen. moss läuft weiter |
| `In einem anderen Fenster läuft gerade` | Dort warten, bis `Fertig` dasteht. Gibt es das Fenster nicht mehr: 15 Minuten warten, oder `sudo reboot` und dann `oeffnen` |
| nur `moss startet.` | Nichts. Alles ist gut |

Before there is any data (the steps above are not done yet) a new version comes without these commands:
`sudo git -C /opt/moss/repo pull`, then `sudo sh /opt/moss/repo/deploy/pi/einrichten.sh`.

## The data area stays shut

`oeffnen` checks the file system first and repairs what is safe to repair. Otherwise it stops and names a code. Never use
`fsck -y`: it can throw data away.

1. Close every other window, `sudo reboot`, then `sudo moss-dienst oeffnen` in one window. No such sentence: all is well.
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
   sudo sh /opt/moss/repo/deploy/pi/einrichten.sh
   ```

   At its end the script sends you to step 4 of the set-up. **Not this time: go on here, and do not start moss yet.**
   If it says `fehlt der Platz`: make no room, take a new card and follow "A new device".
4. `sudo moss-dienst zurueckholen` takes the newest backup on this Pi. Only if there is none or it fails, take the one from
   the Mac ("A new device", step 3). Then `sudo moss-dienst tauschen`. What came after that backup is missing.
5. Step 4 of "A new device": the accounts, then start.
6. Is an entry missing? It may still be readable in the old area: ask **before** you delete that. When nothing has been
   missing for some days: `sudo rm /var/lib/moss-tresor.img.kaputt`.

A card that breaks once often does it again. Think of an SSD.

## A new device, or a dead one

1. If the old one still runs, stop moss **first**, so that nothing is written after the last backup, then make one:

   ```sh
   sudo moss-dienst stopp
   sudo systemctl start moss-sicherung
   ```

   On the Mac fetch it, and go on only after `Alles da`:

   ```sh
   sh "$HOME/Library/Application Support/moss/holen.sh"
   ```

   Then turn the old one off (`sudo poweroff`) and leave it off: two devices with the name `moss` get in each other's way.
   On the Mac: `ssh-keygen -R moss.local`. Else ssh refuses the new one: `REMOTE HOST IDENTIFICATION HAS CHANGED`.
   The hourly job of the Mac now reports an error until step 3 here is done, first `Der Pi weist sich anders aus als
   bisher`. That is right: it never accepts a new device by itself. The backups in iCloud stay as they are.
2. On the new one steps 1 to 4 (step 4 only the copying, the key stays the same). Your first login in step 1 asks whether
   you trust the new device; after your `yes` the hourly job trusts it too.
   **Do not start moss before step 3 here is done:** an empty moss makes empty backups, and three of them can push the good
   ones out of iCloud. If a command says `Der Datenbereich ist noch zu` because the Pi was restarted: `oeffnen`, and
   `stopp` right after it.
3. Bring the newest backup to it and put it in place, before anything of step 5. On the Mac:

   ```sh
   cd "$HOME/Library/Mobile Documents/com~apple~CloudDocs/moss-sicherung"
   scp "$(ls moss-*.db.gpg | tail -n 1)" ~/.ssh/moss-abholen.pub NAME@moss.local:
   ```

   On the Pi, with the name of that file. The last line lets the Mac fetch from the new device:

   ```sh
   sudo moss-dienst zurueckholen moss-20270101T023000Z.db.gpg
   sudo moss-dienst tauschen
   sudo moss-dienst abholen-schluessel moss-abholen.pub
   ```

   Do not rename the file: moss reads the day from its name.
4. Step 5 without `kennung` and `eltern dazu`, then step 6. The Signal account always comes with the Recovery Key, never as
   a copy of a folder. Your phone will say that the safety number of moss has changed; this one time that is expected.
5. When all works, wipe the old one: write a new system on its card.

## Where things are

| Place | What |
|---|---|
| `/var/lib/moss-tresor.img` | the encrypted area; open it is `/var/lib/moss` |
| `/var/lib/moss-ausgang` | the encrypted backups |
| `/opt/moss/aktuell` | the program; older versions lie beside it, `/opt/moss/vor-…` names the one before |
| `/var/lib/moss/daten/moss.db.protokoll` | the voluntary protocol of the parents, if one of them has switched it on |
| `/var/lib/moss/daten/moss.db.vor-…` | the database from before an update, for 7 days |
| `/etc/moss/monat` | its date is the last `monat` that came to its end |
| `/etc/moss/sicherung.asc` | the public key, not secret |
| `journalctl -u 'moss-*'` | the log, without any text of the family |

Not known until somebody has done this on a Pi: whether `signal-cli` runs with the large memory pages behind the whole
wall, how much memory it needs, whether the limits for memory work after the restart in step 3, and everything with the
real Signal and Google.
