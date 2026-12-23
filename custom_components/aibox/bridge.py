"""Tunnel to the AI Box home connector, independent of Home Assistant (unit-testable).

Protocol: docs/reference/architecture/ha-tunnel.md in the assistance repo. This module must not
import homeassistant or use relative imports; __init__.py adapts it to HA.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Protocol
from urllib.parse import urlsplit

_LOGGER = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
MAX_BACKOFF_S = 300.0

# What the connector may ask for, per domain. Anything else is refused here, even if the
# connector (or someone holding its token) asks for it.
ALLOWED_SERVICES: dict[str, frozenset[str]] = {
    "light": frozenset({"turn_on", "turn_off", "toggle"}),
    "switch": frozenset({"turn_on", "turn_off", "toggle"}),
    "input_boolean": frozenset({"turn_on", "turn_off", "toggle"}),
    "fan": frozenset({"turn_on", "turn_off", "toggle", "set_percentage"}),
    "humidifier": frozenset({"turn_on", "turn_off", "toggle"}),
    "media_player": frozenset({"turn_on", "turn_off", "toggle", "media_stop"}),
    "climate": frozenset({"turn_on", "turn_off", "toggle", "set_temperature"}),
    "water_heater": frozenset({"turn_on", "turn_off", "set_temperature"}),
    "cover": frozenset({"open_cover", "close_cover", "stop_cover", "toggle", "set_cover_position"}),
    "valve": frozenset({"open_valve", "close_valve"}),
    "lock": frozenset({"lock", "unlock", "open"}),
    "scene": frozenset({"turn_on"}),
    "script": frozenset({"turn_on", "turn_off"}),
    "vacuum": frozenset({"start", "stop", "return_to_base"}),
    "alarm_control_panel": frozenset({"alarm_arm_away", "alarm_disarm"}),
}
ALLOWED_DATA = frozenset({"entity_id", "brightness_pct", "percentage", "temperature", "position"})
EXPOSABLE_DOMAINS = frozenset(ALLOWED_SERVICES) | {"sensor", "binary_sensor"}


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def url_is_safe(url: str, secure_scheme: str) -> bool:
    """Tokens travel in the clear over http/ws: allow that only for a connector on this host."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    if not host:
        return False
    if parts.scheme == secure_scheme:
        return True
    insecure = {"https": "http", "wss": "ws"}[secure_scheme]
    return parts.scheme == insecure and host in _LOCAL_HOSTS


class HomeAdapter(Protocol):
    def state(self, entity_id: str) -> dict[str, Any] | None:
        """{"entity_id", "state", "attributes"} or None."""
        ...

    async def call_service(self, domain: str, service: str, data: dict[str, Any]) -> None: ...


class RequestError(Exception):
    pass


class Bridge:
    """Answers connector requests for the exposed entities only."""

    def __init__(self, adapter: HomeAdapter, exposed: Iterable[str]) -> None:
        self._home = adapter
        self.exposed: frozenset[str] = frozenset(exposed)

    def entities(self) -> list[dict[str, Any]]:
        return [s for e in sorted(self.exposed) if (s := self._home.state(e)) is not None]

    async def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        req_id = msg.get("id")
        if isinstance(req_id, bool) or not isinstance(req_id, int):
            return None
        try:
            result = await self._dispatch(msg)
        except RequestError as err:
            return {"id": req_id, "ok": False, "error": str(err)}
        except Exception as err:  # a failing HA service must not kill the tunnel
            _LOGGER.warning("AI Box request failed: %s", type(err).__name__)
            return {"id": req_id, "ok": False, "error": type(err).__name__}
        return {"id": req_id, "ok": True, "result": result}

    async def _dispatch(self, msg: dict[str, Any]) -> Any:
        kind = msg.get("type")
        if kind == "list_entities":
            return self.entities()
        if kind == "get_state":
            entity_id = msg.get("entity_id")
            if not isinstance(entity_id, str) or entity_id not in self.exposed:
                return None
            return self._home.state(entity_id)
        if kind == "call_service":
            return await self._call_service(msg)
        raise RequestError(f"unknown request {kind!r}")

    async def _call_service(self, msg: dict[str, Any]) -> list:
        entity_id = msg.get("entity_id")
        domain, service = msg.get("domain"), msg.get("service")
        data = msg.get("data") or {}
        if not isinstance(entity_id, str) or entity_id not in self.exposed:
            raise RequestError("entity is not exposed to AI Box")
        if not isinstance(data, dict) or data.get("entity_id") != entity_id:
            raise RequestError("data.entity_id must equal entity_id")
        if domain != entity_id.split(".", 1)[0]:
            raise RequestError("domain does not match the entity")
        if service not in ALLOWED_SERVICES.get(domain, frozenset()):
            raise RequestError(f"{domain}.{service} is not allowed")
        extra = set(data) - ALLOWED_DATA
        if extra:
            raise RequestError(f"unsupported fields: {', '.join(sorted(extra))}")
        await self._home.call_service(domain, service, data)
        return []

    def set_exposed(self, exposed: Iterable[str]) -> None:
        self.exposed = frozenset(exposed)


class Socket(Protocol):
    async def send_str(self, data: str) -> None: ...

    async def receive_str(self) -> str: ...

    async def close(self) -> None: ...


Connect = Callable[[], Awaitable[Socket]]


class AuthRejected(Exception):
    """The connector refused our token (unbound in the console): stop retrying."""


class TunnelClient:
    def __init__(self, bridge: Bridge, connect: Connect, ha_version: str = "") -> None:
        self.bridge = bridge
        self._connect = connect
        self._ha_version = ha_version
        self._ws: Socket | None = None
        self.connected = False
        self._was_up = False

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._ws is not None:
            # HA attributes can hold datetimes, sets, enums...: never let one break the tunnel.
            await self._ws.send_str(json.dumps(payload, ensure_ascii=False, default=str))

    async def push_entities(self) -> None:
        """Tell the connector the exposed list changed (no-op while disconnected)."""
        with contextlib.suppress(Exception):
            await self._send({"type": "entities", "entities": self.bridge.entities()})

    async def run_once(self) -> None:
        """One connection: hello, then answer requests until the socket closes."""
        self._ws = await self._connect()
        self.connected = True
        try:
            await self._send(
                {
                    "type": "hello",
                    "version": PROTOCOL_VERSION,
                    "ha_version": self._ha_version,
                    "entities": self.bridge.entities(),
                }
            )
            self._was_up = True
            while True:
                raw = await self._ws.receive_str()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    reply = await self.bridge.handle(msg)
                    if reply is not None:
                        await self._send(reply)
        finally:
            self.connected = False
            ws, self._ws = self._ws, None
            with contextlib.suppress(Exception):
                await ws.close()

    async def run_forever(self, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        backoff = 1.0
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except AuthRejected:
                _LOGGER.error(
                    "AI Box connector rejected this Home Assistant; re-add the integration"
                )
                return
            except Exception as err:
                _LOGGER.info("AI Box tunnel dropped: %s", type(err).__name__)
            if self._was_up:  # we had a working connection: retry quickly
                self._was_up = False
                backoff = 1.0
            await sleep(backoff * (0.5 + random.random()))
            backoff = min(backoff * 2, MAX_BACKOFF_S)
