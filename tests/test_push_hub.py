"""One UDP socket for all devices; per-device subscriptions driven by Home Assistant timers."""

from __future__ import annotations

import logging
import socket
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.instant5g.push import (
    Report,
    decode_report,
    subscribe_datagram,
    unsubscribe_datagram,
)
from custom_components.instant5g.push_hub import PushDevice, async_get_hub

from .conftest import FakeTransport
from .test_push_protocol import GOLDEN

A1 = "fd12:3456:789a:1::42"
A2 = "fd12:3456:789a:1::43"  # another address of device A
B1 = "fd12:3456:789a:1::77"
PORT = 1337


def report(seq: int, reason: int = 4, boot_id: int = 0xA1B2C3D4) -> bytes:
    data = bytearray(GOLDEN)
    data[5] = reason
    data[6:8] = seq.to_bytes(2, "little")
    data[8:12] = boot_id.to_bytes(4, "little")
    return bytes(data)


@dataclass
class Listener:
    """Records what a device's subscription tells its coordinator."""

    reports: list[tuple[Report, bool]] = field(default_factory=list)
    losses: int = 0

    def push_report(self, report: Report, restarted: bool) -> None:
        self.reports.append((report, restarted))

    def push_lost(self) -> None:
        self.losses += 1


class Clock:
    """Fake monotonic clock; the timers are fired as far ahead as it has moved."""

    START = 1000.0

    def __init__(self) -> None:
        self.now = self.START

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


async def advance(hass: HomeAssistant, clock: Clock, seconds: float) -> None:
    clock.now += seconds
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=clock.now - clock.START))
    await hass.async_block_till_done()


async def start(
    hass: HomeAssistant, clock: Clock, address: str, name: str = "wds-a"
) -> tuple[PushDevice, Listener]:
    listener = Listener()
    device = PushDevice(hass, name, address, PORT, listener, clock=clock)
    assert await device.async_start()
    return device, listener


async def test_subscribes_from_one_socket_for_all_devices(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device_a, _ = await start(hass, clock, A1, "wds-a")
    device_b, _ = await start(hass, clock, B1, "wds-b")
    assert len(transports) == 1
    sock = transports[0]
    assert sock.to(A1) == [subscribe_datagram()]
    assert sock.to(B1) == [subscribe_datagram()]
    assert {addr[1] for _, addr in sock.sent} == {PORT}
    device_a.stop()
    device_b.stop()


async def test_reports_go_to_the_device_by_source_address(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device_a, listener_a = await start(hass, clock, A1, "wds-a")
    device_b, listener_b = await start(hass, clock, B1, "wds-b")
    hub = async_get_hub(hass)
    hub.datagram_received(report(1, reason=1), (A1, PORT, 0, 0))
    hub.datagram_received(report(7, reason=1, boot_id=0x99), (B1, PORT, 0, 0))
    assert [r.seq for r, _ in listener_a.reports] == [1]
    assert [r.seq for r, _ in listener_b.reports] == [7]
    assert device_a.healthy and device_b.healthy
    device_a.stop()
    device_b.stop()


async def test_any_known_address_of_the_device_counts(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, listener = await start(hass, clock, A1)
    hub = async_get_hub(hass)
    hub.datagram_received(report(1, reason=1), (A2, PORT, 0, 0))
    assert listener.reports == []
    device.add_addresses([A2.upper(), "not an address"])
    hub.datagram_received(report(1, reason=1), (A2, PORT, 0, 0))
    # Written differently, or with a scope: still the same address.
    hub.datagram_received(report(2), ("fd12:3456:789a:0001:0:0:0:43%5", PORT, 0, 5))
    assert [r.seq for r, _ in listener.reports] == [1, 2]
    device.stop()


async def test_new_address_is_where_subscribes_go(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, listener = await start(hass, clock, A1)
    device.set_address(A2)
    await advance(hass, clock, 3)  # resend of the unanswered subscribe
    assert transports[0].to(A2) == [subscribe_datagram()]
    # The old address stays known: a report from it is still the device's.
    async_get_hub(hass).datagram_received(report(1, reason=1), (A1, PORT, 0, 0))
    assert len(listener.reports) == 1
    device.stop()


@pytest.mark.parametrize(
    ("data", "source"),
    [
        (report(1), (B1, PORT, 0, 0)),  # nobody's address
        (report(1)[:-1], (A1, PORT, 0, 0)),
        (b"WDPR", (A1, PORT, 0, 0)),
        (b"XDPR" + report(1)[4:], (A1, PORT, 0, 0)),
        (report(1)[:4] + b"\x02" + report(1)[5:], (A1, PORT, 0, 0)),  # version 2
        (subscribe_datagram(), (A1, PORT, 0, 0)),
    ],
)
async def test_ignores_other_datagrams_quietly(
    hass: HomeAssistant,
    transports: list[FakeTransport],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
    data: bytes,
    source: tuple[Any, ...],
) -> None:
    caplog.set_level(logging.DEBUG)
    device, listener = await start(hass, clock, A1)
    async_get_hub(hass).datagram_received(data, source)
    assert listener.reports == []
    assert not device.healthy
    assert not [r for r in caplog.records if r.levelno > logging.DEBUG]
    device.stop()


async def test_duplicates_are_not_passed_on(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, listener = await start(hass, clock, A1)
    hub = async_get_hub(hass)
    for seq in (1, 2, 2, 1, 3):
        hub.datagram_received(report(seq), (A1, PORT, 0, 0))
    assert [r.seq for r, _ in listener.reports] == [1, 2, 3]
    device.stop()


async def test_restart_is_passed_on(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, listener = await start(hass, clock, A1)
    hub = async_get_hub(hass)
    hub.datagram_received(report(5, reason=1), (A1, PORT, 0, 0))
    hub.datagram_received(report(0, reason=3, boot_id=0x42), (A1, PORT, 0, 0))
    assert [restarted for _, restarted in listener.reports] == [False, True]
    await hass.async_block_till_done()
    # The new boot forgot the subscription: subscribed again at once.
    assert transports[0].to(A1) == [subscribe_datagram(), subscribe_datagram()]
    device.stop()


async def test_renews_every_90_s_and_resends(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, _ = await start(hass, clock, A1)
    sock = transports[0]
    hub = async_get_hub(hass)
    hub.datagram_received(report(1, reason=1), (A1, PORT, 0, 0))
    await advance(hass, clock, 89)
    assert len(sock.to(A1)) == 1
    await advance(hass, clock, 1)
    assert len(sock.to(A1)) == 2
    hub.datagram_received(report(2, reason=1), (A1, PORT, 0, 0))
    await advance(hass, clock, 90)
    assert len(sock.to(A1)) == 3
    for _ in range(3):
        await advance(hass, clock, 3)
    assert len(sock.to(A1)) == 6  # 1 + 2 renewals + 3 resends
    device.stop()


async def test_silence_and_unanswered_renewal_are_loss(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device, listener = await start(hass, clock, A1)
    async_get_hub(hass).datagram_received(report(1, reason=1), (A1, PORT, 0, 0))
    await advance(hass, clock, 90)  # renewal
    for _ in range(4):
        await advance(hass, clock, 3)
    assert listener.losses == 1
    assert not device.healthy
    assert device.as_dict()["losses"] == 1
    device.stop()


async def test_stop_unsubscribes_and_closes_the_last_socket(
    hass: HomeAssistant, transports: list[FakeTransport], clock: Clock
) -> None:
    device_a, _ = await start(hass, clock, A1, "wds-a")
    device_b, _ = await start(hass, clock, B1, "wds-b")
    sock = transports[0]
    device_a.stop()
    assert sock.to(A1)[-1] == unsubscribe_datagram()
    assert not sock.closed
    device_b.stop()
    assert sock.closed
    # No timers left: nothing is sent later.
    count = len(sock.sent)
    await advance(hass, clock, 600)
    assert len(sock.sent) == count
    # A new device opens a new socket.
    device_c, _ = await start(hass, clock, A1, "wds-c")
    assert len(transports) == 2
    device_c.stop()


async def test_send_errors_are_quiet(
    hass: HomeAssistant,
    transports: list[FakeTransport],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    device, _ = await start(hass, clock, A1)
    hub = async_get_hub(hass)
    hub.error_received(OSError(65, "No route to host"))
    with patch.object(transports[0], "sendto", side_effect=OSError(51, "unreachable")):
        await advance(hass, clock, 3)
    assert not [r for r in caplog.records if r.levelno > logging.DEBUG]
    device.stop()


async def test_no_socket_means_no_push(
    hass: HomeAssistant, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    async def fail(hub: Any) -> None:
        raise OSError(97, "Address family not supported")

    with patch("custom_components.instant5g.push_hub.PushHub._async_open", fail):
        device = PushDevice(hass, "wds-a", A1, PORT, Listener(), clock=clock)
        assert not await device.async_start()
    assert not device.healthy
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_real_socket_round_trip(hass: HomeAssistant, socket_enabled: Any) -> None:
    """The hub's own socket on the IPv6 loopback, with a fake device answering."""
    fake_device = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    fake_device.bind(("::1", 0))
    fake_device.setblocking(False)
    listener = Listener()
    device = PushDevice(hass, "wds-a", "::1", fake_device.getsockname()[1], listener)
    assert await device.async_start()
    request, client = await hass.loop.sock_recvfrom(fake_device, 100)
    assert request == subscribe_datagram()
    await hass.loop.sock_sendto(fake_device, report(1, reason=1), client)
    for _ in range(50):
        await hass.async_block_till_done()
        if listener.reports:
            break
    assert listener.reports[0][0] == decode_report(report(1, reason=1))
    device.stop()
    request, _ = await hass.loop.sock_recvfrom(fake_device, 100)
    assert request == unsubscribe_datagram()
    fake_device.close()
