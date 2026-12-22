"""HTTP synthetic probe with status, latency, regex, and JSON assertions."""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from probemesh.jsonpath import JsonPathError, resolve_json_path
from probemesh.models import Monitor
from probemesh.probes.base import ProbeOutcome


async def probe_http(monitor: Monitor, client: httpx.AsyncClient) -> ProbeOutcome:
    """Execute an HTTP probe and evaluate configured assertions."""
    started = time.perf_counter()
    try:
        response = await client.request(
            monitor.http_method,
            monitor.target,
            timeout=monitor.timeout_seconds,
            follow_redirects=True,
        )
    except httpx.TimeoutException:
        latency_ms = (time.perf_counter() - started) * 1000
        return ProbeOutcome(
            success=False,
            latency_ms=latency_ms,
            error=f"HTTP timeout after {monitor.timeout_seconds}s",
        )
    except httpx.HTTPError as exc:
        latency_ms = (time.perf_counter() - started) * 1000
        return ProbeOutcome(success=False, latency_ms=latency_ms, error=str(exc))

    latency_ms = (time.perf_counter() - started) * 1000
    details: dict[str, Any] = {
        "url": str(response.url),
        "status_code": response.status_code,
        "latency_ms": latency_ms,
    }
    failures: list[str] = []

    if monitor.expected_status is not None and response.status_code != monitor.expected_status:
        failures.append(
            f"expected status {monitor.expected_status}, got {response.status_code}"
        )

    if monitor.latency_threshold_ms is not None and latency_ms > monitor.latency_threshold_ms:
        failures.append(
            f"latency {latency_ms:.2f}ms exceeded threshold {monitor.latency_threshold_ms}ms"
        )

    body = response.text
    if monitor.body_regex:
        try:
            if re.search(monitor.body_regex, body) is None:
                failures.append(f"body did not match regex {monitor.body_regex!r}")
        except re.error as exc:
            failures.append(f"invalid body regex: {exc}")

    if monitor.json_assertions:
        parsed: Any
        try:
            parsed = response.json()
        except json.JSONDecodeError:
            failures.append("response body is not valid JSON")
            parsed = None
        if parsed is not None:
            assertion_results: list[dict[str, Any]] = []
            for assertion in monitor.json_assertions:
                path = str(assertion.get("path", ""))
                expected = assertion.get("equals")
                try:
                    actual = resolve_json_path(parsed, path)
                    ok = actual == expected
                    assertion_results.append(
                        {"path": path, "expected": expected, "actual": actual, "ok": ok}
                    )
                    if not ok:
                        failures.append(
                            f"JSON assertion {path} expected {expected!r}, got {actual!r}"
                        )
                except JsonPathError as exc:
                    assertion_results.append(
                        {"path": path, "expected": expected, "actual": None, "ok": False}
                    )
                    failures.append(str(exc))
            details["json_assertions"] = assertion_results

    success = not failures
    return ProbeOutcome(
        success=success,
        latency_ms=latency_ms,
        status_code=response.status_code,
        error="; ".join(failures) if failures else None,
        details=details,
    )
