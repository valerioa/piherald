"""Local sleep window. No network and no clock sync: the device clock decides."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

# A touch on the dark screen leaves it on this long, then sleep resumes.
PEEK_MINUTES = 5

_HELP = 'sleeptime must look like "10:20PM to 5:05AM" or "22:00 to 06:42".'
_SPAN = re.compile(r"(.+?)\s+to\s+(.+)", re.IGNORECASE)
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?")


@dataclass(frozen=True)
class SleepWindow:
    """Minutes from midnight. ``start`` is inclusive and ``end`` is exclusive."""

    start: int
    end: int
    text: str


def parse_sleeptime(value: object) -> SleepWindow | None:
    """Parse one range. ``None`` and an empty value mean the screen stays on."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(_HELP)
    text = " ".join(value.split())
    if not text:
        return None
    found = _SPAN.fullmatch(text)
    if found is None:
        raise ValueError(_HELP)
    try:
        start = _minutes(found.group(1))
        end = _minutes(found.group(2))
    except ValueError:
        raise ValueError(f"sleeptime has an invalid time. {_HELP}") from None
    if start == end:
        raise ValueError("sleeptime start and end are the same.")
    return SleepWindow(start, end, text)


def in_sleep(window: SleepWindow | None, moment: datetime) -> bool:
    """True from the start minute through the minute before the end.

    A window that passes midnight, such as 10:20PM to 5:05AM, covers the
    evening and the following early morning.
    """
    if window is None:
        return False
    minutes = moment.hour * 60 + moment.minute
    if window.start < window.end:
        return window.start <= minutes < window.end
    return minutes >= window.start or minutes < window.end


def touch_during_sleep(
    window: SleepWindow | None,
    moment: datetime,
    *,
    asleep: bool,
    peek_until: datetime | None,
) -> datetime | None:
    """Deadline for a visit started by a touch, or None to ignore the touch.

    A dark screen turns on for :data:`PEEK_MINUTES`. Another touch during
    that visit starts the same interval over. A touch outside the sleep
    window is left to the cards.
    """
    if not in_sleep(window, moment):
        return None
    visiting = peek_until is not None and moment < peek_until
    if asleep or visiting:
        return moment + timedelta(minutes=PEEK_MINUTES)
    return None


def sleep_action(
    *,
    in_window: bool,
    asleep: bool,
    peek_until: datetime | None,
    moment: datetime,
) -> str:
    """What the clock should do: ``hold``, ``sleep``, ``wake``, or ``stay``.

    ``hold`` means a touch-visit is still running, so the screen stays on
    even though the sleep window has not ended.
    """
    if peek_until is not None and moment < peek_until:
        return "hold"
    if in_window and not asleep:
        return "sleep"
    if not in_window and asleep:
        return "wake"
    return "stay"


def next_change(window: SleepWindow | None, moment: datetime) -> datetime | None:
    """The next minute where :func:`in_sleep` flips."""
    if window is None:
        return None
    target = window.end if in_sleep(window, moment) else window.start
    candidate = moment.replace(
        hour=target // 60,
        minute=target % 60,
        second=0,
        microsecond=0,
    )
    if candidate <= moment:
        candidate += timedelta(days=1)
    return candidate


def _minutes(text: str) -> int:
    found = _CLOCK.fullmatch(text.strip())
    if found is None:
        raise ValueError(text)
    hour = int(found.group(1))
    minute = int(found.group(2))
    suffix = found.group(3)
    if not 0 <= minute <= 59:
        raise ValueError(text)
    if suffix:
        if not 1 <= hour <= 12:
            raise ValueError(text)
        if suffix.lower() == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = hour if hour == 12 else hour + 12
    elif not 0 <= hour <= 23:
        raise ValueError(text)
    return hour * 60 + minute
