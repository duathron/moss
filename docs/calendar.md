# Google Calendar (operator)

**Done once on a real Pi 5** (29 December 2026): the login at Google and a test calendar with invented appointments. The
rest is read, not tried: the way on a Mac, a login that ends, which entries of a real calendar appear (step 5), and
entering appointments (step 7), which has only run against a stand-in for Google. The steps marked **G** come from
Google's documentation, the ones marked **?** from nothing but experience: names of buttons may differ.

On the Pi set up with `docs/pi.md` you need only steps 2 and 7 here. Instead of the commands with `uv run` type there
`sudo mossd calendar login`, `sudo mossd calendar show`, `sudo mossd calendar read`, `sudo mossd calendar allow N both`,
`sudo mossd calendar forget N`, `sudo mossd calendar login-write` and `sudo mossd calendar write N`.

What you get: the appointments of the calendars you allow stand in the briefings. It reads no calendar you have not
allowed by its number. With this login moss only reads. If you want, it also enters appointments in one calendar, each
after a parent's yes (step 7, with a login of its own). It has no command to change or delete anything in Google.

**Use invented appointments** until all conditions for real family data are met.

**The key opens more than moss reads.** After the login `~/.config/moss/google-token.json` opens every calendar that is
shared with the moss account, for reading. So never share a calendar from work with that account, and keep the file out
of every copy and backup. On the Pi the card is normally not encrypted: whoever takes it has the key.

## 1. A folder for the trial

On the device that runs moss. If moss is not there yet, `docs/signal.md`, step 2, says how to install `uv` and fetch
moss; for the calendar you do not need `signal-cli`. All commands run in the folder of the repository (`cd ~/moss`).

Take a new folder, not the one of the README: a database that knows calendars from a file would ask Google for them.

```sh
D=~/moss-google
mkdir -m 700 "$D"
printf 'local\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
printf 'jonas\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
```

It prints `member 1` and `member 2`. In every new window type the line `D=~/moss-google` again.

## 2. Before the first login

1. **Remove old access (?).** In the browser, signed in as the moss account, open `myaccount.google.com/connections`,
   choose moss, delete the access. Old keys end with it. If old test keys lie on the device, delete them:
   `rm ~/.config/moss/google-token-spike-*.json`.
2. **The program file.** `~/.config/moss/google-client.json` is the file the Google console gives for an OAuth client of
   the type "Desktop app". For the Pi, copy it from the Mac (write your user and the name of your Pi for `USER@PI`):

   ```sh
   ssh USER@PI 'mkdir -p -m 700 ~/.config/moss'
   scp -p ~/.config/moss/google-client.json USER@PI:.config/moss/
   ```

   On the device that runs moss, only you may read it:

   ```sh
   chmod 700 ~/.config/moss
   chmod 600 ~/.config/moss/google-client.json
   ```

3. **Seven days or lasting (G).** While the publishing status of the app is "Testing", every login ends after seven days.
   With "In production" it lasts until you revoke it or moss has not used it for six months. The status stands in the
   Google console, at the consent screen of the app (?). **moss cannot tell you:** it names an end only if Google does,
   and Google does not promise that. If moss says nothing, that is no proof that the login lasts.
4. **A test calendar (?).** As the moss account open `calendar.google.com`, on the left "+" beside "Other calendars",
   "Create new calendar", name it "Test Muster" and enter three invented appointments, one of them **tomorrow**.

## 3. Log in

**Mac:**

```sh
uv run python -m moss.calendar --db "$D/moss.db" --login
```

It prints a long address and waits ten minutes. Open it in the browser **on the same Mac**, choose the **moss account**,
not your own, accept the warning that Google has not verified the app, and allow reading. The browser then says "Fertig",
the terminal "Angemeldet, nur zum Lesen."

**Raspberry Pi without a screen.** The browser runs on your Mac, and a tunnel leads its answer to the Pi. On the Mac:

```sh
ssh -o ExitOnForwardFailure=yes -L 8765:127.0.0.1:8765 USER@PI
```

In this window you are now on the Pi. Leave it open, go to the folder of the repository there, and log in with the same
port:

```sh
D=~/moss-google
uv run python -m moss.calendar --db "$D/moss.db" --login --port 8765
```

Open the printed address in the browser **on the Mac** and go on as above. If the browser cannot connect at the end, the
tunnel is missing or has another number. If 8765 is taken on one of the two, use another number in both commands.

**Show the printed address to nobody while the login waits**, and open no other links in these minutes: with it somebody
could slip his own account under your login. The answer stands for a moment in the address bar of the browser; do not
copy it anywhere.

**Was it the right account?** The next command, `--show`, tells. If your own calendars stand there, you chose the wrong
one, and moss has a key to all of them. Then at once: signed in as the account you chose, remove the access (step 2.1),
`rm ~/.config/moss/google-token.json` on the device, and log in again.

## 4. Allow, read and see it

```sh
uv run python -m moss.calendar --db "$D/moss.db" --show
```

Take the number of "Test Muster" from this list; here it is 1. Answer `ja`:

```sh
uv run python -m moss.calendar --db "$D/moss.db" --allow 1 --for both
```

```sh
uv run python -m moss.calendar --db "$D/moss.db" --read
```

With `--for both` both parents see the appointments and moss thinks about them on Sunday; with the number of a member
only this parent sees them, and they never go to Claude. `--read` prints numbers only.

Now the briefing of tomorrow morning without waiting for it, ended with Ctrl-D. The invented appointment of tomorrow
stands in it. It comes only once; for a second look take a new folder and begin at step 1, the login stays:

```sh
T="$(date -v+1d '+%F 06:45' 2>/dev/null || date -d tomorrow '+%F 06:45')"
uv run python tests/run_at.py "$T" --channel cli --db "$D/moss.db"
```

Until a service does it, run `--read` yourself: moss reads nothing by itself.

**For real data later:** a parent shares the family calendar and the calendar "moss" with the moss account, with "See
event details". If one is not in the list, open the link in the mail Google sends to the moss account. Then allow both
`--for both`, and remove the test with `--forget` and its number.

**When you stop sharing a calendar,** moss does not forget it by itself: it cannot tell that from a fault, keeps what it
has read, and shared appointments can still go to Claude. Remove it with its number from `--show`:

```sh
uv run python -m moss.calendar --db "$D/moss.db" --forget 1
```

## 5. What does not appear

- Entries marked as private, focus time, absence, place of work.
- **Google's own birthdays**: they are always private. Enter a birthday as a normal all-day event, or tell moss.
- **Invitations from outside**, also accepted ones. moss takes only what was written in the calendar itself. The reason:
  whoever invites can send the answer "accepted" along (G), so it is no proof that you know him. Copy what matters into
  the family calendar.
- **An invitation from one parent to the other**: it appears for the parent who wrote it, not for the invited one, and
  does not count as shared. Write what concerns both into the family calendar. Own calendars come later.
- What this calendar has declined. If only one parent, as a guest, has declined, it stays.
- Events whose guests may change them ("Modify event" among the guest permissions): a guest could write the title.
- Entries Gmail made out of mails, such as flights. They stand in personal calendars only.

`--read` says how many it left out as invitations, declined or open to guests: `Einladungen weggelassen: 2`. **Compare
this once with your calendar.** Private entries may be among them. If your own normal entries are, something is
different from what Google's documentation says: stop and report it.

Not settled by the documentation and therefore perhaps missing: entries imported from a file, and entries of a calendar
subscribed by its address.

## 6. When moss says it cannot read the calendar

Every morning and on Sunday, until it works again: "Den Kalender konnte ich seit ... nicht lesen." At once if Google
refuses the login, otherwise after 24 hours without a good run. What was read before stays. Run `--read` and look:

| It says | What to do |
|---|---|
| `Bitte neu anmelden mit --login`, `nicht bei Google angemeldet` | Step 3 again, then `--read`: only that ends the sentence. If it comes back every seven days, see step 2.3 |
| `Google ist nicht erreichbar` | Is the network on? moss tries again with the next `--read` |
| `Stimmt die Uhr des Geräts?` | `date`. A Pi without a network can start with a wrong time |
| `... muss dir gehören und für andere zu sein` | The `chmod` it names |
| `Google antwortet mit Status 404`, `nicht mehr zum Lesen geteilt` | If you ended the sharing on purpose: `--forget` and its number (step 4). If not, share it again |
| `Google antwortet mit Status 403` | Is the Google Calendar API switched on in the console? Otherwise wait an hour |
| `andere Rechte gegeben` | Step 2.1, then step 3 and `--read` |
| nothing is wrong | Then nobody runs `--read` often enough |

## 7. Let moss enter appointments (voluntary)

A parent writes "Trag am 14.2. um 10 Uhr den Zahnarzt ein", moss shows the day, the time and the title, and enters it
after the yes. From then on it stands in the briefings of both. Google has it about two minutes later on the Pi,
elsewhere with the next `--read`. What Google does not take is tried again every time, and the parent who asked is told
once.

**The title stands in Google Calendar in the clear, also that of a visit to the doctor:** the parents want to see it
there. moss sends the title, the time and a number of its own, nothing else. What moss takes for health never goes to
Claude.

1. **A calendar that belongs to the moss account.** Signed in as this account create it as in step 2.4, for example
   "moss", and share it with both parents ("See all event details"). In a calendar of yours moss enters nothing.
2. Allow it for both: `--show`, then `--allow N --for both`.
3. **A second login, for entering.** As in step 3, with `--login-write` instead of `--login`. Google says that moss may
   see, change and delete the events of the calendars the moss account owns (G). moss itself only adds and looks. The
   key lies in `~/.config/moss/google-events-token.json`. The login for reading stays as it is.
4. Choose the calendar, here number 2, and answer `ja`:

   ```sh
   uv run python -m moss.calendar --db "$D/moss.db" --write 2
   ```

What moss has entered you change or delete in Google yourselves. If you give a visit to the doctor a new title there,
moss treats it like any other appointment: only what it recognises as health stays away from Claude.

| It says | What to do |
|---|---|
| `Eintragen geht nur in einem Kalender, der dem moss-Konto gehört ...` | Points 1 and 2. moss looks at this before every entry |
| `Bitte neu anmelden mit --login-write` | Point 3 again, then `--read` |
| `Google antwortet beim Eintragen mit Status ...` | 403: was it the moss account in point 3? Otherwise wait, moss tries again |
| `Es warten noch Einträge auf den Kalender von vorher` | `--read` until nothing waits, then choose again |

## 8. End the access

**To end the access for good:** step 2.1, then `--forget` with every number from `--show`, or the appointments stay in the
database (do `--show` first: without access it lists nothing). Last the key, with the copy a crash can leave behind. The
key of step 7, `google-events-token.json`, lies in the same folder and goes the same way:

```sh
rm -f ~/.config/moss/google-token.json ~/.config/moss/google-token.json.new
```
