"""Activity entries that say which fault the inverter reported."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_ENTITY_ID,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
)
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT_FAULT


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, str]]], None],
) -> None:
    """Describe the fault event."""

    @callback
    def describe(event: Event) -> dict[str, str]:
        fault = event.data.get("fault")
        return {
            LOGBOOK_ENTRY_NAME: event.data.get("name", "Instant 5G"),
            LOGBOOK_ENTRY_MESSAGE: f"reported {fault}" if fault else "fault cleared",
            LOGBOOK_ENTRY_ENTITY_ID: event.data.get("entity_id", ""),
        }

    async_describe_event(DOMAIN, EVENT_FAULT, describe)
