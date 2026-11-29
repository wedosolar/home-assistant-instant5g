"""Keeps one device's data current: push reports where the firmware has them, polls.

The device runs on solar power and switches off every night. Being unreachable
is therefore normal: it is returned as data (status None), not raised, so Home
Assistant logs no errors and the entities become unavailable. Polls back off
while the device is away and return to the configured interval when it answers.

Firmware 2.0.5 and later push reports (push.py). While they arrive, polling
drops to a slow safety poll (SAFETY_POLL_S) for what the reports do not carry;
when they stop (silence, an unanswered renewal, night) polling takes over again
at once and subscribing goes on every 5 minutes.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import Instant5GClient, Instant5GError, pick_address
from .const import (
    CONF_ADDRESS,
    CONF_MDNS_NAME,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_S,
    DOMAIN,
    MAX_BACKOFF_S,
    RERESOLVE_AFTER_FAILURES,
    SAFETY_POLL_S,
)
from .energy_split import EnergySplit, apportion
from .models import Status
from .push import Report
from .push_hub import PushDevice

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
# The split changes with every 0.1 kWh; writing it at most this often is plenty.
SAVE_DELAY_S = 60

# All of a device's IPv6 addresses by its name; [] when it does not answer.
Resolver = Callable[[HomeAssistant, str], Awaitable[list[str]]]


@dataclass(frozen=True)
class Instant5GData:
    """Latest poll or push result: status None while the device is unreachable."""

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
        # The last status, also overnight: a push report fills in from it.
        self._last_status: Status | None = None
        self._push: PushDevice | None = None

    async def async_load(self) -> None:
        """Restore the per-input energy split saved before the last restart."""
        self._split = EnergySplit.from_dict(await self._store.async_load())

    async def _async_update_data(self) -> Instant5GData:
        try:
            status = await self.client.async_get_status()
        except Instant5GError as err:
            if self._push_healthy and self.data is not None:
                _LOGGER.debug("%s: no status (%s), push reports still arrive", self.name, err)
                return self.data
            status = await self._async_handle_failure(err)
        if status is None:
            return Instant5GData(None, self._split)

        if self._failures:
            _LOGGER.info("%s is reachable again", self.name)
        self._failures = 0
        self._last_status = status
        if not status.stale:
            self._update_split(status)
        self._update_device_info(status)
        await self._async_update_push(status)
        self.update_interval = self._interval()
        return Instant5GData(status, self._split)

    @property
    def _push_healthy(self) -> bool:
        return self._push is not None and self._push.healthy

    def _interval(self) -> timedelta:
        """Poll interval while the device answers."""
        return timedelta(seconds=SAFETY_POLL_S) if self._push_healthy else self._base_interval

    async def _async_update_push(self, status: Status) -> None:
        """Start, keep or stop push as the device's firmware says."""
        if self._push is not None and self._push.port != status.push_port:
            self._stop_push()
        if status.push_port is None:
            return
        if self._push is not None:
            self._push.set_address(self.client.address)
            self._push.request_now()
            return
        push = PushDevice(self.hass, self.name, self.client.address, status.push_port, self)
        if not await push.async_start():
            return
        self._push = push
        self.hass.async_create_task(self._async_learn_addresses())

    async def _async_learn_addresses(self) -> None:
        """Reports may come from any of the device's addresses."""
        addresses = await self._async_resolve()
        if self._push is not None:
            self._push.add_addresses(addresses)

    async def _async_resolve(self) -> list[str]:
        """The device's addresses by the name it was last advertised under, else its base
        name (the SRP fallback name comes and goes with name conflicts)."""
        names = [self.config_entry.data.get(CONF_MDNS_NAME), self.client.host_name]
        for name in dict.fromkeys(n for n in names if n):
            if addresses := await self._resolver(self.hass, name):
                return addresses
        return []

    def _stop_push(self) -> None:
        if self._push is not None:
            self._push.stop()
            self._push = None

    @callback
    def push_report(self, report: Report, restarted: bool) -> None:
        """A report: update the data like a poll would, without polling."""
        if self._last_status is None:
            return
        status = self._last_status.with_report(report)
        self._last_status = status
        if not status.stale:
            self._update_split(status)
        if restarted or self._failures or self.data is None or self.data.status is None:
            # Back from the night or rebooted (maybe with new firmware): poll for the rest,
            # which also ends the back-off.
            self.hass.async_create_task(self.async_request_refresh())
        else:
            self.update_interval = self._interval()
        self.data = Instant5GData(status, self._split)
        self.last_update_success = True
        self.async_update_listeners()

    @callback
    def push_lost(self) -> None:
        """Reports stopped: poll now, and at the configured interval from then on."""
        self.hass.async_create_task(self.async_request_refresh())

    def push_diagnostics(self) -> dict[str, Any]:
        """Push state for the diagnostics download."""
        if self._push is None:
            return {"supported": False}
        return {"supported": True, **self._push.as_dict()}

    async def async_shutdown(self) -> None:
        """Unsubscribe (the device has places for two subscribers only), then stop."""
        self._stop_push()
        await super().async_shutdown()

    async def _async_handle_failure(self, err: Instant5GError) -> Status | None:
        """Re-resolve after repeated failures; otherwise back off. Returns a status on retry."""
        self._failures += 1
        _LOGGER.debug("%s: no status (%s), failure %d", self.name, err, self._failures)
        if self._failures >= RERESOLVE_AFTER_FAILURES and self.client.host_name:
            addresses = await self._async_resolve()
            if self._push is not None:
                self._push.add_addresses(addresses)
            address = pick_address(addresses)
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
