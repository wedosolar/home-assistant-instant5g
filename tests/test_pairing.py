"""The optional "Connect Instant 5G to my Thread network" step: it only builds a link."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.data_entry_flow import FlowResultType

from custom_components.instant5g.const import DOMAIN
from custom_components.instant5g.pairing import build_pairing_link, normalize_pairing_page

DATASET = "0E080000000000010000000300000F35060004001FFFE0" + "AB" * 20
DATASET_SOURCE = "homeassistant.components.thread.async_get_preferred_dataset"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://pair.example.org", "https://pair.example.org/"),
        (" https://pair.example.org/ ", "https://pair.example.org/"),
        ("https://example.org/instant5g/", "https://example.org/instant5g/"),
        ("http://pair.example.org", None),
        ("pair.example.org", None),
        ("https://pair.example.org/?mode=update", None),
        ("https://pair.example.org/#x", None),
        ("https://user:pw@pair.example.org/", None),
        ("", None),
    ],
)
def test_normalize_pairing_page(text: str, expected: str | None) -> None:
    assert normalize_pairing_page(text) == expected


def test_link_format_with_return() -> None:
    link = build_pairing_link(
        "https://pair.example.org/", DATASET, "http://192.168.1.10:8123/config/integrations"
    )
    assert link == (
        "https://pair.example.org/?mode=pair#dataset="
        + DATASET
        + "&return=http%3A%2F%2F192.168.1.10%3A8123%2Fconfig%2Fintegrations"
    )


def test_link_format_without_return() -> None:
    link = build_pairing_link("https://pair.example.org/", DATASET, None)
    assert link == f"https://pair.example.org/?mode=pair#dataset={DATASET}"


def test_dataset_only_in_fragment() -> None:
    link = build_pairing_link("https://pair.example.org/", DATASET, "http://ha.local:8123")
    before_fragment = link.split("#", 1)[0]
    assert DATASET not in before_fragment


async def _open_pair_step(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "pair"}
    )


async def test_no_thread_network(hass: HomeAssistant) -> None:
    with patch(DATASET_SOURCE, return_value=None):
        result = await _open_pair_step(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_thread_dataset"


async def test_pairing_link_flow(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    await async_process_ha_core_config(hass, {"internal_url": "http://192.168.1.10:8123"})

    with patch(DATASET_SOURCE, return_value=DATASET):
        result = await _open_pair_step(hass)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "pair"
        # Pre-filled with the updater on the WeDoSolar site.
        assert _default(result, "pairing_page") == "https://www.wedosolar.com/update/"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"pairing_page": "https://pair.example.org"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair_link"
    link = result["description_placeholders"]["link"]
    assert link == (
        f"https://pair.example.org/?mode=pair#dataset={DATASET}"
        "&return=http%3A%2F%2F192.168.1.10%3A8123%2Fconfig%2Fintegrations%2Fintegration%2Finstant5g"
    )

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "pairing_link_done"
    # Nothing was created.
    assert hass.config_entries.async_entries(DOMAIN) == []
    # The dataset (the Thread network key) is in no log record.
    for record in caplog.records:
        assert DATASET not in record.getMessage()
        assert DATASET.lower() not in record.getMessage().lower()

    # The page address is remembered; the dataset is not stored anywhere.
    with patch(DATASET_SOURCE, return_value=DATASET):
        result = await _open_pair_step(hass)
    assert _default(result, "pairing_page") == "https://pair.example.org/"
    for entry in hass.config_entries.async_entries():
        assert DATASET not in str(entry.as_dict())


async def test_invalid_pairing_page(hass: HomeAssistant) -> None:
    with patch(DATASET_SOURCE, return_value=DATASET):
        result = await _open_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"pairing_page": "http://pair.example.org"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"pairing_page": "invalid_pairing_page"}


async def test_link_without_internal_url(hass: HomeAssistant) -> None:
    with (
        patch(DATASET_SOURCE, return_value=DATASET),
        patch(
            "custom_components.instant5g.config_flow.get_url",
            side_effect=__import__(
                "homeassistant.helpers.network", fromlist=["NoURLAvailableError"]
            ).NoURLAvailableError,
        ),
    ):
        result = await _open_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"pairing_page": "https://pair.example.org/"}
        )
    assert result["description_placeholders"]["link"] == (
        f"https://pair.example.org/?mode=pair#dataset={DATASET}"
    )


def _default(result: dict, key: str) -> object:
    for marker in result["data_schema"].schema:
        if marker == key:
            return None if marker.default is vol.UNDEFINED else marker.default()
    raise KeyError(key)


async def test_thread_integration_not_installed(hass: HomeAssistant) -> None:
    with patch.dict("sys.modules", {"homeassistant.components.thread": None}):
        result = await _open_pair_step(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_thread_dataset"
