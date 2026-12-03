"""Parse the free-text timer field.

Understands English and German, e.g.:

    4h            1h30m          90           in 20 min     in 1:30
    23:15         7pm            7:30 am      um 7 uhr      tomorrow 06:00
    sunset        sunrise+30m    sonnenuntergang -15m
    off 2h        on 23:15       aus in 10 min              toggle 5m
    07:00 mon wed fri            07:00 weekdays             sunset daily
    06:30 mo-fr                  cancel / leer

Pure Python: no Home Assistant imports, so it can be unit tested directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time, timedelta
import re

from .const import (
    ACTION_OFF,
    ACTION_ON,
    ACTION_TOGGLE,
    REPEAT_CUSTOM,
    REPEAT_DAILY,
    REPEAT_DAYS,
    REPEAT_ONCE,
    REPEAT_WEEKDAYS,
    REPEAT_WEEKENDS,
)

KIND_CANCEL = "cancel"
KIND_RELATIVE = "relative"
KIND_CLOCK = "clock"
KIND_SUN = "sun"

MAX_DELTA = timedelta(days=366)


class ParseError(ValueError):
    """Raised when the text can't be understood."""

    def __init__(self, key: str, **placeholders: str) -> None:
        """Store a translation key plus placeholders."""
        super().__init__(f"{key}: {placeholders}")
        self.key = key
        self.placeholders = placeholders


@dataclass(frozen=True)
class ParsedTimer:
    """Result of parsing."""

    kind: str
    action: str | None = None
    delta: timedelta | None = None
    clock: time | None = None
    sun_event: str | None = None
    sun_offset: timedelta = timedelta(0)
    repeat: str | None = None  # None = not stated in the text
    days: frozenset[int] | None = None  # only for REPEAT_CUSTOM
    tomorrow: bool = False


_CANCEL_WORDS = {
    "cancel", "stop", "clear", "none", "reset", "-", "x",
    "abbrechen", "abbruch", "löschen", "loeschen", "stopp", "kein", "keiner",
}

_ACTION_RE = re.compile(
    r"^(?:turn\s+|schalte\s+)?"
    r"(on|off|toggle|an|ein|aus|einschalten|ausschalten|anschalten|umschalten)\b"
)
_ACTION_MAP = {
    "on": ACTION_ON, "an": ACTION_ON, "ein": ACTION_ON,
    "einschalten": ACTION_ON, "anschalten": ACTION_ON,
    "off": ACTION_OFF, "aus": ACTION_OFF, "ausschalten": ACTION_OFF,
    "toggle": ACTION_TOGGLE, "umschalten": ACTION_TOGGLE,
}

_UNIT = (
    r"(d|day|days|tag|tage|tagen"
    r"|h|hr|hrs|hour|hours|std|stunde|stunden"
    r"|m|min|mins|minute|minutes|minuten"
    r"|s|sec|secs|second|seconds|sek|sekunde|sekunden)"
)
_DUR_PART = rf"(\d+(?:[.,]\d+)?)\s*{_UNIT}(?![a-zäöüß])"
_DUR_PART_RE = re.compile(_DUR_PART)
_DUR_RUN = rf"(?:{_DUR_PART}\s*)+"

_SUN_RE = re.compile(
    r"\b(sunrise|sunset|sonnenaufgang|sonnenuntergang)\b"
    rf"(?:\s*([+-])\s*({_DUR_RUN}|\d+(?:[.,]\d+)?\b))?"
)
_SUN_MAP = {
    "sunrise": "sunrise", "sonnenaufgang": "sunrise",
    "sunset": "sunset", "sonnenuntergang": "sunset",
}

_IN_HHMM_RE = re.compile(r"\b(?:in|nach)\s+(\d{1,3})[:.](\d{2})\b(?!\s*[a-zäöüß])")
_CLOCK_RE = re.compile(
    r"\b(?P<h1>\d{1,2})(?:[:.](?P<m1>\d{2}))?\s*(?P<sfx>am|pm|a\.m\.|p\.m\.|uhr)(?=\s|$)"
    r"|\b(?P<h2>\d{1,2}):(?P<m2>\d{2})\b"
    r"|\b(?P<h3>\d{1,2})\.(?P<m3>\d{2})(?![\d.])(?!\s*[a-zäöüß])"
    r"|(?:\b(?:at|um)|@)\s*(?P<h4>\d{1,2})(?![\d:.,])(?!\s*[a-zäöüß])"
)
_TOMORROW_RE = re.compile(r"\b(tomorrow|morgen)\b")
_NAMED_TIME_RE = re.compile(r"\b(midnight|mitternacht|noon|mittag)\b")
# "1h30" / "2 std 15" = hours + minutes without a minute unit
_H_MIN_RE = re.compile(
    r"\b(\d+)\s*(?:h|hr|hrs|hours?|std|stunden?)\s*(\d{1,2})(?![\d:.,])(?!\s*[a-zäöüß])"
)

_DAY_WORDS: dict[str, int] = {}
for _idx, _names in enumerate(
    (
        ("mon", "monday", "mo", "montag"),
        ("tue", "tues", "tuesday", "di", "dienstag"),
        ("wed", "wednesday", "mi", "mittwoch"),
        ("thu", "thur", "thurs", "thursday", "do", "donnerstag"),
        ("fri", "friday", "fr", "freitag"),
        ("sat", "saturday", "sa", "samstag"),
        ("sun", "sunday", "so", "sonntag"),
    )
):
    for _n in _names:
        _DAY_WORDS[_n] = _idx
_DAY_ALT = "|".join(sorted(_DAY_WORDS, key=len, reverse=True))
_DAY_RANGE_RE = re.compile(rf"\b({_DAY_ALT})\s*-\s*({_DAY_ALT})\b")
_DAY_RE = re.compile(rf"\b({_DAY_ALT})s?\b")

_REPEAT_WORDS = [
    (re.compile(r"\b(every\s*day|daily|täglich|taeglich|jeden\s+tag)\b"), REPEAT_DAILY),
    (re.compile(r"\b(weekdays?|werktags?|wochentags?|werktage)\b"), REPEAT_WEEKDAYS),
    (re.compile(r"\b(weekends?|wochenendes?|wochenends)\b"), REPEAT_WEEKENDS),
    (re.compile(r"\b(once|einmal|einmalig)\b"), REPEAT_ONCE),
]

_FILLER = {
    "in", "at", "um", "@", "every", "each", "jeden", "jede", "jeweils",
    "on", "an", "am", "and", "und", "for", "für", "nach", "ab", "uhr",
    "the", "from", "von", "bis", "to", "+", ".", "s",
    "today", "heute", "tonight",
}


def _num(value: str) -> float:
    return float(value.replace(",", "."))


def _unit_seconds(unit: str) -> int:
    if unit[0] == "d" or unit.startswith("tag"):
        return 86400
    if unit[0] == "h" or unit.startswith("st"):
        return 3600
    if unit[0] == "m":
        return 60
    return 1


def _parse_duration_run(text: str) -> timedelta:
    total = 0.0
    for match in _DUR_PART_RE.finditer(text):
        total += _num(match.group(1)) * _unit_seconds(match.group(2))
    return timedelta(seconds=round(total))


def _consume(text: str, span: tuple[int, int]) -> str:
    return text[: span[0]] + " " + text[span[1] :]


def parse_timer_text(raw: str) -> ParsedTimer:
    """Parse the user's text. Raises ParseError."""
    text = (raw or "").strip().lower()
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"(?<!\d),|,(?!\d)", " ", text)  # keep decimal commas
    text = re.sub(r"\s+", " ", text).strip()

    if text in _CANCEL_WORDS or text == "":
        return ParsedTimer(kind=KIND_CANCEL)

    action: str | None = None
    if m := _ACTION_RE.match(text):
        action = _ACTION_MAP[m.group(1)]
        text = text[m.end() :].strip()

    tomorrow = False
    if m := _TOMORROW_RE.search(text):
        tomorrow = True
        text = _consume(text, m.span())

    kind: str | None = None
    delta: timedelta | None = None
    clock: time | None = None
    sun_event: str | None = None
    sun_offset = timedelta(0)

    # --- sun --------------------------------------------------------------
    if m := _SUN_RE.search(text):
        kind = KIND_SUN
        sun_event = _SUN_MAP[m.group(1)]
        if m.group(2):
            off_text = m.group(3).strip()
            if re.fullmatch(r"\d+(?:[.,]\d+)?", off_text):
                off = timedelta(minutes=_num(off_text))
            else:
                off = _parse_duration_run(off_text)
            sun_offset = off if m.group(2) == "+" else -off
        text = _consume(text, m.span())

    # --- "in 1:30" = duration ---------------------------------------------
    if kind is None and (m := _IN_HHMM_RE.search(text)):
        kind = KIND_RELATIVE
        delta = timedelta(hours=int(m.group(1)), minutes=int(m.group(2)))
        text = _consume(text, m.span())

    # --- named times ----------------------------------------------------------
    if kind is None and (m := _NAMED_TIME_RE.search(text)):
        kind = KIND_CLOCK
        clock = time(0, 0) if m.group(1) in ("midnight", "mitternacht") else time(12, 0)
        text = _consume(text, m.span())

    # --- clock time ---------------------------------------------------------
    if kind is None and (m := _CLOCK_RE.search(text)):
        if m.group("h1") is not None:
            hour = int(m.group("h1"))
            minute = int(m.group("m1") or 0)
            suffix = m.group("sfx").replace(".", "")
            if suffix in ("am", "pm"):
                if not 1 <= hour <= 12:
                    raise ParseError("invalid_clock", value=m.group(0))
                hour = hour % 12 + (12 if suffix == "pm" else 0)
        else:
            hour = int(m.group("h2") or m.group("h3") or m.group("h4"))
            minute = int(m.group("m2") or m.group("m3") or 0)
        if hour == 24 and minute == 0:
            hour = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ParseError("invalid_clock", value=m.group(0))
        kind = KIND_CLOCK
        clock = time(hour, minute)
        text = _consume(text, m.span())

    # --- repeat words and days ---------------------------------------------
    repeat: str | None = None
    for regex, mode in _REPEAT_WORDS:
        if m := regex.search(text):
            repeat = mode
            text = _consume(text, m.span())

    days: set[int] = set()
    while m := _DAY_RANGE_RE.search(text):
        start, end = _DAY_WORDS[m.group(1)], _DAY_WORDS[m.group(2)]
        i = start
        while True:
            days.add(i)
            if i == end:
                break
            i = (i + 1) % 7
        text = _consume(text, m.span())
    while m := _DAY_RE.search(text):
        days.add(_DAY_WORDS[m.group(1)])
        text = _consume(text, m.span())

    # --- relative duration ---------------------------------------------------
    if kind is None and (m := _H_MIN_RE.search(text)):
        kind = KIND_RELATIVE
        delta = timedelta(hours=int(m.group(1)), minutes=int(m.group(2)))
        text = _consume(text, m.span())
    if kind is None:
        run = re.search(_DUR_RUN, text)
        if run:
            kind = KIND_RELATIVE
            delta = _parse_duration_run(run.group(0))
            text = _consume(text, run.span())
        else:
            # bare number = minutes
            for tok in text.split():
                if re.fullmatch(r"\d+(?:[.,]\d+)?", tok):
                    kind = KIND_RELATIVE
                    delta = timedelta(minutes=_num(tok))
                    text = re.sub(rf"(?<!\S){re.escape(tok)}(?!\S)", " ", text, count=1)
                    break

    leftovers = [t for t in text.split() if t not in _FILLER]
    if leftovers:
        raise ParseError("unknown_words", words=" ".join(leftovers), text=raw.strip())

    if kind is None:
        raise ParseError("missing_time", text=raw.strip())

    # --- combine repeat + days --------------------------------------------------
    if days and repeat == REPEAT_ONCE:
        # "07:00 fri once" = one time, on the next Friday
        days_out: frozenset[int] | None = frozenset(days)
    elif days:
        # explicit days win over "daily"/"weekdays" words
        frozen = frozenset(days)
        repeat = REPEAT_CUSTOM
        for mode, mode_days in REPEAT_DAYS.items():
            if frozen == mode_days:
                repeat = mode
        days_out = frozen if repeat == REPEAT_CUSTOM else None
    else:
        days_out = None

    if kind == KIND_RELATIVE:
        assert delta is not None
        if repeat not in (None, REPEAT_ONCE):
            raise ParseError("relative_repeat", text=raw.strip())
        if tomorrow:
            raise ParseError("relative_tomorrow", text=raw.strip())
        if delta <= timedelta(0):
            raise ParseError("zero_duration", text=raw.strip())
        if delta > MAX_DELTA:
            raise ParseError("too_long", text=raw.strip())
        repeat = REPEAT_ONCE

    if tomorrow and repeat not in (None, REPEAT_ONCE):
        raise ParseError("tomorrow_repeat", text=raw.strip())
    if tomorrow:
        repeat = REPEAT_ONCE

    return ParsedTimer(
        kind=kind,
        action=action,
        delta=delta,
        clock=clock,
        sun_event=sun_event,
        sun_offset=sun_offset,
        repeat=repeat,
        days=days_out,
        tomorrow=tomorrow,
    )


def format_days(days: frozenset[int] | set[int] | list[int]) -> str:
    """Mon Wed Fri."""
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return " ".join(names[d] for d in sorted(days))
