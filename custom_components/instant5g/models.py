"""Typed view of the device's GET /api/status answer.

Field meanings follow the Thread firmware (src/http_min.h, src/genbyte_inverter.h).
Every field is optional: a missing field, a wrong type or an unknown enum value
becomes None, so older or newer firmware never breaks the integration.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .push import Report


class InverterState(StrEnum):
    """Inverter system state (register 24).

    -1 in the status means the board has no inverter values: it has not polled
    the inverter yet, or the inverter does not answer (dusk, nothing attached).
    """

    NO_DATA = "no_data"
    STARTUP = "startup"
    STANDBY = "standby"
    SELF_CHECK = "self_check"
    RUNNING = "running"
    STOPPING = "stopping"
    FAULT = "fault"


_STATES = {
    -1: InverterState.NO_DATA,
    0: InverterState.STARTUP,
    1: InverterState.STANDBY,
    2: InverterState.SELF_CHECK,
    3: InverterState.RUNNING,
    4: InverterState.STOPPING,
    5: InverterState.FAULT,
}

# The push protocol version this integration speaks (push.py).
PUSH_VERSION = 1

THREAD_ROLES = ["disabled", "detached", "child", "router", "leader", "unknown"]

# Fault bits (registers 28-29) as the firmware names them.
_FAULTS = {
    0: "PV1 overcurrent",
    1: "PV2 overcurrent",
    4: "Bus overcurrent",
    5: "Grid-tied AC overcurrent",
    6: "Off-grid AC overcurrent",
    7: "PE connection abnormal",
    8: "PV1 overvoltage",
    9: "PV2 overvoltage",
    12: "Bus overvoltage",
    13: "Grid-tied overvoltage",
    14: "Off-grid overvoltage",
    15: "Grid-tied undervoltage",
    16: "PV1 overload",
    17: "PV2 overload",
    20: "Grid-tied overload",
    21: "Off-grid overload",
    22: "Grid connection abnormal",
    23: "AC voltage DC component abnormal",
    24: "AC voltage fluctuation abnormal",
    25: "AC voltage frequency abnormal",
    26: "Bus abnormal",
    27: "High temperature",
    28: "CPU overload",
    29: "Firmware version error",
    30: "Flash read/write abnormal",
    31: "Serial port abnormal",
}


def fault_codes(fault: int) -> list[tuple[str, str | None]]:
    """The set fault bits as (code, description); description None for unnamed bits."""
    return [(f"F{bit:02d}", _FAULTS.get(bit)) for bit in range(32) if fault & (1 << bit)]


def inverter_version_text(raw: int | None) -> str | None:
    """Register 13 as "major.minor": 514 = 0x0202 = "2.2"."""
    if raw is None:
        return None
    return f"{raw >> 8}.{raw & 0xFF}"


def _num(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _int(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _str(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _bool(data: dict[str, Any], key: str) -> bool | None:
    value = data.get(key)
    return value if isinstance(value, bool) else None


@dataclass(frozen=True)
class Status:
    """One status answer."""

    raw: dict[str, Any]
    state: InverterState | None
    power_w: float | None
    pv1_v: float | None
    pv1_a: float | None
    pv2_v: float | None
    pv2_a: float | None
    pv1_w: float | None
    pv2_w: float | None
    energy_kwh: float | None
    fault: int | None
    stale: bool
    age_s: int | None
    inverter_version: str | None
    board_version: str | None
    board_image: str | None
    thread_role: str | None
    host: str | None
    push_port: int | None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Status:
        """Parse the JSON object; tolerant of missing and unknown fields."""
        state = _int(data, "state")
        role = _str(data, "role")
        stale = _bool(data, "stale")
        push_port = _int(data, "push_port")
        if _int(data, "push_version") != PUSH_VERSION or not 0 < (push_port or 0) < 0x10000:
            push_port = None
        return cls(
            raw=data,
            state=_STATES.get(state) if state is not None else None,
            power_w=_num(data, "power"),
            pv1_v=_num(data, "pv1_v"),
            pv1_a=_num(data, "pv1_a"),
            pv2_v=_num(data, "pv2_v"),
            pv2_a=_num(data, "pv2_a"),
            pv1_w=_num(data, "pv1_w"),
            pv2_w=_num(data, "pv2_w"),
            energy_kwh=_num(data, "energy_kwh"),
            fault=_int(data, "fault"),
            # Values without a stale flag cannot be judged fresh.
            stale=True if stale is None else stale,
            age_s=_int(data, "age_s"),
            inverter_version=inverter_version_text(_int(data, "inv_version")),
            board_version=_str(data, "version"),
            board_image=_str(data, "image"),
            thread_role=role if role in THREAD_ROLES else None,
            host=_str(data, "host"),
            push_port=push_port,
        )

    def with_report(self, report: Report) -> Status:
        """This status with the values of a push report.

        The report carries the inverter values; the rest (firmware, Thread role,
        host, push port) changes rarely and stays from this status. The report has
        no data age.
        """
        return Status.from_json(
            {
                **self.raw,
                "state": report.state,
                "power": report.power_w,
                "pv1_v": report.pv1_v,
                "pv1_a": report.pv1_a,
                "pv2_v": report.pv2_v,
                "pv2_a": report.pv2_a,
                "pv1_w": report.pv1_w,
                "pv2_w": report.pv2_w,
                "energy_kwh": report.energy_kwh,
                "fault": report.fault,
                "stale": report.stale,
                "age_s": None,
                "flashing": report.flashing,
                "inv_version": report.inv_version,
            }
        )

    @property
    def input1_power_w(self) -> float | None:
        """Input 1 (PV1) power: the device's own value."""
        return self.pv1_w

    @property
    def input2_power_w(self) -> float | None:
        """Input 2 (PV2) power: the device's own value."""
        return self.pv2_w

    @property
    def fault_text(self) -> str | None:
        """The active faults in words, e.g. "F09 PV2 overvoltage"; "OK" without a fault."""
        if self.fault is None and self.state is not InverterState.FAULT:
            return None
        names = [
            code if text is None else f"{code} {text}"
            for code, text in fault_codes(self.fault or 0)
        ]
        if not names:
            return "Fault (no code)" if self.state is InverterState.FAULT else "OK"
        return ", ".join(names)[:255]

    @property
    def problem(self) -> bool | None:
        """Inverter reports a fault (fault bits set or the fault state)."""
        if self.state is InverterState.FAULT:
            return True
        if self.fault is None:
            return None
        return self.fault != 0
