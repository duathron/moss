"""A message that reached moss late (part V12, D8): what stands above the answer, or instead of one.

What counts is when the server of the messenger got it, never the clock of the phone.
"""

from datetime import datetime, timedelta
from typing import Final

from moss.scheduler import TZ

LATE_AFTER: Final = timedelta(minutes=5)
ABOVE: Final = "Zu deiner Nachricht {when}:\n"
OTHER_DAY: Final = "Deine Nachricht {when} kam erst jetzt an. Gilt sie noch, schick sie bitte neu."


def _when(sent: datetime, now: datetime) -> str:
    if sent.date() == now.date():
        return f"von {sent:%H:%M}"
    if sent.date() == now.date() - timedelta(days=1):
        return f"von gestern, {sent:%H:%M}"
    return f"vom {sent:%d.%m.}, {sent:%H:%M}"


def above(sent_at: int, now: datetime) -> str:
    """The first line of the answer to a late message, or nothing."""
    sent = datetime.fromtimestamp(sent_at, TZ)
    return ABOVE.format(when=_when(sent, now)) if now - sent > LATE_AFTER else ""


def other_day(sent_at: int, now: datetime) -> str | None:
    """The answer to a message of another day, which is not carried out: its "morgen" would be the wrong day."""
    sent = datetime.fromtimestamp(sent_at, TZ)
    return None if sent.date() == now.date() else OTHER_DAY.format(when=_when(sent, now))
