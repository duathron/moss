# Signal: the echo and the chat (operator)

**On the Pi set up with `docs/pi.md`** you need only step 1 here for the set-up; the rest is done there with `mossd`.
That way has worked once with the real Signal (29 December 2026, `signal-cli` on a Pi 5, an account without a number):
taking over the account, the user name, finding the identifier, both parents, and an answer to `Hilfe`.

**The blocks below are read, not tried** in this form. The `signal-cli` commands come from its source and man page,
release 0.14.11. "Move to the other device" is read only, too. Tried with stand-ins, without Signal: the blocks with
input in steps 3, 4 and 5, the start of moss in step 6, and in step 7 the numbers 1, 3, 4, 5, 6, 7 and a lost and
restored connection (9); in step 8 the blocks, and the six trials as tests with a clock of their own. Tried on a Mac
with an empty folder: the Time Machine commands in step 3.

What you get: first the echo (steps 1 to 7), you write to moss from your phone and your own text comes back, no
reminders, no Claude. Then the real chat (step 8). Do the echo first: it shows that the identifier is yours, before
anything private is sent to it.

Two programs run side by side: `signal-cli` (here "the bridge") talks to Signal, moss talks to the bridge through a file
that only you can open. The commands are for the Mac (zsh) and the Raspberry Pi (bash) alike, unless a step says so.
Paste each block as a whole.

**Two values open the account.** Whoever has both has the account; without them it is lost.

| Here | Other names | Looks like |
|---|---|---|
| Account ID | "Account Key" in the Signal app, "ACI" in `signal-cli` | 32 characters, digits and `a` to `f`, with or without hyphens |
| Recovery Key | - | 64 characters. Signal shows the letter O as `#` and the zero as `=` |

You keep them in your password manager only: never in a chat, a note, this repository or with an agent. One copy you
cannot avoid: **`signal-cli` stores the Recovery Key in plain text** in its data folder, `~/.local/share/signal-cli`.
Only your user can open that folder, but every backup and every copy of it gives the account away. Step 3 deals with it.
Use invented texts for every trial.

## 1. The account (once, on an Android phone)

It works only with the Signal app from the **Play Store on an Android device**, not with Signal Desktop, and the fee is
paid through Google Play. The normal app is enough, no beta (read in the source of 8.39.5). Take a device on which
nobody uses Signal with an account of their own.

On the screen that asks for the phone number choose "Register without number", pay, and save Account ID and Recovery Key
in your password manager. **Do not turn on two-factor login (TOTP):** moss cannot type in that code when it takes the
account over in step 3.

Then the account needs a neutral user name without your family name: without one, nobody can write to it first. If the
app does not let you set one, go on without it. It is set after step 3:

- on the Pi with `sudo mossd set username NAME` (`docs/pi.md`, step 4),
- with the blocks here, while the bridge does not run:

  ```sh
  signal-cli --scrub-log updateAccount --username NAME
  signal-cli --scrub-log updateProfile --given-name moss
  ```

It prints `Your new username:` with a dot and a number at the end. The number belongs to the name.

## 2. Install

Mac:

```sh
brew install signal-cli uv python@3.14
brew pin signal-cli
signal-cli --version
```

Raspberry Pi 5 with the 64-bit system. `uname -m` must say `aarch64`:

```sh
uname -m
sudo apt-get install build-essential procps curl file git
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

```sh
echo 'eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"' >> ~/.bashrc
eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"
brew install signal-cli uv python@3.14
brew pin signal-cli
signal-cli --version
```

The last line must print `signal-cli 0.14.11` or newer. It has run on one Pi 5. If it prints an error on yours, stop
here and keep the message together with the output of `getconf PAGESIZE`: the Pi 5 uses larger memory pages than most
computers.

moss, if it is not on this device yet:

```sh
git clone https://github.com/duathron/moss.git ~/moss
```

All commands with `uv run` below are run in that folder (`cd ~/moss`).

## 3. Take over the account

This logs the Android app out.

**First the data folder**, because the Recovery Key will lie in it. On the Mac take it out of Time Machine:

```sh
mkdir -p -m 700 ~/.local/share/signal-cli
tmutil addexclusion ~/.local/share/signal-cli
tmutil isexcluded ~/.local/share/signal-cli
```

The last line must begin with `[Excluded]`; if not, stop. Take the folder out of any other backup program as well.

On the Raspberry Pi the card is normally **not encrypted**. Whoever takes the card or the Pi can read the key and has
the account, for good: a password on the Pi does not help. Keep the Pi where only you get at it, and make no copy of the
card after this step.

**Then the two values.** They are read hidden and go to `signal-cli` through a pipe, so they are in no command line and
not in the history of the shell. The block checks the form of both and sends nothing if one is wrong:

```sh
(
  umask 077
  LC_ALL=C
  printf 'Account ID: '; read -rs ID; echo
  printf 'Recovery Key: '; read -rs KEY; echo
  ID="${ID//[[:space:]-]/}"
  KEY="${KEY//[[:space:]]/}"
  OK=yes
  [[ "$ID" =~ ^[0-9A-Fa-f]{32}$ ]] || { OK=no; echo 'Account ID: wrong. It has 32 characters, 0-9 and a-f.'; }
  [[ "$KEY" =~ ^[0-9A-Za-z#=]{64}$ ]] || { OK=no; echo 'Recovery Key: wrong. It has 64 characters.'; }
  [[ "$OK" = yes ]] || { echo 'Nothing was sent. Swapped, empty or cut? Paste the block again.'; exit 1; }
  printf '{"jsonrpc":"2.0","id":1,"method":"register","params":{"account":"%s","recoveryKey":"%s"}}\n' "$ID" "$KEY" |
    signal-cli --scrub-log jsonRpc --receive-mode manual
)
```

Good is a line with `"result"`, also when `Fatal error: java.lang.InterruptedException: null` stands beside it: that one
is harmless, the account worked all the same. An account without a user name gets it now (step 1). Then go on with
step 4.

`INFO AccountHelper - The Signal protocol expects that incoming messages are regularly received.` comes with nearly
every command from now on and is harmless too.

Do not paste any output of this step or step 4 anywhere, it can hold the Account ID.

Never use `signal-cli register --recovery-key ...`: every program on the device could read the key while it runs.

### If the line has `"error"`

**The account may have moved all the same**: Signal moves it first, and what `signal-cli` does after that can still fail.
So do not paste the block again at once. Look at the text of the error:

| The error says | What it means | What to do |
|---|---|---|
| `Account key or recovery key is incorrect`, `Invalid recovery key` | Nothing moved | Compare both values with the password manager. "Start afresh" below |
| `Rate limit reached` | Nothing moved | Wait until the time it names, at least a day if it names none. "Start afresh" |
| `A TOTP token is required` | Nothing moved | Stop and ask; the block has no place for it |
| `already registered` | An earlier try has worked | Do not repeat step 3. Go on with step 4 |
| anything else, or no answer at all | Not known | Do step 4: it shows whether the account is here |

After "anything else", step 4 decides:

- It prints your identifier: the account is here, and `signal-cli` makes up for the rest by itself.
- It says `is not registered`: open Signal on the Android phone. If that still works there, nothing moved. If it is
  logged out, the account moved but the answer was lost. In both cases "Start afresh": the Recovery Key still works.
- It says something else: check the network and run step 4 once more. If that does not help, stop and ask.

### Start afresh

Each failed try leaves an entry in the data folder, also one with a wrong Account ID. With two entries step 4 says
`Multiple users found`. If you ever gave the Recovery Key in the place of the Account ID (without the check above), the
key stands there as a name and is printed at each start. The way out is the same for all: put the whole folder aside and
do step 3 again **from its beginning**, with the Time Machine commands.

```sh
mv ~/.local/share/signal-cli ~/signal-cli-old-$(date +%H%M%S)
```

Stop the bridge before, if it runs. When the echo works, delete the `signal-cli-old-...` folders: they can hold the key.

## 4. Find your own identifier

The bridge must not run. Think of an invented code word that nobody can guess, such as two words and a number. Send it
from your phone to the user name of moss, as the whole message. Then type the same word here:

```sh
(
  printf 'Code word: '; read -r WORD
  signal-cli --scrub-log -o json receive --timeout 20 --ignore-attachments --ignore-stories --ignore-avatars \
    --ignore-stickers | python3 -c '
import json, re, sys
found = set()
for line in sys.stdin:
    envelope = json.loads(line).get("envelope") or {}
    text = (envelope.get("dataMessage") or {}).get("message") or ""
    who = str(envelope.get("sourceUuid"))
    if text.strip() == sys.argv[1].strip() and re.fullmatch("[0-9a-f-]{36}", who):
        found.add(who)
print("\n".join(sorted(found)) or "Nobody has sent this word.")
' "$WORD"
)
```

After about 20 seconds it prints the identifier of whoever sent exactly this word: 36 characters, like
`01234567-89ab-cdef-0123-456789abcdef`. It never changes with your name or number. It is not the Account ID of moss.

- `Nobody has sent this word.`: the message was not there yet, went to another user name, or the phone changed the word
  (capital letter, correction). What came is used up: send a **new** word and run the block again.
- Two identifiers: somebody else knows the word. Use neither, take a new word.
- `Multiple users found`: "Start afresh" in step 3. `is not registered`: the table in step 3.
- `Config file is in use`, or nothing for minutes: the bridge still runs. Ctrl-C, stop the bridge, run it again.

As in step 3: paste nothing of this output anywhere. An error here can show the Account ID.

## 5. Register yourself

A folder of its own for the trial, then the identifier, read hidden:

```sh
mkdir -m 700 ~/moss-echo
```

```sh
(
  printf 'Identifier: '; read -rs WHO; echo
  printf '%s\n' "$WHO" |
    uv run python -m moss.admin --db ~/moss-echo/moss.db add-member --channel signal --role parent
)
```

Good is `member 1`. If it was the wrong identifier, take the entry back, with the number that was printed, and add the
right one:

```sh
uv run python -m moss.admin --db ~/moss-echo/moss.db disable-member --id 1
```

For the second parent: stop the bridge (step 6) and wait until it has ended, run steps 4 and 5 again without the `mkdir`,
start the bridge again. While the bridge runs, step 4 only waits.

## 6. Start

First window, the bridge. The folder once, then the start:

```sh
mkdir -p -m 700 ~/.config/moss
mkdir -m 700 ~/.config/moss/signal
```

```sh
(
  umask 077
  signal-cli --scrub-log daemon --socket ~/.config/moss/signal/socket --receive-mode manual --no-receive-stdout \
    --ignore-attachments --ignore-stories --ignore-avatars --ignore-stickers
)
```

Leave out none of the options: without `umask 077` moss refuses the file, without `--receive-mode manual` messages can
get lost, and without `--no-receive-stdout` every message is printed in the window.

Second window, moss:

```sh
uv run python -m moss --channel signal --echo --db ~/moss-echo/moss.db
```

It says `moss: Das Echo läuft. Strg-C beendet es.` and then nothing more as long as all is well.

**To stop,** press Ctrl-C in both windows. The order does not matter, and **neither order is safe**: for up to a minute the
bridge can still take one message from Signal that nobody answers. If you wrote something in that minute and nothing came
back, write it again after the next start. The bridge can take the whole minute to end; a second Ctrl-C does not speed it
up. Without a network it may not end at all: turn the network on and wait.

## 7. What to try

1. Write `Hallo Mika Muster`. The same text comes back, once.
2. Turn off the network of the device (not of the phone), write, wait two minutes, turn it on. The answer comes.
3. Write from a phone that is not registered. No answer comes. The phone still shows the message as delivered, because
   the bridge confirms every message: a stranger can see that the account is alive, not who uses it.
4. Put moss into a group and write there. Nothing comes back, in the group or to you.
5. Send a photo with a text beside it. moss says that it reads only text.
6. Send a text of about 3,000 characters. It comes back whole, behind "Mehr anzeigen".
7. Change a message you have sent. moss says that it does not see changes.
8. Stop moss, write, wait two minutes, start moss. If the message was sent more than a minute after the stop, the answer
   comes.
9. Stop the bridge while moss runs, wait until it has ended, start it again, then write. The answer comes after about a
   minute at the latest.
10. Leave it running for a day, then write. If Signal slows us down or moss stays silent, stop there.

## 8. The real chat

Only invented data, as in the terminal. The bridge runs as before. Stop the echo first: one moss at a time.

**Quick trial:** the database of the echo will do. Start it without `--echo` (below) and skip the move.

**With the database you have used in the terminal,** move your entry to Signal. The number stays, and with it your plans,
what is private and your reminders. There is no way back to the terminal for this database, so make a backup first
(`docs/backup.md`) if you want to keep it. Stop the moss in the terminal, then:

```sh
DB=~/moss-probe/moss.db
```

```sh
(
  printf 'Identifier: '; read -rs WHO; echo
  printf '%s\n' "$WHO" | uv run python -m moss.admin --db "$DB" move-member --id 1
)
```

Good is `member 1 moved`. Use exactly the identifier that worked in the echo: from the next start on everything of
member 1 goes there, also what is private. If it was the wrong one, stop moss at once and run the block again with the
right one. For the second parent run it with `--id 2`, or register them as in step 5 if they have no entry yet.

If it says `member exists`, another entry has that identifier: the two parents were entered the wrong way round, or an
entry you have disabled still holds it. Stop moss and let the two entries swap theirs (here 1 and 2; it asks for nothing):

```sh
uv run python -m moss.admin --db "$DB" move-member --id 1 --swap-with 2
```

Good is `member 1 and 2 swapped`. Each number keeps its plans and reminders. `member not at signal` means that an active
parent would end up at the terminal: move that one first. `member unknown` means a wrong number, or that the first one is
disabled.

Start (for the quick trial first `DB=~/moss-echo/moss.db`):

```sh
uv run python -m moss --channel signal --db "$DB"
```

It says `moss: Der Chat über Signal läuft. Strg-C beendet ihn.` With `--llm claude` behind it moss also uses Claude, under
the same conditions as in the terminal. `--echo` still works at any time.

**For a moss that nobody watches:** with `--alive FILE` moss writes the time (seconds since 1970) into this file after
each round, about every 30 seconds. It does so only while Signal is connected and the database can be written, and not in
the first two minutes. A small job outside can look at the file and tell you when it gets old. Allow 20 minutes: with
Claude a round can take longer than usual. The folder must exist and moss must be allowed to write there.

`SIGTERM`, the stop of the system, ends moss like Ctrl-C, with exit code 0. After an unexpected error moss says only its
kind and the place in the program (`moss: Unerwarteter Fehler: ...`), never a text of yours.

What changes against the echo:

- moss writes by itself: reminders, briefings, proposals. Each parent gets their own, in their own chat.
- A message that reached Signal more than five minutes ago is answered with its time above. One from **another day** is
  only reported, not carried out: send it again if it still holds. Only a bare `ja`, `nein`, `erledigt` or `ok` of the
  last five minutes counts across midnight.
- What you sent before a text of moss had gone out is no answer to that text: no `ja`, no second try after a warning, no
  answer for a plan you had not read yet.
- While a question of moss waits, a message from before it is not carried out. moss names it and asks you to answer first
  and then send it again. So of three wishes sent while moss was off, the second and the third have to be sent again.
- `erledigt` and `später` count for the last reminder you could know when you wrote them, and moss names it. If that is
  not clear, moss asks you to answer again.
- All this compares the clock of Signal with the clock of this device, so that one must be right (set by the network).
  After a restart moss is careful with messages from before it: at worst it asks you once more.
- Replying to one certain reminder (swiping on it) with `erledigt`, `ok` or `später` means that one, also if a newer one
  has come since. For every other text and every other message a reply makes no difference.
- After "kam unlesbar an" wait five minutes before you write it again. Signal usually repeats the message by itself, and
  then you would have it twice.
- The terminal no longer starts with this database. To try something there, take a database of its own (`README.md`).

What to try:

1. `Erinnere mich in 6 Minuten an die Laterne`, then `ja`. The reminder comes; answer `erledigt`.
2. Stop moss, write `Hilfe`, wait seven minutes, start moss. The answer begins with "Zu deiner Nachricht von ...".
3. Write `Hilfe` before midnight while moss is stopped, start it after midnight. moss only says that it came late.
4. With two parents: a reminder of one never appears at the other.
5. `uv run python -m moss --channel cli --db "$DB"` refuses to start.
6. Set a reminder in 5 minutes, stop the bridge, wait until six minutes after the reminder was due, start the bridge and
   write `Hilfe`. The reminder comes once, with "verspätet" (only from five minutes on it says so).

Not tried yet with the real Signal: this list, and a whole day with briefings. Only `Hilfe` was, and the answer came at
once.

### When something goes wrong

- **A message of moss does not get out:** moss tries it again after 2 minutes, then after 10, then every 60. A late
  reminder says so.
- **One single message cannot get out, the others can:** at first moss cannot tell that from an outage, so what is due
  in the first minutes can come a few minutes late; with several such messages at once up to about an hour late for each
  further one. Then only these wait, and moss tells you once: "Eine Nachricht an dich von ... ist vielleicht nicht
  angekommen, andere schon." The time is that of the first try. Look for yourself then. If it has certainly not gone out,
  moss goes on trying every hour, else it stops after six tries. A reminder stays open and visible under `Was weißt du
  über Erinnerungen?`; a briefing is dropped when its time is over. On a day without other messages the second reminder
  ("Noch offen") can stay out because of it.
- **The internet comes and goes:** moss can then take a healthy message for such a one. It says the same sentence, and the
  message comes up to an hour later, or as soon as you write.
- **The bridge or the internet was gone and is back:** moss notices it by itself, usually within about two minutes, and
  then sends what has waited. Writing anything to moss does the same at once.
- **It may have arrived, but the bridge did not say so:** at most five tries, then once more when you write, when
  something else has reached you or when the connection is back. You can get such a message several times. After the sixth
  try it stays out, so if the internet comes and goes all day a reminder can be missing.
- **`erledigt` after such a reminder:** if moss does not know which reminder you have read last, it names one and asks.
  Answer once more if you mean that one; else reply to the one you mean.
- **The other parent does not wait for that.** What is due for them goes out first. But one try can hang for up to two
  minutes, and for that time moss does nothing else.
- **An answer does not get out:** moss tells you with "Meine Antwort auf deine Nachricht von ... kam nicht durch". What
  stood in it counts as not read: a question in it is dropped, a plan has to be shown again.
  - "Schick sie bitte noch einmal": your message has changed nothing. Send it again.
  - "Was du wolltest, ist vielleicht schon gemacht": look first, with `zeig` for plans and `Was weißt du über
    Erinnerungen?` for reminders. Send it again only if it is not there, or you have it twice.
- **moss crashes in the middle of a message:** after the start it does not do it again and sends the second sentence.

## What moss says

| Line | What to do |
|---|---|
| `Der Ordner für die Signal-Brücke fehlt` | Step 6, the two `mkdir` lines |
| `... muss dir gehören und für andere zu sein (chmod 700)` | `chmod 700 ~/.config/moss/signal` |
| `Die Socket-Datei muss dir gehören ...` | Stop the bridge and start it with the block of step 6 |
| `Der Pfad der Socket-Datei ist länger als 103 Byte` | Your home folder has a very long path; use another user |
| `Die Signal-Brücke ist nicht erreichbar` | Start the bridge; a running moss goes on by itself |
| `Die Signal-Brücke ist zu alt` | `brew unpin signal-cli`, `brew upgrade signal-cli`, `brew pin signal-cli` |
| `... hat nicht genau ein Konto` | Restart the bridge **once** with the network on: it does not look again by itself. If the line comes back, see below |
| `Läuft moss schon einmal?` | Close the other moss. Is the network on? Without one the bridge is still busy with the request of the moss before: turn it on, wait a minute, start moss again. Else start the bridge with `--receive-mode manual` |
| `Mit dieser Datenbank läuft moss schon.` | Close the other moss. The file `moss.db.lock` beside the database stays and is no error; leave it |
| `... ist ein Elternteil bei Signal` | This database has moved: start with `--channel signal`, or take another one for the terminal |
| `... ist niemand bei Signal` | Step 8, the move, or step 5 |
| `... eine neue Sicherheitsnummer` | Somebody changed phones or installed Signal again: "A new safety number" below |

**No account even after a restart with a network:** Signal has logged this device out. If you have just moved the account
yourself, this is the old device: leave it off. If not, somebody else has taken the account over, or Signal has blocked it.
Do not take it over again at once; stop and ask.

If the bridge says `Address already in use` and no other bridge runs, an old file was left behind:
`rm ~/.config/moss/signal/socket`.

Signal can change its servers: about once a month update `signal-cli` (row "zu alt") and try the echo again.

## A new safety number

Read in the source of `signal-cli` 0.14.11, **not tried**.

**What the family notices.** A parent has a new phone, or has installed Signal again. From then on moss is silent for this
parent: no answers, no reminders, no briefing, and no word about why. For the other parent everything goes on. Nothing
happens if the old phone was transferred to the new one within Signal, because then the number stays the same.

**Where the hint stands.** Only in the window of moss (the second one of step 6), never in the chat:

- `Eine Nachricht liegt fest: Der Absender hat eine neue Sicherheitsnummer`, once for each message that comes in, or
- `send failed: code -4`, if moss wanted to send something first.

The bridge does this on purpose. A new number can also mean that somebody else has taken over the account of this parent,
and moss would tell them everything. **So never accept a number only because somebody has a new phone. Compare it.**

1. Ask the parent: do you have a new phone, or Signal newly installed? Best in person: it can wait until the evening,
   nothing is lost for two weeks. If it must be a call, call yourself, not inside Signal, and ask something only the two of
   you know: a voice can be imitated.

   **If the answer is no, somebody else may have the account of this parent.** Accept nothing and leave the bridge off
   (moss is then silent for both of you). Tell the parent by voice, not by Signal. They open Signal on their phone: if it
   is logged out, they register again there. Then they remove every linked device they do not know and turn on the
   registration lock (both in the settings of Signal). Only then start the bridge and go on at 2.
2. The parent writes one message to moss from the new phone. Wait two minutes, so that the bridge can fetch the new key.
3. Stop the bridge (step 6) and wait until it has ended. moss can go on running.
4. On the device, list the numbers:

   ```sh
   signal-cli --scrub-log listIdentities
   ```

   Look for the line with `UNTRUSTED`. It begins with who it is, usually the identifier of the parent, and ends with
   `Safety Number:` and twelve groups of five digits. If no line has `UNTRUSTED`, start the bridge again and go back to 2.

   **Do not copy or photograph this list.** It also shows moss itself with its Account ID, one of the two values
   that open the account. The lines of moss always say `TRUSTED_VERIFIED`: they tell nothing about the parent.
5. On the new phone: open the chat with moss, tap the name at the top, then the entry for the safety number
   ("Sicherheitsnummer"). Hold the phone beside the screen of the device and compare **all twelve groups**. If you are not
   in one place, the parent reads them out on the call of step 1.

   Equal numbers only prove that moss talks to the account on this phone. They do not show a second linked device, a phone
   that is unlocked in the wrong hands, or an account that was moved together with its key. So look at the linked devices
   in Signal on the phone too, and remove what you do not know.
6. **If one digit is different, or two lines have `UNTRUSTED` and neither fits: stop, accept nothing, leave the bridge
   off, and ask.** It is not the phone of this parent that writes to moss.
7. If all are the same, accept it. Type the digits **from the phone**, do not copy them from the list: then `signal-cli`
   compares them once more by itself.

   ```sh
   (
     printf 'Who (beginning of the UNTRUSTED line, without the colon): '; read -r WHO
     printf 'Safety number from the phone: '; read -r NUMBER
     signal-cli --scrub-log trust --verified-safety-number "$NUMBER" "$WHO"
   )
   ```

   No output is good. `Failed to set the trust for this number` or `Safety number has invalid format` means that the digits
   do not fit: nothing was accepted, go back to 5.
8. Run `signal-cli --scrub-log listIdentities` again. The line of the parent, the one that said `UNTRUSTED` in step 4, must
   now say `TRUSTED_VERIFIED`. Start the bridge. What moss had to say comes within a few minutes, at the latest when the
   parent writes.

The bridge keeps what the parent wrote in the meantime for up to two weeks and hands it over then. moss answers what is
from the same day and only reports the rest: send it again if it still holds.

Never use `trust --trust-all-known-keys` or the start option `--trust-new-identities always`: both accept every number
without a comparison, also that of a stranger.

## Move to the other device

One device has the account at a time. For Mac to Pi, or back:

1. On the old device stop the bridge and moss, and wait until the bridge has ended. Do not start it there again.
2. On the new device do step 2 and step 3. Step 3 logs the old device out.
3. On the old device put the data folder out of the way: `mv ~/.local/share/signal-cli ~/signal-cli-old`. It holds the
   Recovery Key in plain text. When the new device works, delete it. Never copy it to the new device or into a backup: it
   gives the account away, and an old copy breaks the encryption. The way back is always the Recovery Key.
4. On the new device do steps 5 and 6. Your identifier is still the same; step 4 finds it again.
5. Your phone will probably say that the safety number of moss has changed. After a move that you made yourself, that
   is expected. At any other time it is a warning.

Messages sent between 1 and 4 may be lost. Send them again.
