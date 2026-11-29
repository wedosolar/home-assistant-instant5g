# WeDoSolar Instant 5G for Home Assistant

Shows the production of a WeDoSolar **Instant 5G** micro-inverter in Home Assistant, locally
over Thread. No cloud, no account.

> **Unofficial, at your own risk.** WeDoSolar no longer exists. This integration is a
> self-help project for owners of existing devices: no warranty, no support. It only
> **reads** from the device; it never changes a setting and never switches anything.

## What you get

One device per Instant 5G, named after its network name (`wds-…`), with three channels:

| Channel | Power (W) | Energy (kWh) |
|---------|-----------|--------------|
| Input 1 (panel 1) | Input 1 power | Input 1 energy *(estimate, see below)* |
| Input 2 (panel 2) | Input 2 power | Input 2 energy *(estimate, see below)* |
| Total (AC output) | Total power | Total energy (the inverter's own counter) |

All three energy sensors can be added to the **Energy dashboard** as solar production. Add
either *Total energy*, or *Input 1 energy* and *Input 2 energy*, not both: otherwise the
production is counted twice.

Also:

- **Inverter fault** (problem sensor): on when the inverter reports a fault; the attribute
  `fault_codes` lists the codes, e.g. `F05 Grid-tied AC overcurrent`.
- Disabled by default (enable them on the device page if you want them): input voltage and
  current, inverter state, Thread role, data age. *Inverter state* shows "No inverter data"
  while the board has no values from the inverter (dusk, or the inverter does not answer).
  *Data age* is unknown while push reports arrive (they do not carry it).
- The device page shows the board firmware and the inverter firmware, e.g.
  `2.0.4+0 (inverter 2.2)`.

## How updates arrive

- **Firmware 2.0.5 and later: push.** Home Assistant subscribes to the device, and the
  device reports by itself when the power changes noticeably (by more than 5 W, and by more
  than 20 % or more than 50 W; changes below 10 W are left out), at once when the inverter
  state, a fault or the freshness of its values changes, and otherwise about every
  5 minutes. Home Assistant renews its subscription every 90 seconds (so that a firewall
  on the Home Assistant host keeps the way open for the reports), and still asks the device
  every 15 minutes for what the reports do not carry (firmware, Thread role).
- **What it costs the device:** each renewal is answered with one small report, about 400
  in a 10-hour day. With the other reports and the 15-minute poll, the device sends roughly
  1,000 to 1,300 small radio frames in such a day, instead of about 12,000 when polled every
  30 seconds: about ten times less radio traffic.
- **Older firmware, or when push stops working: polling** at the interval set in the
  options (30 seconds by default). If reports stop (the device does not answer a renewal,
  or nothing arrives for 5½ minutes), Home Assistant polls again at once and keeps trying
  to subscribe every 5 minutes; it returns to push with the next report. You do not need to do
  anything.

Each device accepts two subscribers at a time. If a third (another Home Assistant, a test
tool) subscribes, one is displaced: Home Assistant then simply polls until its next
subscription.

### Per-input energy is an estimate

The inverter counts only the **total** energy (in 0.1 kWh steps). *Total energy* is that
counter. *Input 1 energy* and *Input 2 energy* are calculated by this integration: every
increase of the total is shared between the inputs in proportion to their power at that
moment (evenly when both are 0 or unknown). So:

- Input 1 + Input 2 always equals what the total has grown since you added the device; they
  start at 0.
- They are an approximation, not a measurement. After a long gap (for example Home
  Assistant was off for hours) the whole increase is shared by the power seen at the next
  poll.
- If the total ever goes down (inverter replaced), counting restarts from the new value;
  the inputs never go backwards.

### Input power: unconfirmed scale

The inverter's documentation gives the PV current in 0.1 A; one formula in the board
firmware assumes 0.01 A. This has not been checked against a meter yet, so the input power
may be off by a factor of 10:

- On firmware **2.0.5 and later**, *Input 1 power* and *Input 2 power* are the device's own
  values (the formula that assumes 0.01 A). If the true unit is 0.1 A, they are ten times
  too **low**.
- On **older** firmware the integration calculates voltage × current with 0.1 A. If the true
  unit is 0.01 A, they are ten times too **high**.
- So the input power can change by a factor of 10 when you update the board firmware to
  2.0.5. Compare with *Total power* (the inverter's AC output, not affected) and please
  report what you see.

The per-input **energy** estimate is not affected: it only uses the ratio between the two
inputs, which is the same whatever the unit.

## Night

The Instant 5G runs on solar power. It switches off completely every evening and starts
again in the morning. During the night all its entities are **unavailable**. That is
normal, not an error: nothing is logged as an error and no repair is raised. The energy
statistics continue in the morning where they stopped.

While the device is away, Home Assistant asks it less often (up to every 10 minutes) and
returns to the normal interval as soon as it answers. With push (firmware 2.0.5), the
missing reports in the evening are expected too; Home Assistant keeps sending a small
subscribe message every 5 minutes, and in the morning the restarted device answers it and
the values are back.

## Requirements

- An Instant 5G with the Thread firmware **2.0.x or later** (2.0.5 or later for push),
  joined to your Thread network.
- A **Thread border router** on your home network (for example Home Assistant Connect ZBT-1
  or SkyConnect with OpenThread Border Router, an Apple TV / HomePod, a Google Nest hub).
- Home Assistant **2025.8** or later (tested with 2026.2).

The device's local interface has no password. It can only be reached from your home network.

## Installation

### Home Assistant 2026.11 and later: Marketplace

Since 2026.11, HACS is built into Home Assistant as the **Marketplace**. Adding a repository
that is not in its catalog needs a (free) GitHub account: the Marketplace asks you once to
connect it.

1. **Settings** > **Marketplace**. The first time, read the notice and select
   **I understand the risks and agree**.
2. In the upper-right corner, select **Add from link**.
3. Under **GitHub link**, enter `https://github.com/wedosolar/home-assistant-instant5g` and
   select **Add**. If you are asked for the type, choose **Integration** and select **Add**
   again.
4. Install **WeDoSolar Instant 5G**, then restart Home Assistant.

If you installed it with HACS before 2026.11, there is nothing to do: the Marketplace takes
over your HACS installations, and updates keep coming.

### Home Assistant 2026.10 and older: HACS (custom repository)

1. HACS > the three dots > **Custom repositories**.
2. Repository `https://github.com/wedosolar/home-assistant-instant5g`, type **Integration**.
3. Install **WeDoSolar Instant 5G**, then restart Home Assistant.

### By hand

Copy the folder `custom_components/instant5g` into the `custom_components` folder of your
Home Assistant configuration (create it if needed), then restart Home Assistant.

## Setup

Devices on your Thread network are **found automatically**: Settings > Devices & services
shows "Discovered: wds-…". Click **Add**. Do this in daylight: the device must be on.

If yours is not found: **Add integration** > *WeDoSolar Instant 5G* > *Add a device by name
or address*, and enter its name (`wds-…`) or its IPv6 address.

**Options** (on the integration's page): the poll interval, 30 seconds by default, at least
10. It applies when push is not available (see "How updates arrive"). Each request costs the
device a little radio traffic, and its flash memory a tiny bit of wear, so shorter is not
better.

### A device that is not on Thread yet (Bluetooth)

Home Assistant itself usually has no Bluetooth, so it cannot set up the device directly. It
can make a **pairing link** instead: **Add integration** > *WeDoSolar Instant 5G* > *Connect
Instant 5G to my Thread network*.

- Enter the **address of the pairing page** (the Instant 5G web page that talks to the device
  over Bluetooth). There is no default: enter the address you were given. Home Assistant
  remembers it for next time.
- Home Assistant shows a link. Open it in **Chrome** on a phone or computer with Bluetooth,
  next to the device, and follow the steps. The link carries your Thread network key, in
  the part of the address that browsers never send to a server. Do not share the link.
- When the device has joined, it is discovered as above.

This step needs Home Assistant to know your Thread network (Settings > Devices & services >
Thread). It does not change anything on the device by itself.

## Troubleshooting

- **"The device does not answer"**: it is probably night, or very early. Try in daylight.
- **Not discovered**: check that your Thread border router is on and that the device has
  joined your Thread network. On networks where mDNS does not reach Home Assistant, add it
  by name or IPv6 address.
- **"This is not an Instant 5G device"**: the address belongs to something else, or the
  device's address changed. Use the name (`wds-…`) instead of the address.
- **Unavailable in daylight**: the inverter may not get enough sun yet, or it is not answering
  the board (enable *Inverter state*: "No inverter data").
- **Input power looks ten times too high or too low**: see "Input power: unconfirmed scale".
- **Push does not work on 2.0.5** (values change only at the poll interval; diagnostics show
  `"subscribed": false`): the reports are UDP messages from the device's port 1337 to Home
  Assistant. A firewall on the Home Assistant host, or a container without host networking,
  can drop them. Polling keeps working either way.
- **Diagnostics**: the integration's page > the three dots > *Download diagnostics*. It
  contains the last answer of the device and the push state (subscribed, age of the last
  report, how often push was lost); nothing secret.

## Development

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

`scripts/smoke_status.py` reads the status of real devices on your network once (read only)
and prints what the integration makes of it. `scripts/smoke_push.py wds-…` subscribes to one
device (firmware 2.0.5), prints the decoded answer and unsubscribes again (one subscribe, one
unsubscribe, no resends).

## Licence

Apache License 2.0, see [LICENSE](LICENSE).
