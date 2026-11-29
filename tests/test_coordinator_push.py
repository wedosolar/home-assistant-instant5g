"""Push and poll together: push on firmware 2.0.5, a slow safety poll while it works, polling
at the configured interval when it does not, quiet nights, old firmware unaffected."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.instant5g.const import SAFETY_POLL_S
from custom_components.instant5g.push import subscribe_datagram, unsubscribe_datagram
from custom_components.instant5g.push_hub import async_get_hub

from .conftest import FakeTransport
from .const import ADDRESS, DAY_STATUS, HOST_NAME, NEW_ADDRESS, NEW_STATUS_URL, STATUS_URL
from .test_push_hub import Clock, report

PUSH_STATUS: dict[str, Any] = {
    **DAY_STATUS,
    "version": "2.0.5-thread",
    "image": "2.0.5+0",
    "pv1_w": 0.4,
    "pv2_w": 0.2,
    "push_port": 1337,
    "push_version": 1,
}
P = f"sensor.{HOST_NAME.replace('-', '_')}"
SRC = (ADDRESS, 1337, 0, 0)


@pytest.fixture
def clock(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Clock:
    """One fake clock for the push timers and the event loop (so the coordinator's own poll
    schedule moves with it)."""
    fake = Clock()
    real_time = hass.loop.time
    monkeypatch.setattr(hass.loop, "time", lambda: real_time() + fake.now - fake.START)
    monkeypatch.setattr("custom_components.instant5g.push_hub.monotonic", fake)
    return fake


async def advance(hass: HomeAssistant, clock: Clock, seconds: float) -> None:
    """Move the clock forward in 1 s steps, running whatever falls due on the way."""
    end = clock.now + seconds
    while clock.now < end:
        clock.now = min(clock.now + 1, end)
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()


async def setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any] = PUSH_STATUS,
) -> Any:
    aioclient_mock.get(STATUS_URL, json=answer)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


def mine(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if "instant5g" in r.name]


def receive(hass: HomeAssistant, data: bytes, source: tuple[Any, ...] = SRC) -> None:
    async_get_hub(hass).datagram_received(data, source)


async def test_old_firmware_polls_only(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock, DAY_STATUS)
    assert transports == []  # no socket at all
    assert coordinator.update_interval == timedelta(seconds=30)


async def test_subscribes_at_setup_and_report_updates_like_a_poll(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock)
    assert transports[0].to(ADDRESS) == [subscribe_datagram()]
    # Until push works, polling stays at the configured interval.
    assert coordinator.update_interval == timedelta(seconds=30)
    assert hass.states.get(f"{P}_total_power").state == "0.2"
    assert hass.states.get(f"{P}_input_1_power").state == "0.4"  # the device's own pv1_w

    polls = aioclient_mock.call_count
    receive(hass, report(1, reason=1))
    await hass.async_block_till_done()
    assert hass.states.get(f"{P}_total_power").state == "123.4"
    assert hass.states.get(f"{P}_input_1_power").state == "45.1"
    assert hass.states.get(f"{P}_input_2_power").state == "27.0"
    assert hass.states.get(f"{P}_total_energy").state == "9876.5"
    assert aioclient_mock.call_count == polls  # a report is not followed by a poll
    assert coordinator.update_interval == timedelta(seconds=SAFETY_POLL_S)
    assert SAFETY_POLL_S == 900


async def test_report_updates_energy_split(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock, {**PUSH_STATUS, "energy_kwh": 9876.3})
    receive(hass, report(1, reason=1))  # 9876.5 kWh, PV 45.1 W and 27.0 W
    await hass.async_block_till_done()
    split = coordinator.data.split
    assert split.baseline_kwh == pytest.approx(9876.5)
    assert split.input1_kwh == pytest.approx(0.2 * 45.1 / 72.1)
    assert split.input2_kwh == pytest.approx(0.2 * 27.0 / 72.1)


async def test_loss_returns_to_polling_at_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    coordinator = await setup(hass, entry, aioclient_mock)
    receive(hass, report(1, reason=1))
    await hass.async_block_till_done()

    # The renewal stays unanswered (someone took the device's two places): lost.
    await advance(hass, clock, 300)
    polls = aioclient_mock.call_count
    for _ in range(4):
        await advance(hass, clock, 3)
    assert aioclient_mock.call_count == polls + 1  # polled at once
    assert coordinator.update_interval == timedelta(seconds=30)
    assert coordinator.data.status is not None
    assert hass.states.get(f"{P}_total_power").state == "0.2"  # from the poll
    assert not [r for r in mine(caplog) if r.levelno >= logging.INFO]

    # Back to push with the next report.
    await advance(hass, clock, 300 - 12)
    receive(hass, report(2, reason=1))
    await hass.async_block_till_done()
    assert hass.states.get(f"{P}_total_power").state == "123.4"
    assert coordinator.push_diagnostics()["losses"] == 1
    assert coordinator.push_diagnostics()["subscribed"] is True


async def test_safety_poll_failure_while_push_works_keeps_values(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock)
    receive(hass, report(1, reason=1))
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    await coordinator.async_refresh()
    assert hass.states.get(f"{P}_total_power").state == "123.4"
    assert coordinator.update_interval == timedelta(seconds=SAFETY_POLL_S)


async def test_night_and_dawn(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    coordinator = await setup(hass, entry, aioclient_mock)
    receive(hass, report(1, reason=1))
    await hass.async_block_till_done()

    # Dusk: the device switches off. Renewals go unanswered, polls fail.
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    await advance(hass, clock, 300)
    for _ in range(4):
        await advance(hass, clock, 3)
    assert hass.states.get(f"{P}_total_power").state == STATE_UNAVAILABLE
    # The night: subscribes keep going out every 5 min, polls back off.
    sent_before = len(transports[0].to(ADDRESS))
    await advance(hass, clock, 3600)
    # A round (subscribe + 3 resends) every 5 min, not every 90 s.
    assert len(transports[0].to(ADDRESS)) == sent_before + 12 * 4
    assert coordinator.update_interval == timedelta(seconds=600)
    assert coordinator.data.status is None

    # Dawn: the device boots and answers a subscribe with a new boot id.
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json=PUSH_STATUS)
    receive(hass, report(0, reason=1, boot_id=0x0BADCAFE))
    await hass.async_block_till_done()
    assert hass.states.get(f"{P}_total_power").state != STATE_UNAVAILABLE
    assert aioclient_mock.call_count == 1  # polled at once for the rarely changing values
    assert coordinator.update_interval == timedelta(seconds=SAFETY_POLL_S)

    assert not [r for r in mine(caplog) if r.levelno >= logging.WARNING]
    info = [r.getMessage() for r in mine(caplog) if r.levelno == logging.INFO]
    assert info == [
        f"{HOST_NAME} is not reachable (normal at night: it runs on solar power)",
        f"{HOST_NAME} is reachable again",
    ]


async def test_dawn_poll_first_subscribes_at_once(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock)
    for _ in range(4):
        await advance(hass, clock, 3)  # first subscribe unanswered: next try in 5 min
    sent = len(transports[0].to(ADDRESS))
    await coordinator.async_refresh()  # the device answers a poll
    assert len(transports[0].to(ADDRESS)) == sent + 1


async def test_restart_polls_for_new_firmware(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    await setup(hass, entry, aioclient_mock)
    receive(hass, report(5, reason=1))
    await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json={**PUSH_STATUS, "image": "2.0.6+0"})
    receive(hass, report(0, reason=3, boot_id=0x77))
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    assert transports[0].to(ADDRESS)[-1] == subscribe_datagram()


async def test_firmware_without_push_after_downgrade_stops_push(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock)
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    await coordinator.async_refresh()
    assert transports[0].to(ADDRESS)[-1] == unsubscribe_datagram()
    assert transports[0].closed
    assert coordinator.update_interval == timedelta(seconds=30)


async def test_unload_unsubscribes(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    await setup(hass, entry, aioclient_mock)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert transports[0].to(ADDRESS)[-1] == unsubscribe_datagram()
    assert transports[0].closed


async def test_reports_from_resolved_and_new_addresses(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    other = "fd00:aaaa::42"
    resolver.return_value = [ADDRESS, other]
    coordinator = await setup(hass, entry, aioclient_mock)
    await hass.async_block_till_done()
    receive(hass, report(1, reason=1), (other, 1337, 0, 0))
    await hass.async_block_till_done()
    assert hass.states.get(f"{P}_total_power").state == "123.4"

    # Re-resolution after failed polls: the new address is used and known.
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATUS_URL, exc=TimeoutError())
    aioclient_mock.get(NEW_STATUS_URL, json=PUSH_STATUS)
    resolver.return_value = [NEW_ADDRESS]
    await advance(hass, clock, 400)  # silence: lost, polled
    await coordinator.async_refresh()
    assert coordinator.client.address == NEW_ADDRESS
    await advance(hass, clock, 3)  # the open subscribe round resends to the new address
    assert transports[0].to(NEW_ADDRESS)
    assert NEW_ADDRESS in coordinator.push_diagnostics()["addresses"]


async def test_diagnostics_show_push_state(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
    hass_client: ClientSessionGenerator,
) -> None:
    await setup(hass, entry, aioclient_mock)
    receive(hass, report(1, reason=1))
    await advance(hass, clock, 20)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["push"] == {
        "supported": True,
        "port": 1337,
        "addresses": [ADDRESS],
        "subscribed": True,
        "last_report_age_s": 20.0,
        "losses": 0,
        "boot_id": "a1b2c3d4",
        "seq": 1,
    }


async def test_diagnostics_without_push(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
    hass_client: ClientSessionGenerator,
) -> None:
    await setup(hass, entry, aioclient_mock, DAY_STATUS)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["push"] == {"supported": False}


async def test_half_an_hour_of_answered_renewals(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    resolver: AsyncMock,
    transports: list[FakeTransport],
    clock: Clock,
) -> None:
    coordinator = await setup(hass, entry, aioclient_mock)
    receive(hass, report(1, reason=1))
    await hass.async_block_till_done()
    polls = aioclient_mock.call_count
    for seq in range(2, 22):  # 20 renewals, 90 s apart, each answered
        await advance(hass, clock, 90)
        receive(hass, report(seq, reason=1))
        await hass.async_block_till_done()
    assert len(transports[0].to(ADDRESS)) == 21
    # Only the poll already due at 30 s and one safety poll 15 min after it.
    assert aioclient_mock.call_count == polls + 2
    assert coordinator.push_diagnostics()["losses"] == 0
