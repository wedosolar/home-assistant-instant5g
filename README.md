# WeDoSolar Instant 5G for Home Assistant

Shows the production of a WeDoSolar **Instant 5G** micro-inverter in Home Assistant,
locally over Thread.

## No warranty

Unofficial, at your own risk. WeDoSolar no longer exists: no warranty, no support. This
integration only **reads** from the device; it changes nothing on it.

## BTHome works without this integration

The Instant 5G also broadcasts its values over Bluetooth. Home Assistant's built-in
**BTHome** integration reads them with a Bluetooth adapter or proxy near the device, no
extra integration needed: see [wedosolar.com](https://www.wedosolar.com/en/#bthome).

## Firmware

This integration needs the **latest device firmware**. Get it at
[wedosolar.com](https://www.wedosolar.com/en/#update); it is installed from that web page
over Bluetooth.

## Thread, not Matter

This integration is only for devices connected over **Thread**. The Instant 5G is **not a
Matter device** and does not appear in Matter controllers (Google Home, Apple Home). You
need a Thread border router on your network.

## Giving the device your Thread network

A device that is not on Thread yet gets your network from Home Assistant:

1. Home Assistant must know your Thread network: **Settings** > **Devices & services** >
   **Thread**. For a Google or Apple network, open the Home Assistant app on your phone
   and sync the Thread credentials there first.
2. **Settings** > **Devices & services** > **Add integration** > *WeDoSolar Instant 5G* >
   *Connect Instant 5G to my Thread network*. Home Assistant shows a link.
3. Open the link in Chrome on a phone or computer with Bluetooth, next to the device, in
   daylight. Connect to the device and select **Join this network**.

The link contains your Thread network key: do not share it. The device then appears under
**Discovered**.

## Install

1. **Settings** > **Marketplace** > **Add from link**.
2. Enter `https://github.com/wedosolar/home-assistant-instant5g` and select **Add**.
3. Install **WeDoSolar Instant 5G**.
4. **Restart Home Assistant** (**Settings** > **System** > **Repairs** shows
   "Restart required").
5. The device appears under **Settings** > **Devices & services** > **Discovered**: select
   **Add**. If it does not: **Add integration** > *WeDoSolar Instant 5G* > *Add a device by
   name or address*; you find both on the setup page
   ([wedosolar.com](https://www.wedosolar.com/en/#update)).

Before Home Assistant 2026.11: HACS > **Custom repositories** > the repository URL above,
type **Integration**. By hand: copy `custom_components/instant5g` into your
`custom_components` folder and restart.

## What you get

| | Power | Energy |
|---|---|---|
| Input 1 | Input 1 power | Input 1 energy (estimate) |
| Input 2 | Input 2 power | Input 2 energy (estimate) |
| Total | Total power | Total energy (the inverter's own counter) |

Add either *Total energy* or *Input 1* and *Input 2 energy* to the Energy dashboard, not
both.

The device runs on solar power and is off at night; its entities are unavailable then.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
