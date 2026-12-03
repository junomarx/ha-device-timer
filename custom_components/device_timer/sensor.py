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
    # settings, not history: keep them out of the recorder database
    _unrecorded_attributes = frozenset(
        {
            "target",
            "timer",
            "timer_action",
            "timer_repeat",
            "timer_days",
            "schedule",
            "schedule_helper",
            "random",
        }
    )

    @property
    def native_value(self) -> datetime | None:
        """Soonest upcoming action from the timer or the schedule."""
        nxt = self.manager.next_event(self.target.reg_id)
        return nxt[0] if nxt else None

    @property
    def extra_state_attributes(self) -> dict:
        """Details of the pending timer."""
        timer = self.timer
        nxt = self.manager.next_event(self.target.reg_id)
        attrs = {
            "target": self.target.entity_id,
            "next_action": nxt[1] if nxt else None,
            "next_source": nxt[2] if nxt else None,
            "timer": timer["spec"] or None,
            "timer_action": timer["action"],
            "timer_repeat": timer["repeat"],
            "schedule": timer["schedule_spec"] or None,
            "schedule_helper": timer["helper"],
            "random": timer["random"],
        }
        if timer["days"]:
            attrs["timer_days"] = format_days(timer["days"])
        if edge := self.manager.schedule_next(self.target.reg_id):
            attrs["schedule_next"] = edge[0].isoformat()
            attrs["schedule_next_action"] = "turn_on" if edge[1] else "turn_off"
        return attrs
