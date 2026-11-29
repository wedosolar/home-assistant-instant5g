"""Diagnostics download.

Nothing is redacted because nothing here is secret: the device API has no
credentials, the host name is public on the network (mDNS), and the status holds
no serial number, network key or account data.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import Instant5GConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: Instant5GConfigEntry
) -> dict[str, Any]:
    """Entry, last raw status and the per-input energy split."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": {"data": dict(entry.data), "options": dict(entry.options)},
        "poll_interval_s": coordinator.update_interval.total_seconds()
        if coordinator.update_interval
        else None,
        "status": data.status.raw if data and data.status else None,
        "energy_split": data.split.as_dict() if data else None,
        "push": coordinator.push_diagnostics(),
    }
