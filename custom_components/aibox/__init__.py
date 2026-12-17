"""AI Box (助手盒子): let the family's voice robot control the entities you choose.

Home Assistant connects out to the AI Box home connector over a WebSocket, so nothing has
to be opened to the internet. Only entities picked in the options are visible to AI Box.
"""

from __future__ import annotations

from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .bridge import AuthRejected, Bridge, TunnelClient
from .const import CONF_EXPOSED, CONF_TOKEN, CONF_TUNNEL_URL

type AiboxConfigEntry = ConfigEntry[TunnelClient]

_REJECTED = {401, 403, 4401}


class _HassAdapter:
    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    def state(self, entity_id: str) -> dict[str, Any] | None:
        st = self._hass.states.get(entity_id)
        if st is None:
            return None
        return {"entity_id": st.entity_id, "state": st.state, "attributes": dict(st.attributes)}

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None:
        await self._hass.services.async_call(
            domain, service, data, blocking=True, context=Context()
        )


class _Socket:
    """aiohttp WebSocket -> bridge.Socket; a close with 4401 means we were unbound."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self._ws = ws

    async def send_str(self, data: str) -> None:
        await self._ws.send_str(data)

    async def receive_str(self) -> str:
        msg = await self._ws.receive()
        if msg.type == aiohttp.WSMsgType.TEXT:
            return msg.data
        if self._ws.close_code in _REJECTED:
            raise AuthRejected
        raise ConnectionError(f"tunnel closed ({self._ws.close_code})")

    async def close(self) -> None:
        await self._ws.close()


async def async_setup_entry(hass: HomeAssistant, entry: AiboxConfigEntry) -> bool:
    session = async_get_clientsession(hass)

    async def connect() -> _Socket:
        try:
            ws = await session.ws_connect(
                entry.data[CONF_TUNNEL_URL],
                headers={"Authorization": f"Bearer {entry.data[CONF_TOKEN]}"},
                heartbeat=30,
            )
        except aiohttp.WSServerHandshakeError as err:
            if err.status in _REJECTED:
                raise AuthRejected from err
            raise
        return _Socket(ws)

    bridge = Bridge(_HassAdapter(hass), entry.options.get(CONF_EXPOSED, []))
    client = TunnelClient(bridge, connect, ha_version=HA_VERSION)
    entry.runtime_data = client
    entry.async_create_background_task(hass, client.run_forever(), "aibox_tunnel")
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: AiboxConfigEntry) -> None:
    client = entry.runtime_data
    client.bridge.set_exposed(entry.options.get(CONF_EXPOSED, []))
    await client.push_entities()


async def async_unload_entry(hass: HomeAssistant, entry: AiboxConfigEntry) -> bool:
    # The tunnel task (entry.async_create_background_task) is cancelled on unload.
    return True
