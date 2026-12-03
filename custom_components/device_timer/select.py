"""'Timer action' and 'Timer repeat' selects."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import DeviceTimerConfigEntry
from .const import ACTIONS, REPEATS, signal_helpers
from .entity import DeviceTimerEntity
from .schedule import RANDOM_MODES

NO_HELPER = "none"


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
        entities.append(ScheduleHelperSelect(manager, target))
        entities.append(RandomSelect(manager, target))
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


class ScheduleHelperSelect(DeviceTimerEntity, SelectEntity):
    """Follow one of the Schedule helpers."""

    _key = "timer_schedule_helper"
    _attr_entity_category = EntityCategory.CONFIG

    def _labels(self) -> dict[str, str]:
        """label -> entity_id for every Schedule helper (plus a missing one)."""
        ids = self.manager.schedule_helpers()
        current = self.timer["helper"]
        if current and current not in ids:
            ids.append(current)
        names: dict[str, str] = {}
        for entity_id in ids:
            state = self.hass.states.get(entity_id)
            name = state.name if state else entity_id
            if name in names or name == NO_HELPER:
                name = f"{name} ({entity_id})"
            names[name] = entity_id
        return names

    @property
    def options(self) -> list[str]:
        """'none' + helper names."""
        return [NO_HELPER, *self._labels()]

    @property
    def current_option(self) -> str:
        """Currently followed helper."""
        helper = self.timer["helper"]
        if not helper:
            return NO_HELPER
        for label, entity_id in self._labels().items():
            if entity_id == helper:
                return label
        return NO_HELPER

    @property
    def extra_state_attributes(self) -> dict:
        """The helper's entity id."""
        return {"helper": self.timer["helper"]}

    async def async_select_option(self, option: str) -> None:
        """Pick a helper."""
        helper = None if option == NO_HELPER else self._labels().get(option)
        await self.manager.async_set_helper(self.target.reg_id, helper)

    async def async_added_to_hass(self) -> None:
        """Also refresh when helpers are added or removed."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_helpers(self.manager.entry.entry_id),
                self.async_write_ha_state,
            )
        )


class RandomSelect(DeviceTimerEntity, SelectEntity):
    """Randomise the schedule so the house looks lived in."""

    _key = "timer_random"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(RANDOM_MODES)

    @property
    def current_option(self) -> str:
        """Current random mode."""
        return self.timer["random"]

    async def async_select_option(self, option: str) -> None:
        """Change random mode."""
        await self.manager.async_set_random(self.target.reg_id, option)
