"""Constants."""

from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "instant5g"
MANUFACTURER: Final = "WeDoSolar"
MODEL: Final = "Instant 5G"

SERVICE_TYPE: Final = "_mbap._tcp.local."

# The device's setup page (Bluetooth) shows its network name and IPv6 address.
SETUP_PAGE_URL: Final = "https://www.wedosolar.com/en/#update"
SETUP_PAGE_URL_DE: Final = "https://www.wedosolar.com/#update"


def setup_page_url(language: str | None) -> str:
    """The device's setup page in the user's language (German or English)."""
    return SETUP_PAGE_URL_DE if (language or "").lower().startswith("de") else SETUP_PAGE_URL


CONF_HOST_NAME: Final = "host_name"
CONF_ADDRESS: Final = "address"
# The name the device was last seen under in mDNS: its base name or the SRP fallback name.
CONF_MDNS_NAME: Final = "mdns_name"
CONF_PAIRING_PAGE: Final = "pairing_page"
DEFAULT_PAIRING_PAGE: Final = "https://www.wedosolar.com/update/"

# The device pushes its values; status requests are only a silent safety net, with fixed
# intervals (no setting). When reports stop, ask this often until they return (every
# request costs the device radio frames, so not more often).
FALLBACK_POLL_S: Final = 30
# While push reports arrive, a slow poll still refreshes what reports
# do not carry (firmware versions, Thread role) and checks the device as a whole.
SAFETY_POLL_S: Final = 900
# Unreachable (normally: night) polls back off up to this.
MAX_BACKOFF_S: Final = 600
# Re-resolve the address by name after this many failed polls in a row.
RERESOLVE_AFTER_FAILURES: Final = 2

# "wds-" + 8 serial characters (the base name), or the fallback after an SRP name conflict:
# + "-" + 4 lowercase hex from the chip's device id (firmware src/net_name.c). The device
# may answer under either, so the base name is its identity.
HOST_NAME_RE: Final = re.compile(r"^wds-[0-9a-z]{8}(-[0-9a-f]{4})?$")
BASE_NAME_LEN: Final = len("wds-") + 8


def normalize_host_name(value: str) -> str | None:
    """wds-… name from user input or mDNS (".local", trailing dot, case); None if not one."""
    name = value.strip().lower().rstrip(".")
    name = name.removesuffix(".local")
    return name if HOST_NAME_RE.match(name) else None


def base_host_name(value: str) -> str | None:
    """The device's identity: its wds-… name without the SRP fallback suffix."""
    name = normalize_host_name(value)
    return name[:BASE_NAME_LEN] if name is not None else None


# Fired when the inverter's faults change; logbook.py puts it into words.
EVENT_FAULT = "instant5g_fault"
