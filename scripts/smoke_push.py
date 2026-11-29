"""READ-ONLY push smoke test against ONE real device. Not part of the integration.

Finds the device by mDNS (_mbap._tcp; give its wds-… name or the end of it), reads
GET /api/status once, and only if that shows push_port: sends ONE subscribe from an
ephemeral UDP port, prints the decoded answer (and any other report within the wait),
then sends ONE unsubscribe. No resends, nothing else: the device has two subscriber
places and someone else may be using it.

    .venv/bin/python scripts/smoke_push.py a1c8-5e6f [seconds to wait, default 5]
"""

from __future__ import annotations

import asyncio
import socket
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import aiohttp
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.instant5g.api import Instant5GClient, Instant5GError, pick_address
from custom_components.instant5g.const import (
    SERVICE_TYPE,
    base_host_name,
    normalize_host_name,
)
from custom_components.instant5g.push import (
    decode_report,
    subscribe_datagram,
    unsubscribe_datagram,
)

BROWSE_S = 8


class Receiver(asyncio.DatagramProtocol):
    """Collects whatever arrives on the socket."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[bytes, Any]] = asyncio.Queue()

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self.queue.put_nowait((data, addr))

    def error_received(self, exc: Exception) -> None:
        print(f"  socket error: {exc}")


async def find(aiozc: AsyncZeroconf, wanted: str) -> tuple[str, list[str]] | None:
    names: set[str] = set()

    def on_change(
        zeroconf: object, service_type: str, name: str, state_change: ServiceStateChange
    ) -> None:
        if state_change is ServiceStateChange.Added:
            names.add(name)

    browser = AsyncServiceBrowser(aiozc.zeroconf, [SERVICE_TYPE], handlers=[on_change])
    await asyncio.sleep(BROWSE_S)
    await browser.async_cancel()
    for name in sorted(names):
        host_name = normalize_host_name(name.removesuffix(f".{SERVICE_TYPE}"))
        if host_name is None or not host_name.endswith(wanted):
            continue
        info = AsyncServiceInfo(SERVICE_TYPE, name)
        await info.async_request(aiozc.zeroconf, 3000)
        return host_name, info.parsed_addresses(IPVersion.V6Only)
    print(f"no device ending in {wanted!r} among {sorted(names)}")
    return None


async def main(wanted: str, wait_s: float) -> int:
    aiozc = AsyncZeroconf()
    found = await find(aiozc, wanted)
    await aiozc.async_close()
    if found is None:
        return 1
    host_name, addresses = found
    address = pick_address(addresses)
    print(f"{host_name}: addresses {addresses} -> {address}")
    if address is None:
        return 1
    async with aiohttp.ClientSession() as session:
        try:
            # As the config flow sets it up: identity = base name of the advertised name.
            client = Instant5GClient(session, address, base_host_name(host_name))
            status = await client.async_get_status()
        except Instant5GError as err:
            print(f"  no status: {type(err).__name__}: {err}")
            return 1
    print(f"  image {status.board_image}, version {status.board_version}")
    print(f"  device calls itself {status.host!r}, mDNS name {host_name!r}")
    print(f"  client identity {client.host_name!r}, Host header [{address}]")
    print(
        f"  push_port {status.raw.get('push_port')}, push_version {status.raw.get('push_version')}"
    )
    if status.push_port is None:
        print("  no push on this firmware: nothing sent")
        return 2

    loop = asyncio.get_running_loop()
    transport, receiver = await loop.create_datagram_endpoint(
        Receiver, local_addr=("::", 0), family=socket.AF_INET6
    )
    print(f"  listening on {transport.get_extra_info('sockname')}")
    target = (address, status.push_port, 0, 0)
    start = loop.time()
    transport.sendto(subscribe_datagram(), target)
    print("  sent subscribe")
    got = 0
    try:
        while True:
            remaining = wait_s - (loop.time() - start)
            if remaining <= 0:
                break
            try:
                data, source = await asyncio.wait_for(receiver.queue.get(), remaining)
            except TimeoutError:
                break
            report = decode_report(data)
            print(f"  {loop.time() - start:.2f} s from {source}: {len(data)} B")
            if report is None:
                print(f"    not a report: {data.hex()}")
                continue
            got += 1
            for key, value in asdict(report).items():
                print(f"    {key}: {value}")
            print(f"    boot_id hex: {report.boot_id:08x}")
            print(f"    source is the polled address: {source[0].split('%')[0] == address}")
    finally:
        transport.sendto(unsubscribe_datagram(), target)
        print("  sent unsubscribe")
        await asyncio.sleep(0.2)
        transport.close()
    print(f"{got} report(s)")
    return 0 if got else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 5)))
