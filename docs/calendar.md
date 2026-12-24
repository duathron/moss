# Google Calendar (operator)

**Read, not tried.** Nobody has run these steps against Google yet, neither on a Mac nor on a Raspberry Pi. moss was
tested with made-up answers only. The steps marked **G** come from Google's documentation, the ones marked **?** from
nothing but experience: names of buttons may differ.

What you get: the appointments of the calendars you allow stand in the briefings. moss only reads. It cannot change or
delete anything in Google, and it reads no calendar you have not allowed by its number.

**Use invented appointments** until all conditions for real family data are met.

**The key opens more than moss reads.** After the login `~/.config/moss/google-token.json` opens every calendar that is
shared with the moss account, for reading. So never share a calendar from work with that account, and keep the file out
of every copy and backup. On the Pi the card is normally not encrypted: whoever takes it has the key.

All commands run in the folder of the repository. `$D/moss.db` is your database, for a first try the one of the README:

```sh
D=~/moss-probe-calendar
```

## 1. Before the first login

1. **Remove old access (?).** In the browser, signed in as the moss account, open `myaccount.google.com/connections`,
   choose moss, delete the access. Old keys end with it. If old test keys lie on the device, delete them:
   `rm ~/.config/moss/google-token-spike-*.json`.
2. **The program file.** `~/.config/moss/google-client.json` is the file the Google console gives for an OAuth client of
   the type "Desktop app". Only you may read it:

   ```sh
   chmod 700 ~/.config/moss
   chmod 600 ~/.config/moss/google-client.json
   ```

   For the Pi, copy it from the Mac (write your user and the name of your Pi for `USER@PI`):

   ```sh
   ssh USER@PI 'mkdir -p -m 700 ~/.config/moss'
   scp -p ~/.config/moss/google-client.json USER@PI:.config/moss/
   ```

3. **Seven days or lasting (G).** While the Google console shows the publishing status "Testing", every login ends after
   seven days. With "In production" it lasts until you revoke it or moss has not used it for six months. After the
   login moss says so if Google names an end.
4. **A test calendar (?).** As the moss account open `calendar.google.com`, on the left "+" beside "Other calendars",
   "Create new calendar", name it "Test Muster" and enter three invented appointments.

## 2. Log in

**Mac:**

```sh
uv run python -m moss.calendar --db "$D/moss.db" --login
```

It prints a long address and waits ten minutes. Open it in the browser **on the same Mac**, choose the **moss account**,
accept the warning that Google has not verified the app, and allow reading. The browser then says "Fertig", the terminal
"Angemeldet, nur zum Lesen."

**Raspberry Pi without a screen.** The browser runs on your Mac, and a tunnel leads its answer to the Pi. On the Mac:

```sh
ssh -L 8765:127.0.0.1:8765 USER@PI
```

In this window you are now on the Pi. Leave it open, go to the folder of the repository there, set `D`, and log in with
the same port:

```sh
uv run python -m moss.calendar --db "$D/moss.db" --login --port 8765
```

Open the printed address in the browser **on the Mac** and go on as above. If the browser cannot connect at the end, the
tunnel is missing or has another number. If 8765 is taken, use another number in both commands.

The address may be seen by others, it is worthless without the answer to it. The answer stands for a moment in the
address bar of the browser: do not copy it anywhere.

## 3. Allow and read

```sh
uv run python -m moss.calendar --db "$D/moss.db" --show
uv run python -m moss.calendar --db "$D/moss.db" --allow 1 --for both
uv run python -m moss.calendar --db "$D/moss.db" --read
```

Take the number of "Test Muster" from the list and answer `ja`. With `--for both` both parents see the appointments and
moss thinks about them on Sunday; with the number of a member only this parent sees them, and they never go to Claude.
`--read` prints numbers only. Until a service does it, run `--read` yourself: moss reads nothing by itself.

**For real data later:** a parent shares the family calendar and the calendar "moss" with the moss account, with "See
all event details" (?). If one is not in the list, open the link in the mail Google sends to the moss account (?). Then
allow both `--for both`, and remove the test with `--forget` and its number.

## 4. What does not appear

- Entries marked as private, focus time, absence, place of work.
- **Invitations from outside**, also accepted ones. moss takes only what was written in the calendar itself. The reason:
  whoever invites can send the answer "accepted" along (G), so it is no proof that you know him. Copy what matters into
  the family calendar.
- What this calendar has declined. If only one parent, as a guest, has declined, it stays.
- Entries Gmail made out of mails, such as flights. They stand in personal calendars only.

`--read` says how many invitations it left out: `Einladungen weggelassen: 2`. **Compare this once with your calendar.**
If your own entries are among them, something is different from what Google's documentation says: stop and report it.

Not settled by the documentation and therefore perhaps missing: entries imported from a file, entries of a calendar
subscribed by its address, and entries moved from one calendar to another.

## 5. When moss says it cannot read the calendar

Every morning and on Sunday, until it works again: "Den Kalender konnte ich seit ... nicht lesen." At once if Google
refuses the login, otherwise after 24 hours without a good run. What was read before stays. Run `--read` and look:

| It says | What to do |
|---|---|
| `Bitte neu anmelden mit --login`, `nicht bei Google angemeldet` | Step 2 again |
| `Google ist nicht erreichbar` | Is the network on? moss tries again with the next `--read` |
| `Stimmt die Uhr des Geräts?` | `date`. A Pi without a network can start with a wrong time |
| `... muss dir gehören und für andere zu sein` | The `chmod` it names |
| `Google antwortet mit Status 404`, `nicht mehr zum Lesen geteilt` | Is the calendar still shared with the moss account? |
| `Google antwortet mit Status 403` | Is the Google Calendar API switched on in the console? Otherwise wait an hour |
| `andere Rechte gegeben` | Step 1.1, then step 2 |
| nothing is wrong | Then nobody runs `--read` often enough |

To end the access for good: step 1.1, then `rm ~/.config/moss/google-token.json` on the device.
