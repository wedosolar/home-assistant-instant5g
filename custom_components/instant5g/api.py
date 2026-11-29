"""Read-only client for the device's HTTP API.

Only GET /api/status exists here. The device has control routes, but this
integration only reads, so the client offers no way to send anything.

The device answers only when the Host header is its own name (wds-…, with or
without .local) or a bracketed IPv6 literal; a foreign Host gets 403. Its own
name may be its base name or, after an SRP name conflict, the fallback name
(base + "-xxxx"), and it may advertise one while calling itself the other. So
requests go to the IPv6 literal with that literal as Host (accepted on every
route), and the answer's "host" is compared by base name: an address that has
moved to another device is refused instead of read.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from json import JSONDecodeError

import aiohttp

from .const import base_host_name
from .models import Status

REQUEST_TIMEOUT_S = 10


class Instant5GError(Exception):
    """Base error."""


class Instant5GConnectionError(Instant5GError):
    """The device did not answer (off at night, address changed, network)."""


class Instant5GWrongDevice(Instant5GError):
    """Something answered, but not the expected Instant 5G device."""


def pick_address(addresses: Iterable[str]) -> str | None:
    """The first IPv6 address reachable from the LAN (not link-local), normalised."""
    for text in addresses:
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            continue
        if (
            addr.version == 6
            and not addr.is_link_local
            and not addr.is_loopback
            and not addr.is_multicast
        ):
            return addr.compressed
    return None


class Instant5GClient:
    """GET /api/status from one device."""

    def __init__(self, session: aiohttp.ClientSession, address: str, host_name: str | None) -> None:
        """address: IPv6 literal; host_name: the device's wds-… name (either form), None if
        not known yet."""
        self._session = session
        self.address = address
        self.host_name = host_name

    async def async_get_status(self) -> Status:
        """One status request; raises Instant5GConnectionError or Instant5GWrongDevice."""
        try:
            async with self._session.get(
                f"http://[{self.address}]/api/status",
                headers={"Host": f"[{self.address}]"},
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
                allow_redirects=False,
            ) as resp:
                if resp.status >= 500:
                    raise Instant5GConnectionError(f"HTTP {resp.status}")
                if resp.status != 200:
                    raise Instant5GWrongDevice(f"HTTP {resp.status}")
                data = await resp.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise Instant5GConnectionError(str(err) or type(err).__name__) from err
        except (JSONDecodeError, ValueError) as err:
            raise Instant5GWrongDevice("not JSON") from err

        if not isinstance(data, dict):
            raise Instant5GWrongDevice("not a status object")
        status = Status.from_json(data)
        if self.host_name is not None and base_host_name(status.host or "") != base_host_name(
            self.host_name
        ):
            raise Instant5GWrongDevice(f"answered as {status.host}")
        return status
