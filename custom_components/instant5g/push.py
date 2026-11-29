"""Push reports over Thread (firmware 2.0.5 and later): datagrams and the subscription rules.

No I/O here (see push_hub.py). The device's description of the protocol is the
firmware's src/push.h; its golden vector is in tests/test_push_protocol.py.

A client subscribes by sending a 44-byte request to UDP port push_port (from
GET /api/status) from the port that should receive the reports. The device
answers every subscribe or renewal with one report and then reports big power
changes, events (state, fault, flags) and a heartbeat about every 306 s. A
subscription lasts 10 minutes after its last subscribe and is forgotten on
reboot. Every field is little endian.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, NamedTuple

VERSION = 1
DATAGRAM_LEN = 44

# Renew far inside the device's 10-minute lifetime, and often enough that a stateful
# firewall on the Home Assistant host keeps the UDP flow open for the reports: Linux
# conntrack forgets a replied UDP flow after net.netfilter.nf_conntrack_udp_timeout_stream
# (120 s by default). Each renewal costs the device one answer report.
RENEW_S = 90.0
# While push is lost (the device is off at night, or displaced), try again this often.
RETRY_S = 300.0
# No answer within this: resend the subscribe, up to RESENDS times, then give up the round.
RESEND_S = 3.0
RESENDS = 3
# Heartbeat (305.7 s) plus margin: silence longer than this means the push path is lost.
SILENCE_S = 330.0

_MAGIC = b"WDP"
_STATE_UNKNOWN = 0xFFFF
_FLAG_STALE = 0x01
_FLAG_FLASHING = 0x02
_FLAG_INV_VERSION_UNKNOWN = 0x04

# 0 magic+op, 4 version, 5 reason, 6 seq, 8 boot id, 12 uptime, 16 power, 18/20 PV power,
# 22/24 PV voltage, 26/28 PV current, 30 energy, 34 state, 36 fault, 40 inverter version,
# 42 flags, 43 reserved.
_REPORT = struct.Struct("<4sBBHIIHHHHHHHIHIHBx")
assert _REPORT.size == DATAGRAM_LEN


class Reason(IntEnum):
    """Why the device sent a report."""

    SUBSCRIBED = 1
    EVENT = 2
    CHANGE = 3
    HEARTBEAT = 4


@dataclass(frozen=True)
class Report:
    """One report, in the units of GET /api/status (W, V, kWh; current as pv1_a)."""

    reason: Reason
    seq: int
    boot_id: int
    uptime_s: int
    power_w: float
    pv1_w: float
    pv2_w: float
    pv1_v: float
    pv2_v: float
    pv1_a: float
    pv2_a: float
    energy_kwh: float
    state: int  # -1: no inverter data, as /api/status
    fault: int
    inv_version: int | None
    stale: bool
    flashing: bool


def _request(op: bytes) -> bytes:
    return (_MAGIC + op + bytes([VERSION])).ljust(DATAGRAM_LEN, b"\x00")


def subscribe_datagram() -> bytes:
    """Subscribe or renew."""
    return _request(b"S")


def unsubscribe_datagram() -> bytes:
    """Unsubscribe."""
    return _request(b"U")


def decode_report(data: bytes) -> Report | None:
    """The report in data, or None for anything else (length, magic, version, reason)."""
    if len(data) != DATAGRAM_LEN:
        return None
    (
        magic,
        version,
        reason,
        seq,
        boot_id,
        uptime_s,
        power,
        pv1_w,
        pv2_w,
        pv1_v,
        pv2_v,
        pv1_a,
        pv2_a,
        energy,
        state,
        fault,
        inv_version,
        flags,
    ) = _REPORT.unpack(data)
    if magic != _MAGIC + b"R" or version != VERSION or reason not in Reason._value2member_map_:
        return None
    return Report(
        reason=Reason(reason),
        seq=seq,
        boot_id=boot_id,
        uptime_s=uptime_s,
        power_w=power / 10,
        pv1_w=pv1_w / 10,
        pv2_w=pv2_w / 10,
        pv1_v=pv1_v / 10,
        pv2_v=pv2_v / 10,
        # Register unit; /api/status shows it divided by 10 (pv1_a), so does this.
        pv1_a=pv1_a / 10,
        pv2_a=pv2_a / 10,
        energy_kwh=energy / 10,
        state=-1 if state == _STATE_UNKNOWN else state,
        fault=fault,
        inv_version=None if flags & _FLAG_INV_VERSION_UNKNOWN else inv_version,
        stale=bool(flags & _FLAG_STALE),
        flashing=bool(flags & _FLAG_FLASHING),
    )


def seq_newer(new: int, old: int) -> bool:
    """Whether 16-bit sequence number new comes after old (serial number arithmetic)."""
    return 0 < (new - old) % 0x10000 < 0x8000


class Verdict(Enum):
    """What a received report means for the session."""

    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"  # same boot, seq not newer: drop it
    RESTARTED = "restarted"  # new boot: the values are valid, the device restarted


class Step(NamedTuple):
    """What to do after PushSession.poll."""

    send: bool  # send a subscribe now
    lost: bool  # the push path was just lost


class PushSession:
    """One device's subscription, driven by a clock in seconds (no I/O).

    Healthy means a report was accepted and neither silence nor an unanswered
    renewal has said otherwise since. A subscribe round is one subscribe plus up
    to RESENDS resends RESEND_S apart. The next round starts RENEW_S after an
    answer, or RETRY_S after the start of a round that got none (the device may
    be off for the night).
    """

    def __init__(self, now: float) -> None:
        """Subscribe at once."""
        self.healthy = False
        self.losses = 0
        self._next_round = now
        self._sends = 0  # in the current round; 0 = no round open
        self._last_send = now
        self._last_report: float | None = None
        self._boot_id: int | None = None
        self._seq = 0
        self._uptime = 0

    def poll(self, now: float) -> Step:
        """Advance to now: whether to send a subscribe, and whether push was just lost."""
        lost = False
        if self.healthy and self._last_report is not None:
            if now - self._last_report > SILENCE_S:
                lost = self._lose()
        if self._sends:
            if now - self._last_send < RESEND_S:
                return Step(False, lost)
            if self._sends <= RESENDS:
                return Step(self._send(now), lost)
            self._sends = 0
            lost = self._lose() or lost
        if now >= self._next_round:
            self._next_round = now + RETRY_S
            return Step(self._send(now), lost)
        return Step(False, lost)

    def next_wakeup(self, now: float) -> float:
        """When poll needs to run next."""
        times = [self._last_send + RESEND_S if self._sends else self._next_round]
        if self.healthy and self._last_report is not None:
            times.append(self._last_report + SILENCE_S + 1)
        return max(now, min(times))

    def receive(self, report: Report, now: float) -> Verdict:
        """Take a report from this device."""
        verdict = Verdict.ACCEPTED
        if self._boot_id is not None:
            if report.boot_id != self._boot_id or (
                report.uptime_s < self._uptime and seq_newer(report.seq, self._seq)
            ):
                verdict = Verdict.RESTARTED
            elif not seq_newer(report.seq, self._seq):
                return Verdict.DUPLICATE
        self._boot_id = report.boot_id
        self._seq = report.seq
        self._uptime = report.uptime_s
        self._last_report = now
        self.healthy = True
        if report.reason is Reason.SUBSCRIBED:
            self._sends = 0
            self._next_round = now + RENEW_S
        elif verdict is Verdict.RESTARTED:
            # A new boot has forgotten every subscriber.
            self._round_soon(now)
        return verdict

    def request_now(self, now: float) -> None:
        """Subscribe at once (the device is back), unless push is healthy."""
        if not self.healthy:
            self._round_soon(now)

    def as_dict(self, now: float) -> dict[str, Any]:
        """State for the diagnostics download."""
        return {
            "subscribed": self.healthy,
            "last_report_age_s": None
            if self._last_report is None
            else round(now - self._last_report, 1),
            "losses": self.losses,
            "boot_id": None if self._boot_id is None else f"{self._boot_id:08x}",
            "seq": None if self._boot_id is None else self._seq,
        }

    def _round_soon(self, now: float) -> None:
        if not self._sends:
            self._next_round = now

    def _send(self, now: float) -> bool:
        self._sends += 1
        self._last_send = now
        return True

    def _lose(self) -> bool:
        if not self.healthy:
            return False
        self.healthy = False
        self.losses += 1
        return True
