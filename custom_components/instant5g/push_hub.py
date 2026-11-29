"""Push reports: one UDP socket for the whole integration, one subscription per device.

The socket is IPv6, bound to an ephemeral port, opened with the first device
and closed with the last. A report is passed to the device it comes from, by
source address (every address known for that device); anything else is
dropped without a word. Normal traffic is logged at debug level only: a device
that is off for the night is not news.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Callable, Iterable
from time import monotonic
from typing import Any, Protocol

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN
from .push import (
    PushSession,
    Report,
    Verdict,
    decode_report,
    subscribe_datagram,
    unsubscribe_datagram,
)

_LOGGER = logging.getLogger(__name__)

_HUB_KEY = f"{DOMAIN}_push_hub"


class PushListener(Protocol):
    """What a device's subscription tells its coordinator."""

    def push_report(self, report: Report, restarted: bool) -> None:
        """A new report from the device (restarted: it rebooted since the last one)."""

    def push_lost(self) -> None:
        """Push stopped working (silence or an unanswered renewal)."""


def _normalize(address: str) -> str | None:
    """Comparable form of an IPv6 address (scope dropped), None if not one."""
    try:
        addr = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None
    return addr.compressed if addr.version == 6 else None


@callback
def async_get_hub(hass: HomeAssistant) -> PushHub:
    """The integration's one hub."""
    hub: PushHub | None = hass.data.get(_HUB_KEY)
    if hub is None:
        hub = hass.data[_HUB_KEY] = PushHub(hass)
    return hub


class PushHub(asyncio.DatagramProtocol):
    """The socket and the devices listening on it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """No socket until the first device."""
        self._hass = hass
        self._transport: asyncio.DatagramTransport | None = None
        # Devices are set up concurrently: one socket only.
        self._lock = asyncio.Lock()
        self._devices: set[PushDevice] = set()

    async def async_add(self, device: PushDevice) -> bool:
        """Register a device; False if no socket can be opened (no IPv6)."""
        async with self._lock:
            if self._transport is None:
                try:
                    self._transport = await self._async_open()
                except OSError as err:
                    _LOGGER.debug("No push socket (%s): polling only", err)
                    return False
                _LOGGER.debug("Push socket on %s", self._transport.get_extra_info("sockname"))
            self._devices.add(device)
            return True

    def remove(self, device: PushDevice) -> None:
        """Unregister a device; the last one closes the socket."""
        self._devices.discard(device)
        if not self._devices and self._transport is not None:
            self._transport.close()
            self._transport = None

    def send(self, address: str, port: int, data: bytes) -> None:
        """Send one datagram; failures only mean no answer will come."""
        if self._transport is None:
            return
        try:
            self._transport.sendto(data, (address, port, 0, 0))
        except OSError as err:
            _LOGGER.debug("Push datagram to %s not sent: %s", address, err)

    async def _async_open(self) -> asyncio.DatagramTransport:
        transport, _ = await self._hass.loop.create_datagram_endpoint(
            lambda: self, local_addr=("::", 0), family=socket.AF_INET6
        )
        return transport

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        """Pass a report to the device it comes from; drop everything else."""
        source = _normalize(str(addr[0]))
        device = next((d for d in self._devices if source in d.addresses), None)
        if device is None:
            return
        report = decode_report(data)
        if report is None:
            return
        device.handle(report)

    def error_received(self, exc: Exception) -> None:
        """ICMP errors (device off, no route): the subscription logic copes with silence."""
        _LOGGER.debug("Push socket: %s", exc)


class PushDevice:
    """One device's subscription: subscribe, renew, resend, notice loss and restarts."""

    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        address: str,
        port: int,
        listener: PushListener,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Subscriptions go to address (the address polled) and port (push_port)."""
        self._hass = hass
        self._name = name
        self._port = port
        self._listener = listener
        self._clock = clock or monotonic
        self._hub = async_get_hub(hass)
        self._session: PushSession | None = None
        self._unsub_timer: CALLBACK_TYPE | None = None
        self.addresses: set[str] = set()
        self._address = address
        self.add_addresses([address])

    @property
    def port(self) -> int:
        """The device's push port."""
        return self._port

    @property
    def healthy(self) -> bool:
        """Reports are arriving."""
        return self._session is not None and self._session.healthy

    def add_addresses(self, addresses: Iterable[str]) -> None:
        """More addresses reports from this device may come from."""
        self.addresses |= {a for a in map(_normalize, addresses) if a is not None}

    def set_address(self, address: str) -> None:
        """The device's current address: subscriptions go there from now on."""
        self._address = address
        self.add_addresses([address])

    async def async_start(self) -> bool:
        """Subscribe; False if push cannot work here (then the coordinator polls)."""
        if not await self._hub.async_add(self):
            return False
        self._session = PushSession(self._clock())
        self._run()
        return True

    @callback
    def stop(self) -> None:
        """Unsubscribe (frees one of the device's two places) and forget the device."""
        self._cancel_timer()
        if self._session is not None:
            self._hub.send(self._address, self._port, unsubscribe_datagram())
            self._session = None
        self._hub.remove(self)

    @callback
    def request_now(self) -> None:
        """The device answered a poll: if push is not working, subscribe at once."""
        if self._session is not None and not self._session.healthy:
            self._session.request_now(self._clock())
            self._run()

    def handle(self, report: Report) -> None:
        """A valid report from one of this device's addresses."""
        if self._session is None:
            return
        verdict = self._session.receive(report, self._clock())
        _LOGGER.debug(
            "%s: report %s seq %d (%s)", self._name, report.reason.name, report.seq, verdict.value
        )
        if verdict is not Verdict.DUPLICATE:
            self._listener.push_report(report, verdict is Verdict.RESTARTED)
        self._run()

    def as_dict(self) -> dict[str, Any]:
        """State for the diagnostics download."""
        info: dict[str, Any] = {"port": self._port, "addresses": sorted(self.addresses)}
        if self._session is not None:
            info.update(self._session.as_dict(self._clock()))
        return info

    @callback
    def _run(self, _now: Any = None) -> None:
        self._cancel_timer()
        if self._session is None:
            return
        now = self._clock()
        step = self._session.poll(now)
        if step.send:
            _LOGGER.debug("%s: subscribe to [%s]:%d", self._name, self._address, self._port)
            self._hub.send(self._address, self._port, subscribe_datagram())
        if step.lost:
            _LOGGER.debug("%s: push lost, polling", self._name)
            self._listener.push_lost()
        if self._session is not None:
            delay = self._session.next_wakeup(now) - now
            self._unsub_timer = async_call_later(self._hass, delay, self._run)

    def _cancel_timer(self) -> None:
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None
