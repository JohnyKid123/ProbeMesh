"""Scheduler due-monitor selection."""

from datetime import timedelta

import httpx

from probemesh.clock import ensure_utc, utcnow
from probemesh.scheduler import ProbeScheduler


async def test_scheduler_runs_due_monitor(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, app = app_client
    _state, base = http_target
    created = await client.post(
        "/api/monitors",
        json={
            "name": "scheduled",
            "probe_type": "http",
            "target": f"{base}/health",
            "interval_seconds": 60,
        },
    )
    monitor_id = created.json()["id"]
    service = app.state.service  # type: ignore[attr-defined]
    scheduler = ProbeScheduler(service, tick_seconds=0.1, concurrency=2)
    due = await service.due_monitors()
    assert any(item.id == monitor_id for item in due)
    await scheduler.run_due_once()
    fetched = await client.get(f"/api/monitors/{monitor_id}")
    assert fetched.json()["last_status"] == "up"

    monitor = await service.get_monitor(monitor_id)
    assert monitor is not None
    assert monitor.last_checked_at is not None
    # Immediately after a run the monitor is not due again.
    due_after = await service.due_monitors()
    assert all(item.id != monitor_id for item in due_after)
    assert utcnow() - ensure_utc(monitor.last_checked_at) < timedelta(seconds=5)
