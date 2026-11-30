"""Fixtures."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.device_timer.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations."""
    return


@dataclass
class Env:
    """Test environment."""

    source_entry: MockConfigEntry
    device: dr.DeviceEntry
    light: er.RegistryEntry
    off_calls: list[ServiceCall]
    on_calls: list[ServiceCall]
    entry: MockConfigEntry | None = None


async def add_device_with_light(
    hass: HomeAssistant, source_entry: MockConfigEntry, ident: str, name: str
) -> tuple[dr.DeviceEntry, er.RegistryEntry]:
    """Create a device with one light entity in the registries."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source_entry.entry_id,
        identifiers={("mqtt", ident)},
        name=name,
    )
    light = er.async_get(hass).async_get_or_create(
        "light",
        "mqtt",
        f"{ident}_light",
        device_id=device.id,
        config_entry=source_entry,
        has_entity_name=True,
        original_name=None,
    )
    hass.states.async_set(light.entity_id, "on")
    return device, light


@pytest.fixture
async def env(hass: HomeAssistant) -> Env:
    """A Home Assistant with one MQTT-style lamp."""
    await hass.config.async_set_time_zone("Europe/Vienna")
    hass.config.latitude = 48.2
    hass.config.longitude = 16.37
    await async_setup_component(hass, "homeassistant", {})
    source_entry = MockConfigEntry(domain="mqtt")
    source_entry.add_to_hass(hass)
    device, light = await add_device_with_light(hass, source_entry, "lamp1", "Lamp")
    off_calls = async_mock_service(hass, "light", "turn_off")
    on_calls = async_mock_service(hass, "light", "turn_on")
    return Env(source_entry, device, light, off_calls, on_calls)


async def setup_integration(hass: HomeAssistant, env: Env, **options) -> MockConfigEntry:
    """Set up Device Timer."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Device Timer",
        options={"domains": ["light", "switch"], **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    env.entry = entry
    return entry
