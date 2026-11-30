"""'Timer next run' sensor: shows 'in 3 hours' on the device page."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DeviceTimerConfigEntry
from .entity import DeviceTimerEntity
from .parser import format_days


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DeviceTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensor entities."""
    manager = entry.runtime_data.manager
    async_add_entities(NextRunSensor(manager, t) for t in manager.targets.values())


class NextRunSensor(DeviceTimerEntity, SensorEntity):
    """When the timer fires next."""

    _key = "timer_next_run"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Next fire time."""
        return self.manager.next_run(self.target.reg_id)

    @property
    def extra_state_attributes(self) -> dict:
        """Details of the pending timer."""
        timer = self.timer
        attrs = {
            "target": self.target.entity_id,
            "action": timer["action"],
            "repeat": timer["repeat"],
            "timer": timer["spec"] or None,
        }
        if timer["days"]:
            attrs["days"] = format_days(timer["days"])
        return attrs
