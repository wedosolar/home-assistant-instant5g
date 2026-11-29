"""Shared test data: real responses from units running the Thread firmware."""

from __future__ import annotations

from typing import Any

HOST_NAME = "wds-1a2b3c4d"
ADDRESS = "fd12:3456:789a:1::42"
NEW_ADDRESS = "fd12:3456:789a:1::99"
STATUS_URL = f"http://[{ADDRESS}]/api/status"
NEW_STATUS_URL = f"http://[{NEW_ADDRESS}]/api/status"

DAY_STATUS: dict[str, Any] = {
    "state": 3,
    "power": 0.2,
    "pv1_v": 20.4,
    "pv1_a": 0.2,
    "pv2_v": 20.4,
    "pv2_a": 0.1,
    # The device's own per-input power (supported firmware always sends it).
    "pv1_w": 0.4,
    "pv2_w": 0.2,
    "energy_kwh": 562.3,
    "fault": 0,
    "stale": False,
    "age_s": 0,
    "flashing": False,
    "busy": False,
    "inv_version": 514,
    "version": "2.0.4-thread",
    "role": "child",
    "host": HOST_NAME,
    "continuous": True,
    "managed": True,
    "control_enabled": True,
    "image": "2.0.4+0",
    "confirmed": True,
    "build": "17194394e768",
}

# Device on, inverter not answering (dusk, or no inverter attached).
STALE_STATUS: dict[str, Any] = {
    **DAY_STATUS,
    "state": -1,
    "power": 0.0,
    "pv1_v": 0.0,
    "pv1_a": 0.0,
    "pv2_v": 0.0,
    "pv2_a": 0.0,
    "pv1_w": 0.0,
    "pv2_w": 0.0,
    "energy_kwh": 0.0,
    "stale": True,
    "age_s": None,
    "inv_version": None,
}


def status(**changes: Any) -> dict[str, Any]:
    """DAY_STATUS with some fields changed."""
    return {**DAY_STATUS, **changes}
