"""SLO availability, error-budget, burn-rate, and latency percentile math."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta

from probemesh.clock import ensure_utc
from probemesh.models import ProbeResult


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Return the requested percentile using linear interpolation."""
    if not values:
        return None
    if pct < 0 or pct > 100:
        raise ValueError("percentile must be between 0 and 100")
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    weight = rank - low
    return float(ordered[low] * (1.0 - weight) + ordered[high] * weight)


def availability(success_count: int, sample_count: int) -> float | None:
    """Return success ratio, or None when there are no samples."""
    if sample_count <= 0:
        return None
    return success_count / sample_count


def error_budget(slo_target: float) -> float:
    """Return the allowed error fraction for an SLO target."""
    return 1.0 - slo_target


def remaining_budget_ratio(availability_value: float | None, slo_target: float) -> float | None:
    """Return remaining error budget as a fraction of the original budget.

    1.0 means the full budget remains. 0.0 means the budget is exhausted.
    Values below 0 are clamped to 0.
    """
    if availability_value is None:
        return None
    budget = error_budget(slo_target)
    if budget <= 0:
        return 0.0 if availability_value < 1.0 else 1.0
    consumed = (1.0 - availability_value) / budget
    return max(0.0, 1.0 - consumed)


def burn_rate(availability_value: float | None, slo_target: float) -> float | None:
    """Return how quickly the error budget is being consumed.

    A burn rate of 1.0 exhausts the budget exactly at the end of the SLO window.
    Google SRE multi-window alerting typically pages at 14.4x over 1h and 6x over 6h
    for a 30-day 99.9% SLO.
    """
    if availability_value is None:
        return None
    budget = error_budget(slo_target)
    if budget <= 0:
        return 0.0 if availability_value >= 1.0 else math.inf
    return (1.0 - availability_value) / budget


def window_stats(
    results: Sequence[ProbeResult],
    *,
    since: datetime,
) -> tuple[int, int, list[float]]:
    """Count successes and collect latencies for results at or after `since`."""
    success_count = 0
    sample_count = 0
    latencies: list[float] = []
    cutoff = ensure_utc(since)
    for result in results:
        checked_at = ensure_utc(result.checked_at)
        if checked_at < cutoff:
            continue
        sample_count += 1
        if result.success:
            success_count += 1
        latencies.append(result.latency_ms)
    return success_count, sample_count, latencies


def rolling_since(
    now: datetime, *, days: int | None = None, seconds: int | None = None
) -> datetime:
    """Return the start of a rolling window ending at `now`."""
    if days is not None:
        return now - timedelta(days=days)
    if seconds is not None:
        return now - timedelta(seconds=seconds)
    raise ValueError("either days or seconds is required")
