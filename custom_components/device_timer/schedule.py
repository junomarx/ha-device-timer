"""Schedule windows: parsing, concrete times, randomisation, on/off edges.

Text examples (English or German):

    8-16 daily                 8:00-10:00 14:00-16:00
    8-10 14-16 mo-fr; sa 10-12 sunset-23:00
    sunset-30m - 23:30 weekends 22:00-06:00          (crosses midnight)
    von 7 bis 9 uhr werktags   cancel / leer

Groups are separated by ';' or ','. Days in a group apply to the windows of
that group; a group without days runs daily. A group with only days (as in
'mo, mi 8-10') hands its days on to the next group.

No Home Assistant imports except through the `resolve_sun` callback, so the
logic is unit-testable.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import random
import re
from typing import Any

from .const import REPEAT_DAYS, REPEAT_ONCE
from .parser import (
    _CANCEL_WORDS,
    _DAY_RANGE_RE,
    _DAY_RE,
    _DAY_WORDS,
    _REPEAT_WORDS,
    _SUN_MAP,
    ParseError,
    _parse_duration_run,
)

RANDOM_OFF = "off"
RANDOM_SHIFT_15 = "shift_15"
RANDOM_SHIFT_30 = "shift_30"
RANDOM_SHIFT_60 = "shift_60"
RANDOM_SIMULATE = "simulate"
RANDOM_MODES = [
    RANDOM_OFF,
    RANDOM_SHIFT_15,
    RANDOM_SHIFT_30,
    RANDOM_SHIFT_60,
    RANDOM_SIMULATE,
]
_SHIFT_MINUTES = {RANDOM_SHIFT_15: 15, RANDOM_SHIFT_30: 30, RANDOM_SHIFT_60: 60}

MIN_WINDOW = timedelta(minutes=5)

Window = tuple[datetime, datetime]
Point = dict[str, Any]  # {"t": "clock", "clock": "HH:MM[:SS]"} | {"t": "sun", ...}
WindowSpec = dict[str, Any]  # {"days": [0..6], "start": Point, "end": Point}

_SUN_WORD = r"(?:sunrise|sunset|sonnenaufgang|sonnenuntergang)"
_OFF_UNIT = (
    r"(?:h|hr|hrs|hour|hours|std|stunde|stunden|m|min|mins|minute|minutes|minuten)"
    r"(?![a-zäöüß])"
)
_SUN_POINT = rf"{_SUN_WORD}(?:\s*[+-]\s*(?:\d+(?:[.,]\d+)?\s*{_OFF_UNIT}\s*)+)?"
_CLOCK_POINT = r"\d{1,2}(?:[:.]\d{2})?(?:\s*(?:am|pm|uhr))?"
_POINT = rf"(?:{_SUN_POINT}|{_CLOCK_POINT})"
_WINDOW_RE = re.compile(
    rf"(?:\b(?:von|from)\s+)?(?P<a>{_POINT})\s*(?:-|to\b|bis\b)\s*(?P<b>{_POINT})"
)
_FILLER = {"and", "und", "um", "uhr", "at", "von", "from", "bis", "to", "every",
           "each", "jeden", "-", "on", "am"}


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def _parse_point(text: str) -> Point:
    text = text.strip()
    if m := re.match(rf"({_SUN_WORD})(.*)$", text):
        rest = m.group(2).strip()
        offset = 0
        if rest:
            sign = -1 if rest[0] == "-" else 1
            offset = sign * int(_parse_duration_run(rest[1:]).total_seconds())
        return {"t": "sun", "event": _SUN_MAP[m.group(1)], "offset": offset}
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|uhr)?", text)
    if not m:
        raise ParseError("invalid_clock", value=text)
    hour, minute, sfx = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if sfx in ("am", "pm"):
        if not 1 <= hour <= 12:
            raise ParseError("invalid_clock", value=text)
        hour = hour % 12 + (12 if sfx == "pm" else 0)
    if hour == 24 and minute == 0:
        return {"t": "clock", "clock": "24:00"}
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ParseError("invalid_clock", value=text)
    return {"t": "clock", "clock": f"{hour:02d}:{minute:02d}"}


def _take_days(text: str) -> tuple[set[int] | None, str]:
    days: set[int] = set()
    found = False
    for regex, mode in _REPEAT_WORDS:
        if m := regex.search(text):
            found = True
            if mode in REPEAT_DAYS:
                days |= REPEAT_DAYS[mode]
            elif mode == REPEAT_ONCE:
                raise ParseError("schedule_once", text=text.strip())
            text = text[: m.start()] + " " + text[m.end() :]
    while m := _DAY_RANGE_RE.search(text):
        found = True
        i, end = _DAY_WORDS[m.group(1)], _DAY_WORDS[m.group(2)]
        while True:
            days.add(i)
            if i == end:
                break
            i = (i + 1) % 7
        text = text[: m.start()] + " " + text[m.end() :]
    while m := _DAY_RE.search(text):
        found = True
        days.add(_DAY_WORDS[m.group(1)])
        text = text[: m.start()] + " " + text[m.end() :]
    return (days if found else None), text


def parse_schedule_text(raw: str) -> list[WindowSpec] | None:
    """Parse a schedule. Returns None for 'clear'. Raises ParseError."""
    text = (raw or "").strip().lower().replace("–", "-").replace("—", "-")
    text = re.sub(r"\s+", " ", text).strip()
    if text == "" or text in _CANCEL_WORDS:
        return None

    specs: list[WindowSpec] = []
    carry_days: set[int] = set()
    for group in re.split(r"[;,]", text):
        group = group.strip()
        if not group:
            continue
        days, rest = _take_days(group)
        windows = []
        for m in _WINDOW_RE.finditer(rest):
            windows.append((m.group("a"), m.group("b")))
        rest = _WINDOW_RE.sub(" ", rest)
        leftovers = [t for t in rest.split() if t not in _FILLER]
        if leftovers and not windows and all(
            re.fullmatch(_CLOCK_POINT + r"|" + _SUN_POINT, t) for t in leftovers
        ):
            raise ParseError("schedule_no_window", text=raw.strip())
        if leftovers:
            raise ParseError("unknown_words", words=" ".join(leftovers), text=raw.strip())
        if not windows:
            if days:
                carry_days |= days
                continue
            raise ParseError("schedule_no_window", text=raw.strip())
        group_days = (days or set()) | carry_days
        carry_days = set()
        if not group_days:
            group_days = set(range(7))
        for a, b in windows:
            start, end = _parse_point(a), _parse_point(b)
            if start == end:
                raise ParseError("schedule_empty_window", text=f"{a}-{b}")
            specs.append({"days": sorted(group_days), "start": start, "end": end})
    if carry_days:
        raise ParseError("schedule_no_window", text=raw.strip())
    if not specs:
        raise ParseError("schedule_no_window", text=raw.strip())
    return specs


def specs_from_schedule_helper(config: dict[str, Any]) -> list[WindowSpec]:
    """Convert a `schedule.get_schedule` response into window specs."""
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    specs: list[WindowSpec] = []

    def _fmt(value: Any, is_end: bool) -> str:
        if isinstance(value, str):
            value = time.fromisoformat(value)
        if is_end and (value == time.max or value == time(0, 0)):
            return "24:00"
        if value.second:
            return value.strftime("%H:%M:%S")
        return value.strftime("%H:%M")

    for idx, name in enumerate(names):
        for block in config.get(name, []) or []:
            specs.append(
                {
                    "days": [idx],
                    "start": {"t": "clock", "clock": _fmt(block["from"], False)},
                    "end": {"t": "clock", "clock": _fmt(block["to"], True)},
                }
            )
    return specs


# --------------------------------------------------------------------------
# Concrete windows and edges
# --------------------------------------------------------------------------

ResolveSun = Callable[[str, date], datetime | None]


def _resolve(point: Point, day: date, tz: tzinfo, resolve_sun: ResolveSun) -> datetime | None:
    """Concrete time in UTC.

    Everything is converted to UTC so comparisons and durations are correct
    across DST changes (Python compares same-tzinfo datetimes by wall time).
    """
    if point["t"] == "sun":
        event = resolve_sun(point["event"], day)
        if event is None:
            return None
        return (event + timedelta(seconds=point["offset"])).astimezone(UTC)
    if point["clock"] == "24:00":
        local = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=tz)
    else:
        parts = [int(x) for x in point["clock"].split(":")]
        local = datetime.combine(day, time(*parts), tzinfo=tz)
    return local.astimezone(UTC)


def concrete_windows(
    specs: list[WindowSpec],
    first_day: date,
    last_day: date,
    tz: tzinfo,
    resolve_sun: ResolveSun,
) -> list[Window]:
    """All windows starting on first_day..last_day, merged where they touch."""
    windows: list[Window] = []
    day = first_day
    while day <= last_day:
        for spec in specs:
            if day.weekday() not in spec["days"]:
                continue
            start = _resolve(spec["start"], day, tz, resolve_sun)
            end = _resolve(spec["end"], day, tz, resolve_sun)
            if start is None or end is None:
                continue
            if end <= start:
                if spec["start"]["t"] != "clock" or spec["end"]["t"] != "clock":
                    # e.g. "16-sunset" on a day the sun sets before 16:00:
                    # skip that day rather than staying on for ~24 hours
                    continue
                # clock times: crosses midnight
                end = _resolve(spec["end"], day + timedelta(days=1), tz, resolve_sun)
                if end is None or end <= start:
                    continue
            windows.append((start, end))
        day += timedelta(days=1)
    return merge_windows(windows)


def merge_windows(windows: list[Window]) -> list[Window]:
    """Merge overlapping or touching windows."""
    merged: list[Window] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _rng(seed: str, start: datetime) -> random.Random:
    # Seeded by the window's *unshifted* start: the same day always gets the
    # same random times (stable across restarts), every day is different.
    return random.Random(f"{seed}|{start.isoformat()}")


def _shift(window: Window, minutes: int, rng: random.Random) -> Window:
    start, end = window
    s = start + timedelta(seconds=round(rng.uniform(-minutes, minutes) * 60))
    e = end + timedelta(seconds=round(rng.uniform(-minutes, minutes) * 60))
    if e - s < MIN_WINDOW:
        e = s + MIN_WINDOW
    return s, e


def randomize(windows: list[Window], mode: str, seed: str) -> list[Window]:
    """Apply the random mode."""
    if mode == RANDOM_OFF or not windows:
        return windows
    out: list[Window] = []
    for window in windows:
        rng = _rng(seed, window[0])
        if mode in _SHIFT_MINUTES:
            out.append(_shift(window, _SHIFT_MINUTES[mode], rng))
            continue
        # simulate: wobble the window a bit, then switch on and off at random
        start, end = _shift(window, 15, rng)
        t = start + timedelta(seconds=round(rng.uniform(0, 20) * 60))
        if t + MIN_WINDOW >= end:
            out.append((start, end))
            continue
        while t + MIN_WINDOW < end:
            on_for = timedelta(seconds=round(rng.uniform(20, 90) * 60))
            off_at = min(t + on_for, end)
            out.append((t, off_at))
            t = off_at + timedelta(seconds=round(rng.uniform(5, 40) * 60))
    return merge_windows(out)


def edges(windows: list[Window]) -> list[tuple[datetime, bool]]:
    """(time, turn_on?) for every window boundary, in order."""
    result: list[tuple[datetime, bool]] = []
    for start, end in windows:
        result.append((start, True))
        result.append((end, False))
    result.sort(key=lambda e: e[0])
    return result
