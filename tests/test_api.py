"""The read-only HTTP client."""

from __future__ import annotations

from pathlib import Path

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.instant5g import api
from custom_components.instant5g.api import (
    Instant5GClient,
    Instant5GConnectionError,
    Instant5GWrongDevice,
    pick_address,
)
from custom_components.instant5g.const import base_host_name

from .const import ADDRESS, DAY_STATUS, HOST_NAME, STATUS_URL


def _client(hass: HomeAssistant, host_name: str | None = HOST_NAME) -> Instant5GClient:
    return Instant5GClient(async_get_clientsession(hass), ADDRESS, host_name)


async def test_get_status_uses_ipv6_literal_as_url_and_host(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # The device accepts a bracketed IPv6 literal as Host on every route, whichever name
    # (base or SRP fallback) it currently goes by; identity is checked on the answer.
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    st = await _client(hass).async_get_status()
    assert st.energy_kwh == 562.3
    assert aioclient_mock.call_count == 1
    method, url, _data, headers = aioclient_mock.mock_calls[0]
    assert method == "GET"
    assert str(url) == STATUS_URL
    assert headers["Host"] == f"[{ADDRESS}]"


@pytest.mark.parametrize(
    ("expected", "reported"),
    [
        ("wds-1a2b3c4d-5e6f", "wds-1a2b3c4d"),  # the dev board: fallback found, base reported
        ("wds-1a2b3c4d", "wds-1a2b3c4d-5e6f"),
        ("wds-1a2b3c4d", "wds-1a2b3c4d"),
    ],
)
async def test_base_name_and_fallback_name_are_the_same_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, expected: str, reported: str
) -> None:
    aioclient_mock.get(STATUS_URL, json={**DAY_STATUS, "host": reported})
    st = await _client(hass, expected).async_get_status()
    assert st.host == reported


async def test_without_host_name_the_bracketed_literal_is_the_host(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    await _client(hass, None).async_get_status()
    assert aioclient_mock.mock_calls[0][3]["Host"] == f"[{ADDRESS}]"


async def test_address_can_change(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    client = _client(hass)
    client.address = "fd00::7"
    aioclient_mock.get("http://[fd00::7]/api/status", json=DAY_STATUS)
    await client.async_get_status()
    assert aioclient_mock.call_count == 1


def test_client_has_no_control_methods() -> None:
    public = {name for name in dir(Instant5GClient) if not name.startswith("_")}
    assert public == {"async_get_status"}


def test_no_code_path_sends_anything_but_get() -> None:
    package = Path(api.__file__).parent
    for source in package.glob("*.py"):
        text = source.read_text()
        for verb in (".post(", ".put(", ".patch(", ".delete(", ".request("):
            assert verb not in text, f"{source.name} uses {verb}"


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientConnectionError()])
async def test_unreachable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.get(STATUS_URL, exc=exc)
    with pytest.raises(Instant5GConnectionError):
        await _client(hass).async_get_status()


@pytest.mark.parametrize("status", [403, 404, 400])
async def test_refused_is_wrong_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    aioclient_mock.get(STATUS_URL, status=status)
    with pytest.raises(Instant5GWrongDevice):
        await _client(hass).async_get_status()


async def test_server_error_is_connection_problem(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, status=503)
    with pytest.raises(Instant5GConnectionError):
        await _client(hass).async_get_status()


@pytest.mark.parametrize("text", ["not json", "[1, 2]", '"x"'])
async def test_bad_json_is_wrong_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, text: str
) -> None:
    aioclient_mock.get(STATUS_URL, text=text)
    with pytest.raises(Instant5GWrongDevice):
        await _client(hass).async_get_status()


async def test_other_host_name_is_wrong_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json={**DAY_STATUS, "host": "wds-99999999"})
    with pytest.raises(Instant5GWrongDevice):
        await _client(hass).async_get_status()
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json={**DAY_STATUS, "host": "wds-99999999-5e6f"})
    with pytest.raises(Instant5GWrongDevice):
        await _client(hass).async_get_status()


async def test_missing_fields_still_parse(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(STATUS_URL, json={"host": HOST_NAME, "state": 1})
    st = await _client(hass).async_get_status()
    assert st.power_w is None


@pytest.mark.parametrize(
    ("addresses", "expected"),
    [
        (["192.168.1.5", "fe80::1", "fd12::42"], "fd12::42"),
        (["fe80::1"], None),
        (["192.168.1.5"], None),
        (["2001:db8::1", "fd12::42"], "2001:db8::1"),
        (["FD12::42"], "fd12::42"),
        (["nonsense"], None),
        ([], None),
    ],
)
def test_pick_address(addresses: list[str], expected: str | None) -> None:
    assert pick_address(addresses) == expected


@pytest.mark.parametrize(
    ("name", "base"),
    [
        ("wds-1a2b3c4d-5e6f", "wds-1a2b3c4d"),
        ("WDS-1A2B3C4D-5E6F.local.", "wds-1a2b3c4d"),
        ("wds-1a2b3c4d", "wds-1a2b3c4d"),
        ("wds-1a2b3c4d-5e6fx", None),
        ("plc-1a2b3c4d", None),
        ("", None),
    ],
)
def test_base_host_name(name: str, base: str | None) -> None:
    assert base_host_name(name) == base
