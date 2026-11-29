"""Setup, unload, removal, options reload, diagnostics, address resolution."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.instant5g.const import CONF_SCAN_INTERVAL, DOMAIN
from custom_components.instant5g.discovery import (
    async_resolve_address,
    async_resolve_addresses,
)

from .const import ADDRESS, DAY_STATUS, HOST_NAME, STALE_STATUS, STATUS_URL

POWER = f"sensor.{HOST_NAME.replace('-', '_')}_total_power"


async def test_setup_at_night_succeeds_quietly(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(POWER).state == STATE_UNAVAILABLE
    assert not [
        r for r in caplog.records if r.levelname in ("WARNING", "ERROR") and "instant5g" in r.name
    ]


async def test_unload(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(setup_entry.entry_id)
    assert setup_entry.state is ConfigEntryState.NOT_LOADED


async def test_remove_deletes_saved_split(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    with patch("custom_components.instant5g.coordinator.Store.async_remove") as remove:
        await hass.config_entries.async_remove(setup_entry.entry_id)
    remove.assert_awaited_once()


async def test_options_change_reloads_with_new_interval(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    result = await hass.config_entries.options.async_init(setup_entry.entry_id)
    await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SCAN_INTERVAL: 120})
    await hass.async_block_till_done()
    assert setup_entry.runtime_data.update_interval == timedelta(seconds=120)


async def test_inverter_version_kept_while_stale(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json={**STALE_STATUS, "image": "2.0.5+0"})
    await setup_entry.runtime_data.async_refresh()
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, HOST_NAME)})
    assert device.sw_version == "2.0.5+0 (inverter 2.2)"


async def test_diagnostics(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
) -> None:
    diag = await get_diagnostics_for_config_entry(hass, hass_client, setup_entry)
    assert diag["entry"]["data"] == {"host_name": HOST_NAME, "address": ADDRESS}
    assert diag["entry"]["options"] == {CONF_SCAN_INTERVAL: 30}
    assert diag["status"] == DAY_STATUS
    assert diag["energy_split"]["baseline_kwh"] == 562.3
    assert diag["poll_interval_s"] == 30


async def test_resolve_address_picks_lan_address(hass: HomeAssistant) -> None:
    info = MagicMock()
    info.async_request = AsyncMock(return_value=True)
    info.parsed_addresses.return_value = ["fe80::1", ADDRESS]
    with patch("custom_components.instant5g.discovery.AsyncServiceInfo", return_value=info) as cls:
        assert await async_resolve_address(hass, HOST_NAME) == ADDRESS
    cls.assert_called_once_with("_mbap._tcp.local.", f"{HOST_NAME}._mbap._tcp.local.")


async def test_resolve_address_not_found(hass: HomeAssistant) -> None:
    info = MagicMock()
    info.async_request = AsyncMock(return_value=False)
    with patch("custom_components.instant5g.discovery.AsyncServiceInfo", return_value=info):
        assert await async_resolve_address(hass, HOST_NAME) is None


async def test_resolve_addresses_lists_all_ipv6_addresses(hass: HomeAssistant) -> None:
    info = MagicMock()
    info.async_request = AsyncMock(return_value=True)
    info.parsed_addresses.return_value = ["fe80::1%3", ADDRESS, "FD12:3456:789A:1:0:0:0:43", "x"]
    with patch("custom_components.instant5g.discovery.AsyncServiceInfo", return_value=info):
        assert await async_resolve_addresses(hass, HOST_NAME) == [
            "fe80::1",
            ADDRESS,
            "fd12:3456:789a:1::43",
        ]
    info.async_request = AsyncMock(return_value=False)
    with patch("custom_components.instant5g.discovery.AsyncServiceInfo", return_value=info):
        assert await async_resolve_addresses(hass, HOST_NAME) == []
