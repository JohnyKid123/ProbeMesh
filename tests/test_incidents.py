"""Incident confirmation, recovery, cooldown, flapping, and escalation."""

from datetime import UTC, datetime, timedelta

from probemesh.incidents import decide_incident, fingerprint_for, in_cooldown, is_flapping

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _decide(**overrides: object):
    payload = {
        "success": False,
        "consecutive_failures": 1,
        "consecutive_successes": 0,
        "failure_threshold": 3,
        "recovery_threshold": 2,
        "has_active_incident": False,
        "incident_failure_count": 0,
        "escalate_after_failures": 6,
        "already_escalated": False,
        "last_resolved_at": None,
        "cooldown_seconds": 300,
        "recent_transitions": 0,
        "flap_threshold": 4,
        "now": NOW,
    }
    payload.update(overrides)
    return decide_incident(**payload)  # type: ignore[arg-type]


def test_failure_confirmation_pending() -> None:
    decision = _decide(consecutive_failures=2)
    assert decision.action == "none"
    assert decision.reason == "failure confirmation pending"


def test_opens_after_failure_threshold() -> None:
    decision = _decide(consecutive_failures=3)
    assert decision.action == "open"
    assert decision.suppress_alert is False


def test_deduplicates_open_incident() -> None:
    decision = _decide(
        consecutive_failures=4,
        has_active_incident=True,
        incident_failure_count=4,
    )
    assert decision.action == "update"


def test_escalates_after_threshold() -> None:
    decision = _decide(
        consecutive_failures=6,
        has_active_incident=True,
        incident_failure_count=6,
        already_escalated=False,
    )
    assert decision.action == "escalate"


def test_recovery_requires_consecutive_successes() -> None:
    pending = _decide(
        success=True,
        consecutive_failures=0,
        consecutive_successes=1,
        has_active_incident=True,
    )
    assert pending.action == "none"
    resolved = _decide(
        success=True,
        consecutive_failures=0,
        consecutive_successes=2,
        has_active_incident=True,
    )
    assert resolved.action == "resolve"


def test_cooldown_blocks_reopen() -> None:
    decision = _decide(
        consecutive_failures=3,
        last_resolved_at=NOW - timedelta(seconds=30),
        cooldown_seconds=300,
    )
    assert decision.action == "none"
    assert decision.suppress_alert is True
    assert in_cooldown(NOW - timedelta(seconds=30), 300, NOW) is True
    assert in_cooldown(NOW - timedelta(seconds=400), 300, NOW) is False


def test_flapping_suppresses_alerts() -> None:
    decision = _decide(consecutive_failures=3, recent_transitions=4, flap_threshold=4)
    assert decision.action == "open"
    assert decision.suppress_alert is True
    assert is_flapping(4, 4) is True
    assert is_flapping(3, 4) is False


def test_fingerprint_is_stable_per_monitor() -> None:
    assert fingerprint_for("abc") == "monitor:abc"
    assert fingerprint_for("abc") == fingerprint_for("abc")
