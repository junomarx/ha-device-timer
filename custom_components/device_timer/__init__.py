"""Device Timer: one-off and repeating on/off timers on every device page."""

from __future__ import annotations

from dataclasses import dataclass
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .const import (
    ACTIONS,
    ATTR_ACTION,
    ATTR_TIME,
    CONF_EXCLUDE_LABEL,
    DOMAIN,
    SERVICE_CANCEL,
    SERVICE_SET,
    SERVICE_SET_SCHEDULE,
)
from .manager import Target, TimerManager, async_discover_targets, entity_qualifies

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BUTTON, Platform.SELECT, Platform.SENSOR, Platform.TEXT]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
RELOAD_DELAY = 5  # seconds; batches bursts of registry changes

_REGISTRY_KEYS = {
    "device_id",
    "disabled_by",
    "hidden_by",
    "entity_category",
    "labels",
    "entity_id",
    "name",
    "original_name",
}


@dataclass
class RuntimeData:
    """Per config entry runtime data."""

    manager: TimerManager


type DeviceTimerConfigEntry = ConfigEntry[RuntimeData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions."""

    def _manager() -> TimerManager:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        return entries[0].runtime_data.manager

    def _targets(manager: TimerManager, entity_ids: list[str]) -> list[Target]:
        targets = []
        for entity_id in entity_ids:
            target = manager.target_for_entity_id(entity_id)
            if target is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="not_a_target",
                    translation_placeholders={"entity_id": entity_id},
                )
            targets.append(target)
        return targets

    async def _set(call: ServiceCall) -> None:
        manager = _manager()
        for target in _targets(manager, call.data[ATTR_ENTITY_ID]):
            await manager.async_set_text(
                target.reg_id, call.data[ATTR_TIME], call.data.get(ATTR_ACTION)
            )

    async def _cancel(call: ServiceCall) -> None:
        manager = _manager()
        for target in _targets(manager, call.data[ATTR_ENTITY_ID]):
            await manager.async_cancel(target.reg_id)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET,
        _set,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required(ATTR_TIME): cv.string,
                vol.Optional(ATTR_ACTION): vol.In(ACTIONS),
            }
        ),
    )
    async def _set_schedule(call: ServiceCall) -> None:
        manager = _manager()
        for target in _targets(manager, call.data[ATTR_ENTITY_ID]):
            await manager.async_set_schedule_text(target.reg_id, call.data["schedule"])

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SCHEDULE,
        _set_schedule,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
                vol.Required("schedule"): vol.Any(None, cv.string),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CANCEL,
        _cancel,
        schema=vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_ids}),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: DeviceTimerConfigEntry) -> bool:
    """Set up Device Timer."""
    options = dict(entry.options)
    targets = async_discover_targets(hass, options)
    _remove_stale_entities(hass, entry, targets)

    manager = TimerManager(hass, entry, targets)
    await manager.async_load()
    entry.runtime_data = RuntimeData(manager)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start()
    entry.async_on_unload(manager.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    _listen_for_registry_changes(hass, entry, targets)
    _LOGGER.debug("Device Timer set up for %d entities", len(targets))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DeviceTimerConfigEntry) -> bool:
    """Unload."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete stored timers when the integration is removed."""
    from homeassistant.helpers.storage import Store

    from .const import STORAGE_VERSION

    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


@callback
def _remove_stale_entities(
    hass: HomeAssistant, entry: ConfigEntry, targets: dict[str, Target]
) -> None:
    """Remove our entities whose target entity no longer qualifies."""
    ent_reg = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        target_id = (reg_entry.unique_id or "").split("_", 1)[0]
        target = targets.get(target_id)
        if target is None or reg_entry.device_id != target.device_id:
            ent_reg.async_remove(reg_entry.entity_id)


@callback
def _listen_for_registry_changes(
    hass: HomeAssistant, entry: ConfigEntry, targets: dict[str, Target]
) -> None:
    """Reload when entities/devices appear, vanish or change in relevant ways."""
    target_entity_ids = {t.entity_id for t in targets.values()}
    target_device_ids = {t.device_id for t in targets.values()}
    pending: list = []

    @callback
    def _schedule_reload() -> None:
        if pending:
            return

        @callback
        def _do_reload(_now) -> None:
            pending.clear()
            hass.config_entries.async_schedule_reload(entry.entry_id)

        pending.append(async_call_later(hass, RELOAD_DELAY, _do_reload))

    @callback
    def _entity_changed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        entity_id = data["entity_id"]
        if data["action"] == "remove":
            if entity_id in target_entity_ids:
                _schedule_reload()
            return
        reg_entry = er.async_get(hass).async_get(entity_id)
        if reg_entry is None or reg_entry.platform == DOMAIN:
            return
        if data["action"] == "update":
            if not _REGISTRY_KEYS.intersection(data.get("changes", {})):
                return
            if (
                entity_id in target_entity_ids
                or data.get("old_entity_id") in target_entity_ids
            ):
                _schedule_reload()
                return
        if entity_qualifies(hass, reg_entry, dict(entry.options)):
            _schedule_reload()

    @callback
    def _device_changed(event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] == "remove":
            if data["device_id"] in target_device_ids:
                _schedule_reload()
            return
        if data["action"] != "update":
            return
        changes = data.get("changes", {})
        if "disabled_by" in changes or (
            "labels" in changes and entry.options.get(CONF_EXCLUDE_LABEL)
        ):
            _schedule_reload()

    entry.async_on_unload(
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _entity_changed)
    )
    entry.async_on_unload(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _device_changed)
    )

    @callback
    def _cancel_pending() -> None:
        for unsub in pending:
            unsub()
        pending.clear()

    entry.async_on_unload(_cancel_pending)
