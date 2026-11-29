"""Parsing /api/status into a typed model."""

from __future__ import annotations

import pytest

from custom_components.instant5g.models import (
    InverterState,
    Status,
    fault_codes,
    inverter_version_text,
)
from custom_components.instant5g.push import decode_report

from .const import DAY_STATUS, HOST_NAME, STALE_STATUS, status
from .test_push_protocol import GOLDEN


def test_day_response() -> None:
    st = Status.from_json(DAY_STATUS)
    assert st.state is InverterState.RUNNING
    assert st.power_w == 0.2
    assert st.pv1_v == 20.4
    assert st.pv1_a == 0.2
    assert st.pv2_v == 20.4
    assert st.pv2_a == 0.1
    assert st.energy_kwh == 562.3
    assert st.fault == 0
    assert st.stale is False
    assert st.age_s == 0
    assert st.inverter_version == "2.2"
    assert st.board_image == "2.0.4+0"
    assert st.board_version == "2.0.4-thread"
    assert st.thread_role == "child"
    assert st.host == HOST_NAME
    assert st.raw == DAY_STATUS


def test_input_power_is_the_devices_own() -> None:
    # pv1_w/pv2_w (the BTHome values); never derived from voltage x current.
    st = Status.from_json(
        status(pv1_v=30.1, pv1_a=1.5, pv2_v=30.0, pv2_a=0.9, pv1_w=4.5, pv2_w=0.0)
    )
    assert st.input1_power_w == 4.5
    assert st.input2_power_w == 0.0


@pytest.mark.parametrize("value", [None, "4.5", True])
def test_input_power_unknown_without_the_devices_value(value: object) -> None:
    data = status(pv1_v=30.0, pv1_a=0.15, pv1_w=value)
    assert Status.from_json(data).input1_power_w is None


def test_night_response() -> None:
    st = Status.from_json(STALE_STATUS)
    assert st.state is InverterState.NO_DATA
    assert st.stale is True
    assert st.age_s is None
    assert st.inverter_version is None


def test_missing_fields_are_none() -> None:
    st = Status.from_json({"host": HOST_NAME})
    assert st.power_w is None
    assert st.energy_kwh is None
    assert st.state is None
    assert st.fault is None
    assert st.board_image is None
    # Without a stale flag the values cannot be trusted.
    assert st.stale is True


@pytest.mark.parametrize(
    ("field", "value"),
    [("power", "12"), ("power", True), ("state", 42), ("state", "3"), ("role", 5)],
)
def test_wrong_types_and_unknown_values_are_none(field: str, value: object) -> None:
    st = Status.from_json(status(**{field: value}))
    attr = {"power": "power_w", "state": "state", "role": "thread_role"}[field]
    assert getattr(st, attr) is None


def test_unknown_role_kept_as_unknown() -> None:
    assert Status.from_json(status(role="unknown")).thread_role == "unknown"


def test_inverter_version_text() -> None:
    assert inverter_version_text(514) == "2.2"
    assert inverter_version_text(0x0201) == "2.1"
    assert inverter_version_text(None) is None


def test_fault_codes() -> None:
    assert fault_codes(0) == []
    assert fault_codes((1 << 5) | (1 << 22)) == [
        ("F05", "Grid-tied AC overcurrent"),
        ("F22", "Grid connection abnormal"),
    ]
    # Bits the firmware does not name still show their code.
    assert fault_codes(1 << 2) == [("F02", None)]


def test_problem_on_fault_bits_or_fault_state() -> None:
    assert Status.from_json(DAY_STATUS).problem is False
    assert Status.from_json(status(fault=32)).problem is True
    assert Status.from_json(status(state=5)).problem is True
    assert Status.from_json(status(fault=None)).problem is None


def test_no_inverter_data_key() -> None:
    # state -1 is the firmware's "never polled or inverter not found": no inverter data.
    # Not "unknown": an enum sensor state "unknown" reads as Home Assistant's own unknown.
    assert InverterState.NO_DATA.value == "no_data"
    assert "unknown" not in {s.value for s in InverterState}


def test_push_support() -> None:
    assert Status.from_json(DAY_STATUS).push_port is None  # 2.0.4: no fields
    assert Status.from_json(status(push_port=None, push_version=None)).push_port is None
    assert Status.from_json(status(push_port=1337, push_version=1)).push_port == 1337
    # Another protocol version is not understood: poll only.
    assert Status.from_json(status(push_port=1337, push_version=2)).push_port is None
    assert Status.from_json(status(push_port=0, push_version=1)).push_port is None
    assert Status.from_json(status(push_port=70000, push_version=1)).push_port is None


def test_with_report_updates_values_and_keeps_metadata() -> None:
    last = Status.from_json(status(push_port=1337, push_version=1, age_s=4))
    report = decode_report(GOLDEN)
    st = last.with_report(report)
    assert st.power_w == pytest.approx(123.4)
    assert st.input1_power_w == pytest.approx(45.1)
    assert st.input2_power_w == pytest.approx(27.0)
    assert st.pv1_v == pytest.approx(30.1)
    assert st.pv1_a == pytest.approx(0.15)
    assert st.pv2_a == pytest.approx(0.09)
    assert st.energy_kwh == pytest.approx(9876.5)
    assert st.state is InverterState.RUNNING
    assert st.fault == 0x20
    assert st.problem is True
    assert st.stale is False
    assert st.inverter_version == "2.1"
    # The report has no data age.
    assert st.age_s is None
    # Rarely changing values come from the last status.
    assert st.host == HOST_NAME
    assert st.board_image == "2.0.4+0"
    assert st.board_version == "2.0.4-thread"
    assert st.thread_role == "child"
    assert st.push_port == 1337
    assert st.raw["flashing"] is False


def test_with_report_unknowns() -> None:
    last = Status.from_json(DAY_STATUS)
    data = bytearray(GOLDEN)
    data[34:36] = b"\xff\xff"
    data[42] = 0x07
    st = last.with_report(decode_report(bytes(data)))
    assert st.state is InverterState.NO_DATA
    assert st.inverter_version is None
    assert st.stale is True
    assert st.raw["flashing"] is True


def test_fault_text() -> None:
    assert Status.from_json(status(fault=0)).fault_text == "OK"
    assert Status.from_json(status(fault=1 << 9)).fault_text == "F09 PV2 overvoltage"
    assert (
        Status.from_json(status(fault=(1 << 2) | (1 << 5))).fault_text
        == "F02, F05 Grid-tied AC overcurrent"
    )
    assert Status.from_json(status(fault=0, state=5)).fault_text == "Fault (no code)"
    assert Status.from_json(status(fault=None)).fault_text is None
