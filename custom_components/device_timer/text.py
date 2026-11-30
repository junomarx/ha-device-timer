"""The 'Timer' text field: type 4h, 23:15, sunset, 07:00 mon-fri ..."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DeviceTimerConfigEntry
from .entity import DeviceTimerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DeviceTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up text entities."""
    manager = entry.runtime_data.manager
    async_add_entities(TimerText(manager, t) for t in manager.targets.values())


class TimerText(DeviceTimerEntity, TextEntity):
    """Free-text timer input."""

    _key = "timer"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = 64

    @property
    def native_value(self) -> str:
        """What was typed for the pending timer ('' when idle)."""
        return self.timer["spec"]

    async def async_set_value(self, value: str) -> None:
        """Arm or cancel the timer."""
        await self.manager.async_set_text(self.target.reg_id, value)
