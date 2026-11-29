"""Config flow: zeroconf, manual, options."""

from __future__ import annotations

from ipaddress import ip_address
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.instant5g.const import (
    CONF_ADDRESS,
    CONF_HOST_NAME,
    CONF_MDNS_NAME,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    SETUP_PAGE_URL,
)

from .const import ADDRESS, DAY_STATUS, HOST_NAME, NEW_ADDRESS, STATUS_URL

RESOLVE = "custom_components.instant5g.config_flow.async_resolve_address"


def _discovery(
    name: str = HOST_NAME, addresses: tuple[str, ...] = ("fe80::1", ADDRESS)
) -> ZeroconfServiceInfo:
    ips = [ip_address(a) for a in addresses]
    return ZeroconfServiceInfo(
        ip_address=ips[0],
        ip_addresses=ips,
        hostname=f"{name}.local.",
        name=f"{name}._mbap._tcp.local.",
        port=502,
        type="_mbap._tcp.local.",
        properties={"id": name.removeprefix("wds-")},
    )


@pytest.fixture(autouse=True)
def no_setup() -> object:
    with patch("custom_components.instant5g.async_setup_entry", return_value=True) as mock:
        yield mock


async def _start_zeroconf(hass: HomeAssistant, info: ZeroconfServiceInfo) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=info
    )


async def test_zeroconf_confirm_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    result = await _start_zeroconf(hass, _discovery())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": HOST_NAME}

    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST_NAME
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: HOST_NAME,
    }
    assert result["options"] == {CONF_SCAN_INTERVAL: 30}
    assert result["result"].unique_id == HOST_NAME
    # Validation is one request, with the address literal as Host.
    assert aioclient_mock.call_count == 1
    assert aioclient_mock.mock_calls[0][3]["Host"] == f"[{ADDRESS}]"


async def test_zeroconf_confirm_device_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    result = await _start_zeroconf(hass, _discovery())
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_zeroconf_rediscovery_updates_address(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    result = await _start_zeroconf(hass, _discovery(addresses=(NEW_ADDRESS,)))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS


FALLBACK = f"{HOST_NAME}-5e6f"


async def test_zeroconf_fallback_name_is_the_base_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # Advertised under the SRP fallback name, the device calls itself by its base name.
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    result = await _start_zeroconf(hass, _discovery(name=FALLBACK))
    assert result["description_placeholders"] == {"name": HOST_NAME}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST_NAME
    assert result["result"].unique_id == HOST_NAME
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: FALLBACK,
    }
    assert aioclient_mock.mock_calls[0][3]["Host"] == f"[{ADDRESS}]"


@pytest.mark.parametrize(("first", "second"), [(HOST_NAME, FALLBACK), (FALLBACK, HOST_NAME)])
async def test_rediscovery_under_the_other_name_updates_the_same_entry(
    hass: HomeAssistant, first: str, second: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS, CONF_MDNS_NAME: first},
    )
    entry.add_to_hass(hass)
    result = await _start_zeroconf(hass, _discovery(name=second, addresses=(NEW_ADDRESS,)))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == NEW_ADDRESS
    assert entry.data[CONF_MDNS_NAME] == second
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_manual_by_fallback_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    with patch(RESOLVE, AsyncMock(return_value=ADDRESS)) as resolve:
        result = await _manual(hass, FALLBACK)
    resolve.assert_awaited_once_with(hass, FALLBACK)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == HOST_NAME
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: FALLBACK,
    }


async def test_manual_by_address_with_fallback_name_reported(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json={**DAY_STATUS, "host": FALLBACK})
    result = await _manual(hass, ADDRESS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == HOST_NAME
    assert result["title"] == HOST_NAME
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: FALLBACK,
    }


async def test_zeroconf_ignores_other_names(hass: HomeAssistant) -> None:
    result = await _start_zeroconf(hass, _discovery(name="plc-12345678"))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_instant5g"


async def test_zeroconf_without_usable_address(hass: HomeAssistant) -> None:
    result = await _start_zeroconf(hass, _discovery(addresses=("fe80::1", "192.168.1.9")))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_user_step_offers_manual_and_bluetooth(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["manual", "pair"]


async def _manual(hass: HomeAssistant, host: str) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )
    assert result["step_id"] == "manual"
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"host": host})


async def test_manual_form_links_the_setup_page(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "manual"}
    )
    assert result["step_id"] == "manual"
    assert result["description_placeholders"] == {"setup_page": SETUP_PAGE_URL}


async def test_manual_by_name(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    with patch(RESOLVE, AsyncMock(return_value=ADDRESS)) as resolve:
        result = await _manual(hass, f" {HOST_NAME.upper()}.local ")
    resolve.assert_awaited_once_with(hass, HOST_NAME)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: HOST_NAME,
    }


async def test_manual_by_name_not_found(hass: HomeAssistant) -> None:
    with patch(RESOLVE, AsyncMock(return_value=None)):
        result = await _manual(hass, HOST_NAME)
    assert result["errors"] == {"base": "manual_cannot_connect"}
    assert result["description_placeholders"] == {"setup_page": SETUP_PAGE_URL}


async def test_manual_by_address_learns_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    result = await _manual(hass, f"[{ADDRESS}]")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == HOST_NAME
    assert result["data"] == {
        CONF_HOST_NAME: HOST_NAME,
        CONF_ADDRESS: ADDRESS,
        CONF_MDNS_NAME: HOST_NAME,
    }
    assert aioclient_mock.mock_calls[0][3]["Host"] == f"[{ADDRESS}]"


async def test_manual_by_address_without_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json={**DAY_STATUS, "host": ""})
    result = await _manual(hass, ADDRESS)
    assert result["errors"] == {"base": "no_name"}


@pytest.mark.parametrize("host", ["192.168.1.5", "example.com", "fe80::1", ""])
async def test_manual_invalid_host(hass: HomeAssistant, host: str) -> None:
    result = await _manual(hass, host)
    assert result["errors"] == {"base": "invalid_host"}


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"exc": TimeoutError()}, "manual_cannot_connect"),
        ({"status": 404}, "wrong_device"),
        ({"text": "<html>"}, "wrong_device"),
    ],
)
async def test_manual_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, reply: dict, error: str
) -> None:
    aioclient_mock.get(STATUS_URL, **reply)
    result = await _manual(hass, ADDRESS)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_manual_duplicate(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: "fd00::1"},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    result = await _manual(hass, ADDRESS)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_ADDRESS] == ADDRESS


async def test_options_poll_interval(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST_NAME,
        data={CONF_HOST_NAME: HOST_NAME, CONF_ADDRESS: ADDRESS},
        options={CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    with pytest.raises(InvalidData, match="scan_interval"):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_SCAN_INTERVAL: 5}
        )

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 60}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_SCAN_INTERVAL: 60}
