"""Parser tests."""

from datetime import time, timedelta

import pytest

from custom_components.device_timer.parser import (
    KIND_CANCEL,
    KIND_CLOCK,
    KIND_RELATIVE,
    KIND_SUN,
    ParseError,
    parse_timer_text,
)


@pytest.mark.parametrize(
    ("text", "delta"),
    [
        ("4h", timedelta(hours=4)),
        ("1h30m", timedelta(minutes=90)),
        ("1h 30min", timedelta(minutes=90)),
        ("90", timedelta(minutes=90)),
        ("in 20 min", timedelta(minutes=20)),
        ("in 1:30", timedelta(minutes=90)),
        ("1.5h", timedelta(minutes=90)),
        ("1,5 stunden", timedelta(minutes=90)),
        ("2 tage", timedelta(days=2)),
        ("45s", timedelta(seconds=45)),
        ("nach 10 minuten", timedelta(minutes=10)),
    ],
)
def test_relative(text, delta):
    p = parse_timer_text(text)
    assert p.kind == KIND_RELATIVE
    assert p.delta == delta
    assert p.repeat == "once"


@pytest.mark.parametrize(
    ("text", "clock"),
    [
        ("23:15", time(23, 15)),
        ("23.15", time(23, 15)),
        ("7pm", time(19, 0)),
        ("12am", time(0, 0)),
        ("7:30 am", time(7, 30)),
        ("um 7 uhr", time(7, 0)),
        ("at 6:05", time(6, 5)),
        ("24:00", time(0, 0)),
    ],
)
def test_clock(text, clock):
    p = parse_timer_text(text)
    assert p.kind == KIND_CLOCK
    assert p.clock == clock
    assert p.repeat is None


def test_actions():
    assert parse_timer_text("off 2h").action == "turn_off"
    assert parse_timer_text("turn on at 23:15").action == "turn_on"
    assert parse_timer_text("aus in 10 min").action == "turn_off"
    p = parse_timer_text("ein um 7")
    assert p.action == "turn_on" and p.clock == time(7, 0)
    assert parse_timer_text("off at 23").clock == time(23, 0)
    assert parse_timer_text("toggle 5m").action == "toggle"
    assert parse_timer_text("4h").action is None


def test_repeat_and_days():
    p = parse_timer_text("07:00 mon wed fri")
    assert p.repeat == "custom" and p.days == frozenset({0, 2, 4})
    assert parse_timer_text("07:00 weekdays").repeat == "weekdays"
    assert parse_timer_text("06:30 mo-fr").repeat == "weekdays"
    assert parse_timer_text("ein um 6:45 sa so").repeat == "weekends"
    assert parse_timer_text("off at 23:00 every day").repeat == "daily"
    p = parse_timer_text("07:00 fr-mo")
    assert p.days == frozenset({4, 5, 6, 0})
    p = parse_timer_text("07:00 fri once")
    assert p.repeat == "once" and p.days == frozenset({4})


def test_sun():
    p = parse_timer_text("sunset")
    assert p.kind == KIND_SUN and p.sun_event == "sunset"
    p = parse_timer_text("sunrise+30m")
    assert p.sun_event == "sunrise" and p.sun_offset == timedelta(minutes=30)
    p = parse_timer_text("sonnenuntergang -15")
    assert p.sun_event == "sunset" and p.sun_offset == timedelta(minutes=-15)
    assert parse_timer_text("on sunset daily").repeat == "daily"


def test_tomorrow():
    p = parse_timer_text("tomorrow 06:00")
    assert p.tomorrow and p.clock == time(6, 0) and p.repeat == "once"
    assert parse_timer_text("morgen 7 uhr").tomorrow


@pytest.mark.parametrize("text", ["", "  ", "cancel", "Abbrechen", "-"])
def test_cancel(text):
    assert parse_timer_text(text).kind == KIND_CANCEL


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("4h daily", "relative_repeat"),
        ("4h mon", "relative_repeat"),
        ("blah 4h", "unknown_words"),
        ("on", "missing_time"),
        ("25:00", "invalid_clock"),
        ("13pm", "invalid_clock"),
        ("0m", "zero_duration"),
        ("400d", "too_long"),
        ("tomorrow 4h", "relative_tomorrow"),
        ("tomorrow 07:00 daily", "tomorrow_repeat"),
    ],
)
def test_errors(text, key):
    with pytest.raises(ParseError) as err:
        parse_timer_text(text)
    assert err.value.key == key
