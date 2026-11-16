"""READ-ONLY smoke test against real devices on this network. Not part of the integration.

Finds Instant 5G devices (_mbap._tcp, names wds-…) by mDNS, reads GET /api/status
once from each with the integration's own client, and prints the parsed values.
It sends nothing else: no control request of any kind.

    .venv/bin/python scripts/smoke_status.py [seconds to browse, default 8]

Run it in daylight: the devices are solar powered and off at night.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import asdict
from pathlib import Path

import aiohttp
from zeroconf import IPVersion, ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.instant5g.api import Instant5GClient, Instant5GError, pick_address
from custom_components.instant5g.const import SERVICE_TYPE, normalize_host_name


async def main(browse_s: float) -> int:
    """Browse, then read each device once."""
    names: set[str] = set()

    def on_change(
        zeroconf: object, service_type: str, name: str, state_change: ServiceStateChange
    ) -> None:
        if state_change is ServiceStateChange.Added:
            names.add(name)

    aiozc = AsyncZeroconf()
    browser = AsyncServiceBrowser(aiozc.zeroconf, [SERVICE_TYPE], handlers=[on_change])
    await asyncio.sleep(browse_s)
    await browser.async_cancel()

    found = 0
    async with aiohttp.ClientSession() as session:
        for name in sorted(names):
            host_name = normalize_host_name(name.removesuffix(f".{SERVICE_TYPE}"))
            if host_name is None:
                continue
            info = AsyncServiceInfo(SERVICE_TYPE, name)
            await info.async_request(aiozc.zeroconf, 3000)
            addresses = info.parsed_addresses(IPVersion.V6Only)
            address = pick_address(addresses)
            print(f"{host_name}: addresses {addresses} -> {address}")
            if address is None:
                continue
            client = Instant5GClient(session, address, host_name)
            loop = asyncio.get_running_loop()
            start = loop.time()
            try:
                status = await client.async_get_status()
            except Instant5GError as err:
                print(f"  no status: {type(err).__name__}: {err}")
                continue
            found += 1
            fields = {k: v for k, v in asdict(status).items() if k != "raw"}
            print(f"  {loop.time() - start:.2f} s")
            for key, value in fields.items():
                print(f"  {key}: {value}")
            print(f"  input1_power_w: {status.input1_power_w}")
            print(f"  input2_power_w: {status.input2_power_w}")
            print(f"  problem: {status.problem}")
    await aiozc.async_close()
    print(f"{len(names)} advertised, {found} answered")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(float(sys.argv[1]) if len(sys.argv) > 1 else 8)))
