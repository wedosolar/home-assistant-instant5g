"""WeDoSolar Instant 5G: local, read-only monitoring over Thread."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import Instant5GClient
from .const import CONF_ADDRESS, CONF_HOST_NAME
from .coordinator import Instant5GCoordinator, energy_store
from .discovery import async_resolve_addresses

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

type Instant5GConfigEntry = ConfigEntry[Instant5GCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: Instant5GConfigEntry) -> bool:
    """Start polling (and push, if the firmware has it). Succeeds at night too."""
    client = Instant5GClient(
        async_get_clientsession(hass), entry.data[CONF_ADDRESS], entry.data[CONF_HOST_NAME]
    )
    coordinator = Instant5GCoordinator(hass, entry, client, async_resolve_addresses)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Instant5GConfigEntry) -> bool:
    """Stop polling; the coordinator's shutdown ends the push subscription."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the saved per-input energy split with the device."""
    await energy_store(hass, entry.entry_id).async_remove()
