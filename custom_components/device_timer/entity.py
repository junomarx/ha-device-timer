"""Base entity: attaches itself to the target's own device."""

from __future__ import annotations

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import signal_update
from .manager import Target, TimerManager


class DeviceTimerEntity(Entity):
    """Common bits for all timer entities."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _key: str

    def __init__(self, manager: TimerManager, target: Target) -> None:
        """Initialise and link to the target device."""
        self.manager = manager
        self.target = target
        self._attr_unique_id = f"{target.reg_id}_{self._key}"
        # Linking via device_entry puts the entity on the device page without
        # adding this integration to the device (HA 2025.8+).
        self.device_entry = dr.async_get(manager.hass).async_get(target.device_id)
        if target.prefix:
            self._attr_translation_key = f"{self._key}_named"
            self._attr_translation_placeholders = {"target": target.prefix}
        else:
            self._attr_translation_key = self._key

    @property
    def timer(self) -> dict:
        """Current timer data."""
        return self.manager.get(self.target.reg_id)

    async def async_added_to_hass(self) -> None:
        """Subscribe to timer updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self.manager.entry.entry_id, self.target.reg_id),
                self.async_write_ha_state,
            )
        )
