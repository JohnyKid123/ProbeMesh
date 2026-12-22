"""HTTP probe status, latency, regex, and JSON assertion tests."""

import httpx

from probemesh.probes.http import probe_http
from tests.conftest import make_monitor


async def test_http_probe_success(http_target: tuple[object, str]) -> None:
    _state, base = http_target
    monitor = make_monitor(target=f"{base}/health", expected_status=200)
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is True
    assert outcome.status_code == 200
    assert outcome.latency_ms >= 0
    assert outcome.error is None


async def test_http_probe_unexpected_status(http_target: tuple[object, str]) -> None:
    state, base = http_target
    state.status = 503  # type: ignore[attr-defined]
    monitor = make_monitor(target=f"{base}/health", expected_status=200)
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is False
    assert outcome.status_code == 503
    assert outcome.error is not None
    assert "503" in outcome.error


async def test_http_probe_regex_assertion(http_target: tuple[object, str]) -> None:
    state, base = http_target
    state.body = "service=ready"  # type: ignore[attr-defined]
    state.content_type = "text/plain"  # type: ignore[attr-defined]
    monitor = make_monitor(target=f"{base}/", body_regex=r"service=ready")
    async with httpx.AsyncClient() as client:
        ok = await probe_http(monitor, client)
    assert ok.success is True

    monitor_fail = make_monitor(target=f"{base}/", body_regex=r"service=down")
    async with httpx.AsyncClient() as client:
        bad = await probe_http(monitor_fail, client)
    assert bad.success is False
    assert bad.error is not None
    assert "regex" in bad.error


async def test_http_probe_json_assertions(http_target: tuple[object, str]) -> None:
    _state, base = http_target
    monitor = make_monitor(
        target=f"{base}/health",
        json_assertions=[
            {"path": "$.status", "equals": "ok"},
            {"path": "$.data.count", "equals": 3},
            {"path": "$.data.items[0].id", "equals": "a"},
        ],
    )
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is True
    assert outcome.details["json_assertions"][0]["ok"] is True


async def test_http_probe_json_assertion_mismatch(http_target: tuple[object, str]) -> None:
    _state, base = http_target
    monitor = make_monitor(
        target=f"{base}/health",
        json_assertions=[{"path": "$.data.count", "equals": 99}],
    )
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is False
    assert outcome.error is not None
    assert "JSON assertion" in outcome.error


async def test_http_probe_latency_threshold(http_target: tuple[object, str]) -> None:
    state, base = http_target
    state.delay_seconds = 0.05  # type: ignore[attr-defined]
    monitor = make_monitor(target=f"{base}/health", latency_threshold_ms=1.0)
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is False
    assert outcome.error is not None
    assert "latency" in outcome.error


async def test_http_probe_connection_error() -> None:
    monitor = make_monitor(target="http://127.0.0.1:1/", timeout_seconds=0.3)
    async with httpx.AsyncClient() as client:
        outcome = await probe_http(monitor, client)
    assert outcome.success is False
    assert outcome.error is not None
