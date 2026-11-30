"""Config and options flow."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    LabelSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_CANCEL_ON_MANUAL,
    CONF_CATCH_UP_MINUTES,
    CONF_DOMAINS,
    CONF_EXCLUDE_INTEGRATIONS,
    CONF_EXCLUDE_LABEL,
    DEFAULT_CANCEL_ON_MANUAL,
    DEFAULT_CATCH_UP_MINUTES,
    DEFAULT_DOMAINS,
    DOMAIN,
    SUPPORTED_DOMAINS,
)


def _schema(hass: HomeAssistant, current: dict[str, Any]) -> vol.Schema:
    domains = current.get(CONF_DOMAINS, DEFAULT_DOMAINS)
    integrations = sorted(
        {
            e.platform
            for e in er.async_get(hass).entities.values()
            if e.domain in SUPPORTED_DOMAINS and e.platform != DOMAIN
        }
        | set(current.get(CONF_EXCLUDE_INTEGRATIONS, []))
    )
    fields: dict[Any, Any] = {
        vol.Required(CONF_DOMAINS, default=domains): SelectSelector(
            SelectSelectorConfig(
                options=SUPPORTED_DOMAINS,
                multiple=True,
                mode=SelectSelectorMode.LIST,
                translation_key="domains",
            )
        ),
        vol.Optional(
            CONF_EXCLUDE_INTEGRATIONS,
            default=current.get(CONF_EXCLUDE_INTEGRATIONS, []),
        ): SelectSelector(
            SelectSelectorConfig(
                options=integrations,
                multiple=True,
                mode=SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        ),
    }
    label_key = (
        vol.Optional(
            CONF_EXCLUDE_LABEL,
            description={"suggested_value": current.get(CONF_EXCLUDE_LABEL)},
        )
    )
    fields[label_key] = LabelSelector()
    fields[
        vol.Required(
            CONF_CANCEL_ON_MANUAL,
            default=current.get(CONF_CANCEL_ON_MANUAL, DEFAULT_CANCEL_ON_MANUAL),
        )
    ] = BooleanSelector()
    fields[
        vol.Required(
            CONF_CATCH_UP_MINUTES,
            default=current.get(CONF_CATCH_UP_MINUTES, DEFAULT_CATCH_UP_MINUTES),
        )
    ] = NumberSelector(
        NumberSelectorConfig(
            min=0, max=1440, step=1, mode=NumberSelectorMode.BOX,
            unit_of_measurement="min",
        )
    )
    return vol.Schema(fields)


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    data = dict(user_input)
    data[CONF_CATCH_UP_MINUTES] = int(data.get(CONF_CATCH_UP_MINUTES, 0))
    if not data.get(CONF_EXCLUDE_LABEL):
        data.pop(CONF_EXCLUDE_LABEL, None)
    return data


class DeviceTimerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Only step."""
        if user_input is not None:
            return self.async_create_entry(
                title="Device Timer", data={}, options=_clean(user_input)
            )
        return self.async_show_form(step_id="user", data_schema=_schema(self.hass, {}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Options."""
        return DeviceTimerOptionsFlow()


class DeviceTimerOptionsFlow(OptionsFlow):
    """Options flow (the entry reloads via its update listener)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit options."""
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        return self.async_show_form(
            step_id="init",
            data_schema=_schema(self.hass, dict(self.config_entry.options)),
        )
