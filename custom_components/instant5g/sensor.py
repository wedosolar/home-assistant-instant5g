"""Sensors: power and energy for Input 1, Input 2 and Total, plus diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Instant5GConfigEntry
from .coordinator import Instant5GCoordinator, Instant5GData
from .entity import Instant5GEntity
from .models import THREAD_ROLES, InverterState


@dataclass(frozen=True, kw_only=True)
class Instant5GSensorDescription(SensorEntityDescription):
    """value_fn reads the coordinator data (status is not None when called)."""

    value_fn: Callable[[Instant5GData], float | int | str | None]
    needs_fresh_values: bool = True


def _power(
    key: str, value_fn: Callable[[Instant5GData], float | None]
) -> Instant5GSensorDescription:
    return Instant5GSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=1,
        value_fn=value_fn,
    )


def _energy(
    key: str, value_fn: Callable[[Instant5GData], float | None], precision: int
) -> Instant5GSensorDescription:
    return Instant5GSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=precision,
        value_fn=value_fn,
    )


def _electric(
    key: str,
    device_class: SensorDeviceClass,
    unit: str,
    value_fn: Callable[[Instant5GData], float | None],
    precision: int,
) -> Instant5GSensorDescription:
    return Instant5GSensorDescription(
        key=key,
        translation_key=key,
        device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=unit,
        suggested_display_precision=precision,
        value_fn=value_fn,
    )


SENSORS: tuple[Instant5GSensorDescription, ...] = (
    _power("input_1_power", lambda d: d.status.input1_power_w),
    _power("input_2_power", lambda d: d.status.input2_power_w),
    _power("total_power", lambda d: d.status.power_w),
    # Estimated: the device counts only the total (see energy_split.py).
    _energy("input_1_energy", lambda d: round(d.split.input1_kwh, 3), 2),
    _energy("input_2_energy", lambda d: round(d.split.input2_kwh, 3), 2),
    # The inverter's own lifetime counter.
    _energy("total_energy", lambda d: d.status.energy_kwh, 1),
    _electric(
        "input_1_voltage",
        SensorDeviceClass.VOLTAGE,
        UnitOfElectricPotential.VOLT,
        lambda d: d.status.pv1_v,
        1,
    ),
    _electric(
        "input_1_current",
        SensorDeviceClass.CURRENT,
        UnitOfElectricCurrent.AMPERE,
        lambda d: d.status.pv1_a,  # A, as the device gives it (0.01 A steps)
        2,
    ),
    _electric(
        "input_2_voltage",
        SensorDeviceClass.VOLTAGE,
        UnitOfElectricPotential.VOLT,
        lambda d: d.status.pv2_v,
        1,
    ),
    _electric(
        "input_2_current",
        SensorDeviceClass.CURRENT,
        UnitOfElectricCurrent.AMPERE,
        lambda d: d.status.pv2_a,
        2,
    ),
    # In words, so the logbook shows which fault it was.
    Instant5GSensorDescription(
        key="fault",
        translation_key="fault",
        value_fn=lambda d: d.status.fault_text,
    ),
    Instant5GSensorDescription(
        key="inverter_state",
        translation_key="inverter_state",
        device_class=SensorDeviceClass.ENUM,
        options=[state.value for state in InverterState],
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        needs_fresh_values=False,
        value_fn=lambda d: d.status.state.value if d.status.state else None,
    ),
    Instant5GSensorDescription(
        key="thread_role",
        translation_key="thread_role",
        device_class=SensorDeviceClass.ENUM,
        options=THREAD_ROLES,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        needs_fresh_values=False,
        value_fn=lambda d: d.status.thread_role,
    ),
    Instant5GSensorDescription(
        key="data_age",
        translation_key="data_age",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        needs_fresh_values=False,
        value_fn=lambda d: d.status.age_s,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Instant5GConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the device's sensors."""
    coordinator = entry.runtime_data
    async_add_entities(Instant5GSensor(coordinator, description) for description in SENSORS)


class Instant5GSensor(Instant5GEntity, SensorEntity):
    """One value from the status."""

    entity_description: Instant5GSensorDescription

    def __init__(
        self, coordinator: Instant5GCoordinator, description: Instant5GSensorDescription
    ) -> None:
        """Sensor for one description."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self.needs_fresh_values = description.needs_fresh_values

    @property
    def native_value(self) -> float | int | str | None:
        """Current value; None while unavailable."""
        if self.status is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)
