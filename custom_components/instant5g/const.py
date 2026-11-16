"""Constants."""

from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "instant5g"
MANUFACTURER: Final = "WeDoSolar"
MODEL: Final = "Instant 5G"

SERVICE_TYPE: Final = "_mbap._tcp.local."

CONF_HOST_NAME: Final = "host_name"
CONF_ADDRESS: Final = "address"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_PAIRING_PAGE: Final = "pairing_page"

# Every poll costs the device radio frames, and every ~1,000 frames one small
# flash write: poll gently.
DEFAULT_SCAN_INTERVAL_S: Final = 30
MIN_SCAN_INTERVAL_S: Final = 10
# Unreachable (normally: night) polls back off up to this.
MAX_BACKOFF_S: Final = 600
# Re-resolve the address by name after this many failed polls in a row.
RERESOLVE_AFTER_FAILURES: Final = 2

# "wds-" + 8 serial characters, or the fallback after an SRP name conflict (+ "-" + 4 hex).
HOST_NAME_RE: Final = re.compile(r"^wds-[0-9a-z]{8}(-[0-9a-f]{4})?$")


def normalize_host_name(value: str) -> str | None:
    """wds-… name from user input or mDNS (".local", trailing dot, case); None if not one."""
    name = value.strip().lower().rstrip(".")
    name = name.removesuffix(".local")
    return name if HOST_NAME_RE.match(name) else None
