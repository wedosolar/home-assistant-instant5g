"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.instant5g.const import (
    CONF_ADDRESS,
    CONF_HOST_NAME,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)

from .const import ADDRESS, DAY_STATUS, HOST_NAME, STATUS_URL


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> Generator[None]:
    """Let Home Assistant load the integration from custom_components/."""
    yield


@pytest.fixture(autouse=True)
def no_real_zeroconf(mock_async_zeroconf: MagicMock) -> Generator[None]:
    """The integration depends on zeroconf; never touch the real network in tests."""
    yield


@pytest.fixture
def resolver() -> Generator[AsyncMock]:
    """Address resolution by name; by default the device is not found."""
    with patch(
        "custom_components.instant5g.async_resolve_address", AsyncMock(return_value=None)
    ) as mock:
        yield mock


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """A configured device."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=HOST_NAME,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS},
        options={CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_entry(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
) -> MockConfigEntry:
    """The device set up with a daytime answer."""
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def entity_registry_enabled_by_default() -> Generator[None]:
    """Create entities that are disabled by default as enabled."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        return_value=True,
        new_callable=PropertyMock,
    ):
        yield
