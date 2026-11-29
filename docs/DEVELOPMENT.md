# Development notes

Material moved out of the user README. The user README stays short: no firmware version
numbers, thresholds, port numbers or packet counts there.

## Tests and lint

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/python -m pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

`tests/test_static.py` replaces Home Assistant's hassfest checks (translations, manifest,
brand images) and fails on any brand name other than WeDoSolar.

## Smoke scripts (real devices, read only)

- `scripts/smoke_status.py [browse seconds]`: finds devices by mDNS, reads the status once
  from each with the integration's own client, prints the parsed values.
- `scripts/smoke_push.py <name or its end> [wait seconds]`: one status read; if the status
  shows push support, one subscribe, prints the decoded answer, one unsubscribe. No
  resends: the device has two subscriber places and someone else may be using it.

## How data arrives

The device pushes reports (`push.py`, `push_hub.py`; protocol in the firmware's
`src/push.h` and its golden vector, mirrored in `tests/test_push_protocol.py`):

- One IPv6 UDP socket for all devices, bound to an ephemeral port. Reports are matched to
  a device by source address (every address known for it); anything else is dropped.
- Subscribe at setup when the status shows `push_port`/`push_version`; renew every 90 s
  (keeps a host firewall's UDP flow open: Linux `nf_conntrack_udp_timeout_stream` is
  120 s); resend up to 3 times, 3 s apart; an unanswered renewal or more than 330 s of
  silence means push is lost; then a new round every 300 s. Unsubscribe on unload and
  shutdown.
- New boot id (or uptime going back) = the device restarted: subscribe again at once and
  read the status. Same boot id with a seq that is not newer = duplicate, dropped.
- Status requests (`GET /api/status`) are a silent safety net with fixed intervals, no
  user option: at setup; every 15 min while reports arrive (firmware, Thread role); every
  30 s while they do not; backing off to 10 min while the device is unreachable (night).
  An option stored by an earlier build (`scan_interval`) is ignored.
- Night: unreachable is data (status None), not an error: entities unavailable, one info
  line, no repair. At dawn the restarted device answers a subscribe and the values return.

Requests go to the IPv6 literal with that literal as `Host` (the firmware accepts any
bracketed literal); identity is checked on the answer by the base name: `wds-` + 8
characters, the SRP fallback suffix `-xxxx` stripped. The base name is the config entry's
unique id; `mdns_name` keeps the name last seen in mDNS for re-resolution.

## Values

- Input power is the device's own `pv1_w`/`pv2_w` (report: 0.1 W). Currents are in the
  inverter register's unit, 0.01 A.
- Per-input energy is apportioned: every increase of the inverter's total (0.1 kWh steps)
  is shared between the inputs in proportion to their power when the new total arrives
  (evenly when both are 0 or unknown). The inputs add up to the growth of the total since
  the device was added and never go backwards; a lower total (inverter replaced) restarts
  the count. Only the ratio of the inputs matters.
- Inverter state -1 (never polled or inverter not answering) is shown as "No inverter data".

## Diagnostics

The download holds the entry, the last raw status, the energy split and the push state
(supported, port, addresses, subscribed, last report age, losses, boot id, seq). Nothing is
redacted: the device API has no credentials.

## Pairing link

For a device not on Thread yet, the config flow can build a link to the Bluetooth setup page
that carries Home Assistant's Thread dataset in the URL fragment (never sent to a server).

## Brand images

`custom_components/instant5g/brand/icon.png` (256 px) and `icon@2x.png` (512 px), used by
Home Assistant 2026.3 and later; older versions show a placeholder.
