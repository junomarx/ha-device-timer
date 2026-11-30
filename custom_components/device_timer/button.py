"""'Cancel timer' button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    """Set up button entities."""
    manager = entry.runtime_data.manager
    async_add_entities(CancelTimerButton(manager, t) for t in manager.targets.values())


class CancelTimerButton(DeviceTimerEntity, ButtonEntity):
    """Cancel the pending timer."""

    _key = "cancel_timer"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        """Cancel."""
        await self.manager.async_cancel(self.target.reg_id)
