"""Finding a device's current address by its stable wds-… name (mDNS / SRP)."""

from __future__ import annotations

import logging

from homeassistant.components import zeroconf
from homeassistant.core import HomeAssistant
from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from .api import pick_address
from .const import SERVICE_TYPE

_LOGGER = logging.getLogger(__name__)

RESOLVE_TIMEOUT_MS = 3000


async def async_resolve_address(hass: HomeAssistant, host_name: str) -> str | None:
    """The device's LAN-reachable IPv6 address, or None if it does not answer now."""
    aiozc = await zeroconf.async_get_async_instance(hass)
    info = AsyncServiceInfo(SERVICE_TYPE, f"{host_name}.{SERVICE_TYPE}")
    if not await info.async_request(aiozc.zeroconf, RESOLVE_TIMEOUT_MS):
        _LOGGER.debug("%s: not found by mDNS", host_name)
        return None
    return pick_address(info.parsed_addresses(IPVersion.V6Only))
