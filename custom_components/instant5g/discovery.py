"""Finding a device's current addresses by its stable wds-… name (mDNS / SRP)."""

from __future__ import annotations

import ipaddress
import logging

from homeassistant.components import zeroconf
from homeassistant.core import HomeAssistant
from zeroconf import IPVersion
from zeroconf.asyncio import AsyncServiceInfo

from .api import pick_address
from .const import SERVICE_TYPE

_LOGGER = logging.getLogger(__name__)

RESOLVE_TIMEOUT_MS = 3000


async def async_resolve_addresses(hass: HomeAssistant, host_name: str) -> list[str]:
    """All IPv6 addresses the device announces (normalised, scope dropped); [] if none now."""
    aiozc = await zeroconf.async_get_async_instance(hass)
    info = AsyncServiceInfo(SERVICE_TYPE, f"{host_name}.{SERVICE_TYPE}")
    if not await info.async_request(aiozc.zeroconf, RESOLVE_TIMEOUT_MS):
        _LOGGER.debug("%s: not found by mDNS", host_name)
        return []
    addresses = []
    for text in info.parsed_addresses(IPVersion.V6Only):
        try:
            addresses.append(ipaddress.IPv6Address(text.split("%", 1)[0]).compressed)
        except ValueError:
            continue
    return addresses


async def async_resolve_address(hass: HomeAssistant, host_name: str) -> str | None:
    """The device's LAN-reachable IPv6 address, or None if it does not answer now."""
    return pick_address(await async_resolve_addresses(hass, host_name))
