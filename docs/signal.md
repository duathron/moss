# Signal: the echo (operator)

**Read, not tried.** Nobody has run these steps yet. The `signal-cli` commands come from its source and man page, release
0.14.11; Homebrew on the Pi comes from its formula and its web page. moss itself was tested only against a small
counterpart on a Mac, never against Signal and never on a Pi. So every step below is read only, "Move to the other
device" too. Tried with stand-ins, without Signal: the blocks with hidden input in steps 3 and 5, the filter in step 4,
the start of moss in step 6, and in step 7 the numbers 1, 3, 4, 5, 6, 7 and a lost and restored connection (9).

What you get: you write to moss from your phone and your own text comes back. No reminders, no Claude. The real chat
over Signal comes later; `--channel signal` without `--echo` refuses to start.

Two programs run side by side: `signal-cli` (here "the bridge") talks to Signal, moss talks to the bridge through a file
that only you can open. The commands are for the Mac (zsh) and the Raspberry Pi (bash) alike, unless a step says so.
Paste each block as a whole.

**Account ID and Recovery Key** belong in your password manager only: never in a chat, a file, this repository or to an
agent. Whoever has them has the account; without them it is lost. Use invented texts for every trial.

## 1. The account (once, on an Android phone)

This step is from press reports, not from Signal. In the Signal beta (8.28 or newer) choose "Register without number",
pay the fee, and save Account ID and Recovery Key in your password manager. Then set a neutral user name without your
family name: without one, nobody can write to the account first.

## 2. Install

Mac:

```sh
brew install signal-cli uv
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

The last line must print `signal-cli 0.14.11` or newer. If it prints an error on the Pi, stop here and keep the
message together with the output of `getconf PAGESIZE`: the Pi 5 uses larger memory pages than most computers, and
whether this program runs with them is not known.

moss, if it is not on this device yet:

```sh
git clone https://github.com/duathron/moss.git ~/moss
```

All commands with `uv run` below are run in that folder (`cd ~/moss`).

## 3. Take over the account

This logs the Android app out. Both values are read hidden and go to `signal-cli` through a pipe: they are in no
command line and not in the history of the shell. Copy them from the password manager when asked.

```sh
(
  umask 077
  printf 'Account ID: '; read -rs ID; echo
  printf 'Recovery Key: '; read -rs KEY; echo
  printf '{"jsonrpc":"2.0","id":1,"method":"register","params":{"account":"%s","recoveryKey":"%s"}}\n' \
    "${ID//[[:space:]]/}" "${KEY//[[:space:]]/}" | signal-cli --scrub-log jsonRpc --receive-mode manual
)
```

Good is a line with `"result"`. With `"error"` nothing was taken over; do not paste the line anywhere, it can hold the
Account ID. If it asks for a TOTP token, or says that you should wait, stop and ask.

Never use `signal-cli register --recovery-key ...`: every program on the device could read the key while it runs.

## 4. Find your own identifier

Send "Hallo" from your phone to the user name of moss. Then:

```sh
signal-cli --scrub-log -o json receive --timeout 20 --ignore-attachments --ignore-stories --ignore-avatars \
  --ignore-stickers | python3 -c '
import json, sys
for line in sys.stdin:
    envelope = json.loads(line).get("envelope") or {}
    if (envelope.get("dataMessage") or {}).get("message"):
        print(envelope.get("sourceUuid"), envelope.get("sourceName"))
'
```

It takes about 20 seconds and prints one line per message: the identifier (36 characters, like
`01234567-89ab-cdef-0123-456789abcdef`) and the name. Anybody can call themselves by your name, so make sure that only
your phone has just written. This identifier never changes with your name or number. It is not the Account ID of moss.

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

Good is `member 1`. For the second parent run steps 4 and 5 again without the `mkdir`.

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

To stop, press Ctrl-C **first in the window of the bridge**, then in the one of moss. The other way round the bridge can
still take one message for up to a minute, and nobody answers it.

## 7. What to try

1. Write `Hallo Mika Muster`. The same text comes back, once.
2. Turn off the network of the device (not of the phone), write, wait two minutes, turn it on. The answer comes.
3. Write from a phone that is not registered. Nothing comes back.
4. Put moss into a group and write there. Nothing comes back, in the group or to you.
5. Send a photo with a text beside it. moss says that it reads only text.
6. Send a text of about 3,000 characters. It comes back whole, behind "Mehr anzeigen".
7. Change a message you have sent. moss says that it does not see changes.
8. Stop moss, write, wait two minutes, start moss. If the message was sent more than a minute after the stop, the answer
   comes.
9. Stop the bridge while moss runs, start it again, write. The answer comes after a minute at the latest.
10. Leave it running for a day, then write. If Signal slows us down or moss stays silent, stop there.

## What moss says

| Line | What to do |
|---|---|
| `Der Ordner für die Signal-Brücke fehlt` | Step 6, the two `mkdir` lines |
| `... muss dir gehören und für andere zu sein (chmod 700)` | `chmod 700 ~/.config/moss/signal` |
| `Die Socket-Datei muss dir gehören ...` | Stop the bridge and start it with the block of step 6 |
| `Der Pfad der Socket-Datei ist länger als 103 Byte` | Your home folder has a very long path; use another user |
| `Die Signal-Brücke ist nicht erreichbar` | Start the bridge; a running moss goes on by itself |
| `Die Signal-Brücke ist zu alt` | `brew unpin signal-cli`, `brew upgrade signal-cli`, `brew pin signal-cli` |
| `... hat nicht genau ein Konto geladen` | Restart the bridge with the network on; it does not look again by itself |
| `Läuft moss schon einmal?` | Close the other moss, or start the bridge with `--receive-mode manual` |
| `... eine neue Sicherheitsnummer` | Somebody changed phones or installed Signal again. Stop and ask |

If the bridge says `Address already in use` and no other bridge runs, an old file was left behind:
`rm ~/.config/moss/signal/socket`.

Signal can change its servers: about once a month update `signal-cli` (row "zu alt") and try the echo again.

## Move to the other device

One device has the account at a time. For Mac to Pi, or back:

1. On the old device stop the bridge, then moss. Do not start the bridge there again.
2. On the new device do step 2 and step 3. Step 3 logs the old device out.
3. On the old device put the keys of the account out of the way: `mv ~/.local/share/signal-cli ~/signal-cli-old`.
   When the new device works, delete that folder. Never copy it to the new device or into a backup: an old copy breaks
   the encryption. The way back is always the Recovery Key.
4. On the new device do steps 5 and 6. Your identifier is still the same; step 4 finds it again.
5. Your phone will probably say that the safety number of moss has changed. After a move that you made yourself, that
   is expected. At any other time it is a warning.

Messages sent between 1 and 4 may be lost. Send them again.
