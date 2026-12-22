"""SLO, error-budget, burn-rate, and percentile calculations."""

import pytest

from probemesh.slo import (
    availability,
    burn_rate,
    error_budget,
    percentile,
    remaining_budget_ratio,
)


def test_percentile_interpolates_p50_p95_p99() -> None:
    values = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert percentile(values, 50) == 30.0
    assert percentile(values, 0) == 10.0
    assert percentile(values, 100) == 50.0
    p95 = percentile(values, 95)
    p99 = percentile(values, 99)
    assert p95 is not None and p99 is not None
    assert p95 > 40.0
    assert p99 > p95


def test_percentile_empty_and_single() -> None:
    assert percentile([], 95) is None
    assert percentile([12.5], 99) == 12.5


def test_percentile_rejects_out_of_range() -> None:
    with pytest.raises(ValueError):
        percentile([1.0], 120)


def test_availability_and_error_budget() -> None:
    assert availability(999, 1000) == 0.999
    assert availability(0, 0) is None
    assert error_budget(0.999) == pytest.approx(0.001)


def test_remaining_error_budget_full_and_exhausted() -> None:
    assert remaining_budget_ratio(1.0, 0.999) == pytest.approx(1.0)
    # Meeting the SLO exactly consumes the entire error budget.
    assert remaining_budget_ratio(0.999, 0.999) == pytest.approx(0.0)
    assert remaining_budget_ratio(0.998, 0.999) == pytest.approx(0.0)
    assert remaining_budget_ratio(0.9995, 0.999) == pytest.approx(0.5)
    assert remaining_budget_ratio(None, 0.999) is None


def test_burn_rate_multiwindow_math() -> None:
    # 1% errors against a 0.1% budget is a 10x burn.
    assert burn_rate(0.99, 0.999) == pytest.approx(10.0)
    assert burn_rate(1.0, 0.999) == pytest.approx(0.0)
    # Availability equal to the SLO target burns the budget at 1.0x.
    assert burn_rate(0.999, 0.999) == pytest.approx(1.0)
    assert burn_rate(None, 0.999) is None
    # Fast-page threshold for 2% of a 30-day budget in 1 hour is 14.4x.
    hourly_error_rate = 0.001 * 14.4
    assert burn_rate(1.0 - hourly_error_rate, 0.999) == pytest.approx(14.4)
