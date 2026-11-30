"""'Timer action' and 'Timer repeat' selects."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DeviceTimerConfigEntry
from .const import ACTIONS, REPEATS
from .entity import DeviceTimerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DeviceTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up select entities."""
    manager = entry.runtime_data.manager
    entities: list[SelectEntity] = []
    for target in manager.targets.values():
        entities.append(TimerActionSelect(manager, target))
        entities.append(TimerRepeatSelect(manager, target))
    async_add_entities(entities)


class TimerActionSelect(DeviceTimerEntity, SelectEntity):
    """What happens when the timer fires."""

    _key = "timer_action"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(ACTIONS)

    @property
    def current_option(self) -> str:
        """Current action."""
        return self.timer["action"]

    async def async_select_option(self, option: str) -> None:
        """Change action."""
        await self.manager.async_set_action(self.target.reg_id, option)


class TimerRepeatSelect(DeviceTimerEntity, SelectEntity):
    """How the timer repeats."""

    _key = "timer_repeat"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(REPEATS)

    @property
    def current_option(self) -> str:
        """Current repeat mode."""
        return self.timer["repeat"]

    @property
    def extra_state_attributes(self) -> dict:
        """Expose custom days."""
        days = self.timer["days"]
        if not days:
            return {}
        names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
        return {"days": [names[d] for d in days]}

    async def async_select_option(self, option: str) -> None:
        """Change repeat mode."""
        await self.manager.async_set_repeat(self.target.reg_id, option)
