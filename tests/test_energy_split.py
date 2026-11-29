"""Per-input energy, apportioned from the inverter's lifetime total."""

from __future__ import annotations

import pytest

from custom_components.instant5g.energy_split import EnergySplit, apportion


def test_first_reading_sets_baseline_without_jump() -> None:
    split = apportion(EnergySplit(), 562.3, 10.0, 20.0)
    assert split.baseline_kwh == 562.3
    assert split.input1_kwh == 0.0
    assert split.input2_kwh == 0.0


def test_increase_is_shared_by_input_power() -> None:
    split = apportion(EnergySplit(baseline_kwh=100.0), 100.3, 100.0, 200.0)
    assert split.input1_kwh == pytest.approx(0.1)
    assert split.input2_kwh == pytest.approx(0.2)
    assert split.baseline_kwh == 100.3


def test_equal_split_when_both_inputs_zero() -> None:
    split = apportion(EnergySplit(baseline_kwh=100.0), 100.2, 0.0, 0.0)
    assert split.input1_kwh == pytest.approx(0.1)
    assert split.input2_kwh == pytest.approx(0.1)


def test_equal_split_when_input_power_unknown() -> None:
    split = apportion(EnergySplit(baseline_kwh=100.0), 100.2, None, 50.0)
    assert split.input1_kwh == pytest.approx(0.1)
    assert split.input2_kwh == pytest.approx(0.1)


def test_negative_input_power_counts_as_zero() -> None:
    split = apportion(EnergySplit(baseline_kwh=100.0), 100.2, -5.0, 50.0)
    assert split.input1_kwh == 0.0
    assert split.input2_kwh == pytest.approx(0.2)


def test_unknown_total_changes_nothing() -> None:
    before = EnergySplit(baseline_kwh=100.0, input1_kwh=1.0, input2_kwh=2.0)
    assert apportion(before, None, 10.0, 10.0) == before


def test_unchanged_total_changes_nothing() -> None:
    before = EnergySplit(baseline_kwh=100.0, input1_kwh=1.0, input2_kwh=2.0)
    assert apportion(before, 100.0, 10.0, 10.0) == before


def test_decrease_starts_new_baseline_and_never_goes_backwards() -> None:
    before = EnergySplit(baseline_kwh=562.3, input1_kwh=4.0, input2_kwh=5.0)
    after = apportion(before, 0.4, 10.0, 10.0)
    assert after.baseline_kwh == 0.4
    assert after.input1_kwh == 4.0
    assert after.input2_kwh == 5.0
    # Growth from the new baseline counts again.
    later = apportion(after, 0.6, 10.0, 10.0)
    assert later.input1_kwh == pytest.approx(4.1)
    assert later.input2_kwh == pytest.approx(5.1)


def test_gap_delta_uses_shares_of_the_next_poll() -> None:
    # After an outage the whole delta is shared with the powers seen now.
    split = apportion(EnergySplit(baseline_kwh=100.0), 102.0, 300.0, 100.0)
    assert split.input1_kwh == pytest.approx(1.5)
    assert split.input2_kwh == pytest.approx(0.5)


def test_tenth_kwh_steps_lose_nothing() -> None:
    split = EnergySplit()
    total = 500.0
    split = apportion(split, total, 1.0, 2.0)
    for step in range(1, 1001):
        total = round(500.0 + step * 0.1, 1)
        split = apportion(split, total, 1.0 + step % 7, 2.0 + step % 3)
    assert split.input1_kwh + split.input2_kwh == pytest.approx(100.0, abs=1e-9)


def test_inputs_always_sum_to_growth_of_total() -> None:
    split = apportion(EnergySplit(), 10.0, 1.0, 1.0)
    for total, p1, p2 in [(10.1, 5, 0), (10.4, 1, 3), (10.4, 0, 0), (11.0, None, None)]:
        split = apportion(split, total, p1, p2)
    assert split.input1_kwh + split.input2_kwh == pytest.approx(1.0)


def test_round_trip_through_dict() -> None:
    split = EnergySplit(baseline_kwh=1.5, input1_kwh=0.25, input2_kwh=0.75)
    assert EnergySplit.from_dict(split.as_dict()) == split


def test_from_dict_tolerates_missing_or_bad_values() -> None:
    assert EnergySplit.from_dict(None) == EnergySplit()
    assert EnergySplit.from_dict({"baseline_kwh": "x", "input1_kwh": 2}) == EnergySplit(
        input1_kwh=2.0
    )


@pytest.mark.parametrize("scale", [0.1, 10.0])
def test_unaffected_by_a_common_scale_error(scale: float) -> None:
    # The PV current unit (0.1 A or 0.01 A) is unconfirmed: per-input power may be 10x off.
    # Both inputs share the formula, so only their ratio matters, and it is unchanged.
    split = EnergySplit(baseline_kwh=100.0, input1_kwh=1.0, input2_kwh=2.0)
    right = apportion(split, 100.7, 45.1, 27.0)
    scaled = apportion(split, 100.7, 45.1 * scale, 27.0 * scale)
    assert scaled.input1_kwh == pytest.approx(right.input1_kwh)
    assert scaled.input2_kwh == pytest.approx(right.input2_kwh)
    assert scaled.input1_kwh + scaled.input2_kwh == pytest.approx(3.7)
