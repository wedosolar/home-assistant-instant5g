"""Push datagrams (firmware 2.0.5, src/push.h), checked against the firmware golden vector."""

from __future__ import annotations

import pytest

from custom_components.instant5g.push import (
    DATAGRAM_LEN,
    Reason,
    decode_report,
    seq_newer,
    subscribe_datagram,
    unsubscribe_datagram,
)

# tests/unit/push/src/test_push_datagram.c, test_report_golden (also in DEVOPS.md).
GOLDEN = bytes.fromhex(
    "57445052 0103 3412 d4c3b2a1 100e0000 d204 c301 0e01 2d01 2c01 0f00 0900"
    " cd810100 0300 20000000 0102 00 00".replace(" ", "")
)


def report_bytes(**changes: int) -> bytes:
    """GOLDEN with some single-byte or field values replaced: offset -> byte value."""
    data = bytearray(GOLDEN)
    for key, value in changes.items():
        data[int(key.removeprefix("b"))] = value
    return bytes(data)


def test_golden_vector_is_44_bytes() -> None:
    assert len(GOLDEN) == DATAGRAM_LEN == 44


def test_decode_golden_vector() -> None:
    report = decode_report(GOLDEN)
    assert report is not None
    assert report.reason is Reason.CHANGE
    assert report.seq == 0x1234
    assert report.boot_id == 0xA1B2C3D4
    assert report.uptime_s == 3600
    assert report.power_w == pytest.approx(123.4)
    assert report.pv1_w == pytest.approx(45.1)
    assert report.pv2_w == pytest.approx(27.0)
    assert report.pv1_v == pytest.approx(30.1)
    assert report.pv2_v == pytest.approx(30.0)
    # Register unit 15 and 9, shown like /api/status pv1_a (register map: 0.1 A).
    assert report.pv1_a == pytest.approx(1.5)
    assert report.pv2_a == pytest.approx(0.9)
    assert report.energy_kwh == pytest.approx(9876.5)
    assert report.state == 3
    assert report.fault == 0x20
    assert report.inv_version == 513
    assert report.stale is False
    assert report.flashing is False


def test_decode_unknowns_and_flags() -> None:
    # test_report_unknowns_golden: state 0xFFFF, version 0 with flag bit 2, all flags.
    data = report_bytes(b5=1, b34=0xFF, b35=0xFF, b40=0, b41=0, b42=0x07)
    report = decode_report(data)
    assert report is not None
    assert report.reason is Reason.SUBSCRIBED
    assert report.state == -1  # as /api/status says "no inverter data"
    assert report.inv_version is None
    assert report.stale is True
    assert report.flashing is True


def test_decode_high_values_are_unsigned() -> None:
    data = bytearray(GOLDEN)
    data[16:18] = b"\xff\xff"  # power
    data[30:34] = b"\xff\xff\xff\xff"  # energy
    data[6:8] = b"\xff\xff"  # seq
    report = decode_report(bytes(data))
    assert report is not None
    assert report.power_w == pytest.approx(6553.5)
    assert report.energy_kwh == pytest.approx(429496729.5)
    assert report.seq == 0xFFFF


@pytest.mark.parametrize(
    "data",
    [
        GOLDEN[:-1],
        GOLDEN + b"\x00",
        b"",
        b"WDPS" + bytes([1]) + bytes(39),  # a request, not a report
        b"XDPR" + GOLDEN[4:],
        report_bytes(b4=2),  # other version
        report_bytes(b5=0),  # no reason
        report_bytes(b5=5),  # unknown reason
    ],
)
def test_decode_rejects(data: bytes) -> None:
    assert decode_report(data) is None


def test_requests() -> None:
    assert subscribe_datagram() == b"WDPS\x01" + bytes(39)
    assert unsubscribe_datagram() == b"WDPU\x01" + bytes(39)
    assert len(subscribe_datagram()) == DATAGRAM_LEN


@pytest.mark.parametrize(
    ("new", "old", "newer"),
    [
        (1, 0, True),
        (5, 5, False),
        (4, 5, False),
        (0, 0xFFFF, True),  # wraps
        (0x7FFF, 0, True),
        (0x8000, 0, False),  # half the space back: not newer
        (0xFFFF, 0, False),
    ],
)
def test_seq_newer(new: int, old: int, newer: bool) -> None:
    assert seq_newer(new, old) is newer
