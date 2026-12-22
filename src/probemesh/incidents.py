"""Incident lifecycle decisions: confirmation thresholds, cooldown, and flapping."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from probemesh.clock import ensure_utc

IncidentAction = Literal["none", "open", "update", "escalate", "resolve"]


@dataclass(frozen=True, slots=True)
class IncidentDecision:
    """Outcome of evaluating a probe result against the incident state machine."""

    action: IncidentAction
    suppress_alert: bool
    reason: str


def in_cooldown(
    last_resolved_at: datetime | None,
    cooldown_seconds: int,
    now: datetime,
) -> bool:
    """Return True when a recently resolved monitor is still cooling down."""
    if last_resolved_at is None or cooldown_seconds <= 0:
        return False
    elapsed = ensure_utc(now) - ensure_utc(last_resolved_at)
    return elapsed < timedelta(seconds=cooldown_seconds)


def is_flapping(transition_count: int, flap_threshold: int) -> bool:
    """Return True when open/resolve transitions exceed the flap threshold."""
    return transition_count >= flap_threshold


def decide_incident(
    *,
    success: bool,
    consecutive_failures: int,
    consecutive_successes: int,
    failure_threshold: int,
    recovery_threshold: int,
    has_active_incident: bool,
    incident_failure_count: int,
    escalate_after_failures: int,
    already_escalated: bool,
    last_resolved_at: datetime | None,
    cooldown_seconds: int,
    recent_transitions: int,
    flap_threshold: int,
    now: datetime,
) -> IncidentDecision:
    """Decide the next incident action for a confirmed probe result.

    Consecutive failures must reach `failure_threshold` before an incident opens.
    Consecutive successes must reach `recovery_threshold` before it resolves.
    Cooldown blocks immediate reopen. Flapping suppresses alert delivery.
    """
    suppress = is_flapping(recent_transitions, flap_threshold)

    if success:
        if has_active_incident and consecutive_successes >= recovery_threshold:
            return IncidentDecision(
                action="resolve",
                suppress_alert=suppress,
                reason="recovery threshold reached",
            )
        return IncidentDecision(action="none", suppress_alert=suppress, reason="healthy sample")

    if consecutive_failures < failure_threshold:
        return IncidentDecision(
            action="none",
            suppress_alert=suppress,
            reason="failure confirmation pending",
        )

    if has_active_incident:
        if not already_escalated and incident_failure_count >= escalate_after_failures:
            return IncidentDecision(
                action="escalate",
                suppress_alert=suppress,
                reason="escalation threshold reached",
            )
        return IncidentDecision(
            action="update",
            suppress_alert=suppress,
            reason="incident already open",
        )

    if in_cooldown(last_resolved_at, cooldown_seconds, now):
        return IncidentDecision(
            action="none",
            suppress_alert=True,
            reason="cooldown active",
        )

    return IncidentDecision(
        action="open",
        suppress_alert=suppress,
        reason="failure threshold reached",
    )


def fingerprint_for(monitor_id: str) -> str:
    """Return the deduplication key for a monitor incident."""
    return f"monitor:{monitor_id}"
