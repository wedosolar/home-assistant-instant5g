"""Entities: three energy channels plus a few diagnostics."""

from __future__ import annotations

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import STATE_UNAVAILABLE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.instant5g.const import DOMAIN, EVENT_FAULT

from .const import DAY_STATUS, HOST_NAME, STALE_STATUS, STATUS_URL, status

P = f"sensor.{HOST_NAME.replace('-', '_')}"
B = f"binary_sensor.{HOST_NAME.replace('-', '_')}"

ENERGY_CHANNELS = {
    f"{P}_input_1_power": ("W", SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    f"{P}_input_2_power": ("W", SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    f"{P}_total_power": ("W", SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
    f"{P}_input_1_energy": ("kWh", SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING),
    f"{P}_input_2_energy": ("kWh", SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING),
    f"{P}_total_energy": ("kWh", SensorDeviceClass.ENERGY, SensorStateClass.TOTAL_INCREASING),
}

DISABLED = {
    f"{P}_inverter_state",
    f"{P}_thread_role",
    f"{P}_data_age",
}


async def test_energy_channels(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    ent_reg = er.async_get(hass)
    for entity_id, (unit, device_class, state_class) in ENERGY_CHANNELS.items():
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert state.attributes["unit_of_measurement"] == unit
        assert state.attributes["device_class"] == device_class
        assert state.attributes["state_class"] == state_class
        assert ent_reg.async_get(entity_id).entity_category is None

    assert hass.states.get(f"{P}_total_power").state == "0.2"
    assert hass.states.get(f"{P}_total_energy").state == "562.3"
    assert hass.states.get(f"{P}_input_1_power").state == "0.4"  # the device's own pv1_w
    assert hass.states.get(f"{P}_input_2_power").state == "0.2"
    # Counting starts when the device is added.
    assert hass.states.get(f"{P}_input_1_energy").state == "0.0"
    assert hass.states.get(f"{P}_input_2_energy").state == "0.0"


async def test_secondary_entities_disabled_by_default(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    ent_reg = er.async_get(hass)
    for entity_id in DISABLED:
        entry = ent_reg.async_get(entity_id)
        assert entry is not None, entity_id
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(entity_id) is None
    for entity_id in (f"{P}_inverter_state", f"{P}_thread_role", f"{P}_data_age"):
        assert ent_reg.async_get(entity_id).entity_category is EntityCategory.DIAGNOSTIC


async def test_problem_sensor(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    state = hass.states.get(f"{B}_inverter_fault")
    assert state.state == "off"
    assert state.attributes["device_class"] == "problem"
    assert state.attributes["fault_codes"] == []
    assert hass.states.get(f"{P}_fault").state == "OK"

    events = async_capture_events(hass, EVENT_FAULT)
    await _poll(hass, aioclient_mock, freezer, status(fault=(1 << 5) | (1 << 2)))
    assert [e.data["fault"] for e in events] == ["F02, F05 Grid-tied AC overcurrent"]
    assert events[0].data["entity_id"] == f"{B}_inverter_fault"
    # Same context as the state change: the activity details link the two.
    assert hass.states.get(f"{B}_inverter_fault").context.id == events[0].context.id
    await _poll(hass, aioclient_mock, freezer, status(fault=(1 << 5) | (1 << 2)))
    assert len(events) == 1  # once per change
    await _poll(hass, aioclient_mock, freezer, TimeoutError())
    assert len(events) == 1  # night is not "cleared"
    await _poll(hass, aioclient_mock, freezer, status(fault=(1 << 5) | (1 << 2)))
    assert len(events) == 1
    await _poll(hass, aioclient_mock, freezer, status(fault=0))
    assert events[-1].data["fault"] is None and len(events) == 2
    await _poll(hass, aioclient_mock, freezer, status(fault=(1 << 5) | (1 << 2)))
    state = hass.states.get(f"{B}_inverter_fault")
    assert state.state == "on"
    assert state.attributes["fault_codes"] == ["F02", "F05 Grid-tied AC overcurrent"]
    assert hass.states.get(f"{P}_fault").state == "F02, F05 Grid-tied AC overcurrent"


async def test_device_info(hass: HomeAssistant, setup_entry: MockConfigEntry) -> None:
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, HOST_NAME)})
    assert device.name == HOST_NAME
    assert device.manufacturer == "WeDoSolar"
    assert device.model == "Instant 5G"
    assert device.sw_version == "2.0.4+0 (inverter 2.2)"


async def test_energy_split_grows_with_total(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _poll(
        hass,
        aioclient_mock,
        freezer,
        status(energy_kwh=562.7, pv1_w=90.0, pv2_w=30.0),
    )
    assert float(hass.states.get(f"{P}_input_1_energy").state) == pytest.approx(0.3)
    assert float(hass.states.get(f"{P}_input_2_energy").state) == pytest.approx(0.1)


async def test_night_everything_unavailable(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _poll(hass, aioclient_mock, freezer, TimeoutError())
    for entity_id in [*ENERGY_CHANNELS, f"{B}_inverter_fault"]:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id


async def test_stale_values_unavailable(
    hass: HomeAssistant,
    setup_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _poll(hass, aioclient_mock, freezer, STALE_STATUS)
    for entity_id in [*ENERGY_CHANNELS, f"{B}_inverter_fault"]:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id


async def test_diagnostic_sensors(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    entry: MockConfigEntry,
    resolver: object,
    entity_registry_enabled_by_default: None,
) -> None:
    aioclient_mock.get(STATUS_URL, json=DAY_STATUS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(f"{P}_inverter_state").state == "running"
    assert hass.states.get(f"{P}_thread_role").state == "child"
    assert hass.states.get(f"{P}_data_age").state == "0"
    assert hass.states.get(f"{P}_input_1_voltage").state == "20.4"
    # The status current as given, in A, shown with 2 decimals.
    assert hass.states.get(f"{P}_input_1_current").state == "0.2"
    assert hass.states.get(f"{P}_input_2_current").state == "0.1"
    entity = er.async_get(hass).async_get(f"{P}_input_1_current")
    assert entity.options["sensor"]["suggested_display_precision"] == 2

    # Device on, inverter silent: the state says so; values are not trusted.
    await _poll(hass, aioclient_mock, freezer, STALE_STATUS)
    assert hass.states.get(f"{P}_inverter_state").state == "no_data"
    assert hass.states.get(f"{P}_data_age").state == "unknown"
    assert hass.states.get(f"{P}_input_1_voltage").state == STATE_UNAVAILABLE


async def _poll(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    reply: object,
) -> None:
    aioclient_mock.clear_requests()
    if isinstance(reply, Exception):
        aioclient_mock.get(STATUS_URL, exc=reply)
    else:
        aioclient_mock.get(STATUS_URL, json=reply)
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_logbook_says_which_fault(hass: HomeAssistant) -> None:
    from homeassistant.core import Event

    from custom_components.instant5g.logbook import async_describe_events

    described = {}
    async_describe_events(hass, lambda domain, event, fn: described.update({event: fn}))
    entry = described[EVENT_FAULT](
        Event(
            EVENT_FAULT,
            {"entity_id": "binary_sensor.x", "name": "n", "fault": "F09 PV2 overvoltage"},
        )
    )
    assert entry == {
        "name": "n",
        "message": "reported F09 PV2 overvoltage",
        "entity_id": "binary_sensor.x",
    }
    assert described[EVENT_FAULT](Event(EVENT_FAULT, {}))["message"] == "fault cleared"
