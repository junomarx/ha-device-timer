"""Constants for Device Timer."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "device_timer"

# Options
CONF_DOMAINS: Final = "domains"
CONF_EXCLUDE_LABEL: Final = "exclude_label"
CONF_EXCLUDE_INTEGRATIONS: Final = "exclude_integrations"
CONF_CANCEL_ON_MANUAL: Final = "cancel_on_manual"
CONF_CATCH_UP_MINUTES: Final = "catch_up_minutes"

# Domains that understand homeassistant.turn_on / turn_off / toggle
SUPPORTED_DOMAINS: Final = [
    "light",
    "switch",
    "fan",
    "media_player",
    "climate",
    "humidifier",
    "water_heater",
    "cover",
    "siren",
    "input_boolean",
]
DEFAULT_DOMAINS: Final = [
    "light",
    "switch",
    "fan",
    "media_player",
    "climate",
    "humidifier",
]
DEFAULT_CANCEL_ON_MANUAL: Final = True
DEFAULT_CATCH_UP_MINUTES: Final = 30

# Actions
ACTION_ON: Final = "turn_on"
ACTION_OFF: Final = "turn_off"
ACTION_TOGGLE: Final = "toggle"
ACTIONS: Final = [ACTION_ON, ACTION_OFF, ACTION_TOGGLE]
DEFAULT_ACTION: Final = ACTION_OFF

# Repeat modes
REPEAT_ONCE: Final = "once"
REPEAT_DAILY: Final = "daily"
REPEAT_WEEKDAYS: Final = "weekdays"
REPEAT_WEEKENDS: Final = "weekends"
REPEAT_CUSTOM: Final = "custom"
REPEATS: Final = [
    REPEAT_ONCE,
    REPEAT_DAILY,
    REPEAT_WEEKDAYS,
    REPEAT_WEEKENDS,
    REPEAT_CUSTOM,
]
REPEAT_DAYS: Final = {
    REPEAT_DAILY: frozenset(range(7)),
    REPEAT_WEEKDAYS: frozenset(range(5)),
    REPEAT_WEEKENDS: frozenset({5, 6}),
}

# States that count as "off" when deciding whether a manual change already
# did what a pending timer was going to do.
OFF_STATES: Final = frozenset({"off", "closed", "standby"})

STORAGE_VERSION: Final = 1

SERVICE_SET: Final = "set"
SERVICE_CANCEL: Final = "cancel"
SERVICE_SET_SCHEDULE: Final = "set_schedule"
ATTR_TIME: Final = "time"
ATTR_ACTION: Final = "action"


def signal_helpers(entry_id: str) -> str:
    """Dispatcher signal fired when Schedule helpers are added/removed."""
    return f"{DOMAIN}_{entry_id}_helpers"


def signal_update(entry_id: str, target_id: str) -> str:
    """Dispatcher signal fired when a target's timer changes."""
    return f"{DOMAIN}_{entry_id}_{target_id}"
