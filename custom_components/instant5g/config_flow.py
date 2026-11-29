"""Config flow: zeroconf discovery, manual entry, and the optional pairing link."""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.storage import Store

from .api import Instant5GClient, Instant5GConnectionError, Instant5GWrongDevice, pick_address
from .const import (
    CONF_ADDRESS,
    CONF_HOST_NAME,
    CONF_MDNS_NAME,
    CONF_PAIRING_PAGE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_S,
    DOMAIN,
    MIN_SCAN_INTERVAL_S,
    SERVICE_TYPE,
    base_host_name,
    normalize_host_name,
    setup_page_url,
)
from .discovery import async_resolve_address
from .pairing import build_pairing_link, normalize_pairing_page

_LOGGER = logging.getLogger(__name__)

CONF_HOST = "host"
MAX_SCAN_INTERVAL_S = 3600


def _pairing_store(hass: HomeAssistant) -> Store[dict[str, str]]:
    """Remembers the last pairing page address (not secret; never the dataset)."""
    return Store(hass, 1, f"{DOMAIN}.pairing")


async def _async_thread_dataset(hass: HomeAssistant) -> str | None:
    """Home Assistant's preferred Thread dataset (TLV hex), None if it knows no network.

    Imported here: the thread integration's own requirements are only installed
    where Home Assistant uses Thread at all.
    """
    try:
        from homeassistant.components.thread import async_get_preferred_dataset
    except ImportError:
        return None
    return await async_get_preferred_dataset(hass)


def _parse_ipv6(text: str) -> str | None:
    try:
        addr = ipaddress.ip_address(text.strip().removeprefix("[").removesuffix("]"))
    except ValueError:
        return None
    return pick_address([str(addr)])


class Instant5GConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an Instant 5G device."""

    VERSION = 1

    def __init__(self) -> None:
        """Start empty."""
        # The device's identity (base name) and the name it is advertised under.
        self._host_name: str | None = None
        self._mdns_name: str | None = None
        self._address: str | None = None
        self._link: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> Instant5GOptionsFlow:
        """Poll interval."""
        return Instant5GOptionsFlow()

    # --- Discovery ---

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """A wds-… device registered _mbap._tcp through the border router (either name)."""
        mdns_name = normalize_host_name(discovery_info.name.removesuffix(f".{SERVICE_TYPE}"))
        if mdns_name is None:
            return self.async_abort(reason="not_instant5g")
        host_name = base_host_name(mdns_name)
        address = pick_address(str(ip) for ip in discovery_info.ip_addresses)
        if address is None:
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(host_name)
        # Known device: its address or advertised name may have changed (reloads if so).
        self._abort_if_unique_id_configured(
            updates={CONF_ADDRESS: address, CONF_MDNS_NAME: mdns_name}
        )
        self._host_name = host_name
        self._mdns_name = mdns_name
        self._address = address
        self.context["title_placeholders"] = {"name": host_name}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask before adding; check with one status request."""
        assert self._host_name is not None and self._address is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            error, _status = await self._async_check(self._address, self._host_name)
            if error is None:
                return self._create_entry()
            errors["base"] = error
        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={"name": self._host_name},
            errors=errors,
        )

    # --- Manual ---

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manual entry, or the pairing link for a device not on Thread yet."""
        return self.async_show_menu(step_id="user", menu_options=["manual", "pair"])

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Name (wds-…) or IPv6 address, for networks where discovery does not work."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_manual(user_input[CONF_HOST])
            if error == "cannot_connect":
                # Entered by hand: point to where the name and address can be looked up.
                error = "manual_cannot_connect"
            if error is None:
                await self.async_set_unique_id(self._host_name)
                self._abort_if_unique_id_configured(
                    updates={CONF_ADDRESS: self._address, CONF_MDNS_NAME: self._mdns_name}
                )
                return self._create_entry()
            errors["base"] = error
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_HOST): str}),
            description_placeholders={"setup_page": setup_page_url(self.hass.config.language)},
            errors=errors,
        )

    async def _async_manual(self, text: str) -> str | None:
        """Fill host name and address from the input; returns the error key, if any."""
        host_name = normalize_host_name(text)
        if host_name is not None:
            address = await async_resolve_address(self.hass, host_name)
            if address is None:
                return "cannot_connect"
        else:
            address = _parse_ipv6(text)
            if address is None:
                return "invalid_host"

        error, status = await self._async_check(address, host_name)
        if error is not None:
            return error
        if host_name is None:
            host_name = normalize_host_name(status.host or "") if status else None
            if host_name is None:
                return "no_name"
        self._host_name = base_host_name(host_name)
        self._mdns_name = host_name
        self._address = address
        return None

    async def _async_check(self, address: str, host_name: str | None) -> tuple[str | None, Any]:
        client = Instant5GClient(async_get_clientsession(self.hass), address, host_name)
        try:
            return None, await client.async_get_status()
        except Instant5GConnectionError:
            return "cannot_connect", None
        except Instant5GWrongDevice:
            return "wrong_device", None

    def _create_entry(self) -> ConfigFlowResult:
        assert self._host_name is not None
        return self.async_create_entry(
            title=self._host_name,
            data={
                CONF_HOST_NAME: self._host_name,
                CONF_ADDRESS: self._address,
                CONF_MDNS_NAME: self._mdns_name,
            },
            options={CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL_S},
        )

    # --- Pairing link (device not on Thread yet) ---

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the pairing page address; the link carries this HA's Thread dataset."""
        dataset = await _async_thread_dataset(self.hass)
        if dataset is None:
            return self.async_abort(reason="no_thread_dataset")

        store = _pairing_store(self.hass)
        errors: dict[str, str] = {}
        if user_input is not None:
            page = normalize_pairing_page(user_input[CONF_PAIRING_PAGE])
            if page is None:
                errors[CONF_PAIRING_PAGE] = "invalid_pairing_page"
            else:
                await store.async_save({CONF_PAIRING_PAGE: page})
                self._link = build_pairing_link(page, dataset, self._return_url())
                return await self.async_step_pair_link()

        last = (await store.async_load() or {}).get(CONF_PAIRING_PAGE)
        field = (
            vol.Required(CONF_PAIRING_PAGE, default=last)
            if last
            else vol.Required(CONF_PAIRING_PAGE)
        )
        return self.async_show_form(
            step_id="pair", data_schema=vol.Schema({field: str}), errors=errors
        )

    async def async_step_pair_link(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the link; creates no entry (discovery finds the device once it joined)."""
        if user_input is not None or self._link is None:
            self._link = None
            return self.async_abort(reason="pairing_link_done")
        return self.async_show_form(
            step_id="pair_link", description_placeholders={"link": self._link}
        )

    def _return_url(self) -> str | None:
        """This Home Assistant's integration page on the local network, if known."""
        try:
            base = get_url(self.hass, allow_external=False, allow_cloud=False)
        except NoURLAvailableError:
            return None
        return f"{base}/config/integrations/integration/{DOMAIN}"


class Instant5GOptionsFlow(OptionsFlowWithReload):
    """Poll interval only: this integration changes nothing on the device."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Edit the poll interval."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_S)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL_S, max=MAX_SCAN_INTERVAL_S),
                    )
                }
            ),
        )
