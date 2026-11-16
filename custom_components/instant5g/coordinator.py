"""Polls one device.

The device runs on solar power and switches off every night. Being unreachable
is therefore normal: it is returned as data (status None), not raised, so Home
Assistant logs no errors and the entities become unavailable. Polls back off
while the device is away and return to the configured interval when it answers.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import Instant5GClient, Instant5GError
from .const import (
    CONF_ADDRESS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_S,
    DOMAIN,
    MAX_BACKOFF_S,
    RERESOLVE_AFTER_FAILURES,
)
from .energy_split import EnergySplit, apportion
from .models import Status

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# The split changes with every 0.1 kWh; writing it at most this often is plenty.
SAVE_DELAY_S = 60

Resolver = Callable[[HomeAssistant, str], Awaitable[str | None]]


@dataclass(frozen=True)
class Instant5GData:
    """Latest poll result: status None while the device is unreachable."""

    status: Status | None
    split: EnergySplit


def energy_store(hass: HomeAssistant, entry_id: str) -> Store[dict]:
    """Where one device's per-input energy split survives restarts."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.energy")


def firmware_text(image: str | None, inverter: str | None) -> str | None:
    """Device-info firmware line: board image, plus the inverter's firmware when known."""
    if image is None:
        return None
    return image if inverter is None else f"{image} (inverter {inverter})"


class Instant5GCoordinator(DataUpdateCoordinator[Instant5GData]):
    """One status request per poll; never parallel."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: Instant5GClient,
        resolver: Resolver,
    ) -> None:
        """Set up polling for one device."""
        self._base_interval = timedelta(
            seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_S)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=client.host_name or DOMAIN,
            update_interval=self._base_interval,
        )
        self.client = client
        self._resolver = resolver
        self._failures = 0
        self._split = EnergySplit()
        self._store = energy_store(hass, entry.entry_id)
        self._firmware: str | None = None
        self._inverter_version: str | None = None

    async def async_load(self) -> None:
        """Restore the per-input energy split saved before the last restart."""
        self._split = EnergySplit.from_dict(await self._store.async_load())

    async def _async_update_data(self) -> Instant5GData:
        try:
            status = await self.client.async_get_status()
        except Instant5GError as err:
            status = await self._async_handle_failure(err)
        if status is None:
            return Instant5GData(None, self._split)

        if self._failures:
            _LOGGER.info("%s is reachable again", self.name)
        self._failures = 0
        self.update_interval = self._base_interval
        if not status.stale:
            self._update_split(status)
        self._update_device_info(status)
        return Instant5GData(status, self._split)

    async def _async_handle_failure(self, err: Instant5GError) -> Status | None:
        """Re-resolve after repeated failures; otherwise back off. Returns a status on retry."""
        self._failures += 1
        _LOGGER.debug("%s: no status (%s), failure %d", self.name, err, self._failures)
        if self._failures >= RERESOLVE_AFTER_FAILURES and self.client.host_name:
            address = await self._resolver(self.hass, self.client.host_name)
            if address is not None and address != self.client.address:
                _LOGGER.debug("%s: address changed to %s", self.name, address)
                self.client.address = address
                self.hass.config_entries.async_update_entry(
                    self.config_entry, data={**self.config_entry.data, CONF_ADDRESS: address}
                )
                try:
                    return await self.client.async_get_status()
                except Instant5GError as retry_err:
                    _LOGGER.debug("%s: new address failed too (%s)", self.name, retry_err)

        if self._failures == 1:
            _LOGGER.info("%s is not reachable (normal at night: it runs on solar power)", self.name)
        backoff = self._base_interval.total_seconds() * 2**self._failures
        self.update_interval = timedelta(seconds=min(backoff, MAX_BACKOFF_S))
        return None

    def _update_split(self, status: Status) -> None:
        split = apportion(
            self._split, status.energy_kwh, status.input1_power_w, status.input2_power_w
        )
        if split != self._split:
            self._split = split
            self._store.async_delay_save(self._split.as_dict, SAVE_DELAY_S)

    def _update_device_info(self, status: Status) -> None:
        """Keep the device page's firmware line current (inverter version is null when stale)."""
        if status.inverter_version is not None:
            self._inverter_version = status.inverter_version
        firmware = firmware_text(status.board_image, self._inverter_version)
        if firmware is None or firmware == self._firmware or self.client.host_name is None:
            return
        self._firmware = firmware
        registry = dr.async_get(self.hass)
        device = registry.async_get_device(identifiers={(DOMAIN, self.client.host_name)})
        if device is not None and device.sw_version != firmware:
            registry.async_update_device(device.id, sw_version=firmware)

    @property
    def firmware(self) -> str | None:
        """Firmware line for the device info."""
        return self._firmware
