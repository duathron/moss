# moss on the Raspberry Pi (operator)

**Done once on a real Pi 5** (29 December 2026, invented data): steps 1 to 3, then by single commands the key, Signal, the
login at Google, a test calendar and the start; `Hilfe`, `mossd check` (`Die Wand hält.`), a backup and the way back.
**The guided way of step 4 has not run on a real Pi yet.**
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

**Good:** `Fertig.` and `Weiter: sudo mossd setup`. Without this line step 3 is not done.

| It says | What to do |
|---|---|
| `Device or resource busy`, `No key available`, or it just ends after the password | The passwords were not the same. Run the line again |
| `fehlt der Platz` | It needs 8 GB. Take a larger card |
| `In /var/lib/moss liegt schon etwas` | Stop and ask. Nothing was changed |
| `Die Speichergrenzen sind trotz Neustart aus` | Stop and ask |

Without this password only a backup helps. Nobody can reset it.

## 4. Everything else, with one command (30 minutes)

**Not tried yet on a real Pi.** The commands it starts are the ones of the table below, and those have run there.

Lay ready, on the Mac or in your password manager. What is missing you can add later, the command says so:

- the public key for the backups: step 1 of `docs/backup.md`
- Account ID and Recovery Key of moss at Signal: step 1 of `docs/signal.md`
- your key for Claude, and the release that a measured run has written: the file that the `--assign` run of
  `scripts/eval_llm.py` wrote to its `--out`
- the file of Google: step 2 of `docs/calendar.md`. The app there must stand on "In production", or the login ends after
  seven days.
- your phone, and that of the second parent

Then **on the Mac**, in the folder of the repo:

```sh
sh deploy/mac/pi.sh NAME@moss.local ~/moss-eval/COMMIT/freigabe.json
```

(Without a release leave the last word out.) It brings the files over into the memory of the Pi, opens the tunnel for the
logins at Google and starts `sudo mossd setup` in the same window. That shows a list of what is done and what is not,
and goes through what is not: one sentence what it is for, then `ja` or `nein`. If something fails it says why and goes on
with what works without it. At the end the list comes again. It takes no private key along, and removes its copies.

**Start it again whenever you like**: also weeks later, and also when something is broken. It looks at what is really
there, asks nothing that is done, and never deletes or replaces anything. On the Pi itself `sudo mossd setup` does the
same, only without the files of the Mac; at the logins it says which line opens the tunnel.

Good to know on the way:

- **Signal.** This logs the other device out. moss never tries the takeover a second time by itself, because that can lock
  the account: if it ends unclear, do what stands there. `Fatal error: java.lang.InterruptedException: null` and `INFO
  AccountHelper - …` are harmless.
- **The user name.** The number at its end belongs to it: both of you type all of it into the search of Signal. The
  command can show it only if `signal-cli` knows it, else it says `nicht zu sehen`. If the account already has a name,
  leave the field empty.
- **You.** The code word is one nobody can guess. If two identifiers appear, somebody else knows the word: take neither,
  and use a new one.
- **Google.** Choose **the account of moss** in the browser, and show the address to nobody while it waits.

**Good:** in the last list everything is `fertig`, except what you left out.

| It says | What to do |
|---|---|
| `Der Anschluss 8765 ist auf diesem Mac belegt` | Close the other window with the Pi, then once more |
| `command not found` | The second run of step 3 is missing |
| `Der Ordner … passt nicht zu der Version, die läuft` | Do not start `setup.sh`, it would change the version without a backup. Ask |
| `Das mache ich nicht von selbst` | That would replace something. The command stands behind it; read what it says first |

**One by one.** Each step is also a command of its own (`sudo mossd …`), for later and for replacing something:

| What | Command |
|---|---|
| key for the backups | `set backup-key FILE` |
| Signal account; a wrong value, or a new try from the beginning | `add account`; `reset account` |
| user name | `set username USERNAME` |
| a parent | `find id`, then `add parent`. A wrong one: `move parent 1` |
| Claude | `set claude-key`, `set claude-release FILE` |
| Google | `set google-client FILE`, `calendar login` |
| calendars | `calendar show`, `calendar allow 1 both` (instead of `both` the number of one parent), `calendar read` |
| let moss enter appointments, voluntary (`docs/calendar.md`, 7) | `calendar login-write`, `calendar write N` |

A file for it first goes into the memory of the Pi, never onto the unencrypted card:
`scp FILE NAME@moss.local:/dev/shm/`. The tunnel for a login, in a second window on the Mac:
`ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 NAME@moss.local`.

## 5. Try it (10 minutes)

If `sudo mossd status` does not show `bridge:` and `chat:` as `active`, look at `journalctl -u moss-chat -n 20`; the table
"What moss says" in `docs/signal.md` explains the lines.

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

To write with moss: nothing but their entry in step 4. To wake it after a power cut while you are away: a computer at home,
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
| see how it is; each bad line names its repair | `mossd status` |
| something is broken, missing or was left out | `mossd setup`, or on the Mac `sh deploy/mac/pi.sh NAME@moss.local` if a file of the Mac is needed |
| stop it, start it | `mossd stop` (up to 100 seconds), `mossd start` |
| a parent has a new phone, moss is silent for them | `mossd verify parent`. Ask them in person or call them yourself, **never within Signal**: a stranger may answer there. The 60 digits come **from the phone**, never from a message |
| a parent has a new Signal account | `mossd find id`, then `mossd move parent N` |
| the two parents were entered the wrong way round | `mossd move parent 1 2` |
| remove a parent | `mossd remove parent N` |
| moss shall have another user name | `mossd set username USERNAME` |
| a calendar less | `mossd calendar show`, `mossd calendar forget N` |
| moss says it cannot read the calendar | `mossd calendar read`, then the table in `docs/calendar.md`, 6; a new login is `mossd calendar login` |
| `Eintragen` in `status` says entries wait | the command it names; the reasons are in `docs/calendar.md`, 7 |
| the backups shall go into Google Drive too | `mossd drive login`: `docs/backup.md`, step 6 |
| moss says that backups fail or do not arrive | `mossd status` shows which: the backup, the Drive or the Mac. Then the tables in `docs/backup.md`, steps 5 and 6 |
| the database is broken, or you want an older day back | `mossd restore`, compare the numbers, `mossd swap`. Everything since that backup is missing |
| a new version of moss, the one before it, the updates of the month | `mossd update`, `mossd rollback`, `mossd monthly`: next section |
| read what the parents say about moss, or have reported as misunderstood | `mossd reports`: see below |
| a small language model on the Pi itself, as a help | `mossd model`, to remove it `mossd model remove`: "The small model" below |
| do the services still see only their own secrets | `mossd check` |
| all commands | `mossd` alone |

If the power went or you pressed Ctrl-C during `mossd swap`, both databases are still there. Delete and rename nothing.
Open the area with `sudo mossd unlock` if it is shut, then `sudo mossd swap` once more: it finishes the swap from
wherever it stopped (`Der Tausch von vorhin ist jetzt fertig.`). It does by itself what `docs/backup.md`, step 4, does
by hand; do not type that block on the Pi, its paths are those of the Mac. Does it say that nothing has been fetched
(`Es ist nichts zurückgeholt`)? Then the swap was already done: `sudo mossd start`. If it says that the database is
missing but a part of it still lies there: start nothing, and ask.

**`mossd reports`.** First the feedback of the parents, then what they have reported from their protocol.

Each parent can write `Feedback: Termin wird nicht richtig erkannt` at any time, and moss stores it at once. Without the
colon moss asks whether it is meant, unless that is clear; until then nothing is stored or sent. You see it
with the newest first: a number, the time, the version of moss, the text with the names replaced, and how moss took the
message before it: who has understood it, what came of it, and which fixed answer moss gave. The message itself is there
only if the parent has said `ja` to that. `nichts bekannt` means that there was none in the half hour before, or that
moss must not say more about it. It is never said who has written it. Feedback that sounds like health, the care of a
child, a present or something private is marked `(vertraulich, bitte nicht weitergeben)`, and so is all that comes while the small model is
loading or does not answer; `mossd reports --share` leaves the text of it out
and only counts it, so that output may go to whoever repairs moss. Read it first all the same: the filter does not see
everything. `mossd status` says how much feedback there is and how much of it is new since your last `mossd reports`.
After eight weeks it is deleted. The parents see and delete their own with `Feedback`. It is in no backup.

Each parent can also write `Protokoll an`. moss then notes their messages and the beginning of its
answers for 7 days, with names replaced and without anything it recognises as health, private or a present for one of
you, and without what a parent has missed in moss (`Gefehlt: …`) and the overview (`Einspielen`). With `melden` a parent
sees one entry, says `ja`, and only then it stands in `mossd reports`, for eight weeks and without their name. A message
that moss did not understand and that then became private, a thought for example, stays in the parent's own `Protokoll`
as `nicht verstanden, ohne Text`: without its words it cannot be reported, so it never stands in `mossd reports`. What
was reported before keeps its text there for the eight weeks. `Protokoll aus` deletes all of it. The protocol is in no
backup and never leaves the Pi by itself. Whoever has `sudo` could also read what was not reported: please do not. If
you ever begin with a new database, delete `moss.db.protokoll` and `moss.db.feedback` beside it too: they know the
parents only by their number, and another one could have that number then. After a `mossd rollback` to a version from
before the feedback, that version leaves `moss.db.feedback` alone, so nothing in it is deleted until the next update.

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
ablegen. Steht am Ende `Zu dieser Version gehört noch ein Schritt am System`: `ja`, dann macht es ihn gleich.
Mit `nein` holst du ihn später nach: `sudo mossd setup`.

**`sudo mossd rollback`** bringt die Version vor dem letzten Update wieder. Meist bleibt jeder Eintrag. Hat das Update
die Datenbank umgebaut, geht es nur mit der Kopie von davor: moss nennt dir Tag und Uhrzeit und fragt. **Alles seit
diesem Tag fehlt dann.** Die Datenbank von jetzt bleibt daneben liegen (`sudo mossd status` nennt sie). Die Kopie gibt
es 7 Tage lang.

**`sudo mossd monthly`** fragt zuerst, ob es anfangen soll. Es prüft am Ende, ob die neue Signal-Brücke mit eurem Konto
antwortet. Tut sie es nicht, läuft wieder die alte. Danach fragt es nach einem Neustart: `ja`, und dann wie nach einem
Stromausfall `sudo mossd unlock`.

Ist etwas abgebrochen (Strom weg, Fenster zu, Strg-C), ist nichts verloren. Anmelden, `sudo mossd unlock`, und tun,
was dasteht. Weißt du nicht weiter: `sudo mossd setup` sieht nach, was fehlt, und bietet es an.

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

## The small model

If you like, moss gets a small language model of its own, here on the Pi and without the internet. It is there to look at a text before
that goes to Claude (if it finds something about a person's health, or about who looks after a child, the text stays
here) and to read a sentence when Claude is not there. It does not find everything, and it does not say which of the two
it has found: then moss only says that it does not send the text and has noted nothing, and asks whether Claude may read
it all the same.
With a yes, or with `frag Claude` if something else waits for the yes, this one message goes to Claude and is part of the talk of
that day, until midnight, `zurück` or `Vergiss`. What the fixed rules of moss find (health, something private, a present,
who looks after a child) never goes, whatever a parent says. moss works without it as before, and no update asks you about it.

```sh
sudo mossd model
```

It says how much it loads and asks first: 2.5 GB, and about 3.4 GB on the card in the end. That can take an hour on a slow
line; moss goes on meanwhile. If the line breaks or you close the window, type it again: it goes on where it stopped. At
the end the chat starts anew, and the first start of the model takes some minutes. **Good:** `Fertig. Das Sprachmodell
läuft.` From then on `sudo mossd status` says in the line `Sprachmodell` whether it works. The same command repairs
it: it loads anew only what is damaged, and prepares the model once more.

Claude reads an entry only after the small model has seen it and has nothing against it. After a start of moss that takes
some minutes, and `mossd status` says so: `moss sieht noch durch, was offen ist`. Who writes about an entry that it has
not seen yet is asked to write again in a few minutes. When all is seen, one line stands in the log, with two numbers.
So that not every start takes so long, `moss.db.gesehen` beside the database holds a checksum (SHA-256) of each text that
the same model has nothing against, and no text. What is deleted in moss leaves that file too. You can delete it at any
time; then the next start takes longer.

| What | From where | Where it lies |
|---|---|---|
| the model Gemma 4 E2B by Google, `gemma-4-E2B-it.litertlm` | huggingface.co, `litert-community/gemma-4-E2B-it-litert-lm`, version `c6a1202a` | `/opt/moss/modell` |
| the program that runs it, `litert-lm-api` 0.21.0 | files.pythonhosted.org | `/opt/moss/modell` |
| what that makes of the model at its first start, 0.8 GB | made here | `/var/cache/moss-modell` |

Both files are taken only with the checksums in `deploy/pi/commands/model.sh`. The service has no network, sees nothing
of the family but the text it is asked about, and writes none of it down. It needs about 2 GB of memory. When memory gets
tight, the system ends the model first and starts it again after two minutes, or later if that happens again and again.

To remove all of it: `sudo mossd model remove`. After a `mossd rollback` to a version that does not know the model yet,
nothing of it runs, but the files still lie there: `sudo rm -r /opt/moss/modell /var/cache/moss-modell`.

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

   At its end the script sends you to `sudo mossd setup`. **Not this time: go on here, and do not start moss yet.**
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
2. On the new one steps 1 to 3. Your first login in step 1 asks
   whether you trust the new device; after your `yes` the hourly job trusts it too. **Do not start moss before step 3
   here is done:** an empty moss makes empty backups, and three of them can push the good ones out of iCloud. If a
   command says `Der Datenbereich ist noch zu` because the Pi was restarted: `sudo mossd unlock`, and `sudo mossd stop`
   right after it.
3. Bring the newest backup to it and put it in place, before step 4. On the Mac:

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
4. Steps 4 and 5. The parents are already in the backup; at the user name leave the field empty, moss keeps the one it
   has. The Signal account always comes with the Recovery Key, never as a copy of a folder. Your phone will say that the safety number of moss has
   changed; this one time that is expected.
5. When all works, wipe the old one: write a new system on its card.

## Where things are

| Place | What |
|---|---|
| `/var/lib/moss-tresor.img` | the encrypted area; open it is `/var/lib/moss` |
| `/var/lib/moss-ausgang` | the encrypted backups |
| `/var/lib/moss-stand` | when a backup and an upload have worked last, nothing else |
| `/opt/moss/aktuell` | the program; older versions lie beside it, `/opt/moss/vor-…` names the one before |
| `/opt/moss/modell`, `/var/cache/moss-modell` | the small model, if you have loaded it; nothing of the family |
| `/var/lib/moss/daten/moss.db.protokoll` | the voluntary protocol of the parents, if one of them has switched it on |
| `/var/lib/moss/daten/moss.db.feedback` | what the parents have written as `Feedback: …`, if there was any |
| `/var/lib/moss/daten/moss.db.vor-…` | the database from before an update, for 7 days |
| `/etc/moss/monat` | its date is the last `mossd monthly` that came to its end |
| `/etc/moss/sicherung.asc` | the public key, not secret |
| `journalctl -u 'moss-*'` | the log, without any text of the family |

Not known yet on a real Pi: `mossd model` and its service (the model itself was measured by hand), how much memory `signal-cli` needs in the long run, `mossd rollback` and `mossd monthly`,
a backup brought back from iCloud or from Google Drive, and the deleting there after 14 days.
