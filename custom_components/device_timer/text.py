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
    entities: list[TextEntity] = []
    for target in manager.targets.values():
        entities.append(TimerText(manager, target))
        entities.append(ScheduleText(manager, target))
    async_add_entities(entities)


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


class ScheduleText(DeviceTimerEntity, TextEntity):
    """Free-text schedule: 8-10 14-16 mo-fr; sa 10-12 ..."""

    _key = "timer_schedule"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = 255

    @property
    def native_value(self) -> str:
        """The schedule as typed ('' when none)."""
        return self.timer["schedule_spec"]

    async def async_set_value(self, value: str) -> None:
        """Set or clear the schedule."""
        await self.manager.async_set_schedule_text(self.target.reg_id, value)
