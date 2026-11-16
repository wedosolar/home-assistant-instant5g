"""Per-input energy estimated from the inverter's lifetime total.

The device reports one energy counter for both inputs (0.1 kWh steps). Each
increase of that counter is shared between the inputs in proportion to their
input power at the poll that sees it; with no usable power figures it is split
evenly. The inputs therefore always add up to the growth of the total since
counting began, and neither ever goes backwards.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any


@dataclass(frozen=True)
class EnergySplit:
    """Accumulated per-input energy and the last total it was derived from."""

    baseline_kwh: float | None = None
    input1_kwh: float = 0.0
    input2_kwh: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Plain values for storage."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> EnergySplit:
        """Restore from storage; anything unreadable starts from zero."""
        if not isinstance(data, dict):
            return cls()
        return cls(
            baseline_kwh=_number(data.get("baseline_kwh")),
            input1_kwh=_number(data.get("input1_kwh")) or 0.0,
            input2_kwh=_number(data.get("input2_kwh")) or 0.0,
        )


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _usable_power(value: float | None) -> float:
    return value if value is not None and value > 0 else 0.0


def apportion(
    split: EnergySplit,
    total_kwh: float | None,
    input1_w: float | None,
    input2_w: float | None,
) -> EnergySplit:
    """Share the growth of total_kwh since the last call between the two inputs.

    total_kwh None (no current reading) changes nothing. The first reading only
    sets the baseline. A decrease means the counter was reset or the inverter
    replaced: counting restarts from the new value and nothing is taken back.
    """
    if total_kwh is None:
        return split
    if split.baseline_kwh is None or total_kwh < split.baseline_kwh:
        return replace(split, baseline_kwh=total_kwh)

    delta = total_kwh - split.baseline_kwh
    if delta == 0:
        return split

    share1 = 0.5
    if input1_w is not None and input2_w is not None:
        power1 = _usable_power(input1_w)
        power2 = _usable_power(input2_w)
        if power1 + power2 > 0:
            share1 = power1 / (power1 + power2)
    part1 = delta * share1
    return EnergySplit(
        baseline_kwh=total_kwh,
        input1_kwh=split.input1_kwh + part1,
        input2_kwh=split.input2_kwh + (delta - part1),
    )
