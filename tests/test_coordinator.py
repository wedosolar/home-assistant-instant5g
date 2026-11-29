"""Polling: night, back-off, address re-resolution, energy split persistence."""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.instant5g.api import Instant5GClient
from custom_components.instant5g.const import (
    CONF_ADDRESS,
    CONF_HOST_NAME,
    CONF_MDNS_NAME,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    MAX_BACKOFF_S,
)
from custom_components.instant5g.coordinator import Instant5GCoordinator
from custom_components.instant5g.energy_split import EnergySplit

from .const import (
    ADDRESS,
    DAY_STATUS,
    HOST_NAME,
    NEW_ADDRESS,
    NEW_STATUS_URL,
    STALE_STATUS,
    STATUS_URL,
    status,
)


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS},
        options={CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    return entry


def _coordinator(
    hass: HomeAssistant, entry: MockConfigEntry, resolver: AsyncMock | None = None
) -> Instant5GCoordinator:
    client = Instant5GClient(async_get_clientsession(hass), ADDRESS, HOST_NAME)
    return Instant5GCoordinator(hass, entry, client, resolver or AsyncMock(return_value=[ADDRESS]))


async def test_successful_poll(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    coordinator = _coordinator(hass, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data.status is not None
    assert coordinator.data.status.power_w == 0.2
    assert coordinator.update_interval == timedelta(seconds=30)
    assert aioclient_mock.call_count == 1


async def test_night_is_quiet_and_backs_off(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    resolver = AsyncMock(return_value=[])
    coordinator = _coordinator(hass, entry, resolver)
    caplog.set_level(logging.DEBUG)

    intervals = []
    for _ in range(8):
        await coordinator.async_refresh()
        intervals.append(coordinator.update_interval.total_seconds())

    # Offline is data, not an error: no failed-update state, no warning or error logs.
    assert coordinator.last_update_success
    assert coordinator.data.status is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    # One info line when it goes offline, not one per poll.
    offline_lines = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(offline_lines) == 1
    assert intervals == [60, 120, 240, 480, MAX_BACKOFF_S, MAX_BACKOFF_S, 600, 600]
    # One request per poll, never more.
    assert aioclient_mock.call_count == 8


async def test_back_online_resets_interval(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    coordinator = _coordinator(hass, entry, AsyncMock(return_value=[]))
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=120)

    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    await coordinator.async_refresh()
    assert coordinator.data.status is not None
    assert coordinator.update_interval == timedelta(seconds=30)


async def test_reresolves_after_failures_and_stores_new_address(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    aioclient_mock.get(NEW_STATUS_URL, json=DAY_STATUS)
    resolver = AsyncMock(return_value=["fe80::9", NEW_ADDRESS])
    coordinator = _coordinator(hass, entry, resolver)

    await coordinator.async_refresh()
    resolver.assert_not_called()  # one failure is not enough
    await coordinator.async_refresh()
    resolver.assert_awaited_once_with(hass, HOST_NAME)

    assert coordinator.data.status is not None
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS
    assert coordinator.update_interval == timedelta(seconds=30)


async def test_wrong_device_at_address_triggers_reresolve(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, status=403)
    resolver = AsyncMock(return_value=[ADDRESS])
    coordinator = _coordinator(hass, entry, resolver)
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    resolver.assert_awaited_once()
    # Same address again: no retry request.
    assert aioclient_mock.call_count == 2
    assert coordinator.data.status is None


async def test_energy_split_accumulates_and_skips_stale(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    coordinator = _coordinator(hass, entry)
    await coordinator.async_load()

    for reply in (
        status(energy_kwh=100.0),  # baseline
        status(energy_kwh=100.3, pv1_v=30.0, pv1_a=2.0, pv2_v=30.0, pv2_a=1.0),
        {**STALE_STATUS, "energy_kwh": 0.0},  # must not count as a reset
        status(energy_kwh=100.6, pv1_v=30.0, pv1_a=1.0, pv2_v=30.0, pv2_a=1.0),
    ):
        aioclient_mock.clear_requests()
        aioclient_mock.get(STATUS_URL, json=reply)
        await coordinator.async_refresh()

    split = coordinator.data.split
    assert split.baseline_kwh == 100.6
    assert split.input1_kwh == pytest.approx(0.2 + 0.15)
    assert split.input2_kwh == pytest.approx(0.1 + 0.15)


async def test_energy_split_is_restored(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    saved = EnergySplit(baseline_kwh=100.0, input1_kwh=5.0, input2_kwh=6.0)
    with patch(
        "custom_components.instant5g.coordinator.Store.async_load",
        return_value=saved.as_dict(),
    ):
        coordinator = _coordinator(hass, entry)
        await coordinator.async_load()

    aioclient_mock.get(STATUS_URL, json=status(energy_kwh=100.2, pv1_a=0.1, pv2_a=0.1))
    await coordinator.async_refresh()
    assert coordinator.data.split.input1_kwh == pytest.approx(5.1)
    assert coordinator.data.split.input2_kwh == pytest.approx(6.1)


async def test_energy_split_is_saved(
    hass: HomeAssistant, entry: MockConfigEntry, aioclient_mock: AiohttpClientMocker
) -> None:
    coordinator = _coordinator(hass, entry)
    await coordinator.async_load()
    aioclient_mock.get(STATUS_URL, json=status(energy_kwh=100.0))
    with patch("custom_components.instant5g.coordinator.Store.async_delay_save") as delay_save:
        await coordinator.async_refresh()
    delay_save.assert_called_once()
    data_func = delay_save.call_args.args[0]
    assert data_func() == EnergySplit(baseline_kwh=100.0).as_dict()


async def test_reresolves_by_the_advertised_fallback_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    fallback = f"{HOST_NAME}-5e6f"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS, CONF_MDNS_NAME: fallback},
        options={CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    # 403: the address now belongs to something else.
    aioclient_mock.get(STATUS_URL, status=403)
    aioclient_mock.get(NEW_STATUS_URL, json={**DAY_STATUS, "host": HOST_NAME})
    found = {fallback: [NEW_ADDRESS]}
    resolver = AsyncMock(side_effect=lambda _hass, name: found.get(name, []))
    coordinator = _coordinator(hass, entry, resolver)
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert resolver.await_args_list[0].args == (hass, fallback)
    assert coordinator.data.status is not None
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS


async def test_reresolves_by_base_name_when_the_fallback_is_gone(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    fallback = f"{HOST_NAME}-5e6f"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS, CONF_MDNS_NAME: fallback},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    aioclient_mock.get(NEW_STATUS_URL, json=DAY_STATUS)
    found = {HOST_NAME: [NEW_ADDRESS]}
    resolver = AsyncMock(side_effect=lambda _hass, name: found.get(name, []))
    coordinator = _coordinator(hass, entry, resolver)
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert [c.args[1] for c in resolver.await_args_list] == [fallback, HOST_NAME]
    assert coordinator.data.status is not None
