"""SQLite store: WAL, hardened, private file, append-only expand/contract migrations.

Migration rule (expand/contract): a migration only adds. Removing or renaming something
comes in a later migration, after no code reads the old shape. Applied migrations are never
edited (pinned by a test); the schema version is `PRAGMA user_version`.
"""

import errno
import fcntl
import logging
import os
import secrets
import sqlite3
import stat
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import astuple, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Literal

from moss.parse import TZ

log = logging.getLogger(__name__)

MIN_SQLITE: Final = (3, 51, 3)  # sqlite.org/wal.html: WAL-reset bug in 3.7.0 to 3.51.2, fixed in 3.51.3
MOSS_APP_ID: Final = 0x6D6F7373  # ASCII "moss"


def _is_day(column: str) -> str:
    """SQL: the text is a day YYYY-MM-DD that exists, as `date.fromisoformat` reads it.

    Not with SQLite's date functions: what they make of '24:00' or of a day too many differs between versions.
    """
    year, month, day = f"substr({column}, 1, 4)", f"substr({column}, 6, 2)", f"substr({column}, 9, 2)"
    return (
        f"octet_length({column}) = 10 AND {column} GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"
        f" AND {year} >= '0001' AND {month} BETWEEN '01' AND '12' AND {day} BETWEEN '01' AND CASE"
        f" WHEN {month} IN ('04', '06', '09', '11') THEN '30' WHEN {month} <> '02' THEN '31'"
        f" WHEN {year} % 4 = 0 AND ({year} % 100 <> 0 OR {year} % 400 = 0) THEN '29' ELSE '28' END"
    )


# fixed words only: a name can never end up in the state of the questions (part V9)
_TOPICS: Final = (
    "'self', 'partner', 'children', 'institutions', 'animals', 'address', 'paper', "
    "'birthday', 'shoe', 'food', 'relatives', 'circumstances'"
)

MIGRATIONS: Final[tuple[tuple[str, ...], ...]] = (
    (
        "CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT",
        f"PRAGMA application_id = {MOSS_APP_ID}",
    ),
    (
        """CREATE TABLE member (
  id INTEGER PRIMARY KEY,
  channel TEXT NOT NULL CHECK (channel IN ('cli', 'signal')),
  address TEXT NOT NULL CHECK (length(address) BETWEEN 1 AND 256 AND instr(address, char(0)) = 0),
  role TEXT NOT NULL CHECK (role IN ('parent')),
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  UNIQUE (channel, address)
) STRICT""",
        """CREATE TABLE audit (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
  event TEXT NOT NULL CHECK (event IN ('accepted', 'handler_failed')),
  member_id INTEGER NOT NULL REFERENCES member(id)
) STRICT""",
        """CREATE TABLE audit_drop (
  hour TEXT NOT NULL,
  event TEXT NOT NULL CHECK (event IN ('dropped_unlisted', 'gate_failed')),
  n INTEGER NOT NULL CHECK (n >= 1),
  PRIMARY KEY (hour, event)
) STRICT""",
    ),
    (
        """CREATE TABLE reminder (
  id INTEGER PRIMARY KEY,
  member_id INTEGER NOT NULL REFERENCES member(id),
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
  due_at INTEGER NOT NULL CHECK (due_at BETWEEN 0 AND 253402300799),
  claimed_at INTEGER,
  done_at INTEGER,
  outcome TEXT CHECK (outcome IN ('sent', 'member_inactive')),
  CHECK ((done_at IS NULL) = (outcome IS NULL))
) STRICT""",
        "CREATE INDEX reminder_open ON reminder (due_at, id) WHERE done_at IS NULL",
    ),
    (
        """CREATE TABLE pending (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 500),
  due_at INTEGER NOT NULL CHECK (due_at BETWEEN 0 AND 253402300799),
  created_at INTEGER NOT NULL CHECK (created_at >= 0)
) STRICT""",
    ),
    (
        """CREATE TABLE member_state (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  paused_at INTEGER CHECK (paused_at IS NULL OR paused_at BETWEEN 0 AND 253402300799),
  greeted_at INTEGER CHECK (greeted_at IS NULL OR greeted_at >= 0)
) STRICT""",
    ),
    (
        """CREATE TABLE receipt (
  reminder_id INTEGER PRIMARY KEY REFERENCES reminder(id),
  kind TEXT NOT NULL CHECK (kind IN ('done', 'later')),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799)
) STRICT""",
        """CREATE TABLE nudge (
  reminder_id INTEGER PRIMARY KEY REFERENCES reminder(id),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799)
) STRICT""",
        "CREATE INDEX reminder_sent ON reminder (done_at) WHERE outcome = 'sent'",
    ),
    (  # the memory (part V3): `entry` is the head of every plan, rhythm, stock, fact and word
        """CREATE TABLE entry (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL CHECK (kind IN ('plan', 'rhythm', 'stock', 'fact', 'word')),
  status TEXT NOT NULL CHECK (status IN ('proposed', 'active', 'done', 'rejected')),
  created_by INTEGER REFERENCES member(id),
  private INTEGER NOT NULL CHECK (private IN (0, 1)),
  health INTEGER NOT NULL CHECK (health IN (0, 1)),
  created_at INTEGER NOT NULL CHECK (created_at BETWEEN 0 AND 253402300799),
  asked_again_at INTEGER CHECK (asked_again_at IS NULL OR asked_again_at BETWEEN 0 AND 253402300799),
  decided_by INTEGER REFERENCES member(id),
  decided_at INTEGER CHECK (decided_at IS NULL OR decided_at BETWEEN 0 AND 253402300799),
  finished_at INTEGER CHECK (finished_at IS NULL OR finished_at BETWEEN 0 AND 253402300799),
  replaces INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  CHECK ((status = 'proposed') = (decided_by IS NULL)),
  CHECK ((status = 'proposed') = (decided_at IS NULL)),
  CHECK ((status = 'done') = (finished_at IS NOT NULL)),
  CHECK (private = 0 OR (created_by IS NOT NULL AND kind IN ('plan', 'word')))
) STRICT""",
        """CREATE TRIGGER entry_starts_proposed BEFORE INSERT ON entry
WHEN NEW.status <> 'proposed' OR EXISTS (SELECT 1 FROM entry WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'entry must start as a new proposal'); END""",
        """CREATE TRIGGER entry_status_path BEFORE UPDATE OF status ON entry
WHEN NOT ((OLD.status = 'proposed' AND NEW.status IN ('active', 'rejected'))
  OR (OLD.status = 'active' AND NEW.status = 'done'))
BEGIN SELECT RAISE(ABORT, 'entry status path'); END""",
        """CREATE TRIGGER entry_fixed BEFORE UPDATE OF id, kind, private, created_by, created_at ON entry
BEGIN SELECT RAISE(ABORT, 'entry is fixed'); END""",
        """CREATE TRIGGER entry_health BEFORE UPDATE OF health ON entry WHEN NEW.health < OLD.health
BEGIN SELECT RAISE(ABORT, 'entry health stays'); END""",
        f"""CREATE TABLE plan (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
  kind TEXT NOT NULL CHECK (kind IN ('occasion', 'mail', 'season', 'checkup')),
  occasion TEXT NOT NULL CHECK (length(occasion) BETWEEN 1 AND 100),
  target_on TEXT NOT NULL CHECK ({_is_day("target_on")}),
  end_on TEXT CHECK (end_on IS NULL OR ({_is_day("end_on")} AND end_on >= target_on)),
  target_fixed INTEGER NOT NULL CHECK (target_fixed IN (0, 1)),
  origin TEXT NOT NULL CHECK (origin IN ('person', 'text', 'outlook', 'code')),
  about INTEGER REFERENCES entry(id) ON DELETE SET NULL,
  questions TEXT CHECK (questions IS NULL OR length(questions) BETWEEN 1 AND 3000),
  note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 500)
) STRICT""",
        f"""CREATE TABLE step (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 200),
  due_on TEXT NOT NULL CHECK ({_is_day("due_on")}),
  due_fixed INTEGER NOT NULL CHECK (due_fixed IN (0, 1)),
  owner TEXT NOT NULL CHECK (owner IN ('open', 'both', 'member')),
  member_id INTEGER REFERENCES member(id),
  status TEXT NOT NULL CHECK (status IN ('open', 'done', 'dropped')),
  CHECK ((owner = 'member') = (member_id IS NOT NULL))
) STRICT""",
        f"""CREATE TABLE rhythm (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 100),
  first_on TEXT NOT NULL CHECK ({_is_day("first_on")}),
  every INTEGER NOT NULL CHECK (every BETWEEN 1 AND 99),
  unit TEXT NOT NULL CHECK (unit IN ('week', 'month')),
  lead_days INTEGER NOT NULL CHECK (lead_days BETWEEN 0 AND 365),
  at TEXT CHECK (at IS NULL OR (octet_length(at) = 5 AND at GLOB '[0-2][0-9]:[0-5][0-9]' AND at < '24'))
) STRICT""",
        f"""CREATE TABLE stock (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  label TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 100),
  amount INTEGER NOT NULL CHECK (amount >= 0),
  counted_on TEXT NOT NULL CHECK ({_is_day("counted_on")}),
  per_day INTEGER NOT NULL CHECK (per_day >= 1),
  lead_days INTEGER NOT NULL CHECK (lead_days >= 0),
  buffer_days INTEGER NOT NULL CHECK (buffer_days >= 0)
) STRICT""",
        f"""CREATE TABLE fact (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('person', 'animal', 'place', 'institution', 'practice', 'circumstance')),
  name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND CASE kind WHEN 'circumstance' THEN 200 ELSE 100 END),
  nicknames TEXT CHECK (nicknames IS NULL OR length(nicknames) BETWEEN 1 AND 500),
  role TEXT CHECK (role IS NULL OR role IN ('child', 'parent', 'relative', 'other')),
  born_on TEXT CHECK (born_on IS NULL OR ({_is_day("born_on")})),
  foot_length_mm INTEGER CHECK (foot_length_mm IS NULL OR foot_length_mm BETWEEN 50 AND 400),
  foot_width_mm INTEGER CHECK (foot_width_mm IS NULL OR foot_width_mm BETWEEN 20 AND 200),
  shoe_size INTEGER CHECK (shoe_size IS NULL OR shoe_size BETWEEN 10 AND 60),
  measured_on TEXT CHECK (measured_on IS NULL OR ({_is_day("measured_on")})),
  CHECK ((kind = 'person') = (role IS NOT NULL)),
  CHECK (kind = 'person' OR measured_on IS NULL),
  CHECK ((measured_on IS NULL) = (foot_length_mm IS NULL AND foot_width_mm IS NULL AND shoe_size IS NULL)),
  CHECK (kind <> 'circumstance' OR (nicknames IS NULL AND born_on IS NULL))
) STRICT""",
        # the sources have no ON DELETE action: whoever deletes a source must delete the whole word entry first
        """CREATE TABLE word (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  word TEXT NOT NULL CHECK (length(word) BETWEEN 1 AND 100),
  folded TEXT NOT NULL CHECK (length(folded) >= 1),
  source_entry INTEGER REFERENCES entry(id),
  source_reminder INTEGER REFERENCES reminder(id),
  CHECK (source_entry IS NULL OR source_reminder IS NULL)
) STRICT""",
        f"""CREATE TABLE question (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  action TEXT NOT NULL CHECK (action IN ('activate', 'forget', 'done', 'move', 'drop', 'assign')),
  entry_id INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  step_id INTEGER REFERENCES step(id) ON DELETE CASCADE,
  reminder_id INTEGER REFERENCES reminder(id) ON DELETE CASCADE,
  new_due TEXT CHECK (new_due IS NULL OR ({_is_day("new_due")})),
  new_owner TEXT CHECK (new_owner IS NULL OR new_owner IN ('open', 'both', 'member')),
  new_member INTEGER REFERENCES member(id),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  CHECK ((entry_id IS NOT NULL) + (step_id IS NOT NULL) + (reminder_id IS NOT NULL) = 1),
  CHECK (CASE action WHEN 'activate' THEN entry_id IS NOT NULL WHEN 'forget' THEN step_id IS NULL
    ELSE step_id IS NOT NULL END),
  CHECK ((action = 'move') = (new_due IS NOT NULL)),
  CHECK ((action = 'assign') = (new_owner IS NOT NULL)),
  CHECK ((new_owner IS 'member') = (new_member IS NOT NULL))
) STRICT""",
        f"""CREATE TABLE notice (
  member_id INTEGER NOT NULL REFERENCES member(id),
  kind TEXT NOT NULL CHECK (kind IN ('daily', 'weekly', 'followup', 'deadline', 'rhythm')),
  item INTEGER NOT NULL CHECK (item >= 0),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  counts INTEGER NOT NULL CHECK (counts IN (0, 1)),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  PRIMARY KEY (member_id, kind, item, day),
  CHECK ((kind IN ('daily', 'weekly')) = (item = 0))
) STRICT""",
    ),
    (  # what the parents tell about the family (part V9): who is which person, and the state of the questions
        # the link hangs on the proposal and counts once that entry is active, see `person_of`
        """CREATE TABLE person_member (
  entry_id INTEGER PRIMARY KEY REFERENCES entry(id) ON DELETE CASCADE,
  member_id INTEGER NOT NULL REFERENCES member(id)
) STRICT""",
        # `proposal` has no reference: after a no moss must still know which one it was
        f"""CREATE TABLE asking (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  mode TEXT NOT NULL CHECK (mode IN ('round', 'single', 'stopped')),
  topic TEXT NOT NULL CHECK (topic IN ({_TOPICS})),
  about INTEGER REFERENCES entry(id) ON DELETE SET NULL,
  proposal INTEGER CHECK (proposal IS NULL OR proposal >= 1),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  misses INTEGER NOT NULL CHECK (misses BETWEEN 0 AND 99)
) STRICT""",
        f"""CREATE TABLE asked_topic (
  topic TEXT NOT NULL CHECK (topic IN ({_TOPICS})),
  about INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  member_id INTEGER REFERENCES member(id),
  closed TEXT CHECK (closed IS NULL OR closed IN ('answered', 'skipped', 'none')),
  asked INTEGER NOT NULL CHECK (asked BETWEEN 0 AND 99),
  left_at INTEGER NOT NULL CHECK (left_at BETWEEN 0 AND 253402300799),
  returned_at INTEGER CHECK (returned_at IS NULL OR returned_at BETWEEN 0 AND 253402300799),
  CHECK ((topic = 'self') = (member_id IS NOT NULL))
) STRICT""",
        "CREATE UNIQUE INDEX asked_topic_once ON asked_topic (topic, ifnull(about, 0), ifnull(member_id, 0))",
        # The yes to a change gives the entry a new number (`memory.activate`): what points to the old one moves along
        # before that one is deleted, and the member's former person is let go.
        """CREATE TRIGGER entry_moves_references AFTER UPDATE OF status ON entry WHEN NEW.status = 'active'
BEGIN
  UPDATE OR IGNORE person_member SET entry_id = NEW.id WHERE entry_id = OLD.replaces;
  DELETE FROM person_member WHERE entry_id <> NEW.id
    AND member_id = (SELECT member_id FROM person_member WHERE entry_id = NEW.id)
    AND (SELECT status FROM entry WHERE id = person_member.entry_id) = 'active';
  UPDATE asking SET about = NEW.id WHERE about = OLD.replaces;
  UPDATE OR IGNORE asked_topic SET about = NEW.id WHERE about = OLD.replaces;
END""",
    ),
    (  # the calendars moss may read, and what stands in them (part V11). A calendar nobody allowed has no row at all
        # `member_id`: only this parent sees it; NULL: it was allowed for both
        """CREATE TABLE calendar (
  id INTEGER PRIMARY KEY CHECK (id >= 1),
  source_id TEXT NOT NULL UNIQUE CHECK (length(source_id) BETWEEN 1 AND 1024),
  member_id INTEGER REFERENCES member(id),
  read_at INTEGER CHECK (read_at IS NULL OR read_at BETWEEN 0 AND 253402300799),
  problem TEXT CHECK (problem IS NULL OR problem IN ('login', 'unreadable'))
) STRICT""",
        f"""CREATE TABLE appointment (
  calendar_id INTEGER NOT NULL REFERENCES calendar(id) ON DELETE CASCADE,
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  last_day TEXT CHECK (last_day IS NULL OR ({_is_day("last_day")} AND last_day > day)),
  at TEXT CHECK (at IS NULL OR (octet_length(at) = 5 AND at GLOB '[0-2][0-9]:[0-5][0-9]' AND at < '24')),
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100)
) STRICT""",
    ),
    (  # the words Claude wrote itself in a text of a plan, with a space between them. They count for exactly this text
        """CREATE TABLE own_text (
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 3000),
  words TEXT NOT NULL CHECK (length(words) >= 1),
  PRIMARY KEY (entry_id, text)
) STRICT""",
    ),
    (  # what the filter hid in the request a plan was made from, as far as it stands in the plan (part filter-3)
        """CREATE TABLE hidden_value (
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (length(kind) BETWEEN 1 AND 20),
  value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 3000),
  PRIMARY KEY (entry_id, kind, value)
) STRICT""",
    ),
    (  # part W6-0: what became of a step, thoughts, journeys, closing times, and one yes for several things
        # nobody is named here: moss does not keep who did it
        f"""CREATE TABLE step_event (
  id INTEGER PRIMARY KEY,
  step_id INTEGER NOT NULL REFERENCES step(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('done', 'dropped', 'moved', 'put_off')),
  old_on TEXT NOT NULL CHECK ({_is_day("old_on")}),
  new_on TEXT CHECK (new_on IS NULL OR ({_is_day("new_on")})),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  CHECK ((kind IN ('moved', 'put_off')) = (new_on IS NOT NULL))
) STRICT""",
        "CREATE INDEX step_event_step ON step_event (step_id)",
        f"""CREATE TABLE past_value (
  entry_id INTEGER NOT NULL REFERENCES entry(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('stock', 'foot_length', 'foot_width', 'shoe')),
  value INTEGER NOT NULL CHECK (value >= 0),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  PRIMARY KEY (entry_id, kind, day, value)
) STRICT""",
        # `place`: 0 is question a) of the plan
        """CREATE TABLE settled_question (
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  place INTEGER NOT NULL CHECK (place BETWEEN 0 AND 14),
  PRIMARY KEY (entry_id, place)
) STRICT""",
        # `month`: its first day. The numbers of thoughts, absences and closures are those of `memory._next_number`
        f"""CREATE TABLE thought (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 200),
  member_id INTEGER REFERENCES member(id),
  shared INTEGER NOT NULL CHECK (shared IN (0, 1)),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  month TEXT CHECK (month IS NULL OR ({_is_day("month")} AND substr(month, 9) = '01')),
  origin TEXT NOT NULL CHECK (origin IN ('parent', 'far')),
  state TEXT NOT NULL CHECK (state IN ('offered', 'kept')),
  CHECK ((origin = 'parent') = (member_id IS NOT NULL)),
  CHECK (origin = 'parent' OR shared = 1),
  CHECK (origin = 'far' OR state = 'kept')
) STRICT""",
        f"""CREATE TABLE thought_told (
  thought_id INTEGER NOT NULL REFERENCES thought(id) ON DELETE CASCADE,
  member_id INTEGER NOT NULL REFERENCES member(id),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  PRIMARY KEY (thought_id, member_id, day)
) STRICT""",
        # `told_on`: the day on which the other parent got all of it
        f"""CREATE TABLE absence (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES member(id),
  first_on TEXT NOT NULL CHECK ({_is_day("first_on")}),
  last_on TEXT NOT NULL CHECK ({_is_day("last_on")} AND last_on >= first_on),
  note TEXT CHECK (note IS NULL OR length(note) BETWEEN 1 AND 500),
  told_on TEXT CHECK (told_on IS NULL OR ({_is_day("told_on")}))
) STRICT""",
        """CREATE TABLE step_offer (
  step_id INTEGER PRIMARY KEY REFERENCES step(id) ON DELETE CASCADE,
  member_id INTEGER NOT NULL REFERENCES member(id),
  absence_id INTEGER NOT NULL REFERENCES absence(id) ON DELETE CASCADE
) STRICT""",
        f"""CREATE TABLE closure (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
  first_on TEXT NOT NULL CHECK ({_is_day("first_on")}),
  last_on TEXT NOT NULL CHECK ({_is_day("last_on")} AND last_on >= first_on)
) STRICT""",
        # a row is never changed, only replaced: its number says that it is still the same
        f"""CREATE TABLE cover (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  closure_id INTEGER NOT NULL REFERENCES closure(id) ON DELETE CASCADE,
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  who TEXT NOT NULL CHECK (length(who) BETWEEN 1 AND 60),
  UNIQUE (closure_id, day)
) STRICT""",
        # one row for each step a rule was offered for; the same day is the same offer. The entry has its text
        f"""CREATE TABLE rule_offer (
  step_id INTEGER NOT NULL REFERENCES step(id) ON DELETE CASCADE,
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  entry_id INTEGER REFERENCES entry(id) ON DELETE SET NULL,
  accepted INTEGER NOT NULL CHECK (accepted IN (0, 1)),
  PRIMARY KEY (step_id, day)
) STRICT""",
        # `content` is NULL once the ten minutes are over: a late yes still learns that it came too late
        """CREATE TABLE gathered (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  kind TEXT NOT NULL CHECK (kind IN ('thoughts', 'later', 'away', 'care', 'forget')),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  content TEXT CHECK (content IS NULL OR length(content) BETWEEN 1 AND 100000)
) STRICT""",
        # so many days ahead were read at `read_at`; NULL: read before this column was there, so `OLD_AHEAD`
        "ALTER TABLE calendar ADD COLUMN days_ahead INTEGER "
        "CHECK (days_ahead IS NULL OR days_ahead BETWEEN 1 AND 3660)",
    ),
    (  # part W7-0: a step that waits for others, the answers of the parents, a date that has moved, a word to look for
        # `asked_on`: the day on which moss has asked whether it is done
        f"""CREATE TABLE step_wait (
  step_id INTEGER PRIMARY KEY REFERENCES step(id) ON DELETE CASCADE,
  until TEXT NOT NULL CHECK ({_is_day("until")}),
  reason TEXT CHECK (reason IS NULL OR length(reason) BETWEEN 1 AND 60),
  asked_on TEXT CHECK (asked_on IS NULL OR ({_is_day("asked_on")}))
) STRICT""",
        f"""CREATE TABLE plan_answer (
  id INTEGER PRIMARY KEY,
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  question TEXT CHECK (question IS NULL OR length(question) BETWEEN 1 AND 3000),
  answer TEXT NOT NULL CHECK (length(answer) BETWEEN 1 AND 500),
  day TEXT NOT NULL CHECK ({_is_day("day")})
) STRICT""",
        "CREATE INDEX plan_answer_entry ON plan_answer (entry_id)",
        # what this calendar says about the date of the plan, which was on `old_on`
        f"""CREATE TABLE plan_moved (
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  calendar_id INTEGER NOT NULL REFERENCES calendar(id) ON DELETE CASCADE,
  old_on TEXT NOT NULL CHECK ({_is_day("old_on")}),
  state TEXT NOT NULL CHECK (state IN ('moved', 'unclear', 'gone')),
  new_on TEXT CHECK (new_on IS NULL OR ({_is_day("new_on")})),
  PRIMARY KEY (entry_id, calendar_id),
  CHECK ((state = 'moved') = (new_on IS NOT NULL))
) STRICT""",
        "ALTER TABLE thought ADD COLUMN word TEXT CHECK (word IS NULL OR length(word) BETWEEN 1 AND 60)",
        "ALTER TABLE thought ADD COLUMN always INTEGER NOT NULL DEFAULT 0 CHECK (always IN (0, 1))",
    ),
    (  # part W8-0: what `zurück` takes back, a choice of several things, what a parent said of a date, and what one
        # parent has told moss for the other. No text of a parent in `undo`, `choice` and `report`
        # The last message of a parent that changed something: `operation` is that message. `old_*` is how it was.
        # `event_id`: the row of `step_event` that goes. `is_changed`: somebody else has changed it since. `copy_id`:
        # the reminder that was made. For `remind`, one for the other parent, it is the only target and may be gone: the
        # answer must not tell what became of it
        f"""CREATE TABLE undo (
  member_id INTEGER NOT NULL REFERENCES member(id),
  place INTEGER NOT NULL CHECK (place BETWEEN 1 AND 99),
  operation INTEGER NOT NULL CHECK (operation >= 1),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  action TEXT NOT NULL CHECK (action IN ('done', 'drop', 'move', 'assign', 'wait', 'receipt', 'later', 'remind',
    'stock', 'did', 'said')),
  step_id INTEGER REFERENCES step(id) ON DELETE CASCADE,
  reminder_id INTEGER REFERENCES reminder(id) ON DELETE CASCADE,
  entry_id INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  said_id INTEGER REFERENCES said_date(id) ON DELETE CASCADE,
  old_on TEXT CHECK (old_on IS NULL OR ({_is_day("old_on")})),
  old_fixed INTEGER CHECK (old_fixed IN (0, 1)),
  old_owner TEXT CHECK (old_owner IN ('open', 'both', 'member')),
  old_member INTEGER REFERENCES member(id),
  old_value TEXT CHECK (length(old_value) BETWEEN 1 AND 32 AND old_value NOT GLOB '*[^0-9-]*'),
  old_until TEXT CHECK (old_until IS NULL OR ({_is_day("old_until")})),
  copy_id INTEGER REFERENCES reminder(id) ON DELETE SET NULL,
  event_id INTEGER REFERENCES step_event(id) ON DELETE SET NULL,
  reported_to INTEGER REFERENCES member(id),
  is_changed INTEGER NOT NULL CHECK (is_changed IN (0, 1)),
  PRIMARY KEY (member_id, place),
  CHECK ((step_id IS NOT NULL) + (reminder_id IS NOT NULL) + (entry_id IS NOT NULL) + (said_id IS NOT NULL)
    = (action <> 'remind'))
) STRICT""",
        # `size`: so many were offered, also if one is gone since. `state` of a stock: 1 ordered, 2 there again, 3 used
        # up
        f"""CREATE TABLE choice (
  member_id INTEGER NOT NULL REFERENCES member(id),
  place INTEGER NOT NULL CHECK (place BETWEEN 1 AND size),
  size INTEGER NOT NULL CHECK (size BETWEEN 1 AND 5),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  action TEXT NOT NULL CHECK (action IN ('done', 'drop', 'move', 'wait', 'take', 'give', 'forget', 'stock', 'did')),
  step_id INTEGER REFERENCES step(id) ON DELETE CASCADE,
  reminder_id INTEGER REFERENCES reminder(id) ON DELETE CASCADE,
  entry_id INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  new_on TEXT CHECK (new_on IS NULL OR ({_is_day("new_on")})),
  new_at TEXT CHECK (new_at IS NULL OR (octet_length(new_at) = 5 AND new_at GLOB '[0-2][0-9]:[0-5][0-9]'
    AND new_at < '24')),
  state INTEGER CHECK (state BETWEEN 1 AND 3),
  PRIMARY KEY (member_id, place),
  CHECK ((step_id IS NOT NULL) + (reminder_id IS NOT NULL) + (entry_id IS NOT NULL) = 1)
) STRICT""",
        # `member_id`: who has said it. It holds until the calendar shows it (`replace_appointments`)
        f"""CREATE TABLE said_date (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  calendar_id INTEGER NOT NULL REFERENCES calendar(id) ON DELETE CASCADE,
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
  old_on TEXT NOT NULL CHECK ({_is_day("old_on")}),
  state TEXT NOT NULL CHECK (state IN ('off', 'moved')),
  new_on TEXT CHECK (new_on IS NULL OR ({_is_day("new_on")})),
  new_at TEXT CHECK (new_at IS NULL OR (octet_length(new_at) = 5 AND new_at GLOB '[0-2][0-9]:[0-5][0-9]'
    AND new_at < '24')),
  member_id INTEGER NOT NULL REFERENCES member(id),
  UNIQUE (calendar_id, title, old_on),
  CHECK ((state = 'moved') = (new_on IS NOT NULL)),
  CHECK (new_on IS NOT NULL OR new_at IS NULL)
) STRICT""",
        """CREATE TABLE report (
  for_member INTEGER NOT NULL REFERENCES member(id),
  step_id INTEGER NOT NULL REFERENCES step(id) ON DELETE CASCADE,
  by_member INTEGER NOT NULL REFERENCES member(id),
  what TEXT NOT NULL CHECK (what IN ('done', 'assigned', 'moved', 'reopened')),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  PRIMARY KEY (for_member, step_id),
  CHECK (for_member <> by_member)
) STRICT""",
        # NULL: from this person themselves
        "ALTER TABLE reminder ADD COLUMN from_member INTEGER REFERENCES member(id)",
        "ALTER TABLE pending ADD COLUMN for_member INTEGER REFERENCES member(id)",
        "ALTER TABLE absence ADD COLUMN from_member INTEGER REFERENCES member(id)",
        # as before, and a finished plan can run again: one of its steps is open after all
        "DROP TRIGGER entry_status_path",
        """CREATE TRIGGER entry_status_path BEFORE UPDATE OF status ON entry
WHEN NOT ((OLD.status = 'proposed' AND NEW.status IN ('active', 'rejected'))
  OR (OLD.status = 'active' AND NEW.status = 'done')
  OR (OLD.status = 'done' AND NEW.status = 'active' AND OLD.kind = 'plan'))
BEGIN SELECT RAISE(ABORT, 'entry status path'); END""",
    ),
    (  # part W9-0: the first two weeks with moss, the time of the morning briefing, and the sums of the pilot
        # A row is there from the first message of a parent on: `begun_at` is that message. `agreed_at`: the yes to
        # counting. `most_new` and `lead`: how much and how early moss proposes, NULL as long as nobody has said it;
        # `lead` 1 is earlier, -1 later. `summed_up_on`: the day on which this parent got the summary of both weeks
        f"""CREATE TABLE settling (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  begun_at INTEGER NOT NULL CHECK (begun_at BETWEEN 0 AND 253402300799),
  agreed_at INTEGER CHECK (agreed_at BETWEEN 0 AND 253402300799),
  most_new INTEGER CHECK (most_new IN (1, 3, 5)),
  lead INTEGER CHECK (lead IN (-1, 0, 1)),
  summed_up_on TEXT CHECK (summed_up_on IS NULL OR ({_is_day("summed_up_on")}))
) STRICT""",
        # The last question of moss about this. `sunday`: 0 for the first day and the mornings, else which Sunday.
        # `answer` of an area: who takes care of it most of the time, "turns" for now one, now the other
        """CREATE TABLE settling_question (
  member_id INTEGER NOT NULL REFERENCES member(id),
  topic TEXT NOT NULL CHECK (topic IN ('family', 'head', 'time', 'counts', 'school', 'birthdays', 'shopping',
    'household', 'animals', 'dates', 'amount', 'lead', 'missing')),
  sunday INTEGER NOT NULL DEFAULT 0 CHECK (sunday BETWEEN 0 AND 2),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  tries INTEGER NOT NULL CHECK (tries BETWEEN 1 AND 2),
  state TEXT NOT NULL CHECK (state IN ('open', 'answered', 'skipped')),
  answer TEXT,
  PRIMARY KEY (member_id, topic, sunday),
  CHECK ((topic IN ('amount', 'lead', 'missing')) = (sunday > 0)),
  CHECK (answer IS NULL OR state = 'answered'),
  CHECK (answer IS NULL OR CASE
    WHEN topic IN ('school', 'birthdays', 'shopping', 'household', 'animals', 'dates')
      THEN answer IN ('me', 'other', 'both', 'turns')
    WHEN topic = 'amount' THEN answer IN ('less', 'right', 'more')
    WHEN topic = 'lead' THEN answer IN ('earlier', 'right', 'later')
    WHEN topic = 'missing' THEN length(answer) BETWEEN 1 AND 500
    ELSE 0 END)
) STRICT""",
        # From `from_on` on, until the next row. What a parent said yes to on a day before is judged by its time
        f"""CREATE TABLE briefing_time (
  member_id INTEGER NOT NULL REFERENCES member(id),
  from_on TEXT NOT NULL CHECK ({_is_day("from_on")}),
  at TEXT NOT NULL CHECK (octet_length(at) = 5 AND at GLOB '[01][0-9]:[0-5][0-9]' AND at BETWEEN '06:00' AND '11:00'),
  PRIMARY KEY (member_id, from_on)
) STRICT""",
        # Sums of a week for both parents together. No row may ever tell of a person, a day or a message
        """CREATE TABLE pilot_count (
  week TEXT NOT NULL CHECK (octet_length(week) = 7 AND week GLOB '[0-9][0-9][0-9][0-9]-[0-5][0-9]'),
  what TEXT NOT NULL CHECK (what IN ('code', 'claude', 'nobody', 'down', 'asked', 'asked_needless', 'taken_back',
    'tokens_in', 'tokens_out', 'slow')),
  n INTEGER NOT NULL CHECK (n >= 1),
  PRIMARY KEY (week, what)
) STRICT""",
    ),
    (  # part W9-6: what has no plan yet, as this parent reads it on a morning after the week that went out for `sunday`
        f"""CREATE TABLE week_later (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  sunday TEXT NOT NULL CHECK ({_is_day("sunday")}),
  text TEXT NOT NULL CHECK (length(text) > 0)
) STRICT""",
    ),
    (  # part W9-9: a reminder its parent wants to keep ("privat: …"). It never stands in a request to Claude
        "ALTER TABLE reminder ADD COLUMN private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1))",
        "ALTER TABLE pending ADD COLUMN private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1))",
    ),
    (  # part W9-10: what a parent has noted for a plan and what waits for `fertig`. Only this parent may know of it.
        # The order is the one of the numbers. `is_asked`: moss has asked in the evening whether it shall use it
        """CREATE TABLE plan_note (
  id INTEGER PRIMARY KEY,
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  member_id INTEGER NOT NULL REFERENCES member(id),
  question TEXT CHECK (question IS NULL OR length(question) BETWEEN 1 AND 3000),
  answer TEXT NOT NULL CHECK (length(answer) BETWEEN 1 AND 5000),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  is_asked INTEGER NOT NULL DEFAULT 0 CHECK (is_asked IN (0, 1))
) STRICT""",
        "CREATE INDEX plan_note_entry ON plan_note (entry_id)",
        # an answer to a plan of both that only this parent reads; NULL: everybody who reads the plan
        "ALTER TABLE plan_answer ADD COLUMN only_member INTEGER REFERENCES member(id)",
    ),
    (  # part W9-11: which parent goes to an appointment that both read, as one of them has said. Never for Claude
        # `agreed_on`: the day it was said for; the calendar may have moved the appointment since. `who`: 'nobody' only
        # as long as `for_member` has to read that it holds no more. `for_member`: has not read it yet. `stays`: the
        # other one is with the children (1) or at home (2)
        f"""CREATE TABLE who_goes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  agreed_on TEXT NOT NULL CHECK ({_is_day("agreed_on")}),
  how TEXT NOT NULL CHECK (how IN ('go', 'bring', 'do')),
  who TEXT NOT NULL CHECK (who IN ('one', 'both', 'nobody')),
  member_id INTEGER REFERENCES member(id),
  stays INTEGER NOT NULL CHECK (stays BETWEEN 0 AND 2),
  by_member INTEGER NOT NULL REFERENCES member(id),
  for_member INTEGER REFERENCES member(id),
  UNIQUE (title, day),
  CHECK ((who = 'one') = (member_id IS NOT NULL)),
  CHECK (who = 'one' OR stays = 0),
  CHECK (for_member <> by_member)
) STRICT""",
        # both as before, with one more kind each. A check cannot be changed in place
        "ALTER TABLE undo RENAME TO undo_before",
        f"""CREATE TABLE undo (
  member_id INTEGER NOT NULL REFERENCES member(id),
  place INTEGER NOT NULL CHECK (place BETWEEN 1 AND 99),
  operation INTEGER NOT NULL CHECK (operation >= 1),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  action TEXT NOT NULL CHECK (action IN ('done', 'drop', 'move', 'assign', 'wait', 'receipt', 'later', 'remind',
    'stock', 'did', 'said', 'goes')),
  step_id INTEGER REFERENCES step(id) ON DELETE CASCADE,
  reminder_id INTEGER REFERENCES reminder(id) ON DELETE CASCADE,
  entry_id INTEGER REFERENCES entry(id) ON DELETE CASCADE,
  said_id INTEGER REFERENCES said_date(id) ON DELETE CASCADE,
  old_on TEXT CHECK (old_on IS NULL OR ({_is_day("old_on")})),
  old_fixed INTEGER CHECK (old_fixed IN (0, 1)),
  old_owner TEXT CHECK (old_owner IN ('open', 'both', 'member')),
  old_member INTEGER REFERENCES member(id),
  old_value TEXT CHECK (length(old_value) BETWEEN 1 AND 32 AND old_value NOT GLOB '*[^0-9-]*'),
  old_until TEXT CHECK (old_until IS NULL OR ({_is_day("old_until")})),
  copy_id INTEGER REFERENCES reminder(id) ON DELETE SET NULL,
  event_id INTEGER REFERENCES step_event(id) ON DELETE SET NULL,
  reported_to INTEGER REFERENCES member(id),
  is_changed INTEGER NOT NULL CHECK (is_changed IN (0, 1)),
  goes_id INTEGER REFERENCES who_goes(id) ON DELETE CASCADE,
  PRIMARY KEY (member_id, place),
  CHECK ((step_id IS NOT NULL) + (reminder_id IS NOT NULL) + (entry_id IS NOT NULL) + (said_id IS NOT NULL)
    + (goes_id IS NOT NULL) = (action <> 'remind'))
) STRICT""",
        "INSERT INTO undo SELECT *, NULL FROM undo_before",
        "DROP TABLE undo_before",
        "ALTER TABLE gathered RENAME TO gathered_before",
        """CREATE TABLE gathered (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  kind TEXT NOT NULL CHECK (kind IN ('thoughts', 'later', 'away', 'care', 'forget', 'goes')),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  content TEXT CHECK (content IS NULL OR length(content) BETWEEN 1 AND 100000)
) STRICT""",
        "INSERT INTO gathered SELECT * FROM gathered_before",
        "DROP TABLE gathered_before",
    ),
    (  # part W10-1: the order of a parent that waits until moss knows who the parents are. Only for its writer
        # `way`: as the command `plane` or `plane das`, as a sentence, or `again` with the number of a plan
        """CREATE TABLE waiting_order (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  way TEXT NOT NULL CHECK (way IN ('plane', 'letter', 'sentence', 'again')),
  text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 100000),
  private INTEGER NOT NULL CHECK (private IN (0, 1)),
  at INTEGER NOT NULL CHECK (at BETWEEN 0 AND 253402300799),
  is_reminded INTEGER NOT NULL DEFAULT 0 CHECK (is_reminded IN (0, 1))
) STRICT""",
    ),
    (  # part W10-3: what moss knows of a question of a plan beside its text. `step`: the text of the step that needs
        # the answer. `assumption`: what moss plans with if nobody answers, a guess of Claude and never an answer.
        # `asked_of`: the parent whom moss has asked by itself. `told_on`: when it has named the assumption
        f"""CREATE TABLE plan_question (
  entry_id INTEGER NOT NULL REFERENCES plan(entry_id) ON DELETE CASCADE,
  question TEXT NOT NULL CHECK (length(question) BETWEEN 1 AND 3000),
  step TEXT CHECK (step IS NULL OR length(step) BETWEEN 1 AND 200),
  assumption TEXT CHECK (assumption IS NULL OR length(assumption) BETWEEN 1 AND 200),
  asked_of INTEGER REFERENCES member(id),
  asked_on TEXT CHECK (asked_on IS NULL OR ({_is_day("asked_on")})),
  told_on TEXT CHECK (told_on IS NULL OR ({_is_day("told_on")})),
  PRIMARY KEY (entry_id, question),
  CHECK ((asked_of IS NULL) = (asked_on IS NULL))
) STRICT""",
    ),
    (  # part W12-1: moss enters an appointment in one calendar of both parents, after the yes of one of them
        # the one calendar that an operator has chosen for it. `problem`: of the last try, if it did not work
        """CREATE TABLE calendar_target (
  one INTEGER PRIMARY KEY CHECK (one = 1),
  calendar_id INTEGER NOT NULL REFERENCES calendar(id) ON DELETE CASCADE,
  problem TEXT CHECK (problem IN ('login', 'refused', 'unreadable'))
) STRICT""",
        # `event_id`: made here, so that a second try cannot make a second entry. `minutes`: without them it is a whole
        # day. `health`: its words never go to Claude, also once Google has it. `there_at`: when moss knew that Google
        # has it. `told_on`: when the one who asked for it has read that this takes longer. `tries`: that did not work
        f"""CREATE TABLE entered (
  id INTEGER PRIMARY KEY,
  calendar_id INTEGER NOT NULL REFERENCES calendar(id) ON DELETE CASCADE,
  event_id TEXT NOT NULL UNIQUE CHECK (length(event_id) BETWEEN 5 AND 1024 AND event_id NOT GLOB '*[^a-v0-9]*'),
  member_id INTEGER NOT NULL REFERENCES member(id),
  title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
  day TEXT NOT NULL CHECK ({_is_day("day")}),
  at TEXT CHECK (at IS NULL OR (octet_length(at) = 5 AND at GLOB '[0-2][0-9]:[0-5][0-9]' AND at < '24')),
  minutes INTEGER CHECK (minutes BETWEEN 1 AND 1440),
  health INTEGER NOT NULL CHECK (health IN (0, 1)),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  there_at INTEGER CHECK (there_at BETWEEN 0 AND 253402300799),
  told_on TEXT CHECK (told_on IS NULL OR ({_is_day("told_on")})),
  tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
  CHECK ((at IS NULL) = (minutes IS NULL))
) STRICT""",
        # as before, with one more kind. A check cannot be changed in place
        "ALTER TABLE gathered RENAME TO gathered_before",
        """CREATE TABLE gathered (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  kind TEXT NOT NULL CHECK (kind IN ('thoughts', 'later', 'away', 'care', 'forget', 'goes', 'enter')),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  content TEXT CHECK (content IS NULL OR length(content) BETWEEN 1 AND 100000)
) STRICT""",
        "INSERT INTO gathered SELECT * FROM gathered_before",
        "DROP TABLE gathered_before",
    ),
    (  # version 23 (part W13-2): what Claude has proposed waits for the yes like every question, as one more kind
        "ALTER TABLE gathered RENAME TO gathered_before",
        """CREATE TABLE gathered (
  member_id INTEGER PRIMARY KEY REFERENCES member(id),
  kind TEXT NOT NULL CHECK (kind IN ('thoughts', 'later', 'away', 'care', 'forget', 'goes', 'enter', 'talk')),
  asked_at INTEGER NOT NULL CHECK (asked_at BETWEEN 0 AND 253402300799),
  content TEXT CHECK (content IS NULL OR length(content) BETWEEN 1 AND 100000)
) STRICT""",
        "INSERT INTO gathered SELECT * FROM gathered_before",
        "DROP TABLE gathered_before",
    ),
)


HARDENING: Final = (  # (pragma, value to set, value read back)
    ("trusted_schema", "OFF", 0),
    ("cell_size_check", "ON", 1),
    ("secure_delete", "ON", 1),
    ("foreign_keys", "ON", 1),
    ("synchronous", "FULL", 2),
)


SCRUB_DUE: Final = "scrub_due"  # `app_meta` key: something was forgotten and its bytes may still be in the file
NO_TITLE: Final = "Termin ohne Titel"  # the title of an appointment that has none
LAST_REMINDER: Final = "reminder-last"  # `app_meta` key: the highest number there was when one was last forgotten


class StoreError(Exception):
    """str(exc) is always one of the fixed messages in this module: never a path or data."""


def _message_for(exc: sqlite3.Error) -> str:
    name = getattr(exc, "sqlite_errorname", None) or ""
    if name == "SQLITE_NOTADB":
        return "not a moss database"
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return "database busy"
    if name == "SQLITE_FULL":
        return "disk full"
    if name.startswith("SQLITE_READONLY"):
        return "database read-only"
    return "database error"


def _check_dir(directory: Path) -> None:
    try:
        st = os.stat(directory)
    except OSError:
        raise StoreError("database directory missing") from None
    if not stat.S_ISDIR(st.st_mode):
        raise StoreError("database directory missing")
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise StoreError("database directory permissions too open")


def _open_file(path: Path, create: bool) -> int:
    """Open the file once, check everything on that one descriptor, return it (caller closes)."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise StoreError("database path is a symlink") from None
        if exc.errno == errno.ENOENT and not create:
            raise StoreError("database missing") from None
        raise StoreError("database file unusable") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise StoreError("database file unusable")
        if st.st_mode & 0o7077:
            raise StoreError("database file permissions too open")
    except BaseException:
        os.close(fd)
        raise
    return fd


class InUse(StoreError):
    pass


@contextmanager
def only_moss(path: Path) -> Iterator[None]:
    """One moss for each database: holds a lock beside it, on a small file that stays there, until the block ends. The
    system frees it after a crash. Never on the database: closing that file would drop SQLite's own locks."""
    _check_dir(path.parent)
    os.close(_open_file(path, create=False))  # without a database no lock file either
    fd = _open_file(path.with_name(f"{path.name}.lock"), create=True)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InUse("Mit dieser Datenbank läuft moss schon.") from None
        yield
    finally:
        os.close(fd)


def _check_header(fd: int, path: Path) -> None:
    """Decide from the open descriptor, before SQLite touches anything, whether this may be our file.

    Ownership lives in the main file only (migration 1 commits `application_id` before WAL mode starts),
    so moss's own database always identifies itself. Anything else is refused if it has a non-empty
    sidecar, because SQLite would replay or discard that sidecar on connect and so change the file.
    """
    head = os.pread(fd, 100, 0)
    # a header shorter than 72 bytes has no bytes 68:72, so it reads as application_id 0 and is not ours
    ours = head[:16] == b"SQLite format 3\x00" and int.from_bytes(head[68:72], "big") == MOSS_APP_ID
    if not ours:
        for suffix in ("-wal", "-shm", "-journal"):
            try:
                # lstat: a symlink counts as present (its size is the length of its target, never 0)
                size = os.lstat(f"{path}{suffix}").st_size
            except OSError:
                continue
            if size > 0:
                raise StoreError("not a moss database")
        if os.fstat(fd).st_size != 0:
            raise StoreError("not a moss database")


def _check_owner(conn: sqlite3.Connection) -> int:
    """Plain reads only. Refuse a file that is not ours or not understood; return its schema version."""
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    a = conn.execute("PRAGMA application_id").fetchone()[0]
    if v < 0:
        raise StoreError("database schema invalid")
    if v > len(MIGRATIONS):
        raise StoreError("database schema is newer than this moss")
    if v == 0 and (a != 0 or conn.execute("SELECT count(*) FROM sqlite_schema").fetchone()[0] > 0):
        raise StoreError("not a moss database")
    if v > 0 and a != MOSS_APP_ID:
        raise StoreError("not a moss database")
    return v


def open_store(path: Path, *, create: bool = True) -> sqlite3.Connection:
    if sqlite3.sqlite_version_info < MIN_SQLITE:
        raise StoreError("sqlite too old")
    _check_dir(path.parent)
    fd = _open_file(path, create)
    conn: sqlite3.Connection | None = None
    try:
        _check_header(fd, path)
        conn = sqlite3.connect(path, autocommit=True, timeout=5.0)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        for name, value, expected in HARDENING:
            conn.execute(f"PRAGMA {name}={value}")
            if conn.execute(f"PRAGMA {name}").fetchone()[0] != expected:
                raise StoreError("database error")
        if conn.getconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE) is not True:
            raise StoreError("database error")
        if _check_owner(conn) == 0:
            migrate(conn)  # still in rollback-journal mode: the main file gets application_id first
        if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise StoreError("wal mode unavailable")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise StoreError("database damaged")
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise StoreError(_message_for(exc)) from exc
    except BaseException:
        if conn is not None:
            conn.close()
        raise
    finally:
        os.close(fd)
    try:
        migrate(conn)
        if scrub_is_due(conn):
            scrub(conn)  # a reader or a crash kept the last one from finishing; moss starts either way
    except sqlite3.Error as exc:
        conn.close()
        raise StoreError(_message_for(exc)) from exc
    except BaseException:
        conn.close()
        raise
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    conn.execute("BEGIN IMMEDIATE")
    try:
        v = _check_owner(conn)
        if v < len(MIGRATIONS):
            for migration in MIGRATIONS[v:]:
                for statement in migration:
                    conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise
    return len(MIGRATIONS)


def last_reminder(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (LAST_REMINDER,)).fetchone()
    return 0 if row is None else int(row[0])


def scrub_is_due(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM app_meta WHERE key = ?", (SCRUB_DUE,)).fetchone() is not None


def scrub(conn: sqlite3.Connection) -> bool:
    """Remove deleted content from the files. True when none is left; else the next `open_store` tries again.

    `secure_delete` alone is not enough: pages that SQLite rebalanced keep old copies. `VACUUM` writes every page anew
    (its working copy stays in memory), the checkpoint puts them into the main file and empties the WAL.

    Another process may forget something meanwhile. `memory.forget` draws a new value for the mark each time, and only
    the mark read before the `VACUUM` is removed: another one stays until its own bytes are gone.
    """
    try:
        mark = conn.execute("SELECT value FROM app_meta WHERE key = ?", (SCRUB_DUE,)).fetchone()
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("VACUUM")
        if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
            if mark is not None:
                conn.execute("DELETE FROM app_meta WHERE key = ? AND value = ?", (SCRUB_DUE, mark[0]))
            if not scrub_is_due(conn):
                return True
            reason = "newer mark"
        else:
            reason = "busy"
    except sqlite3.Error as exc:
        reason = type(exc).__name__
    log.warning("scrub incomplete, next start repeats it: %s", reason)
    return False


# ---- who is which person, and the state of the questions (part V9) -----------------------------------------------

type Topic = Literal[
    "self",
    "partner",
    "children",
    "institutions",
    "animals",
    "address",
    "paper",
    "birthday",
    "shoe",
    "food",
    "relatives",
    "circumstances",
]


@dataclass(frozen=True)
class Asking:
    """The last question of moss to one member. Numbers and fixed words only, so `repr` may show it.

    `mode`: part of a round, a single question, or stopped (then only `asked_at` still counts). `about`: the person or
    animal; None for a question about the family and for one whose entry is gone. `proposal`: what the answer became.
    While moss waits for the yes to it and the question is about the family, `about` is the entry that comes after a no.
    """

    mode: Literal["round", "single", "stopped"]
    topic: Topic
    about: int | None
    proposal: int | None
    asked_at: int
    misses: int


@dataclass(frozen=True)
class TopicState:
    """How far a question is. `member_id` only for `self`, the one question that each parent gets."""

    topic: Topic
    about: int | None
    member_id: int | None
    closed: Literal["answered", "skipped", "none"] | None
    asked: int
    left_at: int
    returned_at: int | None


def person_of(conn: sqlite3.Connection, member_id: int) -> int | None:
    """The number of the member's own person, only once a parent has said yes to it."""
    row = conn.execute(
        "SELECT p.entry_id FROM person_member p JOIN entry e ON e.id = p.entry_id "
        "WHERE p.member_id = ? AND e.status = 'active'",
        (member_id,),
    ).fetchone()
    return None if row is None else row[0]


def member_of(conn: sqlite3.Connection, entry_id: int) -> int | None:
    """Whose person the entry is, or would become with the yes."""
    row = conn.execute(
        "SELECT member_id FROM person_member WHERE entry_id IN (:id, (SELECT replaces FROM entry WHERE id = :id))",
        {"id": entry_id},
    ).fetchone()
    return None if row is None else row[0]


def link_person(conn: sqlite3.Connection, member_id: int, entry_id: int) -> bool:
    """Tie a proposed parent to the member. False, and nothing tied, for anything else and for the other's person."""
    conn.execute(
        "INSERT INTO person_member (entry_id, member_id) SELECT e.id, :member FROM entry e "
        "JOIN fact f ON f.entry_id = e.id WHERE e.id = :id AND e.status = 'proposed' AND f.role = 'parent' "
        "AND NOT EXISTS (SELECT 1 FROM person_member WHERE entry_id IN (e.id, e.replaces) AND member_id <> :member) "
        "ON CONFLICT (entry_id) DO NOTHING",
        {"member": member_id, "id": entry_id},
    )
    row = conn.execute("SELECT member_id FROM person_member WHERE entry_id = ?", (entry_id,)).fetchone()
    return row == (member_id,)


def carry_over(conn: sqlite3.Connection, old: int, change: Callable[[], int]) -> int:
    """Run `change` (a `memory.propose_change` of `old`) and return the new number. All of it or nothing.

    Changing an open proposal deletes it at once, and with it every reference: they are read before and written again
    for the new number. An active entry stays until the yes, and then the trigger of migration 8 does the same.
    """
    own = not conn.in_transaction
    conn.execute("BEGIN IMMEDIATE" if own else "SAVEPOINT carry_over")
    try:
        links = conn.execute("SELECT member_id FROM person_member WHERE entry_id = ?", (old,)).fetchall()
        about = conn.execute("SELECT member_id FROM asking WHERE about = ?", (old,)).fetchall()
        states = [s for s in topic_states(conn) if s.about == old]
        new = change()
        if conn.execute("SELECT 1 FROM entry WHERE id = ?", (old,)).fetchone() is None:
            conn.executemany(
                "INSERT INTO person_member (entry_id, member_id) VALUES (?, ?)", [(new, m) for (m,) in links]
            )
            conn.executemany("UPDATE asking SET about = ? WHERE member_id = ?", [(new, m) for (m,) in about])
            conn.execute("UPDATE asking SET proposal = ? WHERE proposal = ?", (new, old))
            for state in states:
                set_topic_state(conn, replace(state, about=new))
        conn.execute("COMMIT" if own else "RELEASE carry_over")
    except BaseException:
        if conn.in_transaction:  # after some errors (a full disk) SQLite has already undone everything itself
            conn.execute("ROLLBACK" if own else "ROLLBACK TO carry_over")
            if not own:
                conn.execute("RELEASE carry_over")
        raise
    return new


def asking(conn: sqlite3.Connection, member_id: int) -> Asking | None:
    row = conn.execute(
        "SELECT mode, topic, about, proposal, asked_at, misses FROM asking WHERE member_id = ?", (member_id,)
    ).fetchone()
    return None if row is None else Asking(*row)


def asking_others(conn: sqlite3.Connection, member_id: int) -> tuple[Asking, ...]:
    """The last question to everybody else."""
    rows = conn.execute(
        "SELECT mode, topic, about, proposal, asked_at, misses FROM asking WHERE member_id <> ?", (member_id,)
    )
    return tuple(Asking(*row) for row in rows)


def set_asking(conn: sqlite3.Connection, member_id: int, state: Asking) -> None:
    conn.execute(
        "INSERT INTO asking (member_id, mode, topic, about, proposal, asked_at, misses) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (member_id) DO UPDATE SET mode = excluded.mode, topic = excluded.topic, about = excluded.about, "
        "proposal = excluded.proposal, asked_at = excluded.asked_at, misses = excluded.misses",
        (member_id, *astuple(state)),
    )


def topic_states(conn: sqlite3.Connection) -> tuple[TopicState, ...]:
    rows = conn.execute(
        "SELECT topic, about, member_id, closed, asked, left_at, returned_at FROM asked_topic ORDER BY rowid"
    )
    return tuple(TopicState(*row) for row in rows)


def set_topic_state(conn: sqlite3.Connection, state: TopicState) -> None:
    """One row for each question: the same topic about the same entry, and `self` for each parent."""
    conn.execute(
        "INSERT INTO asked_topic (topic, about, member_id, closed, asked, left_at, returned_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (topic, ifnull(about, 0), ifnull(member_id, 0)) DO UPDATE SET "
        "closed = excluded.closed, asked = excluded.asked, left_at = excluded.left_at, "
        "returned_at = excluded.returned_at",
        astuple(state),
    )


# ---- the calendars (part V11) ------------------------------------------------------------------------------------

type AppointmentRow = tuple[str, str | None, str | None, str]  # day, last day if it is another one, time, title


CALENDAR_BACK: Final = timedelta(days=183)  # what is read of a calendar, seen from the day of the reading
CALENDAR_AHEAD: Final = timedelta(days=548)
OLD_AHEAD: Final = timedelta(weeks=8)  # what was read before part W6-0


@dataclass(frozen=True, repr=False)
class Calendar:
    """One that moss may read. `source_id` is often an e-mail address: it belongs in no log and no output."""

    id: int
    source_id: str
    member_id: int | None  # None: for both
    read_at: int | None  # the last time that worked
    problem: Literal["login", "unreadable"] | None  # of the last time, if it did not work
    days_ahead: int | None = None  # read at `read_at`

    @property
    def ahead(self) -> timedelta:
        return OLD_AHEAD if self.days_ahead is None else timedelta(days=self.days_ahead)


@contextmanager
def _writing(conn: sqlite3.Connection) -> Iterator[None]:
    """All of it or nothing."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # after some errors (a full disk) SQLite has already undone everything itself
            conn.execute("ROLLBACK")
        raise


def _mark_scrub(conn: sqlite3.Connection) -> None:
    """In the transaction that deletes, with a new value every time: see `scrub`."""
    conn.execute(
        "INSERT INTO app_meta (key, value) VALUES (?, CAST(abs(random() / 2) AS TEXT)) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (SCRUB_DUE,),
    )


def calendars(conn: sqlite3.Connection) -> tuple[Calendar, ...]:
    rows = conn.execute("SELECT id, source_id, member_id, read_at, problem, days_ahead FROM calendar ORDER BY id")
    return tuple(Calendar(*row) for row in rows)


def allow_calendar(conn: sqlite3.Connection, number: int, source_id: str, member_id: int | None) -> None:
    """From now on moss reads it. One that is allowed already keeps its number and changes only who sees it."""
    with _writing(conn):
        was = conn.execute("SELECT member_id FROM calendar WHERE source_id = ?", (source_id,)).fetchone()
        if was is not None and was[0] != member_id and conn.execute("DELETE FROM week_later").rowcount:
            _mark_scrub(conn)  # it may name an appointment that one of them does not see any more
        conn.execute(
            "INSERT INTO calendar (id, source_id, member_id) VALUES (?, ?, ?) "
            "ON CONFLICT (source_id) DO UPDATE SET member_id = excluded.member_id",
            (number, source_id, member_id),
        )


def forget_calendar(conn: sqlite3.Connection, number: int) -> bool:
    """Delete it with all its appointments, also from the bytes of the file. False: there is none."""
    with _writing(conn):
        if conn.execute("DELETE FROM calendar WHERE id = ?", (number,)).rowcount == 0:
            return False
        conn.execute("DELETE FROM week_later")  # it may name an appointment of this calendar
        _drop_goes(conn)
        _forget_told(conn)
        _mark_scrub(conn)
    scrub(conn)
    return True


def _forget_told(conn: sqlite3.Connection) -> None:
    """What was told of entries that take several days, for both parents: a note does not say which calendar it is from.
    At worst a holiday that still runs is told a second time."""
    conn.execute("DELETE FROM app_meta WHERE key GLOB 'told-*'")


def replace_appointments(
    conn: sqlite3.Connection,
    calendar: Calendar,
    found: Collection[AppointmentRow],
    now: int,
    compare: Callable[[Collection[AppointmentRow], Collection[AppointmentRow]], object] | None = None,
) -> None:
    """What was read takes the place of everything that was there. Nothing happens if it was forgotten meanwhile.

    `compare` gets the old and the new rows in the same transaction, once the new ones are stored. If it fails, only
    what it did is undone, what this calendar has said about moved dates goes, and the log gets the type of the error.
    What moss has entered and this reading, begun at `now`, could not find there yet stays beside it.
    """
    with _writing(conn):
        # the number alone is not enough: after a `--forget` another calendar may have it, for another reader
        done = conn.execute(
            "UPDATE calendar SET read_at = ?, days_ahead = ?, problem = NULL WHERE id = ? AND source_id = ?",
            (now, CALENDAR_AHEAD.days, calendar.id, calendar.source_id),
        )
        if done.rowcount == 0:
            return
        old = conn.execute("SELECT day, last_day, at, title FROM appointment WHERE calendar_id = ?", (calendar.id,))
        before = old.fetchall()
        found = dict.fromkeys((*found, *_not_there_yet(conn, calendar.id, now)))
        gone, both_knew = set(before) - set(found), goes_dates(conn)
        conn.execute("DELETE FROM appointment WHERE calendar_id = ?", (calendar.id,))
        conn.executemany(
            "INSERT INTO appointment (calendar_id, day, last_day, at, title) VALUES (?, ?, ?, ?, ?)",
            [(calendar.id, *row) for row in found],
        )
        has_caught_up = _drop_said(conn, calendar.id, now)
        has_caught_up |= _follow_goes(conn, calendar, both_knew, now)
        if compare is not None:
            conn.execute("SAVEPOINT compare")
            try:
                compare(before, tuple(found))
            except Exception as exc:
                if not conn.in_transaction:  # SQLite has undone everything itself: there are no new rows either
                    raise
                log.warning("appointments not compared: %s", type(exc).__name__)
                conn.execute("ROLLBACK TO compare")
                # the next run cannot see what this one missed: an older day must not count for the new one
                conn.execute("DELETE FROM plan_moved WHERE calendar_id = ?", (calendar.id,))
            conn.execute("RELEASE compare")
        if gone or has_caught_up:
            _mark_scrub(conn)
    if gone or has_caught_up:
        scrub(conn)


SAID_DAYS: Final = timedelta(days=7)  # and so long `chat_over` asks about a plan that is over


def _drop_said(conn: sqlite3.Connection, calendar_id: int, now: int) -> bool:
    """What a parent has said of a date of this calendar, once the date is gone from its old day, or `SAID_DAYS` after
    the later one of the two: so long moss would ask what is left of a plan of that day, and must know better."""
    today = datetime.fromtimestamp(now, TZ).date()
    gone = conn.execute(
        "DELETE FROM said_date WHERE calendar_id = ? AND (max(old_on, ifnull(new_on, old_on)) < ? "
        "OR old_on >= ? AND NOT EXISTS "
        "(SELECT 1 FROM appointment a WHERE a.calendar_id = said_date.calendar_id AND a.title = said_date.title "
        "AND a.day = said_date.old_on))",
        (calendar_id, (today - SAID_DAYS).isoformat(), today.isoformat()),
    )
    return gone.rowcount > 0


def goes_dates(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    """(day, title) of all appointments beside which `who_goes` may stand: both parents read them. One that a parent has
    said to be moved counts by its old day, also when the calendar does not show that day any more."""
    moved = conn.execute(
        "SELECT d.old_on, d.title FROM said_date d JOIN calendar c ON c.id = d.calendar_id "
        "WHERE c.member_id IS NULL AND d.new_on IS NOT NULL"
    )
    return {row[::3] for row in shared_appointments(conn, "", "9999-12-31")} | set(moved.fetchall())


def _drop_goes(conn: sqlite3.Connection) -> None:
    """After a calendar has gone: also beside a copy that only one parent reads."""
    there = goes_dates(conn)
    for number, *one in conn.execute("SELECT id, day, title FROM who_goes").fetchall():
        if tuple(one) not in there:
            conn.execute("DELETE FROM who_goes WHERE id = ?", (number,))


def _follow_goes(conn: sqlite3.Connection, calendar: Calendar, before: Collection[tuple[str, str]], now: int) -> bool:
    """Who goes stays beside an appointment that has moved: to the one day on which both parents read its title since
    this reading. In a series it has to come before the next date that was there `before`: the calendar shows a new last
    one every week. What is over goes, and what they do not both read any more. True if a text is gone."""
    today, has_gone = datetime.fromtimestamp(now, TZ).date().isoformat(), False
    there = {row[::3] for row in shared_appointments(conn, today, "9999-12-31")}
    said = {
        (day, title): new_on
        for day, title, new_on in conn.execute(
            "SELECT d.old_on, d.title, d.new_on FROM said_date d JOIN calendar c ON c.id = d.calendar_id "
            "WHERE c.member_id IS NULL AND d.new_on >= ?",
            (today,),
        )
    }
    for number, title, day in conn.execute("SELECT id, title, day FROM who_goes").fetchall():
        new_on = said.get((day, title))
        if day >= today:
            if (day, title) in there:
                continue
            coming = {one for one, name in there if name == title}
            next_ = min((one for one in coming if one > day and (one, title) in before), default="9999-12-31")
            days = {one for one in coming if (one, title) not in before and one < next_}
        elif new_on is not None and (new_on, title) not in there:
            continue  # the calendar has only the old day, and that is over
        else:
            days = set() if new_on is None else {new_on}
        if len(days) == 1:
            moved = conn.execute("UPDATE OR IGNORE who_goes SET day = ? WHERE id = ?", (*days, number))
            if moved.rowcount:
                continue
        if day >= today and calendar.member_id is not None:
            copy = conn.execute("SELECT 1 FROM appointment WHERE title = ? AND day = ?", (title, day)).fetchone()
            if copy is not None:
                continue  # each parent has it in a calendar of their own, and the other one is read next
        conn.execute("DELETE FROM who_goes WHERE id = ?", (number,))
        has_gone = True
    return has_gone


def drop_appointments_of_inactive(conn: sqlite3.Connection) -> None:
    """What is stored from the own calendar of a parent who is no longer active. The calendar itself stays allowed."""
    with _writing(conn):
        conn.execute(
            "DELETE FROM plan_moved WHERE calendar_id IN "
            "(SELECT c.id FROM calendar c JOIN member m ON m.id = c.member_id WHERE m.active = 0)"
        )
        gone = conn.execute(
            "DELETE FROM appointment WHERE calendar_id IN "
            "(SELECT c.id FROM calendar c JOIN member m ON m.id = c.member_id WHERE m.active = 0)"
        ).rowcount
        gone += conn.execute(
            "DELETE FROM said_date WHERE calendar_id IN "
            "(SELECT c.id FROM calendar c JOIN member m ON m.id = c.member_id WHERE m.active = 0)"
        ).rowcount
        if gone:
            _drop_goes(conn)
            _forget_told(conn)
            _mark_scrub(conn)
    if gone:
        scrub(conn)


def set_calendar_problem(conn: sqlite3.Connection, calendar: Calendar, problem: Literal["login", "unreadable"]) -> None:
    """It could not be read. What was read before stays."""
    conn.execute(
        "UPDATE calendar SET problem = ? WHERE id = ? AND source_id = ?", (problem, calendar.id, calendar.source_id)
    )


def appointments(conn: sqlite3.Connection, member_id: int, first: str, last: str) -> tuple[AppointmentRow, ...]:
    """What this person may see of these days, also what began before them. Each one once."""
    rows = conn.execute(
        "SELECT DISTINCT a.day, a.last_day, a.at, a.title FROM appointment a JOIN calendar c ON c.id = a.calendar_id "
        "WHERE a.day <= :last AND ifnull(a.last_day, a.day) >= :first "
        "AND (c.member_id IS NULL OR c.member_id = :member) "
        "ORDER BY a.day, a.at, a.title, a.last_day",
        {"first": first, "last": last, "member": member_id},
    )
    return tuple(rows.fetchall())


def shared_appointments(conn: sqlite3.Connection, first: str, last: str) -> tuple[AppointmentRow, ...]:
    """What both parents know of: in a calendar for both, or the same in the own calendars of two active parents.

    Only this may go to Claude or become a proposal for both. That everybody active sees it is not enough: while only
    one parent is active, that would be this parent's own calendar.
    """
    rows = conn.execute(
        "SELECT a.day, a.last_day, a.at, a.title FROM appointment a JOIN calendar c ON c.id = a.calendar_id "
        "LEFT JOIN member m ON m.id = c.member_id "
        "WHERE a.day <= :last AND ifnull(a.last_day, a.day) >= :first "
        "AND (c.member_id IS NULL OR m.active = 1) "
        "GROUP BY a.day, a.last_day, a.at, a.title "
        "HAVING max(c.member_id IS NULL) = 1 OR count(DISTINCT c.member_id) >= 2 "
        "ORDER BY a.day, a.at, a.title, a.last_day",
        {"first": first, "last": last},
    )
    return tuple(rows.fetchall())


# ---- what moss enters itself (part W12-1) ------------------------------------------------------------------------
# From the yes on an entry is an appointment like every other one, so it stands in `appointment` too. A reading of its
# calendar takes the place of that row, as soon as Google has it.


@dataclass(frozen=True, repr=False)
class Entered:
    """One that a parent has said yes to and that waits for Google. `minutes`: None with `at`, a whole day."""

    id: int
    calendar_id: int
    event_id: str
    title: str
    day: str
    at: str | None
    minutes: int | None


type TargetProblem = Literal["login", "refused", "unreadable"]


def target_calendar(conn: sqlite3.Connection) -> Calendar | None:
    """The one calendar moss may enter something in: chosen by an operator, and still for both parents."""
    row = conn.execute("SELECT calendar_id FROM calendar_target").fetchone()
    return next((one for one in calendars(conn) if row == (one.id,) and one.member_id is None), None)


def set_target(conn: sqlite3.Connection, number: int) -> bool:
    """False: it is not for both parents, or something still waits for another calendar and could end up in both."""
    with _writing(conn):
        is_shared = conn.execute("SELECT 1 FROM calendar WHERE id = ? AND member_id IS NULL", (number,)).fetchone()
        if is_shared is None or any(one.calendar_id != number for one in waiting_entries(conn)):
            return False
        conn.execute("INSERT OR REPLACE INTO calendar_target (one, calendar_id) VALUES (1, ?)", (number,))
    return True


def target_problem(conn: sqlite3.Connection) -> TargetProblem | None:
    """Why the last try to enter something did not work."""
    row = conn.execute("SELECT problem FROM calendar_target").fetchone()
    return None if row is None else row[0]


def set_target_problem(conn: sqlite3.Connection, problem: TargetProblem | None) -> None:
    conn.execute("UPDATE calendar_target SET problem = ?", (problem,))


def enter_appointment(
    conn: sqlite3.Connection,
    member_id: int,
    row: AppointmentRow,
    minutes: int | None,
    now: int,
    *,
    health: bool,
) -> bool:
    """After the yes, in the transaction of the caller. False: there is no calendar for it any more."""
    if (calendar := target_calendar(conn)) is None:
        return False
    day, _, at, title = row
    conn.execute(
        "INSERT INTO entered (calendar_id, event_id, member_id, title, day, at, minutes, health, asked_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (calendar.id, f"moss{secrets.token_hex(16)}", member_id, title, day, at, minutes, health, now),
    )
    conn.execute(
        "INSERT INTO appointment (calendar_id, day, last_day, at, title) VALUES (?, ?, ?, ?, ?)", (calendar.id, *row)
    )
    return True


def waiting_entries(conn: sqlite3.Connection) -> tuple[Entered, ...]:
    rows = conn.execute(
        "SELECT id, calendar_id, event_id, title, day, at, minutes FROM entered WHERE there_at IS NULL "
        "ORDER BY tries, id"  # one that Google never takes does not keep the others back
    )
    return tuple(Entered(*row) for row in rows)


def set_there(conn: sqlite3.Connection, number: int, now: int) -> None:
    conn.execute("UPDATE entered SET there_at = ? WHERE id = ?", (now, number))


def note_try(conn: sqlite3.Connection, number: int) -> None:
    conn.execute("UPDATE entered SET tries = tries + 1 WHERE id = ?", (number,))


def _not_there_yet(conn: sqlite3.Connection, calendar_id: int, read_from: int) -> list[AppointmentRow]:
    """Also those on a day so far away that no reading fetches it yet: only here moss knows of them."""
    last = (datetime.fromtimestamp(read_from, TZ).date() + CALENDAR_AHEAD).isoformat()
    rows = conn.execute(
        "SELECT day, NULL, at, title FROM entered WHERE calendar_id = ? AND (ifnull(there_at, ?) >= ? OR day > ?)",
        (calendar_id, read_from, read_from, last),
    )
    return rows.fetchall()


def late_entries(conn: sqlite3.Connection, member_id: int, before: int) -> tuple[Entered, ...]:
    """What this parent has said yes to before that time, and Google still does not have. Each is told once."""
    late = conn.execute(
        "SELECT id FROM entered WHERE member_id = ? AND asked_at <= ? AND there_at IS NULL AND told_on IS NULL",
        (member_id, before),
    ).fetchall()
    return tuple(one for one in waiting_entries(conn) if (one.id,) in late)


def set_late_told(conn: sqlite3.Connection, numbers: Collection[int], today: str) -> None:
    conn.executemany("UPDATE entered SET told_on = ? WHERE id = ?", [(today, number) for number in numbers])


def titles_that_stay(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Of the entries that stay on this device, also of those that Google has: no word of them goes to Claude."""
    return tuple(title for (title,) in conn.execute("SELECT DISTINCT title FROM entered WHERE health = 1"))


def drop_old_entries(conn: sqlite3.Connection, now: int) -> None:
    """Those of a day that no reading fetches any more: their appointment is gone, so nothing needs their mark."""
    first = (datetime.fromtimestamp(now, TZ).date() - CALENDAR_BACK).isoformat()
    if conn.execute("SELECT 1 FROM entered WHERE there_at IS NOT NULL AND day < ?", (first,)).fetchone() is None:
        return
    with _writing(conn):
        conn.execute("DELETE FROM entered WHERE there_at IS NOT NULL AND day < ?", (first,))
        _mark_scrub(conn)
    scrub(conn)
