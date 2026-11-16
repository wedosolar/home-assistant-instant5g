"""Base entity: one device per Instant 5G board."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import Instant5GCoordinator
from .models import Status


class Instant5GEntity(CoordinatorEntity[Instant5GCoordinator]):
    """Named by translation key under the device's wds-… name.

    needs_fresh_values: the entity shows inverter values, which are only valid
    while the device answers and its values are not stale. Others (Thread role,
    inverter state) only need the device to answer.
    """

    _attr_has_entity_name = True
    needs_fresh_values = True

    def __init__(self, coordinator: Instant5GCoordinator, key: str) -> None:
        """Entity `key` of the coordinator's device."""
        super().__init__(coordinator)
        host_name = coordinator.client.host_name
        self._attr_unique_id = f"{host_name}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, host_name)},
            name=host_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
            sw_version=coordinator.firmware,
        )

    @property
    def status(self) -> Status | None:
        """Latest status, None while the device is unreachable."""
        return self.coordinator.data.status if self.coordinator.data else None

    @property
    def available(self) -> bool:
        """Unavailable while the device is away (night) or its values are stale."""
        status = self.status
        if not super().available or status is None:
            return False
        return not (self.needs_fresh_values and status.stale)
