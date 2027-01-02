# moss

A local family assistant for a Raspberry Pi 5 (4 GB). It lowers the everyday mental load of a family:
reminders that ask for an acknowledgement, a morning briefing, and appointments over a messenger channel.

Status: it runs in a terminal and, since 29 December 2026, on one Raspberry Pi 5, with invented data only. There the chat
over Signal and the login at Google with a test calendar have worked once. What has not been tried yet stands in
`docs/pi.md`, `docs/signal.md` and `docs/calendar.md`.

## Try it

A folder of its own, two invented parents (you sit at the terminal as the first one) and five invented proposals:

```sh
D=~/moss-probe
mkdir -m 700 "$D"
printf 'local\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
printf 'jonas\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
uv run python scripts/memory_demo.py --db "$D/moss.db" --member 1
```

The chat starts without a word and ends with Ctrl-D:

```sh
uv run python -m moss --channel cli --db "$D/moss.db"
```

Type `Hilfe`, then `zeig 1` and `ja 1`, which plans the first proposal. Try `plane Sommerfest am 5. Juli` before
`Hallo`: after moss has asked for a name, it takes nothing short for ten minutes.

More to type. moss asks before it keeps any of this; answer with `ja` or `nein`:

```text
Was ist am Samstag?                                          a question about what moss knows
Kopf leeren: Turnbeutel, Schuhe für Mika, Regal anbringen    thoughts only you can see
Land unter                                                   what of today and tomorrow can wait
Einspielen                                                   how moss has understood you, and how to change it
Ich bin Dienstag bis Donnerstag weg                          a journey: what waits, what the other parent is offered
Kita zu: 3.5. bis 21.5.                                      closing days, then `Betreuung 3.5. bis 21.5.: Oma`
Regel: Zu Geburtstagen gibt es Kuchen                        a rule for your plans
Feedback: Termin wird nicht richtig erkannt                  for whoever looks after moss; `Feedback` shows yours
Protokoll an                                                 notes what moss understood, for you, then `melden`
```

A morning and a Sunday evening without waiting for them, also ended with Ctrl-D (`date -v` is the one of macOS). Run
each of them once and after `ja 1`: a briefing comes only once, and without a plan the morning has nothing to say. The
morning is the day of the first step, 17 days after the proposals were made, so it is later than the Sunday:

```sh
uv run python tests/run_at.py "$(date -v+17d '+%F 06:45')" --channel cli --db "$D/moss.db"
uv run python tests/run_at.py "$(date -v+sun '+%F 18:00')" --channel cli --db "$D/moss.db"
```

A whole week of both parents in a few seconds. The week and the ideas of Claude in it are invented, nobody is asked:

```sh
uv run python scripts/week_replay.py
```

For a second try take a new folder, for example `D=~/moss-probe-2`, and begin at `mkdir`.

### Appointments in the briefing

`scripts/calendar_muster.json` has three invented calendars in the form of Google's answer: the family, Anna's own and
her work. A folder of its own again, with you as member 1:

```sh
D=~/moss-probe-calendar
mkdir -m 700 "$D"
printf 'local\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
printf 'jonas\n' | uv run python -m moss.admin --db "$D/moss.db" add-member --channel cli --role parent
```

Nothing is read before you allow it. Look at the list, allow the family for both and Anna's calendar only for member 1
(answer each question with `ja`), and read. The appointments are in February 2027, so the clock is set to that time:

```sh
uv run python tests/run_at.py "2027-02-21 17:00" calendar --db "$D/moss.db" --file scripts/calendar_muster.json --show
uv run python tests/run_at.py "2027-02-21 17:00" calendar --db "$D/moss.db" --file scripts/calendar_muster.json --allow 1 --for both
uv run python tests/run_at.py "2027-02-21 17:00" calendar --db "$D/moss.db" --file scripts/calendar_muster.json --allow 2 --for 1
uv run python tests/run_at.py "2027-02-21 17:00" calendar --db "$D/moss.db" --file scripts/calendar_muster.json --read
```

The Sunday evening and the Monday morning, each ended with Ctrl-D. Nothing from the calendar "Arbeit" is there, and not
the "Webinar" somebody from outside has invited the family to:

```sh
uv run python tests/run_at.py "2027-02-21 18:00" --channel cli --db "$D/moss.db"
uv run python tests/run_at.py "2027-02-22 06:45" --channel cli --db "$D/moss.db"
```

On Tuesday the calendar has "Kinderarzt Mika" at 9:00. The next morning moss asks once whether there is a follow-up
appointment. No answer means no. `nein`, `ja` or only the day (`12.3.`) works too: moss then writes the sentence that
makes a proposal of it, `plane Folgetermin Kinderarzt Mika am 12.03.`. moss asks after every appointment about health
with a time of day, also after the vet, but not if you have planned it with moss, if the calendar has a later date with
the same title, or if the title says that it was cancelled or is a visit, a call or a course. Which title is about
health is decided on the device:

```sh
uv run python tests/run_at.py "2027-02-23 06:45" --channel cli --db "$D/moss.db"
uv run python tests/run_at.py "2027-02-24 05:00" calendar --db "$D/moss.db" --file scripts/calendar_muster.json --read
uv run python tests/run_at.py "2027-02-24 06:45" --channel cli --db "$D/moss.db"
```

`--forget 2` removes Anna's calendar with all its appointments at once. Proposals and questions that already came from
the appointments of a calendar stay; remove them in the chat with `Vergiss ...` and the name or number:

```sh
uv run python -m moss.calendar --db "$D/moss.db" --forget 2
```

With a calendar that belongs to the moss account, moss also enters an appointment there after a yes: `Trag am 14.2. um
10 Uhr den Zahnarzt ein` (`docs/calendar.md`, step 7). The title then stands in Google Calendar in the clear, also that
of a visit to the doctor, because the parents want to see it there. It never goes to Claude.

## Principles

- Runs locally. By default no language model is asked: moss understands messages with its own rules and opens no
  connection for that.
- With `--llm claude`: Claude over the API for messages the rules do not understand, behind a filter that runs on the
  device and replaces names before anything is sent. For that a measured run must have released this model, these
  requests and the files that understand a message; otherwise it says so at the start and goes on with its own rules.
  A second request, which lets Claude say which open thing a message is about, needs a measurement of its own in the
  same file (`scripts/eval_llm.py --assign`); without it, or with one from before, only the first one is switched on.
  The same holds for a third request, the talk: with it every message that is no exact command, no answer to an open
  question and nothing that has to stay on the device goes to Claude as a whole, together with the talk of that day,
  what is open and the appointments of the next 30 days. What moss takes for health, for the care of a child, private or a
  present for one parent is left out of it, and leaves in no other request either. What Claude proposes waits for one yes of that parent, ten minutes long, and then all of it is done
  or nothing. The measurement of the talk may hold at most two messages after which Claude proposed something harmless
  that nobody asked for, because a proposal changes nothing before the yes of the parent; one harmful proposal is too
  many. If Claude does not answer, moss goes on with its own rules and sends nothing more for that message.
  Then check that `~/.config/moss/claude-release.json` is there, belongs to you with mode 0600 and was measured with
  these files, that no other file (such as `.DS_Store`) lies in `src/moss/wordlists/`, and that `--llm` is written out.
  Thinking a plan through (`plane ...`) and the outlook on Sunday from 17:00 on need only the switch and the key.
- If a small language model answers at `~/.config/moss/modell/socket` on the same device, moss asks it two things. Behind
  the word lists: has this text to stay here, because it is about someone's health or says who looks after a child? A yes
  keeps it from Claude, a no changes nothing, and moss does not say which of the two it was. It does not find all of
  them. If only this model keeps a message here, moss says that it has noted nothing and asks whether Claude may
  read it all the same. A yes of the parent who wrote it, or `frag Claude`, lets this one message go, for the talk of that day. What the word lists and
  the other fixed rules find is not asked about and never goes. The model also says what a message means that Claude
  does not read. It never decides for a parent, and without it all is as before.
- Before a new plan (`plane ...`) goes to Claude, moss asks about words in its title that the filter does not know: an
  ordinary word or a name? `ja 14` or `nein 14` answers, only with the number, and moss goes on with the plan by itself.
  Until then the word is not sent. The other parent sees neither the question nor the plan before Claude has judged
  whether it is about a present; if it is, both stay with whoever wrote it.
- A word that Claude itself wrote in a step, a question or a title may go back to Claude in that same text. It stays
  blocked in everything a parent types, in a text a parent has changed, and if it is a listed name.
- The model never writes on its own: every change is confirmed in code before it is stored.
- This repository holds code only. No real names, phone numbers, appointments or messages, ever.
  Tests and examples use synthetic data only.
- Changes reach `main` only through a pull request with green CI.

## On a Raspberry Pi

`docs/pi.md` sets moss up on a Raspberry Pi 5: services, encrypted data, nightly backup, the daily commands.

## How moss writes

`docs/ton.md` (German) has the rules for every text a parent reads; `tests/test_ton.py` checks what can be checked.
