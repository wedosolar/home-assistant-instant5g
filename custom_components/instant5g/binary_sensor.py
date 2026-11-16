"""Inverter fault (the one status owners need to see besides the energy values)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Instant5GConfigEntry
from .coordinator import Instant5GCoordinator
from .entity import Instant5GEntity
from .models import fault_codes


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Instant5GConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the fault sensor."""
    async_add_entities([Instant5GFaultSensor(entry.runtime_data)])


class Instant5GFaultSensor(Instant5GEntity, BinarySensorEntity):
    """On while the inverter reports fault bits or the fault state."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "inverter_fault"

    def __init__(self, coordinator: Instant5GCoordinator) -> None:
        """Fault sensor of the coordinator's device."""
        super().__init__(coordinator, "inverter_fault")

    @property
    def is_on(self) -> bool | None:
        """True on a fault."""
        return self.status.problem if self.status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The firmware's fault codes, e.g. "F05 Grid-tied AC overcurrent"."""
        fault = self.status.fault if self.status else None
        codes = fault_codes(fault) if fault else []
        return {"fault_codes": [code if text is None else f"{code} {text}" for code, text in codes]}
