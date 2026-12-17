"""Bind Home Assistant to an AI Box household with the code from the AI Box console."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .bridge import EXPOSABLE_DOMAINS, url_is_safe
from .const import (
    CONF_CODE,
    CONF_CONNECTOR_URL,
    CONF_EXPOSED,
    CONF_HOUSEHOLD_ID,
    CONF_TOKEN,
    CONF_TUNNEL_URL,
    DEFAULT_CONNECTOR_URL,
    DOMAIN,
)


class AiboxConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            base = user_input[CONF_CONNECTOR_URL].strip().rstrip("/")
            bound: Any = None
            if not url_is_safe(base, "https"):
                errors["base"] = "insecure_url"
            else:
                bound = await self._bind(base, user_input[CONF_CODE].strip(), errors)
            if not errors:
                if not isinstance(bound, dict) or not all(
                    isinstance(bound.get(k), str) and bound.get(k)
                    for k in (CONF_HOUSEHOLD_ID, CONF_TOKEN, CONF_TUNNEL_URL)
                ):
                    errors["base"] = "bad_response"
                elif not url_is_safe(bound[CONF_TUNNEL_URL], "wss"):
                    errors["base"] = "insecure_url"
            if not errors:
                await self.async_set_unique_id(bound[CONF_HOUSEHOLD_ID])
                self._abort_if_unique_id_configured(
                    updates={CONF_TOKEN: bound[CONF_TOKEN], CONF_TUNNEL_URL: bound[CONF_TUNNEL_URL]}
                )
                return self.async_create_entry(
                    title="AI Box 助手盒子",
                    data={
                        CONF_CONNECTOR_URL: base,
                        CONF_TOKEN: bound[CONF_TOKEN],
                        CONF_TUNNEL_URL: bound[CONF_TUNNEL_URL],
                        CONF_HOUSEHOLD_ID: bound[CONF_HOUSEHOLD_ID],
                    },
                    options={CONF_EXPOSED: []},
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_CONNECTOR_URL, default=DEFAULT_CONNECTOR_URL): str,
                vol.Required(CONF_CODE): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def _bind(self, base: str, code: str, errors: dict[str, str]) -> Any:
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                f"{base}/ha/v1/bind",
                json={"code": code},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 429:
                    errors["base"] = "too_many_attempts"
                elif resp.status >= 400:
                    errors["base"] = "invalid_code"
                else:
                    return await resp.json()
        except (aiohttp.ClientError, TimeoutError, ValueError):
            errors["base"] = "cannot_connect"
        return None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AiboxOptionsFlow()


class AiboxOptionsFlow(OptionsFlow):
    """Pick the entities AI Box may see and control."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={CONF_EXPOSED: user_input[CONF_EXPOSED]})
        current = self.config_entry.options.get(CONF_EXPOSED, [])
        schema = vol.Schema(
            {
                vol.Optional(CONF_EXPOSED, default=current): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=sorted(EXPOSABLE_DOMAINS), multiple=True)
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
