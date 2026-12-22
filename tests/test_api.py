"""FastAPI integration tests for monitors, SLO, incidents, channels, and status."""

from datetime import timedelta

import httpx
from sqlalchemy import select

from probemesh.clock import utcnow
from probemesh.models import ProbeResult


async def _create_http_monitor(
    client: httpx.AsyncClient,
    target: str,
    **overrides: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "checkout-http",
        "service": "checkout",
        "probe_type": "http",
        "target": f"{target}/health",
        "interval_seconds": 30,
        "timeout_seconds": 2,
        "failure_threshold": 2,
        "recovery_threshold": 2,
        "cooldown_seconds": 0,
        "flap_threshold": 50,
        "expected_status": 200,
        "json_assertions": [{"path": "$.status", "equals": "ok"}],
    }
    payload.update(overrides)
    response = await client.post("/api/monitors", json=payload)
    assert response.status_code == 201, response.text
    data = response.json()
    assert isinstance(data, dict)
    return data


async def test_health_and_openapi(app_client: tuple[httpx.AsyncClient, object]) -> None:
    client, _app = app_client
    health = await client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["service"] == "ProbeMesh"
    docs = await client.get("/openapi.json")
    assert docs.status_code == 200
    paths = docs.json()["paths"]
    for required in (
        "/api/monitors",
        "/api/monitors/{monitor_id}/run",
        "/api/monitors/{monitor_id}/slo",
        "/api/incidents",
        "/api/incidents/{incident_id}/ack",
        "/api/channels",
        "/api/status",
        "/health",
        "/metrics",
    ):
        assert required in paths


async def test_monitor_crud(app_client: tuple[httpx.AsyncClient, object]) -> None:
    client, _app = app_client
    created = await client.post(
        "/api/monitors",
        json={
            "name": "payments-tcp",
            "probe_type": "tcp",
            "target": "127.0.0.1:5432",
            "service": "payments",
        },
    )
    assert created.status_code == 201
    monitor_id = created.json()["id"]

    listed = await client.get("/api/monitors")
    assert listed.status_code == 200
    assert any(item["id"] == monitor_id for item in listed.json())

    fetched = await client.get(f"/api/monitors/{monitor_id}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "payments-tcp"

    patched = await client.patch(
        f"/api/monitors/{monitor_id}",
        json={"name": "payments-tcp-primary", "interval_seconds": 15},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "payments-tcp-primary"
    assert patched.json()["interval_seconds"] == 15

    deleted = await client.delete(f"/api/monitors/{monitor_id}")
    assert deleted.status_code == 204
    missing = await client.get(f"/api/monitors/{monitor_id}")
    assert missing.status_code == 404


async def test_monitor_not_found(app_client: tuple[httpx.AsyncClient, object]) -> None:
    client, _app = app_client
    assert (await client.get("/api/monitors/missing")).status_code == 404
    assert (await client.post("/api/monitors/missing/run")).status_code == 404
    assert (await client.get("/api/monitors/missing/slo")).status_code == 404
    assert (await client.post("/api/incidents/missing/ack")).status_code == 404


async def test_run_http_monitor_and_slo(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, _app = app_client
    _state, base = http_target
    monitor = await _create_http_monitor(client, base)
    monitor_id = str(monitor["id"])

    run = await client.post(f"/api/monitors/{monitor_id}/run")
    assert run.status_code == 200
    result = run.json()
    assert result["success"] is True
    assert result["status_code"] == 200

    slo = await client.get(f"/api/monitors/{monitor_id}/slo")
    assert slo.status_code == 200
    report = slo.json()
    assert report["sample_count"] == 1
    assert report["availability"] == 1.0
    assert report["slo_met"] is True
    assert report["latency"]["p50"] is not None
    assert report["remaining_error_budget_ratio"] == 1.0
    assert "fast_1h" in report["burn_rates"]
    assert "slow_6h" in report["burn_rates"]


async def test_slo_percentiles_from_seeded_results(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, app = app_client
    _state, base = http_target
    monitor = await _create_http_monitor(client, base, slo_target=0.99, slo_window_days=7)
    monitor_id = str(monitor["id"])
    service = app.state.service  # type: ignore[attr-defined]
    now = utcnow()
    async with service.session_factory() as session:
        for index, latency in enumerate([10.0, 20.0, 30.0, 40.0, 100.0]):
            session.add(
                ProbeResult(
                    monitor_id=monitor_id,
                    success=index < 4,
                    latency_ms=latency,
                    status_code=200 if index < 4 else 500,
                    checked_at=now - timedelta(minutes=index),
                )
            )
        await session.commit()

    slo = await client.get(f"/api/monitors/{monitor_id}/slo")
    report = slo.json()
    assert report["sample_count"] == 5
    assert report["success_count"] == 4
    assert report["availability"] == 0.8
    assert report["slo_met"] is False
    assert report["latency"]["p50"] == 30.0
    assert report["latency"]["sample_count"] == 5
    assert report["burn_rates"]["fast_1h"] is not None
    assert report["remaining_error_budget_ratio"] == 0.0


async def test_incident_opens_acks_and_resolves(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, _app = app_client
    state, base = http_target
    monitor = await _create_http_monitor(
        client,
        base,
        failure_threshold=2,
        recovery_threshold=2,
        cooldown_seconds=0,
    )
    monitor_id = str(monitor["id"])

    first = await client.post(f"/api/monitors/{monitor_id}/run")
    assert first.json()["success"] is True
    incidents = await client.get("/api/incidents")
    assert incidents.json() == []

    state.status = 500  # type: ignore[attr-defined]
    fail_one = await client.post(f"/api/monitors/{monitor_id}/run")
    assert fail_one.json()["success"] is False
    assert (await client.get("/api/incidents")).json() == []

    fail_two = await client.post(f"/api/monitors/{monitor_id}/run")
    assert fail_two.json()["success"] is False
    opened = (await client.get("/api/incidents")).json()
    assert len(opened) == 1
    assert opened[0]["status"] == "open"
    incident_id = opened[0]["id"]

    # Dedup: another failure updates the same incident.
    await client.post(f"/api/monitors/{monitor_id}/run")
    still = (await client.get("/api/incidents?status=open")).json()
    assert len(still) == 1
    assert still[0]["id"] == incident_id
    assert still[0]["failure_count"] >= 3

    acked = await client.post(f"/api/incidents/{incident_id}/ack")
    assert acked.status_code == 200
    assert acked.json()["status"] == "acknowledged"

    state.status = 200  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    still_acked = (await client.get("/api/incidents")).json()
    assert still_acked[0]["status"] == "acknowledged"

    await client.post(f"/api/monitors/{monitor_id}/run")
    resolved = (await client.get("/api/incidents")).json()
    assert resolved[0]["status"] == "resolved"


async def test_flapping_suppression_records_incident_without_webhook(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, app = app_client
    state, base = http_target
    channel = await client.post(
        "/api/channels",
        json={"name": "ops", "url": f"{base}/hook", "secret": "flap-secret"},
    )
    assert channel.status_code == 201
    assert channel.json()["secret_configured"] is True

    monitor = await _create_http_monitor(
        client,
        base,
        failure_threshold=1,
        recovery_threshold=1,
        cooldown_seconds=0,
        flap_window_seconds=600,
        flap_threshold=2,
    )
    monitor_id = str(monitor["id"])

    # First open/resolve cycle produces a webhook.
    state.status = 500  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    state.status = 200  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    first_hooks = len(state.webhooks)  # type: ignore[attr-defined]
    assert first_hooks >= 1

    # Second cycle should flap-suppress alerts (open+resolve already counted).
    state.status = 500  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    incidents = (await client.get("/api/incidents")).json()
    latest = incidents[0]
    assert latest["status"] == "open"
    assert latest["alerts_suppressed"] is True
    assert len(state.webhooks) == first_hooks  # type: ignore[attr-defined]

    deliveries = await client.get("/api/deliveries")
    assert deliveries.status_code == 200
    service = app.state.service  # type: ignore[attr-defined]
    async with service.session_factory() as session:
        stored = (await session.execute(select(ProbeResult))).scalars().all()
        assert len(stored) >= 3


async def test_webhook_signed_on_incident_open(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, _app = app_client
    state, base = http_target
    await client.post(
        "/api/channels",
        json={
            "name": "pager",
            "url": f"{base}/hook",
            "secret": "hmac-secret",
            "events": ["open", "escalate", "resolve"],
        },
    )
    monitor = await _create_http_monitor(
        client,
        base,
        failure_threshold=1,
        recovery_threshold=1,
        escalate_after_failures=2,
        cooldown_seconds=0,
        flap_threshold=50,
    )
    monitor_id = str(monitor["id"])
    state.status = 503  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    assert len(state.webhooks) == 1  # type: ignore[attr-defined]
    headers = {
        key.lower(): value
        for key, value in state.webhooks[0]["headers"].items()  # type: ignore[attr-defined]
    }
    assert headers["x-probemesh-signature"].startswith("sha256=")
    assert headers["x-probemesh-event"] == "open"

    await client.post(f"/api/monitors/{monitor_id}/run")
    events = [
        {key.lower(): value for key, value in item["headers"].items()}["x-probemesh-event"]
        for item in state.webhooks  # type: ignore[attr-defined]
    ]
    assert "escalate" in events

    state.status = 200  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    events = [
        {key.lower(): value for key, value in item["headers"].items()}["x-probemesh-event"]
        for item in state.webhooks  # type: ignore[attr-defined]
    ]
    assert "resolve" in events

    deliveries = (await client.get("/api/deliveries")).json()
    assert deliveries
    assert all(item["status"] == "delivered" for item in deliveries)
    assert all(item["signature"].startswith("sha256=") for item in deliveries)


async def test_status_page_and_metrics(
    app_client: tuple[httpx.AsyncClient, object],
    http_target: tuple[object, str],
) -> None:
    client, _app = app_client
    state, base = http_target
    monitor = await _create_http_monitor(client, base, failure_threshold=1)
    monitor_id = str(monitor["id"])

    empty = await client.get("/api/status")
    assert empty.status_code == 200
    assert empty.json()["monitor_count"] == 1

    await client.post(f"/api/monitors/{monitor_id}/run")
    healthy = await client.get("/api/status")
    body = healthy.json()
    assert body["overall"] == "operational"
    assert body["operational_count"] == 1
    assert body["monitors"][0]["status"] == "operational"

    state.status = 500  # type: ignore[attr-defined]
    await client.post(f"/api/monitors/{monitor_id}/run")
    outage = await client.get("/api/status")
    assert outage.json()["overall"] == "outage"
    assert outage.json()["open_incidents"] == 1

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert "probemesh_probe_success_total" in text
    assert "probemesh_probe_failure_total" in text
    assert "probemesh_incidents_open" in text
    assert monitor_id in text


async def test_tcp_and_tls_monitor_runs(
    app_client: tuple[httpx.AsyncClient, object],
    tcp_target: tuple[str, int],
    tls_target: tuple[str, int, object],
) -> None:
    client, _app = app_client
    tcp_host, tcp_port = tcp_target
    tls_host, tls_port, _cert = tls_target

    tcp = await client.post(
        "/api/monitors",
        json={
            "name": "db-tcp",
            "probe_type": "tcp",
            "target": f"{tcp_host}:{tcp_port}",
            "timeout_seconds": 2,
        },
    )
    tls = await client.post(
        "/api/monitors",
        json={
            "name": "edge-tls",
            "probe_type": "tls",
            "target": f"{tls_host}:{tls_port}",
            "tls_verify": False,
            "tls_expiry_warning_days": 14,
            "timeout_seconds": 3,
        },
    )
    tcp_run = await client.post(f"/api/monitors/{tcp.json()['id']}/run")
    tls_run = await client.post(f"/api/monitors/{tls.json()['id']}/run")
    assert tcp_run.json()["success"] is True
    assert tls_run.json()["success"] is True


async def test_channels_list(app_client: tuple[httpx.AsyncClient, object]) -> None:
    client, _app = app_client
    created = await client.post(
        "/api/channels",
        json={"name": "slack", "url": "http://127.0.0.1:9/hook", "secret": "abc"},
    )
    assert created.status_code == 201
    listed = await client.get("/api/channels")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "slack"
    assert "secret" not in listed.json()[0]
