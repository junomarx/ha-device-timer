"""End-to-end tests inside a real Home Assistant core."""

from __future__ import annotations

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.device_timer.const import DOMAIN

from .conftest import Env, add_device_with_light, setup_integration

VIENNA = dt_util.get_time_zone("Europe/Vienna")


def eid(hass: HomeAssistant, platform: str, target_reg_id: str, key: str) -> str:
    """Entity id of one of our entities."""
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{target_reg_id}_{key}"
    )
    assert entity_id, f"{platform} {key} missing"
    return entity_id


async def set_text(hass: HomeAssistant, entity_id: str, value: str) -> None:
    await hass.services.async_call(
        "text", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


async def advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta):
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_config_flow(hass: HomeAssistant, env: Env) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"domains": ["light"], "cancel_on_manual": True, "catch_up_minutes": 15},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["catch_up_minutes"] == 15
    await hass.async_block_till_done()

    # single instance
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT

    # options flow
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"domains": ["light", "fan"], "cancel_on_manual": False, "catch_up_minutes": 0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["domains"] == ["light", "fan"]


async def test_entities_on_device_page(hass: HomeAssistant, env: Env) -> None:
    await setup_integration(hass, env)
    ent_reg = er.async_get(hass)
    for platform, key in [
        ("text", "timer"),
        ("select", "timer_action"),
        ("select", "timer_repeat"),
        ("button", "cancel_timer"),
        ("sensor", "timer_next_run"),
    ]:
        entry = ent_reg.async_get(eid(hass, platform, env.light.id, key))
        assert entry.device_id == env.device.id  # shows up on the lamp's page
    assert eid(hass, "text", env.light.id, "timer") == "text.lamp_timer"
    assert hass.states.get("select.lamp_timer_action").state == "turn_off"
    assert hass.states.get("select.lamp_timer_repeat").state == "once"
    assert hass.states.get("sensor.lamp_timer_next_run").state == "unknown"
    # our integration is not added to the MQTT device
    from homeassistant.helpers import device_registry as dr

    device = dr.async_get(hass).async_get(env.device.id)
    assert hass.config_entries.async_entries(DOMAIN)[0].entry_id not in device.config_entries


async def test_relative_off(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "10m")
    assert hass.states.get("text.lamp_timer").state == "10m"
    due = dt_util.parse_datetime(hass.states.get("sensor.lamp_timer_next_run").state)
    assert abs((due - dt_util.utcnow()) - timedelta(minutes=10)) < timedelta(seconds=2)

    await advance(hass, freezer, timedelta(minutes=9))
    assert not env.off_calls
    await advance(hass, freezer, timedelta(minutes=1, seconds=1))
    assert len(env.off_calls) == 1
    assert env.off_calls[0].data["entity_id"] == [env.light.entity_id]
    assert hass.states.get("text.lamp_timer").state == ""
    assert hass.states.get("sensor.lamp_timer_next_run").state == "unknown"


async def test_on_at_clock_time(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 11, 30, 20, 0, tzinfo=VIENNA))
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "on 23:15")
    assert hass.states.get("select.lamp_timer_action").state == "turn_on"
    due = dt_util.parse_datetime(hass.states.get("sensor.lamp_timer_next_run").state)
    assert due == datetime(2026, 11, 30, 23, 15, tzinfo=VIENNA)

    # already past -> tomorrow
    await set_text(hass, "text.lamp_timer", "on 19:00")
    due = dt_util.parse_datetime(hass.states.get("sensor.lamp_timer_next_run").state)
    assert due == datetime(2026, 12, 1, 19, 0, tzinfo=VIENNA)

    await set_text(hass, "text.lamp_timer", "um 21 uhr")
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert len(env.on_calls) == 1
    assert not env.off_calls


async def test_repeating(hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory) -> None:
    # Monday 30 Nov 2026, 06:00
    freezer.move_to(datetime(2026, 11, 30, 6, 0, tzinfo=VIENNA))
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "on 07:00 mon wed fri")
    assert hass.states.get("select.lamp_timer_repeat").state == "custom"
    sensor = "sensor.lamp_timer_next_run"
    assert dt_util.parse_datetime(hass.states.get(sensor).state) == datetime(
        2026, 11, 30, 7, 0, tzinfo=VIENNA
    )
    await advance(hass, freezer, timedelta(hours=1, seconds=1))
    assert len(env.on_calls) == 1
    # still armed, next is Wednesday
    assert hass.states.get("text.lamp_timer").state == "on 07:00 mon wed fri"
    assert dt_util.parse_datetime(hass.states.get(sensor).state) == datetime(
        2026, 12, 2, 7, 0, tzinfo=VIENNA
    )
    # switch to weekdays via the select -> Tuesday
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.lamp_timer_repeat", "option": "weekdays"},
        blocking=True,
    )
    assert dt_util.parse_datetime(hass.states.get(sensor).state) == datetime(
        2026, 12, 1, 7, 0, tzinfo=VIENNA
    )
    # with repeat=weekdays set, a plain clock time keeps repeating
    await set_text(hass, "text.lamp_timer", "08:00")
    assert hass.states.get("select.lamp_timer_repeat").state == "weekdays"
    # a countdown resets repeat to once
    await set_text(hass, "text.lamp_timer", "5m")
    assert hass.states.get("select.lamp_timer_repeat").state == "once"


async def test_sun(hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(datetime(2026, 11, 30, 12, 0, tzinfo=VIENNA))
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "on sunset-15m")
    due = dt_util.as_local(
        dt_util.parse_datetime(hass.states.get("sensor.lamp_timer_next_run").state)
    )
    # Vienna sunset end of November is ~16:00
    assert due.date() == datetime(2026, 11, 30).date()
    assert 15 <= due.hour <= 16


async def test_bad_input(hass: HomeAssistant, env: Env) -> None:
    await setup_integration(hass, env)
    with pytest.raises(ServiceValidationError) as err:
        await set_text(hass, "text.lamp_timer", "blah")
    assert err.value.translation_key == "unknown_words"
    assert "blah" in str(err.value)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.lamp_timer_repeat", "option": "custom"},
            blocking=True,
        )


async def test_cancel(hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory) -> None:
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "10m")
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.lamp_cancel_timer"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("text.lamp_timer").state == ""
    await set_text(hass, "text.lamp_timer", "10m")
    await set_text(hass, "text.lamp_timer", "")
    await advance(hass, freezer, timedelta(minutes=11))
    assert not env.off_calls


async def test_manual_switch_cancels(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "off 1h")
    hass.states.async_set(env.light.entity_id, "off")
    await hass.async_block_till_done()
    assert hass.states.get("text.lamp_timer").state == ""
    # going on again doesn't re-arm, and nothing fires
    hass.states.async_set(env.light.entity_id, "on")
    await advance(hass, freezer, timedelta(hours=2))
    assert not env.off_calls

    # unavailable -> off is not a manual action
    await set_text(hass, "text.lamp_timer", "off 1h")
    hass.states.async_set(env.light.entity_id, "unavailable")
    hass.states.async_set(env.light.entity_id, "off")
    await hass.async_block_till_done()
    assert hass.states.get("text.lamp_timer").state == "off 1h"


async def test_survives_reload(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_integration(hass, env)
    await set_text(hass, "text.lamp_timer", "off 30m")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("text.lamp_timer").state == "off 30m"
    await advance(hass, freezer, timedelta(minutes=31))
    assert len(env.off_calls) == 1


async def test_missed_while_down(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    entry = await setup_integration(hass, env, catch_up_minutes=30)
    await set_text(hass, "text.lamp_timer", "off 10m")
    await set_text(hass, "text.lamp_timer", "off 10m")
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=20))  # HA "down" past due time
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(env.off_calls) == 1  # caught up

    # too late -> dropped
    await set_text(hass, "text.lamp_timer", "on 10m")
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=2))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not env.on_calls
    assert hass.states.get("text.lamp_timer").state == ""


async def test_new_device_picked_up(
    hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory
) -> None:
    await setup_integration(hass, env)
    _device, light2 = await add_device_with_light(
        hass, env.source_entry, "lamp2", "Desk lamp"
    )
    await advance(hass, freezer, timedelta(seconds=6))
    assert hass.states.get("text.desk_lamp_timer") is not None
    # removing it cleans up our entities
    er.async_get(hass).async_remove(light2.entity_id)
    await advance(hass, freezer, timedelta(seconds=6))
    assert er.async_get(hass).async_get("text.desk_lamp_timer") is None


async def test_multi_entity_device_and_exclusions(hass: HomeAssistant, env: Env) -> None:
    ent_reg = er.async_get(hass)
    for n in (1, 2):
        ent_reg.async_get_or_create(
            "switch",
            "mqtt",
            f"strip_outlet{n}",
            device_id=env.device.id,
            config_entry=env.source_entry,
            has_entity_name=True,
            original_name=f"Outlet {n}",
        )
    # config entity: must be ignored
    from homeassistant.const import EntityCategory

    ent_reg.async_get_or_create(
        "switch",
        "mqtt",
        "child_lock",
        device_id=env.device.id,
        config_entry=env.source_entry,
        entity_category=EntityCategory.CONFIG,
        original_name="Child lock",
    )
    await setup_integration(hass, env)
    texts = [s.entity_id for s in hass.states.async_all("text")]
    assert sorted(texts) == [
        "text.lamp_light_timer",
        "text.lamp_outlet_1_timer",
        "text.lamp_outlet_2_timer",
    ]
    names = sorted(s.attributes["friendly_name"] for s in hass.states.async_all("text"))
    assert names == ["Lamp Light timer", "Lamp Outlet 1 timer", "Lamp Outlet 2 timer"]


async def test_exclude_label(hass: HomeAssistant, env: Env) -> None:
    er.async_get(hass).async_update_entity(env.light.entity_id, labels={"no_timer"})
    await setup_integration(hass, env, exclude_label="no_timer")
    assert not hass.states.async_all("text")


async def test_service(hass: HomeAssistant, env: Env, freezer: FrozenDateTimeFactory) -> None:
    await setup_integration(hass, env)
    await hass.services.async_call(
        DOMAIN,
        "set",
        {"entity_id": env.light.entity_id, "time": "5m", "action": "turn_on"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.lamp_timer_action").state == "turn_on"
    await advance(hass, freezer, timedelta(minutes=5, seconds=1))
    assert len(env.on_calls) == 1
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set", {"entity_id": "light.nope", "time": "5m"}, blocking=True
        )
