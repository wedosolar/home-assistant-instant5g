"""Inverter fault (the one status owners need to see besides the energy values)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import Instant5GConfigEntry
from .const import EVENT_FAULT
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
        self._last_fault: str | None = self._fault_text()

    def _fault_text(self) -> str | None:
        """The active faults in words; None without a fault or without fresh values."""
        if not self.available or self.status is None:
            return None
        text = self.status.fault_text
        return None if text in (None, "OK") else text

    @callback
    def _handle_coordinator_update(self) -> None:
        """Say which fault it is in the activity log, once per change."""
        text = self._fault_text()
        # Going unavailable (night) is not "cleared": only a fresh fault-free status is.
        fresh = self.available and self.status is not None
        if text != self._last_fault and (text is not None or fresh):
            # One context for the event and the state change that follows: the
            # activity details then show the fault as what happened.
            context = Context()
            self.hass.bus.async_fire(
                EVENT_FAULT,
                {
                    "entity_id": self.entity_id,
                    "name": self.coordinator.client.host_name,
                    "fault": text,
                },
                context=context,
            )
            self.async_set_context(context)
        if text is not None or fresh:
            self._last_fault = text
        super()._handle_coordinator_update()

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
